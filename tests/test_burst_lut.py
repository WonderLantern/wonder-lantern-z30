# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the linked C20/C30 arm guard, dispatcher, observer and Fast LUT on Unicorn."""

import struct
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch as mock_patch

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.features.photo.burst_guard import ACTIVE

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_photo_lut_direct_isp as vm  # noqa: E402

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
BASE = card.CHECK_BASES[-1]
MENU = 0x50000000


@unittest.skipUnless(vm.Uc and SOURCE.exists(), 'needs Unicorn and stock firmware')
class BurstLutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock = extract_eg(SOURCE.read_bytes())
        patch, report = card.build_card(stock, 'full', card.build_resident(stock), menu_tab=True)
        cls.stock, cls.package = stock, card.parse(card.pack(patch))
        cls.load_patch(cls.package, report['features'])

    def test_release_controls_borrow_and_restore_silent_jpeg(self):
        root = SOURCE.parent
        paths = [str(root / 'tools'), str(root / 'research' / 'high_speed_burst')]
        with mock_patch.object(sys, 'path', paths + sys.path):
            import verify_selector

            result = verify_selector.exercise(self.stock, self.package, self.burst, layout_base=BASE)
        self.assertEqual(result['auto_mode'], 6)

    @classmethod
    def load_patch(cls, patch, features):
        delta = BASE - patch.link_base
        cls.tail = card.relocate(patch.tail, patch.relocs, delta)
        edit = next(e for e in patch.edits if e.address == pl.MIPU_APPLY)
        cls.jump = card.relocate(edit.replacement, edit.relocs, delta)
        cls.burst = features['high_speed_burst']
        cls.fast = MENU + features['fast_lut_control']['state_offset']
        photo = features['photo_lut']
        cls.slot = MENU + photo['state_offset']
        cls.buf = int(photo['mipu_buf'], 16)
        cls.seq = int(photo['stock_snap'], 16) + pl.SNAP_SEQ

    def put(self, addr, value):
        self.uc.mem_write(addr, struct.pack('<I', value))

    def setUp(self):
        from unicorn import UC_HOOK_CODE

        self.uc, self.writes = vm.DirectIspMipuTest._setup_mipu_vm(self)
        u, b = self.uc, self.burst
        u.mem_map(BASE, (len(self.tail) + 4095) & ~4095)
        u.mem_write(BASE, bytes(self.tail))
        u.mem_write(pl.MIPU_APPLY, bytes(self.jump))
        u.mem_map(MENU, 0x100000)
        for key in ('ensure', 'get'):
            addr = b['ui'][key] & ~1
            u.mem_write(addr, vm.assemble(f'ldr r0,={MENU};bx lr;', addr, 16))
        for offset in b['peers']:
            self.put(MENU + offset + 12, 1)
        self.ctl = BASE + b['control']
        self.state = BASE + b['state']
        (self.guard,) = struct.unpack('<I', u.mem_read(self.ctl + 16, 4))
        # Simulate only the controller. Return through the real sound wrapper
        # before checking the caller's stack and result.
        self.arm_calls = []
        site = BASE + 0x1018C
        u.mem_write(site, vm.assemble('bx lr;', site, 2))

        def record_arm(cpu, address, size, data):
            self.arm_calls.append(
                tuple(cpu.reg_read(r) for r in (vm.UC_ARM_REG_R0, vm.UC_ARM_REG_R1, vm.UC_ARM_REG_R2))
            )

        u.hook_add(UC_HOOK_CODE, record_arm, begin=site, end=site)
        self.cmd = ((self.state + 145952 + 63) & ~63) + 0x34
        u.mem_write(self.cmd, bytes(u.mem_read(vm.PARAM, 0xD4)))
        self.put(self.fast, 1)
        self.put(self.slot, 1)
        u.mem_write(self.buf, vm._make_mipu_payload(direct_isp=False, rgb65=True))

    def run_arm(self, entry, end, r0, r1, r2=0, lr=vm.STOP | 1):
        u = self.uc
        for reg, value in (
            (vm.UC_ARM_REG_CPSR, 0x30),
            (vm.UC_ARM_REG_SP, vm.STACK),
            (vm.UC_ARM_REG_LR, lr),
            (vm.UC_ARM_REG_R0, r0),
            (vm.UC_ARM_REG_R1, r1),
            (vm.UC_ARM_REG_R2, r2),
        ):
            u.reg_write(reg, value)
        u.emu_start(entry | 1, end & ~1, count=200000)
        self.assertEqual(u.reg_read(vm.UC_ARM_REG_PC), end & ~1)
        self.assertEqual(u.reg_read(vm.UC_ARM_REG_SP), vm.STACK)
        return u.reg_read(vm.UC_ARM_REG_R0)

    def arm(self, mode):
        self.put(BASE + ACTIVE, 0)
        self.put(self.ctl, mode)
        self.arm_calls.clear()
        self.assertEqual(self.run_arm(self.guard, vm.STOP, self.state, 0, BASE + ACTIVE), self.state)
        self.assertEqual(self.arm_calls, [(self.state, 0, BASE + ACTIVE)])
        self.put(self.state, 1)
        self.put(BASE + ACTIVE, self.state)

    def frame(self, site, inst=0, dual=0, cmd=None, rc=0):
        for group in self.writes.values():
            group.clear()
        cmd = cmd or self.cmd
        self.put(vm.HANDLE + 4, inst)
        self.put(cmd + 0xCC, dual)
        self.assertEqual(self.run_arm(pl.MIPU_APPLY, site, vm.HANDLE, cmd, lr=site), rc)
        return self.writes

    def test_foreground_and_tail_match_preview(self):
        for mode in (1, 2):
            for strength in range(4):
                for rgb65 in (False, True):
                    with self.subTest(mode=mode, strength=strength, rgb65=rgb65):
                        self.check_preview(mode, strength, rgb65)

    def check_preview(self, mode, strength, rgb65):
        tail, master, slave, single = pl.MIPU_STILL_RETURN_SITES
        payload = vm._make_mipu_payload(direct_isp=False, rgb65=rgb65)
        ref, expected = vm.DirectIspMipuTest._setup_mipu_vm(self)
        ref.mem_write(vm.MIPU_BUF, payload)
        ref.mem_write(vm.STATE, struct.pack('<I', 1))
        ref.mem_write(vm.STATE + pl.ST_STRENGTH, struct.pack('<I', strength))
        vm.DirectIspMipuTest._run_mipu(self, ref, pl.MIPU_LV_RETURN_SITES[3])
        self.assertTrue(expected['cmat'] and expected['hsl'] and expected['y2c'])
        self.uc.mem_write(self.buf, payload)
        self.put(self.slot + pl.ST_STRENGTH, strength)
        self.arm(mode)
        self.assertEqual(self.frame(master, 0, 1), expected)
        self.assertFalse(any(self.frame(slave, 1, 1).values()))
        self.uc.mem_write(self.buf, bytes(len(payload)))
        self.put(self.slot + pl.ST_STRENGTH, (strength + 1) % 4)
        self.assertEqual(self.frame(single), expected)
        self.assertEqual(self.frame(tail, 1), expected)

    def test_rearm_clears_previous_color(self):
        for addr, invalid in (
            (self.fast, 0),
            (self.slot, 0),
            (self.slot, 17),
            (self.slot + pl.ST_STRENGTH, 4),
            (self.buf, 0),
            (self.buf + 4, 0),
            (self.seq, 1),
        ):
            saved = bytes(self.uc.mem_read(addr, 4))
            self.arm(1)
            self.assertTrue(self.frame(pl.MIPU_STILL_RETURN_SITES[0], 1)['cmat'])
            self.put(addr, invalid)
            self.arm(2)
            self.assertFalse(any(self.frame(pl.MIPU_STILL_RETURN_SITES[0], 1).values()))
            self.uc.mem_write(addr, saved)

    def watch_compositor(self):
        calls = []

        def observe(u, address, size, user_data):
            param = u.reg_read(vm.UC_ARM_REG_R1)
            calls.append(tuple(field for field in (0x54, 0x5C, 0x64, 0x68, 0x78) if any(u.mem_read(param + field, 4))))

        addr = self.burst['fast_lut']['compose']
        self.uc.hook_add(vm.UC_HOOK_CODE, observe, begin=addr, end=addr)
        return calls

    def test_arm_precomputes_without_hardware_writes(self):
        calls = self.watch_compositor()
        tail, master, _, _ = pl.MIPU_STILL_RETURN_SITES
        for mode, rgb65 in ((1, True), (2, False)):
            self.put(BASE + ACTIVE, 0)
            self.uc.mem_write(self.buf, vm._make_mipu_payload(direct_isp=False, rgb65=rgb65))
            self.put(self.seq - pl.SNAP_SEQ + pl.SNAP_GEN, mode)
            # The first LV call also restores the previous LUT's unused tables.
            # Compare the steady-state writes on the following frame.
            self.frame(pl.MIPU_LV_RETURN_SITES[3], cmd=vm.PARAM)
            expected = deepcopy(self.frame(pl.MIPU_LV_RETURN_SITES[3], cmd=vm.PARAM))
            self.assertTrue(expected['rgb65' if rgb65 else 'tone'])
            for group in self.writes.values():
                group.clear()
            calls.clear()
            self.arm(mode)
            self.assertFalse(any(self.writes.values()))
            self.assertEqual(len(calls), 1)
            calls.clear()
            for _ in range(3):
                self.assertEqual(self.frame(master, 0, 1), expected)
            self.assertEqual(self.frame(tail, 1), expected)
            self.assertEqual(calls, [])

    def test_in_place_changes_only_rebuild_affected_tables(self):
        calls = self.watch_compositor()
        tail, master, _, _ = pl.MIPU_STILL_RETURN_SITES
        self.arm(2)
        original = deepcopy(self.frame(master, 0, 1))
        calls.clear()
        # Same pointer, different contents, including the last word of the last slot.
        self.put(vm.PARAM + 0x100 + 16, 777)
        changed = deepcopy(self.frame(master, 0, 1))
        self.assertEqual(calls, [(0x54,)])
        self.assertNotEqual(changed['cmat'], original['cmat'])
        for key in ('rgb65', 'y2c', 'hsl'):
            self.assertEqual(changed[key], original[key])
        self.assertEqual(self.frame(tail, 1), changed)
        self.put(vm.PARAM + 0x1700 + 5 * 132 + 128, 4080)
        self.assertNotEqual(self.frame(tail, 1)['rgb65'], changed['rgb65'])
        self.assertEqual(calls, [(0x54,), (0x64,)])
        self.put(self.cmd + 0x64, 0)
        fallback = deepcopy(self.frame(master, 0, 1))
        self.assertTrue(fallback['tone'])
        self.assertFalse(fallback['rgb65'])
        self.assertEqual(self.frame(tail, 1), fallback)
        self.assertEqual(len(calls), 3)
        self.put(self.cmd + 0x64, vm.PARAM + 0x1600)
        self.assertFalse(self.frame(master, 0, 1)['tone'])
        self.assertTrue(self.writes['rgb65'])
        self.assertEqual(len(calls), 4)

    def test_publication_during_arm_discards_partial_copy(self):
        from unicorn import UC_HOOK_MEM_WRITE

        def publish(u, access, address, size, value, user_data):
            self.put(self.seq, 2)

        midway = self.burst['fast_lut']['frozen'] + 256
        self.uc.hook_add(UC_HOOK_MEM_WRITE, publish, begin=midway, end=midway + 3)
        self.arm(1)
        self.assertEqual(bytes(self.uc.mem_read(self.seq, 4)), struct.pack('<I', 2))
        self.assertFalse(any(self.frame(pl.MIPU_STILL_RETURN_SITES[1], 0, 1).values()))

    def test_skip_unrelated_commands_video_and_failed_setup(self):
        self.arm(2)
        site = pl.MIPU_STILL_RETURN_SITES[0]
        self.assertFalse(any(self.frame(site, cmd=vm.PARAM).values()))
        self.assertFalse(any(self.frame(pl.MIPU_LV_RETURN_SITES[0]).values()))
        self.put(vm.tm.SHOOT_MOVIE, 1)
        self.assertFalse(any(self.frame(site).values()))
        self.put(vm.tm.SHOOT_MOVIE, 0)
        addr = pl.MIPU_APPLY_RESUME
        self.uc.mem_write(addr, vm.assemble('movs r0,#7;pop.w {r4-r8,pc};', addr, 16))
        self.uc.ctl_remove_cache(addr, addr + 16)
        self.assertFalse(any(self.frame(site, rc=7).values()))
