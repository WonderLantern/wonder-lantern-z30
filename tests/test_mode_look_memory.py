# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn Thumb-2 tests for mode look memory (docs/mode-look-memory.md)."""

import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_R8,
        UC_ARM_REG_R9,
        UC_ARM_REG_R10,
        UC_ARM_REG_R11,
        UC_ARM_REG_SP,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
    )
except ImportError:  # pragma: no cover
    Uc = None

try:
    import keystone  # noqa: F401
except ImportError:  # pragma: no cover
    keystone = None

from z30_extensions.assembly import assemble
from z30_extensions.features.menu.layout import RESULT
from z30_extensions.features.photo import color_mode, mode_look_memory as mlm, mode_look_memory_ui as ui
from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config

CODE_BASE = 0x30000000
STUB = 0x20000000
MENU = 0x21000000
STACK = 0x22000000
STOP = 0x23000000
PROP_PAGE = 0x10465000
PROP_GET = mlm.PROP_GET
MODE_STATE = 0x80
PLUT_OFF = 0x100
PLUT_STRENGTH_OFF = PLUT_OFF + 64
NP3_OFF = 0x180
GRAIN_OFF = 0x200
GRAIN_STRENGTH_OFF = 0x208
GRAIN_NEF_OFF = 0x240
SOFT_OFF = 0x280
SOFT_LEVEL_OFF = 0x288

P, S, A, M, AUTO, U1, U2, U3 = 0, 1, 2, 3, 4, 7, 8, 9
MODES = (M, A, S, P, U1, U2, U3)
COMBOS = {
    M: dict(plut=2, strength=1, np3=0, grain=(1, 3, 1), soft=(1, 2)),
    A: dict(plut=0, strength=2, np3=5, grain=(2, 4, 0), soft=(2, 0)),
    S: dict(plut=7, strength=3, np3=0, grain=(1, 0, 1), soft=(0, 1)),
    P: dict(plut=0, strength=3, np3=1, grain=(2, 0, 1), soft=(0, 2)),
    U1: dict(plut=0, strength=0, np3=9, grain=(0, 1, 0), soft=(2, 2)),
    U2: dict(plut=16, strength=0, np3=0, grain=(2, 5, 1), soft=(1, 0)),
    U3: dict(plut=0, strength=2, np3=4, grain=(1, 2, 0), soft=(2, 1)),
}


def pack_word(valid=0, plut=0, strength=0, np3=0, grain=(0, 0, 0), soft=(0, 0)):
    word = valid & 1
    word |= (plut & 0x1F) << 1
    word |= (strength & 3) << 6
    word |= (np3 & 0x1F) << 8
    word |= (grain[0] & 0xF) << 13
    word |= (grain[1] & 7) << 17
    word |= (grain[2] & 1) << 20
    word |= (soft[0] & 3) << 21
    word |= (soft[1] & 3) << 23
    return word


def combo_word(c):
    return pack_word(1, c['plut'], c['strength'], c['np3'], c['grain'], c['soft'])


class FakePlan:
    def __init__(self, base=CODE_BASE):
        self.base = base
        self.address = base
        self.tail = bytearray()
        self.imu_extras = []
        self.features = {}

    def alloc(self, data):
        address = self.address
        self.tail.extend(data)
        pad = (-len(data)) % 4
        if pad:
            self.tail.extend(bytes(pad))
            self.address += pad
        self.address += len(data)
        return address

    def put(self, address, data):
        offset = address - self.base
        self.tail[offset : offset + len(data)] = data


def feature_map(effects=('plut', 'np3', 'grain', 'soft')):
    features = {
        'menu_framework': {'functions': {'get': hex(STUB | 1), 'cfg_write': hex((STUB + 0x10) | 1)}},
        'mode_look_memory_control': {'state_offset': MODE_STATE},
    }
    if 'plut' in effects:
        features['photo_lut_control'] = {'state_offset': PLUT_OFF}
        features['photo_lut'] = {'preview': hex((STUB + 0x20) | 1)}
    if 'np3' in effects:
        features['cloud_np3_control'] = {'state_offset': NP3_OFF}
        features['cloud_np3'] = {'core': hex((STUB + 0x30) | 1)}
    if 'grain' in effects:
        features['film_grain_control'] = {
            'state_offset': GRAIN_OFF,
            'strength_offset': GRAIN_STRENGTH_OFF,
            'nef_offset': GRAIN_NEF_OFF,
        }
    if 'soft' in effects:
        features['soft_focus_control'] = {'state_offset': SOFT_OFF, 'level_offset': SOFT_LEVEL_OFF}
    return features


