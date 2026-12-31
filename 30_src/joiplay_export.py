# -*- coding: utf-8 -*-
"""JoiPlay 手机直玩导出与局域网扫码传输模块（纯 Python 标准库，不内置/不镜像任何 JoiPlay APK）。"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from .font_manager import is_standalone_ttf, resolve_best_chinese_font
from .img_compress import (
    COMPRESSIBLE_EXTS,
    MIN_COMPRESS_BYTES,
    ImageCompressStats,
    compress_images_with_cache,
)
from .patcher import (
    NWJS_PATCH_JS,
    PATCH_TAG_END,
    PATCH_TAG_START,
    filter_changed_translations,
)

JOIPLAY_OFFICIAL_HOME = "https://joiplay.net/"
JOIPLAY_OFFICIAL_PATREON = "https://www.patreon.com/joiplay"

_ZH_FONT_REL_NAME = "lgt_zh_font.ttf"
_SKIP_EXACT_NAMES = {
    "uninstall_zh_patch.bat",
    "zh_patch_manifest.json",
    "joiplay_手机导入说明.txt",
}
_NWJS_RUNTIME_FILES = {
    "nw.exe",
    "nw.dll",
    "nw_elf.dll",
    "node.dll",
    "ffmpeg.dll",
    "d3dcompiler_47.dll",
    "libegl.dll",
    "libglesv2.dll",
    "vk_swiftshader.dll",
    "vk_swiftshader_icd.json",
    "vulkan-1.dll",
    "icudtl.dat",
    "nw_100_percent.pak",
    "nw_200_percent.pak",
    "resources.pak",
    "v8_context_snapshot.bin",
    "snapshot_blob.bin",
    "natives_blob.bin",
    "credits.html",
    "notification_helper.exe",
    "chrome_elf.dll",
    "chrome_100_percent.pak",
    "chrome_200_percent.pak",
    "debug.log",
    "game.exe",
}
_NWJS_RUNTIME_DIRS = {"locales", "swiftshader", "pnacl", "crashpad"}
_STORED_ZIP_EXTS = {
    ".rpa", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp",
    ".ogg", ".mp3", ".wav", ".m4a", ".flac", ".opus",
    ".mp4", ".webm", ".ogv", ".avi", ".mkv",
    ".rpgmvp", ".png_", ".rpgmvo", ".ogg_", ".rpgmvm", ".m4a_",
    ".ttf", ".otf", ".woff", ".woff2", ".zip", ".7z", ".rar",
}
_WIN_ABS_FONT_RE = re.compile(
    r'([A-Za-z]:\\+[^"\']*?\.(?:ttf|otf|ttc)|[A-Za-z]:/+[^"\']*?\.(?:ttf|otf|ttc))',
    re.I,
)
_RENPY_VER_RE = re.compile(r"version_tuple\s*=\s*\(\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*(\d+))?", re.M)
_RENPY_STR_VER_RE = re.compile(r'version\s*=\s*["\'](\d+)\.(\d+)(?:\.(\d+))?', re.M)

_RENPY_JOIPLAY_PATCH_TEMPLATE = r"""# -*- coding: utf-8 -*-
# LocalGameTranslator JoiPlay portable Chinese patch
init -999 python:
    import json as _lgt_json, os as _lgt_os

    _lgt_dict = {}
    try:
        with renpy.file("zh_patch.json") as _f:
            _raw = _f.read()
        _lgt_dict = _lgt_json.loads(_raw.decode("utf-8-sig"))
    except Exception:
        _lgt_dict = {}

    def _lgt_tr(s):
        if not s or not isinstance(s, str):
            return s
        v = _lgt_dict.get(s)
        if isinstance(v, str) and v:
            return v
        return s

    config.say_menu_text_filter = _lgt_tr
    if "fonts/lgt_zh_font.ttf" and renpy.loadable("fonts/lgt_zh_font.ttf"):
        try:
            config.font_replacement_map = {}
            style.default.font = "fonts/lgt_zh_font.ttf"
        except Exception:
            pass

init 999 python:
    if renpy.loadable("fonts/lgt_zh_font.ttf"):
        try:
            gui.text_font = "fonts/lgt_zh_font.ttf"
            gui.name_text_font = "fonts/lgt_zh_font.ttf"
            gui.interface_text_font = "fonts/lgt_zh_font.ttf"
            gui.button_text_font = "fonts/lgt_zh_font.ttf"
            gui.choice_button_text_font = "fonts/lgt_zh_font.ttf"
        except Exception:
            pass
