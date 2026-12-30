# -*- coding: utf-8 -*-
"""Unreal Engine 4/5 资产直读（Phase 3A: FText -> .locres/.locmeta；Phase 3B: DialogueWave 精准补丁）。"""
from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .ue_locres import (
    LOCRES_COMPACT,
    LocresDocument,
    LocresEntry,
    LocresNamespace,
    build_locres,
    pack_fstring,
    read_fstring,
)

PACKAGE_FILE_TAG = 0x9E2A83C1
_PACKAGE_TAG_LE = struct.pack("<I", PACKAGE_FILE_TAG)
LOCMETA_MAGIC = bytes.fromhex("4FEE4CA1684855836C4C46BD70DA507C")

_CRC32_TABLE: List[int] = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = ((_c >> 1) ^ 0xEDB88320) if (_c & 1) else (_c >> 1)
    _CRC32_TABLE.append(_c)

_FTEXT_GUID_KEY_RE = re.compile(rb"\x21\x00\x00\x00([0-9A-F]{32})\x00")
_PURE_NUM_VER_RE = re.compile(r"v?\d+(?:[._\-]\d+)*", re.I)
_SINGLE_IDENT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_CAMEL_RE = re.compile(r"[a-z][A-Z]")
_HAS_LETTER_RE = re.compile(r"[A-Za-z\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]")
_CTRL_BAD_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_CULTURE_STAGE_RE = re.compile(r"^\+?CulturesToStage\s*=\s*([A-Za-z0-9_\-]+)", re.M | re.I)
_SKIP_ASSET_DIRS = (
    "/textures/",
    "/texture/",
    "/materials/",
    "/meshes/",
    "/animations/",
    "/skeleton/",
    "/particles/",
    "/sfx/",
)


def ue_str_crc32(text: str) -> int:
    """UE4/5 FCrc::StrCrc32：逐 UTF-16LE 码元按 4 字节零扩展计算 CRC32。"""
    crc = 0xFFFFFFFF
    raw = text.encode("utf-16-le")
    tbl = _CRC32_TABLE
    for i in range(0, len(raw), 2):
        ch_lo = raw[i]
        ch_hi = raw[i + 1]
        crc = (crc >> 8) ^ tbl[(crc ^ ch_lo) & 0xFF]
        crc = (crc >> 8) ^ tbl[(crc ^ ch_hi) & 0xFF]
        crc = (crc >> 8) ^ tbl[crc & 0xFF]
        crc = (crc >> 8) ^ tbl[crc & 0xFF]
    return (~crc) & 0xFFFFFFFF


def build_locmeta(native_culture: str = "en", target_name: str = "Game") -> bytes:
    """生成标准 UE4/5 .locmeta v0 元数据文件。"""
    cult = (native_culture or "en").strip()
    name = (target_name or "Game").strip()
    return LOCMETA_MAGIC + b"\x00" + pack_fstring(cult) + pack_fstring(f"{cult}/{name}.locres")


def normalize_pak_virtual_path(mount_point: str, entry_path: str) -> str:
    """将不同分卷的 mount_point（如 ../../../Proj/Content/）统一为相对游戏根目录的虚拟路径。"""
    mp = (mount_point or "").replace("\\", "/")
    while mp.startswith("../"):
        mp = mp[3:]
    mp = mp.strip("/")
    ep = (entry_path or "").replace("\\", "/").lstrip("/")
    if not mp:
        return ep
    if ep.lower().startswith(mp.lower() + "/"):
        return ep
    return f"{mp}/{ep}"


@dataclass
class UAssetHeader:
    fv4: int
    tot_hdr: int
    names: List[str]
    name_off: int
    exp_cnt: int
    exp_off: int
    after_imp: int


@dataclass
class UAssetFTextHit:
    namespace: str
    key: str
    source: str
    asset_path: str = ""


@dataclass
class DialogueWaveEntry:
    pak_path: str
    uasset_entry_path: str
    uexp_entry_path: str
    virtual_uasset_path: str
    virtual_uexp_path: str
    spoken_text: str


