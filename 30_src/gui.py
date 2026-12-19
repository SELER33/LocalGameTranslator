# -*- coding: utf-8 -*-
"""本地高速游戏翻译基地车（GUI 主界面）
特点：
- 绿色单文件展开：所有目录、模型、运行时与缓存严格落在程序所在目录；
- 右上角内置「使用说明书」与「游戏类型与补丁说明」随时查阅；
- 支持自动硬件检测（CUDA/Vulkan/CPU）+ 多源测速展开 + 高速并发翻译 + 免 MTool 补丁安装/卸载。
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .config import (
    INPUT_DIR,
    LOGS_DIR,
    OUTPUT_DIR,
    ROOT,
    WORK_DIR,
    load_config,
    save_config,
)
from .deployer import (
    MODEL_CATALOG,
    HardwareInfo,
    check_ready,
    deploy_base,
    detect_hardware,
    ensure_base_structure,
)
from .detector import scan_entries
from .extractor import detect_extractable_engine, extract_from_game_dir
from .glossary import Glossary, LANG_DISPLAY_ZH
from .patcher import (
    build_patches_for_output,
    detect_game_engine,
    install_patch_to_game,
    pick_latest_translated_json,
)
from .server import LlamaServer, query_gpu_vram_mb
from .translator import (
    load_checkpoint,
    pick_default_input,
    run_batch_async,
    sha256_file_short,
    text_hash,
)

# ============================================================================
# 内置说明书与支持类型说明（位于主界面右上角按钮）
# ============================================================================
USER_MANUAL_TEXT = """【一、什么是“基地车模式”？】
本程序采用单文件绿色免安装设计：把本 exe 放进任意空文件夹双击，程序会自动在同级目录展开以下结构，不往 C 盘或系统目录写入垃圾文件：
  • 00_input\\   ：放 MTool 导出的待翻译 JSON（如 ManualTransFile.json）
  • 10_model\\   ：存放本地翻译模型（HY-MT1.5-1.8B GGUF）
  • 20_env\\     ：存放自动匹配的 llama.cpp 显卡加速引擎
  • 40_work\\    ：按文件哈希隔离的断点缓存（换新游戏绝不串行）
  • 50_output\\  ：输出译文 .zh.json 及免 MTool 补丁包
  • 60_logs\\    ：运行报告、抽样对照与待复核异常清单

【二、两种使用流程（推荐方式 A 全程免 MTool）】

  ★ 方式 A：一条龙全自动汉化（Ren'Py / RPG Maker MV&MZ / Tyrano / Twine 适用，全程无需 MTool）
    第 1 步（仅首次）：点击「一键展开部署」，自动识别显卡并从最快镜像下载推理引擎与 HY-MT1.5 模型。
    第 2 步：在下方第 3 栏选中「游戏根目录」，直接点击「一条龙汉化（提取→翻译→打补丁）」：
      • 自动提取纯净原文到 00_input\\（自动跳过 Ren'Py 的 tl/ 多语包与 RPG Maker 的插件代码）；
      • 自动识别游戏第一源语言（英/日等）并高速并发翻译；
      • 翻完自动向游戏目录安装无损中文补丁，并生成 uninstall_zh_patch.bat 一键还原脚本！

  ★ 方式 B：导入外部 / MTool 导出的 ManualTransFile.json（适用于所有游戏兜底）
    第 1 步：用 MTool 加载游戏 →「翻译」页 →「为外部翻译导出文本」，在游戏根目录得到 ManualTransFile.json。
    第 2 步：在第 2 栏选中该 JSON → 点击「开始翻译」（自动跳过西语/已有中文/代码，支持随时停止与断点续跑）。
    第 3 步：在第 3 栏选中游戏根目录 → 点击「安装中文补丁」即可直接启动游戏本体游玩。

【三、术语表（glossary.json）怎么用？】
点击界面下方「编辑术语表」即可修改根目录下的 glossary.json：
  {
    "exact": {
      "Start Game": "开始游戏"
    },
    "terms": {
      "Silver Forest": "银色森林"
    }
  }
  • exact：整句完全一致时直接替换，不走模型；
  • terms：句内出现该专有名词时，按 HY-MT1.5 原生格式提示模型统一译法，不会破坏语序。

【四、常见注意事项】
  1. 笔记本电脑翻译前建议插电并切到性能模式，速度会稳定很多。
  2. 如果启动时有大型游戏占着显存，程序会自动降档并发槽保证不崩溃；关掉占显存软件后速度更快。
  3. 本工具内置的 HY-MT1.5 属于专用翻译模型，不缺汉字、对成人/口语对白无拒答、且严格校验 %s/{0}/[name] 等占位符，极少数异常条会自动回退原文并记入 60_logs\\*_review.txt。
"""

ENGINE_GUIDE_TEXT = """【本工具免 MTool 补丁支持的引擎类型与工作原理】

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. Ren'Py 视觉小说引擎（原生直挂 · 完全免解包）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 如何判断：游戏根目录下有 game\\ 和 renpy\\ 文件夹（里面常见 .rpa / .rpyc / .rpy 文件）。
• 原文提取（免 MTool）：纯 Python 只读解析标准 RPA-2/3 归档（不解压音视频）+ 安全无执行读取 .rpyc AST + 扫描 .rpy，自动跳过 tl\\ 多语包，比 MTool 导出更干净。仅极少数魔改加密 .rpa 需回退 MTool 导出。
• 补丁原理：
  1) 向 game\\ 写入精简译文词典 zh_patch.json（只含实际译文，不含代码键）与轻量脚本 z_zh_patch.rpy；
  2) 通过 Ren'Py 官方钩子 config.replace_text 与 config.say_menu_text_filter 在文本显示前实时替换为中文，支持外层 {i}...{/i} 标签与多行自动匹配，且与游戏原有钩子链式兼容；
  3) 自动从 Windows 系统复制清晰中文字体（等线 Deng.ttf）到 game\\fonts\\zh_font.ttf 并覆盖默认字体，彻底避免英文游戏显示中文出现「□□□」方块。
