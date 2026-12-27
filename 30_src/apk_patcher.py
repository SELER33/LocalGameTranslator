# -*- coding: utf-8 -*-
"""轻量化纯 Python APK 译文注入与双签名模块（一期：Ren'Py APK + RPG Maker MV/MZ / HTML5 WebView APK）。

特性：
- 零外部依赖：无需 Java、Android SDK、apktool、apksigner 或 cryptography；
- 安卓系统默认字体：Ren'Py 运行时探测系统默认中文字体，WebView 切换为 system-ui/sans-serif，不捆绑任何外挂字库；
- 纯 Python ZipAlign：.so 动态库严格 4096 字节页对齐，其余 STORED 条目 4 字节对齐；
- 纯 Python v1 (JAR PKCS#7) + v2 (APK Signature Scheme v2) 双签名，支持 Android 7–15；
- 本地持久 RSA-2048 自签证书（20_env/apk_keystore/），同一电脑重打更新可直接覆盖安装不丢存档。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import struct
import tempfile
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .config import OUTPUT_DIR, ROOT
from .patcher import (
    NWJS_PATCH_JS,
    PATCH_TAG_END,
    PATCH_TAG_START,
    RENPY_PATCH_RPY,
    filter_changed_translations,
)

APK_SIG_BLOCK_MAGIC = b"APK Sig Block 42"
APK_SIGNATURE_SCHEME_V2_BLOCK_ID = 0x7109871A
APK_PADDING_BLOCK_ID = 0x42726577
SIG_RSA_PKCS1_V1_5_WITH_SHA256 = 0x0103
CHUNK_SIZE = 1024 * 1024  # 1 MiB (APK v2 spec)

_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
_ZIP_ALIGN_EXTRA_ID = 0xD935  # Android zipalign padding extra header ID

# Android 单 APK（v2 签名规范禁止 ZIP64）的真实 32 位无符号格式上限
ANDROID_APK_MAX_ENTRIES = 65535
ANDROID_APK_MAX_U32 = 0xFFFFFFFF
ANDROID_APK_SIG_RESERVE = 2 * 1024 * 1024  # 为 v2 签名块 + EOCD 预留 2 MiB

_PACKER_SO_NAMES = (
    "libjiagu.so",
    "libexec.so",
    "libexecmain.so",
    "libdexhelper.so",
    "libsecexe.so",
    "libsecmain.so",
    "libmobisec.so",
    "libnqshield.so",
    "libtup.so",
    "libshell.so",
)

_OLD_META_SIG_RE = re.compile(r"^META-INF/(?:MANIFEST\.MF|[^/]+\.(?:SF|RSA|DSA|EC))$", re.I)


@dataclass
class ApkInspectResult:
    engine: str  # "renpy" | "webview" | "unsupported"
    sub_engine: str  # "renpy_x" | "renpy" | "rpgm_mv_mz" | "tyrano" | "twine" | "html5" | "unity" | "packed" | "unknown"
    entry_root: str = ""
    html_entry: str = ""
    use_x_prefix: bool = False
    summary: str = ""
    warnings: List[str] = field(default_factory=list)
    game_title: str = ""


_MATCH_STOPWORDS = frozenset({
    "android", "apk", "exp", "zh", "cn", "chs", "cht", "en", "eng", "jp", "jpn",
    "signed", "unsigned", "patched", "patch", "extracted", "generic",
    "win", "win32", "win64", "windows", "pc", "mac", "macos", "linux",
    "game", "www", "data", "build", "release", "final", "beta", "alpha", "demo",
    "full", "mod", "ver", "version", "manualtransfile", "translation", "translations",
    "output", "input", "dist", "pack", "locale", "locales", "webgame", "shell", "lgt",
    "hans", "hant",
})

_GENERIC_PARENT_DIRS = frozenset({
    "www", "game", "data", "assets", "patch",
})

_STOP_CLIMB_PARENT_DIRS = frozenset({
    "output", "input", "dist", "50_output", "40_extracted", "30_src", "20_env", "10_input", "00_docs",
})

_GENERIC_JSON_STEMS = frozenset({
    "manualtransfile", "zhpatch", "zhpatchdata", "translations", "translation",
    "strings", "messages", "locale", "locales",
})


def _extract_webview_title_from_zf(
    zf: zipfile.ZipFile,
    names: List[str],
    lower_names: List[str],
    entry_root: str,
    html_entry: str,
) -> str:
    """从已打开的 WebView APK ZIP 中轻量提取内部游戏标题（System.json 优先，回退 <title>）。"""
    sys_target = (entry_root + "data/system.json").lower()
    for orig_n, ln in zip(names, lower_names):
        if ln == sys_target:
            try:
                raw = zf.read(orig_n)[:262144].decode("utf-8", errors="ignore")
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    gt = obj.get("gameTitle")
                    if isinstance(gt, str) and gt.strip():
                        return gt.strip()
            except Exception:
                pass
            break
    if html_entry:
        try:
            html_head = zf.read(html_entry)[:65536].decode("utf-8", errors="ignore")
            m = re.search(r"<title[^>]*>(.*?)</title>", html_head, re.I | re.S)
            if m:
                title = re.sub(r"\s+", " ", m.group(1)).strip()
                if title:
                    return title
        except Exception:
            pass
    return ""


def _extract_apk_title_fast(apk_path: str) -> str:
    """轻量读取 WebView APK 内部 gameTitle / <title>；失败或非 WebView 返回空字符串。"""
    if not apk_path or not os.path.isfile(apk_path) or not zipfile.is_zipfile(apk_path):
        return ""
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            names = zf.namelist()
            lower_names = [n.lower() for n in names]
            html_entry = ""
            for cand in ("assets/www/index.html", "assets/index.html"):
                for orig_n, ln in zip(names, lower_names):
                    if ln == cand:
                        html_entry = orig_n
                        break
                if html_entry:
                    break
            if not html_entry:
                for orig_n, ln in zip(names, lower_names):
                    if ln.startswith("assets/") and ln.endswith("/index.html") and ln.count("/") == 2:
                        html_entry = orig_n
                        break
            if not html_entry:
                return ""
            entry_root = html_entry.rsplit("/", 1)[0] + "/"
            return _extract_webview_title_from_zf(zf, names, lower_names, entry_root, html_entry)
    except Exception:
        return ""


def _normalize_match_tokens(text: str) -> Set[str]:
    """将文件名/游戏标题规整为用于匹配防呆的核心词元集合。"""
    if not text:
        return set()
    s = str(text).strip()
    for ext in (".zh.json", ".json", ".js", ".apk", ".zip"):
        if s.lower().endswith(ext):
            s = s[: -len(ext)]
            break
    # 拆分驼峰边界
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    parts = re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", s)
    tokens: Set[str] = set()
    for part in parts:
        low = part.lower()
        if not low:
            continue
        if low.isdigit():
            continue
        if re.fullmatch(r"v\d+[a-z0-9]*", low):
            continue
        if low.isascii() and len(low) <= 1:
            continue
        if low in _MATCH_STOPWORDS:
            continue
        tokens.add(low)
    return tokens


def _collect_json_tokens(json_path: str) -> Set[str]:
    """提取译文 JSON/JS 对应的游戏词元；通用文件名（如 zh_patch.json）回溯最多 2 级父目录。"""
    if not json_path:
        return set()
    norm = os.path.normpath(json_path)
    base = os.path.basename(norm)
    stem = base
    for ext in (".zh.json", ".json", ".js", ".apk", ".zip"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    compact_stem = re.sub(r"[^a-z0-9]+", "", stem.lower())
    if compact_stem not in _GENERIC_JSON_STEMS:
        base_tokens = _normalize_match_tokens(base)
        if base_tokens:
            return base_tokens
    cur = os.path.dirname(norm)
    for _ in range(2):
        parent = os.path.basename(cur)
        if not parent:
            break
        plow = parent.lower()
        if plow in _STOP_CLIMB_PARENT_DIRS or re.match(r"^\d+_", plow):
            break
        if plow not in _GENERIC_PARENT_DIRS:
            ptoks = _normalize_match_tokens(parent)
            if ptoks:
                return ptoks
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    return set()


def _tokens_overlap(a: Set[str], b: Set[str]) -> bool:
    """判断两组核心词元是否存在有效重合（精确交集或长词包含）。"""
    if not a or not b:
        return False
    if a & b:
        return True
    for ta in a:
        for tb in b:
            if ta.isascii() and tb.isascii():
                if len(ta) >= 4 and len(tb) >= 4 and (ta in tb or tb in ta):
                    return True
            else:
                if len(ta) >= 2 and len(tb) >= 2 and (ta in tb or tb in ta):
                    return True
    return False


def check_target_json_match(
    target_path: str,
    json_path: str,
    *,
    apk_title: Optional[str] = None,
) -> Tuple[bool, str]:
    """校验目标 APK/游戏目录与所选译文 JSON 是否匹配；返回 (是否放行, 警告文案)。"""
    target_name = os.path.basename(os.path.normpath(target_path)) if target_path else ""
    json_name = os.path.basename(os.path.normpath(json_path)) if json_path else ""
    target_tokens = _normalize_match_tokens(target_name)
    if apk_title:
        target_tokens |= _normalize_match_tokens(apk_title)
    json_tokens = _collect_json_tokens(json_path)

    # 任一侧无有效游戏特征词元（如通用文件名 ManualTransFile.zh.json），视为无法判定并放行避免误报
    if not target_tokens or not json_tokens:
        return True, ""
    if _tokens_overlap(target_tokens, json_tokens):
        return True, ""

    target_desc = f"「{target_name}」"
    if apk_title and apk_title.strip() and apk_title.strip().lower() not in target_name.lower():
        target_desc += f"（内部标题：{apk_title.strip()}）"
    warn = (
        f"检测到目标 {target_desc} 与所选译文「{json_name}」名称不匹配！\n"
        "若注入其他游戏的译文，游戏内几乎不会显示翻译（仅偶尔碰巧重合的个别短词会被替换）。"
    )
    return False, warn


def check_apk_json_match(
    apk_path: str,
    json_path: str,
    *,
    apk_title: Optional[str] = None,
) -> Tuple[bool, str]:
    """校验目标 APK 与所选译文 JSON 是否匹配；未传入 apk_title 时自动轻量探测内部标题。"""
    resolved_title = _extract_apk_title_fast(apk_path) if apk_title is None else apk_title
    return check_target_json_match(apk_path, json_path, apk_title=resolved_title)


def find_matching_translated_json(
    target_path: str,
    output_dir: Optional[str] = None,
    *,
    apk_title: Optional[str] = None,
) -> str:
    """在 output_dir（默认 OUTPUT_DIR）中按修改时间倒序查找与目标游戏名匹配的译文 .json；无匹配返回空串。"""
    search_dir = output_dir or OUTPUT_DIR
    if not search_dir or not os.path.isdir(search_dir):
        return ""
    target_name = os.path.basename(os.path.normpath(target_path)) if target_path else ""
    target_tokens = _normalize_match_tokens(target_name)
    if apk_title:
        target_tokens |= _normalize_match_tokens(apk_title)
    if not target_tokens:
        return ""

    cands: List[str] = []
    try:
        for fn in os.listdir(search_dir):
            if fn.lower().endswith(".json"):
                fp = os.path.join(search_dir, fn)
                if os.path.isfile(fp):
                    cands.append(fp)
    except OSError:
        return ""

    cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for fp in cands:
        jtoks = _collect_json_tokens(fp)
        if jtoks and _tokens_overlap(target_tokens, jtoks):
            return fp
    return ""


# ============================================================================
# 1. 纯 Python APK 引擎探测（仅读取 ZIP 中央目录，不解压整包）
# ============================================================================
def inspect_apk(apk_path: str) -> ApkInspectResult:
    """毫秒级识别 APK 引擎类型并提前拦截 Unity / 加固壳等不支持的安装包。"""
    if not apk_path or not os.path.isfile(apk_path):
        raise FileNotFoundError(f"找不到 APK 文件: {apk_path}")
    if not zipfile.is_zipfile(apk_path):
        return ApkInspectResult(
            engine="unsupported",
            sub_engine="unknown",
            summary="所选文件不是有效的 ZIP/APK 安装包。",
        )

    with zipfile.ZipFile(apk_path, "r") as zf:
        names = zf.namelist()
        lower_names = [n.lower() for n in names]

        # 1) 加固壳检测
        for ln in lower_names:
            base = ln.rsplit("/", 1)[-1]
            if base in _PACKER_SO_NAMES or re.match(r"^libshella-[\d.]+\.so$", base):
                return ApkInspectResult(
                    engine="unsupported",
                    sub_engine="packed",
                    summary=f"检测到商业加固壳组件（{base}），修改并重签名可能导致闪退，已中止。",
                )

        # 2) Unity APK 检测（一期暂不支持静态回写）
        has_unity_data = any(ln.startswith("assets/bin/data/") for ln in lower_names)
        has_unity_so = any(ln.startswith("lib/") and ln.endswith("/libunity.so") for ln in lower_names)
        if has_unity_data or has_unity_so:
            return ApkInspectResult(
                engine="unsupported",
                sub_engine="unity",
                summary="检测到 Unity APK。一期轻量化方案仅支持 Ren'Py 与 RPG Maker MV/MZ / HTML5 WebView APK，暂不支持 Unity APK 静态资产回写。",
            )

        # 3) Ren'Py APK 检测（官方 Android 打包默认使用 assets/x-game/ 与 x- 前缀）
        has_x_game = any(ln.startswith("assets/x-game/") for ln in lower_names)
        has_game = any(ln.startswith("assets/game/") for ln in lower_names)
        has_renpy_so = any(ln.startswith("lib/") and "librenpython.so" in ln for ln in lower_names)
        if has_x_game:
            return ApkInspectResult(
                engine="renpy",
                sub_engine="renpy_x",
                entry_root="assets/x-game/",
                use_x_prefix=True,
                summary="识别为 Ren'Py Android APK（assets/x-game/，x- 前缀打包；运行时自动调用安卓系统默认字体）",
            )
        if has_game or has_renpy_so:
            return ApkInspectResult(
                engine="renpy",
                sub_engine="renpy",
                entry_root="assets/game/",
                use_x_prefix=False,
                summary="识别为 Ren'Py Android APK（assets/game/；运行时自动调用安卓系统默认字体）",
            )

        # 4) WebView / RPG Maker MV&MZ / Tyrano / Twine HTML5 APK 检测
        html_entry = ""
        for cand in ("assets/www/index.html", "assets/index.html"):
            for orig_n, ln in zip(names, lower_names):
                if ln == cand:
                    html_entry = orig_n
                    break
            if html_entry:
                break
        if not html_entry:
            for orig_n, ln in zip(names, lower_names):
                if ln.startswith("assets/") and ln.endswith("/index.html") and ln.count("/") == 2:
                    html_entry = orig_n
                    break

        if html_entry:
            entry_root = html_entry.rsplit("/", 1)[0] + "/"
            er_low = entry_root.lower()
            is_rpgm = any(
                ln.startswith(er_low) and ln.endswith(("data/system.json", "js/rpg_core.js", "js/rmmz_core.js"))
                for ln in lower_names
            )
            is_tyrano = any(ln.startswith(er_low + "tyrano/") for ln in lower_names)
            is_twine = False
            if not is_rpgm and not is_tyrano:
                try:
                    html_head = zf.read(html_entry)[:65536].decode("utf-8", errors="ignore")
                    if "<tw-storydata" in html_head.lower():
                        is_twine = True
                except Exception:
                    pass

            if is_rpgm:
                sub, desc = "rpgm_mv_mz", "RPG Maker MV/MZ WebView APK"
            elif is_tyrano:
                sub, desc = "tyrano", "TyranoBuilder WebView APK"
            elif is_twine:
                sub, desc = "twine", "Twine / SugarCube WebView APK"
            else:
                sub, desc = "html5", "通用 HTML5 WebView APK"

            game_title = _extract_webview_title_from_zf(zf, names, lower_names, entry_root, html_entry)
            return ApkInspectResult(
                engine="webview",
                sub_engine=sub,
                entry_root=entry_root,
                html_entry=html_entry,
                use_x_prefix=False,
                summary=f"识别为 {desc}（入口 {html_entry}；内联词典免 CORS，使用安卓系统默认字体）",
                game_title=game_title,
            )

    return ApkInspectResult(
        engine="unsupported",
        sub_engine="unknown",
        summary="未在 APK 的 assets/ 中检测到 Ren'Py 或 WebView 游戏入口（一期不支持原生/其他引擎）。",
    )


# ============================================================================
# 2. 纯 Python ASN.1 DER 编码 / 解码 + RSA-2048 密钥与证书生成
# ============================================================================
def _der_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    out = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(out)]) + out


def _der_tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(body)) + body


def _der_int(val: int) -> bytes:
    if val == 0:
        return _der_tlv(0x02, b"\x00")
    nbytes = (val.bit_length() + 8) // 8
    raw = val.to_bytes(nbytes, "big", signed=True)
    # 保证最小编码
    while len(raw) > 1 and raw[0] == 0 and (raw[1] & 0x80) == 0:
        raw = raw[1:]
    while len(raw) > 1 and raw[0] == 0xFF and (raw[1] & 0x80) == 0x80:
        raw = raw[1:]
    return _der_tlv(0x02, raw)


def _der_seq(*items: bytes) -> bytes:
    return _der_tlv(0x30, b"".join(items))


def _der_set(*items: bytes) -> bytes:
    return _der_tlv(0x31, b"".join(items))


def _der_oid(raw_oid: bytes) -> bytes:
    return _der_tlv(0x06, raw_oid)


def _der_null() -> bytes:
    return b"\x05\x00"


def _der_octet(data: bytes) -> bytes:
    return _der_tlv(0x04, data)


def _der_bitstring(data: bytes) -> bytes:
    return _der_tlv(0x03, b"\x00" + data)


def _der_utf8(text: str) -> bytes:
    return _der_tlv(0x0C, text.encode("utf-8"))


def _der_utctime(ts: str) -> bytes:
    return _der_tlv(0x17, ts.encode("ascii"))


def _read_der_tlv(buf: bytes, pos: int) -> Tuple[int, bytes, int]:
    if pos + 2 > len(buf):
        raise ValueError("DER 数据越界")
    tag = buf[pos]
    pos += 1
    first = buf[pos]
    pos += 1
    if first < 0x80:
        length = first
    else:
        n_len = first & 0x7F
        if n_len == 0 or pos + n_len > len(buf):
            raise ValueError("DER 长度非法")
        length = int.from_bytes(buf[pos : pos + n_len], "big")
        pos += n_len
    end = pos + length
    if end > len(buf):
        raise ValueError("DER 内容越界")
    return tag, buf[pos:end], end


def _small_primes(limit: int = 2000) -> Tuple[int, ...]:
    sieve = bytearray(b"\x01") * (limit + 1)
    sieve[0:2] = b"\x00\x00"
    for p in range(2, int(limit**0.5) + 1):
        if sieve[p]:
            sieve[p * p : limit + 1 : p] = b"\x00" * len(range(p * p, limit + 1, p))
    return tuple(i for i, flag in enumerate(sieve) if flag)


_SMALL_PRIMES = _small_primes(2000)
_OID_RSA_ENCRYPTION = b"\x2a\x86\x48\x86\xf7\x0d\x01\x01\x01"
_OID_SHA256_WITH_RSA = b"\x2a\x86\x48\x86\xf7\x0d\x01\x01\x0b"
_OID_SHA256 = b"\x60\x86\x48\x01\x65\x03\x04\x02\x01"
_OID_PKCS7_DATA = b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x01"
_OID_PKCS7_SIGNED_DATA = b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02"
_OID_COMMON_NAME = b"\x55\x04\x03"
_OID_ORGANIZATION = b"\x55\x04\x0a"


def _is_probable_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n == p:
            return True
        if n % p == 0:
            return False
    d = n - 1
    s = 0
    while (d & 1) == 0:
        d >>= 1
        s += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    while True:
        cand = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        # 快速小素数筛
        ok = True
        for p in _SMALL_PRIMES:
            if cand % p == 0:
                ok = False
                break
        if ok and _is_probable_prime(cand):
            return cand


def _rsa_sign_sha256(msg: bytes, n: int, d: int) -> bytes:
    key_len = (n.bit_length() + 7) // 8
    digest = hashlib.sha256(msg).digest()
    t = _SHA256_DIGEST_INFO_PREFIX + digest
    ps_len = key_len - len(t) - 3
    if ps_len < 8:
        raise ValueError("RSA 密钥长度不足")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    return sig_int.to_bytes(key_len, "big")


def _rsa_verify_sha256(msg: bytes, sig: bytes, n: int, e: int) -> bool:
    key_len = (n.bit_length() + 7) // 8
    if len(sig) != key_len:
        return False
    sig_int = int.from_bytes(sig, "big")
    if sig_int >= n:
        return False
    em = pow(sig_int, e, n).to_bytes(key_len, "big")
    digest = hashlib.sha256(msg).digest()
    t = _SHA256_DIGEST_INFO_PREFIX + digest
    ps_len = key_len - len(t) - 3
    if ps_len < 8:
        return False
    expected = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    return secrets.compare_digest(em, expected)


def _parse_rsa_spki(spki_der: bytes) -> Tuple[int, int]:
    t0, seq_body, _ = _read_der_tlv(spki_der, 0)
    if t0 != 0x30:
        raise ValueError("SPKI 不是 SEQUENCE")
    _t_alg, _alg_body, pos = _read_der_tlv(seq_body, 0)
    t_bs, bs_body, _ = _read_der_tlv(seq_body, pos)
    if t_bs != 0x03 or not bs_body or bs_body[0] != 0:
        raise ValueError("SPKI 公钥位串非法")
    t_pk, pk_body, _ = _read_der_tlv(bs_body[1:], 0)
    if t_pk != 0x30:
        raise ValueError("RSA 公钥不是 SEQUENCE")
    t_n, n_bytes, pos2 = _read_der_tlv(pk_body, 0)
    t_e, e_bytes, _ = _read_der_tlv(pk_body, pos2)
    if t_n != 0x02 or t_e != 0x02:
        raise ValueError("RSA 公钥参数不是 INTEGER")
    return int.from_bytes(n_bytes, "big"), int.from_bytes(e_bytes, "big")


@dataclass
class ApkSigner:
    n: int
    e: int
    d: int
    serial: int
    cert_der: bytes
    spki_der: bytes
    name_der: bytes

    @classmethod
    def generate(cls) -> "ApkSigner":
        e = 65537
        while True:
            p = _generate_prime(1024)
            q = _generate_prime(1024)
            if p == q:
                continue
            phi = (p - 1) * (q - 1)
            if phi % e == 0:
                continue
            n = p * q
            if n.bit_length() == 2048:
                break
        d = pow(e, -1, phi)
        serial = secrets.randbits(63) | 1

        rsa_pub_der = _der_seq(_der_int(n), _der_int(e))
        alg_rsa = _der_seq(_der_oid(_OID_RSA_ENCRYPTION), _der_null())
        alg_sha256_rsa = _der_seq(_der_oid(_OID_SHA256_WITH_RSA), _der_null())
        spki_der = _der_seq(alg_rsa, _der_bitstring(rsa_pub_der))

        name_der = _der_seq(
            _der_set(_der_seq(_der_oid(_OID_COMMON_NAME), _der_utf8("LocalGameTranslator"))),
            _der_set(_der_seq(_der_oid(_OID_ORGANIZATION), _der_utf8("LocalGameTranslator"))),
        )
        validity_der = _der_seq(_der_utctime("240101000000Z"), _der_utctime("491231235959Z"))
        version_der = _der_tlv(0xA0, _der_int(2))  # X.509 v3
        tbs_der = _der_seq(
            version_der,
            _der_int(serial),
            alg_sha256_rsa,
            name_der,
            validity_der,
            name_der,
            spki_der,
        )
        cert_sig = _rsa_sign_sha256(tbs_der, n, d)
        cert_der = _der_seq(tbs_der, alg_sha256_rsa, _der_bitstring(cert_sig))
        return cls(n=n, e=e, d=d, serial=serial, cert_der=cert_der, spki_der=spki_der, name_der=name_der)

    def build_pkcs7_sig(self, sf_bytes: bytes) -> bytes:
        sig = _rsa_sign_sha256(sf_bytes, self.n, self.d)
        alg_sha256 = _der_seq(_der_oid(_OID_SHA256), _der_null())
        alg_rsa = _der_seq(_der_oid(_OID_RSA_ENCRYPTION), _der_null())
        issuer_and_serial = _der_seq(self.name_der, _der_int(self.serial))
        signer_info = _der_seq(
            _der_int(1),
            issuer_and_serial,
            alg_sha256,
            alg_rsa,
            _der_octet(sig),
        )
        signed_data = _der_seq(
            _der_int(1),
            _der_set(alg_sha256),
            _der_seq(_der_oid(_OID_PKCS7_DATA)),
            _der_tlv(0xA0, self.cert_der),
            _der_set(signer_info),
        )
        return _der_seq(_der_oid(_OID_PKCS7_SIGNED_DATA), _der_tlv(0xA0, signed_data))

    def save(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        payload = {
            "n": hex(self.n),
            "e": hex(self.e),
            "d": hex(self.d),
            "serial": hex(self.serial),
            "cert_der_b64": base64.b64encode(self.cert_der).decode("ascii"),
            "spki_der_b64": base64.b64encode(self.spki_der).decode("ascii"),
            "name_der_b64": base64.b64encode(self.name_der).decode("ascii"),
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "ApkSigner":
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return cls(
            n=int(obj["n"], 16),
            e=int(obj["e"], 16),
            d=int(obj["d"], 16),
            serial=int(obj["serial"], 16),
            cert_der=base64.b64decode(obj["cert_der_b64"]),
            spki_der=base64.b64decode(obj["spki_der_b64"]),
            name_der=base64.b64decode(obj["name_der_b64"]),
        )


def load_or_create_apk_signer(keystore_dir: Optional[str] = None) -> ApkSigner:
    """加载或首次生成本机持久 RSA-2048 自签证书（同一台电脑后续热更新可覆盖安装不丢存档）。"""
    ks_dir = keystore_dir or os.path.join(ROOT, "20_env", "apk_keystore")
    ks_path = os.path.join(ks_dir, "local_apk_signer.json")
    if os.path.isfile(ks_path):
        try:
            return ApkSigner.load(ks_path)
        except Exception:
            pass
    signer = ApkSigner.generate()
    signer.save(ks_path)
    return signer


# ============================================================================
# 3. 纯 Python JAR v1 清单生成、ZipAlign 对齐写入与 APK v2 流式签名/验签
# ============================================================================
def _mf_wrap_line(line: str) -> bytes:
    """按 JAR 规范以 UTF-8 字节 <= 70 折行，续行前加单个空格，使用 CRLF。"""
    raw = line.encode("utf-8")
    if len(raw) <= 70:
        return raw + b"\r\n"
    out = bytearray()
    pos = 0
    first = True
    while pos < len(line):
        limit = 70 if first else 69
        chunk = bytearray()
        while pos < len(line):
            cb = line[pos].encode("utf-8")
            if chunk and len(chunk) + len(cb) > limit:
                break
            chunk.extend(cb)
            pos += 1
        if not first:
            out.extend(b" ")
        out.extend(chunk)
        out.extend(b"\r\n")
        first = False
    return bytes(out)


def _build_v1_signatures(entry_digests: List[Tuple[str, str]], signer: ApkSigner) -> Tuple[bytes, bytes, bytes]:
    mf_buf = bytearray()
    mf_buf.extend(b"Manifest-Version: 1.0\r\n")
    mf_buf.extend(b"Created-By: LocalGameTranslator\r\n\r\n")

    sf_entries = bytearray()
    for name, b64_sha256 in entry_digests:
        section = (
            _mf_wrap_line(f"Name: {name}")
            + _mf_wrap_line(f"SHA-256-Digest: {b64_sha256}")
            + b"\r\n"
        )
        mf_buf.extend(section)
        sec_digest = base64.b64encode(hashlib.sha256(section).digest()).decode("ascii")
        sf_entries.extend(
            _mf_wrap_line(f"Name: {name}")
            + _mf_wrap_line(f"SHA-256-Digest: {sec_digest}")
            + b"\r\n"
        )

    mf_bytes = bytes(mf_buf)
    mf_digest = base64.b64encode(hashlib.sha256(mf_bytes).digest()).decode("ascii")
    sf_buf = bytearray()
    sf_buf.extend(b"Signature-Version: 1.0\r\n")
    sf_buf.extend(b"Created-By: LocalGameTranslator\r\n")
    sf_buf.extend(b"X-Android-APK-Signed: 2\r\n")
    sf_buf.extend(_mf_wrap_line(f"SHA-256-Digest-Manifest: {mf_digest}"))
    sf_buf.extend(b"\r\n")
    sf_buf.extend(sf_entries)
    sf_bytes = bytes(sf_buf)
    rsa_bytes = signer.build_pkcs7_sig(sf_bytes)
    return mf_bytes, sf_bytes, rsa_bytes


def _dos_date_time(dt: Tuple[int, int, int, int, int, int]) -> Tuple[int, int]:
    year, month, day, hour, minute, second = dt
    year = max(1980, min(2107, int(year)))
    dos_time = (int(hour) << 11) | (int(minute) << 5) | (int(second) // 2)
    dos_date = ((year - 1980) << 9) | (int(month) << 5) | int(day)
    return dos_time & 0xFFFF, dos_date & 0xFFFF


class _AlignedApkZipWriter:
    """纯 Python 标准 32 位无符号流式 ZIP 写入器（对齐 Android APK v2 规范：上限 ~3.95 GB / 65,535 文件，绝不写入 ZIP64 记录）。"""

    def __init__(self, path: str):
        self._fp = open(path, "wb")
        self._entries: List[Tuple[int, int, int, int, int, int, int, int, bytes, int]] = []
        self._closed = False

    def __enter__(self) -> "_AlignedApkZipWriter":
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.close()
        return False

    def write_entry(
        self,
        arcname: str,
        data: bytes,
        compress_type: int,
        date_time: Tuple[int, int, int, int, int, int] = (1980, 1, 1, 0, 0, 0),
        external_attr: int = 0o644 << 16,
    ):
        if len(self._entries) >= ANDROID_APK_MAX_ENTRIES:
            raise RuntimeError(
                f"文件数量超出 Android 单 APK 物理硬上限（{ANDROID_APK_MAX_ENTRIES:,} 个条目，标准 32 位 ZIP 不支持 ZIP64）。"
            )
        if any(ord(ch) > 127 for ch in arcname):
            name_bytes = arcname.encode("utf-8")
            flag_bits = 0x0800
        else:
            name_bytes = arcname.encode("ascii")
            flag_bits = 0

        uncomp_size = len(data)
        if uncomp_size > ANDROID_APK_MAX_U32:
            raise RuntimeError(f"单个文件体积超过 4 GB 上限：{arcname}")

        crc = zlib.crc32(data) & 0xFFFFFFFF
        if compress_type == zipfile.ZIP_DEFLATED:
            comp_obj = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
            payload = comp_obj.compress(data) + comp_obj.flush()
            method = zipfile.ZIP_DEFLATED
        else:
            payload = data
            method = zipfile.ZIP_STORED

        comp_size = len(payload)
        lfh_offset = self._fp.tell()
        extra = b""
        if method == zipfile.ZIP_STORED:
            align = 4096 if arcname.lower().endswith(".so") else 4
            base_data_off = lfh_offset + 30 + len(name_bytes)
            pad = (align - (base_data_off % align)) % align
            if 0 < pad < 4:
                pad += align
            if pad >= 4:
                extra = struct.pack("<HH", _ZIP_ALIGN_EXTRA_ID, pad - 4) + (b"\x00" * (pad - 4))

        end_offset = lfh_offset + 30 + len(name_bytes) + len(extra) + comp_size
        if lfh_offset > ANDROID_APK_MAX_U32 or end_offset > ANDROID_APK_MAX_U32 - ANDROID_APK_SIG_RESERVE:
            raise RuntimeError(
                "打包体积超出 Android 单 APK 格式上限（标准 32 位 ZIP / v2 签名上限约 3.95 GB，不支持 ZIP64），"
                "请先精简或压缩游戏内的视频/音频/贴图资源后再试。"
            )

        dos_time, dos_date = _dos_date_time(date_time)
        # Local File Header (30B)
        self._fp.write(
            struct.pack(
                "<IHHHHHIIIHH",
                0x04034B50,
                20,  # version needed
                flag_bits,
                method,
                dos_time,
                dos_date,
                crc,
                comp_size,
                uncomp_size,
                len(name_bytes),
                len(extra),
            )
        )
        self._fp.write(name_bytes)
        if extra:
            self._fp.write(extra)
        if payload:
            self._fp.write(payload)

        self._entries.append(
            (flag_bits, method, dos_time, dos_date, crc, comp_size, uncomp_size, lfh_offset, name_bytes, external_attr)
        )

    def _finish_cd_and_eocd(self, cd_offset_override: Optional[int] = None) -> bytes:
        cd_buf = bytearray()
        for flag_bits, method, dos_time, dos_date, crc, comp_size, uncomp_size, lfh_offset, name_bytes, external_attr in self._entries:
            cd_buf.extend(
                struct.pack(
                    "<IHHHHHHIIIHHHHHII",
                    0x02014B50,
                    20,  # version made by
                    20,  # version needed
                    flag_bits,
                    method,
                    dos_time,
                    dos_date,
                    crc,
                    comp_size,
                    uncomp_size,
                    len(name_bytes),
                    0,  # extra length in CD
                    0,  # comment length
                    0,  # disk number start
                    0,  # internal file attrs
                    external_attr & 0xFFFFFFFF,
                    lfh_offset,
                )
            )
            cd_buf.extend(name_bytes)

        cd_offset = self._fp.tell() if cd_offset_override is None else cd_offset_override
        cd_size = len(cd_buf)
        if (
            cd_offset > ANDROID_APK_MAX_U32 - ANDROID_APK_SIG_RESERVE
            or cd_size > ANDROID_APK_MAX_U32
            or cd_offset + cd_size > ANDROID_APK_MAX_U32 - ANDROID_APK_SIG_RESERVE
        ):
            raise RuntimeError(
                "打包后中央目录超出 Android 单 APK 4 GB 格式上限（约 3.95 GB），不支持 ZIP64。"
            )
        n_entries = len(self._entries)
        eocd = struct.pack(
            "<IHHHHIIH",
            0x06054B50,
            0,
            0,
            n_entries,
            n_entries,
            cd_size,
            cd_offset,
            0,
        )
        return bytes(cd_buf) + eocd

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if not self._fp.closed:
                tail = self._finish_cd_and_eocd()
                self._fp.write(tail)
        finally:
            self._fp.close()


def _write_aligned_zip_entry(
    zf: Any,
    arcname: str,
    data: bytes,
    compress_type: int,
    date_time: Tuple[int, int, int, int, int, int] = (1980, 1, 1, 0, 0, 0),
    external_attr: int = 0o644 << 16,
):
    if hasattr(zf, "write_entry"):
        zf.write_entry(arcname, data, compress_type, date_time=date_time, external_attr=external_attr)
        return
    zi = zipfile.ZipInfo(filename=arcname, date_time=date_time)
    zi.compress_type = compress_type
    zi.external_attr = external_attr
    zi.flag_bits = 0
    if any(ord(ch) > 127 for ch in arcname):
        name_bytes = arcname.encode("utf-8")
        zi.flag_bits |= 0x800
    else:
        name_bytes = arcname.encode("ascii")

    if compress_type == zipfile.ZIP_STORED:
        align = 4096 if arcname.lower().endswith(".so") else 4
        base_data_off = zf.fp.tell() + 30 + len(name_bytes)  # type: ignore[union-attr]
        pad = (align - (base_data_off % align)) % align
        if 0 < pad < 4:
            pad += align
        if pad >= 4:
            zi.extra = struct.pack("<HH", _ZIP_ALIGN_EXTRA_ID, pad - 4) + (b"\x00" * (pad - 4))
    zf.writestr(zi, data)


def _find_zip_eocd(fp, file_size: int) -> Tuple[int, bytes]:
    search_len = min(file_size, 65536 + 22)
    fp.seek(file_size - search_len)
    tail = fp.read(search_len)
    idx = tail.rfind(b"PK\x05\x06")
    while idx >= 0:
        if idx + 22 <= len(tail):
            comment_len = struct.unpack_from("<H", tail, idx + 20)[0]
            if idx + 22 + comment_len == len(tail):
                return file_size - search_len + idx, tail[idx:]
        idx = tail.rfind(b"PK\x05\x06", 0, idx)
    raise ValueError("无法定位 ZIP EOCD 记录，文件可能已损坏。")


def _hash_range_chunks(fp, start: int, length: int, chunk_digests: List[bytes]):
    fp.seek(start)
    remaining = length
    while remaining > 0:
        read_sz = min(CHUNK_SIZE, remaining)
        data = fp.read(read_sz)
        if not data:
            break
        h = hashlib.sha256()
        h.update(b"\xa5")
        h.update(struct.pack("<I", len(data)))
        h.update(data)
        chunk_digests.append(h.digest())
        remaining -= len(data)


def _hash_bytes_chunks(buf: bytes, chunk_digests: List[bytes]):
    pos = 0
    n = len(buf)
    while pos < n:
        part = buf[pos : pos + CHUNK_SIZE]
        h = hashlib.sha256()
        h.update(b"\xa5")
        h.update(struct.pack("<I", len(part)))
        h.update(part)
        chunk_digests.append(h.digest())
        pos += len(part)


def _top_level_digest(chunk_digests: List[bytes]) -> bytes:
    h = hashlib.sha256()
    h.update(b"\x5a")
    h.update(struct.pack("<I", len(chunk_digests)))
    for d in chunk_digests:
        h.update(d)
    return h.digest()


def _lp_bytes(data: bytes) -> bytes:
    return struct.pack("<I", len(data)) + data


def _build_apk_sig_block(v2_value: bytes) -> bytes:
    pairs = bytearray()
    pairs.extend(struct.pack("<QI", 4 + len(v2_value), APK_SIGNATURE_SCHEME_V2_BLOCK_ID))
    pairs.extend(v2_value)

    # 填充至 4096 字节整数倍（规范推荐，保持 4K 页对齐）
    base_total = 8 + len(pairs) + 8 + 16
    rem = base_total % 4096
    if rem != 0:
        pad_needed = 4096 - rem
        if pad_needed < 12:
            pad_needed += 4096
        pad_data_len = pad_needed - 12
        pairs.extend(struct.pack("<QI", 4 + pad_data_len, APK_PADDING_BLOCK_ID))
        pairs.extend(b"\x00" * pad_data_len)

    size_of_block = len(pairs) + 8 + 16
    return struct.pack("<Q", size_of_block) + bytes(pairs) + struct.pack("<Q", size_of_block) + APK_SIG_BLOCK_MAGIC


def sign_apk_v2(unsigned_apk_path: str, out_apk_path: str, signer: ApkSigner):
    """流式为已对齐 APK 注入 APK Signature Scheme v2 签名块（支持大体积 APK，低内存占用）。"""
    file_size = os.path.getsize(unsigned_apk_path)
    with open(unsigned_apk_path, "rb") as fp:
        eocd_pos, eocd_bytes = _find_zip_eocd(fp, file_size)
        cd_size, cd_offset = struct.unpack_from("<II", eocd_bytes, 12)
        if cd_offset == ANDROID_APK_MAX_U32 or cd_size == ANDROID_APK_MAX_U32 or cd_offset + cd_size != eocd_pos:
            raise ValueError(
                "APK 触发了 ZIP64 或中央目录偏移异常（超出 Android 单 APK ~3.95 GB / 65,535 条目上限，v2 签名不支持 ZIP64）。"
            )

        chunk_digests: List[bytes] = []
        _hash_range_chunks(fp, 0, cd_offset, chunk_digests)
        _hash_range_chunks(fp, cd_offset, cd_size, chunk_digests)
        _hash_bytes_chunks(eocd_bytes, chunk_digests)
        top_digest = _top_level_digest(chunk_digests)

        digests_seq = _lp_bytes(_lp_bytes(struct.pack("<I", SIG_RSA_PKCS1_V1_5_WITH_SHA256) + _lp_bytes(top_digest)))
        certs_seq = _lp_bytes(_lp_bytes(signer.cert_der))
        attrs_seq = _lp_bytes(b"")
        signed_data = digests_seq + certs_seq + attrs_seq

        sig = _rsa_sign_sha256(signed_data, signer.n, signer.d)
        sigs_seq = _lp_bytes(_lp_bytes(struct.pack("<I", SIG_RSA_PKCS1_V1_5_WITH_SHA256) + _lp_bytes(sig)))
        signer_entry = _lp_bytes(signed_data) + sigs_seq + _lp_bytes(signer.spki_der)
        v2_value = _lp_bytes(_lp_bytes(signer_entry))

        sig_block = _build_apk_sig_block(v2_value)
        new_cd_offset = cd_offset + len(sig_block)
        if new_cd_offset > ANDROID_APK_MAX_U32:
            raise RuntimeError("注入 v2 签名块后 APK 体积超出 Android 单 APK 4 GB 格式上限（不支持 ZIP64）。")
        patched_eocd = eocd_bytes[:16] + struct.pack("<I", new_cd_offset) + eocd_bytes[20:]

        tmp_out = out_apk_path + ".tmp"
        try:
            with open(tmp_out, "wb") as out_f:
                fp.seek(0)
                rem = cd_offset
                while rem > 0:
                    buf = fp.read(min(CHUNK_SIZE, rem))
                    if not buf:
                        break
                    out_f.write(buf)
                    rem -= len(buf)
                out_f.write(sig_block)
                fp.seek(cd_offset)
                rem = cd_size
                while rem > 0:
                    buf = fp.read(min(CHUNK_SIZE, rem))
                    if not buf:
                        break
                    out_f.write(buf)
                    rem -= len(buf)
                out_f.write(patched_eocd)
            os.replace(tmp_out, out_apk_path)
        except Exception:
            if os.path.exists(tmp_out):
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
            raise


def _read_lp_slice(buf: bytes, pos: int) -> Tuple[bytes, int]:
    if pos + 4 > len(buf):
        raise ValueError("长度前缀越界")
    ln = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    if pos + ln > len(buf):
        raise ValueError("字段内容越界")
    return buf[pos : pos + ln], pos + ln


def verify_apk_v2_signature(apk_path: str) -> Tuple[bool, str]:
    """独立校验 APK Signature Scheme v2 签名块、分块摘要与 RSA-2048 公钥签名。"""
    try:
        file_size = os.path.getsize(apk_path)
        with open(apk_path, "rb") as fp:
            eocd_pos, eocd_bytes = _find_zip_eocd(fp, file_size)
            cd_size, cd_offset = struct.unpack_from("<II", eocd_bytes, 12)
            if cd_offset + cd_size != eocd_pos or cd_offset < 32:
                return False, "ZIP 中央目录或 EOCD 偏移不一致"

            fp.seek(cd_offset - 24)
            tail_block_size = struct.unpack("<Q", fp.read(8))[0]
            magic = fp.read(16)
            if magic != APK_SIG_BLOCK_MAGIC:
                return False, "未找到 APK Sig Block 42 魔数"
            block_total_len = tail_block_size + 8
            block_start = cd_offset - block_total_len
            if block_start < 0:
                return False, "APK Signing Block 起始偏移非法"
            fp.seek(block_start)
            head_block_size = struct.unpack("<Q", fp.read(8))[0]
            if head_block_size != tail_block_size:
                return False, "APK Signing Block 首尾长度不一致"
            pairs_bytes = fp.read(tail_block_size - 24)

            v2_val = None
            p = 0
            while p < len(pairs_bytes):
                if p + 12 > len(pairs_bytes):
                    return False, "Signing Block 键值对截断"
                pair_len, pair_id = struct.unpack_from("<QI", pairs_bytes, p)
                p += 12
                val_len = pair_len - 4
                if val_len < 0 or p + val_len > len(pairs_bytes):
                    return False, "Signing Block 值长度越界"
                if pair_id == APK_SIGNATURE_SCHEME_V2_BLOCK_ID:
                    v2_val = pairs_bytes[p : p + val_len]
                p += val_len
            if v2_val is None:
                return False, "缺少 v2 签名块 (0x7109871a)"

            signers_seq, _ = _read_lp_slice(v2_val, 0)
            signer_entry, _ = _read_lp_slice(signers_seq, 0)
            signed_data, sp = _read_lp_slice(signer_entry, 0)
            sigs_seq, sp = _read_lp_slice(signer_entry, sp)
            spki_der, _ = _read_lp_slice(signer_entry, sp)

            sig_entry, _ = _read_lp_slice(sigs_seq, 0)
            sig_alg = struct.unpack_from("<I", sig_entry, 0)[0]
            sig_bytes, _ = _read_lp_slice(sig_entry, 4)
            if sig_alg != SIG_RSA_PKCS1_V1_5_WITH_SHA256:
                return False, f"不支持的签名算法 ID: 0x{sig_alg:x}"

            n, e = _parse_rsa_spki(spki_der)
            if not _rsa_verify_sha256(signed_data, sig_bytes, n, e):
                return False, "RSA-2048 签名校验失败"

            digests_seq, _ = _read_lp_slice(signed_data, 0)
            dig_entry, _ = _read_lp_slice(digests_seq, 0)
            dig_alg = struct.unpack_from("<I", dig_entry, 0)[0]
            expected_digest, _ = _read_lp_slice(dig_entry, 4)
            if dig_alg != SIG_RSA_PKCS1_V1_5_WITH_SHA256:
                return False, f"不支持的摘要算法 ID: 0x{dig_alg:x}"

            orig_eocd = eocd_bytes[:16] + struct.pack("<I", block_start) + eocd_bytes[20:]
            chunk_digests: List[bytes] = []
            _hash_range_chunks(fp, 0, block_start, chunk_digests)
            _hash_range_chunks(fp, cd_offset, cd_size, chunk_digests)
            _hash_bytes_chunks(orig_eocd, chunk_digests)
            actual_digest = _top_level_digest(chunk_digests)
            if not secrets.compare_digest(actual_digest, expected_digest):
                return False, "APK 分块 SHA-256 摘要不匹配（文件可能被篡改）"
            return True, "APK v2 签名与分块摘要校验通过"
    except Exception as exc:
        return False, f"验签异常: {exc}"


# ============================================================================
# 4. 主入口：将 PC 端 .zh.json 注入并双签名到目标 APK
# ============================================================================
def _inject_webview_html_scripts(html_src: str) -> str:
    block_re = re.compile(re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END), re.S)
    html_src = block_re.sub("", html_src)
    tag = (
        f"\n{PATCH_TAG_START}"
        '<script src="zh_patch_data.js"></script>'
        '<script src="zh_patch_nwjs.js"></script>'
        f"{PATCH_TAG_END}\n"
    )
    main = re.search(r"""<script\b[^>]*?\bsrc\s*=\s*["'](?:\./)?js/main\.js(?:[?#][^"']*)?["']""", html_src, re.I)
    if main:
        return html_src[:main.start()] + tag + html_src[main.start():]
    if re.search(r"</body>", html_src, re.I):
        return re.sub(r"</body>", lambda _m: tag + "</body>", html_src, count=1, flags=re.I)
    if re.search(r"</html>", html_src, re.I):
        return re.sub(r"</html>", lambda _m: tag + "</html>", html_src, count=1, flags=re.I)
    return html_src + tag


def patch_apk_with_json(
    json_path: str,
    apk_path: str,
    out_apk_path: Optional[str] = None,
    keystore_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
    include_cheat_box: bool = False,
) -> Tuple[str, str, str]:
    """将已翻译 .zh.json 注入到 Ren'Py 或 WebView APK，使用安卓系统默认字体并完成对齐 + v1/v2 双签名。

    返回 (engine, output_apk_path, summary_msg)。
    """
    def _log(msg: str):
        if log_cb:
            log_cb(msg)

    def _prog(frac: float, msg: str):
        if progress_cb:
            progress_cb(max(0.0, min(1.0, frac)), msg)

    info = inspect_apk(apk_path)
    if info.engine == "unsupported":
        raise RuntimeError(info.summary)

    abs_apk = os.path.abspath(apk_path)
    if not out_apk_path:
        stem, ext = os.path.splitext(abs_apk)
        out_apk_path = f"{stem}_zh_signed{ext or '.apk'}"
    abs_out = os.path.abspath(out_apk_path)
    if os.path.normcase(abs_apk) == os.path.normcase(abs_out):
        raise ValueError("输出路径不能与源 APK 相同，请保留原版 APK 备份。")

    _prog(0.05, "正在读取译文词典...")
    with open(json_path, "r", encoding="utf-8") as jf:
        raw_dict = json.load(jf)
    if not isinstance(raw_dict, dict):
        raise ValueError("所选 JSON 文件顶层必须是 {原文: 译文} 字典对象。")
    changed = filter_changed_translations(raw_dict)
    if not changed:
        raise ValueError("所选 JSON 文件中没有可用的中文译文条目（译文均与原文相同或为空）。")

    _log(f"[APK注入] {info.summary} | 有效译文 {len(changed):,} 条")

    overrides: Dict[str, Tuple[bytes, int]] = {}
    removals: Set[str] = set()

    if info.engine == "renpy":
        p = "x-" if info.use_x_prefix else ""
        root_dir = info.entry_root
        rpy_entry = f"{root_dir}{p}z_zh_patch.rpy"
        rpyc_entry = f"{root_dir}{p}z_zh_patch.rpyc"
        json_entry = f"{root_dir}{p}zh_patch.json"
        # Ren'Py Android 下 x- 前缀资产保持 ZIP_STORED 最稳妥；不打包任何 .ttf，运行时自动采用手机系统默认字体
        overrides[rpy_entry] = (RENPY_PATCH_RPY.encode("utf-8"), zipfile.ZIP_STORED)
        overrides[json_entry] = (
            json.dumps(changed, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            zipfile.ZIP_STORED,
        )
        removals.add(rpyc_entry.lower())
        if include_cheat_box:
            from .cheat_box import RENPY_CHEAT_BOX_FILENAME, RENPY_CHEAT_BOX_RPY

            overrides[f"{root_dir}{p}{RENPY_CHEAT_BOX_FILENAME}"] = (
                RENPY_CHEAT_BOX_RPY.encode("utf-8"),
                zipfile.ZIP_STORED,
            )
            removals.add(f"{root_dir}{p}{RENPY_CHEAT_BOX_FILENAME}c".lower())
    else:
        from .cheat_box import CHEAT_BOX_JS_FILENAME, LGT_CHEAT_BOX_JS, inject_cheat_box_into_html

        entry_root = info.entry_root
        data_js_entry = f"{entry_root}zh_patch_data.js"
        nwjs_entry = f"{entry_root}zh_patch_nwjs.js"
        dumped = json.dumps(changed, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        data_js = (
            "window.__ZH_PATCH_ANDROID_DEFAULT_FONT__=true;"
            f"window.__ZH_PATCH_INLINE_DICT__={dumped};\n"
        ).encode("utf-8")
        with zipfile.ZipFile(abs_apk, "r") as zf_read:
            raw_html = zf_read.read(info.html_entry).decode("utf-8", errors="replace")
        patched_html_str = _inject_webview_html_scripts(raw_html)
        patched_html_str = inject_cheat_box_into_html(
            patched_html_str, include_cheat_box=include_cheat_box, inline_js=False
        )
        overrides[data_js_entry] = (data_js, zipfile.ZIP_DEFLATED)
        overrides[nwjs_entry] = (NWJS_PATCH_JS.encode("utf-8"), zipfile.ZIP_DEFLATED)
        if include_cheat_box:
            overrides[f"{entry_root}{CHEAT_BOX_JS_FILENAME}"] = (
                LGT_CHEAT_BOX_JS.encode("utf-8"),
                zipfile.ZIP_DEFLATED,
            )
        overrides[info.html_entry] = (patched_html_str.encode("utf-8"), zipfile.ZIP_DEFLATED)

    _prog(0.15, "正在准备本机 RSA-2048 签名证书...")
    signer = load_or_create_apk_signer(keystore_dir=keystore_dir)

    out_dir = os.path.dirname(abs_out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    fd, tmp_unsigned = tempfile.mkstemp(prefix="lgt_apk_", suffix=".unsigned.apk", dir=out_dir or None)
    os.close(fd)

    try:
        entry_digests: List[Tuple[str, str]] = []
        written_lower: Set[str] = set()
        override_by_lower = {k.lower(): (k, v[0], v[1]) for k, v in overrides.items()}

        with zipfile.ZipFile(abs_apk, "r") as src_zf, _AlignedApkZipWriter(tmp_unsigned) as dst_zf:
            infos = src_zf.infolist()
            total = max(1, len(infos))
            for idx, zi in enumerate(infos):
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户已取消 APK 注入操作。")
                name = zi.filename
                low = name.lower()
                if _OLD_META_SIG_RE.match(name) or low in removals:
                    continue
                if name.endswith("/"):
                    continue
                if low in override_by_lower:
                    ov_name, ov_data, ov_comp = override_by_lower[low]
                    _write_aligned_zip_entry(dst_zf, ov_name, ov_data, ov_comp, date_time=zi.date_time, external_attr=zi.external_attr)
                    entry_digests.append((ov_name, base64.b64encode(hashlib.sha256(ov_data).digest()).decode("ascii")))
                    written_lower.add(low)
                else:
                    raw = src_zf.read(zi)
                    _write_aligned_zip_entry(dst_zf, name, raw, zi.compress_type, date_time=zi.date_time, external_attr=zi.external_attr)
                    entry_digests.append((name, base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii")))
                    written_lower.add(low)
                if idx % 200 == 0 or idx == total - 1:
                    _prog(0.2 + 0.5 * ((idx + 1) / total), f"正在对齐并重打包资源 ({idx + 1}/{total})...")

            for low, (ov_name, ov_data, ov_comp) in override_by_lower.items():
                if low not in written_lower:
                    _write_aligned_zip_entry(dst_zf, ov_name, ov_data, ov_comp)
                    entry_digests.append((ov_name, base64.b64encode(hashlib.sha256(ov_data).digest()).decode("ascii")))

            _prog(0.75, "正在写入 v1 JAR 签名...")
            mf_bytes, sf_bytes, rsa_bytes = _build_v1_signatures(entry_digests, signer)
            _write_aligned_zip_entry(dst_zf, "META-INF/MANIFEST.MF", mf_bytes, zipfile.ZIP_DEFLATED)
            _write_aligned_zip_entry(dst_zf, "META-INF/CERT.SF", sf_bytes, zipfile.ZIP_DEFLATED)
            _write_aligned_zip_entry(dst_zf, "META-INF/CERT.RSA", rsa_bytes, zipfile.ZIP_DEFLATED)

        _prog(0.85, "正在生成 APK Signature Scheme v2 签名...")
        sign_apk_v2(tmp_unsigned, abs_out, signer)
        _prog(1.0, "APK 注入与 v1+v2 双签名完成")

        size_mb = os.path.getsize(abs_out) / (1024 * 1024)
        cb_note = " | 修改箱：已启用" if include_cheat_box else ""
        summary = (
            f"已成功注入 {len(changed):,} 条译文并完成 4K 对齐 + v1/v2 双签名！\n"
            f"引擎：{info.sub_engine}（安卓系统默认字体，零外挂字库{cb_note}）\n"
            f"输出：{abs_out}（{size_mb:.2f} MB）"
        )
        _log(f"[APK注入完成] {abs_out} ({size_mb:.2f} MB)")
        return info.engine, abs_out, summary
    finally:
        if os.path.exists(tmp_unsigned):
            try:
                os.remove(tmp_unsigned)
            except OSError:
                pass
