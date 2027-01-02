# -*- coding: utf-8 -*-
"""双路线本地截图 OCR 模块与 GUI 集成单元测试。"""
from __future__ import annotations

import hashlib
import http.server
import importlib
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

config_mod = importlib.import_module("30_src.config")
image_ocr = importlib.import_module("30_src.image_ocr")
image_inpaint = importlib.import_module("30_src.image_inpaint")
translator = importlib.import_module("30_src.translator")


class _MockVisionHandler(http.server.BaseHTTPRequestHandler):
    last_payload = None

    def do_POST(self):
        ln = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(ln).decode("utf-8")
        _MockVisionHandler.last_payload = json.loads(body)
        resp = {
            "choices": [
                {
                    "message": {
                        "content": "```\nおはよう、世界！\nStart Game\n```"
                    }
                }
            ]
        }
        raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format, *args):
        pass


class TestImageOcrDualRoute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lgt_ocr_ut_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ocr_model_catalog_integrity_and_isolation_from_translation_models(self):
        self.assertGreaterEqual(len(image_ocr.OCR_MODEL_SELECT_KEYS), 2)
        self.assertEqual(image_ocr.OCR_MODEL_SELECT_KEYS[0], "PaddleOCR-VL-1.6")
        self.assertEqual(config_mod.AppConfig().ocr_model_key, "PaddleOCR-VL-1.6")
        self.assertTrue(image_ocr.OCR_MODEL_CATALOG["PaddleOCR-VL-1.6"]["supports_spotting"])
        self.assertFalse(image_ocr.OCR_MODEL_CATALOG["GLM-OCR-Q8_0"]["supports_spotting"])
        for k in image_ocr.OCR_MODEL_SELECT_KEYS:
            spec = image_ocr.OCR_MODEL_CATALOG[k]
            self.assertTrue(str(spec["prompt"]).strip())
            self.assertTrue(str(spec["repo"]).strip())
            for part in ("model", "mmproj"):
                sub = spec[part]
                self.assertTrue(str(sub["filename"]).endswith(".gguf"))
                self.assertRegex(str(sub["sha256"]), r"^[0-9a-f]{64}$")
                self.assertGreater(int(sub["size_bytes"]), 100 * 1024 * 1024)

        # Ensure OCR & inpaint models live under 10_model/ isolated from text translation models
        norm_ocr = os.path.normcase(os.path.abspath(image_ocr.OCR_MODEL_DIR))
        norm_inp = os.path.normcase(os.path.abspath(image_inpaint.INPAINT_MODEL_DIR))
        norm_mod = os.path.normcase(os.path.abspath(config_mod.MODEL_DIR))
        self.assertNotEqual(norm_ocr, norm_mod)
        self.assertNotEqual(norm_inp, norm_mod)
        self.assertEqual(os.path.commonpath([norm_mod, norm_ocr]), norm_mod)
        self.assertEqual(os.path.commonpath([norm_mod, norm_inp]), norm_mod)
        self.assertRegex(str(image_inpaint.LAMA_MODEL_SPEC["sha256"]), r"^[0-9a-f]{64}$")

        # Verify notice clearly communicates secondary download, high accuracy, and future reusability
        self.assertIn("二次", image_ocr.OCR_MODEL_DOWNLOAD_NOTICE)
        self.assertIn("识别率高", image_ocr.OCR_MODEL_DOWNLOAD_NOTICE)
        self.assertIn("未来", image_ocr.OCR_MODEL_DOWNLOAD_NOTICE)
        self.assertIn("PaddleOCR-VL 1.6", image_ocr.OCR_MODEL_DOWNLOAD_NOTICE)

    def test_windows_ocr_language_matching_and_install_guide(self):
        installed = [("en-GB", "English (UK)"), ("ru", "Russian"), ("zh-Hans-CN", "Chinese")]
        self.assertEqual(image_ocr.find_matching_win_ocr_tag("en-US", installed), "en-GB")
        self.assertEqual(image_ocr.find_matching_win_ocr_tag("ru", installed), "ru")
        self.assertIsNone(image_ocr.find_matching_win_ocr_tag("ja-JP", installed))

        guide = image_ocr.build_windows_ocr_install_guide("ja-JP")
        self.assertIn("ms-settings:regionlanguage", guide)
        self.assertIn("Language.OCR~~~ja-JP~0.0.1.0", guide)

    def test_download_ocr_model_verifies_sha256_and_skips_cached(self):
        m_bytes = b"MODEL_WEIGHTS_TEST_DATA"
        p_bytes = b"MMPROJ_WEIGHTS_TEST_DATA"
        m_sha = hashlib.sha256(m_bytes).hexdigest()
        p_sha = hashlib.sha256(p_bytes).hexdigest()
        fake_catalog = {
            "GLM-OCR-Q8_0": {
                "label": "Test OCR",
                "repo": "example/repo",
                "license": "MIT",
                "prompt": "Text Recognition:",
                "total_mb": 10,
                "model": {"filename": "m.gguf", "size_bytes": len(m_bytes), "sha256": m_sha},
                "mmproj": {"filename": "p.gguf", "size_bytes": len(p_bytes), "sha256": p_sha},
            }
        }
        calls = []

        def fake_dl(urls, dest, expected_sha256=None, **kwargs):
            calls.append(os.path.basename(dest))
            data = m_bytes if os.path.basename(dest) == "m.gguf" else p_bytes
            with open(dest, "wb") as f:
                f.write(data)
            return True

        ocr_dir = os.path.join(self.tmp, "ocr_dl")
        turbo_mod = importlib.import_module("30_src.turbo_dl")
        with mock.patch.dict(image_ocr.OCR_MODEL_CATALOG, fake_catalog, clear=True):
            with mock.patch.object(turbo_mod, "download_with_33turbo", side_effect=fake_dl):
                mp, pp = image_ocr.download_ocr_model("GLM-OCR-Q8_0", ocr_dir=ocr_dir)
                self.assertEqual(calls, ["m.gguf", "p.gguf"])
                self.assertTrue(os.path.isfile(mp) and os.path.isfile(pp))
                # Second call must hit verified local cache without re-downloading
                image_ocr.download_ocr_model("GLM-OCR-Q8_0", ocr_dir=ocr_dir)
                self.assertEqual(calls, ["m.gguf", "p.gguf"])

    def test_run_model_ocr_sends_multimodal_payload_and_parses_lines(self):
        img_path = os.path.join(self.tmp, "sample.png")
        with open(img_path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

        _MockVisionHandler.last_payload = None
        httpd = socketserver.TCPServer(("127.0.0.1", 0), _MockVisionHandler)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            class FakeSrv:
                base_url = f"http://127.0.0.1:{port}"

            res = image_ocr.run_model_ocr(
                img_path,
                config_mod.AppConfig(),
                model_key="GLM-OCR-Q8_0",
                server=FakeSrv(),
            )
            self.assertEqual(res.route, "model")
            self.assertEqual(res.lines, ["おはよう、世界！", "Start Game"])
            self.assertEqual(res.text, "おはよう、世界！\nStart Game")
            pay = _MockVisionHandler.last_payload
            self.assertIsNotNone(pay)
            parts = pay["messages"][0]["content"]
            self.assertTrue(parts[0]["image_url"]["url"].startswith("data:image/png;base64,"))
            self.assertEqual(parts[1]["text"], "Text Recognition:")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_run_windows_ocr_missing_lang_raises_and_live_en_ocr(self):
        img_path = os.path.join(self.tmp, "win_sample.png")
        with open(img_path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

        with mock.patch.object(image_ocr, "list_windows_ocr_languages", return_value=[("en-US", "English")]):
            with self.assertRaises(image_ocr.WindowsOcrLanguageMissingError) as ctx:
                image_ocr.run_windows_ocr(img_path, lang_tag="ja-JP")
            self.assertEqual(ctx.exception.lang_tag, "ja-JP")
            self.assertIn("ms-settings:regionlanguage", ctx.exception.guide_text)

        if sys.platform == "win32":
            installed = image_ocr.list_windows_ocr_languages()
            if image_ocr.find_matching_win_ocr_tag("en-US", installed):
                ps = (
                    "Add-Type -AssemblyName System.Drawing; "
                    "$b = New-Object System.Drawing.Bitmap(360, 90); "
                    "$g = [System.Drawing.Graphics]::FromImage($b); "
                    "$g.Clear([System.Drawing.Color]::White); "
                    "$f = New-Object System.Drawing.Font('Arial', 24); "
                    "$g.DrawString('Hello World', $f, [System.Drawing.Brushes]::Black, 20, 20); "
                    "$b.Save($env:LGT_T_IMG, [System.Drawing.Imaging.ImageFormat]::Png); "
                    "$g.Dispose(); $b.Dispose()"
                )
                env = os.environ.copy()
                env["LGT_T_IMG"] = img_path
                subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True, timeout=10)
                live_res = image_ocr.run_windows_ocr(img_path, lang_tag="en-US")
                self.assertEqual(live_res.route, "windows")
                self.assertIn("Hello", live_res.text)
                self.assertIn("World", live_res.text)
                self.assertEqual(live_res.image_size, (360, 90))
                self.assertTrue(live_res.line_boxes)
                self.assertTrue(live_res.blocks)

    def test_translate_ocr_text_preserves_short_ui_tokens_and_glossary(self):
        gl_path = os.path.join(self.tmp, "glossary.json")
        with open(gl_path, "w", encoding="utf-8") as f:
            json.dump({"exact": {"HP": "生命值"}}, f, ensure_ascii=False)
        cfg = config_mod.AppConfig(
            api_mode="external",
            external_api_base_url="http://127.0.0.1:1/v1",
            external_api_model="demo-model",
            glossary_path=gl_path,
        )

        async def fake_t(_c, _u, src, *args, **kwargs):
            return {"OK": "确定", "おはよう": "早上好"}.get(src, src), True, "ok", 4

        with mock.patch.object(image_ocr, "translate_one", side_effect=fake_t):
            zh, lbl = image_ocr.translate_ocr_text("HP\nOK\nおはよう", cfg, source_lang="auto")
        self.assertEqual(lbl, "demo-model")
        self.assertEqual(zh, "生命值\n确定\n早上好")

    def test_parse_paddle_spotting_output_handles_loc_variants_and_vertical(self):
        raw = (
            "<|begin_of_sentence|>"
            "こんにちは<|LOC_100|><|LOC_200|><|LOC_500|><|LOC_200|><|LOC_500|><|LOC_280|><|LOC_100|><|LOC_280|>\n"
            "縦書き文字<LOC_800><LOC_100><LOC_860><LOC_100><LOC_860><LOC_700><LOC_800><LOC_700>"
            "</s>"
        )
        boxes = image_ocr.parse_paddle_spotting_output(raw, 1000, 500)
        self.assertEqual(len(boxes), 2)
        self.assertEqual(boxes[0].text, "こんにちは")
        self.assertEqual(boxes[0].bbox, (100, 100, 500, 140))
        self.assertFalse(boxes[0].vertical)
        self.assertEqual(boxes[1].text, "縦書き文字")
        self.assertEqual(boxes[1].bbox, (800, 50, 860, 350))
        self.assertTrue(boxes[1].vertical)

    def test_merge_ocr_boxes_preserves_reading_order_and_multiline_sentences(self):
        line_boxes = [
            # English wrapped paragraph with hyphenation
            image_ocr.OcrLineBox("Welcome to this won-", (40, 40, 320, 68)),
            image_ocr.OcrLineBox("derful adventure.", (40, 76, 260, 104)),
            # Separate right column (must NOT merge with left column)
            image_ocr.OcrLineBox("Menu", (520, 40, 620, 68)),
            # Japanese multi-line sentence (must NOT insert bogus space)
            image_ocr.OcrLineBox("今日はとても", (40, 200, 240, 232)),
            image_ocr.OcrLineBox("いい天気ですね。", (40, 240, 260, 272)),
            # Vertical Japanese columns (right-to-left)
            image_ocr.OcrLineBox("それは", (760, 60, 795, 220), vertical=True),
            image_ocr.OcrLineBox("本当ですか", (710, 60, 745, 260), vertical=True),
        ]
        blocks = image_ocr.merge_ocr_boxes_into_blocks(line_boxes)
        self.assertEqual(len(blocks), 4)
        self.assertEqual(blocks[0].text, "Welcome to this wonderful adventure.")
        self.assertEqual(blocks[1].text, "Menu")
        self.assertEqual(blocks[2].text, "今日はとてもいい天気ですね。")
        self.assertEqual(blocks[3].text, "それは本当ですか")
        self.assertTrue(blocks[3].vertical)

    def test_lama_inpaint_crop_blend_and_pillow_system_font_render(self):
        import numpy as np
        from PIL import Image, ImageDraw

        # Verify LamaOnnxInpainter tensor shapes & lossless preservation of unmasked pixels
        captured = {}

        class _FakeInput:
            def __init__(self, name, shape):
                self.name = name
                self.shape = shape

        class _FakeOutput:
            name = "output"

        class _FakeSession:
            def __init__(self, path, providers=None):
                captured["providers"] = providers

            def get_inputs(self):
                return [_FakeInput("image", [1, 3, 512, 512]), _FakeInput("mask", [1, 1, 512, 512])]

            def get_outputs(self):
                return [_FakeOutput()]

            def run(self, out_names, feed):
                captured["img_shape"] = feed["image"].shape
                captured["msk_shape"] = feed["mask"].shape
                captured["img_dtype"] = str(feed["image"].dtype)
                captured["msk_vals"] = sorted(float(v) for v in np.unique(feed["mask"]))
                # Fill masked area with clean uniform background color [0.1, 0.2, 0.3]
                out = np.empty_like(feed["image"])
                out[:, 0] = 0.1
                out[:, 1] = 0.2
                out[:, 2] = 0.3
                return [out]

        fake_ort = mock.MagicMock()
        fake_ort.get_available_providers.return_value = ["CPUExecutionProvider"]
        fake_ort.InferenceSession.side_effect = _FakeSession

        base_rgb = Image.new("RGB", (400, 260), (26, 51, 77))
        draw = ImageDraw.Draw(base_rgb)
        draw.rectangle((40, 60, 240, 120), fill=(240, 240, 240))
        blk_h = image_ocr.OcrTextBlock(
            lines=[image_ocr.OcrLineBox("Start", (44, 64, 236, 116))],
            text="Start",
            bbox=(44, 64, 236, 116),
            polygons=[((44, 64), (236, 64), (236, 116), (44, 116))],
            vertical=False,
            translated="开始游戏",
        )
        with mock.patch.dict(sys.modules, {"onnxruntime": fake_ort}):
            inp = image_inpaint.LamaOnnxInpainter("fake.onnx")
            repaired = inp.inpaint(base_rgb, [blk_h])

        self.assertEqual(captured["img_shape"], (1, 3, 512, 512))
        self.assertEqual(captured["msk_shape"], (1, 1, 512, 512))
        self.assertEqual(captured["img_dtype"], "float32")
        self.assertEqual(captured["msk_vals"], [0.0, 1.0])
        # Unmasked corner pixel must remain 100% identical
        self.assertEqual(repaired.getpixel((5, 5)), (26, 51, 77))

        # Test Pillow rendering across dark RGB, light RGB, vertical CJK, and RGBA transparent PNG
        font_fp = image_inpaint.resolve_system_default_font()
        if sys.platform == "win32":
            self.assertIsNotNone(font_fp)
            self.assertTrue(os.path.isfile(font_fp))

        src_rgba = os.path.join(self.tmp, "rgba_test.png")
        im_rgba = Image.new("RGBA", (420, 280), (245, 247, 250, 192))
        dr = ImageDraw.Draw(im_rgba)
        dr.rectangle((0, 0, 30, 30), fill=(10, 20, 30, 0))
        dr.text((40, 50), "Hello", fill=(20, 20, 20, 255))
        im_rgba.save(src_rgba, format="PNG")

        out_rgba = os.path.join(self.tmp, "rgba_out.png")
        blk_v = image_ocr.OcrTextBlock(
            lines=[image_ocr.OcrLineBox("縦書", (320, 40, 370, 220), vertical=True)],
            text="縦書",
            bbox=(320, 40, 370, 220),
            polygons=[((320, 40), (370, 40), (370, 220), (320, 220))],
            vertical=True,
            translated="「你好世界」",
        )
        res = image_inpaint.render_translated_image(
            src_rgba,
            [blk_h, blk_v],
            out_rgba,
            inpaint_mode="edge",
        )
        self.assertTrue(os.path.isfile(res.output_path))
        self.assertEqual(res.block_count, 2)
        self.assertEqual(res.used_mode, "edge")
        with Image.open(out_rgba) as out_im:
            self.assertEqual(out_im.mode, "RGBA")
            self.assertEqual(out_im.size, (420, 280))
            # Alpha channel strictly preserved
            self.assertEqual(out_im.getpixel((5, 5))[3], 0)
            self.assertEqual(out_im.getpixel((200, 250))[3], 192)
            # Rendered pixels inside horizontal box changed from pure uniform fill
            crop = np.asarray(out_im.crop((44, 64, 236, 116)).convert("RGB"))
            self.assertGreater(float(np.std(crop)), 5.0)

        # Also test banner mode
        out_banner = os.path.join(self.tmp, "banner_out.png")
        res_b = image_inpaint.render_translated_image(src_rgba, [blk_h], out_banner, inpaint_mode="banner")
        self.assertEqual(res_b.used_mode, "banner")
        self.assertTrue(os.path.isfile(out_banner))

    def test_pillow_preview_supports_webp_and_png(self):
        from PIL import Image

        for ext in ("webp", "png"):
            src = os.path.join(self.tmp, f"pv_src.{ext}")
            dst = os.path.join(self.tmp, f"pv_out_{ext}.png")
            Image.new("RGB", (640, 320), (30, 80, 140)).save(src)
            pv_res = image_ocr.make_tk_preview_png(src, dst, max_w=260, max_h=120)
            self.assertIsNotNone(pv_res)
            pv_path, ow, oh = pv_res
            self.assertEqual((ow, oh), (640, 320))
            with Image.open(pv_path) as tim:
                self.assertEqual(tim.format, "PNG")
                self.assertLessEqual(tim.width, 260)
                self.assertLessEqual(tim.height, 120)

    def test_gui_ocr_page_and_route_switching(self):
        import tkinter as tk

        gui = importlib.import_module("30_src.gui")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display available")
        try:
            app = gui.TranslatorApp(root)
            root.update_idletasks()
            self.assertEqual(len(app._pages), 6)
            self.assertIn("图片识别", app._titles)
            self.assertEqual(app._ocr_page_idx, 4)
            self.assertEqual(app._env_page_idx, 5)
            self.assertIn("运行环境", app._nav[5][0].cget("text"))
            self.assertEqual(app._ocr_model_key_by_label[app._ocr_model_labels[0]], "PaddleOCR-VL-1.6")
            self.assertTrue(hasattr(app, "ocr_inpaint_cb"))
            self.assertTrue(hasattr(app, "btn_ocr_rerender"))
            self.assertTrue(hasattr(app, "btn_ocr_save_img"))
            self.assertTrue(hasattr(app, "btn_ocr_copy_img"))

            app._show_page(app._ocr_page_idx)
            root.update_idletasks()
            root.update()
            self.assertTrue(app._pages[4].winfo_ismapped())
            self.assertTrue(app._ocr_model_frame.winfo_ismapped())
            self.assertFalse(app._ocr_win_frame.winfo_ismapped())

            # Switch to Windows route with pre-ask skipped/mocked
            app._ocr_win_prompted = True
            with mock.patch.object(app, "_refresh_win_ocr_languages"):
                app._on_ocr_route_clicked("windows")
            root.update_idletasks()
            root.update()
            self.assertTrue(app._ocr_win_frame.winfo_ismapped())
            self.assertFalse(app._ocr_model_frame.winfo_ismapped())

            # Clicking download without confirming shows secondary download notice and exits cleanly
            with mock.patch.object(gui.messagebox, "askyesno", return_value=False) as m_ask:
                app._on_ocr_route_clicked("model")
                app._start_ocr_model_download()
                self.assertTrue(m_ask.called)
                notice_txt = m_ask.call_args[0][1]
                self.assertIn("二次下载", notice_txt)
                self.assertIn("识别率高", notice_txt)
                self.assertIn("未来适用率高", notice_txt)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_gui_win32_wm_dropfiles_image_no_crash_and_updates_ocr_page(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")
        import ctypes
        from ctypes import wintypes as w
        import struct
        import time
        import tkinter as tk
        import zlib

        def _make_png(path: str, width: int = 8, height: int = 8) -> None:
            def _chunk(tag: bytes, data: bytes) -> bytes:
                return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

            raw = b"".join(b"\x00" + b"\x40\x90\xff" * width for _ in range(height))
            ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
            png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")
            with open(path, "wb") as f:
                f.write(png)

        img_path = os.path.join(self.tmp, "截图测试.png")
        _make_png(img_path, 12, 10)

        gui = importlib.import_module("30_src.gui")
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("no display available")

        app = gui.TranslatorApp(root)
        root.update()
        hwnd = getattr(app, "_drop_hwnd", None)
        self.assertTrue(hwnd)

        kernel32 = ctypes.WinDLL("kernel32")
        user32 = ctypes.WinDLL("user32")
        kernel32.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = w.HANDLE
        kernel32.GlobalLock.argtypes = [w.HANDLE]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [w.HANDLE]
        kernel32.GlobalUnlock.restype = w.BOOL
        user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user32.PostMessageW.restype = w.BOOL

        def _send_drop():
            path_bytes = (img_path + "\x00\x00").encode("utf-16-le")
            hdr = struct.pack("<Iiiii", 20, 0, 0, 0, 1)
            data = hdr + path_bytes
            hmem = kernel32.GlobalAlloc(0x0042, len(data))
            ptr = kernel32.GlobalLock(hmem)
            ctypes.memmove(ptr, data, len(data))
            kernel32.GlobalUnlock(hmem)
            user32.PostMessageW(hwnd, 0x0233, ctypes.cast(hmem, ctypes.c_void_p).value, 0)

        deadline = time.monotonic() + 5.0
        state = {"ok": False}

        def _poll():
            if (
                app._screen == app._ocr_page_idx
                and app.ocr_img_var.get() == img_path
                and app._ocr_preview_photo is not None
            ):
                state["ok"] = True
                app._closing = True
                root.destroy()
                return
            if time.monotonic() >= deadline:
                app._closing = True
                root.destroy()
                return
            root.after(40, _poll)

        root.after(50, _send_drop)
        root.after(80, _poll)
        try:
            root.mainloop()
        finally:
            try:
                if root.winfo_exists():
                    root.destroy()
            except Exception:
                pass

        self.assertTrue(state["ok"], f"drop did not complete: screen={app._screen}, img={app.ocr_img_var.get()!r}, photo={app._ocr_preview_photo}")
        self.assertEqual(app._screen, app._ocr_page_idx)
        self.assertEqual(app.ocr_img_var.get(), img_path)
        self.assertIn("px", app.ocr_img_info_var.get())


if __name__ == "__main__":
    unittest.main()
