# -*- coding: utf-8 -*-
"""通用明文 / 多语言包翻译适配器（Phase 1，100% Python 标准库，MITNC-1.0）。"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .config import INPUT_DIR, OUTPUT_DIR, ROOT
from .patcher import filter_changed_translations

SUPPORTED_STRUCTURED_EXTS = frozenset({
    ".json", ".csv", ".tsv", ".po", ".pot",
    ".ini", ".cfg", ".lang", ".properties",
    ".xml", ".resx", ".yaml", ".yml",
})
SUPPORTED_SCRIPT_EXTS = frozenset({".scene", ".yarn", ".ink", ".dlg"})
SUPPORTED_ALL_EXTS = SUPPORTED_STRUCTURED_EXTS | SUPPORTED_SCRIPT_EXTS

DEFAULT_EXCLUDE_NAMES: Tuple[str, ...] = (
    "manifest.json",
    "grammar.json",
    "sprites.json",
    "project.json",
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "config.json",
    "settings.json",
    "localization_checksum.txt",
    "localization_files.txt",
    "zh_patch.json",
    "zh_patch_manifest.json",
)

_SKIP_DIRS = frozenset({
    ".git", "__pycache__", "node_modules", "save", "saves",
    "audio", "bgm", "sfx", "sprites", "shaders", "fonts",
    "licenses", "movies", "video", "generated",
})

_TECH_KEYS = frozenset({
    "id", "key", "type", "icon", "sprite", "image", "img", "audio",
    "bgm", "sfx", "shader", "font", "path", "file", "filename", "url",
    "uri", "color", "colour", "hex", "version", "language", "lang",
    "locale", "uuid", "guid", "hash", "checksum", "tag", "tags", "class",
    "script", "code", "enum", "flag", "flags", "defname", "texpath",
    "sound", "voice", "anim", "animation", "prefab", "scene", "event",
    "trigger", "condition", "formula", "regex", "pattern",
})

_PROBE_SUBDIRS: Tuple[str, ...] = (
    "content/data/Localization/source",
    "content/data/Localization",
    "data/Localization/source",
    "Localization/source",
    "Localization",
    "locales",
    "locale",
    "lang",
    "languages",
    "i18n",
    "text",
    "strings",
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_URL_OR_PATH_RE = re.compile(r"^(?:https?://|file://|data:|www\.|[A-Za-z]:\\|\.{0,2}/)", re.I)
_HEX_OR_UUID_RE = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")
_IDENT_ONLY_RE = re.compile(r"^[A-Za-z0-9_.\-/\\:]+$")
_ASSET_EXT_RE = re.compile(r"\.(?:png|jpg|jpeg|webp|gif|bmp|ogg|wav|mp3|m4a|mp4|webm|ttf|otf|woff2?|glsl|hlsl|json|xml|csv|txt|dat|scene|yarn|ink)$", re.I)

_SCENE_CAST_RE = re.compile(r"^\s*\[cast\s+([^\]]+)\]\s*$", re.I)
_SCENE_CAST_PAIR_RE = re.compile(r"([A-Za-z0-9_]+)\s*=\s*([^,\]]+)")
_SCRIPT_SPEAKER_RE = re.compile(r"^([ \t]*)([A-Za-z0-9_]{1,24}:[ \t]+)(.+?)$")
_YARN_CHOICE_RE = re.compile(r"^([ \t]*->[ \t]+)(.+?)([ \t]*(?:#line:[A-Za-z0-9_.:-]+.*|<<.*>>))?$")
_YARN_META_RE = re.compile(r"^(?:title|tags|position|colorID|node)\s*:", re.I)
_YAML_QUOTED_RE = re.compile(r"""^([ \t]*[^#:\r\n]+:\d*[ \t]+)(["'])(.*)\2([ \t]*(?:#.*)?)$""")
_YAML_UNQUOTED_RE = re.compile(r"^([ \t]*[A-Za-z0-9_.\-]+:[ \t]+)([^#\[{\r\n|>].*?)([ \t]*(?:#.*)?)$")
_INI_KV_RE = re.compile(r"^([ \t]*[^=;#\[\r\n]+?)([ \t]*=[ \t]*)(.+?)$")
_PLACEHOLDER_STRIP_RE = re.compile(r"\{[^{}\r\n]{0,96}\}|\[[A-Za-z_][^\[\]\r\n]{0,60}\]|<<[^<>\r\n]*>>|%[sdfr]|\$\w+")


@dataclass
class GenericLocInspectResult:
    supported: bool
    game_root: str
    source_root: str
    file_count: int = 0
    format_counts: Dict[str, int] = field(default_factory=dict)
    has_manifest_json: bool = False
    cjk_fonts: List[str] = field(default_factory=list)
    summary: str = ""
    warnings: List[str] = field(default_factory=list)


@dataclass
class GenericLocExtractResult:
    source_root: str
    game_root: str
    out_json_path: str
    loc_map_path: str
    speakers_path: Optional[str]
    files_scanned: int
    extracted_count: int
    record_count: int
    format_counts: Dict[str, int] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


@dataclass
class GenericLocRebuildResult:
    mode: str
    output_path: str
    files_modified: int
    files_copied: int
    strings_applied: int
    manifest_updated: bool
    warnings: List[str] = field(default_factory=list)


def _normalize_excludes(exclude_names: Optional[Iterable[str]]) -> set[str]:
    if exclude_names is None:
        return {x.lower() for x in DEFAULT_EXCLUDE_NAMES}
    return {str(x).strip().lower() for x in exclude_names if str(x).strip()}


def _find_cjk_fonts(game_root: str) -> List[str]:
    found: List[str] = []
    font_dirs: List[str] = []
    for sub in ("fonts", "content/fonts", "assets/fonts"):
        p = os.path.join(game_root, sub)
        if os.path.isdir(p):
            font_dirs.append(p)
    try:
        for nm in os.listdir(game_root):
            if nm.endswith("_Data"):
                cand = os.path.join(game_root, nm, "StreamingAssets", "fonts")
                if os.path.isdir(cand):
                    font_dirs.append(cand)
    except OSError:
        pass
    cjk_pat = re.compile(r"(?:noto.*(?:sc|cjk|jp|kr|tc)|zh[_-]?hans|hans|simhei|heiti|msyh|sourcehan|wqy|droidsansfallback)", re.I)
    for fd in font_dirs:
        for r, _ds, fs in os.walk(fd):
            for fn in sorted(fs):
                if fn.lower().endswith((".ttf", ".otf", ".ttc")) and cjk_pat.search(fn):
                    found.append(os.path.relpath(os.path.join(r, fn), game_root).replace("\\", "/"))
    return found


def _scan_supported_files(root_dir: str, excludes: set[str]) -> Tuple[List[str], Dict[str, int]]:
    files: List[str] = []
    counts: Dict[str, int] = {}
    for cur, dir_names, file_names in os.walk(root_dir):
        dir_names[:] = [d for d in sorted(dir_names) if d.lower() not in _SKIP_DIRS]
        for fn in sorted(file_names):
            low = fn.lower()
            if low in excludes or low.endswith(".zh_bak") or low.endswith(".loc_map.json"):
                continue
            ext = os.path.splitext(low)[1]
            if ext not in SUPPORTED_ALL_EXTS:
                continue
            full = os.path.join(cur, fn)
            files.append(full)
            counts[ext] = counts.get(ext, 0) + 1
    return files, counts


def _detect_source_root(target_dir: str, excludes: set[str]) -> Tuple[str, str]:
    base = os.path.abspath(target_dir)
    if not os.path.isdir(base):
        return base, base

    for rel in _PROBE_SUBDIRS:
        cand = os.path.join(base, *rel.split("/"))
        if os.path.isdir(cand):
            fs, _ = _scan_supported_files(cand, excludes)
            if fs:
                return base, cand

    try:
        for nm in sorted(os.listdir(base)):
            if nm.endswith("_Data"):
                for sub in ("StreamingAssets/Localization/source", "StreamingAssets/Localization", "StreamingAssets/i18n"):
                    cand = os.path.join(base, nm, *sub.split("/"))
                    if os.path.isdir(cand):
                        fs, _ = _scan_supported_files(cand, excludes)
                        if fs:
                            return base, cand
    except OSError:
        pass

    fs_here, _ = _scan_supported_files(base, excludes)
    if fs_here:
        game_root = base
        cur = base
        for _ in range(4):
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            if os.path.isdir(os.path.join(parent, "fonts")) or os.path.isdir(os.path.join(parent, "content", "fonts")):
                game_root = parent
                break
            cur = parent
        return game_root, base
    return base, base


def inspect_generic_loc_dir(
    target_dir: str,
    exclude_names: Optional[Iterable[str]] = None,
) -> GenericLocInspectResult:
    if not target_dir or not os.path.isdir(target_dir):
        return GenericLocInspectResult(
            supported=False,
            game_root=str(target_dir or ""),
            source_root="",
            summary="请选择有效的游戏目录或明文语言包目录。",
        )
    excludes = _normalize_excludes(exclude_names)
    game_root, source_root = _detect_source_root(target_dir, excludes)
    files, counts = _scan_supported_files(source_root, excludes)
    if not files:
        return GenericLocInspectResult(
            supported=False,
            game_root=game_root,
            source_root=source_root,
            summary="未在该目录下检测到受支持的明文语言包文件（.json/.csv/.po/.ini/.xml/.yaml/.scene/.yarn）。",
        )
    has_manifest = os.path.isfile(os.path.join(source_root, "manifest.json"))
    cjk_fonts = _find_cjk_fonts(game_root)
    warnings: List[str] = []
    if cjk_fonts:
        font_note = f"已检测到内置中文字体：{os.path.basename(cjk_fonts[0])}"
    else:
        font_note = "未检测到内置中文字体"
        warnings.append("未在常见 fonts/ 目录检测到 CJK 字体；若目标引擎未自带中文字库，导入译文后可能显示方块。")
    fmt_desc = "、".join(f"{ext}({cnt})" for ext, cnt in sorted(counts.items(), key=lambda kv: -kv[1]))
    rel_src = os.path.relpath(source_root, game_root).replace("\\", "/")
    loc_label = f"{rel_src}" if rel_src != "." else os.path.basename(source_root)
    summary = (
        f"检测到通用明文语言包：{len(files)} 个文件 [{fmt_desc}] | "
        f"目录：{loc_label} | {font_note}"
    )
    return GenericLocInspectResult(
        supported=True,
        game_root=game_root,
        source_root=source_root,
        file_count=len(files),
        format_counts=counts,
        has_manifest_json=has_manifest,
        cjk_fonts=cjk_fonts,
        summary=summary,
        warnings=warnings,
    )


def _read_file_preserving_meta(path: str) -> Tuple[str, str, str]:
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
        text = raw.decode("utf-8-sig")
    else:
        encoding = "utf-8"
        text = None
        for cand in ("utf-8", "cp932", "gb18030", "latin-1"):
            try:
                text = raw.decode(cand)
                encoding = cand
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode("utf-8", errors="replace")
    crlf_cnt = text.count("\r\n")
    lf_cnt = text.count("\n") - crlf_cnt
    newline = "\r\n" if crlf_cnt > lf_cnt else "\n"
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized, encoding, newline


def _write_file_preserving_meta(path: str, text: str, encoding: str, newline: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    out_text = text.replace("\r\n", "\n").replace("\r", "\n")
    if newline == "\r\n":
        out_text = out_text.replace("\n", "\r\n")
    with open(path, "w", encoding=encoding, newline="") as f:
        f.write(out_text)


def _is_translatable_value(text: str, key_hint: str = "") -> bool:
    if not isinstance(text, str):
        return False
    s = text.strip()
    if not s:
        return False
    if key_hint:
        k_low = key_hint.strip().lower().split(".")[-1]
        if k_low in _TECH_KEYS:
            return False
    if _URL_OR_PATH_RE.match(s) or _HEX_OR_UUID_RE.match(s) or _ASSET_EXT_RE.search(s):
        return False
    core = _PLACEHOLDER_STRIP_RE.sub("", s).strip()
    if not core:
        return False
    if _CJK_RE.search(core):
        return True
    if not _LATIN_RE.search(core):
        return False
    if " " not in core and "\t" not in core:
        if "_" in core or "/" in core or "\\" in core:
            return False
        if _IDENT_ONLY_RE.match(core) and core.isupper() and len(core) >= 2:
            return False
        if len(core) == 1:
            return False
    return True


def _extract_from_json(text: str) -> List[Dict[str, Any]]:
    obj = json.loads(text)
    recs: List[Dict[str, Any]] = []

    def _walk(node: Any, path: List[Any], key_hint: str) -> None:
        if isinstance(node, str):
            if _is_translatable_value(node, key_hint):
                recs.append({"kind": "json", "path": path, "text": node})
        elif isinstance(node, dict):
            for k, v in node.items():
                _walk(v, path + [k], str(k))
        elif isinstance(node, list):
            for idx, v in enumerate(node):
                _walk(v, path + [idx], key_hint)

    _walk(obj, [], "")
    return recs


def _apply_to_json(text: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str]) -> Tuple[str, int]:
    obj = json.loads(text)
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        path = rec["path"]
        cur = obj
        ok = True
        for seg in path[:-1]:
            if isinstance(cur, dict) and seg in cur:
                cur = cur[seg]
            elif isinstance(cur, list) and isinstance(seg, int) and 0 <= seg < len(cur):
                cur = cur[seg]
            else:
                ok = False
                break
        if ok and path:
            last = path[-1]
            if (isinstance(cur, dict) and last in cur and cur[last] == orig) or (
                isinstance(cur, list) and isinstance(last, int) and 0 <= last < len(cur) and cur[last] == orig
            ):
                cur[last] = new_val
                hits += 1
    if hits == 0:
        return text, 0
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n", hits


def _detect_csv_columns(headers: List[str]) -> Tuple[int, int]:
    lows = [h.strip().lower() for h in headers]
    src_col = -1
    tgt_col = -1
    for i, h in enumerate(lows):
        if tgt_col < 0 and h in ("zh", "zh-cn", "zh_cn", "zh-hans", "zh_hans", "chinese", "chs", "cn"):
            tgt_col = i
        if src_col < 0 and h in ("en", "en-us", "en_us", "english", "source", "src", "text", "value", "original", "ja", "jp", "japanese"):
            src_col = i
    if src_col < 0:
        for i, h in enumerate(lows):
            if h not in ("key", "id", "keys", "context", "comment", "notes", "description", "desc") and i != tgt_col:
                src_col = i
                break
    if src_col < 0:
        src_col = 1 if len(headers) > 1 else 0
    return src_col, tgt_col


def _extract_from_csv(text: str, delimiter: str) -> List[Dict[str, Any]]:
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if len(rows) < 2:
        return []
    src_col, _tgt_col = _detect_csv_columns(rows[0])
    recs: List[Dict[str, Any]] = []
    for r_idx in range(1, len(rows)):
        row = rows[r_idx]
        if src_col >= len(row):
            continue
        val = row[src_col]
        if _is_translatable_value(val):
            recs.append({"kind": "csv", "row": r_idx, "src_col": src_col, "text": val})
    return recs


def _apply_to_csv(text: str, delimiter: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str], lang_code: str) -> Tuple[str, int]:
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if len(rows) < 2:
        return text, 0
    _src_col, tgt_col = _detect_csv_columns(rows[0])
    if tgt_col < 0:
        tgt_col = len(rows[0])
        rows[0].append(lang_code)
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        r_idx = rec["row"]
        if 0 < r_idx < len(rows):
            while len(rows[r_idx]) <= tgt_col:
                rows[r_idx].append("")
            rows[r_idx][tgt_col] = new_val
            hits += 1
    if hits == 0:
        return text, 0
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    writer.writerows(rows)
    return buf.getvalue(), hits


def _unescape_po(s: str) -> str:
    return (
        s.replace(r"\n", "\n")
        .replace(r"\t", "\t")
        .replace(r"\r", "\r")
        .replace(r"\"", '"')
        .replace(r"\\", "\\")
    )


def _escape_po(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r\n", "\n")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _parse_po_blocks(text: str) -> List[Dict[str, Any]]:
    lines = text.split("\n")
    blocks: List[Dict[str, Any]] = []
    i = 0
    while i < len(lines):
        m = re.match(r'^msgid\s+"(.*)"\s*$', lines[i])
        if not m:
            i += 1
            continue
        id_parts = [_unescape_po(m.group(1))]
        i += 1
        while i < len(lines):
            mc = re.match(r'^"(.*)"\s*$', lines[i])
            if not mc:
                break
            id_parts.append(_unescape_po(mc.group(1)))
            i += 1
        if i < len(lines):
            ms = re.match(r'^msgstr\s+"(.*)"\s*$', lines[i])
            if ms:
                str_start = i
                str_parts = [_unescape_po(ms.group(1))]
                i += 1
                while i < len(lines):
                    mc = re.match(r'^"(.*)"\s*$', lines[i])
                    if not mc:
                        break
                    str_parts.append(_unescape_po(mc.group(1)))
                    i += 1
                blocks.append({
                    "msgid": "".join(id_parts),
                    "msgstr": "".join(str_parts),
                    "str_start": str_start,
                    "str_end": i,
                })
                continue
    return blocks


def _extract_from_po(text: str) -> List[Dict[str, Any]]:
    recs: List[Dict[str, Any]] = []
    for idx, b in enumerate(_parse_po_blocks(text)):
        mid = b["msgid"]
        if not mid:
            continue
        if _is_translatable_value(mid):
            recs.append({"kind": "po", "block": idx, "text": mid})
    return recs


def _apply_to_po(text: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str]) -> Tuple[str, int]:
    lines = text.split("\n")
    blocks = _parse_po_blocks(text)
    repls: Dict[int, str] = {}
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        b_idx = rec["block"]
        if 0 <= b_idx < len(blocks) and blocks[b_idx]["msgid"] == orig:
            repls[b_idx] = new_val
            hits += 1
    if hits == 0:
        return text, 0
    for b_idx in sorted(repls.keys(), reverse=True):
        b = blocks[b_idx]
        esc = _escape_po(repls[b_idx])
        lines[b["str_start"] : b["str_end"]] = [f'msgstr "{esc}"']
    return "\n".join(lines), hits


def _extract_from_ini(text: str) -> List[Dict[str, Any]]:
    recs: List[Dict[str, Any]] = []
    for idx, line in enumerate(text.split("\n")):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", ";", "//", "[")):
            continue
        m = _INI_KV_RE.match(line)
        if not m:
            continue
        key, sep, val_raw = m.group(1), m.group(2), m.group(3)
        quote = ""
        val = val_raw
        if len(val_raw) >= 2 and val_raw[0] == val_raw[-1] and val_raw[0] in ('"', "'"):
            quote = val_raw[0]
            val = val_raw[1:-1]
        if _is_translatable_value(val, key.strip()):
            recs.append({"kind": "ini", "line": idx, "prefix": key + sep + quote, "suffix": quote, "text": val})
    return recs


def _apply_to_ini(text: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str]) -> Tuple[str, int]:
    lines = text.split("\n")
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        idx = rec["line"]
        if 0 <= idx < len(lines):
            val_out = new_val.replace("\r\n", "\n").replace("\n", "\\n")
            if rec["suffix"] == '"':
                val_out = val_out.replace('"', '\\"')
            elif rec["suffix"] == "'":
                val_out = val_out.replace("'", "\\'")
            lines[idx] = rec["prefix"] + val_out + rec["suffix"]
            hits += 1
    return "\n".join(lines), hits


