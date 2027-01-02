# -*- coding: utf-8 -*-
"""33Turbo v1.7.0 (STB) 静默多连接下载调度模块（无黑窗 / 不写注册表 / 不驻留后台 / 多镜像并联分片 / SHA-256 双重校验 / 无感回退）。"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tempfile
import uuid
from typing import Callable, List, Optional, Sequence, Tuple

import httpx

from .config import ROOT

STALL_SECONDS = 180.0
TURBO_VERSION = "v1.7.0"
TURBO_EXE_NAME = "33Turbo.exe"
TURBO_EXPECTED_SHA256 = "fc027fb11cdfd7387226efd562211fc44eef5f72384aa597ca093f93f3a338c1"
TURBO_TOOLS_DIR = os.path.join(ROOT, "20_env", "tools")

TURBO_DOWNLOAD_URLS: Tuple[str, ...] = (
    f"https://github.com/SELER33/33Turbo/releases/download/{TURBO_VERSION}/{TURBO_EXE_NAME}",
    f"https://ghfast.top/https://github.com/SELER33/33Turbo/releases/download/{TURBO_VERSION}/{TURBO_EXE_NAME}",
    f"https://gh-proxy.org/https://github.com/SELER33/33Turbo/releases/download/{TURBO_VERSION}/{TURBO_EXE_NAME}",
    f"https://gh-proxy.com/https://github.com/SELER33/33Turbo/releases/download/{TURBO_VERSION}/{TURBO_EXE_NAME}",
)

_PROGRESS_RE = re.compile(
    r"\[\s*(\d+(?:\.\d+)?)%\s*\]\s*([^|\r\n]+)\|\s*([^|\r\n]+)(?:\|\s*(线程\s*\d+/\d+))?"
)
_PCT_ONLY_RE = re.compile(r"\[\s*(\d+(?:\.\d+)?)%\s*\]")


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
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


def parse_33turbo_progress(segment: str, display_name: str) -> Optional[Tuple[float, str]]:
    s = segment.strip()
    if not s:
        return None
    if "SHA-256 OK" in s:
        return 0.99, f"[33Turbo] {display_name} SHA-256 校验通过"
    if "完成！保存至:" in s:
        return 0.995, f"[33Turbo] {display_name} 写入与磁盘同步完成"
    m = _PROGRESS_RE.search(s)
    if m:
        pct = max(0.0, min(100.0, float(m.group(1))))
        size_txt = m.group(2).strip()
        spd_txt = m.group(3).strip()
        thr_txt = (m.group(4) or "").strip()
        detail = f"{spd_txt} · {thr_txt}" if thr_txt else spd_txt
        return pct / 100.0, f"[33Turbo] {display_name} {size_txt} ({detail})"
    m2 = _PCT_ONLY_RE.search(s)
    if m2:
        pct = max(0.0, min(100.0, float(m2.group(1))))
        return pct / 100.0, f"[33Turbo] {display_name} {pct:.1f}%"
    return None


def find_existing_33turbo(tools_dir: Optional[str] = None) -> Optional[str]:
    tdir = os.path.abspath(tools_dir or TURBO_TOOLS_DIR)
    local_exe = os.path.join(tdir, TURBO_EXE_NAME)
    for path in (local_exe, shutil.which(TURBO_EXE_NAME)):
        try:
            if path and os.path.isfile(path) and _sha256_file(path) == TURBO_EXPECTED_SHA256:
                return os.path.abspath(path)
        except OSError:
            continue
    return None


def ensure_33turbo_exe(
    tools_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    if sys.platform != "win32":
        return None
    existing = find_existing_33turbo(tools_dir=tools_dir)
    if existing:
        return existing

    tdir = os.path.abspath(tools_dir or TURBO_TOOLS_DIR)
    os.makedirs(tdir, exist_ok=True)
    dest = os.path.join(tdir, TURBO_EXE_NAME)
    part = dest + "." + uuid.uuid4().hex + ".part"

    headers = {"User-Agent": "LocalGameTranslator/2.6"}
    for url in TURBO_DOWNLOAD_URLS:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消下载")
        if log_cb:
            log_cb(f"[33Turbo] 首次引导高速下载引擎 ({TURBO_VERSION}): {url}")
        try:
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(15.0, read=45.0)) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    with open(part, "wb") as wf:
                        for chunk in resp.iter_bytes(chunk_size=131072):
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("用户取消下载")
                            if chunk:
                                wf.write(chunk)
                                done += len(chunk)
                                if progress_cb and total > 0:
                                    progress_cb(
                                        min(0.95, done / total),
                                        f"正在引导 33Turbo {TURBO_VERSION} ({done/1048576:.1f}/{total/1048576:.1f} MB)...",
                                    )
            actual = _sha256_file(part)
            if actual != TURBO_EXPECTED_SHA256:
                try:
                    os.remove(part)
                except OSError:
                    pass
                if log_cb:
                    log_cb(f"[安全拦截] 33Turbo.exe SHA-256 不匹配（实际 {actual[:12]}...），已删除并切换下一源")
                continue
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户取消下载")
            os.replace(part, dest)
            if log_cb:
                log_cb(f"[33Turbo] {TURBO_VERSION} 就绪并校验通过（零注册表/零驻留纯 CLI 模式）")
            return dest
        except Exception as e:
            if os.path.isfile(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            if cancel_event and cancel_event.is_set():
                raise
            if log_cb:
                log_cb(f"[33Turbo] 引导源不可用 ({e})，尝试下一源...")

    if log_cb:
        log_cb("[33Turbo] 暂时无法获取 33Turbo 引擎，将自动无感回退至内置多线程下载器。")
    return None


def download_with_33turbo(
    urls: Sequence[str],
    dest: str,
    expected_sha256: Optional[str] = None,
    threads: int = 32,
    tools_dir: Optional[str] = None,
    turbo_exe_override: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    no_proxy: bool = False,
) -> bool:
    clean_urls: List[str] = []
    seen = set()
    for u in urls:
        if isinstance(u, str):
            s = u.strip()
            if s and s not in seen:
                seen.add(s)
                clean_urls.append(s)
    if not clean_urls:
        return False

    norm_sha: Optional[str] = None
    if expected_sha256 is not None:
        cand_sha = str(expected_sha256).strip().lower()
        if cand_sha:
            if not re.fullmatch(r"[0-9a-f]{64}", cand_sha):
                if log_cb:
                    log_cb("[33Turbo] 期望的 SHA-256 格式无效（需 64 位十六进制），回退内置下载器。")
                return False
            norm_sha = cand_sha

    turbo_exe = turbo_exe_override or ensure_33turbo_exe(
        tools_dir=tools_dir,
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )
    if not turbo_exe or not os.path.isfile(turbo_exe):
        return False

    dest_abs = os.path.abspath(dest)
    os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
    fname = os.path.basename(dest_abs)

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("用户取消下载")
    if turbo_exe_override and _sha256_file(turbo_exe) != TURBO_EXPECTED_SHA256:
        return False
    try:
        with tempfile.TemporaryDirectory(prefix=".lgt-", dir=os.path.dirname(dest_abs),
                                         ignore_cleanup_errors=True) as tmp:
            staged = os.path.join(tmp, fname)
            if norm_sha:
                ok = _run_get(
                    turbo_exe, clean_urls, staged, norm_sha, threads,
                    log_cb, progress_cb, cancel_event, no_proxy=no_proxy,
                )
            else:
                # 33Turbo v1.7.0 要求 --mirror 必须同时提供 --sha256；无哈希时逐源顺序尝试
                ok = False
                for idx, single_url in enumerate(clean_urls):
                    if cancel_event and cancel_event.is_set():
                        raise RuntimeError("用户取消下载")
                    if os.path.exists(staged):
                        try:
                            os.remove(staged)
                        except OSError:
                            pass
                    if _run_get(
                        turbo_exe, [single_url], staged, None, threads,
                        log_cb, progress_cb, cancel_event, no_proxy=no_proxy,
                    ):
                        ok = True
                        break
                    if idx + 1 < len(clean_urls) and log_cb:
                        log_cb("[33Turbo] 当前源未交付有效文件，切换下一个候选源...")
            if not ok:
                return False
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户取消下载")
            os.replace(staged, dest_abs)
    except OSError as exc:
        if log_cb:
            log_cb(f"[33Turbo] 输出失败，回退内置下载器 ({exc})")
        return False
    if progress_cb:
        progress_cb(1.0, f"[33Turbo] {fname} 下载完成")
    if log_cb:
        log_cb(f"[33Turbo 完成] {fname}" + ("，SHA-256 已复核" if norm_sha else ""))
    return True


def _run_get(turbo_exe, clean_urls, dest_abs, expected_sha256, threads,
             log_cb, progress_cb, cancel_event, no_proxy=False):
    fname = os.path.basename(dest_abs)
    cmd: List[str] = [turbo_exe, "get", clean_urls[0]]
    if expected_sha256:
        for mirror_url in clean_urls[1:9]:
            cmd.extend(["--mirror", mirror_url])
        cmd.extend(["--sha256", expected_sha256.lower()])
    if no_proxy:
        cmd.append("--no-proxy")
    cmd.extend(["-o", dest_abs, "-t", str(max(1, min(64, int(threads))))])

    if log_cb:
        mirror_cnt = min(len(clean_urls), 9) if expected_sha256 else 1
        log_cb(
            f"[33Turbo] 启动静默加速下载 {fname}（线程={threads}，镜像数={mirror_cnt}，无黑窗/无常驻）..."
        )
    if progress_cb:
        progress_cb(0.01, f"[33Turbo] 正在连接最快镜像下载 {fname}...")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            **_hidden_subprocess_kwargs(),
        )
    except Exception as e:
        if log_cb:
            log_cb(f"[33Turbo] 启动失败 ({e})，自动回退至内置下载器。")
        return False

    tail_lines: List[str] = []
    last_emit = [0.0]
    last_change = [time.monotonic()]
    last_sample = [None]

    def _note_line(seg: str):
        tail_lines.append(seg)
        if len(tail_lines) > 20:
            del tail_lines[:-20]
        parsed = parse_33turbo_progress(seg, fname)
        sample = seg.split("|", 1)[0].strip()
        is_milestone = ("SHA-256 OK" in seg) or ("完成！保存至:" in seg)
        if is_milestone or ((parsed or "%" in sample) and sample != last_sample[0]):
            last_sample[0] = sample
            last_change[0] = time.monotonic()
        if parsed and progress_cb:
            now = time.time()
            if now - last_emit[0] >= 0.15 or parsed[0] >= 0.99:
                last_emit[0] = now
                progress_cb(min(0.995, parsed[0]), parsed[1])

    def _reader():
        assert proc.stdout is not None
        buf = bytearray()
        while True:
            ch = proc.stdout.read1(4096)
            if not ch:
                break
            buf.extend(ch)
            while True:
                idx_r = buf.find(b"\r")
                idx_n = buf.find(b"\n")
                cuts = [i for i in (idx_r, idx_n) if i >= 0]
                if not cuts:
                    break
                cut = min(cuts)
                seg = bytes(buf[:cut]).decode("utf-8", errors="replace").strip()
                del buf[: cut + 1]
                if not seg:
                    continue
                _note_line(seg)
        if buf:
            seg = bytes(buf).decode("utf-8", errors="replace").strip()
            if seg:
                _note_line(seg)

    th = threading.Thread(target=_reader, daemon=True)
    th.start()

    try:
        while proc.poll() is None:
            stalled = time.monotonic() - last_change[0] >= STALL_SECONDS
            if stalled or (cancel_event and cancel_event.is_set()):
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=3.0)
                    except Exception:
                        pass
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户取消下载")
                if log_cb:
                    log_cb(f"[33Turbo] {STALL_SECONDS:g} 秒无下载进展，回退内置下载器。")
                return False
            time.sleep(0.1)
    finally:
        th.join(timeout=2.0)
        if not th.is_alive():
            proc.stdout.close()

    rc = proc.returncode
    if rc != 0 or not os.path.isfile(dest_abs) or os.path.getsize(dest_abs) == 0:
        if log_cb:
            detail = ""
            for ln in reversed(tail_lines):
                if "下载失败:" in ln:
                    detail = f" · {ln[:160]}"
                    break
            log_cb(f"[33Turbo] 未交付有效文件（退出码 {rc}{detail}），回退内置下载器。")
        return False
    if expected_sha256 and _sha256_file(dest_abs) != expected_sha256.lower():
        if log_cb:
            log_cb("[33Turbo] SHA-256 复核失败，回退内置下载器。")
        return False
    return True
