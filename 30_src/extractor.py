# -*- coding: utf-8 -*-
"""游戏原文提取器（纯 Python 标准库，零重依赖；输出兼容 MTool ManualTransFile.json 格式）。

支持引擎：
1. RPG Maker MV / MZ（www/data/*.json 或 data/*.json）
2. Ren'Py（标准 RPA-2.0/3.0/3.2 归档只读解包 + 安全无执行 .rpyc AST 读取 + 明文 .rpy 扫描，自动跳过 tl/ 多语包）
3. TyranoBuilder / TyranoScript（data/scenario/*.ks）
4. Twine / SugarCube（入口 HTML 或独立 .html 内 <tw-passagedata>）
5. Kirikiri / KAG（UTF-16/Shift-JIS/UTF-8 .ks 剧本，配合 .xp3 / Startup.tjs / Config.tjs 识别）
6. RPG Maker XP / VX / VX Ace（纯 Python 无执行 Ruby Marshal 4.8 解析 Data/*.rxdata / *.rvdata / *.rvdata2）
7. Wolf RPG Editor（已解包 Data/BasicData 与 MapData 的 JSON / WolfTrans dump / .dat / .mps）
8. Unity（BepInEx + XUnity.AutoTranslator 文本词典与 StreamingAssets 明文多语文件）

输出标准 {原文: 原文} JSON（兼容 MTool 译文格式），并可选输出 <stem>.meta.json 侧车说话人信息供上下文增强模式使用。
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
    engine: str                 # rpgm_mv_mz / renpy / tyrano / twine / kirikiri / rpgm_ruby / wolf / unity
    game_name: str
    out_json_path: str
    extracted_count: int
    files_scanned: int
    warnings: List[str] = field(default_factory=list)
    meta_json_path: str | None = None


# ============================================================================
# 通用字符串收集与清洗
# ============================================================================
class _OrderedTextCollector:
    def __init__(self):
        self.items: Dict[str, str] = {}
        self.speakers: Dict[str, str] = {}

    def add(self, text: Any, speaker: str | None = None):
        if not isinstance(text, str):
            return
        s = text.replace("\r\n", "\n").replace("\r", "\n")
        if not s.strip():
            return
        if is_code_or_non_text(s):
            return
        if s not in self.items:
            self.items[s] = s
        if speaker and isinstance(speaker, str):
            sp = speaker.strip()
            if sp and s not in self.speakers:
                self.speakers[s] = sp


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
    cur_speaker: str | None = None
    for cmd in cmd_list:
        if not isinstance(cmd, dict):
            continue
        code = cmd.get("code")
        params = cmd.get("parameters") or []
        if not isinstance(params, list):
            continue
        if code == 101:
            if len(params) >= 5 and isinstance(params[4], str) and params[4].strip():
                cur_speaker = params[4].strip()
                col.add(params[4])
            else:
                cur_speaker = None
        elif code == 401 and len(params) >= 1 and isinstance(params[0], str):
            # 对话正文行（附带当前 101 说话人侧车元数据）
            col.add(params[0], speaker=cur_speaker)
        elif code == 102 and len(params) >= 1 and isinstance(params[0], list):
            # 选项列表
            cur_speaker = None
            for choice in params[0]:
                if isinstance(choice, str):
                    col.add(choice)
        elif code == 405 and len(params) >= 1 and isinstance(params[0], str):
            # 滚动文字
            col.add(params[0])
        elif code in (320, 324, 325) and len(params) >= 2 and isinstance(params[1], str):
            # 修改角色名 / 昵称 / 简介
            col.add(params[1])
        else:
            cur_speaker = None


def extract_rpgm_mv_mz(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
    speakers_out: Dict[str, str] | None = None,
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
    if speakers_out is not None:
        speakers_out.update(col.speakers)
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


class _StubDict(dict):
    """安全空壳字典：承接 Ren'Py 8 RevertableDict 等 dict 子类。"""

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.update(state)


class _StubList(list):
    """安全空壳列表：承接 Ren'Py 8 RevertableList 等 list 子类。"""

    def __setstate__(self, state):
        pass


class _StubSet(set):
    """安全空壳集合：承接 Ren'Py 8 RevertableSet 等 set 子类。"""

    def __setstate__(self, state):
        pass


class _StubStr(str):
    """安全空壳字符串：承接 Ren'Py PyExpr 等 str 子类。"""

    def __new__(cls, s: Any = "", *args, **kwargs):
        return super().__new__(cls, s if isinstance(s, str) else "")

    def __setstate__(self, state):
        pass


