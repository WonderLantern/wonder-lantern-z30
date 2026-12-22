# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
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
        link = self.patch.link_base
        u.mem_map(link, (len(self.patch.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(link, self.patch.tail)
        slots = []
        for edit in self.patch.edits:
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

    def test_rate_at_59_94_hz(self):
        frames = [int(20_000 + i * 1000 / 59.94) for i in range(600)]   # 10 s
        for now in frames:
            self.frame(now, drawn=now - 30)
        self.assertEqual(len(self.arrived), 600)
        self.assertTrue(180 <= len(self.posts) <= 201, len(self.posts))  # every 3rd frame, ~20/s


if __name__ == '__main__':
    unittest.main()
