# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the opt-in AirDrop version of the TCP trial. See docs/airdrop-lan.md.

BearSSL's constant method tables contain function addresses. Keep the object
relocatable until Plan assigns its address. card.link_plans then derives and
checks its relocations as it does for the rest of the card patch.
"""

import hashlib
import io
import subprocess
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / 'modules' / 'tcp_test'
SHA256 = '6705bba1714961b41a728dfc5debbe348d2966c117649392f8c8139efc83ff14'
FLAGS = (
    '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -ffreestanding -fno-builtin -fno-common '
    '-ffunction-sections -fdata-sections -mword-relocations -fno-jump-tables'
).split()


def compile_worker():
    """Build the standalone ARM926 poll function, with no loader or device addresses."""
    flags = (
        '-mthumb -mcpu=arm926ej-s -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding '
        '-fno-builtin -fPIE -nostdlib -static -Wl,-Ttext=0 -Wl,-e,awdl_worker_poll'
    ).split()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        subprocess.run(
            ['arm-none-eabi-gcc', *flags, MODULE / 'awdl_worker.c', '-o', 'worker.elf'], cwd=work, check=True
        )
        subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', 'worker.elf', 'worker.bin'], cwd=work, check=True)
        names = subprocess.check_output(['arm-none-eabi-nm', 'worker.elf'], cwd=work, text=True)
        entry = next(int(line.split()[0], 16) for line in names.splitlines() if line.endswith(' awdl_worker_poll'))
        data = (work / 'worker.bin').read_bytes()
        if entry >= len(data) or len(data) > 1024:
            raise ValueError('ARM926 poller must fit in the 1 KiB research profile')
        return data, entry


def compile_sync_chip():
    """Fixed AWDL counter for the C1.20 SoftAP image. No frame or address output."""
    with tempfile.TemporaryDirectory() as folder:
        flags = (
            '-mcpu=cortex-r4 -mthumb -mfloat-abi=soft -mno-unaligned-access -ffreestanding -fno-builtin '
            '-nostdlib -static -Os -Wall -Wextra -Werror -fno-if-conversion -fno-if-conversion2'
        ).split()
        subprocess.run(
            [
                'arm-none-eabi-gcc',
                *flags,
                '-T',
                MODULE / 'awdl_sync.ld',
                MODULE / 'awdl_sync.S',
                MODULE / 'awdl_sync_class.c',
                '-o',
                'sync.elf',
            ],
            cwd=folder,
            check=True,
        )
        data = []
        for section, count in (('.text', 112), ('.entry', 16), ('.format', 768)):
            subprocess.run(
                ['arm-none-eabi-objcopy', '-O', 'binary', '-j', section, 'sync.elf', 'part.bin'],
                cwd=folder,
                check=True,
            )
            part = (Path(folder) / 'part.bin').read_bytes()
            if not part or len(part) > count or (section == '.entry' and len(part) != count):
                raise ValueError('Unexpected BCM43455c0 discovery program layout')
            data.append(part)
        return tuple(data)


def compile_rx(*, sync=False):
    """Build the Z30 C1.20 ARM926 receiver for the native discovery command."""
    flags = (
        '-mthumb -mcpu=arm926ej-s -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding '
        '-fno-builtin -fPIE -nostdlib -static'
    ).split()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        subprocess.run(
            [
                'arm-none-eabi-gcc',
                *flags,
                f'-Wl,--defsym,expected_box={128 if sync else 9408}',
                '-T',
                MODULE / 'awdl_rx.ld',
                MODULE / ('awdl_sync_radio.c' if sync else 'awdl_bcm_rx.c'),
                '-o',
                'rx.elf',
            ],
            cwd=work,
            check=True,
        )
        subprocess.run(
            ['arm-none-eabi-objcopy', '-O', 'binary', '-j', '.text', 'rx.elf', 'rx.bin'], cwd=work, check=True
        )
        names = subprocess.check_output(['arm-none-eabi-nm', 'rx.elf'], cwd=work, text=True)
        entries = {line.split()[-1]: int(line.split()[0], 16) for line in names.splitlines() if ' T ' in line}
        data = (work / 'rx.bin').read_bytes()
        start = entries['awdl_radio_start']
        event = entries['awdl_radio_stop' if sync else 'awdl_radio_event']
        if max(start, event) >= len(data) or (start | event) & 1 or len(data) > 2048:
            raise ValueError('Bad ARM926 receiver layout')
        return data, start, event


def compile_code(archive, *, awdl=False, sync=False):
    """Return a linker for tcp_test.add and the third-party notice for the kit."""
    data = Path(archive).read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError('Expected the official bearssl-0.6.tar.gz archive')
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
            for entry in tar:
                if entry.isfile() and entry.name.endswith(('.c', '.h', 'LICENSE.txt')):
                    path = work / entry.name
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(tar.extractfile(entry).read())
        bear = work / 'bearssl-0.6'
        notice = (bear / 'LICENSE.txt').read_bytes()
        inc = ['-Ibearssl-0.6/inc', '-Ibearssl-0.6/src']

        def compile_group(files):
            subprocess.run(['arm-none-eabi-gcc', *FLAGS, *inc, '-c', *files], cwd=work, check=True)

        sources = sorted(p.relative_to(work) for p in (bear / 'src').rglob('*.c'))
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(compile_group, [sources[i::6] for i in range(6)]))
        objects = sorted(p.name for p in work.glob('*.o'))
        subprocess.run(['arm-none-eabi-ar', 'rcs', 'bear.a', *objects], cwd=work, check=True)
        files = [MODULE / f'{name}.c' for name in ('tcp_test', 'crypto', 'quickshare', 'airdrop', 'airdrop_tls')]
        if awdl:
            files.extend(MODULE / f'awdl_{name}.c' for name in ('frame', 'mdns', 'link', 'discovery'))
            data, start, event = compile_rx(sync=sync)
            if sync:
                chip, entry, classifier = compile_sync_chip()
                (work / 'awdl_counter.h').write_text(
                    'static const uint8_t counter[] = {' + ','.join(map(str, chip)) + '};\n'
                    'static const uint8_t count_entry[] = {' + ','.join(map(str, entry)) + '};\n'
                    'static const uint8_t classifier[] = {' + ','.join(map(str, classifier)) + '};\n',
                    encoding='ascii',
                )
                inc.append('-DWL_AWDL_SYNC')
            (work / 'awdl_rx_program.h').write_text(
                f'#define RX_START {start}u\n#define RX_EVENT {event}u\n'
                'static const uint8_t rx_program[] = {' + ','.join(map(str, data)) + '};\n',
                encoding='ascii',
            )
            inc.append('-I.')
        subprocess.run(
            [
                'arm-none-eabi-gcc',
                *FLAGS,
                *inc,
                '-DWL_AIRDROP',
                *(['-DWL_AWDL'] if awdl else []),
                '-Wall',
                '-Wextra',
                '-Werror',
                '-nostdlib',
                '-r',
                '-Wl,--gc-sections,-u,tcp_test',
                *files,
                'bear.a',
                '-o',
                'trial.o',
            ],
            cwd=work,
            check=True,
        )
        obj = (work / 'trial.o').read_bytes()

    def link(address):
        script = (MODULE / 'module.ld').read_text(encoding='utf-8').replace('. = 0;', f'. = {address:#x};')
        script += '\nASSERT(SIZEOF(.data) == 0, "unexpected writable data")\n'
        script += f'ASSERT((tcp_test & ~1) == {address:#x}, "wrong entry")\n'
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / 'trial.o').write_bytes(obj)
            (work / 'module.ld').write_text(script, encoding='utf-8')
            subprocess.run(
                [
                    'arm-none-eabi-gcc',
                    *FLAGS,
                    '-nostartfiles',
                    '-static',
                    '-Wl,--gc-sections,-T,module.ld',
                    'trial.o',
                    '-lc',
                    '-lgcc',
                    '-o',
                    'trial.elf',
                ],
                check=True,
                cwd=work,
            )
            subprocess.run(
                ['arm-none-eabi-objcopy', '-O', 'binary', '-j', '.text', 'trial.elf', 'trial.bin'],
                check=True,
                cwd=work,
            )
            return (work / 'trial.bin').read_bytes()

    link.awdl = awdl
    link.sync = sync
    return link, notice
