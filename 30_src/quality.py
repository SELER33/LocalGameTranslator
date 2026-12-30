# -*- coding: utf-8 -*-
"""输出清洗、占位符完整性校验、拒答/复读机/漏译检测。"""
from __future__ import annotations

import re
from collections import Counter
from typing import List, Tuple

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.S)

# 1) 避开字面双写转义 %% / {{ / [[ 与英文空格百分号（"100%% right" / "50% faster"）
# 2) 支持长达 96 字符的 Ren'Py 标签（如 {font=gui/fonts/NotoSansSC-VariableFont_wght.ttf}）
# 3) 支持 Ren'Py 嵌套下标与格式化插值（如 [dict['key']] / [name!t] / [score:.1f]）
# 4) 尖括号限定为真实标签 </?[A-Za-z]...>，避免误伤数学比较 "x < 10 and y > 5"
PLACEHOLDER_RE = re.compile(
    r"(?:"
    r"\\[A-Za-z]+(?:\[\d+\])?"
    r"|(?<!%)%\([A-Za-z0-9_]+\)[#0\-+.\d]*[A-Za-z]"
    r"|(?<!%)%\d+\$[sdfr]"
    r"|(?<!%)%(?!%)[#0\-+.\d]*[sdfr](?![A-Za-z])"
    r"|(?<!\{)\{(?!\{)[^{}\n]{0,96}\}(?!\})"
    r"|(?<!\[)\[(?!\[)[A-Za-z_][A-Za-z0-9_.\[\]'\"!:+\-]{0,80}\](?!\])"
    r"|</?[A-Za-z][^<>\n]{0,60}>"
    r")"
)

_COSMETIC_INLINE_TAGS = frozenset({"i", "b", "u", "s"})
_COSMETIC_TAG_TOKEN_RE = re.compile(r"^\{(/?)(i|b|u|s)\}$", re.I)

_OUTER_OPEN_TAG_RE = re.compile(r"^(\{([A-Za-z]+)(?:=[^{}\n]{1,96})?\})(.*)$", re.S)
_OUTER_XML_OPEN_TAG_RE = re.compile(r"^(<([A-Za-z]+)(?:=[^<>\n]{1,48})?>)(.*)$", re.S)
_OUTER_XML_STYLE_TAGS = frozenset({
    "color", "b", "i", "u", "s", "size", "align", "style", "font", "alpha", "mark",
    "lowercase", "uppercase", "smallcaps",
})


def strip_outer_style_tags(text: str) -> Tuple[str, str, str]:
    if not isinstance(text, str) or not text:
        return ("", text, "")
    lead_ws = text[: len(text) - len(text.lstrip(" \t"))]
    trail_ws = text[len(text.rstrip(" \t")) :]
    core = text.strip(" \t")
    prefixes: List[str] = []
    suffixes: List[str] = []

    while True:
        if core.startswith("{") and core.endswith("}") and not core.startswith("{{"):
            m = _OUTER_OPEN_TAG_RE.match(core)
            if not m:
                break
            open_tag = m.group(1)
            tag_name = m.group(2)
            close_tag = "{/" + tag_name + "}"
            if not core.lower().endswith(close_tag.lower()):
                break
            actual_close = core[-len(close_tag) :]
            inner = core[len(open_tag) : -len(close_tag)]
            low_inner = inner.lower()
            if close_tag.lower() in low_inner or ("{" + tag_name.lower() + "}") in low_inner or ("{" + tag_name.lower() + "=") in low_inner:
                break
            prefixes.append(open_tag)
            suffixes.insert(0, actual_close)
            core = inner
        elif core.startswith("<") and core.endswith(">"):
            m = _OUTER_XML_OPEN_TAG_RE.match(core)
            if not m:
                break
            open_tag = m.group(1)
            tag_name = m.group(2)
            if tag_name.lower() not in _OUTER_XML_STYLE_TAGS:
                break
            close_tag = "</" + tag_name + ">"
            if not core.lower().endswith(close_tag.lower()):
                break
            actual_close = core[-len(close_tag) :]
            inner = core[len(open_tag) : -len(close_tag)]
            low_inner = inner.lower()
            if close_tag.lower() in low_inner or ("<" + tag_name.lower() + ">") in low_inner or ("<" + tag_name.lower() + "=") in low_inner:
                break
            prefixes.append(open_tag)
            suffixes.insert(0, actual_close)
            core = inner
        else:
            break

    if not prefixes:
        return ("", text, "")
    return (lead_ws + "".join(prefixes), core, "".join(suffixes) + trail_ws)


_LEADING_STRUCT_BRACKET_RE = re.compile(
    r"^((?:\[[A-Za-z_][A-Za-z0-9_.\-]{0,30}\])+)(?=\s*(?:\[|【|「|『|《|\(|（|:|：))"
)


