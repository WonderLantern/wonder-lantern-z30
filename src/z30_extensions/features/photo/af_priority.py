# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Experimental: raise the continuous-AF task priorities (2026-11-28, docs/af-tracker.md v62).

The RTOS task table (EG 0x1206AC78, docs/firmware-research-2026-11-28.md; lower number =
more urgent) runs the AF-C loop CONTAF at 24 and the AF area task AF_AREA at 18, below the
subject detection workers (CVSTLV00..33, CVP*, 16) that share core 2 with them: while
detection is busy the AF-C cycle can wait for them. This build moves both to 15, above the
detection workers and the phase-detection tasks (PDAF / LVDAFC / LVDAFI 16), still below
the live-view pipeline (10..13) and AFSVC (12). Only the boot-time table changes, so it
needs a flashed EG. The research recording (build_af_log.py --module trk) counts AF-C
cycles a second to compare with and without it.
"""
from ..connect.net_priority import entries

# name: (stock priority, new priority)
CHANGES = {'CONTAF': (24, 15), 'AF_AREA': (18, 15)}


def add(plan):
    if getattr(plan, 'card', False):
        raise ValueError('af-priority changes the boot-time task table: build a flashed EG, not a card patch')
    import struct
    table = entries(plan.image)
    for name, (stock, new) in CHANGES.items():
        a, prio = table[name]
        if prio != stock:
            raise ValueError(f'{name}: priority {prio}, expected {stock}')
        plan.edit(a + 4, struct.pack('<I', new), f'af-priority {name}', struct.pack('<I', stock))
    plan.features['af_priority'] = dict(changes={k: list(v) for k, v in CHANGES.items()},
                                        experimental=True, camera_verified=False)
