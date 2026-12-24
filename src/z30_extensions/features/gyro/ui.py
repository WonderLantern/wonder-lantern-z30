# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Gyro e-VR page: Standard / Enhanced / Native crop / OFF + Gyroflow data ON/OFF.

Rows 0..3 pick the e-VR stabilization mode (saved in state[+0], default 0 Standard).
Row 4, Gyroflow metadata embedding (state[+8], 0 OFF / 1 ON, default OFF), opens the
shared choice picker. Both are stored in the WYG3 record (Z30/WL.CFG,
with legacy A:\\WL-GYRO.CFG fallback): older WYG3 records had enabled=0, so they
restore Gyroflow as OFF automatically.

The built-in module asks for both settings at once through gyro_choice (via the
private get_property key GYRO_KEY of evr_builtin), returning mode | (gyroflow << 8).
"""
from ...assembly import invoke as n
from ..menu.page import ListPage, Option, Pick, Save, own_slots

PAGE_INDEX = 967   # 965 portrait (7ba48a9), 966 NEF compression (d3f6a0c)
EVR_LABELS = ('Standard', 'Enhanced', 'Native crop', 'OFF')
LABELS = EVR_LABELS + ('Gyroflow data',)
STANDARD, ENHANCED, NATIVE, OFF, GYROFLOW_ROW = range(5)
EVR_ROWS = len(EVR_LABELS)
GYROFLOW_OFFSET = 8
MAGIC = 0x33475957  # WYG3 (WYG1 / WYG2 = older row orders, ignored)
PAGE = ListPage('gyro', PAGE_INDEX, 'Gyro e-VR',
                [*map(Option, EVR_LABELS), Pick(LABELS[GYROFLOW_ROW], ('OFF', 'ON'), field=GYROFLOW_OFFSET, name='gf')],
                slots=own_slots('gyro'), save=Save(MAGIC, 'WL-GYRO.CFG', enabled=GYROFLOW_OFFSET, enabled_max=1,
                                                   options=dict(restore_enabled=True)))


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size, PAGE.reserve(plan, f, dict(gyro_choice=112)))
    codes, call = page['codes'], lambda name: n(f[name])
    # Restores the saved choices on first use (any task): returns evr_mode | (gyroflow << 8).
    codes['gyro_choice'] = f'''push {{r4,r5,lr}};{call('ensure')}
        {call('gyro_get')}movs r4,#{STANDARD};movs r5,#0;cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{EVR_ROWS - 1};it hi;movhi r4,#{STANDARD};
        ldr r5,[r0,#{GYROFLOW_OFFSET}];cmp r5,#1;it hi;movhi r5,#0;
        done:orr r0,r4,r5,lsl #8;pop {{r4,r5,pc}};'''
    plan.gyro_choice = f['gyro_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['gyro_evr_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=LABELS[STANDARD], rows=list(LABELS),
        gyroflow_offset=extension['state_offset'] + GYROFLOW_OFFSET,
        settings_file='WL-GYRO.CFG', choice=hex(f['gyro_choice'] | 1),
        restore_policy='First ensure(): custom menu, photo trigger, or the stabilizer asking from the IMU task',
        physical_verified=False)
