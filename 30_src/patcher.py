# -*- coding: utf-8 -*-
"""原生游戏汉化补丁生成与无损安装器（支持 Ren'Py 与 NW.js [RPG Maker MV/MZ + HTML5]）。

设计原则：
1. 不改动游戏原始打包文件（.rpa / data/*.json），所有补丁独立存放并附带一键卸载脚本；
2. 仅写入实际译文（k != v），体积小、加载快，绝不误改未翻译的代码/资源键；
3. 自动检测引擎类型（支持从 JSON 特征猜测，或从游戏目录结构精确识别）。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import sys
from typing import Dict, List, Tuple

from .config import OUTPUT_DIR, ROOT

CUSTOM_FONT_DIR = os.path.join(ROOT, "20_env", "fonts")
SYSTEM_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\Deng.ttf",       # 等线（单字面 .ttf，Ren'Py 6/7/8 全版本兼容性最佳）
    r"C:\Windows\Fonts\simhei.ttf",     # 黑体（单字面 .ttf）
    r"C:\Windows\Fonts\msyh.ttc",       # 微软雅黑
    r"C:\Windows\Fonts\simsun.ttc",     # 宋体
]

PATCH_TAG_START = "<!-- ZH_PATCH_START -->"
PATCH_TAG_END = "<!-- ZH_PATCH_END -->"

# ============================================================================
# Ren'Py 无损运行时补丁模板（同时兼容 Ren'Py 7 [Python 2] 与 Ren'Py 8 [Python 3]）
# ============================================================================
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
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
        return s.strip()

    if os.path.isfile(_zh_patch_path):
        try:
            with io.open(_zh_patch_path, "r", encoding="utf-8") as _f:
                _zh_patch_map = json.load(_f)
            for _k, _v in _zh_patch_map.items():
                if isinstance(_k, type(u"")) and isinstance(_v, type(u"")) and _v and _v != _k:
                    _nk = _zh_norm_key(_k)
                    if _nk and _nk not in _zh_norm_map:
                        _zh_norm_map[_nk] = _v
        except Exception:
            _zh_patch_map = {}
            _zh_norm_map = {}

    _zh_outer_tag_re = re.compile(r"^((?:\{[^{}\n]+\})+)(.*?)((?:\{/[^{}\n]+\})+)$", re.S)
    _zh_inline_tag_re = re.compile(r"(\{[^{}\n]{1,40}\})")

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

    # 仅在补丁字体存在时覆盖默认字体，避免英文游戏显示中文时出现方块乱码
    _zh_font = "fonts/zh_font.ttf"
    if renpy.loadable(_zh_font):
        try:
            gui.text_font = _zh_font
            gui.name_text_font = _zh_font
            gui.interface_text_font = _zh_font
            gui.button_text_font = _zh_font
            gui.choice_button_text_font = _zh_font
            gui.system_font = _zh_font
        except Exception:
            pass
        for _st_name in ("default", "say_dialogue", "say_label", "choice_button_text", "button_text"):
            try:
                _st = getattr(style, _st_name, None)
                if _st is not None:
                    _st.font = _zh_font
            except Exception:
                pass
'''

# ============================================================================
# NW.js 通用无损运行时补丁模板（覆盖 RPG Maker MV/MZ + YEP 等插件兼容 + 通用 HTML5 / DOM / Canvas / PixiJS）
# ============================================================================
NWJS_PATCH_JS = r'''/* 自动生成：NW.js 通用中文补丁（支持 RPG Maker MV/MZ 含插件兼容、转义符分段、多行合并匹配，及 HTML5/DOM/Canvas/PixiJS） */
(function () {
  "use strict";
  if (window.__ZH_PATCH_LOADED__) return;
  window.__ZH_PATCH_LOADED__ = true;

  var zhMap = Object.create(null);
  var zhNormMap = Object.create(null);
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

  function lookupRaw(s) {
    if (typeof s !== "string" || !s) return null;
    if (zhMap[s] !== undefined) return zhMap[s];
    var nk = normKey(s);
    if (nk && zhNormMap[nk] !== undefined) {
      var lead = s.slice(0, s.length - s.trimStart().length);
      var trail = s.slice(s.trimEnd().length);
      return lead + zhNormMap[nk] + trail;
    }
    var fk = flatKey(s);
    if (fk && zhFlatMap[fk] !== undefined) {
      var lead2 = s.slice(0, s.length - s.trimStart().length);
      var trail2 = s.slice(s.trimEnd().length);
      return lead2 + zhFlatMap[fk] + trail2;
    }
    return null;
  }

  function lookupDirect(s) {
    var direct = lookupRaw(s);
    if (direct !== null) return direct;
    if (typeof s !== "string" || s.length < 3) return null;
    var lead = s.slice(0, s.length - s.trimStart().length);
    var trail = s.slice(s.trimEnd().length);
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
    return s;
  }

  loadDictionarySync();
  if (zhCount === 0) return;

  window.__ZH_PATCH_TR__ = tr;

  // ---------------- 模块 A：RPG Maker MV / MZ 全链路无损挂钩（抗插件覆写） ----------------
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
          var f = orig.call(this) || "GameFont";
          if (f.indexOf("Microsoft YaHei") < 0) {
            return f + ', "Microsoft YaHei", "DengXian", "SimHei", sans-serif';
          }
          return f;
        };
      });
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
          if (f.indexOf("Microsoft YaHei") < 0) {
            return f + ', "Microsoft YaHei", "DengXian", "SimHei", sans-serif';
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

  // ---------------- 模块 B：通用 HTML5 / DOM / Canvas / PixiJS 挂钩 ----------------
  var SKIP_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEXTAREA: 1, CODE: 1, PRE: 1 };
  var translatedNodes = new WeakMap();

  function translateTextNode(node) {
    if (!node || node.nodeType !== 3) return;
    var parent = node.parentElement;
    if (parent && SKIP_TAGS[parent.tagName]) return;
    var cur = node.nodeValue;
    if (!cur || translatedNodes.get(node) === cur) return;
    var next = tr(cur);
    if (next !== cur) {
      translatedNodes.set(node, next);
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

  function injectChineseFontFallback() {
    try {
      if (!document.head || document.getElementById("__zh_patch_font_css")) return;
      var st = document.createElement("style");
      st.id = "__zh_patch_font_css";
      st.textContent = 'body { font-family: inherit, "Microsoft YaHei", "DengXian", "SimHei", sans-serif; }';
      document.head.appendChild(st);
    } catch (e) {}
  }

  function boot() {
    ensureRPGMakerHooks();
    sweepExistingRpgmGlobals();
    injectChineseFontFallback();
    installDOMObserver();
    installCanvasAndPixiHooks();

    // 在异步插件（如 YEP_MessageCore 等）加载完成后自动补挂钩，持续监控前 12 秒
    var tries = 0;
    var timer = setInterval(function () {
      tries++;
      ensureRPGMakerHooks();
      sweepExistingRpgmGlobals();
      installCanvasAndPixiHooks();
      if (tries >= 120) {
        clearInterval(timer);
      }
    }, 100);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
  window.addEventListener("load", function () {
    ensureRPGMakerHooks();
    sweepExistingRpgmGlobals();
  });
})();
'''


def _safe_join_within(base_dir: str, rel_path: str) -> str | None:
    """安全拼接相对路径，严格阻止 ../ 路径穿越与绝对路径逃逸。"""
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
):
    """生成纯 ASCII+CRLF 卸载脚本；若任何相对路径含非 ASCII（如中文子目录），改用 PowerShell UTF-16LE Base64 避免 cmd 乱码截断。"""
    all_rels = list(rel_deletes) + (list(rel_restore_pair) if rel_restore_pair else [])
    if all(_is_pure_ascii(p) for p in all_rels):
        lines = ["@echo off", "setlocal", 'cd /d "%~dp0"']
        if rel_restore_pair:
            src_bak, dst_orig = rel_restore_pair
            lines.append(f'if exist "{src_bak}" move /y "{src_bak}" "{dst_orig}" >nul')
        if rel_deletes:
            quoted = " ".join(f'"{p}"' for p in rel_deletes)
            lines.append(f"del /f /q {quoted} 2>nul")
        lines.append(f"echo [OK] {done_msg}")
        lines.append("if not defined NOPAUSE pause")
        _write_bat_ascii_crlf(bat_path, lines)
        return

    # 含中文/日文等非 ASCII 相对路径：在纯 ASCII bat 中通过 Base64 EncodedCommand 执行安全 PowerShell
    def _ps_quote(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps_lines = ["$ProgressPreference='SilentlyContinue'", "$base = (Get-Location).Path"]
    if rel_restore_pair:
        src_bak, dst_orig = rel_restore_pair
        ps_lines.append(
            f"$bak = Join-Path $base {_ps_quote(src_bak)}; $dst = Join-Path $base {_ps_quote(dst_orig)}; "
            "if (Test-Path -LiteralPath $bak) { Move-Item -LiteralPath $bak -Destination $dst -Force }"
        )
    for rel in rel_deletes:
        ps_lines.append(
            f"$p = Join-Path $base {_ps_quote(rel)}; "
            "if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }"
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


def pick_chinese_font() -> str | None:
    if os.path.isdir(CUSTOM_FONT_DIR):
        for fn in sorted(os.listdir(CUSTOM_FONT_DIR)):
            if fn.lower().endswith((".ttf", ".otf", ".ttc")):
                p = os.path.join(CUSTOM_FONT_DIR, fn)
                if os.path.isfile(p):
                    return p
    for p in SYSTEM_FONT_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def filter_changed_translations(data: Dict[str, str]) -> Dict[str, str]:
    """仅保留实际已翻译条目（k != v），大幅减小补丁体积并防止误改未翻译代码键。"""
    out: Dict[str, str] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, str) and v.strip() and v != k:
            out[k] = v
    return out


def guess_engine_from_json(keys: List[str]) -> str:
    """从译文 JSON 原文特征推断游戏引擎（renpy / nwjs / both）。"""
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


def detect_game_engine(game_dir: str) -> Tuple[str, str]:
    """检测目标游戏目录引擎，返回 (engine, entry_detail)。
    - Ren'Py: ('renpy', '<game_dir>/game')
    - NW.js:  ('nwjs',  '<path_to_entry_index.html>')
    """
    game_dir = os.path.abspath(game_dir)

    # 1) 检查 Ren'Py：存在 game/ 目录且内部有 .rpa / .rpy / .rpyc 或同级有 renpy/ 目录
    sub_game = os.path.join(game_dir, "game")
    if os.path.isdir(sub_game):
        has_renpy_dir = os.path.isdir(os.path.join(game_dir, "renpy"))
        has_renpy_files = any(
            fn.lower().endswith((".rpa", ".rpy", ".rpyc"))
            for fn in os.listdir(sub_game)
        )
        if has_renpy_dir or has_renpy_files:
            return ("renpy", sub_game)
    # 用户可能直接拖进了 game/ 子目录本身
    if os.path.basename(game_dir).lower() == "game" and os.path.isdir(os.path.join(os.path.dirname(game_dir), "renpy")):
        return ("renpy", game_dir)

    # 2) 检查 NW.js：存在 package.json（严格防路径穿越读取 main 指向的 html）或 www/index.html / index.html
    pkg_path = os.path.join(game_dir, "package.json")
    if os.path.isfile(pkg_path):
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
            return ("nwjs", cand)

    raise RuntimeError(
        f"未能自动识别游戏引擎目录: {game_dir}\n"
        "请确认目录是 Ren'Py 游戏根目录（含 game/ 与 renpy/）或 NW.js / RPG Maker MV/MZ 根目录（含 package.json / index.html）。"
    )


def inject_script_into_html(html_path: str, script_name: str = "zh_patch_nwjs.js") -> str:
    """无损向 NW.js 入口 HTML 注入补丁脚本，首次注入自动备份为 *.zh_bak。"""
    bak_path = html_path + ".zh_bak"
    if not os.path.isfile(bak_path):
        shutil.copy2(html_path, bak_path)

    with open(html_path, "r", encoding="utf-8", errors="replace") as f:
        html = f.read()

    # 若之前已注入过，先移除旧标记块保证幂等
    block_re = re.compile(re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END), re.S)
    html = block_re.sub("", html)

    tag = f'\n{PATCH_TAG_START}<script src="{script_name}"></script>{PATCH_TAG_END}\n'
    if re.search(r"</body>", html, re.I):
        html = re.sub(r"</body>", lambda _m: tag + "</body>", html, count=1, flags=re.I)
    elif re.search(r"</html>", html, re.I):
        html = re.sub(r"</html>", lambda _m: tag + "</html>", html, count=1, flags=re.I)
    else:
        html = html + tag

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    return bak_path


def build_renpy_patch_package(changed_map: Dict[str, str], out_dir: str, include_font: bool = True) -> str:
    """在 out_dir 生成便携式 Ren'Py 补丁包（可直接整体复制到游戏目录）。"""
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
            "或者直接把游戏根目录拖到程序目录的「安装游戏补丁.bat」上自动安装。\n\n"
            "【还原方法】\n"
            "删除游戏 game 目录下的 z_zh_patch.rpy、z_zh_patch.rpyc、zh_patch.json 与 fonts\\zh_font.ttf 即可。\n"
        )
    return out_dir


