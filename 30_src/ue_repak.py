# -*- coding: utf-8 -*-
"""Unreal Engine 第二期可选外部工具封装：33Turbo 按需拉取 MIT 许可的 Rust repak.exe（MITNC-1.0）。

安全约束：
- 固定官方发行版 URL 与压缩包 / 可执行文件双重 SHA-256 白名单校验，绝不打入 EXE 本体。
- 用户提供的 AES-256 Key 仅在内存中通过子进程参数透传，绝不写入日志或默认 config.json。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from typing import Callable, List, Optional, Sequence, Tuple

import httpx

from .config import ROOT

REPAK_VERSION = "v0.2.3"
REPAK_ZIP_NAME = "repak_cli-x86_64-pc-windows-msvc.zip"
REPAK_ZIP_SHA256 = "6720d602144d75df477a99d5bedb6ea780997546afc335901d4937cafeaa73fa"
REPAK_EXE_NAME = "repak.exe"
REPAK_EXE_SHA256 = "fcd538e5994b9bb833622d425ae346f4e0692f02d4b0025114a559f9b6286022"
REPAK_TOOLS_DIR = os.path.join(ROOT, "20_env", "tools")

REPAK_DOWNLOAD_URLS: Tuple[str, ...] = (
    f"https://github.com/trumank/repak/releases/download/{REPAK_VERSION}/{REPAK_ZIP_NAME}",
    f"https://gh-proxy.org/https://github.com/trumank/repak/releases/download/{REPAK_VERSION}/{REPAK_ZIP_NAME}",
    f"https://gh-proxy.com/https://github.com/trumank/repak/releases/download/{REPAK_VERSION}/{REPAK_ZIP_NAME}",
    f"https://ghfast.top/https://github.com/trumank/repak/releases/download/{REPAK_VERSION}/{REPAK_ZIP_NAME}",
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


def _hidden_subprocess_kwargs() -> dict:
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
    return kwargs


def _safe_extract_repak_from_zip(zip_path: str, dest_exe: str) -> bool:
    tmp_dir = tempfile.mkdtemp(prefix=".lgt_repak_")
    try:
        real_root = os.path.realpath(tmp_dir)
        extracted_exe: Optional[str] = None
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                norm = info.filename.replace("\\", "/")
                if norm.startswith("/") or ".." in norm.split("/"):
                    raise ValueError(f"Zip Slip 拦截: {info.filename}")
                target = os.path.realpath(os.path.join(real_root, norm))
                if os.path.commonpath([real_root, target]) != real_root:
                    raise ValueError(f"Zip Slip 越界拦截: {info.filename}")
                if os.path.basename(norm).lower() == REPAK_EXE_NAME.lower() and not info.is_dir():
                    out_fp = os.path.join(real_root, REPAK_EXE_NAME)
                    with zf.open(info, "r") as src, open(out_fp, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    extracted_exe = out_fp
                    break
        if not extracted_exe or not os.path.isfile(extracted_exe):
            return False
        if _sha256_file(extracted_exe) != REPAK_EXE_SHA256:
            return False
        os.makedirs(os.path.dirname(os.path.abspath(dest_exe)), exist_ok=True)
        staged = dest_exe + ".tmp"
        shutil.copy2(extracted_exe, staged)
        os.replace(staged, dest_exe)
        return True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def find_existing_repak(tools_dir: Optional[str] = None) -> Optional[str]:
    tdir = os.path.abspath(tools_dir or REPAK_TOOLS_DIR)
    cand = os.path.join(tdir, REPAK_EXE_NAME)
    try:
        if os.path.isfile(cand) and _sha256_file(cand) == REPAK_EXE_SHA256:
            return cand
    except OSError:
        pass
    return None


def ensure_repak_exe(
    tools_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """通过 33Turbo（SHA-256 双重校验）按需缓存 MIT 许可的 repak.exe。"""
    if sys.platform != "win32":
        return None
    existing = find_existing_repak(tools_dir=tools_dir)
    if existing:
        return existing
    if os.environ.get("LGT_NO_REPAK_DOWNLOAD") == "1":
        return None
    if cancel_event and cancel_event.is_set():
        return None

    tdir = os.path.abspath(tools_dir or REPAK_TOOLS_DIR)
    os.makedirs(tdir, exist_ok=True)
    dest_exe = os.path.join(tdir, REPAK_EXE_NAME)

    if log_cb:
        log_cb(f"[UE] 正在按需获取开源工具 repak {REPAK_VERSION}（约 1.9 MB，MIT 许可）...")

    with tempfile.TemporaryDirectory(prefix=".lgt_repak_dl_", dir=tdir) as td:
        zp = os.path.join(td, REPAK_ZIP_NAME)
        downloaded = False
        try:
            from .turbo_dl import download_with_33turbo

            downloaded = download_with_33turbo(
                REPAK_DOWNLOAD_URLS,
                zp,
                expected_sha256=REPAK_ZIP_SHA256,
                threads=8,
                tools_dir=tdir,
                log_cb=log_cb,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
        except Exception as exc:
            if cancel_event and cancel_event.is_set():
                raise
            if log_cb:
                log_cb(f"[UE] 33Turbo 拉取 repak 失败（{exc}），尝试内置通道...")
            downloaded = False

        if not downloaded:
            if cancel_event and cancel_event.is_set():
                return None
            part = zp + ".part"
            for url in REPAK_DOWNLOAD_URLS:
                if cancel_event and cancel_event.is_set():
                    return None
                try:
                    with httpx.stream("GET", url, timeout=60.0, follow_redirects=True) as resp:
                        resp.raise_for_status()
                        h = hashlib.sha256()
                        with open(part, "wb") as f:
                            for chunk in resp.iter_bytes(65536):
                                if cancel_event and cancel_event.is_set():
                                    raise RuntimeError("用户取消下载")
                                f.write(chunk)
                                h.update(chunk)
                    actual = h.hexdigest().lower()
                    if actual != REPAK_ZIP_SHA256:
                        if log_cb:
                            log_cb(f"[安全拦截] {REPAK_ZIP_NAME} SHA-256 不匹配，已丢弃并切换下一源")
                        if os.path.isfile(part):
                            os.remove(part)
                        continue
                    os.replace(part, zp)
                    downloaded = True
                    break
                except Exception as exc:
                    if os.path.isfile(part):
                        try:
                            os.remove(part)
                        except OSError:
                            pass
                    if cancel_event and cancel_event.is_set():
                        raise
                    if log_cb:
                        log_cb(f"[UE] repak 下载源不可用（{exc}），尝试下一源...")

        if not downloaded or not os.path.isfile(zp):
            return None
        if _sha256_file(zp) != REPAK_ZIP_SHA256:
            return None
        if not _safe_extract_repak_from_zip(zp, dest_exe):
            if log_cb:
                log_cb("[安全拦截] repak.exe 校验失败，已丢弃。")
            return None

    if log_cb:
        log_cb(f"[UE] repak {REPAK_VERSION} 就绪（SHA-256 校验通过）")
    return dest_exe


def _build_repak_base_cmd(repak_exe: str, aes_key: Optional[str] = None) -> List[str]:
    cmd = [repak_exe]
    clean_key = (aes_key or "").strip()
    if clean_key:
        cmd.extend(["--aes-key", clean_key])
    return cmd


def _resolve_repak_exe(repak_exe: Optional[str]) -> str:
    exe = repak_exe or find_existing_repak()
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("未找到通过校验的 repak.exe")
    return exe


def repak_list(
    pak_path: str,
    aes_key: Optional[str] = None,
    repak_exe: Optional[str] = None,
) -> List[str]:
    exe = _resolve_repak_exe(repak_exe)
    cmd = _build_repak_base_cmd(exe, aes_key) + ["list", pak_path]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        if aes_key:
            err = err.replace(aes_key.strip(), "***")
        raise RuntimeError(f"repak list 失败 (rc={proc.returncode}): {err}")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def repak_unpack_selected(
    pak_path: str,
    out_dir: str,
    include_entries: Sequence[str],
    aes_key: Optional[str] = None,
    repak_exe: Optional[str] = None,
) -> None:
    exe = _resolve_repak_exe(repak_exe)
    os.makedirs(out_dir, exist_ok=True)
    cmd = _build_repak_base_cmd(exe, aes_key) + [
        "unpack", "-o", out_dir, "-f", "-q",
    ]
    for inc in include_entries:
        cmd.extend(["-i", inc])
    cmd.append(pak_path)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        if aes_key:
            err = err.replace(aes_key.strip(), "***")
        raise RuntimeError(f"repak unpack 失败 (rc={proc.returncode}): {err}")


def repak_get_bytes(
    pak_path: str,
    entry_path: str,
    aes_key: Optional[str] = None,
    repak_exe: Optional[str] = None,
) -> bytes:
    """读取 .pak 内单个文件原始字节（通过临时目录 unpack 精准兼容各种前缀与 Oodle/AES）。"""
    exe = _resolve_repak_exe(repak_exe)
    norm = entry_path.replace("\\", "/").lstrip("/")
    with tempfile.TemporaryDirectory(prefix=".lgt_ue_get_") as td:
        cmd = _build_repak_base_cmd(exe, aes_key) + ["get", pak_path, norm]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=120,
            **_hidden_subprocess_kwargs(),
        )
        if proc.returncode == 0:
            return proc.stdout
        # 回退至 unpack -i 精准匹配
        repak_unpack_selected(pak_path, td, [norm, f"**/{os.path.basename(norm)}"], aes_key=aes_key, repak_exe=exe)
        for root, _ds, fs in os.walk(td):
            for fn in fs:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, td).replace("\\", "/")
                if rel.lower() == norm.lower() or rel.lower().endswith("/" + norm.lower()):
                    with open(full, "rb") as rf:
                        return rf.read()
        raise FileNotFoundError(f"repak 未能解出目标文件: {norm}")
