# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Auto ISO on / off by a double press of the body ISO button (v100, 2026-12-05,
docs/iso-double-click.md), photo and movie mode.

Input path (static, C 1.20): the shooting task takes each switch message out of its ring
(16 x 0x190-byte entries at 0xC2008EA0) with 0x102F1412(0); 0x102F0E38 decodes it. The
message has five words per switch group, group w at 4 + w * 0x14: +0 the switches that
are down, +8 the ones that changed. The ISO button is group 1, 0x20000000 (switch table
0x107267CC entry 22: group 1, mask 0x20000000; the decoder turns it into action 0x22, and
Fn1 into 0x0B, checked in Unicorn). The command dials report at +0x54..+0x60.

The hook wraps 0x102F1412: after a dequeue (mode 0) that returned an entry, the gesture
looks at it:
  - a dial turn (+0x54..+0x60) or another switch group-1 change ends a pair;
  - ISO goes down (it was up, or +0x20 says it changed): within PAIR_MS of the first
    press -> toggle; otherwise this is the first press;
  - ISO comes up later than TAP_MS after the first press (it was held, e.g. ISO + dial)
    -> no pair.
The toggle uses the stock settings service and keys: 0x509 (photo Auto ISO, the stock
ISO + sub-dial toggle 0x1042F942, which first asks 0x104BACBC(0x16, 0) whether the item
is locked) or 0xC08 (movie Auto ISO in M, the stock movie toggle at 0x1042FA6E). Only on
the shooting screen (UI state 0xC18292AC = 0). Off when the menu row says Disable.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from .iso_double_click_ui import PHASE, PRESS_MS, RELEASE_MS

DEQUEUE = 0x102F1412
DEQUEUE_EXPECTED = bytes.fromhex('70b5' '0446' '7248' '2030' '2bf79cfc')  # push; mov r4,r0; ldr r0,[pc,#0x1c8]; adds r0,#0x20; bl 0x1021CD56
DEQUEUE_LITERAL, DEQUEUE_R0 = ((DEQUEUE + 4 + 4) & ~3) + 0x1C8, 0xC20073CC
DEQUEUE_LOCK, DEQUEUE_RETURN = 0x1021CD56, 0x102F141E
ISO_MASK = 0x20000000          # switch group 1
DOWN, CHANGED = 0x18, 0x20     # group 1: down, changed
DIALS = (0x54, 0x58, 0x5C, 0x60)
LAST_DOWN = 28                 # runtime word: ISO was down in the last message
TAP_MS, PAIR_MS = 300, 450
MS_CLOCK = 0xC18EB098
# v104: the shooting task takes switch messages during boot; creating the menu block there (every
# feature restored from the card) hung the boot. Before this it only creates it once the boot is over.
UI_SERVICE_PHASE = 0xC181F6FC
CREATE_AFTER_MS = 3000
UI_STATE = 0xC18292AC
SHOOT_STATE = 0xC2016A68       # byte +0x44: 0 photo, else movie
GET, SET = 0x10465984, 0x10465990
LOCKED = 0x104BACBC            # (item, 0) -> non-zero when the stock refuses the item
AUTO_ISO_ITEM = 0x16
PHOTO_AUTO_ISO, MOVIE_AUTO_ISO = 0x509, 0xC08


