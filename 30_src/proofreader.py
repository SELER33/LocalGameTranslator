# -*- coding: utf-8 -*-
"""轻量化译文校对器与一键热更新模块。"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple

from .config import AppConfig, LOGS_DIR, OUTPUT_DIR, ROOT, load_config
from .detector import is_code_or_non_text, scan_entries
from .glossary import Glossary
from .patcher import install_patch_to_game, check_translation_match_and_completeness
from .quality import extract_placeholders, validate_translation

_REVIEW_BLOCK_RE = re.compile(r"^\[([^\]]+)\]\r?\nSRC:\s*(.*?)\r?\nZH\s*:\s*(.*?)(?=\r?\n\r?\n\[|\Z)", re.M | re.S)


@dataclass
class ProofreadEntry:
    index: int
    src: str
    tgt: str
    orig_tgt: str
    flags: List[str] = field(default_factory=list)
    reason: str = ""

    @property
    def is_modified(self) -> bool:
        return self.tgt != self.orig_tgt

    @property
    def badge(self) -> str:
        tags: List[str] = []
        if self.is_modified:
            tags.append("已改")
        if "placeholder" in self.flags:
            tags.append("占位符")
        if "failed_review" in self.flags:
            tags.append("待复核")
        if "length_anomaly" in self.flags:
            tags.append("长度异常")
        if "untranslated" in self.flags:
            tags.append("未翻")
        return "/".join(tags) if tags else "正常"


def load_review_reasons(review_path: str | None) -> Dict[str, str]:
    if not review_path or not os.path.isfile(review_path):
        return {}
    try:
        with open(review_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return {}
    out: Dict[str, str] = {}
    for m in _REVIEW_BLOCK_RE.finditer(raw):
        reason = m.group(1).strip()
        src = m.group(2)
        if src:
            out[src] = reason
    return out


def guess_review_path(json_path: str) -> str | None:
    if not json_path:
        return None
    base = os.path.basename(json_path)
    for suf in (".zh.json", ".json"):
        if base.lower().endswith(suf):
            base = base[: -len(suf)]
            break
    safe_stem = re.sub(r"[^\w\-]+", "_", base).strip("_")
    cand = os.path.join(LOGS_DIR, f"{safe_stem}_review.txt")
    return cand if os.path.isfile(cand) else None


def guess_report_path(json_path: str) -> str | None:
    if not json_path:
        return None
    base = os.path.basename(json_path)
    for suf in (".zh.json", ".json"):
        if base.lower().endswith(suf):
            base = base[: -len(suf)]
            break
    safe_stem = re.sub(r"[^\w\-]+", "_", base).strip("_")
    cand = os.path.join(LOGS_DIR, f"{safe_stem}_report.json")
    return cand if os.path.isfile(cand) else None


def detect_proofread_primary_lang(json_path: str | None, data: Dict[str, str]) -> str:
    rep = guess_report_path(json_path or "")
    if rep and os.path.isfile(rep):
        try:
            with open(rep, "r", encoding="utf-8", errors="replace") as f:
                obj = json.load(f)
            pl = str(obj.get("primary_lang") or "").strip().lower()
            if pl and pl != "auto":
                return pl
        except Exception:
            pass

    sample_keys = [
        k for k in data.keys()
        if isinstance(k, str) and not k.startswith("MTool_Meta_DO_NOT_REMOVE")
    ][:1500]
    if sample_keys:
        try:
            scan = scan_entries(sample_keys, forced_lang="auto", skip_secondary=True)
            if scan.primary_lang:
                return scan.primary_lang
        except Exception:
            pass
    return "en"


def auto_retranslate_entries(
    entries: List[ProofreadEntry],
    primary_lang: str = "en",
    cfg: AppConfig | None = None,
    glossary: Glossary | None = None,
    review_map: Dict[str, str] | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Tuple[int, int, List[str]]:
    if not entries:
        return 0, 0, []

    from .server import LlamaServer
    from .translator import (
        handle_external_sensitive_failures,
        refine_failed_with_external_api,
        resolve_external_api_key,
        run_batch_async,
        text_hash,
    )

    base_cfg = cfg or load_config()
    run_cfg = copy.copy(base_cfg)
    run_cfg.micro_batch_size = 1
    gl = glossary or Glossary.load(run_cfg.glossary_abs_path)

    seen: Dict[str, str] = {}
    todo_items: List[Tuple[str, str]] = []
    for e in entries:
        h = text_hash(e.src)
        if h not in seen:
            seen[h] = e.src
            todo_items.append((h, e.src))

    api_mode = (run_cfg.api_mode or "local").strip().lower()
    if api_mode not in ("local", "hybrid", "external"):
        api_mode = "local"

    def _pcb(done: int, total: int, _epm: float, _tps: float, _rem: int, line: str):
        if progress_cb:
            progress_cb(done, total, line)

    res_map: Dict[str, str] = {}
    failed_reviews: List[Tuple[str, str, str]] = []

    if api_mode == "external":
        if not (run_cfg.external_api_base_url or "").strip() or not (run_cfg.external_api_model or "").strip():
            raise ValueError("当前为外部 API 模式，请先在主界面「外部 API 设置」中填写 Base URL 与模型名称。")
        conc = max(1, min(int(run_cfg.external_api_concurrency or 4), len(todo_items), 8))
        if progress_cb:
            progress_cb(0, len(todo_items), f"正在调用外部 API ({run_cfg.external_api_model}) 自动翻译 {len(todo_items)} 条...")
        res_map, failed_reviews, _stats = asyncio.run(
            run_batch_async(
                run_cfg.external_api_base_url,
                todo_items,
                primary_lang,
                gl,
                run_cfg,
                None,
                conc,
                progress_cb=_pcb,
                log_cb=log_cb,
                cancel_event=cancel_event,
                is_external=True,
                api_key=resolve_external_api_key(run_cfg),
                model_name=run_cfg.external_api_model,
            )
        )
        if failed_reviews and not (cancel_event and cancel_event.is_set()):
            sens_rec, failed_reviews, _sens_stats = handle_external_sensitive_failures(
                failed_reviews,
                primary_lang,
                gl,
                run_cfg,
                log_cb=log_cb,
                cancel_event=cancel_event,
            )
            res_map.update(sens_rec)
    else:
        if not os.path.isfile(run_cfg.llama_server_exe) or not os.path.isfile(run_cfg.model_abs_path):
            raise FileNotFoundError(
                "未检测到本地翻译模型或加速引擎。\n"
                "请先在主界面点击「一键部署」完成模型部署，或在「外部 API 设置」中切换到外部 API 模式。"
            )
        if progress_cb:
            progress_cb(0, len(todo_items), f"正在启动本地模型引擎（准备翻译 {len(todo_items)} 条）...")
        with LlamaServer(run_cfg) as srv:
            if cancel_event and cancel_event.is_set():
                return 0, 0, []
            eff = srv.effective_parallel()
            conc = run_cfg.concurrency if run_cfg.concurrency > 0 else eff
            conc = max(1, min(conc, eff, len(todo_items), 8))
            if progress_cb:
                progress_cb(0, len(todo_items), f"本地模型已就绪，正在自动翻译 {len(todo_items)} 条...")
            res_map, failed_reviews, _stats = asyncio.run(
                run_batch_async(
                    srv.base_url,
                    todo_items,
                    primary_lang,
                    gl,
                    run_cfg,
                    None,
                    conc,
                    progress_cb=_pcb,
                    log_cb=log_cb,
                    cancel_event=cancel_event,
                )
            )
        if api_mode == "hybrid" and failed_reviews and not (cancel_event and cancel_event.is_set()):
            refined, failed_reviews, _ref_ok = asyncio.run(
                refine_failed_with_external_api(
                    failed_reviews,
                    primary_lang,
                    gl,
                    run_cfg,
                    log_cb=log_cb,
                    cancel_event=cancel_event,
                )
            )
            res_map.update(refined)

    rmap = review_map if review_map is not None else {}
    failed_reason_by_src = {src: reason for src, _zh, reason in failed_reviews}
    ok_cnt = 0
    fail_cnt = 0
    errors: List[str] = []

    for ent in entries:
        h = text_hash(ent.src)
        if h not in res_map:
            continue
        ent.tgt = res_map[h]
        v_ok, v_reason = validate_translation(ent.src, ent.tgt, primary_lang=primary_lang)
        if v_ok and ent.src not in failed_reason_by_src:
            rmap.pop(ent.src, None)
            ok_cnt += 1
        else:
            fail_cnt += 1
            err_reason = failed_reason_by_src.get(ent.src) or v_reason
            errors.append(f"{ent.src[:36]} -> {err_reason}")
        _recompute_flags(ent, primary_lang, rmap)

    return ok_cnt, fail_cnt, errors


def _recompute_flags(entry: ProofreadEntry, primary_lang: str, review_map: Dict[str, str]):
    flags: List[str] = []
    reasons: List[str] = []

    src = entry.src
    tgt = entry.tgt
    if src in review_map:
        flags.append("failed_review")
        reasons.append(f"review:{review_map[src]}")

    src_phs = extract_placeholders(src)
    if src_phs:
        tgt_phs = extract_placeholders(tgt)
        for ph, cnt in src_phs.items():
            if tgt_phs.get(ph, 0) < cnt:
                flags.append("placeholder")
                reasons.append(f"missing_placeholder:{ph}")
                break

    s_len = len(src.strip())
    t_len = len(tgt.strip())
    if t_len > max(s_len * 3 + 40, 100) or (s_len >= 35 and t_len < max(4, int(s_len * 0.14))):
        flags.append("length_anomaly")
        reasons.append(f"len:{s_len}->{t_len}")

    ok, v_reason = validate_translation(src, tgt, primary_lang=primary_lang)
    if not ok:
        if v_reason.startswith("missing_placeholder"):
            if "placeholder" not in flags:
                flags.append("placeholder")
        elif v_reason in ("too_long", "truncated"):
            if "length_anomaly" not in flags:
                flags.append("length_anomaly")
        elif v_reason in ("no_cjk", "untranslated_kana", "empty"):
            flags.append("untranslated")
        else:
            if "failed_review" not in flags:
                flags.append("failed_review")
        if v_reason not in reasons:
            reasons.append(v_reason)
    elif tgt == src and s_len >= 6:
        flags.append("untranslated")
        reasons.append("unchanged")

    entry.flags = flags
    entry.reason = "; ".join(reasons)


def analyze_translations(
    data: Dict[str, str],
    primary_lang: str = "en",
    review_map: Dict[str, str] | None = None,
) -> List[ProofreadEntry]:
    rmap = review_map or {}
    entries: List[ProofreadEntry] = []
    idx = 0
    for k, v in data.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        if k.startswith("MTool_Meta_DO_NOT_REMOVE") or is_code_or_non_text(k):
            continue
        idx += 1
        ent = ProofreadEntry(index=idx, src=k, tgt=v, orig_tgt=v)
        _recompute_flags(ent, primary_lang, rmap)
        entries.append(ent)
    return entries


def filter_entries(
    entries: List[ProofreadEntry],
    mode: str = "issues",
    keyword: str = "",
) -> List[ProofreadEntry]:
    kw = (keyword or "").strip().lower()
    out: List[ProofreadEntry] = []
    for e in entries:
        if mode == "issues" and not e.flags:
            continue
        elif mode == "placeholder" and "placeholder" not in e.flags:
            continue
        elif mode == "failed" and "failed_review" not in e.flags:
            continue
        elif mode == "length" and "length_anomaly" not in e.flags:
            continue
        elif mode == "untranslated" and "untranslated" not in e.flags:
            continue
        elif mode == "modified" and not e.is_modified:
            continue
        if kw and (kw not in e.src.lower() and kw not in e.tgt.lower()):
            continue
        out.append(e)
    return out


def save_and_hot_patch(
    json_path: str,
    data: Dict[str, str],
    game_dir: str | None = None,
) -> Tuple[str, str | None]:
    abs_json = os.path.abspath(json_path)
    tmp = abs_json + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, abs_json)

    patch_msg: str | None = None
    if game_dir and os.path.isdir(game_dir):
        _eng, patch_msg = install_patch_to_game(abs_json, game_dir, forced_engine="auto")
    return abs_json, patch_msg


def open_proofreader_window(
    parent,
    initial_json: str | None = None,
    initial_game_dir: str | None = None,
    log_cb: Callable[[str], None] | None = None,
    guards=None,
):
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext, ttk
    from .ui_theme import style_dark_text, style_dark_toplevel

    win = tk.Toplevel(parent)
    win.title("译文校对器与一键热更新 — LocalGameTranslator")
    win.geometry("1080x760")
    win.minsize(960, 680)
    win.transient(parent)
    style_dark_toplevel(win)

    win.grab_set()
    import hashlib
    def fingerprint(p):
        with open(p,"rb") as f:
            return hashlib.sha256(f.read()).digest()

    PAGE_SIZE = 500
    state = {
        "json_path": "",
        "raw_data": {},
        "review_map": {},
        "all_entries": [],
        "filtered": [],
        "page": 0,
        "selected": None,
        "primary_lang": "en",
        "auto_busy": False,
        "cancel_event": threading.Event(),
    }

    main = ttk.Frame(win, padding=10)
    main.pack(fill=tk.BOTH, expand=True)

    top1 = ttk.Frame(main)
    top1.pack(fill=tk.X, pady=(0, 6))
    ttk.Label(top1, text="译文 JSON:").pack(side=tk.LEFT)
    json_var = tk.StringVar(value=initial_json or "")
    ttk.Entry(top1, textvariable=json_var,state="readonly").pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

    def _browse_json():
        if state["auto_busy"]:
            return
        p = filedialog.askopenfilename(
            parent=win,
            title="选择已翻译 .zh.json 文件",
            initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if p:

            _load_file(p)

    btn_open_json = ttk.Button(top1, text="打开文件...", command=_browse_json)
    btn_open_json.pack(side=tk.LEFT, padx=(0, 6))
    btn_reload_json = ttk.Button(top1, text="重新加载", command=lambda: _load_file(json_var.get().strip()))
    btn_reload_json.pack(side=tk.LEFT)

    top2 = ttk.Frame(main)
    top2.pack(fill=tk.X, pady=(0, 6))
    ttk.Label(top2, text="热更新目录:").pack(side=tk.LEFT)
    game_var = tk.StringVar(value=initial_game_dir or "")
    ttk.Entry(top2, textvariable=game_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

    def _browse_game():
        d = filedialog.askdirectory(parent=win, title="选择要热更新补丁的游戏根目录")
        if d:
            game_var.set(d)

    ttk.Button(top2, text="选择游戏目录...", command=_browse_game).pack(side=tk.LEFT)

    flt = ttk.Frame(main)
    flt.pack(fill=tk.X, pady=(0, 6))
    ttk.Label(flt, text="筛选:").pack(side=tk.LEFT)
    mode_labels = [
        ("全部异常/警告", "issues"),
        ("占位符警告", "placeholder"),
        ("重试失败/待复核", "failed"),
        ("译文长度异常", "length"),
        ("疑似未翻译", "untranslated"),
        ("本次已修改", "modified"),
        ("全部条目", "all"),
    ]
    label_to_mode = {lbl: m for lbl, m in mode_labels}
    mode_var = tk.StringVar(value="全部异常/警告")
    mode_cb = ttk.Combobox(flt, textvariable=mode_var, values=[lbl for lbl, _ in mode_labels], width=14, state="readonly")
    mode_cb.pack(side=tk.LEFT, padx=(4, 8))

    ttk.Label(flt, text="源语言:").pack(side=tk.LEFT)
    lang_choices = [
        ("英语 (en)", "en"),
        ("日语 (ja)", "ja"),
        ("韩语 (ko)", "ko"),
        ("俄语 (ru)", "ru"),
        ("法语 (fr)", "fr"),
        ("德语 (de)", "de"),
        ("西语 (es)", "es"),
    ]
    lang_lbl_to_code = {lbl: c for lbl, c in lang_choices}
    lang_code_to_lbl = {c: lbl for lbl, c in lang_choices}
    lang_var = tk.StringVar(value="英语 (en)")
    lang_cb = ttk.Combobox(flt, textvariable=lang_var, values=[lbl for lbl, _ in lang_choices], width=10, state="readonly")
    lang_cb.pack(side=tk.LEFT, padx=(4, 8))

    ttk.Label(flt, text="关键字:").pack(side=tk.LEFT)
    kw_var = tk.StringVar(value="")
    kw_entry = ttk.Entry(flt, textvariable=kw_var, width=20)
    kw_entry.pack(side=tk.LEFT, padx=(4, 6))

    stats_var = tk.StringVar(value="请打开 50_output\\*.zh.json 开始校对")
    ttk.Label(flt, textvariable=stats_var).pack(side=tk.RIGHT)

    tbl_frame = ttk.Frame(main)
    tbl_frame.pack(fill=tk.BOTH, expand=True)
    cols = ("idx", "badge", "src", "tgt")
    tree = ttk.Treeview(tbl_frame, columns=cols, show="headings", selectmode="browse", height=13)
    tree.heading("idx", text="#")
    tree.heading("badge", text="标记")
    tree.heading("src", text="原文 (SRC)")
    tree.heading("tgt", text="译文 (ZH)")
    tree.column("idx", width=55, anchor=tk.E, stretch=False)
    tree.column("badge", width=110, anchor=tk.CENTER, stretch=False)
    tree.column("src", width=410, anchor=tk.W)
    tree.column("tgt", width=410, anchor=tk.W)

    vsb = ttk.Scrollbar(tbl_frame, orient=tk.VERTICAL, command=tree.yview)
    tree.configure(yscrollcommand=vsb.set)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    vsb.pack(side=tk.RIGHT, fill=tk.Y)

    pg_bar = ttk.Frame(main)
    pg_bar.pack(fill=tk.X, pady=(4, 6))
    page_lbl_var = tk.StringVar(value="第 0 / 0 页")
    ttk.Button(pg_bar, text="上一页", command=lambda: _goto_page(state["page"] - 1)).pack(side=tk.LEFT, padx=(0, 4))
    ttk.Button(pg_bar, text="下一页", command=lambda: _goto_page(state["page"] + 1)).pack(side=tk.LEFT, padx=(0, 10))
    ttk.Label(pg_bar, textvariable=page_lbl_var).pack(side=tk.LEFT)
    reason_var = tk.StringVar(value="")
    ttk.Label(pg_bar, textvariable=reason_var, style="Warn.TLabel").pack(side=tk.RIGHT)

    ed = ttk.LabelFrame(main, text=" 当前条目编辑（Ctrl+Enter 应用修改） ", padding=8)
    ed.pack(fill=tk.X)

    ed_grid = ttk.Frame(ed)
    ed_grid.pack(fill=tk.X)
    left_ed = ttk.Frame(ed_grid)
    left_ed.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
    ttk.Label(left_ed, text="原文 (只读):").pack(anchor=tk.W)
    src_box = scrolledtext.ScrolledText(left_ed, height=4, wrap=tk.WORD, font=("Microsoft YaHei UI", 9))
    style_dark_text(src_box, readonly=True)
    src_box.pack(fill=tk.BOTH, expand=True)
    src_box.configure(state=tk.DISABLED)

    right_ed = ttk.Frame(ed_grid)
    right_ed.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    ttk.Label(right_ed, text="译文 (可编辑):").pack(anchor=tk.W)
    tgt_box = scrolledtext.ScrolledText(right_ed, undo=True, maxundo=100, height=4, wrap=tk.WORD, font=("Microsoft YaHei UI", 9))
    style_dark_text(tgt_box, readonly=False)
    tgt_box.pack(fill=tk.BOTH, expand=True)

    btn_bar = ttk.Frame(ed)
    btn_bar.pack(fill=tk.X, pady=(8, 0))
    btn_bar2 = ttk.Frame(ed)
    btn_bar2.pack(fill=tk.X, pady=(6, 0))
    auto_status_var = tk.StringVar(value="提示：可点击上方「自动翻译当前条 / 自动翻译全部异常条」调用本地模型或外部 API 补译，完成后点击右侧热更新生效。")

    def _one_line(s: str) -> str:
        return s.replace("\r\n", " ⏎ ").replace("\n", " ⏎ ")[:160]

    def _update_stats():
        all_e = state["all_entries"]
        n_issue = sum(1 for e in all_e if e.flags)
        n_mod = sum(1 for e in all_e if e.is_modified)
        stats_var.set(f"总计 {len(all_e):,} | 异常 {n_issue:,} | 筛选命中 {len(state['filtered']):,} | 已改 {n_mod:,}")

    def commit():
        if state["selected"] and not state["auto_busy"] and tgt_box.get("1.0","end-1c") != state["selected"][1].tgt:
            _apply_edit()

    def discard():
        commit()
        n = sum(e.is_modified for e in state["all_entries"])
        return not n or messagebox.askyesno("未保存修改", f"放弃 {n} 条修改？", default="no", parent=win)

    def detach():
        commit()
        state["selected"] = None
        tgt_box.delete("1.0",tk.END)
        src_box.configure(state=tk.NORMAL)
        src_box.delete("1.0",tk.END)
        src_box.configure(state=tk.DISABLED)
        reason_var.set("请选择一条译文")

    def _render_page():
        tree.delete(*tree.get_children())
        flt_list = state["filtered"]
        total_pages = max(1, (len(flt_list) + PAGE_SIZE - 1) // PAGE_SIZE)
        state["page"] = max(0, min(state["page"], total_pages - 1))
        start = state["page"] * PAGE_SIZE
        chunk = flt_list[start : start + PAGE_SIZE]
        for i, ent in enumerate(chunk):
            tree.insert("", tk.END, iid=str(start + i), values=(ent.index, ent.badge, _one_line(ent.src), _one_line(ent.tgt)))
        page_lbl_var.set(f"第 {state['page'] + 1} / {total_pages} 页（每页 {PAGE_SIZE} 条）")
        _update_stats()

    def _goto_page(p: int):
        if state["auto_busy"]:
            return
        detach()
        state["page"] = p
        _render_page()

    def _apply_filter(*_args):
        if state["auto_busy"]:
            return
        detach()
        mode = label_to_mode.get(mode_var.get(), "issues")
        state["filtered"] = filter_entries(state["all_entries"], mode=mode, keyword=kw_var.get())
        state["page"] = 0
        _render_page()

    def _on_lang_changed(*_args):
        if state["auto_busy"]:
            return
        detach()
        code = lang_lbl_to_code.get(lang_var.get(), "en")
        state["primary_lang"] = code
        for e in state["all_entries"]:
            _recompute_flags(e, code, state["review_map"])
        _apply_filter()

    def _on_select(_ev=None):
        if state["auto_busy"]:
            return
        commit()
        sel = tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(state["filtered"]):
            ent = state["filtered"][idx]
            state["selected"] = (idx, ent)
            src_box.configure(state=tk.NORMAL)
            src_box.delete("1.0", tk.END)
            src_box.insert("1.0", ent.src)
            src_box.configure(state=tk.DISABLED)
            tgt_box.delete("1.0", tk.END)
            tgt_box.insert("1.0", ent.tgt)
            tgt_box.edit_reset()
            reason_var.set(f"诊断: {ent.reason}" if ent.reason else "诊断: 校验通过")

    def _apply_edit(_ev=None):
        if state["auto_busy"]:
            return "break"
        sel = state["selected"]
        if not sel:
            return "break"
        flt_idx, ent = sel
        new_val = tgt_box.get("1.0", "end-1c")
        ent.tgt = new_val
        state["raw_data"][ent.src] = new_val
        _recompute_flags(ent, state["primary_lang"], state["review_map"])
        if tree.exists(str(flt_idx)):
            tree.item(str(flt_idx), values=(ent.index, ent.badge, _one_line(ent.src), _one_line(ent.tgt)))
        reason_var.set(f"已更新 | 诊断: {ent.reason or '校验通过'}")
        _update_stats()
        return "break"

    def _revert_edit():
        if state["auto_busy"]:
            return
        sel = state["selected"]
        if not sel:
            return
        flt_idx, ent = sel
        ent.tgt = ent.orig_tgt
        state["raw_data"][ent.src] = ent.orig_tgt
        _recompute_flags(ent, state["primary_lang"], state["review_map"])
        tgt_box.delete("1.0", tk.END)
        tgt_box.insert("1.0", ent.tgt)
        if tree.exists(str(flt_idx)):
            tree.item(str(flt_idx), values=(ent.index, ent.badge, _one_line(ent.src), _one_line(ent.tgt)))
        _update_stats()

    def _set_auto_busy(busy: bool):
        state["auto_busy"] = busy
        tgt_box.configure(state=tk.DISABLED if busy else tk.NORMAL)
        tree.configure(selectmode="none" if busy else "browse")
        st = tk.DISABLED if busy else tk.NORMAL
        for b in (
            btn_open_json,
            btn_reload_json,
            btn_apply_edit,
            btn_revert_edit,
            btn_auto_one,
            btn_auto_batch,
            btn_save_only,
            btn_save_hot,
        ):
            try:
                b.configure(state=st)
            except Exception:
                pass
        try:
            btn_auto_stop.configure(state=tk.NORMAL if busy else tk.DISABLED)
        except Exception:
            pass

    def _run_auto_translate(targets: List[ProofreadEntry], label: str, show_done_dialog: bool):
        if state["auto_busy"]:
            return
        commit()
        if len(targets) > 1:
            targets = [e for e in targets if not e.is_modified]
        elif targets and targets[0].is_modified and not messagebox.askyesno("已有修改", "覆盖这条手动修改？",parent=win,default="no"):
            return
        if not targets:
            messagebox.showinfo("提示", "没有可自动翻译的条目。", parent=win)
            return

        cfg_now = load_config()
        local_name = os.path.splitext(os.path.basename((cfg_now.model_path or "").strip()))[0] or "本地模型"
        mode_zh = {
            "external": f"外部 API ({cfg_now.external_api_model or '未配置'})",
            "hybrid": f"{local_name} + 外部 API 混合",
        }.get((cfg_now.api_mode or "local").lower(), f"本地模型 ({local_name})")

        if len(targets) > 30:
            if not messagebox.askyesno(
                "确认批量自动翻译",
                f"即将使用【{mode_zh}】自动翻译 {len(targets):,} 条文本（源语言: {state['primary_lang']}）。\n"
                "翻译期间可随时点击「停止翻译」中止，是否继续？",
                parent=win,
            ):
                return

        state["cancel_event"].clear()
        _set_auto_busy(True)
        auto_status_var.set(f"正在准备自动翻译（{label}，共 {len(targets)} 条，通道：{mode_zh}）...")

        def _safe_ui(fn):
            try:
                if win.winfo_exists():
                    win.after(0, fn)
            except Exception:
                pass

        def _worker():
            try:
                def _pcb(done: int, total: int, msg: str):
                    _safe_ui(lambda d=done, t=total, m=msg: auto_status_var.set(f"[{d}/{t}] {m}"))

                ok_cnt, fail_cnt, errs = auto_retranslate_entries(
                    targets,
                    primary_lang=state["primary_lang"],
                    cfg=cfg_now,
                    review_map=state["review_map"],
                    progress_cb=_pcb,
                    log_cb=log_cb,
                    cancel_event=state["cancel_event"],
                )

                def _finish_ok():
                    tgt_box.configure(state=tk.NORMAL)
                    for ent in targets:
                        state["raw_data"][ent.src] = ent.tgt
                    sel = state["selected"]
                    if sel is not None:
                        _flt_idx, sel_ent = sel
                        tgt_box.delete("1.0", tk.END)
                        tgt_box.insert("1.0", sel_ent.tgt)
                        reason_var.set(f"诊断: {sel_ent.reason}" if sel_ent.reason else "诊断: 校验通过")
                    _render_page()
                    cancelled = state["cancel_event"].is_set()
                    if cancelled:
                        summary = f"已手动停止：已完成 {ok_cnt} 条通过，{fail_cnt} 条仍异常。"
                    else:
                        summary = f"自动翻译完成：通过 {ok_cnt}/{len(targets)} 条" + (
                            f"，仍异常 {fail_cnt} 条" if fail_cnt else "（全部通过，请点击右侧「保存并热更新」生效）"
                        )
                    auto_status_var.set(summary)
                    if log_cb:
                        log_cb(f"[校对自动翻译] {summary}")
                    _set_auto_busy(False)
                    if show_done_dialog and not cancelled:
                        extra = ("\n\n未通过示例：\n" + "\n".join(errs[:5])) if errs else ""
                        messagebox.showinfo("自动翻译完成", summary + extra, parent=win)

                _safe_ui(_finish_ok)
            except Exception as exc:
                err_txt = str(exc)

                def _finish_err():
                    auto_status_var.set(f"自动翻译失败: {err_txt.splitlines()[0]}")
                    if log_cb:
                        log_cb(f"[校对自动翻译失败] {err_txt}")
                    _set_auto_busy(False)
                    messagebox.showerror("自动翻译失败", err_txt, parent=win)

                _safe_ui(_finish_err)

        threading.Thread(target=_worker, daemon=True).start()

    def _auto_translate_current():
        sel = state["selected"]
        if not sel:
            messagebox.showwarning("提示", "请先在上方表格中点击选中要翻译的条目。", parent=win)
            return
        _flt_idx, ent = sel
        _run_auto_translate([ent], label=f"第 #{ent.index} 条", show_done_dialog=False)

    def _auto_translate_batch():
        commit()
        flt_list = [entry for entry in state["filtered"] if not entry.is_modified]
        if not flt_list:
            messagebox.showinfo("提示", "没有可重译条目，已跳过修改过的译文。", parent=win)
            return
        flagged = [e for e in flt_list if e.flags]
        if flagged:
            _run_auto_translate(flagged, label=f"当前筛选异常 {len(flagged)} 条", show_done_dialog=True)
            return
        if messagebox.askyesno(
            "确认重译筛选条目",
            f"当前筛选视图中没有异常标记条目，是否对当前筛选出的全部 {len(flt_list):,} 条执行重新自动翻译？",
            parent=win,
        ):
            _run_auto_translate(list(flt_list), label=f"当前筛选 {len(flt_list)} 条", show_done_dialog=True)

    def _stop_auto_translate():
        state["cancel_event"].set()
        auto_status_var.set("正在安全停止自动翻译...")

    def _on_win_close():
        if state["auto_busy"]:
            state["cancel_event"].set()
            auto_status_var.set("正在停止，结束后请再次关闭")
            return False
        if not discard():
            return False
        if guards is not None:
            guards.remove(_on_win_close)
        win.destroy()
        return True

    if guards is not None:
        guards.append(_on_win_close)

    win.protocol("WM_DELETE_WINDOW", _on_win_close)

    def _save(hot_patch: bool):
        if state["auto_busy"]:
            return
        jp = state["json_path"]
        if not jp:
            messagebox.showwarning("提示", "请先打开一个译文 .zh.json 文件。", parent=win)
            return
        _apply_edit()
        gd = game_var.get().strip() if hot_patch else None
        if hot_patch and (not gd or not os.path.isdir(gd)):
            messagebox.showwarning("提示", "请先在上方选择有效的游戏根目录再执行热更新。", parent=win)
            return
        try:
            if fingerprint(jp) != state["fingerprint"]:
                raise RuntimeError("译文已被其他任务修改，请先核对文件。")
            if gd:
                check = check_translation_match_and_completeness(jp,gd)
                warning = "名称不一致或翻译未完成。\n" if check["name_mismatch"] or check["incomplete"] else ""
                if not messagebox.askyesno("确认热更新",f"{warning}{jp}\n→ {gd}\n确认保存并安装？",default="no",parent=win):
                    return
            saved_p, pmsg = save_and_hot_patch(jp, state["raw_data"], game_dir=gd)
            state["fingerprint"] = fingerprint(jp)
            for e in state["all_entries"]:
                e.orig_tgt = e.tgt
            _render_page()
            if pmsg:
                if log_cb:
                    log_cb(f"[校对热更新] {pmsg}")
                messagebox.showinfo("热更新完成", f"译文已保存到:\n{saved_p}\n\n并已热更新补丁:\n{pmsg}", parent=win)
            else:
                if log_cb:
                    log_cb(f"[校对保存] 已保存修改到 {saved_p}")
                auto_status_var.set(f"已保存 {os.path.basename(saved_p)}")
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=win)

    def _load_file(path: str):
        if state["auto_busy"]:
            return
        if not path or not os.path.isfile(path):
            return
        if not discard():
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("JSON 顶层必须是 {原文: 译文} 对象。")
            rev_p = guess_review_path(path)
            rmap = load_review_reasons(rev_p)
            state["fingerprint"] = fingerprint(path)
            json_var.set(path)
            pl = detect_proofread_primary_lang(path, raw)
            state["json_path"] = os.path.abspath(path)
            state["raw_data"] = raw
            state["review_map"] = rmap
            state["selected"] = None
            state["primary_lang"] = pl
            lang_var.set(lang_code_to_lbl.get(pl, "英语 (en)"))
            state["all_entries"] = analyze_translations(raw, primary_lang=pl, review_map=rmap)
            _apply_filter()
            if log_cb:
                log_cb(
                    f"[校对器] 已加载 {os.path.basename(path)}（主语言={pl}，{len(state['all_entries']):,} 条，待复核记录 {len(rmap)} 条）"
                )
        except Exception as e:
            messagebox.showerror("加载失败", str(e), parent=win)

    btn_apply_edit = ttk.Button(
        btn_bar, text="应用本条修改 (Ctrl+Enter)", style="Secondary.TButton", command=_apply_edit
    )
    btn_apply_edit.pack(side=tk.LEFT, padx=(0, 6))
    btn_revert_edit = ttk.Button(btn_bar, text="还原此条", command=_revert_edit)
    btn_revert_edit.pack(side=tk.LEFT, padx=(0, 12))
    btn_auto_one = ttk.Button(
        btn_bar, text="自动翻译当前条", style="Secondary.TButton", command=_auto_translate_current
    )
    btn_auto_one.pack(side=tk.LEFT, padx=(0, 6))
    btn_auto_batch = ttk.Button(
        btn_bar, text="重译筛选异常（跳过手改）", style="Secondary.TButton", command=_auto_translate_batch
    )
    btn_auto_batch.pack(side=tk.LEFT, padx=(0, 6))
    btn_auto_stop = ttk.Button(
        btn_bar, text="停止翻译", style="Danger.TButton", command=_stop_auto_translate, state=tk.DISABLED
    )
    btn_auto_stop.pack(side=tk.LEFT)

    ttk.Label(btn_bar2, textvariable=auto_status_var, style="Info.TLabel").pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
    btn_save_hot = ttk.Button(btn_bar2, text="保存并热更新到游戏目录", style="Primary.TButton", command=lambda: _save(True))
    btn_save_hot.pack(side=tk.RIGHT)
    btn_save_only = ttk.Button(btn_bar2, text="仅保存 JSON", style="Secondary.TButton", command=lambda: _save(False))
    btn_save_only.pack(side=tk.RIGHT, padx=(0, 6))
    ttk.Button(flt, text="筛选", command=_apply_filter).pack(side=tk.LEFT)

    mode_cb.bind("<<ComboboxSelected>>", _apply_filter)
    lang_cb.bind("<<ComboboxSelected>>", _on_lang_changed)
    kw_entry.bind("<Return>", _apply_filter)
    tree.bind("<<TreeviewSelect>>", _on_select)
    tgt_box.bind("<Control-Return>", _apply_edit)


    if json_var.get().strip() and os.path.isfile(json_var.get().strip()):
        _load_file(json_var.get().strip())
