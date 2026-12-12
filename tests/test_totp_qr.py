"""Independent ISO/IEC 18004 QR decoder & TOTP QR provisioning verification tests."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import List, Tuple

from lc_engine import db, org
from lc_engine.identity import local
from lc_engine.identity.qr import encode_qr_matrix


# ---------------------------------------------------------------------------
# Independent ISO/IEC 18004 QR Decoder (zero shared encoding logic)
# ---------------------------------------------------------------------------

_ISO_M_BLOCKS = {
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

_ISO_ALIGN = {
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


def _gf_pow(exp: int) -> int:
    val = 1
    for _ in range(exp % 255):
        val <<= 1
        if val & 0x100:
            val ^= 0x11D
    return val


def _gf_mul(a: int, b: int) -> int:
    res = 0
    while b:
        if b & 1:
            res ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return res


def _rs_syndromes(block_cw: List[int], ec_count: int) -> List[int]:
    """Evaluate codeword polynomial at alpha^0 .. alpha^(ec_count-1); all must be 0."""
    syndromes = []
    for i in range(ec_count):
        alpha_i = _gf_pow(i)
        acc = 0
        for coeff in block_cw:
            acc = _gf_mul(acc, alpha_i) ^ coeff
        syndromes.append(acc)
    return syndromes


def _verify_and_decode_qr(rows: List[str]) -> Tuple[int, int, str]:
    """Verify structural invariants, BCH codes, and RS syndromes, returning (version, mask, text)."""
    n = len(rows)
    assert n >= 21 and (n - 17) % 4 == 0, f"Invalid QR dimension {n}"
    version = (n - 17) // 4
    grid = [[1 if ch == "1" else 0 for ch in r] for r in rows]
    assert all(len(r) == n for r in rows), "Non-square QR matrix"

    # 1. Verify all 3 finder patterns (7x7) and separators
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(7):
            for dc in range(7):
                dist = max(abs(dr - 3), abs(dc - 3))
                exp = 1 if dist in (0, 1, 3) else 0
                assert grid[top + dr][left + dc] == exp, f"Bad finder at {(top+dr, left+dc)}"

    # 2. Verify dark module and timing patterns
    assert grid[4 * version + 9][8] == 1, "Dark module missing"
    for i in range(8, n - 8):
        assert grid[6][i] == (1 if i % 2 == 0 else 0), f"Bad horiz timing at {i}"
        assert grid[i][6] == (1 if i % 2 == 0 else 0), f"Bad vert timing at {i}"

    # 3. Read BOTH copies of 15-bit format info & verify BCH(15, 5)
    coords1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords2 = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    fmt1 = 0
    fmt2 = 0
    for r, c in coords1:
        fmt1 = (fmt1 << 1) | grid[r][c]
    for r, c in coords2:
        fmt2 = (fmt2 << 1) | grid[r][c]
    assert fmt1 == fmt2, f"Format info copies disagree: {fmt1:#x} vs {fmt2:#x}"
    unmasked_fmt = fmt1 ^ 0x5412
    rem = unmasked_fmt
    for shift in range(4, -1, -1):
        if rem & (1 << (10 + shift)):
            rem ^= 0x537 << shift
    assert rem == 0, f"Format info failed BCH(15,5) check: {fmt1:#x}"
    ec_bits = (unmasked_fmt >> 13) & 0b11
    mask_id = (unmasked_fmt >> 10) & 0b111
    assert ec_bits == 0b00, f"Expected EC Level M (00), got {ec_bits:02b}"

    # 4. For Version >= 7, read BOTH copies of 18-bit version info & verify BCH(18, 6)
    if version >= 7:
        v1 = 0
        v2 = 0
        for i in range(18):
            a = n - 11 + (i % 3)
            b = i // 3
            v1 |= grid[b][a] << i
            v2 |= grid[a][b] << i
        assert v1 == v2, f"Version info copies disagree: {v1:#x} vs {v2:#x}"
        assert (v1 >> 12) == version, f"Version mismatch: {v1 >> 12} vs {version}"
        vrem = v1
        for shift in range(5, -1, -1):
            if vrem & (1 << (12 + shift)):
                vrem ^= 0x1F25 << shift
        assert vrem == 0, f"Version info failed BCH(18,6): {v1:#x}"

    # 5. Mark function modules to extract data bits
    fn = [[False] * n for _ in range(n)]
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                if 0 <= top + dr < n and 0 <= left + dc < n:
                    fn[top + dr][left + dc] = True
    for i in range(n):
        fn[6][i] = True
        fn[i][6] = True
    for r, c in coords1 + coords2:
        fn[r][c] = True
    fn[4 * version + 9][8] = True
    centers = _ISO_ALIGN[version]
    if centers:
        lo, hi = centers[0], centers[-1]
        for rc in centers:
            for cc in centers:
                if (rc, cc) in ((lo, lo), (lo, hi), (hi, lo)):
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        dist = max(abs(dr), abs(dc))
                        exp = 1 if dist in (0, 2) else 0
                        assert grid[rc + dr][cc + dc] == exp, f"Bad alignment at {(rc+dr, cc+dc)}"
                        fn[rc + dr][cc + dc] = True
    if version >= 7:
        for i in range(18):
            a = n - 11 + (i % 3)
            b = i // 3
            fn[b][a] = True
            fn[a][b] = True

    mask_fns = [
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
        lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
        lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
        lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
    ]
    mfn = mask_fns[mask_id]

    bits: List[int] = []
    col = n - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        for row in (range(n - 1, -1, -1) if up else range(n)):
            for dc in (0, -1):
                c = col + dc
                if not fn[row][c]:
                    b = grid[row][c] ^ (1 if mfn(row, c) else 0)
                    bits.append(b)
        col -= 2
        up = not up

    total_data_cw, ec_cw, g1, g1d, g2, g2d = _ISO_M_BLOCKS[version]
    total_cw = g1 * (g1d + ec_cw) + g2 * (g2d + ec_cw)
    codewords = []
    for i in range(total_cw):
        val = 0
        for b in bits[i * 8 : (i + 1) * 8]:
            val = (val << 1) | b
        codewords.append(val)

    # 6. De-interleave data & EC blocks and verify EVERY block has zero RS syndromes!
    num_blocks = g1 + g2
    block_data_lens = [g1d] * g1 + [g2d] * g2
    data_blocks: List[List[int]] = [[] for _ in range(num_blocks)]
    ec_blocks: List[List[int]] = [[] for _ in range(num_blocks)]
    idx = 0
    for pos in range(max(block_data_lens)):
        for bi in range(num_blocks):
            if pos < block_data_lens[bi]:
                data_blocks[bi].append(codewords[idx])
                idx += 1
    for _ in range(ec_cw):
        for bi in range(num_blocks):
            ec_blocks[bi].append(codewords[idx])
            idx += 1
    assert idx == total_cw

    for bi in range(num_blocks):
        synds = _rs_syndromes(data_blocks[bi] + ec_blocks[bi], ec_cw)
        assert all(s == 0 for s in synds), f"Non-zero RS syndromes in block {bi}: {synds}"

    # 7. Decode Byte mode payload
    flat_data = [b for blk in data_blocks for b in blk]
    dbits = []
    for byte in flat_data:
        for shift in range(7, -1, -1):
            dbits.append((byte >> shift) & 1)

    def _read(pos: int, width: int) -> Tuple[int, int]:
        v = 0
        for b in dbits[pos : pos + width]:
            v = (v << 1) | b
        return v, pos + width

    mode, pos = _read(0, 4)
    assert mode == 0b0100, f"Expected Byte mode (0100), got {mode:04b}"
    count_width = 8 if version <= 9 else 16
    length, pos = _read(pos, count_width)
    raw = bytearray()
    for _ in range(length):
        byte_val, pos = _read(pos, 8)
        raw.append(byte_val)
    return version, mask_id, raw.decode("utf-8")


class TestTotpQrEncoder(unittest.TestCase):
    def test_roundtrip_decode_across_versions_1_through_14(self) -> None:
        cases = [
            "HELLO",  # Version 1
            "https://example.org/work",  # Version 2
            "A" * 50,  # Version 4 (multi-block)
            "B" * 95,  # Version 6 (4 blocks)
            local.build_otpauth_uri("josh", local.generate_totp_secret()),  # Version 8 (with Version Info!)
            local.build_otpauth_uri("alex.engineer@corp.example.com", local.generate_totp_secret()),  # Version 9
            "C" * 200,  # Version 10 (16-bit byte count!)
            "D" * 280,  # Version 12 (6+2 asymmetric blocks)
            "E" * 355,  # Version 14 (4 alignment centers + 3 remainder bits)
        ]
        seen_versions = set()
        for payload in cases:
            rows = encode_qr_matrix(payload)
            ver, mask_id, decoded = _verify_and_decode_qr(rows)
            self.assertEqual(decoded, payload)
            self.assertIn(mask_id, range(8))
            seen_versions.add(ver)
        self.assertIn(1, seen_versions)
        self.assertTrue(any(v >= 7 for v in seen_versions))
        self.assertTrue(any(v >= 10 for v in seen_versions))
        self.assertIn(14, seen_versions)

    def test_rejects_empty_or_oversized_payload(self) -> None:
        with self.assertRaises(ValueError):
            encode_qr_matrix("")
        with self.assertRaises(ValueError):
            encode_qr_matrix("x" * 400)

    def test_begin_totp_setup_returns_scannable_qr_matching_otpauth_uri(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conn = db.init_db(db.get_connection(Path(td) / "qr.db"))
            try:
                user = org.create_user(
                    conn,
                    display_name="Alex Engineer",
                    email="alex@corp.example",
                    username="alex.eng",
                    password="correct horse battery staple",
                )
                setup = local.begin_totp_setup(conn, user["id"])
                self.assertIn("qr_rows", setup)
                self.assertIn("qr_size", setup)
                self.assertEqual(setup["qr_size"], len(setup["qr_rows"]))
                ver, _, decoded_uri = _verify_and_decode_qr(setup["qr_rows"])
                self.assertEqual(decoded_uri, setup["otpauth_uri"])
                self.assertTrue(decoded_uri.startswith("otpauth://totp/WorkCurriculum:alex.eng?"))
                self.assertIn(f"secret={setup['secret']}", decoded_uri)
                self.assertGreaterEqual(ver, 7)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
