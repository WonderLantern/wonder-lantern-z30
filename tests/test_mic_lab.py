# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import csv
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from research.precapture.impact import QUIET_ROOM, Settings, compare
from research.precapture.virtual_mic import SCENES, Format, Scene, packets, render
from tools.mic_lab import evaluate, inspect_levels, replay_wav, simulate, varied


class LabTests(unittest.TestCase):
    def test_synthetic_files_round_trip_and_never_overwrite_a_capture(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'samples'
            args = SimpleNamespace(command='demo', save=folder, seed=172)
            report = simulate(args, Settings())
            self.assertTrue(report['synthetic'])
            self.assertEqual(report, json.loads((folder / 'summary.json').read_text()))
            self.assertEqual(report['trigger_ms'], {'hits': report['targets'], 'false_positives': 0})
            self.assertEqual(report['local_noise']['marker_5ms'], 0)
            with (folder / 'results.csv').open(newline='') as f:
                self.assertEqual(len(list(csv.DictReader(f))), len(SCENES))
            self.assertTrue(inspect_levels(folder / 'clap.csv')['timing_ok'])
            self.assertFalse(inspect_levels(folder / 'clap.csv')['flat'])
            self.assertTrue(inspect_levels(folder / 'silence.csv')['flat'])
            audio = folder / 'clap.wav'
            self.assertEqual(replay_wav(audio, Settings())['trigger_ms'], 210)
            self.assertEqual(replay_wav(folder / 'distant.wav', QUIET_ROOM)['trigger_ms'], 210)
            before = audio.read_bytes()
            with self.assertRaises(FileExistsError):
                simulate(args, Settings())
            self.assertEqual(audio.read_bytes(), before)
            audio.write_bytes(before[:-1])
            with self.assertRaisesRegex(ValueError, 'truncated'):
                replay_wav(audio, Settings())

    def test_no_data_gap_duplicates_latency_and_cadence(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'mic.csv'

            def inspect(rows):
                path.write_text('tick_ms,received_ms,level\n' + rows, encoding='utf-8')
                return inspect_levels(path)

            self.assertFalse(inspect('')['timing_ok'])
            good = ''.join(f'{i},{i + 10},150\n' for i in range(0, 200, 10))
            self.assertTrue(inspect(good)['timing_ok'])
            for line, field in [
                ('210,220,1', 'missing'),
                ('190,206,1', 'out_of_order'),
                ('200,209,1', 'early'),
                ('200,231,1', 'stale'),
                ('201,217,1', 'irregular'),
                ('200,199,1', 'out_of_order'),
            ]:
                with self.subTest(field=field):
                    result = inspect(good + line + '\n')
                    self.assertFalse(result['timing_ok'])
                    self.assertEqual(result[field], 1)
            self.assertEqual(inspect('10,21,1\n20,32,1\n')['missing'], 1)

    def test_sweep_is_repeatable_including_edge_cases(self):
        for name, seed in [('pop', 10057), ('clap', 10009), ('right', 10002), ('double', 10094)]:
            with self.subTest(scene=name, seed=seed):
                trial = varied(name, seed, Settings())
                row = evaluate(trial)
                self.assertEqual(evaluate(trial), row)
                self.assertLessEqual(abs(row['trigger_ms'] - row['onset_ms']), 10)
                self.assertLessEqual(row['decision_ms'] - row['trigger_ms'], 45)

    def test_delayed_control_information_cannot_retract_a_decision(self):
        fmt = Format()
        stream = list(packets(render(Scene('switch'), fmt), fmt))
        self.assertIsNone(compare(stream, fmt, inhibit=(218, 268)).trigger_ms)
        self.assertEqual(compare(stream, fmt, inhibit=(253, 303)).trigger_ms, 210)

    def test_stale_input_rearms_only_after_new_quiet(self):
        fmt = Format(8000, 1)
        source = render(Scene('clap'), fmt)
        stream = list(packets(source, fmt, sizes=(fmt.frames,), lag_ms=21, jitter_ms=0))
        result = compare(stream, fmt)
        self.assertIsNone(result.trigger_ms)
        self.assertEqual(result.stats.complete, result.stats.stale)
