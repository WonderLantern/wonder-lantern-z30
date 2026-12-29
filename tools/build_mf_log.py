# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build MF07, a standalone manual focus guide for the WL 2.5 resident."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions import card
from z30_extensions.assembly import assemble, constant as c, invoke as n, jump
from z30_extensions.container import extract_eg
from z30_extensions.features.card import ready_banner
from z30_extensions.features.photo.level import WORKER, WORKER_SLOTS
from z30_extensions.features.research import ptp_read as usb
from build_cmos_window_card import resident_ptp_hook
import mf_overlay
from mf_log import OPCODE, CAP, MAGIC


def compile_code():
    script = (
        (ROOT / 'modules/af_shadow_log/module.ld').read_text('utf8').replace('ENTRY(af_shadow_log)', 'ENTRY(mf_log)')
    )
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        code = []
        for base in (0, 65536):
            (folder / 'link.ld').write_text(script.replace('. = 0;', f'. = {base};'), encoding='ascii')
            flags = '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding -fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections -nostdlib -nostartfiles -static -Wl,-T,link.ld'.split()
            subprocess.run(
                ['arm-none-eabi-gcc', *flags, '-o', 'log.elf', ROOT / 'modules/mf_log/mf_log.c', '-lgcc'],
                cwd=folder,
                check=True,
            )
            subprocess.run(
                ['arm-none-eabi-objcopy', '-O', 'binary', '-j', '.text', 'log.elf', 'log.bin'], cwd=folder, check=True
            )
            code.append((folder / 'log.bin').read_bytes())
        if not code[0] or code[0] != code[1]:
            raise ValueError('Logger needs position independent code')
        symbols = subprocess.check_output(['arm-none-eabi-nm', 'log.elf'], cwd=folder, text=True)
        offset = next(int(line.split()[0], 16) for line in symbols.splitlines() if line.endswith(' guide')) - 65536
        native = (
            next(int(line.split()[0], 16) for line in symbols.splitlines() if line.endswith(' native_guide')) - 65536
        )
        grid = (
            next(int(line.split()[0], 16) for line in symbols.splitlines() if line.endswith(' snapshot_grid')) - 65536
        )
        return code[0], offset, native, grid


