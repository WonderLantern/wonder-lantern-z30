# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant hooks on the lens drive command builders, for SD modules (2026-11-28).

The lens link keeps 88 commands (table 0x115C4514, 24-byte entries {opcode, lengths,
?, buffer 0, buffer 1, flags}; per-command counters at 0xC28E4F00). Command 0x48
(lens opcode 0xE6, 10 bytes, body to lens) is sent mostly while AF works (the lens logs
LN000043 / 49 / 86: ~15 a second during a half-press); its builder 0x100F7CC4(params)
packs params[0..3] (an int32, the drive amount or target), params[4], params[5] and
flag bits into the buffer. Command 0x49 (builder 0x100F7D2E) is the same with the
int32 at params+0xC. Both entries start push.w {r4-r8,lr}; mov r4,r0; movs r0,#cmd:
those 8 bytes and the bl 0x100FBB6C that follows jump to a stub that, only while DRIVE_CELL is non-zero, first calls
cb(params, cmd) (the module may read, later clamp, the params), then runs them.
DRIVE_CELL is +0x08 of the unused page-0 menu record 0xC1832D24, the afzone_hook /
AF-C tracker zone cell: never built together.
"""
from ...assembly import assemble, jump

SITES = {0x48: 0x100F7CC4, 0x49: 0x100F7D2E}
DRIVE_CELL = 0xC1832D2C
BUFFER = 0x100FBB6C            # get the command's buffer (the bl that follows the 8 bytes)


def stock(cmd, site):
    bl = site + 8
    off = BUFFER - (bl + 4)
    s = (off >> 24) & 1; i1 = (off >> 23) & 1; i2 = (off >> 22) & 1
    j1 = (1 - i1) ^ s; j2 = (1 - i2) ^ s
    hi = 0xF000 | (s << 10) | ((off >> 12) & 0x3FF); lo = 0xD000 | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF)
    return bytes.fromhex('2de9f041 0446') + bytes((cmd, 0x20)) + hi.to_bytes(2, 'little') + lo.to_bytes(2, 'little')


def source(cmd, back):
    return f'''
        push {{r0, r1, r2, r3, r12, lr}};
        movw r3, #{DRIVE_CELL & 0xFFFF}; movt r3, #{DRIVE_CELL >> 16}; ldr r3, [r3];
        cbz r3, skip;
        movs r1, #{cmd};
        blx r3;
        skip: pop {{r0, r1, r2, r3, r12, lr}};
        push.w {{r4, r5, r6, r7, r8, lr}};
        mov r4, r0;
        movs r0, #{cmd};
        ldr.w r12, ={BUFFER | 1}; blx r12;
        ldr.w pc, ={back | 1};
    '''


def add(plan):
    if plan.image.words(DRIVE_CELL, 1) != (0,):
        raise ValueError('Lens drive hook cell is not zero in stock data')
    codes = {}
    for cmd, site in SITES.items():
        if plan.image.read(site, 12) != stock(cmd, site):
            raise ValueError(f'Unexpected stock bytes at the lens command {cmd:#x} builder')
        code = plan.alloc(bytes(64))
        raw = assemble(source(cmd, site + 12), code, 64)
        plan.put(code, raw)
        plan.edit(site, jump(site, code, 12), f'lensdrv-hook-{cmd:#x}', expected=stock(cmd, site))
        codes[hex(cmd)] = hex(code)
    plan.features['lensdrv_hook'] = dict(
        sites={hex(c): hex(s) for c, s in SITES.items()}, code=codes, cell=hex(DRIVE_CELL),
        callback='cb(params, cmd) before the lens drive command buffer is filled, in the lens command task',
        dormant='The stock builders run unchanged while the cell is zero')
    return codes
