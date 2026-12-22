# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live Photo page: OFF / ON, a row of the Photo category, saved in Z30/WL.CFG (tag WLP1).
docs/live-photo.md.

Built like precapture_ui.py: the choices open in the shared picker (menu/picker.py), and the page
registered here only carries the state. live_tick, called from the shared live-view overlay draw,
starts the saved choice after power-on.

The category row shows the choice, or why the last shot has no Live Photo.

State after the 44-byte page object: +0 row, +4 fd, +8 unused, +12 row applied last + 1 (0: never).
Text slots: two that the hidden Fn page (photo/fn_zebra.py) lends, beside precapture_ui.py's.

With pre-capture in the build only one of the two is on: turning this one on turns pre-capture off
and saves that too. It starts once pre-capture has finished its files and given the release
settings back (live_tick retries). Should the card hold both as on, pre-capture wins.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ..card.ready_banner import UI_SERVICE_PHASE
from ..menu.slots import BLOCKS

PAGE_INDEX = 995   # 994 pre-capture
LABELS = ('OFF', 'ON')
MODES = (0, 2)     # lp_select values of the rows; 1 is the memory layout test, not in the menu
ROWS = 1           # the registered page; the choices are the picker's rows
TITLE_SLOT = LABEL_SLOT = ROOT_SLOT = BLOCKS['fnkey2'][0] + 2
MARK_SLOT = CURRENT_SLOT = BLOCKS['fnkey3'][0]
MAGIC = 0x31504C57  # WLP1
TITLE = 'Live Photo'
APPLIED = 12
FAULT = 3
# lp_status(): 0..3, then enum result of live_photo.c from R_SAVED on. None: the row shows the choice.
STATUS = (None, None, None, 'Restart camera', None, None, 'No frames', 'Not ready', 'No memory',
          'Cannot switch', 'Encoder error', 'Too short', 'No JPEG', 'Clip error', 'Write error')
SIZES = dict(live_get=96, live_apply=192, live_off=96, live_tick=96, live_labels=384,
             live_open=160, live_action=32, live_pick=160, live_save=640, live_restore=640, live_close=128)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    controller = plan.features['live_photo']
    peer = plan.features.get('jpeg_controller')
    live, api = controller['state'], controller['functions']
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    title = resources.alloc(TITLE)
    labels = plan.alloc(struct.pack(f'<{len(LABELS)}I', *(resources.alloc(s) for s in LABELS)))
    statuses = plan.alloc(struct.pack(f'<{len(STATUS)}I', *(resources.alloc(s) if s else 0 for s in STATUS)))
    modes = plan.alloc(bytes(MODES))
    choices = plan.alloc(struct.pack('<4I', len(LABELS), title, labels, f['live_pick'] | 1))
    path = plan.alloc(b'A:\\WL-LIVE.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='live_get', close='live_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=len(LABELS) - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'live_save'), ('restore_settings', 'live_restore'),
        ('settings_close', 'live_close'))}
    row = f'''{call('live_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{len(LABELS) - 1};it hi;movhi r4,#0;ready:'''
    codes['live_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # Applied 1: the controller has taken pre-capture's row 0.
    wait = f'''cbz r4,go;{call('precap_get')}cbz r0,go;ldr r1,[r0];cbz r1,off;
        movs r4,#0;movs r5,#0;str r5,[r6];b go;
        off:ldr r1,[r0,#{APPLIED}];cmp r1,#1;bne done;
        {c('r0',peer['state'])}{n(peer['functions']['pc_busy'])}cmp r0,#0;bne done;go:''' if peer else ''
    codes['live_apply'] = f'''push {{r4-r6,lr}};{call('live_get')}cmp r0,#0;beq done;
        mov r6,r0;ldr r5,[r6];mov r4,r5;cmp r4,#{len(LABELS) - 1};it hi;movhi r4,#0;
        {wait}{c('r1',modes)}ldrb r1,[r1,r4];{c('r0',live)}{n(api['lp_select'])}
        adds r5,#1;str r5,[r6,#{APPLIED}];
        done:pop {{r4-r6,pc}};'''
    # Pre-capture is being turned on: this row off, applied and saved. Returns 1, or 0 when the save failed.
    codes['live_off'] = f'''push {{r4,lr}};{call('live_get')}cbz r0,fine;ldr r1,[r0];cbz r1,fine;
        movs r1,#0;str r1,[r0];str r1,[r0,#{APPLIED}];dmb ish;{call('live_apply')}{call('live_save')}pop {{r4,pc}};
        fine:movs r0,#1;pop {{r4,pc}};'''
    # On every stock image draw: a few loads unless the saved row still has to be applied.
    codes['live_tick'] = f'''push {{r4,lr}};
        {c('r0',UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi done;
        {call('live_get')}cmp r0,#0;beq done;
        ldr r1,[r0];adds r1,#1;ldr r2,[r0,#{APPLIED}];cmp r1,r2;beq done;
        {call('live_apply')}
        done:pop {{r4,pc}};'''
    # While off, only a fault that needs a restart replaces the choice.
    codes['live_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',title)}{c('r1',ROOT_SLOT)}movs r2,#0;{call('text')}
        {row}{c('r0',live)}{n(api['lp_status'])}cmp r0,#{FAULT};beq problem;
        cmp r4,#0;beq chosen;cmp r0,#{len(STATUS)};bhs chosen;
        problem:{c('r1',statuses)}ldr r0,[r1,r0,lsl #2];cmp r0,#0;bne value;
        chosen:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];
        value:{c('r1',CURRENT_SLOT)}movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    # This page's parent is the category page (menu/ui.py sets it before every open).
    codes['live_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;
        {c('r1',page_offset + 4)}ldr r2,[r0,r1];push {{r2,r3}};{row}pop {{r2,r3}};
        {c('r0',choices)}mov r1,r4;{call('picker_show')}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['live_action'] = f"push {{r4,lr}};{call('live_open')}pop {{r4,pc}};"
    off = f"cbz r5,own;{call('precap_off')}mov r6,r0;own:" if peer else ''
    # Picker callback (r0 choice, r1 picker page): 1 closes the picker, 0 leaves the error popup.
    codes['live_pick'] = f'''push {{r4-r6,lr}};mov r5,r0;mov r4,r1;movs r6,#1;{off}
        {call('live_get')}cmp r0,#0;beq done;str r5,[r0];movs r1,#0;str r1,[r0,#{APPLIED}];dmb ish;
        {call('live_apply')}
        {call('live_save')}ands r0,r6;cmp r0,#1;beq done;
        mov r0,r4;{call('show_error')}movs r0,#0;
        done:pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    # Registered before ready_banner.add, which calls every extra after a stock image draw.
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), f['live_tick']]
    plan.features['live_photo_control'] = dict(
        default=LABELS[0], page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='Z30/WL.CFG (tag WLP1)',
        selections=dict(enumerate(LABELS)),
        text_slots=dict(root=ROOT_SLOT, current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES}, camera_verified=True)
