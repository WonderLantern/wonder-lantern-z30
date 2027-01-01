# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay one armed pre-capture burst from PCM WAV, timestamped levels or synthetic audio."""

import argparse
import csv
from dataclasses import replace
import json
import math
from pathlib import Path
import struct
import wave

if __package__:
    from .trigger_rule import MASK, LevelRule, OneShot
else:
    from trigger_rule import MASK, LevelRule, OneShot


BLOCK_MS = 10
DEFAULT_RULE = LevelRule(low=1024, high=8192, quiet_blocks=10, period_ms=BLOCK_MS, max_age_ms=30)


def block_level(pcm: bytes, channels: int) -> int:
    """Largest per-channel AC RMS in signed 16-bit PCM units."""
    if channels not in (1, 2) or not pcm or len(pcm) % (2 * channels):
        raise ValueError('expected complete mono or stereo PCM16 frames')
    samples = struct.unpack(f'<{len(pcm) // 2}h', pcm)
    count = len(samples) // channels
    peak = 0
    for channel in range(channels):
        values = samples[channel::channels]
        power = count * sum(x * x for x in values) - sum(values) ** 2
        peak = max(peak, math.isqrt(power) // count)
    return peak


def block_frames(rate: int, channels: int) -> int:
    if channels not in (1, 2) or not 8000 <= rate <= 96000 or (rate * BLOCK_MS) % 1000:
        raise ValueError('expected mono/stereo PCM16, 8–96 kHz, integral 10 ms blocks')
    return rate * BLOCK_MS // 1000


def pcm_blocks(audio):
    if audio.getsampwidth() != 2:
        raise ValueError('expected PCM16')
    channels = audio.getnchannels()
    frames = block_frames(audio.getframerate(), channels)
    remaining = audio.getnframes()
    while remaining:
        size = min(frames, remaining)
        pcm = audio.readframes(size)
        if len(pcm) != size * channels * 2:
            raise ValueError('truncated WAV data')
        if size == frames:
            yield pcm
        remaining -= size


def wav_levels(path: Path):
    with wave.open(str(path), 'rb') as audio:
        for pcm in pcm_blocks(audio):
            yield block_level(pcm, audio.getnchannels())


def demo_levels():
    for level in [150] * 40 + [12000, 9000, 4000] + [150] * 20 + [15000]:
        yield block_level(struct.pack('<80h', *([level, -level] * 40)), 1)


def replay(levels, *, epoch=1, start=0, rule=DEFAULT_RULE):
    blocks = ((i * rule.period_ms, (i + 1) * rule.period_ms, level) for i, level in enumerate(levels))
    return replay_blocks(blocks, epoch=epoch, start=start, rule=rule)


def read_levels(path: Path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.reader(stream)
        if next(rows, None) != ['tick_ms', 'received_ms', 'level']:
            raise ValueError('expected tick_ms,received_ms,level')
        for row in rows:
            try:
                tick, received, level = map(int, row)
            except ValueError as exc:
                raise ValueError(f'invalid level record on line {rows.line_num}') from exc
            if not 0 <= tick <= MASK or not 0 <= received <= MASK or not 0 <= level <= 32767:
                raise ValueError(f'out-of-range level record on line {rows.line_num}')
            yield tick, received, level


def replay_blocks(blocks, *, epoch=1, start=0, rule=DEFAULT_RULE):
    gate = OneShot(rule, epoch, start)
    for tick, received, level in blocks:
        event = gate.feed(epoch, (start + tick) & MASK, level, now=(start + received) & MASK)
        if event is not None:
            return event
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--wav', type=Path, help='16-bit PCM, mono or stereo')
    source.add_argument('--levels', type=Path, help='CSV of tick_ms,received_ms,level relative to burst start')
    source.add_argument('--demo', action='store_true', help='simulate a transient 400 ms into the burst')
    parser.add_argument('--high', type=int, default=DEFAULT_RULE.high, help='trigger level in PCM units')
    parser.add_argument('--low', type=int, default=DEFAULT_RULE.low, help='quiet level in PCM units')
    args = parser.parse_args()
    if not 0 <= args.low < args.high <= 32767:
        parser.error('require 0 <= low < high <= 32767')
    rule = replace(DEFAULT_RULE, low=args.low, high=args.high)
    try:
        if args.levels:
            event = replay_blocks(read_levels(args.levels), rule=rule)
        else:
            event = replay(wav_levels(args.wav) if args.wav else demo_levels(), rule=rule)
    except (OSError, EOFError, ValueError, csv.Error, wave.Error) as exc:
        parser.error(str(exc) or 'incomplete WAV header')
    print(json.dumps({'trigger_ms': event.tick if event else None}))


if __name__ == '__main__':
    main()
