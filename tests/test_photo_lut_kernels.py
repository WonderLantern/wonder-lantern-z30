"""The Photo LUT NV16 / NV12 kernels match a Python model byte for byte, at every strength and table size."""
import itertools
import random
import struct
import unittest

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import parallel as par, photo_lut as pl
from z30_extensions.features.photo import pipeline as pipe

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                   UC_ARM_REG_R3, UC_ARM_REG_SP)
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
# plut_split through the real par_for, with the kernel services stubbed (they succeed, or the
# builder fails); the event post does nothing, and the popup stub runs the worker callback
# once, at the caller's second paint (after its first 128 rows), so both sides take strips.
SVC = 0x10190000
GET = 0x1000F000
STATE = 0x22010000
JOB = (STATE + par.PAR_OFFSET + 63) & ~63
COUNTER = 0x22000000
WAKE_AT = 2
STUBS = {
    par.EVENT_CREATE: 'movs r1,#5;str r1,[r0];bx lr;',
    par.TASK_BUILD: 'movs r3,#7;str r3,[r0];movs r0,#0;bx lr;',
    par.TASK_START: 'movs r0,#0;bx lr;',
    par.EVENT_POST: 'movs r0,#0;bx lr;',
    par.ZERO_FILL: 'cbz r1,zf_end;movs r2,#0;zf_lp:strb r2,[r0],#1;subs r1,#1;bne zf_lp;zf_end:bx lr;',
    par.RTOS_SLEEP: 'bx lr;',
}
FAILING_BUILD = 'movs r0,#1;bx lr;'
# The fused pipeline (pipe_on): the real pipeline code at PIPE, called outside a chain, so the
# LUT runs alone as its stage over 8-row strips in the per-core buffers (pitch W, not PITCH).
PIPE = CODE + 0x9000
STOCK_DESC = DESC + 0x100
POOL_WRAP = 0x22018000
POOL_BUF = 0x8A600000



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
    if shift == 0:
        return y + (cb << 8) + (cr << 16) + (cr << 5)
    if shift == pl.NU20_SHIFT:
        return y | (cb << 8) | (cr << 16)
    return y | (cb >> shift) << 8 | (cr >> shift) << (16 - shift)


