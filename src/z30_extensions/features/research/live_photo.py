# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live Photo (docs/live-photo.md): compile research/live_photo/live_photo.c and hook it in.

The hook sites are the Z30 C 1.20 counterparts of wonder-lantern-z5's (MIT). Every hook runs the
stock instructions; only while a session is armed is the 1080p source forced on (GATE) and its
rate column set to 4 (COLUMNS). LEAVE and QUEUE only observe. FRAME and ENCODER switch the session's
video from 1920x1080 (the 3:2 live view, squeezed) to 1632x1088, square pixels. TIMER shortens the
stock encoder's 3000 ms stop timer, which runs out in full whenever the encoder is already idle.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c, invoke
from . import live_photo_osd

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / 'research/live_photo/live_photo.c'
TEXT = 0x24000000
STATE_SIZE = 24576
CODE_LIMIT = 16384
FLAGS = ['-Os', '-mthumb', '-mcpu=cortex-a9', '-mfloat-abi=soft', '-Wall', '-Wextra', '-Werror', '-fpie',
         '-fvisibility=hidden', '-ffreestanding', '-fno-builtin', '-fno-jump-tables', '-nostdlib']
EXPORTS = ('lp_frames', 'lp_photo', 'lp_jpeg_written', 'lp_power_wait', 'lp_encoder', 'lp_closure', 'lp_merge',
           'lp_tick', 'lp_select', 'lp_status', 'lp_busy', 'lp_icon')
FIELDS = ('callback', 'magic', 'mode', 'step', 'result', 'hold', 'owned', 'saved', 'fps10', 'gen', 'p3_done', 'armed', 'watch', 'square', 'stopping', 'frame',
          'photo_id', 'wr', 'ring', 'pub', 'id1d', 'id2e', 'returned', 'stopped', 'error', 'au_count', 'au', 'src',
          'fed', 'real', 'clip', 'clip_lo', 'clip_first', 'clip_count', 'trace_head', 'trace',
          'writer_id', 'save_started', 'full_seen', 'power_waited')
GATE, QUEUE, LEAVE = 0x10099434, 0x100EDF18, 0x100A6E8C
FRAME, ENCODER, TIMER = 0x10145FC0, 0x102C9B8E, 0x102C9DB8
JPEG_WRITTEN, POWER_READY = 0x1009FC34, 0x1026F196
WIDTH, HEIGHT, STOP_MS = 1632, 1088, 500
PROBE_PATH = b'A:\\WL_LIVE.YUV\0'
# The packet's values, in order: timestamp, timestamp, MP4 bytes, MP4 bytes + 32 (Samsung trailer).
XMP = (
    "http://ns.adobe.com/xap/1.0/\0<x:xmpmeta xmlns:x='adobe:ns:meta/'>"
    "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'><rdf:Description rdf:about=''"
    " xmlns:GCamera='http://ns.google.com/photos/1.0/camera/'"
    " xmlns:OpCamera='http://ns.oplus.com/photos/1.0/camera/'"
    " xmlns:Container='http://ns.google.com/photos/1.0/container/'"
    " xmlns:Item='http://ns.google.com/photos/1.0/container/item/'"
    " GCamera:MotionPhoto='1' GCamera:MotionPhotoVersion='1' GCamera:MotionPhotoPresentationTimestampUs='",
    "' OpCamera:MotionPhotoPrimaryPresentationTimestampUs='",
    "' OpCamera:MotionPhotoOwner='oplus' OpCamera:OLivePhotoVersion='2' OpCamera:VideoLength='",
    "'><Container:Directory><rdf:Seq><rdf:li rdf:parseType='Resource'><Container:Item Item:Semantic='Primary'"
    " Item:Mime='image/jpeg' Item:Padding='24'/></rdf:li><rdf:li rdf:parseType='Resource'><Container:Item"
    " Item:Semantic='MotionPhoto' Item:Mime='video/mp4' Item:Length='",
    "' Item:Padding='0'/></rdf:li></rdf:Seq></Container:Directory></rdf:Description></rdf:RDF></x:xmpmeta>",
)


def toolchain():
    if shutil.which('arm-none-eabi-gcc'):
        return ['arm-none-eabi-gcc', '-nostartfiles'], 'arm-none-eabi-objcopy', 'arm-none-eabi-nm'
    llvm = Path(os.environ.get('ProgramFiles', '')) / 'LLVM/bin'
    tools = [shutil.which(name) or shutil.which(name, path=str(llvm))
             for name in ('clang', 'llvm-objcopy', 'llvm-nm', 'ld.lld')]
    if all(tools):
        return [tools[0], '--target=arm-none-eabi', '-fuse-ld=lld'], tools[1], tools[2]
    raise FileNotFoundError('Live Photo needs GNU Arm Embedded, or LLVM with LLD')


