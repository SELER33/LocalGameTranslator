# -*- coding: utf-8 -*-
"""双路线本地截图 OCR 识别、坐标定位、多行合并与翻译模块。

路线一：复用已有 llama-server.exe (--mmproj) 运行专用轻量 OCR 模型
        （首选推荐 PaddleOCR-VL-1.6 [Apache-2.0, 1.69 GB, 0.9B, 原生 Spotting 坐标定位]；
        备选 GLM-OCR-Q8_0 [MIT, 1.34 GB]），通过 33Turbo + SHA-256 校验按需下载至 10_model/ocr/。
路线二：调用 Windows 系统内置离线 OCR（WinRT Windows.Media.Ocr，附带词级 BoundingRect），
        前置询问源语言并检测/引导用户安装对应系统离线 OCR 语言包。
两条路线识别后的文本行按几何规则合并为保持语序的文本块，交由本地 Hy-MT3（或当前通道）+ 术语表翻译。
"""
from __future__ import annotations

import asyncio
import atexit
import base64
import dataclasses
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import httpx

from .config import AppConfig, LLAMA_DIR, MODEL_DIR, WORK_DIR
from .detector import classify_raw_lang
from .glossary import Glossary
from .server import LlamaServer
from .translator import (
    normalize_openai_chat_url,
    resolve_available_local_model,
    resolve_external_api_key,
    translate_one,
)

OCR_MODEL_DIR = os.path.join(MODEL_DIR, "ocr")
OCR_CLIP_DIR = os.path.join(WORK_DIR, "ocr_clips")
SUPPORTED_IMAGE_EXTS: Tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
MAX_IMAGE_BYTES = 32 * 1024 * 1024

OCR_MODEL_SELECT_KEYS: Tuple[str, ...] = (
    "PaddleOCR-VL-1.6",
    "GLM-OCR-Q8_0",
)

OCR_MODEL_CATALOG: Dict[str, Dict[str, object]] = {
    "PaddleOCR-VL-1.6": {
        "label": "PaddleOCR-VL 1.6 (1.69 GB · 首选推荐：百度官方最新 1.6，0.9B，原生定位框+无痕嵌字)",
        "repo": "PaddlePaddle/PaddleOCR-VL-1.6-GGUF",
        "license": "Apache-2.0",
        "prompt": "OCR:",
        "spotting_prompt": "Spotting:",
        "supports_spotting": True,
        "total_mb": 1733,
        "model": {
            "filename": "PaddleOCR-VL-1.6-GGUF.gguf",
            "size_bytes": 935769056,
            "sha256": "f3ae46ec885050acf4b3d31944431e1fd90d50664fb09126af4a3c050ba14ee8",
        },
        "mmproj": {
            "filename": "PaddleOCR-VL-1.6-GGUF-mmproj.gguf",
            "size_bytes": 881770560,
            "sha256": "204d757d7610d9b3faab10d506d69e5b244e32bf765e2bab2d0167e65e0a058a",
        },
    },
    "GLM-OCR-Q8_0": {
        "label": "GLM-OCR Q8_0 (1.34 GB · 备选：MIT许可，纯文本识别高精度/无原生定位框)",
        "repo": "ggml-org/GLM-OCR-GGUF",
        "license": "MIT",
        "prompt": "Text Recognition:",
        "spotting_prompt": "",
        "supports_spotting": False,
        "total_mb": 1368,
        "model": {
            "filename": "GLM-OCR-Q8_0.gguf",
            "size_bytes": 950433408,
            "sha256": "45bc244a6446aff850521dc41f18bc8d7105ad5f0c2c8c28af04e7cc4f4d50b1",
        },
        "mmproj": {
            "filename": "mmproj-GLM-OCR-Q8_0.gguf",
            "size_bytes": 484403648,
            "sha256": "9c4b58e33e316ed142eb5dcb41abec3844d3e6e5dc361ffb782c3fa9d175141f",
        },
    },
}

OCR_MODEL_DOWNLOAD_NOTICE = (
    "【专用本地 OCR 模型 — 二次下载说明】\n\n"
    "启用本路线需要额外进行一次独立下载（模型将保存至 10_model/ocr/，\n"
    "与文本翻译模型完全隔离，通过 33Turbo 加速并执行 SHA-256 校验）：\n"
    "• PaddleOCR-VL 1.6（首选推荐 · 百度官方最新 1.6，0.9B，Apache-2.0）：约 1.69 GB\n"
    "  支持原生 Spotting 四点定位框，可直接用于无痕去字与译文回填嵌字。\n"
    "• GLM-OCR Q8_0（备选，MIT 许可）：约 1.34 GB（纯文本识别高精度，无原生定位框）\n\n"
    "选择本路线的优势：\n"
    "1. 识别率高：对游戏对话框、描边艺术字、半透明 UI 及日文竖排明显优于系统 OCR；\n"
    "2. 未来适用率高：同一视觉模型底座可直接复用至后续图片去字重嵌/图片补丁能力；\n"
    "3. 下载完成后全程离线本地运行，不上传任何截图。\n\n"
    "若暂时不想额外下载模型，也可切换至「Windows 系统离线 OCR」路线。"
)

# (lang_tag, display_label, dism_capability, translator_lang_code)
WIN_OCR_LANGUAGES: Tuple[Tuple[str, str, str, str], ...] = (
    ("ja-JP", "日语 (ja-JP)", "Language.OCR~~~ja-JP~0.0.1.0", "ja"),
    ("en-US", "英语 (en-US)", "Language.OCR~~~en-US~0.0.1.0", "en"),
    ("ko-KR", "韩语 (ko-KR)", "Language.OCR~~~ko-KR~0.0.1.0", "ko"),
    ("ru", "俄语 (ru)", "Language.OCR~~~ru-RU~0.0.1.0", "ru"),
    ("fr-FR", "法语 (fr-FR)", "Language.OCR~~~fr-FR~0.0.1.0", "fr"),
    ("de-DE", "德语 (de-DE)", "Language.OCR~~~de-DE~0.0.1.0", "de"),
    ("es-ES", "西班牙语 (es-ES)", "Language.OCR~~~es-ES~0.0.1.0", "es"),
    ("zh-Hans-CN", "简体中文 (zh-Hans-CN)", "Language.OCR~~~zh-CN~0.0.1.0", "zh"),
    ("zh-Hant-TW", "繁体中文 (zh-Hant-TW)", "Language.OCR~~~zh-TW~0.0.1.0", "zh"),
)

_WIN_LANG_INFO: Dict[str, Tuple[str, str, str]] = {
    tag.lower(): (label, cap, code) for tag, label, cap, code in WIN_OCR_LANGUAGES
}
_MIN_MODEL_BYTES = 50 * 1024 * 1024
_FENCE_RE = re.compile(r"^```(?:[a-zA-Z0-9_-]+)?\s*\n(.*?)\n```$", re.S)
_CJK_SPACE_RE = re.compile(
    r"(?<=[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef])[ \t]+(?=[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef])"
)


