# -*- coding: utf-8 -*-
"""统一配置加载，所有路径均严格限定在程序所在根目录内（兼容源码运行与 Nuitka 单文件 exe）。"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, Dict


def _detect_root() -> str:
    onefile_bin = os.environ.get("NUITKA_ONEFILE_BINARY")
    if onefile_bin:
        return os.path.dirname(os.path.abspath(onefile_bin))
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return os.path.dirname(os.path.abspath(sys.argv[0]))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ROOT = _detect_root()
INPUT_DIR = os.path.join(ROOT, "00_input")
MODEL_DIR = os.path.join(ROOT, "10_model")
LLAMA_DIR = os.path.join(ROOT, "20_env", "llama")
WORK_DIR = os.path.join(ROOT, "40_work")
OUTPUT_DIR = os.path.join(ROOT, "50_output")
LOGS_DIR = os.path.join(ROOT, "60_logs")
DEFAULT_CONFIG_PATH = os.path.join(ROOT, "config.json")

DEFAULT_EXTERNAL_SYSTEM_PROMPT = (
    "你是专业的虚构电子游戏文本本地化直译专家。"
    "请将用户提供的原文忠实直译为目标语言，严格保留原意、语气与人物口吻，不得篡改、删减或自行柔化措辞；"
    "严禁改动任何代码占位符、变量标签（如 \\N[1]、%s、{name}、[tag]、<color=...>）与换行结构；"
    "仅直接输出译文本身，不要输出任何前言、注释、免责声明或多余解释。"
)


@dataclass
class AppConfig:
    model_path: str = "10_model/Hy-MT3-1.8B-Q8_0.gguf"
    backend: str = "auto"
    source_lang: str = "auto"
    target_lang: str = "zh"
    skip_secondary_languages: bool = True

    auto_vram: bool = True
    vram_reserve_mb: int = 950
    parallel_slots: int = 32
    min_parallel_slots: int = 8
    max_parallel_slots: int = 96
    concurrency: int = 0
    ctx_per_slot: int = 512
    ctx_size: int = 16384
    batch_size: int = 8192
    ubatch_size: int = 2048
    gpu_layers: int = 99
    flash_attn: str = "on"
    cache_type_k: str = "q8_0"
    cache_type_v: str = "q8_0"
    disable_server_log: bool = True

    temperature: float = 0.0
    top_p: float = 1.0
    top_k: int = 1
    repeat_penalty: float = 1.05
    retry_temperature: float = 0.25
    retry_top_p: float = 0.8
    retry_top_k: int = 20
    retry_repeat_penalty: float = 1.12

    micro_batch_size: int = 6
    micro_batch_max_chars: int = 80

    context_mode: bool = False
    context_window_size: int = 2

    reuse_memory_path: str = ""

    api_mode: str = "local"
    external_api_base_url: str = ""
    external_api_key: str = ""
    external_api_model: str = ""
    external_api_concurrency: int = 4
    external_api_timeout: float = 60.0
    external_api_system_prompt: str = DEFAULT_EXTERNAL_SYSTEM_PROMPT
    external_sensitive_local_fallback: bool = True
    external_sensitive_retry_attempts: int = 3

    min_max_tokens: int = 96
    cap_max_tokens: int = 768
    glossary_path: str = "glossary.json"
    auto_build_patch: str = "auto"
    checkpoint_flush_every: int = 100
    wave_size: int = 10000
    snapshot_every: int = 10000
    kv_budget_ratio: float = 0.90
    vram_watchdog_min_free_mb: int = 384
    ocr_route: str = "model"
    ocr_model_key: str = "PaddleOCR-VL-1.6"
    ocr_win_lang: str = "ja-JP"
    ocr_inpaint_mode: str = "lama"
    ocr_merge_lines: bool = True
    server_host: str = "127.0.0.1"
    server_port: int = 0
    extra: Dict[str, Any] = field(default_factory=dict)

    def resolve(self, rel_or_abs: str) -> str:
        if os.path.isabs(rel_or_abs):
            return rel_or_abs
        return os.path.normpath(os.path.join(ROOT, rel_or_abs))

    @property
    def model_abs_path(self) -> str:
        return self.resolve(self.model_path)

    @property
    def glossary_abs_path(self) -> str:
        return self.resolve(self.glossary_path)

    @property
    def llama_server_exe(self) -> str:
        return os.path.join(LLAMA_DIR, "llama-server.exe")


def load_config(path: str | None = None) -> AppConfig:
    cfg_path = path or DEFAULT_CONFIG_PATH
    cfg = AppConfig()
    if os.path.isfile(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for k, v in raw.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
            else:
                cfg.extra[k] = v
    return cfg


def save_config(cfg: AppConfig, path: str | None = None):
    cfg_path = path or DEFAULT_CONFIG_PATH
    d = asdict(cfg)
    extra = d.pop("extra", {}) or {}
    d.update(extra)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
