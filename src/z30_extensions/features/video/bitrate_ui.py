# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Owned bitrate selector and versioned SD preferences for native movie records."""
import struct
from ...assembly import constant as c, invoke as n, jump
from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 960
MAGIC = 0x31424C57  # WLB1: magic, profile, reserved zero, complemented XOR.
PROFILES = ('Stock', 'Balanced', 'High quality')
BALANCED_MBPS = {
    '4K 30p HIGH': (168, 140), '4K 25p HIGH': (168, 140),
    '4K 24p HIGH': (168, 140),
    '1080 60p HIGH': (84, 70), '1080 50p HIGH': (84, 70),
    '1080 30p HIGH': (48, 40), '1080 25p HIGH': (48, 40),
    '1080 24p HIGH': (48, 40),
}
PAGE = ListPage('bitrate', PAGE_INDEX, 'Video bitrate', map(Option, PROFILES), default=2,
                slots=own_slots('video'), save=Save(MAGIC, 'WL-VIDEO.CFG'))


def prepare(plan, f, resources, allocation_size):
    from .bitrate import MODE_TABLE, RECORD, RATES, RECORDS, BITRATES_MBPS, rates
    tables = bytearray()
    for overrides in ({}, BALANCED_MBPS, BITRATES_MBPS):
        pairs = [plan.image.read(MODE_TABLE + i*RECORD + RATES, 8) for i in range(30)]
        for mode, pair in overrides.items():
            if not 0 < pair[1] <= pair[0] <= 400:
                raise ValueError('Bitrate profile exceeds encoder range')
            pairs[RECORDS[mode]] = rates(pair)
        tables.extend(b''.join(pairs))
    pairs_address = plan.alloc(tables)
    page = PAGE.prepare(plan, f, resources, allocation_size, PAGE.reserve(plan, f, dict(bitrate_copy=320)))
    codes, state_offset, call = page['codes'], page['state_offset'], lambda name: n(f[name])
    # Reproduce the native record getter, then replace only the two rate words.
    # Width, height, timing and GOP come from the native table unchanged.
    # In card builds, menu_framework's on_load_first already runs ensure() on the IMU task;
    # never trigger blocking SD card restore from this stock movie-config getter.
    state_lookup = call('get') if getattr(plan, 'card', False) else call('ensure')
    codes['bitrate_copy'] = f'''push {{r3-r7,lr}};mov r4,r1;mov r1,sp;{n(0x1035566c)}
        ldrb r5,[sp];movs r2,#28;{c('r1',MODE_TABLE)}mul r0,r5,r2;add r1,r0;
        mov r0,r4;{n(0x10199bdc,thumb=False)}
        {state_lookup}movs r6,#2;cmp r0,#0;beq choose;
        {c('r1',state_offset)}ldr r6,[r0,r1];cmp r6,#2;it hi;movhi r6,#2;
        choose:cmp r5,#29;bhi done;movs r0,#240;mul r0,r6,r0;
        {c('r1',pairs_address)}add r1,r0;add r1,r1,r5,lsl #3;
        ldr r0,[r1];ldr r2,[r1,#4];str r0,[r4,#20];str r2,[r4,#24];
        done:mov r0,r4;pop {{r3-r7,pc}};'''
    expected = bytes.fromhex('38b50c466946fff787ff')
    actual = plan.image.read(0x10355754,10)
    # Exact digest binding is supplemented by a displaced-window guard.
    if actual != expected:
        raise ValueError(f'Unexpected movie record getter: {actual.hex()}')
    plan.edit(0x10355754,jump(0x10355754,f['bitrate_copy'],10),'Runtime bitrate record getter',expected)
    return dict(page, table=pairs_address)


def finish(plan, f, extension, identifiers):
    plan.features['bitrate_profiles'] = dict(
        PAGE.finish(plan, f, extension, identifiers), names=list(PROFILES), default=2, balanced_mbps=BALANCED_MBPS,
        rates_table=hex(extension['table']), settings_file='WL-VIDEO.CFG',
        record_getter='0x10355754',scope='Selected profile is copied to subsequent native movie configurations; no active encoder writes',
        physical_verified=False)
