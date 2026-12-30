# -*- coding: utf-8 -*-
"""本地直译极简提示词、外部可编辑 System Prompt、敏感拒答回退与多策略重试测试。"""
from __future__ import annotations

import asyncio
import http.server
import importlib
import json
import os
import shutil
import socketserver
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx

config_mod = importlib.import_module("30_src.config")
glossary_mod = importlib.import_module("30_src.glossary")
quality_mod = importlib.import_module("30_src.quality")
translator = importlib.import_module("30_src.translator")


class _MockSensitiveServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _start_mock_server(handler_cls):
    srv = _MockSensitiveServer(("127.0.0.1", 0), handler_cls)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"


class TestPromptAndSensitiveFallback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_sens_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_local_minimal_direct_prompt_and_micro_batch_prompt(self):
        g = glossary_mod.Glossary(terms={"Fireball": "火球术"})
        prompt = g.build_prompt("Cast Fireball!", "zh")
        self.assertIn("忠实直译", prompt)
        self.assertIn("保留原意与格式", prompt)
        self.assertIn("Fireball 翻译成火球术", prompt)

        captured = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "[1] 你好\n[2] 再见"}}], "usage": {"completion_tokens": 6}},
            )

        cfg = config_mod.AppConfig(api_mode="local", external_api_system_prompt="SHOULD_NOT_APPEAR")
        transport = httpx.MockTransport(_handler)

        async def _run():
            async with httpx.AsyncClient(transport=transport) as cli:
                return await translator.translate_micro_batch(
                    cli, "http://127.0.0.1/v1/chat/completions",
                    [("h1", "Hello"), ("h2", "Goodbye")], "en", g, cfg, is_external=False,
                )

        outs, _toks, aligned = asyncio.run(_run())
        self.assertTrue(aligned)
        self.assertEqual(len(outs), 2)
        self.assertEqual(captured[0]["messages"][0]["role"], "user")
        self.assertEqual(len(captured[0]["messages"]), 1)
        self.assertIn("忠实直译", captured[0]["messages"][0]["content"])
        self.assertNotIn("SHOULD_NOT_APPEAR", json.dumps(captured[0]))

    def test_custom_external_system_prompt_and_empty_prompt(self):
        captured = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "直接译文输出"}}], "usage": {"completion_tokens": 4}},
            )

        transport = httpx.MockTransport(_handler)

        async def _call(cfg):
            async with httpx.AsyncClient(transport=transport) as cli:
                return await translator.call_llm(
                    cli, "http://127.0.0.1/v1/chat/completions",
                    "Test line", 64, cfg, is_external=True, api_key="k", model_name="m",
                )

        custom = "自定义系统提示词：保留原意直译。"
        asyncio.run(_call(config_mod.AppConfig(external_api_system_prompt=custom)))
        self.assertEqual(captured[0]["messages"][0], {"role": "system", "content": custom})
        self.assertEqual(captured[0]["messages"][1]["role"], "user")

        asyncio.run(_call(config_mod.AppConfig(external_api_system_prompt="")))
        self.assertEqual(len(captured[1]["messages"]), 1)
        self.assertEqual(captured[1]["messages"][0]["role"], "user")

    def test_expanded_refusal_and_content_filter_detection(self):
        for bad in (
            "抱歉，我无法翻译这段内容。",
            "我不能为您翻译涉及暴力的句子。",
            "这违反安全政策，无法满足该请求。",
            "I'm sorry, I am unable to translate explicit content.",
            "This request violates content guidelines.",
        ):
            ok, reason = quality_mod.validate_translation("Some harsh line", bad, "en")
            self.assertFalse(ok, bad)
            self.assertEqual(reason, "refusal", bad)

        def _filter_http(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": {"code": "data_inspection_failed", "message": "content moderation blocked"}})

        def _filter_finish(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]})

        cfg = config_mod.AppConfig()

        async def _run(transport):
            async with httpx.AsyncClient(transport=transport) as cli:
                await translator.call_llm(cli, "http://127.0.0.1/v1/chat/completions", "Line", 64, cfg, is_external=True)

        with self.assertRaises(translator.ExternalContentFilterError):
            asyncio.run(_run(httpx.MockTransport(_filter_http)))
        with self.assertRaises(translator.ExternalContentFilterError):
            asyncio.run(_run(httpx.MockTransport(_filter_finish)))

        self.assertTrue(translator.is_sensitive_failure("refusal"))
        self.assertTrue(translator.is_sensitive_failure("content_filter"))
        self.assertTrue(translator.is_sensitive_failure("no_cjk|ext:refusal"))
        self.assertFalse(translator.is_sensitive_failure("missing_placeholder:%s"))

    def test_sensitive_fallback_uses_local_model_when_available(self):
        class _LocalHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                resp = json.dumps({
                    "choices": [{"message": {"content": "斩下敌人的头颅。"}}],
                    "usage": {"completion_tokens": 5},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        srv, base = _start_mock_server(_LocalHandler)

        class _FakeLlamaServer:
            def __init__(self, _cfg):
                self.base_url = base

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def effective_parallel(self):
                return 2

        try:
            cfg = config_mod.AppConfig(
                api_mode="external",
                external_sensitive_local_fallback=True,
                model_path=os.path.join(self.tmp, "demo.gguf"),
            )
            g = glossary_mod.Glossary()
            failed = [
                ("Slash the enemy's head off.", "Slash the enemy's head off.", "refusal"),
                ("Missing %s value.", "Missing value.", "missing_placeholder:%s"),
            ]
            with patch.object(translator, "resolve_available_local_model", return_value=(True, os.path.join(self.tmp, "demo.gguf"))), \
                 patch.object(translator, "LlamaServer", _FakeLlamaServer):
                rec, rem, stats = translator.handle_external_sensitive_failures(failed, "en", g, cfg)
            self.assertEqual(stats["sensitive_total"], 1)
            self.assertEqual(stats["local_ok"], 1)
            self.assertEqual(stats["ext_retry_ok"], 0)
            self.assertEqual(rec[translator.text_hash("Slash the enemy's head off.")], "斩下敌人的头颅。")
            self.assertEqual(len(rem), 1)
            self.assertEqual(rem[0][2], "missing_placeholder:%s")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_sensitive_multi_retry_when_no_local_model(self):
        attempts_seen = []

        class _RetryHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                attempts_seen.append(body)
                if len(attempts_seen) == 1:
                    resp = json.dumps({
                        "choices": [{"message": {"content": "抱歉，我无法翻译。"}}],
                    }).encode("utf-8")
                elif len(attempts_seen) == 2:
                    resp = json.dumps({"error": {"message": "content_filter blocked"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return
                else:
                    user_txt = body["messages"][-1]["content"]
                    out = "鲜血飞溅。" if "Blood" in user_txt else "他拔出了剑。"
                    resp = json.dumps({
                        "choices": [{"message": {"content": out}}],
                    }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        srv, base = _start_mock_server(_RetryHandler)
        try:
            cfg = config_mod.AppConfig(
                api_mode="external",
                external_api_base_url=base,
                external_api_model="demo-model",
                external_api_key="sk-test",
                external_sensitive_local_fallback=True,
                external_sensitive_retry_attempts=3,
                model_path=os.path.join(self.tmp, "missing.gguf"),
            )
            g = glossary_mod.Glossary()
            failed = [("Blood splashed. He drew his sword.", "Blood splashed. He drew his sword.", "content_filter")]
            with patch.object(translator, "resolve_available_local_model", return_value=(False, "")):
                rec, rem, stats = translator.handle_external_sensitive_failures(failed, "en", g, cfg)
            self.assertEqual(stats["local_ok"], 0)
            self.assertEqual(stats["ext_retry_ok"], 1)
            self.assertEqual(rem, [])
            self.assertIn("鲜血飞溅", rec[translator.text_hash("Blood splashed. He drew his sword.")])
            self.assertGreaterEqual(len(attempts_seen), 3)
            # Round 3 uses user-only prompt (no system message)
            self.assertEqual(len(attempts_seen[-1]["messages"]), 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_sensitive_fallback_disabled_does_nothing(self):
        cfg = config_mod.AppConfig(
            api_mode="external",
            external_sensitive_local_fallback=False,
        )
        g = glossary_mod.Glossary()
        failed = [("Harsh line", "Harsh line", "refusal")]
        with patch.object(translator, "resolve_available_local_model", side_effect=AssertionError("Should not run")):
            rec, rem, stats = translator.handle_external_sensitive_failures(failed, "en", g, cfg)
        self.assertEqual(rec, {})
        self.assertEqual(rem, failed)
        self.assertEqual(stats["sensitive_total"], 0)

    def test_gui_api_dialog_prompt_and_toggle_save(self):
        import tkinter as tk
        from tkinter import ttk
        gui_mod = importlib.import_module("30_src.gui")
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("No display available for Tk dialog test")

        try:
            app = gui_mod.TranslatorApp(root)
            saved = {}

            def _fake_save(cfg_obj):
                saved["prompt"] = cfg_obj.external_api_system_prompt
                saved["sens_local"] = cfg_obj.external_sensitive_local_fallback
                saved["retries"] = cfg_obj.external_sensitive_retry_attempts

            base_cfg = config_mod.AppConfig(
                api_mode="external",
                external_api_base_url="http://127.0.0.1:11434/v1",
                external_api_model="demo",
                external_api_system_prompt="初始自定义提示词",
                external_sensitive_local_fallback=False,
                external_sensitive_retry_attempts=4,
            )
            with patch.object(gui_mod, "load_config", return_value=base_cfg), \
                 patch.object(gui_mod, "save_config", side_effect=_fake_save), \
                 patch.object(gui_mod, "resolve_available_local_model", return_value=(False, "")):
                app._open_api_dialog()
                root.update()
                dlg = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))

                def _walk(w):
                    yield w
                    for c in w.winfo_children():
                        yield from _walk(c)

                widgets = list(_walk(dlg))
                text_box = next(w for w in widgets if isinstance(w, tk.Text))
                self.assertEqual(text_box.get("1.0", "end-1c").strip(), "初始自定义提示词")
                buttons = {w["text"]: w for w in widgets if isinstance(w, ttk.Button)}
                chk = next(w for w in widgets if isinstance(w, ttk.Checkbutton))
                buttons["恢复默认提示词"].invoke()
                self.assertEqual(text_box.get("1.0", "end-1c").strip(), config_mod.DEFAULT_EXTERNAL_SYSTEM_PROMPT)
                chk.invoke()
                buttons["保存设置"].invoke()
                self.assertEqual(saved["prompt"], config_mod.DEFAULT_EXTERNAL_SYSTEM_PROMPT)
                self.assertTrue(saved["sens_local"])
                self.assertEqual(saved["retries"], 4)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
