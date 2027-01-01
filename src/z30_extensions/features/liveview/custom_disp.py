# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Custom DISP runtime hooks (Z5-style per-DISP customization on Nikon Z30).

Preserves the stock 5-page DISP cycle (DISP 0..3 + DISP 4 Monitor Off).
When Custom DISP is OFF (enabled == 0) or on DISP 4, every hook passes through
100% stock behavior.

When Custom DISP is ON and actual_disp in 0..3, byte p = pages[actual_disp]:
  - Level sites (mode=3 in full_info_windows.py):
      translate actual_disp -> 3 if (p & 3) != 0 else 0
      (Stock vs Type A is selected per page via cdisp_level_get() in photo/level.py
      and photo/focus_lock.py.)
  - Info sites (mode=0 in full_info_windows.py):
      translate actual_disp -> 0 if (p & 8) != 0 (Detailed) else 1 (Simple)
  - Classifier sites (8 sites in full_info_windows.py with r{classifier} == 31):
      when histogram mask r4 != 0 (not suppressed by Portrait UI):
        if (p & 4) != 0: OR 0x333 into r4 (show histogram on translated 0 or 1)
        else:            clear bits 0xFFF in r4 (hide histogram)
  - Histogram sampling & widget gates (0x1044FF70, 0x1036E8B4):
      accept when cdisp_hist_for_disp(actual_disp) != 0.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from . import waveform_blob
from .dual import HISTOGRAM, HOOKS as HIST_HOOKS, VIDEO_STOCK_WINDOWS
from .full_info_windows import WINDOWS, PREFIXES

HIST_DRAW_SITE = 0x103245FE
HIST_DRAW_EXPECTED = bytes.fromhex('2de9ff5f' 'dff84890' '0646')
HIST_DRAW_CONTINUE = HIST_DRAW_SITE + len(HIST_DRAW_EXPECTED)
HIST_DRAW_SB = 0x1073F830


def portrait_graph_guard(plan):
    """Skip the stock hidden-widget clear while portrait owns the histogram (#161)."""
    control = plan.features.get('portrait_ui_control')
    if not control:
        return ''
    from ..portrait.layout import H_SAVED
    get = int(control['functions']['portrait_get'], 16)
    saved = control['histogram_offset'] + H_SAVED
    # The stock painter clears its landscape rectangle even when object+0x28 is zero.
    # In grip 2 that rectangle cuts through the near end of the rotated MF scale.
    return f'''{n(get)}cbz r0, stock_graph;
        {c('r1', saved)}ldr r0,[r0,r1];cbz r0, stock_graph;
        pop {{r0-r3,r12,lr}};movs r0,#1;bx lr;
        stock_graph:'''


def add_stock_graph_guard(plan):
    """Keep the same suppression rules in builds without the custom graph painter."""
    from .starlight import suppress_graph
    portrait = portrait_graph_guard(plan)
    star = suppress_graph(getattr(plan, 'star_active', None))
    size = 128 if portrait else 80
    entry = plan.alloc(bytes(size))
    plan.put(entry, assemble(f'''push {{r0-r3,r12,lr}};{portrait}{star}
        pop {{r0-r3,r12,lr}};push.w {{r0-r12,lr}};{c('sb',HIST_DRAW_SB)}
        mov r6,r0;ldr.w pc,={HIST_DRAW_CONTINUE | 1};''', entry, size))
    plan.edit(HIST_DRAW_SITE, jump(HIST_DRAW_SITE, entry, len(HIST_DRAW_EXPECTED)),
              'Live view: suppress stock histogram during portrait or starlight display', HIST_DRAW_EXPECTED)


