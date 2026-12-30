# -*- coding: utf-8 -*-
"""Unreal Engine 4/5 .pak (v4–v11) 纯 Python 索引解析、V8B _P.pak 写入与深度预检器（MITNC-1.0）。"""
from __future__ import annotations

import hashlib
import os
import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Dict, List, Optional, Tuple, Union

from .ue_locres import pack_fstring, parse_locres, read_fstring

PAK_MAGIC = 0x5A6F12E1
_PAK_MAGIC_BYTES = struct.pack("<I", PAK_MAGIC)
_MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
_PATCH_PAK_NAME = "lgt_zh_patch_P.pak"
_LOC_CULTURE_RE = re.compile(r"(?:^|/)localization/[^/]+/([^/]+)/[^/]+\.locres$", re.I)


class PakEncryptedError(RuntimeError):
    """目标 .pak 索引或条目已启用 AES-256 加密。"""


class PakUnsupportedCompressionError(RuntimeError):
    """目标条目使用纯 Python 无法直接解压的压缩算法（如 Oodle/LZ4/Zstd）。"""


@dataclass
class PakFooter:
    version: int
    index_offset: int
    index_size: int
    index_hash: bytes
    encrypted_index: bool
    compression_methods: List[str]
    is_v8a: bool = False
    frozen_index: bool = False


@dataclass
class PakEntry:
    path: str
    offset: int
    compressed_size: int
    uncompressed_size: int
    compression: str
    compression_index: int
    sha1: bytes = b"\x00" * 20
    encrypted: bool = False
    compression_block_size: int = 0
    blocks: List[Tuple[int, int]] = field(default_factory=list)


@dataclass
class PakArchive:
    pak_path: str
    footer: PakFooter
    mount_point: str
    entries: List[PakEntry] = field(default_factory=list)
    index_encrypted: bool = False


@dataclass
class UnrealLocresRef:
    source: str  # "loose" | "pak"
    internal_path: str
    culture: str
    pak_path: Optional[str] = None
    disk_path: Optional[str] = None
    compression: str = "None"
    encrypted: bool = False
    entry_count: int = 0


@dataclass
class UnrealFontHook:
    source: str  # "loose" | "pak"
    internal_path: str
    pak_path: Optional[str] = None
    disk_path: Optional[str] = None
    compression: str = "None"
    encrypted: bool = False
    pak_entry_path: str = ""


@dataclass
class UnrealPreflightReport:
    game_dir: str
    project_subdir: str
    paks_dir: str
    support_tier: str  # T1_PURE_PYTHON | T2_NEEDS_REPAK | T2_NEEDS_AES_KEY | T3_UASSET_PATCHABLE | T3_NO_LOCRES | T4_SIGNED_OR_BLOCKED
    pak_files: List[str] = field(default_factory=list)
    pak_versions: List[int] = field(default_factory=list)
    has_iostore: bool = False
    has_sig: bool = False
    has_encrypted_index: bool = False
    compression_methods: List[str] = field(default_factory=list)
    locres_files: List[UnrealLocresRef] = field(default_factory=list)
    engine_locres_files: List[UnrealLocresRef] = field(default_factory=list)
    font_hooks: List[UnrealFontHook] = field(default_factory=list)
    uasset_ftext_count: int = 0
    dialogue_wave_count: int = 0
    staged_culture: str = "en"
    warnings: List[str] = field(default_factory=list)
    summary: str = ""


def _safe_zlib_decompress(data: bytes, max_bytes: int = _MAX_DECOMPRESSED_BYTES, wbits: int = zlib.MAX_WBITS) -> bytes:
    dec = zlib.decompressobj(wbits)
    out = dec.decompress(data, max_bytes + 1)
    if len(out) > max_bytes or dec.unconsumed_tail:
        raise ValueError("解压数据超过安全大小上限")
    tail = dec.flush()
    if len(out) + len(tail) > max_bytes:
        raise ValueError("解压数据超过安全大小上限")
    return out + tail


def _extract_culture(path: str) -> str:
    norm = path.replace("\\", "/")
    m = _LOC_CULTURE_RE.search(norm)
    return m.group(1) if m else ""


