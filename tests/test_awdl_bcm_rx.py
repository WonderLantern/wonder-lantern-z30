# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise the standalone Thumb receiver with a simulated ARM926 and synthetic driver events."""

import shutil
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tests')]
import build_airdrop
import test_awdl_frame as frame

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

CODE, PACKET_END, SP, RETURN = 0xC1224000, 0x30000, 0x40000, 0x50000
BOX = CODE + 2048
STATS, SLOTS, SLOT_SIZE, BOX_SIZE = BOX + 64, BOX + 128, 1152, 9408
TX = BOX + 9344
ADDR, ANNOUNCE, COMPLETE = 0xC10BFAC6, 0xC10C06AA, 0xC10C1630
SELF = bytes.fromhex('025a33300101')
MODE, START, MASK, CHAN, CLEAN, STOCK = 0xC12007F0, 0xC107149C, 0xC10BFB40, 0xC10C044A, 0xC10A1430, 0xC10B58E6
CH6, CH149 = 0x1006, 0xD095
MASK_BEFORE = bytes((i * 37 + 3) & 255 for i in range(28))
MPC = 0xC10BFD54
MASK_AFTER = bytes(x | {7: 24, 9: 8}.get(i, 0) for i, x in enumerate(MASK_BEFORE))
SETUP = struct.Struct('<IIiiiIIIIiii')
START_ARGS = (1, 0x20000, 3, 4)


