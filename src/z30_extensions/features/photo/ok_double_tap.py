# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Return to P on a double press of the OK button (docs/ok-double-tap.md), photo mode,
while Hyper P is armed.

Input path (static, C 1.20): the same switch-message ring and dequeue the ISO double press
uses. The shooting task takes each message out of its ring (16 x 0x190-byte entries at
0xC2008EA0) with 0x102F1412(0); 0x102F0E38 decodes it. The message has five words per switch
group, group w at 4 + w * 0x14: +0 the switches that are down, +8 the ones that changed. The
OK button is group 1, 0x00000001 (ptp_remote.py: ('ok', KIND_BUTTON, 0x18, 0x00000001, 0x1B);
switch table 0x107267CC, decoder 0x102F0E38, UI event table 0x1073B400). The command dials
report at +0x54..+0x60.

The hook wraps 0x102F1412 exactly like photo/iso_double_click.py does, so the two features are
mutually exclusive (one dequeue hook, and patch.py rejects two edits of the same span). After a
dequeue (mode 0) that returned an entry, the gesture looks at it:
  - a dial turn (+0x54..+0x60) or another switch group-1 change ends a pair;
  - OK goes down (it was up, or +0x20 says it changed): within PAIR_MS of the first press ->
    the reset below; otherwise this is the first press;
  - OK comes up later than TAP_MS after the first press (it was held) -> no pair.
