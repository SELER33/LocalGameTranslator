# -*- coding: utf-8 -*-
"""构建脚本（build_exe.py）与版本号抽离优化单元测试。"""
from __future__ import annotations

import importlib
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

build_exe = importlib.import_module("build_exe")
version_mod = importlib.import_module("30_src.version")


class TestBuildExeOptimizations(unittest.TestCase):
    def test_version_module_matches_build_default(self):
        self.assertRegex(version_mod.APP_VERSION, r"^\d+\.\d+\.\d+$")
        self.assertEqual(build_exe.load_default_version(), version_mod.APP_VERSION)
        self.assertEqual(build_exe.DEFAULT_VERSION, version_mod.APP_VERSION)

    def test_nuitka_cmd_uses_all_cores_lto_no_and_nofollow(self):
        with mock.patch("build_exe.os.cpu_count", return_value=20):
            cmd_rel = build_exe.build_nuitka_cmd(
                "2.4.1.0",
                "out",
                "entry.py",
                jobs=0,
                compiler="mingw64",
                fast=False,
            )
            cmd_fast = build_exe.build_nuitka_cmd(
                "2.4.1.0",
                "out",
                "entry.py",
                jobs=0,
                compiler="mingw64",
                fast=True,
            )

        self.assertIn("--jobs=20", cmd_rel)
        self.assertIn("--lto=no", cmd_rel)
        self.assertIn(
            f"--nofollow-import-to={build_exe.NOFOLLOW_IMPORTS}",
            cmd_rel,
        )
        for mod_name in ("numpy.testing", "numpy.f2py", "numpy.ma", "numpy.polynomial", "pytest", "unittest", "sympy", "mpmath"):
            self.assertIn(mod_name, build_exe.NOFOLLOW_IMPORTS)
        self.assertNotIn("--onefile-no-compression", cmd_rel)
        self.assertIn("--onefile-no-compression", cmd_fast)

    def test_gui_imports_app_version_dynamically(self):
        gui_path = os.path.join(ROOT, "30_src", "gui.py")
        with open(gui_path, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("from .version import APP_VERSION", src)
        self.assertIn('f"LocalGameTranslator  {APP_VERSION}    |    本地游戏翻译"', src)
        self.assertIn('text=f"v{APP_VERSION}"', src)
        self.assertIsNone(re.search(r'LocalGameTranslator\s+\d+\.\d+\.\d+', src))

    def test_pgmmv_numpy_works_without_pruned_submodules(self):
        blocked = tuple(p.strip() for p in build_exe.NOFOLLOW_IMPORTS.split(",") if p.strip())

        class _Blocker:
            def find_spec(self, fullname, path, target=None):
                if any(fullname == b or fullname.startswith(b + ".") for b in blocked):
                    raise ImportError(f"Blocked {fullname}")
                return None

        blocker = _Blocker()
        sys.meta_path.insert(0, blocker)
        try:
            saved_mods = {
                k: sys.modules.pop(k)
                for k in list(sys.modules)
                if k == "numpy" or k.startswith("numpy.") or k == "30_src.pgmmv_codec"
            }
            try:
                np_mod = importlib.import_module("numpy")
                self.assertTrue(hasattr(np_mod, "frombuffer"))
                codec = importlib.import_module("30_src.pgmmv_codec")
                self.assertIsNotNone(codec._np)
                key = b"\x01" * 16
                plain = (b"PGMMV_TEST_BLOCK" * 300)
                ct = codec.TwofishCipher(key).decrypt_cbc(
                    plain, b"\x00" * 16, use_numpy=True
                )
                self.assertEqual(len(ct), len(plain))
            finally:
                for k in list(sys.modules):
                    if k == "numpy" or k.startswith("numpy.") or k == "30_src.pgmmv_codec":
                        sys.modules.pop(k, None)
                sys.modules.update(saved_mods)
        finally:
            sys.meta_path.remove(blocker)


if __name__ == "__main__":
    unittest.main()
