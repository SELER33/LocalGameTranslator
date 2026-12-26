# -*- coding: utf-8 -*-
"""Zero-Gradle builder for the minimal MITNC-1.0 Android WebView shell template APK.

Uses only Android SDK build-tools (aapt2, d8), platforms/android-*/android.jar, and JDK javac.
Outputs an unsigned template APK (lgt_webview_shell.apk) whose package name and label are
rewritten at conversion time by 30_src/win_to_apk.py.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

SHELL_DIR = pathlib.Path(__file__).resolve().parent


def _ver_key(name: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", name)]
    return tuple(nums) if nums else (0,)


def _find_sdk_root() -> pathlib.Path:
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = (os.environ.get(env_key) or "").strip()
        if val and pathlib.Path(val).is_dir():
            return pathlib.Path(val)
    cands = [
        pathlib.Path(os.path.expanduser("~")) / "AppData" / "Local" / "Android" / "Sdk",
        pathlib.Path("/usr/local/lib/android/sdk"),
        pathlib.Path("/opt/android-sdk"),
    ]
    for c in cands:
        if c.is_dir():
            return c
    raise FileNotFoundError("Android SDK not found (set ANDROID_HOME or ANDROID_SDK_ROOT).")


def _pick_tool(build_tools_dir: pathlib.Path, stem: str) -> pathlib.Path:
    exts = (".exe", ".bat", ".cmd", "") if sys.platform == "win32" else ("",)
    dirs = sorted((p for p in build_tools_dir.iterdir() if p.is_dir()), key=lambda p: _ver_key(p.name), reverse=True)
    for d in dirs:
        for ext in exts:
            cand = d / (stem + ext)
            if cand.is_file():
                return cand
    raise FileNotFoundError(f"Tool '{stem}' not found under {build_tools_dir}")


def _pick_android_jar(platforms_dir: pathlib.Path) -> pathlib.Path:
    dirs = sorted(
        (p for p in platforms_dir.iterdir() if p.is_dir() and (p / "android.jar").is_file()),
        key=lambda p: _ver_key(p.name),
        reverse=True,
    )
    if not dirs:
        raise FileNotFoundError(f"No android.jar found under {platforms_dir}")
    return dirs[0] / "android.jar"


def _run(cmd: list[str], cwd: pathlib.Path | None = None) -> None:
    if sys.platform == "win32" and cmd[0].lower().endswith((".bat", ".cmd")):
        cmd = ["cmd", "/c"] + cmd
    print("[SHELL-BUILD]", " ".join(str(x) for x in cmd), flush=True)
    rc = subprocess.call(cmd, cwd=str(cwd) if cwd else None)
    if rc != 0:
        raise SystemExit(rc)


def build_shell_apk(out_path: pathlib.Path) -> pathlib.Path:
    sdk = _find_sdk_root()
    bt_dir = sdk / "build-tools"
    plat_dir = sdk / "platforms"
    aapt2 = _pick_tool(bt_dir, "aapt2")
    d8 = _pick_tool(bt_dir, "d8")
    android_jar = _pick_android_jar(plat_dir)
    javac = shutil.which("javac")
    if not javac:
        raise FileNotFoundError("javac not found in PATH.")

    manifest = SHELL_DIR / "AndroidManifest.xml"
    res_dir = SHELL_DIR / "res"
    java_src = SHELL_DIR / "src" / "com" / "lgt" / "shell" / "template" / "MainActivity.java"
    if not manifest.is_file() or not java_src.is_file():
        raise FileNotFoundError("Shell source files missing.")

    with tempfile.TemporaryDirectory(prefix="lgt_shell_") as td_str:
        td = pathlib.Path(td_str)
        res_zip = td / "compiled_res.zip"
        linked_apk = td / "linked.apk"
        classes_dir = td / "classes"
        dex_dir = td / "dex"
        classes_dir.mkdir(parents=True, exist_ok=True)
        dex_dir.mkdir(parents=True, exist_ok=True)

        # 1) Compile resources
        _run([str(aapt2), "compile", "--dir", str(res_dir), "-o", str(res_zip)])

        # 2) Link manifest + resources into unsigned base APK
        _run([
            str(aapt2), "link",
            "-o", str(linked_apk),
            "-I", str(android_jar),
            "--manifest", str(manifest),
            "--min-sdk-version", "24",
            "--target-sdk-version", "34",
            "--version-code", "1",
            "--version-name", "1.0.0",
            str(res_zip),
        ])

        # 3) Compile Java source (Java 8 bytecode for universal d8 compatibility)
        _run([
            javac,
            "--release", "8",
            "-encoding", "UTF-8",
            "-cp", str(android_jar),
            "-d", str(classes_dir),
            str(java_src),
        ])

        class_files = [str(p) for p in sorted(classes_dir.rglob("*.class"))]
        if not class_files:
            raise RuntimeError("javac produced no .class files.")

        # 4) Dex bytecode via d8
        _run([
            str(d8),
            "--min-api", "24",
            "--lib", str(android_jar),
            "--output", str(dex_dir),
            *class_files,
        ])
        classes_dex = dex_dir / "classes.dex"
        if not classes_dex.is_file():
            raise RuntimeError("d8 produced no classes.dex.")

        # 5) Inject classes.dex into linked template APK
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(linked_apk, "r") as zin, zipfile.ZipFile(out_path, "w") as zout:
            for info in zin.infolist():
                zout.writestr(info, zin.read(info))
            zout.write(classes_dex, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)

    print(f"[OK] Built template shell APK: {out_path} ({out_path.stat().st_size:,} bytes)", flush=True)
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Build minimal MITNC-1.0 Android WebView shell template APK")
    ap.add_argument("--out", default="lgt_webview_shell.apk", help="Output template APK path")
    args = ap.parse_args()
    build_shell_apk(pathlib.Path(args.out).resolve())


if __name__ == "__main__":
    main()
