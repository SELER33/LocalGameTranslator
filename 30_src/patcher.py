# -*- coding: utf-8 -*-
"""原生游戏汉化补丁生成与无损安装器（支持 Ren'Py 与 NW.js [RPG Maker MV/MZ + HTML5]）。"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from .cheat_box import (
    CHEAT_BOX_JS_FILENAME,
    LGT_CHEAT_BOX_JS,
    RENPY_CHEAT_BOX_FILENAME,
    RENPY_CHEAT_BOX_RPY,
    inject_cheat_box_into_html,
    strip_cheat_box_from_html,
)
from .config import LOGS_DIR, OUTPUT_DIR, ROOT
from .quality import strip_outer_style_tags

CUSTOM_FONT_DIR = os.path.join(ROOT, "20_env", "fonts")
SYSTEM_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\STXIHEI.TTF",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
]

PATCH_TAG_START = "<!-- ZH_PATCH_START -->"
PATCH_TAG_END = "<!-- ZH_PATCH_END -->"

# Ren'Py 无损运行时补丁模板（同时兼容 Ren'Py 7 [Python 2] 与 Ren'Py 8 [Python 3]）
RENPY_PATCH_RPY = r'''# -*- coding: utf-8 -*-
# 自动生成：Ren'Py 原生中文补丁（无损可逆，删掉本文件与 zh_patch.json 即还原）

init -999 python:
    import io
    import json
    import os
    import re

    _zh_patch_map = {}
    _zh_norm_map = {}
    _zh_patch_path = os.path.join(config.gamedir, "zh_patch.json")

    def _zh_norm_key(s):
        if "\n" not in s and "\r" not in s:
            return s.strip()
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
        return s.strip()

    _zh_raw_text = None
    if os.path.isfile(_zh_patch_path):
        try:
            with io.open(_zh_patch_path, "r", encoding="utf-8") as _f:
                _zh_raw_text = _f.read()
        except Exception:
            _zh_raw_text = None
    elif renpy.loadable("zh_patch.json"):
        try:
            with renpy.file("zh_patch.json") as _rf:
                _zh_raw_text = _rf.read().decode("utf-8")
        except Exception:
            _zh_raw_text = None

    if _zh_raw_text:
        try:
            _zh_patch_map = json.loads(_zh_raw_text)
            _zh_raw_text = None
            _zh_str_t = type(u"")
            for _k, _v in _zh_patch_map.items():
                if isinstance(_k, _zh_str_t) and isinstance(_v, _zh_str_t) and _v and _v != _k:
                    _nk = _zh_norm_key(_k)
                    if _nk and _nk != _k and _nk not in _zh_norm_map:
                        _zh_norm_map[_nk] = _v
        except Exception:
            _zh_raw_text = None
            _zh_patch_map = {}
            _zh_norm_map = {}

    _zh_outer_tag_re = re.compile(r"^((?:\{[^{}\n]+\})+)(.*?)((?:\{/[^{}\n]+\})+)$", re.S)
    _zh_inline_tag_re = re.compile(r"(\{[^{}\n]{1,96}\})")

    def _zh_lookup_direct(text):
        hit = _zh_patch_map.get(text)
        if hit is not None:
            return hit
        nk = _zh_norm_key(text)
        if nk:
            hit = _zh_norm_map.get(nk)
            if hit is not None:
                lead = text[:len(text) - len(text.lstrip())]
                trail = text[len(text.rstrip()):]
                return lead + hit + trail
        return None

    def _zh_lookup_single(text):
        if not text:
            return text
        hit = _zh_lookup_direct(text)
        if hit is not None:
            return hit
        # 处理外层格式标签包裹（如 {i}Hello{/i}）
        m = _zh_outer_tag_re.match(text)
        if m:
            inner = m.group(2)
            inner_hit = _zh_lookup_direct(inner)
            if inner_hit is not None:
                return m.group(1) + inner_hit + m.group(3)
        # 处理句内停顿/格式标签拆分（如 Hello!{w} How are you?）
        if "{" in text and "}" in text:
            segs = _zh_inline_tag_re.split(text)
            if len(segs) > 1:
                changed = False
                for _idx in range(0, len(segs), 2):
                    if segs[_idx].strip():
                        _sh = _zh_lookup_direct(segs[_idx])
                        if _sh is not None:
                            segs[_idx] = _sh
                            changed = True
                if changed:
                    return "".join(segs)
        return None

    _zh_font_scale = 1.0
    _zh_collect_missing = False
    _zh_missing_map = {}
    _zh_opts_path = os.path.join(config.gamedir, "zh_patch_opts.json")
    try:
        if os.path.isfile(_zh_opts_path):
            with io.open(_zh_opts_path, "r", encoding="utf-8") as _of:
                _opts_obj = json.load(_of)
            if isinstance(_opts_obj, dict):
                _fs_v = _opts_obj.get("font_scale", 1.0)
                if isinstance(_fs_v, (int, float)):
                    _zh_font_scale = max(0.70, min(1.15, float(_fs_v)))
                _zh_collect_missing = bool(_opts_obj.get("collect_missing", False))
    except Exception:
        pass
    _zh_dump_path = os.path.join(config.gamedir, "_untranslated_dump.json")

    def _zh_flush_missing():
        if not _zh_collect_missing or not _zh_missing_map or getattr(renpy, "android", False):
            return
        try:
            _tmp = _zh_dump_path + ".tmp"
            with io.open(_tmp, "w", encoding="utf-8") as _df:
                json.dump(_zh_missing_map, _df, ensure_ascii=False, indent=2)
            try:
                os.replace(_tmp, _zh_dump_path)
            except Exception:
                if os.path.isfile(_zh_dump_path):
                    os.remove(_zh_dump_path)
                os.rename(_tmp, _zh_dump_path)
        except Exception:
            pass

    if _zh_collect_missing and not getattr(renpy, "android", False):
        try:
            import atexit as _zh_atexit
            _zh_atexit.register(_zh_flush_missing)
        except Exception:
            pass

    def _zh_record_missing(s):
        if not _zh_collect_missing or not s or len(_zh_missing_map) >= 8000:
            return
        _st = s.strip()
        if not _st or len(_st) > 500 or _st in _zh_missing_map:
            return
        if _st.startswith(("http://", "https://", "file://", "/", "\\")):
            return
        _has_foreign = False
        for _ch in _st:
            _oc = ord(_ch)
            if (65 <= _oc <= 90) or (97 <= _oc <= 122) or (0x3040 <= _oc <= 0x30FF) or (0xAC00 <= _oc <= 0xD7AF):
                _has_foreign = True
                break
        if not _has_foreign:
            return
        _zh_missing_map[_st] = _st
        if len(_zh_missing_map) % 25 == 0:
            _zh_flush_missing()

    def _zh_translate_text(s):
        if not s or not _zh_patch_map:
            return s
        try:
            hit = _zh_lookup_single(s)
            if hit is not None:
                return hit
            if "\n" in s:
                parts = s.split("\n")
                changed = False
                out = []
                for p in parts:
                    ph = _zh_lookup_single(p)
                    if ph is not None:
                        out.append(ph)
                        changed = True
                    else:
                        out.append(p)
                if changed:
                    return "\n".join(out)
            if "[[" in s or "{{" in s:
                _candidates = [
                    (s.replace("[[", "[").replace("{{", "{"), False),
                ]
                if "]]" in s or "}}" in s:
                    _candidates.append(
                        (
                            s.replace("[[", "[").replace("]]", "]").replace("{{", "{").replace("}}", "}"),
                            True,
                        )
                    )
                for _unesc, _dbl_close in _candidates:
                    _uh = _zh_lookup_single(_unesc)
                    if _uh is not None:
                        _res = _uh.replace("[", "[[").replace("{", "{{")
                        if _dbl_close:
                            _res = _res.replace("]", "]]").replace("}", "}}")
                        return _res
                    if "\n" in _unesc:
                        _uparts = _unesc.split("\n")
                        _uchg = False
                        _uout = []
                        for _up in _uparts:
                            _uph = _zh_lookup_single(_up)
                            if _uph is not None:
                                _uout.append(_uph)
                                _uchg = True
                            else:
                                _uout.append(_up)
                        if _uchg:
                            _res = "\n".join(_uout).replace("[", "[[").replace("{", "{{")
                            if _dbl_close:
                                _res = _res.replace("]", "]]").replace("}", "}}")
                            return _res
            _zh_record_missing(s)
        except Exception:
            pass
        return s

    # 仅在 init -999 加载词典与查询函数；挂钩延后到 init 999 防止被游戏自身 init 覆盖


init 999 python:
    _zh_orig_replace_text = getattr(config, "replace_text", None)

    def _zh_replace_text_hook(s):
        if _zh_orig_replace_text is not None:
            try:
                s = _zh_orig_replace_text(s)
            except Exception:
                pass
        return _zh_translate_text(s)

    config.replace_text = _zh_replace_text_hook

    _zh_orig_say_filter = getattr(config, "say_menu_text_filter", None)

    def _zh_say_menu_filter_hook(s):
        if _zh_orig_say_filter is not None:
            try:
                s = _zh_orig_say_filter(s)
            except Exception:
                pass
        return _zh_translate_text(s)

    config.say_menu_text_filter = _zh_say_menu_filter_hook

    # 安全翻译 store 中的用户数据容器（两遍扫描：先保护所有字典 Key，再原地替换非 Key 字符串值）
    _zh_skip_roots = set([
        "renpy", "config", "gui", "style", "persistent", "preferences",
        "build", "achievement", "layout", "theme", "ui", "store",
        "sys", "os", "io", "json", "re", "math", "random", "collections",
        "builtins", "__builtins__",
    ])
    _zh_str_type = type(u"")
    _zh_store_obj = getattr(renpy, "store", None)
    _zh_store_dict = getattr(_zh_store_obj, "__dict__", None)
    if not isinstance(_zh_store_dict, dict):
        _zh_store_dict = globals()

    if _zh_patch_map:
        try:
            _zh_skip_ids = set([id(_zh_patch_map), id(_zh_norm_map), id(_zh_missing_map)])
            _zh_protected_keys = set()
            _zh_visited_k = set()

            def _zh_collect_keys(obj, depth):
                if depth > 12 or not isinstance(obj, (dict, list, tuple)):
                    return
                _oid = id(obj)
                if _oid in _zh_skip_ids or _oid in _zh_visited_k:
                    return
                _zh_visited_k.add(_oid)
                if isinstance(obj, dict):
                    for _dk, _dv in list(obj.items()):
                        if isinstance(_dk, _zh_str_type):
                            _zh_protected_keys.add(_dk)
                        if isinstance(_dv, (dict, list, tuple)):
                            _zh_collect_keys(_dv, depth + 1)
                else:
                    for _item in obj:
                        if isinstance(_item, (dict, list, tuple)):
                            _zh_collect_keys(_item, depth + 1)

            for _sname, _sval in list(_zh_store_dict.items()):
                if not isinstance(_sname, _zh_str_type) or _sname.startswith("_") or _sname in _zh_skip_roots:
                    continue
                if isinstance(_sval, (dict, list, tuple)):
                    _zh_collect_keys(_sval, 0)

            _zh_visited_v = set()

            def _zh_patch_tuple(tup, depth):
                if depth > 12:
                    return tup
                _changed = False
                _buf = []
                for _item in tup:
                    if isinstance(_item, _zh_str_type):
                        if _item not in _zh_protected_keys:
                            _hit = _zh_lookup_direct(_item)
                            if _hit is not None:
                                _buf.append(_hit)
                                _changed = True
                                continue
                        _buf.append(_item)
                    elif isinstance(_item, tuple):
                        _nt = _zh_patch_tuple(_item, depth + 1)
                        if _nt is not _item:
                            _changed = True
                        _buf.append(_nt)
                    elif isinstance(_item, (dict, list)):
                        _zh_patch_container(_item, depth + 1)
                        _buf.append(_item)
                    else:
                        _buf.append(_item)
                return tuple(_buf) if _changed else tup

            def _zh_patch_container(obj, depth):
                if depth > 12 or not isinstance(obj, (dict, list)):
                    return
                _oid = id(obj)
                if _oid in _zh_skip_ids or _oid in _zh_visited_v:
                    return
                _zh_visited_v.add(_oid)
                if isinstance(obj, dict):
                    for _dk, _dv in list(obj.items()):
                        if isinstance(_dv, _zh_str_type):
                            if _dv not in _zh_protected_keys:
                                _hit = _zh_lookup_direct(_dv)
                                if _hit is not None:
                                    obj[_dk] = _hit
                        elif isinstance(_dv, tuple):
                            _nt = _zh_patch_tuple(_dv, depth + 1)
                            if _nt is not _dv:
                                obj[_dk] = _nt
                        elif isinstance(_dv, (dict, list)):
                            _zh_patch_container(_dv, depth + 1)
                else:
                    for _idx in range(len(obj)):
                        _lv = obj[_idx]
                        if isinstance(_lv, _zh_str_type):
                            if _lv not in _zh_protected_keys:
                                _hit = _zh_lookup_direct(_lv)
                                if _hit is not None:
                                    obj[_idx] = _hit
                        elif isinstance(_lv, tuple):
                            _nt = _zh_patch_tuple(_lv, depth + 1)
                            if _nt is not _lv:
                                obj[_idx] = _nt
                        elif isinstance(_lv, (dict, list)):
                            _zh_patch_container(_lv, depth + 1)

            for _sname, _sval in list(_zh_store_dict.items()):
                if not isinstance(_sname, _zh_str_type) or _sname.startswith("_") or _sname in _zh_skip_roots:
                    continue
                if isinstance(_sval, tuple):
                    _nt = _zh_patch_tuple(_sval, 0)
                    if _nt is not _sval:
                        _zh_store_dict[_sname] = _nt
                elif isinstance(_sval, (dict, list)):
                    _zh_patch_container(_sval, 0)
        except Exception:
            pass

    # 字体策略：PC 端优先使用补丁内置黑体（fonts/zh_font.ttf）；Android APK 改用设备系统默认中文字体（零外挂字库）
    def _zh_pick_android_system_font():
        try:
            import xml.etree.ElementTree as _ET
        except Exception:
            _ET = None
        _font_dirs = ("/system/fonts", "/product/fonts", "/system_ext/fonts")

        def _find_font_file(fn):
            if not fn:
                return None
            if os.path.isfile(fn):
                return fn
            for _d in _font_dirs:
                _cand = os.path.join(_d, fn)
                if os.path.isfile(_cand):
                    return _cand
            return None

        if _ET is not None:
            for _xml_p in ("/system/etc/fonts.xml", "/product/etc/fonts.xml", "/system/etc/fallback_fonts.xml"):
                if not os.path.isfile(_xml_p):
                    continue
                try:
                    _root = _ET.parse(_xml_p).getroot()
                    for _fam in _root.findall(".//family"):
                        _lang = (_fam.attrib.get("lang") or "").lower()
                        if "zh-hans" in _lang or _lang.startswith("zh"):
                            for _fe in _fam.findall("font"):
                                _wt = _fe.attrib.get("weight", "400")
                                _st = _fe.attrib.get("style", "normal")
                                if _wt in ("400", "") and _st in ("normal", ""):
                                    _hit = _find_font_file((_fe.text or "").strip())
                                    if _hit:
                                        return _hit
                            for _fe in _fam.findall("font"):
                                _hit = _find_font_file((_fe.text or "").strip())
                                if _hit:
                                    return _hit
                except Exception:
                    pass

        for _fn in (
            "NotoSansCJK-Regular.ttc",
            "NotoSansSC-Regular.otf",
            "DroidSansFallback.ttf",
            "MiSans-Regular.ttf",
            "HarmonyOS_Sans_SC_Regular.ttf",
            "SysSans-Hans-Regular.ttf",
            "Roboto-Regular.ttf",
        ):
            _hit = _find_font_file(_fn)
            if _hit:
                return _hit
        return None

    _zh_font = None
    if renpy.loadable("fonts/zh_font.ttf"):
        _zh_font = "fonts/zh_font.ttf"
    elif getattr(renpy, "android", False):
        _sys_font_path = _zh_pick_android_system_font()
        if _sys_font_path:
            _sys_font_dir = os.path.dirname(_sys_font_path)
            try:
                if _sys_font_dir not in config.searchpath:
                    config.searchpath.append(_sys_font_dir)
                _zh_font = os.path.basename(_sys_font_path)
            except Exception:
                _zh_font = _sys_font_path

    if _zh_font:
        _ZhFontGroup = None
        try:
            from renpy.text.font import FontGroup as _ZhFontGroup
        except Exception:
            _ZhFontGroup = None
        _zh_effective_font = _zh_font
        if _ZhFontGroup is not None:
            try:
                if renpy.loadable("fonts/NotoEmoji.ttf"):
                    _fg = _ZhFontGroup()
                    _fg.add("fonts/NotoEmoji.ttf", 0x1F000, 0x1FAFF)
                    _fg.add(_zh_font, None, None)
                    _zh_effective_font = _fg
            except Exception:
                _zh_effective_font = _zh_font
        try:
            gui.text_font = _zh_effective_font
            gui.name_text_font = _zh_effective_font
            gui.interface_text_font = _zh_effective_font
            gui.button_text_font = _zh_effective_font
            gui.choice_button_text_font = _zh_effective_font
            gui.system_font = _zh_effective_font
        except Exception:
            pass
        for _st_name in (
            "default", "say_dialogue", "say_label", "say_thought",
            "choice_button_text", "button_text", "label_text",
            "notify_text", "confirm_prompt_text",
            "quick_button_text", "navigation_button_text",
        ):
            try:
                _st = getattr(style, _st_name, None)
                if _st is not None:
                    _st.font = _zh_effective_font
            except Exception:
                pass
        try:
            for _fname, _fval in list(_zh_store_dict.items()):
                if not isinstance(_fname, _zh_str_type) or _fname.startswith("_") or _fname in _zh_skip_roots:
                    continue
                if _ZhFontGroup is not None and isinstance(_fval, _ZhFontGroup):
                    _zh_store_dict[_fname] = _zh_effective_font
                elif isinstance(_fval, _zh_str_type):
                    _flow = _fval.strip().lower()
                    if _flow.endswith((".ttf", ".otf", ".ttc")) and "zh_font" not in _flow and "emoji" not in _flow:
                        _zh_store_dict[_fname] = _zh_effective_font
        except Exception:
            pass
    if abs(_zh_font_scale - 1.0) > 0.005:
        for _st_name in ("default", "say_dialogue", "choice_button_text", "button_text"):
            try:
                _st = getattr(style, _st_name, None)
                _cur_sz = getattr(_st, "size", None) if _st is not None else None
                if isinstance(_cur_sz, (int, float)) and _cur_sz > 0:
                    _st.size = max(12, int(round(_cur_sz * _zh_font_scale)))
            except Exception:
                pass
'''

# NW.js 通用无损运行时补丁模板（覆盖 RPG Maker MV/MZ + YEP 等插件兼容 + 通用 HTML5 / DOM / Canvas / PixiJS）
NWJS_PATCH_JS = r'''/* 自动生成：NW.js 通用中文补丁（支持 RPG Maker MV/MZ 含插件兼容、转义符分段、多行合并匹配，及 HTML5/DOM/Canvas/PixiJS） */
(function () {
  "use strict";
  if (window.__ZH_PATCH_LOADED__) return;
  window.__ZH_PATCH_LOADED__ = true;

  var zhMap = Object.create(null);
  var zhNormMap = Object.create(null);
  var fontScale = (typeof window.__ZH_PATCH_FONT_SCALE__ === "number" && isFinite(window.__ZH_PATCH_FONT_SCALE__))
    ? Math.max(0.7, Math.min(1.15, window.__ZH_PATCH_FONT_SCALE__))
    : 1.0;
  var collectMissing = !!window.__ZH_PATCH_COLLECT_MISSING__;
  var missingMap = Object.create(null);
  var missingCount = 0;
  var missingFlushTimer = null;
  var missingDumpPath = "";

  function flushMissing() {
    if (!collectMissing || missingCount === 0) return;
    var payload = "";
    try {
      payload = JSON.stringify(missingMap, null, 2);
    } catch (_e0) {
      return;
    }
    try {
      if (typeof require === "function" && missingDumpPath) {
        var fs = require("fs");
        if (fs && typeof fs.writeFileSync === "function") {
          fs.writeFileSync(missingDumpPath, payload, "utf8");
          return;
        }
      }
    } catch (_e1) {}
    try {
      if (window.localStorage && typeof window.localStorage.setItem === "function") {
        window.localStorage.setItem("lgt_missing_dump", payload);
      }
    } catch (_e2) {}
  }

  function recordMissing(raw) {
    if (!collectMissing || !raw || missingCount >= 8000) return;
    var s = String(raw).trim();
    if (!s || s.length > 500 || missingMap[s] !== undefined) return;
    if (/^(?:https?:\/\/|file:\/\/|\/|\\|[A-Za-z]:\\)/.test(s)) return;
    if (!/[A-Za-z\u3040-\u30ff\uac00-\ud7af]/.test(s)) return;
    missingMap[s] = s;
    missingCount++;
    if (missingFlushTimer === null) {
      missingFlushTimer = setTimeout(function () {
        missingFlushTimer = null;
        flushMissing();
      }, 2000);
    }
  }
  var zhFlatMap = Object.create(null);
  var zhCount = 0;

  function normKey(s) {
    return s
      .replace(/\r\n/g, "\n")
      .replace(/\r/g, "\n")
      .replace(/[ \t]*\n[ \t]*/g, "\n")
      .trim();
  }

  function flatKey(s) {
    return s.replace(/\s+/g, " ").trim();
  }

  function registerEntry(k, v) {
    if (typeof k !== "string" || typeof v !== "string" || !v || v === k) return;
    if (k.indexOf("MTool_Meta_DO_NOT_REMOVE") === 0) return;
    zhMap[k] = v;
    zhCount++;
    var nk = normKey(k);
    if (nk && zhNormMap[nk] === undefined) {
      zhNormMap[nk] = v;
    }
    var fk = flatKey(k);
    if (fk && zhFlatMap[fk] === undefined) {
      zhFlatMap[fk] = v;
    }
    // 兼容 MTool 在部分转义处遗留末尾反斜杠的键（如 "Increase Strength by 1.\\"）
    if (nk && /\\+$/.test(nk)) {
      var noSlash = nk.replace(/\\+$/, "").trim();
      if (noSlash) {
        if (zhNormMap[noSlash] === undefined) zhNormMap[noSlash] = v;
        var fk2 = flatKey(noSlash);
        if (fk2 && zhFlatMap[fk2] === undefined) zhFlatMap[fk2] = v;
      }
    }
  }

  function loadDictionarySync() {
    // 优先读取内联词典（用于独立单文件 Twine HTML 在浏览器 file:// 下规避 CORS 限制）
    if (window.__ZH_PATCH_INLINE_DICT__ && typeof window.__ZH_PATCH_INLINE_DICT__ === "object") {
      var inlineObj = window.__ZH_PATCH_INLINE_DICT__;
      for (var ik in inlineObj) {
        if (Object.prototype.hasOwnProperty.call(inlineObj, ik)) {
          registerEntry(ik, inlineObj[ik]);
        }
      }
      if (zhCount > 0) return;
    }

    var raw = null;
    try {
      if (typeof require === "function") {
        var fs = require("fs");
        var path = require("path");
        var baseDir = "";
        try {
          if (document.currentScript && document.currentScript.src) {
            var u = new URL(document.currentScript.src, window.location.href);
            var p = decodeURIComponent(u.pathname || "");
            if (/^\/[A-Za-z]:\//.test(p)) p = p.slice(1);
            baseDir = path.dirname(p);
          }
        } catch (e1) {}
        var candidates = [];
        if (baseDir) candidates.push(path.join(baseDir, "zh_patch.json"));
        try {
          var loc = decodeURIComponent(window.location.pathname || "");
          if (/^\/[A-Za-z]:\//.test(loc)) loc = loc.slice(1);
          candidates.push(path.join(path.dirname(loc), "zh_patch.json"));
        } catch (e2) {}
        if (typeof process !== "undefined" && process.cwd) {
          candidates.push(path.join(process.cwd(), "zh_patch.json"));
          candidates.push(path.join(process.cwd(), "www", "zh_patch.json"));
        }
        for (var i = 0; i < candidates.length; i++) {
          if (candidates[i] && fs.existsSync(candidates[i])) {
            raw = fs.readFileSync(candidates[i], "utf8");
            break;
          }
        }
      }
    } catch (e) {}

    if (!raw) {
      try {
        var xhr = new XMLHttpRequest();
        xhr.open("GET", "zh_patch.json", false);
        xhr.overrideMimeType("application/json; charset=utf-8");
        xhr.send(null);
        if (xhr.status === 200 || xhr.status === 0) {
          raw = xhr.responseText;
        }
      } catch (e) {}
    }

    if (!raw) return;
    try {
      var obj = JSON.parse(raw);
      for (var k in obj) {
        if (Object.prototype.hasOwnProperty.call(obj, k)) {
          registerEntry(k, obj[k]);
        }
      }
    } catch (e) {}
  }

  // RPG Maker 常见转义符、Yanfly 标签与插件特效词（如 \Shake）
  var RPGM_ESC_SPLIT_RE = /(\x1b(?:[A-Za-z]+\[[^\]]*\]|[A-Za-z]+<[^>]*>|[A-Za-z]{2,}\b|.)|\\(?:n[clr]?<[^>]*>|[A-Za-z]+\[[^\]]*\]|[A-Za-z]{2,}\b|[.$|!><^{}G])|<\/?(?:WordWrap|br|i|b|u)[^>]*>)/gi;
  var NAME_BOX_RE = /^((?:\\|\x1b)n[clr]?<)([^>]+)(>)$/i;
  var LEADING_META_RE = /^((?:\s*(?:(?:\\|\x1b)(?:n[clr]?<[^>]*>|c\[\d+\]|fs\[\d+\]|fn<[^>]*>|px\[\d+\]|py\[\d+\]|af\[\d+\]|m\[\d+\]|s\[\d+\]|w\[\d+\]|[A-Za-z]{2,}\b|[><{}])|<WordWrap>))+)/i;
  var TRAILING_META_RE = /((?:(?:\\|\x1b)(?:c\[\d+\]|[!^.|]|w\[\d+\]|fr)|<\/WordWrap>)\s*)+$/i;
  // 句中不可见停顿/速度/字号/颜色控制符（MTool 导出长句时常把它们剥离掉，如 .\..\.. 里的 \.）
  var INLINE_STYLE_ESC_RE = /(?:\\|\x1b)(?:[.|!^><{}]|(?:w|s|c|fs|oc|ow|px|py|fb|fi|fr)(?:\[[^\]]*\])?|[A-Za-z]{2,}\b)|<\/?(?:WordWrap|br|i|b|u)[^>]*>/gi;

  function trimStartStr(s) {
    return s.replace(/^\s+/, "");
  }

  function trimEndStr(s) {
    return s.replace(/\s+$/, "");
  }

  function lookupRaw(s) {
    if (typeof s !== "string" || !s) return null;
    if (zhMap[s] !== undefined) return zhMap[s];
    var nk = normKey(s);
    if (nk && zhNormMap[nk] !== undefined) {
      var lead = s.slice(0, s.length - trimStartStr(s).length);
      var trail = s.slice(trimEndStr(s).length);
      return lead + zhNormMap[nk] + trail;
    }
    var fk = flatKey(s);
    if (fk && zhFlatMap[fk] !== undefined) {
      var lead2 = s.slice(0, s.length - trimStartStr(s).length);
      var trail2 = s.slice(trimEndStr(s).length);
      return lead2 + zhFlatMap[fk] + trail2;
    }
    return null;
  }

  function lookupDirect(s) {
    var direct = lookupRaw(s);
    if (direct !== null) return direct;
    if (typeof s !== "string" || s.length < 3) return null;
    var lead = s.slice(0, s.length - trimStartStr(s).length);
    var trail = s.slice(trimEndStr(s).length);
    var trimmed = s.trim();
    // 兼容部分词典去掉外层引号、括号或末尾 <3 颜文字的情况，命中后保留原包裹符号
    var pairs = [['"', '"'], ['\u201c', '\u201d'], ['(', ')']];
    for (var i = 0; i < pairs.length; i++) {
      var o = pairs[i][0], c = pairs[i][1];
      if (trimmed.length >= 3 && trimmed.charAt(0) === o && trimmed.charAt(trimmed.length - 1) === c) {
        var innerHit = lookupRaw(trimmed.slice(1, -1));
        if (innerHit !== null) return lead + o + innerHit + c + trail;
      }
    }
    if (/\s*<3$/.test(trimmed)) {
      var m3 = /^(.*?)(\s*<3)$/.exec(trimmed);
      if (m3 && m3[1]) {
        var heartHit = lookupRaw(m3[1]);
        if (heartHit !== null) return lead + heartHit + m3[2] + trail;
      }
    }
    return null;
  }

  function translateMetaPrefix(prefix) {
    if (!prefix) return "";
    return prefix.replace(/((?:\\|\x1b)n[clr]?<)([^>]+)(>)/gi, function (_m, p1, name, p3) {
      var hit = lookupDirect(name);
      return hit !== null ? p1 + hit + p3 : _m;
    });
  }

  function translateStrippedInlineEsc(s) {
    if (s.indexOf("\\") < 0 && s.indexOf("\x1b") < 0 && s.indexOf("<") < 0) return null;
    var leadPrefix = "";
    var body = s;
    var lm = LEADING_META_RE.exec(body);
    if (lm && lm[1]) {
      leadPrefix = lm[1];
      body = body.slice(leadPrefix.length);
    }
    var trailSuffix = "";
    var tm = TRAILING_META_RE.exec(body);
    if (tm && tm[0]) {
      trailSuffix = tm[0];
      body = body.slice(0, body.length - trailSuffix.length);
    }
    var cleanBody = body.replace(INLINE_STYLE_ESC_RE, "");
    var hit = lookupDirect(cleanBody);
    if (hit !== null) {
      return translateMetaPrefix(leadPrefix) + hit + trailSuffix;
    }
    // 有些游戏会把整段前缀（如 \C[0]）之后再跟多行，也试试整体去内联控制符（保留 \n<Name>）
    var noName = s.replace(/((?:\\|\x1b)n[clr]?<[^>]*>)/gi, "");
    var names = s.match(/((?:\\|\x1b)n[clr]?<[^>]*>)/gi);
    if (names && names.length) {
      var cleanNoName = noName.replace(INLINE_STYLE_ESC_RE, "");
      var hit2 = lookupDirect(cleanNoName);
      if (hit2 !== null) {
        var trNames = names.map(translateMetaPrefix).join("");
        return trNames + hit2;
      }
    }
    return null;
  }

  function translateByEscSegments(s) {
    if (s.indexOf("\\") < 0 && s.indexOf("\x1b") < 0 && s.indexOf("<") < 0) return null;
    var parts = s.split(RPGM_ESC_SPLIT_RE);
    if (parts.length <= 1) return null;
    var changed = false;
    for (var i = 0; i < parts.length; i++) {
      var seg = parts[i];
      if (!seg) continue;
      if (i % 2 === 1) {
        var nm = NAME_BOX_RE.exec(seg);
        if (nm) {
          var nHit = lookupDirect(nm[2]);
          if (nHit !== null) {
            parts[i] = nm[1] + nHit + nm[3];
            changed = true;
          }
        }
      } else {
        var hit = lookupDirect(seg);
        if (hit !== null) {
          parts[i] = hit;
          changed = true;
        } else if (seg.indexOf("\n") >= 0) {
          var sub = seg.replace(/\r\n/g, "\n").split("\n");
          var subChanged = false;
          for (var j = 0; j < sub.length; j++) {
            var sh = lookupDirect(sub[j]);
            if (sh !== null) {
              sub[j] = sh;
              subChanged = true;
            }
          }
          if (subChanged) {
            parts[i] = sub.join("\n");
            changed = true;
          }
        }
      }
    }
    return changed ? parts.join("") : null;
  }

  function trSingleLine(s) {
    if (typeof s !== "string" || !s) return null;
    var hit = lookupDirect(s);
    if (hit !== null) return hit;
    hit = translateStrippedInlineEsc(s);
    if (hit !== null) return hit;
    hit = translateByEscSegments(s);
    if (hit !== null) return hit;
    return null;
  }

  function tr(s) {
    if (typeof s !== "string" || !s || zhCount === 0) return s;
    // 1) 整段精确 / 规范化空白 / 折叠换行空格命中（完美覆盖 <WordWrap> 多行合并与双空格）
    var hit = lookupDirect(s);
    if (hit !== null) return hit;

    // 2) 剥离句中不可见停顿/颜色/字号控制符（如 .\..\.. 中的 \. 或 \w[10]）后整句查表，同时保留名字框与前后控制符
    var strippedHit = translateStrippedInlineEsc(s);
    if (strippedHit !== null) return strippedHit;

    // 3) 多行文本：优先贪心合并相邻 2~4 行（解决同一对话框内第 1 行短句 + 第 2~3 行折行长句混合），再逐行兜底
    if (s.indexOf("\n") >= 0) {
      var lines = s.replace(/\r\n/g, "\n").split("\n");
      var out = [];
      var anyLine = false;
      var i = 0;
      while (i < lines.length) {
        var matchedWin = false;
        var maxSpan = Math.min(4, lines.length - i);
        for (var span = maxSpan; span >= 2; span--) {
          if (i === 0 && span === lines.length) continue;
          var chunk = lines.slice(i, i + span).join("\n");
          var wh = lookupDirect(chunk);
          if (wh === null) wh = translateStrippedInlineEsc(chunk);
          if (wh !== null) {
            out.push(wh);
            anyLine = true;
            matchedWin = true;
            i += span;
            break;
          }
        }
        if (matchedWin) continue;
        var lh = trSingleLine(lines[i]);
        if (lh !== null) {
          out.push(lh);
          anyLine = true;
        } else {
          out.push(lines[i]);
        }
        i++;
      }
      if (anyLine) return out.join("\n");
      // 若逐行与窗口都未命中，最后尝试跨行转义分段
      var escMulti = translateByEscSegments(s);
      if (escMulti !== null) return escMulti;
      return s;
    }

    // 4) 单行含 RPG Maker 控制符时按控制符分段翻译
    var escHit = translateByEscSegments(s);
    if (escHit !== null) return escHit;
    recordMissing(s);
    return s;
  }

  try {
    if (typeof require === "function") {
      var _pathMod = require("path");
      var _curDir = "";
      if (document.currentScript && document.currentScript.src) {
        var _u = new URL(document.currentScript.src, window.location.href);
        if (_u.protocol === "file:") {
          var _p = decodeURIComponent(_u.pathname);
          if (/^\/[A-Za-z]:/.test(_p)) _p = _p.slice(1);
          _curDir = _pathMod.dirname(_p);
        }
      }
      if (!_curDir && window.location && window.location.pathname) {
        var _lp = decodeURIComponent(window.location.pathname);
        if (/^\/[A-Za-z]:/.test(_lp)) _lp = _lp.slice(1);
        _curDir = _pathMod.dirname(_lp);
      }
      if (_curDir && typeof _pathMod.join === "function") {
        missingDumpPath = _pathMod.join(_curDir, "_untranslated_dump.json");
      }
    }
  } catch (_eDump) {}
  if (collectMissing) {
    window.addEventListener("beforeunload", flushMissing);
  }

  loadDictionarySync();
  if (zhCount === 0) return;

  window.__ZH_PATCH_TR__ = tr;

  // 模块 A：RPG Maker MV / MZ 全链路无损挂钩（抗插件覆写）
  function isRPGMaker() {
    return !!(window.Window_Base || window.Game_Message || window.DataManager || window.SceneManager);
  }

  function translateTermsObj(t) {
    for (var k in t) {
      if (!Object.prototype.hasOwnProperty.call(t, k)) continue;
      var val = t[k];
      if (typeof val === "string") {
        t[k] = tr(val);
      } else if (Array.isArray(val)) {
        for (var i = 0; i < val.length; i++) {
          if (typeof val[i] === "string") val[i] = tr(val[i]);
        }
      } else if (val && typeof val === "object") {
        translateTermsObj(val);
      }
    }
  }

  function translateEventCmdList(list) {
    if (!Array.isArray(list) || list.__zhTranslated) return;
    list.__zhTranslated = true;
    var i = 0;
    while (i < list.length) {
      var cmd = list[i];
      if (!cmd || !Array.isArray(cmd.parameters)) {
        i++;
        continue;
      }
      var code = cmd.code;
      if (code === 401) {
        // 收集连续的 401 对话行，优先按 MTool 合并块整段查表，再逐行兜底
        var start = i;
        var rawLines = [];
        while (i < list.length && list[i] && list[i].code === 401 && Array.isArray(list[i].parameters)) {
          rawLines.push(typeof list[i].parameters[0] === "string" ? list[i].parameters[0] : "");
          i++;
        }
        var joined = rawLines.join("\n");
        var blockHit = tr(joined);
        if (blockHit !== joined) {
          var outLines = blockHit.replace(/\r\n/g, "\n").split("\n");
          var nCmds = i - start;
          if (outLines.length <= nCmds) {
            for (var k = 0; k < nCmds; k++) {
              list[start + k].parameters[0] = k < outLines.length ? outLines[k] : "";
            }
          } else {
            // 译文行数多于原 401 指令数时，把多余行并入最后一条
            for (var k2 = 0; k2 < nCmds - 1; k2++) {
              list[start + k2].parameters[0] = outLines[k2];
            }
            list[start + nCmds - 1].parameters[0] = outLines.slice(nCmds - 1).join("\n");
          }
        }
        continue;
      } else if (code === 101 && typeof cmd.parameters[4] === "string") {
        cmd.parameters[4] = tr(cmd.parameters[4]);
      } else if (code === 102 && Array.isArray(cmd.parameters[0])) {
        for (var c = 0; c < cmd.parameters[0].length; c++) {
          if (typeof cmd.parameters[0][c] === "string") {
            cmd.parameters[0][c] = tr(cmd.parameters[0][c]);
          }
        }
      } else if (code === 405 && typeof cmd.parameters[0] === "string") {
        cmd.parameters[0] = tr(cmd.parameters[0]);
      } else if ((code === 320 || code === 324 || code === 325) && typeof cmd.parameters[1] === "string") {
        cmd.parameters[1] = tr(cmd.parameters[1]);
      }
      i++;
    }
  }

  function translateRpgmObject(obj) {
    if (!obj || typeof obj !== "object" || obj.__zhTranslated) return;
    obj.__zhTranslated = true;

    if (Array.isArray(obj)) {
      for (var i = 0; i < obj.length; i++) {
        translateRpgmObject(obj[i]);
      }
      return;
    }

    // 1) 安全文本字段（绝不触碰 note 插件备注）
    var textFields = [
      "name", "description", "nickname", "profile", "displayName",
      "message1", "message2", "message3", "message4",
      "gameTitle", "currencyUnit"
    ];
    for (var fIdx = 0; fIdx < textFields.length; fIdx++) {
      var f = textFields[fIdx];
      if (typeof obj[f] === "string" && obj[f]) {
        obj[f] = tr(obj[f]);
      }
    }
    if (obj.terms && typeof obj.terms === "object") {
      translateTermsObj(obj.terms);
    }
    var typeArrays = ["armorTypes", "elements", "equipTypes", "skillTypes", "weaponTypes"];
    for (var aIdx = 0; aIdx < typeArrays.length; aIdx++) {
      var arr = obj[typeArrays[aIdx]];
      if (Array.isArray(arr)) {
        for (var ai = 0; ai < arr.length; ai++) {
          if (typeof arr[ai] === "string") arr[ai] = tr(arr[ai]);
        }
      }
    }

    // 2) 事件指令列表（Map / CommonEvents / Troops）
    if (Array.isArray(obj.list)) {
      translateEventCmdList(obj.list);
    }
    if (Array.isArray(obj.pages)) {
      for (var pi = 0; pi < obj.pages.length; pi++) {
        if (obj.pages[pi] && Array.isArray(obj.pages[pi].list)) {
          translateEventCmdList(obj.pages[pi].list);
        }
      }
    }
    if (Array.isArray(obj.events)) {
      for (var ei = 0; ei < obj.events.length; ei++) {
        var ev = obj.events[ei];
        if (ev && Array.isArray(ev.pages)) {
          for (var epi = 0; epi < ev.pages.length; epi++) {
            if (ev.pages[epi] && Array.isArray(ev.pages[epi].list)) {
              translateEventCmdList(ev.pages[epi].list);
            }
          }
        }
      }
    }
  }

  function sweepExistingRpgmGlobals() {
    var globals = [
      "$dataActors", "$dataClasses", "$dataSkills", "$dataItems",
      "$dataWeapons", "$dataArmors", "$dataEnemies", "$dataStates",
      "$dataSystem", "$dataCommonEvents", "$dataTroops", "$dataMap", "$dataMapInfos"
    ];
    for (var i = 0; i < globals.length; i++) {
      var g = window[globals[i]];
      if (g) translateRpgmObject(g);
    }
  }

  function wrapProto(owner, methodName, wrapperFactory) {
    if (!owner || typeof owner[methodName] !== "function") return;
    if (owner[methodName].__zhWrapped) return;
    var orig = owner[methodName];
    var wrapped = wrapperFactory(orig);
    wrapped.__zhWrapped = true;
    owner[methodName] = wrapped;
  }

  function ensureRPGMakerHooks() {
    if (window.Game_Message && Game_Message.prototype) {
      wrapProto(Game_Message.prototype, "add", function (orig) {
        return function (text) {
          return orig.call(this, typeof text === "string" ? tr(text) : text);
        };
      });
      wrapProto(Game_Message.prototype, "allText", function (orig) {
        return function () {
          var res = orig.call(this);
          return typeof res === "string" ? tr(res) : res;
        };
      });
      wrapProto(Game_Message.prototype, "setChoices", function (orig) {
        return function (choices, defaultType, cancelType) {
          if (Array.isArray(choices)) {
            choices = choices.map(function (c) {
              return typeof c === "string" ? tr(c) : c;
            });
          }
          return orig.call(this, choices, defaultType, cancelType);
        };
      });
    }

    if (window.Window_Base && Window_Base.prototype) {
      wrapProto(Window_Base.prototype, "convertEscapeCharacters", function (orig) {
        return function (text) {
          var t = typeof text === "string" ? tr(text) : text;
          var res = orig.call(this, t);
          return typeof res === "string" ? tr(res) : res;
        };
      });
      wrapProto(Window_Base.prototype, "drawTextEx", function (orig) {
        return function (text, x, y, width) {
          var t = typeof text === "string" ? tr(text) : text;
          return arguments.length >= 4 ? orig.call(this, t, x, y, width) : orig.call(this, t, x, y);
        };
      });
      wrapProto(Window_Base.prototype, "drawText", function (orig) {
        return function (text, x, y, maxWidth, align) {
          var t = typeof text === "string" ? tr(text) : text;
          return orig.call(this, t, x, y, maxWidth, align);
        };
      });
      wrapProto(Window_Base.prototype, "standardFontFace", function (orig) {
        return function () {
          if (window.__ZH_PATCH_ANDROID_DEFAULT_FONT__) {
            return "sans-serif";
          }
          var f = orig.call(this) || "GameFont";
          if (f.indexOf("Microsoft YaHei") < 0 && f.indexOf("SimHei") < 0) {
            return '"Microsoft YaHei", "SimHei", "Heiti SC", "Segoe UI Symbol", ' + f + ", sans-serif";
          }
          return f;
        };
      });
      if (Math.abs(fontScale - 1.0) > 0.005) {
        wrapProto(Window_Base.prototype, "standardFontSize", function (orig) {
          return function () {
            var base = Number(orig.call(this)) || 28;
            return Math.max(12, Math.round(base * fontScale));
          };
        });
      }
    }

    if (window.Game_System && Game_System.prototype) {
      wrapProto(Game_System.prototype, "mainFontFace", function (orig) {
        return function () {
          if (window.__ZH_PATCH_ANDROID_DEFAULT_FONT__) {
            return "sans-serif";
          }
          var f = (orig && orig.call(this)) || "GameFont";
          if (f.indexOf("Microsoft YaHei") < 0 && f.indexOf("SimHei") < 0) {
            return f + ', "Microsoft YaHei", "SimHei", "Segoe UI Symbol", sans-serif';
          }
          return f;
        };
      });
      if (Math.abs(fontScale - 1.0) > 0.005) {
        wrapProto(Game_System.prototype, "mainFontSize", function (orig) {
          return function () {
            var base = Number(orig.call(this)) || 26;
            return Math.max(12, Math.round(base * fontScale));
          };
        });
      }
    }

    if (window.Window_Message && Window_Message.prototype) {
      wrapProto(Window_Message.prototype, "startMessage", function (orig) {
        return function () {
          try {
            if (window.$gameMessage && Array.isArray($gameMessage._texts) && $gameMessage._texts.length > 0) {
              var joined = $gameMessage._texts.join("\n");
              var blockRes = tr(joined);
              if (blockRes !== joined) {
                $gameMessage._texts = blockRes.split("\n");
              } else {
                for (var ti = 0; ti < $gameMessage._texts.length; ti++) {
                  if (typeof $gameMessage._texts[ti] === "string") {
                    $gameMessage._texts[ti] = tr($gameMessage._texts[ti]);
                  }
                }
              }
            }
          } catch (e) {}
          return orig.call(this);
        };
      });
    }

    if (window.Window_Command && Window_Command.prototype) {
      wrapProto(Window_Command.prototype, "addCommand", function (orig) {
        return function (name, symbol, enabled, ext) {
          var n = typeof name === "string" ? tr(name) : name;
          return orig.call(this, n, symbol, enabled, ext);
        };
      });
    }

    if (window.Window_BattleLog && Window_BattleLog.prototype) {
      wrapProto(Window_BattleLog.prototype, "addText", function (orig) {
        return function (text) {
          return orig.call(this, typeof text === "string" ? tr(text) : text);
        };
      });
    }

    if (window.Bitmap && Bitmap.prototype) {
      wrapProto(Bitmap.prototype, "drawText", function (orig) {
        return function (text, x, y, maxWidth, lineHeight, align) {
          var t = typeof text === "string" ? tr(text) : text;
          return orig.call(this, t, x, y, maxWidth, lineHeight, align);
        };
      });
    }

    if (window.Game_System && Game_System.prototype && Game_System.prototype.mainFontFace) {
      wrapProto(Game_System.prototype, "mainFontFace", function (orig) {
        return function () {
          var f = orig.call(this) || "rmmz-mainfont";
          if (f.indexOf("SimHei") < 0) {
            return '"SimHei", "Heiti SC", "Microsoft YaHei", ' + f + ", sans-serif";
          }
          return f;
        };
      });
    }

    if (window.DataManager && DataManager.onLoad) {
      wrapProto(DataManager, "onLoad", function (orig) {
        return function (object) {
          try {
            translateRpgmObject(object);
          } catch (e) {}
          return orig.call(this, object);
        };
      });
    }

    // 挂钩 SceneManager.run / goto：确保所有异步插件（YEP_MessageCore 等）加载完毕后二次补挂钩
    if (window.SceneManager) {
      wrapProto(SceneManager, "run", function (orig) {
        return function (sceneClass) {
          ensureRPGMakerHooks();
          sweepExistingRpgmGlobals();
          return orig.call(this, sceneClass);
        };
      });
      wrapProto(SceneManager, "goto", function (orig) {
        return function (sceneClass) {
          ensureRPGMakerHooks();
          return orig.call(this, sceneClass);
        };
      });
    }
  }

  // 模块 B：通用 HTML5 / DOM / Canvas / PixiJS 挂钩
  var SKIP_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEXTAREA: 1, CODE: 1, PRE: 1 };
  var translatedNodes = typeof WeakMap === "function" ? new WeakMap() : null;

  function translateTextNode(node) {
    if (!node || node.nodeType !== 3) return;
    var parent = node.parentElement;
    if (parent && SKIP_TAGS[parent.tagName]) return;
    var cur = node.nodeValue;
    if (!cur || (translatedNodes && translatedNodes.get(node) === cur) || node.__zhPatchVal === cur) return;
    var next = tr(cur);
    if (next !== cur) {
      if (translatedNodes) translatedNodes.set(node, next);
      else node.__zhPatchVal = next;
      node.nodeValue = next;
    }
  }

  function translateElementAttrs(el) {
    if (!el || el.nodeType !== 1 || SKIP_TAGS[el.tagName]) return;
    var attrs = ["placeholder", "title", "aria-label"];
    for (var i = 0; i < attrs.length; i++) {
      var v = el.getAttribute(attrs[i]);
      if (v) {
        var nv = tr(v);
        if (nv !== v) el.setAttribute(attrs[i], nv);
      }
    }
    if (el.tagName === "INPUT") {
      var tp = (el.type || "").toLowerCase();
      if (tp === "button" || tp === "submit" || tp === "reset") {
        var iv = el.value;
        if (iv) {
          var niv = tr(iv);
          if (niv !== iv) el.value = niv;
        }
      }
    }
  }

  function walkDOM(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      translateTextNode(root);
      return;
    }
    if (root.nodeType !== 1 || SKIP_TAGS[root.tagName]) return;
    translateElementAttrs(root);
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, null, false);
    var n = walker.nextNode();
    while (n) {
      if (n.nodeType === 3) translateTextNode(n);
      else if (n.nodeType === 1) translateElementAttrs(n);
      n = walker.nextNode();
    }
  }

  function installDOMObserver() {
    if (document.title) {
      var nt = tr(document.title);
      if (nt !== document.title) document.title = nt;
    }
    if (!document.body) return;
    walkDOM(document.body);
    try {
      var obs = new MutationObserver(function (muts) {
        for (var i = 0; i < muts.length; i++) {
          var m = muts[i];
          if (m.type === "characterData") {
            translateTextNode(m.target);
          } else if (m.type === "childList" && m.addedNodes) {
            for (var j = 0; j < m.addedNodes.length; j++) {
              walkDOM(m.addedNodes[j]);
            }
          }
        }
      });
      obs.observe(document.body, { childList: true, subtree: true, characterData: true });
    } catch (e) {}
  }

  function installCanvasAndPixiHooks() {
    if (isRPGMaker()) return;
    try {
      if (window.CanvasRenderingContext2D && CanvasRenderingContext2D.prototype) {
        wrapProto(CanvasRenderingContext2D.prototype, "fillText", function (orig) {
          return function (text, x, y, maxW) {
            var t = typeof text === "string" ? tr(text) : text;
            return maxW !== undefined ? orig.call(this, t, x, y, maxW) : orig.call(this, t, x, y);
          };
        });
        wrapProto(CanvasRenderingContext2D.prototype, "strokeText", function (orig) {
          return function (text, x, y, maxW) {
            var t = typeof text === "string" ? tr(text) : text;
            return maxW !== undefined ? orig.call(this, t, x, y, maxW) : orig.call(this, t, x, y);
          };
        });
      }
    } catch (e) {}

    try {
      if (window.PIXI && PIXI.Text && PIXI.Text.prototype) {
        var desc = Object.getOwnPropertyDescriptor(PIXI.Text.prototype, "text");
        if (desc && desc.set && !desc.set.__zhWrapped) {
          var origSet = desc.set;
          var wrappedSet = function (v) {
            return origSet.call(this, typeof v === "string" ? tr(v) : v);
          };
          wrappedSet.__zhWrapped = true;
          Object.defineProperty(PIXI.Text.prototype, "text", {
            get: desc.get,
            set: wrappedSet,
            configurable: true
          });
        }
      }
    } catch (e) {}
  }

  // 模块 C：TyranoBuilder / TyranoScript 专用运行时挂钩
  function ensureTyranoHooks() {
    try {
      if (!window.TYRANO || !TYRANO.kag) return;
      var kag = TYRANO.kag;
      var tagSets = [];
      if (kag.ftag && kag.ftag.master_tag) tagSets.push(kag.ftag.master_tag);
      if (kag.tag) tagSets.push(kag.tag);
      for (var i = 0; i < tagSets.length; i++) {
        var tags = tagSets[i];
        if (!tags) continue;
        if (tags.text && typeof tags.text.start === "function") {
          wrapProto(tags.text, "start", function (orig) {
            return function (pm) {
              if (pm && typeof pm.val === "string") {
                pm.val = tr(pm.val);
              }
              return orig.call(this, pm);
            };
          });
        }
        var labelTags = ["glink", "ptext", "button", "chara_ptext"];
        for (var j = 0; j < labelTags.length; j++) {
          var tObj = tags[labelTags[j]];
          if (tObj && typeof tObj.start === "function") {
            wrapProto(tObj, "start", function (orig) {
              return function (pm) {
                if (pm) {
                  if (typeof pm.text === "string") pm.text = tr(pm.text);
                  if (typeof pm.name === "string") pm.name = tr(pm.name);
                }
                return orig.call(this, pm);
              };
            });
          }
        }
      }
    } catch (e) {}
  }

  // 模块 D：Twine / SugarCube 章节渲染挂钩
  var twineHooked = false;
  function ensureTwineHooks() {
    if (twineHooked) return;
    try {
      if (typeof window.jQuery === "function") {
        twineHooked = true;
        window.jQuery(document).on(":passagedisplay :passagerender", function (ev) {
          try {
            if (ev && ev.content) walkDOM(ev.content);
            else if (document.body) walkDOM(document.body);
          } catch (e) {}
        });
      }
    } catch (e) {}
  }

  function injectChineseFontFallback() {
    try {
      if (!document.head || document.getElementById("__zh_patch_font_css")) return;
      var st = document.createElement("style");
      st.id = "__zh_patch_font_css";
      st.textContent = window.__ZH_PATCH_ANDROID_DEFAULT_FONT__
        ? "body { font-family: system-ui, -apple-system, sans-serif; }"
        : 'body { font-family: "SimHei", "Heiti SC", "Microsoft YaHei", inherit, sans-serif; }';
      document.head.appendChild(st);
    } catch (e) {}
  }

  var booted = false;

  function boot() {
    if (booted) return;
    booted = true;
    ensureRPGMakerHooks();
    ensureTyranoHooks();
    ensureTwineHooks();
    sweepExistingRpgmGlobals();
    injectChineseFontFallback();
    installDOMObserver();
    installCanvasAndPixiHooks();

    // 在异步插件（如 YEP_MessageCore / Tyrano / SugarCube 等）加载完成后自动补挂钩，持续监控前 12 秒
    var tries = 0;
    var timer = setInterval(function () {
      tries++;
      ensureRPGMakerHooks();
      ensureTyranoHooks();
      ensureTwineHooks();
      sweepExistingRpgmGlobals();
      installCanvasAndPixiHooks();
      if (tries >= 120) {
        clearInterval(timer);
      }
    }, 100);
  }

  // MV may start immediately. MZ loads managers dynamically before the window load event.
  if (window.__ZH_PATCH_ANDROID_DEFAULT_FONT__) {
    ensureRPGMakerHooks();
    var _onLoadHook = function () {
      window.removeEventListener("load", _onLoadHook, true);
      ensureRPGMakerHooks();
    };
    window.addEventListener("load", _onLoadHook, true);
    document.addEventListener("load", function (ev) {
      if (ev.target && /(?:rmmz|rpg)_managers\.js(?:[?#]|$)/i.test(ev.target.src || "")) {
        ensureRPGMakerHooks();
      }
    }, true);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, false);
  } else {
    boot();
  }
  window.addEventListener("load", function () {
    ensureRPGMakerHooks();
    ensureTyranoHooks();
    ensureTwineHooks();
    sweepExistingRpgmGlobals();
  });
})();
'''

# RPG Maker XP / VX / VX Ace (RGSS1/2/3) 轻量无损 Ruby 运行时挂钩模板
RGSS_PATCH_RB = r'''# -*- coding: utf-8 -*-
# 自动生成：RPG Maker XP / VX / VX Ace (RGSS) 无损中文运行时补丁脚本
# 用法：将本文件与 zh_patch.json 放到游戏目录，并在脚本编辑器 Main 之前新建一页粘贴本脚本（或通过脚本加载器加载）。

module ZhPatchRGSS
  @dict = nil

  def self.unescape_json_str(s)
    s.gsub(/\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4})/) do |m|
      case m[1]
      when '"', '\\', '/' then m[1]
      when 'b' then "\b"
      when 'f' then "\f"
      when 'n' then "\n"
      when 'r' then "\r"
      when 't' then "\t"
      when 'u' then [m[2..5].to_i(16)].pack('U')
      else m
      end
    end
  end

  def self.load_dict
    return @dict if @dict
    @dict = {}
    path = File.exist?('zh_patch.json') ? 'zh_patch.json' : 'Data/zh_patch.json'
    return @dict unless File.exist?(path)
    raw = File.open(path, 'rb') { |f| f.read }
    raw.force_encoding('UTF-8') if raw.respond_to?(:force_encoding)
    raw.scan(/"((?:\\.|[^"\\])*)"\s*:\s*"((?:\\.|[^"\\])*)"/) do |k, v|
      kk = unescape_json_str(k)
      vv = unescape_json_str(v)
      @dict[kk] = vv if vv && !vv.empty? && vv != kk
    end
    @dict
  rescue Exception
    @dict ||= {}
  end

  def self.tr(str)
    return str unless str.is_a?(String) && !str.empty?
    d = load_dict
    return d[str] if d.key?(str)
    stripped = str.strip
    if d.key?(stripped)
      return str.sub(stripped, d[stripped])
    end
    str
  end
end

if defined?(Font)
  Font.default_name = ['SimHei', 'Microsoft YaHei', Font.default_name].flatten.compact.uniq
end

if defined?(Game_Message) && Game_Message.method_defined?(:add)
  class Game_Message
    alias zh_patch_orig_add add
    def add(text)
      zh_patch_orig_add(ZhPatchRGSS.tr(text))
    end
  end
end

if defined?(Window_Base) && Window_Base.method_defined?(:convert_escape_characters)
  class Window_Base
    alias zh_patch_orig_convert_escape_characters convert_escape_characters
    def convert_escape_characters(text)
      zh_patch_orig_convert_escape_characters(ZhPatchRGSS.tr(text))
    end
  end
end

if defined?(Window_Base) && Window_Base.method_defined?(:draw_text)
  class Window_Base
    alias zh_patch_orig_draw_text draw_text
    def draw_text(*args)
      args.each_with_index do |a, idx|
        args[idx] = ZhPatchRGSS.tr(a) if a.is_a?(String)
      end
      zh_patch_orig_draw_text(*args)
    end
  end
end
'''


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


def _is_pure_ascii(s: str) -> bool:
    try:
        s.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _write_bat_ascii_crlf(path: str, lines: List[str]):
    content = "\r\n".join(lines) + "\r\n"
    with open(path, "wb") as f:
        f.write(content.encode("ascii"))


def _write_uninstall_bat(
    bat_path: str,
    rel_deletes: List[str],
    rel_restore_pair: Tuple[str, str] | None = None,
    done_msg: str = "Chinese patch removed.",
    rel_restore_pairs: List[Tuple[str, str]] | None = None,
    rel_rm_empty_dirs: List[str] | None = None,
):
    restores: List[Tuple[str, str]] = []
    if rel_restore_pair:
        restores.append(rel_restore_pair)
    if rel_restore_pairs:
        for pair in rel_restore_pairs:
            if pair not in restores:
                restores.append(pair)
    rm_dirs = list(rel_rm_empty_dirs or [])
    all_rels = list(rel_deletes) + [p for pair in restores for p in pair] + rm_dirs

    if all(_is_pure_ascii(p) for p in all_rels):
        lines = ["@echo off", "setlocal", 'cd /d "%~dp0"']
        for src_bak, dst_orig in restores:
            lines.append(f'if exist "{src_bak}" move /y "{src_bak}" "{dst_orig}" >nul')
        for i in range(0, len(rel_deletes), 8):
            chunk = rel_deletes[i : i + 8]
            quoted = " ".join(f'"{p}"' for p in chunk)
            lines.append(f"del /f /q {quoted} 2>nul")
        for rd in rm_dirs:
            lines.append(f'rd /q "{rd}" 2>nul')
        lines.append(f"echo [OK] {done_msg}")
        lines.append("if not defined NOPAUSE pause")
        _write_bat_ascii_crlf(bat_path, lines)
        return

    def _ps_quote(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps_lines = ["$ProgressPreference='SilentlyContinue'", "$base = (Get-Location).Path"]
    for src_bak, dst_orig in restores:
        ps_lines.append(
            f"$bak = Join-Path $base {_ps_quote(src_bak)}; $dst = Join-Path $base {_ps_quote(dst_orig)}; "
            "if (Test-Path -LiteralPath $bak) { Move-Item -LiteralPath $bak -Destination $dst -Force }"
        )
    for rel in rel_deletes:
        ps_lines.append(
            f"$p = Join-Path $base {_ps_quote(rel)}; "
            "if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }"
        )
    for rd in rm_dirs:
        ps_lines.append(
            f"$d = Join-Path $base {_ps_quote(rd)}; "
            "if ((Test-Path -LiteralPath $d) -and ((Get-ChildItem -LiteralPath $d -Force | Measure-Object).Count -eq 0)) { Remove-Item -LiteralPath $d }"
        )
    ps_script = "; ".join(ps_lines)
    encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    _write_bat_ascii_crlf(bat_path, [
        "@echo off",
        "setlocal",
        'cd /d "%~dp0"',
        f"powershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand {encoded}",
        f"echo [OK] {done_msg}",
        "if not defined NOPAUSE pause",
    ])


def pick_chinese_font(
    required_texts: Optional[Any] = None,
    prefer_ttf_only: bool = True,
    allow_download: bool = False,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> str | None:
    from .font_manager import is_standalone_ttf, resolve_best_chinese_font

    resolved = resolve_best_chinese_font(
        required_texts=required_texts,
        prefer_ttf_only=prefer_ttf_only,
        allow_download=allow_download,
        fonts_dir=CUSTOM_FONT_DIR,
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )
    if resolved and os.path.isfile(resolved.path):
        return resolved.path
    for p in SYSTEM_FONT_CANDIDATES:
        if os.path.isfile(p) and (not prefer_ttf_only or is_standalone_ttf(p)):
            return p
    return None


def filter_changed_translations(data: Dict[str, str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, str) and v.strip() and v != k:
            out[k] = v
    return out


def guess_engine_from_json(keys: List[str]) -> str:
    renpy_hits = 0
    nwjs_hits = 0
    for k in keys[:20000]:
        if "renpy." in k or "nvl_" in k or "gui/" in k or "Movie(play=" in k:
            renpy_hits += 1
        if "YEP_" in k or "\\V[" in k or "\\N[" in k or "\\C[" in k or "RPG Maker" in k:
            nwjs_hits += 1
    if renpy_hits >= 5 and nwjs_hits == 0:
        return "renpy"
    if nwjs_hits >= 5 and renpy_hits == 0:
        return "nwjs"
    return "both"


def _is_twine_html(html_path: str) -> bool:
    try:
        with open(html_path, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(131072).lower()
        return "<tw-storydata" in head or "<tw-passagedata" in head
    except Exception:
        return False


def _detect_kirikiri_ks_dir_patch(game_dir: str) -> str | None:
    if os.path.isdir(os.path.join(game_dir, "tyrano")) or os.path.isfile(os.path.join(game_dir, "package.json")):
        return None
    try:
        top_entries = os.listdir(game_dir)
    except OSError:
        return None
    low_set = {e.lower() for e in top_entries}
    has_marker = (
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
        for _, _, files in os.walk(cand):
            if any(fn.lower().endswith(".ks") for fn in files):
                if has_marker or rel == "scenario":
                    return cand
                break
    for fn in sorted(top_entries):
        if fn.lower().endswith(".xp3") and os.path.isfile(os.path.join(game_dir, fn)):
            return os.path.join(game_dir, fn)
    return None


def _detect_unity_root_patch(game_dir: str) -> bool:
    if os.path.isdir(os.path.join(game_dir, "BepInEx")) or os.path.isfile(os.path.join(game_dir, "UnityPlayer.dll")):
        return True
    try:
        for fn in os.listdir(game_dir):
            if fn.endswith("_Data") and os.path.isdir(os.path.join(game_dir, fn)):
                sub = os.path.join(game_dir, fn)
                if os.path.isdir(os.path.join(sub, "Managed")) or os.path.isfile(os.path.join(sub, "globalgamemanagers")):
                    return True
    except OSError:
        pass
    return False


def _detect_rpgm_ruby_data_patch(game_dir: str) -> str | None:
    for rel in ("Data", "data"):
        cand = os.path.join(game_dir, rel)
        if os.path.isdir(cand):
            for ext_name in (".rvdata2", ".rvdata", ".rxdata"):
                if os.path.isfile(os.path.join(cand, "System" + ext_name)):
                    return cand
    try:
        for fn in sorted(os.listdir(game_dir)):
            if fn.lower().endswith((".rgss3a", ".rgss2a", ".rgssad")) and os.path.isfile(os.path.join(game_dir, fn)):
                return os.path.join(game_dir, fn)
    except OSError:
        pass
    return None


def _detect_wolf_root_patch(game_dir: str) -> bool:
    if os.path.isdir(os.path.join(game_dir, "Data", "BasicData")):
        return True
    if os.path.isdir(os.path.join(game_dir, "Data")):
        try:
            if any(fn.lower().endswith(".wolf") for fn in os.listdir(os.path.join(game_dir, "Data"))):
                return True
        except OSError:
            pass
    if os.path.isdir(os.path.join(game_dir, "dump", "db")) or os.path.isdir(os.path.join(game_dir, "dump", "mps")):
        return True
    return False


def _detect_game_engine_exact(game_dir: str, aes_key: Optional[str] = None) -> Tuple[str, str] | None:
    sub_game = os.path.join(game_dir, "game")
    if os.path.isdir(sub_game):
        try:
            has_renpy_dir = os.path.isdir(os.path.join(game_dir, "renpy"))
            has_renpy_files = any(
                fn.lower().endswith((".rpa", ".rpy", ".rpyc"))
                for fn in os.listdir(sub_game)
            )
            if has_renpy_dir or has_renpy_files:
                return ("renpy", sub_game)
        except OSError:
            pass
    if os.path.basename(game_dir).lower() == "game" and os.path.isdir(os.path.join(os.path.dirname(game_dir), "renpy")):
        return ("renpy", game_dir)

    from .extra_engines import (
        find_artemis_root,
        find_electron_root,
        find_gamemaker_data_file,
        find_monogatari_root,
        find_nscripter_root,
        find_pgmmv_root,
        find_rpgm_2k_root,
        find_unreal_extractable_root,
        find_webgal_root,
    )

    if find_pgmmv_root(game_dir):
        return ("pgmmv", game_dir)

    if find_unreal_extractable_root(game_dir, aes_key=aes_key):
        return ("unreal", game_dir)

    if find_electron_root(game_dir):
        return ("electron", game_dir)

    if find_webgal_root(game_dir):
        return ("webgal", game_dir)

    if find_monogatari_root(game_dir):
        return ("monogatari", game_dir)

    pkg_path = os.path.join(game_dir, "package.json")
    has_pkg = os.path.isfile(pkg_path)
    if has_pkg:
        try:
            with open(pkg_path, "r", encoding="utf-8") as f:
                pkg = json.load(f)
            main_rel = (pkg.get("main") or "").strip()
            if main_rel:
                main_abs = _safe_join_within(game_dir, main_rel)
                if main_abs is None:
                    raise ValueError(f"package.json 中的 main 字段存在非法路径穿越: {main_rel}")
                if os.path.isfile(main_abs) and main_abs.lower().endswith((".html", ".htm")):
                    return ("nwjs", main_abs)
        except ValueError:
            raise
        except Exception:
            pass

    for rel in ("www/index.html", "index.html", "www/index.htm", "index.htm"):
        cand = os.path.join(game_dir, rel)
        if os.path.isfile(cand):
            if not has_pkg and _is_twine_html(cand):
                return ("twine", cand)
            return ("nwjs", cand)

    try:
        for fn in sorted(os.listdir(game_dir)):
            if fn.lower().endswith((".html", ".htm")):
                cand = os.path.join(game_dir, fn)
                if os.path.isfile(cand) and _is_twine_html(cand):
                    return ("twine", cand)
    except OSError:
        pass

    if _detect_unity_root_patch(game_dir):
        return ("unity", game_dir)

    ks_dir = _detect_kirikiri_ks_dir_patch(game_dir)
    if ks_dir:
        return ("kirikiri", ks_dir)

    ruby_data = _detect_rpgm_ruby_data_patch(game_dir)
    if ruby_data:
        return ("rpgm_ruby", ruby_data)

    if _detect_wolf_root_patch(game_dir):
        return ("wolf", game_dir)

    from .extractor import _find_godot_pck
    if _find_godot_pck(game_dir):
        return ("godot", game_dir)

    gm_fp = find_gamemaker_data_file(game_dir)
    if gm_fp:
        return ("gamemaker", gm_fp)

    if find_artemis_root(game_dir):
        return ("artemis", game_dir)

    if find_rpgm_2k_root(game_dir):
        return ("rpgm_2k", game_dir)

    if find_nscripter_root(game_dir):
        return ("nscripter", game_dir)

    return None


def resolve_game_engine(game_dir: str, aes_key: Optional[str] = None) -> Tuple[str, str, str]:
    from .extractor import _has_unextracted_archives, _iter_nearby_game_dirs

    game_dir = os.path.abspath(game_dir)
    if not os.path.isdir(game_dir):
        raise FileNotFoundError(f"游戏目录不存在: {game_dir}")

    hit = _detect_game_engine_exact(game_dir, aes_key=aes_key)
    if hit:
        return hit[0], hit[1], game_dir

    for cand in _iter_nearby_game_dirs(game_dir):
        hit = _detect_game_engine_exact(cand, aes_key=aes_key)
        if hit:
            return hit[0], hit[1], cand

    archives = _has_unextracted_archives(game_dir)
    if archives:
        raise RuntimeError(
            f"目录中检测到未解压的压缩包（{', '.join(archives[:3])}），请先解压后再选择解压后的游戏根目录。"
        )

    raise RuntimeError(
        f"未能自动识别游戏引擎目录: {game_dir}\n"
        "支持引擎：Ren'Py、NW.js（RPGM MV/MZ/Tyrano/HTML5）、独立 Twine HTML、Unity（XUnity）、Kirikiri、RPGM XP/VX/VX Ace、Wolf RPG。"
    )


def detect_game_engine(game_dir: str) -> Tuple[str, str]:
    eng, detail, _root = resolve_game_engine(game_dir)
    return eng, detail


def find_running_game_exes(game_dir: str) -> List[str]:
    if sys.platform != "win32":
        return []
    base = os.path.abspath(game_dir)
    probe_dirs = [base]
    if os.path.basename(base).lower() in ("data", "bin", "www", "game"):
        parent = os.path.dirname(base)
        if parent and parent != base:
            probe_dirs.append(parent)

    exe_names: Dict[str, str] = {}
    for d in probe_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for fn in os.listdir(d):
                low = fn.lower()
                if (
                    low.endswith(".exe")
                    and not low.startswith(("unins", "unitycrashhandler", "gametranslator", "setup", "redist"))
                    and os.path.isfile(os.path.join(d, fn))
                ):
                    exe_names[low] = fn
        except OSError:
            continue
    if not exe_names:
        return []

    try:
        kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL,
            timeout=5,
            **kwargs,
        ).decode("mbcs", errors="ignore")
    except Exception:
        return []

    running: List[str] = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith('"'):
            continue
        end_q = line.find('"', 1)
        if end_q <= 1:
            continue
        proc_name = line[1:end_q].lower()
        if proc_name in exe_names and exe_names[proc_name] not in running:
            running.append(exe_names[proc_name])
    return running


def _norm_match_tokens(name: str) -> set[str]:
    s = re.sub(r"(_extracted|\.zh|\.json)+$", "", name.lower())
    toks = re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff\u3040-\u30ff]{2,}", s)
    stop = {"win", "windows", "x64", "x86", "pc", "game", "data", "bin", "www", "demo", "ver", "version", "full", "eng", "jp", "cn", "zh", "manualtransfile"}
    return {t for t in toks if t not in stop and not re.match(r"^v?\d+$", t)}


def check_translation_match_and_completeness(
    json_path: str,
    game_dir: str,
    logs_dir: Optional[str] = None,
) -> Dict[str, Any]:
    stem = os.path.basename(json_path)
    for suf in (".zh.json", ".json"):
        if stem.lower().endswith(suf):
            stem = stem[: -len(suf)]
            break

    is_generic = stem.lower() in ("manualtransfile", "manualtransfile_extracted", "translations", "output")
    resolved_dir = os.path.abspath(game_dir)
    try:
        _e, _d, resolved_dir = resolve_game_engine(resolved_dir)
    except Exception:
        pass

    game_names = [os.path.basename(resolved_dir)]
    parent_dir = os.path.dirname(resolved_dir)
    if parent_dir and parent_dir != resolved_dir:
        game_names.append(os.path.basename(parent_dir))

    json_toks = _norm_match_tokens(stem)
    game_toks = set()
    for gn in game_names:
        game_toks |= _norm_match_tokens(gn)

    name_mismatch = False
    if not is_generic and json_toks and game_toks and json_toks.isdisjoint(game_toks):
        name_mismatch = True

    incomplete = False
    translated_total = 0
    total_entries = 0
    ldir = logs_dir or LOGS_DIR
    report_path = os.path.join(ldir, f"{stem}_report.json")
    if os.path.isfile(report_path):
        try:
            with open(report_path, "r", encoding="utf-8") as rf:
                rep = json.load(rf)
            if rep.get("completed") is False:
                incomplete = True
            translated_total = int(rep.get("translated_total") or 0)
            total_entries = int(rep.get("total_entries") or 0)
        except Exception:
            pass

    return {
        "name_mismatch": name_mismatch,
        "incomplete": incomplete,
        "json_name": os.path.basename(json_path),
        "game_label": game_names[1] if (game_names[0].lower() in ("data", "bin", "www", "game") and len(game_names) > 1) else game_names[0],
        "translated_total": translated_total,
        "total_entries": total_entries,
    }


def inject_script_into_html(
    html_path: str,
    script_name: str = "zh_patch_nwjs.js",
    inline_dict: Dict[str, str] | None = None,
    font_scale: float = 1.0,
    collect_missing: bool = False,
) -> str:
    bak_path = html_path + ".zh_bak"
    if not os.path.isfile(bak_path):
        shutil.copy2(html_path, bak_path)

    with open(html_path, "r", encoding="utf-8", errors="replace") as f:
        html_src = f.read()

    block_re = re.compile(re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END), re.S)
    html_src = block_re.sub("", html_src)

    clamped_scale = max(0.70, min(1.15, float(font_scale or 1.0)))
    opts_parts: List[str] = []
    if abs(clamped_scale - 1.0) > 0.005:
        opts_parts.append(f"window.__ZH_PATCH_FONT_SCALE__={clamped_scale:.2f};")
    if collect_missing:
        opts_parts.append("window.__ZH_PATCH_COLLECT_MISSING__=true;")
    opts_tag = f"<script>{''.join(opts_parts)}</script>" if opts_parts else ""

    inline_tag = ""
    if inline_dict is not None:
        dumped = json.dumps(inline_dict, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        inline_tag = f"<script>window.__ZH_PATCH_INLINE_DICT__={dumped};</script>"

    tag = f'\n{PATCH_TAG_START}{opts_tag}{inline_tag}<script src="{script_name}"></script>{PATCH_TAG_END}\n'
    if re.search(r"</body>", html_src, re.I):
        html_src = re.sub(r"</body>", lambda _m: tag + "</body>", html_src, count=1, flags=re.I)
    elif re.search(r"</html>", html_src, re.I):
        html_src = re.sub(r"</html>", lambda _m: tag + "</html>", html_src, count=1, flags=re.I)
    else:
        html_src = html_src + tag

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_src)
    return bak_path


def escape_xunity_str(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("=", "\\=")
    )


_XUNITY_RICH_TAG_RE = re.compile(
    r"</?(?:color|b|i|u|s|size|material|quad|sprite|link|align|indent|margin|mspace|nobr|noparse|page|pos|rotate|space|style|sub|sup|voffset|width|alpha|cspace|font|line-height|line-indent|lowercase|uppercase|smallcaps|br)(?:=[^>\n]{0,40})?>",
    re.I,
)
_XUNITY_HAS_WORD_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]|[A-Za-z]{2,}")


def format_xunity_dict(changed_map: Dict[str, str]) -> str:
    lines = [
        "// Generated by LocalGameTranslator for BepInEx + XUnity.AutoTranslator",
        f"// Entries: {len(changed_map)}",
    ]
    emitted_keys: set[str] = set()
    extra_fallbacks: List[Tuple[str, str]] = []
    regex_candidates: List[Tuple[int, int, str]] = []
    seen_regex_keys: set[str] = set()

    def _emit_pair(ek: str, ev: str):
        if ek in emitted_keys or not ek.strip() or not ev.strip() or ek == ev:
            return
        if ek.lstrip().startswith(('r:"', 'sr:"')):
            return
        plain_ek = _XUNITY_RICH_TAG_RE.sub("", ek).strip()
        if not _XUNITY_HAS_WORD_RE.search(plain_ek):
            return
        emitted_keys.add(ek)
        lines.append(f"{escape_xunity_str(ek)}={escape_xunity_str(ev)}")

    for k, v in changed_map.items():
        if not k.strip() or not v.strip() or v == k:
            continue
        _emit_pair(k, v)

        kp, ki, ks = strip_outer_style_tags(k)
        if kp.startswith("<") and ki.strip():
            _vp, vi, _vs = strip_outer_style_tags(v)
            if vi.strip() and vi.strip() != ki.strip():
                extra_fallbacks.append((ki.strip(), vi.strip()))

        if "\n" in k:
            k_norm = k.replace("\r\n", "\n")
            v_norm = v.replace("\r\n", "\n")
            if "\n" in v_norm:
                k_lines = k_norm.split("\n")
                v_lines = v_norm.split("\n")
                if len(k_lines) == len(v_lines) >= 2:
                    for kl, vl in zip(k_lines, v_lines):
                        kls, vls = kl.strip(), vl.strip()
                        if (
                            kls
                            and vls
                            and kls != vls
                            and _XUNITY_HAS_WORD_RE.search(_XUNITY_RICH_TAG_RE.sub("", kls))
                            and len(vls) <= max(len(kls) * 3 + 12, 24)
                        ):
                            extra_fallbacks.append((kls, vls))
            n_lines = k_norm.count("\n") + 1
            if 2 <= n_lines <= 4 and len(k_norm) <= 600:
                v_parts = [ln.strip() for ln in v_norm.split("\n") if ln.strip()]
                if v_parts:
                    v_join_sep = "" if re.search(r"[\u4e00-\u9fff]", v_norm) else " "
                    v_joined = v_join_sep.join(v_parts)
                    k_1sp = re.sub(r"[ \t]*\n[ \t]*", " ", k_norm).strip()
                    if k_1sp and k_1sp != k and k_1sp != v_joined:
                        extra_fallbacks.append((k_1sp, v_joined))
                    if " \n" in k_norm:
                        k_2sp = re.sub(r" \n[ \t]*", "  ", k_norm)
                        k_2sp = re.sub(r"[ \t]*\n[ \t]*", " ", k_2sp).strip()
                        if k_2sp and k_2sp != k_1sp and k_2sp != k and k_2sp != v_joined:
                            extra_fallbacks.append((k_2sp, v_joined))

        if "\n" not in k:
            k_s = k.strip()
            v_s = v.strip()
            plain_k = _XUNITY_RICH_TAG_RE.sub("", k_s).strip()
            plain_v = _XUNITY_RICH_TAG_RE.sub("", v_s).strip()
            exact_colon = k_s.endswith(":") and not k_s.endswith("::") and (v_s.endswith(":") or v_s.endswith("："))
            rich_colon = (
                not exact_colon
                and plain_k.endswith(":")
                and not plain_k.endswith("::")
                and (plain_v.endswith(":") or plain_v.endswith("："))
            )
            r_key = k_s if exact_colon else plain_k
            r_val = v_s if exact_colon else plain_v
            if (
                (exact_colon or rich_colon)
                and 3 <= len(r_key) <= 44
                and not r_key.lower().startswith(("r:", "sr:"))
                and r_key not in seen_regex_keys
            ):
                k_words = re.findall(r"[A-Za-z]{2,}", plain_k)
                if 1 <= len(k_words) <= 5:
                    pat = rf"^{re.escape(r_key).replace(chr(92) + ' ', ' ')}\s*([^\n]+)$"
                    try:
                        re.compile(pat)
                    except re.error:
                        continue
                    seen_regex_keys.add(r_key)
                    pat_esc = pat.replace("=", "\\=").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n")
                    val_esc = escape_xunity_str(r_val)
                    regex_candidates.append((len(k_words), len(r_key), f'sr:"{pat_esc}"={val_esc}$1'))

    for fk, fv in extra_fallbacks:
        _emit_pair(fk, fv)

    regex_candidates.sort(key=lambda item: (item[0], item[1]))
    regex_rules = [rule for _wc, _ln, rule in regex_candidates[:1500]]

    if emitted_keys:
        lines.append("")
        lines.append("// Inline rich-text, quote, multi-line & UI dynamic splitters")
        lines.append(r'sr:"^([^\n]+?)(<color=[^>\n]+>[\s\S]+?</color>)([\s\S]*)$"=$1$2$3')
        lines.append(r'sr:"^(<color=[^>\n]+>[\s\S]+?</color>)([^\n]+)$"=$1$2')
        lines.append(r'sr:"^([^\n]+)\n\n([\s\S]+)$"=$1\n\n$2')
        lines.append(r'sr:"^([^\n]+)\n([\s\S]+)$"=$1\n$2')
        lines.append(r'sr:"^([^\n]+?)(\{\{[A-Z]+\}\})([^\n]*)$"=$1$2$3')
        lines.append(r'sr:"^(\{\{[A-Z]+\}\})([^\n]+)$"=$1$2')
        lines.append(r'sr:"^([^\n]+?)(<b>[^<\n]+</b>)([^\n]*)$"=$1$2$3')
        lines.append(r'sr:"^(<b>[^<\n]+</b>)([^\n]+)$"=$1$2')
        lines.append(r'sr:"^\"([\s\S]+)\"$"="$1"')
        lines.append(r'sr:"^([^\n.!?]+?)\s{2,}([^\n]+)$"=$1  $2')
        lines.append(r'sr:"^([^\n]+?)\s+([x×]\d+)$"=$1 $2')
        lines.append(r'sr:"^([^\n(]+?)\s*(\([+\-]?\d[\d.,%a-zA-Z\s]{0,12}\))$"=$1 $2')
        lines.append(r'sr:"^([^\n(]+?)\(([A-Z][a-z]{1,16})\)$"=$1($2)')
        lines.append(r'sr:"^\(([A-Z][a-z]{1,16})\)$"=($1)')
        lines.append(r'sr:"^([A-Z][a-z]{2,18})\s+([A-Z][a-z]{2,18}(?:\s+[A-Z][a-z]{2,18}){0,3})$"=$1 $2')

    if regex_rules:
        lines.append("")
        lines.append("// Dynamic colon-label recursive splitters")
        lines.extend(regex_rules)

    return "\n".join(lines) + "\n"


def build_unity_xunity_patch_package(changed_map: Dict[str, str], out_dir: str) -> str:
    txt_dir = os.path.join(out_dir, "BepInEx", "Translation", "zh", "Text")
    os.makedirs(txt_dir, exist_ok=True)
    dict_path = os.path.join(txt_dir, "_LocalGameTranslator.txt")
    with open(dict_path, "w", encoding="utf-8") as f:
        f.write(format_xunity_dict(changed_map))

    with open(os.path.join(out_dir, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(
            "=== Unity (BepInEx + XUnity.AutoTranslator) 中文词典补丁包 ===\n"
            f"有效译文条数: {len(changed_map):,}\n\n"
            "【安装方法】\n"
            "1. 确保 Unity 游戏已安装 BepInEx 与 XUnity.AutoTranslator 插件；\n"
            "2. 把本目录内的 BepInEx 文件夹整体复制到游戏根目录合并；\n"
            "3. 确认 BepInEx\\config\\AutoTranslatorConfig.ini 中 Language=zh（若语言目录为 zh-CN，可把 zh 改名为 zh-CN）。\n"
        )
    return out_dir


def build_rpgm_ruby_patch_package(changed_map: Dict[str, str], out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
        json.dump(changed_map, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out_dir, "zh_patch_rgss.rb"), "w", encoding="utf-8") as f:
        f.write(RGSS_PATCH_RB)
    with open(os.path.join(out_dir, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(
            "=== RPG Maker XP / VX / VX Ace (RGSS) 无损中文补丁包 ===\n"
            f"有效译文条数: {len(changed_map):,}\n\n"
            "【安装方法（二选一，均不破坏原版 .rvdata2）】\n"
            "方式 A（RGSS 脚本直挂）：把 zh_patch.json 复制到游戏根目录，在脚本编辑器 Main 上方新建脚本页粘贴 zh_patch_rgss.rb 保存即可；\n"
            "方式 B（外部工具回填）：直接将 50_output\\*.zh.json 导入 Translator++ 或 MTool 写回游戏。\n"
        )
    return out_dir


def build_wolf_patch_package(changed_map: Dict[str, str], out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
        json.dump(changed_map, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out_dir, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(
            "=== Wolf RPG Editor 中文补丁包 ===\n"
            f"有效译文条数: {len(changed_map):,}\n\n"
            "【安装方法】\n"
            "1. 若游戏目录包含已解包的 JSON 数据表，可直接用本工具「安装中文补丁」无损备份并写回；\n"
            "2. 若为加密 Data.wolf 封包，可配合 WolfTrans / MTool 导入 zh_patch.json 回填。\n"
        )
    return out_dir


_KAG_PATCH_SPLIT_RE = re.compile(r"(\[[^\]]*\])")
_KAG_PATCH_ATTR_RE = re.compile(r'(\b(?:text|caption|title)\s*=\s*")([^"]+)(")', re.I)
_KAG_PATCH_SPEAKER_RE = re.compile(r"^(\s*【)([^】]{1,32})(】\s*)(.*)$")


def _patch_kirikiri_ks_text(content: str, changed_map: Dict[str, str]) -> Tuple[str, int]:
    norm_map = {k.strip(): v for k, v in changed_map.items() if k.strip()}
    hits = 0
    out_lines: List[str] = []

    def lookup(s: str) -> str | None:
        if s in changed_map:
            return changed_map[s]
        st = s.strip()
        if st in norm_map:
            lead = s[: len(s) - len(s.lstrip(" \t"))]
            trail = s[len(s.rstrip(" \t")) :]
            return lead + norm_map[st] + trail
        return None

    def translate_plain_or_speaker(seg: str) -> Tuple[str, int]:
        direct = lookup(seg)
        if direct is not None:
            return direct, 1
        ms = _KAG_PATCH_SPEAKER_RE.match(seg)
        if ms:
            p1, spk, p3, rest = ms.groups()
            sub_hits = 0
            tr_spk = lookup(spk)
            if tr_spk is not None:
                spk = tr_spk
                sub_hits += 1
            if rest.strip():
                tr_rest = lookup(rest)
                if tr_rest is not None:
                    rest = tr_rest
                    sub_hits += 1
            if sub_hits > 0:
                return p1 + spk + p3 + rest, sub_hits
        return seg, 0

    for raw_line in content.splitlines(keepends=True):
        nl = ""
        if raw_line.endswith("\r\n"):
            line, nl = raw_line[:-2], "\r\n"
        elif raw_line.endswith("\n"):
            line, nl = raw_line[:-1], "\n"
        else:
            line = raw_line

        stripped = line.strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("*"):
            out_lines.append(raw_line)
            continue

        def _rep_attr(m: re.Match[str]) -> str:
            nonlocal hits
            tr_v = lookup(m.group(2))
            if tr_v is not None:
                hits += 1
                return m.group(1) + tr_v.replace('"', "'") + m.group(3)
            return m.group(0)

        new_line = _KAG_PATCH_ATTR_RE.sub(_rep_attr, line)
        if stripped.startswith("@"):
            out_lines.append(new_line + nl)
            continue

        m_lead_tags = re.match(r"^(\s*(?:\[[^\]]*\]\s*)*)", new_line)
        m_trail_tags = re.search(r"((?:\s*\[[^\]]*\])+\s*)$", new_line)
        lead_t = m_lead_tags.group(1) if m_lead_tags else ""
        trail_t = m_trail_tags.group(1) if m_trail_tags else ""
        mid = new_line[len(lead_t) : len(new_line) - len(trail_t) if trail_t else len(new_line)]
        if mid.strip() and "[" not in mid:
            tr_mid, mh = translate_plain_or_speaker(mid)
            if mh > 0:
                hits += mh
                out_lines.append(lead_t + tr_mid + trail_t + nl)
                continue

        parts = _KAG_PATCH_SPLIT_RE.split(new_line)
        for i in range(0, len(parts), 2):
            seg = parts[i]
            if not seg.strip():
                continue
            tr_seg, sh = translate_plain_or_speaker(seg)
            if sh > 0:
                parts[i] = tr_seg
                hits += sh
        out_lines.append("".join(parts) + nl)

    return "".join(out_lines), hits


def _patch_json_tree_strings(obj: Any, changed_map: Dict[str, str]) -> int:
    hits = 0
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if isinstance(v, str) and v in changed_map:
                obj[k] = changed_map[v]
                hits += 1
            elif isinstance(v, (dict, list)):
                hits += _patch_json_tree_strings(v, changed_map)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, str) and v in changed_map:
                obj[i] = changed_map[v]
                hits += 1
            elif isinstance(v, (dict, list)):
                hits += _patch_json_tree_strings(v, changed_map)
    return hits


def build_renpy_patch_package(changed_map: Dict[str, str], out_dir: str, include_font: bool = True) -> str:
    game_dir = os.path.join(out_dir, "game")
    os.makedirs(game_dir, exist_ok=True)

    with open(os.path.join(game_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
        json.dump(changed_map, f, ensure_ascii=False, separators=(",", ":"))

    with open(os.path.join(game_dir, "z_zh_patch.rpy"), "w", encoding="utf-8") as f:
        f.write(RENPY_PATCH_RPY)

    font_copied = None
    if include_font:
        font_src = pick_chinese_font()
        if font_src:
            fonts_dir = os.path.join(game_dir, "fonts")
            os.makedirs(fonts_dir, exist_ok=True)
            shutil.copy2(font_src, os.path.join(fonts_dir, "zh_font.ttf"))
            font_copied = os.path.basename(font_src)

    with open(os.path.join(out_dir, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(
            "=== Ren'Py 无损中文补丁包 ===\n"
            f"有效译文条数: {len(changed_map):,}\n"
            f"内置中文字体: {font_copied or '未找到系统字体，请自行放 fonts/zh_font.ttf'}\n\n"
            "【安装方法】\n"
            "把本目录内的 game 文件夹直接复制到游戏根目录（与原 game 文件夹合并），\n"
            "或在主程序 GameTranslator.exe 第 3 栏选中游戏目录点击「安装中文补丁」自动安装。\n\n"
            "【还原方法】\n"
            "删除游戏 game 目录下的 z_zh_patch.rpy、z_zh_patch.rpyc、zh_patch.json 与 fonts\\zh_font.ttf 即可。\n"
        )
    return out_dir


def build_nwjs_patch_package(changed_map: Dict[str, str], out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)

    with open(os.path.join(out_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
        json.dump(changed_map, f, ensure_ascii=False, separators=(",", ":"))

    with open(os.path.join(out_dir, "zh_patch_nwjs.js"), "w", encoding="utf-8") as f:
        f.write(NWJS_PATCH_JS)

    with open(os.path.join(out_dir, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(
            "=== NW.js / RPG Maker MV & MZ 无损中文补丁包 ===\n"
            f"有效译文条数: {len(changed_map):,}\n\n"
            "【推荐安装方法（全自动无损）】\n"
            "在主程序 GameTranslator.exe 第 3 栏选择游戏根目录并点击「安装中文补丁」即可自动注入并生成卸载脚本。\n\n"
            "【手动安装方法】\n"
            "1. 把 zh_patch.json 和 zh_patch_nwjs.js 复制到游戏 index.html 同级目录（RPG Maker MV 通常在 www\\ 下，MZ 和普通 NW.js 在根目录）；\n"
            "2. 用记事本打开 index.html，在 </body> 前加一行：\n"
            '   <script src="zh_patch_nwjs.js"></script>\n'
        )
    return out_dir


def _read_text_for_patch(path: str) -> Tuple[str, str]:
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace"), "utf-8-sig"
    for enc in ("utf-8", "cp932"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def install_patch_to_game(
    json_path: str,
    game_dir: str,
    forced_engine: str = "auto",
    install_unity_runtime: Optional[bool] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    unity_cache_dir: Optional[str] = None,
    unity_fonts_dir: Optional[str] = None,
    unity_demosaic_mode: str = "none",
    unity_inspector_mode: str = "none",
    include_cheat_box: bool = False,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
    font_scale: float = 1.0,
    collect_missing: bool = False,
    aes_key: Optional[str] = None,
) -> Tuple[str, str]:
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    changed = filter_changed_translations(raw)
    if not changed:
        raise RuntimeError(f"译文文件中没有可注入的已翻译条目: {json_path}")

    if forced_engine == "auto":
        engine, target, resolved_root = resolve_game_engine(game_dir, aes_key=aes_key)
    elif forced_engine == "renpy":
        resolved_root = os.path.abspath(game_dir)
        sub_game = os.path.join(resolved_root, "game")
        target = sub_game if os.path.isdir(sub_game) else resolved_root
        engine = "renpy"
    elif forced_engine in (
        "nwjs", "twine", "unity", "kirikiri", "rpgm_ruby", "wolf",
        "electron", "godot", "artemis", "webgal", "monogatari",
        "gamemaker", "rpgm_2k", "nscripter", "pgmmv", "unreal",
    ):
        det_eng, target, resolved_root = resolve_game_engine(game_dir, aes_key=aes_key)
        engine = forced_engine if forced_engine != "nwjs" or det_eng != "twine" else "twine"
    else:
        raise ValueError(f"不支持的引擎类型: {forced_engine}")

    game_root = os.path.dirname(target) if engine == "renpy" and os.path.basename(target).lower() == "game" else resolved_root
    if log_cb and os.path.normcase(game_root) != os.path.normcase(os.path.abspath(game_dir)):
        log_cb(f"[自动寻根] 已自动定位实际游戏目录: {game_root}")

    running_exes = find_running_game_exes(game_root)
    if running_exes:
        raise RuntimeError(
            f"检测到游戏主程序正在运行（{', '.join(running_exes)}），文件处于占用状态。\n"
            "请先完全关闭游戏窗口，再点击「安装中文补丁」。"
        )

    if engine == "renpy":
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump(changed, f, ensure_ascii=False, separators=(",", ":"))
        with open(os.path.join(target, "z_zh_patch.rpy"), "w", encoding="utf-8") as f:
            f.write(RENPY_PATCH_RPY)
        old_rpyc = os.path.join(target, "z_zh_patch.rpyc")
        if os.path.isfile(old_rpyc):
            os.remove(old_rpyc)
        clamped_scale = max(0.70, min(1.15, float(font_scale or 1.0)))
        opts_path = os.path.join(target, "zh_patch_opts.json")
        if abs(clamped_scale - 1.0) > 0.005 or collect_missing:
            with open(opts_path, "w", encoding="utf-8") as of:
                json.dump(
                    {"font_scale": round(clamped_scale, 2), "collect_missing": bool(collect_missing)},
                    of,
                    ensure_ascii=False,
                )
        elif os.path.isfile(opts_path):
            os.remove(opts_path)
        cb_rpy = os.path.join(target, RENPY_CHEAT_BOX_FILENAME)
        cb_rpyc = os.path.join(target, RENPY_CHEAT_BOX_FILENAME + "c")
        if include_cheat_box:
            with open(cb_rpy, "w", encoding="utf-8") as cbf:
                cbf.write(RENPY_CHEAT_BOX_RPY)
            if os.path.isfile(cb_rpyc):
                os.remove(cb_rpyc)
        else:
            for stale in (cb_rpy, cb_rpyc):
                if os.path.isfile(stale):
                    os.remove(stale)
        font_src = pick_chinese_font(
            required_texts=changed.values(),
            prefer_ttf_only=True,
            allow_download=True,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        if font_src:
            fonts_dir = os.path.join(target, "fonts")
            os.makedirs(fonts_dir, exist_ok=True)
            shutil.copy2(font_src, os.path.join(fonts_dir, "zh_font.ttf"))

        rel_game = os.path.relpath(target, game_root)
        uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
        _write_uninstall_bat(
            uninst,
            rel_deletes=[
                os.path.join(rel_game, "z_zh_patch.rpy"),
                os.path.join(rel_game, "z_zh_patch.rpyc"),
                os.path.join(rel_game, "zh_patch.json"),
                os.path.join(rel_game, "zh_patch_opts.json"),
                os.path.join(rel_game, "_untranslated_dump.json"),
                os.path.join(rel_game, RENPY_CHEAT_BOX_FILENAME),
                os.path.join(rel_game, RENPY_CHEAT_BOX_FILENAME + "c"),
                os.path.join(rel_game, "fonts", "zh_font.ttf"),
            ],
            rel_restore_pair=None,
            done_msg="Ren'Py Chinese patch removed.",
        )
        cb_note = "，已附带数据修改箱（右上角「改」/ Shift+O）" if include_cheat_box else ""
        return ("renpy", f"已安装 Ren'Py 补丁到 {target}（{len(changed):,} 条译文{cb_note}），卸载脚本: {uninst}")

    if engine == "unity":
        from .unity_runtime import (
            apply_unity_demosaic_plugin,
            apply_unity_inspector_plugin,
            install_unity_runtime_and_config,
            inspect_unity_game,
        )

        profile = inspect_unity_game(game_root)
        want_runtime = profile.is_full_game_dir if install_unity_runtime is None else bool(install_unity_runtime)

        created_files: List[str] = []
        inspector_files_tracked: List[str] = []
        removed_demosaic_rels: List[str] = []
        removed_inspector_rels: List[str] = []
        backups_u: List[Tuple[str, str]] = []
        runtime_notes: List[str] = []
        rt_desc = ""

        manifest_path = os.path.join(game_root, "zh_patch_manifest.json")
        prev_inspector_files: List[str] = []
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    prev_inspector_files = list((json.load(mf) or {}).get("inspector_files") or [])
            except Exception:
                prev_inspector_files = []

        if want_runtime or profile.is_full_game_dir:
            rt_report = install_unity_runtime_and_config(
                game_root,
                source_keys=changed.keys(),
                install_runtime=want_runtime,
                cache_dir=unity_cache_dir,
                fonts_dir=unity_fonts_dir,
                log_cb=log_cb,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            created_files.extend(rt_report.created_files)
            backups_u.extend(rt_report.backups)
            runtime_notes.extend(rt_report.notes)
            parts_desc = []
            if rt_report.installed_bepinex:
                parts_desc.append(f"已安装 BepInEx({rt_report.profile.backend.upper()}/{rt_report.profile.arch})")
            if rt_report.installed_xunity:
                parts_desc.append("已安装 XUnity.AutoTranslator 5.6.4")
            parts_desc.append(f"字体锚定={rt_report.tmp_font_value}")

            if unity_demosaic_mode and unity_demosaic_mode != "none":
                dm_dlls, dm_created, dm_removed, dm_notes = apply_unity_demosaic_plugin(
                    game_root,
                    mode=unity_demosaic_mode,
                    ensure_bepinex=want_runtime,
                    cache_dir=unity_cache_dir,
                    log_cb=log_cb,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                )
                created_files.extend(dm_created)
                removed_demosaic_rels.extend(dm_removed)
                runtime_notes.extend(dm_notes)
                if dm_dlls:
                    parts_desc.append(f"去码插件={','.join(dm_dlls)}")

            if unity_inspector_mode and unity_inspector_mode != "none":
                ins_label, ins_created, ins_removed, ins_notes = apply_unity_inspector_plugin(
                    game_root,
                    mode=unity_inspector_mode,
                    ensure_bepinex=want_runtime,
                    previous_files=prev_inspector_files,
                    cache_dir=unity_cache_dir,
                    log_cb=log_cb,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                )
                created_files.extend(ins_created)
                inspector_files_tracked = list(ins_created)
                removed_inspector_rels.extend(ins_removed)
                runtime_notes.extend(ins_notes)
                if ins_label:
                    parts_desc.append(f"检查器={ins_label}")

            rt_desc = "；" + "，".join(parts_desc)

        txt_dir = os.path.join(game_root, "BepInEx", "Translation", "zh", "Text")
        os.makedirs(txt_dir, exist_ok=True)
        dict_path = os.path.join(txt_dir, "_LocalGameTranslator.txt")
        rel_dict = os.path.relpath(dict_path, game_root)
        if not os.path.exists(dict_path) and rel_dict not in created_files:
            created_files.append(rel_dict)
        with open(dict_path, "w", encoding="utf-8") as f:
            f.write(format_xunity_dict(changed))

        autogen_path = os.path.join(txt_dir, "_AutoGeneratedTranslations.txt")
        rel_autogen = os.path.relpath(autogen_path, game_root)
        if not os.path.exists(autogen_path):
            with open(autogen_path, "w", encoding="utf-8") as af:
                af.write("")
            if rel_autogen not in created_files:
                created_files.append(rel_autogen)

        manifest_path = os.path.join(game_root, "zh_patch_manifest.json")
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    old_mf = json.load(mf)
                removed_norm = {
                    os.path.normcase(os.path.normpath(r))
                    for r in (removed_demosaic_rels + removed_inspector_rels)
                }
                old_created = [
                    x for x in (old_mf.get("created_files") or [])
                    if os.path.normcase(os.path.normpath(str(x))) not in removed_norm
                ]
                for cf in created_files:
                    if cf not in old_created:
                        old_created.append(cf)
                created_files = old_created
                if not unity_inspector_mode or unity_inspector_mode == "none":
                    inspector_files_tracked = [
                        x for x in (old_mf.get("inspector_files") or [])
                        if os.path.normcase(os.path.normpath(str(x))) not in removed_norm
                    ]
                old_baks = [tuple(x) for x in (old_mf.get("backups") or []) if isinstance(x, (list, tuple)) and len(x) == 2]
                for bp in backups_u:
                    if bp not in old_baks:
                        old_baks.append(bp)
                backups_u = old_baks  # type: ignore[assignment]
            except Exception:
                pass

        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(
                {
                    "engine": "unity",
                    "created_files": created_files,
                    "inspector_files": inspector_files_tracked,
                    "backups": backups_u,
                },
                mf,
                ensure_ascii=False,
                indent=2,
            )

        empty_dirs_rel: List[str] = []
        seen_d = set()
        for cf in created_files:
            cur_d = os.path.dirname(cf)
            while cur_d and cur_d not in (".", "\\", "/"):
                k = os.path.normcase(cur_d)
                if k not in seen_d:
                    seen_d.add(k)
                    empty_dirs_rel.append(cur_d)
                nxt = os.path.dirname(cur_d)
                if nxt == cur_d:
                    break
                cur_d = nxt
        empty_dirs_rel.sort(key=lambda d: (d.count(os.sep) + d.count("/"), len(d)), reverse=True)

        bat_deletes = list(dict.fromkeys(list(created_files) + [rel_dict, "zh_patch_manifest.json"]))
        uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
        _write_uninstall_bat(
            uninst,
            rel_deletes=bat_deletes,
            rel_restore_pairs=backups_u,
            rel_rm_empty_dirs=empty_dirs_rel,
            done_msg="Unity Chinese patch (dictionary + installed BepInEx/XUnity runtime) removed cleanly.",
        )
        note_str = f"（{'；'.join(runtime_notes)}）" if runtime_notes else ""
        return (
            "unity",
            f"已安装 Unity 中文补丁到 {game_root}（词典 {len(changed):,} 条{rt_desc}）{note_str}，支持一键无损卸载。",
        )

    if engine == "electron":
        from .extra_engines import install_electron_patch
        return install_electron_patch(
            game_root, changed, NWJS_PATCH_JS, PATCH_TAG_START, PATCH_TAG_END,
            _write_uninstall_bat, font_scale=font_scale, collect_missing=collect_missing,
        )

    if engine == "godot":
        from .extra_engines import install_godot_patch
        return install_godot_patch(
            game_root, changed, pick_chinese_font, _write_uninstall_bat,
            log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event,
        )

    if engine == "artemis":
        from .extra_engines import install_artemis_patch
        return install_artemis_patch(game_root, changed, _write_uninstall_bat)

    if engine == "webgal":
        from .extra_engines import install_webgal_patch
        return install_webgal_patch(game_root, changed, _write_uninstall_bat)

    if engine == "monogatari":
        from .extra_engines import install_monogatari_patch
        return install_monogatari_patch(game_root, changed, _write_uninstall_bat)

    if engine == "gamemaker":
        from .extra_engines import install_gamemaker_patch
        return install_gamemaker_patch(game_root, changed, _write_uninstall_bat)

    if engine == "rpgm_2k":
        from .extra_engines import install_rpgm_2k_patch
        return install_rpgm_2k_patch(game_root, changed, _write_uninstall_bat)

    if engine == "nscripter":
        from .extra_engines import install_nscripter_patch
        return install_nscripter_patch(game_root, changed, _write_uninstall_bat)

    if engine == "pgmmv":
        from .extra_engines import install_pgmmv_patch
        return install_pgmmv_patch(
            game_root, changed, pick_chinese_font, _write_uninstall_bat,
            log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event,
        )

    if engine == "unreal":
        from .extra_engines import install_unreal_patch
        return install_unreal_patch(
            game_root, changed, pick_chinese_font, _write_uninstall_bat,
            log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event,
            aes_key=aes_key,
        )

    if engine == "kirikiri":
        ks_dir = target
        patched_files = 0
        total_hits = 0
        backups: List[Tuple[str, str]] = []
        created_k: List[str] = []
        if os.path.isdir(ks_dir):
            for root, _, files in os.walk(ks_dir):
                for fn in sorted(files):
                    if not fn.lower().endswith(".ks"):
                        continue
                    full = os.path.join(root, fn)
                    bak = full + ".zh_bak"
                    src_read = bak if os.path.isfile(bak) else full
                    content, orig_enc = _read_text_for_patch(src_read)
                    new_content, hits = _patch_kirikiri_ks_text(content, changed)
                    if hits > 0 and new_content != content:
                        if not os.path.isfile(bak):
                            shutil.copy2(full, bak)
                        write_enc = "utf-16" if orig_enc in ("utf-16", "cp932") else orig_enc
                        with open(full, "w", encoding=write_enc, newline="") as wf:
                            wf.write(new_content)
                        patched_files += 1
                        total_hits += hits
                        backups.append((os.path.relpath(bak, game_root), os.path.relpath(full, game_root)))
        else:
            from .archive_readers import build_xp3_archive, iter_xp3_entries
            xp3_overrides: Dict[str, bytes] = {}
            xp3_files = [
                os.path.join(game_root, fn)
                for fn in sorted(os.listdir(game_root))
                if fn.lower().endswith(".xp3") and os.path.isfile(os.path.join(game_root, fn)) and fn.lower() != "patch.xp3"
            ]
            for xp3_p in xp3_files:
                try:
                    ents, _enc_skip = iter_xp3_entries(xp3_p, exts=(".ks",))
                    for rel, blob in ents:
                        try:
                            txt = blob.decode("utf-16") if blob.startswith((b"\xff\xfe", b"\xfe\xff")) else blob.decode("utf-8-sig")
                        except UnicodeDecodeError:
                            txt = blob.decode("cp932", errors="replace")
                        new_txt, hits = _patch_kirikiri_ks_text(txt, changed)
                        if hits > 0 and new_txt != txt:
                            xp3_overrides[rel] = new_txt.encode("utf-16")
                            total_hits += hits
                except Exception:
                    continue
            if xp3_overrides:
                patch_xp3 = os.path.join(game_root, "patch.xp3")
                build_xp3_archive(xp3_overrides, patch_xp3)
                created_k.append("patch.xp3")
                patched_files = len(xp3_overrides)
        manifest_path = os.path.join(game_root, "zh_patch_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump({"engine": "kirikiri", "backups": backups, "created_files": created_k}, mf, ensure_ascii=False, indent=2)
        if created_k:
            _write_uninstall_bat(
                os.path.join(game_root, "uninstall_zh_patch.bat"),
                rel_deletes=created_k + ["zh_patch_manifest.json"],
                done_msg="Kirikiri patch.xp3 removed.",
            )
            return (
                "kirikiri",
                f"已生成无损 Kirikiri 外挂补丁 patch.xp3（回填 {patched_files} 个剧本 / {total_hits:,} 处，未改动原 .xp3）。",
            )
        return (
            "kirikiri",
            f"已无损回写 Kirikiri 剧本 {patched_files} 个（命中 {total_hits:,} 处，原文件均备份为 .zh_bak，可用本工具「卸载补丁」一键还原）。",
        )

    if engine == "rpgm_ruby":
        with open(os.path.join(game_root, "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump(changed, f, ensure_ascii=False, separators=(",", ":"))
        rb_path = os.path.join(game_root, "zh_patch_rgss.rb")
        with open(rb_path, "w", encoding="utf-8") as f:
            f.write(RGSS_PATCH_RB)
        uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
        _write_uninstall_bat(
            uninst,
            rel_deletes=["zh_patch.json", "zh_patch_rgss.rb"],
            rel_restore_pair=None,
            done_msg="RPG Maker RGSS patch files removed.",
        )
        return (
            "rpgm_ruby",
            f"已写入 RGSS 词典与挂钩脚本到 {game_root}（zh_patch.json + zh_patch_rgss.rb，{len(changed):,} 条译文；不破坏原版 .rvdata2，在脚本编辑器 Main 上方引入 zh_patch_rgss.rb 或用 Translator++ 导入即可生效）。",
        )

    if engine == "wolf":
        backups_w: List[Tuple[str, str]] = []
        patched_json = 0
        total_hits_w = 0
        for sub in ("dump", "Data/BasicData", "Data/MapData"):
            d = os.path.join(game_root, sub)
            if not os.path.isdir(d):
                continue
            for root, _, files in os.walk(d):
                for fn in sorted(files):
                    if not fn.lower().endswith(".json"):
                        continue
                    full = os.path.join(root, fn)
                    bak = full + ".zh_bak"
                    src_read = bak if os.path.isfile(bak) else full
                    try:
                        with open(src_read, "r", encoding="utf-8-sig") as rf:
                            obj = json.load(rf)
                        hits = _patch_json_tree_strings(obj, changed)
                        if hits > 0:
                            if not os.path.isfile(bak):
                                shutil.copy2(full, bak)
                            with open(full, "w", encoding="utf-8") as wf:
                                json.dump(obj, wf, ensure_ascii=False, indent=2)
                            patched_json += 1
                            total_hits_w += hits
                            backups_w.append((os.path.relpath(bak, game_root), os.path.relpath(full, game_root)))
                    except Exception:
                        continue
        with open(os.path.join(game_root, "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump(changed, f, ensure_ascii=False, separators=(",", ":"))
        manifest_path = os.path.join(game_root, "zh_patch_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump({"engine": "wolf", "backups": backups_w}, mf, ensure_ascii=False, indent=2)
        return (
            "wolf",
            f"已安装 Wolf RPG 补丁到 {game_root}（写入 zh_patch.json {len(changed):,} 条，无损回写 JSON 表 {patched_json} 个 / {total_hits_w:,} 处；可用「卸载补丁」一键还原）。",
        )

    html_path = target
    html_dir = os.path.dirname(html_path)
    is_standalone_twine = engine == "twine"
    if not is_standalone_twine:
        with open(os.path.join(html_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump(changed, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(html_dir, "zh_patch_nwjs.js"), "w", encoding="utf-8") as f:
        f.write(NWJS_PATCH_JS)
    bak_path = inject_script_into_html(
        html_path,
        "zh_patch_nwjs.js",
        inline_dict=changed if is_standalone_twine else None,
        font_scale=font_scale,
        collect_missing=collect_missing,
    )
    cb_js_path = os.path.join(html_dir, CHEAT_BOX_JS_FILENAME)
    if include_cheat_box and not is_standalone_twine:
        with open(cb_js_path, "w", encoding="utf-8") as cbf:
            cbf.write(LGT_CHEAT_BOX_JS)
    elif not include_cheat_box and os.path.isfile(cb_js_path):
        os.remove(cb_js_path)
    with open(html_path, "r", encoding="utf-8", errors="replace") as hf:
        html_after = inject_cheat_box_into_html(
            hf.read(),
            include_cheat_box=include_cheat_box,
            inline_js=is_standalone_twine,
        )
    with open(html_path, "w", encoding="utf-8") as hf:
        hf.write(html_after)

    rel_html = os.path.relpath(html_path, game_root)
    rel_bak = os.path.relpath(bak_path, game_root)
    rel_dir = os.path.relpath(html_dir, game_root)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    del_list = [
        os.path.join(rel_dir, "zh_patch_nwjs.js"),
        os.path.join(rel_dir, "_untranslated_dump.json"),
        os.path.join(rel_dir, CHEAT_BOX_JS_FILENAME),
    ]
    if not is_standalone_twine:
        del_list.insert(0, os.path.join(rel_dir, "zh_patch.json"))
    _write_uninstall_bat(
        uninst,
        rel_deletes=del_list,
        rel_restore_pair=(rel_bak, rel_html),
        done_msg=f"{engine.upper()} Chinese patch removed and original HTML restored.",
    )
    label = "独立 Twine HTML（内联词典免浏览器 CORS）" if is_standalone_twine else "NW.js"
    cb_note = "，已附带 RPG 数据修改箱（右上角「改」/ F9）" if include_cheat_box else ""
    return (engine, f"已安装 {label} 补丁到 {html_dir}（入口 {os.path.basename(html_path)}，{len(changed):,} 条译文{cb_note}），卸载脚本: {uninst}")


def apply_unity_demosaic_to_game(
    game_dir: str,
    mode: str = "none",
    ensure_bepinex: bool = True,
    log_cb: Optional[Callable[[str], None]] = None,
    unity_cache_dir: Optional[str] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> str:
    eng, _detail, resolved_root = resolve_game_engine(game_dir)
    if eng != "unity":
        raise RuntimeError(f"当前目录识别为 {eng}，并非 Unity 游戏，无法应用 Unity 去码插件。")

    running_exes = find_running_game_exes(resolved_root)
    if running_exes:
        raise RuntimeError(
            f"检测到游戏主程序正在运行（{', '.join(running_exes)}），请先关闭游戏后再切换或移除去码插件。"
        )

    from .unity_runtime import apply_unity_demosaic_plugin

    game_root = resolved_root
    installed_dlls, created_rel, removed_rel, notes = apply_unity_demosaic_plugin(
        game_root,
        mode=mode,
        ensure_bepinex=ensure_bepinex,
        cache_dir=unity_cache_dir,
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )

    manifest_path = os.path.join(game_root, "zh_patch_manifest.json")
    old_created: List[str] = []
    old_baks: List[Tuple[str, str]] = []
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as mf:
                old_mf = json.load(mf)
            old_created = list(old_mf.get("created_files") or [])
            old_baks = [tuple(x) for x in (old_mf.get("backups") or []) if isinstance(x, (list, tuple)) and len(x) == 2]  # type: ignore[misc]
        except Exception:
            pass

    removed_norm = {os.path.normcase(os.path.normpath(r)) for r in removed_rel}
    merged_created = [
        x for x in old_created if os.path.normcase(os.path.normpath(str(x))) not in removed_norm
    ]
    for cf in created_rel:
        if cf not in merged_created:
            merged_created.append(cf)

    if merged_created or old_baks:
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(
                {"engine": "unity", "created_files": merged_created, "backups": old_baks},
                mf,
                ensure_ascii=False,
                indent=2,
            )

    note_str = f"（{'；'.join(notes)}）" if notes else ""
    if mode == "none":
        if removed_rel:
            return f"已从 {game_root} 移除 Unity 去码插件：{', '.join(os.path.basename(r) for r in removed_rel)}。"
        return f"{game_root} 中未检测到已安装的 Unity 去码插件。"
    return f"已在 {game_root} 启用 Unity 去码插件：{', '.join(installed_dlls)}{note_str}"


def apply_unity_inspector_to_game(
    game_dir: str,
    mode: str = "none",
    ensure_bepinex: bool = True,
    log_cb: Optional[Callable[[str], None]] = None,
    unity_cache_dir: Optional[str] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> str:
    eng, _detail, resolved_root = resolve_game_engine(game_dir)
    if eng != "unity":
        raise RuntimeError(f"当前目录识别为 {eng}，并非 Unity 游戏，无法应用 Unity 检查器插件。")

    running_exes = find_running_game_exes(resolved_root)
    if running_exes:
        raise RuntimeError(
            f"检测到游戏主程序正在运行（{', '.join(running_exes)}），请先关闭游戏后再切换或移除检查器插件。"
        )

    from .unity_runtime import apply_unity_inspector_plugin

    game_root = resolved_root
    manifest_path = os.path.join(game_root, "zh_patch_manifest.json")
    old_created: List[str] = []
    old_baks: List[Tuple[str, str]] = []
    old_inspector: List[str] = []
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as mf:
                old_mf = json.load(mf)
            old_created = list(old_mf.get("created_files") or [])
            old_inspector = list(old_mf.get("inspector_files") or [])
            old_baks = [tuple(x) for x in (old_mf.get("backups") or []) if isinstance(x, (list, tuple)) and len(x) == 2]  # type: ignore[misc]
        except Exception:
            pass

    installed_label, created_rel, removed_rel, notes = apply_unity_inspector_plugin(
        game_root,
        mode=mode,
        ensure_bepinex=ensure_bepinex,
        previous_files=old_inspector,
        cache_dir=unity_cache_dir,
        log_cb=log_cb,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )

    removed_norm = {os.path.normcase(os.path.normpath(r)) for r in removed_rel}
    merged_created = [
        x for x in old_created if os.path.normcase(os.path.normpath(str(x))) not in removed_norm
    ]
    for cf in created_rel:
        if cf not in merged_created:
            merged_created.append(cf)

    if merged_created or old_baks:
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(
                {
                    "engine": "unity",
                    "created_files": merged_created,
                    "inspector_files": list(created_rel) if mode != "none" else [],
                    "backups": old_baks,
                },
                mf,
                ensure_ascii=False,
                indent=2,
            )

    note_str = f"（{'；'.join(notes)}）" if notes else ""
    if mode == "none":
        if removed_rel:
            return f"已从 {game_root} 移除 Unity 检查器插件（清理 {len(removed_rel)} 个文件）。"
        return f"{game_root} 中未检测到已安装的 Unity 检查器插件。"
    return f"已在 {game_root} 启用 Unity 检查器：{installed_label}{note_str}"


def uninstall_patch_from_game(game_dir: str) -> Tuple[str, str]:
    mf_direct = os.path.join(os.path.abspath(game_dir), "zh_patch_manifest.json")
    is_unreal_manifest = False
    if os.path.isfile(mf_direct):
        try:
            with open(mf_direct, "r", encoding="utf-8") as mf:
                is_unreal_manifest = json.load(mf).get("engine") == "unreal"
        except Exception:
            is_unreal_manifest = False
    if is_unreal_manifest:
        from .extra_engines import uninstall_manifest_patch
        game_abs = os.path.abspath(game_dir)
        running_exes = find_running_game_exes(game_abs)
        if running_exes:
            raise RuntimeError(
                f"检测到游戏主程序正在运行（{', '.join(running_exes)}），文件处于占用状态。\n"
                "请先完全关闭游戏窗口，再点击「卸载补丁」。"
            )
        return uninstall_manifest_patch(game_abs, "unreal")
    try:
        engine, target, resolved_root = resolve_game_engine(game_dir)
    except Exception:
        from .generic_loc import restore_generic_loc_inplace

        try:
            msg = restore_generic_loc_inplace(game_dir)
            return ("generic_loc", msg)
        except FileNotFoundError:
            pass
        raise
    game_root = (
        os.path.dirname(target)
        if engine == "renpy" and os.path.basename(target).lower() == "game"
        else resolved_root
    )
    running_exes = find_running_game_exes(game_root)
    if running_exes:
        raise RuntimeError(
            f"检测到游戏主程序正在运行（{', '.join(running_exes)}），文件处于占用状态。\n"
            "请先完全关闭游戏窗口，再点击「卸载补丁」。"
        )
    removed: List[str] = []

    def _safe_rm(p: str):
        if os.path.isfile(p):
            os.remove(p)
            removed.append(os.path.basename(p))

    if engine == "renpy":
        for rel in (
            "z_zh_patch.rpy",
            "z_zh_patch.rpyc",
            "zh_patch.json",
            "zh_patch_opts.json",
            "_untranslated_dump.json",
            RENPY_CHEAT_BOX_FILENAME,
            RENPY_CHEAT_BOX_FILENAME + "c",
            os.path.join("fonts", "zh_font.ttf"),
        ):
            full = _safe_join_within(target, rel)
            if full:
                _safe_rm(full)
        uninst_bat = _safe_join_within(game_root, "uninstall_zh_patch.bat")
        if uninst_bat:
            _safe_rm(uninst_bat)
        if not removed:
            return ("renpy", f"未在 {target} 中检测到已安装的中文补丁文件。")
        return ("renpy", f"已安全移除 Ren'Py 中文补丁（清理 {len(removed)} 个文件: {', '.join(removed)}）。")

    if engine == "unity":
        restored = 0
        manifest_path = _safe_join_within(game_root, "zh_patch_manifest.json")
        created_dirs_to_prune: List[str] = []
        if manifest_path and os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    mf_obj = json.load(mf)
                for pair in mf_obj.get("backups") or []:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        bak_abs = _safe_join_within(game_root, str(pair[0]))
                        dst_abs = _safe_join_within(game_root, str(pair[1]))
                        if bak_abs and dst_abs and os.path.isfile(bak_abs):
                            os.replace(bak_abs, dst_abs)
                            restored += 1
                for rel in mf_obj.get("created_files") or []:
                    full = _safe_join_within(game_root, str(rel))
                    if full and os.path.isfile(full):
                        created_dirs_to_prune.append(os.path.dirname(full))
                        _safe_rm(full)
            except Exception:
                pass
            _safe_rm(manifest_path)

        for rel in (os.path.join("BepInEx", "Translation", "zh", "Text", "_LocalGameTranslator.txt"), "uninstall_zh_patch.bat"):
            full = _safe_join_within(game_root, rel)
            if full:
                created_dirs_to_prune.append(os.path.dirname(full))
                _safe_rm(full)

        game_real = os.path.realpath(game_root)
        seen_dirs = sorted(set(created_dirs_to_prune), key=lambda d: len(d), reverse=True)
        for d in seen_dirs:
            cur = os.path.realpath(d)
            while cur != game_real and os.path.commonpath([game_real, cur]) == game_real:
                try:
                    os.rmdir(cur)
                except OSError:
                    break
                cur = os.path.dirname(cur)

        if not removed and restored == 0:
            return ("unity", f"未在 {game_root} 中检测到已安装的 Unity/XUnity 中文补丁。")
        extra = f"，还原 {restored} 个原配置文件" if restored else ""
        return ("unity", f"已按清单安全移除 Unity 中文补丁（清理 {len(removed)} 个新增文件{extra}，未改动原有 Mod）。")

    if engine == "rpgm_ruby":
        for rel in ("zh_patch.json", "zh_patch_rgss.rb", "uninstall_zh_patch.bat"):
            full = _safe_join_within(game_root, rel)
            if full:
                _safe_rm(full)
        if not removed:
            return ("rpgm_ruby", f"未在 {game_root} 中检测到已安装的 RGSS 补丁文件。")
        return ("rpgm_ruby", f"已安全移除 RGSS 补丁文件（清理 {len(removed)} 个文件）。")

    if engine in ("electron", "godot", "artemis", "webgal", "monogatari", "gamemaker", "rpgm_2k", "nscripter", "pgmmv", "unreal"):
        from .extra_engines import uninstall_manifest_patch
        return uninstall_manifest_patch(game_root, engine)

    if engine in ("kirikiri", "wolf"):
        restored = 0
        manifest_path = _safe_join_within(game_root, "zh_patch_manifest.json")
        if manifest_path and os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    mf_obj = json.load(mf)
                for pair in mf_obj.get("backups") or []:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        bak_abs = _safe_join_within(game_root, str(pair[0]))
                        dst_abs = _safe_join_within(game_root, str(pair[1]))
                        if bak_abs and dst_abs and os.path.isfile(bak_abs):
                            os.replace(bak_abs, dst_abs)
                            restored += 1
                for rel in mf_obj.get("created_files") or []:
                    full = _safe_join_within(game_root, str(rel))
                    if full:
                        _safe_rm(full)
            except Exception:
                pass
            _safe_rm(manifest_path)
        for rel in ("zh_patch.json", "uninstall_zh_patch.bat"):
            full = _safe_join_within(game_root, rel)
            if full:
                _safe_rm(full)
        if not removed and restored == 0:
            return (engine, f"未在 {game_root} 中检测到已安装的 {engine} 中文补丁。")
        return (engine, f"已安全移除 {engine} 中文补丁（还原 {restored} 个原文件，清理 {len(removed)} 个补丁文件）。")

    html_path = target
    html_dir = os.path.dirname(html_path)
    bak_path = html_path + ".zh_bak"
    restored_html = False
    if os.path.isfile(bak_path):
        os.replace(bak_path, html_path)
        restored_html = True
    else:
        if os.path.isfile(html_path):
            with open(html_path, "r", encoding="utf-8", errors="replace") as f:
                html_src = f.read()
            block_re = re.compile(re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END), re.S)
            cleaned = strip_cheat_box_from_html(block_re.sub("", html_src))
            if cleaned != html_src:
                with open(html_path, "w", encoding="utf-8") as f:
                    f.write(cleaned)
                restored_html = True

    for rel in ("zh_patch.json", "zh_patch_nwjs.js", "_untranslated_dump.json", CHEAT_BOX_JS_FILENAME):
        full = _safe_join_within(html_dir, rel)
        if full:
            _safe_rm(full)
    uninst_bat = _safe_join_within(game_root, "uninstall_zh_patch.bat")
    if uninst_bat:
        _safe_rm(uninst_bat)

    if not removed and not restored_html:
        return (engine, f"未在 {html_dir} 中检测到已安装的中文补丁文件。")
    status = "并已还原原版 HTML" if restored_html else ""
    return (engine, f"已安全移除 {engine.upper()} 中文补丁{status}（清理 {len(removed)} 个文件）。")


def build_patches_for_output(json_path: str, engine: str = "auto") -> List[str]:
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    changed = filter_changed_translations(raw)
    if not changed:
        return []

    mode = guess_engine_from_json(list(raw.keys())) if engine == "auto" else engine
    stem = os.path.basename(json_path)
    for suf in (".zh.json", ".json"):
        if stem.lower().endswith(suf):
            stem = stem[: -len(suf)]
            break
    base_out = os.path.dirname(os.path.abspath(json_path)) or OUTPUT_DIR

    created: List[str] = []
    if mode in ("renpy", "both", "all"):
        d = os.path.join(base_out, f"{stem}_patch_renpy")
        build_renpy_patch_package(changed, d, include_font=True)
        created.append(d)
    if mode in ("nwjs", "both", "all"):
        d = os.path.join(base_out, f"{stem}_patch_nwjs")
        build_nwjs_patch_package(changed, d)
        created.append(d)
    if mode in ("unity", "all"):
        d = os.path.join(base_out, f"{stem}_patch_unity_xunity")
        build_unity_xunity_patch_package(changed, d)
        created.append(d)
    if mode in ("rpgm_ruby", "all"):
        d = os.path.join(base_out, f"{stem}_patch_rpgm_ruby")
        build_rpgm_ruby_patch_package(changed, d)
        created.append(d)
    if mode in ("wolf", "all"):
        d = os.path.join(base_out, f"{stem}_patch_wolf")
        build_wolf_patch_package(changed, d)
        created.append(d)
    return created


def pick_latest_translated_json() -> str:
    if not os.path.isdir(OUTPUT_DIR):
        raise FileNotFoundError(f"输出目录不存在: {OUTPUT_DIR}")
    cands = [
        os.path.join(OUTPUT_DIR, fn)
        for fn in os.listdir(OUTPUT_DIR)
        if fn.lower().endswith(".json") and os.path.isfile(os.path.join(OUTPUT_DIR, fn))
    ]
    if not cands:
        raise FileNotFoundError(f"{OUTPUT_DIR} 中还没有已翻译的 .json 文件，请先运行主程序完成翻译。")
    cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return cands[0]


def _unescape_xunity_line(s: str) -> str:
    return (
        s.replace("\\r\\n", "\n")
        .replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\=", "=")
        .replace("\\\\", "\\")
    )


def collect_runtime_missing_strings(
    game_dir: str,
    out_json_path: Optional[str] = None,
) -> Tuple[str, int, List[str]]:
    from .config import INPUT_DIR
    from .detector import is_code_or_non_text
    from .extractor import _safe_game_stem

    root = os.path.abspath(game_dir)
    if not os.path.isdir(root):
        raise FileNotFoundError(f"游戏目录不存在: {root}")

    candidates_json = [
        os.path.join(root, "www", "_untranslated_dump.json"),
        os.path.join(root, "_untranslated_dump.json"),
        os.path.join(root, "game", "_untranslated_dump.json"),
    ]
    sources: List[str] = []
    collected: Dict[str, str] = {}
    _KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
    _HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
    _HAN_RE = re.compile(r"[\u4e00-\u9fff]")

    def _accept(text: str, *, dst_has_kana: bool = False) -> None:
        if not text:
            return
        st = text.strip()
        if not st or st in collected or len(st) > 500:
            return
        # XUnity 译文残留假名时，原文也可能是纯汉字的日语词条（如「攻撃力」）。
        if not dst_has_kana and _HAN_RE.search(st) and not _KANA_RE.search(st) and not _HANGUL_RE.search(st):
            return
        if is_code_or_non_text(st):
            return
        collected[st] = st

    for jp in candidates_json:
        if not os.path.isfile(jp):
            continue
        try:
            with open(jp, "r", encoding="utf-8-sig") as f:
                obj = json.load(f)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(k, str) and (not isinstance(v, str) or not v.strip() or v == k):
                        _accept(k)
            elif isinstance(obj, list):
                for item in obj:
                    if isinstance(item, str):
                        _accept(item)
            sources.append(jp)
        except Exception:
            continue

    tr_root = os.path.join(root, "BepInEx", "Translation")
    if os.path.isdir(tr_root):
        for lang_dir in sorted(os.listdir(tr_root)):
            auto_txt = os.path.join(tr_root, lang_dir, "Text", "_AutoGeneratedTranslations.txt")
            if not os.path.isfile(auto_txt):
                continue
            try:
                with open(auto_txt, "r", encoding="utf-8-sig", errors="replace") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        if not line or line.startswith("//") or "=" not in line:
                            continue
                        parts = re.split(r"(?<!\\)=", line, maxsplit=1)
                        if len(parts) != 2:
                            continue
                        src = _unescape_xunity_line(parts[0])
                        dst = _unescape_xunity_line(parts[1])
                        dst_has_kana = bool(_KANA_RE.search(dst))
                        if not dst.strip() or dst == src or dst_has_kana or not _HAN_RE.search(dst):
                            _accept(src, dst_has_kana=dst_has_kana)
                sources.append(auto_txt)
            except Exception:
                continue

    if out_json_path is None:
        os.makedirs(INPUT_DIR, exist_ok=True)
        out_json_path = os.path.join(INPUT_DIR, f"{_safe_game_stem(root)}_missing_runtime.json")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(out_json_path)), exist_ok=True)

    if collected:
        tmp = out_json_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(collected, f, ensure_ascii=False, indent=2)
        os.replace(tmp, out_json_path)

    return out_json_path, len(collected), sources


def main():
    ap = argparse.ArgumentParser(
        description="原生游戏汉化补丁生成与自动安装器（Ren'Py / NW.js / Twine / Unity XUnity / Kirikiri / RPGM Ruby / Wolf）"
    )
    ap.add_argument("--json", default=None, help="已翻译的 .zh.json 路径（默认 50_output 下最新 .json）")
    ap.add_argument("--game-dir", default=None, help="直接安装补丁到指定游戏目录（自动识别引擎）")
    ap.add_argument("--uninstall", default=None, help="安全卸载指定游戏目录中的中文补丁（纯 Python 执行）")
    ap.add_argument(
        "--engine",
        choices=(
            "auto", "renpy", "nwjs", "twine", "unity", "kirikiri", "rpgm_ruby", "wolf",
            "electron", "godot", "artemis", "webgal", "monogatari", "gamemaker", "rpgm_2k", "nscripter", "pgmmv", "unreal", "all",
        ),
        default="auto",
        help="指定引擎（默认 auto）",
    )
    ap.add_argument("--aes-key", default=None, help="可选：UE4/5 加密 .pak 的本地 AES-256 Key（仅内存使用，不保存）")
    args = ap.parse_args()

    if args.uninstall:
        eng, msg = uninstall_patch_from_game(args.uninstall)
        print(f"[Uninstall:{eng}] {msg}", flush=True)
        return

    json_path = os.path.abspath(args.json) if args.json else pick_latest_translated_json()
    if not os.path.isfile(json_path):
        print(f"[ERR] 找不到译文文件: {json_path}", file=sys.stderr)
        sys.exit(1)

    if args.game_dir:
        eng, msg = install_patch_to_game(json_path, args.game_dir, forced_engine=args.engine, aes_key=args.aes_key)
        print(f"[Patch:{eng}] {msg}", flush=True)
        return

    created = build_patches_for_output(json_path, engine=args.engine)
    if not created:
        print("[WARN] 译文文件中没有有效翻译条目，未生成补丁包。", flush=True)
        return
    for d in created:
        print(f"[Patch] 已生成便携补丁包: {d}", flush=True)


if __name__ == "__main__":
    main()