def _extract_from_xml(text: str, is_resx: bool) -> List[Dict[str, Any]]:
    root = ET.fromstring(text)
    recs: List[Dict[str, Any]] = []

    def _local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1] if "}" in tag else tag

    def _walk(elem: ET.Element, idx_path: List[int]) -> None:
        tag = _local_tag(elem.tag)
        if is_resx:
            if tag == "data":
                dname = elem.attrib.get("name", "")
                for c_idx, child in enumerate(elem):
                    if _local_tag(child.tag) == "value" and child.text and _is_translatable_value(child.text, dname):
                        recs.append({"kind": "xml", "path": idx_path + [c_idx], "text": child.text})
                return
            for c_idx, child in enumerate(elem):
                _walk(child, idx_path + [c_idx])
            return
        if len(elem) == 0 and elem.text and _is_translatable_value(elem.text, tag):
            recs.append({"kind": "xml", "path": idx_path, "text": elem.text})
        for c_idx, child in enumerate(elem):
            _walk(child, idx_path + [c_idx])

    _walk(root, [])
    return recs


def _apply_to_xml(text: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str]) -> Tuple[str, int]:
    root = ET.fromstring(text)
    decl = ""
    dm = re.match(r"^\s*(<\?xml[^>]+\?>\s*)", text)
    if dm:
        decl = dm.group(1)
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        cur = root
        ok = True
        for idx in rec["path"]:
            if 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                ok = False
                break
        if ok and cur.text == orig:
            cur.text = new_val
            hits += 1
    if hits == 0:
        return text, 0
    body = ET.tostring(root, encoding="unicode")
    return (decl + body) if decl else body, hits