def parse_uasset_header(buf: bytes) -> Optional[UAssetHeader]:
    """解析 cooked UE4/5 .uasset/.umap 的 FPackageFileSummary 与 NameMap。"""
    try:
        if len(buf) < 64 or struct.unpack_from("<I", buf, 0)[0] != PACKAGE_FILE_TAG:
            return None
        legacy_ver = struct.unpack_from("<i", buf, 4)[0]
        pos = 8
        if legacy_ver != -4:
            pos += 4
        if pos + 8 > len(buf):
            return None
        fv4, _fvl = struct.unpack_from("<ii", buf, pos)
        pos += 8
        if legacy_ver <= -2:
            if pos + 4 > len(buf):
                return None
            n_custom = struct.unpack_from("<i", buf, pos)[0]
            if n_custom < 0 or n_custom > 4096:
                return None
            pos += 4 + n_custom * 20
        if pos + 4 > len(buf):
            return None
        tot_hdr = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
        _folder_name, pos = read_fstring(buf, pos)
        if pos + 12 > len(buf):
            return None
        pos += 4  # PackageFlags
        name_cnt, name_off = struct.unpack_from("<ii", buf, pos)
        pos += 8
        if legacy_ver <= -6 or fv4 == 0 or fv4 >= 459:
            pos += 8  # GatherableTextDataCount/Offset
        if pos + 16 > len(buf):
            return None
        exp_cnt, exp_off, _imp_cnt, _imp_off = struct.unpack_from("<iiii", buf, pos)
        pos += 16
        after_imp = pos

        if name_cnt <= 0 or name_cnt > 200_000 or name_off < pos or name_off >= len(buf):
            return None
        has_hash = fv4 == 0 or fv4 >= 504
        names: List[str] = []
        np = name_off
        for _ in range(name_cnt):
            s_val, np = read_fstring(buf, np)
            if has_hash:
                if np + 4 > len(buf):
                    return None
                np += 4
            names.append(s_val)
        return UAssetHeader(
            fv4=int(fv4),
            tot_hdr=int(tot_hdr),
            names=names,
            name_off=int(name_off),
            exp_cnt=int(exp_cnt),
            exp_off=int(exp_off),
            after_imp=int(after_imp),
        )
    except Exception:
        return None


def is_translatable_ue_ftext(text: str) -> bool:
    """过滤单字符键位、版本号、占位文本与内部标识符。"""
    st = (text or "").strip()
    if len(st) <= 1 or len(st) > 4000:
        return False
    if _CTRL_BAD_RE.search(st):
        return False
    if st.startswith(("/Game/", "/Script/", "/Engine/", "http://", "https://")):
        return False
    if _PURE_NUM_VER_RE.fullmatch(st):
        return False
    low = st.lower()
    if "lorem ipsum" in low or "lrem ipsum" in low:
        return False
    if " " not in st and _SINGLE_IDENT_RE.fullmatch(st):
        if "_" in st or any(ch.isdigit() for ch in st) or _CAMEL_RE.search(st):
            return False
    return bool(_HAS_LETTER_RE.search(st))


def scan_ftext_in_uexp(uexp: bytes, asset_path: str = "") -> List[UAssetFTextHit]:
    """扫描 .uexp 中的 FText(HistoryType=Base + 32 位 GUID Key) 三元组。"""
    hits: List[UAssetFTextHit] = []
    for m in _FTEXT_GUID_KEY_RE.finditer(uexp):
        key_pos = m.start()
        key = m.group(1).decode("ascii")
        try:
            src, _ = read_fstring(uexp, m.end())
        except Exception:
            continue
        if not is_translatable_ue_ftext(src):
            continue

        ns = ""
        ns_ok = False
        if key_pos >= 5 and uexp[key_pos - 4 : key_pos] == b"\x00\x00\x00\x00" and uexp[key_pos - 5] == 0:
            ns = ""
            ns_ok = True
        else:
            for back in range(5, min(68, key_pos)):
                nlen = struct.unpack_from("<i", uexp, key_pos - back)[0]
                if nlen == back - 4 and uexp[key_pos - 1] == 0 and uexp[key_pos - back - 1] == 0:
                    try:
                        cand_ns = uexp[key_pos - back + 4 : key_pos - 1].decode("ascii")
                        if all(32 <= ord(ch) < 127 for ch in cand_ns):
                            ns = cand_ns
                            ns_ok = True
                            break
                    except UnicodeDecodeError:
                        pass
        if ns_ok:
            hits.append(UAssetFTextHit(namespace=ns, key=key, source=src, asset_path=asset_path))
    return hits


