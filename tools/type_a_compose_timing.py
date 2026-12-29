# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Measure stock UI composition on the camera (#89 Type A in-composition plan).

A temporary TEST.PAT hooks six call-free windows and records the 48 MHz
generic timer. Timed (entry and exit):

  0x104787F2  image 2 entry (both callers; the two 720x480 layer copies)
  0x10478A8A  import 0x1050B7A0 inside image 2 (format, w, h, bytes)
  0x10478A28  cache clean 0x10204B0C inside image 2 (address, bytes)

Entry only, to see what drives the compositions:

  0x10453FAC  redraw request (caller, what, screens)
  0x102BD3BA  widget redraw traversal (container, callback, caller)
  0x10310BF8  UI action dispatch (action code, UI state, caller): marks
              half presses and button actions on the same clock

Each hook replays the displaced instructions (or, when a card hook already
holds the window, jumps to that hook instead), logs, and continues. Entry
hooks keep APSR. Nothing else changes. Logging stops at N records; calls
still go through. The hooks stay until restart.

    python tools/type_a_compose_timing.py               # offline check only
    python tools/type_a_compose_timing.py --run 40      # replace TEST.PAT, record 40 s
    python tools/type_a_compose_timing.py --summary output/type-a-compose/<log>.json
"""
import argparse
import json
from pathlib import Path
import struct
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions import card
from z30_extensions.assembly import assemble, constant as c, jump

RID = 0x6926A9DF
OUT = ROOT / 'output' / 'type-a-compose'
HZ = 48_000_000
N = 4096
STATE, RECORDS = 0xE00, 0x1000
STACKS = RECORDS + 32*N
SNAPS, SNAP_WORDS = 8, 96          # first refresh requests: entry sp, then 96 stack words
SIZE = STACKS + 512*SNAPS
MAGIC = b'TAC1'
IMAGE2, IMPORT, CLEAN = 0x104787F2, 0x1050B7A0, 0x10204B0C
REFRESH_CALLER = 0x10324325         # return address of the stock refresh request
REQUEST_R5 = 0xC182012C            # literal of the redraw request prologue
UI_STATE, UI_TABLE = 0xC18292AC, 0xC201A36C   # literals of the action dispatch
# (site, length, resume, cave offset)
SITES = dict(image2=(IMAGE2, 10, 0x104787FC, 0x000),
             import_=(0x10478A8A, 12, 0x10478A96, 0x200),
             clean=(0x10478A28, 12, 0x10478A34, 0x400),
             request=(0x10453FAC, 8, 0x10453FB4, 0x600),
             traverse=(0x102BD3BA, 10, 0x102BD3C4, 0x800),
             action=(0x10310BF8, 8, 0x10310C00, 0xA00))
KINDS = {1: 'image2', 2: 'import', 3: 'clean', 4: 'request', 5: 'traverse', 6: 'action', 7: 'inject'}
# Optional extra refreshes. The stock property listener 0x104579A0 ends with
# 0x10462894(0x1046283C(), 4): set bit 4 of the GUI event flag, after which the GUI
# task handles property changes (0x102F6AEA) and runs the stock refresh. The probe
# sets the same bit from the GR display worker (dispatch slots also used by
# tools/gr1_timing.py), which runs every frame. Non-blocking; repeated bits merge.
WORKER, WORKER_SLOTS = 0x10283DE5, (0x1069DC50, 0x1069DC98)
GUI_FLAG, SET_FLAG, GUI_REFRESH_BIT = 0x1046283C, 0x10462894, 4
INJECT_CAVE = 0xC00
# (start s, end s, period ms) from the first worker call
SCHEDULE = ((10, 20, 50), (20, 30, 33))
# Stock instructions of each window, replayed with their PC-relative literals as constants.
REPLAY = dict(
    image2='push.w {r4-r11,lr}; sub sp,#0xf4; mov r4,r0; ldr r0,[r0,#0x24]',
    request=f"push {{r4-r6,lr}}; {c('r5', REQUEST_R5)} mov r6,r1; mov r4,r2",
    traverse='push.w {r3-r9,lr}; adds r0,#0x9c; mov r9,r1; movs r7,#0',
    action=f"mov r1,r0; {c('r0', UI_STATE)} ldrb r2,[r0]; {c('r0', UI_TABLE)}")
# Record words 5..7 of the entry hooks. Saved r0..r3 at [sp,#8..20], lr at [sp,#36].
FIELDS = dict(
    # For the stock refresh (caller 0x10324325) also its own caller: 0x1032427E pushes
    # {r4-r8,lr} and keeps sp, so that lr is at entry sp+20, here [sp,#60]. Word 3.
    request=('ldr r5,[sp,#36]; str r5,[r4,#20]; ldr r5,[sp,#12]; str r5,[r4,#24]; ldr r5,[sp,#16]; '
             f"str r5,[r4,#28]; ldr r5,[sp,#36]; {c('r6', REFRESH_CALLER)} cmp r5,r6; bne no_up; "
             'ldr r5,[sp,#60]; str r5,[r4,#12]; {snapshot} no_up:'),
    traverse='ldr r5,[sp,#8]; str r5,[r4,#20]; ldr r5,[sp,#12]; str r5,[r4,#24]; ldr r5,[sp,#36]; str r5,[r4,#28]',
    action=(f"ldr r5,[sp,#8]; str r5,[r4,#20]; {c('r5', UI_STATE)} ldrb r5,[r5]; str r5,[r4,#24]; "
            'ldr r5,[sp,#36]; str r5,[r4,#28]'))


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def alloc(base, tag):
    """r4 = record pointer or 0. Clobbers r5, r6 and flags only."""
    return f"""
        {c('r5', base+STATE)}
    retry_{tag}:
        ldrex r6,[r5,#4]
        cmp r6,#{N}
        bhs full_{tag}
        adds r6,#1
        strex r4,r6,[r5,#4]
        cmp r4,#0
        bne retry_{tag}
        subs r6,#1
        {c('r4', base+RECORDS)}
        add.w r4,r4,r6,lsl #5
        mrc p15,#0,r5,c0,c0,#5
        and r5,r5,#3
        lsl.w r5,r5,#8
        orr r5,r5,#{tag}
        str r5,[r4]
        mrrc p15,#0,r5,r6,c14
        strd r5,r6,[r4,#4]
        b got_{tag}
    full_{tag}:
        clrex
        ldr r6,[r5,#8]
        adds r6,#1
        str r6,[r5,#8]
        movs r4,#0
    got_{tag}:
    """


def finish(tag):
    return f"""
        cmp r4,#0
        beq end_{tag}
        mrrc p15,#0,r5,r6,c14
        strd r5,r6,[r4,#12]
    end_{tag}:
    """


def resume(address):
    # Literal load into pc: no register changes, as in the stock code.
    return f"ldr.w pc,={address | 1:#x}"


def body(name, chain):
    """Continue the hooked function: an earlier card hook on the window stays in the chain."""
    target = (chain or {}).get(name)
    if target:
        return resume(target)
    return f"{REPLAY[name]}; {resume(SITES[name][2])}"


def snapshot(base):
    """Copy the stack above the request entry for the first SNAPS refresh requests.

    r0-r3 are saved on the stack and restored after the fields."""
    return f"""
        {c('r5', base+STATE)}
        ldr r6,[r5,#12]
        cmp r6,#{SNAPS}
        bhs snap_done
        adds r0,r6,#1
        str r0,[r5,#12]
        {c('r1', base+STACKS)}
        add.w r1,r1,r6,lsl #9
        add r2,sp,#40
        str r2,[r1],#4
        movs r3,#{SNAP_WORDS}
    snap_copy:
        ldr r0,[r2],#4
        str r0,[r1],#4
        subs r3,#1
        bne snap_copy
    snap_done:
    """


def entry_cave(base, name, chain):
    tag = list(SITES).index(name) + 1
    return f"""
        push {{r0-r6,lr}}
        mrs r0,apsr
        push {{r0,r1}}
        {alloc(base, tag)}
        cmp r4,#0
        beq skip_{tag}
        {FIELDS[name].format(snapshot=snapshot(base)) if name == 'request' else FIELDS[name]}
    skip_{tag}:
        pop {{r0,r1}}
        msr apsr_nzcvq,r0
        pop {{r0-r6,lr}}
        {body(name, chain)}
    """


def caves(base, chain=None):
    """CHAIN: {site name: target of a card hook already in that window}."""
    image2 = f"""
        push {{r0-r6,lr}}
        {alloc(base, 1)}
        cmp r4,#0
        beq call_1
        ldr r5,[r0,#8]
        str r5,[r4,#20]
        ldr r5,[r0,#4]
        ldr r6,[r0,#0x2C]
        uxth r6,r6
        orr r5,r6,r5,lsl #16
        str r5,[r4,#24]
        ldr r5,[sp,#28]
        str r5,[r4,#28]
    call_1:
        pop {{r0-r3}}
        bl body_1
        {finish(1)}
        pop {{r4-r6,pc}}
    body_1:
        {body('image2', chain)}
    """
    imported = f"""
        ldr.w r0,[r9,r0,lsl #2]
        ldrsh.w r1,[sp,#0x10]
        push {{r0-r6,lr}}
        {alloc(base, 2)}
        cmp r4,#0
        beq call_2
        str r0,[r4,#20]
        orr r5,r1,r2,lsl #16
        str r5,[r4,#24]
        str r3,[r4,#28]
    call_2:
        ldr r5,[sp,#32]
        ldr r6,[sp,#36]
        pop {{r0-r3}}
        push {{r5,r6}}
        {c('r12', IMPORT | 1)}
        blx r12
        add sp,#8
        {finish(2)}
        pop {{r4-r6,lr}}
        {resume(SITES['import_'][2])}
    """
    clean = f"""
        ldrsh.w r1,[sp,#0x12]
        ldr r0,[r4,#8]
        muls r1,r7,r1
        push {{r0-r6,lr}}
        {alloc(base, 3)}
        cmp r4,#0
        beq call_3
        str r0,[r4,#20]
        str r1,[r4,#24]
    call_3:
        pop {{r0-r3}}
        {c('r12', CLEAN | 1)}
        blx r12
        {finish(3)}
        pop {{r4-r6,lr}}
        {resume(SITES['clean'][2])}
    """
    return (image2, imported, clean,
            *(entry_cave(base, name, chain) for name in ('request', 'traverse', 'action')))


def injector(base):
    """GR display worker wrapper: set the GUI refresh bit on SCHEDULE, then the stock worker.

    State words: +16 start tick (low), +20 last injection tick (low), +24 started flag."""
    phases = ''.join(f"""
        {c('r2', int(lo*HZ))} cmp r1,r2; blo phase_{i}_no
        {c('r2', int(hi*HZ))} cmp r1,r2; bhs phase_{i}_no
        {c('r3', int(ms*HZ/1000))} b period
    phase_{i}_no:""" for i, (lo, hi, ms) in enumerate(SCHEDULE))
    return f"""
        push {{r0-r6,lr}}
        {c('r4', base+STATE)}
        mrrc p15,#0,r5,r6,c14
        mov r0,r5
        ldr r2,[r4,#24]
        cmp r2,#0
        bne started
        str r5,[r4,#16]
        movs r2,#1
        str r2,[r4,#24]
    started:
        ldr r2,[r4,#16]
        sub.w r1,r0,r2
        {phases}
        b done
    period:
        ldr r2,[r4,#20]
        sub.w r2,r0,r2
        cmp r2,r3
        blo done
        str r0,[r4,#20]
        {alloc(base, 7)}
        {c('r0', GUI_FLAG | 1)}
        blx r0
        movs r1,#{GUI_REFRESH_BIT}
        {c('r12', SET_FLAG | 1)}
        blx r12
    done:
        pop {{r0-r6,lr}}
        {resume(WORKER)}
    """


def image(base, chain=None, inject=False):
    raw = bytearray(SIZE)
    sources = list(zip(SITES.values(), caves(base, chain)))
    if inject:
        sources.append(((0, 0, 0, INJECT_CAVE), injector(base)))
    for (_, _, _, off), source in sources:
        code = assemble(source, base+off, 0x200)
        raw[off:off+len(code)] = code
    struct.pack_into('<4sII', raw, STATE, MAGIC, 0, 0)
    return bytes(raw)


def edits(eg_read, chain=None, inject=False):
    out = []
    for name, (site, length, _, off) in SITES.items():
        literal = 4 if site % 4 == 0 else 6
        target = (chain or {}).get(name)
        expected = jump(site, target, length) if target else eg_read(site, length)
        out.append(card.CardEdit(site, expected,
                                 jump(site, card.LINK_BASE+off, length), [(literal, card.ABS32)]))
    if inject:
        for slot in WORKER_SLOTS:
            require(eg_read(slot, 4) == struct.pack('<I', WORKER), 'worker slot')
            out.append(card.CardEdit(slot, struct.pack('<I', WORKER),
                                     struct.pack('<I', card.LINK_BASE+INJECT_CAVE+1), [(0, card.ABS32)]))
    card._check_return_into_patch(out)
    return out


def stock_reader():
    from z30_extensions.container import extract_eg
    from z30_extensions.platform.z30_120 import BASE
    eg = extract_eg((ROOT/'Z_30_0120.bin').read_bytes())
    return eg, lambda a, n: eg[a-BASE:a-BASE+n]


def check_literals(read):
    word = lambda a: struct.unpack('<I', read(a, 4))[0]
    require(word(((0x10453FAE+4) & ~3) + 0x320) == REQUEST_R5, 'redraw request literal')
    require(word(((0x10310BFA+4) & ~3) + 0x1E0) == UI_STATE and
            word(((0x10310BFE+4) & ~3) + 0x1E0) == UI_TABLE, 'action dispatch literals')


def build(chain=None, inject=False):
    eg, read = stock_reader()
    check_literals(read)
    a, b, d = card.LINK_BASE, *card.CHECK_BASES
    raw = image(a, chain, inject)
    rel = card.find_relocs(raw, image(b, chain, inject), b-a)
    require(card.relocate(raw, rel, d-a) == image(d, chain, inject), 'third link')
    return card.pack(card.CardPatch(RID, raw, rel, edits(read, chain, inject)))


def verify_injector(blob):
    """Drive the worker wrapper with a 60 Hz frame clock for 40 s.

    Each call must reach the stock worker with the caller's r0-r3, lr and sp; the GUI
    flag must be set with bit 4 only inside the scheduled phases, at their periods."""
    import random
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn import arm_const as a
    from z30_extensions.platform.z30_120 import BASE
    eg, read = stock_reader()
    patch = card.parse(blob)
    base = 0xC6000000
    tail = card.relocate(patch.tail, patch.relocs, base-patch.link_base)
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(BASE, (len(eg)+0xFFFF) & ~0xFFFF)
    u.mem_write(BASE, eg)
    u.mem_map(0x30000000, 0x10000)
    u.mem_map(base, (SIZE+0xFFFF) & ~0xFFFF)
    u.mem_write(base, tail)
    slots = [e for e in patch.edits if e.address in WORKER_SLOTS]
    require(len(slots) == 2, 'slot edits')
    for e in slots:
        require(bytes(u.mem_read(e.address, len(e.expected))) == e.expected, 'stock bytes')
        u.mem_write(e.address, card.relocate(e.replacement, e.relocs, base-patch.link_base))
    flag_obj = struct.unpack('<I', read(((GUI_FLAG+4) & ~3) + 0xFC, 4))[0]
    now = [0]
    def timer(uc, pc, size, _):
        uc.reg_write(a.UC_ARM_REG_R5, now[0] & 0xFFFFFFFF)
        uc.reg_write(a.UC_ARM_REG_R6, now[0] >> 32)
        uc.reg_write(a.UC_ARM_REG_PC, (pc+4) | 1)
    hook_timer(u, tail, base, timer)
    fired, arrived = [], []
    STOP = 0x30000F00
    def set_flag(uc, pc, size, _):
        fired.append((now[0], uc.reg_read(a.UC_ARM_REG_R0), uc.reg_read(a.UC_ARM_REG_R1)))
        uc.reg_write(a.UC_ARM_REG_PC, uc.reg_read(a.UC_ARM_REG_LR))
    def worker(uc, pc, size, _):
        arrived.append([uc.reg_read(r) for r in (a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2,
                                                  a.UC_ARM_REG_R3, a.UC_ARM_REG_LR, a.UC_ARM_REG_SP)])
        uc.reg_write(a.UC_ARM_REG_PC, STOP | 1)
    u.hook_add(UC_HOOK_CODE, set_flag, begin=SET_FLAG, end=SET_FLAG)
    u.hook_add(UC_HOOK_CODE, worker, begin=WORKER & ~1, end=WORKER & ~1)
    rng = random.Random(7)
    entry = struct.unpack('<I', u.mem_read(WORKER_SLOTS[0], 4))[0]
    require(entry == base+INJECT_CAVE+1 and
            struct.unpack('<I', u.mem_read(WORKER_SLOTS[1], 4))[0] == entry, 'slots')
    start = 123_456_789
    frame = HZ / 59.94
    calls = int(40*59.94)
    for i in range(calls):
        now[0] = int(start + i*frame)
        args = [rng.getrandbits(32) for _ in range(4)]
        for r, v in zip((a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2, a.UC_ARM_REG_R3), args):
            u.reg_write(r, v)
        u.reg_write(a.UC_ARM_REG_LR, 0x30000E01)
        u.reg_write(a.UC_ARM_REG_SP, 0x30008000)
        u.emu_start(entry, STOP, count=600)
        require(arrived[-1] == args + [0x30000E01, 0x30008000], f'worker arguments at call {i}')
    require(len(arrived) == calls, 'worker skipped')
    require(all(obj == flag_obj and bits == GUI_REFRESH_BIT for _, obj, bits in fired), 'flag arguments')
    times = [(t-start)/HZ for t, _, _ in fired]
    for lo, hi, ms in SCHEDULE:
        inside = [t for t in times if lo <= t < hi]
        gaps = [b-a_ for a_, b in zip(inside, inside[1:])]
        require(inside and min(gaps) >= ms/1000 - 1e-6 and max(gaps) < ms/1000 + 1.01/59.94,
                f'phase {lo}-{hi}s gaps')
        print(f'  {lo}-{hi} s: {len(inside)} injections, {len(inside)/(hi-lo):.1f}/s', flush=True)
    require(all(any(lo <= t < hi for lo, hi, _ in SCHEDULE) for t in times), 'injection outside schedule')
    count = struct.unpack('<I', u.mem_read(base+STATE+4, 4))[0]
    kinds = {struct.unpack('<I', u.mem_read(base+RECORDS+32*i, 4))[0] & 255 for i in range(count)}
    require(count == len(fired) and kinds == {7}, 'inject records')
    print(f'Verified injector: {calls} worker calls forwarded unchanged; {len(fired)} GUI flag sets '
          f'(bit {GUI_REFRESH_BIT}) only on schedule', flush=True)


def existing_hooks(get):
    """{site name: target} for card jumps already in the windows; stock windows are left out."""
    _, read = stock_reader()
    found = {}
    for name, (site, length, _, _) in SITES.items():
        window = get(site, length)
        if window == read(site, length):
            continue
        literal = 4 if site % 4 == 0 else 6
        target = struct.unpack_from('<I', window, literal)[0]
        require(name in REPLAY and window == jump(site, target, length) and target & 1 and
                0xC1800000 <= target < 0xC7A00000, f'unknown code at {name} {site:#x}: {window.hex()}')
        found[name] = target
    return found


def stand_in(u, name, target):
    """Card hook stand-in at TARGET: save and restore registers, then the stock window."""
    page = target & ~0xFFFF
    if not any(start <= page <= end for start, end, _ in u.mem_regions()):
        u.mem_map(page, 0x20000)
    u.mem_write(target & ~1, assemble(f"""
        push {{r0-r3,r12,lr}}
        pop {{r0-r3,r12,lr}}
        {REPLAY[name]}
        {resume(SITES[name][2])}""", target & ~1, 64))
    site, length = SITES[name][:2]
    u.mem_write(site, jump(site, target, length))


def hook_timer(u, tail, base, timer):
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    from unicorn import UC_HOOK_CODE
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    for off in range(0, 0xE00, 0x200):
        for ins in md.disasm(tail[off:off+0x200], base+off):
            if ins.mnemonic == 'mrrc':
                require(ins.op_str.startswith('p15, #0, r5, r6, c14'), ins.op_str)
                u.hook_add(UC_HOOK_CODE, timer, begin=ins.address, end=ins.address)


def verify_entries(blob, chain=None):
    """Run each entry-only window from its site to its resume address, stock and probed.

    Registers r0-r12, sp, lr, APSR flags and the stack must match; the record must hold
    the expected fields."""
    import random
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn import arm_const as a
    from z30_extensions.platform.z30_120 import BASE
    eg, _ = stock_reader()
    patch = card.parse(blob)
    base = 0xC6000000
    tail = card.relocate(patch.tail, patch.relocs, base-patch.link_base)
    regs = [getattr(a, f'UC_ARM_REG_R{i}') for i in range(13)] + [a.UC_ARM_REG_SP, a.UC_ARM_REG_LR]
    rng = random.Random(89)
    def machine(probed):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(eg)+0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, eg)
        for start, n in ((0xC1800000, 0x100000), (0xC2000000, 0x100000), (0x30000000, 0x10000)):
            u.mem_map(start, n)
        u.mem_write(UI_STATE, bytes([0x5A]))
        if chain:
            for name, target in chain.items():
                stand_in(u, name, target)
        if probed:
            u.mem_map(base, (SIZE+0xFFFF) & ~0xFFFF)
            u.mem_write(base, tail)
            for e in patch.edits:
                require(bytes(u.mem_read(e.address, len(e.expected))) == e.expected, 'window bytes')
                u.mem_write(e.address, card.relocate(e.replacement, e.relocs, base-patch.link_base))
            clock = [5000]
            def timer(uc, pc, size, _):
                clock[0] += 1
                uc.reg_write(a.UC_ARM_REG_R5, clock[0])
                uc.reg_write(a.UC_ARM_REG_R6, 0)
                uc.reg_write(a.UC_ARM_REG_PC, (pc+4) | 1)
            hook_timer(u, tail, base, timer)
        return u
    checked = 0
    for name in ('request', 'traverse', 'action'):
        site, _, stop, _ = SITES[name]
        for trial in range(4):
            lr = REFRESH_CALLER if trial % 2 else rng.getrandbits(32) | 1
            values = [rng.getrandbits(32) for _ in range(13)] + [0x30008000, lr]
            stack = bytes(rng.getrandbits(8) for _ in range(0x200))
            up = struct.unpack_from('<I', stack, 0x100 + 20)[0]
            flags = rng.choice((0x0, 0xF8000000, 0x60000000, 0x90000000))
            out = []
            for probed in (False, True):
                u = machine(probed)
                u.mem_write(0x30008000 - 0x100, stack)
                for r, v in zip(regs, values):
                    u.reg_write(r, v)
                u.reg_write(a.UC_ARM_REG_CPSR, (u.reg_read(a.UC_ARM_REG_CPSR) & 0x07FFFFFF) | flags)
                u.emu_start(site | 1, stop, count=4000)
                require(u.reg_read(a.UC_ARM_REG_PC) == stop, f'{name} did not resume')
                state = [u.reg_read(r) for r in regs] + [u.reg_read(a.UC_ARM_REG_CPSR) >> 27]
                sp = state[13]
                out.append((state, bytes(u.mem_read(sp, 0x30008000 + 0x100 - sp))))
                if probed:
                    count = struct.unpack('<I', u.mem_read(base+STATE+4, 4))[0]
                    rec = struct.unpack('<8I', u.mem_read(base+RECORDS, 32))
                    lr = values[14]
                    expected = dict(request=(lr, values[1], values[2]),
                                    traverse=(values[0], values[1], lr),
                                    action=(values[0], 0x5A, lr))[name]
                    word3 = up if name == 'request' and lr == REFRESH_CALLER else 0
                    require(count == 1 and rec[0] & 255 == list(KINDS.values()).index(name)+1 and
                            rec[1] > 5000 and rec[3:5] == (word3, 0) and rec[5:] == expected,
                            f'{name} record {rec}')
            require(out[0] == out[1], f'{name} state differs')
            if name == 'request' and lr == REFRESH_CALLER:
                n = struct.unpack('<I', u.mem_read(base+STATE+12, 4))[0]
                snap = bytes(u.mem_read(base+STACKS+512*(n-1), 4+4*SNAP_WORDS))
                require(n >= 1 and struct.unpack_from('<I', snap)[0] == 0x30008000 and
                        snap[4:] == bytes(u.mem_read(0x30008000, 4*SNAP_WORDS)), 'stack snapshot')
            checked += 1
    print(f'Verified {checked} entry-hook runs (request, traversal, action): registers, flags, '
          f'stack and records', flush=True)


def verify(blob, chain=None):
    """Run stock image 2 with and without the wrappers in the #89 compose lab."""
    import numpy as np
    import type_a_compose_lab as lab
    eg, _ = stock_reader()
    patch = card.parse(blob)
    base = 0xC6000000
    tail = card.relocate(patch.tail, patch.relocs, base-patch.link_base)
    require(tail == image(base, chain, len(patch.edits) > len(SITES)), 'relocation')
    lower, ui = lab.lower_layer(), lab.ui_layer()
    stock = lab.Lab(eg, inject=False)
    stock.set_layers(lower, ui)
    reference = stock.compose()
    probe = lab.Lab(eg, inject=False)
    probe.set_layers(lower, ui)
    u = probe.u
    u.mem_map(base, (SIZE+0xFFFF) & ~0xFFFF)
    u.mem_write(base, tail)
    for name, target in (chain or {}).items():
        stand_in(u, name, target)
    for e in patch.edits:
        require(bytes(u.mem_read(e.address, len(e.expected))) == e.expected, 'stock window')
        u.mem_write(e.address, card.relocate(e.replacement, e.relocs, base-patch.link_base))
    clock = [0]
    from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_PC
    def timer(uc, pc, size, _):
        clock[0] += 1000
        uc.reg_write(UC_ARM_REG_R5, clock[0] & 0xFFFFFFFF)
        uc.reg_write(UC_ARM_REG_R6, clock[0] >> 32)
        uc.reg_write(UC_ARM_REG_PC, (pc+4) | 1)
    hook_timer(u, tail, base, timer)
    rounds = 3
    logs = [probe.compose() for _ in range(rounds)]
    def same(log):
        # Only arguments the API uses: unused registers may hold stack addresses.
        used = dict(vgSeti=2, import_=4)
        return [(e['api'], tuple(e.get('args', ())[:used.get(e['api'].replace('import', 'import_'), 0)]),
                 e.get('matrix'), e.get('state')) for e in log]
    # VG state carries over between compositions, so compare round by round.
    references = [reference] + [stock.compose() for _ in range(rounds-1)]
    for log, ref in zip(logs, references):
        require(same(log) == same(ref), 'API sequence changed')
    require(np.array_equal(probe.surface, stock.surface), 'composite changed')
    for log in logs:
        for e in log:
            if e['api'] == 'import':
                require(base+0x200 <= e['lr'] < base+0x400, 'import not wrapped')
    count, dropped = struct.unpack_from('<II', u.mem_read(base+STATE+4, 8))
    records = [struct.unpack_from('<8I', u.mem_read(base+RECORDS+32*i, 32)) for i in range(count)]
    kinds = [r[0] & 255 for r in records]
    imports = [e for e in reference if e['api'] == 'import']
    per = kinds[:len(kinds)//rounds]
    require(per.count(1) == 2 and per.count(2) == len(imports) and kinds == per*rounds and dropped == 0,
            f'record kinds {kinds}')
    for r in records:
        require(r[3] + (r[4] << 32) > r[1] + (r[2] << 32), 'exit before entry')
    descriptors = [lab.CAPTURED[lab.LOWER], lab.CAPTURED[lab.UI]]
    images = [r for r in records if r[0] & 255 == 1]
    for r, d in zip(images, descriptors*rounds):
        require(r[5] == struct.unpack_from('<I', d, 8)[0] and
                r[6] & 0xFFFF == struct.unpack_from('<I', d, 0x2C)[0] & 0xFFFF and r[7] == lab.STOP | 1,
                'image 2 fields')
    for r, e in zip([r for r in records if r[0] & 255 == 2], imports*rounds):
        require((r[5], r[6] & 0xFFFF, r[6] >> 16, r[7]) == tuple(e['args'][:4]), 'import fields')
    # Full log: one slot left. Calls must still pass through unchanged.
    u.mem_write(base+STATE+4, struct.pack('<I', N-1))
    ref = stock.compose()
    require(same(probe.compose()) == same(ref) and np.array_equal(probe.surface, stock.surface),
            'full log changed composition')
    count, dropped = struct.unpack_from('<II', u.mem_read(base+STATE+4, 8))
    require(count == N and dropped == len(per)-1, f'full log accounting {count} {dropped}')
    cleans = per.count(3)
    print(f'Verified {rounds} compositions: API sequence, matrices, VG state and composite unchanged; '
          f'{len(images)//rounds} image 2, {per.count(2)} import, {cleans} clean records each', flush=True)
    return dict(per_composition=per)


def decode(data):
    magic, count, dropped = struct.unpack_from('<4sII', data, STATE)
    require(magic == MAGIC, 'log header')
    rows = []
    for i in range(min(count, N)):
        k, a, b, e, f, x, y, z = struct.unpack_from('<8I', data, RECORDS+32*i)
        kind = KINDS.get(k & 255, k & 255)
        row = dict(kind=kind, core=k >> 8 & 3, t0=a+(b << 32), a=x, b=y, c=z)
        if kind in ('request', 'traverse', 'action'):
            row.update(t1=None, up=e)          # entry only; word 3 is the refresh caller
        else:
            row['t1'] = (e+(f << 32)) if (e or f) else None
        rows.append(row)
    snaps = []
    for i in range(min(struct.unpack_from('<I', data, STATE+12)[0], SNAPS)):
        words = struct.unpack_from(f'<{SNAP_WORDS+1}I', data, STACKS+512*i)
        snaps.append(dict(sp=words[0], words=list(words[1:])))
    return dict(count=count, dropped=dropped, rows=rows, stacks=snaps)


def stack_walk(snap):
    """Return addresses in a stack snapshot: odd code words that follow a BL or BLX."""
    _, read = stock_reader()
    found = []
    for i, w in enumerate(snap['words']):
        if not (w & 1 and 0x10020000 < w < 0x10700000):
            continue
        hi, lo = struct.unpack('<HH', read((w & ~1) - 4, 4))
        if (hi & 0xF800 == 0xF000 and lo & 0xC000 == 0xC000) or (lo & 0xFF87 == 0x4780):
            found.append(f'+{4*i:#x}:{w:#x}')
    return found


def summarize(log):
    import statistics as st
    rows = log['rows']
    done = [r for r in rows if r['t1'] is not None]
    timed = [r for r in rows if r['kind'] in ('image2', 'import', 'clean')]
    def us(r):
        return (r['t1']-r['t0']) * 1e6 / HZ
    def stats(values):
        values = sorted(values)
        if not values:
            return None
        pick = lambda q: values[min(len(values)-1, int(q*len(values)))]
        return dict(n=len(values), median=round(st.median(values), 1), p90=round(pick(.9), 1),
                    max=round(values[-1], 1))
    out = dict(records=log['count'], dropped=log['dropped'],
               incomplete=len(timed)-len(done))
    images = [r for r in done if r['kind'] == 'image2']
    ui = [r for r in images if (r['b'] & 0xFFFF) == 0]
    if rows:
        span = (rows[-1]['t0']-rows[0]['t0']) / HZ
        out['span_s'] = round(span, 2)
    for key in sorted({(r['b'] >> 16, r['b'] & 0xFFFF, r['a']) for r in images}):
        group = [r for r in images if (r['b'] >> 16, r['b'] & 0xFFFF, r['a']) == key]
        out.setdefault('image2', []).append(dict(kind=key[0], src_blend=key[1], src=hex(key[2]),
                                                 callers=sorted({hex(r['c']) for r in group}),
                                                 duration_us=stats([us(r) for r in group])))
    if len(ui) > 1:
        gaps = [(b['t0']-a['t0']) * 1e3 / HZ for a, b in zip(ui, ui[1:])]
        out['ui_copy_interval_ms'] = stats(gaps)
        out['ui_copies_per_s'] = round((len(ui)-1) / ((ui[-1]['t0']-ui[0]['t0']) / HZ), 2)
    for kind in ('import', 'clean'):
        group = [r for r in done if r['kind'] == kind]
        out[kind] = dict(duration_us=stats([us(r) for r in group]),
                         bytes=sorted({r['c'] if kind == 'import' else r['b'] for r in group})[:8])
    out['cores'] = sorted({r['core'] for r in rows})
    if log.get('stacks'):
        out['refresh_stacks'] = [stack_walk(snap) for snap in log['stacks']]
    from collections import Counter
    span = max((rows[-1]['t0']-rows[0]['t0']) / HZ, 1e-9) if rows else 1
    start = rows[0]['t0'] if rows else 0
    requests = [r for r in rows if r['kind'] == 'request']
    out['requests'] = [dict(caller=hex(k[0]), what=hex(k[1]), screens=hex(k[2]), n=n, per_s=round(n/span, 2))
                       for k, n in Counter((r['a'], r['b'], r['c']) for r in requests).most_common(12)]
    out['refresh_callers'] = {(hex(k) if k is not None else 'unrecorded'): n for k, n in Counter(r.get('up') for r in requests
                                                            if r['a'] == REFRESH_CALLER).most_common()}
    out['traversals'] = [dict(container=hex(k[0]), callback=hex(k[1]), caller=hex(k[2]), n=n,
                              per_s=round(n/span, 2))
                         for k, n in Counter((r['a'], r['b'], r['c']) for r in rows
                                             if r['kind'] == 'traverse').most_common(8)]
    out['actions'] = [dict(t=round((r['t0']-start)/HZ, 2), code=hex(r['a']), ui_state=r['b'], caller=hex(r['c']))
                      for r in rows if r['kind'] == 'action'][:60]
    # Attribute each UI copy to the latest redraw request in the 300 ms before it.
    cause = Counter()
    for u in ui:
        before = [r for r in requests if 0 <= u['t0']-r['t0'] <= 0.3*HZ]
        cause[hex(before[-1]['a']) if before else 'none'] += 1
    out['ui_copy_latest_request_caller'] = dict(cause.most_common())
    # UI copies per second, second by second, with the actions in that second.
    timeline = []
    for sec in range(int(span)+1):
        lo, hi = start + sec*HZ, start + (sec+1)*HZ
        acts = [hex(r['a']) for r in rows if r['kind'] == 'action' and lo <= r['t0'] < hi]
        timeline.append(f"{sec:3d}s ui {sum(lo <= u['t0'] < hi for u in ui):2d} "
                        f"req {sum(lo <= r['t0'] < hi for r in requests):2d} {' '.join(acts)}")
    out['timeline'] = timeline
    injects = [r for r in rows if r['kind'] == 'inject']
    if log.get('inject') and injects:
        # Phase times count from the first worker call; the first injection is one
        # period or less after the first phase starts.
        zero = injects[0]['t0'] - log['inject'][0][0]*HZ
        edges = [0] + [x for lo, hi, _ in log['inject'] for x in (lo, hi)] + [(rows[-1]['t0']-zero)/HZ]
        phases = []
        for lo, hi in sorted({(a_, b_) for a_, b_ in zip(edges, edges[1:]) if b_ > a_}):
            tlo, thi = zero + lo*HZ, zero + hi*HZ
            sel = [u for u in ui if tlo <= u['t0'] < thi]
            gaps = [(b_['t0']-a_['t0']) * 1e3 / HZ for a_, b_ in zip(sel, sel[1:])]
            reqs = [r for r in rows if r['kind'] == 'request' and tlo <= r['t0'] < thi]
            phases.append(dict(seconds=f'{lo:g}-{hi:.1f}',
                               injected=sum(tlo <= r['t0'] < thi for r in injects),
                               requests=len(reqs), ui_copies=len(sel),
                               ui_per_s=round(len(sel)/(hi-lo), 2),
                               ui_interval_ms=stats(gaps),
                               ui_copy_us=stats([us(u) for u in sel])))
        out['inject_phases'] = phases
    return out


def capture(seconds, inject=False):
    from inspect_camera_usb import device_info
    from z30_ptp_xfer import WpdClient, do_push
    client = WpdClient('Z 30')
    def read(op, *args):
        rc, data = client.read_data(op, args)
        require(rc == 0x2001 and data, f'diagnostic read {rc:#x}')
        return bytes(data)
    def get(addr, n):
        data = read(0x9FF1, addr, n)
        require(len(data) == n, 'short read')
        return data
    try:
        info = device_info(read(0x1001))
        require((info['model'], info['firmware']) == ('Z 30', 'V1.20'), 'model')
        require(b'V=0205 R=6926A9DF' in read(0x9FF6, 0, 0, 160), 'loader')
        chain = existing_hooks(get)
        print('chained to card hooks:', {k: hex(v) for k, v in chain.items()} or 'none', flush=True)
        blob = build(chain, inject)
        verify(blob, chain)
        verify_entries(blob, chain)
        if inject:
            verify_injector(blob)
        patch = card.parse(blob)
        for e in patch.edits:
            require(get(e.address, len(e.expected)) == e.expected,
                    f'{e.address:#x} is not stock (another hook or an earlier probe); restart first')
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / 'TEST.PAT'
        path.write_bytes(blob)
        do_push(client, 'test-pat', path, 32768)
        status, base, size, count, failure = struct.unpack('<5I', read(0x9FF9))
        print('loader', status, hex(base), size, count, hex(failure), flush=True)
        require(status == 1 and size == len(patch.tail) and count == len(SITES) + 2*inject and
                base % 65536 == 0 and 0xC1800000 <= base < 0xC7A00000, 'loader refused the probe')
        for e in patch.edits:
            require(get(e.address, len(e.replacement)) ==
                    card.relocate(e.replacement, e.relocs, base-patch.link_base), 'hook not installed')
        start = time.time()
        while time.time() - start < seconds:
            time.sleep(min(5, seconds - (time.time()-start)) if seconds > time.time()-start else 0)
            n = struct.unpack('<I', get(base+STATE+4, 4))[0]
            print(f'{time.time()-start:5.1f}s  records {n}', flush=True)
            if n >= N:
                break
        data = b''.join(get(base+j, 4096) for j in range(0, SIZE, 4096))
        log = decode(data)
        log.update(base=base, seconds=seconds, inject=SCHEDULE if inject else None, chain={k: hex(v) for k, v in chain.items()})
        out = OUT / f'compose-{time.time_ns()}.json'
        out.write_text(json.dumps(log), encoding='utf8')
        print(out)
        print(json.dumps(summarize(log), indent=1))
    finally:
        client.device.Close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--run', type=float, metavar='SECONDS',
                        help='replace TEST.PAT on the connected body and record')
    parser.add_argument('--inject', action='store_true',
                        help='also set the GUI refresh event on SCHEDULE from the display task')
    parser.add_argument('--summary', type=Path, help='summarize a saved log')
    args = parser.parse_args()
    if args.summary:
        print(json.dumps(summarize(json.loads(args.summary.read_text(encoding='utf8'))), indent=1))
        sys.exit()
    if args.run:
        capture(args.run, args.inject)
    else:
        verify(build())
        verify_entries(build())
        # Same probe chained behind card hooks (addresses only for the stand-ins).
        chain = dict(image2=0xC2DE5CA5, request=0xC2DE6001, traverse=0xC2DE6101, action=0xC2DE6201)
        verify(build(chain), chain)
        verify_entries(build(chain), chain)
        injected = build(chain, inject=True)
        verify(injected, chain)
        verify_entries(injected, chain)
        verify_injector(injected)
