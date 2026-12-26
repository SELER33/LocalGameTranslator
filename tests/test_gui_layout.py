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
        import tkinter as tk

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
            # 三原色（蓝/黄/红）与中性深灰互不重复
            self.assertEqual(len({b_pri, b_sec, b_dan, b_neu}), 4)
            self.assertEqual(b_pri, ui_theme.DARK_PALETTE["primary_bg"])
            self.assertEqual(b_sec, ui_theme.DARK_PALETTE["secondary_bg"])
            self.assertEqual(b_dan, ui_theme.DARK_PALETTE["danger_bg"])
            self.assertEqual(b_neu, ui_theme.DARK_PALETTE["neutral_bg"])
            # Combobox readonly 状态必须保持深色底
            cb_ro_bg = style.lookup("TCombobox", "fieldbackground", state=("readonly",))
            self.assertEqual(cb_ro_bg, ui_theme.DARK_PALETTE["field"])
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
