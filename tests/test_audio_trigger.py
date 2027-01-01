# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
from pathlib import Path
import struct
import tempfile
import unittest
import wave

from tools.audio_trigger_lab import block_level, demo_levels, read_levels, replay, replay_blocks, wav_levels
from tools.trigger_rule import Trigger


class AudioTests(unittest.TestCase):
    def test_first_transient_uses_start_of_block(self):
        self.assertEqual(replay(demo_levels(), epoch=8, start=12), Trigger(8, 412))
        self.assertEqual(replay(demo_levels(), start=0xFFFFFF9C), Trigger(1, 300))

    def test_silence_dc_and_single_bad_sample(self):
        for block in [bytes(160), struct.pack('<80h', *([21000] * 80)), b'\x00\x80' + bytes(158)]:
            self.assertIsNone(replay([0] * 20 + [block_level(block, 1)]))

    def test_continuous_noise_does_not_arm(self):
        self.assertIsNone(replay([14000] * 100))
        self.assertIsNone(replay([0] * 9 + [14000] * 100))

    def test_stereo_does_not_cancel_or_mix_channels(self):
        for left, right in [(0, 10000), (-10000, 0), (-10000, 10000)]:
            pcm = struct.pack('<4h', left, right, -left, -right)
            self.assertEqual(block_level(pcm, 2), 10000)

    def write(self, rate=8000, channels=1, width=2):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'input.wav'
        with wave.open(str(path), 'wb') as out:
            out.setparams((channels, width, rate, 0, 'NONE', ''))
            out.writeframes(bytes((rate // 5) * channels * width))
            pair = struct.pack('<2h', 11000, -11000) if channels == 1 else struct.pack('<4h', 0, 11000, 0, -11000)
            out.writeframes(pair * (rate // 100))
        return path

    def test_wav_rates_and_channels(self):
        for rate in [8000, 16000, 44100, 48000, 96000]:
            for channels in [1, 2]:
                with self.subTest(rate=rate, channels=channels):
                    self.assertEqual(replay(wav_levels(self.write(rate, channels))), Trigger(1, 200))

    def test_levels_without_recording_audio(self):
        quiet = ''.join(f'{t},{t + 10},100\n' for t in range(0, 100, 10))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'trace.csv'
            for arrival, expected in [(124, Trigger(1, 100)), (131, None)]:
                path.write_text(f'tick_ms,received_ms,level\n{quiet}100,{arrival},9000\n')
                self.assertEqual(replay_blocks(read_levels(path)), expected)
            for line in ['1,2', '1,2,invalid', '-1,0,1', '1,2,32768']:
                path.write_text(f'tick_ms,received_ms,level\n{line}\n')
                with self.assertRaisesRegex(ValueError, 'line 2'):
                    replay_blocks(read_levels(path))

    def test_reject_invalid_input_and_truncation(self):
        for path in [self.write(width=1), self.write(channels=3), self.write(rate=8001)]:
            with self.assertRaises(ValueError):
                list(wav_levels(path))
        path = self.write()
        path.write_bytes(path.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, 'truncated'):
            list(wav_levels(path))
        with self.assertRaises(ValueError):
            block_level(bytes(3), 2)