def event(body=None, kind=75, status=0, mac=frame.REMOTE, declared=None):
    """Synthetic Broadcom event header, 16-byte rxmgmt metadata, vendor action body."""
    if body is None:
        body = frame.peer_action(mac)[24:]
    payload = struct.pack('<4I', CH149, 0, 0, 0) + body
    header = bytearray(72)
    header[12:16] = bytes.fromhex('886c8001')
    struct.pack_into('!H', header, 16, 56 + len(payload))
    header[19:24] = bytes.fromhex('0010180001')
    struct.pack_into('!H', header, 24, 2)
    struct.pack_into('!II', header, 28, kind, status)
    struct.pack_into('!I', header, 44, len(payload) if declared is None else declared)
    header[48:54] = mac
    return bytes(header) + payload


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs Unicorn and ARM GCC')
class BCMReceiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, start, receive = build_airdrop.compile_rx()
        cls.start = CODE + start
        cls.receive = CODE + receive

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.ctl_set_cpu_model(reg.UC_CPU_ARM_926)
        self.u.mem_map(CODE, 0x3000)
        self.u.mem_write(CODE, self.code)
        self.u.mem_map(PACKET_END - 0x1000, 0x1000)
        self.u.mem_map(SP - 0x2000, 0x2000)
        self.u.mem_map(RETURN, 0x1000)
        self.u.mem_map(MODE & ~4095, 4096)
        for addr in (START, MASK, CHAN, CLEAN, STOCK, COMPLETE):
            self.u.mem_map(addr & ~4095, 4096)
            self.u.hook_add(UC_HOOK_CODE, self.driver, begin=addr, end=addr)
        for addr in (ADDR, MPC, ANNOUNCE):
            self.u.hook_add(UC_HOOK_CODE, self.driver, begin=addr, end=addr)
        self.announcements, self.completions = [], []
        self.u.mem_write(BOX + BOX_SIZE, b'\xa5' * 64)
        self.calls, self.cleaned, self.forwarded = [], [], []
        self.mask = MASK_BEFORE
        self.channel = 0x1001
        self.fail = None

    def driver(self, u, address, size, context):
        r0, r1, r2, r3 = (u.reg_read(reg.UC_ARM_REG_R0 + i) for i in range(4))
        value = 0
        if address == START:
            self.calls.append('start')
            self.assertEqual((r0, r1, r2, r3), START_ARGS)
            self.assertEqual(self.cleaned[-1], (BOX, 64, 1, 1))
            u.mem_write(MODE, struct.pack('<I', self.mode))
        elif address == ADDR:
            self.assertEqual((r1, r2), (0, 0))
            u.mem_write(r0, SELF if self.fail != 'bad_mac' else bytes(6))
        elif address == ANNOUNCE:
            self.assertEqual(u.mem_read(r2, 6), bytes.fromhex('002500ff9473'))
            self.assertEqual(u.mem_read(r3, 6), bytes([255]) * 6)
            args = struct.unpack('<5I', u.mem_read(u.reg_read(reg.UC_ARM_REG_SP), 20))
            self.assertEqual(args, (self.channel & 255, 32, 0x574C0001, 0, 0))
            self.announcements.append(bytes(u.mem_read(r0, r1)))
            value = -50
        elif address == COMPLETE:
            self.completions.append(r0)
        elif address == MPC:
            self.assertEqual(r2, 0)
            if self.fail == 'mpc_read':
                value = -1
            elif not r1:
                u.mem_write(r0, struct.pack('<I', self.mpc))
            elif self.fail != 'mpc_ignored':
                self.mpc = struct.unpack('<I', u.mem_read(r0, 4))[0]
        elif address == STOCK:
            self.forwarded.append((r0, r1))
            self.assertEqual(self.cleaned[-1][:3], (STATS, 64, 1))
            value = 0x100  # the event epilogue must explicitly return zero
        elif address == CLEAN:
            self.assertTrue(BOX <= r0 and r0 + r1 <= BOX + BOX_SIZE)
            self.cleaned.append((r0, r1, r2, struct.unpack('<I', u.mem_read(r0, 4))[0]))
        else:
            self.assertIn(r1, (0, 1))
            self.assertEqual(r2, 0)
            key = 'mask' if address == MASK else 'chan'
            key += '_set' if r1 else '_check' if key + '_read' in self.calls else '_read'
            self.calls.append(key)
            if key == self.fail:
                value = -17
            elif address == MASK:
                if r1:
                    if self.fail != 'mask_ignored':
                        self.mask = bytes(u.mem_read(r0, 28))
                else:
                    u.mem_write(r0, self.mask)
            elif r1:
                if self.fail != 'chan_ignored':
                    self.channel = struct.unpack('<H', u.mem_read(r0, 2))[0]
            else:
                u.mem_write(r0, struct.pack('<H', self.channel))
        u.reg_write(reg.UC_ARM_REG_R0, value & 0xFFFFFFFF)
        u.reg_write(reg.UC_ARM_REG_PC, u.reg_read(reg.UC_ARM_REG_LR))

    def invoke(self, address, sp):
        self.u.reg_write(reg.UC_ARM_REG_SP, sp)
        self.u.reg_write(reg.UC_ARM_REG_LR, RETURN | 1)
        self.u.emu_start(address | 1, RETURN, count=100000)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), RETURN)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_SP), SP)
        self.assertEqual(self.u.mem_read(BOX + BOX_SIZE, 64), b'\xa5' * 64)

    def boot(self, requested=CH149, mode=4):
        self.calls.clear()
        self.cleaned.clear()
        self.mask, self.channel, self.mode = MASK_BEFORE, 0x1001, mode
        self.mpc = 1
        self.u.mem_write(MODE, bytes(4))
        self.u.mem_write(BOX, bytes(BOX_SIZE))
        self.u.mem_write(BOX + 28, struct.pack('<I', requested))
        for i, arg in enumerate(START_ARGS):
            self.u.reg_write(reg.UC_ARM_REG_R0 + i, arg)
        self.invoke(self.start, SP)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_R0), 0)
        self.assertEqual(self.cleaned[0][:3], (BOX, BOX_SIZE, 2))
        self.assertEqual(self.cleaned[-1][:3], (BOX, 64, 1))
        return SETUP.unpack(self.u.mem_read(BOX, SETUP.size))

    def deliver(self, packet):
        address = (PACKET_END - len(packet)) & ~3
        self.u.mem_write(address, packet)
        self.u.reg_write(reg.UC_ARM_REG_R4, address)
        saved = (0x1233, 0x1234, 0x1235, 0x1236, 0x1237)
        self.u.mem_write(SP - 24, struct.pack('<6I', *saved, RETURN | 1))
        previous = len(self.forwarded)
        self.invoke(self.receive, SP - 24)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_R0), 0)
        kind = int.from_bytes(packet[28:32], 'big')
        self.assertEqual(self.forwarded[previous:], [] if kind in (59, 60) else [(0x400, address)])
        self.assertEqual(tuple(self.u.reg_read(reg.UC_ARM_REG_R3 + i) for i in range(5)), saved)
        self.assertEqual(self.u.mem_read(address, len(packet)), packet)
        return struct.unpack('<3I', self.u.mem_read(STATS, 12))

    def slot(self, index):
        base = SLOTS + index * SLOT_SIZE
        seq, n = struct.unpack('<II', self.u.mem_read(base, 8))
        self.assertLessEqual(n, 1088)
        return seq, bytes(self.u.mem_read(base + 64, n))

    def test_subscribe_preserves_other_events_and_checks_both_channels(self):
        for target in (CH6, CH149):
            with self.subTest(target=target):
                self.assertEqual(self.boot(target), (5, 4, 0, 0, 0, 1, 0x1001, target, target, 0, 0, 0))
                self.assertEqual(self.mask, MASK_AFTER)
                self.assertEqual(self.channel, target)
                self.assertEqual(struct.unpack('<4I', self.u.mem_read(BOX + 48, 16)), (1, 0, 0, 1))
                self.assertEqual(
                    self.calls, ['start', 'mask_read', 'mask_set', 'mask_check', 'chan_read', 'chan_set', 'chan_check']
                )
                self.assertEqual(self.cleaned[-1][-1], 5)

    def test_one_local_psf_completion_and_bad_source(self):
        self.boot()
        self.assertEqual(len(self.announcements), 1)
        psf = self.announcements[0]
        self.assertEqual(len(psf), 164)
        self.assertEqual(psf[:8], bytes.fromhex('7f0017f208100000'))
        self.assertEqual(psf[19], 149)
        self.assertEqual(psf[40:46], SELF)
        self.assertEqual(psf[124:136], SELF * 2)
        self.assertEqual(struct.unpack('<IIii', self.u.mem_read(TX, 16)), (1, 1, 0, -50))
        packet = event(kind=60, declared=4)[:72] + struct.pack('<I', 0x574C0001)
        self.assertEqual(self.deliver(packet), (0, 0, 0))
        self.assertEqual(self.completions, [0x1000])
        self.assertEqual(struct.unpack('<3I', self.u.mem_read(STATS + 12, 12)), (1, 0, 1))
        self.fail = 'bad_mac'
        self.boot()
        self.assertEqual(len(self.announcements), 1)

    @unittest.skipUnless((ROOT / 'Z_30_0120.bin').exists(), 'optional stock dispatch replay')
    def test_c120_action_dispatch(self):
        """Use the real dispatcher, including its bounds checks and original stack frame."""
        sys.path.insert(0, str(ROOT / 'src'))
        import awdl_compat
        from z30_extensions.container import extract_eg

        self.boot()
        net = awdl_compat._network(extract_eg((ROOT / 'Z_30_0120.bin').read_bytes()), awdl_compat.Z30_LOADER)
        self.u.mem_write(0xC10C1000, bytes(net[0xC1000:0xC2000]))
        self.u.mem_write(0xC10C1D24, struct.pack('<I', 0xD0532D3B))
        self.u.mem_write(0xC10C1D2C, struct.pack('<I', 0x2D4BE050))
        self.u.mem_write(0xC10C1DD0, struct.pack('<II', 0x47184B00, self.receive | 1))
        for kind in (56, 59, 60, 62, 75):
            p = event(kind=kind)
            addr = (PACKET_END - len(p)) & ~3
            self.u.mem_write(addr, p)
            for i, x in enumerate((MODE, addr, len(p))):
                self.u.reg_write(reg.UC_ARM_REG_R0 + i, x)
            self.invoke(0xC10C1BF0, SP)
        self.assertEqual(self.completions, [0x1000])
        self.assertEqual(len(self.forwarded), 1)
        self.assertEqual(struct.unpack('<4I', self.u.mem_read(STATS, 16)), (2, 2, 0, 1))

    def test_legacy_body_and_power_save_errors(self):
        self.boot()
        packet = event(kind=59)
        self.assertEqual(self.deliver(packet), (1, 1, 0))
        body = packet[88:]
        self.assertEqual(self.deliver(event(kind=59, declared=len(body))[:72] + body), (2, 2, 0))
        self.assertEqual(self.slot(0)[1], self.slot(1)[1])
        for self.fail in ('mpc_read', 'mpc_ignored'):
            self.assertEqual(self.boot()[0], 6)
            self.assertNotIn('chan_set', self.calls)

    def test_wrong_mode_and_unsupported_channel(self):
        self.assertEqual(self.boot(mode=3)[:2], (2, 3))
        self.assertEqual(self.calls, ['start'])
        self.assertEqual(self.mask, MASK_BEFORE)
        for target in (0, 0xD024, 0x1111D095):
            self.assertEqual(self.boot(requested=target)[0], 4)
            self.assertNotIn('chan_set', self.calls)
            self.assertEqual(self.channel, 0x1001)

    def test_driver_errors_and_ignored_settings(self):
        for failed, index in (('mask_read', 2), ('mask_set', 3), ('mask_check', 4), ('mask_ignored', None)):
            with self.subTest(failed=failed):
                self.fail = failed
                setup = self.boot()
                self.assertEqual((setup[0], setup[5]), (3, 0))
                self.assertNotIn('chan_read', self.calls)
                if index:
                    self.assertEqual(setup[index], -17)
        for failed, index in (('chan_read', 9), ('chan_set', 10), ('chan_check', 11), ('chan_ignored', None)):
            with self.subTest(failed=failed):
                self.fail = failed
                setup = self.boot()
                self.assertEqual((setup[0], setup[5]), (4, 1))
                if index:
                    self.assertEqual(setup[index], -17)
                if failed == 'chan_read':
                    self.assertNotIn('chan_set', self.calls)

    def test_drop_invalid_events_and_always_run_stock_handler(self):
        self.boot()
        body = frame.peer_action()[24:]
        bad = [
            event(kind=74),
            event(kind=75 << 24),
            event(status=1),
            event(mac=bytes(6)),
            event(mac=bytes.fromhex('01aabbccddee')),
            event(mac=bytes([255]) * 6),
            event(body[:15]),
            event(body=b''),
            event(declared=0xFFFFFFFF),
            event(body + bytes(1065 - len(body))),
        ]
        for i in range(8):
            bad.append(event(body[:i] + bytes([body[i] ^ 0x80]) + body[i + 1 :]))
        for i, packet in enumerate(bad, 1):
            with self.subTest(index=i):
                self.assertEqual(self.deliver(packet), (i, 0, i))
        self.assertEqual(self.u.mem_read(SLOTS, SLOT_SIZE * 8), bytes(SLOT_SIZE * 8))
        self.assertEqual(len(self.forwarded), len(bad))

    def test_ring_publication_order_and_wrap(self):
        self.boot()
        expected = {}
        for i in range(12):
            mac = bytes([2, 0, 0, 0, 0, i + 1])
            body = frame.peer_action(mac, subtype=3 if i % 2 else 0, aw_seq=i)[24:]
            if i == 0:
                body = body.ljust(1064, b'\0')  # largest complete slot, including the new 24-byte MAC header
            raw = b'\xd0\0\0\0' + bytes([255]) * 6 + mac + frame.BSSID + bytes(2) + body
            self.cleaned.clear()
            self.assertEqual(self.deliver(event(body, mac=mac)), (i + 1, i + 1, 0))
            index = i % 8
            base = SLOTS + index * SLOT_SIZE
            self.assertEqual(self.cleaned[0], (base, 64, 1, 2 * i + 1))
            self.assertEqual(self.cleaned[1][:3], (base + 64, len(raw), 1))
            self.assertEqual(self.cleaned[2], (base, 64, 1, 2 * i + 2))
            self.assertEqual(self.cleaned[3], (STATS, 64, 1, i + 1))
            expected[index] = (2 * i + 2, raw)
            self.assertEqual(self.slot(index), expected[index])
        for index, item in expected.items():
            self.assertEqual(self.slot(index), item)
        self.assertEqual(len(self.forwarded), 12)


if __name__ == '__main__':
    unittest.main()
