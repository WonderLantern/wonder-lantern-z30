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

    def _fixture(self, files, **kwargs):
        from verify_sound_settings import Fixture
        return Fixture(self.stock, self.image, self.report, files, properties={}, **kwargs)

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


if __name__ == '__main__':
    unittest.main()
