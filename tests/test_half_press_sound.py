# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the release switch, AF gate, audio queue and both DMA hooks in Unicorn."""

import struct
import sys
import unittest
from pathlib import Path

from z30_extensions import sound_wav
from z30_extensions.build import build
from z30_extensions.features.menu.layout import (
    BUSY,
    CONFIG_MAGIC,
    ENABLED,
    HALF_BUFFER,
    LENGTH,
    PCM_OFFSET,
    PENDING,
    RESULT,
    SELECTED,
    VOLUME,
)
from z30_extensions.features.sound import half_press as hp
from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
HALF, FULL = 0x80000000, 0xC0000000
CUE, SHOT = 'A:\\SHUTTER\\HALF.WAV', 'A:\\SHUTTER.WAV'
AUDIO = 0xC21C0E28
try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_APSR,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R12,
    )
except ImportError:
    UC_HOOK_CODE = None


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.is_file(), 'needs Unicorn and Z_30_0120.bin')
class HalfPressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        from verify_sound_settings import Fixture
        from z30_extensions.container import extract_eg

        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'shutter-sound', menu_tab=True)
        cls.machine = Fixture

    def boot(self, half=1, full=0, files=None, initialize=True):
        if files is None:
            files = {
                CUE: sound_wav.encode_canonical_wav(struct.pack('<2h', 1200, -2400)),
                SHOT: sound_wav.encode_canonical_wav(struct.pack('<h', -800)),
            }
        if half is not None:
            files[CFG_CAMERA_PATH] = pack_config({CONFIG_MAGIC: (full, 0, 0, half)})
        self.props = {hp.AF_ACTIVATION: 1}
        fx = self.fx = self.machine(
            self.stock, self.image, self.report, files, properties=self.props, initialize=initialize
        )
        self.audio = []
        self.queued = []
        self.stops = 0
        self.stop_result = 1
        self.queue_result = 1
        self.freed = []
        for address in (
            hp.AF_MODE,
            hp.AF_ACTIVE,
            hp.RAW_SW0,
            hp.HALF_REQUEST,
            hp.AF_REQUEST,
            AUDIO,
            0xC237F680,
            0xC237E3E4,
        ):
            fx.map(address, 32)
        self.put(hp.PHOTO_BACKEND, 1)
        self.put(hp.VIEW_KIND, 0)
        fx.u.mem_write(hp.AF_MODE, b'\x02')

        def audio(u, address, size, data):
            r0, r1 = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            if address == 0x10096CA0:
                self.assertEqual(r0, 0x0418001E)
                record = bytes(u.mem_read(self.word(r1), 36))
                self.assertEqual(record[28], 18)
                self.assertEqual(struct.unpack_from('<I', record, 32)[0], fx.f['complete'])
                if not self.queue_result:
                    return fx.ret(0)
                u.mem_write(AUDIO, record)
                self.queued.append(record)
            elif address == 0x101DBA7C:
                self.stops += 1
                return fx.ret(self.stop_result)
            elif address == 0x10211F5E:
                self.freed.append(r0)
            else:
                self.audio.append(struct.unpack('<II', u.mem_read(r0, 8)))
            fx.ret(1)

        for addr in (0x10096CA0, 0x101DBA7C, 0x10211F5E, 0x1006B5F4, 0x1006B7B2):
            fx.u.hook_add(UC_HOOK_CODE, audio, begin=addr, end=addr)
        return fx

    def put(self, address, value):
        self.fx.u.mem_write(address, struct.pack('<I', value))

    def word(self, address):
        return int.from_bytes(self.fx.u.mem_read(address, 4), 'little')

    def key(self, sw):
        # Execute the whole original switch constructor through the patched entry.
        old = self.word(hp.RAW_SW0 + 0x3C)
        self.put(hp.RAW_SW0, sw)
        self.fx.call(hp.SITE)
        self.assertEqual(
            struct.unpack('<5I', self.fx.u.mem_read(hp.SW0, 20)), (sw, old, old ^ sw, sw & ~old, old & ~sw)
        )

    def frame(self, result, active=1):
        # Execute the stock writer, independently of the slower IMU task.
        # The input pointer lives at r4+0x144 and only a byte is copied.
        from native_runtime import RAM

        parent, data = RAM + 0x800, RAM + 0xA00
        self.put(parent + 0x144, data)
        u = self.fx.u
        u.mem_write(data + 0x4C, bytes([result]))
        u.reg_write(UC_ARM_REG_R4, parent)
        u.reg_write(UC_ARM_REG_R5, hp.AF_ACTIVE - 0xF60)
        u.reg_write(UC_ARM_REG_R0, active)
        self.fx.block(hp.AF_SITE, hp.AF_SITE + len(hp.AF_STOCK))

    def poll(self):
        self.fx.call(self.fx.f['half_tick'])

    def request(self, source=4, shutter=1):
        # Execute the real AF request window and stock mask OR. Properties
        # between these two blocks are outside this fixture.
        from native_runtime import RAM

        u = self.fx.u
        data = RAM + 0xB00
        self.put(hp.HALF_REQUEST, shutter)
        self.put(data, 0x3700 | source)
        u.reg_write(UC_ARM_REG_R4, data)
        u.reg_write(UC_ARM_REG_R5, 0)
        u.reg_write(UC_ARM_REG_R6, hp.AF_REQUEST)
        self.fx.block(hp.REQUEST_SITE, 0x100655B4)
        self.fx.call(0x100662CC, (hp.AF_REQUEST, source))

    def gates(self):
        return struct.unpack('<8H', self.fx.u.mem_read(self.fx.word(HALF_BUFFER) + hp.GATES.start, 16))

    def tick(self, result, active=1):
        self.frame(result, active)
        self.poll()

    def counts(self):
        return struct.unpack('<7H', self.fx.u.mem_read(self.fx.word(HALF_BUFFER) + hp.COUNTERS.start, 14))

    def complete(self, started=False):
        self.fx.call(self.fx.f['complete'], (0x04180022 if started else 0x04180023, AUDIO + 40))

    def check_pcm(self, state, length):
        self.fx.call(self.fx.f['config'])
        self.fx.call(self.fx.f['data'])
        self.assertEqual(self.audio[-2:], [(0x01010502, length), (state + PCM_OFFSET, length)])

    def test_default_old_and_invalid_records_do_not_arm(self):
        for value in (None, 0, 7, 0x601, 0x10001):
            with self.subTest(value=value):
                fx = self.boot(value)
                self.assertEqual(fx.word(HALF_BUFFER), 0)
                self.key(HALF)
                self.tick(2)
                self.assertFalse(self.queued)

    def test_flash_restores_from_the_imu_task_after_boot(self):
        fx = self.boot(initialize=False)
        self.key(HALF)
        self.key(0)
        self.assertFalse(fx.calls)
        self.put(hp.MS_CLOCK, hp.CREATE_AFTER_MS - 1)
        self.fx.u.mem_write(hp.UI_SERVICE_PHASE, b'\x01')
        self.tick(0, 0)
        self.assertFalse(fx.calls)
        self.put(hp.MS_CLOCK, hp.CREATE_AFTER_MS)
        self.tick(0, 0)
        fx.state = fx.call(fx.f['get'])
        self.assertTrue(fx.state and fx.word(HALF_BUFFER))
        self.key(HALF)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)

    def test_sound_only_card_polls_without_tracker_or_gyro(self):
        from z30_extensions.platform.z30_120 import BASE

        plan, report = build(
            self.stock,
            'shutter-sound',
            card=True,
            tail_base=0x20000000,
            menu_tab=True,
            resident=dict(cjk_font_table=0x10001000),
        )
        features = report['features']
        fn = features['shutter_sound']['functions']
        self.assertIn(hex(int(fn['half_tick'], 16) & ~1), features['imu_hook']['every_tick'])
        self.assertTrue(any(edit.name == 'Sound: physical shutter edges' for edit in plan.edits))
        self.assertTrue(any(BASE + e.offset == hp.AF_SITE and e.expected == hp.AF_STOCK for e in plan.edits))
        self.assertTrue(any(BASE + e.offset == hp.REQUEST_SITE and e.expected == hp.REQUEST_STOCK for e in plan.edits))

    def test_request_window_preserves_flags_registers_and_stock_stores(self):
        from native_runtime import RAM

        fx = self.boot()
        u = fx.u
        fx.calls.clear()
        self.put(hp.HALF_REQUEST, 1)
        self.put(hp.AF_REQUEST + 0x40, 0xFFFFFFFF)
        self.put(RAM + 0xB00, 0x1234AB04)
        saved = {r: 0x13570000 + r for r in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1)}
        saved.update({UC_ARM_REG_R4: RAM + 0xB00, UC_ARM_REG_R5: 0, UC_ARM_REG_R6: hp.AF_REQUEST})
        for r, value in saved.items():
            u.reg_write(r, value)
        u.reg_write(UC_ARM_REG_APSR, 0xB8000000)
        fx.block(hp.REQUEST_SITE, 0x100655B4)
        self.assertEqual(self.word(hp.AF_REQUEST + 0x40), 0)
        self.assertEqual(self.word(hp.AF_REQUEST + 0x26) & 255, 0xAB)
        self.assertEqual(self.word(hp.AF_REQUEST), 0)
        self.assertEqual(u.reg_read(UC_ARM_REG_APSR) & 0xF8000000, 0xB8000000)
        saved[UC_ARM_REG_R0] = 0xAB
        self.assertEqual({r: u.reg_read(r) for r in saved}, saved)
        self.assertFalse(fx.calls or self.queued)

    def test_request_before_delayed_key_requires_new_success_and_plays_once(self):
        for lead in (0, 27, hp.REQUEST_LEAD_MS, hp.REQUEST_LEAD_MS + 1):
            with self.subTest(lead=lead):
                self.boot()
                self.put(hp.MS_CLOCK, 0xFFFFFFF0)
                self.request()
                self.tick(2)
                self.put(hp.MS_CLOCK, (0xFFFFFFF0 + lead) & 0xFFFFFFFF)
                self.key(HALF)
                self.poll()
                self.tick(1)
                self.assertFalse(self.queued)
                self.frame(2)
                self.tick(0)
                expected = int(lead <= hp.REQUEST_LEAD_MS)
                if expected:
                    self.complete(True)
                    self.complete()
                for result in (1, 2, 0, 2):
                    self.tick(result)
                self.assertEqual(len(self.queued), expected)
                self.assertEqual(self.gates(), (0, 0, 0, 1, 0, 1, 1, expected))

    def test_preexisting_active_needs_own_request_even_after_idle(self):
        self.boot()
        self.tick(2)
        self.key(HALF)
        self.tick(0, 0)
        self.tick(2)
        self.assertFalse(self.queued)
        self.request()
        self.poll()
        self.tick(1)
        self.assertFalse(self.queued)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(self.gates(), (0, 0, 0, 1, 0, 1, 0, 1))

    def test_quick_repress_requires_a_fresh_exclusive_request_or_idle(self):
        self.boot()
        self.key(HALF)
        self.request()
        self.tick(2)
        self.complete()
        self.key(0)
        self.key(HALF)
        self.request()  # Repeated OR on the same request is not a new cycle.
        self.tick(2)
        self.assertEqual(len(self.queued), 1)
        self.put(hp.AF_REQUEST, 0)
        self.request()
        self.tick(2)
        self.complete()
        self.tick(2)
        self.assertEqual(len(self.queued), 2)
        self.assertEqual(self.gates(), (0, 0, 0, 1, 0, 2, 0, 1))

    def test_other_or_expired_requests_cannot_satisfy_preactive_press(self):
        for scenario in (
            'foreign',
            'remote',
            'mixed',
            'interrupt',
            'expired',
            'no_key',
            'af_on_only',
            'release',
            'full',
            'disable',
            'old_masks',
        ):
            with self.subTest(scenario=scenario):
                fx = self.boot()
                self.frame(2)
                if scenario == 'mixed':
                    self.request(1, 0)
                if scenario == 'old_masks':
                    self.put(hp.HALF_REQUEST, 1)
                    self.put(hp.AF_REQUEST, 4)
                else:
                    self.request(1 if scenario == 'foreign' else 4, 0x4000 if scenario == 'remote' else 1)
                if scenario != 'no_key':
                    self.key(HALF)
                if scenario == 'interrupt':
                    self.request(1)
                if scenario in ('interrupt', 'mixed'):
                    self.put(hp.AF_REQUEST, 4)  # A mixed request losing a bit is not a new request.
                if scenario == 'expired':
                    self.put(hp.AF_REQUEST, 0)
                if scenario == 'af_on_only':
                    self.props[hp.AF_ACTIVATION] = 0
                if scenario in ('release', 'full'):
                    self.key(0 if scenario == 'release' else FULL)
                    self.key(HALF)
                if scenario == 'disable':
                    fx.call(fx.f['half_select'], (0, fx.state))
                    fx.call(fx.f['half_select'], (1, fx.state))
                self.tick(2)
                self.assertFalse(self.queued)

    def test_gate_counters_separate_context_from_preactive(self):
        self.boot()
        for photo, view, mode in ((0, 1, 4), (1, 1, 4), (1, 0, 4), (1, 0, 2)):
            self.put(hp.PHOTO_BACKEND, photo)
            self.put(hp.VIEW_KIND, view)
            self.fx.u.mem_write(hp.AF_MODE, bytes([mode]))
            self.frame(2)
            self.key(HALF)
            self.tick(2)
            self.key(0)
        self.assertEqual(self.counts(), (4, 1, 0, 0, 0, 0, 0))
        self.assertEqual(self.gates(), (1, 1, 1, 1, 0, 0, 0, 0))
        self.key(HALF)
        self.tick(0, 0)
        self.tick(2)
        self.assertFalse(self.queued)  # Releasing a blocked press cannot grant WAIT_IDLE.

    def test_foreign_request_cannot_borrow_an_idle_press_or_a_repress(self):
        for source, shutter in ((1, 1), (2, 0), (4, 0x4000), (4, 3)):
            for order in ('before', 'after', 'before_repress', 'after_idle'):
                with self.subTest(source=source, shutter=shutter, order=order):
                    self.boot()
                    if order == 'before':
                        self.request(source, shutter)
                    self.key(HALF)
                    if order in ('before_repress', 'after_idle'):
                        self.frame(1)
                        self.key(0)
                        if order == 'before_repress':
                            self.request(source, shutter)
                        self.key(HALF)
                        self.frame(0, 0)
                    if order in ('after', 'after_idle'):
                        self.request(source, shutter)
                    self.tick(2)
                    self.put(hp.AF_REQUEST, 0)
                    self.tick(0, 0)
                    self.tick(2)
                    self.assertFalse(self.queued)
                    self.request()
                    self.tick(2)
                    self.assertEqual(len(self.queued), 1)

    def test_focus_writer_replays_stock_stores_registers_and_flags(self):
        fx = self.boot()
        u = fx.u
        self.key(HALF)
        fx.calls.clear()
        for active, result in ((1, 1), (1, 2), (0, 2), (0, 0)):
            self.put(hp.AF_ACTIVE + 4, 0xABCD1200)
            saved = {r: 0x13570000 + r for r in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1)}
            for r, v in saved.items():
                u.reg_write(r, v)
            u.reg_write(UC_ARM_REG_APSR, 0xF8000000)
            self.frame(result, active)
            self.assertEqual(self.word(hp.AF_ACTIVE), active)
            self.assertEqual(self.word(hp.AF_ACTIVE + 4), 0xABCD1200 | result)
            self.assertEqual(u.reg_read(UC_ARM_REG_R0), result)
            self.assertEqual(u.reg_read(UC_ARM_REG_R2), 8)
            self.assertEqual(u.reg_read(UC_ARM_REG_APSR) & 0xF8000000, 0x38000000)
            for r in saved.keys() - {UC_ARM_REG_R0, UC_ARM_REG_R2, UC_ARM_REG_R4, UC_ARM_REG_R5}:
                self.assertEqual(u.reg_read(r), saved[r])
        self.assertFalse(fx.calls or self.queued)

    def test_inactive_with_stale_success_requires_new_active_sample(self):
        self.boot()
        self.put(hp.AF_ACTIVE + 4, 0xABCD1202)
        self.key(HALF)
        self.poll()
        self.tick(2, 0)
        self.tick(1)
        self.assertFalse(self.queued)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)
        self.complete(True)
        self.complete()
        self.assertEqual(self.counts(), (1, 1, 1, 1, 0, 1, 1))

    def test_one_frame_success_and_idle_between_polls_survive_rapid_repress(self):
        self.boot()
        self.key(HALF)
        for i in range(1, 21):
            self.frame(2)
            self.frame(0)
            self.tick(1)
            self.assertEqual(len(self.queued), i)
            self.complete(True)
            self.complete()
            self.tick(2)
            self.key(0)
            self.key(HALF)
            self.tick(2)  # Still the previous active cycle.
            self.assertEqual(len(self.queued), i)
            self.frame(2, 0)  # No IMU tick during the idle gap.
        self.assertEqual(self.counts(), (21, 21, 20, 20, 0, 20, 20))

    def test_idle_between_polls_invalidates_previous_af_before_unrelated_af_on(self):
        self.boot()
        self.key(HALF)
        self.tick(1)
        self.key(0)
        self.frame(0, 0)
        self.frame(2)
        self.key(HALF)
        self.tick(0, 0)
        self.tick(2)
        self.assertFalse(self.queued)

    def test_success_between_polls_cannot_survive_release_or_full_press(self):
        for edge in (0, FULL):
            self.boot()
            self.key(HALF)
            self.frame(2)
            self.key(edge)
            self.poll()
            self.key(HALF)
            self.tick(2)  # No new AF cycle.
            self.assertFalse(self.queued)

    def test_native_speaker_busy_preserves_first_success_for_same_press_only(self):
        for action in ('ready', 'timeout', 'release', 'full', 'movie', 'disable', 'af_on'):
            with self.subTest(action=action):
                fx = self.boot()
                self.put(hp.MS_CLOCK, 0xFFFFFFF0)
                self.key(HALF)
                self.put(hp.SPEAKER, 1)
                self.tick(2)
                self.put(hp.MS_CLOCK, 100)
                self.put(hp.SPEAKER, 2)
                self.tick(2)  # No deadline extension on subsequent successes.
                self.assertFalse(self.queued or self.stops)
                self.assertEqual(self.counts(), (1, 1, 1, 1, 1, 0, 0))
                if action == 'timeout':
                    self.put(hp.MS_CLOCK, hp.SPEAKER_WAIT_MS - 16)
                elif action == 'release':
                    self.key(0)
                elif action == 'full':
                    self.key(FULL)
                elif action == 'movie':
                    self.props[0x188C] = 1
                elif action == 'disable':
                    fx.call(fx.f['half_select'], (0, fx.state))
                elif action == 'af_on':
                    self.props[hp.AF_ACTIVATION] = 0
                self.put(hp.SPEAKER, 0)
                self.tick(1)
                self.props.update({hp.AF_ACTIVATION: 1, 0x188C: 0})
                self.tick(2)
                self.assertEqual(len(self.queued), int(action == 'ready'))
                self.assertFalse(self.stops)

    def test_af_c_first_success_only_until_fully_released(self):
        fx = self.boot()
        self.assertEqual(fx.word(ENABLED), 0)
        fx.calls.clear()
        self.key(HALF)
        self.tick(0)
        self.tick(1)
        self.assertFalse(self.queued)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)
        self.check_pcm(fx.word(HALF_BUFFER), 48)
        self.complete(True)
        self.complete()
        for result in (2, 0, 1, 2, 1, 2):
            self.key(HALF | 0x40)
            self.tick(result)
        self.key(FULL)
        self.key(HALF)
        self.tick(0, 0)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)
        self.key(0)
        self.tick(0, 0)
        self.key(HALF)
        self.tick(2)
        self.assertEqual(len(self.queued), 2)
        self.assertNotIn('0x10338414', fx.calls)

    def test_face_tracking_af_on_and_synthetic_half_do_not_arm(self):
        self.boot()
        self.put(0xC237E3E4, 1)  # face detected
        self.put(0xC237F680, 1)  # AF-ON / tracking flag
        self.put(0xC237F688, 1)  # tracking
        self.put(hp.SW0, HALF)
        self.tick(2)
        self.key(HALF)  # AF was already running when pressed
        self.tick(0, 0)
        self.tick(2)
        self.assertFalse(self.queued)
        self.key(0)
        self.tick(0, 0)
        self.props[hp.AF_ACTIVATION] = 0
        self.key(HALF)
        self.tick(2)  # AF-ON only, pressed after the shutter
        self.assertFalse(self.queued)

    def test_subject_detection_does_not_suppress_a_real_press_or_rearm_it(self):
        self.boot()
        self.put(0xC237E3E4, 1)
        self.key(HALF)
        self.tick(2)
        self.complete()
        self.put(0xC237E3E4, 0)
        self.put(0xC237F688, 1)
        self.tick(0)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)

    def test_release_or_full_before_focus_never_fires(self):
        self.boot()
        for seq in ((FULL, HALF), (HALF, 0), (HALF, FULL, HALF), (HALF, FULL)):
            self.key(0)
            self.tick(0, 0)
            for key in seq:
                self.key(key)
            self.tick(2)
            self.assertFalse(self.queued)

    def test_af_modes_photo_only_and_active_required(self):
        fx = self.boot()
        for mode, view, photo, allowed in (
            (0, 0, 1, False),
            (4, 0, 1, False),
            (1, 4, 1, False),
            (1, 0, 0, False),
            (1, 0, 1, True),
            (3, 0, 1, True),
        ):
            self.key(0)
            self.tick(0, 0)
            fx.u.mem_write(hp.AF_MODE, bytes([mode]))
            self.put(hp.VIEW_KIND, view)
            self.put(hp.PHOTO_BACKEND, photo)
            self.key(HALF)
            self.tick(2, 0)
            self.assertFalse(self.queued)
            self.tick(2)
            self.assertEqual(bool(self.queued), allowed)
            if allowed:
                self.complete()
                self.queued.clear()

    def test_full_shot_preempts_only_after_dma_completion(self):
        fx = self.boot(full=1)
        self.props[0x57B] = 1
        self.key(HALF)
        self.tick(2)
        self.key(FULL)
        fx.call(fx.f['trigger'])
        self.assertEqual((fx.word(BUSY), fx.word(PENDING)), (2, 1))
        self.check_pcm(fx.word(HALF_BUFFER), 48)
        self.complete(True)
        self.assertEqual(self.stops, 1)
        self.complete()
        self.assertEqual(len(self.queued), 2)
        self.check_pcm(fx.state, 24)
        self.complete()
        self.assertEqual((fx.word(BUSY), fx.word(PENDING)), (0, 0))

    def test_busy_first_success_is_not_replayed_late(self):
        fx = self.boot()
        self.key(HALF)
        fx.set(BUSY, 3)
        self.tick(2)
        fx.set(BUSY, 0)
        self.tick(2)
        self.assertEqual((self.queued, self.stops, fx.word(PENDING)), ([], 0, 0))

    def test_fast_repress_waits_for_fresh_focus_and_old_dma(self):
        for started in (False, True):
            with self.subTest(started=started):
                fx = self.boot()
                self.key(HALF)
                self.tick(2)
                if started:
                    self.complete(True)
                self.key(0)
                self.key(HALF)
                self.tick(2)  # The old AF result has not cleared yet.
                self.assertEqual(self.stops, 0)
                self.tick(0, 0)
                self.tick(2)
                if not started:
                    self.assertEqual(self.stops, 0)
                    self.complete(True)
                self.tick(0)
                self.assertEqual((self.stops, fx.word(BUSY), len(self.queued)), (1, 4, 1))
                self.complete()
                self.tick(1)  # The first success of this press is latched.
                self.check_pcm(fx.word(HALF_BUFFER), 48)
                self.complete()
                self.tick(2)
                self.assertEqual(len(self.queued), 2)

    def test_fast_repress_after_failed_focus_waits_for_fresh_af(self):
        self.boot()
        self.key(HALF)
        self.tick(1)
        self.key(0)
        self.key(HALF)
        self.tick(2)  # The previous AF operation has not gone idle.
        self.assertFalse(self.queued)
        self.tick(0, 0)
        self.tick(2)
        self.complete()
        self.tick(2)
        self.assertEqual(len(self.queued), 1)

    def test_previous_press_cannot_authorize_an_unrelated_af_operation(self):
        for idle_at_release in (False, True):
            with self.subTest(idle_at_release=idle_at_release):
                self.boot()
                self.key(HALF)
                self.tick(2)
                self.complete()
                if idle_at_release:
                    self.tick(0, 0)
                self.key(0)
                if not idle_at_release:
                    self.tick(0, 0)
                self.tick(2)  # Another AF operation is already in progress.
                self.key(HALF)
                self.tick(0, 0)
                self.tick(2)
                self.assertEqual(len(self.queued), 1)

    def test_waiting_cue_cannot_outlive_its_press_or_preempt_a_shot(self):
        for action in ('release', 'full', 'disable', 'movie'):
            with self.subTest(action=action):
                fx = self.boot(full=1)
                self.key(HALF)
                self.tick(2)
                self.complete(True)
                self.key(0)
                self.tick(0, 0)
                self.key(HALF)
                self.tick(2)
                self.assertEqual(self.stops, 1)
                if action == 'release':
                    self.key(0)
                elif action == 'full':
                    self.props[0x57B] = 1
                    self.key(FULL)
                    fx.call(fx.f['trigger'])
                elif action == 'disable':
                    fx.call(fx.f['half_select'], (0, fx.state))
                else:
                    self.put(hp.PHOTO_BACKEND, 0)
                    self.tick(2)
                    self.put(hp.PHOTO_BACKEND, 1)
                self.complete()
                if action == 'full':
                    self.check_pcm(fx.state, 24)
                    self.complete()
                    self.key(HALF)
                if action == 'disable':
                    fx.call(fx.f['half_select'], (1, fx.state))
                self.tick(2)
                self.assertEqual(len(self.queued), 2 if action == 'full' else 1)
                self.assertEqual((fx.word(PENDING), fx.word(BUSY)), (0, 0))

    def test_stop_failure_waits_for_natural_completion_without_retry_storm(self):
        self.boot()
        self.stop_result = 0
        self.key(HALF)
        self.tick(2)
        self.complete(True)
        self.key(0)
        self.tick(0, 0)
        self.key(HALF)
        for result in (2, 1, 2, 0):
            self.tick(result)
        self.assertEqual(self.stops, 1)
        self.complete()
        self.tick(0)
        self.assertEqual(len(self.queued), 2)

    def test_stop_rechecks_ownership_if_a_shot_started_during_the_tick(self):
        fx = self.boot(full=1)
        self.key(HALF)
        self.tick(2)
        self.complete(True)
        self.key(0)
        self.tick(0, 0)
        self.key(HALF)

        def changed_owner(*_):
            # Simulate completion followed by a full shot before stop's CAS.
            self.put(fx.word(HALF_BUFFER) + hp.PLAYING, 0)

        stop = fx.f['stop'] & ~1
        fx.u.hook_add(UC_HOOK_CODE, changed_owner, begin=stop, end=stop)
        self.tick(2)
        self.assertEqual((self.stops, fx.word(BUSY), fx.word(PENDING)), (0, 3, 0))
        self.check_pcm(fx.state, 24)

    def test_queue_failure_frees_jobs_and_does_not_retry_until_released(self):
        fx = self.boot()
        self.queue_result = 0
        self.key(HALF)
        self.tick(2)
        self.assertEqual((fx.word(BUSY), fx.word(RESULT)), (0, 6))
        self.assertEqual(len(set(self.freed)), 2)
        self.queue_result = 1
        self.tick(2)
        self.assertFalse(self.queued)
        self.key(0)
        self.tick(0, 0)
        self.key(HALF)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)

    def test_all_six_writer_paths_load_in_picker_order(self):
        paths = [CUE, SHOT, *(f'A:\\SHUTTER\\{i}.WAV' for i in range(1, 5))]
        files = {path: sound_wav.encode_canonical_wav(struct.pack('<h', i)) for i, path in enumerate(paths, 1)}
        fx = self.boot(0, files=files)
        self.assertEqual(
            self.report['features']['shutter_sound']['half_press']['paths'], [p[3:].replace('\\', '/') for p in paths]
        )
        for choice in range(1, 7):
            self.assertEqual(fx.call(fx.f['sound_pick_half'], (choice, 0)), 1)
            half = fx.word(HALF_BUFFER)
            self.assertEqual(self.word(half + PCM_OFFSET), choice * 0x10001)
            self.assertEqual(self.word(half + ENABLED), choice)
        fx.call(fx.f['half_select'], (7, fx.state))
        self.assertEqual((fx.word(RESULT), self.word(half + ENABLED)), (3, 6))
        self.assertEqual(fx.call(fx.f['load'], (5,)), 0)
        self.assertEqual(fx.word(LENGTH), 0)

    def test_preview_is_never_stopped_by_autofocus(self):
        fx = self.boot()
        fx.call(fx.f['half_preview'], (fx.state,))
        self.complete(True)
        self.key(HALF)
        self.tick(2)
        self.check_pcm(fx.word(HALF_BUFFER), 48)
        self.complete()
        self.tick(2)
        self.assertEqual((len(self.queued), self.stops), (1, 0))

    def test_preview_while_off_does_not_enable(self):
        fx = self.boot(0)
        fx.call(fx.f['half_preview'], (fx.state,))
        self.check_pcm(fx.word(HALF_BUFFER), 48)
        self.complete()
        self.key(HALF)
        self.tick(2)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(self.word(fx.word(HALF_BUFFER) + ENABLED), 0)

    def test_volume_choice_and_settings_round_trip(self):
        fx = self.boot(0, full=1)
        self.assertEqual(fx.call(fx.f['sound_pick_half'], (1, 0)), 1)
        half = fx.word(HALF_BUFFER)
        self.assertEqual(half % 64, 0)
        self.assertEqual(fx.call(fx.f['sound_pick_half_volume'], (0, 0)), 1)
        self.assertEqual(self.word(half + VOLUME), 3)
        self.assertEqual(self.word(half + PCM_OFFSET), 300 * 0x10001)
        self.assertEqual(unpack_config(fx.files[CFG_CAMERA_PATH])[CONFIG_MAGIC], (1, 0, 0, 0x301))
        fx = self.boot(None, files=fx.files)
        self.assertEqual(self.word(fx.word(HALF_BUFFER) + PCM_OFFSET), 300 * 0x10001)
        self.assertEqual((fx.word(ENABLED), fx.word(SELECTED), fx.word(VOLUME)), (1, 0, 0))
        self.assertEqual(fx.call(fx.f['sound_pick_half'], (2, 0)), 1)
        self.assertEqual(self.word(fx.word(HALF_BUFFER) + LENGTH), 24)
        self.assertEqual(fx.call(fx.f['sound_pick_half'], (0, 0)), 1)
        self.assertEqual(unpack_config(fx.files[CFG_CAMERA_PATH])[CONFIG_MAGIC], (1, 0, 0, 0x300))

    def test_one_broken_file_does_not_disable_the_other(self):
        for bad in (CUE, SHOT):
            files = {CUE: sound_wav.encode_canonical_wav(b'\x01\0'), SHOT: sound_wav.encode_canonical_wav(b'\x02\0')}
            files[bad] = b'bad WAV'
            fx = self.boot(1, 1, files)
            self.assertEqual(fx.word(ENABLED), int(bad == CUE))
            self.assertEqual(self.word(fx.word(HALF_BUFFER) + ENABLED), int(bad == SHOT))
            self.assertFalse(fx.opened)

    def test_invalid_selection_keeps_the_old_pcm_and_choice(self):
        fx = self.boot()
        half = fx.word(HALF_BUFFER)
        fx.files['A:\\SHUTTER\\4.WAV'] = b'bad'
        fx.call(fx.f['half_select'], (6, fx.state))
        self.assertEqual(fx.word(RESULT), 3)
        self.assertEqual((self.word(half + ENABLED), self.word(half + LENGTH)), (1, 48))
        self.assertFalse(fx.opened)
