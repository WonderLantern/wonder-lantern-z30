# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""The shutter sound's settings page (menu/page.py). Its state is the head of the menu state
block itself, and errors go through the block's RESULT, which the popup turns into a message."""
from ..menu.layout import (BUSY, ENABLED, ENABLED_VALUE_SLOT, HALF_BUFFER, LENGTH, PENDING, RESULT, SELECTED,
                           SOUND_GROUP_INDEX, SOUND_GROUP_TITLE_SLOT, VOLUME, VOLUME_LEVELS)
from ..menu.page import SET_FOCUS, SHOW_PAGE, ListPage, Pick, Row
from ...assembly import constant as c, invoke as n
from ...sound_wav import SHOT_SLOTS, SOUND_SLOTS

PAGE_INDEX = SOUND_GROUP_INDEX
FILES = tuple(SOUND_SLOTS[key].name for key in SHOT_SLOTS)
LEVELS = tuple(sorted(VOLUME_LEVELS))
# The stored code counts from 100% (VOLUME_LEVELS), the list from the quietest: both go round.
SHIFT = LEVELS.index(VOLUME_LEVELS[0])
if any(LEVELS[(code + SHIFT) % len(LEVELS)] != level for code, level in enumerate(VOLUME_LEVELS)):
    raise ValueError('The volume codes must be the sorted levels, rotated')
_rotate = lambda reg, by: f'adds {reg},#{by};cmp {reg},#{len(LEVELS)};it hs;subhs {reg},#{len(LEVELS)};'
VOLUMES = tuple(f'{level}%' for level in LEVELS)
HALF_CHOICES = ('OFF', SOUND_SLOTS['half'].name, *FILES)
PAGE = ListPage(
    'sound', PAGE_INDEX, 'Shutter sound',
    [Pick('Full press', ('OFF', 'ON'), field=ENABLED, name='enabled'),
     Pick('Sound file', FILES, field=SELECTED, name='file'),
     Row('Preview sound'), Row('Reload sound'),
     Pick('Volume', VOLUMES, default=SHIFT, name='volume',
          load=f'ldr r1,[r0,#{VOLUME}];cmp r1,#{len(LEVELS) - 1};it hi;movhi r1,#0;' + _rotate('r1', SHIFT)),
     Pick('Half press (Exp.)', HALF_CHOICES, name='half',
          load=f'ldr r1,[r0,#{HALF_BUFFER}];cmp r1,#0;it ne;ldrne r1,[r1,#{ENABLED}];'
               f'cmp r1,#{len(HALF_CHOICES) - 1};it hi;movhi r1,#0;'),
     Row('Preview half'),
     Pick('Half volume', VOLUMES, default=SHIFT, name='half_volume',
          load=f'ldr r1,[r0,#{HALF_BUFFER}];cmp r1,#0;it ne;ldrne r1,[r1,#{VOLUME}];'
               f'cmp r1,#{len(VOLUME_LEVELS) - 1};it hi;movhi r1,#0;' + _rotate('r1', SHIFT))],
    slots=(SOUND_GROUP_TITLE_SLOT, ENABLED_VALUE_SLOT), state='get', wide=True)


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(plan, f)
    call = lambda name: n(f[name])
    clear = f'movs r0,#0;str r0,[r6,#{RESULT}];'
    # After a plain row: the error popup, or the page again (the file name follows a reload).
    shown = f'''ldr r0,[r6,#{RESULT}];cmp r0,#0;bne failed;{call('sound_page_labels')}
        movs r0,#2;{c('r1', PAGE_INDEX)}{n(SHOW_PAGE)}
        mov r0,r4;PAGE_IDS;ldr r1,[r1,r5,lsl #2];{n(SET_FOCUS)}'''
    rows = {
        0: dict(store=f'''{clear}cmp r4,#0;beq snd_off;ldr r0,[r6,#{LENGTH}];cmp r0,#0;bne snd_on;
            ldr r0,[r6,#{SELECTED}];{call('load')}cmp r0,#1;bne snd_done;
            snd_on:movs r0,#1;str r0,[r6,#{ENABLED}];b snd_done;
            snd_off:movs r0,#0;str r0,[r6,#{ENABLED}];str r0,[r6,#{PENDING}];snd_done:'''),
        # No sound loaded: the row says None, whichever file is chosen.
        1: dict(store=f"{clear}mov r0,r4;{call('load')}",
                value=f"{call('get')}cmp r0,#0;beq snd_none;ldr r0,[r0,#{LENGTH}];cmp r0,#0;bne snd_file;"
                      f"snd_none:{c('r0', resources.alloc('None'))}b put;snd_file:"),
        2: dict(action=f'''{clear}ldr r0,[r6,#{LENGTH}];cmp r0,#0;beq no_file;
            ldr r0,[r6,#{BUSY}];cmp r0,#0;bne busy;
            {c('r0', 0x188C)}{n(0x101993DE)}cmp r0,#0;bne busy;
            {c('r0', 0xC1885A50)}ldrb r0,[r0];cmp r0,#0;bne busy;
            add r0,r6,#{BUSY};movs r1,#0;movs r2,#2;{call('cas')}cmp r0,#1;bne busy;
            mov r0,r6;{call('start')}b shown;
            no_file:movs r0,#1;str r0,[r6,#{RESULT}];b shown;
            busy:movs r0,#5;str r0,[r6,#{RESULT}];
            shown:{shown}b done;
            failed:mov r0,r4;{call('show_error')}'''),
        3: dict(action=f"{clear}ldr r0,[r6,#{SELECTED}];{call('load')}b shown;"),
        4: dict(store=f"{_rotate('r4', len(LEVELS) - SHIFT)}ldr r7,[r6,#{VOLUME}];str r4,[r6,#{VOLUME}];{clear}"
                      f"{call('rescale')}cmp r0,#1;beq snd_scaled;str r7,[r6,#{VOLUME}];snd_scaled:"),
        5: dict(store=f"{clear}mov r0,r4;mov r1,r6;{call('half_select')}"),
        6: dict(action=f"{clear}mov r0,r6;{call('half_preview')}b shown;"),
        7: dict(store=f"""{clear}mov r0,r6;{call('half_alloc')}cmp r0,#0;beq half_done;
            {_rotate('r4', len(LEVELS) - SHIFT)}ldr r7,[r0,#{VOLUME}];str r4,[r0,#{VOLUME}];
            {call('rescale_buffer')}cmp r0,#1;beq half_done;
            ldr r0,[r6,#{HALF_BUFFER}];str r7,[r0,#{VOLUME}];half_done:""")}
    # A choice that could not be applied (RESULT) is not saved.
    write = f"ldr r0,[r6,#{RESULT}];cmp r0,#0;bne snd_failed;{call('save_settings')}b snd_saved;snd_failed:movs r0,#0;snd_saved:"
    # The parent row summarizes both sounds, even with silent photography off.
    summary = f"""{call('get')}cbz r0,summary_done;ldr r1,[r0,#{HALF_BUFFER}];cbz r1,summary_done;
        ldr r1,[r1,#{ENABLED}];orrs r4,r1;
        summary_done:cmp r4,#0;beq summary_off;{c('r0', resources.alloc('ON'))}b summary_put;
        summary_off:{c('r0', resources.alloc('OFF'))}summary_put:"""
    return PAGE.prepare(plan, f, resources, allocation_size, sizes, rows=rows, write=write, summary=summary,
                        before_open=f'movs r1,#0;str r1,[r0,#{RESULT}];')


def finish(plan, f, extension, identifiers):
    PAGE.finish(plan, f, extension, identifiers)
