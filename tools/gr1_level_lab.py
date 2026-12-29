# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20 GR1 experiment. Unicorn only, no device or card output.

Run with python tools/gr1_level_lab.py Z_30_0120.bin (numpy, unicorn).
Stock region writes execute as Thumb. Allocation, frame fences, mask latch,
composition order and the YYUV422+A8 scanout are host-side hypotheses.
"""
import json
from pathlib import Path
import struct
import sys

import numpy as np
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import BASE, StockImage
import test_focus_lock as fixture

W, H = 720, 480
GR0, GR1 = 0x20146000, 0x20147000
MASK = GR1 + 0x5C0
CTX, DESC, STOP = 0x30000000, 0x30000100, 0x30000200
POOL = 0xD0000000
SLOT = 0x100000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def yyuv(frame):
    # Same integer coefficients and byte order as nikon-z30-gpu.h.
    r, g, b = frame[..., :3].astype(np.int32).transpose(2, 0, 1)
    y = ((66*r + 129*g + 25*b + 128) >> 8) + 16
    u = ((-38*r - 74*g + 112*b + 128) >> 8) + 128
    v = ((112*r - 94*g - 18*b + 128) >> 8) + 128
    def pair(c):
        return (c[:, ::2] + c[:, 1::2] + 1) // 2
    return np.stack((y[:, ::2], y[:, 1::2], pair(u), pair(v)), axis=2).astype(np.uint8)


def avoid_ui(frame, ui_alpha):
    """Reference mask only. No assumption that real-time UI alpha is available."""
    protected = ui_alpha.reshape(H, W//2, 2).any(axis=2)
    result = frame.copy()
    result.reshape(H, W//2, 2, 4)[protected] = 0
    return result


def tiles(alpha):
    """Four non-overlapping strips, cropped in both axes, 16x8 grid."""
    rows, cols = np.nonzero(alpha)
    if not rows.size:
        return
    horizontal = np.ptp(cols) >= np.ptp(rows)
    for part in range(4):
        axis, extent = (cols, W) if horizontal else (rows, H)
        # Use grid-aligned boundaries even for the 180 px nominal quarter.
        unit = 16 if horizontal else 8
        lo = part * extent // (4 * unit) * unit
        hi = (part + 1) * extent // (4 * unit) * unit
        keep = (axis >= lo) & (axis < hi)
        if not keep.any():
            continue
        x, y = cols[keep], rows[keep]
        yield (int(x.min() // 16 * 16), int(y.min() // 8 * 8),
               int((x.max() + 16) // 16 * 16), int((y.max() + 8) // 8 * 8))


class Display:
    def __init__(self, eg):
        StockImage(eg)
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(eg) + 4095) & ~4095)
        u.mem_write(BASE, eg)
        u.mem_map(CTX, 0x10000)
        u.mem_map(POOL, SLOT * 2)
        u.mem_map(GR0, 0x2000)
        u.mem_write(CTX, struct.pack('<II', 0x143, 0x4000))
        u.mem_write(GR0, bytes([0xA5]) * 4096)
        self.word(GR0 + 0x200, 0x30016)  # validator reads format from GR0
        self.word(GR1 + 0x200, 0x30016)
        self.word(GR1 + 0x204, W | H << 16)
        self.gr0 = bytes(u.mem_read(GR0, 4096))
        self.writes = []
        u.hook_add(UC_HOOK_MEM_WRITE, lambda uc, op, a, n, v, data: self.writes.append(a),
                   begin=GR0, end=GR1 + 4095)
        self.active = None
        self.retired = None
        self.owned = 0
        self.peak = 0

    def word(self, a, value=None):
        if value is not None:
            self.u.mem_write(a, struct.pack('<I', value))
        return struct.unpack('<I', self.u.mem_read(a, 4))[0]

    def stock(self, entry, index, argument):
        u = self.u
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3),
                              (CTX, 1, index, argument)):
            u.reg_write(reg, value)
        u.reg_write(UC_ARM_REG_SP, CTX + 0xF000)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(entry | 1, STOP, count=2000)
        require(u.reg_read(UC_ARM_REG_PC) == STOP, 'stock region call did not return')
        require(self.gr0 == u.mem_read(GR0, 4096) and all(a >= GR1 for a in self.writes),
                'unexpected GR0 write')
        return u.reg_read(UC_ARM_REG_R0)

    def region(self, index, desc):
        self.u.mem_write(DESC, struct.pack('<HHIIHHHHI', *desc))
        return self.stock(0x102898A2, index, DESC)

    def switch_trace(self, old, new, enable_first):
        """Replay the two native enable orders, observing every intermediate mask."""
        self.word(MASK, old)
        trace = [old]
        for enable in (enable_first, not enable_first):
            for index in range(1, 9):
                if (new if enable else old) & (1 << index):
                    require(not self.stock(0x10289878, index, int(enable)), 'enable failed')
                    trace.append(self.word(MASK))
        require(trace[-1] == new, 'wrong final region mask')
        return [hex(m) for m in trace]

    def fence(self):
        # Synthetic completion event; never infer this from a register write.
        self.retired = None

    def present(self, frame, bad_alpha=False):
        if self.retired is not None or self.word(MASK) != self.owned:
            return False
        slot = 1 if self.active == 0 else 0
        addr = base = POOL + SLOT * slot
        old = self.word(MASK)
        mask = 0
        for i, (x, y, right, bottom) in enumerate(tiles(frame[..., 3])):
            index = 1 + slot * 4 + i
            require(not old & (1 << index), 'region still active')
            tile = frame[y:bottom, x:right]
            h, w = tile.shape[:2]
            alpha = addr + 2*w*h
            end = alpha + w*h
            require(end <= base + SLOT, 'slot exhausted')
            self.u.mem_write(addr, yyuv(tile).tobytes())
            self.u.mem_write(alpha, tile[..., 3].tobytes())
            desc = (w, h, addr, alpha + int(bad_alpha and i == 1), w*2, w, x, y, 0)
            result = self.region(index, desc)
            require(self.word(MASK) == old, 'staging changed live regions')
            if result:
                return False
            mask |= 1 << index
            addr = end
        self.peak = max(self.peak, addr - base)
        # Host latch model only. Native per-bit enable does not prove atomicity.
        self.word(MASK, mask)
        self.owned = mask
        self.retired, self.active = self.active, slot if mask else None
        return True

    def scan(self):
        return scan_regions(self.u, self.word)


def scan_regions(u, word):
    """Reconstruct YYUV + alpha solely from the simulated register page."""
    out = np.zeros((H, W//2, 4), np.uint8)
    alpha = np.zeros((H, W), np.uint8)
    for i in range(1, 9):
        if not word(MASK) & (1 << i):
            continue
        size, ca, aa, cs, stride, pos = (word(GR1 + off + 4*i)
                                         for off in (0x400, 0x47C, 0x4C0, 0x500, 0x540, 0x580))
        w, h = size & 65535, size >> 16
        x, y = pos & 65535, pos >> 16
        require((cs, stride) == (2*w, w) and x+w <= W and y+h <= H, 'bad scan bounds')
        out[y:y+h, x//2:(x+w)//2] = np.frombuffer(u.mem_read(ca, cs*h), np.uint8).reshape(h, w//2, 4)
        alpha[y:y+h, x:x+w] = np.frombuffer(u.mem_read(aa, stride*h), np.uint8).reshape(h, w)
    return out, alpha


def level(roll, pitch=0, grip=0):
    # Reuse the compiled level's geometry, on a fresh private test surface.
    # This is a reference raster, not a camera-side GR1 allocator or renderer.
    model = fixture.FocusLockPayloadTest()
    model.setUp()
    model.fb = [0] * (W*H)
    model.accel_at(roll, pitch)
    model.level(choice=5 | grip << 3)
    rgba = np.asarray(model.fb, dtype='>u4').view(np.uint8).reshape(H, W, 4)[::-1].copy()
    return rgba


def check(source):
    display = Display(extract_eg(Path(source).read_bytes()))
    cases = [(0, 0, 0), (10, 5, 0), (27, -5, 0), (42.5, 0, 0), (42.8, 0, 0),
             (43.1, 0, 0), (90, 0, 1), (-90, 0, 2), (180, 10, 0), (-165, 0, 0)]
    blank = np.zeros((H, W, 4), np.uint8)
    ui = np.zeros((H, W), np.uint8)
    # Synthetic translucent panel and one-pixel focus frame, including odd x.
    ui[110:207, 475:675] = 128
    ui[220:260, [301, 340]] = 255
    ui[[220, 259], 301:341] = 255
    ui[231:250, 353:367] = 64
    removed = 0
    display.word(MASK, 1 << 9)
    require(not display.present(blank) and display.word(MASK) == 1 << 9 and not display.writes,
            'foreign region modified')
    display.word(MASK, 0)
    for j, pose in enumerate(cases):
        frame = level(*pose)
        raw = np.count_nonzero(frame[..., 3])
        frame = avoid_ui(frame, ui)
        removed += int(raw - np.count_nonzero(frame[..., 3]))
        require(frame[..., 3].any(), 'missing level')
        before = display.scan()
        if j > 1:
            require(not display.present(frame), 'unfenced slot reused')
        display.fence()
        if j == 1:
            require(not display.present(frame, bad_alpha=True), 'misaligned alpha accepted')
            require(all(np.array_equal(a, b) for a, b in zip(before, display.scan())), 'torn frame')
        previous = display.word(MASK)
        require(display.present(frame), 'valid frame rejected')
        if j == 1:
            current = display.word(MASK)
            off_first = display.switch_trace(previous, current, False)
            on_first = display.switch_trace(previous, current, True)
            require('0x0' in off_first and hex(previous | current) in on_first,
                    'unexpected region transition')
        color, alpha = display.scan()
        visible = alpha.reshape(H, W//2, 2).any(axis=2)
        require(not (visible & ui.reshape(H, W//2, 2).any(axis=2)).any(), 'UI overlap')
        require(np.array_equal(alpha, frame[..., 3]), 'alpha mismatch')
        require(np.array_equal(color[visible], yyuv(frame)[visible]), 'colour mismatch')
    require(removed > 0, 'no UI conflicts exercised')
    display.fence()
    require(display.present(blank) and not display.scan()[1].any(), 'level did not clear')
    return dict(model='Unicorn + synthetic latch, no hardware', poses=len(cases),
                gr0_writes=0, stock_register_writes=len(display.writes),
                disable_first=off_first, enable_first=on_first,
                protected_pixels_across_poses=removed, peak_slot_bytes=display.peak,
                disabled_mask=display.word(MASK))


if __name__ == '__main__':
    print(json.dumps(check(sys.argv[1] if len(sys.argv) > 1 else ROOT / 'Z_30_0120.bin'), indent=2))
