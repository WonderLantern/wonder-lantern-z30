# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Soft focus page (White Mist / Black Mist, Low / Mid / Strong), saved in Z30/WL.CFG (tag WLS2).

Rows: Style (OFF / White Mist / Black Mist) and Strength (Low / Mid / Strong)
open the shared choice picker subpage (stock ON/OFF list style).
State after the 44-byte page object (64 bytes, 16 words):
  +0 style (0 OFF, 1 White Mist, 2 Black Mist)
  +4 settings fd
  +8 level (0 Low, 1 Mid, 2 Strong)
  +12..60 runtime diagnostics written by modules/soft_focus/soft_focus.c.
"""
from ...host.soft_focus import LEVELS, STYLES
from ..menu.page import ListPage, Pick, Save
from ..menu.slots import BLOCKS

PAGE_INDEX = 983   # 981 level type, 982 ISO double click
MAGIC = 0x32534C57  # WLS2 (WLS1 belongs to shutter sound)
LEVEL_FIELD = 8
STATE_BYTES = 64
PAGE = ListPage('soft', PAGE_INDEX, 'Soft focus', [
    Pick('Style', STYLES, name='style'),
    Pick('Strength', LEVELS, field=LEVEL_FIELD, default=1, name='level'),
], slots=(BLOCKS['soft_root'][0], BLOCKS['soft_value'][0]), state_bytes=STATE_BYTES,
    save=Save(MAGIC, 'WL-SOFT.CFG', enabled=LEVEL_FIELD, enabled_max=len(LEVELS) - 1,
              options=dict(restore_enabled=True, legacy_magic=0x31534C57)))
prepare = PAGE.prepare


def finish(plan, f, extension, identifiers):
    plan.features['soft_focus_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0,
        level_offset=extension['state_offset'] + LEVEL_FIELD,
        settings_file='Z30/WL.CFG (tag WLS2)', styles=list(STYLES), levels=list(LEVELS),
        rows=['Style', 'Strength'], physical_verified=False)
