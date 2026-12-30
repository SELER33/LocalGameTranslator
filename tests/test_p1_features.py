# -*- coding: utf-8 -*-
import asyncio
import http.server
import importlib
import json
import os
import shutil
import socketserver
import struct
import subprocess
import tempfile
import threading
import unittest

config_mod = importlib.import_module("30_src.config")
extractor = importlib.import_module("30_src.extractor")
glossary_mod = importlib.import_module("30_src.glossary")
memory_mod = importlib.import_module("30_src.memory")
patcher = importlib.import_module("30_src.patcher")
proofreader = importlib.import_module("30_src.proofreader")
translator = importlib.import_module("30_src.translator")


def _marshal_long(n: int) -> bytes:
    if n == 0:
        return b"\x00"
    if 0 < n < 123:
        return bytes([n + 5])
    if -123 < n < 0:
        return bytes([(n - 5) & 0xFF])
    if n > 0:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "little")
        return bytes([len(raw)]) + raw
    raise NotImplementedError("helper handles non-negative & small negative ints")


def _marshal_sym(name: str) -> bytes:
    b = name.encode("utf-8")
    return b":" + _marshal_long(len(b)) + b


def _marshal_utf8_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return b'I"' + _marshal_long(len(b)) + b + _marshal_long(1) + _marshal_sym("E") + b"T"


