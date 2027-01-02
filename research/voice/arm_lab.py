# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

"""Map the fixed-point classifier in the isolated Unicorn JPEG queue fixture."""

from pathlib import Path
import struct
import subprocess
import tempfile

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1

from tools.precapture_queue_lab import toolchain

from .data import HERE, RATE, write_tables
from .network import export_c

NO_EDGE = 0xFFFFFFFE
TEXT = 0x31000000
SINK, UTT, LIVE, WORK, PCM = (TEXT + n for n in (0x10000, 0x10100, 0x10200, 0x11000, 0x20000))


def compile_voice(layers, gcc=False):
    cc, objcopy, nm = (
        (['arm-none-eabi-gcc', '-nostartfiles'], 'arm-none-eabi-objcopy', 'arm-none-eabi-nm') if gcc else toolchain()
    )
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        elf, binary, script = (tmp / name for name in ('voice.elf', 'voice.bin', 'voice.ld'))
        write_tables(tmp)
        export_c(layers, tmp / 'weights.h')
        script.write_text(
            f'SECTIONS {{ . = {TEXT:#x}; .text : {{ *(.text*) *(.rodata*) }} '
            '/DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) } }\n',
            encoding='ascii',
        )
        subprocess.run(
            [
                *cc,
                '-O2',
                '-mthumb',
                '-mcpu=cortex-a9',
                '-mfloat-abi=soft',
                '-ffreestanding',
                '-fno-builtin',
                '-Wall',
                '-Wextra',
                '-Werror',
                '-nostdlib',
                f'-DVOICE_NO_EDGE={NO_EDGE}u',
                '-I',
                tmp,
                f'-Wl,-T,{script},-e,voice_replay',
                HERE / 'features.c',
                HERE / 'voice.c',
                '-o',
                elf,
            ],
            check=True,
        )
        subprocess.run([objcopy, '-O', 'binary', '-j', '.text', elf, binary], check=True)
        symbols = subprocess.check_output([nm, '-n', elf], text=True).splitlines()
        entries = {
            name: next(int(line.split()[0], 16) for line in symbols if line.endswith(' T ' + name))
            for name in ('voice_predict', 'voice_replay')
        }
        code = binary.read_bytes()
        if not all(TEXT <= addr < TEXT + len(code) <= SINK for addr in entries.values()):
            raise ValueError('invalid voice lab layout')
        return code, entries, Path(cc[0]).name


class ArmVoice:
    def __init__(self, compiled, margin, fixture=None, queue=0, epoch=1):
        self.fx = fixture
        self.margin, self.epoch = margin, epoch
        code, self.entries, _ = compiled
        self.u = fixture.u if fixture else Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.mem_map(TEXT, 0x40000)
        self.u.mem_write(TEXT, code)
        if fixture:
            fixture.put(SINK, queue, fixture.f['pc_edge'] | 1)

    def load(self, pcm, ready, confirmation):
        if pcm.dtype.str != '<i2' or pcm.ndim != 1 or len(pcm) > 4 * RATE:
            raise ValueError('expected at most four seconds of mono PCM16')
        if len(pcm):
            self.u.mem_write(PCM, pcm.tobytes())
        self.u.mem_write(UTT, struct.pack('<6I', PCM, len(pcm), self.epoch, ready, self.margin, confirmation))

    def predict(self, pcm):
        self.load(pcm, 0, 0)
        stop = SINK - 4
        self.u.reg_write(UC_ARM_REG_SP, PCM)
        self.u.reg_write(UC_ARM_REG_R0, UTT)
        self.u.reg_write(UC_ARM_REG_R1, WORK)
        self.u.reg_write(UC_ARM_REG_LR, stop | 1)
        self.u.emu_start(self.entries['voice_predict'] | 1, stop, timeout=2_000_000)
        if self.u.reg_read(UC_ARM_REG_PC) != stop or self.u.reg_read(UC_ARM_REG_SP) != PCM:
            raise RuntimeError('voice_predict did not return normally')
        return self.u.reg_read(UC_ARM_REG_R0), struct.unpack('<3i', self.u.mem_read(WORK, 12))

    def replay(self, pcm, confirmation, ready, *, age=0, start=0, armed=1, epoch=None):
        self.load(pcm, ready, confirmation)
        self.fx.put(LIVE, self.epoch if epoch is None else epoch, start, (ready + age) & 0xFFFFFFFF, armed)
        return self.fx.call(self.entries['voice_replay'], UTT, LIVE, WORK, SINK)
