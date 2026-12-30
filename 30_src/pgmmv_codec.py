# -*- coding: utf-8 -*-
"""Pixel Game Maker MV (PGMMV) 资源加解密编解码器（MITNC-1.0 净室实现）。

算法：
- 密钥包装与短密钥回退：Weakfish（16 字节分组半字节移位置换 + CBC）。
- 主资源加解密：Twofish-128/192/256 CBC（Bruce Schneier 公开规范），
  使用固定 IV 与由明文长度派生的子密钥。
- 解密路径在 numpy 可用且数据 >= 4KB 时自动启用向量化批处理；
  加密与小数据路径使用静态展开的纯 Python 16 轮实现，兼容 Nuitka C 编译。
"""
from __future__ import annotations

import base64
import struct
from typing import Callable, Optional, Tuple

try:
    import numpy as _np  # type: ignore
except Exception:  # pragma: no cover
    _np = None

PGMMV_IV = bytes.fromhex("A047E93D230A4C62A744B1A4EE857FBA")
_HEADER_MAGIC = b"enc"
_STRUCT_4I = struct.Struct("<4I")
_NUMPY_THRESHOLD = 4096

# Twofish Q0 / Q1 置换盒生成表
_Q0_T = (
    (0x8, 0x1, 0x7, 0xD, 0x6, 0xF, 0x3, 0x2, 0x0, 0xB, 0x5, 0x9, 0xE, 0xC, 0xA, 0x4),
    (0xE, 0xC, 0xB, 0x8, 0x1, 0x2, 0x3, 0x5, 0xF, 0x4, 0xA, 0x6, 0x7, 0x0, 0x9, 0xD),
    (0xB, 0xA, 0x5, 0xE, 0x6, 0xD, 0x9, 0x0, 0xC, 0x8, 0xF, 0x3, 0x2, 0x4, 0x7, 0x1),
    (0xD, 0x7, 0xF, 0x4, 0x1, 0x2, 0x6, 0xE, 0x9, 0xB, 0x3, 0x0, 0x8, 0x5, 0xC, 0xA),
)
_Q1_T = (
    (0x2, 0x8, 0xB, 0xD, 0xF, 0x7, 0x6, 0xE, 0x3, 0x1, 0x9, 0x4, 0x0, 0xA, 0xC, 0x5),
    (0x1, 0xE, 0x2, 0xB, 0x4, 0xC, 0x3, 0x7, 0x6, 0xD, 0xA, 0x5, 0xF, 0x9, 0x0, 0x8),
    (0x4, 0xC, 0x7, 0x5, 0x1, 0x6, 0x9, 0xA, 0x0, 0xE, 0xD, 0x8, 0x2, 0xB, 0x3, 0xF),
    (0xB, 0x9, 0x5, 0x1, 0xC, 0x3, 0xD, 0xE, 0x6, 0x4, 0x7, 0xF, 0x2, 0x0, 0x8, 0xA),
)
_MDS_M = (
    (0x01, 0xEF, 0x5B, 0x5B),
    (0x5B, 0xEF, 0xEF, 0x01),
    (0xEF, 0x5B, 0x01, 0xEF),
    (0xEF, 0x01, 0xEF, 0x5B),
)
_RS_M = (
    (0x01, 0xA4, 0x55, 0x87, 0x5A, 0x58, 0xDB, 0x9E),
    (0xA4, 0x56, 0x82, 0xF3, 0x1E, 0xC6, 0x68, 0xE5),
    (0x02, 0xA1, 0xFC, 0xC1, 0x47, 0xAE, 0x3D, 0x19),
    (0xA4, 0x55, 0x87, 0x5A, 0x58, 0xDB, 0x9E, 0x03),
)


def _build_q(t: Tuple[Tuple[int, ...], ...]) -> Tuple[int, ...]:
    out = []
    for x in range(256):
        a0, b0 = x >> 4, x & 0xF
        a1 = a0 ^ b0
        b1 = a0 ^ ((b0 >> 1) | ((b0 & 1) << 3)) ^ ((8 * a0) & 0xF)
        a2, b2 = t[0][a1], t[1][b1]
        a3 = a2 ^ b2
        b3 = a2 ^ ((b2 >> 1) | ((b2 & 1) << 3)) ^ ((8 * a2) & 0xF)
        out.append((t[3][b3] << 4) | t[2][a3])
    return tuple(out)