def _map_compression_name(version: int, comp_idx: int, methods: List[str]) -> str:
    if comp_idx == 0:
        return "None"
    if version >= 8:
        if 1 <= comp_idx <= len(methods) and methods[comp_idx - 1]:
            return methods[comp_idx - 1]
        return f"Unknown({comp_idx})"
    return {1: "Zlib", 2: "Gzip", 4: "Oodle"}.get(comp_idx, f"Unknown({comp_idx})")


def read_pak_footer(fp_or_path: Union[str, BinaryIO]) -> PakFooter:
    """从 .pak 文件尾部解析 FPakInfo（兼容 v4–v11，含 V8A/V8B/V9 差异）。"""
    own = isinstance(fp_or_path, (str, os.PathLike))
    f = open(fp_or_path, "rb") if own else fp_or_path
    try:
        f.seek(0, os.SEEK_END)
        file_size = f.tell()
        if file_size < 44:
            raise ValueError("文件过小，不是有效的 UE .pak")
        tail_len = min(file_size, 512)
        f.seek(file_size - tail_len)
        tail = f.read(tail_len)
    finally:
        if own:
            f.close()

    magic_pos = tail.rfind(_PAK_MAGIC_BYTES)
    if magic_pos == -1 or magic_pos + 44 > len(tail):
        raise ValueError("未在文件尾部找到 UE .pak 魔数 0x5A6F12E1")

    version, idx_off, idx_sz = struct.unpack_from("<Iqq", tail, magic_pos + 4)
    idx_hash = tail[magic_pos + 24 : magic_pos + 44]
    after = tail[magic_pos + 44 :]
    encrypted_index = bool(tail[magic_pos - 1]) if (version >= 4 and magic_pos >= 1) else False

    frozen_index = False
    is_v8a = False
    methods: List[str] = []

    rem = len(after)
    if rem == 0:
        pass
    elif rem == 128:
        is_v8a = True
        for i in range(4):
            raw_m = after[i * 32 : (i + 1) * 32].split(b"\x00", 1)[0]
            methods.append(raw_m.decode("ascii", errors="ignore"))
    elif rem == 160:
        for i in range(5):
            raw_m = after[i * 32 : (i + 1) * 32].split(b"\x00", 1)[0]
            methods.append(raw_m.decode("ascii", errors="ignore"))
    elif rem == 161:
        frozen_index = bool(after[0])
        for i in range(5):
            raw_m = after[1 + i * 32 : 1 + (i + 1) * 32].split(b"\x00", 1)[0]
            methods.append(raw_m.decode("ascii", errors="ignore"))
    elif version >= 8 and rem >= 160:
        for i in range(5):
            raw_m = after[i * 32 : (i + 1) * 32].split(b"\x00", 1)[0]
            methods.append(raw_m.decode("ascii", errors="ignore"))
    elif version == 8 and rem >= 128:
        is_v8a = True
        for i in range(4):
            raw_m = after[i * 32 : (i + 1) * 32].split(b"\x00", 1)[0]
            methods.append(raw_m.decode("ascii", errors="ignore"))

    return PakFooter(
        version=int(version),
        index_offset=int(idx_off),
        index_size=int(idx_sz),
        index_hash=idx_hash,
        encrypted_index=encrypted_index,
        compression_methods=methods,
        is_v8a=is_v8a,
        frozen_index=frozen_index,
    )


