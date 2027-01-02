# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn ARM emulation verification for in-camera Soft Focus (White/Black Mist).

Verifies byte-exact pixel parity between the compiled Thumb-2 C payload
(modules/soft_focus/soft_focus.c) and the host Python reference model
(z30_extensions.host.soft_focus.soft_plane), plus pool lease/free hygiene,
cache maintenance, recording-kind policy, and MMU safety rejections.
"""
import random
import struct
from pathlib import Path
from unicorn import (
    UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc,
)
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import soft_focus
from z30_extensions.host import soft_focus as host

BASE = 0x10020000
STACK_BASE = 0xC8000000
STACK_SIZE = 0x10000
STATE_BASE = 0xC1900000
FAKE_STATE = STATE_BASE + 0x1000
CTX_BASE = 0xC1A00000
INFO_ADDR = CTX_BASE + 0x1000
OUT_ADDR = CTX_BASE + 0x2000
ARGS_ADDR = CTX_BASE + 0x3000
DESC_ADDR = CTX_BASE + 0x3100
Y_BASE = 0x90000000
C_BASE = 0x91000000
POOL_BUF = 0xA0000000
POOL_META = 0xC1B00000
STOP_ADDR = 0x10000100
FAKE_PAR = 0x10000200
FAKE_PIPE = FAKE_PAR + 0x100
# pipe_stage stand-in: the whole plane in PIPE_ROWS-row strips on the plane itself, last to
# first, alternately as caller (who 0) and worker (who 1).
FAKE_PIPE_SRC = ('push {r4-r11,lr};sub sp,#92;mov r4,r0;mov r5,r1;mov r6,r2;movs r0,#0;str r0,[sp,#84];str r0,[sp,#88];'
                 'ldrh r7,[r6,#12];add r8,r7,#7;lsrs r8,r8,#3;'
                 'fs_lp:subs r8,#1;blt fs_out;lsls r9,r8,#3;add r10,r9,#8;cmp r10,r7;it hi;movhi r10,r7;'
                 'sub r10,r10,r9;ldrh r0,[r6,#2];str r0,[sp,#8];ldr r1,[r6,#20];mla r1,r9,r0,r1;str r1,[sp,#0];'
                 'ldrb r11,[r6];str r11,[sp,#28];mov r2,r9;cmp r11,#2;it eq;lsreq r2,r2,#1;'
                 'ldrh r0,[r6,#4];str r0,[sp,#12];ldr r1,[r6,#24];mla r1,r2,r0,r1;str r1,[sp,#4];'
                 'str r9,[sp,#16];str r10,[sp,#20];ldrh r0,[r6,#10];str r0,[sp,#24];'
                 'mov r0,r5;mov r1,sp;and r2,r8,#1;blx r4;b fs_lp;'
                 'fs_out:movs r0,#0;add sp,#92;pop {r4-r11,pc};')

POOL_INACTIVE = 0x100CC4F2
POOL_ALLOC = 0x100CC512
POOL_FREE = 0x100CC588
POOL_AVAIL = 0x100CC63C
RTOS_SLEEP = 0x1021994A
CACHE_CLEAN_INVALIDATE = 0x10204B7C
CACHE_CLEAN = 0x10204B0C
MS_CLOCK = 0xC18EB098


class Harness:
    def __init__(self, eg_bytes):
        self.out, self.report = build(eg_bytes, 'soft-focus')
        self.ctrl = self.report['features']['soft_focus_control']
        self.sf = self.report['features']['soft_focus']
        self.get_addr = int(self.report['features']['menu_framework']['functions']['get'], 16) & ~1
        self.hook_addr = int(self.sf['hook'], 16) & ~1
        self.state_addr = FAKE_STATE + self.ctrl['state_offset']

        self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u = self.u
        eg_len = (len(self.out) + 0xFFF) & ~0xFFF
        u.mem_map(BASE, eg_len, UC_PROT_ALL)
        u.mem_write(BASE, bytes(self.out))
        u.mem_map(0x10000000, 0x10000, UC_PROT_ALL)
        u.mem_map(STACK_BASE, STACK_SIZE, UC_PROT_ALL)
        u.mem_map(STATE_BASE, 0x20000, UC_PROT_ALL)
        u.mem_map(CTX_BASE, 0x10000, UC_PROT_ALL)
        u.mem_map(0xC18E0000, 0x10000, UC_PROT_ALL)
        u.mem_map(Y_BASE, 0x200000, UC_PROT_ALL)
        u.mem_map(C_BASE, 0x200000, UC_PROT_ALL)
        u.mem_map(POOL_BUF, 0x100000, UC_PROT_ALL)
        u.mem_map(POOL_META, 0x10000, UC_PROT_ALL)

        self.par_mode = 'cached'  # 'cached', 'uncached', 'bad_trans', 'bad_mem'
        self.pool_avail_flag = True
        self.pool_allocs = 0
        self.pool_frees = 0
        self.cache_calls = []
        self.sleeps = 0
        self.last_par = 0

        self.cp15 = {}
        pay_lo = int(self.sf['payload'], 16) & ~1
        pay_code = bytes(u.mem_read(pay_lo, self.sf['payload_bytes']))
        for off in range(0, len(pay_code) - 3, 2):
            w1, w2 = struct.unpack_from('<2H', pay_code, off)
            if (w1 & 0xFF00) == 0xEE00 and ((w2 >> 8) & 15) == 15 and (w2 & 0x10):
                self.cp15[pay_lo + off] = (w1, w2)
        assert self.cp15, 'no CP15 instructions found in soft_focus payload'

        u.hook_add(UC_HOOK_CODE, self._on_code)
        u.mem_write(MS_CLOCK, struct.pack('<I', 10000))
        u.mem_write(self.state_addr, bytes(64))

    def _ret(self, val=0):
        self.u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
        self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))

    def _on_code(self, u, addr, size, user_data):
        if addr == self.get_addr:
            self._ret(FAKE_STATE)
        elif addr == POOL_INACTIVE:
            self._ret(0)
        elif addr == POOL_AVAIL:
            self._ret(1 if self.pool_avail_flag else 0)
        elif addr == POOL_ALLOC:
            size_req = u.reg_read(UC_ARM_REG_R2)
            if not self.pool_avail_flag:
                self._ret(0)
                return
            self.pool_allocs += 1
            desc_addr = POOL_META + 0x100
            wrap_addr = POOL_META + 0x200
            u.mem_write(desc_addr, struct.pack('<II', POOL_BUF, size_req))
            u.mem_write(wrap_addr, struct.pack('<II', 0, desc_addr))
            self._ret(wrap_addr)
        elif addr == POOL_FREE:
            self.pool_frees += 1
            self._ret(0)
        elif addr == RTOS_SLEEP:
            self.sleeps += 1
            self._ret(0)
        elif addr in (CACHE_CLEAN_INVALIDATE, CACHE_CLEAN):
            self.cache_calls.append((addr, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
            self._ret(0)
        elif addr in self.cp15:
            w1, w2 = self.cp15[addr]
            is_mrc = bool(w1 & 0x10)
            crn = w1 & 15
            rt, crm, op2 = w2 >> 12, w2 & 15, (w2 >> 5) & 7
            reg = UC_ARM_REG_R0 + rt
            if is_mrc and crn == 1 and crm == 0 and op2 == 0:
                u.reg_write(reg, 1)
            elif is_mrc and crn == 2 and crm == 0 and op2 == 2:
                u.reg_write(reg, 0)
            elif not is_mrc and crn == 7 and crm == 8 and op2 == 1:
                va = u.reg_read(reg) & 0xFFFFF000
                if self.par_mode == 'cached':
                    self.last_par = va | (5 << 4) | (1 << 2)
                elif self.par_mode == 'uncached':
                    self.last_par = va
                elif self.par_mode == 'bad_trans':
                    self.last_par = (va + 0x1000) | (5 << 4)
                elif self.par_mode == 'bad_mem':
                    self.last_par = va | (1 << 4)
            elif is_mrc and crn == 7 and crm == 4 and op2 == 0:
                u.reg_write(reg, self.last_par)
            u.reg_write(UC_ARM_REG_PC, (addr + 4) | 1)

    def _on_insn(self, u, user_data):
        pc = u.reg_read(UC_ARM_REG_PC)
        raw = u.mem_read(pc, 4)
        hw0, hw1 = struct.unpack('<HH', raw)
        # MRC/MCR p15 in Thumb-2: hw0 = 0xEE0x / 0xEE1x
        if (hw0 & 0xFFE0) in (0xEE00, 0xEE10) and (hw1 & 0x0F00) == 0x0F00:
            is_mrc = bool(hw0 & 0x10)
            crn = hw0 & 0xF
            rt = (hw1 >> 12) & 0xF
            crm = hw1 & 0xF
            op2 = (hw1 >> 5) & 7
            reg = UC_ARM_REG_R0 + rt
            if is_mrc and crn == 1 and crm == 0 and op2 == 0:     # SCTLR
                u.reg_write(reg, 1)
            elif is_mrc and crn == 2 and crm == 0 and op2 == 2:   # TTBCR
                u.reg_write(reg, 0)
            elif not is_mrc and crn == 7 and crm == 8 and op2 == 1:  # ATS1CPW
                va = u.reg_read(reg) & 0xFFFFF000
                if self.par_mode == 'cached':
                    self.last_par = va | (5 << 4) | (1 << 2)
                elif self.par_mode == 'uncached':
                    self.last_par = va
                elif self.par_mode == 'bad_trans':
                    self.last_par = (va + 0x1000) | (5 << 4)
                elif self.par_mode == 'bad_mem':
                    self.last_par = va | (1 << 4)
            elif is_mrc and crn == 7 and crm == 4 and op2 == 0:   # PAR
                u.reg_write(reg, self.last_par)
            u.reg_write(UC_ARM_REG_PC, (pc + 4) | 1)
            return True
        return False

    def use_par_for(self, pipe=False):
        """Rebuild the hook with a par_for stand-in at FAKE_PAR that runs the chunks last to first,
        alternately as the caller (who 0) and the worker (who 1): the payload must give the same
        bytes in any chunk order with per-core scratch."""
        from z30_extensions.assembly import assemble
        fake = ('push {r4-r9,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;'
                'add r8,r6,r7;subs r8,#1;udiv r8,r8,r7;'
                'fp_lp:subs r8,#1;blt fp_out;mul r1,r8,r7;add r2,r1,r7;cmp r2,r6;it hi;movhi r2,r6;'
                'and r3,r8,#1;mov r0,r5;blx r4;b fp_lp;fp_out:movs r0,#0;pop {r4-r9,pc};')
        self.u.mem_write(FAKE_PAR, assemble(fake, FAKE_PAR, 0x100))
        self.u.mem_write(FAKE_PIPE, assemble(FAKE_PIPE_SRC, FAKE_PIPE, 0x100))
        hook = soft_focus._hook(self.get_addr, self.ctrl['state_offset'], int(self.sf['payload'], 16) & ~1, FAKE_PAR,
                                FAKE_PIPE if pipe else 0)
        self.u.mem_write(self.hook_addr, assemble(hook, self.hook_addr, soft_focus.HOOK_BYTES))

    def set_mode(self, style, level):
        self.u.mem_write(self.state_addr + 0, struct.pack('<I', style))
        self.u.mem_write(self.state_addr + 8, struct.pack('<I', level))

    def run_shot(self, y_bytes, w, h, pitch, fmt=1, site=0x100A619D, kind=3,
                 main_p=Y_BASE, second_p=0, prev_done=0):
        u = self.u
        u.mem_write(Y_BASE, bytes(y_bytes))
        desc = bytearray(32)
        desc[0] = fmt
        struct.pack_into('<H', desc, 2, pitch)
        struct.pack_into('<HH', desc, 10, w, h)
        struct.pack_into('<II', desc, 20, Y_BASE, C_BASE)
        u.mem_write(DESC_ADDR, bytes(desc))
        u.mem_write(ARGS_ADDR, struct.pack('<I', DESC_ADDR))
        u.mem_write(INFO_ADDR + 0x228, bytes([kind]))
        u.mem_write(CTX_BASE + 0x3A4, struct.pack('<I', INFO_ADDR))
        u.mem_write(CTX_BASE + 0x30C, struct.pack('<I', main_p))
        u.mem_write(CTX_BASE + 0x310, struct.pack('<I', second_p))
        u.mem_write(CTX_BASE + 0x320, struct.pack('<I', OUT_ADDR))
        u.mem_write(OUT_ADDR + 0x14, struct.pack('<II', prev_done, prev_done))

        u.reg_write(UC_ARM_REG_CPSR, 0x13 | 0x20)
        u.reg_write(UC_ARM_REG_SP, STACK_BASE + STACK_SIZE - 0x100)
        u.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        u.reg_write(UC_ARM_REG_R0, ARGS_ADDR)
        u.reg_write(UC_ARM_REG_R1, CTX_BASE)
        u.reg_write(UC_ARM_REG_R2, site)
        u.emu_start(self.hook_addr | 1, STOP_ADDR)
        return bytes(u.mem_read(Y_BASE, len(y_bytes)))


def main():
    eg = extract_eg(Path('Z_30_0120.bin').read_bytes())
    h = Harness(eg)
    rng = random.Random(20261206)

    # 1. White Mist & Black Mist across all 3 levels (cached + uncached), byte-exact parity
    for style in (host.STYLE_WHITE, host.STYLE_BLACK):
        for level in (0, 1, 2):
            w, ht, pitch = 192, 128, 256
            src = bytearray(rng.randrange(256) for _ in range(ht * pitch))
            ref = bytearray(src)
            host.soft_plane(ref, w, ht, pitch, style, level)
            h.par_mode = 'cached' if style == host.STYLE_WHITE else 'uncached'
            h.cache_calls.clear()
            h.set_mode(style, level)
            got = h.run_shot(src, w, ht, pitch)
            assert got == bytes(ref), f'Mismatch for style={style} level={level}'
            assert h.pool_allocs == h.pool_frees, 'Pool leak detected!'
            if style == host.STYLE_WHITE:
                assert len(h.cache_calls) > 0, 'Expected cache maintenance on cached plane'
            else:
                assert len(h.cache_calls) == 0, 'Unexpected cache maintenance on uncached plane'
    print('[PASS] White Mist & Black Mist (Low/Mid/Strong, cached/uncached) byte-exact parity')

    # 2. NV12 RAW-only SITE_SECOND
    w, ht, pitch = 320, 200, 320
    src = bytearray(rng.randrange(256) for _ in range(ht * pitch))
    ref = bytearray(src)
    host.soft_plane(ref, w, ht, pitch, host.STYLE_BLACK, 2)
    h.par_mode = 'uncached'
    h.set_mode(host.STYLE_BLACK, 2)
    got = h.run_shot(src, w, ht, pitch, fmt=2, site=0x100A6309, kind=1)
    assert got == bytes(ref)
    assert h.pool_allocs == h.pool_frees
    print('[PASS] NV12 RAW-only SITE_SECOND byte-exact parity')

    # 3. RAW+JPEG deduplication (SITE_SECOND shared plane skipped; PREV_B done flag skipped)
    src = bytearray(rng.randrange(256) for _ in range(64 * 64))
    got = h.run_shot(src, 64, 64, 64, site=0x100A6309, kind=0, main_p=Y_BASE, second_p=Y_BASE)
    assert got == bytes(src), 'Shared SITE_SECOND in RAW+JPEG should be skipped'
    got = h.run_shot(src, 64, 64, 64, site=0x100A66B3, kind=0, prev_done=1)
    assert got == bytes(src), 'Already-done SITE_PREV_B in RAW+JPEG should be skipped'
    print('[PASS] RAW+JPEG deduplication verified')

    # 4. Safety rejections (pool unavailable, bad translation, device memory)
    for name, setup in [
        ('R_POOL', lambda: setattr(h, 'pool_avail_flag', False)),
        ('R_TRANSLATION', lambda: (setattr(h, 'pool_avail_flag', True), setattr(h, 'par_mode', 'bad_trans'))),
        ('R_MEMORY', lambda: setattr(h, 'par_mode', 'bad_mem')),
    ]:
        setup()
        got = h.run_shot(src, 64, 64, 64)
        assert got == bytes(src), f'{name} must leave plane untouched'
        assert h.pool_allocs == h.pool_frees
    print('[PASS] Safety rejections (R_POOL, R_TRANSLATION, R_MEMORY) leave photo untouched')

    # 5. OFF fast-path
    h.pool_avail_flag = True
    h.par_mode = 'cached'
    allocs_before = h.pool_allocs
    h.set_mode(host.STYLE_OFF, 1)
    got = h.run_shot(src, 64, 64, 64)
    assert got == bytes(src) and h.pool_allocs == allocs_before
    print('[PASS] OFF fast-path skips pool and leaves photo untouched')
    # 6. par_for: both passes in chunks, any order, per-core scratch -> the same bytes.
    h.use_par_for()
    for style, (w, ht, pitch), mode in ((host.STYLE_WHITE, (600, 530, 608), 'uncached'),
                                        (host.STYLE_BLACK, (192, 128, 256), 'cached')):
        src = bytearray(rng.randrange(256) for _ in range(ht * pitch))
        ref = bytearray(src)
        host.soft_plane(ref, w, ht, pitch, style, 1)
        h.par_mode = mode
        h.set_mode(style, 1)
        got = h.run_shot(src, w, ht, pitch)
        assert got == bytes(ref), f'par_for mismatch for style={style} {w}x{ht}'
        assert h.pool_allocs == h.pool_frees, 'Pool leak detected!'
    print('[PASS] par_for chunks (reverse order, both who) byte-exact parity')
    # 7. Fused pipeline: the second pass as a strip stage -> the same bytes.
    h.use_par_for(pipe=True)
    for style, (w, ht, pitch), mode in ((host.STYLE_WHITE, (600, 530, 608), 'uncached'),
                                        (host.STYLE_BLACK, (192, 126, 256), 'uncached')):
        src = bytearray(rng.randrange(256) for _ in range(ht * pitch))
        ref = bytearray(src)
        host.soft_plane(ref, w, ht, pitch, style, 1)
        h.par_mode = mode
        h.set_mode(style, 1)
        got = h.run_shot(src, w, ht, pitch)
        assert got == bytes(ref), f'pipeline mismatch for style={style} {w}x{ht}'
        assert h.pool_allocs == h.pool_frees, 'Pool leak detected!'
    print('[PASS] pipeline strips (reverse order, both who) byte-exact parity')

    # Include the 4/8-pixel preview reductions and 16/32-pixel main image
    # cells, with incomplete cells, pitch padding and both gradients.
    for w in (640, 644, 1212, 1620, 2420, 4836):
        ht, pitch = 16, (w + 63) & ~63
        src = bytearray(rng.randbytes(ht * pitch))
        for x in range(0, w, 512):
            for y in range(ht):
                start = y * pitch + x
                length = min(128, w - x)
                src[start:start + length] = bytes([255 if x & 512 else 0]) * length
        for style in (host.STYLE_WHITE, host.STYLE_BLACK):
            for level in range(3):
                ref = bytearray(src)
                host.soft_plane(ref, w, ht, pitch, style, level)
                h.set_mode(style, level)
                assert h.run_shot(src, w, ht, pitch) == ref, (w, style, level)
    print('[PASS] Full cells and partial tails at all six settings')

    print('ALL SOFT FOCUS VERIFICATION CHECKS PASSED!')


if __name__ == '__main__':
    main()
