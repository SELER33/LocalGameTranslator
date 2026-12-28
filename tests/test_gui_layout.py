# -*- coding: utf-8 -*-
"""GUI 弹窗高 DPI 自适应尺寸计算单元测试。"""
from __future__ import annotations

import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

if "gt_core" not in sys.modules:
    _pkg = types.ModuleType("gt_core")
    _pkg.__path__ = [os.path.join(ROOT, "30_src")]
    sys.modules["gt_core"] = _pkg

from gt_core import gui


class TestGuiDialogLayout(unittest.TestCase):
    def test_compute_fitted_window_size_expands_for_high_dpi_content(self):
        # 150%/175% 高 DPI 下控件实际请求宽高大于默认最小值时，必须按实际需求+边距撑开
        w, h = gui.compute_fitted_window_size(
            req_w=860, req_h=640, scr_w=1920, scr_h=1080, min_w=720, min_h=520
        )
        self.assertEqual(w, 860 + 44)
        self.assertEqual(h, 640 + 32)

    def test_compute_fitted_window_size_respects_min_and_screen_bounds(self):
        # 内容较小时保持最小可读宽高
        w1, h1 = gui.compute_fitted_window_size(
            req_w=500, req_h=300, scr_w=1920, scr_h=1080, min_w=720, min_h=520
        )
        self.assertEqual((w1, h1), (720, 520))

        # 极小屏幕下不超出可见屏边界
        w2, h2 = gui.compute_fitted_window_size(
            req_w=1400, req_h=950, scr_w=1280, scr_h=720, min_w=720, min_h=520
        )
        self.assertEqual(w2, 1280 - 60)
        self.assertEqual(h2, 720 - 80)

    def test_manage_and_api_dialogs_not_fixed_unresizable(self):
        with open(os.path.join(ROOT, "30_src", "gui.py"), "r", encoding="utf-8") as f:
            gui_src = f.read()
        self.assertNotIn("win.resizable(False, False)", gui_src)
        self.assertIn("self._fit_dialog_window(win, min_w=720, min_h=520)", gui_src)
        self.assertIn("self._fit_dialog_window(win, min_w=640, min_h=380)", gui_src)

    def test_app_icon_asset_and_apply(self):
        import struct
        import tkinter as tk

        ico_path = gui.get_app_icon_path()
        self.assertIsNotNone(ico_path)
        with open(ico_path, "rb") as f:
            data = f.read()
        self.assertEqual(data[:4], b"\x00\x00\x01\x00")
        count = struct.unpack_from("<H", data, 4)[0]
        self.assertGreaterEqual(count, 5)
        sizes = set()
        for i in range(count):
            bw, bh = struct.unpack_from("<BB", data, 6 + 16 * i)
            sizes.add((256 if bw == 0 else bw, 256 if bh == 0 else bh))
        for expected in ((16, 16), (32, 32), (48, 48), (256, 256)):
            self.assertIn(expected, sizes)

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Headless environment without display")
            return
        try:
            if sys.platform == "win32":
                self.assertTrue(gui._apply_app_icon(root))
        finally:
            root.destroy()

    def test_dark_theme_and_primary_color_button_weights(self):
        import colorsys
        import tkinter as tk
        from tkinter import font as tkfont

        ui_theme = __import__("gt_core.ui_theme", fromlist=["*"])

        # 验证源文件中不再残留浅色硬编码背景，且已全面接入三原色权重样式
        for rel in ("gui.py", "proofreader.py"):
            with open(os.path.join(ROOT, "30_src", rel), "r", encoding="utf-8") as f:
                src = f.read()
            for light_bg in ('background="#FFFFFF"', 'background="#FAFAFA"', 'background="#F5F5F5"'):
                self.assertNotIn(light_bg, src, f"Leftover light background {light_bg} in {rel}")
            for btn_style in ("Primary.TButton", "Secondary.TButton", "Danger.TButton"):
                self.assertIn(btn_style, src, f"Missing {btn_style} in {rel}")

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Headless environment without display")
            return
        try:
            style = ui_theme.apply_dark_theme(root)
            self.assertEqual(style.theme_use(), "clam")
            b_pri = style.lookup("Primary.TButton", "background")
            b_sec = style.lookup("Secondary.TButton", "background")
            b_dan = style.lookup("Danger.TButton", "background")
            b_neu = style.lookup("TButton", "background")
            # 三原色（苏联冷钢蓝/旧铜黄/暗铁红）与中性深灰互不重复，且均保持低饱和度
            self.assertEqual(len({b_pri, b_sec, b_dan, b_neu}), 4)
            for hex_c in (b_pri, b_sec, b_dan):
                r, g, b = [int(hex_c[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
                _h, s, _v = colorsys.rgb_to_hsv(r, g, b)
                self.assertLessEqual(s, 0.65, f"Expected low-saturation Soviet color, got {hex_c} (S={s:.2f})")
            self.assertEqual(b_pri, ui_theme.DARK_PALETTE["primary_bg"])
            self.assertEqual(b_sec, ui_theme.DARK_PALETTE["secondary_bg"])
            self.assertEqual(b_dan, ui_theme.DARK_PALETTE["danger_bg"])
            self.assertEqual(b_neu, ui_theme.DARK_PALETTE["neutral_bg"])
            # Combobox readonly 状态必须保持深色底
            cb_ro_bg = style.lookup("TCombobox", "fieldbackground", state=("readonly",))
            self.assertEqual(cb_ro_bg, ui_theme.DARK_PALETTE["field"])
            # 自定义勾选框 / 单选框指示器必须与中文字高匹配
            self.assertIn("Soviet.Checkbutton.indicator", style.element_names())
            self.assertIn("Soviet.Radiobutton.indicator", style.element_names())
            self.assertIn("Soviet.Checkbutton.indicator", str(style.layout("TCheckbutton")))
            self.assertIn("Soviet.Radiobutton.indicator", str(style.layout("TRadiobutton")))
            line_px = int(tkfont.Font(root=root, family="Microsoft YaHei UI", size=9).metrics("linespace"))
            ind_sz = root._theme_indicator_size
            self.assertGreaterEqual(ind_sz, 16)
            self.assertLessEqual(abs(ind_sz - line_px), 1)
            self.assertEqual(len(root._theme_indicator_imgs), 8)
            for img in root._theme_indicator_imgs:
                self.assertEqual((img.width(), img.height()), (ind_sz, ind_sz))
        finally:
            root.destroy()

    def test_dialog_auto_grow_and_bottom_button_pinning(self):
        import tkinter as tk
        from tkinter import ttk

        with open(os.path.join(ROOT, "30_src", "gui.py"), "r", encoding="utf-8") as f:
            gui_src = f.read()
        self.assertIn("def _fit_dialog_window(self, win: tk.Toplevel, min_w: int, min_h: int, grow_only: bool = False):", gui_src)
        self.assertGreaterEqual(gui_src.count("grow_only=True"), 3)
        self.assertGreaterEqual(gui_src.count("btns.pack(side=tk.BOTTOM"), 3)

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Headless environment without display")
            return
        try:
            fake_app = types.SimpleNamespace(root=root)
            win = tk.Toplevel(root)
            win.withdraw()
            frm = ttk.Frame(win, padding=12)
            frm.pack(fill=tk.BOTH, expand=True)
            btns = ttk.Frame(frm)
            btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
            ttk.Button(btns, text="确定").pack(side=tk.LEFT)
            msg_var = tk.StringVar(value="短提示")
            ttk.Label(frm, textvariable=msg_var, wraplength=460, justify=tk.LEFT).pack(anchor=tk.W)

            gui.TranslatorApp._fit_dialog_window(fake_app, win, min_w=500, min_h=240)
            init_min_w, init_min_h = win.minsize()

            msg_var.set("\n".join(f"动态新增的长提示行 {i}：用于验证窗口会根据新语句自动撑高而不会遮挡底部按钮。" for i in range(12)))
            gui.TranslatorApp._fit_dialog_window(fake_app, win, min_w=500, min_h=240, grow_only=True)
            grown_min_w, grown_min_h = win.minsize()
            self.assertGreaterEqual(grown_min_w, init_min_w)
            self.assertGreater(grown_min_h, init_min_h)
            win.destroy()
        finally:
            root.destroy()


class TestDesktopNavigation(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from unittest.mock import patch
        from gt_core.config import AppConfig
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No display available")
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0.0)
        self.root = root
        with patch.object(gui, "load_config", return_value=AppConfig()), \
             patch.object(gui, "ensure_base_structure"), \
             patch.object(gui.TranslatorApp, "_init_state_async"):
            self.app = gui.TranslatorApp(root)
        root.update()

    def test_page_state_and_log(self):
        app = self.app
        app.input_var.set("sample.json")
        app.include_cheat_box_var.set(True)
        for i, (button, mark) in enumerate(app._nav):
            button.invoke()
            self.root.update()
            self.assertTrue(app._pages[i].winfo_ismapped())
            self.assertEqual(sum(p.winfo_ismapped() for p in app._pages), 1)
            self.assertTrue(button.instate(["selected"]))
        self.assertEqual(app.input_var.get(), "sample.json")
        self.assertTrue(app.include_cheat_box_var.get())
        app._toggle.invoke()
        self.root.update()
        self.assertFalse(app.log_box.winfo_ismapped())
        app._toggle.invoke()
        self.root.update()
        self.assertTrue(app.log_box.winfo_ismapped())

    def test_busy_controls_and_cancel(self):
        app = self.app
        for mode in ("translate", "deploy", "extract", "scan"):
            app.cancel_event.clear()
            app._set_busy(True, mode)
            app._show_page(2)
            self.root.update()
            self.assertTrue(all(w.instate(["disabled"]) for w in app._actions))
            self.assertEqual(app.btn_stop.winfo_ismapped(), mode == "translate")
            self.assertEqual(app.btn_cancel_deploy.winfo_ismapped(), mode == "deploy")
            if mode == "translate":
                app.btn_stop.invoke()
                self.assertTrue(app.cancel_event.is_set())
                self.assertTrue(app.btn_stop.instate(["disabled"]))
            app._set_busy(False)
            self.root.update()
            self.assertTrue(app.backend_cb.instate(["readonly", "!disabled"]))
            self.assertTrue(app.btn_oneclick_all.instate(["!disabled"]))

    def test_cancel_chooser_does_not_launch_translation(self):
        from unittest.mock import patch
        app = self.app
        with patch.object(app, "_check_backend_ready", return_value=True), \
             patch.object(gui.filedialog, "askopenfilename", return_value="") as pick_file, \
             patch.object(gui.filedialog, "askdirectory", return_value="") as pick_game, \
             patch.object(app, "_launch_translation_job") as launch:
            app._start_translate()
            app._start_oneclick_pipeline()
            pick_file.assert_called_once()
            pick_game.assert_called_once()
            launch.assert_not_called()

    def test_generic_loc_page1_jump_and_stay_in_place(self):
        import json
        import shutil
        import tempfile
        from unittest.mock import patch

        app = self.app
        tmp = tempfile.mkdtemp(prefix="ut_gl_gui_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        src = os.path.join(tmp, "content", "data", "Localization", "source")
        os.makedirs(src)
        with open(os.path.join(src, "strings.json"), "w", encoding="utf-8") as f:
            json.dump({"ui": {"ok": "Confirm Action"}}, f)

        # 1) Page 1 识别到小众游戏目录后显示直达跳转按钮，并可直接跳至 04 游戏工具 + 打开处理窗口
        app.game_dir_var.set(tmp)
        app._inspect_selected_game()
        self.root.update()
        self.assertTrue(app._detected_generic_loc)
        self.assertTrue(app._generic_jump_row.winfo_ismapped())

        with patch.object(gui.messagebox, "showinfo") as m_info:
            app.btn_jump_generic.invoke()
            self.root.update()
            self.assertEqual(app._screen, 3)
            win = app._generic_loc_win
            self.assertIsNotNone(win)
            self.assertTrue(win.winfo_exists())
            # 非模态单例：不得调用 grab_set，方便查看主窗口翻译进度与日志
            self.assertIsNone(win.grab_current())

            # 弹窗最小宽度必须能容纳底部全部按钮，防止高 DPI 下折叠/裁切
            btns_frame = app._generic_loc_widgets["btns"]
            btn_sum = sum(c.winfo_reqwidth() for c in btns_frame.winfo_children())
            self.assertGreaterEqual(win.minsize()[0], btn_sum)

            # 提取完成后必须留在原处（仍在第 4 页、弹窗未销毁），等待译文回传
            fake_json = os.path.join(tmp, "ext.json")
            fake_map = os.path.join(tmp, "ext.json.loc_map.json")
            fake_res = types.SimpleNamespace(
                out_json_path=fake_json,
                loc_map_path=fake_map,
                files_scanned=1,
                extracted_count=1,
                record_count=1,
            )
            with patch.object(gui, "extract_generic_loc", return_value=fake_res):
                out = app._generic_loc_widgets["do_extract"]()
            self.root.update()
            self.assertEqual(out, fake_json)
            self.assertEqual(app._screen, 3)
            self.assertTrue(win.winfo_exists())
            self.assertEqual(app._generic_loc_widgets["map_var"].get(), fake_map)
            m_info.assert_called_once()
            win.destroy()

        # 2) 切换为常规内置引擎后，隐藏小众游戏直达按钮
        rp = os.path.join(tmp, "RenpyGame")
        os.makedirs(os.path.join(rp, "game"))
        os.makedirs(os.path.join(rp, "renpy"))
        with open(os.path.join(rp, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write("label start:\n    'hi'\n")
        app.game_dir_var.set(rp)
        app._inspect_selected_game()
        self.root.update()
        self.assertFalse(app._detected_generic_loc)
        self.assertFalse(app._generic_jump_row.winfo_ismapped())

    def test_no_excessive_empty_gap_between_body_and_footer(self):
        app = self.app
        for page_idx in (0, 2):
            app._show_page(page_idx)
            self.root.update_idletasks()
            self.root.update()
            canvas_h = app._canvas.winfo_height()
            host_req_h = app._host.winfo_reqheight()
            self.assertLessEqual(abs(canvas_h - host_req_h), 16, f"page {page_idx}: canvas={canvas_h}, req={host_req_h}")
            page_bottom = app._pages[page_idx].winfo_rooty() + app._pages[page_idx].winfo_height()
            prog_top = app.progress.winfo_rooty()
            gap = prog_top - page_bottom
            self.assertGreaterEqual(gap, 0)
            self.assertLessEqual(gap, 40, f"page {page_idx}: empty gap={gap}px")

        app._toggle.invoke()
        self.root.update_idletasks()
        self.root.update()
        page_bottom = app._pages[2].winfo_rooty() + app._pages[2].winfo_height()
        gap_collapsed = app.progress.winfo_rooty() - page_bottom
        self.assertGreaterEqual(gap_collapsed, 0)
        self.assertLessEqual(gap_collapsed, 40, f"collapsed log empty gap={gap_collapsed}px")


if __name__ == "__main__":
    unittest.main()
