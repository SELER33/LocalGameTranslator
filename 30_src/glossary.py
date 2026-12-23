# -*- coding: utf-8 -*-
"""术语表加载与 HY-MT1.5 原生提示词构造（不再破坏原句语序）。"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Tuple

ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 '\-]*[A-Za-z0-9]$|^[A-Za-z0-9]$")

# 常见游戏对白说话人前缀识别（RPG Maker Yanfly/SRD 名字框、剧本【角色】、Name: 对话）
_SPEAKER_NAMEBOX_RE = re.compile(r"^\s*(?:\\|\x1b)n[clr]?<([^>\n]{1,40})>", re.I)
_SPEAKER_BRACKET_RE = re.compile(r"^\s*[【\[]([^】\]\n]{1,28})[】\]]\s*(?=\S)")
_SPEAKER_COLON_RE = re.compile(r"^\s*([A-Z][A-Za-z0-9 .'\-]{1,24})\s*[:：]\s+(?=\S)")


def extract_speaker_hint(text: str) -> str | None:
    """从单条台词中提取说话人提示（若无则返回 None）。"""
    if not isinstance(text, str) or not text.strip():
        return None
    m = _SPEAKER_NAMEBOX_RE.match(text)
    if m:
        return m.group(1).strip() or None
    m = _SPEAKER_BRACKET_RE.match(text)
    if m:
        cand = m.group(1).strip()
        if cand and not cand.isdigit():
            return cand
    m = _SPEAKER_COLON_RE.match(text)
    if m:
        cand = m.group(1).strip()
        # 排除明显不是人名的系统标签
        if cand.lower() not in ("http", "https", "note", "tip", "warning", "error", "info", "mission", "quest", "objective"):
            return cand
    return None

LANG_DISPLAY_ZH = {
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "es": "西班牙语",
    "fr": "法语",
    "de": "德语",
    "ru": "俄语",
    "pt": "葡萄牙语",
    "it": "意大利语",
    "zh": "中文",
}

TARGET_DISPLAY_ZH = {
    "zh": "简体中文",
    "zh-cn": "简体中文",
    "zh-tw": "繁体中文",
    "en": "英文",
}


class Glossary:
    def __init__(self, exact: Dict[str, str] | None = None, terms: Dict[str, str] | None = None):
        self.exact: Dict[str, str] = {}
        self.exact_lower: Dict[str, str] = {}
        self.term_rules: List[Tuple[int, re.Pattern[str], str, str]] = []

        for k, v in (exact or {}).items():
            kk, vv = k.strip(), v.strip()
            if kk and vv:
                self.exact[kk] = vv
                self.exact_lower[kk.lower()] = vv

        for k, v in (terms or {}).items():
            kk, vv = k.strip(), v.strip()
            if not kk or not vv:
                continue
            if ASCII_WORD_RE.match(kk):
                body = re.escape(kk).replace(r"\ ", r"\s+")
                pat = re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.I)
            else:
                pat = re.compile(re.escape(kk))
            self.term_rules.append((len(kk), pat, kk, vv))

        # 长词优先，避免短词抢占
        self.term_rules.sort(key=lambda x: -x[0])

    @classmethod
    def load(cls, path: str) -> "Glossary":
        if not path or not os.path.isfile(path):
            return cls()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"[WARN] 读取术语表失败 ({path}): {e}", flush=True)
            return cls()
        exact = data.get("exact") or {}
        terms = data.get("terms") or data.get("phrase") or {}
        return cls(exact=exact, terms=terms)

    def match_exact(self, text: str) -> str | None:
        s = text.strip()
        if not s:
            return None
        return self.exact.get(s) or self.exact_lower.get(s.lower())

    def match_terms(self, text: str, max_terms: int = 8) -> List[Tuple[str, str]]:
        hits: List[Tuple[str, str]] = []
        seen = set()
        for _, pat, src, tgt in self.term_rules:
            if pat.search(text):
                key = src.lower()
                if key not in seen:
                    seen.add(key)
                    hits.append((src, tgt))
                    if len(hits) >= max_terms:
                        break
        return hits

    def build_prompt(
        self,
        text: str,
        target_lang: str = "zh",
        context_lines: List[str] | None = None,
        speaker: str | None = None,
    ) -> str:
        """按 HY-MT1.5 官方模板构造提示词；支持术语表注入及可选的说话人+滑窗上文增强。"""
        tgt_name = TARGET_DISPLAY_ZH.get(target_lang.lower(), "中文")
        hits = self.match_terms(text)

        sections: List[str] = []
        if context_lines or speaker:
            ctx_parts: List[str] = []
            if context_lines:
                for idx, cl in enumerate(context_lines, 1):
                    c = cl.replace("\r\n", " ").replace("\n", " ").strip()
                    if len(c) > 100:
                        c = c[:100] + "..."
                    if c:
                        ctx_parts.append(f"前文{idx}：{c}")
            if speaker:
                ctx_parts.append(f"当前说话人：{speaker.strip()}")
            if ctx_parts:
                sections.append(
                    "以下是仅供理解语境与口吻的参考上下文（严禁翻译上下文，只翻译最后的待译文本）：\n"
                    + "\n".join(ctx_parts)
                )

        if hits:
            ref_lines = "\n".join(f"{s} 翻译成{t}" for s, t in hits)
            sections.append(f"参考下面的翻译：\n{ref_lines}")

        if sections:
            prefix = "\n".join(sections) + "\n"
            return (
                f"{prefix}"
                f"将以下文本翻译为{tgt_name}，注意只需要输出翻译后的结果，不要额外解释：\n{text}"
            )
        return f"将以下文本翻译为{tgt_name}，注意只需要输出翻译后的结果，不要额外解释：\n{text}"
