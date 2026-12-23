# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""In-camera Portrait Skin Softening (F5) before the stock JPEG encoder.

Port of Wonder Lantern Z5 skin_softening (B84 / F5):
  - Reads detected human face boxes from Z30's AF subject table 0xC259EF18
    (with a lightweight detection-hook latch at 0x101944B0 as fallback if the
    table clears during shutter release).
  - Applies 4x4 block-mean multi-pass edge-preserving smoothing + feathered
    ellipse + pixel gradient gate on the luma plane of each face region.
  - Runs FIRST on Z30's pre-JPEG encode gateway (0x10096EE6), before Soft
    Focus, Photo LUT, Film Grain, and Date Stamp.
  - Allocates two 20 KiB core scratches plus a copy of the face region (at most
    about 0.6 MB) on demand from the image pool and frees them before returning; with
    less memory it falls back to one scratch and one core.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ...host import skin_soften as host
from . import date_stamp, encode_timing, parallel, pipeline
from .skin_soften_payload import CODE, SHA256, SIZE

HOOK_BYTES = 192
GATE_BYTES = 256
LATCH_BYTES = 256
DETECT_CAVE_BYTES = 64

# Stock detection result writer (shared with 3d-tracking when both are enabled;
# with the Core API, a client of the v7 shared hook there).
DETECT_SITE = 0x101944B0
DETECT_RETURN = 0x101944B8
DETECT_STOCK = bytes.fromhex('70b5 0d46 1446 f022')
LATCH_PRIORITY = 10    # Core shared hook client, before 3D tracking (20)

AF_SUBJECTS = 0xC259EF18
MS_CLOCK = 0xC18EB098

# Byte offsets into skin_soften state block (must match modules/skin_soften/skin_soften.c)
ST_LATCH_MS = 12 * 4
ST_LATCH_GRID = 13 * 4
ST_LATCH_CNT = 14 * 4
ST_LATCH_BOX = 15 * 4


def _hook(get, state_offset, code, par_for=0, busy=0):
    """skin_hook(r0=args, r1=ctx, r2=lr): fast-path return when level == OFF. busy
    (parallel.par_busy, 0 without it) shows the shared effects dialog over a full-size image.
    par_for (0 without it) lets the payload run each face on both cores."""
    return (f'push {{r4-r7,lr}};sub sp,#20;mov r4,r0;mov r5,r1;mov r6,r2;'
            f'{n(get)}cmp r0,#0;beq out;'
            + c('r1', state_offset) + 'add r7,r0,r1;ldr r0,[r7];cmp r0,#0;beq out;'
            'str r4,[sp];str r5,[sp,#4];str r6,[sp,#8];str r7,[sp,#12];'
            + c('r0', par_for | 1 if par_for else 0) + 'str r0,[sp,#16];'
            + parallel.busy_open(busy) + 'mov r0,sp;'
            + c('r12', code | 1) + 'blx r12;'
            + parallel.busy_close(busy) +
            'out:add sp,#20;pop {r4-r7,pc};')


def _latch(get, state_offset):
    """skin_latch(): snapshot human face boxes from 0xC259EF18 into state when count > 0."""
    return (
        f'push {{r4-r11,lr}};'
        f'{n(get)}cmp r0,#0;beq done;'
        + c('r1', state_offset) + 'add r4,r0,r1;'
        'ldr r0,[r4];cmp r0,#0;beq done;'
        + c('r5', AF_SUBJECTS) +
        'ldr r6,[r5,#0x38];cmp r6,#0;beq done;cmp r6,#16;bhi done;'
        'ldrh r7,[r5,#0x0a];ldrh r8,[r5,#0x0c];'
        'cmp r7,#0;beq done;cmp r8,#0;beq done;'
        'cmp r7,#4096;bhi done;cmp r8,#4096;bhi done;'
        'movs r9,#0;movs r10,#0;'             # r9 = index i, r10 = human face count n
        'add r11,r4,#' + str(ST_LATCH_BOX) + ';'
        'loop:cmp r9,r6;bhs finish;cmp r10,#4;bhs finish;'
        'add r0,r5,#0x3c;add r0,r0,r9,lsl #6;'
        'ldrb r1,[r0,#4];cmp r1,#1;bne next;'
        'ldrsh r1,[r0,#6];ldrsh r2,[r0,#8];'
        'ldrsh r3,[r0,#10];ldrsh r12,[r0,#12];'
        'cmp r3,#0;ble next;cmp r12,#0;ble next;'
        'cmp r1,#0;blt next;cmp r2,#0;blt next;'
        'cmp r1,r7;bge next;cmp r2,r8;bge next;'
        'uxth r1,r1;uxth r2,r2;orr r1,r1,r2,lsl #16;'
        'uxth r3,r3;uxth r12,r12;orr r3,r3,r12,lsl #16;'
        'str r1,[r11,r10,lsl #3];add r2,r11,#4;str r3,[r2,r10,lsl #3];'
        'adds r10,#1;'
        'next:adds r9,#1;b loop;'
        'finish:cmp r10,#0;beq done;'
        'orr r0,r7,r8,lsl #16;str r0,[r4,#' + str(ST_LATCH_GRID) + '];'
        + c('r1', MS_CLOCK) + 'ldr r1,[r1];str r1,[r4,#' + str(ST_LATCH_MS) + '];'
        'dmb ish;str r10,[r4,#' + str(ST_LATCH_CNT) + '];'
        'done:pop {r4-r11,pc};'
    )


