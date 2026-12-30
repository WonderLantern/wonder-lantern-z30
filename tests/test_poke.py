# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test for poke: 0x9FF7 writes a word and returns the readback.

The poke reuses the ptp_xfer trace record, so the tests boot the resident card
loader with a real WL.PATCH, drive the patched LOOKUP, and check that the write
lands and that the four bytes sent back are what the address reads afterwards.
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
from z30_extensions.features.research import poke
from z30_extensions.features.research import ptp_xfer as px
from tests.test_card_loader import Camera, STACK

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
DATA_BUF = 0xD0200000
DATA_HDR = 0xD01FF000
REQ_BUF = 0xD01FE000
RET_STOP = 0xD01FD000
DATA_CAP = 0x40000
# Free space inside the mapped NOR window (the vector table is below it).
TARGET = 0x10000100


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class PokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}

    def _boot(self):
        patch = poke.build_patch(self.eg, self.resident)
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
        return cam

    def _call_thumb(self, cam, addr, r0=0, r1=0):
        cam.uc.reg_write(UC_ARM_REG_R0, r0)
        cam.uc.reg_write(UC_ARM_REG_R1, r1)
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
        cam.uc.emu_start(addr | 1, RET_STOP, count=5_000_000)
        return cam.uc.reg_read(UC_ARM_REG_R0)

    def _lookup(self, cam, opcode):
        rec_addr = self._call_thumb(cam, px.LOOKUP + cl.ALIAS, r0=opcode)
        return struct.unpack('<7I', cam.uc.mem_read(rec_addr, 28))

    def _make_req(self, cam, opcode, params):
        blob = struct.pack('<IHH I', 12 + 4 * len(params), 1, opcode, 1)
        blob += b''.join(struct.pack('<I', p & 0xFFFFFFFF) for p in params)
        cam.uc.mem_write(REQ_BUF, blob)
        return REQ_BUF

    def _poke(self, cam, execute, address, value):
        self.sent.clear()
        self._call_thumb(cam, execute, r1=self._make_req(cam, px.OP_TRACE, [address, value]))
        return b''.join(self.sent), self.responses[-1]

    def test_opcodes_stay_available(self):
        cam = self._boot()
        self.assertEqual(self._lookup(cam, px.OP_TRACE)[:2], (px.OP_TRACE, 1))
        self.assertEqual(self._lookup(cam, px.OP_TRACE)[4] & 1, 1)
        for opcode in (px.OP_BEGIN, px.OP_CHUNK, px.OP_COMMIT, px.OP_ABORT, px.OP_READ):
            self.assertEqual(self._lookup(cam, opcode)[0], opcode)

    def test_writes_and_returns_the_readback(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]
        cam.uc.mem_write(TARGET, b'\x00\x00\x00\x00')

        data, status = self._poke(cam, execute, TARGET, 0xDEADBEEF)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, struct.pack('<I', 0xDEADBEEF))
        self.assertEqual(bytes(cam.uc.mem_read(TARGET, 4)), struct.pack('<I', 0xDEADBEEF))

    def test_overwrites_an_existing_value(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]
        cam.uc.mem_write(TARGET, struct.pack('<I', 0x11223344))

        data, status = self._poke(cam, execute, TARGET, 0xAABBCCDD)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, struct.pack('<I', 0xAABBCCDD))
        self.assertEqual(bytes(cam.uc.mem_read(TARGET, 4)), struct.pack('<I', 0xAABBCCDD))

    def test_read_only_value_skips_the_write(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]
        cam.uc.mem_write(TARGET, struct.pack('<I', 0x0BADF00D))

        data, status = self._poke(cam, execute, TARGET, 0xFFFFFFFF)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, struct.pack('<I', 0x0BADF00D))
        self.assertEqual(bytes(cam.uc.mem_read(TARGET, 4)), struct.pack('<I', 0x0BADF00D))

    def test_no_load_value_returns_a_fixed_constant(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]
        cam.uc.mem_write(TARGET, struct.pack('<I', 0x0BADF00D))

        data, status = self._poke(cam, execute, TARGET, 0xFFFFFFFE)
        self.assertEqual(status, px.OK)
        self.assertEqual(data, struct.pack('<I', 0xDEADBEEF))
        self.assertEqual(bytes(cam.uc.mem_read(TARGET, 4)), struct.pack('<I', 0x0BADF00D))

    def test_rejects_a_short_request(self):
        cam = self._boot()
        execute = self._lookup(cam, px.OP_TRACE)[4]
        self.sent.clear()
        self._call_thumb(cam, execute, r1=self._make_req(cam, px.OP_TRACE, [TARGET]))
        self.assertEqual(self.responses[-1], px.INVALID_PARAMETER)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
