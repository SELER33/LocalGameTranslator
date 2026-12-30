# -*- coding: utf-8 -*-
"""统一中文字体校验、cmap 字形审计、33Turbo 按需缓存与离线兜底模块（MITNC-1.0）。

设计目标：
- 仅将真正的静态独立 TTF（sfnt 0x00010000 / 'true'、含 cmap、无 fvar）写入 .ttf 目标，
  杜绝将 .ttc 合集或可变字体误改名为 zh_font.ttf 导致引擎拒绝加载。
- 通过解析 cmap（Format 4 / Format 12）校验游戏自带字体或本地字体是否缺失实际译文字符。
- 默认通过 33Turbo（SHA-256 强校验）按需缓存完整静态开源字体 LXGWNeoXiHeiPlus.ttf（v1.309），
  离线环境自动回退至缺字最少的系统 TTF，并可按需执行等形标点/符号替换避免显示方框。
"""
from __future__ import annotations

import hashlib
import os
import struct
import threading
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import httpx

from .config import ROOT

CUSTOM_FONT_DIR = os.path.join(ROOT, "20_env", "fonts")
COMPLETE_FONT_FILENAME = "LXGWNeoXiHeiPlus.ttf"
COMPLETE_FONT_FAMILY = "LXGW Neo XiHei Plus"
COMPLETE_FONT_VERSION = "v1.309"
COMPLETE_FONT_SHA256 = "868d537bbe7ea83a35a249fca829729ead9337828e0c4709f29be2277c117243"

COMPLETE_FONT_URLS: Tuple[str, ...] = (
    "https://github.com/lxgw/LxgwNeoXiHei/releases/download/v1.309/LXGWNeoXiHeiPlus.ttf",
    "https://ghfast.top/https://github.com/lxgw/LxgwNeoXiHei/releases/download/v1.309/LXGWNeoXiHeiPlus.ttf",
    "https://gh-proxy.com/https://github.com/lxgw/LxgwNeoXiHei/releases/download/v1.309/LXGWNeoXiHeiPlus.ttf",
    "https://gh-proxy.org/https://github.com/lxgw/LxgwNeoXiHei/releases/download/v1.309/LXGWNeoXiHeiPlus.ttf",
)

CORE_GLYPH_PROBE = (
    "嗯你做什么勒啊的是一不了有和人这中大为上个国我以要他时来用们"
    "…！～？。，—「」『』【】“”‘’♥♡★☆♪♫♀♂※→←↑↓×○△□●▲■◆◇◎・·（）《》：；、"
)

SYSTEM_TTF_CANDIDATES: Tuple[str, ...] = (
    r"C:\Windows\Fonts\STXIHEI.TTF",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simkai.ttf",
    r"C:\Windows\Fonts\simfang.ttf",
)

SYSTEM_TTC_CANDIDATES: Tuple[str, ...] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
)

_CMAP_FALLBACK_CHAINS: Dict[str, Tuple[str, ...]] = {
    "…": ("⋯", "..."),
    "！": ("!",),
    "～": ("~",),
    "？": ("?",),
    "，": (",",),
    "。": (".",),
    "：": (":",),
    "；": (";",),
    "（": ("(",),
    "）": (")",),
    "—": ("-",),
    "・": ("·", "."),
    "♥": ("★", "*"),
    "♡": ("☆", "*"),
    "♪": ("☆", "*"),
    "♫": ("☆", "*"),
}

_FONT_META_CACHE: Dict[Tuple[str, int, int], Tuple[bool, frozenset[int]]] = {}


