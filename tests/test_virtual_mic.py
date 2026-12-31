# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import unittest
from dataclasses import replace
from random import Random

from research.precapture.impact import QUIET_ROOM, Framer, Impact, Settings
from research.precapture.virtual_mic import CONTROLS, TARGETS, Format, Packet, Scene, packets, render
from tools.audio_trigger_lab import BLOCK_MS


def collect(stream, fmt, **kwargs):
    framer = Framer(fmt, **kwargs)
    return [b for p in stream for b in framer.feed(p)], framer.stats


class InputTests(unittest.TestCase):
    def test_callbacks_reassemble_pcm_exactly(self):
        for rate in (8000, 16000, 32000, 44100, 48000, 96000):
            for channels in (1, 2):
                with self.subTest(rate=rate, channels=channels):
                    fmt = Format(rate, channels)
                    src = render(Scene('ball', duration_ms=287), fmt)
                    sizes = (1, fmt.frames, 23, fmt.frames // 2, 9)
                    blocks, stats = collect(packets(src, fmt, sizes=sizes), fmt)
                    self.assertEqual([b.tick for b in blocks], list(range(0, 280, 10)))
                    self.assertEqual(b''.join(b.pcm for b in blocks), src[: 28 * fmt.frames * fmt.stride])
                    self.assertEqual((stats.lost_frames, stats.rejected, stats.stale), (0, 0, 0))
                    self.assertTrue(all(BLOCK_MS <= b.received - b.tick <= 30 for b in blocks))

    def test_incomplete_intervals_cannot_bridge_a_gap(self):
        fmt = Format(8000, 1)
        samples = Random(52).randbytes(6400)
        stream = list(packets(samples, fmt, sizes=(43, 12, 51, 80)))
        for i in range(len(stream) - 1):
            with self.subTest(lost_packet=i):
                blocks, stats = collect(stream[:i] + stream[i + 1 :], fmt)
                start = stream[i].first
                end = stream[i + 1].first
                self.assertEqual(stats.lost_frames, end - start)
                self.assertEqual(
                    [b.tick for b in blocks], [t * 10 for t in range(40) if (t + 1) * 80 <= start or t * 80 >= end]
                )
                for block in blocks:
                    self.assertEqual(block.pcm, samples[block.tick * 16 : (block.tick + 10) * 16])

    def test_foreign_early_overlapping_and_reversed_callbacks(self):
        fmt = Format(8000, 1)
        a = Packet(0, 15, b'aa' * 40)
        b = Packet(40, 16, b'bb' * 40)
        stream = [
            replace(a, epoch=2),
            replace(a, received_ms=4),
            a,
            a,
            replace(b, first=39),
            replace(b, received_ms=14),
            b,
        ]
        blocks, stats = collect(stream, fmt)
        self.assertEqual(stats.rejected, 5)
        self.assertEqual([s.pcm for s in blocks], [a.pcm + b.pcm])

    def test_overrun_discards_only_old_whole_blocks(self):
        fmt = Format(8000, 1)
        blocks, stats = collect([Packet(0, 50, bytes(800))], fmt)
        self.assertEqual((stats.complete, stats.stale), (5, 2))
        self.assertEqual([b.tick for b in blocks], [20, 30, 40])

    def test_invalid_inputs_are_rejected(self):
        for rate, channels in [(7999, 1), (8001, 2), (48000, 3), (96100, 1)]:
            with self.assertRaises(ValueError):
                Format(rate, channels)
        for bad in [b'', b'x', bytes(4100)]:
            with self.assertRaises(ValueError):
                list(Framer(Format()).feed(Packet(0, 20, bad)))
        for config in (dict(quiet=3500), dict(settle=0), dict(max_age=9), dict(deadline=46)):
            with self.assertRaises(ValueError):
                Settings(**config)
        with self.assertRaises(ValueError):
            Framer(Format(), epoch=0)
        for sizes in ((), (0,), (1025,)):
            with self.assertRaises(ValueError):
                list(packets(bytes(40), Format(), sizes=sizes))


class DetectionTests(unittest.TestCase):
    def run_scene(self, scene, *, fmt=Format(), config=Settings(), block_filter=None, inhibit_at=None):
        source = render(scene, fmt)
        events = []
        detector = Impact(fmt, config)
        frames, _ = collect(packets(source, fmt, sizes=(fmt.frames,), lag_ms=0, jitter_ms=0), fmt)
        for block in frames:
            if block.tick == inhibit_at:
                detector.inhibit(block.tick + 50)
            if block_filter:
                block = block_filter(block)
                if block is None:
                    continue
            tick = detector.feed(block)
            if tick is not None:
                events.append((tick, block.received))
        return events

    def test_single_boundary_even_for_repeated_and_inverted_sources(self):
        for name in TARGETS:
            with self.subTest(scene=name):
                events = self.run_scene(Scene(name))
                self.assertEqual(len(events), 1)
                tick, delivery = events[0]
                self.assertEqual(tick, 210)
                self.assertLessEqual(delivery - tick, Settings().deadline)

    def test_controls_do_not_trigger(self):
        for name in CONTROLS + ('button', 'hiss'):
            with self.subTest(scene=name):
                self.assertEqual(self.run_scene(Scene(name)), [])

    def test_onset_near_block_edges(self):
        for phase in range(10):
            with self.subTest(phase=phase):
                events = self.run_scene(Scene('clap', onset_ms=180 + phase))
                self.assertEqual(len(events), 1)
                self.assertLessEqual(abs(events[0][0] - 180 - phase), 10)

    def test_need_contiguous_quiet_and_confirmation(self):
        self.assertEqual(self.run_scene(Scene('clap', onset_ms=73)), [])
        for missing in (160, 210, 220):
            with self.subTest(missing=missing):
                self.assertEqual(
                    self.run_scene(Scene('clap'), block_filter=lambda b: None if b.tick == missing else b), []
                )
        self.assertEqual(self.run_scene(Scene('clap', duration_ms=220)), [])
        self.assertEqual(self.run_scene(Scene('clap'), config=Settings(max_age=15, deadline=19)), [])

    def test_operation_marker_cancels_pending_but_allows_rearm(self):
        self.assertTrue(self.run_scene(Scene('switch')))
        self.assertEqual(self.run_scene(Scene('switch'), inhibit_at=220), [])
        self.assertTrue(self.run_scene(Scene('clap'), inhibit_at=0))
        self.assertEqual(self.run_scene(Scene('clap'), inhibit_at=150), [])

    def test_quiet_room_profile_is_opt_in(self):
        distant = Scene('distant')
        self.assertEqual(self.run_scene(distant), [])
        self.assertEqual(self.run_scene(distant, config=QUIET_ROOM), [(210, 230)])
