# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the card Thumb code against simulated rangefinder, clock and capture services."""

import hashlib
import json
import sys
import tempfile
import unittest
import struct
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT))
from z30_extensions import card
from z30_extensions.features.photo import mf_rangefinder as mf, mf_trap as trap
from z30_extensions.features.card import ready_banner as rb

try:
    import unicorn as uc
    from unicorn import arm_const as arm
except ImportError:
    uc = None

DIR = ROOT / 'output/mf-trap'
MASK = 0xFFFFFFFF


class Trace:
    def __init__(self, base):
        report = json.loads((DIR / 'mf-trap.json').read_text())
        blob = (DIR / card.PATCH_PATH).read_bytes()
        assert hashlib.sha256(blob).hexdigest() == report['sha256']
        p = card.parse(blob)
        self.base = base
        self.tail = bytearray(card.relocate(p.tail, p.relocs, base - p.link_base))
        self.addr = {}
        delta = base - p.link_base
        tr = report['trap']
        self.path = tr['menu_path']
        self.addr['picker'] = (int(tr['picker'], 16) & ~1) + delta
        for k in ('arm', 'poll', 'submit', 'read', 'sdk', 'callback', 'start3'):
            self.addr[k] = tr[k] + delta
        self.getter = (int(tr['getter'], 16) & ~1) + delta
        self.q = tr['queue'] + delta
        self.api = {k: v + delta for k, v in tr['controller'].items()}
        self.calls = []
        self.edge = None
        self.select_result = 0
        self.pc_status = 2
        self.t = tr['state'] + delta
        self.peers = [x + delta for x in tr['peers']]
        self.peer_ui = {k: v + delta for k, v in tr['peer_ui'].items()}
        self.live_select = tr['live_select'] + delta
        self.peer_off = [x + delta for x in tr['peer_off']]
        self.disabled = []
        self.fail_save = None
        self.busy = [x + delta for x in tr['busy']]
        self.requests = []
        self.after_count = {}
        self.attrs = {0x1900: 0, 0x57B: 1, 0x181A: 3}
        self.capacity = 5
        self.rc = 0
        self.inputs = {
            rb.TARGET: 2,
            rb.UI_SERVICE_PHASE: 1,
            rb.VIEW_KIND: 0,
            rb.MS_CLOCK: 1000,
            trap.MODE: 0,
            trap.DISTANCE: 0,
            rb.OVERLAY_BUSY[0]: 0,
            rb.OVERLAY_BUSY[1]: 0,
        }
        self.inputs.update({0x1234: 0, 0x2000: 0, 0x200C: 1, trap.SLOTS: 0, trap.SLOTS + 4: 0})
        self.inputs.update({trap.CAP + i: 0 for i in (1, 8, 9, 64)})
        self.seq = 0
        self.sample = (0, 0, 0, 0, 3, mf.INVALID)
        self.recheck = None
        self.reads = 0
        self.u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        self.u.mem_map(base, (len(self.tail) + 4095) & ~4095)
        self.u.mem_write(base, bytes(self.tail))
        self.u.mem_map(0x1000, 0x3000)
        self.u.mem_map(0x10000, 0x4000)
        services = (trap.KEYS, trap.ATTR, trap.COUNT, 0x10219876, 0x10199CD6, 0x10061064, 0x101F5204, 0x101993DE)
        for page in {a & ~4095 for a in (*services, *self.inputs) if a >= 0x10000}:
            self.u.mem_map(page, 4096)
        self.u.hook_add(uc.UC_HOOK_CODE, self.intercept)

    def write(self, a, v):
        self.u.mem_write(a, struct.pack('<I', v & MASK))

    def read(self, a):
        return int.from_bytes(self.u.mem_read(a, 4), 'little')

    def intercept(self, cpu, f, size, data):
        r, r1, r2, r3 = (
            cpu.reg_read(n) for n in (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2, arm.UC_ARM_REG_R3)
        )
        result = 0
        if f == self.addr['read']:
            self.reads += 1
            sample = self.sample
            if self.reads == 2 and self.recheck:
                self.recheck(self)
                sample = self.sample
            cpu.mem_write(r, struct.pack('<6I', *sample))
            result = sample[-1]
        elif f == self.getter:
            result = 0x3000
        elif f == 0x10219876:
            self.write(r, 42)
        elif f == 0x10199CD6:
            assert r == self.t + 32
        elif f == trap.KEYS:
            result = 0x1230
        elif f == trap.ATTR:
            result = self.attrs.get(r, 0)
        elif f in self.peer_off:
            self.disabled.append(f)
            result = int(f != self.fail_save)
        elif f in self.peers:
            result = 0x2000
        elif f in self.busy or f in (0x10061064, 0x101F5204):
            result = 0
        elif f == 0x101993DE:
            result = 1
        elif f == trap.COUNT:
            result = min(self.capacity, self.read(r + 16))
            self.attrs.update(self.after_count)
        elif f == self.api['pc_status']:
            assert r == self.q
            result = self.pc_status
        elif f == self.api['pc_select']:
            assert r == self.q and r1 == 3 and r2 == r + 16392 and r3 & 1
            self.calls.append('select')
            result = self.select_result
            if not result:
                self.write(r + trap.LIMIT, 3)
        elif f == self.api['pc_edge']:
            assert r == self.q and r1 == self.read(r + 8) and r3 == 1
            assert self.read(r + trap.LIMIT) == 2 and self.edge is None
            self.calls.append('edge')
            self.edge = r2
        elif f == self.api['pc_enable']:
            assert r == self.q and r1 == 0
            self.calls.append('disable')
        elif f == self.addr['sdk'] & ~1:
            assert self.read(self.t) == 0 and r1 == self.addr['callback']
            result = self.rc
            self.requests.append([self.read(r + j) for j in range(0, 20, 4)])
        else:
            return
        assert cpu.reg_read(arm.UC_ARM_REG_SP) % 8 == 0
        cpu.reg_write(arm.UC_ARM_REG_R0, result)
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    def run(self, fn, arg=0):
        self.reads = 0
        for a, v in self.inputs.items():
            if a in (trap.CAP + 1, trap.CAP + 8, trap.CAP + 9, trap.CAP + 64, rb.VIEW_KIND, rb.UI_SERVICE_PHASE):
                self.u.mem_write(a, bytes([v]))
            else:
                self.write(a, v)
        self.u.reg_write(arm.UC_ARM_REG_R0, arg)
        self.u.reg_write(arm.UC_ARM_REG_R1, 0)
        self.u.reg_write(arm.UC_ARM_REG_SP, 0x14000)
        self.u.reg_write(arm.UC_ARM_REG_LR, 0x10001)
        self.u.emu_start(self.addr[fn] | 1, 0x10000, count=3000)
        assert self.u.reg_read(arm.UC_ARM_REG_PC) == 0x10000
        assert self.u.reg_read(arm.UC_ARM_REG_SP) == 0x14000
        return self.u.reg_read(arm.UC_ARM_REG_R0)

    def frame(self, status, dt=41, xy=0x20003, grade=0, seq=None, lag=0):
        self.inputs[rb.MS_CLOCK] += dt
        self.seq = self.seq + 1 if seq is None else seq
        self.sample = (self.seq, self.inputs[rb.MS_CLOCK] - lag, xy, 0, grade, status)


