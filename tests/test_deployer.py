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


if __name__ == "__main__":
    unittest.main()
