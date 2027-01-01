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
        self.assertEqual(fn("Line A{w}Line B"), "第一行{w}第二行")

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

    def test_nwjs_rpgm_runtime_escapes_multiline_and_plugin_override(self):
        if not shutil.which("node"):
            self.skipTest("node not installed")
        js_dir = os.path.join(self.tmp, "mv_rt")
        os.makedirs(js_dir)
        with open(os.path.join(js_dir, "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump({
                "Looking at the map,\nthere is a camp.": "从地图来看，\n那里有一座营地。",
                "... and you will see the ancient silver tower...": "…你会看到那座古老的银色高塔……",
                "Town Guide": "城镇向导",
                "Oh, they left.": "哦，他们走了。",
                "Knight": "骑士",
                "Increase Strength by 1.\\": "力量增加1。",
                "Custom HUD Label": "自定义界面标签",
                "Silver Forest": "银色森林",
                "Accept": "接受",
                "HOLD ON A SECOND!": "等一下！",
                "yes": "是的",
                "Whoa": "哇哦……",
            }, f, ensure_ascii=False)
        js_path = os.path.join(js_dir, "zh_patch_nwjs.js")
        with open(js_path, "w", encoding="utf-8") as f:
            f.write(patcher.NWJS_PATCH_JS)

        harness = r'''
const fs = require("fs");
const path = require("path");
const assert = require("assert");

// Minimal browser/RPG Maker MV mock environment
const listeners = {};
global.window = global;
global.document = {
  readyState: "complete",
  currentScript: { src: "file:///" + process.argv[2].replace(/\\/g, "/") },
  head: { appendChild() {} },
  body: null,
  getElementById() { return null; },
  createElement() { return { textContent: "" }; },
  addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
};
global.location = { href: "file:///" + process.argv[2].replace(/\\/g, "/"), pathname: "/" + process.argv[2].replace(/\\/g, "/") };
global.addEventListener = (ev, fn) => { (listeners[ev] = listeners[ev] || []).push(fn); };

global.Game_Message = function() { this._texts = []; };
Game_Message.prototype.add = function(t) { this._texts.push(t); };
Game_Message.prototype.allText = function() { return this._texts.join("\n"); };
Game_Message.prototype.setChoices = function(c) { this._choices = c; };

global.Window_Base = function() {};
Window_Base.prototype.convertEscapeCharacters = function(t) { return t.replace(/\\/g, "\x1b"); };
Window_Base.prototype.drawText = function(t) { return t; };
Window_Base.prototype.drawTextEx = function(t) { return this.convertEscapeCharacters(t); };

global.Bitmap = function() {};
Bitmap.prototype.drawText = function(t) { return t; };

global.Window_Message = function() {};
Window_Message.prototype.startMessage = function() { return $gameMessage._texts.join("\n"); };

global.DataManager = { onLoad(obj) { return obj; } };
global.SceneManager = { run() {}, goto() {} };

// 1. Load zh_patch_nwjs.js
require(process.argv[2]);

// 2. Simulate YEP_MessageCore loading AFTER zh_patch_nwjs.js and overwriting convertEscapeCharacters!
Window_Base.prototype.convertEscapeCharacters = function(t) { return t.replace(/\\/g, "\x1b"); };
SceneManager.run(); // triggers re-hook!

const wb = new Window_Base();
// Test Yanfly name box + escape codes
assert.strictEqual(
  wb.convertEscapeCharacters("\\n<Knight>\\C[1]Oh, they left.\\C[0]"),
  "\x1bn<骑士>\x1bC[1]哦，他们走了。\x1bC[0]"
);
// Test MTool trailing backslash artifact
assert.strictEqual(wb.drawText("Increase Strength by 1."), "力量增加1。");
// Test Bitmap.drawText direct plugin drawing
assert.strictEqual(new Bitmap().drawText("Custom HUD Label"), "自定义界面标签");
// Test Game_Message.allText matching joined multiline block with extra space before \n
const gm = new Game_Message();
gm.add("Looking at the map, ");
gm.add("there is a camp.");
assert.strictEqual(gm.allText(), "从地图来看，\n那里有一座营地。");
// Test inline \. pauses inside dramatic ellipsis (.\..\.. displays as "...") + Yanfly name box
assert.strictEqual(
  wb.convertEscapeCharacters("\\N<Town Guide>.\\..\\.. and you will see the ancient silver tower.\\..\\.."),
  "\x1bN<城镇向导>…你会看到那座古老的银色高塔……"
);
// Test trailing \. after 3 dots is preserved while body still matches
assert.strictEqual(
  wb.convertEscapeCharacters("\\N<Town Guide>.\\..\\.. and you will see the ancient silver tower.\\..\\..\\."),
  "\x1bN<城镇向导>…你会看到那座古老的银色高塔……\x1b."
);
// Test <WordWrap> split across two 401 lines matching single-line MTool key via flat-space index
global.$gameMessage = new Game_Message();
$gameMessage._texts = ["\\N<Town Guide><WordWrap>... and you will see the", "ancient silver tower..."];
const wm = new Window_Message();
assert.strictEqual(wm.startMessage(), "\\N<城镇向导><WordWrap>…你会看到那座古老的银色高塔……");
// Test mixed Show Text box: line 0 is short sentence with name box, lines 1-2 are wrapped long sentence with \. pauses
$gameMessage._texts = [
  "\\N<Town Guide>Oh, they left.",
  ".\\..\\.. and you will see the",
  "ancient silver tower.\\..\\.."
];
assert.strictEqual(wm.startMessage(), "\\N<城镇向导>哦，他们走了。\n…你会看到那座古老的银色高塔……");
// Test word-style plugin tag (\Shake), outer quotes/parens, and trailing <3
assert.strictEqual(wb.convertEscapeCharacters("\\Shake HOLD ON A SECOND!"), "\x1bShake 等一下！");
assert.strictEqual(wb.drawText("(yes)"), "(是的)");
assert.strictEqual(wb.drawText("\"yes\""), "\"是的\"");
assert.strictEqual(wb.drawText("Whoa <3"), "哇哦…… <3");
// Test DataManager.onLoad translating $dataMap displayName + joined 401 block + 102 choice
const mapObj = {
  displayName: "Silver Forest",
  events: [null, { pages: [{ list: [
    { code: 401, parameters: ["Looking at the map, "] },
    { code: 401, parameters: ["there is a camp."] },
    { code: 102, parameters: [["Accept"], 0] },
  ]}]}]
};
DataManager.onLoad(mapObj);
assert.strictEqual(mapObj.displayName, "银色森林");
assert.strictEqual(mapObj.events[1].pages[0].list[0].parameters[0], "从地图来看，");
assert.strictEqual(mapObj.events[1].pages[0].list[1].parameters[0], "那里有一座营地。");
assert.strictEqual(mapObj.events[1].pages[0].list[2].parameters[0][0], "接受");
process.exit(0);
'''
        harness_path = os.path.join(js_dir, "run_test.js")
        with open(harness_path, "w", encoding="utf-8") as f:
            f.write(harness)
        res = subprocess.run(["node", harness_path, js_path], capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, f"Node RPGM runtime test failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")

    def test_renpy_store_container_patch_protects_dict_keys_and_overrides_fontgroups(self):
        import types
        import sys

        game_dir = os.path.join(self.tmp, "renpy_store_patch")
        os.makedirs(os.path.join(game_dir, "game"))
        os.makedirs(os.path.join(game_dir, "renpy"))
        open(os.path.join(game_dir, "game", "script.rpyc"), "wb").close()

        patch_json = os.path.join(self.tmp, "store.zh.json")
        with open(patch_json, "w", encoding="utf-8") as f:
            json.dump({
                "おはよう、{HN}。": "早安，{HN}。",
                "朝の森": "清晨的森林",
                "魔法の森": "魔法森林",
                "[tag] {HN}": "[标签] {HN}",
            }, f, ensure_ascii=False)

        eng, _ = patcher.install_patch_to_game(patch_json, game_dir)
        self.assertEqual(eng, "renpy")

        with open(os.path.join(game_dir, "game", "z_zh_patch.rpy"), encoding="utf-8") as f:
            rpy_src = f.read()
        p1, p2 = rpy_src.split("\n\ninit 999 python:\n", 1)
        b1 = p1.split("init -999 python:\n", 1)[1]
        d1 = "\n".join(ln[4:] if ln.startswith("    ") else ln for ln in b1.splitlines())
        d2 = "\n".join(ln[4:] if ln.startswith("    ") else ln for ln in p2.splitlines())

        class DummyFontGroup:
            def __init__(self):
                self.entries = []

            def add(self, font, start, end):
                self.entries.append((font, start, end))

        class DummyStore:
            pass

        class DummyConfig:
            gamedir = os.path.join(game_dir, "game")
            replace_text = None
            say_menu_text_filter = None

        class DummyRenpy:
            store = DummyStore()

            @staticmethod
            def loadable(path):
                return path in ("fonts/zh_font.ttf", "fonts/NotoEmoji.ttf")

        class DummyGui:
            text_font = "old.ttf"

        class DummyStyleObj:
            font = "old.ttf"

        class DummyStyle:
            default = DummyStyleObj()

        font_mod = types.ModuleType("renpy.text.font")
        font_mod.FontGroup = DummyFontGroup
        text_mod = types.ModuleType("renpy.text")
        text_mod.font = font_mod
        renpy_pkg = types.ModuleType("renpy")
        renpy_pkg.text = text_mod
        old_mods = {k: sys.modules.get(k) for k in ("renpy", "renpy.text", "renpy.text.font")}
        sys.modules["renpy"] = renpy_pkg
        sys.modules["renpy.text"] = text_mod
        sys.modules["renpy.text.font"] = font_mod
        try:
            st = DummyRenpy.store
            st.DIALOGUE_DB = {"a": ["おはよう、{HN}。", "朝の森"]}
            st.BGM_MAP = {"魔法の森": "forest.ogg"}
            st.PLACES = ["魔法の森", "朝の森"]
            st.TUPLE_DATA = ("おはよう、{HN}。", "魔法の森")
            st.JP_FONT = DummyFontGroup()
            st.JP_FONT.add("fonts/FakeJP.ttf", None, None)
            st.JP_POP = "fonts/FakeJP.ttf"

            ns = {"config": DummyConfig(), "renpy": DummyRenpy(), "gui": DummyGui(), "style": DummyStyle()}
            exec(compile(d1, "z_zh_patch_early.rpy", "exec"), ns)
            exec(compile(d2, "z_zh_patch_late.rpy", "exec"), ns)

            # Non-key values in dict/list/tuple are translated in place (preserving {HN})
            self.assertEqual(st.DIALOGUE_DB["a"][0], "早安，{HN}。")
            self.assertEqual(st.DIALOGUE_DB["a"][1], "清晨的森林")
            self.assertEqual(st.PLACES[1], "清晨的森林")
            self.assertEqual(st.TUPLE_DATA, ("早安，{HN}。", "魔法の森"))

            # Dict key AND any string matching a dict key remain untouched in place
            self.assertIn("魔法の森", st.BGM_MAP)
            self.assertEqual(st.PLACES[0], "魔法の森")
            self.assertEqual(st.BGM_MAP[st.PLACES[0]], "forest.ogg")

            # Display-time hook still translates protected dict key and handles [[/{{ unescaping
            self.assertEqual(ns["config"].replace_text("魔法の森"), "魔法森林")
            self.assertEqual(ns["config"].replace_text("[[tag] {{HN}"), "[[标签] {{HN}")
            self.assertEqual(ns["config"].replace_text("[[tag]] {{HN}}"), "[[标签]] {{HN}}")

            # Custom FontGroup and .ttf/.otf store globals are overridden with Emoji+Chinese FontGroup
            self.assertIsInstance(st.JP_FONT, DummyFontGroup)
            self.assertIsInstance(st.JP_POP, DummyFontGroup)
            self.assertEqual(st.JP_FONT.entries[0][0], "fonts/NotoEmoji.ttf")
            self.assertEqual(st.JP_FONT.entries[1][0], "fonts/zh_font.ttf")
        finally:
            for k, v in old_mods.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


if __name__ == "__main__":
    unittest.main()
