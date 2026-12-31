# -*- coding: utf-8 -*-
"""JoiPlay 手机直玩导出、纯 Python 二维码、与 rimage 持久化缓存图片压缩单元测试（100% 离线合成数据）。"""
from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import shutil
import struct
import tempfile
import unittest
import zipfile
import zlib
from unittest import mock

import httpx

pure_qr = importlib.import_module("30_src.pure_qr")
img_compress = importlib.import_module("30_src.img_compress")
joiplay_export = importlib.import_module("30_src.joiplay_export")
font_manager = importlib.import_module("30_src.font_manager")


def _build_synthetic_png(w: int = 256, h: int = 256, comment_bytes: int = 2048) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            raw.extend(((x * 3 + y) % 256, (y * 5) % 256, (x ^ y) % 256))
    return (
        sig
        + chunk(b"IHDR", ihdr)
        + chunk(b"tEXt", b"Comment\x00" + b"X" * comment_bytes)
        + chunk(b"IDAT", zlib.compress(bytes(raw), level=0))
        + chunk(b"IEND", b"")
    )


class TestPureQr(unittest.TestCase):
    def test_qr_matrix_dimensions_and_finders(self):
        for url in (
            "http://192.168.1.2:8080/a1b2c3d4e5f6/",
            "http://192.168.100.200:54321/" + "x" * 120 + "/",
        ):
            mat = pure_qr.encode_qr_matrix(url)
            n = len(mat)
            self.assertEqual(n % 4, 1)
            self.assertTrue(21 <= n <= 57)
            self.assertTrue(all(len(row) == n for row in mat))
            # 左上 / 右上 / 左下 7x7 定位框四角为深色
            for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
                self.assertTrue(mat[r0][c0])
                self.assertTrue(mat[r0][c0 + 6])
                self.assertTrue(mat[r0 + 6][c0])
                self.assertTrue(mat[r0 + 6][c0 + 6])
                self.assertTrue(mat[r0 + 3][c0 + 3])
                self.assertFalse(mat[r0 + 1][c0 + 1])

    def test_qr_rejects_oversized_payload(self):
        with self.assertRaises(ValueError):
            pure_qr.encode_qr_matrix("a" * 500)


