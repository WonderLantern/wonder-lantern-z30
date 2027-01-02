# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""With high-speed burst, add volatile C20 and C30 rolling windows. Only
the standard OFF / 3 frames / 5 frames selection is saved in
Z30/WL.CFG (tag WPC1). docs/jpeg-precapture-queue.md.

The standard row only states what the user wants; the controller (research/precapture/jpeg_queue.c)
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
# Standard is the first row so WPC1 always accepts exactly 0..2. High
# modes are one-shot and never restored by an old or reduced build.
def timings(rate):
    return ('OFF', *(
        (f'{rate*t//10}F ({t/10:g}s)', (f'{rate*t//10} 张 ({t/10:g}秒)', f'{rate*t//10} 張 ({t/10:g}秒)'))
        for t in (3, 5, 10)))


COMBINED = ListPage(
    'precap', PAGE_INDEX, 'Pre-capture',
    [Pick(('Standard', ('标准', '標準')), LABELS, name='standard'),
     Pick('C20 JPEG', timings(20), name='c20'), Pick('C30 JPEG', timings(30), name='c30')],
    slots=own_slots('precap'), state_bytes=20, save=PAGE.save, wide=True)


def high_rows(plan, rows, summary, resources, controller, f):
    ctl, pre, select, burst = plan.fast_pre
    compact = [resources.alloc(f'C{rate} {rate*t//10}F') for rate in (20, 30) for t in (3, 5, 10)]
    lookup = plan.alloc(struct.pack('<6I', *compact))
    for mode in (1, 2):
        rows[mode] = dict(
            load=f"""{c('r2',pre)}movs r1,#0;ldr r3,[r2];cmp r3,#0;beq inactive_{mode};
                ldr r1,[r2,#12];subs r1,#{3*(mode-1)};cmp r1,#3;it hi;movhi r1,#0;
                inactive_{mode}:""",
            store=f"""mov r0,r4;movs r1,#{mode};mov r2,r6;{n(f['precap_switch'])}
                cmp r0,#1;beq done;cmp r0,#2;beq save_error;{n(burst.on_error)}
                save_error:mov r0,r5;{n(f['show_error'])}movs r0,#0;b done;""")
    return f"""{c('r0',pre)}ldr r1,[r0];cbz r1,standard;ldr r1,[r0,#12];subs r1,#1;
        cmp r1,#5;bhi standard;{c('r0',lookup)}ldr r0,[r0,r1,lsl #2];b value;
        standard:""" + summary


def switch_code(plan, f):
    """Stop the previous half-press owner before arming. Persist only on success."""
    ctl, pre, select, _ = plan.fast_pre
    controller = plan.features['jpeg_controller']
    api, queue = controller['functions'], controller['state']
    peer = plan.features.get('live_photo')
    # r4 duration, r5 rate selector, r6 standard state, r7 previous
    # standard choice, r8 Live Photo state, r9 previous Live Photo choice.
    live = f"""LIVE_GET;cmp r0,#0;beq failed;mov r8,r0;ldr r9,[r0];
        {c('r0',peer['state'])}{n(peer['functions']['lp_busy'])}cmp r0,#0;bne failed;""" if peer else ''
    stop = """cmp r9,#0;bne stop_live;ldr r0,[r8,#12];cmp r0,#1;beq stopped;
        stop_live:movs r0,#0;str r0,[r8];str r0,[r8,#12];dmb ish;LIVE_APPLY;
        ldr r0,[r8,#12];cmp r0,#1;bne rollback;stopped:""" if peer else ''
    save = """cmp r9,#0;beq saved;LIVE_SAVE;cmp r0,#1;bne save_error;saved:""" if peer else ''
    restore = """cmp r9,#0;beq retry;str r9,[r8];movs r0,#0;str r0,[r8,#12];
        dmb ish;LIVE_APPLY;retry:""" if peer else ''
    leave_burst = (f'{n(plan.burst_return_settings)}cmp r0,#1;bne failed;'
                   if hasattr(plan, 'burst_return_settings') else '')
    return f"""push {{r4-r10,lr}};mov r4,r0;mov r5,r1;mov r6,r2;
        cmp r4,#0;beq choose;{leave_burst}ldr r7,[r6];
        {c('r0',queue)}{n(api['pc_busy'])}cmp r0,#0;bne failed;
        {live}
        cmp r7,#0;bne stop_std;ldr r0,[r6,#12];cmp r0,#1;beq clear;
        stop_std:movs r0,#0;str r0,[r6];str r0,[r6,#12];dmb ish;{n(f['precap_apply'])}
        ldr r0,[r6,#12];cmp r0,#1;bne rollback;clear:
        {stop}
        {c('r0',queue)}{c('r1',pre)}{c('r2',controller['media'])}
        {c('r3',plan.features['jpeg_callback'])}{n(api['pc_fast_bind'])}cmp r0,#1;bne rollback;
        choose:{c('r0',ctl)}mov r1,r5;mov r2,r4;{n(select)}
        cmp r4,#0;beq done;cmp r0,#1;bne rollback;
        cmp r7,#0;beq std_saved;{n(f['precap_save'])}cmp r0,#1;bne save_error;
        std_saved:{save}movs r0,#1;b done;
        save_error:movs r0,#2;b done;
        rollback:{restore}cmp r7,#0;beq failed;str r7,[r6];movs r0,#0;str r0,[r6,#12];
        dmb ish;{n(f['precap_apply'])}
        failed:movs r0,#0;done:pop {{r4-r10,pc}};"""


