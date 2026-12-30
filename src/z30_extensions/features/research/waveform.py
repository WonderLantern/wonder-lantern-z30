# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Standalone WL.PATCH: Z7 II-style Luma Waveform Monitor on Z30 C 1.20.

Hooks Z30's native HISTOGRAM_DRAW painter (0x103245FE) directly — the exact
architecture used by JKWTCN/z7ii-extensions (rotation.c):
  - When the histogram widget is visible (DISP histogram page in photo or movie),
    samples the hardware LCD controller's active 720x480 Y plane (0x20144000)
    into a 64x32 BT.601 luma waveform and draws it inside the stock histogram box
    using the stock rectangle painter (0x1032B86C) and commit (0x10455E1A).
  - When hidden or on fallback, replays the displaced 10 bytes of 0x103245FE
    and resumes the native histogram painter untouched.

Zero memory pool allocation, zero VG_IMAGE / scissor conflicts, zero recursion.
"""
import glob
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ... import card
from ...assembly import assemble, constant as c, jump
from . import ptp_xfer as px

ROOT = Path(__file__).resolve().parents[4]
MODULE_DIR = ROOT / 'modules' / 'waveform'

# Z30 C 1.20 native HISTOGRAM_DRAW entry (verified in Z_30_0120.bin):
#   0x103245fe: 2de9ff5f   push.w {r0-r12, lr}
#   0x10324602: dff84890   ldr.w  sb, [pc, #0x48]   ; 0x1073F830
#   0x10324606: 0646       mov    r6, r0
SITE = 0x103245FE
EXPECTED = bytes.fromhex('2de9ff5f' 'dff84890' '0646')
CONTINUE = SITE + len(EXPECTED)
SB_CONST = 0x1073F830

HOOK_SIZE = 72
DIAG_SIZE = 48


def _find_toolchain(toolchain_dir=None):
    suffix = '.exe' if os.name == 'nt' else ''
    candidates = []
    if toolchain_dir:
        candidates.append(Path(toolchain_dir))
    env_dir = os.environ.get('ARM_NONE_EABI_BIN')
    if env_dir:
        candidates.append(Path(env_dir))
    which_gcc = shutil.which('arm-none-eabi-gcc')
    if which_gcc:
        candidates.append(Path(which_gcc).parent)
    if os.name == 'nt':
        home = Path.home()
        for pat in (
            str(home / 'tools' / 'arm-gnu-toolchain*' / 'bin'),
            r'C:\Program Files*\Arm GNU Toolchain*\*\bin',
            r'C:\Program Files*\GNU Arm Embedded Toolchain*\*\bin',
        ):
            candidates.extend(Path(p) for p in sorted(glob.glob(pat), reverse=True))
    for d in candidates:
        gcc = d / f'arm-none-eabi-gcc{suffix}'
        objcopy = d / f'arm-none-eabi-objcopy{suffix}'
        readelf = d / f'arm-none-eabi-readelf{suffix}'
        if gcc.is_file() and objcopy.is_file() and readelf.is_file():
            return str(gcc), str(objcopy), str(readelf)
    raise FileNotFoundError(
        'arm-none-eabi-gcc not found. Install Arm GNU Toolchain or set ARM_NONE_EABI_BIN.'
    )


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or '').strip()
        raise RuntimeError(f'Command failed ({proc.returncode}): {" ".join(cmd)}\n{msg}')
    return proc


def payload_blob(toolchain_dir=None):
    """Compile modules/waveform/waveform_card.c into a verified PIC Thumb binary."""
    gcc, objcopy, readelf = _find_toolchain(toolchain_dir)
    src = MODULE_DIR / 'waveform_card.c'
    ld = MODULE_DIR / 'module.ld'
    cflags = [
        '-mthumb', '-mcpu=cortex-a7', '-mrestrict-it', '-mfloat-abi=soft',
        '-Os', '-std=c11', '-Wall', '-Wextra', '-Werror',
        '-ffreestanding', '-fno-builtin', '-fPIE', '-fno-common',
        '-fno-jump-tables', '-ffunction-sections',
        '-nostdlib', '-nostartfiles', '-static', '-Wl,--no-dynamic-linker',
    ]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        elf0 = tmp_path / 'wf0.elf'
        bin0 = tmp_path / 'wf0.bin'
        _run([gcc, *cflags, f'-Wl,-T,{ld}', '-o', str(elf0), str(src), '-lgcc'])

        relocs = _run([readelf, '-r', str(elf0)]).stdout
        if 'R_ARM' in relocs:
            raise RuntimeError(f'Waveform payload has ARM relocations:\n{relocs}')
        sections = _run([readelf, '-S', str(elf0)]).stdout
        for forbidden in ('.got', '.plt', '.dynamic'):
            if forbidden in sections:
                raise RuntimeError(f'Waveform payload contains forbidden section {forbidden}')

        _run([objcopy, '-O', 'binary', '-j', '.text', str(elf0), str(bin0)])
        raw0 = bin0.read_bytes()

        shift_ld = tmp_path / 'shift.ld'
        shift_ld.write_text(ld.read_text(encoding='utf-8').replace('. = 0;', '. = 0x10000;', 1), encoding='utf-8')
        elf1 = tmp_path / 'wf1.elf'
        bin1 = tmp_path / 'wf1.bin'
        _run([gcc, *cflags, f'-Wl,-T,{shift_ld}', '-o', str(elf1), str(src), '-lgcc'])
        _run([objcopy, '-O', 'binary', '-j', '.text', str(elf1), str(bin1)])
        if raw0 != bin1.read_bytes():
            raise RuntimeError('Waveform payload is not strictly position independent')
        return raw0


def add(plan, blob, mode=2):
    if not plan.card:
        raise ValueError('The waveform patch exists only as an SD card build')

    plan.alloc(bytes((-plan.address) % 8))
    payload = plan.alloc(blob)
    hook = plan.alloc(bytes(HOOK_SIZE))

    plan.put(hook, assemble(f'''
        push {{r0-r3, r12, lr}};
        movs r1, #{int(mode)};
        {c('r12', payload | 1)}
        blx r12;
        cmp r0, #0;
        beq fallback;
        pop {{r0-r3, r12, lr}};
        movs r0, #1;
        bx lr;
        fallback:
        pop {{r0-r3, r12, lr}};
        push.w {{r0-r12, lr}};
        {c('sb', SB_CONST)}
        mov r6, r0;
        .balign 4;
        ldr.w pc, [pc, #0];
        .word {CONTINUE | 1};
    ''', hook, HOOK_SIZE))

    plan.edit(SITE, jump(SITE, hook, len(EXPECTED)), 'Luma waveform replacing native histogram draw', EXPECTED)
    ptp_info = px.add(plan)

    plan.features['waveform'] = dict(
        payload=hex(payload),
        payload_bytes=len(blob),
        mode=int(mode),
        hook=hex(hook),
        site=hex(SITE),
        ptp_xfer=ptp_info,
    )
    return plan.features['waveform']


def build_patch(source, resident, blob=None, toolchain_dir=None, mode=2):
    blob = blob or payload_blob(toolchain_dir)
    return card.link_standalone(source, resident, lambda p: add(p, blob, mode=mode), 'waveform', init_count=0)