@unittest.skipUnless(uc and (ROOT / 'Z_30_0120.bin').exists(), 'needs stock firmware and Unicorn')
class Trap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.build_mf_trap import build_card

        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        directory = patch.object(sys.modules[__name__], 'DIR', Path(tmp.name))
        directory.start()
        cls.addClassCleanup(directory.stop)
        build_card(DIR)

    def test_three_way_menu_handoff(self):
        try:
            from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
            from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
        except ImportError:
            self.skipTest('needs Unicorn')
        t = Trace(card.LINK_BASE)
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(t.base, (len(t.tail) + 4095) & ~4095)
        u.mem_write(t.base, bytes(t.tail))
        u.mem_map(0x10000, 0x4000)
        u.mem_map(rb.MS_CLOCK & ~4095, 4096)

        def write(a, v):
            u.mem_write(a, v.to_bytes(4, 'little'))

        def read(a):
            return int.from_bytes(u.mem_read(a, 4), 'little')

        write(t.t + 8, 2)
        rows = {'precap': 0x11000, 'live': 0x12000}
        for row in rows.values():
            write(row + 12, 1)
        selected = []
        saved = []

        def intercept(cpu, pc, size, data):
            result = 0
            if pc in t.peers:
                result = list(rows.values())[t.peers.index(pc)]
            elif pc in (t.peer_ui['precap_save'], t.peer_ui['live_save']):
                saved.append(pc)
                result = 1
            elif pc in (t.api['pc_select'], t.live_select):
                selected.append((pc, cpu.reg_read(UC_ARM_REG_R1)))
            elif pc not in t.busy:
                return
            cpu.reg_write(UC_ARM_REG_R0, result)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        u.hook_add(UC_HOOK_CODE, intercept)

        def call(entry, choice=0):
            u.reg_write(UC_ARM_REG_R0, choice)
            u.reg_write(UC_ARM_REG_R1, 0)
            u.reg_write(UC_ARM_REG_SP, 0x14000)
            u.reg_write(UC_ARM_REG_LR, 0x10001)
            u.emu_start(entry | 1, 0x10000, count=1000)
            self.assertEqual(u.reg_read(UC_ARM_REG_PC), 0x10000)

        for key, select, mode in [('precap', t.api['pc_select'], 3), ('live', t.live_select, 2)]:
            for choice in (1, 2):
                call(t.peer_ui[key + '_pick'], 1)
                self.assertEqual(read(rows[key]), 1)
                saved.clear()
                call(t.addr['arm'], choice)
                self.assertEqual(read(t.t), 1)
                self.assertEqual(read(rows[key]), 0)
                self.assertEqual(read(rows[key] + 12), 1)
                self.assertEqual(saved, [t.peer_ui[key + '_save']])
                call(t.peer_ui[key + '_pick'], 0)
                self.assertEqual(read(t.t), 1)
                selected.clear()
                # A worker in flight or a borrowed queue must defer the new controller.
                guard = 144 if choice == 1 else 128
                write(t.t + guard, 1)
                call(t.peer_ui[key + '_pick'], 1)
                self.assertEqual(read(t.t), 0)
                self.assertEqual(read(t.t + 148), 1)
                self.assertEqual(read(rows[key] + 12), 0)
                self.assertFalse(selected)
                write(t.t + guard, 0)
                call(t.peer_ui[key + '_apply'])
                self.assertEqual(selected, [(select, mode)])
                self.assertEqual(read(rows[key] + 12), 2)

    def test_exclusion_on_arm(self):
        for mode in (1, 2):
            t = Trace(card.LINK_BASE)
            self.assertEqual(t.run('picker', 0), 1)
            self.assertFalse(t.disabled)
            self.assertEqual(t.run('picker', mode), 1)
            self.assertEqual(t.disabled, t.peer_off)
            for off in t.peer_off:
                t.fail_save = off
                self.assertEqual(t.run('picker', mode), 0)
                self.assertEqual(t.read(t.t), 0)
                self.assertFalse(t.requests)

    def test_photo_picker(self):
        for base in card.CHECK_BASES:
            t = Trace(base)
            self.assertEqual([x['page'] for x in t.path], [955, 970])
            self.assertEqual(t.path[-1]['row'], 7)
            for mode in (1, 0, 2, 0):
                self.assertEqual(t.run('picker', mode), 1)
                self.assertEqual(t.read(t.t), int(mode != 0))
                if mode:
                    self.assertEqual(t.read(t.t + 124), mode)
            self.assertFalse(t.requests)

    def armed(self, base, index, mode=1, quality=3):
        t = Trace(base)
        t.write(t.t + 4, index)
        t.attrs[0x181A] = quality
        t.run('arm', mode)
        self.assertEqual(t.read(t.t), 1)
        t.run('poll')
        self.assertEqual(t.read(t.t), 2)
        t.inputs[0x1234] = 0x80000000
        t.run('poll')
        self.assertEqual(t.read(t.t), 3)
        return t

    def approach(self, t):
        for status in (mf.PENDING, mf.CONFIRMED, mf.CONFIRMED, mf.BUSY):
            t.frame(status)
            t.run('poll')
        self.assertEqual(t.read(t.t), 3)
        self.assertFalse(t.requests)
        for status in (mf.OUT, mf.PENDING, mf.BUSY):
            t.frame(status)
            t.run('poll')
        self.assertEqual(t.read(t.t), 4)
        t.frame(mf.CONFIRMED)

    def buffered(self, base, quality=1):
        t = self.armed(base, 0, 2, quality)
        self.assertEqual(t.calls, ['select'])
        self.approach(t)
        t.run('poll')
        self.assertEqual(t.read(t.t), 5)
        green = t.inputs[rb.MS_CLOCK]
        t.inputs.update(
            {
                t.q + 4: 1,
                t.q + 8: 1,
                t.q + 92: 1,
                t.q + trap.SINGLE: 1,
                t.q + trap.MECHANICAL: 0,
                t.q + 28: 0,
                t.q + 112: 0,
            }
        )
        return t, green

    def exposures(self, t, ticks):
        t.inputs[t.q + 96] = len(ticks)
        for i, v in enumerate(ticks):
            t.inputs[t.q + trap.TICKS + 4 * i] = v & MASK
        t.inputs[rb.MS_CLOCK] = ticks[-1] + 10
        t.run('poll')

    def test_triplet(self):
        for base in card.CHECK_BASES:
            for quality, offsets, center in [
                (1, [-295, -160, -25, 110], -25),
                (3, [-160, -70, 20], 20),
                (1, [-200, -70, 70], -70),
            ]:
                t, g = self.buffered(base, quality)
                self.exposures(t, [g + i for i in offsets])
                self.assertEqual(t.edge, g + center + 1)
                self.assertEqual(t.read(t.t), 6)
                t.run('poll')
                t.inputs[t.q + 112] = 1
                for _ in range(5):
                    t.run('poll')
                self.assertEqual(t.read(t.t), 0)
                self.assertEqual(t.calls, ['select', 'edge', 'disable'])
                self.assertFalse(t.requests)

    def test_triplet_diagnostics(self):
        for key, value, reason in [
            (4, 4, 24),
            (8, 2, 12),
            (28, 1, 13),
            (92, 0, 14),
            (trap.SINGLE, 0, 15),
            (trap.MECHANICAL, 1, 16),
            (trap.LIMIT, 5, 17),
        ]:
            t, g = self.buffered(card.LINK_BASE)
            t.inputs[t.q + key] = value
            self.exposures(t, [g - 150, g - 10, g + 70])
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertFalse(t.requests)
            self.assertEqual(t.read(t.t + 28), reason)

    def test_pre_start_and_rejection(self):
        for status, reason in [(2, 11), (3, 24), (8, 25), (9, 27), (10, 26)]:
            t, g = self.buffered(card.LINK_BASE)
            t.inputs[t.q + 4] = 0
            t.pc_status = status
            t.run('poll')
            self.assertEqual(t.calls, ['select'])
            t.inputs[rb.MS_CLOCK] = g + 1100
            t.run('poll')
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertEqual(t.read(t.t + 28), reason)

    def test_early_green_and_slow_raw(self):
        t, g = self.buffered(card.LINK_BASE)
        t.inputs[t.q + 4] = 0
        t.run('poll')
        t.inputs[t.q + 4] = 1
        t.inputs[t.q + 96] = 0
        t.run('poll')
        self.assertEqual(t.calls, ['select'])
        t.frame(mf.CONFIRMED, dt=140)
        self.exposures(t, [g + 130])
        self.assertEqual(t.read(t.t + 136), g + 140)
        self.exposures(t, [g + 130, g + 280])
        self.assertEqual(t.edge, g + 281)
        self.assertFalse(t.requests)

    def test_late_poll_and_too_old(self):
        for offsets, center in [
            ([-300, -150, -10, 130, 270], -10),
            ([-120, 20, 160], 20),
            ([-90, 360], 360),
            ([-70, 10, 150, 290], None),
        ]:
            t, g = self.buffered(card.LINK_BASE)
            self.exposures(t, [g + i for i in offsets])
            if center is None:
                self.assertEqual(t.calls, ['select', 'disable'])
                self.assertEqual(t.read(t.t + 28), 21)
            else:
                self.assertEqual(t.edge, g + center + 1)

    def test_missing_exposures(self):
        for n, reason in [(0, 28), (1, 18)]:
            t, g = self.buffered(card.LINK_BASE)
            t.inputs[t.q + 96] = n
            t.inputs[rb.MS_CLOCK] = g + 1400
            t.run('poll')
            self.assertEqual(t.read(t.t + 28), reason)
            self.assertEqual(t.calls, ['select', 'disable'])

    def test_timeout_requires_explicit_rearm(self):
        for base in card.CHECK_BASES:
            t = self.armed(base, 0, 2, 1)
            t.frame(mf.OUT, dt=3200)
            t.run('poll')
            self.assertEqual(t.read(t.t + 28), 10)
            self.assertEqual(t.read(t.t), 0)
            self.assertEqual(t.read(t.t + 128), 0)
            for d in (mf.OUT, mf.PENDING, mf.CONFIRMED, mf.CONFIRMED):
                t.frame(d)
                t.run('poll')
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertFalse(t.requests)
            t.inputs[0x1234] = 0
            t.run('poll')
            self.assertEqual(t.run('picker', 2), 1)
            t.run('poll')
            self.assertEqual(t.read(t.t), 2)
            self.assertEqual(t.calls, ['select', 'disable', 'select'])

    def test_wait_for_post_timeout(self):
        t, g = self.buffered(card.LINK_BASE)
        self.exposures(t, [g - 150, g - 10, g + 70])
        t.inputs[rb.MS_CLOCK] = g + 510
        t.run('poll')
        self.assertEqual(t.calls, ['select', 'edge', 'disable'])
        self.assertEqual(t.read(t.t + 28), 23)
        t, g = self.buffered(card.LINK_BASE)
        t.inputs[t.q + 96] = 2
        t.inputs[t.q + trap.TICKS + 4] = g - 10
        t.inputs[rb.MS_CLOCK] = g + 30
        t.run('poll')
        self.assertEqual(t.read(t.t), 5)
        t.inputs[rb.MS_CLOCK] = g + 351
        t.run('poll')
        self.assertEqual(t.calls, ['select'])
        t.inputs[rb.MS_CLOCK] = g + 501
        t.run('poll')
        self.assertEqual(t.calls, ['select', 'disable'])
        self.assertEqual(t.read(t.t + 28), 19)

    def test_cancel_temporary_queue(self):
        for key, value in ((0x1234, 0), (0x1234, 0xC0000000), (rb.MS_CLOCK, 5000), (rb.VIEW_KIND, 1)):
            t = self.armed(card.LINK_BASE, 0, 2)
            t.inputs[key] = value
            t.run('poll')
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertFalse(t.requests)
        for key in (0x181A, 0x57B, 0x1900, 0x1818):
            t = Trace(card.LINK_BASE)
            t.attrs[key] = 2
            t.run('arm', 2)
            t.run('poll')
            self.assertFalse(t.calls)
            self.assertEqual(t.read(t.t), 0)

    def test_single_even_with_legacy_limit(self):
        # One SDK call alone does not bound exposures. The third word is
        # CAP+0x38 (continuous release). Refuse any nonzero value here.
        for base in card.CHECK_BASES:
            for index in (0, 1, 2, 255):
                t = self.armed(base, index)
                t.attrs[0x1818] = index % 2
                self.approach(t)
                for _ in range(20):
                    t.run('poll')
                    t.frame(mf.CONFIRMED)
                self.assertEqual(t.requests, [[0, 0, 0, 0, 1]])
                self.assertEqual(t.read(t.t), 0)

    def test_nef_single(self):
        for base in card.CHECK_BASES:
            t = self.armed(base, 2)
            t.attrs[0x181A] = 1
            self.approach(t)
            for _ in range(20):
                t.run('poll')
                t.frame(mf.CONFIRMED)
            self.assertEqual(t.requests, [[0, 0, 0, 0, 1]])
            self.assertEqual(t.read(t.t), 0)
            self.assertEqual(t.read(t.t + 28), 9)

    def test_nef_rejects_mode_change_and_unsupported_quality(self):
        for quality, late in [
            (0, {}),
            (2, {}),
            (255, {}),
            (1, {0x181A: 0}),
            (1, {0x181A: 3}),
            (3, {0x181A: 1}),
            (1, {0x1900: 1}),
            (1, {0x1900: 3}),
            (1, {0x1818: 2}),
        ]:
            with self.subTest(quality=quality, late=late):
                t = self.armed(card.LINK_BASE, 0)
                t.attrs[0x181A] = quality
                t.after_count.update(late)
                self.approach(t)
                t.run('poll')
                self.assertFalse(t.requests)
                self.assertEqual(t.read(t.t), 0)
                self.assertEqual(t.read(t.t + 28), 6)

    def test_never_fall_back_to_continuous(self):
        for attr, value in [(0x1900, 1), (0x1900, 2), (0x1900, 3), (0x1818, 2), (0x1818, 3), (0x1818, 4)]:
            for late in (False, True):
                t = self.armed(card.LINK_BASE, 0)
                self.approach(t)
                (t.after_count if late else t.attrs)[attr] = value
                t.run('poll')
                t.attrs[attr] = 0
                t.run('poll')
                self.assertFalse(t.requests)
                self.assertEqual(t.read(t.t), 0)
                self.assertEqual(t.read(t.t + 28), 6)

    def test_cancel_or_refuse(self):
        for key, value in [
            (0x1234, 0),
            (0x1234, 0xC0000000),
            (0x2000, 1),
            (0x200C, 0),
            (trap.CAP + 8, 1),
            (trap.SLOTS, 1),
            (rb.MS_CLOCK, 62000),
            (rb.VIEW_KIND, 1),
            (trap.MODE, 1),
            (trap.DISTANCE, 3),
            (0x57B, 0),
            (0x181A, 0),
            (0x1900, 3),
            (0x182A, 1),
        ]:
            with self.subTest(key=key, value=value):
                t = self.armed(card.LINK_BASE, 1)
                self.approach(t)
                if key in t.inputs:
                    t.inputs[key] = value
                else:
                    t.attrs[key] = value
                t.run('poll')
                self.assertEqual(t.read(t.t), 0)
                self.assertFalse(t.requests)

    def test_stale_and_off(self):
        t = self.armed(card.LINK_BASE, 0)
        self.approach(t)
        t.frame(mf.INVALID, dt=110)
        t.run('poll')
        self.assertEqual(t.read(t.t), 3)
        t.run('arm', 0)
        t.frame(mf.CONFIRMED)
        t.run('poll')
        self.assertFalse(t.requests)

    def test_refusal(self):
        t = self.armed(card.LINK_BASE, 2)
        t.rc = 29
        self.approach(t)
        for _ in range(5):
            t.run('poll')
        self.assertEqual(len(t.requests), 1)
        self.assertEqual(t.read(t.t + 28), 8)
        self.assertEqual(t.read(t.t + 24), 29)
        self.assertEqual(t.read(t.t), 0)

    def test_blank_with_adjacent_text_and_duplicate_cycles(self):
        for mode in (1, 2):
            t = self.armed(card.LINK_BASE, 0, mode)
            t.frame(mf.OUT, dt=100)
            t.run('poll')
            for _ in range(4):
                t.frame(mf.WEAK, grade=2)
                t.run('poll')
            self.assertEqual(t.read(t.t), 3)
            t.frame(mf.CONFIRMED)
            t.run('poll')
            self.assertEqual(t.read(t.t), 3)
            t.frame(mf.OUT)
            t.run('poll')
            old = t.seq
            for status in (mf.PENDING, mf.PENDING, mf.CONFIRMED):
                t.frame(status, seq=old)
                t.run('poll')
                self.assertEqual(t.read(t.t), 4)
            t.frame(mf.CONFIRMED, grade=2)
            t.run('poll')
            self.assertEqual(t.read(t.t), 3)
            self.assertFalse(t.requests)
            self.assertIsNone(t.edge)

    def test_loss_or_move_requires_another_out(self):
        for mode in (1, 2):
            for status, xy in [(mf.INVALID, 0x20003), (mf.CONFIRMED, 0x20000), (mf.PENDING, 0x20000)]:
                t = self.armed(card.LINK_BASE, 0, mode)
                t.frame(mf.OUT, dt=100)
                t.run('poll')
                t.frame(status, xy=xy)
                t.run('poll')
                t.frame(mf.CONFIRMED, xy=xy)
                t.run('poll')
                self.assertEqual(t.read(t.t), 3)
                self.assertFalse(t.requests)
                self.assertIsNone(t.edge)
                t.frame(mf.OUT, xy=xy)
                t.run('poll')
                t.frame(mf.BUSY, grade=3)
                t.run('poll')
                self.assertEqual(t.read(t.t), 4)
                t.frame(mf.CONFIRMED, xy=xy, grade=1, lag=19)
                t.run('poll')
                if mode == 1:
                    self.assertEqual(len(t.requests), 1)
                else:
                    self.assertEqual(t.read(t.t), 5)
                    self.assertEqual(t.read(t.t + 136), t.inputs[rb.MS_CLOCK] - 19)

    def test_final_read_vetoes_both_capture_paths(self):
        for mode in (1, 2):
            for veto in (
                lambda t: t.frame(mf.INVALID),
                lambda t: t.frame(mf.WEAK, grade=2),
                lambda t: t.frame(mf.CONFIRMED, xy=0),
                lambda t: t.frame(mf.CONFIRMED, grade=2),
                lambda t: t.frame(mf.PENDING),
                lambda t: t.write(0x1234, 0),
                lambda t: t.write(t.t + 148, 1),
            ):
                if mode == 1:
                    t = self.armed(card.LINK_BASE, 0)
                    self.approach(t)
                    t.recheck = veto
                    t.run('poll')
                else:
                    t, g = self.buffered(card.LINK_BASE)
                    t.recheck = veto
                    self.exposures(t, [g - 150, g - 10, g + 50])
                    self.assertEqual(t.read(t.q + trap.LIMIT), 3)
                self.assertEqual(t.reads, 2)
                self.assertFalse(t.requests)
                self.assertIsNone(t.edge)
                t.inputs[0x1234] = 0
                t.run('poll')
                t.frame(mf.CONFIRMED)
                t.run('poll')
                self.assertEqual(t.read(t.t), 0)
                self.assertFalse(t.requests)
                self.assertIsNone(t.edge)

    def test_busy_at_commit_retries_only_while_held(self):
        for mode in (1, 2):
            if mode == 1:
                t = self.armed(card.LINK_BASE, 0)
                self.approach(t)
            else:
                t, g = self.buffered(card.LINK_BASE)
            t.recheck = lambda t: t.frame(mf.BUSY, grade=3)
            if mode == 1:
                t.run('poll')
            else:
                self.exposures(t, [g - 150, g - 10, g + 50])
            self.assertEqual(t.read(t.t), 3 + mode)
            self.assertEqual(t.reads, 2)
            self.assertFalse(t.requests)
            self.assertIsNone(t.edge)
            t.recheck = None
            t.frame(mf.CONFIRMED, grade=1)
            for _ in range(6):
                t.run('poll')
            self.assertEqual(len(t.requests), int(mode == 1))
            self.assertEqual(t.calls.count('edge'), int(mode == 2))

    def test_pre_press_sample_cannot_arm(self):
        for mode in (1, 2):
            t = self.armed(card.LINK_BASE, 0, mode)
            t.frame(mf.OUT, dt=80, lag=81)
            t.run('poll')
            t.frame(mf.CONFIRMED)
            t.run('poll')
            self.assertEqual(t.read(t.t), 3)
            self.assertFalse(t.requests)
            self.assertIsNone(t.edge)


if __name__ == '__main__':
    unittest.main()
