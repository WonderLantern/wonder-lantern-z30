# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live Photo page: OFF / ON, a row of the Photo category, saved in Z30/WL.CFG (tag WLP1).
docs/live-photo.md.

Built like precapture_ui.py: the choices open in the shared picker (menu/picker.py), and the page
registered here only carries the state. live_tick, called from the shared live-view overlay draw,
starts the saved choice after power-on.

The category row shows the choice, or why the last shot has no Live Photo.

State after the 44-byte page object: +0 row, +4 fd, +8 unused, +12 row applied last + 1 (0: never).

With pre-capture in the build only one of the two is on: turning this one on turns pre-capture off
and saves that too. It starts once pre-capture has finished its files and given the release
settings back (live_tick retries). Should the card hold both as on, pre-capture wins.
"""
import struct
from ...assembly import constant as c, invoke as n
from ..card.ready_banner import UI_SERVICE_PHASE
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 995   # 994 pre-capture
LABELS = ('OFF', 'ON')
MODES = (0, 2)     # lp_select values of the rows; 1 is the memory layout test, not in the menu
MAGIC = 0x31504C57  # WLP1
APPLIED = 12  # row + 1, high bit set on permanent failure (suppress per-frame retries)
APPLYING = 16  # serialize the controller call and publication across UI and draw tasks
FAULT = 3
# lp_status(): 0..3, then enum result of live_photo.c from R_SAVED on. None: the row shows the choice.
STATUS = (None, None, None, 'Restart camera', None, None, 'No frames', 'Not ready', 'No memory',
          'Cannot switch', 'Encoder error', 'Too short', 'No JPEG', 'Clip error', 'Write error')
PAGE = ListPage('live', PAGE_INDEX, 'Live Photo', [Pick('Live Photo', LABELS)], direct=True,
                slots=own_slots('live'), state_bytes=20, save=Save(MAGIC, 'WL-LIVE.CFG'))
EXTRA = dict(live_apply=192, live_off=96, live_tick=96)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    controller = plan.features['live_photo']
    peer = plan.features.get('jpeg_controller')
    live, api = controller['state'], controller['functions']
    from ..photo.mf_trap import peer_handoff
    cancel, handoff, extra = peer_handoff(plan, EXTRA, 'live_apply')
    sizes = PAGE.reserve(plan, f, extra)
    call = lambda name: n(f[name])
    labels = plan.alloc(struct.pack(f'<{len(LABELS)}I', *(resources.alloc(s) for s in LABELS)))
    statuses = plan.alloc(struct.pack(f'<{len(STATUS)}I', *(resources.alloc(s) if s else 0 for s in STATUS)))
    modes = plan.alloc(bytes(MODES))
    # While off, only a fault that needs a restart replaces the choice.
    summary = f'''{c('r0',live)}{n(api['lp_status'])}cmp r0,#{FAULT};beq problem;
        cmp r4,#0;beq chosen;cmp r0,#{len(STATUS)};bhs chosen;
        problem:{c('r1',statuses)}ldr r0,[r1,r0,lsl #2];cmp r0,#0;bne value;
        chosen:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];value:'''
    # Turning this on turns the other one off first; r7 keeps whether that was saved.
    store = f'''movs r7,#1;cmp r4,#0;beq own;{cancel}{call('precap_off') if peer else 'movs r0,#1;'}mov r7,r0;
        own:str r4,[r6];movs r1,#0;str r1,[r6,#{APPLIED}];'''
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes, summary=summary, rows={0: dict(store=store)},
                        write=f"{call('live_apply')}{call('live_save')}ands r0,r7;")
    codes = page['codes']
    # Applied 1: the controller has taken pre-capture's row 0.
    wait = f'''cbz r4,go;{handoff}{call('precap_get')}cbz r0,go;ldr r1,[r0];cbz r1,off;
        movs r4,#0;movs r5,#0;str r5,[r6];b go;
        off:ldr r1,[r0,#{APPLIED}];cmp r1,#1;bne done;
        {c('r0',peer['state'])}{n(peer['functions']['pc_busy'])}cmp r0,#0;bne done;go:''' if peer else ''
    codes['live_apply'] = f'''push {{r4-r6,lr}};{call('live_get')}cmp r0,#0;beq exit;
        mov r6,r0;adds r0,#{APPLYING};movs r1,#0;movs r2,#1;{call('cas')}cmp r0,#1;bne exit;
        ldr r5,[r6];mov r4,r5;cmp r4,#{len(LABELS) - 1};it hi;movhi r4,#0;
        {wait}{c('r1',modes)}ldrb r1,[r1,r4];{c('r0',live)}{n(api['lp_select'])}
        cmp r0,#2;beq done;adds r5,#1;cmp r0,#1;it ne;orrne r5,r5,#0x80000000;
        str r5,[r6,#{APPLIED}];
        done:dmb ish;movs r0,#0;str r0,[r6,#{APPLYING}];
        exit:pop {{r4-r6,pc}};'''
    # Pre-capture is being turned on: this row off, applied and saved. Returns 1, or 0 when the save failed.
    codes['live_off'] = f'''push {{r4,lr}};{call('live_get')}cbz r0,fine;ldr r1,[r0];cbz r1,fine;
        movs r1,#0;str r1,[r0];str r1,[r0,#{APPLIED}];dmb ish;{call('live_apply')}{call('live_save')}pop {{r4,pc}};
        fine:movs r0,#1;pop {{r4,pc}};'''
    # On every stock image draw: a few loads unless the saved row still has to be applied.
    codes['live_tick'] = f'''push {{r4,lr}};
        {c('r0',UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi done;
        {call('live_get')}cmp r0,#0;beq done;
        ldr r1,[r0];adds r1,#1;ldr r2,[r0,#{APPLIED}];bic r2,r2,#0x80000000;cmp r1,r2;beq done;
        {call('live_apply')}
        done:pop {{r4,pc}};'''
    return page


def finish(plan, f, extension, identifiers):
    report = PAGE.finish(plan, f, extension, identifiers)
    # Registered before ready_banner.add, which calls every extra after a stock image draw.
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), f['live_tick']]
    plan.features['live_photo_control'] = dict(
        report, default=LABELS[0], settings_file='Z30/WL.CFG (tag WLP1)',
        selections=dict(enumerate(LABELS)),
        camera_verified=True)
