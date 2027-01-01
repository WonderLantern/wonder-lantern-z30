# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Independent AI bird focus mode (OFF / Animal+Bird / Bird only), saved in Z30/WL.CFG (tag WLB2).

Appears both in the stock Photo Shooting Menu (direct row) and in Extensions > Focus & display.
birdv1_choice returns:
  0 = OFF (stock)
  1 = Animal+Bird (enhance animal detection 0x92C0 with BirdNet b7m + BirdEyeNet be24)
  2 = Bird only (dedicated bird AF mode: lock bird head + eye on both 0x9100 and 0x92C0)
"""

from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 1001
OFF, ANIMAL_ADD, BIRD_ONLY = range(3)
LABELS = ('OFF', 'Animal+Bird', 'Bird only')
DEFAULT = OFF
MAGIC = 0x32424C57  # WLB2 (WLB1 belongs to video bitrate)
PAGE = ListPage(
    'birdv1',
    PAGE_INDEX,
    'AI bird AF',
    map(Option, LABELS),
    choice='late',
    slots=own_slots('birdv1'),
    save=Save(MAGIC, 'WL-BIRD.CFG', options=dict(legacy_magic=0x31424C57)),
)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.birdv1_choice = f['birdv1_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['bird_v1_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        default='OFF',
        settings_file='Z30/WL.CFG (tag WLB2)',
        selections={'0': 'OFF (stock)', '1': 'Animal+Bird (0x92C0)', '2': 'Bird only (0x9100 + 0x92C0)'},
        restore_policy='Restored lazily after UI starts (choice=late); OFF without state',
    )
