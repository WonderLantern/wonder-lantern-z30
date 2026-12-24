# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The fused strip pipeline (features/photo/pipeline.py), run on unicorn with the real par_for.

Two test stages that do not commute (A: luma 3y + row, chroma + x + 7; B: luma xor (x + 5 row))
are queued by two test hooks; the fused pass must give the bytes of A then B over the whole
plane, for 4:2:2 and 4:2:0, with and without the per-core buffers, with a cacheable plane, and
with the worker core taking strips part way through."""
import struct
import unittest
from pathlib import Path

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import parallel as par
from z30_extensions.features.photo import pipeline as pipe

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, \
        UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
CODE = 0x10000000             # pipeline
PAR = 0x10004000              # par_for + the test code
GET = 0x10008000
TABLE = 0x10009000
STATE = 0x20000000
STATE_OFFSET = 0x104
LOG = 0x20010000              # [0] count, then one byte per event
COUNTS = 0x20010100           # clean+invalidate rows, clean rows, pool frees
DESC = 0x20010200
Y_PLANE, C_PLANE = 0x22000000, 0x22008000
BUF = 0x8A600000
WRAP = 0x20010300
STACK = 0x21000000
DONE = 0x30000000
W, YS, CS = 38, 48, 44


def _test_code(wake_at):
    log = f'logc:{c("r1", LOG)}ldr r2,[r1];add r3,r1,r2;strb r0,[r3,#4];adds r2,#1;str r2,[r1];bx lr;'
    count = lambda k: f'{c("r1", COUNTS + 4 * k)}ldr r2,[r1];adds r2,#1;str r2,[r1];'

    def hook(name, stage, flags):
        lo, hi = ord(name), ord(name.upper())
        return (f'hook_{name}:push {{r4,lr}};movs r0,#{lo};bl logc;'
                f'adr.w r0,{stage};adds r0,#1;movs r1,#0;{c("r2", DESC)}movs r3,#{flags};'
                f'{c("r12", CODE + pipe.ENTRY_STAGE + 1)}blx r12;movs r0,#{hi};bl logc;pop {{r4,pc}};')
    return (
        log +
        # stage_a(arg, strip, who): luma 3y + row; chroma + x + 7. Wakes the worker on the
        # caller's wake_at-th strip.
        'stage_a:push {r4-r11,lr};mov r4,r1;mov r11,r2;'
        'ldr r5,[r4,#0];ldr r6,[r4,#8];ldr r7,[r4,#16];ldr r8,[r4,#20];ldr r9,[r4,#24];movs r10,#0;'
        'a_row:cmp r10,r8;bhs a_c;mla r0,r10,r6,r5;add r1,r7,r10;movs r2,#0;'
        'a_px:cmp r2,r9;bhs a_next;ldrb r3,[r0,r2];add r3,r3,r3,lsl #1;add r3,r3,r1;strb r3,[r0,r2];'
        'adds r2,#1;b a_px;a_next:adds r10,#1;b a_row;'
        'a_c:ldr r5,[r4,#4];ldr r6,[r4,#12];ldr r0,[r4,#28];cmp r0,#2;it eq;lsreq r8,r8,#1;movs r10,#0;'
        'c_row:cmp r10,r8;bhs a_wake;mla r0,r10,r6,r5;movs r2,#0;'
        'c_px:cmp r2,r9;bhs c_next;ldrb r3,[r0,r2];add r3,r3,r2;adds r3,#7;strb r3,[r0,r2];'
        'adds r2,#1;b c_px;c_next:adds r10,#1;b c_row;'
        f'a_wake:cmp r11,#0;bne a_out;{c("r1", COUNTS + 12)}ldr r2,[r1];adds r2,#1;str r2,[r1];'
        f'cmp r2,#{wake_at};bne a_out;bl par_worker_cb;'
        'a_out:pop {r4-r11,pc};'
        # stage_b: luma xor (x + 5 row)
        'stage_b:push {r4-r11,lr};mov r4,r1;'
        'ldr r5,[r4,#0];ldr r6,[r4,#8];ldr r7,[r4,#16];ldr r8,[r4,#20];ldr r9,[r4,#24];movs r10,#0;'
        'b_row:cmp r10,r8;bhs b_out;mla r0,r10,r6,r5;add r1,r7,r10;movs r2,#0;'
        'b_px:cmp r2,r9;bhs b_next;ldrb r3,[r0,r2];add r12,r2,r1,lsl #2;add r12,r12,r1;eor r3,r3,r12;'
        'strb r3,[r0,r2];adds r2,#1;b b_px;b_next:adds r10,#1;b b_row;'
        'b_out:pop {r4-r11,pc};'
        + hook('a', 'stage_a', 1) + hook('b', 'stage_b', 0) +
        'hook_n:push {r4,lr};movs r0,#110;bl logc;pop {r4,pc};'
        f'runner:push {{r4-r6,lr}};mov r4,r0;mov r5,r1;mov r6,r2;movs r0,#82;bl logc;'
        f'mov r0,r4;mov r1,r5;mov r2,r6;{c("r12", CODE + pipe.ENTRY_RUNNER + 1)}blx r12;pop {{r4-r6,pc}};'
        'cache_ci:' + count(0) + 'bx lr;cache_c:' + count(1) + 'bx lr;pool_free:' + count(2) + 'bx lr;'
    )


def _reference(y, cpl, rows, fmt):
    y, cpl = bytearray(y), bytearray(cpl)
    for r in range(rows):
        for x in range(W):
            v = (3 * y[r * YS + x] + r) & 255
            y[r * YS + x] = v ^ ((x + 5 * r) & 255)
    for r in range(rows // 2 if fmt == 2 else rows):
        for x in range(W):
            cpl[r * CS + x] = (cpl[r * CS + x] + x + 7) & 255
    return bytes(y), bytes(cpl)


@unittest.skipUnless(Uc, 'needs unicorn')
class PipelineTest(unittest.TestCase):
    def run_chain(self, fmt, rows, pool=True, cached=False, wake_at=99, direct_stage=False, chain_stack=True):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, 0x100C0000, 0x10190000, 0x10200000, 0x10210000, STATE, 0x20010000,
                     Y_PLANE, STACK - 0x10000, DONE, par.MS_CLOCK & ~0xFFF):
            u.mem_map(base, 0x10000)
        u.mem_map(BUF, 0x40000)
        par_src = par.par_asm(GET, STATE_OFFSET) + _test_code(wake_at)
        par_code = assemble(par_src, PAR, 0x4000)
        u.mem_write(PAR, par_code)
        label = lambda name: PAR + len(assemble(par_src[:par_src.index(f'{name}:')] + 'nop;', PAR, 0x4000)) - 2
        u.mem_write(CODE, assemble(pipe.pipe_asm(GET, STATE_OFFSET, TABLE, PAR, chain_stack=chain_stack), CODE, pipe.CODE_BYTES))
        u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
        stubs = {
            par.EVENT_CREATE: 'movs r1,#5;str r1,[r0];bx lr;',
            par.TASK_BUILD: 'movs r3,#7;str r3,[r0];movs r0,#0;bx lr;',
            par.TASK_START: 'movs r0,#0;bx lr;', par.EVENT_POST: 'movs r0,#0;bx lr;',
            par.ZERO_FILL: 'cbz r1,zf_end;movs r2,#0;zf_lp:strb r2,[r0],#1;subs r1,#1;bne zf_lp;zf_end:bx lr;',
            par.RTOS_SLEEP: 'bx lr;',
            pipe.POOL_INACTIVE: 'movs r0,#0;bx lr;',
            pipe.POOL_AVAIL: f'movs r0,#{1 if pool else 0};bx lr;',
            # Each allocation its own 64 KiB block (wrapper k at WRAP + 16 k).
            pipe.POOL_ALLOC: f'{c("r1", COUNTS + 16)}ldr r2,[r1];adds r3,r2,#1;str r3,[r1];'
                             f'{c("r0", WRAP)}add r0,r0,r2,lsl #4;bx lr;',
            pipe.POOL_FREE: f'{c("r12", label("pool_free") | 1)}bx r12;',
            pipe.CACHE_CLEAN_INVALIDATE: f'{c("r12", label("cache_ci") | 1)}bx r12;',
            pipe.CACHE_CLEAN: f'{c("r12", label("cache_c") | 1)}bx r12;',
        }
        for addr, stub in stubs.items():
            u.mem_write(addr & ~1, assemble(stub, addr & ~1, 64))
        for k in range(4):
            u.mem_write(WRAP + 16 * k, struct.pack('<4I', 0, WRAP + 16 * k + 8, BUF + 0x10000 * k + 4, 0x10000 - 4))
        hooks = [label('hook_a'), label('hook_b'), label('hook_n')]
        table = [len(hooks)] + [h | 1 for h in hooks] + [0] * (pipe.MAX_HOOKS - len(hooks)) + [label('runner') | 1]
        u.mem_write(TABLE, struct.pack(f'<{len(table)}I', *table))
        desc = bytearray(32)
        desc[0] = fmt
        struct.pack_into('<HH', desc, 2, YS, CS)
        struct.pack_into('<HH', desc, 10, W, rows)
        struct.pack_into('<II', desc, 20, Y_PLANE, C_PLANE)
        u.mem_write(DESC, bytes(desc))
        y = bytes((i * 37 + 11) & 255 for i in range(YS * rows))
        cpl = bytes((i * 53 + 5) & 255 for i in range(CS * rows))
        u.mem_write(Y_PLANE, y)
        u.mem_write(C_PLANE, cpl)
        if direct_stage:      # pipe_stage outside a chain: stage A alone
            entry, regs = CODE + pipe.ENTRY_STAGE, (label('stage_a') | 1, 0, DESC, 3 if cached else 1)
        else:
            entry, regs = CODE + pipe.ENTRY_CHAIN, (0x1234, 0x5678, 0x9ABC, 0)
        if cached and not direct_stage:
            # hook_b passes the cacheable flag (bit 1).
            src = par_src.replace(f'{c("r2", DESC)}movs r3,#0;', f'{c("r2", DESC)}movs r3,#2;', 1)
            u.mem_write(PAR, assemble(src, PAR, 0x4000))
        for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), regs):
            u.reg_write(reg, val)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(entry | 1, DONE)
        n = struct.unpack('<I', u.mem_read(LOG, 4))[0]
        state = STATE + STATE_OFFSET + pipe.PIPE_OFFSET
        word = lambda off: struct.unpack('<I', u.mem_read(state + off, 4))[0]
        return dict(y=(y, bytes(u.mem_read(Y_PLANE, len(y)))), c=(cpl, bytes(u.mem_read(C_PLANE, len(cpl)))),
                    log=bytes(u.mem_read(LOG + 4, n)).decode(), counts=struct.unpack('<4I', u.mem_read(COUNTS, 16)),
                    word=word, r0=u.reg_read(UC_ARM_REG_R0))

    def check(self, out, rows, fmt):
        (y0, y1), (c0, c1) = out['y'], out['c']
        ry, rc = _reference(y0, c0, rows, fmt)
        self.assertEqual(y1, ry)
        self.assertEqual(c1, rc)

    def test_fused_matches_sequential(self):
        for fmt, rows in ((1, 21), (2, 22), (1, 8), (2, 2)):
            for pool in (True, False):
                with self.subTest(fmt=fmt, rows=rows, pool=pool):
                    out = self.run_chain(fmt, rows, pool=pool)
                    self.check(out, rows, fmt)
                    # Hooks nest on the chain stack; the fused pass runs once, after the last hook.
                    # Without the pool: no chain stack, so each hook's stage runs alone, in order.
                    self.assertEqual(out['log'], 'abnRBA' if pool else 'aAbBn')
                    self.assertEqual(out['counts'][2], 2 if pool else 0)     # chain stack + buffers freed
                    self.assertEqual(out['word'](pipe.A_ACTIVE), 0)
                    self.assertEqual(out['word'](pipe.A_NST), 0)
                    self.assertEqual(out['word'](pipe.A_BUFFERED), 1 if pool else 0)
                    if pool:
                        top, low = out['word'](pipe.A_SP_ENTRY), out['word'](pipe.A_SP_LOW)
                        self.assertEqual(top, (BUF + 4 + pipe.CHAIN_STACK) & ~7)   # the first block, 8-aligned
                        self.assertTrue(0 < top - low < 1024)
                        self.assertTrue(top - low < out['word'](pipe.A_DEPTH) < 2048)

    def test_without_chain_stack(self):
        # The chain nests on the capture task's own stack; only the buffers come from the pool.
        for fmt, rows in ((1, 21), (2, 22)):
            with self.subTest(fmt=fmt):
                out = self.run_chain(fmt, rows, chain_stack=False)
                self.check(out, rows, fmt)
                self.assertEqual(out['log'], 'abnRBA')
                self.assertEqual(out['counts'][2], 1)
                self.assertEqual(out['word'](pipe.A_ACTIVE), 0)
                self.assertEqual(out['word'](pipe.A_SP_ENTRY), STACK - 32)

    def test_luma_only_stages_take_low_strips(self):
        """Several stages without chroma over a main image: PIPE_ROWS_LUMA rows a strip, same bytes."""
        from unittest import mock
        code = _test_code
        with mock.patch.object(pipe, 'MAIN_ROWS', 16), \
                mock.patch.dict(globals(), _test_code=lambda wake: code(wake).replace('movs r3,#1;', 'movs r3,#0;', 1)):
            for rows, step in ((21, pipe.PIPE_ROWS_LUMA), (15, pipe.PIPE_ROWS)):
                with self.subTest(rows=rows):
                    out = self.run_chain(1, rows)
                    (y0, y1), (c0, c1) = out['y'], out['c']
                    self.assertEqual(y1, _reference(y0, c0, rows, 1)[0])
                    self.assertEqual(c1, c0)
                    self.assertEqual(out['word'](pipe.A_STRIP), step)
        # A stage that needs the chroma keeps the usual strips.
        with mock.patch.object(pipe, 'MAIN_ROWS', 16):
            self.assertEqual(self.run_chain(1, 21)['word'](pipe.A_STRIP), pipe.PIPE_ROWS)

    def test_shapes_every_stage_takes(self):
        """Two stages over a main image on its cached alias: the LUT's 174 rectangles or tall strips
        only when both stages take them, S_X0 set for rectangles only, every pixel covered once."""
        y, uv, log = 0x41000000, 0x43000000, 0x20020000
        src = pipe.pipe_asm(GET, STATE_OFFSET, TABLE, PAR, chain_stack=False)
        # The planes are their own alias here (the page-table walk needs an MMU).
        src = src.replace('bl pipe_alias;', 'nop;')
        both = pipe.FLAG_TALL | pipe.FLAG_RECT
        for first, second, step in ((both, both | 1, 1), (both | 1, both, 1), (both, pipe.FLAG_TALL | 1, 32),
                                    (0, both | 1, 8), (both, both, pipe.PIPE_ROWS_LUMA)):
            with self.subTest(first=first, second=second):
                u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                for base in (CODE, 0x10200000, STATE, 0x20010000, STACK - 0x10000, DONE, par.MS_CLOCK & ~0xFFF):
                    u.mem_map(base, 0x10000)
                u.mem_map(log, 0x100000)
                u.mem_write(CODE, assemble(src, CODE, pipe.CODE_BYTES))
                u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
                u.mem_write(pipe.CACHE_CLEAN_INVALIDATE, assemble('bx lr;', pipe.CACHE_CLEAN_INVALIDATE, 16))
                # par_for on one core; the stage logs {y, c, y0, rows, width, x0}.
                u.mem_write(PAR, assemble(
                    'push {r4-r8,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;movs r8,#0;'
                    'lp:cmp r8,r6;bhs out;mov r0,r5;mov r1,r8;add r2,r8,r7;cmp r2,r6;it hi;movhi r2,r6;movs r3,#0;'
                    'blx r4;add r8,r8,r7;b lp;out:movs r0,#0;pop {r4-r8,pc};', PAR, 256))
                stage = PAR + 0x400
                u.mem_write(stage, assemble(
                    f'push {{r4-r7,lr}};{c("r12", log)}ldr r2,[r12];add r3,r12,r2;adds r2,#24;str r2,[r12];'
                    f'ldrd r4,r5,[r1];strd r4,r5,[r3,#4];ldrd r4,r5,[r1,#{pipe.S_Y0}];strd r4,r5,[r3,#12];'
                    f'ldr r4,[r1,#{pipe.S_W}];ldr r5,[r1,#{pipe.S_X0}];strd r4,r5,[r3,#20];pop {{r4-r7,pc}};', stage, 256))
                u.mem_write(DESC, struct.pack('<BxHH4xHH6xII', 1, 5568, 5568, 5568, 3712, y, uv))
                state = STATE + STATE_OFFSET + pipe.PIPE_OFFSET
                word = lambda off: struct.unpack('<I', u.mem_read(state + off, 4))[0]

                def call(entry, *regs):
                    for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), regs):
                        u.reg_write(reg, val)
                    u.reg_write(UC_ARM_REG_SP, STACK)
                    u.reg_write(UC_ARM_REG_LR, DONE | 1)
                    u.emu_start((CODE + entry) | 1, DONE)
                # Inside a chain whose pass has run: pipe_stage only queues.
                for off in (pipe.A_ACTIVE, pipe.A_RAN):
                    u.mem_write(state + off, struct.pack('<I', 1))
                call(pipe.ENTRY_STAGE, stage | 1, 0, DESC, first)
                call(pipe.ENTRY_STAGE, stage | 1, 0, DESC, second)
                self.assertEqual(word(pipe.A_NST), 2)
                self.assertEqual(word(pipe.A_FLAGS), (first | second) & 3 | first & second & both)
                call(pipe.ENTRY_RUNNER)
                self.assertEqual((word(pipe.A_STRIP), word(pipe.A_BUFFERED)), (step, 2))
                size = struct.unpack('<I', u.mem_read(log, 4))[0]
                calls = list(struct.iter_unpack('<6I', u.mem_read(log + 4, size)))
                self.assertEqual(calls[::2], calls[1::2])          # both stages, the same strips
                strips = calls[::2]
                self.assertEqual(len(strips), 174 if step == 1 else 3712 // step)
                for yp, cp, y0, rows, width, x0 in strips:
                    self.assertEqual(yp - y, y0 * 5568 + x0)
                    if (first | second) & 1:
                        self.assertEqual(cp - uv, y0 * 5568 + x0)
                want = [(r, 64, 1856, x) for r in range(0, 3712, 64) for x in (0, 1856, 3712)] if step == 1 else \
                    [(r, step, 5568, 0) for r in range(0, 3712, step)]
                self.assertEqual([s[2:] for s in strips], want)

    @unittest.skipUnless(SOURCE.exists(), 'needs Z_30_0120.bin')
    def test_alias_pass_cleans_the_whole_caches(self):
        """The pass on a cached alias runs the camera's own cache function: whole caches cleaned and
        invalidated once before the first strip and once after the last. (For an address in the
        on-demand aliases that function returns at once: both calls did nothing.)"""
        from z30_extensions.container import extract_eg
        stock = extract_eg(SOURCE.read_bytes())
        src = pipe.pipe_asm(GET, STATE_OFFSET, TABLE, PAR, chain_stack=False).replace('bl pipe_alias;', 'nop;')
        for y in (0x41000000, 0x34000000):          # an on-demand alias, a stock one
            with self.subTest(plane=hex(y)):
                u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                u.mem_map(0x10000000, 0x2400000)
                u.mem_write(0x10020000, stock[:0x2300000])
                for base in (STATE, 0x20010000, STACK - 0x10000, DONE, par.MS_CLOCK & ~0xFFF, 0xC2A10000):
                    u.mem_map(base, 0x20000 if base == 0xC2A10000 else 0x10000)
                u.mem_write(CODE, assemble(src, CODE, pipe.CODE_BYTES))
                u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
                u.mem_write(PAR, assemble('push {r4,lr};mov r12,r0;mov r0,r1;movs r1,#0;movs r3,#0;blx r12;'
                                          'movs r0,#0;pop {r4,pc};', PAR, 64))
                stage = PAR + 0x400
                u.mem_write(stage, assemble('bx lr;', stage, 4))
                u.mem_write(DESC, struct.pack('<BxHH4xHH6xII', 1, 5568, 5568, 5568, 3712, y, y + 0x1400000))
                log = []

                def event(uc, address, size, name):
                    log.append(name)
                    if name == 'whole':             # 0x10204B40 is a supervisor call into the kernel
                        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
                for address, name in ((0x10204B40, 'whole'), (0x10204B9E, 'line'), (stage, 'strip')):
                    u.hook_add(UC_HOOK_CODE, event, name, begin=address, end=address)

                def call(entry, *regs):
                    for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), regs):
                        u.reg_write(reg, val)
                    u.reg_write(UC_ARM_REG_SP, STACK)
                    u.reg_write(UC_ARM_REG_LR, DONE | 1)
                    u.emu_start(entry | 1, DONE)
                call(0x10218350)                    # the stock start-up fills the region table
                state = STATE + STATE_OFFSET + pipe.PIPE_OFFSET
                for off in (pipe.A_ACTIVE, pipe.A_RAN):
                    u.mem_write(state + off, struct.pack('<I', 1))
                call(CODE + pipe.ENTRY_STAGE, stage | 1, 0, DESC, pipe.FLAG_TALL | pipe.FLAG_RECT | 1)
                call(CODE + pipe.ENTRY_RUNNER)
                strips = 174 if y == 0x41000000 else 3712 // pipe.PIPE_ROWS_TALL
                self.assertEqual(log, ['whole'] + ['strip'] * strips + ['whole'])

    def test_worker_takes_strips(self):
        out = self.run_chain(2, 46, wake_at=2)
        self.check(out, 46, 2)
        self.assertEqual(out['word'](pipe.A_RESULT), 4)     # strips 2..5 of 0..5 on core 1

    def test_cacheable_plane(self):
        for pool in (True, False):
            with self.subTest(pool=pool):
                out = self.run_chain(2, 22, pool=pool, cached=True)
                self.check(out, 22, 2)
                # Fused: luma and chroma rows of the one pass. Alone (no pool): only stage B asks for
                # maintenance, and it needs no chroma.
                rows = 22 + 11 if pool else 22
                self.assertEqual(out['counts'][:2], (rows, rows))

    def test_stage_outside_chain(self):
        out = self.run_chain(1, 13, direct_stage=True)
        (y0, y1), (c0, c1) = out['y'], out['c']
        y, cpl = bytearray(y0), bytearray(c0)
        for r in range(13):
            for x in range(W):
                y[r * YS + x] = (3 * y[r * YS + x] + r) & 255
                cpl[r * CS + x] = (cpl[r * CS + x] + x + 7) & 255
        self.assertEqual((y1, c1), (bytes(y), bytes(cpl)))
        self.assertEqual(out['log'], '')
        self.assertEqual(out['word'](pipe.A_NST), 0)

    def test_unaligned_width_equals_pitch(self):
        """Regression (#82): when width == pitch == 38 (not a multiple of 4), pipe_rows must copy
        the exact width with byte tails and never underflow prw_4 or write out of bounds."""
        for fmt, rows in ((1, 10), (2, 10)):
            for pool in (True, False):
                with self.subTest(fmt=fmt, pool=pool):
                    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                    for base in (CODE, 0x100C0000, 0x10190000, 0x10200000, 0x10210000, STATE, 0x20010000,
                                 Y_PLANE, STACK - 0x10000, DONE, par.MS_CLOCK & ~0xFFF):
                        u.mem_map(base, 0x10000)
                    u.mem_map(BUF, 0x40000)
                    par_src = par.par_asm(GET, STATE_OFFSET) + _test_code(99)
                    u.mem_write(PAR, assemble(par_src, PAR, 0x4000))
                    label = lambda name: PAR + len(assemble(par_src[:par_src.index(f'{name}:')] + 'nop;', PAR, 0x4000)) - 2
                    u.mem_write(CODE, assemble(pipe.pipe_asm(GET, STATE_OFFSET, TABLE, PAR, chain_stack=False), CODE, pipe.CODE_BYTES))
                    u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
                    stubs = {
                        par.EVENT_CREATE: 'movs r1,#5;str r1,[r0];bx lr;',
                        par.TASK_BUILD: 'movs r3,#7;str r3,[r0];movs r0,#0;bx lr;',
                        par.TASK_START: 'movs r0,#0;bx lr;', par.EVENT_POST: 'movs r0,#0;bx lr;',
                        par.ZERO_FILL: 'cbz r1,zf_end;movs r2,#0;zf_lp:strb r2,[r0],#1;subs r1,#1;bne zf_lp;zf_end:bx lr;',
                        par.RTOS_SLEEP: 'bx lr;',
                        pipe.POOL_INACTIVE: 'movs r0,#0;bx lr;',
                        pipe.POOL_AVAIL: f'movs r0,#{1 if pool else 0};bx lr;',
                        pipe.POOL_ALLOC: f'{c("r0", WRAP)}bx lr;',
                        pipe.POOL_FREE: f'{c("r12", label("pool_free") | 1)}bx r12;',
                        pipe.CACHE_CLEAN_INVALIDATE: f'{c("r12", label("cache_ci") | 1)}bx r12;',
                        pipe.CACHE_CLEAN: f'{c("r12", label("cache_c") | 1)}bx r12;',
                    }
                    for addr, stub in stubs.items():
                        u.mem_write(addr & ~1, assemble(stub, addr & ~1, 64))
                    u.mem_write(WRAP, struct.pack('<4I', 0, WRAP + 8, BUF + 4, 0x10000 - 4))
                    hooks = [label('hook_a'), label('hook_b')]
                    table = [len(hooks)] + [h | 1 for h in hooks] + [0] * (pipe.MAX_HOOKS - len(hooks)) + [label('runner') | 1]
                    u.mem_write(TABLE, struct.pack(f'<{len(table)}I', *table))
                    desc = bytearray(32)
                    desc[0] = fmt
                    struct.pack_into('<HH', desc, 2, W, W)      # pitch == width == 38
                    struct.pack_into('<HH', desc, 10, W, rows)
                    struct.pack_into('<II', desc, 20, Y_PLANE, C_PLANE)
                    u.mem_write(DESC, bytes(desc))
                    y = bytes((i * 37 + 11) & 255 for i in range(W * rows))
                    cpl = bytes((i * 53 + 5) & 255 for i in range(W * rows))
                    guard = b'\xA5' * 16
                    u.mem_write(Y_PLANE, y + guard)
                    u.mem_write(C_PLANE, cpl + guard)
                    for reg, val in ((UC_ARM_REG_R0, 0), (UC_ARM_REG_R1, 0), (UC_ARM_REG_R2, 0),
                                     (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, DONE | 1)):
                        u.reg_write(reg, val)
                    u.emu_start((CODE + pipe.ENTRY_CHAIN) | 1, DONE)
                    # Verify exact pixels and untouched guard bytes right after row N-1.
                    ey, ec = bytearray(y), bytearray(cpl)
                    for r in range(rows):
                        for x in range(W):
                            ey[r * W + x] = ((3 * ey[r * W + x] + r) & 255) ^ ((x + 5 * r) & 255)
                    for r in range(rows // 2 if fmt == 2 else rows):
                        for x in range(W):
                            ec[r * W + x] = (ec[r * W + x] + x + 7) & 255
                    self.assertEqual(bytes(u.mem_read(Y_PLANE, len(y))), bytes(ey))
                    self.assertEqual(bytes(u.mem_read(C_PLANE, len(cpl))), bytes(ec))
                    self.assertEqual(bytes(u.mem_read(Y_PLANE + len(y), 16)), guard)
                    self.assertEqual(bytes(u.mem_read(C_PLANE + len(cpl), 16)), guard)

    def test_timeout_reclamation_waits_for_worker_busy_clear(self):
        """Regression (#82): when the worker stays busy past PAR_TIMEOUT_MS (2000 ms), par_for
        records bit 31 and keeps waiting until P_BUSY clears so POOL_FREE is never called while
        the worker still holds the per-core buffer."""
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, 0x100C0000, 0x10190000, 0x10200000, 0x10210000, STATE, 0x20010000,
                     Y_PLANE, STACK - 0x10000, DONE, par.MS_CLOCK & ~0xFFF):
            u.mem_map(base, 0x10000)
        u.mem_map(BUF, 0x40000)
        job = (STATE + STATE_OFFSET + par.PAR_OFFSET + 63) & ~63
        # On EVENT_POST, mark worker busy (simulating core 1 taking a slow strip).
        # On RTOS_SLEEP, advance MS_CLOCK by 500 ms; once elapsed >= 2500 ms, clear P_BUSY = 0.
        # On POOL_FREE, record P_BUSY at the moment of free into COUNTS + 20.
        par_src = par.par_asm(GET, STATE_OFFSET) + _test_code(99)
        u.mem_write(PAR, assemble(par_src, PAR, 0x4000))
        label = lambda name: PAR + len(assemble(par_src[:par_src.index(f'{name}:')] + 'nop;', PAR, 0x4000)) - 2
        u.mem_write(CODE, assemble(pipe.pipe_asm(GET, STATE_OFFSET, TABLE, PAR, chain_stack=False), CODE, pipe.CODE_BYTES))
        u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
        stubs = {
            par.EVENT_CREATE: 'movs r1,#5;str r1,[r0];bx lr;',
            par.TASK_BUILD: 'movs r3,#7;str r3,[r0];movs r0,#0;bx lr;',
            par.TASK_START: 'movs r0,#0;bx lr;',
            par.EVENT_POST: f'{c("r2", job + par.P_BUSY)}movs r3,#1;str r3,[r2];movs r0,#0;bx lr;',
            par.ZERO_FILL: 'cbz r1,zf_end;movs r2,#0;zf_lp:strb r2,[r0],#1;subs r1,#1;bne zf_lp;zf_end:bx lr;',
            par.RTOS_SLEEP: (f'{c("r1", par.MS_CLOCK)}ldr r2,[r1];add r2,r2,#500;str r2,[r1];'
                             f'movw r3,#2500;cmp r2,r3;blo rs_keep;'
                             f'{c("r1", job + par.P_BUSY)}movs r2,#0;str r2,[r1];rs_keep:bx lr;'),
            pipe.POOL_INACTIVE: 'movs r0,#0;bx lr;',
            pipe.POOL_AVAIL: 'movs r0,#1;bx lr;',
            pipe.POOL_ALLOC: f'{c("r0", WRAP)}bx lr;',
            pipe.POOL_FREE: (f'{c("r1", job + par.P_BUSY)}ldr r2,[r1];'
                             f'{c("r3", COUNTS + 20)}str r2,[r3];'
                             f'{c("r12", label("pool_free") | 1)}bx r12;'),
        }
        for addr, stub in stubs.items():
            u.mem_write(addr & ~1, assemble(stub, addr & ~1, 64))
        u.mem_write(WRAP, struct.pack('<4I', 0, WRAP + 8, BUF + 4, 0x10000 - 4))
        desc = bytearray(32)
        desc[0] = 1
        struct.pack_into('<HH', desc, 2, YS, CS)
        struct.pack_into('<HH', desc, 10, W, 16)
        struct.pack_into('<II', desc, 20, Y_PLANE, C_PLANE)
        u.mem_write(DESC, bytes(desc))
        u.mem_write(COUNTS + 20, struct.pack('<I', 0xDEAD))
        for reg, val in ((UC_ARM_REG_R0, label('stage_a') | 1), (UC_ARM_REG_R1, 0),
                         (UC_ARM_REG_R2, DESC), (UC_ARM_REG_R3, 1),
                         (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, DONE | 1)):
            u.reg_write(reg, val)
        u.emu_start((CODE + pipe.ENTRY_STAGE) | 1, DONE)
        res = u.reg_read(UC_ARM_REG_R0)
        self.assertTrue(res & 0x80000000, f'expected timeout bit 31 set, got {res:#x}')
        self.assertEqual(struct.unpack('<I', u.mem_read(COUNTS + 8, 4))[0], 1)     # POOL_FREE called once
        self.assertEqual(struct.unpack('<I', u.mem_read(COUNTS + 20, 4))[0], 0)    # P_BUSY was 0 at POOL_FREE!
        self.assertEqual(struct.unpack('<I', u.mem_read(job + par.P_BUSY, 4))[0], 0)

    def test_ps_bare_initializes_cached_flag(self):
        """Regression (#82 round 5): when pipe_state returns 0, ps_bare must allocate the full
        strip descriptor, zero offsets 32..80, and set S_CACHED = flags & 2 instead of leaving
        uninitialized stack garbage at [strip, #84]."""
        for flags, want_cached in ((1, 0), (3, 2)):
            with self.subTest(flags=flags):
                u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                for base in (CODE, 0x20010000, STACK - 0x10000, DONE):
                    u.mem_map(base, 0x10000)
                u.mem_write(CODE, assemble(pipe.pipe_asm(GET, STATE_OFFSET, TABLE, PAR, chain_stack=False),
                                           CODE, pipe.CODE_BYTES))
                # pipe_state returns 0 -> forces ps_bare
                u.mem_write(GET, assemble('movs r0,#0;bx lr;', GET, 64))
                # Stage reads [r1, #84] (S_CACHED) and ORs [r1, #32..80] into COUNTS+0/+4
                stage_addr = 0x20010800
                stage_src = (
                    f'ldr r2,[r1,#{pipe.S_CACHED}];{c("r3", COUNTS)}str r2,[r3];'
                    'movs r2,#0;movs r0,#32;lp:ldr r12,[r1,r0];orrs r2,r2,r12;adds r0,#4;cmp r0,#84;blo lp;'
                    f'str r2,[r3,#4];bx lr;'
                )
                u.mem_write(stage_addr, assemble(stage_src, stage_addr, 256))
                desc = bytearray(32)
                desc[0] = 1
                struct.pack_into('<HH', desc, 2, YS, CS)
                struct.pack_into('<HH', desc, 10, W, 16)
                struct.pack_into('<II', desc, 20, Y_PLANE, C_PLANE)
                u.mem_write(DESC, bytes(desc))
                # Poison the stack below STACK so any uninitialized read shows 0xA5A5A5A5.
                u.mem_write(STACK - 256, b'\xA5' * 256)
                for reg, val in ((UC_ARM_REG_R0, stage_addr | 1), (UC_ARM_REG_R1, 0),
                                 (UC_ARM_REG_R2, DESC), (UC_ARM_REG_R3, flags),
                                 (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, DONE | 1)):
                    u.reg_write(reg, val)
                u.emu_start((CODE + pipe.ENTRY_STAGE) | 1, DONE)
                self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
                got_cached, got_mid = struct.unpack('<2I', u.mem_read(COUNTS, 8))
                self.assertEqual(got_cached, want_cached)
                self.assertEqual(got_mid, 0)


if __name__ == '__main__':
    unittest.main()


class FullBuildGateTest(unittest.TestCase):
    """In the full build the pre-JPEG gate jumps to the date stamp gate, which calls chain_run.
    (Regression: the gate's entry was taken before the runner's timing thunk was allocated at
    the same address, so every JPEG entered the runner with nothing queued.)"""

    def test_gate_entry_holds_the_gate(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = root / 'Z_30_0120.bin'
        if not source.exists():
            self.skipTest('needs Z_30_0120.bin')
        try:
            from native_runtime import Context
        except ImportError:
            self.skipTest('needs tools on the path')
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        stock = extract_eg(source.read_bytes())
        image, report = build(stock, ['full'])
        features = report['features']
        entry = int(features['date_stamp']['gate_entry'], 16) & ~1
        info = features['photo_pipeline']
        u = Context(stock, image).u
        push = assemble('push {r0-r3,r5,lr};mov r5,lr;', entry, 16)
        self.assertEqual(bytes(u.mem_read(entry, len(push))), push)
        self.assertNotEqual(int(info['runner'], 16) & ~1, entry)
        # The gate calls chain_run (the pipeline code's first entry).
        self.assertEqual(len(info['chain']), 4)
        chain_call = assemble(c('r12', int(info['code'], 16) | 1), entry, 16)
        self.assertIn(chain_call, bytes(u.mem_read(entry, 256)))
