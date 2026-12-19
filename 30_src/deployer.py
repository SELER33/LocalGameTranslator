# -*- coding: utf-8 -*-
"""基地车（MCV）自动展开模块：硬件检测（CUDA/Vulkan/CPU）+ 多源测速 + 真断点分片下载 + SHA-256 强校验 + 防 Zip Slip 安全解压。"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import stat
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass
from typing import Callable, Dict, List, Set, Tuple

import httpx

from .config import (
    DEFAULT_CONFIG_PATH,
    INPUT_DIR,
    LLAMA_DIR,
    LOGS_DIR,
    MODEL_DIR,
    OUTPUT_DIR,
    ROOT,
    WORK_DIR,
    load_config,
    save_config,
)

LLAMA_TAG = "b13494"

# 官方发布文件 SHA-256 白名单（来源：ggml-org/llama.cpp b13494 Release API 与 tencent/HY-MT1.5-1.8B-GGUF LFS）
# 任何第三方镜像或代理下载的文件都必须通过此处 SHA-256 校验，否则立即删除并拒绝执行/解压。
EXPECTED_SHA256: Dict[str, str] = {
    "llama-b13494-bin-win-cuda-12.4-x64.zip": "cd37e242e9178fedc64b9a8adf44efa64ff1ff1d6956834aa794ef4afc8d99c8",
    "cudart-llama-bin-win-cuda-12.4-x64.zip": "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
    "llama-b13494-bin-win-vulkan-x64.zip": "8f818781ad7e71cd4456761a57a8dde9b070dc4ec925d8aa76fc5ba84985452f",
    "llama-b13494-bin-win-cpu-x64.zip": "60d3182c9ef369847771545e47a28904823e3309ca5c36044f1ab503c00acf9f",
    "HY-MT1.5-1.8B-Q8_0.gguf": "6789b06d0902f2f5312c0e1703d56ccbddfcfb6c653d22519b7c720f7db9a98e",
    "HY-MT1.5-1.8B-Q6_K.gguf": "c3819200ab9a79cb29b9a05ce8920e2eb01ae7ce520094fc5b57356494f3c641",
    "HY-MT1.5-1.8B-Q4_K_M.gguf": "4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7",
}

MODEL_CATALOG = {
    "Q8_0": {
        "filename": "HY-MT1.5-1.8B-Q8_0.gguf",
        "size_mb": 1820,
        "label": "HY-MT1.5-1.8B Q8_0 (1.78 GB · 高精度，推荐 >=6GB 显存)",
    },
    "Q4_K_M": {
        "filename": "HY-MT1.5-1.8B-Q4_K_M.gguf",
        "size_mb": 1085,
        "label": "HY-MT1.5-1.8B Q4_K_M (1.06 GB · 极速轻量，适合 4GB 显存/CPU)",
    },
}

LLAMA_ASSETS = {
    "cuda": [
        f"llama-{LLAMA_TAG}-bin-win-cuda-12.4-x64.zip",
        "cudart-llama-bin-win-cuda-12.4-x64.zip",
    ],
    "vulkan": [
        f"llama-{LLAMA_TAG}-bin-win-vulkan-x64.zip",
    ],
    "cpu": [
        f"llama-{LLAMA_TAG}-bin-win-cpu-x64.zip",
    ],
}


@dataclass
class HardwareInfo:
    gpu_name: str
    vendor: str                 # nvidia / amd / intel / cpu
    vram_total_mb: int
    vram_free_mb: int
    cuda_version: str
    cpu_cores: int
    recommended_backend: str    # cuda / vulkan / cpu
    recommended_quant: str      # Q8_0 / Q4_K_M


def compute_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest().lower()


def verify_sha256(path: str, expected_hex: str) -> str:
    """校验文件 SHA-256；若不匹配则立即删除文件并抛出异常。"""
    actual = compute_sha256(path)
    if actual != expected_hex.lower():
        try:
            os.remove(path)
        except OSError:
            pass
        raise ValueError(
            f"SHA-256 校验失败 ({os.path.basename(path)}): 期望 {expected_hex.lower()}，实得 {actual}，已删除可疑文件。"
        )
    return actual


def safe_extract_zip(zip_path: str, dest_dir: str):
    """防 Zip Slip 路径穿越与符号链接攻击的安全 ZIP 解压。"""
    dest_real = os.path.realpath(dest_dir)
    os.makedirs(dest_real, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member = info.filename.replace("\\", "/")
            if not member or member.startswith("/") or re.match(r"^[A-Za-z]:", member):
                raise ValueError(f"ZIP 包含非法绝对路径条目: {info.filename}")
            # 拒绝符号链接条目
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(f"ZIP 包含符号链接条目（已拒绝）: {info.filename}")

            target = os.path.realpath(os.path.join(dest_real, member))
            if os.path.commonpath([dest_real, target]) != dest_real:
                raise ValueError(f"ZIP 路径穿越攻击被拦截: {info.filename}")

            if info.is_dir() or member.endswith("/"):
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    while True:
                        buf = src.read(1024 * 1024)
                        if not buf:
                            break
                        dst.write(buf)


def _run_quiet(cmd: List[str], timeout: float = 5.0) -> str:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.check_output(
            cmd,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            text=True,
            creationflags=flags,
        )
    except Exception:
        return ""


def detect_hardware() -> HardwareInfo:
    cores = os.cpu_count() or 4

    nv = _run_quiet(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"]
    ).strip()
    if nv:
        line = nv.splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            name = parts[0]
            total_mb = int(re.sub(r"\D", "", parts[1]) or 0)
            free_mb = int(re.sub(r"\D", "", parts[2]) or 0)
            cuda_ver = ""
            q_out = _run_quiet(["nvidia-smi"])
            m = re.search(r"CUDA Version:\s*([0-9]+\.[0-9]+)", q_out)
            if m:
                cuda_ver = m.group(1)
            cuda_ok = True
            if cuda_ver:
                try:
                    maj, mn = [int(x) for x in cuda_ver.split(".")[:2]]
                    cuda_ok = (maj > 12) or (maj == 12 and mn >= 4)
                except Exception:
                    cuda_ok = True
            backend = "cuda" if cuda_ok else "vulkan"
            quant = "Q8_0" if total_mb >= 5500 else "Q4_K_M"
            return HardwareInfo(
                gpu_name=name,
                vendor="nvidia",
                vram_total_mb=total_mb,
                vram_free_mb=free_mb,
                cuda_version=cuda_ver or "12.4+",
                cpu_cores=cores,
                recommended_backend=backend,
                recommended_quant=quant,
            )

    ps_out = _run_quiet(
        [
            "powershell", "-NoProfile", "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
        ],
        timeout=6.0,
    ).strip()
    gpus = [g.strip() for g in ps_out.splitlines() if g.strip() and "Microsoft Basic" not in g]
    if gpus:
        best = gpus[0]
        for g in gpus:
            if any(k in g.upper() for k in ("RADEON", "RX ", "ARC ", "RTX", "GTX")):
                best = g
                break
        up = best.upper()
        vendor = "amd" if ("AMD" in up or "RADEON" in up) else ("intel" if "INTEL" in up else "gpu")
        return HardwareInfo(
            gpu_name=best,
            vendor=vendor,
            vram_total_mb=0,
            vram_free_mb=0,
            cuda_version="",
            cpu_cores=cores,
            recommended_backend="vulkan",
            recommended_quant="Q4_K_M",
        )

    return HardwareInfo(
        gpu_name="仅 CPU（未检测到独立显卡）",
        vendor="cpu",
        vram_total_mb=0,
        vram_free_mb=0,
        cuda_version="",
        cpu_cores=cores,
        recommended_backend="cpu",
        recommended_quant="Q4_K_M",
    )


def ensure_base_structure():
    """在程序所在根目录原地展开标准文件夹与默认配置文件。"""
    for d in (
        INPUT_DIR,
        MODEL_DIR,
        LLAMA_DIR,
        os.path.join(ROOT, "20_env", "tmp"),
        WORK_DIR,
        OUTPUT_DIR,
        LOGS_DIR,
    ):
        os.makedirs(d, exist_ok=True)

    if not os.path.isfile(DEFAULT_CONFIG_PATH):
        cfg = load_config()
        save_config(cfg, DEFAULT_CONFIG_PATH)

    gloss_path = os.path.join(ROOT, "glossary.json")
    if not os.path.isfile(gloss_path):
        with open(gloss_path, "w", encoding="utf-8") as f:
            json.dump({"exact": {}, "terms": {}}, f, ensure_ascii=False, indent=2)


def check_ready() -> Tuple[bool, bool, str]:
    """返回 (llama_ready, model_ready, existing_model_rel_path)。"""
    llama_ok = os.path.isfile(os.path.join(LLAMA_DIR, "llama-server.exe"))
    cfg = load_config()
    if os.path.isfile(cfg.model_abs_path):
        return llama_ok, True, cfg.model_path
    if os.path.isdir(MODEL_DIR):
        for fn in sorted(os.listdir(MODEL_DIR)):
            if fn.lower().endswith(".gguf") and os.path.getsize(os.path.join(MODEL_DIR, fn)) > 50 * 1024 * 1024:
                return llama_ok, True, f"10_model/{fn}"
    return llama_ok, False, cfg.model_path


def _model_urls(filename: str) -> List[Tuple[str, str]]:
    return [
        ("ModelScope国内", f"https://modelscope.cn/models/Tencent-Hunyuan/HY-MT1.5-1.8B-GGUF/resolve/master/{filename}"),
        ("HF-Mirror镜像", f"https://hf-mirror.com/tencent/HY-MT1.5-1.8B-GGUF/resolve/main/{filename}"),
        ("HuggingFace原站", f"https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF/resolve/main/{filename}"),
    ]


def _github_urls(asset_name: str) -> List[Tuple[str, str]]:
    origin = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}/{asset_name}"
    return [
        ("GitHub直连", origin),
        ("GH-Proxy镜像1", f"https://gh-proxy.com/{origin}"),
        ("GH-Fast镜像2", f"https://ghfast.top/{origin}"),
        ("GH-Proxy镜像3", f"https://mirror.ghproxy.com/{origin}"),
    ]


def rank_mirrors(
    candidates: List[Tuple[str, str]],
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> List[Tuple[str, str]]:
    """对多个镜像/原站做短时测速，按下载速度从快到慢排序返回可用源列表。"""
    scored: List[Tuple[float, str, str]] = []
    for name, url in candidates:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消部署")
        got = 0
        try:
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(6.0, read=4.0)) as c:
                with c.stream("GET", url) as r:
                    if r.status_code not in (200, 206):
                        continue
                    t0 = time.time()
                    for chunk in r.iter_bytes(65536):
                        got += len(chunk)
                        if time.time() - t0 >= 2.5 or got >= 12 * 1024 * 1024:
                            break
                    dt = max(time.time() - t0, 1e-6)
                    spd = got / 1048576.0 / dt
                    if log_cb:
                        log_cb(f"  [测速] {name}: {spd:.2f} MB/s")
                    scored.append((spd, name, url))
                    if spd >= 8.0:
                        break
        except Exception:
            if log_cb:
                log_cb(f"  [测速] {name}: 不可用")
            continue

    if not scored:
        raise RuntimeError("所有下载源均连接失败，请检查网络连接。")
    scored.sort(key=lambda x: -x[0])
    if log_cb:
        log_cb(f"  => 首选最快源: {scored[0][1]} ({scored[0][0]:.2f} MB/s)")
    return [(name, url) for _, name, url in scored]


def _load_resume_meta(meta_path: str, total: int, chunk_size: int) -> Set[int]:
    if not os.path.isfile(meta_path):
        return set()
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("total") == total and data.get("chunk_size") == chunk_size:
            return {int(x) for x in data.get("completed", [])}
    except Exception:
        pass
    return set()


def _save_resume_meta(meta_path: str, total: int, chunk_size: int, completed: Set[int]):
    tmp_meta = meta_path + ".tmp"
    with open(tmp_meta, "w", encoding="utf-8") as f:
        json.dump({"total": total, "chunk_size": chunk_size, "completed": sorted(completed)}, f)
    os.replace(tmp_meta, meta_path)


def download_turbo(
    url: str,
    dest: str,
    workers: int = 12,
    chunk_size: int = 4 * 1024 * 1024,
    expected_sha256: str | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
):
    """多线程 HTTP Range 分片真断点下载 + 强制 SHA-256 完整性校验。"""
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".part"
    meta_path = dest + ".part.meta"
    fname = os.path.basename(dest)

    with httpx.Client(follow_redirects=True, timeout=20.0) as client:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            accept_ranges = "bytes" in (r.headers.get("accept-ranges") or "").lower()

    # 小文件或不支持 Range 的服务器：单流下载（若支持 Range 且已有 .part 则续传）
    if total <= 0 or not accept_ranges or total < 2 * chunk_size:
        existing = os.path.getsize(tmp) if os.path.isfile(tmp) else 0
        headers = {}
        mode = "wb"
        done = 0
        if accept_ranges and 0 < existing < total:
            headers["Range"] = f"bytes={existing}-"
            mode = "ab"
            done = existing
        t0 = time.time()
        session_bytes = 0
        with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(20.0, read=30.0)) as c:
            with c.stream("GET", url, headers=headers) as r:
                if mode == "ab" and r.status_code != 206:
                    mode = "wb"
                    done = 0
                r.raise_for_status()
                with open(tmp, mode) as f:
                    for b in r.iter_bytes(262144):
                        if cancel_event and cancel_event.is_set():
                            raise RuntimeError("用户取消下载")
                        f.write(b)
                        done += len(b)
                        session_bytes += len(b)
                        if progress_cb and total > 0:
                            spd = session_bytes / max(time.time() - t0, 1e-6) / 1048576.0
                            progress_cb(done / total, f"{fname} {done/1048576:.1f}/{total/1048576:.1f} MB ({spd:.1f} MB/s)")
        if expected_sha256:
            if progress_cb:
                progress_cb(0.99, f"正在校验 {fname} SHA-256...")
            verify_sha256(tmp, expected_sha256)
        if os.path.isfile(meta_path):
            try:
                os.remove(meta_path)
            except OSError:
                pass
        os.replace(tmp, dest)
        return

    # 分片真断点续传
    ranges: List[Tuple[int, int, int]] = []
    pos = 0
    idx = 0
    while pos < total:
        end = min(pos + chunk_size - 1, total - 1)
        ranges.append((idx, pos, end))
        pos = end + 1
        idx += 1

    completed: Set[int] = set()
    if os.path.isfile(tmp) and os.path.getsize(tmp) == total:
        completed = _load_resume_meta(meta_path, total, chunk_size)
    else:
        with open(tmp, "wb") as f:
            f.truncate(total)
        _save_resume_meta(meta_path, total, chunk_size, completed)

    pending = [r for r in ranges if r[0] not in completed]
    done_bytes = sum(end - start + 1 for cid, start, end in ranges if cid in completed)
    session_bytes = 0
    lock = threading.Lock()
    t0 = time.time()
    last_cb = [0.0]

    def fetch_part(cid: int, start: int, end: int):
        nonlocal done_bytes, session_bytes
        for attempt in range(5):
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户取消下载")
            try:
                with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(15.0, read=30.0)) as c:
                    with c.stream("GET", url, headers={"Range": f"bytes={start}-{end}"}) as r:
                        if r.status_code not in (200, 206):
                            raise RuntimeError(f"HTTP {r.status_code}")
                        buf = bytearray()
                        for b in r.iter_bytes(262144):
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("用户取消下载")
                            buf.extend(b)
                        expected = end - start + 1
                        if len(buf) != expected:
                            raise RuntimeError(f"chunk size mismatch {len(buf)}!={expected}")
                with lock:
                    with open(tmp, "r+b") as f:
                        f.seek(start)
                        f.write(buf)
                    completed.add(cid)
                    _save_resume_meta(meta_path, total, chunk_size, completed)
                    done_bytes += expected
                    session_bytes += expected
                    now = time.time()
                    if progress_cb and (now - last_cb[0] >= 0.25 or done_bytes >= total):
                        last_cb[0] = now
                        spd = session_bytes / max(now - t0, 1e-6) / 1048576.0
                        progress_cb(
                            done_bytes / total,
                            f"{fname} {done_bytes/1048576:.1f}/{total/1048576:.1f} MB ({spd:.1f} MB/s)",
                        )
                return
            except Exception:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户取消下载")
                if attempt == 4:
                    raise
                time.sleep(1.2 * (attempt + 1))

    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(fetch_part, cid, s, e) for cid, s, e in pending]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    if os.path.getsize(tmp) != total:
        raise RuntimeError("下载文件大小校验失败")

    if expected_sha256:
        if progress_cb:
            progress_cb(0.99, f"正在校验 {fname} SHA-256...")
        try:
            verify_sha256(tmp, expected_sha256)
        except Exception:
            if os.path.isfile(meta_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass
            raise

    if os.path.isfile(meta_path):
        try:
            os.remove(meta_path)
        except OSError:
            pass
    os.replace(tmp, dest)


def _download_verified_from_mirrors(
    filename: str,
    dest: str,
    candidates: List[Tuple[str, str]],
    log_cb: Callable[[str], None] | None,
    progress_cb: Callable[[float, str], None] | None,
    cancel_event: threading.Event | None,
):
    expected = EXPECTED_SHA256.get(filename)
    if not expected:
        raise RuntimeError(f"拒绝下载未登记官方 SHA-256 哈希的文件: {filename}")

    ranked = rank_mirrors(candidates, log_cb=log_cb, cancel_event=cancel_event)
    last_err: Exception | None = None
    for name, url in ranked:
        try:
            if log_cb:
                log_cb(f"  正在从 [{name}] 下载 {filename}（完成后校验 SHA-256）...")
            download_turbo(
                url,
                dest,
                workers=12,
                expected_sha256=expected,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            if log_cb:
                log_cb(f"  [安全校验通过] {filename} SHA-256 = {expected[:16]}...")
            return
        except Exception as e:
            last_err = e
            if cancel_event and cancel_event.is_set():
                raise
            if log_cb:
                log_cb(f"  [WARN] 源 [{name}] 失败 ({e})，自动切换下一个候选源...")
    raise RuntimeError(f"所有镜像源下载或校验 {filename} 均失败: {last_err}")


def deploy_base(
    backend: str,
    quant: str,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
):
    """一键基地车展开：创建目录 + 下载并校验 SHA-256 的 llama.cpp + 模型 + 写入配置。"""
    def emit(msg: str):
        if log_cb:
            log_cb(msg)

    ensure_base_structure()
    tmp_dir = os.path.join(ROOT, "20_env", "tmp")
    os.makedirs(tmp_dir, exist_ok=True)

    # 1) 推理引擎 llama.cpp
    server_exe = os.path.join(LLAMA_DIR, "llama-server.exe")
    if not os.path.isfile(server_exe):
        assets = LLAMA_ASSETS.get(backend, LLAMA_ASSETS["vulkan"])
        emit(f"[部署 1/2] 准备下载并校验推理引擎 llama.cpp ({backend.upper()})...")
        for asset in assets:
            zip_path = os.path.join(tmp_dir, asset)
            _download_verified_from_mirrors(
                asset, zip_path, _github_urls(asset), emit, progress_cb, cancel_event
            )
            emit(f"  正在安全解压 {asset} -> 20_env\\llama\\ ...")
            if progress_cb:
                progress_cb(0.98, f"正在安全解压 {asset}...")
            safe_extract_zip(zip_path, LLAMA_DIR)
            try:
                os.remove(zip_path)
            except OSError:
                pass
        emit("[部署 1/2] llama.cpp 运行时校验与解压完成。")
    else:
        emit("[部署 1/2] 检测到本地已有 llama-server.exe，跳过下载。")

    # 2) 翻译模型 HY-MT1.5-1.8B
    info = MODEL_CATALOG.get(quant, MODEL_CATALOG["Q8_0"])
    fname = info["filename"]
    model_dest = os.path.join(MODEL_DIR, fname)
    if not os.path.isfile(model_dest):
        emit(f"[部署 2/2] 准备下载并校验翻译模型 {fname} ({info['size_mb']} MB)...")
        _download_verified_from_mirrors(
            fname, model_dest, _model_urls(fname), emit, progress_cb, cancel_event
        )
        emit(f"[部署 2/2] 模型 {fname} 已就绪。")
    else:
        emit(f"[部署 2/2] 检测到本地已有 {fname}，跳过下载。")

    # 3) 按硬件写回最优 config.json
    cfg = load_config()
    cfg.model_path = f"10_model/{fname}"
    cfg.backend = backend
    if backend == "cpu":
        cfg.gpu_layers = 0
        cfg.auto_vram = False
        cfg.parallel_slots = 4
        cfg.ctx_size = 2048
        cfg.ubatch_size = 256
        cfg.flash_attn = "off"
    elif backend == "vulkan":
        cfg.gpu_layers = 99
        cfg.auto_vram = False
        cfg.parallel_slots = 16
        cfg.ctx_size = 8192
        cfg.ubatch_size = 512
        cfg.flash_attn = "on"
    else:
        cfg.gpu_layers = 99
        cfg.auto_vram = True
        cfg.flash_attn = "on"
    save_config(cfg)

    if progress_cb:
        progress_cb(1.0, "基地车展开完成，全部就绪！")
    emit("[完成] 基地车展开完毕，所有文件均通过 SHA-256 校验，现在可以直接开始翻译与打补丁！")
