# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the standalone audio gate and bind it only to the Unicorn queue fixture."""

from functools import lru_cache
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.audio_trigger_lab import DEFAULT_RULE
from tools.precapture_queue_lab import toolchain
from tools.trigger_rule import MASK
from .impact import Settings

TEXT = 0x30000000
STATE, RULE, BLOCK, SINK, PCM = (TEXT + n for n in (0x1000, 0x1100, 0x1200, 0x1300, 0x2000))
NO_EDGE = 0xFFFFFFFE
BAD_BLOCK = 0xFFFFFFFF


@lru_cache
def compile_lab(source, *symbols_needed):
    try:
        cc, objcopy, nm = toolchain()
    except FileNotFoundError as exc:
        raise unittest.SkipTest(str(exc)) from exc
    flags = [
        '-Os',
        '-mthumb',
        '-mcpu=cortex-a9',
        '-mfloat-abi=soft',
        '-ffreestanding',
        '-fno-builtin',
        '-Wall',
        '-Wextra',
        '-Werror',
        '-nostdlib',
        f'-Wl,-Ttext={TEXT:#x},-e,{symbols_needed[0]}',
    ]
    with tempfile.TemporaryDirectory() as folder:
        elf = Path(folder) / 'gate.elf'
        binary = elf.with_suffix('.bin')
        subprocess.run([*cc, *flags, Path(__file__).with_name(source), '-o', elf], check=True)
        subprocess.run([objcopy, '-O', 'binary', '-j', '.text', elf, binary], check=True)
        symbols = subprocess.check_output([nm, '-n', elf], text=True).splitlines()
        entries = {
            name: next(int(s.split()[0], 16) for s in symbols if s.endswith(f' T {name}')) for name in symbols_needed
        }
        code = binary.read_bytes()
        if not all(TEXT <= entry < TEXT + len(code) <= STATE for entry in entries.values()):
            raise ValueError('invalid audio gate layout')
        return code, entries


def compile_gate():
    code, entries = compile_lab('audio_gate.c', 'audio_push')
    return code, entries['audio_push']


class ArmGate:
    def __init__(self, fixture, queue, epoch, start, rule=DEFAULT_RULE):
        self.fx = fixture
        code, self.entry = compile_gate()
        self.epoch = epoch
        self.fx.u.mem_map(TEXT, 0x3000)
        self.fx.u.mem_write(TEXT, code)
        self.fx.put(STATE, epoch, start, 0, 0)
        self.fx.put(RULE, rule.low, rule.high, rule.quiet_blocks, rule.period_ms, rule.max_age_ms)
        self.fx.put(SINK, queue, self.fx.f['pc_edge'] | 1)

    def feed(self, pcm, tick, *, channels=1, delay=10, epoch=None):
        if channels not in (1, 2) or len(pcm) > 4096 or len(pcm) % (2 * channels):
            raise ValueError('invalid PCM block')
        frames = len(pcm) // (2 * channels)
        self.fx.u.mem_write(PCM, pcm)
        self.fx.put(
            BLOCK, self.epoch if epoch is None else epoch, tick & MASK, (tick + delay) & MASK, frames, channels, PCM
        )
        return self.fx.call(self.entry, STATE, RULE, BLOCK, SINK)


class ArmMic:
    state = TEXT + 0x3000

    def __init__(self, fixture, queue):
        self.fx = fixture
        code, self.entries = compile_lab('mic_stream.c', 'mic_begin', 'mic_push', 'mic_inhibit', 'mic_stop')
        self.fx.u.mem_map(TEXT, 0x4000)
        self.fx.u.mem_write(TEXT, code)
        self.fx.put(SINK, queue, self.fx.f['pc_edge'] | 1)

    def begin(self, fmt, epoch, start, settings=Settings()):
        self.fmt, self.start = fmt, start
        self.fx.put(
            RULE,
            epoch,
            start,
            fmt.frames,
            fmt.channels,
            settings.quiet,
            settings.attack,
            settings.settle,
            settings.max_age,
            settings.deadline,
        )
        return self.fx.call(self.entries['mic_begin'], self.state, RULE, SINK)

    def feed(self, packet):
        count, rem = divmod(len(packet.pcm), self.fmt.stride)
        if rem or not 0 < count <= 1024 or not 0 <= packet.first <= MASK:
            raise ValueError('invalid PCM packet')
        index, offset = divmod(packet.first, self.fmt.frames)
        self.fx.u.mem_write(PCM, packet.pcm)
        self.fx.put(
            BLOCK, packet.epoch, index, offset, count, self.fmt.channels, (self.start + packet.received_ms) & MASK, PCM
        )
        return self.fx.call(self.entries['mic_push'], self.state, BLOCK)

    def inhibit(self, epoch, until_ms):
        self.fx.call(self.entries['mic_inhibit'], self.state, epoch, (self.start + until_ms) & MASK)

    def stop(self, epoch):
        self.fx.call(self.entries['mic_stop'], self.state, epoch)
