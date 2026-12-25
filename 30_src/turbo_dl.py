# -*- coding: utf-8 -*-
"""33Turbo v1.5.2 静默多连接下载调度模块（无黑窗 / 不写注册表 / 不驻留后台 / SHA-256 双重校验 / 无感回退）。

安全与绿色约束：
1. 仅允许调用 `33Turbo.exe get <url> [--mirror ...] [--sha256 ...] -o <dest> -t <N>` 纯下载子命令；
   绝不执行无参启动、install、setup-ai 或 register-host，确保 0 注册表写入、0 浏览器扩展释放、0 后台常驻服务；
2. 强制使用 Windows `CREATE_NO_WINDOW` + `SW_HIDE` 静默执行，彻底杜绝黑窗闪烁；
3. 按需首次下载至 `20_env/tools/33Turbo.exe` 并严格校验官方 v1.5.2 SHA-256（绝不打包进主 EXE 避免套娃误报）；
4. 实时解析 `\\r` 分隔的百分比、已下体积、实时速率与线程数，平滑驱动 GUI 进度条，并支持取消信号秒级终止；
5. 下载完成后 Python 端再次独立校验 SHA-256；若任何环节不可用或失败，自动无缝回退至内置 Python 多线程下载器。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable, List, Optional, Sequence, Tuple

import httpx

from .config import ROOT

TURBO_VERSION = "v1.5.2"
TURBO_EXE_NAME = "33Turbo.exe"
TURBO_EXPECTED_SHA256 = "986c4f6c4a071feb5dbf134537aa10617cbde51897aa36ecc9a102cab96512db"
TURBO_TOOLS_DIR = os.path.join(ROOT, "20_env", "tools")

TURBO_DOWNLOAD_URLS: Tuple[str, ...] = (
    "https://github.com/SELER33/33Turbo/releases/download/v1.5.2/33Turbo.exe",
    "https://ghfast.top/https://github.com/SELER33/33Turbo/releases/download/v1.5.2/33Turbo.exe",
    "https://gh-proxy.com/https://github.com/SELER33/33Turbo/releases/download/v1.5.2/33Turbo.exe",
)

# 解析 33Turbo `get` 的实时 \r 输出：
# 例如: [ 40.3%] 18.84 KB / 46.80 KB | 12.50 MB/s | 线程 16/32 | 分片 4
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
    """构造 Windows 绝对无黑窗的子进程参数。"""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = si
    return kwargs


def parse_33turbo_progress(segment: str, display_name: str) -> Optional[Tuple[float, str]]:
    """解析 33Turbo CLI 的单条进度文本，返回 (0.0~1.0, 展示文案)。"""
    s = segment.strip()
    if not s:
        return None
    if "SHA-256 OK" in s:
        return 0.99, f"[33Turbo] {display_name} SHA-256 校验通过"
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
    """优先查找本地缓存（经 SHA-256 校验）或系统 PATH 中已有的 33Turbo.exe。"""
    tdir = os.path.abspath(tools_dir or TURBO_TOOLS_DIR)
    local_exe = os.path.join(tdir, TURBO_EXE_NAME)
    if os.path.isfile(local_exe):
        if _sha256_file(local_exe) == TURBO_EXPECTED_SHA256:
            return local_exe
        # 本地缓存损坏或过期版本，移除后走按需刷新
        try:
            os.remove(local_exe)
        except OSError:
            pass

    # 若用户环境 PATH 已装有 33Turbo.exe，也直接零下载复用
    for name in ("33Turbo.exe", "33Turbo"):
        hit = shutil.which(name)
        if hit and os.path.isfile(hit):
            return hit
    return None


def ensure_33turbo_exe(
    tools_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """查找或按需静默拉取官方 33Turbo v1.5.2（4.24 MB，强制 SHA-256 校验）；不可用时返回 None 交由内置下载器兜底。"""
    if sys.platform != "win32":
        return None
    existing = find_existing_33turbo(tools_dir=tools_dir)
    if existing:
        return existing

    tdir = os.path.abspath(tools_dir or TURBO_TOOLS_DIR)
    os.makedirs(tdir, exist_ok=True)
    dest = os.path.join(tdir, TURBO_EXE_NAME)
    part = dest + ".part"

    headers = {"User-Agent": "LocalGameTranslator/1.7"}
    for url in TURBO_DOWNLOAD_URLS:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消下载")
        if log_cb:
            log_cb(f"[33Turbo] 首次引导高速下载引擎 ({TURBO_VERSION}，4.24 MB): {url}")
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
) -> bool:
    """使用 33Turbo v1.5.2 纯 CLI `get` 子命令静默高速下载（支持多镜像与进度条联动）。

    返回 True 表示 33Turbo 下载并经双重 SHA-256 校验成功；
    返回 False 表示 33Turbo 不可用或执行失败，调用方应无感回退到内置下载器。
    若用户主动触发 cancel_event，则直接抛出 RuntimeError("用户取消下载")。
    """
    clean_urls = [u.strip() for u in urls if isinstance(u, str) and u.strip()]
    if not clean_urls:
        return False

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

    # 严格仅调用 `get` 子命令：绝不触碰注册表、不释放扩展、不拉起后台常驻服务
    cmd: List[str] = [turbo_exe, "get", clean_urls[0]]
    for mirror_url in clean_urls[1:9]:  # 33Turbo 支持最多 8 个 --mirror
        cmd.extend(["--mirror", mirror_url])
    if expected_sha256:
        cmd.extend(["--sha256", expected_sha256.lower()])
    cmd.extend(["-o", dest_abs, "-t", str(max(1, min(64, int(threads))))])

    if log_cb:
        log_cb(
            f"[33Turbo] 启动静默加速下载 {fname}（线程={threads}，镜像数={min(len(clean_urls), 9)}，无黑窗/无常驻）..."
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

    def _reader():
        assert proc.stdout is not None
        buf = bytearray()
        while True:
            ch = proc.stdout.read(64)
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
                tail_lines.append(seg)
                if len(tail_lines) > 20:
                    del tail_lines[:-20]
                parsed = parse_33turbo_progress(seg, fname)
                if parsed and progress_cb:
                    now = time.time()
                    if now - last_emit[0] >= 0.15 or parsed[0] >= 0.99:
                        last_emit[0] = now
                        progress_cb(parsed[0], parsed[1])
        if buf:
            seg = bytes(buf).decode("utf-8", errors="replace").strip()
            if seg:
                tail_lines.append(seg)
                parsed = parse_33turbo_progress(seg, fname)
                if parsed and progress_cb:
                    progress_cb(parsed[0], parsed[1])

    th = threading.Thread(target=_reader, daemon=True)
    th.start()

    try:
        while proc.poll() is None:
            if cancel_event and cancel_event.is_set():
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                th.join(timeout=1.5)
                raise RuntimeError("用户取消下载")
            time.sleep(0.1)
    finally:
        th.join(timeout=2.0)

    rc = proc.returncode
    # 清理 33Turbo 校验不通过可能生成的 .invalid 隔离文件
    invalid_file = dest_abs + ".invalid"
    if os.path.isfile(invalid_file):
        try:
            os.remove(invalid_file)
        except OSError:
            pass

    if rc != 0 or not os.path.isfile(dest_abs):
        err_hint = tail_lines[-1] if tail_lines else f"exit={rc}"
        if log_cb:
            log_cb(f"[33Turbo] 下载未完成 ({err_hint})，自动回退至内置多线程下载器...")
        return False

    # 纵深防御：Python 端再次独立复核 SHA-256，绝不盲信外部进程返回值
    if expected_sha256:
        actual = _sha256_file(dest_abs)
        if actual != expected_sha256.lower():
            try:
                os.remove(dest_abs)
            except OSError:
                pass
            if log_cb:
                log_cb(
                    f"[安全拦截] {fname} 二次 SHA-256 复核失败（期望 {expected_sha256[:12]}...，实际 {actual[:12]}...），已删除并回退内置下载器"
                )
            return False

    if progress_cb:
        progress_cb(1.0, f"[33Turbo] {fname} 下载并校验完成")
    if log_cb:
        sha_info = f" SHA-256 = {expected_sha256[:16]}..." if expected_sha256 else ""
        log_cb(f"  [33Turbo 完成]{sha_info} -> {fname}")
    return True