• 如何还原：双击游戏根目录生成的 uninstall_zh_patch.bat，或直接删除上述 3 个文件即可 100% 恢复原版。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
2. NW.js — RPG Maker MV / MZ 游戏（无损运行时挂钩）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 如何判断：游戏根目录有 package.json + nw.exe / Game.exe，且存在 www\\index.html（MV）或 index.html + js\\rmmz_core.js（MZ）。
• 原文提取（免 MTool）：直接解析 www\\data\\*.json 或 data\\*.json 中的对话（401）、说话人（101）、选项（102）、字幕（405）及数据库安全字段，零代码污染、1 秒提取完成。
• 补丁原理：
  1) 自动读取 package.json 的 main 字段精确定位入口 HTML，首次注入时自动备份原文件为 index.html.zh_bak；
  2) 注入单个 zh_patch_nwjs.js，在游戏启动时同步加载 zh_patch.json；
  3) 自动挂钩对话（Game_Message.add）、选项（setChoices）、窗口与转义符（Window_Base）、数据库安全文本字段（角色名/物品/技能/描述/系统术语）以及中文字体兜底；
  4) 绝对不修改原版 data\\*.json，也绝对不碰插件的 note 备注字段，避免触发脚本报错。
• 如何还原：双击游戏根目录生成的 uninstall_zh_patch.bat，会自动恢复原版 index.html.zh_bak 并删除补丁文件。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
3. NW.js — 通用 HTML5 / Twine / TyranoBuilder / PixiJS / Canvas2D
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 如何判断：游戏根目录有 package.json + index.html，基于网页 DOM 或 Canvas/PixiJS 渲染的 NW.js 游戏。
• 原文提取（免 MTool）：支持 TyranoBuilder（data\\scenario\\*.ks）与 Twine/SugarCube（<tw-passagedata>）原生提取；其余混淆压缩的纯 JS 游戏建议先用 MTool 导出原文，再用本工具翻译与打补丁。
• 补丁原理：
  • 同样通过无损注入 zh_patch_nwjs.js，自动识别为非 RPG Maker 环境后启用：
    - DOM MutationObserver：实时翻译网页文字节点、按钮值、标题与悬浮提示；
    - Canvas2D (fillText / strokeText) 与 PIXI.Text 挂钩：覆盖画布渲染文本；
    - 注入中文字体回退样式。
• 如何还原：双击游戏根目录的 uninstall_zh_patch.bat 一键恢复。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
4. 其他引擎（Unity / RPG Maker XP / VX / VX Ace 等）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 本工具同样可以高速翻译它们由 MTool 导出的 ManualTransFile.json（在 50_output\\ 生成 *.zh.json）；
• 免 MTool 回填建议：
  - Unity 游戏：配合开源 BepInEx + XUnity.AutoTranslator，将译文导入本地文本词典即可；
  - RPG Maker XP / VX / VX Ace（.rvdata2 加密包）：可用免费工具 Translator++ 导入 *.zh.json 重新打包回游戏。
