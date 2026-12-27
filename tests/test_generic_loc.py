# -*- coding: utf-8 -*-
"""通用明文 / 多语言包适配器（Phase 1）单元测试。"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

gl = importlib.import_module("30_src.generic_loc")
patcher = importlib.import_module("30_src.patcher")


class TestGenericLoc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_gl_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build_demo_game(self) -> tuple[str, str]:
        game = os.path.join(self.tmp, "IndieGame")
        src = os.path.join(game, "content", "data", "Localization", "source")
        scenes = os.path.join(src, "scenes")
        fonts = os.path.join(game, "content", "fonts")
        os.makedirs(scenes)
        os.makedirs(fonts)

        with open(os.path.join(fonts, "NotoSansSC-Regular.otf"), "wb") as f:
            f.write(b"OTTO")
        with open(os.path.join(src, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump({"language": "en", "name": "English (source)"}, f)
        with open(os.path.join(src, "grammar.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump({"pronoun": {"subject": "she"}}, f)
        with open(os.path.join(src, "strings.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(
                {
                    "ui": {
                        "id": "main_menu_01",
                        "start": "Start Game",
                        "attack": "Break a potion ({potion}).",
                    }
                },
                f,
                indent=2,
            )
        with open(os.path.join(src, "table.csv"), "w", encoding="utf-8", newline="\n") as f:
            f.write("key,en\nbtn_ok,Confirm Action\n")
        with open(os.path.join(src, "msgs.po"), "w", encoding="utf-8", newline="\n") as f:
            f.write(
                'msgid ""\nmsgstr ""\n\n'
                'msgid "Hello "\n"World"\nmsgstr ""\n'
            )
        with open(os.path.join(src, "ui.ini"), "w", encoding="utf-8", newline="\n") as f:
            f.write('[Menu]\ntitle = "Main Menu"\nicon=menu.png\n')
        with open(os.path.join(src, "strings.resx"), "w", encoding="utf-8", newline="\n") as f:
            f.write(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<root><data name="Greeting"><value>Welcome back!</value></data></root>'
            )
        with open(os.path.join(src, "loc.yml"), "w", encoding="utf-8", newline="\n") as f:
            f.write('l_english:\n  hero_title:0 "Brave Knight"\n')
        with open(os.path.join(scenes, "intro.scene"), "w", encoding="utf-8", newline="\n") as f:
            f.write(
                "[cast a=Hero, b=Guide]\n"
                "[portrait b smiling]\n"
                "As you enter, the room is quiet.\n"
                "b: {heroname}, ready to go?\n"
                "[menu]\n"
                "    a: Yes, let's move!\n"
            )
        with open(os.path.join(scenes, "talk.yarn"), "w", encoding="utf-8", newline="\n") as f:
            f.write(
                "title: Talk\n"
                "tags: test\n"
                "---\n"
                "-> Ask about the tower #line:01a2b\n"
                "Guide: Stay safe out there.\n"
                "===\n"
            )
        return game, src

    def test_inspect_extract_and_rebuild_zip_preserves_lf_and_excludes(self):
        game, src = self._build_demo_game()
        insp = gl.inspect_generic_loc_dir(game)
        self.assertTrue(insp.supported)
        self.assertTrue(insp.has_manifest_json)
        self.assertEqual(os.path.abspath(insp.source_root), os.path.abspath(src))
        self.assertTrue(any("NotoSansSC" in p for p in insp.cjk_fonts))

        ext_json = os.path.join(self.tmp, "out.json")
        res = gl.extract_generic_loc(game, out_json_path=ext_json)
        with open(res.out_json_path, "r", encoding="utf-8") as f:
            src_dict = json.load(f)

        # 技术键、排除文件及指令行不得混入原文
        self.assertIn("Start Game", src_dict)
        self.assertIn("Break a potion ({potion}).", src_dict)
        self.assertIn("Confirm Action", src_dict)
        self.assertIn("Hello World", src_dict)
        self.assertIn("Main Menu", src_dict)
        self.assertIn("Welcome back!", src_dict)
        self.assertIn("Brave Knight", src_dict)
        self.assertIn("{heroname}, ready to go?", src_dict)
        self.assertIn("Yes, let's move!", src_dict)
        self.assertIn("Ask about the tower", src_dict)
        self.assertIn("Stay safe out there.", src_dict)
        self.assertNotIn("main_menu_01", src_dict)
        self.assertNotIn("menu.png", src_dict)
        self.assertNotIn("she", src_dict)
        self.assertNotIn("English (source)", src_dict)
        self.assertNotIn("[portrait b smiling]", src_dict)
        self.assertNotIn("title: Talk", src_dict)

        # 说话人侧车表自动解析 [cast] 别名
        self.assertTrue(res.speakers_path and os.path.isfile(res.speakers_path))
        with open(res.speakers_path, "r", encoding="utf-8") as f:
            spk = json.load(f)
        self.assertEqual(spk["{heroname}, ready to go?"], "Guide")
        self.assertEqual(spk["Yes, let's move!"], "Hero")

        # 模拟全量翻译后导出独立 .zip 语言包
        zh_map = {
            "Start Game": "开始游戏",
            "Break a potion ({potion}).": "打碎一瓶药水（{potion}）。",
            "Confirm Action": "确认操作",
            "Hello World": "你好，世界",
            "Main Menu": "主菜单",
            "Welcome back!": "欢迎回来！",
            "Brave Knight": "勇敢骑士",
            "As you enter, the room is quiet.": "你走进去时，房间十分安静。",
            "{heroname}, ready to go?": "{heroname}，准备出发了吗？",
            "Yes, let's move!": "是的，走吧！",
            "Ask about the tower": "询问关于高塔的事",
            "Stay safe out there.": "在外面注意安全。",
        }
        zh_json = os.path.join(self.tmp, "out.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump(zh_map, f, ensure_ascii=False)

        zip_out = os.path.join(self.tmp, "zh_pack.zip")
        rb = gl.rebuild_generic_loc(zh_json, res.loc_map_path, mode="zip", out_path=zip_out)
        self.assertTrue(rb.manifest_updated)
        self.assertGreaterEqual(rb.files_modified, 7)

        with zipfile.ZipFile(zip_out, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("grammar.json", names)
            mf = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(mf["language"], "zh-Hans")
            self.assertEqual(mf["name"], "简体中文")

            scene_raw = zf.read("scenes/intro.scene")
            self.assertFalse(scene_raw.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r\n", scene_raw)
            scene_txt = scene_raw.decode("utf-8")
            self.assertIn("[portrait b smiling]\n", scene_txt)
            self.assertIn("b: {heroname}，准备出发了吗？\n", scene_txt)
            self.assertIn("    a: 是的，走吧！\n", scene_txt)

            yarn_txt = zf.read("scenes/talk.yarn").decode("utf-8")
            self.assertIn("-> 询问关于高塔的事 #line:01a2b", yarn_txt)
            self.assertIn("Guide: 在外面注意安全。", yarn_txt)

            self.assertIn("zh-Hans", zf.read("table.csv").decode("utf-8").splitlines()[0])
            self.assertIn('msgstr "你好，世界"', zf.read("msgs.po").decode("utf-8"))
            self.assertIn('title = "主菜单"', zf.read("ui.ini").decode("utf-8"))
            self.assertIn("欢迎回来！", zf.read("strings.resx").decode("utf-8"))
            self.assertIn('hero_title:0 "勇敢骑士"', zf.read("loc.yml").decode("utf-8"))

    def test_inplace_backup_and_uninstall_restore(self):
        game, src = self._build_demo_game()
        strings_p = os.path.join(src, "strings.json")
        with open(strings_p, "rb") as f:
            orig_bytes = f.read()

        ext_json = os.path.join(self.tmp, "in.json")
        res = gl.extract_generic_loc(game, out_json_path=ext_json)
        zh_json = os.path.join(self.tmp, "in.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Start Game": "开始游戏"}, f, ensure_ascii=False)

        rb = gl.rebuild_generic_loc(zh_json, res.loc_map_path, mode="inplace")
        self.assertEqual(rb.files_modified, 1)
        self.assertTrue(os.path.isfile(strings_p + ".zh_bak"))
        with open(strings_p, "r", encoding="utf-8") as f:
            self.assertIn("开始游戏", f.read())

        # 主卸载入口亦可无损还原通用明文原地覆写
        eng, _msg = patcher.uninstall_patch_from_game(game)
        self.assertEqual(eng, "generic_loc")
        with open(strings_p, "rb") as f:
            self.assertEqual(f.read(), orig_bytes)
        self.assertFalse(os.path.exists(strings_p + ".zh_bak"))


if __name__ == "__main__":
    unittest.main()