def _read_pak_entry_at(buf: bytes, pos: int, footer: PakFooter, path: str = "") -> Tuple[PakEntry, int]:
    if pos + 24 > len(buf):
        raise EOFError("FPakEntry 基础字段越界")
    offset, comp_sz, uncomp_sz = struct.unpack_from("<qqq", buf, pos)
    pos += 24
    if footer.is_v8a:
        if pos + 1 > len(buf):
            raise EOFError("FPakEntry V8A 压缩方法越界")
        comp_idx = buf[pos]
        pos += 1
    else:
        if pos + 4 > len(buf):
            raise EOFError("FPakEntry 压缩方法越界")
        comp_idx = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
    if pos + 20 > len(buf):
        raise EOFError("FPakEntry SHA-1 越界")
    sha1 = buf[pos : pos + 20]
    pos += 20

    blocks: List[Tuple[int, int]] = []
    if comp_idx != 0 and footer.version >= 3:
        if pos + 4 > len(buf):
            raise EOFError("FPakEntry 压缩块数量越界")
        n_blocks = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        if n_blocks > 1_000_000 or pos + n_blocks * 16 > len(buf):
            raise EOFError("FPakEntry 压缩块表越界")
        for _ in range(n_blocks):
            b_start, b_end = struct.unpack_from("<qq", buf, pos)
            pos += 16
            blocks.append((b_start, b_end))

    if pos + 5 > len(buf):
        raise EOFError("FPakEntry 标志字段越界")
    flags = buf[pos]
    pos += 1
    blk_sz = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    comp_name = _map_compression_name(footer.version, comp_idx, footer.compression_methods)
    return (
        PakEntry(
            path=path,
            offset=int(offset),
            compressed_size=int(comp_sz),
            uncompressed_size=int(uncomp_sz),
            compression=comp_name,
            compression_index=int(comp_idx),
            sha1=sha1,
            encrypted=bool(flags & 1),
            compression_block_size=int(blk_sz),
            blocks=blocks,
        ),
        pos,
    )


def _decode_encoded_entry(enc: bytes, off: int, footer: PakFooter, path: str) -> PakEntry:
    if off < 0 or off + 4 > len(enc):
        raise EOFError("EncodedPakEntry flags 越界")
    flags = struct.unpack_from("<I", enc, off)[0]
    pos = off + 4
    off_32 = bool(flags & (1 << 31))
    uncomp_32 = bool(flags & (1 << 30))
    comp_32 = bool(flags & (1 << 29))
    comp_idx = (flags >> 23) & 0x3F
    encrypted = bool(flags & (1 << 22))
    block_cnt = (flags >> 6) & 0xFFFF
    blk_sz_bits = flags & 0x3F

    if blk_sz_bits == 0x3F:
        if pos + 4 > len(enc):
            raise EOFError("EncodedPakEntry block_size 越界")
        blk_sz = struct.unpack_from("<I", enc, pos)[0]
        pos += 4
    else:
        blk_sz = blk_sz_bits << 11

    if off_32:
        offset = struct.unpack_from("<I", enc, pos)[0]
        pos += 4
    else:
        offset = struct.unpack_from("<Q", enc, pos)[0]
        pos += 8

    if uncomp_32:
        uncomp_sz = struct.unpack_from("<I", enc, pos)[0]
        pos += 4
    else:
        uncomp_sz = struct.unpack_from("<Q", enc, pos)[0]
        pos += 8

    if comp_idx != 0:
        if comp_32:
            comp_sz = struct.unpack_from("<I", enc, pos)[0]
            pos += 4
        else:
            comp_sz = struct.unpack_from("<Q", enc, pos)[0]
            pos += 8
    else:
        comp_sz = uncomp_sz

    comp_name = _map_compression_name(footer.version, comp_idx, footer.compression_methods)
    return PakEntry(
        path=path,
        offset=int(offset),
        compressed_size=int(comp_sz),
        uncompressed_size=int(uncomp_sz),
        compression=comp_name,
        compression_index=int(comp_idx),
        encrypted=encrypted,
        compression_block_size=int(blk_sz),
    )


def _normalize_internal_path(p: str) -> str:
    return p.replace("\\", "/").lstrip("/")


def is_engine_locres(internal_path: str) -> bool:
    """判断 .locres 是否属于 UE 引擎内置/插件目录（非游戏本体词条）。"""
    low = _normalize_internal_path(internal_path).lower()
    return (
        low.startswith("engine/")
        or "/engine/content/localization/" in low
        or "/engine/plugins/" in low
    )


