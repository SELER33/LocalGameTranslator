# -*- coding: utf-8 -*-
"""基地车（MCV）自动展开模块：硬件检测（CUDA/Vulkan/CPU）+ 多源测速 + 真断点分片下载 + SHA-256 强校验 + 防 Zip Slip 安全解压。"""
from __future__ import annotations

import base64
import concurrent.futures
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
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

EXPECTED_SHA256: Dict[str, str] = {
    "llama-b13494-bin-win-cuda-12.4-x64.zip": "cd37e242e9178fedc64b9a8adf44efa64ff1ff1d6956834aa794ef4afc8d99c8",
    "cudart-llama-bin-win-cuda-12.4-x64.zip": "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
    "llama-b13494-bin-win-vulkan-x64.zip": "8f818781ad7e71cd4456761a57a8dde9b070dc4ec925d8aa76fc5ba84985452f",
    "llama-b13494-bin-win-cpu-x64.zip": "60d3182c9ef369847771545e47a28904823e3309ca5c36044f1ab503c00acf9f",
    "HY-MT1.5-1.8B-Q8_0.gguf": "6789b06d0902f2f5312c0e1703d56ccbddfcfb6c653d22519b7c720f7db9a98e",
    "HY-MT1.5-1.8B-Q6_K.gguf": "c3819200ab9a79cb29b9a05ce8920e2eb01ae7ce520094fc5b57356494f3c641",
    "HY-MT1.5-1.8B-Q4_K_M.gguf": "4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7",
    "Hy-MT3-1.8B-Q8_0.gguf": "03e246991a57d31fe01ac203331e032eabd327ffd0098e570411b811f6119af8",
    "Hy-MT3-1.8B-Q4_K_M.gguf": "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942",
}

_HY15_Q8_SPEC = {
    "filename": "HY-MT1.5-1.8B-Q8_0.gguf",
    "size_mb": 1820,
    "repo_ms": "Tencent-Hunyuan/HY-MT1.5-1.8B-GGUF",
    "repo_hf": "tencent/HY-MT1.5-1.8B-GGUF",
    "label": "HY-MT1.5-1.8B Q8_0 (1.78 GB · 高精度，推荐 >=6GB 显存)",
}
_HY15_Q4_SPEC = {
    "filename": "HY-MT1.5-1.8B-Q4_K_M.gguf",
    "size_mb": 1085,
    "repo_ms": "Tencent-Hunyuan/HY-MT1.5-1.8B-GGUF",
    "repo_hf": "tencent/HY-MT1.5-1.8B-GGUF",
    "label": "HY-MT1.5-1.8B Q4_K_M (1.06 GB · 极速轻量，适合 4GB 显存/CPU)",
}
_HY3_Q8_SPEC = {
    "filename": "Hy-MT3-1.8B-Q8_0.gguf",
    "size_mb": 1821,
    "repo_ms": "Tencent-Hunyuan/Hy-MT3-1.8B-GGUF",
    "repo_hf": "tencent/Hy-MT3-1.8B-GGUF",
    "label": "Hy-MT3-1.8B Q8_0 (1.78 GB · 默认推荐：约 20% 防错别字提升、口语更自然、本地无审查)",
}
_HY3_Q4_SPEC = {
    "filename": "Hy-MT3-1.8B-Q4_K_M.gguf",
    "size_mb": 1286,
    "repo_ms": "Tencent-Hunyuan/Hy-MT3-1.8B-GGUF",
    "repo_hf": "tencent/Hy-MT3-1.8B-GGUF",
    "label": "Hy-MT3-1.8B Q4_K_M (1.26 GB · 轻量推荐：兼顾速度、防错别字与口语适配、本地无审查)",
}

MODEL_SELECT_KEYS = (
    "Hy-MT3-1.8B-Q8_0",
    "Hy-MT3-1.8B-Q4_K_M",
    "HY-MT1.5-1.8B-Q8_0",
    "HY-MT1.5-1.8B-Q4_K_M",
)

MODEL_CATALOG = {
    "Hy-MT3-1.8B-Q8_0": _HY3_Q8_SPEC,
    "Hy-MT3-1.8B-Q4_K_M": _HY3_Q4_SPEC,
    "HY-MT1.5-1.8B-Q8_0": _HY15_Q8_SPEC,
    "HY-MT1.5-1.8B-Q4_K_M": _HY15_Q4_SPEC,
    "Q8_0": _HY15_Q8_SPEC,
    "Q4_K_M": _HY15_Q4_SPEC,
}

