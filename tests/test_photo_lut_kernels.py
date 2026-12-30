# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The Photo LUT NV16 / NV12 kernels (DLTP: Q16 layout, inverted chroma) match a Python model byte for
byte, at every strength."""
import random
import struct
import unittest
from unittest.mock import patch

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
    """A table entry as the camera holds it, [Y, pad, ~Cb, ~Cr], from a hash of the index (the pad junk)."""
    h = (index * 2654435761) & 0xFFFFFFFF
    return h ^ (h >> 13)


def _index(y, cb, cr):
    """Word of (Y, Cb, Cr) in the Q16 layout, from the pool."""
    return (cr ^ 128) * (pl.D2_PLANE_STRIDE // 4) + cb * 256 + cb // 8 + y


def _ycc(e):
    """(Y, Cb, Cr) of an entry."""
    return e & 0xFF, 255 - ((e >> 16) & 0xFF), 255 - (e >> 24)


def _model(fmt, strength, rows, width, pitch, y, uv, entries):
    oy, ouv = bytearray(y), bytearray(uv)
    for r in range(0, rows, 1 if fmt == 16 else 2):
        c0 = (r if fmt == 16 else r // 2) * pitch
        for x in range(0, width, 2):
            cb, cr = uv[c0 + x], uv[c0 + x + 1]
            pos = [r * pitch + x, r * pitch + x + 1]
            if fmt == 12:
                pos += [(r + 1) * pitch + x, (r + 1) * pitch + x + 1]
            e = [_ycc(entries[_index(y[p], cb, cr)]) for p in pos]
            for p, ent in zip(pos, e):
                oy[p] = _blend(y[p], ent[0], strength)
            if fmt == 16:
                ncb, ncr = _half(e[0][1], e[1][1]), _half(e[0][2], e[1][2])
            else:
                ncb = (sum(v[1] for v in e) + 2) >> 2
                ncr = (sum(v[2] for v in e) + 2) >> 2
            ouv[c0 + x] = _blend(cb, ncb, strength)
            ouv[c0 + x + 1] = _blend(cr, ncr, strength)
    return oy, ouv


def _fill(u, fmt, rows, width, pitch, y, uv):
    """Write the entries the image uses; returns {word: entry}."""
    entries = {}
    for r in range(rows):
        for x in range(0, width, 2):
            c = (r if fmt == 16 else r // 2) * pitch + x
            for dy in (r * pitch + x, r * pitch + x + 1):
                idx = _index(y[dy], uv[c], uv[c + 1])
                if idx not in entries:
                    entries[idx] = _entry(idx)
                    u.mem_write(TABLE + 4 * idx, struct.pack('<I', entries[idx]))
    return entries


@unittest.skipUnless(Uc, 'needs unicorn')
class LutKernelTest(unittest.TestCase):
    def run_kernel(self, fmt, strength, rows, y, uv, split=None, split_enabled=True, wake_at=WAKE_AT,
                   pipe_on=False, pool_ok=True):
        """Run one kernel, or plut_split over both kernels (split: True = worker task ready,
        False = the task builder fails)."""
        if split is None:
            src = f'b.w plut_apply_nv{fmt};' + pl._blend_asm() + pl.kernels_asm() + 'plut_draw_popup:bx lr;'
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
            pool = {pipe.POOL_INACTIVE: 'movs r0,#0;bx lr;', pipe.POOL_AVAIL: f'movs r0,#{int(pool_ok)};bx lr;',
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
        entries = _fill(u, fmt, rows, W, PITCH, y, uv)
        desc = struct.pack('<7I', YB, CB, W, rows, PITCH, PITCH, TABLE) + bytes(16) + struct.pack('<I', strength)
        u.mem_write(DESC, desc)
        u.reg_write(UC_ARM_REG_R0, DESC)
        u.reg_write(UC_ARM_REG_R1, 1 if fmt == 12 else 0)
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
    def model(fmt, strength, rows, y, uv, entries):
        return _model(fmt, strength, rows, W, PITCH, y, uv, entries)

    def test_kernels(self):
        rng = random.Random(30)
        for fmt, rows in ((16, 3), (12, 4)):
            for strength in range(4):
                with self.subTest(fmt=fmt, strength=strength):
                    y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                    uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                    got_y, got_uv, entries = self.run_kernel(fmt, strength, rows, y, uv)
                    want_y, want_uv = self.model(fmt, strength, rows, y, uv, entries)
                    self.assertEqual(got_y, want_y)
                    self.assertEqual(got_uv, want_uv)

    def test_split(self):
        """Strips shared with the worker give the single-kernel bytes; without a worker, one kernel run."""
        rng = random.Random(31)
        rows = 520                       # 32 strips of 16 and one of 8
        # (fmt, strength, worker ready, wake at paint, worker strips): the hook does 8 strips
        # (128 rows) before the worker wakes and takes the other 25; never woken: the hook does all.
        for fmt, strength, ready, wake, strips in ((16, 0, True, WAKE_AT, 25), (12, 2, True, WAKE_AT, 25),
                                                   (16, 1, True, 99, 0), (16, 3, False, WAKE_AT, 0)):
            with self.subTest(fmt=fmt, strength=strength, ready=ready, wake=wake):
                y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                got_y, got_uv, entries = self.run_kernel(fmt, strength, rows, y, uv, split=ready, wake_at=wake)
                want_y, want_uv = self.model(fmt, strength, rows, y, uv, entries)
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
        got_y, got_uv, entries = self.run_kernel(16, 2, rows, y, uv, split=True, split_enabled=False)
        self.assertEqual((got_y, got_uv), self.model(16, 2, rows, y, uv, entries))
        self.assertEqual(self.peer_strips, 0)
        self.assertEqual(self.job_word(par.P_READY), 0)

    def test_pipeline_stage(self):
        """As a stage of the fused pipeline (strips in buffers of another pitch, both cores): the
        single-kernel bytes."""
        rng = random.Random(33)
        rows = 260
        for fmt, strength in ((16, 2), (12, 0), (12, 3), (16, 0), (12, 1), (16, 3)):
            with self.subTest(fmt=fmt, strength=strength):
                y = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                uv = bytes(rng.randrange(256) for _ in range(rows * PITCH))
                got_y, got_uv, entries = self.run_kernel(fmt, strength, rows, y, uv, split=True, pipe_on=True)
                self.assertEqual((got_y, got_uv), self.model(fmt, strength, rows, y, uv, entries))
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
                got_y, got_uv, entries = self.run_kernel(fmt, 2, rows, y, uv,
                                                         split=False, wake_at=99, pipe_on=True)
                self.assertEqual((got_y, got_uv), self.model(fmt, 2, rows, y, uv, entries))
                self.assertEqual(self.peer_strips, 0)
                self.assertEqual(self.job_word(par.P_READY), 2)

    def test_pipeline_tall_strips(self):
        """Not buffered (the pool refuses) over an image of pipeline.MAIN_ROWS rows or more, the LUT
        alone takes PIPE_ROWS_TALL-row strips (MAIN_ROWS lowered to fit the test image); buffered,
        or on a smaller image, PIPE_ROWS."""
        rng = random.Random(36)
        rows = 260
        main_rows = pipe.MAIN_ROWS
        try:
            for fmt, strength, pool_ok, low, want in ((16, 0, False, True, pipe.PIPE_ROWS_TALL),
                                                      (12, 0, False, True, pipe.PIPE_ROWS_TALL),
                                                      (16, 2, False, True, pipe.PIPE_ROWS_TALL),
                                                      (16, 0, True, True, pipe.PIPE_ROWS),
                                                      (16, 0, False, False, pipe.PIPE_ROWS)):
                pipe.MAIN_ROWS = 64 if low else main_rows
                with self.subTest(fmt=fmt, strength=strength, pool_ok=pool_ok, low=low):
                    y = rng.randbytes(rows * PITCH)
                    uv = rng.randbytes(rows * PITCH)
                    got_y, got_uv, entries = self.run_kernel(fmt, strength, rows, y, uv, split=True,
                                                             pipe_on=True, pool_ok=pool_ok)
                    self.assertEqual((got_y, got_uv), self.model(fmt, strength, rows, y, uv, entries))
                    word = lambda off: struct.unpack('<I', self.u.mem_read(STATE + pipe.PIPE_OFFSET + off, 4))[0]
                    self.assertEqual(word(pipe.A_BUFFERED), int(pool_ok))
                    self.assertEqual(word(pipe.A_STRIP), want)
                    self.assertGreater(self.peer_strips, 0)
        finally:
            pipe.MAIN_ROWS = main_rows

    def run_alone(self, fmt, word, rows, width, pitch, y, uv, code, strength=None):
        """Run one kernel on its own; word is the descriptor's strength word (strength: its
        strength, when word carries more bits)."""
        strength = word if strength is None else strength
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        plane = (rows * pitch + 4095) & ~4095
        for base, sz in ((CODE, 0x10000), (DESC, 0x1000), (YB, plane), (CB, plane),
                         (STACK - 0x10000, 0x10000), (DONE, 0x1000), (TABLE, pl.D2_PAYLOAD_BYTES)):
            u.mem_map(base, sz)
        u.mem_write(CODE, code)
        u.mem_write(YB, y)
        u.mem_write(CB, uv)
        entries = _fill(u, fmt, rows, width, pitch, y, uv)
        desc = struct.pack('<7I', YB, CB, width, rows, pitch, pitch, TABLE) + bytes(16) + struct.pack('<I', word)
        u.mem_write(DESC, desc)
        u.reg_write(UC_ARM_REG_R0, DESC)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(CODE | 1, DONE)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        oy, ouv = _model(fmt, strength, rows, width, pitch, y, uv, entries)
        self.assertEqual(bytearray(u.mem_read(YB, len(y))), oy)
        self.assertEqual(bytearray(u.mem_read(CB, len(uv))), ouv)

    def test_edge_widths(self):
        """Narrow, unaligned and exact-multiple widths (2 .. 38) for all 4 strengths."""
        rng = random.Random(34)
        for fmt, rows in ((16, 3), (12, 4)):
            code = assemble(f'b.w plut_apply_nv{fmt};' + pl._blend_asm() + pl.kernels_asm()
                            + 'plut_draw_popup:bx lr;', CODE, 0x4000)
            for width in (2, 4, 6, 8, 10, 12, 14, 16, 20, 38):
                pitch = (width + 3) & ~3
                for strength in range(4):
                    with self.subTest(fmt=fmt, width=width, strength=strength):
                        self.run_alone(fmt, strength, rows, width, pitch, rng.randbytes(rows * pitch),
                                       rng.randbytes(rows * pitch), code)

    def test_multi_tile_and_extremes(self):
        """300 x 8 (three tiles of a strip) at every strength, and every chroma corner: Cb, Cr in
        {0, 1, 7, 8, 127, 128, 255} with entries at both ends of each byte."""
        rng = random.Random(35)
        width, rows = 300, 8
        # Pitch 304: NV16 100 % takes the LDRD fast path; 302 (rows not word-aligned) cannot.
        for fmt, pitch in ((16, 304), (16, 302), (12, 304)):
            code = assemble(f'b.w plut_apply_nv{fmt};' + pl._blend_asm() + pl.kernels_asm()
                            + 'plut_draw_popup:bx lr;', CODE, 0x4000)
            for strength in range(4):
                with self.subTest(fmt=fmt, pitch=pitch, strength=strength):
                    y = rng.randbytes(rows * pitch)
                    corners = (0, 1, 7, 8, 127, 128, 254, 255)
                    uv = bytearray(rng.randbytes(rows * pitch))
                    for i in range(0, len(uv), 2):
                        if rng.random() < 0.5:
                            uv[i], uv[i + 1] = rng.choice(corners), rng.choice(corners)
                    self.run_alone(fmt, strength, rows, width, pitch, y, bytes(uv), code)

    def test_fast_tile_loop_and_pld(self):
        """NV16 100 %: tiles whose width is a multiple of 64 run the whole-tile loop, with PLD
        (strength word bit 8) or without, and give the same bytes; bit 8 is ignored elsewhere."""
        rng = random.Random(37)
        code = {fmt: assemble(f'b.w plut_apply_nv{fmt};' + pl._blend_asm() + pl.kernels_asm()
                              + 'plut_draw_popup:bx lr;', CODE, 0x8000) for fmt in (16, 12)}
        for fmt, width, rows, pitch, word in ((16, 320, 9, 320, 0), (16, 320, 9, 320, 0x100),
                                              (16, 192, 5, 200, 0x100), (16, 136, 4, 136, 0x100),
                                              (16, 64, 3, 64, 0x100), (16, 128, 6, 132, 0x102),
                                              (12, 128, 6, 128, 0x100)):
            with self.subTest(fmt=fmt, width=width, pitch=pitch, word=hex(word)):
                y, uv = rng.randbytes(rows * pitch), rng.randbytes(rows * pitch)
                self.run_alone(fmt, word, rows, width, pitch, y, uv, code[fmt], strength=word & 0xFF)

    def test_rect_kernel(self):
        rng = random.Random(82)
        # Include the two adjacent rectangles as untouched padding.
        y, uv = rng.randbytes(5568 * 64), rng.randbytes(5568 * 64)
        for unroll in (1, 2):
            with self.subTest(unroll=unroll), patch.object(pipe, 'LUT_RECT_ROWS_PER_LOOP', unroll):
                code = assemble('b.w plut_apply_nv16;' + pl._blend_asm() + pl.kernels_asm()
                                + 'plut_draw_popup:bx lr;', CODE, 0x8000)
                self.run_alone(16, 256, 64, 1856, 5568, y, uv, code, strength=0)
                self.run_alone(16, 256, 32, 128, 128, y[:4096], uv[:4096], code, strength=0)

    def test_rect_dispatch_and_offsets(self):
        # Exercise the generated Thumb guards and every task in a full main image.
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(CODE, 0x1000)
        u.mem_map(DESC, 0x1000)
        u.mem_map(DONE, 0x1000)
        state, sp = DESC + 512, DESC + 1024
        y, uv = 0x41000000, 0x43000000
        src = ('mov r7,r0;mov r8,r1;ldrh r2,[r8,#12];movs r3,#32;'
               f'ldr r0,[r7,#{pipe.A_FLAGS}];' + pipe._rect_dispatch() +
               'pr_rows:bx lr;')
        u.mem_write(CODE, assemble(src, CODE, 512))
        u.mem_write(CODE + 512, assemble('mov r7,r0;' + pipe._rect_strip() +
                                         'bkpt #0;st_run:bx lr;', CODE + 512, 512))
        u.reg_write(UC_ARM_REG_SP, sp)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        for fmt, stride, buf, alias, flags, step in (
                (2, 5568, 2, uv, 13, 32), (1, 5632, 2, uv, 13, 32),
                (1, 5568, 0, uv, 13, 32), (1, 5568, 2, 0x31000000, 13, 32),
                (1, 5568, 2, uv+4, 13, 32), (1, 5568, 2, uv, 5, 32),
                (1, 5568, 2, uv, 13, 1)):
            u.mem_write(DESC, struct.pack('<BxHH4xHH', fmt, stride, stride, 5568, 3712))
            u.mem_write(state + pipe.A_FLAGS, struct.pack('<3I', flags, y, alias))
            u.mem_write(state + pipe.A_BUFFERED, struct.pack('<I', buf))
            u.reg_write(UC_ARM_REG_R0, state)
            u.reg_write(UC_ARM_REG_R1, DESC)
            u.emu_start(CODE | 1, DONE)
            self.assertEqual(u.reg_read(UC_ARM_REG_R3), step)
            self.assertEqual(u.reg_read(UC_ARM_REG_R2), 174 if step == 1 else 3712)
        u.mem_write(state + pipe.A_STRIP, struct.pack('<I', 1))
        for task in range(174):
            u.mem_write(sp + pipe.S_Y0, struct.pack('<I', task))
            u.reg_write(UC_ARM_REG_R0, state)
            u.emu_start((CODE + 512) | 1, DONE)
            top = (task // 3) * 64
            off = top * 5568 + (task % 3) * 1856
            self.assertEqual(struct.unpack('<7I', u.mem_read(sp, 28)),
                             (y+off, uv+off, 5568, 5568, top, 64, 1856))

    def test_q16_index_every_chroma(self):
        """SMULWB / SMULWT by Q16_K over every Cb | Cr << 8 halfword, both halves, in Unicorn, is
        the Q16 row from the table's signed-Cr base, and stays inside the pool."""
        from z30_extensions.host import photo_lut as host
        src = ('push {r4-r6,lr};movw r4,#0x2000;movt r4,#0x0100;movw r5,#32768;'
               'lp:ldr r6,[r0],#4;' + pl._smulw('r3', 'r4', 'r6') + 'str r3,[r1],#4;'
               + pl._smulw('r3', 'r4', 'r6', True) + 'str r3,[r2],#4;subs r5,#1;bne lp;pop {r4-r6,pc};')
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        data = 0x20000000
        u.mem_map(CODE, 0x1000)
        u.mem_map(data, 0x100000)
        u.mem_map(DONE, 0x1000)
        u.mem_write(CODE, assemble(src, CODE, 256))
        halves = list(range(65536))
        u.mem_write(data, struct.pack('<65536H', *halves))
        u.reg_write(UC_ARM_REG_R0, data)
        u.reg_write(UC_ARM_REG_R1, data + 0x20000)
        u.reg_write(UC_ARM_REG_R2, data + 0x40000)
        u.reg_write(UC_ARM_REG_SP, data + 0xF0000)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(CODE | 1, DONE)
        lo = struct.unpack('<32768i', u.mem_read(data + 0x20000, 0x20000))
        hi = struct.unpack('<32768i', u.mem_read(data + 0x40000, 0x20000))
        got = [v for pair in zip(lo, hi) for v in pair]
        base = host.Q16_BASE_OFFSET // 4
        self.assertEqual(host.Q16_K, 0x01002000)
        for h, v in zip(halves, got):
            cb, cr = h & 0xFF, h >> 8
            self.assertEqual(base + v, _index(0, cb, cr), hex(h))
        top = max(_index(255, cb, 255) for cb in range(256))
        self.assertLess(4 * top + 4, pl.D2_PAYLOAD_BYTES)
        self.assertEqual(min(_index(0, 0, cr) for cr in range(256)), 0)

    def test_dsp_blend_exhaustive_65536(self):
        """Exhaustively verify all 65,536 byte pairs for UHSUB8+USUB8 (50%) and UHSUB8+SHADD8+USUB8
        (75%/25%), and the DLTP chroma average ~UHADD8(~a, ~b) == (a + b + 1) >> 1."""
        src = (
            'push {r4-r9,lr};movs r8,#0;movw r7,#16384;movw r9,#0;movt r9,#0x2005;'
            'lp:ldr r4,[r0],#4;ldr r5,[r1],#4;'
            + pl._uhsub8('r6', 'r4', 'r5') + pl._usub8('r12', 'r4', 'r6') + 'str r12,[r2],#4;'
            + pl._shadd8('r6', 'r6', 'r8') + pl._usub8('r12', 'r4', 'r6') + 'str r12,[r3],#4;'
            + 'mvn r4,r4;mvn r5,r5;' + pl._uhadd8('r6', 'r4', 'r5') + 'mvn r6,r6;str r6,[r9],#4;'
            + 'subs r7,#1;bne lp;pop {r4-r9,pc};'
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
        self.assertEqual(bytes(u.mem_read(data + 0x50000, 65536)), bytes(_half(x, y) for x, y in zip(a, b)))

    def job_word(self, off):
        return struct.unpack('<I', self.u.mem_read(JOB + off, 4))[0]

if __name__ == '__main__':
    unittest.main()
