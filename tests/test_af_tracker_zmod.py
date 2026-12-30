# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the research ZMOD (it also runs every tracker scenario of test_af_tracker_module) of the AF-C tracker (-DZMOD, af_tracker_zmod.inc).

Run 1 arms the IMU and AF hook cells; ticks track a moving textured object and record
every fourth tick; Run 2 unhooks, restores the window / group size and writes an RC file
that parse_afrecord reads, with the tracker state in each frame header.
"""
import os, shutil, struct, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests')); sys.path.insert(0, str(ROOT / 'research' / 'af'))
import test_af_tracker_module as tm
try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_PC, UC_ARM_REG_LR
except ImportError:                                   # pragma: no cover
    UC_HOOK_CODE = None

IMU_CELL = 0xC1832D48
POOL = 0xC4000000


@unittest.skipIf(UC_HOOK_CODE is None or not tm.GCC, 'needs unicorn, a POSIX shell and arm-none-eabi-gcc')
class TrackerZmodTest(tm.TrackerModuleTest):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_tracker_zmod' / 'build.sh'), str(Path(tmp) / 'm.bin')],
                       check=True, env=dict(os.environ, AF_TRACKER_ELF=str(Path(tmp) / 'm.elf')))
        cls.code = (Path(tmp) / 'm.bin').read_bytes()
        nm = subprocess.run(['arm-none-eabi-nm', str(Path(tmp) / 'm.elf')], capture_output=True, text=True, check=True).stdout
        cls.G = next(int(l.split()[0], 16) for l in nm.splitlines() if l.split()[-1] == 'G')
        shutil.rmtree(tmp)

    def setUp(self):
        self.files, self.text, self.pool = {}, '', POOL
        super().setUp()

    # the base class arms through module_init + handler; extend its stub hooks
    def call(self, fn, *args, r5=0):
        if not getattr(self, '_extra', False):
            self._extra = True
            u = self.u
            u.mem_map(POOL, 0x800000)                     # 0xC25A1000: the base class maps 0xC25A0000 (v91)
            u.mem_write(0x1021C360, bytes.fromhex('00f0'))
            for site, val in ((0x101ACF20, '00f0'), (0x101D8F54, '00f0'), (0x101AB016, '00f0')):
                u.mem_write(site, bytes.fromhex(val))
            def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
            def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            def hook(uc, addr, size, _):
                if addr == 0x10211F4C:
                    a = self.pool; self.pool += (r(0) + 0xFFF) & ~0xFFF; ret(a)
                elif addr == 0x102C8AFC:
                    self.cur = bytes(u.mem_read(r(0), 24)).split(b'\0')[0].decode(); self.files[self.cur] = b''; ret(3)
                elif addr == 0x102C8A6A:
                    self.files[self.cur] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
                elif addr == 0x102C89EE:
                    ret(0)
                elif addr == 0x10300010:
                    self.text = bytes(u.mem_read(r(0), 41)).split(b'\0')[0].decode(); ret(1)
            for a in (0x10211F4C, 0x102C8AFC, 0x102C8A6A, 0x102C89EE, 0x10300010):
                u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
        return super().call(fn, *args, r5=r5)

    def cell(self, a):
        return super().cell(IMU_CELL if a == tm.TRK else a)

    def test_off_leaves_everything_stock(self):           # not applicable: the module has no menu
        pass

    def test_movie_af_f_sets_only_the_group_size(self):
        pass

    def test_old_size_values_are_not_on(self):            # no menu: always on
        pass

    def test_tracking_ticks_every_25_ms_and_stock_period_comes_back(self):   # its OFF step needs the menu
        pass

    def test_records_and_saves(self):
        self.assertEqual(self.text, 'Tracking + rec, Run=save')        # setUp: init and Run 1
        self.assertNotEqual(self.cell(IMU_CELL), 0)
        self.follow((200, 200), (6, 0), 24)
        self.assertEqual(self.g('state'), tm.TRACK)
        self.call(self.handler, tm.API, tm.CTX)
        self.assertTrue(self.text.startswith('Saved F'), self.text)
        self.assertEqual(self.cell(IMU_CELL), 0)
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(tm.WIN4, 4)), (11, 9))
        (name, data), = self.files.items()
        self.assertRegex(name, r'^A:\\Z30\\RC\d{6}\.BIN$')
        import parse_afrecord as pr
        frames = pr.load(data)
        self.assertGreaterEqual(len(frames), 5)
        self.assertEqual(struct.unpack_from('<2I', data, 24), (74, 64))     # v58 64-byte frame headers (v70..v72 320): 64-byte frame headers
        last = frames[-1]['header']
        x, y = struct.unpack_from('<2h', last, 16)
        self.assertEqual(last[20], tm.TRACK)
        self.assertGreater(x, 200)
        picks, near, fb, none, period = struct.unpack_from('<5H', last, 32)
        self.assertEqual(picks, near + fb + none)
        self.assertEqual(period, 33)                                     # the IMU period while tracking (v62: 33 - work)
        self.assertEqual(last[43:45], bytes((3, 3)))                     # v58: a 64 px subject, a 3 x 3 window
        self.assertGreaterEqual(struct.unpack_from('<H', last, 48)[0], 1)  # ticks since the last frame


if __name__ == '__main__':
    unittest.main()
