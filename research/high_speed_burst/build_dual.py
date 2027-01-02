# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the standalone drive selector from local C1.20 and pinned kit inputs."""

import argparse
import json
from pathlib import Path
import struct

import link_v89 as v
import drive_guard
import dual_menu
from compile_core import PROFILES, check, digest, prepare, compile_arm, read_kit
from dual_core import BUILDS
from link_v89 import CORE, ACTIVE, READY, ROOT, card
from z30_extensions.assembly import assemble, constant as c, jump


def generate(plan, src, cores, extension=None):
    base = plan.tail_base
    delta = base - src.link_base
    shell = bytearray(card.relocate(src.tail, src.relocs, delta))
    # Remove the old core. Preserve the pinned task, exposure and IRQ bridges.
    shell[CORE:READY] = bytes(READY - CORE)
    check(plan.alloc(shell) == base, 'Shell moved')
    plan.alloc(bytes(-plan.address % 64))
    size = extension.size if extension else 151472
    state = plan.alloc(struct.pack('<Ii', 0, -1) + bytes(size - 8))
    ctl = plan.alloc(struct.pack('<7I', 0, 0, state, base + ACTIVE, base + 0x1018D, 0, base + READY))
    if extension:
        check(plan.alloc(bytes(8)) == ctl + 28, 'Burst choice layout')
    starts, functions = {}, {}
    for name, (code, syms) in cores.items():
        abi = syms['observer_sustain_layout']
        if extension:
            extension.validate(name, code, syms)
        else:
            check(code[abi : abi + 72] == src.tail[READY - 72 : READY], 'State ABI mismatch')
            check(struct.pack('<I', BUILDS[name]) in code, 'Wrong burst variant')
        starts[name] = plan.alloc(code)
        functions[name] = {key: starts[name] + s for key, s in syms.items()}
    check(not base & 65535 and src.link_base == card.LINK_BASE, 'Unexpected image alignment')
    veneers = {old: CORE + 48 * i for i, old in enumerate(v.EXPORTS)}
    mapped = []
    for off, kind in src.relocs:
        old = v.destination(src.tail, off, kind) - src.link_base
        if CORE <= old < READY:
            check(old in veneers and kind == card.MOVT, 'Unknown bridge target')
            v.put_immediate(shell, off - 4, veneers[old] | 1)
            mapped.append(old)
    check(len(mapped) == 63 and set(mapped) == set(veneers), 'Missing bridge')
    plan.put(base, shell)

    def put(offset, assembly, size):
        plan.put(base + offset, assemble(assembly, base + offset, size))

    # The old menu's heap is gone. Workers and IRQs get one shared state.
    put(0x4348, c('r0', ctl) + 'ldr r0,[r0,#8];bx lr;', 12)
    for old, pos in veneers.items():
        entry = v.EXPORTS[old]
        slow, fast = [functions[k][entry] | 1 for k in ('C20', 'C30')]
        put(
            pos,
            f"""{c('r12', ctl)}ldr.w r12,[r12];cmp r12,#1;beq slow;
            {c('r12', fast)}bx r12;slow:{c('r12', slow)}bx r12;""",
            48,
        )
    # Preserve the stock 4896 comparison and both original return paths.
    gate = CORE + 0x900
    put(v.PERIOD_IMM, f'b.w #{base + gate};', 8)
    put(
        gate,
        f"""{c('r3', ctl)}ldr r3,[r3];cmp r3,#1;bne fast;
        movw r3,#7348;b compare;fast:movw r3,#4898;compare:cmp r2,r3;bne miss;
        b.w #{base + 0x1337E};miss:b.w #{base + 0x1338A};""",
        48,
    )
    # Retire all v89 UI hooks and its heap initializer, retaining the resident check.
    check(
        [e.address for e in src.edits[:3] + src.edits[-5:]]
        == [0xC1875524, 0xC187552C, 0xC1837170, 0x1045E33C, 0x104571FE, 0x103CE804, 0x10475A58, 0x1045C99C],
        'Unexpected shell menu',
    )
    if extension:
        extension.bind(plan, ctl, state, starts, functions)
        return
    for e in src.edits[3:-5]:
        plan.edit(e.address, card.relocate(e.replacement, e.relocs, delta), 'Burst capture', e.expected)
    plan.on_load(base + 0x101A4)
    ui = dual_menu.install(plan, ctl, functions['C30'])
    guard = plan.alloc(drive_guard.guard(base, plan.address - base))
    plan.edit(drive_guard.SITE, jump(drive_guard.SITE, guard), 'Burst H+ limit', drive_guard.BEFORE)
    plan.features['dual'] = dict(
        control=ctl - base, state=state - base, offsets={k: a - base for k, a in starts.items()}, ui=ui
    )


def build(stock, resident, kit, folder):
    src = card.parse(kit['bin/WL.PATCH'])
    check(src.resident_id == resident.identity == v.RESIDENT and len(src.edits) == 59, 'Wrong loader')
    cores = {name: v.read_core(folder / name) for name in PROFILES}

    def link(plan):
        plan.resident = resident.symbols
        generate(plan, src, cores)

    pkg, features = card.link_standalone(stock, resident, link, 'dual burst')
    return pkg, features['dual']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zip', type=Path, required=True)
    parser.add_argument('--eg', type=Path, default=ROOT / 'build/expeed6/eg.bin')
    parser.add_argument('--resident', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--drive', type=Path, required=True)
    parser.add_argument('--reuse', action='store_true', help='Reuse existing compiled cores')
    args = parser.parse_args()
    kit = read_kit(args.zip)
    if not args.reuse:
        for name in PROFILES:
            prepare(kit, args.out / name, name, dual=True)
            compile_arm(args.out / name, name)
    stock = args.eg.read_bytes()
    resident = card.load_resident(args.resident / card.RESIDENT_NAME, args.resident / card.REPORT_NAME)
    pkg, layout = build(stock, resident, kit, args.out)
    blob = card.pack(pkg)
    pkg = card.parse(blob)
    print('linked', len(blob), layout, flush=True)
    restored = card._restore_check(stock, resident, pkg, [], False)
    print('restore', restored, flush=True)
    loaded = v.load_in_unicorn(resident, pkg)
    print('loader', loaded, flush=True)
    from verify_dual import verify

    tests = verify(stock, args.drive.read_bytes(), pkg, args.out, layout)
    report = dict(
        camera_verified=False,
        resident=hex(resident.identity),
        sha256=digest(blob),
        layout=layout,
        loader=loaded,
        tests=tests,
    )
    (args.out / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (args.out / 'WL.PATCH').write_bytes(blob)
    print('verified', digest(blob))


if __name__ == '__main__':
    main()