class _MockOpenAIHandler(http.server.BaseHTTPRequestHandler):
    received_headers = []
    received_payloads = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        _MockOpenAIHandler.received_headers.append(dict(self.headers))
        _MockOpenAIHandler.received_payloads.append(body)
        prompt = body["messages"][-1]["content"]
        if "Hello, %s!" in prompt:
            out = "你好，%s！"
        elif "Open the ancient door." in prompt:
            out = "打开古老的大门。"
        elif "古い塔の記録" in prompt:
            out = "古老高塔的记录"
        elif "Unique Starter" in prompt:
            out = "独特开局"
        elif "Sex Skills" in prompt:
            out = "性技能"
        elif "Lust Damage:" in prompt:
            out = "情欲伤害："
        else:
            out = "测试译文输出。"
        resp = json.dumps({
            "choices": [{"message": {"content": out}}],
            "usage": {"completion_tokens": 8},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


class TestP1Features(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_p1_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # P1-1: Proofreader & Live Hot-Patch
    # ------------------------------------------------------------------
    def test_proofreader_analysis_filter_and_hot_patch(self):
        rev_path = os.path.join(self.tmp, "demo_review.txt")
        with open(rev_path, "w", encoding="utf-8") as f:
            f.write("# 待复核 1 条\n\n[repeat_loop]\nSRC: Retry failed line.\nZH : 重复失败行。\n")
        rmap = proofreader.load_review_reasons(rev_path)
        self.assertEqual(rmap.get("Retry failed line."), "repeat_loop")

        data = {
            "MTool_Meta_DO_NOT_REMOVE": "{}",
            "Hello %s!": "你好！",  # missing placeholder %s
            "Retry failed line.": "重复失败行。",
            "Short": (
                "这是一段用于测试长度异常检测功能的明显超出原文正常字数比例上限的非常冗长且不包含任何连续循环片段的"
                "中文说明性文字样例，专门验证校对器能否准确识别译文异常膨胀问题并打上长度异常标签，同时不会误判为复读机循环现象。"
            ),
            "This English line was never translated at all.": "This English line was never translated at all.",
            "Good morning!": "早上好！",
        }
        entries = proofreader.analyze_translations(data, primary_lang="en", review_map=rmap)
        self.assertEqual(len(entries), 5)
        self.assertEqual(len(proofreader.filter_entries(entries, "placeholder")), 1)
        self.assertEqual(len(proofreader.filter_entries(entries, "failed")), 1)
        self.assertEqual(len(proofreader.filter_entries(entries, "length")), 1)
        self.assertEqual(len(proofreader.filter_entries(entries, "untranslated")), 1)
        self.assertEqual(len(proofreader.filter_entries(entries, "issues")), 4)
        self.assertEqual(len(proofreader.filter_entries(entries, "all", keyword="morning")), 1)

        # Save + hot-patch into a mock NW.js game directory
        game = os.path.join(self.tmp, "nw_hot")
        os.makedirs(game)
        with open(os.path.join(game, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><body>Hi</body></html>")
        zh_json = os.path.join(self.tmp, "demo.zh.json")
        data["Hello %s!"] = "你好 %s！"
        saved, pmsg = proofreader.save_and_hot_patch(zh_json, data, game_dir=game)
        self.assertEqual(saved, zh_json)
        self.assertIn("NW.js", pmsg)
        with open(os.path.join(game, "zh_patch.json"), encoding="utf-8") as f:
            hot_dict = json.load(f)
        self.assertEqual(hot_dict["Hello %s!"], "你好 %s！")

    # ------------------------------------------------------------------
    # P1-2: Translation Memory / Incremental Version Upgrade
    # ------------------------------------------------------------------
    def test_translation_memory_upgrade_reuse(self):
        v1 = os.path.join(self.tmp, "v1.zh.json")
        v2 = os.path.join(self.tmp, "v2.zh.json")
        with open(v1, "w", encoding="utf-8") as f:
            json.dump({
                "MTool_Meta_DO_NOT_REMOVE": "meta",
                "Start Game": "开始游戏",
                "Line one\nLine two": "第一行\n第二行",
                "Untranslated": "Untranslated",
            }, f, ensure_ascii=False)
        with open(v2, "w", encoding="utf-8") as f:
            json.dump({"Start Game": "开始冒险"}, f, ensure_ascii=False)

        tm = memory_mod.load_translation_memory([v1, v2])
        self.assertEqual(tm.size, 2)
        # Later file overrides earlier file
        self.assertEqual(tm.lookup("Start Game"), "开始冒险")
        # Normalized whitespace/CRLF match preserves outer spaces
        self.assertEqual(tm.lookup("  Line one \r\n Line two  "), "  第一行\n第二行  ")
        self.assertIsNone(tm.lookup("Untranslated"))

        diff = tm.preview_upgrade(["Start Game", "Line one\r\nLine two", "Brand New Quest"])
        self.assertEqual(diff, {"total": 3, "reused": 2, "new_or_changed": 1})

    # ------------------------------------------------------------------
    # P1-3: Speaker & Sliding-Window Context Mode
    # ------------------------------------------------------------------
    def test_context_mode_speaker_and_prompt(self):
        self.assertEqual(glossary_mod.extract_speaker_hint("\\N<Captain>Hold the line!"), "Captain")
        self.assertEqual(glossary_mod.extract_speaker_hint("【勇者】出发吧！"), "勇者")
        self.assertEqual(glossary_mod.extract_speaker_hint("Alice: Nice to meet you."), "Alice")
        self.assertIsNone(glossary_mod.extract_speaker_hint("Note: Press F1 for help."))

        keys = [
            "We reached the old castle.",
            "\\N<Captain>Stay alert, everyone.",
            "I hear footsteps ahead.",
        ]
        ctx_map = translator.build_context_map(
            keys, [0, 1, 2], speaker_meta={"We reached the old castle.": "Guide"}, window_size=2
        )
        prev2, spk2 = ctx_map[translator.text_hash(keys[2])]
        self.assertEqual(prev2, [keys[0], keys[1]])
        self.assertEqual(spk2, "Captain")

        g = glossary_mod.Glossary(terms={"castle": "古堡"})
        prompt = g.build_prompt(keys[2], "zh", context_lines=prev2, speaker=spk2)
        self.assertIn("前文1：We reached the old castle.", prompt)
        self.assertIn("当前说话人：Captain", prompt)

        cfg = config_mod.AppConfig(context_mode=True, micro_batch_size=6)
        units = translator.build_work_units([(translator.text_hash(k), k) for k in keys], g, cfg)
        self.assertTrue(all(len(u) == 1 for u in units))

    # ------------------------------------------------------------------
    # P1-4: External OpenAI-Compatible API & Hybrid Refinement
    # ------------------------------------------------------------------
    def test_external_api_and_hybrid_refinement(self):
        self.assertEqual(
            translator.normalize_openai_chat_url("http://127.0.0.1:11434/v1"),
            "http://127.0.0.1:11434/v1/chat/completions",
        )
        self.assertEqual(
            translator.normalize_openai_chat_url("https://api.example.com"),
            "https://api.example.com/v1/chat/completions",
        )

        _MockOpenAIHandler.received_headers.clear()
        _MockOpenAIHandler.received_payloads.clear()
        httpd = socketserver.TCPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            base = f"http://127.0.0.1:{port}/v1"
            ok, msg = translator.test_external_api_connection(base, "sk-test-token", "demo-model")
            self.assertTrue(ok, msg)

            cfg = config_mod.AppConfig(
                api_mode="hybrid",
                external_api_base_url=base,
                external_api_key="sk-test-token",
                external_api_model="demo-model",
                external_api_concurrency=2,
            )
            g = glossary_mod.Glossary()
            ckpt = os.path.join(self.tmp, "ckpt.jsonl")
            failed = [("Hello, %s!", "Hello, %s!", "missing_placeholder:%s")]
            refined, rem, cnt = asyncio.run(
                translator.refine_failed_with_external_api(failed, "en", g, cfg, ckpt_path=ckpt)
            )
            self.assertEqual(cnt, 1)
            self.assertEqual(rem, [])
            self.assertEqual(refined[translator.text_hash("Hello, %s!")], "你好，%s！")
            # Verify Bearer header & absence of llama-only keys
            last_hdr = _MockOpenAIHandler.received_headers[-1]
            last_pay = _MockOpenAIHandler.received_payloads[-1]
            self.assertEqual(last_hdr.get("Authorization"), "Bearer sk-test-token")
            self.assertNotIn("top_k", last_pay)
            self.assertNotIn("repeat_penalty", last_pay)
            self.assertEqual(last_pay["messages"][0]["role"], "system")
            self.assertEqual(last_pay["messages"][0]["content"], config_mod.DEFAULT_EXTERNAL_SYSTEM_PROMPT)

            # External-only batch run (also exercises outer style tag strip/re-wrap!)
            todo = [
                (translator.text_hash("Open the ancient door."), "Open the ancient door."),
                (translator.text_hash("{size=-8}Open the ancient door.{/size}"), "{size=-8}Open the ancient door.{/size}"),
                (translator.text_hash("UniqueStarter"), "UniqueStarter"),
                (translator.text_hash("-SexSkills-"), "-SexSkills-"),
                (translator.text_hash("LustDamage:"), "LustDamage:"),
            ]
            res_map, fails, _st = asyncio.run(
                translator.run_batch_async(
                    base, todo, "en", g, cfg, None, 1,
                    is_external=True, api_key="sk-test-token", model_name="demo-model",
                )
            )
            self.assertEqual(fails, [])
            self.assertEqual(res_map[todo[0][0]], "打开古老的大门。")
            self.assertEqual(res_map[todo[1][0]], "{size=-8}打开古老的大门。{/size}")
            self.assertEqual(res_map[todo[2][0]], "独特开局")
            self.assertEqual(res_map[todo[3][0]], "-性技能-")
            self.assertEqual(res_map[todo[4][0]], "情欲伤害：")
        finally:
            httpd.shutdown()
            httpd.server_close()

    # ------------------------------------------------------------------
    # P1-5: Expanded Engines (Kirikiri, RPGM Ruby, Wolf, Unity, Twine, Tyrano)
    # ------------------------------------------------------------------
    def test_kirikiri_extract_patch_and_uninstall(self):
        kr = os.path.join(self.tmp, "krkr_game")
        os.makedirs(os.path.join(kr, "data", "scenario"))
        with open(os.path.join(kr, "data.xp3"), "wb") as f:
            f.write(b"XP3\r\n")
        ks_path = os.path.join(kr, "data", "scenario", "ch1.ks")
        orig_ks = '; header\n【Hero】Good morning![l][r]\n[link text="Open gate" target="*g"]\n'
        with open(ks_path, "w", encoding="utf-16") as f:
            f.write(orig_ks)

        res = extractor.extract_from_game_dir(kr, os.path.join(self.tmp, "kr.json"))
        self.assertEqual(res.engine, "kirikiri")
        self.assertIsNotNone(res.meta_json_path)
        with open(res.out_json_path, encoding="utf-8") as f:
            ext_d = json.load(f)
        self.assertIn("Good morning!", ext_d)
        self.assertIn("Open gate", ext_d)

        zh_json = os.path.join(self.tmp, "kr.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Hero": "勇者", "Good morning!": "早上好！", "Open gate": "打开大门"}, f, ensure_ascii=False)
        eng, _ = patcher.install_patch_to_game(zh_json, kr)
        self.assertEqual(eng, "kirikiri")
        with open(ks_path, "r", encoding="utf-16") as f:
            patched_txt = f.read()
        self.assertIn("【勇者】早上好！[l][r]", patched_txt)
        self.assertIn('text="打开大门"', patched_txt)

        u_eng, _ = patcher.uninstall_patch_from_game(kr)
        self.assertEqual(u_eng, "kirikiri")
        with open(ks_path, "r", encoding="utf-16") as f:
            self.assertEqual(f.read(), orig_ks)

    def test_rpgm_ruby_marshal_extract_and_patch(self):
        ace = os.path.join(self.tmp, "ace_game")
        data_dir = os.path.join(ace, "Data")
        os.makedirs(data_dir)
        # Construct genuine Ruby Marshal 4.8 binary for System.rvdata2 and Map001.rvdata2
        # System: RPG::System object with @game_title, @currency_unit, and Table userdef
        sys_blob = (
            b"\x04\x08"
            + b"o" + _marshal_sym("RPG::System") + _marshal_long(3)
            + _marshal_sym("@game_title") + _marshal_utf8_str("Crystal Saga")
            + _marshal_sym("@currency_unit") + _marshal_utf8_str("Gold")
            + _marshal_sym("@note") + _marshal_utf8_str("<SecretTag: 99>")
        )
        with open(os.path.join(data_dir, "System.rvdata2"), "wb") as f:
            f.write(sys_blob)

        # Map001: Array of [RPG::EventCommand(401), RPG::EventCommand(102), RPG::EventCommand(355), Table]
        cmd_401 = (
            b"o" + _marshal_sym("RPG::EventCommand") + _marshal_long(2)
            + _marshal_sym("@code") + b"i" + _marshal_long(401)
            + _marshal_sym("@parameters") + b"[" + _marshal_long(1) + _marshal_utf8_str("Welcome adventurer!")
        )
        # Reuse existing symbols via symlink ';' (0=RPG::EventCommand, 1=@code, 2=@parameters)
        cmd_102 = (
            b"o;" + _marshal_long(0) + _marshal_long(2)
            + b";" + _marshal_long(1) + b"i" + _marshal_long(102)
            + b";" + _marshal_long(2) + b"[" + _marshal_long(1) + b"[" + _marshal_long(1) + _marshal_utf8_str("Accept Quest")
        )
        cmd_355 = (
            b"o;" + _marshal_long(0) + _marshal_long(2)
            + b";" + _marshal_long(1) + b"i" + _marshal_long(355)
            + b";" + _marshal_long(2) + b"[" + _marshal_long(1) + _marshal_utf8_str("$game_switches[1] = true")
        )
        tbl_u = b"u" + _marshal_sym("Table") + _marshal_long(4) + b"\x01\x00\x00\x00"
        map_blob = b"\x04\x08[" + _marshal_long(4) + cmd_401 + cmd_102 + cmd_355 + tbl_u
        with open(os.path.join(data_dir, "Map001.rvdata2"), "wb") as f:
            f.write(map_blob)

        res = extractor.extract_from_game_dir(ace, os.path.join(self.tmp, "ace.json"))
        self.assertEqual(res.engine, "rpgm_ruby")
        with open(res.out_json_path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertIn("Crystal Saga", d)
        self.assertIn("Welcome adventurer!", d)
        self.assertIn("Accept Quest", d)
        self.assertNotIn("<SecretTag: 99>", d)
        self.assertNotIn("$game_switches[1] = true", d)

        zh_json = os.path.join(self.tmp, "ace.zh.json")
        with open(zh_json, "w", encoding="utf-8") as f:
            json.dump({"Crystal Saga": "水晶传说", "Welcome adventurer!": "欢迎冒险者！"}, f, ensure_ascii=False)
        eng, _ = patcher.install_patch_to_game(zh_json, ace)
        self.assertEqual(eng, "rpgm_ruby")
        self.assertTrue(os.path.isfile(os.path.join(ace, "zh_patch_rgss.rb")))
        patcher.uninstall_patch_from_game(ace)
        self.assertFalse(os.path.isfile(os.path.join(ace, "zh_patch_rgss.rb")))

    def test_wolf_and_unity_extract_patch_uninstall(self):
        # Wolf RPG Editor (JSON + binary .mps string)
        wolf = os.path.join(self.tmp, "wolf_game")
        os.makedirs(os.path.join(wolf, "Data", "BasicData"))
        os.makedirs(os.path.join(wolf, "Data", "MapData"))
        db_json = os.path.join(wolf, "Data", "BasicData", "db.json")
        with open(db_json, "w", encoding="utf-8") as f:
            json.dump({"title": "Wolf Adventure"}, f)
        raw_s = "Hello from binary map!".encode("utf-8") + b"\x00"
        with open(os.path.join(wolf, "Data", "MapData", "m1.mps"), "wb") as f:
            f.write(b"\x00\x00" + struct.pack("<I", len(raw_s)) + raw_s)

        res_w = extractor.extract_from_game_dir(wolf, os.path.join(self.tmp, "wolf.json"))
        self.assertEqual(res_w.engine, "wolf")
        with open(res_w.out_json_path, encoding="utf-8") as f:
            wd = json.load(f)
        self.assertIn("Wolf Adventure", wd)
        self.assertIn("Hello from binary map!", wd)

        w_zh = os.path.join(self.tmp, "wolf.zh.json")
        with open(w_zh, "w", encoding="utf-8") as f:
            json.dump({"Wolf Adventure": "狼之冒险"}, f, ensure_ascii=False)
        patcher.install_patch_to_game(w_zh, wolf)
        with open(db_json, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["title"], "狼之冒险")
        patcher.uninstall_patch_from_game(wolf)
        with open(db_json, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["title"], "Wolf Adventure")

        # Unity (BepInEx + XUnity.AutoTranslator)
        uni = os.path.join(self.tmp, "unity_game")
        os.makedirs(os.path.join(uni, "BepInEx", "Translation", "en", "Text"))
        with open(os.path.join(uni, "BepInEx", "Translation", "en", "Text", "_AutoGeneratedTranslations.txt"), "w", encoding="utf-8") as f:
            f.write("Total Score \\= 100\\nPress Start to continue!=Total Score \\= 100\\nPress Start to continue!\n")
        res_u = extractor.extract_from_game_dir(uni, os.path.join(self.tmp, "uni.json"))
        self.assertEqual(res_u.engine, "unity")
        with open(res_u.out_json_path, encoding="utf-8") as f:
            ud = json.load(f)
        self.assertIn("Total Score = 100\nPress Start to continue!", ud)

        u_zh = os.path.join(self.tmp, "uni.zh.json")
        with open(u_zh, "w", encoding="utf-8") as f:
            json.dump({"Total Score = 100\nPress Start to continue!": "总分 = 100\n按开始键继续！"}, f, ensure_ascii=False)
        eng, _ = patcher.install_patch_to_game(u_zh, uni)
        self.assertEqual(eng, "unity")
        xdict = os.path.join(uni, "BepInEx", "Translation", "zh", "Text", "_LocalGameTranslator.txt")
        self.assertTrue(os.path.isfile(xdict))
        with open(xdict, encoding="utf-8") as f:
            self.assertIn("Total Score \\= 100\\nPress Start to continue!=总分 \\= 100\\n按开始键继续！", f.read())
        patcher.uninstall_patch_from_game(uni)
        self.assertFalse(os.path.isfile(xdict))

    def test_twine_standalone_inline_and_tyrano_runtime_hooks(self):
        # 1. Standalone Twine HTML (no package.json -> inline dict)
        tw = os.path.join(self.tmp, "tw_standalone")
        os.makedirs(tw)
        tw_html = os.path.join(tw, "MyStory.html")
        orig_html = '<html><body><tw-storydata><tw-passagedata name="Start">Enter the tower.</tw-passagedata></tw-storydata></body></html>'
        with open(tw_html, "w", encoding="utf-8") as f:
            f.write(orig_html)
        zh = os.path.join(self.tmp, "tw.zh.json")
        with open(zh, "w", encoding="utf-8") as f:
            json.dump({"Enter the tower.": "进入高塔。", "Good morning!": "早上好！", "Open Door": "推开门"}, f, ensure_ascii=False)
        eng, _ = patcher.install_patch_to_game(zh, tw)
        self.assertEqual(eng, "twine")
        with open(tw_html, encoding="utf-8") as f:
            patched_html = f.read()
        self.assertIn("__ZH_PATCH_INLINE_DICT__", patched_html)
        patcher.uninstall_patch_from_game(tw)
        with open(tw_html, encoding="utf-8") as f:
            self.assertEqual(f.read(), orig_html)

        # 2. Node.js runtime test for TyranoScript hook + inline dict loading
        if not shutil.which("node"):
            return
        js_path = os.path.join(self.tmp, "zh_patch_nwjs.js")
        with open(js_path, "w", encoding="utf-8") as f:
            f.write(patcher.NWJS_PATCH_JS)
        harness = r'''
const assert = require("assert");
global.window = global;
global.__ZH_PATCH_INLINE_DICT__ = {
  "Good morning!": "早上好！",
  "Open Door": "推开门",
};
global.document = {
  readyState: "complete",
  head: { appendChild() {} }, body: null,
  getElementById() { return null; }, createElement() { return { textContent: "" }; },
  addEventListener() {},
};
global.location = { href: "file:///story.html", pathname: "/story.html" };
global.addEventListener = () => {};
let seenText = null, seenBtn = null;
global.TYRANO = {
  kag: {
    ftag: { master_tag: { text: { start(pm) { seenText = pm.val; } } } },
    tag: { glink: { start(pm) { seenBtn = pm.text; } } },
  }
};
require(process.argv[2]);
TYRANO.kag.ftag.master_tag.text.start({ val: "Good morning!" });
TYRANO.kag.tag.glink.start({ text: "Open Door" });
assert.strictEqual(seenText, "早上好！");
assert.strictEqual(seenBtn, "推开门");
process.exit(0);
'''
        hp = os.path.join(self.tmp, "run_tyrano.js")
        with open(hp, "w", encoding="utf-8") as f:
            f.write(harness)
        res = subprocess.run(["node", hp, js_path], capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, f"Tyrano/Inline Node test failed:\n{res.stdout}\n{res.stderr}")

    def test_proofreader_auto_retranslate_and_lang_detection(self):
        # 1. 自动识别日语主语言（不再硬编码成 en）
        ja_data = {
            "[stage1][古い塔の記録]": "[stage1][古い塔の記録]",
            "北の遺跡には古い扉が眠っている。": "北方的遗迹中沉睡着古老的门。",
            "鍵は塔の最上階に隠されている。": "钥匙藏在高塔的顶层。",
        }
        detected = proofreader.detect_proofread_primary_lang(None, ja_data)
        self.assertEqual(detected, "ja")

        rmap = {"[stage1][古い塔の記録]": "missing_placeholder:[stage1]"}
        entries = proofreader.analyze_translations(ja_data, primary_lang="ja", review_map=rmap)
        flagged = proofreader.filter_entries(entries, "issues")
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0].src, "[stage1][古い塔の記録]")

        # 2. 校对器调用自动翻译（通过本地 Mock OpenAI 外部 API 模式），验证前导 [stage1] 标签自动保护并清除异常标记
        httpd = socketserver.TCPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            cfg = config_mod.AppConfig(
                api_mode="external",
                external_api_base_url=f"http://127.0.0.1:{port}/v1",
                external_api_key="sk-proof-test",
                external_api_model="demo-model",
                external_api_concurrency=1,
            )
            ok_cnt, fail_cnt, errs = proofreader.auto_retranslate_entries(
                flagged,
                primary_lang="ja",
                cfg=cfg,
                glossary=glossary_mod.Glossary(),
                review_map=rmap,
            )
            self.assertEqual((ok_cnt, fail_cnt, errs), (1, 0, []))
            self.assertEqual(flagged[0].tgt, "[stage1][古老高塔的记录]")
            self.assertEqual(flagged[0].flags, [])
            self.assertNotIn("[stage1][古い塔の記録]", rmap)
        finally:
            httpd.shutdown()
            httpd.server_close()

        # 3. 本地模式路径检查应使用 AppConfig.llama_server_exe（缺模型时抛 FileNotFoundError 而非 AttributeError）
        missing_cfg = config_mod.AppConfig(api_mode="local", model_path=os.path.join(self.tmp, "nonexistent.gguf"))
        with self.assertRaises(FileNotFoundError):
            proofreader.auto_retranslate_entries(
                flagged,
                primary_lang="ja",
                cfg=missing_cfg,
                glossary=glossary_mod.Glossary(),
            )


if __name__ == "__main__":
    unittest.main()
