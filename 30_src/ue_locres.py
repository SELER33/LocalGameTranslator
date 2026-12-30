# -*- coding: utf-8 -*-
"""Unreal Engine 4/5 本地化资源 (.locres v0–v3) 纯 Python 无损读写器（MITNC-1.0）。

支持版本：
- 0 (Legacy)：无魔数头，直接顺序存储命名空间 / 键 / 内联译文。
- 1 (Compact)：带 16 字节魔数头与独立字符串池（无 RefCount）。
- 2 (Optimized / CRC32)：带 EntriesCount、命名空间/键 CRC32 哈希与 RefCount 字符串池。
- 3 (Optimized_CityHash64_UTF16)：结构同 v2，保留原始 32 位哈希值原样写回确保零失真。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

LOCRES_MAGIC = bytes.fromhex("0E147475674A03FC4A15909DC3377F1B")

LOCRES_LEGACY = 0
LOCRES_COMPACT = 1
LOCRES_OPTIMIZED = 2
LOCRES_OPTIMIZED_CITYHASH64_UTF16 = 3


def read_fstring(buf: bytes, pos: int) -> Tuple[str, int]:
    """解析 Unreal FString（正数=ASCII/UTF-8 字节数，负数=UTF-16LE 码元数）。"""
    if pos + 4 > len(buf):
        raise EOFError("FString 长度字段越界")
    length = struct.unpack_from("<i", buf, pos)[0]
    pos += 4
    if length == 0:
        return "", pos
    if length > 0:
        end = pos + length
        if end > len(buf):
            raise EOFError("FString ASCII 内容越界")
        raw = buf[pos:end]
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
        return text.rstrip("\x00"), end
    byte_len = (-length) * 2
    end = pos + byte_len
    if end > len(buf):
        raise EOFError("FString UTF-16LE 内容越界")
    text = buf[pos:end].decode("utf-16-le", errors="replace")
    return text.rstrip("\x00"), end


def pack_fstring(value: str, force_unicode: bool = False) -> bytes:
    """序列化 Unreal FString（纯 ASCII 用正长度单字节，含非 ASCII 用负长度 UTF-16LE）。"""
    if not value and not force_unicode:
        return struct.pack("<i", 0)
    with_nul = value + "\x00"
    if not force_unicode and all(ord(ch) < 128 for ch in with_nul):
        raw = with_nul.encode("ascii")
        return struct.pack("<i", len(raw)) + raw
    raw = with_nul.encode("utf-16-le")
    code_units = len(raw) // 2
    return struct.pack("<i", -code_units) + raw


@dataclass
class LocresEntry:
    key: str
    text: str
    source_hash: int = 0
    key_hash: int = 0


@dataclass
class LocresNamespace:
    name: str
    entries: List[LocresEntry] = field(default_factory=list)
    name_hash: int = 0


@dataclass
class LocresDocument:
    version: int = LOCRES_OPTIMIZED
    namespaces: List[LocresNamespace] = field(default_factory=list)

    @property
    def entry_count(self) -> int:
        return sum(len(ns.entries) for ns in self.namespaces)


def parse_locres(data: bytes) -> LocresDocument:
    """解析二进制 .locres（兼容 v0/v1/v2/v3）。"""
    if len(data) < 4:
        raise ValueError("无效的 .locres 数据（长度过短）")

    if len(data) >= 17 and data[:16] == LOCRES_MAGIC:
        version = data[16]
        pos = 17
    else:
        version = LOCRES_LEGACY
        pos = 0

    if version > LOCRES_OPTIMIZED_CITYHASH64_UTF16:
        raise ValueError(f"暂不支持的 .locres 版本号: {version}")

    string_table: List[str] = []
    if version >= LOCRES_COMPACT:
        if pos + 8 > len(data):
            raise EOFError(".locres 字符串表偏移越界")
        str_arr_off = struct.unpack_from("<q", data, pos)[0]
        pos += 8
        if str_arr_off < 0 or str_arr_off + 4 > len(data):
            raise ValueError(f".locres 字符串表偏移无效: {str_arr_off}")
        sp = str_arr_off
        str_cnt = struct.unpack_from("<i", data, sp)[0]
        sp += 4
        if str_cnt < 0 or str_cnt > 5_000_000:
            raise ValueError(f".locres 字符串数量异常: {str_cnt}")
        for _ in range(str_cnt):
            s_val, sp = read_fstring(data, sp)
            if version >= LOCRES_OPTIMIZED:
                if sp + 4 > len(data):
                    raise EOFError(".locres RefCount 字段越界")
                sp += 4
            string_table.append(s_val)

    if version >= LOCRES_OPTIMIZED:
        if pos + 4 > len(data):
            raise EOFError(".locres EntriesCount 字段越界")
        pos += 4

    if pos + 4 > len(data):
        raise EOFError(".locres 命名空间数量字段越界")
    ns_cnt = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    if ns_cnt < 0 or ns_cnt > 1_000_000:
        raise ValueError(f".locres 命名空间数量异常: {ns_cnt}")

    namespaces: List[LocresNamespace] = []
    for _ in range(ns_cnt):
        name_hash = 0
        if version >= LOCRES_OPTIMIZED:
            if pos + 4 > len(data):
                raise EOFError(".locres 命名空间哈希越界")
            name_hash = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        ns_name, pos = read_fstring(data, pos)
        if pos + 4 > len(data):
            raise EOFError(".locres 键数量越界")
        key_cnt = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        if key_cnt < 0 or key_cnt > 5_000_000:
            raise ValueError(f".locres 键数量异常: {key_cnt}")
        entries: List[LocresEntry] = []
        for _ in range(key_cnt):
            key_hash = 0
            if version >= LOCRES_OPTIMIZED:
                if pos + 4 > len(data):
                    raise EOFError(".locres 键哈希越界")
                key_hash = struct.unpack_from("<I", data, pos)[0]
                pos += 4
            key, pos = read_fstring(data, pos)
            if pos + 4 > len(data):
                raise EOFError(".locres SourceStringHash 越界")
            src_hash = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if version >= LOCRES_COMPACT:
                if pos + 4 > len(data):
                    raise EOFError(".locres 字符串索引越界")
                str_idx = struct.unpack_from("<i", data, pos)[0]
                pos += 4
                if str_idx < 0 or str_idx >= len(string_table):
                    raise IndexError(f".locres 字符串索引超出范围: {str_idx}/{len(string_table)}")
                text = string_table[str_idx]
            else:
                text, pos = read_fstring(data, pos)
            entries.append(LocresEntry(key=key, text=text, source_hash=src_hash, key_hash=key_hash))
        namespaces.append(LocresNamespace(name=ns_name, entries=entries, name_hash=name_hash))

    return LocresDocument(version=version, namespaces=namespaces)


def build_locres(doc: LocresDocument) -> bytes:
    """将 LocresDocument 序列化回二进制 .locres（原样保留版本与全部哈希字段）。"""
    version = int(doc.version)
    if version < LOCRES_LEGACY or version > LOCRES_OPTIMIZED_CITYHASH64_UTF16:
        raise ValueError(f"不支持的 .locres 输出版本: {version}")

    if version == LOCRES_LEGACY:
        out = bytearray()
        out.extend(struct.pack("<i", len(doc.namespaces)))
        for ns in doc.namespaces:
            out.extend(pack_fstring(ns.name))
            out.extend(struct.pack("<i", len(ns.entries)))
            for ent in ns.entries:
                out.extend(pack_fstring(ent.key))
                out.extend(struct.pack("<I", ent.source_hash & 0xFFFFFFFF))
                out.extend(pack_fstring(ent.text))
        return bytes(out)

    out = bytearray()
    out.extend(LOCRES_MAGIC)
    out.append(version)
    str_off_pos = len(out)
    out.extend(struct.pack("<q", 0))

    entries_cnt_pos: Optional[int] = None
    if version >= LOCRES_OPTIMIZED:
        entries_cnt_pos = len(out)
        out.extend(struct.pack("<i", 0))

    str_to_idx: Dict[str, int] = {}
    str_list: List[str] = []
    ref_counts: List[int] = []
    total_entries = 0

    out.extend(struct.pack("<i", len(doc.namespaces)))
    for ns in doc.namespaces:
        if version >= LOCRES_OPTIMIZED:
            out.extend(struct.pack("<I", ns.name_hash & 0xFFFFFFFF))
        out.extend(pack_fstring(ns.name))
        out.extend(struct.pack("<i", len(ns.entries)))
        for ent in ns.entries:
            if version >= LOCRES_OPTIMIZED:
                out.extend(struct.pack("<I", ent.key_hash & 0xFFFFFFFF))
            out.extend(pack_fstring(ent.key))
            out.extend(struct.pack("<I", ent.source_hash & 0xFFFFFFFF))
            idx = str_to_idx.get(ent.text)
            if idx is None:
                idx = len(str_list)
                str_to_idx[ent.text] = idx
                str_list.append(ent.text)
                ref_counts.append(1)
            else:
                ref_counts[idx] += 1
            out.extend(struct.pack("<i", idx))
            total_entries += 1

    str_table_off = len(out)
    out.extend(struct.pack("<i", len(str_list)))
    for text, rc in zip(str_list, ref_counts):
        out.extend(pack_fstring(text))
        if version >= LOCRES_OPTIMIZED:
            out.extend(struct.pack("<i", rc))

    struct.pack_into("<q", out, str_off_pos, str_table_off)
    if entries_cnt_pos is not None:
        struct.pack_into("<i", out, entries_cnt_pos, total_entries)
    return bytes(out)


def apply_locres_translations(doc: LocresDocument, changed: Dict[str, str]) -> int:
    """按精确匹配与换行标准化匹配原地替换 LocresDocument 中的文本。"""
    hits = 0
    for ns in doc.namespaces:
        for ent in ns.entries:
            if not ent.text:
                continue
            dst = changed.get(ent.text)
            if dst is None:
                norm = ent.text.replace("\r\n", "\n").replace("\r", "\n")
                if norm != ent.text:
                    dst = changed.get(norm)
            if isinstance(dst, str) and dst and dst != ent.text:
                ent.text = dst
                hits += 1
    return hits
