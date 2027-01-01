# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Gyro e-VR page: Standard / Enhanced / Native crop / OFF + Gyroflow data ON/OFF.

Rows 0..3 pick the e-VR stabilization mode (saved in state[+0], default 0 Standard).
Row 4, Gyroflow metadata embedding (state[+8], 0 OFF / 1 ON, default OFF), opens the
shared choice picker. Both are stored in the WYG3 record (Z30/WL.CFG,
with legacy A:\\WL-GYRO.CFG fallback): older WYG3 records had enabled=0, so they
restore Gyroflow as OFF automatically.

The built-in module asks for both settings at once through gyro_choice (via the
private get_property key GYRO_KEY of evr_builtin), returning mode | (gyroflow << 8).
"""
from ...assembly import constant as c, invoke as n
from ..menu.page import ListPage, Option, Pick, Save, own_slots
from ..menu.slots import BLOCKS

PAGE_INDEX = 967   # 965 portrait (7ba48a9), 966 NEF compression (d3f6a0c)
EVR_LABELS = ('Standard', 'Enhanced', 'Native crop', 'OFF')
LABELS = EVR_LABELS + ('Gyroflow data',)
STANDARD, ENHANCED, NATIVE, OFF, GYROFLOW_ROW = range(5)
EVR_ROWS = len(EVR_LABELS)
GYROFLOW_OFFSET = 8
FLOW_SLOT = BLOCKS['gyroflow'][0]
# Commands beyond the four mode rows. No command number is stored in Nikon settings.
FLOW_ON, FLOW_OFF, STOCK_ON, STOCK_OFF = range(4, 8)
EVR, MOVIE_VR, FOLLOW_PHOTO = 0xC2F, 0xC2C, 0xC2E
GET = 0x10465984
EVR_ON_FN, EVR_OFF_FN, VR_OFF_FN = 0x1048BB9C, 0x1048BBA6, 0x1048C6FA
MAGIC = 0x33475957  # WYG3 (WYG1 / WYG2 = older row orders, ignored)
PAGE = ListPage('gyro', PAGE_INDEX, 'Gyro e-VR',
                [*map(Option, EVR_LABELS), Pick(LABELS[GYROFLOW_ROW], ('OFF', 'ON'), field=GYROFLOW_OFFSET, name='gf')],
                slots=own_slots('gyro'), save=Save(MAGIC, 'WL-GYRO.CFG', enabled=GYROFLOW_OFFSET, enabled_max=1,
                                                   options=dict(restore_enabled=True)))


def commit_code(f):
    """One menu-task writer for the custom menu, native pickers and movie i strip.

    Do not touch Nikon properties on a failed card save, on restore, or from the
    IMU task. The stock video VR Off handler unlinks photo VR before writing Off.
    """
    guard = ''
    if 'og_active' in f:
        from ..menu.framework import ERROR_KEYS
        from ..menu.layout import RESULT
        guard = f'''cmp r4,#{OFF};blo check_og;cmp r4,#{STOCK_ON};bne allowed;
            check_og:{n(f['og_active'])}cbz r0,allowed;
            {n(f['get'])}cmp r0,#0;beq fail;movs r1,#{ERROR_KEYS.index('og_vr')};str r1,[r0,#{RESULT}];b fail;
            allowed:'''
    return f'''
        push {{r4-r10,lr}};mov r4,r0;cmp r4,#{STOCK_OFF};bhi fail;
        {n(f['ensure'])}{n(f['gyro_get'])}movs r5,r0;beq fail;
        {guard}
        ldr r6,[r5];ldr r7,[r5,#8];movs r8,#{OFF};movs r9,#0;
        cmp r4,#{OFF};blo mode;beq keep_flow;
        cmp r4,#{FLOW_ON};beq flow;
        cmp r4,#{FLOW_OFF};beq end_flow;
        b store;
        mode:mov r8,r4;b store;
        flow:movs r9,#1;b store;
        end_flow:mov r8,r6;b store;
        keep_flow:mov r9,r7;
        store:str r8,[r5];str r9,[r5,#8];dmb ish;
        {n(f['gyro_save'])}cmp r0,#1;bne undo;
        cmp r4,#{OFF};blo enable;cmp r4,#{STOCK_ON};beq enable;
        cmp r4,#{FLOW_ON};beq disable_all;cmp r4,#{STOCK_OFF};bne ok;
        {n(EVR_OFF_FN)}b ok;
        disable_all:{n(EVR_OFF_FN)}{n(VR_OFF_FN)}b ok;
        enable:{n(EVR_ON_FN)}
        ok:movs r0,#1;pop {{r4-r10,pc}};
        undo:str r6,[r5];str r7,[r5,#8];dmb ish;
        fail:movs r0,#0;pop {{r4-r10,pc}};'''


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(plan, f, dict(gyro_choice=128, gyro_commit=320, gyro_normalize=64, gyro_summary=384))
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes,
                        commit=f"mov r0,r5;{n(f['gyro_commit'])}",
                        rows={GYROFLOW_ROW: dict(store=f'movs r0,#{FLOW_OFF};cmp r4,#0;it ne;movne r0,#{FLOW_ON};')},
                        write=n(f['gyro_commit']))
    codes, call = page['codes'], lambda name: n(f[name])
    codes['gyro_summary'] = codes['gyro_labels']
    codes['gyro_labels'] = f"""push {{r4,lr}};{call('gyro_summary')}
        {c('r0', resources.alloc(LABELS[GYROFLOW_ROW]))}movs r1,#{FLOW_SLOT};movs r2,#0;
        {call('text')}pop {{r4,pc}};"""
    # Older WYG3 records allowed simultaneous modes. Prefer the data track,
    # without changing stock properties just because the user opened a menu.
    codes['gyro_normalize'] = f'''push {{r4,lr}};{call('gyro_get')}cbz r0,done;
        ldr r1,[r0,#8];cbz r1,done;movs r1,#{OFF};str r1,[r0];done:pop {{r4,pc}};'''
    # Restores the saved choices on first use (any task): returns evr_mode | (gyroflow << 8).
    codes['gyro_choice'] = f'''push {{r4,r5,lr}};{call('ensure')}
        {call('gyro_get')}movs r4,#{STANDARD};movs r5,#0;cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{EVR_ROWS - 1};it hi;movhi r4,#{STANDARD};
        ldr r5,[r0,#{GYROFLOW_OFFSET}];cmp r5,#1;it hi;movhi r5,#0;
        cmp r5,#1;it eq;moveq r4,#{OFF};
        done:orr r0,r4,r5,lsl #8;pop {{r4,r5,pc}};'''
    plan.gyro_choice = f['gyro_choice']
    return page


def finish(plan, f, extension, identifiers):
    # The optional Open gate functions are registered after this page.
    extension['codes']['gyro_commit'] = commit_code(f)
    plan.features['gyro_evr_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=LABELS[STANDARD], rows=list(LABELS),
        native=extension['native'],
        gyroflow_offset=extension['state_offset'] + GYROFLOW_OFFSET,
        settings_file='WL-GYRO.CFG', choice=hex(f['gyro_choice'] | 1),
        restore_policy='First ensure(): custom menu, photo trigger, or the stabilizer asking from the IMU task',
        physical_verified=False)