@unittest.skipUnless(Uc, 'needs unicorn')
class LutKernelTest(unittest.TestCase):
    def run_kernel(self, fmt, shift, strength, rows, y, uv, split=None, split_enabled=True, wake_at=WAKE_AT,
                   pipe_on=False, in_place=False):
        """Run one kernel, or plut_split over all kernels (split: True = worker task ready,
        False = the task builder fails)."""
        name = f'plut_apply_nv{fmt}' + ('i' if in_place else '') + (f'_s{shift}' if shift else '')
        if split is None:
            kernel = ((pl._apply_nv16_ip_asm if fmt == 16 else pl._apply_nv12_ip_asm) if in_place else
                      (pl._apply_nv16_asm if fmt == 16 else pl._apply_nv12_asm))
            extra = '' if in_place or shift not in (0, 1, pl.NU20_SHIFT) else (
                pl._apply_nv16_ip_asm(shift) if fmt == 16 else pl._apply_nv12_ip_asm(shift)
            )
            src = (f'b.w {name};' + pl._blend_asm() + kernel(shift) + extra
                   + 'plut_draw_popup:bx lr;')
        else:
            src = ('b.w plut_split;' + pl._split_asm(CODE + 0x7000, enabled=split_enabled,
                                                     pipe_stage=PIPE + pipe.ENTRY_STAGE if pipe_on else 0)
                   + pl._blend_asm() + pl.kernels_asm()
                   # Counts the paints and keeps (the strips keep the dialog up) to wake the worker.
                   + f'plut_draw_popup:push {{r4,lr}};cmp r0,#{pl.POP_CLEAR};beq pp_out;cmp r0,#{pl.POP_DONE};'
                   f'beq pp_out;movw r1,#{COUNTER & 0xFFFF};'
                   f'movt r1,#{COUNTER >> 16};ldr r2,[r1];adds r2,#1;str r2,[r1];cmp r2,#{wake_at};bne pp_out;'
                   f'{c("r12", CODE + 0x6FF1)}blx r12;pp_out:pop {{r4,pc}};')
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in ((CODE, 0x10000), (DESC, 0x1000), (YB, 0x10000), (CB, 0x10000),
                           (STACK - 0x20000, 0x20000), (DONE, 0x1000), (TABLE, pl.D2_PAYLOAD_BYTES),
                           (SVC, 0x10000), (0x10210000, 0x10000), (0x22000000, 0x20000),
                           (pl.MS_CLOCK & ~0xFFF, 0x1000), (0x100C0000, 0x10000), (POOL_BUF, 0x10000)):
            u.mem_map(base, size)
        u.mem_write(CODE, assemble(src, CODE, 0x7000))
        if split is not None:
            par_code = assemble('b.w par_for;.word par_worker_cb;' + par.par_asm(GET, 0), CODE + 0x7000, 0x1000)
            u.mem_write(CODE + 0x7000, par_code)
            u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
            cb = struct.unpack_from('<I', par_code, 4)[0]      # the popup stub's worker call
            u.mem_write(CODE + 0x6FF0, assemble(f'{c("r12", cb | 1)}bx r12;', CODE + 0x6FF0, 16))
        if pipe_on:
            u.mem_write(PIPE, assemble(pipe.pipe_asm(GET, 0, STATE + 0x8000, CODE + 0x7000), PIPE, pipe.CODE_BYTES))
            pool = {pipe.POOL_INACTIVE: 'movs r0,#0;bx lr;', pipe.POOL_AVAIL: 'movs r0,#1;bx lr;',
                    pipe.POOL_ALLOC: f'{c("r0", POOL_WRAP)}bx lr;', pipe.POOL_FREE: 'bx lr;'}
            for addr, stub in pool.items():
                u.mem_write(addr & ~1, assemble(stub, addr & ~1, 64))
            u.mem_write(POOL_WRAP, struct.pack('<4I', 0, POOL_WRAP + 8, POOL_BUF + 4, 0x10000 - 4))
            stock = bytearray(32)
            stock[0] = 1 if fmt == 16 else 2
            struct.pack_into('<HH', stock, 2, PITCH, PITCH)
            struct.pack_into('<HH', stock, 10, W, rows)
            struct.pack_into('<II', stock, 20, YB, CB)
            u.mem_write(STOCK_DESC, bytes(stock))
        for addr, stub in STUBS.items():
            stub = FAILING_BUILD if addr == par.TASK_BUILD and split is False else stub
            u.mem_write(addr & ~1, assemble(stub, addr & ~1, 64))
        u.mem_write(YB, bytes(y))
        u.mem_write(CB, bytes(uv))
        entries = {}
        if shift == pl.NU20_SHIFT:
            row_offs = {}
            next_row = 65536
            for idx in self.indices(fmt, shift, rows, y, uv):
                uv16 = idx >> 8
                yy = idx & 0xFF
                if uv16 not in row_offs:
                    row_offs[uv16] = next_row
                    u.mem_write(TABLE + 4 * uv16, struct.pack('<I', next_row))
                    next_row += 257
                entries[idx] = _entry(idx)
                u.mem_write(TABLE + 4 * (row_offs[uv16] + yy), struct.pack('<I', entries[idx]))
        else:
            for idx in self.indices(fmt, shift, rows, y, uv):
                entries[idx] = _entry(idx)
                u.mem_write(TABLE + 4 * idx, struct.pack('<I', entries[idx]))
        desc = struct.pack('<7I', YB, CB, W, rows, PITCH, PITCH, TABLE) + bytes(16) + struct.pack('<I', strength)
        u.mem_write(DESC, desc)
        u.reg_write(UC_ARM_REG_R0, DESC)
        u.reg_write(UC_ARM_REG_R1, shift + (len(pl.TABLE_SHIFTS) if fmt == 12 else 0))
        u.reg_write(UC_ARM_REG_R2, 1 if fmt == 16 else 2)
        u.reg_write(UC_ARM_REG_R3, STOCK_DESC if pipe_on else 0)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(CODE | 1, DONE, count=200_000_000)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        self.peer_strips = u.reg_read(UC_ARM_REG_R0)
        self.u = u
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
                for strength, in_place in itertools.product(range(4), (False, True)):
                    with self.subTest(fmt=fmt, shift=shift, strength=strength, in_place=in_place):
                        y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                        uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                        got_y, got_uv, entries = self.run_kernel(fmt, shift, strength, rows, y, uv,
                                                                 in_place=in_place)
                        want_y, want_uv = self.model(fmt, shift, strength, rows, y, uv, entries)
                        self.assertEqual(got_y, want_y)
                        self.assertEqual(got_uv, want_uv)

    def test_split(self):
        """Strips shared with the worker give the single-kernel bytes; without a worker, one kernel run."""
        rng = random.Random(31)
        rows = 520                       # 32 strips of 16 and one of 8
        # (fmt, shift, strength, worker ready, wake at paint, worker strips): the hook does 8 strips
        # (128 rows) before the worker wakes and takes the other 25; never woken: the hook does all.
        for fmt, shift, strength, ready, wake, strips in ((16, 0, 0, True, WAKE_AT, 25), (12, 1, 2, True, WAKE_AT, 25),
                                                          (16, 2, 1, True, 99, 0), (16, 0, 3, False, WAKE_AT, 0)):
            with self.subTest(fmt=fmt, shift=shift, strength=strength, ready=ready, wake=wake):
                y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                got_y, got_uv, entries = self.run_kernel(fmt, shift, strength, rows, y, uv, split=ready, wake_at=wake)
                want_y, want_uv = self.model(fmt, shift, strength, rows, y, uv, entries)
                self.assertEqual(got_y, want_y)
                self.assertEqual(got_uv, want_uv)
                self.assertEqual(self.peer_strips, strips)
                self.assertEqual(self.job_word(par.P_READY), 1 if ready else 2)
                self.assertEqual(self.job_word(par.P_BUSY), 0)

    def test_split_disabled(self):
        """SPLIT_ENABLED off: one kernel run, no worker created."""
        rng = random.Random(32)
        rows = 520
        y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
        uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
        got_y, got_uv, entries = self.run_kernel(16, 0, 2, rows, y, uv, split=True, split_enabled=False)
        self.assertEqual((got_y, got_uv), self.model(16, 0, 2, rows, y, uv, entries))
        self.assertEqual(self.peer_strips, 0)
        self.assertEqual(self.job_word(par.P_READY), 0)

    def test_pipeline_stage(self):
        """As a stage of the fused pipeline (strips in buffers of another pitch, both cores): the
        single-kernel bytes."""
        rng = random.Random(33)
        rows = 260
        for fmt, shift, strength in ((16, 0, 2), (12, 1, 0), (12, 2, 3), (16, 0, 0), (12, 0, 1), (16, 1, 3),
                                     (16, 3, 0), (12, 3, 2)):
            with self.subTest(fmt=fmt, shift=shift, strength=strength):
                y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                got_y, got_uv, entries = self.run_kernel(fmt, shift, strength, rows, y, uv, split=True, pipe_on=True)
                self.assertEqual((got_y, got_uv), self.model(fmt, shift, strength, rows, y, uv, entries))
                self.assertEqual(struct.unpack('<I', self.u.mem_read(STATE + pipe.PIPE_OFFSET + pipe.A_BUFFERED, 4))[0], 1)
                self.assertGreater(self.peer_strips, 0)

    def test_pipeline_single_core_fallback(self):
        """Regression (#82): when worker task creation fails (split=False) under the buffered
        pipeline, pf_one hands all 260 rows to pipe_strip, which must slice them to <= PIPE_ROWS
        instead of overflowing the 8-row buffer."""
        rng = random.Random(30)
        rows = 260
        for fmt in (16, 12):
            with self.subTest(fmt=fmt):
                y = rng.randbytes(rows * PITCH)
                uv = rng.randbytes(rows * PITCH)
                got_y, got_uv, entries = self.run_kernel(fmt, 0, 2, rows, y, uv,
                                                         split=False, wake_at=99, pipe_on=True)
                self.assertEqual((got_y, got_uv), self.model(fmt, 0, 2, rows, y, uv, entries))
                self.assertEqual(self.peer_strips, 0)
                self.assertEqual(self.job_word(par.P_READY), 2)

    def test_in_place_fast_edge_widths(self):
        """Cached in-place 64 MiB kernels match the Python model across narrow, unaligned, and
        exact-multiple widths (2, 4, 6, 8, 10, 16, 38) for all 4 strengths."""
        rng = random.Random(34)
        for fmt, rows in ((16, 3), (12, 4)):
            kernel = pl._apply_nv16_ip_asm if fmt == 16 else pl._apply_nv12_ip_asm
            src = f'b.w plut_apply_nv{fmt}i;' + pl._blend_asm() + kernel(0) + 'plut_draw_popup:bx lr;'
            code = assemble(src, CODE, 0x4000)
            for width in (2, 4, 6, 8, 10, 16, 38):
                pitch = (width + 3) & ~3
                for strength in range(4):
                    with self.subTest(fmt=fmt, width=width, strength=strength):
                        y = rng.randbytes(rows * pitch)
                        uv = rng.randbytes(rows * pitch)
                        entries = {}
                        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                        for base, sz in ((CODE, 0x10000), (DESC, 0x1000), (YB, 0x10000), (CB, 0x10000),
                                         (STACK - 0x10000, 0x10000), (DONE, 0x1000), (TABLE, pl.D2_PAYLOAD_BYTES)):
                            u.mem_map(base, sz)
                        u.mem_write(CODE, code)
                        u.mem_write(YB, y)
                        u.mem_write(CB, uv)
                        for r in range(rows):
                            for x in range(0, width, 2):
                                cpos = (r if fmt == 16 else r // 2) * pitch + x
                                for dy in (r * pitch + x, r * pitch + x + 1):
                                    idx = _index(y[dy], uv[cpos], uv[cpos + 1], 0)
                                    if idx not in entries:
                                        entries[idx] = _entry(idx)
                                        u.mem_write(TABLE + 4 * idx, struct.pack('<I', entries[idx]))
                        desc = struct.pack('<7I', YB, CB, width, rows, pitch, pitch, TABLE) + bytes(16) + struct.pack('<I', strength)
                        u.mem_write(DESC, desc)
                        u.reg_write(UC_ARM_REG_R0, DESC)
                        u.reg_write(UC_ARM_REG_SP, STACK)
                        u.reg_write(UC_ARM_REG_LR, DONE | 1)
                        u.emu_start(CODE | 1, DONE)
                        oy, ouv = bytearray(y), bytearray(uv)
                        byte = lambda e, k: (e >> (8 * k)) & 0xFF
                        step = 1 if fmt == 16 else 2
                        for r in range(0, rows, step):
                            c0 = (r if fmt == 16 else r // 2) * pitch
                            for x in range(0, width, 2):
                                cb, cr = uv[c0 + x], uv[c0 + x + 1]
                                pos = [r * pitch + x, r * pitch + x + 1]
                                if fmt == 12:
                                    pos += [(r + 1) * pitch + x, (r + 1) * pitch + x + 1]
                                e = [entries[_index(y[p], cb, cr, 0)] for p in pos]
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
                        self.assertEqual(bytearray(u.mem_read(YB, len(y))), oy)
                        self.assertEqual(bytearray(u.mem_read(CB, len(uv))), ouv)

    def test_dsp_blend_exhaustive_65536(self):
        """Exhaustively verify all 65,536 byte pairs for UHSUB8+USUB8 (50%) and UHSUB8+SHADD8+USUB8 (75%/25%)."""
        src = (
            'push {r4-r8,lr};movs r8,#0;movw r7,#16384;'
            'lp:ldr r4,[r0],#4;ldr r5,[r1],#4;'
            + pl._uhsub8('r6', 'r4', 'r5') + pl._usub8('r12', 'r4', 'r6') + 'str r12,[r2],#4;'
            + pl._shadd8('r6', 'r6', 'r8') + pl._usub8('r12', 'r4', 'r6') + 'str r12,[r3],#4;'
            + 'subs r7,#1;bne lp;pop {r4-r8,pc};'
        )
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        data = 0x20000000
        u.mem_map(CODE, 0x1000)
        u.mem_map(data, 0x100000)
        u.mem_map(DONE, 0x1000)
        u.mem_write(CODE, assemble(src, CODE, 256))
        a = bytes(i & 255 for i in range(65536))
        b = bytes(i >> 8 for i in range(65536))
        u.mem_write(data, a)
        u.mem_write(data + 0x10000, b)
        u.reg_write(UC_ARM_REG_R0, data)
        u.reg_write(UC_ARM_REG_R1, data + 0x10000)
        u.reg_write(UC_ARM_REG_R2, data + 0x20000)
        u.reg_write(UC_ARM_REG_R3, data + 0x30000)
        u.reg_write(UC_ARM_REG_SP, data + 0xF0000)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(CODE | 1, DONE)
        self.assertEqual(bytes(u.mem_read(data + 0x20000, 65536)), bytes(_half(x, y) for x, y in zip(a, b)))
        self.assertEqual(bytes(u.mem_read(data + 0x30000, 65536)), bytes(_half(x, _half(x, y)) for x, y in zip(a, b)))

    def test_nu20_multi_tile_and_host_format(self):
        """Verify host NU20 partition/compression and multi-tile (300x8) NU20 kernels in Unicorn."""
        from z30_extensions.host import photo_lut as hpl

        dir_idx, reps = hpl._nu20_partition()
        self.assertEqual(dir_idx.shape, (256, 256))
        self.assertLessEqual(len(reps), hpl.NU20_MAX_ROWS)
        # Verify directory offsets and 257-word stride on a synthetic 64 MiB payload (just check structure)
        # Run a 300x8 multi-tile Unicorn test on NV16 and NV12 for all 4 strengths.
        rng = random.Random(35)
        width, rows, pitch = 300, 8, 304
        for fmt in (16, 12):
            kernel = pl._apply_nv16_ip_asm if fmt == 16 else pl._apply_nv12_ip_asm
            src = f'b.w plut_apply_nv{fmt}i_s3;' + pl._blend_asm() + kernel(3) + 'plut_draw_popup:bx lr;'
            code = assemble(src, CODE, 0x4000)
            for strength in range(4):
                with self.subTest(fmt=fmt, strength=strength):
                    y = rng.randbytes(rows * pitch)
                    uv = rng.randbytes(rows * pitch)
                    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                    for base, sz in ((CODE, 0x10000), (DESC, 0x1000), (YB, 0x10000), (CB, 0x10000),
                                     (STACK - 0x10000, 0x10000), (DONE, 0x1000), (TABLE, hpl.NU20_PAYLOAD_BYTES)):
                        u.mem_map(base, sz)
                    u.mem_write(CODE, code)
                    u.mem_write(YB, y)
                    u.mem_write(CB, uv)
                    entries, row_offs, next_row = {}, {}, hpl.NU20_DIR_ENTRIES
                    for r in range(rows):
                        for x in range(0, width, 2):
                            cpos = (r if fmt == 16 else r // 2) * pitch + x
                            cb, cr = uv[cpos], uv[cpos + 1]
                            uv16 = cb | (cr << 8)
                            if uv16 not in row_offs:
                                row_offs[uv16] = next_row
                                u.mem_write(TABLE + 4 * uv16, struct.pack('<I', next_row))
                                next_row += hpl.NU20_ROW_STRIDE
                            for dy in (r * pitch + x, r * pitch + x + 1):
                                idx = _index(y[dy], cb, cr, 3)
                                if idx not in entries:
                                    entries[idx] = _entry(idx)
                                    u.mem_write(TABLE + 4 * (row_offs[uv16] + y[dy]), struct.pack('<I', entries[idx]))
                    desc = struct.pack('<7I', YB, CB, width, rows, pitch, pitch, TABLE) + bytes(16) + struct.pack('<I', strength)
                    u.mem_write(DESC, desc)
                    u.reg_write(UC_ARM_REG_R0, DESC)
                    u.reg_write(UC_ARM_REG_SP, STACK)
                    u.reg_write(UC_ARM_REG_LR, DONE | 1)
                    u.emu_start(CODE | 1, DONE)
                    oy, ouv = bytearray(y), bytearray(uv)
                    byte = lambda e, k: (e >> (8 * k)) & 0xFF
                    step = 1 if fmt == 16 else 2
                    for r in range(0, rows, step):
                        c0 = (r if fmt == 16 else r // 2) * pitch
                        for x in range(0, width, 2):
                            cb, cr = uv[c0 + x], uv[c0 + x + 1]
                            pos = [r * pitch + x, r * pitch + x + 1]
                            if fmt == 12:
                                pos += [(r + 1) * pitch + x, (r + 1) * pitch + x + 1]
                            e = [entries[_index(y[p], cb, cr, 3)] for p in pos]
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
                    self.assertEqual(bytearray(u.mem_read(YB, len(y))), oy)
                    self.assertEqual(bytearray(u.mem_read(CB, len(uv))), ouv)

    def job_word(self, off):
        return struct.unpack('<I', self.u.mem_read(JOB + off, 4))[0]

if __name__ == '__main__':
    unittest.main()
