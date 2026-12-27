# -*- coding: utf-8 -*-
"""Unity 运行时（BepInEx + XUnity.AutoTranslator）自动识别、SHA-256 强校验缓存、黑体锚定与无损安装模块。"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import struct
import threading
import zipfile
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import httpx

from .config import ROOT

UNITY_RUNTIME_CACHE_DIR = os.path.join(ROOT, "20_env", "unity_runtime")
CUSTOM_FONT_DIR = os.path.join(ROOT, "20_env", "fonts")

ANCHOR_FONT_NAME = "SimHei"

UNITY_RUNTIME_CATALOG: Dict[str, Dict[str, object]] = {
    "bepinex_mono_x64": {
        "filename": "BepInEx_win_x64_5.4.23.6.zip",
        "sha256": "6c57a714a892efb4e9e1fef63d608a3391f30ec984031c465404e4ee381a0755",
        "label": "BepInEx 5.4.23.6 (Mono x64)",
        "urls": [
            "https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.6/BepInEx_win_x64_5.4.23.6.zip",
            "https://ghfast.top/https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.6/BepInEx_win_x64_5.4.23.6.zip",
            "https://gh-proxy.com/https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.6/BepInEx_win_x64_5.4.23.6.zip",
        ],
    },
    "bepinex_mono_x86": {
        "filename": "BepInEx_win_x86_5.4.23.6.zip",
        "sha256": "a4024dafaca5d3784097e34b3c2921415030c0b461e52f30053ed8914be9622d",
        "label": "BepInEx 5.4.23.6 (Mono x86)",
        "urls": [
            "https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.6/BepInEx_win_x86_5.4.23.6.zip",
            "https://ghfast.top/https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.6/BepInEx_win_x86_5.4.23.6.zip",
            "https://gh-proxy.com/https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.6/BepInEx_win_x86_5.4.23.6.zip",
        ],
    },
    "bepinex_il2cpp_x64": {
        "filename": "BepInEx-Unity.IL2CPP-win-x64-6.0.0-be.794.zip",
        "sha256": "0db23e255f957d8c8e1eb5fa4c3a02487b14b9440eb2864abf30e9ec76ca1f60",
        "label": "BepInEx 6.0.0-be.794 (IL2CPP x64 · 兼容 Unity 6)",
        "urls": [
            "https://builds.bepinex.dev/projects/bepinex_be/794/BepInEx-Unity.IL2CPP-win-x64-6.0.0-be.794%2B54792c7.zip",
        ],
    },
    "bepinex_il2cpp_x86": {
        "filename": "BepInEx-Unity.IL2CPP-win-x86-6.0.0-be.794.zip",
        "sha256": "926a28ee84976c8c26a45a3dbc706f5ae8abdd019dd0ed6bd3f1beafc1e6bfdc",
        "label": "BepInEx 6.0.0-be.794 (IL2CPP x86 · 兼容 Unity 6)",
        "urls": [
            "https://builds.bepinex.dev/projects/bepinex_be/794/BepInEx-Unity.IL2CPP-win-x86-6.0.0-be.794%2B54792c7.zip",
        ],
    },
    "xunity_mono": {
        "filename": "XUnity.AutoTranslator-BepInEx-5.6.4.zip",
        "sha256": "95e242dc842f09ef1fda87c2d3092fcae5e79141c030f32b7a1fb570065865d7",
        "label": "XUnity.AutoTranslator 5.6.4 (Mono)",
        "urls": [
            "https://github.com/bbepis/XUnity.AutoTranslator/releases/download/v5.6.4/XUnity.AutoTranslator-BepInEx-5.6.4.zip",
            "https://ghfast.top/https://github.com/bbepis/XUnity.AutoTranslator/releases/download/v5.6.4/XUnity.AutoTranslator-BepInEx-5.6.4.zip",
            "https://gh-proxy.com/https://github.com/bbepis/XUnity.AutoTranslator/releases/download/v5.6.4/XUnity.AutoTranslator-BepInEx-5.6.4.zip",
        ],
    },
    "xunity_il2cpp": {
        "filename": "XUnity.AutoTranslator-BepInEx-IL2CPP-5.6.4.zip",
        "sha256": "0f3419c7c68bb0aa664bb594efeae15ad7c557e912f9d079f59d184282e7af6d",
        "label": "XUnity.AutoTranslator 5.6.4 (IL2CPP)",
        "urls": [
            "https://github.com/bbepis/XUnity.AutoTranslator/releases/download/v5.6.4/XUnity.AutoTranslator-BepInEx-IL2CPP-5.6.4.zip",
            "https://ghfast.top/https://github.com/bbepis/XUnity.AutoTranslator/releases/download/v5.6.4/XUnity.AutoTranslator-BepInEx-IL2CPP-5.6.4.zip",
            "https://gh-proxy.com/https://github.com/bbepis/XUnity.AutoTranslator/releases/download/v5.6.4/XUnity.AutoTranslator-BepInEx-IL2CPP-5.6.4.zip",
        ],
    },
    "demosaic_mono": {
        "filename": "UniversalUnityDemosaics_BepInEx5_v1.7.zip",
        "sha256": "b1bf1c575659de330a75083dbd4297e54b362caf492abe38da53b43e86010d3d",
        "label": "UniversalUnityDemosaics v1.7 (BepInEx 5 / Mono)",
        "urls": [
            "https://github.com/ManlyMarco/UniversalUnityDemosaics/releases/download/v1.7/UniversalUnityDemosaics_BepInEx5_v1.7.zip",
            "https://ghfast.top/https://github.com/ManlyMarco/UniversalUnityDemosaics/releases/download/v1.7/UniversalUnityDemosaics_BepInEx5_v1.7.zip",
            "https://gh-proxy.com/https://github.com/ManlyMarco/UniversalUnityDemosaics/releases/download/v1.7/UniversalUnityDemosaics_BepInEx5_v1.7.zip",
        ],
    },
    "demosaic_il2cpp": {
        "filename": "UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v1.7.zip",
        "sha256": "1b3d3ba2cdad12dbfc3a12b6cc041e1c0e0cd017e5675cb336558809d1a12b1e",
        "label": "UniversalUnityDemosaics v1.7 (BepInEx 6 / IL2CPP net6)",
        "urls": [
            "https://github.com/ManlyMarco/UniversalUnityDemosaics/releases/download/v1.7/UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v1.7.zip",
            "https://ghfast.top/https://github.com/ManlyMarco/UniversalUnityDemosaics/releases/download/v1.7/UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v1.7.zip",
            "https://gh-proxy.com/https://github.com/ManlyMarco/UniversalUnityDemosaics/releases/download/v1.7/UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v1.7.zip",
        ],
    },
    "inspector_rue_mono": {
        "filename": "RuntimeUnityEditor.Bepin5_v6.3.2.2.zip",
        "sha256": "3b0f91e27ba75ced95c91550d78c31acb140be97a9efffa746469dae6fa7c582",
        "label": "RuntimeUnityEditor v6.3.2.2 (BepInEx 5 / Mono)",
        "urls": [
            "https://github.com/ManlyMarco/RuntimeUnityEditor/releases/download/v6.3.2.2/RuntimeUnityEditor.Bepin5_v6.3.2.2.zip",
            "https://ghfast.top/https://github.com/ManlyMarco/RuntimeUnityEditor/releases/download/v6.3.2.2/RuntimeUnityEditor.Bepin5_v6.3.2.2.zip",
            "https://gh-proxy.com/https://github.com/ManlyMarco/RuntimeUnityEditor/releases/download/v6.3.2.2/RuntimeUnityEditor.Bepin5_v6.3.2.2.zip",
        ],
    },
    "inspector_rue_il2cpp": {
        "filename": "RuntimeUnityEditor.Bepin6.IL2CPP_v6.3.2.2.zip",
        "sha256": "8254714adbffd2b1be87deef7ac530fa55d2fa99d4440118b2ee91568683ef3b",
        "label": "RuntimeUnityEditor v6.3.2.2 (BepInEx 6 / IL2CPP)",
        "urls": [
            "https://github.com/ManlyMarco/RuntimeUnityEditor/releases/download/v6.3.2.2/RuntimeUnityEditor.Bepin6.IL2CPP_v6.3.2.2.zip",
            "https://ghfast.top/https://github.com/ManlyMarco/RuntimeUnityEditor/releases/download/v6.3.2.2/RuntimeUnityEditor.Bepin6.IL2CPP_v6.3.2.2.zip",
            "https://gh-proxy.com/https://github.com/ManlyMarco/RuntimeUnityEditor/releases/download/v6.3.2.2/RuntimeUnityEditor.Bepin6.IL2CPP_v6.3.2.2.zip",
        ],
    },
    "inspector_ue_mono": {
        "filename": "UnityExplorer.BepInEx5.Mono.zip",
        "sha256": "42d30d01ec01e3e9a36fa6e925849453c8f30783bc8d95322c4e25e3a3e2767a",
        "label": "UnityExplorer v4.13.6 (BepInEx 5 / Mono)",
        "urls": [
            "https://github.com/yukieiji/UnityExplorer/releases/download/v4.13.6/UnityExplorer.BepInEx5.Mono.zip",
            "https://ghfast.top/https://github.com/yukieiji/UnityExplorer/releases/download/v4.13.6/UnityExplorer.BepInEx5.Mono.zip",
            "https://gh-proxy.com/https://github.com/yukieiji/UnityExplorer/releases/download/v4.13.6/UnityExplorer.BepInEx5.Mono.zip",
        ],
    },
    "inspector_ue_il2cpp": {
        "filename": "UnityExplorer.BepInEx.Unity.IL2CPP.CoreCLR.zip",
        "sha256": "dee2c456c0120ca90a0db9d677abe710b082ad1dd5c1004e956dc545230ece95",
        "label": "UnityExplorer v4.13.6 (BepInEx 6 / IL2CPP CoreCLR)",
        "urls": [
            "https://github.com/yukieiji/UnityExplorer/releases/download/v4.13.6/UnityExplorer.BepInEx.Unity.IL2CPP.CoreCLR.zip",
            "https://ghfast.top/https://github.com/yukieiji/UnityExplorer/releases/download/v4.13.6/UnityExplorer.BepInEx.Unity.IL2CPP.CoreCLR.zip",
            "https://gh-proxy.com/https://github.com/yukieiji/UnityExplorer/releases/download/v4.13.6/UnityExplorer.BepInEx.Unity.IL2CPP.CoreCLR.zip",
        ],
    },
}

DEMOSAIC_MODES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("none", "不安装（关闭）", ()),
    ("dumb_renderer", "通用首选 (DumbRenderer)", ("DumbRendererDemosaic.dll",)),
    ("combined_mesh", "合并网格 (CombinedMesh)", ("CombinedMeshDemosaic.dll",)),
    ("dumb_and_combined", "通用 + 合并网格组合", ("DumbRendererDemosaic.dll", "CombinedMeshDemosaic.dll")),
    ("material_replace", "Live2D 防隐身 (MaterialReplace)", ("MaterialReplaceDemosaic.dll",)),
    ("shader_replace", "Shader 替换 (ShaderReplace)", ("ShaderReplaceDemosaic.dll",)),
    ("cubism_model", "Cubism 框架专用 (CubismModel)", ("CubismModelDemosaic.dll",)),
    ("dumb_type", "方法拦截兜底 (DumbType)", ("DumbTypeDemosaic.dll",)),
)

DEMOSAIC_MODE_BY_KEY: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    k: (label, dlls) for k, label, dlls in DEMOSAIC_MODES
}
DEMOSAIC_KEY_BY_LABEL: Dict[str, str] = {label: k for k, label, _ in DEMOSAIC_MODES}
IL2CPP_DEMOSAIC_DLL = "DumbRendererDemosaic_Il2Cpp_net6.dll"
ALL_DEMOSAIC_DLLS: Tuple[str, ...] = (
    "DumbRendererDemosaic.dll",
    "CombinedMeshDemosaic.dll",
    "MaterialReplaceDemosaic.dll",
    "ShaderReplaceDemosaic.dll",
    "CubismModelDemosaic.dll",
    "DumbTypeDemosaic.dll",
    IL2CPP_DEMOSAIC_DLL,
)

UNITY_INSPECTOR_MODES: Tuple[Tuple[str, str], ...] = (
    ("none", "不安装（关闭）"),
    ("runtime_unity_editor", "RuntimeUnityEditor 轻量检查器 (~710 KB)"),
    ("unity_explorer", "UnityExplorer 高级检查器 (IL2CPP强搜索 ~3.4 MB)"),
)
UNITY_INSPECTOR_LABEL_BY_KEY: Dict[str, str] = dict(UNITY_INSPECTOR_MODES)
UNITY_INSPECTOR_KEY_BY_LABEL: Dict[str, str] = {lbl: k for k, lbl in UNITY_INSPECTOR_MODES}


@dataclass
class UnityGameProfile:
    game_root: str
    data_dir: Optional[str]
    backend: str
    arch: str
    unity_version: str
    unity_major: int
    has_bepinex: bool
    has_xunity: bool
    is_full_game_dir: bool
    has_tmp: bool = True


@dataclass
class UnityInstallReport:
    profile: UnityGameProfile
    installed_bepinex: bool = False
    installed_xunity: bool = False
    tmp_font_value: str = ANCHOR_FONT_NAME
    tmp_font_bundle_copied: Optional[str] = None
    from_language: str = "en"
    created_files: List[str] = field(default_factory=list)
    backups: List[Tuple[str, str]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


# 1. 自动识别 Unity 架构、位数与引擎版本号（只读无执行）
def detect_pe_arch(pe_path: str) -> Optional[str]:
    try:
        with open(pe_path, "rb") as f:
            dos = f.read(64)
            if len(dos) < 64 or dos[:2] != b"MZ":
                return None
            pe_off = struct.unpack_from("<I", dos, 0x3C)[0]
            if pe_off <= 0 or pe_off > 1024 * 1024:
                return None
            f.seek(pe_off)
            sig_and_machine = f.read(6)
            if len(sig_and_machine) < 6 or sig_and_machine[:4] != b"PE\x00\x00":
                return None
            machine = struct.unpack_from("<H", sig_and_machine, 4)[0]
            if machine == 0x8664:
                return "x64"
            if machine == 0x014C:
                return "x86"
    except OSError:
        return None
    return None


_UNITY_VER_RE = re.compile(rb"((?:20\d{2}|60\d{2}|5)\.\d+\.\d+[a-z]\d+)")


def detect_unity_version(data_dir: Optional[str]) -> Tuple[str, int]:
    if not data_dir or not os.path.isdir(data_dir):
        return "", 0
    probes = [
        os.path.join(data_dir, "data.unity3d"),
        os.path.join(data_dir, "globalgamemanagers"),
        os.path.join(data_dir, "globalgamemanagers.assets"),
        os.path.join(data_dir, "level0"),
        os.path.join(data_dir, "resources.assets"),
    ]
    for p in probes:
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "rb") as f:
                head = f.read(4096)
            m = _UNITY_VER_RE.search(head)
            if m:
                ver_s = m.group(1).decode("ascii", errors="ignore")
                major = int(ver_s.split(".", 1)[0])
                return ver_s, major
        except OSError:
            continue
    return "", 0


def inspect_unity_game(game_dir: str) -> UnityGameProfile:
    game_root = os.path.abspath(game_dir)
    data_dir: Optional[str] = None
    try:
        for fn in sorted(os.listdir(game_root)):
            if fn.endswith("_Data") and os.path.isdir(os.path.join(game_root, fn)):
                data_dir = os.path.join(game_root, fn)
                break
    except OSError:
        pass

    has_game_assembly = os.path.isfile(os.path.join(game_root, "GameAssembly.dll"))
    has_il2cpp_data = bool(data_dir and os.path.isdir(os.path.join(data_dir, "il2cpp_data")))
    backend = "il2cpp" if (has_game_assembly or has_il2cpp_data) else "mono"

    arch: Optional[str] = None
    pe_candidates: List[str] = []
    for fixed in ("UnityPlayer.dll", "GameAssembly.dll"):
        fp = os.path.join(game_root, fixed)
        if os.path.isfile(fp):
            pe_candidates.append(fp)
    try:
        for fn in sorted(os.listdir(game_root)):
            low = fn.lower()
            if low.endswith(".exe") and not low.startswith(("unins", "unitycrashhandler")):
                pe_candidates.append(os.path.join(game_root, fn))
    except OSError:
        pass
    for pe in pe_candidates:
        arch = detect_pe_arch(pe)
        if arch:
            break
    if not arch:
        arch = "x64"

    unity_ver, unity_major = detect_unity_version(data_dir)
    has_bepinex = (
        os.path.isfile(os.path.join(game_root, "winhttp.dll"))
        and os.path.isdir(os.path.join(game_root, "BepInEx", "core"))
    )
    has_xunity = os.path.isdir(os.path.join(game_root, "BepInEx", "plugins", "XUnity.AutoTranslator"))
    is_full = bool(data_dir) or os.path.isfile(os.path.join(game_root, "UnityPlayer.dll")) or has_game_assembly

    has_tmp = True
    if backend == "mono" and data_dir:
        managed_dir = os.path.join(data_dir, "Managed")
        if os.path.isdir(managed_dir):
            try:
                has_tmp = any(
                    "textmeshpro" in fn.lower() or fn.lower().startswith("tmpro")
                    for fn in os.listdir(managed_dir)
                )
            except OSError:
                has_tmp = True

    return UnityGameProfile(
        game_root=game_root,
        data_dir=data_dir,
        backend=backend,
        arch=arch,
        unity_version=unity_ver,
        unity_major=unity_major,
        has_bepinex=has_bepinex,
        has_xunity=has_xunity,
        is_full_game_dir=is_full,
        has_tmp=has_tmp,
    )


# 2. SHA-256 强校验下载与本地缓存（严格落在 20_env/unity_runtime）
def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def ensure_runtime_zip(
    package_key: str,
    cache_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    if package_key not in UNITY_RUNTIME_CATALOG:
        raise ValueError(f"未知的 Unity 运行包标识: {package_key}")

    meta = UNITY_RUNTIME_CATALOG[package_key]
    filename = str(meta["filename"])
    expected_sha = str(meta["sha256"]).lower()
    label = str(meta["label"])
    urls = list(meta["urls"])  # type: ignore[arg-type]

    cdir = os.path.abspath(cache_dir or UNITY_RUNTIME_CACHE_DIR)
    os.makedirs(cdir, exist_ok=True)
    dest = os.path.join(cdir, filename)

    if os.path.isfile(dest):
        if _sha256_file(dest) == expected_sha:
            if log_cb:
                log_cb(f"[Unity运行库] 复用本地已校验缓存: {label}")
            if progress_cb:
                progress_cb(1.0, f"复用本地缓存: {label}")
            return dest
        try:
            os.remove(dest)
        except OSError:
            pass

    try:
        from .turbo_dl import download_with_33turbo

        if download_with_33turbo(
            urls,
            dest,
            expected_sha256=expected_sha,
            threads=16,
            log_cb=log_cb,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        ):
            return dest
    except Exception as e:
        if cancel_event and cancel_event.is_set():
            raise
        if log_cb:
            log_cb(f"[Unity运行库] 33Turbo 回退内置通道 ({e})")

    part = dest + ".part"
    last_err = ""
    headers = {"User-Agent": "LocalGameTranslator/1.7"}
    for url in urls:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户取消下载")
        if log_cb:
            log_cb(f"[Unity运行库] 正在下载 {label}: {url}")
        try:
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0, read=120.0)) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    with open(part, "wb") as wf:
                        for chunk in resp.iter_bytes(chunk_size=256 * 1024):
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("用户取消下载")
                            if chunk:
                                wf.write(chunk)
                                done += len(chunk)
                                if progress_cb and total > 0:
                                    progress_cb(
                                        min(0.98, done / total),
                                        f"下载 {filename} {done/1048576:.1f}/{total/1048576:.1f} MB",
                                    )
            actual_sha = _sha256_file(part)
            if actual_sha != expected_sha:
                try:
                    os.remove(part)
                except OSError:
                    pass
                last_err = f"SHA-256 校验不匹配（期望 {expected_sha[:12]}...，实际 {actual_sha[:12]}...）"
                if log_cb:
                    log_cb(f"[安全拦截] {filename} {last_err}，已删除并尝试下一源")
                continue
            os.replace(part, dest)
            if progress_cb:
                progress_cb(1.0, f"{label} 下载校验通过")
            if log_cb:
                log_cb(f"[Unity运行库] 下载并 SHA-256 校验通过: {label}")
            return dest
        except Exception as e:
            last_err = str(e)
            if os.path.isfile(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            if cancel_event and cancel_event.is_set():
                raise
            if log_cb:
                log_cb(f"[Unity运行库] 源下载失败 ({e})，切换下一源...")

    raise RuntimeError(
        f"下载 {label} 失败（最后错误: {last_err}）。\n"
        f"也可手动下载 {filename} 放入 {cdir} 后重新点击「安装中文补丁」。"
    )


def _copy_zip_entry_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    target_abs: str,
    total_written: int,
    max_total_bytes: int,
) -> int:
    try:
        with zf.open(info, "r") as src, open(target_abs, "wb") as dst:
            while True:
                buf = src.read(1024 * 1024)
                if not buf:
                    break
                total_written += len(buf)
                if total_written > max_total_bytes:
                    raise RuntimeError("ZIP 解压总大小超过安全上限")
                dst.write(buf)
    except RuntimeError:
        try:
            os.remove(target_abs)
        except OSError:
            pass
        raise
    return total_written


def safe_extract_zip_tracked(
    zip_path: str,
    dest_dir: str,
    overwrite_existing: bool = False,
    *,
    max_entries: int = 10000,
    max_total_bytes: int = 512 * 1024 * 1024,
) -> List[str]:
    dest_real = os.path.realpath(dest_dir)
    os.makedirs(dest_real, exist_ok=True)
    created: List[str] = []
    total_written = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise RuntimeError(f"ZIP 条目数量超过安全上限（{len(infos)} > {max_entries}）")
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
                raise RuntimeError(f"ZIP 路径非法（绝对路径）: {info.filename}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise RuntimeError(f"ZIP 包含符号链接条目（已拒绝）: {info.filename}")
            norm_rel = os.path.normpath(raw_name)
            if norm_rel in (".", "..") or norm_rel.startswith(".." + os.sep):
                raise RuntimeError(f"ZIP 路径穿越风险: {info.filename}")

            target_abs = os.path.realpath(os.path.join(dest_real, norm_rel))
            try:
                within = os.path.commonpath([dest_real, target_abs]) == dest_real
            except ValueError:
                within = False
            if not within:
                raise RuntimeError(f"ZIP 路径穿越目标目录: {info.filename}")

            if info.is_dir():
                os.makedirs(target_abs, exist_ok=True)
                continue

            os.makedirs(os.path.dirname(target_abs), exist_ok=True)
            existed = os.path.exists(target_abs)
            if existed and not overwrite_existing:
                continue

            total_written = _copy_zip_entry_bounded(zf, info, target_abs, total_written, max_total_bytes)
            if not existed:
                created.append(os.path.relpath(target_abs, dest_real))

    return created


# 3. 黑体字体锚定 + TMP 黑体资源包匹配 + 纯离线 AutoTranslatorConfig.ini
def _is_tmp_bundle_file(path: str) -> bool:
    low = path.lower()
    if low.endswith((".ttf", ".otf", ".ttc", ".txt", ".json", ".md", ".ini", ".zip", ".7z")):
        return False
    try:
        with open(path, "rb") as f:
            sig = f.read(16)
        return sig.startswith((b"UnityFS\x00", b"UnityWeb\x00", b"UnityRaw\x00"))
    except OSError:
        return False


def find_matching_tmp_heiti_bundle(
    unity_major: int,
    fonts_dir: Optional[str] = None,
) -> Optional[str]:
    base = os.path.abspath(fonts_dir or CUSTOM_FONT_DIR)
    search_dirs = [os.path.join(base, "tmp_heiti"), base]
    candidates: List[Tuple[int, str]] = []

    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for fn in sorted(os.listdir(d)):
                full = os.path.join(d, fn)
                if not os.path.isfile(full) or not _is_tmp_bundle_file(full):
                    continue
                low = fn.lower()
                ver_tags = re.findall(r"(?:u)?(20\d{2}|60\d{2})", low)
                if ver_tags and unity_major > 0:
                    if str(unity_major) not in ver_tags:
                        continue
                score = 0
                if ver_tags and unity_major > 0 and str(unity_major) in ver_tags:
                    score += 100
                if any(k in low for k in ("simhei", "heiti", "notosanssc", "sourcehansans")):
                    score += 50
                elif "arialuni" in low or "sdf" in low:
                    score += 20
                candidates.append((score, full))
        except OSError:
            continue

    if not candidates:
        return None
    candidates.sort(key=lambda x: (-x[0], x[1]))
    return candidates[0][1]


def guess_source_lang_for_xunity(keys: Iterable[str]) -> str:
    ja = ko = ru = total = 0
    for k in keys:
        if not isinstance(k, str):
            continue
        total += 1
        if re.search(r"[\u3040-\u30ff]", k):
            ja += 1
        elif re.search(r"[\uac00-\ud7af]", k):
            ko += 1
        elif re.search(r"[\u0400-\u04ff]", k):
            ru += 1
        if total >= 400:
            break
    if total == 0:
        return "en"
    if ja > 0 and ja / total >= 0.12:
        return "ja"
    if ko > 0 and ko / total >= 0.12:
        return "ko"
    if ru > 0 and ru / total >= 0.12:
        return "ru"
    return "en"


def build_offline_xunity_ini(
    from_lang: str = "en",
    override_font: str = ANCHOR_FONT_NAME,
    tmp_fallback_font: str = ANCHOR_FONT_NAME,
    enable_tmp: bool = True,
    enable_ui_resizing: bool = True,
) -> str:
    tmp_flag = "True" if enable_tmp else "False"
    tmp_font_line = tmp_fallback_font if enable_tmp else ""
    resize_flag = "True" if enable_ui_resizing else "False"
    return (
        "[Service]\n"
        "Endpoint=\n"
        "FallbackEndpoint=\n\n"
        "[General]\n"
        "Language=zh\n"
        f"FromLanguage={from_lang}\n\n"
        "[Files]\n"
        "Directory=Translation\\{Lang}\\Text\n"
        "OutputFile=Translation\\{Lang}\\Text\\_AutoGeneratedTranslations.txt\n"
        "SubstitutionFile=Translation\\{Lang}\\Text\\_Substitutions.txt\n"
        "PreprocessorsFile=Translation\\{Lang}\\Text\\_Preprocessors.txt\n"
        "PostprocessorsFile=Translation\\{Lang}\\Text\\_Postprocessors.txt\n\n"
        "[TextFrameworks]\n"
        "EnableUGUI=True\n"
        "EnableNGUI=True\n"
        f"EnableTextMeshPro={tmp_flag}\n"
        "EnableTextMesh=True\n"
        "EnableIMGUI=True\n"
        "EnableFairyGUI=True\n"
        "EnableUIElements=True\n\n"
        "[Behaviour]\n"
        "MaxCharactersPerTranslation=2500\n"
        "IgnoreWhitespaceInDialogue=True\n"
        "IgnoreWhitespaceInNGUI=True\n"
        "EnableBatching=False\n"
        "UseStaticTranslations=True\n"
        f"OverrideFont={override_font}\n"
        "OverrideFontTextMeshPro=\n"
        f"FallbackFontTextMeshPro={tmp_font_line}\n"
        f"EnableUIResizing={resize_flag}\n"
        "ForceUIResizing=False\n"
        "TextGetterCompatibilityMode=True\n"
        "EnableTranslationScoping=True\n"
        "ReloadTranslationsOnFileChange=False\n"
        "MaxTextParserRecursion=40\n"
        "CacheRegexLookups=True\n"
        "CacheRegexPatternResults=True\n"
    )


def merge_xunity_ini_text(
    existing_text: str,
    updates: Dict[str, Dict[str, str]],
) -> str:
    lines = existing_text.splitlines()
    out: List[str] = []
    cur_sec: Optional[str] = None
    seen_in_sec: Dict[str, set[str]] = {sec: set() for sec in updates}

    def _flush_missing(sec: Optional[str]):
        if not sec or sec not in updates:
            return
        for k, v in updates[sec].items():
            if k.lower() not in seen_in_sec[sec]:
                out.append(f"{k}={v}")
                seen_in_sec[sec].add(k.lower())

    sec_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    kv_re = re.compile(r"^\s*([^=;#\s][^=]*?)\s*=(.*)$")

    for line in lines:
        sm = sec_re.match(line)
        if sm:
            _flush_missing(cur_sec)
            cur_sec = sm.group(1).strip()
            out.append(line)
            continue
        if cur_sec and cur_sec in updates:
            km = kv_re.match(line)
            if km:
                key_raw = km.group(1).strip()
                matched_key = next((uk for uk in updates[cur_sec] if uk.lower() == key_raw.lower()), None)
                if matched_key is not None:
                    out.append(f"{matched_key}={updates[cur_sec][matched_key]}")
                    seen_in_sec[cur_sec].add(matched_key.lower())
                    continue
        out.append(line)

    _flush_missing(cur_sec)

    existing_secs = {m.group(1).strip().lower() for l in lines for m in [sec_re.match(l)] if m}
    for sec, kv_map in updates.items():
        if sec.lower() not in existing_secs:
            if out and out[-1].strip():
                out.append("")
            out.append(f"[{sec}]")
            for k, v in kv_map.items():
                out.append(f"{k}={v}")

    return "\n".join(out) + "\n"


# 4. 一键无损部署 BepInEx + XUnity.AutoTranslator + 黑体配置
def install_unity_runtime_and_config(
    game_dir: str,
    source_keys: Iterable[str],
    install_runtime: bool = True,
    cache_dir: Optional[str] = None,
    fonts_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> UnityInstallReport:
    profile = inspect_unity_game(game_dir)
    from_lang = guess_source_lang_for_xunity(source_keys)
    report = UnityInstallReport(profile=profile, from_language=from_lang)

    def emit(m: str):
        if log_cb:
            log_cb(m)

    ver_desc = f"Unity {profile.unity_version}" if profile.unity_version else "Unity"
    emit(
        f"[Unity探测] {ver_desc} | 架构={profile.backend.upper()} | 位数={profile.arch} | "
        f"BepInEx={'已存在' if profile.has_bepinex else '未安装'} | "
        f"XUnity={'已存在' if profile.has_xunity else '未安装'}"
    )

    if install_runtime and profile.is_full_game_dir:
        bep_key = f"bepinex_{profile.backend}_{profile.arch}"
        xun_key = f"xunity_{profile.backend}"

        if not profile.has_bepinex:
            bep_zip = ensure_runtime_zip(
                bep_key, cache_dir=cache_dir, log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event
            )
            new_bep = safe_extract_zip_tracked(bep_zip, profile.game_root, overwrite_existing=False)
            report.created_files.extend(new_bep)
            report.installed_bepinex = True
            if profile.backend == "il2cpp":
                report.notes.append("IL2CPP 游戏首次启动需 10~30 秒生成代理程序集，请耐心等待画面加载")
        else:
            report.notes.append("检测到原有 BepInEx，已完整保留未覆盖")

        if not profile.has_xunity:
            xun_zip = ensure_runtime_zip(
                xun_key, cache_dir=cache_dir, log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event
            )
            new_xun = safe_extract_zip_tracked(xun_zip, profile.game_root, overwrite_existing=False)
            report.created_files.extend(new_xun)
            report.installed_xunity = True
        else:
            report.notes.append("检测到原有 XUnity.AutoTranslator，已保留插件本体")

    is_legacy_unity = 0 < profile.unity_major <= 2018
    enable_tmp = bool(profile.has_tmp)
    enable_ui_resizing = not is_legacy_unity

    tmp_font_value = ANCHOR_FONT_NAME
    if enable_tmp:
        matched_bundle = find_matching_tmp_heiti_bundle(profile.unity_major, fonts_dir=fonts_dir)
        if matched_bundle and profile.is_full_game_dir:
            bname = os.path.basename(matched_bundle)
            dst_bundle = os.path.join(profile.game_root, bname)
            existed = os.path.exists(dst_bundle)
            if not existed:
                shutil.copy2(matched_bundle, dst_bundle)
                report.created_files.append(bname)
            tmp_font_value = bname
            report.tmp_font_bundle_copied = bname
            emit(f"[Unity字体] 已匹配黑体 TMP 资源包: {bname}（UGUI 同步锚定 {ANCHOR_FONT_NAME}）")
        else:
            emit(f"[Unity字体] UGUI 与 TextMeshPro 均已锚定系统黑体 ({ANCHOR_FONT_NAME})")
    else:
        emit(f"[Unity字体] 检测到无 TextMeshPro（经典 UGUI），已锚定系统黑体 ({ANCHOR_FONT_NAME}) 并关闭 TMP 钩子")
    report.tmp_font_value = tmp_font_value

    cfg_dir = os.path.join(profile.game_root, "BepInEx", "config")
    os.makedirs(cfg_dir, exist_ok=True)
    cfg_path = os.path.join(cfg_dir, "AutoTranslatorConfig.ini")
    rel_cfg = os.path.relpath(cfg_path, profile.game_root)

    if os.path.isfile(cfg_path):
        bak_path = cfg_path + ".zh_bak"
        if not os.path.isfile(bak_path):
            shutil.copy2(cfg_path, bak_path)
            report.backups.append((os.path.relpath(bak_path, profile.game_root), rel_cfg))
        with open(cfg_path, "r", encoding="utf-8-sig", errors="replace") as rf:
            old_ini = rf.read()
        merged = merge_xunity_ini_text(
            old_ini,
            {
                "Service": {"Endpoint": "", "FallbackEndpoint": ""},
                "General": {"Language": "zh", "FromLanguage": from_lang},
                "TextFrameworks": {
                    "EnableUGUI": "True",
                    "EnableNGUI": "True",
                    "EnableTextMeshPro": "True" if enable_tmp else "False",
                    "EnableTextMesh": "True",
                    "EnableIMGUI": "True",
                    "EnableFairyGUI": "True",
                    "EnableUIElements": "True",
                },
                "Behaviour": {
                    "OverrideFont": ANCHOR_FONT_NAME,
                    "FallbackFontTextMeshPro": tmp_font_value if enable_tmp else "",
                    "UseStaticTranslations": "True",
                    "EnableUIResizing": "True" if enable_ui_resizing else "False",
                    "ForceUIResizing": "False",
                    "TextGetterCompatibilityMode": "True",
                    "ReloadTranslationsOnFileChange": "False",
                    "MaxTextParserRecursion": "40",
                    "CacheRegexLookups": "True",
                    "CacheRegexPatternResults": "True",
                },
            },
        )
        with open(cfg_path, "w", encoding="utf-8") as wf:
            wf.write(merged)
    else:
        with open(cfg_path, "w", encoding="utf-8") as wf:
            wf.write(
                build_offline_xunity_ini(
                    from_lang=from_lang,
                    override_font=ANCHOR_FONT_NAME,
                    tmp_fallback_font=tmp_font_value,
                    enable_tmp=enable_tmp,
                    enable_ui_resizing=enable_ui_resizing,
                )
            )
        report.created_files.append(rel_cfg)

    if is_legacy_unity and profile.backend == "mono" and profile.is_full_game_dir:
        bep_cfg_path = os.path.join(cfg_dir, "BepInEx.cfg")
        rel_bep_cfg = os.path.relpath(bep_cfg_path, profile.game_root)
        if os.path.isfile(bep_cfg_path):
            bep_bak = bep_cfg_path + ".zh_bak"
            if not os.path.isfile(bep_bak):
                shutil.copy2(bep_cfg_path, bep_bak)
                report.backups.append((os.path.relpath(bep_bak, profile.game_root), rel_bep_cfg))
            with open(bep_cfg_path, "r", encoding="utf-8-sig", errors="replace") as rf:
                old_bep = rf.read()
            merged_bep = merge_xunity_ini_text(old_bep, {"Chainloader": {"HideManagerGameObject": "true"}})
            with open(bep_cfg_path, "w", encoding="utf-8") as wf:
                wf.write(merged_bep)
        else:
            with open(bep_cfg_path, "w", encoding="utf-8") as wf:
                wf.write("[Chainloader]\nHideManagerGameObject = true\n")
            report.created_files.append(rel_bep_cfg)

    return report


# 5. 可选 Unity 实时渲染去码插件（按需拉取、单选热切换、清单追踪无损卸载）
def detect_installed_demosaic_dlls(game_dir: str) -> List[str]:
    plugins_dir = os.path.join(os.path.abspath(game_dir), "BepInEx", "plugins")
    if not os.path.isdir(plugins_dir):
        return []
    found: List[str] = []
    for dll in ALL_DEMOSAIC_DLLS:
        if os.path.isfile(os.path.join(plugins_dir, dll)):
            found.append(dll)
    return found


def apply_unity_demosaic_plugin(
    game_dir: str,
    mode: str = "none",
    ensure_bepinex: bool = True,
    cache_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[List[str], List[str], List[str], List[str]]:
    if mode not in DEMOSAIC_MODE_BY_KEY:
        raise ValueError(f"不支持的 Unity 去码模式: {mode}")

    profile = inspect_unity_game(game_dir)
    game_root = profile.game_root
    plugins_dir = os.path.join(game_root, "BepInEx", "plugins")

    created_rel: List[str] = []
    removed_rel: List[str] = []
    installed_dlls: List[str] = []
    notes: List[str] = []

    def emit(m: str):
        if log_cb:
            log_cb(m)

    if os.path.isdir(plugins_dir):
        for dll in ALL_DEMOSAIC_DLLS:
            old_p = os.path.join(plugins_dir, dll)
            if os.path.isfile(old_p):
                os.remove(old_p)
                removed_rel.append(os.path.relpath(old_p, game_root))

    if mode == "none":
        if removed_rel:
            emit(f"[Unity去码] 已移除原有去码插件: {', '.join(os.path.basename(x) for x in removed_rel)}")
        else:
            emit("[Unity去码] 当前未安装去码插件，无需清理。")
        return installed_dlls, created_rel, removed_rel, notes

    if ensure_bepinex and profile.is_full_game_dir and not profile.has_bepinex:
        bep_key = f"bepinex_{profile.backend}_{profile.arch}"
        bep_zip = ensure_runtime_zip(
            bep_key, cache_dir=cache_dir, log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event
        )
        new_bep = safe_extract_zip_tracked(bep_zip, game_root, overwrite_existing=False)
        created_rel.extend(new_bep)
        notes.append(f"已自动补齐 BepInEx ({profile.backend.upper()}/{profile.arch})")

    os.makedirs(plugins_dir, exist_ok=True)
    if profile.backend == "il2cpp":
        pkg_key = "demosaic_il2cpp"
        want_dlls = (IL2CPP_DEMOSAIC_DLL,)
        if mode != "dumb_renderer":
            notes.append(f"IL2CPP 上游目前仅提供 {IL2CPP_DEMOSAIC_DLL} 单模式，已自动适配安装")
    else:
        pkg_key = "demosaic_mono"
        want_dlls = DEMOSAIC_MODE_BY_KEY[mode][1]

    dm_zip = ensure_runtime_zip(
        pkg_key, cache_dir=cache_dir, log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event
    )
    want_set = set(want_dlls)
    total_written = 0
    max_total_bytes = 512 * 1024 * 1024
    max_entries = 10000
    plugins_real = os.path.realpath(plugins_dir)
    with zipfile.ZipFile(dm_zip, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise RuntimeError(f"ZIP 条目数量超过安全上限（{len(infos)} > {max_entries}）")
        for info in infos:
            if info.is_dir():
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                raise RuntimeError(f"ZIP 包含符号链接条目（已拒绝）: {info.filename}")
            bname = os.path.basename(info.filename.replace("\\", "/"))
            if bname not in want_set:
                continue
            dst = os.path.realpath(os.path.join(plugins_real, bname))
            try:
                within = os.path.commonpath([plugins_real, dst]) == plugins_real
            except ValueError:
                within = False
            if not within:
                raise RuntimeError(f"ZIP 路径穿越目标目录: {info.filename}")
            total_written = _copy_zip_entry_bounded(zf, info, dst, total_written, max_total_bytes)
            installed_dlls.append(bname)
            created_rel.append(os.path.relpath(dst, game_root))

    if not installed_dlls:
        raise RuntimeError(f"在 {os.path.basename(dm_zip)} 中未找到目标去码插件: {', '.join(want_dlls)}")

    emit(f"[Unity去码] 已部署 ({profile.backend.upper()}): {', '.join(installed_dlls)}")
    notes.append("仅对实时渲染马赛克层有效（写死在 2D 原图的马赛克无效）；若画面异常请切换其他模式或选「不安装」移除")
    return installed_dlls, created_rel, removed_rel, notes


# 6. 可选 Unity 通用对象/字段检查器桥接（RuntimeUnityEditor / UnityExplorer）
def detect_installed_unity_inspector(game_dir: str) -> str:
    plugins_dir = os.path.join(os.path.abspath(game_dir), "BepInEx", "plugins")
    if not os.path.isdir(plugins_dir):
        return "none"
    for _root, dir_names, file_names in os.walk(plugins_dir):
        for nm in list(dir_names) + list(file_names):
            low = nm.lower()
            if "unityexplorer" in low:
                return "unity_explorer"
            if "runtimeunityeditor" in low:
                return "runtime_unity_editor"
    return "none"


def _safe_extract_inspector_zip(
    zip_path: str,
    game_root: str,
    *,
    max_entries: int = 10000,
    max_total_bytes: int = 512 * 1024 * 1024,
) -> List[str]:
    created: List[str] = []
    game_real = os.path.realpath(game_root)
    total_written = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise RuntimeError(f"ZIP 条目数量超过安全上限（{len(infos)} > {max_entries}）")
        file_infos = []
        norm_names = []
        for info in infos:
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
                raise RuntimeError(f"ZIP 路径非法（绝对路径）: {info.filename}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise RuntimeError(f"ZIP 包含符号链接条目（已拒绝）: {info.filename}")
            file_infos.append(info)
            norm_names.append(raw_name.lstrip("/"))
        if any(n.lower().startswith("bepinex/") for n in norm_names):
            target_base = game_root
        elif any(n.lower().startswith("plugins/") for n in norm_names):
            target_base = os.path.join(game_root, "BepInEx")
        else:
            target_base = os.path.join(game_root, "BepInEx", "plugins", "LGT_UnityInspector")

        target_real = os.path.realpath(target_base)
        for info, rel in zip(file_infos, norm_names):
            parts = [p for p in rel.split("/") if p]
            if not parts or ".." in parts:
                raise RuntimeError(f"ZIP 路径穿越风险: {info.filename}")
            dst_abs = os.path.realpath(os.path.join(target_base, *parts))
            try:
                in_target = os.path.commonpath([target_real, dst_abs]) == target_real
                in_game = os.path.commonpath([game_real, dst_abs]) == game_real
            except ValueError:
                in_target = in_game = False
            if not in_target or not in_game:
                raise RuntimeError(f"ZIP 路径穿越目标目录: {info.filename}")
            os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
            existed = os.path.exists(dst_abs)
            total_written = _copy_zip_entry_bounded(zf, info, dst_abs, total_written, max_total_bytes)
            if not existed:
                created.append(os.path.relpath(dst_abs, game_root))
    return created


def apply_unity_inspector_plugin(
    game_dir: str,
    mode: str = "none",
    ensure_bepinex: bool = True,
    previous_files: Optional[Iterable[str]] = None,
    cache_dir: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[str, List[str], List[str], List[str]]:
    if mode not in UNITY_INSPECTOR_LABEL_BY_KEY:
        raise ValueError(f"不支持的 Unity 检查器模式: {mode}")

    profile = inspect_unity_game(game_dir)
    game_root = profile.game_root
    game_real = os.path.realpath(game_root)
    plugins_dir = os.path.join(game_root, "BepInEx", "plugins")

    created_rel: List[str] = []
    removed_rel: List[str] = []
    notes: List[str] = []

    def emit(m: str):
        if log_cb:
            log_cb(m)

    if previous_files:
        for rel in previous_files:
            full = os.path.realpath(os.path.join(game_root, str(rel)))
            if os.path.commonpath([game_real, full]) != game_real:
                continue
            if os.path.isfile(full):
                try:
                    os.remove(full)
                    removed_rel.append(os.path.relpath(full, game_root))
                except OSError:
                    pass
    if os.path.isdir(plugins_dir):
        for entry in list(os.listdir(plugins_dir)):
            low = entry.lower()
            if not (
                low.startswith("runtimeunityeditor")
                or low.startswith("sinai-dev-unityexplorer")
                or low.startswith("unityexplorer")
                or low == "lgt_unityinspector"
            ):
                continue
            full = os.path.join(plugins_dir, entry)
            if os.path.isdir(full):
                for r, _ds, fs in os.walk(full):
                    for fn in fs:
                        removed_rel.append(os.path.relpath(os.path.join(r, fn), game_root))
                shutil.rmtree(full, ignore_errors=True)
            elif os.path.isfile(full):
                try:
                    os.remove(full)
                    removed_rel.append(os.path.relpath(full, game_root))
                except OSError:
                    pass

    removed_rel = list(dict.fromkeys(removed_rel))
    if mode == "none":
        if removed_rel:
            emit(f"[Unity检查器] 已移除原有检查器（清理 {len(removed_rel)} 个文件）")
        else:
            emit("[Unity检查器] 当前未安装检查器，无需清理。")
        return "", created_rel, removed_rel, notes

    if ensure_bepinex and profile.is_full_game_dir and not profile.has_bepinex:
        bep_key = f"bepinex_{profile.backend}_{profile.arch}"
        bep_zip = ensure_runtime_zip(
            bep_key, cache_dir=cache_dir, log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event
        )
        new_bep = safe_extract_zip_tracked(bep_zip, game_root, overwrite_existing=False)
        created_rel.extend(new_bep)
        notes.append(f"已自动补齐 BepInEx ({profile.backend.upper()}/{profile.arch})")

    os.makedirs(plugins_dir, exist_ok=True)
    if mode == "runtime_unity_editor":
        pkg_key = "inspector_rue_il2cpp" if profile.backend == "il2cpp" else "inspector_rue_mono"
        hotkey_tip = "游戏内按 F12 呼出 RuntimeUnityEditor"
    else:
        pkg_key = "inspector_ue_il2cpp" if profile.backend == "il2cpp" else "inspector_ue_mono"
        hotkey_tip = "游戏内按 F7 呼出 UnityExplorer"

    ins_zip = ensure_runtime_zip(
        pkg_key, cache_dir=cache_dir, log_cb=log_cb, progress_cb=progress_cb, cancel_event=cancel_event
    )
    ins_files = _safe_extract_inspector_zip(ins_zip, game_root)
    created_rel.extend(ins_files)
    installed_label = str(UNITY_RUNTIME_CATALOG[pkg_key]["label"])

    emit(f"[Unity检查器] 已部署 {installed_label}（{len(ins_files)} 个文件）")
    notes.append(f"{hotkey_tip}（GPL-3.0 外部按需桥接；为通用对象/字段检查器，需按类名或字段名定位数值）")
    return installed_label, created_rel, removed_rel, notes

