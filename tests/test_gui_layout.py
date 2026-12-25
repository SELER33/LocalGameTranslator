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


if __name__ == "__main__":
    unittest.main()
