# -*- coding: utf-8 -*-
"""Windows HTML5 游戏一键转独立 Android APK 模块（实验性，纯 Python 零 Java/SDK 依赖）。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import shutil
import uuid
import mmap
import tempfile
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import httpx

from .apk_patcher import (
    ANDROID_APK_MAX_ENTRIES, ANDROID_APK_MAX_U32, ANDROID_APK_SIG_RESERVE,
    _AlignedApkZipWriter,
    _build_v1_signatures,
    _write_aligned_zip_entry,
    load_or_create_apk_signer,
    sign_apk_v2,
    verify_apk_v2_signature,
)
from .config import ROOT
from .patcher import (
    NWJS_PATCH_JS,
    PATCH_TAG_END,
    PATCH_TAG_START,
    filter_changed_translations,
    resolve_game_engine,
)

try:
    from ._release_pins import PINNED_SHELL_APK_SHA256, PINNED_SHELL_RELEASE_TAG
except ImportError:
    PINNED_SHELL_APK_SHA256 = ""
    PINNED_SHELL_RELEASE_TAG = ""

TEMPLATE_PACKAGE_NAME = "com.lgt.shell.template"
TEMPLATE_APP_LABEL = "LGT WebView Game"
MIN_SHELL_VERSION = (1, 3, 0)
MIN_SHELL_VERSION_CODE = 4
SHELL_APK_FILENAME = "lgt_webview_shell.apk"
SHELL_SHA256SUMS_FILENAME = "SHA256SUMS.txt"
SHELL_CACHE_DIR = os.path.join(ROOT, "20_env", "android_shell")


def _shell_download_urls(filename: str, release_tag: str = "") -> Tuple[str, ...]:
    base = "https://github.com/SELER33/LocalGameTranslator/releases"
    mirrors = ("", "https://gh-proxy.org/", "https://ghfast.top/")
    paths = [f"download/{release_tag}"] if release_tag else []
    paths.append("latest/download")
    return tuple(dict.fromkeys(f"{mirror}{base}/{path}/{filename}" for path in paths for mirror in mirrors))


SHELL_APK_URLS = _shell_download_urls(SHELL_APK_FILENAME)

SHIM_TAG_START = "<!-- LGT_ANDROID_SHIM_START -->"
SHIM_TAG_END = "<!-- LGT_ANDROID_SHIM_END -->"

ANDROID_WEBVIEW_SHIM_JS = r"""
(function () {
  "use strict";
  window.__ZH_PATCH_ANDROID_DEFAULT_FONT__ = true;
  // 防止 PC 端 RPG Maker / HTML5 插件直接调用 require('fs'|'path'|'nw.gui') 时抛错中断启动；
  // 同时故意不伪造 process.versions.nw，使 RPG Maker MV/MZ 自动进入 Web/移动端存档模式（localStorage/IndexedDB）。
  if (typeof window.require === "undefined") {
    var noop = function () {};
    var fsStub = {
      existsSync: function () { return false; },
      mkdirSync: noop,
      writeFileSync: noop,
      readFileSync: function () { return ""; },
      unlinkSync: noop,
      readdirSync: function () { return []; },
      statSync: function () { return { isFile: function () { return false; }, isDirectory: function () { return false; } }; }
    };
    var pathStub = {
      join: function () { return Array.prototype.slice.call(arguments).join("/").replace(/\/+/g, "/"); },
      resolve: function () { return Array.prototype.slice.call(arguments).join("/").replace(/\/+/g, "/"); },
      dirname: function (p) { var s = String(p || ""); var i = s.lastIndexOf("/"); return i >= 0 ? s.slice(0, i) : "."; },
      basename: function (p) { var s = String(p || ""); var i = s.lastIndexOf("/"); return i >= 0 ? s.slice(i + 1) : s; }
    };
    var nwWinStub = {
      showDevTools: noop,
      close: noop,
      focus: noop,
      enterFullscreen: noop,
      leaveFullscreen: noop,
      resizeTo: noop,
      moveTo: noop,
      on: noop
    };
    var nwStub = {
      Window: { get: function () { return nwWinStub; } },
      App: { quit: noop, closeAllWindows: noop, argv: [], dataPath: "" }
    };
    window.require = function (mod) {
      if (mod === "fs") return fsStub;
      if (mod === "path") return pathStub;
      if (mod === "nw.gui") return nwStub;
      if (mod === "os") return { platform: function () { return "android"; }, homedir: function () { return "/"; } };
      return {};
    };
  }
})();
""".strip()

WIN_TO_APK_EXPERIMENTAL_NOTICE = (
    "【实验性功能提示 — Win 版转 APK】\n\n"
    "本功能目前为【实验性功能】，目前仅支持以下 HTML5 系 Windows 游戏：\n"
    "  • 独立 Twine HTML\n"
    "  • RPG Maker MV / MZ（NW.js）\n"
    "  • TyranoBuilder\n"
    "  • 通用 NW.js / HTML5 游戏\n\n"
    "暂不支持：Unity（Win 版）、Wolf RPG、Kirikiri、RPGM XP/VX/VX Ace。\n"
    "★ 强烈建议：Ren'Py 游戏请直接获取官方安卓 APK 上传到电脑，使用主界面「注入到 APK...」注入译文，兼容性与触控体验最好。\n\n"
    "可能出现的问题（简略）：\n"
    "  • 依赖 Windows/Node 原生插件的游戏可能报错或黑屏；\n"
    "  • 体积已支持按 Android 单 APK 真实 32 位上限（约 3.95 GB / 65,535 文件，禁用 ZIP64）打包；2 GB–3.95 GB 在主流 Android 10–15 正常可用，少数老旧 Android 7–9 安装器可能失败；\n"
    "  • 纯鼠标悬停 / 复杂键盘操作在手机上可能受限（内置折叠虚拟键）；\n"
    "  • 少数老旧手机 WebView 对 .ogg 音频解码兼容不佳。\n\n"
    "是否继续打开「Win 版转 APK」转换窗口？"
)

_SKIP_DIR_NAMES = frozenset({
    "locales",
    "swiftshader",
    "pnacl",
    "save",
    "saves",
    "__pycache__",
    ".git",
    "crashpad",
})

_SKIP_FILE_EXTS = frozenset({
    ".apk",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".pak",
    ".pdb",
    ".bat",
    ".cmd",
    ".zh_bak",
    ".dmp",
})

_SKIP_FILE_NAMES = frozenset({
    "icudtl.dat",
    "v8_context_snapshot.bin",
    "natives_blob.bin",
    "snapshot_blob.bin",
    "debug.log",
    "credits.html",
    "thumbs.db",
    ".ds_store",
    "uninstall_zh_patch.bat",
    "zh_patch_manifest.json",
    "zh_patch_data.js",
    "zh_patch_nwjs.js",
    "zh_patch.json",
    "lgt_cheat_box.js",
    "_lgt_case_map.json",
    "nwjs.json",
    "d3dcompiler_47.dll",
})

_STORED_MEDIA_EXTS = frozenset({
    ".ogg",
    ".m4a",
    ".mp3",
    ".wav",
    ".mp4",
    ".webm",
    ".rpgmvo",
    ".rpgmvm",
    ".ogg_",
    ".m4a_",
})


@dataclass
class WinToApkInspectResult:
    supported: bool
    engine: str
    sub_engine: str
    game_root: str = ""
    web_root: str = ""
    html_entry_rel: str = ""
    default_app_name: str = ""
    default_icon_path: str = ""
    total_asset_bytes: int = 0
    file_count: int = 0
    ogg_count: int = 0
    detected_patch_path: str = ""
    patch_candidates: List[str] = field(default_factory=list)
    patch_errors: List[str] = field(default_factory=list)
    summary: str = ""
    warnings: List[str] = field(default_factory=list)


# 1. 纯 Python 二进制 AndroidManifest.xml (AXML) 字符串池读写与改包名
_RES_XML_TYPE = 0x0003
_RES_STRING_POOL_TYPE = 0x0001
_UTF8_FLAG = 0x0100


def _decode_utf8_len(buf: bytes, pos: int) -> Tuple[int, int]:
    b = buf[pos]
    if b & 0x80:
        return ((b & 0x7F) << 8) | buf[pos + 1], pos + 2
    return b, pos + 1


def _encode_utf8_len(n: int) -> bytes:
    if n < 0x80:
        return bytes((n,))
    return bytes((0x80 | ((n >> 8) & 0x7F), n & 0xFF))


def _decode_utf16_len(buf: bytes, pos: int) -> Tuple[int, int]:
    u = struct.unpack_from("<H", buf, pos)[0]
    if u & 0x8000:
        u2 = struct.unpack_from("<H", buf, pos + 2)[0]
        return ((u & 0x7FFF) << 16) | u2, pos + 4
    return u, pos + 2


def _encode_utf16_len(n: int) -> bytes:
    if n < 0x8000:
        return struct.pack("<H", n)
    return struct.pack("<HH", 0x8000 | ((n >> 16) & 0x7FFF), n & 0xFFFF)


def _parse_axml_string_pool(axml_bytes: bytes) -> Dict[str, Any]:
    if len(axml_bytes) < 36:
        raise ValueError("AXML 数据过短，无法解析文件头。")
    xml_type, xml_hdr_sz, _xml_total = struct.unpack_from("<HHI", axml_bytes, 0)
    if xml_type != _RES_XML_TYPE or xml_hdr_sz < 8:
        raise ValueError(f"非法 AXML 文件头类型: 0x{xml_type:04x}")

    pool_off = xml_hdr_sz
    p_type, p_hdr_sz, p_chunk_sz, str_cnt, sty_cnt, flags, str_start, sty_start = struct.unpack_from(
        "<HHIIIIII", axml_bytes, pool_off
    )
    if p_type != _RES_STRING_POOL_TYPE or p_hdr_sz < 28 or pool_off + p_chunk_sz > len(axml_bytes):
        raise ValueError(f"非法 AXML ResStringPool 头: type=0x{p_type:04x}, size={p_chunk_sz}")

    is_utf8 = bool(flags & _UTF8_FLAG)
    offsets_pos = pool_off + p_hdr_sz
    offsets = [struct.unpack_from("<I", axml_bytes, offsets_pos + i * 4)[0] for i in range(str_cnt)]
    sty_offsets_pos = offsets_pos + str_cnt * 4
    sty_offsets_raw = axml_bytes[sty_offsets_pos : sty_offsets_pos + sty_cnt * 4]
    strings_base = pool_off + str_start

    strings: List[str] = []
    for rel_off in offsets:
        pos = strings_base + rel_off
        if is_utf8:
            _char_len, pos = _decode_utf8_len(axml_bytes, pos)
            byte_len, pos = _decode_utf8_len(axml_bytes, pos)
            raw = axml_bytes[pos : pos + byte_len]
            strings.append(raw.decode("utf-8", errors="replace"))
        else:
            u16_len, pos = _decode_utf16_len(axml_bytes, pos)
            raw = axml_bytes[pos : pos + u16_len * 2]
            strings.append(raw.decode("utf-16-le", errors="replace"))

    style_data = b""
    if sty_cnt > 0 and sty_start > 0:
        style_data = axml_bytes[pool_off + sty_start : pool_off + p_chunk_sz]

    return {
        "xml_hdr_sz": xml_hdr_sz,
        "p_hdr_sz": p_hdr_sz,
        "p_chunk_sz": p_chunk_sz,
        "str_cnt": str_cnt,
        "sty_cnt": sty_cnt,
        "flags": flags,
        "is_utf8": is_utf8,
        "sty_offsets_raw": sty_offsets_raw,
        "strings": strings,
        "style_data": style_data,
        "tail": axml_bytes[pool_off + p_chunk_sz :],
    }


def read_axml_strings(axml_bytes: bytes) -> List[str]:
    return list(_parse_axml_string_pool(axml_bytes)["strings"])


def patch_axml_strings(axml_bytes: bytes, replacements: Dict[str, str]) -> bytes:
    if not replacements:
        return axml_bytes
    info = _parse_axml_string_pool(axml_bytes)
    new_strings = [replacements.get(s, s) for s in info["strings"]]

    is_utf8 = info["is_utf8"]
    new_offsets: List[int] = []
    str_buf = bytearray()
    for s in new_strings:
        new_offsets.append(len(str_buf))
        if is_utf8:
            raw = s.encode("utf-8")
            u16_len = len(s.encode("utf-16-le")) // 2
            str_buf.extend(_encode_utf8_len(u16_len))
            str_buf.extend(_encode_utf8_len(len(raw)))
            str_buf.extend(raw)
            str_buf.append(0)
        else:
            raw = s.encode("utf-16-le")
            u16_len = len(raw) // 2
            str_buf.extend(_encode_utf16_len(u16_len))
            str_buf.extend(raw)
            str_buf.extend(b"\x00\x00")

    pad = (-len(str_buf)) % 4
    if pad:
        str_buf.extend(b"\x00" * pad)

    p_hdr_sz = info["p_hdr_sz"]
    str_cnt = info["str_cnt"]
    sty_cnt = info["sty_cnt"]
    sty_offsets_raw = info["sty_offsets_raw"]
    style_data = info["style_data"]

    new_str_start = p_hdr_sz + str_cnt * 4 + len(sty_offsets_raw)
    new_sty_start = (new_str_start + len(str_buf)) if (sty_cnt > 0 and style_data) else 0
    new_pool_sz = new_str_start + len(str_buf) + len(style_data)

    xml_hdr_sz = info["xml_hdr_sz"]
    tail = info["tail"]
    new_xml_total = xml_hdr_sz + new_pool_sz + len(tail)

    out = bytearray()
    out.extend(struct.pack("<HHI", _RES_XML_TYPE, xml_hdr_sz, new_xml_total))
    if xml_hdr_sz > 8:
        out.extend(axml_bytes[8:xml_hdr_sz])
    out.extend(
        struct.pack(
            "<HHIIIIII",
            _RES_STRING_POOL_TYPE,
            p_hdr_sz,
            new_pool_sz,
            str_cnt,
            sty_cnt,
            info["flags"],
            new_str_start,
            new_sty_start,
        )
    )
    if p_hdr_sz > 28:
        out.extend(axml_bytes[xml_hdr_sz + 28 : xml_hdr_sz + p_hdr_sz])
    for off in new_offsets:
        out.extend(struct.pack("<I", off))
    out.extend(sty_offsets_raw)
    out.extend(str_buf)
    out.extend(style_data)
    out.extend(tail)
    return bytes(out)


# 2. 支持的 Win HTML5 游戏检测与资源统计
def _should_skip_file(rel_posix: str) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return True
    for d in parts[:-1]:
        if d.lower() in _SKIP_DIR_NAMES:
            return True
    fn_low = parts[-1].lower()
    if fn_low in _SKIP_FILE_NAMES:
        return True
    _, ext = os.path.splitext(fn_low)
    if ext in _SKIP_FILE_EXTS:
        return True
    return False


def _guess_default_app_name(game_root: str, web_root: str) -> str:
    for rel in ("data/System.json", "www/data/System.json"):
        p = os.path.join(web_root, rel)
        if not os.path.isfile(p):
            p = os.path.join(game_root, rel)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8-sig") as f:
                    obj = json.load(f)
                t = str(obj.get("gameTitle") or "").strip()
                if t:
                    return t
            except Exception:
                pass
    pkg = os.path.join(game_root, "package.json")
    if os.path.isfile(pkg):
        try:
            with open(pkg, "r", encoding="utf-8-sig") as f:
                obj = json.load(f)
            nm = str(obj.get("name") or "").strip()
            if nm and nm.lower() not in ("rmmz-game", "game", "nw"):
                return nm
        except Exception:
            pass
    return os.path.basename(os.path.abspath(game_root)) or "WebGame"


def _find_default_icon(game_root: str, web_root: str) -> str:
    for base in (web_root, game_root):
        for rel in ("icon/icon.png", "icon.png", "app_icon.png"):
            cand = os.path.join(base, rel)
            if os.path.isfile(cand):
                try:
                    with open(cand, "rb") as f:
                        if f.read(8) == b"\x89PNG\r\n\x1a\n":
                            return cand
                except OSError:
                    pass
    return ""


def _make_unique_package_name(app_name: str, game_root: str) -> str:
    basis = f"{os.path.abspath(game_root)}|{app_name}".encode("utf-8", errors="ignore")
    digest = hashlib.sha256(basis).hexdigest()[:10]
    return f"com.lgt.g_{digest}"


def _scan_patches(game_root, web_root):
    valid, errors = [], []
    paths = (os.path.abspath(os.path.join(folder, name))
             for name in ("zh_patch.json", "zh_patch_data.js")
             for folder in (web_root, game_root))
    for path in dict.fromkeys(paths):
        if not os.path.isfile(path):
            continue
        try:
            data = _load_translation_dict_from_file(path)
            if not data:
                raise ValueError("无有效译文")
            valid.append((path, len(data)))
        except (OSError, ValueError, RecursionError) as exc:
            errors.append(f"{path}（{exc}）")
    return valid, errors


def _load_translation_dict_from_file(path: str, stats=None) -> Dict[str, str]:
    if os.fspath(path).lower().endswith(".js"):
        with open(path, "r", encoding="utf-8-sig") as f:
            src = f.read()
        m = re.search(r"window\.__ZH_PATCH_INLINE_DICT__\s*=\s*(?=\{)", src, re.S)
        if not m:
            raise ValueError("所选 JS 文件中未找到 window.__ZH_PATCH_INLINE_DICT__ 字典对象。")
        raw_dict, end = json.JSONDecoder().raw_decode(src, m.end())
        if not re.match(r"[ \t]*(?:;|\r|\n|//|/\*|$)", src[end:]):
            raise ValueError("JS 译文必须是独立的 JSON 对象赋值。")
    else:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw_dict = json.load(f)
    if not isinstance(raw_dict, dict):
        raise ValueError("所选 JSON 文件顶层必须是 {原文: 译文} 字典对象。")
    changed = {k: v for k, v in filter_changed_translations(raw_dict).items()
               if k.strip() and not k.startswith("MTool_Meta_DO_NOT_REMOVE")}
    if stats is not None:
        stats.update(total=len(raw_dict), skipped=len(raw_dict) - len(changed))
    return changed


def inspect_win_game_for_apk(game_dir: str) -> WinToApkInspectResult:
    try:
        engine, entry_path, resolved_root = resolve_game_engine(game_dir)
    except Exception as exc:
        return WinToApkInspectResult(
            supported=False,
            engine="unknown",
            sub_engine="unknown",
            summary=str(exc),
        )

    if engine == "renpy":
        return WinToApkInspectResult(
            supported=False,
            engine="renpy",
            sub_engine="renpy",
            game_root=resolved_root,
            summary=(
                "检测到 Ren'Py 游戏。暂不支持将 Win 版 Ren'Py 直接转 APK；"
                "强烈建议直接获取该游戏的官方安卓 APK 上传到电脑，使用主界面「注入到 APK...」注入译文，兼容性与触控体验最佳。"
            ),
        )

    if engine not in ("nwjs", "twine"):
        hints = {
            "unity": "Windows 版 Unity（x64 PE / DXBC）无法在无原工程条件下转为 Android ARM64 APK。",
            "wolf": "Wolf RPG Editor 为闭源 Windows 原生程序，无官方或可用开源安卓壳。",
            "kirikiri": "Kirikiri PC 版依赖大量 Windows 原生 .dll 插件，建议直接使用 Kirikiroid2 模拟器运行。",
            "rpgm_ruby": "RPGM XP/VX/VX Ace 依赖 Ruby RGSS，建议直接使用 JoiPlay 运行，暂不支持转 APK。",
        }
        return WinToApkInspectResult(
            supported=False,
            engine=engine,
            sub_engine=engine,
            game_root=resolved_root,
            summary=f"暂不支持将 {engine} 游戏 Win 版转为 APK。{hints.get(engine, '')}",
        )

    web_root = os.path.dirname(os.path.abspath(entry_path))
    html_entry_rel = os.path.relpath(os.path.abspath(entry_path), web_root).replace("\\", "/")

    sub_engine = "html5"
    if engine == "twine":
        sub_engine = "twine"
    elif os.path.isfile(os.path.join(web_root, "js", "rmmz_core.js")):
        sub_engine = "rpgm_mz"
    elif os.path.isfile(os.path.join(web_root, "js", "rpg_core.js")):
        sub_engine = "rpgm_mv"
    elif os.path.isdir(os.path.join(web_root, "tyrano")):
        sub_engine = "tyrano"

    total_bytes = 0
    file_count = 0
    ogg_count = 0
    for cur_dir, dir_names, file_names in os.walk(web_root):
        dir_names[:] = [d for d in sorted(dir_names) if d.lower() not in _SKIP_DIR_NAMES]
        for fn in sorted(file_names):
            full = os.path.join(cur_dir, fn)
            rel_posix = os.path.relpath(full, web_root).replace("\\", "/")
            if _should_skip_file(rel_posix):
                continue
            try:
                total_bytes += os.path.getsize(full)
                file_count += 1
                if fn.lower().endswith(".ogg"):
                    ogg_count += 1
            except OSError:
                continue

    warnings: List[str] = []
    size_mb = total_bytes / (1024 * 1024)
    if file_count + 4 > ANDROID_APK_MAX_ENTRIES:
        return WinToApkInspectResult(
            supported=False,
            engine=engine,
            sub_engine=sub_engine,
            game_root=resolved_root,
            web_root=web_root,
            file_count=file_count,
            total_asset_bytes=total_bytes,
            summary=f"文件总数（{file_count:,} 个）超出 Android 单 APK 65,535 条目硬上限（v2 签名不支持 ZIP64），无法打包为单个 APK。",
        )
    if total_bytes > 4050 * 1024 * 1024:
        warnings.append(f"游戏原始资源约 {size_mb:.0f} MB，压缩后仍很可能超出 Android 单 APK ~3.95 GB 硬上限，建议先精简视频/音频/贴图。")
    elif total_bytes > 2048 * 1024 * 1024:
        warnings.append(f"游戏资源约 {size_mb:.0f} MB（2 GB–3.95 GB 区间）：将按 Android 32 位无符号上限（无 ZIP64）打包，主流 Android 10–15 可用，少数老旧 Android 7–9 可能安装失败。")
    if ogg_count > 0:
        warnings.append(f"检测到 {ogg_count} 个 .ogg 音频文件，极少数老旧手机 WebView 可能解码异常。")

    app_name = _guess_default_app_name(resolved_root, web_root)
    icon_path = _find_default_icon(resolved_root, web_root)
    candidates, errors = _scan_patches(resolved_root, web_root)
    detected_patch = candidates[0][0] if candidates else ""
    if len(candidates) > 1:
        warnings.append(f"共 {len(candidates)} 份有效补丁，可在指定文件中切换。")
    if errors:
        warnings.append("无效补丁：" + "；".join(errors))
    label_map = {
        "twine": "独立 Twine HTML",
        "rpgm_mv": "RPG Maker MV (NW.js)",
        "rpgm_mz": "RPG Maker MZ (NW.js)",
        "tyrano": "TyranoBuilder",
        "html5": "通用 HTML5 (NW.js)",
    }
    patch_note = (
        f" | 已自动检测到 PC 中文补丁（{os.path.basename(detected_patch)}，{candidates[0][1]:,} 条）"
        if detected_patch
        else (" | 已发现补丁但没有有效译文" if errors else " | 未发现补丁，自动模式将输出原文 APK")
    )
    summary = (
        f"[实验性] 已识别支持引擎：{label_map.get(sub_engine, sub_engine)} | "
        f"资源 {file_count:,} 个文件（约 {size_mb:.1f} MB）{patch_note}"
    )
    return WinToApkInspectResult(
        supported=True,
        engine=engine,
        sub_engine=sub_engine,
        game_root=resolved_root,
        web_root=web_root,
        html_entry_rel=html_entry_rel,
        default_app_name=app_name,
        default_icon_path=icon_path,
        total_asset_bytes=total_bytes,
        file_count=file_count,
        ogg_count=ogg_count,
        detected_patch_path=detected_patch,
        patch_candidates=[p for p, _ in candidates], patch_errors=errors,
        summary=summary,
        warnings=warnings,
    )


# 3. WebView 壳模板校验与按需缓存下载
def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_sha256(value: Optional[str]) -> Optional[str]:
    digest = (value or "").strip().lower()
    if not digest:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("壳模板 SHA-256 必须是 64 位十六进制字符串")
    return digest


def _parse_sha256sums(text: str, filename: str = SHELL_APK_FILENAME) -> Optional[str]:
    target = os.path.basename(filename.replace("\\", "/")).lower()
    for line in text.lstrip("\ufeff").splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+[ *](.+)", line.strip())
        if match and os.path.basename(match[2].replace("\\", "/")).lower() == target:
            return match[1].lower()
    return None


def _fetch_release_shell_sha256(
    urls: Optional[Tuple[str, ...]] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Optional[str]:
    if urls is None:
        urls = _shell_download_urls(SHELL_SHA256SUMS_FILENAME, PINNED_SHELL_RELEASE_TAG)
    for url in urls:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户已取消下载 WebView 壳模板。")
        try:
            with httpx.Client(follow_redirects=True, timeout=10.0) as client:
                resp = client.get(url, headers={"User-Agent": "LocalGameTranslator/1.11"})
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}")
            digest = _parse_sha256sums(resp.text)
            if not digest:
                raise ValueError(f"未找到 {SHELL_APK_FILENAME} 的 SHA-256")
        except Exception as exc:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户已取消下载 WebView 壳模板。") from exc
            if log_cb:
                log_cb(f"[Win转APK] 获取 {url} 失败 ({exc})")
            continue
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户已取消下载 WebView 壳模板。")
        return digest
    return None


def _shell_identity(axml: bytes):
    pool = _parse_axml_string_pool(axml)
    data, strings = pool["tail"], pool["strings"]
    pos = 0
    while pos + 8 <= len(data):
        kind, header, size = struct.unpack_from("<HHI", data, pos)
        if header < 8 or size < header or pos + size > len(data):
            break
        if kind == 0x0102:
            ext = pos + header
            _, name, start, step, count = struct.unpack_from("<IIHHH", data, ext)
            if (strings[name] != "manifest" or start < 20 or step < 20
                    or header + start + step * count > size):
                break
            attrs = {}
            for i in range(count):
                ns, idx, _, _, _, typ, val = struct.unpack_from(
                    "<IIIHBBI", data, ext + start + i * step)
                key = strings[idx]
                if ns == 0xffffffff and key == "package" and typ == 3:
                    attrs[key] = strings[val]
                elif ns != 0xffffffff and strings[ns] == "http://schemas.android.com/apk/res/android":
                    if key == "versionName" and typ == 3:
                        attrs[key] = strings[val]
                    elif key == "versionCode" and typ in (16, 17):
                        attrs[key] = val
            version = attrs.get("versionName", "")
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not attrs.get("versionCode"):
                break
            return attrs.get("package"), tuple(map(int, version.split("."))), attrs["versionCode"]
        pos += size
    raise ValueError("壳模板缺少有效的 Manifest 版本或包名")


def is_valid_shell_template(
    apk_path: str,
    min_version: Optional[Tuple[int, int, int]] = None,
    expected_sha256: Optional[str] = None,
) -> bool:
    if not apk_path or not os.path.isfile(apk_path) or not zipfile.is_zipfile(apk_path):
        return False
    try:
        digest = _normalize_sha256(expected_sha256)
        if digest and _sha256_file(apk_path) != digest:
            return False
        with zipfile.ZipFile(apk_path, "r") as zf:
            names = set(zf.namelist())
            if "AndroidManifest.xml" not in names or "classes.dex" not in names:
                return False
            package, version, code = _shell_identity(zf.read("AndroidManifest.xml"))
            if (package != TEMPLATE_PACKAGE_NAME or TEMPLATE_APP_LABEL not in read_axml_strings(zf.read("AndroidManifest.xml"))
                    or not zf.read("classes.dex").startswith(b"dex\n") or zf.testzip() is not None):
                return False
            if version >= MIN_SHELL_VERSION and code < MIN_SHELL_VERSION_CODE:
                return False
            if min_version is not None and version < min_version:
                return False
            return True
    except Exception:
        return False


def ensure_webview_shell_apk(
    template_apk_path: Optional[str] = None,
    cache_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
    expected_sha256: Optional[str] = None,
) -> str:
    pinned_sha = _normalize_sha256(expected_sha256) or _normalize_sha256(PINNED_SHELL_APK_SHA256)
    if template_apk_path:
        cand = os.path.abspath(template_apk_path)
        if not is_valid_shell_template(cand, min_version=None, expected_sha256=pinned_sha):
            raise ValueError(f"指定的 WebView 壳模板 APK 无效、SHA-256 不匹配或缺少 {TEMPLATE_PACKAGE_NAME}: {cand}")
        return cand

    cdir = os.path.abspath(cache_dir or SHELL_CACHE_DIR)
    cached = os.path.join(cdir, SHELL_APK_FILENAME)
    if is_valid_shell_template(cached, min_version=MIN_SHELL_VERSION, expected_sha256=pinned_sha):
        return cached

    has_legacy_cache = pinned_sha is None and is_valid_shell_template(cached, min_version=None)
    if has_legacy_cache and log_cb:
        log_cb("[Win转APK] 检测到旧版 WebView 壳模板，正在自动拉取新版（增强虚拟手柄）...")

    resolved_sha = pinned_sha or _fetch_release_shell_sha256(log_cb=log_cb, cancel_event=cancel_event)
    if not resolved_sha:
        if has_legacy_cache:
            if log_cb:
                log_cb("[Win转APK] 无法获取官方 SHA256SUMS.txt，继续使用本地旧版壳模板")
            return cached
        raise RuntimeError("无法获取官方 SHA256SUMS.txt，已拒绝在无 SHA-256 校验的情况下下载壳模板。")

    shell_urls = (_shell_download_urls(SHELL_APK_FILENAME, PINNED_SHELL_RELEASE_TAG)
                  if PINNED_SHELL_RELEASE_TAG else SHELL_APK_URLS)
    os.makedirs(cdir, exist_ok=True)
    tmp_part = cached + "." + uuid.uuid4().hex + ".part"

    def _accept_downloaded(path: str, expected_sha256: str) -> bool:
        return is_valid_shell_template(path, min_version=MIN_SHELL_VERSION, expected_sha256=expected_sha256)

    try:
        from .turbo_dl import download_with_33turbo

        def _turbo_prog(frac: float, txt: str):
            if progress_cb:
                progress_cb(0.03 + 0.14 * max(0.0, min(1.0, frac)), txt)

        if download_with_33turbo(
            shell_urls,
            tmp_part,
            expected_sha256=resolved_sha,
            threads=8,
            log_cb=log_cb,
            progress_cb=_turbo_prog if progress_cb else None,
            cancel_event=cancel_event,
        ):
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户已取消下载 WebView 壳模板。")
            if _accept_downloaded(tmp_part, expected_sha256=resolved_sha):
                os.replace(tmp_part, cached)
                if log_cb:
                    log_cb(f"[Win转APK] 33Turbo 下载并校验壳模板通过: {cached}")
                return cached
            try:
                os.remove(tmp_part)
            except OSError:
                pass
            if log_cb:
                log_cb("[安全拦截] 33Turbo 下载的壳模板 SHA-256、格式或版本校验失败，已删除并回退内置通道")
    except Exception as exc:
        if os.path.isfile(tmp_part):
            try:
                os.remove(tmp_part)
            except OSError:
                pass
        if cancel_event and cancel_event.is_set():
            raise
        if log_cb:
            log_cb(f"[Win转APK] 33Turbo 回退内置通道 ({exc})")

    headers = {"User-Agent": "LocalGameTranslator/1.11"}
    errors: List[str] = []
    for url in shell_urls:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户已取消下载 WebView 壳模板。")
        host = url.split("://", 1)[-1].split("/", 1)[0]
        try:
            if log_cb:
                log_cb(f"[Win转APK] 正在通过内置通道下载轻量化 WebView 壳模板: {url}")
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0, read=60.0)) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"HTTP {resp.status_code}")
                    total = int(resp.headers.get("Content-Length") or 0)
                    done = 0
                    with open(tmp_part, "wb") as out_f:
                        for chunk in resp.iter_bytes(65536):
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("用户已取消下载 WebView 壳模板。")
                            out_f.write(chunk)
                            done += len(chunk)
                            if progress_cb and total > 0:
                                progress_cb(0.05 + 0.1 * min(1.0, done / total), f"正在下载 WebView 壳模板 ({done // 1024} KB)...")
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户已取消下载 WebView 壳模板。")
            if not _accept_downloaded(tmp_part, expected_sha256=resolved_sha):
                raise RuntimeError("下载的壳模板 SHA-256、格式或版本校验失败")
            os.replace(tmp_part, cached)
            if log_cb:
                log_cb(f"[Win转APK] 壳模板已缓存至: {cached}")
            return cached
        except Exception as exc:
            msg = f"{host}: {exc}"
            errors.append(msg)
            if os.path.isfile(tmp_part):
                try:
                    os.remove(tmp_part)
                except OSError:
                    pass
            if cancel_event and cancel_event.is_set():
                raise
            if log_cb:
                log_cb(f"[Win转APK] 下载源失败 ({msg})，尝试下一源...")
    if has_legacy_cache:
        if log_cb:
            log_cb("[Win转APK] 新版壳模板暂不可用，继续使用本地已缓存壳模板")
        return cached
    detail = " | ".join(errors) if errors else "未知错误"
    raise RuntimeError(
        f"自动下载 WebView 壳模板失败（各源详情：{detail}）。\n"
        f"请确保最新 GitHub Release 已附带 {SHELL_APK_FILENAME}，或将其手动放入 {cdir} 后重试。"
    )


# 4. HTML 垫片与中文补丁注入 + 主转换流程
def inject_android_shim_into_html(
    html_src: str,
    include_zh_patch: bool = False,
    include_cheat_box: bool = False,
) -> str:
    from .cheat_box import inject_cheat_box_into_html

    shim_re = re.compile(re.escape(SHIM_TAG_START) + r".*?" + re.escape(SHIM_TAG_END), re.S)
    html_src = shim_re.sub("", html_src)

    viewport_meta = ""
    if not re.search(r'<meta[^>]+name=["\']viewport["\']', html_src, re.I):
        viewport_meta = '<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">'

    shim_block = f"{SHIM_TAG_START}{viewport_meta}<script>{ANDROID_WEBVIEW_SHIM_JS}</script>{SHIM_TAG_END}\n"
    if re.search(r"<head[^>]*>", html_src, re.I):
        html_src = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + "\n" + shim_block, html_src, count=1, flags=re.I)
    else:
        html_src = shim_block + html_src

    patch_re = re.compile(re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END), re.S)
    html_src = patch_re.sub("", html_src)
    if include_zh_patch:
        tag = (
            f"\n{PATCH_TAG_START}"
            '<script src="zh_patch_data.js"></script>'
            '<script src="zh_patch_nwjs.js"></script>'
            f"{PATCH_TAG_END}\n"
        )
        main = re.search(r"""<script\b[^>]*?\bsrc\s*=\s*["'](?:\./)?js/main\.js(?:[?#][^"']*)?["']""", html_src, re.I)
        if main:
            html_src = html_src[:main.start()] + tag + html_src[main.start():]
        elif re.search(r"</body>", html_src, re.I):
            html_src = re.sub(r"</body>", lambda _m: tag + "</body>", html_src, count=1, flags=re.I)
        elif re.search(r"</html>", html_src, re.I):
            html_src = re.sub(r"</html>", lambda _m: tag + "</html>", html_src, count=1, flags=re.I)
        else:
            html_src = html_src + tag
    html_src = inject_cheat_box_into_html(html_src, include_cheat_box=include_cheat_box, inline_js=False)
    return html_src


def build_apk_from_win_game(
    game_dir: str,
    out_apk_path: Optional[str] = None,
    json_path: Optional[str] = None,
    app_name: Optional[str] = None,
    icon_png_path: Optional[str] = None,
    template_apk_path: Optional[str] = None,
    shell_cache_dir: Optional[str] = None,
    keystore_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
    auto_detect_patch: bool = True,
    include_cheat_box: bool = False,
) -> Tuple[str, str, str]:
    def _log(msg: str):
        if log_cb:
            log_cb(msg)

    def _prog(frac: float, msg: str):
        if progress_cb:
            progress_cb(max(0.0, min(1.0, frac)), msg)

    info = inspect_win_game_for_apk(game_dir)
    if not info.supported:
        raise RuntimeError(info.summary)

    final_name = (app_name or info.default_app_name or "WebGame").strip()
    pkg_name = _make_unique_package_name(final_name, info.game_root)

    if not out_apk_path:
        safe_stem = re.sub(r'[\\/:*?"<>|]+', "_", final_name).strip(" ._") or "webgame"
        out_apk_path = os.path.join(os.path.dirname(info.game_root), f"{safe_stem}_android_exp.apk")
    abs_out = os.path.abspath(out_apk_path)

    if not abs_out.lower().endswith(".apk"):
        raise ValueError("输出文件必须使用 .apk 扩展名。")
    source = json_path or (info.detected_patch_path if auto_detect_patch else "")
    stats = {"total": 0, "skipped": 0}
    changed_dict = {}
    if source:
        try:
            changed_dict = _load_translation_dict_from_file(source, stats)
            if not changed_dict:
                raise ValueError("没有有效译文")
        except (ValueError, OSError, RecursionError) as exc:
            raise ValueError(f"无法读取译文 {source}：{exc}。请重新选择或明确选择不含译文。") from exc
        _log(f"[Win转APK] 译文 {source}，读取 {stats['total']}，过滤 {stats['skipped']}，有效 {len(changed_dict)}")
    elif auto_detect_patch and info.patch_errors:
        raise ValueError("自动检测的补丁均不可用，请指定文件或选择不含译文。\n" + "\n".join(info.patch_errors))
    if cancel_event and cancel_event.is_set():
        raise RuntimeError("用户已取消转换")
    _prog(0.03, "正在准备轻量化 Android WebView 壳模板...")
    shell_apk = ensure_webview_shell_apk(
        template_apk_path=template_apk_path,
        cache_dir=shell_cache_dir,
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )

    if os.path.normcase(os.path.realpath(abs_out)) == os.path.normcase(os.path.realpath(shell_apk)):
        raise ValueError("输出路径不能覆盖壳模板。")
    with zipfile.ZipFile(shell_apk) as template:
        _, version, code = _shell_identity(template.read("AndroidManifest.xml"))
        shell_entries = sum(not n.endswith("/") and not n.startswith(("META-INF/", "assets/www/"))
                            for n in template.namelist())
    shell_label = ".".join(map(str, version)) + f" (code {code})"
    if version < MIN_SHELL_VERSION:
        info.warnings.append(f"已降级使用旧壳 {shell_label}，可能缺少手柄修复。")
    _log("[Win转APK] 实际壳版本 " + shell_label)
    custom_icon_bytes: Optional[bytes] = None
    chosen_icon = (icon_png_path or info.default_icon_path or "").strip()
    if icon_png_path and not os.path.isfile(chosen_icon):
        raise ValueError(f"指定图标不存在：{chosen_icon}")
    if chosen_icon and os.path.isfile(chosen_icon):
        with open(chosen_icon, "rb") as icf:
            raw_ic = icf.read()
        if raw_ic[:8] == b"\x89PNG\r\n\x1a\n":
            custom_icon_bytes = raw_ic
        elif icon_png_path:
            raise ValueError("所选图标不是有效的 PNG 文件。")

    _log(
        f"[Win转APK] 开始打包（实验性）: {info.sub_engine} | 包名={pkg_name} | 名称={final_name} | "
        f"内嵌译文={len(changed_dict) if changed_dict else 0:,} 条"
    )

    signer = load_or_create_apk_signer(keystore_dir=keystore_dir)
    out_dir = os.path.dirname(abs_out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    fd, tmp_unsigned = tempfile.mkstemp(prefix="lgt_w2a_", suffix=".unsigned.apk", dir=out_dir or None)
    os.close(fd)

    signed = None
    try:
        stored = 0
        asset_files: List[Tuple[str, str]] = []
        case_map: Dict[str, str] = {}
        for cur_dir, dir_names, file_names in os.walk(info.web_root):
            dir_names[:] = [d for d in sorted(dir_names) if d.lower() not in _SKIP_DIR_NAMES]
            for fn in sorted(file_names):
                full = os.path.join(cur_dir, fn)
                rel_posix = os.path.relpath(full, info.web_root).replace("\\", "/")
                if _should_skip_file(rel_posix):
                    continue
                size = os.path.getsize(full)
                if size > ANDROID_APK_MAX_U32:
                    raise ValueError(f"单文件超过 ZIP 容量：{rel_posix}")
                if os.path.splitext(rel_posix.lower())[1] in _STORED_MEDIA_EXTS:
                    stored += size
                asset_files.append((full, rel_posix))
                if rel_posix.lower() in case_map:
                    raise ValueError(f"资源路径仅大小写不同，无法建立唯一索引：{rel_posix}")
                case_map[rel_posix.lower()] = rel_posix

        if info.html_entry_rel.lower() not in case_map:
            raise ValueError("游戏入口文件已丢失，请重新选择目录。")
        if stored > ANDROID_APK_MAX_U32 - ANDROID_APK_SIG_RESERVE:
            raise ValueError("未压缩媒体已超过单 APK 容量，请精简音视频。")
        if shutil.disk_usage(out_dir).free < stored * 2:
            raise ValueError("输出盘可用空间不足以同时容纳临时包和签名包。")
        if len(asset_files) + shell_entries + 4 + (2 if changed_dict else 0) + (1 if include_cheat_box else 0) > ANDROID_APK_MAX_ENTRIES:
            raise RuntimeError(
                f"待打包文件数量（{len(asset_files):,} 个）加上壳与签名文件将超出 Android 单 APK {ANDROID_APK_MAX_ENTRIES:,} 条目硬上限。"
            )

        entry_digests: List[Tuple[str, str]] = []

        def _put_entry(zf: _AlignedApkZipWriter, name: str, data: bytes, comp: int):
            _write_aligned_zip_entry(zf, name, data, comp)
            entry_digests.append((name, base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")))

        with zipfile.ZipFile(shell_apk, "r") as src_shell, _AlignedApkZipWriter(tmp_unsigned) as dst_zf:
            for zi in src_shell.infolist():
                nm = zi.filename
                if nm.endswith("/") or nm.startswith("META-INF/"):
                    continue
                if nm.startswith("assets/www/"):
                    continue
                raw = src_shell.read(zi)
                if nm == "AndroidManifest.xml":
                    raw = patch_axml_strings(
                        raw,
                        {
                            TEMPLATE_PACKAGE_NAME: pkg_name,
                            TEMPLATE_APP_LABEL: final_name,
                        },
                    )
                    _put_entry(dst_zf, nm, raw, zipfile.ZIP_DEFLATED)
                elif custom_icon_bytes is not None and re.match(r"^res/mipmap-[^/]+/ic_launcher\.png$", nm, re.I):
                    _put_entry(dst_zf, nm, custom_icon_bytes, zipfile.ZIP_STORED)
                else:
                    _put_entry(dst_zf, nm, raw, zi.compress_type)

            total_assets = max(1, len(asset_files))
            entry_low = info.html_entry_rel.lower()
            for idx, (full, rel_posix) in enumerate(asset_files):
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户已取消 Win 版转 APK 操作。")
                arc_name = f"assets/www/{rel_posix}"
                if rel_posix.lower() == entry_low:
                    with open(full, "r", encoding="utf-8", errors="replace") as hf:
                        patched_html = inject_android_shim_into_html(
                            hf.read(),
                            include_zh_patch=bool(changed_dict),
                            include_cheat_box=include_cheat_box,
                        ).encode("utf-8")
                    _put_entry(dst_zf, arc_name, patched_html, zipfile.ZIP_DEFLATED)
                else:
                    _, ext = os.path.splitext(rel_posix.lower())
                    comp = zipfile.ZIP_STORED if ext in _STORED_MEDIA_EXTS else zipfile.ZIP_DEFLATED
                    with open(full, "rb") as af:
                        if comp == zipfile.ZIP_STORED and os.fstat(af.fileno()).st_size >= 16 * 1024 * 1024:
                            with mmap.mmap(af.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
                                _put_entry(dst_zf, arc_name, mapped, comp)
                        else:
                            _put_entry(dst_zf, arc_name, af.read(), comp)
                if idx % 100 == 0 or idx == total_assets - 1:
                    _prog(0.18 + 0.56 * ((idx + 1) / total_assets), f"正在封装游戏资源 ({idx + 1}/{total_assets})...")

            entry_dir = info.html_entry_rel.rsplit("/", 1)[0] + "/" if "/" in info.html_entry_rel else ""
            if changed_dict:
                dumped = (
                    json.dumps(changed_dict, ensure_ascii=False, separators=(",", ":"))
                    .replace("</", "<\\/")
                    .replace("\u2028", "\\u2028")
                    .replace("\u2029", "\\u2029")
                )
                data_js = (
                    "window.__ZH_PATCH_ANDROID_DEFAULT_FONT__=true;"
                    f"window.__ZH_PATCH_INLINE_DICT__={dumped};\n"
                ).encode("utf-8")
                data_js_rel = f"{entry_dir}zh_patch_data.js"
                nwjs_js_rel = f"{entry_dir}zh_patch_nwjs.js"
                _put_entry(dst_zf, f"assets/www/{data_js_rel}", data_js, zipfile.ZIP_DEFLATED)
                _put_entry(dst_zf, f"assets/www/{nwjs_js_rel}", NWJS_PATCH_JS.encode("utf-8"), zipfile.ZIP_DEFLATED)
                case_map[data_js_rel.lower()] = data_js_rel
                case_map[nwjs_js_rel.lower()] = nwjs_js_rel

            if include_cheat_box:
                from .cheat_box import CHEAT_BOX_JS_FILENAME, LGT_CHEAT_BOX_JS

                cb_rel = f"{entry_dir}{CHEAT_BOX_JS_FILENAME}"
                _put_entry(dst_zf, f"assets/www/{cb_rel}", LGT_CHEAT_BOX_JS.encode("utf-8"), zipfile.ZIP_DEFLATED)
                case_map[cb_rel.lower()] = cb_rel

            case_map_bytes = json.dumps(
                {"entry": info.html_entry_rel, "map": case_map},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            _put_entry(dst_zf, "assets/www/_lgt_case_map.json", case_map_bytes, zipfile.ZIP_DEFLATED)

            _prog(0.78, "正在写入 v1 JAR 签名...")
            mf_bytes, sf_bytes, rsa_bytes = _build_v1_signatures(entry_digests, signer)
            _write_aligned_zip_entry(dst_zf, "META-INF/MANIFEST.MF", mf_bytes, zipfile.ZIP_DEFLATED)
            _write_aligned_zip_entry(dst_zf, "META-INF/CERT.SF", sf_bytes, zipfile.ZIP_DEFLATED)
            _write_aligned_zip_entry(dst_zf, "META-INF/CERT.RSA", rsa_bytes, zipfile.ZIP_DEFLATED)

        _prog(0.88, "正在写入 APK Signature Scheme v2 签名...")
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户已取消转换")
        if shutil.disk_usage(out_dir).free < os.path.getsize(tmp_unsigned):
            raise ValueError("输出盘剩余空间不足以写入签名包。")
        fd, signed = tempfile.mkstemp(prefix="lgt_signed_", suffix=".apk", dir=out_dir)
        os.close(fd)
        sign_apk_v2(tmp_unsigned, signed, signer)
        ok_sig, sig_msg = verify_apk_v2_signature(signed)
        if not ok_sig:
            raise RuntimeError(f"生成 APK 验签失败：{sig_msg}")
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户已取消转换")
        os.replace(signed, abs_out)
        signed = None
        _prog(1.0, "转换与 v1+v2 双签名完成")

        size_mb = os.path.getsize(abs_out) / (1024 * 1024)
        summary = (
            f"已将 Windows HTML5 游戏打包为独立 APK（实验性），已写入 v1/v2 签名并通过 v2 验签。\n"
            f"引擎：{info.sub_engine} | 包名：{pkg_name}\n"
            f"应用名：{final_name} | 译文：{len(changed_dict) if changed_dict else 0:,} 条\n"
            f"模式：{'指定文件' if json_path else ('自动继承' if auto_detect_patch else '不含译文')} ｜ 来源：{source or '无'}（读取 {stats['total']}，过滤 {stats['skipped']}）\n"
            f"壳版本：{shell_label} ｜ 修改箱：{'已启用' if include_cheat_box else '关闭'} ｜ 真机运行和存档未验证\n"
            f"输出：{abs_out}（{size_mb:.2f} MB）"
        )
        if info.warnings:
            summary += "\n\n【注意事项】\n" + "\n".join(f"• {w}" for w in info.warnings)
        _log(f"[Win转APK完成] {abs_out} ({size_mb:.2f} MB)")
        return info.sub_engine, abs_out, summary
    finally:
        for item in (signed, tmp_unsigned):
            if item is None:
                continue
            try:
                os.remove(item)
            except OSError:
                pass