class TickHarness:
    """Run modelook_tick built by mode_look_memory.add on a fake Plan and stubbed properties.

    The tick, its helpers and all stock calls are real Thumb-2 assembled code; only the stock
    entry points (get / PROP_GET / cfg_write / previews) are hooked in the emulator.
    """

    def __init__(self, effects=('plut', 'np3', 'grain', 'soft'), enabled=0):
        self.effects_present = effects
        self.plan = FakePlan()
        self.plan.features = feature_map(effects)
        self.tick = mlm.add(self.plan)
        self.mode = 0
        self.prop_calls = 0
        self.records = {}
        self.writes = []
        self.preview = []
        self.cfg_fail = set()
        self.preview_fail = set()
        self.misaligned_sp = []
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(CODE_BASE, 0x10000)
        u.mem_write(CODE_BASE, bytes(self.plan.tail))
        u.mem_map(STUB, 0x1000)
        u.mem_map(MENU, 0x10000)
        u.mem_map(STACK, 0x1000)
        u.mem_map(STOP, 0x1000)
        u.mem_map(PROP_PAGE, 0x1000)
        # Map the real stock Z30 RAM guard pages (MS_CLOCK, VG_UI_PHASE, VG_VIEW_KIND, AF_WORKING).
        for addr in (mlm.MS_CLOCK, mlm.VG_UI_PHASE, mlm.VG_VIEW_KIND, mlm.AF_WORKING):
            page = addr & ~0xFFF
            try:
                u.mem_map(page, 0x1000)
            except Exception:
                pass
        self.set_guards(ms_clock=5000, ui_phase=1, view_kind=0, af_working=0)

        def hook(address, action):
            u.hook_add(UC_HOOK_CODE, lambda uc, addr, size, data: action(uc), begin=address, end=address)

        def ret(uc, value):
            uc.reg_write(UC_ARM_REG_R0, value)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        hook(STUB, lambda uc: (self._check_sp(uc, 'get'), ret(uc, MENU)))
        hook(PROP_GET, lambda uc: self._prop_get(uc))
        hook(STUB + 0x10, lambda uc: self._cfg_write(uc))
        if 'plut' in effects:
            hook(STUB + 0x20, lambda uc: self._preview(uc, 'lut', PLUT_OFF))
        if 'np3' in effects:
            hook(STUB + 0x34, lambda uc: self._preview(uc, 'np3', NP3_OFF))
        self._ret = ret
        self.write(MODE_STATE + mlm.ENABLED, enabled)
        self.write(MODE_STATE + mlm.LAST_MODE, mlm.INITIAL_LAST_MODE)
        self.set_effects()

    def set_guards(self, *, ms_clock=None, ui_phase=None, view_kind=None, af_working=None, busy=None):
        if ms_clock is not None:
            self.u.mem_write(mlm.MS_CLOCK, struct.pack('<I', ms_clock & 0xFFFFFFFF))
        if ui_phase is not None:
            self.u.mem_write(mlm.VG_UI_PHASE, bytes([ui_phase & 0xFF]))
        if view_kind is not None:
            self.u.mem_write(mlm.VG_VIEW_KIND, bytes([view_kind & 0xFF]))
        if af_working is not None:
            self.u.mem_write(mlm.AF_WORKING, struct.pack('<I', af_working & 0xFFFFFFFF))
        if busy is not None and 'plut' in self.effects_present:
            self.write(PLUT_OFF + mlm.ST_BUSY, busy)

    def _check_sp(self, uc, name):
        sp = uc.reg_read(UC_ARM_REG_SP)
        if sp % 8 != 0:
            self.misaligned_sp.append((name, sp))

    def _prop_get(self, uc):
        self._check_sp(uc, 'prop_get')
        self.prop_calls += 1
        self._ret(uc, self.mode)

    def _cfg_write(self, uc):
        self._check_sp(uc, 'cfg_write')
        tag = uc.reg_read(UC_ARM_REG_R0)
        ptr = uc.reg_read(UC_ARM_REG_R1)
        words = struct.unpack('<4I', bytes(uc.mem_read(ptr, 16)))
        self.writes.append((tag, words))
        if tag in self.cfg_fail:
            self._ret(uc, 0)
            return
        self.records[tag] = words
        self._ret(uc, 1)

    def _preview(self, uc, kind, offset):
        self._check_sp(uc, f'preview:{kind}')
        slot = uc.reg_read(UC_ARM_REG_R1)
        self.preview.append((kind, uc.reg_read(UC_ARM_REG_R0) - MENU, slot, uc.reg_read(UC_ARM_REG_R2)))
        if (kind, slot) in self.preview_fail:
            self._ret(uc, 0)
            return
        self._ret(uc, 1)

    def write(self, offset, value):
        self.u.mem_write(MENU + offset, struct.pack('<I', value & 0xFFFFFFFF))

    def read(self, offset):
        return struct.unpack('<I', self.u.mem_read(MENU + offset, 4))[0]

    def slot(self, mode):
        return self.read(MODE_STATE + mlm.SLOTS + 4 * mode)

    def set_slot(self, mode, word):
        self.write(MODE_STATE + mlm.SLOTS + 4 * mode, word)

    def set_effects(self, c=None):
        c = c or dict(plut=0, strength=0, np3=0, grain=(0, 0, 0), soft=(0, 0))
        if 'plut' in self.effects_present:
            self.write(PLUT_OFF, c['plut'])
            self.write(PLUT_STRENGTH_OFF, c['strength'])
        if 'np3' in self.effects_present:
            self.write(NP3_OFF, c['np3'])
        if 'grain' in self.effects_present:
            self.write(GRAIN_OFF, c['grain'][0])
            self.write(GRAIN_STRENGTH_OFF, c['grain'][1])
            self.write(GRAIN_NEF_OFF, c['grain'][2])
        if 'soft' in self.effects_present:
            self.write(SOFT_OFF, c['soft'][0])
            self.write(SOFT_LEVEL_OFF, c['soft'][1])

    def effects(self):
        return (
            self.read(PLUT_OFF) if 'plut' in self.effects_present else 0,
            self.read(PLUT_STRENGTH_OFF) if 'plut' in self.effects_present else 0,
            self.read(NP3_OFF) if 'np3' in self.effects_present else 0,
            self.read(GRAIN_OFF) if 'grain' in self.effects_present else 0,
            self.read(GRAIN_STRENGTH_OFF) if 'grain' in self.effects_present else 0,
            self.read(GRAIN_NEF_OFF) if 'grain' in self.effects_present else 0,
            self.read(SOFT_OFF) if 'soft' in self.effects_present else 0,
            self.read(SOFT_LEVEL_OFF) if 'soft' in self.effects_present else 0,
        )

    def tick_once(self):
        self.preview.clear()
        u = self.u
        saved_regs = (
            UC_ARM_REG_R4,
            UC_ARM_REG_R5,
            UC_ARM_REG_R6,
            UC_ARM_REG_R7,
            UC_ARM_REG_R8,
            UC_ARM_REG_R9,
            UC_ARM_REG_R10,
            UC_ARM_REG_R11,
        )
        saved = [0x11220000 + i for i in range(8)]
        for reg, value in zip(saved_regs, saved):
            u.reg_write(reg, value)
        u.reg_write(UC_ARM_REG_SP, STACK + 0x800)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(self.tick | 1, STOP, count=200000)
        if u.reg_read(UC_ARM_REG_PC) != STOP:
            raise AssertionError(f'tick stopped at {u.reg_read(UC_ARM_REG_PC):#x}')
        if [u.reg_read(reg) for reg in saved_regs] != saved:
            raise AssertionError('tick violated the callee-saved register contract')
        if u.reg_read(UC_ARM_REG_SP) != STACK + 0x800:
            raise AssertionError('tick violated the stack balance')
        if self.misaligned_sp:
            raise AssertionError(f'AAPCS 8-byte SP alignment violated: {self.misaligned_sp}')


