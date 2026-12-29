# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Built-in FaceNetV2 + EyeNet toggle (OFF / ON), a row of the Photo category,
saved in Z30/WL.CFG (tag WLF2).

The saved value is the row flipped (value = row ^ 1), so a fresh state (value 0)
is ON. facev2_choice returns 0 for OFF and 1 for ON, read live on each whole-frame
detection command (0x9100).
"""

from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 1000
OFF, ON = range(2)
LABELS = ('OFF', 'ON')
DEFAULT = ON
MAGIC = 0x32464C57  # WLF2
PAGE = ListPage(
    'facev2',
    PAGE_INDEX,
    'AI face & eye',
    map(Option, LABELS),
    xor=1,
    choice='late',
    slots=own_slots('facev2'),
    save=Save(MAGIC, 'WL-FACE2.CFG'),
)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.facev2_choice = f['facev2_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['face_v2_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        default='ON',
        settings_file='Z30/WL.CFG (tag WLF2)',
        selections={'0': 'OFF (stock)', '1': 'ON (v2_9m + eye_e16)'},
        stored_value='row ^ 1, so a fresh state is ON',
        restore_policy='Restored lazily after UI starts (choice=late); ON without state',
    )