_SPECIAL_TOKEN_RE = re.compile(
    r"</?s>|<\|begin_of_sentence\|>|<\|end_of_sentence\|>|<\|im_end\|>|<\|im_start\|>|<\|endoftext\|>"
)
_LOC_TOKEN_RE = re.compile(r"<\|?LOC_(\d{1,4})\|?>")
_LOC_OCTET_RE = re.compile(r"(?:<\|?LOC_(\d{1,4})\|?>\s*){8}")
_CJK_CHAR_RE = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")


@dataclass
class OcrLineBox:
    text: str
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2) in image pixels
    quad: Tuple[Tuple[int, int], ...] = ()
    vertical: bool = False


@dataclass
class OcrTextBlock:
    lines: List[OcrLineBox]
    text: str
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2)
    polygons: List[Tuple[Tuple[int, int], ...]]
    vertical: bool = False
    translated: str = ""


@dataclass
class OcrResult:
    route: str
    engine_label: str
    language: str
    text: str
    lines: List[str]
    elapsed_s: float
    image_size: Tuple[int, int] = (0, 0)
    line_boxes: List[OcrLineBox] = field(default_factory=list)
    blocks: List[OcrTextBlock] = field(default_factory=list)


class WindowsOcrLanguageMissingError(RuntimeError):
    """Windows 系统尚未安装所选语言的离线 OCR 语言包。"""

    def __init__(self, lang_tag: str, installed_tags: Sequence[str], guide_text: str):
        self.lang_tag = lang_tag
        self.installed_tags = list(installed_tags)
        self.guide_text = guide_text
        super().__init__(guide_text)


def resolve_ocr_model_key(key: str) -> str:
    k = (key or "").strip()
    if k in OCR_MODEL_CATALOG:
        return k
    low = k.lower()
    for cand in OCR_MODEL_SELECT_KEYS:
        if cand.lower() == low:
            return cand
    return OCR_MODEL_SELECT_KEYS[0]


def get_ocr_model_paths(model_key: str, ocr_dir: Optional[str] = None) -> Tuple[str, str]:
    spec = OCR_MODEL_CATALOG[resolve_ocr_model_key(model_key)]
    base = os.path.abspath(ocr_dir or OCR_MODEL_DIR)
    m_spec = spec["model"]
    p_spec = spec["mmproj"]
    return (
        os.path.join(base, str(m_spec["filename"])),
        os.path.join(base, str(p_spec["filename"])),
    )


def is_ocr_model_ready(model_key: str, ocr_dir: Optional[str] = None) -> Tuple[bool, str]:
    rk = resolve_ocr_model_key(model_key)
    m_path, p_path = get_ocr_model_paths(rk, ocr_dir=ocr_dir)
    if os.path.isfile(m_path) and os.path.isfile(p_path):
        try:
            if os.path.getsize(m_path) >= _MIN_MODEL_BYTES and os.path.getsize(p_path) >= _MIN_MODEL_BYTES:
                return True, f"{rk} 已就绪（{os.path.basename(m_path)} + mmproj）"
        except OSError:
            pass
    missing = []
    if not os.path.isfile(m_path):
        missing.append(os.path.basename(m_path))
    if not os.path.isfile(p_path):
        missing.append(os.path.basename(p_path))
    spec = OCR_MODEL_CATALOG[rk]
    return False, f"未就绪（需二次下载约 {int(spec['total_mb']) / 1024:.2f} GB，缺: {', '.join(missing)}）"


