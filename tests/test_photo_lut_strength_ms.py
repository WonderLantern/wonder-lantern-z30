"""The LUT strength row's value carries the last photo's LUT time ("100% 980ms")."""
import struct
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import photo_lut as pl, photo_lut_strength_ui as pst
from z30_extensions.platform.z30_120 import BASE

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP,
    )
except ImportError:  # pragma: no cover
    Uc = None

STOCK_PATH = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
STATE = 0x90000000
STACK = 0x91000000
DONE = 0x92000000


@unittest.skipUnless(Uc and STOCK_PATH.exists(), 'needs unicorn and Z_30_0120.bin')
class LutStrengthMsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        img, rep = build(extract_eg(STOCK_PATH.read_bytes()), ['photo-lut'], menu_tab=True)
        fw = {k: int(v, 16) & ~1 for k, v in rep['features']['menu_framework']['functions'].items()}
        cls.labels = int(rep['features']['photo_lut_strength_control']['functions']['plutst_labels'], 16)
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(img) + 0x80000 + 0xFFF) & ~0xFFF)
        u.mem_write(BASE, img)
        for base in (STATE, STACK - 0x10000, DONE):
            u.mem_map(base, 0x10000)
        u.mem_write(DONE, bytes.fromhex('00be'))  # bkpt
        for name in ('text', 'text_ascii', 'plut_get'):
            u.mem_write(fw[name], bytes.fromhex('7047'))
        cls.u, cls.fw, cls.state = u, fw, [STATE]
        cls.texts = []

        def hook(uc, addr, size, _):
            if addr == fw['plut_get']:
                uc.reg_write(UC_ARM_REG_R0, cls.state[0])
            elif addr == fw['text_ascii']:
                r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
                cls.texts.append((bytes(uc.mem_read(r0, 32)).split(b'\0')[0].decode('ascii'), r1))
        u.hook_add(UC_HOOK_CODE, hook)

    def value(self, strength, ms, count, state=STATE):
        u = self.u
        u.mem_write(STATE + pl.ST_MS, struct.pack('<2I', ms, count))
        u.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', strength))
        self.state[0] = state
        self.texts.clear()
        u.reg_write(UC_ARM_REG_CPSR, 0x13 | 0x20)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(self.labels, DONE)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        (text, slot), = self.texts
        self.assertEqual(slot, pst.CURRENT_SLOT)
        return text

    def test_value(self):
        self.assertEqual(self.value(0, 0, 0), '100%')            # no photo yet
        self.assertEqual(self.value(0, 980, 3), '100% 980ms')
        self.assertEqual(self.value(2, 7, 1), '50% 7ms')
        self.assertEqual(self.value(1, 0, 1), '75% 0ms')
        self.assertEqual(self.value(3, 4294967295, 1), '25% 4294967295ms')
        self.assertEqual(self.value(9, 1234, 1), '100% 1234ms')  # out-of-range strength
        self.assertEqual(self.value(0, 1234, 1, state=0), '100%')  # no LUT state


if __name__ == '__main__':
    unittest.main()
