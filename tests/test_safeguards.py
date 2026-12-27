# -*- coding: utf-8 -*-
"""防误操作与自愈机制单元测试（自动寻根、压缩包提示、防张冠李戴、运行中保护、完整清单卸载脚本、部署位置检查、重复按钮回归、Unity杂音过滤）。"""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

if "gt_core" not in sys.modules:
    _pkg = types.ModuleType("gt_core")
    _pkg.__path__ = [os.path.join(ROOT, "30_src")]
    sys.modules["gt_core"] = _pkg

from gt_core import deployer, extractor, patcher, unity_extractor, unity_runtime


def _fake_pe_x64() -> bytes:
    buf = bytearray(0x100)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    buf[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x84, 0x8664)
    return bytes(buf)


class TestSafeguardsAndFoolproofing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_safe_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_auto_resolve_wrapper_data_subdir_and_too_deep_subdir(self):
        # 模拟外壳启动器目录：OuterGame/launcher.exe + OuterGame/Data/UnityPlayer.dll + OuterGame/Data/OuterGame_Data/Managed
        outer = os.path.join(self.tmp, "OuterGame")
        data_sub = os.path.join(outer, "Data")
        u_data = os.path.join(data_sub, "OuterGame_Data")
        os.makedirs(os.path.join(u_data, "Managed"))
        with open(os.path.join(outer, "launcher.exe"), "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(data_sub, "UnityPlayer.dll"), "wb") as f:
            f.write(_fake_pe_x64())

        # 选外层外壳目录 → 自动向下定位至 Data
        eng_e, root_e = extractor.resolve_extractable_game_dir(outer)
        self.assertEqual(eng_e, "unity")
        self.assertEqual(os.path.normcase(root_e), os.path.normcase(data_sub))

        eng_p, _detail, root_p = patcher.resolve_game_engine(outer)
        self.assertEqual(eng_p, "unity")
        self.assertEqual(os.path.normcase(root_p), os.path.normcase(data_sub))

        # 选得太深（点进了 OuterGame_Data）→ 自动向上定位至 Data
        eng_up, root_up = extractor.resolve_extractable_game_dir(u_data)
        self.assertEqual(eng_up, "unity")
        self.assertEqual(os.path.normcase(root_up), os.path.normcase(data_sub))

    def test_unextracted_archive_folder_gives_friendly_hint(self):
        arc_dir = os.path.join(self.tmp, "ArchiveOnly")
        os.makedirs(arc_dir)
        with open(os.path.join(arc_dir, "MyGame_v1.0.zip"), "wb") as f:
            f.write(b"PK\x05\x06" + b"\x00" * 18)

        with self.assertRaises(RuntimeError) as ctx1:
            extractor.resolve_extractable_game_dir(arc_dir)
        self.assertIn("未解压的压缩包", str(ctx1.exception))

        with self.assertRaises(RuntimeError) as ctx2:
            patcher.resolve_game_engine(arc_dir)
        self.assertIn("未解压的压缩包", str(ctx2.exception))

    def test_translation_mismatch_and_incomplete_detection(self):
        g_beta = os.path.join(self.tmp, "BetaChronicle", "Data")
        os.makedirs(os.path.join(g_beta, "BetaChronicle_Data", "Managed"))
        with open(os.path.join(g_beta, "UnityPlayer.dll"), "wb") as f:
            f.write(_fake_pe_x64())

        logs_dir = os.path.join(self.tmp, "logs")
        os.makedirs(logs_dir)
        with open(os.path.join(logs_dir, "BetaChronicle_extracted_report.json"), "w", encoding="utf-8") as f:
            json.dump({"completed": False, "translated_total": 120, "total_entries": 500}, f)

        # 不同游戏名 -> 触发防张冠李戴
        chk1 = patcher.check_translation_match_and_completeness(
            os.path.join(self.tmp, "AlphaStory_extracted.zh.json"), g_beta, logs_dir=logs_dir
        )
        self.assertTrue(chk1["name_mismatch"])
        self.assertFalse(chk1["incomplete"])

        # MTool 默认通用文件名 -> 不误报
        chk2 = patcher.check_translation_match_and_completeness(
            os.path.join(self.tmp, "ManualTransFile.zh.json"), g_beta, logs_dir=logs_dir
        )
        self.assertFalse(chk2["name_mismatch"])

        # 匹配父目录名但上次暂停 -> 识别为匹配 + 半成品
        chk3 = patcher.check_translation_match_and_completeness(
            os.path.join(self.tmp, "BetaChronicle_extracted.zh.json"), g_beta, logs_dir=logs_dir
        )
        self.assertFalse(chk3["name_mismatch"])
        self.assertTrue(chk3["incomplete"])

    def test_running_game_blocks_patch_and_uninstall(self):
        game_dir = os.path.join(self.tmp, "ActiveGame")
        os.makedirs(os.path.join(game_dir, "ActiveGame_Data", "Managed"))
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(_fake_pe_x64())
        with open(os.path.join(game_dir, "ActiveGame.exe"), "wb") as f:
            f.write(_fake_pe_x64())
        zh_json = os.path.join(self.tmp, "ActiveGame.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Hello": "你好"}, f, ensure_ascii=False)

        with mock.patch.object(patcher, "find_running_game_exes", return_value=["ActiveGame.exe"]):
            with self.assertRaises(RuntimeError) as c1:
                patcher.install_patch_to_game(zh_json, game_dir, install_unity_runtime=False)
            self.assertIn("正在运行", str(c1.exception))
            with self.assertRaises(RuntimeError) as c2:
                patcher.uninstall_patch_from_game(game_dir)
            self.assertIn("正在运行", str(c2.exception))

    def test_unity_uninstall_bat_covers_full_manifest_and_safe_rd(self):
        game_dir = os.path.join(self.tmp, "FullBatUnity")
        os.makedirs(os.path.join(game_dir, "FullBatUnity_Data", "Managed"))
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(_fake_pe_x64())
        cache_dir = os.path.join(self.tmp, "rt_cache")
        os.makedirs(cache_dir)

        def _mkzip(name, entries):
            import hashlib
            p = os.path.join(cache_dir, name)
            with zipfile.ZipFile(p, "w") as zf:
                for k, v in entries.items():
                    zf.writestr(k, v)
            with open(p, "rb") as rf:
                return hashlib.sha256(rf.read()).hexdigest().lower()

        b_sha = _mkzip("BepInEx_win_x64_5.4.23.6.zip", {"winhttp.dll": b"W", "BepInEx/core/BepInEx.dll": b"B"})
        x_sha = _mkzip(
            "XUnity.AutoTranslator-BepInEx-5.6.4.zip",
            {"BepInEx/plugins/XUnity.AutoTranslator/Plugin.dll": b"X"},
        )
        zh_json = os.path.join(self.tmp, "FullBatUnity.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Start": "开始"}, f, ensure_ascii=False)

        fake_cat = {
            **unity_runtime.UNITY_RUNTIME_CATALOG,
            "bepinex_mono_x64": {**unity_runtime.UNITY_RUNTIME_CATALOG["bepinex_mono_x64"], "sha256": b_sha},
            "xunity_mono": {**unity_runtime.UNITY_RUNTIME_CATALOG["xunity_mono"], "sha256": x_sha},
        }
        with mock.patch.dict(unity_runtime.UNITY_RUNTIME_CATALOG, fake_cat, clear=True):
            patcher.install_patch_to_game(zh_json, game_dir, install_unity_runtime=True, unity_cache_dir=cache_dir)

        with open(os.path.join(game_dir, "uninstall_zh_patch.bat"), "r", encoding="ascii") as bf:
            bat_txt = bf.read()
        self.assertIn("winhttp.dll", bat_txt)
        self.assertIn("BepInEx\\core\\BepInEx.dll", bat_txt)
        self.assertIn("zh_patch_manifest.json", bat_txt)
        self.assertIn("rd /q ", bat_txt)
        self.assertNotIn("rd /s", bat_txt.lower())

    def test_deploy_location_safety_checks(self):
        # 正常独立空子目录 -> 通过无警告
        safe_dir = os.path.join(self.tmp, "MyTranslatorBase")
        os.makedirs(safe_dir)
        ok, msg = deployer.check_deploy_location_safety(safe_dir)
        self.assertTrue(ok)
        self.assertEqual(msg, "")

        # 桌面 / 下载根目录 -> 可写但给软提醒
        desk_dir = os.path.join(self.tmp, "Desktop")
        os.makedirs(desk_dir)
        ok2, msg2 = deployer.check_deploy_location_safety(desk_dir)
        self.assertTrue(ok2)
        self.assertIn("独立空文件夹", msg2)

    def test_unity_animator_camera_noise_and_no_duplicate_close_button(self):
        self.assertFalse(unity_extractor.is_unity_translatable_text("Base Layer.walk_cycle_vmd"))
        self.assertFalse(unity_extractor.is_unity_translatable_text("エンディングACamera"))
        self.assertFalse(unity_extractor.is_unity_translatable_text("Shader not found ({0})"))
        self.assertTrue(unity_extractor.is_unity_translatable_text("鋭い針の山に体を貫かれて即死。"))

        with open(os.path.join(ROOT, "30_src", "gui.py"), "r", encoding="utf-8") as f:
            src = f.read()
        start = src.index("def _open_manage_base_dialog")
        end = src.index("def _browse_game_dir", start)
        dialog_src = src[start:end]
        self.assertEqual(dialog_src.count('text="关闭"'), 1)

    def test_legacy_unity_2017_safe_config_and_ja_short_en_ui_labels(self):
        # 1) Unity 2017 Mono 无 TMP 游戏：禁用 ForceUIResizing/TMP、开启 TextGetterCompatibilityMode、预创建 _AutoGeneratedTranslations.txt、设置 HideManagerGameObject=true
        g = os.path.join(self.tmp, "Legacy2017Game")
        dd = os.path.join(g, "Legacy2017Game_Data")
        os.makedirs(os.path.join(dd, "Managed"))
        with open(os.path.join(g, "UnityPlayer.dll"), "wb") as f:
            f.write(_fake_pe_x64())
        with open(os.path.join(dd, "globalgamemanagers"), "wb") as f:
            f.write(b"\x00" * 24 + b"2017.2.0f3\x00")
        zh_json = os.path.join(self.tmp, "Legacy2017Game.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"普通": "正常", "タイトルに戻る": "返回标题"}, f, ensure_ascii=False)

        prof = unity_runtime.inspect_unity_game(g)
        self.assertFalse(prof.has_tmp)
        self.assertEqual(prof.unity_major, 2017)

        patcher.install_patch_to_game(zh_json, g, install_unity_runtime=False)
        ini_p = os.path.join(g, "BepInEx", "config", "AutoTranslatorConfig.ini")
        with open(ini_p, "r", encoding="utf-8") as f:
            ini = f.read()
        self.assertIn("ForceUIResizing=False", ini)
        self.assertIn("EnableUIResizing=False", ini)
        self.assertIn("TextGetterCompatibilityMode=True", ini)
        self.assertIn("ReloadTranslationsOnFileChange=False", ini)
        self.assertIn("EnableTextMeshPro=False", ini)
        self.assertIn("FallbackFontTextMeshPro=\n", ini)

        bep_cfg = os.path.join(g, "BepInEx", "config", "BepInEx.cfg")
        self.assertTrue(os.path.isfile(bep_cfg))
        with open(bep_cfg, "r", encoding="utf-8") as f:
            self.assertIn("HideManagerGameObject = true", f.read())

        autogen = os.path.join(g, "BepInEx", "Translation", "zh", "Text", "_AutoGeneratedTranslations.txt")
        self.assertTrue(os.path.isfile(autogen))

        patcher.uninstall_patch_from_game(g)
        self.assertFalse(os.path.isfile(autogen))
        self.assertFalse(os.path.isfile(bep_cfg))

        # 2) 日文主语种游戏保留短英文 UI 菜单，同时继续跳过完整英文长句与引擎调试串
        from gt_core import detector
        keys = [
            "これはテストの文章です。",
            "おはよう、元気？",
            "宝箱を開けますか？",
            "Options",
            "Music Volume",
            "Stage Select",
            "Thank you for Playing",
            "Back",
            "Raymarcher Adaptive PrePass",
            "Welcome to the village, hero.",
        ]
        res = detector.scan_entries(keys, forced_lang="auto", skip_secondary=True)
        self.assertEqual(res.primary_lang, "ja")
        kept = [keys[i] for i in res.to_translate_indices]
        for ui_lbl in ("Options", "Music Volume", "Stage Select", "Thank you for Playing", "Back"):
            self.assertIn(ui_lbl, kept)
        self.assertNotIn("Welcome to the village, hero.", kept)
        self.assertNotIn("Raymarcher Adaptive PrePass", kept)

    def test_redos_patterns_run_in_linear_time(self):
        import time
        from gt_core import detector

        t0 = time.perf_counter()
        self.assertIsNone(detector.PY_FRAG_RE.search("Aa" + "B" * 60 + "!"))
        self.assertLess(time.perf_counter() - t0, 0.1)
        self.assertIsNotNone(detector.PY_FRAG_RE.search("SetField("))

        t1 = time.perf_counter()
        self.assertIsNone(unity_extractor._CODE_LOG_NOISE_RE.search("Aa" + "B" * 60 + "!"))
        self.assertLess(time.perf_counter() - t1, 0.1)
        self.assertIsNotNone(unity_extractor._CODE_LOG_NOISE_RE.search("AudioManager: hi"))

    def test_bounded_zlib_decompression_rejects_bomb(self):
        import zlib
        from gt_core import rpgm_save_editor

        bomb = zlib.compress(b"A" * (1024 * 256), level=9)
        self.assertLess(len(bomb), 2048)

        with self.assertRaises(ValueError):
            extractor._safe_zlib_decompress(bomb, max_bytes=4096)
        with self.assertRaises(ValueError):
            rpgm_save_editor._safe_zlib_decompress(bomb, max_bytes=4096)

        small = zlib.compress(b'{"gold": 100}')
        self.assertEqual(extractor._safe_zlib_decompress(small, max_bytes=4096), b'{"gold": 100}')
        self.assertEqual(rpgm_save_editor._safe_zlib_decompress(small, max_bytes=4096), b'{"gold": 100}')

    def test_zip_extract_rejects_symlink_traversal_and_size_bomb(self):
        import stat

        tmp = tempfile.mkdtemp(prefix="lgt_zip_sec_")
        try:
            sym_zip = os.path.join(tmp, "sym.zip")
            with zipfile.ZipFile(sym_zip, "w") as zf:
                zi = zipfile.ZipInfo("link.txt")
                zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(zi, b"target.txt")

            with self.assertRaises(ValueError):
                deployer.safe_extract_zip(sym_zip, os.path.join(tmp, "d1"))
            with self.assertRaises(RuntimeError):
                unity_runtime.safe_extract_zip_tracked(sym_zip, os.path.join(tmp, "d2"))
            with self.assertRaises(RuntimeError):
                unity_runtime._safe_extract_inspector_zip(sym_zip, os.path.join(tmp, "d3"))

            trav_zip = os.path.join(tmp, "trav.zip")
            with zipfile.ZipFile(trav_zip, "w") as zf:
                zf.writestr("../escape.dll", b"evil")
            with self.assertRaises(RuntimeError):
                unity_runtime._safe_extract_inspector_zip(trav_zip, os.path.join(tmp, "d4"))

            bomb_zip = os.path.join(tmp, "bomb.zip")
            with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("big.bin", b"X" * 16384)
            with self.assertRaises(ValueError):
                deployer.safe_extract_zip(bomb_zip, os.path.join(tmp, "d5"), max_total_bytes=1024)
            self.assertFalse(os.path.exists(os.path.join(tmp, "d5", "big.bin")))
            with self.assertRaises(RuntimeError):
                unity_runtime.safe_extract_zip_tracked(bomb_zip, os.path.join(tmp, "d6"), max_total_bytes=1024)
            self.assertFalse(os.path.exists(os.path.join(tmp, "d6", "big.bin")))
            with self.assertRaises(RuntimeError):
                unity_runtime._safe_extract_inspector_zip(bomb_zip, os.path.join(tmp, "d7"), max_total_bytes=1024)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
