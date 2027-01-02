# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Link v97 with the normal full preset. No device access."""

import argparse
import json
import struct
import zipfile
from pathlib import Path

import boost_core
import build_dual
import dual_menu
import link_v89 as v
from compile_core import check, digest, read_kit
from link_v89 import ROOT, card
from z30_extensions.features.photo.burst import Burst
from z30_extensions.assembly import assemble, constant as c
from z30_extensions.build import build
from z30_extensions.features.gyro.native import emit, pack


IRQ_COUNTERS = (0x12B88, 0x12C50, 0x12D4A, 0x12E2C, 0x12EEE, 0x12FE6)


def retry_counters(plan):
    # v89 put the TG and G0 counters in a shared exclusive reservation
    # granule. A failed STREX never publishes a slot. Retry with a fresh
    # LDREX, then fail closed if all three attempts lose the reservation.
    # MOVW already clears the upper halfword. Reuse two redundant MOVTs.
    for i, offset in enumerate(IRQ_COUNTERS):
        counter = '04' if i < 4 else '08'
        check(
            plan.tail[offset : offset + 28]
            == bytes.fromhex('4df6' + counter + '11c0f20001014451e8006f771c41e80072002a23d153ec0e2f'),
            'Unexpected IRQ counter',
        )
        check(
            plan.tail[offset + 96 : offset + 112] == bytes.fromhex('bff32f8f4df61011c0f2000101224250'),
            'Unexpected contention guard',
        )
        a = plan.tail_base + offset
        plan.put(a + 4, assemble('movs r3,#3;nop;', a + 4, 4))
        plan.put(
            a + 96, assemble(f'subs r3,#1;bne #{a + 10};clrex;movw r1,#0xd910;movs r2,#1;str r2,[r0,r1];', a + 96, 16)
        )


def array(core, key, count):
    data, syms = core
    return struct.unpack_from(f'<{count}I', data, syms[key])


class Extension(Burst):
    def __init__(self, src, cores):
        self.src, self.cores = src, cores
        self.edits = src.edits[3:-5]
        self.size = array(cores['C20'], 'observer_state_bytes', 1)[0]
        self.lab = array(cores['C20'], 'lab_layout', 48)
        self.abi = array(cores['C20'], 'observer_sustain_layout', 14)

    def validate(self, name, code, syms):
        core = code, syms
        check(self.size == 153888 and array(core, 'observer_state_bytes', 1)[0] == self.size, 'v97 state')
        check(
            array(core, 'lab_layout', 48) == self.lab and array(core, 'observer_sustain_layout', 14) == self.abi,
            'Incompatible C20/C30 worker layouts',
        )
        check(
            self.abi[:7] == (460, 492, 496, 504, 520, 108256, 108336)
            and self.lab[10] == 108428
            and self.lab[27:29] == (104744, 104896),
            'Unexpected IRQ ABI',
        )
        check(
            array(core, 'observer_exp_b8_off', 1) == (108240,) and array(core, 'observer_tg_lines_off', 1) == (110452,),
            'Unexpected TG ABI',
        )
        check(pack(boost_core.PROFILES[name][2]) in code, 'Wrong build')

    def reserve(self, plan):
        build_dual.generate(plan, self.src, self.cores, extension=self)
        plan.burst_active = plan.tail_base + v.ACTIVE

    def bind(self, plan, ctl, state, starts, functions):
        base = plan.tail_base
        retry_counters(plan)
        self.ctl, self.fn = ctl, functions['C30']
        self.page = dual_menu.selector(ctl, self.fn, {k: p[1] for k, p in boost_core.PROFILES.items()})
        self.layout = dict(
            control=ctl - base,
            state=state - base,
            size=self.size,
            lab=self.lab,
            irq=IRQ_COUNTERS,
            offsets={k: a - base for k, a in starts.items()},
        )
        # Four Y/C slots moved tg_target_lines. The earlier exp_b8 and
        # all IRQ registers still live at their v89 offsets.
        check(v.immediate(plan.tail, 0x13326, 0xF240) == (110444 & 65535), 'TG lookup')
        v.put_immediate(plan.tail, 0x13326, 110452 & 65535)
        # A fifth task needs its own entry, event handler and two table slots.
        # Create a new table instead of writing over the live action bridge.
        extra = []
        for label in ('jpg2_entry', 'jpg2_worker'):
            slow, fast = [functions[k][label] for k in ('C20', 'C30')]
            wrapper = emit(
                plan,
                f"""
                mov r1,r0;{c('r0', ctl)}ldr r2,[r0];ldr r0,[r0,#8];cmp r2,#1;beq slow;
                {c('r12', fast | 1)}bx r12;slow:{c('r12', slow | 1)}bx r12;""",
                64,
            )
            extra.append(wrapper | 1)
        table = plan.alloc(plan.tail[0x10164:0x1018C] + pack(*extra))
        plan.put(base + 0x1018E, assemble(c('r3', table), base + 0x1018E, 8))
        self.layout['tasks'] = table - base
        plan.on_load(base + 0x101A4)


