# -*- coding: utf-8 -*-
"""现代深灰暗色主题 + 红警2苏联阵营低饱和度三原色权重按钮体系（纯 Python 标准库 ttk clam + Win10/11 原生暗色标题栏，零外部依赖）。

低饱和度三原色按钮权重规范（参考《红色警戒2》苏联阵营冷钢/旧铜/铁锈红军工配色）：
- 🔵 苏联冷钢蓝（Primary.TButton）  ：主权重 — 高频核心主流程（部署、开始翻译、一键汉化、保存热更新、迁移、注入签名）
- 🟡 苏联旧铜黄（Secondary.TButton）：次权重 — 重要分支与进阶能力（仅提取、安装补丁、校对、APK 入口、去码、API 配置、打包）
- 🔴 苏联暗铁红（Danger.TButton）   ：高危/中止 — 停止、取消运行、卸载补丁、迁移/卸载入口、执行清理
- ⚪ 战地枪铁灰（TButton/Corner）   ：低权重辅助 — 浏览、说明书、筛选、翻页、导出、编辑术语表、打开目录、关闭
"""
from __future__ import annotations

import ctypes
import math
import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

DARK_PALETTE = {
    # Surfaces（统一 #1C242F 卡片/面板底色，确保嵌套 Frame 无拼块色差）
    "bg": "#1E1F22",
    "surface": "#1C242F",
    "surface_alt": "#2E3138",
    "field": "#101722",
    "field_disabled": "#202227",
    "log_bg": "#111821",
    "border": "#384658",
    "border_strong": "#4D525E",
    # Text & semantic indicators（低饱和度军工协调色）
    "fg": "#E6E8EC",
    "fg_title": "#F0F2F5",
    "fg_label": "#CFD5E0",
    "fg_muted": "#A9B8CA",
    "fg_readonly": "#D6DAE2",
    "fg_disabled": "#696E78",
    "ready": "#64A87B",
    "warn": "#CFA44A",
    "info": "#7BA3C7",
    "select_bg": "#354E6B",
    "select_fg": "#FFFFFF",
    "focus_ring": "#567B9F",
    # 🔵 主权重（低饱和度苏联冷钢蓝 / 磁暴钢蓝）
    "primary_bg": "#3968A0",
    "primary_hover": "#487DBB",
    "primary_pressed": "#284F80",
    "primary_disabled_bg": "#2A313A",
    "primary_disabled_fg": "#6D7682",
    "primary_fg": "#EDF1F5",
    "primary_border": "#567B9F",
    # 🟡 次权重（低饱和度苏联旧铜金 / 战地暗赭黄）
    "secondary_bg": "#344A62",
    "secondary_hover": "#405D7C",
    "secondary_pressed": "#263A51",
    "secondary_disabled_bg": "#353127",
    "secondary_disabled_fg": "#78705F",
    "secondary_fg": "#EDF5FF",
    "secondary_border": "#526D8C",
    # 🔴 高危 / 中止权重（低饱和度苏联暗铁红 / 铁锈军红）
    "danger_bg": "#8A3333",
    "danger_hover": "#A13E3E",
    "danger_pressed": "#6E2727",
    "danger_disabled_bg": "#38292A",
    "danger_disabled_fg": "#7B6668",
    "danger_fg": "#F5ECEC",
    "danger_border": "#B05050",
    # ⚪ 低权重辅助（战地枪铁灰）
    "neutral_bg": "#293544",
    "neutral_hover": "#3C4E63",
    "neutral_pressed": "#27292E",
    "neutral_disabled_bg": "#26282D",
    "neutral_disabled_fg": "#696E78",
    "neutral_fg": "#D8DCE2",
    "neutral_border": "#4A4E57",
}


def _hex_to_rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _blend_hex(bg_hex: str, fg_hex: str, alpha: float) -> str:
    """将 fg_hex 按 alpha∈[0,1] 抗锯齿混合到 bg_hex 上，避免低分辨率透明锯齿。"""
    a = max(0.0, min(1.0, alpha))
    br, bg, bb = _hex_to_rgb(bg_hex)
    fr, fg, fb = _hex_to_rgb(fg_hex)
    r = int(round(br + (fr - br) * a))
    g = int(round(bg + (fg - bg) * a))
    b = int(round(bb + (fb - bb) * a))
    return f"#{r:02x}{g:02x}{b:02x}"