def read_pak_index(pak_path: str) -> PakArchive:
    """读取 UE .pak（v4–v11）索引；加密索引安全返回 index_encrypted=True。"""
    with open(pak_path, "rb") as f:
        footer = read_pak_footer(f)
        if footer.encrypted_index:
            return PakArchive(pak_path=pak_path, footer=footer, mount_point="", entries=[], index_encrypted=True)
        f.seek(footer.index_offset)
        idx_buf = f.read(footer.index_size)
        if len(idx_buf) != footer.index_size:
            raise EOFError("读取 .pak 索引长度不足")

        pos = 0
        mount_point, pos = read_fstring(idx_buf, pos)
        entries: List[PakEntry] = []

        if footer.version <= 9:
            if pos + 4 > len(idx_buf):
                raise EOFError(".pak 索引记录数越界")
            rec_cnt = struct.unpack_from("<I", idx_buf, pos)[0]
            pos += 4
            for _ in range(rec_cnt):
                rel, pos = read_fstring(idx_buf, pos)
                ent, pos = _read_pak_entry_at(idx_buf, pos, footer, path=_normalize_internal_path(rel))
                entries.append(ent)
        else:
            if pos + 16 > len(idx_buf):
                raise EOFError(".pak v10+ 索引头越界")
            _num_entries = struct.unpack_from("<I", idx_buf, pos)[0]
            pos += 4
            _path_hash_seed = struct.unpack_from("<Q", idx_buf, pos)[0]
            pos += 8
            has_phi = struct.unpack_from("<I", idx_buf, pos)[0]
            pos += 4
            if has_phi:
                pos += 36
            if pos + 4 > len(idx_buf):
                raise EOFError(".pak v10+ FDI 标志越界")
            has_fdi = struct.unpack_from("<I", idx_buf, pos)[0]
            pos += 4
            fdi_off = 0
            fdi_sz = 0
            if has_fdi:
                if pos + 36 > len(idx_buf):
                    raise EOFError(".pak v10+ FDI 描述符越界")
                fdi_off, fdi_sz = struct.unpack_from("<qq", idx_buf, pos)
                pos += 36
            if pos + 4 > len(idx_buf):
                raise EOFError(".pak v10+ EncodedEntries 长度越界")
            enc_sz = struct.unpack_from("<I", idx_buf, pos)[0]
            pos += 4
            enc_bytes = idx_buf[pos : pos + enc_sz]
            pos += enc_sz
            if pos + 4 <= len(idx_buf):
                legacy_cnt = struct.unpack_from("<I", idx_buf, pos)[0]
                pos += 4
                for _ in range(legacy_cnt):
                    rel, pos = read_fstring(idx_buf, pos)
                    ent, pos = _read_pak_entry_at(idx_buf, pos, footer, path=_normalize_internal_path(rel))
                    entries.append(ent)
            if has_fdi and fdi_sz > 0:
                f.seek(fdi_off)
                fdi_buf = f.read(fdi_sz)
                dp = 0
                dir_cnt = struct.unpack_from("<I", fdi_buf, dp)[0]
                dp += 4
                for _ in range(dir_cnt):
                    dir_name, dp = read_fstring(fdi_buf, dp)
                    dir_clean = dir_name.replace("\\", "/").lstrip("/")
                    file_cnt = struct.unpack_from("<I", fdi_buf, dp)[0]
                    dp += 4
                    for _ in range(file_cnt):
                        fname, dp = read_fstring(fdi_buf, dp)
                        enc_off = struct.unpack_from("<i", fdi_buf, dp)[0]
                        dp += 4
                        full_rel = _normalize_internal_path(dir_clean + fname)
                        entries.append(_decode_encoded_entry(enc_bytes, enc_off, footer, full_rel))

    return PakArchive(pak_path=pak_path, footer=footer, mount_point=mount_point, entries=entries, index_encrypted=False)


