# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Deterministic PCM16 sources and delivery schedules for an armed photo burst."""

from array import array
from dataclasses import dataclass, field
from math import ceil, exp, sin, tau
from random import Random
import sys

from tools.audio_trigger_lab import block_frames

TARGETS = ('clap', 'ball', 'pop', 'double', 'right', 'antiphase', 'clipped')
CONTROLS = ('room', 'silence', 'dc', 'spike', 'wind', 'focus', 'handling', 'vowel', 'ramp', 'constant')
CHALLENGES = ('distant', 'button', 'hiss', 'switch')
SCENES = TARGETS + CONTROLS + CHALLENGES


@dataclass(frozen=True)
class Format:
    rate: int = 48000
    channels: int = 2
    frames: int = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, 'frames', block_frames(self.rate, self.channels))

    @property
    def stride(self):
        return 2 * self.channels


@dataclass(frozen=True)
class Scene:
    name: str
    seed: int = 172
    onset_ms: int = 213
    duration_ms: int = 420
    gain: float = 1.0
    noise: int = 320
    decay: float = 1.0
    pitch: float = 1.0
    echo_gain: float = 0.19
    response: float = 1.0

    def __post_init__(self):
        if self.noise < 0 or self.decay <= 0 or self.pitch <= 0 or not 0 < self.response <= 1:
            raise ValueError('invalid acoustic settings')
        if self.name not in SCENES or not 0 <= self.onset_ms < self.duration_ms or not 0 < self.gain <= 16:
            raise ValueError('invalid synthetic scene')


def render(scene: Scene, fmt: Format) -> bytes:
    """Generate interleaved microphone samples, with no external files or device access."""
    rng = Random(scene.seed)
    rate = fmt.rate
    onset = ceil(rate * scene.onset_ms / 1000)
    length = rate * scene.duration_ms // 1000
    kind = scene.name
    if kind in ('right', 'antiphase') and fmt.channels != 2:
        raise ValueError('stereo scene requires two channels')
    if kind == 'silence':
        return bytes(length * fmt.stride)
    source = []
    phase = tau * rng.random()
    gain = {'clipped': 3.4, 'distant': 0.12}.get(kind, 1)
    filtered = 0.0
    for i in range(length):
        t = (i - onset) / rate
        sample = 0.0
        if kind == 'constant':
            sample = 24000 * rng.uniform(-1, 1)
        elif t >= 0:
            if kind in ('clap', 'right', 'antiphase', 'clipped', 'double', 'distant'):
                if kind == 'double' and t >= 0.115:
                    t -= 0.115
                sample = gain * 23500 * rng.uniform(-1, 1) * exp(-t / scene.decay / 0.015)
            elif kind == 'ball':
                sample = 16000 * exp(-t / scene.decay / 0.012) * sin(tau * 1850 * scene.pitch * t) + 12500 * exp(
                    -t / scene.decay / 0.005
                ) * rng.uniform(-1, 1)
            elif kind == 'pop':
                sample = 40000 * rng.uniform(-1, 1) * exp(-t / scene.decay / 0.0038)
            elif kind == 'wind':
                sample = 17400 * sin(tau * 87 * scene.pitch * t) + 4600 * sin(tau * 42 * t)
            elif kind == 'focus':
                sample = 14100 * sin(tau * (280 * scene.pitch + 270 * t) * t) * min(1, 50 * t)
            elif kind == 'handling':
                sample = 29000 * sin(tau * 162 * t) * exp(-t / scene.decay / 0.027)
            elif kind == 'vowel':
                sample = min(1, 80 * t) * (14000 * sin(tau * 185 * t) + 6100 * sin(tau * 740 * t))
            elif kind == 'ramp':
                sample = 24500 * rng.uniform(-1, 1) * min(1, t * 7)
            elif kind == 'spike':
                sample = 32767 * (i == onset)
            elif kind == 'dc':
                sample = 22000
            elif kind == 'button':
                sample = (
                    21500
                    * exp(-t / scene.decay / 0.006)
                    * (sin(tau * 2600 * scene.pitch * t) + 0.3 * rng.uniform(-1, 1))
                )
            elif kind == 'switch':
                sample = 29000 * exp(-t / scene.decay / 0.005) * rng.uniform(-1, 1)
            elif kind == 'hiss':
                sample = 22000 * rng.uniform(-1, 1)
        filtered += scene.response * (sample - filtered)
        source.append(filtered)
    samples = array('h')
    delay = round(rate * 0.00012)
    echo = round(rate * 0.017)
    for i in range(length):
        hum = 95 * sin(phase + tau * 50 * i / rate)
        for ch in range(fmt.channels):
            j = i - (delay if ch and kind != 'antiphase' else 0)
            value = source[j] if j >= 0 else 0
            if j >= echo and kind in TARGETS:
                value += scene.echo_gain * source[j - echo]
            if kind == 'right' and not ch and fmt.channels == 2:
                value = 0
            if ch:
                value *= -1 if kind == 'antiphase' else 0.88
            raw = scene.gain * (value + hum + rng.uniform(-scene.noise, scene.noise))
            samples.append(min(32767, max(-32768, round(raw))))
    if sys.byteorder != 'little':
        samples.byteswap()
    return samples.tobytes()


@dataclass(frozen=True)
class Packet:
    first: int
    received_ms: int
    pcm: bytes
    epoch: int = 1


def packets(pcm, fmt, *, sizes=None, lag_ms=2, jitter_ms=2, seed=172, epoch=1):
    """Timestamps are relative to arming, rounded up after the last captured frame."""
    if sizes is None:
        sizes = tuple(round(n * fmt.rate / 48000) for n in (128, 256, 192, 512))
    if not sizes or any(not 0 < size <= 1024 for size in sizes) or len(pcm) % fmt.stride:
        raise ValueError('invalid callback sizes or incomplete sample')
    if not 0 <= jitter_ms <= lag_ms:
        raise ValueError('expected nonnegative delivery delay')
    rng = Random(seed)
    first = previous = seq = 0
    total = len(pcm) // fmt.stride
    while first < total:
        end = min(total, first + sizes[seq % len(sizes)])
        due = (end * 1000 + fmt.rate - 1) // fmt.rate
        previous = max(previous, due + lag_ms + rng.randint(-jitter_ms, jitter_ms))
        yield Packet(first, previous, pcm[first * fmt.stride : end * fmt.stride], epoch)
        first = end
        seq += 1