def revision():
    """Of the source and flags; line endings do not count (git may change them)."""
    return hashlib.sha256(SOURCE.read_bytes().replace(b'\r\n', b'\n') + repr(FLAGS).encode()).hexdigest()


def compile_code():
    """Position independent .text only: no data, no literals elsewhere, no library calls."""
    cc, objcopy, nm = toolchain()
    with tempfile.TemporaryDirectory() as temp:
        temp, code = Path(temp), []
        for number, base in enumerate((TEXT, 0xC3456000)):
            elf, binary = temp / f'{number}.elf', temp / f'{number}.bin'
            subprocess.run([*cc, *FLAGS, f'-Wl,-Ttext={base:#x},-e,lp_tick', str(SOURCE), '-o', str(elf)], check=True)
            subprocess.run([objcopy, '-O', 'binary', '-j', '.text', str(elf), str(binary)], check=True)
            code.append(binary.read_bytes())
        if code[0] != code[1]:
            raise ValueError('Live Photo code is not position independent')
        functions = {}
        for line in subprocess.check_output([nm, '-n', str(temp / '0.elf')], text=True).splitlines():
            address, kind, symbol = line.split()
            if kind.upper() in 'RDBG' and not symbol.startswith('_'):
                raise ValueError(f'Live Photo code has a data symbol: {symbol}')
            if symbol in EXPORTS:
                functions[symbol] = (int(address, 16) & ~1) - TEXT
        # Field offsets from the compiler itself, for the trace reader and the tests.
        probe = temp / 'offsets.c'
        probe.write_text(f'#include "{SOURCE.as_posix()}"\n' + ''.join(
            f'char field_{name}[offsetof(struct live,{name})+1];\n' for name in FIELDS), encoding='utf-8')
        obj = temp / 'offsets.o'
        compile_only = [flag for flag in cc if flag != '-fuse-ld=lld']      # clang rejects a linker flag here
        subprocess.run([*compile_only, *FLAGS, '-c', str(probe), '-o', str(obj)], check=True)
        fields = {}
        for line in subprocess.check_output([nm, '-S', str(obj)], text=True).splitlines():
            part = line.split()
            if len(part) == 4 and part[3].startswith('field_'):
                fields[part[3][6:]] = int(part[1], 16) - 1
    if set(functions) != set(EXPORTS) or set(fields) != set(FIELDS) or len(code[0]) > CODE_LIMIT:
        raise ValueError(f'Unexpected Live Photo build: {len(code[0])} bytes, {sorted(functions)}')
    return dict(code=code[0], functions=functions, fields=fields,
                revision=revision())