def _detect_cave(latch):
    """Standalone 0x101944B0 cave when 3d-tracking is not in the build."""
    return (
        f'push {{r0-r3,r12,lr}};{n(latch)}pop {{r0-r3,r12,lr}};'
        'push {r4,r5,r6,lr};mov r5,r1;mov r4,r2;movs r2,#0xF0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {DETECT_RETURN | 1};'
    )


def gate_call(hook):
    return f'ldr r0,[sp];mov r1,r4;mov r2,r5;{n(hook)}'


def _gate(hooks):
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq gate_hit;' for site in date_stamp.CALL_SITES)
    calls = ''.join(gate_call(h) for h in hooks)
    return (f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b gate_out;'
            f'gate_hit:{calls}'
            f'gate_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
            f'.balign 4;ldr.w pc,[pc,#0];.word {date_stamp.RESUME | 1};')


def add(plan, downstream=False, shared_detect=False):
    """Install skin softening hook and face latch."""
    if len(CODE) != SIZE:
        raise ValueError('skin soften payload is truncated')
    control = plan.features['skin_soften_control']
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    for site in date_stamp.CALL_SITES:
        if plan.image.read(site, 4) != date_stamp._thumb_bl(site, date_stamp.ENCODE_GATEWAY):
            raise ValueError(f'Unexpected stock encode call at {site:#x}')
    code = plan.alloc(CODE)
    hook = plan.alloc(bytes(HOOK_BYTES))
    plan.put(hook, assemble(_hook(get, control['state_offset'], code, parallel.ensure(plan),
                                  parallel.busy(plan)), hook, HOOK_BYTES))
    plan.jpeg_encode_hooks = list(getattr(plan, 'jpeg_encode_hooks', ())) + [encode_timing.wrap(plan, hook, 'skin soften')]

    latch = plan.alloc(bytes(LATCH_BYTES))
    plan.put(latch, assemble(_latch(get, control['state_offset']), latch, LATCH_BYTES))
    plan.skin_latch = latch

    from ..card.core_api import owns_gates, shared_hook
    detect_info = 'shared with 3d-tracking at 0x101944B0'
    if owns_gates(plan):
        # Core API v7: a before-client of the shared hook (3D tracking 20, mods).
        shared_hook(plan, DETECT_SITE, DETECT_STOCK, latch, LATCH_PRIORITY, 'skin softening latch')
        detect_info = f'Core shared hook at 0x101944B0 (before, priority {LATCH_PRIORITY})'
    elif not shared_detect:
        if plan.image.read(DETECT_SITE, len(DETECT_STOCK)) != DETECT_STOCK:
            raise ValueError('Unexpected stock bytes at detection result writer 0x101944B0')
        cave = plan.alloc(bytes(DETECT_CAVE_BYTES))
        plan.put(cave, assemble(_detect_cave(latch), cave, DETECT_CAVE_BYTES))
        plan.edit(DETECT_SITE, jump(DETECT_SITE, cave, len(DETECT_STOCK)),
                  'Skin softening: face-box latch at detection result writer', DETECT_STOCK)
        detect_info = hex(cave | 1)

    report = dict(
        hook=hex(hook | 1),
        latch=hex(latch | 1),
        detect_cave=detect_info,
        payload=hex(code | 1),
        payload_bytes=SIZE,
        payload_sha256=SHA256,
        levels=list(host.LEVELS),
        call_sites=[hex(site) for site in date_stamp.CALL_SITES],
        source='modules/skin_soften/skin_soften.c; algorithm from Wonder Lantern Z5 skin_softening (B84/F5)',
        native_parity='tools/verify_skin_soften.py',
        camera_verified=False,
    )
    if owns_gates(plan):
        report['gate'] = 'Core pre-JPEG bus (priority 10)'
    elif downstream:
        report['gate'] = 'shared with downstream pre-JPEG features (skin-soften first)'
    else:
        entry = plan.alloc(bytes(GATE_BYTES))
        plan.put(entry, assemble(_gate(pipeline.gate_hooks(plan, plan.jpeg_encode_hooks)), entry, GATE_BYTES))
        address, expected, _ = date_stamp.GATE
        plan.edit(address, jump(address, entry, len(expected)),
                  'Skin softening gate at the stock JPEG encode gateway', expected)
        report.update(gate=hex(address), gate_entry=hex(entry | 1), resume=hex(date_stamp.RESUME | 1))
    plan.features['skin_soften'] = report
    return report