def _locate_spoken_text_tag(ua: bytes, ux: bytes) -> Optional[Tuple[UAssetHeader, int, int, int, int, str]]:
    hdr = parse_uasset_header(ua)
    if not hdr:
        return None
    name_to_idx = {n: i for i, n in enumerate(hdr.names)}
    if "DialogueWave" not in name_to_idx or "SpokenText" not in name_to_idx or "StrProperty" not in name_to_idx:
        return None
    pat = struct.pack("<QQ", name_to_idx["SpokenText"], name_to_idx["StrProperty"])
    mpos = ux.find(pat)
    if mpos == -1 or mpos + 25 > len(ux):
        return None
    prop_sz = struct.unpack_from("<q", ux, mpos + 16)[0]
    has_guid = ux[mpos + 24]
    val_off = mpos + 25 + (16 if has_guid else 0)
    if prop_sz < 0 or val_off + prop_sz > len(ux):
        return None
    try:
        txt, val_end = read_fstring(ux, val_off)
    except Exception:
        return None
    if val_end - val_off != prop_sz:
        return None
    return hdr, mpos, int(prop_sz), int(val_off), int(val_end), txt


def extract_dialogue_wave_text(ua: bytes, ux: bytes) -> Optional[str]:
    """从 DialogueWave (.uasset/.uexp) 读取 SpokenText 字符串。"""
    found = _locate_spoken_text_tag(ua, ux)
    if not found:
        return None
    txt = found[5]
    return txt if (txt and txt.strip()) else None


def patch_dialogue_wave_uasset_uexp(ua: bytes, ux: bytes, new_text: str) -> Optional[Tuple[bytes, bytes]]:
    """精准替换单导出对象 DialogueWave 的 SpokenText，并同步修正 SerialSize 与 BulkDataStartOffset。"""
    found = _locate_spoken_text_tag(ua, ux)
    if not found:
        return None
    hdr, mpos, prop_sz, val_off, val_end, _old_txt = found
    if hdr.exp_cnt != 1 or len(ux) < 4 or ux[-4:] != _PACKAGE_TAG_LE:
        return None
    if ux.find(ux[mpos : mpos + 16], mpos + 16) != -1:
        return None

    target_ss = len(ux) - 4
    target_so = len(ua)
    target_bd = len(ua) + len(ux) - 4

    ss_off: Optional[int] = None
    ss_fmt = ""
    eo = hdr.exp_off
    for delta_off in (28, 24):
        if eo + delta_off + 16 <= len(ua):
            v_ss, v_so = struct.unpack_from("<qq", ua, eo + delta_off)
            if v_ss == target_ss and v_so == target_so:
                ss_off = eo + delta_off
                ss_fmt = "<q"
                break
    if ss_off is None:
        for delta_off in (28, 24):
            if eo + delta_off + 8 <= len(ua):
                v_ss, v_so = struct.unpack_from("<ii", ua, eo + delta_off)
                if v_ss == target_ss and v_so == target_so:
                    ss_off = eo + delta_off
                    ss_fmt = "<i"
                    break
    if ss_off is None:
        return None

    bd_offs = [
        o for o in range(hdr.after_imp, max(hdr.after_imp, hdr.name_off - 7))
        if struct.unpack_from("<q", ua, o)[0] == target_bd
    ]
    if len(bd_offs) != 1:
        return None

    new_fstr = pack_fstring(new_text)
    delta = len(new_fstr) - prop_sz

    new_ux = bytearray(ux)
    struct.pack_into("<q", new_ux, mpos + 16, len(new_fstr))
    new_ux[val_off:val_end] = new_fstr

    new_ua = bytearray(ua)
    struct.pack_into(ss_fmt, new_ua, ss_off, target_ss + delta)
    struct.pack_into("<q", new_ua, bd_offs[0], target_bd + delta)
    return bytes(new_ua), bytes(new_ux)


def _lookup_translation(changed: Dict[str, str], text: str) -> Optional[str]:
    dst = changed.get(text)
    if dst is None:
        norm = text.replace("\r\n", "\n").replace("\r", "\n")
        if norm != text:
            dst = changed.get(norm)
    if isinstance(dst, str) and dst and dst != text:
        return dst
    return None