"""


def _enable_hidpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _open_path(path: str):
    try:
        os.startfile(path)
    except Exception as e:
        messagebox.showerror("打开失败", str(e))


class TranslatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("本地高速游戏翻译基地车 (HY-MT1.5 · 免 MTool 补丁)")
        self.root.geometry("900x720")
        self.root.minsize(820, 650)

        self.hw: HardwareInfo | None = None
        self.worker_thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.is_busy = False

        # 确保基础目录与配置文件先展开到位
        ensure_base_structure()
        self.cfg = load_config()

        self._setup_style()
        self._build_ui()
        self._apply_min_window_size()
        self._init_state_async()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_min_window_size(self, grow_only: bool = False):
        """按当前系统 DPI 实际渲染尺寸动态锁定最小宽高，彻底防止缩小窗口时按钮或文字被隐藏。"""
        self.root.update_idletasks()
        req_w = self.root.winfo_reqwidth()
        req_h = self.root.winfo_reqheight()
        scr_w = self.root.winfo_screenwidth()
        scr_h = self.root.winfo_screenheight()

        cur_min_w, cur_min_h = self.root.minsize()
        base_w = max(980, req_w + 36, cur_min_w if grow_only else 0)
        base_h = max(680, req_h + 24, cur_min_h if grow_only else 0)
        min_w = min(base_w, max(800, scr_w - 40))
        min_h = min(base_h, max(600, scr_h - 60))

        self.root.minsize(min_w, min_h)
        if not grow_only:
            init_w = min(max(min_w, 1060), max(800, scr_w - 40))
            init_h = min(max(min_h, 760), max(600, scr_h - 60))
            self.root.geometry(f"{init_w}x{init_h}")
        else:
            cur_w = self.root.winfo_width()
            cur_h = self.root.winfo_height()
            if cur_w < min_w or cur_h < min_h:
                self.root.geometry(f"{max(cur_w, min_w)}x{max(cur_h, min_h)}")

    def _setup_style(self):
        style = ttk.Style(self.root)
        for theme in ("vista", "xpnative", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        default_font = ("Microsoft YaHei UI", 9)
        self.root.option_add("*Font", default_font)
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("Sub.TLabel", font=("Microsoft YaHei UI", 8), foreground="#555555")
        style.configure("Ready.TLabel", font=("Microsoft YaHei UI", 9, "bold"), foreground="#137333")
        style.configure("Warn.TLabel", font=("Microsoft YaHei UI", 9, "bold"), foreground="#B06000")
        style.configure("Corner.TButton", font=("Microsoft YaHei UI", 9))
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 9, "bold"))

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        # ==================== 顶部标题栏 + 右上角说明书按钮 ====================
        header = ttk.Frame(main)
        header.pack(fill=tk.X, pady=(0, 8))

        # 先 pack 右上角按钮，确保任何宽度下都不会被左侧长路径挤出屏幕
        corner_box = ttk.Frame(header)
        corner_box.pack(side=tk.RIGHT, anchor=tk.NE, padx=(10, 0))
        ttk.Button(
            corner_box,
            text="使用说明书",
            style="Corner.TButton",
            command=lambda: self._show_doc_window("使用说明书", USER_MANUAL_TEXT),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            corner_box,
            text="游戏类型与补丁说明",
            style="Corner.TButton",
            command=lambda: self._show_doc_window("支持的游戏类型与补丁说明", ENGINE_GUIDE_TEXT),
        ).pack(side=tk.LEFT)

        title_box = ttk.Frame(header)
        title_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(title_box, text="本地高速游戏翻译基地车", style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(
            title_box,
            text=f"工作根目录: {ROOT}  |  HY-MT1.5 · 自动识别第一语言 · 免 MTool 原生补丁",
            style="Sub.TLabel",
        ).pack(anchor=tk.W)

        # ==================== 卡片 1：基地车环境展开 ====================
        c1 = ttk.LabelFrame(main, text=" 1. 运行环境与基地车展开 ", padding=10)
        c1.pack(fill=tk.X, pady=(0, 8))

        row1 = ttk.Frame(c1)
        row1.pack(fill=tk.X)
        self.ready_lbl = ttk.Label(row1, text="检测中...", style="Warn.TLabel")
        self.ready_lbl.pack(side=tk.RIGHT, padx=(12, 0))
        self.hw_var = tk.StringVar(value="正在检测本机显卡...")
        ttk.Label(row1, textvariable=self.hw_var).pack(side=tk.LEFT, anchor=tk.W)

        row1_sub = ttk.Frame(c1)
        row1_sub.pack(fill=tk.X, pady=(2, 0))
        self.hw_sub_var = tk.StringVar(value="显存与推荐配置检测中...")
        ttk.Label(row1_sub, textvariable=self.hw_sub_var, style="Sub.TLabel").pack(side=tk.LEFT, anchor=tk.W)

        row2 = ttk.Frame(c1)
        row2.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(row2, text="加速后端:").pack(side=tk.LEFT)
        self.backend_var = tk.StringVar(value=self.cfg.backend if self.cfg.backend in ("cuda", "vulkan", "cpu") else "cuda")
        self.backend_cb = ttk.Combobox(
            row2, textvariable=self.backend_var, values=("cuda", "vulkan", "cpu"), width=9, state="readonly"
        )
        self.backend_cb.pack(side=tk.LEFT, padx=(4, 14))

        ttk.Label(row2, text="模型精度:").pack(side=tk.LEFT)
        self.quant_var = tk.StringVar(value="Q8_0")
        self.quant_cb = ttk.Combobox(
            row2,
            textvariable=self.quant_var,
            values=("Q8_0", "Q4_K_M"),
            width=10,
            state="readonly",
        )
        self.quant_cb.pack(side=tk.LEFT, padx=(4, 14))

        self.btn_deploy = ttk.Button(
            row2, text="一键展开部署（自动测速下载）", style="Primary.TButton", command=self._start_deploy
        )
        self.btn_deploy.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_cancel_deploy = ttk.Button(row2, text="取消", command=self._request_cancel, state=tk.DISABLED)
        self.btn_cancel_deploy.pack(side=tk.LEFT)

        # ==================== 卡片 2：一键高速翻译 ====================
        c2 = ttk.LabelFrame(main, text=" 2. 一键翻译 MTool JSON ", padding=10)
        c2.pack(fill=tk.X, pady=(0, 8))

        f_row = ttk.Frame(c2)
        f_row.pack(fill=tk.X)
        ttk.Label(f_row, text="待翻文件:").pack(side=tk.LEFT)
        self.input_var = tk.StringVar(value="")
        ttk.Entry(f_row, textvariable=self.input_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(f_row, text="浏览...", command=self._browse_input).pack(side=tk.LEFT)

        opt_row = ttk.Frame(c2)
        opt_row.pack(fill=tk.X, pady=(6, 0))
        # 先 pack 右侧操作按钮，确保永不被左侧选项挤掉
        self.btn_translate = ttk.Button(
            opt_row, text="开始翻译", style="Primary.TButton", command=self._start_translate
        )
        self.btn_translate.pack(side=tk.RIGHT, padx=(6, 0))
        self.btn_stop = ttk.Button(opt_row, text="停止（存断点）", command=self._request_cancel, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.RIGHT, padx=(6, 0))
        self.btn_scan = ttk.Button(opt_row, text="仅扫描语种", command=self._start_scan_only)
        self.btn_scan.pack(side=tk.RIGHT, padx=(10, 0))

        ttk.Label(opt_row, text="源语言:").pack(side=tk.LEFT)
        self.lang_var = tk.StringVar(value=self.cfg.source_lang or "auto")
        ttk.Combobox(
            opt_row,
            textvariable=self.lang_var,
            values=("auto", "en", "ja", "ko", "ru", "es", "fr", "de"),
            width=8,
            state="readonly",
        ).pack(side=tk.LEFT, padx=(4, 12))

        self.skip_sec_var = tk.BooleanVar(value=self.cfg.skip_secondary_languages)
        ttk.Checkbutton(opt_row, text="仅翻第一语言（自动跳过西班牙语等副语言包）", variable=self.skip_sec_var).pack(
            side=tk.LEFT
        )

        prog_row = ttk.Frame(c2)
        prog_row.pack(fill=tk.X, pady=(8, 0))
        self.progress = ttk.Progressbar(prog_row, mode="determinate", maximum=100.0)
        self.progress.pack(fill=tk.X)
        self.status_var = tk.StringVar(value="就绪：把 ManualTransFile.json 放进 00_input\\ 或点击浏览选择文件。")
        ttk.Label(prog_row, textvariable=self.status_var, style="Sub.TLabel").pack(anchor=tk.W, pady=(3, 0))

        # ==================== 卡片 3：免 MTool 提取 + 一条龙 + 补丁安装 ====================
        c3 = ttk.LabelFrame(main, text=" 3. 游戏目录：免 MTool 原文提取 · 一条龙汉化 · 补丁安装（Ren'Py / NW.js） ", padding=10)
        c3.pack(fill=tk.X, pady=(0, 8))

        g_row = ttk.Frame(c3)
        g_row.pack(fill=tk.X)
        ttk.Label(g_row, text="游戏目录:").pack(side=tk.LEFT)
        self.game_dir_var = tk.StringVar(value="")
        self.game_dir_var.trace_add("write", self._on_game_dir_changed)
        ttk.Entry(g_row, textvariable=self.game_dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(g_row, text="选择游戏文件夹...", command=self._browse_game_dir).pack(side=tk.LEFT)

        hint_row = ttk.Frame(c3)
        hint_row.pack(fill=tk.X, pady=(4, 0))
        self.engine_hint_var = tk.StringVar(value="选择游戏根目录后会自动识别引擎（支持 Ren'Py / RPG Maker MV&MZ / Tyrano / Twine 一条龙免 MTool）")
        ttk.Label(hint_row, textvariable=self.engine_hint_var, style="Sub.TLabel").pack(anchor=tk.W)

        p_row1 = ttk.Frame(c3)
        p_row1.pack(fill=tk.X, pady=(6, 0))
        self.btn_oneclick_all = ttk.Button(
            p_row1, text="一条龙汉化（提取→翻译→打补丁）", style="Primary.TButton", command=self._start_oneclick_pipeline
        )
        self.btn_oneclick_all.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_extract = ttk.Button(p_row1, text="仅提取原文 JSON", command=self._start_extract_only)
        self.btn_extract.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_install_patch = ttk.Button(p_row1, text="安装中文补丁", command=self._install_patch)
        self.btn_install_patch.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(p_row1, text="卸载补丁", command=self._uninstall_patch).pack(side=tk.LEFT)

        p_row2 = ttk.Frame(c3)
        p_row2.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(p_row2, text="导出便携补丁包", command=self._export_patch_pkg).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(p_row2, text="编辑术语表", command=lambda: _open_path(os.path.join(ROOT, "glossary.json"))).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(p_row2, text="打开输出目录", command=lambda: _open_path(OUTPUT_DIR)).pack(side=tk.LEFT)

        # ==================== 底部实时日志 ====================
        c4 = ttk.LabelFrame(main, text=" 运行日志 ", padding=6)
        c4.pack(fill=tk.BOTH, expand=True)
        self.log_box = scrolledtext.ScrolledText(
            c4, height=10, wrap=tk.WORD, state=tk.DISABLED, font=("Consolas", 9), background="#FAFAFA"
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)

    # -------------------- 通用 UI 辅助 --------------------
    def _log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"

        def _append():
            self.log_box.configure(state=tk.NORMAL)
            self.log_box.insert(tk.END, line)
            self.log_box.see(tk.END)
            self.log_box.configure(state=tk.DISABLED)

        self.root.after(0, _append)

    def _set_progress(self, pct: float, status: str):
        def _upd():
            self.progress["value"] = max(0.0, min(100.0, pct))
            self.status_var.set(status)

        self.root.after(0, _upd)

    def _set_busy(self, busy: bool, mode: str = ""):
        self.is_busy = busy

        def _upd():
            st = tk.DISABLED if busy else tk.NORMAL
            self.btn_deploy.configure(state=st)
            self.btn_translate.configure(state=st)
            self.btn_scan.configure(state=st)
            self.btn_oneclick_all.configure(state=st)
            self.btn_extract.configure(state=st)
            self.btn_install_patch.configure(state=st)
            self.btn_cancel_deploy.configure(state=tk.NORMAL if (busy and mode == "deploy") else tk.DISABLED)
            self.btn_stop.configure(state=tk.NORMAL if (busy and mode == "translate") else tk.DISABLED)

        self.root.after(0, _upd)

    def _show_doc_window(self, title: str, content: str):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("760x580")
        win.transient(self.root)

        frm = ttk.Frame(win, padding=12)
        frm.pack(fill=tk.BOTH, expand=True)
        txt = scrolledtext.ScrolledText(
            frm, wrap=tk.WORD, font=("Microsoft YaHei UI", 10), padx=10, pady=10, background="#FFFFFF"
        )
        txt.insert("1.0", content)
        txt.configure(state=tk.DISABLED)
        txt.pack(fill=tk.BOTH, expand=True)
        ttk.Button(frm, text="关闭", command=win.destroy).pack(anchor=tk.E, pady=(8, 0))

    # -------------------- 初始化与硬件检测 --------------------
    def _init_state_async(self):
        # 自动填入 00_input 下最新 json
        try:
            latest = pick_default_input()
            self.input_var.set(latest)
        except Exception:
            pass

        def _worker():
            hw = detect_hardware()
            self.hw = hw
            llama_ok, model_ok, model_rel = check_ready()

            def _apply():
                if hw.vram_total_mb > 0:
                    self.hw_var.set(f"显卡: {hw.gpu_name}")
                    self.hw_sub_var.set(
                        f"显存: 空闲 {hw.vram_free_mb} / {hw.vram_total_mb} MiB  |  推荐配置: {hw.recommended_backend.upper()} + {hw.recommended_quant}"
                    )
                else:
                    self.hw_var.set(f"硬件: {hw.gpu_name} ({hw.cpu_cores} 线程)")
                    self.hw_sub_var.set(f"推荐配置: {hw.recommended_backend.upper()} + {hw.recommended_quant}")
                self.backend_var.set(hw.recommended_backend)
                if "Q4_K_M" in model_rel:
                    self.quant_var.set("Q4_K_M")
                elif "Q8_0" in model_rel:
                    self.quant_var.set("Q8_0")
                else:
                    self.quant_var.set(hw.recommended_quant)
                self._refresh_ready_badge(llama_ok, model_ok, model_rel)
                self._apply_min_window_size(grow_only=True)

            try:
                self.root.after(0, _apply)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_ready_badge(self, llama_ok: bool, model_ok: bool, model_rel: str):
        if llama_ok and model_ok:
            self.ready_lbl.configure(text=f"已就绪 ({os.path.basename(model_rel)})", style="Ready.TLabel")
            self.btn_deploy.configure(text="检查/补齐环境")
        else:
            miss = []
            if not llama_ok:
                miss.append("推理引擎")
            if not model_ok:
                miss.append("翻译模型")
            self.ready_lbl.configure(text=f"未展开：缺少 {'、'.join(miss)}", style="Warn.TLabel")
            self.btn_deploy.configure(text="一键展开部署（自动测速下载）")
        self._apply_min_window_size(grow_only=True)

    # -------------------- 文件与目录选择 --------------------
    def _browse_input(self):
        path = filedialog.askopenfilename(
            title="选择 MTool 导出的待翻译 JSON",
            initialdir=INPUT_DIR if os.path.isdir(INPUT_DIR) else ROOT,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if path:
            self.input_var.set(path)

    def _browse_game_dir(self):
        d = filedialog.askdirectory(title="选择游戏根目录（含 game/ 或 package.json）")
        if d:
            self.game_dir_var.set(d)

    def _on_game_dir_changed(self, *_args):
        d = self.game_dir_var.get().strip()
        if not d or not os.path.isdir(d):
            self.engine_hint_var.set("选择游戏根目录后会自动识别引擎（支持 Ren'Py / RPG Maker MV&MZ / Tyrano / Twine 一条龙免 MTool）")
            return
        ext_eng = None
        try:
            ext_eng = detect_extractable_engine(d)
        except Exception:
            pass
        patch_eng, target = None, ""
        try:
            patch_eng, target = detect_game_engine(d)
        except Exception:
            pass

        eng_labels = {
            "renpy": "Ren'Py",
            "rpgm_mv_mz": "RPG Maker MV/MZ (NW.js)",
            "tyrano": "TyranoBuilder (NW.js)",
            "twine": "Twine (NW.js)",
        }
        if ext_eng and patch_eng:
            self.engine_hint_var.set(f"已识别: {eng_labels.get(ext_eng, ext_eng)} — 支持免 MTool 一条龙（提取原文 + 翻译 + 无损补丁）")
        elif patch_eng:
            rel = os.path.relpath(target, d) if os.path.isfile(target) else os.path.basename(target)
            self.engine_hint_var.set(f"已识别: {patch_eng.upper()} ({rel}) — 支持无损打补丁（原文请由 MTool 导出后导入第 2 栏）")
        else:
            self.engine_hint_var.set("未识别为 Ren'Py 或 NW.js 目录，请确认选择了游戏根目录")

    # -------------------- 动作 1：基地车展开部署 --------------------
    def _start_deploy(self):
        if self.is_busy:
            return
        backend = self.backend_var.get()
        quant = self.quant_var.get()
        self.cancel_event.clear()
        self._set_busy(True, "deploy")
        self._set_progress(0.0, "开始测速并展开运行环境...")
        self._log(f"开始展开基地车环境: backend={backend}, model={quant}")

        def _worker():
            try:
                deploy_base(
                    backend=backend,
                    quant=quant,
                    log_cb=self._log,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                )
                self.cfg = load_config()
                llama_ok, model_ok, model_rel = check_ready()
                self.root.after(0, lambda: self._refresh_ready_badge(llama_ok, model_ok, model_rel))
                self.root.after(0, lambda: messagebox.showinfo("部署完成", "运行引擎与翻译模型已全部就绪！"))
            except Exception as e:
                self._log(f"[部署中断/失败] {e}")
                self._set_progress(0.0, f"部署未完成: {e}")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(e): messagebox.showerror("部署失败", err))
            finally:
                self._set_busy(False)

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()

    # -------------------- 动作 2：仅扫描语种 --------------------
    def _start_scan_only(self):
        if self.is_busy:
            return
        src_path = self.input_var.get().strip()
        if not src_path or not os.path.isfile(src_path):
            messagebox.showwarning("提示", "请先选择一个有效的待翻译 .json 文件。")
            return
        self._set_busy(True, "scan")
        self._log(f"正在扫描语种与过滤统计: {src_path}")

        def _worker():
            try:
                t0 = time.time()
                with open(src_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                keys = list(data.keys())
                scan = scan_entries(keys, forced_lang=self.lang_var.get(), skip_secondary=self.skip_sec_var.get())
                p_name = LANG_DISPLAY_ZH.get(scan.primary_lang, scan.primary_lang)
                self._log(
                    f"[扫描完成 {time.time()-t0:.2f}s] 总计 {scan.total:,} 条 | 主语言: {p_name}({scan.primary_lang}) | "
                    f"待翻 {scan.counts.get('translate',0):,} | 已有中文 {scan.counts.get('skip_existing_zh',0):,} | "
                    f"副语言 {scan.counts.get('skip_secondary_lang',0):,} | 代码/路径 {scan.counts.get('skip_code_or_asset',0):,}"
                )
                self._set_progress(
                    100.0,
                    f"扫描完成：主语言 {p_name}，待翻译 {scan.counts.get('translate',0):,} 条",
                )
            except Exception as e:
                self._log(f"[扫描失败] {e}")
                self.root.after(0, lambda err=str(e): messagebox.showerror("扫描失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    # -------------------- 动作 3：开始全量翻译（支持可选一条龙模式） --------------------
    def _start_extract_only(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先在第 3 栏选择有效的游戏根目录。")
            return
        self._set_busy(True, "extract")
        self._set_progress(0.0, "正在从游戏目录直接提取原文...")

        def _worker():
            try:
                t0 = time.time()
                res = extract_from_game_dir(game_dir, log_cb=self._log)
                for w in res.warnings:
                    self._log(f"[WARN] {w}")
                self.root.after(0, lambda p=res.out_json_path: self.input_var.set(p))
                dt = time.time() - t0
                msg = f"提取完成（{res.engine}，耗时 {dt:.1f}s）：共 {res.extracted_count:,} 条原文 -> {os.path.basename(res.out_json_path)}"
                self._log(f"[提取成功] {msg}")
                self._set_progress(100.0, msg)
                self.root.after(
                    0,
                    lambda: messagebox.showinfo(
                        "提取完成",
                        f"引擎：{res.engine}\n已扫描 {res.files_scanned} 个文件，提取 {res.extracted_count:,} 条纯净原文。\n\n"
                        f"已自动填入第 2 栏：{res.out_json_path}\n现在直接点击「开始翻译」即可！",
                    ),
                )
            except Exception as e:
                self._log(f"[提取失败] {e}")
                self._set_progress(0.0, f"提取失败: {e}")
                self.root.after(0, lambda err=str(e): messagebox.showerror("提取失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _start_oneclick_pipeline(self):
        """一条龙全自动：从游戏目录提取原文 -> 本地高速翻译 -> 自动安装免 MTool 补丁。"""
        if self.is_busy:
            return
        llama_ok, model_ok, _ = check_ready()
        if not (llama_ok and model_ok):
            messagebox.showwarning("环境未就绪", "请先点击「一键展开部署」下载推理引擎与翻译模型。")
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先在第 3 栏选择有效的游戏根目录。")
            return
        self._launch_translation_job(src_path=None, oneclick_game_dir=game_dir)

    def _start_translate(self):
        if self.is_busy:
            return
        llama_ok, model_ok, _ = check_ready()
        if not (llama_ok and model_ok):
            messagebox.showwarning("环境未就绪", "请先点击「一键展开部署」下载推理引擎与翻译模型。")
            return
        src_path = self.input_var.get().strip()
        if not src_path or not os.path.isfile(src_path):
            messagebox.showwarning("未选择文件", "请先选择待翻译的 JSON，或在下方第 3 栏直接点「仅提取原文 JSON」。")
            return
        self._launch_translation_job(src_path=src_path, oneclick_game_dir=None)

    def _launch_translation_job(self, src_path: str | None, oneclick_game_dir: str | None):
        _, _, model_rel = check_ready()
        self.cancel_event.clear()
        self._set_busy(True, "translate")
        self._set_progress(0.0, "准备启动一条龙汉化..." if oneclick_game_dir else "正在扫描语种并加载模型...")

        def _worker():
            try:
                cur_src = src_path
                if oneclick_game_dir:
                    self._log(f"[一条龙 1/3] 开始直接提取游戏原文: {oneclick_game_dir}")
                    ext_res = extract_from_game_dir(oneclick_game_dir, log_cb=self._log)
                    for w in ext_res.warnings:
                        self._log(f"[WARN] {w}")
                    cur_src = ext_res.out_json_path
                    self.root.after(0, lambda p=cur_src: self.input_var.set(p))
                    self._log(f"[一条龙 1/3] 原文提取完成（{ext_res.extracted_count:,} 条）-> {cur_src}")

                cfg = load_config()
                cfg.model_path = model_rel
                cfg.source_lang = self.lang_var.get()
                cfg.skip_secondary_languages = self.skip_sec_var.get()
                save_config(cfg)

                t_all = time.time()
                with open(cur_src, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise RuntimeError("输入 JSON 顶层必须是 {原文: 原文} 字典对象。")
                keys = list(data.keys())
                file_sig = sha256_file_short(cur_src, 8)
                stem = os.path.splitext(os.path.basename(cur_src))[0]
                safe_stem = re.sub(r"[^\w\-]+", "_", stem).strip("_") or "input"

                scan = scan_entries(keys, forced_lang=cfg.source_lang, skip_secondary=cfg.skip_secondary_languages)
                p_name = LANG_DISPLAY_ZH.get(scan.primary_lang, scan.primary_lang)
                self._log(
                    f"[语种扫描] 主语言={p_name}({scan.primary_lang}) | 待翻={scan.counts.get('translate',0):,} | "
                    f"跳过中文={scan.counts.get('skip_existing_zh',0):,} | 跳过副语言={scan.counts.get('skip_secondary_lang',0):,} | "
                    f"跳过代码={scan.counts.get('skip_code_or_asset',0):,}"
                )

                glossary = Glossary.load(cfg.glossary_abs_path)
                ckpt_path = os.path.join(WORK_DIR, f"{safe_stem}_{file_sig}.jsonl")
                out_path = os.path.join(OUTPUT_DIR, f"{safe_stem}.zh.json")
                report_path = os.path.join(LOGS_DIR, f"{safe_stem}_report.json")
                sample_path = os.path.join(LOGS_DIR, f"{safe_stem}_sample.txt")
                review_path = os.path.join(LOGS_DIR, f"{safe_stem}_review.txt")

                done_map = load_checkpoint(ckpt_path)
                exact_hits = 0
                todo_items = []
                seen_hash = set()
                for idx in scan.to_translate_indices:
                    k = keys[idx]
                    if glossary.match_exact(k) is not None:
                        exact_hits += 1
                        continue
                    h = text_hash(k)
                    if h in done_map or h in seen_hash:
                        continue
                    seen_hash.add(h)
                    todo_items.append((h, k))

                self._log(
                    f"[计划] 模型={os.path.basename(cfg.model_abs_path)} | 已有断点={len(done_map):,} | "
                    f"精确术语={exact_hits:,} | 本次待翻={len(todo_items):,}"
                )

                run_stats = {
                    "done": 0, "ok": 0, "retried_ok": 0, "failed": 0,
                    "tokens": 0, "batch_total": 0, "batch_aligned": 0,
                }
                failed_reviews = []

                if todo_items:
                    with LlamaServer(cfg) as srv:
                        eff = srv.effective_parallel()
                        conc = cfg.concurrency if cfg.concurrency > 0 else eff
                        conc = min(conc, eff)
                        vram = query_gpu_vram_mb()
                        v_txt = f"，实时显存 {vram[1]-vram[0]}/{vram[1]} MiB" if vram else ""
                        self._log(f"[引擎就绪] 并发槽={eff}，短句微包={cfg.micro_batch_size}条{v_txt}")

                        def _prog(done_n, tot_n, epm, tps, rem_s, line):
                            pct = done_n * 100.0 / max(tot_n, 1)
                            self._set_progress(pct, line)

                        new_res, failed_reviews, run_stats = asyncio.run(
                            run_batch_async(
                                srv.base_url,
                                todo_items,
                                scan.primary_lang,
                                glossary,
                                cfg,
                                ckpt_path,
                                conc,
                                progress_cb=_prog,
                                log_cb=self._log,
                                cancel_event=self.cancel_event,
                            )
                        )
                        done_map.update(new_res)

                # 即使中途点击了停止，也把已完成部分写入输出并保存断点
                translate_set = set(scan.to_translate_indices)
                out_data = {}
                changed = 0
                for i, k in enumerate(keys):
                    if i not in translate_set:
                        out_data[k] = data[k]
                        continue
                    ex = glossary.match_exact(k)
                    v = ex if ex is not None else done_map.get(text_hash(k), data[k])
                    out_data[k] = v
                    if v != k:
                        changed += 1

                tmp_out = out_path + ".tmp"
                with open(tmp_out, "w", encoding="utf-8") as f:
                    json.dump(out_data, f, ensure_ascii=False, indent=2)
                os.replace(tmp_out, out_path)

                pairs = [(k, out_data[k]) for i, k in enumerate(keys) if i in translate_set and out_data[k] != k]
                random.seed(7)
                sample = random.sample(pairs, min(60, len(pairs)))
                with open(sample_path, "w", encoding="utf-8") as f:
                    for s, z in sample:
                        f.write(f"SRC: {s}\nZH : {z}\n\n")
                with open(review_path, "w", encoding="utf-8") as f:
                    f.write(f"# 待复核 {len(failed_reviews)} 条\n\n")
                    for s, z, reason in failed_reviews:
                        f.write(f"[{reason}]\nSRC: {s}\nZH : {z}\n\n")

                elapsed = round(time.time() - t_all, 1)
                report = {
                    "input": cur_src,
                    "output": out_path,
                    "file_sha8": file_sig,
                    "model": os.path.basename(cfg.model_abs_path),
                    "primary_lang": scan.primary_lang,
                    "total_entries": scan.total,
                    "translated_total": changed,
                    "translated_this_run": run_stats["done"],
                    "micro_batch_aligned": f"{run_stats['batch_aligned']}/{run_stats['batch_total']}",
                    "failed_or_fallback": run_stats["failed"],
                    "elapsed_s": elapsed,
                }
                with open(report_path, "w", encoding="utf-8") as f:
                    json.dump(report, f, ensure_ascii=False, indent=2)

                if self.cancel_event.is_set():
                    self._log(f"[已暂停] 已保存断点与阶段性译文 ({changed:,} 条)，下次点击开始翻译自动续跑。")
                    self._set_progress(0.0, f"已暂停并保存断点（累计已翻 {changed:,} 条）")
                elif oneclick_game_dir:
                    self._log(f"[一条龙 3/3] 正在向游戏安装免 MTool 中文补丁: {oneclick_game_dir}")
                    eng, pmsg = install_patch_to_game(out_path, oneclick_game_dir, forced_engine="auto")
                    self._log(f"[一条龙完成:{eng}] {pmsg}")
                    self._set_progress(100.0, f"一条龙汉化完成！已翻译 {changed:,} 条并打好补丁，可直接启动游戏！")
                    self.root.after(
                        0,
                        lambda: messagebox.showinfo(
                            "一条龙汉化完成",
                            f"全程免 MTool 汉化完成！\n\n"
                            f"• 已翻译：{changed:,} 条（耗时 {elapsed:.1f} 秒）\n"
                            f"• {pmsg}\n\n现在直接双击游戏主程序即可玩中文版！",
                        ),
                    )
                else:
                    if cfg.auto_build_patch and cfg.auto_build_patch != "none":
                        pkgs = build_patches_for_output(out_path, engine=cfg.auto_build_patch)
                        for p in pkgs:
                            self._log(f"[补丁包] 已自动生成免 MTool 补丁包: {p}")
                    self._log(f"[完成] 译文已保存: {out_path}（累计 {changed:,} 条，耗时 {elapsed:.1f}s）")
                    self._set_progress(100.0, f"翻译完成！累计 {changed:,} 条，耗时 {elapsed:.1f}s")
                    self.root.after(
                        0,
                        lambda: messagebox.showinfo(
                            "翻译完成",
                            f"已翻译 {changed:,} 条，耗时 {elapsed:.1f} 秒。\n输出位置：{out_path}\n\n现在可在下方第 3 栏直接安装免 MTool 补丁到游戏！",
                        ),
                    )
            except Exception as e:
                self._log(f"[翻译失败] {e}")
                self._set_progress(0.0, f"出错: {e}")
                self.root.after(0, lambda err=str(e): messagebox.showerror("翻译出错", err))
            finally:
                self._set_busy(False)

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()

    # -------------------- 动作 4：安装/导出/卸载补丁 --------------------
    def _install_patch(self):
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择有效的游戏根目录。")
            return
        try:
            json_path = pick_latest_translated_json()
            eng, msg = install_patch_to_game(json_path, game_dir, forced_engine="auto")
            self._log(f"[安装补丁:{eng}] {msg}")
            messagebox.showinfo("补丁安装成功", f"{msg}\n\n直接启动游戏即可体验中文版！")
        except Exception as e:
            self._log(f"[安装补丁失败] {e}")
            messagebox.showerror("补丁安装失败", str(e))

    def _export_patch_pkg(self):
        try:
            json_path = pick_latest_translated_json()
            pkgs = build_patches_for_output(json_path, engine="all")
            for p in pkgs:
                self._log(f"[导出补丁包] {p}")
            messagebox.showinfo("导出成功", "已导出便携补丁包到 50_output\\：\n" + "\n".join(pkgs))
        except Exception as e:
            self._log(f"[导出失败] {e}")
            messagebox.showerror("导出失败", str(e))

    def _uninstall_patch(self):
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择要卸载补丁的游戏根目录。")
            return
        bat = os.path.join(game_dir, "uninstall_zh_patch.bat")
        if not os.path.isfile(bat):
            messagebox.showinfo("未找到卸载脚本", f"在 {game_dir} 下未找到 uninstall_zh_patch.bat。")
            return
        try:
            env = os.environ.copy()
            env["NOPAUSE"] = "1"
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            rc = subprocess.call(["cmd.exe", "/c", bat], env=env, creationflags=flags)
            if rc == 0:
                self._log(f"[卸载成功] 已还原游戏目录: {game_dir}")
                messagebox.showinfo("卸载成功", "已清理中文补丁并恢复游戏原文件。")
            else:
                messagebox.showwarning("卸载异常", f"卸载脚本返回码: {rc}")
        except Exception as e:
            messagebox.showerror("卸载失败", str(e))

    def _request_cancel(self):
        self.cancel_event.set()
        self._log("正在安全停止当前任务并保存断点...")

    def _on_close(self):
        if self.is_busy:
            if not messagebox.askyesno("确认退出", "当前有任务正在运行，确定要停止并退出吗？（已翻进度会自动保存断点）"):
                return
            self.cancel_event.set()
        self.root.destroy()


def main():
    _enable_hidpi()
    root = tk.Tk()
    TranslatorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