def ocr_file_urls(repo: str, filename: str) -> Tuple[str, ...]:
    return (
        f"https://hf-mirror.com/{repo}/resolve/main/{filename}",
        f"https://huggingface.co/{repo}/resolve/main/{filename}",
    )


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _download_single_verified_file(
    urls: Sequence[str],
    dest: str,
    expected_sha256: str,
    label: str,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    expected = expected_sha256.strip().lower()
    if os.path.isfile(dest):
        try:
            if _sha256_file(dest) == expected:
                if log_cb:
                    log_cb(f"[OCR模型] 已校验本地缓存: {os.path.basename(dest)}")
                if progress_cb:
                    progress_cb(1.0, f"{label} 已就绪")
                return
        except OSError:
            pass

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("用户取消下载")

    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    if log_cb:
        log_cb(f"[OCR模型] 正在下载 {label} ({os.path.basename(dest)})...")

    downloaded = False
    try:
        from .turbo_dl import download_with_33turbo

        downloaded = download_with_33turbo(
            urls,
            dest,
            expected_sha256=expected,
            threads=32,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
    except Exception as exc:
        if cancel_event and cancel_event.is_set():
            raise
        if log_cb:
            log_cb(f"[OCR模型] 33Turbo 通道异常（{exc}），自动回退内置下载通道...")
        downloaded = False

    if not downloaded:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消下载")
        part = dest + ".part"
        last_err: Optional[Exception] = None
        for url in urls:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户取消下载")
            try:
                with httpx.stream("GET", url, timeout=120.0, follow_redirects=True) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    h = hashlib.sha256()
                    with open(part, "wb") as f:
                        for chunk in resp.iter_bytes(256 * 1024):
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("用户取消下载")
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            if progress_cb and total > 0:
                                progress_cb(
                                    min(0.99, done / total),
                                    f"{label} {done / 1048576:.1f}/{total / 1048576:.1f} MB",
                                )
                actual = h.hexdigest().lower()
                if actual != expected:
                    raise ValueError(f"SHA-256 校验失败（期望 {expected[:12]}...，实际 {actual[:12]}...）")
                os.replace(part, dest)
                downloaded = True
                break
            except Exception as exc:
                last_err = exc
                if os.path.isfile(part):
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                if cancel_event and cancel_event.is_set():
                    raise
                if log_cb:
                    log_cb(f"[OCR模型] 下载源不可用（{exc}），切换备用源...")
        if not downloaded:
            raise RuntimeError(f"下载 {os.path.basename(dest)} 失败: {last_err or '全部镜像源均不可用'}")

    if not os.path.isfile(dest) or _sha256_file(dest) != expected:
        raise RuntimeError(f"校验失败：{os.path.basename(dest)} 文件不完整或哈希不匹配")
    if progress_cb:
        progress_cb(1.0, f"{label} 下载并校验完成")


def download_ocr_model(
    model_key: str = "PaddleOCR-VL-1.6",
    ocr_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[str, str]:
    rk = resolve_ocr_model_key(model_key)
    spec = OCR_MODEL_CATALOG[rk]
    base = os.path.abspath(ocr_dir or OCR_MODEL_DIR)
    os.makedirs(base, exist_ok=True)

    need_mb = int(spec["total_mb"]) + 512
    try:
        free_mb = shutil.disk_usage(base).free // (1024 * 1024)
        if free_mb < need_mb:
            raise RuntimeError(f"磁盘空间不足：可用 {free_mb:,} MB，至少需要 {need_mb:,} MB")
    except OSError:
        pass

    repo = str(spec["repo"])
    m_spec = spec["model"]
    p_spec = spec["mmproj"]
    m_path, p_path = get_ocr_model_paths(rk, ocr_dir=base)

    m_size = max(1, int(m_spec["size_bytes"]))
    p_size = max(1, int(p_spec["size_bytes"]))
    total_size = m_size + p_size

    def _prog_m(frac: float, msg: str):
        if progress_cb:
            progress_cb(frac * (m_size / total_size), msg)

    def _prog_p(frac: float, msg: str):
        if progress_cb:
            progress_cb((m_size + frac * p_size) / total_size, msg)

    _download_single_verified_file(
        ocr_file_urls(repo, str(m_spec["filename"])),
        m_path,
        str(m_spec["sha256"]),
        f"{rk} 主权重",
        log_cb=log_cb,
        progress_cb=_prog_m,
        cancel_event=cancel_event,
    )
    _download_single_verified_file(
        ocr_file_urls(repo, str(p_spec["filename"])),
        p_path,
        str(p_spec["sha256"]),
        f"{rk} 视觉投影",
        log_cb=log_cb,
        progress_cb=_prog_p,
        cancel_event=cancel_event,
    )
    if log_cb:
        log_cb(f"[OCR模型] {rk} 就绪（{base}）")
    return m_path, p_path


def _find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


class OcrLlamaServer:
    """复用已有 llama-server.exe 启动多模态 OCR 模型（支持 --special 与 GPU 自动回退 CPU）。"""

    def __init__(
        self,
        cfg: AppConfig,
        model_path: str,
        mmproj_path: str,
        *,
        special_tokens: bool = False,
        ctx_size: int = 8192,
    ):
        self.cfg = cfg
        self.model_path = model_path
        self.mmproj_path = mmproj_path
        self.special_tokens = bool(special_tokens)
        self.ctx_size = max(2048, int(ctx_size or 8192))
        self.host = cfg.server_host or "127.0.0.1"
        self.port = _find_free_port(self.host)
        self.base_url = f"http://{self.host}:{self.port}"
        self.proc: Optional[subprocess.Popen] = None
        self.used_cpu_fallback = False

    def _launch_once(self, ngl: int, timeout_s: float, ctx_size: Optional[int] = None) -> bool:
        exe = self.cfg.llama_server_exe
        ctx = max(2048, int(ctx_size or self.ctx_size))
        cmd = [
            exe,
            "-m", self.model_path,
            "--mmproj", self.mmproj_path,
            "--host", self.host,
            "--port", str(self.port),
            "-ngl", str(ngl),
            "-c", str(ctx),
            "-np", "1",
            "-b", "1024",
            "-ub", "512",
            "-fa", "off",
            "--no-ui",
            "--log-disable",
        ]
        if self.special_tokens:
            cmd.append("--special")
        env = os.environ.copy()
        env["PATH"] = LLAMA_DIR + os.pathsep + env.get("PATH", "")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            cmd,
            cwd=LLAMA_DIR,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        t0 = time.time()
        health_url = f"{self.base_url}/health"
        with httpx.Client(timeout=2.0) as client:
            while time.time() - t0 < timeout_s:
                if self.proc.poll() is not None:
                    return False
                try:
                    if client.get(health_url).status_code == 200:
                        return True
                except Exception:
                    pass
                time.sleep(0.25)
        self.stop()
        return False

    def start(self, timeout_s: float = 90.0) -> str:
        exe = self.cfg.llama_server_exe
        if not os.path.isfile(exe):
            raise FileNotFoundError(f"未找到 llama-server.exe: {exe}，请先在「运行环境」部署引擎。")
        if not os.path.isfile(self.model_path) or not os.path.isfile(self.mmproj_path):
            raise FileNotFoundError("OCR 模型文件不完整，请先下载 OCR 模型。")
        atexit.register(self.stop)

        want_ngl = 0 if self.cfg.backend == "cpu" or int(self.cfg.gpu_layers) == 0 else int(self.cfg.gpu_layers)
        if self._launch_once(want_ngl, timeout_s, self.ctx_size):
            self.used_cpu_fallback = (want_ngl == 0)
            return self.base_url
        if want_ngl != 0 and self.ctx_size > 4096:
            if self._launch_once(want_ngl, timeout_s, 4096):
                self.used_cpu_fallback = False
                return self.base_url
        if want_ngl != 0:
            if self._launch_once(0, timeout_s, min(self.ctx_size, 4096)):
                self.used_cpu_fallback = True
                return self.base_url
        raise RuntimeError("OCR 视觉模型启动失败，请检查显存/内存余量及模型完整性。")

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def __enter__(self) -> "OcrLlamaServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


def _validate_image_file(image_path: str) -> str:
    if not image_path or not os.path.isfile(image_path):
        raise FileNotFoundError(f"找不到图片文件: {image_path}")
    ext = os.path.splitext(image_path)[1].lower()
    if ext not in SUPPORTED_IMAGE_EXTS:
        raise ValueError(f"不支持的图片格式 {ext}（仅支持 {', '.join(SUPPORTED_IMAGE_EXTS)}）")
    sz = os.path.getsize(image_path)
    if sz <= 0:
        raise ValueError("图片文件为空")
    if sz > MAX_IMAGE_BYTES:
        raise ValueError(f"图片文件过大（{sz / 1048576:.1f} MB，上限 32 MB）")
    return os.path.abspath(image_path)


def _strip_special_tokens(raw: str) -> str:
    return _SPECIAL_TOKEN_RE.sub("", raw or "")


def _clean_ocr_output(raw: str) -> List[str]:
    s = _strip_special_tokens(raw).strip()
    m = _FENCE_RE.match(s)
    if m:
        s = m.group(1).strip()
    s = _LOC_TOKEN_RE.sub("", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return [ln.strip() for ln in s.splitlines() if ln.strip()]


def _clamp(val: int, lo: int, hi: int) -> int:
    return lo if val < lo else (hi if val > hi else val)


def _is_vertical_box(text: str, bbox: Tuple[int, int, int, int]) -> bool:
    bw = max(1, bbox[2] - bbox[0])
    bh = max(1, bbox[3] - bbox[1])
    clean = re.sub(r"\s+", "", text or "")
    return bh > bw * 1.45 and len(clean) >= 2


def parse_paddle_spotting_output(raw: str, img_w: int, img_h: int) -> List[OcrLineBox]:
    """解析 PaddleOCR-VL 1.6 Spotting 输出中的四点坐标标签（<|LOC_n|> 或 <LOC_n>，0~1000 归一化）。"""
    if img_w <= 0 or img_h <= 0:
        return []
    s = _strip_special_tokens(raw).strip()
    m = _FENCE_RE.match(s)
    if m:
        s = m.group(1).strip()
    if not s or "LOC_" not in s:
        return []

    boxes: List[OcrLineBox] = []
    pos = 0
    for oct_m in _LOC_OCTET_RE.finditer(s):
        seg = s[pos:oct_m.start()]
        pos = oct_m.end()
        seg = _LOC_TOKEN_RE.sub("", seg).replace("\r", "\n")
        text = " ".join(ln.strip() for ln in seg.splitlines() if ln.strip()).strip()
        if not text:
            continue
        vals = [int(v) for v in _LOC_TOKEN_RE.findall(oct_m.group(0))]
        if len(vals) != 8:
            continue
        pts: List[Tuple[int, int]] = []
        for i in range(0, 8, 2):
            nx = max(0, min(1000, vals[i]))
            ny = max(0, min(1000, vals[i + 1]))
            px = _clamp(int(round(nx * img_w / 1000.0)), 0, img_w)
            py = _clamp(int(round(ny * img_h / 1000.0)), 0, img_h)
            pts.append((px, py))
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        bbox = (x1, y1, x2, y2)
        boxes.append(
            OcrLineBox(
                text=text,
                bbox=bbox,
                quad=tuple(pts),
                vertical=_is_vertical_box(text, bbox),
            )
        )
    return boxes


def _join_block_lines(texts: Sequence[str]) -> str:
    """智能拼接多行文本：去除英文行末断词连字符，中日文无多余空格，西文保留单空格。"""
    out = ""
    for raw in texts:
        cur = (raw or "").strip()
        if not cur:
            continue
        if not out:
            out = cur
            continue
        if re.search(r"[A-Za-z]-$", out) and re.match(r"^[A-Za-z]", cur):
            out = out[:-1] + cur
            continue
        prev_cjk = bool(_CJK_CHAR_RE.match(out[-1]))
        next_cjk = bool(_CJK_CHAR_RE.match(cur[0]))
        if prev_cjk or next_cjk:
            out = out + cur
        else:
            out = out + " " + cur
    return out


def _union_bbox(boxes: Sequence[Tuple[int, int, int, int]]) -> Tuple[int, int, int, int]:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _line_to_block(ln: OcrLineBox) -> OcrTextBlock:
    poly = ln.quad if len(ln.quad) >= 3 else (
        (ln.bbox[0], ln.bbox[1]),
        (ln.bbox[2], ln.bbox[1]),
        (ln.bbox[2], ln.bbox[3]),
        (ln.bbox[0], ln.bbox[3]),
    )
    return OcrTextBlock(
        lines=[ln],
        text=ln.text.strip(),
        bbox=ln.bbox,
        polygons=[poly],
        vertical=ln.vertical,
    )


def _merge_same_row_fragments(h_lines: List[OcrLineBox]) -> List[OcrLineBox]:
    if len(h_lines) <= 1:
        return h_lines
    ordered = sorted(h_lines, key=lambda b: (b.bbox[1], b.bbox[0]))
    merged: List[OcrLineBox] = []
    for cur in ordered:
        cx1, cy1, cx2, cy2 = cur.bbox
        ch = max(1, cy2 - cy1)
        c_mid = (cy1 + cy2) * 0.5
        placed = False
        for idx in range(len(merged) - 1, -1, -1):
            prev = merged[idx]
            px1, py1, px2, py2 = prev.bbox
            ph = max(1, py2 - py1)
            p_mid = (py1 + py2) * 0.5
            avg_h = (ph + ch) * 0.5
            if min(ph, ch) / max(ph, ch) < 0.55:
                continue
            if abs(c_mid - p_mid) > 0.45 * avg_h:
                continue
            gap = cx1 - px2 if cx1 >= px1 else px1 - cx2
            if -0.25 * avg_h <= gap <= 1.35 * avg_h:
                pair = sorted([prev, cur], key=lambda item: item.bbox[0])
                joined = _join_block_lines([pair[0].text, pair[1].text])
                nb = _union_bbox([prev.bbox, cur.bbox])
                merged[idx] = OcrLineBox(text=joined, bbox=nb, quad=(), vertical=False)
                placed = True
                break
        if not placed:
            merged.append(cur)
    return merged


def _sort_horizontal_blocks(blocks: List[OcrTextBlock]) -> List[OcrTextBlock]:
    if len(blocks) <= 1:
        return blocks
    ordered = sorted(blocks, key=lambda b: (b.bbox[1], b.bbox[0]))
    rows: List[List[OcrTextBlock]] = []
    for blk in ordered:
        y_mid = (blk.bbox[1] + blk.bbox[3]) * 0.5
        placed = False
        for row_items in rows:
            ref_h = max(1.0, sum((it.bbox[3] - it.bbox[1]) for it in row_items) / len(row_items))
            ref_mid = sum((it.bbox[1] + it.bbox[3]) * 0.5 for it in row_items) / len(row_items)
            if abs(y_mid - ref_mid) <= 0.6 * ref_h:
                row_items.append(blk)
                placed = True
                break
        if not placed:
            rows.append([blk])
    out: List[OcrTextBlock] = []
    for row_items in rows:
        out.extend(sorted(row_items, key=lambda b: b.bbox[0]))
    return out


def merge_ocr_boxes_into_blocks(line_boxes: Sequence[OcrLineBox]) -> List[OcrTextBlock]:
    """将 OCR 识别行按横/竖排几何规则聚类为语义块，保持自然阅读语序。"""
    if not line_boxes:
        return []
    h_lines = [b for b in line_boxes if not b.vertical and b.text.strip()]
    v_lines = [b for b in line_boxes if b.vertical and b.text.strip()]

    out_blocks: List[OcrTextBlock] = []

    # Step A: Horizontal lines -> same-row fragments -> paragraph blocks
    if h_lines:
        h_rows = _merge_same_row_fragments(h_lines)
        h_rows.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
        h_groups: List[List[OcrLineBox]] = []
        for ln in h_rows:
            bx1, by1, bx2, by2 = ln.bbox
            bh = max(1, by2 - by1)
            bw = max(1, bx2 - bx1)
            b_cx = (bx1 + bx2) * 0.5
            best_idx = -1
            best_gap = 10**9
            for g_idx, grp in enumerate(h_groups):
                last = grp[-1]
                lx1, ly1, lx2, ly2 = last.bbox
                lh = max(1, ly2 - ly1)
                avg_h = (lh + bh) * 0.5
                if min(lh, bh) / max(lh, bh) < 0.55:
                    continue
                if by1 < ly1 - 0.3 * avg_h:
                    continue
                v_gap = by1 - ly2
                if not (-0.25 * avg_h <= v_gap <= max(10.0, 0.90 * avg_h)):
                    continue
                gx1 = min(it.bbox[0] for it in grp)
                gx2 = max(it.bbox[2] for it in grp)
                gw = max(1, gx2 - gx1)
                g_cx = (gx1 + gx2) * 0.5
                overlap = min(gx2, bx2) - max(gx1, bx1)
                ov_ok = overlap >= 0.20 * min(gw, bw)
                left_ok = abs(bx1 - gx1) <= 1.5 * avg_h and overlap > -0.5 * avg_h
                ctr_ok = abs(b_cx - g_cx) <= 1.8 * avg_h and overlap > -0.5 * avg_h
                if (ov_ok or left_ok or ctr_ok) and v_gap < best_gap:
                    best_gap = v_gap
                    best_idx = g_idx
            if best_idx >= 0:
                h_groups[best_idx].append(ln)
            else:
                h_groups.append([ln])

        h_blocks: List[OcrTextBlock] = []
        for grp in h_groups:
            grp_sorted = sorted(grp, key=lambda b: (b.bbox[1], b.bbox[0]))
            polys = [
                it.quad if len(it.quad) >= 3 else (
                    (it.bbox[0], it.bbox[1]),
                    (it.bbox[2], it.bbox[1]),
                    (it.bbox[2], it.bbox[3]),
                    (it.bbox[0], it.bbox[3]),
                )
                for it in grp_sorted
            ]
            h_blocks.append(
                OcrTextBlock(
                    lines=grp_sorted,
                    text=_join_block_lines([it.text for it in grp_sorted]),
                    bbox=_union_bbox([it.bbox for it in grp_sorted]),
                    polygons=polys,
                    vertical=False,
                )
            )
        out_blocks.extend(_sort_horizontal_blocks(h_blocks))

    # Step B: Vertical columns (e.g. Japanese vertical speech bubbles, right-to-left)
    if v_lines:
        v_sorted = sorted(v_lines, key=lambda b: (-b.bbox[2], b.bbox[1]))
        v_groups: List[List[OcrLineBox]] = []
        for ln in v_sorted:
            bx1, by1, bx2, by2 = ln.bbox
            bw = max(1, bx2 - bx1)
            bh = max(1, by2 - by1)
            best_idx = -1
            best_gap = 10**9
            for g_idx, grp in enumerate(v_groups):
                last = grp[-1]
                lx1, ly1, lx2, ly2 = last.bbox
                lw = max(1, lx2 - lx1)
                avg_w = (lw + bw) * 0.5
                if min(lw, bw) / max(lw, bw) < 0.55:
                    continue
                h_gap = lx1 - bx2
                if not (-0.25 * avg_w <= h_gap <= max(10.0, 0.95 * avg_w)):
                    continue
                gy1 = min(it.bbox[1] for it in grp)
                gy2 = max(it.bbox[3] for it in grp)
                gh = max(1, gy2 - gy1)
                v_overlap = min(gy2, by2) - max(gy1, by1)
                if v_overlap >= 0.20 * min(gh, bh) and h_gap < best_gap:
                    best_gap = h_gap
                    best_idx = g_idx
            if best_idx >= 0:
                v_groups[best_idx].append(ln)
            else:
                v_groups.append([ln])

        v_blocks: List[OcrTextBlock] = []
        for grp in v_groups:
            grp_sorted = sorted(grp, key=lambda b: (-b.bbox[2], b.bbox[1]))
            polys = [
                it.quad if len(it.quad) >= 3 else (
                    (it.bbox[0], it.bbox[1]),
                    (it.bbox[2], it.bbox[1]),
                    (it.bbox[2], it.bbox[3]),
                    (it.bbox[0], it.bbox[3]),
                )
                for it in grp_sorted
            ]
            v_blocks.append(
                OcrTextBlock(
                    lines=grp_sorted,
                    text=_join_block_lines([it.text for it in grp_sorted]),
                    bbox=_union_bbox([it.bbox for it in grp_sorted]),
                    polygons=polys,
                    vertical=True,
                )
            )
        v_blocks.sort(key=lambda b: (-b.bbox[2], b.bbox[1]))
        out_blocks.extend(v_blocks)

    return out_blocks


def _prepare_image_for_vlm(abs_img: str) -> Tuple[str, int, int]:
    """读取图片尺寸，并将 WebP / 带 EXIF 旋转 / 异常模式转为标准 PNG data URI。"""
    ext = os.path.splitext(abs_img)[1].lower()
    try:
        from PIL import Image, ImageOps

        with Image.open(abs_img) as im:
            oriented = ImageOps.exif_transpose(im)
            w, h = oriented.size
            exif_rotated = (oriented is not im)
            need_png = exif_rotated or ext in (".webp", ".bmp") or oriented.mode not in ("RGB", "L")
            if need_png:
                buf = io.BytesIO()
                rgb = oriented.convert("RGB") if oriented.mode not in ("RGB", "L") else oriented
                rgb.save(buf, format="PNG")
                data_uri = f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"
                return data_uri, w, h
            with open(abs_img, "rb") as f:
                raw_bytes = f.read()
            mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
            return f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}", w, h
    except Exception:
        with open(abs_img, "rb") as f:
            img_bytes = f.read()
        mime, _ = mimetypes.guess_type(abs_img)
        if not mime or not mime.startswith("image/"):
            e_clean = ext.lstrip(".")
            mime = "image/jpeg" if e_clean in ("jpg", "jpeg") else f"image/{e_clean or 'png'}"
        return f"data:{mime};base64,{base64.b64encode(img_bytes).decode('ascii')}", 0, 0


def run_model_ocr(
    image_path: str,
    cfg: AppConfig,
    model_key: str = "PaddleOCR-VL-1.6",
    ocr_dir: Optional[str] = None,
    server: Optional[object] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    detect_boxes: bool = True,
    merge_lines: bool = True,
) -> OcrResult:
    abs_img = _validate_image_file(image_path)
    rk = resolve_ocr_model_key(model_key)
    spec = OCR_MODEL_CATALOG[rk]
    m_path, p_path = get_ocr_model_paths(rk, ocr_dir=ocr_dir)

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("已取消识别")

    t0 = time.perf_counter()
    data_uri, img_w, img_h = _prepare_image_for_vlm(abs_img)
    use_spotting = bool(detect_boxes and spec.get("supports_spotting") and spec.get("spotting_prompt"))
    prompt_txt = str(spec["spotting_prompt"]) if use_spotting else str(spec["prompt"])
    max_toks = 3072 if use_spotting else 1024

    def _query(base_url: str) -> str:
        payload = {
            "model": "local",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_uri}},
                        {"type": "text", "text": prompt_txt},
                    ],
                }
            ],
            "temperature": 0.0,
            "max_tokens": max_toks,
            "stream": False,
        }
        with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=15.0)) as client:
            resp = client.post(f"{base_url.rstrip('/')}/v1/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()
        return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""

    if server is not None:
        raw_out = _query(str(getattr(server, "base_url")))
    else:
        ok, status = is_ocr_model_ready(rk, ocr_dir=ocr_dir)
        if not ok:
            raise RuntimeError(f"OCR 模型尚未就绪：{status}")
        if log_cb:
            mode_lbl = "（定位+识别）" if use_spotting else ""
            log_cb(f"[OCR:模型] 正在启动 {rk}{mode_lbl} 识别引擎...")
        with OcrLlamaServer(
            cfg,
            m_path,
            p_path,
            special_tokens=use_spotting,
            ctx_size=8192 if use_spotting else 4096,
        ) as srv:
            if srv.used_cpu_fallback and log_cb:
                log_cb("[OCR:模型] 显存紧张，已自动回退 CPU 模式识别。")
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("已取消识别")
            raw_out = _query(srv.base_url)

    line_boxes: List[OcrLineBox] = []
    blocks: List[OcrTextBlock] = []
    if use_spotting and img_w > 0 and img_h > 0:
        line_boxes = parse_paddle_spotting_output(raw_out, img_w, img_h)
        if line_boxes:
            blocks = merge_ocr_boxes_into_blocks(line_boxes) if merge_lines else [_line_to_block(b) for b in line_boxes]

    if blocks:
        lines = [blk.text for blk in blocks]
    else:
        lines = _clean_ocr_output(raw_out)
    text = "\n".join(lines)
    dt = time.perf_counter() - t0
    if log_cb:
        extra = f"，{len(blocks)} 个文本块" if blocks else ""
        log_cb(f"[OCR:模型] {rk} 识别完成：{len(lines)} 行{extra}（{dt:.2f}s）")
    return OcrResult(
        route="model",
        engine_label=rk,
        language="auto",
        text=text,
        lines=lines,
        elapsed_s=dt,
        image_size=(img_w, img_h),
        line_boxes=line_boxes,
        blocks=blocks,
    )


def _hidden_ps_kwargs() -> dict:
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
    return kwargs


def _run_powershell(script: str, env_extra: Optional[Dict[str, str]] = None, timeout_s: float = 20.0) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        **_hidden_ps_kwargs(),
    )


