# -*- coding: utf-8 -*-
import importlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import zipfile

apk_patcher = importlib.import_module("30_src.apk_patcher")
patcher = importlib.import_module("30_src.patcher")


def _get_local_header_data_offset(apk_path: str, target_name: str) -> int:
    """直接解析 ZIP Local File Header，返回条目数据区在 APK 文件中的真实字节偏移。"""
    with zipfile.ZipFile(apk_path, "r") as zf:
        zi = zf.getinfo(target_name)
        hdr_off = zi.header_offset
    with open(apk_path, "rb") as fp:
        fp.seek(hdr_off)
        sig, _ver, _flags, _comp, _modt, _modd, _crc, _csz, _usz, name_len, extra_len = struct.unpack(
            "<IHHHHHIIIHH", fp.read(30)
        )
        assert sig == 0x04034B50
        return hdr_off + 30 + name_len + extra_len


def _build_zip(path: str, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data, comp in entries:
            zi = zipfile.ZipInfo(name, date_time=(2025, 1, 1, 0, 0, 0))
            zi.compress_type = comp
            zf.writestr(zi, data)


class TestApkPatcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_apk_test_")
        self.ks_dir = os.path.join(self.tmp, "keystore")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_inspect_apk_renpy_webview_unity_and_packed(self):
        renpy_apk = os.path.join(self.tmp, "renpy.apk")
        _build_zip(renpy_apk, [
            ("AndroidManifest.xml", b"\x00\x01", zipfile.ZIP_DEFLATED),
            ("assets/x-game/x-script.rpyc", b"rpyc", zipfile.ZIP_STORED),
            ("lib/arm64-v8a/librenpython.so", b"\x7fELF", zipfile.ZIP_STORED),
        ])
        r1 = apk_patcher.inspect_apk(renpy_apk)
        self.assertEqual(r1.engine, "renpy")
        self.assertEqual(r1.sub_engine, "renpy_x")
        self.assertTrue(r1.use_x_prefix)

        rpgm_apk = os.path.join(self.tmp, "rpgm.apk")
        _build_zip(rpgm_apk, [
            ("assets/www/index.html", b"<html><body>Hi</body></html>", zipfile.ZIP_DEFLATED),
            ("assets/www/data/System.json", b"{}", zipfile.ZIP_DEFLATED),
            ("assets/www/js/rpg_core.js", b"// core", zipfile.ZIP_DEFLATED),
        ])
        r2 = apk_patcher.inspect_apk(rpgm_apk)
        self.assertEqual(r2.engine, "webview")
        self.assertEqual(r2.sub_engine, "rpgm_mv_mz")
        self.assertEqual(r2.html_entry, "assets/www/index.html")

        unity_apk = os.path.join(self.tmp, "unity.apk")
        _build_zip(unity_apk, [
            ("assets/bin/Data/level0", b"unity", zipfile.ZIP_STORED),
            ("lib/arm64-v8a/libunity.so", b"\x7fELF", zipfile.ZIP_STORED),
        ])
        r3 = apk_patcher.inspect_apk(unity_apk)
        self.assertEqual(r3.engine, "unsupported")
        self.assertEqual(r3.sub_engine, "unity")

        packed_apk = os.path.join(self.tmp, "packed.apk")
        _build_zip(packed_apk, [
            ("assets/www/index.html", b"<html></html>", zipfile.ZIP_DEFLATED),
            ("lib/arm64-v8a/libjiagu.so", b"\x7fELF", zipfile.ZIP_STORED),
        ])
        r4 = apk_patcher.inspect_apk(packed_apk)
        self.assertEqual(r4.engine, "unsupported")
        self.assertEqual(r4.sub_engine, "packed")

    def test_webview_apk_patch_align_sign_and_android_default_font(self):
        src_apk = os.path.join(self.tmp, "demo_rpgm.apk")
        _build_zip(src_apk, [
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\n\r\n", zipfile.ZIP_DEFLATED),
            ("META-INF/CERT.SF", b"old-sf", zipfile.ZIP_DEFLATED),
            ("META-INF/CERT.RSA", b"old-rsa", zipfile.ZIP_DEFLATED),
            ("resources.arsc", b"\x02\x00\x0c\x00" + b"ARSC" * 20, zipfile.ZIP_STORED),
            ("lib/arm64-v8a/libdummy.so", b"\x7fELF" + b"\x00" * 512, zipfile.ZIP_STORED),
            ("assets/www/index.html", b"<!doctype html><html><head></head><body><div>Start Game</div></body></html>", zipfile.ZIP_DEFLATED),
            ("assets/www/data/System.json", b'{"gameTitle":"Starlight"}', zipfile.ZIP_DEFLATED),
            ("assets/www/js/rmmz_core.js", b"// mz", zipfile.ZIP_DEFLATED),
        ])
        zh_json = os.path.join(self.tmp, "demo.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Start Game": "开始游戏", "Starlight": "星光传说"}, f, ensure_ascii=False)

        t0 = time.time()
        eng, out_apk, _msg = apk_patcher.patch_apk_with_json(
            zh_json, src_apk, keystore_dir=self.ks_dir
        )
        self.assertLess(time.time() - t0, 10.0)
        self.assertEqual(eng, "webview")
        self.assertTrue(os.path.isfile(out_apk))

        # 1) 验证注入内容与安卓系统默认字体标记
        with zipfile.ZipFile(out_apk, "r") as zf:
            names = zf.namelist()
            self.assertIn("assets/www/zh_patch_data.js", names)
            self.assertIn("assets/www/zh_patch_nwjs.js", names)
            self.assertIn("META-INF/MANIFEST.MF", names)
            self.assertIn("META-INF/CERT.SF", names)
            self.assertIn("META-INF/CERT.RSA", names)
            self.assertFalse(any(n.lower().endswith(".ttf") for n in names))

            data_js = zf.read("assets/www/zh_patch_data.js").decode("utf-8")
            self.assertIn("window.__ZH_PATCH_ANDROID_DEFAULT_FONT__=true;", data_js)
            self.assertIn("开始游戏", data_js)

            html_txt = zf.read("assets/www/index.html").decode("utf-8")
            self.assertEqual(html_txt.count("zh_patch_data.js"), 1)
            self.assertEqual(html_txt.count("zh_patch_nwjs.js"), 1)

            sf_txt = zf.read("META-INF/CERT.SF").decode("utf-8")
            self.assertIn("X-Android-APK-Signed: 2", sf_txt)
            self.assertNotIn("old-sf", sf_txt)

        # 2) 验证真实数据偏移对齐（.so 4096B，resources.arsc 4B）
        so_off = _get_local_header_data_offset(out_apk, "lib/arm64-v8a/libdummy.so")
        arsc_off = _get_local_header_data_offset(out_apk, "resources.arsc")
        self.assertEqual(so_off % 4096, 0, f"libdummy.so offset {so_off} is not 4096-aligned")
        self.assertEqual(arsc_off % 4, 0, f"resources.arsc offset {arsc_off} is not 4-aligned")

        # 3) 验证 APK v2 签名通过 & 篡改任意 1 字节必然失败
        ok, vmsg = apk_patcher.verify_apk_v2_signature(out_apk)
        self.assertTrue(ok, vmsg)

        tampered = os.path.join(self.tmp, "tampered.apk")
        with open(out_apk, "rb") as rf:
            buf = bytearray(rf.read())
        buf[0] ^= 0x01
        with open(tampered, "wb") as wf:
            wf.write(buf)
        t_ok, _ = apk_patcher.verify_apk_v2_signature(tampered)
        self.assertFalse(t_ok)

        # 4) 验证二次重打幂等性（不会重复注入 <script>）
        out_apk2 = os.path.join(self.tmp, "demo_rpgm_v2.apk")
        apk_patcher.patch_apk_with_json(zh_json, out_apk, out_apk_path=out_apk2, keystore_dir=self.ks_dir)
        with zipfile.ZipFile(out_apk2, "r") as zf:
            html2 = zf.read("assets/www/index.html").decode("utf-8")
        self.assertEqual(html2.count("zh_patch_data.js"), 1)
        self.assertEqual(html2.count("zh_patch_nwjs.js"), 1)
        self.assertTrue(apk_patcher.verify_apk_v2_signature(out_apk2)[0])

        # 5) 若本机有 node，验证安卓默认字体 vs PC 黑体切换逻辑
        if shutil.which("node"):
            js_path = os.path.join(self.tmp, "zh_patch_nwjs.js")
            with open(js_path, "w", encoding="utf-8") as f:
                f.write(patcher.NWJS_PATCH_JS)
            harness = r'''
const assert = require("assert");
function runCase(androidFlag) {
  const g = {
    __ZH_PATCH_ANDROID_DEFAULT_FONT__: androidFlag,
    __ZH_PATCH_INLINE_DICT__: { "Start Game": "开始游戏" },
    __ZH_PATCH_LOADED__: false,
  };
  const styles = [];
  g.window = g;
  g.document = {
    readyState: "complete",
    head: { appendChild(el) { styles.push(el); } },
    body: null,
    getElementById() { return null; },
    createElement() { return { textContent: "" }; },
    addEventListener() {},
  };
  g.location = { href: "file:///android_asset/www/index.html", pathname: "/android_asset/www/index.html" };
  g.addEventListener = () => {};
  g.Window_Base = function() {};
  g.Window_Base.prototype.standardFontFace = () => "GameFont";
  g.Game_System = function() {};
  g.Game_System.prototype.mainFontFace = () => "rmmz-mainfont";
  const fn = new Function("window", "document", "location", "Window_Base", "Game_System", require("fs").readFileSync(process.argv[2], "utf8"));
  fn(g, g.document, g.location, g.Window_Base, g.Game_System);
  return {
    std: new g.Window_Base().standardFontFace(),
    mz: new g.Game_System().mainFontFace(),
    css: styles[0] ? styles[0].textContent : "",
  };
}
const a = runCase(true);
assert.strictEqual(a.std, "sans-serif");
assert.strictEqual(a.mz, "sans-serif");
assert(!a.css.includes("SimHei"), "Android CSS must use system default font, not SimHei");

const p = runCase(false);
assert(p.std.includes("SimHei"), "PC must stay anchored to SimHei");
assert(p.css.includes("SimHei"), "PC CSS must stay anchored to SimHei");
process.exit(0);
'''
            hp = os.path.join(self.tmp, "font_check.js")
            with open(hp, "w", encoding="utf-8") as f:
                f.write(harness)
            res = subprocess.run(["node", hp, js_path], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, f"Node font test failed:\n{res.stdout}\n{res.stderr}")

    def test_renpy_apk_patch_system_default_font_and_keystore_reuse(self):
        src_apk = os.path.join(self.tmp, "demo_renpy.apk")
        _build_zip(src_apk, [
            ("assets/x-game/x-script.rpyc", b"rpyc", zipfile.ZIP_STORED),
            ("assets/x-game/x-z_zh_patch.rpyc", b"stale-bytecode", zipfile.ZIP_STORED),
            ("lib/arm64-v8a/librenpython.so", b"\x7fELF" + b"\x00" * 200, zipfile.ZIP_STORED),
        ])
        zh_json = os.path.join(self.tmp, "renpy.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Good morning!": "早上好！"}, f, ensure_ascii=False)

        eng, out1, _ = apk_patcher.patch_apk_with_json(zh_json, src_apk, keystore_dir=self.ks_dir)
        self.assertEqual(eng, "renpy")
        with zipfile.ZipFile(out1, "r") as zf:
            names = zf.namelist()
            self.assertIn("assets/x-game/x-z_zh_patch.rpy", names)
            self.assertIn("assets/x-game/x-zh_patch.json", names)
            self.assertNotIn("assets/x-game/x-z_zh_patch.rpyc", names)
            self.assertFalse(any(n.lower().endswith((".ttf", ".otf", ".ttc")) for n in names))
            rpy_txt = zf.read("assets/x-game/x-z_zh_patch.rpy").decode("utf-8")
            self.assertIn('renpy.file("zh_patch.json")', rpy_txt)
            self.assertIn("_zh_pick_android_system_font", rpy_txt)
            js_obj = json.loads(zf.read("assets/x-game/x-zh_patch.json").decode("utf-8"))
            self.assertEqual(js_obj["Good morning!"], "早上好！")

        self.assertEqual(_get_local_header_data_offset(out1, "lib/arm64-v8a/librenpython.so") % 4096, 0)
        ok1, msg1 = apk_patcher.verify_apk_v2_signature(out1)
        self.assertTrue(ok1, msg1)

        # 验证相同 keystore_dir 复用完全相同的 RSA 证书（保证后续更新可覆盖安装）
        cert1 = apk_patcher.load_or_create_apk_signer(self.ks_dir).cert_der
        out2 = os.path.join(self.tmp, "demo_renpy_re.apk")
        apk_patcher.patch_apk_with_json(zh_json, src_apk, out_apk_path=out2, keystore_dir=self.ks_dir)
        cert2 = apk_patcher.load_or_create_apk_signer(self.ks_dir).cert_der
        self.assertEqual(cert1, cert2)
        self.assertTrue(apk_patcher.verify_apk_v2_signature(out2)[0])

    def test_aligned_apk_zip_writer_32bit_unsigned_no_zip64_and_limits(self):
        out_zip = os.path.join(self.tmp, "aligned_u32.apk")
        with apk_patcher._AlignedApkZipWriter(out_zip) as zw:
            zw.write_entry("AndroidManifest.xml", b"<manifest/>", zipfile.ZIP_DEFLATED)
            zw.write_entry("lib/arm64-v8a/libdemo.so", b"\x7fELF" + b"\x11" * 120, zipfile.ZIP_STORED)
            zw.write_entry("assets/中文测试.txt", "你好安卓".encode("utf-8"), zipfile.ZIP_STORED)

        with zipfile.ZipFile(out_zip, "r") as zf:
            self.assertIsNone(zf.testzip())
            self.assertEqual(zf.read("assets/中文测试.txt").decode("utf-8"), "你好安卓")
            self.assertTrue(zf.getinfo("assets/中文测试.txt").flag_bits & 0x0800)

        self.assertEqual(_get_local_header_data_offset(out_zip, "lib/arm64-v8a/libdemo.so") % 4096, 0)
        self.assertEqual(_get_local_header_data_offset(out_zip, "assets/中文测试.txt") % 4, 0)
        with open(out_zip, "rb") as rf:
            raw_tail = rf.read()[-256:]
        self.assertNotIn(b"PK\x06\x06", raw_tail)
        self.assertNotIn(b"PK\x06\x07", raw_tail)

        # 验证 >2 GiB 且 <4 GiB 的无符号 32 位偏移可正常写入标准 CD/EOCD（不触发 ZIP64）
        dummy = os.path.join(self.tmp, "u32_sim.bin")
        with apk_patcher._AlignedApkZipWriter(dummy) as zw:
            zw._entries.append((0, 0, 0, 0, 0, 10, 10, 0x80001000, b"big.dat", 0o644 << 16))
            tail = zw._finish_cd_and_eocd(cd_offset_override=0x80002000)
            self.assertNotIn(b"PK\x06\x06", tail)
            eocd_off = tail.rfind(b"PK\x05\x06")
            self.assertGreaterEqual(eocd_off, 0)
            import struct as _st
            _cd_sz, cd_off = _st.unpack_from("<II", tail, eocd_off + 12)
            self.assertEqual(cd_off, 0x80002000)

        # 验证超过 4 GB 上限或 65,535 条目硬上限时明确报错拦截
        over_zip = os.path.join(self.tmp, "over_u32.bin")
        with self.assertRaises(RuntimeError) as ctx_sz:
            zw = apk_patcher._AlignedApkZipWriter(over_zip)
            try:
                zw._entries.append((0, 0, 0, 0, 0, 10, 10, 0xFFFFFFFF, b"too_big.dat", 0o644 << 16))
                zw._finish_cd_and_eocd(cd_offset_override=0xFFFFF000)
            finally:
                zw._fp.close()
        self.assertIn("4 GB", str(ctx_sz.exception))

        over_cnt = os.path.join(self.tmp, "over_cnt.bin")
        with self.assertRaises(RuntimeError) as ctx_cnt:
            zw = apk_patcher._AlignedApkZipWriter(over_cnt)
            try:
                zw._entries = [(0, 0, 0, 0, 0, 0, 0, 0, b"a", 0)] * apk_patcher.ANDROID_APK_MAX_ENTRIES
                zw.write_entry("one_more.txt", b"x", zipfile.ZIP_STORED)
            finally:
                zw._fp.close()
        self.assertIn("65,535", str(ctx_cnt.exception))

    def test_reject_same_output_path_and_unsupported_apk(self):
        unity_apk = os.path.join(self.tmp, "u.apk")
        _build_zip(unity_apk, [("assets/bin/Data/level0", b"x", zipfile.ZIP_STORED)])
        zh_json = os.path.join(self.tmp, "z.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Hello": "你好"}, f, ensure_ascii=False)
        with self.assertRaises(RuntimeError):
            apk_patcher.patch_apk_with_json(zh_json, unity_apk, keystore_dir=self.ks_dir)

        renpy_apk = os.path.join(self.tmp, "r.apk")
        _build_zip(renpy_apk, [("assets/x-game/x-a.rpyc", b"x", zipfile.ZIP_STORED)])
        with self.assertRaises(ValueError):
            apk_patcher.patch_apk_with_json(zh_json, renpy_apk, out_apk_path=renpy_apk, keystore_dir=self.ks_dir)

    def test_webview_script_injected_before_main_js_and_fallback(self):
        html_with_main = (
            "<html><head><title>DemoQuest</title></head>"
            '<body><script src="js/plugins.js"></script>'
            '<script type="text/javascript" src="js/main.js"></script></body></html>'
        )
        patched = apk_patcher._inject_webview_html_scripts(html_with_main)
        self.assertEqual(patched.count("zh_patch_data.js"), 1)
        self.assertEqual(patched.count("zh_patch_nwjs.js"), 1)
        self.assertLess(patched.index("zh_patch_data.js"), patched.index("js/main.js"))
        self.assertLess(patched.index("zh_patch_nwjs.js"), patched.index("js/main.js"))

        # 再次注入应幂等且保持在 main.js 之前
        patched2 = apk_patcher._inject_webview_html_scripts(patched)
        self.assertEqual(patched2.count("zh_patch_data.js"), 1)
        self.assertLess(patched2.index("zh_patch_nwjs.js"), patched2.index("js/main.js"))

        # 无 main.js 时回退至 </body> 前
        html_no_main = "<html><body><div>Hi</div></body></html>"
        fallback = apk_patcher._inject_webview_html_scripts(html_no_main)
        self.assertLess(fallback.index("zh_patch_data.js"), fallback.index("</body>"))

    def test_inspect_apk_extracts_game_title_and_html_title_fallback(self):
        sys_apk = os.path.join(self.tmp, "opaque_pkg.apk")
        _build_zip(sys_apk, [
            ("assets/www/index.html", b"<html><head><title>FallbackTitle</title></head><body></body></html>", zipfile.ZIP_DEFLATED),
            ("assets/www/data/System.json", b'{"gameTitle":"DemoQuest Chronicles"}', zipfile.ZIP_DEFLATED),
            ("assets/www/js/rpg_core.js", b"// mv", zipfile.ZIP_DEFLATED),
        ])
        r1 = apk_patcher.inspect_apk(sys_apk)
        self.assertEqual(r1.game_title, "DemoQuest Chronicles")

        html_apk = os.path.join(self.tmp, "html_only.apk")
        _build_zip(html_apk, [
            ("assets/www/index.html", b"<html><head><title>Starlight   Saga</title></head><body></body></html>", zipfile.ZIP_DEFLATED),
        ])
        r2 = apk_patcher.inspect_apk(html_apk)
        self.assertEqual(r2.game_title, "Starlight Saga")

    def test_match_check_and_auto_find_translated_json(self):
        out_dir = os.path.join(self.tmp, "50_output")
        os.makedirs(out_dir, exist_ok=True)

        # 构造 APK（文件名不直观，但 System.json gameTitle 为 DemoQuest）
        apk_path = os.path.join(self.tmp, "DemoQuest_android_exp.apk")
        _build_zip(apk_path, [
            ("assets/www/index.html", b"<html><head><title>DemoQuest</title></head><body></body></html>", zipfile.ZIP_DEFLATED),
            ("assets/www/data/System.json", b'{"gameTitle":"DemoQuest"}', zipfile.ZIP_DEFLATED),
            ("assets/www/js/rpg_core.js", b"// mv", zipfile.ZIP_DEFLATED),
        ])

        j_demo_old = os.path.join(out_dir, "demo_quest_v0.9_extracted.zh.json")
        j_demo_new = os.path.join(out_dir, "DemoQuest_v1.2_win_extracted.zh.json")
        j_other = os.path.join(out_dir, "OtherWorld_V0_35_0_0_win_extracted.zh.json")
        j_generic = os.path.join(out_dir, "ManualTransFile.zh.json")
        for p, t in (
            (j_demo_old, 1000.0),
            (j_demo_new, 2000.0),
            (j_other, 3000.0),
            (j_generic, 4000.0),
        ):
            with open(p, "w", encoding="utf-8") as f:
                f.write("{}")
            os.utime(p, (t, t))

        # 自动匹配应选中同游戏最新译文，忽略更新的其他游戏与通用文件名
        picked = apk_patcher.find_matching_translated_json(apk_path, output_dir=out_dir, apk_title="DemoQuest")
        self.assertEqual(picked, j_demo_new)

        # 无匹配目标应返回空串（绝不误填 OtherWorld）
        unmatched_apk = os.path.join(self.tmp, "UnrelatedGame_android_exp.apk")
        _build_zip(unmatched_apk, [
            ("assets/www/index.html", b"<html><head><title>UnrelatedGame</title></head><body></body></html>", zipfile.ZIP_DEFLATED),
        ])
        self.assertEqual(
            apk_patcher.find_matching_translated_json(unmatched_apk, output_dir=out_dir, apk_title="UnrelatedGame"),
            "",
        )

        # 错配检查：DemoQuest vs OtherWorld 必须拦截并给出清晰警告
        ok_bad, warn_bad = apk_patcher.check_apk_json_match(apk_path, j_other)
        self.assertFalse(ok_bad)
        self.assertIn("DemoQuest", warn_bad)
        self.assertIn("OtherWorld", warn_bad)

        # 匹配检查：驼峰/版本号、内部标题、通用文件名、父目录 zh_patch.json 均放行
        self.assertTrue(apk_patcher.check_apk_json_match(apk_path, j_demo_new)[0])
        self.assertTrue(apk_patcher.check_apk_json_match(apk_path, j_generic)[0])

        opaque_apk = os.path.join(self.tmp, "pkg_v1_android_exp.apk")
        _build_zip(opaque_apk, [
            ("assets/www/data/System.json", b'{"gameTitle":"Crystal Haven"}', zipfile.ZIP_DEFLATED),
            ("assets/www/index.html", b"<html></html>", zipfile.ZIP_DEFLATED),
        ])
        j_crystal = os.path.join(out_dir, "crystal_haven_extracted.zh.json")
        with open(j_crystal, "w", encoding="utf-8") as f:
            f.write("{}")
        self.assertTrue(apk_patcher.check_apk_json_match(opaque_apk, j_crystal)[0])

        # 父目录含游戏名的 zh_patch.json 应正常判定匹配/不匹配
        pc_patch_dir = os.path.join(self.tmp, "DemoQuest_PC", "www")
        os.makedirs(pc_patch_dir, exist_ok=True)
        pc_patch_json = os.path.join(pc_patch_dir, "zh_patch.json")
        with open(pc_patch_json, "w", encoding="utf-8") as f:
            f.write("{}")
        self.assertTrue(apk_patcher.check_target_json_match(apk_path, pc_patch_json)[0])
        self.assertFalse(apk_patcher.check_target_json_match(unmatched_apk, pc_patch_json)[0])


if __name__ == "__main__":
    unittest.main()
