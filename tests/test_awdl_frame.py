# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run AWDL framing on ARM in memory. No network or firmware access."""

import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn import arm_const as reg
except ImportError:
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'modules' / 'tcp_test'
CODE, STOP, STACK, MEM, TOP = 0x10000, 0x20000, 0x30000, 0x40000, 0x50000
SRC, DST, OUT, PEER = MEM, MEM + 6, MEM + 32, MEM + 2048
LOCAL = bytes.fromhex('025a46430101')
REMOTE = bytes.fromhex('aabbccddee02')
BSSID = bytes.fromhex('002500ff9473')
IP = bytes.fromhex('6000000000083a40') + bytes(40)
# D36 report STAGE_D16_AWDL_HT_ADDBA_RESEARCH §1.3, extended to include the declared payload.
QOS = bytes.fromhex('88000000 aabbccddee02 025a46430101 002500ff9473 30120000 aaaa030017f20800 0304 6745 0000 86dd')


def tlv(kind, value):
    return struct.pack('<BH', kind, len(value)) + value


HEADER = bytes.fromhex('d0000000 ffffffffffff') + REMOTE + BSSID + bytes.fromhex('1000 7f0017f20810')
LEGACY = bytes.fromhex('0f010003ffff') + bytes([0x1D, 151] * 6 + [0x1D, 38] * 2) * 2
SYNC = (
    struct.pack('<BHBB6H', 149, 28, 0, 0, 16, 110, 0x1800, 16, 16, 0)
    + bytes([3] * 4)
    + REMOTE
    + struct.pack('<BBHH', 4, 0, 65534, 0)
)
MIF = HEADER + struct.pack('<BBII', 3, 0, 0xFFFFF000, 0xFFFFF000)
SCHEDULE = tlv(4, SYNC + LEGACY + bytes(2))
ELECTION = tlv(24, REMOTE * 2 + struct.pack('<7I', 70000, 0, 120, 120, 0, 0, 70000))
VERSION = tlv(21, bytes([0x34, 2]))


