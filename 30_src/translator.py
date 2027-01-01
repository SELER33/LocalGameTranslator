# -*- coding: utf-8 -*-
"""异步高并发本地游戏翻译主程序（自动吃满可用显存 + 短句微打包 + 贪婪解码 + 哈希断点续传）。"""
from __future__ import annotations

import argparse
import asyncio
import collections
import dataclasses
import gc
import hashlib
import json
import os
import random
import re
import shutil
import sys
import threading
import time
from typing import Callable, Dict, List, Set, Tuple

import httpx

from .config import (
    AppConfig,
    DEFAULT_EXTERNAL_SYSTEM_PROMPT,
    INPUT_DIR,
    LOGS_DIR,
    MODEL_DIR,
    OUTPUT_DIR,
    WORK_DIR,
    load_config,
)
from .detector import ScanResult, scan_entries
from .extractor import extract_from_game_dir
from .glossary import Glossary, LANG_DISPLAY_ZH, TARGET_DISPLAY_ZH, extract_speaker_hint
from .memory import TranslationMemory, load_translation_memory, parse_memory_paths
from .apk_patcher import patch_apk_with_json
from .win_to_apk import build_apk_from_win_game
from .patcher import build_patches_for_output, install_patch_to_game, pick_latest_translated_json
from .quality import (
    PLACEHOLDER_RE,
    clean_output,
    estimate_max_tokens,
    strip_leading_bracket_tags,
    strip_outer_style_tags,
    validate_translation,
)
from .server import LlamaServer, query_gpu_vram_mb

BATCH_LINE_RE = re.compile(r"^\[(\d+)\]\s*(.*)$")
_PASCAL_ENUM_RE = re.compile(r"^[A-Z][a-z]{1,14}(?:[A-Z][a-z]{1,14}){1,2}$")

_PREFERRED_LOCAL_MODELS = (
    "Hy-MT3-1.8B-Q8_0.gguf",
    "Hy-MT3-1.8B-Q4_K_M.gguf",
    "HY-MT1.5-1.8B-Q8_0.gguf",
    "HY-MT1.5-1.8B-Q4_K_M.gguf",
)

_NEUTRAL_SENSITIVE_SYSTEM_PROMPT = (
    "你是离线词典与虚构游戏脚本文本直译器。"
    "请仅从语言学词汇对应角度，将以下文本忠实直译为目标语言，保留全部占位符与换行，"
    "不要评论、不要改写、直接输出译文。"
)

_HTTP_CONTENT_FILTER_RE = re.compile(
    r"(?:content_filter|content.?policy|content.?moderation|safety|moderation|sensitive|"
    r"inappropriate|prohibited|blocked|risk.?control|data_inspection_failed|"
    r"审核|敏感|违规|安全策略|内容过滤|风控)",
    re.I,
)


class ExternalContentFilterError(RuntimeError):
    """外部 API 因内容安全/敏感策略拦截请求。"""


def _is_http_content_filter(status_code: int, body: str) -> bool:
    return status_code in (400, 403, 422, 451) and bool(_HTTP_CONTENT_FILTER_RE.search(body or ""))


def is_sensitive_failure(reason: str) -> bool:
    r = (reason or "").strip().lower()
    return (
        r in ("refusal", "content_filter")
        or r.startswith("content_filter:")
        or "|ext:refusal" in r
        or "|ext:content_filter" in r
    )


def resolve_available_local_model(cfg: AppConfig) -> Tuple[bool, str]:
    if not os.path.isfile(cfg.llama_server_exe):
        return False, ""
    if cfg.model_path and os.path.isfile(cfg.model_abs_path):
        return True, cfg.model_abs_path
    if os.path.isdir(MODEL_DIR):
        for fn in _PREFERRED_LOCAL_MODELS:
            cand = os.path.join(MODEL_DIR, fn)
            if os.path.isfile(cand) and os.path.getsize(cand) > 50 * 1024 * 1024:
                return True, cand
        for fn in sorted(os.listdir(MODEL_DIR)):
            if fn.lower().endswith(".gguf"):
                cand = os.path.join(MODEL_DIR, fn)
                if os.path.isfile(cand) and os.path.getsize(cand) > 50 * 1024 * 1024:
                    return True, cand
    return False, ""
_HYPHEN_WRAP_RE = re.compile(r"^-([A-Z][A-Za-z]{2,22})-$")
_PASCAL_COLON_RE = re.compile(r"^([A-Z][a-z]{1,14}(?:[A-Z][a-z]{1,14}){1,2})(:)$")


def _safe_print(msg: str):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        safe = msg.encode(enc, errors="replace").decode(enc, errors="replace")
        print(safe, flush=True)


def sha256_file_short(path: str, n_hex: int = 8) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()[:n_hex]


def text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def pick_default_input() -> str:
    if not os.path.isdir(INPUT_DIR):
        raise FileNotFoundError(f"输入目录不存在: {INPUT_DIR}")
    cands = [
        os.path.join(INPUT_DIR, f)
        for f in os.listdir(INPUT_DIR)
        if f.lower().endswith(".json") and os.path.isfile(os.path.join(INPUT_DIR, f))
    ]
    if not cands:
        raise FileNotFoundError(f"{INPUT_DIR} 中没有找到 .json 文件")
    cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return cands[0]


def read_checkpoint_model(path: str, max_lines: int = 8) -> str:
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            for _ in range(max_lines):
                line = f.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict) and isinstance(rec.get("_meta"), dict):
                    model = rec["_meta"].get("model")
                    if isinstance(model, str) and model.strip():
                        return model.strip()
    except OSError:
        return ""
    return ""


def read_report_model(report_path: str) -> str:
    if not report_path or not os.path.isfile(report_path):
        return ""
    try:
        with open(report_path, "r", encoding="utf-8") as f:
            rep = json.load(f)
        if isinstance(rep, dict):
            model = rep.get("model")
            if isinstance(model, str) and model.strip():
                return model.strip()
    except Exception:
        return ""
    return ""


def read_report_translated_count(report_path: str) -> int:
    if not report_path or not os.path.isfile(report_path):
        return 0
    try:
        with open(report_path, "r", encoding="utf-8") as f:
            rep = json.load(f)
        if isinstance(rep, dict):
            val = rep.get("translated_total")
            if isinstance(val, (int, float)) and val > 0:
                return int(val)
    except Exception:
        return 0
    return 0


def write_checkpoint_header(path: str, model_name: str) -> None:
    if not model_name or (os.path.isfile(path) and os.path.getsize(path) > 0):
        return
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"_meta": {"model": model_name}}, ensure_ascii=False) + "\n")


def load_checkpoint_with_stats(path: str) -> Tuple[Dict[str, str], int]:
    done: Dict[str, str] = {}
    valid_lines = 0
    if not os.path.isfile(path):
        return done, valid_lines
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                h = rec.get("h")
                v = rec.get("v")
                if isinstance(h, str) and isinstance(v, str):
                    valid_lines += 1
                    done[h] = v
            except Exception:
                continue
    return done, valid_lines


def load_checkpoint(path: str) -> Dict[str, str]:
    done, _ = load_checkpoint_with_stats(path)
    return done