@unittest.skipUnless(Uc and keystone, 'needs unicorn and keystone')
class TickTests(unittest.TestCase):
    def test_off_changes_nothing(self):
        h = TickHarness(enabled=0)
        h.set_effects(COMBOS[M])
        before = h.effects()
        for mode in (M, A, S):
            h.mode = mode
            h.tick_once()
        self.assertEqual(h.effects(), before)
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), mlm.INITIAL_LAST_MODE)
        self.assertEqual(h.writes, [])
        self.assertEqual(h.records, {})
        self.assertEqual(h.prop_calls, 0)

    def test_first_tick_snapshots_and_valid_restore_previews(self):
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.tick_once()
        self.assertEqual(h.slot(M), combo_word(COMBOS[M]))
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), M)
        # Only M's WML record (WML1) is dirty and written on first seed.
        self.assertEqual([tag for tag, _ in h.writes], [mlm.TAG_WML1])
        # A fresh camera state with a differing valid slot restores it and previews changed engines.
        h2 = TickHarness(enabled=1)
        h2.mode = M
        h2.set_slot(M, combo_word(COMBOS[A]))
        h2.set_effects(COMBOS[M])
        h2.writes.clear()
        h2.tick_once()
        self.assertEqual(
            h2.effects(),
            (COMBOS[A]['plut'], COMBOS[A]['strength'], COMBOS[A]['np3'], *COMBOS[A]['grain'], *COMBOS[A]['soft']),
        )
        self.assertIn(('lut', PLUT_OFF, COMBOS[A]['plut'], 0), h2.preview)
        self.assertIn(('np3', NP3_OFF, COMBOS[A]['np3'], 0), h2.preview)
        self.assertEqual(h2.writes, [])
        # When boot state already matches the saved slot (e.g. both OFF), no redundant preview fires.
        h3 = TickHarness(enabled=1)
        h3.mode = M
        h3.set_slot(M, pack_word(valid=1))
        h3.set_effects()
        h3.tick_once()
        self.assertEqual(h3.preview, [])
        self.assertEqual(h3.writes, [])

    def test_mode_cycle_restores_all_effects_and_previews(self):
        h = TickHarness(enabled=1)
        h.mode = MODES[0]
        h.set_effects(COMBOS[MODES[0]])
        h.tick_once()
        for previous, mode in zip(MODES, MODES[1:]):
            h.set_effects(COMBOS[previous])
            h.mode = mode
            h.tick_once()
        h.set_effects(COMBOS[U3])
        h.mode = M
        h.tick_once()
        self.assertEqual(
            h.effects(),
            (COMBOS[M]['plut'], COMBOS[M]['strength'], COMBOS[M]['np3'], *COMBOS[M]['grain'], *COMBOS[M]['soft']),
        )
        # U3 had NP3 on and M has Photo LUT on: NP3 clears first so it cannot clobber LUT preview.
        self.assertEqual(h.preview, [('np3', NP3_OFF, 0, 0), ('lut', PLUT_OFF, COMBOS[M]['plut'], 0)])
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), M)
        previous = h.effects()
        for mode in (A, S, P, U1, U2, U3, M, A):
            c = COMBOS[mode]
            h.mode = mode
            h.tick_once()
            self.assertEqual(h.effects(), (c['plut'], c['strength'], c['np3'], *c['grain'], *c['soft']))
            expected = []
            lut_changed = (previous[0], previous[1]) != (c['plut'], c['strength'])
            np3_changed = previous[2] != c['np3']
            if c['np3'] == 0 and c['plut'] != 0:
                if np3_changed:
                    expected.append(('np3', NP3_OFF, c['np3'], 0))
                if lut_changed:
                    expected.append(('lut', PLUT_OFF, c['plut'], 0))
            else:
                if lut_changed:
                    expected.append(('lut', PLUT_OFF, c['plut'], 0))
                if np3_changed:
                    expected.append(('np3', NP3_OFF, c['np3'], 0))
            self.assertEqual(h.preview, expected, mode)
            previous = h.effects()
        slots = [h.slot(m) for m in range(mlm.MODE_COUNT)]
        self.assertEqual(h.records[mlm.TAG_WML0], (1, slots[0], slots[1], slots[2]))
        self.assertEqual(h.records[mlm.TAG_WML1], tuple(slots[3:7]))
        self.assertEqual(h.records[mlm.TAG_WML2], tuple(slots[7:11]))

    def test_out_of_range_modes_are_ignored(self):
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.tick_once()
        h.writes.clear()
        state_before = bytes(h.u.mem_read(MENU + MODE_STATE, mlm.STATE_BYTES))
        for bad in (mlm.MODE_COUNT, 0xFF, 0xFFFFFFFF):
            h.mode = bad
            h.tick_once()
            self.assertEqual(bytes(h.u.mem_read(MENU + MODE_STATE, mlm.STATE_BYTES)), state_before)
            self.assertEqual(h.writes, [])
        self.assertEqual(h.prop_calls, 1 + 3)

    def test_auto_transition_to_other_mode_preserves_previous_snapshot(self):
        # Path 1: M -> AUTO (effects changed in AUTO) -> S -> M must not overwrite M's snapshot.
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.tick_once()
        expected_m = combo_word(COMBOS[M])
        self.assertEqual(h.slot(M), expected_m)

        # Enter AUTO and change effects while in AUTO (also covers changes before the first AUTO tick).
        h.writes.clear()
        h.mode = AUTO
        h.set_effects(COMBOS[A])
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), AUTO)
        self.assertEqual(h.slot(M), expected_m)
        self.assertEqual(h.slot(AUTO), 0)

        # Extra tick while staying in AUTO does nothing.
        h.writes.clear()
        h.tick_once()
        self.assertEqual(h.writes, [])
        self.assertEqual(h.slot(M), expected_m)
        self.assertEqual(h.slot(AUTO), 0)

        # Leave AUTO to S: M's snapshot must remain untouched; S adopts current effects if unseeded.
        h.mode = S
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), S)
        self.assertEqual(h.slot(M), expected_m)
        self.assertEqual(h.slot(AUTO), 0)

        # Returning from S to M restores M's original snapshot, not AUTO's effects.
        h.mode = M
        h.tick_once()
        self.assertEqual(
            h.effects(),
            (COMBOS[M]['plut'], COMBOS[M]['strength'], COMBOS[M]['np3'], *COMBOS[M]['grain'], *COMBOS[M]['soft']),
        )
        self.assertEqual(h.slot(M), expected_m)

    def test_auto_roundtrip_to_same_mode_restores_and_keeps_prior_edits(self):
        # Path 2: M (edit in M) -> AUTO (change effects) -> M restores M's latest pre-AUTO look.
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.tick_once()

        # User edits effects while staying in M: only WML1 is persisted so power-off never rolls back.
        h.writes.clear()
        h.set_effects(COMBOS[P])
        h.tick_once()
        self.assertEqual([tag for tag, _ in h.writes], [mlm.TAG_WML1])
        self.assertEqual(h.slot(M), combo_word(COMBOS[P]))

        # Unchanged follow-up tick in M produces zero SD writes.
        h.writes.clear()
        h.tick_once()
        self.assertEqual(h.writes, [])

        # Entering AUTO marks LAST_MODE=AUTO; WML1 is already clean so no extra SD write is needed.
        h.mode = AUTO
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), AUTO)
        self.assertEqual(h.slot(M), combo_word(COMBOS[P]))
        self.assertEqual(h.slot(AUTO), 0)
        self.assertEqual(h.writes, [])

        # Changes made during AUTO do not touch M's snapshot.
        h.writes.clear()
        h.set_effects(COMBOS[A])
        h.tick_once()
        self.assertEqual(h.writes, [])
        self.assertEqual(h.slot(M), combo_word(COMBOS[P]))

        # Returning directly from AUTO to M restores M's saved look and refreshes live-view preview.
        h.mode = M
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), M)
        self.assertEqual(
            h.effects(),
            (COMBOS[P]['plut'], COMBOS[P]['strength'], COMBOS[P]['np3'], *COMBOS[P]['grain'], *COMBOS[P]['soft']),
        )
        self.assertNotEqual(h.preview, [])
        self.assertEqual(h.writes, [])

    def test_same_mode_edit_persists_and_retries_after_cas_failure(self):
        # Issue #166 #1: editing in the same mode without turning the dial persists immediately,
        # and a transient cfg_write CAS failure stays dirty and retries on the next idle tick.
        h = TickHarness(enabled=1)
        h.mode = A
        h.set_effects(COMBOS[A])
        h.tick_once()
        self.assertEqual([tag for tag, _ in h.writes], [mlm.TAG_WML0])
        h.writes.clear()
        h.cfg_fail.add(mlm.TAG_WML0)
        h.set_effects(COMBOS[M])
        h.tick_once()
        self.assertEqual(h.slot(A), combo_word(COMBOS[M]))
        self.assertEqual(h.read(MODE_STATE + mlm.DIRTY_MASK), 1)
        self.assertEqual([tag for tag, _ in h.writes], [mlm.TAG_WML0])
        # Retry succeeds once CAS lock clears; dirty bit clears and subsequent ticks write nothing.
        h.cfg_fail.clear()
        h.writes.clear()
        h.tick_once()
        self.assertEqual([tag for tag, _ in h.writes], [mlm.TAG_WML0])
        self.assertEqual(h.read(MODE_STATE + mlm.DIRTY_MASK), 0)
        self.assertEqual(h.records[mlm.TAG_WML0][1 + A], combo_word(COMBOS[M]))
        h.writes.clear()
        h.tick_once()
        self.assertEqual(h.writes, [])

    def test_boot_ui_af_busy_and_ui_saving_guards(self):
        # Issue #166 #2: tick must defer during early boot, non-LV UI, AF, capture busy, or UI save.
        for guard_kwargs in (
            dict(ms_clock=500),
            dict(ui_phase=0),
            dict(view_kind=3),
            dict(af_working=1),
            dict(busy=1),
        ):
            h = TickHarness(enabled=1)
            h.mode = M
            h.set_effects(COMBOS[M])
            h.set_guards(**guard_kwargs)
            h.tick_once()
            self.assertEqual(h.prop_calls, 0, guard_kwargs)
            self.assertEqual(h.slot(M), 0, guard_kwargs)
            self.assertEqual(h.writes, [], guard_kwargs)
        # UI_SAVING gate prevents IMU tick from racing modelook_save on cfg_write CAS lock.
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.write(MODE_STATE + mlm.UI_SAVING, 1)
        h.tick_once()
        self.assertEqual(h.prop_calls, 0)
        self.assertEqual(h.writes, [])
        h.write(MODE_STATE + mlm.UI_SAVING, 0)
        h.tick_once()
        self.assertEqual(h.prop_calls, 1)
        self.assertEqual(h.slot(M), combo_word(COMBOS[M]))

    def test_dual_nonzero_snapshot_enforces_exclusivity_and_syncs_active(self):
        # Issue #166 #3.2 & #3.3: LUT wins over Cloud Color when both are nonzero, and ACTIVE/PREVIOUS sync.
        h = TickHarness(enabled=1)
        h.mode = M
        dual = pack_word(valid=1, plut=4, strength=1, np3=9, grain=(1, 2, 0), soft=(1, 1))
        h.set_slot(M, dual)
        h.write(NP3_OFF + color_mode.ACTIVE, 17 + 2)
        h.tick_once()
        self.assertEqual(h.read(PLUT_OFF), 4)
        self.assertEqual(h.read(NP3_OFF), 0)
        self.assertEqual(h.read(NP3_OFF + color_mode.ACTIVE), 4)
        self.assertEqual(h.read(NP3_OFF + color_mode.PREVIOUS), 19)
        self.assertEqual(h.preview, [('lut', PLUT_OFF, 4, 0)])
        # Switching to a Cloud Color mode updates ACTIVE to 16 + slot and PREVIOUS to 4.
        h.set_slot(A, combo_word(COMBOS[A]))
        h.mode = A
        h.tick_once()
        self.assertEqual(h.read(PLUT_OFF), 0)
        self.assertEqual(h.read(NP3_OFF), COMBOS[A]['np3'])
        self.assertEqual(h.read(NP3_OFF + color_mode.ACTIVE), 16 + COMBOS[A]['np3'])
        self.assertEqual(h.read(NP3_OFF + color_mode.PREVIOUS), 4)
        # Packing dual nonzero RAM state also enforces LUT-over-Cloud exclusivity.
        h.write(PLUT_OFF, 6)
        h.write(NP3_OFF, 3)
        h.mode = S
        h.tick_once()
        self.assertEqual((h.slot(A) >> 1) & 31, 6)
        self.assertEqual((h.slot(A) >> 8) & 31, 0)

    def test_preview_failure_clears_slot_active_and_flushes_stale_mipu(self):
        # Issue #166 #3.1: deleted YF4 causing preview() -> 0 must clear RAM slot, ACTIVE, and call preview(0).
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.tick_once()
        h.set_slot(S, combo_word(COMBOS[S]))
        h.preview_fail.add(('lut', COMBOS[S]['plut']))
        h.mode = S
        h.tick_once()
        self.assertEqual(h.read(PLUT_OFF), 0)
        self.assertEqual(h.read(NP3_OFF + color_mode.ACTIVE), 0)
        self.assertEqual(
            h.preview,
            [('lut', PLUT_OFF, COMBOS[S]['plut'], 0), ('lut', PLUT_OFF, 0, 0)],
        )
        # Same fallback for a deleted Cloud Color slot.
        h.set_slot(A, combo_word(COMBOS[A]))
        h.preview_fail.add(('np3', COMBOS[A]['np3']))
        h.mode = A
        h.tick_once()
        self.assertEqual(h.read(NP3_OFF), 0)
        self.assertEqual(h.read(NP3_OFF + color_mode.ACTIVE), 0)
        self.assertEqual(
            h.preview,
            [
                ('lut', PLUT_OFF, 0, 0),
                ('np3', NP3_OFF, COMBOS[A]['np3'], 0),
                ('np3', NP3_OFF, 0, 0),
            ],
        )

    def test_boot_in_auto_then_switch_to_supported_mode(self):
        h = TickHarness(enabled=1)
        h.set_slot(M, combo_word(COMBOS[M]))
        h.set_effects(COMBOS[A])
        h.mode = AUTO
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), AUTO)
        self.assertEqual(h.slot(AUTO), 0)
        self.assertEqual(h.writes, [])
        h.mode = M
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), M)
        self.assertEqual(
            h.effects(),
            (COMBOS[M]['plut'], COMBOS[M]['strength'], COMBOS[M]['np3'], *COMBOS[M]['grain'], *COMBOS[M]['soft']),
        )
        self.assertNotEqual(h.preview, [])

    def test_disable_resets_last_mode_without_clobbering_previous_slot(self):
        h = TickHarness(enabled=1)
        h.mode = M
        h.set_effects(COMBOS[M])
        h.tick_once()
        saved_m = h.slot(M)
        # Turn feature OFF, change dial and effects, then turn ON again: M's slot stays intact.
        h.write(MODE_STATE + mlm.ENABLED, 0)
        h.mode = A
        h.set_effects(COMBOS[A])
        h.tick_once()
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), mlm.INITIAL_LAST_MODE)
        h.write(MODE_STATE + mlm.ENABLED, 1)
        h.tick_once()
        self.assertEqual(h.slot(M), saved_m)
        self.assertEqual(h.slot(A), combo_word(COMBOS[A]))
        self.assertEqual(h.read(MODE_STATE + mlm.LAST_MODE), A)

    def test_partial_and_empty_effect_builds_degrade(self):
        h = TickHarness(effects=('grain', 'soft'), enabled=1)
        combo_m = dict(plut=0, strength=0, np3=0, grain=COMBOS[M]['grain'], soft=COMBOS[M]['soft'])
        combo_a = dict(plut=0, strength=0, np3=0, grain=COMBOS[A]['grain'], soft=COMBOS[A]['soft'])
        h.mode = M
        h.set_effects(combo_m)
        h.tick_once()
        self.assertEqual(h.slot(M), combo_word(combo_m))
        h.mode = A
        h.tick_once()
        h.set_effects(combo_a)
        h.mode = S
        h.tick_once()
        h.mode = M
        h.tick_once()
        self.assertEqual(h.effects(), (0, 0, 0, *combo_m['grain'], *combo_m['soft']))
        empty = TickHarness(effects=(), enabled=1)
        empty.mode = M
        empty.tick_once()
        self.assertEqual(empty.slot(M), 1)
        empty.mode = A
        empty.tick_once()
        self.assertEqual(empty.read(MODE_STATE + mlm.LAST_MODE), A)