def _extract_from_yaml(text: str) -> List[Dict[str, Any]]:
    recs: List[Dict[str, Any]] = []
    for idx, line in enumerate(text.split("\n")):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped in ("---", "..."):
            continue
        mq = _YAML_QUOTED_RE.match(line)
        if mq:
            prefix, quote, val, suffix = mq.group(1), mq.group(2), mq.group(3), mq.group(4)
            key_hint = prefix.strip().split(":")[0]
            if _is_translatable_value(val, key_hint):
                recs.append({
                    "kind": "yaml", "line": idx,
                    "prefix": prefix + quote, "suffix": quote + suffix,
                    "quote": quote, "text": val,
                })
            continue
        mu = _YAML_UNQUOTED_RE.match(line)
        if mu:
            prefix, val, suffix = mu.group(1), mu.group(2), mu.group(3)
            if val.lower() in ("true", "false", "null", "none", "yes", "no"):
                continue
            key_hint = prefix.strip().split(":")[0]
            if _is_translatable_value(val, key_hint):
                recs.append({
                    "kind": "yaml", "line": idx,
                    "prefix": prefix, "suffix": suffix,
                    "quote": "", "text": val,
                })
    return recs


def _apply_to_yaml(text: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str]) -> Tuple[str, int]:
    lines = text.split("\n")
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        idx = rec["line"]
        if 0 <= idx < len(lines):
            val_out = new_val.replace("\r\n", "\n").replace("\n", "\\n")
            q = rec.get("quote", "")
            if q == '"':
                val_out = val_out.replace('"', '\\"')
            elif q == "'":
                val_out = val_out.replace("'", "''")
            lines[idx] = rec["prefix"] + val_out + rec["suffix"]
            hits += 1
    return "\n".join(lines), hits