def list_windows_ocr_languages(timeout_s: float = 10.0) -> List[Tuple[str, str]]:
    if sys.platform != "win32":
        return []
    ps = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null; "
        "$items = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | "
        "ForEach-Object { @{ tag = $_.LanguageTag; name = $_.DisplayName } }); "
        "ConvertTo-Json -InputObject $items -Compress"
    )
    try:
        proc = _run_powershell(ps, timeout_s=timeout_s)
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        raw = json.loads(proc.stdout.strip())
        if isinstance(raw, dict):
            raw = [raw]
        out: List[Tuple[str, str]] = []
        if isinstance(raw, list):
            for it in raw:
                if isinstance(it, dict) and it.get("tag"):
                    out.append((str(it["tag"]), str(it.get("name") or it["tag"])))
        return out
    except Exception:
        return []


def find_matching_win_ocr_tag(requested_tag: str, installed: Sequence[Tuple[str, str]]) -> Optional[str]:
    req = (requested_tag or "").strip().lower()
    if not req:
        return None
    for tag, _name in installed:
        if tag.lower() == req:
            return tag
    req_prefix = req.split("-", 1)[0]
    for tag, _name in installed:
        if tag.lower().split("-", 1)[0] == req_prefix:
            return tag
    return None


def win_lang_code_from_tag(lang_tag: str) -> str:
    info = _WIN_LANG_INFO.get((lang_tag or "").strip().lower())
    if info:
        return info[2]
    prefix = (lang_tag or "").strip().lower().split("-", 1)[0]
    if prefix in ("ja", "en", "ko", "ru", "fr", "de", "es", "zh", "pt", "it"):
        return prefix
    return "auto"


