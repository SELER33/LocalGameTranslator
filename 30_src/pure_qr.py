# -*- coding: utf-8 -*-
"""纯 Python 零依赖 QR Code 生成器（ISO/IEC 18004 Byte 模式，EC Level M，Version 1–10）。"""
from __future__ import annotations

from typing import Any, List, Tuple

# (data_codewords, ec_codewords_per_block, group1_blocks, group1_data, group2_blocks, group2_data)
_EC_M_TABLE: dict[int, Tuple[int, int, int, int, int, int]] = {
    1: (16, 10, 1, 16, 0, 0),
    2: (28, 16, 1, 28, 0, 0),
    3: (44, 26, 1, 44, 0, 0),
    4: (64, 18, 2, 32, 0, 0),
    5: (86, 24, 2, 43, 0, 0),
    6: (108, 16, 4, 27, 0, 0),
    7: (124, 18, 4, 31, 0, 0),
    8: (154, 22, 2, 38, 2, 39),
    9: (182, 22, 3, 36, 2, 37),
    10: (216, 26, 4, 43, 1, 44),
}

_ALIGN_CENTERS: dict[int, List[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# GF(256) with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(ec_len: int) -> List[int]:
    g = [1]
    for i in range(ec_len):
        factor = _GF_EXP[i]
        nxt = [0] * (len(g) + 1)
        for j, coef in enumerate(g):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        g = nxt
    return g


def _rs_encode(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_generator_poly(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        lead = buf[i]
        if lead != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], lead)
    return buf[len(data) :]


def _select_version(byte_len: int) -> int:
    for ver in range(1, 11):
        cap_cw = _EC_M_TABLE[ver][0]
        cnt_bits = 8 if ver <= 9 else 16
        max_bytes = (cap_cw * 8 - 4 - cnt_bits) // 8
        if byte_len <= max_bytes:
            return ver
    raise ValueError(f"QR 内容过长（{byte_len} 字节，超出 V10-M 容量上限）")


def _encode_codewords(payload: bytes, ver: int) -> List[int]:
    total_data_cw, ec_len, g1_blk, g1_len, g2_blk, g2_len = _EC_M_TABLE[ver]
    bits: List[int] = []

    def push(val: int, nbits: int) -> None:
        for shift in range(nbits - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)

    max_bits = total_data_cw * 8
    push(0, min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: List[int] = []
    for i in range(0, len(bits), 8):
        v = 0
        for j in range(8):
            v = (v << 1) | bits[i + j]
        data_cw.append(v)

    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(0xEC if (pad_idx & 1) == 0 else 0x11)
        pad_idx += 1

    data_blocks: List[List[int]] = []
    ec_blocks: List[List[int]] = []
    off = 0
    for _ in range(g1_blk):
        blk = data_cw[off : off + g1_len]
        off += g1_len
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))
    for _ in range(g2_blk):
        blk = data_cw[off : off + g2_len]
        off += g2_len
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))

    interleaved: List[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for blk in data_blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_len):
        for blk in ec_blocks:
            interleaved.append(blk[i])
    return interleaved


def _place_finder(grid: List[List[int]], func: List[List[bool]], r0: int, c0: int) -> None:
    size = len(grid)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = r0 + dr, c0 + dc
            if not (0 <= r < size and 0 <= c < size):
                continue
            if 0 <= dr <= 6 and 0 <= dc <= 6:
                dark = (
                    dr in (0, 6)
                    or dc in (0, 6)
                    or (2 <= dr <= 4 and 2 <= dc <= 4)
                )
            else:
                dark = False
            grid[r][c] = 1 if dark else 0
            func[r][c] = True


def _place_alignment(grid: List[List[int]], func: List[List[bool]], r_c: int, c_c: int) -> None:
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            r, c = r_c + dr, c_c + dc
            dark = max(abs(dr), abs(dc)) in (0, 2)
            grid[r][c] = 1 if dark else 0
            func[r][c] = True


def _compute_format_bits(mask: int) -> int:
    # EC level M = 00
    data = (0b00 << 3) | (mask & 7)
    rem = data << 10
    for shift in range(14, 9, -1):
        if rem & (1 << shift):
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def _compute_version_bits(ver: int) -> int:
    rem = ver << 12
    for shift in range(17, 11, -1):
        if rem & (1 << shift):
            rem ^= 0x1F25 << (shift - 12)
    return (ver << 12) | rem