def build_synthesized_locres(
    hits: List[UAssetFTextHit],
    changed: Dict[str, str],
    locres_version: int = LOCRES_COMPACT,
) -> Tuple[Optional[bytes], int]:
    """将 FText 扫描结果与译文合成标准 .locres（保留精确 UE FCrc::StrCrc32）。"""
    seen: set[Tuple[str, str]] = set()
    ns_map: Dict[str, List[LocresEntry]] = {}
    hit_count = 0
    for hit in hits:
        pair = (hit.namespace, hit.key)
        if pair in seen:
            continue
        seen.add(pair)
        dst = _lookup_translation(changed, hit.source)
        if not dst:
            continue
        ns_map.setdefault(hit.namespace, []).append(
            LocresEntry(key=hit.key, text=dst, source_hash=ue_str_crc32(hit.source))
        )
        hit_count += 1

    if hit_count == 0:
        return None, 0
    doc = LocresDocument(
        version=locres_version,
        namespaces=[LocresNamespace(name=ns, entries=ents) for ns, ents in ns_map.items()],
    )
    return build_locres(doc), hit_count


def detect_staged_culture(pak_files: List[str]) -> str:
    """从可读 .pak 的 DefaultGame.ini 中读取 CulturesToStage 默认语种。"""
    from .ue_pak import read_pak_entry_bytes, read_pak_index

    found: List[str] = []
    for pak_fp in pak_files:
        try:
            arch = read_pak_index(pak_fp)
        except Exception:
            continue
        if arch.index_encrypted:
            continue
        for ent in arch.entries:
            low = normalize_pak_virtual_path(arch.mount_point, ent.path).lower()
            if not low.endswith("config/defaultgame.ini"):
                continue
            try:
                raw = read_pak_entry_bytes(pak_fp, arch, ent).decode("utf-8", errors="ignore")
            except Exception:
                continue
            for m in _CULTURE_STAGE_RE.finditer(raw):
                val = m.group(1).strip()
                if val and val not in found:
                    found.append(val)
    non_zh = [c for c in found if not c.lower().startswith(("zh", "cmn"))]
    if non_zh:
        return non_zh[0]
    return found[0] if found else "en"


def scan_pak_uasset_texts(
    pak_files: List[str],
) -> Tuple[List[UAssetFTextHit], List[DialogueWaveEntry], str]:
    """只读扫描未加密 .pak 中的游戏本体 .uasset/.umap/.uexp：提取 FText 与 DialogueWave。"""
    from .ue_pak import read_pak_entry_bytes, read_pak_index

    ftext_hits: List[UAssetFTextHit] = []
    dialogue_waves: List[DialogueWaveEntry] = []
    staged_culture = detect_staged_culture(pak_files)

    for pak_fp in pak_files:
        try:
            arch = read_pak_index(pak_fp)
        except Exception:
            continue
        if arch.index_encrypted:
            continue
        by_path = {e.path: e for e in arch.entries}
        for ent in arch.entries:
            if ent.encrypted:
                continue
            if ent.path.endswith(".uasset"):
                ext = ".uasset"
            elif ent.path.endswith(".umap"):
                ext = ".umap"
            else:
                continue
            virt_uasset = normalize_pak_virtual_path(arch.mount_point, ent.path)
            low = virt_uasset.lower()
            if low.startswith("engine/"):
                continue
            if any(skip in low for skip in _SKIP_ASSET_DIRS):
                continue
            uexp_path = ent.path[: -len(ext)] + ".uexp"
            uexp_ent = by_path.get(uexp_path)
            if not uexp_ent or uexp_ent.encrypted:
                continue
            try:
                ua = read_pak_entry_bytes(pak_fp, arch, ent)
            except Exception:
                continue
            hdr = parse_uasset_header(ua)
            if not hdr:
                continue
            name_set = set(hdr.names)
            if "DialogueWave" in name_set and "SpokenText" in name_set:
                try:
                    ux = read_pak_entry_bytes(pak_fp, arch, uexp_ent)
                except Exception:
                    continue
                spoken = extract_dialogue_wave_text(ua, ux)
                if spoken:
                    dialogue_waves.append(
                        DialogueWaveEntry(
                            pak_path=pak_fp,
                            uasset_entry_path=ent.path,
                            uexp_entry_path=uexp_path,
                            virtual_uasset_path=virt_uasset,
                            virtual_uexp_path=normalize_pak_virtual_path(arch.mount_point, uexp_path),
                            spoken_text=spoken,
                        )
                    )
            elif (
                "TextProperty" in name_set
                or "FText" in name_set
                or "LOCTEXT" in name_set
                or ext == ".umap"
                or "userinterface" in low
                or "widget" in low
            ):
                try:
                    ux = read_pak_entry_bytes(pak_fp, arch, uexp_ent)
                except Exception:
                    continue
                ftext_hits.extend(scan_ftext_in_uexp(ux, asset_path=virt_uasset))

    return ftext_hits, dialogue_waves, staged_culture
