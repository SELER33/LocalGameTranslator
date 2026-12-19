# -*- coding: utf-8 -*-
"""基地车（MCV）自动展开模块：硬件检测（CUDA/Vulkan/CPU）+ 多源测速 + 12线程断点下载 + 自动解压。"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass
from typing import Callable, List, Tuple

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

    # 1) 优先探测 NVIDIA GPU 与驱动 CUDA 版本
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
            # 查驱动支持的 CUDA 版本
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

    # 2) 非 N 卡：通过 PowerShell WMI 检测 AMD / Intel 显卡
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
    # 若 config 指定的模型不在，自动找 10_model 下任意已有的 .gguf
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


def pick_fastest_url(
    candidates: List[Tuple[str, str]],
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[str, str]:
    """对多个镜像/原站做 3 秒极速测速，返回速度最快的 (源名称, URL)。"""
    best_name, best_url, best_speed = "", "", -1.0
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
                    if spd > best_speed:
                        best_name, best_url, best_speed = name, url, spd
                    # 如果已经很快（>= 8 MB/s），直接采用不再多花时间测后面源
                    if spd >= 8.0:
                        break
        except Exception:
            if log_cb:
                log_cb(f"  [测速] {name}: 不可用")
            continue

    if not best_url:
        raise RuntimeError("所有下载源均连接失败，请检查网络连接。")
    if log_cb:
        log_cb(f"  => 选定最快源: {best_name} ({best_speed:.2f} MB/s)")
    return best_name, best_url


def download_turbo(
    url: str,
    dest: str,
    workers: int = 12,
    chunk_size: int = 4 * 1024 * 1024,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
):
    """多线程 HTTP Range 分片极速下载（支持不支持 Range 的服务器自动回退单流）。"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    fname = os.path.basename(dest)

    with httpx.Client(follow_redirects=True, timeout=20.0) as client:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            accept_ranges = "bytes" in (r.headers.get("accept-ranges") or "").lower()

    if total <= 0 or not accept_ranges or total < 8 * 1024 * 1024:
        # 单流下载回退
        done = 0
        t0 = time.time()
        with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(20.0, read=30.0)) as c:
            with c.stream("GET", url) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for b in r.iter_bytes(262144):
                        if cancel_event and cancel_event.is_set():
                            raise RuntimeError("用户取消下载")
                        f.write(b)
                        done += len(b)
                        if progress_cb and total > 0:
                            spd = done / max(time.time() - t0, 1e-6) / 1048576.0
                            progress_cb(done / total, f"{fname} {done/1048576:.1f}/{total/1048576:.1f} MB ({spd:.1f} MB/s)")
        os.replace(tmp, dest)
        return

    with open(tmp, "wb") as f:
        f.truncate(total)

    ranges = []
    pos = 0
    while pos < total:
        end = min(pos + chunk_size - 1, total - 1)
        ranges.append((pos, end))
        pos = end + 1

    done_bytes = 0
    lock = threading.Lock()
    t0 = time.time()
    last_cb = [0.0]

    def fetch_part(start: int, end: int):
        nonlocal done_bytes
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
                with open(tmp, "r+b") as f:
                    f.seek(start)
                    f.write(buf)
                with lock:
                    done_bytes += expected
                    now = time.time()
                    if progress_cb and (now - last_cb[0] >= 0.25 or done_bytes >= total):
                        last_cb[0] = now
                        spd = done_bytes / max(now - t0, 1e-6) / 1048576.0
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

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(fetch_part, s, e) for s, e in ranges]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()

    if os.path.getsize(tmp) != total:
        raise RuntimeError("下载文件大小校验失败")
    os.replace(tmp, dest)


def deploy_base(
    backend: str,
    quant: str,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
):
    """一键基地车展开：创建目录 + 下载匹配显卡的 llama.cpp + 下载模型 + 写入配置。"""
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
        emit(f"[部署 1/2] 准备下载推理引擎 llama.cpp ({backend.upper()})...")
        for asset in assets:
            _, url = pick_fastest_url(_github_urls(asset), log_cb=emit, cancel_event=cancel_event)
            zip_path = os.path.join(tmp_dir, asset)
            download_turbo(url, zip_path, workers=12, progress_cb=progress_cb, cancel_event=cancel_event)
            emit(f"  正在解压 {asset} -> 20_env\\llama\\ ...")
            if progress_cb:
                progress_cb(0.98, f"正在解压 {asset}...")
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(LLAMA_DIR)
            try:
                os.remove(zip_path)
            except OSError:
                pass
        emit("[部署 1/2] llama.cpp 运行时已就绪。")
    else:
        emit("[部署 1/2] 检测到本地已有 llama-server.exe，跳过下载。")

    # 2) 翻译模型 HY-MT1.5-1.8B
    info = MODEL_CATALOG.get(quant, MODEL_CATALOG["Q8_0"])
    fname = info["filename"]
    model_dest = os.path.join(MODEL_DIR, fname)
    if not os.path.isfile(model_dest):
        emit(f"[部署 2/2] 准备下载翻译模型 {fname} ({info['size_mb']} MB)...")
        _, url = pick_fastest_url(_model_urls(fname), log_cb=emit, cancel_event=cancel_event)
        download_turbo(url, model_dest, workers=12, progress_cb=progress_cb, cancel_event=cancel_event)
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
    emit("[完成] 基地车展开完毕，现在可以直接开始翻译与打补丁！")