def _apply_format_and_version(grid: List[List[int]], ver: int, mask: int) -> None:
    size = len(grid)
    fmt = _compute_format_bits(mask)
    for i in range(6):
        grid[8][i] = (fmt >> (14 - i)) & 1
    grid[8][7] = (fmt >> 8) & 1
    grid[8][8] = (fmt >> 7) & 1
    grid[7][8] = (fmt >> 6) & 1
    for i in range(6):
        grid[5 - i][8] = (fmt >> (5 - i)) & 1

    for i in range(7):
        grid[size - 1 - i][8] = (fmt >> (14 - i)) & 1
    for i in range(8):
        grid[8][size - 8 + i] = (fmt >> (7 - i)) & 1

    if ver >= 7:
        vb = _compute_version_bits(ver)
        for i in range(18):
            bit = (vb >> i) & 1
            a = i // 3
            b = size - 11 + (i % 3)
            grid[a][b] = bit
            grid[b][a] = bit


def _mask_cond(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    return (((r + c) % 2 + (r * c) % 3) % 2) == 0


def _penalty(grid: List[List[int]]) -> int:
    size = len(grid)
    score = 0
    for r in range(size):
        run = 1
        for c in range(1, size):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(size):
        run = 1
        for r in range(1, size):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for r in range(size - 1):
        for c in range(size - 1):
            s = grid[r][c] + grid[r][c + 1] + grid[r + 1][c] + grid[r + 1][c + 1]
            if s in (0, 4):
                score += 3
    p1 = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    p2 = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(size):
        row = grid[r]
        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == p1 or seg == p2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(grid[r + k][c] for k in range(11))
            if seg == p1 or seg == p2:
                score += 40
    dark = sum(sum(row) for row in grid)
    total = size * size
    score += abs(dark * 100 - total * 50) // (total * 5) * 10
    return score


def encode_qr_matrix(text: str) -> List[List[bool]]:
    """编码 UTF-8 字符串为 QR 二维布尔矩阵（True=深色模块，不含静区）。"""
    payload = text.encode("utf-8")
    ver = _select_version(len(payload))
    size = 17 + 4 * ver
    grid = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    _place_finder(grid, func, 0, 0)
    _place_finder(grid, func, 0, size - 7)
    _place_finder(grid, func, size - 7, 0)

    centers = _ALIGN_CENTERS[ver]
    for r_c in centers:
        for c_c in centers:
            if not func[r_c][c_c]:
                _place_alignment(grid, func, r_c, c_c)

    for i in range(8, size - 8):
        bit = 1 if (i % 2 == 0) else 0
        grid[6][i] = bit
        func[6][i] = True
        grid[i][6] = bit
        func[i][6] = True

    grid[size - 8][8] = 1
    func[size - 8][8] = True

    for i in range(9):
        func[8][i] = True
        func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        func[size - 1 - i][8] = True
    if ver >= 7:
        for a in range(6):
            for b in range(size - 11, size - 8):
                func[a][b] = True
                func[b][a] = True

    codewords = _encode_codewords(payload, ver)
    bitstream: List[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bitstream.append((cw >> shift) & 1)

    bi = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    grid[r][c] = bitstream[bi] if bi < len(bitstream) else 0
                    bi += 1
        upward = not upward
        col -= 2

    best_mask = 0
    best_score = 1 << 30
    best_grid: List[List[int]] = grid
    for m in range(8):
        cand = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if not func[r][c] and _mask_cond(m, r, c):
                    cand[r][c] ^= 1
        _apply_format_and_version(cand, ver, m)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_mask = m
            best_grid = cand

    return [[bool(cell) for cell in row] for row in best_grid]


def draw_qr_on_canvas(
    canvas: Any,
    text: str,
    *,
    scale: int = 5,
    border: int = 4,
    fg: str = "#000000",
    bg: str = "#FFFFFF",
) -> int:
    """在 tkinter Canvas 上绘制二维码，返回总像素边长。"""
    matrix = encode_qr_matrix(text)
    n = len(matrix)
    total_px = (n + border * 2) * scale
    canvas.delete("all")
    canvas.configure(width=total_px, height=total_px, bg=bg, highlightthickness=0)
    for r, row in enumerate(matrix):
        y0 = (r + border) * scale
        for c, dark in enumerate(row):
            if dark:
                x0 = (c + border) * scale
                canvas.create_rectangle(x0, y0, x0 + scale, y0 + scale, fill=fg, outline=fg)
    return total_px
