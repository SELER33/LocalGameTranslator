# -*- coding: utf-8 -*-
"""开源轻度图片压缩模块：33Turbo 按需拉取 rimage v0.14.0（Apache-2.0 / MIT）+ 持久化内容哈希缓存。

特性：
- 固定官方发行版 URL 与 ZIP / EXE 双重 SHA-256 白名单，绝不打入 EXE 本体。
- 基于源文件 SHA-256 的持久化缓存（`40_work/img_compress_cache/<profile>_v1/`）：
  压缩结果与 `.keep`（已最优无需重压）均永久记录，避免多次重复打包浪费算力。
- 无 rimage 或离线环境时，对 `.png` 自动回退纯 Python 标准库无损重压（剥离冗余文本块 + zlib level 9）。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple
import zipfile

import httpx

from .config import ROOT, WORK_DIR

RIMAGE_VERSION = "v0.14.0"
RIMAGE_ZIP_NAME = "rimage-0.14.0-x86_64-pc-windows-msvc.zip"
RIMAGE_ZIP_SHA256 = "93667bd6140b9845f72abc3849d22dd25b9c33ae0d8b08ffb86835c81afbcf25"
RIMAGE_EXE_NAME = "rimage.exe"
RIMAGE_EXE_SHA256 = "10ff7f19b0216871ec4eb9a56a796516339e7be894aa37c65a5950c10921a390"
RIMAGE_TOOLS_DIR = os.path.join(ROOT, "20_env", "tools")
IMG_CACHE_DIR = os.path.join(WORK_DIR, "img_compress_cache")

RIMAGE_DOWNLOAD_URLS: Tuple[str, ...] = (
    f"https://github.com/vlad-salone/rimage/releases/download/{RIMAGE_VERSION}/{RIMAGE_ZIP_NAME}",
    f"https://gh-proxy.org/https://github.com/vlad-salone/rimage/releases/download/{RIMAGE_VERSION}/{RIMAGE_ZIP_NAME}",
    f"https://gh-proxy.com/https://github.com/vlad-salone/rimage/releases/download/{RIMAGE_VERSION}/{RIMAGE_ZIP_NAME}",
    f"https://ghfast.top/https://github.com/vlad-salone/rimage/releases/download/{RIMAGE_VERSION}/{RIMAGE_ZIP_NAME}",
)

COMPRESSIBLE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
MIN_COMPRESS_BYTES = 32 * 1024
MIN_SAVING_RATIO = 0.05
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_DROP_CHUNKS = {b"tEXt", b"iTXt", b"zTXt", b"tIME", b"eXIf"}
_CACHE_SCHEMA = "v1"


@dataclass
class ImageCompressStats:
    total_images: int = 0
    compressed_count: int = 0
    cache_hits: int = 0
    skipped_small: int = 0
    kept_original: int = 0
    orig_bytes: int = 0
    final_bytes: int = 0
    engine_used: str = "none"

    @property
    def saved_bytes(self) -> int:
        return max(0, self.orig_bytes - self.final_bytes)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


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


def _safe_extract_rimage_from_zip(zip_path: str, dest_exe: str) -> bool:
    tmp_dir = tempfile.mkdtemp(prefix=".lgt_rimage_")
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
                if os.path.basename(norm).lower() == RIMAGE_EXE_NAME.lower() and not info.is_dir():
                    out_fp = os.path.join(real_root, RIMAGE_EXE_NAME)
                    with zf.open(info, "r") as src, open(out_fp, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    extracted_exe = out_fp
                    break
        if not extracted_exe or not os.path.isfile(extracted_exe):
            return False
        if _sha256_file(extracted_exe) != RIMAGE_EXE_SHA256:
            return False
        os.makedirs(os.path.dirname(os.path.abspath(dest_exe)), exist_ok=True)
        staged = dest_exe + ".tmp"
        shutil.copy2(extracted_exe, staged)
        os.replace(staged, dest_exe)
        return True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def find_existing_rimage(tools_dir: Optional[str] = None) -> Optional[str]:
    tdir = os.path.abspath(tools_dir or RIMAGE_TOOLS_DIR)
    cand = os.path.join(tdir, RIMAGE_EXE_NAME)
    try:
        if os.path.isfile(cand) and _sha256_file(cand) == RIMAGE_EXE_SHA256:
            return cand
    except OSError:
        pass
    return None


def ensure_rimage_exe(
    tools_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """通过 33Turbo（SHA-256 双重校验）按需缓存开源工具 rimage.exe。"""
    if sys.platform != "win32":
        return None
    existing = find_existing_rimage(tools_dir=tools_dir)
    if existing:
        return existing
    if os.environ.get("LGT_NO_RIMAGE_DOWNLOAD") == "1":
        return None
    if cancel_event and cancel_event.is_set():
        return None

    tdir = os.path.abspath(tools_dir or RIMAGE_TOOLS_DIR)
    os.makedirs(tdir, exist_ok=True)
    dest_exe = os.path.join(tdir, RIMAGE_EXE_NAME)

    if log_cb:
        log_cb(f"[图片压缩] 正在按需获取开源工具 rimage {RIMAGE_VERSION}（约 5.7 MB，Apache-2.0/MIT）...")

    with tempfile.TemporaryDirectory(prefix=".lgt_rimage_dl_", dir=tdir) as td:
        zp = os.path.join(td, RIMAGE_ZIP_NAME)
        downloaded = False
        try:
            from .turbo_dl import download_with_33turbo

            downloaded = download_with_33turbo(
                RIMAGE_DOWNLOAD_URLS,
                zp,
                expected_sha256=RIMAGE_ZIP_SHA256,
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
                log_cb(f"[图片压缩] 33Turbo 拉取 rimage 失败（{exc}），尝试内置通道...")
            downloaded = False

        if not downloaded:
            if cancel_event and cancel_event.is_set():
                return None
            part = zp + ".part"
            for url in RIMAGE_DOWNLOAD_URLS:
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
                    if actual != RIMAGE_ZIP_SHA256:
                        if log_cb:
                            log_cb(f"[安全拦截] {RIMAGE_ZIP_NAME} SHA-256 不匹配，已丢弃并切换下一源")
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
                        log_cb(f"[图片压缩] rimage 下载源不可用（{exc}），尝试下一源...")

        if not downloaded or not os.path.isfile(zp):
            return None
        if _sha256_file(zp) != RIMAGE_ZIP_SHA256:
            return None
        if not _safe_extract_rimage_from_zip(zp, dest_exe):
            if log_cb:
                log_cb("[安全拦截] rimage.exe 校验失败，已丢弃。")
            return None

    if log_cb:
        log_cb(f"[图片压缩] rimage {RIMAGE_VERSION} 就绪（SHA-256 校验通过）")
    return dest_exe


def _pack_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def optimize_png_bytes_pure_python(raw: bytes) -> bytes:
    """纯 Python 标准库无损 PNG 优化：剥离非像素元数据块并按 zlib 级别 9 重压 IDAT。"""
    if len(raw) < 33 or not raw.startswith(_PNG_SIG):
        return raw
    pos = 8
    idat_parts: List[bytes] = []
    pre_chunks: List[Tuple[bytes, bytes]] = []
    post_chunks: List[Tuple[bytes, bytes]] = []
    saw_idat = False
    saw_iend = False

    while pos + 8 <= len(raw):
        length = struct.unpack_from(">I", raw, pos)[0]
        ctype = raw[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(raw):
            return raw
        cdata = raw[pos + 8 : pos + 8 + length]
        pos = end
        if ctype == b"IDAT":
            saw_idat = True
            idat_parts.append(cdata)
            continue
        if ctype == b"IEND":
            saw_iend = True
            post_chunks.append((ctype, cdata))
            break
        if ctype in _PNG_DROP_CHUNKS:
            continue
        if not saw_idat:
            pre_chunks.append((ctype, cdata))
        else:
            post_chunks.append((ctype, cdata))

    if not saw_idat or not saw_iend:
        return raw
    try:
        inflated = zlib.decompress(b"".join(idat_parts))
        recompressed = zlib.compress(inflated, level=9)
    except zlib.error:
        return raw

    out = bytearray(_PNG_SIG)
    for ct, cd in pre_chunks:
        out.extend(_pack_png_chunk(ct, cd))
    out.extend(_pack_png_chunk(b"IDAT", recompressed))
    for ct, cd in post_chunks:
        out.extend(_pack_png_chunk(ct, cd))
    return bytes(out) if len(out) < len(raw) else raw


def _cache_bucket_paths(cache_dir: str, profile: str, digest: str, ext: str) -> Tuple[str, str]:
    sub = os.path.join(os.path.abspath(cache_dir), f"{profile}_{_CACHE_SCHEMA}", digest[:2])
    return os.path.join(sub, f"{digest}{ext.lower()}"), os.path.join(sub, f"{digest}.keep")


def _atomic_write_bytes(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _rimage_cmd_for_ext(rimage_exe: str, ext: str, profile: str, out_dir: str, inputs: Sequence[str]) -> Optional[List[str]]:
    low = ext.lower()
    is_lossless = profile == "lossless"
    if low in (".jpg", ".jpeg"):
        if is_lossless:
            return None
        return [rimage_exe, "mozjpeg", "-q", "82", "-d", out_dir, "--quiet", *inputs]
    if low == ".png":
        if is_lossless:
            return [rimage_exe, "oxipng", "-d", out_dir, "--quiet", *inputs]
        return [rimage_exe, "oxipng", "--quantization", "88", "-d", out_dir, "--quiet", *inputs]
    if low == ".webp":
        if is_lossless:
            return [rimage_exe, "webp", "--lossless", "-d", out_dir, "--quiet", *inputs]
        return [rimage_exe, "webp", "-q", "82", "-d", out_dir, "--quiet", *inputs]
    return None


def _run_rimage_batch(
    rimage_exe: str,
    ext: str,
    profile: str,
    staged_pairs: Sequence[Tuple[str, str, str, int]],
) -> Dict[str, bytes]:
    """调用 rimage 批量处理同一扩展名的缓存未命中图片；返回 {digest: bytes}。"""
    results: Dict[str, bytes] = {}
    if not staged_pairs:
        return results
    with tempfile.TemporaryDirectory(prefix=".lgt_rimg_run_") as td:
        in_dir = os.path.join(td, "in")
        out_dir = os.path.join(td, "out")
        os.makedirs(in_dir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)
        in_paths: List[str] = []
        digest_by_name: Dict[str, str] = {}
        for idx, (_src, digest, item_ext, _orig_sz) in enumerate(staged_pairs):
            nm = f"{idx:05d}_{digest[:12]}{item_ext.lower()}"
            dst_in = os.path.join(in_dir, nm)
            shutil.copy2(_src, dst_in)
            in_paths.append(dst_in)
            digest_by_name[nm.lower()] = digest

        cmd = _rimage_cmd_for_ext(rimage_exe, ext, profile, out_dir, in_paths)
        if not cmd:
            return results
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            **_hidden_subprocess_kwargs(),
        )
        if proc.returncode != 0:
            # 批次失败时回退为逐张尝试，避免单张坏图拖垮整批
            for in_fp in in_paths:
                nm = os.path.basename(in_fp).lower()
                dg = digest_by_name[nm]
                single_out = os.path.join(out_dir, nm)
                scmd = _rimage_cmd_for_ext(rimage_exe, ext, profile, out_dir, [in_fp])
                if not scmd:
                    continue
                sp = subprocess.run(scmd, capture_output=True, timeout=60, **_hidden_subprocess_kwargs())
                if sp.returncode == 0 and os.path.isfile(single_out):
                    with open(single_out, "rb") as rf:
                        results[dg] = rf.read()
            return results

        for nm_low, dg in digest_by_name.items():
            out_fp = os.path.join(out_dir, nm_low)
            if not os.path.isfile(out_fp):
                # JPEG/JPG 扩展名大小写或归一化容错
                stem = os.path.splitext(nm_low)[0]
                for cand in os.listdir(out_dir):
                    if os.path.splitext(cand.lower())[0] == stem:
                        out_fp = os.path.join(out_dir, cand)
                        break
            if os.path.isfile(out_fp):
                with open(out_fp, "rb") as rf:
                    results[dg] = rf.read()
    return results


def compress_single_image_cached(
    src_path: str,
    *,
    profile: str = "mild",
    rimage_exe: Optional[str] = None,
    cache_dir: Optional[str] = None,
    min_bytes: int = MIN_COMPRESS_BYTES,
) -> Tuple[bytes, bool, bool]:
    """压缩单张图片并写入持久化缓存；返回 (输出字节, 是否有效缩小, 是否命中缓存)。"""
    with open(src_path, "rb") as f:
        orig = f.read()
    if len(orig) < min_bytes:
        return orig, False, False

    ext = os.path.splitext(src_path)[1].lower()
    if ext not in COMPRESSIBLE_EXTS:
        return orig, False, False

    cdir = cache_dir or IMG_CACHE_DIR
    digest = _sha256_bytes(orig)
    cached_fp, keep_fp = _cache_bucket_paths(cdir, profile, digest, ext)
    if os.path.isfile(cached_fp):
        with open(cached_fp, "rb") as cf:
            data = cf.read()
        if data and len(data) < len(orig):
            return data, True, True
    if os.path.isfile(keep_fp):
        return orig, False, True

    candidate: Optional[bytes] = None
    if rimage_exe and os.path.isfile(rimage_exe):
        batch_out = _run_rimage_batch(rimage_exe, ext, profile, [(src_path, digest, ext, len(orig))])
        candidate = batch_out.get(digest)
    elif ext == ".png":
        candidate = optimize_png_bytes_pure_python(orig)

    threshold = int(len(orig) * (1.0 - MIN_SAVING_RATIO))
    if candidate and 0 < len(candidate) <= threshold:
        _atomic_write_bytes(cached_fp, candidate)
        return candidate, True, False

    _atomic_write_bytes(keep_fp, b"1")
    return orig, False, False


def compress_images_with_cache(
    file_pairs: Sequence[Tuple[str, str]],
    *,
    profile: str = "mild",
    cache_dir: Optional[str] = None,
    tools_dir: Optional[str] = None,
    allow_download: bool = True,
    min_bytes: int = MIN_COMPRESS_BYTES,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Dict[str, str], ImageCompressStats]:
    """批量轻度压缩图片（优先命中持久化缓存，未命中按扩展名交由 rimage 多核批处理）。

    参数 file_pairs: [(相对路径, 磁盘绝对路径), ...]
    返回: ({相对路径: 最终可读文件路径}, ImageCompressStats)
    """
    stats = ImageCompressStats()
    out_map: Dict[str, str] = {}
    cdir = cache_dir or IMG_CACHE_DIR

    misses_by_ext: Dict[str, List[Tuple[str, str, str, int]]] = {}
    rel_by_digest: Dict[str, List[Tuple[str, str, int]]] = {}
    seen_miss_digest: set[str] = set()

    for rel, src in file_pairs:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消操作")
        ext = os.path.splitext(src)[1].lower()
        if ext not in COMPRESSIBLE_EXTS or not os.path.isfile(src):
            out_map[rel] = src
            continue
        sz = os.path.getsize(src)
        stats.total_images += 1
        stats.orig_bytes += sz
        if sz < min_bytes:
            stats.skipped_small += 1
            stats.final_bytes += sz
            out_map[rel] = src
            continue

        digest = _sha256_file(src)
        cached_fp, keep_fp = _cache_bucket_paths(cdir, profile, digest, ext)
        if os.path.isfile(cached_fp):
            csz = os.path.getsize(cached_fp)
            if 0 < csz < sz:
                stats.cache_hits += 1
                stats.compressed_count += 1
                stats.final_bytes += csz
                out_map[rel] = cached_fp
                continue
        if os.path.isfile(keep_fp):
            stats.cache_hits += 1
            stats.kept_original += 1
            stats.final_bytes += sz
            out_map[rel] = src
            continue

        # 缓存未命中：同一内容哈希只压缩一次
        rel_by_digest.setdefault(digest, []).append((rel, src, sz))
        if digest not in seen_miss_digest:
            seen_miss_digest.add(digest)
            norm_bucket = ".jpg" if ext == ".jpeg" else ext
            misses_by_ext.setdefault(norm_bucket, []).append((src, digest, ext, sz))

    if not misses_by_ext:
        if stats.cache_hits:
            stats.engine_used = "cache"
        return out_map, stats

    rimage_exe = find_existing_rimage(tools_dir=tools_dir)
    if not rimage_exe and allow_download:
        rimage_exe = ensure_rimage_exe(
            tools_dir=tools_dir,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    if rimage_exe:
        stats.engine_used = f"rimage-{RIMAGE_VERSION}"
    else:
        stats.engine_used = "pure-python-png"

    total_miss = sum(len(v) for v in misses_by_ext.values())
    done_miss = 0
    for bucket_ext, items in sorted(misses_by_ext.items()):
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消操作")
        # 每批最多 128 张，便于及时反馈进度与响应取消
        for start in range(0, len(items), 128):
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户取消操作")
            chunk = items[start : start + 128]
            compressed_map: Dict[str, bytes] = {}
            if rimage_exe:
                compressed_map = _run_rimage_batch(rimage_exe, bucket_ext, profile, chunk)
            elif bucket_ext == ".png":
                for src, dg, _ext, _sz in chunk:
                    with open(src, "rb") as rf:
                        compressed_map[dg] = optimize_png_bytes_pure_python(rf.read())

            for src, dg, orig_ext, orig_sz in chunk:
                cached_fp, keep_fp = _cache_bucket_paths(cdir, profile, dg, orig_ext)
                cand = compressed_map.get(dg)
                threshold = int(orig_sz * (1.0 - MIN_SAVING_RATIO))
                chosen_ok = bool(cand and 0 < len(cand) <= threshold)
                if chosen_ok and cand is not None:
                    _atomic_write_bytes(cached_fp, cand)
                    csz = len(cand)
                    for rel, _orig_src, _rsz in rel_by_digest[dg]:
                        out_map[rel] = cached_fp
                        stats.compressed_count += 1
                        stats.final_bytes += csz
                else:
                    _atomic_write_bytes(keep_fp, b"1")
                    for rel, orig_src, rsz in rel_by_digest[dg]:
                        out_map[rel] = orig_src
                        stats.kept_original += 1
                        stats.final_bytes += rsz
            done_miss += len(chunk)
            if progress_cb:
                pct = 100.0 * done_miss / max(1, total_miss)
                progress_cb(pct, f"图片优化 {done_miss}/{total_miss}（缓存命中 {stats.cache_hits}）")

    return out_map, stats
