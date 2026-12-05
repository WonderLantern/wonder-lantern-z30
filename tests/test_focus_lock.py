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

LOAD, STACK, RET, POOL = 0x30000000, 0x20008000, 0x10310000, 0x20010000
CELL, DIST, SERIAL, POS, SCALE, FOCAL, CLOCK = 0xC1832D3C, 0xC2502438, 0xC2502558, 0xC237F588, 0xC237C814, 0xC2016DE4, 0xC18EB098
TARGET, VIEW, PHASE, BUSY0, BUSY1 = 0xC1808758, 0xC18292AC, 0xC181F6FC, 0xC2016904, 0xC20168F8
DRIVE, DRAW, MENU, STATE, TEXT, LEVEL = 0, 4, 8, 12, 16, 20
ACC, LVDESC = 0xC1D413AC, 0x20017000
ATLAS = 0x2001F000


def code(metres):
    """The lens's distance word for metres (code x 256, metres = 0.01 * 10 ** (v / 10240))."""
    import math
    return round(10240 * math.log10(metres / 0.01))


@unittest.skipIf(Uc is None, 'needs unicorn')
class FocusLockPayloadTest(unittest.TestCase):
    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for a, n in ((LOAD, 0x10000), (0x20000000, 0x20000), (0xC1800000, 0x100000), (0xC2000000, 0x100000),
                     (0xC2300000, 0x100000), (0xC2500000, 0x10000), (0x10200000, 0x400000), (0xC1D00000, 0x100000)):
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
        self.blend = 0
        self.matrix = [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0]
        self.loaded = []
        self.pixels = []                      # ('read' | 'write', x, y, w, h, stride, format)
        self.mode = 0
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
                if rc[4] == 0xFFFFFFFF and rc[3] == 24:                # a glyph: (index, x, top, w, h)
                    self.images.append((rc[2] - 1, rc[0], 480 - rc[1] - rc[3], rc[2], rc[3]))
                ret(0)
            elif addr == 0x10477C9C:                                   # stock image draw
                dsc = bytes(u.mem_read(r(0), 0x5C))
                pixels = struct.unpack_from('<I', dsc, 8)[0]
                x0, y0, x1, y1 = struct.unpack_from('<4h', dsc, 0x18)
                self.images.append((self.atlas_index.get(pixels, -1), x0, y0, x1 - x0, y1 - y0)); ret(0)
            elif addr == 0x1050A47C:                                   # vgGeti
                ret(self.mode if r(0) == 0x1100 else self.blend)
            elif addr == 0x1050A406:                                   # vgSeti
                if r(0) == 0x1100: self.mode = r(1)
                else: self.blend = r(1)
                ret(0)
            elif addr == 0x1050A34E:                                   # vgGetMatrix
                u.mem_write(r(0), struct.pack('<9f', *self.matrix)); ret(0)
            elif addr == 0x1050A336:                                   # vgLoadMatrix
                self.matrix = list(struct.unpack('<9f', u.mem_read(r(0), 36))); self.loaded.append(self.matrix); ret(0)
            elif addr in (0x1050B0F4, 0x1050AFB8):                     # vgReadPixels / vgWritePixels
                sp = u.reg_read(UC_ARM_REG_SP)
                y, w, h = struct.unpack('<3i', u.mem_read(sp, 12))
                self.pixels.append(('read' if addr == 0x1050B0F4 else 'write', r(3), y, w, h, r(1), r(2), r(0)))
                ret(0)
        for a in (0x10477C9C, 0x10211F4C, 0x102C89C4, 0x102C8AFC, 0x102C8A3A, 0x102C8A6A, 0x102C89EE, 0x1047743C, 0x1050A47C, 0x1050A406,
                  0x1050A34E, 0x1050A336, 0x1050B0F4, 0x1050AFB8):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)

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

    def ours(self):
        """the rectangles except the clear of the stock level's own box (v99b)"""
        return [r for r in self.rects if r[:4] != (246, 126, 228, 228)]

    def level(self, choice=1, desc=None):
        d = desc if desc is not None else (bytes(4) + bytes(4) + bytes(8) + bytes(4) + struct.pack('<2H', 228, 228)
                                            + struct.pack('<4H', 246, 126, 474, 354) + struct.pack('<I', 0x40404080))
        d = struct.pack('<I', 1) + d[4:]
        self.u.mem_write(LVDESC, d + bytes(0x40))
        return self.call(LEVEL, LVDESC, choice)

    def test_type_a_replaces_the_stock_level(self):
        import math
        self.call(STATE)
        a = math.radians(10)
        self.accel(int(16384 * math.cos(a)), int(-16384 * math.sin(a)), 0)   # rolled 10 deg left
        self.assertEqual(self.level(), 1)                              # the stock image is skipped
        self.assertIn((246, 126, 228, 228, 0, 0x2000), self.rects)     # v99b: the stock box cleared (SRC)
        inks = [r[4] for r in self.ours()]
        self.assertIn(0xFFFFFFFF, inks)                                # the horizon: white (not level), the "+"
        self.assertIn(0x00FF00FF, inks)                                # the pitch dashes: green (pitch 0)
        self.assertNotIn(0, inks)                                      # v99: never a clear to transparent
        m = self.loaded[0]
        self.assertAlmostEqual(m[0], math.cos(a), places=3); self.assertAlmostEqual(m[1], -math.sin(a), places=3)
        self.assertEqual((m[6], m[7]), (360.0, 240.0))
        self.assertEqual(self.matrix, [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0])   # restored
        self.assertEqual((self.blend, self.mode), (0, 0))
        # v99: the screen under every piece is saved first, in boxes inside the screen and their slots
        reads = [p for p in self.pixels if p[0] == 'read']
        self.assertGreater(len(reads), 20); self.assertLessEqual(len(reads), 32)
        self.assertEqual([p for p in self.pixels if p[0] == 'write'], [])
        for _, x, y, w, h, stride, fmt, buf in reads:
            self.assertTrue(0 <= x and x + w <= 720 and 0 <= y and y + h <= 480 and 0 < w <= 56 and 0 < h <= 56)
            self.assertEqual((stride, fmt), (w * 4, 1))
        self.assertEqual(len({p[7] for p in reads}), len(reads))       # one slot each
        # every rectangle of the drawing lies inside a saved box (the horizon checked at its pieces' ends)
        boxes = [(x, y, w, h) for _, x, y, w, h, *_ in reads]
        for d in range(60, 420, 10):
            for side in (-1, 1):
                px = 360 + side * d * math.cos(a); py = 240 - side * d * math.sin(a)
                if 0 <= px < 720 and 0 <= py < 480:
                    self.assertTrue(any(x <= px <= x + w and y <= py <= y + h for x, y, w, h in boxes), (px, py))
        # the next update writes the same boxes back (no clear), then saves and draws again
        self.pixels = []; self.rects = []; self.accel(16384, 20, 0)
        self.assertEqual(self.level(), 1)
        writes = [p[1:] for p in self.pixels if p[0] == 'write']
        self.assertEqual(writes, [p[1:] for p in reads])
        self.assertLess(max(i for i, p in enumerate(self.pixels) if p[0] == 'write'),
                        min(i for i, p in enumerate(self.pixels) if p[0] == 'read'))
        self.assertIn(0x00FF00FF, [r[4] for r in self.ours()])
        self.assertNotIn(0, [r[4] for r in self.ours()])

    def test_type_a_only_on_the_stock_level_with_type_a_chosen(self):
        self.call(STATE); self.accel(16384, 0, 0)
        self.assertEqual(self.level(choice=0), 0)                      # Stock
        other = bytes(20) + struct.pack('<2H', 36, 36) + struct.pack('<4H', 2, 0x138, 0x26, 0x15C)
        self.assertEqual(self.level(desc=other), 0)                    # another image
        dot = bytes(20) + struct.pack('<2H', 12, 12) + struct.pack('<4H', 354, 234, 366, 246)
        self.assertEqual(self.level(desc=dot, choice=0), 0)            # the stock centre dot: kept with Stock,
        self.assertEqual(self.level(desc=dot), 1)                      # hidden with Type A
        self.assertEqual(self.rects + self.pixels, [])
        self.u.mem_write(TARGET, b'\x01')
        self.assertEqual(self.level(), 1)                              # not the screen layer (the EVF): v99b, the
        self.assertEqual(self.rects + self.pixels, [])                 # stock level hidden (its lines are off), nothing drawn
        self.u.mem_write(TARGET, b'\x02')
        self.assertEqual(self.level(), 1)
        self.rects = []; self.pixels = []
        self.assertEqual(self.level(choice=0), 0)                      # back to Stock: what was under ours put back
        self.assertTrue(self.pixels and all(p[0] == 'write' for p in self.pixels))
        self.assertEqual(self.rects, [])

    def test_type_a_forgets_a_snapshot_of_another_page(self):
        self.call(STATE); self.accel(16384, 0, 0)
        self.assertEqual(self.level(), 1)
        self.u.mem_write(0xC2016BFE, b'\x05')                          # another DISP page since
        self.pixels = []
        self.assertEqual(self.level(), 1)
        self.assertEqual([p for p in self.pixels if p[0] == 'write'], [])
        self.clock(5000); self.pixels = []                             # or long ago
        self.assertEqual(self.level(), 1)
        self.assertEqual([p for p in self.pixels if p[0] == 'write'], [])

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
