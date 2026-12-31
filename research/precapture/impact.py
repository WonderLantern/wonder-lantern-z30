# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline PCM burst adapter and reference for mic_stream.c."""

from dataclasses import dataclass
from struct import unpack

from tools.audio_trigger_lab import BLOCK_MS, DEFAULT_RULE, block_level
from tools.trigger_rule import HALF_RANGE, MASK, OneShot
from .virtual_mic import Format, Packet


@dataclass(frozen=True)
class Settings:
    quiet: int = 2200
    attack: int = 3500
    settle: int = DEFAULT_RULE.quiet_blocks
    max_age: int = DEFAULT_RULE.max_age_ms
    deadline: int = 45

    def __post_init__(self):
        if not 0 < self.quiet < self.attack <= 32767 or not 1 <= self.settle <= 100:
            raise ValueError('invalid impulse thresholds')
        if not BLOCK_MS <= self.max_age <= self.deadline <= 45:
            raise ValueError('invalid timing budget')


QUIET_ROOM = Settings(quiet=800, attack=850)


@dataclass(frozen=True)
class Block:
    tick: int
    received: int
    pcm: bytes


@dataclass
class Stats:
    lost_frames: int = 0
    rejected: int = 0
    stale: int = 0
    complete: int = 0


class Framer:
    """Only deliver whole 10 ms intervals aligned to the burst's first sample."""

    def __init__(self, fmt: Format, epoch=1, max_age=DEFAULT_RULE.max_age_ms):
        if not 0 < epoch <= MASK:
            raise ValueError('invalid burst epoch')
        self.fmt, self.epoch, self.max_age = fmt, epoch, max_age
        self.stats = Stats()
        self.expected = self.last_rx = 0
        self.pending = bytearray()

    def feed(self, packet: Packet):
        fmt = self.fmt
        count, remainder = divmod(len(packet.pcm), fmt.stride)
        if remainder or not 0 < count <= 1024:
            raise ValueError('invalid PCM packet')
        end = packet.first + count
        if (
            packet.epoch != self.epoch
            or packet.first < self.expected
            or end > MASK
            or not self.last_rx <= packet.received_ms < HALF_RANGE
            or packet.received_ms * fmt.rate < end * 1000
        ):
            self.stats.rejected += 1
            return
        if packet.first != self.expected:
            self.stats.lost_frames += packet.first - self.expected
            self.pending.clear()
        self.expected, self.last_rx = end, packet.received_ms
        pos = packet.first
        if not self.pending:
            pos += -pos % fmt.frames
        while pos < end:
            stop = min(end, pos + fmt.frames - pos % fmt.frames)
            self.pending.extend(packet.pcm[(pos - packet.first) * fmt.stride : (stop - packet.first) * fmt.stride])
            pos = stop
            if pos % fmt.frames == 0:
                tick = (pos // fmt.frames - 1) * BLOCK_MS
                self.stats.complete += 1
                pcm = bytes(self.pending)
                self.pending.clear()
                if packet.received_ms - tick > self.max_age:
                    self.stats.stale += 1
                else:
                    yield Block(tick, packet.received_ms, pcm)


def broadband(diff, stride):
    """A pure tone predicts the sum of its two neighbors from the center sample."""
    x = [d >> 7 for d in diff]
    mid = x[stride:-stride]
    sides = [a + b for a, b in zip(x, x[2 * stride :])]
    energy = sum(v * v for v in mid)
    cross = sum(v * w for v, w in zip(mid, sides))
    residual = energy * sum(v * v for v in sides) - cross * cross
    return energy > 0 and 4 * residual >= energy * energy


def energy(pcm, fmt, attack):
    """Return the strongest short-lag difference energy and its onset eligibility."""
    n = fmt.frames
    lag = (n + 40) // 80
    samples = unpack(f'<{n * fmt.channels}h', pcm)
    best = (0, False, 0)
    for ch in range(fmt.channels):
        data = samples[ch :: fmt.channels]
        diff = [a - b for a, b in zip(data[lag:], data)]
        power = sum(d * d for d in diff)
        ac = n * sum(v * v for v in data) - sum(data) ** 2
        active = sum(abs(d) >= attack for d in diff)
        sharp = power * n * 2 >= ac and active * 20 >= n and power >= 3 * max(map(abs, diff)) ** 2
        if sharp:
            rising = sum(d * d for d in diff if d > 0)
            sharp = 8 * min(rising, power - rising) >= power and broadband(diff, (n + 80) // 160)
        if (power, sharp) > best[:2]:
            best = (power, sharp, sum(d * d for d in diff[: n // 2 - lag]))
    return best


class Impact:
    """One arm, one decision. Confirm decay before the queue can discard an older frame."""

    def __init__(self, fmt: Format, settings=Settings()):
        self.fmt, self.cfg = fmt, settings
        self.previous = self.trigger = None
        self.blocked_until = 0
        self._reset()

    def inhibit(self, until_ms):
        """Discard pending decisions around a known local button or motor operation."""
        self.blocked_until = max(self.blocked_until, until_ms)
        self._reset()

    def _reset(self):
        self.quiet = self.background = self.peak = 0
        self.candidate = self.hint = None

    def feed(self, block: Block):
        if self.trigger is not None or block.tick < self.blocked_until:
            return None
        if self.previous is not None and block.tick != self.previous + BLOCK_MS:
            self._reset()
        self.previous = block.tick
        cfg = self.cfg
        power, sharp, first_half = energy(block.pcm, self.fmt, cfg.attack)
        quiet_limit = cfg.quiet**2 * self.fmt.frames
        late = first_half * 2 <= quiet_limit < power
        if self.candidate is not None:
            if block.received - self.candidate <= cfg.deadline and power * 10 <= self.peak * (
                7 if self.peak >= 30000**2 * self.fmt.frames else 6
            ):
                self.trigger = self.candidate
                return self.trigger
            if block.tick - self.candidate >= 2 * BLOCK_MS or block.received - self.candidate >= cfg.deadline:
                self._reset()
            else:
                self.peak = max(self.peak, power)
        elif (
            self.quiet >= cfg.settle
            and sharp
            and power >= cfg.attack**2 * self.fmt.frames
            and power >= 9 * self.background
        ):
            self.candidate = self.hint or block.tick + (BLOCK_MS // 2 if late else 0)
            self.peak = power
        elif self.quiet >= cfg.settle and self.hint is None and late:
            self.hint = block.tick + BLOCK_MS // 2
        else:
            self.hint = None
            if power <= quiet_limit:
                self.quiet = min(self.quiet + 1, cfg.settle)
            else:
                self.quiet = 0
            self.background = (self.background * 7 + power) // 8
        return None


@dataclass(frozen=True)
class Result:
    trigger_ms: int | None
    decision_ms: int | None
    level_trigger_ms: int | None
    stats: Stats


def compare(stream, fmt, *, epoch=1, settings=Settings(), levels=None, inhibit=None):
    """Replay identical input through the transient detector and the original RMS gate."""
    framer = Framer(fmt, epoch, settings.max_age)
    impact = Impact(fmt, settings)
    gate = OneShot(DEFAULT_RULE, epoch, 0)
    decision = baseline = None
    for p in stream:
        if inhibit is not None and p.received_ms >= inhibit[0]:
            impact.inhibit(inhibit[1])
            inhibit = None
        for b in framer.feed(p):
            level = block_level(b.pcm, fmt.channels)
            if levels is not None:
                levels.append((b.tick, b.received, level))
            if gate.feed(epoch, b.tick, level, now=b.received):
                baseline = b.tick
            if impact.feed(b) is not None:
                decision = b.received
    return Result(impact.trigger, decision, baseline, framer.stats)
