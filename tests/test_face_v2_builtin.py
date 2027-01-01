# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Tests for unified built-in FaceNetV2 + EyeNet (face-v2) & BirdNet + BirdEyeNet (bird-v1)."""

import json
import os
import shutil
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
FACE = ROOT / 'research' / 'detect' / 'face'
INJECT1 = FACE / 'data' / 'inject1'
RAW1 = FACE / 'data' / 'results' / 'raw1.npz'
RUNS = FACE / 'runs'
BIRD_RUNS = ROOT / 'research' / 'detect' / 'bird' / 'runs'

try:
    import numpy as np
    from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_SP,
    )
except ImportError:  # pragma: no cover
    np = Uc = None


def _align(x, n=0x1000):
    return (x + n - 1) & ~(n - 1)


class BirdIntervalTest(unittest.TestCase):
    def test_missing_inputs_are_not_offered(self):
        from z30_extensions.cli import available_presets
        from z30_extensions.features.photo import face_v2

        with patch.object(face_v2, 'DEFAULT_MODELS', (ROOT / 'missing.qnn',)):
            self.assertNotIn('face-v2', available_presets())
            with self.assertRaisesRegex(ValueError, 'missing.qnn'):
                face_v2.check_presets(['full', 'face-v2'])
        with (
            patch.object(face_v2, 'DEFAULT_MODELS', (Path(__file__),)),
            patch.object(face_v2, '_find_tool_dirs', side_effect=FileNotFoundError('arm-none-eabi-gcc')),
        ):
            self.assertNotIn('face-v2', available_presets())
            self.assertIn('full', available_presets())
            with self.assertRaisesRegex(ValueError, 'arm-none-eabi-gcc'):
                face_v2.check_presets('face-v2')

    def test_hybrid_requires_isolated_flow_worker(self):
        from z30_extensions.features.photo import face_v2

        plan = SimpleNamespace(card=True)
        for face, interval, model in ((True, 1, 'flow'), (False, 2, 'flow'), (False, 1, '1')):
            with (
                self.subTest(face=face, interval=interval, model=model),
                patch.dict(os.environ, WL_BIRD_320=model),
                self.assertRaisesRegex(ValueError, 'Hybrid tracking'),
            ):
                face_v2.add(plan, face=face, bird=True, bird_every=interval, bird_hybrid=True)

    def test_bird_interval_controls_only_bird_submission(self):
        from z30_extensions.features.photo import face_v2

        for interval in (1, 2, 4):
            with self.subTest(interval=interval):
                plan = Mock(card=True, facev2_choice=1, birdv1_choice=1, address=0x20000000, features={})
                plan.alloc.return_value = 0x20000000
                with (
                    patch.dict(os.environ, WL_BIRD_320='0'),
                    patch.object(face_v2, '_read_blobs', side_effect=[[b'F'] * 4, [b'B'] * 2]),
                    patch.object(face_v2, 'build_blob', return_value=b'code') as build,
                    patch.object(face_v2, '_install_hooks', return_value={}),
                    patch.object(face_v2, 'assemble', return_value=b''),
                ):
                    face_v2.add(plan, bird=True, bird_every=interval)
                expected = () if interval == 4 else (f'-DBIRD_EVERY_DEFAULT={interval}',)
                build.assert_called_once_with(*expected)
                self.assertEqual(plan.features['bird_v1']['every_default'], interval)
                self.assertEqual(plan.features['bird_v1']['sure_default'], 2)
                self.assertEqual(plan.features['face_v2']['every_default'], 4)

    def test_reject_invalid_or_unapplied_interval(self):
        from z30_extensions.features.photo import face_v2

        plan = SimpleNamespace(card=True)
        for interval in (True, 0, -1, 1.0, '2', 3, 8):
            with self.subTest(interval=interval), self.assertRaisesRegex(ValueError, 'bird_every'):
                face_v2.add(plan, bird=True, bird_every=interval)
        for args in ({'bird': False}, {'bird': True, 'blob': b'prebuilt'}):
            with self.assertRaisesRegex(ValueError, 'compiling'):
                face_v2.add(plan, **args, bird_every=2)


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc') and shutil.which('sh'), 'needs Unicorn and Arm GCC')
class DetectorStartup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.features.photo import face_v2

        cls.code = face_v2.build_blob()

    def start(self, fault):
        # Synthetic headers reach the worker boundary without distributing any weights.
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        entry, cfg, cell, bird, eye = 0x20000000, 0x20100000, 0x20100100, 0x20100200, 0x20100300
        stop = 0x20101000
        u.mem_map(entry, 0x200000)
        u.mem_map(0x10000000, 0x300000)
        u.mem_map(0xC4000000, 0x400000)
        u.mem_write(entry, self.code)
        u.mem_write(cfg, struct.pack('<9I', cell, 0, 0, 0, 0, 0, 0, bird, 0 if fault == 'missing' else eye))
        u.mem_write(bird, struct.pack('<4I', 0x324E4E51, 100, 1, 226369 if fault == 'arena' else 226368))
        u.mem_write(bird + 44, struct.pack('<2I', 32 * 48 * 12, 16 * 24 * 12))
        u.mem_write(bird + 70, struct.pack('<5H', 12, 0, 0, 8, 12))
        u.mem_write(eye, struct.pack('<4I', 0 if fault == 'invalid' else 0x314E4E51, 100, 1, 25280))
        u.mem_write(eye + 44, struct.pack('<I', 288))
        blocks, freed, tasks = [], [], []

        def service(uc, address, *_):
            arg = uc.reg_read(UC_ARM_REG_R0)
            result = 0
            if address == 0x10211F4C:
                if not (fault == 'pool' and blocks):
                    result = 0xC4000008 + len(blocks) * 0x200000  # deliberately unaligned
                    blocks.append(result)
            elif address == 0x10211F5E:
                freed.append(arg)
            elif address == 0x10219876:
                tasks.append('build')
                uc.mem_write(arg, struct.pack('<I', int(fault != 'id')))
                result = int(fault == 'build')
            else:
                tasks.append('start')
                result = int(fault == 'start')
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for address in (0x10211F4C, 0x10211F5E, 0x10219876, 0x10199CD6):
            u.hook_add(UC_HOOK_CODE, service, begin=address, end=address)
        u.reg_write(UC_ARM_REG_R0, cfg)
        u.reg_write(UC_ARM_REG_SP, 0x201F0000)
        u.reg_write(UC_ARM_REG_LR, stop | 1)
        u.emu_start(entry | 1, stop, count=2000000)
        self.assertEqual(u.reg_read(UC_ARM_REG_PC), stop)
        self.assertEqual(u.reg_read(UC_ARM_REG_R0), int(not fault))
        self.assertEqual(u.mem_read(cell, 4) != bytes(4), not fault)
        self.assertCountEqual(freed, blocks if fault else [])
        return tasks

    def test_unusable_bird_model_never_starts_worker(self):
        for fault in ('missing', 'arena', 'invalid', 'pool'):
            with self.subTest(fault=fault):
                self.assertEqual(self.start(fault), [])

    def test_task_failures_free_both_raw_allocations(self):
        for fault in ('build', 'id', 'start', None):
            with self.subTest(fault=fault):
                self.assertEqual(self.start(fault), ['build'] if fault in ('build', 'id') else ['build', 'start'])