def _gf_mul(a: int, b: int, poly: int) -> int:
    # 必须仅保留低 8 位约减多项式（0x169 -> 0x69, 0x14D -> 0x4D）
    m = poly & 0xFF
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= m
        b >>= 1
    return res


_Q0 = _build_q(_Q0_T)
_Q1 = _build_q(_Q1_T)
_MDS = tuple(
    tuple(sum(_gf_mul(_MDS_M[r][i], j, 0x169) << (8 * r) for r in range(4)) for j in range(256))
    for i in range(4)
)


def _h_func(x: int, key_words: Tuple[int, ...], k: int) -> int:
    b0 = x & 0xFF
    b1 = (x >> 8) & 0xFF
    b2 = (x >> 16) & 0xFF
    b3 = (x >> 24) & 0xFF
    q0, q1, mds = _Q0, _Q1, _MDS
    if k == 4:
        w3 = key_words[3]
        b0 = q1[b0] ^ (w3 & 0xFF)
        b1 = q0[b1] ^ ((w3 >> 8) & 0xFF)
        b2 = q0[b2] ^ ((w3 >> 16) & 0xFF)
        b3 = q1[b3] ^ ((w3 >> 24) & 0xFF)
    if k >= 3:
        w2 = key_words[2]
        b0 = q1[b0] ^ (w2 & 0xFF)
        b1 = q1[b1] ^ ((w2 >> 8) & 0xFF)
        b2 = q0[b2] ^ ((w2 >> 16) & 0xFF)
        b3 = q0[b3] ^ ((w2 >> 24) & 0xFF)
    w1, w0 = key_words[1], key_words[0]
    b0 = q1[q0[q0[b0] ^ (w1 & 0xFF)] ^ (w0 & 0xFF)]
    b1 = q0[q0[q1[b1] ^ ((w1 >> 8) & 0xFF)] ^ ((w0 >> 8) & 0xFF)]
    b2 = q1[q1[q0[b2] ^ ((w1 >> 16) & 0xFF)] ^ ((w0 >> 16) & 0xFF)]
    b3 = q0[q1[q1[b3] ^ ((w1 >> 24) & 0xFF)] ^ ((w0 >> 24) & 0xFF)]
    return mds[0][b0] ^ mds[1][b1] ^ mds[2][b2] ^ mds[3][b3]


def _rol_bytes(b: bytes, n: int) -> bytes:
    return b[n:] + b[:n]


def _ror_bytes(b: bytes, n: int) -> bytes:
    return b[-n:] + b[:-n]


# Weakfish 分组置换与 CBC
def weakfish_decrypt_block(blk: bytes) -> bytes:
    if len(blk) != 16:
        raise ValueError("Weakfish 分组长度必须为 16 字节")
    b = _ror_bytes(blk[0:4], 1) + _rol_bytes(blk[4:8], 1) + _ror_bytes(blk[8:12], 1) + _rol_bytes(blk[12:16], 1)
    return _ror_bytes(b, 8)


def weakfish_encrypt_block(blk: bytes) -> bytes:
    if len(blk) != 16:
        raise ValueError("Weakfish 分组长度必须为 16 字节")
    b = _rol_bytes(blk, 8)
    return _rol_bytes(b[0:4], 1) + _ror_bytes(b[4:8], 1) + _rol_bytes(b[8:12], 1) + _ror_bytes(b[12:16], 1)


def weakfish_cbc_decrypt(data: bytes, iv: bytes = PGMMV_IV) -> bytes:
    if len(data) % 16 != 0:
        raise ValueError("Weakfish CBC 密文长度必须是 16 的倍数")
    if len(iv) != 16:
        raise ValueError("Weakfish IV 长度必须为 16 字节")
    out = bytearray(len(data))
    prev = iv
    for i in range(0, len(data), 16):
        blk = data[i : i + 16]
        dec = weakfish_decrypt_block(blk)
        for j in range(16):
            out[i + j] = dec[j] ^ prev[j]
        prev = blk
    return bytes(out)


def weakfish_cbc_encrypt(data: bytes, iv: bytes = PGMMV_IV) -> bytes:
    if len(data) % 16 != 0:
        raise ValueError("Weakfish CBC 明文长度必须是 16 的倍数")
    if len(iv) != 16:
        raise ValueError("Weakfish IV 长度必须为 16 字节")
    out = bytearray(len(data))
    prev = iv
    for i in range(0, len(data), 16):
        xored = bytes(data[i + j] ^ prev[j] for j in range(16))
        enc = weakfish_encrypt_block(xored)
        out[i : i + 16] = enc
        prev = enc
    return bytes(out)


