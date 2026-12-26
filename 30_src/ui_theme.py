# -*- coding: utf-8 -*-
"""现代深灰暗色主题与三原色权重按钮体系（纯 Python 标准库 ttk clam + Win10/11 原生暗色标题栏，零外部依赖）。

三原色按钮权重规范：
- 🔵 蓝（Primary.TButton）  ：主权重 — 高频核心主流程（部署、开始翻译、一键汉化、保存热更新、迁移、注入签名）
- 🟡 黄（Secondary.TButton）：次权重 — 重要分支与进阶能力（仅提取、安装补丁、校对、APK 入口、去码、API 配置、打包）
- 🔴 红（Danger.TButton）   ：高危/中止 — 停止、取消运行、卸载补丁、迁移/卸载入口、执行清理
- ⚪ 灰（TButton/Corner）   ：低权重辅助 — 浏览、说明书、筛选、翻页、导出、编辑术语表、打开目录、关闭
"""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import ttk

DARK_PALETTE = {
    # Surfaces（统一 #23252A 卡片/面板底色，确保嵌套 Frame 无拼块色差）
    "bg": "#1E1F22",
    "surface": "#23252A",
    "surface_alt": "#2E3138",
    "field": "#18191D",
    "field_disabled": "#202227",
    "log_bg": "#16181B",
    "border": "#3B3F48",
    "border_strong": "#4D525E",
    # Text & semantic indicators
    "fg": "#E6E8EC",
    "fg_title": "#F3F5F8",
    "fg_label": "#CFD5E0",
    "fg_muted": "#9BA3B0",
    "fg_readonly": "#D6DAE2",
    "fg_disabled": "#696E78",
    "ready": "#4ADE80",
    "warn": "#F5B73B",
    "info": "#60A5FA",
    "select_bg": "#264F78",
    "select_fg": "#FFFFFF",
    # 🔵 主权重（蓝）
    "primary_bg": "#2563EB",
    "primary_hover": "#3B82F6",
    "primary_pressed": "#1D4ED8",
    "primary_disabled_bg": "#2B3447",
    "primary_disabled_fg": "#6E788A",
    "primary_fg": "#FFFFFF",
    "primary_border": "#3B82F6",
    # 🟡 次权重（黄/琥珀金，深色文字保障高对比度）
    "secondary_bg": "#C68A12",
    "secondary_hover": "#DDA01E",
    "secondary_pressed": "#A6720C",
    "secondary_disabled_bg": "#3A3528",
    "secondary_disabled_fg": "#78705E",
    "secondary_fg": "#141518",
    "secondary_border": "#DDA01E",
    # 🔴 高危 / 中止权重（红）
    "danger_bg": "#B92B27",
    "danger_hover": "#D63B36",
    "danger_pressed": "#96201D",
    "danger_disabled_bg": "#3B282A",
    "danger_disabled_fg": "#7A6568",
    "danger_fg": "#FFFFFF",
    "danger_border": "#D63B36",
    # ⚪ 低权重辅助（中性深灰）
    "neutral_bg": "#34373E",
    "neutral_hover": "#434752",
    "neutral_pressed": "#2A2D33",
    "neutral_disabled_bg": "#26282D",
    "neutral_disabled_fg": "#696E78",
    "neutral_fg": "#DDE1E8",
    "neutral_border": "#4D525E",
}


def apply_dark_titlebar(win: tk.Misc) -> bool:
    """在 Windows 10/11 上通过 DwmSetWindowAttribute 开启原生暗色标题栏。"""
    if sys.platform != "win32":
        return False
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11/Win10 2004+ / 1809+)
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
            if res == 0:
                return True
    except Exception:
        pass
    return False


def style_dark_toplevel(win: tk.Toplevel) -> None:
    """统一为弹窗应用现代深灰背景与原生暗色标题栏。"""
    try:
        win.configure(bg=DARK_PALETTE["surface"])
    except Exception:
        pass
    apply_dark_titlebar(win)


def style_dark_text(widget: tk.Text, readonly: bool = False) -> None:
    """统一为 tk.Text / ScrolledText 应用暗色背景、选区、光标与描边。"""
    p = DARK_PALETTE
    widget.configure(
        background=p["log_bg"] if readonly else p["field"],
        foreground=p["fg_readonly"] if readonly else p["fg"],
        insertbackground=p["info"],
        selectbackground=p["select_bg"],
        selectforeground=p["select_fg"],
        relief=tk.FLAT,
        highlightthickness=1,
        highlightbackground=p["border"],
        highlightcolor=p["primary_hover"],
        borderwidth=0,
    )


