# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The int8 speed test (features/research/qnn_bench.py) in Unicorn, from the patch's load-time
function to the end of its task, with the stock calls it makes replaced; sleeps pass many times faster."""
import shutil
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'research' / 'detect')]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    import numpy  # noqa: F401
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, arm_const as k
except ImportError:                                   # pragma: no cover
    Uc = None

TAIL, POOL, STACK, RET = 0x20000000, 0xD0000000, 0x28008000, 0x2800F000
ALLOC, TIME, SLEEP, BUILD, START = 0x10211F4C, 0x101D8300, 0x1021994A, 0x10219876, 0x10199CD6
WORDS = (0xC23A9CB0, 0xC23AA28C, 0xC237CAFC)


class Finished(Exception):
    pass


@unittest.skipUnless(Uc and SOURCE.exists() and shutil.which('arm-none-eabi-gcc'), 'needs unicorn, numpy, the compiler and Z_30_0120.bin')
class BenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import qnn_bench
        from z30_extensions.plan import Plan
        cls.plan = Plan(bytes(extract_eg(SOURCE.read_bytes())), tail_base=TAIL, card=True, resident=dict(cjk_font_table=0x10001000))
        qnn_bench.add(cls.plan, qnn_bench.payload())
        cls.info = cls.plan.features['qnn_bench']

    def machine(self, room=True, build_rc=0, speed=80):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for at, n in ((TAIL, 1 << 20), (POOL, 1 << 20), (0x28000000, 0x10000), (0x10000000, 0x400000), (0xC2300000, 0x100000)):
            u.mem_map(at, n)
        u.mem_write(TAIL, bytes(self.plan.tail))
        u.mem_write(POOL, b'\xA5' * (1 << 20))
        self.now, self.calls, self.error = 1000, [], None
        r = lambda i: u.reg_read(getattr(k, f'UC_ARM_REG_R{i}'))

        def stock(uc, at, *_):
            result = 0
            if at == ALLOC:
                self.size = r(0)
                result = POOL + 8 if room else 0
            elif at == TIME:
                self.now += 3
                u.mem_write(r(0), struct.pack('<Q', self.now))
            elif at == SLEEP:
                if r(0) == 1000:
                    self.error = Finished()
                    u.emu_stop()
                self.now += r(0) * 1000 * speed
                u.mem_write(WORDS[0], struct.pack('<I', self.now // 33333))
            elif at == BUILD:
                self.task, self.entry = r(0), r(1)
                self.config = struct.unpack('<8I', u.mem_read(r(2), 32))
                u.mem_write(r(0), struct.pack('<I', 77))
                result = build_rc
            self.calls.append(at)
            u.reg_write(k.UC_ARM_REG_R0, result)
            u.reg_write(k.UC_ARM_REG_PC, u.reg_read(k.UC_ARM_REG_LR))
        for at in (ALLOC, TIME, SLEEP, BUILD, START):
            u.hook_add(UC_HOOK_CODE, stock, begin=at, end=at)

    def go(self, address, arg=0):
        self.u.reg_write(k.UC_ARM_REG_R0, arg)
        self.u.reg_write(k.UC_ARM_REG_SP, STACK)
        self.u.reg_write(k.UC_ARM_REG_LR, RET | 1)
        self.u.emu_start(address | 1, RET)

    def load(self):
        self.go(int(self.info['on_load'], 16))
        return struct.unpack('<2I', self.u.mem_read(self.info['window'], 8))

    def test_whole_test_run(self):
        import qnn_bench as tool
        self.machine()
        at, size = self.load()
        self.assertEqual(self.calls, [ALLOC, TIME, BUILD, START])        # no sleep, card or property call at load
        self.assertEqual(self.config[:3], (2, 31, 8192))
        self.assertLess(self.size, 256 << 10)
        end = POOL + 8 + self.size
        self.go(self.entry & ~1, self.task)
        self.assertIsInstance(self.error, Finished)
        data = bytes(self.u.mem_read(at, size))
        head, stats, phases = tool.parse(data)
        self.assertEqual((head[2], head[4], head[13]), (3, 12, 0))       # finished, every phase, no wrong output
        self.assertGreater(head[12], 100)
        ops = head[10] + head[11]
        self.assertTrue(all(s[0] for s in stats[:ops] + stats[tool.MAX_OPS:]))
        self.assertFalse(any(s[0] for s in stats[ops:tool.MAX_OPS]))
        self.assertEqual([p[0] for p in phases], [0, 1, 2] * 4)
        self.assertTrue(all(p[3] and p[16] for p in phases))
        self.assertIn('0 wrong', tool.text(data))
        self.assertEqual(bytes(self.u.mem_read(end, 256)), b'\xA5' * 256)
        self.assertEqual(bytes(self.u.mem_read(POOL, 8)), b'\xA5' * 8)

    def test_wrong_output_is_seen(self):
        """A damaged weight changes the hash: the self-check works."""
        import qnn_bench as tool
        self.machine(speed=400)
        at, size = self.load()
        roi = struct.unpack('<I', self.u.mem_read(self.task + 32 * 4 + 32 + 4, 4))[0]
        first_weight = roi + struct.unpack('<I', self.u.mem_read(roi + 64 + 28, 4))[0]
        self.u.mem_write(first_weight, b'\x7f\x00' * 72)
        self.go(self.entry & ~1, self.task)
        self.assertGreater(tool.parse(bytes(self.u.mem_read(at, size)))[0][13], 0)

    def test_no_memory_or_no_task(self):
        self.machine(room=False)
        self.assertEqual(self.load(), (0, 0))
        self.assertEqual(self.calls, [ALLOC])
        self.machine(build_rc=5)
        at, _ = self.load()
        self.assertNotIn(START, self.calls)
        self.assertEqual(struct.unpack('<I', self.u.mem_read(at + 8, 4))[0], 0xE1)


if __name__ == '__main__':
    unittest.main()