def _write_real_z30_block(uc, block_addr, frame_addr, w_det, h_det, space_addr):
    """Populate real Z30 coprocessor command block layout (0x100AD0CA)."""
    win_addr = frame_addr + 32 + ((256 - h_det) // 2) * 384
    uc.mem_write(block_addr, bytes(0xEC))
    uc.mem_write(block_addr + 0x04, struct.pack('<I', win_addr))
    uc.mem_write(block_addr + 0x10, struct.pack('<I', 384))
    uc.mem_write(block_addr + 0x18, struct.pack('<I', h_det))
    uc.mem_write(block_addr + 0x1C, struct.pack('<I', w_det))
    uc.mem_write(block_addr + 0xC4, struct.pack('<I', space_addr))


@unittest.skipUnless(
    SOURCE.exists()
    and (RUNS / 'v2_9m' / 'face.qnn').exists()
    and (RUNS / 'v2_9m' / 'fusion.bin').exists()
    and (RUNS / 'v2_9m' / 'chooser.bin').exists()
    and (RUNS / 'eye_e16' / 'eye.qnn').exists(),
    'needs Z_30_0120.bin and exported v2_9m/eye_e16 weights',
)
class FaceV2BuiltinBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg

        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)

    def test_full_card_build_and_restore(self):
        from z30_extensions import card
        from z30_extensions.features.modules.face_hook import FACE_CELL

        patch, report = card.build_card(
            self.eg,
            ['full', 'face-v2'],
            self.resident,
            menu_tab=True,
            ready_banner=True,
        )
        self.assertEqual(self.resident.identity, 0x6926A9DF)
        self.assertEqual(patch.resident_id, 0x6926A9DF)
        blob = card.pack(patch)
        self.assertGreater(len(blob), 1_000_000)

        restore_lines = card._restore_check(self.eg, self.resident, patch, (), True)
        self.assertTrue(restore_lines)

        feats = report['features']
        for key in ('face_v2', 'face_v2_control', 'live_photo', 'open_gate', 'tracking3d', 'skin_soften'):
            self.assertIn(key, feats, f'missing feature {key}')
        fv2 = feats['face_v2']
        self.assertEqual(fv2['every_default'], 4)
        self.assertEqual(fv2['eye_max'], 1)
        self.assertNotEqual(int(fv2['hooks']['cell'], 16), FACE_CELL)
        self.assertEqual(feats['face_v2_control']['default'], 'ON')
        self.assertEqual(feats['face_v2_control']['page_index'], 1000)

    @unittest.skipUnless(
        (BIRD_RUNS / 'b7m' / 'bird.qnn').exists() and (BIRD_RUNS / 'be24' / 'bird_eye.qnn').exists(),
        'needs exported b7m/be24 QNN files',
    )
    def test_full_card_build_face_and_bird_restore(self):
        from z30_extensions import card
        from z30_extensions.features.modules.face_hook import FACE_CELL

        patch, report = card.build_card(
            self.eg,
            ['full', 'face-v2', 'bird-v1'],
            self.resident,
            menu_tab=True,
            ready_banner=True,
        )
        self.assertEqual(self.resident.identity, 0x6926A9DF)
        self.assertEqual(patch.resident_id, 0x6926A9DF)
        restore_lines = card._restore_check(self.eg, self.resident, patch, (), True)
        self.assertTrue(restore_lines)

        feats = report['features']
        for key in ('face_v2', 'face_v2_control', 'bird_v1', 'bird_v1_control', 'live_photo', 'open_gate'):
            self.assertIn(key, feats, f'missing feature {key}')
        self.assertEqual(feats['face_v2']['hooks']['cell'], feats['bird_v1']['hooks']['cell'])
        self.assertNotEqual(int(feats['bird_v1']['hooks']['cell'], 16), FACE_CELL)
        self.assertEqual(feats['bird_v1_control']['default'], 'OFF')
        self.assertEqual(feats['bird_v1_control']['page_index'], 1001)
        photo_rows = [r['key'] for r in feats['menu_framework']['native_rows']['photo']['rows']]
        self.assertIn('birdv1', photo_rows)