def build_windows_ocr_install_guide(lang_tag: str) -> str:
    info = _WIN_LANG_INFO.get((lang_tag or "").strip().lower())
    label = info[0] if info else lang_tag
    cap = info[1] if info else f"Language.OCR~~~{lang_tag}~0.0.1.0"
    return (
        f"当前 Windows 系统尚未安装「{label}」离线 OCR 语言包。\n\n"
        "安装方式（任选其一，安装完成后点击「重新检测」即可离线使用）：\n"
        "1. 图形设置（推荐，无需手输命令）：\n"
        "   点击「打开 Windows 语言设置」（ms-settings:regionlanguage）→ 添加语言\n"
        f"   → 搜索并安装「{label.split(' ')[0]}」语言包（会自动附带离线手写/OCR 组件）。\n"
        "2. 管理员 PowerShell 快捷安装：\n"
        f"   Add-WindowsCapability -Online -Name {cap}\n\n"
        "提示：系统自带 OCR 免下载大模型，但对日文竖排/描边艺术字识别率弱于专用 OCR 模型；\n"
        "若识别效果不理想，可随时切回「专用本地 OCR 模型」路线。"
    )


def open_windows_language_settings() -> bool:
    if sys.platform != "win32":
        return False
    try:
        os.startfile("ms-settings:regionlanguage")  # type: ignore[attr-defined]
        return True
    except OSError:
        return False


