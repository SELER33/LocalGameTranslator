# -*- coding: utf-8 -*-
import hashlib
import http.server
import importlib
import json
import os
import shutil
import tempfile
import threading
import unittest
import zipfile

from unittest import mock

dep = importlib.import_module("30_src.deployer")


class TestDeployerSecurityAndResume(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_dep_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_verify_sha256_pass_and_delete_on_mismatch(self):
        p = os.path.join(self.tmp, "sample.bin")
        payload = b"trusted binary payload"
        with open(p, "wb") as f:
            f.write(payload)
        good_hash = hashlib.sha256(payload).hexdigest()
        self.assertEqual(dep.verify_sha256(p, good_hash), good_hash)
        self.assertTrue(os.path.isfile(p))

        with self.assertRaises(ValueError):
            dep.verify_sha256(p, "0" * 64)
        self.assertFalse(os.path.exists(p), "Tampered file must be deleted immediately on hash mismatch")

    def test_safe_extract_zip_blocks_zip_slip(self):
        zpath = os.path.join(self.tmp, "evil.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("../../escaped.txt", b"evil")
        dest = os.path.join(self.tmp, "out")
        with self.assertRaises(ValueError):
            dep.safe_extract_zip(zpath, dest)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escaped.txt")))

        good_zip = os.path.join(self.tmp, "good.zip")
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("bin/ok.txt", b"hello")
        dep.safe_extract_zip(good_zip, dest)
        with open(os.path.join(dest, "bin", "ok.txt"), "rb") as f:
            self.assertEqual(f.read(), b"hello")

    def test_true_chunked_resume_skips_completed_chunks(self):
        # Create a 160 KB payload split into 4 x 40 KB chunks
        chunk_size = 40 * 1024
        payload = os.urandom(chunk_size * 4)
        expected_sha = hashlib.sha256(payload).hexdigest()
        requested_ranges = []

        class RangeHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    s, e = [int(x) for x in rng[6:].split("-")]
                    requested_ranges.append((s, e))
                    part = payload[s : e + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(part)))
                    self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                    self.end_headers()
                    self.wfile.write(part)
                else:
                    self.send_response(200)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()

        try:
            dest = os.path.join(self.tmp, "resumed.bin")
            part = dest + ".part"
            meta = dest + ".part.meta"

            # Pre-populate chunks 0 and 2 as already downloaded before interruption
            with open(part, "wb") as f:
                f.truncate(len(payload))
                f.seek(0)
                f.write(payload[0:chunk_size])
                f.seek(chunk_size * 2)
                f.write(payload[chunk_size * 2 : chunk_size * 3])
            with open(meta, "w", encoding="utf-8") as f:
                json.dump({"total": len(payload), "chunk_size": chunk_size, "completed": [0, 2]}, f)

            dep.download_turbo(
                f"http://127.0.0.1:{port}/file.bin",
                dest,
                workers=2,
                chunk_size=chunk_size,
                expected_sha256=expected_sha,
            )

            self.assertTrue(os.path.isfile(dest))
            self.assertFalse(os.path.exists(meta))
            with open(dest, "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), expected_sha)
            # Only chunks 1 and 3 should have been fetched!
            self.assertEqual(
                sorted(requested_ranges),
                [(chunk_size, chunk_size * 2 - 1), (chunk_size * 3, chunk_size * 4 - 1)],
            )
        finally:
            srv.shutdown()
            srv.server_close()

    def test_disk_space_precheck_pass_and_block(self):
        fake_root = os.path.join(self.tmp, "base_disk")
        os.makedirs(fake_root)
        # Sufficient disk (20 GB free) -> passes
        with mock.patch("shutil.disk_usage", return_value=shutil._ntuple_diskusage(50 * 1024**3, 30 * 1024**3, 20 * 1024**3)):
            req_mb, free_mb = dep.check_disk_space_for_deploy("cuda", "Q8_0", root_dir=fake_root)
            self.assertGreater(req_mb, 3500)
            self.assertEqual(free_mb, 20 * 1024)

        # Insufficient disk (1 GB free) -> blocks with RuntimeError before downloading
        with mock.patch("shutil.disk_usage", return_value=shutil._ntuple_diskusage(50 * 1024**3, 49 * 1024**3, 1024**3)):
            with self.assertRaises(RuntimeError) as ctx:
                dep.check_disk_space_for_deploy("cuda", "Q8_0", root_dir=fake_root)
            self.assertIn("磁盘可用空间不足", str(ctx.exception))

    def test_migrate_pack_and_whitelist_safe_cleanup(self):
        src = os.path.join(self.tmp, "mcv_src")
        for rel in ("10_model", os.path.join("20_env", "llama"), os.path.join("20_env", "app_cache"), os.path.join("20_env", "tmp"), "50_output"):
            os.makedirs(os.path.join(src, rel))
        with open(os.path.join(src, "10_model", "demo.gguf"), "wb") as f:
            f.write(b"MODEL_DATA")
        with open(os.path.join(src, "20_env", "llama", "llama-server.exe"), "wb") as f:
            f.write(b"EXE")
        with open(os.path.join(src, "20_env", "app_cache", "temp.dll"), "wb") as f:
            f.write(b"CACHE")
        with open(os.path.join(src, "20_env", "tmp", "junk.tmp"), "wb") as f:
            f.write(b"TMP")
        with open(os.path.join(src, "50_output", "game.zh.json"), "w", encoding="utf-8") as f:
            json.dump({"Hi": "你好"}, f, ensure_ascii=False)
        with open(os.path.join(src, "glossary.json"), "w", encoding="utf-8") as f:
            json.dump({"exact": {"Hi": "你好"}}, f, ensure_ascii=False)
        with open(os.path.join(src, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"backend": "cuda"}, f)
        # Unrelated user file in same folder (e.g., Desktop/Downloads protection test!)
        user_file = os.path.join(src, "my_personal_photo.jpg")
        with open(user_file, "wb") as f:
            f.write(b"USER_DATA")

        # 1. Block migrating into self or subdir of self
        with self.assertRaises(ValueError):
            dep.migrate_workspace(src, root_dir=src)
        with self.assertRaises(ValueError):
            dep.migrate_workspace(os.path.join(src, "nested"), root_dir=src)

        # 2. Migrate to new directory skips app_cache & tmp and ignores unrelated files
        dst = os.path.join(self.tmp, "mcv_dst")
        n_files, _ = dep.migrate_workspace(dst, root_dir=src)
        self.assertGreaterEqual(n_files, 5)
        self.assertTrue(os.path.isfile(os.path.join(dst, "10_model", "demo.gguf")))
        self.assertTrue(os.path.isfile(os.path.join(dst, "20_env", "llama", "llama-server.exe")))
        self.assertFalse(os.path.exists(os.path.join(dst, "20_env", "app_cache")))
        self.assertFalse(os.path.exists(os.path.join(dst, "20_env", "tmp")))
        self.assertFalse(os.path.exists(os.path.join(dst, "my_personal_photo.jpg")))

        # 3. Portable ZIP_STORED pack skips cache/tmp
        zpath = os.path.join(self.tmp, "portable.zip")
        n_zip, sz = dep.pack_workspace_zip(zpath, root_dir=src)
        self.assertEqual(n_zip, n_files)
        self.assertGreater(sz, 0)
        with zipfile.ZipFile(zpath, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("10_model/demo.gguf", names)
            self.assertIn("50_output/game.zh.json", names)
            self.assertNotIn("20_env/app_cache/temp.dll", names)
            self.assertNotIn("my_personal_photo.jpg", names)
            for info in zf.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)

        # 4. Safe whitelist cleanup (keep_user_outputs=True preserves 50_output, glossary.json & unrelated user files)
        removed, deferred = dep.cleanup_workspace_files(src, keep_user_outputs=True, delete_self_exe=False)
        self.assertEqual(deferred, [])
        self.assertFalse(os.path.exists(os.path.join(src, "10_model")))
        self.assertFalse(os.path.exists(os.path.join(src, "20_env", "llama")))
        self.assertTrue(os.path.isfile(os.path.join(src, "50_output", "game.zh.json")))
        self.assertTrue(os.path.isfile(os.path.join(src, "glossary.json")))
        self.assertTrue(os.path.isfile(user_file), "Unrelated user file MUST NEVER be deleted!")

        # 5. Full cleanup removes 50_output & glossary.json, STILL preserves unrelated user file!
        dep.cleanup_workspace_files(src, keep_user_outputs=False, delete_self_exe=True)
        self.assertFalse(os.path.exists(os.path.join(src, "50_output")))
        self.assertFalse(os.path.exists(os.path.join(src, "glossary.json")))
        self.assertTrue(os.path.isfile(user_file), "Unrelated user file MUST NEVER be deleted even on full uninstall!")


if __name__ == "__main__":
    unittest.main()
