# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the focus limit payload (modules/focus_lock, features/photo/focus_lock.py).

The payload itself, run with stubbed firmware calls: the distance text, the menu
actions and the file, the drive target clamp (closed loop on the reported distance),
the readout's gating and erase. Then the full EG: the lens drive builder 0x100F7CC4
fills the command buffer with the clamped target. Needs unicorn (the EG test also the
stock firmware).
"""
import struct, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                   UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC)
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.features.photo.focus_lock_payload import CODE

LOAD, STACK, RET, POOL = 0x30000000, 0x20008000, 0x10310000, 0x20100000
CELL, DIST, SERIAL, POS, SCALE, FOCAL, CLOCK = 0xC1832D3C, 0xC2502438, 0xC2502558, 0xC237F588, 0xC237C814, 0xC2016DE4, 0xC18EB098
TARGET, VIEW, PHASE, BUSY0, BUSY1 = 0xC1808758, 0xC18292AC, 0xC181F6FC, 0xC2016904, 0xC20168F8
DRIVE, DRAW, MENU, STATE, TEXT, LEVEL = 0, 4, 8, 12, 16, 20
ACC, LVDESC = 0xC1D413AC, 0x20017000
ATLAS = 0x2001F000
HORIZON = 436 - 60                         # one side of the Type A horizon (LV_HALF - LV_GAP)


def code(metres):
    """The lens's distance word for metres (code x 256, metres = 0.01 * 10 ** (v / 10240))."""
    import math
    return round(10240 * math.log10(metres / 0.01))


