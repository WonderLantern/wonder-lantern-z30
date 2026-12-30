# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

"""Synthetic utterances only. No microphone, camera, downloaded models or local corpus required."""

import csv
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock
import wave

try:
    import numpy as np
except ImportError:
    np = None

if np is not None:
    from research.voice.data import COMMANDS, NEGATIVE_HINTS, OTHER, PROMPTS, RATE, SHAPE, clips, features, read_pcm
    from research.voice.network import calibrate, classify, load, scores, shapes
    from research.voice.recognize import Recognizer, command
    from research.voice.tinyasr import trim_silence
    from tools.voice_lab import add_noise, evaluate


@unittest.skipIf(np is None, 'requires NumPy')
class InputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_whole_command(self):
        for text, label in COMMANDS.items():
            self.assertEqual(command(' '.join(text) + '！'), label)
            self.assertEqual(command(text + '。'), label)
            for other in ('不要' + text, text + '吗', text + '？', text + text, text + '。取消', text + '，嗯。'):
                self.assertEqual(command(other), 0, other)
        negatives = OTHER + PROMPTS['unseen'] + PROMPTS['challenge']
        self.assertTrue(set(NEGATIVE_HINTS) <= set(negatives))
        self.assertEqual(len(set(negatives)), len(negatives))
        for phrase in ['', *negatives]:
            self.assertEqual(command(phrase), 0, phrase)

    def test_silence_trim_preserves_last_activity_and_quiet_suffix(self):
        pcm = np.zeros(RATE, dtype=np.int16)
        pcm[0:480] = 30000
        pcm[8000:8160] = -500
        trimmed = trim_silence(pcm)
        np.testing.assert_array_equal(trimmed, pcm[: 8160 + 2560])
        self.assertEqual(len(trim_silence(pcm[:85])), 85)
        self.assertEqual(len(trim_silence(np.zeros_like(pcm))), len(pcm))

    def test_wav_bounds_and_format(self):
        path = self.folder / 'clip.wav'
        for n, ch, width, rate in (
            (0, 1, 2, RATE),
            (1, 2, 2, RATE),
            (1, 1, 1, RATE),
            (1, 1, 2, 8000),
            (4 * RATE + 1, 1, 2, RATE),
            (4 * RATE, 1, 2, RATE),
        ):
            with wave.open(str(path), 'wb') as out:
                out.setparams((ch, width, rate, 0, 'NONE', 'not compressed'))
                out.writeframes(bytes(n * ch * width))
            if n == 4 * RATE:
                self.assertEqual(read_pcm(path).shape, (n,))
            else:
                with self.assertRaises(ValueError):
                    read_pcm(path)
        path.write_bytes(path.read_bytes()[:-2])
        with self.assertRaisesRegex(ValueError, 'truncated'):
            read_pcm(path)

    def test_manifest_detects_overlap_duplicate_bad_split_and_parent(self):
        def manifest(row):
            with (self.folder / 'clips.csv').open('w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow(('file', 'text', 'speaker', 'split'))
                writer.writerow(('a.wav', PROMPTS['shoot'], 'A', 'train'))
                writer.writerow(row)
            return clips(self.folder)

        self.assertEqual([r.label for r in manifest(('b.wav', PROMPTS['cancel'], 'B', 'test'))], [1, 2])
        for row in (
            ('b.wav', 'no', 'A', 'test'),
            ('a.wav', 'no', 'B', 'test'),
            ('../b.wav', 'no', 'B', 'test'),
            ('b.wav', 'no', 'B', 'other'),
            ('b.wav', '', 'B', 'test'),
        ):
            with self.assertRaises(ValueError):
                manifest(row)

    def test_deterministic_noise(self):
        pcm = np.full(RATE, 1024, dtype=np.int16)
        ref = add_noise(pcm, 15, 41)
        np.testing.assert_array_equal(ref, add_noise(pcm, 15, 41))
        self.assertAlmostEqual(20 * np.log10(1024 / np.std(ref)), 15, places=1)

    def test_development_margin_rejects_wrong_action_and_caps_false_positives(self):
        labels = np.array([0] * 100 + [1, 2])
        scores = np.array([[100, 10, 20]] * 100 + [[0, 99, 10], [0, 10, 99]])
        self.assertEqual(calibrate(scores, labels), 32)
        scores[:4] = [[0, 100, 0], [0, 80, 0], [0, 42, 0], [0, 42, 0]]
        margin = calibrate(scores, labels)
        self.assertEqual(margin, 43)
        self.assertEqual(np.count_nonzero(classify(scores, margin)[:100]), 2)
        scores[-1] = [0, 63, 0]
        self.assertEqual(calibrate(scores, labels), 64)

    def test_ties_and_boundary(self):
        logits = np.array([[5, 12, 12], [10, 18, 3], [8, 5, 15], [20, 15, 9]])
        self.assertEqual(list(classify(logits, 8)), [0, 1, 0, 0])


def model_files(folder, *, bias=128, random=False):
    rng = np.random.default_rng(173)
    params = {}
    for i, shape in shapes():
        params[f'w{i}'] = rng.integers(-24, 25, shape, dtype=np.int8) if random else np.zeros(shape, dtype=np.int8)
        params[f'b{i}'] = np.zeros(shape[0], dtype=np.int32)
        params[f's{i}'] = np.uint8(7)
    params['b3'][1] = bias * 128
    np.savez(folder / 'model.npz', **params)
    (folder / 'training.json').write_text(json.dumps(dict(commands=COMMANDS, margin=64)), encoding='utf-8')
    return params


def sample():
    x = np.zeros(RATE, dtype=np.int16)
    x[2000:12500] = np.random.default_rng(173).integers(-26000, 26000, 10500, dtype=np.int16)
    return x


@unittest.skipUnless(
    np is not None and sys.platform.startswith('linux') and shutil.which('cc'), 'requires Linux, cc and NumPy'
)
class VoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.params = model_files(self.folder)
        self.model = Recognizer(self.folder)

    def test_feature_gate(self):
        self.assertEqual(features(sample()).shape, SHAPE)
        self.assertTrue(features(sample()).any())
        for x in (
            sample()[:240],
            np.zeros(RATE, dtype=np.int16),
            np.full(RATE, 32767, dtype=np.int16),
            np.full(RATE, -32768, dtype=np.int16),
            np.tile(sample(), 4),
        ):
            self.assertFalse(features(x).any())
        for x in (sample().astype(float), sample().reshape(2, -1), np.zeros(4 * RATE + 1, dtype=np.int16)):
            with self.assertRaises(ValueError):
                features(x)

    def test_invalid_network(self):
        for key, value in (
            ('w0', np.ones(3)),
            ('s1', np.uint8(0)),
            ('s1', np.uint8(31)),
            ('b3', np.full(3, 2**29, dtype=np.int32)),
        ):
            np.savez(self.folder / 'model.npz', **(self.params | {key: value}))
            with self.assertRaises(ValueError):
                load(self.folder / 'model.npz')

    def test_reject_incompatible_vocabulary_or_margin(self):
        for words, margin in (({}, 64), (COMMANDS, 0), (COMMANDS, True), (COMMANDS, 2**32)):
            (self.folder / 'training.json').write_text(
                json.dumps(dict(commands=words, margin=margin)), encoding='utf-8'
            )
            with self.assertRaises(ValueError):
                Recognizer(self.folder)

    def test_consensus_requires_both_recognizers(self):
        x = sample()
        local = self.model.decide(x)
        self.assertEqual((local.small, local.asr, local.consensus), ('shoot', None, 'ignore'))
        peer = Mock()
        for text, want in [
            (PROMPTS['cancel'], 'ignore'),
            ('不要' + PROMPTS['shoot'], 'ignore'),
            (PROMPTS['shoot'], 'shoot'),
        ]:
            peer.transcribe.return_value = text
            self.assertEqual(self.model.decide(x, peer).consensus, want)
        silence = self.model.decide(np.zeros_like(x), peer)
        self.assertEqual((silence.small, silence.margin, silence.consensus), ('ignore', 0, 'ignore'))
        model_files(self.folder, bias=63)
        self.assertEqual(Recognizer(self.folder).decide(x, peer).consensus, 'ignore')

    def test_hints_alone_cannot_turn_a_different_utterance_into_a_command(self):
        peer = Mock()
        x = sample()
        for text in ('相机立即快照。', '相机一起拍照。', '相机立即拍照吗？', '', PROMPTS['cancel']):
            peer.transcribe.side_effect = [PROMPTS['shoot'], text]
            result = self.model.decide(x, peer)
            self.assertEqual(
                (result.candidate, result.unprompted, result.asr, result.consensus), ('shoot', text, 'ignore', 'ignore')
            )
        peer.transcribe.reset_mock()
        peer.transcribe.side_effect = ['不要拍照。']
        self.assertEqual(self.model.decide(x, peer).consensus, 'ignore')
        peer.transcribe.assert_called_once_with(x, hints=True)

    def test_report_counts_false_shot_and_keeps_previous_results(self):
        x = sample()
        with (self.folder / 'clips.csv').open('w', newline='', encoding='utf-8') as manifest:
            writer = csv.writer(manifest)
            writer.writerow(('file', 'text', 'speaker', 'split'))
            for i, phrase in enumerate(['别拍', *COMMANDS]):
                name = f'{i}.wav'
                writer.writerow((name, phrase, 'held-out', 'test'))
                with wave.open(str(self.folder / name), 'wb') as out:
                    out.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
                    out.writeframes(x.tobytes())
        dest = self.folder / 'results'
        report = evaluate(self.model, None, self.folder, 'test', None, dest)
        self.assertEqual(report['matrices']['small']['ignore']['shoot'], 1)
        self.assertEqual(json.loads((dest / 'summary.json').read_text(encoding='utf-8')), report)
        with self.assertRaises(FileExistsError):
            evaluate(self.model, None, self.folder, 'test', None, dest)

    def test_arm_and_host_agree_without_firmware(self):
        try:
            from research.voice.arm_lab import ArmVoice, compile_voice
        except ImportError as e:
            self.skipTest(str(e))
        model_files(self.folder, random=True)
        model = Recognizer(self.folder)
        try:
            arm = ArmVoice(compile_voice(model.layers), model.margin)
        except FileNotFoundError as e:
            self.skipTest(str(e))
        for x in (sample(), sample()[::-1], np.zeros(16000, dtype=np.int16)):
            data = features(x)
            logits = scores(data[None], model.layers)[0] if data.any() else np.zeros(3, dtype=int)
            label, values = arm.predict(x)
            self.assertEqual(values, tuple(logits))
            self.assertEqual(label, int(classify(logits[None], model.margin)[0]))
