# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Custom electronic shutter sound from SD WAV files, as a part of the menu framework.

The sound brings its settings page (sound/ui.py), its state (the WAV and PCM buffers), WL-SOUND.CFG and the stock audio hooks
(shot, config, data). menu_framework.add(..., sound=True) plugs it in; the
framework itself no longer depends on it.
"""
import struct

from ..menu.layout import *
from ..menu import framework as menu_framework

# Function slots the sound owns (the framework allocates them in SLOT_ORDER).
SIZES = {'validate': 384, 'convert': 192, 'load': 1024, 'start': 448, 'stop': 192, 'trigger': 384,
         'complete': 384, 'config': 320, 'data': 320, 'shot': 192,
         'save_settings': 640, 'restore_settings': 640, 'settings_close': 128, 'rescale': 320}
# Messages of the error popup by RESULT code (menu/framework.py ERROR_KEYS).
TEXTS = dict(missing='File not found', read='Read failed', invalid='Invalid WAV', close='Close failed',
             busy='Sound busy', queue='Play failed', audio='Audio failed')
CARD_PATHS = ['SHUTTER.WAV'] + [f'SHUTTER/{i}.WAV' for i in range(1, 5)]


def prepare(plan):
    """The table of the card paths (`load` takes its index)."""
    paths = [plan.alloc(path.encode() + b'\0') for path in ['A:\\SHUTTER.WAV'] + [f'A:\\SHUTTER\\{i}.WAV' for i in range(1, 5)]]
    return plan.alloc(struct.pack('<5I', *paths))


def code(plan, f, path_table, anchor_table):
    from .audio import audio_code
    from .settings import settings_code
    codes = audio_code(f, path_table, anchor_table)
    config_path = plan.alloc(b'A:\\WL-SOUND.CFG\0')
    codes.update(settings_code(f, config_path, extra_offset=VOLUME, extra_max=len(VOLUME_LEVELS) - 1))
    return codes


def report():
    return {'sound_settings_page': SOUND_GROUP_INDEX,
            'default_enabled': False,
            'settings_persistence': 'SD WL-SOUND.CFG; restore on first menu entry or photo trigger',
            'sample_format': '8 kHz, mono, signed 16-bit, canonical 44-byte WAV, <=1.08 seconds',
            'volume_levels': [f'{level}%' for level in VOLUME_LEVELS],
            'volume_persistence': 'third payload word of the WLS1 record; missing = 100%',
            'card_paths': CARD_PATHS, 'physical_menu_audio_verified': False}


def add(plan, **options):
    """The menu framework with the shutter sound (the historical entry point)."""
    return menu_framework.add(plan, sound=True, **options)
