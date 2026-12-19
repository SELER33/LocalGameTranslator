# -*- coding: utf-8 -*-
"""游戏原文提取器（纯 Python 标准库，零重依赖；输出兼容 MTool ManualTransFile.json 格式）。

支持引擎：
1. RPG Maker MV / MZ（www/data/*.json 或 data/*.json）
2. Ren'Py（标准 RPA-2.0/3.0/3.2 归档只读解包 + 安全无执行 .rpyc AST 读取 + 明文 .rpy 扫描，自动跳过 tl/ 多语包）
3. TyranoBuilder / TyranoScript（data/scenario/*.ks）
4. Twine / SugarCube（入口 HTML 内 <tw-passagedata>）

输出标准 {原文: 原文} JSON（兼容 MTool 译文格式），可直接送入本地翻译器与无损补丁器。
"""
from __future__ import annotations

import argparse
import collections
import html
import io
import json
import os
import pickle
import re
import struct
import sys
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Set, Tuple

from .config import INPUT_DIR
from .detector import is_code_or_non_text


@dataclass
class ExtractResult:
    engine: str                 # rpgm_mv_mz / renpy / tyrano / twine
    game_name: str
    out_json_path: str
    extracted_count: int
    files_scanned: int
    warnings: List[str] = field(default_factory=list)


# ============================================================================
# 通用字符串收集与清洗
# ============================================================================
class _OrderedTextCollector:
    def __init__(self):
        self.items: Dict[str, str] = {}

    def add(self, text: Any):
        if not isinstance(text, str):
            return
        s = text.replace("\r\n", "\n").replace("\r", "\n")
        if not s.strip():
            return
        if is_code_or_non_text(s):
            return
        if s not in self.items:
            self.items[s] = s


def _safe_game_stem(game_dir: str) -> str:
    name = os.path.basename(os.path.normpath(os.path.abspath(game_dir)))
    if name.lower() in ("game", "www"):
        name = os.path.basename(os.path.dirname(os.path.normpath(os.path.abspath(game_dir))))
    safe = re.sub(r"[^\w\-]+", "_", name).strip("_")
    return safe or "game"


# ============================================================================
# 1. RPG Maker MV / MZ 原文提取
# ============================================================================
RPGM_DB_FILES = (
    "Actors.json",
    "Classes.json",
    "Skills.json",
    "Items.json",
    "Weapons.json",
    "Armors.json",
    "Enemies.json",
    "States.json",
    "System.json",
    "MapInfos.json",
)
RPGM_TEXT_FIELDS = (
    "name",
    "description",
    "nickname",
    "profile",
    "message1",
    "message2",
    "message3",
    "message4",
    "gameTitle",
    "currencyUnit",
)


def _find_rpgm_data_dir(game_dir: str) -> str | None:
    for rel in ("www/data", "data"):
        cand = os.path.join(game_dir, rel)
        if os.path.isfile(os.path.join(cand, "System.json")):
            return cand
    return None


def _walk_rpgm_terms(obj: Any, col: _OrderedTextCollector):
    if isinstance(obj, str):
        col.add(obj)
    elif isinstance(obj, list):
        for x in obj:
            _walk_rpgm_terms(x, col)
    elif isinstance(obj, dict):
        for v in obj.values():
            _walk_rpgm_terms(v, col)


def _extract_rpgm_cmd_list(cmd_list: Any, col: _OrderedTextCollector):
    if not isinstance(cmd_list, list):
        return
    for cmd in cmd_list:
        if not isinstance(cmd, dict):
            continue
        code = cmd.get("code")
        params = cmd.get("parameters") or []
        if not isinstance(params, list):
            continue
        if code == 401 and len(params) >= 1 and isinstance(params[0], str):
            # 对话正文行（与 zh_patch_nwjs.js 的 Game_Message.prototype.add 逐行完全对齐）
            col.add(params[0])
        elif code == 101 and len(params) >= 5 and isinstance(params[4], str):
            # RPG Maker MZ 对话说话人名字
            col.add(params[4])
        elif code == 102 and len(params) >= 1 and isinstance(params[0], list):
            # 选项列表
            for choice in params[0]:
                if isinstance(choice, str):
                    col.add(choice)
        elif code == 405 and len(params) >= 1 and isinstance(params[0], str):
            # 滚动文字
            col.add(params[0])
        elif code in (320, 324, 325) and len(params) >= 2 and isinstance(params[1], str):
            # 修改角色名 / 昵称 / 简介
            col.add(params[1])