def add(plan, compiled, *, alone=True):
    """Code, state, hooks and the live-view icon. Sets plan.features['live_photo'] for the menu page and the
    trace reader. alone=False: pre-capture is in the build too and brings the shared LEAVE hook and the
    shared icon (capture.py)."""
    text = compiled['code']                    # bytes from the compiler, hex in the payload module
    code = plan.alloc(bytes.fromhex(text) if isinstance(text, str) else text)
    f = {name: code + offset for name, offset in compiled['functions'].items()}
    state = plan.alloc(bytes(STATE_SIZE))
    state_in = c('r0', state)

    def owned(source, size=128):
        target = plan.alloc(bytes(size))
        plan.put(target, assemble(source, target, size))
        return target

    callback = owned(f"mov r2,r1;mov r1,r0;{state_in}{c('r12', f['lp_encoder'] | 1)}bx r12;", 32)
    parts = []
    for text in XMP:
        raw = text.encode('ascii')
        parts += [plan.alloc(raw), len(raw)]
    plan.put(state, struct.pack('<12I', callback | 1, plan.alloc(PROBE_PATH), *parts))
    armed = f"{c('r12', state + compiled['fields']['armed'])}ldr.w r12,[r12];cmp.w r12,#0;"

    def hook(site, expected, source):
        from ...assembly import jump
        old = bytes.fromhex(expected)
        plan.edit(site, jump(site, owned(source), len(old)), 'live photo', old)

    hook(GATE, 'd5f84401ac30fff7f5fe', f'''
        {armed}beq stock;movs r0,#1;b done;
        stock:ldr.w r0,[r5,#0x144];adds r0,#0xac;{invoke(0x10099228)}
        done:{c('r12', (GATE + 10) | 1)}bx r12;''')
    for site, expected, load, register, rest, call in (
            (0x1009ADBC, '90f8d4105046fff711fe', 'ldrb.w r1,[r0,#0xd4]', 'r1', 'mov r0,r10', 0x1009A9E8),
            (0x1009AF26, '90f8d4105046fff75cfd', 'ldrb.w r1,[r0,#0xd4]', 'r1', 'mov r0,r10', 0x1009A9E8),
            (0x1009EB34, None, 'ldrb.w r2,[r0,#0xd4]', 'r2', 'ldr.w r0,[r4,#0x148]', 0x100E696C)):
        size = 12 if site == 0x1009EB34 else 10
        old = plan.image.read(site, size).hex()
        if expected and old != expected:
            raise ValueError(f'Unexpected code at {site:#x}: {old}')
        # Tail-jump with lr at the instruction after the displaced BL.
        hook(site, old, f'''
            {load};{armed}it ne;movne {register},#4;{rest};
            {c('lr', (site + size) | 1)}{c('r12', call | 1)}bx r12;''')
    # The 1080p source's frame descriptor, where no other size was configured for it.
    hook(FRAME, 'adf8108040f23840adf81200', f'''
        strh.w r8,[sp,#0x10];movw r0,#1080;{armed}beq done;
        movw r0,#{WIDTH};strh.w r0,[sp,#0x10];movw r0,#{HEIGHT};
        done:strh.w r0,[sp,#0x12];{c('r12', (FRAME + 12) | 1)}bx r12;''')
    # H.264 constructor, 1080p class. The displaced branch goes to 0x102C9BA0; r6 is reloaded there.
    hook(ENCODER, plan.image.read(ENCODER, 10).hex(), f'''
        movw lr,#1920;movw r3,#1080;{c('r6', state + compiled['fields']['square'])}ldr r6,[r6];
        cbz r6,done;movw lr,#{WIDTH};movw r3,#{HEIGHT};
        done:{c('r12', 0x102C9BA0 | 1)}bx r12;''')
    hook(TIMER, plan.image.read(TIMER, 10).hex(), f'''
        {c('r0', state + compiled['fields']['stopping'])}ldr r0,[r0];movw r1,#3000;cbz r0,start;movw r1,#{STOP_MS};
        start:{c('r0', 0xC1D6EAC4)}{c('lr', (TIMER + 10) | 1)}{c('r12', 0x10211EE1)}bx r12;''')
    # push {r4-r6,lr}; cmp r1,#0; beq 0x100EDF48; movs r4,#0; b 0x100EDF3A
    hook(QUEUE, '70b5002914d000240be0', f'''
        push {{r0-r6,lr}};mov r3,r2;mov r2,r1;mov r1,r0;{state_in}{invoke(f['lp_frames'])}
        pop {{r0-r3}};cmp r1,#0;beq none;
        movs r4,#0;{c('r12', 0x100EDF3A | 1)}bx r12;
        none:pop {{r4-r6,pc}};''')
    # The writer has already returned from 0x1033DF28. Its return address is the start of
    # this hook, so a write in flight when the card patch loads still returns on an instruction.
    hook(JPEG_WRITTEN, '85f88c004ff00005', f'''
        push {{r0-r3,r12,lr}};mov r2,r0;ldr r1,[r5,#0x30];{state_in}{invoke(f['lp_jpeg_written'])}
        pop {{r0-r3,r12,lr}};strb.w r0,[r5,#0x8c];mov.w r5,#0;ldr.w pc,=0x1009fc3d;''')
    # Both stock callers treat zero as "still busy" and use the stock 100 ms retry.
    # Resume the original readiness function for every request without a pending Live Photo.
    hook(POWER_READY, '10b54ff0010420b1a01e', f'''
        push {{r0-r3,r12,lr}};{state_in}{invoke(f['lp_power_wait'])}
        cmp r0,#0;pop {{r0-r3,r12,lr}};beq stock;movs r0,#0;bx lr;
        stock:push {{r4,lr}};mov.w r4,#1;cbz r0,masked;subs r0,r4,#2;ldr.w pc,=0x1026f1a1;
        masked:ldr.w pc,=0x1026f1a9;''')
    if alone:
        # ldr r0,=0x041A0030; mov r1,r4; ldr r2,[r5,#0x14]; adds r0,#1; blx r2
        hook(LEAVE, 'e74821466a69401c9047', f'''
        {state_in}mov r1,r4;{invoke(f['lp_photo'])}
        mov r1,r4;{c('r0', 0x041A0031)}ldr r2,[r5,#0x14];{c('lr', (LEAVE + 10) | 1)}bx r2;''')
    plan.features['live_photo'] = dict(state=state, functions=f, fields=compiled['fields'],
                                       callback=callback, revision=compiled['revision'])
    if alone:
        live_photo_osd.add(plan, state, f['lp_icon'])


if __name__ == '__main__':
    built = compile_code()
    print(json.dumps({k: v for k, v in built.items() if k != 'code'} | dict(bytes=len(built['code'])), indent=2))
