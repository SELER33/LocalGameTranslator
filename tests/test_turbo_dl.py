# -*- coding: utf-8 -*-
"""33Turbo v1.7.0 (STB) 静默多连接下载调度与安全边界单元测试。"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

if "gt_core" not in sys.modules:
    _pkg = types.ModuleType("gt_core")
    _pkg.__path__ = [os.path.join(ROOT, "30_src")]
    sys.modules["gt_core"] = _pkg

from gt_core import deployer, turbo_dl


class _FakeProc:
    def __init__(self, stdout_bytes: bytes, rc: int = 0, write_file=None, delay: float = 0.0):
        self.stdout = io.BytesIO(stdout_bytes)
        self._rc = rc
        self._done = False
        self._terminated = False
        self._write_file = write_file
        self._delay = delay
        self._t0 = time.time()

    def poll(self):
        if self._terminated:
            return -1
        if time.time() - self._t0 < self._delay:
            return None
        if not self._done:
            self._done = True
            if self._write_file:
                self._write_file()
        return self._rc

    @property
    def returncode(self):
        return -1 if self._terminated else self._rc

    def terminate(self):
        self._terminated = True

    def kill(self):
        self._terminated = True

    def wait(self, timeout=None):
        return self.returncode


class TestTurboDlIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut_33turbo_")
        pin = mock.patch.object(turbo_dl, "TURBO_EXPECTED_SHA256", hashlib.sha256(b"MZ_FAKE_33TURBO").hexdigest())
        if self._testMethodName != "test_turbo_version_and_sha256_pinned":
            pin.start()
            self.addCleanup(pin.stop)
        self.fake_exe = os.path.join(self.tmp, "33Turbo.exe")
        with open(self.fake_exe, "wb") as f:
            f.write(b"MZ_FAKE_33TURBO")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_turbo_version_and_sha256_pinned(self):
        self.assertEqual(turbo_dl.TURBO_VERSION, "v1.7.0")
        self.assertEqual(turbo_dl.TURBO_EXPECTED_SHA256, "fc027fb11cdfd7387226efd562211fc44eef5f72384aa597ca093f93f3a338c1")
        self.assertTrue(all("/v1.7.0/" in u for u in turbo_dl.TURBO_DOWNLOAD_URLS))

    def test_bad_path_and_cache_preserved(self):
        with open(self.fake_exe, "wb") as f:
            f.write(b"old")
        with mock.patch.object(shutil, "which", return_value=self.fake_exe):
            self.assertIsNone(turbo_dl.find_existing_33turbo(self.tmp))
        self.assertTrue(os.path.isfile(self.fake_exe))

    def test_stall_and_no_delivery_preserve_destination(self):
        dest = os.path.join(self.tmp, "old.bin")
        with open(dest, "wb") as f:
            f.write(b"original")
        for delay in (0, 5):
            proc = _FakeProc(b"", delay=delay)
            with mock.patch.object(subprocess, "Popen", return_value=proc), mock.patch.object(turbo_dl, "STALL_SECONDS", 0):
                self.assertFalse(turbo_dl.download_with_33turbo(["https://example.org/a"], dest, turbo_exe_override=self.fake_exe))
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), b"original")
            self.assertEqual(proc._terminated, bool(delay))

    def test_parse_33turbo_progress_formats(self):
        r1 = turbo_dl.parse_33turbo_progress(
            "[ 40.3%] 18.84 KB / 46.80 KB | 12.50 MB/s | 线程 16/32 | 分片 4",
            "model.gguf",
        )
        self.assertIsNotNone(r1)
        self.assertAlmostEqual(r1[0], 0.403, places=3)
        self.assertIn("12.50 MB/s", r1[1])
        self.assertIn("线程 16/32", r1[1])

        r2 = turbo_dl.parse_33turbo_progress("SHA-256 OK: deadbeef", "model.gguf")
        self.assertIsNotNone(r2)
        self.assertEqual(r2[0], 0.99)

        self.assertIsNone(turbo_dl.parse_33turbo_progress("[  ?.?%] 0 B / ?", "model.gguf"))

    def test_parse_33turbo_progress_completion_line(self):
        r3 = turbo_dl.parse_33turbo_progress("完成！保存至: D:\\demo.bin", "demo.bin")
        self.assertIsNotNone(r3)
        self.assertGreaterEqual(r3[0], 0.99)
        self.assertIn("写入与磁盘同步完成", r3[1])

    def test_mirror_flag_omitted_without_sha256_and_sequential_fallback(self):
        dest = os.path.join(self.tmp, "nomirror.bin")
        cmds = []

        def _fake_popen(cmd, **kwargs):
            cmds.append(list(cmd))
            if len(cmds) == 1:
                return _FakeProc("下载失败: 连接重置\n".encode("utf-8"), rc=1)
            def _writer():
                with open(cmd[cmd.index("-o") + 1], "wb") as wf:
                    wf.write(b"OK_NO_SHA")
            return _FakeProc("完成！保存至: demo\n".encode("utf-8"), rc=0, write_file=_writer)

        with mock.patch.object(subprocess, "Popen", side_effect=_fake_popen):
            ok = turbo_dl.download_with_33turbo(
                ["https://m1.example/f.bin", "https://m2.example/f.bin"],
                dest,
                expected_sha256=None,
                turbo_exe_override=self.fake_exe,
            )
        self.assertTrue(ok)
        self.assertEqual(len(cmds), 2)
        for cmd in cmds:
            self.assertNotIn("--mirror", cmd)
            self.assertNotIn("--sha256", cmd)
        self.assertEqual(cmds[0][2], "https://m1.example/f.bin")
        self.assertEqual(cmds[1][2], "https://m2.example/f.bin")
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"OK_NO_SHA")

    def test_no_proxy_flag_forwarded_and_error_detail_logged(self):
        dest = os.path.join(self.tmp, "err.bin")
        captured = []
        logs = []
        sha = hashlib.sha256(b"payload").hexdigest()

        def _fake_popen(cmd, **kwargs):
            captured.append(list(cmd))
            return _FakeProc("下载失败: HTTP 503 Service Unavailable\n".encode("utf-8"), rc=1)

        with mock.patch.object(subprocess, "Popen", side_effect=_fake_popen):
            ok = turbo_dl.download_with_33turbo(
                ["https://a.example/f.bin", "https://a.example/f.bin", "https://b.example/f.bin"],
                dest,
                expected_sha256=sha,
                turbo_exe_override=self.fake_exe,
                no_proxy=True,
                log_cb=logs.append,
            )
        self.assertFalse(ok)
        cmd = captured[0]
        self.assertIn("--no-proxy", cmd)
        # 重复 URL 已去重，仅保留 1 个 --mirror
        self.assertEqual(cmd.count("--mirror"), 1)
        self.assertTrue(any("HTTP 503 Service Unavailable" in ln for ln in logs))

    def test_download_with_33turbo_silent_cli_progress_and_double_sha256(self):
        payload = b"hello-33turbo-verified-payload"
        sha = hashlib.sha256(payload).hexdigest().lower()
        dest = os.path.join(self.tmp, "out", "demo.bin")

        captured = {}
        prog_events = []

        def _fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            out_bytes = (
                "\r[ 25.0%] 1.00 MB / 4.00 MB | 10.00 MB/s | 线程 8/32 | 分片 2"
                "\r[ 80.0%] 3.20 MB / 4.00 MB | 20.00 MB/s | 线程 16/32 | 分片 4"
                f"\rSHA-256 OK: {sha}\n"
            ).encode("utf-8")

            def _writer():
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(cmd[cmd.index("-o") + 1], "wb") as wf:
                    wf.write(payload)

            return _FakeProc(out_bytes, rc=0, write_file=_writer)

        with mock.patch.object(subprocess, "Popen", side_effect=_fake_popen):
            ok = turbo_dl.download_with_33turbo(
                ["https://a.example/f.bin", "https://b.example/f.bin", "https://c.example/f.bin"],
                dest,
                expected_sha256=sha,
                threads=32,
                turbo_exe_override=self.fake_exe,
                progress_cb=lambda f, t: prog_events.append((f, t)),
            )

        self.assertTrue(ok)
        self.assertTrue(os.path.isfile(dest))
        # 验证只调用纯下载 `get` 子命令，绝不调用 install/register-host/setup-ai
        cmd = captured["cmd"]
        self.assertEqual(cmd[1], "get")
        self.assertNotIn("install", cmd)
        self.assertNotIn("setup-ai", cmd)
        self.assertNotIn("register-host", cmd)
        self.assertIn("--mirror", cmd)
        self.assertIn("--sha256", cmd)
        self.assertIn(sha, cmd)
        self.assertIn("-o", cmd)
        self.assertEqual(cmd[cmd.index("-t") + 1], "32")
        if sys.platform == "win32":
            self.assertEqual(captured["kwargs"].get("creationflags"), subprocess.CREATE_NO_WINDOW)
            si = captured["kwargs"].get("startupinfo")
            self.assertIsNotNone(si)
            self.assertEqual(si.wShowWindow, 0)
        # 验证进度条回调确实收到递增进度
        self.assertTrue(any(f >= 0.99 for f, _ in prog_events))

    def test_secondary_sha256_mismatch_deletes_file_and_returns_false(self):
        dest = os.path.join(self.tmp, "tampered.bin")
        expected_sha = hashlib.sha256(b"expected").hexdigest().lower()

        def _fake_popen(cmd, **kwargs):
            def _writer():
                with open(cmd[cmd.index("-o") + 1], "wb") as wf:
                    wf.write(b"TAMPERED_BYTES")

            return _FakeProc(b"", rc=0, write_file=_writer)

        with mock.patch.object(subprocess, "Popen", side_effect=_fake_popen):
            ok = turbo_dl.download_with_33turbo(
                ["https://a.example/f.bin"],
                dest,
                expected_sha256=expected_sha,
                turbo_exe_override=self.fake_exe,
            )
        self.assertFalse(ok)
        self.assertFalse(os.path.exists(dest))

    def test_cancel_event_terminates_33turbo_process(self):
        dest = os.path.join(self.tmp, "canceled.bin")
        cancel_ev = threading.Event()
        proc_ref = []

        def _fake_popen(cmd, **kwargs):
            p = _FakeProc(b"", rc=0, delay=5.0)
            proc_ref.append(p)
            return p

        def _trigger_cancel():
            time.sleep(0.15)
            cancel_ev.set()

        threading.Thread(target=_trigger_cancel, daemon=True).start()
        with mock.patch.object(subprocess, "Popen", side_effect=_fake_popen):
            with self.assertRaises(RuntimeError):
                turbo_dl.download_with_33turbo(
                    ["https://a.example/f.bin"],
                    dest,
                    turbo_exe_override=self.fake_exe,
                    cancel_event=cancel_ev,
                )
        self.assertTrue(proc_ref and proc_ref[0]._terminated)

    def test_deployer_falls_back_cleanly_when_33turbo_unavailable(self):
        fname = "llama-b13494-bin-win-cpu-x64.zip"
        dest = os.path.join(self.tmp, fname)
        called_builtin = []

        def _fake_builtin(url, d, **kwargs):
            called_builtin.append((url, d))

        with mock.patch.object(turbo_dl, "download_with_33turbo", return_value=False), \
             mock.patch.object(deployer, "rank_mirrors", return_value=[("M1", "https://m1.example/f.zip")]), \
             mock.patch.object(deployer, "download_turbo", side_effect=_fake_builtin):
            deployer._download_verified_from_mirrors(
                fname,
                dest,
                [("M1", "https://m1.example/f.zip")],
                log_cb=None,
                progress_cb=None,
                cancel_event=None,
            )
        self.assertEqual(called_builtin, [("https://m1.example/f.zip", dest)])


if __name__ == "__main__":
    unittest.main()