@dataclass
class ResolvedFont:
    path: str
    family_name: str
    is_bundled: bool
    missing_chars: Dict[str, int]
    codepoints: frozenset[int]


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _parse_font_tables(data: bytes, font_off: int) -> Tuple[List[str], Optional[int]]:
    if font_off + 12 > len(data):
        return [], None
    num_tables = struct.unpack_from(">H", data, font_off + 4)[0]
    tags: List[str] = []
    cmap_off: Optional[int] = None
    for i in range(num_tables):
        rec = font_off + 12 + i * 16
        if rec + 16 > len(data):
            break
        tag = data[rec : rec + 4].decode("ascii", errors="ignore")
        tags.append(tag)
        if tag == "cmap":
            cmap_off = struct.unpack_from(">I", data, rec + 8)[0]
    return tags, cmap_off


def _parse_cmap_codepoints(data: bytes, cmap_off: Optional[int]) -> frozenset[int]:
    if cmap_off is None or cmap_off + 4 > len(data):
        return frozenset()
    num_sub = struct.unpack_from(">H", data, cmap_off + 2)[0]
    cps = set()
    for i in range(num_sub):
        rec = cmap_off + 4 + i * 8
        if rec + 8 > len(data):
            break
        _pid, _eid, sub_rel = struct.unpack_from(">HHI", data, rec)
        sub_off = cmap_off + sub_rel
        if sub_off + 4 > len(data):
            continue
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt == 4:
            if sub_off + 14 > len(data):
                continue
            seg_cnt = struct.unpack_from(">H", data, sub_off + 6)[0] // 2
            if seg_cnt <= 0:
                continue
            end_off = sub_off + 14
            start_off = end_off + 2 * seg_cnt + 2
            delta_off = start_off + 2 * seg_cnt
            ro_off = delta_off + 2 * seg_cnt
            if ro_off + 2 * seg_cnt > len(data):
                continue
            for s in range(seg_cnt):
                ec = struct.unpack_from(">H", data, end_off + 2 * s)[0]
                sc = struct.unpack_from(">H", data, start_off + 2 * s)[0]
                dt = struct.unpack_from(">h", data, delta_off + 2 * s)[0]
                ro = struct.unpack_from(">H", data, ro_off + 2 * s)[0]
                if sc == 0xFFFF and ec == 0xFFFF:
                    continue
                if sc > ec:
                    continue
                for c in range(sc, ec + 1):
                    if ro == 0:
                        gid = (c + dt) & 0xFFFF
                    else:
                        g_addr = ro_off + 2 * s + ro + 2 * (c - sc)
                        if g_addr + 2 > len(data):
                            gid = 0
                        else:
                            gid = struct.unpack_from(">H", data, g_addr)[0]
                            if gid != 0:
                                gid = (gid + dt) & 0xFFFF
                    if gid != 0:
                        cps.add(c)
        elif fmt == 12:
            if sub_off + 16 > len(data):
                continue
            n_grp = struct.unpack_from(">I", data, sub_off + 12)[0]
            for gi in range(n_grp):
                g_off = sub_off + 16 + gi * 12
                if g_off + 12 > len(data):
                    break
                sc, ec, _sg = struct.unpack_from(">III", data, g_off)
                if sc > ec or ec > 0x10FFFF:
                    continue
                cps.update(range(sc, ec + 1))
    return frozenset(cps)


def _inspect_font_cached(path: str) -> Tuple[bool, frozenset[int]]:
    if not path or not os.path.isfile(path):
        return False, frozenset()
    try:
        ap = os.path.abspath(path)
        st = os.stat(ap)
        ck = (ap, st.st_mtime_ns, st.st_size)
    except OSError:
        return False, frozenset()
    cached = _FONT_META_CACHE.get(ck)
    if cached is not None:
        return cached
    try:
        with open(ap, "rb") as f:
            data = f.read()
    except OSError:
        return False, frozenset()
    if len(data) < 12:
        res = (False, frozenset())
        _FONT_META_CACHE[ck] = res
        return res
    magic = data[:4]
    if magic == b"ttcf":
        if len(data) < 16:
            res = (False, frozenset())
            _FONT_META_CACHE[ck] = res
            return res
        font_off = struct.unpack_from(">I", data, 12)[0]
        _tags, cmap_off = _parse_font_tables(data, font_off)
        cps = _parse_cmap_codepoints(data, cmap_off)
        res = (False, cps)
    elif magic in (b"\x00\x01\x00\x00", b"true"):
        tags, cmap_off = _parse_font_tables(data, 0)
        is_static_ttf = ("cmap" in tags) and ("fvar" not in tags)
        cps = _parse_cmap_codepoints(data, cmap_off) if "cmap" in tags else frozenset()
        res = (is_static_ttf, cps)
    elif magic == b"OTTO":
        _tags, cmap_off = _parse_font_tables(data, 0)
        cps = _parse_cmap_codepoints(data, cmap_off)
        res = (False, cps)
    else:
        res = (False, frozenset())
    _FONT_META_CACHE[ck] = res
    return res


