# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Portrait skin softening page (OFF / Low / Mid / Strong), saved in Z30/WL.CFG (tag WLK1).

State after the 44-byte page object (160 bytes, 40 words):
  +0 level (0 OFF, 1 Low, 2 Mid, 3 Strong)
  +4 settings fd
  +8 unused
  +12..156 runtime diagnostics, live face latch and shot cache (modules/skin_soften/skin_soften.c).
"""
from ...host.skin_soften import LEVELS
from ..menu.page import ListPage, Option, Save
from ..menu.slots import BLOCKS

PAGE_INDEX = 984   # 983 soft focus
MAGIC = 0x314B4C57  # WLK1
STATE_BYTES = 160
PAGE = ListPage('skin', PAGE_INDEX, 'Skin softening', map(Option, LEVELS),
                slots=(BLOCKS['skin_root'][0], BLOCKS['skin_value'][0]),
                save=Save(MAGIC, 'WL-SKIN.CFG'), state_bytes=STATE_BYTES)
prepare = PAGE.prepare


def finish(plan, f, extension, identifiers):
    plan.features['skin_soften_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0, settings_file='Z30/WL.CFG (tag WLK1)',
        levels=list(LEVELS), physical_verified=False)