_LEGACY_MODEL_KEY_MAP = {
    "Q8_0": "HY-MT1.5-1.8B-Q8_0",
    "Q4_K_M": "HY-MT1.5-1.8B-Q4_K_M",
}


def resolve_model_key(quant: str) -> str:
    key = (quant or "").strip()
    if key in _LEGACY_MODEL_KEY_MAP:
        return _LEGACY_MODEL_KEY_MAP[key]
    if key in MODEL_SELECT_KEYS:
        return key
    for k in MODEL_SELECT_KEYS:
        if k.lower() == key.lower():
            return k
    return "Hy-MT3-1.8B-Q8_0"


def resolve_model_spec(quant: str) -> Dict[str, object]:
    return MODEL_CATALOG[resolve_model_key(quant)]


def model_key_from_path(model_path: str) -> str:
    fname = os.path.basename((model_path or "").strip()).lower()
    if not fname:
        return ""
    for k in MODEL_SELECT_KEYS:
        if str(MODEL_CATALOG[k]["filename"]).lower() == fname:
            return k
    return ""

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

BACKEND_PEAK_MB = {
    "cuda": 1950,
    "vulkan": 360,
    "cpu": 260,
}

PORTABLE_TOP_FILES = ("GameTranslator.exe", "config.json", "glossary.json", "Launch.bat")
PORTABLE_DIRS = (
    "00_input",
    "10_model",
    "40_work",
    "50_output",
    "60_logs",
    os.path.join("20_env", "llama"),
    os.path.join("20_env", "tools"),
    os.path.join("20_env", "unity_runtime"),
    os.path.join("20_env", "fonts"),
)

WHITELIST_CLEAN_ENV_DIRS = (
    "10_model",
    os.path.join("20_env", "llama"),
    os.path.join("20_env", "tools"),
    os.path.join("20_env", "unity_runtime"),
    os.path.join("20_env", "tmp"),
    os.path.join("20_env", "app_cache"),
    "40_work",
    "60_logs",
)
WHITELIST_CLEAN_ENV_FILES = ("config.json",)
WHITELIST_USER_DIRS = ("00_input", "50_output", "20_env")
WHITELIST_USER_FILES = ("glossary.json", "GameTranslator.exe")