@unittest.skipUnless(
    np is not None
    and Uc is not None
    and SOURCE.exists()
    and (RUNS / 'v2_9m' / 'face.qnn').exists()
    and (RUNS / 'eye_e16' / 'eye.qnn').exists()
    and (BIRD_RUNS / 'b7m' / 'bird.qnn').exists()
    and (BIRD_RUNS / 'be24' / 'bird_eye.qnn').exists()
    and RAW1.exists()
    and (INJECT1 / 'pictures.npy').exists(),
    'needs numpy, unicorn, Z_30_0120.bin, inject1, and exported v2_9m/eye_e16/b7m/be24 weights',
)
class FaceV2BuiltinUnicornTest(unittest.TestCase):
    def _setup_uc(self, pic, w_det, h_det, raw_cands=b''):
        from z30_extensions.container import extract_eg
        from z30_extensions.features.photo import face_v2

        eg = extract_eg(SOURCE.read_bytes())
        variant = os.environ.get('WL_BIRD_320')
        flags = ['-DBIRD_320'] if variant in ('1', 'targeted') else []
        if variant == 'targeted':
            flags.append('-DBIRD_TARGETED')
        blob = face_v2.build_blob(*flags)
        face_models = [p.read_bytes() for p in face_v2.DEFAULT_MODELS]
        root = BIRD_RUNS.parent / 'runs_v2/local01/full'
        pair = (root / 'b7m_320/bird.qnn', root / 'be24/bird_eye.qnn') if flags else face_v2.DEFAULT_BIRD_MODELS
        bird_models = [p.read_bytes() for p in pair]

        eg_base = 0x10020000
        eg_end = _align(eg_base + len(eg))
        mod_base = 0x20000000
        work_ptr_addr = 0xC18087D0
        work_area = 0xC3000000
        frame_addr = work_area + 0x1000
        space_addr = work_area + 0x40000
        block_addr = work_area + 0x80000
        ctx_addr = work_area + 0x90000
        heap_base = 0xC4000000
        heap_size = 0x00400000
        stack_top = 0xC5000000
        stop_addr = 0x00F00000
        stub_base = 0x00F10000

        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(eg_base, eg_end - eg_base)
        uc.mem_write(eg_base, eg)
        uc.mem_map(mod_base, 0x00200000)
        uc.mem_map(0xC1800000, 0x00100000)
        uc.mem_map(work_area, 0x00100000)
        uc.mem_map(heap_base, heap_size)
        uc.mem_map(stack_top - 0x20000, 0x20000)
        uc.mem_map(stop_addr, 0x20000)

        off = 0
        code_addr = mod_base + off
        uc.mem_write(code_addr, blob)
        off = _align(off + len(blob), 32)
        f_addrs = []
        for b in face_models:
            a = mod_base + off
            uc.mem_write(a, b)
            f_addrs.append(a)
            off = _align(off + len(b), 32)
        b_addrs = []
        for b in bird_models:
            a = mod_base + off
            uc.mem_write(a, b)
            b_addrs.append(a)
            off = _align(off + len(b), 32)
        cell_addr = mod_base + off
        off += 32  # callback and optional Flow diagnostics
        cfg_addr = mod_base + off
        off += 36

        stub_face_choice = stub_base + 0x00
        stub_bird_choice = stub_base + 0x04
        for a in (stub_face_choice, stub_bird_choice, stop_addr):
            uc.mem_write(a, bytes.fromhex('7047'))

        POOL_ALLOC = 0x10211F4C
        SLEEP_MS = 0x1021994A
        TASK_BUILD = 0x10219876
        TASK_START = 0x10199CD6
        TIME_ADDR = 0x101D8300

        state = dict(
            heap_ptr=heap_base,
            task_entry=0,
            face_val=0,
            bird_val=0,
            face_calls=0,
            bird_calls=0,
            tick_us=1000,
        )

        def on_code(u, addr, size, user):
            if addr == POOL_ALLOC:
                sz = u.reg_read(UC_ARM_REG_R0)
                p = _align(state['heap_ptr'], 64)
                if p + sz <= heap_base + heap_size:
                    state['heap_ptr'] = p + sz
                    u.reg_write(UC_ARM_REG_R0, p)
                else:
                    u.reg_write(UC_ARM_REG_R0, 0)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            elif addr == TASK_BUILD:
                task_p = u.reg_read(UC_ARM_REG_R0)
                state['task_entry'] = u.reg_read(UC_ARM_REG_R1)
                u.mem_write(task_p, struct.pack('<I', 1))
                u.reg_write(UC_ARM_REG_R0, 0)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            elif addr == TASK_START:
                u.reg_write(UC_ARM_REG_R0, 0)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            elif addr == SLEEP_MS:
                u.reg_write(UC_ARM_REG_R0, 0)
                u.emu_stop()
            elif addr == stub_face_choice:
                state['face_calls'] += 1
                u.reg_write(UC_ARM_REG_R0, state['face_val'])
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            elif addr == stub_bird_choice:
                state['bird_calls'] += 1
                u.reg_write(UC_ARM_REG_R0, state['bird_val'])
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            elif addr == TIME_ADDR:
                state['tick_us'] += 100
                u.mem_write(u.reg_read(UC_ARM_REG_R0), struct.pack('<Q', state['tick_us']))
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        for addr in (POOL_ALLOC, TASK_BUILD, TASK_START, SLEEP_MS, stub_face_choice, stub_bird_choice, TIME_ADDR):
            uc.hook_add(UC_HOOK_CODE, on_code, begin=addr, end=addr + 2)

        def call(addr, r0=0, r1=0, r2=0, r3=0):
            uc.reg_write(UC_ARM_REG_SP, stack_top - 0x100)
            uc.reg_write(UC_ARM_REG_R0, r0)
            uc.reg_write(UC_ARM_REG_R1, r1)
            uc.reg_write(UC_ARM_REG_R2, r2)
            uc.reg_write(UC_ARM_REG_R3, r3)
            uc.reg_write(UC_ARM_REG_LR, stop_addr | 1)
            uc.emu_start(addr | 1, stop_addr, count=200_000_000)
            return uc.reg_read(UC_ARM_REG_R0)

        def run_task_once():
            uc.reg_write(UC_ARM_REG_SP, stack_top - 0x4000)
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_LR, stop_addr | 1)
            uc.emu_start(state['task_entry'] | 1, stop_addr, count=200_000_000)

        uc.mem_write(work_ptr_addr, struct.pack('<I', work_area))
        uc.mem_write(frame_addr, pic)
        _write_real_z30_block(uc, block_addr, frame_addr, w_det, h_det, space_addr)
        if raw_cands:
            n_raw_c = len(raw_cands) // 8
            uc.mem_write(space_addr + 0x1B8, struct.pack('<I', n_raw_c))
            uc.mem_write((space_addr + 0x2CF) & ~0xFF, raw_cands)
        uc.mem_write(
            cfg_addr, struct.pack('<9I', cell_addr, stub_face_choice | 1, *f_addrs, stub_bird_choice | 1, *b_addrs)
        )
        uc.mem_write(cell_addr, bytes(32))
        ok = call(code_addr, cfg_addr)
        self.assertEqual(ok, 1)
        mb_fn = struct.unpack('<I', uc.mem_read(cell_addr, 4))[0]
        self.assertTrue(mb_fn & 1)
        self.assertLess(state['heap_ptr'] - heap_base, 1_100_000)
        return uc, mb_fn & ~1, block_addr, ctx_addr, state, call, run_task_once

    def _load_face_frame(self):
        sys.path[:0] = [str(FACE), str(FACE.parent)]
        try:
            import inject_test as it

            raw_np = np.load(RAW1)['raw']
            pics = np.load(INJECT1 / 'pictures.npy', mmap_mode='r')
            truth = json.loads((INJECT1 / 'truth.json').read_text())
            results = [[it.parse(r.tobytes()) for r in frames] for frames in raw_np]
            _, truths, _, stocks, kept = it.prepare(pics, truth, results)
            idx = (
                100
                if len(kept) > 100 and len(stocks[100]) == 0 and len(truths[100]) >= 1
                else next(i for i, (s, tr) in enumerate(zip(stocks, truths)) if len(s) == 0 and len(tr) >= 1)
            )
            idx = kept[idx]
            pic = pics[idx].tobytes()
            raw_bytes = raw_np[idx, -1].tobytes()
            (shape,) = struct.unpack_from('<I', raw_bytes, 16)
            w_det, h_det = shape & 0xFFFF, shape >> 16
            ok_raw, n_raw = struct.unpack_from('<2I', raw_bytes, 192)
            raw_cands = raw_bytes[192 + 32 : 192 + 32 + 8 * n_raw] if ok_raw == 1 else b''
            return pic, w_det, h_det, raw_cands
        finally:
            for p in (str(FACE), str(FACE.parent)):
                if p in sys.path:
                    sys.path.remove(p)

    def test_unicorn_face_and_bird_modes(self):
        pic, w_det, h_det, raw_cands = self._load_face_frame()
        uc, mb_addr, block_addr, ctx_addr, state, call, run_task_once = self._setup_uc(pic, w_det, h_det, raw_cands)

        # 1. Both OFF: stock 0x9100 and 0x92C0 untouched.
        state['face_val'] = 0
        state['bird_val'] = 0
        uc.mem_write(ctx_addr, bytes(0x708))
        uc.mem_write(ctx_addr + 0x1C, struct.pack('<B', 1))
        call(mb_addr, 0x9100, block_addr, 0, 0)
        call(mb_addr, 0x1100, 0, 0, 1)
        call(mb_addr, ctx_addr, 0, 0, 3)
        call(mb_addr, ctx_addr, 0, 0, 2)
        self.assertEqual(struct.unpack('<I', uc.mem_read(ctx_addr + 0x1C4, 4))[0], 0)

        # 2. face-v2 ON, bird OFF: real Z30 block (+0x04/+0x10/+0x18/+0x1C) adds missed face + fills eyes.
        state['face_val'] = 1
        state['bird_val'] = 0
        added_any = eyes_filled_any = False
        for d in range(12):
            uc.mem_write(ctx_addr, bytes(0x708))
            uc.mem_write(ctx_addr + 0x1C, struct.pack('<B', 1))
            call(mb_addr, 0x9100, block_addr, 0, 0)
            if d in (0, 4, 8):
                run_task_once()
            call(mb_addr, 0x1100, 0, 0, 1)
            call(mb_addr, ctx_addr, 0, 0, 3)
            run_task_once()
            call(mb_addr, ctx_addr, 0, 0, 2)
            cnt = struct.unpack('<I', uc.mem_read(ctx_addr + 0x1C4, 4))[0]
            if cnt > 0:
                added_any = True
                for i in range(cnt):
                    entry = uc.mem_read(ctx_addr + 0x1C8 + i * 0x38, 0x38)
                    if struct.unpack_from('<H', entry, 0x2C)[0] or struct.unpack_from('<H', entry, 0x36)[0]:
                        eyes_filled_any = True
        self.assertTrue(added_any, 'expected v2_9m + chooser to add missed face using real Z30 block offsets')
        self.assertTrue(eyes_filled_any, 'expected eye_e16 to fill eyes on added face')

        # Disabling AF and then re-enabling it must not publish a previous
        # detection or cached eyes before the worker processes a new frame.
        for enabled in (0, 1):
            state['face_val'] = enabled
            uc.mem_write(ctx_addr, bytes(0x708))
            uc.mem_write(ctx_addr + 0x1C, bytes([1]))
            call(mb_addr, 0x9100, block_addr, 0, 0)
            call(mb_addr, 0x1100, 0, 0, 1)
            call(mb_addr, ctx_addr, 0, 0, 2)
            self.assertEqual(struct.unpack('<I', uc.mem_read(ctx_addr + 0x1C4, 4))[0], 0)

        # 3. Stock eyes are preserved when coprocessor already answered.
        uc.mem_write(ctx_addr, bytes(0x708))
        uc.mem_write(ctx_addr + 0x1C, struct.pack('<B', 1))
        stock_eye_tuple = (90, 50, 6, 6, 700, 110, 51, 6, 6, 650)
        uc.mem_write(ctx_addr + 0x1C4, struct.pack('<I', 1))
        uc.mem_write(ctx_addr + 0x1C8, struct.pack('<hhh', 110, 37, 56))
        uc.mem_write(ctx_addr + 0x1C8 + 0x24, struct.pack('<10H', *stock_eye_tuple))
        call(mb_addr, 0x9100, block_addr, 0, 0)
        call(mb_addr, 0x1100, 0, 0, 1)
        call(mb_addr, ctx_addr, 0, 0, 3)
        call(mb_addr, ctx_addr, 0, 0, 2)
        self.assertEqual(struct.unpack('<10H', uc.mem_read(ctx_addr + 0x1C8 + 0x24, 20)), stock_eye_tuple)

        # 4. bird_mode=1 (Animal+Bird) on 0x92C0: keeps existing stock animal entry & runs b7m+be24 without fault.
        state['bird_val'] = 1
        uc.mem_write(ctx_addr, bytes(0x708))
        uc.mem_write(ctx_addr + 0x1C, struct.pack('<B', 1))
        uc.mem_write(ctx_addr + 0x1C4, struct.pack('<I', 1))
        uc.mem_write(ctx_addr + 0x1C8, struct.pack('<hhh', 180, 120, 60))
        for d in range(5):
            call(mb_addr, 0x92C0, block_addr, 0, 0)
            if d == 3:
                run_task_once()
            call(mb_addr, ctx_addr, 0, 0, 2)
        self.assertGreaterEqual(struct.unpack('<I', uc.mem_read(ctx_addr + 0x1C4, 4))[0], 1)
        self.assertEqual(struct.unpack('<hhh', uc.mem_read(ctx_addr + 0x1C8, 6)), (180, 120, 60))

        # 5. bird_mode=2 (Bird only) on 0x9100: clears stock human entry so non-birds are suppressed.
        state['bird_val'] = 2
        uc.mem_write(ctx_addr, bytes(0x708))
        uc.mem_write(ctx_addr + 0x1C, struct.pack('<B', 1))
        uc.mem_write(ctx_addr + 0x1C4, struct.pack('<I', 1))
        uc.mem_write(ctx_addr + 0x1C8, struct.pack('<hhh', 110, 37, 56))
        call(mb_addr, 0x9100, block_addr, 0, 0)
        call(mb_addr, ctx_addr, 0, 0, 3)  # must NOT run face_fuse when bird_mode == 2
        call(mb_addr, ctx_addr, 0, 0, 2)  # clears stock human entry
        self.assertEqual(struct.unpack('<I', uc.mem_read(ctx_addr + 0x1C4, 4))[0], 0)


if __name__ == '__main__':
    unittest.main()
