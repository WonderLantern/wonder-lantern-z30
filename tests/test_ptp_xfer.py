# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test for ptp_xfer (0x9FF2..0x9FF6) loaded via the resident card loader."""
import binascii
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                   UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP)
    import keystone  # noqa: F401
except ImportError:
    Uc = None

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.card import loader as cl
from z30_extensions.features.research import ptp_xfer as px
from tests.test_card_loader import Camera, STACK

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
DATA_BUF = 0xD0200000
DATA_HDR = 0xD01FF000
REQ_BUF = 0xD01FE000
RET_STOP = 0xD01FD000
DATA_CAP = 0x40000


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class PtpXferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}

    def _boot_camera(self, extra_files=None, remote_lv=False):
        patch = px.build_standalone_patch(self.eg, self.resident, remote_lv=remote_lv)
        files = {'A:\\Z30\\WL.PATCH': card.pack(patch)}
        if extra_files:
            files.update(extra_files)
        cam = Camera(self.resident.image, self.functions, files)

        self.cleaned = []
        self.sent_data = []
        self.responses = []

        def cstr(addr):
            return bytes(cam.uc.mem_read(addr, 64)).split(b'\0')[0].decode()

        def cache_clean():
            self.cleaned.append((cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1)))
            return 0

        def file_delete():
            path = cstr(cam.r(UC_ARM_REG_R0))
            return cl.SUCCESS if files.pop(path, None) is not None else 0x0437FFFF

        def file_rename():
            src = cstr(cam.r(UC_ARM_REG_R0))
            dst = cstr(cam.r(UC_ARM_REG_R1))
            if src not in files:
                return 0x0437FFFF
            files[dst] = files.pop(src)
            return cl.SUCCESS

        def send_data():
            buf, length = cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2)
            self.sent_data.append(bytes(cam.uc.mem_read(buf, length)))
            return 1

        def respond():
            self.responses.append(cam.r(UC_ARM_REG_R1))
            return 0

        extra_services = {
            px.CACHE_CLEAN: cache_clean,
            px.FILE_DELETE: file_delete,
            px.FILE_RENAME: file_rename,
            px.DATA_BUFFER: lambda: DATA_BUF,
            px.DATA_CAPACITY: lambda: DATA_CAP,
            px.DATA_HEADER: lambda: DATA_HDR,
            px.SEND_DATA: send_data,
            px.RESPOND: respond,
        }
        for addr, fn in extra_services.items():
            cam.services[addr] = fn
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)

        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        self.assertIn('WL.PATCH S=01 ', files['A:\\Z30\\WL.LOG'].decode())
        return cam, files

    def _call_thumb(self, cam, addr, r0=0, r1=0):
        cam.uc.reg_write(UC_ARM_REG_R0, r0)
        cam.uc.reg_write(UC_ARM_REG_R1, r1)
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
        cam.uc.emu_start(addr | 1, RET_STOP, count=5_000_000)
        return cam.uc.reg_read(UC_ARM_REG_R0)

    def _lookup(self, cam, opcode):
        # Execute patched LOOKUP via its writable DRAM alias (since Unicorn does not remap 0x10000000 -> 0xCC400000)
        alias_lookup = px.LOOKUP + cl.ALIAS
        rec_addr = self._call_thumb(cam, alias_lookup, r0=opcode)
        return struct.unpack('<7I', cam.uc.mem_read(rec_addr, 28))

    def _make_req(self, cam, opcode, params):
        blob = struct.pack('<IHH I', 12 + 4 * len(params), 1, opcode, 1)
        blob += b''.join(struct.pack('<I', p & 0xFFFFFFFF) for p in params)
        cam.uc.mem_write(REQ_BUF, blob)
        return REQ_BUF

    def test_push_commit_and_pull(self):
        cam, files = self._boot_camera({'A:\\Z30\\WL.LOG': b'HELLO_WORLD_LOG_DATA_1234567890'})

        # 1. Lookup all 5 opcodes
        rec_begin = self._lookup(cam, px.OP_BEGIN)
        rec_chunk = self._lookup(cam, px.OP_CHUNK)
        rec_commit = self._lookup(cam, px.OP_COMMIT)
        rec_abort = self._lookup(cam, px.OP_ABORT)
        rec_read = self._lookup(cam, px.OP_READ)
        self.assertEqual((rec_begin[0], rec_begin[1]), (px.OP_BEGIN, 1))
        self.assertEqual((rec_chunk[0], rec_chunk[1], rec_chunk[3]), (px.OP_CHUNK, 0, px.DATA_OUT_GETTER))

        # 2. Push new WL.PATCH in 2 chunks
        payload = bytes(range(256)) * 20  # 5120 bytes
        crc = binascii.crc32(payload) & 0xFFFFFFFF
        self._call_thumb(cam, rec_begin[4], r1=self._make_req(cam, px.OP_BEGIN, [0, len(payload), crc]))
        self.assertEqual(self.responses[-1], px.OK)

        for off, part in ((0, payload[:2048]), (2048, payload[2048:])):
            req = self._make_req(cam, px.OP_CHUNK, [off])
            # pre_cb must return 1 to accept Data-Out phase
            self.assertEqual(self._call_thumb(cam, rec_chunk[4], r1=req), 1)
            # Simulate stock PTP framework receiving Data-Out into DATA_BUF & DATA_HDR
            cam.uc.mem_write(DATA_HDR, struct.pack('<I', 12 + len(part)))
            cam.uc.mem_write(DATA_BUF, part)
            self._call_thumb(cam, rec_chunk[5], r1=req)
            self.assertEqual(self.responses[-1], px.OK)

        # Commit
        self._call_thumb(cam, rec_commit[4], r1=self._make_req(cam, px.OP_COMMIT, []))
        self.assertEqual(self.responses[-1], px.OK)
        self.assertEqual(files['A:\\Z30\\WL.PATCH'], payload)
        self.assertNotIn('A:\\Z30\\WL-XFER.TMP', files)

        # 3. Pull WL.LOG (file_id=0) in 2 chunks with offset
        self.sent_data.clear()
        self._call_thumb(cam, rec_read[4], r1=self._make_req(cam, px.OP_READ, [0, 0, 10]))
        self.assertEqual(self.responses[-1], px.OK)
        self._call_thumb(cam, rec_read[4], r1=self._make_req(cam, px.OP_READ, [0, 10, 4096]))   # the rest (the loader rewrote WL.LOG)
        self.assertEqual(self.responses[-1], px.OK)
        self.assertEqual(b''.join(self.sent_data), files['A:\\Z30\\WL.LOG'])

    def test_bad_crc_rejected_and_target_untouched(self):
        cam, files = self._boot_camera()
        orig = files['A:\\Z30\\WL.PATCH']
        rec_begin = self._lookup(cam, px.OP_BEGIN)
        rec_chunk = self._lookup(cam, px.OP_CHUNK)
        rec_commit = self._lookup(cam, px.OP_COMMIT)

        bad_data = b'CORRUPTED_DATA'
        self._call_thumb(cam, rec_begin[4], r1=self._make_req(cam, px.OP_BEGIN, [0, len(bad_data), 0xDEADBEEF]))
        self.assertEqual(self.responses[-1], px.OK)
        req = self._make_req(cam, px.OP_CHUNK, [0])
        self.assertEqual(self._call_thumb(cam, rec_chunk[4], r1=req), 1)
        cam.uc.mem_write(DATA_HDR, struct.pack('<I', 12 + len(bad_data)))
        cam.uc.mem_write(DATA_BUF, bad_data)
        self._call_thumb(cam, rec_chunk[5], r1=req)
        self.assertEqual(self.responses[-1], px.OK)

        # Commit must fail with GENERAL_ERROR, delete temp file, and leave WL.PATCH intact
        self._call_thumb(cam, rec_commit[4], r1=self._make_req(cam, px.OP_COMMIT, []))
        self.assertEqual(self.responses[-1], px.GENERAL_ERROR)
        self.assertEqual(files['A:\\Z30\\WL.PATCH'], orig)
        self.assertNotIn('A:\\Z30\\WL-XFER.TMP', files)

    def test_remote_mode(self):
        cam, _ = self._boot_camera(remote_lv=True)
        calls = []
        for addr in (px.REMOTE_SET, px.REMOTE_ENTER):
            cam.services[addr] = lambda addr=addr: calls.append((addr, cam.r(UC_ARM_REG_R0))) or 0
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)
        rec = self._lookup(cam, px.OP_REMOTE)
        self.assertEqual((rec[0], rec[1]), (px.OP_REMOTE, 1))
        for mode, call in ((1, (px.REMOTE_SET, 1)), (0, (px.REMOTE_SET, 0)), (2, (px.REMOTE_ENTER, None))):
            calls.clear()
            self.assertEqual(self._call_thumb(cam, rec[4], r1=self._make_req(cam, px.OP_REMOTE, [mode])), 0)
            self.assertEqual(self.responses[-1], px.OK)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], call[0])
            if call[1] is not None:
                self.assertEqual(calls[0][1], call[1])
        calls.clear()
        for params in ([3], []):
            self._call_thumb(cam, rec[4], r1=self._make_req(cam, px.OP_REMOTE, params))
            self.assertEqual(self.responses[-1], px.INVALID_PARAMETER)
        self.assertEqual(calls, [])
        # other opcodes still reach their records; without the option 0x9FF8 is not served
        self.assertEqual(self._lookup(cam, px.OP_READ)[0], px.OP_READ)
        record = struct.pack('<2I', px.OP_REMOTE, 1)
        self.assertIn(record, px.build_standalone_patch(self.eg, self.resident, remote_lv=True).tail)
        self.assertNotIn(record, px.build_standalone_patch(self.eg, self.resident).tail)


if __name__ == '__main__':
    unittest.main()
