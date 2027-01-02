# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn ARM emulation verification for in-camera Portrait Skin Softening (F5).

Verifies byte-exact pixel parity between modules/skin_soften/skin_soften.c +
skin_latch and z30_extensions.host.skin_soften.skin_soften_plane across
Low/Mid/Strong, live 0xC259EF18 table, detection-hook latch fallback, multi-face
budget sharing, preview matching, cache ops, pool lease/free, and MMU safety.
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
from z30_extensions.host import skin_soften as host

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
AF_SUBJECTS = 0xC259EF18
AF_PAGE = AF_SUBJECTS & ~0xFFF
Y_BASE = 0x90000000
C_BASE = 0x91000000
POOL_BUF = 0xA0000000
POOL_META = 0xC1B00000
STOP_ADDR = 0x10000100

POOL_INACTIVE = 0x100CC4F2
POOL_ALLOC = 0x100CC512
POOL_FREE = 0x100CC588
POOL_AVAIL = 0x100CC63C
CACHE_CLEAN_INVALIDATE = 0x10204B7C
CACHE_CLEAN = 0x10204B0C
MS_CLOCK = 0xC18EB098


class Harness:
    def __init__(self, eg_bytes):
        self.out, self.report = build(eg_bytes, 'skin-soften')
        self.ctrl = self.report['features']['skin_soften_control']
        self.sk = self.report['features']['skin_soften']
        self.get_addr = int(self.report['features']['menu_framework']['functions']['get'], 16) & ~1
        self.hook_addr = int(self.sk['hook'], 16) & ~1
        self.latch_addr = int(self.sk['latch'], 16) & ~1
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
        u.mem_map(AF_PAGE, 0x10000, UC_PROT_ALL)
        u.mem_map(Y_BASE, 0x200000, UC_PROT_ALL)
        u.mem_map(C_BASE, 0x200000, UC_PROT_ALL)
        u.mem_map(POOL_BUF, 0x100000, UC_PROT_ALL)
        u.mem_map(POOL_META, 0x10000, UC_PROT_ALL)

        self.par_mode = 'cached'
        self.pool_avail_flag = True
        self.pool_allocs = 0
        self.pool_frees = 0
        self.cache_calls = []
        self.last_par = 0

        self.cp15 = {}
        pay_lo = int(self.sk['payload'], 16) & ~1
        pay_code = bytes(u.mem_read(pay_lo, self.sk['payload_bytes']))
        for off in range(0, len(pay_code) - 3, 2):
            w1, w2 = struct.unpack_from('<2H', pay_code, off)
            if (w1 & 0xFF00) == 0xEE00 and ((w2 >> 8) & 15) == 15 and (w2 & 0x10):
                self.cp15[pay_lo + off] = (w1, w2)
        assert self.cp15, 'no CP15 instructions found in skin_soften payload'

        u.hook_add(UC_HOOK_CODE, self._on_code)
        u.mem_write(MS_CLOCK, struct.pack('<I', 10000))
        u.mem_write(self.state_addr, bytes(160))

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
        if (hw0 & 0xFFE0) in (0xEE00, 0xEE10) and (hw1 & 0x0F00) == 0x0F00:
            is_mrc = bool(hw0 & 0x10)
            crn = hw0 & 0xF
            rt = (hw1 >> 12) & 0xF
            crm = hw1 & 0xF
            op2 = (hw1 >> 5) & 7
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
            u.reg_write(UC_ARM_REG_PC, (pc + 4) | 1)
            return True
        return False

    def set_level(self, level):
        self.u.mem_write(self.state_addr + 0, struct.pack('<I', level))

    def set_clock(self, ms):
        self.u.mem_write(MS_CLOCK, struct.pack('<I', ms))

    def set_subjects(self, gw, gh, entries):
        """entries: list of (kind, cx, cy, fw, fh)."""
        buf = bytearray(0x3C + 16 * 0x40)
        struct.pack_into('<HH', buf, 0x0A, gw, gh)
        struct.pack_into('<I', buf, 0x38, len(entries))
        for i, (kind, cx, cy, fw, fh) in enumerate(entries):
            off = 0x3C + i * 0x40
            buf[off + 4] = kind
            struct.pack_into('<hhhh', buf, off + 6, cx, cy, fw, fh)
        self.u.mem_write(AF_SUBJECTS, bytes(buf))

    def run_latch(self):
        u = self.u
        u.reg_write(UC_ARM_REG_CPSR, 0x13 | 0x20)
        u.reg_write(UC_ARM_REG_SP, STACK_BASE + STACK_SIZE - 0x100)
        u.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        u.emu_start(self.latch_addr | 1, STOP_ADDR)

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


def make_face_plane(rng, w, h, pitch):
    """Smooth skin base with small blemishes + sharp eye edges so all F5 paths exercise."""
    buf = bytearray(h * pitch)
    for y in range(h):
        for x in range(w):
            v = 140 + ((x * 3 + y * 2) & 7) + rng.randint(-10, 10)
            if (x % 29 == 0) and (y % 23 == 0):
                v -= 14  # small blemish within thr
            if 50 <= x <= 70 and y == 60:
                v = 30   # strong eye/brow edge to exercise gradient gate
            buf[y * pitch + x] = max(0, min(255, v))
    return buf


