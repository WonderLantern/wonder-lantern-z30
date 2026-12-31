# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unit tests and Unicorn emulation for the Tone mode (SDR / HLG / N-Log) feature."""

import struct
import unittest
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R12,
    UC_ARM_REG_SP,
)

from z30_extensions import card
from z30_extensions.build import FULL_FEATURES, MENU_FEATURES, PRESETS, build, resolve_presets
from z30_extensions.container import extract_eg
from z30_extensions.features.menu.layout import NATIVE_MENUS
from z30_extensions.features.menu.text import TRANSLATIONS
from z30_extensions.features.video import tone_mode, tone_mode_ui
from z30_extensions.platform.fonts import HANS_FONT, HANT_FONT, missing_glyphs

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
SIM_BASE = 0xC2DB0000
STACK = 0xD0000000
STATE_ADDR = 0xD0010000
OBJ_ADDR = 0xD0020000
JOB0_ADDR = 0xD0021000
CTX_ADDR = 0xD0022000


class ToneModeBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SOURCE.exists():
            raise unittest.SkipTest('Z_30_0120.bin not available')
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)

    def test_preset_and_menu_metadata(self):
        self.assertIn('tone-mode', PRESETS)
        self.assertIn('tone-mode', FULL_FEATURES)
        self.assertIn('tone-mode', MENU_FEATURES)
        self.assertEqual(resolve_presets(['tone-mode']), (['tone-mode'], ['tone-mode']))
        self.assertEqual(tone_mode_ui.PAGE_INDEX, 1002)
        self.assertEqual(tone_mode_ui.MAGIC, 0x314D5457)
        self.assertIn('tonemode', dict((m[0], m[3]) for m in NATIVE_MENUS)['movie'])
        zh_s, zh_t = TRANSLATIONS['Tone mode']
        self.assertEqual(missing_glyphs(zh_s, HANS_FONT), '')
        self.assertEqual(missing_glyphs(zh_t, HANT_FONT), '')
        for label in tone_mode_ui.LABELS:
            self.assertTrue(label.isascii())

    def test_flash_restores_tone_outside_the_mipu_hooks(self):
        _, report = build(self.eg, ['tone-mode'], card=False, menu_tab=True)
        self.assertIn('imu_hook', report['features'])
        self.assertLess(report['features']['tone_mode']['last_sel_offset'], tone_mode_ui.PAGE.state_bytes)

    def test_nlog_trial_mutual_exclusion(self):
        with self.assertRaises(ValueError):
            build(
                self.eg,
                ['tone-mode'],
                card=True,
                menu_tab=True,
                resident=self.resident.symbols,
                tail_base=card.LINK_BASE,
                nlog_trial='v9',
            )
        plan, report = build(
            self.eg,
            ['full'],
            card=True,
            menu_tab=True,
            resident=self.resident.symbols,
            tail_base=card.LINK_BASE,
            nlog_trial='v9',
        )
        self.assertNotIn('tone-mode', report['enabled_features'])
        self.assertIn('nlog_trial', plan.features)

    def test_card_dual_menu_and_relocation(self):
        patch, report = card.build_card(self.eg, ['full'], self.resident, menu_tab=True, ready_banner=True)
        p1, r1 = build(
            self.eg, ['full'], card=True, menu_tab=True, resident=self.resident.symbols, tail_base=card.LINK_BASE
        )
        p2, r2 = build(self.eg, ['full'], card=True, menu_tab=True, resident=self.resident.symbols, tail_base=SIM_BASE)
        self.assertIn('tone_mode_control', p1.features)
        self.assertIn('tone_mode', p1.features)
        self.assertEqual(p1.features['tone_mode_control']['page_index'], 1002)
        self.assertEqual(p1.features['tone_mode_control']['settings_file'], 'Z30/WL.CFG (tag WTM1)')
        self.assertGreater(len(card.pack(patch)), 1_000_000)

        # Present in both stock Movie Shooting Menu and Extensions > Video category
        movie_rows = [row['key'] for row in r1['features']['menu_framework']['native_rows']['movie']['rows']]
        self.assertIn('tonemode', movie_rows)
        video_members = r1['features']['menu_framework']['category_pages']['video']['members']
        self.assertIn('tonemode', video_members)

        # Only code relocates. The runtime selector lives in menu RAM even on flash.
        delta = SIM_BASE - card.LINK_BASE
        for p in (p1, p2):
            self.assertEqual(p.features['tone_mode']['last_sel_offset'], 12)
        self.assertEqual(
            int(p2.features['tone_mode']['job_prep'], 16) - int(p1.features['tone_mode']['job_prep'], 16), delta
        )
        self.assertEqual(
            int(p2.features['tone_mode']['mipu_tbl'], 16) - int(p1.features['tone_mode']['mipu_tbl'], 16), delta
        )


class ToneModeUnicornTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SOURCE.exists():
            raise unittest.SkipTest('Z_30_0120.bin not available')
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.plan, cls.report = build(
            cls.eg, ['tone-mode'], card=True, menu_tab=True, resident=cls.resident.symbols, tail_base=SIM_BASE
        )
        cls.info = cls.plan.features['tone_mode']
        cls.tail = bytes(cls.plan.tail)
        cls.tail_end = (SIM_BASE + len(cls.tail) + 0xFFF) & ~0xFFF

    def _new_uc(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(SIM_BASE, self.tail_end - SIM_BASE)
        uc.mem_write(SIM_BASE, self.tail)
        uc.mem_map(tone_mode.SHOOT_MOVIE & ~4095, 4096)
        uc.mem_map(tone_mode.MOVIE_MODE_RAM & ~0xFFF, 0x2000)
        uc.mem_map(0x10139000, 0x2000)
        uc.mem_map(0x101C0000, 0x2000)
        uc.mem_map(STACK - 0x4000, 0x8000)
        uc.mem_map(STATE_ADDR, 0x1000)
        uc.mem_map(OBJ_ADDR, 0x4000)
        # Stub out resume targets with bx lr so emu_start stops cleanly at return address
        uc.mem_write(tone_mode.JOB_PREP_RESUME, b'\x70\x47')
        uc.mem_write(tone_mode.MIPU_TBL_RESUME, b'\x70\x47')
        return uc

    def _run_hook1(self, uc, movie_mode, choice, state_valid=True, job0_valid=True):
        uc.mem_write(tone_mode.SHOOT_MOVIE, bytes([movie_mode == 2]))
        uc.mem_write(tone_mode.MOVIE_MODE_RAM, struct.pack('<I', 2 if movie_mode == 1 else movie_mode))
        uc.mem_write(STATE_ADDR, struct.pack('<I', choice))
        # tonemode_get is inside the tail; stub it directly to return STATE_ADDR or 0
        # and flush Unicorn's TB cache after rewriting instructions at the same address.
        getter = int(self.info['tonemode_get'], 16) & ~1
        if state_valid:
            stub = struct.pack('<HH', 0x4800, 0x4770) + struct.pack('<I', STATE_ADDR)  # ldr r0,[pc]; bx lr
        else:
            stub = struct.pack('<HH', 0x2000, 0x4770)  # movs r0,#0; bx lr
        uc.mem_write(getter, stub)
        uc.ctl_remove_cache(getter, getter + 8)
        # obj[0] = job0 ptr, obj[0x20] = out_ptr (JOB0_ADDR + 0x200)
        out_ptr = JOB0_ADDR + 0x200
        uc.mem_write(OBJ_ADDR, struct.pack('<I', JOB0_ADDR if job0_valid else 0))
        uc.mem_write(OBJ_ADDR + 0x20, struct.pack('<I', out_ptr))
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, 0x100A8001)
        uc.reg_write(UC_ARM_REG_R0, OBJ_ADDR)
        uc.reg_write(UC_ARM_REG_R1, 0x11112222)
        uc.reg_write(UC_ARM_REG_R2, 0x33334444)
        uc.reg_write(UC_ARM_REG_R3, 0x55556666)
        uc.reg_write(UC_ARM_REG_R12, 0x77778888)
        uc.emu_start(int(self.info['job_prep'], 16), tone_mode.JOB_PREP_RESUME)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), OBJ_ADDR)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R1), 0x11112222)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R2), 0x33334444)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R4), out_ptr)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R5), OBJ_ADDR)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R12), 0x77778888)
        self.assertEqual(uc.reg_read(UC_ARM_REG_LR), 0x100A8001)
        return uc.mem_read(JOB0_ADDR + 0x7B, 1)[0]

    def _run_hook2(self, uc, movie_mode, choice, state_valid=True, init_flags=0x0502):
        uc.mem_write(tone_mode.SHOOT_MOVIE, bytes([movie_mode == 2]))
        uc.mem_write(tone_mode.MOVIE_MODE_RAM, struct.pack('<I', 2 if movie_mode == 1 else movie_mode))
        uc.mem_write(STATE_ADDR, struct.pack('<I', choice))
        getter = int(self.info['tonemode_get'], 16) & ~1
        if state_valid:
            stub = struct.pack('<HH', 0x4800, 0x4770) + struct.pack('<I', STATE_ADDR)
        else:
            stub = struct.pack('<HH', 0x2000, 0x4770)
        uc.mem_write(getter, stub)
        uc.ctl_remove_cache(getter, getter + 8)
        uc.mem_write(OBJ_ADDR + 0x28, struct.pack('<I', CTX_ADDR))
        uc.mem_write(OBJ_ADDR + 0x14, struct.pack('<H', init_flags))
        uc.mem_write(CTX_ADDR + 8, b'\x09')  # sentinel
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, 0x101C0001)
        uc.reg_write(UC_ARM_REG_R0, OBJ_ADDR)
        uc.reg_write(UC_ARM_REG_R1, 0xAAAA1111)
        uc.reg_write(UC_ARM_REG_R2, 0xBBBB2222)
        uc.reg_write(UC_ARM_REG_R12, 0xCCCC3333)
        uc.emu_start(int(self.info['mipu_tbl'], 16), tone_mode.MIPU_TBL_RESUME)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), CTX_ADDR)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R1), 0xAAAA1111)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R2), 0xBBBB2222)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R3), OBJ_ADDR + 0xA4)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R4), OBJ_ADDR)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R12), 0xCCCC3333)
        self.assertEqual(uc.reg_read(UC_ARM_REG_LR), 0x101C0001)
        ctx8 = uc.mem_read(CTX_ADDR + 8, 1)[0]
        flags = struct.unpack('<H', uc.mem_read(OBJ_ADDR + 0x14, 2))[0]
        last_sel = struct.unpack('<I', uc.mem_read(STATE_ADDR + self.info['last_sel_offset'], 4))[0]
        return ctx8, flags, last_sel

    def test_exit_movie_clears_reused_job_and_rebuilds_sdr_once(self):
        for choice in (1, 2):
            uc = self._new_uc()
            self.assertEqual(self._run_hook1(uc, 2, choice), 1)
            self.assertEqual(self._run_hook2(uc, 2, choice), (3 - choice, 1, 3 - choice))
            self.assertEqual(self._run_hook1(uc, 1, choice), 0)
            self.assertEqual(self._run_hook2(uc, 1, choice), (0, 1, 0))
            self.assertEqual(self._run_hook2(uc, 1, choice), (9, 0x0502, 0))
            self.assertEqual(self._run_hook1(uc, 2, choice), 1)
            self.assertEqual(self._run_hook1(uc, 2, 0), 0)

    def test_hook1_and_hook2_transitions(self):
        uc = self._new_uc()
        # Photo mode: untouched even if N-Log selected
        self.assertEqual(self._run_hook1(uc, movie_mode=1, choice=2), 0)
        self.assertEqual(self._run_hook2(uc, movie_mode=1, choice=2), (9, 0x0502, 0))
        # Movie mode, uninitialized state: untouched
        self.assertEqual(self._run_hook1(uc, movie_mode=2, choice=2, state_valid=False), 0)
        self.assertEqual(self._run_hook2(uc, movie_mode=2, choice=2, state_valid=False), (9, 0x0502, 0))
        # Movie mode, SDR with last_sel == 0: 100% stock untouched
        self.assertEqual(self._run_hook1(uc, movie_mode=2, choice=0), 0)
        self.assertEqual(self._run_hook2(uc, movie_mode=2, choice=0), (9, 0x0502, 0))
        # Movie mode, HLG (UI 1 -> MIPU selector 2)
        self.assertEqual(self._run_hook1(uc, movie_mode=2, choice=1), 1)
        self.assertEqual(self._run_hook2(uc, movie_mode=2, choice=1), (2, 0x0001, 2))
        # Movie mode, N-Log (UI 2 -> MIPU selector 1)
        self.assertEqual(self._run_hook1(uc, movie_mode=2, choice=2), 1)
        self.assertEqual(self._run_hook2(uc, movie_mode=2, choice=2), (1, 0x0001, 1))
        # Transition back N-Log -> SDR: forces one clean rebuild to selector 0
        self.assertEqual(self._run_hook1(uc, movie_mode=2, choice=0), 0)
        self.assertEqual(self._run_hook2(uc, movie_mode=2, choice=0), (0, 0x0001, 0))
        # Subsequent SDR call: stock untouched again
        self.assertEqual(self._run_hook2(uc, movie_mode=2, choice=0), (9, 0x0502, 0))
