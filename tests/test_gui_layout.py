# -*- coding: utf-8 -*-
"""GUI 弹窗高 DPI 自适应尺寸计算单元测试。"""
from __future__ import annotations

import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

if "gt_core" not in sys.modules:
    _pkg = types.ModuleType("gt_core")
    _pkg.__path__ = [os.path.join(ROOT, "30_src")]
    sys.modules["gt_core"] = _pkg

from gt_core import gui


class TestGuiDialogLayout(unittest.TestCase):
    def test_compute_fitted_window_size_expands_for_high_dpi_content(self):
        # 150%/175% 高 DPI 下控件实际请求宽高大于默认最小值时，必须按实际需求+边距撑开
        w, h = gui.compute_fitted_window_size(
            req_w=860, req_h=640, scr_w=1920, scr_h=1080, min_w=720, min_h=520
        )
        self.assertEqual(w, 860 + 44)
        self.assertEqual(h, 640 + 32)

    def test_compute_fitted_window_size_respects_min_and_screen_bounds(self):
        # 内容较小时保持最小可读宽高
        w1, h1 = gui.compute_fitted_window_size(
            req_w=500, req_h=300, scr_w=1920, scr_h=1080, min_w=720, min_h=520
        )
        self.assertEqual((w1, h1), (720, 520))

        # 极小屏幕下不超出可见屏边界
        w2, h2 = gui.compute_fitted_window_size(
            req_w=1400, req_h=950, scr_w=1280, scr_h=720, min_w=720, min_h=520
        )
        self.assertEqual(w2, 1280 - 60)
        self.assertEqual(h2, 720 - 80)

    def test_manage_and_api_dialogs_not_fixed_unresizable(self):
        with open(os.path.join(ROOT, "30_src", "gui.py"), "r", encoding="utf-8") as f:
            gui_src = f.read()
        self.assertNotIn("win.resizable(False, False)", gui_src)
        self.assertIn("self._fit_dialog_window(win, min_w=720, min_h=520)", gui_src)
        self.assertIn("self._fit_dialog_window(win, min_w=700, min_h=560)", gui_src)

    def test_app_icon_asset_and_apply(self):
        import struct
        import tkinter as tk

        ico_path = gui.get_app_icon_path()
        self.assertIsNotNone(ico_path)
        with open(ico_path, "rb") as f:
            data = f.read()
        self.assertEqual(data[:4], b"\x00\x00\x01\x00")
        count = struct.unpack_from("<H", data, 4)[0]
        self.assertGreaterEqual(count, 5)
        sizes = set()
        for i in range(count):
            bw, bh = struct.unpack_from("<BB", data, 6 + 16 * i)
            sizes.add((256 if bw == 0 else bw, 256 if bh == 0 else bh))
        for expected in ((16, 16), (32, 32), (48, 48), (256, 256)):
            self.assertIn(expected, sizes)

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Headless environment without display")
            return
        try:
            if sys.platform == "win32":
                self.assertTrue(gui._apply_app_icon(root))
        finally:
            root.destroy()

    def test_dark_theme_and_primary_color_button_weights(self):
        import colorsys
        import tkinter as tk
        from tkinter import font as tkfont

        ui_theme = __import__("gt_core.ui_theme", fromlist=["*"])

        # 验证源文件中不再残留浅色硬编码背景，且已全面接入三原色权重样式
        for rel in ("gui.py", "proofreader.py"):
            with open(os.path.join(ROOT, "30_src", rel), "r", encoding="utf-8") as f:
                src = f.read()
            for light_bg in ('background="#FFFFFF"', 'background="#FAFAFA"', 'background="#F5F5F5"'):
                self.assertNotIn(light_bg, src, f"Leftover light background {light_bg} in {rel}")
            for btn_style in ("Primary.TButton", "Secondary.TButton", "Danger.TButton"):
                self.assertIn(btn_style, src, f"Missing {btn_style} in {rel}")

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Headless environment without display")
            return
        try:
            style = ui_theme.apply_dark_theme(root)
            self.assertEqual(style.theme_use(), "clam")
            b_pri = style.lookup("Primary.TButton", "background")
            b_sec = style.lookup("Secondary.TButton", "background")
            b_dan = style.lookup("Danger.TButton", "background")
            b_neu = style.lookup("TButton", "background")
            # 三原色（苏联冷钢蓝/旧铜黄/暗铁红）与中性深灰互不重复，且均保持低饱和度
            self.assertEqual(len({b_pri, b_sec, b_dan, b_neu}), 4)
            for hex_c in (b_pri, b_sec, b_dan):
                r, g, b = [int(hex_c[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
                _h, s, _v = colorsys.rgb_to_hsv(r, g, b)
                self.assertLessEqual(s, 0.65, f"Expected low-saturation Soviet color, got {hex_c} (S={s:.2f})")
            self.assertEqual(b_pri, ui_theme.DARK_PALETTE["primary_bg"])
            self.assertEqual(b_sec, ui_theme.DARK_PALETTE["secondary_bg"])
            self.assertEqual(b_dan, ui_theme.DARK_PALETTE["danger_bg"])
            self.assertEqual(b_neu, ui_theme.DARK_PALETTE["neutral_bg"])
            # Combobox readonly 状态必须保持深色底
            cb_ro_bg = style.lookup("TCombobox", "fieldbackground", state=("readonly",))
            self.assertEqual(cb_ro_bg, ui_theme.DARK_PALETTE["field"])
            # 自定义勾选框 / 单选框指示器必须与中文字高匹配
            self.assertIn("Soviet.Checkbutton.indicator", style.element_names())
            self.assertIn("Soviet.Radiobutton.indicator", style.element_names())
            self.assertIn("Soviet.Checkbutton.indicator", str(style.layout("TCheckbutton")))
            self.assertIn("Soviet.Radiobutton.indicator", str(style.layout("TRadiobutton")))
            line_px = int(tkfont.Font(root=root, family="Microsoft YaHei UI", size=9).metrics("linespace"))
            ind_sz = root._theme_indicator_size
            self.assertGreaterEqual(ind_sz, 16)
            self.assertLessEqual(abs(ind_sz - line_px), 1)
            self.assertEqual(len(root._theme_indicator_imgs), 8)
            for img in root._theme_indicator_imgs:
                self.assertEqual((img.width(), img.height()), (ind_sz, ind_sz))
        finally:
            root.destroy()

    def test_dialog_auto_grow_and_bottom_button_pinning(self):
        import tkinter as tk
        from tkinter import ttk

        with open(os.path.join(ROOT, "30_src", "gui.py"), "r", encoding="utf-8") as f:
            gui_src = f.read()
        self.assertIn("def _fit_dialog_window(self, win: tk.Toplevel, min_w: int, min_h: int, grow_only: bool = False):", gui_src)
        self.assertGreaterEqual(gui_src.count("grow_only=True"), 3)
        self.assertGreaterEqual(gui_src.count("btns.pack(side=tk.BOTTOM"), 3)

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Headless environment without display")
            return
        try:
            fake_app = types.SimpleNamespace(root=root)
            win = tk.Toplevel(root)
            win.withdraw()
            frm = ttk.Frame(win, padding=12)
            frm.pack(fill=tk.BOTH, expand=True)
            btns = ttk.Frame(frm)
            btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
            ttk.Button(btns, text="确定").pack(side=tk.LEFT)
            msg_var = tk.StringVar(value="短提示")
            ttk.Label(frm, textvariable=msg_var, wraplength=460, justify=tk.LEFT).pack(anchor=tk.W)

            gui.TranslatorApp._fit_dialog_window(fake_app, win, min_w=500, min_h=240)
            init_min_w, init_min_h = win.minsize()

            msg_var.set("\n".join(f"动态新增的长提示行 {i}：用于验证窗口会根据新语句自动撑高而不会遮挡底部按钮。" for i in range(12)))
            gui.TranslatorApp._fit_dialog_window(fake_app, win, min_w=500, min_h=240, grow_only=True)
            grown_min_w, grown_min_h = win.minsize()
            self.assertGreaterEqual(grown_min_w, init_min_w)
            self.assertGreater(grown_min_h, init_min_h)
            win.destroy()
        finally:
            root.destroy()


class TestDesktopNavigation(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from unittest.mock import patch
        from gt_core.config import AppConfig
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No display available")
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0.0)
        self.root = root
        with patch.object(gui, "load_config", return_value=AppConfig()), \
             patch.object(gui, "ensure_base_structure"), \
             patch.object(gui.TranslatorApp, "_init_state_async"):
            self.app = gui.TranslatorApp(root)
        root.update()

    def test_projects_restore_independent_state(self):
        app = self.app
        app.game_dir_var.set("projectA")
        app.lang_var.set("ja")
        app.input_var.set("first.json")
        app._bind_output("first.zh.json")
        app.game_dir_var.set("projectB")
        self.assertEqual((app._bound, app.input_var.get()), ("",""))
        self.assertFalse(app._unity_controls_enabled)
        app.game_dir_var.set("projectA")
        self.assertEqual((app._bound, app.input_var.get(),app.lang_var.get()), ("first.zh.json","first.json","ja"))

    def test_android_modes_embed_and_preserve_fields(self):
        app=self.app
        app._show_page(2)
        app.btn_win_to_apk.invoke()
        self.root.update()
        self.assertTrue(app._android_forms[1].winfo_ismapped())
        app._win_game_var.set("local-game")
        app.btn_patch_apk.invoke()
        self.root.update()
        self.assertFalse(app._android_forms[1].winfo_ismapped())
        self.assertTrue(app._android_forms[0].winfo_ismapped())
        self.assertEqual(app._win_game_var.get(),"local-game")

    def test_output_identity_and_redaction(self):
        a=gui.output_id("a/file.json","a","123")
        self.assertNotEqual(a,gui.output_id("b/file.json","b","123"))
        self.assertNotEqual(a,gui.output_id("a/file.json","a","124"))
        self.assertNotIn("sample-value",gui.redact("token=sample-value Bearer sample-value"))

    def test_cancel_does_not_destroy_active_worker(self):
        from unittest.mock import patch
        self.app._set_busy(True,"translate")
        with patch.object(gui.messagebox, "askyesno", return_value=True):
            self.app._on_close()
        self.assertTrue(self.app.cancel_event.is_set())
        self.assertTrue(self.root.winfo_exists())

    def test_failed_result_is_not_a_completed_checkpoint(self):
        import asyncio, tempfile
        from unittest.mock import patch
        from gt_core import translator
        with tempfile.TemporaryDirectory() as folder:
            path=os.path.join(folder,"test.jsonl")
            for ok in (False,True):
                with patch.object(translator,"translate_one",return_value=("测试",ok,"ok" if ok else "bad",1)):
                    asyncio.run(translator.run_batch_async("http://localhost",[("id","Test text here")],"en",
                                gui.Glossary(), self.app.cfg,path,1))
                self.assertEqual("id" in translator.load_checkpoint(path),ok)

    def test_cross_project_language_map_rejected(self):
        import json, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            other=root/"other"
            other.mkdir()
            zh=root/"a.json"
            mp=root/"a.loc_map.json"
            zh.write_text(json.dumps({"New Game":"新游戏"}),encoding="utf8")
            mp.write_text(json.dumps({"source_root":str(other),"files":[]}),encoding="utf8")
            with self.assertRaisesRegex(ValueError,"目录不匹配"):
                gui.rebuild_generic_loc(str(zh),str(mp),mode="inplace",expected_root=str(root))
            self.assertFalse(list(other.iterdir()))

    def test_proofreader_switch_keeps_draft(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        import tempfile,json
        from pathlib import Path
        def walk(widget):
            for child in widget.winfo_children():
                yield child
                yield from walk(child)
        with tempfile.TemporaryDirectory() as folder, patch.object(gui.messagebox,"showerror") as error:
            p=Path(folder)/"sample.zh.json"
            p.write_text(json.dumps({"New Game":"新游戏","Load Game":"读取"}),encoding="utf8")
            guards=[]
            gui.open_proofreader_window(self.root,initial_json=str(p),guards=guards)
            self.root.update()
            win=self.root.grab_current()
            widgets=list(walk(win))
            mode=next(x for x in widgets if isinstance(x,ttk.Combobox) and "全部条目" in x["values"])
            mode.set("全部条目")
            mode.event_generate("<<ComboboxSelected>>")
            self.root.update()
            tree=next(x for x in widgets if isinstance(x,ttk.Treeview))
            tree.selection_set("0")
            self.root.update()
            target=next(x for x in widgets if isinstance(x,tk.Text) and str(x["state"])=="normal")
            target.insert("end","修改")
            tree.selection_set("1")
            self.root.update()
            tree.selection_set("0")
            self.root.update()
            self.assertEqual(target.get("1.0","end-1c"),"新游戏修改")
            with patch.object(gui.messagebox,"askyesno",return_value=False):
                self.assertFalse(guards[0]())
            with patch.object(gui.messagebox,"askyesno",return_value=True):
                self.assertTrue(guards[0]())
            error.assert_not_called()

    def test_unity_existing_mode_and_buttons(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.app.game_dir_var.set(folder)
            u=types.SimpleNamespace(backend="mono",unity_version="2018",arch="x64",has_bepinex=True,has_xunity=True)
            self.app._render_engine((folder,"unity","","unity","",folder,folder,None,
                                     (u,["DumbRendererDemosaic.dll"],"none"),True))
            self.root.update()
            self.assertTrue(self.app.unity_demosaic_cb.instate(["!disabled","readonly"]))
            self.assertEqual(self.app.unity_demosaic_var.get(),gui.DEMOSAIC_MODES[1][1])
            self.assertTrue(self.app.btn_apply_demosaic.instate(["disabled"]))
            self.app.unity_demosaic_var.set(gui.DEMOSAIC_MODES[0][1])
            self.assertEqual(self.app.btn_apply_demosaic["text"],"移除")
            self.assertTrue(self.app.btn_apply_demosaic.instate(["!disabled"]))
            self.assertTrue(self.app.btn_remove.winfo_ismapped())

    def test_engine_repair_commit_and_rollback(self):
        from gt_core import deployer
        from gt_core.config import AppConfig
        from unittest.mock import patch
        from pathlib import Path
        import tempfile, zipfile
        with tempfile.TemporaryDirectory() as folder:
            runtime=Path(folder,"20_env","llama")
            model=Path(folder,"10_model")
            runtime.mkdir(parents=True)
            model.mkdir()
            exe=runtime/"llama-server.exe"
            weights=model/deployer.MODEL_CATALOG["Q4_K_M"]["filename"]
            exe.write_bytes(b"old")
            weights.write_bytes(b"old")
            def mock_asset(name,dest,*args):
                if name.endswith(".zip"):
                    with zipfile.ZipFile(dest,"w") as z:
                        z.writestr("llama-server.exe",b"new")
                else:
                    Path(dest).write_bytes(b"new")
            with patch.multiple(deployer,ROOT=folder,LLAMA_DIR=str(runtime),MODEL_DIR=str(model),
                    ensure_base_structure=lambda:None,load_config=AppConfig,
                    check_disk_space_for_deploy=lambda *_:(0,99999),
                    _download_verified_from_mirrors=mock_asset),patch.object(deployer,"save_config") as save:
                save.side_effect=OSError("模拟配置保存失败")
                with self.assertRaisesRegex(OSError,"模拟配置保存失败"):
                    deployer.deploy_base("cpu","Q4_K_M",repair=True)
                self.assertEqual((exe.read_bytes(),weights.read_bytes()),(b"old",b"old"))
                save.side_effect=None
                deployer.deploy_base("cpu","Q4_K_M",repair=True)
                self.assertEqual((exe.read_bytes(),weights.read_bytes()),(b"new",b"new"))
                backup=next(runtime.parent.glob("llama.backup-*"))
                self.assertEqual((backup/"llama-server.exe").read_bytes(),b"old")

    def test_save_editor_switch_confirmation_and_actor_draft(self):
        from tkinter import ttk
        from unittest.mock import patch
        from pathlib import Path
        import tempfile, json
        def walk(w):
            for child in w.winfo_children():
                yield child
                yield from walk(child)
        with tempfile.TemporaryDirectory() as folder, patch.object(gui.messagebox,"showerror") as error, \
                patch.object(gui.messagebox,"showwarning") as warn, patch.object(gui.messagebox,"askyesno") as confirm:
            save=Path(folder,"save")
            save.mkdir()
            data={"party":{"_gold":10},"actors":{"_data":[None]+[
                {"_actorId":i,"_name":"actor"+str(i),"_level":5,"_classId":1,"_hp":50,
                 "_mp":10,"_exp":{"1":10},"_paramPlus":[0]*8} for i in [1,2]]}}
            for i in [1,2]:
                (save/f"file{i}.rpgsave").write_text(json.dumps(data),encoding="utf8")
            self.app.game_dir_var.set(folder)
            self.app._open_rpgm_save_editor_dialog()
            self.root.update()
            widgets=list(walk(self.root.grab_current()))
            slots,actors=[w for w in widgets if isinstance(w,ttk.Combobox)][:2]
            level=next(w for w in widgets if type(w) is ttk.Entry and w.get()=="5")
            level.delete(0,"end")
            level.insert(0,"7")
            for index in [1,0]:
                actors.current(index)
                actors.event_generate("<<ComboboxSelected>>")
                self.root.update()
            self.assertEqual(level.get(),"7")
            confirm.return_value=False
            slots.current(1)
            slots.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertTrue(slots.get().endswith("file1.rpgsave"))
            confirm.return_value=True
            next(w for w in widgets if isinstance(w,ttk.Button) and w["text"].startswith("保存修改")).invoke()
            self.assertEqual(gui.load_rpgm_save(str(save/"file1.rpgsave"))[1]["actors"]["_data"][1]["_level"],7)
            self.assertEqual(gui.load_rpgm_save(str(save/"file2.rpgsave"))[1]["actors"]["_data"][1]["_level"],5)
            self.assertTrue(self.app._guards[0]())
            error.assert_not_called()
            warn.assert_not_called()

    def test_paused_job_skips_patch(self):
        import tempfile,json
        from pathlib import Path
        from unittest.mock import patch
        from gt_core.config import AppConfig
        with tempfile.TemporaryDirectory() as folder, patch.object(gui.messagebox,"showerror") as error:
            src=Path(folder,"texts.json")
            src.write_text(json.dumps({"Start a new game":"Start a new game"}),encoding="utf8")
            app=self.app
            app._session_log=Path(folder,"temp.log")
            app.lang_var.set("en")
            cfg=AppConfig()
            cfg.api_mode="external"
            def extracted(*args,**kwargs):
                return types.SimpleNamespace(out_json_path=str(src),warnings=[],extracted_count=1)
            async def run(*args,**kwargs):
                app.cancel_event.set()
                return {},[],dict(done=0,ok=0,retried_ok=0,failed=0,batch_total=0,batch_aligned=0,tokens=0)
            with patch.multiple(gui,load_config=lambda:cfg,check_ready=lambda:(False,False,""),
                    OUTPUT_DIR=folder,WORK_DIR=folder,LOGS_DIR=folder,extract_from_game_dir=extracted,
                    run_batch_async=run),patch.object(gui,"install_patch_to_game") as install:
                app._launch_translation_job(None,folder)
                def wait():
                    if app.is_busy:
                        self.root.after(25,wait)
                    else:
                        self.root.quit()
                self.root.after(40,wait)
                self.root.after(7000,self.root.quit)
                self.root.mainloop()
                error.assert_not_called()
                install.assert_not_called()
                self.assertFalse(app.is_busy)
                self.assertIn("已暂停",app.status_var.get())
                self.assertFalse(json.loads(next(Path(folder).glob("*_report.json")).read_text(encoding="utf8"))["completed"])

    def test_page_state_and_log(self):
        app = self.app
        app.input_var.set("sample.json")
        app.include_cheat_box_var.set(True)
        for i, (button, mark) in enumerate(app._nav):
            button.invoke()
            self.root.update()
            self.assertTrue(app._pages[i].winfo_ismapped())
            self.assertEqual(sum(p.winfo_ismapped() for p in app._pages), 1)
            self.assertTrue(button.instate(["selected"]))
        self.assertEqual(app.input_var.get(), "sample.json")
        self.assertTrue(app.include_cheat_box_var.get())
        self.assertFalse(app.log_box.winfo_ismapped())
        app._toggle.invoke()
        self.root.update()
        self.assertTrue(app.log_box.winfo_ismapped())
        app._toggle.invoke()
        self.root.update()
        self.assertFalse(app.log_box.winfo_ismapped())

    def test_busy_controls_and_cancel(self):
        app = self.app
        for mode in ("translate", "deploy", "extract", "scan"):
            app.cancel_event.clear()
            app._set_busy(True, mode)
            app._show_page(2)
            self.root.update()
            self.assertTrue(all(w.instate(["disabled"]) for w in app._actions))
            self.assertEqual(app.btn_stop.winfo_ismapped(), mode == "translate")
            self.assertEqual(app.btn_cancel_deploy.winfo_ismapped(), mode == "deploy")
            if mode == "translate":
                app.btn_stop.invoke()
                self.assertTrue(app.cancel_event.is_set())
                self.assertTrue(app.btn_stop.instate(["disabled"]))
            app._set_busy(False)
            self.root.update()
            self.assertTrue(app.backend_cb.instate(["readonly", "!disabled"]))
            self.assertTrue(app.btn_oneclick_all.instate(["!disabled"]))

    def test_cancel_chooser_does_not_launch_translation(self):
        from unittest.mock import patch
        app = self.app
        with patch.object(app, "_check_backend_ready", return_value=True), \
             patch.object(gui.filedialog, "askopenfilename", return_value="") as pick_file, \
             patch.object(gui.filedialog, "askdirectory", return_value="") as pick_game, \
             patch.object(app, "_launch_translation_job") as launch:
            app._start_translate()
            app._start_oneclick_pipeline()
            pick_file.assert_called_once()
            pick_game.assert_called_once()
            launch.assert_not_called()

    def test_generic_loc_page1_jump_and_stay_in_place(self):
        import json
        import shutil
        import tempfile
        from unittest.mock import patch

        app = self.app
        tmp = tempfile.mkdtemp(prefix="ut_gl_gui_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        src = os.path.join(tmp, "content", "data", "Localization", "source")
        os.makedirs(src)
        with open(os.path.join(src, "strings.json"), "w", encoding="utf-8") as f:
            json.dump({"ui": {"ok": "Confirm Action"}}, f)

        # 1) Page 1 识别到小众游戏目录后显示直达跳转按钮，并可直接跳至 04 游戏工具 + 打开处理窗口
        app.game_dir_var.set(tmp)
        app._inspect_selected_game()
        self.root.update()
        self.assertTrue(app._detected_generic_loc)
        self.assertTrue(app._generic_jump_row.winfo_ismapped())

        with patch.object(gui.messagebox, "showinfo") as m_info:
            app.btn_jump_generic.invoke()
            self.root.update()
            self.assertEqual(app._screen, 3)
            win = app._generic_loc_win
            self.assertIsNotNone(win)
            self.assertTrue(win.winfo_exists())
            # 非模态单例：不得调用 grab_set，方便查看主窗口翻译进度与日志
            self.assertIsNone(win.grab_current())

            # 弹窗最小宽度必须能容纳底部全部按钮，防止高 DPI 下折叠/裁切
            btns_frame = app._generic_loc_widgets["btns"]
            btn_sum = sum(c.winfo_reqwidth() for c in btns_frame.winfo_children())
            self.assertGreaterEqual(win.minsize()[0], btn_sum)

            # 提取完成后必须留在原处（仍在第 4 页、弹窗未销毁），等待译文回传
            fake_json = os.path.join(tmp, "ext.json")
            fake_map = os.path.join(tmp, "ext.json.loc_map.json")
            fake_res = types.SimpleNamespace(
                out_json_path=fake_json,
                loc_map_path=fake_map,
                files_scanned=1,
                extracted_count=1,
                record_count=1,
            )
            with patch.object(gui, "extract_generic_loc", return_value=fake_res):
                app._generic_loc_widgets["do_extract"]()
                import time
                deadline = time.monotonic()+3
                while app.is_busy and time.monotonic()<deadline:
                    self.root.update()
                    time.sleep(.01)
            self.assertEqual(app.input_var.get(), fake_json)
            self.assertEqual(app._screen, 3)
            self.assertTrue(win.winfo_exists())
            self.assertEqual(app._generic_loc_widgets["map_var"].get(), fake_map)
            m_info.assert_not_called()
            app._generic_loc_widgets["zh_var"].set("old.json")
            app._generic_loc_widgets["exclude"].set("ignore.json")
            self.assertEqual(app._generic_loc_widgets["map_var"].get(), "")
            self.assertEqual(app._generic_loc_widgets["zh_var"].get(), "")
            self.assertFalse(app._generic_loc_state.get("extracted_json"))
            win.destroy()

        # 2) 切换为常规内置引擎后，隐藏小众游戏直达按钮
        rp = os.path.join(tmp, "RenpyGame")
        os.makedirs(os.path.join(rp, "game"))
        os.makedirs(os.path.join(rp, "renpy"))
        with open(os.path.join(rp, "game", "script.rpy"), "w", encoding="utf-8") as f:
            f.write("label start:\n    'hi'\n")
        app.game_dir_var.set(rp)
        app._inspect_selected_game()
        self.root.update()
        self.assertFalse(app._detected_generic_loc)
        self.assertFalse(app._generic_jump_row.winfo_ismapped())

    def test_no_excessive_empty_gap_between_body_and_footer(self):
        app = self.app
        for page_idx in (0, 2):
            app._show_page(page_idx)
            self.root.update_idletasks()
            self.root.update()
            canvas_h = app._canvas.winfo_height()
            host_req_h = app._host.winfo_reqheight()
            self.assertLessEqual(abs(canvas_h - host_req_h), 16, f"page {page_idx}: canvas={canvas_h}, req={host_req_h}")
            page_bottom = app._pages[page_idx].winfo_rooty() + app._pages[page_idx].winfo_height()
            prog_top = app.progress.winfo_rooty()
            gap = prog_top - page_bottom
            self.assertGreaterEqual(gap, 0)
            self.assertLessEqual(gap, 40, f"page {page_idx}: empty gap={gap}px")

        app._toggle.invoke()
        self.root.update_idletasks()
        self.root.update()
        page_bottom = app._pages[2].winfo_rooty() + app._pages[2].winfo_height()
        gap_collapsed = app.progress.winfo_rooty() - page_bottom
        self.assertGreaterEqual(gap_collapsed, 0)
        self.assertLessEqual(gap_collapsed, 40, f"collapsed log empty gap={gap_collapsed}px")

    def test_model_selector_includes_hy_mt3_and_updates_hot_switch_button(self):
        import tempfile
        import shutil
        from unittest.mock import patch

        app = self.app
        vals = tuple(app.quant_cb.cget("values"))
        self.assertEqual(vals[0], "Hy-MT3-1.8B-Q8_0")
        self.assertEqual(vals[1], "Hy-MT3-1.8B-Q4_K_M")
        self.assertIn("Hy-MT3-1.8B-Q8_0", vals)
        self.assertIn("Hy-MT3-1.8B-Q4_K_M", vals)
        self.assertIn("HY-MT1.5-1.8B-Q8_0", vals)
        self.assertIn("HY-MT1.5-1.8B-Q4_K_M", vals)
        menu_labels = [
            app._help_menu.entrycget(i, "label")
            for i in range((app._help_menu.index("end") or -1) + 1)
            if app._help_menu.type(i) == "command"
        ]
        self.assertIn("来源", menu_labels)

        tmp = tempfile.mkdtemp(prefix="ut_model_sel_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        llama_dir = os.path.join(tmp, "20_env", "llama")
        model_dir = os.path.join(tmp, "10_model")
        os.makedirs(llama_dir, exist_ok=True)
        os.makedirs(model_dir, exist_ok=True)
        with open(os.path.join(llama_dir, "llama-server.exe"), "wb") as f:
            f.write(b"EXE")
        with open(os.path.join(model_dir, "HY-MT1.5-1.8B-Q8_0.gguf"), "wb") as f:
            f.write(b"OLD")
        with open(os.path.join(model_dir, "Hy-MT3-1.8B-Q4_K_M.gguf"), "wb") as f:
            f.write(b"NEW")

        app.cfg.api_mode = "local"
        app.cfg.model_path = "10_model/HY-MT1.5-1.8B-Q8_0.gguf"
        with patch.object(gui, "LLAMA_DIR", llama_dir), patch.object(gui, "MODEL_DIR", model_dir):
            app.quant_var.set("Hy-MT3-1.8B-Q8_0")
            self.assertEqual(app.btn_deploy.cget("text"), "下载并切换模型")
            self.assertIn("需下载", app._space_label.get())

            app.quant_var.set("Hy-MT3-1.8B-Q4_K_M")
            self.assertEqual(app.btn_deploy.cget("text"), "切换为此模型")
            self.assertIn("可直接热切换", app._space_label.get())

            app.quant_var.set("HY-MT1.5-1.8B-Q8_0")
            self.assertEqual(app.btn_deploy.cget("text"), "检查/补齐环境")
            self.assertIn("当前生效", app._space_label.get())

    def test_model_switch_refreshes_page1_summary_and_checkpoint_meta(self):
        import json
        import shutil
        import tempfile
        from gt_core import translator

        app = self.app
        app.cfg.api_mode = "local"
        app.cfg.model_path = "10_model/Hy-MT3-1.8B-Q8_0.gguf"
        app._after_deploy()
        self.root.update()
        self.assertIn("Hy-MT3-1.8B-Q8_0", app.api_mode_lbl_var.get())
        self.assertNotIn("HY-MT1.5", app.api_mode_lbl_var.get())
        self.assertIn("Hy-MT3-1.8B-Q8_0", app._summary.get())
        self.assertNotIn("HY-MT1.5", app._summary.get())

        tmp = tempfile.mkdtemp(prefix="ut_ckpt_meta_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        ckpt = os.path.join(tmp, "game.jsonl")
        translator.write_checkpoint_header(ckpt, "Hy-MT3-1.8B-Q8_0.gguf")
        with open(ckpt, "a", encoding="utf-8") as f:
            f.write(json.dumps({"h": "abc123", "v": "你好"}, ensure_ascii=False) + "\n")
        self.assertEqual(translator.read_checkpoint_model(ckpt), "Hy-MT3-1.8B-Q8_0.gguf")
        loaded = translator.load_checkpoint(ckpt)
        self.assertEqual(loaded, {"abc123": "你好"})

    def test_source_dialog_shows_clickable_link_not_entry(self):
        import gc
        import tkinter as tk
        from tkinter import ttk

        app = self.app
        before = set(self.root.winfo_children())
        app._show_source_dialog()
        gc.collect()
        self.root.update()
        after = [w for w in self.root.winfo_children() if w not in before and isinstance(w, tk.Toplevel)]
        self.assertEqual(len(after), 1)
        win = after[0]
        try:
            all_widgets = []

            def _walk(node):
                for ch in node.winfo_children():
                    all_widgets.append(ch)
                    _walk(ch)

            _walk(win)
            entries = [w for w in all_widgets if isinstance(w, (tk.Entry, ttk.Entry))]
            self.assertEqual(entries, [])
            link_labels = [
                w for w in all_widgets
                if isinstance(w, tk.Label) and w.cget("text") == gui.GITHUB_REPO_URL
            ]
            self.assertEqual(len(link_labels), 1)
        finally:
            if win.winfo_exists():
                win.destroy()


if __name__ == "__main__":
    unittest.main()
