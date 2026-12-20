# -*- coding: utf-8 -*-
"""公开可重现的单文件 EXE 构建脚本（基于 Nuitka 原生 C 编译，无 UPX）。

用法：
  pip install -r requirements.txt nuitka zstandard ordered-set
  python build_exe.py --version 1.1.2.0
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


def build(version: str = "1.1.2.0", jobs: int = 0, compiler: str = "mingw64", keep_tmp: bool = False) -> str:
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
        "--onefile-tempdir-spec={PROGRAM_DIR}/20_env/app_cache/{VERSION}",
        "--onefile-cache-mode=cached",
        "--company-name=LocalGameTranslator",
        "--product-name=LocalGameTranslator",
        "--file-description=Local HY-MT1.5 Game Translator, Extractor and Lossless Patcher",
        f"--file-version={version}",
        f"--product-version={version}",
        f"--output-dir={out_dir}",
        "--output-filename=GameTranslator.exe",
        "--assume-yes-for-downloads",
    ]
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
    shutil.copy2(built_exe, final_exe)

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
    ap.add_argument("--version", default="1.1.2.0", help="Windows PE version (4-part, e.g. 1.1.2.0)")
    ap.add_argument("--jobs", type=int, default=0, help="Parallel C compile jobs (0=auto)")
    ap.add_argument("--compiler", choices=("mingw64", "msvc"), default="mingw64")
    ap.add_argument("--keep-tmp", action="store_true", help="Keep intermediate Nuitka build dirs")
    args = ap.parse_args()
    build(version=args.version, jobs=args.jobs, compiler=args.compiler, keep_tmp=args.keep_tmp)


if __name__ == "__main__":
    main()
