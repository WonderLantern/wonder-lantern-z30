# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""AF frame colour switch (Enable / Disable), a row in the photo shooting menu,
saved to WL-AFCOL.CFG. Row 0 (Enable) is what a fresh state holds, so a camera
without the file keeps the new colours (v51; v38-v50 had no switch).

The stock style table 0x107277B0 stays untouched; the edited copy (af_frame_colour.EDITS)
lives in the owned tail. The stock lookup 0x1039C930 loads the table address with
`ldr r1,[pc,#0x248]` at 0x1039CAEA and indexes it with the next two instructions;
those 10 bytes jump to afcol_table, which asks afcol_choice (ensure + saved value),
picks the stock or the edited table, runs the two displaced adds, repeats the
displaced `cmp.w ip,#5` from 0x1039CAE4 (its flags are used at 0x1039CB04 and the
call clobbers them) and returns to 0x1039CAF4.
"""
import struct
from ...assembly import constant as c, invoke as n, jump
from ..menu.page import ListPage, Option, Save, own_slots
from . import af_frame_colour as fc

PAGE_INDEX = 969   # 965 portrait, 966 NEF compression, 967 gyro e-VR, 968 3D tracking
ENABLE, DISABLE = 0, 1
LABELS = ('Enable', 'Disable')
MAGIC = 0x31434657  # WFC1
PAGE = ListPage('afcol', PAGE_INDEX, 'AF frame colour', map(Option, LABELS), choice='late',
                slots=own_slots('afcol'), save=Save(MAGIC, 'WL-AFCOL.CFG'))
LOOKUP_SITE = 0x1039CAEA
LOOKUP_EXPECTED = bytes.fromhex('92 49 02 eb 42 03 03 eb c2 02')   # ldr r1,[pc,#0x248]; add.w r3,r2,r2,lsl #1; add.w r2,r3,r2,lsl #3
# the literal that ldr reads (thumb ldr literal: Align(pc + 4, 4) + imm8 * 4) must be the stock table
LOOKUP_LITERAL = ((LOOKUP_SITE + 4) & ~3) + LOOKUP_EXPECTED[0] * 4   # 0x1039CD34
LOOKUP_RETURN = 0x1039CAF4
TABLE_BYTES = 29 * fc.COLUMNS * 2


def edited_table(stock):
    table = bytearray(stock)
    for row, column, before, after in fc.EDITS:
        at = (row * fc.COLUMNS + column) * 2
        if struct.unpack_from('<H', table, at)[0] != before:
            raise ValueError(f'Unexpected AF frame style at row {row} column {column}')
        struct.pack_into('<H', table, at, after)
    return bytes(table)


def prepare(plan, f, resources, allocation_size):
    if plan.image.read(LOOKUP_SITE, len(LOOKUP_EXPECTED)) != LOOKUP_EXPECTED:
        raise ValueError('Unexpected AF frame style lookup')
    if struct.unpack('<I', plan.image.read(LOOKUP_LITERAL, 4))[0] != fc.TABLE:
        raise ValueError(f'AF frame style lookup does not load {fc.TABLE:#x}')
    table = plan.alloc(edited_table(plan.image.read(fc.TABLE, TABLE_BYTES)))
    page = PAGE.prepare(plan, f, resources, allocation_size, PAGE.reserve(plan, f, dict(afcol_table=96)))
    codes, call = page['codes'], lambda name: n(f[name])
    # table lookup: r0 output struct, r2 state code, ip column must survive
    codes['afcol_table'] = f'''push {{r0,r2,r12,lr}};{call('afcol_choice')}cmp r0,#{ENABLE};
        {c('r1',fc.TABLE)}bne stock;{c('r1',table)}stock:pop {{r0,r2,r12,lr}};
        add.w r3,r2,r2,lsl #1;add.w r2,r3,r2,lsl #3;cmp.w r12,#5;
        ldr.w pc,={LOOKUP_RETURN | 1};'''
    plan.edit(LOOKUP_SITE, jump(LOOKUP_SITE, f['afcol_table'], len(LOOKUP_EXPECTED)),
              'AF frame colour: pick the stock or the edited style table', LOOKUP_EXPECTED)
    plan.afcol_choice = f['afcol_choice']
    return dict(page, table=table)


def finish(plan, f, extension, identifiers):
    plan.features['af_frame_colour_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='enable', settings_file='WL-AFCOL.CFG',
        selections={'0': 'enable (EXPEED 7 style colours)', '1': 'disable (stock)'},
        table=hex(extension['table']), lookup=hex(LOOKUP_SITE),
        restore_policy='Restored on first use from any task (afcol_choice runs ensure); Enable without state')
