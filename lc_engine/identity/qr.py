"""Minimal, zero-dependency ISO/IEC 18004 QR Code encoder (Byte mode, EC Level M).

Used strictly for air-gapped, on-prem TOTP `otpauth://` provisioning so user
secrets never leave the local server or browser. Supports Versions 1–14
(up to 362 UTF-8 bytes at Error Correction Level M, well above any `otpauth://`
URI length).
"""

from __future__ import annotations

from typing import List, Tuple

# ISO/IEC 18004 Table 9 — Error Correction Level M (Versions 1..14):
# version -> (total_data_cw, ec_cw_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
_EC_M_TABLE = {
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
    11: (254, 30, 1, 50, 4, 51),
    12: (290, 22, 6, 36, 2, 37),
    13: (334, 22, 8, 37, 1, 38),
    14: (365, 24, 4, 40, 5, 41),
}

# ISO/IEC 18004 Annex E — Alignment pattern center coordinates (Versions 1..14)
_ALIGNMENT_CENTERS = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
    11: (6, 30, 54),
    12: (6, 32, 58),
    13: (6, 34, 62),
    14: (6, 26, 46, 66),
}

# Precomputed GF(256) exp/log tables with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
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

_RS_GEN_CACHE: dict[int, List[int]] = {}


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> List[int]:
    cached = _RS_GEN_CACHE.get(degree)
    if cached is not None:
        return cached
    poly = [1]
    for i in range(degree):
        factor_const = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, factor_const)
        poly = nxt
    _RS_GEN_CACHE[degree] = poly
    return poly


def _rs_remainder(data: List[int], ec_count: int) -> List[int]:
    gen = _rs_generator_poly(ec_count)
    rem = [0] * ec_count
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for j in range(ec_count):
                rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _select_version_for_bytes(num_bytes: int) -> int:
    for version in range(1, 15):
        total_data_cw = _EC_M_TABLE[version][0]
        count_bits = 8 if version <= 9 else 16
        # 4 mode bits + count_bits + 8 * num_bytes must fit in total_data_cw * 8 bits
        if 4 + count_bits + (num_bytes * 8) <= total_data_cw * 8:
            return version
    raise ValueError(f"QR payload too large ({num_bytes} bytes; max 362 bytes at EC level M).")


def _encode_data_codewords(payload: bytes, version: int) -> List[int]:
    total_data_cw = _EC_M_TABLE[version][0]
    count_bits = 8 if version <= 9 else 16

    bits: List[int] = []

    def _append_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Byte mode indicator: 0100
    _append_bits(0b0100, 4)
    _append_bits(len(payload), count_bits)
    for b in payload:
        _append_bits(b, 8)

    capacity_bits = total_data_cw * 8
    # Terminator (up to 4 zero bits)
    terminator = min(4, capacity_bits - len(bits))
    bits.extend([0] * terminator)
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i : i + 8]:
            byte = (byte << 1) | b
        codewords.append(byte)

    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < total_data_cw:
        codewords.append(pad_cycle[pad_idx])
        pad_idx ^= 1
    return codewords


def _interleave_blocks(data_cw: List[int], version: int) -> List[int]:
    _, ec_cw, g1_blocks, g1_data, g2_blocks, g2_data = _EC_M_TABLE[version]
    data_blocks: List[List[int]] = []
    ec_blocks: List[List[int]] = []
    offset = 0
    for _ in range(g1_blocks):
        blk = data_cw[offset : offset + g1_data]
        offset += g1_data
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_cw))
    for _ in range(g2_blocks):
        blk = data_cw[offset : offset + g2_data]
        offset += g2_data
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_cw))

    out: List[int] = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for blk in data_blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_cw):
        for blk in ec_blocks:
            out.append(blk[i])
    return out


def _bch_format_bits(ec_bits: int, mask_id: int) -> int:
    data = (ec_bits << 3) | mask_id
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ (0x537 if (rem >> 9) & 1 else 0)
    return ((data << 10) | rem) ^ 0x5412


def _bch_version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ (0x1F25 if (rem >> 11) & 1 else 0)
    return (version << 12) | rem