def _dist_to_segment(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq == 0.0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _build_checkbox_image(root: tk.Tk, size: int, checked: bool, disabled: bool = False) -> tk.PhotoImage:
    """纯 Python 绘制与当前中文字高匹配的高清抗锯齿勾选框（无 Pillow 依赖）。"""
    p = DARK_PALETTE
    surf = p["surface"]
    if disabled:
        border_c = "#3A3E46" if not checked else "#663B3B"
        fill_c = p["field_disabled"] if not checked else "#4A2B2C"
        mark_c = "#8C867C"
    else:
        border_c = "#585D68" if not checked else p["primary_border"]
        fill_c = p["field"] if not checked else p["primary_bg"]
        mark_c = p["secondary_fg"]

    half = size / 2.0 - 0.8
    corner_r = 0.0
    border_w = max(1.3, size * 0.085)
    cx = cy = size / 2.0
    stroke_r = max(1.15, size * 0.082)
    # ✓ 折线坐标
    x1, y1 = size * 0.22, size * 0.53
    x2, y2 = size * 0.42, size * 0.74
    x3, y3 = size * 0.78, size * 0.29

    rows: list[str] = []
    for y in range(size):
        py = y + 0.5
        row: list[str] = []
        for x in range(size):
            px = x + 0.5
            qx = abs(px - cx) - half + corner_r
            qy = abs(py - cy) - half + corner_r
            d_box = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - corner_r
            outer_a = max(0.0, min(1.0, 0.5 - d_box))
            if outer_a <= 0.0:
                row.append(surf)
                continue
            inner_a = max(0.0, min(1.0, 0.5 - (d_box + border_w)))
            col = _blend_hex(border_c, fill_c, inner_a)
            if checked and inner_a > 0.0:
                d_mk = min(
                    _dist_to_segment(px, py, x1, y1, x2, y2),
                    _dist_to_segment(px, py, x2, y2, x3, y3),
                )
                mk_a = max(0.0, min(1.0, stroke_r + 0.5 - d_mk))
                if mk_a > 0.0:
                    col = _blend_hex(col, mark_c, mk_a)
            row.append(_blend_hex(surf, col, outer_a))
        rows.append("{" + " ".join(row) + "}")

    img = tk.PhotoImage(master=root, width=size, height=size)
    img.put(" ".join(rows), to=(0, 0))
    return img


def _build_radio_image(root: tk.Tk, size: int, selected: bool, disabled: bool = False) -> tk.PhotoImage:
    """纯 Python 绘制与当前中文字高匹配的高清抗锯齿单选框（无 Pillow 依赖）。"""
    p = DARK_PALETTE
    surf = p["surface"]
    if disabled:
        border_c = "#3A3E46" if not selected else "#663B3B"
        fill_c = p["field_disabled"]
        dot_c = "#8C6565"
    else:
        border_c = "#585D68" if not selected else p["primary_border"]
        fill_c = p["field"]
        dot_c = p["secondary_fg"]

    cx = cy = size / 2.0
    outer_r = size / 2.0 - 0.9
    ring_w = max(1.4, size * 0.09)
    dot_r = size * 0.24

    rows: list[str] = []
    for y in range(size):
        py = y + 0.5
        row: list[str] = []
        for x in range(size):
            px = x + 0.5
            d = max(abs(px - cx), abs(py - cy))
            outer_a = max(0.0, min(1.0, outer_r + 0.5 - d))
            if outer_a <= 0.0:
                row.append(surf)
                continue
            inner_a = max(0.0, min(1.0, outer_r - ring_w + 0.5 - d))
            col = _blend_hex(border_c, fill_c, inner_a)
            if selected:
                dot_a = max(0.0, min(1.0, dot_r + 0.5 - d))
                if dot_a > 0.0:
                    col = _blend_hex(col, dot_c, dot_a)
            row.append(_blend_hex(surf, col, outer_a))
        rows.append("{" + " ".join(row) + "}")

    img = tk.PhotoImage(master=root, width=size, height=size)
    img.put(" ".join(rows), to=(0, 0))
    return img


def _register_font_sized_indicators(root: tk.Tk, style: ttk.Style) -> int:
    """按当前系统 DPI 下 Microsoft YaHei UI 9pt 的真实行高注册勾选框/单选框指示器。"""
    try:
        line_px = int(tkfont.Font(root=root, family="Microsoft YaHei UI", size=9).metrics("linespace"))
    except Exception:
        line_px = 17
    indicator_sz = max(16, min(32, line_px))

    cb_off = _build_checkbox_image(root, indicator_sz, checked=False, disabled=False)
    cb_on = _build_checkbox_image(root, indicator_sz, checked=True, disabled=False)
    cb_off_dis = _build_checkbox_image(root, indicator_sz, checked=False, disabled=True)
    cb_on_dis = _build_checkbox_image(root, indicator_sz, checked=True, disabled=True)

    rb_off = _build_radio_image(root, indicator_sz, selected=False, disabled=False)
    rb_on = _build_radio_image(root, indicator_sz, selected=True, disabled=False)
    rb_off_dis = _build_radio_image(root, indicator_sz, selected=False, disabled=True)
    rb_on_dis = _build_radio_image(root, indicator_sz, selected=True, disabled=True)

    # 强引用防止 PhotoImage 被 GC 回收
    root._theme_indicator_imgs = (
        cb_off, cb_on, cb_off_dis, cb_on_dis,
        rb_off, rb_on, rb_off_dis, rb_on_dis,
    )
    root._theme_indicator_size = indicator_sz

    existing = set(style.element_names())
    if "Soviet.Checkbutton.indicator" not in existing:
        style.element_create(
            "Soviet.Checkbutton.indicator",
            "image",
            cb_off,
            ("selected", "disabled", cb_on_dis),
            ("disabled", cb_off_dis),
            ("selected", cb_on),
            width=indicator_sz + 6,
            sticky="w",
        )
    if "Soviet.Radiobutton.indicator" not in existing:
        style.element_create(
            "Soviet.Radiobutton.indicator",
            "image",
            rb_off,
            ("selected", "disabled", rb_on_dis),
            ("disabled", rb_off_dis),
            ("selected", rb_on),
            width=indicator_sz + 6,
            sticky="w",
        )

    style.layout(
        "TCheckbutton",
        [
            (
                "Checkbutton.padding",
                {
                    "sticky": "nswe",
                    "children": [
                        ("Soviet.Checkbutton.indicator", {"side": "left", "sticky": ""}),
                        (
                            "Checkbutton.focus",
                            {
                                "side": "left",
                                "sticky": "w",
                                "children": [("Checkbutton.label", {"sticky": "nswe"})],
                            },
                        ),
                    ],
                },
            )
        ],
    )
    style.layout(
        "TRadiobutton",
        [
            (
                "Radiobutton.padding",
                {
                    "sticky": "nswe",
                    "children": [
                        ("Soviet.Radiobutton.indicator", {"side": "left", "sticky": ""}),
                        (
                            "Radiobutton.focus",
                            {
                                "side": "left",
                                "sticky": "",
                                "children": [("Radiobutton.label", {"sticky": "nswe"})],
                            },
                        ),
                    ],
                },
            )
        ],
    )
    return indicator_sz


def apply_dark_titlebar(win: tk.Misc) -> bool:
    """在 Windows 10/11 上通过 DwmSetWindowAttribute 开启原生暗色标题栏。"""
    if sys.platform != "win32":
        return False
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        val = ctypes.c_int(1)
        # DWMWCP_DONOTROUND for the application window and Tk dialogs.
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 33, ctypes.byref(val), ctypes.sizeof(val))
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
        highlightcolor=p["focus_ring"],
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
    """为整个应用配置现代深灰主题（ttk clam）、红警2苏联阵营低饱和度三原色按钮与等字高勾选框。"""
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
        focuscolor=p["focus_ring"],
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

    # 低饱和度红警2苏联阵营三原色权重按钮体系：冷钢蓝（主）/ 旧铜黄（次）/ 暗铁红（高危中止）/ 枪铁灰（辅助）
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
        bordercolor=[("focus", p["focus_ring"]), ("disabled", p["border"])],
        lightcolor=[("focus", p["focus_ring"])],
        darkcolor=[("focus", p["focus_ring"])],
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
        bordercolor=[("focus", p["focus_ring"]), ("disabled", p["border"])],
    )

    # 复选框与单选框：自定义等字高抗锯齿矢量感指示器（彻底告别 clam 10px 小白框）
    for cb_style in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            cb_style,
            background=p["surface"],
            foreground=p["fg"],
            focuscolor=p["surface"],
            padding=(0, 2),
        )
        style.map(
            cb_style,
            background=[("active", p["surface"]), ("disabled", p["surface"])],
            foreground=[("disabled", p["fg_disabled"])],
        )
    _register_font_sized_indicators(root, style)

    # 进度条
    style.configure(
        "TProgressbar",
        troughcolor=p["log_bg"],
        background=p["primary_hover"],
        bordercolor=p["border"],
        lightcolor=p["focus_ring"],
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

    # A flat fill with a rectangular focus outline instead of the clam button border.
    style.layout("TButton", [("Button.padding", {"sticky":"nswe", "children":[
        ("Button.focus", {"sticky":"nswe", "children":[("Button.label", {"sticky":"nswe"})]})
    ]})])
    style.configure("TButton", padding=(12, 7))
    for role in ("Primary", "Secondary", "Danger"):
        style.configure(role + ".TButton", padding=(12, 7))
    return style
