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

# 游戏引擎常见占位符与格式标签（RPG Maker / Ren'Py / printf / Python format / HTML-like）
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

# 允许译文成对省略的纯装饰性行内样式标签（只要开闭成对平衡即可，不破坏引擎渲染）
_COSMETIC_INLINE_TAGS = frozenset({"i", "b", "u", "s"})
_COSMETIC_TAG_TOKEN_RE = re.compile(r"^\{(/?)(i|b|u|s)\}$", re.I)

# 外层成对 Ren'Py `{tag}...{/tag}` 与 Unity 富文本 `<tag>...</tag>` 样式标签剥离
_OUTER_OPEN_TAG_RE = re.compile(r"^(\{([A-Za-z]+)(?:=[^{}\n]{1,96})?\})(.*)$", re.S)
_OUTER_XML_OPEN_TAG_RE = re.compile(r"^(<([A-Za-z]+)(?:=[^<>\n]{1,48})?>)(.*)$", re.S)
_OUTER_XML_STYLE_TAGS = frozenset({
    "color", "b", "i", "u", "s", "size", "align", "style", "font", "alpha", "mark",
    "lowercase", "uppercase", "smallcaps",
})


def strip_outer_style_tags(text: str) -> Tuple[str, str, str]:
    """安全剥离包裹整句的平衡外层 Ren'Py `{tag}...{/tag}` 或 Unity `<tag>...</tag>` 样式标签，返回 (prefix, inner, suffix)。
    若同类闭合标签出现在句中（如 {i}A{/i} and {i}B{/i} 或 <b>A</b> and <b>B</b>），则绝不错误剥离。
    """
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


# 结构化前导英文方括号标签（如 [stage1][古い塔の記録]、[ch01]「台词」、[tag]: Title）
# 限定紧随 `[` / `【` / `「` / `『` / `《` / `(` / `（` / `:` / `：` 之前，避免误剥 `[hero] is here!` 这类句中主语变量
_LEADING_STRUCT_BRACKET_RE = re.compile(
    r"^((?:\[[A-Za-z_][A-Za-z0-9_.\-]{0,30}\])+)(?=\s*(?:\[|【|「|『|《|\(|（|:|：))"
)


def strip_leading_bracket_tags(text: str) -> Tuple[str, str, str]:
    """安全剥离结构化前导英文标签（如 `[stage1][古い塔の記録]` -> `("[stage1][", "古い塔の記録", "]")`）。
    模型仅翻译纯净正文，复原时按原样拼回前导标签，根治 `missing_placeholder:[stage1]` 导致的漏翻。
    """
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

    # 若剥离前导标签后剩余正文被一对非占位符的 `[...]` 完整包裹（且内部无嵌套方括号），一并剥离外框以稳定翻译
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

# 模型拒答特征
REFUSAL_RE = re.compile(
    r"(?:"
    r"抱歉[，,]?\s*我(?:无法|不能)|我无法(?:为您)?翻译|无法提供.*翻译|内容涉及.*(?:敏感|色情|暴力|不当)"
    r"|作为(?:一个)?\s*(?:AI|人工智能|语言模型)"
    r"|I(?:'m| am) sorry|I cannot translate|I can't translate|cannot fulfill this request"
    r")",
    re.I,
)

# 复读机循环检测（同一 5~40 字符片段连续重复 4 次以上）
REPEAT_LOOP_RE = re.compile(r"(.{4,40}?)\1{3,}", re.S)


def extract_placeholders(text: str) -> Counter[str]:
    return Counter(PLACEHOLDER_RE.findall(text))


def clean_output(raw: str, src: str) -> str:
    """清理模型偶发输出的多余标签、代码块或外层引号。"""
    s = THINK_TAG_RE.sub("", raw or "").strip()
    # 去除偶发 markdown 代码块包裹
    if s.startswith("```") and s.endswith("```"):
        lines = s.splitlines()
        if len(lines) >= 2:
            s = "\n".join(lines[1:-1]).strip()
    # 去除模型偶发加上的“译文：”前缀
    for prefix in ("译文：", "翻译：", "中文：", "Translation:", "Chinese:"):
        if s.startswith(prefix) and not src.lstrip().startswith(prefix):
            s = s[len(prefix):].strip()
    # 若原文没有外层双引号但译文被包了一层双引号，剥掉
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"' and not (src.strip().startswith('"') and src.strip().endswith('"')):
        s = s[1:-1].strip()
    # 保留原文首尾空白（很多游戏拼接字符串依赖前导/尾随空格）
    lead = src[: len(src) - len(src.lstrip(" \t"))]
    trail = src[len(src.rstrip(" \t")) :]
    if lead or trail:
        s = lead + s.strip(" \t") + trail
    return s


def validate_translation(src: str, tgt: str, primary_lang: str = "en") -> Tuple[bool, str]:
    """校验单条译文质量，返回 (是否通过, 失败原因)。"""
    t = tgt.strip()
    s = src.strip()
    if not t:
        return (False, "empty")

    if REFUSAL_RE.search(t):
        return (False, "refusal")

    # 复读机循环检测：若原文自身已含重复片段（如 "Sleeping ........" / "BLEEEEECH"），
    # 仅在译文异常膨胀时才判为复读循环，避免误杀忠实保留原效果的译文
    if REPEAT_LOOP_RE.search(t):
        if not REPEAT_LOOP_RE.search(s) or len(t) > max(len(s) * 2 + 40, 120):
            return (False, "repeat_loop")

    # 占位符完整性校验（纯装饰行内标签 {i}/{b}/{u}/{s} 允许成对省略，但禁止半截不平衡）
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

    # 异常过长（失控胡言乱语）
    if len(t) > max(len(s) * 4 + 80, 120):
        return (False, "too_long")

    # 校验是否几乎没翻译
    plain_src = PLACEHOLDER_STRIP_FOR_CHECK(s)
    cjk_cnt = len(CJK_RE.findall(t))
    if primary_lang == "en":
        en_letters = len(LATIN_RE.findall(plain_src))
        # 较长英文句子完全没有汉字，视为未译
        if en_letters >= 14 and cjk_cnt == 0:
            return (False, "no_cjk")
        # 很长的英文句子译出来汉字过少（严重漏译截断）
        if en_letters >= 60 and cjk_cnt < max(6, int(en_letters * 0.12)):
            return (False, "truncated")
    elif primary_lang == "ja":
        kana_cnt = len(KANA_RE.findall(plain_src))
        if kana_cnt >= 6 and cjk_cnt == 0:
            return (False, "no_cjk")
        # 日文假名大段原样残留
        out_kana = len(KANA_RE.findall(t))
        if kana_cnt >= 10 and out_kana >= kana_cnt * 0.6:
            return (False, "untranslated_kana")

    return (True, "ok")


def PLACEHOLDER_STRIP_FOR_CHECK(s: str) -> str:
    return PLACEHOLDER_RE.sub(" ", s).strip()


def estimate_max_tokens(src: str, min_tok: int = 96, cap_tok: int = 768) -> int:
    """按原文长度动态设置 max_tokens，既防止截断又能快速截停复读机。"""
    est = int(len(src) * 1.4) + 64
    return max(min_tok, min(cap_tok, est))