"""

_FONT_CSS_TAG_START = "<!-- LGT_JOIPLAY_FONT_START -->"
_FONT_CSS_TAG_END = "<!-- LGT_JOIPLAY_FONT_END -->"


@dataclass
class JoiPlayInspectReport:
    game_dir: str
    supported: bool
    engine: str  # renpy | rpgm_mv | rpgm_mz | rpgm_xp | rpgm_vx | rpgm_vxace | tyrano | twine | html5 | unsupported
    engine_label: str
    entry_hint: str
    required_plugins: List[str] = field(default_factory=list)
    original_bytes: int = 0
    estimated_slim_bytes: int = 0
    compressible_image_count: int = 0
    compressible_image_bytes: int = 0
    has_existing_zh_patch: bool = False
    renpy_version: str = ""
    warnings: List[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class JoiPlayExportResult:
    out_path: str
    output_mode: str
    engine: str
    engine_label: str
    files_written: int
    stripped_files: int
    stripped_bytes: int
    final_bytes: int
    font_bundled: bool
    patch_bundled: bool
    image_stats: ImageCompressStats = field(default_factory=ImageCompressStats)
    required_plugins: List[str] = field(default_factory=list)
    entry_hint: str = ""


def _detect_renpy_version(game_dir: str) -> Tuple[str, str]:
    """返回 (版本串, Python 世代说明)。"""
    for rel in ("renpy/vc_version.py", "renpy/__init__.py"):
        fp = os.path.join(game_dir, *rel.split("/"))
        if os.path.isfile(fp):
            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read(8192)
                m = _RENPY_VER_RE.search(txt) or _RENPY_STR_VER_RE.search(txt)
                if m:
                    maj = int(m.group(1))
                    minor = int(m.group(2))
                    patch = int(m.group(3) or 0)
                    ver = f"{maj}.{minor}.{patch}"
                    if maj >= 8 and minor >= 4:
                        return ver, "Python 3.12（需新版 Ren'Py 8 Plugin）"
                    if maj >= 8:
                        return ver, "Python 3.9（需 Ren'Py 8 Plugin）"
                    return ver, "Python 2.7（需 Ren'Py 7 Plugin）"
            except OSError:
                pass
    return "", ""


def _is_stripped_rel(rel: str, engine: str) -> bool:
    norm = rel.replace("\\", "/").lstrip("/")
    low = norm.lower()
    parts = low.split("/")
    base = parts[-1]
    if base in _SKIP_EXACT_NAMES or low.endswith(".zh_bak"):
        return True
    if engine == "renpy":
        # 剔除桌面平台 Python 二进制库与启动脚本
        if len(parts) >= 2 and parts[0] == "lib":
            plat = parts[1]
            if any(plat.startswith(p) for p in ("py2-windows", "py3-windows", "py2-linux", "py3-linux", "py2-darwin", "py3-darwin", "py2-mac", "py3-mac", "windows-", "linux-", "darwin-", "mac-")):
                return True
        if len(parts) == 1 and base.endswith((".sh", ".dll")):
            return True
        if low.startswith(("update/", "game/cache/", "log.txt", "traceback.txt", "errors.txt")):
            return True
    elif engine in ("rpgm_mv", "rpgm_mz"):
        if parts[0] in _NWJS_RUNTIME_DIRS:
            return True
        if len(parts) == 1 and base in _NWJS_RUNTIME_FILES:
            return True
        if len(parts) == 1 and base.endswith((".dll", ".exe", ".pak", ".bin")):
            if base != "package.json":
                return True
    return False


def _detect_joiplay_engine(game_dir: str) -> Tuple[str, str, List[str], str, bool]:
    """返回 (engine_code, label, required_plugins, entry_hint, supported)。"""
    d = os.path.abspath(game_dir)
    if os.path.isdir(os.path.join(d, "game")) and (
        os.path.isdir(os.path.join(d, "renpy"))
        or any(fn.lower().endswith((".rpa", ".rpyc", ".rpy")) for fn in _safe_listdir(os.path.join(d, "game")))
    ):
        ver, py_note = _detect_renpy_version(d)
        lbl = f"Ren'Py {ver}" if ver else "Ren'Py"
        if py_note:
            lbl = f"{lbl} · {py_note}"
        return "renpy", lbl, ["JoiPlay 本体", "Ren'Py Plugin for JoiPlay"], "选择游戏根目录下的 .exe 或 game/script.rpy", True

    if os.path.isfile(os.path.join(d, "www", "data", "System.json")):
        return "rpgm_mv", "RPG Maker MV", ["JoiPlay 本体", "RPG Maker Plugin for JoiPlay"], "选择 www/index.html", True
    if os.path.isfile(os.path.join(d, "data", "System.json")):
        if os.path.isfile(os.path.join(d, "js", "rmmz_core.js")):
            return "rpgm_mz", "RPG Maker MZ", ["JoiPlay 本体", "RPG Maker Plugin for JoiPlay"], "选择 index.html", True
        return "rpgm_mv", "RPG Maker MV / MZ", ["JoiPlay 本体", "RPG Maker Plugin for JoiPlay"], "选择 index.html", True

    if os.path.isfile(os.path.join(d, "Data", "Scripts.rvdata2")) or os.path.isfile(os.path.join(d, "Game.rgss3a")):
        return "rpgm_vxace", "RPG Maker VX Ace", ["JoiPlay 本体", "RPG Maker Plugin for JoiPlay", "RPG Maker VX Ace RTP"], "选择 Game.exe", True
    if os.path.isfile(os.path.join(d, "Data", "Scripts.rvdata")) or os.path.isfile(os.path.join(d, "Game.rgss2a")):
        return "rpgm_vx", "RPG Maker VX", ["JoiPlay 本体", "RPG Maker Plugin for JoiPlay", "RPG Maker VX RTP"], "选择 Game.exe", True
    if os.path.isfile(os.path.join(d, "Data", "Scripts.rxdata")) or os.path.isfile(os.path.join(d, "Game.rgssad")):
        return "rpgm_xp", "RPG Maker XP", ["JoiPlay 本体", "RPG Maker Plugin for JoiPlay", "RPG Maker XP RTP"], "选择 Game.exe", True

    if os.path.isdir(os.path.join(d, "tyrano")) and os.path.isfile(os.path.join(d, "index.html")):
        return "tyrano", "TyranoBuilder", ["JoiPlay 本体（内置 HTML/Tyrano 支持）"], "选择 index.html", True

    if os.path.isfile(os.path.join(d, "index.html")):
        return "html5", "HTML5 / Twine", ["JoiPlay 本体（内置 HTML5 支持）"], "选择 index.html", True
    html_files = [fn for fn in _safe_listdir(d) if fn.lower().endswith(".html")]
    for fn in html_files:
        fp = os.path.join(d, fn)
        try:
            head = open(fp, "r", encoding="utf-8", errors="ignore").read(16384).lower()
            if "tw-storydata" in head or "sugarcube" in head or "harlowe" in head:
                return "twine", "Twine / SugarCube", ["JoiPlay 本体（内置 HTML5 支持）"], f"选择 {fn}", True
        except OSError:
            pass

    # 明确识别不支持的引擎，给出清晰拒绝原因
    if os.path.isdir(os.path.join(d, "Engine", "Binaries")) or any(fn.lower().endswith("-shipping.exe") for fn in _safe_listdir(d)):
        return "unsupported", "Unreal Engine 4/5（JoiPlay 不支持）", [], "", False
    if any(fn.lower().endswith("_data") for fn in _safe_listdir(d)):
        return "unsupported", "Unity（JoiPlay 不支持）", [], "", False
    if any(fn.lower().endswith(".xp3") for fn in _safe_listdir(d)):
        return "unsupported", "Kirikiri / KAG（建议用 Kirikiroid2）", [], "", False
    if os.path.isdir(os.path.join(d, "Data")) and any(fn.lower().endswith(".wolf") for fn in _safe_listdir(os.path.join(d, "Data"))):
        return "unsupported", "Wolf RPG（JoiPlay 暂不支持）", [], "", False
    if os.path.isfile(os.path.join(d, "data.win")):
        return "unsupported", "GameMaker（JoiPlay 暂不支持）", [], "", False
    if any(fn.lower().endswith(".pck") for fn in _safe_listdir(d)):
        return "unsupported", "Godot（建议导出原生 Android 包）", [], "", False
    return "unsupported", "未识别或暂不支持的引擎", [], "", False


def _safe_listdir(path: str) -> List[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def _has_existing_patch(game_dir: str, engine: str) -> bool:
    if engine == "renpy":
        return os.path.isfile(os.path.join(game_dir, "game", "zh_patch.json")) or os.path.isfile(
            os.path.join(game_dir, "game", "z_zh_patch.rpy")
        )
    if engine == "rpgm_mv" and os.path.isdir(os.path.join(game_dir, "www")):
        return os.path.isfile(os.path.join(game_dir, "www", "zh_patch.json")) or os.path.isfile(
            os.path.join(game_dir, "www", "zh_patch_data.js")
        )
    return os.path.isfile(os.path.join(game_dir, "zh_patch.json")) or os.path.isfile(
        os.path.join(game_dir, "zh_patch_data.js")
    )


def inspect_joiplay_game(game_dir: str) -> JoiPlayInspectReport:
    """只读检测目标游戏目录对 JoiPlay 的兼容性、瘦身空间与可压缩图片数量。"""
    base = os.path.abspath(game_dir)
    if not os.path.isdir(base):
        return JoiPlayInspectReport(
            game_dir=base,
            supported=False,
            engine="unsupported",
            engine_label="目录不存在",
            entry_hint="",
            summary="所选游戏目录不存在。",
        )

    engine, label, plugins, entry_hint, supported = _detect_joiplay_engine(base)
    if not supported:
        from .extractor import _iter_nearby_game_dirs

        fallback_hit = None
        for cand in _iter_nearby_game_dirs(base):
            c_eng, c_lbl, c_plugins, c_hint, c_ok = _detect_joiplay_engine(cand)
            if c_ok:
                base = cand
                engine, label, plugins, entry_hint, supported = c_eng, c_lbl, c_plugins, c_hint, c_ok
                break
            if fallback_hit is None and c_lbl and c_lbl != "未识别或暂不支持的引擎":
                fallback_hit = (cand, c_eng, c_lbl, c_plugins, c_hint, c_ok)
        if not supported and label == "未识别或暂不支持的引擎" and fallback_hit is not None:
            base, engine, label, plugins, entry_hint, supported = fallback_hit
    rep = JoiPlayInspectReport(
        game_dir=base,
        supported=supported,
        engine=engine,
        engine_label=label,
        entry_hint=entry_hint,
        required_plugins=list(plugins),
        has_existing_zh_patch=_has_existing_patch(base, engine),
    )
    if engine == "renpy":
        rep.renpy_version, _ = _detect_renpy_version(base)

    warnings: List[str] = []
    has_pyd = False
    has_windll = False

    for root, _ds, fs in os.walk(base):
        for fn in fs:
            fp = os.path.join(root, fn)
            try:
                sz = os.path.getsize(fp)
            except OSError:
                continue
            rel = os.path.relpath(fp, base).replace("\\", "/")
            rep.original_bytes += sz
            if supported and _is_stripped_rel(rel, engine):
                continue
            rep.estimated_slim_bytes += sz
            ext = os.path.splitext(fn)[1].lower()
            if ext in COMPRESSIBLE_EXTS and sz >= MIN_COMPRESS_BYTES:
                rep.compressible_image_count += 1
                rep.compressible_image_bytes += sz
            if engine == "renpy":
                if ext == ".pyd":
                    has_pyd = True
                elif ext == ".rpy" and sz <= 512 * 1024:
                    try:
                        txt = open(fp, "r", encoding="utf-8", errors="ignore").read()
                        if "ctypes.windll" in txt or "winreg" in txt:
                            has_windll = True
                    except OSError:
                        pass

    if not supported:
        rep.summary = f"不支持导出至 JoiPlay：{label}。"
        return rep

    if has_pyd:
        warnings.append("检测到 Windows 原生扩展 (.pyd)，安卓 JoiPlay 无法加载，部分功能可能报错。")
    if has_windll:
        warnings.append("脚本中检测到 Windows 专属调用（ctypes.windll / winreg），安卓端可能触发异常。")
    if rep.estimated_slim_bytes >= 3 * 1024 * 1024 * 1024:
        warnings.append("游戏体积较大（≥ 3 GB），建议开启图片轻度压缩并确保手机预留充足存储空间。")
    if engine == "renpy" and any(fn.lower().endswith(".rpa") for fn in _safe_listdir(os.path.join(base, "game"))):
        warnings.append("检测到 .rpa 封包：包内图片不会单独解压重压，散落图片仍可正常缓存压缩。")

    rep.warnings = warnings
    orig_mb = rep.original_bytes / (1024 * 1024)
    slim_mb = rep.estimated_slim_bytes / (1024 * 1024)
    patch_note = "已含中文补丁" if rep.has_existing_zh_patch else "未检测到中文补丁（可手动选入 .zh.json）"
    rep.summary = (
        f"支持：{label} | 约 {orig_mb:.1f} MB → 瘦身后约 {slim_mb:.1f} MB | "
        f"可压缩图片 {rep.compressible_image_count} 张 | {patch_note}"
    )
    return rep


def _build_guide_text(report: JoiPlayInspectReport, result_name: str, font_bundled: bool, patch_bundled: bool) -> str:
    lines = [
        "=== LocalGameTranslator · JoiPlay 手机直玩导入说明 ===",
        "",
        f"游戏包名：{result_name}",
        f"识别引擎：{report.engine_label}",
        f"内置中文补丁：{'是' if patch_bundled else '否'}",
        f"内置防缺字字体：{'是（fonts/lgt_zh_font.ttf）' if font_bundled else '否'}",
        "",
        "【手机端需安装的组件（请自行从官方渠道获取，本工具不内置或镜像任何 APK）】",
    ]
    for p in report.required_plugins:
        lines.append(f"  - {p}")
    lines.extend([
        "",
        f"官方主页：{JOIPLAY_OFFICIAL_HOME}",
        f"官方发布（含公开免费帖）：{JOIPLAY_OFFICIAL_PATREON}",
        "",
        "【三步导入开玩】",
        "  1. 在手机上使用 ZArchiver 将本压缩包完整解压到任意非系统目录（如 Internal Storage/Games/）。",
        "  2. 打开 JoiPlay，点击右下角「+」添加游戏。",
        f"  3. 入口选择：{report.entry_hint or '游戏根目录入口文件'}，保存后点击图标即可启动。",
        "",
        "提示：本包已按 UTF-8 文件名规范封包，并自动剔除桌面端冗余运行库，不会修改原 PC 游戏目录。",
    ])
    return "\n".join(lines) + "\n"


def _normalize_renpy_patch_rpy(rpy_text: str) -> str:
    """将 PC 端补丁中的 Windows 绝对字体路径改写为相对路径 fonts/lgt_zh_font.ttf。"""
    updated = _WIN_ABS_FONT_RE.sub("fonts/lgt_zh_font.ttf", rpy_text)
    if "lgt_zh_font.ttf" not in updated:
        updated = (
            updated.rstrip()
            + '\n\ninit 999 python:\n'
            + '    if renpy.loadable("fonts/lgt_zh_font.ttf"):\n'
            + '        try:\n'
            + '            style.default.font = "fonts/lgt_zh_font.ttf"\n'
            + '            gui.text_font = "fonts/lgt_zh_font.ttf"\n'
            + '            gui.name_text_font = "fonts/lgt_zh_font.ttf"\n'
            + '            gui.interface_text_font = "fonts/lgt_zh_font.ttf"\n'
            + '        except Exception:\n'
            + '            pass\n'
        )
    return updated


def _inject_html_font_css(html_text: str, font_rel: str) -> str:
    block = (
        f"{_FONT_CSS_TAG_START}\n"
        f"<style>"
        f"@font-face {{ font-family: 'LGTZhFont'; src: url('{font_rel}'); font-display: swap; }} "
        f"body, button, input, select, textarea {{ font-family: 'LGTZhFont', sans-serif !important; }}"
        f"</style>\n"
        f"{_FONT_CSS_TAG_END}"
    )
    cleaned = re.sub(
        re.escape(_FONT_CSS_TAG_START) + r".*?" + re.escape(_FONT_CSS_TAG_END),
        "",
        html_text,
        flags=re.S,
    )
    m = re.search(r"</head\s*>", cleaned, re.I)
    if m:
        return cleaned[: m.start()] + block + "\n" + cleaned[m.start() :]
    return block + "\n" + cleaned


def _inject_html_patch_script(html_text: str, patch_js_rel: str = "zh_patch_data.js", hook_js_rel: str = "zh_patch_nwjs.js") -> str:
    block = (
        f"{PATCH_TAG_START}\n"
        f'<script src="{patch_js_rel}"></script>\n'
        f'<script src="{hook_js_rel}"></script>\n'
        f"{PATCH_TAG_END}"
    )
    cleaned = re.sub(
        re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END),
        "",
        html_text,
        flags=re.S,
    )
    m = re.search(r"</head\s*>", cleaned, re.I)
    if m:
        return cleaned[: m.start()] + block + "\n" + cleaned[m.start() :]
    return block + "\n" + cleaned


def _load_zh_mapping(zh_json_path: str) -> Dict[str, str]:
    with open(zh_json_path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return {}
    return filter_changed_translations(data)


def _write_utf8_zip(
    out_zip_path: str,
    file_entries: Sequence[Tuple[str, str]],
    memory_entries: Dict[str, bytes],
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> int:
    os.makedirs(os.path.dirname(os.path.abspath(out_zip_path)), exist_ok=True)
    tmp_zip = out_zip_path + ".tmp"
    total = len(file_entries) + len(memory_entries)
    done = 0
    try:
        with zipfile.ZipFile(tmp_zip, "w", allowZip64=True) as zf:
            for arc_rel, src_fp in file_entries:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户取消导出")
                arc_norm = arc_rel.replace("\\", "/").lstrip("/")
                ext = os.path.splitext(arc_norm)[1].lower()
                comp = zipfile.ZIP_STORED if ext in _STORED_ZIP_EXTS else zipfile.ZIP_DEFLATED
                zinfo = zipfile.ZipInfo.from_file(src_fp, arcname=arc_norm)
                zinfo.flag_bits |= 0x800  # 强制 UTF-8 文件名位，防止安卓解压乱码
                zinfo.compress_type = comp
                with open(src_fp, "rb") as rf, zf.open(zinfo, "w") as wf:
                    shutil.copyfileobj(rf, wf, length=1024 * 1024)
                done += 1
                if progress_cb and (done % 50 == 0 or done == total):
                    progress_cb(60.0 + 38.0 * done / max(1, total), f"打包中 {done}/{total}")

            for arc_rel, data in sorted(memory_entries.items()):
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("用户取消导出")
                arc_norm = arc_rel.replace("\\", "/").lstrip("/")
                ext = os.path.splitext(arc_norm)[1].lower()
                comp = zipfile.ZIP_STORED if ext in _STORED_ZIP_EXTS else zipfile.ZIP_DEFLATED
                zinfo = zipfile.ZipInfo(arc_norm, date_time=time.localtime(time.time())[:6])
                zinfo.flag_bits |= 0x800
                zinfo.compress_type = comp
                zinfo.external_attr = 0o644 << 16
                zf.writestr(zinfo, data)
                done += 1
        os.replace(tmp_zip, out_zip_path)
    except Exception:
        if os.path.isfile(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
        raise
    return done


def export_for_joiplay(
    game_dir: str,
    out_path: str,
    *,
    output_mode: str = "zip",
    zh_json_path: str = "",
    strip_desktop_runtime: bool = True,
    compress_images: bool = True,
    compress_profile: str = "mild",
    bundle_chinese_font: bool = True,
    allow_tool_download: bool = True,
    cache_dir: Optional[str] = None,
    tools_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> JoiPlayExportResult:
    """只读读取原 PC 游戏目录，生成带中文补丁与防缺字字体的 JoiPlay 手机直玩包或目录。"""
    report = inspect_joiplay_game(game_dir)
    if not report.supported:
        raise RuntimeError(report.summary)
    if output_mode not in ("zip", "dir"):
        raise ValueError(f"不支持的导出模式: {output_mode}")

    base = os.path.abspath(report.game_dir)
    engine = report.engine
    zh_map: Dict[str, str] = {}
    if zh_json_path and os.path.isfile(zh_json_path):
        zh_map = _load_zh_mapping(zh_json_path)

    collected_files: List[Tuple[str, str]] = []
    stripped_files = 0
    stripped_bytes = 0
    for root, _ds, fs in os.walk(base):
        for fn in sorted(fs):
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, base).replace("\\", "/")
            if strip_desktop_runtime and _is_stripped_rel(rel, engine):
                stripped_files += 1
                try:
                    stripped_bytes += os.path.getsize(fp)
                except OSError:
                    pass
                continue
            collected_files.append((rel, fp))

    # 1. 可选图片轻度压缩（持久化哈希缓存复用，避免重复浪费算力）
    img_stats = ImageCompressStats()
    file_source_map: Dict[str, str] = {rel: fp for rel, fp in collected_files}
    if compress_images and report.compressible_image_count > 0:
        if log_cb:
            log_cb(f"[JoiPlay] 开始图片优化（档位={compress_profile}，缓存复用已开启）...")
        def _img_prog(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(pct * 0.55, msg)

        compressed_map, img_stats = compress_images_with_cache(
            collected_files,
            profile=compress_profile,
            cache_dir=cache_dir,
            tools_dir=tools_dir,
            allow_download=allow_tool_download,
            log_cb=log_cb,
            progress_cb=_img_prog,
            cancel_event=cancel_event,
        )
        file_source_map.update(compressed_map)
        if log_cb:
            saved_mb = img_stats.saved_bytes / (1024 * 1024)
            log_cb(
                f"[JoiPlay] 图片优化完成：引擎={img_stats.engine_used}，压缩 {img_stats.compressed_count} 张，"
                f"缓存命中 {img_stats.cache_hits} 张，节省 {saved_mb:.2f} MB"
            )

    # 2. 解析并准备防缺字中文字体
    memory_entries: Dict[str, bytes] = {}
    font_bundled = False
    patch_bundled = report.has_existing_zh_patch or bool(zh_map)
    required_texts: Sequence[str] = list(zh_map.values()) if zh_map else []
    font_bytes: Optional[bytes] = None
    if bundle_chinese_font:
        resolved = resolve_best_chinese_font(
            required_texts=required_texts,
            prefer_ttf_only=True,
            allow_download=allow_tool_download,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        if resolved and resolved.path and os.path.isfile(resolved.path) and is_standalone_ttf(resolved.path):
            with open(resolved.path, "rb") as ff:
                font_bytes = ff.read()

    # 3. 写入补丁与字体（仅写入导出包内存覆盖表，绝不修改原游戏目录）
    if engine == "renpy":
        if font_bytes:
            memory_entries[f"game/fonts/{_ZH_FONT_REL_NAME}"] = font_bytes
            font_bundled = True
        rpy_rel = "game/z_zh_patch.rpy"
        if zh_map:
            memory_entries["game/zh_patch.json"] = json.dumps(zh_map, ensure_ascii=False, indent=2).encode("utf-8")
            memory_entries[rpy_rel] = _RENPY_JOIPLAY_PATCH_TEMPLATE.encode("utf-8")
            patch_bundled = True
        elif rpy_rel in file_source_map and font_bundled:
            with open(file_source_map[rpy_rel], "r", encoding="utf-8", errors="ignore") as rf:
                memory_entries[rpy_rel] = _normalize_renpy_patch_rpy(rf.read()).encode("utf-8")
    elif engine in ("rpgm_mv", "rpgm_mz", "tyrano", "html5", "twine"):
        web_prefix = "www/" if (engine == "rpgm_mv" and os.path.isdir(os.path.join(base, "www"))) else ""
        if font_bytes:
            memory_entries[f"{web_prefix}fonts/{_ZH_FONT_REL_NAME}"] = font_bytes
            font_bundled = True
        html_rel = f"{web_prefix}index.html"
        if engine == "twine" and html_rel not in file_source_map:
            for rel in file_source_map:
                if "/" not in rel and rel.lower().endswith(".html"):
                    html_rel = rel
                    break
        html_txt: Optional[str] = None
        if html_rel in file_source_map:
            with open(file_source_map[html_rel], "r", encoding="utf-8", errors="ignore") as hf:
                html_txt = hf.read()
        if zh_map:
            payload_json = json.dumps(zh_map, ensure_ascii=False).encode("utf-8")
            memory_entries[f"{web_prefix}zh_patch.json"] = payload_json
            memory_entries[f"{web_prefix}zh_patch_data.js"] = (
                f"window.__ZH_PATCH_DICT__ = {json.dumps(zh_map, ensure_ascii=False)};\n"
            ).encode("utf-8")
            memory_entries[f"{web_prefix}zh_patch_nwjs.js"] = NWJS_PATCH_JS.encode("utf-8")
            if html_txt is not None:
                html_txt = _inject_html_patch_script(html_txt)
            patch_bundled = True
        if html_txt is not None and font_bundled:
            html_txt = _inject_html_font_css(html_txt, f"fonts/{_ZH_FONT_REL_NAME}")
        if html_txt is not None and (zh_map or font_bundled):
            memory_entries[html_rel] = html_txt.encode("utf-8")
    elif engine in ("rpgm_xp", "rpgm_vx", "rpgm_vxace"):
        if font_bytes:
            memory_entries[f"Fonts/{_ZH_FONT_REL_NAME}"] = font_bytes
            font_bundled = True
        if zh_map:
            memory_entries["zh_patch.json"] = json.dumps(zh_map, ensure_ascii=False, indent=2).encode("utf-8")
            patch_bundled = True

    memory_entries["JoiPlay_手机导入说明.txt"] = _build_guide_text(
        report,
        os.path.basename(out_path),
        font_bundled=font_bundled,
        patch_bundled=patch_bundled,
    ).encode("utf-8")

    # 剔除将被 memory_entries 覆盖的原始路径，避免重复项
    mem_lower = {k.replace("\\", "/").lower() for k in memory_entries}
    if engine == "renpy" and "game/z_zh_patch.rpy" in mem_lower:
        # 剔除旧的 PC 端编译字节码，确保 JoiPlay 重新编译最新补丁脚本
        mem_lower.add("game/z_zh_patch.rpyc")
    final_file_entries = [
        (rel, file_source_map[rel])
        for rel, _orig in collected_files
        if rel.replace("\\", "/").lower() not in mem_lower
    ]

    if output_mode == "zip":
        written = _write_utf8_zip(
            out_path,
            final_file_entries,
            memory_entries,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        final_bytes = os.path.getsize(out_path)
    else:
        os.makedirs(out_path, exist_ok=True)
        written = 0
        total = len(final_file_entries) + len(memory_entries)
        for rel, src in final_file_entries:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户取消导出")
            dst = os.path.join(out_path, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            written += 1
            if progress_cb and (written % 50 == 0 or written == total):
                progress_cb(60.0 + 38.0 * written / max(1, total), f"写入目录 {written}/{total}")
        for rel, data in memory_entries.items():
            dst = os.path.join(out_path, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as wf:
                wf.write(data)
            written += 1
        final_bytes = sum(
            os.path.getsize(os.path.join(r, fn))
            for r, _ds, fs in os.walk(out_path)
            for fn in fs
        )

    if progress_cb:
        progress_cb(100.0, "JoiPlay 手机直玩包导出完成")

    return JoiPlayExportResult(
        out_path=os.path.abspath(out_path),
        output_mode=output_mode,
        engine=engine,
        engine_label=report.engine_label,
        files_written=written,
        stripped_files=stripped_files,
        stripped_bytes=stripped_bytes,
        final_bytes=final_bytes,
        font_bundled=font_bundled,
        patch_bundled=patch_bundled,
        image_stats=img_stats,
        required_plugins=list(report.required_plugins),
        entry_hint=report.entry_hint,
    )


_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_FAKE_IP_NET = ipaddress.IPv4Network("198.18.0.0/15")
_APIPA_NET = ipaddress.IPv4Network("169.254.0.0/16")
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
_RFC1918_192 = ipaddress.IPv4Network("192.168.0.0/16")
_RFC1918_10 = ipaddress.IPv4Network("10.0.0.0/8")
_RFC1918_172 = ipaddress.IPv4Network("172.16.0.0/12")
_VIRTUAL_ADAPTER_KEYS = (
    "vmware", "vmnet", "virtualbox", "vbox", "vethernet", "hyper-v",
    "wsl", "docker", "tailscale", "zerotier", "wireguard", "wintun",
    "clash", "mihomo", "sing-box", "sstap", "tap-", "tun", "vpn",
    "bluetooth", "蓝牙", "loopback", "npcap",
    "未知适配器", "unknown adapter", "本地连接*", "local area connection*",
)


def _parse_windows_ipconfig(text: str) -> List[Tuple[str, str, bool]]:
    """解析中英文 ipconfig 输出为 [(网卡名, IPv4, 是否有默认网关), ...]。"""
    results: List[Tuple[str, str, bool]] = []
    cur_name = ""
    cur_ips: List[str] = []
    cur_has_gw = False
    in_gw = False

    def _flush() -> None:
        if cur_name and cur_ips:
            for ip in cur_ips:
                results.append((cur_name, ip, cur_has_gw))

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            in_gw = False
            continue
        if not line[0].isspace() and line.endswith(":"):
            _flush()
            cur_name = line[:-1].strip()
            cur_ips = []
            cur_has_gw = False
            in_gw = False
            continue
        if not cur_name:
            continue
        low = line.lower()
        if "ipv4" in low and ":" in line:
            in_gw = False
            after = line.split(":", 1)[1]
            m = _IPV4_RE.search(after)
            if m:
                cur_ips.append(m.group(1))
        elif ("默认网关" in line or "default gateway" in low) and ":" in line:
            in_gw = True
            after = line.split(":", 1)[1].strip()
            if _IPV4_RE.search(after) or ":" in after:
                cur_has_gw = True
        elif in_gw and line.startswith("   ") and ":" not in line[:10]:
            if _IPV4_RE.search(line) or "::" in line:
                cur_has_gw = True
        else:
            in_gw = False
    _flush()
    return results


def _score_lan_ipv4(ip: str, adapter_name: str = "", has_gateway: bool = False) -> int:
    """对候选 IPv4 打分：优先真实物理局域网（Wi-Fi/以太网 + 有默认网关），压低代理 TUN/虚拟机/Tailscale。"""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ipaddress.AddressValueError:
        return -10000
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
        return -10000

    score = 0
    if addr in _FAKE_IP_NET or addr in _APIPA_NET:
        score -= 1000
    elif addr in _CGNAT_NET:
        score -= 800
    elif addr in _RFC1918_192:
        score += 120
        if ip.endswith(".1"):
            score -= 20
    elif addr in _RFC1918_10:
        score += 90
    elif addr in _RFC1918_172:
        score += 80

    if has_gateway:
        score += 200

    low_name = (adapter_name or "").lower()
    if any(k in low_name for k in _VIRTUAL_ADAPTER_KEYS):
        score -= 500
    elif any(k in low_name for k in ("wlan", "wi-fi", "wifi", "无线局域网")):
        score += 100
    elif any(k in low_name for k in ("ethernet", "以太网")):
        score += 90
    return score


def list_lan_ipv4_candidates() -> List[Tuple[str, str]]:
    """枚举并按优先级排序本机可用局域网 IPv4 地址：[(ip, 网卡标签), ...]。"""
    best_by_ip: Dict[str, Tuple[int, str]] = {}

    def _register(ip: str, label: str, has_gw: bool) -> None:
        sc = _score_lan_ipv4(ip, label, has_gw)
        if sc <= -10000:
            return
        prev = best_by_ip.get(ip)
        if prev is None or sc > prev[0]:
            best_by_ip[ip] = (sc, label or "网络适配器")

    if sys.platform == "win32":
        try:
            kwargs: dict = {}
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            kwargs["startupinfo"] = si
            proc = subprocess.run(["ipconfig"], capture_output=True, timeout=5, **kwargs)
            txt = proc.stdout.decode("gbk", errors="replace") if proc.stdout else ""
            for ad_name, ip, has_gw in _parse_windows_ipconfig(txt):
                _register(ip, ad_name, has_gw)
        except Exception:
            pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and ip not in best_by_ip:
                _register(ip, "默认路由", False)
    except OSError:
        pass

    try:
        _host, _aliases, addrs = socket.gethostbyname_ex(socket.gethostname())
        for ip in addrs:
            if ip and not ip.startswith("127.") and ip not in best_by_ip:
                _register(ip, "本机网卡", False)
    except OSError:
        pass

    if not best_by_ip:
        return [("127.0.0.1", "本地回环")]
    ordered = sorted(best_by_ip.items(), key=lambda kv: (-kv[1][0], kv[0]))
    return [(ip, meta[1]) for ip, meta in ordered]


def _detect_lan_ipv4() -> str:
    return list_lan_ipv4_candidates()[0][0]


class LanShareServer:
    """临时局域网 HTTP 下载服务（一次性随机令牌路径 + Range 断点续传 + 关闭即销毁）。"""

    def __init__(
        self,
        zip_path: str,
        *,
        title: str = "",
        required_plugins: Optional[Sequence[str]] = None,
        entry_hint: str = "",
        host: str = "0.0.0.0",
        port: int = 0,
    ) -> None:
        if not os.path.isfile(zip_path):
            raise FileNotFoundError(f"未找到可分享的导出包: {zip_path}")
        self.zip_path = os.path.abspath(zip_path)
        self.filename = os.path.basename(self.zip_path)
        self.file_size = os.path.getsize(self.zip_path)
        self.title = title or self.filename
        self.required_plugins = list(required_plugins or ())
        self.entry_hint = entry_hint
        self.token = secrets.token_hex(6)
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._host = host
        self._port = port
        self.lan_ip = _detect_lan_ipv4()

    @property
    def url(self) -> str:
        port = self._server.server_address[1] if self._server else self._port
        return f"http://{self.lan_ip}:{port}/{self.token}/"

    @property
    def download_url(self) -> str:
        return self.url + "download"

    def _render_landing_html(self) -> bytes:
        sz_mb = self.file_size / (1024 * 1024)
        plugins_html = "".join(f"<li>{html.escape(p)}</li>" for p in self.required_plugins) or "<li>JoiPlay 本体</li>"
        entry_escaped = html.escape(self.entry_hint or "解压后的游戏入口文件")
        page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(self.title)} · JoiPlay 直传</title>
<style>
  body{{background:#181c24;color:#e6eaf0;font-family:system-ui,-apple-system,sans-serif;margin:0;padding:24px;}}
  .card{{max-width:460px;margin:0 auto;background:#222833;border:1px solid #353e4e;border-radius:12px;padding:20px;}}
  h1{{font-size:19px;margin:0 0 8px;}}
  .meta{{color:#9aa7bd;font-size:14px;margin-bottom:16px;}}
  a.btn{{display:block;text-align:center;background:#3a6a99;color:#fff;text-decoration:none;padding:14px;border-radius:8px;font-weight:600;margin:14px 0;}}
  ul,ol{{padding-left:20px;color:#c9d2e0;font-size:14px;line-height:1.7;}}
  .links a{{color:#83b5e6;margin-right:12px;font-size:13px;}}
</style>
</head>
<body>
<div class="card">
  <h1>{html.escape(self.title)}</h1>
  <div class="meta">文件：{html.escape(self.filename)} · 大小：{sz_mb:.1f} MB</div>
  <a class="btn" href="download">下载到手机（支持断点续传）</a>
  <div style="font-size:14px;font-weight:600;margin-top:14px;">手机需安装</div>
  <ul>{plugins_html}</ul>
  <div class="links">
    <a href="{JOIPLAY_OFFICIAL_HOME}">JoiPlay 官网</a>
    <a href="{JOIPLAY_OFFICIAL_PATREON}">Patreon 官方发布</a>
  </div>
  <div style="font-size:14px;font-weight:600;margin-top:16px;">导入步骤</div>
  <ol>
    <li>使用 ZArchiver 将下载的压缩包解压到 Games 目录。</li>
    <li>打开 JoiPlay，点击右下角「+」添加游戏。</li>
    <li>入口选择：{entry_escaped}。</li>
  </ol>
</div>
</body>
</html>"""
        return page.encode("utf-8")

    def start(self) -> str:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                prefix = f"/{parent.token}"
                if path == prefix or path == prefix + "/":
                    body = parent._render_landing_html()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == prefix + "/download":
                    total = parent.file_size
                    start_pos = 0
                    end_pos = total - 1
                    status = 200
                    rng = self.headers.get("Range")
                    if rng and rng.startswith("bytes="):
                        spec = rng[6:].split(",", 1)[0].strip()
                        if "-" in spec:
                            s_part, e_part = spec.split("-", 1)
                            try:
                                if s_part:
                                    start_pos = int(s_part)
                                    end_pos = int(e_part) if e_part else (total - 1)
                                elif e_part:
                                    suffix = int(e_part)
                                    start_pos = max(0, total - suffix)
                                if 0 <= start_pos <= end_pos < total:
                                    status = 206
                                else:
                                    self.send_response(416)
                                    self.send_header("Content-Range", f"bytes */{total}")
                                    self.end_headers()
                                    return
                            except ValueError:
                                start_pos, end_pos, status = 0, total - 1, 200
                    send_len = end_pos - start_pos + 1
                    self.send_response(status)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(send_len))
                    quoted = quote(parent.filename)
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"joiplay_game.zip\"; filename*=UTF-8''{quoted}",
                    )
                    if status == 206:
                        self.send_header("Content-Range", f"bytes {start_pos}-{end_pos}/{total}")
                    self.end_headers()
                    try:
                        with open(parent.zip_path, "rb") as rf:
                            rf.seek(start_pos)
                            rem = send_len
                            while rem > 0:
                                chunk = rf.read(min(256 * 1024, rem))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                rem -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return
                self.send_response(404)
                self.end_headers()

        self._server = ThreadingHTTPServer((self._host, self._port), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except OSError:
                pass
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