def _extract_from_script(text: str, ext: str) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    recs: List[Dict[str, Any]] = []
    speakers: Dict[str, str] = {}
    cast_map: Dict[str, str] = {}
    lines = text.split("\n")
    in_yarn_header = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        mc = _SCENE_CAST_RE.match(line)
        if mc:
            for pm in _SCENE_CAST_PAIR_RE.finditer(mc.group(1)):
                cast_map[pm.group(1).strip()] = pm.group(2).strip()
            continue
        if ext == ".yarn":
            if stripped == "---":
                in_yarn_header = False
                continue
            if _YARN_META_RE.match(stripped):
                in_yarn_header = True
                continue
            if in_yarn_header or stripped == "===":
                continue
        if stripped.startswith(("//", "#", "--", "/*", "*/", "<<", "=== ", "~ ", "VAR ", "LIST ", "CONST ", "INCLUDE ")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            continue
        if ext == ".yarn" or ext == ".ink":
            my = _YARN_CHOICE_RE.match(line)
            if my:
                prefix, body, suffix = my.group(1), my.group(2), my.group(3) or ""
                if _is_translatable_value(body):
                    recs.append({"kind": "script", "line": idx, "prefix": prefix, "suffix": suffix, "text": body})
                continue
        if stripped.startswith("->"):
            continue
        ms = _SCRIPT_SPEAKER_RE.match(line)
        if ms:
            indent, sp_tag, body = ms.group(1), ms.group(2), ms.group(3)
            alias = sp_tag.split(":", 1)[0].strip()
            if _is_translatable_value(body):
                recs.append({"kind": "script", "line": idx, "prefix": indent + sp_tag, "suffix": "", "text": body})
                speakers[body] = cast_map.get(alias, alias)
            continue
        mp = re.match(r"^([ \t]*)(.+?)([ \t]*)$", line)
        if mp:
            prefix, body, suffix = mp.group(1), mp.group(2), mp.group(3)
            if _is_translatable_value(body):
                recs.append({"kind": "script", "line": idx, "prefix": prefix, "suffix": suffix, "text": body})
    return recs, speakers


def _apply_to_script(text: str, recs: Sequence[Dict[str, Any]], trans: Dict[str, str]) -> Tuple[str, int]:
    lines = text.split("\n")
    hits = 0
    for rec in recs:
        orig = rec["text"]
        new_val = trans.get(orig)
        if not new_val or new_val == orig:
            continue
        idx = rec["line"]
        if 0 <= idx < len(lines):
            lines[idx] = rec["prefix"] + new_val.replace("\r\n", " ").replace("\n", " ") + rec["suffix"]
            hits += 1
    return "\n".join(lines), hits


def extract_generic_loc(
    target_dir: str,
    out_json_path: Optional[str] = None,
    exclude_names: Optional[Iterable[str]] = None,
    log_cb: Optional[Callable[[str], None]] = None,
) -> GenericLocExtractResult:
    insp = inspect_generic_loc_dir(target_dir, exclude_names=exclude_names)
    if not insp.supported:
        raise RuntimeError(insp.summary)

    excludes = _normalize_excludes(exclude_names)
    files, counts = _scan_supported_files(insp.source_root, excludes)

    extracted: Dict[str, str] = {}
    all_speakers: Dict[str, str] = {}
    file_entries: List[Dict[str, Any]] = []
    warnings: List[str] = list(insp.warnings)

    for full in files:
        rel = os.path.relpath(full, insp.source_root).replace("\\", "/")
        ext = os.path.splitext(rel.lower())[1]
        try:
            text, encoding, newline = _read_file_preserving_meta(full)
            recs: List[Dict[str, Any]] = []
            if ext == ".json":
                recs = _extract_from_json(text)
            elif ext in (".csv", ".tsv"):
                recs = _extract_from_csv(text, "\t" if ext == ".tsv" else ",")
            elif ext in (".po", ".pot"):
                recs = _extract_from_po(text)
            elif ext in (".ini", ".cfg", ".lang", ".properties"):
                recs = _extract_from_ini(text)
            elif ext in (".xml", ".resx"):
                recs = _extract_from_xml(text, ext == ".resx")
            elif ext in (".yaml", ".yml"):
                recs = _extract_from_yaml(text)
            elif ext in SUPPORTED_SCRIPT_EXTS:
                recs, spk = _extract_from_script(text, ext)
                for k, v in spk.items():
                    all_speakers.setdefault(k, v)
            if recs:
                for r in recs:
                    extracted.setdefault(r["text"], r["text"])
                file_entries.append({
                    "rel": rel,
                    "ext": ext,
                    "encoding": encoding,
                    "newline": newline,
                    "records": recs,
                })
        except Exception as exc:
            msg = f"跳过解析异常文件 {rel}: {exc}"
            warnings.append(msg)
            if log_cb:
                log_cb(f"[通用明文:WARN] {msg}")

    if not out_json_path:
        os.makedirs(INPUT_DIR, exist_ok=True)
        raw_stem = os.path.basename(insp.game_root.rstrip("\\/")) or "generic_game"
        safe_stem = re.sub(r'[\\/:*?"<>|]+', "_", raw_stem).strip(" ._") or "generic_game"
        import hashlib
        safe_stem += "_" + hashlib.sha256(os.path.normcase(os.path.realpath(insp.source_root)).encode()).hexdigest()[:12]
        out_json_path = os.path.join(INPUT_DIR, f"{safe_stem}_generic_extracted.json")
    abs_out = os.path.abspath(out_json_path)
    os.makedirs(os.path.dirname(abs_out) or ".", exist_ok=True)

    with open(abs_out, "w", encoding="utf-8") as f:
        json.dump(extracted, f, ensure_ascii=False, indent=2)

    loc_map_path = abs_out + ".loc_map.json"
    with open(loc_map_path, "w", encoding="utf-8") as mf:
        json.dump(
            {
                "version": 1,
                "game_root": insp.game_root,
                "source_root": insp.source_root,
                "files": file_entries,
            },
            mf,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    speakers_path: Optional[str] = None
    if all_speakers:
        speakers_path = abs_out + ".speakers.json"
        with open(speakers_path, "w", encoding="utf-8") as sf:
            json.dump(all_speakers, sf, ensure_ascii=False, indent=2)

    rec_total = sum(len(fe["records"]) for fe in file_entries)
    if log_cb:
        log_cb(
            f"[通用明文提取] 完成：{len(files)} 个文件，提取 {len(extracted):,} 条去重文本（{rec_total:,} 处位置） -> {abs_out}"
        )
    return GenericLocExtractResult(
        source_root=insp.source_root,
        game_root=insp.game_root,
        out_json_path=abs_out,
        loc_map_path=loc_map_path,
        speakers_path=speakers_path,
        files_scanned=len(files),
        extracted_count=len(extracted),
        record_count=rec_total,
        format_counts=counts,
        warnings=warnings,
    )


def _apply_records_to_text(
    text: str,
    ext: str,
    records: Sequence[Dict[str, Any]],
    trans: Dict[str, str],
    lang_code: str,
) -> Tuple[str, int]:
    if ext == ".json":
        return _apply_to_json(text, records, trans)
    if ext in (".csv", ".tsv"):
        return _apply_to_csv(text, "\t" if ext == ".tsv" else ",", records, trans, lang_code)
    if ext in (".po", ".pot"):
        return _apply_to_po(text, records, trans)
    if ext in (".ini", ".cfg", ".lang", ".properties"):
        return _apply_to_ini(text, records, trans)
    if ext in (".xml", ".resx"):
        return _apply_to_xml(text, records, trans)
    if ext in (".yaml", ".yml"):
        return _apply_to_yaml(text, records, trans)
    if ext in SUPPORTED_SCRIPT_EXTS:
        return _apply_to_script(text, records, trans)
    return text, 0


def _update_manifest_bytes(raw: bytes, lang_code: str, lang_name: str) -> Optional[bytes]:
    try:
        obj = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(obj, dict):
            return None
        changed = False
        if "language" in obj:
            obj["language"] = lang_code
            changed = True
        if "name" in obj:
            obj["name"] = lang_name
            changed = True
        if not changed:
            return None
        return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except Exception:
        return None


def rebuild_generic_loc(
    zh_json_path: str,
    loc_map_path: str,
    mode: str = "zip",
    out_path: Optional[str] = None,
    update_manifest_zh: bool = True,
    lang_code: str = "zh-Hans",
    lang_name: str = "简体中文",
    log_cb: Optional[Callable[[str], None]] = None,
    expected_root: Optional[str] = None,
) -> GenericLocRebuildResult:
    if mode not in ("zip", "dir", "inplace"):
        raise ValueError(f"不支持的回填模式: {mode}")
    with open(zh_json_path, "r", encoding="utf-8-sig") as jf:
        raw_dict = json.load(jf)
    if not isinstance(raw_dict, dict):
        raise ValueError("译文 JSON 顶层必须是 {原文: 译文} 字典。")
    changed = filter_changed_translations(raw_dict)
    if not changed:
        raise ValueError("译文 JSON 中没有可用的已翻译条目。")

    with open(loc_map_path, "r", encoding="utf-8-sig") as mf:
        loc_map = json.load(mf)
    source_root = os.path.abspath(str(loc_map.get("source_root") or ""))
    if not loc_map.get("source_root") or (expected_root is not None and
        os.path.normcase(os.path.realpath(expected_root)) != os.path.normcase(os.path.realpath(source_root))):
        raise ValueError("映射表与当前语言包目录不匹配，请重新提取。")
    root = os.path.normcase(os.path.realpath(source_root))
    if out_path:
        dest = os.path.normcase(os.path.realpath(out_path))
        if dest == root or dest.startswith(root + os.sep):
            raise ValueError("输出位置不能位于原语言包内")
    if not os.path.isdir(source_root):
        raise FileNotFoundError(f"原语言包源目录不存在: {source_root}")

    entry_by_rel: Dict[str, Dict[str, Any]] = {
        str(fe["rel"]).replace("\\", "/"): fe for fe in (loc_map.get("files") or [])
    }
    for rel in entry_by_rel:
        full = os.path.normcase(os.path.realpath(os.path.join(source_root,rel)))
        if not full.startswith(root + os.sep):
            raise ValueError("映射表中的文件超出源目录")
    if expected_root and not any(r.get("text") in changed for fe in entry_by_rel.values() for r in fe.get("records",[])):
        raise ValueError("译文与映射表没有匹配条目")

    stem = os.path.basename(zh_json_path)
    for suf in (".zh.json", ".json"):
        if stem.lower().endswith(suf):
            stem = stem[: -len(suf)]
            break
    safe_stem = re.sub(r'[\\/:*?"<>|]+', "_", stem).strip(" ._") or "generic_zh"

    files_modified = 0
    files_copied = 0
    strings_applied = 0
    manifest_updated = False
    warnings: List[str] = []

    if mode == "inplace":
        backups: List[Tuple[str, str]] = []
        manifest_path = os.path.join(source_root, "zh_patch_manifest.json")
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    old_mf = json.load(mf)
                backups = [tuple(x) for x in (old_mf.get("backups") or []) if isinstance(x, (list, tuple)) and len(x) == 2]  # type: ignore[misc]
            except Exception:
                pass
        existing_dsts = {os.path.normcase(b[1]) for b in backups}
        for rel, fe in entry_by_rel.items():
            full = os.path.join(source_root, *rel.split("/"))
            if not os.path.isfile(full):
                warnings.append(f"原文件不存在，已跳过: {rel}")
                continue
            bak = full + ".zh_bak"
            src_read = bak if os.path.isfile(bak) else full
            text, enc, nl = _read_file_preserving_meta(src_read)
            new_text, hits = _apply_records_to_text(text, fe["ext"], fe["records"], changed, lang_code)
            if hits > 0:
                if not os.path.isfile(bak):
                    shutil.copy2(full, bak)
                _write_file_preserving_meta(full, new_text, enc, nl)
                rel_dst = os.path.relpath(full, source_root)
                rel_bak = os.path.relpath(bak, source_root)
                if os.path.normcase(rel_dst) not in existing_dsts:
                    backups.append((rel_bak, rel_dst))
                    existing_dsts.add(os.path.normcase(rel_dst))
                files_modified += 1
                strings_applied += hits
        if update_manifest_zh:
            mf_src = os.path.join(source_root, "manifest.json")
            if os.path.isfile(mf_src):
                bak = mf_src + ".zh_bak"
                read_p = bak if os.path.isfile(bak) else mf_src
                with open(read_p, "rb") as f:
                    upd = _update_manifest_bytes(f.read(), lang_code, lang_name)
                if upd is not None:
                    if not os.path.isfile(bak):
                        shutil.copy2(mf_src, bak)
                    with open(mf_src, "wb") as wf:
                        wf.write(upd)
                    rel_dst = "manifest.json"
                    if os.path.normcase(rel_dst) not in existing_dsts:
                        backups.append(("manifest.json.zh_bak", rel_dst))
                    manifest_updated = True
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump({"engine": "generic_loc", "backups": backups}, mf, ensure_ascii=False, indent=2)
        if log_cb:
            log_cb(f"[通用明文回填:inplace] 已无损覆写 {files_modified} 个文件（{strings_applied:,} 处），可一键还原备份。")
        return GenericLocRebuildResult(
            mode="inplace",
            output_path=source_root,
            files_modified=files_modified,
            files_copied=0,
            strings_applied=strings_applied,
            manifest_updated=manifest_updated,
            warnings=warnings,
        )

    if not out_path:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        out_path = os.path.join(OUTPUT_DIR, f"{safe_stem}_{lang_code}.zip" if mode == "zip" else f"{safe_stem}_{lang_code}")
    abs_out = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(abs_out) or ".", exist_ok=True)

    zf: Optional[zipfile.ZipFile] = zipfile.ZipFile(abs_out, "w", compression=zipfile.ZIP_DEFLATED) if mode == "zip" else None
    try:
        for cur, dir_names, file_names in os.walk(source_root):
            dir_names[:] = [d for d in sorted(dir_names) if d.lower() not in _SKIP_DIRS]
            for fn in sorted(file_names):
                low = fn.lower()
                if low.endswith(".zh_bak") or low == "zh_patch_manifest.json":
                    continue
                full = os.path.join(cur, fn)
                rel = os.path.relpath(full, source_root).replace("\\", "/")
                payload: Optional[bytes] = None
                if rel in entry_by_rel:
                    fe = entry_by_rel[rel]
                    text, enc, nl = _read_file_preserving_meta(full)
                    new_text, hits = _apply_records_to_text(text, fe["ext"], fe["records"], changed, lang_code)
                    if hits > 0:
                        out_t = new_text.replace("\r\n", "\n").replace("\r", "\n")
                        if nl == "\r\n":
                            out_t = out_t.replace("\n", "\r\n")
                        payload = out_t.encode(enc)
                        files_modified += 1
                        strings_applied += hits
                elif update_manifest_zh and rel.lower() == "manifest.json":
                    with open(full, "rb") as rf:
                        upd = _update_manifest_bytes(rf.read(), lang_code, lang_name)
                    if upd is not None:
                        payload = upd
                        manifest_updated = True
                if payload is None:
                    with open(full, "rb") as rf:
                        payload = rf.read()
                if zf is not None:
                    zf.writestr(rel, payload)
                else:
                    dst = os.path.join(abs_out, *rel.split("/"))
                    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
                    with open(dst, "wb") as wf:
                        wf.write(payload)
                files_copied += 1
    finally:
        if zf is not None:
            zf.close()

    if log_cb:
        log_cb(
            f"[通用明文回填:{mode}] 输出 {abs_out}（共 {files_copied} 个文件，汉化修改 {files_modified} 个 / {strings_applied:,} 处）"
        )
    return GenericLocRebuildResult(
        mode=mode,
        output_path=abs_out,
        files_modified=files_modified,
        files_copied=files_copied,
        strings_applied=strings_applied,
        manifest_updated=manifest_updated,
        warnings=warnings,
    )


def restore_generic_loc_inplace(target_dir: str) -> str:
    insp = inspect_generic_loc_dir(target_dir)
    cands = [os.path.abspath(target_dir)]
    if insp.source_root and os.path.abspath(insp.source_root) not in cands:
        cands.append(os.path.abspath(insp.source_root))

    manifest_path = ""
    root_dir = ""
    for c in cands:
        mp = os.path.join(c, "zh_patch_manifest.json")
        if os.path.isfile(mp):
            try:
                with open(mp, "r", encoding="utf-8") as mf:
                    obj = json.load(mf)
                if obj.get("engine") == "generic_loc":
                    manifest_path = mp
                    root_dir = c
                    break
            except Exception:
                continue
    if not manifest_path:
        raise FileNotFoundError("未找到通用明文原地覆写清单 zh_patch_manifest.json。")

    with open(manifest_path, "r", encoding="utf-8") as mf:
        obj = json.load(mf)
    restored = 0
    root_real = os.path.realpath(root_dir)
    for pair in obj.get("backups") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        bak_abs = os.path.realpath(os.path.join(root_dir, str(pair[0])))
        dst_abs = os.path.realpath(os.path.join(root_dir, str(pair[1])))
        if os.path.commonpath([root_real, bak_abs]) != root_real or os.path.commonpath([root_real, dst_abs]) != root_real:
            continue
        if os.path.isfile(bak_abs):
            os.replace(bak_abs, dst_abs)
            restored += 1
    os.remove(manifest_path)
    return f"已还原 {restored} 个通用明文原始文件并移除清单。"


def main() -> None:
    ap = argparse.ArgumentParser(description="通用明文 / 多语言包提取与无损回填工具（Phase 1）")
    ap.add_argument("--inspect", default=None, help="探测游戏或语言包目录")
    ap.add_argument("--extract", default=None, help="提取明文原文到 JSON + loc_map")
    ap.add_argument("--out", default=None, help="输出路径")
    ap.add_argument("--rebuild-json", default=None, help="已翻译 .zh.json 路径")
    ap.add_argument("--loc-map", default=None, help="对应的 .loc_map.json 路径")
    ap.add_argument("--mode", choices=("zip", "dir", "inplace"), default="zip")
    ap.add_argument("--restore", default=None, help="还原原地覆写备份")
    args = ap.parse_args()

    if args.inspect:
        r = inspect_generic_loc_dir(args.inspect)
        print(r.summary)
        for w in r.warnings:
            print("[WARN]", w)
        return
    if args.extract:
        r = extract_generic_loc(args.extract, out_json_path=args.out)
        print(f"[OK] {r.out_json_path} ({r.extracted_count:,} 条) | map={r.loc_map_path}")
        return
    if args.rebuild_json and args.loc_map:
        r = rebuild_generic_loc(args.rebuild_json, args.loc_map, mode=args.mode, out_path=args.out)
        print(f"[OK] [{r.mode}] {r.output_path} (修改 {r.files_modified} 文件 / {r.strings_applied:,} 处)")
        return
    if args.restore:
        print("[OK]", restore_generic_loc_inplace(args.restore))
        return
    ap.print_help()


if __name__ == "__main__":
    main()