def gesture_source(get, choice):
    return f'''
        push {{r4-r8, lr}}; mov r4, r0;
        ldr r0, [r4]; cmp r0, #1; beq done;
        {n(get)} cmp r0, #0; bne have;
        {c('r0', MS_CLOCK)} ldr r0, [r0]; {c('r1', CREATE_AFTER_MS)} cmp r0, r1; blo done;
        {c('r0', UI_SERVICE_PHASE)} ldrb r0, [r0]; cmp r0, #0; beq done;
        {n(choice)} {n(get)} cmp r0, #0; beq done;
        have: mov r5, r0;
        ldr r0, [r5]; cmp r0, #0; bne done;
        {c('r0', MS_CLOCK)} ldr r6, [r0];
        ldr r7, [r4, #{DOWN}]; and r7, r7, #{ISO_MASK};
        ldr r8, [r5, #{LAST_DOWN}]; str r7, [r5, #{LAST_DOWN}];
        ldr r0, [r4, #{DIALS[0]}]; ldr r1, [r4, #{DIALS[1]}]; orrs r0, r1;
        ldr r1, [r4, #{DIALS[2]}]; orrs r0, r1; ldr r1, [r4, #{DIALS[3]}]; orrs r0, r1;
        ldr r1, [r4, #{CHANGED}]; bic r2, r1, #{ISO_MASK}; orrs r0, r2;
        bne cancel;
        cmp r7, #0; beq up;
        /* ISO is down: a press if it was up or the message says it changed */
        cmp r8, #0; beq press; tst r1, #{ISO_MASK}; beq done;
        press: ldr r0, [r5, #{PHASE}]; cmp r0, #1; bne first;
        ldr r0, [r5, #{PRESS_MS}]; subs r0, r6, r0; cmp r0, #{PAIR_MS}; bhi first;
        movs r0, #0; str r0, [r5, #{PHASE}];
        {c('r0', UI_STATE)} ldrb r0, [r0]; cmp r0, #0; bne done;
        {c('r0', SHOOT_STATE)} ldrb r0, [r0, #0x44]; movw r7, #{MOVIE_AUTO_ISO}; cmp r0, #0; bne flip;
        movs r0, #{AUTO_ISO_ITEM}; movs r1, #0; {n(LOCKED)} cmp r0, #0; bne done;
        movw r7, #{PHOTO_AUTO_ISO};
        flip: mov r0, r7; {n(GET)} movs r1, #0; cmp r0, #1; beq write; movs r1, #1;
        write:
        mov r0, r7; {n(SET)} b done;
        first: movs r0, #1; str r0, [r5, #{PHASE}]; str r6, [r5, #{PRESS_MS}]; b done;
        /* ISO is up: a release after a long hold ends the pair */
        up: cmp r8, #0; beq done;
        str r6, [r5, #{RELEASE_MS}];
        ldr r0, [r5, #{PHASE}]; cmp r0, #1; bne done;
        ldr r0, [r5, #{PRESS_MS}]; subs r0, r6, r0; cmp r0, #{TAP_MS}; bls done;
        cancel: movs r0, #0; str r0, [r5, #{PHASE}];
        done: pop {{r4-r8, pc}};
    '''


def add(plan):
    if getattr(plan, 'card', False):
        raise ValueError('iso-double-click hooks the shooting task in EG: build a flashed EG')
    get, choice = getattr(plan, 'isodbl_get', None), getattr(plan, 'isodbl_choice', None)
    if not get or not choice:
        raise ValueError('iso-double-click needs its menu page (the menu framework)')
    if plan.image.read(DEQUEUE, len(DEQUEUE_EXPECTED)) != DEQUEUE_EXPECTED:
        raise ValueError('Unexpected stock switch-message dequeue')
    if plan.image.words(DEQUEUE_LITERAL, 1)[0] != DEQUEUE_R0:
        raise ValueError('The switch-message dequeue does not lock 0xC20073CC + 0x20')
    gesture = plan.alloc(bytes(384))
    import re
    plan.put(gesture, assemble(re.sub(r'/\*.*?\*/', '', gesture_source(get, choice), flags=re.S), gesture, 384))
    wrapper = plan.alloc(bytes(96))
    plan.put(wrapper, assemble(f'''
        push {{r4, lr}}; mov r4, r0; bl stock;
        cbnz r4, out; cbz r0, out;
        push {{r0, r1}}; {n(gesture)} pop {{r0, r1}};
        out: pop {{r4, pc}};
        stock: push {{r4, r5, r6, lr}}; mov r4, r0; {c('r0', DEQUEUE_R0)} adds r0, #0x20;
        {n(DEQUEUE_LOCK)} ldr.w pc, ={DEQUEUE_RETURN | 1};
    ''', wrapper, 96))
    plan.edit(DEQUEUE, jump(DEQUEUE, wrapper, len(DEQUEUE_EXPECTED)),
              'ISO double press: look at each switch message the shooting task takes', DEQUEUE_EXPECTED)
    plan.features['iso_double_click'] = dict(
        dequeue_hook=hex(DEQUEUE), wrapper=hex(wrapper), gesture=hex(gesture),
        iso_switch='group 1 mask 0x20000000 (+0x18 down, +0x20 changed)', dials='+0x54..+0x60',
        tap_ms=TAP_MS, pair_ms=PAIR_MS, setting_ids=dict(photo=hex(PHOTO_AUTO_ISO), movie_m=hex(MOVIE_AUTO_ISO)),
        photo_lock_check=f'{LOCKED:#x}({AUTO_ISO_ITEM:#x}, 0)', shooting_screen_only=True,
        settings_file='Z30/WL.CFG (tag WID1)', default='Enable', camera_verified=False)
    return wrapper
