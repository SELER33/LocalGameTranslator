# -*- coding: utf-8 -*-
"""Tier 1+2 RPG 数据修改箱、RPGM MV/MZ 离线存档修改器与 Unity 检查器桥接单元测试。"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

cheat_box = importlib.import_module("30_src.cheat_box")
save_ed = importlib.import_module("30_src.rpgm_save_editor")
patcher = importlib.import_module("30_src.patcher")
apk_patcher = importlib.import_module("30_src.apk_patcher")
win_to_apk = importlib.import_module("30_src.win_to_apk")
unity_rt = importlib.import_module("30_src.unity_runtime")


def _make_manifest_v3(package: str = "com.lgt.shell.template", version: str = "1.3.0", code: int = 4) -> bytes:
    ns = "http://schemas.android.com/apk/res/android"
    strings = [package, "manifest", "package", "versionName", version, ns, "versionCode", "LGT WebView Game"]
    offsets = []
    buf = bytearray()
    for s in strings:
        offsets.append(len(buf))
        raw = s.encode("utf-8")
        u16_len = len(s.encode("utf-16-le")) // 2
        buf.extend(win_to_apk._encode_utf8_len(u16_len))
        buf.extend(win_to_apk._encode_utf8_len(len(raw)))
        buf.extend(raw)
        buf.append(0)
    buf.extend(b"\x00" * ((-len(buf)) % 4))
    str_start = 28 + len(offsets) * 4
    pool_sz = str_start + len(buf)

    def _attr(ns_i: int, name_i: int, raw_i: int, typ: int, val: int) -> bytes:
        return struct.pack("<IIIHBBI", ns_i, name_i, raw_i, 8, 0, typ, val)

    attrs = (
        _attr(0xFFFFFFFF, 2, 0, 3, 0)
        + _attr(5, 3, 4, 3, 4)
        + _attr(5, 6, 0xFFFFFFFF, 16, code)
    )
    elem = struct.pack("<HHIII", 0x0102, 16, 36 + len(attrs), 1, 0xFFFFFFFF)
    elem += struct.pack("<IIHHH", 0xFFFFFFFF, 1, 20, 20, 3) + struct.pack("<HHH", 0, 0, 0) + attrs
    end_elem = struct.pack("<HHIIIII", 0x0103, 16, 24, 1, 0xFFFFFFFF, 0xFFFFFFFF, 1)
    tail = elem + end_elem
    total = 8 + pool_sz + len(tail)
    out = bytearray(struct.pack("<HHI", 0x0003, 8, total))
    out.extend(struct.pack("<HHIIIIII", 0x0001, 28, pool_sz, len(strings), 0, 0x0100, str_start, 0))
    for off in offsets:
        out.extend(struct.pack("<I", off))
    out.extend(buf)
    out.extend(tail)
    return bytes(out)


def _make_shell_apk(path: str) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("AndroidManifest.xml", _make_manifest_v3())
        zf.writestr("classes.dex", b"dex\n035\x00" + b"\x00" * 64)
        zf.writestr("resources.arsc", b"\x02\x00\x0c\x00\x0c\x00\x00\x00\x00\x00\x00\x00")


def _make_zip_with_entries(path: str, entries: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nm, data in entries.items():
            zf.writestr(nm, data)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class TestCheatBoxAndSaveEditor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_cb_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_html_cheat_box_inject_and_strip_idempotent(self):
        base = "<html><head><title>T</title></head><body><div>hi</div></body></html>"
        once = cheat_box.inject_cheat_box_into_html(base, True, inline_js=False)
        twice = cheat_box.inject_cheat_box_into_html(once, True, inline_js=False)
        self.assertEqual(once, twice)
        self.assertEqual(once.count(cheat_box.CHEAT_BOX_TAG_START), 1)
        self.assertIn(cheat_box.CHEAT_BOX_JS_FILENAME, once)

        inlined = cheat_box.inject_cheat_box_into_html(base, True, inline_js=True)
        self.assertIn("window.__LGT_CHEAT_BOX_INIT__", inlined)
        self.assertNotIn('src="lgt_cheat_box.js"', inlined)

        stripped = cheat_box.inject_cheat_box_into_html(inlined, False)
        self.assertNotIn(cheat_box.CHEAT_BOX_TAG_START, stripped)
        self.assertNotIn("__LGT_CHEAT_BOX_INIT__", stripped)

    def test_nwjs_and_twine_pc_cheat_box_install_and_uninstall(self):
        # 1) RPG Maker MV (NW.js)
        mv = os.path.join(self.tmp, "DemoMV")
        os.makedirs(os.path.join(mv, "www", "js"))
        with open(os.path.join(mv, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "www/index.html"}, f)
        with open(os.path.join(mv, "www", "js", "rpg_core.js"), "w", encoding="utf-8") as f:
            f.write("// mv")
        with open(os.path.join(mv, "www", "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head></head><body><script src='js/main.js'></script></body></html>")
        zh = os.path.join(self.tmp, "mv.zh.json")
        with open(zh, "w", encoding="utf-8") as f:
            json.dump({"Gold": "金币"}, f, ensure_ascii=False)

        eng, msg = patcher.install_patch_to_game(zh, mv, include_cheat_box=True)
        self.assertEqual(eng, "nwjs")
        self.assertIn("修改箱", msg)
        cb_path = os.path.join(mv, "www", cheat_box.CHEAT_BOX_JS_FILENAME)
        self.assertTrue(os.path.isfile(cb_path))
        with open(os.path.join(mv, "www", "index.html"), "r", encoding="utf-8") as f:
            self.assertIn(cheat_box.CHEAT_BOX_JS_FILENAME, f.read())

        patcher.uninstall_patch_from_game(mv)
        self.assertFalse(os.path.exists(cb_path))
        with open(os.path.join(mv, "www", "index.html"), "r", encoding="utf-8") as f:
            self.assertNotIn(cheat_box.CHEAT_BOX_JS_FILENAME, f.read())

        # 2) Standalone Twine HTML (inline JS)
        tw = os.path.join(self.tmp, "DemoTwine")
        os.makedirs(tw)
        with open(os.path.join(tw, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><body><tw-storydata name='T'></tw-storydata></body></html>")
        eng2, _ = patcher.install_patch_to_game(zh, tw, include_cheat_box=True)
        self.assertEqual(eng2, "twine")
        with open(os.path.join(tw, "index.html"), "r", encoding="utf-8") as f:
            tw_html = f.read()
        self.assertIn("window.__LGT_CHEAT_BOX_INIT__", tw_html)
        patcher.uninstall_patch_from_game(tw)
        with open(os.path.join(tw, "index.html"), "r", encoding="utf-8") as f:
            self.assertNotIn("__LGT_CHEAT_BOX_INIT__", f.read())

    def test_renpy_pc_and_apk_and_webview_apk_cheat_box(self):
        zh = os.path.join(self.tmp, "rp.zh.json")
        with open(zh, "w", encoding="utf-8") as f:
            json.dump({"Start": "开始"}, f, ensure_ascii=False)
        ks_dir = os.path.join(self.tmp, "ks")

        # 1) Ren'Py PC
        rp = os.path.join(self.tmp, "DemoRenpy")
        os.makedirs(os.path.join(rp, "game"))
        os.makedirs(os.path.join(rp, "renpy"))
        with open(os.path.join(rp, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write("label start:\n    'hi'\n")
        eng, _ = patcher.install_patch_to_game(zh, rp, include_cheat_box=True)
        self.assertEqual(eng, "renpy")
        cb_rpy = os.path.join(rp, "game", cheat_box.RENPY_CHEAT_BOX_FILENAME)
        self.assertTrue(os.path.isfile(cb_rpy))
        patcher.uninstall_patch_from_game(rp)
        self.assertFalse(os.path.exists(cb_rpy))

        # 2) Ren'Py APK
        src_rp_apk = os.path.join(self.tmp, "src_renpy.apk")
        with zipfile.ZipFile(src_rp_apk, "w") as zf:
            zf.writestr("AndroidManifest.xml", b"\x03\x00\x08\x00")
            zf.writestr("classes.dex", b"dex\n035\x00")
            zf.writestr("assets/x-game/x-script.rpyc", b"RPYC")
            zf.writestr("assets/x-game/x-zz_lgt_cheat_box.rpyc", b"STALE")
        out_rp_apk = os.path.join(self.tmp, "out_renpy_cb.apk")
        apk_patcher.patch_apk_with_json(zh, src_rp_apk, out_apk_path=out_rp_apk, keystore_dir=ks_dir, include_cheat_box=True)
        with zipfile.ZipFile(out_rp_apk, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("assets/x-game/x-zz_lgt_cheat_box.rpy", names)
            self.assertNotIn("assets/x-game/x-zz_lgt_cheat_box.rpyc", names)

        # 3) WebView APK (patch_apk_with_json)
        src_wv_apk = os.path.join(self.tmp, "src_wv.apk")
        with zipfile.ZipFile(src_wv_apk, "w") as zf:
            zf.writestr("AndroidManifest.xml", b"\x03\x00\x08\x00")
            zf.writestr("classes.dex", b"dex\n035\x00")
            zf.writestr("assets/www/index.html", "<html><head></head><body></body></html>")
        out_wv_apk = os.path.join(self.tmp, "out_wv_cb.apk")
        apk_patcher.patch_apk_with_json(zh, src_wv_apk, out_apk_path=out_wv_apk, keystore_dir=ks_dir, include_cheat_box=True)
        with zipfile.ZipFile(out_wv_apk, "r") as zf:
            self.assertIn("assets/www/lgt_cheat_box.js", zf.namelist())
            self.assertIn("lgt_cheat_box.js", zf.read("assets/www/index.html").decode("utf-8"))

        # 4) Win-to-APK: stale PC lgt_cheat_box.js must be excluded when False and embedded when True
        mv = os.path.join(self.tmp, "MvApk")
        os.makedirs(os.path.join(mv, "www", "js"))
        with open(os.path.join(mv, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "www/index.html"}, f)
        with open(os.path.join(mv, "www", "js", "rpg_core.js"), "w", encoding="utf-8") as f:
            f.write("// mv")
        with open(os.path.join(mv, "www", "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head></head><body><script src='js/main.js'></script></body></html>")
        with open(os.path.join(mv, "www", "lgt_cheat_box.js"), "w", encoding="utf-8") as f:
            f.write("// stale pc cheat box")
        shell = os.path.join(self.tmp, "shell_v3.apk")
        _make_shell_apk(shell)

        out_off = os.path.join(self.tmp, "w2a_cb_off.apk")
        win_to_apk.build_apk_from_win_game(mv, out_apk_path=out_off, template_apk_path=shell, keystore_dir=ks_dir, include_cheat_box=False)
        with zipfile.ZipFile(out_off, "r") as zf:
            self.assertNotIn("assets/www/lgt_cheat_box.js", zf.namelist())

        out_on = os.path.join(self.tmp, "w2a_cb_on.apk")
        _sub, _p, s_on = win_to_apk.build_apk_from_win_game(mv, out_apk_path=out_on, template_apk_path=shell, keystore_dir=ks_dir, include_cheat_box=True)
        self.assertIn("修改箱：已启用", s_on)
        with zipfile.ZipFile(out_on, "r") as zf:
            self.assertIn("assets/www/lgt_cheat_box.js", zf.namelist())
            self.assertIn("lgt_cheat_box.js", zf.read("assets/www/index.html").decode("utf-8"))
            cmap = json.loads(zf.read("assets/www/_lgt_case_map.json").decode("utf-8"))
            self.assertEqual(cmap["map"]["lgt_cheat_box.js"], "lgt_cheat_box.js")

    def test_lzstring_and_rpgm_mv_mz_save_roundtrip_and_backup_restore(self):
        sample = json.dumps({"msg": "你好，勇者！⚔ 12345", "arr": list(range(50))}, ensure_ascii=False)
        enc = save_ed.lzstring_compress_to_base64(sample)
        self.assertEqual(save_ed.lzstring_decompress_from_base64(enc), sample)
        self.assertEqual(save_ed.lzstring_decompress_from_base64(save_ed.lzstring_compress_to_base64("")), "")

        game_dir = os.path.join(self.tmp, "SaveGame")
        save_dir = os.path.join(game_dir, "www", "save")
        data_dir = os.path.join(game_dir, "www", "data")
        os.makedirs(save_dir)
        os.makedirs(data_dir)
        with open(os.path.join(data_dir, "System.json"), "w", encoding="utf-8") as f:
            json.dump({"switches": ["", "DoorOpen"], "variables": ["", "Affinity"]}, f)
        with open(os.path.join(data_dir, "Items.json"), "w", encoding="utf-8") as f:
            json.dump([None, {"id": 1, "name": "Potion"}], f)
        with open(os.path.join(game_dir, "www", "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump({"DoorOpen": "大门已开", "Affinity": "好感度", "Potion": "生命药水"}, f, ensure_ascii=False)

        base_save = {
            "party": {"_gold": 100, "_items": {"1": 2}, "_weapons": {}, "_armors": {}},
            "actors": {"_data": [None, {"_actorId": 1, "_name": "Hero", "_level": 5, "_hp": 80, "_mp": 20, "_classId": 1, "_exp": {"1": 300}, "_paramPlus": [0] * 8}]},
            "switches": {"_data": [None, False]},
            "variables": {"_data": [None, 7]},
        }

        # MV (.rpgsave)
        mv_save = os.path.join(save_dir, "file1.rpgsave")
        with open(mv_save, "w", encoding="utf-8") as f:
            f.write(save_ed.lzstring_compress_to_base64(json.dumps(base_save)))
        with open(mv_save, "rb") as rf:
            orig_raw = rf.read()
        self.assertEqual(save_ed.discover_save_files(game_dir), [mv_save])
        names = save_ed.load_rpgm_name_tables(mv_save)
        self.assertEqual(names["items"][1], "生命药水")
        self.assertEqual(names["switches"][1], "大门已开")

        fmt, obj = save_ed.load_rpgm_save(mv_save)
        self.assertEqual(fmt, "rpgm_mv")
        save_ed.set_save_gold(obj, 99999)
        save_ed.set_save_actor_stats(obj, 1, level=50, hp=500, mp=200, exp=8888, param_plus=[100, 50, 20, 10, 5, 5, 5, 5])
        save_ed.set_save_item_count(obj, "items", 1, 99)
        save_ed.set_save_switch(obj, 1, True)
        save_ed.set_save_variable(obj, 1, 42)
        orig_bak, last_bak = save_ed.save_rpgm_save(mv_save, fmt, obj)
        self.assertTrue(os.path.isfile(orig_bak))
        self.assertTrue(os.path.isfile(last_bak))

        _f2, obj2 = save_ed.load_rpgm_save(mv_save)
        snap = save_ed.extract_save_summary(obj2)
        self.assertEqual(snap["gold"], 99999)
        self.assertEqual(snap["items"][1], 99)
        self.assertTrue(snap["switches"][1])
        self.assertEqual(snap["variables"][1], 42)
        self.assertEqual(snap["actors"][0]["level"], 50)

        # Second save must NOT overwrite .orig.bak
        save_ed.set_save_gold(obj2, 123)
        save_ed.save_rpgm_save(mv_save, fmt, obj2)
        with open(orig_bak, "rb") as rf:
            self.assertEqual(rf.read(), orig_raw)
        save_ed.restore_rpgm_save_backup(mv_save)
        with open(mv_save, "rb") as rf:
            self.assertEqual(rf.read(), orig_raw)

        # MZ (.rmmzsave)
        mz_save = os.path.join(save_dir, "file2.rmmzsave")
        with open(mz_save, "wb") as f:
            f.write(zlib.compress(json.dumps(base_save).encode("utf-8")))
        mz_fmt, mz_obj = save_ed.load_rpgm_save(mz_save)
        self.assertEqual(mz_fmt, "rmmz")
        save_ed.set_save_gold(mz_obj, 777)
        save_ed.save_rpgm_save(mz_save, mz_fmt, mz_obj)
        self.assertEqual(save_ed.extract_save_summary(save_ed.load_rpgm_save(mz_save)[1])["gold"], 777)

        # Corrupted save rejected
        bad = os.path.join(save_dir, "bad.rpgsave")
        with open(bad, "wb") as f:
            f.write(b"!!!NOT_A_SAVE!!!")
        with self.assertRaises(ValueError):
            save_ed.load_rpgm_save(bad)

    def test_unity_inspector_catalog_switch_and_lossless_uninstall(self):
        # Catalog SHA-256 sanity
        for key in ("inspector_rue_mono", "inspector_rue_il2cpp", "inspector_ue_mono", "inspector_ue_il2cpp"):
            sha = str(unity_rt.UNITY_RUNTIME_CATALOG[key]["sha256"])
            self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", sha), key)

        game_dir = os.path.join(self.tmp, "UnityDemo")
        os.makedirs(os.path.join(game_dir, "UnityDemo_Data", "Managed"))
        os.makedirs(os.path.join(game_dir, "BepInEx", "core"))
        os.makedirs(os.path.join(game_dir, "BepInEx", "plugins", "UserMod"))
        with open(os.path.join(game_dir, "winhttp.dll"), "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(game_dir, "BepInEx", "plugins", "UserMod", "keep.dll"), "wb") as f:
            f.write(b"KEEP")

        rue_zip = os.path.join(self.tmp, "rue.zip")
        _make_zip_with_entries(rue_zip, {"BepInEx/plugins/RuntimeUnityEditor/RuntimeUnityEditor.dll": b"RUE"})
        ue_zip = os.path.join(self.tmp, "ue.zip")
        _make_zip_with_entries(ue_zip, {"plugins/sinai-dev-UnityExplorer/UnityExplorer.BIE5.Mono.dll": b"UE"})

        def _fake_ensure(key, **_kw):
            return rue_zip if "rue" in key else ue_zip

        zh = os.path.join(self.tmp, "u.zh.json")
        with open(zh, "w", encoding="utf-8") as f:
            json.dump({"Play": "开始"}, f, ensure_ascii=False)

        with mock.patch.object(unity_rt, "ensure_runtime_zip", side_effect=_fake_ensure):
            eng, msg = patcher.install_patch_to_game(
                zh, game_dir, install_unity_runtime=False, unity_inspector_mode="runtime_unity_editor"
            )
            self.assertEqual(eng, "unity")
            self.assertIn("RuntimeUnityEditor", msg)
            self.assertEqual(unity_rt.detect_installed_unity_inspector(game_dir), "runtime_unity_editor")
            self.assertTrue(os.path.isfile(os.path.join(game_dir, "BepInEx", "plugins", "RuntimeUnityEditor", "RuntimeUnityEditor.dll")))

            # Hot switch to UnityExplorer
            sw_msg = patcher.apply_unity_inspector_to_game(game_dir, mode="unity_explorer", ensure_bepinex=False)
            self.assertIn("UnityExplorer", sw_msg)
            self.assertEqual(unity_rt.detect_installed_unity_inspector(game_dir), "unity_explorer")
            self.assertFalse(os.path.exists(os.path.join(game_dir, "BepInEx", "plugins", "RuntimeUnityEditor", "RuntimeUnityEditor.dll")))
            self.assertTrue(os.path.isfile(os.path.join(game_dir, "BepInEx", "plugins", "sinai-dev-UnityExplorer", "UnityExplorer.BIE5.Mono.dll")))

            # Uninstall must remove inspector and keep UserMod
            patcher.uninstall_patch_from_game(game_dir)
            self.assertEqual(unity_rt.detect_installed_unity_inspector(game_dir), "none")
            self.assertTrue(os.path.isfile(os.path.join(game_dir, "BepInEx", "plugins", "UserMod", "keep.dll")))


if __name__ == "__main__":
    unittest.main()
