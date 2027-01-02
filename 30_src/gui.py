# -*- coding: utf-8 -*-
"""本地高速游戏翻译基地车（GUI 主界面）"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, scrolledtext, ttk

GITHUB_REPO_URL = "https://github.com/SELER33/LocalGameTranslator"

from .version import APP_VERSION
from .apk_patcher import (
    check_apk_json_match,
    check_target_json_match,
    find_matching_translated_json,
    inspect_apk,
    patch_apk_with_json,
)
from .config import (
    DEFAULT_EXTERNAL_SYSTEM_PROMPT,
    INPUT_DIR,
    LLAMA_DIR,
    LOGS_DIR,
    MODEL_DIR,
    OUTPUT_DIR,
    ROOT,
    WORK_DIR,
    load_config,
    save_config,
)
from .deployer import (
    MODEL_CATALOG,
    MODEL_SELECT_KEYS,
    HardwareInfo,
    check_deploy_location_safety,
    check_ready,
    cleanup_workspace_files,
    deploy_base,
    detect_hardware,
    ensure_base_structure,
    estimate_portable_bytes,
    launch_self_uninstall_script,
    migrate_workspace,
    model_key_from_path,
    pack_workspace_zip,
    resolve_model_key,
    resolve_model_spec,
)
from .detector import scan_entries
from .extractor import (
    detect_extractable_engine,
    extract_from_game_dir,
    inspect_engine_fingerprint,
    resolve_extractable_game_dir,
)
from .generic_loc import (
    DEFAULT_EXCLUDE_NAMES,
    extract_generic_loc,
    inspect_generic_loc_dir,
    rebuild_generic_loc,
    restore_generic_loc_inplace,
)
from .glossary import Glossary, LANG_DISPLAY_ZH
from .memory import load_translation_memory, parse_memory_paths
from .patcher import (
    apply_unity_demosaic_to_game,
    apply_unity_inspector_to_game,
    build_patches_for_output,
    check_translation_match_and_completeness,
    collect_runtime_missing_strings,
    detect_game_engine,
    install_patch_to_game,
    pick_latest_translated_json,
    resolve_game_engine,
    uninstall_patch_from_game,
)
from .proofreader import open_proofreader_window
from .rpgm_save_editor import (
    create_save_snapshot,
    delete_save_snapshot,
    discover_save_files,
    extract_save_summary,
    list_save_snapshots,
    load_rpgm_name_tables,
    load_rpgm_save,
    restore_rpgm_save_backup,
    restore_save_snapshot,
    save_rpgm_save,
    set_save_actor_stats,
    set_save_gold,
    set_save_item_count,
    set_save_switch,
    set_save_variable,
)
from .server import LlamaServer, query_gpu_vram_mb
from .ui_theme import DARK_PALETTE, apply_dark_theme, style_dark_text, style_dark_toplevel
from .joiplay_export import (
    JOIPLAY_OFFICIAL_HOME,
    JOIPLAY_OFFICIAL_PATREON,
    LanShareServer,
    export_for_joiplay,
    inspect_joiplay_game,
    list_lan_ipv4_candidates,
)
from .pure_qr import draw_qr_on_canvas
from .win_to_apk import (
    WIN_TO_APK_EXPERIMENTAL_NOTICE,
    build_apk_from_win_game,
    inspect_win_game_for_apk,
)
from .translator import (
    build_context_map,
    compact_checkpoint,
    find_compatible_previous_outputs,
    handle_external_sensitive_failures,
    load_checkpoint,
    load_checkpoint_with_stats,
    load_speaker_metadata,
    pick_default_input,
    read_checkpoint_model,
    read_report_model,
    read_report_translated_count,
    refine_failed_with_external_api,
    resolve_available_local_model,
    resolve_external_api_key,
    run_batch_async,
    sample_translated_pairs,
    seed_done_map_from_json,
    sha256_file_short,
    test_external_api_connection,
    text_hash,
    write_checkpoint_header,
    write_dict_json_streaming,
)
from .image_inpaint import (
    INPAINT_MODES,
    LAMA_MODEL_SPEC,
    download_inpaint_model,
    is_inpaint_model_ready,
    render_translated_image,
)
from .image_ocr import (
    OCR_MODEL_CATALOG,
    OCR_MODEL_DOWNLOAD_NOTICE,
    OCR_MODEL_SELECT_KEYS,
    SUPPORTED_IMAGE_EXTS,
    WIN_OCR_LANGUAGES,
    OcrTextBlock,
    WindowsOcrLanguageMissingError,
    build_windows_ocr_install_guide,
    copy_image_to_clipboard,
    download_ocr_model,
    find_matching_win_ocr_tag,
    is_ocr_model_ready,
    list_windows_ocr_languages,
    make_tk_preview_png,
    open_windows_language_settings,
    resolve_ocr_model_key,
    run_model_ocr,
    run_windows_ocr,
    save_clipboard_image_to_png,
    translate_ocr_blocks,
    translate_ocr_text,
    win_lang_code_from_tag,
)
from .unity_runtime import (
    DEMOSAIC_KEY_BY_LABEL,
    DEMOSAIC_MODES,
    UNITY_INSPECTOR_KEY_BY_LABEL,
    UNITY_INSPECTOR_MODES,
    detect_installed_demosaic_dlls,
    detect_installed_unity_inspector,
    inspect_unity_game,
)

# 内置说明书与支持类型说明（位于主界面右上角按钮）
USER_MANUAL_TEXT = """按 Ctrl + 1 至 6 切换左侧页面。游戏目录跨页同步，任务进度和运行日志在底部查看。\n\n【一、什么是“基地车模式”？】
本程序采用单文件绿色免安装设计：把本 exe 放进任意空文件夹双击，程序会自动在同级目录展开以下结构，不往 C 盘或系统目录写入垃圾文件：
  • 00_input\\   ：存放待翻译 JSON（支持本工具提取文件及 MTool 导出的 ManualTransFile.json）
  • 10_model\\   ：存放本地翻译模型（HY-MT1.5 / Hy-MT3 1.8B GGUF）
  • 20_env\\     ：存放自动匹配的 llama.cpp 显卡加速引擎
  • 40_work\\    ：按文件哈希隔离的断点缓存（换新游戏绝不串行）
  • 50_output\\  ：输出译文 .zh.json（兼容 MTool 格式）及便携补丁包
  • 60_logs\\    ：运行报告、抽样对照与待复核异常清单

【二、两种使用流程（参照 MTool 思路开发，支持原生全流程与兼容导入）】

  ★ 方式 A：一键全自动汉化（适用 Ren'Py / RPG Maker MV&MZ / Kirikiri / Tyrano / Twine / Wolf / Unity 等）
    第 1 步（仅首次）：在「运行环境」点击部署按钮，自动识别显卡并从最快镜像下载推理引擎与 HY-MT1.5 / Hy-MT3 模型。
    第 2 步：在「游戏汉化」选中「游戏根目录」，直接点击「一键汉化」：
      • 自动提取纯净原文到 00_input\\（自动跳过 Ren'Py 的 tl/ 多语包与 RPG Maker 的插件代码，并生成侧车说话人元数据）；
      • 自动识别游戏第一源语言（英/日等）并高速并发翻译；
      • 翻完自动向游戏目录安装无损中文补丁，并生成 uninstall_zh_patch.bat 一键还原脚本。

  ★ 方式 B：导入外部翻译文件（完整兼容 MTool 导出的 ManualTransFile.json）
    第 1 步：可将 MTool 导出的 ManualTransFile.json（或其他 {原文: 原文} JSON）放入 00_input\\。
    第 2 步：在「文件翻译」选中该 JSON → 点击「开始翻译」（自动跳过西语/已有中文/代码，支持随时停止与断点续跑）。
    第 3 步：译文输出在 50_output\\*.zh.json，既可在「游戏汉化」一键安装为本地无损补丁，也可直接导回 MTool 使用。

  ★ 进阶能力（增量升级 / 上下文增强 / 混合 API / 译文校对热更新）
    • 游戏版本升级迁移：在「文件翻译」「旧版译文复用」中选入旧版 .zh.json，只翻新增与改动句，几秒完成新版汉化；
    • 上下文增强模式：勾选「上下文增强（说话人+前文）」后自动携带说话人与前 2 句上下文，显著改善口吻与人称连贯性；
    • 外部 API 混合模式：点击「外部 API / 混合模式...」可配置 Ollama / 局域网 / 云端 OpenAI 兼容接口，支持仅对本地质检失败的疑难长句做二段精修（hybrid）或全程外接（external）；
    • 译文校对与热更新：点击「游戏汉化」中的「校对与热更新」，按占位符/失败复核/长度异常/关键字快速修改译文，并一键热更新到游戏目录无需重翻；
    • 迁移硬盘 / 打包回收 / 一键卸载：在「运行环境」点击【管理本地文件】打开管理窗口，支持一键跨盘迁移、零压缩打包便携 ZIP 转移包，以及严格白名单安全卸载（默认保留译文与术语表）。

【三、术语表（glossary.json）怎么用？】
点击界面「编辑术语表」即可修改根目录下的 glossary.json：
  {
    "exact": {
      "Start Game": "开始游戏"
    },
    "terms": {
      "Silver Forest": "银色森林"
    }
  }
  • exact：整句完全一致时直接替换，不走模型；
  • terms：句内出现该专有名词时，按 HY-MT1.5 / Hy-MT3 原生格式提示模型统一译法，不会破坏语序。

【四、常见注意事项】
  1. 笔记本电脑翻译前建议插电并切到性能模式，速度会稳定很多。
  2. 如果启动时有大型游戏占着显存，程序会自动降档并发槽保证不崩溃；关掉占显存软件后速度更快。
  3. 本工具内置的 HY-MT1.5 / Hy-MT3 属于专用翻译模型，不缺汉字、支持本地离线无审查翻译、且严格校验 %s/{0}/[name] 等占位符，极少数异常条会自动回退原文并记入 60_logs\\*_review.txt。
"""

ENGINE_GUIDE_TEXT = """【支持的游戏引擎类型与补丁工作原理】

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. Ren'Py 视觉小说引擎（原生直挂 · 无需解包）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 如何判断：游戏根目录下有 game\\ 和 renpy\\ 文件夹（里面常见 .rpa / .rpyc / .rpy 文件）。
• 原文提取：纯 Python 只读解析标准 RPA-2/3 归档（不解压音视频）+ 安全无执行读取 .rpyc AST + 扫描 .rpy，自动跳过 tl\\ 多语包。少数魔改加密 .rpa 可搭配 MTool 导出后导入本工具翻译。
• 补丁原理：
  1) 向 game\\ 写入精简译文词典 zh_patch.json（只含实际译文，不含代码键）与轻量脚本 z_zh_patch.rpy；
  2) 通过 Ren'Py 官方钩子 config.replace_text 与 config.say_menu_text_filter 在文本显示前实时替换为中文，支持外层 {i}...{/i} 标签与多行自动匹配，且与游戏原有钩子链式兼容；
  3) 自动采用完整开源中文字体（霞鹜新晰黑 Plus，33Turbo 自动缓存，离线回退系统黑体）并校验字形完整性，彻底避免英文/日文游戏显示中文出现「□□□」方块。
• 如何还原：双击游戏根目录生成的 uninstall_zh_patch.bat，或直接删除上述 3 个文件即可 100% 恢复原版。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
2. NW.js — RPG Maker MV / MZ 游戏（无损运行时挂钩）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 如何判断：游戏根目录有 package.json + nw.exe / Game.exe，且存在 www\\index.html（MV）或 index.html + js\\rmmz_core.js（MZ）。
• 原文提取：直接解析 www\\data\\*.json 或 data\\*.json 中的对话（401）、说话人（101）、选项（102）、字幕（405）及数据库安全字段，零代码污染、1 秒提取完成。
• 补丁原理：
  1) 自动读取 package.json 的 main 字段精确定位入口 HTML，首次注入时自动备份原文件为 index.html.zh_bak；
  2) 注入单个 zh_patch_nwjs.js，在游戏启动时同步加载 zh_patch.json；
  3) 自动挂钩对话（Game_Message.add）、选项（setChoices）、窗口与转义符（Window_Base）、数据库安全文本字段（角色名/物品/技能/描述/系统术语）以及中文字体兜底；
  4) 绝对不修改原版 data\\*.json，也绝对不碰插件的 note 备注字段，避免触发脚本报错。
• 如何还原：双击游戏根目录生成的 uninstall_zh_patch.bat，会自动恢复原版 index.html.zh_bak 并删除补丁文件。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
3. NW.js — 通用 HTML5 / TyranoBuilder / 独立 Twine HTML
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• 如何判断：NW.js 游戏（含 package.json + index.html），或文件夹内独立的单文件 Twine HTML（含 <tw-storydata>）。
• 原文提取：支持 TyranoBuilder（data\\scenario\\*.ks）与 Twine/SugarCube（<tw-passagedata>）原生提取。
• 补丁原理：
  • TyranoBuilder：专用运行时挂钩 TYRANO.kag（text / glink / ptext / button / chara_ptext），在打字机输出前精准替换为中文；
  • 独立单文件 Twine HTML：自动采用内联词典注入（规避浏览器 file:// CORS 限制）并挂钩 SugarCube :passagerender 事件，原文件备份为 *.zh_bak；
  • 通用 HTML5：DOM MutationObserver + Canvas2D + PIXI.Text + 中文字体回退。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
4. 扩展引擎原生支持（Kirikiri / RPGM XP-VX-Ace / Wolf RPG / Unity）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• Kirikiri / KAG（.ks）：自动识别 UTF-16LE / Shift-JIS / UTF-8 剧本提取，回写保留所有 [l]/[p]/[r]/[ruby] 标签并按清单备份 .zh_bak，支持纯 Python 一键还原。
• RPG Maker XP / VX / VX Ace（.rxdata / .rvdata / .rvdata2）：纯 Python 安全无执行 Ruby Marshal 4.8 解析提取（跳过 @note 与脚本），导出 zh_patch.json + zh_patch_rgss.rb 无损挂钩脚本（不破坏原版二进制数据）。
• Wolf RPG Editor：支持已解包 JSON / WolfTrans dump / .dat & .mps 安全扫描提取，支持 JSON 表无损备份回写与 zh_patch.json 导出。
• Unity（原生二进制提取 + 一键自动部署 BepInEx & XUnity + 黑体锚定）：
  1) 原文提取：纯 Python 直接只读解包 UnityFS（Addressables .bundle / data.unity3d）与 SerializedFile（resources.assets / sharedassets*.assets / level*，兼容 Unity 6）中的 TextAsset、TMP_Text、MonoBehaviour，并自动扫描 Mono Assembly-CSharp.dll 与 IL2CPP global-metadata.dat 兜底；
  2) 自动部署补丁：自动识别 Mono / IL2CPP、x64 / x86 与 Unity 引擎版本号，按需拉取经 SHA-256 强校验的官方 BepInEx（5.4.23.6 / 6.0.0-be.794 IL2CPP）与 XUnity.AutoTranslator 5.6.4 缓存到 20_env\\unity_runtime\\，自动保留已有 Mod；
  3) 纯离线黑体配置：自动生成纯离线 AutoTranslatorConfig.ini（Endpoint 留空不联网），将 UGUI（OverrideFont=SimHei）与 TextMeshPro（FallbackFontTextMeshPro=SimHei 或 20_env\\fonts 中匹配版本的黑体 TMP 资源包）统一锚定黑体，并写入 BepInEx\\Translation\\zh\\Text\\_LocalGameTranslator.txt；
  4) 可选 Unity 实时去码插件（UniversalUnityDemosaics v1.7）：默认关闭，可在「游戏工具」下拉按需选用（Mono 支持 6 种模式一键热切换，IL2CPP 自动匹配 net6 版），仅按需从上游官方源经 SHA-256 校验缓存至 20_env\\unity_runtime\\（不内置仓库或 EXE）；仅对实时渲染叠加的马赛克有效，对 2D 原图写死像素无效；
  5) 精准清单一键卸载：所有新增文件（含 BepInEx、XUnity、字体包与可选去码插件）及配置备份均记录在 zh_patch_manifest.json，点击「卸载补丁」仅删除本工具新增文件并还原配置，不伤及玩家原有 Mod。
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


def compute_fitted_window_size(
    req_w: int,
    req_h: int,
    scr_w: int,
    scr_h: int,
    min_w: int,
    min_h: int,
    pad_w: int = 44,
    pad_h: int = 32,
) -> tuple[int, int]:
    max_w = max(480, scr_w - 60)
    max_h = max(360, scr_h - 80)
    fit_w = min(max(min_w, req_w + pad_w), max_w)
    fit_h = min(max(min_h, req_h + pad_h), max_h)
    return int(fit_w), int(fit_h)


def _measure_min_horizontal_width(widget: tk.Misc) -> int:
    max_w = 0
    try:
        children = widget.winfo_children()
    except Exception:
        return 0
    row_sum = 0
    horiz_count = 0
    for child in children:
        try:
            if child.winfo_manager() == "pack":
                info = child.pack_info()
                if str(info.get("side", "")) in ("left", "right"):
                    horiz_count += 1
                    padx = info.get("padx", 0)
                    if isinstance(padx, (tuple, list)):
                        px_total = sum(int(float(p)) for p in padx)
                    else:
                        try:
                            px_total = sum(int(float(p)) for p in str(padx).split())
                        except Exception:
                            px_total = 0
                    row_sum += int(child.winfo_reqwidth()) + max(8, px_total)
        except Exception:
            pass
        if isinstance(child, (ttk.Frame, tk.Frame, ttk.LabelFrame, ttk.Notebook)):
            sub_w = _measure_min_horizontal_width(child)
            if sub_w > max_w:
                max_w = sub_w
    if horiz_count >= 2 and row_sum > max_w:
        max_w = row_sum
    return max_w


def get_app_icon_path() -> str | None:
    cand = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "app_icon.ico")
    return cand if os.path.isfile(cand) else None


def _apply_app_icon(root: tk.Tk) -> bool:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LocalGameTranslator.App")
        except Exception:
            pass
    ico = get_app_icon_path()
    if not ico:
        return False
    try:
        root.iconbitmap(default=ico)
        return True
    except Exception:
        return False


import hashlib
from pathlib import Path


def project_key(path):
    return os.path.normcase(os.path.realpath(path)) if path else ""


def output_id(src, game, signature):
    stem = re.sub(r"[^\w\-]+", "_", Path(src).stem).strip("_")[:80] or "input"
    key = hashlib.sha256(project_key(game or src).encode()).hexdigest()[:12]
    return f"{stem}_{key}_{signature}"


def read_dictionary(path):
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or not data or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("请选择非空的原文与译文字符串字典 JSON。")
    return data


def redact(text):
    text = re.sub(r"(?i)(bearer\s+|(?:api[_-]?key|token|password)\s*[:=]\s*)[^\s&,]+", r"\1***", text)
    for directory in (ROOT, os.path.expanduser("~")):
        text = re.sub(re.escape(directory).replace("\\\\", r"[\\/]"), "<目录>", text, flags=re.I)
    return text


def enable(widget, flag):
    widget.state(["!disabled" if flag else "disabled"])


def freeze(widget, busy):
    for child in widget.winfo_children():
        if isinstance(child, (ttk.Entry, ttk.Checkbutton, ttk.Radiobutton, ttk.Button)):
            if busy:
                child.was_disabled = child.instate(["disabled"])
            enable(child, not busy and not getattr(child, "was_disabled", False))
        freeze(child, busy)


class TranslatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"LocalGameTranslator  {APP_VERSION}    |    本地游戏翻译")
        _apply_app_icon(self.root)
        self.root.geometry("1020x640")
        self.root.minsize(820, 520)

        self.hw: HardwareInfo | None = None
        self.worker_thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.is_busy = False

        self._detected_generic_loc = False
        self._generic_loc_win: tk.Toplevel | None = None
        self._generic_loc_state: dict[str, str] = {
            "dir": "",
            "extracted_json": "",
            "loc_map": "",
            "zh_json": "",
        }
        self._generic_loc_widgets: dict[str, object] = {}

        ensure_base_structure()
        self.cfg = load_config()

        self._projects = {}
        self._recent = []
        self._project = ""
        self._plugin_project = None
        self._bound = ""
        self._engine = ""
        self._unity_info = None
        self._offsets = {}
        self._generation = 0
        self._guards = []
        self._allowed = {}
        self._closing = False
        self._session_log = Path(LOGS_DIR) / (time.strftime("ui_%Y%m%d_%H%M%S") + f"_{os.getpid()}.log")
        self._return_page = None
        self._setup_style()
        self._build_ui()
        self._toggle_log()
        self._apply_min_window_size()
        self._init_state_async()
        def cancel_callbacks(event):
            if event.widget is self.root:
                for token in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                    self.root.after_cancel(token)
        self.root.bind("<Destroy>", cancel_callbacks, add="+")
        self._sync_controls()
        self._install_drop()
        self.root.bind("<Control-o>", lambda e: None if self.is_busy else (self._browse_input() if self._screen == 1 else self._browse_game_dir()))
        self.root.bind("<Escape>", lambda e: self._request_cancel() if self.is_busy and self._mode in ("translate","deploy") else None)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_min_window_size(self, grow_only: bool = False):
        self.root.update_idletasks()
        req_w = self.root.winfo_reqwidth()
        req_h = self.root.winfo_reqheight()
        scr_w = self.root.winfo_screenwidth()
        scr_h = self.root.winfo_screenheight()

        try:
            dpi_scale = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0)
        except Exception:
            dpi_scale = 1.0
        pages = getattr(self, "_pages", ())
        max_page_row_w = max((_measure_min_horizontal_width(p) for p in pages), default=0)
        max_page_h = max((p.winfo_reqheight() for p in pages), default=int(round(260 * dpi_scale)))
        sidebar = getattr(self, "_sidebar", None)
        sidebar_w = int(sidebar.winfo_reqwidth()) if sidebar is not None else int(round(190 * dpi_scale))
        header = getattr(self, "_header", None)
        footer = getattr(self, "_footer", None)
        top_h = int(header.winfo_reqheight()) + int(round(36 * dpi_scale)) if header is not None else int(round(80 * dpi_scale))
        foot_h = int(footer.winfo_reqheight()) if footer is not None else int(round(180 * dpi_scale))
        needed_h = max_page_h + top_h + foot_h + int(round(16 * dpi_scale))

        cur_min_w, cur_min_h = self.root.minsize()
        base_w = max(
            int(round(1000 * dpi_scale)),
            req_w + int(round(40 * dpi_scale)),
            sidebar_w + max_page_row_w + int(round(68 * dpi_scale)),
            cur_min_w if grow_only else 0,
        )
        base_h = max(
            int(round(520 * dpi_scale)),
            min(int(round(560 * dpi_scale)), needed_h),
            cur_min_h if grow_only else 0,
        )
        min_w = min(base_w, max(800, scr_w - 40))
        min_h = min(base_h, max(480, scr_h - 60))

        self.root.minsize(min_w, min_h)
        if not grow_only:
            init_w = min(max(min_w, int(round(1020 * dpi_scale))), max(800, scr_w - 40))
            init_h = min(max(min_h, needed_h), max(520, scr_h - 60))
            self.root.geometry(f"{init_w}x{init_h}")
            if hasattr(self, "_sync_body_height"):
                self.root.after_idle(self._sync_body_height)
        else:
            cur_w = self.root.winfo_width()
            cur_h = self.root.winfo_height()
            if cur_w < min_w or cur_h < min_h:
                self.root.geometry(f"{max(cur_w, min_w)}x{max(cur_h, min_h)}")

    def _fit_dialog_window(self, win: tk.Toplevel, min_w: int, min_h: int, grow_only: bool = False):
        win.update_idletasks()
        try:
            dpi_scale = max(1.0, float(win.winfo_fpixels("1i")) / 96.0)
        except Exception:
            dpi_scale = 1.0
        scale = dpi_scale if dpi_scale > 1.05 else 1.0
        row_w = _measure_min_horizontal_width(win)
        eff_req_w = max(win.winfo_reqwidth(), row_w + int(round(48 * scale)))
        fit_w, fit_h = compute_fitted_window_size(
            eff_req_w,
            win.winfo_reqheight(),
            win.winfo_screenwidth(),
            win.winfo_screenheight(),
            min_w=int(round(min_w * scale)),
            min_h=int(round(min_h * scale)),
            pad_w=int(round(48 * scale)),
            pad_h=int(round(36 * scale)),
        )
        if grow_only:
            max_w = max(480, win.winfo_screenwidth() - 60)
            max_h = max(360, win.winfo_screenheight() - 80)
            cur_min_w, cur_min_h = win.minsize()
            new_min_w = min(max(cur_min_w, fit_w), max_w)
            new_min_h = min(max(cur_min_h, fit_h), max_h)
            win.minsize(new_min_w, new_min_h)
            cur_w = win.winfo_width()
            cur_h = win.winfo_height()
            if cur_w < new_min_w or cur_h < new_min_h:
                win.geometry(f"{max(cur_w, new_min_w)}x{max(cur_h, new_min_h)}")
            return

        win.minsize(fit_w, fit_h)
        win.resizable(True, True)
        try:
            rx = self.root.winfo_rootx()
            ry = self.root.winfo_rooty()
            rw = max(self.root.winfo_width(), fit_w)
            rh = max(self.root.winfo_height(), fit_h)
            x = max(20, min(rx + (rw - fit_w) // 2, win.winfo_screenwidth() - fit_w - 20))
            y = max(20, min(ry + (rh - fit_h) // 2, win.winfo_screenheight() - fit_h - 40))
            win.geometry(f"{fit_w}x{fit_h}+{x}+{y}")
        except Exception:
            win.geometry(f"{fit_w}x{fit_h}")

    def _setup_style(self):
        apply_dark_theme(self.root)

    def _build_ui(self):
        style = ttk.Style(self.root)
        face = "Microsoft YaHei UI"
        rail = "#121923"
        style.configure("Rail.TFrame", background=rail)
        style.configure("Rail.TLabel", background=rail, foreground="#91A7C3", font=(face, 9))
        style.configure("Brand.TLabel", background=rail, foreground="#F1F6FF", font=(face, 14, "bold"))
        style.configure("Rule.TFrame", background="#364250")
        style.configure("Nav.TButton", anchor="w", padding=(14, 11), font=(face, 10),
                        background=rail, foreground="#C4D1E1", borderwidth=0, relief="flat")
        style.map("Nav.TButton", background=[("pressed", "#194875"), ("selected", "#203F61"),
                  ("active", "#1D2C3D"), ("!active", rail)],
                  foreground=[("selected", "#FFFFFF"), ("!selected", "#C4D1E1")])
        style.configure("Page.TLabel", font=(face, 16, "bold"), foreground="#EFF5FD")
        style.configure("Section.TLabel", font=(face, 10, "bold"), foreground="#ACCAEF")
        style.configure("Desk.TEntry", padding=(8, 7))
        style.configure("Desk.TCombobox", padding=(6, 5))
        self._actions = []
        self._hardware_edited = False
        self._pages = []
        self._nav = []
        self._screen = 0
        self._detect_job = None
        self._follow = tk.BooleanVar(value=True)
        self._log_open = True

        def row(parent, pad=0):
            f = ttk.Frame(parent)
            f.pack(fill="x", pady=(pad, 0))
            return f

        def rule(parent):
            ttk.Frame(parent, style="Rule.TFrame", height=1).pack(fill="x", pady=8)

        def action(parent, label, cmd, kind="", side="left", lock=True):
            button = ttk.Button(parent, text=label, command=cmd, cursor="hand2",
                                style=(kind + "." if kind else "") + "TButton")
            button.pack(side=side, padx=(0, 7) if side == "left" else (7, 0))
            if lock:
                self._actions.append(button)
            return button

        def caption(parent, label):
            ttk.Label(parent, text=label, style="Section.TLabel", font=(face, 10, "bold")).pack(anchor="w", pady=(0, 6))

        def hint(parent, label):
            ttk.Label(parent, text=label, style="Sub.TLabel", wraplength=640).pack(anchor="w", pady=(5, 0))

        def entry(parent, variable, browse, label, clear=False):
            line = row(parent)
            action(line, label, browse, side="right")
            if clear:
                action(line, "清除", lambda: variable.set(""), side="right")
            field = (ttk.Combobox(line, textvariable=variable, style="Desk.TCombobox", width=18,
                                  postcommand=lambda: field.configure(values=self._recent))
                     if variable is self.game_dir_var else ttk.Entry(line, textvariable=variable, style="Desk.TEntry", width=18))
            field.bind("<MouseWheel>", lambda e: "break")
            self._tip(field, variable.get)
            field.pack(side="left", fill="x", expand=True)
            self._actions.append(field)
            return field

        def choice(parent, variable, values, width):
            box = ttk.Combobox(parent, textvariable=variable, values=values, state="readonly",
                               width=width, style="Desk.TCombobox")
            box.pack(side="left", padx=(6, 14))
            box.bind("<MouseWheel>", lambda event: "break")
            self._actions.append(box)
            return box

        def check(parent, label, variable):
            box = ttk.Checkbutton(parent, text=label, variable=variable, cursor="hand2")
            box.pack(side="left", padx=(0, 10))
            self._actions.append(box)
            return box

        self._sidebar = sidebar = ttk.Frame(self.root, style="Rail.TFrame", padding=(10, 18))
        sidebar.pack(side="left", fill="y")
        ttk.Label(sidebar, text="游戏翻译", style="Brand.TLabel", font=(face, 14, "bold")).pack(anchor="w", padx=12)
        ttk.Label(sidebar, text="LocalGameTranslator", style="Rail.TLabel").pack(anchor="w", padx=12)
        ttk.Label(sidebar, text=f"v{APP_VERSION}", style="Rail.TLabel").pack(anchor="w", padx=12, pady=(2, 20))
        self._main = main = ttk.Frame(self.root, padding=(20, 12, 20, 10))
        main.pack(side="left", fill="both", expand=True)
        self._header = header = row(main)
        action(header, "打开输出目录", lambda: _open_path(os.path.dirname(self._bound) if self._bound else OUTPUT_DIR), side="right", lock=False)

        self._heading = ttk.Label(header, style="Page.TLabel", font=(face, 16, "bold"))
        self._heading.pack(side="left")
        self._project_label = ttk.Label(header, text="未选择游戏", style="Sub.TLabel", width=1)
        self._project_label.pack(side="left", padx=14, fill="x", expand=True)
        self._tip(self._project_label, lambda: self.game_dir_var.get() + "\n" + self._bound)
        rule(main)

        body = ttk.Frame(main)
        body.pack(side="top", fill="x")
        self._canvas = canvas = tk.Canvas(body, background=style.lookup("TFrame", "background"),
                                           highlightthickness=0, width=1, height=1)
        self._body_scroll = scroll = ttk.Scrollbar(body, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="x", expand=True)
        self._host = host = ttk.Frame(canvas, padding=(0, 0, 6, 0))
        self._canvas_node = node = canvas.create_window(0, 0, anchor="nw", window=host)

        self._footer = footer = ttk.Frame(main)
        footer.pack(side="top", fill="both", expand=True)
        ttk.Frame(footer, style="Rule.TFrame", height=1).pack(fill="x", pady=(8, 0))
        self.status_var = tk.StringVar(value="就绪")
        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(8, 6))
        status = row(footer)
        self.btn_stop = action(status, "停止并保存断点", self._request_cancel, "Danger", "right", False)
        self.btn_cancel_deploy = action(status, "取消任务", self._request_cancel, "Danger", "right", False)
        for w in (self.btn_stop, self.btn_cancel_deploy):
            w.pack_forget()
            w.configure(state="disabled")
        self._pct = ttk.Label(status, text="0%", style="Section.TLabel")
        self._pct.pack(side="left", padx=(0, 10))
        self._status = ttk.Label(status, textvariable=self.status_var, width=1)
        self._status.pack(fill="x", expand=True, side="left")
        self._tip(self._status, self.status_var.get)
        self._log_bar = bar = row(footer, 6)
        self._toggle = action(bar, "收起日志", self._toggle_log, lock=False)
        action(bar, "错误", self._errors, side="right", lock=False)
        self._latest = ttk.Label(bar, style="Sub.TLabel", width=1)
        self._copy_button = action(bar, "复制日志", self._copy_log, side="right", lock=False)
        ttk.Checkbutton(bar, text="跟随最新", variable=self._follow, cursor="hand2").pack(side="right")
        self._latest.pack(side="left", fill="x", expand=True)
        self.log_box = scrolledtext.ScrolledText(footer, height=6, width=20, wrap=tk.WORD,
            state=tk.DISABLED, font=("Consolas", 9), padx=8, pady=5)
        style_dark_text(self.log_box, readonly=True)
        self.log_box.tag_configure("error", foreground="#F79C94")
        self.log_box.tag_configure("warn", foreground="#E9C47D")
        self.log_box.tag_configure("ok", foreground="#8DD6B4")
        self.log_box.vbar.pack_forget()
        log_scroll = ttk.Scrollbar(self.log_box.frame, command=self.log_box.yview)
        log_scroll.pack(side="right", fill="y", before=self.log_box._w)
        self.log_box.configure(yscrollcommand=log_scroll.set)
        self.log_box.pack(fill="both", expand=True, pady=(6, 0))

        self._last_canvas_h = -1
        self._last_canvas_w = -1

        def resize(event=None):
            self._sync_body_height()

        canvas.bind("<Configure>", resize)
        host.bind("<Configure>", resize)
        main.bind("<Configure>", resize)
        def wheel(event):
            if (str(event.widget).startswith(str(host)) or event.widget is canvas) and scroll.winfo_manager():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        self.root.bind("<MouseWheel>", wheel, add="+")
        def reveal(event):
            if str(event.widget).startswith(str(host)) and scroll.winfo_manager():
                top = event.widget.winfo_rooty() - host.winfo_rooty()
                bottom = top + event.widget.winfo_height()
                h = canvas.winfo_height()
                if top < canvas.canvasy(0) or bottom > canvas.canvasy(h):
                    canvas.yview_moveto(max(0, top - h // 3) / max(1, host.winfo_height()))
        self.root.bind("<FocusIn>", reveal, add="+")
        self._titles = ("游戏汉化", "文件翻译", "Android 打包", "游戏工具", "图片识别", "运行环境")
        self._ocr_page_idx = 4
        self._env_page_idx = 5
        for i, title in enumerate(self._titles):
            self._pages.append(ttk.Frame(host))
            line = ttk.Frame(sidebar, style="Rail.TFrame")
            line.pack(fill="x", pady=2)
            mark = tk.Frame(line, width=3, bg=rail)
            mark.pack(side="left", fill="y")
            btn = ttk.Button(line, style="Nav.TButton", text=f"0{i+1}    {title}", cursor="hand2",
                             command=lambda n=i: self._show_page(n))
            btn.pack(fill="x", expand=True)
            self._nav.append((btn, mark))
            btn.bind("<Return>", lambda e, n=i: self._show_page(n))
            self.root.bind(f"<Control-Key-{i+1}>", lambda e, n=i: self._show_page(n))
        help_menu = tk.Menu(sidebar, tearoff=False)
        for label, content in (("使用说明书", USER_MANUAL_TEXT), ("支持的游戏类型", ENGINE_GUIDE_TEXT)):
            help_menu.add_command(label=label,command=lambda a=label,b=content:self._show_doc_window(a,b))
        help_menu.add_separator()
        help_menu.add_command(label="来源", command=self._show_source_dialog)
        self._help_menu = help_menu
        help_btn = ttk.Button(sidebar,text="帮助与支持",style="Nav.TButton",command=lambda:help_menu.tk_popup(help_btn.winfo_rootx(),help_btn.winfo_rooty()))
        help_btn.pack(side="bottom",fill="x")
        game, trans, apk, tools, ocr, env = self._pages
        self.game_dir_var = tk.StringVar()
        self.ue_aes_key_var = tk.StringVar(value="")
        self.engine_hint_var = tk.StringVar(value="选择游戏所在文件夹，自动识别引擎和可用操作。")
        self.include_cheat_box_var = tk.BooleanVar(value=False)
        self.unity_auto_rt_var = tk.BooleanVar(value=True)
        for page in (game, tools):
            caption(page, "游戏目录")
            field = entry(page, self.game_dir_var, self._browse_game_dir, "选择文件夹")
            if page is game:
                self._game_field = field
            hint_lbl = ttk.Label(page, textvariable=self.engine_hint_var, style="Sub.TLabel",
                                 wraplength=630)
            hint_lbl.pack(anchor="w", pady=(5, 0))
            if page is game:
                self._game_hint_lbl = hint_lbl
                self._ue_aes_row = ttk.Frame(game)
                ttk.Label(self._ue_aes_row, text="UE AES Key（仅内存）：", style="Sub.TLabel").pack(side="left", padx=(0, 6))
                self._ue_aes_ent = ttk.Entry(self._ue_aes_row, textvariable=self.ue_aes_key_var, show="*", width=36)
                self._ue_aes_ent.pack(side="left", fill="x", expand=True, padx=(0, 6))
                ttk.Button(self._ue_aes_row, text="重新检测", command=lambda: self._inspect_selected_game(background=True)).pack(side="left")
                self._generic_jump_row = ttk.Frame(game)
                self.btn_jump_generic = ttk.Button(
                    self._generic_jump_row,
                    text="打开语言包工具",
                    style="Primary.TButton",
                    cursor="hand2",
                    command=self._jump_to_generic_loc,
                )
                self.btn_jump_generic.pack(side="left", padx=(0, 8))
                ttk.Label(
                    self._generic_jump_row,
                    text="提取 → 翻译 → 导出或回填",
                    style="Sub.TLabel",
                ).pack(side="left")
            rule(page)
        caption(game, "提取与翻译")
        actions = row(game)
        self.btn_oneclick_all = action(actions, "一键汉化", self._start_oneclick_pipeline, "Primary")
        self.btn_extract = action(actions, "仅提取原文 JSON", self._start_extract_only, "Secondary")
        self._game_actions = actions
        quick = ttk.Frame(game)
        def show_settings():
            if quick.winfo_manager():
                quick.pack_forget()
            else:
                quick.pack(fill="x", after=actions, pady=5)
        action(actions, "翻译设置", show_settings, lock=False)
        self._summary = tk.StringVar()
        ttk.Label(game, textvariable=self._summary, style="Sub.TLabel", wraplength=610).pack(anchor="w", pady=5)
        self.chk_cheat_box = check(row(game, 9), "附带 RPG 数据修改箱（MV / MZ / Twine / Ren’Py）", self.include_cheat_box_var)
        self.chk_unity_auto_rt = check(row(game, 5), "Unity 自动部署 BepInEx + XUnity", self.unity_auto_rt_var)
        self.font_scale_var = tk.StringVar(value="100%")
        self.collect_missing_var = tk.BooleanVar(value=False)
        patch_opts = row(game, 5)
        ttk.Label(patch_opts, text="字号缩放").pack(side="left")
        choice(patch_opts, self.font_scale_var, ("100%", "95%", "90%", "85%", "80%"), 6)
        check(patch_opts, "收集运行时漏翻词条", self.collect_missing_var)
        rule(game)
        caption(game, "译文与补丁")
        patches = row(game)
        self.btn_install_patch = action(patches, "安装中文补丁", self._install_patch, "Secondary")
        action(patches, "校对与热更新", self._open_proofreader)
        self.btn_collect_missing = action(patches, "收集漏翻", self._collect_missing_strings)
        self.btn_export = action(patches, "导出补丁包", self._export_patch_pkg)
        self.btn_remove = action(patches, "卸载补丁", self._uninstall_patch, "Danger", "right")
        self.input_var = tk.StringVar()
        self.reuse_tm_var = tk.StringVar(value=self.cfg.reuse_memory_path or "")
        caption(trans, "待翻译的 JSON 文件")
        self._input_entry = entry(trans, self.input_var, self._browse_input, "选择文件")
        self._preview = tk.StringVar(value="支持拖入 JSON 文件")
        ttk.Label(trans, textvariable=self._preview, style="Sub.TLabel", wraplength=620).pack(anchor="w", pady=4)
        tm = ttk.Frame(trans)
        toggle = row(trans)
        def fold_memory():
            if tm.winfo_manager():
                tm.pack_forget()
            else:
                tm.pack(fill="x", after=toggle)
        action(toggle, "旧译文复用", fold_memory, lock=False)
        entry(tm, self.reuse_tm_var, self._browse_reuse_tm, "选择旧译文", True)
        if self.reuse_tm_var.get():
            fold_memory()
        self._restart = tk.BooleanVar()
        check(toggle, "重新翻译（保留旧断点备份）", self._restart)
        rule(trans)
        opts = row(trans)
        self.lang_var = tk.StringVar(value=self.cfg.source_lang or "auto")
        ttk.Label(opts, text="源语言").pack(side="left")
        languages = {code: f"{LANG_DISPLAY_ZH.get(code, '自动')} {code}" for code in ("auto","en","ja","ko","ru","es","fr","de","pt","it")}
        display = tk.StringVar(value=languages.get(self.lang_var.get(), self.lang_var.get()))
        language = choice(opts, display, tuple(languages.values()), 12)
        language.bind("<<ComboboxSelected>>", lambda e: self.lang_var.set(display.get().split()[-1]))
        self.lang_var.trace_add("write", lambda *_: display.set(languages.get(self.lang_var.get(), self.lang_var.get())))
        self.skip_sec_var = tk.BooleanVar(value=self.cfg.skip_secondary_languages)
        self.context_mode_var = tk.BooleanVar(value=bool(self.cfg.context_mode))
        check(opts, "仅翻第一语言", self.skip_sec_var)
        self._tip(check(opts, "上下文增强", self.context_mode_var), lambda: "参考相邻对白和角色名，可能增加耗时与用量。")
        selector = choice(quick, display, tuple(languages.values()),12)
        selector.bind("<<ComboboxSelected>>",lambda e: self.lang_var.set(display.get().split()[-1]))
        check(quick,"仅翻第一语言",self.skip_sec_var)
        check(quick,"上下文增强",self.context_mode_var)
        action(quick,"推理通道",self._open_api_dialog)
        api = row(trans, 10)
        self.btn_api_cfg = action(api, "外部 API / 混合模式", self._open_api_dialog)
        self.api_mode_lbl_var = tk.StringVar(value=self._format_api_mode_label())
        ttk.Label(api, textvariable=self.api_mode_lbl_var, style="Sub.TLabel").pack(side="left")
        rule(trans)
        run = row(trans)
        self.btn_translate = action(run, "开始翻译", self._start_translate, "Primary")
        self.btn_scan = action(run, "仅扫描语种", self._start_scan_only, "Secondary")
        action(run, "编辑术语表", self._glossary)
        action(run, "校对译文", self._open_proofreader)
        modes = row(apk)
        self.btn_patch_apk = action(modes, "注入到 APK", self._open_apk_patch_dialog, "Primary")
        self.btn_win_to_apk = action(modes, "Win 版转 APK (实验性)...", self._open_win_to_apk_dialog)
        self._tip(self.btn_win_to_apk, lambda: WIN_TO_APK_EXPERIMENTAL_NOTICE)
        self.btn_joiplay_export = action(modes, "JoiPlay 手机直玩...", self._open_joiplay_export_dialog)
        self._android = row(apk, 8)
        self._android_forms = {}

        self._open_apk_patch_dialog()
        self.btn_save_editor = action(row(tools), "RPG 存档修改箱...", self._open_rpgm_save_editor_dialog, "Primary")
        hint(tools, "离线编辑 MV / MZ 存档，保存前自动备份 .orig.bak。")
        rule(tools)
        caption(tools, "小众 / 自研引擎（通用明文 / 语言包）")
        self.btn_generic_loc = action(row(tools), "通用明文 / 语言包工具...", self._open_generic_loc_dialog, "Primary")
        hint(tools, "支持 .json / .csv / .po / .ini / .xml / .yaml 与 .scene / .yarn 剧本；可导出独立中文 .zip 语言包或原地无损回写。")
        rule(tools)
        caption(tools, "Unity 插件")
        for title, values, cb, btn, callback in (
            ("实时去码", [v[1] for v in DEMOSAIC_MODES], "unity_demosaic_cb", "btn_apply_demosaic", self._apply_unity_demosaic),
            ("数值检查器", [v[1] for v in UNITY_INSPECTOR_MODES], "unity_inspector_cb", "btn_apply_inspector", self._apply_unity_inspector)):
            line = row(tools, 6)
            ttk.Label(line, text=title, width=10).pack(side="left")
            var = tk.StringVar(value=values[0])
            setattr(self, cb.replace("_cb", "_var"), var)
            setattr(self, cb, choice(line, var, values, 32))
            setattr(self, btn, action(line, "应用 / 切换", callback, "Secondary"))
        self._plugin_hint = tk.StringVar(value="选择 Unity 游戏后可用")
        ttk.Label(tools, textvariable=self._plugin_hint, style="Sub.TLabel",wraplength=610).pack(anchor="w",pady=4)
        for v in (self.unity_demosaic_var,self.unity_inspector_var):
            v.trace_add("write", self._plugin_state)
        self.game_dir_var.trace_add("write", self._on_game_dir_changed)
        self._build_ocr_page(ocr, row, rule, action, caption, hint, choice)
        caption(env, "硬件与模型")
        self.ready_lbl = ttk.Label(env, text="检测中…", style="Warn.TLabel")
        self.ready_lbl.pack(anchor="w")
        self.hw_var = tk.StringVar(value="正在检测本机显卡…")
        self.hw_sub_var = tk.StringVar()
        ttk.Label(env, textvariable=self.hw_var).pack(anchor="w", pady=(9, 3))
        ttk.Label(env, textvariable=self.hw_sub_var, style="Sub.TLabel", wraplength=610).pack(anchor="w")
        rule(env)
        config = row(env)
        self.backend_var = tk.StringVar(value=self.cfg.backend)
        self.quant_var = tk.StringVar(value=model_key_from_path(self.cfg.model_path) or MODEL_SELECT_KEYS[0])
        ttk.Label(config, text="加速后端").pack(side="left")
        self.backend_cb = choice(config, self.backend_var, ("cuda","vulkan","cpu"), 9)
        ttk.Label(config, text="本地模型").pack(side="left")
        self.quant_cb = choice(config, self.quant_var, MODEL_SELECT_KEYS, 22)
        for box in (self.backend_cb, self.quant_cb):
            box.bind("<<ComboboxSelected>>", lambda e: setattr(self, "_hardware_edited", True))
        from .turbo_dl import find_existing_33turbo, TURBO_VERSION
        turbo_row = row(env, 10)
        turbo_text = tk.StringVar()
        def refresh_turbo():
            hit = find_existing_33turbo()
            status = "已校验" if hit else "待按需下载，可回退内置通道"
            turbo_text.set(f"33Turbo {TURBO_VERSION}  ·  {status}")
        action(turbo_row, "校验下载引擎", refresh_turbo)
        ttk.Label(turbo_row, textvariable=turbo_text, style="Sub.TLabel").pack(side="left")
        self._refresh_turbo = refresh_turbo
        refresh_turbo()
        deploy = row(env, 10)
        self.btn_deploy = action(deploy, "部署运行环境", self._start_deploy, "Primary")
        action(deploy, "重新检查", lambda: (self._refresh_ready_badge(*check_ready()), self._refresh_turbo(), self._space()))
        action(deploy, "修复 / 更新引擎", lambda:self._start_deploy(True))
        self._space_label = tk.StringVar()
        ttk.Label(env,textvariable=self._space_label,style="Sub.TLabel",wraplength=620).pack(anchor="w",pady=5)
        for variable in (self.backend_var,self.quant_var):
            variable.trace_add("write", self._space)
        self._space()
        rule(env)
        self.btn_manage_base = action(row(env), "管理本地文件", self._on_manage_base_click)
        hint(env, f"工作目录 {ROOT}")
        self._vars = (self.input_var, self.reuse_tm_var, self.include_cheat_box_var, self.unity_auto_rt_var,
                      self.unity_demosaic_var, self.unity_inspector_var, self.lang_var, self.skip_sec_var, self.context_mode_var)
        self._defaults = ("", "", False, True, DEMOSAIC_MODES[0][1], UNITY_INSPECTOR_MODES[0][1],
                          self.lang_var.get(), self.skip_sec_var.get(), self.context_mode_var.get())
        def summary(*_):
            self._summary.set("  ·  ".join((display.get(), self.api_mode_lbl_var.get(),
                "主语言" if self.skip_sec_var.get() else "多语言", "上下文开" if self.context_mode_var.get() else "上下文关")))
        for var in (*self._vars[6:], self.api_mode_lbl_var, display):
            var.trace_add("write", summary)
        summary()
        self.input_var.trace_add("write", self._preview_input)
        self._restart.trace_add("write", lambda *_: self.btn_translate.configure(text="重新翻译" if self._restart.get() else "继续翻译" if getattr(self, "_has_checkpoint", False) else "开始翻译"))
        for i, (button, _) in enumerate(self._nav):
            self._tip(button, lambda i=i: f"Ctrl + {i+1}   ·   Ctrl + O 选择文件或目录")
        self._show_page(0)
        self._nav[self._env_page_idx][0].configure(width=16)
        self._canvas.bind("<Configure>", self._fit_page_text, add="+")

    def _sync_body_height(self):
        canvas = self._canvas
        host = self._host
        scroll = self._body_scroll
        main = self._main
        cw = canvas.winfo_width()
        if cw > 1 and cw != self._last_canvas_w:
            self._last_canvas_w = cw
            canvas.itemconfigure(self._canvas_node, width=cw)
        req_h = max(1, host.winfo_reqheight())
        avail_h = main.winfo_height()
        if avail_h > 200:
            top_h = self._header.winfo_height() + 38
            if self._log_open:
                bar_h = self.progress.winfo_reqheight() + self._status.winfo_reqheight() + self._log_bar.winfo_reqheight() + 32
                min_footer = max(130, bar_h + 72)
            else:
                min_footer = max(72, self._footer.winfo_reqheight())
            max_body_h = max(140, avail_h - top_h - min_footer)
            target_h = max(1, min(req_h, max_body_h))
        else:
            target_h = req_h
        if target_h != self._last_canvas_h:
            self._last_canvas_h = target_h
            canvas.configure(height=target_h)
        canvas.configure(scrollregion=(0, 0, max(1, cw), req_h))
        if req_h > target_h + 1:
            if not scroll.winfo_manager():
                scroll.pack(side="right", fill="y")
        else:
            if scroll.winfo_manager():
                scroll.pack_forget()
            canvas.yview_moveto(0)

    def _fit_page_text(self, event):
        for page in self._pages:
            for child in page.winfo_children():
                if isinstance(child, ttk.Label) and child.cget("style") == "Sub.TLabel":
                    child.configure(wraplength=max(260, event.width - 12))

    def _show_page(self, index):
        if self._pages[self._screen].winfo_manager():
            if index == self._screen:
                return
            self._offsets[self._screen] = self._canvas.yview()[0]
        self._pages[self._screen].pack_forget()
        self._screen = index
        self._pages[index].pack(fill="x")
        self._nav[index][0].focus_set()
        self._heading.configure(text=self._titles[index])
        for n, (button, mark) in enumerate(self._nav):
            button.state(["selected" if n == index else "!selected"])
            mark.configure(bg="#62ADFF" if n == index else "#121923")
        self._canvas.yview_moveto(0)
        self.root.after_idle(self._sync_body_height)
        self.root.after_idle(lambda: self._canvas.yview_moveto(self._offsets.get(index, 0)) if self._screen == index else None)

    def _toggle_log(self):
        self._log_open = not self._log_open
        if self._log_open:
            self.log_box.pack(fill="both", expand=True, pady=(6, 0))
        else:
            self.log_box.pack_forget()
        self._toggle.configure(text="收起日志" if self._log_open else "展开日志")
        self.root.after_idle(self._sync_body_height)

    def _copy_log(self):
        content = redact(self._session_log.read_text(encoding="utf8") if self._session_log.exists() else self.log_box.get("1.0", "end-1c"))
        if content:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
        self._copy_button.configure(text="已复制" if content else "暂无日志")
        self.root.after(1400, lambda: self._copy_button.configure(text="复制日志"))

    # 通用 UI 辅助
    def _log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"

        def _append():
            self.log_box.configure(state=tk.NORMAL)
            line_safe = redact(line)
            try:
                with self._session_log.open("a", encoding="utf8") as log:
                    log.write(line_safe)
            except OSError:
                pass
            tag = "error" if re.search("失败|错误|ERROR|出错", line) else "warn" if re.search("WARN|暂停|警告", line) else "ok" if re.search("完成|成功", line) else ""
            self._latest.configure(text=line_safe.strip().splitlines()[0])
            self.log_box.insert(tk.END, line_safe, tag)
            if int(self.log_box.index("end-1c").split(".")[0]) > 1200:
                self.log_box.delete("1.0", "end-1201lines")
            if self._follow.get():
                self.log_box.see(tk.END)
            self.log_box.configure(state=tk.DISABLED)

        _append() if threading.current_thread() is threading.main_thread() else self.root.after(0, _append)

    def _set_progress(self, pct: float, status: str):
        def _upd():
            self.progress["value"] = self.progress["value"] if pct < 0 else max(0.0, min(100.0, pct))
            self._pct.configure(text=f"{self.progress['value']:.0f}%")
            self.status_var.set(status)

        self.root.after(0, _upd)

    def _set_busy(self, busy: bool, mode: str = ""):


        def _upd():
            self.is_busy = busy
            self._mode = mode
            for widget in self._actions:
                widget.state(["disabled" if busy else "!disabled"])
            self._sync_controls()
            if not busy:

                if self.status_var.get().startswith("已请求停止"):
                    self.status_var.set("任务已结束，详情见日志。")
            for button, task in ((self.btn_stop, "translate"), (self.btn_cancel_deploy, "deploy")):
                button.pack_forget()
                button.configure(state="disabled")
                if busy and (mode == task or (task == "deploy" and mode == "apk")):
                    button.configure(state="normal")
                    button.pack(side="right", before=self._pct, padx=(8, 0))
            if busy:
                self.progress["value"] = 0
                self._pct.configure(text="0%")

        if threading.current_thread() is threading.main_thread():
            _upd()
        else:
            self.root.after(0, _upd)

    def _show_doc_window(self, title: str, content: str):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("760x580")
        win.transient(self.root)
        style_dark_toplevel(win)

        frm = ttk.Frame(win, padding=12)
        frm.pack(fill=tk.BOTH, expand=True)
        txt = scrolledtext.ScrolledText(
            frm, wrap=tk.WORD, font=("Microsoft YaHei UI", 10), padx=10, pady=10
        )
        style_dark_text(txt, readonly=True)
        txt.insert("1.0", content)
        txt.configure(state=tk.DISABLED)
        txt.pack(fill=tk.BOTH, expand=True)
        ttk.Button(frm, text="关闭", command=win.destroy).pack(anchor=tk.E, pady=(8, 0))

    # 初始化与硬件检测
    def _init_state_async(self):
        try:
            latest = pick_default_input()
            self.input_var.set(latest)
            self._auto_input = latest
        except Exception:
            pass

        def _worker():
            hw = detect_hardware()
            self.hw = hw
            llama_ok, model_ok, model_rel = check_ready()

            def _apply():
                ram_txt = f"  |  内存: {hw.ram_total_mb / 1024:.1f} GB" if hw.ram_total_mb > 0 else ""
                reason_txt = f"\n{hw.recommended_reason}" if hw.recommended_reason else ""
                if hw.vram_total_mb > 0:
                    self.hw_var.set(f"显卡: {hw.gpu_name}")
                    self.hw_sub_var.set(
                        f"显存: 空闲 {hw.vram_free_mb} / {hw.vram_total_mb} MiB{ram_txt}  |  推荐配置: {hw.recommended_backend.upper()} + {hw.recommended_quant}{reason_txt}"
                    )
                else:
                    self.hw_var.set(f"硬件: {hw.gpu_name} ({hw.cpu_cores} 线程)")
                    self.hw_sub_var.set(
                        f"推荐配置: {hw.recommended_backend.upper()} + {hw.recommended_quant}{ram_txt}{reason_txt}"
                    )
                if not self._hardware_edited:
                    self.backend_var.set(hw.recommended_backend)
                    self.quant_var.set(model_key_from_path(model_rel) or resolve_model_key(hw.recommended_quant))
                self._refresh_ready_badge(llama_ok, model_ok, model_rel)
                self._apply_min_window_size(grow_only=True)

            try:
                self.root.after(0, _apply)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _show_source_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("项目来源")
        win.transient(self.root)
        win.grab_set()
        style_dark_toplevel(win)

        frm = ttk.Frame(win, padding=16)
        frm.pack(fill=tk.BOTH, expand=True)
        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(12, 0))

        ttk.Label(frm, text="GitHub 仓库地址：", style="Section.TLabel").pack(anchor=tk.W, pady=(0, 6))
        link_lbl = tk.Label(
            frm,
            text=GITHUB_REPO_URL,
            bg=DARK_PALETTE["surface"],
            fg=DARK_PALETTE["info"],
            activeforeground=DARK_PALETTE["fg_title"],
            font=("Microsoft YaHei UI", 10, "underline"),
            cursor="hand2",
            anchor="w",
            padx=10,
            pady=8,
            relief="flat",
            highlightthickness=1,
            highlightbackground=DARK_PALETTE["border"],
            highlightcolor=DARK_PALETTE["border"],
        )
        link_lbl.pack(fill=tk.X, pady=(0, 6))

        st_var = tk.StringVar(value="")
        win._st_var = st_var
        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel").pack(anchor=tk.W)

        def _open_repo():
            webbrowser.open(GITHUB_REPO_URL)

        link_lbl.bind("<Button-1>", lambda _e: _open_repo())
        link_lbl.bind("<Enter>", lambda _e: link_lbl.configure(fg=DARK_PALETTE["fg_title"]))
        link_lbl.bind("<Leave>", lambda _e: link_lbl.configure(fg=DARK_PALETTE["info"]))

        def _copy_url():
            self.root.clipboard_clear()
            self.root.clipboard_append(GITHUB_REPO_URL)
            st_var.set("已复制仓库地址到剪贴板。")

        ttk.Button(btns, text="在浏览器中打开", style="Primary.TButton", command=_open_repo).pack(side=tk.LEFT)
        ttk.Button(btns, text="复制地址", command=_copy_url).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(btns, text="关闭", command=win.destroy).pack(side=tk.RIGHT)
        self._fit_dialog_window(win, min_w=460, min_h=170)

    def _refresh_ready_badge(self, llama_ok: bool, model_ok: bool, model_rel: str):
        if self.cfg.api_mode == "external":
            ok = bool(self.cfg.external_api_model and self.cfg.external_api_base_url)
            self.ready_lbl.configure(text=("外部 API 已配置" if ok else "外部 API 待配置") + "  ·  本地模型 " + (os.path.basename(model_rel) if model_ok else "未安装"),
                                     style="Ready.TLabel" if ok else "Warn.TLabel")
            self._nav[self._env_page_idx][0].configure(text="06    运行环境" if ok else "06    API 待配置")
            self.btn_deploy.configure(text="检查本地环境" if model_ok and llama_ok else "部署本地环境（可选）")
            return
        if llama_ok and model_ok:
            self.ready_lbl.configure(text=f"已就绪 ({os.path.basename(model_rel)})", style="Ready.TLabel")
            self.btn_deploy.configure(text="检查/补齐环境")
        else:
            miss = []
            if not llama_ok:
                miss.append("推理引擎")
            if not model_ok:
                miss.append("翻译模型")
            self.ready_lbl.configure(text=f"本地缺少 {'、'.join(miss)}", style="Warn.TLabel")
            self.btn_deploy.configure(text="一键展开部署（自动测速下载）")
        self._nav[self._env_page_idx][0].configure(text="06    运行环境" if llama_ok and model_ok else "06    环境待部署")
        if hasattr(self, "api_mode_lbl_var"):
            self.api_mode_lbl_var.set(self._format_api_mode_label())
        if hasattr(self, "quant_var") and hasattr(self, "_space_label"):
            self._space()
        self._apply_min_window_size(grow_only=True)

    # 文件与目录选择
    def _browse_input(self):
        path = filedialog.askopenfilename(
            title="选择待翻译 JSON（兼容 MTool ManualTransFile.json）",
            initialdir=INPUT_DIR if os.path.isdir(INPUT_DIR) else ROOT,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if path:
            self.input_var.set(path)

    def _format_api_mode_label(self) -> str:
        mode = (self.cfg.api_mode or "local").lower()
        model = (self.cfg.external_api_model or "").strip()
        raw_path = (self.cfg.model_path or "").strip()
        local_lbl = (
            model_key_from_path(raw_path)
            or os.path.splitext(os.path.basename(raw_path))[0]
            or "本地模型"
        )
        if mode == "hybrid":
            return f"推理通道: {local_lbl}+混合精修 ({model or '未配模型'})"
        if mode == "external":
            return f"推理通道: 外部 API ({model or '未配模型'})"
        return f"推理通道: 纯本地 {local_lbl}"

    def _browse_reuse_tm(self):
        path = filedialog.askopenfilename(
            title="选择旧版本已翻译 .zh.json（增量升级复用记忆库）",
            initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if path:
            cur = self.reuse_tm_var.get().strip()
            self.reuse_tm_var.set(";".join(dict.fromkeys([*parse_memory_paths(cur), path])))

    def _open_proofreader(self):
        gd = self.game_dir_var.get().strip() or None
        if self.is_busy:
            return
        path = self._translation(gd, False)
        if path:
            open_proofreader_window(self.root, initial_json=path, initial_game_dir=gd, log_cb=self._log, guards=self._guards)

    def _open_api_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("外部 OpenAI 兼容 API / 混合精修模式设置")
        win.transient(self.root)
        win.grab_set()
        style_dark_toplevel(win)

        cfg = load_config()
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frm,
            text="支持 Ollama / LM Studio / vLLM / DeepSeek / OpenAI 等任意 OpenAI 兼容接口。\n密钥仅保存在本地 config.json（亦可留空使用环境变量 OPENAI_API_KEY）。",
            style="Sub.TLabel",
        ).pack(anchor=tk.W, pady=(0, 10))

        mode_var = tk.StringVar(value=cfg.api_mode or "local")
        r_mode = ttk.Frame(frm)
        r_mode.pack(fill=tk.X, pady=4)
        ttk.Label(r_mode, text="推理模式:", width=12).pack(side=tk.LEFT)
        ttk.Radiobutton(r_mode, text="纯本地 (local)", variable=mode_var, value="local").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Radiobutton(r_mode, text="混合精修异常句 (hybrid)", variable=mode_var, value="hybrid").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Radiobutton(r_mode, text="全程外部 (external)", variable=mode_var, value="external").pack(side=tk.LEFT)

        url_var = tk.StringVar(value=cfg.external_api_base_url or "")
        r_url = ttk.Frame(frm)
        r_url.pack(fill=tk.X, pady=4)
        ttk.Label(r_url, text="Base URL:", width=12).pack(side=tk.LEFT)
        ttk.Entry(r_url, textvariable=url_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        model_var = tk.StringVar(value=cfg.external_api_model or "")
        r_mod = ttk.Frame(frm)
        r_mod.pack(fill=tk.X, pady=4)
        ttk.Label(r_mod, text="模型名称:", width=12).pack(side=tk.LEFT)
        ttk.Entry(r_mod, textvariable=model_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        key_var = tk.StringVar(value=cfg.external_api_key or "")
        r_key = ttk.Frame(frm)
        r_key.pack(fill=tk.X, pady=4)
        ttk.Label(r_key, text="API Key:", width=12).pack(side=tk.LEFT)
        ttk.Entry(r_key, textvariable=key_var, show="*").pack(side=tk.LEFT, fill=tk.X, expand=True)

        conc_var = tk.StringVar(value=str(cfg.external_api_concurrency or 4))
        retry_var = tk.StringVar(value=str(cfg.external_sensitive_retry_attempts or 3))
        r_conc = ttk.Frame(frm)
        r_conc.pack(fill=tk.X, pady=4)
        ttk.Label(r_conc, text="外部并发数:", width=12).pack(side=tk.LEFT)
        ttk.Spinbox(r_conc, from_=1, to=16, textvariable=conc_var, width=6).pack(side=tk.LEFT)
        ttk.Label(r_conc, text="   敏感重试轮数:").pack(side=tk.LEFT)
        ttk.Spinbox(r_conc, from_=1, to=5, textvariable=retry_var, width=5).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Label(r_conc, text="  示例: http://127.0.0.1:11434/v1  |  qwen2.5:7b", style="Sub.TLabel").pack(side=tk.LEFT)

        sens_local_var = tk.BooleanVar(value=bool(cfg.external_sensitive_local_fallback))
        ttk.Checkbutton(
            frm,
            text="敏感/拒答句优先使用本地模型翻译（未下载本地模型时自动多次重试）",
            variable=sens_local_var,
        ).pack(anchor=tk.W, pady=(8, 2))
        local_ok, local_path = resolve_available_local_model(cfg)
        local_status_txt = (
            f"本地接管状态：已检测到本地模型（{os.path.basename(local_path)}），触发拒答时将自动切本地翻译"
            if local_ok
            else "本地接管状态：未检测到本地模型/引擎，触发拒答时将自动多策略重试"
        )
        ttk.Label(frm, text=local_status_txt, style="Sub.TLabel").pack(anchor=tk.W, pady=(0, 8))

        p_hdr = ttk.Frame(frm)
        p_hdr.pack(fill=tk.X, pady=(2, 2))
        ttk.Label(p_hdr, text="外部 API 提示词 (System Prompt，可自定义编辑；留空则仅发送用户句):").pack(side=tk.LEFT)
        prompt_box = tk.Text(
            frm,
            height=5,
            wrap=tk.WORD,
            font=(self._ui_font, 10) if hasattr(self, "_ui_font") else None,
        )
        prompt_box.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        style_dark_text(prompt_box)
        init_prompt = (
            cfg.external_api_system_prompt
            if cfg.external_api_system_prompt is not None
            else DEFAULT_EXTERNAL_SYSTEM_PROMPT
        )
        prompt_box.insert("1.0", init_prompt)

        def _reset_prompt():
            prompt_box.delete("1.0", tk.END)
            prompt_box.insert("1.0", DEFAULT_EXTERNAL_SYSTEM_PROMPT)

        ttk.Button(p_hdr, text="恢复默认提示词", command=_reset_prompt).pack(side=tk.RIGHT)

        test_lbl_var = tk.StringVar(value="")

        def _refit_api(*_args):
            try:
                if win.winfo_exists():
                    self._fit_dialog_window(win, min_w=700, min_h=560, grow_only=True)
            except Exception:
                pass

        test_lbl_var.trace_add("write", _refit_api)
        ttk.Label(frm, textvariable=test_lbl_var, style="Sub.TLabel").pack(anchor=tk.W, pady=(6, 4))

        def _test_conn():
            test_lbl_var.set("正在测试外部 API 连通性...")
            u, k, m = url_var.get().strip(), key_var.get().strip(), model_var.get().strip()

            def _w():
                ok, msg = test_external_api_connection(u, k, m)
                win.after(0, lambda: test_lbl_var.set(("[OK] " if ok else "[ERR] ") + msg))

            threading.Thread(target=_w, daemon=True).start()

        def _save_api():
            cfg.api_mode = mode_var.get()
            cfg.external_api_base_url = url_var.get().strip()
            cfg.external_api_model = model_var.get().strip()
            cfg.external_api_key = key_var.get().strip()
            cfg.external_api_system_prompt = prompt_box.get("1.0", "end-1c").strip()
            cfg.external_sensitive_local_fallback = bool(sens_local_var.get())
            try:
                cfg.external_api_concurrency = max(1, min(16, int(conc_var.get())))
            except ValueError:
                cfg.external_api_concurrency = 4
            try:
                cfg.external_sensitive_retry_attempts = max(1, min(5, int(retry_var.get())))
            except ValueError:
                cfg.external_sensitive_retry_attempts = 3
            save_config(cfg)
            self.cfg = cfg
            self.api_mode_lbl_var.set(self._format_api_mode_label())
            self._refresh_ready_badge(*check_ready())
            self._log(
                f"[API设置] 已保存推理通道: mode={cfg.api_mode}, model={cfg.external_api_model or '(本地)'}, "
                f"敏感本地接管={'开' if cfg.external_sensitive_local_fallback else '关'}"
            )
            win.destroy()

        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        ttk.Button(btns, text="测试连通性", command=_test_conn).pack(side=tk.LEFT)
        ttk.Button(btns, text="保存设置", style="Primary.TButton", command=_save_api).pack(side=tk.RIGHT)
        ttk.Button(btns, text="取消", command=win.destroy).pack(side=tk.RIGHT, padx=(0, 6))
        self._fit_dialog_window(win, min_w=700, min_h=560)

    def _on_manage_base_click(self):
        if not self.is_busy:
            self._open_manage_base_dialog()
    def _open_manage_base_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("基地车迁移 / 打包回收 / 一键卸载")
        win.transient(self.root)
        win.grab_set()
        style_dark_toplevel(win)

        wrap_w = min(780, max(560, win.winfo_screenwidth() - 160))
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)

        portable_mb = estimate_portable_bytes(ROOT) / (1024 * 1024)
        try:
            free_gb = shutil.disk_usage(ROOT).free / (1024**3)
        except OSError:
            free_gb = 0.0

        ttk.Label(frm, text=f"当前工作目录：{ROOT}", style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT).pack(anchor=tk.W)
        ttk.Label(
            frm,
            text=f"可迁移核心资产约 {portable_mb / 1024:.2f} GB（已自动排除临时运行缓存）  |  当前分区剩余 {free_gb:.2f} GB",
            style="Sub.TLabel",
            wraplength=wrap_w,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(2, 10))

        box_m = ttk.LabelFrame(frm, text=" 1. 转移硬盘 / 打包回收（免重新下载模型与加速引擎） ", padding=10)
        box_m.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(
            box_m,
            text="• 跨盘迁移：直接将程序、模型、加速引擎、断点与译文复制到新硬盘/新文件夹；\n"
                 "• 便携打包：以 0 压缩率极速打包为单个 ZIP64 压缩包（约 5~10 秒），适合拷进 U 盘或换电脑解压即用。",
            style="Sub.TLabel",
            wraplength=wrap_w - 24,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 8))

        prog_var = tk.StringVar(value="就绪")
        pbar = ttk.Progressbar(box_m, mode="determinate", maximum=100.0)
        pbar.pack(fill=tk.X)
        ttk.Label(box_m, textvariable=prog_var, style="Sub.TLabel").pack(anchor=tk.W, pady=(3, 8))

        op_busy = [False]
        op_cancel = threading.Event()

        def _set_dlg_busy(flag: bool):
            op_busy[0] = flag
            close_button.configure(text="取消任务" if flag else "关闭")
            st = tk.DISABLED if flag else tk.NORMAL
            btn_mig.configure(state=st)
            btn_zip.configure(state=st)
            btn_uninst.configure(state=st)

        def _run_migrate():
            if op_busy[0]:
                return
            dest = filedialog.askdirectory(parent=win, title="选择要迁移到的目标硬盘/文件夹")
            if not dest:
                return
            op_cancel.clear()
            _set_dlg_busy(True)

            def _w():
                try:
                    n, b = migrate_workspace(
                        dest,
                        root_dir=ROOT,
                        progress_cb=lambda f, txt: win.after(0, lambda: (pbar.configure(value=f * 100.0), prog_var.set(txt))),
                        log_cb=self._log,
                        cancel_event=op_cancel,
                    )
                    win.after(
                        0,
                        lambda: (
                            messagebox.showinfo(
                                "迁移完成",
                                f"已无损迁移 {n} 个文件（{b / (1024**2):.1f} MB）到：\n{dest}\n\n"
                                "确认新目录可正常启动后，可在本界面下方执行一键卸载清理旧目录。",
                                parent=win,
                            ),
                            _open_path(dest),
                        ),
                    )
                except Exception as e:
                    win.after(0, lambda err=str(e): (prog_var.set(f"失败: {err}"), messagebox.showerror("迁移失败", err, parent=win)))
                finally:
                    win.after(0, lambda: _set_dlg_busy(False))

            threading.Thread(target=_w, daemon=True).start()

        def _run_pack_zip():
            if op_busy[0]:
                return
            zpath = filedialog.asksaveasfilename(
                parent=win,
                title="保存便携转移包 (.zip) — 建议直接保存到目标硬盘或 U 盘",
                defaultextension=".zip",
                initialfile="LocalGameTranslator_Portable.zip",
                filetypes=[("ZIP 便携包", "*.zip")],
            )
            if not zpath:
                return
            op_cancel.clear()
            _set_dlg_busy(True)

            def _w():
                try:
                    n, sz = pack_workspace_zip(
                        zpath,
                        root_dir=ROOT,
                        progress_cb=lambda f, txt: win.after(0, lambda: (pbar.configure(value=f * 100.0), prog_var.set(txt))),
                        log_cb=self._log,
                        cancel_event=op_cancel,
                    )
                    win.after(
                        0,
                        lambda: messagebox.showinfo(
                            "打包完成",
                            f"已极速打包 {n} 个文件为便携转移包：\n{zpath}\n大小：{sz / (1024**2):.1f} MB\n\n"
                            "复制到任意硬盘/电脑解压后双击 GameTranslator.exe 即可直接使用！",
                            parent=win,
                        ),
                    )
                except Exception as e:
                    win.after(0, lambda err=str(e): (prog_var.set(f"失败: {err}"), messagebox.showerror("打包失败", err, parent=win)))
                finally:
                    win.after(0, lambda: _set_dlg_busy(False))

            threading.Thread(target=_w, daemon=True).start()

        m_btns = ttk.Frame(box_m)
        m_btns.pack(fill=tk.X)
        btn_mig = ttk.Button(m_btns, text="一键迁移到新硬盘/文件夹...", style="Primary.TButton", command=_run_migrate)
        btn_mig.pack(side=tk.LEFT, padx=(0, 8))
        btn_zip = ttk.Button(
            m_btns, text="打包为便携转移包 (.zip)...", style="Secondary.TButton", command=_run_pack_zip
        )
        btn_zip.pack(side=tk.LEFT)

        box_u = ttk.LabelFrame(frm, text=" 2. 一键卸载 / 清理空间（严格白名单，防误删同级其他文件） ", padding=10)
        box_u.pack(fill=tk.X)

        uninst_mode = tk.StringVar(value="keep")
        ttk.Radiobutton(
            box_u,
            text="仅卸载模型与加速引擎（释放空间，保留 50_output 译文与 glossary.json 术语表）",
            variable=uninst_mode,
            value="keep",
        ).pack(anchor=tk.W, pady=(0, 4))
        ttk.Radiobutton(
            box_u,
            text="彻底卸载回收（连同译文、术语表与 GameTranslator.exe 自身全部清除）",
            variable=uninst_mode,
            value="full",
        ).pack(anchor=tk.W, pady=(0, 6))
        ttk.Label(
            box_u,
            text="安全保障：仅删除本工具白名单文件，绝不误删桌面/下载区其他个人文件；也不会影响其他目录已打补丁的游戏。",
            style="Sub.TLabel",
            wraplength=wrap_w - 24,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 8))

        def _run_uninstall():
            if op_busy[0]:
                return
            keep = uninst_mode.get() == "keep"
            desc = (
                "即将删除本目录下的模型权重、推理引擎、断点缓存与日志，保留 50_output\\ 译文与 glossary.json。\n\n确定继续吗？"
                if keep
                else "即将彻底清除本工具的全部展开文件、译文、术语表及 GameTranslator.exe 自身（不可撤销）。\n\n确定彻底卸载吗？"
            )
            if not messagebox.askyesno("最终确认卸载", desc, parent=win):
                return

            is_frozen = bool(
                getattr(sys, "frozen", False)
                or "__compiled__" in globals()
                or os.environ.get("NUITKA_ONEFILE_BINARY")
            )
            if not keep or is_frozen:
                try:
                    launch_self_uninstall_script(ROOT, keep_user_outputs=keep)
                    messagebox.showinfo(
                        "正在卸载",
                        "程序即将退出并在 2 秒内自动完成清理（仅清理本工具白名单文件）。",
                        parent=win,
                    )
                    win.destroy()
                    self.root.destroy()
                except Exception as e:
                    messagebox.showerror("卸载失败", str(e), parent=win)
                return

            removed, deferred = cleanup_workspace_files(ROOT, keep_user_outputs=True, delete_self_exe=False)
            self._log(f"[清理完成] 已清理: {', '.join(removed) if removed else '无'}")
            llama_ok, model_ok, model_rel = check_ready()
            self._refresh_ready_badge(llama_ok, model_ok, model_rel)
            messagebox.showinfo(
                "清理完成",
                f"已清理 {len(removed)} 项环境与模型文件，译文与术语表已保留。"
                + (f"\n（有 {len(deferred)} 项正被占用，关闭程序后可手动删除）" if deferred else ""),
                parent=win,
            )
            win.destroy()

        u_btns = ttk.Frame(box_u)
        u_btns.pack(fill=tk.X)
        btn_uninst = ttk.Button(u_btns, text="执行卸载 / 清理", style="Danger.TButton", command=_run_uninstall)
        btn_uninst.pack(side=tk.LEFT)
        def close_manager():
            if op_busy[0]:
                op_cancel.set()
                prog_var.set("正在取消，请等待文件操作结束…")
                return
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", close_manager)
        close_button = ttk.Button(u_btns, text="关闭", command=close_manager)
        close_button.pack(side=tk.RIGHT)
        self._fit_dialog_window(win, min_w=720, min_h=520)

    def _tip(self, widget, get):
        def hide(event=None):
            if getattr(widget, "_hint", None):
                widget._hint.destroy()
                widget._hint = None
        def show(e):
            hide()
            value = get()
            if value:
                popup = widget._hint = tk.Toplevel(self.root)
                popup.overrideredirect(True)
                ttk.Label(popup, text=value, padding=6, wraplength=500).pack()
                popup.geometry(f"+{e.x_root+8}+{e.y_root+22}")
        widget.bind("<Enter>", show, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            widget.bind(event, hide, add="+")

    def _errors(self):
        text = self._session_log.read_text(encoding="utf8") if self._session_log.exists() else ""
        issues = [s for s in text.splitlines() if re.search("失败|错误|WARN|ERROR|出错|警告", s)]
        self._show_doc_window("错误和警告", "\n".join(issues) or "本次运行暂无错误")

    def _after_deploy(self):
        if hasattr(self, "api_mode_lbl_var"):
            self.api_mode_lbl_var.set(self._format_api_mode_label())
        self._space()
        self._refresh_turbo()
        if self._return_page is not None and self._screen == self._env_page_idx:
            self._show_page(self._return_page)
        self._return_page = None

    def _plugin_state(self,*_):
        from .unity_runtime import UNITY_RUNTIME_CATALOG, UNITY_RUNTIME_CACHE_DIR
        if not self._unity_info:
            self._plugin_hint.set("选择 Unity 游戏后可用")
            return
        profile, dlls, inspector = self._unity_info
        backend = "il2cpp" if profile.backend.lower() == "il2cpp" else "mono"
        active = next((k for k,_,files in DEMOSAIC_MODES if set(files) == set(dlls)), "other")
        if any("il2cpp" in name.lower() for name in dlls):
            active = "dumb_renderer"
        details = []
        for button, selected, current, pkg in (
            (self.btn_apply_demosaic, DEMOSAIC_KEY_BY_LABEL.get(self.unity_demosaic_var.get()), active, "demosaic"),
            (self.btn_apply_inspector, UNITY_INSPECTOR_KEY_BY_LABEL.get(self.unity_inspector_var.get()), inspector,
             "inspector_rue" if self.unity_inspector_var.get() == UNITY_INSPECTOR_MODES[1][1] else "inspector_ue")):
            same = selected == current
            button.configure(text=("未安装" if current=="none" else "已安装") if same else
                             "移除" if selected=="none" else "安装" if current=="none" else "切换")
            enable(button, not same and not self.is_busy)
            if selected != "none" and not same:
                meta = UNITY_RUNTIME_CATALOG.get(pkg + "_" + backend)
                if meta:
                    path = Path(UNITY_RUNTIME_CACHE_DIR,meta["filename"])
                    details.append(str(meta["label"]) + (" · 有缓存，使用前校验" if path.is_file() else " · 需下载"))
        self._plugin_hint.set("  /  ".join(details) or "当前模式与所选一致。选择其他模式可切换。")

    def _sync_controls(self):
        self._project_label.configure(text=(os.path.basename(self._project) or "未选择游戏") +
                                     ("  ·  " + os.path.basename(self._bound) if self._bound else ""))
        unity = self._engine == "unity"
        self._set_unity_controls_enabled(unity)
        self._plugin_state()
        for widget, show in ((self.chk_unity_auto_rt, unity), (self.chk_cheat_box, bool(self._engine and self._cheats))):
            if show and not widget.winfo_manager():
                widget.pack(side="left")
            elif not show:
                widget.pack_forget()
        for widget, flag in {self.btn_install_patch: False, self.btn_remove: False, self.btn_export: False,
                             self.btn_extract: not self._project, self.btn_oneclick_all: not self._project, **self._allowed}.items():
            enable(widget, flag and not self.is_busy)
        if self._allowed.get(self.btn_remove):
            if not self.btn_remove.winfo_manager():
                self.btn_remove.pack(side="right")
        else:
            self.btn_remove.pack_forget()
        enable(self.btn_jump_generic, not self.is_busy)
        if self._generic_loc_win and self._generic_loc_win.winfo_exists():
            self._generic_loc_widgets.get("sync", lambda: None)()

    def _async(self, job, version, done, valid=None):
        results = []
        def task():
            try:
                results.append((True, job()))
            except Exception as exc:
                results.append((False, str(exc)))
        def poll():
            if self._closing or not (valid() if valid else (True if version is None else self._generation == version)):
                return
            if not results:
                self.root.after(50, poll)
            elif results[0][0]:
                done(results[0][1])
            else:
                self._log("[错误] " + results[0][1])
                self.status_var.set(results[0][1])
        threading.Thread(target=task, daemon=True).start()
        self.root.after(50, poll)

    def _preview_input(self, *_):
        path = self.input_var.get().strip()
        self._bound = ""
        self._sync_controls()
        self._has_checkpoint = False
        self._preview.set("正在检查…" if path else "可拖入 JSON 文件")
        project = self._project
        self.btn_translate.configure(text="开始翻译")
        def valid():
            return self.input_var.get().strip() == path and self._project == project
        def scan():
            try:
                data = read_dictionary(path)
                key = output_id(path, project, sha256_file_short(path, 8))
                date = time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
                return f"{date}  ·  {len(data):,} 条  →  {key}.zh.json", os.path.isfile(os.path.join(WORK_DIR, key + ".jsonl"))
            except Exception as exc:
                return str(exc), False
        def show(result):
            self._has_checkpoint = result[1]
            self._preview.set(("自动选择 · " if path == getattr(self, "_auto_input", "") else "") + result[0])
            self.btn_translate.configure(text="重新翻译" if self._restart.get() else "继续翻译" if result[1] else "开始翻译")
        if path:
            self.root.after(300, lambda: self._async(scan, None, show, valid) if valid() else None)

    def _bind_output(self, path):
        self._bound = path
        self._sync_controls()

    def _translation(self, game, validate=True):
        path = self._bound
        while True:
            if not os.path.isfile(path):
                path = filedialog.askopenfilename(title="选择当前项目译文", initialdir=OUTPUT_DIR, filetypes=[("译文", "*.json")])
            if not path:
                return
            try:
                read_dictionary(path)
                if game and validate:
                    info = check_translation_match_and_completeness(path, game)
                    issues = ("名称不匹配 " if info["name_mismatch"] else "") + ("译文未完成" if info["incomplete"] else "")
                    answer = messagebox.askyesnocancel("核对补丁目标", f"{issues}\n{path}\n→ {game}\n是：继续    否：重选", default="no" if issues else "yes")
                    if answer is None:
                        return
                    if not answer:
                        path = ""
                        continue
                self._bind_output(path)
                return path
            except Exception as exc:
                messagebox.showerror("译文无效", str(exc))
                return

    def _confirm_plugins(self, game):
        items = []
        if self._engine == "unity":
            if self.unity_auto_rt_var.get():
                items.append("按需安装 BepInEx + XUnity")
            items.extend([self.unity_demosaic_var.get(), self.unity_inspector_var.get()])
        if self.include_cheat_box_var.get():
            items.append("附带数据修改箱")
        return not items or messagebox.askyesno("确认附加操作", game + "\n" + "\n".join(items), default="no")

    def _install_drop(self):
        if sys.platform != "win32":
            return
        from ctypes import wintypes as w
        user32 = ctypes.WinDLL("user32")
        shell = ctypes.WinDLL("shell32")
        com = ctypes.WinDLL("comctl32")
        ptr = ctypes.c_ssize_t
        uptr = ctypes.c_size_t
        callback = ctypes.WINFUNCTYPE(ptr, w.HWND, w.UINT, w.WPARAM, w.LPARAM, uptr, uptr)
        user32.GetParent.argtypes = [w.HWND]
        user32.GetParent.restype = w.HWND
        com.DefSubclassProc.restype = ptr
        com.DefSubclassProc.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        com.SetWindowSubclass.argtypes = [w.HWND, callback, uptr, uptr]
        com.SetWindowSubclass.restype = w.BOOL
        com.RemoveWindowSubclass.argtypes = [w.HWND, callback, uptr]
        com.RemoveWindowSubclass.restype = w.BOOL
        shell.DragAcceptFiles.argtypes = [w.HWND, w.BOOL]
        shell.DragAcceptFiles.restype = None
        shell.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
        shell.DragQueryFileW.restype = w.UINT
        shell.DragFinish.argtypes = [w.HANDLE]
        shell.DragFinish.restype = None
        drop_queue: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._drop_queue = drop_queue
        self._drop_libs = (user32, shell, com)

        def dropped(path):
            if self._closing or self.is_busy or self.root.grab_current():
                return
            if not path:
                return
            if os.path.isdir(path):
                self.game_dir_var.set(path)
                self._show_page(0)
            elif path.lower().endswith(".json"):
                self.input_var.set(path)
                self._show_page(1)
            elif path.lower().endswith(SUPPORTED_IMAGE_EXTS):
                self._set_ocr_image(path)
                self._show_page(self._ocr_page_idx)

        def poll_drops():
            if self._closing:
                return
            try:
                if not self.root.winfo_exists():
                    return
            except tk.TclError:
                return
            latest = None
            while True:
                try:
                    latest = drop_queue.get_nowait()
                except queue.Empty:
                    break
            if latest is not None:
                try:
                    dropped(latest)
                except Exception as exc:
                    try:
                        self._log(f"[拖入处理失败] {exc}")
                    except Exception:
                        pass
            try:
                if not self._closing:
                    self.root.after(60, poll_drops)
            except tk.TclError:
                pass

        # 回调内禁止调用任何 Tk/Tcl API，仅将路径写入线程安全队列，避免重入引发 GIL 崩溃
        @callback
        def proc(hwnd, msg, wp, lp, ident, ref):
            if msg == 0x0082:
                try:
                    com.RemoveWindowSubclass(hwnd, proc, ident)
                except Exception:
                    pass
                return com.DefSubclassProc(hwnd, msg, wp, lp)
            if msg == 0x0233:
                hdrop = w.HANDLE(wp)
                try:
                    count = shell.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                    if count > 0:
                        needed = shell.DragQueryFileW(hdrop, 0, None, 0)
                        if 0 < needed < 32768:
                            buf = ctypes.create_unicode_buffer(needed + 1)
                            if shell.DragQueryFileW(hdrop, 0, buf, needed + 1):
                                drop_queue.put(buf.value)
                except Exception:
                    pass
                finally:
                    try:
                        shell.DragFinish(hdrop)
                    except Exception:
                        pass
                return 0
            return com.DefSubclassProc(hwnd, msg, wp, lp)

        self._drop_proc = proc
        raw_id = self.root.winfo_id()
        parent = user32.GetParent(w.HWND(raw_id))
        hwnd = w.HWND(parent if parent else raw_id)
        self._drop_hwnd = hwnd
        if hwnd and com.SetWindowSubclass(hwnd, proc, 1, 0):
            shell.DragAcceptFiles(hwnd, True)
            self.root.after(60, poll_drops)

    def _glossary(self):
        path = Path(self.cfg.glossary_abs_path)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            if not isinstance(data, dict):
                raise ValueError("术语表格式错误")
        except Exception as exc:
            messagebox.showerror("术语表", str(exc))
            return
        win = tk.Toplevel(self.root)
        win.title("术语表   ·   每行一组，原文与译文用 Tab 分隔")
        style_dark_toplevel(win)
        win.grab_set()
        tabs = ttk.Notebook(win)
        tabs.pack(fill="both", expand=True)
        boxes = {}
        for key, title in (("exact","整句"), ("phrase" if "phrase" in data and "terms" not in data else "terms","词组")):
            box = boxes[key] = tk.Text(tabs, width=66, height=16, tabs=("230p",), undo=True)
            style_dark_text(box)
            tabs.add(box, text=title + "    原文 → 译文")
            for src, tgt in data.get(key, {}).items():
                box.insert("end", src + "\t" + tgt + "\n")
        def save():
            try:
                for key, box in boxes.items():
                    values = {}
                    for i, line in enumerate(box.get("1.0","end").splitlines(), 1):
                        if not line.strip():
                            continue
                        pair = line.split("\t")
                        if len(pair)!=2 or not all(x.strip() for x in pair) or pair[0] in values:
                            tabs.select(box)
                            raise ValueError(f"第 {i} 行分隔错误、空值或重复")
                        values[pair[0]] = pair[1]
                    data[key] = values
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")
                if path.exists():
                    shutil.copy2(path, str(path)+".bak")
                os.replace(tmp,path)
                win.destroy()
            except Exception as exc:
                messagebox.showerror("保存失败",str(exc),parent=win)
        ttk.Button(win,text="保存术语表",command=save).pack(pady=6)

    def _browse_game_dir(self):
        d = filedialog.askdirectory(title="选择游戏根目录")
        if d:
            self.game_dir_var.set(d)

    def _set_unity_controls_enabled(self, enabled: bool):
        self._unity_controls_enabled = enabled
        if self.is_busy:
            return
        try:
            self.chk_unity_auto_rt.configure(state=tk.NORMAL if enabled else tk.DISABLED)
            self.unity_demosaic_cb.configure(state="readonly" if enabled else tk.DISABLED)
            self.btn_apply_demosaic.configure(state=tk.NORMAL if enabled else tk.DISABLED)
            self.unity_inspector_cb.configure(state="readonly" if enabled else tk.DISABLED)
            self.btn_apply_inspector.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        except Exception:
            pass

    def _refresh_unity_controls_state(self):
        self._set_unity_controls_enabled(getattr(self, "_unity_controls_enabled", True))

    def _on_game_dir_changed(self, *_args):
        path = self.game_dir_var.get().strip()
        key = project_key(path)
        self._generation += 1
        if key != self._project:
            self._projects[self._project] = ([v.get() for v in self._vars], self._bound)
            self._project = key
            if hasattr(self, "_win_game_var"):
                self._win_game_var.set(path)
            values, bound = self._projects.get(key, (self._defaults, ""))
            for variable, value in zip(self._vars, values):
                variable.set(value)
            self._bound = bound
            self._restart.set(False)
            win = self._generic_loc_win
            if win and win.winfo_exists():
                self._generic_loc_widgets["dir_var"].set(path)
        self._engine = ""
        self._unity_info = None
        self.btn_oneclick_all.configure(text="一键汉化")
        self.btn_install_patch.configure(text="安装中文补丁")
        self._allowed = {}
        self._sync_controls()
        self._set_generic_jump_visible(False)
        self.engine_hint_var.set("识别中…" if path else "请选择游戏目录")
        if self._detect_job is not None:
            self.root.after_cancel(self._detect_job)
        self._detect_job = self.root.after(240, lambda: self._inspect_selected_game(True))

    def _jump_to_generic_loc(self):
        self._show_page(3)
        self._open_generic_loc_dialog()

    def _set_generic_jump_visible(self, visible: bool):
        self._detected_generic_loc = visible
        for button in (self.btn_extract, self.btn_oneclick_all):
            if visible:
                button.pack_forget()
            elif not button.winfo_manager():
                before = self._game_actions.pack_slaves()[0]
                button.pack(side="left", before=before, padx=(0,7))
        jump_row = getattr(self, "_generic_jump_row", None)
        hint_lbl = getattr(self, "_game_hint_lbl", None)
        if jump_row is None:
            return
        if visible:
            if not jump_row.winfo_manager():
                if hint_lbl is not None:
                    jump_row.pack(fill="x", pady=(6, 0), after=hint_lbl)
                else:
                    jump_row.pack(fill="x", pady=(6, 0))
            self._apply_min_window_size(grow_only=True)
        else:
            if jump_row.winfo_manager():
                jump_row.pack_forget()

    def _inspect_selected_game(self, background=False):
        if not background and self._detect_job:
            self.root.after_cancel(self._detect_job)
        self._detect_job = None
        d = self.game_dir_var.get().strip()
        if not d or not os.path.isdir(d):
            self._set_generic_jump_visible(False)
            self._set_unity_controls_enabled(False)
            self.engine_hint_var.set("支持 Ren'Py / RPGM MV&MZ&Ace / Kirikiri / Tyrano / Twine / Wolf / Unity(XUnity)")
            return
        if background:
            self._async(lambda: self._detect(d), self._generation, self._render_engine)
            return
        self._render_engine(self._detect(d))

    def _detect(self, d):
        aes_key = (self.ue_aes_key_var.get() or "").strip() or None
        ext_eng, ext_root, ext_err = None, d, ""
        try:
            ext_eng, ext_root = resolve_extractable_game_dir(d, aes_key=aes_key)
        except Exception as e:
            ext_err = str(e)
        patch_eng, target, patch_root, patch_err = None, "", d, ""
        try:
            patch_eng, target, patch_root = resolve_game_engine(d, aes_key=aes_key)
        except Exception as e:
            patch_err = str(e)


        resolved_dir = patch_root if patch_eng else ext_root
        gl = inspect_generic_loc_dir(d) if not patch_eng else None
        unity = None
        if "unity" in (ext_eng, patch_eng):
            try:
                unity = inspect_unity_game(resolved_dir), detect_installed_demosaic_dlls(resolved_dir), detect_installed_unity_inspector(resolved_dir)
            except Exception:
                pass
        installed = any(os.path.isfile(os.path.join(folder, marker)) for folder in (resolved_dir, os.path.dirname(target) if os.path.isfile(target) else target) if folder
                        for marker in ("zh_patch_manifest.json", "uninstall_zh_patch.bat", "zh_patch.json", "z_zh_patch.rpy"))
        installed = installed or os.path.isfile(target + ".zh_bak")
        return d, ext_eng, ext_err, patch_eng, patch_err, target, resolved_dir, gl, unity, installed

    def _render_engine(self, result):
        d, ext_eng, ext_err, patch_eng, patch_err, target, resolved_dir, gl, unity, installed = result
        self._recent = [d] + [x for x in self._recent if x != d][:7]
        self._engine = patch_eng or ext_eng or ""
        self._unity_info = unity
        self._allowed = {self.btn_extract: bool(ext_eng), self.btn_oneclick_all: bool(ext_eng and patch_eng),
                         self.btn_install_patch: bool(patch_eng), self.btn_remove: installed and bool(patch_eng),
                         self.btn_export: patch_eng in ("renpy","nwjs","unity","rpgm_ruby","wolf"),
                         self.btn_save_editor: ext_eng == "rpgm_mv_mz"}
        self.btn_install_patch.configure(text="更新中文补丁" if installed else "安装中文补丁")
        self.btn_oneclick_all.configure(text="一键更新汉化" if installed else "一键汉化")
        self._cheats = ext_eng in ("rpgm_mv_mz","twine","renpy") or patch_eng in ("renpy","twine","nwjs")
        self._sync_controls()
        auto_note = ""
        if os.path.normcase(os.path.abspath(resolved_dir)) != os.path.normcase(os.path.abspath(d)):
            auto_note = f"（已自动定位: {os.path.basename(resolved_dir)}）"

        eng_labels = {
            "renpy": "Ren'Py",
            "rpgm_mv_mz": "RPG Maker MV/MZ (NW.js)",
            "rpgm_ruby": "RPG Maker XP/VX/VX Ace (RGSS)",
            "kirikiri": "Kirikiri / KAG (.ks)",
            "tyrano": "TyranoBuilder (NW.js)",
            "twine": "Twine / SugarCube",
            "wolf": "Wolf RPG Editor",
            "unity": "Unity (BepInEx + XUnity)",
            "godot": "Godot (.pck)",
            "srpg_studio": "SRPG Studio",
            "electron": "Electron (ASAR/HTML5)",
            "html5": "HTML5 (Construct/Phaser/PixiJS)",
            "artemis": "Artemis Engine (.pfs/.ast)",
            "webgal": "WebGAL",
            "monogatari": "Monogatari",
            "gamemaker": "GameMaker Studio (data.win)",
            "rpgm_2k": "RPG Maker 2000/2003 (EasyRPG)",
            "nscripter": "NScripter / ONScripter",
            "pgmmv": "Pixel Game Maker MV (PGMMV)",
            "unreal": "Unreal Engine 4/5",
        }
        fp_info: dict = {}
        fp_summary = ""
        ue_rep = None
        try:
            fp_info = inspect_engine_fingerprint(resolved_dir)
            fp_summary = fp_info.get("summary") or ""
            if fp_info.get("engine") == "unreal" or ext_eng == "unreal" or patch_eng == "unreal":
                from .ue_pak import inspect_unreal_project
                ue_rep = inspect_unreal_project(resolved_dir, aes_key=(self.ue_aes_key_var.get() or "").strip() or None)
        except Exception:
            fp_summary = ""
        aes_row = getattr(self, "_ue_aes_row", None)
        if aes_row is not None:
            need_aes_ui = bool(ue_rep is not None and (ue_rep.support_tier == "T2_NEEDS_AES_KEY" or ue_rep.has_encrypted_index))
            if need_aes_ui:
                if not aes_row.winfo_manager():
                    aes_row.pack(fill="x", pady=(6, 0), after=self._game_hint_lbl)
            elif aes_row.winfo_manager():
                aes_row.pack_forget()
        if ext_eng == "unity" or patch_eng == "unity":
            self._set_generic_jump_visible(False)
            try:
                up, dm_dlls, ins_cur = unity
                ver_tag = f"Unity {up.unity_version}" if up.unity_version else "Unity"
                rt_state = "BepInEx+XUnity 已就绪" if (up.has_bepinex and up.has_xunity) else "运行库待部署，请检查自动部署选项"
                if self._plugin_project != self._project:
                    self._plugin_project = self._project
                    for key, label, files in DEMOSAIC_MODES:
                        if set(files) == set(dm_dlls) or (key=="dumb_renderer" and any("il2cpp" in n.lower() for n in dm_dlls)):
                            self.unity_demosaic_var.set(label)
                            break
                    self.unity_inspector_var.set(dict(UNITY_INSPECTOR_MODES).get(ins_cur, UNITY_INSPECTOR_MODES[0][1]))
                dm_state = f" | 已装去码: {', '.join(dm_dlls)}" if dm_dlls else ""
                self._plugin_state()
                ins_state = f" | 已装检查器: {ins_cur}" if ins_cur != "none" else ""
                self.engine_hint_var.set(
                    f"已识别: {ver_tag} ({up.backend.upper()}/{up.arch}){auto_note} — {rt_state}{dm_state}{ins_state}"
                )
                return
            except Exception:
                pass
        if ext_eng and patch_eng:
            self._set_generic_jump_visible(False)
            self._set_unity_controls_enabled(False)
            self.engine_hint_var.set(
                f"已识别: {fp_summary or eng_labels.get(ext_eng, ext_eng)}{auto_note} — 支持全流程自动汉化（原文提取 + 翻译 + 无损补丁）"
            )
        elif patch_eng:
            self._set_generic_jump_visible(False)
            self._set_unity_controls_enabled(False)
            rel = os.path.relpath(target, resolved_dir) if os.path.isfile(target) else os.path.basename(target)
            self.engine_hint_var.set(
                f"已识别: {eng_labels.get(patch_eng, patch_eng.upper())} ({rel}){auto_note} — 支持无损打补丁（兼容导入 MTool JSON 翻译）"
            )
        elif ext_eng:
            self._set_generic_jump_visible(False)
            self._set_unity_controls_enabled(False)
            self.engine_hint_var.set(
                f"已识别: {fp_summary or eng_labels.get(ext_eng, ext_eng)}{auto_note} — 仅支持原文提取，暂不支持自动回填打补丁"
            )
        elif fp_info.get("engine") == "unreal":
            self._set_generic_jump_visible(False)
            self._set_unity_controls_enabled(False)
            self.engine_hint_var.set(
                f"已识别: {fp_summary or 'Unreal Engine 4/5'}"
            )
        else:
            self._set_unity_controls_enabled(False)
            if "未解压的压缩包" in (ext_err + patch_err):
                self._set_generic_jump_visible(False)
                self.engine_hint_var.set("提示：检测到目录内含未解压的压缩包（.zip/.rar/.7z），请先解压后再选择游戏根目录")
            else:

                if gl.supported:
                    self.engine_hint_var.set(f"{gl.summary} — 可直接点击下方按钮前往小众引擎翻译窗口")
                    self._set_generic_jump_visible(True)
                else:
                    self._set_generic_jump_visible(False)
                    self.engine_hint_var.set("未识别为已知引擎目录，请确认选择了游戏根目录")

    # 动作 1：基地车展开部署
    def _space(self,*_):
        from .deployer import estimate_deploy_required_mb, LLAMA_TAG
        selected = self.backend_var.get()
        quant = self.quant_var.get()
        if not selected or not quant:
            return
        info = resolve_model_spec(quant)
        fname = str(info["filename"])
        model_exists = os.path.isfile(os.path.join(MODEL_DIR, fname))
        cur_fname = os.path.basename((self.cfg.model_path or "").strip())
        is_current = cur_fname.lower() == fname.lower()
        if not model_exists:
            state_txt = f"需下载 ~{info['size_mb']} MiB"
        elif is_current:
            state_txt = "当前生效"
        else:
            state_txt = "本地已有，可直接热切换"
        required, free = estimate_deploy_required_mb(selected, quant)
        self._space_label.set(
            f"已配置 {self.cfg.backend} / {cur_fname or '未配置'}  ·  目标 {selected} / {quant}（{state_txt}）"
            f"  ·  内置版本 {LLAMA_TAG}  ·  补齐预计需 {required} MiB  ·  可用 {free} MiB"
        )
        if hasattr(self, "btn_deploy") and self.cfg.api_mode != "external":
            if os.path.isfile(os.path.join(LLAMA_DIR, "llama-server.exe")):
                if not model_exists:
                    self.btn_deploy.configure(text="下载并切换模型")
                elif not is_current:
                    self.btn_deploy.configure(text="切换为此模型")
                else:
                    self.btn_deploy.configure(text="检查/补齐环境")

    def _start_deploy(self, repair=False):
        if self.is_busy:
            return
        writable, loc_msg = check_deploy_location_safety(ROOT)
        if not writable:
            messagebox.showerror("当前目录不可部署", loc_msg)
            return
        if loc_msg:
            if not messagebox.askyesno("部署位置提醒", loc_msg):
                return
        backend = self.backend_var.get()
        quant = self.quant_var.get()
        repair = repair or (backend != self.cfg.backend and check_ready()[0])
        if repair and not messagebox.askyesno("更新本地引擎", f"将重新下载并校验内置 {backend} 引擎，保留上次运行库备份。检查所选模型，损坏时重新下载。继续？",default="no"):
            return
        self.cancel_event.clear()
        self._set_busy(True, "deploy")
        self._set_progress(0.0, "准备部署运行环境…")
        self._log(f"开始展开基地车环境: backend={backend}, model={quant}")

        def _worker():
            try:
                deploy_base(
                    repair=repair,
                    backend=backend,
                    quant=quant,
                    log_cb=self._log,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                )
                self.cfg = load_config()
                llama_ok, model_ok, model_rel = check_ready()
                self.root.after(0, lambda: self._refresh_ready_badge(llama_ok, model_ok, model_rel))
                self.root.after(0, self._after_deploy)
                self._set_progress(100, "部署完成")
            except Exception as e:
                self._log(f"[部署中断/失败] {e}")
                self._set_progress(-1, "部署已取消" if self.cancel_event.is_set() else f"部署未完成: {e}")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(e): messagebox.showerror("部署失败", err))
            finally:
                self._set_busy(False)

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()

    # 动作 2：仅扫描语种
    def _start_scan_only(self):
        if self.is_busy:
            return
        src_path = self.input_var.get().strip()
        if not src_path or not os.path.isfile(src_path):
            self._browse_input()
            src_path = self.input_var.get().strip()
            if not src_path or not os.path.isfile(src_path):
                return
        lang, skip = self.lang_var.get(), self.skip_sec_var.get()
        self._set_busy(True, "scan")
        self.status_var.set("正在扫描语言…")
        self._log(f"正在扫描语种与过滤统计: {src_path}")

        def _worker():
            try:
                t0 = time.time()
                data = read_dictionary(src_path)
                keys = list(data.keys())
                scan = scan_entries(keys, forced_lang=lang, skip_secondary=skip)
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
                self._set_progress(0, "扫描失败")
                self.root.after(0, lambda err=str(e): messagebox.showerror("扫描失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    # 动作 3：开始全量翻译（支持可选全自动汉化模式）
    def _is_generic_loc_only(self, game_dir: str) -> bool:
        try:
            resolve_extractable_game_dir(game_dir)
            return False
        except Exception:
            pass
        return inspect_generic_loc_dir(game_dir).supported

    def _start_extract_only(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            self._browse_game_dir()
            game_dir = self.game_dir_var.get().strip()
            if not game_dir or not os.path.isdir(game_dir):
                return
        if self._is_generic_loc_only(game_dir):
            self._jump_to_generic_loc()
            return
        self._set_busy(True, "extract")
        self._set_progress(0.0, "正在从游戏目录直接提取原文...")

        aes_key = (self.ue_aes_key_var.get() or "").strip() or None

        def _worker():
            try:
                t0 = time.time()
                res = extract_from_game_dir(game_dir, log_cb=self._log, aes_key=aes_key)
                for w in res.warnings:
                    self._log(f"[WARN] {w}")
                def _use_extracted(path=res.out_json_path):
                    self.input_var.set(path)
                    if self._screen == 0:
                        self._show_page(1)
                self.root.after(0, _use_extracted)
                dt = time.time() - t0
                msg = f"提取完成（{res.engine}，耗时 {dt:.1f}s）：共 {res.extracted_count:,} 条原文 -> {os.path.basename(res.out_json_path)}"
                self._log(f"[提取成功] {msg}")
                self._set_progress(100.0, msg)

            except Exception as e:
                self._log(f"[提取失败] {e}")
                self._set_progress(0.0, f"提取失败: {e}")
                self.root.after(0, lambda err=str(e): messagebox.showerror("提取失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _check_backend_ready(self) -> bool:
        cfg = load_config()
        if cfg.api_mode == "hybrid" and not (cfg.external_api_base_url and cfg.external_api_model):
            self._show_page(1)
            messagebox.showwarning("混合模式", "请先配置外部 API 地址与模型。")
            return False
        if cfg.api_mode == "external":
            if not cfg.external_api_base_url or not cfg.external_api_model:
                self._show_page(1)
                messagebox.showwarning("外部 API 未配置", "当前处于外部 API 模式，请先点击「外部 API / 混合模式...」填写 Base URL 与模型名称。")
                return False
            return True
        llama_ok, model_ok, _ = check_ready()
        if not (llama_ok and model_ok):
            self._return_page = self._screen
            self._show_page(self._env_page_idx)
            messagebox.showwarning("环境未就绪", "请先在「运行环境」点击部署按钮下载推理引擎与翻译模型（或在「外部 API / 混合模式...」切换全程外部 API）。")
            return False
        return True

    def _start_oneclick_pipeline(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()

        if not game_dir or not os.path.isdir(game_dir):
            self._browse_game_dir()
            game_dir = self.game_dir_var.get().strip()
            if not game_dir or not os.path.isdir(game_dir):
                return
        if self._is_generic_loc_only(game_dir):
            self._jump_to_generic_loc()
            return
        if not self._engine:
            self._inspect_selected_game()
        if not self._allowed.get(self.btn_oneclick_all):
            return
        if not self._check_backend_ready() or not self._confirm_plugins(game_dir):
            return
        self._launch_translation_job(src_path=None, oneclick_game_dir=game_dir)

    def _start_translate(self):
        if self.is_busy:
            return

        src_path = self.input_var.get().strip()
        if not src_path or not os.path.isfile(src_path):
            self._browse_input()
            src_path = self.input_var.get().strip()
            if not src_path or not os.path.isfile(src_path):
                return
        try:
            read_dictionary(src_path)
        except Exception as exc:
            messagebox.showerror("输入文件无效", str(exc))
            return
        if not self._check_backend_ready():
            return
        self._launch_translation_job(src_path=src_path, oneclick_game_dir=None)

    def _launch_translation_job(self, src_path: str | None, oneclick_game_dir: str | None, on_complete_cb=None):
        cfg = load_config()
        cfg.source_lang = self.lang_var.get()
        cfg.skip_secondary_languages = self.skip_sec_var.get()
        cfg.context_mode = self.context_mode_var.get()
        cfg.reuse_memory_path = self.reuse_tm_var.get().strip()
        game = (self._project or oneclick_game_dir) if oneclick_game_dir else (self._generic_loc_state.get("dir") if on_complete_cb else self._project)
        dm, ins = self.unity_demosaic_var.get(), self.unity_inspector_var.get()
        runtime, cheat = self.unity_auto_rt_var.get(), self.include_cheat_box_var.get()
        try:
            fscale = float((self.font_scale_var.get() or "100%").rstrip("%")) / 100.0
        except Exception:
            fscale = 1.0
        want_collect_missing = bool(self.collect_missing_var.get())
        aes_key = (self.ue_aes_key_var.get() or "").strip() or None
        restart = self._restart.get()
        self._restart.set(False)
        _, _, model_rel = check_ready()
        self.cancel_event.clear()
        self._set_busy(True, "translate")
        self._set_progress(0.0, "1/3 提取游戏文本…" if oneclick_game_dir else "正在扫描语种并加载模型...")

        def _worker():
            try:
                cur_src = src_path
                if oneclick_game_dir:
                    self._log(f"[全自动 1/3] 开始直接提取游戏原文: {oneclick_game_dir}")
                    ext_res = extract_from_game_dir(oneclick_game_dir, log_cb=self._log, aes_key=aes_key)
                    for w in ext_res.warnings:
                        self._log(f"[WARN] {w}")
                    cur_src = ext_res.out_json_path
                    self.root.after(0, lambda p=cur_src: self.input_var.set(p))
                    self._set_progress(10, "2/3 扫描并翻译…")
                    self._log(f"[全自动 1/3] 原文提取完成（{ext_res.extracted_count:,} 条）-> {cur_src}")

                if model_rel:
                    cfg.model_path = model_rel
                if self.cancel_event.is_set():
                    self._set_progress(-1, "已停止，尚未开始翻译")
                    return

                t_all = time.time()
                data = read_dictionary(cur_src)
                keys = list(data.keys())
                file_sig = sha256_file_short(cur_src, 8)
                safe_stem = output_id(cur_src, game, file_sig)

                scan = scan_entries(keys, forced_lang=cfg.source_lang, skip_secondary=cfg.skip_secondary_languages)
                p_name = LANG_DISPLAY_ZH.get(scan.primary_lang, scan.primary_lang)
                self._log(
                    f"[语种扫描] 主语言={p_name}({scan.primary_lang}) | 待翻={scan.counts.get('translate',0):,} | "
                    f"跳过中文={scan.counts.get('skip_existing_zh',0):,} | 跳过副语言={scan.counts.get('skip_secondary_lang',0):,} | "
                    f"跳过代码={scan.counts.get('skip_code_or_asset',0):,}"
                )

                glossary = Glossary.load(cfg.glossary_abs_path)
                ckpt_path = os.path.join(WORK_DIR, f"{safe_stem}.jsonl")
                out_path = os.path.join(OUTPUT_DIR, f"{safe_stem}.zh.json")
                report_path = os.path.join(LOGS_DIR, f"{safe_stem}_report.json")
                sample_path = os.path.join(LOGS_DIR, f"{safe_stem}_sample.txt")
                review_path = os.path.join(LOGS_DIR, f"{safe_stem}_review.txt")

                active_model_lbl = (
                    cfg.external_api_model
                    if cfg.api_mode == "external"
                    else os.path.basename(cfg.model_abs_path)
                )
                legacy = os.path.join(WORK_DIR, re.sub(r"[^\w\-]+", "_", Path(cur_src).stem).strip("_") + "_" + file_sig + ".jsonl")
                if not restart and not os.path.isfile(ckpt_path) and os.path.isfile(legacy):
                    self._log("[WARN] 检测到旧版断点，未自动混用。可在旧译文复用中选取对应文件。")
                translate_set = set(scan.to_translate_indices)
                model_mismatch = False
                header_missing = False
                if restart and os.path.isfile(ckpt_path):
                    os.replace(ckpt_path, ckpt_path + f".{time.time_ns()}.bak")
                elif not restart and os.path.isfile(ckpt_path):
                    ckpt_model = read_checkpoint_model(ckpt_path)
                    header_missing = not ckpt_model
                    if header_missing:
                        rep_model = read_report_model(report_path)
                        if rep_model:
                            ckpt_model = rep_model
                    model_mismatch = (
                        bool(ckpt_model) and ckpt_model.lower() != active_model_lbl.lower()
                    ) or (
                        not ckpt_model
                        and cfg.api_mode != "external"
                        and "hy-mt1.5" not in active_model_lbl.lower()
                    )
                    if model_mismatch:
                        os.replace(ckpt_path, ckpt_path + f".{time.time_ns()}.bak")
                        self._log(
                            f"[模型切换] 检测到当前模型 ({active_model_lbl}) 与旧断点模型 ({ckpt_model or 'HY-MT1.5'}) 不一致，"
                            "已自动备份旧断点并启用新模型重新翻译。"
                        )
                done_map, raw_ckpt_lines = load_checkpoint_with_stats(ckpt_path)
                if not restart and not model_mismatch:
                    if header_missing and done_map:
                        if compact_checkpoint(ckpt_path, done_map, active_model_lbl):
                            self._log(f"[断点修复] 已为既有断点补全模型标识头（{active_model_lbl}，保留 {len(done_map):,} 条）。")
                    elif raw_ckpt_lines > max(int(len(done_map) * 1.35) + 200, 1000):
                        if compact_checkpoint(ckpt_path, done_map, active_model_lbl):
                            self._log(f"[断点压缩] 已去重压缩断点文件（{raw_ckpt_lines:,} -> {len(done_map):,} 行）。")
                    valid_hashes = {text_hash(keys[i]) for i in translate_set}
                    rep_cnt = read_report_translated_count(report_path)
                    if not os.path.isfile(ckpt_path) or len(done_map) == 0 or (rep_cnt > len(done_map)):
                        seeded_same = seed_done_map_from_json(
                            out_path,
                            done_map,
                            valid_hashes=valid_hashes,
                            ckpt_path=ckpt_path,
                            model_name=active_model_lbl,
                        )
                        if seeded_same > 0:
                            self._log(f"[续译继承] 从已有译文文件补回 {seeded_same:,} 条已翻译记录。")
                    if len(done_map) == 0:
                        stem_prefix = re.sub(r"[^\w\-]+", "_", Path(cur_src).stem).strip("_")[:80] or "input"
                        prev_outs = find_compatible_previous_outputs(
                            OUTPUT_DIR, LOGS_DIR, stem_prefix, out_path, active_model_lbl
                        )
                        if prev_outs:
                            seeded_prev = seed_done_map_from_json(
                                prev_outs[0],
                                done_map,
                                valid_hashes=valid_hashes,
                                ckpt_path=ckpt_path,
                                model_name=active_model_lbl,
                            )
                            if seeded_prev > 0:
                                self._log(
                                    f"[续译继承] 自动复用同游戏历史译文 {seeded_prev:,} 条（{os.path.basename(prev_outs[0])}）。"
                                )
                tm = load_translation_memory(parse_memory_paths(cfg.reuse_memory_path))
                tm_hits = 0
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
                    if tm.size > 0:
                        tm_val = tm.lookup(k)
                        if tm_val is not None:
                            done_map[h] = tm_val
                            tm_hits += 1
                            seen_hash.add(h)
                            continue
                    seen_hash.add(h)
                    todo_items.append((h, k))

                context_map = None
                if cfg.context_mode:
                    spk_meta = load_speaker_metadata(cur_src)
                    context_map = build_context_map(keys, scan.to_translate_indices, spk_meta, cfg.context_window_size)

                model_lbl = cfg.external_api_model if cfg.api_mode == "external" else os.path.basename(cfg.model_abs_path)
                already_done = max(0, len(translate_set) - len(todo_items))
                grand_total = len(translate_set)
                self._log(
                    f"[计划] 模式={cfg.api_mode} | 模型={model_lbl} | 上下文增强={'开' if cfg.context_mode else '关'} | "
                    f"已有断点={len(done_map)-tm_hits:,} | 旧版复用={tm_hits:,} | 精确术语={exact_hits:,} | 本次待翻={len(todo_items):,}"
                )
                if already_done > 0 and grand_total > 0:
                    init_pct = already_done * 100.0 / grand_total
                    self._set_progress(
                        10 + init_pct * 0.75 if oneclick_game_dir else init_pct,
                        f"已加载断点 {already_done:,}/{grand_total:,}，准备续翻 {len(todo_items):,} 条…",
                    )
                if len(todo_items) > max(100, int(cfg.wave_size or 10000)):
                    self._log(
                        f"[大文本保护] 分波次={int(cfg.wave_size or 10000):,} | 显存KV门控+自适应并发已启用 | "
                        f"每 {int(cfg.snapshot_every or 10000):,} 条自动快照落盘"
                    )

                def _save_partial_snapshot(_done_n, _tot_n):
                    ch_snap = write_dict_json_streaming(
                        out_path, keys, data, translate_set, done_map, glossary, backup_existing=False
                    )
                    snap_report = {
                        "input": cur_src,
                        "output": out_path,
                        "file_sha8": file_sig,
                        "model": model_lbl,
                        "api_mode": cfg.api_mode,
                        "primary_lang": scan.primary_lang,
                        "total_entries": scan.total,
                        "translated_total": ch_snap,
                        "completed": False,
                        "elapsed_s": round(time.time() - t_all, 1),
                    }
                    with open(report_path, "w", encoding="utf-8") as rf:
                        json.dump(snap_report, rf, ensure_ascii=False, indent=2)
                    self._log(f"[自动快照] 已安全落盘累计译文 {ch_snap:,} 条。")

                run_stats = {
                    "done": 0, "ok": 0, "retried_ok": 0, "failed": 0,
                    "tokens": 0, "batch_total": 0, "batch_aligned": 0,
                }
                failed_reviews = []
                ext_refined_ok = 0

                def _prog(done_n, tot_n, epm, tps, rem_s, line):
                    cum_done = already_done + done_n
                    cum_tot = max(already_done + tot_n, 1)
                    pct = cum_done * 100.0 / cum_tot
                    self._set_progress(
                        10 + pct * .75 if oneclick_game_dir else pct,
                        ("2/3 翻译 · " if oneclick_game_dir else "") + f"{cum_done:,}/{cum_tot:,} · {epm:.0f} 条/分 · 预计 {rem_s}s · {line}",
                    )

                if todo_items:
                    write_checkpoint_header(ckpt_path, active_model_lbl)
                    if cfg.api_mode == "external":
                        conc = max(1, min(32, int(cfg.external_api_concurrency or 4)))
                        self._log(f"[外部 API] 启动外部推理通道 ({cfg.external_api_model}，并发={conc})")
                        new_res, failed_reviews, run_stats = asyncio.run(
                            run_batch_async(
                                cfg.external_api_base_url,
                                todo_items,
                                scan.primary_lang,
                                glossary,
                                cfg,
                                ckpt_path,
                                conc,
                                progress_cb=_prog,
                                log_cb=self._log,
                                cancel_event=self.cancel_event,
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
                        if failed_reviews and not self.cancel_event.is_set():
                            sens_rec, failed_reviews, _sens_stats = handle_external_sensitive_failures(
                                failed_reviews,
                                scan.primary_lang,
                                glossary,
                                cfg,
                                ckpt_path=ckpt_path,
                                context_map=context_map,
                                log_cb=self._log,
                                cancel_event=self.cancel_event,
                            )
                            done_map.update(sens_rec)
                            run_stats["failed"] = len(failed_reviews)
                    else:
                        with LlamaServer(cfg) as srv:
                            eff = srv.effective_parallel()
                            conc = cfg.concurrency if cfg.concurrency > 0 else eff
                            conc = min(conc, eff)
                            vram = query_gpu_vram_mb()
                            v_txt = f"，实时显存 {vram[1]-vram[0]}/{vram[1]} MiB" if vram else ""
                            mode_txt = "上下文增强模式" if cfg.context_mode else f"短句微包={cfg.micro_batch_size}条"
                            self._log(f"[引擎就绪] 并发槽={eff}，{mode_txt}{v_txt}")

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

                        if (
                            cfg.api_mode == "hybrid"
                            and failed_reviews
                            and not self.cancel_event.is_set()
                            and cfg.external_api_base_url
                            and cfg.external_api_model
                        ):
                            refined, failed_reviews, ext_refined_ok = asyncio.run(
                                refine_failed_with_external_api(
                                    failed_reviews,
                                    scan.primary_lang,
                                    glossary,
                                    cfg,
                                    ckpt_path=ckpt_path,
                                    context_map=context_map,
                                    log_cb=self._log,
                                    cancel_event=self.cancel_event,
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
                    "input": cur_src,
                    "output": out_path,
                    "file_sha8": file_sig,
                    "model": model_lbl,
                    "api_mode": cfg.api_mode,
                    "context_mode": cfg.context_mode,
                    "primary_lang": scan.primary_lang,
                    "total_entries": scan.total,
                    "tm_reused_hits": tm_hits,
                    "external_refined_ok": ext_refined_ok,
                    "translated_total": changed,
                    "translated_this_run": run_stats["done"],
                    "micro_batch_aligned": f"{run_stats['batch_aligned']}/{run_stats['batch_total']}",
                    "failed_or_fallback": run_stats["failed"],
                    "completed": not self.cancel_event.is_set() and not run_stats["failed"],
                    "elapsed_s": elapsed,
                }
                with open(report_path, "w", encoding="utf-8") as f:
                    json.dump(report, f, ensure_ascii=False, indent=2)

                if not on_complete_cb:
                    self.root.after(0, lambda: self._bind_output(out_path))
                counts = f"成功 {run_stats['ok']} · 复用 {tm_hits} · 术语 {exact_hits} · 重试成功 {run_stats['retried_ok']} · 失败 {run_stats['failed']}"
                self._log(counts)
                if self.cancel_event.is_set():
                    self._log(f"[已暂停] 已保存断点与阶段性译文 ({changed:,} 条)，下次点击「一键汉化」或「继续翻译」均会自动续跑。")
                    def _mark_resume_btn():
                        self._has_checkpoint = True
                        self.btn_translate.configure(text="继续翻译")
                    self.root.after(0, _mark_resume_btn)
                    self._set_progress(-1, f"已暂停并保存断点（累计已翻 {changed:,} 条）")
                elif run_stats["failed"]:
                    self.root.after(0, lambda: self.btn_translate.configure(text="继续翻译"))
                    self._set_progress(100, "部分完成，未自动安装 · " + counts)
                    self._log(f"[警告] 请先检查 {review_path}")
                elif oneclick_game_dir:
                    self._log(f"[全自动 3/3] 正在向游戏安装无损中文补丁: {oneclick_game_dir}")
                    dm_mode = DEMOSAIC_KEY_BY_LABEL.get(dm, "none")
                    ins_mode = UNITY_INSPECTOR_KEY_BY_LABEL.get(ins, "none")
                    eng, pmsg = install_patch_to_game(
                        out_path,
                        oneclick_game_dir,
                        forced_engine="auto",
                        install_unity_runtime=runtime,
                        log_cb=self._log,
                        unity_demosaic_mode=dm_mode,
                        unity_inspector_mode=ins_mode,
                        include_cheat_box=cheat,
                        progress_cb=lambda frac, txt: self._set_progress(85 + frac * 15.0, "3/3 安装 · " + txt),
                        cancel_event=self.cancel_event,
                        font_scale=fscale,
                        collect_missing=want_collect_missing,
                        aes_key=aes_key,
                    )
                    self._log(f"[全自动完成:{eng}] {pmsg}")
                    self._set_progress(100.0, f"全自动汉化完成！已翻译 {changed:,} 条并打好补丁，可直接启动游戏！")
                    il2cpp_tip = (
                        "\n\n【重要提示 — Unity IL2CPP 首次启动】\n"
                        "本游戏为 IL2CPP 架构，首次启动需等待 10~30 秒初始化代理程序集，期间黑屏/无响应属正常现象，请耐心等待切勿中途强关！"
                        if ("IL2CPP" in pmsg and "已安装 BepInEx" in pmsg)
                        else ""
                    )
                    if il2cpp_tip:
                        self._log(il2cpp_tip)
                    self.root.after(0, self._on_game_dir_changed)
                else:
                    if cfg.auto_build_patch and cfg.auto_build_patch != "none" and on_complete_cb is None:
                        pkgs = build_patches_for_output(out_path, engine=cfg.auto_build_patch)
                        for p in pkgs:
                            self._log(f"[补丁包] 已自动生成便携补丁包: {p}")
                    self._log(f"[完成] 译文已保存: {out_path}（累计 {changed:,} 条，耗时 {elapsed:.1f}s）")
                    self._set_progress(100, "完成 · " + counts)
                    if on_complete_cb is not None:
                        self.root.after(0, lambda p=out_path: on_complete_cb(p))

            except Exception as e:
                self._log(f"[翻译失败] {e}")
                self._set_progress(-1, "已取消，请检查当前阶段" if self.cancel_event.is_set() else f"出错: {e}")
                if self.cancel_event.is_set():
                    return
                self.root.after(0, lambda err=str(e): messagebox.showerror("翻译出错", err))
            finally:
                self._set_busy(False)

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()

    # 动作 4：安装/导出/卸载补丁
    def _collect_missing_strings(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择有效的游戏根目录。")
            return
        try:
            out_path, count, sources = collect_runtime_missing_strings(game_dir)
        except Exception as exc:
            messagebox.showerror("收集漏翻失败", str(exc))
            return
        if count == 0:
            messagebox.showinfo(
                "未发现漏翻词条",
                "未在游戏目录中找到未翻译的运行时漏翻记录。\n"
                "提示：可先勾选「收集运行时漏翻词条」重新安装补丁并试玩数分钟，或对 Unity 游戏运行后再点击此按钮导入 _AutoGeneratedTranslations.txt。",
            )
            return
        self.input_var.set(out_path)
        self._log(f"[漏翻补采] 从 {len(sources)} 个来源收集到 {count:,} 条未翻译词条 -> {out_path}")
        self._show_page(1)
        messagebox.showinfo(
            "漏翻收集完成",
            f"已收集 {count:,} 条未翻译词条并填入「文件翻译」：\n{out_path}\n\n可直接点击「开始翻译」进行增量补翻。",
        )

    def _install_patch(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择有效的游戏根目录。")
            return
        json_path = self._translation(game_dir)
        if not json_path or not self._confirm_plugins(game_dir):
            return
        install_unity_rt = self.unity_auto_rt_var.get()
        dm_mode = DEMOSAIC_KEY_BY_LABEL.get(self.unity_demosaic_var.get(), "none")
        ins_mode = UNITY_INSPECTOR_KEY_BY_LABEL.get(self.unity_inspector_var.get(), "none")
        want_cb = self.include_cheat_box_var.get()
        try:
            fscale = float((self.font_scale_var.get() or "100%").rstrip("%")) / 100.0
        except Exception:
            fscale = 1.0
        want_collect_missing = bool(self.collect_missing_var.get())
        aes_key = (self.ue_aes_key_var.get() or "").strip() or None
        self.cancel_event.clear()
        self._set_busy(True, "deploy")
        self._set_progress(0.0, "正在安装中文补丁 · " + os.path.basename(game_dir))

        def _worker():
            try:
                eng, msg = install_patch_to_game(
                    json_path,
                    game_dir,
                    forced_engine="auto",
                    install_unity_runtime=install_unity_rt,
                    log_cb=self._log,
                    unity_demosaic_mode=dm_mode,
                    unity_inspector_mode=ins_mode,
                    include_cheat_box=want_cb,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                    font_scale=fscale,
                    collect_missing=want_collect_missing,
                    aes_key=aes_key,
                )
                self._log(f"[安装补丁:{eng}] {msg}")
                self._set_progress(100.0, f"补丁安装成功 ({eng})")
                self.root.after(0, lambda: self._on_game_dir_changed())
                il2cpp_tip = (
                    "\n\n【重要提示 — Unity IL2CPP 首次启动】\n"
                    "本游戏为 IL2CPP 架构，首次启动需等待 10~30 秒初始化代理程序集，期间黑屏/无响应属正常现象，请耐心等待切勿中途强关！"
                    if ("IL2CPP" in msg and "已安装 BepInEx" in msg)
                    else ""
                )
                if il2cpp_tip:
                    self._log(il2cpp_tip)
            except Exception as e:
                self._log(f"[安装补丁失败] {e}")
                self._set_progress(-1, "安装已取消" if self.cancel_event.is_set() else f"补丁安装失败: {e}")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(e): messagebox.showerror("补丁安装失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_unity_demosaic(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择有效的 Unity 游戏根目录。")
            return

        dm_mode = DEMOSAIC_KEY_BY_LABEL.get(self.unity_demosaic_var.get(), "none")
        ensure_bep = self.unity_auto_rt_var.get()
        self.cancel_event.clear()
        self._set_busy(True, "deploy")
        self._set_progress(0.0, "正在应用 Unity 去码插件配置（按需通过 33Turbo 静默下载并校验 SHA-256）...")

        def _worker():
            try:
                msg = apply_unity_demosaic_to_game(
                    game_dir,
                    mode=dm_mode,
                    ensure_bepinex=ensure_bep,
                    log_cb=self._log,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                )
                self._log(f"[Unity去码] {msg}")
                self._set_progress(100.0, "Unity 去码配置已更新")
                self.root.after(0, lambda: self._on_game_dir_changed())

            except Exception as e:
                self._log(f"[Unity去码失败] {e}")
                self._set_progress(0.0, f"去码配置失败: {e}")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(e): messagebox.showerror("Unity 去码配置失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_unity_inspector(self):
        if self.is_busy:
            return
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择有效的 Unity 游戏根目录。")
            return

        ins_mode = UNITY_INSPECTOR_KEY_BY_LABEL.get(self.unity_inspector_var.get(), "none")
        ensure_bep = self.unity_auto_rt_var.get()
        self.cancel_event.clear()
        self._set_busy(True, "deploy")
        self._set_progress(0.0, "正在应用 Unity 数值检查器配置（按需通过 33Turbo 静默下载并校验 SHA-256）...")

        def _worker():
            try:
                msg = apply_unity_inspector_to_game(
                    game_dir,
                    mode=ins_mode,
                    ensure_bepinex=ensure_bep,
                    log_cb=self._log,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                )
                self._log(f"[Unity检查器] {msg}")
                self._set_progress(100.0, "Unity 检查器配置已更新")
                self.root.after(0, lambda: self._on_game_dir_changed())

            except Exception as e:
                self._log(f"[Unity检查器失败] {e}")
                self._set_progress(0.0, f"检查器配置失败: {e}")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(e): messagebox.showerror("Unity 检查器配置失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _android_form(self, mode):
        for key, panel in self._android_forms.items():
            panel.pack_forget()
        for i, button in enumerate((self.btn_patch_apk, self.btn_win_to_apk, self.btn_joiplay_export)):
            button.configure(style="Primary.TButton" if mode == i else "TButton")
        if mode in self._android_forms:
            self._android_forms[mode].pack(fill="x")
            return
        frame = self._android_forms[mode] = ttk.Frame(self._android)
        frame.pack(fill="x")
        return frame

    def _apk_status(self, parent):
        signer = Path(ROOT, "20_env", "apk_keystore", "local_apk_signer.json")
        label = ("本地签名 " + sha256_file_short(str(signer), 10)) if signer.is_file() else "首次打包将生成本地签名"
        ttk.Label(parent, text=label + "   ·   更换签名可能需要卸载原包，请先备份存档", style="Sub.TLabel").pack(anchor="w")

    def _apk_done(self, path, msg):
        self._log(f"打包完成 {path}  {msg}")
        self._last_apk = path
        self._set_progress(100, "已保存 " + path)

    def _open_apk_patch_dialog(self):
        if self.is_busy:
            return
        win = self._android_form(0)
        if win is None:
            return
        cancel = threading.Event()

        wrap_w = min(660, max(500, win.winfo_screenwidth() - 180))
        frm = ttk.Frame(win, padding=0)
        frm.pack(fill=tk.BOTH, expand=True)

        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))

        apk_var = tk.StringVar(value="")
        info_var = tk.StringVar(value="请选择目标游戏的 .apk 安装包（仅扫描清单，不解压原包）")
        json_var = tk.StringVar(value="")
        match_warn_var = tk.StringVar(value="")
        out_var = tk.StringVar(value="")
        dlg_state = {"busy": False, "auto_json": "", "apk_title": "", "apk_path": ""}

        def _refresh_match_warn(*_args):
            ap = apk_var.get().strip()
            jp = json_var.get().strip()
            if ap and os.path.isfile(ap) and jp and os.path.isfile(jp):
                cached_title = dlg_state["apk_title"] if ap == dlg_state["apk_path"] else None
                ok, warn = check_apk_json_match(ap, jp, apk_title=cached_title)
                match_warn_var.set("" if ok else f"⚠ {warn}")
            elif ap and os.path.isfile(ap) and not jp:
                match_warn_var.set(
                    "提示：未在 50_output 自动匹配到该 APK 对应的译文，请手动选择对应游戏的 .zh.json"
                    "（如尚未汉化，请先在「01 游戏汉化」完成翻译）。"
                )
            else:
                match_warn_var.set("")

        row1 = ttk.Frame(frm)
        row1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(row1, text="源 APK 文件:", width=12).pack(side=tk.LEFT)
        ttk.Entry(row1, textvariable=apk_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _update_apk_info(path: str):
            if not path or not os.path.isfile(path):
                dlg_state["apk_path"] = ""
                dlg_state["apk_title"] = ""
                info_var.set("请选择有效的 .apk 文件")
                _refresh_match_warn()
                return
            try:
                res = inspect_apk(path)
                dlg_state["apk_path"] = path
                dlg_state["apk_title"] = res.game_title
                prefix = "[支持] " if res.engine != "unsupported" else "[暂不支持] "
                info_var.set(prefix + res.summary + f"   ·   {os.path.getsize(path)/2**20:.1f} MiB")
                dlg_state["supported"] = res.engine != "unsupported"
                if not out_var.get().strip():
                    stem, ext = os.path.splitext(os.path.abspath(path))
                    out_var.set(f"{stem}_zh_signed{ext or '.apk'}")
                cur_jp = json_var.get().strip()
                if not cur_jp or cur_jp == dlg_state["auto_json"]:
                    matched = find_matching_translated_json(path, apk_title=res.game_title)
                    dlg_state["auto_json"] = matched
                    json_var.set(matched)
                _refresh_match_warn()
            except Exception as exc:
                dlg_state["apk_path"] = ""
                dlg_state["apk_title"] = ""
                info_var.set(f"[识别失败] {exc}")
                _refresh_match_warn()

        def _browse_apk():
            p = filedialog.askopenfilename(
                parent=self.root,
                title="选择要注入中文补丁的游戏 APK",
                filetypes=[("Android 安装包", "*.apk"), ("所有文件", "*.*")],
            )
            if p:
                apk_var.set(p)


        def source_changed(*_):
            path = apk_var.get().strip()
            dlg_state["supported"] = False
            out_var.set("")
            json_var.set("")
            dlg_state["auto_json"] = ""
            win.after(280, lambda: _update_apk_info(path) if path == apk_var.get().strip() and not dlg_state["busy"] else None)
        apk_var.trace_add("write", source_changed)

        btn_b_apk = ttk.Button(row1, text="浏览...", command=_browse_apk)
        btn_b_apk.pack(side=tk.LEFT)

        lbl_info = ttk.Label(frm, textvariable=info_var, style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT)
        lbl_info.pack(anchor=tk.W, pady=(0, 8))

        row2 = ttk.Frame(frm)
        row2.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row2, text="译文 JSON:", width=12).pack(side=tk.LEFT)
        ttk.Entry(row2, textvariable=json_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_json():
            p = filedialog.askopenfilename(
                parent=self.root,
                title="选择已翻译的 .zh.json 文件",
                initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
                filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
            )
            if p:
                json_var.set(p)

        btn_b_json = ttk.Button(row2, text="浏览...", command=_browse_json)
        btn_b_json.pack(side=tk.LEFT)

        lbl_match_warn = ttk.Label(
            frm,
            textvariable=match_warn_var,
            style="Warn.TLabel",
            wraplength=wrap_w,
            justify=tk.LEFT,
        )
        lbl_match_warn.pack(anchor=tk.W, pady=(0, 6))
        json_var.trace_add("write", _refresh_match_warn)

        row3 = ttk.Frame(frm)
        row3.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row3, text="输出 APK:", width=12).pack(side=tk.LEFT)
        ttk.Entry(row3, textvariable=out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_out():
            cur = out_var.get().strip()
            p = filedialog.asksaveasfilename(
                parent=self.root,
                title="保存已签名的中文 APK",
                initialdir=os.path.dirname(cur) if cur else OUTPUT_DIR,
                initialfile=os.path.basename(cur) if cur else "game_zh_signed.apk",
                defaultextension=".apk",
                filetypes=[("Android 安装包", "*.apk")],
            )
            if p:
                out_var.set(p)

        btn_b_out = ttk.Button(row3, text="另存为...", command=_browse_out)
        btn_b_out.pack(side=tk.LEFT)

        cheat_var = tk.BooleanVar(value=False)
        chk_apk_cb = ttk.Checkbutton(
            frm,
            text="附带 RPG 数据修改箱（Ren'Py / WebView 右上角「改」呼出，默认关闭）",
            variable=cheat_var,
        )
        chk_apk_cb.pack(anchor=tk.W, pady=(0, 8))

        self._apk_status(frm)

        prog_var = tk.DoubleVar(value=0.0)
        prog_bar = ttk.Progressbar(frm, variable=prog_var, maximum=100.0)
        prog_bar.pack(fill=tk.X, pady=(0, 4))
        st_var = tk.StringVar(value="就绪")
        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT).pack(
            anchor=tk.W, pady=(0, 10)
        )

        def _safe_ui(fn):
            try:
                if win.winfo_exists():
                    win.after(0, fn)
            except Exception:
                pass

        def _start_patch():
            if dlg_state["busy"]:
                return
            ap = apk_var.get().strip()
            _update_apk_info(ap)
            if self.is_busy or not dlg_state.get("supported") or ap != dlg_state.get("apk_path"):
                st_var.set("请先选择受支持的 APK")
                return
            jp = json_var.get().strip()
            op = out_var.get().strip()
            if not ap or not os.path.isfile(ap):
                messagebox.showwarning("提示", "请先选择有效的源 APK 文件。", parent=self.root)
                return
            if not jp or not os.path.isfile(jp):
                messagebox.showwarning("提示", "请先选择有效的已翻译 .zh.json 文件。", parent=self.root)
                return
            if not op.lower().endswith(".apk") or project_key(op) in (project_key(ap),project_key(jp)):
                messagebox.showerror("输出文件无效", "请另选 APK 输出路径，不能覆盖源文件。", parent=self.root)
                return
            if os.path.isfile(op) and not messagebox.askyesno("确认替换", op + "\n覆盖已有文件？", default="no", parent=self.root):
                return
            try:
                data = read_dictionary(jp)
                self._log(f"APK 注入预检 · 共 {len(data)} 条 · 变化 {sum(k != v for k,v in data.items())} 条")
            except Exception as exc:
                messagebox.showerror("译文无效", str(exc), parent=self.root)
                return
            cached_title = dlg_state["apk_title"] if ap == dlg_state["apk_path"] else None
            match_ok, match_warn = check_apk_json_match(ap, jp, apk_title=cached_title)
            if not match_ok:
                if not messagebox.askyesno(
                    "译文与 APK 不匹配 — 防呆确认",
                    match_warn + "\n\n确定仍要强行注入这份译文吗？",
                    icon="warning",
                    default="no",
                    parent=self.root,
                ):
                    return
            dlg_state["busy"] = True
            cancel.clear()
            self._apk_cancel = cancel
            self._set_busy(True, "apk")
            self.status_var.set("正在打包 APK…")
            freeze(frm, True)
            enable(stop, True)
            prog_var.set(0.0)
            st_var.set("正在准备注入并签名...")

            want_cb = cheat_var.get()

            def _worker():
                try:
                    _eng, saved_apk, msg = patch_apk_with_json(
                        jp,
                        ap,
                        out_apk_path=op or None,
                        log_cb=self._log,
                        progress_cb=lambda frac, txt: _safe_ui(
                            lambda f=frac, t=txt: (prog_var.set(f * 100.0), st_var.set(t), self._set_progress(f * 100, t))
                        ),
                        cancel_event=cancel,
                        include_cheat_box=want_cb,
                    )

                    def _done_ok():
                        dlg_state["busy"] = False
                        freeze(frm, False)
                        self._set_busy(False)
                        prog_var.set(100.0)
                        st_var.set(f"完成：{os.path.basename(saved_apk)}")
                        self._apk_done(saved_apk, msg)

                    _safe_ui(_done_ok)
                except Exception as exc:
                    err_s = str(exc) or type(exc).__name__
                    self._log(f"[APK注入失败] {err_s}")

                    def _done_err():
                        dlg_state["busy"] = False
                        freeze(frm, False)
                        self._set_busy(False)
                        st_var.set(f"失败：{err_s.splitlines()[0]}")
                        if cancel.is_set():
                            st_var.set("已取消")
                            self.status_var.set("打包已取消")
                            return
                        messagebox.showerror("APK 注入失败", err_s, parent=self.root)

                    _safe_ui(_done_err)

            threading.Thread(target=_worker, daemon=True).start()

        def _close():
            if dlg_state["busy"]:
                cancel.set()
                st_var.set("正在取消，等待临时文件清理完成…")
        btn_run = ttk.Button(btns, text="开始注入并签名", style="Primary.TButton", command=_start_patch)
        btn_run.pack(side=tk.LEFT)
        stop = ttk.Button(btns, text="取消任务", command=_close, state="disabled")
        stop.pack(side=tk.RIGHT)
        ttk.Button(btns, text="定位输出", command=lambda: _open_path(os.path.dirname(out_var.get()) or OUTPUT_DIR)).pack(side=tk.RIGHT, padx=6)

    def _open_win_to_apk_dialog(self):
        if self.is_busy:
            return
        win = self._android_form(1)
        if win is None:
            return

        wrap_w = min(680, max(520, win.winfo_screenwidth() - 180))
        frm = ttk.Frame(win, padding=0)
        frm.pack(fill=tk.BOTH, expand=True)

        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))

        ttk.Label(
            frm,
            text=(
                "【实验性】仅支持：独立 Twine / RPGM MV&MZ(NW.js) / Tyrano / 通用 HTML5。\n"
                "暂不支持 Unity/Wolf/Kirikiri/RPGM XP-VX-Ace；Ren'Py 请上传官版安卓 APK 用「注入到 APK...」。"
            ),
            style="Warn.TLabel",
            wraplength=wrap_w,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 10))

        self._apk_status(frm)
        game_var = tk.StringVar(value=self.game_dir_var.get().strip())
        info_var = tk.StringVar(value="请选择支持的 HTML5 系 Windows 游戏根目录")
        json_var = tk.StringVar(value="")
        name_var = tk.StringVar(value="")
        icon_var = tk.StringVar(value="")
        out_var = tk.StringVar(value="")
        tpl_var = tk.StringVar(value="")
        mode = tk.StringVar(value="自动继承")
        dlg_state = {"busy": False, "job": None, "generation": 0, "auto": ""}
        cancel = threading.Event()

        self._win_game_var = game_var
        def _mode_changed(*_):
            manual = mode.get() == "指定文件"
            patch_box.configure(state="normal" if manual else "readonly")
            json_var.set(dlg_state["auto"] if mode.get() == "自动继承" else "")

        def _game_changed(*_):
            dlg_state["generation"] += 1
            if dlg_state["job"] is not None:
                win.after_cancel(dlg_state["job"])
            dlg_state["auto"] = ""
            patch_box.configure(values=())
            mode.set("自动继承")
            for field in (name_var, icon_var, out_var):
                field.set("")
            gd = game_var.get().strip()
            info_var.set("正在检查目录、资源和译文…")
            dlg_state["job"] = win.after(320, lambda: _scan(gd, dlg_state["generation"]))

        def _scan(gd, generation):
            dlg_state["job"] = None
            if not gd or not os.path.isdir(gd):
                info_var.set("请选择有效的 Windows 游戏根目录")
                return
            result = []
            def _inspect():
                try:
                    result.append(inspect_win_game_for_apk(gd))
                except Exception as exc:
                    result.append(str(exc))
            def _poll():
                if generation != dlg_state["generation"] or dlg_state["busy"]:
                    return
                if not result:
                    win.after(70, _poll)
                elif isinstance(result[0], str):
                    info_var.set(result[0])
                else:
                    _show_result(result[0])
            threading.Thread(target=_inspect, daemon=True).start()
            _poll()

        def _show_result(res):
            dlg_state["auto"] = res.detected_patch_path
            patch_box.configure(values=res.patch_candidates)
            if mode.get() == "自动继承":
                json_var.set(res.detected_patch_path)
            msg = res.summary
            if res.warnings:
                msg += "\n" + "；".join(res.warnings)
            info_var.set(msg if len(msg) <= 225 else msg[:224] + "…")
            if res.supported:
                if not name_var.get().strip():
                    name_var.set(res.default_app_name)
                if not icon_var.get().strip() and res.default_icon_path:
                    icon_var.set(res.default_icon_path)
                if not out_var.get().strip():
                    safe_nm = re.sub(r'[\\/:*?"<>|]+', "_", res.default_app_name).strip(" ._") or "webgame"
                    out_var.set(os.path.join(os.path.dirname(res.game_root), f"{safe_nm}_android_exp.apk"))

        row1 = ttk.Frame(frm)
        row1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(row1, text="PC 游戏目录:", width=13).pack(side=tk.LEFT)
        ttk.Entry(row1, textvariable=game_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_game():
            d = filedialog.askdirectory(parent=self.root, title="选择支持的 HTML5 系 Windows 游戏根目录")
            if d:
                game_var.set(d)

        btn_b_game = ttk.Button(row1, text="浏览...", command=_browse_game)
        btn_b_game.pack(side=tk.LEFT)

        ttk.Label(frm, textvariable=info_var, style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT).pack(
            anchor=tk.W, pady=(0, 8)
        )

        row2 = ttk.Frame(frm)
        row2.pack(fill=tk.X, pady=(0, 6))
        selector = ttk.Combobox(row2, width=10, state="readonly", textvariable=mode,
                                values=("自动继承", "指定文件", "不含译文"))
        selector.pack(side=tk.LEFT)
        patch_box = ttk.Combobox(row2, textvariable=json_var, state="readonly")
        patch_box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        mode.trace_add("write", _mode_changed)
        game_var.trace_add("write", _game_changed)
        patch_box.bind("<<ComboboxSelected>>", lambda e: _choose_patch(json_var.get()))

        def _choose_patch(path):
            mode.set("指定文件")
            json_var.set(path)

        def _browse_json():
            p = filedialog.askopenfilename(
                parent=self.root,
                title="选择可选的已翻译 .zh.json 或 zh_patch_data.js",
                initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
                filetypes=[("译文 JSON / JS", "*.json;*.js"), ("所有文件", "*.*")],
            )
            if p:
                _choose_patch(p)

        def _clear_json():
            mode.set("不含译文")

        btn_b_json = ttk.Button(row2, text="浏览...", command=_browse_json)
        btn_b_json.pack(side=tk.LEFT, padx=(0, 4))
        btn_clr_json = ttk.Button(row2, text="清空", width=5, command=_clear_json)
        btn_clr_json.pack(side=tk.LEFT)

        row3 = ttk.Frame(frm)
        row3.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row3, text="应用名称:", width=13).pack(side=tk.LEFT)
        ttk.Entry(row3, textvariable=name_var, width=22).pack(side=tk.LEFT, padx=(6, 10))
        ttk.Label(row3, text="图标(PNG):").pack(side=tk.LEFT)
        ttk.Entry(row3, textvariable=icon_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_icon():
            p = filedialog.askopenfilename(
                parent=self.root,
                title="选择自定义图标 (PNG，可选)",
                filetypes=[("PNG 图片", "*.png")],
            )
            if p:
                icon_var.set(p)

        btn_b_icon = ttk.Button(row3, text="浏览...", command=_browse_icon)
        btn_b_icon.pack(side=tk.LEFT)

        row4 = ttk.Frame(frm)
        row4.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row4, text="输出 APK:", width=13).pack(side=tk.LEFT)
        ttk.Entry(row4, textvariable=out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_out():
            cur = out_var.get().strip()
            p = filedialog.asksaveasfilename(
                parent=self.root,
                title="另存为独立 APK",
                initialdir=os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else OUTPUT_DIR,
                initialfile=os.path.basename(cur) if cur else "webgame_android_exp.apk",
                defaultextension=".apk",
                filetypes=[("Android 安装包", "*.apk")],
            )
            if p:
                out_var.set(p)

        btn_b_out = ttk.Button(row4, text="另存为...", command=_browse_out)
        btn_b_out.pack(side=tk.LEFT)

        row5 = ttk.Frame(frm)
        row5.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(row5, text="壳模板(留空自动):", width=13).pack(side=tk.LEFT)
        ttk.Entry(row5, textvariable=tpl_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_tpl():
            p = filedialog.askopenfilename(
                parent=self.root,
                title="选择本地 lgt_webview_shell.apk 模板（留空自动下载缓存）",
                filetypes=[("壳模板 APK", "*.apk")],
            )
            if p:
                tpl_var.set(p)

        btn_b_tpl = ttk.Button(row5, text="浏览...", command=_browse_tpl)
        btn_b_tpl.pack(side=tk.LEFT)

        row3.pack_forget()
        row5.pack_forget()
        def advanced():
            if row3.winfo_manager():
                row3.pack_forget()
                row5.pack_forget()
            else:
                row3.pack(fill="x", before=row4, pady=4)
                row5.pack(fill="x", after=row4, pady=4)
        ttk.Button(frm, text="高级设置 · 名称、图标、壳模板", command=advanced).pack(anchor="w", pady=4)
        row6 = ttk.Frame(frm)
        row6.pack(fill=tk.X, pady=(0, 6))
        cheat_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            row6,
            text="附带 RPG 数据修改箱（MV/MZ/Twine 游戏内右上角「改」呼出，默认关闭）",
            variable=cheat_var,
        ).pack(anchor=tk.W)

        ttk.Label(
            frm,
            text=(
                "自动继承会优先使用有效的 JSON，其次为 JS。可从下拉列表指定文件，清空即不含译文。"
                "请保留原游戏目录、应用名和签名密钥，变更可能影响覆盖安装和存档。壳模板可离线指定。"
            ),
            style="Sub.TLabel",
            wraplength=wrap_w,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 8))

        prog_var = tk.DoubleVar(value=0.0)
        ttk.Progressbar(frm, variable=prog_var, maximum=100.0).pack(fill=tk.X, pady=(0, 4))
        st_var = tk.StringVar(value="就绪")
        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT).pack(
            anchor=tk.W, pady=(0, 10)
        )

        def _safe_ui(fn):
            try:
                if win.winfo_exists():
                    win.after(0, fn)
            except Exception:
                pass

        def _start_convert():
            if dlg_state["busy"]:
                return
            gd = game_var.get().strip()
            if not gd or not os.path.isdir(gd):
                messagebox.showwarning("提示", "请先选择有效的 Windows 游戏根目录。", parent=self.root)
                return
            if mode.get() == "指定文件" and not os.path.isfile(json_var.get().strip()):
                messagebox.showwarning("译文不可用", "请选择有效的译文文件，或切换到自动继承 / 不含译文。", parent=self.root)
                return
            if mode.get() == "指定文件":
                match_ok, match_warn = check_target_json_match(gd, json_var.get().strip())
                if not match_ok:
                    if not messagebox.askyesno(
                        "译文与游戏目录不匹配 — 防呆确认",
                        match_warn + "\n\n确定仍要使用这份译文打包吗？",
                        icon="warning",
                        default="no",
                        parent=self.root,
                    ):
                        return
            if mode.get() == "自动继承" and not dlg_state["auto"]:
                if not messagebox.askokcancel("自动继承", "尚未找到有效补丁。转换时将重新检查，若没有补丁则输出原文 APK。继续吗？", parent=self.root):
                    return
            if not out_var.get().strip():
                _browse_out()
                if not out_var.get().strip():
                    return
            op = out_var.get().strip()
            if self.is_busy or not op.lower().endswith(".apk") or project_key(op) in {project_key(x.get().strip()) for x in (tpl_var, json_var, icon_var)}:
                st_var.set("请另选 APK 输出路径，不能覆盖输入文件。")
                return
            if os.path.isfile(out_var.get().strip()):
                if not messagebox.askyesno("确认替换", "验签成功后将替换已有 APK，继续吗？", parent=self.root):
                    return
            dlg_state["busy"] = True
            self._apk_cancel = cancel
            self._set_busy(True, "apk")
            self.status_var.set("正在打包 APK…")
            enable(stop, True)
            dlg_state["generation"] += 1
            if dlg_state["job"] is not None:
                win.after_cancel(dlg_state["job"])
                dlg_state["job"] = None
            cancel.clear()
            fields = [c for row in (row1, row2, row3, row4, row5, row6, btns)
                      for c in row.winfo_children() if isinstance(c, (ttk.Entry, ttk.Button, ttk.Checkbutton))
                      and (row is not btns or c is btn_run)]
            saved_states = [(c, c.cget("state")) for c in fields]
            def _unlock():
                dlg_state["busy"] = False
                self._set_busy(False)
                enable(stop, False)
                for widget, state in saved_states:
                    widget.configure(state=state)
            for widget in fields:
                widget.configure(state=tk.DISABLED)
            prog_var.set(0.0)
            st_var.set("正在准备转换...")

            jp = json_var.get().strip() if mode.get() == "指定文件" else None
            nm = name_var.get().strip() or None
            ic = icon_var.get().strip() or None
            op = out_var.get().strip() or None
            tp = tpl_var.get().strip() or None
            auto_detect = mode.get() == "自动继承"
            want_cb = cheat_var.get()

            def _worker():
                try:
                    _sub, saved_apk, msg = build_apk_from_win_game(
                        gd,
                        out_apk_path=op,
                        json_path=jp,
                        app_name=nm,
                        icon_png_path=ic,
                        template_apk_path=tp,
                        log_cb=self._log,
                        progress_cb=lambda frac, txt: _safe_ui(
                            lambda f=frac, t=txt: (prog_var.set(f * 100.0), st_var.set(t), self._set_progress(f * 100, t))
                        ),
                        cancel_event=cancel,
                        auto_detect_patch=auto_detect,
                        include_cheat_box=want_cb,
                    )

                    def _ok():
                        _unlock()
                        prog_var.set(100.0)
                        st_var.set(f"完成：{os.path.basename(saved_apk)}")
                        self._apk_done(saved_apk, msg)

                    _safe_ui(_ok)
                except Exception as exc:
                    err_s = str(exc) or type(exc).__name__
                    self._log(f"[Win转APK失败] {err_s}")

                    def _err():
                        _unlock()
                        if cancel.is_set():
                            st_var.set("已取消")
                            self.status_var.set("打包已取消")
                            return
                        st_var.set(f"失败：{err_s.splitlines()[0]}")
                        messagebox.showerror("转换失败", err_s, parent=self.root)

                    _safe_ui(_err)

            threading.Thread(target=_worker, daemon=True).start()

        def _close():
            if dlg_state["busy"]:
                cancel.set()
                st_var.set("正在取消，等待临时文件清理完成…")
                return

        btn_run = ttk.Button(btns, text="开始转换并签名 APK", style="Primary.TButton", command=_start_convert)
        btn_run.pack(side=tk.LEFT)
        stop = ttk.Button(btns, text="取消任务", command=_close, state="disabled")
        stop.pack(side=tk.RIGHT)
        ttk.Button(btns, text="定位输出", command=lambda: _open_path(os.path.dirname(out_var.get()) or OUTPUT_DIR)).pack(side=tk.RIGHT, padx=6)
        if game_var.get().strip():
            _game_changed()

    def _show_joiplay_official_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("获取 JoiPlay（官方渠道）")
        win.transient(self.root)
        win.grab_set()
        style_dark_toplevel(win)
        frm = ttk.Frame(win, padding=16)
        frm.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frm,
            text=(
                "本工具不内置、不镜像任何 JoiPlay 或插件 APK。\n"
                "请直接前往官方页面免费获取最新公开版本，并按提示安装对应引擎插件："
            ),
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 10))
        for label, url in (
            ("JoiPlay 官方主页", JOIPLAY_OFFICIAL_HOME),
            ("JoiPlay Patreon 官方发布页", JOIPLAY_OFFICIAL_PATREON),
        ):
            row = ttk.Frame(frm)
            row.pack(fill=tk.X, pady=3)
            ttk.Label(row, text=f"{label}：", width=22).pack(side=tk.LEFT)
            lnk = tk.Label(
                row,
                text=url,
                bg=DARK_PALETTE["bg"],
                fg=DARK_PALETTE["primary_hover"],
                cursor="hand2",
                anchor="w",
            )
            lnk.pack(side=tk.LEFT, fill=tk.X, expand=True)
            lnk.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))
        ttk.Button(frm, text="关闭", command=win.destroy).pack(anchor="e", pady=(14, 0))
        self._fit_dialog_window(win, min_w=500, min_h=220)

    def _open_lan_qr_dialog(self, zip_path: str, title: str, plugins, entry_hint: str):
        if not zip_path or not os.path.isfile(zip_path):
            messagebox.showwarning("提示", "请先导出 UTF-8 ZIP 手机直玩包，再开启局域网扫码传输。", parent=self.root)
            return
        candidates = list_lan_ipv4_candidates()
        try:
            srv = LanShareServer(
                zip_path,
                title=title,
                required_plugins=plugins,
                entry_hint=entry_hint,
            )
            srv.lan_ip = candidates[0][0]
            share_url = srv.start()
        except Exception as exc:
            messagebox.showerror("启动传输失败", str(exc), parent=self.root)
            return

        win = tk.Toplevel(self.root)
        win.title("局域网扫码传手机（关闭窗口即停止服务）")
        win.transient(self.root)
        style_dark_toplevel(win)
        frm = ttk.Frame(win, padding=16)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text=f"手机与电脑连接同一 Wi-Fi 后，扫码即可下载：{os.path.basename(zip_path)}", wraplength=440).pack(anchor="w")

        ip_options = [f"{ip}  ({lbl})" for ip, lbl in candidates]
        ip_var = tk.StringVar(value=ip_options[0])
        ip_row = ttk.Frame(frm)
        ip_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(ip_row, text="网卡地址", width=8).pack(side=tk.LEFT)
        ip_cb = ttk.Combobox(ip_row, textvariable=ip_var, values=ip_options, state="readonly")
        ip_cb.pack(side=tk.LEFT, fill=tk.X, expand=True)

        canvas = tk.Canvas(frm, bg="#FFFFFF", highlightthickness=0)
        canvas.pack(pady=12)
        url_var = tk.StringVar(value=share_url)
        qr_err_var = tk.StringVar(value="")

        def _render_qr(url_text: str):
            try:
                draw_qr_on_canvas(canvas, url_text, scale=5, border=4, fg="#111111", bg="#FFFFFF")
                qr_err_var.set("")
            except Exception as exc:
                qr_err_var.set(f"二维码生成失败：{exc}")

        _render_qr(share_url)
        ttk.Label(frm, textvariable=qr_err_var, style="Warn.TLabel").pack(anchor="w")

        ttk.Label(frm, textvariable=url_var, style="Sub.TLabel", wraplength=440).pack(anchor="w", pady=(0, 4))
        st_var = tk.StringVar(value=f"文件大小：{os.path.getsize(zip_path) / (1024 * 1024):.1f} MB · 支持断点续传 · 仅当前随机路径有效")
        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel").pack(anchor="w", pady=(0, 4))
        ttk.Label(
            frm,
            text="提示：请确保手机与电脑在同一局域网；若仍拒绝连接，请切换上方网卡 IP，并在 Windows 防火墙允许本程序入站访问。",
            style="Sub.TLabel",
            wraplength=440,
        ).pack(anchor="w", pady=(0, 10))

        def _on_ip_change(_event=None):
            idx = ip_cb.current()
            if 0 <= idx < len(candidates):
                srv.lan_ip = candidates[idx][0]
                new_url = srv.url
                url_var.set(new_url)
                _render_qr(new_url)
                st_var.set(f"已切换网卡地址：{srv.lan_ip}（请重新扫码或复制链接）")

        ip_cb.bind("<<ComboboxSelected>>", _on_ip_change)

        def _copy_url():
            self.root.clipboard_clear()
            self.root.clipboard_append(url_var.get())
            st_var.set("已复制局域网下载链接到剪贴板。")

        def _close():
            srv.stop()
            try:
                win.destroy()
            except tk.TclError:
                pass

        btns = ttk.Frame(frm)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="复制链接", style="Secondary.TButton", command=_copy_url).pack(side=tk.LEFT)
        ttk.Button(btns, text="停止并关闭", style="Danger.TButton", command=_close).pack(side=tk.RIGHT)
        win.protocol("WM_DELETE_WINDOW", _close)
        self._fit_dialog_window(win, min_w=460, min_h=500)

    def _open_joiplay_export_dialog(self):
        if self.is_busy:
            return
        win = self._android_form(2)
        if win is None:
            return
        cancel = threading.Event()

        wrap_w = min(660, max(500, win.winfo_screenwidth() - 180))
        frm = ttk.Frame(win, padding=0)
        frm.pack(fill=tk.BOTH, expand=True)

        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))

        game_var = tk.StringVar(value=(self.game_dir_var.get() or "").strip())
        zh_var = tk.StringVar(value="")
        out_var = tk.StringVar(value="")
        mode_var = tk.StringVar(value="UTF-8 ZIP 包")
        strip_var = tk.BooleanVar(value=True)
        compress_var = tk.BooleanVar(value=True)
        profile_var = tk.StringVar(value="轻度高画质")
        font_var = tk.BooleanVar(value=True)
        info_var = tk.StringVar(value="支持 Ren'Py 7/8、RPG Maker XP/VX/VXA/MV/MZ、Tyrano、Twine/HTML5（可超 2 GB）")
        plugin_var = tk.StringVar(value="手机端需自行安装官方 JoiPlay 与对应引擎插件（本工具不内置 APK）。")
        warn_var = tk.StringVar(value="")
        st_var = tk.StringVar(value="就绪（原 PC 游戏目录仅只读，绝不改动）")
        prog_var = tk.DoubleVar(value=0.0)
        dlg_state = {"busy": False, "last_zip": "", "title": "", "plugins": [], "entry_hint": ""}

        ttk.Label(
            frm,
            text=(
                "将 PC 版游戏瘦身打包为 JoiPlay 手机直玩包（自动剔除桌面运行库、合入中文补丁与防缺字字体，"
                "支持缓存复用轻度图片压缩及局域网扫码直传）。"
            ),
            style="Sub.TLabel",
            wraplength=wrap_w,
        ).pack(anchor="w", pady=(0, 8))

        g_row = ttk.Frame(frm)
        g_row.pack(fill=tk.X, pady=3)
        ttk.Label(g_row, text="游戏目录", width=10).pack(side=tk.LEFT)
        ttk.Entry(g_row, textvariable=game_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        def _browse_game():
            d = filedialog.askdirectory(title="选择要导出至 JoiPlay 的 PC 游戏根目录", parent=self.root)
            if d:
                game_var.set(d)
                _inspect_now()

        ttk.Button(g_row, text="浏览...", command=_browse_game).pack(side=tk.LEFT)

        ttk.Label(frm, textvariable=info_var, wraplength=wrap_w).pack(anchor="w", pady=(4, 1))
        ttk.Label(frm, textvariable=plugin_var, style="Sub.TLabel", wraplength=wrap_w).pack(anchor="w", pady=(0, 2))
        ttk.Label(frm, textvariable=warn_var, style="Warn.TLabel", wraplength=wrap_w).pack(anchor="w", pady=(0, 4))

        z_row = ttk.Frame(frm)
        z_row.pack(fill=tk.X, pady=3)
        ttk.Label(z_row, text="中文译文", width=10).pack(side=tk.LEFT)
        ttk.Entry(z_row, textvariable=zh_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        def _browse_zh():
            p = filedialog.askopenfilename(
                title="选择可选的 .zh.json 译文文件（留空则保留游戏已有补丁）",
                filetypes=[("译文 JSON", "*.json"), ("所有文件", "*.*")],
                parent=self.root,
            )
            if p:
                zh_var.set(p)

        ttk.Button(z_row, text="选择...", command=_browse_zh).pack(side=tk.LEFT)
        ttk.Button(z_row, text="清空", command=lambda: zh_var.set("")).pack(side=tk.LEFT, padx=(4, 0))

        opt_row1 = ttk.Frame(frm)
        opt_row1.pack(fill=tk.X, pady=(6, 2))
        ttk.Label(opt_row1, text="输出格式", width=10).pack(side=tk.LEFT)
        mode_cb = ttk.Combobox(opt_row1, textvariable=mode_var, values=("UTF-8 ZIP 包", "导出文件夹"), state="readonly", width=14)
        mode_cb.pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(opt_row1, text="剔除桌面冗余运行库", variable=strip_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(opt_row1, text="附带防缺字中文字体", variable=font_var).pack(side=tk.LEFT)

        opt_row2 = ttk.Frame(frm)
        opt_row2.pack(fill=tk.X, pady=(2, 4))
        ttk.Label(opt_row2, text="图片优化", width=10).pack(side=tk.LEFT)
        ttk.Checkbutton(opt_row2, text="轻度图片压缩（缓存复用防重复耗时）", variable=compress_var).pack(side=tk.LEFT, padx=(0, 10))
        prof_cb = ttk.Combobox(opt_row2, textvariable=profile_var, values=("轻度高画质", "严格无损"), state="readonly", width=12)
        prof_cb.pack(side=tk.LEFT)

        o_row = ttk.Frame(frm)
        o_row.pack(fill=tk.X, pady=3)
        ttk.Label(o_row, text="导出路径", width=10).pack(side=tk.LEFT)
        ttk.Entry(o_row, textvariable=out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        def _refresh_default_out():
            gdir = game_var.get().strip()
            if not gdir:
                return
            name = os.path.basename(os.path.normpath(gdir)) or "game"
            if mode_var.get() == "UTF-8 ZIP 包":
                out_var.set(os.path.join(OUTPUT_DIR, f"{name}_JoiPlay.zip"))
            else:
                out_var.set(os.path.join(OUTPUT_DIR, f"{name}_JoiPlay"))

        def _browse_out():
            if mode_var.get() == "UTF-8 ZIP 包":
                p = filedialog.asksaveasfilename(
                    title="保存 JoiPlay 手机直玩 ZIP 包",
                    defaultextension=".zip",
                    initialfile=os.path.basename(out_var.get() or "game_JoiPlay.zip"),
                    filetypes=[("UTF-8 ZIP 压缩包", "*.zip")],
                    parent=self.root,
                )
            else:
                p = filedialog.askdirectory(title="选择 JoiPlay 导出文件夹", parent=self.root)
            if p:
                out_var.set(p)

        ttk.Button(o_row, text="浏览...", command=_browse_out).pack(side=tk.LEFT)
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: _refresh_default_out())

        pbar = ttk.Progressbar(frm, variable=prog_var, maximum=100.0)
        pbar.pack(fill=tk.X, pady=(6, 2))
        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel").pack(anchor="w")

        def _inspect_now(*_args):
            gdir = game_var.get().strip()
            if not gdir or not os.path.isdir(gdir):
                info_var.set("请选择有效的 PC 游戏目录。")
                warn_var.set("")
                return
            rep = inspect_joiplay_game(gdir)
            info_var.set(rep.summary)
            if rep.required_plugins:
                plugin_var.set("手机端需安装：" + " + ".join(rep.required_plugins) + f" · 入口：{rep.entry_hint}")
            else:
                plugin_var.set("当前引擎不兼容 JoiPlay。")
            warn_var.set("；".join(rep.warnings))
            dlg_state["title"] = os.path.basename(os.path.normpath(gdir))
            dlg_state["plugins"] = list(rep.required_plugins)
            dlg_state["entry_hint"] = rep.entry_hint
            if not out_var.get().strip():
                _refresh_default_out()
            if not zh_var.get().strip():
                cand = find_matching_translated_json(gdir, OUTPUT_DIR) if os.path.isdir(OUTPUT_DIR) else ""
                if cand:
                    zh_var.set(cand)

        def _safe_ui(fn):
            try:
                if win.winfo_exists():
                    win.after(0, fn)
            except tk.TclError:
                pass

        def _unlock():
            dlg_state["busy"] = False
            self._set_busy(False)
            btn_export.configure(state="normal")
            btn_qr.configure(state="normal" if (dlg_state["last_zip"] and os.path.isfile(dlg_state["last_zip"])) else "disabled")
            btn_stop.configure(state="disabled")

        def _start_export():
            if dlg_state["busy"]:
                return
            gdir = game_var.get().strip()
            if not gdir or not os.path.isdir(gdir):
                messagebox.showwarning("提示", "请先选择有效的 PC 游戏目录。", parent=self.root)
                return
            out_mode = "zip" if mode_var.get() == "UTF-8 ZIP 包" else "dir"
            dst = out_var.get().strip()
            if not dst:
                _refresh_default_out()
                dst = out_var.get().strip()
            zh_p = zh_var.get().strip()
            prof = "lossless" if profile_var.get() == "严格无损" else "mild"

            cancel.clear()
            dlg_state["busy"] = True
            self._set_busy(True, "joiplay")
            btn_export.configure(state="disabled")
            btn_qr.configure(state="disabled")
            btn_stop.configure(state="normal")
            prog_var.set(0.0)
            st_var.set("正在导出 JoiPlay 手机直玩包…")

            def _worker():
                try:
                    res = export_for_joiplay(
                        gdir,
                        dst,
                        output_mode=out_mode,
                        zh_json_path=zh_p,
                        strip_desktop_runtime=bool(strip_var.get()),
                        compress_images=bool(compress_var.get()),
                        compress_profile=prof,
                        bundle_chinese_font=bool(font_var.get()),
                        log_cb=self._log,
                        progress_cb=lambda pct, msg: _safe_ui(lambda p=pct, m=msg: (prog_var.set(p), st_var.set(m))),
                        cancel_event=cancel,
                    )

                    def _ok():
                        if res.output_mode == "zip":
                            dlg_state["last_zip"] = res.out_path
                        dlg_state["plugins"] = res.required_plugins
                        dlg_state["entry_hint"] = res.entry_hint
                        _unlock()
                        prog_var.set(100.0)
                        sz_mb = res.final_bytes / (1024 * 1024)
                        saved_img = res.image_stats.saved_bytes / (1024 * 1024)
                        st_var.set(
                            f"完成：{os.path.basename(res.out_path)}（{sz_mb:.1f} MB，"
                            f"图片省 {saved_img:.1f} MB / 缓存命中 {res.image_stats.cache_hits}）"
                        )
                        self._log(f"[JoiPlay] 导出完成：{res.out_path}（{sz_mb:.1f} MB，文件 {res.files_written} 个）")

                    _safe_ui(_ok)
                except Exception as exc:
                    err_s = str(exc) or type(exc).__name__
                    self._log(f"[JoiPlay 导出失败] {err_s}")

                    def _err():
                        _unlock()
                        if cancel.is_set():
                            st_var.set("已取消")
                            return
                        st_var.set(f"失败：{err_s.splitlines()[0]}")
                        messagebox.showerror("JoiPlay 导出失败", err_s, parent=self.root)

                    _safe_ui(_err)

            threading.Thread(target=_worker, daemon=True).start()

        def _cancel():
            if dlg_state["busy"]:
                cancel.set()
                st_var.set("正在取消，等待当前批次结束…")

        btn_export = ttk.Button(btns, text="导出手机直玩包", style="Primary.TButton", command=_start_export)
        btn_export.pack(side=tk.LEFT)
        btn_qr = ttk.Button(
            btns,
            text="局域网扫码传手机",
            style="Secondary.TButton",
            state="disabled",
            command=lambda: self._open_lan_qr_dialog(
                dlg_state["last_zip"],
                dlg_state["title"] or os.path.basename(dlg_state["last_zip"]),
                dlg_state["plugins"],
                dlg_state["entry_hint"],
            ),
        )
        btn_qr.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(btns, text="获取 JoiPlay（官方）", command=self._show_joiplay_official_dialog).pack(side=tk.LEFT, padx=(8, 0))
        btn_stop = ttk.Button(btns, text="取消任务", command=_cancel, state="disabled")
        btn_stop.pack(side=tk.RIGHT)
        ttk.Button(btns, text="定位输出", command=lambda: _open_path(os.path.dirname(out_var.get()) or OUTPUT_DIR)).pack(side=tk.RIGHT, padx=6)
        if game_var.get().strip():
            _inspect_now()


    def _open_rpgm_save_editor_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("RPG 存档修改箱（MV .rpgsave / MZ .rmmzsave · 自动备份）")
        win.transient(self.root)
        win.grab_set()
        style_dark_toplevel(win)

        frm = ttk.Frame(win, padding=12)
        frm.pack(fill=tk.BOTH, expand=True)

        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))

        state: dict = {"path": "", "fmt": "", "data": None, "names": {}}
        save_var = tk.StringVar(value="")
        st_var = tk.StringVar(value="请选择 MV (.rpgsave) 或 MZ (.rmmzsave) 存档文件")

        top = ttk.Frame(frm)
        top.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(top, text="存档文件:", width=9).pack(side=tk.LEFT)
        save_cb = ttk.Combobox(top, textvariable=save_var, state="readonly")
        save_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        gd = self.game_dir_var.get().strip()
        if gd and os.path.isdir(gd):
            found = discover_save_files(gd)
            if found:
                save_cb.configure(values=found)
                save_var.set(found[0])

        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel").pack(anchor=tk.W, pady=(0, 6))

        nb = ttk.Notebook(frm)
        nb.pack(fill=tk.BOTH, expand=True)

        tab_base = ttk.Frame(nb, padding=10)
        nb.add(tab_base, text="基础 / 角色")

        gold_var = tk.StringVar(value="0")
        g_row = ttk.Frame(tab_base)
        g_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(g_row, text="持有金币:", width=10).pack(side=tk.LEFT)
        ttk.Entry(g_row, textvariable=gold_var, width=16).pack(side=tk.LEFT, padx=6)

        actor_var = tk.StringVar(value="")
        a_row = ttk.Frame(tab_base)
        a_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(a_row, text="选择角色:", width=10).pack(side=tk.LEFT)
        actor_cb = ttk.Combobox(a_row, textvariable=actor_var, state="readonly", width=34)
        actor_cb.pack(side=tk.LEFT, padx=6)

        stat_vars = {
            "level": tk.StringVar(value="1"),
            "exp": tk.StringVar(value="0"),
            "hp": tk.StringVar(value="0"),
            "mp": tk.StringVar(value="0"),
        }
        pplus_vars = [tk.StringVar(value="0") for _ in range(8)]
        grid = ttk.Frame(tab_base)
        grid.pack(fill=tk.X, pady=4)
        for col, (lbl, k) in enumerate((("等级 Lv", "level"), ("经验 EXP", "exp"), ("当前 HP", "hp"), ("当前 MP", "mp"))):
            ttk.Label(grid, text=lbl).grid(row=0, column=col * 2, sticky=tk.W, padx=(4, 2), pady=3)
            ttk.Entry(grid, textvariable=stat_vars[k], width=10).grid(row=0, column=col * 2 + 1, sticky=tk.W, padx=(0, 8), pady=3)
        p_labels = ("MHP+", "MMP+", "ATK+", "DEF+", "MAT+", "MDF+", "AGI+", "LUK+")
        for idx, pl in enumerate(p_labels):
            r = 1 + (idx // 4)
            c = (idx % 4) * 2
            ttk.Label(grid, text=pl).grid(row=r, column=c, sticky=tk.W, padx=(4, 2), pady=3)
            ttk.Entry(grid, textvariable=pplus_vars[idx], width=10).grid(row=r, column=c + 1, sticky=tk.W, padx=(0, 8), pady=3)

        def remember_actor():
            active = state.get("actor")
            if active and state.get("actor_dirty"):
                numbers = [int(v.get()) for v in stat_vars.values()]
                if min(numbers) < 0 or numbers[0] < 1:
                    raise ValueError("等级至少为 1，经验和生命、魔力不能为负数")
                set_save_actor_stats(state["data"], int(active.split()[0][1:]), level=numbers[0],
                    exp=numbers[1], hp=numbers[2], mp=numbers[3], param_plus=[int(v.get()) for v in pplus_vars])
                state["actor_dirty"] = False

        def dirty(kind):
            if state.get("loading") or not state["data"]:
                return
            state["dirty"] = True
            if kind == "角色":
                state["actor_dirty"] = True
            state.setdefault("changed",set()).add(kind)
            st_var.set("未保存 · " + "、".join(sorted(state["changed"])))

        def discard():
            return not state.get("dirty") or messagebox.askyesno("未保存的修改","放弃本次存档修改？",parent=win,default="no")

        def _sync_actor_to_ui(*_args):
            if not state["data"]:
                return
            try:
                remember_actor()
            except Exception as exc:
                actor_var.set(state["actor"])
                messagebox.showerror("角色数值无效",str(exc),parent=win)
                return
            sel = actor_var.get()
            if not sel.startswith("#"):
                return
            try:
                aid = int(sel.split(" ", 1)[0][1:])
            except ValueError:

                return
            snap = extract_save_summary(state["data"])
            for ac in snap["actors"]:
                if ac["id"] == aid:
                    state.update(actor=sel, loading=True)
                    stat_vars["level"].set(str(ac["level"]))
                    stat_vars["hp"].set(str(ac["hp"]))
                    stat_vars["mp"].set(str(ac["mp"]))
                    cid = str(ac["class_id"])
                    stat_vars["exp"].set(str(ac["exp_map"].get(cid, 0)))
                    for i in range(8):
                        pplus_vars[i].set(str(ac["param_plus"][i]))
                    state["loading"] = False
                    break

        actor_cb.bind("<<ComboboxSelected>>", _sync_actor_to_ui)

        tab_item = ttk.Frame(nb, padding=10)
        nb.add(tab_item, text="物品 / 装备")
        item_cat_var = tk.StringVar(value="items")
        item_q_var = tk.StringVar(value="")
        item_id_var = tk.StringVar(value="")
        item_cnt_var = tk.StringVar(value="1")
        it_top = ttk.Frame(tab_item)
        it_top.pack(fill=tk.X, pady=(0, 6))
        item_category = ttk.Combobox(it_top, textvariable=item_cat_var, values=("items", "weapons", "armors"), state="readonly", width=10)
        item_category.pack(side=tk.LEFT)
        def change_category(*_):
            old = state.get("category","items")
            if "物品" in state.get("pending",set()):
                if not messagebox.askyesno("切换分类","放弃当前未应用的物品输入？",default="no",parent=win):
                    item_cat_var.set(old)
                    return
                state["pending"].discard("物品")
            state["category"] = item_cat_var.get()
            state["loading"] = True
            item_id_var.set("")
            item_cnt_var.set("")
            state["loading"] = False
            _refresh_items()
        item_category.bind("<<ComboboxSelected>>",change_category)
        ttk.Entry(it_top, textvariable=item_q_var, width=22).pack(side=tk.LEFT, padx=6)
        item_lb = tk.Listbox(tab_item, height=10)
        item_lb.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        item_lb.configure(bg="#181A1E", fg="#E6EAF0", selectbackground="#385573")
        it_edit = ttk.Frame(tab_item)
        it_edit.pack(fill=tk.X)
        ttk.Label(it_edit, text="ID:").pack(side=tk.LEFT)
        ttk.Entry(it_edit, textvariable=item_id_var, width=8).pack(side=tk.LEFT, padx=4)
        ttk.Label(it_edit, text="数量:").pack(side=tk.LEFT)
        ttk.Entry(it_edit, textvariable=item_cnt_var, width=8).pack(side=tk.LEFT, padx=4)

        def _refresh_items(*_args):
            item_lb.delete(0, tk.END)
            if not state["data"]:
                return
            cat = item_cat_var.get()
            q = item_q_var.get().strip().lower()
            snap = extract_save_summary(state["data"])
            bag = snap.get(cat, {})
            ntbl = state["names"].get(cat, {})
            all_ids = sorted(set(bag.keys()) | set(ntbl.keys()))
            for iid in all_ids:
                nm = ntbl.get(iid, "")
                if q and q not in str(iid) and q not in nm.lower():
                    continue
                cnt = bag.get(iid, 0)
                if cnt or nm or q:
                    item_lb.insert(tk.END, f"#{iid} {nm or '(未命名)'} = {cnt}")
                    if (cat, iid) in state.get("edited",set()):
                        item_lb.itemconfigure(tk.END, foreground="#E9C47D")

        def _pick_item(_ev=None):
            sel = item_lb.curselection()
            if not sel:
                return
            line = item_lb.get(sel[0])
            iid = line.split(" ", 1)[0].lstrip("#")
            cnt = line.rsplit("=", 1)[-1].strip()
            if "物品" in state["pending"] and not messagebox.askyesno("未应用修改","放弃当前物品输入？",default="no",parent=win):
                return
            state["pending"].discard("物品")
            state["loading"] = True
            item_id_var.set(iid)
            item_cnt_var.set(cnt)
            state["loading"] = False

        def _apply_item():
            if not state["data"]:
                return
            try:
                set_save_item_count(state["data"], item_cat_var.get(), int(item_id_var.get()), int(item_cnt_var.get()))
                state["edited"].add((item_cat_var.get(), int(item_id_var.get())))
                dirty("物品")
                state["pending"].discard("物品")
                _refresh_items()
                st_var.set("已暂存物品数量修改（点击「保存修改」写入存档）")
            except Exception as exc:
                messagebox.showwarning("提示", str(exc), parent=win)

        item_lb.bind("<<ListboxSelect>>", _pick_item)
        ttk.Button(it_top, text="筛选", command=_refresh_items).pack(side=tk.LEFT)
        ttk.Button(it_edit, text="应用", style="Secondary.TButton", command=_apply_item).pack(side=tk.LEFT, padx=6)

        tab_sw = ttk.Frame(nb, padding=10)
        nb.add(tab_sw, text="开关")
        sw_q_var = tk.StringVar(value="")
        sw_id_var = tk.StringVar(value="1")
        sw_val_var = tk.BooleanVar(value=True)
        sw_top = ttk.Frame(tab_sw)
        sw_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Entry(sw_top, textvariable=sw_q_var, width=26).pack(side=tk.LEFT, padx=(0, 6))
        sw_lb = tk.Listbox(tab_sw, height=10)
        sw_lb.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        sw_lb.configure(bg="#181A1E", fg="#E6EAF0", selectbackground="#385573")
        sw_ed = ttk.Frame(tab_sw)
        sw_ed.pack(fill=tk.X)
        ttk.Label(sw_ed, text="开关 ID:").pack(side=tk.LEFT)
        ttk.Entry(sw_ed, textvariable=sw_id_var, width=8).pack(side=tk.LEFT, padx=4)
        ttk.Checkbutton(sw_ed, text="ON", variable=sw_val_var).pack(side=tk.LEFT, padx=4)

        def _refresh_sw(*_args):
            sw_lb.delete(0, tk.END)
            if not state["data"]:
                return
            q = sw_q_var.get().strip().lower()
            snap = extract_save_summary(state["data"])
            ntbl = state["names"].get("switches", {})
            all_ids = sorted(set(snap["switches"].keys()) | set(ntbl.keys()))
            for sid in all_ids:
                nm = ntbl.get(sid, "")
                if q and q not in str(sid) and q not in nm.lower():
                    continue
                sw_lb.insert(tk.END, f"#{sid} {nm or '(未命名开关)'} = {'ON' if snap['switches'].get(sid) else 'OFF'}")
                if ("switches", sid) in state.get("edited",set()):
                    sw_lb.itemconfigure(tk.END, foreground="#E9C47D")

        def _pick_sw(_ev=None):
            sel = sw_lb.curselection()
            if not sel:
                return
            line = sw_lb.get(sel[0])
            if "开关" in state["pending"] and not messagebox.askyesno("未应用修改","放弃当前开关输入？",default="no",parent=win):
                return
            state["pending"].discard("开关")
            state["loading"] = True
            sw_id_var.set(line.split(" ", 1)[0].lstrip("#"))
            sw_val_var.set(line.endswith("= ON"))
            state["loading"] = False

        def _apply_sw():
            if not state["data"]:
                return
            try:
                set_save_switch(state["data"], int(sw_id_var.get()), sw_val_var.get())
                state["edited"].add(("switches", int(sw_id_var.get())))
                dirty("开关")
                state["pending"].discard("开关")
                _refresh_sw()
                st_var.set("已暂存开关修改（点击「保存修改」写入存档）")
            except Exception as exc:
                messagebox.showwarning("提示", str(exc), parent=win)

        sw_lb.bind("<<ListboxSelect>>", _pick_sw)
        ttk.Button(sw_top, text="筛选", command=_refresh_sw).pack(side=tk.LEFT)
        ttk.Button(sw_ed, text="应用", style="Secondary.TButton", command=_apply_sw).pack(side=tk.LEFT, padx=6)

        tab_var = ttk.Frame(nb, padding=10)
        nb.add(tab_var, text="变量")
        vr_q_var = tk.StringVar(value="")
        vr_id_var = tk.StringVar(value="1")
        vr_val_var = tk.StringVar(value="0")
        vr_top = ttk.Frame(tab_var)
        vr_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Entry(vr_top, textvariable=vr_q_var, width=26).pack(side=tk.LEFT, padx=(0, 6))
        vr_lb = tk.Listbox(tab_var, height=10)
        vr_lb.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        vr_lb.configure(bg="#181A1E", fg="#E6EAF0", selectbackground="#385573")
        vr_ed = ttk.Frame(tab_var)
        vr_ed.pack(fill=tk.X)
        ttk.Label(vr_ed, text="变量 ID:").pack(side=tk.LEFT)
        ttk.Entry(vr_ed, textvariable=vr_id_var, width=8).pack(side=tk.LEFT, padx=4)
        ttk.Label(vr_ed, text="新值:").pack(side=tk.LEFT)
        ttk.Entry(vr_ed, textvariable=vr_val_var, width=14).pack(side=tk.LEFT, padx=4)

        def _refresh_vr(*_args):
            vr_lb.delete(0, tk.END)
            if not state["data"]:
                return
            q = vr_q_var.get().strip().lower()
            snap = extract_save_summary(state["data"])
            ntbl = state["names"].get("variables", {})
            all_ids = sorted(set(snap["variables"].keys()) | set(ntbl.keys()))
            for vid in all_ids:
                nm = ntbl.get(vid, "")
                if q and q not in str(vid) and q not in nm.lower():
                    continue
                vr_lb.insert(tk.END, f"#{vid} {nm or '(未命名变量)'} = {snap['variables'].get(vid, 0)}")
                if ("variables", vid) in state.get("edited",set()):
                    vr_lb.itemconfigure(tk.END, foreground="#E9C47D")

        def _pick_vr(_ev=None):
            sel = vr_lb.curselection()
            if not sel:
                return
            line = vr_lb.get(sel[0])
            if "变量" in state["pending"] and not messagebox.askyesno("未应用修改","放弃当前变量输入？",default="no",parent=win):
                return
            state["pending"].discard("变量")
            state["loading"] = True
            vr_id_var.set(line.split(" ", 1)[0].lstrip("#"))
            vr_val_var.set(str(extract_save_summary(state["data"])["variables"].get(int(vr_id_var.get()),0)))
            state["loading"] = False

        def _apply_vr():
            if not state["data"]:
                return
            raw_s = vr_val_var.get()
            try:
                val: object = int(raw_s)
            except ValueError:
                try:
                    val = float(raw_s)
                except ValueError:
                    val = raw_s
            try:
                import math
                if isinstance(val,float) and not math.isfinite(val):
                    raise ValueError("请输入有限数字")
                set_save_variable(state["data"], int(vr_id_var.get()), val)
                state["edited"].add(("variables", int(vr_id_var.get())))
                dirty("变量")
                state["pending"].discard("变量")
                _refresh_vr()
                st_var.set("已暂存变量修改（点击「保存修改」写入存档）")
            except Exception as exc:
                messagebox.showwarning("提示", str(exc), parent=win)

        vr_lb.bind("<<ListboxSelect>>", _pick_vr)
        ttk.Button(vr_top, text="筛选", command=_refresh_vr).pack(side=tk.LEFT)
        ttk.Button(vr_ed, text="应用", style="Secondary.TButton", command=_apply_vr).pack(side=tk.LEFT, padx=6)

        tab_snap = ttk.Frame(nb, padding=10)
        nb.add(tab_snap, text="存档快照")
        snap_note_var = tk.StringVar(value="")
        snap_top = ttk.Frame(tab_snap)
        snap_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(snap_top, text="备注:").pack(side=tk.LEFT)
        ttk.Entry(snap_top, textvariable=snap_note_var, width=28).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        snap_lb = tk.Listbox(tab_snap, height=10)
        snap_lb.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        snap_lb.configure(bg="#181A1E", fg="#E6EAF0", selectbackground="#385573")
        snap_btns = ttk.Frame(tab_snap)
        snap_btns.pack(fill=tk.X)
        snap_cache: list = []

        def _refresh_snaps():
            snap_lb.delete(0, tk.END)
            snap_cache.clear()
            cur_p = state["path"] or save_var.get().strip()
            if not cur_p:
                return
            for rec in list_save_snapshots(cur_p):
                snap_cache.append(rec)
                slot = rec.get("slot_name") or os.path.basename(rec.get("source_path", ""))
                note = f"  [{rec['note']}]" if rec.get("note") else ""
                snap_lb.insert(tk.END, f"{rec.get('created_at', '')}  {slot}  ({rec.get('size', 0)} B){note}")

        def _create_snap():
            cur_p = state["path"] or save_var.get().strip()
            if not cur_p or not os.path.isfile(cur_p):
                messagebox.showwarning("提示", "请先选择一个有效的存档文件。", parent=win)
                return
            try:
                rec = create_save_snapshot(cur_p, note=snap_note_var.get())
                snap_note_var.set("")
                _refresh_snaps()
                st_var.set(f"已创建存档快照：{rec['created_at']}")
            except Exception as exc:
                messagebox.showerror("快照失败", str(exc), parent=win)

        def _restore_snap():
            sel = snap_lb.curselection()
            if not sel:
                return
            cur_p = state["path"]
            if not cur_p or not os.path.isfile(cur_p):
                messagebox.showwarning("提示", "请先读取一个有效的存档文件。", parent=win)
                return
            if save_var.get().strip() != cur_p:
                messagebox.showwarning("提示", "存档路径已变化，请重新读取存档后再还原。", parent=win)
                return
            rec = snap_cache[sel[0]]
            slot = rec.get("slot_name") or os.path.basename(rec.get("source_path", ""))
            prompt = (
                f"目标槽位：{os.path.basename(cur_p)}\n快照所属槽位：{slot}\n"
                f"将用 {rec.get('created_at')} 的快照覆盖当前存档（自动保留 .last.bak），继续吗？"
            )
            if not messagebox.askyesno("还原快照", prompt, parent=win):
                return
            try:
                restore_save_snapshot(cur_p, rec["id"])
                state["dirty"] = False
                _load_selected()
                st_var.set(f"已从快照还原：{rec.get('created_at')}")
            except Exception as exc:
                messagebox.showerror("还原失败", str(exc), parent=win)

        def _delete_snap():
            sel = snap_lb.curselection()
            cur_p = state["path"] or save_var.get().strip()
            if not sel or not cur_p:
                return
            rec = snap_cache[sel[0]]
            if not messagebox.askyesno("删除快照", f"确认删除 {rec.get('created_at')} 的快照？", default="no", parent=win):
                return
            delete_save_snapshot(cur_p, rec["id"])
            _refresh_snaps()

        ttk.Button(snap_top, text="保存快照", style="Primary.TButton", command=_create_snap).pack(side=tk.LEFT)
        ttk.Button(snap_btns, text="刷新列表", command=_refresh_snaps).pack(side=tk.LEFT)
        ttk.Button(snap_btns, text="还原选中快照", style="Secondary.TButton", command=_restore_snap).pack(side=tk.LEFT, padx=6)
        ttk.Button(snap_btns, text="删除快照", style="Danger.TButton", command=_delete_snap).pack(side=tk.RIGHT)

        def pending(kind):
            if not state.get("loading") and state["data"]:
                state["pending"].add(kind)
                dirty(kind)
        for kind, var in (("物品",item_cnt_var),("开关",sw_val_var),("变量",vr_val_var)):
            var.trace_add("write", lambda *_, k=kind: pending(k))
        for var in (*stat_vars.values(), *pplus_vars):
            var.trace_add("write", lambda *_: dirty("角色"))
        gold_var.trace_add("write", lambda *_: dirty("金币"))

        def _load_selected():
            p = save_var.get().strip()
            if not discard():
                save_var.set(state["path"])
                return
            if not p or not os.path.isfile(p):
                messagebox.showwarning("提示", "请选择有效的存档文件。", parent=win)
                return
            try:
                fmt, data = load_rpgm_save(p)
                names = load_rpgm_name_tables(p)
                state.update(path=p, fmt=fmt, data=data, names=names)
                state.update(actor="", actor_dirty=False, dirty=False, loading=True, pending=set(), changed=set(),edited=set(),
                             stamp=sha256_file_short(p, 16))
                actor_var.set("")
                for var in (item_id_var,item_cnt_var,sw_id_var,vr_id_var,vr_val_var):
                    var.set("")
                sw_val_var.set(False)
                snap = extract_save_summary(data)
                gold_var.set(str(snap["gold"]))
                ac_labels = [
                    f"#{ac['id']} {names.get('actors', {}).get(ac['id'], ac['name']) or '角色'} (Lv.{ac['level']})"
                    for ac in snap["actors"]
                ]
                actor_cb.configure(values=ac_labels)
                if ac_labels:
                    actor_var.set(ac_labels[0])
                    _sync_actor_to_ui()
                _refresh_items()
                _refresh_sw()
                _refresh_vr()
                _refresh_snaps()
                state["loading"] = False
                st_var.set(f"已读取存档 [{fmt}]：{os.path.basename(p)}（角色 {len(ac_labels)} 名）")
            except Exception as exc:
                save_var.set(state["path"])
                state["loading"] = False
                messagebox.showerror("读取失败", str(exc), parent=win)

        def _browse_save():
            p = filedialog.askopenfilename(
                parent=win,
                title="选择 RPG Maker MV / MZ 存档",
                initialdir=gd if gd and os.path.isdir(gd) else ROOT,
                filetypes=[("RPGM 存档", "*.rpgsave;*.rmmzsave;*.json"), ("所有文件", "*.*")],
            )
            if p:
                save_var.set(p)
                _load_selected()

        def _save_back():
            if not state["data"] or not state["path"]:
                messagebox.showwarning("提示", "请先读取一个存档文件。", parent=win)
                return
            try:
                p = state["path"]
                if p != save_var.get() or state["stamp"] != sha256_file_short(p,16):
                    raise ValueError("存档已变化，请重新读取")
                if int(gold_var.get()) < 0:
                    raise ValueError("金币不能为负数")
                for kind, apply in (("物品",_apply_item),("开关",_apply_sw),("变量",_apply_vr)):
                    if kind in state["pending"]:
                        apply()
                        if kind in state["pending"]:
                            return
                remember_actor()
                set_save_gold(state["data"], int(gold_var.get()))
                if not messagebox.askyesno("确认保存",p + "\n修改项目：" + "、".join(sorted(state["changed"])),parent=win):
                    return
                orig_bak, _last_bak = save_rpgm_save(state["path"], state["fmt"], state["data"])
                st_var.set(f"已保存！原始备份：{os.path.basename(orig_bak)}")
                state.update(dirty=False,changed=set(),edited=set(),stamp=sha256_file_short(p,16))
                _refresh_items()
                _refresh_sw()
                _refresh_vr()
            except Exception as exc:
                messagebox.showerror("保存失败", str(exc), parent=win)

        def _restore_orig(which="orig"):
            p = state["path"]
            if not p or p != save_var.get():
                return
            try:
                used = p + "." + which + ".bak"
                if not messagebox.askyesno("还原存档",f"将覆盖当前存档并放弃未保存修改。\n{used} → {p}",parent=win,default="no"):
                    return
                load_rpgm_save(used)
                shutil.copy2(used,p+".restore.tmp")
                os.replace(p+".restore.tmp",p)
                state["dirty"] = False
                st_var.set(f"已从备份还原：{os.path.basename(used)}")
                _load_selected()
            except Exception as exc:
                messagebox.showwarning("还原失败", str(exc), parent=win)

        ttk.Button(top, text="浏览...", command=_browse_save).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(top, text="读取", style="Secondary.TButton", command=_load_selected).pack(side=tk.LEFT)

        ttk.Button(btns, text="保存修改（自动备份 .bak）", style="Primary.TButton", command=_save_back).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="还原原始存档", style="Danger.TButton", command=_restore_orig).pack(side=tk.LEFT)
        def close_editor():
            if not win.winfo_exists():
                return True
            if not discard():
                return False
            self._guards.remove(close_editor)
            win.destroy()
            return True
        self._guards.append(close_editor)
        win.protocol("WM_DELETE_WINDOW", close_editor)
        save_cb.bind("<<ComboboxSelected>>",lambda e:_load_selected())
        ttk.Button(btns, text="还原上次保存前",command=lambda:_restore_orig("last")).pack(side=tk.LEFT)
        ttk.Button(btns, text="关闭", command=close_editor).pack(side=tk.RIGHT)

        if save_var.get().strip():
            _load_selected()
        self._fit_dialog_window(win, min_w=700, min_h=520)

    def _open_generic_loc_dialog(self):
        existing = getattr(self, "_generic_loc_win", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    cur_gd = self.game_dir_var.get().strip()
                    w_dir = self._generic_loc_widgets.get("dir_var")
                    if cur_gd and w_dir is not None and w_dir.get().strip() != cur_gd:
                        w_dir.set(cur_gd)
                        refresh_fn = self._generic_loc_widgets.get("refresh_info")
                        if callable(refresh_fn):
                            refresh_fn()
                    existing.deiconify()
                    existing.lift()
                    existing.focus_force()
                    return existing
            except Exception:
                pass

        win = tk.Toplevel(self.root)
        self._generic_loc_win = win
        win.title("通用明文 / 语言包工具（Phase 1 · 小众 / 自研引擎）")
        win.transient(self.root)
        style_dark_toplevel(win)

        wrap_w = min(760, max(560, win.winfo_screenwidth() - 180))
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)

        btns = ttk.Frame(frm)
        btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(12, 0))

        saved = self._generic_loc_state
        init_dir = self.game_dir_var.get().strip() or saved.get("dir", "")
        if project_key(init_dir) != project_key(saved.get("dir")):
            saved.clear()
        saved["dir"] = init_dir
        epoch = [0]
        dir_var = tk.StringVar(value=init_dir)
        info_var = tk.StringVar(value="请选择游戏根目录或明文语言包目录")
        excl_var = tk.StringVar(value=saved.get("exclude", ", ".join(DEFAULT_EXCLUDE_NAMES)))
        zh_var = tk.StringVar(value=saved.get("zh_json", ""))
        map_var = tk.StringVar(value=saved.get("loc_map", ""))
        mode_var = tk.StringVar(value="zip")
        update_mf_var = tk.BooleanVar(value=True)
        st_var = tk.StringVar(value="就绪：提取后本窗口将留在原处，可直接点击「2. 立即翻译」等待 .zh.json 自动回传。")

        def _refresh_info(*_args):
            d = dir_var.get().strip()
            if not d or not os.path.isdir(d):
                info_var.set("请选择有效的游戏根目录或明文语言包目录")
                return
            ex = [x.strip() for x in excl_var.get().split(",") if x.strip()]
            token = epoch[0]
            def show(res):
                info_var.set(res.summary + ("\n" + "；".join(res.warnings) if res.warnings else ""))
            self._async(lambda: inspect_generic_loc_dir(d, exclude_names=ex), None, show,
                        lambda: win.winfo_exists() and epoch[0] == token)

        r1 = ttk.Frame(frm)
        r1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(r1, text="游戏/语言包目录:", width=15).pack(side=tk.LEFT)
        ttk.Entry(r1, textvariable=dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_dir():
            d = filedialog.askdirectory(parent=win, title="选择游戏根目录或明文语言包目录")
            if d:
                dir_var.set(d)
                self.game_dir_var.set(d)
                saved["dir"] = d
                _refresh_info()

        ttk.Button(r1, text="浏览...", command=_browse_dir).pack(side=tk.LEFT)
        ttk.Label(frm, textvariable=info_var, style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT).pack(
            anchor=tk.W, pady=(0, 8)
        )

        r2 = ttk.Frame(frm)
        r2.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(r2, text="排除文件名:", width=15).pack(side=tk.LEFT)
        ttk.Entry(r2, textvariable=excl_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(r2, text="重扫", command=_refresh_info).pack(side=tk.LEFT)

        r3 = ttk.Frame(frm)
        r3.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(r3, text="已翻 .zh.json:", width=15).pack(side=tk.LEFT)
        ttk.Entry(r3, textvariable=zh_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_zh():
            p = filedialog.askopenfilename(
                parent=win,
                title="选择已翻译的 .zh.json",
                initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
                filetypes=[("JSON 译文", "*.json"), ("所有文件", "*.*")],
            )
            if p:
                zh_var.set(p)
                saved["zh_json"] = p
                if not map_var.get().strip():
                    stem = os.path.basename(p).replace(".zh.json", ".json")
                    guess = os.path.join(INPUT_DIR, stem + ".loc_map.json")
                    if os.path.isfile(guess):
                        map_var.set(guess)
                        saved["loc_map"] = guess

        ttk.Button(r3, text="浏览...", command=_browse_zh).pack(side=tk.LEFT)

        r4 = ttk.Frame(frm)
        r4.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(r4, text="位置映射表:", width=15).pack(side=tk.LEFT)
        ttk.Entry(r4, textvariable=map_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        def _browse_map():
            p = filedialog.askopenfilename(
                parent=win,
                title="选择提取时生成的 .loc_map.json",
                initialdir=INPUT_DIR if os.path.isdir(INPUT_DIR) else ROOT,
                filetypes=[("映射表 JSON", "*.loc_map.json;*.json")],
            )
            if p:
                map_var.set(p)
                saved["loc_map"] = p

        ttk.Button(r4, text="浏览...", command=_browse_map).pack(side=tk.LEFT)

        r5 = ttk.Frame(frm)
        r5.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(r5, text="回填输出模式:", width=15).pack(side=tk.LEFT)
        ttk.Radiobutton(r5, text="独立 .zip (推荐)", variable=mode_var, value="zip").pack(side=tk.LEFT, padx=(4, 14))
        ttk.Radiobutton(r5, text="独立目录", variable=mode_var, value="dir").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Radiobutton(r5, text="原地覆写 (.zh_bak)", variable=mode_var, value="inplace").pack(side=tk.LEFT)

        ttk.Checkbutton(
            frm,
            text="自动将 manifest.json 中的语言标记更新为 zh-Hans（简体中文）",
            variable=update_mf_var,
        ).pack(anchor=tk.W, pady=(0, 8))

        ttk.Label(frm, textvariable=st_var, style="Sub.TLabel", wraplength=wrap_w, justify=tk.LEFT).pack(
            anchor=tk.W, pady=(0, 6)
        )

        def _do_extract(silent_ok: bool = False) -> str | None:
            d = dir_var.get().strip()
            if not d or not os.path.isdir(d):
                messagebox.showwarning("提示", "请先选择有效的游戏目录或语言包目录。", parent=win)
                return None
            ex = [x.strip() for x in excl_var.get().split(",") if x.strip()]
            invalidate()
            def extracted(res):
                saved.update(
                    dir=d,
                    extracted_json=res.out_json_path,
                    loc_map=res.loc_map_path,
                )
                map_var.set(res.loc_map_path)
                self.input_var.set(res.out_json_path)
                st_var.set(
                    f"提取完成：共 {res.extracted_count:,} 条去重文本（{res.record_count:,} 处位置）。"
                    "窗口已留在原处，可直接点击「2. 立即翻译」等待译文自动回传，或手动选入 .zh.json 后回填。"
                )
                sync()
            run(lambda: extract_generic_loc(d, exclude_names=ex, log_cb=self._log), extracted, "正在提取")

        def _do_translate_inplace():
            if self.is_busy:
                messagebox.showinfo("提示", "当前已有任务在运行，请等待结束后再发起翻译。", parent=win)
                return
            src_json = saved.get("extracted_json", "")

            if not src_json or not os.path.isfile(src_json):
                return
            if not self._check_backend_ready():
                win.lower()
                return

            token = epoch[0]
            def _on_translated(zh_path: str):
                if token != epoch[0] or not win.winfo_exists():
                    return
                saved["zh_json"] = zh_path
                try:
                    if win.winfo_exists():
                        zh_var.set(zh_path)
                        st_var.set(
                            f"翻译完成！已自动回传：{os.path.basename(zh_path)}。"
                            "请点击「3. 生成语言包 / 回填」导出中文语言包。"
                        )
                        win.deiconify()
                        win.lift()

                except Exception:
                    pass

            st_var.set("正在主窗口后台执行本地翻译，完成后译文 .zh.json 将自动回传至本窗口...")
            self._launch_translation_job(src_path=src_json, oneclick_game_dir=None, on_complete_cb=_on_translated)

        def _do_rebuild():
            zp = zh_var.get().strip()
            mp = map_var.get().strip()
            if not zp or not os.path.isfile(zp):
                messagebox.showwarning("提示", "请先翻译或选择已翻译的 .zh.json 文件。", parent=win)
                return
            if not mp or not os.path.isfile(mp):
                messagebox.showwarning("提示", "请先提取或选择对应的 .loc_map.json 位置映射表。", parent=win)
                return
            mode = mode_var.get()
            out_p = None
            if mode == "zip":
                out_p = filedialog.asksaveasfilename(
                    parent=win,
                    title="保存中文语言包 .zip",
                    initialdir=OUTPUT_DIR if os.path.isdir(OUTPUT_DIR) else ROOT,
                    initialfile="zh-Hans_pack.zip",
                    defaultextension=".zip",
                    filetypes=[("ZIP 语言包", "*.zip")],
                )
                if not out_p:
                    return
            elif mode == "dir":
                out_p = filedialog.askdirectory(parent=win, title="选择中文语言包输出目录")
                if not out_p:
                    return
            directory = dir_var.get().strip()
            exclusions = [x.strip() for x in excl_var.get().split(",") if x.strip()]
            update = update_mf_var.get()
            if mode == "inplace" and not messagebox.askyesno("确认原地回写", f"将备份并修改以下目录中的文件。\n{directory}\n译文 {zp}",parent=win,default="no"):
                return
            def rebuild():
                inspection = inspect_generic_loc_dir(directory, exclude_names=exclusions)
                if not inspection.supported:
                    raise ValueError("当前目录未识别到语言包")
                return rebuild_generic_loc(zp, mp, mode=mode, out_path=out_p, update_manifest_zh=update,
                                           log_cb=self._log, expected_root=inspection.source_root)
            run(rebuild, lambda res: st_var.set(f"完成 · {res.output_path} · {res.files_modified} 个文件 · {res.strings_applied} 处"), "正在生成语言包")

        def _do_restore():
            d = dir_var.get().strip()
            if not d or not os.path.isdir(d):
                messagebox.showwarning("提示", "请先选择原游戏或语言包目录。", parent=win)
                return
            if messagebox.askyesno("还原备份", f"将用备份覆盖当前语言包。\n{d}", parent=win, default="no"):
                run(lambda: restore_generic_loc_inplace(d), st_var.set, "正在还原")

        def _close_win():
            if self.is_busy:
                st_var.set("请等待当前任务结束")
                return
            self._generic_loc_win = None
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _close_win)

        def _refit(*_args):
            try:
                if win.winfo_exists():
                    self._fit_dialog_window(win, min_w=820, min_h=500, grow_only=True)
            except Exception:
                pass

        info_var.trace_add("write", _refit)
        st_var.trace_add("write", _refit)

        btn_ext = ttk.Button(btns, text="1. 提取原文", style="Secondary.TButton", command=_do_extract)
        btn_ext.pack(side=tk.LEFT, padx=(0, 6))
        btn_tr = ttk.Button(btns, text="2. 立即翻译", style="Secondary.TButton", command=_do_translate_inplace)
        btn_tr.pack(side=tk.LEFT, padx=(0, 6))
        btn_rb = ttk.Button(btns, text="3. 生成语言包 / 回填", style="Primary.TButton", command=_do_rebuild)
        btn_rb.pack(side=tk.LEFT, padx=(0, 6))
        btn_rs = ttk.Button(btns, text="还原备份", style="Danger.TButton", command=_do_restore)
        btn_rs.pack(side=tk.LEFT)
        ttk.Button(btns, text="关闭", command=_close_win).pack(side=tk.RIGHT)

        def sync(*_):
            if not win.winfo_exists():
                return
            saved.update(zh_json=zh_var.get(), loc_map=map_var.get())
            ready = not self.is_busy and os.path.isdir(dir_var.get().strip())
            enable(btn_ext, ready)
            enable(btn_tr, ready and os.path.isfile(saved.get("extracted_json","")))
            enable(btn_rb, ready and os.path.isfile(map_var.get()) and os.path.isfile(zh_var.get()))
            enable(btn_rs, ready)
            if not self.is_busy and st_var.get().startswith("正在主窗口"):
                st_var.set("任务未回传完整译文，请查看主窗口状态与日志。")

        def invalidate(*_):
            epoch[0] += 1
            saved.clear()
            saved.update(dir=dir_var.get().strip(),exclude=excl_var.get())
            map_var.set("")
            zh_var.set("")
            st_var.set("请重新提取，或手动选择译文和映射表。")
            token = epoch[0]
            self.root.after(320, lambda: _refresh_info() if win.winfo_exists() and epoch[0] == token else None)
            sync()

        def run(job, done, status):
            if self.is_busy:
                return
            token = epoch[0]
            self._set_busy(True, "language")
            self.status_var.set(status)
            freeze(frm, True)
            st_var.set(status)
            def execute():
                try:
                    return True, job()
                except Exception as exc:
                    return False, str(exc)
            def finish(result):
                if win.winfo_exists():
                    freeze(frm, False)
                self._set_busy(False)
                if not win.winfo_exists() or epoch[0] != token:
                    return
                if result[0]:
                    done(result[1])
                    self._set_progress(100, st_var.get())
                    self._log(st_var.get())
                else:
                    self._set_progress(-1, "语言包处理失败")
                    st_var.set("失败 · " + result[1])
                    self._log("[语言包失败] " + result[1])
            self._async(execute, None, finish, lambda: True)
        for v in (dir_var, excl_var):
            v.trace_add("write", invalidate)
        for v in (zh_var,map_var):
            v.trace_add("write", sync)
        sync()
        self._generic_loc_widgets = {
            "sync": sync, "exclude": excl_var,
            "dir_var": dir_var,
            "zh_var": zh_var,
            "map_var": map_var,
            "st_var": st_var,
            "do_extract": _do_extract,
            "btns": btns,
            "refresh_info": _refresh_info,
        }

        if dir_var.get().strip():
            _refresh_info()
        self._fit_dialog_window(win, min_w=820, min_h=500)
        return win

    def _export_patch_pkg(self):
        try:
            json_path = self._translation(self._project)
            if not json_path:
                return
            pkgs = build_patches_for_output(json_path, engine=self._engine or "auto")
            for p in pkgs:
                self._log(f"[导出补丁包] {p}")
            self.status_var.set(f"已导出 {len(pkgs)} 个补丁包" if pkgs else "未生成补丁，请检查译文与引擎")
        except Exception as e:
            self._log(f"[导出失败] {e}")
            messagebox.showerror("导出失败", str(e))

    def _uninstall_patch(self):
        game_dir = self.game_dir_var.get().strip()
        if not game_dir or not os.path.isdir(game_dir):
            messagebox.showwarning("提示", "请先选择要卸载补丁的游戏根目录。")
            return
        if not messagebox.askyesno("卸载中文补丁", f"将移除以下目录的中文补丁并尝试还原备份。\n{game_dir}\n确认卸载？", default="no"):
            return
        try:
            eng, msg = uninstall_patch_from_game(game_dir)
            self._log(f"[卸载:{eng}] {msg}")
            self.status_var.set(msg)
            self._on_game_dir_changed()
        except Exception as e:
            self._log(f"[卸载失败] {e}")
            messagebox.showerror("卸载失败", str(e))

    # 图片识别（双路线本地 OCR + 截图翻译）
    def _build_ocr_page(self, ocr, row, rule, action, caption, hint, choice):
        init_route = (getattr(self.cfg, "ocr_route", "model") or "model").strip().lower()
        if init_route not in ("model", "windows"):
            init_route = "model"
        self.ocr_route_var = tk.StringVar(value=init_route)
        self.ocr_model_key_var = tk.StringVar(value=resolve_ocr_model_key(getattr(self.cfg, "ocr_model_key", "PaddleOCR-VL-1.6")))
        self._ocr_model_labels = [str(OCR_MODEL_CATALOG[k]["label"]) for k in OCR_MODEL_SELECT_KEYS]
        self._ocr_model_key_by_label = {str(OCR_MODEL_CATALOG[k]["label"]): k for k in OCR_MODEL_SELECT_KEYS}
        self.ocr_model_label_var = tk.StringVar(value=str(OCR_MODEL_CATALOG[self.ocr_model_key_var.get()]["label"]))
        self.ocr_model_status_var = tk.StringVar(value="")

        self._ocr_inpaint_labels = [lbl for _k, lbl in INPAINT_MODES]
        self._ocr_inpaint_key_by_label = {lbl: k for k, lbl in INPAINT_MODES}
        self._ocr_inpaint_label_by_key = {k: lbl for k, lbl in INPAINT_MODES}
        init_inp = (getattr(self.cfg, "ocr_inpaint_mode", "lama") or "lama").strip().lower()
        if init_inp not in self._ocr_inpaint_label_by_key:
            init_inp = "lama"
        self.ocr_inpaint_mode_var = tk.StringVar(value=init_inp)
        self.ocr_inpaint_label_var = tk.StringVar(value=self._ocr_inpaint_label_by_key[init_inp])
        self.ocr_merge_lines_var = tk.BooleanVar(value=bool(getattr(self.cfg, "ocr_merge_lines", True)))
        self.ocr_inpaint_status_var = tk.StringVar(value="")
        self._ocr_blocks: list[OcrTextBlock] = []
        self._ocr_rendered_path: str = ""
        self._ocr_show_rendered: bool = False

        self._ocr_win_lang_labels = [lbl for _tag, lbl, _cap, _code in WIN_OCR_LANGUAGES]
        self._ocr_win_tag_by_label = {lbl: tag for tag, lbl, _cap, _code in WIN_OCR_LANGUAGES}
        self._ocr_win_label_by_tag = {tag: lbl for tag, lbl, _cap, _code in WIN_OCR_LANGUAGES}
        init_wtag = getattr(self.cfg, "ocr_win_lang", "ja-JP") or "ja-JP"
        if init_wtag not in self._ocr_win_label_by_tag:
            init_wtag = "ja-JP"
        self.ocr_win_lang_var = tk.StringVar(value=init_wtag)
        self.ocr_win_lang_label_var = tk.StringVar(value=self._ocr_win_label_by_tag[init_wtag])
        self.ocr_win_status_var = tk.StringVar(value="点击「重新检测」检查本机离线 OCR 语言包。")
        self._ocr_win_installed: list[tuple[str, str]] | None = None
        self._ocr_win_prompted = False

        self.ocr_img_var = tk.StringVar(value="")
        self.ocr_img_info_var = tk.StringVar(value="支持 PNG / JPG / WebP / BMP，可拖入或按 Ctrl+V 粘贴剪贴板截图。")
        self._ocr_preview_photo = None
        self._ocr_preview_seq = 0

        caption(ocr, "识别路线")
        route_row = row(ocr)
        rb_model = ttk.Radiobutton(
            route_row,
            text="专用本地 OCR 模型（推荐 · 识别率高 / 未来适用率高）",
            value="model",
            variable=self.ocr_route_var,
            cursor="hand2",
            command=lambda: self._on_ocr_route_clicked("model"),
        )
        rb_model.pack(side="left", padx=(0, 14))
        rb_win = ttk.Radiobutton(
            route_row,
            text="Windows 系统离线 OCR（免下大模型 · 需系统语言包）",
            value="windows",
            variable=self.ocr_route_var,
            cursor="hand2",
            command=lambda: self._on_ocr_route_clicked("windows"),
        )
        rb_win.pack(side="left")
        self._actions.extend([rb_model, rb_win])

        self._ocr_route_host = ttk.Frame(ocr)
        self._ocr_route_host.pack(fill="x", pady=(6, 0))

        # 路线一：专用本地 OCR 模型
        self._ocr_model_frame = ttk.Frame(self._ocr_route_host)
        mrow = row(self._ocr_model_frame)
        ttk.Label(mrow, text="OCR 模型").pack(side="left")
        self.ocr_model_cb = choice(mrow, self.ocr_model_label_var, tuple(self._ocr_model_labels), 38)
        self.ocr_model_cb.bind("<<ComboboxSelected>>", self._on_ocr_model_selected)
        self.btn_ocr_dl_model = action(mrow, "下载 / 校验 OCR 模型", self._start_ocr_model_download, "Secondary")
        self._ocr_model_status_lbl = ttk.Label(self._ocr_model_frame, textvariable=self.ocr_model_status_var, style="Sub.TLabel", wraplength=640)
        self._ocr_model_status_lbl.pack(anchor="w", pady=(4, 0))
        hint(self._ocr_model_frame, "提示：本路线需额外执行一次独立模型下载（保存至 10_model/ocr/），识别率高且未来图片补丁可直接复用同一底座。")

        # 路线二：Windows 系统离线 OCR
        self._ocr_win_frame = ttk.Frame(self._ocr_route_host)
        wrow = row(self._ocr_win_frame)
        ttk.Label(wrow, text="识别语言（前置）").pack(side="left")
        self.ocr_win_lang_cb = choice(wrow, self.ocr_win_lang_label_var, tuple(self._ocr_win_lang_labels), 18)
        self.ocr_win_lang_cb.bind("<<ComboboxSelected>>", self._on_ocr_win_lang_selected)
        action(wrow, "打开语言设置", self._open_win_ocr_settings, lock=False)
        action(wrow, "安装指引", self._show_win_ocr_guide, lock=False)
        action(wrow, "重新检测", self._refresh_win_ocr_languages, lock=False)
        self._ocr_win_status_lbl = ttk.Label(self._ocr_win_frame, textvariable=self.ocr_win_status_var, style="Sub.TLabel", wraplength=640)
        self._ocr_win_status_lbl.pack(anchor="w", pady=(4, 0))

        self._refresh_ocr_model_status()
        self._sync_ocr_route_view()
        inpaint_row = row(ocr)
        ttk.Label(inpaint_row, text="图片回填").pack(side="left")
        self.ocr_inpaint_cb = choice(inpaint_row, self.ocr_inpaint_label_var, tuple(self._ocr_inpaint_labels), 18)
        self.ocr_inpaint_cb.bind("<<ComboboxSelected>>", self._on_ocr_inpaint_selected)
        chk_merge = ttk.Checkbutton(
            inpaint_row,
            text="多行合并保持语序",
            variable=self.ocr_merge_lines_var,
            command=self._persist_ocr_settings,
            cursor="hand2",
        )
        chk_merge.pack(side="left", padx=(10, 10))
        self._actions.append(chk_merge)
        self.btn_ocr_dl_inpaint = action(inpaint_row, "下载/校验修图模型", self._start_inpaint_model_download, "Secondary")
        self._ocr_inpaint_status_lbl = ttk.Label(ocr, textvariable=self.ocr_inpaint_status_var, style="Sub.TLabel", wraplength=640)
        self._ocr_inpaint_status_lbl.pack(anchor="w", pady=(2, 0))
        self._refresh_inpaint_model_status()
        rule(ocr)

        caption(ocr, "上传截图")
        img_row = row(ocr)
        action(img_row, "选择截图", self._browse_ocr_image, side="right")
        action(img_row, "粘贴剪贴板", self._paste_ocr_clipboard, side="right")
        action(img_row, "清除", self._clear_ocr_image, side="right")
        self._ocr_img_entry = ttk.Entry(img_row, textvariable=self.ocr_img_var, style="Desk.TEntry", width=18)
        self._ocr_img_entry.pack(side="left", fill="x", expand=True)
        self._actions.append(self._ocr_img_entry)
        self._tip(self._ocr_img_entry, self.ocr_img_var.get)

        pv_row = ttk.Frame(ocr)
        pv_row.pack(fill="x", pady=(6, 0))
        self._ocr_preview_lbl = ttk.Label(pv_row, text="暂无截图预览", style="Sub.TLabel", anchor="center")
        self._ocr_preview_lbl.pack(side="left", padx=(0, 10))
        ttk.Label(pv_row, textvariable=self.ocr_img_info_var, style="Sub.TLabel", wraplength=320).pack(side="left", anchor="w", fill="x", expand=True)
        pv_btns = ttk.Frame(pv_row)
        pv_btns.pack(side="right", anchor="e")
        pv_top = ttk.Frame(pv_btns)
        pv_top.pack(anchor="e", pady=(0, 4))
        pv_bot = ttk.Frame(pv_btns)
        pv_bot.pack(anchor="e")
        self.btn_ocr_toggle_pv = action(pv_top, "切换原图/译图", self._toggle_ocr_preview_view, lock=False)
        self.btn_ocr_viewer = action(pv_top, "查看大图", self._open_ocr_image_viewer, lock=False)
        self.btn_ocr_save_img = action(pv_bot, "保存译图", self._save_ocr_rendered_image, lock=False)
        self.btn_ocr_copy_img = action(pv_bot, "复制译图", self._copy_ocr_rendered_image, lock=False)
        self._sync_ocr_rendered_buttons()

        rule(ocr)
        act_row = row(ocr)
        self.btn_ocr_run = action(act_row, "识别并回填译图", lambda: self._start_ocr_job(do_ocr=True, do_translate=True, do_render=True), "Primary")
        self.btn_ocr_only = action(act_row, "仅 OCR 识别", lambda: self._start_ocr_job(do_ocr=True, do_translate=False, do_render=False), "Secondary")
        self.btn_ocr_trans = action(act_row, "仅翻译原文", lambda: self._start_ocr_job(do_ocr=False, do_translate=True, do_render=False), "Secondary")
        self.btn_ocr_rerender = action(act_row, "按当前译文重绘", self._rerender_ocr_image_from_text, "Secondary")
        action(act_row, "复制译文", self._copy_ocr_translation, lock=False)

        res_grid = ttk.Frame(ocr)
        res_grid.pack(fill="x", pady=(6, 0))
        res_grid.columnconfigure(0, weight=1, uniform="ocr_cols")
        res_grid.columnconfigure(1, weight=1, uniform="ocr_cols")

        left_box = ttk.Frame(res_grid)
        left_box.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ttk.Label(left_box, text="OCR 识别原文（可手动修正）", style="Sub.TLabel").pack(anchor="w", pady=(0, 2))
        self.ocr_src_text = tk.Text(left_box, height=6, wrap="word", font=("Microsoft YaHei UI", 9), bg="#141B23", fg="#E6EDF5", insertbackground="#E6EDF5", relief="solid", borderwidth=1)
        self.ocr_src_text.pack(fill="x", expand=True)

        right_box = ttk.Frame(res_grid)
        right_box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(right_box, text="本地译文（复用 Hy-MT3 + 术语表）", style="Sub.TLabel").pack(anchor="w", pady=(0, 2))
        self.ocr_dst_text = tk.Text(right_box, height=6, wrap="word", font=("Microsoft YaHei UI", 9), bg="#141B23", fg="#E6EDF5", insertbackground="#E6EDF5", relief="solid", borderwidth=1)
        self.ocr_dst_text.pack(fill="x", expand=True)

        def _paste_hotkey(event):
            if self._screen != self._ocr_page_idx or self.is_busy:
                return
            if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry)):
                return
            self._paste_ocr_clipboard()
            return "break"

        self.root.bind("<Control-v>", _paste_hotkey, add="+")
        self.root.bind("<Control-V>", _paste_hotkey, add="+")

    def _sync_ocr_route_view(self):
        route = self.ocr_route_var.get()
        if route == "windows":
            self._ocr_model_frame.pack_forget()
            if not self._ocr_win_frame.winfo_manager():
                self._ocr_win_frame.pack(fill="x")
        else:
            self._ocr_win_frame.pack_forget()
            if not self._ocr_model_frame.winfo_manager():
                self._ocr_model_frame.pack(fill="x")
        self._sync_body_height()

    def _persist_ocr_settings(self):
        try:
            self.cfg.ocr_route = self.ocr_route_var.get()
            self.cfg.ocr_model_key = self.ocr_model_key_var.get()
            self.cfg.ocr_win_lang = self.ocr_win_lang_var.get()
            self.cfg.ocr_inpaint_mode = self.ocr_inpaint_mode_var.get()
            self.cfg.ocr_merge_lines = bool(self.ocr_merge_lines_var.get())
            save_config(self.cfg)
        except Exception as exc:
            self._log(f"[WARN] 保存 OCR 设置失败: {exc}")

    def _on_ocr_inpaint_selected(self, _event=None):
        mode = self._ocr_inpaint_key_by_label.get(self.ocr_inpaint_label_var.get(), "lama")
        self.ocr_inpaint_mode_var.set(mode)
        self._refresh_inpaint_model_status()
        self._persist_ocr_settings()

    def _refresh_inpaint_model_status(self):
        mode = self.ocr_inpaint_mode_var.get()
        if mode == "lama":
            ready, msg = is_inpaint_model_ready()
            self.ocr_inpaint_status_var.set(msg)
            self._ocr_inpaint_status_lbl.configure(style="Ready.TLabel" if ready else "Warn.TLabel")
        elif mode == "banner":
            self.ocr_inpaint_status_var.set("半透明字幕底条模式（免修图模型，高可读性兜底，保留透明通道）。")
            self._ocr_inpaint_status_lbl.configure(style="Ready.TLabel")
        else:
            self.ocr_inpaint_status_var.set("轻量边缘擦除模式（免修图模型，纯 numpy 环状填充，适合纯色对话框）。")
            self._ocr_inpaint_status_lbl.configure(style="Ready.TLabel")

    def _sync_ocr_rendered_buttons(self):
        has_ren = bool(self._ocr_rendered_path and os.path.isfile(self._ocr_rendered_path))
        has_img = bool(self.ocr_img_var.get().strip() and os.path.isfile(self.ocr_img_var.get().strip()))
        st_ren = "normal" if has_ren else "disabled"
        st_view = "normal" if (has_ren or has_img) else "disabled"
        self.btn_ocr_toggle_pv.configure(state=st_ren)
        self.btn_ocr_save_img.configure(state=st_ren)
        self.btn_ocr_copy_img.configure(state=st_ren)
        self.btn_ocr_viewer.configure(state=st_view)

    def _start_inpaint_model_download(self):
        if self.is_busy:
            return
        ready, _ = is_inpaint_model_ready()
        prompt = (
            f"检测到 {LAMA_MODEL_SPEC['label']} 本地文件已存在，是否重新执行 SHA-256 校验（必要时重下）？"
            if ready
            else f"即将下载：{LAMA_MODEL_SPEC['label']}\n\n"
            "模型保存至 10_model/inpaint/，通过 33Turbo 加速并执行 SHA-256 校验。\n"
            "下载完成后可对复杂 CG/插画上的文字执行无痕去字与译文回填。"
        )
        if not messagebox.askyesno("确认下载无痕修图模型", prompt, default="yes"):
            return
        self.cancel_event.clear()
        self._set_busy(True, "translate")
        self._set_progress(0.0, "正在准备下载 LaMa 无痕修图模型…")

        def _worker():
            try:
                download_inpaint_model(
                    log_cb=self._log,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                )
                self._set_progress(100.0, "LaMa 无痕修图模型已就绪")
                self.root.after(0, self._refresh_inpaint_model_status)
            except Exception as exc:
                self._log(f"[修图模型下载失败] {exc}")
                self._set_progress(-1, "修图模型下载已取消或失败")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(exc): messagebox.showerror("修图模型下载失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_ocr_model_status(self):
        mk = resolve_ocr_model_key(self.ocr_model_key_var.get())
        self.ocr_model_key_var.set(mk)
        ready, msg = is_ocr_model_ready(mk)
        self.ocr_model_status_var.set(msg)
        if hasattr(self, "_ocr_model_status_lbl"):
            self._ocr_model_status_lbl.configure(style="Ready.TLabel" if ready else "Warn.TLabel")
        if hasattr(self, "btn_ocr_dl_model"):
            self.btn_ocr_dl_model.configure(text="重新校验模型" if ready else "下载 OCR 模型")

    def _on_ocr_model_selected(self, _event=None):
        lbl = self.ocr_model_label_var.get()
        mk = self._ocr_model_key_by_label.get(lbl, OCR_MODEL_SELECT_KEYS[0])
        self.ocr_model_key_var.set(mk)
        self._refresh_ocr_model_status()

    def _on_ocr_route_clicked(self, route: str):
        self.ocr_route_var.set(route)
        self._sync_ocr_route_view()
        if route == "windows":
            if not self._ocr_win_prompted:
                self._ocr_win_prompted = True
                self._ask_win_ocr_language_dialog()
            else:
                self._refresh_win_ocr_languages()
        else:
            self._refresh_ocr_model_status()

    def _ask_win_ocr_language_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("选择截图识别语言")
        win.transient(self.root)
        win.grab_set()
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill="both", expand=True)
        ttk.Label(
            frm,
            text="Windows 离线 OCR 需要对应语言的离线识别包。\n请先选择你准备识别的截图源语言：",
            wraplength=420,
        ).pack(anchor="w", pady=(0, 8))
        pick_var = tk.StringVar(value=self.ocr_win_lang_label_var.get())
        cb = ttk.Combobox(frm, textvariable=pick_var, values=tuple(self._ocr_win_lang_labels), state="readonly", width=26)
        cb.pack(anchor="w", pady=(0, 12))
        btns = ttk.Frame(frm)
        btns.pack(fill="x")

        def _confirm():
            tag = self._ocr_win_tag_by_label.get(pick_var.get(), "ja-JP")
            self.ocr_win_lang_var.set(tag)
            self.ocr_win_lang_label_var.set(self._ocr_win_label_by_tag.get(tag, pick_var.get()))
            win.destroy()
            self._refresh_win_ocr_languages(show_missing_prompt=True)

        ttk.Button(btns, text="确认并检测系统语言包", style="Primary.TButton", command=_confirm).pack(side="left")
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="right")
        self._fit_dialog_window(win, min_w=420, min_h=170)

    def _on_ocr_win_lang_selected(self, _event=None):
        tag = self._ocr_win_tag_by_label.get(self.ocr_win_lang_label_var.get(), "ja-JP")
        self.ocr_win_lang_var.set(tag)
        self._update_win_ocr_status_display()

    def _update_win_ocr_status_display(self, show_missing_prompt: bool = False):
        tag = self.ocr_win_lang_var.get()
        installed = self._ocr_win_installed
        if installed is None:
            return
        matched = find_matching_win_ocr_tag(tag, installed)
        if matched:
            self.ocr_win_status_var.set(f"已检测到可用离线 OCR 语言包：{matched}（可直接离线识别）。")
            self._ocr_win_status_lbl.configure(style="Ready.TLabel")
        else:
            installed_txt = ", ".join(t for t, _ in installed) if installed else "无"
            self.ocr_win_status_var.set(f"未安装「{tag}」离线 OCR 包（当前已装：{installed_txt}）。请点击「打开语言设置」或「安装指引」。")
            self._ocr_win_status_lbl.configure(style="Warn.TLabel")
            if show_missing_prompt:
                self._show_win_ocr_guide()

    def _refresh_win_ocr_languages(self, show_missing_prompt: bool = False):
        self.ocr_win_status_var.set("正在检测系统已安装的离线 OCR 语言包…")
        def _work():
            return list_windows_ocr_languages()
        def _done(langs):
            self._ocr_win_installed = langs
            self._update_win_ocr_status_display(show_missing_prompt=show_missing_prompt)
        self._async(_work, None, _done, valid=lambda: not self._closing)

    def _open_win_ocr_settings(self):
        if not open_windows_language_settings():
            messagebox.showinfo("提示", "未能自动打开系统设置，请手动前往：设置 → 时间和语言 → 语言和区域。")

    def _show_win_ocr_guide(self):
        tag = self.ocr_win_lang_var.get()
        guide = build_windows_ocr_install_guide(tag)
        win = tk.Toplevel(self.root)
        win.title("Windows 离线 OCR 语言包安装指引")
        win.transient(self.root)
        win.grab_set()
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=guide, wraplength=500, justify="left").pack(anchor="w", pady=(0, 10))
        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="打开 Windows 语言设置", style="Primary.TButton", command=self._open_win_ocr_settings).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="重新检测", command=lambda: (win.destroy(), self._refresh_win_ocr_languages())).pack(side="left")
        ttk.Button(btns, text="切回专用 OCR 模型", command=lambda: (win.destroy(), self._on_ocr_route_clicked("model"))).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="关闭", command=win.destroy).pack(side="right")
        self._fit_dialog_window(win, min_w=520, min_h=240)

    def _start_ocr_model_download(self):
        if self.is_busy:
            return
        mk = resolve_ocr_model_key(self.ocr_model_key_var.get())
        spec = OCR_MODEL_CATALOG[mk]
        ready, _ = is_ocr_model_ready(mk)
        prompt = (
            f"检测到 {mk} 本地文件已存在，是否重新执行 SHA-256 校验（必要时重下）？\n\n" + OCR_MODEL_DOWNLOAD_NOTICE
            if ready
            else f"即将下载：{spec['label']}\n\n" + OCR_MODEL_DOWNLOAD_NOTICE
        )
        if not messagebox.askyesno("确认二次下载 OCR 模型", prompt, default="yes"):
            return
        self._persist_ocr_settings()
        self.cancel_event.clear()
        self._set_busy(True, "translate")
        self._set_progress(0.0, f"正在准备下载 OCR 模型 {mk}…")

        def _worker():
            try:
                download_ocr_model(
                    mk,
                    log_cb=self._log,
                    progress_cb=lambda frac, txt: self._set_progress(frac * 100.0, txt),
                    cancel_event=self.cancel_event,
                )
                self._set_progress(100.0, f"OCR 模型 {mk} 已就绪")
                self.root.after(0, self._refresh_ocr_model_status)
            except Exception as exc:
                self._log(f"[OCR模型下载失败] {exc}")
                self._set_progress(-1, "OCR 模型下载已取消或失败")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(exc): messagebox.showerror("OCR 模型下载失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _browse_ocr_image(self):
        exts = " ".join(f"*{e}" for e in SUPPORTED_IMAGE_EXTS)
        p = filedialog.askopenfilename(title="选择要识别的游戏截图", filetypes=[("图片文件", exts), ("全部文件", "*.*")])
        if p:
            self._set_ocr_image(p)

    def _paste_ocr_clipboard(self):
        if self.is_busy:
            return
        def _work():
            return save_clipboard_image_to_png()
        def _done(path):
            if path:
                self._set_ocr_image(path)
                self._log(f"[OCR] 已从剪贴板导入截图: {os.path.basename(path)}")
            else:
                messagebox.showinfo("提示", "剪贴板中没有检测到图片，请先截图（如 Win+Shift+S）后再粘贴。")
        self._async(_work, None, _done, valid=lambda: not self._closing and not self.is_busy)

    def _clear_ocr_image(self):
        self.ocr_img_var.set("")
        self._ocr_blocks = []
        self._ocr_rendered_path = ""
        self._ocr_show_rendered = False
        self._ocr_preview_photo = None
        self._ocr_preview_seq = getattr(self, "_ocr_preview_seq", 0) + 1
        self._ocr_preview_lbl.configure(image="", text="暂无截图预览")
        self.ocr_img_info_var.set("支持 PNG / JPG / WebP / BMP，可拖入或按 Ctrl+V 粘贴剪贴板截图。")
        self._sync_ocr_rendered_buttons()

    def _refresh_ocr_preview_display(self, display_path: str, label_tag: str = ""):
        if not display_path or not os.path.isfile(display_path):
            self._ocr_preview_lbl.configure(image="", text="找不到图片")
            self._sync_ocr_rendered_buttons()
            return
        try:
            sz_kb = os.path.getsize(display_path) / 1024.0
        except OSError:
            self._ocr_preview_lbl.configure(image="", text="无法读取图片")
            self._sync_ocr_rendered_buttons()
            return
        self._ocr_preview_seq = getattr(self, "_ocr_preview_seq", 0) + 1
        seq = self._ocr_preview_seq
        pv_dst = os.path.join(WORK_DIR, "ocr_clips", f"_preview_{seq % 4}.png")
        def _work():
            return make_tk_preview_png(display_path, pv_dst, max_w=260, max_h=120)
        def _done(res):
            tag = f"【{label_tag}】" if label_tag else ""
            if res:
                pv_path, ow, oh = res
                try:
                    photo = tk.PhotoImage(file=pv_path)
                    self._ocr_preview_photo = photo
                    self._ocr_preview_lbl.configure(image=photo, text="")
                except Exception:
                    self._ocr_preview_lbl.configure(image="", text="已选择图片")
                dim_txt = f"{ow}×{oh} px · " if ow and oh else ""
                self.ocr_img_info_var.set(f"{tag}{os.path.basename(display_path)}\n{dim_txt}{sz_kb:.1f} KB")
            else:
                self._ocr_preview_lbl.configure(image="", text="已选择图片")
                self.ocr_img_info_var.set(f"{tag}{os.path.basename(display_path)} · {sz_kb:.1f} KB")
            self._sync_ocr_rendered_buttons()
        self._async(
            _work,
            None,
            _done,
            valid=lambda s=seq: not self._closing and getattr(self, "_ocr_preview_seq", 0) == s,
        )

    def _set_ocr_image(self, path: str):
        self.ocr_img_var.set(path)
        self._ocr_blocks = []
        self._ocr_rendered_path = ""
        self._ocr_show_rendered = False
        self._refresh_ocr_preview_display(path, "原图")

    def _toggle_ocr_preview_view(self):
        if not (self._ocr_rendered_path and os.path.isfile(self._ocr_rendered_path)):
            return
        self._ocr_show_rendered = not self._ocr_show_rendered
        if self._ocr_show_rendered:
            self._refresh_ocr_preview_display(self._ocr_rendered_path, "译图")
        else:
            self._refresh_ocr_preview_display(self.ocr_img_var.get().strip(), "原图")

    def _save_ocr_rendered_image(self):
        if not (self._ocr_rendered_path and os.path.isfile(self._ocr_rendered_path)):
            messagebox.showinfo("提示", "尚未生成译图，请先执行「识别并回填译图」。")
            return
        src_name = os.path.splitext(os.path.basename(self.ocr_img_var.get().strip() or "translated"))[0]
        dst = filedialog.asksaveasfilename(
            title="保存中文译图",
            initialfile=f"{src_name}_zh.png",
            defaultextension=".png",
            filetypes=[("PNG 图片", "*.png"), ("JPEG 图片", "*.jpg *.jpeg"), ("WebP 图片", "*.webp")],
        )
        if not dst:
            return
        try:
            ext = os.path.splitext(dst)[1].lower()
            if ext in (".jpg", ".jpeg", ".webp"):
                from PIL import Image

                with Image.open(self._ocr_rendered_path) as im:
                    if ext in (".jpg", ".jpeg"):
                        im.convert("RGB").save(dst, format="JPEG", quality=95)
                    else:
                        im.save(dst, format="WEBP", quality=92)
            else:
                shutil.copy2(self._ocr_rendered_path, dst)
            self._log(f"[OCR] 已保存译图: {os.path.basename(dst)}")
        except Exception as exc:
            messagebox.showerror("保存译图失败", str(exc))

    def _copy_ocr_rendered_image(self):
        if not (self._ocr_rendered_path and os.path.isfile(self._ocr_rendered_path)):
            return
        if copy_image_to_clipboard(self._ocr_rendered_path):
            self._log("[OCR] 已复制译图到剪贴板。")
        else:
            messagebox.showerror("复制失败", "未能将译图写入剪贴板，请使用「保存译图」。")

    def _open_ocr_image_viewer(self):
        orig_p = self.ocr_img_var.get().strip()
        ren_p = self._ocr_rendered_path
        if not (ren_p and os.path.isfile(ren_p)) and not (orig_p and os.path.isfile(orig_p)):
            return
        win = tk.Toplevel(self.root)
        win.title("译图对比预览")
        style_dark_toplevel(win)
        win.transient(self.root)
        state = {"show_ren": bool(ren_p and os.path.isfile(ren_p)), "photo": None, "seq": 0}
        top_bar = ttk.Frame(win, padding=(12, 8))
        top_bar.pack(fill="x")
        info_var = tk.StringVar(value="")
        ttk.Label(top_bar, textvariable=info_var, style="Sub.TLabel").pack(side="left")
        lbl = ttk.Label(win, anchor="center")
        lbl.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        def _render_view():
            target = ren_p if (state["show_ren"] and ren_p and os.path.isfile(ren_p)) else orig_p
            if not target or not os.path.isfile(target):
                return
            state["seq"] += 1
            cur_seq = state["seq"]
            pv = os.path.join(WORK_DIR, "ocr_clips", f"_viewer_{cur_seq % 4}.png")
            tag = "译图" if (target == ren_p) else "原图"
            def _w():
                return make_tk_preview_png(target, pv, max_w=960, max_h=640)
            def _d(res):
                if state["seq"] != cur_seq or not win.winfo_exists():
                    return
                if res:
                    pv_path, ow, oh = res
                    photo = tk.PhotoImage(file=pv_path)
                    state["photo"] = photo
                    lbl.configure(image=photo, text="")
                    info_var.set(f"当前：{tag} · {ow}×{oh} px · {os.path.basename(target)}")
            self._async(_w, None, _d, valid=lambda: not self._closing and win.winfo_exists())

        def _flip():
            if ren_p and os.path.isfile(ren_p):
                state["show_ren"] = not state["show_ren"]
                _render_view()

        ttk.Button(top_bar, text="关闭", command=win.destroy).pack(side="right")
        if ren_p and os.path.isfile(ren_p):
            ttk.Button(top_bar, text="复制译图", command=self._copy_ocr_rendered_image).pack(side="right", padx=(0, 8))
            ttk.Button(top_bar, text="保存译图", style="Primary.TButton", command=self._save_ocr_rendered_image).pack(side="right", padx=(0, 8))
            ttk.Button(top_bar, text="切换原图/译图", command=_flip).pack(side="right", padx=(0, 8))
        self._fit_dialog_window(win, min_w=760, min_h=520)
        _render_view()

    def _copy_ocr_translation(self):
        txt = self.ocr_dst_text.get("1.0", "end-1c").strip()
        if not txt:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(txt)
        self._log("[OCR] 已复制译文到剪贴板。")

    def _rerender_ocr_image_from_text(self):
        if self.is_busy:
            return
        img_path = self.ocr_img_var.get().strip()
        if not img_path or not os.path.isfile(img_path):
            messagebox.showwarning("提示", "请先选择一张原图。")
            return
        if not self._ocr_blocks:
            messagebox.showwarning("提示", "当前没有文字坐标框，请先执行一次「识别并回填译图」（需 PaddleOCR-VL 1.6 或 Windows OCR）。")
            return
        dst_lines = self.ocr_dst_text.get("1.0", "end-1c").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        updated_blocks = []
        for idx, blk in enumerate(self._ocr_blocks):
            tr = dst_lines[idx].strip() if idx < len(dst_lines) else (blk.translated or blk.text)
            updated_blocks.append(OcrTextBlock(
                lines=list(blk.lines),
                text=blk.text,
                bbox=blk.bbox,
                polygons=list(blk.polygons),
                vertical=blk.vertical,
                translated=tr or blk.text,
            ))
        inpaint_mode = self.ocr_inpaint_mode_var.get()
        need_dl_lama = False
        if inpaint_mode == "lama" and not is_inpaint_model_ready()[0]:
            ans = messagebox.askyesnocancel(
                "未检测到 LaMa 修图模型",
                f"当前选择了无痕修图 (LaMa)，但本地尚未下载 {LAMA_MODEL_SPEC['label']}。\n\n"
                "• 是：立即下载 LaMa 并执行无痕修图（推荐）\n"
                "• 否：本次临时回退为轻量边缘擦除模式\n"
                "• 取消：中止重绘",
                default="yes",
            )
            if ans is None:
                return
            if ans:
                need_dl_lama = True
            else:
                inpaint_mode = "edge"

        self.cancel_event.clear()
        self._set_busy(True, "translate")
        self._set_progress(20.0, "正在按当前译文重绘图片…")

        def _worker():
            try:
                if need_dl_lama:
                    download_inpaint_model(
                        log_cb=self._log,
                        progress_cb=lambda frac, txt: self._set_progress(frac * 60.0, txt),
                        cancel_event=self.cancel_event,
                    )
                    self.root.after(0, self._refresh_inpaint_model_status)
                out_png = os.path.join(WORK_DIR, "ocr_clips", f"rendered_{int(time.time() * 1000)}.png")
                ren = render_translated_image(
                    img_path,
                    updated_blocks,
                    out_png,
                    inpaint_mode=inpaint_mode,
                    log_cb=self._log,
                )
                def _apply_ren():
                    self._ocr_blocks = updated_blocks
                    self._ocr_rendered_path = ren.output_path
                    self._ocr_show_rendered = True
                    self._refresh_ocr_preview_display(ren.output_path, "译图")
                self.root.after(0, _apply_ren)
                self._set_progress(100.0, f"重绘完成（{ren.used_mode} · {ren.font_name}）")
            except Exception as exc:
                self._log(f"[OCR 重绘失败] {exc}")
                self._set_progress(-1, "译图重绘失败")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(exc): messagebox.showerror("译图重绘失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _start_ocr_job(self, do_ocr: bool = True, do_translate: bool = True, do_render: bool = True):
        if self.is_busy:
            return
        img_path = self.ocr_img_var.get().strip()
        if do_ocr and (not img_path or not os.path.isfile(img_path)):
            messagebox.showwarning("提示", "请先选择或粘贴一张截图。")
            return
        existing_src = self.ocr_src_text.get("1.0", "end-1c").strip()
        if not do_ocr and do_translate and not existing_src:
            messagebox.showwarning("提示", "OCR 原文为空，请先识别截图或手动输入原文。")
            return

        route = self.ocr_route_var.get()
        mk = resolve_ocr_model_key(self.ocr_model_key_var.get())
        win_lang = self.ocr_win_lang_var.get()
        inpaint_mode = self.ocr_inpaint_mode_var.get()
        merge_lines = bool(self.ocr_merge_lines_var.get())

        if do_ocr and do_render and route == "model" and not OCR_MODEL_CATALOG[mk].get("supports_spotting"):
            sw = messagebox.askyesno(
                "当前模型不支持定位框",
                f"「{mk}」仅支持纯文本识别，不输出文字坐标，无法直接把译文放回原图位置。\n\n"
                "是否切换为首选推荐模型「PaddleOCR-VL-1.6」（原生 Spotting 定位框，支持无痕嵌字）？\n"
                "选「否」则继续仅执行文字识别与翻译。",
                default="yes",
            )
            if sw:
                mk = "PaddleOCR-VL-1.6"
                self.ocr_model_key_var.set(mk)
                self.ocr_model_label_var.set(str(OCR_MODEL_CATALOG[mk]["label"]))
                self._refresh_ocr_model_status()
                self._persist_ocr_settings()
            else:
                do_render = False

        if do_ocr and route == "model":
            ready, _ = is_ocr_model_ready(mk)
            if not ready:
                self._start_ocr_model_download()
                return

        need_dl_lama = False
        if do_render and inpaint_mode == "lama" and not is_inpaint_model_ready()[0]:
            ans = messagebox.askyesnocancel(
                "未检测到 LaMa 无痕修图模型",
                f"当前选择了「无痕修图 (LaMa)」，但本地尚未下载 {LAMA_MODEL_SPEC['label']}。\n\n"
                "• 是：立即下载 LaMa 并执行无痕修图嵌字（推荐）\n"
                "• 否：本次临时回退为轻量边缘擦除模式\n"
                "• 取消：中止任务",
                default="yes",
            )
            if ans is None:
                return
            if ans:
                need_dl_lama = True
            else:
                inpaint_mode = "edge"

        cfg = load_config()
        cfg.ocr_route = route
        cfg.ocr_model_key = mk
        cfg.ocr_win_lang = win_lang
        cfg.ocr_inpaint_mode = self.ocr_inpaint_mode_var.get()
        cfg.ocr_merge_lines = merge_lines
        try:
            save_config(cfg)
        except Exception:
            pass
        if do_translate and cfg.api_mode != "external":
            llama_ok, model_ok, _ = check_ready()
            if not (llama_ok and model_ok):
                self._return_page = self._screen
                self._show_page(self._env_page_idx)
                messagebox.showwarning("环境未就绪", "请先在「运行环境」部署本地翻译模型，或配置外部 API。")
                return

        self.cancel_event.clear()
        self._set_busy(True, "translate")
        self._set_progress(10.0, "正在识别截图文字…" if do_ocr else "正在翻译原文…")

        def _worker():
            try:
                cur_text = existing_src
                src_lang = "auto"
                cur_blocks: list[OcrTextBlock] = list(self._ocr_blocks)
                if do_ocr:
                    if route == "model":
                        res = run_model_ocr(
                            img_path,
                            cfg,
                            model_key=mk,
                            log_cb=self._log,
                            cancel_event=self.cancel_event,
                            detect_boxes=do_render,
                            merge_lines=merge_lines,
                        )
                    else:
                        res = run_windows_ocr(
                            img_path,
                            lang_tag=win_lang,
                            log_cb=self._log,
                            merge_lines=merge_lines,
                        )
                    cur_text = res.text
                    cur_blocks = list(res.blocks)
                    src_lang = res.language if res.language != "auto" else win_lang_code_from_tag(win_lang) if route == "windows" else "auto"
                    def _fill_src(t=cur_text, bs=cur_blocks):
                        self._ocr_blocks = list(bs)
                        self.ocr_src_text.delete("1.0", "end")
                        self.ocr_src_text.insert("1.0", t)
                    self.root.after(0, _fill_src)
                    if not cur_text.strip():
                        self._set_progress(100.0, "未在截图中识别到文字")
                        return
                elif route == "windows":
                    src_lang = win_lang_code_from_tag(win_lang)

                if do_translate and not self.cancel_event.is_set():
                    self._set_progress(45.0, "正在调用本地模型翻译…")
                    if do_ocr and cur_blocks:
                        cur_blocks, zh_text, model_lbl = translate_ocr_blocks(
                            cur_blocks,
                            cfg,
                            source_lang=src_lang,
                            log_cb=self._log,
                            cancel_event=self.cancel_event,
                        )
                    else:
                        zh_text, model_lbl = translate_ocr_text(
                            cur_text,
                            cfg,
                            source_lang=src_lang,
                            log_cb=self._log,
                            cancel_event=self.cancel_event,
                        )
                    def _fill_dst(t=zh_text, bs=cur_blocks):
                        if do_ocr:
                            self._ocr_blocks = list(bs)
                        self.ocr_dst_text.delete("1.0", "end")
                        self.ocr_dst_text.insert("1.0", t)
                    self.root.after(0, _fill_dst)
                    self._log(f"[OCR:完成] 已完成翻译（{model_lbl}）。")

                    if do_render and not self.cancel_event.is_set():
                        if not cur_blocks:
                            self._log("[回填渲染] 当前识别结果未返回文字坐标框，已跳过图片回填。")
                            self._set_progress(100.0, f"翻译完成（未检测到坐标框 · {model_lbl}）")
                        else:
                            if need_dl_lama:
                                self._set_progress(68.0, "正在下载 LaMa 无痕修图模型…")
                                download_inpaint_model(
                                    log_cb=self._log,
                                    progress_cb=lambda frac, txt: self._set_progress(68.0 + frac * 18.0, txt),
                                    cancel_event=self.cancel_event,
                                )
                                self.root.after(0, self._refresh_inpaint_model_status)
                            self._set_progress(88.0, "正在执行无痕修图与系统字体嵌字…")
                            out_png = os.path.join(WORK_DIR, "ocr_clips", f"rendered_{int(time.time() * 1000)}.png")
                            ren = render_translated_image(
                                img_path,
                                cur_blocks,
                                out_png,
                                inpaint_mode=inpaint_mode,
                                log_cb=self._log,
                            )
                            def _show_ren():
                                self._ocr_rendered_path = ren.output_path
                                self._ocr_show_rendered = True
                                self._refresh_ocr_preview_display(ren.output_path, "译图")
                            self.root.after(0, _show_ren)
                            self._set_progress(100.0, f"译图回填完成（{ren.used_mode} · {ren.font_name}）")
                    else:
                        self._set_progress(100.0, f"截图识别与翻译完成（{model_lbl}）")
                else:
                    self._set_progress(100.0, "OCR 识别完成")
            except WindowsOcrLanguageMissingError as miss:
                self._log(f"[OCR:Windows] 缺少离线语言包: {miss.lang_tag}")
                self._set_progress(-1, f"缺少 Windows 离线 OCR 语言包: {miss.lang_tag}")
                self.root.after(0, self._show_win_ocr_guide)
            except Exception as exc:
                self._log(f"[OCR 失败] {exc}")
                self._set_progress(-1, "OCR 任务已取消或失败")
                if not self.cancel_event.is_set():
                    self.root.after(0, lambda err=str(exc): messagebox.showerror("截图识别失败", err))
            finally:
                self._set_busy(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _request_cancel(self):
        if getattr(self, "_mode", "") == "apk":
            self._apk_cancel.set()
        else:
            self.cancel_event.set()
        self.btn_stop.configure(state="disabled")
        self.btn_cancel_deploy.configure(state="disabled")
        self.status_var.set("已请求停止，正在等待任务结束…")
        self._log("已请求安全停止当前任务。")

    def _on_close(self):
        grab = self.root.grab_current()
        if grab and not self._guards:
            grab.winfo_toplevel().lift()
            return
        if self.is_busy:
            if not self._closing and not messagebox.askyesno("确认退出", "等待任务安全结束后退出？翻译任务将保存断点。"):
                return
            self._closing = True
            self._request_cancel()
            self.root.after(200, self._wait_close)
            return
        for guard in list(self._guards):
            if not guard():
                self._closing = False
                return
        self.root.destroy()

    def _wait_close(self):
        if self.is_busy:
            self.root.after(200, self._wait_close)
        else:
            self._on_close()


def main():
    _enable_hidpi()
    root = tk.Tk()
    TranslatorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
