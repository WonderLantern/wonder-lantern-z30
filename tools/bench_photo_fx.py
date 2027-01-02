# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare the soft focus, film grain and skin softening payloads with those of another commit.

Runs both under Unicorn on the same 5568-pixel-wide synthetic photo (gradients, noise, a few
highlights): the bytes must match, and the instructions executed are counted. Instructions
only: cache misses, uncached reads and the 1 ms sleeps are not modelled, so this ranks kernels
but does not give camera times (read those from the effect timings on the camera).
"""
import argparse, random, struct, subprocess, types
from pathlib import Path
from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from unicorn import UC_ARCH_ARM, UC_HOOK_BLOCK, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_SP)
from z30_extensions.assembly import assemble
from z30_extensions.host import film_grain as grain_host

ROOT = Path(__file__).resolve().parents[1]
CODE, HELP, DATA, CTX, PLANE, POOL = 0x20000000, 0x20010000, 0x21000000, 0x22000000, 0x90000000, 0x8B000000
STOP, STACK = HELP + 0x800, 0x23010000
W = 5568
STRIP_ROWS = 8
STATE, INFO, ARGS, DESC, CALL = CTX + 0x800, CTX + 0x2000, CTX + 0x3000, CTX + 0x3100, CTX + 0x3200
PAR = ('push {r4-r9,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;add r8,r6,r7;subs r8,#1;udiv r8,r8,r7;movs r9,#0;'
       'lp:cmp r9,r8;bhs out;mul r1,r9,r7;add r2,r1,r7;cmp r2,r6;it hi;movhi r2,r6;and r3,r9,#1;mov r0,r5;blx r4;'
       'adds r9,#1;b lp;out:movs r0,#0;pop {r4-r9,pc};')
PIPE = ('push {r4-r9,lr};sub sp,#92;mov r4,r0;mov r5,r1;mov r6,r2;ldrh r7,[r6,#12];movs r8,#0;str r8,[sp,#88];'
        'lp:cmp r8,r7;bhs out;ldrh r0,[r6,#2];str r0,[sp,#8];ldr r1,[r6,#20];mla r1,r8,r0,r1;str r1,[sp];'
        f'str r8,[sp,#16];movs r0,#{STRIP_ROWS};str r0,[sp,#20];ldrh r0,[r6,#10];str r0,[sp,#24];movs r0,#2;'
        'str r0,[sp,#84];mov r0,r5;mov r1,sp;ubfx r2,r8,#3,#1;blx r4;adds r8,#8;b lp;'
        'out:movs r0,#0;add sp,#92;pop {r4-r9,pc};')

# The LUT's shape: 64-row, 1856-column rectangles of a 5568-pixel-wide image, last to first.
RECT = ('push {r4-r9,lr};sub sp,#92;mov r4,r0;mov r5,r1;mov r6,r2;ldrh r7,[r6,#12];lsrs r7,r7,#6;'
        'add r7,r7,r7,lsl #1;lp:subs r7,#1;blt out;movs r0,#3;udiv r1,r7,r0;mls r2,r1,r0,r7;lsls r1,r1,#6;'
        'str r1,[sp,#16];movw r0,#1856;str r0,[sp,#24];mul r2,r2,r0;str r2,[sp,#88];movw r0,#5568;str r0,[sp,#8];'
        'mla r2,r1,r0,r2;ldr r0,[r6,#20];add r2,r2,r0;str r2,[sp];movs r0,#64;str r0,[sp,#20];movs r0,#2;'
        'str r0,[sp,#84];mov r0,r5;mov r1,sp;and r2,r7,#1;blx r4;b lp;'
        'out:movs r0,#0;add sp,#92;pop {r4-r9,pc};')


def photo(rows):
    rng = random.Random(5)
    noise = [rng.randrange(-9, 10) for _ in range(9973)]
    out = bytearray(W * rows)
    for y in range(rows):
        for x in range(W):
            v = 40 + (x * 130) // W + (y & 63) + noise[(y * 577 + x) % 9973]
            if 3000 < x < 3300 and 40 < y < 200:
                v += 120
            out[y * W + x] = 0 if v < 0 else 255 if v > 255 else v
    return bytes(out)


def run(code, state, plane, rows, layout, data=b'', pool_limit=1 << 30, faces=(), count=True, rect=False, setup=None):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for base, size in ((CODE, 0x20000), (DATA, 0x100000), (CTX, 0x10000), (STACK - 0x10000, 0x10000),
                       (PLANE, (len(plane) + 4095) & ~4095), (POOL, 0x400000), (0x100C0000, 0x10000), (0x10200000, 0x20000),
                       (0xC18E0000, 0x10000), (0xC2590000, 0x10000)):
        u.mem_map(base, size)
    u.mem_write(CODE, code)
    u.mem_write(HELP, assemble(PAR, HELP, 0x200))
    u.mem_write(HELP + 0x200, assemble(RECT if rect else PIPE, HELP + 0x200, 0x200))
    u.mem_write(DATA, data)
    u.mem_write(PLANE, plane)
    u.mem_write(0xC18EB098, struct.pack('<I', 1000))
    stubs = {0x100CC4F2: 'movs r0,#0;bx lr;', 0x100CC588: 'bx lr;', 0x1021994A: 'bx lr;', 0x10204B7C: 'bx lr;',
             0x10204B0C: 'bx lr;', 0x100CC63C: f'mov r2,#{min(pool_limit, 0x400000)};cmp r1,r2;ite ls;movls r0,#1;movhi r0,#0;bx lr;'}
    for addr, src in stubs.items():
        u.mem_write(addr, assemble(src, addr, 64))
    u.mem_write(0x100CC512, assemble('movw r0,#0x4000;movt r0,#0x2200;bx lr;', 0x100CC512, 64))
    u.mem_write(CTX + 0x4000, struct.pack('<4I', 0, CTX + 0x4008, POOL, 0x400000))
    u.mem_write(STATE, struct.pack('<4I', *state))
    u.mem_write(CTX + 0x3A4, struct.pack('<I', INFO))
    u.mem_write(INFO + 0x228, b'\3')
    desc = bytearray(32)
    desc[0] = 1
    struct.pack_into('<HH', desc, 2, W, W)
    struct.pack_into('<HH', desc, 10, W, rows)
    struct.pack_into('<II', desc, 20, PLANE, PLANE + 0x2000000)
    u.mem_write(DESC, bytes(desc))
    u.mem_write(ARGS, struct.pack('<I', DESC))
    table = bytearray(0x3C + 0x40 * 16)
    struct.pack_into('<HH', table, 10, W // 8, rows // 8)
    struct.pack_into('<I', table, 0x38, len(faces))
    for i, box in enumerate(faces):
        table[0x40 + i * 0x40] = 1
        struct.pack_into('<4h', table, 0x42 + i * 0x40, *box)
    u.mem_write(0xC259EF18, bytes(table))
    words = dict(par=HELP | 1, pipe=(HELP + 0x200) | 1, data=DATA)
    call = [ARGS, CTX, 0x100A619D, STATE] + [words[k] for k in layout] + [0] * 4
    u.mem_write(CALL, struct.pack(f'<{len(call)}I', *call))

    par = [0]
    def cp15(uc, addr, size, ops):
        w1, w2 = ops
        reg = UC_ARM_REG_R0 + (w2 >> 12)
        crn, crm = w1 & 15, w2 & 15
        if w1 & 0x10:
            uc.reg_write(reg, 1 if crn == 1 else 0 if crn == 2 else par[0])
        elif crn == 7 and crm == 8:
            par[0] = uc.reg_read(reg) & 0xFFFFF000         # identity, normal non-cacheable
        uc.reg_write(UC_ARM_REG_PC, (addr + 4) | 1)
    for off in range(0, len(code) - 3, 2):
        w1, w2 = struct.unpack_from('<2H', code, off)
        if (w1 & 0xFF00) == 0xEE00 and ((w2 >> 8) & 15) == 15 and w2 & 0x10:
            u.hook_add(UC_HOOK_CODE, cp15, (w1, w2), CODE + off, CODE + off)
    md, sizes, total = Cs(CS_ARCH_ARM, CS_MODE_THUMB), {}, [0]
    def block(uc, addr, size, _):
        n = sizes.get((addr, size))
        if n is None:
            n = sizes[addr, size] = sum(1 for _ in md.disasm(bytes(uc.mem_read(addr, size)), addr))
        total[0] += n
    if count:
        u.hook_add(UC_HOOK_BLOCK, block, None, CODE, CODE + 0xFFFF)
    u.reg_write(UC_ARM_REG_CPSR, 0x33)
    u.reg_write(UC_ARM_REG_SP, STACK - 0x100)
    u.reg_write(UC_ARM_REG_LR, STOP | 1)
    u.reg_write(UC_ARM_REG_R0, CALL)
    if setup:
        setup(u)
    u.emu_start(CODE | 1, STOP)
    return bytes(u.mem_read(PLANE, len(plane))), total[0], struct.unpack('<I', u.mem_read(STATE + 12, 4))[0]


def payload(name, ref=None):
    path = f'src/z30_extensions/features/photo/{name}_payload.py'
    text = (subprocess.run(['git', 'show', f'{ref}:{path}'], cwd=ROOT, capture_output=True, check=True).stdout.decode()
            if ref else (ROOT / path).read_text(encoding='utf-8'))
    module = types.ModuleType(name)
    exec(text, module.__dict__)
    return module.CODE


def grain_data(ref):
    """Older payloads take raw levels and steps instead of packed tables."""
    if ref:
        host = subprocess.check_output(['git', 'show', f'{ref}:src/z30_extensions/host/film_grain.py'], cwd=ROOT)
        if b'def payload_data(' not in host:
            return grain_host.data_blob()
    return grain_host.payload_data()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', default='HEAD', help='commit of the payloads to compare with')
    args = parser.parse_args()
    packed, old_grain = grain_data(None), grain_data(args.ref)
    # Before rectangle support the callback expected whole rows, even with a LUT.
    rect_capable = {name: b'PIPE_ANY_SHAPE' in subprocess.check_output(
        ['git', 'show', f'{args.ref}:modules/{name}/{name}.c'], cwd=ROOT) for name in ('soft_focus', 'film_grain')}
    rows = 256
    plane = photo(rows)
    boxes = ((200, 16, 100, 28), (520, 15, 90, 24))
    cases = [(f'soft focus {n} level {lv}', 'soft_focus', (s, 0, lv, 0), ('par', 'pipe'), {})
             for s, n in ((1, 'white'), (2, 'black')) for lv in (0, 1, 2)]
    cases += [(f'film grain {s}/{lv}', 'film_grain', (s, 0, lv, 0), ('data', 'par', 'pipe'), dict(data=packed))
              for s, lv in ((1, 0), (2, 3))]
    cases += [(f'skin level {lv}{t}', 'skin_soften', (lv, 0, 0, 0), ('par',), dict(faces=boxes, pool_limit=lim))
              for lv, t, lim in ((1, '', 1 << 30), (2, '', 1 << 30), (3, '', 1 << 30), (3, ' (small pool)', 0x5000))]
    cases += [(f'{label} rectangles', name, state, layout, dict(extra, rect=True))
              for label, name, state, layout, extra in cases if name != 'skin_soften' and state[2] in (1, 3)]
    failed = False
    strips = {}
    for label, name, state, layout, extra in cases:
        baseline = dict(extra)
        if extra.get('rect') and not rect_capable[name]:
            baseline['rect'] = False
        if name == 'film_grain':
            baseline['data'] = old_grain
        old, n0, c0 = run(payload(name, args.ref), state, plane, rows, layout, **baseline)
        new, n1, c1 = run(payload(name), state, plane, rows, layout, **extra)
        same = old == new and c0 == c1 == 1 and new != plane
        if extra.get('rect'):
            same &= new == strips[name, state]
        else:
            strips[name, state] = new
        failed |= not same
        px = len(plane)
        print(f'{label:28} {"same bytes" if same else f"DIFFERENT ({c0}, {c1})":12} '
              f'{n0 / px:6.2f} -> {n1 / px:6.2f} instructions / image pixel  ({n1 / n0 - 1:+.0%})', flush=True)
    raise SystemExit(failed)


if __name__ == '__main__':
    main()