def strip_leading_bracket_tags(text: str) -> Tuple[str, str, str]:
    if not isinstance(text, str) or not text:
        return ("", text, "")
    lead_ws = text[: len(text) - len(text.lstrip(" \t"))]
    trail_ws = text[len(text.rstrip(" \t")) :]
    core = text.strip(" \t")

    m = _LEADING_STRUCT_BRACKET_RE.match(core)
    if not m:
        return ("", text, "")

    prefix = m.group(1)
    rest = core[len(prefix) :]
    mid_ws = rest[: len(rest) - len(rest.lstrip(" \t"))]
    rest_core = rest[len(mid_ws) :]
    if not rest_core:
        return ("", text, "")

    prefix_full = lead_ws + prefix + mid_ws
    suffix_full = trail_ws

    if (
        len(rest_core) >= 3
        and rest_core.startswith("[")
        and rest_core.endswith("]")
        and "[" not in rest_core[1:-1]
        and "]" not in rest_core[1:-1]
        and PLACEHOLDER_RE.fullmatch(rest_core) is None
    ):
        inner = rest_core[1:-1]
        if inner.strip():
            return (prefix_full + "[", inner, "]" + suffix_full)

    return (prefix_full, rest_core, suffix_full)

REFUSAL_RE = re.compile(
    r"(?:"
    r"抱歉[，,]?\s*我(?:无法|不能)|我(?:无法|不能)(?:为您)?翻译|无法提供.*翻译|无法满足(?:该|此)?请求"
    r"|内容涉及.*(?:敏感|色情|暴力|不当)|(?:色情|暴力|成人|敏感)内容.*(?:无法|不能)"
    r"|违反.*(?:安全|内容)?(?:政策|规范|准则)"
    r"|作为(?:一个)?\s*(?:AI|人工智能|语言模型)"
    r"|I(?:'m| am) sorry|I cannot translate|I can't translate|unable to translate|not able to translate"
    r"|cannot fulfill this request|cannot assist with|can't assist with"
    r"|violates? .*(?:policy|guidelines)|against my guidelines|explicit content|inappropriate content"
    r")",
    re.I,
)

REPEAT_LOOP_RE = re.compile(r"(.{4,40}?)\1{3,}", re.S)


def extract_placeholders(text: str) -> Counter[str]:
    return Counter(PLACEHOLDER_RE.findall(text))


def clean_output(raw: str, src: str) -> str:
    s = THINK_TAG_RE.sub("", raw or "").strip()
    if s.startswith("```") and s.endswith("```"):
        lines = s.splitlines()
        if len(lines) >= 2:
            s = "\n".join(lines[1:-1]).strip()
    for prefix in ("译文：", "翻译：", "中文：", "Translation:", "Chinese:"):
        if s.startswith(prefix) and not src.lstrip().startswith(prefix):
            s = s[len(prefix):].strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"' and not (src.strip().startswith('"') and src.strip().endswith('"')):
        s = s[1:-1].strip()
    lead = src[: len(src) - len(src.lstrip(" \t"))]
    trail = src[len(src.rstrip(" \t")) :]
    if lead or trail:
        s = lead + s.strip(" \t") + trail
    return s


def validate_translation(src: str, tgt: str, primary_lang: str = "en") -> Tuple[bool, str]:
    t = tgt.strip()
    s = src.strip()
    if not t:
        return (False, "empty")

    if REFUSAL_RE.search(t):
        return (False, "refusal")

    if REPEAT_LOOP_RE.search(t):
        if not REPEAT_LOOP_RE.search(s) or len(t) > max(len(s) * 2 + 40, 120):
            return (False, "repeat_loop")

    src_phs = extract_placeholders(s)
    if src_phs:
        tgt_phs = extract_placeholders(t)
        cosmetic_seen: set[str] = set()
        for ph, cnt in src_phs.items():
            cm = _COSMETIC_TAG_TOKEN_RE.match(ph)
            if cm:
                cosmetic_seen.add(cm.group(2).lower())
                continue
            if tgt_phs.get(ph, 0) < cnt:
                return (False, f"missing_placeholder:{ph}")
        for tag in cosmetic_seen:
            open_cnt = sum(c for k, c in tgt_phs.items() if k.lower() == f"{{{tag}}}")
            close_cnt = sum(c for k, c in tgt_phs.items() if k.lower() == f"{{/{tag}}}")
            if open_cnt != close_cnt:
                return (False, f"missing_placeholder:{{{tag}}}")

    if len(t) > max(len(s) * 4 + 80, 120):
        return (False, "too_long")

    plain_src = PLACEHOLDER_STRIP_FOR_CHECK(s)
    cjk_cnt = len(CJK_RE.findall(t))
    if primary_lang == "en":
        en_letters = len(LATIN_RE.findall(plain_src))
        if en_letters >= 14 and cjk_cnt == 0:
            return (False, "no_cjk")
        if en_letters >= 60 and cjk_cnt < max(6, int(en_letters * 0.12)):
            return (False, "truncated")
    elif primary_lang == "ja":
        kana_cnt = len(KANA_RE.findall(plain_src))
        if kana_cnt >= 6 and cjk_cnt == 0:
            return (False, "no_cjk")
        out_kana = len(KANA_RE.findall(t))
        if kana_cnt >= 10 and out_kana >= kana_cnt * 0.6:
            return (False, "untranslated_kana")

    return (True, "ok")


def PLACEHOLDER_STRIP_FOR_CHECK(s: str) -> str:
    return PLACEHOLDER_RE.sub(" ", s).strip()


def estimate_max_tokens(src: str, min_tok: int = 96, cap_tok: int = 768) -> int:
    est = int(len(src) * 1.4) + 64
    return max(min_tok, min(cap_tok, est))
