# -*- coding: utf-8 -*-
"""扩展游戏引擎适配器（纯 Python 标准库，MITNC-1.0）：
Electron ASAR / 通用 HTML5(Construct3, Phaser, PixiJS) / Godot 3&4 无损补丁 /
Artemis(.pfs+.ast) / WebGAL / Monogatari / GameMaker(data.win) /
RPG Maker 2000&2003(LCF+EasyRPG) / NScripter(nscript.dat) /
Pixel Game Maker MV (PGMMV) / UE 指纹识别。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .archive_readers import (
    build_pf8_archive,
    iter_asar_files,
    iter_pfs_entries,
    rebuild_asar_with_overrides,
)

# ---------------------------------------------------------------------------
# Common helpers
# ---------------------------------------------------------------------------
_SAFE_HUMAN_RE = re.compile(r"(?:[A-Za-z]{2,}(?:\s+[A-Za-z0-9'.,!?;:\-–—]+)+|[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]{2,})")
_SKIP_EXT_RE = re.compile(r"\.(?:png|jpg|jpeg|webp|gif|svg|ogg|mp3|wav|webm|mp4|ttf|otf|woff2?|json|js|css|wasm|lua|ast|txt|xml|pck|pak)$", re.I)


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _safe_join(root: str, rel: str) -> Optional[str]:
    if not root or not rel or os.path.isabs(rel):
        return None
    rr = os.path.realpath(root)
    cand = os.path.realpath(os.path.join(rr, rel))
    try:
        if os.path.commonpath([rr, cand]) != rr:
            return None
    except ValueError:
        return None
    return cand


def _read_text_auto(blob: bytes) -> Tuple[str, str]:
    if blob.startswith(b"\xff\xfe") or blob.startswith(b"\xfe\xff"):
        return blob.decode("utf-16", errors="replace"), "utf-16"
    if blob.startswith(b"\xef\xbb\xbf"):
        return blob.decode("utf-8-sig", errors="replace"), "utf-8-sig"
    for enc in ("utf-8", "cp932", "gbk", "cp1252"):
        try:
            return blob.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", errors="replace"), "utf-8"


def _is_likely_human_text(s: str) -> bool:
    st = (s or "").strip()
    if len(st) < 2 or len(st) > 2000:
        return False
    if st.startswith(("http://", "https://", "file://", "res://", "user://", "data:", "./", "../", "/")):
        return False
    if _SKIP_EXT_RE.search(st) and " " not in st:
        return False
    return bool(_SAFE_HUMAN_RE.search(st))


def _write_manifest(
    game_root: str,
    engine: str,
    created_files: List[str],
    backups: List[Tuple[str, str]],
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    mf_path = os.path.join(game_root, "zh_patch_manifest.json")
    obj: Dict[str, Any] = {
        "engine": engine,
        "created_files": created_files,
        "backups": backups,
    }
    if extra:
        obj.update(extra)
    with open(mf_path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return mf_path


def uninstall_manifest_patch(game_root: str, engine: str) -> Tuple[str, str]:
    mf_path = _safe_join(game_root, "zh_patch_manifest.json")
    removed = 0
    restored = 0
    dirs_to_prune: List[str] = []
    if mf_path and os.path.isfile(mf_path):
        try:
            with open(mf_path, "r", encoding="utf-8") as f:
                mf = json.load(f)
            for pair in mf.get("backups") or []:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    bak_abs = _safe_join(game_root, str(pair[0]))
                    dst_abs = _safe_join(game_root, str(pair[1]))
                    if bak_abs and dst_abs and os.path.isfile(bak_abs):
                        os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
                        os.replace(bak_abs, dst_abs)
                        restored += 1
            for rel in mf.get("created_files") or []:
                full = _safe_join(game_root, str(rel))
                if full and os.path.isfile(full):
                    dirs_to_prune.append(os.path.dirname(full))
                    os.remove(full)
                    removed += 1
        except Exception:
            pass
        os.remove(mf_path)
        removed += 1

    uninst = _safe_join(game_root, "uninstall_zh_patch.bat")
    if uninst and os.path.isfile(uninst):
        os.remove(uninst)
        removed += 1

    game_real = os.path.realpath(game_root)
    for d in sorted(set(dirs_to_prune), key=len, reverse=True):
        cur = os.path.realpath(d)
        while cur != game_real:
            try:
                if os.path.commonpath([game_real, cur]) != game_real:
                    break
                os.rmdir(cur)
            except OSError:
                break
            cur = os.path.dirname(cur)

    if removed == 0 and restored == 0:
        return engine, f"未在 {game_root} 中检测到已安装的 {engine} 中文补丁。"
    return engine, f"已安全移除 {engine} 中文补丁（还原 {restored} 个原文件，清理 {removed} 个补丁文件）。"


def _walk_json_strings(obj: Any, add_fn: Callable[[str], None], skip_keys: Optional[Set[str]] = None) -> None:
    sk = skip_keys or {"id", "key", "type", "src", "file", "path", "url", "href", "icon", "image", "audio", "bgm", "sfx", "name_id", "uuid", "guid", "hash", "version", "main", "scripts", "dependencies", "devDependencies"}
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(k, str) and k.lower() in sk:
                    continue
                if isinstance(v, str):
                    if _is_likely_human_text(v):
                        add_fn(v)
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for it in cur:
                if isinstance(it, str):
                    if _is_likely_human_text(it):
                        add_fn(it)
                elif isinstance(it, (dict, list)):
                    stack.append(it)


_HTML_TEXT_RE = re.compile(r"(?<=>)([^<>]{2,400})(?=<)")


def _extract_html_visible_strings(html_txt: str, add_fn: Callable[[str], None]) -> None:
    cleaned = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", html_txt, flags=re.I | re.S)
    for m in _HTML_TEXT_RE.finditer(cleaned):
        val = m.group(1).strip()
        if _is_likely_human_text(val):
            add_fn(val)


# ---------------------------------------------------------------------------
# 1. Unreal Engine 4/5 (fingerprint-only — standalone future track)
# ---------------------------------------------------------------------------
def detect_unreal_engine(game_dir: str) -> Tuple[bool, str]:
    if os.path.isdir(os.path.join(game_dir, "Engine", "Binaries")):
        return True, "Unreal Engine 4/5"
    try:
        for fn in os.listdir(game_dir):
            if fn.lower().endswith("-shipping.exe"):
                return True, "Unreal Engine 4/5"
            sub = os.path.join(game_dir, fn)
            if os.path.isdir(sub):
                paks_dir = os.path.join(sub, "Content", "Paks")
                if os.path.isdir(paks_dir) and any(p.lower().endswith(".pak") for p in os.listdir(paks_dir)):
                    return True, "Unreal Engine 4/5"
                loc_dir = os.path.join(sub, "Content", "Localization")
                if os.path.isdir(loc_dir):
                    for _r, _ds, fs in os.walk(loc_dir):
                        if any(f.lower().endswith(".locres") for f in fs):
                            return True, "Unreal Engine 4/5"
    except OSError:
        pass
    return False, ""


# ---------------------------------------------------------------------------
# 2. Electron (resources/app.asar or resources/app/) & HTML5 (Construct3/Phaser/PixiJS)
# ---------------------------------------------------------------------------
def find_electron_root(game_dir: str) -> Optional[str]:
    res = os.path.join(game_dir, "resources")
    if os.path.isfile(os.path.join(res, "app.asar")):
        return game_dir
    if os.path.isdir(os.path.join(res, "app")):
        if os.path.isfile(os.path.join(res, "app", "index.html")) or os.path.isfile(os.path.join(res, "app", "package.json")):
            return game_dir
    return None


def _is_construct_phaser_pixi_dir(game_dir: str) -> bool:
    if not os.path.isfile(os.path.join(game_dir, "index.html")):
        return False
    if os.path.isfile(os.path.join(game_dir, "c3runtime.js")) or os.path.isfile(os.path.join(game_dir, "c2runtime.js")):
        return True
    if os.path.isfile(os.path.join(game_dir, "data.json")):
        try:
            with open(os.path.join(game_dir, "data.json"), "r", encoding="utf-8-sig") as f:
                head = f.read(512)
            if '"project"' in head or '"c3"' in head or '"layers"' in head:
                return True
        except OSError:
            pass
    try:
        with open(os.path.join(game_dir, "index.html"), "r", encoding="utf-8", errors="replace") as f:
            html_txt = f.read(32768).lower()
        if any(k in html_txt for k in ("c3runtime", "c2runtime", "phaser", "pixi", "construct")):
            return True
    except OSError:
        pass
    return False


def find_html5_game_root(game_dir: str) -> Optional[str]:
    if _is_construct_phaser_pixi_dir(game_dir):
        return game_dir
    return None


def _extract_web_bundle_file(rel: str, blob: bytes, add_fn: Callable[[str], None]) -> bool:
    low = rel.lower()
    if "node_modules/" in low or low.endswith(("package.json", "package-lock.json", "tsconfig.json", "zh_patch.json", "zh_patch_manifest.json")):
        return False
    if low.endswith(".json"):
        try:
            obj = json.loads(blob.decode("utf-8-sig"))
            _walk_json_strings(obj, add_fn)
            return True
        except Exception:
            return False
    if low.endswith((".html", ".htm")):
        txt, _ = _read_text_auto(blob)
        _extract_html_visible_strings(txt, add_fn)
        return True
    return False


def extract_electron(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    res_dir = os.path.join(game_dir, "resources")
    asar_path = os.path.join(res_dir, "app.asar")
    app_dir = os.path.join(res_dir, "app")
    warnings: List[str] = []
    scanned = 0
    if os.path.isfile(asar_path):
        if log_cb:
            log_cb(f"[Electron] 解析 app.asar: {asar_path}")
        try:
            for rel, blob in iter_asar_files(asar_path, exts=(".json", ".html", ".htm")):
                if _extract_web_bundle_file(rel, blob, add_fn):
                    scanned += 1
        except Exception as exc:
            warnings.append(f"读取 app.asar 失败: {exc}")
    elif os.path.isdir(app_dir):
        for root, dirs, files in os.walk(app_dir):
            dirs[:] = [d for d in dirs if d.lower() != "node_modules"]
            for fn in sorted(files):
                if not fn.lower().endswith((".json", ".html", ".htm")):
                    continue
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, app_dir).replace("\\", "/")
                try:
                    if os.path.getsize(fp) <= 16 * 1024 * 1024:
                        with open(fp, "rb") as f:
                            if _extract_web_bundle_file(rel, f.read(), add_fn):
                                scanned += 1
                except OSError:
                    continue
    return scanned, warnings


def extract_html5(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    warnings: List[str] = []
    scanned = 0
    if log_cb:
        log_cb(f"[HTML5] 扫描 Construct/Phaser/PixiJS 目录: {game_dir}")
    for root, dirs, files in os.walk(game_dir):
        dirs[:] = [d for d in dirs if d.lower() not in ("node_modules", ".git", "save", "saves", "audio", "bgm", "images", "img")]
        for fn in sorted(files):
            if not fn.lower().endswith((".json", ".html", ".htm")):
                continue
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, game_dir).replace("\\", "/")
            try:
                if os.path.getsize(fp) <= 16 * 1024 * 1024:
                    with open(fp, "rb") as f:
                        if _extract_web_bundle_file(rel, f.read(), add_fn):
                            scanned += 1
            except OSError:
                continue
    return scanned, warnings


def install_electron_patch(
    game_root: str,
    changed: Dict[str, str],
    nwjs_patch_js: str,
    patch_tag_start: str,
    patch_tag_end: str,
    write_uninstall_bat_fn: Callable[..., Any],
    font_scale: float = 1.0,
    collect_missing: bool = False,
) -> Tuple[str, str]:
    res_dir = os.path.join(game_root, "resources")
    asar_path = os.path.join(res_dir, "app.asar")
    app_dir = os.path.join(res_dir, "app")
    dict_js = (
        f"window.__ZH_PATCH_INLINE_DICT__ = {json.dumps(changed, ensure_ascii=False)};\n"
        f"window.__ZH_PATCH_FONT_SCALE__ = {max(0.70, min(1.15, float(font_scale or 1.0))):.2f};\n"
        f"window.__ZH_PATCH_COLLECT_MISSING__ = {'true' if collect_missing else 'false'};\n"
    )
    block_re = re.compile(re.escape(patch_tag_start) + r".*?" + re.escape(patch_tag_end), re.S)
    tag = (
        f"\n{patch_tag_start}"
        '<script src="zh_patch_data.js"></script>'
        '<script src="zh_patch_nwjs.js"></script>'
        f"{patch_tag_end}\n"
    )

    def _inject_html(html_src: str) -> str:
        src = block_re.sub("", html_src)
        if re.search(r"</head>", src, re.I):
            return re.sub(r"(</head>)", lambda m: tag + m.group(1), src, count=1, flags=re.I)
        if re.search(r"</body>", src, re.I):
            return re.sub(r"(</body>)", lambda m: tag + m.group(1), src, count=1, flags=re.I)
        return src + tag

    if os.path.isfile(asar_path):
        bak_path = asar_path + ".zh_bak"
        src_asar = bak_path if os.path.isfile(bak_path) else asar_path
        html_hit: Optional[Tuple[str, bytes]] = None
        for rel, blob in iter_asar_files(src_asar, exts=(".html", ".htm")):
            if rel.lower().endswith("index.html"):
                html_hit = (rel, blob)
                break
        if html_hit is None:
            for rel, blob in iter_asar_files(src_asar, exts=(".html", ".htm")):
                html_hit = (rel, blob)
                break
        if html_hit is None:
            raise RuntimeError("app.asar 中未找到 HTML 入口文件")
        html_rel, html_blob = html_hit
        html_dir = os.path.dirname(html_rel).replace("\\", "/")
        data_rel = f"{html_dir}/zh_patch_data.js".lstrip("/")
        js_rel = f"{html_dir}/zh_patch_nwjs.js".lstrip("/")
        patched_html = _inject_html(html_blob.decode("utf-8", errors="replace")).encode("utf-8")

        if not os.path.isfile(bak_path):
            shutil.copy2(asar_path, bak_path)
        rebuild_asar_with_overrides(
            bak_path,
            {
                html_rel: patched_html,
                data_rel: dict_js.encode("utf-8"),
                js_rel: nwjs_patch_js.encode("utf-8"),
            },
            asar_path,
        )
        rel_bak = os.path.relpath(bak_path, game_root)
        rel_asar = os.path.relpath(asar_path, game_root)
        _write_manifest(game_root, "electron", [], [(rel_bak, rel_asar)])
        uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
        write_uninstall_bat_fn(
            uninst,
            rel_deletes=["zh_patch_manifest.json"],
            rel_restore_pair=(rel_bak, rel_asar),
            done_msg="Electron ASAR Chinese patch removed and original app.asar restored.",
        )
        return "electron", f"已无损注入 Electron app.asar（{len(changed):,} 条译文，原包已备份为 app.asar.zh_bak）"

    html_path = os.path.join(app_dir, "index.html")
    if not os.path.isfile(html_path):
        raise RuntimeError("未找到 Electron resources/app/index.html")
    bak_path = html_path + ".zh_bak"
    with open(bak_path if os.path.isfile(bak_path) else html_path, "r", encoding="utf-8", errors="replace") as f:
        src_html = f.read()
    if not os.path.isfile(bak_path):
        shutil.copy2(html_path, bak_path)
    with open(os.path.join(app_dir, "zh_patch_data.js"), "w", encoding="utf-8") as f:
        f.write(dict_js)
    with open(os.path.join(app_dir, "zh_patch_nwjs.js"), "w", encoding="utf-8") as f:
        f.write(nwjs_patch_js)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(_inject_html(src_html))
    created = [
        os.path.relpath(os.path.join(app_dir, "zh_patch_data.js"), game_root),
        os.path.relpath(os.path.join(app_dir, "zh_patch_nwjs.js"), game_root),
    ]
    backups = [(os.path.relpath(bak_path, game_root), os.path.relpath(html_path, game_root))]
    _write_manifest(game_root, "electron", created, backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=created + ["zh_patch_manifest.json"],
        rel_restore_pair=backups[0],
        done_msg="Electron Chinese patch removed and original HTML restored.",
    )
    return "electron", f"已安装 Electron 中文补丁到 {app_dir}（{len(changed):,} 条译文）"


# ---------------------------------------------------------------------------
# 3. Godot 3/4 enhanced extraction (.gd / .translation) + lossless override.cfg/.po patch
# ---------------------------------------------------------------------------
_GD_STR_RE = re.compile(r'"((?:\\.|[^"\\\r\n]){2,400})"')
_GD_CALL_SKIP_RE = re.compile(r"\b(?:load|preload|get_node|has_node|connect|emit_signal|add_to_group|is_action_pressed|is_action_just_pressed|get_setting|set_setting)\s*\(\s*$")
_RSRC_UTF8_RUN_RE = re.compile(rb"[\x20-\x7e\xc2-\xf4][\x20-\x7e\x80-\xbf]{2,400}")


def extract_godot_extra_blob(name: str, blob: bytes, add_fn: Callable[[str], None]) -> bool:
    low = name.lower()
    if low.endswith(".gd"):
        txt, _ = _read_text_auto(blob)
        for line in txt.splitlines():
            st = line.strip()
            if not st or st.startswith("#"):
                continue
            for m in _GD_STR_RE.finditer(st):
                prefix = st[: m.start()]
                if _GD_CALL_SKIP_RE.search(prefix):
                    continue
                val = m.group(1).replace(r"\"", '"').replace(r"\n", "\n").replace(r"\\", "\\")
                if _is_likely_human_text(val):
                    add_fn(val)
        return True
    if low.endswith(".translation"):
        for m in _RSRC_UTF8_RUN_RE.finditer(blob):
            try:
                val = m.group(0).decode("utf-8")
            except UnicodeDecodeError:
                continue
            if _is_likely_human_text(val) and not re.match(r"^[A-Z_0-9]{4,}$", val):
                add_fn(val)
        return True
    return False


def _po_escape(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r\n", "\\n")
        .replace("\r", "\\n")
        .replace("\n", "\\n")
    )


def install_godot_patch(
    game_root: str,
    changed: Dict[str, str],
    pick_font_fn: Callable[[], Optional[str]],
    write_uninstall_bat_fn: Callable[..., Any],
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Tuple[str, str]:
    from .font_manager import is_standalone_ttf, resolve_best_chinese_font

    patch_dir = os.path.join(game_root, "lgt_zh")
    os.makedirs(patch_dir, exist_ok=True)
    po_path = os.path.join(patch_dir, "lgt_zh_patch.po")
    json_path = os.path.join(patch_dir, "zh_patch.json")
    created: List[str] = []
    backups: List[Tuple[str, str]] = []

    with open(po_path, "w", encoding="utf-8") as f:
        f.write(
            'msgid ""\nmsgstr ""\n'
            '"Content-Type: text/plain; charset=UTF-8\\n"\n'
            '"Language: zh_CN\\n"\n\n'
        )
        for src, dst in changed.items():
            f.write(f'msgid "{_po_escape(src)}"\nmsgstr "{_po_escape(dst)}"\n\n')
    created.append(os.path.relpath(po_path, game_root))

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(changed, f, ensure_ascii=False, indent=2)
    created.append(os.path.relpath(json_path, game_root))

    font_rel = ""
    resolved = resolve_best_chinese_font(
        required_texts=changed.values(),
        prefer_ttf_only=True,
        allow_download=True,
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )
    font_src: Optional[str] = resolved.path if resolved else None
    if not font_src:
        cand = pick_font_fn()
        if cand and os.path.isfile(cand) and is_standalone_ttf(cand):
            font_src = cand
    if font_src and os.path.isfile(font_src) and is_standalone_ttf(font_src):
        dst_font = os.path.join(patch_dir, "zh_font.ttf")
        shutil.copy2(font_src, dst_font)
        font_rel = "res://lgt_zh/zh_font.ttf"
        created.append(os.path.relpath(dst_font, game_root))

    ov_path = os.path.join(game_root, "override.cfg")
    ov_bak = ov_path + ".zh_bak"
    if os.path.isfile(ov_path):
        if not os.path.isfile(ov_bak):
            shutil.copy2(ov_path, ov_bak)
        backups.append((os.path.relpath(ov_bak, game_root), os.path.relpath(ov_path, game_root)))
    else:
        created.append("override.cfg")

    lines = [
        "[internationalization]",
        'locale/fallback="zh_CN"',
        'locale/translations=PackedStringArray("res://lgt_zh/lgt_zh_patch.po")',
        "",
        "[locale]",
        'translations=PoolStringArray("res://lgt_zh/lgt_zh_patch.po")',
    ]
    if font_rel:
        lines += ["", "[gui]", f'theme/custom_font="{font_rel}"']
    with open(ov_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    _write_manifest(game_root, "godot", created, backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=created + ["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        rel_rm_empty_dirs=["lgt_zh"],
        done_msg="Godot override.cfg Chinese patch removed.",
    )
    return "godot", f"已安装 Godot 无损补丁（lgt_zh/lgt_zh_patch.po + override.cfg，{len(changed):,} 条译文，未改动原 .pck）"


# ---------------------------------------------------------------------------
# 4. Artemis Engine (.pfs + .ast Lua scripts)
# ---------------------------------------------------------------------------
_AST_STR_RE = re.compile(r'"((?:\\.|[^"\\\r\n]){1,600})"')
_AST_SKIP_KEYS = {"file", "ch", "bg", "fg", "bgm", "se", "vo", "voice", "movie", "path", "label", "name_id", "sync", "time", "id"}


def find_artemis_root(game_dir: str) -> Optional[str]:
    try:
        entries = os.listdir(game_dir)
    except OSError:
        return None
    for fn in entries:
        low = fn.lower()
        fp = os.path.join(game_dir, fn)
        if low.endswith(".pfs") and os.path.isfile(fp):
            try:
                with open(fp, "rb") as f:
                    if f.read(3) in (b"pf8", b"pf6", b"pf2"):
                        return game_dir
            except OSError:
                continue
        if low.endswith(".ast") and os.path.isfile(fp):
            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    head = f.read(256)
                if "astver" in head or "ast =" in head or "ast=" in head:
                    return game_dir
            except OSError:
                continue
    for sub in ("script", "data", "scenario"):
        sd = os.path.join(game_dir, sub)
        if os.path.isdir(sd):
            try:
                if any(fn.lower().endswith(".ast") for fn in os.listdir(sd)):
                    return game_dir
            except OSError:
                continue
    return None


def _lua_unescape(s: str) -> str:
    return s.replace(r'\"', '"').replace(r"\n", "\n").replace(r"\\", "\\")


def _lua_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\r\n", "\\n").replace("\n", "\\n")


def _extract_artemis_ast_text(txt: str, add_fn: Callable[[str], None]) -> None:
    in_text = False
    for line in txt.splitlines():
        st = line.strip()
        if re.match(r"^(?:text|ja|select|name)\s*=", st):
            in_text = True
        if st.startswith("},") or st == "}":
            in_text = False
        km = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"((?:\\.|[^"\\])*)"', st)
        if km:
            k, raw_v = km.group(1).lower(), km.group(2)
            if k in _AST_SKIP_KEYS:
                continue
            val = _lua_unescape(raw_v)
            if k in ("name", "title", "ja", "text") or _is_likely_human_text(val):
                if _is_likely_human_text(val) or (k == "name" and len(val.strip()) >= 1):
                    add_fn(val)
            continue
        if in_text:
            for m in _AST_STR_RE.finditer(st):
                val = _lua_unescape(m.group(1))
                if val in ("rt2", "rt", "np", "ruby", "txruby") or not _is_likely_human_text(val):
                    continue
                add_fn(val)


def _patch_artemis_ast_text(txt: str, changed: Dict[str, str]) -> Tuple[str, int]:
    hits = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal hits
        orig = _lua_unescape(m.group(1))
        dst = changed.get(orig)
        if dst and dst != orig:
            hits += 1
            return '"' + _lua_escape(dst) + '"'
        return m.group(0)

    out_lines: List[str] = []
    for line in txt.splitlines(keepends=True):
        st = line.strip()
        km = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=", st)
        if km and km.group(1).lower() in _AST_SKIP_KEYS:
            out_lines.append(line)
            continue
        out_lines.append(_AST_STR_RE.sub(_repl, line))
    return "".join(out_lines), hits


def extract_artemis(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    warnings: List[str] = []
    scanned = 0
    for root, _, files in os.walk(game_dir):
        for fn in sorted(files):
            low = fn.lower()
            fp = os.path.join(root, fn)
            if low.endswith(".ast"):
                try:
                    txt, _ = _read_text_auto(_read_bytes(fp))
                    _extract_artemis_ast_text(txt, add_fn)
                    scanned += 1
                except Exception as exc:
                    warnings.append(f"读取 {fn} 失败: {exc}")
            elif low.endswith(".pfs"):
                try:
                    for _rel, blob in iter_pfs_entries(fp, exts=(".ast",)):
                        txt, _ = _read_text_auto(blob)
                        _extract_artemis_ast_text(txt, add_fn)
                        scanned += 1
                except Exception as exc:
                    warnings.append(f"解析 {fn} 失败: {exc}")
    if log_cb:
        log_cb(f"[Artemis] 扫描 {scanned} 个 .ast/.pfs 脚本")
    return scanned, warnings


def install_artemis_patch(
    game_root: str,
    changed: Dict[str, str],
    write_uninstall_bat_fn: Callable[..., Any],
) -> Tuple[str, str]:
    created: List[str] = []
    backups: List[Tuple[str, str]] = []
    patched_files = 0
    total_hits = 0

    for root, _, files in os.walk(game_root):
        for fn in sorted(files):
            if not fn.lower().endswith(".ast"):
                continue
            fp = os.path.join(root, fn)
            bak = fp + ".zh_bak"
            src_blob = _read_bytes(bak if os.path.isfile(bak) else fp)
            txt, _ = _read_text_auto(src_blob)
            new_txt, hits = _patch_artemis_ast_text(txt, changed)
            if hits > 0:
                if not os.path.isfile(bak):
                    shutil.copy2(fp, bak)
                with open(fp, "w", encoding="utf-8") as wf:
                    wf.write(new_txt)
                backups.append((os.path.relpath(bak, game_root), os.path.relpath(fp, game_root)))
                patched_files += 1
                total_hits += hits

    pfs_overrides: Dict[str, bytes] = {}
    root_pfs = os.path.join(game_root, "root.pfs")
    pfs_files = [
        os.path.join(game_root, fn)
        for fn in sorted(os.listdir(game_root))
        if fn.lower().endswith(".pfs") and os.path.isfile(os.path.join(game_root, fn))
    ]
    for pp in pfs_files:
        try:
            for rel, blob in iter_pfs_entries(pp, exts=(".ast",)):
                txt, _ = _read_text_auto(blob)
                new_txt, hits = _patch_artemis_ast_text(txt, changed)
                if hits > 0:
                    pfs_overrides[rel] = new_txt.encode("utf-8")
                    total_hits += hits
        except Exception:
            continue

    if pfs_overrides:
        patch_name = "root.pfs.000"
        idx = 0
        while os.path.isfile(os.path.join(game_root, f"root.pfs.{idx:03d}")):
            idx += 1
        patch_name = f"root.pfs.{idx:03d}" if os.path.isfile(root_pfs) else "root.pfs.000"
        patch_path = os.path.join(game_root, patch_name)
        build_pf8_archive(pfs_overrides, patch_path)
        created.append(patch_name)
        patched_files += len(pfs_overrides)

    _write_manifest(game_root, "artemis", created, backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=created + ["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        done_msg="Artemis Engine Chinese patch removed.",
    )
    return "artemis", f"已安装 Artemis 中文补丁（回填 {patched_files} 个脚本 / {total_hits:,} 处）"


# ---------------------------------------------------------------------------
# 5. WebGAL (game/config.txt + game/scene/*.txt)
# ---------------------------------------------------------------------------
_WEBGAL_OPTS_RE = re.compile(r"(\s+-[A-Za-z0-9_]+(?:=[^\s;]+)?)+$")
_WEBGAL_CMD_SKIP = {
    "changebg", "changefigure", "bgm", "playeffect", "playvideo", "setanimation",
    "pixiinit", "pixiperform", "setvar", "settextbox", "label", "jumpLabel",
    "callscene", "changescene", "end", "wait", "unlockcg", "unlockbgm", "miniaudio",
    "settempanimation", "settransform", "settransition", "getuserinput",
}


def find_webgal_root(game_dir: str) -> Optional[str]:
    cfg_p = os.path.join(game_dir, "game", "config.txt")
    scene_d = os.path.join(game_dir, "game", "scene")
    if os.path.isfile(cfg_p) and os.path.isdir(scene_d):
        return game_dir
    return None


def _split_webgal_line(line: str) -> Tuple[str, str, str]:
    semi = ";" if line.rstrip().endswith(";") else ""
    body = line.rstrip()[:-1] if semi else line.rstrip()
    m_opt = _WEBGAL_OPTS_RE.search(body)
    opts = m_opt.group(0) if m_opt else ""
    core = body[: m_opt.start()] if m_opt else body
    return core, opts, semi


def extract_webgal(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    scanned = 0
    cfg_p = os.path.join(game_dir, "game", "config.txt")
    if os.path.isfile(cfg_p):
        txt, _ = _read_text_auto(_read_bytes(cfg_p))
        for line in txt.splitlines():
            if line.startswith("Game_name:"):
                val = line.split(":", 1)[1].rstrip(";").strip()
                if val:
                    add_fn(val)
        scanned += 1
    scene_d = os.path.join(game_dir, "game", "scene")
    if os.path.isdir(scene_d):
        for fn in sorted(os.listdir(scene_d)):
            if not fn.lower().endswith(".txt"):
                continue
            fp = os.path.join(scene_d, fn)
            txt, _ = _read_text_auto(_read_bytes(fp))
            for raw_line in txt.splitlines():
                st = raw_line.strip()
                if not st or st.startswith(";"):
                    continue
                core, _opts, _semi = _split_webgal_line(st)
                if ":" in core:
                    cmd, rest = core.split(":", 1)
                    cl = cmd.strip().lower()
                    if cl in _WEBGAL_CMD_SKIP:
                        continue
                    if cl == "choose":
                        for item in rest.split("|"):
                            lbl = item.split(":", 1)[0].strip()
                            if _is_likely_human_text(lbl):
                                add_fn(lbl)
                        continue
                    if cl == "intro":
                        for item in rest.split("|"):
                            if _is_likely_human_text(item.strip()):
                                add_fn(item.strip())
                        continue
                    if cmd.strip():
                        add_fn(cmd.strip())
                    if _is_likely_human_text(rest.strip()):
                        add_fn(rest.strip())
                else:
                    if _is_likely_human_text(core):
                        add_fn(core)
            scanned += 1
    if log_cb:
        log_cb(f"[WebGAL] 扫描 {scanned} 个场景/配置文件")
    return scanned, []


def install_webgal_patch(
    game_root: str,
    changed: Dict[str, str],
    write_uninstall_bat_fn: Callable[..., Any],
) -> Tuple[str, str]:
    backups: List[Tuple[str, str]] = []
    patched = 0
    hits = 0

    def _patch_line(raw_line: str) -> str:
        nonlocal hits
        nl = "\r\n" if raw_line.endswith("\r\n") else ("\n" if raw_line.endswith("\n") else "")
        line = raw_line[:-len(nl)] if nl else raw_line
        st = line.strip()
        if not st or st.startswith(";"):
            return raw_line
        core, opts, semi = _split_webgal_line(st)
        if ":" in core:
            cmd, rest = core.split(":", 1)
            cl = cmd.strip().lower()
            if cl in _WEBGAL_CMD_SKIP:
                return raw_line
            if cl == "choose":
                new_items = []
                for it in rest.split("|"):
                    if ":" in it:
                        lbl, tgt = it.split(":", 1)
                        n_lbl = changed.get(lbl.strip(), lbl.strip())
                        if n_lbl != lbl.strip():
                            hits += 1
                        new_items.append(f"{n_lbl}:{tgt}")
                    else:
                        new_items.append(it)
                return f"{cmd}:{'|'.join(new_items)}{opts}{semi}{nl}"
            if cl == "intro":
                new_items = []
                for it in rest.split("|"):
                    s_it = it.strip()
                    n_it = changed.get(s_it, s_it)
                    if n_it != s_it:
                        hits += 1
                    new_items.append(n_it)
                return f"{cmd}:{'|'.join(new_items)}{opts}{semi}{nl}"
            new_cmd = changed.get(cmd.strip(), cmd.strip())
            if new_cmd != cmd.strip():
                hits += 1
            new_rest = changed.get(rest.strip(), rest.strip())
            if new_rest != rest.strip():
                hits += 1
            return f"{new_cmd}:{new_rest}{opts}{semi}{nl}"
        n_core = changed.get(core, core)
        if n_core != core:
            hits += 1
            return f"{n_core}{opts}{semi}{nl}"
        return raw_line

    cfg_p = os.path.join(game_root, "game", "config.txt")
    targets = [cfg_p] if os.path.isfile(cfg_p) else []
    scene_d = os.path.join(game_root, "game", "scene")
    if os.path.isdir(scene_d):
        for fn in sorted(os.listdir(scene_d)):
            if fn.lower().endswith(".txt"):
                targets.append(os.path.join(scene_d, fn))

    for fp in targets:
        bak = fp + ".zh_bak"
        src_txt, _ = _read_text_auto(_read_bytes(bak if os.path.isfile(bak) else fp))
        before_hits = hits
        if fp == cfg_p:
            out_lines = []
            for ln in src_txt.splitlines(keepends=True):
                if ln.startswith("Game_name:"):
                    nl = "\r\n" if ln.endswith("\r\n") else ("\n" if ln.endswith("\n") else "")
                    body = ln[:-len(nl)] if nl else ln
                    semi = ";" if body.endswith(";") else ""
                    val = body.split(":", 1)[1].rstrip(";").strip()
                    nval = changed.get(val, val)
                    if nval != val:
                        hits += 1
                    out_lines.append(f"Game_name:{nval}{semi}{nl}")
                else:
                    out_lines.append(ln)
            new_txt = "".join(out_lines)
        else:
            new_txt = "".join(_patch_line(ln) for ln in src_txt.splitlines(keepends=True))
        if hits > before_hits:
            if not os.path.isfile(bak):
                shutil.copy2(fp, bak)
            with open(fp, "w", encoding="utf-8") as wf:
                wf.write(new_txt)
            backups.append((os.path.relpath(bak, game_root), os.path.relpath(fp, game_root)))
            patched += 1

    _write_manifest(game_root, "webgal", [], backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        done_msg="WebGAL Chinese patch removed.",
    )
    return "webgal", f"已安装 WebGAL 中文补丁（回写 {patched} 个文件 / {hits:,} 处）"


# ---------------------------------------------------------------------------
# 6. Monogatari (js/script.js)
# ---------------------------------------------------------------------------
_MONO_STR_RE = re.compile(r"""(['"])((?:\\.|(?!\1)[^\\\r\n]){2,600})\1""")
_MONO_CMD_PREFIXES = ("show ", "hide ", "play ", "stop ", "jump ", "wait ", "centered ", "end", "nvl", "vibrate ")


def find_monogatari_root(game_dir: str) -> Optional[str]:
    sp = os.path.join(game_dir, "js", "script.js")
    if os.path.isfile(sp):
        try:
            with open(sp, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(4096)
            if "monogatari.script" in head or "monogatari.characters" in head:
                return game_dir
        except OSError:
            pass
    if os.path.isfile(os.path.join(game_dir, "engine", "core", "monogatari.js")):
        return game_dir
    return None


def _mono_split_speaker(s: str) -> Tuple[str, str]:
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]{0,20}\s+)(.+)$", s)
    if m and not s.lower().startswith(_MONO_CMD_PREFIXES):
        return m.group(1), m.group(2)
    return "", s


def extract_monogatari(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    sp = os.path.join(game_dir, "js", "script.js")
    if not os.path.isfile(sp):
        return 0, ["未找到 Monogatari js/script.js"]
    txt, _ = _read_text_auto(_read_bytes(sp))
    for line in txt.splitlines():
        st = line.strip()
        if st.startswith(("//", "/*")):
            continue
        for m in _MONO_STR_RE.finditer(st):
            raw_v = m.group(2)
            low = raw_v.lower()
            if low.startswith(_MONO_CMD_PREFIXES) or low in ("start", "dialog", "text", "do", "choices", "choice", "class"):
                continue
            val = raw_v.replace(r"\"", '"').replace(r"\'", "'").replace(r"\n", "\n")
            _spk, body = _mono_split_speaker(val)
            if _is_likely_human_text(body):
                add_fn(body)
    if log_cb:
        log_cb("[Monogatari] 已扫描 js/script.js")
    return 1, []


def install_monogatari_patch(
    game_root: str,
    changed: Dict[str, str],
    write_uninstall_bat_fn: Callable[..., Any],
) -> Tuple[str, str]:
    sp = os.path.join(game_root, "js", "script.js")
    if not os.path.isfile(sp):
        raise RuntimeError("未找到 Monogatari js/script.js")
    bak = sp + ".zh_bak"
    txt, _ = _read_text_auto(_read_bytes(bak if os.path.isfile(bak) else sp))
    hits = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal hits
        q, raw_v = m.group(1), m.group(2)
        if raw_v.lower().startswith(_MONO_CMD_PREFIXES):
            return m.group(0)
        val = raw_v.replace(r"\"", '"').replace(r"\'", "'").replace(r"\n", "\n")
        spk, body = _mono_split_speaker(val)
        dst = changed.get(body)
        if dst and dst != body:
            hits += 1
            esc = (spk + dst).replace("\\", "\\\\").replace(q, "\\" + q).replace("\n", "\\n")
            return f"{q}{esc}{q}"
        return m.group(0)

    new_txt = _MONO_STR_RE.sub(_repl, txt)
    backups: List[Tuple[str, str]] = []
    if hits > 0:
        if not os.path.isfile(bak):
            shutil.copy2(sp, bak)
        with open(sp, "w", encoding="utf-8") as wf:
            wf.write(new_txt)
        backups.append((os.path.relpath(bak, game_root), os.path.relpath(sp, game_root)))
    _write_manifest(game_root, "monogatari", [], backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        done_msg="Monogatari Chinese patch removed.",
    )
    return "monogatari", f"已安装 Monogatari 中文补丁（js/script.js，命中 {hits:,} 处）"


# ---------------------------------------------------------------------------
# 7. GameMaker Studio 1.4 / 2 (data.win FORM/STRG parser & lossless patcher)
# ---------------------------------------------------------------------------
_GM_DATA_NAMES = ("data.win", "game.unx", "game.ios")
_GM_TEX_MAGICS = (b"\x89PNG", b"2zoq", b"qoif", b"DDS ")


def find_gamemaker_data_file(game_dir: str) -> Optional[str]:
    for nm in _GM_DATA_NAMES:
        fp = os.path.join(game_dir, nm)
        if os.path.isfile(fp):
            try:
                chunks = _parse_gm_chunks(fp)
                if "GEN8" in chunks and "STRG" in chunks:
                    return fp
            except Exception:
                continue
    return None


def _parse_gm_chunks(path: str) -> Dict[str, Tuple[int, int]]:
    out: Dict[str, Tuple[int, int]] = {}
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        hdr = f.read(8)
        if len(hdr) < 8 or hdr[:4] != b"FORM":
            raise ValueError("不是有效的 GameMaker FORM 文件")
        pos = 8
        while pos + 8 <= size:
            f.seek(pos)
            ch_hdr = f.read(8)
            if len(ch_hdr) < 8:
                break
            name = ch_hdr[:4].decode("ascii", errors="ignore")
            ch_sz = struct.unpack("<I", ch_hdr[4:8])[0]
            if pos + 8 + ch_sz > size:
                break
            out[name] = (pos + 8, ch_sz)
            pos += 8 + ch_sz
    return out


def _gm_read_strg(blob: bytes, strg_off: int, strg_sz: int) -> List[Tuple[int, int, str]]:
    if strg_sz < 4:
        return []
    count = struct.unpack_from("<I", blob, strg_off)[0]
    if strg_off + 4 + count * 4 > strg_off + strg_sz:
        return []
    entries: List[Tuple[int, int, str]] = []
    for i in range(count):
        ptr = struct.unpack_from("<I", blob, strg_off + 4 + i * 4)[0]
        if ptr < 4 or ptr > len(blob):
            entries.append((i, ptr, ""))
            continue
        rec_off = ptr - 4
        if rec_off + 4 > len(blob):
            entries.append((i, ptr, ""))
            continue
        slen = struct.unpack_from("<I", blob, rec_off)[0]
        if ptr + slen > len(blob):
            entries.append((i, ptr, ""))
            continue
        txt = blob[ptr : ptr + slen].decode("utf-8", errors="replace")
        entries.append((i, ptr, txt))
    return entries


def _gm_collect_identifier_ptrs(blob: bytes, chunks: Dict[str, Tuple[int, int]]) -> Set[int]:
    ptrs: Set[int] = set()
    strg_range = chunks.get("STRG")
    if not strg_range:
        return ptrs
    s_lo, s_hi = strg_range[0], strg_range[0] + strg_range[1]
    for cname in ("GEN8", "SPRT", "OBJT", "ROOM", "SCPT", "SOND", "SHDR", "BGND", "PATH", "FONT", "VARI", "FUNC", "OPTN"):
        if cname not in chunks:
            continue
        c_off, c_sz = chunks[cname]
        end = c_off + c_sz - (c_sz % 4)
        for p in range(c_off, end, 4):
            val = struct.unpack_from("<I", blob, p)[0]
            if s_lo + 4 <= val < s_hi:
                ptrs.add(val)
    return ptrs


def _gm_font_has_cjk(blob: bytes, chunks: Dict[str, Tuple[int, int]]) -> bool:
    if "FONT" not in chunks:
        return False
    f_off, f_sz = chunks["FONT"]
    if f_sz < 4:
        return False
    cnt = struct.unpack_from("<I", blob, f_off)[0]
    if f_off + 4 + cnt * 4 > f_off + f_sz:
        return False
    for i in range(cnt):
        fp = struct.unpack_from("<I", blob, f_off + 4 + i * 4)[0]
        if fp + 32 > len(blob):
            continue
        # Scan range_end fields near glyph table pointer
        g_cnt_off = fp + 28
        if g_cnt_off + 4 > len(blob):
            continue
        # Heuristic: presence of > 2000 glyphs strongly indicates CJK font coverage
        for delta in (28, 32, 36, 40):
            if fp + delta + 4 <= len(blob):
                v = struct.unpack_from("<I", blob, fp + delta)[0]
                if 2000 <= v <= 65535 and fp + delta + 4 + v * 4 <= len(blob):
                    return True
    return False


def extract_gamemaker(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    data_fp = find_gamemaker_data_file(game_dir)
    if not data_fp:
        return 0, ["未找到 GameMaker data.win"]
    blob = _read_bytes(data_fp)
    chunks = _parse_gm_chunks(data_fp)
    s_off, s_sz = chunks["STRG"]
    id_ptrs = _gm_collect_identifier_ptrs(blob, chunks)
    entries = _gm_read_strg(blob, s_off, s_sz)
    for _idx, ptr, txt in entries:
        if ptr in id_ptrs:
            continue
        if _is_likely_human_text(txt):
            add_fn(txt)
    warnings: List[str] = []
    if not _gm_font_has_cjk(blob, chunks):
        warnings.append("提示：该 GameMaker data.win 的位图字体似乎不包含中文字形（FONT 块未检测到 CJK 字库），回写中文前需确认游戏支持系统/TTF 中文字体。")
    if log_cb:
        log_cb(f"[GameMaker] 解析 {os.path.basename(data_fp)}（STRG {len(entries)} 条）")
    return 1, warnings


def install_gamemaker_patch(
    game_root: str,
    changed: Dict[str, str],
    write_uninstall_bat_fn: Callable[..., Any],
) -> Tuple[str, str]:
    data_fp = find_gamemaker_data_file(game_root)
    if not data_fp:
        raise RuntimeError("未找到 GameMaker data.win")
    bak_fp = data_fp + ".zh_bak"
    src_fp = bak_fp if os.path.isfile(bak_fp) else data_fp
    orig = _read_bytes(src_fp)
    chunks = _parse_gm_chunks(src_fp)
    s_off, s_sz = chunks["STRG"]
    s_end = s_off + s_sz
    id_ptrs = _gm_collect_identifier_ptrs(orig, chunks)
    entries = _gm_read_strg(orig, s_off, s_sz)

    post_chunks = [(nm, off, sz) for nm, (off, sz) in chunks.items() if off >= s_end]
    can_shift = all(nm in ("TXTR", "AUDO") for nm, _o, _s in post_chunks)

    to_patch: List[Tuple[int, int, str, bytes]] = []
    for idx, ptr, txt in entries:
        if ptr in id_ptrs or txt not in changed or changed[txt] == txt:
            continue
        enc = changed[txt].encode("utf-8")
        to_patch.append((idx, ptr, txt, enc))

    if not to_patch:
        return "gamemaker", f"未在 {os.path.basename(data_fp)} 中匹配到可回写译文。"

    if can_shift:
        new_strg = bytearray(orig[s_off:s_end])
        appended = bytearray()
        base_new_abs = s_end
        for idx, _ptr, _txt, enc in to_patch:
            rec_off = base_new_abs + len(appended)
            str_ptr = rec_off + 4
            appended.extend(struct.pack("<I", len(enc)))
            appended.extend(enc)
            appended.extend(b"\x00")
            pad = (4 - (len(appended) & 3)) & 3
            appended.extend(b"\x00" * pad)
            struct.pack_into("<I", new_strg, 4 + idx * 4, str_ptr)
        delta = len(appended)
        new_strg.extend(appended)

        tail = bytearray(orig[s_end:])
        for nm, c_off, c_sz in post_chunks:
            rel_c = c_off - s_end
            if c_sz < 4:
                continue
            cnt = struct.unpack_from("<I", tail, rel_c)[0]
            if rel_c + 4 + cnt * 4 > len(tail):
                can_shift = False
                break
            for i in range(cnt):
                ep = struct.unpack_from("<I", tail, rel_c + 4 + i * 4)[0]
                if ep < s_end or ep >= len(orig):
                    continue
                new_ep = ep + delta
                struct.pack_into("<I", tail, rel_c + 4 + i * 4, new_ep)
                rel_e = ep - s_end
                if nm == "TXTR":
                    # Find embedded texture blob pointer within TXTR entry header
                    for field_off in (8, 12, 16, 20):
                        if rel_e + field_off + 4 <= len(tail):
                            bp = struct.unpack_from("<I", tail, rel_e + field_off)[0]
                            if s_end <= bp < len(orig) - 4 and orig[bp : bp + 4] in _GM_TEX_MAGICS:
                                struct.pack_into("<I", tail, rel_e + field_off, bp + delta)
                                break
        if can_shift:
            out = bytearray()
            out.extend(b"FORM")
            out.extend(struct.pack("<I", len(orig) - 8 + delta))
            out.extend(orig[8 : s_off - 4])
            out.extend(struct.pack("<I", s_sz + delta))
            out.extend(new_strg)
            out.extend(tail)
            if not os.path.isfile(bak_fp):
                shutil.copy2(data_fp, bak_fp)
            tmp = data_fp + ".tmp"
            with open(tmp, "wb") as wf:
                wf.write(out)
            os.replace(tmp, data_fp)
            backups = [(os.path.relpath(bak_fp, game_root), os.path.relpath(data_fp, game_root))]
            _write_manifest(game_root, "gamemaker", [], backups)
            uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
            write_uninstall_bat_fn(
                uninst,
                rel_deletes=["zh_patch_manifest.json"],
                rel_restore_pairs=backups,
                done_msg="GameMaker data.win restored.",
            )
            return "gamemaker", f"已无损扩容回写 {os.path.basename(data_fp)}（{len(to_patch):,} 条译文，TXTR/AUDO 指针已同步修正）"

    # Safe fallback: in-place fixed-length replacement when post-STRG chunks are unknown
    out_ip = bytearray(orig)
    hits_ip = 0
    for _idx, ptr, txt, enc in to_patch:
        orig_len = len(txt.encode("utf-8"))
        if len(enc) <= orig_len:
            out_ip[ptr : ptr + orig_len] = enc + b" " * (orig_len - len(enc))
            hits_ip += 1
    if not os.path.isfile(bak_fp):
        shutil.copy2(data_fp, bak_fp)
    tmp = data_fp + ".tmp"
    with open(tmp, "wb") as wf:
        wf.write(out_ip)
    os.replace(tmp, data_fp)
    backups = [(os.path.relpath(bak_fp, game_root), os.path.relpath(data_fp, game_root))]
    _write_manifest(game_root, "gamemaker", [], backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        done_msg="GameMaker data.win restored.",
    )
    return "gamemaker", f"已安全定长回写 {os.path.basename(data_fp)}（{hits_ip:,}/{len(to_patch):,} 条未超长译文）"


# ---------------------------------------------------------------------------
# 8. RPG Maker 2000 / 2003 (LCF BER parser + EasyRPG UTF-8 .po output)
# ---------------------------------------------------------------------------
def _read_ber(buf: bytes, pos: int) -> Tuple[int, int]:
    val = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            return val, pos
    raise EOFError("LCF BER 整数截断")


def _decode_lcf_str(raw: bytes) -> str:
    for enc in ("utf-8", "cp932", "cp1252", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_lcf_header(blob: bytes) -> Tuple[str, int]:
    name_len, pos = _read_ber(blob, 0)
    if pos + name_len > len(blob):
        raise ValueError("LCF 文件头截断")
    return blob[pos : pos + name_len].decode("ascii", errors="ignore"), pos + name_len


def find_rpgm_2k_root(game_dir: str) -> Optional[str]:
    ldb = os.path.join(game_dir, "RPG_RT.ldb")
    if os.path.isfile(ldb):
        try:
            hdr, _ = _read_lcf_header(_read_bytes(ldb)[:32])
            if hdr == "LcfDataBase":
                return game_dir
        except Exception:
            pass
    try:
        for fn in os.listdir(game_dir):
            if fn.lower().endswith(".lmu"):
                hdr, _ = _read_lcf_header(_read_bytes(os.path.join(game_dir, fn))[:32])
                if hdr == "LcfMapUnit":
                    return game_dir
    except Exception:
        pass
    return None


def _parse_lcf_chunk_list(blob: bytes, pos: int, end: int) -> Iterator[Tuple[int, bytes]]:
    while pos < end:
        cid, pos = _read_ber(blob, pos)
        if cid == 0:
            break
        clen, pos = _read_ber(blob, pos)
        if pos + clen > end:
            break
        yield cid, blob[pos : pos + clen]
        pos += clen


def _parse_lcf_array(blob: bytes) -> List[Tuple[int, Dict[int, bytes]]]:
    pos = 0
    end = len(blob)
    cnt, pos = _read_ber(blob, pos)
    items: List[Tuple[int, Dict[int, bytes]]] = []
    for _ in range(min(cnt, 5000)):
        if pos >= end:
            break
        idx, pos = _read_ber(blob, pos)
        fields: Dict[int, bytes] = {}
        while pos < end:
            cid, pos = _read_ber(blob, pos)
            if cid == 0:
                break
            clen, pos = _read_ber(blob, pos)
            if pos + clen > end:
                pos = end
                break
            fields[cid] = blob[pos : pos + clen]
            pos += clen
        items.append((idx, fields))
    return items


def _parse_lcf_event_commands(blob: bytes) -> List[Tuple[int, str]]:
    pos = 0
    end = len(blob)
    out: List[Tuple[int, str]] = []
    while pos < end:
        code, pos = _read_ber(blob, pos)
        if code == 0:
            break
        _indent, pos = _read_ber(blob, pos)
        slen, pos = _read_ber(blob, pos)
        if pos + slen > end:
            break
        sval = _decode_lcf_str(blob[pos : pos + slen])
        pos += slen
        pcnt, pos = _read_ber(blob, pos)
        for _ in range(pcnt):
            _p, pos = _read_ber(blob, pos)
        if code in (10110, 20110, 10140, 20140) and sval.strip():
            out.append((code, sval))
    return out


def _extract_lcf_ldb_entries(blob: bytes) -> List[Tuple[str, str]]:
    hdr, pos = _read_lcf_header(blob)
    if hdr != "LcfDataBase":
        return []
    out: List[Tuple[str, str]] = []
    # LDB top-level chunk IDs: 11=actors, 12=skills, 13=items, 14=enemies, 18=states, 21=terms
    label_map = {11: "Actor", 12: "Skill", 13: "Item", 14: "Enemy", 18: "State"}
    for cid, payload in _parse_lcf_chunk_list(blob, pos, len(blob)):
        if cid in label_map:
            for idx, fields in _parse_lcf_array(payload):
                for fid in (1, 2, 3, 4):
                    if fid in fields and fields[fid]:
                        s = _decode_lcf_str(fields[fid]).strip()
                        if s:
                            out.append((f"LDB:{label_map[cid]}:{idx}:{fid}", s))
        elif cid == 21:
            for tid, tval in _parse_lcf_chunk_list(payload, 0, len(payload)):
                s = _decode_lcf_str(tval).strip()
                if s:
                    out.append((f"LDB:Term:{tid}", s))
    return out


def _extract_lcf_lmt_entries(blob: bytes) -> List[Tuple[str, str]]:
    hdr, pos = _read_lcf_header(blob)
    if hdr != "LcfMapTree":
        return []
    out: List[Tuple[str, str]] = []
    for idx, fields in _parse_lcf_array(blob[pos:]):
        if 1 in fields and fields[1]:
            s = _decode_lcf_str(fields[1]).strip()
            if s:
                out.append((f"LMT:Map:{idx}", s))
    return out


def _extract_lcf_lmu_entries(blob: bytes, map_stem: str) -> List[Tuple[str, str]]:
    hdr, pos = _read_lcf_header(blob)
    if hdr != "LcfMapUnit":
        return []
    out: List[Tuple[str, str]] = []
    for cid, payload in _parse_lcf_chunk_list(blob, pos, len(blob)):
        if cid != 81:  # events
            continue
        for ev_idx, ev_fields in _parse_lcf_array(payload):
            if 5 not in ev_fields:
                continue
            for pg_idx, pg_fields in _parse_lcf_array(ev_fields[5]):
                if 52 not in pg_fields:
                    continue
                for line_no, (_code, txt) in enumerate(_parse_lcf_event_commands(pg_fields[52]), 1):
                    out.append((f"{map_stem}:Ev{ev_idx:03d}:P{pg_idx}:L{line_no}", txt))
    return out


def extract_rpgm_2k(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    scanned = 0
    ldb = os.path.join(game_dir, "RPG_RT.ldb")
    if os.path.isfile(ldb):
        for _ctx, s in _extract_lcf_ldb_entries(_read_bytes(ldb)):
            add_fn(s)
        scanned += 1
    lmt = os.path.join(game_dir, "RPG_RT.lmt")
    if os.path.isfile(lmt):
        for _ctx, s in _extract_lcf_lmt_entries(_read_bytes(lmt)):
            add_fn(s)
        scanned += 1
    for fn in sorted(os.listdir(game_dir)):
        if fn.lower().endswith(".lmu"):
            stem = os.path.splitext(fn)[0]
            for _ctx, s in _extract_lcf_lmu_entries(_read_bytes(os.path.join(game_dir, fn)), stem):
                add_fn(s)
            scanned += 1
    if log_cb:
        log_cb(f"[RPGM 2000/2003] 扫描 {scanned} 个 LCF 文件")
    return scanned, []


def _write_easyrpg_po(po_path: str, entries: List[Tuple[str, str]], changed: Dict[str, str]) -> int:
    hits = 0
    with open(po_path, "w", encoding="utf-8") as f:
        f.write(
            'msgid ""\nmsgstr ""\n'
            '"Content-Type: text/plain; charset=UTF-8\\n"\n'
            '"Language: zh_CN\\n"\n\n'
        )
        for ctx, src in entries:
            dst = changed.get(src, "")
            if dst and dst != src:
                hits += 1
            f.write(f'msgctxt "{_po_escape(ctx)}"\n')
            f.write(f'msgid "{_po_escape(src)}"\n')
            f.write(f'msgstr "{_po_escape(dst)}"\n\n')
    return hits


def install_rpgm_2k_patch(
    game_root: str,
    changed: Dict[str, str],
    write_uninstall_bat_fn: Callable[..., Any],
) -> Tuple[str, str]:
    lang_dir = os.path.join(game_root, "Language", "zh_CN")
    os.makedirs(lang_dir, exist_ok=True)
    created: List[str] = []
    total_hits = 0

    meta_p = os.path.join(lang_dir, "Meta.ini")
    with open(meta_p, "w", encoding="utf-8") as f:
        f.write("[Language]\nName=简体中文\nDescription=LocalGameTranslator\nCode=zh_CN\nTerm=语言\n")
    created.append(os.path.relpath(meta_p, game_root))

    ldb = os.path.join(game_root, "RPG_RT.ldb")
    if os.path.isfile(ldb):
        po_p = os.path.join(lang_dir, "RPG_RT.ldb.po")
        total_hits += _write_easyrpg_po(po_p, _extract_lcf_ldb_entries(_read_bytes(ldb)), changed)
        created.append(os.path.relpath(po_p, game_root))

    lmt = os.path.join(game_root, "RPG_RT.lmt")
    if os.path.isfile(lmt):
        po_p = os.path.join(lang_dir, "RPG_RT.lmt.po")
        total_hits += _write_easyrpg_po(po_p, _extract_lcf_lmt_entries(_read_bytes(lmt)), changed)
        created.append(os.path.relpath(po_p, game_root))

    for fn in sorted(os.listdir(game_root)):
        if fn.lower().endswith(".lmu"):
            stem = os.path.splitext(fn)[0]
            ents = _extract_lcf_lmu_entries(_read_bytes(os.path.join(game_root, fn)), stem)
            if ents:
                po_p = os.path.join(lang_dir, f"{stem}.po")
                total_hits += _write_easyrpg_po(po_p, ents, changed)
                created.append(os.path.relpath(po_p, game_root))

    _write_manifest(game_root, "rpgm_2k", created, [])
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=created + ["zh_patch_manifest.json"],
        rel_rm_empty_dirs=[os.path.join("Language", "zh_CN"), "Language"],
        done_msg="EasyRPG Language/zh_CN patch removed.",
    )
    return "rpgm_2k", f"已生成 EasyRPG 无损语言包到 Language/zh_CN（{len(created) - 1} 个 .po / 命中 {total_hits:,} 处）"


# ---------------------------------------------------------------------------
# 9. NScripter / ONScripter (nscript.dat XOR 0x84 & 0.txt..99.txt)
# ---------------------------------------------------------------------------
_NSCR_CTRL_TAIL_RE = re.compile(r"([@\\/\s]+)$")
_NSCR_SELECT_STR_RE = re.compile(r'"([^"\r\n]+)"')
_NSCR_CMD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\b")


def find_nscripter_root(game_dir: str) -> Optional[str]:
    if os.path.isfile(os.path.join(game_dir, "nscript.dat")):
        return game_dir
    for cand in ("0.txt", "00.txt"):
        fp = os.path.join(game_dir, cand)
        if os.path.isfile(fp):
            try:
                with open(fp, "rb") as f:
                    head = f.read(2048).decode("cp932", errors="ignore").lower()
                if "*define" in head or "*start" in head:
                    return game_dir
            except OSError:
                continue
    return None


def _nscr_extract_text(txt: str, add_fn: Callable[[str], None]) -> None:
    for raw_line in txt.splitlines():
        st = raw_line.strip()
        if not st or st.startswith((";", "*", ":")):
            continue
        if st.lower().startswith("select ") or st.lower().startswith("selgosub "):
            for m in _NSCR_SELECT_STR_RE.finditer(st):
                if _is_likely_human_text(m.group(1)):
                    add_fn(m.group(1))
            continue
        if _NSCR_CMD_RE.match(st) and not re.match(r"^[A-Za-z]{2,}\s+[A-Za-z]", st):
            continue
        if re.match(r"^(?:bg|ld|cl|bgm|wave|dw|dwave|wait|mov|add|sub|if|goto|gosub|defsub|caption|setwindow|numalias|stralias|game|reset|end)\b", st, re.I):
            continue
        core = _NSCR_CTRL_TAIL_RE.sub("", st).strip()
        if _is_likely_human_text(core):
            add_fn(core)


def _nscr_patch_text(txt: str, changed: Dict[str, str]) -> Tuple[str, int]:
    hits = 0
    out_lines: List[str] = []
    for raw_line in txt.splitlines(keepends=True):
        nl = "\r\n" if raw_line.endswith("\r\n") else ("\n" if raw_line.endswith("\n") else "")
        line = raw_line[:-len(nl)] if nl else raw_line
        st = line.strip()
        if not st or st.startswith((";", "*", ":")):
            out_lines.append(raw_line)
            continue
        if st.lower().startswith(("select ", "selgosub ")):
            def _rs(m: re.Match[str]) -> str:
                nonlocal hits
                d = changed.get(m.group(1))
                if d and d != m.group(1):
                    hits += 1
                    return f'"{d}"'
                return m.group(0)
            out_lines.append(_NSCR_SELECT_STR_RE.sub(_rs, line) + nl)
            continue
        m_tail = _NSCR_CTRL_TAIL_RE.search(st)
        tail = m_tail.group(1) if m_tail else ""
        core = st[: m_tail.start()] if m_tail else st
        d = changed.get(core)
        if d and d != core:
            hits += 1
            lead = line[: len(line) - len(line.lstrip())]
            out_lines.append(f"{lead}{d}{tail}{nl}")
        else:
            out_lines.append(raw_line)
    return "".join(out_lines), hits


def _nscr_script_files(game_dir: str) -> List[Tuple[str, bool]]:
    dat = os.path.join(game_dir, "nscript.dat")
    if os.path.isfile(dat):
        return [(dat, True)]
    out: List[Tuple[str, bool]] = []
    for fn in sorted(os.listdir(game_dir)):
        if re.fullmatch(r"\d{1,2}\.txt", fn.lower()):
            out.append((os.path.join(game_dir, fn), False))
    return out


def extract_nscripter(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    files = _nscr_script_files(game_dir)
    for fp, is_xor in files:
        blob = _read_bytes(fp)
        if is_xor:
            blob = bytes(b ^ 0x84 for b in blob)
        txt, _ = _read_text_auto(blob)
        _nscr_extract_text(txt, add_fn)
    if log_cb:
        log_cb(f"[NScripter] 扫描 {len(files)} 个剧本文件")
    return len(files), []


def install_nscripter_patch(
    game_root: str,
    changed: Dict[str, str],
    write_uninstall_bat_fn: Callable[..., Any],
) -> Tuple[str, str]:
    backups: List[Tuple[str, str]] = []
    total_hits = 0
    for fp, is_xor in _nscr_script_files(game_root):
        bak = fp + ".zh_bak"
        raw = _read_bytes(bak if os.path.isfile(bak) else fp)
        dec = bytes(b ^ 0x84 for b in raw) if is_xor else raw
        txt, orig_enc = _read_text_auto(dec)
        new_txt, hits = _nscr_patch_text(txt, changed)
        if hits > 0:
            if not os.path.isfile(bak):
                shutil.copy2(fp, bak)
            write_enc = "utf-8" if orig_enc.startswith("utf") else "gbk"
            out_bytes = new_txt.encode(write_enc, errors="replace")
            if is_xor:
                out_bytes = bytes(b ^ 0x84 for b in out_bytes)
            tmp = fp + ".tmp"
            with open(tmp, "wb") as wf:
                wf.write(out_bytes)
            os.replace(tmp, fp)
            backups.append((os.path.relpath(bak, game_root), os.path.relpath(fp, game_root)))
            total_hits += hits
    _write_manifest(game_root, "nscripter", [], backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        done_msg="NScripter Chinese patch removed.",
    )
    return "nscripter", f"已安装 NScripter 中文补丁（回写 {len(backups)} 个文件 / {total_hits:,} 处）"


# ---------------------------------------------------------------------------
# 10. Pixel Game Maker MV (PGMMV) — Twofish/Weakfish encrypted project.json
# ---------------------------------------------------------------------------
def _pgmmv_paths(game_dir: str) -> Tuple[str, str]:
    data_dir = os.path.join(game_dir, "Resources", "data")
    return os.path.join(data_dir, "project.json"), os.path.join(data_dir, "info.json")


def find_pgmmv_root(game_dir: str) -> Optional[str]:
    proj_fp, info_fp = _pgmmv_paths(game_dir)
    if not (os.path.isfile(proj_fp) and os.path.isfile(info_fp)):
        return None
    info_read = info_fp + ".zh_bak" if os.path.isfile(info_fp + ".zh_bak") else info_fp
    try:
        with open(info_read, "r", encoding="utf-8-sig") as f:
            info_obj = json.load(f)
    except Exception:
        return None
    if not isinstance(info_obj, dict):
        return None
    try:
        with open(proj_fp, "rb") as f:
            head = f.read(4096)
    except OSError:
        return None
    if not head:
        return None
    if head.startswith(b"enc"):
        if "key" in info_obj or "projectFolderSave" in info_obj or "title" in info_obj:
            return game_dir
        return None
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"{"):
        has_runtime = any(
            os.path.isfile(os.path.join(game_dir, fn))
            for fn in ("player.exe", "libcocos2d.dll", "mozjs-33.dll")
        )
        has_pgmmv_info = "projectFolderSave" in info_obj or "key" in info_obj
        has_pgmmv_keys = any(tok in head for tok in (b'"textList"', b'"initialLocale"', b'"tileWidth"'))
        if has_runtime or has_pgmmv_info or has_pgmmv_keys:
            return game_dir
    return None


def _load_pgmmv_data(
    game_root: str,
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], bytes, bool, str, str]:
    from .pgmmv_codec import decrypt_pgmmv_key, decrypt_pgmmv_resource

    proj_fp, info_fp = _pgmmv_paths(game_root)
    info_src = info_fp + ".zh_bak" if os.path.isfile(info_fp + ".zh_bak") else info_fp
    proj_src = proj_fp + ".zh_bak" if os.path.isfile(proj_fp + ".zh_bak") else proj_fp

    with open(info_src, "r", encoding="utf-8-sig") as f:
        info_obj = json.load(f)
    if not isinstance(info_obj, dict):
        raise ValueError("PGMMV info.json 格式无效")

    key_b64 = info_obj.get("key")
    raw_key = decrypt_pgmmv_key(str(key_b64)) if isinstance(key_b64, str) and key_b64.strip() else b""

    with open(proj_src, "rb") as f:
        proj_raw = f.read()
    was_encrypted = proj_raw.startswith(b"enc")
    if was_encrypted:
        if log_cb:
            log_cb(f"[PGMMV] 检测到加密 project.json（{len(proj_raw) / 1048576:.2f} MB），正在解密...")
        proj_bytes = decrypt_pgmmv_resource(proj_raw, raw_key)
    else:
        proj_bytes = proj_raw

    proj_obj = json.loads(proj_bytes.decode("utf-8-sig"))
    if not isinstance(proj_obj, dict):
        raise ValueError("PGMMV project.json 解密结果不是有效的 JSON 对象")
    return info_obj, proj_obj, raw_key, was_encrypted, proj_fp, info_fp


def _iter_pgmmv_leaves(nodes: Any):
    if not isinstance(nodes, list):
        return
    for nd in nodes:
        if not isinstance(nd, dict):
            continue
        if nd.get("folder"):
            yield from _iter_pgmmv_leaves(nd.get("children"))
        else:
            yield nd


def _pgmmv_lookup(changed: Dict[str, str], val: str) -> Optional[str]:
    hit = changed.get(val)
    if hit is not None and hit != val:
        return hit
    norm = val.replace("\r\n", "\n").replace("\r", "\n")
    if norm != val:
        hit = changed.get(norm)
        if hit is not None and hit != norm:
            return hit
    return None


def extract_pgmmv(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[int, List[str]]:
    info_obj, proj_obj, _raw_key, was_encrypted, _proj_fp, _info_fp = _load_pgmmv_data(game_dir, log_cb=log_cb)
    warnings: List[str] = []

    game_info = proj_obj.get("gameInformation") if isinstance(proj_obj.get("gameInformation"), dict) else {}
    primary_loc = str(proj_obj.get("initialLocale") or game_info.get("mainLanguage") or "").strip()

    leaf_count = 0
    for nd in _iter_pgmmv_leaves(proj_obj.get("textList")):
        leaf_count += 1
        tmap = nd.get("text")
        if not isinstance(tmap, dict):
            continue
        if primary_loc and isinstance(tmap.get(primary_loc), str) and tmap[primary_loc].strip():
            add_fn(tmap[primary_loc])
        else:
            for v in tmap.values():
                if isinstance(v, str) and v.strip():
                    add_fn(v)

    for fld in ("title", "description", "genre"):
        gv = game_info.get(fld)
        if isinstance(gv, str) and gv.strip():
            add_fn(gv)
        iv = info_obj.get(fld)
        if isinstance(iv, str) and iv.strip():
            add_fn(iv)

    if log_cb:
        mode = "加密" if was_encrypted else "明文"
        log_cb(f"[PGMMV] 解析 project.json（{mode}），扫描 textList 叶子节点 {leaf_count:,} 条")
    return 2, warnings


def _atomic_write_bytes(path: str, data: bytes) -> None:
    tmp = path + ".tmp"
    with open(tmp, "wb") as wf:
        wf.write(data)
    os.replace(tmp, path)


def install_pgmmv_patch(
    game_root: str,
    changed: Dict[str, str],
    pick_chinese_font_fn: Callable[[], Optional[str]],
    write_uninstall_bat_fn: Callable[..., Any],
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Tuple[str, str]:
    from .font_manager import (
        ResolvedFont,
        apply_cmap_fallback_replacements,
        audit_missing_glyphs,
        is_standalone_ttf,
        read_font_codepoints,
        resolve_best_chinese_font,
    )
    from .pgmmv_codec import encrypt_pgmmv_resource

    info_obj, proj_obj, raw_key, was_encrypted, proj_fp, info_fp = _load_pgmmv_data(game_root, log_cb=log_cb)

    text_hits = 0
    for nd in _iter_pgmmv_leaves(proj_obj.get("textList")):
        tmap = nd.get("text")
        if not isinstance(tmap, dict):
            continue
        for loc, val in list(tmap.items()):
            if not isinstance(val, str):
                continue
            dst = _pgmmv_lookup(changed, val)
            if dst is not None:
                tmap[loc] = dst
                text_hits += 1

    info_hits = 0
    game_info = proj_obj.get("gameInformation")
    if isinstance(game_info, dict):
        for fld in ("title", "description", "genre"):
            val = game_info.get(fld)
            if isinstance(val, str):
                dst = _pgmmv_lookup(changed, val)
                if dst is not None:
                    game_info[fld] = dst
                    info_hits += 1

    info_file_hits = 0
    for fld in ("title", "description", "genre"):
        val = info_obj.get(fld)
        if isinstance(val, str):
            dst = _pgmmv_lookup(changed, val)
            if dst is not None:
                info_obj[fld] = dst
                info_file_hits += 1
    info_hits += info_file_hits

    if text_hits == 0 and info_hits == 0:
        return "pgmmv", "未在 PGMMV project.json/info.json 中匹配到可回写译文。"

    created_files: List[str] = []
    backups: List[Tuple[str, str]] = []
    font_hits = 0
    zh_font_name: Optional[str] = None
    zh_ttf_name: Optional[str] = None
    fallback_replaced = 0
    remaining_missing = 0

    if text_hits > 0:
        required_texts: List[str] = []
        for nd in _iter_pgmmv_leaves(proj_obj.get("textList")):
            tmap = nd.get("text")
            if isinstance(tmap, dict):
                for v in tmap.values():
                    if isinstance(v, str) and v:
                        required_texts.append(v)
        if isinstance(game_info, dict):
            for fld in ("title", "description", "genre"):
                gv = game_info.get(fld)
                if isinstance(gv, str) and gv:
                    required_texts.append(gv)

        fonts_dir = os.path.join(game_root, "Resources", "fonts")
        builtin_shs = os.path.join(fonts_dir, "SourceHanSansCN-Regular.ttf")
        bundled_cands: List[Tuple[str, str]] = []
        if os.path.isfile(builtin_shs):
            bundled_cands.append((builtin_shs, "Source Han Sans CN"))

        resolved = resolve_best_chinese_font(
            required_texts=required_texts,
            bundled_candidates=bundled_cands,
            prefer_ttf_only=True,
            allow_download=True,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        if resolved is None:
            cand = pick_chinese_font_fn()
            if cand and os.path.isfile(cand) and is_standalone_ttf(cand):
                cps = read_font_codepoints(cand)
                miss = audit_missing_glyphs(required_texts, cand, include_probe=False)
                resolved = ResolvedFont(
                    path=cand,
                    family_name=os.path.splitext(os.path.basename(cand))[0],
                    is_bundled=False,
                    missing_chars=miss,
                    codepoints=cps,
                )

        if resolved is not None:
            if resolved.is_bundled:
                zh_font_name = os.path.splitext(os.path.basename(resolved.path))[0]
                zh_ttf_name = resolved.family_name
            else:
                os.makedirs(fonts_dir, exist_ok=True)
                dst_font = os.path.join(fonts_dir, "zh_font.ttf")
                shutil.copy2(resolved.path, dst_font)
                rel_font = os.path.relpath(dst_font, game_root)
                if rel_font not in created_files:
                    created_files.append(rel_font)
                zh_font_name = "zh_font"
                zh_ttf_name = resolved.family_name

            for nd in _iter_pgmmv_leaves(proj_obj.get("fontList")):
                if nd.get("imageFontFlag"):
                    continue
                nd["fontName"] = zh_font_name
                nd["ttfName"] = zh_ttf_name
                lsettings = nd.get("localeSettings")
                if isinstance(lsettings, dict):
                    for ls in lsettings.values():
                        if isinstance(ls, dict) and not ls.get("imageFontFlag"):
                            ls["fontName"] = zh_font_name
                            ls["ttfName"] = zh_ttf_name
                font_hits += 1

            # 离线兜底：若选中字体仍缺字，自动执行等形标点/符号替换避免出现方框
            if resolved.missing_chars:
                cps = resolved.codepoints
                for nd in _iter_pgmmv_leaves(proj_obj.get("textList")):
                    tmap = nd.get("text")
                    if not isinstance(tmap, dict):
                        continue
                    for loc, val in list(tmap.items()):
                        if isinstance(val, str) and val:
                            new_val, n_rep = apply_cmap_fallback_replacements(val, cps)
                            if n_rep > 0:
                                tmap[loc] = new_val
                                fallback_replaced += n_rep
                if isinstance(game_info, dict):
                    for fld in ("title", "description", "genre"):
                        gv = game_info.get(fld)
                        if isinstance(gv, str) and gv:
                            new_gv, n_rep = apply_cmap_fallback_replacements(gv, cps)
                            if n_rep > 0:
                                game_info[fld] = new_gv
                                fallback_replaced += n_rep
                post_texts: List[str] = []
                for nd in _iter_pgmmv_leaves(proj_obj.get("textList")):
                    tmap = nd.get("text")
                    if isinstance(tmap, dict):
                        for v in tmap.values():
                            if isinstance(v, str) and v:
                                post_texts.append(v)
                if isinstance(game_info, dict):
                    for fld in ("title", "description", "genre"):
                        gv = game_info.get(fld)
                        if isinstance(gv, str) and gv:
                            post_texts.append(gv)
                post_miss = audit_missing_glyphs(post_texts, resolved.path, include_probe=False)
                remaining_missing = sum(post_miss.values())
                if log_cb:
                    log_cb(
                        f"[PGMMV] 离线字体兜底：使用 {resolved.family_name}，"
                        f"已替换缺失标点/符号 {fallback_replaced:,} 处，剩余缺字 {remaining_missing:,} 处"
                    )
            else:
                if log_cb:
                    log_cb(f"[PGMMV] 字体字形质检通过：0 缺字（{resolved.family_name}）")

    proj_bytes = json.dumps(proj_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if was_encrypted:
        if log_cb:
            log_cb(f"[PGMMV] 正在按原格式重加密 project.json（{len(proj_bytes) / 1048576:.2f} MB）...")
        last_step = [0]

        def _enc_progress(frac: float) -> None:
            if not log_cb:
                return
            step = int(frac * 5)
            if step > last_step[0] and step <= 5:
                last_step[0] = step
                log_cb(f"[PGMMV] 重加密进度：{min(100, step * 20)}%")

        out_proj = encrypt_pgmmv_resource(proj_bytes, raw_key, progress_cb=_enc_progress)
    else:
        out_proj = proj_bytes

    proj_bak = proj_fp + ".zh_bak"
    if not os.path.isfile(proj_bak):
        shutil.copy2(proj_fp, proj_bak)
    _atomic_write_bytes(proj_fp, out_proj)
    backups.append((os.path.relpath(proj_bak, game_root), os.path.relpath(proj_fp, game_root)))

    if info_file_hits > 0:
        info_bak = info_fp + ".zh_bak"
        if not os.path.isfile(info_bak):
            shutil.copy2(info_fp, info_bak)
        info_bytes = json.dumps(info_obj, ensure_ascii=False, indent=2).encode("utf-8")
        _atomic_write_bytes(info_fp, info_bytes)
        backups.append((os.path.relpath(info_bak, game_root), os.path.relpath(info_fp, game_root)))

    _write_manifest(game_root, "pgmmv", created_files, backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=created_files + ["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        done_msg="PGMMV Chinese patch removed and original files restored.",
    )
    font_desc = f"升级 {font_hits} 个 TTF 字体为 {zh_ttf_name or zh_font_name}" if zh_font_name and font_hits else "保持原字体"
    fb_desc = f"，已替换缺字标点 {fallback_replaced:,} 处" if fallback_replaced else ""
    enc_desc = "已原格式重加密" if was_encrypted else "明文写回"
    return (
        "pgmmv",
        f"已安装 PGMMV 中文补丁（回写 {text_hits:,} 条文本，{font_desc}{fb_desc}，{enc_desc}，支持一键无损卸载）",
    )


# ---------------------------------------------------------------------------
# 11. Unreal Engine 4 / 5 — Phase 1 (.pak/.locres) & Phase 2 (repak/AES)
# ---------------------------------------------------------------------------
def find_unreal_extractable_root(game_dir: str, aes_key: Optional[str] = None) -> Optional[str]:
    is_ue, _lbl = detect_unreal_engine(game_dir)
    if not is_ue:
        return None
    from .ue_pak import inspect_unreal_project

    report = inspect_unreal_project(game_dir, aes_key=aes_key)
    if report.support_tier in ("T1_PURE_PYTHON", "T2_NEEDS_REPAK", "T3_UASSET_PATCHABLE"):
        return game_dir
    if report.support_tier == "T2_NEEDS_AES_KEY" and (aes_key or "").strip():
        return game_dir
    return None


def _select_primary_ue_locres(locres_files: List[Any]) -> List[Any]:
    if len(locres_files) <= 1:
        return list(locres_files)
    non_zh = [
        lr for lr in locres_files
        if not (lr.culture or "").lower().startswith(("zh", "cmn"))
    ]
    pool = non_zh if non_zh else list(locres_files)
    # 若存在多个语种，优先选择单一主语种（en -> ja -> ko -> 其余首个）
    cultures = sorted({(lr.culture or "").lower() for lr in pool if lr.culture})
    if len(cultures) > 1:
        chosen = ""
        for pref in ("en", "en-us", "en-gb", "ja", "ja-jp", "ko", "ko-kr"):
            if pref in cultures:
                chosen = pref
                break
        if not chosen:
            chosen = cultures[0]
        return [lr for lr in pool if (lr.culture or "").lower() == chosen or not lr.culture]
    return pool


def _read_ue_locres_bytes(
    lr: Any,
    aes_key: Optional[str] = None,
    repak_exe: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> bytes:
    if lr.source == "loose" and lr.disk_path:
        bak = lr.disk_path + ".zh_bak"
        src = bak if os.path.isfile(bak) else lr.disk_path
        with open(src, "rb") as rf:
            return rf.read()

    from .ue_pak import PakEncryptedError, PakUnsupportedCompressionError, read_pak_entry_bytes, read_pak_index

    if not lr.pak_path:
        raise FileNotFoundError(f"缺少 UE .locres 来源路径: {lr.internal_path}")

    if not lr.encrypted and lr.compression in ("None", "Zlib", "Gzip"):
        try:
            arch = read_pak_index(lr.pak_path)
            for ent in arch.entries:
                if ent.path.lower() == lr.internal_path.lower():
                    return read_pak_entry_bytes(lr.pak_path, arch, ent)
        except (PakEncryptedError, PakUnsupportedCompressionError):
            pass

    from .ue_repak import ensure_repak_exe, repak_get_bytes

    exe = repak_exe or ensure_repak_exe(log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event)
    if not exe:
        raise RuntimeError(f"无法读取 {lr.internal_path}（需 repak 工具，但当前未获取成功）")
    return repak_get_bytes(lr.pak_path, lr.internal_path, aes_key=aes_key, repak_exe=exe)


def extract_unreal(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Optional[Callable[[str], None]] = None,
    aes_key: Optional[str] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Tuple[int, List[str]]:
    from .ue_locres import parse_locres
    from .ue_pak import inspect_unreal_project
    from .ue_repak import ensure_repak_exe, repak_list

    report = inspect_unreal_project(game_dir, aes_key=aes_key)
    warnings = list(report.warnings)
    if report.support_tier == "T4_SIGNED_OR_BLOCKED":
        raise RuntimeError(report.summary)
    if report.support_tier == "T3_NO_LOCRES":
        raise RuntimeError(report.summary)
    if report.support_tier == "T2_NEEDS_AES_KEY" and not (aes_key or "").strip():
        raise RuntimeError(report.summary)

    if report.support_tier == "T3_UASSET_PATCHABLE":
        from .ue_uasset import scan_pak_uasset_texts

        if log_cb:
            log_cb(f"[UE] 预检结果：{report.summary}")
        if not report.font_hooks:
            warnings.append("未在 UE 目录/.pak 中检测到可覆盖的 DroidSansFallback.ttf 或 .ufont 字体挂点；回写中文后若显示方块，需在编辑器中挂载 CJK 复合字体。")
        ft_hits, dw_entries, _culture = scan_pak_uasset_texts(report.pak_files)
        seen_assets = set()
        for h in ft_hits:
            if h.source and h.source.strip():
                add_fn(h.source)
            if h.asset_path:
                seen_assets.add(h.asset_path)
        for dw in dw_entries:
            if dw.spoken_text and dw.spoken_text.strip():
                add_fn(dw.spoken_text)
            seen_assets.add(dw.virtual_uasset_path)
        if log_cb:
            log_cb(f"[UE] 资产直读扫描完成：FText {len(ft_hits)} 条，DialogueWave {len(dw_entries)} 条")
        return len(seen_assets), warnings

    repak_exe: Optional[str] = None
    # 若已提供 AES Key 且尚未列举加密 .pak 内部 .locres，先调用 repak 补全清单
    if report.has_encrypted_index and not report.locres_files and (aes_key or "").strip():
        repak_exe = ensure_repak_exe(log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event)
        if repak_exe:
            from .ue_pak import UnrealLocresRef, _extract_culture, _normalize_internal_path, is_engine_locres

            for pak_fp in report.pak_files:
                try:
                    for ip in repak_list(pak_fp, aes_key=aes_key, repak_exe=repak_exe):
                        ipn = _normalize_internal_path(ip)
                        if ipn.lower().endswith(".locres") and not is_engine_locres(ipn):
                            report.locres_files.append(
                                UnrealLocresRef(
                                    source="pak",
                                    internal_path=ipn,
                                    culture=_extract_culture(ipn),
                                    pak_path=pak_fp,
                                    compression="AES",
                                    encrypted=True,
                                )
                            )
                except Exception as exc:
                    warnings.append(f"AES 列举失败 ({os.path.basename(pak_fp)}): {exc}")

    targets = _select_primary_ue_locres(report.locres_files)
    if not targets:
        raise RuntimeError("未能从 UE4/5 .pak 或松散目录中找到可提取的 .locres 本地化表。")

    if log_cb:
        log_cb(f"[UE] 预检结果：{report.summary}")
    if not report.font_hooks:
        warnings.append("未在 UE 目录/.pak 中检测到可覆盖的 DroidSansFallback.ttf 或 .ufont 字体挂点；回写中文后若显示方块，需在编辑器中挂载 CJK 复合字体。")
    if report.has_iostore:
        warnings.append("检测到 UE5 IoStore (.utoc/.ucas)；少数严格容器校验的游戏可能会忽略单独的 _P.pak。")

    scanned = 0
    for lr in targets:
        try:
            raw = _read_ue_locres_bytes(
                lr, aes_key=aes_key, repak_exe=repak_exe,
                log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event,
            )
            doc = parse_locres(raw)
            for ns in doc.namespaces:
                for ent in ns.entries:
                    if ent.text and ent.text.strip():
                        add_fn(ent.text)
            scanned += 1
        except Exception as exc:
            warnings.append(f"解析 {lr.internal_path} 失败: {exc}")

    if log_cb:
        log_cb(f"[UE] 已扫描 {scanned} 个 .locres 本地化表")
    return scanned, warnings


def _looks_like_raw_ttf(data: bytes) -> bool:
    return len(data) >= 16 and data[:4] in (b"\x00\x01\x00\x00", b"true")


def install_unreal_patch(
    game_root: str,
    changed: Dict[str, str],
    pick_chinese_font_fn: Callable[[], Optional[str]],
    write_uninstall_bat_fn: Callable[..., Any],
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
    aes_key: Optional[str] = None,
) -> Tuple[str, str]:
    from .font_manager import is_standalone_ttf, resolve_best_chinese_font
    from .ue_locres import apply_locres_translations, build_locres, parse_locres
    from .ue_pak import (
        _PATCH_PAK_NAME,
        UnrealFontHook,
        UnrealLocresRef,
        _extract_culture,
        _is_font_hook_path,
        _normalize_internal_path,
        inspect_unreal_project,
        is_engine_locres,
        write_ue_patch_pak,
    )
    from .ue_repak import ensure_repak_exe, repak_list

    report = inspect_unreal_project(game_root, aes_key=aes_key)
    if report.support_tier == "T4_SIGNED_OR_BLOCKED":
        raise RuntimeError(report.summary)

    repak_exe: Optional[str] = None
    if report.has_encrypted_index and not report.locres_files and (aes_key or "").strip():
        repak_exe = ensure_repak_exe(log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event)
        if repak_exe:
            for pak_fp in report.pak_files:
                for ip in repak_list(pak_fp, aes_key=aes_key, repak_exe=repak_exe):
                    ipn = _normalize_internal_path(ip)
                    if ipn.lower().endswith(".locres") and not is_engine_locres(ipn):
                        report.locres_files.append(
                            UnrealLocresRef(
                                source="pak",
                                internal_path=ipn,
                                culture=_extract_culture(ipn),
                                pak_path=pak_fp,
                                compression="AES",
                                encrypted=True,
                            )
                        )
                    elif _is_font_hook_path(ipn):
                        report.font_hooks.append(
                            UnrealFontHook(
                                source="pak",
                                internal_path=ipn,
                                pak_path=pak_fp,
                                compression="AES",
                                encrypted=True,
                            )
                        )

    pak_payload: Dict[str, bytes] = {}
    backups: List[Tuple[str, str]] = []
    created_files: List[str] = []
    total_hits = 0
    patched_tables = 0
    ft_hits_written = 0
    dw_hits_written = 0

    if report.support_tier == "T3_UASSET_PATCHABLE":
        from .ue_locres import LOCRES_COMPACT
        from .ue_pak import read_pak_entry_bytes, read_pak_index
        from .ue_uasset import (
            _lookup_translation,
            build_locmeta,
            build_synthesized_locres,
            patch_dialogue_wave_uasset_uexp,
            scan_pak_uasset_texts,
        )

        ft_hits, dw_entries, culture = scan_pak_uasset_texts(report.pak_files)
        locres_bytes, ft_hits_written = build_synthesized_locres(
            ft_hits, changed, locres_version=LOCRES_COMPACT
        )
        if locres_bytes:
            proj_name = os.path.basename(report.project_subdir)
            eff_culture = culture or report.staged_culture or "en"
            pak_payload[f"{proj_name}/Content/Localization/Game/Game.locmeta"] = build_locmeta(eff_culture, "Game")
            pak_payload[f"{proj_name}/Content/Localization/Game/{eff_culture}/Game.locres"] = locres_bytes
            if eff_culture.lower() != "zh-hans":
                pak_payload[f"{proj_name}/Content/Localization/Game/zh-Hans/Game.locres"] = locres_bytes
            total_hits += ft_hits_written
            patched_tables += 1

        dw_by_pak: Dict[str, List[Any]] = {}
        for dw in dw_entries:
            dw_by_pak.setdefault(dw.pak_path, []).append(dw)
        for pak_fp, group in dw_by_pak.items():
            try:
                arch = read_pak_index(pak_fp)
                by_path = {e.path: e for e in arch.entries}
            except Exception:
                continue
            for dw in group:
                dst = _lookup_translation(changed, dw.spoken_text)
                if not dst:
                    continue
                ea = by_path.get(dw.uasset_entry_path)
                ex = by_path.get(dw.uexp_entry_path)
                if not ea or not ex:
                    continue
                try:
                    ua = read_pak_entry_bytes(pak_fp, arch, ea)
                    ux = read_pak_entry_bytes(pak_fp, arch, ex)
                except Exception:
                    continue
                patched_pair = patch_dialogue_wave_uasset_uexp(ua, ux, dst)
                if patched_pair:
                    pak_payload[dw.virtual_uasset_path] = patched_pair[0]
                    pak_payload[dw.virtual_uexp_path] = patched_pair[1]
                    dw_hits_written += 1
                    total_hits += 1

        if total_hits == 0:
            return "unreal", "未在 UE4/5 资产（FText / DialogueWave）中匹配到可回写译文。"
    else:
        targets = _select_primary_ue_locres(report.locres_files)
        if not targets:
            raise RuntimeError(report.summary)

        for lr in targets:
            raw = _read_ue_locres_bytes(
                lr, aes_key=aes_key, repak_exe=repak_exe,
                log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event,
            )
            doc = parse_locres(raw)
            hits = apply_locres_translations(doc, changed)
            if hits <= 0:
                continue
            rebuilt = build_locres(doc)
            total_hits += hits
            patched_tables += 1
            if lr.source == "loose" and lr.disk_path:
                bak = lr.disk_path + ".zh_bak"
                if not os.path.isfile(bak):
                    shutil.copy2(lr.disk_path, bak)
                _atomic_write_bytes(lr.disk_path, rebuilt)
                backups.append((os.path.relpath(bak, game_root), os.path.relpath(lr.disk_path, game_root)))
            else:
                pak_payload[lr.internal_path] = rebuilt

        if total_hits == 0:
            return "unreal", "未在 UE4/5 .locres 本地化表中匹配到可回写译文。"

    # 若发现可替换字体挂点（DroidSansFallback.ttf 或原始 TTF 字节流 .ufont），写入完整静态中文字体
    fonts_overridden = 0
    if pak_payload and report.font_hooks:
        resolved = resolve_best_chinese_font(
            required_texts=changed.values(),
            prefer_ttf_only=True,
            allow_download=True,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        font_src: Optional[str] = resolved.path if resolved else None
        if not font_src:
            cand = pick_chinese_font_fn()
            if cand and os.path.isfile(cand) and is_standalone_ttf(cand):
                font_src = cand
        if font_src and os.path.isfile(font_src) and is_standalone_ttf(font_src):
            zh_ttf_bytes = _read_bytes(font_src)
            for fh in report.font_hooks:
                if fh.source != "pak" or not fh.pak_path:
                    continue
                low = fh.internal_path.lower()
                if low.endswith("droidsansfallback.ttf"):
                    pak_payload[fh.internal_path] = zh_ttf_bytes
                    fonts_overridden += 1
                elif low.endswith(".ufont"):
                    try:
                        orig_font = _read_ue_locres_bytes(
                            UnrealLocresRef(
                                source="pak",
                                internal_path=fh.pak_entry_path or fh.internal_path,
                                culture="",
                                pak_path=fh.pak_path,
                                compression=fh.compression or "None",
                                encrypted=bool(fh.encrypted),
                            ),
                            aes_key=aes_key,
                            repak_exe=repak_exe,
                        )
                        if _looks_like_raw_ttf(orig_font):
                            pak_payload[fh.internal_path] = zh_ttf_bytes
                            fonts_overridden += 1
                    except Exception:
                        continue

    rm_empty: List[str] = []
    if pak_payload:
        paks_dir = report.paks_dir or os.path.join(report.project_subdir, "Content", "Paks")
        mods_dir = os.path.join(paks_dir, "~mods")
        out_pak = os.path.join(mods_dir, _PATCH_PAK_NAME)
        patch_pak_ver = 4 if (report.pak_versions and max(report.pak_versions) < 8) else 8
        write_ue_patch_pak(pak_payload, out_pak, pak_version=patch_pak_ver)
        created_files.append(os.path.relpath(out_pak, game_root))
        rm_empty.append(os.path.relpath(mods_dir, game_root))

    _write_manifest(game_root, "unreal", created_files, backups)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    write_uninstall_bat_fn(
        uninst,
        rel_deletes=created_files + ["zh_patch_manifest.json"],
        rel_restore_pairs=backups,
        rel_rm_empty_dirs=rm_empty,
        done_msg="Unreal Engine Chinese patch removed cleanly.",
    )
    font_desc = f"，覆盖 {fonts_overridden} 个字体挂点" if fonts_overridden else ""
    out_desc = f"输出 ~mods/{_PATCH_PAK_NAME}" if pak_payload else "回写松散 .locres"
    if report.support_tier == "T3_UASSET_PATCHABLE":
        return (
            "unreal",
            f"已安装 UE4/5 资产直读补丁（{out_desc}，FText {ft_hits_written:,} 条 + DialogueWave {dw_hits_written:,} 条{font_desc}，支持一键卸载）",
        )
    return "unreal", f"已安装 UE4/5 无损补丁（{out_desc}，{patched_tables} 表 / {total_hits:,} 条译文{font_desc}，支持一键卸载）"