def _normalize_win_ocr_line(line: str, lang_code: str) -> str:
    s = (line or "").strip()
    if lang_code in ("ja", "zh") and s:
        s = _CJK_SPACE_RE.sub("", s)
    return s


def run_windows_ocr(
    image_path: str,
    lang_tag: str = "ja-JP",
    timeout_s: float = 30.0,
    log_cb: Optional[Callable[[str], None]] = None,
    merge_lines: bool = True,
) -> OcrResult:
    if sys.platform != "win32":
        raise RuntimeError("Windows 系统离线 OCR 仅支持 Windows 平台。")
    abs_img = _validate_image_file(image_path)
    t0 = time.perf_counter()

    installed = list_windows_ocr_languages()
    matched = find_matching_win_ocr_tag(lang_tag, installed)
    if not matched:
        raise WindowsOcrLanguageMissingError(
            lang_tag=lang_tag,
            installed_tags=[t for t, _ in installed],
            guide_text=build_windows_ocr_install_guide(lang_tag),
        )

    ps = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | "
        "Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and "
        "$_.GetParameters()[0].ParameterType.Name -like 'IAsyncOperation*' })[0]; "
        "function Await($op, $t) { $asTaskGeneric.MakeGenericMethod($t).Invoke($null, @($op)).GetAwaiter().GetResult() }; "
        "[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null; "
        "[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null; "
        "[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null; "
        "[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null; "
        "$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:LGT_OCR_IMG)) ([Windows.Storage.StorageFile]); "
        "$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]); "
        "try { "
        "$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
        "$sbmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
        "$lang = New-Object Windows.Globalization.Language($env:LGT_OCR_LANG); "
        "$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang); "
        "if ($null -eq $eng) { throw 'OCR engine unavailable for language' }; "
        "$res = Await ($eng.RecognizeAsync($sbmp)) ([Windows.Media.Ocr.OcrResult]); "
        "$lines = @($res.Lines | ForEach-Object { "
        "$ws = @($_.Words); "
        "$minx = 999999; $miny = 999999; $maxx = 0; $maxy = 0; "
        "foreach ($wd in $ws) { "
        "$r = $wd.BoundingRect; "
        "if ($r.X -lt $minx) { $minx = $r.X }; "
        "if ($r.Y -lt $miny) { $miny = $r.Y }; "
        "if (($r.X + $r.Width) -gt $maxx) { $maxx = $r.X + $r.Width }; "
        "if (($r.Y + $r.Height) -gt $maxy) { $maxy = $r.Y + $r.Height } "
        "}; "
        "if ($ws.Count -eq 0) { $minx = 0; $miny = 0; $maxx = 0; $maxy = 0 }; "
        "@{ text = $_.Text; x = [int][Math]::Floor($minx); y = [int][Math]::Floor($miny); "
        "w = [int][Math]::Ceiling([Math]::Max(0, $maxx - $minx)); h = [int][Math]::Ceiling([Math]::Max(0, $maxy - $miny)) } "
        "}); "
        "$out = @{ width = [int]$sbmp.PixelWidth; height = [int]$sbmp.PixelHeight; lines = $lines }; "
        "ConvertTo-Json -InputObject $out -Depth 4 -Compress "
        "} finally { $stream.Dispose() }"
    )
    proc = _run_powershell(
        ps,
        env_extra={"LGT_OCR_IMG": abs_img, "LGT_OCR_LANG": matched},
        timeout_s=timeout_s,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"Windows 离线 OCR 执行失败: {err}")

    lang_code = win_lang_code_from_tag(matched)
    raw_json = proc.stdout.strip()
    img_w, img_h = 0, 0
    line_boxes: List[OcrLineBox] = []
    raw_texts: List[str] = []
    if raw_json:
        obj = json.loads(raw_json)
        if isinstance(obj, dict) and "lines" in obj:
            img_w = int(obj.get("width") or 0)
            img_h = int(obj.get("height") or 0)
            items = obj.get("lines") or []
            if isinstance(items, dict):
                items = [items]
            for it in items:
                if not isinstance(it, dict):
                    continue
                txt = _normalize_win_ocr_line(str(it.get("text") or ""), lang_code)
                if not txt:
                    continue
                raw_texts.append(txt)
                x = max(0, int(it.get("x") or 0))
                y = max(0, int(it.get("y") or 0))
                w = int(it.get("w") or 0)
                h = int(it.get("h") or 0)
                if w >= 2 and h >= 2:
                    bbox = (x, y, x + w, y + h)
                    quad = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
                    line_boxes.append(
                        OcrLineBox(
                            text=txt,
                            bbox=bbox,
                            quad=quad,
                            vertical=_is_vertical_box(txt, bbox),
                        )
                    )
        elif isinstance(obj, str):
            txt = _normalize_win_ocr_line(obj, lang_code)
            if txt:
                raw_texts.append(txt)
        elif isinstance(obj, list):
            for x in obj:
                if x is not None:
                    txt = _normalize_win_ocr_line(str(x), lang_code)
                    if txt:
                        raw_texts.append(txt)

    blocks: List[OcrTextBlock] = []
    if line_boxes:
        blocks = merge_ocr_boxes_into_blocks(line_boxes) if merge_lines else [_line_to_block(b) for b in line_boxes]
    lines = [blk.text for blk in blocks] if blocks else raw_texts
    text = "\n".join(lines)
    dt = time.perf_counter() - t0
    if log_cb:
        extra = f"，{len(blocks)} 个文本块" if blocks else ""
        log_cb(f"[OCR:Windows] {matched} 识别完成：{len(lines)} 行{extra}（{dt:.2f}s）")
    return OcrResult(
        route="windows",
        engine_label=f"Windows OCR ({matched})",
        language=lang_code,
        text=text,
        lines=lines,
        elapsed_s=dt,
        image_size=(img_w, img_h),
        line_boxes=line_boxes,
        blocks=blocks,
    )