def extract_rpgm_mv_mz(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    data_dir = _find_rpgm_data_dir(game_dir)
    if not data_dir:
        raise RuntimeError("未找到 RPG Maker MV/MZ 的 data/System.json")

    col = _OrderedTextCollector()
    warnings: List[str] = []
    scanned = 0

    def emit(m: str):
        if log_cb:
            log_cb(m)

    emit(f"[提取:RPG Maker] 扫描数据目录: {data_dir}")

    # 1) 数据库文件
    for fn in RPGM_DB_FILES:
        p = os.path.join(data_dir, fn)
        if not os.path.isfile(p):
            continue
        scanned += 1
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                obj = json.load(f)
        except Exception as e:
            warnings.append(f"读取 {fn} 失败: {e}")
            continue

        if isinstance(obj, list):
            for rec in obj:
                if not isinstance(rec, dict):
                    continue
                for fld in RPGM_TEXT_FIELDS:
                    val = rec.get(fld)
                    if isinstance(val, str):
                        col.add(val)
        elif isinstance(obj, dict):
            for fld in RPGM_TEXT_FIELDS:
                val = obj.get(fld)
                if isinstance(val, str):
                    col.add(val)
            if "terms" in obj:
                _walk_rpgm_terms(obj["terms"], col)
            for list_key in ("armorTypes", "elements", "equipTypes", "skillTypes", "weaponTypes"):
                arr = obj.get(list_key)
                if isinstance(arr, list):
                    for s in arr:
                        if isinstance(s, str):
                            col.add(s)

    # 2) CommonEvents / Troops / Map*.json
    event_files = []
    for fn in sorted(os.listdir(data_dir)):
        low = fn.lower()
        if low in ("commonevents.json", "troops.json") or re.match(r"^map\d+\.json$", low):
            event_files.append(fn)

    for fn in event_files:
        p = os.path.join(data_dir, fn)
        scanned += 1
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                obj = json.load(f)
        except Exception as e:
            warnings.append(f"读取 {fn} 失败: {e}")
            continue

        if fn.lower() == "commonevents.json" and isinstance(obj, list):
            for ev in obj:
                if isinstance(ev, dict):
                    _extract_rpgm_cmd_list(ev.get("list"), col)
        elif fn.lower() == "troops.json" and isinstance(obj, list):
            for tr in obj:
                if isinstance(tr, dict):
                    for page in tr.get("pages") or []:
                        if isinstance(page, dict):
                            _extract_rpgm_cmd_list(page.get("list"), col)
        elif isinstance(obj, dict):
            # MapXXX.json
            if isinstance(obj.get("displayName"), str):
                col.add(obj["displayName"])
            events = obj.get("events") or []
            if isinstance(events, list):
                for ev in events:
                    if not isinstance(ev, dict):
                        continue
                    for page in ev.get("pages") or []:
                        if isinstance(page, dict):
                            _extract_rpgm_cmd_list(page.get("list"), col)

    emit(f"[提取:RPG Maker] 扫描 {scanned} 个数据文件，共提取 {len(col.items):,} 条原文。")
    return col.items, scanned, warnings


# ============================================================================
# 2. Ren'Py 原文提取（安全只读 RPA + 安全无执行 RPYC AST + RPY 源码）
# ============================================================================
class _StubObj:
    """安全空壳对象：用于在不执行任何游戏代码的前提下承接 .rpyc pickle AST 字段。"""

    def __init__(self, *args, **kwargs):
        self._args = args
        self._kwargs = kwargs

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        elif isinstance(state, tuple) and len(state) == 2:
            if isinstance(state[0], dict):
                self.__dict__.update(state[0])
            if isinstance(state[1], dict):
                self.__dict__.update(state[1])
        else:
            self._state = state


_STUB_CLASS_CACHE: Dict[Tuple[str, str], type] = {}


def _get_stub_class(module: str, name: str) -> type:
    key = (module, name)
    cls = _STUB_CLASS_CACHE.get(key)
    if cls is None:
        cls = type(name, (_StubObj,), {"_renpy_mod": module, "_renpy_cls": name})
        _STUB_CLASS_CACHE[key] = cls
    return cls


def _safe_codecs_encode(obj: Any, enc: str = "latin1") -> bytes:
    if isinstance(obj, bytes):
        return obj
    if isinstance(obj, str):
        return obj.encode(enc, errors="replace")
    return b""


class _SafeRenpyUnpickler(pickle.Unpickler):
    """严格白名单 Unpickler：绝不执行任意 Python 代码，仅安全还原数据结构与 AST 属性。"""

    SAFE_BUILTINS = {
        "set": set,
        "frozenset": frozenset,
        "slice": slice,
        "bytes": bytes,
        "bytearray": bytearray,
        "complex": complex,
        "object": _StubObj,
    }

    def find_class(self, module: str, name: str):
        if module in ("builtins", "__builtin__") and name in self.SAFE_BUILTINS:
            return self.SAFE_BUILTINS[name]
        if module == "collections" and name == "OrderedDict":
            return collections.OrderedDict
        if module == "_codecs" and name == "encode":
            return _safe_codecs_encode
        return _get_stub_class(module, name)


def _safe_unpickle(data: bytes) -> Any:
    return _SafeRenpyUnpickler(io.BytesIO(data), encoding="utf-8", errors="replace").load()


def _iter_rpa_scripts(rpa_path: str, warnings: List[str]) -> Iterable[Tuple[str, bytes]]:
    """只读遍历标准 RPA-2.0 / RPA-3.0 / RPA-3.2 归档中的 .rpy/.rpyc（跳过 tl/ 与音视频）。"""
    try:
        with open(rpa_path, "rb") as f:
            header = f.readline()
            if header.startswith(b"RPA-3.0 "):
                parts = header.split()
                offset = int(parts[1], 16)
                key = int(parts[2], 16)
            elif header.startswith(b"RPA-3.2 "):
                parts = header.split()
                offset = int(parts[1], 16)
                key = int(parts[3], 16)
            elif header.startswith(b"RPA-2.0 "):
                parts = header.split()
                offset = int(parts[1], 16)
                key = 0
            else:
                warnings.append(f"跳过非标准/加密归档 {os.path.basename(rpa_path)}（若缺失文本可导入 MTool 导出的 JSON）")
                return

            f.seek(offset)
            raw_index = zlib.decompress(f.read())
            index = _safe_unpickle(raw_index)
            if not isinstance(index, dict):
                warnings.append(f"无法解析归档索引 {os.path.basename(rpa_path)}")
                return

            for rel_path, entries in index.items():
                if isinstance(rel_path, bytes):
                    rel_path = rel_path.decode("utf-8", errors="replace")
                norm = rel_path.replace("\\", "/").lstrip("/")
                low = norm.lower()
                if not (low.endswith(".rpyc") or low.endswith(".rpy")):
                    continue
                if low.startswith("tl/") or "/tl/" in low or low.endswith("z_zh_patch.rpy") or low.endswith("z_zh_patch.rpyc"):
                    continue
                if not entries:
                    continue
                item = entries[0]
                if len(item) == 2:
                    e_off, e_len = item
                    prefix = b""
                else:
                    e_off, e_len, prefix = item[0], item[1], item[2]
                if isinstance(prefix, str):
                    prefix = prefix.encode("latin1", errors="replace")
                e_off ^= key
                e_len ^= key
                f.seek(e_off)
                blob = prefix + f.read(max(0, e_len - len(prefix)))
                yield norm, blob
    except Exception as e:
        warnings.append(f"读取归档 {os.path.basename(rpa_path)} 出错: {e}")


# 用于从 Python 表达式 / .rpy 源码安全抽取 UI/角色字符串字面量
_STR_LIT_RE = re.compile(r'(?P<q>"""|\'\'\'|"|\')(?P<body>(?:\\.|(?!\1).)*?)\1', re.S)
_TRANS_CALL_RE = re.compile(
    r'\b(?:_|__|Character|DynamicCharacter|Notify|Confirm|Tooltip|Text)\s*\(\s*(?P<q>"|\')(?P<body>(?:\\.|(?!\1).)*?)\1'
)
_SL_UI_NAMES = {"text", "textbutton", "label", "tooltip", "caption", "title"}


def _unescape_py_str(s: str) -> str:
    return (
        s.replace(r"\\", "\\")
        .replace(r"\n", "\n")
        .replace(r"\t", "\t")
        .replace(r'\"', '"')
        .replace(r"\'", "'")
    )


def _extract_from_py_expr_str(expr: str, col: _OrderedTextCollector, direct_literal_ok: bool = False):
    if not isinstance(expr, str) or not expr.strip():
        return
    t = expr.strip()
    # 如果整个表达式本身就是一个字符串字面量（常见于 SLDisplayable 的 text / textbutton 参数）
    if direct_literal_ok:
        m = _STR_LIT_RE.fullmatch(t)
        if m:
            col.add(_unescape_py_str(m.group("body")))
            return
    for m in _TRANS_CALL_RE.finditer(t):
        col.add(_unescape_py_str(m.group("body")))


def _extract_rpyc_ast(blob: bytes, col: _OrderedTextCollector):
    """解析单个 .rpyc 字节流，安全遍历 Ren'Py AST 抽取对白、选项、角色名与界面文案。"""
    chunks: List[bytes] = []
    if blob.startswith(b"RENPY RPC2"):
        pos = 10
        while pos + 12 <= len(blob):
            slot, start, length = struct.unpack("<III", blob[pos : pos + 12])
            pos += 12
            if slot == 0:
                break
            if slot in (1, 2) and start + length <= len(blob):
                chunks.append(blob[start : start + length])
                if slot == 1:
                    break
    else:
        chunks.append(blob)

    for ch in chunks:
        try:
            raw_pickle = zlib.decompress(ch)
            root = _safe_unpickle(raw_pickle)
        except Exception:
            continue

        visited: Set[int] = set()
        stack: List[Any] = [root]

        while stack:
            node = stack.pop()
            if node is None or isinstance(node, (int, float, bool, bytes)):
                continue
            if isinstance(node, str):
                continue
            nid = id(node)
            if nid in visited:
                continue
            visited.add(nid)

            if isinstance(node, (list, tuple, set, frozenset)):
                for item in node:
                    stack.append(item)
                continue
            if isinstance(node, dict):
                for v in node.values():
                    stack.append(v)
                continue

            cls_name = getattr(node, "_renpy_cls", "")
            mod_name = getattr(node, "_renpy_mod", "")
            d = getattr(node, "__dict__", None)
            if not isinstance(d, dict):
                continue

            if cls_name == "Say":
                what = d.get("what")
                if isinstance(what, str):
                    col.add(what)
                who = d.get("who")
                if isinstance(who, str) and len(who) >= 2 and who[0] in ('"', "'") and who[-1] == who[0]:
                    col.add(_unescape_py_str(who[1:-1]))
            elif cls_name == "Menu":
                items = d.get("items") or []
                if isinstance(items, (list, tuple)):
                    for it in items:
                        if isinstance(it, (list, tuple)) and len(it) >= 1 and isinstance(it[0], str):
                            col.add(it[0])
                        stack.append(it)
            elif cls_name == "TranslateString":
                old = d.get("old")
                if isinstance(old, str):
                    col.add(old)
            elif cls_name in ("Python", "EarlyPython", "Define", "Default"):
                code = d.get("code")
                if code is not None:
                    src = getattr(code, "__dict__", {}).get("source")
                    if isinstance(src, str):
                        _extract_from_py_expr_str(src, col, direct_literal_ok=False)
            elif mod_name.startswith("renpy.sl2") and cls_name in ("SLDisplayable", "SLScreen", "SLBlock", "SLIf", "SLFor", "SLUse"):
                # Screen Language UI 元素（text / textbutton / tooltip 等）
                disp_name = str(d.get("name") or "").lower()
                is_ui_text = disp_name in _SL_UI_NAMES
                pos_args = d.get("positional") or []
                if is_ui_text and isinstance(pos_args, (list, tuple)):
                    for pa in pos_args:
                        if isinstance(pa, str):
                            _extract_from_py_expr_str(pa, col, direct_literal_ok=True)
                kw_args = d.get("keyword") or []
                if isinstance(kw_args, (list, tuple)):
                    for pair in kw_args:
                        if isinstance(pair, (list, tuple)) and len(pair) == 2:
                            k_name, k_expr = str(pair[0]).lower(), pair[1]
                            if isinstance(k_expr, str):
                                _extract_from_py_expr_str(
                                    k_expr,
                                    col,
                                    direct_literal_ok=(k_name in ("tooltip", "caption", "alt", "text")),
                                )

            # 继续遍历子节点
            for v in d.values():
                if not isinstance(v, (str, int, float, bool, bytes)) and v is not None:
                    stack.append(v)


_RPY_SAY_RE = re.compile(
    r'^\s*(?:(?:[A-Za-z_]\w*(?:\s+[A-Za-z0-9_]+){0,3}|"(?:\\.|[^"\\])*")\s+)?(?P<q>")(?P<body>(?:\\.|[^"\\])+)"(?:\s+#.*)?$'
)
_RPY_MENU_CHOICE_RE = re.compile(r'^\s*"(?P<body>(?:\\.|[^"\\])+)"\s*(?:if\s+[^:]+)?:\s*(?:#.*)?$')
_RPY_UI_TEXT_RE = re.compile(r'^\s*(?:text|textbutton|label|tooltip)\s+"(?P<body>(?:\\.|[^"\\])+)"')


def _extract_rpy_source(text: str, col: _OrderedTextCollector):
    """扫描明文 .rpy 脚本中的对白、菜单选项、Character 名称与界面文案。"""
    in_menu = False
    menu_indent = -1
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if s.startswith("menu") and s.endswith(":"):
            in_menu = True
            menu_indent = indent
            continue
        if in_menu and indent <= menu_indent:
            in_menu = False

        # _(...) / Character(...) / Notify(...)
        _extract_from_py_expr_str(raw_line, col, direct_literal_ok=False)

        if in_menu:
            mc = _RPY_MENU_CHOICE_RE.match(raw_line)
            if mc:
                col.add(_unescape_py_str(mc.group("body")))
                continue

        mu = _RPY_UI_TEXT_RE.match(raw_line)
        if mu:
            col.add(_unescape_py_str(mu.group("body")))
            continue

        # 跳过明显的控制流与非文本语句
        first_tok = s.split()[0]
        if first_tok in (
            "define", "default", "init", "python", "screen", "style", "transform",
            "image", "scene", "show", "hide", "play", "stop", "queue", "voice",
            "label", "jump", "call", "return", "if", "elif", "else", "while", "for",
            "pass", "window", "pause", "with", "at", "as", "behind", "zorder",
            "key", "timer", "action", "hovered", "unhovered", "add", "use", "frame",
            "vbox", "hbox", "grid", "fixed", "viewport", "bar", "vbar", "hotspot",
            "imagebutton", "imagemap", "import", "from", "$",
        ):
            continue

        ms = _RPY_SAY_RE.match(raw_line)
        if ms:
            col.add(_unescape_py_str(ms.group("body")))


def extract_renpy(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    sub_game = os.path.join(game_dir, "game")
    target = sub_game if os.path.isdir(sub_game) else game_dir

    col = _OrderedTextCollector()
    warnings: List[str] = []
    scanned = 0

    def emit(m: str):
        if log_cb:
            log_cb(m)

    emit(f"[提取:Ren'Py] 扫描目录: {target}（自动跳过 tl/ 多语包与音视频）")

    # 1) 扫描散落 .rpyc / .rpy（跳过 tl/、cache/、saves/ 与本工具补丁）
    rpa_files: List[str] = []
    for root, dirs, files in os.walk(target):
        dirs[:] = [d for d in dirs if d.lower() not in ("tl", "cache", "saves", "__pycache__")]
        for fn in sorted(files):
            low = fn.lower()
            full = os.path.join(root, fn)
            if low.endswith(".rpa"):
                rpa_files.append(full)
            elif low in ("z_zh_patch.rpy", "z_zh_patch.rpyc"):
                continue
            elif low.endswith(".rpyc"):
                scanned += 1
                try:
                    with open(full, "rb") as f:
                        _extract_rpyc_ast(f.read(), col)
                except Exception as e:
                    warnings.append(f"解析 {fn} 失败: {e}")
            elif low.endswith(".rpy"):
                scanned += 1
                try:
                    with open(full, "r", encoding="utf-8-sig", errors="replace") as f:
                        _extract_rpy_source(f.read(), col)
                except Exception as e:
                    warnings.append(f"读取 {fn} 失败: {e}")

    # 2) 只读解析标准 .rpa 归档中的脚本
    for rpa in rpa_files:
        emit(f"  检查归档: {os.path.basename(rpa)}")
        for rel_name, blob in _iter_rpa_scripts(rpa, warnings):
            scanned += 1
            if rel_name.lower().endswith(".rpyc"):
                _extract_rpyc_ast(blob, col)
            else:
                _extract_rpy_source(blob.decode("utf-8", errors="replace"), col)

    emit(f"[提取:Ren'Py] 扫描 {scanned} 个脚本文件，共提取 {len(col.items):,} 条纯净原文。")
    return col.items, scanned, warnings


# ============================================================================
# 3. TyranoBuilder / TyranoScript（NW.js .ks 剧本提取）
# ============================================================================
_TYRANO_TAG_RE = re.compile(r"\[[^\]]*\]")
_TYRANO_TEXT_ATTR_RE = re.compile(r'\btext\s*=\s*"([^"]+)"')


def _find_tyrano_dir(game_dir: str) -> str | None:
    for rel in ("data/scenario", "www/data/scenario", "resources/app/data/scenario"):
        cand = os.path.join(game_dir, rel)
        if os.path.isdir(cand):
            return cand
    return None


def extract_tyrano(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    scen_dir = _find_tyrano_dir(game_dir)
    if not scen_dir:
        raise RuntimeError("未找到 Tyrano 的 data/scenario 目录")
    col = _OrderedTextCollector()
    warnings: List[str] = []
    scanned = 0

    for root, _, files in os.walk(scen_dir):
        for fn in sorted(files):
            if not fn.lower().endswith(".ks"):
                continue
            scanned += 1
            full = os.path.join(root, fn)
            try:
                with open(full, "r", encoding="utf-8-sig", errors="replace") as f:
                    for raw_line in f:
                        s = raw_line.strip()
                        if not s or s.startswith(";") or s.startswith("*"):
                            continue
                        for m in _TYRANO_TEXT_ATTR_RE.finditer(s):
                            col.add(m.group(1))
                        if s.startswith("@"):
                            continue
                        clean = _TYRANO_TAG_RE.sub("", s).strip()
                        if clean:
                            col.add(clean)
            except Exception as e:
                warnings.append(f"读取 {fn} 失败: {e}")

    if log_cb:
        log_cb(f"[提取:Tyrano] 扫描 {scanned} 个 .ks 剧本，共提取 {len(col.items):,} 条原文。")
    return col.items, scanned, warnings


# ============================================================================
# 4. Twine / SugarCube（NW.js HTML <tw-passagedata> 提取）
# ============================================================================
_TWINE_PASSAGE_RE = re.compile(
    r'<tw-passagedata\b(?P<attrs>[^>]*)>(?P<body>.*?)</tw-passagedata>',
    re.S | re.I,
)
_TWINE_MACRO_RE = re.compile(r"<<[^>]*>>")
_TWINE_LINK_RE = re.compile(r"\[\[([^\[\]|>]+)(?:\||->|<-)[^\[\]]+\]\]|\[\[([^\[\]]+)\]\]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _safe_join_within(base_dir: str, rel_path: str) -> str | None:
    if not rel_path or not isinstance(rel_path, str):
        return None
    cleaned = rel_path.strip()
    if not cleaned or os.path.isabs(cleaned) or re.match(r"^[A-Za-z]:", cleaned) or cleaned.startswith(("/", "\\")):
        return None
    base_real = os.path.realpath(base_dir)
    cand_real = os.path.realpath(os.path.join(base_real, cleaned))
    try:
        if os.path.commonpath([base_real, cand_real]) != base_real:
            return None
    except ValueError:
        return None
    return cand_real


def _find_twine_html(game_dir: str) -> str | None:
    cands = []
    pkg_path = os.path.join(game_dir, "package.json")
    if os.path.isfile(pkg_path):
        try:
            with open(pkg_path, "r", encoding="utf-8") as f:
                pkg = json.load(f)
            m = (pkg.get("main") or "").strip()
            if m:
                safe = _safe_join_within(game_dir, m)
                if safe:
                    cands.append(safe)
        except Exception:
            pass
    for rel in ("index.html", "www/index.html"):
        cands.append(os.path.join(game_dir, rel))
    for p in cands:
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    head = f.read(65536)
                    if "<tw-storydata" in head.lower() or "<tw-passagedata" in head.lower():
                        return p
            except Exception:
                pass
    return None


def extract_twine(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    html_path = _find_twine_html(game_dir)
    if not html_path:
        raise RuntimeError("未找到 Twine 入口 HTML")
    col = _OrderedTextCollector()
    warnings: List[str] = []

    with open(html_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    for m in _TWINE_PASSAGE_RE.finditer(content):
        attrs = m.group("attrs") or ""
        if re.search(r'tags="[^"]*(?:script|stylesheet|widget)[^"]*"', attrs, re.I):
            continue
        if re.search(r'name="(?:StoryInit|StoryMenu|StoryTitle|StoryAuthor)"', attrs):
            continue
        body = html.unescape(m.group("body"))
        # 先提取链接显示文字
        for lm in _TWINE_LINK_RE.finditer(body):
            txt = (lm.group(1) or lm.group(2) or "").strip()
            if txt:
                col.add(txt)
        body = _TWINE_LINK_RE.sub(lambda lm: (lm.group(1) or lm.group(2) or ""), body)
        body = _TWINE_MACRO_RE.sub("", body)
        body = _HTML_TAG_RE.sub("", body)
        for line in body.splitlines():
            line = line.strip()
            if line and not line.startswith("/*"):
                col.add(line)

    if log_cb:
        log_cb(f"[提取:Twine] 已从 {os.path.basename(html_path)} 提取 {len(col.items):,} 条原文。")
    return col.items, 1, warnings


# ============================================================================
# 统一自动识别与导出入口
# ============================================================================
def detect_extractable_engine(game_dir: str) -> str:
    game_dir = os.path.abspath(game_dir)
    if not os.path.isdir(game_dir):
        raise FileNotFoundError(f"游戏目录不存在: {game_dir}")

    # 1) Ren'Py
    sub_game = os.path.join(game_dir, "game")
    if os.path.isdir(sub_game):
        if os.path.isdir(os.path.join(game_dir, "renpy")) or any(
            fn.lower().endswith((".rpa", ".rpyc", ".rpy")) for fn in os.listdir(sub_game)
        ):
            return "renpy"
    if os.path.basename(game_dir).lower() == "game" and os.path.isdir(os.path.join(os.path.dirname(game_dir), "renpy")):
        return "renpy"

    # 2) RPG Maker MV / MZ
    if _find_rpgm_data_dir(game_dir):
        return "rpgm_mv_mz"

    # 3) TyranoBuilder / TyranoScript
    if _find_tyrano_dir(game_dir):
        return "tyrano"

    # 4) Twine / SugarCube
    if _find_twine_html(game_dir):
        return "twine"

    raise RuntimeError(
        f"未识别到支持直接提取原文的游戏引擎: {game_dir}\n"
        "当前支持原生提取：Ren'Py、RPG Maker MV/MZ、TyranoBuilder、Twine。\n"
        "若是 Unity / RPG Maker XP & VX Ace / 加密打包游戏，可导入 MTool 导出的 ManualTransFile.json 进行翻译。"
    )


def extract_from_game_dir(
    game_dir: str,
    out_json_path: str | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> ExtractResult:
    game_dir = os.path.abspath(game_dir)
    engine = detect_extractable_engine(game_dir)
    game_name = _safe_game_stem(game_dir)

    if engine == "renpy":
        items, scanned, warnings = extract_renpy(game_dir, log_cb=log_cb)
    elif engine == "rpgm_mv_mz":
        items, scanned, warnings = extract_rpgm_mv_mz(game_dir, log_cb=log_cb)
    elif engine == "tyrano":
        items, scanned, warnings = extract_tyrano(game_dir, log_cb=log_cb)
    elif engine == "twine":
        items, scanned, warnings = extract_twine(game_dir, log_cb=log_cb)
    else:
        raise RuntimeError(f"不支持的引擎: {engine}")

    if not items:
        raise RuntimeError(
            f"未能从 {game_dir} ({engine}) 提取到有效原文"
            + (f"（提示: {'; '.join(warnings[:3])}）" if warnings else "，可能是加密打包版本，建议导入 MTool 导出的 JSON 进行翻译。")
        )

    if out_json_path is None:
        os.makedirs(INPUT_DIR, exist_ok=True)
        out_json_path = os.path.join(INPUT_DIR, f"{game_name}_extracted.json")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(out_json_path)), exist_ok=True)

    tmp = out_json_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, out_json_path)

    return ExtractResult(
        engine=engine,
        game_name=game_name,
        out_json_path=out_json_path,
        extracted_count=len(items),
        files_scanned=scanned,
        warnings=warnings,
    )


def main():
    ap = argparse.ArgumentParser(description="原生游戏原文提取器（Ren'Py / RPG Maker MV&MZ / Tyrano / Twine，兼容 MTool JSON 格式）")
    ap.add_argument("game_dir", help="游戏根目录路径")
    ap.add_argument("--out", default=None, help="输出 JSON 路径（默认 00_input/<游戏名>_extracted.json）")
    args = ap.parse_args()

    res = extract_from_game_dir(args.game_dir, out_json_path=args.out, log_cb=lambda m: print(m, flush=True))
    print(f"[OK] 引擎={res.engine} | 扫描={res.files_scanned} 文件 | 提取={res.extracted_count:,} 条 -> {res.out_json_path}")
    for w in res.warnings:
        print(f"[WARN] {w}")


if __name__ == "__main__":
    main()