def link(stock, resident, kit, folder):
    src = card.parse(kit['bin/WL.PATCH'])
    check(src.resident_id == resident.identity == v.RESIDENT and len(src.edits) == 59, 'Wrong loader')
    cores = {name: v.read_core(folder / name) for name in boost_core.PROFILES}
    plans = []
    for base in (card.LINK_BASE, *card.CHECK_BASES):
        print('link full', hex(base), flush=True)
        plan, report = build(
            stock,
            'full',
            tail_base=base,
            card=True,
            resident=resident.symbols,
            resident_id=resident.identity,
            menu_tab=True,
            build_tag='Full C20 C30',
            burst=Extension(src, cores),
        )
        plans.append(plan)
    pkg, _ = card.link_plans(*plans, resident, name='full + burst')
    layout = plans[0].features['high_speed_burst']
    layout['image_table'] = int(plans[0].features['images']['table'], 16) - pkg.link_base
    return pkg, layout, report['enabled_features']


def bundle(folder, blob, limits):
    modes = '-'.join(f'{name}-{limits[name]}' for name in dual_menu.MODES)
    output = folder / f'Z30-Full-{modes}-Menu.zip'
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Z30/WL.PATCH', blob)
        archive.write(folder / 'Z30BOOST-LICENSE.txt', 'Z30BOOST-LICENSE.txt')
        archive.write(Path(__file__).with_name('full.md'), 'README.md')
        for name in ('NOTICE', 'LICENSE', 'THIRD_PARTY_NOTICES.md'):
            archive.write(ROOT / name, name)
        for notice in sorted((ROOT / 'licenses').glob('*.txt')):
            archive.write(notice, notice.relative_to(ROOT))
    with zipfile.ZipFile(output) as archive:
        check(archive.testzip() is None and archive.read('Z30/WL.PATCH') == blob, 'Invalid full archive')
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('zip', 'resident', 'drive', 'repo', 'out'):
        parser.add_argument('--' + arg, type=Path, required=True)
    parser.add_argument('--eg', type=Path, default=ROOT / 'build/expeed6/eg.bin')
    parser.add_argument('--reuse', action='store_true', help='Use existing compiled C cores')
    args = parser.parse_args()
    kit = read_kit(args.zip)
    if not args.reuse:
        boost_core.prepare(args.repo, args.out)
    else:
        check(
            (args.out / 'Z30BOOST-LICENSE.txt').read_text(encoding='utf-8') == boost_core.source(args.repo, 'LICENSE'),
            'Missing or incorrect Z30BOOST notice',
        )
    stock = args.eg.read_bytes()
    resident = card.load_resident(args.resident / card.RESIDENT_NAME, args.resident / card.REPORT_NAME)
    pkg, layout, features = link(stock, resident, kit, args.out)
    blob = card.pack(pkg)
    pkg = card.parse(blob)
    restored = card._restore_check(stock, resident, pkg, [], True)
    print('restore', restored, flush=True)
    from verify_full import verify

    tests = verify(stock, args.drive.read_bytes(), resident, pkg, args.out, layout)
    report = dict(
        camera_verified=False,
        upstream=boost_core.REV,
        resident=hex(resident.identity),
        features=features,
        sha256=digest(blob),
        layout=layout,
        tests=tests,
        restore=restored,
    )
    (args.out / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (args.out / 'Z30').mkdir(exist_ok=True)
    (args.out / 'Z30' / 'WL.PATCH').write_bytes(blob)
    (args.out / 'WL.PATCH').write_bytes(blob)
    print('verified', digest(blob))
    print('bundle', bundle(args.out, blob, layout['ui']['limits']))


if __name__ == '__main__':
    main()
