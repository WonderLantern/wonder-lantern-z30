# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compile and insert the JPEG queue into an in-memory Z30 test image only.

No real addresses are reserved for the state/arena. Never package this fixture.
"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions.features.card import ready_banner
from z30_extensions.features.research import precapture_osd
from z30_extensions.features.research.precapture import ENTER, FILE, LEAVE, SAVE, SDK_ENTRY_OFFSET, TEXT, add_hooks  # noqa: F401
from z30_extensions.plan import Plan

SOURCE = ROOT / 'research/precapture/jpeg_queue.c'
OUTPUT = ROOT / 'build/research/jpeg-queue'
STATE = 0xc3000000
FLAGS = ['-Os', '-mthumb', '-mcpu=cortex-a9', '-mfloat-abi=soft', '-Wall', '-Wextra',
         '-Werror', '-fpie', '-fvisibility=hidden', '-ffreestanding', '-fno-builtin', '-fno-jump-tables', '-nostdlib',
         f'-Wl,-Ttext={TEXT:#x},-e,pc_begin']


RELEASE = ['-DPC_TRACE=0']       # the payload of the full preset: no trace, no trace file


def revision(release=False):
    """Of the source and flags; line endings do not count (git may change them)."""
    flags = FLAGS + RELEASE if release else FLAGS
    header = ROOT / 'research/high_speed_burst/pre_capture.h'
    inputs = b''.join(p.read_bytes().replace(b'\r\n', b'\n') for p in (SOURCE, header))
    return hashlib.sha256(inputs + repr(flags).encode()).hexdigest()


def toolchain():
    llvm = Path(os.environ.get('ProgramFiles', '')) / 'LLVM/bin'
    clang = [shutil.which(name) or shutil.which(name, path=str(llvm))
             for name in ('clang', 'llvm-objcopy', 'llvm-nm', 'ld.lld')]
    if all(clang):
        return [clang[0], '--target=arm-none-eabi', '-fuse-ld=lld'], clang[1], clang[2]
    if shutil.which('arm-none-eabi-gcc'):
        return ['arm-none-eabi-gcc', '-nostartfiles'], 'arm-none-eabi-objcopy', 'arm-none-eabi-nm'
    raise FileNotFoundError('Requires LLVM with LLD or GNU Arm Embedded')


def compile_queue(release=False):
    flags = FLAGS + RELEASE if release else FLAGS
    cc, objcopy, symbols = toolchain()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT) as temp:
        elf = Path(temp) / 'queue.elf'
        binary = Path(temp) / 'queue.bin'
        subprocess.run([*cc, *flags, SOURCE, '-o', elf], check=True)
        subprocess.run([objcopy, '-O', 'binary', '-j', '.text', elf, binary], check=True)
        # No absolute code references, external data or linker-generated
        # literals may be left behind when copying just the text section.
        check = Path(temp) / 'check.elf'
        alt = [s.replace(hex(TEXT), '0xc3456000') for s in flags]
        subprocess.run([*cc, *alt, SOURCE, '-o', check], check=True)
        subprocess.run([objcopy, '-O', 'binary', '-j', '.text', check, check.with_suffix('.bin')], check=True)
        if check.with_suffix('.bin').read_bytes() != binary.read_bytes():
            raise ValueError('JPEG queue text is not position independent')
        nm = subprocess.check_output([symbols, '-n', elf], text=True)
        entries = {}
        for line in nm.splitlines():
            address, kind, symbol = line.split()
            if kind.upper() in ('R', 'D', 'B'):
                raise ValueError(f'unexpected data symbol {symbol}')
            if kind.upper() == 'T' and symbol.startswith('pc_'):
                entries[symbol] = int(address, 16)
        code = binary.read_bytes()
        # PIC text is allocated by plan.alloc(len(code)), separately from
        # the fixed 16 KiB queue state checked by the C static assertion.
        if not entries or not len(code) <= 20 * 1024 or not all(TEXT <= v < TEXT+len(code) for v in entries.values()):
            raise ValueError('unexpected linked layout')
        result = dict(revision=revision(release), functions=entries, code=code.hex())
        if release:
            return result
        shutil.copyfile(elf, OUTPUT / 'queue.elf')
        (OUTPUT / 'thumb.json').write_text(json.dumps(result, indent=2), encoding='ascii')
        return result


def lab(stock):
    path = OUTPUT / 'thumb.json'
    data = json.loads(path.read_text(encoding='ascii')) if path.exists() else {}
    if data.get('revision') != revision():
        data = compile_queue()
    plan = Plan(stock, tail_base=TEXT)
    f = add_hooks(plan, data, STATE)
    ready_banner.add(plan, 0, qemu_test=True)
    return plan, f


if __name__ == '__main__':
    compiled = compile_queue()
    from z30_extensions.features.card.ready_banner_image import png
    for active, name in enumerate(('ready', 'working')):
        (OUTPUT / (name+'.png')).write_bytes(
            png(precapture_osd.W, precapture_osd.H, precapture_osd.pixels(active)))
    print('JPEG queue', len(compiled['code'])//2, 'bytes', sorted(compiled['functions']))
