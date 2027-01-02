# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Custom electronic shutter sound from SD WAV files, as a part of the menu framework.

The sound brings its settings page (sound/ui.py), its state (the WAV and PCM buffers), WL.CFG and the stock audio hooks
(shot, config, data). menu_framework.add(..., sound=True) plugs it in; the
framework itself no longer depends on it.
"""
import struct

from ...sound_wav import SHOT_SLOTS, SOUND_SLOTS
from ..menu.layout import *
from ..menu import framework as menu_framework
from . import half_press

# Function slots the sound owns (the framework allocates them in SLOT_ORDER).
SIZES = {'validate': 384, 'convert': 192, 'load': 64, 'start': 48, 'stop': 192, 'trigger': 384,
         'complete': 384, 'config': 320, 'data': 320, 'shot': 192,
         'save_settings': 640, 'restore_settings': 640, 'settings_close': 128, 'rescale': 48,
         'load_buffer': 1024, 'rescale_buffer': 352, 'queue': 448, **half_press.SIZES}
# Messages of the error popup by RESULT code (menu/framework.py ERROR_KEYS).
TEXTS = dict(missing='File not found', read='Read failed', invalid='Invalid WAV', close='Close failed',
             busy='Sound busy', queue='Play failed', audio='Audio failed')
CARD_PATHS = [SOUND_SLOTS[key].as_posix() for key in SHOT_SLOTS]
HALF_PATH = SOUND_SLOTS['half'].as_posix()


def prepare(plan):
    """The table of the card paths (`load` takes its index)."""
    paths = [plan.alloc(('A:\\' + path.replace('/', '\\')).encode() + b'\0')
             for path in CARD_PATHS + [HALF_PATH]]
    return plan.alloc(struct.pack(f'<{len(paths)}I', *paths))


def code(plan, f, path_table, anchor_table):
    from .audio import audio_code
    from .settings import settings_code
    clips = None
    if hasattr(plan, 'burst_sound'):
        from .burst import install
        clips = install(plan, f)
    codes = audio_code(f, path_table, anchor_table, clips)
    half_press.install(plan, f)
    codes.update(half_press.code(f, getattr(plan, 'card', False)))
    config_path = plan.alloc(b'A:\\WL-SOUND.CFG\0')
    codes.update(settings_code(f, config_path, extra_offset=VOLUME, extra_max=len(VOLUME_LEVELS) - 1))
    return codes


def report():
    return {'sound_settings_page': SOUND_GROUP_INDEX,
            'default_enabled': False,
            'settings_persistence': 'Z30/WL.CFG (legacy WL-SOUND.CFG); restore at startup',
            'half_press': dict(experimental=True, default_enabled=False, camera_verified=False,
                               physical_switch_hook=hex(half_press.SITE), af_result_hook=hex(half_press.AF_SITE),
                               af_request_hook=hex(half_press.REQUEST_SITE), request_lead_ms=half_press.REQUEST_LEAD_MS,
                               speaker_wait_ms=half_press.SPEAKER_WAIT_MS, tick='half_tick',
                               paths=[HALF_PATH, *CARD_PATHS], persistence='WLS1 word 4: choice | volume << 8'),
            'sample_format': '8 kHz, mono, signed 16-bit, canonical 44-byte WAV, <=1.08 seconds',
            'volume_levels': [f'{level}%' for level in VOLUME_LEVELS],
            'volume_persistence': 'third payload word of the WLS1 record; missing = 100%',
            'card_paths': CARD_PATHS, 'physical_menu_audio_verified': False}


def add(plan, **options):
    """The menu framework with the shutter sound (the historical entry point)."""
    return menu_framework.add(plan, sound=True, **options)