def _restore_redraw(plan, get):
    """The UI may already have painted the stock DISP before CDS1 was restored."""
    from ..photo.photo_lut import AF_WORKING
    from ..portrait.layout import (
        DRAW_BUSY, FULL_PAGE_REDRAW, FULL_PAGE_REDRAW_EXPECTED, OVERLAY_BUSY, PHOTO_BACKEND, UI_SERVICE_PHASE,
    )
    from .custom_disp_ui import REPAINT, SNAPSHOT

    # Just after portrait's update hook and the stock update gate. r1 is the
    # view kind. Run only on the GUI task, never in the settings loader.
    site = 0x10310C18
    stock = bytes.fromhex('50f82100bde81040')
    if plan.image.read(FULL_PAGE_REDRAW, len(FULL_PAGE_REDRAW_EXPECTED)) != FULL_PAGE_REDRAW_EXPECTED:
        raise ValueError('Unexpected shooting UI redraw entry')
    idle = ''.join(f"{c('r2', a)}ldr r2,[r2];cmp r2,#0;bne done;" for a in (DRAW_BUSY, AF_WORKING, *OVERLAY_BUSY))
    hook = plan.alloc(bytes(192))
    plan.put(hook, assemble(f'''
        push {{r0-r3,r12,lr}};cmp r1,#0;bne done;
        {n(get)}cmp r0,#0;beq done;ldr r2,[r0,#{REPAINT}];cmp r2,#1;bne done;
        dmb ish;ldr r2,[r0];cmp r2,#1;bne done;
        {c('r2', UI_SERVICE_PHASE)}ldrb r2,[r2];subs r2,#1;cmp r2,#1;bhi done;
        {c('r2', PHOTO_BACKEND)}ldr r2,[r2];cmp r2,#1;bne done;
        {c('r2', SNAPSHOT)}ldrb r2,[r2,#0x44];cmp r2,#0;bne done;
        {idle}
        movs r2,#0;str r2,[r0,#{REPAINT}];movs r0,#0;{n(FULL_PAGE_REDRAW)}
        done:pop {{r0-r3,r12,lr}};ldr.w r0,[r0,r1,lsl #2];pop.w {{r4,lr}};ldr.w pc,={(site + len(stock)) | 1};
    ''', hook, 192))
    plan.edit(site, jump(site, hook, len(stock)), 'Custom DISP: repaint once after settings restore', stock)
    return hex(hook | 1)