class UiConfigHarness:
    """A tiny WL.CFG service: real save/restore Thumb-2 code, pack_config/unpack_config format."""

    def __init__(self, files, code_base=0x31000000):
        self.files = files
        self.fail_tag = None
        self.reads = []
        self.writes = []
        self.misaligned_sp = []
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(code_base, 0x2000)
        u.mem_map(STUB, 0x1000)
        u.mem_map(MENU, 0x2000)
        u.mem_map(STACK, 0x1000)
        u.mem_map(STOP, 0x1000)
        self.menu_block = MENU + 0x1000
        self.save_addr = code_base
        self.restore_addr = code_base + 0x1000
        u.mem_write(
            self.save_addr,
            assemble(ui.save_source(STUB, STUB + 0x10, menu_get=STUB + 0x20), self.save_addr, ui.SAVE_SIZE),
        )
        u.mem_write(
            self.restore_addr, assemble(ui.restore_source(STUB, STUB + 0x04), self.restore_addr, ui.RESTORE_SIZE)
        )

        def hook(address, action):
            u.hook_add(UC_HOOK_CODE, lambda uc, addr, size, data: action(uc), begin=address, end=address)

        def ret(uc, value):
            uc.reg_write(UC_ARM_REG_R0, value)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def check_sp(uc, name):
            sp = uc.reg_read(UC_ARM_REG_SP)
            if sp % 8 != 0:
                self.misaligned_sp.append((name, sp))

        hook(STUB, lambda uc: (check_sp(uc, 'state_get'), ret(uc, MENU)))
        hook(STUB + 0x04, lambda uc: (check_sp(uc, 'cfg_read'), self._cfg_read(uc, ret)))
        hook(STUB + 0x10, lambda uc: (check_sp(uc, 'cfg_write'), self._cfg_write(uc, ret)))
        hook(STUB + 0x20, lambda uc: (check_sp(uc, 'menu_get'), ret(uc, self.menu_block)))

    def read_result(self):
        return struct.unpack('<I', self.u.mem_read(self.menu_block + RESULT, 4))[0]

    def records(self):
        blob = self.files.get(CFG_CAMERA_PATH)
        return unpack_config(blob) if blob else {}

    def _cfg_read(self, uc, ret):
        tag = uc.reg_read(UC_ARM_REG_R0)
        ptr = uc.reg_read(UC_ARM_REG_R1)
        self.reads.append(tag)
        records = self.records()
        if tag in records:
            uc.mem_write(ptr, struct.pack('<4I', *records[tag]))
            ret(uc, 1)
        else:
            ret(uc, 0)

    def _cfg_write(self, uc, ret):
        tag = uc.reg_read(UC_ARM_REG_R0)
        ptr = uc.reg_read(UC_ARM_REG_R1)
        words = struct.unpack('<4I', bytes(uc.mem_read(ptr, 16)))
        self.writes.append((tag, words))
        if tag == self.fail_tag:
            ret(uc, 0)
            return
        records = self.records()
        records[tag] = words
        self.files[CFG_CAMERA_PATH] = pack_config(records)
        ret(uc, 1)

    def write_state(self, offset, value):
        self.u.mem_write(MENU + offset, struct.pack('<I', value & 0xFFFFFFFF))

    def read_state(self, offset):
        return struct.unpack('<I', self.u.mem_read(MENU + offset, 4))[0]

    def call(self, address):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, STACK + 0x800)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(address | 1, STOP, count=200000)
        if u.reg_read(UC_ARM_REG_PC) != STOP:
            raise AssertionError(f'ui stub stopped at {u.reg_read(UC_ARM_REG_PC):#x}')
        if self.misaligned_sp:
            raise AssertionError(f'AAPCS 8-byte SP alignment violated: {self.misaligned_sp}')
        return u.reg_read(UC_ARM_REG_R0)


