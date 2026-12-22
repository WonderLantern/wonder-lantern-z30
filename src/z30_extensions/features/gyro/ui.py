# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Gyro e-VR page: Standard / Enhanced / Native crop / OFF + Gyroflow data ON/OFF.

Rows 0..3 pick the e-VR stabilization mode (saved in state[+0], default 0 Standard).
Row 4 toggles Gyroflow metadata embedding (state[+8], 0 OFF / 1 ON, default OFF)
in place without leaving the page. Both are stored in the WYG3 record (Z30/WL.CFG,
with legacy A:\\WL-GYRO.CFG fallback): older WYG3 records had enabled=0, so they
restore Gyroflow as OFF automatically.

The built-in module asks for both settings at once through gyro_choice (via the
private get_property key GYRO_KEY of evr_builtin), returning mode | (gyroflow << 8).
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import page_slots

PAGE_INDEX = 967   # 965 portrait (7ba48a9), 966 NEF compression (d3f6a0c)
EVR_LABELS = ('Standard', 'Enhanced', 'Native crop', 'OFF')
LABELS = EVR_LABELS + ('Gyroflow data',)
STANDARD, ENHANCED, NATIVE, OFF, GYROFLOW_ROW = range(5)
EVR_ROWS = len(EVR_LABELS)
ROWS = len(LABELS)
GYROFLOW_OFFSET = 8
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('gyro', ROWS)
MAGIC = 0x33475957  # WYG3 (WYG1 / WYG2 = older row orders, ignored)
SIZES = dict(gyro_get=96, gyro_choice=112, gyro_labels=448, gyro_open=160,
             gyro_action=256, gyro_pick_gf=128, gyro_save=640, gyro_restore=640, gyro_close=128)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title='Gyro e-VR', empty='', mark='*').items()}
    label_ptrs = [resources.alloc(s) for s in LABELS]
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *label_ptrs))
    switch = plan.alloc(struct.pack('<2I', resources.alloc('OFF'), resources.alloc('ON')))
    gf_desc = plan.alloc(struct.pack('<4I', 2, label_ptrs[GYROFLOW_ROW], switch, f['gyro_pick_gf'] | 1))
    path = plan.alloc(b'A:\\WL-GYRO.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='gyro_get', close='gyro_close',
        magic=MAGIC, enabled_offset=GYROFLOW_OFFSET, selected_offset=0, fd_offset=4,
        enabled_max=1, selected_max=EVR_ROWS - 1, load_sound=False, restore_enabled=True)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'gyro_save'), ('restore_settings', 'gyro_restore'),
        ('settings_close', 'gyro_close'))}
    codes['gyro_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # Restores the saved choices on first use (any task): returns evr_mode | (gyroflow << 8).
    codes['gyro_choice'] = f'''push {{r4,r5,lr}};{call('ensure')}
        {call('gyro_get')}movs r4,#{STANDARD};movs r5,#0;cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{EVR_ROWS - 1};it hi;movhi r4,#{STANDARD};
        ldr r5,[r0,#{GYROFLOW_OFFSET}];cmp r5,#1;it hi;movhi r5,#0;
        done:orr r0,r4,r5,lsl #8;pop {{r4,r5,pc}};'''
    codes['gyro_labels'] = f'''push {{r4-r7,lr}};
        {c('r0',strings['title'])}movs r1,#{TITLE_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}movs r1,#{ROOT_SLOT};movs r2,#0;{call('text')}
        {call('gyro_get')}movs r4,#0;movs r6,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{EVR_ROWS - 1};it hi;movhi r4,#0;
        ldr r6,[r0,#{GYROFLOW_OFFSET}];cmp r6,#1;it hi;movhi r6,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{call('text')}
        cmp r5,#{GYROFLOW_ROW};beq gf_val;
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}b put;
        gf_val:{c('r0',switch)}ldr r0,[r0,r6,lsl #2];
        put:add r1,r5,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r7,pc}};'''
    codes['gyro_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        GYRO_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    # Rows 0..3 pick e-VR mode and return to parent; row 4 opens the OFF/ON choice picker.
    codes['gyro_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('gyro_get')}cmp r0,#0;beq done;
        cmp r5,#{GYROFLOW_ROW};beq open_gf;
        str r5,[r0];dmb ish;
        {call('gyro_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}b done;
        open_gf:ldr r1,[r0,#{GYROFLOW_OFFSET}];cmp r1,#1;it hi;movhi r1,#0;
        {c('r0', gf_desc)}mov r2,r4;{call('picker_show')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    codes['gyro_pick_gf'] = f'''push {{r4-r5,lr}};mov r4,r0;mov r5,r1;
        {call('gyro_get')}cmp r0,#0;beq fail;
        str r4,[r0,#{GYROFLOW_OFFSET}];dmb ish;
        {call('gyro_save')}cmp r0,#1;beq ok;
        mov r0,r5;{call('show_error')}
        fail:movs r0,#0;pop {{r4-r5,pc}};
        ok:movs r0,#1;pop {{r4-r5,pc}};'''
    plan.gyro_choice = f['gyro_choice']
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['gyro_open'] = extension['codes']['gyro_open'].replace('GYRO_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['gyro_evr_control'] = dict(
        default=LABELS[STANDARD], rows=list(LABELS), page_index=PAGE_INDEX,
        page_offset=extension['page_offset'], state_offset=extension['state_offset'],
        gyroflow_offset=extension['state_offset'] + GYROFLOW_OFFSET,
        settings_file='WL-GYRO.CFG', choice=hex(f['gyro_choice'] | 1),
        restore_policy='First ensure(): custom menu, photo trigger, or the stabilizer asking from the IMU task',
        functions={k: hex(f[k] | 1) for k in SIZES}, physical_verified=False)
