# -*- coding: utf-8 -*-
"""Unity 运行时自动识别、BepInEx+XUnity 无损安装/保留原有 Mod/清单卸载与全引擎黑体锚定单元测试。"""
from __future__ import annotations

import hashlib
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

from gt_core import patcher, unity_runtime


def _make_fake_pe(machine: int) -> bytes:
    buf = bytearray(0x100)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    buf[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x84, machine)
    return bytes(buf)


def _make_zip(path: str, entries: dict[str, bytes]) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, data in entries.items():
            zf.writestr(rel, data)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest().lower()


class TestUnityRuntimeAndHeitiFonts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_unity_rt_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_global_heiti_font_anchoring(self):
        # 1) Ren'Py 系统候选字体首位锚定黑体 simhei.ttf
        self.assertTrue(patcher.SYSTEM_FONT_CANDIDATES[0].lower().endswith("simhei.ttf"))
        # 2) NW.js / RPGM MV&MZ / HTML5 字体栈首位锚定 SimHei
        self.assertIn('"SimHei", "Heiti SC"', patcher.NWJS_PATCH_JS)
        # 3) RGSS (RPGM XP/VX/Ace) 字体首位锚定 SimHei
        self.assertIn("Font.default_name = ['SimHei'", patcher.RGSS_PATCH_RB)
        # 4) Unity XUnity 默认离线配置 UGUI & TMP 双锚定 SimHei
        ini = unity_runtime.build_offline_xunity_ini(from_lang="ja")
        self.assertIn("Endpoint=\n", ini)
        self.assertIn("FromLanguage=ja\n", ini)
        self.assertIn("OverrideFont=SimHei\n", ini)
        self.assertIn("FallbackFontTextMeshPro=SimHei\n", ini)

    def test_inspect_unity_game_mono_and_il2cpp_and_versions(self):
        # IL2CPP x64 Unity 6000.0.50f1
        g1 = os.path.join(self.tmp, "GameIL2CPP")
        d1 = os.path.join(g1, "GameIL2CPP_Data", "il2cpp_data")
        os.makedirs(d1)
        with open(os.path.join(g1, "UnityPlayer.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(g1, "GameAssembly.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(g1, "GameIL2CPP_Data", "globalgamemanagers"), "wb") as f:
            f.write(b"\x00" * 32 + b"6000.0.50f1\x00")

        p1 = unity_runtime.inspect_unity_game(g1)
        self.assertEqual(p1.backend, "il2cpp")
        self.assertEqual(p1.arch, "x64")
        self.assertEqual(p1.unity_version, "6000.0.50f1")
        self.assertEqual(p1.unity_major, 6000)
        self.assertTrue(p1.is_full_game_dir)

        # Mono x86 Unity 2022.3.18f1
        g2 = os.path.join(self.tmp, "GameMono32")
        os.makedirs(os.path.join(g2, "GameMono32_Data", "Managed"))
        with open(os.path.join(g2, "GameMono32.exe"), "wb") as f:
            f.write(_make_fake_pe(0x014C))
        with open(os.path.join(g2, "GameMono32_Data", "data.unity3d"), "wb") as f:
            f.write(b"UnityFS\x00\x00\x00\x00\x085.x.x\x002022.3.18f1\x00")

        p2 = unity_runtime.inspect_unity_game(g2)
        self.assertEqual(p2.backend, "mono")
        self.assertEqual(p2.arch, "x86")
        self.assertEqual(p2.unity_version, "2022.3.18f1")
        self.assertEqual(p2.unity_major, 2022)

    def test_unity_full_install_with_cached_zips_tmp_bundle_and_lossless_uninstall(self):
        game_dir = os.path.join(self.tmp, "DemoUnity6")
        data_dir = os.path.join(game_dir, "DemoUnity6_Data", "il2cpp_data")
        os.makedirs(data_dir)
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(game_dir, "GameAssembly.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(game_dir, "DemoUnity6_Data", "globalgamemanagers"), "wb") as f:
            f.write(b"\x00" * 24 + b"6000.0.50f1\x00")

        # 预先放一个模拟玩家自己的 Mod 文件，验证卸载绝对不会误删它
        user_mod_dir = os.path.join(game_dir, "BepInEx", "plugins", "UserCustomMod")
        os.makedirs(user_mod_dir)
        user_mod_file = os.path.join(user_mod_dir, "MyMod.dll")
        with open(user_mod_file, "wb") as f:
            f.write(b"USER_MOD")

        # 构造模拟缓存 ZIP（BepInEx IL2CPP x64 + XUnity IL2CPP）和匹配 Unity 6000 的黑体 TMP 资源包
        cache_dir = os.path.join(self.tmp, "rt_cache")
        fonts_dir = os.path.join(self.tmp, "fonts")
        os.makedirs(os.path.join(fonts_dir, "tmp_heiti"))
        # 放两个版本包：2022 和 6000，验证精准匹配 6000！
        with open(os.path.join(fonts_dir, "tmp_heiti", "simhei_sdf_u2022"), "wb") as f:
            f.write(b"UnityFS\x00fake2022")
        with open(os.path.join(fonts_dir, "tmp_heiti", "simhei_sdf_u6000"), "wb") as f:
            f.write(b"UnityFS\x00fake6000")

        bep_zip = os.path.join(cache_dir, "BepInEx-Unity.IL2CPP-win-x64-6.0.0-be.794.zip")
        bep_sha = _make_zip(bep_zip, {
            "winhttp.dll": b"MZ_DOORSTOP",
            "doorstop_config.ini": b"[General]\nenabled=true\n",
            "BepInEx/core/BepInEx.Core.dll": b"CORE",
            "dotnet/hostfxr.dll": b"DOTNET",
        })
        xun_zip = os.path.join(cache_dir, "XUnity.AutoTranslator-BepInEx-IL2CPP-5.6.4.zip")
        xun_sha = _make_zip(xun_zip, {
            "BepInEx/core/XUnity.Common.dll": b"COMMON",
            "BepInEx/plugins/XUnity.AutoTranslator/XUnity.AutoTranslator.Plugin.BepInEx-IL2CPP.dll": b"XUN",
        })

        zh_json = os.path.join(self.tmp, "demo.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Start Adventure": "开始冒险", "Open the gate.": "打开大门。"}, f, ensure_ascii=False)

        fake_catalog = {
            **unity_runtime.UNITY_RUNTIME_CATALOG,
            "bepinex_il2cpp_x64": {
                **unity_runtime.UNITY_RUNTIME_CATALOG["bepinex_il2cpp_x64"],
                "sha256": bep_sha,
            },
            "xunity_il2cpp": {
                **unity_runtime.UNITY_RUNTIME_CATALOG["xunity_il2cpp"],
                "sha256": xun_sha,
            },
        }
        with mock.patch.dict(unity_runtime.UNITY_RUNTIME_CATALOG, fake_catalog, clear=True):
            eng, msg = patcher.install_patch_to_game(
                zh_json,
                game_dir,
                install_unity_runtime=True,
                unity_cache_dir=cache_dir,
                unity_fonts_dir=fonts_dir,
            )

        self.assertEqual(eng, "unity")
        self.assertIn("simhei_sdf_u6000", msg)
        self.assertTrue(os.path.isfile(os.path.join(game_dir, "winhttp.dll")))
        self.assertTrue(os.path.isfile(os.path.join(game_dir, "simhei_sdf_u6000")))
        self.assertFalse(os.path.isfile(os.path.join(game_dir, "simhei_sdf_u2022")))
        self.assertTrue(os.path.isfile(os.path.join(game_dir, "BepInEx", "Translation", "zh", "Text", "_LocalGameTranslator.txt")))

        ini_path = os.path.join(game_dir, "BepInEx", "config", "AutoTranslatorConfig.ini")
        with open(ini_path, "r", encoding="utf-8") as f:
            ini_txt = f.read()
        self.assertIn("Endpoint=\n", ini_txt)
        self.assertIn("OverrideFont=SimHei\n", ini_txt)
        self.assertIn("FallbackFontTextMeshPro=simhei_sdf_u6000\n", ini_txt)

        # 卸载：必须删掉所有本工具新增文件（含 winhttp.dll / dotnet / XUnity / TMP 包），且绝对保留玩家原有的 UserCustomMod！
        u_eng, _ = patcher.uninstall_patch_from_game(game_dir)
        self.assertEqual(u_eng, "unity")
        self.assertFalse(os.path.isfile(os.path.join(game_dir, "winhttp.dll")))
        self.assertFalse(os.path.isfile(os.path.join(game_dir, "simhei_sdf_u6000")))
        self.assertFalse(os.path.exists(os.path.join(game_dir, "dotnet")))
        self.assertFalse(os.path.isfile(ini_path))
        self.assertTrue(os.path.isfile(user_mod_file))

    def test_existing_bepinex_and_ini_preserved_and_restored_on_uninstall(self):
        game_dir = os.path.join(self.tmp, "ExistingModUnity")
        os.makedirs(os.path.join(game_dir, "ExistingModUnity_Data", "Managed"))
        with open(os.path.join(game_dir, "ExistingModUnity_Data", "Managed", "Unity.TextMeshPro.dll"), "wb") as f:
            f.write(b"TMP")
        os.makedirs(os.path.join(game_dir, "BepInEx", "core"))
        os.makedirs(os.path.join(game_dir, "BepInEx", "plugins", "XUnity.AutoTranslator"))
        os.makedirs(os.path.join(game_dir, "BepInEx", "config"))
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(game_dir, "winhttp.dll"), "wb") as f:
            f.write(b"ORIGINAL_USER_WINHTTP")

        ini_path = os.path.join(game_dir, "BepInEx", "config", "AutoTranslatorConfig.ini")
        orig_ini = "[Service]\nEndpoint=GoogleTranslateV2\n\n[CustomUserSection]\nKeepMe=Yes\n"
        with open(ini_path, "w", encoding="utf-8") as f:
            f.write(orig_ini)

        zh_json = os.path.join(self.tmp, "demo2.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"こんにちは": "你好"}, f, ensure_ascii=False)

        eng, _ = patcher.install_patch_to_game(zh_json, game_dir, install_unity_runtime=True)
        self.assertEqual(eng, "unity")

        # 原有 winhttp.dll 不被覆盖
        with open(os.path.join(game_dir, "winhttp.dll"), "rb") as f:
            self.assertEqual(f.read(), b"ORIGINAL_USER_WINHTTP")

        # 原有 AutoTranslatorConfig.ini 保留自定义节，同时合并了离线黑体配置
        with open(ini_path, "r", encoding="utf-8") as f:
            merged_ini = f.read()
        self.assertIn("KeepMe=Yes", merged_ini)
        self.assertIn("Endpoint=\n", merged_ini)
        self.assertIn("OverrideFont=SimHei", merged_ini)
        self.assertIn("FallbackFontTextMeshPro=SimHei", merged_ini)
        self.assertIn("FromLanguage=ja", merged_ini)

        # 卸载：还原原版 AutoTranslatorConfig.ini，且不删玩家原有 winhttp.dll
        patcher.uninstall_patch_from_game(game_dir)
        with open(ini_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), orig_ini)
        self.assertTrue(os.path.isfile(os.path.join(game_dir, "winhttp.dll")))

    def test_xunity_dict_rich_text_regex_splitters_and_ini_recursion(self):
        ini = unity_runtime.build_offline_xunity_ini(from_lang="en")
        self.assertIn("MaxTextParserRecursion=40", ini)
        self.assertIn("CacheRegexLookups=True", ini)
        self.assertIn("CacheRegexPatternResults=True", ini)

        src = {
            "<color=yellow>Recommended for beginners</color>": "<color=yellow>推荐新手使用</color>",
            "Title Line\nSecond Line": "标题行\n第二行",
            "First sentence. \nSecond sentence.": "第一句话。\n第二句话。",
            "Highest score: ": "最高得分：",
            "Energy: 3/5\n+30%": "能量值：3/5\n+30%的能量值",
            "4": "4.",
            "Selected: <color=yellow>": "已选择：<color=yellow>",
            'r:"^OldRule:\\s*([^\\n]+)$"': 'r:“旧规则：$1”',
        }
        # 添加超过 600 条长冒号句子，验证短冒号标签优先保留且上限提升至 1500
        for i in range(650):
            src[f"Alpha Beta Gamma Delta_{i}:"] = f"长句标签_{i}："
        src["Stat:"] = "属性："
        txt = patcher.format_xunity_dict(src)

        self.assertNotIn("OldRule", txt)
        self.assertIn("Recommended for beginners=推荐新手使用", txt)
        self.assertIn("Title Line=标题行", txt)
        self.assertIn("Second Line=第二行", txt)
        self.assertIn("First sentence. Second sentence.=第一句话。第二句话。", txt)
        self.assertIn("First sentence.  Second sentence.=第一句话。第二句话。", txt)
        self.assertNotIn("\n+30%=", txt)
        self.assertNotIn("\n4=4.", txt)
        self.assertIn(r'sr:"^Highest score:\s*([^\n]+)$"=最高得分：$1', txt)
        self.assertIn(r'sr:"^Selected:\s*([^\n]+)$"=已选择：$1', txt)
        self.assertIn(r'sr:"^Stat:\s*([^\n]+)$"=属性：$1', txt)
        self.assertIn(r'sr:"^([^\n]+?)(<color=[^>\n]+>[\s\S]+?</color>)([\s\S]*)$"=$1$2$3', txt)
        self.assertIn(r'sr:"^(<color=[^>\n]+>[\s\S]+?</color>)([^\n]+)$"=$1$2', txt)
        self.assertIn(r'sr:"^([^\n]+)\n\n([\s\S]+)$"=$1\n\n$2', txt)
        self.assertIn(r'sr:"^([^\n]+)\n([\s\S]+)$"=$1\n$2', txt)
        self.assertIn(r'sr:"^([^\n]+?)(\{\{[A-Z]+\}\})([^\n]*)$"=$1$2$3', txt)
        self.assertIn(r'sr:"^(\{\{[A-Z]+\}\})([^\n]+)$"=$1$2', txt)
        self.assertIn(r'sr:"^([^\n]+?)(<b>[^<\n]+</b>)([^\n]*)$"=$1$2$3', txt)
        self.assertIn(r'sr:"^(<b>[^<\n]+</b>)([^\n]+)$"=$1$2', txt)
        self.assertIn(r'sr:"^\"([\s\S]+)\"$"="$1"', txt)
        self.assertIn(r'sr:"^([^\n.!?]+?)\s{2,}([^\n]+)$"=$1  $2', txt)
        self.assertIn(r'sr:"^([^\n]+?)\s+([x×]\d+)$"=$1 $2', txt)
        self.assertIn(r'sr:"^([^\n(]+?)\s*(\([+\-]?\d[\d.,%a-zA-Z\s]{0,12}\))$"=$1 $2', txt)
        self.assertIn(r'sr:"^([^\n(]+?)\(([A-Z][a-z]{1,16})\)$"=$1($2)', txt)
        self.assertIn(r'sr:"^\(([A-Z][a-z]{1,16})\)$"=($1)', txt)
        self.assertIn(r'sr:"^([A-Z][a-z]{2,18})\s+([A-Z][a-z]{2,18}(?:\s+[A-Z][a-z]{2,18}){0,3})$"=$1 $2', txt)

        # 验证所有 sr: 正则均合法且顺序/匹配符合预期
        import re as _re
        sr_lines = [ln for ln in txt.splitlines() if ln.startswith('sr:"')]
        self.assertGreater(len(sr_lines), 650)
        # 短标签 Stat: 必须排在 Alpha Beta Gamma Delta_* 之前
        self.assertLess(
            sr_lines.index(r'sr:"^Stat:\s*([^\n]+)$"=属性：$1'),
            next(i for i, l in enumerate(sr_lines) if "Alpha Beta Gamma Delta_" in l),
        )
        for ln in sr_lines:
            m_pat = _re.match(r'^sr:"((?:\\.|[^"])*)"=', ln)
            self.assertIsNotNone(m_pat, f"Bad sr line: {ln}")
            pat = m_pat.group(1).replace('\\"', '"').replace("\\=", "=")
            _re.compile(pat)

        # 精确验证关键规则行为
        col_re = _re.compile(r'^([^\n.!?]+?)\s{2,}([^\n]+)$')
        self.assertIsNone(col_re.match("First sentence.  Second sentence"))
        self.assertIsNotNone(col_re.match("Strength: 4   Magic: 0"))

        cost_re = _re.compile(r'^([^\n(]+?)\s*(\([+\-]?\d[\d.,%a-zA-Z\s]{0,12}\))$')
        self.assertEqual(cost_re.match("Learn skill (20 sta)").groups(), ("Learn skill", "(20 sta)"))
        self.assertEqual(cost_re.match("Ritual (+0)").groups(), ("Ritual", "(+0)"))

        qty_re = _re.compile(r'^([^\n]+?)\s+([x×]\d+)$')
        self.assertEqual(qty_re.match("HealthPotion x3").groups(), ("HealthPotion", "x3"))

        trait_re = _re.compile(r'^([A-Z][a-z]{2,18})\s+([A-Z][a-z]{2,18}(?:\s+[A-Z][a-z]{2,18}){0,3})$')
        self.assertEqual(trait_re.match("Agile Brave").groups(), ("Agile", "Brave"))
        self.assertEqual(trait_re.match("Agile Brave Loyal").groups(), ("Agile", "Brave Loyal"))
        self.assertIsNone(trait_re.match("Hello world"))

    def test_safe_extract_zip_blocks_zip_slip(self):
        bad_zip = os.path.join(self.tmp, "evil.zip")
        _make_zip(bad_zip, {"../escaped.dll": b"BAD"})
        with self.assertRaises(RuntimeError):
            unity_runtime.safe_extract_zip_tracked(bad_zip, os.path.join(self.tmp, "target"))

    def test_unity_demosaic_mono_hot_switch_and_manifest_uninstall(self):
        game_dir = os.path.join(self.tmp, "DemoMonoDemosaic")
        os.makedirs(os.path.join(game_dir, "DemoMonoDemosaic_Data", "Managed"))
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        # 模拟已有用户自定义 Mod，验证切换和卸载绝不误删
        user_mod = os.path.join(game_dir, "BepInEx", "plugins", "KeepUserMod.dll")
        os.makedirs(os.path.dirname(user_mod), exist_ok=True)
        with open(user_mod, "wb") as f:
            f.write(b"USER_MOD")

        cache_dir = os.path.join(self.tmp, "dm_cache")
        bep_sha = _make_zip(
            os.path.join(cache_dir, "BepInEx_win_x64_5.4.23.6.zip"),
            {"winhttp.dll": b"WINHTTP", "BepInEx/core/BepInEx.dll": b"BEP"},
        )
        dm_sha = _make_zip(
            os.path.join(cache_dir, "UniversalUnityDemosaics_BepInEx5_v1.7.zip"),
            {
                "DumbRendererDemosaic.dll": b"DUMB",
                "CombinedMeshDemosaic.dll": b"COMB",
                "MaterialReplaceDemosaic.dll": b"MAT",
                "README.md": b"readme",
            },
        )
        fake_catalog = {
            **unity_runtime.UNITY_RUNTIME_CATALOG,
            "bepinex_mono_x64": {**unity_runtime.UNITY_RUNTIME_CATALOG["bepinex_mono_x64"], "sha256": bep_sha},
            "demosaic_mono": {**unity_runtime.UNITY_RUNTIME_CATALOG["demosaic_mono"], "sha256": dm_sha},
        }
        with mock.patch.dict(unity_runtime.UNITY_RUNTIME_CATALOG, fake_catalog, clear=True):
            # 1. 安装通用首选模式（自动补齐 BepInEx）
            msg1 = patcher.apply_unity_demosaic_to_game(game_dir, mode="dumb_renderer", unity_cache_dir=cache_dir)
            self.assertIn("DumbRendererDemosaic.dll", msg1)
            self.assertEqual(unity_runtime.detect_installed_demosaic_dlls(game_dir), ["DumbRendererDemosaic.dll"])
            self.assertTrue(os.path.isfile(os.path.join(game_dir, "winhttp.dll")))

            # 2. 热切换至 Live2D MaterialReplace（必须自动清理旧的 DumbRendererDemosaic.dll）
            msg2 = patcher.apply_unity_demosaic_to_game(game_dir, mode="material_replace", unity_cache_dir=cache_dir)
            self.assertIn("MaterialReplaceDemosaic.dll", msg2)
            self.assertEqual(unity_runtime.detect_installed_demosaic_dlls(game_dir), ["MaterialReplaceDemosaic.dll"])
            self.assertFalse(os.path.isfile(os.path.join(game_dir, "BepInEx", "plugins", "DumbRendererDemosaic.dll")))

            # 3. 切换至组合模式（同时部署两个兼容 DLL）
            patcher.apply_unity_demosaic_to_game(game_dir, mode="dumb_and_combined", unity_cache_dir=cache_dir)
            self.assertEqual(
                set(unity_runtime.detect_installed_demosaic_dlls(game_dir)),
                {"DumbRendererDemosaic.dll", "CombinedMeshDemosaic.dll"},
            )

            # 4. 整套卸载补丁：删除 BepInEx 与去码 DLL，保留用户原有 Mod
            patcher.uninstall_patch_from_game(game_dir)
            self.assertEqual(unity_runtime.detect_installed_demosaic_dlls(game_dir), [])
            self.assertFalse(os.path.isfile(os.path.join(game_dir, "winhttp.dll")))
            self.assertTrue(os.path.isfile(user_mod))

    def test_unity_demosaic_il2cpp_auto_selects_net6_dll(self):
        game_dir = os.path.join(self.tmp, "DemoIl2CppDemosaic")
        os.makedirs(os.path.join(game_dir, "DemoIl2CppDemosaic_Data", "il2cpp_data"))
        os.makedirs(os.path.join(game_dir, "BepInEx", "core"))
        with open(os.path.join(game_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(game_dir, "GameAssembly.dll"), "wb") as f:
            f.write(_make_fake_pe(0x8664))
        with open(os.path.join(game_dir, "winhttp.dll"), "wb") as f:
            f.write(b"EXISTING_BEP")

        cache_dir = os.path.join(self.tmp, "dm_cache_il2cpp")
        dm_sha = _make_zip(
            os.path.join(cache_dir, "UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v1.7.zip"),
            {"DumbRendererDemosaic_Il2Cpp_net6.dll": b"IL2CPP_DM"},
        )
        fake_catalog = {
            **unity_runtime.UNITY_RUNTIME_CATALOG,
            "demosaic_il2cpp": {**unity_runtime.UNITY_RUNTIME_CATALOG["demosaic_il2cpp"], "sha256": dm_sha},
        }
        with mock.patch.dict(unity_runtime.UNITY_RUNTIME_CATALOG, fake_catalog, clear=True):
            msg = patcher.apply_unity_demosaic_to_game(game_dir, mode="material_replace", unity_cache_dir=cache_dir)
            self.assertIn("DumbRendererDemosaic_Il2Cpp_net6.dll", msg)
            self.assertEqual(
                unity_runtime.detect_installed_demosaic_dlls(game_dir),
                ["DumbRendererDemosaic_Il2Cpp_net6.dll"],
            )
            # 切回 none 移除去码插件
            patcher.apply_unity_demosaic_to_game(game_dir, mode="none", unity_cache_dir=cache_dir)
            self.assertEqual(unity_runtime.detect_installed_demosaic_dlls(game_dir), [])


if __name__ == "__main__":
    unittest.main()
