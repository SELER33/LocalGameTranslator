# -*- coding: utf-8 -*-
import importlib
import json
import os
import pickle
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zlib

ext = importlib.import_module("30_src.extractor")


class TestExtractor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_ext_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rpgm_mv_mz_extract_no_note_or_code_leak(self):
        mv = os.path.join(self.tmp, "mv_game")
        os.makedirs(os.path.join(mv, "www", "data"))
        with open(os.path.join(mv, "www", "data", "System.json"), "w", encoding="utf-8") as f:
            json.dump({
                "gameTitle": "Dragon Quest Test",
                "currencyUnit": "Gold",
                "terms": {"commands": ["Fight", "Escape"], "messages": {"victory": "%1 won!"}},
                "switches": ["", "internal_flag_01"],
            }, f)
        with open(os.path.join(mv, "www", "data", "Actors.json"), "w", encoding="utf-8") as f:
            json.dump([None, {"id": 1, "name": "Hero", "note": "<Armor: 5>"}], f)
        with open(os.path.join(mv, "www", "data", "Map001.json"), "w", encoding="utf-8") as f:
            json.dump({
                "displayName": "Silver Village",
                "events": [None, {"pages": [{"list": [
                    {"code": 101, "parameters": ["", 0, 0, 2, "Elder"]},
                    {"code": 401, "parameters": ["Welcome to our village!"]},
                    {"code": 102, "parameters": [["Yes", "No"], 1]},
                    {"code": 355, "parameters": ["$gameSwitches.setValue(1, true);"]},
                ]}]}],
            }, f)

        res = ext.extract_from_game_dir(mv, os.path.join(self.tmp, "out.json"))
        with open(res.out_json_path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(res.engine, "rpgm_mv_mz")
        for expected in ("Dragon Quest Test", "Hero", "Silver Village", "Elder", "Welcome to our village!", "%1 won!"):
            self.assertIn(expected, data)
        self.assertNotIn("<Armor: 5>", data)
        self.assertNotIn("internal_flag_01", data)

    def test_renpy_rpa_rpyc_rpy_and_skip_tl(self):
        rp = os.path.join(self.tmp, "rp_game")
        os.makedirs(os.path.join(rp, "renpy"))
        os.makedirs(os.path.join(rp, "game", "tl", "spanish"))

        with open(os.path.join(rp, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write(
                'define e = Character("Eileen")\n'
                'label start:\n'
                '    e "Hello loose rpy!"\n'
                "    e 'Single quoted dialogue!'\n"
                '    e happy "Line ending with transition!" with dissolve\n'
                '    e @ blush -smile "Temporary attributes line!" nointeract\n'
                '    e """Triple quoted\nmultiline dialogue!"""\n'
                '    menu:\n'
                '        "Go left":\n'
                '            pass\n'
            )
        with open(os.path.join(rp, "game", "tl", "spanish", "script.rpy"), "w", encoding="utf-8") as f:
            f.write('translate spanish strings:\n    old "Go left"\n    new "Ir a la izquierda"\n')

        # Build authentic Ren'Py 8 RPC2 .rpyc (including RevertableDict & defaultdict(list)) inside RPA-3.0 archive
        import collections
        renpy_mod = types.ModuleType("renpy")
        ast_mod = types.ModuleType("renpy.ast")
        rev_mod = types.ModuleType("renpy.revertable")

        class RevertableDict(dict):
            pass

        class Say:
            def __init__(self, who, what, extra=None):
                self.who = who
                self.what = what
                self.extra = extra

        class Menu:
            def __init__(self, items):
                self.items = items

        RevertableDict.__module__ = "renpy.revertable"
        RevertableDict.__qualname__ = "RevertableDict"
        Say.__module__ = "renpy.ast"
        Say.__qualname__ = "Say"
        Menu.__module__ = "renpy.ast"
        Menu.__qualname__ = "Menu"
        ast_mod.Say = Say
        ast_mod.Menu = Menu
        rev_mod.RevertableDict = RevertableDict
        sys.modules["renpy"] = renpy_mod
        sys.modules["renpy.ast"] = ast_mod
        sys.modules["renpy.revertable"] = rev_mod
        try:
            rd = RevertableDict({"flag": True})
            dd = collections.defaultdict(list)
            dd["k"].append(1)
            raw_pkl = zlib.compress(pickle.dumps([
                Say("e", "Hello from compiled rpyc!", extra=(rd, dd)),
                Menu([("Open door", "True", [])]),
            ], protocol=2))
        finally:
            del sys.modules["renpy.revertable"]
            del sys.modules["renpy.ast"]
            del sys.modules["renpy"]

        rpc2 = b"RENPY RPC2" + struct.pack("<III", 1, 34, len(raw_pkl)) + struct.pack("<III", 0, 0, 0) + raw_pkl
        key = 0x13572468
        hdr_len = len(f"RPA-3.0 {0:016x} {key:08x}\n".encode("ascii"))
        idx_dict = {
            "ch1.rpyc": [(hdr_len ^ key, len(rpc2) ^ key, b"")],
            "tl/spanish/bad.rpy": [((hdr_len + len(rpc2)) ^ key, 4 ^ key, b"")],
        }
        idx_blob = zlib.compress(pickle.dumps(idx_dict, protocol=2))
        hdr = f"RPA-3.0 {(hdr_len + len(rpc2) + 4):016x} {key:08x}\n".encode("ascii")
        with open(os.path.join(rp, "game", "archive.rpa"), "wb") as f:
            f.write(hdr + rpc2 + b"XXXX" + idx_blob)

        res = ext.extract_from_game_dir(rp, os.path.join(self.tmp, "rp.json"))
        with open(res.out_json_path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(res.engine, "renpy")
        for s in (
            "Eileen",
            "Hello loose rpy!",
            "Single quoted dialogue!",
            "Line ending with transition!",
            "Temporary attributes line!",
            "Triple quoted\nmultiline dialogue!",
            "Go left",
            "Hello from compiled rpyc!",
            "Open door",
        ):
            self.assertIn(s, data)
        self.assertNotIn("Ir a la izquierda", data)

    def test_tyrano_and_twine_and_traversal_blocked(self):
        ty = os.path.join(self.tmp, "tyrano_game")
        os.makedirs(os.path.join(ty, "data", "scenario"))
        with open(os.path.join(ty, "data", "scenario", "s1.ks"), "w", encoding="utf-8") as f:
            f.write('; comment\nGood morning![p]\n[glink text="Enter room" target="*r"]\n')
        res_ty = ext.extract_from_game_dir(ty, os.path.join(self.tmp, "ty.json"))
        with open(res_ty.out_json_path, encoding="utf-8") as f:
            ty_data = json.load(f)
        self.assertEqual(res_ty.engine, "tyrano")
        self.assertIn("Good morning!", ty_data)
        self.assertIn("Enter room", ty_data)

        # Path traversal in package.json main must NOT read outside HTML
        outside = os.path.join(self.tmp, "outside.html")
        with open(outside, "w", encoding="utf-8") as f:
            f.write('<tw-storydata><tw-passagedata name="S">Secret outside</tw-passagedata></tw-storydata>')
        evil_tw = os.path.join(self.tmp, "evil_tw")
        os.makedirs(evil_tw)
        with open(os.path.join(evil_tw, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "../outside.html"}, f)
        self.assertIsNone(ext._find_twine_html(evil_tw))

    def test_renpy_pycode_5tuple_and_python_data_ast(self):
        rp = os.path.join(self.tmp, "rp_data_game")
        os.makedirs(os.path.join(rp, "renpy"))
        os.makedirs(os.path.join(rp, "game"))

        with open(os.path.join(rp, "game", "loose_data.rpy"), "w", encoding="utf-8") as f:
            f.write(
                "init python:\n"
                "    LOOSE_DB = {'entry': ['朝の挨拶だよ。', '今日も頑張ろう！']}\n"
                "    def _helper():\n"
                '        """Internal docstring should be skipped."""\n'
                "        return 'internal_flag'\n"
            )

        renpy_mod = types.ModuleType("renpy")
        ast_mod = types.ModuleType("renpy.ast")
        sl_mod = types.ModuleType("renpy.sl2")
        slast_mod = types.ModuleType("renpy.sl2.slast")

        class PyCode:
            def __init__(self, source):
                self._source = source

            def __getstate__(self):
                return (1, self._source, ("script.rpy", 1), "exec", 0)

        class Python:
            def __init__(self, source):
                self.code = PyCode(source)

        class Define:
            def __init__(self, varname, source):
                self.varname = varname
                self.code = PyCode(source)

        class SLDisplayable:
            def __init__(self, name, positional, keyword=None):
                self.name = name
                self.positional = positional
                self.keyword = keyword or []

        for cls, mod in (
            (PyCode, "renpy.ast"),
            (Python, "renpy.ast"),
            (Define, "renpy.ast"),
            (SLDisplayable, "renpy.sl2.slast"),
        ):
            cls.__module__ = mod
            cls.__qualname__ = cls.__name__
        ast_mod.PyCode = PyCode
        ast_mod.Python = Python
        ast_mod.Define = Define
        slast_mod.SLDisplayable = SLDisplayable
        sys.modules["renpy"] = renpy_mod
        sys.modules["renpy.ast"] = ast_mod
        sys.modules["renpy.sl2"] = sl_mod
        sys.modules["renpy.sl2.slast"] = slast_mod
        try:
            py_src = (
                "DIALOGUE_DB = {}\n"
                "DIALOGUE_DB['heroine'] = {'morning': ['朝の森は静かだね。', 'おはよう、{HN}。']}\n"
                "BGM_MAP = {'魔法の森': 'forest.ogg'}\n"
                "FLAGS = ['day', 'ambient', 'rainGreet']\n"
                "def helper():\n"
                '    """Docstring must be skipped."""\n'
                "    renpy.play('bgm/forest.ogg')\n"
                "    return 'ok'\n"
                "config.save_directory = 'should_skip_save_dir'\n"
            )
            def_src = "{'alias': '森の魔女'}"
            raw_pkl = zlib.compress(pickle.dumps([
                Python(py_src),
                Define("PROFILE", def_src),
                SLDisplayable("textbutton", ['("次の日へ" if done else "閉じる")']),
            ], protocol=2))
        finally:
            del sys.modules["renpy.sl2.slast"]
            del sys.modules["renpy.sl2"]
            del sys.modules["renpy.ast"]
            del sys.modules["renpy"]

        rpc2 = b"RENPY RPC2" + struct.pack("<III", 1, 34, len(raw_pkl)) + struct.pack("<III", 0, 0, 0) + raw_pkl
        with open(os.path.join(rp, "game", "data_script.rpyc"), "wb") as f:
            f.write(rpc2)

        res = ext.extract_from_game_dir(rp, os.path.join(self.tmp, "rp_data.json"))
        with open(res.out_json_path, encoding="utf-8") as f:
            data = json.load(f)

        for expected in (
            "朝の挨拶だよ。",
            "今日も頑張ろう！",
            "朝の森は静かだね。",
            "おはよう、{HN}。",
            "森の魔女",
            "次の日へ",
            "閉じる",
        ):
            self.assertIn(expected, data)
        for skipped in (
            "魔法の森",
            "Internal docstring should be skipped.",
            "Docstring must be skipped.",
            "internal_flag",
            "day",
            "ambient",
            "rainGreet",
            "should_skip_save_dir",
            "bgm/forest.ogg",
            "forest.ogg",
        ):
            self.assertNotIn(skipped, data)


if __name__ == "__main__":
    unittest.main()
