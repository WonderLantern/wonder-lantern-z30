# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Execute the dormant IMU-task hook against the stock call and branches."""
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R4, UC_ARM_REG_R5,
                                   UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR)
except ImportError:  # pragma: no cover
    Uc = None


@unittest.skipUnless(FIRMWARE.exists() and Uc, 'needs Z_30_0120.bin and Unicorn')
class ImuHookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        cls.stock = extract_eg(FIRMWARE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'shutter-sound', module_host=True,
                                      evr_hook=True, imu_hook=True)

    def run_site(self, image, stock_result, cell=0):
        from z30_extensions.features.modules.imu_hook import SITE, SUCCESS, FAILURE, ACCEL_READ, IMU_CELL
        from z30_extensions.platform.z30_120 import BASE
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, image)
        u.mem_map(0xC1832000, 0x1000)
        u.mem_map(0xC18EB000, 0x1000)  # boot clock before delayed sound settings restore
        u.mem_map(0x20000000, 0x10000)
        u.mem_map(0x30000000, 0x1000)
        u.mem_write(IMU_CELL, struct.pack('<I', cell))
        calls = []
        def fake_read(uc, addr, size, _):
            calls.append(('stock', uc.reg_read(UC_ARM_REG_R0)))
            uc.reg_write(UC_ARM_REG_R0, stock_result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, fake_read, begin=ACCEL_READ, end=ACCEL_READ + 1)
        def module_cb(uc, addr, size, _):
            calls.append(('module', uc.reg_read(UC_ARM_REG_R0)))
            uc.reg_write(UC_ARM_REG_R0, 0x5555)          # clobber: hook must restore
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, module_cb, begin=0x30000000, end=0x30000001)
        u.reg_write(UC_ARM_REG_R0, 0x20001020)
        u.reg_write(UC_ARM_REG_R4, 0x20004444)
        u.reg_write(UC_ARM_REG_R5, 0x20005555)
        u.reg_write(UC_ARM_REG_SP, 0x20008000)
        stops = []
        def stop(uc, addr, size, _):
            stops.append(addr); uc.emu_stop()
        for a in (SUCCESS, FAILURE):
            u.hook_add(UC_HOOK_CODE, stop, begin=a, end=a + 1)
        u.emu_start(SITE | 1, 0, count=200)
        regs = (u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R4),
                u.reg_read(UC_ARM_REG_R5), u.reg_read(UC_ARM_REG_SP))
        return stops, regs, calls

    def test_dormant_matches_stock(self):
        for result in (1, 0):
            stock = self.run_site(self.stock, result)
            hooked = self.run_site(self.image, result)
            self.assertEqual(stock, hooked)
            self.assertEqual(len(hooked[0]), 1)

    def test_armed_keeps_stock_result_and_branch(self):
        from z30_extensions.features.modules.imu_hook import SUCCESS, FAILURE
        for result, target in ((1, SUCCESS), (0, FAILURE)):
            stops, regs, calls = self.run_site(self.image, result, 0x30000001)
            self.assertEqual(stops, [target])
            self.assertEqual(regs, (result, 0x20004444, 0x20005555, 0x20008000))
            self.assertEqual(calls, [('stock', 0x20001020), ('module', result)])

    def test_only_expected_edit(self):
        names = [e['name'] for e in self.report['edits'] if e['name'] in ('evr-result-hook', 'imu-task-hook')]
        self.assertEqual(sorted(names), ['evr-result-hook', 'imu-task-hook'])


