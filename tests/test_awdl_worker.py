# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cross-compile the B31M poller and run it against synchronous memory-only callbacks."""

import functools
import shutil
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_airdrop import compile_worker

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:
    Uc = None

CODE, BOX, IO, SYNC, RX, TX, STOP = 0x10000, 0x20000, 0x20400, 0x21000, 0x21004, 0x21008, 0x2100C


@functools.lru_cache(maxsize=1)
def build():
    if not Uc or not shutil.which('arm-none-eabi-gcc'):
        raise unittest.SkipTest('needs Unicorn and ARM GCC')
    return compile_worker()


class ARM926Worker:
    def __init__(self, receive, send, program=None):
        code, entry = program or build()
        self.entry = CODE + entry
        self.receive, self.send = receive, send
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.ctl_set_cpu_model(reg.UC_CPU_ARM_926)
        u.mem_map(CODE, 0x20000)
        u.mem_write(CODE, code)
        u.mem_write(IO, struct.pack('<4I', 0, SYNC | 1, RX | 1, TX | 1))
        u.hook_add(UC_HOOK_CODE, self.callback, begin=SYNC, end=TX)

    def callback(self, u, address, size, context):
        buf, n = u.reg_read(reg.UC_ARM_REG_R1), u.reg_read(reg.UC_ARM_REG_R2)
        if address == SYNC:
            self.barriers.append(struct.unpack('<9Ii', u.mem_read(BOX, 40)))
            value = 0
        elif address == TX:
            value = self.send(bytes(u.mem_read(buf, n)))
            if value is None:
                value = 1
        else:
            data = self.receive() or b''
            if isinstance(data, int):
                value = data
            else:
                u.mem_write(buf, bytes(data[:n]))
                value = len(data)
        u.reg_write(reg.UC_ARM_REG_R0, value & 0xFFFFFFFF)
        u.reg_write(reg.UC_ARM_REG_PC, u.reg_read(reg.UC_ARM_REG_LR))

    def poll(self, box):
        if len(box) != 640:
            raise ValueError('Expected a 640-byte mailbox')
        self.barriers = []
        u = self.u
        u.mem_write(BOX, bytes(box))
        for register, value in (
            (reg.UC_ARM_REG_R0, BOX),
            (reg.UC_ARM_REG_R1, IO),
            (reg.UC_ARM_REG_LR, STOP | 1),
            (reg.UC_ARM_REG_SP, 0x30000),
        ):
            u.reg_write(register, value)
        u.emu_start(self.entry | 1, STOP, count=50000)
        if u.reg_read(reg.UC_ARM_REG_PC) != STOP:
            raise RuntimeError('worker failed to return')
        self.result = u.reg_read(reg.UC_ARM_REG_R0)
        return bytes(u.mem_read(BOX, 640))


def box(cmd=1, data=b'', seq=1, done=0, state=1, abi=65536):
    raw = struct.pack('<8I', 0x4D313342, abi, state, 0xFFFFFFFF, cmd, len(data), seq, done)
    return raw.ljust(128, b'\0') + data.ljust(512, b'\0')


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.rx, self.tx = [], []
        self.w = ARM926Worker(self.rx.pop, self.tx.append)

    def test_publication(self):
        self.rx.append(bytes(range(250)) * 2)
        reply = self.w.poll(box(done=0xFFFFFFFF))
        self.assertEqual(reply[128:628], bytes(range(250)) * 2)
        self.assertEqual(struct.unpack_from('<IIi', reply, 28), (1, 500, 0))
        self.assertEqual([h[2] for h in self.w.barriers], [2, 2, 2, 1])
        self.assertEqual([h[7] for h in self.w.barriers], [0xFFFFFFFF, 0xFFFFFFFF, 1, 1])
        self.assertEqual(self.w.poll(reply)[12:16], b'\x01\0\0\0')
        self.assertEqual(self.w.result, 0)

    def test_fail_closed(self):
        for data in (box(state=2), box(abi=0x30000), box(state=0)):
            self.assertEqual(self.w.poll(data), data)
        for data in (box(3), box(seq=3), box(1, b'x'), box(2, bytes(505)), box(2, bytes(100))):
            self.assertEqual(struct.unpack_from('<Ii', self.w.poll(data), 32), (0, -1))
        for value in (-1, bytes(505)):
            self.rx.append(value)
            self.assertEqual(struct.unpack_from('<Ii', self.w.poll(box()), 32), (0, -1))
        self.assertFalse(self.tx)

    def test_ownership_lost_mid_read(self):
        def change_owner():
            self.w.u.mem_write(BOX + 24, struct.pack('<I', 9))
            return b'unpublished'

        self.w.receive = change_owner
        reply = self.w.poll(box())
        self.assertEqual(self.w.result, 0xFFFFFFFF)
        self.assertEqual(struct.unpack_from('<II', reply, 24), (9, 0))
        self.assertEqual(reply[128:], bytes(512))
        self.assertEqual(len(self.w.barriers), 1)

    def test_follower_action_profiles(self):
        header = bytes.fromhex('d0000000 ffffffffffff 025a33300101 002500ff9473 3012 7f0017f20810')
        fields = [(4, 73), (5, 21), (6, 9), (7, 8), (12, 15), (16, 7), (18, 41), (20, 12), (21, 2), (24, 40)]
        for subtype in (0, 3):
            for direct in (False, True):
                raw = bytearray(header + bytes([subtype]) + bytes(9))
                for kind, length in fields:
                    if (kind == 16 and not subtype) or (kind == 20 and not direct):
                        continue
                    raw += struct.pack('<BH', kind, length) + bytes(length)
                raw[43] = 149
                self.assertEqual(struct.unpack_from('<Ii', self.w.poll(box(2, raw)), 32), (len(raw), 1))
                for offset in (4, 10, 24, 30, 40, 41, 42, 43):
                    broken = raw.copy()
                    broken[offset] ^= 64
                    self.assertEqual(struct.unpack_from('<Ii', self.w.poll(box(2, broken)), 32), (0, -1))
        self.assertEqual(len(self.tx), 4)

    def test_tx(self):
        raw = bytes.fromhex(
            '88000000 aabbccddee02 025a33300101 002500ff9473 30120000 aaaa030017f20800 0304 6745 0000 86dd'
            '60000000 00140640 fe80000000000000005a33fffe300101 fe80000000000000a8bbccfffeddee02'
            'c123abcd 00000000 00000000 5010 0100 00000000'
        )
        self.assertEqual(struct.unpack_from('<Ii', self.w.poll(box(2, raw)), 32), (102, 1))
        for i in (0, 1, 10, 16, 24, 26, 40, 42, 47, 48, 50, 66, 82):
            broken = bytearray(raw)
            broken[i] ^= 128
            self.assertEqual(struct.unpack_from('<Ii', self.w.poll(box(2, broken)), 32), (0, -1))
        self.assertEqual(self.tx, [raw])
        self.w.send = lambda data: False
        self.assertEqual(struct.unpack_from('<Ii', self.w.poll(box(2, raw)), 32), (0, -1))