EXTRA = dict(precap_apply=192, precap_off=96, precap_tick=96)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    controller = plan.features['jpeg_controller']
    peer = plan.features.get('live_photo')
    queue, api = controller['state'], controller['functions']
    spec = COMBINED if hasattr(plan, 'fast_pre') else PAGE
    sizes = spec.reserve(plan, f, dict(EXTRA, precap_switch=512) if spec is COMBINED else EXTRA)
    call = lambda name: n(f[name])
    labels = plan.alloc(struct.pack(f'<{len(LABELS)}I', *(resources.alloc(s) for s in LABELS)))
    problems = plan.alloc(struct.pack(f'<{max(PROBLEMS) + 1}I', *(
        resources.alloc(PROBLEMS[i]) if i in PROBLEMS else 0 for i in range(max(PROBLEMS) + 1))))
    modes = plan.alloc(bytes(MODES))
    summary = f'''{c('r0',queue)}{n(api['pc_status'])}cmp r0,#{max(PROBLEMS)};bhi chosen;
        {c('r1',problems)}ldr r0,[r1,r0,lsl #2];cmp r0,#0;bne value;
        chosen:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];value:'''
    # Turning this on turns the other one off first; r7 keeps whether that was saved.
    from .capture import burst_guard
    guard = burst_guard(plan, call)
    store = f'''movs r7,#1;cmp r4,#0;beq own;{guard}PEER_OFF;mov r7,r0;
        own:str r4,[r6];movs r1,#0;str r1,[r6,#{APPLIED}];'''
    rows = {0: dict(store=store)}
    if spec is COMBINED:
        summary = high_rows(plan, rows, summary, resources, controller, f)
    page = spec.prepare(plan, f, resources, allocation_size, sizes, summary=summary, rows=rows,
                        write=f"{call('precap_apply')}{call('precap_save')}ands r0,r7;")
    codes = page['codes']
    if spec is COMBINED:
        codes['precap_switch'] = switch_code(plan, f)
    # A concurrent draw may still be starting Live Photo when live_off changes its row.
    # If both rows were saved on, live_apply yields to pre-capture on the first draw.
    wait = f'''cbz r4,go;PEER_GET;cbz r0,go;ldr r1,[r0];cbnz r1,check;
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
    spec = COMBINED if hasattr(plan, 'fast_pre') else PAGE
    pick = 'precap_pick_standard' if spec is COMBINED else 'precap_pick'
    extension['codes'][pick] = extension['codes'][pick].replace('PEER_OFF;', off)
    if 'live_get' in f:
        codes = extension['codes']
        codes['precap_apply'] = codes['precap_apply'].replace('PEER_GET;', n(f['live_get']))
    if spec is COMBINED and 'live_get' in f:
        for key in ('get', 'apply', 'save'):
            codes['precap_switch'] = codes['precap_switch'].replace(f'LIVE_{key.upper()};', n(f['live_' + key]))
    report = spec.finish(plan, f, extension, identifiers)
    if spec is COMBINED:
        report['high_speed'] = dict(C20=[6, 10, 20], C30=[9, 15, 30], durations_ms=[300, 500, 1000],
                                    jpeg_only=True, one_shot=True, confirmed_on_camera=False)
    # Registered before ready_banner.add, which calls every extra after a stock image draw.
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), f['precap_tick']]
    plan.features['precapture_control'] = dict(
        report, default=LABELS[0], settings_file='Z30/WL.CFG (tag WPC1)',
        selections=dict(enumerate(LABELS)),
        camera_verified=False)
