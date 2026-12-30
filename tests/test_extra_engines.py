# -*- coding: utf-8 -*-
"""扩展游戏引擎与封包读写综合单元测试（纯合成数据，零隐私路径/真实游戏名）。"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import struct
import tempfile
import unittest

archive_readers = importlib.import_module("30_src.archive_readers")
extra_engines = importlib.import_module("30_src.extra_engines")
extractor = importlib.import_module("30_src.extractor")
patcher = importlib.import_module("30_src.patcher")


def _encode_ber(n: int) -> bytes:
    if n == 0:
        return b"\x00"
    parts = [n & 0x7F]
    n >>= 7
    while n > 0:
        parts.append((n & 0x7F) | 0x80)
        n >>= 7
    parts.reverse()
    return bytes(parts)


def _lcf_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return _encode_ber(len(b)) + b


def _lcf_chunk(cid: int, payload: bytes) -> bytes:
    return _encode_ber(cid) + _encode_ber(len(payload)) + payload


def _build_asar(files: dict[str, bytes], out_path: str) -> None:
    root: dict = {"files": {}}
    chunks: list[bytes] = []
    off = 0
    for rel, blob in files.items():
        parts = rel.split("/")
        cur = root
        for seg in parts[:-1]:
            cur = cur.setdefault("files", {}).setdefault(seg, {"files": {}})
        cur.setdefault("files", {})[parts[-1]] = {
            "offset": str(off),
            "size": len(blob),
            "integrity": archive_readers._asar_integrity(blob),
        }
        chunks.append(blob)
        off += len(blob)
    jb = json.dumps(root, separators=(",", ":")).encode("utf-8")
    padded = archive_readers._align4(len(jb))
    hp = struct.pack("<II", 4 + padded, len(jb)) + jb + b"\x00" * (padded - len(jb))
    sp = struct.pack("<II", 4, len(hp))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(sp)
        f.write(hp)
        for ch in chunks:
            f.write(ch)


def _build_rgssad_v1(files: dict[str, bytes], out_path: str) -> None:
    key = 0xDEADCAFE
    buf = bytearray(b"RGSSAD\x00\x01")
    for rel, blob in files.items():
        nb = rel.encode("utf-8")
        buf.extend(struct.pack("<I", len(nb) ^ key))
        key = (key * 7 + 3) & 0xFFFFFFFF
        for b in nb:
            buf.append(b ^ (key & 0xFF))
            key = (key * 7 + 3) & 0xFFFFFFFF
        buf.extend(struct.pack("<I", len(blob) ^ key))
        key = (key * 7 + 3) & 0xFFFFFFFF
        buf.extend(archive_readers._rgss_xor_payload(blob, key))
    with open(out_path, "wb") as f:
        f.write(buf)


def _build_rgss3a(files: dict[str, bytes], out_path: str, seed: int = 0x12345) -> None:
    tkey = (seed * 9 + 3) & 0xFFFFFFFF
    kb = struct.pack("<I", tkey)
    header = bytearray(b"RGSSAD\x00\x03" + struct.pack("<I", seed))
    table_len = sum(16 + len(k.encode("utf-8")) for k in files) + 4
    cur_off = len(header) + table_len
    payloads = bytearray()
    for idx, (rel, blob) in enumerate(files.items(), 1):
        nb = rel.encode("utf-8")
        fk = (0xA5A50000 + idx) & 0xFFFFFFFF
        header.extend(struct.pack("<IIII", cur_off ^ tkey, len(blob) ^ tkey, fk ^ tkey, len(nb) ^ tkey))
        header.extend(bytes(b ^ kb[i & 3] for i, b in enumerate(nb)))
        payloads.extend(archive_readers._rgss_xor_payload(blob, fk))
        cur_off += len(blob)
    header.extend(struct.pack("<I", 0 ^ tkey))
    with open(out_path, "wb") as f:
        f.write(header)
        f.write(payloads)


def _build_marshal_actor(name: str) -> bytes:
    def _mlong(n: int) -> bytes:
        return b"\x00" if n == 0 else bytes([n + 5])

    def _msym(s: str) -> bytes:
        b = s.encode("utf-8")
        return b":" + _mlong(len(b)) + b

    def _mstr(s: str) -> bytes:
        b = s.encode("utf-8")
        return b'I"' + _mlong(len(b)) + b + _mlong(1) + _msym("E") + b"T"

    return b"\x04\x08[\x06o" + _msym("RPG::Actor") + _mlong(1) + _msym("@name") + _mstr(name)


def _build_godot_pck(entries: list[tuple[str, bytes]], out_path: str) -> None:
    buf = bytearray()
    buf.extend(struct.pack("<4sIIIII", b"GDPC", 2, 4, 2, 0, 0))
    file_base_pos = len(buf)
    buf.extend(struct.pack("<Q", 0))
    buf.extend(b"\x00" * 64)
    buf.extend(struct.pack("<I", len(entries)))
    dir_entries = []
    rel_off = 0
    for path, data in entries:
        pb = path.encode("utf-8")
        padded = pb + b"\x00" * ((4 - (len(pb) & 3)) & 3)
        dir_entries.append((padded, rel_off, len(data), hashlib.md5(data).digest()))
        rel_off += len(data)
    for padded, roff, sz, md5 in dir_entries:
        buf.extend(struct.pack("<I", len(padded)))
        buf.extend(padded)
        buf.extend(struct.pack("<QQ", roff, sz))
        buf.extend(md5)
        buf.extend(struct.pack("<I", 0))
    file_base = len(buf)
    struct.pack_into("<Q", buf, file_base_pos, file_base)
    for _p, data in entries:
        buf.extend(data)
    with open(out_path, "wb") as f:
        f.write(buf)


def _build_gamemaker_data_win(out_path: str) -> tuple[bytes, bytes]:
    # GEN8 -> FONT (ASCII only) -> STRG -> TXTR (with PNG header) -> AUDO
    png_blob = b"\x89PNG\r\n\x1a\nDEMO"
    audo_blob = b"OggSDEMO"

    def _chunk(name: bytes, body: bytes) -> bytes:
        return name + struct.pack("<I", len(body)) + body

    str_list = ["obj_player", "Welcome hero, begin your journey!"]
    s_off_start = 8  # FORM header
    gen8_body = b"\x00" * 16
    font_body = struct.pack("<I", 1) + struct.pack("<I", 0) + b"\x00" * 40
    pre = _chunk(b"GEN8", gen8_body) + _chunk(b"FONT", font_body)
    strg_data_off = s_off_start + len(pre) + 8
    strg_header_len = 4 + len(str_list) * 4
    strg_recs = bytearray()
    ptrs = []
    for s in str_list:
        sb = s.encode("utf-8")
        ptrs.append(strg_data_off + strg_header_len + len(strg_recs) + 4)
        strg_recs.extend(struct.pack("<I", len(sb)) + sb + b"\x00")
        pad = (4 - (len(strg_recs) & 3)) & 3
        strg_recs.extend(b"\x00" * pad)
    strg_body = struct.pack("<I", len(str_list)) + b"".join(struct.pack("<I", p) for p in ptrs) + bytes(strg_recs)
    # Mark first string ("obj_player") as referenced from GEN8!
    gen8_body = struct.pack("<I", ptrs[0]) + b"\x00" * 12
    pre = _chunk(b"GEN8", gen8_body) + _chunk(b"FONT", font_body)

    # TXTR chunk immediately after STRG
    txtr_data_off = strg_data_off + len(strg_body) + 8
    txtr_entry_off = txtr_data_off + 8
    txtr_png_off = txtr_entry_off + 16
    txtr_body = (
        struct.pack("<II", 1, txtr_entry_off)
        + struct.pack("<IIII", 0, 0, txtr_png_off, 0)
        + png_blob
    )
    audo_data_off = txtr_data_off + len(txtr_body) + 8
    audo_entry_off = audo_data_off + 8
    audo_body = struct.pack("<II", 1, audo_entry_off) + struct.pack("<I", len(audo_blob)) + audo_blob

    all_body = pre + _chunk(b"STRG", strg_body) + _chunk(b"TXTR", txtr_body) + _chunk(b"AUDO", audo_body)
    with open(out_path, "wb") as f:
        f.write(b"FORM" + struct.pack("<I", len(all_body)) + all_body)
    return png_blob, audo_blob


class TestExtraEngines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_extra_eng_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_zh(self, mapping: dict[str, str], name: str = "zh.json") -> str:
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(mapping, f, ensure_ascii=False)
        return p

    def test_electron_asar_extract_patch_uninstall_and_traversal_block(self):
        g = os.path.join(self.tmp, "electron_game")
        asar_p = os.path.join(g, "resources", "app.asar")
        orig_html = b"<html><head><title>App</title></head><body><h1>Welcome to Star Port</h1></body></html>"
        orig_json = json.dumps({"greeting": "Hello traveler, welcome aboard!"}).encode("utf-8")
        _build_asar({"index.html": orig_html, "data/dialog.json": orig_json}, asar_p)
        orig_bytes = open(asar_p, "rb").read()

        with self.assertRaises(ValueError):
            archive_readers.rebuild_asar_with_overrides(asar_p, {"../evil.js": b"x"}, asar_p + ".bad")

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "el.json"))
        self.assertEqual(res.engine, "electron")
        extracted = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Hello traveler, welcome aboard!", extracted)
        self.assertIn("Welcome to Star Port", extracted)

        zh_p = self._write_zh({"Hello traveler, welcome aboard!": "你好旅人，欢迎登船！", "Welcome to Star Port": "欢迎来到星港"})
        eng, _msg = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "electron")
        patched_files = dict(archive_readers.iter_asar_files(asar_p))
        self.assertIn("zh_patch_data.js", patched_files)
        self.assertIn("zh_patch_nwjs.js", patched_files)
        self.assertIn(b"zh_patch_nwjs.js", patched_files["index.html"])
        # Verify updated integrity hash matches actual rebuilt blob
        hdr, _ = archive_readers.read_asar_header(asar_p)
        idx_meta = hdr["files"]["index.html"]
        self.assertEqual(idx_meta["integrity"]["hash"], hashlib.sha256(patched_files["index.html"]).hexdigest())

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "electron")
        self.assertEqual(open(asar_p, "rb").read(), orig_bytes)

    def test_html5_construct_extract(self):
        g = os.path.join(self.tmp, "c3_game")
        os.makedirs(g)
        with open(os.path.join(g, "index.html"), "w", encoding="utf-8") as f:
            f.write('<html><head><script src="c3runtime.js"></script></head><body><div>Press Start Button</div></body></html>')
        with open(os.path.join(g, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"project": ["Sample", "Enter the dungeon gate now!"]}, f)
        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "c3.json"))
        self.assertEqual(res.engine, "html5")
        data = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Enter the dungeon gate now!", data)

    def test_godot_enhanced_extract_and_lossless_override_patch(self):
        g = os.path.join(self.tmp, "godot_full")
        os.makedirs(g)
        pck_p = os.path.join(g, "game.pck")
        _build_godot_pck(
            [
                ("res://scripts/hero.gd", b'func greet():\n\tvar msg = "May the stars guide you!"\n\tload("res://icon.png")\n'),
                ("res://i18n/en.translation", b"RSRC\x00\x00Safe Journey Ahead\x00\x00"),
                ("res://i18n/base.po", b'msgid "Open Inventory"\nmsgstr ""\n'),
            ],
            pck_p,
        )
        orig_pck = open(pck_p, "rb").read()
        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "gd.json"))
        self.assertEqual(res.engine, "godot")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("May the stars guide you!", items)
        self.assertIn("Safe Journey Ahead", items)
        self.assertIn("Open Inventory", items)

        zh_p = self._write_zh({"May the stars guide you!": "愿星光指引你！", "Open Inventory": "打开背包"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "godot")
        self.assertTrue(os.path.isfile(os.path.join(g, "override.cfg")))
        po_txt = open(os.path.join(g, "lgt_zh", "lgt_zh_patch.po"), encoding="utf-8").read()
        self.assertIn("愿星光指引你！", po_txt)
        self.assertEqual(open(pck_p, "rb").read(), orig_pck)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "godot")
        self.assertFalse(os.path.exists(os.path.join(g, "override.cfg")))
        self.assertFalse(os.path.exists(os.path.join(g, "lgt_zh")))

    def test_kirikiri_xp3_extract_patch_xp3_and_uninstall(self):
        g = os.path.join(self.tmp, "krkr_xp3")
        os.makedirs(g)
        data_xp3 = os.path.join(g, "data.xp3")
        ks = "[name]Alice\nHello, brave adventurer![l][r]\n".encode("utf-16")
        archive_readers.build_xp3_archive({"scenario/first.ks": ks}, data_xp3)
        orig_xp3 = open(data_xp3, "rb").read()

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "kr.json"))
        self.assertEqual(res.engine, "kirikiri")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Hello, brave adventurer!", items)

        zh_p = self._write_zh({"Hello, brave adventurer!": "你好，勇敢的冒险者！"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "kirikiri")
        patch_xp3 = os.path.join(g, "patch.xp3")
        self.assertTrue(os.path.isfile(patch_xp3))
        patched_ents, enc_skip = archive_readers.iter_xp3_entries(patch_xp3, exts=(".ks",))
        self.assertEqual(enc_skip, 0)
        self.assertIn("你好，勇敢的冒险者！", patched_ents[0][1].decode("utf-16"))
        self.assertEqual(open(data_xp3, "rb").read(), orig_xp3)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "kirikiri")
        self.assertFalse(os.path.exists(patch_xp3))

    def test_rgssad_v1_and_v3_extract_ruby_marshal(self):
        g1 = os.path.join(self.tmp, "rgss_v1")
        os.makedirs(g1)
        _build_rgssad_v1({"Data/Actors.rxdata": _build_marshal_actor("Brave Knight")}, os.path.join(g1, "Game.rgssad"))
        r1 = extractor.extract_from_game_dir(g1, out_json_path=os.path.join(self.tmp, "r1.json"))
        self.assertEqual(r1.engine, "rpgm_ruby")
        self.assertIn("Brave Knight", json.load(open(r1.out_json_path, encoding="utf-8")))

        g3 = os.path.join(self.tmp, "rgss_v3")
        os.makedirs(g3)
        _build_rgss3a({"Data/Actors.rvdata2": _build_marshal_actor("Sky Mage")}, os.path.join(g3, "Game.rgss3a"))
        r3 = extractor.extract_from_game_dir(g3, out_json_path=os.path.join(self.tmp, "r3.json"))
        self.assertEqual(r3.engine, "rpgm_ruby")
        self.assertIn("Sky Mage", json.load(open(r3.out_json_path, encoding="utf-8")))

    def test_artemis_pf8_extract_patch_and_uninstall(self):
        g = os.path.join(self.tmp, "artemis_game")
        os.makedirs(g)
        ast = (
            'astver = 2.0\nast = {\n'
            '  [1] = {\n'
            '    text = {\n'
            '      ja = {\n'
            '        { "おはようございます！", {"rt2"} },\n'
            '      },\n'
            '    },\n'
            '    bg = { file = "bg01" },\n'
            '  },\n'
            '}\n'
        ).encode("utf-8")
        root_pfs = os.path.join(g, "root.pfs")
        archive_readers.build_pf8_archive({"script/s01.ast": ast}, root_pfs)
        orig_pfs = open(root_pfs, "rb").read()

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "art.json"))
        self.assertEqual(res.engine, "artemis")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("おはようございます！", items)
        self.assertNotIn("bg01", items)

        zh_p = self._write_zh({"おはようございます！": "早上好！"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "artemis")
        p000 = os.path.join(g, "root.pfs.000")
        self.assertTrue(os.path.isfile(p000))
        ents = dict(archive_readers.iter_pfs_entries(p000, exts=(".ast",)))
        self.assertIn("早上好！", ents["script/s01.ast"].decode("utf-8"))
        self.assertEqual(open(root_pfs, "rb").read(), orig_pfs)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "artemis")
        self.assertFalse(os.path.exists(p000))

    def test_webgal_extract_patch_and_uninstall(self):
        g = os.path.join(self.tmp, "webgal_game")
        os.makedirs(os.path.join(g, "game", "scene"))
        with open(os.path.join(g, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><body></body></html>")
        cfg_p = os.path.join(g, "game", "config.txt")
        sc_p = os.path.join(g, "game", "scene", "start.txt")
        with open(cfg_p, "w", encoding="utf-8") as f:
            f.write("Game_name:Starlight Demo;\n")
        orig_sc = "Hero:Welcome to the guild! -fontSize=large;\nchoose:Enter Hall:hall.txt|Stay Outside:out.txt;\n"
        with open(sc_p, "w", encoding="utf-8") as f:
            f.write(orig_sc)

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "wg.json"))
        self.assertEqual(res.engine, "webgal")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Welcome to the guild!", items)
        self.assertIn("Enter Hall", items)

        zh_p = self._write_zh({"Welcome to the guild!": "欢迎来到公会！", "Enter Hall": "进入大厅", "Starlight Demo": "星光演示"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "webgal")
        patched_sc = open(sc_p, encoding="utf-8").read()
        self.assertIn("欢迎来到公会！ -fontSize=large;", patched_sc)
        self.assertIn("进入大厅:hall.txt", patched_sc)
        self.assertIn("Game_name:星光演示;", open(cfg_p, encoding="utf-8").read())

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "webgal")
        self.assertEqual(open(sc_p, encoding="utf-8").read(), orig_sc)

    def test_monogatari_extract_patch_and_uninstall(self):
        g = os.path.join(self.tmp, "mono_game")
        os.makedirs(os.path.join(g, "js"))
        with open(os.path.join(g, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><body></body></html>")
        sp = os.path.join(g, "js", "script.js")
        orig = "monogatari.script({\n  'Start': [\n    'show scene bg',\n    'y Good morning, captain!'\n  ]\n});\n"
        with open(sp, "w", encoding="utf-8") as f:
            f.write(orig)

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "mn.json"))
        self.assertEqual(res.engine, "monogatari")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Good morning, captain!", items)

        zh_p = self._write_zh({"Good morning, captain!": "早上好，队长！"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "monogatari")
        self.assertIn("'y 早上好，队长！'", open(sp, encoding="utf-8").read())

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "monogatari")
        self.assertEqual(open(sp, encoding="utf-8").read(), orig)

    def test_gamemaker_data_win_extract_shift_patch_and_uninstall(self):
        g = os.path.join(self.tmp, "gm_game")
        os.makedirs(g)
        dw = os.path.join(g, "data.win")
        png_blob, audo_blob = _build_gamemaker_data_win(dw)
        orig = open(dw, "rb").read()

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "gm.json"))
        self.assertEqual(res.engine, "gamemaker")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Welcome hero, begin your journey!", items)
        self.assertNotIn("obj_player", items)
        self.assertTrue(any("中文字形" in w for w in res.warnings))

        longer_zh = "欢迎勇者！踏上属于你的宏大冒险旅程吧！"
        zh_p = self._write_zh({"Welcome hero, begin your journey!": longer_zh})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "gamemaker")

        blob = open(dw, "rb").read()
        chunks = extra_engines._parse_gm_chunks(dw)
        strg_entries = extra_engines._gm_read_strg(blob, *chunks["STRG"])
        self.assertEqual(strg_entries[0][2], "obj_player")
        self.assertEqual(strg_entries[1][2], longer_zh)
        # Verify TXTR PNG pointer shifted accurately
        txtr_off, _ = chunks["TXTR"]
        t_ep = struct.unpack_from("<I", blob, txtr_off + 4)[0]
        t_png_ptr = struct.unpack_from("<I", blob, t_ep + 8)[0]
        self.assertEqual(blob[t_png_ptr : t_png_ptr + len(png_blob)], png_blob)
        # Verify AUDO pointer shifted accurately
        audo_off, _ = chunks["AUDO"]
        a_ep = struct.unpack_from("<I", blob, audo_off + 4)[0]
        self.assertEqual(blob[a_ep + 4 : a_ep + 4 + len(audo_blob)], audo_blob)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "gamemaker")
        self.assertEqual(open(dw, "rb").read(), orig)

    def test_rpgm_2k_lcf_extract_and_easyrpg_po_patch(self):
        g = os.path.join(self.tmp, "rm2k_game")
        os.makedirs(g)
        actor_item = _encode_ber(1) + _lcf_chunk(1, b"Aria") + b"\x00"
        actors_arr = _encode_ber(1) + actor_item
        ldb_body = _lcf_chunk(11, actors_arr) + b"\x00"
        with open(os.path.join(g, "RPG_RT.ldb"), "wb") as f:
            f.write(_lcf_str("LcfDataBase") + ldb_body)

        cmd = _encode_ber(10110) + _encode_ber(0) + _lcf_str("Welcome to the village!") + _encode_ber(0) + b"\x00"
        page = _encode_ber(1) + _lcf_chunk(52, cmd) + b"\x00"
        ev = _encode_ber(1) + _lcf_chunk(5, _encode_ber(1) + page) + b"\x00"
        lmu_body = _lcf_chunk(81, _encode_ber(1) + ev) + b"\x00"
        with open(os.path.join(g, "Map0001.lmu"), "wb") as f:
            f.write(_lcf_str("LcfMapUnit") + lmu_body)

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "rm2k.json"))
        self.assertEqual(res.engine, "rpgm_2k")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("Aria", items)
        self.assertIn("Welcome to the village!", items)

        zh_p = self._write_zh({"Aria": "艾莉亚", "Welcome to the village!": "欢迎来到村庄！"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "rpgm_2k")
        self.assertTrue(os.path.isfile(os.path.join(g, "Language", "zh_CN", "Meta.ini")))
        po_map = open(os.path.join(g, "Language", "zh_CN", "Map0001.po"), encoding="utf-8").read()
        self.assertIn('msgctxt "Map0001:Ev001:P1:L1"', po_map)
        self.assertIn('msgstr "欢迎来到村庄！"', po_map)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "rpgm_2k")
        self.assertFalse(os.path.exists(os.path.join(g, "Language")))

    def test_nscripter_xor_extract_patch_and_uninstall(self):
        g = os.path.join(self.tmp, "nscr_game")
        os.makedirs(g)
        script = "*define\n*start\nおはよう、勇者よ！@\nselect \"進む\",*go,\"戻る\",*back\n".encode("utf-8")
        dat = os.path.join(g, "nscript.dat")
        orig = bytes(b ^ 0x84 for b in script)
        with open(dat, "wb") as f:
            f.write(orig)

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "ns.json"))
        self.assertEqual(res.engine, "nscripter")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("おはよう、勇者よ！", items)
        self.assertIn("進む", items)

        zh_p = self._write_zh({"おはよう、勇者よ！": "早安，勇者啊！", "進む": "前进"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "nscripter")
        dec = bytes(b ^ 0x84 for b in open(dat, "rb").read()).decode("utf-8")
        self.assertIn("早安，勇者啊！@", dec)
        self.assertIn('"前进"', dec)

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "nscripter")
        self.assertEqual(open(dat, "rb").read(), orig)

    def test_wolf_dxa_probe_and_unreal_fingerprint_only(self):
        gw = os.path.join(self.tmp, "wolf_dxa")
        os.makedirs(os.path.join(gw, "Data"))
        with open(os.path.join(gw, "Data", "BasicData.wolf"), "wb") as f:
            f.write(b"DX\x08\x00\x00\x00\x00\x00")
        ents, msg = archive_readers.iter_wolf_archive_entries(os.path.join(gw, "Data", "BasicData.wolf"))
        self.assertEqual(ents, [])
        self.assertIn("DXArchive v8", msg)

        gu = os.path.join(self.tmp, "ue_game")
        os.makedirs(os.path.join(gu, "MyGame", "Content", "Paks"))
        with open(os.path.join(gu, "MyGame", "Content", "Paks", "MyGame-Windows.pak"), "wb") as f:
            f.write(b"PAK")
        fp = extractor.inspect_engine_fingerprint(gu)
        self.assertEqual(fp["engine"], "unreal")
        self.assertIn("Unreal Engine", fp["label"])
        with self.assertRaises(RuntimeError):
            extractor.resolve_extractable_game_dir(gu)
        with self.assertRaises(RuntimeError):
            patcher.resolve_game_engine(gu)


class TestPGMMVEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_pgmmv_")
        self.codec = importlib.import_module("30_src.pgmmv_codec")
        self.font_manager = importlib.import_module("30_src.font_manager")
        self._old_no_dl = os.environ.get("LGT_NO_FONT_DOWNLOAD")
        os.environ["LGT_NO_FONT_DOWNLOAD"] = "1"
        self.font_manager._FONT_META_CACHE.clear()

    def tearDown(self):
        if self._old_no_dl is None:
            os.environ.pop("LGT_NO_FONT_DOWNLOAD", None)
        else:
            os.environ["LGT_NO_FONT_DOWNLOAD"] = self._old_no_dl
        self.font_manager._FONT_META_CACHE.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_zh(self, mapping: dict[str, str]) -> str:
        p = os.path.join(self.tmp, "zh.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(mapping, f, ensure_ascii=False)
        return p

    def test_twofish_official_vectors_and_cbc(self):
        vectors = [
            (bytes(16), bytes(16), bytes.fromhex("9F589F5CF6122C32B6BFEC2F2AE8C35A")),
            (
                bytes.fromhex("0123456789ABCDEFFEDCBA98765432100011223344556677"),
                bytes(16),
                bytes.fromhex("CFD1D2E5A9BE9CDF501F13B892BD2248"),
            ),
            (
                bytes.fromhex("0123456789ABCDEFFEDCBA987654321000112233445566778899AABBCCDDEEFF"),
                bytes(16),
                bytes.fromhex("37527BE0052334B89F0CFCCAE87CFA20"),
            ),
        ]
        for key, pt, expected_ct in vectors:
            cipher = self.codec.TwofishCipher(key)
            ct = cipher.encrypt_block(pt)
            self.assertEqual(ct, expected_ct)
            self.assertEqual(cipher.decrypt_block(ct), pt)

        # >= 8 KB CBC 往返：验证 NumPy 与纯 Python 路径结果完全一致
        key21 = b"0123456789abcdef12345"
        cipher2 = self.codec.TwofishCipher(key21)
        payload = (b"SyntheticPGMMVBlock!" * 512)[:8192]
        self.assertEqual(len(payload) % 16, 0)
        iv = self.codec.PGMMV_IV
        ct_big = cipher2.encrypt_cbc(payload, iv)
        self.assertEqual(cipher2.decrypt_cbc(ct_big, iv, use_numpy=True), payload)
        self.assertEqual(cipher2.decrypt_cbc(ct_big, iv, use_numpy=False), payload)

        # 单块边缘情况
        one_blk = b"SixteenByteBlock"
        ct_one = cipher2.encrypt_cbc(one_blk, iv)
        self.assertEqual(cipher2.decrypt_cbc_numpy(ct_one, iv), one_blk)
        self.assertEqual(cipher2.decrypt_cbc_pure(ct_one, iv), one_blk)
        self.assertEqual(cipher2.decrypt_cbc_numpy(b"", iv), b"")

    def test_weakfish_and_pgmmv_resource_roundtrip(self):
        blk = bytes(range(16))
        self.assertEqual(
            self.codec.weakfish_decrypt_block(self.codec.weakfish_encrypt_block(blk)),
            blk,
        )

        # 21 字节密钥（补零到 32 字节封装后解包仍应剥离尾部 \x00 得到 21 字节 -> Twofish-192）
        key21 = b"sample_key_21_bytes!!"
        self.assertEqual(len(key21), 21)
        wrapped21 = self.codec.encrypt_pgmmv_key(key21)
        self.assertEqual(self.codec.decrypt_pgmmv_key(wrapped21), key21)

        # 短密钥（Weakfish 回退路径）
        short_key = b"abc123"
        wrapped_short = self.codec.encrypt_pgmmv_key(short_key)
        self.assertEqual(self.codec.decrypt_pgmmv_key(wrapped_short), short_key)

        for pad_case in range(16):
            data = bytes((i * 7 + pad_case) & 0xFF for i in range(64 + pad_case))
            enc = self.codec.encrypt_pgmmv_resource(data, key21)
            self.assertTrue(self.codec.is_pgmmv_encrypted(enc))
            self.assertEqual(self.codec.decrypt_pgmmv_resource(enc, key21, use_numpy=False), data)
            self.assertEqual(self.codec.decrypt_pgmmv_resource(enc, key21, use_numpy=True), data)

            enc_s = self.codec.encrypt_pgmmv_resource(data, short_key)
            self.assertEqual(self.codec.decrypt_pgmmv_resource(enc_s, short_key), data)

        # 明文直通
        plain = b'{"hello": "world"}'
        self.assertEqual(self.codec.decrypt_pgmmv_resource(plain, key21), plain)

    def _make_sample_project(self) -> dict:
        return {
            "version": "1.0.6",
            "initialLocale": "ja_JP",
            "tileWidth": 64,
            "gameInformation": {
                "title": "サンプルの物語",
                "author": "",
                "genre": "アクション",
                "description": "冒険が始まる。",
                "mainLanguage": "ja_JP",
                "language": ["ja_JP"],
            },
            "fontList": [
                {
                    "id": 0,
                    "name": "bmp_dmg",
                    "imageFontFlag": True,
                    "fontName": "",
                    "ttfName": "M+ 1m",
                    "localeSettings": {"ja_JP": {"imageFontFlag": True, "fontName": "", "ttfName": "M+ 1m"}},
                    "folder": False,
                },
                {
                    "id": 1,
                    "name": "body",
                    "imageFontFlag": False,
                    "fontName": "mplus-1p-bold",
                    "ttfName": "M+ 1p",
                    "localeSettings": {"ja_JP": {"imageFontFlag": False, "fontName": "mplus-1p-bold", "ttfName": "M+ 1p"}},
                    "folder": False,
                },
            ],
            "textList": [
                {
                    "id": 1,
                    "name": "会話フォルダ名",
                    "folder": True,
                    "children": [
                        {
                            "id": 2,
                            "name": "内部ノード名",
                            "fontId": 1,
                            "text": {"ja_JP": "こんにちは、勇者様。\n準備はいいですか？"},
                            "folder": False,
                        },
                        {
                            "id": 3,
                            "name": "選択肢",
                            "fontId": 1,
                            "text": {"ja_JP": "出発する"},
                            "folder": False,
                        },
                    ],
                }
            ],
            "objectList": [
                {"id": 1, "name": "内部オブジェクト名", "variableList": [{"name": "内部変数名"}]}
            ],
        }

    def test_pgmmv_encrypted_full_lifecycle(self):
        from unittest import mock
        from tests.test_font_manager import build_minimal_ttf

        g = os.path.join(self.tmp, "pgmmv_enc")
        data_dir = os.path.join(g, "Resources", "data")
        fonts_dir = os.path.join(g, "Resources", "fonts")
        cache_fonts_dir = os.path.join(self.tmp, "cache_fonts")
        os.makedirs(data_dir)
        os.makedirs(fonts_dir)
        os.makedirs(cache_fonts_dir)

        # 游戏自带裁剪子集字体：缺失 … 与 ！
        subset_chars = "你好，勇者大人。准备好了吗？出发示例物语冒险开始了♥"
        with open(os.path.join(fonts_dir, "SourceHanSansCN-Regular.ttf"), "wb") as f:
            f.write(build_minimal_ttf(subset_chars))

        # 缓存中的完整字体：包含 CORE_GLYPH_PROBE 与全部译文字符
        complete_chars = self.font_manager.CORE_GLYPH_PROBE + subset_chars + "…！～"
        complete_fp = os.path.join(cache_fonts_dir, self.font_manager.COMPLETE_FONT_FILENAME)
        with open(complete_fp, "wb") as f:
            f.write(build_minimal_ttf(complete_chars))

        raw_key = b"unit_test_21byte_key!"
        info_obj = {
            "title": "サンプルの物語",
            "author": "",
            "genre": "アクション",
            "description": "冒険が始まる。",
            "key": self.codec.encrypt_pgmmv_key(raw_key),
            "projectFolderSave": False,
        }
        info_bytes = json.dumps(info_obj, ensure_ascii=False, indent=2).encode("utf-8")
        info_fp = os.path.join(data_dir, "info.json")
        with open(info_fp, "wb") as f:
            f.write(info_bytes)

        proj_plain = json.dumps(self._make_sample_project(), ensure_ascii=False).encode("utf-8")
        proj_enc = self.codec.encrypt_pgmmv_resource(proj_plain, raw_key)
        proj_fp = os.path.join(data_dir, "project.json")
        with open(proj_fp, "wb") as f:
            f.write(proj_enc)

        self.assertEqual(extractor.detect_extractable_engine(g), "pgmmv")
        self.assertEqual(patcher.detect_game_engine(g)[0], "pgmmv")
        self.assertEqual(extractor.inspect_engine_fingerprint(g)["label"], "Pixel Game Maker MV (PGMMV)")

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "pg_ext.json"))
        self.assertEqual(res.engine, "pgmmv")
        with open(res.out_json_path, encoding="utf-8") as rf:
            items = json.load(rf)
        self.assertIn("こんにちは、勇者様。\n準備はいいですか？", items)
        self.assertIn("出発する", items)
        self.assertIn("サンプルの物語", items)
        self.assertNotIn("内部オブジェクト名", items)
        self.assertNotIn("内部変数名", items)
        self.assertNotIn("会話フォルダ名", items)
        self.assertNotIn("内部ノード名", items)

        zh_p = self._write_zh({
            "こんにちは、勇者様。\n準備はいいですか？": "你好……勇者大人！\n准备好了吗？♥",
            "出発する": "出发",
            "サンプルの物語": "示例物语",
            "冒険が始まる。": "冒险开始了。",
        })
        with mock.patch.object(self.font_manager, "CUSTOM_FONT_DIR", cache_fonts_dir):
            eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "pgmmv")

        # 应拒收子集自带字体，部署完整 zh_font.ttf 并保留原样 …/！/♥
        zh_font_installed = os.path.join(fonts_dir, "zh_font.ttf")
        self.assertTrue(os.path.isfile(zh_font_installed))

        with open(proj_fp, "rb") as rf:
            patched_raw = rf.read()
        self.assertTrue(patched_raw.startswith(b"enc"))
        dec_proj = json.loads(self.codec.decrypt_pgmmv_resource(patched_raw, raw_key).decode("utf-8"))
        leaf0 = dec_proj["textList"][0]["children"][0]["text"]["ja_JP"]
        self.assertEqual(leaf0, "你好……勇者大人！\n准备好了吗？♥")
        self.assertEqual(dec_proj["gameInformation"]["title"], "示例物语")
        # 位图字体保持不变，TTF 字体升级为 zh_font
        self.assertEqual(dec_proj["fontList"][0]["fontName"], "")
        self.assertEqual(dec_proj["fontList"][1]["fontName"], "zh_font")
        self.assertEqual(dec_proj["fontList"][1]["localeSettings"]["ja_JP"]["fontName"], "zh_font")

        with open(info_fp, encoding="utf-8") as rf:
            patched_info = json.load(rf)
        self.assertEqual(patched_info["key"], info_obj["key"])
        self.assertEqual(patched_info["title"], "示例物语")

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "pgmmv")
        self.assertFalse(os.path.exists(zh_font_installed))
        with open(proj_fp, "rb") as rf:
            self.assertEqual(rf.read(), proj_enc)
        with open(info_fp, "rb") as rf:
            self.assertEqual(rf.read(), info_bytes)
        self.assertFalse(os.path.exists(os.path.join(g, "zh_patch_manifest.json")))
        self.assertFalse(os.path.exists(os.path.join(g, "uninstall_zh_patch.bat")))

    def test_pgmmv_offline_subset_fallback(self):
        from unittest import mock
        from tests.test_font_manager import build_minimal_ttf

        g = os.path.join(self.tmp, "pgmmv_offline")
        data_dir = os.path.join(g, "Resources", "data")
        fonts_dir = os.path.join(g, "Resources", "fonts")
        empty_cache = os.path.join(self.tmp, "empty_cache_off")
        os.makedirs(data_dir)
        os.makedirs(fonts_dir)
        os.makedirs(empty_cache)

        # 仅有子集字体（无 …/！/～，但含 ⋯/!/~/♥）
        subset_fp = os.path.join(fonts_dir, "SourceHanSansCN-Regular.ttf")
        with open(subset_fp, "wb") as f:
            f.write(build_minimal_ttf("你好勇者大人准备好了吗？出发示例物语冒险开始了⋯!~♥\n"))

        info_obj = {"title": "サンプルの物語", "author": "", "genre": "", "description": "", "projectFolderSave": False}
        with open(os.path.join(data_dir, "info.json"), "wb") as f:
            f.write(json.dumps(info_obj, ensure_ascii=False).encode("utf-8"))
        proj_fp = os.path.join(data_dir, "project.json")
        with open(proj_fp, "wb") as f:
            f.write(json.dumps(self._make_sample_project(), ensure_ascii=False).encode("utf-8"))

        zh_p = self._write_zh({
            "こんにちは、勇者様。\n準備はいいですか？": "你好……勇者大人！～♥",
            "出発する": "出发",
        })
        with (
            mock.patch.object(self.font_manager, "CUSTOM_FONT_DIR", empty_cache),
            mock.patch.object(self.font_manager, "SYSTEM_TTF_CANDIDATES", ()),
        ):
            eng, msg = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "pgmmv")
        self.assertIn("已替换缺字标点", msg)
        with open(proj_fp, "rb") as rf:
            patched_proj = json.loads(rf.read().decode("utf-8"))
        self.assertEqual(patched_proj["textList"][0]["children"][0]["text"]["ja_JP"], "你好⋯⋯勇者大人!~♥")

    def test_pgmmv_plaintext_full_lifecycle(self):
        g = os.path.join(self.tmp, "pgmmv_plain")
        data_dir = os.path.join(g, "Resources", "data")
        os.makedirs(data_dir)
        info_obj = {"title": "サンプルの物語", "author": "", "genre": "", "description": "", "projectFolderSave": False}
        info_bytes = json.dumps(info_obj, ensure_ascii=False).encode("utf-8")
        info_fp = os.path.join(data_dir, "info.json")
        with open(info_fp, "wb") as f:
            f.write(info_bytes)

        proj_plain = json.dumps(self._make_sample_project(), ensure_ascii=False).encode("utf-8")
        proj_fp = os.path.join(data_dir, "project.json")
        with open(proj_fp, "wb") as f:
            f.write(proj_plain)

        res = extractor.extract_from_game_dir(g, out_json_path=os.path.join(self.tmp, "pg_plain.json"))
        self.assertEqual(res.engine, "pgmmv")
        items = json.load(open(res.out_json_path, encoding="utf-8"))
        self.assertIn("出発する", items)

        zh_p = self._write_zh({"出発する": "出发", "サンプルの物語": "示例物语"})
        eng, _ = patcher.install_patch_to_game(zh_p, g)
        self.assertEqual(eng, "pgmmv")
        patched_raw = open(proj_fp, "rb").read()
        self.assertTrue(patched_raw.startswith(b"{"))
        patched_proj = json.loads(patched_raw.decode("utf-8"))
        self.assertEqual(patched_proj["textList"][0]["children"][1]["text"]["ja_JP"], "出发")

        u_eng, _ = patcher.uninstall_patch_from_game(g)
        self.assertEqual(u_eng, "pgmmv")
        self.assertEqual(open(proj_fp, "rb").read(), proj_plain)
        self.assertEqual(open(info_fp, "rb").read(), info_bytes)


if __name__ == "__main__":
    unittest.main()
