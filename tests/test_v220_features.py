# -*- coding: utf-8 -*-
import ast
import hashlib
import importlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

cheat_box = importlib.import_module("30_src.cheat_box")
extractor = importlib.import_module("30_src.extractor")
patcher = importlib.import_module("30_src.patcher")
save_ed = importlib.import_module("30_src.rpgm_save_editor")


def _fake_pe_bytes(machine: int = 0x8664) -> bytes:
    buf = bytearray(0x100)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    buf[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x84, machine)
    return bytes(buf)


def _build_godot_pck_bytes(entries: list[tuple[str, bytes]], version: int = 2) -> bytes:
    # Pack header
    header = bytearray()
    header.extend(b"GDPC")
    header.extend(struct.pack("<IIII", version, 4, 2, 0))
    if version >= 2:
        header.extend(struct.pack("<I", 0))  # flags
        file_base_pos = len(header)
        header.extend(struct.pack("<Q", 0))  # file_base placeholder
        header.extend(b"\x00" * 64)
    else:
        file_base_pos = -1
        header.extend(b"\x00" * 64)
    header.extend(struct.pack("<I", len(entries)))

    index = bytearray()
    blobs = bytearray()
    offsets = []
    for name, data in entries:
        nb = name.encode("utf-8")
        # Godot pads path length to 4-byte multiple
        pad = (-len(nb)) % 4
        nb_padded = nb + b"\x00" * pad
        offsets.append(len(blobs))
        blobs.extend(data)
        index.extend(struct.pack("<I", len(nb_padded)))
        index.extend(nb_padded)
        index.extend(struct.pack("<QQ", 0, len(data)))  # offset placeholder
        index.extend(b"\x00" * 16)  # md5
        if version >= 2:
            index.extend(struct.pack("<I", 0))  # flags

    file_base = len(header) + len(index) if version >= 2 else 0
    data_start = len(header) + len(index)
    if version >= 2:
        struct.pack_into("<Q", header, file_base_pos, file_base)

    # Patch entry offsets
    pos = 0
    for idx, (name, data) in enumerate(entries):
        name_len = struct.unpack_from("<I", index, pos)[0]
        pos += 4 + name_len
        off_val = offsets[idx] if version >= 2 else data_start + offsets[idx]
        struct.pack_into("<Q", index, pos, off_val)
        pos += 16 + 16 + (4 if version >= 2 else 0)

    return bytes(header + index + blobs)


