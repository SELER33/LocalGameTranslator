# -*- coding: utf-8 -*-
import importlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest

patcher = importlib.import_module("30_src.patcher")


class TestPatcherSecurityAndCorrectness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_patch_test_")
        self.zh_json = os.path.join(self.tmp, "sample.zh.json")
        with open(self.zh_json, "w", encoding="utf-8") as f:
            json.dump({
                "Hello!": "你好！",
                "Line A": "第一行",
                "Line B": "第二行",
                "gui/title.png": "gui/title.png",
            }, f, ensure_ascii=False)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_package_json_main_path_traversal_blocked(self):
        outside = os.path.join(self.tmp, "outside.html")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("<html><body>outside</body></html>")

        for bad_main in ("../outside.html", "..\\outside.html", outside, "/etc/passwd"):
            gdir = os.path.join(self.tmp, f"evil_{abs(hash(bad_main)) % 10000}")
            os.makedirs(gdir, exist_ok=True)
            with open(os.path.join(gdir, "package.json"), "w", encoding="utf-8") as f:
                json.dump({"main": bad_main}, f)
            with self.assertRaises(ValueError):
                patcher.detect_game_engine(gdir)

    def test_renpy_init_999_chains_game_hook_and_python_uninstall(self):
        game_dir = os.path.join(self.tmp, "中文游戏目录_RenPy")
        os.makedirs(os.path.join(game_dir, "game"))
        os.makedirs(os.path.join(game_dir, "renpy"))
        open(os.path.join(game_dir, "game", "script.rpyc"), "wb").close()

        eng, _ = patcher.install_patch_to_game(self.zh_json, game_dir)
        self.assertEqual(eng, "renpy")

        with open(os.path.join(game_dir, "game", "z_zh_patch.rpy"), encoding="utf-8") as f:
            rpy_src = f.read()
        p1, p2 = rpy_src.split("\n\ninit 999 python:\n", 1)
        b1 = p1.split("init -999 python:\n", 1)[1]
        d1 = "\n".join(ln[4:] if ln.startswith("    ") else ln for ln in b1.splitlines())
        d2 = "\n".join(ln[4:] if ln.startswith("    ") else ln for ln in p2.splitlines())

        class DummyConfig:
            gamedir = os.path.join(game_dir, "game")
            replace_text = None
            say_menu_text_filter = None

        class DummyRenpy:
            @staticmethod
            def loadable(_):
                return False

        ns = {"config": DummyConfig(), "renpy": DummyRenpy()}
        # 1) Run init -999
        exec(compile(d1, "z_zh_patch_early.rpy", "exec"), ns)
        # 2) Simulate the game defining its own replace_text at init 0
        ns["config"].replace_text = lambda s: s.replace("HELLO_TOKEN", "Hello!")
        # 3) Run init 999 (must wrap game's init 0 hook rather than being overwritten!)
        exec(compile(d2, "z_zh_patch_late.rpy", "exec"), ns)

        fn = ns["config"].replace_text
        self.assertEqual(fn("HELLO_TOKEN"), "你好！")
        self.assertEqual(fn("{i}Hello!{/i}"), "{i}你好！{/i}")
        self.assertEqual(fn("Line A\nLine B"), "第一行\n第二行")

        # Pure-Python uninstall works cleanly on non-ASCII game directory
        u_eng, _ = patcher.uninstall_patch_from_game(game_dir)
        self.assertEqual(u_eng, "renpy")
        self.assertFalse(os.path.exists(os.path.join(game_dir, "game", "z_zh_patch.rpy")))
        self.assertFalse(os.path.exists(os.path.join(game_dir, "game", "zh_patch.json")))

    def test_nwjs_non_ascii_subdir_and_safe_python_uninstall_ignores_malicious_bat(self):
        game_dir = os.path.join(self.tmp, "nwjs_unicode")
        sub = os.path.join(game_dir, "中文目录")
        os.makedirs(sub)
        orig_html = "<html><body><script src='main.js'></script></body></html>\n"
        with open(os.path.join(game_dir, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "中文目录/index.html"}, f, ensure_ascii=False)
        html_path = os.path.join(sub, "index.html")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(orig_html)

        eng, _ = patcher.install_patch_to_game(self.zh_json, game_dir)
        self.assertEqual(eng, "nwjs")
        with open(html_path, encoding="utf-8") as f:
            self.assertIn("zh_patch_nwjs.js", f.read())

        # Test standalone uninstall bat on non-ASCII subfolder works cleanly on Windows
        if os.name == "nt":
            env = os.environ.copy()
            env["NOPAUSE"] = "1"
            rc = subprocess.call(["cmd.exe", "/c", os.path.join(game_dir, "uninstall_zh_patch.bat")], env=env)
            self.assertEqual(rc, 0)
            with open(html_path, encoding="utf-8") as f:
                self.assertEqual(f.read(), orig_html)
            self.assertFalse(os.path.exists(os.path.join(sub, "zh_patch_nwjs.js")))

        # Re-install, tamper uninstall_zh_patch.bat with a marker command, and verify pure-Python uninstall NEVER runs it
        patcher.install_patch_to_game(self.zh_json, game_dir)
        pwn_marker = os.path.join(self.tmp, "pwned.txt")
        with open(os.path.join(game_dir, "uninstall_zh_patch.bat"), "w", encoding="ascii") as f:
            f.write(f"@echo off\r\necho pwned > \"{pwn_marker}\"\r\n")

        u_eng, _ = patcher.uninstall_patch_from_game(game_dir)
        self.assertEqual(u_eng, "nwjs")
        self.assertFalse(os.path.exists(pwn_marker), "Python uninstall must NEVER execute game-dir .bat!")
        with open(html_path, encoding="utf-8") as f:
            self.assertEqual(f.read(), orig_html)
        self.assertFalse(os.path.exists(os.path.join(game_dir, "uninstall_zh_patch.bat")))


if __name__ == "__main__":
    unittest.main()
