# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Private sound page and state contracts; no Camera Status UI is included."""
from .slots import BLOCKS

STATE_ANCHOR = 0xC1832D24  # Unused page-0 RAM pointer anchors sound state.
SETUP_OBJECT = 0xC1837160
SETUP_META_SOURCE = 0x11FF71AC
PAGE_INDEX = 955
# The sound's file and switch pages of earlier builds; their numbers and state stay reserved
# (the SD module host's layout, modules/files.py, counts on them).
FILES_INDEX = PAGE_INDEX + 1
SWITCH_INDEX = PAGE_INDEX + 2
PAGE_OFFSET = 64
WAV_OFFSET = 128
PCM_OFFSET = 17472
MAX_DATA = 17280
STATE_SIZE = PCM_OFFSET + MAX_DATA * 12
FILES_OFFSET = STATE_SIZE
SWITCH_OFFSET = STATE_SIZE + 44
NEW_SIZE = STATE_SIZE + 88
POPUP_INDEX = 959
POPUP_ID = 0x23F8
POPUP_OFFSET = NEW_SIZE
NEW_SIZE += 44
CONFIG_MAGIC = 0x31534C57  # WLS1, versioned SD configuration.
MAGIC = 0x5A33534E
BUSY, ENABLED, LENGTH, SELECTED, PENDING, RESULT = 32, 36, 40, 44, 48, 52
# The word between the 44-byte root page and the WAV fd points to an optional
# second, aligned sound buffer. Only the main block owns BUSY, PENDING and RESULT.
HALF_BUFFER = PAGE_OFFSET + 44
SETTINGS_FD = 116
# Volume code (index into VOLUME_LEVELS; 0 = 100%, so zeroed state and old records keep
# full volume) and whether the WAV buffer holds the file the PCM was converted from.
VOLUME, WAV_READY = 120, 124
VOLUME_LEVELS = (100, 150, 200, 25, 50, 75)   # percent, by stored code
SUCCESS = 0x04370080
ENTRY_ID = 0x2333
SOUND_GROUP_INDEX = 962
SOUND_GROUP_TITLE_SLOT = BLOCKS['sound_group'][0]
# Row order of the fixed label table; ROOT_LABEL_SLOT..POPUP_OK_SLOT stay contiguous.
ENTRY_SLOT = BLOCKS['sound'][0]
TITLE_SLOT = ENTRY_SLOT + 1
ROOT_LABEL_SLOT = ENTRY_SLOT + 2
ENABLED_VALUE_SLOT = ENTRY_SLOT + 15
EMPTY_SLOT = ENTRY_SLOT + 17
ROOT_BLANK_OBJECT = 0xA1A        # menu tab root: empty text widget over the back button area
CURRENT_SLOT = ENTRY_SLOT + 18
POPUP_BODY_SLOT = ENTRY_SLOT + 26
POPUP_OK_SLOT = ENTRY_SLOT + 27
# Native list geometry: rows start below the title and an eighth row is the last that fits.
ROW_TOP, ROW_PITCH, MAX_ROWS = 62, 52, 8
# The custom menu still owns each feature page. Preserve the existing
# direct rows at the head of each group.
NATIVE_MENUS = (
    ('photo', 0xC18333D8, 34, (
        'aspect', 'zebra', 'portrait', 'stamp', 'trk3d', 'afcol', 'aftrk', 'mfassist', 'birdv1',
        'facev2', 'flock', 'jumpcf', 'nef', 'precap', 'live',
        'plut', 'plutst', 'fastlut', 'np3', 'soft', 'skin', 'grain', 'modelook', 'shield', 'trkrec',
    )),
    ('movie', 0xC1834FDC, 26, ('bitrate', 'tonemode')),
    ('setup', SETUP_OBJECT, 38, ('cdisp', 'level', 'star', 'rednight', 'isodbl', 'sound', 'netpr')),
)
