# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""In-camera Soft Focus (White Mist / Black Mist) before the stock JPEG encoder.

Port of Wonder Lantern Z5 soft_focus (B109-B110):
  - White Mist (style 1): blends luma with a resolution-independent blurred luma
    grid (k = 51 / 90 / 128 for Low / Mid / Strong).
  - Black Mist (style 2): extracts highlights above 176, blurs them, and applies
    Screen glow (k = 96 / 160 / 224 for Low / Mid / Strong).
  - Runs on Z30's verified pre-JPEG encode gateway (0x10096EE6) after skin
    softening and before Photo LUT, Film Grain, and Date Stamp.
  - Pixel work is the position-independent C payload modules/soft_focus
    (soft_focus_payload.py); allocates 192 KiB on demand from the image pool
    and frees it before returning.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ...host import soft_focus as host
from . import date_stamp, encode_timing, parallel, pipeline
from .soft_focus_payload import CODE, SHA256, SIZE

HOOK_BYTES = 192
GATE_BYTES = 256


def _hook(get, state_offset, code, par_for=0, pipe_stage=0, busy=0):
    """soft_hook(r0=args, r1=ctx, r2=lr): fast-path return when style == OFF.

    Call block {args, ctx, lr, state, par_for, pipe_stage}: par_for (parallel.py, 0 without it) lets the
    payload run both passes on both cores. busy (parallel.par_busy, 0 without it) shows the
    shared effects dialog over the work on a full-size image."""
    return (f'push {{r4-r7,lr}};sub sp,#28;mov r4,r0;mov r5,r1;mov r6,r2;'
            f'{n(get)}cmp r0,#0;beq out;'
            + c('r1', state_offset) + 'add r7,r0,r1;ldr r0,[r7];cmp r0,#0;beq out;'
            'str r4,[sp];str r5,[sp,#4];str r6,[sp,#8];str r7,[sp,#12];'
            + c('r0', par_for | 1 if par_for else 0) + 'str r0,[sp,#16];'
            + c('r0', pipe_stage | 1 if pipe_stage else 0) + 'str r0,[sp,#20];'
            + parallel.busy_open(busy) + 'mov r0,sp;'
            + c('r12', code | 1) + 'blx r12;'
            + parallel.busy_close(busy) +
            'out:add sp,#28;pop {r4-r7,pc};')


def gate_call(hook):
    """Gate fragment: r4 = capture context, r5 = lr of the encode call, [sp] = saved r0."""
    return f'ldr r0,[sp];mov r1,r4;mov r2,r5;{n(hook)}'


def _gate(hooks):
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq gate_hit;' for site in date_stamp.CALL_SITES)
    calls = ''.join(gate_call(h) for h in hooks)
    return (f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b gate_out;'
            f'gate_hit:{calls}'
            f'gate_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
            f'.balign 4;ldr.w pc,[pc,#0];.word {date_stamp.RESUME | 1};')


def add(plan, downstream=False):
    """Install soft focus hook; if downstream is False, also install the 0x10096EE6 gate."""
    if len(CODE) != SIZE:
        raise ValueError('soft focus payload is truncated')
    control = plan.features['soft_focus_control']
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    for site in date_stamp.CALL_SITES:
        if plan.image.read(site, 4) != date_stamp._thumb_bl(site, date_stamp.ENCODE_GATEWAY):
            raise ValueError(f'Unexpected stock encode call at {site:#x}')
    code = plan.alloc(CODE)
    hook = plan.alloc(bytes(HOOK_BYTES))
    plan.put(hook, assemble(_hook(get, control['state_offset'], code, parallel.ensure(plan), pipeline.ensure(plan),
                                  parallel.busy(plan)), hook, HOOK_BYTES))
    plan.jpeg_encode_hooks = list(getattr(plan, 'jpeg_encode_hooks', ())) + [encode_timing.wrap(plan, hook, 'soft focus')]

    report = dict(
        hook=hex(hook | 1),
        payload=hex(code | 1),
        payload_bytes=SIZE,
        payload_sha256=SHA256,
        styles=list(host.STYLES[1:]),
        levels=list(host.LEVELS),
        call_sites=[hex(site) for site in date_stamp.CALL_SITES],
        source='modules/soft_focus/soft_focus.c; algorithm from Wonder Lantern Z5 soft_focus (B109-B110)',
        native_parity='tools/verify_soft_focus.py',
        camera_verified=False,
    )
    from ..card.core_api import owns_gates
    if owns_gates(plan):
        report['gate'] = 'Core pre-JPEG bus (priority 20)'
    elif downstream:
        report['gate'] = 'shared with downstream pre-JPEG features (soft-focus before LUT/grain/stamp)'
    else:
        entry = plan.alloc(bytes(GATE_BYTES))
        plan.put(entry, assemble(_gate(pipeline.gate_hooks(plan, plan.jpeg_encode_hooks)), entry, GATE_BYTES))
        address, expected, _ = date_stamp.GATE
        plan.edit(address, jump(address, entry, len(expected)),
                  'Soft focus gate at the stock JPEG encode gateway', expected)
        report.update(gate=hex(address), gate_entry=hex(entry | 1), resume=hex(date_stamp.RESUME | 1))
    plan.features['soft_focus'] = report
    return report