@unittest.skipUnless(Uc and keystone, 'needs unicorn and keystone')
class ConfigRoundTripTests(unittest.TestCase):
    def test_save_and_reload_wml0_wml1_wml2(self):
        files = {}
        h = UiConfigHarness(files)
        words = [1] + [pack_word(1, m, m % 4, 16 - m, (m % 3, m % 6, m & 1), (m % 3, (m + 1) % 3)) for m in range(11)]
        for i, word in enumerate(words):
            h.write_state(4 * i, word)
        h.write_state(mlm.LAST_MODE, 0x12345678)
        h.write_state(mlm.FD_OFFSET, 0xDEADBEEF)
        self.assertEqual(h.call(h.save_addr), 1)
        self.assertEqual([tag for tag, _ in h.writes], [mlm.TAG_WML0, mlm.TAG_WML1, mlm.TAG_WML2])
        records = unpack_config(files[CFG_CAMERA_PATH])
        self.assertEqual(
            records,
            {
                mlm.TAG_WML0: tuple(words[0:4]),
                mlm.TAG_WML1: tuple(words[4:8]),
                mlm.TAG_WML2: tuple(words[8:12]),
            },
        )
        # Fresh RAM: restore reloads the three records, sets last_mode = 0xFF and leaves the fd alone.
        h.u.mem_write(MENU, bytes(mlm.STATE_BYTES))
        h.write_state(mlm.FD_OFFSET, 0xDEADBEEF)
        self.assertEqual(h.call(h.restore_addr), 0)
        self.assertEqual([h.read_state(4 * i) for i in range(12)], words)
        self.assertEqual(h.read_state(mlm.LAST_MODE), mlm.INITIAL_LAST_MODE)
        self.assertEqual(h.read_state(mlm.FD_OFFSET), 0xDEADBEEF)
        self.assertEqual(h.reads, [mlm.TAG_WML0, mlm.TAG_WML1, mlm.TAG_WML2])

    def test_restore_sanitizes_records_and_save_failure_is_reported(self):
        files = {
            CFG_CAMERA_PATH: pack_config(
                {
                    mlm.TAG_WML0: (0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF),
                    mlm.TAG_WML1: (0x12345678, 0, 0, 0),
                    mlm.TAG_WML2: (0, 0, 0, 0),
                }
            )
        }
        h = UiConfigHarness(files)
        self.assertEqual(h.call(h.restore_addr), 0)
        self.assertEqual(
            [h.read_state(4 * i) for i in range(12)],
            [1, mlm.SLOT_MASK, mlm.SLOT_MASK, mlm.SLOT_MASK, 0x12345678 & mlm.SLOT_MASK, 0, 0, 0, 0, 0, 0, 0],
        )
        h.fail_tag = mlm.TAG_WML1
        self.assertEqual(h.call(h.save_addr), 0)
        self.assertEqual(h.read_result(), 8)
        h.fail_tag = None
        self.assertEqual(h.call(h.save_addr), 1)
        self.assertEqual(h.read_result(), 0)


