# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Verify the ARM microphone stream and pre-capture edge on the Z30 QEMU board."""

import argparse
from dataclasses import replace
from itertools import product
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import tempfile
import time

from research.precapture.impact import QUIET_ROOM, Settings, compare
from research.precapture.virtual_mic import Format, SCENES, Scene, packets, render
from tools.precapture_queue_lab import toolchain
from tools.trigger_rule import MASK

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'research/precapture'
QEMU = ROOT.parent / 'z30-qemu'
REPORT = struct.Struct('<4I')


def examples():
    for rate in (8000, 16000, 32000, 44100, 48000, 96000):
        for i, name in enumerate(SCENES):
            fmt = Format(rate, 2 if name in ('right', 'antiphase') else 1 + i % 2)
            source = render(Scene(name, seed=rate + i, onset_ms=200 + i % 10), fmt)
            yield f'{rate}/{name}', fmt, list(packets(source, fmt, seed=i))
    fmt = Format()
    source = render(Scene('clap'), fmt)
    seq = list(packets(source, fmt, sizes=(fmt.frames,), lag_ms=0, jitter_ms=0))
    yield 'drop-confirmation', fmt, seq[:22] + seq[23:]
    yield 'stale', fmt, [replace(p, received_ms=p.received_ms + 21) for p in seq]
    yield 'foreign', fmt, [replace(p, epoch=2) for p in seq]
    yield 'duplicate', fmt, [p for packet in seq for p in (packet, packet)]
    yield 'out-of-order', fmt, seq[:20] + [seq[21], seq[20]] + seq[22:]


def fixtures():
    data = bytearray(4)
    expected = []
    for i, ((name, fmt, stream), cfg) in enumerate(product(examples(), (Settings(), QUIET_ROOM))):
        name = f'{name}/attack-{cfg.attack}'
        start = 0xFFFFFF80 if (i // 2) % 2 else 250
        result = compare(stream, fmt, settings=cfg)
        expected.append(
            (name, (0, int(result.trigger_ms is not None), result.trigger_ms or 0, result.decision_ms or 0))
        )
        data.extend(
            struct.pack(
                '<10I',
                1,
                start,
                fmt.frames,
                fmt.channels,
                cfg.quiet,
                cfg.attack,
                cfg.settle,
                cfg.max_age,
                cfg.deadline,
                len(stream),
            )
        )
        for p in stream:
            index, offset = divmod(p.first, fmt.frames)
            data.extend(
                struct.pack(
                    '<6I',
                    p.epoch,
                    index,
                    offset,
                    len(p.pcm) // fmt.stride,
                    fmt.channels,
                    (start + p.received_ms) & MASK,
                )
            )
            data.extend(p.pcm)
            data.extend(bytes(-len(p.pcm) % 4))
    if len(data) > 64 * 1024 * 1024:
        raise ValueError('fixtures exceed QEMU sample region')
    struct.pack_into('<I', data, 0, len(expected))
    return data, expected


def compile_guest(tmp, cc):
    (tmp / 'samples.S').write_text(
        '.section .mic,"a"\n.balign 4\n.global fixtures\nfixtures:\n.incbin "input.pcm"\n', encoding='ascii'
    )
    subprocess.run(
        [
            *cc,
            '-Os',
            '-mthumb',
            '-mcpu=cortex-a9',
            '-mfloat-abi=soft',
            '-ffreestanding',
            '-fno-builtin',
            '-Wall',
            '-Wextra',
            '-Werror',
            '-ffunction-sections',
            '-fdata-sections',
            '-DPC_TRACE=0',
            '-nostdlib',
            '-Wl,--gc-sections,--section-start=.mic=0xc3000000,-Ttext=0xc2000000,-e,_start',
            SRC / 'mic_qemu.c',
            SRC / 'mic_stream.c',
            SRC / 'jpeg_queue.c',
            'samples.S',
            '-o',
            'mic.elf',
        ],
        cwd=tmp,
        check=True,
    )


def run_guest(tmp, binary, firmware, count):
    cmd = [
        binary,
        '-M',
        'nikon-z30-assisted',
        '-smp',
        '1',
        '-accel',
        'tcg,thread=single',
        '-display',
        'none',
        '-serial',
        'none',
        '-monitor',
        'none',
        '-chardev',
        'stdio,id=z30uart',
        '-bios',
        firmware,
        '-device',
        'loader,file=mic.elf,cpu-num=0',
    ]
    output = bytearray()
    deadline = time.monotonic() + 30
    with (
        (tmp / 'qemu.log').open('wb') as log,
        subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=log) as proc,
    ):
        try:
            while len(output) < count * REPORT.size:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
                    break
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                output.extend(chunk)
        finally:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
    log = (tmp / 'qemu.log').read_text(errors='replace')
    if len(output) != count * REPORT.size or 'Z30_UNMODELED' in log:
        raise RuntimeError(f'Expected {count} UART reports, got {len(output) // REPORT.size}.\n{log[-750:]}')
    return REPORT.iter_unpack(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu', type=Path, default=QEMU / '.build/build/qemu-system-arm')
    parser.add_argument('--firmware', type=Path, default=QEMU / '.local/firmware/eg2090_0120a0.bi')
    parser.add_argument('--gcc', action='store_true', help='use GNU Arm Embedded instead of auto-selecting')
    args = parser.parse_args()
    for path in (args.qemu, args.firmware):
        if not path.is_file():
            parser.error(f'file not found: {path}')
    cc = ['arm-none-eabi-gcc', '-nostartfiles'] if args.gcc else toolchain()[0]
    data, expected = fixtures()
    hits = sum(row[1] for _, row in expected)
    if not 0 < hits < len(expected):
        raise RuntimeError('expected both positive and negative microphone decisions')
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        (tmp / 'input.pcm').write_bytes(data)
        compile_guest(tmp, cc)
        actual = run_guest(tmp, args.qemu.resolve(), args.firmware.resolve(), len(expected))
        for (label, wanted), received in zip(expected, actual, strict=True):
            if received != wanted:
                raise RuntimeError(f'{label}: expected {wanted}, got {received}')
    print(json.dumps(dict(board='nikon-z30-assisted', compiler=Path(cc[0]).name, matched=len(expected), edges=hits)))


if __name__ == '__main__':
    main()
