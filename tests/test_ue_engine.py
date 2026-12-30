# -*- coding: utf-8 -*-
"""Unreal Engine 4/5 第一期（纯 Python .locres/.pak）与第二期（repak/AES）单元测试（100% 合成数据，零联网）。"""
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

ue_locres = importlib.import_module("30_src.ue_locres")
ue_pak = importlib.import_module("30_src.ue_pak")
ue_repak = importlib.import_module("30_src.ue_repak")
ue_uasset = importlib.import_module("30_src.ue_uasset")
font_manager = importlib.import_module("30_src.font_manager")
extractor = importlib.import_module("30_src.extractor")
patcher = importlib.import_module("30_src.patcher")


def _pack_custom_pak(
    files: dict[str, bytes],
    out_path: str,
    *,
    version: int = 8,
    is_v8a: bool = False,
    compression_method: str = "",
    compress_zlib: bool = False,
    block_size: int = 0,
    encrypted_index: bool = False,
    mount_point: str = "../../../",
) -> str:
    """构造合成 UE .pak（支持 V4 / V8A / V8B / V11、单/多块 Zlib、压缩方法表与加密索引标记）。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    comp_methods = [compression_method] if compression_method else []
    comp_idx = 1 if compression_method else 0

    def _pack_entry(offset: int, csz: int, usz: int, sha1: bytes, c_idx: int, blocks: list[tuple[int, int]], blk_sz: int = 0) -> bytes:
        buf = bytearray(struct.pack("<qqq", offset, csz, usz))
        buf.extend(bytes([c_idx]) if is_v8a else struct.pack("<I", c_idx))
        buf.extend(sha1)
        if c_idx != 0:
            buf.extend(struct.pack("<I", len(blocks)))
            for bs, be in blocks:
                buf.extend(struct.pack("<qq", bs, be))
        buf.extend(struct.pack("<BI", 0, blk_sz if c_idx != 0 else 0))
        return bytes(buf)

    payload = bytearray()
    records: list[tuple[str, int, int, int, bytes, int, list[tuple[int, int]], int]] = []
    for rel, raw in sorted(files.items()):
        entry_off = len(payload)
        if compress_zlib and comp_idx != 0:
            eff_blk = block_size if block_size > 0 else max(len(raw), 1)
            chunks = [raw[i : i + eff_blk] for i in range(0, len(raw), eff_blk)] if raw else [b""]
            comp_chunks = [zlib.compress(ch) for ch in chunks]
            comp_blob = b"".join(comp_chunks)
            hdr_dummy = _pack_entry(0, len(comp_blob), len(raw), b"\x00" * 20, comp_idx, [(0, 0)] * len(comp_chunks), eff_blk)
            cur = len(hdr_dummy) if version >= 7 else (entry_off + len(hdr_dummy))
            blocks: list[tuple[int, int]] = []
            for cc in comp_chunks:
                blocks.append((cur, cur + len(cc)))
                cur += len(cc)
            sha1 = hashlib.sha1(comp_blob).digest()
            payload.extend(_pack_entry(0, len(comp_blob), len(raw), sha1, comp_idx, blocks, eff_blk))
            payload.extend(comp_blob)
            records.append((rel, entry_off, len(comp_blob), len(raw), sha1, comp_idx, blocks, eff_blk))
        else:
            sha1 = hashlib.sha1(raw).digest()
            blks = [(0, len(raw))] if comp_idx else []
            payload.extend(_pack_entry(0, len(raw), len(raw), sha1, comp_idx, blks, len(raw) if comp_idx else 0))
            payload.extend(raw)
            records.append((rel, entry_off, len(raw), len(raw), sha1, comp_idx, blks, len(raw) if comp_idx else 0))

    index_offset = len(payload)
    fdi_bytes = b""
    fdi_offset = 0
    if version <= 9:
        idx = bytearray(ue_locres.pack_fstring(mount_point))
        idx.extend(struct.pack("<I", len(records)))
        for rel, off, csz, usz, sha1, c_idx, blks, bsz in records:
            idx.extend(ue_locres.pack_fstring(rel))
            idx.extend(_pack_entry(off, csz, usz, sha1, c_idx, blks, bsz))
    else:
        enc_entries = bytearray()
        dir_map: dict[str, list[tuple[str, int]]] = {}
        for rel, off, csz, usz, _sha1, c_idx, _blks, _bsz in records:
            enc_off = len(enc_entries)
            flags = (1 << 31) | (1 << 30) | (1 << 29) | ((c_idx & 0x3F) << 23)
            enc_entries.extend(struct.pack("<I", flags))
            enc_entries.extend(struct.pack("<II", off, usz))
            if c_idx != 0:
                enc_entries.extend(struct.pack("<I", csz))
            if "/" in rel:
                d_part, f_part = rel.rsplit("/", 1)
                d_key = d_part + "/"
            else:
                d_key, f_part = "/", rel
            dir_map.setdefault(d_key, []).append((f_part, enc_off))

        fdi = bytearray(struct.pack("<I", len(dir_map)))
        for d_key, flist in dir_map.items():
            fdi.extend(ue_locres.pack_fstring(d_key))
            fdi.extend(struct.pack("<I", len(flist)))
            for f_part, e_off in flist:
                fdi.extend(ue_locres.pack_fstring(f_part))
                fdi.extend(struct.pack("<i", e_off))
        fdi_bytes = bytes(fdi)

        idx_body = bytearray(ue_locres.pack_fstring(mount_point))
        idx_body.extend(struct.pack("<IQI", len(records), 0, 0))  # num_entries, seed, has_phi=0
        idx_body.extend(struct.pack("<I", 1))  # has_fdi=1
        fdi_desc_pos = len(idx_body)
        idx_body.extend(struct.pack("<qq", 0, len(fdi_bytes)) + hashlib.sha1(fdi_bytes).digest())
        idx_body.extend(struct.pack("<I", len(enc_entries)))
        idx_body.extend(enc_entries)
        idx_body.extend(struct.pack("<I", 0))  # legacy_cnt=0
        fdi_offset = index_offset + len(idx_body)
        struct.pack_into("<q", idx_body, fdi_desc_pos, fdi_offset)
        idx = idx_body

    footer = bytearray()
    if version >= 7:
        footer.extend(b"\x00" * 16)
    footer.append(1 if encrypted_index else 0)
    footer.extend(struct.pack("<I", ue_pak.PAK_MAGIC))
    footer.extend(struct.pack("<Iqq", version, index_offset, len(idx)))
    footer.extend(hashlib.sha1(idx).digest())
    if version >= 8:
        slots = 4 if is_v8a else 5
        for i in range(slots):
            nm = comp_methods[i].encode("ascii") if i < len(comp_methods) else b""
            footer.extend(nm.ljust(32, b"\x00"))

    with open(out_path, "wb") as wf:
        wf.write(payload)
        wf.write(idx)
        if fdi_bytes:
            wf.write(fdi_bytes)
        wf.write(footer)
    return out_path


class TestUEEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_ue_")
        self._old_no_font = os.environ.get("LGT_NO_FONT_DOWNLOAD")
        self._old_no_repak = os.environ.get("LGT_NO_REPAK_DOWNLOAD")
        os.environ["LGT_NO_FONT_DOWNLOAD"] = "1"
        os.environ["LGT_NO_REPAK_DOWNLOAD"] = "1"

    def tearDown(self):
        for key, old in (("LGT_NO_FONT_DOWNLOAD", self._old_no_font), ("LGT_NO_REPAK_DOWNLOAD", self._old_no_repak)):
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_sample_doc(self, version: int) -> ue_locres.LocresDocument:
        return ue_locres.LocresDocument(
            version=version,
            namespaces=[
                ue_locres.LocresNamespace(
                    name="UI",
                    name_hash=0x11223344,
                    entries=[
                        ue_locres.LocresEntry(key="StartBtn", text="Start Game", source_hash=0xAABBCCDD, key_hash=0x01020304),
                        ue_locres.LocresEntry(key="DupBtn", text="Start Game", source_hash=0xAABBCCDD, key_hash=0x05060708),
                        ue_locres.LocresEntry(key="EmptyKey", text="", source_hash=0, key_hash=0x090A0B0C),
                    ],
                ),
                ue_locres.LocresNamespace(
                    name="Dialogue",
                    name_hash=0x55667788,
                    entries=[
                        ue_locres.LocresEntry(key="Line01", text="你好，世界！\n欢迎回来。", source_hash=0xDEADBEEF, key_hash=0x12345678),
                    ],
                ),
            ],
        )

    def _write_zh(self, mapping: dict[str, str]) -> str:
        p = os.path.join(self.tmp, "zh.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(mapping, f, ensure_ascii=False)
        return p

    def test_locres_v0_v1_v2_v3_roundtrip(self):
        for ver in (0, 1, 2, 3):
            doc = self._make_sample_doc(ver)
            blob = ue_locres.build_locres(doc)
            parsed = ue_locres.parse_locres(blob)
            self.assertEqual(parsed.version, ver)
            self.assertEqual(parsed.entry_count, 4)
            self.assertEqual(parsed.namespaces[0].name, "UI")
            self.assertEqual(parsed.namespaces[0].entries[0].text, "Start Game")
            self.assertEqual(parsed.namespaces[0].entries[1].text, "Start Game")
            self.assertEqual(parsed.namespaces[0].entries[2].text, "")
            self.assertEqual(parsed.namespaces[1].entries[0].text, "你好，世界！\n欢迎回来。")
            if ver >= 2:
                self.assertEqual(parsed.namespaces[0].name_hash, 0x11223344)
                self.assertEqual(parsed.namespaces[0].entries[0].key_hash, 0x01020304)
                self.assertEqual(parsed.namespaces[1].entries[0].source_hash, 0xDEADBEEF)

    def test_pak_v4_v8a_v8b_v11_read_and_write_roundtrip(self):
        sample_loc = ue_locres.build_locres(self._make_sample_doc(2))
        files = {"Demo/Content/Localization/Game/en/Game.locres": sample_loc}

        for label, kw in (
            ("v4_none", {"version": 4}),
            ("v8a_none", {"version": 8, "is_v8a": True}),
            ("v8b_none", {"version": 8, "is_v8a": False}),
            ("v11_none", {"version": 11}),
            ("v8b_zlib", {"version": 8, "compression_method": "Zlib", "compress_zlib": True}),
            ("v11_zlib", {"version": 11, "compression_method": "Zlib", "compress_zlib": True}),
        ):
            fp = os.path.join(self.tmp, f"{label}.pak")
            _pack_custom_pak(files, fp, **kw)
            arch = ue_pak.read_pak_index(fp)
            self.assertFalse(arch.index_encrypted, label)
            self.assertEqual(len(arch.entries), 1, label)
            got = ue_pak.read_pak_entry_bytes(fp, arch, arch.entries[0])
            self.assertEqual(got, sample_loc, label)

        # 纯 Python V8B 写入往返
        out_p = os.path.join(self.tmp, "patch_P.pak")
        ue_pak.write_ue_patch_pak(files, out_p)
        arch_out = ue_pak.read_pak_index(out_p)
        self.assertEqual(arch_out.footer.version, 8)
        self.assertEqual(arch_out.mount_point, "../../../")
        self.assertEqual(ue_pak.read_pak_entry_bytes(out_p, arch_out, arch_out.entries[0]), sample_loc)

    def test_preflight_tiers(self):
        loc_blob = ue_locres.build_locres(self._make_sample_doc(2))

        # T1 pure python
        g1 = os.path.join(self.tmp, "g_t1")
        _pack_custom_pak(
            {"MyGame/Content/Localization/Game/en/Game.locres": loc_blob},
            os.path.join(g1, "MyGame", "Content", "Paks", "MyGame-Windows.pak"),
        )
        r1 = ue_pak.inspect_unreal_project(g1)
        self.assertEqual(r1.support_tier, "T1_PURE_PYTHON")

        # T2 needs repak (Oodle)
        g2 = os.path.join(self.tmp, "g_t2_oodle")
        _pack_custom_pak(
            {"MyGame/Content/Localization/Game/en/Game.locres": loc_blob},
            os.path.join(g2, "MyGame", "Content", "Paks", "MyGame-Windows.pak"),
            version=8,
            compression_method="Oodle",
        )
        r2 = ue_pak.inspect_unreal_project(g2)
        self.assertEqual(r2.support_tier, "T2_NEEDS_REPAK")

        # T2 needs AES key
        g3 = os.path.join(self.tmp, "g_t2_aes")
        _pack_custom_pak(
            {"MyGame/Content/Localization/Game/en/Game.locres": loc_blob},
            os.path.join(g3, "MyGame", "Content", "Paks", "MyGame-Windows.pak"),
            version=11,
            encrypted_index=True,
        )
        r3 = ue_pak.inspect_unreal_project(g3)
        self.assertEqual(r3.support_tier, "T2_NEEDS_AES_KEY")
        with self.assertRaises(RuntimeError):
            extractor.resolve_extractable_game_dir(g3)

        # T3 no locres (with IoStore marker)
        g4 = os.path.join(self.tmp, "g_t3")
        _pack_custom_pak(
            {"MyGame/Content/Maps/Main.umap": b"UMAP"},
            os.path.join(g4, "MyGame", "Content", "Paks", "MyGame-Windows.pak"),
        )
        with open(os.path.join(g4, "MyGame", "Content", "Paks", "MyGame-Windows.utoc"), "wb") as f:
            f.write(b"UTOC")
        r4 = ue_pak.inspect_unreal_project(g4)
        self.assertEqual(r4.support_tier, "T3_NO_LOCRES")
        self.assertTrue(r4.has_iostore)

        # T4 signed (.sig)
        g5 = os.path.join(self.tmp, "g_t4")
        p5 = os.path.join(g5, "MyGame", "Content", "Paks", "MyGame-Windows.pak")
        _pack_custom_pak({"MyGame/Content/Localization/Game/en/Game.locres": loc_blob}, p5)
        with open(os.path.splitext(p5)[0] + ".sig", "wb") as f:
            f.write(b"SIG")
        r5 = ue_pak.inspect_unreal_project(g5)
        self.assertEqual(r5.support_tier, "T4_SIGNED_OR_BLOCKED")
        with self.assertRaises(RuntimeError):
            extractor.resolve_extractable_game_dir(g5)

    def test_ue_t1_pak_full_lifecycle_with_font_override(self):
        from tests.test_font_manager import build_minimal_ttf

        g = os.path.join(self.tmp, "ue_t1_full")
        paks_dir = os.path.join(g, "SampleGame", "Content", "Paks")
        base_pak = os.path.join(paks_dir, "SampleGame-Windows.pak")
        cache_fonts = os.path.join(self.tmp, "cache_fonts")
        os.makedirs(cache_fonts)
        ttf_bytes = build_minimal_ttf(font_manager.CORE_GLYPH_PROBE + "开始游戏你好世界")
        with open(os.path.join(cache_fonts, font_manager.COMPLETE_FONT_FILENAME), "wb") as f:
            f.write(ttf_bytes)

        loc_en = ue_locres.build_locres(self._make_sample_doc(2))
        loc_ja = ue_locres.build_locres(
            ue_locres.LocresDocument(
                version=2,
                namespaces=[ue_locres.LocresNamespace(name="UI", entries=[ue_locres.LocresEntry("StartBtn", "ゲーム開始", 1, 2)])],
            )
        )
        _pack_custom_pak(
            {
                "SampleGame/Content/Localization/Game/en/Game.locres": loc_en,
                "SampleGame/Content/Localization/Game/ja/Game.locres": loc_ja,
                "Engine/Content/Slate/Fonts/DroidSansFallback.ttf": build_minimal_ttf("AB"),
            },
            base_pak,
        )
        orig_base = open(base_pak, "rb").read()

        self.assertEqual(extractor.detect_extractable_engine(g), "unreal")
        self.assertEqual(patcher.detect_game_engine(g)[0], "unreal")

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "ue_ext.json"))
        self.assertEqual(res.engine, "unreal")
        with open(res.out_json_path, encoding="utf-8") as rf:
            items = json.load(rf)
        self.assertIn("Start Game", items)
        self.assertNotIn("ゲーム開始", items)  # 多语种优先提取主语种 en

        zh_p = self._write_zh({"Start Game": "开始游戏"})
        with mock.patch.object(font_manager, "CUSTOM_FONT_DIR", cache_fonts):
            eng, msg = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "unreal")
        self.assertIn("覆盖 1 个字体挂点", msg)

        # 原 pak 零改动
        with open(base_pak, "rb") as rf:
            self.assertEqual(rf.read(), orig_base)

        mod_pak = os.path.join(paks_dir, "~mods", ue_pak._PATCH_PAK_NAME)
        self.assertTrue(os.path.isfile(mod_pak))
        mod_arch = ue_pak.read_pak_index(mod_pak)
        by_path = {e.path: e for e in mod_arch.entries}
        self.assertIn("SampleGame/Content/Localization/Game/en/Game.locres", by_path)
        self.assertIn("Engine/Content/Slate/Fonts/DroidSansFallback.ttf", by_path)

        patched_loc = ue_locres.parse_locres(
            ue_pak.read_pak_entry_bytes(mod_pak, mod_arch, by_path["SampleGame/Content/Localization/Game/en/Game.locres"])
        )
        self.assertEqual(patched_loc.namespaces[0].entries[0].text, "开始游戏")
        self.assertEqual(patched_loc.namespaces[0].entries[1].text, "开始游戏")
        patched_font = ue_pak.read_pak_entry_bytes(
            mod_pak, mod_arch, by_path["Engine/Content/Slate/Fonts/DroidSansFallback.ttf"]
        )
        self.assertEqual(patched_font, ttf_bytes)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "unreal")
        self.assertFalse(os.path.exists(mod_pak))
        self.assertFalse(os.path.exists(os.path.join(paks_dir, "~mods")))
        self.assertFalse(os.path.exists(os.path.join(g, "zh_patch_manifest.json")))

    def test_ue_loose_locres_full_lifecycle(self):
        g = os.path.join(self.tmp, "ue_loose")
        loc_fp = os.path.join(g, "MyProj", "Content", "Localization", "Game", "en", "Game.locres")
        os.makedirs(os.path.dirname(loc_fp))
        orig_blob = ue_locres.build_locres(self._make_sample_doc(3))
        with open(loc_fp, "wb") as f:
            f.write(orig_blob)

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "ue_loose.json"))
        self.assertEqual(res.engine, "unreal")
        zh_p = self._write_zh({"Start Game": "开始冒险"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "unreal")
        with open(loc_fp, "rb") as rf:
            parsed = ue_locres.parse_locres(rf.read())
        self.assertEqual(parsed.version, 3)
        self.assertEqual(parsed.namespaces[0].entries[0].text, "开始冒险")

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "unreal")
        with open(loc_fp, "rb") as rf:
            self.assertEqual(rf.read(), orig_blob)

    def test_ue_repak_sha256_pinning_and_t2_mock_flow(self):
        tdir = os.path.join(self.tmp, "tools")
        os.makedirs(tdir)
        fake_exe = b"MZ_FAKE_REPAK"
        fake_exe_sha = hashlib.sha256(fake_exe).hexdigest().lower()

        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("repak.exe", fake_exe)
        fake_zip = zbuf.getvalue()
        fake_zip_sha = hashlib.sha256(fake_zip).hexdigest().lower()

        def _fake_turbo_ok(_urls, dest, expected_sha256=None, **_kw):
            with open(dest, "wb") as f:
                f.write(fake_zip)
            return expected_sha256 == fake_zip_sha

        old_env = os.environ.pop("LGT_NO_REPAK_DOWNLOAD", None)
        try:
            with (
                mock.patch.object(ue_repak, "REPAK_ZIP_SHA256", fake_zip_sha),
                mock.patch.object(ue_repak, "REPAK_EXE_SHA256", fake_exe_sha),
                mock.patch("30_src.turbo_dl.download_with_33turbo", side_effect=_fake_turbo_ok),
            ):
                got = ue_repak.ensure_repak_exe(tools_dir=tdir)
                self.assertEqual(got, os.path.join(tdir, "repak.exe"))

            # 篡改 zip 必须拒收
            bad_tdir = os.path.join(self.tmp, "tools_bad")
            with (
                mock.patch.object(ue_repak, "REPAK_ZIP_SHA256", fake_zip_sha),
                mock.patch.object(ue_repak, "REPAK_EXE_SHA256", fake_exe_sha),
                mock.patch("30_src.turbo_dl.download_with_33turbo", side_effect=lambda _u, d, **_kw: open(d, "wb").write(b"BAD") or True),
            ):
                self.assertIsNone(ue_repak.ensure_repak_exe(tools_dir=bad_tdir))
        finally:
            if old_env is not None:
                os.environ["LGT_NO_REPAK_DOWNLOAD"] = old_env

        # Mocked T2 encrypted AES extraction: key must never appear in logs
        g = os.path.join(self.tmp, "ue_aes_mock")
        _pack_custom_pak(
            {"Game/Content/Localization/Game/en/Game.locres": b"ENC"},
            os.path.join(g, "Game", "Content", "Paks", "Game-Windows.pak"),
            version=11,
            encrypted_index=True,
        )
        secret_key = "0x" + "AB" * 32
        loc_plain = ue_locres.build_locres(self._make_sample_doc(2))
        logs: list[str] = []
        with (
            mock.patch.object(ue_repak, "find_existing_repak", return_value="mock_repak.exe"),
            mock.patch.object(ue_repak, "ensure_repak_exe", return_value="mock_repak.exe"),
            mock.patch.object(ue_repak, "repak_list", return_value=["Game/Content/Localization/Game/en/Game.locres"]),
            mock.patch.object(ue_repak, "repak_get_bytes", return_value=loc_plain),
        ):
            res = extractor.extract_from_game_dir(
                g, out_json_path=os.path.join(self.tmp, "ue_aes.json"), log_cb=logs.append, aes_key=secret_key
            )
            self.assertEqual(res.engine, "unreal")
            self.assertGreater(res.extracted_count, 0)
        for ln in logs:
            self.assertNotIn(secret_key, ln)

    def test_pak_multiblock_zlib_entry_over_128_bytes(self):
        big_entries = [
            ue_locres.LocresEntry(
                key=f"K{i:05d}",
                text=f"Sample dialog line {i:05d} with varied text payload for multi-block testing.",
                source_hash=i,
                key_hash=i + 1,
            )
            for i in range(9000)
        ]
        big_doc = ue_locres.LocresDocument(
            version=2,
            namespaces=[ue_locres.LocresNamespace(name="Story", name_hash=0x10203040, entries=big_entries)],
        )
        big_blob = ue_locres.build_locres(big_doc)
        self.assertGreater(len(big_blob), 640 * 1024)

        for label, ver in (("v4_mb", 4), ("v11_mb", 11)):
            fp = os.path.join(self.tmp, f"{label}.pak")
            _pack_custom_pak(
                {"Demo/Content/Localization/Game/en/Game.locres": big_blob},
                fp,
                version=ver,
                compression_method="Zlib",
                compress_zlib=True,
                block_size=65536,
            )
            arch = ue_pak.read_pak_index(fp)
            self.assertEqual(len(arch.entries), 1, label)
            got = ue_pak.read_pak_entry_bytes(fp, arch, arch.entries[0])
            self.assertEqual(got, big_blob, label)
            parsed = ue_locres.parse_locres(got)
            self.assertEqual(parsed.entry_count, 9000, label)

    def test_preflight_engine_only_locres_classified_as_t3_and_skipped(self):
        eng_doc = ue_locres.LocresDocument(
            version=2,
            namespaces=[
                ue_locres.LocresNamespace(
                    name="EngineCore",
                    entries=[ue_locres.LocresEntry(key="Err", text="Engine Internal Error", source_hash=1, key_hash=2)],
                )
            ],
        )
        eng_blob = ue_locres.build_locres(eng_doc)
        game_blob = ue_locres.build_locres(self._make_sample_doc(2))

        g_eng_only = os.path.join(self.tmp, "g_eng_only")
        _pack_custom_pak(
            {
                "Engine/Content/Localization/Engine/en/Engine.locres": eng_blob,
                "Engine/Plugins/Online/OnlineSubsystem/Content/Localization/OnlineSubsystem/en/OnlineSubsystem.locres": eng_blob,
            },
            os.path.join(g_eng_only, "MyGame", "Content", "Paks", "pakchunk0-Windows.pak"),
            version=4,
            compression_method="Zlib",
            compress_zlib=True,
        )
        rep = ue_pak.inspect_unreal_project(g_eng_only)
        self.assertEqual(rep.support_tier, "T3_NO_LOCRES")
        self.assertEqual(len(rep.locres_files), 0)
        self.assertEqual(len(rep.engine_locres_files), 2)
        self.assertIn("引擎内置", rep.summary)
        with self.assertRaises(RuntimeError):
            extractor.resolve_extractable_game_dir(g_eng_only)

        g_mixed = os.path.join(self.tmp, "g_mixed")
        _pack_custom_pak(
            {
                "Engine/Content/Localization/Engine/en/Engine.locres": eng_blob,
                "MyGame/Content/Localization/Game/en/Game.locres": game_blob,
            },
            os.path.join(g_mixed, "MyGame", "Content", "Paks", "pakchunk0-Windows.pak"),
        )
        rep_m = ue_pak.inspect_unreal_project(g_mixed)
        self.assertEqual(rep_m.support_tier, "T1_PURE_PYTHON")
        self.assertEqual(len(rep_m.locres_files), 1)
        self.assertEqual(len(rep_m.engine_locres_files), 1)
        res = extractor.extract_from_game_dir(g_mixed, out_json_path=os.path.join(self.tmp, "mixed.json"))
        with open(res.out_json_path, encoding="utf-8") as rf:
            items = json.load(rf)
        self.assertIn("Start Game", items)
        self.assertNotIn("Engine Internal Error", items)

    def test_ue_v4_pak_writes_v4_patch_and_overrides_zlib_ufont(self):
        from tests.test_font_manager import build_minimal_ttf

        g = os.path.join(self.tmp, "ue_v4_full")
        paks_dir = os.path.join(g, "OldGame", "Content", "Paks")
        base_pak = os.path.join(paks_dir, "pakchunk0-WindowsNoEditor.pak")
        cache_fonts = os.path.join(self.tmp, "cache_fonts_v4")
        os.makedirs(cache_fonts)
        zh_ttf = build_minimal_ttf(font_manager.CORE_GLYPH_PROBE + "开始游戏")
        with open(os.path.join(cache_fonts, font_manager.COMPLETE_FONT_FILENAME), "wb") as f:
            f.write(zh_ttf)

        orig_ufont = build_minimal_ttf("AB") + b"\x00" * (330 * 1024)
        loc_en = ue_locres.build_locres(self._make_sample_doc(1))
        _pack_custom_pak(
            {
                "OldGame/Content/Localization/Game/en/Game.locres": loc_en,
                "OldGame/Content/Fonts/MainUI.ufont": orig_ufont,
            },
            base_pak,
            version=4,
            compression_method="Zlib",
            compress_zlib=True,
            block_size=65536,
        )

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "ue_v4.json"))
        self.assertEqual(res.engine, "unreal")
        zh_p = self._write_zh({"Start Game": "开始游戏"})
        with mock.patch.object(font_manager, "CUSTOM_FONT_DIR", cache_fonts):
            eng, msg = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "unreal")
        self.assertIn("覆盖 1 个字体挂点", msg)

        mod_pak = os.path.join(paks_dir, "~mods", ue_pak._PATCH_PAK_NAME)
        mod_arch = ue_pak.read_pak_index(mod_pak)
        self.assertEqual(mod_arch.footer.version, 4)
        by_path = {e.path: e for e in mod_arch.entries}
        self.assertIn("OldGame/Content/Fonts/MainUI.ufont", by_path)
        self.assertEqual(
            ue_pak.read_pak_entry_bytes(mod_pak, mod_arch, by_path["OldGame/Content/Fonts/MainUI.ufont"]),
            zh_ttf,
        )
        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "unreal")
        self.assertFalse(os.path.exists(mod_pak))

    @staticmethod
    def _build_synthetic_uasset_pair(
        names: list[str],
        uexp_body: bytes,
        *,
        exp_cnt: int = 1,
        fv4: int = 0,
        legacy_ver: int = -7,
    ) -> tuple[bytes, bytes]:
        """构造最小合法 cooked UE4 .uasset/.uexp 对（含 BulkDataStartOffset 与 Export 表）。"""
        name_tbl = bytearray()
        for nm in names:
            name_tbl.extend(ue_locres.pack_fstring(nm))
            if fv4 == 0 or fv4 >= 504:
                name_tbl.extend(b"\x00\x00\x00\x00")

        hdr = bytearray()
        hdr.extend(struct.pack("<Ii", ue_uasset.PACKAGE_FILE_TAG, legacy_ver))
        if legacy_ver != -4:
            hdr.extend(struct.pack("<i", 0))
        hdr.extend(struct.pack("<ii", fv4, 0))
        if legacy_ver <= -2:
            hdr.extend(struct.pack("<i", 0))  # n_custom
        tot_hdr_pos = len(hdr)
        hdr.extend(struct.pack("<i", 0))
        hdr.extend(ue_locres.pack_fstring("None"))
        hdr.extend(struct.pack("<I", 0x80040000))  # PackageFlags
        name_desc_pos = len(hdr)
        hdr.extend(struct.pack("<ii", len(names), 0))
        hdr.extend(struct.pack("<ii", 0, 0))  # GatherableTextData
        exp_desc_pos = len(hdr)
        hdr.extend(struct.pack("<ii", exp_cnt, 0))
        hdr.extend(struct.pack("<ii", 0, 0))  # ImportCount/Offset
        hdr.extend(b"\x00" * 16)
        bd_pos = len(hdr)
        hdr.extend(struct.pack("<q", 0))
        hdr.extend(b"\x00" * 12)

        name_off = len(hdr)
        struct.pack_into("<ii", hdr, name_desc_pos, len(names), name_off)
        hdr.extend(name_tbl)

        exp_off = len(hdr)
        struct.pack_into("<ii", hdr, exp_desc_pos, exp_cnt, exp_off)
        exp_size = 72
        hdr.extend(b"\x00" * (exp_size * exp_cnt))

        ua_len = len(hdr)
        ux = uexp_body + struct.pack("<I", ue_uasset.PACKAGE_FILE_TAG)
        serial_size = len(ux) - 4
        serial_offset = ua_len
        bulk_offset = ua_len + serial_size

        struct.pack_into("<i", hdr, tot_hdr_pos, ua_len)
        struct.pack_into("<q", hdr, bd_pos, bulk_offset)
        if exp_cnt >= 1:
            struct.pack_into("<qq", hdr, exp_off + 28, serial_size, serial_offset)
        return bytes(hdr), ux

    @staticmethod
    def _build_ftext_bytes(namespace: str, guid_key: str, source: str) -> bytes:
        return (
            struct.pack("<IB", 0, 0)
            + ue_locres.pack_fstring(namespace)
            + ue_locres.pack_fstring(guid_key)
            + ue_locres.pack_fstring(source)
        )

    @classmethod
    def _build_dialogue_wave_pair(cls, spoken_text: str) -> tuple[bytes, bytes]:
        names = ["DialogueWave", "SpokenText", "StrProperty", "None"]
        val = ue_locres.pack_fstring(spoken_text)
        uexp_body = (
            struct.pack("<QQqB", 1, 2, len(val), 0)
            + val
            + struct.pack("<Q", 3)
        )
        return cls._build_synthetic_uasset_pair(names, uexp_body)

    def test_ue_str_crc32_and_locmeta(self):
        self.assertEqual(ue_uasset.ue_str_crc32("Start Game"), ue_uasset.ue_str_crc32("Start Game"))
        self.assertNotEqual(ue_uasset.ue_str_crc32("Start Game"), ue_uasset.ue_str_crc32("Start game"))
        h_zh = ue_uasset.ue_str_crc32("你好，世界")
        self.assertTrue(0 <= h_zh <= 0xFFFFFFFF)
        meta = ue_uasset.build_locmeta("en", "Game")
        self.assertTrue(meta.startswith(ue_uasset.LOCMETA_MAGIC + b"\x00"))
        cult, pos = ue_locres.read_fstring(meta, 17)
        rel, _ = ue_locres.read_fstring(meta, pos)
        self.assertEqual(cult, "en")
        self.assertEqual(rel, "en/Game.locres")

    def test_normalize_pak_virtual_path(self):
        self.assertEqual(
            ue_uasset.normalize_pak_virtual_path("../../../", "SampleGame/Content/UI/Menu.uasset"),
            "SampleGame/Content/UI/Menu.uasset",
        )
        self.assertEqual(
            ue_uasset.normalize_pak_virtual_path("../../../SampleGame/Content/", "Audio/Line_Dialogue.uasset"),
            "SampleGame/Content/Audio/Line_Dialogue.uasset",
        )
        self.assertEqual(
            ue_uasset.normalize_pak_virtual_path("../../../SampleGame/Content/", "SampleGame/Content/Audio/Line.uasset"),
            "SampleGame/Content/Audio/Line.uasset",
        )

    def test_uasset_ftext_and_dialogue_wave_patch_roundtrip(self):
        widget_body = (
            self._build_ftext_bytes("", "0123456789ABCDEF0123456789ABCDEF", "A")
            + self._build_ftext_bytes("", "11111111222222223333333344444444", "v1.0")
            + self._build_ftext_bytes("", "55555555666666667777777788888888", "DemoHandler")
            + self._build_ftext_bytes("", "AAAABBBBCCCCDDDDEEEEFFFF00001111", "Start New Game")
            + self._build_ftext_bytes("Menu", "22223333444455556666777788889999", "Options")
        )
        hits = ue_uasset.scan_ftext_in_uexp(widget_body, asset_path="SampleGame/Content/UI/MainMenu.uasset")
        self.assertEqual([(h.namespace, h.source) for h in hits], [("", "Start New Game"), ("Menu", "Options")])

        orig_ua, orig_ux = self._build_dialogue_wave_pair("(This might be useful later.)")
        self.assertEqual(ue_uasset.extract_dialogue_wave_text(orig_ua, orig_ux), "(This might be useful later.)")
        patched = ue_uasset.patch_dialogue_wave_uasset_uexp(orig_ua, orig_ux, "（这之后可能有用。）")
        self.assertIsNotNone(patched)
        new_ua, new_ux = patched
        self.assertEqual(new_ux[-4:], struct.pack("<I", ue_uasset.PACKAGE_FILE_TAG))
        self.assertEqual(ue_uasset.extract_dialogue_wave_text(new_ua, new_ux), "（这之后可能有用。）")
        # 校验 SerialSize 与 BulkDataStartOffset 已同步更新
        hdr = ue_uasset.parse_uasset_header(new_ua)
        ss, so = struct.unpack_from("<qq", new_ua, hdr.exp_off + 28)
        self.assertEqual(ss, len(new_ux) - 4)
        self.assertEqual(so, len(new_ua))

    def test_ue_t3_uasset_full_lifecycle_split_chunks_with_font_override(self):
        from tests.test_font_manager import build_minimal_ttf

        g = os.path.join(self.tmp, "ue_t3_uasset_full")
        paks_dir = os.path.join(g, "SampleGame", "Content", "Paks")
        pak0 = os.path.join(paks_dir, "pakchunk0-WindowsNoEditor.pak")
        pak1 = os.path.join(paks_dir, "pakchunk1-WindowsNoEditor.pak")

        cache_fonts = os.path.join(self.tmp, "cache_fonts_t3")
        os.makedirs(cache_fonts)
        zh_ttf = build_minimal_ttf(font_manager.CORE_GLYPH_PROBE + "开始新游戏设置你好世界")
        with open(os.path.join(cache_fonts, font_manager.COMPLETE_FONT_FILENAME), "wb") as f:
            f.write(zh_ttf)

        eng_blob = ue_locres.build_locres(
            ue_locres.LocresDocument(
                version=1,
                namespaces=[ue_locres.LocresNamespace(name="Engine", entries=[ue_locres.LocresEntry("Err", "Internal Engine Msg")])],
            )
        )
        widget_body = (
            self._build_ftext_bytes("", "00000000000000000000000000000001", "A")
            + self._build_ftext_bytes("", "00000000000000000000000000000002", "v1.0")
            + self._build_ftext_bytes("", "AAAABBBBCCCCDDDDEEEEFFFF00001111", "Start New Game")
            + self._build_ftext_bytes("UI", "AAAABBBBCCCCDDDDEEEEFFFF00002222", "Settings")
        )
        w_ua, w_ux = self._build_synthetic_uasset_pair(["WidgetBlueprint", "TextProperty", "None"], widget_body)
        d_ua, d_ux = self._build_dialogue_wave_pair("Hello there, traveler.")
        orig_ufont = build_minimal_ttf("AB") + b"\x00" * (128 * 1024)

        _pack_custom_pak(
            {
                "Engine/Content/Localization/Engine/en/Engine.locres": eng_blob,
                "SampleGame/Config/DefaultGame.ini": b"[/Script/UnrealEd.ProjectPackagingSettings]\r\n+CulturesToStage=en\r\n",
                "SampleGame/Content/UI/MainMenu.uasset": w_ua,
                "SampleGame/Content/UI/MainMenu.uexp": w_ux,
                "SampleGame/Content/Fonts/MainUI.ufont": orig_ufont,
            },
            pak0,
            version=4,
            compression_method="Zlib",
            compress_zlib=True,
            block_size=65536,
            mount_point="../../../",
        )
        _pack_custom_pak(
            {
                "Audio/Line01_Dialogue.uasset": d_ua,
                "Audio/Line01_Dialogue.uexp": d_ux,
            },
            pak1,
            version=4,
            compression_method="Zlib",
            compress_zlib=True,
            mount_point="../../../SampleGame/Content/",
        )
        orig_pak0 = open(pak0, "rb").read()
        orig_pak1 = open(pak1, "rb").read()

        rep = ue_pak.inspect_unreal_project(g)
        self.assertEqual(rep.support_tier, "T3_UASSET_PATCHABLE")
        self.assertEqual(rep.uasset_ftext_count, 2)
        self.assertEqual(rep.dialogue_wave_count, 1)
        self.assertEqual(extractor.detect_extractable_engine(g), "unreal")

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "t3_ext.json"))
        self.assertEqual(res.engine, "unreal")
        with open(res.out_json_path, encoding="utf-8") as rf:
            items = json.load(rf)
        self.assertIn("Start New Game", items)
        self.assertIn("Settings", items)
        self.assertIn("Hello there, traveler.", items)
        self.assertNotIn("Internal Engine Msg", items)
        self.assertNotIn("v1.0", items)
        self.assertNotIn("A", items)

        zh_p = self._write_zh(
            {
                "Start New Game": "开始新游戏",
                "Settings": "设置",
                "Hello there, traveler.": "你好，旅人。",
            }
        )
        with mock.patch.object(font_manager, "CUSTOM_FONT_DIR", cache_fonts):
            eng, msg = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "unreal")
        self.assertIn("FText 2 条", msg)
        self.assertIn("DialogueWave 1 条", msg)
        self.assertIn("覆盖 1 个字体挂点", msg)

        with open(pak0, "rb") as rf:
            self.assertEqual(rf.read(), orig_pak0)
        with open(pak1, "rb") as rf:
            self.assertEqual(rf.read(), orig_pak1)

        mod_pak = os.path.join(paks_dir, "~mods", ue_pak._PATCH_PAK_NAME)
        mod_arch = ue_pak.read_pak_index(mod_pak)
        self.assertEqual(mod_arch.footer.version, 4)
        by_path = {e.path: e for e in mod_arch.entries}
        self.assertIn("SampleGame/Content/Localization/Game/Game.locmeta", by_path)
        self.assertIn("SampleGame/Content/Localization/Game/en/Game.locres", by_path)
        self.assertIn("SampleGame/Content/Localization/Game/zh-Hans/Game.locres", by_path)
        self.assertIn("SampleGame/Content/Audio/Line01_Dialogue.uasset", by_path)
        self.assertIn("SampleGame/Content/Audio/Line01_Dialogue.uexp", by_path)
        self.assertIn("SampleGame/Content/Fonts/MainUI.ufont", by_path)

        loc_doc = ue_locres.parse_locres(
            ue_pak.read_pak_entry_bytes(mod_pak, mod_arch, by_path["SampleGame/Content/Localization/Game/en/Game.locres"])
        )
        self.assertEqual(loc_doc.version, ue_locres.LOCRES_COMPACT)
        loc_map = {(ns.name, e.key): (e.text, e.source_hash) for ns in loc_doc.namespaces for e in ns.entries}
        self.assertEqual(loc_map[("", "AAAABBBBCCCCDDDDEEEEFFFF00001111")], ("开始新游戏", ue_uasset.ue_str_crc32("Start New Game")))
        self.assertEqual(loc_map[("UI", "AAAABBBBCCCCDDDDEEEEFFFF00002222")], ("设置", ue_uasset.ue_str_crc32("Settings")))

        p_ua = ue_pak.read_pak_entry_bytes(mod_pak, mod_arch, by_path["SampleGame/Content/Audio/Line01_Dialogue.uasset"])
        p_ux = ue_pak.read_pak_entry_bytes(mod_pak, mod_arch, by_path["SampleGame/Content/Audio/Line01_Dialogue.uexp"])
        self.assertEqual(ue_uasset.extract_dialogue_wave_text(p_ua, p_ux), "你好，旅人。")

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "unreal")
        self.assertFalse(os.path.exists(mod_pak))
        self.assertFalse(os.path.exists(os.path.join(paks_dir, "~mods")))


if __name__ == "__main__":
    unittest.main()
