# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One-shot level rules for offline pre-capture experiments. All ticks use the queue's 32-bit ms clock."""

from dataclasses import dataclass

MASK = (1 << 32) - 1
HALF_RANGE = 1 << 31


@dataclass(frozen=True)
class LevelRule:
    low: int
    high: int
    quiet_blocks: int
    period_ms: int
    max_age_ms: int

    def __post_init__(self):
        if not 0 <= self.low < self.high:
            raise ValueError('require 0 <= low < high')
        if self.quiet_blocks < 1 or not 0 < self.period_ms <= self.max_age_ms < HALF_RANGE:
            raise ValueError('invalid timing')


@dataclass(frozen=True)
class Trigger:
    epoch: int
    tick: int


class OneShot:
    """Create once per armed burst. A decision or cancellation is final."""

    def __init__(self, rule: LevelRule, epoch: int, start: int):
        if not 0 < epoch <= MASK or not 0 <= start <= MASK:
            raise ValueError('invalid burst')
        self.rule = rule
        self.epoch = epoch
        self.start = start
        self._previous = None
        self._quiet = 0
        self._closed = False

    def cancel(self):
        self._closed = True

    def feed(self, epoch: int, tick: int, level: int, *, now: int) -> Trigger | None:
        """Use the input block's start time for the boundary, never its delivery time."""
        if self._closed or epoch != self.epoch:
            return None
        if not 0 <= tick <= MASK or not 0 <= now <= MASK or level < 0:
            raise ValueError('invalid sample')
        rule = self.rule
        elapsed = (tick - self.start) & MASK
        age = (now - tick) & MASK
        if elapsed >= HALF_RANGE - 1 or not rule.period_ms <= age <= rule.max_age_ms:
            return None
        if self._previous is not None:
            if elapsed <= self._previous:
                return None
            if elapsed - self._previous != rule.period_ms:
                self._quiet = 0
        self._previous = elapsed
        if self._quiet == rule.quiet_blocks:
            if level >= rule.high:
                self._closed = True
                return Trigger(epoch, tick)
        elif level <= rule.low:
            self._quiet += 1
        else:
            self._quiet = 0
        return None
