# -*- coding: utf-8 -*-
"""术语表加载与 HY-MT1.5 原生提示词构造（不再破坏原句语序）。"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Tuple

ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 '\-]*[A-Za-z0-9]$|^[A-Za-z0-9]$")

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

    def build_prompt(self, text: str, target_lang: str = "zh") -> str:
        """按 HY-MT1.5 官方模板构造提示词；仅在当前句命中术语时附加参考译法。"""
        tgt_name = TARGET_DISPLAY_ZH.get(target_lang.lower(), "中文")
        hits = self.match_terms(text)
        if hits:
            ref_lines = "\n".join(f"{s} 翻译成{t}" for s, t in hits)
            return (
                f"参考下面的翻译：\n{ref_lines}\n"
                f"将以下文本翻译为{tgt_name}，注意只需要输出翻译后的结果，不要额外解释：\n{text}"
            )
        return f"将以下文本翻译为{tgt_name}，注意只需要输出翻译后的结果，不要额外解释：\n{text}"
