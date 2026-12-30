# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn emulation tests for shutter sound WAV loading, D-cache coherency, and error isolation (issue #56)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

try:
    from unicorn import Uc  # noqa: F401
except ImportError:  # pragma: no cover
    Uc = None


@unittest.skipUnless(Uc and SOURCE.is_file(), 'requires Unicorn and stock Z_30_0120.bin')
class ShutterSoundLoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'full', menu_tab=True)

    def test_the_menu_opens_every_page_and_the_sound_page_works(self):
        from verify_menu_categories import verify
        cases = verify(self.stock, self.image, self.report)
        self.assertIn(dict(save_error_is_reported=True), cases)

    def _fixture(self, files, **kwargs):
        from verify_sound_settings import Fixture
        return Fixture(self.stock, self.image, self.report, files, properties={}, **kwargs)

    def test_full_imu_hook_polls_half_press_once_with_a_running_tracker(self):
        from native_runtime import RAM
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import UC_ARM_REG_R0
        from z30_extensions.features.modules import imu_hook

        fx = self._fixture({})
        tick = fx.f['half_tick'] & ~1
        tracker = RAM
        fx.u.mem_write(imu_hook.TRK_CELL, (tracker | 1).to_bytes(4, 'little'))

        def observe(u, address, size, data):
            if address == imu_hook.ACCEL_READ:
                fx.ret(result)
            elif address == tracker:
                samples.append(u.reg_read(UC_ARM_REG_R0))
                fx.ret(0x5555)  # The hook must still return the stock read result.
            else:
                polls.append(address)  # Let the real half_tick run.

        for address in (imu_hook.ACCEL_READ, tracker, tick):
            fx.u.hook_add(UC_HOOK_CODE, observe, begin=address, end=address)
        for result, target in ((1, imu_hook.SUCCESS), (0, imu_hook.FAILURE)):
            with self.subTest(result=result):
                polls, samples = [], []
                fx.block(imu_hook.SITE, target)
                self.assertEqual(polls, [tick])
                self.assertEqual(samples, [result])
                self.assertEqual(fx.u.reg_read(UC_ARM_REG_R0), result)

    def test_state_and_audio_buffers_are_64b_aligned(self):
        from z30_extensions.features.menu.layout import PCM_OFFSET, WAV_OFFSET
        fx = self._fixture({})
        self.assertEqual(fx.state % 64, 0)
        self.assertEqual((fx.state + WAV_OFFSET) % 64, 0)
        self.assertEqual((fx.state + PCM_OFFSET) % 64, 0)

    def test_load_performs_dma_cache_maintenance_for_wav_and_pcm(self):
        from z30_extensions import sound_wav
        from z30_extensions.features.menu.layout import BUSY, LENGTH, PCM_OFFSET, RESULT, SELECTED, WAV_OFFSET
        from z30_extensions.features.sound.audio import CACHE_CLEAN, CACHE_CLEAN_INVALIDATE, WAV_BUF_SIZE

        wav = sound_wav.example_wav(1)
        fx = self._fixture({'A:\\SHUTTER\\1.WAV': wav})
        fx.calls.clear()
        fx.cache_ops.clear()

        self.assertEqual(fx.call(fx.f['load'], (1,)), 1)
        self.assertEqual(fx.word(RESULT), 0)
        self.assertEqual(fx.word(BUSY), 0)
        self.assertEqual(fx.word(SELECTED), 1)
        expected_pcm = (len(wav) - 44) * 12
        self.assertEqual(fx.word(LENGTH), expected_pcm)

        wav_addr = fx.state + WAV_OFFSET
        pcm_addr = fx.state + PCM_OFFSET
        wav_inv = [(i, op) for i, op in enumerate(fx.cache_ops)
                   if op == (CACHE_CLEAN_INVALIDATE, wav_addr, WAV_BUF_SIZE)]
        pcm_clean = [(i, op) for i, op in enumerate(fx.cache_ops)
                     if op == (CACHE_CLEAN, pcm_addr, expected_pcm)]
        # Must clean+invalidate WAV buffer before and after FS_READ, and clean PCM buffer after convert.
        self.assertEqual(len(wav_inv), 2)
        self.assertEqual(len(pcm_clean), 1)
        self.assertLess(wav_inv[0][0], wav_inv[1][0])
        self.assertLess(wav_inv[1][0], pcm_clean[0][0])

        # Verify ordering relative to FS_READ (0x10338414)
        first_read = fx.calls.index('0x10338414')
        last_read = len(fx.calls) - 1 - fx.calls[::-1].index('0x10338414')
        inv_indices = [i for i, c in enumerate(fx.calls) if c == hex(CACHE_CLEAN_INVALIDATE)]
        clean_indices = [i for i, c in enumerate(fx.calls) if c == hex(CACHE_CLEAN)]
        self.assertLess(inv_indices[0], first_read)
        self.assertGreater(inv_indices[-1], last_read)
        self.assertGreater(clean_indices[-1], inv_indices[-1])

    def test_load_handles_chunked_short_reads(self):
        from z30_extensions import sound_wav
        from z30_extensions.features.menu.layout import LENGTH, RESULT, SELECTED

        wav = sound_wav.example_wav(2)
        self.assertGreater(len(wav), 2048)
        fx = self._fixture({'A:\\SHUTTER\\2.WAV': wav}, max_read=512)
        self.assertEqual(fx.call(fx.f['load'], (2,)), 1)
        self.assertEqual(fx.word(RESULT), 0)
        self.assertEqual(fx.word(SELECTED), 2)
        self.assertEqual(fx.word(LENGTH), (len(wav) - 44) * 12)

    def test_invalid_wav_repeatable_and_does_not_pollute_subsequent_valid_load(self):
        from z30_extensions import sound_wav
        from z30_extensions.features.menu.layout import BUSY, LENGTH, RESULT, SELECTED

        bad_wav = b'RIFF' + b'\x00' * 100
        good_wav = sound_wav.example_wav(3)
        fx = self._fixture({'A:\\SHUTTER\\1.WAV': bad_wav, 'A:\\SHUTTER\\2.WAV': good_wav})

        # Selecting the same invalid WAV twice must fail both times and never select it.
        for _ in range(2):
            self.assertEqual(fx.call(fx.f['load'], (1,)), 0)
            self.assertEqual(fx.word(RESULT), 3)
            self.assertEqual(fx.word(BUSY), 0)
            self.assertEqual(fx.word(LENGTH), 0)
            self.assertEqual(fx.word(SELECTED), 0)

        # Subsequent valid WAV must load cleanly with no error pollution.
        self.assertEqual(fx.call(fx.f['load'], (2,)), 1)
        self.assertEqual(fx.word(RESULT), 0)
        self.assertEqual(fx.word(BUSY), 0)
        self.assertEqual(fx.word(SELECTED), 2)
        self.assertEqual(fx.word(LENGTH), (len(good_wav) - 44) * 12)

        # A later invalid WAV must fail without clobbering the already-loaded valid sound.
        self.assertEqual(fx.call(fx.f['load'], (1,)), 0)
        self.assertEqual(fx.word(RESULT), 3)
        self.assertEqual(fx.word(BUSY), 0)
        self.assertEqual(fx.word(SELECTED), 2)
        self.assertEqual(fx.word(LENGTH), (len(good_wav) - 44) * 12)


