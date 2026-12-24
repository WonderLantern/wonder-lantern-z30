# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Date stamp page: pick a format, cycle the color, or toggle the glow; all remembered on the SD card.

Row numbers equal the saved mode values, so records written before the extra
formats existed still restore the same choice. Color and glow share the style word.
"""
from ..menu.page import ListPage, Option, Pick, Save, own_slots
from ...host.date_stamp import COLORS, FORMATS, GLOW_FLAG, STYLE_MAX
from .date_stamp import COLOR_FIELD

PAGE_INDEX = 964
FORMAT_LABELS = ('OFF', 'Y M D', 'Y M D H:M', 'M D Y', 'D M Y', 'D H:M')
COLOR_LABELS = ('Orange', 'Red', 'Yellow', 'White')
COLOR_ROW = len(FORMAT_LABELS)
GLOW_ROW = COLOR_ROW + 1
MAGIC = 0x31544457  # WDT1
if len(FORMAT_LABELS) != len(FORMATS) + 1 or len(COLOR_LABELS) != len(COLORS):
    raise ValueError('Date stamp labels must match its styles')
# Color and Glow are two parts of one style word.
_STYLE = lambda reg, base: f'ldr {reg},[{base},#{COLOR_FIELD}];cmp {reg},#{STYLE_MAX};it hi;movhi {reg},#0;'
PAGE = ListPage('stamp', PAGE_INDEX, 'Date stamp', [
    *map(Option, FORMAT_LABELS),
    Pick('Color', COLOR_LABELS, name='color', load=_STYLE('r1', 'r0') + f'and r1,r1,#{GLOW_FLAG - 1};',
         store=_STYLE('r1', 'r6') + f'and r1,r1,#{GLOW_FLAG};orr r1,r1,r4;str r1,[r6,#{COLOR_FIELD}];'),
    Pick('Glow', ('OFF', 'ON'), name='glow',
         load=_STYLE('r1', 'r0') + f'tst r1,#{GLOW_FLAG};ite ne;movne r1,#1;moveq r1,#0;',
         store=_STYLE('r1', 'r6') + f'bic r1,r1,#{GLOW_FLAG};cmp r4,#0;it ne;orrne r1,r1,#{GLOW_FLAG};str r1,[r6,#{COLOR_FIELD}];'),
], slots=own_slots('stamp'), save=Save(MAGIC, 'WL-STAMP.CFG', enabled=COLOR_FIELD, enabled_max=STYLE_MAX,
                                       options=dict(restore_enabled=True)))
prepare = PAGE.prepare


def finish(plan, f, extension, identifiers):
    plan.features['date_stamp_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0,
        color_offset=extension['state_offset'] + COLOR_FIELD,
        settings_file='WL-STAMP.CFG', modes=list(FORMAT_LABELS), colors=list(COLOR_LABELS),
        color_row=COLOR_ROW, glow_row=GLOW_ROW, glow_flag=GLOW_FLAG,
        restore_policy='First direct-row open, custom-menu entry or shutter event after power-on; OFF before that',
        physical_verified=False)