def save_clipboard_image_to_png(dest_dir: Optional[str] = None) -> Optional[str]:
    out_dir = os.path.abspath(dest_dir or OCR_CLIP_DIR)
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, f"clip_{int(time.time() * 1000)}.png")
    try:
        from PIL import Image, ImageGrab, ImageOps

        grabbed = ImageGrab.grabclipboard()
        if isinstance(grabbed, Image.Image):
            ImageOps.exif_transpose(grabbed).save(out_png, format="PNG")
            if os.path.isfile(out_png):
                return out_png
        elif isinstance(grabbed, list):
            for item in grabbed:
                if isinstance(item, str) and os.path.isfile(item) and os.path.splitext(item)[1].lower() in SUPPORTED_IMAGE_EXTS:
                    with Image.open(item) as im:
                        ImageOps.exif_transpose(im).save(out_png, format="PNG")
                    if os.path.isfile(out_png):
                        return out_png
    except Exception:
        pass
    if sys.platform != "win32":
        return None
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$img = [System.Windows.Forms.Clipboard]::GetImage(); "
        "if ($null -eq $img) { Write-Output 'NO_IMAGE'; exit 0 }; "
        "$img.Save($env:LGT_CLIP_OUT, [System.Drawing.Imaging.ImageFormat]::Png); "
        "$img.Dispose(); "
        "Write-Output 'OK'"
    )
    try:
        proc = _run_powershell(ps, env_extra={"LGT_CLIP_OUT": out_png}, timeout_s=10.0)
        if proc.returncode == 0 and "OK" in (proc.stdout or "") and os.path.isfile(out_png):
            return out_png
    except Exception:
        pass
    return None


def copy_image_to_clipboard(image_path: str) -> bool:
    if sys.platform != "win32" or not image_path or not os.path.isfile(image_path):
        return False
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$img = [System.Drawing.Image]::FromFile($env:LGT_CLIP_IN); "
        "try { [System.Windows.Forms.Clipboard]::SetImage($img); Write-Output 'OK' } "
        "finally { $img.Dispose() }"
    )
    env = os.environ.copy()
    env["LGT_CLIP_IN"] = os.path.abspath(image_path)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", ps],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10.0,
            **_hidden_ps_kwargs(),
        )
        return proc.returncode == 0 and "OK" in (proc.stdout or "")
    except Exception:
        return False


