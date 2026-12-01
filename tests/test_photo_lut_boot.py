"""photo-lut, card builds: the load-time preview restore (_boot_preview_asm).

Runs the assembled function in Unicorn with the framework, the file system and the
live-view refresh modelled: with a LUT selected it reads that file's 512-byte header,
copies the MP01 block into the preview buffer and asks the live view for a refresh and
commit; anything else (no state, OFF, no file, short read, no MP01) leaves the buffer
alone. It always returns 1 (a load-time function that fails would fail the load).
"""
import struct
import unittest

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.host.photo_lut import MIPU_BLOCK_BYTES, MIPU_BLOCK_OFFSET, MIPU_MAGIC, YF4_HEADER_BYTES

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
                                   UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_CPSR)
except ImportError:  # pragma: no cover
    Uc = None

CODE, BUFFER, MIPU, STATE, STACK, STOP = 0x20000000, 0x20010000, 0x20011000, 0x20012000, 0x2003F000, 0x20030000
ENSURE, PLUT_GET = 0x20020001, 0x20020101


def header(magic=MIPU_MAGIC):
    data = bytearray(YF4_HEADER_BYTES)
    struct.pack_into('<I', data, MIPU_BLOCK_OFFSET, magic)
    for k in range(4, MIPU_BLOCK_BYTES, 4):
        struct.pack_into('<I', data, MIPU_BLOCK_OFFSET + k, 0x01010101 * (k // 4))
    return bytes(data)


@unittest.skipUnless(Uc, 'needs unicorn')
class BootPreviewTest(unittest.TestCase):
    def run_boot(self, state, slot, files, short=False, live=True):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x40000)
        code = assemble(pl._boot_preview_asm(ENSURE & ~1, PLUT_GET & ~1, BUFFER, MIPU), CODE, pl.BOOT_BYTES)
        uc.mem_write(CODE, code)
        uc.mem_write(STATE, struct.pack('<I', slot))
        calls, opened = [], {}

        def ret(value):
            uc.reg_write(UC_ARM_REG_R0, value)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def hook(u, address, size, _):
            r = [u.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
            if address == STOP:
                u.emu_stop()
            elif address == ENSURE & ~1:
                ret(STATE if state else 0)
            elif address == PLUT_GET & ~1:
                ret(STATE if state else 0)
            elif address == pl.FS_OPEN:
                path = bytes(u.mem_read(r[0], 20)).split(b'\0')[0].decode()
                calls.append(('open', path))
                if path in files:
                    opened[7] = files[path]
                    ret(7)
                else:
                    ret(0xFFFFFFFF)
            elif address == pl.FS_READ:
                data = opened[r[0]][:r[2] - (1 if short else 0)]
                u.mem_write(r[1], data)
                u.mem_write(r[3], struct.pack('<I', len(data)))
                ret(0)
            elif address == pl.FS_CLOSE:
                calls.append(('close', r[0]))
                ret(0)
            elif address == pl.CACHE_CLEAN_INVALIDATE:
                ret(0)
            elif address == pl.LV_REFRESH:
                calls.append(('refresh', r[0], r[1]))
                ret(1 if live else 0)
            elif address == pl.LV_COMMIT:
                calls.append(('commit', r[0]))
                ret(0)
        uc.hook_add(UC_HOOK_CODE, hook)
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start(CODE | 1, STOP, count=20000)
        self.assertEqual((uc.reg_read(UC_ARM_REG_PC), uc.reg_read(UC_ARM_REG_SP)), (STOP, STACK))
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 1)
        return bytes(uc.mem_read(MIPU, MIPU_BLOCK_BYTES)), calls

    def test_selected_lut_preview_is_loaded(self):
        for slot in (1, 4):
            path = f'A:\\Z30\\LUT\\LUT{slot}.YF4'
            mipu, calls = self.run_boot(True, slot, {path: header()})
            self.assertEqual(mipu, header()[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES])
            self.assertEqual(calls, [('open', path), ('close', 7), ('refresh', 0, pl.LV_SETTINGS), ('commit', 0)])
        # Live view not running yet: no commit (its start applies the preview).
        mipu, calls = self.run_boot(True, 2, {'A:\\Z30\\LUT\\LUT2.YF4': header()}, live=False)
        self.assertEqual((mipu[:4], calls[-1]), (struct.pack('<I', MIPU_MAGIC), ('refresh', 0, pl.LV_SETTINGS)))

    def test_nothing_to_restore(self):
        empty = bytes(MIPU_BLOCK_BYTES)
        for state, slot, files, short in ((False, 1, {}, False), (True, 0, {}, False), (True, 5, {}, False),
                                          (True, 3, {}, False),
                                          (True, 3, {'A:\\Z30\\LUT\\LUT3.YF4': header()}, True),
                                          (True, 3, {'A:\\Z30\\LUT\\LUT3.YF4': header(0x12345678)}, False)):
            mipu, calls = self.run_boot(state, slot, files, short)
            self.assertEqual(mipu, empty, (state, slot, short))
            self.assertNotIn('refresh', [c[0] for c in calls])


if __name__ == '__main__':
    unittest.main()
