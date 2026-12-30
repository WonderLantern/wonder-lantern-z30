# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise the compiled sharing menu and command stubs up to the C entry point."""

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_tcp_test as trial


class QuickShareMenuTests(trial.TcpFixture):
    requires_compiler = False  # The Thumb stubs below also run on CI without ARM GCC.
    variant = 'quickshare'

    @classmethod
    def module(cls):
        # Only intercept the payload. The menu and all stubs run as built.
        def link(address):
            return b'\x70\x47' * 2  # Thumb bx lr

        link.awdl = cls.variant == 'awdl'
        return link(0) if cls.variant == 'quickshare' else link

    def test_last_row_and_dispatch(self):
        fx = self.camera({})
        u, calls = fx.u, []
        native = self.variant == 'awdl'
        sharing = self.variant != 'quickshare'
        self.assertEqual('start_awdl_scan' in self.trial['functions'], native)
        self.assertEqual(len(self.control['controls']), 8 if sharing else 7)

        def capture_text(uc, address, _size, _context):
            ptr = uc.reg_read(trial.UC_ARM_REG_R0)
            if address == self.fn['text']:
                (ptr,) = struct.unpack('<I', uc.mem_read(ptr, 4))
            fx.slots[uc.reg_read(trial.UC_ARM_REG_R1)] = bytes(uc.mem_read(ptr, 32)).split(b'\0')[0].decode()
            fx.ret(0)

        def capture_command(*_):
            self.assertEqual(u.reg_read(trial.UC_ARM_REG_R1), self.state)
            calls.append(u.reg_read(trial.UC_ARM_REG_R0))
            fx.ret(0)

        for address, callback in (
            (self.fn['text'], capture_text),
            (self.fn['text_ascii'], capture_text),
            (int(self.trial['payload'], 16), capture_command),
            (0x1045F732, lambda *_: fx.ret(0)),
            (0x1045D54C, lambda *_: fx.ret(0)),
            (0x10453FAC, lambda *_: fx.ret(0)),
        ):
            u.hook_add(trial.UC_HOOK_CODE, callback, begin=address, end=address)

        page = fx.call(self.fn['ensure']) + self.control['page_offset']
        fx.call(self.fn['tcptst_open'])
        self.assertFalse(calls)
        slots = self.control['text_slots']
        labels = [fx.slots[s] for s in slots['labels']]
        last = {'quickshare': 'Rename stock advert', 'lan': 'Rename advert', 'awdl': 'Find AirDrop'}
        self.assertEqual(labels[-1], last[self.variant])
        self.assertEqual(fx.slots[slots['marks'][-2]], 'AirDrop wake' if native else '')
        self.assertEqual(labels.count('Find AirDrop'), int(native))
        for row in (1, 2, labels.index('Result'), len(labels) - 2, len(labels) - 1):
            u.mem_write(page + 22, struct.pack('<2H', row, 0))
            fx.call(self.fn['tcptst_action'], (page,))
        self.assertEqual(calls, [7, 11, 5, 13 if native else 6] if sharing else [7, 5, 6])


class LanMenuTests(QuickShareMenuTests):
    variant = 'lan'


class AwdlMenuTests(QuickShareMenuTests):
    variant = 'awdl'
