# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Photo zebra page: switch, pattern and threshold of its own, apart from the movie settings.

Every row opens the shared choice picker. Saved in Z30/WL.CFG (tag WLZ1).
State after the 44-byte page object (16 bytes); all zero is the default:
  +0  switch (0 OFF, 1 ON); the Fn key flips it too (fn_zebra.py)
  +4  settings fd
  +8  pattern (0 stock pattern 1, 1 stock pattern 2)
  +12 threshold: stock index XOR 1, so that 0 (also what records written before this
      setting restore) is index 1 = 248, the stock default
"""
from ...assembly import invoke as n
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 963
SWITCH_ROW, PATTERN_ROW, THRESHOLD_ROW = range(3)
MAGIC = 0x315A4C57  # WLZ1
PATTERN_FIELD, THRESHOLD_FIELD = 8, 12
PATTERNS = ('Pattern 1', 'Pattern 2')
THRESHOLDS = ('255', '248', '235', '224', '213', '202', '191', '180')   # stock order
THRESHOLD_XOR = 1
PAGE = ListPage('zebra', PAGE_INDEX, 'Photo zebra', [
    Pick('Photo zebra', ('OFF', 'ON'), name='switch'),
    Pick('Pattern', PATTERNS, field=PATTERN_FIELD, name='pattern'),
    Pick('Threshold', THRESHOLDS, field=THRESHOLD_FIELD, xor=THRESHOLD_XOR, default=THRESHOLD_XOR, name='threshold'),
], slots=own_slots('zebra'), save=Save(MAGIC, 'WL-ZEBRA.CFG', enabled=PATTERN_FIELD, enabled_max=len(PATTERNS) - 1,
    options=dict(restore_enabled=True, extra_offset=THRESHOLD_FIELD, extra_max=len(THRESHOLDS) - 1)))


def prepare(plan, f, resources, allocation_size):
    """After the choice picker (menu/picker.py): the rows call picker_show."""
    sizes = PAGE.reserve(plan, f, dict(zebra_commit=192))
    call = lambda name: n(f[name])
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes, write=call('zebra_commit'))
    # Notify the native pattern dependency and put the movie pattern back: the effective
    # pattern (zebra.py) is derived again on menu return. Then save.
    page['codes']['zebra_commit'] = f'''push {{r4,lr}};
        movw r0,#0x1182;{n(0x10465984)}mov r4,r0;cmp r4,#2;bhi save;
        movw r0,#0x1182;movs r1,#0;cmp r4,#0;it eq;moveq r1,#1;{n(0x10465990)}
        movw r0,#0x1182;mov r1,r4;{n(0x10465990)}
        save:{call('zebra_save')}pop {{r4,pc}};'''
    return page


def finish(plan, f, extension, identifiers):
    plan.features['photo_zebra_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0, settings_file='WL-ZEBRA.CFG',
        pattern_offset=extension['state_offset'] + PATTERN_FIELD,
        threshold_offset=extension['state_offset'] + THRESHOLD_FIELD,
        patterns=list(PATTERNS), thresholds=list(THRESHOLDS), default_pattern=0, default_threshold=1,
        restore_policy='First custom-menu initialization; OFF before initialization', physical_verified=False)
