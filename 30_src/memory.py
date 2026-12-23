# -*- coding: utf-8 -*-
"""增量翻译与游戏版本升级迁移模块（Translation Memory 记忆库）。

当游戏从旧版本升级到新版本（例如 v0.5 -> v0.6）时：
- 从一份或多份旧版已翻译 .zh.json（兼容 MTool ManualTransFile.json 格式）构建精确 + 空白规范化译文记忆库；
- 仅对新增或改动的条目触发模型翻译，已有译文秒级直接复用，并保留原文首尾空白与缩进。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Tuple

_NORM_NL_RE = re.compile(r"[ \t]*\n[ \t]*")


def normalize_tm_key(s: str) -> str:
    return _NORM_NL_RE.sub("\n", s.replace("\r\n", "\n").replace("\r", "\n")).strip()


@dataclass
class TranslationMemory:
    exact: Dict[str, str]
    normalized: Dict[str, str]
    source_files: List[str]

    @property
    def size(self) -> int:
        return len(self.exact)

    def lookup(self, src: str) -> str | None:
        if not isinstance(src, str) or not src:
            return None
        hit = self.exact.get(src)
        if hit is not None:
            return hit
        nk = normalize_tm_key(src)
        if nk:
            nhit = self.normalized.get(nk)
            if nhit is not None:
                lead = src[: len(src) - len(src.lstrip(" \t"))]
                trail = src[len(src.rstrip(" \t")) :]
                if lead or trail:
                    return lead + nhit.strip(" \t") + trail
                return nhit
        return None

    def preview_upgrade(self, new_keys: Iterable[str]) -> Dict[str, int]:
        total = 0
        reused = 0
        for k in new_keys:
            total += 1
            if self.lookup(k) is not None:
                reused += 1
        return {
            "total": total,
            "reused": reused,
            "new_or_changed": total - reused,
        }


def load_translation_memory(paths: Iterable[str]) -> TranslationMemory:
    """加载一份或多份旧版译文 JSON（后传入的文件优先级更高，可覆盖旧译文）。"""
    exact: Dict[str, str] = {}
    normalized: Dict[str, str] = {}
    loaded: List[str] = []

    for raw_p in paths:
        if not raw_p:
            continue
        p = os.path.abspath(raw_p.strip())
        if not os.path.isfile(p):
            continue
        with open(p, "r", encoding="utf-8-sig") as f:
            obj = json.load(f)
        if not isinstance(obj, dict):
            continue
        loaded.append(p)
        for k, v in obj.items():
            if not isinstance(k, str) or not isinstance(v, str):
                continue
            if k.startswith("MTool_Meta_DO_NOT_REMOVE"):
                continue
            if not v.strip() or v == k:
                continue
            exact[k] = v
            nk = normalize_tm_key(k)
            if nk:
                normalized[nk] = v

    return TranslationMemory(exact=exact, normalized=normalized, source_files=loaded)


def parse_memory_paths(raw: str | List[str] | None) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        out: List[str] = []
        for item in raw:
            out.extend(parse_memory_paths(item))
        return out
    return [p.strip() for p in str(raw).split(";") if p.strip()]