def _configure_weighted_button(
    style: ttk.Style,
    name: str,
    bg: str,
    hover: str,
    pressed: str,
    disabled_bg: str,
    disabled_fg: str,
    fg: str,
    border: str,
    font: tuple,
    padding: tuple[int, int] = (10, 4),
) -> None:
    style.configure(
        name,
        font=font,
        background=bg,
        foreground=fg,
        bordercolor=border,
        lightcolor=border,
        darkcolor=border,
        focuscolor=border,
        relief="flat",
        borderwidth=1,
        padding=padding,
    )
    style.map(
        name,
        background=[
            ("disabled", disabled_bg),
            ("pressed", pressed),
            ("active", hover),
        ],
        foreground=[
            ("disabled", disabled_fg),
            ("pressed", fg),
            ("active", fg),
        ],
        bordercolor=[
            ("disabled", DARK_PALETTE["border"]),
            ("pressed", pressed),
            ("active", hover),
        ],
        lightcolor=[
            ("disabled", DARK_PALETTE["border"]),
            ("pressed", pressed),
            ("active", hover),
        ],
        darkcolor=[
            ("disabled", DARK_PALETTE["border"]),
            ("pressed", pressed),
            ("active", hover),
        ],
    )


def apply_dark_theme(root: tk.Tk) -> ttk.Style:
    """为整个应用配置现代深灰主题（ttk clam）与三原色权重按钮样式。"""
    p = DARK_PALETTE
    root.configure(bg=p["surface"])
    apply_dark_titlebar(root)

    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    default_font = ("Microsoft YaHei UI", 9)
    bold_font = ("Microsoft YaHei UI", 9, "bold")
    root.option_add("*Font", default_font)

    # 下拉框弹出 Listbox 属于非 ttk 控件，需通过 option_add 统一暗色
    root.option_add("*TCombobox*Listbox.background", p["field"])
    root.option_add("*TCombobox*Listbox.foreground", p["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["select_bg"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["select_fg"])
    root.option_add("*TCombobox*Listbox.relief", "flat")
    root.option_add("*TCombobox*Listbox.borderWidth", 1)

    style.configure(
        ".",
        background=p["surface"],
        foreground=p["fg"],
        troughcolor=p["log_bg"],
        bordercolor=p["border"],
        darkcolor=p["surface"],
        lightcolor=p["surface_alt"],
        focuscolor=p["primary_hover"],
        selectbackground=p["select_bg"],
        selectforeground=p["select_fg"],
        font=default_font,
    )

    # 容器与卡片（统一底色，避免嵌套 Frame 色块拼缝）
    style.configure("TFrame", background=p["surface"])
    style.configure(
        "TLabelframe",
        background=p["surface"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "TLabelframe.Label",
        background=p["surface"],
        foreground=p["fg_label"],
        font=bold_font,
    )

    # 文本标签
    style.configure("TLabel", background=p["surface"], foreground=p["fg"])
    style.configure("Title.TLabel", background=p["surface"], foreground=p["fg_title"], font=("Microsoft YaHei UI", 13, "bold"))
    style.configure("Sub.TLabel", background=p["surface"], foreground=p["fg_muted"], font=("Microsoft YaHei UI", 8))
    style.configure("Ready.TLabel", background=p["surface"], foreground=p["ready"], font=bold_font)
    style.configure("Warn.TLabel", background=p["surface"], foreground=p["warn"], font=bold_font)
    style.configure("Info.TLabel", background=p["surface"], foreground=p["info"], font=default_font)

    # 三原色权重按钮体系：蓝（主）/ 黄（次）/ 红（高危中止）/ 灰（辅助）
    _configure_weighted_button(
        style,
        "TButton",
        bg=p["neutral_bg"],
        hover=p["neutral_hover"],
        pressed=p["neutral_pressed"],
        disabled_bg=p["neutral_disabled_bg"],
        disabled_fg=p["neutral_disabled_fg"],
        fg=p["neutral_fg"],
        border=p["neutral_border"],
        font=default_font,
    )
    _configure_weighted_button(
        style,
        "Corner.TButton",
        bg=p["neutral_bg"],
        hover=p["neutral_hover"],
        pressed=p["neutral_pressed"],
        disabled_bg=p["neutral_disabled_bg"],
        disabled_fg=p["neutral_disabled_fg"],
        fg=p["neutral_fg"],
        border=p["neutral_border"],
        font=default_font,
    )
    _configure_weighted_button(
        style,
        "Primary.TButton",
        bg=p["primary_bg"],
        hover=p["primary_hover"],
        pressed=p["primary_pressed"],
        disabled_bg=p["primary_disabled_bg"],
        disabled_fg=p["primary_disabled_fg"],
        fg=p["primary_fg"],
        border=p["primary_border"],
        font=bold_font,
    )
    _configure_weighted_button(
        style,
        "Secondary.TButton",
        bg=p["secondary_bg"],
        hover=p["secondary_hover"],
        pressed=p["secondary_pressed"],
        disabled_bg=p["secondary_disabled_bg"],
        disabled_fg=p["secondary_disabled_fg"],
        fg=p["secondary_fg"],
        border=p["secondary_border"],
        font=bold_font,
    )
    _configure_weighted_button(
        style,
        "Danger.TButton",
        bg=p["danger_bg"],
        hover=p["danger_hover"],
        pressed=p["danger_pressed"],
        disabled_bg=p["danger_disabled_bg"],
        disabled_fg=p["danger_disabled_fg"],
        fg=p["danger_fg"],
        border=p["danger_border"],
        font=bold_font,
    )

    # 输入框
    style.configure(
        "TEntry",
        fieldbackground=p["field"],
        foreground=p["fg"],
        insertcolor=p["info"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        padding=(6, 3),
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", p["field_disabled"]), ("readonly", p["log_bg"])],
        foreground=[("disabled", p["fg_disabled"]), ("readonly", p["fg_readonly"])],
        bordercolor=[("focus", p["primary_hover"]), ("disabled", p["border"])],
        lightcolor=[("focus", p["primary_hover"])],
        darkcolor=[("focus", p["primary_hover"])],
    )

    # 下拉框
    style.configure(
        "TCombobox",
        fieldbackground=p["field"],
        background=p["neutral_bg"],
        foreground=p["fg"],
        arrowcolor=p["fg_label"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        selectbackground=p["select_bg"],
        selectforeground=p["select_fg"],
        padding=(5, 3),
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("disabled", p["field_disabled"]),
            ("readonly", p["field"]),
        ],
        foreground=[
            ("disabled", p["fg_disabled"]),
            ("readonly", p["fg"]),
        ],
        background=[
            ("disabled", p["neutral_disabled_bg"]),
            ("active", p["neutral_hover"]),
            ("readonly", p["neutral_bg"]),
        ],
        arrowcolor=[("disabled", p["fg_disabled"])],
        bordercolor=[("focus", p["primary_hover"]), ("disabled", p["border"])],
    )

    # 复选框与单选框
    for cb_style in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            cb_style,
            background=p["surface"],
            foreground=p["fg"],
            indicatorcolor=p["field"],
            indicatorrelief="flat",
            focuscolor=p["surface"],
        )
        style.map(
            cb_style,
            background=[("active", p["surface"]), ("disabled", p["surface"])],
            foreground=[("disabled", p["fg_disabled"])],
            indicatorcolor=[
                ("selected", p["primary_hover"]),
                ("active", p["surface_alt"]),
                ("disabled", p["field_disabled"]),
            ],
        )

    # 进度条
    style.configure(
        "TProgressbar",
        troughcolor=p["log_bg"],
        background=p["primary_hover"],
        bordercolor=p["border"],
        lightcolor=p["primary_hover"],
        darkcolor=p["primary_bg"],
    )

    # 滚动条
    for sb in ("TScrollbar", "Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(
            sb,
            troughcolor=p["field"],
            background=p["border_strong"],
            arrowcolor=p["fg_label"],
            bordercolor=p["surface"],
            lightcolor=p["border_strong"],
            darkcolor=p["border"],
            relief="flat",
        )
        style.map(
            sb,
            background=[("active", "#5E6573"), ("pressed", "#6B7280")],
        )

    # 校对表格 Treeview
    style.configure(
        "Treeview",
        background=p["field"],
        fieldbackground=p["field"],
        foreground=p["fg"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        rowheight=24,
    )
    style.map(
        "Treeview",
        background=[("selected", p["select_bg"])],
        foreground=[("selected", p["select_fg"])],
    )
    style.configure(
        "Treeview.Heading",
        background=p["surface_alt"],
        foreground=p["fg"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        relief="flat",
        font=bold_font,
    )
    style.map(
        "Treeview.Heading",
        background=[("active", "#3A3E48")],
    )

    return style
