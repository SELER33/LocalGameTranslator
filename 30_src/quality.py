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
# 注意：排除 "100%% right" / "50% faster" 中的字面百分号与空格，避免误判为 printf 占位符
PLACEHOLDER_RE = re.compile(
    r"(?:"
    r"\\[A-Za-z]+(?:\[\d+\])?"
    r"|(?<!%)%\([A-Za-z0-9_]+\)[#0\-+.\d]*[A-Za-z]"
    r"|(?<!%)%\d+\$[sdfr]"
    r"|(?<!%)%(?!%)[#0\-+.\d]*[sdfr](?![A-Za-z])"
    r"|\{[^{}\n]{0,32}\}"
    r"|\[[A-Za-z_][A-Za-z0-9_.]*\]"
    r"|<[^<>\n]{1,40}>"
    r")"
)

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

    if REPEAT_LOOP_RE.search(t):
        return (False, "repeat_loop")

    # 占位符完整性校验
    src_phs = extract_placeholders(s)
    if src_phs:
        tgt_phs = extract_placeholders(t)
        for ph, cnt in src_phs.items():
            if tgt_phs.get(ph, 0) < cnt:
                return (False, f"missing_placeholder:{ph}")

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