def is_standalone_ttf(path: str) -> bool:
    """判断文件是否为静态独立 TrueType 字体（排除 .ttc 合集、OTF CFF 与可变字体 fvar）。"""
    ok, _cps = _inspect_font_cached(path)
    return ok


def read_font_codepoints(path: str) -> frozenset[int]:
    """解析字体 cmap（Format 4/12）并返回覆盖的 Unicode 码位集合。"""
    _ok, cps = _inspect_font_cached(path)
    return cps


def _audit_codepoints(
    texts: Optional[Iterable[str]],
    codepoints: frozenset[int],
    include_probe: bool = False,
) -> Dict[str, int]:
    missing: Dict[str, int] = {}
    if texts is not None:
        for t in texts:
            if not isinstance(t, str) or not t:
                continue
            for ch in t:
                oc = ord(ch)
                if oc < 0x20 or ch == " ":
                    continue
                if oc not in codepoints:
                    missing[ch] = missing.get(ch, 0) + 1
    if include_probe:
        for ch in CORE_GLYPH_PROBE:
            if ord(ch) not in codepoints:
                missing[ch] = missing.get(ch, 0) + 1
    return missing


def audit_missing_glyphs(
    texts: Iterable[str],
    font_path: str,
    include_probe: bool = False,
) -> Dict[str, int]:
    """统计给定文本（及可选核心探针字表）在指定字体中缺失的字符频次。"""
    cps = read_font_codepoints(font_path)
    return _audit_codepoints(texts, cps, include_probe=include_probe)


