# -*- coding: utf-8 -*-
"""统一中文字体校验、cmap 字形审计与 33Turbo 缓存单元测试（纯合成 TTF，零联网）。"""
from __future__ import annotations

import hashlib
import importlib
import os
import shutil
import struct
import tempfile
import unittest
from unittest import mock

font_manager = importlib.import_module("30_src.font_manager")


def build_minimal_ttf(codepoints: str | set[int], include_fvar: bool = False) -> bytes:
    """构造仅含 cmap Format 4（及可选 fvar）的最小合法静态/可变 TTF 字节流。"""
    if isinstance(codepoints, str):
        cps = sorted({ord(c) for c in codepoints if ord(c) < 0xFFFF})
    else:
        cps = sorted({int(c) for c in codepoints if 0 <= int(c) < 0xFFFF})

    segs: list[tuple[int, int]] = []
    for c in cps:
        if segs and c == segs[-1][1] + 1:
            segs[-1] = (segs[-1][0], c)
        else:
            segs.append((c, c))
    segs.append((0xFFFF, 0xFFFF))
    seg_cnt = len(segs)

    end_codes = b"".join(struct.pack(">H", e) for _s, e in segs)
    start_codes = b"".join(struct.pack(">H", s) for s, _e in segs)
    deltas = []
    for s, e in segs:
        if s == 0xFFFF and e == 0xFFFF:
            deltas.append(struct.pack(">h", 1))
        else:
            u = (1 - s) & 0xFFFF
            d = u - 0x10000 if u >= 0x8000 else u
            deltas.append(struct.pack(">h", d))
    id_deltas = b"".join(deltas)
    id_ro = b"\x00\x00" * seg_cnt

    fmt4_len = 14 + 2 * seg_cnt + 2 + 2 * seg_cnt + 2 * seg_cnt + 2 * seg_cnt
    subtable = (
        struct.pack(">HHHHHHH", 4, fmt4_len, 0, seg_cnt * 2, 0, 0, 0)
        + end_codes
        + b"\x00\x00"
        + start_codes
        + id_deltas
        + id_ro
    )
    cmap_table = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + subtable

    tables: list[tuple[bytes, bytes]] = [(b"cmap", cmap_table)]
    if include_fvar:
        tables.append((b"fvar", b"\x00\x01\x00\x00" + b"\x00" * 12))
    tables.sort(key=lambda kv: kv[0])

    header = struct.pack(">IHHHH", 0x00010000, len(tables), 0, 0, 0)
    cur_off = 12 + 16 * len(tables)
    directory = bytearray()
    payload = bytearray()
    for tag, blob in tables:
        directory.extend(struct.pack(">4sIII", tag, 0, cur_off, len(blob)))
        payload.extend(blob)
        pad = (4 - (len(blob) & 3)) & 3
        payload.extend(b"\x00" * pad)
        cur_off += len(blob) + pad
    return header + bytes(directory) + bytes(payload)


def build_minimal_ttc(codepoints: str | set[int]) -> bytes:
    ttf = build_minimal_ttf(codepoints)
    # ttcf + major=1, minor=0, numFonts=1, offsetTable[0]=16
    return b"ttcf" + struct.pack(">HHII", 1, 0, 1, 16) + ttf


class TestFontManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_fm_")
        self._old_no_dl = os.environ.get("LGT_NO_FONT_DOWNLOAD")
        os.environ["LGT_NO_FONT_DOWNLOAD"] = "1"
        font_manager._FONT_META_CACHE.clear()

    def tearDown(self):
        if self._old_no_dl is None:
            os.environ.pop("LGT_NO_FONT_DOWNLOAD", None)
        else:
            os.environ["LGT_NO_FONT_DOWNLOAD"] = self._old_no_dl
        font_manager._FONT_META_CACHE.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name: str, data: bytes) -> str:
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_is_standalone_ttf_and_format_checks(self):
        static_p = self._write("static.ttf", build_minimal_ttf("你好…！～"))
        var_p = self._write("var.ttf", build_minimal_ttf("你好", include_fvar=True))
        ttc_p = self._write("col.ttc", build_minimal_ttc("你好"))
        bad_p = self._write("bad.ttf", b"NOT_A_FONT")

        self.assertTrue(font_manager.is_standalone_ttf(static_p))
        self.assertFalse(font_manager.is_standalone_ttf(var_p))
        self.assertFalse(font_manager.is_standalone_ttf(ttc_p))
        self.assertFalse(font_manager.is_standalone_ttf(bad_p))

    def test_read_codepoints_and_audit_missing_glyphs(self):
        subset_p = self._write("subset.ttf", build_minimal_ttf("你好♥"))
        cps = font_manager.read_font_codepoints(subset_p)
        self.assertIn(ord("你"), cps)
        self.assertIn(ord("♥"), cps)
        self.assertNotIn(ord("…"), cps)

        miss = font_manager.audit_missing_glyphs(["你好……！", "你♥"], subset_p)
        self.assertEqual(miss, {"…": 2, "！": 1})

    def test_resolve_rejects_subset_bundled_and_prefers_complete_cache(self):
        cache_dir = os.path.join(self.tmp, "cache_fonts")
        os.makedirs(cache_dir)
        complete_chars = font_manager.CORE_GLYPH_PROBE + "示例测试好"
        complete_p = self._write(
            os.path.join("cache_fonts", font_manager.COMPLETE_FONT_FILENAME),
            build_minimal_ttf(complete_chars),
        )
        subset_bundled = self._write("bundled_sub.ttf", build_minimal_ttf("你好♥"))
        complete_bundled = self._write("bundled_ok.ttf", build_minimal_ttf(complete_chars))

        # 缓存中有完整字体时优先选用缓存
        res = font_manager.resolve_best_chinese_font(
            required_texts=["你好……！♥"],
            bundled_candidates=[(subset_bundled, "Subset")],
            prefer_ttf_only=True,
            allow_download=False,
            fonts_dir=cache_dir,
        )
        self.assertIsNotNone(res)
        self.assertEqual(res.path, complete_p)
        self.assertFalse(res.is_bundled)
        self.assertEqual(res.missing_chars, {})

        # 缓存为空且自带字体完整时，直接采用自带字体
        empty_cache = os.path.join(self.tmp, "empty_cache")
        os.makedirs(empty_cache)
        res2 = font_manager.resolve_best_chinese_font(
            required_texts=["示例测试…！♥"],
            bundled_candidates=[(complete_bundled, "Complete")],
            prefer_ttf_only=True,
            allow_download=False,
            fonts_dir=empty_cache,
        )
        self.assertIsNotNone(res2)
        self.assertTrue(res2.is_bundled)
        self.assertEqual(res2.path, complete_bundled)

        # 只有 .ttc 与自带子集 .ttf 时，prefer_ttf_only=True 绝不选取 .ttc
        only_ttc_cache = os.path.join(self.tmp, "ttc_cache")
        os.makedirs(only_ttc_cache)
        self._write(os.path.join("ttc_cache", "fake.ttf"), build_minimal_ttc(complete_chars))
        with mock.patch.object(font_manager, "SYSTEM_TTF_CANDIDATES", ()):
            res3 = font_manager.resolve_best_chinese_font(
                required_texts=["你好……！"],
                bundled_candidates=[(subset_bundled, "Subset")],
                prefer_ttf_only=True,
                allow_download=False,
                fonts_dir=only_ttc_cache,
            )
            self.assertIsNotNone(res3)
            self.assertEqual(res3.path, subset_bundled)

    def test_ensure_complete_chinese_font_sha256_pinning(self):
        cache_dir = os.path.join(self.tmp, "dl_cache")
        os.makedirs(cache_dir)
        good_ttf = build_minimal_ttf(font_manager.CORE_GLYPH_PROBE)
        good_sha = hashlib.sha256(good_ttf).hexdigest().lower()

        def _fake_turbo_ok(_urls, dest, expected_sha256=None, **_kwargs):
            with open(dest, "wb") as f:
                f.write(good_ttf)
            return expected_sha256 == good_sha

        with (
            mock.patch.object(font_manager, "COMPLETE_FONT_SHA256", good_sha),
            mock.patch("30_src.turbo_dl.download_with_33turbo", side_effect=_fake_turbo_ok) as m_dl,
        ):
            p = font_manager.ensure_complete_chinese_font(fonts_dir=cache_dir)
            self.assertIsNotNone(p)
            self.assertTrue(os.path.isfile(p))
            self.assertEqual(m_dl.call_count, 1)
            # 第二次命中缓存不再触发下载
            p2 = font_manager.ensure_complete_chinese_font(fonts_dir=cache_dir)
            self.assertEqual(p2, p)
            self.assertEqual(m_dl.call_count, 1)

        # SHA-256 不匹配必须拒收并清理
        bad_dir = os.path.join(self.tmp, "bad_dl_cache")
        os.makedirs(bad_dir)

        def _fake_turbo_tampered(_urls, dest, **_kwargs):
            with open(dest, "wb") as f:
                f.write(b"TAMPERED")
            return True

        with (
            mock.patch.object(font_manager, "COMPLETE_FONT_SHA256", good_sha),
            mock.patch("30_src.turbo_dl.download_with_33turbo", side_effect=_fake_turbo_tampered),
        ):
            p_bad = font_manager.ensure_complete_chinese_font(fonts_dir=bad_dir)
            self.assertIsNone(p_bad)
            self.assertFalse(os.path.exists(os.path.join(bad_dir, font_manager.COMPLETE_FONT_FILENAME)))

    def test_apply_cmap_fallback_replacements(self):
        # 全字库时零改动
        full_cps = frozenset(ord(c) for c in "嗯…！～♥♡・⋯!~★☆·")
        txt = "嗯…！～♥♡・"
        out, n = font_manager.apply_cmap_fallback_replacements(txt, full_cps)
        self.assertEqual(out, txt)
        self.assertEqual(n, 0)

        # 缺字子集字体时精确等形替换
        sub_cps = frozenset(ord(c) for c in "嗯⋯!~★☆·")
        out2, n2 = font_manager.apply_cmap_fallback_replacements(txt, sub_cps)
        self.assertEqual(out2, "嗯⋯!~★☆·")
        self.assertEqual(n2, 6)

        # 若连 ⋯ 也没有则回退为 ...
        ascii_cps = frozenset(ord(c) for c in "嗯.!~*")
        out3, n3 = font_manager.apply_cmap_fallback_replacements("嗯…！～♥♡", ascii_cps)
        self.assertEqual(out3, "嗯...!~**")
        self.assertEqual(n3, 5)


if __name__ == "__main__":
    unittest.main()
