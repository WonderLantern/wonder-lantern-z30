# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Tone mode selector (SDR / HLG / N-Log), saved in Z30/WL.CFG (tag WTM1).

Follows Nikon EXPEED 7 (Z8 / Z9 / Zf / Z6 III / Z50 II) movie menu design:
a top-level "Tone mode" row offering SDR, HLG, and N-Log. Appears both in the
stock Movie Shooting Menu (direct row) and in Extensions > Video.

tonemode_get returns a pointer to the state block whose first word is:
  0 = SDR (stock)
  1 = HLG (ROM bundle 0x11801170, BT.2020)
  2 = N-Log (ROM bundle 0x11801130, BT.2020)
"""

from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 1002
SDR, HLG, NLOG = range(3)
LABELS = ('SDR', 'HLG', 'N-Log')
DEFAULT = SDR
MAGIC = 0x314D5457  # WTM1
PAGE = ListPage(
    'tonemode',
    PAGE_INDEX,
    'Tone mode',
    map(Option, LABELS),
    slots=own_slots('tonemode'),
    choice='late',
    save=Save(MAGIC, 'WL-TONE.CFG'),
)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.tonemode_get = f['tonemode_get']
    # Flash has no loader. Defer settings I/O until the UI is up, outside MIPU.
    if not plan.card:
        plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [f['tonemode_choice']]
    return page


def finish(plan, f, extension, identifiers):
    plan.features['tone_mode_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        default='SDR',
        settings_file='Z30/WL.CFG (tag WTM1)',
        selections={
            '0': 'SDR (stock)',
            '1': 'HLG (0x11801170, BT.2020)',
            '2': 'N-Log (0x11801130, BT.2020)',
        },
        restore_policy='Restored with settings on load; defaults to SDR without state',
    )
