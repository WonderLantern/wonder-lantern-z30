"""The Photo LUT NV16 / NV12 kernels match a Python model byte for byte, at every strength and table size."""
import random
import struct
import unittest

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import photo_lut as pl

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

CODE = 0x10000000
DESC = 0x20000000
YB, CB = 0x20100000, 0x20200000
TABLE = 0x40000000
STACK = 0x21000000
DONE = 0x30000000
W = 72              # two 32-pixel bursts and an 8-pixel tail
PITCH = 96


def _half(a, b):
    return (a + b + 1) >> 1


def _blend(orig, lut, strength):
    if strength == 0:
        return lut
    mid = _half(orig, lut)
    return {1: _half(lut, mid), 2: mid, 3: _half(orig, mid)}[strength]


def _entry(index):
    """A table entry: Y, Cb, Cr bytes from a hash of the index, top byte junk."""
    h = (index * 2654435761) & 0xFFFFFFFF
    return h ^ (h >> 13)


def _index(y, cb, cr, shift):
    return y | (cb >> shift) << 8 | (cr >> shift) << (16 - shift)


@unittest.skipUnless(Uc, 'needs unicorn')
class LutKernelTest(unittest.TestCase):
    def run_kernel(self, fmt, shift, strength, rows, y, uv):
        name = f'plut_apply_nv{fmt}' + (f'_s{shift}' if shift else '')
        src = (f'b.w {name};' + pl._blend_asm()
               + (pl._apply_nv16_asm(shift) if fmt == 16 else pl._apply_nv12_asm(shift))
               + 'plut_draw_popup:bx lr;')
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in ((CODE, 0x10000), (DESC, 0x1000), (YB, 0x10000), (CB, 0x10000),
                           (STACK - 0x10000, 0x10000), (DONE, 0x1000), (TABLE, 0x4000000)):
            u.mem_map(base, size)
        u.mem_write(CODE, assemble(src, CODE, 0x4000))
        u.mem_write(YB, bytes(y))
        u.mem_write(CB, bytes(uv))
        entries = {}
        for idx in self.indices(fmt, shift, rows, y, uv):
            entries[idx] = _entry(idx)
            u.mem_write(TABLE + 4 * idx, struct.pack('<I', entries[idx]))
        desc = struct.pack('<7I', YB, CB, W, rows, PITCH, PITCH, TABLE) + bytes(16) + struct.pack('<I', strength)
        u.mem_write(DESC, desc)
        u.reg_write(UC_ARM_REG_R0, DESC)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(CODE | 1, DONE, count=2_000_000)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        return bytearray(u.mem_read(YB, len(y))), bytearray(u.mem_read(CB, len(uv))), entries

    @staticmethod
    def indices(fmt, shift, rows, y, uv):
        out = set()
        for r in range(rows):
            for x in range(0, W, 2):
                c = (r if fmt == 16 else r // 2) * PITCH + x
                for dy in (r * PITCH + x, r * PITCH + x + 1):
                    out.add(_index(y[dy], uv[c], uv[c + 1], shift))
        return out

    @staticmethod
    def model(fmt, shift, strength, rows, y, uv, entries):
        oy, ouv = bytearray(y), bytearray(uv)
        byte = lambda e, k: (e >> (8 * k)) & 0xFF
        step = 1 if fmt == 16 else 2
        for r in range(0, rows, step):
            c0 = (r if fmt == 16 else r // 2) * PITCH
            for x in range(0, W, 2):
                cb, cr = uv[c0 + x], uv[c0 + x + 1]
                pos = [r * PITCH + x, r * PITCH + x + 1]
                if fmt == 12:
                    pos += [(r + 1) * PITCH + x, (r + 1) * PITCH + x + 1]
                e = [entries[_index(y[p], cb, cr, shift)] for p in pos]
                for p, ent in zip(pos, e):
                    oy[p] = _blend(y[p], byte(ent, 0), strength)
                if fmt == 16:
                    ncb = _half(byte(e[0], 1), byte(e[1], 1))
                    ncr = _half(byte(e[0], 2), byte(e[1], 2))
                else:
                    ncb = (sum(byte(v, 1) for v in e) + 2) >> 2
                    ncr = (sum(byte(v, 2) for v in e) + 2) >> 2
                ouv[c0 + x] = _blend(cb, ncb, strength)
                ouv[c0 + x + 1] = _blend(cr, ncr, strength)
        return oy, ouv

    def test_kernels(self):
        rng = random.Random(30)
        for fmt, rows in ((16, 3), (12, 4)):
            for shift in pl.TABLE_SHIFTS:
                for strength in range(4):
                    with self.subTest(fmt=fmt, shift=shift, strength=strength):
                        y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                        uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                        got_y, got_uv, entries = self.run_kernel(fmt, shift, strength, rows, y, uv)
                        want_y, want_uv = self.model(fmt, shift, strength, rows, y, uv, entries)
                        self.assertEqual(got_y, want_y)
                        self.assertEqual(got_uv, want_uv)


if __name__ == '__main__':
    unittest.main()