def main():
    eg = extract_eg(Path('Z_30_0120.bin').read_bytes())
    h = Harness(eg)
    rng = random.Random(20261207)

    # 1. Live 0xC259EF18 table (ignoring animal kind=2), Low/Mid/Strong, cached & uncached
    gw, gh = 408, 272  # 3:2 grid
    w, ht, pitch = 240, 160, 256
    entries = [
        (2, 100, 100, 60, 60),   # animal -> ignored
        (1, 200, 130, 110, 120), # human face 1
        (1, 310, 140, 80, 90),   # human face 2
    ]
    human_faces = [(200, 130, 110, 120), (310, 140, 80, 90)]

    for level in (1, 2, 3):
        src = make_face_plane(rng, w, ht, pitch)
        ref = bytearray(src)
        done_ref, chg_ref = host.skin_soften_plane(ref, w, ht, pitch, level, gw, gh, human_faces)
        assert done_ref == 2 and chg_ref > 0

        h.par_mode = 'cached' if level == 1 else 'uncached'
        h.cache_calls.clear()
        h.set_level(level)
        h.set_subjects(gw, gh, entries)
        got = h.run_shot(src, w, ht, pitch)
        assert got == bytes(ref), f'Mismatch at level={level}'
        assert struct.unpack('<II', h.u.mem_read(h.state_addr + 36, 8)) == (done_ref, chg_ref)
        assert h.pool_allocs == h.pool_frees, 'Pool leak!'
        if level == 1:
            assert len(h.cache_calls) > 0
        else:
            assert len(h.cache_calls) == 0
    print('[PASS] Live 0xC259EF18 multi-face (Low/Mid/Strong, animal skipped, cached/uncached) byte-exact parity')

    # 2. Preview plane matching after SITE_MAIN (reuses shot cache even when live table is cleared)
    h.set_subjects(gw, gh, [])  # live table cleared after shutter!
    pw, ph, ppitch = 120, 80, 128
    psrc = make_face_plane(rng, pw, ph, ppitch)
    pref = bytearray(psrc)
    done_p, chg_p = host.skin_soften_plane(pref, pw, ph, ppitch, 3, gw, gh, human_faces)
    assert done_p == 2 and chg_p > 0
    pgot = h.run_shot(psrc, pw, ph, ppitch, site=0x100A6545)
    assert pgot == bytes(pref), 'Preview softening mismatch'
    print('[PASS] Preview plane matches softened main shot via shot cache')

    # Reuse INFO_ADDR for a new RAW+JPEG shot with no face. Neither its second
    # full-size plane nor any preview may inherit the previous portrait.
    assert h.run_shot(src, w, ht, pitch, kind=0) == src
    assert h.run_shot(src, w, ht, pitch, site=0x100A6309, kind=0, second_p=Y_BASE + 0x10000) == src
    for site in (0x100A6545, 0x100A66B3, 0x100A684F):
        assert h.run_shot(psrc, pw, ph, ppitch, site=site, kind=0) == psrc
    print('[PASS] Reused shot info cannot carry face boxes into a faceless shot')

    # 3. Detection-hook latch fallback (latch at t=20000, clear 0xC259EF18, shoot at t=20500)
    h.set_clock(20000)
    h.set_level(2)
    h.set_subjects(gw, gh, entries)
    h.run_latch()
    h.set_subjects(gw, gh, [])  # cleared during shutter release
    h.set_clock(20500)
    src = make_face_plane(rng, w, ht, pitch)
    ref = bytearray(src)
    host.skin_soften_plane(ref, w, ht, pitch, 2, gw, gh, human_faces)
    got = h.run_shot(src, w, ht, pitch)
    assert got == bytes(ref), 'Latch fallback mismatch'
    print('[PASS] Detection-hook latch fallback produces byte-exact parity when live table clears')

    # 4. Stale latch (> 2000 ms) ignored -> photo untouched
    h.set_clock(23000)
    got = h.run_shot(src, w, ht, pitch)
    assert got == bytes(src), 'Stale latch should not soften'
    print('[PASS] Stale latch (> 2000 ms) safely ignored')

    # 5. Safety rejections (R_POOL, R_TRANSLATION, R_MEMORY) & OFF fast-path
    h.set_subjects(gw, gh, entries)
    for name, setup in [
        ('R_POOL', lambda: setattr(h, 'pool_avail_flag', False)),
        ('R_TRANSLATION', lambda: (setattr(h, 'pool_avail_flag', True), setattr(h, 'par_mode', 'bad_trans'))),
        ('R_MEMORY', lambda: setattr(h, 'par_mode', 'bad_mem')),
    ]:
        setup()
        got = h.run_shot(src, w, ht, pitch)
        assert got == bytes(src), f'{name} must leave plane untouched'
        assert h.pool_allocs == h.pool_frees
    h.pool_avail_flag = True
    h.par_mode = 'cached'
    allocs_before = h.pool_allocs
    h.set_level(0)
    got = h.run_shot(src, w, ht, pitch)
    assert got == bytes(src) and h.pool_allocs == allocs_before
    print('[PASS] Safety rejections & OFF fast-path verified')
    print('ALL SKIN SOFTENING VERIFICATION CHECKS PASSED!')


if __name__ == '__main__':
    main()
