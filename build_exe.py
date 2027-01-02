# -*- coding: utf-8 -*-
"""公开可重现的单文件 EXE 构建脚本（基于 Nuitka 原生 C 编译，无 UPX）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(ROOT, "30_src")
NOFOLLOW_IMPORTS = "numpy.testing,numpy.f2py,numpy.ma,numpy.polynomial,pytest,unittest,sympy,mpmath,onnxruntime.tools,onnxruntime.quantization,onnxruntime.transformers,onnxruntime.training,PIL.ImageQt,PIL.ImageShow,PIL.PyAccess"


def load_default_version(src_dir: str = SRC_DIR) -> str:
    ver_file = os.path.join(src_dir, "version.py")
    if os.path.isfile(ver_file):
        with open(ver_file, "r", encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', txt)
        if m:
            return m.group(1).strip()
    return "2.4.1"


DEFAULT_VERSION = load_default_version()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def write_release_pins(dst_py: str, version: str, shell_sha256: str) -> None:
    digest = (shell_sha256 or "").strip().lower()
    if digest and not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("壳模板 SHA-256 必须是 64 位十六进制字符串")
    tag = f"v{version.strip().lstrip('vV')}" if digest else ""
    with open(dst_py, "w", encoding="utf-8") as f:
        f.write(f'PINNED_SHELL_APK_SHA256 = "{digest}"\n')
        f.write(f"PINNED_SHELL_RELEASE_TAG = {json.dumps(tag)}\n")


def _to_pe_4part_version(version: str) -> str:
    v = version.strip().lstrip("vV")
    parts = [p for p in v.split(".") if p.isdigit()]
    while len(parts) < 4:
        parts.append("0")
    return ".".join(parts[:4])


def build_nuitka_cmd(
    pe_version: str,
    out_dir: str,
    entry_py: str,
    *,
    jobs: int = 0,
    compiler: str = "mingw64",
    icon_ico: str = "",
    fast: bool = False,
) -> list[str]:
    n_jobs = jobs or max(2, os.cpu_count() or 4)
    cmd = [
        sys.executable, "-m", "nuitka",
        "--onefile",
        f"--jobs={n_jobs}",
        "--lto=no",
        f"--nofollow-import-to={NOFOLLOW_IMPORTS}",
        "--windows-console-mode=disable",
        "--enable-plugin=tk-inter",
        "--include-package=gt_core",
        "--include-package-data=py3langid",
        "--onefile-tempdir-spec={PROGRAM_DIR}/20_env/app_cache/{VERSION}-desktop-turbo170-ui3",
        "--onefile-cache-mode=cached",
        "--company-name=LocalGameTranslator",
        "--product-name=LocalGameTranslator",
        "--file-description=Local HY-MT1.5 Game Translator, Extractor and Lossless Patcher",
        f"--file-version={pe_version}",
        f"--product-version={pe_version}",
        f"--output-dir={out_dir}",
        "--output-filename=GameTranslator.exe",
        "--assume-yes-for-downloads",
    ]
    if fast:
        cmd.append("--onefile-no-compression")
    if icon_ico and os.path.isfile(icon_ico):
        cmd.append(f"--windows-icon-from-ico={icon_ico}")
        cmd.append(f"--include-data-files={icon_ico}=gt_core/assets/app_icon.ico")
    if compiler == "mingw64":
        cmd.append("--mingw64")
    elif compiler == "msvc":
        cmd.append("--msvc=latest")
    cmd.append(entry_py)
    return cmd


def _sync_staged_version(stage_ver_py: str, version: str) -> None:
    clean_ver = version.strip().lstrip("vV")
    if os.path.isfile(stage_ver_py):
        with open(stage_ver_py, "r", encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', txt)
        if m and m.group(1).strip() == clean_ver:
            return
    with open(stage_ver_py, "w", encoding="utf-8") as f:
        f.write(
            "# -*- coding: utf-8 -*-\n"
            '"""应用程序版本号单点定义（抽离自 gui.py，避免发版改版本号击穿 gui.c 缓存）。"""\n\n'
            f'APP_VERSION = "{clean_ver}"\n'
        )


def build(
    version: str = DEFAULT_VERSION,
    jobs: int = 0,
    compiler: str = "mingw64",
    keep_tmp: bool = False,
    shell_apk: str = "",
    shell_sha256: str = "",
    fast: bool = False,
) -> str:
    if fast:
        keep_tmp = True
    if shell_apk:
        actual = sha256_file(shell_apk)
        if shell_sha256 and shell_sha256.strip().lower() != actual:
            raise ValueError("--shell-sha256 与 --shell-apk 的 SHA-256 不一致")
        shell_sha256 = actual
    pe_version = _to_pe_4part_version(version)
    tmp_root = os.path.join(ROOT, "20_env", "tmp")
    stage = os.path.join(tmp_root, "build_stage")
    out_dir = os.path.join(tmp_root, "nuitka_out")
    cache_dir = os.path.join(tmp_root, "nuitka_cache")

    if os.path.exists(stage):
        shutil.rmtree(stage)
    os.makedirs(os.path.join(stage, "gt_core"), exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(cache_dir, exist_ok=True)

    for fn in os.listdir(SRC_DIR):
        if fn.endswith(".py"):
            shutil.copy2(os.path.join(SRC_DIR, fn), os.path.join(stage, "gt_core", fn))
    _sync_staged_version(os.path.join(stage, "gt_core", "version.py"), version)
    write_release_pins(os.path.join(stage, "gt_core", "_release_pins.py"), version, shell_sha256)
    assets_src = os.path.join(SRC_DIR, "assets")
    if os.path.isdir(assets_src):
        shutil.copytree(assets_src, os.path.join(stage, "gt_core", "assets"), dirs_exist_ok=True)
    icon_ico = os.path.join(assets_src, "app_icon.ico")

    entry_py = os.path.join(stage, "compiled_entry.py")
    with open(entry_py, "w", encoding="utf-8") as f:
        f.write(
            "# -*- coding: utf-8 -*-\n"
            "import sys\n"
            "from gt_core import gui, translator\n\n"
            "def main():\n"
            "    if '--cli' in sys.argv:\n"
            "        sys.argv.remove('--cli')\n"
            "        translator.main()\n"
            "    else:\n"
            "        gui.main()\n\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        )

    cmd = build_nuitka_cmd(
        pe_version,
        out_dir,
        entry_py,
        jobs=jobs,
        compiler=compiler,
        icon_ico=icon_ico,
        fast=fast,
    )

    env = os.environ.copy()
    env["TEMP"] = tmp_root
    env["TMP"] = tmp_root
    env["NUITKA_CACHE_DIR"] = cache_dir

    t0 = time.perf_counter()
    print("[BUILD]", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=stage, env=env)
    if rc != 0:
        raise SystemExit(rc)

    built_exe = os.path.join(out_dir, "GameTranslator.exe")
    final_exe = os.path.join(ROOT, "GameTranslator.exe")
    pending = os.path.join(out_dir, "GameTranslator.ready.exe")
    shutil.copy2(built_exe, pending)
    os.replace(pending, final_exe)

    elapsed = time.perf_counter() - t0
    digest = sha256_file(final_exe)
    size_mb = os.path.getsize(final_exe) / (1024 * 1024)
    mode_tag = ", fast" if fast else ""
    print(f"[OK] {final_exe} ({size_mb:.2f} MB, {elapsed:.1f}s{mode_tag}) SHA256={digest}", flush=True)

    if not keep_tmp:
        for p in (stage, out_dir):
            if os.path.exists(p):
                shutil.rmtree(p, ignore_errors=True)
    return final_exe


def main():
    ap = argparse.ArgumentParser(description="Reproducible Nuitka build script for GameTranslator.exe")
    ap.add_argument("--version", default=DEFAULT_VERSION, help=f"Semver version (3-part, e.g. {DEFAULT_VERSION})")
    ap.add_argument("--jobs", type=int, default=0, help="Parallel C compile jobs (0=auto)")
    ap.add_argument("--compiler", choices=("mingw64", "msvc"), default="mingw64")
    ap.add_argument("--keep-tmp", action="store_true", help="Keep intermediate Nuitka build dirs")
    ap.add_argument(
        "--fast",
        action="store_true",
        help="Local dev fast mode: disables onefile compression and keeps temp dirs (DO NOT use for Release)",
    )
    ap.add_argument("--shell-apk", default="", help="WebView shell APK to pin in the release")
    ap.add_argument("--shell-sha256", default="", help="Expected SHA-256 of the WebView shell APK")
    args = ap.parse_args()
    build(
        version=args.version,
        jobs=args.jobs,
        compiler=args.compiler,
        keep_tmp=args.keep_tmp,
        shell_apk=args.shell_apk,
        shell_sha256=args.shell_sha256,
        fast=args.fast,
    )


if __name__ == "__main__":
    main()
