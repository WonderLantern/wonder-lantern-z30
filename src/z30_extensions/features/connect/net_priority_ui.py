# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Network priority (v96, 2026-11-29): Default / High / Aggressive, saved to WL-NETPR.CFG;
applied by the IMU-task tick of features/connect/net_priority.py.

The stored value is the row (a fresh state, 0, is Default = stock). The page is always a
root row (menu/framework.py CATEGORIES 'net').
"""
from ..menu.page import ListPage, Option, Save
from ..menu.slots import BLOCKS

PAGE_INDEX = 980   # 978 Enhanced AF-C, 979 focus limit
LABELS = ('Default', 'High', 'Aggressive')
DEFAULT = 0
MAGIC = 0x3150454E  # NEP1
APPLIED = 12        # state word: the level the tick applied last, + 1 (0: never)
LAST_WINDOW = 16    # state word: the 2 s window the tick ran in last
PAGE = ListPage('netpr', PAGE_INDEX, 'Network priority', map(Option, LABELS), choice='ensure',
                slots=(BLOCKS['netpr_root'][0], BLOCKS['netpr_value'][0]),
                save=Save(MAGIC, 'WL-NETPR.CFG'), state_bytes=24)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.netpr_choice = f['netpr_choice']
    plan.netpr_get = f['netpr_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['net_priority_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='Default (stock)', settings_file='WL-NETPR.CFG',
        selections={'0': 'Default (stock 30..36)', '1': 'High (26..30)', '2': 'Aggressive (25..29)'})
