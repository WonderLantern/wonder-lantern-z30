# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 966
MAGIC = 0x314E4C57
SELECTION_LOSSLESS, SELECTION_COMPRESSED, SELECTION_UNCOMPRESSED = 0, 1, 2
PAGE = ListPage('nef', PAGE_INDEX, 'NEF compression',
                [Option('Lossless'), Option('Compressed'), Option('Uncompressed')],
                slots=own_slots('nef'), save=Save(MAGIC, 'WL-NEF.CFG'))
OPTION_COUNT = PAGE.ROWS
prepare = PAGE.prepare


def finish(plan, f, extension, identifiers):
    plan.features['nef_compression_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=SELECTION_LOSSLESS, settings_file='WL-NEF.CFG',
        selections={'0': 'lossless compressed (stock)', '1': 'compressed', '2': 'uncompressed'},
        restore_policy='First custom-menu initialization; stock lossless before initialization',
        physical_verified=True)
