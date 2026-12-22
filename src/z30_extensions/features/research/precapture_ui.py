# SPDX-License-Identifier: MIT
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
Text slots: root label and value take two that the hidden Fn page (photo/fn_zebra.py) lends;
the picker has its own.

With Live Photo in the build only one of the two is on: turning this one on turns Live Photo off
and saves that too. It starts once Live Photo has given the photo memory back (precap_tick retries).
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ..card.ready_banner import UI_SERVICE_PHASE
from ..menu.slots import BLOCKS

PAGE_INDEX = 994   # 993 starlight
LABELS = ('OFF', '3 frames', '5 frames')
MODES = (0, 3, 2)  # pc_select values of the rows
ROWS = 1           # the registered page; the choices are the picker's rows
TITLE_SLOT = LABEL_SLOT = ROOT_SLOT = BLOCKS['fnkey2'][0]
MARK_SLOT = CURRENT_SLOT = ROOT_SLOT + 1
MAGIC = 0x31435057  # WPC1
TITLE = 'Pre-capture'
APPLIED = 12
BUSY = 1           # pc_select: a burst or its files are still in progress
# pc_status values the category row shows instead of the choice.
PROBLEMS = {3: 'Restart camera', 6: 'No RAW+JPEG', 8: 'No memory', 10: 'Shutter too slow'}
SIZES = dict(precap_get=96, precap_apply=160, precap_off=96, precap_tick=96, precap_labels=384,
             precap_open=160, precap_action=32, precap_pick=160, precap_save=640, precap_restore=640, precap_close=128)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    controller = plan.features['jpeg_controller']
    peer = plan.features.get('live_photo')
    queue, api = controller['state'], controller['functions']
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE).items()}
    labels = plan.alloc(struct.pack(f'<{len(LABELS)}I', *(resources.alloc(s) for s in LABELS)))
    problems = plan.alloc(struct.pack(f'<{max(PROBLEMS) + 1}I', *(
        resources.alloc(PROBLEMS[i]) if i in PROBLEMS else 0 for i in range(max(PROBLEMS) + 1))))
    modes = plan.alloc(bytes(MODES))
    choices = plan.alloc(struct.pack('<4I', len(LABELS), strings['title'], labels, f['precap_pick'] | 1))
    path = plan.alloc(b'A:\\WL-PRECAP.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='precap_get', close='precap_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=len(LABELS) - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'precap_save'), ('restore_settings', 'precap_restore'),
        ('settings_close', 'precap_close'))}
    row = f'''{call('precap_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{len(LABELS) - 1};it hi;movhi r4,#0;ready:'''
    codes['precap_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    wait = f"cbz r4,go;{c('r0',peer['state'])}{n(peer['functions']['lp_busy'])}cmp r0,#0;bne done;go:" if peer else ''
    codes['precap_apply'] = f'''push {{r4-r6,lr}};{call('precap_get')}cmp r0,#0;beq done;
        mov r6,r0;ldr r5,[r6];mov r4,r5;cmp r4,#{len(LABELS) - 1};it hi;movhi r4,#0;
        {wait}{c('r1',modes)}ldrb r1,[r1,r4];{c('r0',queue)}{c('r2',controller['media'])}
        {c('r3',plan.features['jpeg_callback'])}{n(api['pc_select'])}
        cmp r0,#{BUSY};beq done;adds r5,#1;str r5,[r6,#{APPLIED}];
        done:pop {{r4-r6,pc}};'''
    # Live Photo is being turned on: this row off, applied and saved. Returns 1, or 0 when the save failed.
    codes['precap_off'] = f'''push {{r4,lr}};{call('precap_get')}cbz r0,fine;ldr r1,[r0];cbz r1,fine;
        movs r1,#0;str r1,[r0];str r1,[r0,#{APPLIED}];dmb ish;{call('precap_apply')}{call('precap_save')}pop {{r4,pc}};
        fine:movs r0,#1;pop {{r4,pc}};'''
    # On every stock image draw: a few loads unless the saved row still has to be applied.
    codes['precap_tick'] = f'''push {{r4,lr}};
        {c('r0',UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi done;
        {call('precap_get')}cmp r0,#0;beq done;
        ldr r1,[r0];adds r1,#1;ldr r2,[r0,#{APPLIED}];cmp r1,r2;beq done;
        {call('precap_apply')}
        done:pop {{r4,pc}};'''
    current = f'''{c('r0',queue)}{n(api['pc_status'])}cmp r0,#{max(PROBLEMS)};bhi chosen;
        {c('r1',problems)}ldr r0,[r1,r0,lsl #2];cmp r0,#0;bne value;
        chosen:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];
        value:{c('r1',CURRENT_SLOT)}movs r2,#0;{call('text')}'''
    codes['precap_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)}movs r2,#0;{call('text')}
        {row}{current}
        movs r0,#0;pop {{r4-r6,pc}};'''
    # The category row opens the shared picker straight away: it sets cursor, first visible row,
    # focus and mark together, and hands the callback the row under the highlight. This page's
    # parent is the category page (menu/ui.py sets it before every open).
    codes['precap_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;
        {c('r1',page_offset + 4)}ldr r2,[r0,r1];push {{r2,r3}};{row}pop {{r2,r3}};
        {c('r0',choices)}mov r1,r4;{call('picker_show')}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['precap_action'] = f"push {{r4,lr}};{call('precap_open')}pop {{r4,pc}};"
    # Picker callback (r0 choice, r1 picker page): 1 closes the picker, 0 leaves the error popup.
    codes['precap_pick'] = f'''push {{r4-r6,lr}};mov r5,r0;mov r4,r1;movs r6,#1;PEER_OFF;
        {call('precap_get')}cmp r0,#0;beq done;str r5,[r0];movs r1,#0;str r1,[r0,#{APPLIED}];dmb ish;
        {call('precap_apply')}
        {call('precap_save')}ands r0,r6;cmp r0,#1;beq done;
        mov r0,r4;{call('show_error')}movs r0,#0;
        done:pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    off = f"cbz r5,own;{n(f['live_off'])}mov r6,r0;own:" if 'live_off' in f else ''
    extension['codes']['precap_pick'] = extension['codes']['precap_pick'].replace('PEER_OFF;', off)
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    # Registered before ready_banner.add, which calls every extra after a stock image draw.
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), f['precap_tick']]
    plan.features['precapture_control'] = dict(
        default=LABELS[0], page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='Z30/WL.CFG (tag WPC1)',
        selections=dict(enumerate(LABELS)),
        text_slots=dict(root=ROOT_SLOT, current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES}, camera_verified=False)
