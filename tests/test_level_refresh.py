# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Type A steady UI refresh (photo/level.py v105): the display task stub in the full card."""
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn import arm_const as a
    import keystone  # noqa: F401
except ImportError:  # pragma: no cover
    Uc = None

from z30_extensions import card
from z30_extensions.features.photo import level
from z30_extensions.platform.z30_120 import BASE

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
FLAG_OBJECT, STOP, STACK, BLOCK = 0xC0FFEE00, 0x30000F00, 0x30008000, 0x30004000


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs Unicorn, Keystone and the C1.20 firmware')
class LevelRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        resident = card.build_resident(cls.stock)
        cls.patch, report = card.build_card(cls.stock, 'full', resident, ready_banner=False)
        info = report['features']['level_type_a']['refresh']
        # The report gives addresses at the last check base; the test maps the tail at LINK_BASE.
        delta = card.CHECK_BASES[-1] - cls.patch.link_base
        cls.stub = int(info['stub'], 16) - delta
        cls.get = int(report['features']['level_type_a']['level_get'], 16) - delta

    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(self.stock) + 0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, self.stock)
        u.mem_map(0x30000000, 0x10000)
        u.mem_map(level.MS_CLOCK & ~0xFFF, 0x1000)
        u.mem_map(level.ANGLES & ~0xFFF, 0x1000)
        link = self.patch.link_base
        u.mem_map(link, (len(self.patch.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(link, self.patch.tail)
        slots = []
        for edit in self.patch.edits:
            if edit.address in (level.ANGLE_EVENT, level.HIST_SAMPLE):
                u.mem_write(edit.address, edit.replacement)
            if edit.address in level.WORKER_SLOTS:
                self.assertEqual(edit.expected, struct.pack('<I', level.WORKER))
                u.mem_write(edit.address, edit.replacement)          # linked at LINK_BASE
                slots.append(edit.address)
        self.assertEqual(sorted(slots), sorted(level.WORKER_SLOTS))
        self.posts, self.arrived = [], []

        def get(uc, pc, size, _):                       # the level page's state block
            uc.reg_write(a.UC_ARM_REG_R0, BLOCK if self.block else 0)
            uc.reg_write(a.UC_ARM_REG_PC, uc.reg_read(a.UC_ARM_REG_LR))

        def flag(uc, pc, size, _):
            uc.reg_write(a.UC_ARM_REG_R0, FLAG_OBJECT)
            uc.reg_write(a.UC_ARM_REG_PC, uc.reg_read(a.UC_ARM_REG_LR))

        def post(uc, pc, size, _):
            self.posts.append((uc.reg_read(a.UC_ARM_REG_R0), uc.reg_read(a.UC_ARM_REG_R1)))
            uc.reg_write(a.UC_ARM_REG_PC, uc.reg_read(a.UC_ARM_REG_LR))

        def worker(uc, pc, size, _):
            self.arrived.append([uc.reg_read(r) for r in (a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2,
                                                           a.UC_ARM_REG_R3, a.UC_ARM_REG_LR, a.UC_ARM_REG_SP)])
            uc.reg_write(a.UC_ARM_REG_PC, STOP | 1)

        self.block = True
        u.hook_add(UC_HOOK_CODE, get, begin=self.get & ~1, end=self.get & ~1)
        u.hook_add(UC_HOOK_CODE, flag, begin=level.GUI_FLAG, end=level.GUI_FLAG)
        u.hook_add(UC_HOOK_CODE, post, begin=level.SET_FLAG, end=level.SET_FLAG)
        u.hook_add(UC_HOOK_CODE, worker, begin=level.WORKER & ~1, end=level.WORKER & ~1)

    def frame(self, now, drawn=None):
        u = self.u
        if drawn is not None:
            u.mem_write(BLOCK + level.LAST_DRAW, struct.pack('<I', drawn))
        u.mem_write(level.MS_CLOCK, struct.pack('<I', now))
        args = [0x11111111 * (i + 1) for i in range(4)]
        for reg, value in zip((a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2, a.UC_ARM_REG_R3), args):
            u.reg_write(reg, value)
        u.reg_write(a.UC_ARM_REG_LR, 0x30000E01)
        u.reg_write(a.UC_ARM_REG_SP, STACK)
        entry = struct.unpack('<I', u.mem_read(level.WORKER_SLOTS[0], 4))[0]
        u.emu_start(entry, STOP, count=200)
        self.assertEqual(self.arrived[-1], args + [0x30000E01, STACK])
        return len(self.posts)

    def test_custom_disp_state_holds_the_refresh_words(self):
        """level_get returns the Custom DISP state + 16; the detail page object follows the state."""
        from z30_extensions.features.liveview import custom_disp_ui
        self.assertGreaterEqual(custom_disp_ui.STATE_BYTES, 16 + max(level.LAST_DRAW, level.LAST_POST) + 4)

    def test_slots_point_at_the_stub(self):
        stub = self.stub | 1
        for slot in level.WORKER_SLOTS:
            self.assertEqual(self.stock[slot - BASE:slot - BASE + 4], struct.pack('<I', level.WORKER))
            self.assertEqual(struct.unpack('<I', self.u.mem_read(slot, 4))[0], stub)

    def test_posts_only_while_type_a_draws(self):
        self.assertEqual(self.frame(10_000, drawn=0), 0)             # never drawn
        self.assertEqual(self.frame(10_017, drawn=10_000), 1)        # drawn recently: post
        self.assertEqual(self.posts[-1], (FLAG_OBJECT, level.PROPERTY_EVENT))
        self.assertEqual(self.frame(10_034), 1)                      # 17 ms later: too soon
        self.assertEqual(self.frame(10_050), 1)                      # 33 ms
        self.assertEqual(self.frame(10_067), 2)                      # 50 ms: post again
        self.assertEqual(self.frame(10_499), 3)                      # 499 ms after the draw
        self.assertEqual(self.frame(10_550), 3)                      # 550 ms: level off screen
        self.assertEqual(self.frame(10_600, drawn=10_590), 4)        # drawn again
        self.block = False
        self.assertEqual(self.frame(10_700, drawn=10_690), 4)        # no menu block yet

    def test_each_post_makes_the_stock_repaint_the_level(self):
        """The stock repaints it only when a whole-degree angle differs from its last copy."""
        angles = struct.pack('<3H', 12, 5, 300)
        self.u.mem_write(level.ANGLES, angles)
        self.u.mem_write(level.ANGLES_BEFORE, angles)
        self.frame(10_000, drawn=0)                                  # off screen: untouched
        self.assertEqual(self.u.mem_read(level.ANGLES_BEFORE, 6), angles)
        self.frame(10_100, drawn=10_050)
        self.assertEqual(self.u.mem_read(level.ANGLES, 6), angles)
        self.assertEqual(self.u.mem_read(level.ANGLES_BEFORE, 6), struct.pack('<3H', 12 ^ 0xFFFF, 5, 300))

    def test_angle_event_only_coalesced_while_type_a_refreshes(self):
        u = self.u
        u.mem_write(0x10310C08, bytes.fromhex('01207047'))  # stock update returns 1
        u.mem_write(level.MS_CLOCK, struct.pack('<I', 1000))
        for mode, draw, post, stock in ((1, 930, 950, False), (5, 980, 970, False), (0, 990, 990, True),
                                        (1, 200, 990, True), (1, 980, 100, True)):
            u.mem_write(BLOCK, struct.pack('<I', mode))
            u.mem_write(BLOCK + level.LAST_DRAW, struct.pack('<II', draw, post))
            u.mem_write(STACK - 8, struct.pack('<II', 0x3333, STOP | 1))
            u.reg_write(a.UC_ARM_REG_SP, STACK - 8)
            u.emu_start(level.ANGLE_EVENT | 1, STOP, count=100)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_SP), STACK)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_R4), 0x3333)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_R0) == 1, stock)

    def test_histogram_reuse_is_bounded_and_page_specific(self):
        from z30_extensions.features.liveview.custom_disp_ui import SNAPSHOT, DISP_OFFSET
        u = self.u
        u.mem_map(0xC2016000, 0x2000)
        state = BLOCK + 128
        u.mem_write(state + 0x34, struct.pack('<I', 2))
        calls = []

        def sample(uc, pc, size, _):
            self.assertEqual(uc.reg_read(a.UC_ARM_REG_R0), 0xC2018EF0)
            calls.append(pc)
            uc.reg_write(a.UC_ARM_REG_R0, int(len(calls) != 3))
            uc.reg_write(a.UC_ARM_REG_PC, uc.reg_read(a.UC_ARM_REG_LR))

        u.hook_add(UC_HOOK_CODE, sample, begin=0x1046642A, end=0x1046642A)
        for target in (0x103724CC, 0x1037250E):
            u.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=target, end=target)
        for now, page, mode, total in ((1000, 2, 5, 1), (1090, 2, 5, 1), (1100, 3, 5, 2),
                                       (1280, 3, 5, 3), (1290, 3, 5, 4), (1310, 3, 0, 5)):
            u.mem_write(BLOCK, struct.pack('<I', mode))
            u.mem_write(level.MS_CLOCK, struct.pack('<I', now))
            u.mem_write(SNAPSHOT + DISP_OFFSET, bytes([page]))
            u.reg_write(a.UC_ARM_REG_R4, state)
            u.reg_write(a.UC_ARM_REG_SP, STACK)
            u.emu_start(level.HIST_SAMPLE | 1, STOP, count=120)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_SP), STACK)
            self.assertEqual(len(calls), total)

    def test_the_composition_wait_polls_every_10_ms_for_the_same_10_s(self):
        edit, = [e for e in self.patch.edits if e.address <= level.DRAW_POLL_SITE < e.address + len(e.replacement)]
        u, sleeps = self.u, []
        u.mem_write(edit.address, bytes(edit.replacement))
        u.mem_map(0xC1820000, 0x1000)
        u.mem_write(0xC18200B8 + 0x30, struct.pack('<I', 1))

        def back(value):
            uc_lr = u.reg_read(a.UC_ARM_REG_LR)
            u.reg_write(a.UC_ARM_REG_R0, value)
            u.reg_write(a.UC_ARM_REG_PC, uc_lr)

        def composing(uc, pc, size, _):
            back(int(len(sleeps) < self.composed_after))

        def sleep(uc, pc, size, _):
            sleeps.append(uc.reg_read(a.UC_ARM_REG_R0))
            back(0)

        u.hook_add(UC_HOOK_CODE, composing, begin=0x104512A8, end=0x104512A8)
        u.hook_add(UC_HOOK_CODE, sleep, begin=0x1021994A, end=0x1021994A)
        for self.composed_after, result, count in ((2, 1, 2), (9999, 0, 1000)):
            sleeps.clear()
            u.mem_write(0xC18200B8 + 0x34, bytes(4))
            u.reg_write(a.UC_ARM_REG_R0, 10_000)
            u.reg_write(a.UC_ARM_REG_SP, STACK)
            u.reg_write(a.UC_ARM_REG_LR, STOP | 1)
            u.emu_start(0x10453CCE | 1, STOP, count=100_000)
            self.assertEqual((u.reg_read(a.UC_ARM_REG_R0), sleeps), (result, [10] * count))

    def test_rate_at_59_94_hz(self):
        frames = [int(20_000 + i * 1000 / 59.94) for i in range(600)]   # 10 s
        for now in frames:
            self.frame(now, drawn=now - 30)
        self.assertEqual(len(self.arrived), 600)
        self.assertTrue(180 <= len(self.posts) <= 201, len(self.posts))  # every 3rd frame, ~20/s


if __name__ == '__main__':
    unittest.main()
