# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import unittest

from tools.trigger_rule import LevelRule, OneShot, Trigger


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.rule = LevelRule(low=10, high=30, quiet_blocks=2, period_ms=10, max_age_ms=25)
        self.gate = OneShot(self.rule, epoch=7, start=100)

    def feed(self, tick, level, epoch=7, lag=10):
        return self.gate.feed(epoch, tick, level, now=(tick + lag) & 0xFFFFFFFF)

    def test_must_settle_before_high_and_fire_only_once(self):
        for tick, level in enumerate([31, 10, 11, 30, 10, 10, 29], 10):
            self.assertIsNone(self.feed(tick * 10, level))
        self.assertEqual(self.feed(170, 30, lag=25), Trigger(7, 170))
        for tick, level in [(180, 0), (190, 0), (200, 31)]:
            self.assertIsNone(self.feed(tick, level))

    def test_stale_future_reordered_and_foreign_samples_do_not_vote(self):
        self.assertIsNone(self.feed(90, 0))
        self.assertIsNone(self.feed(100, 0))
        self.assertIsNone(self.feed(100, 0))
        self.assertIsNone(self.feed(110, 40))
        self.feed(120, 0)
        self.feed(130, 0)
        self.assertIsNone(self.feed(140, 31, epoch=6))
        self.assertIsNone(self.feed(140, 31, lag=26))
        self.assertIsNone(self.feed(140, 31, lag=-1))
        self.assertIsNone(self.feed(140, 31, lag=9))
        self.assertIsNone(self.feed(110, 31))
        self.assertEqual(self.feed(140, 31), Trigger(7, 140))

    def test_gap_requires_fresh_quiet_run(self):
        self.feed(100, 0)
        self.feed(110, 0)
        self.assertIsNone(self.feed(130, 40))
        self.feed(140, 0)
        self.feed(150, 0)
        self.assertEqual(self.feed(160, 40), Trigger(7, 160))

    def test_cancel_is_final(self):
        self.feed(100, 0)
        self.feed(110, 0)
        self.gate.cancel()
        self.assertIsNone(self.feed(120, 31))

    def test_clock_wrap(self):
        self.gate = OneShot(self.rule, epoch=7, start=0xFFFFFFF0)
        self.feed(0xFFFFFFF0, 0)
        self.feed(0xFFFFFFFA, 0)
        self.assertEqual(self.feed(4, 31), Trigger(7, 4))

    def test_reject_invalid_rules_and_epoch(self):
        for args in [
            (-1, 2, 1, 1, 0),
            (1, 1, 2, 3, 4),
            (0, 1, 0, 1, 2),
            (0, 2, 1, 0, 2),
            (0, 1, 1, 1, -1),
            (0, 1, 1, 10, 9),
        ]:
            with self.assertRaises(ValueError):
                LevelRule(*args)
        with self.assertRaises(ValueError):
            OneShot(self.rule, 0, 0)
