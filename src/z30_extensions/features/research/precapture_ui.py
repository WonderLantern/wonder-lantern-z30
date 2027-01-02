# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pre-capture page: OFF / 3 frames / 5 frames, a row of the Photo category, saved in
Z30/WL.CFG (tag WPC1). docs/jpeg-precapture-queue.md.

The row only states what the user wants; the controller (research/precapture/jpeg_queue.c)
holds what is running. Its choices open in the shared picker (menu/picker.py), so the page
registered here is never shown itself; it carries the state. precap_apply hands the row over and marks it applied, unless the
controller is still busy with a burst or its files. precap_tick, called from the shared
live-view overlay draw, starts the saved row after power-on and retries a busy one, so a
choice made while files are being saved is never lost.

The category row shows the choice, or why it cannot work: RAW+JPEG is selected, the exposure
is slower than 1/60 s, the image memory is taken, or a fault that only a restart clears.

State after the 44-byte page object: +0 row, +4 fd, +8 unused, +12 row applied last + 1 (0: never).

With Live Photo in the build only one of the two is on: turning this one on turns Live Photo off
and saves that too. It starts once Live Photo has given the photo memory back (precap_tick retries).
"""
import struct
from ...assembly import constant as c, invoke as n
from ..card.ready_banner import UI_SERVICE_PHASE
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 994   # 993 starlight
LABELS = ('OFF', '3 frames', '5 frames')
MODES = (0, 3, 2)  # pc_select values of the rows
MAGIC = 0x31435057  # WPC1
APPLIED = 12  # row + 1, high bit set on permanent failure (suppress per-frame retries)
APPLYING = 16  # serialize the controller call and publication across UI and draw tasks
BUSY = 1           # pc_select: a burst or its files are still in progress
# pc_status values the category row shows instead of the choice.
PROBLEMS = {3: 'Restart camera', 6: 'No RAW+JPEG', 8: 'No memory', 10: 'Shutter too slow'}
PAGE = ListPage('precap', PAGE_INDEX, 'Pre-capture', [Pick('Pre-capture', LABELS)], direct=True,
                slots=own_slots('precap'), state_bytes=20, save=Save(MAGIC, 'WL-PRECAP.CFG'))
EXTRA = dict(precap_apply=192, precap_off=96, precap_tick=96)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    controller = plan.features['jpeg_controller']
    peer = plan.features.get('live_photo')
    queue, api = controller['state'], controller['functions']
    from ..photo.mf_trap import peer_handoff
    cancel, handoff, extra = peer_handoff(plan, EXTRA, 'precap_apply')
    sizes = PAGE.reserve(plan, f, extra)
    call = lambda name: n(f[name])
    labels = plan.alloc(struct.pack(f'<{len(LABELS)}I', *(resources.alloc(s) for s in LABELS)))
    problems = plan.alloc(struct.pack(f'<{max(PROBLEMS) + 1}I', *(
        resources.alloc(PROBLEMS[i]) if i in PROBLEMS else 0 for i in range(max(PROBLEMS) + 1))))
    modes = plan.alloc(bytes(MODES))
    summary = f'''{c('r0',queue)}{n(api['pc_status'])}cmp r0,#{max(PROBLEMS)};bhi chosen;
        {c('r1',problems)}ldr r0,[r1,r0,lsl #2];cmp r0,#0;bne value;
        chosen:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];value:'''
    # Turning this on turns the other one off first; r7 keeps whether that was saved.
    store = f'''movs r7,#1;cmp r4,#0;beq own;{cancel}PEER_OFF;mov r7,r0;
        own:str r4,[r6];movs r1,#0;str r1,[r6,#{APPLIED}];'''
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes, summary=summary, rows={0: dict(store=store)},
                        write=f"{call('precap_apply')}{call('precap_save')}ands r0,r7;")
    codes = page['codes']
    # A concurrent draw may still be starting Live Photo when live_off changes its row.
    # If both rows were saved on, live_apply yields to pre-capture on the first draw.
    wait = f'''cbz r4,go;{handoff}PEER_GET;cbz r0,go;ldr r1,[r0];cbnz r1,check;
        ldr r1,[r0,#{APPLIED}];cmp r1,#1;bne done;
        check:{c('r0',peer['state'])}{n(peer['functions']['lp_busy'])}cmp r0,#0;bne done;go:''' if peer else ''
    codes['precap_apply'] = f'''push {{r4-r6,lr}};{call('precap_get')}cmp r0,#0;beq exit;
        mov r6,r0;adds r0,#{APPLYING};movs r1,#0;movs r2,#1;{call('cas')}cmp r0,#1;bne exit;
        ldr r5,[r6];mov r4,r5;cmp r4,#{len(LABELS) - 1};it hi;movhi r4,#0;
        {wait}{c('r1',modes)}ldrb r1,[r1,r4];{c('r0',queue)}{c('r2',controller['media'])}
        {c('r3',plan.features['jpeg_callback'])}{n(api['pc_select'])}
        cmp r0,#{BUSY};beq done;adds r5,#1;cmp r0,#0;it ne;orrne r5,r5,#0x80000000;
        str r5,[r6,#{APPLIED}];
        done:dmb ish;movs r0,#0;str r0,[r6,#{APPLYING}];
        exit:pop {{r4-r6,pc}};'''
    # Live Photo is being turned on: this row off, applied and saved. Returns 1, or 0 when the save failed.
    codes['precap_off'] = f'''push {{r4,lr}};{call('precap_get')}cbz r0,fine;ldr r1,[r0];cbz r1,fine;
        movs r1,#0;str r1,[r0];str r1,[r0,#{APPLIED}];dmb ish;{call('precap_apply')}{call('precap_save')}pop {{r4,pc}};
        fine:movs r0,#1;pop {{r4,pc}};'''
    # On every stock image draw: a few loads unless the saved row still has to be applied.
    codes['precap_tick'] = f'''push {{r4,lr}};
        {c('r0',UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi done;
        {call('precap_get')}cmp r0,#0;beq done;
        ldr r1,[r0];adds r1,#1;ldr r2,[r0,#{APPLIED}];bic r2,r2,#0x80000000;cmp r1,r2;beq done;
        {call('precap_apply')}
        done:pop {{r4,pc}};'''
    return page


def finish(plan, f, extension, identifiers):
    off = f"{n(f['live_off'])}" if 'live_off' in f else 'movs r0,#1;'
    extension['codes']['precap_pick'] = extension['codes']['precap_pick'].replace('PEER_OFF;', off)
    if 'live_get' in f:
        codes = extension['codes']
        codes['precap_apply'] = codes['precap_apply'].replace('PEER_GET;', n(f['live_get']))
    report = PAGE.finish(plan, f, extension, identifiers)
    # Registered before ready_banner.add, which calls every extra after a stock image draw.
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), f['precap_tick']]
    plan.features['precapture_control'] = dict(
        report, default=LABELS[0], settings_file='Z30/WL.CFG (tag WPC1)',
        selections=dict(enumerate(LABELS)),
        camera_verified=False)