def compact_checkpoint(path: str, done_map: Dict[str, str], model_name: str = "") -> bool:
    if not path:
        return False
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = path + ".compact.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            if model_name:
                f.write(json.dumps({"_meta": {"model": model_name}}, ensure_ascii=False) + "\n")
            for h, v in done_map.items():
                if isinstance(h, str) and isinstance(v, str):
                    f.write(json.dumps({"h": h, "v": v}, ensure_ascii=False) + "\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
        return True
    except OSError:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False


def seed_done_map_from_json(
    json_path: str,
    done_map: Dict[str, str],
    valid_hashes: Set[str] | None = None,
    ckpt_path: str | None = None,
    model_name: str = "",
) -> int:
    if not json_path or not os.path.isfile(json_path):
        return 0
    try:
        with open(json_path, "r", encoding="utf-8-sig") as f:
            obj = json.load(f)
    except Exception:
        return 0
    if not isinstance(obj, dict):
        return 0
    added_pairs: List[Tuple[str, str]] = []
    for k, v in obj.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        if not v.strip() or v == k:
            continue
        h = text_hash(k)
        if valid_hashes is not None and h not in valid_hashes:
            continue
        if h not in done_map:
            done_map[h] = v
            added_pairs.append((h, v))
    if ckpt_path and added_pairs:
        parent = os.path.dirname(ckpt_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if model_name and (not os.path.isfile(ckpt_path) or os.path.getsize(ckpt_path) == 0):
            write_checkpoint_header(ckpt_path, model_name)
        try:
            with open(ckpt_path, "a", encoding="utf-8") as fp:
                for h, v in added_pairs:
                    fp.write(json.dumps({"h": h, "v": v}, ensure_ascii=False) + "\n")
                fp.flush()
                try:
                    os.fsync(fp.fileno())
                except OSError:
                    pass
        except OSError:
            pass
    return len(added_pairs)


def find_compatible_previous_outputs(
    out_dir: str,
    logs_dir: str,
    stem_prefix: str,
    exclude_path: str,
    active_model: str,
) -> List[str]:
    if not out_dir or not os.path.isdir(out_dir) or not stem_prefix or not active_model:
        return []
    excl_norm = os.path.normcase(os.path.abspath(exclude_path)) if exclude_path else ""
    prefix_low = (stem_prefix + "_").lower()
    active_low = active_model.strip().lower()
    candidates: List[Tuple[float, str]] = []
    try:
        names = os.listdir(out_dir)
    except OSError:
        return []
    for fn in names:
        low = fn.lower()
        if not low.endswith(".zh.json") or not low.startswith(prefix_low):
            continue
        full = os.path.abspath(os.path.join(out_dir, fn))
        if excl_norm and os.path.normcase(full) == excl_norm:
            continue
        if not os.path.isfile(full):
            continue
        base_stem = fn[:-len(".zh.json")]
        rep_path = os.path.join(logs_dir, f"{base_stem}_report.json") if logs_dir else ""
        if not rep_path or not os.path.isfile(rep_path):
            continue
        try:
            with open(rep_path, "r", encoding="utf-8") as rf:
                rep = json.load(rf)
        except Exception:
            continue
        rep_model = str(rep.get("model") or "").strip().lower()
        if rep_model and rep_model == active_low:
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                mtime = 0.0
            candidates.append((mtime, full))
    candidates.sort(key=lambda it: it[0], reverse=True)
    return [p for _, p in candidates]


def write_dict_json_streaming(
    out_path: str,
    keys: List[str],
    data: Dict[str, str],
    translate_set: Set[int],
    done_map: Dict[str, str],
    glossary: Glossary,
    backup_existing: bool = False,
) -> int:
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_out = out_path + ".tmp"
    changed = 0
    total = len(keys)
    with open(tmp_out, "w", encoding="utf-8") as f:
        if total == 0:
            f.write("{}")
        else:
            f.write("{\n")
            for i, k in enumerate(keys):
                if i not in translate_set:
                    v = data[k]
                else:
                    ex = glossary.match_exact(k)
                    if ex is not None:
                        v = ex
                    else:
                        v = done_map.get(text_hash(k), data[k])
                    if v != k:
                        changed += 1
                comma = ",\n" if i + 1 < total else "\n"
                f.write(f"  {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}{comma}")
            f.write("}")
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    if backup_existing and os.path.isfile(out_path):
        try:
            if os.path.getsize(out_path) <= 128 * 1024 * 1024:
                shutil.copy2(out_path, out_path + ".last.bak")
        except OSError:
            pass
    os.replace(tmp_out, out_path)
    return changed


def sample_translated_pairs(
    keys: List[str],
    data: Dict[str, str],
    translate_set: Set[int],
    done_map: Dict[str, str],
    glossary: Glossary,
    k: int = 60,
    seed: int = 7,
) -> List[Tuple[str, str]]:
    if k <= 0:
        return []
    rng = random.Random(seed)
    reservoir: List[Tuple[str, str]] = []
    seen = 0
    for i in sorted(translate_set):
        src = keys[i]
        ex = glossary.match_exact(src)
        v = ex if ex is not None else done_map.get(text_hash(src), data[src])
        if v == src:
            continue
        seen += 1
        if len(reservoir) < k:
            reservoir.append((src, v))
        else:
            j = rng.randrange(seen)
            if j < k:
                reservoir[j] = (src, v)
    return reservoir


def mask_placeholders(s: str) -> Tuple[str, List[str]]:
    phs: List[str] = []

    def rep(m: re.Match[str]) -> str:
        idx = len(phs)
        phs.append(m.group(0))
        return f"[[P{idx}]]"

    return PLACEHOLDER_RE.sub(rep, s), phs


def unmask_placeholders(s: str, phs: List[str]) -> Tuple[str, bool]:
    ok = True
    for idx, ph in enumerate(phs):
        pat = re.compile(rf"\[\[\s*P\s*{idx}\s*\]\]", re.I)
        if pat.search(s):
            s = pat.sub(lambda _m, _ph=ph: _ph, s, count=1)
        else:
            ok = False
    return s, ok


def normalize_openai_chat_url(base_url: str) -> str:
    u = (base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/chat/completions"):
        return u
    if u.endswith("/v1") or re.search(r"/v\d+(?:alpha|beta)?$", u):
        return f"{u}/chat/completions"
    return f"{u}/v1/chat/completions"


def resolve_external_api_key(cfg: AppConfig) -> str:
    key = (cfg.external_api_key or "").strip()
    if key:
        return key
    return os.environ.get("OPENAI_API_KEY", "").strip()


def test_external_api_connection(
    base_url: str,
    api_key: str,
    model_name: str,
    timeout: float = 15.0,
) -> Tuple[bool, str]:
    chat_url = normalize_openai_chat_url(base_url)
    if not chat_url:
        return False, "请先填写外部 API Base URL（例如 http://127.0.0.1:11434/v1）。"
    if not (model_name or "").strip():
        return False, "请先填写外部模型名称（例如 qwen2.5:7b 或 gpt-4o-mini）。"
    headers = {"Content-Type": "application/json"}
    k = (api_key or "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
    if k:
        headers["Authorization"] = f"Bearer {k}"
    payload = {
        "model": model_name.strip(),
        "messages": [{"role": "user", "content": "Translate 'Hello' to Simplified Chinese. Output only the translation."}],
        "temperature": 0.0,
        "max_tokens": 24,
        "stream": False,
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.post(chat_url, json=payload, headers=headers)
            r.raise_for_status()
            data = r.json()
            content = ((data.get("choices") or [{}])[0].get("message", {}).get("content", "") or "").strip()
            return True, f"连通成功！模型返回: {content[:40]}"
    except httpx.HTTPStatusError as e:
        return False, f"HTTP {e.response.status_code}: {e.response.text[:160]}"
    except Exception as e:
        return False, f"连接失败 ({type(e).__name__}): {e}"


def load_speaker_metadata(src_json_path: str) -> Dict[str, str]:
    if not src_json_path:
        return {}
    stem, _ = os.path.splitext(src_json_path)
    meta_path = stem + ".meta.json"
    if not os.path.isfile(meta_path):
        return {}
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {}
    out: Dict[str, str] = {}
    if isinstance(raw, dict):
        speakers = raw.get("speakers") if isinstance(raw.get("speakers"), dict) else raw
        for k, v in speakers.items():
            if not isinstance(k, str):
                continue
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
            elif isinstance(v, dict) and isinstance(v.get("speaker"), str) and v["speaker"].strip():
                out[k] = v["speaker"].strip()
    return out


class LazyContextMap:
    """低内存延迟切片上下文映射：仅存整数位置与可选说话人，按需切片前文。"""

    def __init__(
        self,
        keys: List[str],
        to_translate_indices: List[int],
        window_size: int,
        positions: Dict[str, Tuple[int, str | None]],
    ):
        self._keys = keys
        self._indices = to_translate_indices
        self._window = max(0, min(5, int(window_size)))
        self._positions = positions

    def __len__(self) -> int:
        return len(self._positions)

    def __contains__(self, key: object) -> bool:
        return key in self._positions

    def __getitem__(self, h: str) -> Tuple[List[str], str | None]:
        pos, spk = self._positions[h]
        if self._window <= 0 or pos <= 0:
            return [], spk
        start = max(0, pos - self._window)
        prev_lines = [self._keys[self._indices[j]].strip() for j in range(start, pos)]
        return [ln for ln in prev_lines if ln], spk

    def get(self, h: str, default=None):
        if h not in self._positions:
            return default
        return self[h]


def build_context_map(
    keys: List[str],
    to_translate_indices: List[int],
    speaker_meta: Dict[str, str] | None = None,
    window_size: int = 2,
):
    w = max(0, min(5, int(window_size)))
    s_meta = speaker_meta or {}
    if len(to_translate_indices) > 10_000:
        positions: Dict[str, Tuple[int, str | None]] = {}
        last_speaker: str | None = None
        for pos, idx in enumerate(to_translate_indices):
            src = keys[idx]
            spk = s_meta.get(src) or extract_speaker_hint(src)
            if spk:
                last_speaker = spk
            h = text_hash(src)
            if h not in positions:
                positions[h] = (pos, spk or last_speaker)
        return LazyContextMap(keys, to_translate_indices, w, positions)

    ctx_map: Dict[str, Tuple[List[str], str | None]] = {}
    recent: List[str] = []
    last_speaker = None

    for idx in to_translate_indices:
        src = keys[idx]
        spk = s_meta.get(src) or extract_speaker_hint(src)
        if spk:
            last_speaker = spk
        h = text_hash(src)
        if h not in ctx_map:
            prev_lines = list(recent[-w:]) if w > 0 else []
            ctx_map[h] = (prev_lines, spk or last_speaker)
        clean_src = src.strip()
        if clean_src:
            recent.append(clean_src)
            if len(recent) > max(w, 2) + 2:
                recent = recent[-(max(w, 2) + 2) :]
    return ctx_map


_TRANSIENT_ERR_TOKENS = (
    "Timeout",
    "ConnectError",
    "ConnectTimeout",
    "ReadTimeout",
    "PoolTimeout",
    "RemoteProtocolError",
    "ReadError",
    "WriteError",
    ":429",
    ":500",
    ":502",
    ":503",
    ":504",
    ":529",
)


def _is_transient_transport_error(reason: str) -> Tuple[bool, bool]:
    r = reason or ""
    if not r:
        return False, False
    is_rate_limit = (":429" in r) or (":529" in r)
    if is_rate_limit:
        return True, True
    for tok in _TRANSIENT_ERR_TOKENS:
        if tok in r:
            return True, False
    return False, False


class _KVTokenBudgetGate:
    """无死锁 KV 显存令牌预算门控：避免并发长句同时打爆显存。"""

    def __init__(self, max_tokens: int, max_long_concurrent: int = 0):
        self._max_tokens = max(512, int(max_tokens))
        self._max_long = max(0, int(max_long_concurrent))
        self._inflight_tokens = 0
        self._inflight_long = 0
        self._cond = asyncio.Condition()

    def reconfigure(self, max_tokens: int, max_long_concurrent: int = 0) -> None:
        self._max_tokens = max(512, int(max_tokens))
        self._max_long = max(0, int(max_long_concurrent))

    async def acquire(
        self,
        est_tokens: int,
        is_long: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> Tuple[bool, int]:
        need = max(64, int(est_tokens))
        async with self._cond:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    return False, 0
                tok_ok = (self._inflight_tokens == 0) or (self._inflight_tokens + need <= self._max_tokens)
                long_ok = (not is_long) or (self._max_long <= 0) or (self._inflight_long == 0) or (self._inflight_long < self._max_long)
                if tok_ok and long_ok:
                    self._inflight_tokens += need
                    if is_long:
                        self._inflight_long += 1
                    return True, need
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    pass

    async def release(self, need: int, is_long: bool = False) -> None:
        async with self._cond:
            self._inflight_tokens = max(0, self._inflight_tokens - max(0, int(need)))
            if is_long:
                self._inflight_long = max(0, self._inflight_long - 1)
            self._cond.notify_all()


class _AdaptiveConcurrencyGate:
    """AIMD 自适应并发门控：遇到瞬时抖动/限流自动减半并退避，持续稳定后逐步恢复。"""

    def __init__(self, max_concurrency: int):
        self._max = max(1, int(max_concurrency))
        self._limit = self._max
        self._inflight = 0
        self._success_streak = 0
        self._consec_err = 0
        self._cond = asyncio.Condition()

    @property
    def current_limit(self) -> int:
        return self._limit

    def set_max_concurrency(self, new_max: int) -> None:
        nm = max(1, int(new_max))
        self._max = nm
        if self._limit > nm:
            self._limit = nm

    async def acquire(self, cancel_event: threading.Event | None = None) -> bool:
        async with self._cond:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    return False
                if self._inflight < self._limit:
                    self._inflight += 1
                    return True
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    pass

    async def release(self) -> None:
        async with self._cond:
            self._inflight = max(0, self._inflight - 1)
            self._cond.notify_all()

    async def record_success(self) -> None:
        async with self._cond:
            self._consec_err = 0
            self._success_streak += 1
            if self._limit < self._max and self._success_streak >= 16:
                self._limit += 1
                self._success_streak = 0
                self._cond.notify_all()

    async def record_transient_error(self, is_rate_limit: bool = False) -> Tuple[int, int, float]:
        async with self._cond:
            self._success_streak = 0
            self._consec_err += 1
            if is_rate_limit or self._consec_err >= 2:
                self._limit = max(1, self._limit // 2)
            backoff_s = min(30.0, (1.5 if is_rate_limit else 0.75) * (2 ** min(self._consec_err - 1, 5)))
            self._cond.notify_all()
            return self._limit, self._consec_err, backoff_s


async def call_llm(
    client: httpx.AsyncClient,
    url: str,
    prompt: str,
    max_tokens: int,
    cfg: AppConfig,
    is_retry: bool = False,
    is_external: bool = False,
    api_key: str = "",
    model_name: str = "local",
    system_prompt: str | None = None,
) -> Tuple[str, int]:
    headers: Dict[str, str] = {}
    if is_external:
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        sys_msg = (
            system_prompt
            if system_prompt is not None
            else (cfg.external_api_system_prompt or "")
        ).strip()
        messages: List[Dict[str, str]] = []
        if sys_msg:
            messages.append({"role": "system", "content": sys_msg})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": model_name or "gpt-4o-mini",
            "messages": messages,
            "temperature": cfg.retry_temperature if is_retry else cfg.temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
    elif not is_retry:
        payload = {
            "model": "local",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": cfg.temperature,
            "top_p": cfg.top_p,
            "top_k": cfg.top_k,
            "repeat_penalty": cfg.repeat_penalty,
            "max_tokens": max_tokens,
            "stream": False,
        }
    else:
        payload = {
            "model": "local",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": cfg.retry_temperature,
            "top_p": cfg.retry_top_p,
            "top_k": cfg.retry_top_k,
            "repeat_penalty": cfg.retry_repeat_penalty,
            "max_tokens": max_tokens,
            "stream": False,
        }
    resp = await client.post(url, json=payload, headers=headers or None)
    if is_external and resp.status_code >= 400 and _is_http_content_filter(resp.status_code, resp.text):
        raise ExternalContentFilterError(f"HTTP {resp.status_code}")
    resp.raise_for_status()
    data = resp.json()
    choice = (data.get("choices") or [{}])[0]
    content = (choice.get("message") or {}).get("content") or ""
    if is_external:
        finish_reason = str(choice.get("finish_reason") or "").strip().lower()
        if finish_reason in ("content_filter", "safety", "prohibited_content", "blocklist"):
            if not content.strip():
                raise ExternalContentFilterError(f"finish_reason:{finish_reason}")
            v_ok, v_reason = validate_translation(prompt, content, primary_lang="en")
            if not v_ok and v_reason == "refusal":
                raise ExternalContentFilterError(f"finish_reason:{finish_reason}")
    usage = data.get("usage") or {}
    comp_toks = int(usage.get("completion_tokens") or 0)
    return content, comp_toks


async def translate_one(
    client: httpx.AsyncClient,
    api_url: str,
    src: str,
    primary_lang: str,
    glossary: Glossary,
    cfg: AppConfig,
    context_lines: List[str] | None = None,
    speaker: str | None = None,
    is_external: bool = False,
    api_key: str = "",
    model_name: str = "local",
    system_prompt: str | None = None,
) -> Tuple[str, bool, str, int]:
    outer_pre, outer_inner, outer_suf = strip_outer_style_tags(src)
    if (outer_pre or outer_suf) and outer_inner.strip():
        inner_zh, ok, reason, toks = await translate_one(
            client, api_url, outer_inner, primary_lang, glossary, cfg,
            context_lines=context_lines, speaker=speaker,
            is_external=is_external, api_key=api_key, model_name=model_name,
            system_prompt=system_prompt,
        )
        return (outer_pre + inner_zh + outer_suf if ok else src), ok, reason, toks

    b_pre, b_inner, b_suf = strip_leading_bracket_tags(src)
    if (b_pre or b_suf) and b_inner.strip():
        inner_zh, ok, reason, toks = await translate_one(
            client, api_url, b_inner, primary_lang, glossary, cfg,
            context_lines=context_lines, speaker=speaker,
            is_external=is_external, api_key=api_key, model_name=model_name,
            system_prompt=system_prompt,
        )
        if ok:
            joined = b_pre + inner_zh + b_suf
            v_ok, _ = validate_translation(src, joined, primary_lang)
            if v_ok:
                return joined, True, reason, toks

    if primary_lang == "en":
        hm = _HYPHEN_WRAP_RE.match(src)
        if hm:
            inner_spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", hm.group(1))
            zh, ok, reason, toks = await translate_one(
                client, api_url, inner_spaced, primary_lang, glossary, cfg,
                context_lines=context_lines, speaker=speaker,
                is_external=is_external, api_key=api_key, model_name=model_name,
                system_prompt=system_prompt,
            )
            if ok and zh.strip() and zh.strip() != inner_spaced:
                return f"-{zh.strip()}-", True, reason, toks
        cm = _PASCAL_COLON_RE.match(src)
        if cm:
            label_spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", cm.group(1)) + cm.group(2)
            zh, ok, reason, toks = await translate_one(
                client, api_url, label_spaced, primary_lang, glossary, cfg,
                context_lines=context_lines, speaker=speaker,
                is_external=is_external, api_key=api_key, model_name=model_name,
                system_prompt=system_prompt,
            )
            if ok and zh.strip() and zh.strip() != label_spaced:
                return zh, True, reason, toks

    if primary_lang == "en" and _PASCAL_ENUM_RE.match(src):
        spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", src)
        if spaced != src:
            zh, ok, reason, toks = await translate_one(
                client, api_url, spaced, primary_lang, glossary, cfg,
                context_lines=context_lines, speaker=speaker,
                is_external=is_external, api_key=api_key, model_name=model_name,
                system_prompt=system_prompt,
            )
            if ok and zh.strip() and zh.strip() != spaced:
                return zh, True, reason, toks

    total_toks = 0
    prompt = glossary.build_prompt(
        src,
        cfg.target_lang,
        context_lines=context_lines,
        speaker=speaker,
    )
    max_toks = estimate_max_tokens(src, cfg.min_max_tokens, cfg.cap_max_tokens)

    try:
        raw, toks = await call_llm(
            client, api_url, prompt, max_toks, cfg,
            is_retry=False, is_external=is_external, api_key=api_key,
            model_name=model_name, system_prompt=system_prompt,
        )
        total_toks += toks
        cand = clean_output(raw, src)
        ok, reason = validate_translation(src, cand, primary_lang)
        if ok:
            return cand, True, "ok", total_toks
    except ExternalContentFilterError:
        cand, reason = "", "content_filter"
    except httpx.HTTPStatusError as e:
        cand, reason = "", f"http_err:HTTPStatusError:{e.response.status_code}"
    except Exception as e:
        cand, reason = "", f"http_err:{type(e).__name__}"

    if is_external and cfg.external_sensitive_local_fallback and is_sensitive_failure(reason):
        return src, False, reason, total_toks

    if "\n" in src and reason in ("truncated", "too_long", "repeat_loop", "empty"):
        parts = src.split("\n")
        out_parts: List[str] = []
        all_ok = True
        for part in parts:
            if not part.strip():
                out_parts.append(part)
                continue
            p_prompt = glossary.build_prompt(part, cfg.target_lang, speaker=speaker)
            p_max = estimate_max_tokens(part, cfg.min_max_tokens, cfg.cap_max_tokens)
            try:
                p_raw, p_toks = await call_llm(
                    client, api_url, p_prompt, p_max, cfg,
                    is_retry=False, is_external=is_external, api_key=api_key,
                    model_name=model_name, system_prompt=system_prompt,
                )
                total_toks += p_toks
                p_cand = clean_output(p_raw, part)
                p_ok, _ = validate_translation(part, p_cand, primary_lang)
                if p_ok:
                    out_parts.append(p_cand)
                else:
                    all_ok = False
                    out_parts.append(part)
            except Exception:
                all_ok = False
                out_parts.append(part)
        joined = "\n".join(out_parts)
        j_ok, _ = validate_translation(src, joined, primary_lang)
        if j_ok and all_ok:
            return joined, True, "ok_multiline_retry", total_toks

    if reason.startswith("missing_placeholder"):
        masked, phs = mask_placeholders(src)
        m_prompt = glossary.build_prompt(masked, cfg.target_lang, speaker=speaker)
        try:
            m_raw, m_toks = await call_llm(
                client, api_url, m_prompt, max_toks, cfg,
                is_retry=True, is_external=is_external, api_key=api_key,
                model_name=model_name, system_prompt=system_prompt,
            )
            total_toks += m_toks
            m_cand = clean_output(m_raw, masked)
            restored, u_ok = unmask_placeholders(m_cand, phs)
            if u_ok:
                v_ok, _ = validate_translation(src, restored, primary_lang)
                if v_ok:
                    return restored, True, "ok_ph_retry", total_toks
        except Exception:
            pass

        m_lead = re.match(r"^(\s*(?:\[[A-Za-z_][A-Za-z0-9_.\-]{0,30}\]\s*)+)(.+)$", src, re.S)
        if m_lead and m_lead.group(2).strip():
            l_pre, l_body = m_lead.group(1), m_lead.group(2)
            l_prompt = glossary.build_prompt(l_body, cfg.target_lang, speaker=speaker)
            try:
                l_raw, l_toks = await call_llm(
                    client, api_url, l_prompt, max_toks, cfg,
                    is_retry=True, is_external=is_external, api_key=api_key,
                    model_name=model_name, system_prompt=system_prompt,
                )
                total_toks += l_toks
                l_cand = l_pre + clean_output(l_raw, l_body)
                v_ok, _ = validate_translation(src, l_cand, primary_lang)
                if v_ok:
                    return l_cand, True, "ok_ph_prefix_retry", total_toks
            except Exception:
                pass

    tgt_name = TARGET_DISPLAY_ZH.get(cfg.target_lang.lower(), "简体中文")
    plain_prompt = f"将以下文本忠实直译为{tgt_name}，保留原意与格式，只需要输出翻译后的结果，不要额外解释：\n{src}"
    try:
        r_raw, r_toks = await call_llm(
            client, api_url, plain_prompt, max_toks, cfg,
            is_retry=True, is_external=is_external, api_key=api_key,
            model_name=model_name, system_prompt=system_prompt,
        )
        total_toks += r_toks
        r_cand = clean_output(r_raw, src)
        r_ok, r_reason = validate_translation(src, r_cand, primary_lang)
        if r_ok:
            return r_cand, True, "ok_retry", total_toks
        reason = r_reason
        if r_cand and not cand:
            cand = r_cand
    except ExternalContentFilterError:
        reason = "content_filter"
    except httpx.HTTPStatusError as e:
        reason = f"retry_err:HTTPStatusError:{e.response.status_code}"
    except Exception as e:
        reason = f"retry_err:{type(e).__name__}"

    if reason.startswith("missing_placeholder") or reason in ("empty", "refusal", "content_filter", "repeat_loop", "too_long") or reason.startswith(("http_err", "retry_err")):
        return src, False, reason, total_toks
    return (cand or src), False, reason, total_toks


def _parse_numbered_batch(raw: str, expected_n: int) -> List[str] | None:
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    if len(lines) != expected_n:
        return None
    out: List[str] = []
    for idx, ln in enumerate(lines, 1):
        m = BATCH_LINE_RE.match(ln)
        if not m or int(m.group(1)) != idx:
            return None
        val = m.group(2).strip()
        if not val:
            return None
        out.append(val)
    return out


async def translate_micro_batch(
    client: httpx.AsyncClient,
    api_url: str,
    batch: List[Tuple[str, str]],
    primary_lang: str,
    glossary: Glossary,
    cfg: AppConfig,
    is_external: bool = False,
    api_key: str = "",
    model_name: str = "local",
) -> Tuple[List[Tuple[str, str, str, bool, str]], int, bool]:
    tgt_name = TARGET_DISPLAY_ZH.get(cfg.target_lang.lower(), "简体中文")
    body = "\n".join(f"[{j + 1}] {src}" for j, (_, src) in enumerate(batch))
    prompt = (
        f"将以下文本逐行忠实直译为{tgt_name}，保留原意、格式与每行开头的[1][2]编号，"
        f"不要合并行，不要额外解释：\n{body}"
    )
    total_chars = sum(len(src) for _, src in batch)
    max_toks = estimate_max_tokens("x" * total_chars, min_tok=160, cap_tok=min(cfg.cap_max_tokens, 640))

    total_toks = 0
    parsed: List[str] | None = None
    try:
        raw, toks = await call_llm(
            client, api_url, prompt, max_toks, cfg,
            is_retry=False, is_external=is_external, api_key=api_key, model_name=model_name,
        )
        total_toks += toks
        parsed = _parse_numbered_batch(raw, len(batch))
    except Exception:
        parsed = None

    outputs: List[Tuple[str, str, str, bool, str]] = []
    if parsed is not None:
        for (h, src), cand_raw in zip(batch, parsed):
            cand = clean_output(cand_raw, src)
            ok, reason = validate_translation(src, cand, primary_lang)
            if ok:
                outputs.append((h, src, cand, True, "ok_batch"))
            else:
                zh, s_ok, s_reason, s_toks = await translate_one(
                    client, api_url, src, primary_lang, glossary, cfg,
                    is_external=is_external, api_key=api_key, model_name=model_name,
                )
                total_toks += s_toks
                outputs.append((h, src, zh, s_ok, s_reason))
        return outputs, total_toks, True

    for h, src in batch:
        zh, s_ok, s_reason, s_toks = await translate_one(
            client, api_url, src, primary_lang, glossary, cfg,
            is_external=is_external, api_key=api_key, model_name=model_name,
        )
        total_toks += s_toks
        outputs.append((h, src, zh, s_ok, s_reason))
    return outputs, total_toks, False


def _interleave_units(units: List[List[Tuple[str, str]]]) -> List[List[Tuple[str, str]]]:
    units.sort(key=lambda u: sum(len(s) for _, s in u), reverse=True)
    n = len(units)
    if n <= 16:
        return units
    split_idx = n // 4
    heavy = units[:split_idx]
    light = units[split_idx:]
    out: List[List[Tuple[str, str]]] = []
    hi = 0
    li = 0
    while hi < len(heavy) or li < len(light):
        if hi < len(heavy):
            out.append(heavy[hi])
            hi += 1
        for _ in range(3):
            if li < len(light):
                out.append(light[li])
                li += 1
    return out


def build_work_units(
    todo_items: List[Tuple[str, str]],
    glossary: Glossary,
    cfg: AppConfig,
) -> List[List[Tuple[str, str]]]:
    if cfg.context_mode:
        units = [[(h, src)] for h, src in todo_items]
        return _interleave_units(units)

    bsize = max(1, int(cfg.micro_batch_size))
    max_chars = max(0, int(cfg.micro_batch_max_chars))

    units: List[List[Tuple[str, str]]] = []
    cur_batch: List[Tuple[str, str]] = []

    def flush_cur():
        nonlocal cur_batch
        if cur_batch:
            units.append(cur_batch)
            cur_batch = []

    for h, src in todo_items:
        eligible = (
            bsize >= 2
            and "\n" not in src
            and len(src) <= max_chars
            and not src.lstrip().startswith(("[", "{"))
            and not glossary.match_terms(src)
        )
        if eligible:
            cur_batch.append((h, src))
            if len(cur_batch) >= bsize:
                flush_cur()
        else:
            flush_cur()
            units.append([(h, src)])

    flush_cur()
    return _interleave_units(units)


def _estimate_unit_tokens(unit: List[Tuple[str, str]], cfg: AppConfig) -> Tuple[int, bool]:
    total_chars = sum(len(s) for _, s in unit)
    if len(unit) > 1:
        est_max = estimate_max_tokens("x" * total_chars, min_tok=160, cap_tok=min(cfg.cap_max_tokens, 640))
        est_prompt = int(total_chars * 0.95) + 40
        est_gen = min(est_max, int(total_chars * 0.95) + 32)
        return est_prompt + est_gen, False
    s = unit[0][1]
    est_max = estimate_max_tokens(s, cfg.min_max_tokens, cfg.cap_max_tokens)
    est_prompt = int(len(s) * 0.95) + 32
    est_gen = min(est_max, int(len(s) * 0.95) + 32)
    is_long = len(s) >= 280 or (est_prompt + est_gen) >= max(900, int(max(384, int(cfg.ctx_per_slot)) * 1.8))
    return est_prompt + est_gen, is_long


async def run_batch_async(
    base_url: str,
    todo_items: List[Tuple[str, str]],
    primary_lang: str,
    glossary: Glossary,
    cfg: AppConfig,
    ckpt_path: str | None,
    concurrency: int,
    progress_cb: Callable[[int, int, float, float, int, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    context_map=None,
    is_external: bool = False,
    api_key: str = "",
    model_name: str = "local",
    results_sink: Dict[str, str] | None = None,
    server_mgr: LlamaServer | None = None,
    active_ctx: int = 0,
    wave_snapshot_cb: Callable[[int, int], None] | None = None,
    failed_review_cap: int = 20000,
    prior_done: int = 0,
) -> Tuple[Dict[str, str], List[Tuple[str, str, str]], Dict[str, int]]:
    def _make_api_url(url_base: str) -> str:
        return normalize_openai_chat_url(url_base) if is_external else f"{url_base.rstrip('/')}/v1/chat/completions"

    def _emit_log(msg: str) -> None:
        if log_cb:
            log_cb(msg)
        else:
            _safe_print(msg)

    api_url = _make_api_url(base_url)
    results: Dict[str, str] = results_sink if results_sink is not None else {}
    failed_reviews: List[Tuple[str, str, str]] = []
    stats = {
        "done": 0,
        "ok": 0,
        "retried_ok": 0,
        "failed": 0,
        "tokens": 0,
        "batch_total": 0,
        "batch_aligned": 0,
    }

    total = len(todo_items)
    if total == 0:
        return results, failed_reviews, stats

    prior_done = max(0, int(prior_done or 0))
    grand_total = prior_done + total
    concurrency = max(1, int(concurrency))
    wave_size = max(100, int(getattr(cfg, "wave_size", 10000) or 10000))
    snapshot_every = max(0, int(getattr(cfg, "snapshot_every", 10000) or 0))
    kv_ratio = max(0.50, min(0.96, float(getattr(cfg, "kv_budget_ratio", 0.90) or 0.90)))
    vram_min_free = max(128, int(getattr(cfg, "vram_watchdog_min_free_mb", 384) or 384))

    waves: List[List[Tuple[str, str]]] = (
        [todo_items[i : i + wave_size] for i in range(0, total, wave_size)]
        if total > wave_size
        else [todo_items]
    )

    aimd = _AdaptiveConcurrencyGate(concurrency)
    kv_gate: _KVTokenBudgetGate | None = None
    if not is_external:
        eff_ctx = int(active_ctx or (server_mgr.active_ctx if server_mgr is not None else cfg.ctx_size) or 0)
        if eff_ctx > 0:
            kv_gate = _KVTokenBudgetGate(
                max_tokens=int(eff_ctx * kv_ratio),
                max_long_concurrent=max(4, concurrency // 2),
            )

    pending_ckpt: List[Tuple[str, str]] = []
    ckpt_fp = open(ckpt_path, "a", encoding="utf-8") if ckpt_path else None
    t0 = time.time()
    last_log = [t0]
    speed_win: collections.deque[Tuple[float, int, int]] = collections.deque([(t0, 0, 0)])
    newly_ok_since_snapshot = 0
    restarts_used = 0
    max_restarts = 4
    crash_threshold = max(4, min(10, concurrency))

    def flush_ckpt(fsync: bool = False):
        if not ckpt_fp or not pending_ckpt:
            return
        for h, v in pending_ckpt:
            ckpt_fp.write(json.dumps({"h": h, "v": v}, ensure_ascii=False) + "\n")
        ckpt_fp.flush()
        if fsync:
            try:
                os.fsync(ckpt_fp.fileno())
            except OSError:
                pass
        pending_ckpt.clear()

    def _estimate_unit_tokens_local(unit: List[Tuple[str, str]]) -> Tuple[int, bool]:
        return _estimate_unit_tokens(unit, cfg)

    def _maybe_report_progress(force: bool = False):
        now = time.time()
        if not force and (now - last_log[0] < 1.0 and stats["done"] != total):
            return
        speed_win.append((now, stats["done"], stats["tokens"]))
        while len(speed_win) > 2 and now - speed_win[0][0] > 60.0:
            speed_win.popleft()
        ref_t, ref_d, ref_tok = speed_win[0]
        el_w = max(now - ref_t, 1e-6)
        dd = max(0, stats["done"] - ref_d)
        dtk = max(0, stats["tokens"] - ref_tok)
        if dd == 0 and stats["done"] > 0:
            el_all = max(now - t0, 1e-6)
            epm = stats["done"] / el_all * 60.0
            tps = stats["tokens"] / el_all
            rate = stats["done"] / el_all
        else:
            epm = dd / el_w * 60.0
            tps = dtk / el_w
            rate = dd / el_w
        rem = int((total - stats["done"]) / max(rate, 1e-6))
        eta_m, eta_s = divmod(rem, 60)
        cum_done = prior_done + stats["done"]
        pct = cum_done * 100.0 / max(grand_total, 1)
        delta_tag = f" (本次+{stats['done']})" if prior_done > 0 else ""
        b_info = (
            f"微包命中 {stats['batch_aligned']}/{stats['batch_total']} | "
            if stats["batch_total"]
            else ("上下文增强 | " if cfg.context_mode else "")
        )
        line = (
            f"[{cum_done}/{grand_total}] {pct:5.1f}%{delta_tag} | "
            f"{epm:6.0f} 条/分 | {tps:5.0f} tok/s | "
            f"{b_info}异常 {stats['failed']} | 预计剩余 {eta_m:02d}:{eta_s:02d}"
        )
        if progress_cb:
            progress_cb(stats["done"], total, epm, tps, rem, line)
        if force or now - last_log[0] >= 4.0 or stats["done"] == total:
            last_log[0] = now
            _emit_log(line)

    def _reconfigure_after_restart(new_base: str, active_conc: int) -> str:
        eff_p = server_mgr.effective_parallel() if server_mgr is not None else active_conc
        aimd.set_max_concurrency(max(1, min(active_conc, eff_p)))
        if kv_gate is not None and server_mgr is not None:
            kv_gate.reconfigure(
                max_tokens=int(max(1024, server_mgr.active_ctx) * kv_ratio),
                max_long_concurrent=max(4, min(active_conc, eff_p) // 2),
            )
        return _make_api_url(new_base)

    limits = httpx.Limits(
        max_connections=concurrency + 8,
        max_keepalive_connections=concurrency + 8,
    )
    read_to = max(30.0, float(cfg.external_api_timeout)) if is_external else 90.0
    timeout = httpx.Timeout(connect=10.0, read=read_to, write=10.0, pool=15.0)

    try:
        async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
            for w_idx, wave_items in enumerate(waves):
                if cancel_event and cancel_event.is_set():
                    break
                if len(waves) > 1:
                    if prior_done > 0:
                        _emit_log(
                            f"[波次 {w_idx + 1}/{len(waves)}] 开始处理本批 {len(wave_items):,} 条"
                            f"（总进度 {prior_done + stats['done']:,}/{grand_total:,}，本次 {stats['done']:,}/{total:,}）"
                        )
                    else:
                        _emit_log(f"[波次 {w_idx + 1}/{len(waves)}] 开始处理本批 {len(wave_items):,} 条（累计 {stats['done']:,}/{total:,}）")

                pending_units = build_work_units(wave_items, glossary, cfg)
                wave_server_err = 0

                while pending_units and not (cancel_event and cancel_event.is_set()):
                    queue_cap = max(concurrency * 4, 64)
                    queue: asyncio.Queue[List[Tuple[str, str]] | None] = asyncio.Queue(maxsize=queue_cap)
                    crash_abort = False
                    consec_server_err = 0
                    retry_units: List[List[Tuple[str, str]]] = []
                    feed_idx = 0

                    async def feeder():
                        nonlocal feed_idx
                        while feed_idx < len(pending_units):
                            if crash_abort or (cancel_event and cancel_event.is_set()):
                                break
                            await queue.put(pending_units[feed_idx])
                            feed_idx += 1
                        for _ in range(concurrency):
                            await queue.put(None)

                    async def worker():
                        nonlocal crash_abort, consec_server_err, wave_server_err, newly_ok_since_snapshot
                        while True:
                            unit = await queue.get()
                            if unit is None:
                                queue.task_done()
                                return
                            if crash_abort or (cancel_event and cancel_event.is_set()):
                                if crash_abort:
                                    retry_units.append(unit)
                                queue.task_done()
                                continue

                            got_aimd = await aimd.acquire(cancel_event=cancel_event)
                            if not got_aimd:
                                queue.task_done()
                                continue

                            kv_need = 0
                            is_long = False
                            got_kv = True
                            try:
                                if kv_gate is not None:
                                    est_tok, is_long = _estimate_unit_tokens_local(unit)
                                    got_kv, kv_need = await kv_gate.acquire(est_tok, is_long=is_long, cancel_event=cancel_event)
                                    if not got_kv:
                                        continue
                                if crash_abort or (cancel_event and cancel_event.is_set()):
                                    if crash_abort:
                                        retry_units.append(unit)
                                    continue

                                if len(unit) > 1:
                                    outs, toks, aligned = await translate_micro_batch(
                                        client, api_url, unit, primary_lang, glossary, cfg,
                                        is_external=is_external, api_key=api_key, model_name=model_name,
                                    )
                                    stats["batch_total"] += 1
                                    if aligned:
                                        stats["batch_aligned"] += 1
                                    stats["tokens"] += toks
                                    any_transient = False
                                    any_rate_limit = False
                                    retry_pairs: List[Tuple[str, str]] = []
                                    for h, src, zh, ok, reason in outs:
                                        is_tr, is_rl = (False, False) if ok else _is_transient_transport_error(reason)
                                        if is_tr:
                                            any_transient = True
                                            if is_rl:
                                                any_rate_limit = True
                                        if not ok and is_tr and server_mgr is not None and not is_external and restarts_used < max_restarts:
                                            retry_pairs.append((h, src))
                                            consec_server_err += 1
                                            wave_server_err += 1
                                            continue
                                        results[h] = zh
                                        stats["done"] += 1
                                        if ok:
                                            stats["ok"] += 1
                                            newly_ok_since_snapshot += 1
                                            if reason not in ("ok", "ok_batch"):
                                                stats["retried_ok"] += 1
                                            if ckpt_fp:
                                                pending_ckpt.append((h, zh))
                                        else:
                                            stats["failed"] += 1
                                            if len(failed_reviews) < failed_review_cap:
                                                failed_reviews.append((src, zh, reason))
                                    if retry_pairs:
                                        if consec_server_err >= crash_threshold and not server_mgr.is_healthy(2.0):
                                            crash_abort = True
                                            retry_units.append(retry_pairs)
                                        else:
                                            # Non-crash transient failure: commit immediately as failed
                                            for h, src in retry_pairs:
                                                results[h] = src
                                                stats["done"] += 1
                                                stats["failed"] += 1
                                                if len(failed_reviews) < failed_review_cap:
                                                    failed_reviews.append((src, src, "http_err:transient"))
                                    if any_transient:
                                        _lim, _ce, backoff_s = await aimd.record_transient_error(any_rate_limit)
                                        if not crash_abort and backoff_s > 0 and not (cancel_event and cancel_event.is_set()):
                                            await asyncio.sleep(backoff_s)
                                    else:
                                        consec_server_err = 0
                                        await aimd.record_success()
                                else:
                                    h, src = unit[0]
                                    ctx_lines, spk = (context_map.get(h) if context_map else None) or (None, None)
                                    zh, ok, reason, toks = await translate_one(
                                        client, api_url, src, primary_lang, glossary, cfg,
                                        context_lines=ctx_lines, speaker=spk,
                                        is_external=is_external, api_key=api_key, model_name=model_name,
                                    )
                                    stats["tokens"] += toks
                                    is_tr, is_rl = (False, False) if ok else _is_transient_transport_error(reason)
                                    if is_tr:
                                        consec_server_err += 1
                                        wave_server_err += 1
                                        if (
                                            server_mgr is not None
                                            and not is_external
                                            and restarts_used < max_restarts
                                            and consec_server_err >= crash_threshold
                                            and not server_mgr.is_healthy(2.0)
                                        ):
                                            crash_abort = True
                                            retry_units.append(unit)
                                            continue
                                        results[h] = zh
                                        stats["done"] += 1
                                        stats["failed"] += 1
                                        if len(failed_reviews) < failed_review_cap:
                                            failed_reviews.append((src, zh, reason))
                                        _lim, _ce, backoff_s = await aimd.record_transient_error(is_rl)
                                        if backoff_s > 0 and not (cancel_event and cancel_event.is_set()):
                                            await asyncio.sleep(backoff_s)
                                    else:
                                        consec_server_err = 0
                                        await aimd.record_success()
                                        results[h] = zh
                                        stats["done"] += 1
                                        if ok:
                                            stats["ok"] += 1
                                            newly_ok_since_snapshot += 1
                                            if reason != "ok":
                                                stats["retried_ok"] += 1
                                            if ckpt_fp:
                                                pending_ckpt.append((h, zh))
                                        else:
                                            stats["failed"] += 1
                                            if len(failed_reviews) < failed_review_cap:
                                                failed_reviews.append((src, zh, reason))

                                if ckpt_fp and len(pending_ckpt) >= cfg.checkpoint_flush_every:
                                    flush_ckpt()
                                _maybe_report_progress()
                            finally:
                                if kv_gate is not None and got_kv and kv_need > 0:
                                    await kv_gate.release(kv_need, is_long=is_long)
                                await aimd.release()
                                queue.task_done()

                    feed_task = asyncio.create_task(feeder())
                    workers = [asyncio.create_task(worker()) for _ in range(concurrency)]
                    await asyncio.gather(feed_task, *workers)
                    flush_ckpt(fsync=crash_abort)

                    if crash_abort and server_mgr is not None and not is_external and not (cancel_event and cancel_event.is_set()):
                        if feed_idx < len(pending_units):
                            retry_units.extend(pending_units[feed_idx:])
                        if restarts_used >= max_restarts:
                            _emit_log("[WARN] 本地服务重启次数已达上限，停止重试剩余本波次异常条目。")
                            break
                        restarts_used += 1
                        _emit_log(
                            f"[自愈重启] 检测到本地推理服务异常/掉线，保存断点并降档重启 "
                            f"(第 {restarts_used}/{max_restarts} 次，待续跑 {len(retry_units)} 个单元)..."
                        )
                        try:
                            new_base = server_mgr.restart(step_down=True)
                            api_url = _reconfigure_after_restart(new_base, concurrency)
                            _emit_log(f"[自愈重启] 服务已恢复 (slots={server_mgr.effective_parallel()}, ctx={server_mgr.active_ctx})")
                        except Exception as exc:
                            _emit_log(f"[ERR] 本地服务自愈重启失败: {exc}")
                            raise
                        pending_units = retry_units
                    else:
                        pending_units = []

                flush_ckpt(fsync=True)
                if len(waves) > 1:
                    del pending_units
                    gc.collect()

                if (
                    wave_snapshot_cb is not None
                    and snapshot_every > 0
                    and newly_ok_since_snapshot >= snapshot_every
                    and not (cancel_event and cancel_event.is_set())
                ):
                    try:
                        wave_snapshot_cb(stats["done"], total)
                        newly_ok_since_snapshot = 0
                    except Exception as exc:
                        _emit_log(f"[WARN] 中间快照保存失败: {exc}")

                if (
                    len(waves) > 1
                    and w_idx + 1 < len(waves)
                    and not is_external
                    and server_mgr is not None
                    and not (cancel_event and cancel_event.is_set())
                ):
                    unhealthy = not server_mgr.is_healthy(3.0)
                    low_vram = False
                    if cfg.backend != "cpu" and int(cfg.gpu_layers) != 0:
                        vram_now = query_gpu_vram_mb()
                        if vram_now and vram_now[0] < vram_min_free:
                            low_vram = True
                    high_err = wave_server_err >= max(6, concurrency)
                    if unhealthy or low_vram or high_err:
                        if restarts_used < max_restarts:
                            restarts_used += 1
                            reason_txt = "服务无响应" if unhealthy else ("可用显存偏低" if low_vram else "波次瞬时错误偏多")
                            _emit_log(
                                f"[显存/健康看门狗] {reason_txt}，波次间隙安全重启 "
                                f"({restarts_used}/{max_restarts})..."
                            )
                            new_base = server_mgr.restart(step_down=(low_vram or high_err))
                            api_url = _reconfigure_after_restart(new_base, concurrency)

            _maybe_report_progress(force=True)
            flush_ckpt(fsync=True)
    finally:
        if ckpt_fp:
            ckpt_fp.close()

    return results, failed_reviews, stats


async def refine_failed_with_external_api(
    failed_reviews: List[Tuple[str, str, str]],
    primary_lang: str,
    glossary: Glossary,
    cfg: AppConfig,
    ckpt_path: str | None = None,
    context_map: Dict[str, Tuple[List[str], str | None]] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[Dict[str, str], List[Tuple[str, str, str]], int]:
    chat_url = normalize_openai_chat_url(cfg.external_api_base_url)
    model_name = (cfg.external_api_model or "").strip()
    api_key = resolve_external_api_key(cfg)
    if not failed_reviews or not chat_url or not model_name:
        return {}, failed_reviews, 0

    def emit(m: str):
        if log_cb:
            log_cb(m)
        else:
            _safe_print(m)

    emit(f"[混合精修] 本地质检异常 {len(failed_reviews)} 条，正在调用外部 API ({model_name}) 二段精修...")
    conc = max(1, min(16, int(cfg.external_api_concurrency or 4), len(failed_reviews)))
    queue: asyncio.Queue[Tuple[str, str, str] | None] = asyncio.Queue()
    for item in failed_reviews:
        queue.put_nowait(item)
    for _ in range(conc):
        queue.put_nowait(None)

    refined: Dict[str, str] = {}
    remaining: List[Tuple[str, str, str]] = []
    ok_cnt = [0]

    timeout = httpx.Timeout(connect=10.0, read=max(30.0, float(cfg.external_api_timeout)), write=10.0, pool=15.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        async def worker():
            while True:
                item = await queue.get()
                if item is None:
                    queue.task_done()
                    return
                src, prev_zh, prev_reason = item
                if cancel_event and cancel_event.is_set():
                    remaining.append(item)
                    queue.task_done()
                    continue
                h = text_hash(src)
                ctx_lines, spk = (context_map.get(h) if context_map else None) or (None, None)
                zh, ok, new_reason, _ = await translate_one(
                    client, chat_url, src, primary_lang, glossary, cfg,
                    context_lines=ctx_lines, speaker=spk,
                    is_external=True, api_key=api_key, model_name=model_name,
                )
                if ok:
                    refined[h] = zh
                    ok_cnt[0] += 1
                else:
                    remaining.append((src, prev_zh, f"{prev_reason}|ext:{new_reason}"))
                queue.task_done()

        await asyncio.gather(*(asyncio.create_task(worker()) for _ in range(conc)))

    if ckpt_path and refined:
        with open(ckpt_path, "a", encoding="utf-8") as fp:
            for h, v in refined.items():
                fp.write(json.dumps({"h": h, "v": v}, ensure_ascii=False) + "\n")

    emit(f"[混合精修] 完成：成功修复 {ok_cnt[0]}/{len(failed_reviews)} 条，剩余待复核 {len(remaining)} 条。")
    return refined, remaining, ok_cnt[0]


def _split_sensitive_chunks(text: str) -> List[str]:
    parts = re.split(r"([。！？!?\n]+|\.(?=\s|$))", text)
    text_cnt = sum(1 for i, p in enumerate(parts) if i % 2 == 0 and p.strip())
    if text_cnt >= 2:
        return parts
    parts = re.split(r"([，,、；;：:…]+)", text)
    text_cnt = sum(1 for i, p in enumerate(parts) if i % 2 == 0 and p.strip())
    return parts if text_cnt >= 2 else [text]


async def retry_sensitive_with_external_api(
    sens_items: List[Tuple[str, str, str]],
    primary_lang: str,
    glossary: Glossary,
    cfg: AppConfig,
    ckpt_path: str | None = None,
    context_map: Dict[str, Tuple[List[str], str | None]] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[Dict[str, str], List[Tuple[str, str, str]], int]:
    chat_url = normalize_openai_chat_url(cfg.external_api_base_url)
    model_name = (cfg.external_api_model or "").strip()
    api_key = resolve_external_api_key(cfg)
    if not sens_items or not chat_url or not model_name:
        return {}, sens_items, 0

    attempts = max(1, min(5, int(cfg.external_sensitive_retry_attempts or 3)))
    tgt_name = TARGET_DISPLAY_ZH.get(cfg.target_lang.lower(), "简体中文")
    conc = max(1, min(8, int(cfg.external_api_concurrency or 4), len(sens_items)))

    def emit(m: str):
        if log_cb:
            log_cb(m)
        else:
            _safe_print(m)

    recovered: Dict[str, str] = {}
    remaining: List[Tuple[str, str, str]] = []
    ok_cnt = [0]
    queue: asyncio.Queue[Tuple[str, str, str] | None] = asyncio.Queue()
    for item in sens_items:
        queue.put_nowait(item)
    for _ in range(conc):
        queue.put_nowait(None)

    timeout = httpx.Timeout(connect=10.0, read=max(30.0, float(cfg.external_api_timeout)), write=10.0, pool=15.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        async def _attempt_once(src: str, round_idx: int, ctx_lines, spk) -> Tuple[str, bool, str]:
            max_toks = estimate_max_tokens(src, cfg.min_max_tokens, cfg.cap_max_tokens)
            if round_idx == 1:
                prompt = glossary.build_prompt(src, cfg.target_lang, context_lines=ctx_lines, speaker=spk)
                try:
                    raw, _ = await call_llm(
                        client, chat_url, prompt, max_toks, cfg,
                        is_retry=True, is_external=True, api_key=api_key,
                        model_name=model_name, system_prompt=_NEUTRAL_SENSITIVE_SYSTEM_PROMPT,
                    )
                    cand = clean_output(raw, src)
                    v_ok, v_reason = validate_translation(src, cand, primary_lang)
                    return cand, v_ok, v_reason
                except ExternalContentFilterError:
                    return src, False, "content_filter"
                except Exception as exc:
                    return src, False, f"retry_err:{type(exc).__name__}"

            if round_idx == 2:
                parts = _split_sensitive_chunks(src)
                if len(parts) < 2:
                    return src, False, "skip_unsplit"
                out_parts: List[str] = []
                for idx_p, part in enumerate(parts):
                    if idx_p % 2 == 1 or not part.strip():
                        out_parts.append(part)
                        continue
                    c_prompt = f"将以下文本忠实直译为{tgt_name}，保留原意与格式，只需要输出翻译后的结果，不要额外解释：\n{part}"
                    c_max = estimate_max_tokens(part, cfg.min_max_tokens, cfg.cap_max_tokens)
                    try:
                        raw, _ = await call_llm(
                            client, chat_url, c_prompt, c_max, cfg,
                            is_retry=True, is_external=True, api_key=api_key,
                            model_name=model_name, system_prompt=_NEUTRAL_SENSITIVE_SYSTEM_PROMPT,
                        )
                        c_cand = clean_output(raw, part)
                        c_ok, c_reason = validate_translation(part, c_cand, primary_lang)
                        if not c_ok:
                            return src, False, c_reason
                        out_parts.append(c_cand)
                    except ExternalContentFilterError:
                        return src, False, "content_filter"
                    except Exception as exc:
                        return src, False, f"retry_err:{type(exc).__name__}"
                joined = "".join(out_parts)
                v_ok, v_reason = validate_translation(src, joined, primary_lang)
                return joined, v_ok, v_reason

            masked, phs = mask_placeholders(src)
            bump_cfg = dataclasses.replace(cfg, retry_temperature=min(0.65, float(cfg.retry_temperature or 0.25) + 0.1 * (round_idx - 2)))
            u_prompt = f"将以下文本忠实直译为{tgt_name}，保留原意与格式，只需要输出翻译后的结果，不要额外解释：\n{masked}"
            try:
                raw, _ = await call_llm(
                    client, chat_url, u_prompt, max_toks, bump_cfg,
                    is_retry=True, is_external=True, api_key=api_key,
                    model_name=model_name, system_prompt="",
                )
                cand = clean_output(raw, masked)
                if phs:
                    restored, u_ok = unmask_placeholders(cand, phs)
                    if not u_ok:
                        return src, False, "missing_placeholder"
                    cand = restored
                v_ok, v_reason = validate_translation(src, cand, primary_lang)
                return cand, v_ok, v_reason
            except ExternalContentFilterError:
                return src, False, "content_filter"
            except Exception as exc:
                return src, False, f"retry_err:{type(exc).__name__}"

        async def worker():
            while True:
                item = await queue.get()
                if item is None:
                    queue.task_done()
                    return
                src, prev_zh, prev_reason = item
                if cancel_event and cancel_event.is_set():
                    remaining.append(item)
                    queue.task_done()
                    continue
                h = text_hash(src)
                ctx_lines, spk = (context_map.get(h) if context_map else None) or (None, None)
                solved = False
                last_reason = prev_reason
                for r_idx in range(1, attempts + 1):
                    if cancel_event and cancel_event.is_set():
                        break
                    cand, ok, r_reason = await _attempt_once(src, r_idx, ctx_lines, spk)
                    if ok:
                        recovered[h] = cand
                        ok_cnt[0] += 1
                        solved = True
                        break
                    if r_reason != "skip_unsplit":
                        last_reason = r_reason
                if not solved:
                    remaining.append((src, prev_zh, f"{prev_reason}|sens_retry:{last_reason}"))
                queue.task_done()

        await asyncio.gather(*(asyncio.create_task(worker()) for _ in range(conc)))

    if ckpt_path and recovered:
        with open(ckpt_path, "a", encoding="utf-8") as fp:
            for h, v in recovered.items():
                fp.write(json.dumps({"h": h, "v": v}, ensure_ascii=False) + "\n")

    emit(f"[敏感句自动重试] 完成：成功恢复 {ok_cnt[0]}/{len(sens_items)} 条，剩余待复核 {len(remaining)} 条。")
    return recovered, remaining, ok_cnt[0]


def handle_external_sensitive_failures(
    failed_reviews: List[Tuple[str, str, str]],
    primary_lang: str,
    glossary: Glossary,
    cfg: AppConfig,
    ckpt_path: str | None = None,
    context_map: Dict[str, Tuple[List[str], str | None]] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[Dict[str, str], List[Tuple[str, str, str]], Dict[str, int]]:
    stats = {"sensitive_total": 0, "local_ok": 0, "ext_retry_ok": 0}
    if not failed_reviews or not cfg.external_sensitive_local_fallback:
        return {}, failed_reviews, stats
    sens_items = [it for it in failed_reviews if is_sensitive_failure(it[2])]
    if not sens_items:
        return {}, failed_reviews, stats
    other_items = [it for it in failed_reviews if not is_sensitive_failure(it[2])]
    stats["sensitive_total"] = len(sens_items)

    def emit(m: str):
        if log_cb:
            log_cb(m)
        else:
            _safe_print(m)

    local_ready, local_model_path = resolve_available_local_model(cfg)
    if local_ready:
        emit(
            f"[敏感句本地接管] 检测到 {len(sens_items)} 条敏感/拒答句，"
            f"已检测到本地模型 ({os.path.basename(local_model_path)})，启动本地无审查模型接管翻译..."
        )
        local_cfg = dataclasses.replace(cfg, model_path=local_model_path)
        todo_sens = [(text_hash(src), src) for src, _zh, _r in sens_items]
        try:
            with LlamaServer(local_cfg) as srv:
                if cancel_event and cancel_event.is_set():
                    return {}, failed_reviews, stats
                eff = srv.effective_parallel()
                conc = local_cfg.concurrency if local_cfg.concurrency > 0 else eff
                conc = max(1, min(conc, eff, len(todo_sens)))
                res_map, rem_sens, _st = asyncio.run(
                    run_batch_async(
                        srv.base_url,
                        todo_sens,
                        primary_lang,
                        glossary,
                        local_cfg,
                        ckpt_path,
                        conc,
                        context_map=context_map,
                        log_cb=log_cb,
                        cancel_event=cancel_event,
                    )
                )
            rem_src = {src for src, _z, _r in rem_sens}
            recovered = {h: res_map[h] for h, src in todo_sens if src not in rem_src and h in res_map}
            stats["local_ok"] = len(recovered)
            emit(f"[敏感句本地接管] 完成：本地成功接管 {len(recovered)}/{len(sens_items)} 条，剩余 {len(rem_sens)} 条。")
            return recovered, other_items + rem_sens, stats
        except Exception as exc:
            emit(f"[WARN] 本地模型启动失败 ({type(exc).__name__}: {exc})，自动回退外部多策略重试。")

    attempts = max(1, min(5, int(cfg.external_sensitive_retry_attempts or 3)))
    emit(
        f"[敏感句自动重试] 检测到 {len(sens_items)} 条敏感/拒答句，"
        f"未检测到可用本地模型，自动启用多策略重试（最多 {attempts} 轮）..."
    )
    recovered, rem_sens, retry_ok = asyncio.run(
        retry_sensitive_with_external_api(
            sens_items,
            primary_lang,
            glossary,
            cfg,
            ckpt_path=ckpt_path,
            context_map=context_map,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )
    )
    stats["ext_retry_ok"] = retry_ok
    return recovered, other_items + rem_sens, stats


def print_scan_summary(scan: ScanResult, src_path: str):
    p_name = LANG_DISPLAY_ZH.get(scan.primary_lang, scan.primary_lang)
    print("=" * 64, flush=True)
    print(f"输入文件 : {src_path}", flush=True)
    print(f"总条目数 : {scan.total:,}", flush=True)
    print(f"识别主语言: {p_name} ({scan.primary_lang})  [本次仅翻译主语言]", flush=True)
    print(f"  - 待翻译 ({scan.primary_lang})  : {scan.counts.get('translate', 0):,}", flush=True)
    print(f"  - 跳过已有中文    : {scan.counts.get('skip_existing_zh', 0):,}", flush=True)
    print(f"  - 跳过副语言包    : {scan.counts.get('skip_secondary_lang', 0):,}", flush=True)
    print(f"  - 跳过代码/资源   : {scan.counts.get('skip_code_or_asset', 0):,}", flush=True)
    if scan.lang_distribution:
        dist_str = ", ".join(f"{k}:{v:,}" for k, v in list(scan.lang_distribution.items())[:8])
        print(f"  - 语种分布明细    : {dist_str}", flush=True)
    print("=" * 64, flush=True)


def main():
    ap = argparse.ArgumentParser(description="本地高速游戏文本翻译引擎（HY-MT1.5 / 通用 GGUF）")
    ap.add_argument("--input", default=None, help="待翻译 JSON 路径（默认 00_input 下最新 .json）")
    ap.add_argument("--output", default=None, help="输出 JSON 路径（默认 50_output/<stem>.zh.json）")
    ap.add_argument("--config", default=None, help="配置文件路径（默认 config.json）")
    ap.add_argument("--model", default=None, help="覆盖模型路径（支持任意 .gguf）")
    ap.add_argument("--lang", default=None, help="指定源语言（auto/en/ja/ko/ru/...，默认 auto）")
    ap.add_argument("--all-langs", action="store_true", help="不跳过副语言包（默认自动跳过副语言）")
    ap.add_argument("--limit", type=int, default=None, help="仅翻译前 N 条（测试用）")
    ap.add_argument("--sample-test", type=int, default=None, help="随机抽取 N 条做试跑对比（不写正式输出）")
    ap.add_argument("--scan-only", action="store_true", help="仅做语种与过滤扫描，不启动模型")
    ap.add_argument("--fresh", action="store_true", help="忽略已有断点，从头翻译")
    ap.add_argument("--extract-from", default=None, help="直接从游戏根目录提取原文 JSON 再翻译")
    ap.add_argument("--game-dir", default=None, help="翻译完成后直接无损安装补丁到指定游戏目录")
    ap.add_argument(
        "--patch-engine",
        choices=("auto", "renpy", "nwjs", "unity", "kirikiri", "wolf", "rpgm_ruby", "all", "none"),
        default=None,
        help="补丁引擎模式（默认跟随 config.json）",
    )
    ap.add_argument(
        "--reuse-from",
        action="append",
        default=None,
        help="增量翻译/版本升级迁移：复用旧版 .zh.json 译文（可多次传入或用 ; 分隔）",
    )
    ap.add_argument("--context-mode", action="store_true", help="开启说话人与滑窗上下文增强模式（质量优先）")
    ap.add_argument("--context-window", type=int, default=None, help="上下文滑窗前文句数（默认 2）")
    ap.add_argument("--api-mode", choices=("local", "hybrid", "external"), default=None, help="推理模式：local/hybrid/external")
    ap.add_argument("--api-url", default=None, help="外部 OpenAI 兼容 API Base URL")
    ap.add_argument("--api-model", default=None, help="外部 OpenAI 兼容模型名")
    ap.add_argument("--api-key", default=None, help="外部 OpenAI 兼容 API Key（也可使用 OPENAI_API_KEY 环境变量）")
    ap.add_argument("--patch-apk", default=None, help="将已翻译 .zh.json 注入并双签名到 Ren'Py / RPGM WebView APK（安卓系统默认字体）")
    ap.add_argument("--win-to-apk", default=None, help="【实验性】将 Windows HTML5 游戏打包为独立 APK（可选配合 --input 注入译文）")
    ap.add_argument("--apk-name", default=None, help="Win 版转 APK 时的应用显示名（默认自动读取）")
    ap.add_argument("--apk-template", default=None, help="可选：指定本地 lgt_webview_shell.apk 壳模板路径")
    ap.add_argument("--apk-output", default=None, help="输出已签名 APK 路径（默认 <原名>_zh_signed.apk）")
    args = ap.parse_args()

    if args.win_to_apk:
        zh_json = os.path.abspath(args.input) if args.input else None
        _sub, out_apk, summary = build_apk_from_win_game(
            args.win_to_apk,
            out_apk_path=args.apk_output,
            json_path=zh_json,
            app_name=args.apk_name,
            template_apk_path=args.apk_template,
            log_cb=lambda m: _safe_print(m),
        )
        _safe_print(summary)
        return

    if args.patch_apk:
        zh_json = os.path.abspath(args.input) if args.input else pick_latest_translated_json()
        _eng, out_apk, summary = patch_apk_with_json(
            zh_json,
            args.patch_apk,
            out_apk_path=args.apk_output,
            log_cb=lambda m: _safe_print(m),
        )
        _safe_print(summary)
        return

    cfg = load_config(args.config)
    if args.model:
        cfg.model_path = args.model
    if args.lang:
        cfg.source_lang = args.lang
    if args.all_langs:
        cfg.skip_secondary_languages = False
    if args.context_mode:
        cfg.context_mode = True
    if args.context_window is not None:
        cfg.context_window_size = max(0, min(5, int(args.context_window)))
    if args.api_mode:
        cfg.api_mode = args.api_mode
    if args.api_url:
        cfg.external_api_base_url = args.api_url
    if args.api_model:
        cfg.external_api_model = args.api_model
    if args.api_key:
        cfg.external_api_key = args.api_key

    mem_paths = parse_memory_paths(args.reuse_from) if args.reuse_from else parse_memory_paths(cfg.reuse_memory_path)

    if args.extract_from:
        ext_res = extract_from_game_dir(args.extract_from, log_cb=lambda m: print(m, flush=True))
        src_path = ext_res.out_json_path
        if not args.game_dir:
            args.game_dir = os.path.abspath(args.extract_from)
    else:
        src_path = os.path.abspath(args.input) if args.input else pick_default_input()
    if not os.path.isfile(src_path):
        print(f"[ERR] 找不到输入文件: {src_path}", file=sys.stderr)
        sys.exit(1)

    for d in (WORK_DIR, OUTPUT_DIR, LOGS_DIR):
        os.makedirs(d, exist_ok=True)

    t_all = time.time()
    with open(src_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        print("[ERR] 输入 JSON 顶层必须是 {原文: 原文} 字典对象。", file=sys.stderr)
        sys.exit(2)

    keys = list(data.keys())
    file_sig = sha256_file_short(src_path, 8)
    stem = os.path.splitext(os.path.basename(src_path))[0]
    safe_stem = re.sub(r"[^\w\-]+", "_", stem).strip("_") or "input"

    t_scan = time.time()
    scan = scan_entries(
        keys,
        forced_lang=cfg.source_lang,
        skip_secondary=cfg.skip_secondary_languages,
    )
    print_scan_summary(scan, src_path)
    print(f"[Scan] 耗时 {time.time() - t_scan:.2f}s", flush=True)

    if args.scan_only:
        return

    glossary = Glossary.load(cfg.glossary_abs_path)

    if args.sample_test is not None:
        pool = [keys[i] for i in scan.to_translate_indices]
        random.seed(42)
        picked = random.sample(pool, min(args.sample_test, len(pool)))
        todo_items = [(text_hash(s), s) for s in picked]
        print(f"\n[SampleTest] 启动模型试跑 {len(todo_items)} 条真实文本: {os.path.basename(cfg.model_abs_path)}", flush=True)
        with LlamaServer(cfg) as srv:
            eff = srv.effective_parallel()
            conc = cfg.concurrency if cfg.concurrency > 0 else eff
            conc = min(conc, eff, max(len(todo_items), 1))
            vram_after = query_gpu_vram_mb()
            if vram_after:
                used = vram_after[1] - vram_after[0]
                print(f"[Server] 已就绪 (并发槽={eff}, 实时显存占用={used}/{vram_after[1]} MiB, 剩余={vram_after[0]} MiB)", flush=True)
            t0 = time.time()
            res_map, reviews, stats = asyncio.run(
                run_batch_async(srv.base_url, todo_items, scan.primary_lang, glossary, cfg, None, conc)
            )
            dt = max(time.time() - t0, 1e-6)
        out_txt = os.path.join(LOGS_DIR, f"{safe_stem}_sample_test.txt")
        with open(out_txt, "w", encoding="utf-8") as f:
            f.write(
                f"# 试跑 {len(todo_items)} 条 | 模型: {os.path.basename(cfg.model_abs_path)} | "
                f"耗时: {dt:.2f}s | {len(todo_items)/dt*60:.0f} 条/分 | "
                f"{stats['tokens']/dt:.0f} tok/s | 微包对齐: {stats['batch_aligned']}/{stats['batch_total']} | 异常: {stats['failed']}\n\n"
            )
            for h, s in todo_items:
                f.write(f"SRC: {s}\nZH : {res_map.get(h, '')}\n\n")
        print(
            f"\n[SampleTest DONE] 耗时 {dt:.2f}s ({len(todo_items)/dt*60:.0f} 条/分, {stats['tokens']/dt:.0f} tok/s, "
            f"微包对齐 {stats['batch_aligned']}/{stats['batch_total']})",
            flush=True,
        )
        print(f"试跑结果已保存: {out_txt}", flush=True)
        return

    ckpt_path = os.path.join(WORK_DIR, f"{safe_stem}_{file_sig}.jsonl")
    out_path = os.path.abspath(args.output) if args.output else os.path.join(OUTPUT_DIR, f"{safe_stem}.zh.json")
    report_path = os.path.join(LOGS_DIR, f"{safe_stem}_report.json")
    sample_path = os.path.join(LOGS_DIR, f"{safe_stem}_sample.txt")
    review_path = os.path.join(LOGS_DIR, f"{safe_stem}_review.txt")

    if args.fresh and os.path.isfile(ckpt_path):
        os.remove(ckpt_path)

    model_label = cfg.external_api_model if cfg.api_mode == "external" else os.path.basename(cfg.model_abs_path)
    translate_set = set(scan.to_translate_indices)

    done_map, raw_ckpt_lines = load_checkpoint_with_stats(ckpt_path)
    if not args.fresh and raw_ckpt_lines > max(int(len(done_map) * 1.35) + 200, 1000):
        if compact_checkpoint(ckpt_path, done_map, model_label):
            print(f"[断点压缩] 已去重压缩断点文件（{raw_ckpt_lines:,} -> {len(done_map):,} 行）。", flush=True)

    if not args.fresh:
        valid_hashes = {text_hash(keys[i]) for i in translate_set}
        rep_cnt = read_report_translated_count(report_path)
        if not os.path.isfile(ckpt_path) or len(done_map) == 0 or (rep_cnt > len(done_map)):
            seeded_same = seed_done_map_from_json(
                out_path,
                done_map,
                valid_hashes=valid_hashes,
                ckpt_path=ckpt_path,
                model_name=model_label,
            )
            if seeded_same > 0:
                print(f"[续译继承] 从已有译文文件补回 {seeded_same:,} 条已翻译记录。", flush=True)
        if len(done_map) == 0:
            prev_outs = find_compatible_previous_outputs(OUTPUT_DIR, LOGS_DIR, safe_stem, out_path, model_label)
            if prev_outs:
                seeded_prev = seed_done_map_from_json(
                    prev_outs[0],
                    done_map,
                    valid_hashes=valid_hashes,
                    ckpt_path=ckpt_path,
                    model_name=model_label,
                )
                if seeded_prev > 0:
                    print(
                        f"[续译继承] 自动复用同游戏历史译文 {seeded_prev:,} 条（{os.path.basename(prev_outs[0])}）。",
                        flush=True,
                    )

    tm = load_translation_memory(mem_paths)
    tm_hits = 0
    exact_hits = 0
    todo_items: List[Tuple[str, str]] = []
    seen_hash = set()

    for idx in scan.to_translate_indices:
        k = keys[idx]
        ex = glossary.match_exact(k)
        if ex is not None:
            exact_hits += 1
            continue
        h = text_hash(k)
        if h in done_map or h in seen_hash:
            continue
        if tm.size > 0:
            tm_val = tm.lookup(k)
            if tm_val is not None:
                done_map[h] = tm_val
                tm_hits += 1
                seen_hash.add(h)
                continue
        seen_hash.add(h)
        todo_items.append((h, k))

    if args.limit is not None:
        todo_items = todo_items[: args.limit]

    context_map = None
    if cfg.context_mode:
        spk_meta = load_speaker_metadata(src_path)
        context_map = build_context_map(keys, scan.to_translate_indices, spk_meta, cfg.context_window_size)

    already_done = max(0, len(translate_set) - len(todo_items))
    print(
        f"[Plan] 模式: {cfg.api_mode} | 模型: {model_label} | 上下文增强: {'开' if cfg.context_mode else '关'} | "
        f"已有断点: {len(done_map) - tm_hits:,} | 旧版复用: {tm_hits:,} | 精确术语: {exact_hits:,} | 本次待翻: {len(todo_items):,}",
        flush=True,
    )
    if len(todo_items) > max(100, int(cfg.wave_size or 10000)):
        print(
            f"[大文本保护] 分波次={int(cfg.wave_size or 10000):,} | 显存KV门控+自适应并发已启用 | "
            f"每 {int(cfg.snapshot_every or 10000):,} 条自动快照落盘",
            flush=True,
        )

    def _save_partial_snapshot(_done_n: int, _tot_n: int):
        ch_snap = write_dict_json_streaming(out_path, keys, data, translate_set, done_map, glossary, backup_existing=False)
        snap_report = {
            "input": src_path,
            "output": out_path,
            "file_sha8": file_sig,
            "model": model_label,
            "api_mode": cfg.api_mode,
            "primary_lang": scan.primary_lang,
            "total_entries": scan.total,
            "translated_total": ch_snap,
            "completed": False,
            "elapsed_s": round(time.time() - t_all, 1),
        }
        with open(report_path, "w", encoding="utf-8") as rf:
            json.dump(snap_report, rf, ensure_ascii=False, indent=2)
        print(f"[自动快照] 已安全落盘累计译文 {ch_snap:,} 条。", flush=True)

    run_stats = {
        "done": 0, "ok": 0, "retried_ok": 0, "failed": 0,
        "tokens": 0, "batch_total": 0, "batch_aligned": 0,
    }
    failed_reviews: List[Tuple[str, str, str]] = []
    ext_refined_ok = 0
    sens_stats = {"sensitive_total": 0, "local_ok": 0, "ext_retry_ok": 0}

    if todo_items:
        write_checkpoint_header(ckpt_path, model_label)
        if cfg.api_mode == "external":
            if not cfg.external_api_base_url or not cfg.external_api_model:
                print("[ERR] external 模式需要配置 external_api_base_url 与 external_api_model。", file=sys.stderr)
                sys.exit(2)
            conc = max(1, min(32, int(cfg.external_api_concurrency or 4)))
            print(f"[ExternalAPI] 使用外部 API ({cfg.external_api_model}, 并发={conc})", flush=True)
            new_res, failed_reviews, run_stats = asyncio.run(
                run_batch_async(
                    cfg.external_api_base_url,
                    todo_items,
                    scan.primary_lang,
                    glossary,
                    cfg,
                    ckpt_path,
                    conc,
                    context_map=context_map,
                    is_external=True,
                    api_key=resolve_external_api_key(cfg),
                    model_name=cfg.external_api_model,
                    results_sink=done_map,
                    wave_snapshot_cb=_save_partial_snapshot,
                    prior_done=already_done,
                )
            )
            if new_res is not done_map:
                done_map.update(new_res)
            if failed_reviews:
                sens_rec, failed_reviews, sens_stats = handle_external_sensitive_failures(
                    failed_reviews,
                    scan.primary_lang,
                    glossary,
                    cfg,
                    ckpt_path=ckpt_path,
                    context_map=context_map,
                )
                done_map.update(sens_rec)
                run_stats["failed"] = len(failed_reviews)
        else:
            with LlamaServer(cfg) as srv:
                eff = srv.effective_parallel()
                conc = cfg.concurrency if cfg.concurrency > 0 else eff
                conc = min(conc, eff)
                vram_after = query_gpu_vram_mb()
                vram_msg = f", 实时显存={vram_after[1]-vram_after[0]}/{vram_after[1]} MiB" if vram_after else ""
                print(
                    f"[Server] llama-server 已就绪 (并发槽={eff}, "
                    f"{'上下文增强模式' if cfg.context_mode else f'短句微包={cfg.micro_batch_size}条'}{vram_msg})",
                    flush=True,
                )
                new_res, failed_reviews, run_stats = asyncio.run(
                    run_batch_async(
                        srv.base_url,
                        todo_items,
                        scan.primary_lang,
                        glossary,
                        cfg,
                        ckpt_path,
                        conc,
                        context_map=context_map,
                        results_sink=done_map,
                        server_mgr=srv,
                        active_ctx=srv.active_ctx,
                        wave_snapshot_cb=_save_partial_snapshot,
                        prior_done=already_done,
                    )
                )
                if new_res is not done_map:
                    done_map.update(new_res)

            if cfg.api_mode == "hybrid" and failed_reviews and cfg.external_api_base_url and cfg.external_api_model:
                refined, failed_reviews, ext_refined_ok = asyncio.run(
                    refine_failed_with_external_api(
                        failed_reviews,
                        scan.primary_lang,
                        glossary,
                        cfg,
                        ckpt_path=ckpt_path,
                        context_map=context_map,
                    )
                )
                done_map.update(refined)
                run_stats["failed"] = len(failed_reviews)

    changed = write_dict_json_streaming(
        out_path,
        keys,
        data,
        translate_set,
        done_map,
        glossary,
        backup_existing=True,
    )

    sample = sample_translated_pairs(keys, data, translate_set, done_map, glossary, k=60, seed=7)
    with open(sample_path, "w", encoding="utf-8") as f:
        for s, z in sample:
            f.write(f"SRC: {s}\nZH : {z}\n\n")

    with open(review_path, "w", encoding="utf-8") as f:
        f.write(f"# 待复核 {len(failed_reviews)} 条\n\n")
        for s, z, reason in failed_reviews:
            f.write(f"[{reason}]\nSRC: {s}\nZH : {z}\n\n")

    elapsed = round(time.time() - t_all, 1)
    report = {
        "input": src_path,
        "output": out_path,
        "file_sha8": file_sig,
        "model": os.path.basename(cfg.model_abs_path),
        "primary_lang": scan.primary_lang,
        "total_entries": scan.total,
        "scan_counts": scan.counts,
        "lang_distribution": scan.lang_distribution,
        "exact_glossary_hits": exact_hits,
        "tm_reused_hits": tm_hits,
        "context_mode": cfg.context_mode,
        "api_mode": cfg.api_mode,
        "external_refined_ok": ext_refined_ok,
        "sensitive_local_ok": sens_stats["local_ok"],
        "sensitive_retry_ok": sens_stats["ext_retry_ok"],
        "translated_total": changed,
        "translated_this_run": run_stats["done"],
        "micro_batch_aligned": f"{run_stats['batch_aligned']}/{run_stats['batch_total']}",
        "retried_ok": run_stats["retried_ok"],
        "failed_or_fallback": run_stats["failed"],
        "completion_tokens": run_stats["tokens"],
        "elapsed_s": elapsed,
        "output_bytes": os.path.getsize(out_path),
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    patch_mode = args.patch_engine if args.patch_engine is not None else cfg.auto_build_patch
    patch_outputs: List[str] = []
    if args.game_dir:
        try:
            eng, msg = install_patch_to_game(out_path, args.game_dir, forced_engine="auto" if patch_mode in ("auto", "all", "none") else patch_mode)
            patch_outputs.append(msg)
        except Exception as e:
            print(f"[WARN] 自动安装补丁失败: {e}", flush=True)
    elif patch_mode and patch_mode != "none":
        try:
            patch_outputs = build_patches_for_output(out_path, engine=patch_mode)
        except Exception as e:
            print(f"[WARN] 自动生成补丁包失败: {e}", flush=True)

    print("=" * 64, flush=True)
    print(f"[DONE] 输出已保存: {out_path}", flush=True)
    print(f"       已翻译 {changed:,} 条 | 本次耗时 {elapsed:.1f}s | 异常/回退 {run_stats['failed']} 条", flush=True)
    for po in patch_outputs:
        print(f"       游戏补丁包: {po}", flush=True)
    print(f"       抽样对照: {sample_path}", flush=True)
    print(f"       复核清单: {review_path}", flush=True)
    print("=" * 64, flush=True)


if __name__ == "__main__":
    main()
