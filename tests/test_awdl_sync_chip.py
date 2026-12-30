# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the Cortex-R4 AWDL counters and classifier on synthetic input in Unicorn.

Unicorn 2.1.4 exposes Cortex-R5 as its ARMv7-R CPU model. The tested instructions
are assembled for Cortex-R4. The simulated radio supplies the FCS status bit.
"""

import shutil
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tests')]
import build_airdrop
import test_awdl_frame as frame

try:
    from unicorn import (
        UC_ARCH_ARM,
        UC_HOOK_MEM_INVALID,
        UC_HOOK_MEM_READ,
        UC_HOOK_MEM_WRITE,
        UC_MODE_THUMB,
        Uc,
        UcError,
    )
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

PROGRAM, ENTRY, COUNTS = 0x1ED1EC, 0x1AEF26, 0x206A80
CLASSIFIER = 0x1A3770
RX_DONE, STOCK, RETURN = 0x1AEF5A, 0x203B8, 0x710000
STATUS, PHY, RESULT, SP = 0x700000, 0x700400, 0x701200, 0x702000
PREFIX = bytes.fromhex('900100000000')
MIN_SYNC = frame.tlv(4, frame.SYNC[:31])
MIN_BODY = MIN_SYNC + frame.VERSION


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs Unicorn and ARM GCC')
class SyncCounterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program, cls.entry, cls.classifier = build_airdrop.compile_sync_chip()

    def setUp(self):
        self.assertTrue(0 < len(self.program) <= 112)
        self.assertEqual(len(self.entry), 16)
        self.assertTrue(0 < len(self.classifier) <= 768)
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.ctl_set_cpu_model(getattr(reg, 'UC_CPU_ARM_CORTEX_R4', reg.UC_CPU_ARM_CORTEX_R5))
        for address in (PROGRAM, ENTRY, CLASSIFIER, COUNTS, STOCK, RETURN):
            self.u.mem_map(address & ~4095, 4096)
        self.u.mem_map(STATUS, 8192)
        self.u.mem_write(PROGRAM, self.program)
        self.u.mem_write(ENTRY, self.entry)
        self.u.mem_write(CLASSIFIER, self.classifier)
        self.u.mem_write(RESULT - 4, b'\xa5' * 72)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.write)
        self.u.hook_add(UC_HOOK_MEM_INVALID, self.invalid_access)
        self.phy_start = self.phy_end = 0
        self.u.hook_add(UC_HOOK_MEM_READ, self.read_phy, begin=PHY - 16, end=RESULT - 8)

    def read_phy(self, u, access, address, size, value, context):
        self.assertTrue(self.phy_start <= address and address + size <= self.phy_end)

    def invalid_access(self, u, access, address, size, value, context):
        self.invalid = f'PC {u.reg_read(reg.UC_ARM_REG_PC):#x} accessed {size} bytes at {address:#x}'
        return False

    def write(self, u, access, address, size, value, context):
        # Source deduplication state stays in the chip. Only a summary can leave it.
        start = self.allowed
        limit = 16 if start == RESULT else 128
        self.assertTrue(
            (start is not None and start <= address and address + size <= start + limit)
            or SP - 128 <= address
            and address + size <= SP
        )

    def run_thumb(self, start, end, allowed, inputs):
        self.allowed = allowed
        for i in range(12):
            self.u.reg_write(reg.UC_ARM_REG_R0 + i, inputs.get(i, 0x51510000 + i))
        self.u.reg_write(reg.UC_ARM_REG_SP, SP)
        self.u.reg_write(reg.UC_ARM_REG_LR, RETURN | 1)
        self.invalid = None
        try:
            self.u.emu_start(start | 1, end, count=20000)
        except UcError as exc:
            self.fail(f'{exc}: {self.invalid}, {self.u.reg_read(reg.UC_ARM_REG_PC):#x}')
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), end)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_SP), SP)
        for i in range(4, 12):
            self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_R0 + i), inputs.get(i, 0x51510000 + i), f'r{i}')
        return self.u.reg_read(reg.UC_ARM_REG_R0)

    def receive(self, mpdu, offset=0, length=None, status=0):
        raw = PREFIX + bytes(mpdu) + struct.pack('<I', zlib.crc32(mpdu) ^ (status & 1))
        n = len(raw) if length is None else length
        # A rejected PHY record must never be dereferenced, even partially.
        ptr = PHY + offset if n >= 50 and not (status & 1) else 0
        self.phy_start, self.phy_end = ptr, ptr + n - 4
        if ptr:
            self.u.mem_write(ptr, raw)
        self.u.mem_write(STATUS + 16, bytes([status]))
        self.run_thumb(ENTRY, RX_DONE, COUNTS, {6: STATUS, 8: ptr, 10: n})
        return struct.unpack('<3I', self.u.mem_read(COUNTS, 12))

    def summary(self, capacity=16, *, sources=0, hits=0):
        self.u.mem_write(RESULT, b'\xa5' * 16)
        result = self.run_thumb(PROGRAM, RETURN, RESULT, {1: 0x6000, 2: RESULT, 3: capacity})
        self.assertEqual(result, 0)
        self.assertEqual(self.u.mem_read(RESULT - 4, 4), b'\xa5' * 4)
        self.assertEqual(self.u.mem_read(RESULT + 12, 4), struct.pack('<BBH', 0x35, sources, hits))
        self.assertEqual(self.u.mem_read(RESULT + 16, 52), b'\xa5' * 52)
        return struct.unpack('<3I', self.u.mem_read(RESULT, 12))

    def test_counts_at_both_phy_alignments_and_fixed_summary(self):
        self.assertEqual(self.summary(), (0, 0, 0))
        for i, offset in enumerate((0, 2)):
            psf = frame.peer_action(subtype=0, timestamp=100 + i)
            mif = frame.peer_action(subtype=3, timestamp=200 + i)
            self.assertEqual(self.receive(psf, offset, status=0xFE), (2 * i + 1, i + 1, i))
            self.assertEqual(self.receive(mif, offset), (2 * i + 2, i + 1, i + 1))
        self.assertEqual(self.summary(sources=1, hits=4), (4, 2, 2))
        self.assertEqual(self.summary(capacity=64, sources=1, hits=4), (4, 2, 2))

    def test_short_records_and_bad_fcs_do_not_count(self):
        mif = frame.peer_action()
        for n in range(50):
            self.assertEqual(self.receive(mif, length=n), (0, 0, 0))
        for status in (1, 3, 0xFF):
            self.assertEqual(self.receive(mif, status=status), (0, 0, 0))
        # 6 PHY bytes, 24-byte MAC header, 16-byte action prefix, 4 FCS bytes.
        self.assertEqual(self.receive(mif[:40], offset=2), (1, 0, 1))
        self.assertEqual(self.summary(), (1, 0, 1))

    def test_only_the_matching_action_prefix_and_subtypes_count(self):
        mif = frame.peer_action()
        nonmatches = [frame.QOS + frame.IP]
        for byte in (0, *range(16, 22), *range(24, 32)):
            bad = bytearray(mif)
            bad[byte] ^= 0x80
            nonmatches.append(bad)
        for subtype in (1, 2, 4, 255):
            nonmatches.append(frame.peer_action(subtype=subtype))
        for i, other in enumerate(nonmatches, 1):
            self.assertEqual(self.receive(other, offset=(i % 2) * 2), (i, 0, 0))
        # Sequence control separates the BSSID and the vendor prefix.
        altered = mif[:22] + b'\xf0\xff' + mif[24:]
        self.assertEqual(self.receive(altered), (len(nonmatches) + 1, 0, 1))
        self.assertEqual(self.summary(sources=1, hits=1), (len(nonmatches) + 1, 0, 1))

    def test_minimum_sync_and_version_in_either_order(self):
        other = frame.tlv(0x7E, b'opaque')
        bodies = [
            MIN_BODY,
            frame.tlv(0x15, b'\x01\x02') + MIN_SYNC,
            frame.tlv(0x7E, b'odd') + frame.SCHEDULE + frame.tlv(0x15, b'\xff\x02'),
            other + MIN_BODY + other,
        ]
        for n, body in enumerate(bodies, 1):
            self.receive(frame.MIF + body, offset=(n % 2) * 2)
            self.assertEqual(self.summary(sources=1, hits=n), (n, 0, n))

    def test_frame_size_limit_excludes_phy_and_fcs(self):
        valid = frame.MIF + MIN_BODY
        for size in (2347, 2346):
            self.receive(valid + frame.tlv(0x7E, bytes(size - len(valid) - 3)))
            self.summary(sources=int(size == 2346), hits=int(size == 2346))

    def test_former_formatter_entry_returns_without_exporting_data(self):
        self.receive(frame.peer_action())
        self.assertEqual(self.run_thumb(CLASSIFIER, RETURN, None, {0: PHY, 1: RESULT}), 0)
        self.assertEqual(self.summary(sources=1, hits=1), (1, 0, 1))

    def test_incomplete_and_duplicate_tlvs_cannot_publish_a_hit(self):
        cases = [
            frame.VERSION,
            frame.tlv(4, frame.SYNC[:30]) + frame.VERSION,
            frame.tlv(4, frame.SYNC[:31] + frame.VERSION),
            MIN_BODY + MIN_SYNC,
            MIN_BODY + frame.VERSION,
            MIN_BODY + b'\x70',
            MIN_BODY + b'\x70\x01',
            MIN_BODY + b'\x70\x01\x00',
            MIN_BODY + b'\x70\xff\xff',
            b'\x04\xff\xff' + MIN_BODY,
        ]
        cases.extend(MIN_BODY[:n] for n in range(len(MIN_BODY)))
        cases.extend(
            MIN_SYNC + frame.tlv(0x15, value)
            for value in (b'', b'\x34', b'\x34\x02\x00', b'\x00\x02', b'\x34\x01', b'\x34\x03')
        )
        for i, body in enumerate(cases):
            with self.subTest(case=i):
                self.u.mem_write(COUNTS, bytes(128))
                self.receive(frame.MIF + body, offset=(i % 2) * 2)
                self.summary()
        self.receive(frame.MIF + MIN_BODY)
        self.summary(sources=1, hits=1)

    def test_source_destination_and_fragment_validation(self):
        valid = frame.MIF + MIN_BODY
        invalid = [valid[:10] + source + valid[16:] for source in (bytes(6), b'\xff' * 6, b'\x01' + frame.REMOTE[1:])]
        # More Fragments, a nonzero fragment number, and each destination octet.
        for index, mask in [(1, 4), (22, 1), *((i, 1) for i in range(4, 10))]:
            changed = bytearray(valid)
            changed[index] ^= mask
            invalid.append(changed)
        for i, packet in enumerate(invalid):
            with self.subTest(case=i):
                self.u.mem_write(COUNTS, bytes(128))
                self.receive(packet)
                self.summary()
        self.receive(valid)
        self.summary(sources=1, hits=1)

    def test_deduplication_is_per_source_and_bounded_to_eight_per_round(self):
        sources = [frame.REMOTE]
        for offset in range(6):
            changed = bytearray(frame.REMOTE)
            changed[offset] ^= 2
            sources.append(bytes(changed))
        sources.extend([frame.LOCAL, b'\x02\x01\x02\x03\x04\x05'])
        for n, source in enumerate(sources, 1):
            with self.subTest(source_index=n):
                self.receive(frame.peer_action(source, subtype=0))
                self.receive(frame.peer_action(source, subtype=3), offset=2)
                self.assertEqual(self.summary(sources=min(8, n), hits=n * 2), (n * 2, n, n))
        self.u.mem_write(COUNTS, bytes(128))
        self.assertEqual(self.summary(), (0, 0, 0))
        self.receive(frame.peer_action())
        self.assertEqual(self.summary(sources=1, hits=1), (1, 0, 1))

    def test_version_hit_count_saturates_independently_of_source_count(self):
        self.u.mem_write(COUNTS + 14, struct.pack('<H', 65534))
        self.receive(frame.peer_action())
        self.assertEqual(self.summary(sources=1, hits=65535), (1, 0, 1))
        self.receive(frame.peer_action(frame.LOCAL, subtype=0))
        self.assertEqual(self.summary(sources=2, hits=65535), (2, 1, 1))

    def test_invalid_summary_requests_leave_the_original_call_intact(self):
        self.receive(frame.peer_action())
        requests = [(0x6001, RESULT, 16), (0x6000, 0, 16)]
        requests.extend((0x6000, RESULT, capacity) for capacity in range(16))
        for command, target, n in requests:
            args = {0: 0x1234, 1: command, 2: target, 3: n}
            self.run_thumb(PROGRAM, STOCK, None, args)
            for i, value in args.items():
                self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_R0 + i), value)
            self.assertEqual(self.u.mem_read(RESULT, 16), b'\xa5' * 16)
        self.assertEqual(self.summary(sources=1, hits=1), (1, 0, 1))


if __name__ == '__main__':
    unittest.main()