@unittest.skipUnless(Uc and keystone and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class StockBuildTests(unittest.TestCase):
    TAIL = 0x20000000

    @classmethod
    def setUpClass(cls):
        if str(ROOT / 'tools') not in sys.path:
            sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg

        cls.stock = extract_eg(SOURCE.read_bytes())

    def build(self, presets, **options):
        from z30_extensions.build import build

        return build(self.stock, presets, **options)

    def test_registration_and_builds(self):
        from z30_extensions.build import FULL_FEATURES, PRESETS, resolve_presets

        self.assertIn('mode-look-memory', PRESETS)
        self.assertIn('mode-look-memory', FULL_FEATURES)
        self.assertIn('mode-look-memory', resolve_presets('full')[1])
        resident = dict(cjk_font_table=0x10001000)
        _, standalone = self.build(
            ['mode-look-memory'], card=True, menu_tab=True, tail_base=self.TAIL, resident=resident
        )
        control = standalone['features']['mode_look_memory_control']
        self.assertEqual((control['default'], control['page_index']), ('OFF', ui.PAGE_INDEX))
        self.assertEqual(standalone['features']['mode_look_memory']['state_offset'], control['state_offset'])
        path = standalone['features']['menu_framework']['menu_paths']['modelook']
        self.assertEqual((path[0]['page'], path[-1]['opens']), (955, ui.PAGE_INDEX))
        tick = int(standalone['features']['mode_look_memory']['tick'], 16)
        self.assertIn(hex(tick & ~1), standalone['features']['imu_hook']['every_tick'])
        _, full = self.build(['full'], menu_tab=True)
        framework = full['features']['menu_framework']
        path = framework['menu_paths']['modelook']
        self.assertEqual((path[0]['page'], path[0]['opens'], path[-1]['opens']), (955, 985, ui.PAGE_INDEX))
        self.assertIn('mode_look_memory', full['features'])
        page_indices = [int(k) for k in framework['page_offsets']]
        self.assertEqual(len(page_indices), len(set(page_indices)))
        self.assertIn(ui.PAGE_INDEX, page_indices)
        from z30_extensions.features.menu import slots

        owned = [slot for b, n in slots.BLOCKS.values() for slot in range(b, b + n)]
        self.assertEqual(len(owned), len(set(owned)))
        self.assertFalse(slots.STOCK_SLOTS.intersection(owned))
        self.assertEqual(slots.BLOCKS['modelook'], (96, 2))

    def test_emulated_build_roundtrip(self):
        if str(ROOT / 'tools') not in sys.path:
            sys.path.insert(0, str(ROOT / 'tools'))
        from verify_sound_settings import Fixture

        image, report = self.build(
            ['shutter-sound', 'photo-lut', 'film-grain', 'soft-focus', 'mode-look-memory'], menu_tab=True
        )
        props = {}
        fx = Fixture(self.stock, image, report, {}, properties=props)
        for addr in (mlm.MS_CLOCK, mlm.VG_UI_PHASE, mlm.VG_VIEW_KIND, mlm.AF_WORKING):
            fx.map(addr & ~0xFFF, 0x1000)
        fx.u.mem_write(mlm.MS_CLOCK, struct.pack('<I', 5000))
        fx.u.mem_write(mlm.VG_UI_PHASE, bytes([1]))
        fx.u.mem_write(mlm.VG_VIEW_KIND, bytes([0]))
        fx.u.mem_write(mlm.AF_WORKING, struct.pack('<I', 0))
        features = report['features']
        control = features['mode_look_memory_control']
        plut, np3 = features['photo_lut_control'], features['cloud_np3_control']
        grain, soft = features['film_grain_control'], features['soft_focus_control']
        state_off = control['state_offset']
        self.assertEqual(fx.word(state_off + mlm.LAST_MODE), mlm.INITIAL_LAST_MODE)
        fx.set(state_off + mlm.ENABLED, 1)
        preview = []
        u = fx.u

        def ret(uc):
            uc.reg_write(UC_ARM_REG_R0, 1)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for address, kind in (
            (int(features['photo_lut']['preview'], 16) & ~1, 'lut'),
            ((int(features['cloud_np3']['core'], 16) & ~1) + 4, 'np3'),
        ):
            u.hook_add(
                UC_HOOK_CODE,
                lambda uc, a, s, d, kind=kind: (
                    preview.append((kind, uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2))),
                    ret(uc),
                ),
                begin=address,
                end=address,
            )
        tick = int(features['mode_look_memory']['tick'], 16) & ~1

        def set_combo(c):
            fx.set(plut['state_offset'], c['plut'])
            fx.set(plut['state_offset'] + 64, c['strength'])
            fx.set(np3['state_offset'], c['np3'])
            fx.set(grain['state_offset'], c['grain'][0])
            fx.set(grain['strength_offset'], c['grain'][1])
            fx.set(grain['nef_offset'], c['grain'][2])
            fx.set(soft['state_offset'], c['soft'][0])
            fx.set(soft['level_offset'], c['soft'][1])

        def get_combo():
            return (
                fx.word(plut['state_offset']),
                fx.word(plut['state_offset'] + 64),
                fx.word(np3['state_offset']),
                fx.word(grain['state_offset']),
                fx.word(grain['strength_offset']),
                fx.word(grain['nef_offset']),
                fx.word(soft['state_offset']),
                fx.word(soft['level_offset']),
            )

        def expect(c):
            return (c['plut'], c['strength'], c['np3'], *c['grain'], *c['soft'])

        props[0x1901] = M
        set_combo(COMBOS[M])
        fx.call(tick)
        self.assertEqual(fx.word(state_off + mlm.SLOTS + 4 * M), combo_word(COMBOS[M]))
        props[0x1901] = A
        fx.call(tick)
        set_combo(COMBOS[A])
        props[0x1901] = S
        fx.call(tick)
        props[0x1901] = U1
        fx.call(tick)
        props[0x1901] = M
        preview.clear()
        fx.call(tick)
        self.assertEqual(get_combo(), expect(COMBOS[M]))
        self.assertEqual(preview, [('np3', 0, 0), ('lut', COMBOS[M]['plut'], 0)])
        records = unpack_config(fx.files[CFG_CAMERA_PATH])
        self.assertTrue({mlm.TAG_WML0, mlm.TAG_WML1, mlm.TAG_WML2} <= set(records))

        # Picker callback rollback + UI_SAVING + RESULT=8 when cfg_write fails.
        pick_fn = int(control['functions']['modelook_pick'], 16) & ~1
        cfg_write_fn = int(features['menu_framework']['functions']['cfg_write'], 16) & ~1
        show_err_fn = int(features['menu_framework']['functions']['show_error'], 16) & ~1
        fx.set(state_off + mlm.ENABLED, 0)
        fx.set(state_off + mlm.UI_SAVING, 0)
        fx.set(RESULT, 0)
        errors = []
        h_cw = u.hook_add(
            UC_HOOK_CODE,
            lambda uc, a, s, d: (
                uc.reg_write(UC_ARM_REG_R0, 0),
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR)),
            ),
            begin=cfg_write_fn,
            end=cfg_write_fn,
        )
        h_se = u.hook_add(
            UC_HOOK_CODE,
            lambda uc, a, s, d: (
                errors.append(fx.word(RESULT)),
                uc.reg_write(UC_ARM_REG_R0, 0),
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR)),
            ),
            begin=show_err_fn,
            end=show_err_fn,
        )
        try:
            self.assertEqual(fx.call(pick_fn, (1, 0)), 0)
        finally:
            u.hook_del(h_cw)
            u.hook_del(h_se)
        self.assertEqual(fx.word(state_off + mlm.ENABLED), 0)
        self.assertEqual(fx.word(state_off + mlm.UI_SAVING), 0)
        self.assertEqual(errors, [8])


if __name__ == '__main__':
    unittest.main()
