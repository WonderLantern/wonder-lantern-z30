# SPDX-License-Identifier: MIT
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

from z30_extensions.assembly import assemble, constant, invoke, jump
from z30_extensions.features.card import ready_banner
from z30_extensions.features.research import precapture_osd, sdk_entry_copy
from z30_extensions.plan import Plan

SOURCE = ROOT / 'research/precapture/jpeg_queue.c'
OUTPUT = ROOT / 'build/research/jpeg-queue'
TEXT = 0x24000000
STATE = 0xc3000000
FILE = 0xc1885fa8
ENTER, LEAVE, SAVE = 0x100a6e32, 0x100a6e8c, 0x1009fc28
FLAGS = ['-Os', '-mthumb', '-mcpu=cortex-a9', '-mfloat-abi=soft', '-Wall', '-Wextra',
         '-Werror', '-fpie', '-fvisibility=hidden', '-ffreestanding', '-fno-builtin', '-fno-jump-tables', '-nostdlib',
         f'-Wl,-Ttext={TEXT:#x},-e,pc_begin']


def revision():
    return hashlib.sha256(SOURCE.read_bytes() + repr(FLAGS).encode()).hexdigest()


def toolchain():
    llvm = Path(os.environ.get('ProgramFiles', '')) / 'LLVM/bin'
    clang = [shutil.which(name) or shutil.which(name, path=str(llvm))
             for name in ('clang', 'llvm-objcopy', 'llvm-nm', 'ld.lld')]
    if all(clang):
        return [clang[0], '--target=arm-none-eabi', '-fuse-ld=lld'], clang[1], clang[2]
    if shutil.which('arm-none-eabi-gcc'):
        return ['arm-none-eabi-gcc', '-nostartfiles'], 'arm-none-eabi-objcopy', 'arm-none-eabi-nm'
    raise FileNotFoundError('Requires LLVM with LLD or GNU Arm Embedded')


def compile_queue():
    cc, objcopy, symbols = toolchain()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT) as temp:
        elf = Path(temp) / 'queue.elf'
        binary = Path(temp) / 'queue.bin'
        subprocess.run([*cc, *FLAGS, SOURCE, '-o', elf], check=True)
        subprocess.run([objcopy, '-O', 'binary', '-j', '.text', elf, binary], check=True)
        # No absolute code references, external data or linker-generated
        # literals may be left behind when copying just the text section.
        check = Path(temp) / 'check.elf'
        alt = [s.replace(hex(TEXT), '0xc3456000') for s in FLAGS]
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
        if not entries or not len(code) <= 16384 or not all(TEXT <= v < TEXT+len(code) for v in entries.values()):
            raise ValueError('unexpected linked layout')
        result = dict(revision=revision(), functions=entries, code=code.hex())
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


SDK_ENTRY_OFFSET = 16396