The reset runs only while Hyper P is armed: the menu row is On, the shooting screen is up
(UI state 0xC18292AC = 0), the camera is in photo mode (shoot state +0x44 = 0), Hyper P is On,
the UI-layer mode code 0x1823 is still P (0x1d) and the AE mode (setting 0) is S or A, i.e. the
command dials pinned it. It then writes setting 0 := P through the stock settings service
(GET 0x101990a0 / SET 0x10199088, the same pair Hyper P's dial hooks use), which returns to P
and leaves Hyper P armed. The page (photo/ok_double_tap_ui.py) persists Off / On in Z30/WL.CFG
(tag OKT1); a fresh state is Off. Nothing here is camera-verified: the OK press/release and the
native-OK click suppression (stock action 0x1B is dispatched) are camera-pending.
"""

import re

from ...assembly import assemble, constant as c, invoke as n, jump
from .ok_double_tap_ui import PHASE, PRESS_MS, RELEASE_MS

DEQUEUE = 0x102F1412
DEQUEUE_EXPECTED = bytes.fromhex(
    '70b50446724820302bf79cfc'
)  # push; mov r4,r0; ldr r0,[pc,#0x1c8]; adds r0,#0x20; bl 0x1021CD56
DEQUEUE_LITERAL, DEQUEUE_R0 = ((DEQUEUE + 4 + 4) & ~3) + 0x1C8, 0xC20073CC
DEQUEUE_LOCK, DEQUEUE_RETURN = 0x1021CD56, 0x102F141E
OK_MASK = 0x00000001  # switch group 1
DOWN, CHANGED = 0x18, 0x20  # group 1: down, changed
DIALS = (0x54, 0x58, 0x5C, 0x60)
LAST_DOWN = 28  # runtime word: OK was down in the last message
TAP_MS, PAIR_MS = 300, 350
MS_CLOCK = 0xC18EB098
# v104: the shooting task takes switch messages during boot; creating the menu block there (every
# feature restored from the card) hung the boot. Before this it only creates it once the boot is over.
UI_SERVICE_PHASE = 0xC181F6FC
CREATE_AFTER_MS = 3000
UI_STATE = 0xC18292AC
SHOOT_STATE = 0xC2016A68  # byte +0x44: 0 photo, else movie
GET, SET = 0x101990A0, 0x10199088  # stock settings service (AE mode), as Hyper P uses
UI_MODE, UI_MODE_P = 0x1823, 0x1D  # UI-layer mode code the mode dial writes (0x1d P)
AE_MODE = 0  # setting 0: 0 P, 1 S, 2 A, 3 M


def gesture_source(get, choice, hyperp_choice):
    return f"""
        push {{r4-r8, lr}}; mov r4, r0;
        ldr r0, [r4]; cmp r0, #1; beq done;
        {n(get)} cmp r0, #0; bne have;
        {c('r0', MS_CLOCK)} ldr r0, [r0]; {c('r1', CREATE_AFTER_MS)} cmp r0, r1; blo done;
        {c('r0', UI_SERVICE_PHASE)} ldrb r0, [r0]; cmp r0, #0; beq done;
        {n(choice)} {n(get)} cmp r0, #0; beq done;
        have: mov r5, r0;
        ldr r0, [r5]; cmp r0, #1; bne done;
        {c('r0', MS_CLOCK)} ldr r6, [r0];
        ldr r7, [r4, #{DOWN}]; and r7, r7, #{OK_MASK};
        ldr r8, [r5, #{LAST_DOWN}]; str r7, [r5, #{LAST_DOWN}];
        ldr r0, [r4, #{DIALS[0]}]; ldr r1, [r4, #{DIALS[1]}]; orrs r0, r1;
        ldr r1, [r4, #{DIALS[2]}]; orrs r0, r1; ldr r1, [r4, #{DIALS[3]}]; orrs r0, r1;
        ldr r1, [r4, #{CHANGED}]; bic r2, r1, #{OK_MASK}; orrs r0, r2;
        bne cancel;
        cmp r7, #0; beq up;
        /* OK is down: a press if it was up or the message says it changed */
        cmp r8, #0; beq press; tst r1, #{OK_MASK}; beq done;
        press: ldr r0, [r5, #{PHASE}]; cmp r0, #1; bne first;
        ldr r0, [r5, #{PRESS_MS}]; subs r0, r6, r0; cmp r0, #{PAIR_MS}; bhi first;
        movs r0, #0; str r0, [r5, #{PHASE}];
        /* back to P while Hyper P is armed */
        {c('r0', UI_STATE)} ldrb r0, [r0]; cmp r0, #0; bne done;
        {c('r0', SHOOT_STATE)} ldrb r0, [r0, #0x44]; cmp r0, #0; bne done;
        {n(hyperp_choice)} cmp r0, #0; bne done;
        {c('r0', UI_MODE)} {n(GET)} uxtb r0, r0; cmp r0, #{UI_MODE_P}; bne done;
        {c('r0', AE_MODE)} {n(GET)} uxtb r0, r0; cmp r0, #1; blo done; cmp r0, #2; bhi done;
        movs r0, #0; movs r1, #0; {n(SET)} b done;
        first: movs r0, #1; str r0, [r5, #{PHASE}]; str r6, [r5, #{PRESS_MS}]; b done;
        /* OK is up: a release after a long hold ends the pair */
        up: cmp r8, #0; beq done;
        str r6, [r5, #{RELEASE_MS}];
        ldr r0, [r5, #{PHASE}]; cmp r0, #1; bne done;
        ldr r0, [r5, #{PRESS_MS}]; subs r0, r6, r0; cmp r0, #{TAP_MS}; bls done;
        cancel: movs r0, #0; str r0, [r5, #{PHASE}];
        done: pop {{r4-r8, pc}};
    """


def add(plan):
    get, choice = getattr(plan, 'okdt_get', None), getattr(plan, 'okdt_choice', None)
    hyperp_choice = getattr(plan, 'hyperp_choice', None)
    if not get or not choice:
        raise ValueError('ok-double-tap needs its menu page (the menu framework)')
    if not hyperp_choice:
        raise ValueError('ok-double-tap needs Hyper P (the dial hooks that arm it)')
    if 'iso_double_click' in plan.features:
        raise ValueError('ok-double-tap and iso-double-click share the switch-message dequeue hook: choose one')
    if plan.image.read(DEQUEUE, len(DEQUEUE_EXPECTED)) != DEQUEUE_EXPECTED:
        raise ValueError('Unexpected stock switch-message dequeue')
    if plan.image.words(DEQUEUE_LITERAL, 1)[0] != DEQUEUE_R0:
        raise ValueError('The switch-message dequeue does not lock 0xC20073CC + 0x20')
    gesture = plan.alloc(bytes(512))
    plan.put(
        gesture,
        assemble(re.sub(r'/\*.*?\*/', '', gesture_source(get, choice, hyperp_choice), flags=re.S), gesture, 512),
    )
    wrapper = plan.alloc(bytes(96))
    plan.put(
        wrapper,
        assemble(
            f"""
        push {{r4, lr}}; mov r4, r0; bl stock;
        cbnz r4, out; cbz r0, out;
        push {{r0, r1}}; {n(gesture)} pop {{r0, r1}};
        out: pop {{r4, pc}};
        stock: push {{r4, r5, r6, lr}}; mov r4, r0; {c('r0', DEQUEUE_R0)} adds r0, #0x20;
        {n(DEQUEUE_LOCK)} ldr.w pc, ={DEQUEUE_RETURN | 1};
    """,
            wrapper,
            96,
        ),
    )
    plan.edit(
        DEQUEUE,
        jump(DEQUEUE, wrapper, len(DEQUEUE_EXPECTED)),
        'OK double tap: look at each switch message the shooting task takes',
        DEQUEUE_EXPECTED,
    )
    plan.features['ok_double_tap'] = dict(
        dequeue_hook=hex(DEQUEUE),
        wrapper=hex(wrapper),
        gesture=hex(gesture),
        ok_switch='group 1 mask 0x00000001 (+0x18 down, +0x20 changed)',
        dials='+0x54..+0x60',
        tap_ms=TAP_MS,
        pair_ms=PAIR_MS,
        action='setting 0 := P (0)',
        requires='Hyper P on, UI mode 0x1823 == 0x1d, AE mode S or A, photo, shooting screen',
        settings_file='Z30/WL.CFG (tag OKT1)',
        default='Off',
        camera_verified=False,
    )
    return wrapper