def peer_action(mac=REMOTE, subtype=3, aw_seq=0, down_tu=64, timestamp=0):
    """Synthetic direct master on channel 149 for every slot. Subtype 0 is PSF, 3 is MIF."""
    header = HEADER[:10] + mac + HEADER[16:] + struct.pack('<BBII', subtype, 0, timestamp, timestamp)
    schedule = bytes.fromhex('0f030003ffff') + bytes([149, 0x80]) * 16
    sync = bytearray(SYNC)
    struct.pack_into('<H', sync, 1, down_tu)
    sync[21:27] = mac
    struct.pack_into('<HH', sync, 29, aw_seq, aw_seq)
    struct.pack_into('<H', sync, 15, max(0, down_tu - 48))
    return (
        header
        + tlv(4, sync + schedule + bytes(2))
        + tlv(5, bytes(5) + mac + struct.pack('<IIH', 120, 120, 0))
        + tlv(6, bytes(9))
        + tlv(7, bytes.fromhex('0000ce111bff0000'))
        + tlv(12, bytes.fromhex('248f434e000400') + mac + bytes(2))
        + (tlv(16, b'\x03\x05phone\xc0\x0c') if subtype == 3 else b'')
        + tlv(18, schedule + bytes(3))
        + tlv(20, mac)
        + VERSION
        + ELECTION.replace(REMOTE, mac)
    )


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs unicorn and ARM GCC')
class AwdlFrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            flags = (
                '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding '
                '-fno-builtin -fPIE -fno-jump-tables -nostdlib -static -Wl,-Ttext=0 -Wl,-e,awdl_frame_encode'
            ).split()
            subprocess.run(
                ['arm-none-eabi-gcc', *flags, str(SOURCE / 'awdl_frame.c'), '-o', 'a.elf'], cwd=tmp, check=True
            )
            subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', 'a.elf', 'a.bin'], cwd=tmp, check=True)
            cls.code = (Path(tmp) / 'a.bin').read_bytes()
            names = subprocess.check_output(['arm-none-eabi-nm', 'a.elf'], cwd=tmp, text=True)
            cls.fn = {p[2]: CODE + int(p[0], 16) for p in map(str.split, names.splitlines()) if len(p) == 3}

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in CODE, STOP, STACK, MEM:
            self.u.mem_map(base, 0x10000)
        self.u.mem_write(CODE, self.code)
        self.u.mem_write(SRC, LOCAL + REMOTE)

    def call(self, name, *args):
        for r, x in zip((reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3), args):
            self.u.reg_write(r, x)
        sp = STACK + 0xFFF0
        self.u.reg_write(reg.UC_ARM_REG_SP, sp)
        self.u.mem_write(sp, struct.pack(f'<{max(0, len(args) - 4)}I', *args[4:]))
        self.u.reg_write(reg.UC_ARM_REG_LR, STOP | 1)
        self.u.emu_start(self.fn[name] | 1, STOP, count=100000)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), STOP)
        return self.u.reg_read(reg.UC_ARM_REG_R0)

    def decode(self, data, action=False):
        # Leave the following page unmapped to catch even a one-byte overread.
        self.u.mem_write(TOP - len(data), data)
        name = 'awdl_action_decode' if action else 'awdl_frame_decode'
        return self.call(name, PEER if action else OUT, TOP - len(data), len(data))

    def test_qos_and_plain_data(self):
        for header in (QOS, b'\x08' + QOS[1:24] + QOS[26:], b'\x88\x88' + QOS[2:26] + bytes(4) + QOS[26:]):
            self.assertEqual(self.decode(header + IP), 1)
            self.assertEqual(self.u.mem_read(OUT, 20), LOCAL + REMOTE + struct.pack('<II', TOP - len(IP), len(IP)))
        for n in range(len(QOS + IP)):
            self.assertEqual(self.decode((QOS + IP)[:n]), 0)
        for off in (0, 1, 10, 16, 22, 26, 31, 34, 38, 40, 42, 47):
            bad = bytearray(QOS + IP)
            bad[off] ^= 0x10 if off == 42 else 1
            self.assertEqual(self.decode(bytes(bad)), 0, off)
        self.assertEqual(self.decode(QOS[:24] + b'\x80' + QOS[25:] + IP), 0)

    def test_encode_data(self):
        self.u.mem_write(TOP - len(IP), IP)
        total = len(QOS) + len(IP)
        for cap in (0, total - 1, total):
            args = (OUT, cap, SRC, DST, 0x4567, TOP - len(IP), len(IP))
            self.u.mem_write(OUT, b'\xee' * (total + 1))
            n = self.call('awdl_frame_encode', *args)
            self.assertEqual(n, total if cap == total else 0)
            self.assertEqual(self.u.mem_read(OUT + n, total + 1 - n), b'\xee' * (total + 1 - n))
        self.assertEqual(self.u.mem_read(OUT, total), QOS[:22] + b'\x70\x56' + QOS[24:] + IP)
        self.assertEqual(self.call('awdl_frame_encode', *args[:-1], 0xFFFFFFFF), 0)

    def test_decode_schedule(self):
        for subtype in (0, 3):
            self.assertEqual(self.decode(peer_action(LOCAL, subtype), True), 1)
            self.assertEqual(self.u.mem_read(PEER, 12), LOCAL * 2)
            self.assertEqual(self.u.mem_read(PEER + 48, 16), bytes([149] * 16))
            frame = MIF[:30] + bytes([subtype]) + MIF[31:] + SCHEDULE + tlv(99, b'test') + VERSION + ELECTION
            self.assertEqual(self.decode(frame + bytes(2), True), 1)
            fields = struct.unpack('<6s6s8B4H5I16s16s', self.u.mem_read(PEER, 80))
            self.assertEqual(fields[:14], (REMOTE, REMOTE, subtype, 0x34, 2, 149, 0, 4, 1, 16, 28, 16, 65534, 0))
            self.assertEqual(fields[14:19], (0xFFFFF000, 0xFFFFF000, 70000, 120, 0))
            self.assertEqual(fields[19:], (LEGACY[7::2], LEGACY[6::2]))
        simple = bytes.fromhex('0f000003ffff') + bytes(range(16))
        self.assertEqual(self.decode(MIF + tlv(18, simple) + SCHEDULE, True), 1)
        self.assertEqual(self.u.mem_read(PEER + 48, 16), bytes(range(16)))

    def test_invalid_actions_preserve_last_peer(self):
        self.assertEqual(self.decode(MIF + SCHEDULE, True), 1)
        before = self.u.mem_read(PEER, 80)
        for n in range(len(MIF + SCHEDULE)):
            self.assertEqual(self.decode((MIF + SCHEDULE)[:n], True), 0)
        for suffix in (SCHEDULE, b'\x01', b'\x15\xff\xff', tlv(18, LEGACY[:-1]), tlv(24, bytes(39))):
            self.assertEqual(self.decode(MIF + SCHEDULE + suffix, True), 0)
        for off in (0, 16, 24, 27, 28, 29, 30, 44, 48, 70, 76, 77):
            bad = bytearray(MIF + SCHEDULE)
            bad[off] = 255 if off in (44, 76, 77) else 0
            if off in (16, 30):
                bad[off] = 1
            self.assertEqual(self.decode(bytes(bad), True), 0, off)
        self.assertEqual(self.u.mem_read(PEER, 80), before)

    def test_follow_peer_over_sequence_and_timestamp_wrap(self):
        for fn, kind, size in (('awdl_action_encode', 3, 298), ('awdl_psf_encode', 0, 288)):
            self.assertEqual(self.decode(MIF + SCHEDULE + VERSION + ELECTION, True), 1)
            self.u.mem_write(OUT, b'\xee' * (size + 1))
            args = SRC, 0x123, PEER, 28 * 1024
            self.assertEqual(self.call(fn, OUT, size - 1, *args), 0)
            self.assertEqual(self.call(fn, OUT, size, *args[:-1], 2000000), 0)
            self.assertEqual(self.u.mem_read(OUT, size + 1), b'\xee' * (size + 1))
            self.assertEqual(self.call(fn, OUT, size, *args), size)
            result = bytes(self.u.mem_read(OUT, size))
            self.assertEqual(self.u.mem_read(OUT + size, 1), b'\xee')
            self.assertEqual(result[:22], HEADER[:10] + LOCAL + BSSID)
            self.assertEqual(struct.unpack_from('<BBII', result, 30), (kind, 0, 24576, 24576))
            self.assertEqual(result[43:46], bytes([149, 64, 0]))
            self.assertEqual(result[72:76], bytes(4))
            self.assertEqual(result[82:114], b'\x95\x80' * 16)
            self.assertEqual(result[152:163], bytes.fromhex('0708000000ce111bff0000'))
            self.assertEqual(result[163:181], bytes.fromhex('0c0f00248f434e000400') + LOCAL + bytes(2))
            self.assertEqual(b'z30\xc0\x0c' in result, kind == 3)
            self.assertEqual(result[-40:-28], REMOTE * 2)
            self.assertEqual(struct.unpack_from('<III', result, size - 28), (70000, 1, 120))
            self.assertEqual(self.decode(result, True), 1)
            self.assertEqual(self.u.mem_read(PEER + 48, 16), bytes([149] * 16))


if __name__ == '__main__':
    unittest.main()