class _SafeRenpyUnpickler(pickle.Unpickler):
    """严格白名单 Unpickler：绝不执行任意 Python 代码，仅安全还原数据结构与 AST 属性（兼容 Ren'Py 6/7/8）。"""

    SAFE_BUILTINS = {
        "list": list,
        "dict": dict,
        "tuple": tuple,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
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
        if module == "collections" and name == "defaultdict":
            return collections.defaultdict
        if module == "collections" and name == "deque":
            return collections.deque
        if module == "renpy.revertable":
            if name == "RevertableDict":
                return _StubDict
            if name == "RevertableList":
                return _StubList
            if name == "RevertableSet":
                return _StubSet
            if name == "RevertableObject":
                return _StubObj
        if name == "PyExpr":
            return _StubStr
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

            if cls_name in ("Say", "TranslateSay"):
                who = d.get("who")
                spk_name = None
                if isinstance(who, str):
                    if len(who) >= 2 and who[0] in ('"', "'") and who[-1] == who[0]:
                        spk_name = _unescape_py_str(who[1:-1])
                        col.add(spk_name)
                    elif who.strip():
                        spk_name = who.strip()
                what = d.get("what")
                if isinstance(what, str):
                    col.add(what, speaker=spk_name)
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
    r'^\s*(?:(?:[A-Za-z_]\w*(?:\s+[A-Za-z0-9_@\-]+){0,8}|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')\s+)?'
    r'(?P<q>"|\')(?P<body>(?:\\.|(?!(?P=q))[^\\])+)(?P=q)'
    r'(?:\s+(?:with\s+[A-Za-z_][\w.()]*|nointeract|id\s+[A-Za-z_]\w*|\([^)]*\)))*(?:\s+#.*)?$'
)
_RPY_TRIPLE_SAY_RE = re.compile(
    r'^\s*(?:(?:[A-Za-z_]\w*(?:\s+[A-Za-z0-9_@\-]+){0,8}|"(?:\\.|[^"\\])*")\s+)?'
    r'(?P<q>"""|\'\'\')(?P<body>.*?)(?P=q)'
    r'(?:\s+(?:with\s+[A-Za-z_][\w.()]*|nointeract|id\s+[A-Za-z_]\w*|\([^)]*\)))*(?:\s+#.*)?$',
    re.M | re.S,
)
_RPY_MENU_CHOICE_RE = re.compile(r'^\s*(?P<q>"|\')(?P<body>(?:\\.|(?!(?P=q))[^\\])+)(?P=q)\s*(?:if\s+[^:]+)?:\s*(?:#.*)?$')
_RPY_UI_TEXT_RE = re.compile(r'^\s*(?:text|textbutton|label|tooltip)\s+(?P<q>"|\')(?P<body>(?:\\.|(?!(?P=q))[^\\])+)(?P=q)')


def _extract_rpy_source(text: str, col: _OrderedTextCollector):
    """扫描明文 .rpy 脚本中的对白（含双引号/单引号/三引号多行）、菜单选项、Character 名称与界面文案。"""
    # 先抽取三引号多行对白，并从后续逐行扫描中剔除避免首尾行重复拆碎
    def _collect_triple(m: re.Match[str]) -> str:
        line_head = m.group(0).lstrip().split()[0] if m.group(0).strip() else ""
        if line_head in ("#", "define", "default", "init", "python", "def", "class", "return"):
            return m.group(0)
        body = _unescape_py_str(m.group("body")).strip("\r\n")
        if body.strip():
            col.add(body)
        return ""

    text = _RPY_TRIPLE_SAY_RE.sub(_collect_triple, text)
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
    speakers_out: Dict[str, str] | None = None,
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
    if speakers_out is not None:
        speakers_out.update(col.speakers)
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
    # 也支持根目录下的独立单文件 Twine HTML（如 MyStory.html）
    try:
        for fn in sorted(os.listdir(game_dir)):
            if fn.lower().endswith((".html", ".htm")):
                p = os.path.join(game_dir, fn)
                if p not in cands:
                    cands.append(p)
    except OSError:
        pass
    for p in cands:
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    head = f.read(131072)
                    low = head.lower()
                    if "<tw-storydata" in low or "<tw-passagedata" in low:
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
# 5. Kirikiri / KAG（.ks 剧本提取：自动适配 UTF-16LE / Shift-JIS / UTF-8）
# ============================================================================
_KAG_TAG_RE = re.compile(r"\[[^\]]*\]")
_KAG_ATTR_TEXT_RE = re.compile(r'\b(?:text|caption|title)\s*=\s*"([^"]+)"', re.I)
_KAG_SPEAKER_RE = re.compile(r"^【([^】]{1,32})】\s*(.*)$")


