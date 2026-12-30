# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test for nor_dump: ptp_xfer (0x9FF2..0x9FF6) plus ReadTrace (0x9FF7).

The patch must keep every file operation and expose the NOR window, so the tests
boot the resident card loader with a real WL.PATCH and drive both the trace
handler and the stock opcode table through the patched LOOKUP.
"""
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_LR,
                                   UC_ARM_REG_SP)
    import keystone  # noqa: F401
except ImportError:
    Uc = None

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.card import loader as cl
from z30_extensions.features.research import nor_dump
from z30_extensions.features.research import ptp_xfer as px
from tests.test_card_loader import Camera, STACK

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
DATA_BUF = 0xD0200000
DATA_HDR = 0xD01FF000
REQ_BUF = 0xD01FE000
RET_STOP = 0xD01FD000
DATA_CAP = 0x40000
# Stand-in for NOR 0x10000000..: the EG image starts at 0x10020000, so the first
# 128 KiB of the mapped region is free for a known pattern.
NOR_MARKER = bytes((i * 7 + 3) & 0xFF for i in range(nor_dump.BOOT_SIZE))


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class NorDumpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}

    def _boot(self, **kwargs):
        patch = nor_dump.build_patch(self.eg, self.resident, **kwargs)
        files = {'A:\\Z30\\WL.PATCH': card.pack(patch)}
        cam = Camera(self.resident.image, self.functions, files)
        self.sent, self.responses = [], []

        def send_data():
            buf, length = cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2)
            self.sent.append(bytes(cam.uc.mem_read(buf, length)))
            return 1

        def respond():
            self.responses.append(cam.r(UC_ARM_REG_R1))
            return 0

        services = {
            px.CACHE_CLEAN: lambda: 0,
            px.DATA_BUFFER: lambda: DATA_BUF,
            px.DATA_CAPACITY: lambda: DATA_CAP,
            px.DATA_HEADER: lambda: DATA_HDR,
            px.SEND_DATA: send_data,
            px.RESPOND: respond,
        }
        for addr, fn in services.items():
            cam.services[addr] = fn
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)

        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        self.assertIn('WL.PATCH S=01 ', files['A:\\Z30\\WL.LOG'].decode())
        cam.uc.mem_write(nor_dump.BOOT_BASE, NOR_MARKER)
        return cam

    def _call_thumb(self, cam, addr, r0=0, r1=0):
        cam.uc.reg_write(UC_ARM_REG_R0, r0)
        cam.uc.reg_write(UC_ARM_REG_R1, r1)
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
        cam.uc.emu_start(addr | 1, RET_STOP, count=5_000_000)
        return cam.uc.reg_read(UC_ARM_REG_R0)

    def _lookup(self, cam, opcode):
        # The patched LOOKUP through its writable DRAM alias (Unicorn does not
        # remap 0x10000000 -> 0xCC400000).
        rec_addr = self._call_thumb(cam, px.LOOKUP + cl.ALIAS, r0=opcode)
        return struct.unpack('<7I', cam.uc.mem_read(rec_addr, 28))

    def _make_req(self, cam, opcode, params):
        blob = struct.pack('<IHH I', 12 + 4 * len(params), 1, opcode, 1)
        blob += b''.join(struct.pack('<I', p & 0xFFFFFFFF) for p in params)
        cam.uc.mem_write(REQ_BUF, blob)
        return REQ_BUF

    def _trace(self, cam, execute, offset, max_len):
        self.sent.clear()
        self._call_thumb(cam, execute, r1=self._make_req(cam, px.OP_TRACE, [offset, max_len]))
        return b''.join(self.sent), self.responses[-1]

    def test_opcodes_stay_available(self):
        cam = self._boot()
        self.assertEqual(self._lookup(cam, px.OP_TRACE)[:2], (px.OP_TRACE, 1))
        self.assertEqual(self._lookup(cam, px.OP_TRACE)[4] & 1, 1)
        for opcode in (px.OP_BEGIN, px.OP_CHUNK, px.OP_COMMIT, px.OP_ABORT, px.OP_READ):
            self.assertEqual(self._lookup(cam, opcode)[0], opcode)

    def test_reads_the_nor_window(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]

        data, status = self._trace(cam, execute, 0, 0x100)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, NOR_MARKER[:0x100])

        data, status = self._trace(cam, execute, 0x1234, 0x800)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, NOR_MARKER[0x1234:0x1234 + 0x800])

        # Straddles 0x10020000 (the EG image): the window is one contiguous read.
        tail = nor_dump.BOOT_SIZE - 0x20
        beyond = bytes(cam.uc.mem_read(nor_dump.BOOT_BASE + nor_dump.BOOT_SIZE, 0x20))
        data, status = self._trace(cam, execute, tail, 0x40)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, NOR_MARKER[tail:] + beyond)

    def test_max_len_is_clamped_to_the_data_buffer(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]
        data, status = self._trace(cam, execute, 0, DATA_CAP + 0x1000)
        self.assertEqual(status, px.OK)
        self.assertEqual(len(data), DATA_CAP)
        self.assertEqual(data[:nor_dump.BOOT_SIZE], NOR_MARKER)

    def test_window_end_and_bad_parameters(self):
        cam = self._boot(size=nor_dump.BOOT_SIZE)
        execute = self._lookup(cam, px.OP_TRACE)[4]

        data, status = self._trace(cam, execute, nor_dump.BOOT_SIZE - 0x10, 0x100)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, NOR_MARKER[-0x10:])

        # Past the end of the window: a successful but empty read.
        data, status = self._trace(cam, execute, nor_dump.BOOT_SIZE, 0x10)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, b'')

        # Fewer than two parameters is a client error, not an empty read.
        self.sent.clear()
        self._call_thumb(cam, execute, r1=self._make_req(cam, px.OP_TRACE, [0]))
        self.assertEqual(self.responses[-1], px.INVALID_PARAMETER)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