def _guess_family_name(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    if stem.lower() == os.path.splitext(COMPLETE_FONT_FILENAME)[0].lower():
        return COMPLETE_FONT_FAMILY
    return stem


def ensure_complete_chinese_font(
    fonts_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """通过 33Turbo（SHA-256 校验）按需下载并缓存完整静态开源中文字体。"""
    base_dir = os.path.abspath(fonts_dir or CUSTOM_FONT_DIR)
    os.makedirs(base_dir, exist_ok=True)
    dst = os.path.join(base_dir, COMPLETE_FONT_FILENAME)

    if os.path.isfile(dst):
        try:
            if is_standalone_ttf(dst) and _sha256_file(dst) == COMPLETE_FONT_SHA256:
                return dst
            if log_cb:
                log_cb(f"[字体缓存] 检测到 {COMPLETE_FONT_FILENAME} 校验不一致，准备重新下载...")
        except OSError:
            pass

    if cancel_event and cancel_event.is_set():
        return None

    if log_cb:
        log_cb(f"[字体] 正在获取完整开源中文字体 {COMPLETE_FONT_FAMILY} {COMPLETE_FONT_VERSION}（约 8.6 MB）...")

    downloaded = False
    try:
        from .turbo_dl import download_with_33turbo

        downloaded = download_with_33turbo(
            COMPLETE_FONT_URLS,
            dst,
            expected_sha256=COMPLETE_FONT_SHA256,
            threads=16,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
    except Exception as exc:
        if cancel_event and cancel_event.is_set():
            raise
        if log_cb:
            log_cb(f"[字体] 33Turbo 通道异常（{exc}），尝试内置下载通道...")
        downloaded = False

    if not downloaded:
        if cancel_event and cancel_event.is_set():
            return None
        part = dst + ".part"
        for url in COMPLETE_FONT_URLS:
            if cancel_event and cancel_event.is_set():
                return None
            try:
                with httpx.stream("GET", url, timeout=60.0, follow_redirects=True) as resp:
                    resp.raise_for_status()
                    h = hashlib.sha256()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    with open(part, "wb") as f:
                        for chunk in resp.iter_bytes(65536):
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("用户取消下载")
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            if progress_cb and total > 0:
                                progress_cb(min(0.99, done / total), f"[字体] {COMPLETE_FONT_FILENAME} {done / 1048576:.1f}/{total / 1048576:.1f} MB")
                actual = h.hexdigest().lower()
                if actual != COMPLETE_FONT_SHA256:
                    if log_cb:
                        log_cb(f"[安全拦截] {COMPLETE_FONT_FILENAME} SHA-256 不匹配（实际 {actual[:12]}...），已丢弃并切换下一源")
                    if os.path.isfile(part):
                        os.remove(part)
                    continue
                if not is_standalone_ttf(part):
                    if log_cb:
                        log_cb(f"[安全拦截] {COMPLETE_FONT_FILENAME} 非有效静态 TTF，已丢弃")
                    if os.path.isfile(part):
                        os.remove(part)
                    continue
                os.replace(part, dst)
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
                    log_cb(f"[字体] 下载源不可用（{exc}），尝试下一源...")

    if downloaded and os.path.isfile(dst):
        try:
            if is_standalone_ttf(dst) and _sha256_file(dst) == COMPLETE_FONT_SHA256:
                if progress_cb:
                    progress_cb(1.0, f"[字体] {COMPLETE_FONT_FILENAME} 就绪")
                if log_cb:
                    log_cb(f"[字体] {COMPLETE_FONT_FAMILY} {COMPLETE_FONT_VERSION} 就绪（SHA-256 校验通过）")
                return dst
            os.remove(dst)
        except OSError:
            pass

    if log_cb:
        log_cb("[字体] 完整字体下载失败，将自动回退至本地可用字体。")
    return None


def resolve_best_chinese_font(
    required_texts: Optional[Iterable[str]] = None,
    bundled_candidates: Optional[Sequence[Union[str, Tuple[str, str]]]] = None,
    prefer_ttf_only: bool = True,
    allow_download: bool = True,
    fonts_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[ResolvedFont]:
    """按完整度选出最佳中文字体：本地完整缓存 -> 完整游戏自带 -> 33Turbo 下载完整字体 -> 离线最优回退。"""
    texts_list: List[str] = [t for t in (required_texts or []) if isinstance(t, str) and t]
    base_dir = os.path.abspath(fonts_dir or CUSTOM_FONT_DIR)

    def _valid_format(path: str) -> bool:
        if not path or not os.path.isfile(path):
            return False
        if prefer_ttf_only:
            return is_standalone_ttf(path)
        return bool(read_font_codepoints(path))

    def _eval(path: str, family: str, is_bundled: bool) -> ResolvedFont:
        cps = read_font_codepoints(path)
        miss_req = _audit_codepoints(texts_list, cps, include_probe=False)
        return ResolvedFont(path=path, family_name=family, is_bundled=is_bundled, missing_chars=miss_req, codepoints=cps)

    def _probe_missing_count(cps: frozenset[int]) -> int:
        return sum(1 for ch in CORE_GLYPH_PROBE if ord(ch) not in cps)

    # Step A: 本地自定义/缓存字体目录（优先检查固定完整字体）
    local_cands: List[Tuple[str, str, bool]] = []
    if os.path.isdir(base_dir):
        preferred = os.path.join(base_dir, COMPLETE_FONT_FILENAME)
        if os.path.isfile(preferred):
            local_cands.append((preferred, COMPLETE_FONT_FAMILY, False))
        for fn in sorted(os.listdir(base_dir)):
            if fn.lower() == COMPLETE_FONT_FILENAME.lower():
                continue
            if fn.lower().endswith((".ttf", ".otf", ".ttc")):
                fp = os.path.join(base_dir, fn)
                if os.path.isfile(fp):
                    local_cands.append((fp, _guess_family_name(fp), False))

    for fp, fam, is_b in local_cands:
        if not _valid_format(fp):
            continue
        rf = _eval(fp, fam, is_b)
        if len(rf.missing_chars) == 0 and _probe_missing_count(rf.codepoints) == 0:
            return rf

    # Step B: 游戏自带候选字体（仅在 0 缺字时直接采用，拒绝裁剪子集字体）
    bundled_norm: List[Tuple[str, str, bool]] = []
    for item in (bundled_candidates or ()):
        if isinstance(item, tuple):
            fp, fam = item[0], item[1]
        else:
            fp, fam = item, _guess_family_name(item)
        if fp and os.path.isfile(fp):
            bundled_norm.append((fp, fam, True))

    for fp, fam, is_b in bundled_norm:
        if not _valid_format(fp):
            continue
        rf = _eval(fp, fam, is_b)
        if len(rf.missing_chars) == 0 and _probe_missing_count(rf.codepoints) == 0:
            return rf

    # Step C: 按需下载完整开源静态 TTF 字体（默认 33Turbo + SHA-256 校验）
    if allow_download and os.environ.get("LGT_NO_FONT_DOWNLOAD") != "1":
        dl_path = ensure_complete_chinese_font(
            fonts_dir=base_dir,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        if dl_path and _valid_format(dl_path):
            return _eval(dl_path, COMPLETE_FONT_FAMILY, False)

    # Step D: 离线兜底——汇总所有合法候选，按缺字最少排序
    all_cands: List[Tuple[str, str, bool]] = []
    seen = set()

    def _add_cand(fp: str, fam: str, is_b: bool) -> None:
        if not fp or not os.path.isfile(fp):
            return
        nk = os.path.normcase(os.path.abspath(fp))
        if nk in seen:
            return
        seen.add(nk)
        all_cands.append((fp, fam, is_b))

    for fp, fam, is_b in local_cands:
        _add_cand(fp, fam, is_b)
    for fp, fam, is_b in bundled_norm:
        _add_cand(fp, fam, is_b)
    for fp in SYSTEM_TTF_CANDIDATES:
        _add_cand(fp, _guess_family_name(fp), False)
    if not prefer_ttf_only:
        for fp in SYSTEM_TTC_CANDIDATES:
            _add_cand(fp, _guess_family_name(fp), False)

    best: Optional[Tuple[Tuple[int, int, int], ResolvedFont]] = None
    for fp, fam, is_b in all_cands:
        if not _valid_format(fp):
            continue
        rf = _eval(fp, fam, is_b)
        score = (sum(rf.missing_chars.values()), _probe_missing_count(rf.codepoints), 0 if is_b else 1)
        if best is None or score < best[0]:
            best = (score, rf)
    return best[1] if best is not None else None


def apply_cmap_fallback_replacements(
    text: str,
    codepoints: frozenset[int],
) -> Tuple[str, int]:
    """仅在离线兜底且目标字体缺失特定字符时执行等形标点/符号替换。"""
    if not text or not codepoints:
        return text, 0
    replaced = 0
    out_chars: List[str] = []
    changed = False
    for ch in text:
        if ord(ch) in codepoints or ch not in _CMAP_FALLBACK_CHAINS:
            out_chars.append(ch)
            continue
        hit: Optional[str] = None
        for cand in _CMAP_FALLBACK_CHAINS[ch]:
            if all(ord(c) in codepoints for c in cand):
                hit = cand
                break
        if hit is not None:
            out_chars.append(hit)
            replaced += 1
            changed = True
        else:
            out_chars.append(ch)
    if not changed:
        return text, 0
    return "".join(out_chars), replaced