def _read_text_auto_encoding(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16-le", errors="replace").lstrip("\ufeff")
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16-be", errors="replace").lstrip("\ufeff")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    # 无 BOM UTF-16LE 启发式检测
    if len(raw) >= 8 and raw[1::2][:64].count(0) > 20:
        try:
            return raw.decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "cp932", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _find_kirikiri_ks_dir(game_dir: str) -> str | None:
    """识别 Kirikiri/KAG 目录（与 TyranoBuilder 严格区分：必须有 Kirikiri 特征且无 tyrano/ 或 package.json）。"""
    if os.path.isdir(os.path.join(game_dir, "tyrano")) or os.path.isfile(os.path.join(game_dir, "package.json")):
        return None
    try:
        top_entries = os.listdir(game_dir)
    except OSError:
        return None
    low_set = {e.lower() for e in top_entries}
    has_krkr_marker = (
        any(e.endswith(".xp3") for e in low_set)
        or "startup.tjs" in low_set
        or "config.tjs" in low_set
        or any(e.startswith("krkr") and e.endswith(".exe") for e in low_set)
        or os.path.isfile(os.path.join(game_dir, "data", "system", "Config.tjs"))
        or os.path.isfile(os.path.join(game_dir, "data", "startup.tjs"))
    )
    for rel in ("data/scenario", "scenario", "patch", "data"):
        cand = os.path.join(game_dir, rel)
        if not os.path.isdir(cand):
            continue
        has_ks = False
        for _, _, files in os.walk(cand):
            if any(fn.lower().endswith(".ks") for fn in files):
                has_ks = True
                break
        if has_ks and (has_krkr_marker or rel == "scenario"):
            return cand
    return None


def extract_kirikiri(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
    speakers_out: Dict[str, str] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    ks_dir = _find_kirikiri_ks_dir(game_dir)
    if not ks_dir:
        raise RuntimeError("未找到已解包的 Kirikiri .ks 剧本目录（若仅有 .xp3 归档，请先解包或导入 MTool JSON）。")
    col = _OrderedTextCollector()
    warnings: List[str] = []
    scanned = 0

    for root, _, files in os.walk(ks_dir):
        for fn in sorted(files):
            if not fn.lower().endswith(".ks"):
                continue
            scanned += 1
            full = os.path.join(root, fn)
            try:
                text = _read_text_auto_encoding(full)
                cur_speaker: str | None = None
                for raw_line in text.splitlines():
                    s = raw_line.strip()
                    if not s or s.startswith(";") or s.startswith("*"):
                        continue
                    for m in _KAG_ATTR_TEXT_RE.finditer(s):
                        col.add(m.group(1))
                    if s.startswith("@"):
                        # @nm / @name 等说话人指令
                        mn = re.search(r'\bname\s*=\s*"?([^"\s]+)"?', s, re.I)
                        if mn and re.match(r"^@(?:nm|name|chara_text|speaker)\b", s, re.I):
                            cur_speaker = mn.group(1).strip()
                            col.add(cur_speaker)
                        continue
                    clean = _KAG_TAG_RE.sub("", s).strip()
                    if not clean:
                        continue
                    ms = _KAG_SPEAKER_RE.match(clean)
                    if ms:
                        cur_speaker = ms.group(1).strip()
                        col.add(cur_speaker)
                        rest = ms.group(2).strip()
                        if rest:
                            col.add(rest, speaker=cur_speaker)
                    else:
                        col.add(clean, speaker=cur_speaker)
            except Exception as e:
                warnings.append(f"读取 {fn} 失败: {e}")

    if log_cb:
        log_cb(f"[提取:Kirikiri] 扫描 {scanned} 个 .ks 剧本，共提取 {len(col.items):,} 条原文。")
    if speakers_out is not None:
        speakers_out.update(col.speakers)
    return col.items, scanned, warnings


# ============================================================================
# 6. RPG Maker XP / VX / VX Ace（纯 Python 安全无执行 Ruby Marshal 4.8 解析）
# ============================================================================
class _RubyObj:
    __slots__ = ("cls", "ivars")

    def __init__(self, cls: str, ivars: Dict[str, Any] | None = None):
        self.cls = cls
        self.ivars: Dict[str, Any] = ivars or {}


class _RubyUserDef:
    __slots__ = ("cls", "data")

    def __init__(self, cls: str, data: bytes):
        self.cls = cls
        self.data = data


class _RubyMarshalReader:
    """安全无执行的 Ruby Marshal 4.8 读取器，用于只读提取 .rxdata / .rvdata / .rvdata2 文本。"""

    def __init__(self, blob: bytes):
        self.buf = memoryview(blob)
        self.pos = 0
        self.symbols: List[str] = []
        self.objects: List[Any] = []

    def _read(self, n: int) -> bytes:
        if self.pos + n > len(self.buf):
            raise EOFError("Ruby Marshal 数据意外截断")
        out = bytes(self.buf[self.pos : self.pos + n])
        self.pos += n
        return out

    def _byte(self) -> int:
        if self.pos >= len(self.buf):
            raise EOFError("Ruby Marshal 数据意外截断")
        b = self.buf[self.pos]
        self.pos += 1
        return b

    def _sbyte(self) -> int:
        b = self._byte()
        return b - 256 if b >= 128 else b

    def _read_long(self) -> int:
        c = self._sbyte()
        if c == 0:
            return 0
        if c > 0:
            if 4 < c < 128:
                return c - 5
            x = 0
            for i in range(c):
                x |= self._byte() << (8 * i)
            return x
        if -129 < c < -4:
            return c + 5
        n = -c
        x = -1
        for i in range(n):
            x &= ~(0xFF << (8 * i))
            x |= self._byte() << (8 * i)
        return x

    def _decode_bytes(self, raw: bytes, ivars: Dict[str, Any]) -> str:
        enc_val = ivars.get("encoding")
        if isinstance(enc_val, bytes):
            enc_name = enc_val.decode("ascii", errors="ignore").lower()
            if "shift" in enc_name or "31j" in enc_name or "cp932" in enc_name:
                return raw.decode("cp932", errors="replace")
            if "gb" in enc_name:
                return raw.decode("gb18030", errors="replace")
            if "utf-8" in enc_name or "utf8" in enc_name:
                return raw.decode("utf-8", errors="replace")
        e_flag = ivars.get("E")
        if e_flag is True:
            return raw.decode("utf-8", errors="replace")
        for enc in ("utf-8", "cp932"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")

    def load(self) -> Any:
        major = self._byte()
        minor = self._byte()
        if (major, minor) != (4, 8):
            raise ValueError(f"不支持的 Ruby Marshal 版本: {major}.{minor}")
        return self._read_val()

    def _read_val(self) -> Any:
        t = chr(self._byte())
        if t == "0":
            return None
        if t == "T":
            return True
        if t == "F":
            return False
        if t == "i":
            return self._read_long()
        if t == ":":
            n = self._read_long()
            sym = self._read(n).decode("utf-8", errors="replace")
            self.symbols.append(sym)
            return sym
        if t == ";":
            idx = self._read_long()
            return self.symbols[idx] if 0 <= idx < len(self.symbols) else ""
        if t == "@":
            idx = self._read_long()
            return self.objects[idx] if 0 <= idx < len(self.objects) else None
        if t == '"':
            n = self._read_long()
            raw = self._read(n)
            self.objects.append(raw)
            return raw
        if t == "I":
            obj_idx = len(self.objects)
            inner = self._read_val()
            n_iv = self._read_long()
            ivars: Dict[str, Any] = {}
            for _ in range(n_iv):
                k = self._read_val()
                v = self._read_val()
                ivars[str(k)] = v
            if isinstance(inner, bytes):
                decoded = self._decode_bytes(inner, ivars)
                if 0 <= obj_idx < len(self.objects):
                    self.objects[obj_idx] = decoded
                return decoded
            if isinstance(inner, _RubyObj):
                inner.ivars.update(ivars)
            return inner
        if t == "[":
            arr: List[Any] = []
            self.objects.append(arr)
            n = self._read_long()
            for _ in range(n):
                arr.append(self._read_val())
            return arr
        if t in ("{", "}"):
            d: Dict[Any, Any] = {}
            self.objects.append(d)
            n = self._read_long()
            for _ in range(n):
                k = self._read_val()
                v = self._read_val()
                try:
                    d[k] = v
                except TypeError:
                    pass
            if t == "}":
                self._read_val()  # default value
            return d
        if t == "o":
            obj = _RubyObj("")
            self.objects.append(obj)
            cls = str(self._read_val())
            obj.cls = cls
            n = self._read_long()
            for _ in range(n):
                k = str(self._read_val())
                v = self._read_val()
                obj.ivars[k] = v
            return obj
        if t == "S":
            obj = _RubyObj("")
            self.objects.append(obj)
            obj.cls = str(self._read_val())
            n = self._read_long()
            for _ in range(n):
                k = str(self._read_val())
                v = self._read_val()
                obj.ivars[k] = v
            return obj
        if t == "u":
            ud = _RubyUserDef("", b"")
            self.objects.append(ud)
            ud.cls = str(self._read_val())
            n = self._read_long()
            ud.data = self._read(n)
            return ud
        if t == "U":
            obj = _RubyObj("")
            self.objects.append(obj)
            obj.cls = str(self._read_val())
            obj.ivars["@marshal_data"] = self._read_val()
            return obj
        if t == "f":
            n = self._read_long()
            raw = self._read(n).decode("ascii", errors="ignore")
            try:
                val: Any = float(raw)
            except ValueError:
                val = raw
            self.objects.append(val)
            return val
        if t == "l":
            sign = chr(self._byte())
            words = self._read_long()
            raw = self._read(words * 2)
            val_int = int.from_bytes(raw, "little")
            if sign == "-":
                val_int = -val_int
            self.objects.append(val_int)
            return val_int
        if t == "/":
            n = self._read_long()
            pat = self._read(n)
            self._byte()  # regexp options
            self.objects.append(pat)
            return pat
        if t in ("c", "m", "M"):
            n = self._read_long()
            name = self._read(n).decode("utf-8", errors="replace")
            self.objects.append(name)
            return name
        if t in ("C", "e"):
            _cls = self._read_val()
            return self._read_val()
        raise ValueError(f"未知的 Ruby Marshal 类型标签: {t!r}")


def _ruby_str(val: Any) -> str | None:
    if isinstance(val, str):
        return val
    if isinstance(val, bytes):
        for enc in ("utf-8", "cp932"):
            try:
                return val.decode(enc)
            except UnicodeDecodeError:
                continue
        return val.decode("utf-8", errors="replace")
    return None


def _find_rpgm_ruby_data_dir(game_dir: str) -> Tuple[str, str] | None:
    """检测 RPG Maker XP (.rxdata) / VX (.rvdata) / VX Ace (.rvdata2) 的 Data 目录。"""
    for rel in ("Data", "data"):
        cand = os.path.join(game_dir, rel)
        if not os.path.isdir(cand):
            continue
        for ext_name in (".rvdata2", ".rvdata", ".rxdata"):
            if os.path.isfile(os.path.join(cand, "System" + ext_name)):
                return (cand, ext_name)
    return None


_RUBY_SAFE_IVARS = {
    "@name", "@description", "@nickname", "@profile", "@display_name",
    "@message1", "@message2", "@message3", "@message4",
    "@game_title", "@currency_unit", "@title",
}
_RUBY_SAFE_LIST_IVARS = {
    "@elements", "@skill_types", "@weapon_types", "@armor_types",
    "@basic", "@params", "@etypes", "@commands",
}


def _extract_ruby_rpgm_obj(root: Any, col: _OrderedTextCollector):
    visited: Set[int] = set()
    stack: List[Any] = [root]

    while stack:
        cur = stack.pop()
        if cur is None or isinstance(cur, (bool, int, float, str, bytes, _RubyUserDef)):
            continue
        oid = id(cur)
        if oid in visited:
            continue
        visited.add(oid)

        if isinstance(cur, list):
            for x in reversed(cur):
                stack.append(x)
        elif isinstance(cur, dict):
            for v in cur.values():
                stack.append(v)
        elif isinstance(cur, _RubyObj):
            cls_low = cur.cls.lower()
            iv = cur.ivars
            if cls_low.endswith("::eventcommand") or ("@code" in iv and "@parameters" in iv):
                code = iv.get("@code")
                params = iv.get("@parameters") or []
                if isinstance(params, list):
                    if code in (401, 405) and len(params) >= 1:
                        s = _ruby_str(params[0])
                        if s:
                            col.add(s)
                    elif code == 102 and len(params) >= 1 and isinstance(params[0], list):
                        for ch in params[0]:
                            s = _ruby_str(ch)
                            if s:
                                col.add(s)
                    elif code in (320, 324, 325) and len(params) >= 2:
                        s = _ruby_str(params[1])
                        if s:
                            col.add(s)
                continue

            # 严禁触碰 @note 与 @scripts（防止泄漏插件备注或 Ruby 脚本代码）
            for k, v in iv.items():
                if k in ("@note", "@scripts", "@switches", "@variables"):
                    continue
                if k in _RUBY_SAFE_IVARS:
                    s = _ruby_str(v)
                    if s:
                        col.add(s)
                elif k in _RUBY_SAFE_LIST_IVARS and isinstance(v, list):
                    for item in v:
                        s = _ruby_str(item)
                        if s:
                            col.add(s)
                elif k == "@terms" and isinstance(v, _RubyObj):
                    for tk, tv in v.ivars.items():
                        if isinstance(tv, list):
                            for item in tv:
                                s = _ruby_str(item)
                                if s:
                                    col.add(s)
                        else:
                            s = _ruby_str(tv)
                            if s:
                                col.add(s)
                elif isinstance(v, (list, dict, _RubyObj)):
                    stack.append(v)


def extract_rpgm_ruby(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    found = _find_rpgm_ruby_data_dir(game_dir)
    if not found:
        raise RuntimeError("未找到 RPG Maker XP/VX/VX Ace 的 Data/System.(rxdata|rvdata|rvdata2)")
    data_dir, ext_name = found
    col = _OrderedTextCollector()
    warnings: List[str] = []
    scanned = 0

    if log_cb:
        log_cb(f"[提取:RPG Maker Ruby ({ext_name})] 扫描数据目录: {data_dir}")

    skip_names = {"scripts" + ext_name, "tilesets" + ext_name, "animations" + ext_name}
    for fn in sorted(os.listdir(data_dir)):
        low = fn.lower()
        if not low.endswith(ext_name) or low in skip_names:
            continue
        full = os.path.join(data_dir, fn)
        if not os.path.isfile(full):
            continue
        scanned += 1
        try:
            with open(full, "rb") as f:
                blob = f.read()
            obj = _RubyMarshalReader(blob).load()
            _extract_ruby_rpgm_obj(obj, col)
        except Exception as e:
            warnings.append(f"解析 {fn} 失败: {e}")

    if log_cb:
        log_cb(f"[提取:RPG Maker Ruby] 扫描 {scanned} 个 {ext_name} 文件，共提取 {len(col.items):,} 条纯净原文。")
    return col.items, scanned, warnings


# ============================================================================
# 7. Wolf RPG Editor（已解包 Data JSON / WolfTrans dump / .dat & .mps 安全扫描）
# ============================================================================
_WOLF_HUMAN_TEXT_RE = re.compile(r"(?:[A-Za-z]{3,}(?:\s+[A-Za-z0-9'.,!?-]+){1,}|[\u3040-\u30ff\u4e00-\u9fff]{2,})")


def _find_wolf_root(game_dir: str) -> str | None:
    data_dir = os.path.join(game_dir, "Data")
    if os.path.isdir(os.path.join(data_dir, "BasicData")):
        return game_dir
    if os.path.isdir(data_dir):
        try:
            if any(fn.lower().endswith(".wolf") for fn in os.listdir(data_dir)):
                return game_dir
        except OSError:
            pass
    if os.path.isdir(os.path.join(game_dir, "dump")):
        if os.path.isdir(os.path.join(game_dir, "dump", "db")) or os.path.isdir(os.path.join(game_dir, "dump", "mps")):
            return game_dir
    return None


def _scan_wolf_binary_strings(blob: bytes, col: _OrderedTextCollector):
    """安全扫描 Wolf RPG 未加密 .dat/.mps 中的 4 字节长度前缀 CP932/UTF-8 文本。"""
    n = len(blob)
    i = 0
    while i + 5 < n:
        slen = struct.unpack_from("<I", blob, i)[0]
        if 3 <= slen <= 600 and i + 4 + slen <= n and blob[i + 4 + slen - 1] == 0:
            raw = blob[i + 4 : i + 4 + slen - 1]
            if b"\x00" not in raw and not any(b < 9 or (14 <= b < 32) for b in raw):
                decoded = None
                for enc in ("utf-8", "cp932"):
                    try:
                        decoded = raw.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
                if decoded and _WOLF_HUMAN_TEXT_RE.search(decoded):
                    col.add(decoded)
                    i += 4 + slen
                    continue
        i += 1


def extract_wolf(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    if not _find_wolf_root(game_dir):
        raise RuntimeError("未找到 Wolf RPG Editor 数据目录（Data/BasicData 或 dump/）")
    col = _OrderedTextCollector()
    warnings: List[str] = []
    scanned = 0

    # 1) WolfTrans dump 目录或 JSON 导出
    for sub in ("dump", "Data/BasicData", "Data/MapData"):
        d = os.path.join(game_dir, sub)
        if not os.path.isdir(d):
            continue
        for root, _, files in os.walk(d):
            for fn in sorted(files):
                low = fn.lower()
                full = os.path.join(root, fn)
                if low.endswith(".json"):
                    scanned += 1
                    try:
                        with open(full, "r", encoding="utf-8-sig") as f:
                            obj = json.load(f)
                        _walk_rpgm_terms(obj, col)
                    except Exception as e:
                        warnings.append(f"读取 {fn} 失败: {e}")
                elif low.endswith(".txt") and sub == "dump":
                    scanned += 1
                    try:
                        txt = _read_text_auto_encoding(full)
                        for line in txt.splitlines():
                            s = line.strip()
                            if s and not s.startswith(("#", ";", "//", "---")):
                                col.add(s)
                    except Exception as e:
                        warnings.append(f"读取 {fn} 失败: {e}")
                elif low.endswith((".dat", ".mps")):
                    scanned += 1
                    try:
                        with open(full, "rb") as f:
                            _scan_wolf_binary_strings(f.read(), col)
                    except Exception as e:
                        warnings.append(f"扫描 {fn} 失败: {e}")

    if not col.items:
        data_dir = os.path.join(game_dir, "Data")
        if os.path.isdir(data_dir) and any(fn.lower().endswith(".wolf") for fn in os.listdir(data_dir)):
            warnings.append("检测到加密封包 Data/*.wolf，请先使用 WolfDec 解包或导入 MTool 导出的 JSON。")

    if log_cb:
        log_cb(f"[提取:Wolf RPG] 扫描 {scanned} 个数据文件，共提取 {len(col.items):,} 条原文。")
    return col.items, scanned, warnings


# ============================================================================
# 8. Unity（纯 Python 原生二进制提取：.bundle / data.unity3d / .assets / Mono / IL2CPP / BepInEx）
# ============================================================================
def _find_unity_root(game_dir: str) -> str | None:
    if os.path.isdir(os.path.join(game_dir, "BepInEx")):
        return game_dir
    if os.path.isfile(os.path.join(game_dir, "UnityPlayer.dll")):
        return game_dir
    try:
        for fn in os.listdir(game_dir):
            if fn.endswith("_Data") and os.path.isdir(os.path.join(game_dir, fn)):
                sub = os.path.join(game_dir, fn)
                if (
                    os.path.isdir(os.path.join(sub, "Managed"))
                    or os.path.isdir(os.path.join(sub, "il2cpp_data"))
                    or os.path.isfile(os.path.join(sub, "globalgamemanagers"))
                    or os.path.isfile(os.path.join(sub, "data.unity3d"))
                ):
                    return game_dir
    except OSError:
        pass
    return None


def extract_unity(
    game_dir: str,
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[Dict[str, str], int, List[str]]:
    if not _find_unity_root(game_dir):
        raise RuntimeError("未识别为 Unity 游戏目录（缺少 *_Data/ 或 BepInEx/）")

    from .unity_extractor import extract_unity_native

    col = _OrderedTextCollector()
    scanned, warnings = extract_unity_native(game_dir, col.add, log_cb=log_cb)

    if not col.items:
        warnings.append(
            "未能从 Unity 二进制资产中提取到可读文本（可能采用了自定义加密壳），可先安装 BepInEx + XUnity.AutoTranslator 或导入 MTool 导出的 JSON。"
        )

    if log_cb:
        log_cb(f"[提取:Unity] 扫描 {scanned} 个资产/归档/代码文件，共提取 {len(col.items):,} 条纯净原文。")
    return col.items, scanned, warnings


# ============================================================================
# 统一自动识别与导出入口（支持上下 2 层智能寻根与未解压压缩包提醒）
# ============================================================================
_ARCHIVE_EXTS = (".zip", ".rar", ".7z", ".tar", ".gz")
_NEST_PRIORITY_NAMES = ("data", "bin", "game", "www", "app")
_NEST_SKIP_NAMES = frozenset({
    "saves", "save", "cache", "logs", "log", "__pycache__", "bepinex", "dotnet",
    "streamingassets", "resources", "managed", "mono", "il2cpp_data", "plugins", "gi", "tl",
})


def _detect_extractable_engine_exact(game_dir: str) -> str | None:
    # 1) Ren'Py
    sub_game = os.path.join(game_dir, "game")
    if os.path.isdir(sub_game):
        try:
            if os.path.isdir(os.path.join(game_dir, "renpy")) or any(
                fn.lower().endswith((".rpa", ".rpyc", ".rpy")) for fn in os.listdir(sub_game)
            ):
                return "renpy"
        except OSError:
            pass
    if os.path.basename(game_dir).lower() == "game" and os.path.isdir(os.path.join(os.path.dirname(game_dir), "renpy")):
        return "renpy"

    # 2) RPG Maker MV / MZ
    if _find_rpgm_data_dir(game_dir):
        return "rpgm_mv_mz"

    # 3) RPG Maker XP / VX / VX Ace (Ruby Marshal)
    if _find_rpgm_ruby_data_dir(game_dir):
        return "rpgm_ruby"

    # 4) Kirikiri / KAG（优先于 Tyrano 判断，因要求 Kirikiri 专属特征）
    if _find_kirikiri_ks_dir(game_dir):
        return "kirikiri"

    # 5) TyranoBuilder / TyranoScript
    if _find_tyrano_dir(game_dir):
        return "tyrano"

    # 6) Twine / SugarCube
    if _find_twine_html(game_dir):
        return "twine"

    # 7) Wolf RPG Editor
    if _find_wolf_root(game_dir):
        return "wolf"

    # 8) Unity
    if _find_unity_root(game_dir):
        return "unity"

    return None


def _iter_nearby_game_dirs(base_dir: str) -> List[str]:
    """生成用于智能寻根的候补目录：先查上 1 层（选太深时），再向下探测 1~2 层（外壳启动器/套娃解压目录）。"""
    base = os.path.abspath(base_dir)
    out: List[str] = []
    seen = {os.path.normcase(base)}

    def _add(p: str):
        ap = os.path.abspath(p)
        k = os.path.normcase(ap)
        if k not in seen and os.path.isdir(ap):
            seen.add(k)
            out.append(ap)

    # 1) 向上回溯 1 层（用户不小心点进了 *_Data / www / game / BepInEx / Data 子目录）
    bname = os.path.basename(base).lower()
    parent = os.path.dirname(base)
    if parent and parent != base and (
        bname.endswith("_data") or bname in ("www", "game", "bepinex", "data", "scenario", "managed")
    ):
        _add(parent)

    # 2) 向下 1 层：优先 Data/bin/game/www，其次同名套娃或少量直接子目录
    def _child_dirs(d: str) -> List[str]:
        try:
            subs = [
                os.path.join(d, fn)
                for fn in sorted(os.listdir(d))
                if os.path.isdir(os.path.join(d, fn))
                and not fn.startswith(".")
                and not fn.lower().endswith("_data")
                and fn.lower() not in _NEST_SKIP_NAMES
            ]
        except OSError:
            return []
        subs.sort(key=lambda p: (0 if os.path.basename(p).lower() in _NEST_PRIORITY_NAMES else 1, os.path.basename(p).lower()))
        return subs

    lvl1 = _child_dirs(base)
    for d1 in lvl1[:8]:
        _add(d1)
    # 3) 向下 2 层（仅当第 1 层是同名/单一套娃目录，或包含 Data/bin 子目录时）
    for d1 in lvl1[:4]:
        lvl2 = _child_dirs(d1)
        if len(lvl1) == 1 or os.path.basename(d1).lower() == bname:
            for d2 in lvl2[:6]:
                _add(d2)
        else:
            for d2 in lvl2:
                if os.path.basename(d2).lower() in _NEST_PRIORITY_NAMES:
                    _add(d2)
    return out


def _has_unextracted_archives(folder: str) -> List[str]:
    try:
        return [
            fn for fn in sorted(os.listdir(folder))
            if os.path.isfile(os.path.join(folder, fn)) and fn.lower().endswith(_ARCHIVE_EXTS)
        ]
    except OSError:
        return []


def resolve_extractable_game_dir(game_dir: str) -> Tuple[str, str]:
    """智能解析可提取原文的游戏根目录，返回 (engine, resolved_game_dir)。"""
    game_dir = os.path.abspath(game_dir)
    if not os.path.isdir(game_dir):
        raise FileNotFoundError(f"游戏目录不存在: {game_dir}")

    eng = _detect_extractable_engine_exact(game_dir)
    if eng:
        return eng, game_dir

    for cand in _iter_nearby_game_dirs(game_dir):
        eng = _detect_extractable_engine_exact(cand)
        if eng:
            return eng, cand

    archives = _has_unextracted_archives(game_dir)
    if archives:
        raise RuntimeError(
            f"目录中检测到未解压的压缩包（{', '.join(archives[:3])}），请先解压后再选择解压后的游戏根目录。"
        )

    raise RuntimeError(
        f"未识别到支持直接提取原文的游戏引擎: {game_dir}\n"
        "当前支持原生提取：Ren'Py、RPG Maker MV/MZ、RPG Maker XP/VX/VX Ace、Kirikiri、TyranoBuilder、Twine、Wolf RPG、Unity。\n"
        "若是其他加密打包游戏，可导入 MTool 导出的 ManualTransFile.json 进行翻译。"
    )


def detect_extractable_engine(game_dir: str) -> str:
    engine, _resolved = resolve_extractable_game_dir(game_dir)
    return engine


def extract_from_game_dir(
    game_dir: str,
    out_json_path: str | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> ExtractResult:
    orig_dir = os.path.abspath(game_dir)
    engine, game_dir = resolve_extractable_game_dir(orig_dir)
    if log_cb and os.path.normcase(game_dir) != os.path.normcase(orig_dir):
        log_cb(f"[自动寻根] 已自动定位实际游戏目录: {game_dir}")
    # 若实际目录是 Data/bin 等通用子目录，优先用外层游戏名命名输出 JSON（更直观且防张冠李戴）
    stem_dir = (
        os.path.dirname(game_dir)
        if os.path.basename(game_dir).lower() in ("data", "bin", "www", "game") and os.path.dirname(game_dir) != game_dir
        else game_dir
    )
    game_name = _safe_game_stem(stem_dir)
    speakers: Dict[str, str] = {}

    if engine == "renpy":
        items, scanned, warnings = extract_renpy(game_dir, log_cb=log_cb, speakers_out=speakers)
    elif engine == "rpgm_mv_mz":
        items, scanned, warnings = extract_rpgm_mv_mz(game_dir, log_cb=log_cb, speakers_out=speakers)
    elif engine == "rpgm_ruby":
        items, scanned, warnings = extract_rpgm_ruby(game_dir, log_cb=log_cb)
    elif engine == "kirikiri":
        items, scanned, warnings = extract_kirikiri(game_dir, log_cb=log_cb, speakers_out=speakers)
    elif engine == "tyrano":
        items, scanned, warnings = extract_tyrano(game_dir, log_cb=log_cb)
    elif engine == "twine":
        items, scanned, warnings = extract_twine(game_dir, log_cb=log_cb)
    elif engine == "wolf":
        items, scanned, warnings = extract_wolf(game_dir, log_cb=log_cb)
    elif engine == "unity":
        items, scanned, warnings = extract_unity(game_dir, log_cb=log_cb)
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

    meta_path: str | None = None
    if speakers:
        stem, _ = os.path.splitext(out_json_path)
        meta_path = stem + ".meta.json"
        with open(meta_path, "w", encoding="utf-8") as mf:
            json.dump({"engine": engine, "speakers": speakers}, mf, ensure_ascii=False, indent=2)

    return ExtractResult(
        engine=engine,
        game_name=game_name,
        out_json_path=out_json_path,
        extracted_count=len(items),
        files_scanned=scanned,
        warnings=warnings,
        meta_json_path=meta_path,
    )


def main():
    ap = argparse.ArgumentParser(
        description="原生游戏原文提取器（Ren'Py / RPGM MV&MZ / RPGM XP&VX&Ace / Kirikiri / Tyrano / Twine / Wolf / Unity）"
    )
    ap.add_argument("game_dir", help="游戏根目录路径")
    ap.add_argument("--out", default=None, help="输出 JSON 路径（默认 00_input/<游戏名>_extracted.json）")
    args = ap.parse_args()

    res = extract_from_game_dir(args.game_dir, out_json_path=args.out, log_cb=lambda m: print(m, flush=True))
    print(f"[OK] 引擎={res.engine} | 扫描={res.files_scanned} 文件 | 提取={res.extracted_count:,} 条 -> {res.out_json_path}")
    if res.meta_json_path:
        print(f"[OK] 侧车说话人元数据: {res.meta_json_path}")
    for w in res.warnings:
        print(f"[WARN] {w}")


if __name__ == "__main__":
    main()