def make_tk_preview_png(
    image_path: str,
    dest_png: str,
    max_w: int = 380,
    max_h: int = 150,
) -> Optional[Tuple[str, int, int]]:
    if not image_path or not os.path.isfile(image_path):
        return None
    os.makedirs(os.path.dirname(os.path.abspath(dest_png)), exist_ok=True)
    try:
        from PIL import Image, ImageOps

        with Image.open(image_path) as im:
            oriented = ImageOps.exif_transpose(im)
            ow, oh = oriented.size
            thumb = oriented.copy()
            if thumb.mode not in ("RGB", "RGBA"):
                thumb = thumb.convert("RGBA" if "A" in thumb.getbands() else "RGB")
            thumb.thumbnail((max(1, int(max_w)), max(1, int(max_h))), Image.Resampling.LANCZOS)
            thumb.save(dest_png, format="PNG")
            return dest_png, ow, oh
    except Exception:
        pass
    if sys.platform != "win32":
        return (image_path, 0, 0) if image_path.lower().endswith(".png") else None
    ps = (
        "Add-Type -AssemblyName System.Drawing; "
        "$src = [System.Drawing.Image]::FromFile($env:LGT_PV_IN); "
        "try { "
        "$ow = $src.Width; $oh = $src.Height; "
        "$mw = [int]$env:LGT_PV_W; $mh = [int]$env:LGT_PV_H; "
        "$scale = [Math]::Min(1.0, [Math]::Min($mw / [double]$ow, $mh / [double]$oh)); "
        "$nw = [Math]::Max(1, [int][Math]::Round($ow * $scale)); "
        "$nh = [Math]::Max(1, [int][Math]::Round($oh * $scale)); "
        "$bmp = New-Object System.Drawing.Bitmap($nw, $nh); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic; "
        "$g.DrawImage($src, 0, 0, $nw, $nh); "
        "$bmp.Save($env:LGT_PV_OUT, [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose(); "
        "Write-Output ($ow.ToString() + 'x' + $oh.ToString()) "
        "} finally { $src.Dispose() }"
    )
    try:
        proc = _run_powershell(
            ps,
            env_extra={
                "LGT_PV_IN": os.path.abspath(image_path),
                "LGT_PV_OUT": os.path.abspath(dest_png),
                "LGT_PV_W": str(max_w),
                "LGT_PV_H": str(max_h),
            },
            timeout_s=10.0,
        )
        if proc.returncode == 0 and os.path.isfile(dest_png):
            dims = (proc.stdout or "").strip().splitlines()[-1] if (proc.stdout or "").strip() else ""
            if "x" in dims:
                w_s, h_s = dims.split("x", 1)
                return dest_png, int(w_s), int(h_s)
            return dest_png, 0, 0
    except Exception:
        pass
    return (image_path, 0, 0) if image_path.lower().endswith(".png") else None


def _detect_ocr_primary_lang(lines: Sequence[str], forced_lang: str = "auto") -> str:
    fl = (forced_lang or "auto").strip().lower()
    if fl and fl != "auto":
        return fl
    votes: Dict[str, int] = {}
    for ln in lines:
        lang, _conf = classify_raw_lang(ln)
        if lang in ("ja", "en", "ko", "ru", "fr", "de", "es", "pt", "it"):
            votes[lang] = votes.get(lang, 0) + 1
    if votes:
        return max(votes.items(), key=lambda kv: kv[1])[0]
    joined = "".join(lines)
    if any(0x3040 <= ord(c) <= 0x30FF for c in joined):
        return "ja"
    return "en"


def translate_ocr_text(
    ocr_text: str,
    cfg: AppConfig,
    source_lang: str = "auto",
    log_cb: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[str, str]:
    raw_lines = [ln.strip() for ln in (ocr_text or "").replace("\r\n", "\n").replace("\r", "\n").splitlines()]
    non_empty = [ln for ln in raw_lines if ln]
    if not non_empty:
        return "", ""

    glossary = Glossary.load(cfg.glossary_abs_path)
    primary_lang = _detect_ocr_primary_lang(non_empty, forced_lang=source_lang)

    async def _run_all(base_url: str, is_external: bool, api_key: str, model_name: str, eff_cfg: AppConfig) -> List[str]:
        limits = httpx.Limits(max_connections=4, max_keepalive_connections=4)
        timeout = httpx.Timeout(connect=10.0, read=max(30.0, float(eff_cfg.external_api_timeout or 60.0)), write=10.0, pool=15.0)
        out: List[str] = []
        recent: List[str] = []
        async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
            for ln in raw_lines:
                if cancel_event and cancel_event.is_set():
                    out.append(ln)
                    continue
                if not ln:
                    out.append("")
                    continue
                ex = glossary.match_exact(ln)
                if ex is not None:
                    out.append(ex)
                    recent.append(ln)
                    continue
                zh, ok, _reason, _toks = await translate_one(
                    client,
                    normalize_openai_chat_url(base_url) if is_external else f"{base_url.rstrip('/')}/v1/chat/completions",
                    ln,
                    primary_lang,
                    glossary,
                    eff_cfg,
                    context_lines=recent[-2:] if eff_cfg.context_mode else None,
                    is_external=is_external,
                    api_key=api_key,
                    model_name=model_name,
                )
                out.append(zh if ok and zh else ln)
                recent.append(ln)
        return out

    if cfg.api_mode == "external":
        if not cfg.external_api_base_url or not cfg.external_api_model:
            raise RuntimeError("当前处于外部 API 模式，请先配置外部 API Base URL 与模型名称。")
        model_label = cfg.external_api_model
        if log_cb:
            log_cb(f"[OCR:翻译] 使用外部 API ({model_label}) 翻译 {len(non_empty)} 行...")
        translated_lines = asyncio.run(
            _run_all(
                cfg.external_api_base_url,
                True,
                resolve_external_api_key(cfg),
                model_label,
                cfg,
            )
        )
        return "\n".join(translated_lines), model_label

    ready, local_model_path = resolve_available_local_model(cfg)
    if not ready:
        raise RuntimeError("未检测到可用本地翻译模型，请先在「运行环境」部署模型。")
    light_cfg = dataclasses.replace(
        cfg,
        model_path=local_model_path,
        auto_vram=False,
        parallel_slots=4,
        ctx_size=4096,
        ubatch_size=512,
    )
    model_label = os.path.basename(local_model_path)
    if log_cb:
        log_cb(f"[OCR:翻译] 启动本地翻译模型 ({model_label}) 翻译 {len(non_empty)} 行...")
    with LlamaServer(light_cfg) as srv:
        translated_lines = asyncio.run(_run_all(srv.base_url, False, "", "local", light_cfg))
    return "\n".join(translated_lines), model_label


def translate_ocr_blocks(
    blocks: Sequence[OcrTextBlock],
    cfg: AppConfig,
    source_lang: str = "auto",
    log_cb: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[List[OcrTextBlock], str, str]:
    """按块顺序翻译并保持一一对应关系，返回 (更新后的块列表, 拼装译文文本, 模型名)。"""
    if not blocks:
        return [], "", ""
    joined_src = "\n".join((b.text or "").replace("\r", " ").replace("\n", " ").strip() for b in blocks)
    zh_text, model_label = translate_ocr_text(
        joined_src,
        cfg,
        source_lang=source_lang,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )
    zh_lines = zh_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    updated: List[OcrTextBlock] = []
    for idx, blk in enumerate(blocks):
        tr = zh_lines[idx].strip() if idx < len(zh_lines) else blk.text
        updated.append(dataclasses.replace(blk, translated=tr or blk.text))
    return updated, "\n".join(b.translated for b in updated), model_label