def _build_base_matrix(version: int) -> Tuple[List[List[int]], List[List[bool]]]:
    size = 17 + 4 * version
    modules = [[0] * size for _ in range(size)]
    is_function = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = val
            is_function[r][c] = True

    def _draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dist = max(abs(dr - 3), abs(dc - 3))
                    val = 1 if dist in (0, 1, 3) else 0
                else:
                    val = 0
                _set_func(r, c, val)

    # Three 7x7 finder patterns + separators
    _draw_finder(0, 0)
    _draw_finder(0, size - 7)
    _draw_finder(size - 7, 0)

    # Timing patterns (row 6 and col 6)
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        if not is_function[6][i]:
            _set_func(6, i, bit)
        if not is_function[i][6]:
            _set_func(i, 6, bit)

    # Alignment patterns
    centers = _ALIGNMENT_CENTERS[version]
    if centers:
        first_c, last_c = centers[0], centers[-1]
        for r_c in centers:
            for c_c in centers:
                if (r_c, c_c) in ((first_c, first_c), (first_c, last_c), (last_c, first_c)):
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        dist = max(abs(dr), abs(dc))
                        _set_func(r_c + dr, c_c + dc, 1 if dist in (0, 2) else 0)

    # Reserve format info strips (filled after mask selection)
    for i in range(9):
        if i != 6:
            _set_func(8, i, 0)
            _set_func(i, 8, 0)
    for i in range(8):
        _set_func(8, size - 1 - i, 0)
    for i in range(7):
        _set_func(size - 1 - i, 8, 0)

    # Dark module (always dark at (4*version + 9, 8))
    _set_func(4 * version + 9, 8, 1)

    # Version info blocks (required for version >= 7)
    if version >= 7:
        vbits = _bch_version_bits(version)
        for i in range(18):
            bit = (vbits >> i) & 1
            a = size - 11 + (i % 3)
            b = i // 3
            _set_func(b, a, bit)
            _set_func(a, b, bit)

    return modules, is_function


def _place_codewords(
    modules: List[List[int]], is_function: List[List[bool]], codewords: List[int]
) -> None:
    size = len(modules)
    bit_stream: List[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bit_stream.append((cw >> shift) & 1)

    bit_idx = 0
    col = size - 1
    going_up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if going_up else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_function[row][c]:
                    modules[row][c] = bit_stream[bit_idx] if bit_idx < len(bit_stream) else 0
                    bit_idx += 1
        col -= 2
        going_up = not going_up


def _mask_bit(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _write_format_info(modules: List[List[int]], ec_bits: int, mask_id: int) -> None:
    size = len(modules)
    fmt = _bch_format_bits(ec_bits, mask_id)
    # Copy 1: around top-left finder
    coords1 = [
        (8, 0),
        (8, 1),
        (8, 2),
        (8, 3),
        (8, 4),
        (8, 5),
        (8, 7),
        (8, 8),
        (7, 8),
        (5, 8),
        (4, 8),
        (3, 8),
        (2, 8),
        (1, 8),
        (0, 8),
    ]
    # Copy 2: bottom-left & top-right
    coords2 = [
        (size - 1, 8),
        (size - 2, 8),
        (size - 3, 8),
        (size - 4, 8),
        (size - 5, 8),
        (size - 6, 8),
        (size - 7, 8),
        (8, size - 8),
        (8, size - 7),
        (8, size - 6),
        (8, size - 5),
        (8, size - 4),
        (8, size - 3),
        (8, size - 2),
        (8, size - 1),
    ]
    for i in range(15):
        # Bit 14 (MSB) goes to position 0; bit 0 (LSB) goes to position 14
        bit = (fmt >> (14 - i)) & 1
        r1, c1 = coords1[i]
        r2, c2 = coords2[i]
        modules[r1][c1] = bit
        modules[r2][c2] = bit


def _penalty_score(modules: List[List[int]]) -> int:
    size = len(modules)
    score = 0

    # Rule 1: 5+ consecutive same-colored modules in row or column
    for r in range(size):
        run_color = modules[r][0]
        run_len = 1
        for c in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_color = modules[0][c]
        run_len = 1
        for r in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        row0 = modules[r]
        row1 = modules[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                score += 3

    # Rule 3: finder-like 1:1:3:1:1 patterns with 4 light modules on either side
    pat1 = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    pat2 = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(size):
        row = modules[r]
        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == pat1 or seg == pat2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(modules[r + k][c] for k in range(11))
            if seg == pat1 or seg == pat2:
                score += 40

    # Rule 4: dark/light balance
    dark = sum(sum(row) for row in modules)
    total = size * size
    pct = (dark * 100) / total
    k = int(abs(pct - 50) // 5)
    score += k * 10
    return score


def encode_qr_matrix(text: str) -> List[str]:
    """Encode UTF-8 `text` as a QR code (EC Level M) returning a list of `'0'`/`'1'` row strings."""
    if not isinstance(text, str) or not text:
        raise ValueError("QR text must be a non-empty string.")
    payload = text.encode("utf-8")
    version = _select_version_for_bytes(len(payload))
    data_cw = _encode_data_codewords(payload, version)
    full_cw = _interleave_blocks(data_cw, version)

    base_modules, is_function = _build_base_matrix(version)
    _place_codewords(base_modules, is_function, full_cw)

    size = len(base_modules)
    ec_m_bits = 0b00  # ISO/IEC 18004 EC Level M indicator
    best_score = None
    best_matrix: List[List[int]] = base_modules

    for mask_id in range(8):
        cand = [row[:] for row in base_modules]
        for r in range(size):
            for c in range(size):
                if not is_function[r][c] and _mask_bit(mask_id, r, c):
                    cand[r][c] ^= 1
        _write_format_info(cand, ec_m_bits, mask_id)
        sc = _penalty_score(cand)
        if best_score is None or sc < best_score:
            best_score = sc
            best_matrix = cand

    return ["".join("1" if cell else "0" for cell in row) for row in best_matrix]