class TestV220Features(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_v220_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_font_scale_and_collect_missing_install_and_uninstall(self):
        # 1) RPGM / NW.js
        g = os.path.join(self.tmp, "mv_game")
        os.makedirs(os.path.join(g, "www", "data"))
        os.makedirs(os.path.join(g, "www", "js"))
        with open(os.path.join(g, "www", "data", "System.json"), "w", encoding="utf-8") as f:
            json.dump({"gameTitle": "Demo"}, f)
        with open(os.path.join(g, "www", "js", "rpg_core.js"), "w", encoding="utf-8") as f:
            f.write("// mv")
        html_p = os.path.join(g, "www", "index.html")
        with open(html_p, "w", encoding="utf-8") as f:
            f.write("<html><body><div>Hi</div></body></html>")

        zh_json = os.path.join(self.tmp, "zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Start": "开始"}, f, ensure_ascii=False)

        eng, _msg = patcher.install_patch_to_game(
            zh_json, g, font_scale=0.85, collect_missing=True
        )
        self.assertEqual(eng, "nwjs")
        with open(html_p, "r", encoding="utf-8") as f:
            html_txt = f.read()
        self.assertIn("window.__ZH_PATCH_FONT_SCALE__=0.85;", html_txt)
        self.assertIn("window.__ZH_PATCH_COLLECT_MISSING__=true;", html_txt)

        dump_p = os.path.join(g, "www", "_untranslated_dump.json")
        with open(dump_p, "w", encoding="utf-8") as f:
            json.dump({"Missed line one": "Missed line one"}, f)
        patcher.uninstall_patch_from_game(g)
        self.assertFalse(os.path.exists(dump_p))

        # 2) Ren'Py
        rp = os.path.join(self.tmp, "rp_game")
        os.makedirs(os.path.join(rp, "game"))
        os.makedirs(os.path.join(rp, "renpy"))
        with open(os.path.join(rp, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write('label start:\n    "Hello"\n')

        eng2, _msg2 = patcher.install_patch_to_game(
            zh_json, rp, font_scale=0.9, collect_missing=True
        )
        self.assertEqual(eng2, "renpy")
        opts_p = os.path.join(rp, "game", "zh_patch_opts.json")
        self.assertTrue(os.path.isfile(opts_p))
        with open(opts_p, "r", encoding="utf-8") as f:
            opts = json.load(f)
        self.assertAlmostEqual(opts["font_scale"], 0.9)
        self.assertTrue(opts["collect_missing"])

        patcher.uninstall_patch_from_game(rp)
        self.assertFalse(os.path.exists(opts_p))

    def test_collect_runtime_missing_strings_nwjs_and_unity(self):
        g = os.path.join(self.tmp, "mix_game")
        os.makedirs(os.path.join(g, "www"))
        os.makedirs(os.path.join(g, "BepInEx", "Translation", "zh", "Text"))
        with open(os.path.join(g, "www", "_untranslated_dump.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "Secret door ahead!": "Secret door ahead!",
                    "已有中文": "已有中文",
                    "12345": "12345",
                },
                f,
                ensure_ascii=False,
            )
        with open(
            os.path.join(g, "BepInEx", "Translation", "zh", "Text", "_AutoGeneratedTranslations.txt"),
            "w",
            encoding="utf-8",
        ) as f:
            f.write(
                "// comment\n"
                "Open the chest=Open the chest\n"
                "Attack=攻击\n"
                "Line\\nTwo=Line\\nTwo\n"
            )

        out_p = os.path.join(self.tmp, "out_missing.json")
        ret_p, cnt, srcs = patcher.collect_runtime_missing_strings(g, out_json_path=out_p)
        self.assertEqual(ret_p, out_p)
        self.assertEqual(len(srcs), 2)
        with open(out_p, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(cnt, len(data))
        self.assertIn("Secret door ahead!", data)
        self.assertIn("Open the chest", data)
        self.assertIn("Line\nTwo", data)
        self.assertNotIn("Attack", data)
        self.assertNotIn("已有中文", data)

    def test_runtime_missing_keeps_mixed_japanese_and_skips_chinese(self):
        foreign = ["攻撃力が上昇した", "HPが回復した", "セーブしました", "回復ﾎﾟｲﾝﾄ", "回復 완료"]
        lines = foreign + ["开始游戏", "全员 HP 已满", "12345"]
        for source in ("dump", "xunity"):
            with self.subTest(source=source):
                root = Path(self.tmp, source)
                expected = set(foreign)
                if source == "dump":
                    root.mkdir()
                    (root / "_untranslated_dump.json").write_text(
                        json.dumps({s: s for s in lines}, ensure_ascii=False), encoding="utf-8"
                    )
                else:
                    text_dir = root / "BepInEx" / "Translation" / "zh" / "Text"
                    text_dir.mkdir(parents=True)
                    (text_dir / "_AutoGeneratedTranslations.txt").write_text(
                        "".join(f"{s}={s}\n" for s in lines)
                        + "攻撃力=攻撃がUP\n防御力が上がった=防御力提高了\n",
                        encoding="utf-8",
                    )
                    expected.add("攻撃力")
                out = root / "missing.json"
                _, count, _ = patcher.collect_runtime_missing_strings(str(root), str(out))
                self.assertEqual(count, len(expected))
                self.assertEqual(set(json.loads(out.read_text(encoding="utf-8"))), expected)

    def test_cheat_box_js_and_renpy_upgrades(self):
        js = cheat_box.LGT_CHEAT_BOX_JS
        self.assertIn("gameSpeed", js)
        self.assertIn("SceneManager.updateMain", js)
        self.assertIn("全类 +1", js)
        self.assertIn("全类 +10", js)
        self.assertIn("回想", js)
        self.assertIn("Unlock", js)
        if shutil.which("node"):
            js_p = os.path.join(self.tmp, "cb.js")
            with open(js_p, "w", encoding="utf-8") as f:
                f.write(js)
            res = subprocess.run(["node", "--check", js_p], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)

        rpy = cheat_box.RENPY_CHEAT_BOX_RPY
        self.assertIn("_lgt_cb_enable_skip_rollback", rpy)
        self.assertIn("_lgt_cb_unlock_gallery", rpy)
        self.assertIn("强制快进/回滚", rpy)
        self.assertIn("画廊辅助解锁", rpy)

    def test_nwjs_patch_js_syntax(self):
        if shutil.which("node"):
            js_p = os.path.join(self.tmp, "nw.js")
            with open(js_p, "w", encoding="utf-8") as f:
                f.write(patcher.NWJS_PATCH_JS)
            res = subprocess.run(["node", "--check", js_p], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_save_snapshots_and_json_discovery(self):
        g = os.path.join(self.tmp, "save_game")
        sdir = os.path.join(g, "saves")
        os.makedirs(sdir)
        sf = os.path.join(sdir, "slot1.json")
        with open(sf, "w", encoding="utf-8") as f:
            json.dump({"gold": 100}, f)
        with open(os.path.join(sdir, "config.json"), "w", encoding="utf-8") as f:
            json.dump({}, f)

        found = save_ed.discover_save_files(g)
        self.assertEqual(found, [sf])

        broot = os.path.join(self.tmp, "backups")
        r1 = save_ed.create_save_snapshot(sf, note="初始存档", backup_root=broot)
        with open(sf, "w", encoding="utf-8") as f:
            json.dump({"gold": 999}, f)
        r2 = save_ed.create_save_snapshot(sf, note="修改后", backup_root=broot)

        snaps = save_ed.list_save_snapshots(sf, backup_root=broot)
        self.assertEqual(len(snaps), 2)
        self.assertEqual(snaps[0]["id"], r2["id"])

        save_ed.restore_save_snapshot(sf, r1["id"], backup_root=broot)
        with open(sf, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["gold"], 100)
        self.assertTrue(os.path.isfile(sf + ".last.bak"))

        self.assertTrue(save_ed.delete_save_snapshot(sf, r1["id"], backup_root=broot))
        self.assertEqual(len(save_ed.list_save_snapshots(sf, backup_root=broot)), 1)

    def test_snapshots_are_isolated_by_slot(self):
        first, second = (Path(self.tmp, f"slot{i}.json") for i in (1, 2))
        first.write_bytes(b'{"gold":10}')
        second.write_bytes(b'{"gold":20}')
        root = os.path.join(self.tmp, "backups")
        a, b = str(first), str(second)
        snap_a = save_ed.create_save_snapshot(a, backup_root=root)
        snap_b = save_ed.create_save_snapshot(b, backup_root=root)
        self.assertEqual(snap_a["slot_name"], first.name)
        self.assertEqual(snap_a["slot_key"], os.path.normcase(os.path.realpath(a)))
        self.assertEqual(snap_a["sha256"], hashlib.sha256(first.read_bytes()).hexdigest())
        self.assertEqual(save_ed.list_save_snapshots(a, root), [snap_a])
        self.assertEqual(save_ed.list_save_snapshots(b, root), [snap_b])
        self.assertFalse(save_ed._snapshot_matches_save(dict(snap_a, source_path=b), b))
        self.assertFalse(save_ed._snapshot_matches_save({}, b))

        with self.assertRaisesRegex(ValueError, "不属于当前存档槽位.*slot1"):
            save_ed.restore_save_snapshot(b, snap_a["id"], root)
        self.assertEqual(second.read_bytes(), b'{"gold":20}')
        self.assertFalse(os.path.exists(b + ".last.bak"))
        self.assertFalse(save_ed.delete_save_snapshot(b, snap_a["id"], root))
        self.assertEqual(save_ed.list_save_snapshots(a, root), [snap_a])
        self.assertEqual(save_ed.list_save_snapshots(b, root), [snap_b])

    def test_snapshot_invalid_hash_or_tampering_preserves_save_and_backup(self):
        slot = Path(self.tmp, "slot1.json")
        slot.write_bytes(b'{"gold":10}')
        path = str(slot)
        root = os.path.join(self.tmp, "backups")
        rec = save_ed.create_save_snapshot(path, backup_root=root)
        bucket = save_ed._save_backup_bucket(path, root)
        slot.write_bytes(b'{"gold":20}')
        backup = Path(path + ".last.bak")
        backup.write_bytes(b"previous")
        for invalid in (None, "", "a" * 15, "b" * 63, "g" * 16, "z" * 64):
            with self.subTest(invalid=invalid):
                save_ed._save_snapshot_index(bucket, [dict(rec, sha256=invalid)])
                with self.assertRaisesRegex(ValueError, "缺少有效的 SHA-256"):
                    save_ed.restore_save_snapshot(path, rec["id"], root)
                self.assertEqual(slot.read_bytes(), b'{"gold":20}')
                self.assertEqual(backup.read_bytes(), b"previous")

        save_ed._save_snapshot_index(bucket, [rec])
        Path(bucket, rec["filename"]).write_bytes(b'{"gold":99}')
        with self.assertRaisesRegex(ValueError, "SHA-256 校验失败"):
            save_ed.restore_save_snapshot(path, rec["id"], root)
        self.assertEqual(slot.read_bytes(), b'{"gold":20}')
        self.assertEqual(backup.read_bytes(), b"previous")
        self.assertFalse(os.path.exists(path + ".restore.tmp"))

    def test_legacy_snapshot_uses_source_path_and_short_hash(self):
        slot = Path(self.tmp, "slot1.json")
        slot.write_bytes(b'{"gold":10}')
        path = str(slot)
        root = os.path.join(self.tmp, "backups")
        rec = save_ed.create_save_snapshot(path, backup_root=root)
        del rec["slot_name"], rec["slot_key"]
        rec["sha256"] = " " + rec["sha256"][:16].upper() + "\n"
        rec["source_path"] = os.path.join(self.tmp, ".", slot.name)
        save_ed._save_snapshot_index(save_ed._save_backup_bucket(path, root), [rec])
        slot.write_bytes(b'{"gold":20}')
        self.assertEqual(save_ed.list_save_snapshots(path, root), [rec])
        self.assertEqual(save_ed.list_save_snapshots(os.path.join(self.tmp, "slot2.json"), root), [])
        save_ed.restore_save_snapshot(path, rec["id"], root)
        self.assertEqual(slot.read_bytes(), b'{"gold":10}')
        self.assertEqual(Path(path + ".last.bak").read_bytes(), b'{"gold":20}')

    def test_godot_pck_and_embedded_exe_and_fingerprint(self):
        pck_data = _build_godot_pck_bytes(
            [
                ("res://i18n/en.po", b'msgid "Welcome to the Guild"\nmsgstr ""\n'),
                ("res://scenes/main.tscn", b'[node name="Label"]\ntext = "Press Enter to Begin"\n'),
            ],
            version=2,
        )
        gd_dir = os.path.join(self.tmp, "godot_game")
        os.makedirs(gd_dir)
        exe_p = os.path.join(gd_dir, "game.exe")
        with open(exe_p, "wb") as f:
            f.write(_fake_pe_bytes(0x8664))
        with open(os.path.join(gd_dir, "game.pck"), "wb") as f:
            f.write(pck_data)

        fp = extractor.inspect_engine_fingerprint(gd_dir)
        self.assertEqual(fp["engine"], "godot")
        self.assertEqual(fp["label"], "Godot 4.x")
        self.assertEqual(fp["arch"], "x64")

        res = extractor.extract_from_game_dir(gd_dir, out_json_path=os.path.join(self.tmp, "gd.json"))
        self.assertEqual(res.engine, "godot")
        with open(res.out_json_path, "r", encoding="utf-8") as f:
            items = json.load(f)
        self.assertIn("Welcome to the Guild", items)
        self.assertIn("Press Enter to Begin", items)

        # Embedded GDPC appended to .exe
        gd_emb = os.path.join(self.tmp, "godot_emb")
        os.makedirs(gd_emb)
        emb_exe = os.path.join(gd_emb, "standalone.exe")
        with open(emb_exe, "wb") as f:
            f.write(_fake_pe_bytes(0x014C))
            f.write(pck_data)
            f.write(struct.pack("<Q4s", len(pck_data), b"GDPC"))

        fp_emb = extractor.inspect_engine_fingerprint(gd_emb)
        self.assertEqual(fp_emb["engine"], "godot")
        self.assertEqual(fp_emb["arch"], "x86")
        res_emb = extractor.extract_from_game_dir(gd_emb, out_json_path=os.path.join(self.tmp, "gd2.json"))
        self.assertEqual(res_emb.extracted_count, 2)

    def test_srpg_studio_extraction(self):
        srpg_dir = os.path.join(self.tmp, "srpg_game")
        os.makedirs(os.path.join(srpg_dir, "Data"))
        with open(os.path.join(srpg_dir, "Project.srpgs"), "wb") as f:
            f.write(b"SRPG")
        with open(os.path.join(srpg_dir, "Data", "dialogue.json"), "w", encoding="utf-8") as f:
            json.dump({"message": "Raise your shields!"}, f)

        self.assertEqual(extractor.detect_extractable_engine(srpg_dir), "srpg_studio")
        res = extractor.extract_from_game_dir(srpg_dir, out_json_path=os.path.join(self.tmp, "srpg.json"))
        self.assertEqual(res.engine, "srpg_studio")
        with open(res.out_json_path, "r", encoding="utf-8") as f:
            self.assertIn("Raise your shields!", json.load(f))

    def test_android_main_activity_has_control_presets(self):
        java_p = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "android_shell", "src", "com", "lgt", "shell", "template", "MainActivity.java",
        )
        with open(java_p, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("applyControlPreset", src)
        self.assertIn("预设：RPGM 探索（默认）", src)
        self.assertIn("预设：视觉小说（快进/隐藏/存取档）", src)
        self.assertIn("预设：动作类（WASD + J/K/L/U/I/O）", src)

    def test_nwjs_and_cheat_box_es5_old_chromium_compat(self):
        for label, src in (("NWJS_PATCH_JS", patcher.NWJS_PATCH_JS), ("LGT_CHEAT_BOX_JS", cheat_box.LGT_CHEAT_BOX_JS)):
            for forbidden in (".trimStart(", ".trimEnd(", ".replaceAll(", ".padStart(", ".padEnd(", "?.", "??", "=>"):
                self.assertNotIn(forbidden, src, f"{label} contains non-ES5 syntax: {forbidden}")
            self.assertNotIn("once: true", src, f"{label} must not pass addEventListener options object")
            self.assertNotIn("once:true", src, f"{label} must not pass addEventListener options object")

        cb_src = cheat_box.LGT_CHEAT_BOX_JS
        self.assertNotIn("inset:", cb_src, "LGT_CHEAT_BOX_JS must not use CSS inset shorthand (Chrome < 87)")
        self.assertNotIn("gap:", cb_src, "LGT_CHEAT_BOX_JS must not use Flexbox gap (Chrome < 84)")
        self.assertIn("top:0;left:0;right:0;bottom:0", cb_src)
        self.assertIn("z-index:2147483000 !important", cb_src)
        self.assertIn("z-index:2147483001 !important", cb_src)
        self.assertIn("translateZ(0)", cb_src)

        if shutil.which("node"):
            cb_p = os.path.join(self.tmp, "cb_es5.js")
            with open(cb_p, "w", encoding="utf-8") as f:
                f.write(cb_src)
            cb_res = subprocess.run(["node", "--check", cb_p], capture_output=True, text=True, timeout=10)
            self.assertEqual(cb_res.returncode, 0, cb_res.stderr)

            js_p = os.path.join(self.tmp, "nw_es5.js")
            with open(js_p, "w", encoding="utf-8") as f:
                f.write(patcher.NWJS_PATCH_JS)
            harness = r'''
const assert = require("assert");
delete String.prototype.trimStart;
delete String.prototype.trimEnd;
const g = {
  __ZH_PATCH_INLINE_DICT__: { "Start Game": "开始游戏", "Line One\nLine Two": "第一行\n第二行" },
  __ZH_PATCH_LOADED__: false,
  WeakMap: undefined,
};
g.window = g;
g.document = {
  readyState: "complete",
  head: { appendChild() {} },
  body: null,
  getElementById() { return null; },
  createElement() { return { textContent: "" }; },
  addEventListener() {},
};
g.location = { href: "file:///C:/demo/www/index.html", pathname: "/C:/demo/www/index.html" };
g.addEventListener = () => {};
g.setInterval = () => 0;
g.clearInterval = () => {};
const fn = new Function("window", "document", "location", "WeakMap", "setInterval", "clearInterval", require("fs").readFileSync(process.argv[2], "utf8"));
fn(g, g.document, g.location, undefined, g.setInterval, g.clearInterval);
assert.strictEqual(g.__ZH_PATCH_TR__("  Start Game  "), "  开始游戏  ");
assert.strictEqual(g.__ZH_PATCH_TR__("  Start   Game  "), "  开始游戏  ");
assert.strictEqual(g.__ZH_PATCH_TR__("  Line One\nLine Two  "), "  第一行\n第二行  ");
process.exit(0);
'''
            hp = os.path.join(self.tmp, "es5_test.js")
            with open(hp, "w", encoding="utf-8") as f:
                f.write(harness)
            res = subprocess.run(["node", hp, js_p], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, f"Old Chromium ES5 compat failed:\n{res.stdout}\n{res.stderr}")


if __name__ == "__main__":
    unittest.main()
