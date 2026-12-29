# -*- coding: utf-8 -*-
"""第一梯队 Windows HTML5 游戏转 APK（实验性）单元测试。"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import py_compile
import shutil
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

apk_patcher = importlib.import_module("30_src.apk_patcher")
build_exe = importlib.import_module("build_exe")
turbo_mod = importlib.import_module("30_src.turbo_dl")
win_to_apk = importlib.import_module("30_src.win_to_apk")


def _mock_shell_http(handler):
    client = httpx.Client
    return patch.object(httpx, "Client", side_effect=lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs
    ))


def _build_synthetic_axml(strings: list[str], utf8: bool = True, tail: bytes = b"\x02\x01\x10\x00\x24\x00\x00\x00") -> bytes:
    flags = 0x0100 if utf8 else 0
    offsets: list[int] = []
    str_buf = bytearray()
    for s in strings:
        offsets.append(len(str_buf))
        if utf8:
            raw = s.encode("utf-8")
            u16_len = len(s.encode("utf-16-le")) // 2
            str_buf.extend(win_to_apk._encode_utf8_len(u16_len))
            str_buf.extend(win_to_apk._encode_utf8_len(len(raw)))
            str_buf.extend(raw)
            str_buf.append(0)
        else:
            raw = s.encode("utf-16-le")
            str_buf.extend(win_to_apk._encode_utf16_len(len(raw) // 2))
            str_buf.extend(raw)
            str_buf.extend(b"\x00\x00")
    pad = (-len(str_buf)) % 4
    if pad:
        str_buf.extend(b"\x00" * pad)

    str_start = 28 + len(offsets) * 4
    pool_sz = str_start + len(str_buf)
    total_sz = 8 + pool_sz + len(tail)
    out = bytearray()
    out.extend(struct.pack("<HHI", 0x0003, 8, total_sz))
    out.extend(struct.pack("<HHIIIIII", 0x0001, 28, pool_sz, len(strings), 0, flags, str_start, 0))
    for off in offsets:
        out.extend(struct.pack("<I", off))
    out.extend(str_buf)
    out.extend(tail)
    return bytes(out)


def _make_fake_shell_apk(path: str, utf8: bool = True, version: str = "1.3.0", code: int | None = None) -> None:
    if code is None:
        code = {"1.0.0": 1, "1.1.0": 2, "1.2.0": 3, "1.3.0": 4}[version]
    root = struct.pack("<HHIIIIIHHHHHH", 0x102, 16, 96, 1, 0xffffffff, 0xffffffff, 0, 20, 20, 3, 0, 0, 0)
    root += struct.pack("<IIIHBBI", 0xffffffff, 1, 2, 8, 0, 3, 2)
    root += struct.pack("<IIIHBBI", 8, 6, 5, 8, 0, 3, 5)
    root += struct.pack("<IIIHBBI", 8, 7, 0xffffffff, 8, 0, 16, code)
    axml = _build_synthetic_axml(
        [
            "manifest",
            "package",
            win_to_apk.TEMPLATE_PACKAGE_NAME,
            win_to_apk.TEMPLATE_APP_LABEL,
            "com.lgt.shell.template.MainActivity",
            version, "versionName", "versionCode", "http://schemas.android.com/apk/res/android",
            "9.9.9",  # unrelated string must never override the manifest version
        ],
        utf8=utf8, tail=root,
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("AndroidManifest.xml", axml)
        zf.writestr("classes.dex", b"dex\n035\x00" + b"\x00" * 64)
        zf.writestr("resources.arsc", b"\x02\x00\x0c\x00\x0c\x00\x00\x00\x00\x00\x00\x00")
        zf.writestr("res/mipmap-xxxhdpi/ic_launcher.png", b"\x89PNG\r\n\x1a\nOLD")


class TestWinToApk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_w2a_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_real_attributes_override_decoy(self):
        for utf8 in (True, False):
            shell = os.path.join(self.tmp, "legacy.apk")
            _make_fake_shell_apk(shell, utf8=utf8, version="1.1.0")
            self.assertTrue(win_to_apk.is_valid_shell_template(shell))
            self.assertFalse(win_to_apk.is_valid_shell_template(shell, (1, 2, 0)))
        with self.assertRaises(ValueError):
            win_to_apk._shell_identity(_build_synthetic_axml(["9.9.9"]))
        _make_fake_shell_apk(shell, version="1.3.0", code=3)
        self.assertFalse(win_to_apk.is_valid_shell_template(shell))

    def test_candidate_fallback_and_js_suffix(self):
        base = Path(self.tmp)
        www = base / "www"
        www.mkdir()
        (www / "zh_patch.json").write_text("{bad")
        (base / "zh_patch.json").write_text('{"same":"same"}')
        js = base / "zh_patch_data.js"
        js.write_text('window.__ZH_PATCH_INLINE_DICT__={"A":"中}文","x":{"b":2}}; function f(){return {}}', encoding="utf-8-sig")
        candidates, errors = win_to_apk._scan_patches(str(base), str(www))
        self.assertEqual(candidates, [(str(js), 1)])
        self.assertEqual(len(errors), 2)
        self.assertEqual(win_to_apk._load_translation_dict_from_file(str(js)), {"A": "中}文"})

    def test_patch_before_engine_entry_and_idempotent(self):
        html = '<html><head></head><body><script src="js/main.js?v=1"></script></body></html>'
        for _ in range(2):
            html = win_to_apk.inject_android_shim_into_html(html, True)
        self.assertEqual(html.count("zh_patch_data.js"), 1)
        self.assertLess(html.index("zh_patch_data.js"), html.index("zh_patch_nwjs.js"))
        self.assertLess(html.index("zh_patch_nwjs.js"), html.index("js/main.js"))

    def test_invalid_auto_patch_does_not_silently_build(self):
        base = Path(self.tmp)
        (base / "index.html").write_text("<html></html>")
        (base / "package.json").write_text('{"main":"index.html"}')
        (base / "zh_patch.json").write_text("{bad")
        with patch.object(win_to_apk, "ensure_webview_shell_apk") as download:
            with self.assertRaisesRegex(ValueError, "不可用"):
                win_to_apk.build_apk_from_win_game(str(base))
            download.assert_not_called()

    def test_failure_preserves_output(self):
        base = Path(self.tmp)
        game = base / "game"
        game.mkdir()
        (game / "index.html").write_text("<html></html>")
        (game / "package.json").write_text('{"main":"index.html"}')
        shell, out = str(base / "shell.apk"), game / "old.apk"
        _make_fake_shell_apk(shell)
        out.write_bytes(b"keep")
        with patch.object(win_to_apk, "verify_apk_v2_signature", return_value=(False, "invalid")):
            with self.assertRaisesRegex(RuntimeError, "验签失败"):
                win_to_apk.build_apk_from_win_game(str(game), str(out), template_apk_path=shell,
                                                    keystore_dir=str(base / "keys"))
        self.assertEqual(out.read_bytes(), b"keep")
        self.assertEqual(list(game.glob("lgt_*.apk")), [])

    def test_large_media_is_mapped_and_preserved(self):
        base = Path(self.tmp)
        game = base / "media"
        game.mkdir()
        (game / "index.html").write_text("<html></html>")
        (game / "package.json").write_text('{"main":"index.html"}')
        with (game / "clip.mp4").open("wb") as fp:
            fp.seek(16 * 1024 * 1024)
            fp.write(b"END")
        shell, out = str(base / "shell.apk"), game / "output.apk"
        _make_fake_shell_apk(shell)
        with patch.object(win_to_apk.mmap, "mmap", wraps=win_to_apk.mmap.mmap) as mapped:
            win_to_apk.build_apk_from_win_game(str(game), str(out), template_apk_path=shell,
                                               keystore_dir=str(base / "keys"))
            self.assertTrue(mapped.called)
        with zipfile.ZipFile(out) as zf:
            self.assertIsNone(zf.testzip())
            self.assertEqual(zf.read("assets/www/clip.mp4")[-3:], b"END")
            self.assertFalse(any(n.endswith(".apk") for n in zf.namelist()))

    def test_only_metadata_is_not_a_translation(self):
        path = Path(self.tmp) / "test.json"
        path.write_text('{"MTool_Meta_DO_NOT_REMOVE":"metadata"," ":"text","X":"X"}')
        stats = {}
        self.assertFalse(win_to_apk._load_translation_dict_from_file(path, stats))
        self.assertEqual(stats, {"total": 3, "skipped": 3})

    def test_shell_version_and_controller_controls(self):
        java = Path(ROOT, "android_shell/src/com/lgt/shell/template/MainActivity.java").read_text(encoding="utf8")
        for token in ("ACTION_MOVE", "ACTION_CANCEL", "ACTION_POINTER_UP", "releaseAllKeys()",
                      "configureKeys()", "getPointerId", "isContentEditable", "pending.clear()"):
            self.assertIn(token, java)
        xml = ET.parse(os.path.join(ROOT, "android_shell", "AndroidManifest.xml")).getroot()
        version = xml.attrib["{http://schemas.android.com/apk/res/android}versionName"]
        self.assertEqual(tuple(map(int, version.split("."))), win_to_apk.MIN_SHELL_VERSION)

    def test_axml_patch_utf8_and_utf16_round_trip(self):
        tail = b"\x02\x01\x10\x00" + b"\xAA\xBB\xCC\xDD" * 5
        for utf8 in (True, False):
            orig = _build_synthetic_axml(
                [
                    "android",
                    win_to_apk.TEMPLATE_PACKAGE_NAME,
                    win_to_apk.TEMPLATE_APP_LABEL,
                    "com.lgt.shell.template.MainActivity",
                    "hello",
                ],
                utf8=utf8,
                tail=tail,
            )
            patched = win_to_apk.patch_axml_strings(
                orig,
                {
                    win_to_apk.TEMPLATE_PACKAGE_NAME: "com.lgt.g_deadbeef12",
                    win_to_apk.TEMPLATE_APP_LABEL: "测试冒险物语",
                },
            )
            # 顶层与字符串池长度必须一致且按 4 字节对齐
            xml_type, xml_hdr, xml_total = struct.unpack_from("<HHI", patched, 0)
            self.assertEqual((xml_type, xml_hdr, xml_total), (0x0003, 8, len(patched)))
            p_type, p_hdr, p_sz = struct.unpack_from("<HHI", patched, 8)
            self.assertEqual((p_type, p_hdr), (0x0001, 28))
            self.assertEqual(p_sz % 4, 0)
            self.assertTrue(patched.endswith(tail))

            strs = win_to_apk.read_axml_strings(patched)
            self.assertIn("com.lgt.g_deadbeef12", strs)
            self.assertIn("测试冒险物语", strs)
            # 必须保留完整类路径，避免改包名后找不到 Activity
            self.assertIn("com.lgt.shell.template.MainActivity", strs)
            self.assertNotIn(win_to_apk.TEMPLATE_PACKAGE_NAME, strs)

    def test_inspect_tier1_and_rejections(self):
        # 1) RPG Maker MV
        mv_dir = os.path.join(self.tmp, "DemoMV")
        os.makedirs(os.path.join(mv_dir, "www", "js"))
        os.makedirs(os.path.join(mv_dir, "www", "data"))
        os.makedirs(os.path.join(mv_dir, "www", "audio"))
        with open(os.path.join(mv_dir, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "www/index.html", "name": "DemoMV"}, f)
        with open(os.path.join(mv_dir, "www", "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head></head><body></body></html>")
        with open(os.path.join(mv_dir, "www", "js", "rpg_core.js"), "w", encoding="utf-8") as f:
            f.write("// mv")
        with open(os.path.join(mv_dir, "www", "data", "System.json"), "w", encoding="utf-8") as f:
            json.dump({"gameTitle": "Star Harbor"}, f)
        with open(os.path.join(mv_dir, "www", "audio", "bgm.ogg"), "wb") as f:
            f.write(b"OggS" + b"\x00" * 16)
        r_mv = win_to_apk.inspect_win_game_for_apk(mv_dir)
        self.assertTrue(r_mv.supported)
        self.assertEqual(r_mv.sub_engine, "rpgm_mv")
        self.assertEqual(r_mv.default_app_name, "Star Harbor")
        self.assertEqual(r_mv.ogg_count, 1)

        # 2) RPG Maker MZ
        mz_dir = os.path.join(self.tmp, "DemoMZ")
        os.makedirs(os.path.join(mz_dir, "js"))
        with open(os.path.join(mz_dir, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "index.html"}, f)
        with open(os.path.join(mz_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head></head><body></body></html>")
        with open(os.path.join(mz_dir, "js", "rmmz_core.js"), "w", encoding="utf-8") as f:
            f.write("// mz")
        r_mz = win_to_apk.inspect_win_game_for_apk(mz_dir)
        self.assertTrue(r_mz.supported)
        self.assertEqual(r_mz.sub_engine, "rpgm_mz")

        # 3) TyranoBuilder
        ty_dir = os.path.join(self.tmp, "DemoTyrano")
        os.makedirs(os.path.join(ty_dir, "tyrano"))
        with open(os.path.join(ty_dir, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "index.html"}, f)
        with open(os.path.join(ty_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head></head><body></body></html>")
        r_ty = win_to_apk.inspect_win_game_for_apk(ty_dir)
        self.assertTrue(r_ty.supported)
        self.assertEqual(r_ty.sub_engine, "tyrano")

        # 4) Standalone Twine HTML
        tw_dir = os.path.join(self.tmp, "DemoTwine")
        os.makedirs(tw_dir)
        with open(os.path.join(tw_dir, "story.html"), "w", encoding="utf-8") as f:
            f.write("<html><body><tw-storydata name='T'></tw-storydata></body></html>")
        r_tw = win_to_apk.inspect_win_game_for_apk(tw_dir)
        self.assertTrue(r_tw.supported)
        self.assertEqual(r_tw.sub_engine, "twine")

        # 5) Ren'Py -> unsupported, must recommend uploading official Android APK for injection
        rp_dir = os.path.join(self.tmp, "DemoRenpy")
        os.makedirs(os.path.join(rp_dir, "game"))
        os.makedirs(os.path.join(rp_dir, "renpy"))
        with open(os.path.join(rp_dir, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write("label start:\n    'hi'\n")
        r_rp = win_to_apk.inspect_win_game_for_apk(rp_dir)
        self.assertFalse(r_rp.supported)
        self.assertIn("注入到 APK", r_rp.summary)
        self.assertIn("官方安卓 APK", r_rp.summary)

        # 6) Unity -> unsupported
        un_dir = os.path.join(self.tmp, "DemoUnity")
        os.makedirs(os.path.join(un_dir, "DemoUnity_Data", "Managed"))
        with open(os.path.join(un_dir, "UnityPlayer.dll"), "wb") as f:
            f.write(b"MZ")
        r_un = win_to_apk.inspect_win_game_for_apk(un_dir)
        self.assertFalse(r_un.supported)
        self.assertEqual(r_un.engine, "unity")

    def test_end_to_end_build_apk_from_win_mv_game(self):
        game_dir = os.path.join(self.tmp, "SampleMV")
        os.makedirs(os.path.join(game_dir, "www", "js"))
        os.makedirs(os.path.join(game_dir, "www", "img"))
        os.makedirs(os.path.join(game_dir, "www", "audio"))
        os.makedirs(os.path.join(game_dir, "www", "save"))
        os.makedirs(os.path.join(game_dir, "www", "icon"))
        # 桌面垃圾文件（必须被剔除）
        with open(os.path.join(game_dir, "nw.exe"), "wb") as f:
            f.write(b"MZ" * 10)
        with open(os.path.join(game_dir, "www", "ffmpeg.dll"), "wb") as f:
            f.write(b"DLL")
        with open(os.path.join(game_dir, "www", "save", "file1.rpgsave"), "wb") as f:
            f.write(b"SAVE")
        with open(os.path.join(game_dir, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "www/index.html"}, f)
        with open(os.path.join(game_dir, "www", "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head><title>Sample</title></head><body><script src='js/rpg_core.js'></script></body></html>")
        with open(os.path.join(game_dir, "www", "js", "rpg_core.js"), "w", encoding="utf-8") as f:
            f.write("// mv")
        with open(os.path.join(game_dir, "www", "img", "Hero.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nHERO")
        with open(os.path.join(game_dir, "www", "icon", "icon.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nNEWICON")
        with open(os.path.join(game_dir, "www", "audio", "bgm.ogg"), "wb") as f:
            f.write(b"OggS" + b"\x01" * 128)

        zh_json = os.path.join(self.tmp, "sample.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Start Game": "开始游戏", "Hero": "勇者"}, f, ensure_ascii=False)

        shell_apk = os.path.join(self.tmp, "lgt_webview_shell.apk")
        _make_fake_shell_apk(shell_apk, utf8=True)
        out_apk = os.path.join(self.tmp, "out_exp.apk")
        ks_dir = os.path.join(self.tmp, "ks")

        sub_eng, saved_path, summary = win_to_apk.build_apk_from_win_game(
            game_dir,
            out_apk_path=out_apk,
            json_path=zh_json,
            app_name="星港传说",
            template_apk_path=shell_apk,
            keystore_dir=ks_dir,
        )
        self.assertEqual(sub_eng, "rpgm_mv")
        self.assertEqual(os.path.abspath(saved_path), os.path.abspath(out_apk))
        self.assertIn("星港传说", summary)

        ok_v2, msg_v2 = apk_patcher.verify_apk_v2_signature(out_apk)
        self.assertTrue(ok_v2, msg_v2)

        with open(out_apk, "rb") as raw_f:
            raw_f.seek(max(0, os.path.getsize(out_apk) - 1024))
            tail_bytes = raw_f.read()
        self.assertNotIn(b"PK\x06\x06", tail_bytes)
        self.assertNotIn(b"PK\x06\x07", tail_bytes)

        with zipfile.ZipFile(out_apk, "r") as zf:
            self.assertIsNone(zf.testzip())
            names = set(zf.namelist())
            # 桌面垃圾不进包
            self.assertNotIn("assets/www/ffmpeg.dll", names)
            self.assertNotIn("assets/www/save/file1.rpgsave", names)
            self.assertNotIn("assets/www/nw.exe", names)
            # 核心资产与大小写索引进包
            self.assertIn("assets/www/img/Hero.png", names)
            self.assertIn("assets/www/_lgt_case_map.json", names)
            cmap = json.loads(zf.read("assets/www/_lgt_case_map.json").decode("utf-8"))
            self.assertEqual(cmap["entry"], "index.html")
            self.assertEqual(cmap["map"]["img/hero.png"], "img/Hero.png")
            # .ogg 必须 ZIP_STORED 便于 Range 流式播放
            self.assertEqual(zf.getinfo("assets/www/audio/bgm.ogg").compress_type, zipfile.ZIP_STORED)
            # 兼容垫片与安卓系统默认字体中文补丁已注入
            html = zf.read("assets/www/index.html").decode("utf-8")
            self.assertIn("LGT_ANDROID_SHIM_START", html)
            self.assertIn("zh_patch_data.js", html)
            self.assertIn("zh_patch_nwjs.js", html)
            data_js = zf.read("assets/www/zh_patch_data.js").decode("utf-8")
            self.assertIn("window.__ZH_PATCH_ANDROID_DEFAULT_FONT__=true", data_js)
            self.assertIn("开始游戏", data_js)
            # 自定义图标已替换
            self.assertEqual(zf.read("res/mipmap-xxxhdpi/ic_launcher.png"), b"\x89PNG\r\n\x1a\nNEWICON")
            # Manifest 已改写包名与应用名且保留 Activity 类路径
            m_strs = win_to_apk.read_axml_strings(zf.read("AndroidManifest.xml"))
            self.assertIn("星港传说", m_strs)
            self.assertIn("com.lgt.shell.template.MainActivity", m_strs)
            self.assertTrue(any(s.startswith("com.lgt.g_") for s in m_strs))

    def test_android_shell_manifest_and_gui_experimental_notice(self):
        # 校验 Manifest 版本号（单源真相）及 build_shell.py 不得硬编码旧版本
        manifest_path = os.path.join(ROOT, "android_shell", "AndroidManifest.xml")
        tree = ET.parse(manifest_path)
        root = tree.getroot()
        self.assertEqual(root.attrib.get("package"), win_to_apk.TEMPLATE_PACKAGE_NAME)
        ns = "{http://schemas.android.com/apk/res/android}"
        self.assertEqual(root.attrib.get(f"{ns}versionCode"), "4")
        self.assertEqual(root.attrib.get(f"{ns}versionName"), "1.3.0")
        self.assertEqual(int(root.attrib[f"{ns}versionCode"]), win_to_apk.MIN_SHELL_VERSION_CODE)
        act = root.find("./application/activity")
        self.assertIsNotNone(act)
        self.assertEqual(act.attrib.get(f"{ns}name"), "com.lgt.shell.template.MainActivity")

        # 校验壳编译脚本语法且不硬编码旧版本号
        build_py = os.path.join(ROOT, "android_shell", "build_shell.py")
        py_compile.compile(build_py, doraise=True)
        with open(build_py, "r", encoding="utf-8") as bf:
            build_src = bf.read()
        self.assertNotIn('"1.0.0"', build_src)
        self.assertNotIn('"--version-code", "1"', build_src)

        # 校验 MainActivity.java 包含扩展虚拟按键与 keyCode 守卫单目标派发
        java_path = os.path.join(ROOT, "android_shell", "src", "com", "lgt", "shell", "template", "MainActivity.java")
        with open(java_path, "r", encoding="utf-8") as jvf:
            java_src = jvf.read()
        for token in (
            "ShiftLeft",
            "ControlLeft",
            "Space",
            "Tab",
            "PageUp",
            "PageDown",
            "KeyZ",
            "KeyX",
            "KeyQ",
            "KeyW",
            "F5",
            "Object.defineProperty(e,'keyCode'",
            "target.dispatchEvent(e)",
        ):
            self.assertIn(token, java_src)
        self.assertNotIn("document.dispatchEvent(e);window.dispatchEvent(e);", java_src)

        # 校验 GUI 按钮及实验性弹窗提醒文案
        with open(os.path.join(ROOT, "30_src", "gui.py"), "r", encoding="utf-8") as gf:
            gui_src = gf.read()
        self.assertIn("Win 版转 APK (实验性)...", gui_src)
        self.assertIn("WIN_TO_APK_EXPERIMENTAL_NOTICE", gui_src)
        self.assertIn("实验性功能", win_to_apk.WIN_TO_APK_EXPERIMENTAL_NOTICE)
        self.assertIn("Ren'Py", win_to_apk.WIN_TO_APK_EXPERIMENTAL_NOTICE)
        self.assertIn("注入到 APK", win_to_apk.WIN_TO_APK_EXPERIMENTAL_NOTICE)

    def test_ensure_webview_shell_uses_33turbo_first_and_validates_template(self):
        cache_dir = os.path.join(self.tmp, "shell_cache")
        shell = Path(self.tmp, "shell.apk")
        _make_fake_shell_apk(str(shell))
        digest = hashlib.sha256(shell.read_bytes()).hexdigest()

        def _fake_turbo_ok(urls, dest, **_kwargs):
            shutil.copyfile(shell, dest)
            return True

        with patch.object(turbo_mod, "download_with_33turbo", side_effect=_fake_turbo_ok) as m_turbo, \
             patch.object(httpx, "Client") as client:
            got = win_to_apk.ensure_webview_shell_apk(cache_dir=cache_dir, expected_sha256=digest.upper())
            self.assertEqual(m_turbo.call_count, 1)
            self.assertEqual(m_turbo.call_args.args[0], win_to_apk.SHELL_APK_URLS)
            self.assertEqual(m_turbo.call_args.kwargs["expected_sha256"], digest)
            self.assertTrue(win_to_apk.is_valid_shell_template(got, expected_sha256=digest))
            self.assertFalse(win_to_apk.is_valid_shell_template(got, expected_sha256="z" * 64))
            self.assertEqual(win_to_apk.ensure_webview_shell_apk(cache_dir=cache_dir, expected_sha256=digest), got)
            self.assertEqual(m_turbo.call_count, 1)
            client.assert_not_called()

        # 33Turbo 下载到损坏文件时必须删除 .part 并回退内置通道，且最终报错包含各源详情。
        cache_dir2 = os.path.join(self.tmp, "shell_cache_bad")

        def _fake_turbo_bad(urls, dest, **_kwargs):
            Path(dest).write_bytes(b"NOT_AN_APK")
            return True

        def _failed_source(request):
            if request.url.host == "ghfast.top":
                raise RuntimeError("EOF occurred in violation of protocol")
            return httpx.Response(404)

        with patch.object(turbo_mod, "download_with_33turbo", side_effect=_fake_turbo_bad), \
             _mock_shell_http(_failed_source):
            with self.assertRaises(RuntimeError) as ctx:
                win_to_apk.ensure_webview_shell_apk(cache_dir=cache_dir2, expected_sha256=digest)
        err_msg = str(ctx.exception)
        self.assertIn("github.com: HTTP 404", err_msg)
        self.assertIn("ghfast.top: EOF occurred", err_msg)
        self.assertEqual(list(Path(cache_dir2).glob("*.part")), [])

    def test_pinned_shell_rejects_tampered_cache_and_both_downloads(self):
        cached = Path(self.tmp, win_to_apk.SHELL_APK_FILENAME)
        _make_fake_shell_apk(str(cached))
        digest = hashlib.sha256(cached.read_bytes()).hexdigest()
        with zipfile.ZipFile(cached, "a") as zf:
            zf.writestr("assets/extra.bin", b"tampered")
        bad = cached.read_bytes()
        self.assertTrue(win_to_apk.is_valid_shell_template(str(cached)))
        self.assertFalse(win_to_apk.is_valid_shell_template(str(cached), expected_sha256=digest))
        requests = []
        leftovers = []

        def _tampered_turbo(urls, dest, **kwargs):
            Path(dest).write_bytes(bad)
            return True

        def _tampered_http(request):
            requests.append(str(request.url))
            leftovers.extend(cached.parent.glob("*.part"))
            return httpx.Response(200, content=bad)

        with patch.object(win_to_apk, "PINNED_SHELL_APK_SHA256", digest), \
             patch.object(win_to_apk, "PINNED_SHELL_RELEASE_TAG", "v2.2.1"), \
             patch.object(turbo_mod, "download_with_33turbo", side_effect=_tampered_turbo) as turbo, \
             _mock_shell_http(_tampered_http):
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp)
        urls = tuple(turbo.call_args.args[0])
        self.assertEqual(turbo.call_args.kwargs["expected_sha256"], digest)
        self.assertEqual(len(set(urls)), 6)
        self.assertTrue(all("/releases/download/v2.2.1/" in url for url in urls[:3]))
        self.assertEqual(urls[3:], win_to_apk.SHELL_APK_URLS)
        self.assertEqual(tuple(requests), urls)
        self.assertEqual(leftovers, [])
        self.assertEqual(list(cached.parent.glob("*.part")), [])
        self.assertEqual(cached.read_bytes(), bad)

    def test_http_download_must_match_explicit_hash_before_replacing_legacy_cache(self):
        cached = Path(self.tmp, win_to_apk.SHELL_APK_FILENAME)
        _make_fake_shell_apk(str(cached), version="1.2.0")
        old = cached.read_bytes()
        shell = Path(self.tmp, "current.apk")
        _make_fake_shell_apk(str(shell))
        good = shell.read_bytes()
        digest = hashlib.sha256(good).hexdigest()
        with patch.object(turbo_mod, "download_with_33turbo", return_value=False), \
             _mock_shell_http(lambda req: httpx.Response(503)):
            with self.assertRaisesRegex(RuntimeError, "下载 WebView 壳模板失败"):
                win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp, expected_sha256=digest)
        self.assertEqual(cached.read_bytes(), old)

        with patch.object(turbo_mod, "download_with_33turbo", return_value=False), \
             _mock_shell_http(lambda req: httpx.Response(200, content=good)):
            got = win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp, expected_sha256=digest)
        self.assertEqual(Path(got), cached)
        self.assertEqual(cached.read_bytes(), good)

    def test_auto_inherit_existing_pc_zh_patch_json_and_js(self):
        # 1) RPG Maker MV 已打补丁目录（www/zh_patch.json + www/zh_patch_nwjs.js + <!-- ZH_PATCH_START -->）
        game_dir = os.path.join(self.tmp, "PatchedMV")
        os.makedirs(os.path.join(game_dir, "www", "js"))
        with open(os.path.join(game_dir, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"main": "www/index.html"}, f)
        with open(os.path.join(game_dir, "www", "index.html"), "w", encoding="utf-8") as f:
            f.write(
                "<html><head></head><body>"
                "<!-- ZH_PATCH_START --><script src=\"zh_patch_nwjs.js\"></script><!-- ZH_PATCH_END -->"
                "</body></html>"
            )
        with open(os.path.join(game_dir, "www", "js", "rpg_core.js"), "w", encoding="utf-8") as f:
            f.write("// mv")
        with open(os.path.join(game_dir, "www", "zh_patch.json"), "w", encoding="utf-8") as f:
            json.dump({"New Game": "新的开始", "Continue": "继续游戏", "Same": "Same"}, f, ensure_ascii=False)
        with open(os.path.join(game_dir, "www", "zh_patch_nwjs.js"), "w", encoding="utf-8") as f:
            f.write("// old pc patch")

        insp = win_to_apk.inspect_win_game_for_apk(game_dir)
        self.assertTrue(insp.supported)
        self.assertEqual(os.path.basename(insp.detected_patch_path), "zh_patch.json")
        self.assertIn("已自动检测到 PC 中文补丁", insp.summary)

        shell_apk = os.path.join(self.tmp, "shell_v2.apk")
        _make_fake_shell_apk(shell_apk, utf8=True, version="1.2.0")
        ks_dir = os.path.join(self.tmp, "ks_inherit")
        out_apk = os.path.join(self.tmp, "inherited.apk")

        _sub, _path, summary = win_to_apk.build_apk_from_win_game(
            game_dir,
            out_apk_path=out_apk,
            json_path=None,
            template_apk_path=shell_apk,
            keystore_dir=ks_dir,
        )
        self.assertIn("译文：2 条", summary)
        with zipfile.ZipFile(out_apk, "r") as zf:
            html = zf.read("assets/www/index.html").decode("utf-8")
            self.assertIn("zh_patch_data.js", html)
            self.assertIn("zh_patch_nwjs.js", html)
            data_js = zf.read("assets/www/zh_patch_data.js").decode("utf-8")
            self.assertIn("window.__ZH_PATCH_ANDROID_DEFAULT_FONT__=true", data_js)
            self.assertIn("新的开始", data_js)
            self.assertNotIn('"Same":"Same"', data_js)

        # 显式关闭自动继承时应导出纯原版无补丁 APK
        out_clean = os.path.join(self.tmp, "clean_no_patch.apk")
        _sub, _path, summary_clean = win_to_apk.build_apk_from_win_game(
            game_dir,
            out_apk_path=out_clean,
            json_path=None,
            auto_detect_patch=False,
            template_apk_path=shell_apk,
            keystore_dir=ks_dir,
        )
        self.assertIn("译文：0 条", summary_clean)
        with zipfile.ZipFile(out_clean, "r") as zf:
            self.assertNotIn("assets/www/zh_patch_data.js", zf.namelist())
            self.assertNotIn("zh_patch_nwjs.js", zf.read("assets/www/index.html").decode("utf-8"))

        # 2) Twine / 内联 zh_patch_data.js 自动继承
        tw_dir = os.path.join(self.tmp, "PatchedTwine")
        os.makedirs(tw_dir)
        with open(os.path.join(tw_dir, "story.html"), "w", encoding="utf-8") as f:
            f.write("<html><body><tw-storydata name='T'></tw-storydata></body></html>")
        with open(os.path.join(tw_dir, "zh_patch_data.js"), "w", encoding="utf-8") as f:
            f.write('window.__ZH_PATCH_INLINE_DICT__={"Hello":"你好"};\n')

        tw_insp = win_to_apk.inspect_win_game_for_apk(tw_dir)
        self.assertTrue(tw_insp.supported)
        self.assertEqual(os.path.basename(tw_insp.detected_patch_path), "zh_patch_data.js")
        out_tw = os.path.join(self.tmp, "twine_inherited.apk")
        _sub, _path, tw_sum = win_to_apk.build_apk_from_win_game(
            tw_dir,
            out_apk_path=out_tw,
            json_path=None,
            template_apk_path=shell_apk,
            keystore_dir=ks_dir,
        )
        self.assertIn("译文：1 条", tw_sum)
        with zipfile.ZipFile(out_tw, "r") as zf:
            self.assertIn("你好", zf.read("assets/www/zh_patch_data.js").decode("utf-8"))

    def test_shell_cache_auto_upgrades_from_legacy_1_2_0(self):
        cached = Path(self.tmp, win_to_apk.SHELL_APK_FILENAME)
        _make_fake_shell_apk(str(cached), version="1.2.0")
        self.assertTrue(win_to_apk.is_valid_shell_template(str(cached)))
        self.assertFalse(win_to_apk.is_valid_shell_template(str(cached), win_to_apk.MIN_SHELL_VERSION))
        new = Path(self.tmp, "current.apk")
        _make_fake_shell_apk(str(new), version="1.3.0")
        digest = hashlib.sha256(new.read_bytes()).hexdigest()
        requests = []

        def _checksums(request):
            requests.append(str(request.url))
            if len(requests) == 1:
                return httpx.Response(200, text=f"{'a' * 64}  other.bin\n")
            return httpx.Response(200, text=f"{digest}  {cached.name}\r\n")

        def _fake_turbo_upgrade(urls, dest, **kwargs):
            shutil.copyfile(new, dest)
            return True

        with patch.object(turbo_mod, "download_with_33turbo", side_effect=_fake_turbo_upgrade) as turbo, \
             _mock_shell_http(_checksums):
            got = win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp)
            self.assertEqual(turbo.call_count, 1)
            self.assertEqual(turbo.call_args.kwargs["expected_sha256"], digest)
            self.assertEqual(Path(got), cached)
            self.assertEqual(cached.read_bytes(), new.read_bytes())
            self.assertTrue(win_to_apk.is_valid_shell_template(got, win_to_apk.MIN_SHELL_VERSION))
            self.assertEqual(win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp), got)
            self.assertEqual(turbo.call_count, 1)
        self.assertEqual(tuple(requests), win_to_apk._shell_download_urls("SHA256SUMS.txt")[:2])

    def test_missing_checksums_block_download_but_allow_unpinned_legacy_cache(self):
        cached = Path(self.tmp, win_to_apk.SHELL_APK_FILENAME)
        requests = []

        def _offline(request):
            requests.append(str(request.url))
            raise httpx.ConnectError("offline")

        with patch.object(turbo_mod, "download_with_33turbo") as turbo, _mock_shell_http(_offline):
            with self.assertRaisesRegex(RuntimeError, "SHA256SUMS.txt.*拒绝.*SHA-256"):
                win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp)
            self.assertFalse(cached.exists())
            _make_fake_shell_apk(str(cached), version="1.2.0")
            old = cached.read_bytes()
            logs = []
            got = win_to_apk.ensure_webview_shell_apk(cache_dir=self.tmp, log_cb=logs.append)
            self.assertEqual(Path(got), cached)
            self.assertEqual(cached.read_bytes(), old)
            self.assertIn("SHA256SUMS.txt", logs[-1])
            turbo.assert_not_called()
        self.assertEqual(tuple(requests), 2 * win_to_apk._shell_download_urls("SHA256SUMS.txt"))

    def test_shell_checksum_parsing_and_cancellation(self):
        digest = "ab12" * 16
        name = win_to_apk.SHELL_APK_FILENAME
        self.assertEqual(win_to_apk._parse_sha256sums(f"{digest}  {name}"), digest)
        sums = f"{'f' * 64}  other.bin\r\n{digest.upper()} *out/{name.upper()}\r\n"
        self.assertEqual(win_to_apk._parse_sha256sums(sums), digest)
        self.assertEqual(win_to_apk._parse_sha256sums(sums, "OTHER.BIN"), "f" * 64)
        self.assertIsNone(win_to_apk._parse_sha256sums(f"{digest[:-1]}  {name}\n{digest}  {name}.bak"))
        self.assertEqual(win_to_apk._normalize_sha256(f" {digest.upper()}\n"), digest)
        self.assertIsNone(win_to_apk._normalize_sha256(None))
        self.assertIsNone(win_to_apk._normalize_sha256("  "))
        with self.assertRaises(ValueError):
            win_to_apk._normalize_sha256("x" * 64)
        cancelled = threading.Event()
        cancelled.set()
        with patch.object(httpx, "Client") as client, self.assertRaisesRegex(RuntimeError, "取消"):
            win_to_apk._fetch_release_shell_sha256(cancel_event=cancelled)
        client.assert_not_called()

    def test_write_release_pins(self):
        pins = Path(self.tmp, "_release_pins.py")
        digest = "a1bc" * 16
        build_exe.write_release_pins(str(pins), " V2.2.1 ", digest.upper())
        self.assertEqual(pins.read_text(encoding="utf-8").splitlines(), [
            f'PINNED_SHELL_APK_SHA256 = "{digest}"',
            'PINNED_SHELL_RELEASE_TAG = "v2.2.1"',
        ])
        build_exe.write_release_pins(str(pins), "2.2.1", "")
        self.assertEqual(pins.read_text(encoding="utf-8").splitlines(), [
            'PINNED_SHELL_APK_SHA256 = ""',
            'PINNED_SHELL_RELEASE_TAG = ""',
        ])
        for invalid in ("a" * 63, "0" * 65, "z" * 64):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                build_exe.write_release_pins(str(pins), "2.2.1", invalid)


if __name__ == "__main__":
    unittest.main()
