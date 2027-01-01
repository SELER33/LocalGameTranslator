# -*- coding: utf-8 -*-
"""大文本保护与断点续译单元测试（KV预算门控、AIMD并发、波次分片、服务崩溃自愈、历史续译与流式写盘）。"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

import importlib

config_mod = importlib.import_module("30_src.config")
glossary_mod = importlib.import_module("30_src.glossary")
translator = importlib.import_module("30_src.translator")


class TestLargeTextSafeguards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_big_safe_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_kv_token_budget_gate_bounds_inflight_and_avoids_deadlock(self):
        async def _run():
            gate = translator._KVTokenBudgetGate(max_tokens=1000, max_long_concurrent=2)
            active = 0
            peak = 0

            async def job(tok: int, is_long: bool):
                nonlocal active, peak
                ok, need = await gate.acquire(tok, is_long=is_long)
                self.assertTrue(ok)
                try:
                    active += need
                    if active > peak:
                        peak = active
                    await asyncio.sleep(0.02)
                finally:
                    active -= need
                    await gate.release(need, is_long=is_long)

            await asyncio.gather(job(400, False), job(400, False), job(400, False), job(400, False))
            self.assertLessEqual(peak, 1000)

            # Solo oversized request must NOT deadlock
            ok, need = await gate.acquire(2500, is_long=True)
            self.assertTrue(ok)
            self.assertEqual(need, 2500)
            await gate.release(need, is_long=True)

        asyncio.run(_run())

    def test_adaptive_concurrency_gate_aimd_backoff_and_recovery(self):
        async def _run():
            gate = translator._AdaptiveConcurrencyGate(8)
            self.assertEqual(gate.current_limit, 8)
            lim, ce, bo = await gate.record_transient_error(is_rate_limit=True)
            self.assertEqual(lim, 4)
            self.assertEqual(ce, 1)
            self.assertGreater(bo, 0.0)

            for _ in range(16):
                await gate.record_success()
            self.assertEqual(gate.current_limit, 5)

            gate.set_max_concurrency(3)
            self.assertEqual(gate.current_limit, 3)

        asyncio.run(_run())

    def test_run_batch_waves_snapshot_and_mid_wave_restart_recovery(self):
        total_items = 140
        todo = [(translator.text_hash(f"Line number {i}"), f"Line number {i}") for i in range(total_items)]
        cfg = config_mod.AppConfig(
            wave_size=100,
            snapshot_every=100,
            checkpoint_flush_every=10,
            micro_batch_size=1,
            context_mode=False,
        )
        g = glossary_mod.Glossary()
        ckpt = os.path.join(self.tmp, "wave.jsonl")
        sink = {}
        snap_calls = []
        crash_state = {"crashed": False, "calls": 0, "restarts": 0, "healthy": True}

        class FakeServerMgr:
            active_ctx = 4096

            def effective_parallel(self):
                return 4

            def is_healthy(self, timeout_s=3.0):
                return crash_state["healthy"]

            def restart(self, step_down=False, timeout_s=90.0):
                crash_state["restarts"] += 1
                crash_state["healthy"] = True
                return "http://127.0.0.1:9999"

        async def fake_translate_one(client, api_url, src, *args, **kwargs):
            crash_state["calls"] += 1
            if not crash_state["crashed"] and crash_state["calls"] >= 20:
                crash_state["healthy"] = False
                if crash_state["calls"] >= 23:
                    crash_state["crashed"] = True
                return src, False, "http_err:ConnectError", 0
            return f"译:{src}", True, "ok", 5

        def _snap(done_n, tot_n):
            snap_calls.append((done_n, tot_n))

        with mock.patch.object(translator, "translate_one", side_effect=fake_translate_one):
            with mock.patch.object(translator, "query_gpu_vram_mb", return_value=(2048, 8192)):
                res, fails, stats = asyncio.run(
                    translator.run_batch_async(
                        "http://127.0.0.1:9999",
                        todo,
                        "en",
                        g,
                        cfg,
                        ckpt,
                        4,
                        results_sink=sink,
                        server_mgr=FakeServerMgr(),
                        active_ctx=4096,
                        wave_snapshot_cb=_snap,
                    )
                )

        self.assertIs(res, sink)
        self.assertEqual(crash_state["restarts"], 1)
        self.assertEqual(len(sink), total_items)
        self.assertEqual(stats["done"], total_items)
        self.assertEqual(stats["ok"] + stats["failed"], total_items)
        self.assertEqual(len(fails), stats["failed"])
        self.assertGreaterEqual(len(snap_calls), 1)
        ckpt_loaded, _ = translator.load_checkpoint_with_stats(ckpt)
        self.assertEqual(len(ckpt_loaded), stats["ok"])

    def test_resume_helpers_seed_compact_history_streaming_sample_and_lazy_context(self):
        out_dir = os.path.join(self.tmp, "out")
        logs_dir = os.path.join(self.tmp, "logs")
        os.makedirs(out_dir)
        os.makedirs(logs_dir)

        # Prior compatible output (same model) and incompatible output (other model)
        old_ok = os.path.join(out_dir, "demo_aaa111.zh.json")
        with open(old_ok, "w", encoding="utf-8") as f:
            json.dump({"Hello": "你好", "Unchanged": "Unchanged"}, f, ensure_ascii=False)
        with open(os.path.join(logs_dir, "demo_aaa111_report.json"), "w", encoding="utf-8") as f:
            json.dump({"model": "ModelA.gguf"}, f)

        old_bad = os.path.join(out_dir, "demo_bbb222.zh.json")
        with open(old_bad, "w", encoding="utf-8") as f:
            json.dump({"Hello": "别用我"}, f, ensure_ascii=False)
        with open(os.path.join(logs_dir, "demo_bbb222_report.json"), "w", encoding="utf-8") as f:
            json.dump({"model": "ModelB.gguf"}, f)
        os.utime(old_bad, (time.time() + 100, time.time() + 100))

        cur_out = os.path.join(out_dir, "demo_ccc333.zh.json")
        matches = translator.find_compatible_previous_outputs(out_dir, logs_dir, "demo", cur_out, "ModelA.gguf")
        self.assertEqual(matches, [old_ok])

        # Seed done_map from old_ok (only valid hashes and changed values)
        done_map = {}
        ckpt = os.path.join(self.tmp, "resume.jsonl")
        valid_hashes = {translator.text_hash("Hello"), translator.text_hash("World")}
        added = translator.seed_done_map_from_json(old_ok, done_map, valid_hashes=valid_hashes, ckpt_path=ckpt)
        self.assertEqual(added, 1)
        self.assertEqual(done_map[translator.text_hash("Hello")], "你好")

        # Checkpoint compaction deduplicates repeated lines cleanly
        with open(ckpt, "a", encoding="utf-8") as f:
            for _ in range(10):
                f.write(json.dumps({"h": translator.text_hash("Hello"), "v": "你好"}, ensure_ascii=False) + "\n")
        loaded, raw_lines = translator.load_checkpoint_with_stats(ckpt)
        self.assertGreater(raw_lines, len(loaded))
        self.assertTrue(translator.compact_checkpoint(ckpt, loaded, "ModelA.gguf"))
        loaded2, raw_lines2 = translator.load_checkpoint_with_stats(ckpt)
        self.assertEqual(loaded2, loaded)
        self.assertEqual(raw_lines2, len(loaded))
        self.assertEqual(translator.read_checkpoint_model(ckpt), "ModelA.gguf")

        # Streaming JSON writer & reservoir sampler
        keys = ["Hello", "World", "Untranslated"]
        data = {k: k for k in keys}
        translate_set = {0, 1}
        done_map[translator.text_hash("World")] = "世界"
        g = glossary_mod.Glossary()
        changed = translator.write_dict_json_streaming(cur_out, keys, data, translate_set, done_map, g, backup_existing=False)
        self.assertEqual(changed, 2)
        with open(cur_out, "r", encoding="utf-8") as f:
            written = json.load(f)
        self.assertEqual(written, {"Hello": "你好", "World": "世界", "Untranslated": "Untranslated"})
        sampled = translator.sample_translated_pairs(keys, data, translate_set, done_map, g, k=1, seed=7)
        self.assertEqual(len(sampled), 1)

        # LazyContextMap slices context lazily above 10,000 entries
        big_keys = [f"Dialogue line {i}" for i in range(10050)]
        lctx = translator.build_context_map(big_keys, list(range(len(big_keys))), window_size=2)
        self.assertIsInstance(lctx, translator.LazyContextMap)
        prev, _spk = lctx.get(translator.text_hash(big_keys[5]))
        self.assertEqual(prev, [big_keys[3], big_keys[4]])
        self.assertIsNone(lctx.get("missing_hash"))

    def test_seed_done_map_writes_model_header_and_report_fallback_helpers(self):
        old_json = os.path.join(self.tmp, "prev.zh.json")
        with open(old_json, "w", encoding="utf-8") as f:
            json.dump({"Line A": "行A", "Same": "Same"}, f, ensure_ascii=False)
        ckpt = os.path.join(self.tmp, "seeded.jsonl")
        done_map = {}
        added = translator.seed_done_map_from_json(
            old_json, done_map, ckpt_path=ckpt, model_name="Hy-MT3-1.8B-Q8_0.gguf"
        )
        self.assertEqual(added, 1)
        self.assertEqual(translator.read_checkpoint_model(ckpt), "Hy-MT3-1.8B-Q8_0.gguf")
        loaded, raw_lines = translator.load_checkpoint_with_stats(ckpt)
        self.assertEqual(raw_lines, 1)
        self.assertEqual(loaded[translator.text_hash("Line A")], "行A")

        rep = os.path.join(self.tmp, "sample_report.json")
        with open(rep, "w", encoding="utf-8") as f:
            json.dump({"model": "Hy-MT3-1.8B-Q8_0.gguf", "translated_total": 1234}, f)
        self.assertEqual(translator.read_report_model(rep), "Hy-MT3-1.8B-Q8_0.gguf")
        self.assertEqual(translator.read_report_translated_count(rep), 1234)
        self.assertEqual(translator.read_report_model(rep + ".missing"), "")
        self.assertEqual(translator.read_report_translated_count(rep + ".missing"), 0)

    def test_micro_batch_not_throttled_as_long_and_prior_done_cumulative_progress(self):
        cfg = config_mod.AppConfig(wave_size=100, micro_batch_size=6)
        mb_unit = [(f"h{i}", "おはようございます、今日もいい天気ですね。" * 1) for i in range(6)]
        _tok_mb, is_long_mb = translator._estimate_unit_tokens(mb_unit, cfg)
        self.assertFalse(is_long_mb)

        long_unit = [("hl", "あ" * 350)]
        _tok_l, is_long_l = translator._estimate_unit_tokens(long_unit, cfg)
        self.assertTrue(is_long_l)

        todo = [(translator.text_hash(f"Item {i}"), f"Item {i}") for i in range(5)]
        logs = []

        async def fake_t(_c, _u, src, *args, **kwargs):
            return f"译:{src}", True, "ok", 4

        with mock.patch.object(translator, "translate_one", side_effect=fake_t):
            asyncio.run(
                translator.run_batch_async(
                    "http://127.0.0.1:9999",
                    todo,
                    "en",
                    glossary_mod.Glossary(),
                    config_mod.AppConfig(micro_batch_size=1),
                    None,
                    2,
                    log_cb=logs.append,
                    prior_done=100,
                )
            )
        self.assertTrue(any("[105/105] 100.0% (本次+5)" in ln for ln in logs), f"logs={logs}")

    def test_server_plan_vram_unlocks_96_slots_on_8gb_gpu_and_scales_down_on_4gb(self):
        server_mod = importlib.import_module("30_src.server")
        cfg_8g = config_mod.AppConfig(
            backend="cuda",
            auto_vram=True,
            max_parallel_slots=64,
            ubatch_size=1024,
            batch_size=4096,
            vram_reserve_mb=950,
            ctx_per_slot=512,
        )
        srv_8g = server_mod.LlamaServer(cfg_8g)
        with mock.patch.object(server_mod, "query_gpu_vram_mb", return_value=(6800, 8188)):
            with mock.patch("os.path.getsize", return_value=1900 * 1024 * 1024):
                slots, ctx, ub, _info = srv_8g._plan_vram()
        self.assertEqual(slots, 96)
        self.assertEqual(ub, 2048)
        self.assertEqual(ctx, 96 * 512)

        cfg_4g = config_mod.AppConfig(
            backend="cuda",
            auto_vram=True,
            min_parallel_slots=8,
            max_parallel_slots=96,
            ubatch_size=2048,
            batch_size=8192,
            vram_reserve_mb=950,
            ctx_per_slot=512,
        )
        srv_4g = server_mod.LlamaServer(cfg_4g)
        with mock.patch.object(server_mod, "query_gpu_vram_mb", return_value=(3200, 4096)):
            with mock.patch("os.path.getsize", return_value=1900 * 1024 * 1024):
                slots4, _ctx4, ub4, _info4 = srv_4g._plan_vram()
        self.assertLess(slots4, 64)
        self.assertLessEqual(ub4, 1024)


if __name__ == "__main__":
    unittest.main()
