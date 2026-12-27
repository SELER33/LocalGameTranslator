# -*- coding: utf-8 -*-
"""公开可重现的单文件 EXE 构建脚本（基于 Nuitka 原生 C 编译，无 UPX）。

用法：
  pip install -r requirements.txt nuitka zstandard ordered-set
  python build_exe.py --version 2.1.0
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(ROOT, "30_src")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _to_pe_4part_version(version: str) -> str:
    """将三段语义化版本（如 2.1.0）自动补齐为 Windows PE 所需的四段格式（2.1.0.0）。"""
    v = version.strip().lstrip("vV")
    parts = [p for p in v.split(".") if p.isdigit()]
    while len(parts) < 4:
        parts.append("0")
    return ".".join(parts[:4])


def build(version: str = "2.1.0", jobs: int = 0, compiler: str = "mingw64", keep_tmp: bool = False) -> str:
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

    # Nuitka 生成 C 结构体标识符不能以数字开头，因此暂存映射 30_src -> gt_core
    for fn in os.listdir(SRC_DIR):
        if fn.endswith(".py"):
            shutil.copy2(os.path.join(SRC_DIR, fn), os.path.join(stage, "gt_core", fn))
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

    n_jobs = jobs or max(2, min(16, os.cpu_count() or 4))
    cmd = [
        sys.executable, "-m", "nuitka",
        "--onefile",
        f"--jobs={n_jobs}",
        "--windows-console-mode=disable",
        "--enable-plugin=tk-inter",
        "--include-package=gt_core",
        "--include-package-data=py3langid",
        "--onefile-tempdir-spec={PROGRAM_DIR}/20_env/app_cache/{VERSION}-desktop",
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
    if os.path.isfile(icon_ico):
        cmd.append(f"--windows-icon-from-ico={icon_ico}")
        cmd.append(f"--include-data-files={icon_ico}=gt_core/assets/app_icon.ico")
    if compiler == "mingw64":
        cmd.append("--mingw64")
    elif compiler == "msvc":
        cmd.append("--msvc=latest")
    cmd.append(entry_py)

    env = os.environ.copy()
    env["TEMP"] = tmp_root
    env["TMP"] = tmp_root
    env["NUITKA_CACHE_DIR"] = cache_dir

    print("[BUILD]", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=stage, env=env)
    if rc != 0:
        raise SystemExit(rc)

    built_exe = os.path.join(out_dir, "GameTranslator.exe")
    final_exe = os.path.join(ROOT, "GameTranslator.exe")
    # Never truncate a working executable if the copy is interrupted.
    pending = os.path.join(out_dir, "GameTranslator.ready.exe")
    shutil.copy2(built_exe, pending)
    os.replace(pending, final_exe)

    digest = sha256_file(final_exe)
    size_mb = os.path.getsize(final_exe) / (1024 * 1024)
    print(f"[OK] {final_exe} ({size_mb:.2f} MB) SHA256={digest}", flush=True)

    if not keep_tmp:
        for p in (stage, out_dir):
            if os.path.exists(p):
                shutil.rmtree(p, ignore_errors=True)
    return final_exe


def main():
    ap = argparse.ArgumentParser(description="Reproducible Nuitka build script for GameTranslator.exe")
    ap.add_argument("--version", default="2.1.0", help="Semver version (3-part, e.g. 2.1.0)")
    ap.add_argument("--jobs", type=int, default=0, help="Parallel C compile jobs (0=auto)")
    ap.add_argument("--compiler", choices=("mingw64", "msvc"), default="mingw64")
    ap.add_argument("--keep-tmp", action="store_true", help="Keep intermediate Nuitka build dirs")
    args = ap.parse_args()
    build(version=args.version, jobs=args.jobs, compiler=args.compiler, keep_tmp=args.keep_tmp)


if __name__ == "__main__":
    main()
