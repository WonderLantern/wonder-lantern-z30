# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test for exmcu_trace + ptp_xfer (0x9FF7 ReadTrace)."""
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                   UC_ARM_REG_LR, UC_ARM_REG_SP)
    import keystone  # noqa: F401
except ImportError:
    Uc = None

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.card import loader as cl
from z30_extensions.features.research import exmcu_trace as et, ptp_xfer as px
from tests.test_card_loader import Camera, STACK

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
DATA_BUF = 0xD0200000
REQ_BUF = 0xD01FE000
RET_STOP = 0xD01FD000
SCRATCH = 0xD01FC000


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class ExmcuTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}

    def test_tx_rx_capture_and_read_trace(self):
        patch = et.build_patch(self.eg, self.resident)
        files = {'A:\\Z30\\WL.PATCH': card.pack(patch)}
        cam = Camera(self.resident.image, self.functions, files)

        sent = []
        resps = []

        def send_data():
            sent.append(bytes(cam.uc.mem_read(cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2))))
            return 1

        def respond():
            resps.append(cam.r(UC_ARM_REG_R1))
            return 0

        rx_payload_addr = SCRATCH + 0x200
        cam.uc.mem_write(rx_payload_addr, b'\xAA\xBB\xCC\xDD\xEE\xFF')
        cam.uc.mem_write(et.MS_CLOCK, struct.pack('<I', 12345))

        services = {
            px.CACHE_CLEAN: lambda: 0,
            px.DATA_BUFFER: lambda: DATA_BUF,
            px.DATA_CAPACITY: lambda: 0x20000,
            px.SEND_DATA: send_data,
            px.RESPOND: respond,
            et.GET_RX_BUF: lambda: rx_payload_addr,
            # Stop right when stock TX/RX resume is reached!
            et.TX_RESUME: lambda: 0,
            et.RX_RESUME: lambda: 0,
        }
        for addr, fn in services.items():
            cam.services[addr] = fn
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)

        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        self.assertIn('WL.PATCH S=01 ', files['A:\\Z30\\WL.LOG'].decode())

        def run_to(start_addr, stop_addr, r0=0, r1=0, r2=0):
            cam.uc.reg_write(UC_ARM_REG_R0, r0)
            cam.uc.reg_write(UC_ARM_REG_R1, r1)
            cam.uc.reg_write(UC_ARM_REG_R2, r2)
            cam.uc.reg_write(UC_ARM_REG_SP, STACK)
            cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
            cam.uc.emu_start(start_addr | 1, stop_addr, count=1_000_000)

        # Simulate TX on CH 0x01, Q 0, payload b'\x0A\x00\x00\x00'
        tx_payload_addr = SCRATCH + 0x100
        tx_desc_addr = SCRATCH
        cam.uc.mem_write(tx_payload_addr, b'\x0A\x01\x02\x03\x04')
        cam.uc.mem_write(tx_desc_addr, struct.pack('<II B', tx_payload_addr, 5, 0))
        run_to(et.TX_SITE + cl.ALIAS, et.TX_RESUME, r0=0x01, r1=tx_desc_addr)

        # Simulate RX on CH 0x04 (Battery), Q 1, 6 bytes
        cam.uc.mem_write(et.MS_CLOCK, struct.pack('<I', 12400))
        run_to(et.RX_SITE + cl.ALIAS, et.RX_RESUME, r0=0x04, r1=1, r2=6)

        # Read ring buffer via 0x9FF7 ReadTrace
        run_to(px.LOOKUP + cl.ALIAS, RET_STOP, r0=px.OP_TRACE)
        rec_addr = cam.uc.reg_read(UC_ARM_REG_R0)
        rec = struct.unpack('<7I', cam.uc.mem_read(rec_addr, 28))
        self.assertEqual(rec[0], px.OP_TRACE)

        req = struct.pack('<IHH III', 20, 1, px.OP_TRACE, 1, 0, et.RING_BYTES)
        cam.uc.mem_write(REQ_BUF, req)
        run_to(rec[4], RET_STOP, r0=0, r1=REQ_BUF)
        self.assertEqual(resps[-1], px.OK)
        self.assertEqual(len(sent[-1]), et.RING_BYTES)

        hdr, recs = et.parse_ring(sent[-1])
        self.assertEqual(hdr['write_seq'], 2)
        self.assertEqual(len(recs), 2)
        self.assertEqual((recs[0]['dir'], recs[0]['ch'], recs[0]['ms'], recs[0]['payload']),
                         ('TX', 0x01, 12345, b'\x0A\x01\x02\x03\x04'))
        self.assertEqual((recs[1]['dir'], recs[1]['ch'], recs[1]['ms'], recs[1]['payload']),
                         ('RX', 0x04, 12400, b'\xAA\xBB\xCC\xDD\xEE\xFF'))


if __name__ == '__main__':
    unittest.main()