def _read_pak_entry_from_fp(f: BinaryIO, offset: int, footer: PakFooter, path: str = "") -> Tuple[PakEntry, int]:
    """按精确字节数动态读取 FPakEntry 内联头（支持任意数量压缩块）。"""
    f.seek(offset)
    prefix_len = 24 + (1 if footer.is_v8a else 4) + 20
    prefix = f.read(prefix_len)
    if len(prefix) != prefix_len:
        raise EOFError("FPakEntry 基础字段越界")
    offset_val, comp_sz, uncomp_sz = struct.unpack_from("<qqq", prefix, 0)
    if footer.is_v8a:
        comp_idx = prefix[24]
        sha1 = prefix[25:45]
    else:
        comp_idx = struct.unpack_from("<I", prefix, 24)[0]
        sha1 = prefix[28:48]
    hdr_len = prefix_len

    blocks: List[Tuple[int, int]] = []
    if comp_idx != 0 and footer.version >= 3:
        nb_raw = f.read(4)
        if len(nb_raw) != 4:
            raise EOFError("FPakEntry 压缩块数量越界")
        n_blocks = struct.unpack_from("<I", nb_raw, 0)[0]
        if n_blocks > 1_000_000:
            raise EOFError("FPakEntry 压缩块表越界")
        tbl_len = n_blocks * 16
        tbl_raw = f.read(tbl_len) if tbl_len > 0 else b""
        if len(tbl_raw) != tbl_len:
            raise EOFError("FPakEntry 压缩块表越界")
        for i in range(n_blocks):
            b_start, b_end = struct.unpack_from("<qq", tbl_raw, i * 16)
            blocks.append((b_start, b_end))
        hdr_len += 4 + tbl_len

    tail = f.read(5)
    if len(tail) != 5:
        raise EOFError("FPakEntry 标志字段越界")
    flags = tail[0]
    blk_sz = struct.unpack_from("<I", tail, 1)[0]
    hdr_len += 5
    comp_name = _map_compression_name(footer.version, comp_idx, footer.compression_methods)
    return (
        PakEntry(
            path=path,
            offset=int(offset_val),
            compressed_size=int(comp_sz),
            uncompressed_size=int(uncomp_sz),
            compression=comp_name,
            compression_index=int(comp_idx),
            sha1=sha1,
            encrypted=bool(flags & 1),
            compression_block_size=int(blk_sz),
            blocks=blocks,
        ),
        hdr_len,
    )


def read_pak_entry_bytes(pak_path: str, archive: PakArchive, entry: PakEntry) -> bytes:
    """从未加密 .pak 中读取单个条目（支持 None / Zlib / Gzip）。"""
    if entry.encrypted:
        raise PakEncryptedError(f"条目已加密（需 AES-256 Key）: {entry.path}")
    comp = entry.compression
    if comp not in ("None", "Zlib", "Gzip"):
        raise PakUnsupportedCompressionError(f"条目压缩格式 {comp} 需借助 repak 解压: {entry.path}")

    with open(pak_path, "rb") as f:
        inline_ent, hdr_len = _read_pak_entry_from_fp(f, entry.offset, archive.footer, path=entry.path)
        if inline_ent.encrypted:
            raise PakEncryptedError(f"条目已加密（需 AES-256 Key）: {entry.path}")

        if comp == "None":
            f.seek(entry.offset + hdr_len)
            data = f.read(entry.uncompressed_size)
            if len(data) != entry.uncompressed_size:
                raise EOFError(f"读取条目长度不足: {entry.path}")
            return data

        wbits = (16 + zlib.MAX_WBITS) if comp == "Gzip" else zlib.MAX_WBITS
        blocks = inline_ent.blocks or entry.blocks
        if blocks:
            parts: List[bytes] = []
            for b_start, b_end in blocks:
                abs_start = (entry.offset + b_start) if archive.footer.version >= 7 else b_start
                abs_end = (entry.offset + b_end) if archive.footer.version >= 7 else b_end
                f.seek(abs_start)
                raw_blk = f.read(max(0, abs_end - abs_start))
                parts.append(_safe_zlib_decompress(raw_blk, wbits=wbits))
            joined = b"".join(parts)
            return joined[: entry.uncompressed_size] if entry.uncompressed_size else joined

        f.seek(entry.offset + hdr_len)
        raw = f.read(entry.compressed_size)
        return _safe_zlib_decompress(raw, wbits=wbits)[: entry.uncompressed_size]


def _pack_v8b_entry(offset: int, size: int, sha1: bytes) -> bytes:
    return struct.pack("<qqqI", offset, size, size, 0) + sha1 + struct.pack("<BI", 0, 0)


