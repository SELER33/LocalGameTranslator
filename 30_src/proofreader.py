# -*- coding: utf-8 -*-
"""轻量化译文校对器与一键热更新模块。

功能：
- 加载已翻译 .zh.json（兼容 MTool ManualTransFile.json）及对应 60_logs/*_review.txt；
- 自动检测并按「占位符警告 / 重试失败 / 译文长度异常 / 疑似未翻 / 关键字 / 本次已改」快速筛选；
- 界面内直接编辑译文并原子保存，支持一键热更新到已打补丁的游戏目录，无需重新翻译。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple

from .config import LOGS_DIR, OUTPUT_DIR, ROOT
from .detector import is_code_or_non_text
from .patcher import install_patch_to_game, pick_latest_translated_json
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
    """解析 60_logs/*_review.txt，返回 {原文: 失败原因} 映射。"""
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


def _recompute_flags(entry: ProofreadEntry, primary_lang: str, review_map: Dict[str, str]):
    flags: List[str] = []
    reasons: List[str] = []

    src = entry.src
    tgt = entry.tgt
    if src in review_map:
        flags.append("failed_review")
        reasons.append(f"review:{review_map[src]}")

    # 占位符校验
    src_phs = extract_placeholders(src)
    if src_phs:
        tgt_phs = extract_placeholders(tgt)
        for ph, cnt in src_phs.items():
            if tgt_phs.get(ph, 0) < cnt:
                flags.append("placeholder")
                reasons.append(f"missing_placeholder:{ph}")
                break

    # 长度比例异常检测（过长复读或极度截断）
    s_len = len(src.strip())
    t_len = len(tgt.strip())
    if t_len > max(s_len * 3 + 40, 100) or (s_len >= 35 and t_len < max(4, int(s_len * 0.14))):
        flags.append("length_anomaly")
        reasons.append(f"len:{s_len}->{t_len}")

    # 通用质量与未翻检测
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
    """扫描译文字典并生成带异常标记的校对列表（自动跳过元数据与代码键）。"""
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
    """按筛选类别与关键字（匹配原文或译文）过滤校对条目。"""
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
    """原子保存译文 JSON，并在提供有效游戏目录时一键热更新补丁。"""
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
):
    """打开轻量级译文校对与热更新窗口（支持大文件分页秒开）。"""
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext, ttk

    win = tk.Toplevel(parent)
    win.title("译文校对器与一键热更新 — LocalGameTranslator")
    win.geometry("1040x720")
    win.minsize(900, 620)
    win.transient(parent)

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
    }

    main = ttk.Frame(win, padding=10)
    main.pack(fill=tk.BOTH, expand=True)

    # 1) 顶部文件栏
    top1 = ttk.Frame(main)
    top1.pack(fill=tk.X, pady=(0, 6))
    ttk.Label(top1, text="译文 JSON:").pack(side=tk.LEFT)
    json_var = tk.StringVar(value=initial_json or "")
    ttk.Entry(top1, textvariable=json_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

    def _browse_json():
        p = filedialog.askopenfilename(
            parent=win,
            title="选择已翻译 .zh.json 文件",
            initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if p:
            json_var.set(p)
            _load_file(p)

    ttk.Button(top1, text="打开文件...", command=_browse_json).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(top1, text="重新加载", command=lambda: _load_file(json_var.get().strip())).pack(side=tk.LEFT)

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

    # 2) 筛选与统计栏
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
    mode_cb = ttk.Combobox(flt, textvariable=mode_var, values=[lbl for lbl, _ in mode_labels], width=15, state="readonly")
    mode_cb.pack(side=tk.LEFT, padx=(4, 10))

    ttk.Label(flt, text="关键字:").pack(side=tk.LEFT)
    kw_var = tk.StringVar(value="")
    kw_entry = ttk.Entry(flt, textvariable=kw_var, width=26)
    kw_entry.pack(side=tk.LEFT, padx=(4, 6))

    stats_var = tk.StringVar(value="请打开 50_output\\*.zh.json 开始校对")
    ttk.Label(flt, textvariable=stats_var).pack(side=tk.RIGHT)

    # 3) 中间分页表格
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

    # 分页栏
    pg_bar = ttk.Frame(main)
    pg_bar.pack(fill=tk.X, pady=(4, 6))
    page_lbl_var = tk.StringVar(value="第 0 / 0 页")
    ttk.Button(pg_bar, text="上一页", command=lambda: _goto_page(state["page"] - 1)).pack(side=tk.LEFT, padx=(0, 4))
    ttk.Button(pg_bar, text="下一页", command=lambda: _goto_page(state["page"] + 1)).pack(side=tk.LEFT, padx=(0, 10))
    ttk.Label(pg_bar, textvariable=page_lbl_var).pack(side=tk.LEFT)
    reason_var = tk.StringVar(value="")
    ttk.Label(pg_bar, textvariable=reason_var, foreground="#B06000").pack(side=tk.RIGHT)

    # 4) 底部编辑与热更新区
    ed = ttk.LabelFrame(main, text=" 当前条目编辑（Ctrl+Enter 应用修改） ", padding=8)
    ed.pack(fill=tk.X)

    ed_grid = ttk.Frame(ed)
    ed_grid.pack(fill=tk.X)
    left_ed = ttk.Frame(ed_grid)
    left_ed.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
    ttk.Label(left_ed, text="原文 (只读):").pack(anchor=tk.W)
    src_box = scrolledtext.ScrolledText(left_ed, height=4, wrap=tk.WORD, font=("Microsoft YaHei UI", 9), background="#F5F5F5")
    src_box.pack(fill=tk.BOTH, expand=True)
    src_box.configure(state=tk.DISABLED)

    right_ed = ttk.Frame(ed_grid)
    right_ed.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    ttk.Label(right_ed, text="译文 (可编辑):").pack(anchor=tk.W)
    tgt_box = scrolledtext.ScrolledText(right_ed, height=4, wrap=tk.WORD, font=("Microsoft YaHei UI", 9))
    tgt_box.pack(fill=tk.BOTH, expand=True)

    btn_bar = ttk.Frame(ed)
    btn_bar.pack(fill=tk.X, pady=(8, 0))

    def _one_line(s: str) -> str:
        return s.replace("\r\n", " ⏎ ").replace("\n", " ⏎ ")[:160]

    def _update_stats():
        all_e = state["all_entries"]
        n_issue = sum(1 for e in all_e if e.flags)
        n_mod = sum(1 for e in all_e if e.is_modified)
        stats_var.set(f"总计 {len(all_e):,} | 异常 {n_issue:,} | 筛选命中 {len(state['filtered']):,} | 已改 {n_mod:,}")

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
        state["page"] = p
        _render_page()

    def _apply_filter(*_args):
        mode = label_to_mode.get(mode_var.get(), "issues")
        state["filtered"] = filter_entries(state["all_entries"], mode=mode, keyword=kw_var.get())
        state["page"] = 0
        _render_page()

    def _on_select(_ev=None):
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
            reason_var.set(f"诊断: {ent.reason}" if ent.reason else "诊断: 校验通过")

    def _apply_edit(_ev=None):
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

    def _save(hot_patch: bool):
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
            saved_p, pmsg = save_and_hot_patch(jp, state["raw_data"], game_dir=gd)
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
                messagebox.showinfo("保存成功", f"已保存修改到:\n{saved_p}", parent=win)
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=win)

    def _load_file(path: str):
        if not path or not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("JSON 顶层必须是 {原文: 译文} 对象。")
            rev_p = guess_review_path(path)
            rmap = load_review_reasons(rev_p)
            state["json_path"] = os.path.abspath(path)
            state["raw_data"] = raw
            state["review_map"] = rmap
            state["selected"] = None
            state["all_entries"] = analyze_translations(raw, primary_lang="en", review_map=rmap)
            _apply_filter()
            if log_cb:
                log_cb(f"[校对器] 已加载 {os.path.basename(path)}（{len(state['all_entries']):,} 条，待复核记录 {len(rmap)} 条）")
        except Exception as e:
            messagebox.showerror("加载失败", str(e), parent=win)

    ttk.Button(btn_bar, text="应用本条修改 (Ctrl+Enter)", command=_apply_edit).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_bar, text="还原此条", command=_revert_edit).pack(side=tk.LEFT)
    ttk.Button(btn_bar, text="保存并热更新到游戏目录", style="Primary.TButton", command=lambda: _save(True)).pack(side=tk.RIGHT)
    ttk.Button(btn_bar, text="仅保存 JSON", command=lambda: _save(False)).pack(side=tk.RIGHT, padx=(0, 6))
    ttk.Button(flt, text="筛选", command=_apply_filter).pack(side=tk.LEFT)

    mode_cb.bind("<<ComboboxSelected>>", _apply_filter)
    kw_entry.bind("<Return>", _apply_filter)
    tree.bind("<<TreeviewSelect>>", _on_select)
    tgt_box.bind("<Control-Return>", _apply_edit)

    # 自动载入最新译文 JSON
    if not json_var.get().strip():
        try:
            json_var.set(pick_latest_translated_json())
        except Exception:
            pass
    if json_var.get().strip() and os.path.isfile(json_var.get().strip()):
        _load_file(json_var.get().strip())