class TestImgCompress(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_imgc_")
        self._old_env = os.environ.get("LGT_NO_RIMAGE_DOWNLOAD")
        os.environ["LGT_NO_RIMAGE_DOWNLOAD"] = "1"

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("LGT_NO_RIMAGE_DOWNLOAD", None)
        else:
            os.environ["LGT_NO_RIMAGE_DOWNLOAD"] = self._old_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rimage_sha256_pinning_and_tamper_rejection(self):
        fake_exe = b"MZ_FAKE_RIMAGE"
        fake_exe_sha = hashlib.sha256(fake_exe).hexdigest().lower()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("rimage-0.14.0/rimage.exe", fake_exe)
        fake_zip = buf.getvalue()
        fake_zip_sha = hashlib.sha256(fake_zip).hexdigest().lower()

        old = os.environ.pop("LGT_NO_RIMAGE_DOWNLOAD", None)
        try:
            tdir = os.path.join(self.tmp, "tools_ok")
            with (
                mock.patch.object(img_compress, "RIMAGE_ZIP_SHA256", fake_zip_sha),
                mock.patch.object(img_compress, "RIMAGE_EXE_SHA256", fake_exe_sha),
                mock.patch(
                    "30_src.turbo_dl.download_with_33turbo",
                    side_effect=lambda _u, dst, expected_sha256=None, **_kw: open(dst, "wb").write(fake_zip) and expected_sha256 == fake_zip_sha,
                ),
            ):
                got = img_compress.ensure_rimage_exe(tools_dir=tdir)
                self.assertEqual(got, os.path.join(tdir, "rimage.exe"))

            bad_tdir = os.path.join(self.tmp, "tools_bad")
            with (
                mock.patch.object(img_compress, "RIMAGE_ZIP_SHA256", fake_zip_sha),
                mock.patch.object(img_compress, "RIMAGE_EXE_SHA256", fake_exe_sha),
                mock.patch(
                    "30_src.turbo_dl.download_with_33turbo",
                    side_effect=lambda _u, dst, **_kw: open(dst, "wb").write(b"TAMPERED") and True,
                ),
            ):
                self.assertIsNone(img_compress.ensure_rimage_exe(tools_dir=bad_tdir))
        finally:
            if old is not None:
                os.environ["LGT_NO_RIMAGE_DOWNLOAD"] = old

    def test_persistent_cache_avoids_recompression_and_records_keep(self):
        cdir = os.path.join(self.tmp, "cache")
        png_fp = os.path.join(self.tmp, "big.png")
        png_raw = _build_synthetic_png()
        with open(png_fp, "wb") as f:
            f.write(png_raw)

        # 纯 Python 无损优化在第一次压缩并写入缓存，第二次必须命中缓存且零重复计算
        with mock.patch.object(img_compress, "find_existing_rimage", return_value=None):
            m1, st1 = img_compress.compress_images_with_cache(
                [("img/big.png", png_fp)],
                profile="mild",
                cache_dir=cdir,
                allow_download=False,
            )
            self.assertEqual(st1.compressed_count, 1)
            self.assertEqual(st1.cache_hits, 0)
            self.assertLess(st1.final_bytes, st1.orig_bytes)

            with mock.patch.object(
                img_compress,
                "optimize_png_bytes_pure_python",
                side_effect=AssertionError("Should not re-compress on cache hit"),
            ):
                m2, st2 = img_compress.compress_images_with_cache(
                    [("img/big.png", png_fp)],
                    profile="mild",
                    cache_dir=cdir,
                    allow_download=False,
                )
            self.assertEqual(st2.cache_hits, 1)
            self.assertEqual(st2.compressed_count, 1)
            self.assertEqual(m1["img/big.png"], m2["img/big.png"])

        # 已最优（节省 < 5%）的图片必须写入 .keep 标记，第二次同样零重算
        opt_fp = os.path.join(self.tmp, "already_opt.png")
        with open(opt_fp, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"0" * (40 * 1024))
        with mock.patch.object(img_compress, "find_existing_rimage", return_value=None):
            _m3, st3 = img_compress.compress_images_with_cache(
                [("already_opt.png", opt_fp)],
                profile="mild",
                cache_dir=cdir,
                allow_download=False,
            )
            self.assertEqual(st3.kept_original, 1)
            with mock.patch.object(
                img_compress,
                "optimize_png_bytes_pure_python",
                side_effect=AssertionError("Should hit .keep cache"),
            ):
                _m4, st4 = img_compress.compress_images_with_cache(
                    [("already_opt.png", opt_fp)],
                    profile="mild",
                    cache_dir=cdir,
                    allow_download=False,
                )
            self.assertEqual(st4.cache_hits, 1)
            self.assertEqual(st4.kept_original, 1)


class TestJoiPlayExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_joiplay_")
        self._old_no_font = os.environ.get("LGT_NO_FONT_DOWNLOAD")
        self._old_no_rimg = os.environ.get("LGT_NO_RIMAGE_DOWNLOAD")
        os.environ["LGT_NO_FONT_DOWNLOAD"] = "1"
        os.environ["LGT_NO_RIMAGE_DOWNLOAD"] = "1"

    def tearDown(self):
        for k, old in (("LGT_NO_FONT_DOWNLOAD", self._old_no_font), ("LGT_NO_RIMAGE_DOWNLOAD", self._old_no_rimg)):
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_renpy_game(self, name: str, ver_tuple: str = "(8, 3, 2, 0)") -> str:
        g = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(g, "renpy"))
        os.makedirs(os.path.join(g, "game", "images"))
        os.makedirs(os.path.join(g, "lib", "py3-windows-x86_64"))
        os.makedirs(os.path.join(g, "lib", "py3-linux-x86_64"))
        with open(os.path.join(g, "renpy", "vc_version.py"), "w", encoding="utf-8") as f:
            f.write(f"version_tuple = {ver_tuple}\n")
        with open(os.path.join(g, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write('label start:\n    "Hello world"\n')
        with open(os.path.join(g, "game", "images", "背景_标题.png"), "wb") as f:
            f.write(_build_synthetic_png())
        with open(os.path.join(g, "lib", "py3-windows-x86_64", "python.dll"), "wb") as f:
            f.write(b"X" * 4096)
        with open(os.path.join(g, "lib", "py3-linux-x86_64", "libpython.so"), "wb") as f:
            f.write(b"Y" * 4096)
        with open(os.path.join(g, "Demo.exe"), "wb") as f:
            f.write(b"MZ" * 2048)
        os.makedirs(os.path.join(g, "game", "cache"), exist_ok=True)
        with open(os.path.join(g, "game", "cache", "bytecode-39.rpyb"), "wb") as f:
            f.write(b"CACHE" * 16)
        with open(os.path.join(g, "game", "z_zh_patch.rpyc"), "wb") as f:
            f.write(b"OLD_RPYC")
        return g

    def test_inspect_supported_and_unsupported_engines(self):
        r83 = joiplay_export.inspect_joiplay_game(self._make_renpy_game("rp83", "(8, 3, 2, 0)"))
        self.assertTrue(r83.supported)
        self.assertEqual(r83.engine, "renpy")
        self.assertIn("Python 3.9", r83.engine_label)
        self.assertIn("Ren'Py Plugin for JoiPlay", r83.required_plugins)
        self.assertLess(r83.estimated_slim_bytes, r83.original_bytes)

        r84 = joiplay_export.inspect_joiplay_game(self._make_renpy_game("rp84", "(8, 4, 1, 0)"))
        self.assertIn("Python 3.12", r84.engine_label)

        r7 = joiplay_export.inspect_joiplay_game(self._make_renpy_game("rp7", "(7, 6, 3, 0)"))
        self.assertIn("Python 2.7", r7.engine_label)

        # RPGM MV / VX Ace
        mv = os.path.join(self.tmp, "mv_game")
        os.makedirs(os.path.join(mv, "www", "data"))
        open(os.path.join(mv, "www", "data", "System.json"), "w", encoding="utf-8").write("{}")
        rmv = joiplay_export.inspect_joiplay_game(mv)
        self.assertTrue(rmv.supported)
        self.assertEqual(rmv.engine, "rpgm_mv")

        vxa = os.path.join(self.tmp, "vxa_game")
        os.makedirs(os.path.join(vxa, "Data"))
        open(os.path.join(vxa, "Data", "Scripts.rvdata2"), "wb").write(b"x")
        rvxa = joiplay_export.inspect_joiplay_game(vxa)
        self.assertTrue(rvxa.supported)
        self.assertEqual(rvxa.engine, "rpgm_vxace")
        self.assertIn("RPG Maker VX Ace RTP", rvxa.required_plugins)

        # Unsupported Unity / UE
        uni = os.path.join(self.tmp, "uni_game")
        os.makedirs(os.path.join(uni, "Game_Data"))
        self.assertFalse(joiplay_export.inspect_joiplay_game(uni).supported)

        ue = os.path.join(self.tmp, "ue_game")
        os.makedirs(os.path.join(ue, "Engine", "Binaries"))
        self.assertFalse(joiplay_export.inspect_joiplay_game(ue).supported)

    def test_export_renpy_zip_strips_desktop_bundles_font_patch_and_utf8_flag(self):
        from tests.test_font_manager import build_minimal_ttf

        g = self._make_renpy_game("rp_export", "(8, 3, 2, 0)")
        zh_p = os.path.join(self.tmp, "demo.zh.json")
        with open(zh_p, "w", encoding="utf-8") as f:
            json.dump({"Hello world": "你好世界"}, f, ensure_ascii=False)

        cache_fonts = os.path.join(self.tmp, "fonts_cache")
        os.makedirs(cache_fonts)
        ttf_bytes = build_minimal_ttf(font_manager.CORE_GLYPH_PROBE + "你好世界")
        with open(os.path.join(cache_fonts, font_manager.COMPLETE_FONT_FILENAME), "wb") as f:
            f.write(ttf_bytes)

        cdir = os.path.join(self.tmp, "img_cache")
        out_zip = os.path.join(self.tmp, "out", "demo_JoiPlay.zip")
        with (
            mock.patch.object(font_manager, "CUSTOM_FONT_DIR", cache_fonts),
            mock.patch.object(img_compress, "find_existing_rimage", return_value=None),
        ):
            res = joiplay_export.export_for_joiplay(
                g,
                out_zip,
                output_mode="zip",
                zh_json_path=zh_p,
                strip_desktop_runtime=True,
                compress_images=True,
                bundle_chinese_font=True,
                allow_tool_download=False,
                cache_dir=cdir,
            )
            self.assertTrue(res.font_bundled)
            self.assertTrue(res.patch_bundled)
            self.assertGreater(res.stripped_files, 0)
            self.assertEqual(res.image_stats.compressed_count, 1)
            self.assertEqual(res.image_stats.cache_hits, 0)

            # 二次导出同一游戏必须命中图片缓存，不浪费算力
            out_zip2 = os.path.join(self.tmp, "out", "demo_JoiPlay_2.zip")
            res2 = joiplay_export.export_for_joiplay(
                g,
                out_zip2,
                output_mode="zip",
                zh_json_path=zh_p,
                strip_desktop_runtime=True,
                compress_images=True,
                bundle_chinese_font=True,
                allow_tool_download=False,
                cache_dir=cdir,
            )
            self.assertEqual(res2.image_stats.cache_hits, 1)

        with zipfile.ZipFile(out_zip, "r") as zf:
            names = zf.namelist()
            self.assertIn("Demo.exe", names)  # 保留根目录 .exe 供 JoiPlay 添加入口
            self.assertFalse(any("py3-windows" in n for n in names))
            self.assertFalse(any("py3-linux" in n for n in names))
            self.assertFalse(any(n.startswith("game/cache/") for n in names))
            self.assertNotIn("game/z_zh_patch.rpyc", names)
            self.assertIn("game/fonts/lgt_zh_font.ttf", names)
            self.assertIn("game/zh_patch.json", names)
            self.assertIn("game/z_zh_patch.rpy", names)
            self.assertIn("JoiPlay_手机导入说明.txt", names)
            cjk_info = zf.getinfo("game/images/背景_标题.png")
            self.assertTrue(cjk_info.flag_bits & 0x800)
            self.assertEqual(cjk_info.compress_type, zipfile.ZIP_STORED)
            guide = zf.read("JoiPlay_手机导入说明.txt").decode("utf-8")
            self.assertNotIn("一期", guide)
            self.assertIn("https://joiplay.net/", guide)
            rpy_txt = zf.read("game/z_zh_patch.rpy").decode("utf-8")
            self.assertIn("fonts/lgt_zh_font.ttf", rpy_txt)

        # 原 PC 目录未被改动
        self.assertFalse(os.path.exists(os.path.join(g, "game", "zh_patch.json")))
        self.assertFalse(os.path.exists(os.path.join(g, "game", "fonts", "lgt_zh_font.ttf")))

    def test_inspect_and_export_nested_double_wrapped_renpy_dir(self):
        outer = os.path.join(self.tmp, "OuterWrap")
        inner = os.path.join(outer, "InnerGame")
        os.makedirs(os.path.join(inner, "renpy"))
        os.makedirs(os.path.join(inner, "game"))
        os.makedirs(os.path.join(inner, "lib", "py3-windows-x86_64"))
        with open(os.path.join(inner, "renpy", "vc_version.py"), "w", encoding="utf-8") as f:
            f.write("version_tuple = (8, 3, 4, 0)\n")
        with open(os.path.join(inner, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write('label start:\n    "Hi"\n')
        with open(os.path.join(inner, "InnerGame.exe"), "wb") as f:
            f.write(b"MZ" * 1024)

        rep_outer = joiplay_export.inspect_joiplay_game(outer)
        self.assertTrue(rep_outer.supported)
        self.assertEqual(rep_outer.engine, "renpy")
        self.assertEqual(os.path.normcase(rep_outer.game_dir), os.path.normcase(os.path.abspath(inner)))

        rep_sub = joiplay_export.inspect_joiplay_game(os.path.join(inner, "game"))
        self.assertTrue(rep_sub.supported)
        self.assertEqual(os.path.normcase(rep_sub.game_dir), os.path.normcase(os.path.abspath(inner)))

        out_zip = os.path.join(self.tmp, "nested_out.zip")
        joiplay_export.export_for_joiplay(
            outer,
            out_zip,
            output_mode="zip",
            strip_desktop_runtime=True,
            compress_images=False,
            bundle_chinese_font=False,
            allow_tool_download=False,
        )
        with zipfile.ZipFile(out_zip, "r") as zf:
            names = zf.namelist()
            self.assertIn("game/script.rpy", names)
            self.assertIn("InnerGame.exe", names)
            self.assertFalse(any(n.startswith("InnerGame/") for n in names))

    def test_lan_share_server_html_range_and_token_isolation(self):
        zp = os.path.join(self.tmp, "share.zip")
        payload = b"PK_FAKE_DATA_0123456789" * 100
        with open(zp, "wb") as f:
            f.write(payload)

        srv = joiplay_export.LanShareServer(
            zp,
            title="测试游戏",
            required_plugins=["JoiPlay 本体", "Ren'Py Plugin for JoiPlay"],
            entry_hint="game/script.rpy",
            host="127.0.0.1",
        )
        srv.lan_ip = "127.0.0.1"
        url = srv.start()
        try:
            r_page = httpx.get(url, timeout=5.0)
            self.assertEqual(r_page.status_code, 200)
            self.assertIn("测试游戏", r_page.text)
            self.assertIn("Ren&#x27;Py Plugin for JoiPlay", r_page.text)

            r_bad = httpx.get(url.replace(srv.token, "000000000000"), timeout=5.0)
            self.assertEqual(r_bad.status_code, 404)

            r_full = httpx.get(srv.download_url, timeout=5.0)
            self.assertEqual(r_full.status_code, 200)
            self.assertEqual(r_full.content, payload)

            r_rng = httpx.get(srv.download_url, headers={"Range": "bytes=10-29"}, timeout=5.0)
            self.assertEqual(r_rng.status_code, 206)
            self.assertEqual(r_rng.content, payload[10:30])
            self.assertEqual(r_rng.headers.get("Content-Range"), f"bytes 10-29/{len(payload)}")
        finally:
            srv.stop()

    def test_lan_ipv4_ranking_prefers_real_wlan_over_tun_vmware_tailscale(self):
        zh_ipconfig = (
            "未知适配器 ProxyTun:\n"
            "   IPv4 地址 . . . . . . . . . . . . : 198.18.0.1\n"
            "   默认网关. . . . . . . . . . . . . : 198.18.0.2\n"
            "\n"
            "未知适配器 Tailscale:\n"
            "   自动配置 IPv4 地址  . . . . . . . : 169.254.83.107\n"
            "   默认网关. . . . . . . . . . . . . : \n"
            "\n"
            "无线局域网适配器 WLAN:\n"
            "   IPv4 地址 . . . . . . . . . . . . : 192.168.0.210(首选)\n"
            "   默认网关. . . . . . . . . . . . . : 192.168.0.1\n"
            "\n"
            "以太网适配器 VMware Network Adapter VMnet1:\n"
            "   IPv4 地址 . . . . . . . . . . . . : 192.168.116.1\n"
            "   默认网关. . . . . . . . . . . . . : \n"
        )
        parsed = joiplay_export._parse_windows_ipconfig(zh_ipconfig)
        self.assertEqual(len(parsed), 4)
        ranked = sorted(parsed, key=lambda x: -joiplay_export._score_lan_ipv4(x[1], x[0], x[2]))
        self.assertEqual(ranked[0][1], "192.168.0.210")

        en_ipconfig = (
            "Ethernet adapter vEthernet (WSL):\n"
            "   IPv4 Address. . . . . . . . . . . : 172.24.16.1\n"
            "   Default Gateway . . . . . . . . . : \n"
            "\n"
            "Unknown adapter WireGuard:\n"
            "   IPv4 Address. . . . . . . . . . . : 100.64.0.5\n"
            "   Default Gateway . . . . . . . . . : \n"
            "\n"
            "Ethernet adapter Ethernet:\n"
            "   IPv4 Address. . . . . . . . . . . : 10.0.0.18\n"
            "   Default Gateway . . . . . . . . . : 10.0.0.1\n"
        )
        parsed_en = joiplay_export._parse_windows_ipconfig(en_ipconfig)
        ranked_en = sorted(parsed_en, key=lambda x: -joiplay_export._score_lan_ipv4(x[1], x[0], x[2]))
        self.assertEqual(ranked_en[0][1], "10.0.0.18")


if __name__ == "__main__":
    unittest.main()