def add(plan):
    cdisp_get = getattr(plan, 'cdisp_get', None)
    hist_for_disp = getattr(plan, 'cdisp_hist_for_disp', None)
    hist_on = getattr(plan, 'cdisp_hist_on', None)
    if not (cdisp_get and hist_for_disp and hist_on):
        raise ValueError('custom-disp runtime requires its menu page (the menu framework)')

    im = plan.image
    if im.words(0x1073F830 + 31 * 4, 1) != (HISTOGRAM,):
        raise ValueError('Unexpected histogram descriptor binding')
    if im.words(HISTOGRAM + 4, 9) != (0x444,) * 9:
        raise ValueError('Unexpected histogram visibility masks')
    for address, expected in VIDEO_STOCK_WINDOWS:
        if im.read(address, len(expected)) != expected:
            raise ValueError('Video shutter source differs from stock')

    # Three tiny shared helpers that preserve APSR and all non-return registers.
    # 1. map_info(r0 = actual_disp) -> r0 = 0 (Detail) or 1 (Simple) when enabled & disp<=3, else unchanged.
    map_info = plan.alloc(bytes(80))
    plan.put(map_info, assemble(f'''
        mrs r12, APSR;
        push {{r1-r4, r12, lr}};
        mov r4, r0;
        {n(cdisp_get)}
        cbz r0, keep;
        ldr r1, [r0]; cmp r1, #1; bne keep;
        cmp r4, #3; bhi keep;
        add r1, r0, #4; ldrb r1, [r1, r4];
        tst r1, #8; ite ne; movne r0, #0; moveq r0, #1;
        b out;
      keep:
        mov r0, r4;
      out:
        pop {{r1-r4, r12, lr}};
        msr APSR_nzcvq, r12;
        bx lr;
    ''', map_info, 80))

    # 2. map_level(r0 = actual_disp) -> r0 = 3 (Level ON) or 0 (Level OFF) when enabled & disp<=3, else unchanged.
    map_level = plan.alloc(bytes(80))
    plan.put(map_level, assemble(f'''
        mrs r12, APSR;
        push {{r1-r4, r12, lr}};
        mov r4, r0;
        {n(cdisp_get)}
        cbz r0, keep;
        ldr r1, [r0]; cmp r1, #1; bne keep;
        cmp r4, #3; bhi keep;
        add r1, r0, #4; ldrb r1, [r1, r4];
        tst r1, #3; ite ne; movne r0, #3; moveq r0, #0;
        b out;
      keep:
        mov r0, r4;
      out:
        pop {{r1-r4, r12, lr}};
        msr APSR_nzcvq, r12;
        bx lr;
    ''', map_level, 80))

    # 3. map_class(r0 = actual_disp, r1 = group_id, r2 = r4_mask)
    #    -> r0 = mapped_disp (0/1), r1 = updated_r4_mask (preserves APSR & r2-r11).
    map_class = plan.alloc(bytes(128))
    plan.put(map_class, assemble(f'''
        mrs r12, APSR;
        push {{r2-r6, r12, lr}};
        mov r4, r0; mov r5, r1; mov r6, r2;
        {n(cdisp_get)}
        cbz r0, keep;
        ldr r1, [r0]; cmp r1, #1; bne keep;
        cmp r4, #3; bhi keep;
        add r1, r0, #4; ldrb r2, [r1, r4];
        tst r2, #8; ite ne; movne r0, #0; moveq r0, #1;
        mov r1, r6;
        cmp r5, #31; bne out;
        cbz r1, out;
        tst r2, #4; beq hide_hist;
        movw r3, #0x333; orr r1, r1, r3; b out;
      hide_hist:
        movw r3, #0xFFF; bic r1, r1, r3; b out;
      keep:
        mov r0, r4; mov r1, r6;
      out:
        pop {{r2-r6, r12, lr}};
        msr APSR_nzcvq, r12;
        bx lr;
    ''', map_class, 128))

    # Hook histogram sampling gate (0x1044FF70) and widget gate (0x1036E8B4).
    gate_hooks = []
    for site, expected, prologue, yes, no in HIST_HOOKS:
        if site % 4 or im.read(site, len(expected)) != expected:
            raise ValueError(f'Unexpected histogram gate at {site:#x}')
        entry = plan.address
        if prologue:
            src = f'''
                push {{r4, lr}};
                movs r4, #0;
                {n(hist_on)}
                cmp r0, #0; bne accepted;
                ldr.w pc, ={no | 1};
              accepted:
                ldr.w pc, ={yes | 1};
            '''
        else:
            src = f'''
                ldrb.w r0, [r0, #0x196];
                push {{r1-r3, r12, lr}};
                {n(hist_for_disp)}
                cmp r0, #0;
                pop {{r1-r3, r12, lr}};
                bne accepted;
                ldr.w pc, ={no | 1};
              accepted:
                ldr.w pc, ={yes | 1};
            '''
        code = assemble(src, entry, 64)
        plan.alloc(code + bytes((-len(code)) % 4))
        plan.edit(site, jump(site, entry, len(expected)), 'Custom DISP: histogram gate', expected)
        gate_hooks.append(dict(site=hex(site), entry=hex(entry | 1), size=len(code),
                               resume_accept=hex(yes), resume_reject=hex(no)))

    # Hook all 39 presentation DISP readers from full_info_windows.py.
    disp_hooks = []
    for site, expected_hex, dest, mode, classifier, replay in WINDOWS:
        expected = bytes.fromhex(expected_hex)
        if im.read(site, len(expected)) != expected:
            raise ValueError(f'Unexpected Custom DISP window at {site:#x}')
        load_offset, prefix = PREFIXES.get(site, (0, ''))
        load_bytes = '.byte ' + ', '.join(str(x) for x in expected[load_offset:load_offset + 4]) + ';'

        if classifier is not None:
            if dest != 'r0':
                raise ValueError(f'Unexpected classifier dest register {dest} at {site:#x}')
            translate = f'''
                push {{r1, r2, r3, r12, lr}};
                mov r1, r{classifier};
                mov r2, r4;
                {n(map_class)}
                mov r4, r1;
                pop {{r1, r2, r3, r12, lr}};
            '''
        else:
            helper = map_level if mode == 3 else map_info
            if dest == 'r0':
                translate = f'''
                    push {{r1, r2, r3, r12, lr}};
                    {n(helper)}
                    pop {{r1, r2, r3, r12, lr}};
                '''
            elif dest == 'r1':
                translate = f'''
                    push {{r0, r2, r3, r12, lr}};
                    mov r0, r1;
                    {n(helper)}
                    mov r1, r0;
                    pop {{r0, r2, r3, r12, lr}};
                '''
            elif dest == 'r6':
                translate = f'''
                    push {{r0, r1, r2, r3, r12, lr}};
                    mov r0, r6;
                    {n(helper)}
                    mov r6, r0;
                    pop {{r0, r1, r2, r3, r12, lr}};
                '''
            else:
                raise ValueError(f'Unsupported dest register {dest} at {site:#x}')

        entry = plan.address
        source = f'''
            {prefix};
            {load_bytes}
            {translate}
            {replay};
            ldr.w pc, ={site + len(expected) | 1};
        '''
        code = assemble(source, entry, 160)
        plan.alloc(code + bytes((-len(code)) % 4))
        plan.edit(site, jump(site, entry, len(expected)), 'Custom DISP: display reader', expected)
        disp_hooks.append(dict(site=hex(site), entry=hex(entry | 1), size=len(code),
                               dest=dest, mode=mode, classifier=classifier))

    # Exposure graph painter hook at 0x103245FE (Stock / Luma Wave / RGB Parade / RGB Hist).
    graph_mode = getattr(plan, 'cdisp_graph_mode', None)
    graph_info = None
    if graph_mode:
        if im.read(HIST_DRAW_SITE, len(HIST_DRAW_EXPECTED)) != HIST_DRAW_EXPECTED:
            raise ValueError('Unexpected native histogram draw prologue at 0x103245FE')
        plan.alloc(bytes((-plan.address) % 8))
        wf_payload = plan.alloc(waveform_blob.PAYLOAD)
        plan.wf_payload = wf_payload
        from .starlight import suppress_graph
        guard = suppress_graph(getattr(plan, 'star_active', None))
        portrait_guard = portrait_graph_guard(plan)
        hook_size = (112 if guard else 80) + (48 if portrait_guard else 0)
        wf_hook = plan.alloc(bytes(hook_size))
        plan.put(wf_hook, assemble(f'''
            push {{r0-r3, r12, lr}};
            {portrait_guard}
            {guard}
            {n(graph_mode)}
            cmp r0, #0;
            beq fallback;
            mov r1, r0;
            ldr r0, [sp];
            movs r2, #0;
            movs r3, #0;
            {c('r12', wf_payload | 1)}
            blx r12;
            cmp r0, #0;
            beq fallback;
            pop {{r0-r3, r12, lr}};
            movs r0, #1;
            bx lr;
          fallback:
            pop {{r0-r3, r12, lr}};
            push.w {{r0-r12, lr}};
            {c('sb', HIST_DRAW_SB)}
            mov r6, r0;
            .balign 4;
            ldr.w pc, [pc, #0];
            .word {HIST_DRAW_CONTINUE | 1};
        ''', wf_hook, hook_size))
        plan.edit(HIST_DRAW_SITE, jump(HIST_DRAW_SITE, wf_hook, len(HIST_DRAW_EXPECTED)),
                  'Custom DISP: exposure graph painter (Luma Wave / RGB Parade / RGB Hist)',
                  HIST_DRAW_EXPECTED)
        graph_info = dict(site=hex(HIST_DRAW_SITE), hook=hex(wf_hook | 1),
                          payload=hex(wf_payload), payload_bytes=len(waveform_blob.PAYLOAD))

    plan.features['custom_disp'] = dict(
        restore_redraw=_restore_redraw(plan, cdisp_get),
        helpers=dict(map_info=hex(map_info | 1), map_level=hex(map_level | 1), map_class=hex(map_class | 1)),
        gate_hooks=gate_hooks,
        disp_hooks=disp_hooks,
        disp_hook_count=len(disp_hooks),
        exposure_graph=graph_info,
    )
    return plan.features['custom_disp']