def install(plan, code, fallback):
    state = plan.alloc(bytes(1252))
    code, offset, native, grid = code
    payload = plan.alloc(code)
    f = {
        k: plan.alloc(bytes(size))
        for k, size in dict(
            init=64,
            tick=256,
            completed=192,
            stage=224,
            decision=512,
            lookup=64,
            read=320,
            idle=8,
            window=96,
            colour=288,
        ).items()
    }
    record = plan.alloc(struct.pack('<7I', OPCODE, 1, 0, 0, f['read'] | 1, f['idle'] | 1, f['idle'] | 1))

    def put(k, asm, size):
        plan.put(f[k], assemble(asm, f[k], size))

    put(
        'init',
        f"""push {{r4,lr}}; {c('r0', state)}movs r1,#1;{n(payload)}
        movs r0,#1;pop {{r4,pc}};""",
        64,
    )
    plan.on_load(f['init'])
    # Observe the photo builder without modifying the dimensions or its arguments.
    put(
        'window',
        f"""
        push.w {{r4-r11,lr}};mov r4,r0;
        {c('r12', 0xC21A23C0)}cmp r0,r12;bne original;
        {c('r12', state)}ldr r5,[r12,#1236];adds r5,#1;str r5,[r12,#1236];
        original:{c('r0', 0xC1885208)}sub sp,#0x64;
        {c('r12', 0x101AC459)}bx r12;
    """,
        96,
    )
    plan.edit(
        0x101AC44E, jump(0x101AC44E, f['window'], 10), 'MF07 observe window', bytes.fromhex('2de9f04f0446914899b0')
    )
    # Final style byte only. Pass original colour to the stock tail call.
    put(
        'colour',
        f"""
        mov r4,r0;ldrb r0,[r4,#10];
        {c('r5', state)}ldr r1,[r5,#1240];adds r1,#1;str r1,[r5,#1240];
        {c('r1', 0xC181A27C)}ldrb r2,[r1,#9];ldrb r3,[r1,#2];
        orr r6,r0,r2,lsl #8;orr r6,r6,r3,lsl #16;str r6,[r5,#1248];
        cmp r3,#7;bhi done;cmp r2,#26;blo done;cmp r2,#27;bhi done;
        ldr r2,[r1,#0x54];cmp r2,#0;bne done;
        ldrb r2,[r4,#11];cmp r2,#1;bne done;
        cmp r0,#1;beq normal;cmp r0,#4;bne done;
        normal:ldrb r1,[r5,#52];cmp r1,#3;bne done;dmb ish;
        {c('r1', 0xC237C7F9)}ldrb r1,[r1];cmp r1,#0;bne done;
        {c('r1', 0xC2502438)}ldrh r1,[r1];cmp r1,#0;bne done;
        {c('r1', 0xC18292AC)}ldrb r1,[r1];cmp r1,#0;bne done;
        {c('r1', 0xC181F6FC)}ldrb r1,[r1];subs r1,#1;cmp r1,#1;bhi done;
        {c('r1', 0xC18EB098)}ldr r1,[r1];ldr r2,[r5,#8];subs r2,r1,r2;cmp r2,#120;bhi done;
        ldr r2,[r5,#40];subs r2,r1,r2;cmp r2,#90;bhi done;
        ldr r1,[r5,#208];{c('r2', 0xC21A243E)}ldrh r3,[r2];ldrh r2,[r2,#2];
        orr r3,r3,r2,lsl #16;cmp r1,r3;bne done;
        movs r1,#2;strb r1,[r4,#10];ldr r1,[r5,#1244];adds r1,#1;str r1,[r5,#1244];
        done:pop.w {{r4-r12,lr}};{c('r3', 0x1039D517)}bx r3;
    """,
        288,
    )
    plan.edit(
        0x1039CB18,
        jump(0x1039CB18, f['colour'], 10),
        'MF07 stock MF point colour',
        bytes.fromhex('807abde8f05f00f0fabc'),
    )
    # The two-argument stock finalizer returns in r0. Only observe its completed M record.
    # Publish to private RAM even if D did not change. No additional camera calls.
    site = 0x101ACB28
    original = bytes.fromhex('2de9f04f93b0b1f860804a6e')
    put(
        'completed',
        f"""push {{r4,lr}}; mov r4,r1; bl stock;
        {c('r1', 0xC21A23C0)}cmp r4,r1;bne done;cmp r0,#0;bne done;
        {c('r1', state)}ldr r2,[r1,#36];adds r2,#1;str r2,[r1,#36];dmb ish;
        {c('r3', 0xC18EB098)}ldr r3,[r3];str r3,[r1,#40];
        ldr r3,[r4,#84];str r3,[r1,#44];ldr r3,[r4];str r3,[r1,#48];
        {c('r3', 0xC2192638)}ldr r3,[r3];str r3,[r1,#92];
        mov r4,r1;mov r0,r1;{n(payload + grid)}mov r1,r4;movs r0,#0;ldr r2,[r1,#36];
        dmb ish;adds r2,#1;str r2,[r1,#36];
        done:pop {{r4,pc}};
        stock:push.w {{r4-r11,lr}};sub sp,#0x4c;ldrh.w r8,[r1,#0x60];ldr r2,[r1,#0x64];
        {c('r12', (site + 12) | 1)}bx r12;""",
        192,
    )
    plan.edit(site, jump(site, f['completed'], 12), 'MF07 timestamp after stock measurement', original)
    # Single stock AF worker. Only publish the photo C/W/O invocation.
    # The inner decision is nested inside this odd/even publication interval.
    ctx, measurement = 0xC2192380, 0xC21A23C0
    put(
        'stage',
        f"""
        {c('r12', ctx)}cmp r0,r12;bne original;
        {c('r12', ctx + 0x129C)}cmp r1,r12;bne original;
        {c('r12', measurement + 0x184)}cmp r2,r12;bne original;
        push {{r4,lr}};{c('r4', state)}
        ldr r3,[r4,#96];adds r3,#1;str r3,[r4,#96];dmb ish;
        ldr r3,[r4,#36];str r3,[r4,#100];ldr r3,[r0,#0x2b8];str r3,[r4,#104];
        movs r3,#0;str r3,[r4,#124];
        bl original;
        str r0,[r4,#108];{c('r1', 0xC18EB098)}ldr r1,[r1];str r1,[r4,#112];
        cmp r0,#0;bne publish;
        {c('r1', measurement + 0x1B4)}ldrd r2,r3,[r1];strd r2,r3,[r4,#116];
        publish:dmb ish;ldr r1,[r4,#96];adds r1,#1;str r1,[r4,#96];
        pop {{r4,pc}};
        original:push.w {{r4-r10,lr}};sub sp,#0x160;mov r5,r2;mov r7,r1;
        {c('r12', 0x101B0E3D)}bx r12;
    """,
        224,
    )
    plan.edit(
        0x101B0E32, jump(0x101B0E32, f['stage'], 10), 'MF07 observe stage 12', bytes.fromhex('2de9f047d8b015460f46')
    )
    put(
        'decision',
        f"""
        {c('r12', state)}ldr r3,[r12,#96];tst r3,#1;beq original;
        ldr r2,[r0];{c('r3', ctx)}cmp r2,r3;bne original;
        ldr r2,[r0,#4];{c('r3', measurement)}cmp r2,r3;bne original;
        push {{r4-r6,lr}};mov r4,r12;mov r5,r1;
        ldr r2,[r0,#0x18];ldr r3,[r2];str r3,[r4,#128];
        ldr r3,[r2,#0x28];str r3,[r4,#132];
        ldrd r2,r3,[r0,#8];strd r2,r3,[r4,#136];
        ldr r2,[r0,#16];str r2,[r4,#144];
        {c('r2', 0xC1885910)}ldr r3,[r2];str r3,[r4,#148];
        {c('r2', measurement - 4)}ldr r3,[r2];str r3,[r4,#152];
        movs r6,#1;
        ldr r2,[r4,#136];cmp r2,#0;bne unchanged;
        ldr r2,[r4,#140];cmp r2,#1;bne unchanged;
        ldr r2,[r4,#132];cmp r2,#1;bhi unchanged;
        ldr r2,[r4,#128];ldr r3,[r4,#148];cmp r2,r3;bne unchanged;
        movw r3,#9400;add r2,r3;movw r3,#18800;cmp r2,r3;bhi unchanged;
        {c('r2', 0xC237C7F9)}ldrb r2,[r2];cmp r2,#0;bne unchanged;
        {c('r2', 0xC2502438)}ldrh r2,[r2];cmp r2,#0;bne unchanged;
        {c('r2', 0xC18292AC)}ldrb r2,[r2];cmp r2,#0;bne unchanged;
        {c('r2', ctx)}ldr r3,[r2,#12];cmp r3,#0;bne unchanged;
        ldr r3,[r2,#0x38];cmp r3,#0;bne unchanged;
        {c('r2', ctx + 0x124C)}ldr r3,[r2];cmp r3,#0;beq unchanged;
        ldr r3,[r3,#0x218];cmp r3,#16;bne unchanged;
        {c('r2', measurement)}ldr r3,[r2,#4];ldr r2,[r4,#128];cmp r3,r2;bne unchanged;
        sub sp,#48;movs r2,#0;
        copy_arg:ldr r3,[r0,r2];str r3,[sp,r2];adds r2,#4;cmp r2,#48;blo copy_arg;
        movw r3,#9400;str r3,[sp,#8];mov r0,sp;movs r6,#2;
        bl original;add sp,#48;b captured;
        unchanged:bl original;
        captured:str r6,[r4,#124];str r0,[r4,#156];cmp r0,#0;bne done;
        ldr r2,[r5];str r2,[r4,#160];ldr r2,[r5,#8];str r2,[r4,#164];
        ldr r2,[r5,#12];str r2,[r4,#168];
        {c('r2', 0xC1885918)}ldr r2,[r2];ldr r3,[r2,#0x318];str r3,[r4,#172];
        ldrd r2,r3,[r2,#0x218];strd r2,r3,[r4,#176];
        {c('r2', measurement)}ldr r3,[r2,#4];str r3,[r4,#184];ldr r3,[r2,#8];str r3,[r4,#188];
        done:pop {{r4-r6,pc}};
        original:push.w {{r1-r11,lr}};mov r5,r1;mov r4,r0;
        {c('r12', 0x101B14E9)}bx r12;
    """,
        512,
    )
    plan.edit(
        0x101B14E0,
        jump(0x101B14E0, f['decision'], 8),
        'MF07 limited MF tolerance trial',
        bytes.fromhex('2de9fe4f0d460446'),
    )
    put(
        'tick',
        f"""push {{r0-r3,r12,lr}}; {c('r0', state)}movs r1,#0;{n(payload)}
        {mf_overlay.refresh(state)}
        pop {{r0-r3,r12,lr}};ldr.w pc,={WORKER};""",
        256,
    )
    for slot in WORKER_SLOTS:
        plan.edit(slot, struct.pack('<I', f['tick'] | 1), 'MF07 display sample', struct.pack('<I', WORKER))
    put(
        'lookup',
        f"""movw r1,#{OPCODE};cmp r0,r1;bne other;{c('r0', record)}bx lr;
        other:{c('r12', fallback | 1)}bx r12;""",
        64,
    )
    put('idle', 'movs r0,#0;bx lr;', 8)
    # Only a 32-byte public header or complete, already published ring slots.
    put(
        'read',
        f"""push {{r4-r8,lr}};sub sp,#8;mov r4,r1;
        ldr r0,[r4];cmp r0,#20;blo bad;
        ldr r5,[r4,#12];ldr r6,[r4,#16];{c('r8', state)}
        cmp r6,#0;bne rows;cmp r5,#0;bne bad;mov r5,r8;movs r6,#32;b copy;
        rows:cmp r6,#32;bhi bad;adds r1,r5,r6;bcs bad;cmp r1,#{CAP};bhi bad;
        ldr r0,[r8];{c('r2', MAGIC)}cmp r0,r2;bne bad;
        ldr r0,[r8,#4];cmp r1,r0;bhi bad;dmb ish;
        ldr r0,[r8,#32];cmp r0,#0;beq bad;add.w r5,r0,r5,lsl #10;lsls r6,r6,#10;
        copy:{n(usb.DATA_CAPACITY)}cmp r6,r0;bhi bad;
        {n(usb.DATA_BUFFER)}mov r7,r0;mov r1,r5;mov r2,r6;{n(usb.MEMCPY, thumb=False)}
        mov r0,r7;mov r1,r6;{n(usb.CACHE_CLEAN)}
        mov r0,r4;mov r1,r7;mov r2,r6;mov r3,#-1;{n(usb.SEND_DATA)}
        movw r1,#{usb.OK};cmp r0,#0;bne respond;movw r1,#{usb.INCOMPLETE};b respond;
        bad:movw r1,#{usb.INVALID_PARAMETER};
        respond:movs r0,#0;str r0,[sp];mov r2,r0;mov r3,r0;mov r0,r4;{n(usb.RESPOND)}
        movs r0,#0;add sp,#8;pop {{r4-r8,pc}};""",
        320,
    )
    plan.edit(
        usb.LOOKUP, jump(usb.LOOKUP, f['lookup'], len(usb.LOOKUP_PROLOGUE)), 'MF07 USB log only', usb.LOOKUP_PROLOGUE
    )
    f.update(draw=mf_overlay.install(plan, state), guide=payload + offset, native=payload + native)
    plan.features['mf07'] = {
        k: v - plan.tail_base for k, v in dict(**f, state=state, payload=payload, record=record).items()
    }
    ready_banner.add(plan, 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=ROOT / 'Z_30_0120.bin')
    ap.add_argument('--resident-dir', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    a = ap.parse_args()
    resident = card.load_resident(a.resident_dir / card.RESIDENT_NAME, a.resident_dir / card.REPORT_NAME)
    code = compile_code()
    stock = extract_eg(a.source.read_bytes())
    fallback = resident_ptp_hook(resident)
    patch, info = card.link_standalone(stock, resident, lambda p: install(p, code, fallback), name='mf07', init_count=2)
    blob = card.pack(patch)
    if card.pack(card.parse(blob)) != blob:
        raise ValueError('Patch roundtrip failed')
    a.output.mkdir(parents=True, exist_ok=False)
    (a.output / 'Z30').mkdir()
    for path in (card.PATCH_PATH, card.PAT_PATH):
        (a.output / path).write_bytes(blob)
    report = dict(
        resident=hex(resident.identity),
        version=resident.capabilities['loader_version'],
        crc32=hex(zlib.crc32(blob)),
        size=len(blob),
        edits=[hex(e.address) for e in patch.edits],
        offsets=info['mf07'],
        fallback=fallback,
    )
    (a.output / 'mf07.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(report)


if __name__ == '__main__':
    main()