@unittest.skipUnless(Uc and SOURCE.is_file(), 'requires Unicorn and stock Z_30_0120.bin')
class ShutterSoundVolumeTests(unittest.TestCase):
    """Volume: PCM scaled at convert, re-scaled from RAM, kept in the WLS1 record's third word."""

    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'full', menu_tab=True)

    def _fixture(self, files, **kwargs):
        from verify_sound_settings import Fixture
        return Fixture(self.stock, self.image, self.report, files, properties={}, **kwargs)

    @staticmethod
    def _wav(samples):
        import io
        import struct
        import wave
        out = io.BytesIO()
        with wave.open(out, 'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
            w.writeframes(struct.pack(f'<{len(samples)}h', *samples))
        return out.getvalue()

    def _pcm(self, fx):
        import struct
        from z30_extensions.features.menu.layout import LENGTH, PCM_OFFSET
        length = fx.word(LENGTH)
        return struct.unpack(f'<{length // 2}h', bytes(fx.u.mem_read(fx.state + PCM_OFFSET, length)))

    def _expected(self, samples, level):
        """The 6x interpolated stereo PCM the native convert makes, scaled and saturated."""
        out = []
        for i, a in enumerate(samples):
            b = samples[i + 1] if i + 1 < len(samples) else a
            for k in range(6):
                v = int(((b - a) * k + a * 6) / 6)          # sdiv truncates toward zero
                v = max(-32768, min(32767, (v * (level // 25)) >> 2))
                out += [v, v]
        return out

    SAMPLES = [0, 1000, -1000, 12000, -12000, 32767, -32768, 7, -7, 20000]

    def test_volume_levels_and_report(self):
        from z30_extensions.features.menu.layout import VOLUME_LEVELS
        sound = self.report['features']['shutter_sound']
        self.assertEqual(VOLUME_LEVELS[0], 100)   # code 0: zeroed state and old records
        self.assertEqual(sound['volume_levels'], [f'{v}%' for v in VOLUME_LEVELS])
        self.assertIn('rescale', sound['functions'])
        page = sound['pages'][str(sound['sound_settings_page'])]
        self.assertEqual(page['count'], 8)
        self.assertEqual(page['value_rectangles'][4][0], 366)   # the volume row shows its value

    def test_load_scales_pcm_for_every_level(self):
        from z30_extensions.features.menu.layout import RESULT, VOLUME, VOLUME_LEVELS
        wav = self._wav(self.SAMPLES)
        for code, level in enumerate(VOLUME_LEVELS):
            with self.subTest(level=level):
                fx = self._fixture({'A:\\SHUTTER\\1.WAV': wav})
                fx.set(VOLUME, code)
                self.assertEqual(fx.call(fx.f['load'], (1,)), 1)
                self.assertEqual(fx.word(RESULT), 0)
                self.assertEqual(list(self._pcm(fx)), self._expected(self.SAMPLES, level))

    def test_out_of_range_volume_plays_at_full_level(self):
        from z30_extensions.features.menu.layout import VOLUME
        wav = self._wav(self.SAMPLES)
        fx = self._fixture({'A:\\SHUTTER\\1.WAV': wav})
        fx.set(VOLUME, 99)
        self.assertEqual(fx.call(fx.f['load'], (1,)), 1)
        self.assertEqual(list(self._pcm(fx)), self._expected(self.SAMPLES, 100))

    def test_rescale_uses_ram_wav_without_sd_access(self):
        from z30_extensions.features.menu.layout import BUSY, RESULT, VOLUME, VOLUME_LEVELS
        from z30_extensions.features.sound.audio import CACHE_CLEAN
        wav = self._wav(self.SAMPLES)
        fx = self._fixture({'A:\\SHUTTER\\1.WAV': wav})
        self.assertEqual(fx.call(fx.f['load'], (1,)), 1)
        for code, level in enumerate(VOLUME_LEVELS):
            fx.calls.clear()
            fx.set(VOLUME, code)
            self.assertEqual(fx.call(fx.f['rescale']), 1)
            self.assertEqual((fx.word(RESULT), fx.word(BUSY)), (0, 0))
            self.assertEqual(list(self._pcm(fx)), self._expected(self.SAMPLES, level))
            self.assertNotIn('0x103382a2', fx.calls)    # no open, no read: RAM only
            self.assertNotIn('0x10338414', fx.calls)
            self.assertIn(hex(CACHE_CLEAN), fx.calls)    # the PCM is cleaned for audio DMA

    def test_rescale_refuses_while_the_sound_plays(self):
        from z30_extensions.features.menu.layout import BUSY, RESULT, VOLUME
        wav = self._wav(self.SAMPLES)
        fx = self._fixture({'A:\\SHUTTER\\1.WAV': wav})
        self.assertEqual(fx.call(fx.f['load'], (1,)), 1)
        before = self._pcm(fx)
        fx.set(BUSY, 3)
        fx.set(VOLUME, 3)
        self.assertEqual(fx.call(fx.f['rescale']), 0)
        self.assertEqual((fx.word(RESULT), fx.word(BUSY)), (5, 3))
        self.assertEqual(self._pcm(fx), before)

    def test_rescale_reloads_when_the_wav_buffer_was_overwritten(self):
        from z30_extensions.features.menu.layout import LENGTH, RESULT, SELECTED, VOLUME
        wav = self._wav(self.SAMPLES)
        fx = self._fixture({'A:\\SHUTTER\\1.WAV': wav, 'A:\\SHUTTER\\2.WAV': b'RIFF' + bytes(100)})
        self.assertEqual(fx.call(fx.f['load'], (1,)), 1)
        self.assertEqual(fx.call(fx.f['load'], (2,)), 0)      # invalid file read over the WAV buffer
        self.assertEqual((fx.word(SELECTED), fx.word(LENGTH)), (1, (len(wav) - 44) * 12))
        fx.calls.clear()
        fx.set(VOLUME, 4)                                       # 50%
        self.assertEqual(fx.call(fx.f['rescale']), 1)
        self.assertIn('0x10338414', fx.calls)                   # read SHUTTER/1.WAV again
        self.assertEqual(fx.word(RESULT), 0)
        self.assertEqual(list(self._pcm(fx)), self._expected(self.SAMPLES, 50))

    def test_rescale_without_a_sound_only_keeps_the_setting(self):
        from z30_extensions.features.menu.layout import RESULT, VOLUME
        fx = self._fixture({})
        fx.set(VOLUME, 2)
        fx.calls.clear()
        self.assertEqual(fx.call(fx.f['rescale']), 1)
        self.assertEqual(fx.word(RESULT), 0)
        self.assertNotIn('0x103382a2', fx.calls)

    def test_volume_persists_in_the_unified_record(self):
        from z30_extensions.features.menu.layout import CONFIG_MAGIC, ENABLED, LENGTH, SELECTED, VOLUME
        from z30_extensions.host.config import CFG_CAMERA_PATH, unpack_config
        wav = self._wav(self.SAMPLES)
        files = {'A:\\SHUTTER\\1.WAV': wav}
        first = self._fixture(files)
        self.assertEqual(first.call(first.f['load'], (1,)), 1)
        first.set(ENABLED, 1)
        first.set(VOLUME, 5)                                    # 75%
        self.assertEqual(first.call(first.f['save_settings']), 1)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[CONFIG_MAGIC], (1, 1, 5, 0))
        second = self._fixture(files)                           # fresh RAM boot restores, then loads
        self.assertEqual((second.word(ENABLED), second.word(SELECTED), second.word(VOLUME)), (1, 1, 5))
        self.assertEqual(second.word(LENGTH), (len(wav) - 44) * 12)
        self.assertEqual(list(self._pcm(second)), self._expected(self.SAMPLES, 75))

    def test_old_and_out_of_range_records_restore_full_volume(self):
        from z30_extensions.features.menu.layout import CONFIG_MAGIC, ENABLED, SELECTED, VOLUME
        from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config
        wav = self._wav(self.SAMPLES)
        for third in (0, 6, 0xFFFFFFFF):                        # 0: records written before the volume
            with self.subTest(third=third):
                files = {'A:\\SHUTTER\\1.WAV': wav,
                         CFG_CAMERA_PATH: pack_config({CONFIG_MAGIC: (1, 1, third, 0)})}
                fx = self._fixture(files)
                self.assertEqual((fx.word(ENABLED), fx.word(SELECTED), fx.word(VOLUME)), (1, 1, 0))
                self.assertEqual(list(self._pcm(fx)), self._expected(self.SAMPLES, 100))

    def test_shot_hook_preserves_pixel_mapping_branch(self):
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (
            UC_ARM_REG_CPSR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
            UC_ARM_REG_R2, UC_ARM_REG_R5, UC_ARM_REG_R9, UC_ARM_REG_SP,
        )
        from z30_extensions.platform.z30_120 import BASE

        # Stock blx r2 (0x1007259e) and b #0x100724f2 (0x100725a0) must stay untouched.
        off = 0x1007259E - BASE
        self.assertEqual(self.image[off:off + 4], bytes.fromhex('9047 a7e7'))

        def run_path(start, *, cb_ptr, r9=0x12340000):
            fx = self._fixture({})
            calls = []
            CALLBACK = 0x20001000
            STOP = 0x100724F2
            STATE = 0x20002000
            fx.map(CALLBACK, 0x1000)
            fx.map(STATE, 0x1000)
            fx.u.mem_write(CALLBACK, bytes.fromhex('7047'))
            fx.u.mem_write(STATE + 4, cb_ptr.to_bytes(4, 'little'))
            trigger = fx.f['trigger'] & ~1

            def hook(u, addr, size, _):
                if addr == CALLBACK:
                    calls.append(('cb', u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
                    fx.ret(0)
                elif addr == trigger:
                    calls.append(('trigger',))
                    fx.ret(0)

            fx.u.hook_add(UC_HOOK_CODE, hook)
            fx.u.reg_write(UC_ARM_REG_CPSR, 0x30)
            fx.u.reg_write(UC_ARM_REG_SP, 0x20002800)
            fx.u.reg_write(UC_ARM_REG_R5, STATE)
            fx.u.reg_write(UC_ARM_REG_R2, CALLBACK | 1 if cb_ptr else 0)
            fx.u.reg_write(UC_ARM_REG_R9, r9)
            fx.u.emu_start(start | 1, STOP, count=2000)
            self.assertEqual(fx.u.reg_read(UC_ARM_REG_PC), STOP)
            return calls

        CALLBACK = 0x20001000
        # 1. Pixel-mapping branch (0x10072466 -> 0x1007259e) must invoke the frame callback.
        calls = run_path(0x10072462, cb_ptr=CALLBACK | 1, r9=0x04190009)
        self.assertEqual(calls, [('cb', 0x04190009, 0x20002800)])
        # 2. Normal shot path (0x10072592) with callback invokes it with 0x04190004 and triggers sound.
        calls = run_path(0x10072592, cb_ptr=CALLBACK | 1)
        self.assertEqual(calls, [('cb', 0x04190004, 0x20002800), ('trigger',)])
        # 3. Normal shot path with NULL callback skips cleanly to 0x100724f2.
        calls = run_path(0x10072592, cb_ptr=0)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