def estimate_deploy_required_mb(
    backend: str,
    quant: str,
    root_dir: str | None = None,
    buffer_mb: int = 512,
) -> Tuple[int, int]:
    base = os.path.abspath(root_dir or ROOT)
    probe = base if os.path.exists(base) else os.path.dirname(base) or base
    free_mb = int(shutil.disk_usage(probe).free // (1024 * 1024))

    req_mb = 0
    server_exe = os.path.join(base, "20_env", "llama", "llama-server.exe")
    if not os.path.isfile(server_exe):
        req_mb += BACKEND_PEAK_MB.get(backend, 500)

    info = resolve_model_spec(quant)
    model_dest = os.path.join(base, "10_model", str(info["filename"]))
    if not os.path.isfile(model_dest):
        req_mb += int(info["size_mb"])

    if req_mb > 0:
        req_mb += max(128, int(buffer_mb))
    return req_mb, free_mb


def check_disk_space_for_deploy(
    backend: str,
    quant: str,
    root_dir: str | None = None,
    buffer_mb: int = 512,
) -> Tuple[int, int]:
    req_mb, free_mb = estimate_deploy_required_mb(backend, quant, root_dir=root_dir, buffer_mb=buffer_mb)
    if req_mb > 0 and free_mb < req_mb:
        drive = os.path.splitdrive(os.path.abspath(root_dir or ROOT))[0] or "当前分区"
        raise RuntimeError(
            f"磁盘可用空间不足（{drive}）：本次展开 {backend.upper()} + {quant} "
            f"至少需要约 {req_mb / 1024:.2f} GB（含解压缓冲），当前仅剩 {free_mb / 1024:.2f} GB。\n"
            "请清理磁盘空间，或将 GameTranslator.exe 移动到剩余空间 ≥ 5 GB 的分区后再展开。"
        )
    return req_mb, free_mb


def check_deploy_location_safety(root_dir: str | None = None) -> Tuple[bool, str]:
    base = os.path.abspath(root_dir or ROOT)
    base_real = os.path.realpath(base)
    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot", "WINDIR"):
        sys_dir = os.environ.get(env_key)
        if sys_dir:
            sys_real = os.path.realpath(os.path.abspath(sys_dir))
            try:
                in_sys = os.path.commonpath([sys_real, base_real]) == sys_real
            except ValueError:
                in_sys = False
            if in_sys:
                return (
                    False,
                    f"当前目录位于受系统保护的只读路径（{base}），无法正常写入模型与配置。\n"
                    "请先在 D 盘等空间充足的分区新建一个独立空文件夹（例如 D:\\GameTranslator\\），把 GameTranslator.exe 放进去再展开。",
                )

    probe = os.path.join(base, ".gt_write_probe.tmp")
    try:
        os.makedirs(base, exist_ok=True)
        with open(probe, "wb") as f:
            f.write(b"ok")
        os.remove(probe)
    except OSError as e:
        return (
            False,
            f"当前目录没有写入权限（{base}: {e}）。\n"
            "请将 GameTranslator.exe 移动到有写入权限的独立空文件夹后再展开。",
        )

    drive, tail = os.path.splitdrive(base)
    if drive and tail in ("\\", "/", ""):
        return (
            True,
            f"检测到程序直接放在盘符根目录（{base}），展开后会在根目录生成多个工作文件夹。\n"
            "强烈建议先新建一个独立空文件夹（如 D:\\GameTranslator\\）再放入运行。仍要在此处展开吗？",
        )
    bname = os.path.basename(base).lower()
    if bname in ("desktop", "桌面", "downloads", "下载"):
        return (
            True,
            f"检测到程序直接放在「{os.path.basename(base)}」中，展开后会在同级生成 00_input / 10_model / 20_env 等文件夹。\n"
            "建议先新建一个独立空文件夹再把 GameTranslator.exe 放进去。确定要直接在这里展开吗？",
        )
    return (True, "")


@dataclass
class HardwareInfo:
    gpu_name: str
    vendor: str
    vram_total_mb: int
    vram_free_mb: int
    cuda_version: str
    cpu_cores: int
    recommended_backend: str
    recommended_quant: str
    ram_total_mb: int = 0
    recommended_reason: str = ""


def _query_system_ram_mb() -> int:
    if os.name == "nt":
        try:
            class _MemStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat_ex = _MemStatusEx()
            stat_ex.dwLength = ctypes.sizeof(_MemStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat_ex)):
                return int(stat_ex.ullTotalPhys // (1024 * 1024))
        except Exception:
            return 0
    return 0


def recommend_local_model(
    vendor: str,
    vram_total_mb: int,
    vram_free_mb: int,
    cpu_cores: int,
    ram_total_mb: int,
) -> Tuple[str, str]:
    if vram_total_mb > 0:
        if vram_total_mb >= 5500 and (vram_free_mb == 0 or vram_free_mb >= 2800):
            return (
                "Hy-MT3-1.8B-Q8_0",
                "显存充足，推荐三代高精度（约 20% 防错别字提升、口语更自然、本地无审查）",
            )
        if vram_total_mb >= 3500:
            return (
                "Hy-MT3-1.8B-Q4_K_M",
                "显存适中，推荐三代轻量版（1.26 GB，兼顾速度、防错别字与口语适配）",
            )
        return (
            "HY-MT1.5-1.8B-Q4_K_M",
            "显存偏低，优先推荐 1.06 GB 极轻量化版以保证稳定运行",
        )
    if 0 < ram_total_mb < 8000:
        return (
            "HY-MT1.5-1.8B-Q4_K_M",
            "系统内存偏小，优先推荐 1.06 GB 极轻量化版以降低内存压力",
        )
    return (
        "Hy-MT3-1.8B-Q4_K_M",
        "推荐三代轻量版（兼顾推理速度、约 20% 防错别字提升与口语适配性）",
    )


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


def safe_extract_zip(
    zip_path: str,
    dest_dir: str,
    *,
    max_entries: int = 20000,
    max_total_bytes: int = 2 * 1024 * 1024 * 1024,
):
    dest_real = os.path.realpath(dest_dir)
    os.makedirs(dest_real, exist_ok=True)
    total_written = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ValueError(f"ZIP 条目数量超过安全上限（{len(infos)} > {max_entries}）")
        for info in infos:
            member = info.filename.replace("\\", "/")
            if not member or member.startswith("/") or re.match(r"^[A-Za-z]:", member):
                raise ValueError(f"ZIP 包含非法绝对路径条目: {info.filename}")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(f"ZIP 包含符号链接条目（已拒绝）: {info.filename}")

            target = os.path.realpath(os.path.join(dest_real, member))
            try:
                within = os.path.commonpath([dest_real, target]) == dest_real
            except ValueError:
                within = False
            if not within:
                raise ValueError(f"ZIP 路径穿越攻击被拦截: {info.filename}")

            if info.is_dir() or member.endswith("/"):
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                try:
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        while True:
                            buf = src.read(1024 * 1024)
                            if not buf:
                                break
                            total_written += len(buf)
                            if total_written > max_total_bytes:
                                raise ValueError("ZIP 解压总大小超过安全上限")
                            dst.write(buf)
                except ValueError:
                    try:
                        os.remove(target)
                    except OSError:
                        pass
                    raise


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
    ram_total_mb = _query_system_ram_mb()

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
            quant, reason = recommend_local_model("nvidia", total_mb, free_mb, cores, ram_total_mb)
            return HardwareInfo(
                gpu_name=name,
                vendor="nvidia",
                vram_total_mb=total_mb,
                vram_free_mb=free_mb,
                cuda_version=cuda_ver or "12.4+",
                cpu_cores=cores,
                recommended_backend=backend,
                recommended_quant=quant,
                ram_total_mb=ram_total_mb,
                recommended_reason=reason,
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
        quant, reason = recommend_local_model(vendor, 0, 0, cores, ram_total_mb)
        return HardwareInfo(
            gpu_name=best,
            vendor=vendor,
            vram_total_mb=0,
            vram_free_mb=0,
            cuda_version="",
            cpu_cores=cores,
            recommended_backend="vulkan",
            recommended_quant=quant,
            ram_total_mb=ram_total_mb,
            recommended_reason=reason,
        )

    quant, reason = recommend_local_model("cpu", 0, 0, cores, ram_total_mb)
    return HardwareInfo(
        gpu_name="仅 CPU（未检测到独立显卡）",
        vendor="cpu",
        vram_total_mb=0,
        vram_free_mb=0,
        cuda_version="",
        cpu_cores=cores,
        recommended_backend="cpu",
        recommended_quant=quant,
        ram_total_mb=ram_total_mb,
        recommended_reason=reason,
    )


def ensure_base_structure():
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
    llama_ok = os.path.isfile(os.path.join(LLAMA_DIR, "llama-server.exe"))
    cfg = load_config()
    if os.path.isfile(cfg.model_abs_path):
        return llama_ok, True, cfg.model_path
    if os.path.isdir(MODEL_DIR):
        for fn in sorted(os.listdir(MODEL_DIR)):
            if fn.lower().endswith(".gguf") and os.path.getsize(os.path.join(MODEL_DIR, fn)) > 50 * 1024 * 1024:
                return llama_ok, True, f"10_model/{fn}"
    return llama_ok, False, cfg.model_path


def _model_urls(filename: str, info: Dict[str, object] | None = None) -> List[Tuple[str, str]]:
    spec = info
    if spec is None:
        fl = filename.lower()
        for k in MODEL_SELECT_KEYS:
            if str(MODEL_CATALOG[k]["filename"]).lower() == fl:
                spec = MODEL_CATALOG[k]
                break
    repo_ms = str(spec["repo_ms"]) if spec and "repo_ms" in spec else "Tencent-Hunyuan/HY-MT1.5-1.8B-GGUF"
    repo_hf = str(spec["repo_hf"]) if spec and "repo_hf" in spec else "tencent/HY-MT1.5-1.8B-GGUF"
    return [
        ("ModelScope国内", f"https://modelscope.cn/models/{repo_ms}/resolve/master/{filename}"),
        ("HF-Mirror镜像", f"https://hf-mirror.com/{repo_hf}/resolve/main/{filename}"),
        ("HuggingFace原站", f"https://huggingface.co/{repo_hf}/resolve/main/{filename}"),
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
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".part"
    meta_path = dest + ".part.meta"
    fname = os.path.basename(dest)

    with httpx.Client(follow_redirects=True, timeout=20.0) as client:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            accept_ranges = "bytes" in (r.headers.get("accept-ranges") or "").lower()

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

    try:
        from .turbo_dl import download_with_33turbo

        ok_33 = download_with_33turbo(
            [url for _name, url in candidates],
            dest,
            expected_sha256=expected,
            threads=32,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        if ok_33:
            return
    except Exception as e:
        if cancel_event and cancel_event.is_set():
            raise
        if log_cb:
            log_cb(f"  [33Turbo] 回退至内置多线程下载器 ({e})")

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
    repair: bool = False,
):
    def emit(msg: str):
        if log_cb:
            log_cb(msg)

    ensure_base_structure()
    req_mb, free_mb = check_disk_space_for_deploy(backend, quant)
    if req_mb > 0:
        emit(
            f"[磁盘检查] 当前分区剩余 {free_mb / 1024:.2f} GB（本次展开峰值需约 {req_mb / 1024:.2f} GB），空间充足。"
        )
    tmp_dir = os.path.join(ROOT, "20_env", "tmp")
    os.makedirs(tmp_dir, exist_ok=True)

    server_exe = os.path.join(LLAMA_DIR, "llama-server.exe")
    info = resolve_model_spec(quant)
    fname = str(info["filename"])
    model_dest = os.path.join(MODEL_DIR, fname)
    need_engine = repair or not os.path.isfile(server_exe)
    need_model = not os.path.isfile(model_dest)
    if repair and not need_model:
        emit("[校验] 正在检查本地模型完整性")
        need_model = compute_sha256(model_dest).lower() != EXPECTED_SHA256[fname].lower()
    if repair:
        needed = BACKEND_PEAK_MB.get(backend,500) + (info["size_mb"] if need_model else 0) + 512
        if free_mb < needed:
            raise RuntimeError(f"修复时需保留旧文件，请至少预留 {needed} MiB")
    def check_cancel():
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("已取消部署")
    def progress(start, span):
        def report(frac, text):
            if progress_cb:
                progress_cb(start + span * min(1,max(0,frac)),text)
        return report
    assets = LLAMA_ASSETS[backend] if need_engine else []
    total = max(1,len(assets) + int(need_model))
    with tempfile.TemporaryDirectory(prefix="install_",dir=tmp_dir) as stage:
        staged = []
        if need_engine:
            fresh = os.path.join(stage,"llama")
            os.makedirs(fresh)
            for index, asset in enumerate(assets):
                check_cancel()
                archive = os.path.join(tmp_dir,asset)
                emit(f"[引擎] 正在校验下载 {asset}")
                _download_verified_from_mirrors(asset,archive,_github_urls(asset),emit,
                                                progress(index/total,.95/total),cancel_event)
                check_cancel()
                safe_extract_zip(archive,fresh)
                os.remove(archive)
            if not os.path.isfile(os.path.join(fresh,"llama-server.exe")):
                raise RuntimeError("运行包中缺少 llama-server.exe，保留原安装")
            staged.append((fresh, LLAMA_DIR))
        if need_model:
            check_cancel()
            download = os.path.join(tmp_dir, fname)
            emit(f"[模型] 正在下载 {fname}")
            _download_verified_from_mirrors(fname,download,_model_urls(fname, info),emit,
                                            progress(len(assets)/total,.95/total),cancel_event)
            staged.append((download,model_dest))
        check_cancel()
        applied = []
        try:
            for source, dest in staged:
                backup = None
                if os.path.exists(dest):
                    backup = dest + ".backup-" + str(time.time_ns())
                    os.replace(dest,backup)
                applied.append((source,dest,backup))
                os.replace(source,dest)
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

        except Exception:
            for source,dest,backup in reversed(applied):
                if os.path.exists(dest):
                    os.replace(dest,source)
                if backup:
                    os.replace(backup,dest)
            raise
        for source,dest,backup in applied:
            if backup:
                emit(f"[备份] {backup}")
    if progress_cb:
        progress_cb(1.0, "基地车展开完成，全部就绪！")
    emit("[完成] 本地运行环境已就绪，本次下载均已校验。")


# 基地车迁移 / 零压缩便携打包 / 白名单安全卸载（防误删桌面/下载区等非工具文件）
def iter_portable_files(root_dir: str | None = None) -> List[Tuple[str, str, int]]:
    base = os.path.abspath(root_dir or ROOT)
    items: List[Tuple[str, str, int]] = []

    for fn in PORTABLE_TOP_FILES:
        p = os.path.join(base, fn)
        if os.path.isfile(p):
            items.append((p, fn, os.path.getsize(p)))

    for rel_dir in PORTABLE_DIRS:
        d = os.path.join(base, rel_dir)
        if not os.path.isdir(d):
            continue
        for r, dirs, files in os.walk(d):
            dirs[:] = [dn for dn in dirs if dn not in ("__pycache__", "tmp", "app_cache")]
            for fn in sorted(files):
                if fn.endswith((".part", ".part.meta", ".tmp")):
                    continue
                fp = os.path.join(r, fn)
                if os.path.isfile(fp):
                    rel = os.path.relpath(fp, base).replace("\\", "/")
                    items.append((fp, rel, os.path.getsize(fp)))
    return items


def estimate_portable_bytes(root_dir: str | None = None) -> int:
    return sum(sz for _, _, sz in iter_portable_files(root_dir))


def migrate_workspace(
    dest_dir: str,
    root_dir: str | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[int, int]:
    src_base = os.path.realpath(root_dir or ROOT)
    dst_base = os.path.realpath(dest_dir)
    if src_base.lower() == dst_base.lower():
        raise ValueError("目标目录不能与当前工作目录相同。")
    try:
        if os.path.commonpath([src_base, dst_base]) == src_base:
            raise ValueError("目标目录不能位于当前工作目录内部，请另选一个目标文件夹或硬盘。")
    except ValueError as e:
        if "内部" in str(e):
            raise

    files = iter_portable_files(src_base)
    if not files:
        raise RuntimeError("当前目录内没有可迁移的有效文件。")

    total_bytes = sum(sz for _, _, sz in files)
    os.makedirs(dst_base, exist_ok=True)
    free_bytes = shutil.disk_usage(dst_base).free
    need_bytes = total_bytes + 256 * 1024 * 1024
    if free_bytes < need_bytes:
        raise RuntimeError(
            f"目标磁盘空间不足：迁移需要约 {need_bytes / (1024**3):.2f} GB，目标盘仅剩 {free_bytes / (1024**3):.2f} GB。"
        )

    if log_cb:
        log_cb(f"[迁移] 准备复制 {len(files)} 个文件（共 {total_bytes / (1024**2):.1f} MB）到 {dst_base} ...")

    copied_bytes = 0
    copied_files = 0
    for src_p, rel, sz in files:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消迁移")
        dst_p = os.path.join(dst_base, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst_p), exist_ok=True)
        shutil.copy2(src_p, dst_p)
        copied_files += 1
        copied_bytes += sz
        if progress_cb:
            frac = copied_bytes / max(total_bytes, 1)
            progress_cb(frac, f"正在迁移 ({copied_files}/{len(files)}): {os.path.basename(rel)}")

    if progress_cb:
        progress_cb(1.0, f"迁移完成：{copied_files} 个文件 ({copied_bytes / (1024**2):.1f} MB)")
    if log_cb:
        log_cb(f"[迁移完成] 已无损复制 {copied_files} 个文件到 {dst_base}。")
    return copied_files, copied_bytes


def pack_workspace_zip(
    zip_path: str,
    root_dir: str | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[int, int]:
    src_base = os.path.realpath(root_dir or ROOT)
    dst_zip = os.path.abspath(zip_path)
    dst_parent = os.path.dirname(dst_zip) or src_base
    os.makedirs(dst_parent, exist_ok=True)

    files = iter_portable_files(src_base)
    if not files:
        raise RuntimeError("当前目录内没有可打包的有效文件。")

    total_bytes = sum(sz for _, _, sz in files)
    free_bytes = shutil.disk_usage(dst_parent).free
    need_bytes = total_bytes + 128 * 1024 * 1024
    if free_bytes < need_bytes:
        raise RuntimeError(
            f"目标分区空间不足：打包需要约 {need_bytes / (1024**3):.2f} GB，当前仅剩 {free_bytes / (1024**3):.2f} GB。"
        )

    if log_cb:
        log_cb(f"[打包] 正在零压缩极速打包 {len(files)} 个文件（共 {total_bytes / (1024**2):.1f} MB）-> {dst_zip} ...")

    tmp_zip = dst_zip + ".tmp"
    packed_bytes = 0
    packed_files = 0
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for src_p, rel, sz in files:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户取消打包")
                zf.write(src_p, arcname=rel)
                packed_files += 1
                packed_bytes += sz
                if progress_cb:
                    frac = packed_bytes / max(total_bytes, 1)
                    progress_cb(frac, f"正在打包 ({packed_files}/{len(files)}): {os.path.basename(rel)}")
        os.replace(tmp_zip, dst_zip)
    except Exception:
        if os.path.isfile(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
        raise

    out_size = os.path.getsize(dst_zip)
    if progress_cb:
        progress_cb(1.0, f"打包完成：{os.path.basename(dst_zip)} ({out_size / (1024**2):.1f} MB)")
    if log_cb:
        log_cb(f"[打包完成] 便携转移包已生成: {dst_zip}（{out_size / (1024**2):.1f} MB）")
    return packed_files, out_size


def cleanup_workspace_files(
    root_dir: str,
    keep_user_outputs: bool = True,
    delete_self_exe: bool = False,
) -> Tuple[List[str], List[str]]:
    base = os.path.abspath(root_dir)
    target_dirs = list(WHITELIST_CLEAN_ENV_DIRS)
    target_files = list(WHITELIST_CLEAN_ENV_FILES)
    if not keep_user_outputs:
        target_dirs.extend(WHITELIST_USER_DIRS)
        target_files.extend(f for f in WHITELIST_USER_FILES if f != "GameTranslator.exe")
    if delete_self_exe:
        target_files.append("GameTranslator.exe")

    removed: List[str] = []
    deferred: List[str] = []

    for dname in target_dirs:
        p = os.path.join(base, dname)
        if not os.path.isdir(p):
            continue
        try:
            shutil.rmtree(p)
            removed.append(dname + "/")
        except OSError:
            deferred.append(dname + "/")

    for fname in target_files:
        p = os.path.join(base, fname)
        if not os.path.isfile(p):
            continue
        try:
            os.remove(p)
            removed.append(fname)
        except OSError:
            deferred.append(fname)

    return removed, deferred


def launch_self_uninstall_script(
    root_dir: str,
    keep_user_outputs: bool = True,
    pid: int | None = None,
) -> str:
    base = os.path.abspath(root_dir)
    wait_pid = int(pid or os.getpid())
    dirs_to_rm = list(WHITELIST_CLEAN_ENV_DIRS) + ([] if keep_user_outputs else list(WHITELIST_USER_DIRS))
    files_to_rm = list(WHITELIST_CLEAN_ENV_FILES) + (
        [] if keep_user_outputs else list(WHITELIST_USER_FILES)
    )

    def _ps_quote(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps_lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"for ($i = 0; $i -lt 40; $i++) {{ if (-not (Get-Process -Id {wait_pid} -ErrorAction SilentlyContinue)) {{ break }}; Start-Sleep -Milliseconds 250 }}",
        "Start-Sleep -Milliseconds 400",
        "Get-Process -Name 'llama-server' -ErrorAction SilentlyContinue | Stop-Process -Force",
        f"$base = {_ps_quote(base)}",
    ]
    for d in dirs_to_rm:
        ps_lines.append(f"$p = Join-Path $base {_ps_quote(d)}; if (Test-Path $p) {{ Remove-Item -LiteralPath $p -Recurse -Force }}")
    for f in files_to_rm:
        ps_lines.append(f"$p = Join-Path $base {_ps_quote(f)}; if (Test-Path $p) {{ Remove-Item -LiteralPath $p -Force }}")

    if not keep_user_outputs:
        ps_lines.append(
            "$leaf = (Split-Path $base -Leaf).ToLower(); "
            "if ($leaf -and $leaf -notin @('desktop','downloads','documents') -and (Split-Path $base -Parent)) { "
            "if ((Get-ChildItem -LiteralPath $base -Force | Measure-Object).Count -eq 0) { Remove-Item -LiteralPath $base -Force } }"
        )

    ps_script = "\n".join(ps_lines)
    encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")

    bat_path = os.path.join(tempfile.gettempdir(), f"lgt_cleanup_{wait_pid}.bat")
    bat_lines = [
        "@echo off",
        f"powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {encoded}",
        'del /f /q "%~f0" >nul 2>nul',
    ]
    with open(bat_path, "wb") as f:
        f.write(("\r\n".join(bat_lines) + "\r\n").encode("ascii"))

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        ["cmd.exe", "/c", bat_path],
        cwd=tempfile.gettempdir(),
        creationflags=creationflags,
        close_fds=True,
    )
    return bat_path