def add_hooks(plan, data, queue):
    addr = plan.alloc(bytes.fromhex(data['code']))
    f = {name: addr + offset - TEXT for name, offset in data['functions'].items()}
    # Preserve the stock request callbacks on both sides of the SD task.
    # Each BLX is last in its edit, so no return address lies inside the edit.
    def hook(addr, expected, source):
        target = plan.alloc(bytes(128))
        plan.put(target, assemble(source, target, 128))
        old = bytes.fromhex(expected)
        plan.edit(addr, jump(addr, target, len(old)), 'JPEG queue replay', old)

    state = constant('r0', queue)
    callback = plan.alloc(bytes(32))
    plan.put(callback, assemble(f'''
        mov r1,r0;{state}{constant('r12',f['pc_complete']|1)}bx r12;
    ''', callback, 32))
    plan.features['jpeg_callback'] = callback | 1
    # Stock constructs (current, previous, changed, rising, falling). Observe
    # the original pair without mutating the snapshot or calling the SDK.
    hook(0x101e3388, 'a4f5c6762a68301d', f'''
        sub.w r6,r4,#0x18c;ldr r2,[r5];adds r0,r6,#4;
        push {{r0-r3,r12,lr}};ldr r1,[r4];
        {state}{invoke(f['pc_keys'])}
        pop {{r0-r3,r12,lr}};adds r0,r6,#4;ldr.w pc,=0x101e3391;''')
    if plan.image.words(0x102098e4, 1) != (0x0410007f,):
        raise ValueError('Unexpected capture listener table')
    original = plan.alloc(bytes(48))
    plan.put(original, assemble(f'''
        push.w {{r2-r10,lr}};{constant('r2',0x0410007f)}mov r6,r1;
        ldr.w pc,=0x10209745;''', original, 48))
    hook(0x1020973c, '2de9fc47684a0e46', f'''
        mov r2,r1;mov r1,r0;{state}{constant('r3',original|1)}
        {constant('r12',f['pc_input']|1)}bx r12;''')
    hook(ENTER, 'ff4d2146fd486a699047', f'''
        {state}mov r1,r4;{invoke(f['pc_enter'])}
        {constant('r5', FILE)}mov r1,r4;{constant('r0', 0x041a0030)}
        ldr r2,[r5,#0x14];{constant('lr', ENTER+11)}bx r2;''')
    hook(LEAVE, 'e74821466a69401c9047', f'''
        {state}mov r1,r4;{invoke(f['pc_leave'])}
        push {{r0,r1}};mov r1,r4;{constant('r0', 0x041a0031)}
        ldr r2,[r5,#0x14];blx r2;pop {{r1,r2}};
        {state}{invoke(f['pc_ack'])}{constant('lr', LEAVE+11)}bx lr;''')
    hook(SAVE, '0020394605f13002', f'''
        {state}mov r1,r4;mov r2,r7;add r3,r5,#0x30;{invoke(f['pc_intercept'])}
        cmp r0,#1;bne original;
        movs r0,#0;{constant('lr', SAVE+13)}bx lr;
        original:movs r0,#0;mov r1,r7;add.w r2,r5,#0x30;
        {constant('r12', SAVE+9)}bx r12;''')
    # Read-only sensor timing observers: the CMOS serial writer and the drive-type selector.
    # pc_sensor sees r0-r3, r12, lr and then the two stacked arguments.
    hook(0x1019d868, '2de9f04387b00746', f'''
        push {{r0-r3,r12,lr}};mov r2,r1;mov r1,r0;{state}{invoke(f['pc_spi'])}
        pop {{r0-r3,r12,lr}};push.w {{r4-r9,lr}};sub sp,#0x1c;mov r7,r0;
        ldr.w pc,=0x1019d871;''')
    hook(0x1013d7de, '70b503460020dde90445', f'''
        push {{r0-r3,r12,lr}};mov r1,sp;mov r2,lr;{state}{invoke(f['pc_sensor'])}
        pop {{r0-r3,r12,lr}};push {{r4-r6,lr}};mov r3,r0;movs r0,#0;ldrd r4,r5,[sp,#0x10];
        ldr.w pc,=0x1013d7e9;''')
    # Private SDK entry without the half-press AF gate; its address lives in
    # the state block after the media word (+16396, relocated with the tail).
    f['sdk_entry'] = sdk_entry_copy.add(plan)
    if plan.tail_base <= queue < plan.address:
        plan.put(queue + SDK_ENTRY_OFFSET, f['sdk_entry'].to_bytes(4, 'little'))
    precapture_osd.add(plan, queue, f['pc_icon'], queue+16384)
    return f


if __name__ == '__main__':
    compiled = compile_queue()
    from z30_extensions.features.card.ready_banner_image import png
    for active, name in enumerate(('ready', 'working')):
        (OUTPUT / (name+'.png')).write_bytes(
            png(precapture_osd.W, precapture_osd.H, precapture_osd.pixels(active)))
    print('JPEG queue', len(compiled['code'])//2, 'bytes', sorted(compiled['functions']))