@unittest.skipIf(Uc is None, 'needs unicorn')
class FocusLockPayloadTest(unittest.TestCase):
    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for a, n in ((LOAD, 0x10000), (0x20000000, 0x20000), (0xC1800000, 0x100000), (0xC2000000, 0x100000),
                     (0xC2300000, 0x100000), (0xC2500000, 0x10000), (0x10200000, 0x400000), (0xC1D00000, 0x100000),
                     (POOL, 0x100000)):
            u.mem_map(a, n)
        u.mem_write(LOAD, bytes(CODE))
        self.files = {}                       # path -> bytes
        self.rects = []
        self.images = []
        self.fail_open = False
        # a fake glyph table (v66 rectangles): 14 entries {rects, 1 white, 0 dark, drawn width}; glyph i
        # is one white rectangle i + 1 wide, 24 high (its width tells the glyph)
        for i in range(14):
            u.mem_write(0x20018000 + 0x100 * i, bytes((0, 0, i + 1, 24)))
        u.mem_write(ATLAS, b''.join(struct.pack('<IHHHH', 0x20018000 + 0x100 * i, 1, 0, 14 if i < 12 else 24, 0)
                                    for i in range(14)))
        self.paint_state = {0x1105: 0x1F01, 0xC1A0: 17}
        self.fill = 0x4523
        self.blend = 0
        self.matrix = [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0]
        self.loaded = []
        self.pixels = []                      # ('read' | 'write', x, y, w, h, stride, format)
        self.mode = 0
        # v101: the screen layer, 720 x 480 RGBA words, y up (row 0 at the bottom, as OpenVG)
        self.fb = [self.background(x, y) for y in range(480) for x in range(720)]
        self.scissoring, self.scissor = 0, []
        self.pool = POOL
        self.u.mem_write(TARGET, b'\x02'); self.u.mem_write(PHASE, b'\x01')
        self.set_lens(serial=20700299, metres=2.0, pos=200, scale=50, focal=160)
        self.clock(1000)

        def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
        def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        def cstr(a): return bytes(u.mem_read(a, 64)).split(b'\0')[0].decode()
        self.fds = {}

        def hook(uc, addr, size, _):
            if addr == 0x10211F4C:                                     # pool alloc
                a = self.pool; self.pool += (r(0) + 15) & ~15; ret(a)
            elif addr == 0x102C89C4:                                   # raw open(path, flags, mode)
                p, flags = cstr(r(0)), r(1)
                if self.fail_open: ret(-1); return
                if flags == 0:                                         # read
                    if p in self.files: fd = 3 + len(self.fds); self.fds[fd] = [p, 'r', 0]; ret(fd)
                    else: ret(-1)
                    return
                self.assertEqual(flags, 0x301)                         # write, create, truncate (the stock save's)
                fd = 3 + len(self.fds); self.fds[fd] = [p, 'w', 0]; self.files[p] = b''; ret(fd)
            elif addr == 0x102C8AFC:                                   # the create-only open: never used
                self.fail('0x102C8AFD used')
            elif addr == 0x102C8A3A:                                   # read
                p, mode, pos = self.fds[r(0)]; data = self.files[p][pos:pos + r(2)]
                u.mem_write(r(1), data); u.mem_write(r(3), struct.pack('<I', len(data))); self.fds[r(0)][2] += len(data); ret(0)
            elif addr == 0x102C8A6A:                                   # write
                p = self.fds[r(0)][0]; self.files[p] += bytes(u.mem_read(r(1), r(2)))
                u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
            elif addr == 0x102C89EE:                                   # close
                ret(0)
            elif addr == 0x1047743C:                                   # rect
                rc = struct.unpack('<4iI', u.mem_read(r(0), 20))
                self.rects.append(rc + (self.blend,))
                self.paint(*rc)
                self.fill = 0
                self.paint_state.update({0x1105: 0, 0xC1A0: 0})
                if rc[4] == 0xFFFFFFFF and rc[3] == 24:                # a glyph: (index, x, top, w, h)
                    self.images.append((rc[2] - 1, rc[0], 480 - rc[1] - rc[3], rc[2], rc[3]))
                ret(0)
            elif addr == 0x10477C9C:                                   # stock image draw
                dsc = bytes(u.mem_read(r(0), 0x5C))
                pixels = struct.unpack_from('<I', dsc, 8)[0]
                x0, y0, x1, y1 = struct.unpack_from('<4h', dsc, 0x18)
                self.images.append((self.atlas_index.get(pixels, -1), x0, y0, x1 - x0, y1 - y0)); ret(0)
            elif addr == 0x1050AD82:
                self.assertEqual(r(0), 2)
                ret(self.fill)
            elif addr == 0x1050AD66:
                self.assertEqual(r(1), 2)
                self.fill = r(0)
                ret(0)
            elif addr == 0x1050A47C:                                   # vgGeti
                ret(self.mode if r(0) == 0x1100 else self.scissoring if r(0) == 0x1131 else self.paint_state.get(r(0), self.blend))
            elif addr == 0x1050A406:                                   # vgSeti
                if r(0) == 0x1100: self.mode = r(1)
                elif r(0) == 0x1131: self.scissoring = r(1)
                elif r(0) in self.paint_state: self.paint_state[r(0)] = r(1)
                else: self.blend = r(1)
                ret(0)
            elif addr == 0x1050A442:                                   # vgSetiv(VG_SCISSOR_RECTS, n, values)
                self.assertEqual(r(0), 0x1106)
                self.scissor = list(struct.unpack(f'<{r(1)}i', u.mem_read(r(2), 4 * r(1)))) if r(1) else []; ret(0)
            elif addr == 0x1050A4D0:                                   # vgGetiv
                if r(1): u.mem_write(r(2), struct.pack(f'<{r(1)}i', *(self.scissor + [0] * r(1))[:r(1)]))
                ret(0)
            elif addr == 0x1050A496:                                   # vgGetVectorSize
                ret(len(self.scissor))
            elif addr == 0x1050A34E:                                   # vgGetMatrix
                u.mem_write(r(0), struct.pack('<9f', *self.matrix)); ret(0)
            elif addr == 0x1050A336:                                   # vgLoadMatrix
                self.matrix = list(struct.unpack('<9f', u.mem_read(r(0), 36))); self.loaded.append(self.matrix); ret(0)
            elif addr in (0x1050B0F4, 0x1050AFB8):                     # vgReadPixels / vgWritePixels
                sp = u.reg_read(UC_ARM_REG_SP)
                y, w, h = struct.unpack('<3i', u.mem_read(sp, 12))
                self.pixels.append(('read' if addr == 0x1050B0F4 else 'write', r(3), y, w, h, r(1), r(2), r(0)))
                x, data, stride = r(3), r(0), r(1)
                for j in range(h):
                    row = (y + j) * 720 + x
                    if addr == 0x1050B0F4:
                        u.mem_write(data + j * stride, struct.pack(f'<{w}I', *self.fb[row:row + w]))
                    else:
                        self.fb[row:row + w] = struct.unpack(f'<{w}I', u.mem_read(data + j * stride, 4 * w))
                ret(0)
        for a in (0x10477C9C, 0x10211F4C, 0x102C89C4, 0x102C8AFC, 0x102C8A3A, 0x102C8A6A, 0x102C89EE, 0x1047743C, 0x1050A47C, 0x1050A406,
                  0x1050A34E, 0x1050A336, 0x1050B0F4, 0x1050AFB8, 0x1050A442, 0x1050A4D0, 0x1050A496, 0x1050AD82, 0x1050AD66):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)

    @staticmethod
    def background(x, y):
        return 0x10203000 | ((x * 7 + y * 13) & 0xFF)

    def paint(self, x, y, w, h, rgba):
        """a stock rectangle on the screen model: through the path matrix, clipped by the scissor"""
        m = self.matrix if self.mode == 0x1400 else [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0]
        corners = [(m[0] * px + m[3] * py + m[6], m[1] * px + m[4] * py + m[7])
                   for px, py in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
        lo_x = max(0, int(min(c[0] for c in corners))); hi_x = min(720, int(max(c[0] for c in corners)) + 1)
        lo_y = max(0, int(min(c[1] for c in corners))); hi_y = min(480, int(max(c[1] for c in corners)) + 1)
        def inside(px, py):
            sign = 0
            for i in range(4):
                (ax, ay), (bx, by) = corners[i], corners[(i + 1) % 4]
                cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
                if cross:
                    if sign and (cross > 0) != (sign > 0): return False
                    sign = cross
            return True
        clips = [self.scissor[i:i+4] for i in range(0, len(self.scissor), 4)]
        for py in range(lo_y, hi_y):
            for px in range(lo_x, hi_x):
                if self.scissoring and not any(a <= px < a + w and b <= py < b + h for a, b, w, h in clips):
                    continue
                if inside(px + 0.5, py + 0.5):
                    # Model opaque destination protection (no AA or partial-alpha colour math).
                    if self.blend == 0x2002 and self.fb[py * 720 + px] & 255 == 255:
                        continue
                    self.fb[py * 720 + px] = rgba

    def set_lens(self, serial=None, metres=None, pos=None, scale=None, focal=None, raw=None):
        u = self.u
        if serial is not None: u.mem_write(SERIAL, struct.pack('<I', serial))
        if metres is not None or raw is not None: u.mem_write(DIST, struct.pack('<H', raw if raw is not None else code(metres)))
        if pos is not None: u.mem_write(POS, struct.pack('<h', pos))
        if scale is not None: u.mem_write(SCALE, bytes([scale]))
        if focal is not None: u.mem_write(FOCAL, struct.pack('<H', focal))

    def clock(self, ms):
        self.u.mem_write(CLOCK, struct.pack('<I', ms))

    def call(self, off, *args):
        u = self.u
        for i, v in enumerate(args):
            u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[i], v & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start((LOAD + off) | 1, RET, count=2_000_000)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        return u.reg_read(UC_ARM_REG_R0)

    def drive(self, target, speed=0x1AB6):
        P = 0x20001000
        self.u.mem_write(P, struct.pack('<iHH', target, speed, 0))
        self.call(DRIVE, P, 0x48)
        return struct.unpack('<i', self.u.mem_read(P, 4))[0]

    def shown(self):
        """The text drawn last: rect colours other than the box and the erase."""
        return [r for r in self.rects if r[4] not in (0, 0x90)]

    def at(self, metres, scale=50):
        """The lens at metres, its position on a fixed linear map (position = 1000 - code / 32)."""
        self.set_lens(metres=metres, pos=1000 - code(metres) // 32, scale=scale)
        return 1000 - code(metres) // 32

    def visible(self):
        return [r for r in self.rects if r[4] != 0]

    # -- tests ------------------------------------------------------------------------
    def test_defaults_without_a_file_and_off_leaves_drives_alone(self):
        self.assertEqual(self.call(STATE), 1)                          # ON without a file
        self.assertEqual(self.drive(700), 700)                         # no limit for this lens
        self.assertEqual(self.call(MENU, 0), 1)                        # OFF, saved
        self.assertEqual(self.call(STATE), 0)
        self.assertIn('A:\\WL-FOCUS.CFG', self.files)

    def test_limits_are_saved_per_lens_and_restored(self):
        self.set_lens(metres=0.8, scale=30)
        self.assertEqual(self.call(MENU, 2), 1)                        # near = 0.8 m
        self.set_lens(metres=5.0, scale=80)
        self.assertEqual(self.call(MENU, 3), 1)                        # far = 5 m
        data = self.files['A:\\WL-FOCUS.CFG']
        self.assertEqual(len(data), 8 + 16 * 12 + 4)
        magic, on, key, near, far, ns, fs = struct.unpack_from('<IIIHHBB', data)
        self.assertEqual((magic, on, key), (0x324C4657, 1, 20700299))
        self.assertEqual((near, far, ns, fs), (code(0.8), code(5.0), 30, 80))
        # a fresh boot reads it back; another lens has no limit
        files = self.files; self.setUp(); self.files = files
        self.set_lens(metres=0.5, pos=400, scale=10)
        self.assertEqual(self.drive(450), 450)                         # not loaded yet (no live view): stock
        self.call(DRAW, ATLAS)                                         # v97: a draw never reads the file
        self.assertEqual(self.drive(450), 450)
        self.call(STATE)                                               # the IMU task's loader (3 s after boot) does
        self.assertEqual(self.drive(450), 400)                         # beyond the near limit, nothing learned: held
        self.set_lens(serial=1234)
        self.assertEqual(self.drive(450), 450)

    def menu_text(self, row):
        a = self.call(TEXT, row)
        raw = bytes(self.u.mem_read(a, 24))
        self.assertIn(0, raw)
        return raw[:raw.index(0)].decode('ascii')

    def test_menu_texts_show_the_lens_and_its_limits(self):
        self.set_lens(focal=500)
        self.assertEqual(self.menu_text(6), 'SN 20700299 50mm')
        self.assertEqual((self.menu_text(2), self.menu_text(3)), ('-1', '-1'))   # not set
        self.set_lens(metres=0.8, scale=30); self.call(MENU, 2)
        self.set_lens(metres=5.0, scale=80); self.call(MENU, 3)
        self.assertEqual((self.menu_text(2), self.menu_text(3)), ('0.80m', '5.00m'))
        self.set_lens(metres=15.0, scale=95); self.call(MENU, 3)
        self.assertEqual(self.menu_text(3), '15.0m')
        self.set_lens(serial=0)
        self.assertEqual((self.menu_text(6), self.menu_text(2)), ('No lens', '-1'))

    def test_reset_this_lens_and_all_lenses(self):
        self.set_lens(metres=0.8, scale=30); self.call(MENU, 2)
        self.set_lens(serial=1234, metres=0.6, scale=20); self.call(MENU, 2)
        self.assertEqual(self.menu_text(2), '0.60m')
        self.assertEqual(self.call(MENU, 4), 1)                        # this lens (1234)
        self.assertEqual(self.menu_text(2), '-1')
        self.set_lens(serial=20700299)
        self.assertEqual(self.menu_text(2), '0.80m')                   # the other lens kept
        self.assertEqual(self.call(MENU, 5), 1)                        # every lens
        self.assertEqual(self.menu_text(2), '-1')
        data = self.files['A:\\WL-FOCUS.CFG']
        self.assertEqual(data[8:8 + 16 * 12], bytes(16 * 12))         # saved cleared
        self.assertEqual(struct.unpack_from('<I', data, 4)[0], 1)      # ON kept
        self.set_lens(serial=0)
        self.assertEqual(self.call(MENU, 4), 0)                        # no lens: the error

    def test_saving_twice_overwrites(self):
        self.assertEqual(self.call(MENU, 0), 1)
        self.assertEqual(self.call(MENU, 1), 1)
        self.assertEqual(len(self.files['A:\\WL-FOCUS.CFG']), 204)
        self.assertEqual(struct.unpack_from('<I', self.files['A:\\WL-FOCUS.CFG'], 4)[0], 1)

    def test_no_card_fails_the_menu(self):
        self.fail_open = True
        self.assertEqual(self.call(MENU, 0), 0)

    def test_a_corrupt_or_v59_file_is_ignored(self):
        self.files['A:\\WL-FOCUS.CFG'] = bytes(204)
        self.assertEqual(self.call(STATE), 1)

    def test_the_near_limit_is_never_passed(self):
        # v60: AF heads for 0.5 m with a 1 m near limit; the lens has been seen at 3 m and 2 m:
        # the target stops just inside 1 m, it never goes past and comes back (v59 did)
        self.at(1.0); self.call(MENU, 2)
        lim = 1000 - (code(1.0) + 48) // 32
        self.call(DRAW, ATLAS)
        for m in (3.0, 2.0):
            p = self.at(m); self.assertEqual(self.drive(p), p)          # free: learning
        t = self.drive(1000 - code(0.5) // 32)
        self.assertLessEqual(t, 1000 - code(1.0) // 32)                # not past 1 m
        self.assertLessEqual(abs(t - lim), 2, (t, lim))                 # just inside
        self.at(1.2)
        self.assertEqual(self.drive(1000 - code(0.3) // 32), t)        # every later target too
        self.assertEqual(self.drive(1000 - code(4.0) // 32), 1000 - code(4.0) // 32)   # outward: free
        self.set_lens(focal=500)                                       # zoomed: the map is forgotten
        self.set_lens(metres=2.0, pos=700)                             # (another map at this zoom)
        self.assertEqual(self.drive(900), 900)                         # one distance known: nothing to bound with yet

    def test_the_far_limit_is_never_passed_and_the_stock_move_to_infinity(self):
        self.at(3.0, scale=70); self.call(MENU, 3)                     # far limit 3 m
        for m in (1.0, 1.5):
            p = self.at(m); self.drive(p)
        t = self.drive(1000 - code(10.0) // 32)
        self.assertGreaterEqual(t, 1000 - code(3.0) // 32)             # not past 3 m
        self.assertEqual(self.drive(-500, speed=0x3FFF), -500)         # the stock move to infinity: never clamped

    def test_without_a_map_the_v59_hold(self):
        self.set_lens(metres=1.0, scale=40, pos=150)
        self.call(MENU, 2)                                             # near limit 1.0 m (one sample: 150)
        self.set_lens(focal=200, metres=0.95, pos=160)                 # zoomed: no map; just past the limit
        self.assertEqual(self.drive(300), 160)                         # held where it is

    def test_near_at_the_near_end_and_far_at_infinity_clear(self):
        self.set_lens(metres=1.0, scale=40)
        self.call(MENU, 2); self.set_lens(metres=4.0, scale=80); self.call(MENU, 3)
        self.set_lens(metres=0.24, scale=0); self.call(MENU, 2)       # at the near end: no near limit
        self.set_lens(metres=9.4, scale=100); self.call(MENU, 3)      # at infinity: no far limit
        near, far = struct.unpack_from('<HH', self.files['A:\\WL-FOCUS.CFG'], 12)
        self.assertEqual((near, far), (0, 0))

    def test_a_far_limit_nearer_than_the_near_one_replaces_it(self):
        self.set_lens(metres=2.0, scale=50); self.call(MENU, 2)       # near 2 m
        self.set_lens(metres=1.0, scale=40); self.call(MENU, 3)       # far 1 m: the near one goes
        near, far = struct.unpack_from('<HH', self.files['A:\\WL-FOCUS.CFG'], 12)
        self.assertEqual((near, far), (0, code(1.0)))

    def test_no_distance_no_limit(self):
        self.set_lens(raw=0)                                           # a third-party lens
        self.assertEqual(self.call(MENU, 2), 0)                        # the menu shows the error

    def text(self):
        """The glyph indices drawn as the distance (the images at the text row, left to right)."""
        return [i for i, x, y, w, h in sorted(self.images, key=lambda e: e[1]) if y == 361]

    def test_the_scale_shows_while_the_ring_turns_only(self):
        self.call(STATE)                                               # loaded (the IMU task's loader)
        self.call(DRAW, ATLAS)
        self.assertEqual(self.rects + self.images, [])                 # nothing changed: nothing drawn
        self.set_lens(metres=1.5, scale=40); self.clock(1100); self.call(DRAW, ATLAS)
        self.assertTrue(self.images)                                   # the ring moved it (no AF drive)
        self.assertEqual(self.text(), [1, 10, 5, 11])                  # 1.5m in the stock-font images
        self.assertEqual([i for i, *_ in self.images if i >= 12], [])   # v62: no box, no icons of ours
        self.assertTrue(all(abs((x + w / 2) - 361) < 40 for i, x, y, w, h in self.images))   # over the stock scale
        n = len(self.rects); self.clock(1150); self.call(DRAW, ATLAS)
        self.assertEqual(len(self.rects), n)                           # unchanged: not redrawn at once
        self.clock(1450); self.call(DRAW, ATLAS)
        self.assertGreater(len(self.rects), n)                         # v63b: redrawn while shown (v66: every 300 ms)
        self.assertTrue(all(y + h <= 386 for i, x, y, w, h in self.images))   # above the stock scale line
        self.clock(4000); self.rects = []; self.images = []; self.call(DRAW, ATLAS)
        self.assertEqual(len(self.rects), 1)                           # 1.5 s after it stopped: one erase
        self.assertEqual(self.rects[0][4:], (0, 0x2000))               # colour 0 in VG_BLEND_SRC
        self.assertEqual(self.blend, 0)                                # blend restored
        # AF moves the lens (drive commands): no scale
        self.clock(4000); self.drive(100); self.set_lens(metres=4.0, scale=70); self.rects = []; self.images = []
        self.clock(4100); self.call(DRAW, ATLAS)
        self.assertEqual(self.images, [])
        self.u.mem_write(VIEW, b'\x01')                               # not the photo live view
        self.set_lens(metres=3.0); self.clock(6000); self.call(DRAW, ATLAS)
        self.assertEqual(self.rects, [])
        self.u.mem_write(VIEW, b'\x00'); self.u.mem_write(BUSY0, b'\x01')   # a setting page over it
        self.call(DRAW, ATLAS); self.assertEqual(self.rects, [])

    def test_the_text(self):
        for metres, text in ((0.45, [0, 10, 4, 5, 11]), (2.34, [2, 10, 3, 11]), (9.96, [1, 0, 11]), (99.7, [12]),
                             (15.2, [1, 5, 11]), (0.24, [0, 10, 2, 4, 11])):
            with self.subTest(metres=metres):
                self.setUp(); self.call(STATE)
                self.set_lens(metres=4.0, scale=60)
                self.call(DRAW, ATLAS)
                self.set_lens(metres=metres, scale=50)
                self.clock(1200); self.images = []
                self.call(DRAW, ATLAS)
                self.assertEqual(self.text(), text)
        self.setUp(); self.call(STATE); self.call(DRAW, ATLAS)
        self.set_lens(metres=20, scale=100); self.clock(1200); self.images = []
        self.call(DRAW, ATLAS)
        self.assertEqual(self.text(), [12])                            # infinity

    def test_a_draw_never_opens_a_file(self):
        # v97 (review of PR 50): no blocking SD access in the renderer hook
        opened = []
        self.u.hook_add(UC_HOOK_CODE, lambda uc, a, size, _: opened.append(a), begin=0x102C89C4, end=0x102C89C5)
        for t in (1000, 1100, 1200):
            self.set_lens(metres=t / 1000); self.clock(t); self.call(DRAW, ATLAS)
        self.assertEqual(opened, [])
        self.assertEqual(self.rects + self.images, [])                 # nothing loaded yet: nothing drawn
        self.call(STATE)
        self.assertEqual(len(opened), 1)                               # the loader's read

    def test_a_limit_at_the_top_code_reads_inside_the_map(self):
        # v97 (review of PR 50): near >= 65488 made position_at read map[256]
        self.call(STATE)
        self.set_lens(raw=0xFFF0, pos=0, scale=99); self.call(MENU, 2)
        self.set_lens(raw=0x0800, pos=600, scale=10)
        self.drive(700)                                                # runs position_at(0xFFF0 + MARGIN) safely

    def test_off_shows_nothing(self):
        self.call(MENU, 0)
        self.call(DRAW, ATLAS); self.set_lens(metres=1.5); self.clock(1100); self.call(DRAW, ATLAS)
        self.assertEqual(self.rects, [])

    # -- v98: the Type A level ------------------------------------------------------------
    def accel(self, x, y, z):
        self.u.mem_write(0xC1807DDC + 4, struct.pack('<I', ACC))
        self.u.mem_write(ACC + 0x22, struct.pack('<3h', x, y, z))

    def tilt(self, degrees, pitch=0):
        import math
        a = math.radians(degrees)
        self.accel(int(16384 * math.cos(a)), int(-16384 * math.sin(a)), pitch)

    def ours(self):
        """the rectangles except the clear of the stock level's own box (v99b)"""
        return [r for r in self.rects if r[:4] != (246, 126, 228, 228)]

    def level(self, choice=1, desc=None):
        d = desc if desc is not None else (bytes(4) + bytes(4) + bytes(8) + bytes(4) + struct.pack('<2H', 228, 228)
                                            + struct.pack('<4H', 246, 126, 474, 354) + struct.pack('<I', 0x40404080))
        d = struct.pack('<I', 1) + d[4:]
        self.u.mem_write(LVDESC, d + bytes(0x40))
        return self.call(LEVEL, LVDESC, choice)

    def other_image(self, choice=1):
        other = bytes(20) + struct.pack('<2H', 36, 36) + struct.pack('<4H', 2, 0x138, 0x26, 0x15C)
        self.u.mem_write(LVDESC, other + bytes(0x40))
        return self.call(LEVEL, LVDESC, choice)

    @staticmethod
    def in_stock_box(x, y):
        return 246 <= x < 474 and 126 <= y < 354

    def outside(self):
        """the screen outside the stock level's box (the box is the stock's, cleared before each draw)"""
        return {(x, y): self.fb[y * 720 + x] for y in range(480) for x in range(720) if not self.in_stock_box(x, y)}

    def changed_outside(self):
        return {p for p, v in self.outside().items() if v != self.background(*p)}

    def stock_icon(self, x, y, w, h, colour=0x12345678):
        for j in range(y, y + h):
            self.fb[j * 720 + x:j * 720 + x + w] = [colour] * w

    def test_type_a_busy_keeps_snapshot_and_suppresses_only_level(self):
        self.tilt(10)
        self.level()
        dot = bytes(20) + struct.pack('<6H', 12, 12, 354, 234, 366, 246)
        self.pixels.clear()
        self.rects.clear()
        for addr, normal in ((BUSY0, 0), (BUSY1, 0), (PHASE, 1), (VIEW, 0)):
            self.u.mem_write(addr, bytes([3]))
            self.assertEqual(self.other_image(), 0)
            self.assertEqual(self.level(), 1)
            self.assertEqual(self.level(desc=dot), 1)
            self.assertEqual(self.call(LEVEL, 0, 1), 1)
            self.assertEqual(self.level(choice=0), 0)
            self.u.mem_write(addr, bytes([normal]))
        self.assertFalse(self.pixels + self.rects)
        self.tilt(-10)
        self.level()
        self.level(choice=0)
        self.assertFalse(self.changed_outside())

    def test_type_a_clips_and_ui(self):
        self.tilt(15)
        for clip in ([0, 0, 40, 40], [0, 0, 720, 480] * 9):
            self.scissoring, self.scissor = 1, clip
            self.level()
            self.assertEqual((self.scissoring, self.scissor), (1, clip))
            self.assertFalse(self.pixels + self.rects)
        self.scissoring, self.scissor = 0, []
        self.tilt(15)
        self.stock_icon(475, 110, 200, 101, 0x123456FF)
        self.stock_icon(300, 220, 40, 40, 0x00FF00FF)
        self.level(choice=5)
        self.level(choice=5)
        for y in range(110, 211):
            self.assertEqual(self.fb[y*720+475:y*720+675], [0x123456FF]*200)
        for y in range(220, 260):
            self.assertEqual(self.fb[y*720+300:y*720+340], [0x00FF00FF]*40)

    def test_type_a_held_line_respects_stock_clip(self):
        self.tilt(15)
        self.level()
        for enabled in (0, 1):
            clip = [0, 0, 720, 480]
            self.scissoring, self.scissor = enabled, clip
            self.stock_icon(475, 110, 200, 101, 0x123456FF)
            self.pixels.clear()
            self.level()
            self.assertEqual((self.scissoring, self.scissor), (enabled, clip))
            self.assertFalse(self.pixels)
            for y in range(110, 211):
                self.assertEqual(self.fb[y*720+475:y*720+675], [0x123456FF]*200)

    def test_type_a_both_image_stubs_preserve_portrait_bypass(self):
        from unittest.mock import Mock, patch
        from z30_extensions.assembly import assemble, constant
        from z30_extensions.features.photo import focus_lock as fl

        u = self.u
        row, portrait = LVDESC + 128, LVDESC + 256
        u.mem_write(row, struct.pack('<I', 5))
        u.mem_write(portrait, struct.pack('<5I', 1, 0, 0, 7, 2))
        u.mem_write(LVDESC, struct.pack('<I16x6H', 1, 228, 228, 246, 126, 474, 354))
        u.mem_write(BUSY0, bytes([1]))
        for off, ptr in ((0x5100, row), (0x5200, portrait)):
            u.mem_write(LOAD + off, assemble(constant('r0', ptr) + 'bx lr;', LOAD + off, 16))
        seen = []
        def observe(uc, addr, size, data):
            seen.append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1),
                         struct.unpack('<I', uc.mem_read(portrait + 12, 4))[0]))
        u.hook_add(UC_HOOK_CODE, observe, begin=LOAD+LEVEL, end=LOAD+LEVEL+1)
        for banner in (True, False):
            plan = Mock(overlay_available=banner, overlay_draw_extras=[], level_get=LOAD+0x5100)
            plan.features = {'portrait_ui_control': dict(runtime_offset=16,
                             functions={'portrait_get': hex(LOAD+0x5201)})}
            plan.image.read.return_value = fl.DRAW_EXPECTED
            offset = 0x6000 if banner else 0x6400
            plan.alloc.side_effect = [LOAD+offset, LOAD+0x6200]
            plan.put.side_effect = u.mem_write
            with patch('z30_extensions.features.photo.focus_lock_glyphs.place', return_value=ATLAS), \
                 patch.object(fl.ready_banner, 'hook_draw_call'):
                fl.add_readout(plan, LOAD)
            # The standalone hook returns through the displaced stock epilogue.
            u.mem_write(STACK+0x5C, struct.pack('<I', RET | 1))
            if banner:
                self.call(offset, LVDESC)
            else:
                u.reg_write(UC_ARM_REG_R0, LVDESC)
                u.reg_write(UC_ARM_REG_SP, STACK)
                u.emu_start((LOAD + offset) | 1, RET, count=10000)
                self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK + 0x60)
            self.assertEqual(seen.pop(), (LVDESC, 21, 1))
            self.assertEqual(u.mem_read(portrait+12, 4), struct.pack('<I', 7))
            self.assertFalse(self.images + self.pixels + self.rects)

    def test_type_a_partial_centre_and_paint(self):
        self.tilt(0)
        self.level()
        self.assertEqual(self.fill, 0x4523)
        self.assertEqual(self.paint_state, {0x1105: 0x1F01, 0xC1A0: 17})
        self.stock_icon(246, 126, 228, 228, 0)
        clips = [350, 237, 6, 6, 364, 237, 6, 6, 0, 0, 40, 40]
        self.scissoring, self.scissor = 1, clips
        self.pixels.clear()
        before = self.fb.copy()
        self.level()
        changed = {divmod(i, 720)[1] for i, v in enumerate(self.fb) if v != before[i]}
        self.assertEqual(changed, set(range(350, 356)) | set(range(364, 370)))
        self.assertEqual((self.scissoring, self.scissor), (1, clips))
        self.assertEqual(self.fill, 0x4523)
        self.assertFalse(self.pixels)

    def test_type_a_panel_layout(self):
        from z30_extensions.features.portrait.layout import hist_box
        for grip in (0, 1, 2):
            graph = hist_box(grip, 288, 550, 192, 72) if grip else (475, 110, 200, 101)
            battery = hist_box(grip, 2, 516, 60, 32) if grip else (2, 52, 60, 32)
            for x, y, w, h in (graph, battery):
                import math
                angle = math.degrees(math.atan2(y+h//2-240, x+w//2-360))
                self.accel_at(angle, 0)
                self.stock_icon(x, y, w, h, 0x123456FF)
                self.level(choice=5 | (grip << 3))
                for row in range(y, y+h):
                    self.assertEqual(self.fb[row*720+x:row*720+x+w], [0x123456FF]*w)
                self.level(choice=0)

    def test_type_a_line_is_whole_with_the_graph_on(self):
        """Nothing is cut out for the graph or the battery (camera, 2026-12-22): only drawn pixels stay on top."""
        import math
        for angle in (33.7, 15, -15, -20, -27):
            self.accel_at(angle, 0)
            self.level(choice=5)
            slope = math.tan(math.radians(angle))
            for x in [*range(2, 244), *range(476, 718)]:
                y = 240 + (x + 0.5 - 360) * slope
                if 2 < y < 477:
                    self.assertTrue(any(self.fb[(int(y) + d) * 720 + x] in (0xF8F8F8FF, 0x00F800FF)
                                        for d in (-1, 0, 1)), (angle, x))
            self.level(choice=0)

    def test_type_a_reaches_the_screen_corners(self):
        import math
        for corner in ((719, 479), (0, 0), (0, 479), (719, 0)):
            self.accel_at(math.degrees(math.atan2(corner[1] + .5 - 240, corner[0] + .5 - 360)), 0)
            self.level()
            changed = self.changed_outside()
            for x, y in (corner, (719 - corner[0], 479 - corner[1])):
                near = {(i, j) for i, j in changed if abs(i - x) < 3 and abs(j - y) < 3}
                self.assertTrue(near, (corner, x, y))
            self.level(choice=0)
            self.assertFalse(self.changed_outside())

    def test_type_a_slow_turn_moves_on_every_20_hz_update(self):
        self.tilt(20)
        self.level()
        for i in range(1, 5):
            self.clock(1000 + 50 * i)
            self.tilt(20 + 0.5 * i)
            before = self.changed_outside()
            self.level()
            self.assertNotEqual(self.changed_outside(), before, i)

    def test_type_a_hysteresis(self):
        for angle, green in ((0.4, True), (0.55, True), (0.7, False), (0.55, False)):
            self.accel_at(angle, 0)
            self.stock_attitude(angle, 0)
            self.rects.clear()
            self.level()
            self.assertEqual(any(r[2] == HORIZON and r[4] == 0x00F800FF for r in self.rects), green)
        for angle, y in ((44, 9), (45.4, 9), (46.5, 13), (44.8, 13)):
            self.accel_at(angle, 5)
            self.stock_attitude(angle, 5, 7)
            self.rects.clear()
            self.level()
            self.assertEqual([r[1] for r in self.rects if r[2] == 29], [y, y])
        for pitch, visible in ((54, True), (55.3, True), (56, False), (55.3, False), (54.9, True)):
            self.accel_at(0, pitch)
            self.stock_attitude(0, pitch)
            self.rects.clear()
            self.level()
            self.assertEqual(bool(self.rects), visible)

    def test_type_a_no_reading_and_calibrated_hide(self):
        self.accel(0, 0, 0)
        self.level()
        self.assertFalse(self.rects + self.pixels)
        self.accel_at(0, 55.7)
        self.stock_attitude(0, 51)
        self.level()
        self.assertTrue(self.ours())

    def test_type_a_roll_and_unrelated_pixel(self):
        for i, angle in enumerate((42.5, 42.8, 43.1, 90, 135, 179, 225, 315, 0)):
            self.clock(1000 + i * 200)
            self.rects.clear()
            self.tilt(angle)
            self.stock_attitude(-angle, 0)
            self.level()
            self.assertEqual(sum(r[2:4] == (HORIZON, 2) for r in self.rects), 2)
        self.stock_icon(30, 235, 1, 1)
        self.pixels.clear()
        self.clock(3200)
        self.level()
        self.assertFalse([p for p in self.pixels if p[0] == 'write'])
        self.level(choice=0)
        self.assertEqual(self.changed_outside(), {(30, 235)})

    def test_type_a_stock_white_over_line_and_full_repaint(self):
        self.tilt(27)
        self.level()
        self.assertIn(0xF8F8F8FF, self.fb[398*720+30:398*720+70])
        self.stock_icon(30, 390, 40, 30, 0xFFFFFFFF)
        self.level(choice=0)
        for y in range(390, 420):
            self.assertEqual(self.fb[y*720+30:y*720+70], [0xFFFFFFFF]*40)
        self.level()
        self.u.mem_write(BUSY1, bytes([1]))
        self.other_image()
        self.fb = [0] * (720 * 480)
        self.u.mem_write(BUSY1, bytes([0]))
        self.pixels.clear()
        self.level()
        self.assertFalse([p for p in self.pixels if p[0] == 'write'])
        self.assertTrue(self.pixels)

    def test_type_a_full_clear_retires_same_colour_snapshot(self):
        self.tilt(0)
        self.level()
        rect = LVDESC + 128
        for target, busy, w, kind, clip in ((1,0,720,0,0), (2,1,720,0,0), (2,0,719,0,0),
                                            (2,0,720,1,0), (2,0,720,0,1)):
            self.u.mem_write(TARGET, bytes([target]))
            self.u.mem_write(BUSY0, bytes([busy]))
            self.scissoring, self.scissor = clip, [0, 0, 20, 20]
            self.u.mem_write(rect, struct.pack('<7I', 0, 0, w, 480, 0, kind, 0))
            self.call(24, rect)
        self.scissoring = 0
        self.level(choice=0)
        self.assertFalse(self.changed_outside())
        self.level()
        self.pixels.clear()
        self.call(24, rect)
        self.fb = [0] * (720*480)
        self.stock_icon(10, 239, 100, 2, 0x00F800FF)
        self.level(choice=0)
        self.assertFalse(self.pixels)
        self.assertEqual(self.fb[239*720+10:239*720+110], [0x00F800FF]*100)

    def test_type_a_allocation_failure(self):
        self.call(STATE)
        self.pool = 0
        self.assertEqual(self.level(), 0)
        self.assertEqual(self.call(LEVEL, 0, 1), 0)
        self.assertFalse(self.pixels + self.rects)

    def test_type_a_replaces_the_stock_level(self):
        import math
        self.call(STATE)
        self.tilt(10)                                                  # rolled 10 deg left
        self.assertEqual(self.level(), 1)                              # the stock image is skipped
        self.assertNotIn((246, 126, 228, 228, 0, 0x2000), self.rects)
        inks = [r[4] for r in self.ours()]
        self.assertIn(0xF8F8F8FF, inks)                                # the horizon: white (not level), the "+"
        self.assertIn(0x00F800FF, inks)                                # the pitch dashes: green (pitch 0)
        self.assertNotIn(0, inks)                                      # never a clear to transparent
        a = math.radians(10)
        m = self.loaded[1]
        self.assertAlmostEqual(m[0], math.cos(a), places=3); self.assertAlmostEqual(m[1], -math.sin(a), places=3)
        self.assertEqual((m[6], m[7]), (360.0, 240.0))
        self.assertEqual(self.matrix, [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0])   # restored
        self.assertEqual((self.blend, self.mode, self.scissoring), (0, 0, 0))
        # v101: only the horizon outside the stock box is saved, before (U) and after (D) the drawing
        reads = [p for p in self.pixels if p[0] == 'read']
        self.assertEqual([p for p in self.pixels if p[0] == 'write'], [])
        boxes = {p[1:5] for p in reads}
        self.assertEqual(len(reads), 2 * len(boxes)); self.assertLessEqual(len(boxes), 32)
        self.assertLessEqual(sum(w * h for _, w, h, *_ in [(0,) + b[2:] for b in boxes]), 40000)
        for _, x, y, w, h, stride, fmt, buf in reads:
            self.assertTrue(0 <= x and x + w <= 720 and 0 <= y and y + h <= 480 and 0 < w * h <= 6000)
            self.assertEqual((stride, fmt), (w * 4, 1))
        # everything drawn outside the stock box lies in a saved box, and the horizon passes 420 px
        for px, py in self.changed_outside():
            self.assertTrue(any(x <= px < x + w and y <= py < y + h for x, y, w, h in boxes), (px, py))
        for side in (-1, 1):
            px, py = 360 + side * 415 * math.cos(a), 240 - side * 415 * math.sin(a)
            if 0 <= px < 720 and 0 <= py < 480:
                self.assertEqual(self.fb[int(py) * 720 + int(px)], 0xF8F8F8FF, (px, py))
        # near level the horizon takes few boxes (each read stalls the GPU)
        self.pixels = []; self.tilt(0.5)
        self.assertEqual(self.level(), 1)
        self.assertLessEqual(len({p[1:5] for p in self.pixels if p[0] == 'read' and p[1:5] not in boxes}), 6)

    def test_type_a_takes_its_old_lines_away_and_keeps_what_the_stock_drew_since(self):
        self.call(STATE); self.tilt(10)
        self.assertEqual(self.level(), 1)
        first = self.changed_outside()
        # the stock draws an icon over the far left of our horizon (and around it)
        self.stock_icon(50, 280, 30, 26)
        icon = {(x, y) for y in range(280, 306) for x in range(50, 80)}
        self.assertTrue(icon & first)
        self.tilt(0)                                                   # level now: the line at y = 240
        self.assertEqual(self.level(), 1)
        for x, y in icon:
            self.assertEqual(self.fb[y * 720 + x], 0x12345678, (x, y))    # the icon whole
        now = self.changed_outside() - icon
        self.assertTrue(all(abs(y - 240) <= 3 for _, y in now), sorted(p for p in now if abs(p[1] - 240) > 3)[:5])

    def test_type_a_only_redraws_its_box_while_the_angle_holds(self):
        self.call(STATE); self.tilt(3)
        self.assertEqual(self.level(), 1)
        boxes = {p[1:5] for p in self.pixels if p[0] == 'read'}
        before = self.outside()
        self.pixels = []; self.rects = []
        self.tilt(3.05, pitch=1500)                                    # noise under LV_STILL + pitch change
        self.assertEqual(self.level(), 1)
        self.assertEqual(self.pixels, [])                              # zero GPU readbacks within LV_CHECK_MS
        self.assertTrue(self.ours())                                   # drawn again, scissored to the stock box
        self.assertEqual(self.outside(), before)
        self.assertEqual((self.scissoring, self.scissor), (0, []))      # the scissor put back
        # an icon over the outer horizon since: detected on the periodic LV_CHECK_MS check, keeps the icon
        self.stock_icon(20, 225, 20, 30)
        self.pixels = []
        self.clock(1600)
        self.assertEqual(self.level(), 1)
        self.assertTrue([p for p in self.pixels if p[0] == 'read' and p[1:5] in boxes])
        self.assertEqual(self.fb[230 * 720 + 25], 0x12345678)

    def test_type_a_only_on_the_stock_level_with_type_a_chosen(self):
        self.call(STATE); self.accel(16384, 0, 0)
        self.assertEqual(self.level(choice=0), 0)                      # Stock
        self.assertEqual(self.other_image(), 0)                        # another image
        dot = bytes(20) + struct.pack('<2H', 12, 12) + struct.pack('<4H', 354, 234, 366, 246)
        self.assertEqual(self.level(desc=dot, choice=0), 0)            # the stock centre dot: kept with Stock,
        self.assertEqual(self.level(desc=dot), 1)                      # hidden with Type A
        self.assertEqual(self.rects + self.pixels, [])
        self.u.mem_write(TARGET, b'\x01')
        self.assertEqual(self.level(), 1)                              # not the screen layer (the EVF): v99b, the
        self.assertEqual(self.rects + self.pixels, [])                 # stock level hidden (its lines are off), nothing drawn
        self.u.mem_write(TARGET, b'\x02')
        self.assertEqual(self.level(), 1)
        self.assertTrue(self.changed_outside())
        self.rects = []; self.pixels = []
        self.assertEqual(self.level(choice=0), 0)                      # back to Stock: what was under ours put back
        self.assertEqual(self.rects, [])
        self.assertEqual(self.changed_outside(), set())

    def test_type_a_lines_go_with_the_page_however_late(self):
        # v101 (camera: a ghost of the level, mostly with a retractable lens locked): v99 dropped
        # the snapshot of another page or after 2 s and left the old lines on the screen
        self.call(STATE); self.tilt(8)
        self.assertEqual(self.level(), 1)
        self.u.mem_write(0xC2016BFE, b'\x05')                          # another DISP page: its first image
        self.assertEqual(self.other_image(), 0)
        self.assertEqual(self.changed_outside(), set())
        self.u.mem_write(0xC2016BFE, b'\x00'); self.tilt(-6)
        self.assertEqual(self.level(), 1)
        self.clock(60000); self.tilt(4)                                # long after (the lens locked meanwhile)
        self.assertEqual(self.level(), 1)
        import math
        a = math.radians(4)
        for x, y in self.changed_outside():                            # only the 4 deg horizon is left
            d = abs((x + 0.5 - 360) * math.sin(a) + (y + 0.5 - 240) * math.cos(a))
            self.assertLess(d, 4, (x, y))
        # the same page with the stock repainting the screen since: nothing of ours left to take
        self.fb = [self.background(x, y) for y in range(480) for x in range(720)]
        self.pixels = []; self.tilt(-12)
        self.assertEqual(self.level(), 1)
        self.assertEqual([p for p in self.pixels if p[0] == 'write'], [])

    def stock_attitude(self, roll, pitch, portrait_pitch=0.0):
        """the stock's calibrated angles (degrees Q16 0..360 at 0xC1D4139C): roll = atan2(-y, x),
        pitch = atan2(-z, x), portrait pitch = atan2(-z, -y); our sense is the other way round"""
        q = lambda d: round((-d % 360) * 65536) % (360 * 65536)
        self.u.mem_write(0xC1D4139C, struct.pack('<3I', q(roll), q(pitch), q(portrait_pitch)))

    def accel_at(self, roll, pitch):
        import math
        r, p = math.radians(roll), math.radians(pitch)
        self.accel(int(16384 * math.cos(p) * math.cos(r)), int(16384 * math.cos(p) * math.sin(r)), int(16384 * math.sin(p)))

    def test_type_a_ignores_a_stock_attitude_that_disagrees(self):
        # a sign or axis the other way round (or a stale reading): the accelerometer, as before
        self.call(STATE); self.accel_at(8, 2)
        self.stock_attitude(-8, -20, portrait_pitch=30)
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(self.horizon_angle(), 8, delta=0.1)
        self.rects = []; self.loaded = []
        self.stock_attitude(8.4, 22, portrait_pitch=30)               # the pitch 20 deg off
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(self.horizon_angle(), 8, delta=0.1)
        self.rects = []; self.loaded = []
        self.stock_attitude(9.5, 7, portrait_pitch=30)                # 5 deg off (the camera's raw pitch bias): the stock's
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(self.horizon_angle(), 9.5, delta=0.02)

    def horizon_angle(self):
        import math
        m = [m for m in self.loaded if (m[6], m[7]) == (360.0, 240.0)][-1]
        return math.degrees(math.atan2(m[1], m[0]))

    def test_type_a_uses_the_stock_calibrated_attitude(self):
        # v102 (camera: 0.6 deg off in roll and pitch against the stock level): the raw
        # accelerometer reads level, the stock (factory calibration) 0.6 deg each: the stock wins
        self.call(STATE); self.accel(16384, 0, 0)
        self.stock_attitude(0.6, 0.6)
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(self.horizon_angle(), 0.6, delta=0.02)     # the matrix: ours = atan2(y, x)
        inks = [r[4] for r in self.ours()]
        self.assertNotIn(0x00F800FF, inks)                             # neither level within 0.5 deg
        # and the other way: the raw accelerometer 0.6 deg off, the stock level: green
        self.rects = []; self.loaded = []
        self.tilt(0.6); self.accel(16384, 172, -172)
        self.stock_attitude(0.0, 0.0, portrait_pitch=37)        # (the portrait angle is noise when level)
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(self.horizon_angle(), 0.0, delta=0.02)
        self.assertEqual(sum(r[4] == 0x00F800FF for r in self.ours()), 4)   # both horizon halves and both pitch dashes: green
        # 12 deg left, pitch 5 deg lens down (the accelerometer about the same): rotated, dashes moved by 10 px
        self.rects = []; self.loaded = []
        self.accel_at(-11, 4.2)
        self.stock_attitude(-12, 5)
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(self.horizon_angle(), -12, delta=0.02)
        self.assertAlmostEqual(self.loaded[0][0] ** 2 + self.loaded[0][1] ** 2, 1.0, delta=1e-3)
        dashes = [r for r in self.ours() if r[2] == 46 - 17 and r[4] == 0xF8F8F8FF]
        self.assertTrue(dashes and all(r[1] == 10 - 1 for r in dashes), dashes)
        # portrait (roll 90): the pitch is the third angle; green at 90 deg exactly
        self.rects = []; self.loaded = []
        self.accel_at(89, -3.5)
        self.stock_attitude(90, 40, portrait_pitch=-3)
        self.assertEqual(self.level(), 1)
        self.assertAlmostEqual(abs(self.horizon_angle()), 90, delta=0.02)
        dashes = [r for r in self.ours() if r[2] == 46 - 17 and r[4] in (0xF8F8F8FF, 0x00F800FF)]
        self.assertTrue(dashes and all(r[1] == -6 - 1 for r in dashes), dashes)
        self.assertIn(0x00F800FF, [r[4] for r in self.ours()])
        # straight up: hidden
        self.rects = []; self.pixels = []
        self.accel_at(0, -79)
        self.stock_attitude(0, -80)
        self.assertEqual(self.level(), 1)
        self.assertEqual(self.ours(), [])

    def test_type_a_hides_when_the_camera_points_up(self):
        self.call(STATE); self.accel(3000, 0, 16000)                   # ~80 deg up
        self.assertEqual(self.level(), 1)
        self.assertEqual(self.ours() + self.pixels, [])

    def test_type_a_draws_at_once_after_power_on_without_the_card(self):
        # v99b: Type A came late after power on (the state was made by the IMU task 3 s after boot)
        opened = []
        self.u.hook_add(UC_HOOK_CODE, lambda uc, a, size, _: opened.append(a), begin=0x102C89C4, end=0x102C89C5)
        self.accel(16384, 0, 0)
        self.assertEqual(self.level(choice=0), 0)                      # Stock: no state made
        self.assertEqual(self.u.mem_read(CELL, 4), bytes(4))
        self.assertEqual(self.level(), 1)                              # Type A: the state made, drawn
        self.assertTrue(self.rects)
        self.assertEqual(opened, [])                                   # no card access in the renderer
        self.call(STATE)                                               # the IMU task's loader reads the file into it
        self.assertEqual(len(opened), 1)
        self.call(STATE)
        self.assertEqual(len(opened), 1)                               # once

@unittest.skipIf(Uc is None or not SOURCE.is_file(), 'needs unicorn and Z_30_0120.bin')
class FocusLockFirmwareTest(unittest.TestCase):
    def test_the_drive_builder_sends_the_clamped_target(self):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        from z30_extensions.platform.z30_120 import BASE
        eg, report = build(extract_eg(SOURCE.read_bytes()), ['focus-lock'])
        info = report['features']['focus_lock']
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(eg) + 0xFFFF) & ~0xFFFF); u.mem_write(BASE, bytes(eg))
        for a, n in ((0xC1800000, 0x100000), (0xC2000000, 0x100000), (0xC2300000, 0x100000), (0xC2500000, 0x10000),
                     (0x20000000, 0x20000)):
            u.mem_map(a, n)
        PARAMS, BUF, RET, ST = 0x20001000, 0x20002000, 0x20004000, 0x20010000
        # a state block: ON, this lens with a near limit at 1 m, past it now
        f = struct.pack('<II', 0x324C4657, 1) + struct.pack('<IHHBBH', 77, code(1.0), 0, 40, 0, 0) + bytes(15 * 12) + bytes(4)
        u.mem_write(ST, f); u.mem_write(CELL, struct.pack('<I', ST))
        u.mem_write(SERIAL, struct.pack('<I', 77)); u.mem_write(DIST, struct.pack('<H', code(0.9)))
        u.mem_write(POS, struct.pack('<h', 210)); u.mem_write(FOCAL, struct.pack('<H', 160))
        u.mem_write(PARAMS, struct.pack('<iHHI', 400, 0x1AB6, 0, 0x01000001))
        def hook(uc, addr, size, _):
            if addr == 0x100FBB6C:
                uc.reg_write(UC_ARM_REG_R0, BUF); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif addr == 0x100F7616:
                uc.emu_stop()
        u.hook_add(UC_HOOK_CODE, hook)
        u.reg_write(UC_ARM_REG_R0, PARAMS); u.reg_write(UC_ARM_REG_SP, 0x20008000); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(0x100F7CC4 | 1, RET, count=5000)
        self.assertEqual(struct.unpack('<i', u.mem_read(BUF + 1, 4))[0], 210)     # held at the current position
        self.assertEqual(info['state_cell'], hex(CELL))


if __name__ == '__main__':
    unittest.main()