def write_ue_patch_pak(
    files: Dict[str, bytes],
    out_pak_path: str,
    mount_point: str = "../../../",
    pak_version: int = 8,
) -> str:
    """写出标准 UE Pak V4 或 V8B 无加密无压缩外挂补丁包（*_P.pak）。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_pak_path)), exist_ok=True)
    mp = mount_point if mount_point.endswith("/") else mount_point + "/"
    target_ver = 4 if int(pak_version) < 8 else 8

    payload = bytearray()
    index_entries: List[Tuple[str, int, int, bytes]] = []
    for raw_rel in sorted(files.keys()):
        rel = _normalize_internal_path(raw_rel)
        data = files[raw_rel]
        sha1 = hashlib.sha1(data).digest()
        entry_off = len(payload)
        payload.extend(_pack_v8b_entry(0, len(data), sha1))
        payload.extend(data)
        index_entries.append((rel, entry_off, len(data), sha1))

    index_offset = len(payload)
    index = bytearray()
    index.extend(pack_fstring(mp))
    index.extend(struct.pack("<I", len(index_entries)))
    for rel, entry_off, size, sha1 in index_entries:
        index.extend(pack_fstring(rel))
        index.extend(_pack_v8b_entry(entry_off, size, sha1))

    index_hash = hashlib.sha1(index).digest()
    footer = bytearray()
    if target_ver == 4:
        footer.append(0)  # encrypted_index = False
        footer.extend(_PAK_MAGIC_BYTES)
        footer.extend(struct.pack("<Iqq", 4, index_offset, len(index)))
        footer.extend(index_hash)
    else:
        footer.extend(b"\x00" * 16)  # encryption_key_guid
        footer.append(0)  # encrypted_index = False
        footer.extend(_PAK_MAGIC_BYTES)
        footer.extend(struct.pack("<Iqq", 8, index_offset, len(index)))
        footer.extend(index_hash)
        footer.extend(b"\x00" * 160)  # 5 * 32 compression method slots (V8B)

    tmp = out_pak_path + ".tmp"
    with open(tmp, "wb") as wf:
        wf.write(payload)
        wf.write(index)
        wf.write(footer)
    os.replace(tmp, out_pak_path)
    return out_pak_path


def _find_ue_project_subdir(game_dir: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    base = os.path.abspath(game_dir)
    if not os.path.isdir(base):
        return None, None, None
    # 直接传入包含 Content/Paks 或 Content/Localization 的项目目录
    for sub_rel in ("Content/Paks", "Content/Localization"):
        cand = os.path.join(base, *sub_rel.split("/"))
        if os.path.isdir(cand):
            return base, os.path.join(base, "Content", "Paks"), os.path.join(base, "Content", "Localization")
    try:
        for fn in sorted(os.listdir(base)):
            sub = os.path.join(base, fn)
            if not os.path.isdir(sub) or fn.lower() in ("engine", "~mods", "_backup"):
                continue
            paks = os.path.join(sub, "Content", "Paks")
            loc = os.path.join(sub, "Content", "Localization")
            if os.path.isdir(paks) or os.path.isdir(loc):
                return sub, paks, loc
    except OSError:
        pass
    return None, None, None


def _is_font_hook_path(internal_path: str) -> bool:
    low = internal_path.replace("\\", "/").lower()
    if low.endswith("droidsansfallback.ttf"):
        return True
    if low.endswith(".ufont"):
        return True
    return False


def inspect_unreal_project(
    game_dir: str,
    aes_key: Optional[str] = None,
) -> UnrealPreflightReport:
    """只读深度预检 UE4/5 目录：封包版本、IoStore、.sig、压缩/加密与 .locres/字体挂点。"""
    proj_sub, paks_dir, loc_dir = _find_ue_project_subdir(game_dir)
    report = UnrealPreflightReport(
        game_dir=os.path.abspath(game_dir),
        project_subdir=proj_sub or "",
        paks_dir=paks_dir or "",
        support_tier="T3_NO_LOCRES",
    )
    if not proj_sub:
        report.summary = "未检测到 UE 项目 Content/Paks 或 Content/Localization 目录。"
        return report

    comp_set = set()
    ver_set = set()

    # 1. 扫描松散 Content/Localization/**/*.locres
    if loc_dir and os.path.isdir(loc_dir):
        for root, _ds, fs in os.walk(loc_dir):
            for fn in sorted(fs):
                if not fn.lower().endswith(".locres"):
                    continue
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, os.path.dirname(os.path.dirname(loc_dir))).replace("\\", "/")
                if os.path.basename(proj_sub).lower() != "content":
                    rel = os.path.join(os.path.basename(proj_sub), rel).replace("\\", "/")
                rel_norm = _normalize_internal_path(rel)
                is_eng = is_engine_locres(rel_norm)
                cnt = 0
                if not is_eng:
                    try:
                        with open(fp, "rb") as rf:
                            cnt = parse_locres(rf.read()).entry_count
                    except Exception:
                        pass
                lr_obj = UnrealLocresRef(
                    source="loose",
                    internal_path=rel_norm,
                    culture=_extract_culture(rel_norm),
                    disk_path=fp,
                    compression="None",
                    encrypted=False,
                    entry_count=cnt,
                )
                if is_eng:
                    report.engine_locres_files.append(lr_obj)
                else:
                    report.locres_files.append(lr_obj)

    # 2. 扫描松散字体挂点
    loose_fonts_dir = os.path.join(proj_sub, "Content")
    if os.path.isdir(loose_fonts_dir):
        for root, _ds, fs in os.walk(loose_fonts_dir):
            for fn in sorted(fs):
                if fn.lower() == "droidsansfallback.ttf":
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, os.path.dirname(proj_sub)).replace("\\", "/")
                    report.font_hooks.append(UnrealFontHook(source="loose", internal_path=rel, disk_path=fp))

    # 3. 扫描 Content/Paks（跳过本工具生成的 ~mods/lgt_zh_patch_P.pak）
    if paks_dir and os.path.isdir(paks_dir):
        for root, _ds, fs in os.walk(paks_dir):
            for fn in sorted(fs):
                low = fn.lower()
                full = os.path.join(root, fn)
                if low.endswith((".utoc", ".ucas")):
                    report.has_iostore = True
                    continue
                if not low.endswith(".pak"):
                    continue
                if low == _PATCH_PAK_NAME.lower() and os.path.basename(root).lower() == "~mods":
                    continue
                report.pak_files.append(full)
                if os.path.isfile(os.path.splitext(full)[0] + ".sig"):
                    report.has_sig = True
                try:
                    arch = read_pak_index(full)
                except Exception as exc:
                    report.warnings.append(f"读取 {fn} 失败: {exc}")
                    continue
                ver_set.add(arch.footer.version)
                for m in arch.footer.compression_methods:
                    if m:
                        comp_set.add(m)
                if arch.index_encrypted:
                    report.has_encrypted_index = True
                    # 若用户已提供 AES Key 且本地已缓存 repak，直接借 repak 列举条目
                    if aes_key:
                        from .ue_repak import find_existing_repak, repak_list

                        rexe = find_existing_repak()
                        if rexe:
                            try:
                                for ip in repak_list(full, aes_key=aes_key, repak_exe=rexe):
                                    ipn = _normalize_internal_path(ip)
                                    if ipn.lower().endswith(".locres"):
                                        lr_obj = UnrealLocresRef(
                                            source="pak",
                                            internal_path=ipn,
                                            culture=_extract_culture(ipn),
                                            pak_path=full,
                                            compression="AES",
                                            encrypted=True,
                                        )
                                        if is_engine_locres(ipn):
                                            report.engine_locres_files.append(lr_obj)
                                        else:
                                            report.locres_files.append(lr_obj)
                                    elif _is_font_hook_path(ipn):
                                        report.font_hooks.append(
                                            UnrealFontHook(
                                                source="pak",
                                                internal_path=ipn,
                                                pak_path=full,
                                                compression="AES",
                                                encrypted=True,
                                            )
                                        )
                            except Exception as exc:
                                report.warnings.append(f"AES 解包列表失败 ({fn}): {exc}")
                    continue

                for ent in arch.entries:
                    if ent.compression and ent.compression != "None":
                        comp_set.add(ent.compression)
                    if ent.path.lower().endswith(".locres"):
                        is_eng = is_engine_locres(ent.path)
                        cnt = 0
                        if not is_eng and not ent.encrypted and ent.compression in ("None", "Zlib", "Gzip"):
                            try:
                                raw = read_pak_entry_bytes(full, arch, ent)
                                cnt = parse_locres(raw).entry_count
                            except Exception:
                                cnt = 0
                        lr_obj = UnrealLocresRef(
                            source="pak",
                            internal_path=ent.path,
                            culture=_extract_culture(ent.path),
                            pak_path=full,
                            compression=ent.compression,
                            encrypted=ent.encrypted,
                            entry_count=cnt,
                        )
                        if is_eng:
                            report.engine_locres_files.append(lr_obj)
                        else:
                            report.locres_files.append(lr_obj)
                    elif _is_font_hook_path(ent.path):
                        from .ue_uasset import normalize_pak_virtual_path

                        report.font_hooks.append(
                            UnrealFontHook(
                                source="pak",
                                internal_path=normalize_pak_virtual_path(arch.mount_point, ent.path),
                                pak_path=full,
                                compression=ent.compression,
                                encrypted=ent.encrypted,
                                pak_entry_path=ent.path,
                            )
                        )

    report.pak_versions = sorted(ver_set)
    report.compression_methods = sorted(comp_set)

    # 4. 判定支持分级
    readable_t1 = any(
        (lr.source == "loose") or (not lr.encrypted and lr.compression in ("None", "Zlib", "Gzip"))
        for lr in report.locres_files
    )
    needs_repak = any(
        not lr.encrypted and lr.compression not in ("None", "Zlib", "Gzip")
        for lr in report.locres_files
    )
    needs_aes = report.has_encrypted_index or any(lr.encrypted for lr in report.locres_files)

    if report.has_sig:
        report.support_tier = "T4_SIGNED_OR_BLOCKED"
        report.summary = "检测到 .sig 数字签名校验，未签名外挂 _P.pak 可能被引擎拒载（暂不支持自动汉化）。"
    elif readable_t1:
        report.support_tier = "T1_PURE_PYTHON"
        font_note = f"含 {len(report.font_hooks)} 个字体挂点" if report.font_hooks else "未发现可覆盖字体挂点"
        report.summary = f"T1 纯 Python 支持：{len(report.locres_files)} 个 .locres，{font_note}（输出无损 ~mods/_P.pak）。"
    elif needs_repak:
        report.support_tier = "T2_NEEDS_REPAK"
        comps = "/".join(report.compression_methods) or "Oodle"
        report.summary = f"T2（需 33Turbo 拉取 repak）：检测到 {len(report.locres_files)} 个 .locres（压缩: {comps}）。"
    elif needs_aes:
        report.support_tier = "T2_NEEDS_AES_KEY"
        if aes_key:
            report.summary = "T2（已填 AES Key）：将调用 repak 按需解包提取 .locres。"
        else:
            report.summary = "检测到加密 .pak 索引（T2）：请本地填写可选 AES-256 Key 后重新检测。"
    else:
        ft_hits = []
        dw_entries = []
        culture = "en"
        if not report.has_sig and report.pak_files and not report.has_iostore:
            try:
                from .ue_uasset import scan_pak_uasset_texts

                ft_hits, dw_entries, culture = scan_pak_uasset_texts(report.pak_files)
            except Exception as exc:
                report.warnings.append(f"资产直读预检异常: {exc}")
        report.uasset_ftext_count = len(ft_hits)
        report.dialogue_wave_count = len(dw_entries)
        report.staged_culture = culture
        if ft_hits or dw_entries:
            report.support_tier = "T3_UASSET_PATCHABLE"
            font_note = f"含 {len(report.font_hooks)} 个字体挂点" if report.font_hooks else "未发现可覆盖字体挂点"
            report.summary = (
                f"T3 资产直读支持（无游戏 .locres）：扫出 {len(ft_hits)} 条 FText + "
                f"{len(dw_entries)} 条 DialogueWave，{font_note}（输出无损 ~mods/_P.pak）。"
            )
        else:
            report.support_tier = "T3_NO_LOCRES"
            extra = "（检测到 IoStore .utoc/.ucas）" if report.has_iostore else ""
            if report.engine_locres_files:
                report.summary = (
                    f"仅检测到 {len(report.engine_locres_files)} 个 UE 引擎内置 .locres，"
                    f"未发现游戏本体本地化表{extra}（多为蓝图/DataTable 硬编码，T3 暂不支持自动汉化）。"
                )
            else:
                report.summary = f"未检测到 .locres 本地化表{extra}，可能为硬编码蓝图/DataTable（T3，暂不支持自动汉化）。"

    return report