@unittest.skipUnless(FIRMWARE.exists() and Uc, 'needs Z_30_0120.bin and Unicorn')
class TrackerTriggerTest(unittest.TestCase):
    """The one IMU stub for gyro e-VR and the AF-C tracker (features/photo/af_tracker.py)."""
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        cls.image, cls.report = build(extract_eg(FIRMWARE.read_bytes()), ['gyro-evr', 'af-tracker'])

    def run_site(self, area_mode, half, trk=0, stock_result=1):
        from z30_extensions.features.modules.imu_hook import (SITE, SUCCESS, FAILURE, ACCEL_READ, IMU_CELL,
                                                             TRK_CELL, AFC_AREA_MODE, HALF)
        from z30_extensions.features.gyro.builtin import AUTO_CELL
        from z30_extensions.platform.z30_120 import BASE
        loader = int(self.report['features']['imu_hook']['tracker_loader'], 16)
        image = self.image
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, image)
        for a, n in ((0xC1810000, 0x1000), (0xC1832000, 0x1000), (0xC2370000, 0x10000), (0x20000000, 0x10000), (0x30000000, 0x20000)):
            u.mem_map(a, n)
        if AUTO_CELL & ~0xFFF != 0xC1832000:
            u.mem_map(AUTO_CELL & ~0xFFF, 0x1000)
        u.mem_write(IMU_CELL, struct.pack('<I', 0))
        u.mem_write(TRK_CELL, struct.pack('<I', trk))
        u.mem_write(AFC_AREA_MODE, struct.pack('<H', area_mode))
        u.mem_write(HALF, struct.pack('<I', half))
        calls = []
        def fake_read(uc, addr, size, _):
            uc.reg_write(UC_ARM_REG_R0, stock_result); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, fake_read, begin=ACCEL_READ, end=ACCEL_READ + 1)
        def stub(name):
            def cb(uc, addr, size, _):
                calls.append((name, uc.reg_read(UC_ARM_REG_R0)))
                uc.reg_write(UC_ARM_REG_R0, 0x5555); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            return cb
        u.hook_add(UC_HOOK_CODE, stub('loader'), begin=loader & ~1, end=(loader & ~1) + 1)
        u.hook_add(UC_HOOK_CODE, stub('tick'), begin=0x30010000, end=0x30010001)
        u.reg_write(UC_ARM_REG_R4, 0x20004444); u.reg_write(UC_ARM_REG_R5, 0x20005555)
        u.reg_write(UC_ARM_REG_SP, 0x20008000)
        stops = []
        def stop(uc, addr, size, _):
            stops.append(addr); uc.emu_stop()
        for a in (SUCCESS, FAILURE):
            u.hook_add(UC_HOOK_CODE, stop, begin=a, end=a + 1)
        u.emu_start(SITE | 1, 0, count=400)
        self.assertEqual((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R4), u.reg_read(UC_ARM_REG_R5),
                          u.reg_read(UC_ARM_REG_SP)), (stock_result, 0x20004444, 0x20005555, 0x20008000))
        self.assertEqual(stops, [SUCCESS if stock_result == 1 else FAILURE])
        return [name for name, _ in calls], calls

    def test_loader_starts_on_photo_af_c_half_press_and_movie_af_f(self):
        self.assertEqual(self.run_site(0x0206, 1)[0], ['loader'])
        self.assertEqual(self.run_site(0x0206, 0)[0], [])        # photo AF-C without a half-press
        self.assertEqual(self.run_site(0x0406, 0)[0], ['loader'])  # movie auto-area AF-F
        self.assertEqual(self.run_site(0x0106, 1)[0], [])        # AF-S
        self.assertEqual(self.run_site(0x0402, 1)[0], [])        # AF-F, not auto-area
        self.assertEqual(self.run_site(0x0406, 0, stock_result=0)[0], [])   # a failed read

    def test_running_tracker_gets_every_tick_with_the_stock_result(self):
        for result in (1, 0):
            names, calls = self.run_site(0x0106, 0, trk=0x30010001, stock_result=result)
            self.assertEqual(calls, [('tick', result)])
        self.assertEqual(self.run_site(0x0206, 1, trk=2)[0], [])  # busy (loading): nothing
        self.assertEqual(self.run_site(0x0206, 1, trk=0xFFFF)[0], [])   # failed: never again


if __name__ == '__main__':
    unittest.main()
