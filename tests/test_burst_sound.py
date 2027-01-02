# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise the relocated burst audio code with synthetic TG and speaker events."""

import hashlib
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.menu import layout
from z30_extensions.features.photo import parallel as os_api
from z30_extensions.features.sound import burst
from z30_extensions.features.sound.burst import FRAMES, clips, fade
from z30_extensions.features.sound.half_press import SPEAKER

try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_PC
except ImportError:
    UC_HOOK_CODE = None

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
BASE = card.CHECK_BASES[-1]
AUDIO = 0xC21C0E28
PCM = struct.pack('<hh', 567, -456) * FRAMES


class BurstSoundInputs(unittest.TestCase):
    def test_builtin_is_stereo_and_deterministic(self):
        pcm = burst.builtin_click()
        self.assertEqual(len(pcm), 4 * FRAMES)
        self.assertEqual(pcm, burst.builtin_click())
        self.assertNotEqual(pcm, bytes(len(pcm)))
        self.assertTrue(all(l == r for l, r in struct.iter_unpack('<hh', pcm)))
        self.assertEqual(pcm[-4:], bytes(4))

    def test_sidecar_scope_and_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            stock = Path(folder) / 'Z_30_0120.bin'
            sidecar = stock.with_name(burst.Z8_FILE)
            self.assertIsNone(card._burst_pcm(stock, 'full', True, True, None))
            sidecar.write_bytes(b'not audio')
            with self.assertRaisesRegex(ValueError, 'invalid Z8'):
                card._burst_pcm(stock, 'full', True, True, None)
            for preset, tab, banner in [
                ('full', False, True),
                ('full', True, False),
                ('shutter-sound', True, True),
                ('high-speed-burst', True, True),
            ]:
                self.assertIsNone(card._burst_pcm(stock, preset, tab, banner, None))
                with self.assertRaisesRegex(ValueError, 'Z8 C needs'):
                    card._burst_pcm(stock, preset, tab, banner, sidecar)
            with wave.open(str(sidecar), 'wb') as audio:
                audio.setparams((2, 2, 48000, 0, 'NONE', 'NONE'))
                audio.writeframes(PCM)
            with self.assertRaisesRegex(ValueError, 'verified'):
                card._burst_pcm(stock, 'full', True, True, None)
            with patch.object(burst, 'PCM_SHA256', hashlib.sha256(PCM).hexdigest()):
                self.assertEqual(card._burst_pcm(stock, 'full', True, True, None), PCM)
                other = sidecar.rename(stock.with_name('local.wav'))
                presets = ['shutter-sound', 'high-speed-burst']
                self.assertEqual(card._burst_pcm(stock, presets, True, True, other), PCM)

    @unittest.skipUnless(SOURCE.is_file(), 'needs stock firmware')
    def test_standard_card_defaults_to_enabled_click_without_local_audio(self):
        stock = extract_eg(SOURCE.read_bytes())
        packed, report = card.build_card(
            stock, ['high-speed-burst', 'shutter-sound'], card.build_resident(stock), menu_tab=True
        )
        audio = report['features']['high_speed_burst']['sound']
        self.assertEqual(
            report['card']['burst_sound'], dict(cue='Click', default_enabled=True, block_frames={'C20': 25, 'C30': 27})
        )
        self.assertEqual(packed.tail.count(burst.builtin_click()), 1)
        self.assertEqual(struct.unpack_from('<I', packed.tail, audio['switch'] - BASE)[0], 1)


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.is_file(), 'needs Unicorn and stock firmware')
class BurstSound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = extract_eg(SOURCE.read_bytes())
        patch, report = card.build_card(
            cls.stock,
            ['high-speed-burst', 'shutter-sound'],
            card.build_resident(cls.stock),
            menu_tab=True,
            burst_sound=PCM,
        )
        cls.link(card.parse(card.pack(patch)), report, PCM)

    @classmethod
    def link(cls, patch, report, pcm):
        cls.tail = bytes(card.relocate(patch.tail, patch.relocs, BASE - patch.link_base))
        cls.report = report
        features = report['features']
        b = features['high_speed_burst']
        cls.a = b['sound']
        cls.pick = b['ui']['options'][2]
        cls.samples = (*clips(pcm), fade(pcm, 448))
        cls.peers = b['peers']

    def put(self, addr, value):
        self.fx.u.mem_write(addr, struct.pack('<I', value & 0xFFFFFFFF))

    def setUp(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        self.addCleanup(sys.path.pop, 0)
        from verify_sound_settings import Fixture

        fx = self.fx = Fixture(self.stock, self.stock, self.report, {}, initialize=False, properties={0x57B: 1})
        fx.map(BASE, len(self.tail))
        fx.u.mem_write(BASE, self.tail)
        fx.map(AUDIO, 64)
        fx.state = 0x50020000
        self.put(layout.STATE_ANCHOR + 16, fx.state)
        fx.set(56, layout.MAGIC)
        self.stops = self.queued = 0
        self.audio = []
        self.reject = False
        self.started = self.posts = 0
        self.task_error = False
        self.sleeps = []
        self.times = []
        self.now = 0

        def service(u, address, size, data):
            r0, r1 = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            if address == 0x101DBA7C:
                self.stops += 1
                return fx.ret(1)
            if address == timer:
                u.reg_write(UC_ARM_REG_R0, self.now & 0xFFFFFFFF)
                u.reg_write(UC_ARM_REG_R1, self.now >> 32)
                u.reg_write(UC_ARM_REG_PC, (timer + 4) | 1)
                return
            if address == os_api.EVENT_CREATE:
                self.put(r0, 33)
                return fx.ret(0)
            if address == os_api.TASK_BUILD:
                self.assertEqual(r0, self.a['task'])
                self.put(r0, 44)
                return fx.ret(int(self.task_error))
            if address == os_api.TASK_START:
                self.started += 1
                return fx.ret(0)
            if address == os_api.EVENT_POST:
                self.assertEqual((r0, r1), (self.a['task'], 1))
                self.posts += 1
                return fx.ret(0)
            if address == os_api.RTOS_SLEEP:
                self.sleeps.append(r0)
                self.advance(r0)
                return fx.ret(0)
            if address == 0x10096CA0:
                self.assertEqual(r0, 0x0418001E)
                if self.reject:
                    return fx.ret(0)
                (ptr,) = struct.unpack('<I', u.mem_read(r1, 4))
                u.mem_write(AUDIO, bytes(u.mem_read(ptr, 36)))
                self.queued += 1
                self.times.append(self.now)
            elif address != 0x10211F5E:
                self.audio.append(struct.unpack('<II', u.mem_read(r0, 8)))
            fx.ret(1)

        tick = self.a['tick']
        timer = tick + bytes(fx.u.mem_read(tick, 320)).index(bytes.fromhex('51ec0e0f'))
        for addr in (
            timer,
            0x101DBA7C,
            0x10096CA0,
            0x1006B5F4,
            0x1006B7B2,
            0x10211F5E,
            os_api.EVENT_CREATE,
            os_api.TASK_BUILD,
            os_api.TASK_START,
            os_api.EVENT_POST,
            os_api.RTOS_SLEEP,
        ):
            fx.u.hook_add(UC_HOOK_CODE, service, begin=addr, end=addr)
        self.arm(1)

    def test_task_lifecycle(self):
        a, fx = self.a, self.fx
        for off in self.peers:
            fx.set(off + 12, 1)
        # The UI calls the controller then wakes the sound worker. Replace
        # only the controller arm itself, leaving its wrapper in the path.
        site = BASE + 0x1018C
        fx.u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(1), begin=site, end=site)
        (action,) = struct.unpack('<I', fx.u.mem_read(a['mode'] + 16, 4))
        for row in (0, 1, 0):
            fx.call(action, (a['state'], row, a['active']))
        self.assertEqual((self.started, self.posts), (1, 2))
        callback, mask = struct.unpack('<II', fx.u.mem_read(a['task'] + 44, 8))
        self.assertEqual((callback, mask), (a['worker'] | 1, 1))
        self.put(a['pre'] + 12, 2)
        fx.call(a['wake'])
        fx.call(callback)
        self.assertEqual(self.posts, 2)
        self.assertFalse(self.sleeps)

    def test_task_failure_disables_audio_only(self):
        self.task_error = True
        self.fx.call(self.a['wake'])
        self.frame(1)
        self.assertEqual((self.started, self.posts, self.queued), (0, 0, 0))
        self.assertEqual(self.fx.u.mem_read(self.a['ticket'], 4), struct.pack('<I', 2))

    def test_worker_independent_clocks(self):
        a, fx = self.a, self.fx
        for mode, count, period in ((1, 100, 2400347), (2, 54, 1600013)):
            self.arm(mode)
            self.put(a['ticket'], 1)
            self.put(a['capture_done'], 0)
            self.times.clear()
            self.sleeps.clear()
            self.now = 0
            origin = 35 * 48000

            def advance(ms):
                self.now += ms * 48000
                self.assertLess(self.now, 6 * 48000000)
                if (
                    self.times
                    and self.now - self.times[-1] >= ((1200 + 21.333 if mode == 1 else 866.667 + 9.333) + 21) * 48000
                ):
                    fx.set(layout.BUSY, 0)
                if self.now < origin + 62400:
                    return
                self.put(a['ticket'], 2)
                i = (self.now - origin - 62400) // period
                if i >= count:
                    self.put(a['capture_done'], 1)
                    return
                self.put(a['edges'] + 4 * i, origin + i * period)
                self.put(a['admitted'], i + 1)

            self.advance = advance
            fx.call(a['worker'])
            self.assertEqual(set(self.sleeps), {2, 5, 100})
            block = (25, 27)[mode - 1]
            self.assertEqual(len(self.times), count // block)
            for i, t in enumerate(self.times):
                self.assertTrue(0 < t - origin - i * block * period < 10 * 48000)
            fx.set(layout.BUSY, 0)
            self.verify_slots(mode, count, ())

    def arm(self, mode):
        a = self.a
        for key, value in [
            ('active', a['state']),
            ('state', 1),
            ('mode', mode),
            ('pre', 0),
            ('ticket', 1),
            ('admitted', 0),
        ]:
            self.put(a[key], value)
        self.put(a['switch'] + 4, 0)
        self.put(a['switch'] + 8, 0)
        self.fx.call(a['clear'])
        self.put(a['ticket'], 2)

    def frame(self, index, period=2400000, delay=96000):
        edge = (1 << 32) - 48000 + (index - 1) * period
        self.now = edge + delay
        self.put(self.a['edges'] + 4 * (index - 1), edge)
        self.put(self.a['admitted'], index)
        self.fx.call(self.a['tick'])

    def finish(self, mode, count=1, skipped=()):
        fx = self.fx
        fx.call(fx.f['config'])
        fx.call(fx.f['complete'], (0x04180022, AUDIO + 40))
        self.assertEqual(fx.word(layout.BUSY), 4 + mode)
        fx.call(fx.f['data'])
        ptr, size = self.audio[-1]
        self.assertEqual(ptr % 64, 0)
        self.assertEqual(self.audio[-2], (0x01010502, size))
        stride = (9600, 6400)[mode - 1]
        block = (25, 27)[mode - 1]
        first = (count - 1) // block * block
        self.assertEqual(ptr, self.a['stream'] + first * stride)
        end = first + block == (100, 54)[mode - 1]
        self.assertEqual(size, block * stride if end else (block - 1) * stride + (4096, 1792)[mode - 1])
        self.assertLess(size, 65536 * 4)
        self.verify_slots(mode, count, skipped)
        fx.call(fx.f['complete'], (0x04180023, AUDIO + 40))
        self.assertEqual(fx.word(layout.BUSY), 0)

    def verify_slots(self, mode, count, skipped):
        fx = self.fx
        ptr = self.a['stream']
        block = (25, 27)[mode - 1]
        stride = (9600, 6400)[mode - 1]
        limit = (100, 54)[mode - 1]
        size = limit * stride
        expected = bytearray(size)
        for i in range(count):
            if i + 1 not in skipped:
                pos = i * stride
                boundary = (i + 1) % block == 0 and i + 1 < limit
                clip = self.samples[mode - 1 + int(boundary)]
                expected[pos : pos + len(clip)] = clip
                self.assertIn((0x10204B0C, ptr + pos, len(clip)), fx.cache_ops)
        self.assertTrue(bytes(fx.u.mem_read(ptr, size)) == expected)

    def test_two_groups_and_timer_wrap(self):
        for mode, limit, period in [(1, 100, 2400000), (2, 54, 1600000)]:
            self.arm(mode)
            for i in range(1, limit + 1):
                self.frame(i, period)
                if i > 1 and (i - 1) % (25, 27)[mode - 1] == 0:
                    self.finish(mode, i - 1)
                self.frame(i, period)
            self.frame(limit + 1, period)
            self.finish(mode, limit)
        self.assertEqual(self.queued, 6)
        self.assertFalse(self.fx.opened)
        self.assertNotIn(hex(0x10338414), self.fx.calls)

    def test_off_pre_and_stale(self):
        fx = self.fx
        self.assertEqual(fx.call(self.pick, (0, 0)), 1)
        self.frame(1)
        self.assertEqual(fx.call(self.pick, (1, 0)), 1)
        self.frame(1)
        self.frame(2, delay=960000)
        for stage in range(1, 10):
            self.put(self.a['pre'], stage)
            self.frame(stage)
        self.arm(2)
        self.put(SPEAKER, 1)
        self.frame(1)
        self.put(SPEAKER, 0)
        self.frame(1)
        self.assertEqual(self.queued, 0)
        self.frame(4)
        self.assertEqual(self.queued, 0)
        self.arm(2)
        self.frame(1)
        self.finish(2)
        self.assertEqual(self.queued, 1)

    def test_queue_failure_busy_and_return_to_full_press(self):
        fx = self.fx
        fx.set(layout.ENABLED, 1)
        fx.set(layout.LENGTH, 384)
        self.assertEqual(fx.call(fx.f['trigger']), 0)
        self.reject = True
        self.frame(1)
        self.assertEqual(fx.word(layout.BUSY), 0)
        self.reject = False
        self.frame(2)
        self.frame(3)
        self.assertEqual(fx.word(layout.PENDING), 0)
        self.assertEqual(self.queued, 0)
        self.arm(1)
        self.frame(1)
        self.put(self.a['active'], 0)
        self.finish(1)
        self.frame(4)
        self.assertEqual(self.queued, 1)
        self.assertEqual(fx.call(fx.f['trigger']), 1)
        fx.call(fx.f['data'])
        self.assertEqual(self.audio[-1], (fx.state + layout.PCM_OFFSET, 384))

    def test_partial_no_phantom_or_stale_tail(self):
        for mode, count in [(1, 100), (2, 6), (1, 1), (2, 54)]:
            self.arm(mode)
            for i in range(1, count + 1):
                if i > 1 and (i - 1) % (25, 27)[mode - 1] == 0:
                    self.finish(mode, i - 1)
                self.frame(i)
            self.finish(mode, count)
        self.assertEqual(self.queued, 8)

    def test_stop_only_owned_stream(self):
        a, fx = self.a, self.fx
        self.put(a['admitted'], 1)
        self.put(a['capture_done'], 0)

        def advance(ms):
            self.put(a['capture_done'], 1)
            self.put(a['switch'] + 16, 1)

        self.advance = advance
        fx.call(a['worker'])
        self.assertEqual(self.stops, 1)
        self.assertEqual(fx.word(layout.BUSY), 5)
        self.finish(1)
        fx.set(layout.BUSY, 3)
        fx.call(a['worker'])
        self.assertEqual(self.stops, 1)

    def test_skipped_slot_and_clock_deadline(self):
        self.frame(1)
        self.frame(2, delay=20 * 48000)
        self.frame(3)
        self.frame(5)
        self.finish(1, 5, (2, 4))
        self.assertEqual(self.queued, 1)