def build_nwjs_patch_package(changed_map: Dict[str, str], out_dir: str) -> str:
    """在 out_dir 生成便携式 NW.js 补丁包（含说明与手动/自动安装脚本）。"""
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
            "直接把游戏根目录拖到程序目录的「安装游戏补丁.bat」上即可自动注入并生成卸载脚本。\n\n"
            "【手动安装方法】\n"
            "1. 把 zh_patch.json 和 zh_patch_nwjs.js 复制到游戏 index.html 同级目录（RPG Maker MV 通常在 www\\ 下，MZ 和普通 NW.js 在根目录）；\n"
            "2. 用记事本打开 index.html，在 </body> 前加一行：\n"
            '   <script src="zh_patch_nwjs.js"></script>\n'
        )
    return out_dir


def install_patch_to_game(
    json_path: str,
    game_dir: str,
    forced_engine: str = "auto",
) -> Tuple[str, str]:
    """直接将翻译 JSON 无损安装进指定游戏目录，并生成一键卸载脚本。"""
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    changed = filter_changed_translations(raw)
    if not changed:
        raise RuntimeError(f"译文文件中没有可注入的已翻译条目: {json_path}")

    if forced_engine == "auto":
        engine, target = detect_game_engine(game_dir)
    elif forced_engine == "renpy":
        sub_game = os.path.join(os.path.abspath(game_dir), "game")
        target = sub_game if os.path.isdir(sub_game) else os.path.abspath(game_dir)
        engine = "renpy"
    elif forced_engine == "nwjs":
        _, target = detect_game_engine(game_dir)
        engine = "nwjs"
    else:
        raise ValueError(f"不支持的引擎类型: {forced_engine}")

    game_root = os.path.dirname(target) if engine == "renpy" and os.path.basename(target).lower() == "game" else os.path.abspath(game_dir)

    if engine == "renpy":
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump(changed, f, ensure_ascii=False, separators=(",", ":"))
        with open(os.path.join(target, "z_zh_patch.rpy"), "w", encoding="utf-8") as f:
            f.write(RENPY_PATCH_RPY)
        # 清理旧编译缓存，确保新脚本立刻生效
        old_rpyc = os.path.join(target, "z_zh_patch.rpyc")
        if os.path.isfile(old_rpyc):
            os.remove(old_rpyc)
        font_src = pick_chinese_font()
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
                os.path.join(rel_game, "fonts", "zh_font.ttf"),
            ],
            rel_restore_pair=None,
            done_msg="Ren'Py Chinese patch removed.",
        )
        return ("renpy", f"已安装 Ren'Py 补丁到 {target}（{len(changed):,} 条译文），卸载脚本: {uninst}")

    # NW.js 安装
    html_path = target
    html_dir = os.path.dirname(html_path)
    with open(os.path.join(html_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
        json.dump(changed, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(html_dir, "zh_patch_nwjs.js"), "w", encoding="utf-8") as f:
        f.write(NWJS_PATCH_JS)
    bak_path = inject_script_into_html(html_path, "zh_patch_nwjs.js")

    rel_html = os.path.relpath(html_path, game_root)
    rel_bak = os.path.relpath(bak_path, game_root)
    rel_dir = os.path.relpath(html_dir, game_root)
    uninst = os.path.join(game_root, "uninstall_zh_patch.bat")
    _write_uninstall_bat(
        uninst,
        rel_deletes=[
            os.path.join(rel_dir, "zh_patch.json"),
            os.path.join(rel_dir, "zh_patch_nwjs.js"),
        ],
        rel_restore_pair=(rel_bak, rel_html),
        done_msg="NW.js Chinese patch removed and original HTML restored.",
    )
    return ("nwjs", f"已安装 NW.js 补丁到 {html_dir}（入口 {os.path.basename(html_path)}，{len(changed):,} 条译文），卸载脚本: {uninst}")


def uninstall_patch_from_game(game_dir: str) -> Tuple[str, str]:
    """纯 Python 安全卸载游戏目录中的中文补丁（绝不执行外部 .bat，完整支持非 ASCII 路径）。"""
    engine, target = detect_game_engine(game_dir)
    game_root = (
        os.path.dirname(target)
        if engine == "renpy" and os.path.basename(target).lower() == "game"
        else os.path.abspath(game_dir)
    )
    removed: List[str] = []

    def _safe_rm(p: str):
        if os.path.isfile(p):
            os.remove(p)
            removed.append(os.path.basename(p))

    if engine == "renpy":
        for rel in ("z_zh_patch.rpy", "z_zh_patch.rpyc", "zh_patch.json", os.path.join("fonts", "zh_font.ttf")):
            full = _safe_join_within(target, rel)
            if full:
                _safe_rm(full)
        uninst_bat = _safe_join_within(game_root, "uninstall_zh_patch.bat")
        if uninst_bat:
            _safe_rm(uninst_bat)
        if not removed:
            return ("renpy", f"未在 {target} 中检测到已安装的中文补丁文件。")
        return ("renpy", f"已安全移除 Ren'Py 中文补丁（清理 {len(removed)} 个文件: {', '.join(removed)}）。")

    # NW.js 安全卸载
    html_path = target
    html_dir = os.path.dirname(html_path)
    bak_path = html_path + ".zh_bak"
    restored_html = False
    if os.path.isfile(bak_path):
        os.replace(bak_path, html_path)
        restored_html = True
    else:
        # 即使没有 .zh_bak，也安全剔除我们注入的标记块
        if os.path.isfile(html_path):
            with open(html_path, "r", encoding="utf-8", errors="replace") as f:
                html = f.read()
            block_re = re.compile(re.escape(PATCH_TAG_START) + r".*?" + re.escape(PATCH_TAG_END), re.S)
            cleaned = block_re.sub("", html)
            if cleaned != html:
                with open(html_path, "w", encoding="utf-8") as f:
                    f.write(cleaned)
                restored_html = True

    for rel in ("zh_patch.json", "zh_patch_nwjs.js"):
        full = _safe_join_within(html_dir, rel)
        if full:
            _safe_rm(full)
    uninst_bat = _safe_join_within(game_root, "uninstall_zh_patch.bat")
    if uninst_bat:
        _safe_rm(uninst_bat)

    if not removed and not restored_html:
        return ("nwjs", f"未在 {html_dir} 中检测到已安装的中文补丁文件。")
    status = "并已还原原版 HTML" if restored_html else ""
    return ("nwjs", f"已安全移除 NW.js 中文补丁{status}（清理 {len(removed)} 个文件）。")


def build_patches_for_output(json_path: str, engine: str = "auto") -> List[str]:
    """翻译完成后自动在 50_output 下生成对应的便携中文补丁包目录。"""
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
        raise FileNotFoundError(f"{OUTPUT_DIR} 中还没有已翻译的 .json 文件，请先运行「一键翻译.bat」。")
    cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return cands[0]


def main():
    ap = argparse.ArgumentParser(description="原生游戏汉化补丁生成与自动安装器（Ren'Py / NW.js）")
    ap.add_argument("--json", default=None, help="已翻译的 .zh.json 路径（默认 50_output 下最新 .json）")
    ap.add_argument("--game-dir", default=None, help="直接安装补丁到指定游戏目录（自动识别 Ren'Py / NW.js）")
    ap.add_argument("--uninstall", default=None, help="安全卸载指定游戏目录中的中文补丁（纯 Python 执行）")
    ap.add_argument("--engine", choices=("auto", "renpy", "nwjs", "all"), default="auto", help="指定引擎（默认 auto）")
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
        eng, msg = install_patch_to_game(json_path, args.game_dir, forced_engine=args.engine)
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
