# -*- coding: utf-8 -*-
"""纯 Python 标准库安全归档读写模块（MITNC-1.0）：ASAR / RGSSAD(1-3) / XP3 / PFS(pf2,pf6,pf8) / Wolf DXA。"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import struct
import zlib
from typing import Any, Dict, Iterator, List, Optional, Tuple

MAX_ARCHIVE_ENTRIES = 100_000
MAX_DECOMP_BYTES = 64 * 1024 * 1024

XP3_MAGIC = b"XP3\r\n \n\x1a\x8b\x67\x01"
ASAR_BLOCK_SIZE = 4 * 1024 * 1024


def _safe_rel_posix(raw: str) -> Optional[str]:
    norm = (raw or "").replace("\\", "/").lstrip("/")
    if not norm or "\x00" in norm:
        return None
    parts = [p for p in norm.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None
    joined = posixpath.normpath("/".join(parts))
    if joined.startswith(("/", "..")) or ":" in parts[0]:
        return None
    return joined


def _bounded_zlib_decompress(data: bytes, max_bytes: int = MAX_DECOMP_BYTES) -> bytes:
    dec = zlib.decompressobj()
    out = dec.decompress(data, max_bytes + 1)
    if len(out) > max_bytes or dec.unconsumed_tail:
        raise ValueError("压缩条目超出安全解压上限")
    tail = dec.flush(max_bytes + 1 - len(out))
    if len(out) + len(tail) > max_bytes:
        raise ValueError("压缩条目超出安全解压上限")
    return out + tail


def _align4(n: int) -> int:
    rem = n & 3
    return n if rem == 0 else n + (4 - rem)


# ---------------------------------------------------------------------------
# 1. Electron ASAR (read + lossless rebuild with SHA-256 integrity blocks)
# ---------------------------------------------------------------------------
def _asar_integrity(data: bytes) -> Dict[str, Any]:
    blocks = [
        hashlib.sha256(data[i : i + ASAR_BLOCK_SIZE]).hexdigest()
        for i in range(0, len(data), ASAR_BLOCK_SIZE)
    ] or [hashlib.sha256(b"").hexdigest()]
    return {
        "algorithm": "SHA256",
        "hash": hashlib.sha256(data).hexdigest(),
        "blockSize": ASAR_BLOCK_SIZE,
        "blocks": blocks,
    }


def read_asar_header(asar_path: str) -> Tuple[Dict[str, Any], int]:
    with open(asar_path, "rb") as f:
        prefix = f.read(16)
        if len(prefix) < 16:
            raise ValueError("ASAR 文件过短")
        _size_payload, header_pickle_size, _inner_payload, json_len = struct.unpack("<IIII", prefix)
        if header_pickle_size < 8 or header_pickle_size > 64 * 1024 * 1024:
            raise ValueError("ASAR 索引头尺寸非法")
        if json_len > header_pickle_size - 8:
            raise ValueError("ASAR JSON 长度超出索引头")
        json_bytes = f.read(json_len)
        if len(json_bytes) != json_len:
            raise ValueError("ASAR JSON 索引被截断")
        header = json.loads(json_bytes.decode("utf-8"))
        if not isinstance(header, dict) or not isinstance(header.get("files"), dict):
            raise ValueError("ASAR 索引结构无效")
        data_start = 8 + header_pickle_size
        return header, data_start


def _walk_asar_nodes(
    node: Dict[str, Any],
    prefix: str = "",
) -> Iterator[Tuple[str, Dict[str, Any]]]:
    files = node.get("files")
    if not isinstance(files, dict):
        return
    for name, info in files.items():
        if not isinstance(info, dict):
            continue
        rel = _safe_rel_posix(f"{prefix}/{name}" if prefix else name)
        if not rel:
            continue
        if isinstance(info.get("files"), dict):
            yield from _walk_asar_nodes(info, rel)
        else:
            yield rel, info


def iter_asar_files(
    asar_path: str,
    exts: Optional[Tuple[str, ...]] = None,
    max_file_bytes: int = 16 * 1024 * 1024,
) -> Iterator[Tuple[str, bytes]]:
    header, data_start = read_asar_header(asar_path)
    total_size = os.path.getsize(asar_path)
    ext_low = tuple(e.lower() for e in exts) if exts else None
    seen = 0
    with open(asar_path, "rb") as f:
        for rel, info in _walk_asar_nodes(header):
            seen += 1
            if seen > MAX_ARCHIVE_ENTRIES:
                break
            if info.get("unpacked") or info.get("link"):
                continue
            if ext_low and not rel.lower().endswith(ext_low):
                continue
            try:
                size = int(info.get("size", 0))
                off = int(info.get("offset", 0))
            except (TypeError, ValueError):
                continue
            if size < 0 or size > max_file_bytes or off < 0:
                continue
            abs_off = data_start + off
            if abs_off + size > total_size:
                continue
            f.seek(abs_off)
            blob = f.read(size)
            if len(blob) == size:
                yield rel, blob


def _asar_insert_node(root: Dict[str, Any], rel_path: str, entry: Dict[str, Any]) -> None:
    parts = rel_path.split("/")
    cur = root
    for seg in parts[:-1]:
        files = cur.setdefault("files", {})
        nxt = files.get(seg)
        if not isinstance(nxt, dict) or "files" not in nxt:
            nxt = {"files": {}}
            files[seg] = nxt
        cur = nxt
    cur.setdefault("files", {})[parts[-1]] = entry


def rebuild_asar_with_overrides(
    asar_path: str,
    overrides: Dict[str, bytes],
    out_path: str,
) -> int:
    header, data_start = read_asar_header(asar_path)
    total_size = os.path.getsize(asar_path)
    norm_overrides: Dict[str, bytes] = {}
    for k, v in overrides.items():
        safe = _safe_rel_posix(k)
        if not safe:
            raise ValueError(f"ASAR 覆盖路径非法: {k}")
        norm_overrides[safe] = v

    new_header: Dict[str, Any] = {"files": {}}
    chunks: List[bytes] = []
    cur_off = 0
    written_overrides = 0

    with open(asar_path, "rb") as fin:
        for rel, info in _walk_asar_nodes(header):
            if info.get("unpacked"):
                _asar_insert_node(new_header, rel, dict(info))
                norm_overrides.pop(rel, None)
                continue
            if "link" in info:
                _asar_insert_node(new_header, rel, dict(info))
                continue
            if rel in norm_overrides:
                blob = norm_overrides.pop(rel)
                entry = dict(info)
                entry["offset"] = str(cur_off)
                entry["size"] = len(blob)
                entry["integrity"] = _asar_integrity(blob)
                chunks.append(blob)
                cur_off += len(blob)
                _asar_insert_node(new_header, rel, entry)
                written_overrides += 1
            else:
                size = int(info.get("size", 0))
                off = int(info.get("offset", 0))
                if size < 0 or off < 0 or data_start + off + size > total_size:
                    raise ValueError(f"ASAR 条目越界: {rel}")
                fin.seek(data_start + off)
                blob = fin.read(size)
                entry = dict(info)
                entry["offset"] = str(cur_off)
                entry["size"] = size
                chunks.append(blob)
                cur_off += size
                _asar_insert_node(new_header, rel, entry)

    for rel, blob in sorted(norm_overrides.items()):
        entry = {
            "offset": str(cur_off),
            "size": len(blob),
            "integrity": _asar_integrity(blob),
        }
        chunks.append(blob)
        cur_off += len(blob)
        _asar_insert_node(new_header, rel, entry)
        written_overrides += 1

    json_bytes = json.dumps(new_header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    padded_len = _align4(len(json_bytes))
    inner_payload = 4 + padded_len
    header_pickle = struct.pack("<II", inner_payload, len(json_bytes)) + json_bytes + (b"\x00" * (padded_len - len(json_bytes)))
    size_pickle = struct.pack("<II", 4, len(header_pickle))

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fout:
        fout.write(size_pickle)
        fout.write(header_pickle)
        for ch in chunks:
            fout.write(ch)
    os.replace(tmp, out_path)
    return written_overrides


# ---------------------------------------------------------------------------
# 2. RPG Maker RGSSAD / RGSS2A / RGSS3A (read-only decryption)
# ---------------------------------------------------------------------------
def _rgss_xor_payload(data: bytes, key: int) -> bytes:
    n = len(data)
    out = bytearray(n)
    k = key & 0xFFFFFFFF
    mv = memoryview(data)
    i = 0
    while i + 4 <= n:
        val = struct.unpack_from("<I", mv, i)[0] ^ k
        struct.pack_into("<I", out, i, val)
        k = (k * 7 + 3) & 0xFFFFFFFF
        i += 4
    if i < n:
        kb = struct.pack("<I", k)
        for j in range(n - i):
            out[i + j] = data[i + j] ^ kb[j]
    return bytes(out)


def _decode_rgss_name(raw: bytes) -> str:
    for enc in ("utf-8", "cp932", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def iter_rgss_archive_entries(
    archive_path: str,
    exts: Optional[Tuple[str, ...]] = None,
    max_file_bytes: int = 16 * 1024 * 1024,
) -> Iterator[Tuple[str, bytes]]:
    total_size = os.path.getsize(archive_path)
    ext_low = tuple(e.lower() for e in exts) if exts else None
    with open(archive_path, "rb") as f:
        hdr = f.read(8)
        if len(hdr) < 8 or hdr[:7] != b"RGSSAD\x00":
            raise ValueError("不是有效的 RGSSAD/RGSS2A/RGSS3A 归档")
        ver = hdr[7]
        if ver in (1, 2):
            key = 0xDEADCAFE
            count = 0
            while count < MAX_ARCHIVE_ENTRIES and f.tell() + 4 <= total_size:
                raw_nlen = f.read(4)
                if len(raw_nlen) < 4:
                    break
                nlen = struct.unpack("<I", raw_nlen)[0] ^ key
                key = (key * 7 + 3) & 0xFFFFFFFF
                if nlen <= 0 or nlen > 1024 or f.tell() + nlen + 4 > total_size:
                    break
                raw_name = f.read(nlen)
                dec_name = bytearray(nlen)
                for i, b in enumerate(raw_name):
                    dec_name[i] = b ^ (key & 0xFF)
                    key = (key * 7 + 3) & 0xFFFFFFFF
                raw_size = f.read(4)
                if len(raw_size) < 4:
                    break
                size = struct.unpack("<I", raw_size)[0] ^ key
                key = (key * 7 + 3) & 0xFFFFFFFF
                data_off = f.tell()
                if size < 0 or data_off + size > total_size:
                    break
                rel = _safe_rel_posix(_decode_rgss_name(bytes(dec_name)))
                count += 1
                if rel and size <= max_file_bytes and (not ext_low or rel.lower().endswith(ext_low)):
                    blob = _rgss_xor_payload(f.read(size), key)
                    yield rel, blob
                else:
                    f.seek(data_off + size)
        elif ver == 3:
            raw_seed = f.read(4)
            if len(raw_seed) < 4:
                return
            seed = struct.unpack("<I", raw_seed)[0]
            table_key = (seed * 9 + 3) & 0xFFFFFFFF
            entries: List[Tuple[str, int, int, int]] = []
            while len(entries) < MAX_ARCHIVE_ENTRIES and f.tell() + 16 <= total_size:
                r_off, r_sz, r_fk, r_nlen = struct.unpack("<IIII", f.read(16))
                off = r_off ^ table_key
                if off == 0:
                    break
                size = r_sz ^ table_key
                file_key = r_fk ^ table_key
                nlen = r_nlen ^ table_key
                if nlen <= 0 or nlen > 1024 or f.tell() + nlen > total_size:
                    break
                raw_name = f.read(nlen)
                kb = struct.pack("<I", table_key)
                dec_name = bytes(b ^ kb[i & 3] for i, b in enumerate(raw_name))
                rel = _safe_rel_posix(_decode_rgss_name(dec_name))
                if rel and 0 <= off <= total_size and 0 <= size <= total_size - off:
                    entries.append((rel, off, size, file_key))
            for rel, off, size, file_key in entries:
                if size > max_file_bytes:
                    continue
                if ext_low and not rel.lower().endswith(ext_low):
                    continue
                f.seek(off)
                yield rel, _rgss_xor_payload(f.read(size), file_key)
        else:
            raise ValueError(f"不支持的 RGSSAD 版本: {ver}")


# ---------------------------------------------------------------------------
# 3. Kirikiri XP3 (standard unencrypted read + patch.xp3 builder)
# ---------------------------------------------------------------------------
def _parse_xp3_index(index_data: bytes) -> List[Dict[str, Any]]:
    pos = 0
    end = len(index_data)
    out: List[Dict[str, Any]] = []
    while pos + 12 <= end and len(out) < MAX_ARCHIVE_ENTRIES:
        chunk_magic = index_data[pos : pos + 4]
        chunk_size = struct.unpack_from("<Q", index_data, pos + 4)[0]
        pos += 12
        if pos + chunk_size > end:
            break
        payload = index_data[pos : pos + chunk_size]
        pos += chunk_size
        if chunk_magic != b"File":
            continue
        ent: Dict[str, Any] = {"name": "", "encrypted": False, "segments": [], "adlr": 0}
        sp = 0
        while sp + 12 <= len(payload):
            sm = payload[sp : sp + 4]
            ss = struct.unpack_from("<Q", payload, sp + 4)[0]
            sp += 12
            if sp + ss > len(payload):
                break
            sub = payload[sp : sp + ss]
            sp += ss
            if sm == b"info" and len(sub) >= 22:
                flags, _orig_sz, _comp_sz, name_len = struct.unpack_from("<IQQH", sub, 0)
                if flags & 0x80000000:
                    ent["encrypted"] = True
                raw_nm = sub[22 : 22 + name_len * 2]
                if len(raw_nm) == name_len * 2:
                    ent["name"] = raw_nm.decode("utf-16le", errors="replace")
            elif sm == b"segm" and len(sub) >= 28:
                for off_s in range(0, len(sub) - (len(sub) % 28), 28):
                    s_flags, s_off, s_orig, s_comp = struct.unpack_from("<IQQQ", sub, off_s)
                    ent["segments"].append((s_flags, s_off, s_orig, s_comp))
            elif sm == b"adlr" and len(sub) >= 4:
                ent["adlr"] = struct.unpack_from("<I", sub, 0)[0]
        if ent["name"] and ent["segments"]:
            out.append(ent)
    return out


def iter_xp3_entries(
    xp3_path: str,
    exts: Optional[Tuple[str, ...]] = None,
    max_file_bytes: int = 16 * 1024 * 1024,
) -> Tuple[List[Tuple[str, bytes]], int]:
    total_size = os.path.getsize(xp3_path)
    ext_low = tuple(e.lower() for e in exts) if exts else None
    results: List[Tuple[str, bytes]] = []
    encrypted_skipped = 0
    with open(xp3_path, "rb") as f:
        if f.read(11) != XP3_MAGIC:
            raise ValueError("不是有效的 Kirikiri XP3 归档")
        idx_off = struct.unpack("<Q", f.read(8))[0]
        if idx_off >= total_size:
            raise ValueError("XP3 索引偏移越界")
        f.seek(idx_off)
        flag_b = f.read(1)
        if not flag_b:
            return results, 0
        idx_flag = flag_b[0]
        if idx_flag & 1:
            comp_sz, _raw_sz = struct.unpack("<QQ", f.read(16))
            if comp_sz > MAX_DECOMP_BYTES or f.tell() + comp_sz > total_size:
                raise ValueError("XP3 索引大小非法")
            index_data = _bounded_zlib_decompress(f.read(comp_sz), MAX_DECOMP_BYTES)
        else:
            raw_sz = struct.unpack("<Q", f.read(8))[0]
            if raw_sz > MAX_DECOMP_BYTES or f.tell() + raw_sz > total_size:
                raise ValueError("XP3 索引大小非法")
            index_data = f.read(raw_sz)

        entries = _parse_xp3_index(index_data)
        for ent in entries:
            rel = _safe_rel_posix(ent["name"])
            if not rel:
                continue
            if ext_low and not rel.lower().endswith(ext_low):
                continue
            if ent["encrypted"]:
                encrypted_skipped += 1
                continue
            buf = bytearray()
            ok = True
            for s_flags, s_off, s_orig, s_comp in ent["segments"]:
                if s_off + s_comp > total_size or len(buf) + s_orig > max_file_bytes:
                    ok = False
                    break
                f.seek(s_off)
                raw = f.read(s_comp)
                if s_flags & 7:
                    try:
                        raw = _bounded_zlib_decompress(raw, max_file_bytes)
                    except Exception:
                        ok = False
                        break
                buf.extend(raw)
            if ok:
                results.append((rel, bytes(buf)))
    return results, encrypted_skipped


def build_xp3_archive(files: Dict[str, bytes], out_path: str) -> int:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    index_buf = bytearray()
    written = 0
    with open(tmp, "wb") as fout:
        fout.write(XP3_MAGIC)
        fout.write(struct.pack("<Q", 0))
        for raw_name, blob in sorted(files.items()):
            rel = _safe_rel_posix(raw_name)
            if not rel:
                continue
            comp = zlib.compress(blob, level=6)
            use_comp = len(comp) < len(blob)
            payload = comp if use_comp else blob
            seg_flag = 1 if use_comp else 0
            seg_off = fout.tell()
            fout.write(payload)

            name_u16 = rel.encode("utf-16le")
            name_chars = len(rel)
            info_body = struct.pack("<IQQH", 0, len(blob), len(payload), name_chars) + name_u16
            segm_body = struct.pack("<IQQQ", seg_flag, seg_off, len(blob), len(payload))
            adlr_body = struct.pack("<I", zlib.adler32(blob) & 0xFFFFFFFF)
            file_body = (
                b"info" + struct.pack("<Q", len(info_body)) + info_body
                + b"segm" + struct.pack("<Q", len(segm_body)) + segm_body
                + b"adlr" + struct.pack("<Q", len(adlr_body)) + adlr_body
            )
            index_buf.extend(b"File" + struct.pack("<Q", len(file_body)) + file_body)
            written += 1

        idx_off = fout.tell()
        comp_idx = zlib.compress(bytes(index_buf), level=6)
        fout.write(b"\x01")
        fout.write(struct.pack("<QQ", len(comp_idx), len(index_buf)))
        fout.write(comp_idx)
        fout.seek(11)
        fout.write(struct.pack("<Q", idx_off))
    os.replace(tmp, out_path)
    return written


# ---------------------------------------------------------------------------
# 4. Artemis Engine PFS (pf2 / pf6 / pf8 read + pf8 incremental patch builder)
# ---------------------------------------------------------------------------
def _xor_repeat(data: bytes, key: bytes) -> bytes:
    klen = len(key)
    if klen == 0:
        return data
    out = bytearray(len(data))
    for i, b in enumerate(data):
        out[i] = b ^ key[i % klen]
    return bytes(out)


def _decode_pfs_name(raw: bytes) -> str:
    for enc in ("utf-8", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def iter_pfs_entries(
    pfs_path: str,
    exts: Optional[Tuple[str, ...]] = None,
    max_file_bytes: int = 16 * 1024 * 1024,
) -> Iterator[Tuple[str, bytes]]:
    total_size = os.path.getsize(pfs_path)
    ext_low = tuple(e.lower() for e in exts) if exts else None
    with open(pfs_path, "rb") as f:
        magic = f.read(3)
        if magic not in (b"pf8", b"pf6", b"pf2"):
            raise ValueError(f"不支持的 Artemis PFS 魔数: {magic!r}")
        raw_isz = f.read(4)
        if len(raw_isz) < 4:
            return
        idx_size = struct.unpack("<I", raw_isz)[0]
        if idx_size < 4 or idx_size > 64 * 1024 * 1024 or 7 + idx_size > total_size:
            raise ValueError("PFS 索引尺寸非法")
        idx_bytes = f.read(idx_size)
        xor_key = hashlib.sha1(idx_bytes).digest() if magic == b"pf8" else b""

        count = struct.unpack_from("<I", idx_bytes, 0)[0]
        if count > MAX_ARCHIVE_ENTRIES:
            raise ValueError("PFS 条目数量超出上限")
        pos = 4
        entries: List[Tuple[str, int, int]] = []
        for _ in range(count):
            if pos + 4 > len(idx_bytes):
                break
            nlen = struct.unpack_from("<I", idx_bytes, pos)[0]
            pos += 4
            if nlen > 1024 or pos + nlen + 12 > len(idx_bytes):
                break
            raw_nm = idx_bytes[pos : pos + nlen]
            pos += nlen
            _zero, off, size = struct.unpack_from("<III", idx_bytes, pos)
            pos += 12
            rel = _safe_rel_posix(_decode_pfs_name(raw_nm))
            if rel and 0 <= off <= total_size and 0 <= size <= total_size - off:
                entries.append((rel, off, size))
        for rel, off, size in entries:
            if size > max_file_bytes:
                continue
            if ext_low and not rel.lower().endswith(ext_low):
                continue
            f.seek(off)
            blob = f.read(size)
            if xor_key:
                blob = _xor_repeat(blob, xor_key)
            yield rel, blob


def build_pf8_archive(files: Dict[str, bytes], out_path: str) -> int:
    clean_items: List[Tuple[str, bytes]] = []
    for raw_name, blob in sorted(files.items()):
        rel = _safe_rel_posix(raw_name)
        if rel:
            clean_items.append((rel.replace("/", "\\"), blob))

    idx_header_len = 4
    offset_table_entries: List[Tuple[int, int]] = []
    for nm, _blob in clean_items:
        nb = nm.encode("utf-8")
        offset_table_entries.append((idx_header_len, len(nb)))
        idx_header_len += 4 + len(nb) + 12
    offset_table_len = 4 + (len(clean_items) + 1) * 8 + 4
    idx_size = idx_header_len + offset_table_len
    data_start = 7 + idx_size

    idx_buf = bytearray()
    idx_buf.extend(struct.pack("<I", len(clean_items)))
    cur_off = data_start
    pos_records: List[Tuple[int, int]] = []
    for nm, blob in clean_items:
        nb = nm.encode("utf-8")
        off_pos = len(idx_buf) + 4 + len(nb) + 4
        pos_records.append((off_pos, 0))
        idx_buf.extend(struct.pack("<I", len(nb)))
        idx_buf.extend(nb)
        idx_buf.extend(struct.pack("<III", 0, cur_off, len(blob)))
        cur_off += len(blob)

    # Artemis offset lookup trailer
    idx_buf.extend(struct.pack("<I", len(clean_items) + 1))
    for off_pos, flag in pos_records:
        idx_buf.extend(struct.pack("<II", off_pos, flag))
    idx_buf.extend(struct.pack("<II", 0, 0))
    idx_buf.extend(struct.pack("<I", idx_header_len))

    idx_bytes = bytes(idx_buf)
    xor_key = hashlib.sha1(idx_bytes).digest()

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fout:
        fout.write(b"pf8")
        fout.write(struct.pack("<I", len(idx_bytes)))
        fout.write(idx_bytes)
        for _nm, blob in clean_items:
            fout.write(_xor_repeat(blob, xor_key))
    os.replace(tmp, out_path)
    return len(clean_items)


# ---------------------------------------------------------------------------
# 5. Wolf RPG DXArchive (.wolf) — header check & standard unencrypted probe
# ---------------------------------------------------------------------------
def inspect_wolf_archive(wolf_path: str) -> Dict[str, Any]:
    with open(wolf_path, "rb") as f:
        hdr = f.read(16)
    if len(hdr) < 6 or hdr[:2] != b"DX":
        return {"is_dxa": False, "version": 0, "encrypted": True}
    ver = struct.unpack_from("<H", hdr, 2)[0]
    return {"is_dxa": True, "version": ver, "encrypted": True}


def iter_wolf_archive_entries(
    wolf_path: str,
    exts: Optional[Tuple[str, ...]] = None,
) -> Tuple[List[Tuple[str, bytes]], Optional[str]]:
    info = inspect_wolf_archive(wolf_path)
    if not info["is_dxa"]:
        return [], f"{os.path.basename(wolf_path)} 不是标准 DXArchive 封包"
    return [], (
        f"检测到 Wolf DXArchive v{info['version']} 封包 {os.path.basename(wolf_path)}"
        "（多数版本使用自定义密钥加密，请先使用 WolfDec 解包或导入 MTool 导出的 JSON）"
    )