def decrypt_pgmmv_key(key_b64: str) -> bytes:
    raw = base64.b64decode(key_b64)
    if not raw:
        return b""
    if len(raw) % 16 != 0:
        raw = raw.ljust(((len(raw) + 15) // 16) * 16, b"\x00")
    # 剥离尾部 \x00 以对齐 player.exe 的 C 字符串 strlen 行为（21 字节 -> Twofish-192）
    return weakfish_cbc_decrypt(raw, PGMMV_IV).rstrip(b"\x00")


def encrypt_pgmmv_key(raw_key: bytes) -> str:
    if not raw_key:
        return ""
    target_len = 16 if len(raw_key) <= 16 else ((len(raw_key) + 15) // 16) * 16
    padded = raw_key.ljust(target_len, b"\x00")
    return base64.b64encode(weakfish_cbc_encrypt(padded, PGMMV_IV)).decode("ascii")


def derive_pgmmv_subkey(key: bytes, pt_len: int) -> bytes:
    ptl = pt_len.to_bytes(8, "little").rstrip(b"\x00")
    xk = bytes((a ^ b) or 1 for a, b in zip(ptl, key))
    return xk + key[len(xk) :]


# Twofish-128/192/256 分组密码与 CBC 批处理
def _encrypt_cbc_pure(
    pt: bytes,
    iv: bytes,
    K: Tuple[int, ...],
    s0: Tuple[int, ...],
    s1: Tuple[int, ...],
    s2: Tuple[int, ...],
    s3: Tuple[int, ...],
    out: bytearray,
    out_off: int,
) -> bytes:
    st = _STRUCT_4I
    pack_into = st.pack_into
    p0, p1, p2, p3 = st.unpack(iv)
    (
        K0, K1, K2, K3, K4, K5, K6, K7,
        K8, K9, K10, K11, K12, K13, K14, K15,
        K16, K17, K18, K19, K20, K21, K22, K23,
        K24, K25, K26, K27, K28, K29, K30, K31,
        K32, K33, K34, K35, K36, K37, K38, K39,
    ) = K
    off = out_off
    for x0, x1, x2, x3 in st.iter_unpack(pt):
        r0 = x0 ^ p0 ^ K0
        r1 = x1 ^ p1 ^ K1
        r2 = x2 ^ p2 ^ K2
        r3 = x3 ^ p3 ^ K3

        # 0
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K8) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K9) & 0xFFFFFFFF)
        # 1
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K10) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K11) & 0xFFFFFFFF)
        # 2
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K12) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K13) & 0xFFFFFFFF)
        # 3
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K14) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K15) & 0xFFFFFFFF)
        # 4
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K16) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K17) & 0xFFFFFFFF)
        # 5
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K18) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K19) & 0xFFFFFFFF)
        # 6
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K20) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K21) & 0xFFFFFFFF)
        # 7
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K22) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K23) & 0xFFFFFFFF)
        # 8
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K24) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K25) & 0xFFFFFFFF)
        # 9
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K26) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K27) & 0xFFFFFFFF)
        # 10
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K28) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K29) & 0xFFFFFFFF)
        # 11
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K30) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K31) & 0xFFFFFFFF)
        # 12
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K32) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K33) & 0xFFFFFFFF)
        # 13
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K34) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K35) & 0xFFFFFFFF)
        # 14
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 ^= (t0 + K36) & 0xFFFFFFFF; r2 = (r2 >> 1) | ((r2 & 1) << 31)
        r3 = (((r3 << 1) | (r3 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K37) & 0xFFFFFFFF)
        # 15
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 ^= (t0 + K38) & 0xFFFFFFFF; r0 = (r0 >> 1) | ((r0 & 1) << 31)
        r1 = (((r1 << 1) | (r1 >> 31)) & 0xFFFFFFFF) ^ ((t1 + K39) & 0xFFFFFFFF)

        p0 = r2 ^ K4
        p1 = r3 ^ K5
        p2 = r0 ^ K6
        p3 = r1 ^ K7
        pack_into(out, off, p0, p1, p2, p3)
        off += 16
    return st.pack(p0, p1, p2, p3)


def _decrypt_cbc_pure(
    ct: bytes,
    iv: bytes,
    K: Tuple[int, ...],
    s0: Tuple[int, ...],
    s1: Tuple[int, ...],
    s2: Tuple[int, ...],
    s3: Tuple[int, ...],
    out: bytearray,
    out_off: int,
) -> bytes:
    st = _STRUCT_4I
    pack_into = st.pack_into
    p0, p1, p2, p3 = st.unpack(iv)
    (
        K0, K1, K2, K3, K4, K5, K6, K7,
        K8, K9, K10, K11, K12, K13, K14, K15,
        K16, K17, K18, K19, K20, K21, K22, K23,
        K24, K25, K26, K27, K28, K29, K30, K31,
        K32, K33, K34, K35, K36, K37, K38, K39,
    ) = K
    off = out_off
    for c0, c1, c2, c3 in st.iter_unpack(ct):
        r0 = c0 ^ K4
        r1 = c1 ^ K5
        r2 = c2 ^ K6
        r3 = c3 ^ K7

        # 15
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K38) & 0xFFFFFFFF)
        r3 ^= (t1 + K39) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 14
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K36) & 0xFFFFFFFF)
        r1 ^= (t1 + K37) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 13
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K34) & 0xFFFFFFFF)
        r3 ^= (t1 + K35) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 12
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K32) & 0xFFFFFFFF)
        r1 ^= (t1 + K33) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 11
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K30) & 0xFFFFFFFF)
        r3 ^= (t1 + K31) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 10
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K28) & 0xFFFFFFFF)
        r1 ^= (t1 + K29) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 9
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K26) & 0xFFFFFFFF)
        r3 ^= (t1 + K27) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 8
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K24) & 0xFFFFFFFF)
        r1 ^= (t1 + K25) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 7
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K22) & 0xFFFFFFFF)
        r3 ^= (t1 + K23) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 6
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K20) & 0xFFFFFFFF)
        r1 ^= (t1 + K21) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 5
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K18) & 0xFFFFFFFF)
        r3 ^= (t1 + K19) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 4
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K16) & 0xFFFFFFFF)
        r1 ^= (t1 + K17) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 3
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K14) & 0xFFFFFFFF)
        r3 ^= (t1 + K15) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 2
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K12) & 0xFFFFFFFF)
        r1 ^= (t1 + K13) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)
        # 1
        t0 = s0[r0 & 255] ^ s1[(r0 >> 8) & 255] ^ s2[(r0 >> 16) & 255] ^ s3[r0 >> 24]
        t1 = s0[r1 >> 24] ^ s1[r1 & 255] ^ s2[(r1 >> 8) & 255] ^ s3[(r1 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r2 = (((r2 << 1) | (r2 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K10) & 0xFFFFFFFF)
        r3 ^= (t1 + K11) & 0xFFFFFFFF; r3 = (r3 >> 1) | ((r3 & 1) << 31)
        # 0
        t0 = s0[r2 & 255] ^ s1[(r2 >> 8) & 255] ^ s2[(r2 >> 16) & 255] ^ s3[r2 >> 24]
        t1 = s0[r3 >> 24] ^ s1[r3 & 255] ^ s2[(r3 >> 8) & 255] ^ s3[(r3 >> 16) & 255]
        t0 = (t0 + t1) & 0xFFFFFFFF; t1 = (t0 + t1) & 0xFFFFFFFF
        r0 = (((r0 << 1) | (r0 >> 31)) & 0xFFFFFFFF) ^ ((t0 + K8) & 0xFFFFFFFF)
        r1 ^= (t1 + K9) & 0xFFFFFFFF; r1 = (r1 >> 1) | ((r1 & 1) << 31)

        pack_into(out, off, r2 ^ K0 ^ p0, r3 ^ K1 ^ p1, r0 ^ K2 ^ p2, r1 ^ K3 ^ p3)
        p0, p1, p2, p3 = c0, c1, c2, c3
        off += 16
    return st.pack(p0, p1, p2, p3)


class TwofishCipher:
    """Twofish-128/192/256 分组密码（ECB 单块 + CBC 批处理）。"""

    def __init__(self, key: bytes) -> None:
        if len(key) > 32:
            key = key[:32]
        n = 16 if len(key) <= 16 else (24 if len(key) <= 24 else 32)
        padded = key.ljust(n, b"\x00")
        k = n // 8
        words = struct.unpack(f"<{2 * k}I", padded)
        me = tuple(words[2 * i] for i in range(k))
        mo = tuple(words[2 * i + 1] for i in range(k))

        s_vec = []
        for i in range(k):
            chunk = padded[8 * i : 8 * i + 8]
            s = 0
            for r in range(4):
                acc = 0
                for c in range(8):
                    acc ^= _gf_mul(_RS_M[r][c], chunk[c], 0x14D)
                s |= acc << (8 * r)
            s_vec.append(s)
        s_vec.reverse()
        s_tup = tuple(s_vec)

        round_keys = []
        for i in range(20):
            a = _h_func(0x02020202 * i, me, k)
            b = _h_func(0x02020202 * i + 0x01010101, mo, k)
            b = ((b << 8) | (b >> 24)) & 0xFFFFFFFF
            round_keys.append((a + b) & 0xFFFFFFFF)
            c = (a + 2 * b) & 0xFFFFFFFF
            round_keys.append(((c << 9) | (c >> 23)) & 0xFFFFFFFF)
        self._k: Tuple[int, ...] = tuple(round_keys)

        q0, q1, mds = _Q0, _Q1, _MDS
        s0, s1, s2, s3 = [], [], [], []
        for x in range(256):
            b0 = b1 = b2 = b3 = x
            if k == 4:
                w3 = s_tup[3]
                b0 = q1[b0] ^ (w3 & 0xFF)
                b1 = q0[b1] ^ ((w3 >> 8) & 0xFF)
                b2 = q0[b2] ^ ((w3 >> 16) & 0xFF)
                b3 = q1[b3] ^ ((w3 >> 24) & 0xFF)
            if k >= 3:
                w2 = s_tup[2]
                b0 = q1[b0] ^ (w2 & 0xFF)
                b1 = q1[b1] ^ ((w2 >> 8) & 0xFF)
                b2 = q0[b2] ^ ((w2 >> 16) & 0xFF)
                b3 = q0[b3] ^ ((w2 >> 24) & 0xFF)
            w1, w0 = s_tup[1], s_tup[0]
            b0 = q1[q0[q0[b0] ^ (w1 & 0xFF)] ^ (w0 & 0xFF)]
            b1 = q0[q0[q1[b1] ^ ((w1 >> 8) & 0xFF)] ^ ((w0 >> 8) & 0xFF)]
            b2 = q1[q1[q0[b2] ^ ((w1 >> 16) & 0xFF)] ^ ((w0 >> 16) & 0xFF)]
            b3 = q0[q1[q1[b3] ^ ((w1 >> 24) & 0xFF)] ^ ((w0 >> 24) & 0xFF)]
            s0.append(mds[0][b0])
            s1.append(mds[1][b1])
            s2.append(mds[2][b2])
            s3.append(mds[3][b3])
        self._s0: Tuple[int, ...] = tuple(s0)
        self._s1: Tuple[int, ...] = tuple(s1)
        self._s2: Tuple[int, ...] = tuple(s2)
        self._s3: Tuple[int, ...] = tuple(s3)

    def encrypt_block(self, blk: bytes) -> bytes:
        if len(blk) != 16:
            raise ValueError("Twofish 分组长度必须为 16 字节")
        out = bytearray(16)
        _encrypt_cbc_pure(blk, b"\x00" * 16, self._k, self._s0, self._s1, self._s2, self._s3, out, 0)
        return bytes(out)

    def decrypt_block(self, blk: bytes) -> bytes:
        if len(blk) != 16:
            raise ValueError("Twofish 分组长度必须为 16 字节")
        out = bytearray(16)
        _decrypt_cbc_pure(blk, b"\x00" * 16, self._k, self._s0, self._s1, self._s2, self._s3, out, 0)
        return bytes(out)

    def encrypt_cbc(
        self,
        pt: bytes,
        iv: bytes = PGMMV_IV,
        progress_cb: Optional[Callable[[float], None]] = None,
    ) -> bytes:
        if len(pt) % 16 != 0:
            raise ValueError("Twofish CBC 明文长度必须是 16 的倍数")
        if len(iv) != 16:
            raise ValueError("Twofish IV 长度必须为 16 字节")
        total = len(pt)
        if total == 0:
            return b""
        out = bytearray(total)
        if progress_cb is None or total <= 2 * 1024 * 1024:
            _encrypt_cbc_pure(pt, iv, self._k, self._s0, self._s1, self._s2, self._s3, out, 0)
            if progress_cb is not None:
                progress_cb(1.0)
            return bytes(out)
        chunk_bytes = 2 * 1024 * 1024
        cur_iv = iv
        mv = memoryview(pt)
        for off in range(0, total, chunk_bytes):
            end = min(total, off + chunk_bytes)
            cur_iv = _encrypt_cbc_pure(
                mv[off:end], cur_iv, self._k, self._s0, self._s1, self._s2, self._s3, out, off  # type: ignore[arg-type]
            )
            progress_cb(end / total)
        return bytes(out)

    def decrypt_cbc_pure(
        self,
        ct: bytes,
        iv: bytes = PGMMV_IV,
        progress_cb: Optional[Callable[[float], None]] = None,
    ) -> bytes:
        if len(ct) % 16 != 0:
            raise ValueError("Twofish CBC 密文长度必须是 16 的倍数")
        if len(iv) != 16:
            raise ValueError("Twofish IV 长度必须为 16 字节")
        total = len(ct)
        if total == 0:
            return b""
        out = bytearray(total)
        if progress_cb is None or total <= 2 * 1024 * 1024:
            _decrypt_cbc_pure(ct, iv, self._k, self._s0, self._s1, self._s2, self._s3, out, 0)
            if progress_cb is not None:
                progress_cb(1.0)
            return bytes(out)
        chunk_bytes = 2 * 1024 * 1024
        cur_iv = iv
        mv = memoryview(ct)
        for off in range(0, total, chunk_bytes):
            end = min(total, off + chunk_bytes)
            cur_iv = _decrypt_cbc_pure(
                mv[off:end], cur_iv, self._k, self._s0, self._s1, self._s2, self._s3, out, off  # type: ignore[arg-type]
            )
            progress_cb(end / total)
        return bytes(out)

    def decrypt_cbc_numpy(
        self,
        ct: bytes,
        iv: bytes = PGMMV_IV,
        progress_cb: Optional[Callable[[float], None]] = None,
        chunk_blocks: int = 32768,
    ) -> bytes:
        if _np is None:
            return self.decrypt_cbc_pure(ct, iv, progress_cb=progress_cb)
        if len(ct) % 16 != 0:
            raise ValueError("Twofish CBC 密文长度必须是 16 的倍数")
        if len(iv) != 16:
            raise ValueError("Twofish IV 长度必须为 16 字节")
        n_blocks = len(ct) // 16
        if n_blocks == 0:
            return b""
        np = _np
        k_arr = np.array(self._k, dtype=np.uint32)
        s0 = np.array(self._s0, dtype=np.uint32)
        s1 = np.array(self._s1, dtype=np.uint32)
        s2 = np.array(self._s2, dtype=np.uint32)
        s3 = np.array(self._s3, dtype=np.uint32)
        ct_u32 = np.frombuffer(ct, dtype="<u4").reshape(n_blocks, 4)
        out = np.empty((n_blocks, 4), dtype="<u4")
        prev = np.frombuffer(iv, dtype="<u4")
        u1 = np.uint32(1)
        u31 = np.uint32(31)
        u8 = np.uint32(8)
        u16 = np.uint32(16)
        u24 = np.uint32(24)
        u255 = np.uint32(255)
        with np.errstate(over="ignore"):
            for start in range(0, n_blocks, chunk_blocks):
                end = min(n_blocks, start + chunk_blocks)
                blk = ct_u32[start:end]
                r0 = blk[:, 0] ^ k_arr[4]
                r1 = blk[:, 1] ^ k_arr[5]
                r2 = blk[:, 2] ^ k_arr[6]
                r3 = blk[:, 3] ^ k_arr[7]
                for r in range(15, -1, -1):
                    if r & 1:
                        t0 = s0[r0 & u255] ^ s1[(r0 >> u8) & u255] ^ s2[(r0 >> u16) & u255] ^ s3[r0 >> u24]
                        t1 = s0[r1 >> u24] ^ s1[r1 & u255] ^ s2[(r1 >> u8) & u255] ^ s3[(r1 >> u16) & u255]
                        t0 = t0 + t1
                        t1 = t0 + t1
                        r2 = ((r2 << u1) | (r2 >> u31)) ^ (t0 + k_arr[2 * r + 8])
                        r3 ^= (t1 + k_arr[2 * r + 9])
                        r3 = (r3 >> u1) | (r3 << u31)
                    else:
                        t0 = s0[r2 & u255] ^ s1[(r2 >> u8) & u255] ^ s2[(r2 >> u16) & u255] ^ s3[r2 >> u24]
                        t1 = s0[r3 >> u24] ^ s1[r3 & u255] ^ s2[(r3 >> u8) & u255] ^ s3[(r3 >> u16) & u255]
                        t0 = t0 + t1
                        t1 = t0 + t1
                        r0 = ((r0 << u1) | (r0 >> u31)) ^ (t0 + k_arr[2 * r + 8])
                        r1 ^= (t1 + k_arr[2 * r + 9])
                        r1 = (r1 >> u1) | (r1 << u31)
                if start == 0:
                    p0 = np.empty_like(r2)
                    p0[0] = prev[0]
                    p0[1:] = blk[:-1, 0]
                    p1 = np.empty_like(r3)
                    p1[0] = prev[1]
                    p1[1:] = blk[:-1, 1]
                    p2 = np.empty_like(r0)
                    p2[0] = prev[2]
                    p2[1:] = blk[:-1, 2]
                    p3 = np.empty_like(r1)
                    p3[0] = prev[3]
                    p3[1:] = blk[:-1, 3]
                else:
                    pb = ct_u32[start - 1 : end - 1]
                    p0, p1, p2, p3 = pb[:, 0], pb[:, 1], pb[:, 2], pb[:, 3]
                out[start:end, 0] = r2 ^ k_arr[0] ^ p0
                out[start:end, 1] = r3 ^ k_arr[1] ^ p1
                out[start:end, 2] = r0 ^ k_arr[2] ^ p2
                out[start:end, 3] = r1 ^ k_arr[3] ^ p3
                if progress_cb is not None:
                    progress_cb(end / n_blocks)
        return out.tobytes()

    def decrypt_cbc(
        self,
        ct: bytes,
        iv: bytes = PGMMV_IV,
        progress_cb: Optional[Callable[[float], None]] = None,
        use_numpy: bool = True,
    ) -> bytes:
        if use_numpy and _np is not None and len(ct) >= _NUMPY_THRESHOLD:
            return self.decrypt_cbc_numpy(ct, iv, progress_cb=progress_cb)
        return self.decrypt_cbc_pure(ct, iv, progress_cb=progress_cb)


# PGMMV 资源高层封装
def is_pgmmv_encrypted(data: bytes) -> bool:
    return (
        len(data) >= 20
        and data[:3] == _HEADER_MAGIC
        and data[3] < 16
        and (len(data) - 4) % 16 == 0
    )


def decrypt_pgmmv_resource(
    data: bytes,
    key: bytes,
    progress_cb: Optional[Callable[[float], None]] = None,
    use_numpy: bool = True,
) -> bytes:
    if not data.startswith(_HEADER_MAGIC):
        return data
    if not is_pgmmv_encrypted(data):
        raise ValueError("无效的 PGMMV enc 资源头或密文未按 16 字节对齐")
    pad_len = data[3]
    pt_len = len(data) - 4 - pad_len
    ct = data[4:]
    if not key or len(key) <= 8:
        return weakfish_cbc_decrypt(ct, PGMMV_IV)[:pt_len]
    subkey = derive_pgmmv_subkey(key, pt_len)
    return TwofishCipher(subkey).decrypt_cbc(ct, PGMMV_IV, progress_cb=progress_cb, use_numpy=use_numpy)[:pt_len]


def encrypt_pgmmv_resource(
    plaintext: bytes,
    key: bytes,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> bytes:
    pt_len = len(plaintext)
    pad_len = (16 - (pt_len % 16)) % 16
    padded = plaintext + (b"\x00" * pad_len)
    if not key or len(key) <= 8:
        ct = weakfish_cbc_encrypt(padded, PGMMV_IV)
    else:
        subkey = derive_pgmmv_subkey(key, pt_len)
        ct = TwofishCipher(subkey).encrypt_cbc(padded, PGMMV_IV, progress_cb=progress_cb)
    return _HEADER_MAGIC + bytes([pad_len]) + ct
