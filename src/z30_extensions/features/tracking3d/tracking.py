# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""3D tracking: tracking started with OK or a half-press hands over to the
detected person / animal (the fine subject box), as a tracking started by touch
does. See docs/3d-tracking.md and docs/af-tracking-research.md.

Stock behaviour (camera logs AF000272, TF000093):
- a touch start runs the subject search 0x10073C76; with no subject at the
  touched point it sets 0xC18C7240 = 1 and tracks. When a person or animal later
  comes into range, the AF mode chooser switches to 0x203 (subject AF), the
  tracker is cleared (0x100ADE54) and the flag returns to 0;
- an OK / half-press start never sets the flag and never hands over; setting it
  (research module af_touchflag) makes those hand over too.

Revisions: 1 hooked the tracker's frame callback tables and read the switch
without restoring it (no effect on the camera); 2 runs where the research
modules ran on the camera, the stock detection result writer 0x101944B0 (about
10-20 Hz in live view, with or without a subject; the same site as the research
face_hook, so the two never build together), and reads the switch through
trk3d_choice, which restores WL-3DTRK.CFG on first use from any task; 3 limited
the handover to an area around the tracking box; 4 went back to any detected
subject (the stock search only hands over when the subject is on the box,
camera AF000207) and the menu became Disable / Enable; 5 added the return to the
tracking mode after a half-press handover (method B, below).

Revision 6 (2026-11-17, review of PR 36): the handover is only armed with the
AF-area mode "Auto-area AF (people)" or "(animals)". Camera (review): with plain
Auto-area AF a face crossing the tracking box ends the tracking and the camera
falls back to normal AF without focusing on that face. The stock frame-column
code 0x1039CC14 reads the AF-area mode from the AF display block
0xC237C7B4 + 0x44 (0xC237C7F8; 6 = auto area) and the subject detection setting
through the stock settings getter 0x10465984 (key 0xC3C when the block's +0x3FD
is set, else 0x58B; 1 = people, 2 = animals, as it uses them for the wide-area
people / animal columns). The cave reads both the same way.

Revision 7 (2026-11-17, second review of PR 36): revision 6 never handed over
on the camera. 0xC3C / 0x58B are the wide-area L sub-modes; the stock AF-area
setter 0x1042B2D8 stores the area as base * 100 + sub, the base in 0xC2B and the
sub-mode in 0xC3C for base 4 (wide-area L) but in 0xC3D for base 6 (auto area);
the movie setter 0x1042B30E uses 0x56D / 0x58B / 0x58C the same way. The stock
menu 0x10489888 reads 0xC3D for base 6 (0 plain, 1 people, 2 animals). The cave
now reads 0xC3D (0x58C when +0x3FD is 0, as 0x1039CC14 picks the photo / movie
key) and truncates the result with uxtb as 0x1039CC2C does.

Revision 8 (2026-12-23, the user: the feature did not deserve its name): with photo AF-C
and auto-area AF the switch now works as the 3D-tracking area mode of larger bodies does:
- the start box (stock tracking mode, screen 1; the direction pad moves it) comes up by
  itself and comes back after every release, no OK press;
- the half-press tracks what is in the box (stock), with a person / animal on it the
  subject AF takes over (the flag above);
- when that subject is lost during the half-press (0 subjects for LOST_MS) the stock
  tracker is started again where the subject was last focused, by the request a touch
  makes (0x10466587, camera AT000086); that start sets the flag itself, so the subject
  AF takes over again when the eye / face comes back;
- a tracking restarted that way does not end with the release (it is a touch start): it is
  left with 0x1045A21C, then the box comes back.
AF state byte 0xC259FF1C (static): enter works from 0 / 2 / 3, leave from 1 / 4 / 6; a touch
request is served in state 3 too (0x10073802), no subject at the point -> 4, tracking.
Enhanced AF-C reads as OFF while this switch is on (photo/af_tracker_ui.py): both would
start the stock tracker in the same half-press. Single-point AF cannot do this: the AF
mode chooser (0x10073AA2) resets the tracking state every frame unless the area is 6 / 4.
AF-S and movie keep the behaviour of revision 7.

Revision 9 (2026-12-23, the user: closer to the Z8):
- an object that is lost is tracked again too. While the stock tracker matches well its place is
  remembered (0xC18DCCC8, about 170 x 110 units); when it leaves tracking after weak matches, still
  half-pressed, it is started again there by the same touch request. That takes a new template at that
  place, stock drops the old one. A tracking that ended with good matches (OK pressed, a hand-over) is
  not restarted; one of ours that is lost again within QUICK_MS ends it for this half-press (the lens
  must not hunt: photo/af_tracker, v97);
- the box does not jump away while something covers the subject: modules/track_recover runs behind
  the stock matcher while this switch is on (photo/track_recover.py), with its state after ours.

Each detection update, with the switch on, tracking (0xC237F688), a live tracker
(0xC23AA024 != 0, cleared at the handover), the flag still 0, a detected subject
(0xC237E3E4 = 1..5), auto area and people / animal detection, it sets the flag.
Then the eight displaced stock bytes run and the writer continues.

Card builds with the Core API (2026-12-08): the cave is a client of the Core v7
shared hook at 0x101944B0 (before, priority 20) instead of owning the site;
skin softening's face latch joins it at 10 and mods can join with WL_HOOK.
"""
from ...assembly import assemble, constant, invoke, jump
from .boxes import STATE_BYTES as BOX_STATE_BYTES

# Back to the tracking mode after a half-press handover (method B, 2026-11-14):
# the live-view OK handler 0x10368BA0 calls 0x1045A1AE(&byte 0) in tracking state
# 0 / 1 (enter the tracking mode, screen 1), 0x1045A1E6(0) in state 2 (start) and
# 0x1045A21C() in state 3 (leave); 0x10458DC0 re-enters with 0x1045A1AE after a
# 0x1045A21C. 0x1045A1AE -> 0x10230832 -> 0x100774F4 sets the AF tracking state
# 0xC259FF1C to 1 under its own mutex.
ENTER_TRACKING_MODE = 0x1045A1AE
AF_WORKING = 0xC237F680        # 1 while half-pressed / AF-ON
BOX_SHOWN = 0xC237F684         # 1 in the tracking mode (screen 1)
ARMED_OFFSET = 12              # spare word of the 3D tracking state block

SITE = 0x101944B0
RETURN = 0x101944B8
STOCK = bytes.fromhex('70b5 0d46 1446 f022')
HOOK_PRIORITY = 20             # Core shared hook client (skin softening's latch is 10)
TRACKING = 0xC237F688
TRACKER_LIVE = 0xC23AA024
SUBJECTS = 0xC237E3E4
TOUCH_FLAG = 0xC18C7240
AF_DISPLAY = 0xC237C7B4         # stock AF display block
AREA_MODE = AF_DISPLAY + 0x44   # 0xC237C7F8: AF-area mode, 6 = auto area
AUTO_AREA = 6
DETECT_SELECT = AF_DISPLAY + 0x3FD   # 0x1039CC18: non-zero -> photo key, else movie key
# auto-area sub-mode (0 plain, 1 people, 2 animals): movie 0x58C, photo 0xC3D
# (setters 0x1042B30E / 0x1042B2D8; 0x58B / 0xC3C are the wide-area L sub-modes)
DETECT_KEYS = (0x58C, 0xC3D)
GET_SETTING = 0x10465984        # stock settings getter (r0 = key)
PEOPLE, ANIMALS = 1, 2

# revision 8: the 3D-tracking mode (photo, auto area, AF-C)
AF_MODE = AF_DISPLAY + 0x45     # 0xC237C7F9: 2 = AF-C
AF_C = 2
TOUCH_TRACK = 0x10466586        # ({720, 480, x, y} int16, screen pixels): start tracking there
LEAVE_TRACKING = 0x1045A21C
FRAME_COUNT = 0xC237CAFC        # displayed AF frames; the first one is the selected subject
FRAMES = 0xC237C874             # x0 y0 x1 y1 int16, 5568 x 3712
TO_SCREEN = 4237                # (x0 + x1) * 4237 >> 16 = centre * 720 / 5568 (= 480 / 3712)
MS_CLOCK = 0xC18EB098
UI_SERVICE_PHASE = 0xC181F6FC   # 1 / 2: the shooting screen
EXTRA_OFFSET = 16 + BOX_STATE_BYTES   # our words after the boxes' record:
NEXT, LOST_AT, LAST_XY, OURS, AUTO = 0, 4, 8, 12, 13
# OBJECT: LAST_XY is the tracker's place, not the subject's. RETRIED: this tracking is a restart.
OBJECT, RETRIED, WEAK, START, SEEN = 14, 15, 16, 20, 24
RECOVER = 28                    # struct state of modules/track_recover (its first three words unused)
RECOVER_OFFSET = EXTRA_OFFSET + RECOVER
EXTRA_BYTES = RECOVER + 68
LOST_MS = 300                   # no subject this long: back to the object tracker
RELEASE_MS = 300                # released this long before the box comes back
ENTER_MS = 1000                 # between two attempts to show the box
SETTLE_MS = 100                 # after stock has left tracking, before it is asked again
QUICK_MS = 1500                 # a restarted tracking lost sooner is not restarted again
# the stock tracker (docs/track-recover.md)
MATCH_STATUS = 0xC18DCC88       # u8: 0 tracking, 1 lost
WEAK_MATCHES = 0xC18DCD78       # u16: weak matches in a row
NEW_TEMPLATE = 0xC18DCCD8       # s8: 1 = not matched yet
CENTRE = 0xC18DCCC8             # s32 x, y of the box, 170 x 110 units over the image
CENTRE_X, CENTRE_Y = (720 << 8) // 170, (480 << 8) // 110      # to screen pixels, 1/256


def cave_source(choice, get, skin_latch=None, shared=False):
    """r8 = state block pointer (3D tracking selection at +0, ARMED at +12); sp+0 = a zero byte for 0x1045A1AE.

    SHARED: a plain function for the Core v7 shared hook (core_api.shared_hook): it gets the
    writer's r0-r11, and the displaced stock instructions run in the hook slot."""
    c = constant
    latch_call = invoke(skin_latch) if skin_latch else ''
    if shared:
        enter, leave = 'push {r4-r8,lr};sub sp,#8;', 'out:add sp,#8;pop {r4-r8,pc};'
    else:
        enter = 'push {r0-r8,r12,lr};sub sp,#12;mov r6,r1;mov r7,r2;'
        leave = (f'out:add sp,#12;pop {{r0-r8,r12,lr}};'
                 f'push {{r4,r5,r6,lr}};mov r5,r1;mov r4,r2;movs r2,#0xF0;ldr.w pc,={RETURN | 1};')
    return f'''
        {enter}
        {latch_call}
        {invoke(choice)}mov r5,r0;
        {invoke(get)}movs r8,r0;beq out;
        add r7,r8,#{EXTRA_OFFSET};{c('r6',MS_CLOCK)}ldr r6,[r6];
        cmp r5,#1;bne not_3d;
        {c('r1',AREA_MODE)}ldrb r0,[r1];cmp r0,#{AUTO_AREA};bne not_3d;
        {c('r1',AF_MODE)}ldrb r0,[r1];cmp r0,#{AF_C};bne not_3d;
        {c('r1',DETECT_SELECT)}ldrb r0,[r1];cmp r0,#0;bne mode_3d;

        @ switch OFF / other AF mode: take back a box we brought up
        not_3d:ldrb r0,[r7,#{AUTO}];cmp r0,#0;beq subject_only;
        {c('r1',AF_WORKING)}ldr r0,[r1];cmp r0,#0;bne subject_only;
        {c('r1',TRACKING)}ldr r0,[r1];cmp r0,#0;bne subject_only;
        strb r0,[r7,#{AUTO}];
        {c('r1',BOX_SHOWN)}ldr r0,[r1];cmp r0,#0;beq subject_only;
        {invoke(LEAVE_TRACKING)}b out;

        mode_3d:
        {c('r1',TRACKING)}ldr r5,[r1];
        {c('r1',AF_WORKING)}ldr r0,[r1];cmp r0,#0;beq released;
        add r0,r6,#{RELEASE_MS};str r0,[r7,#{NEXT}];
        cmp r5,#0;bne object;
        ldr r0,[r8,#{ARMED_OFFSET}];cmp r0,#0;beq gone;           @ this press was not handed to a subject
        {c('r1',SUBJECTS)}ldr r0,[r1];cmp r0,#0;beq gone;
        @ subject AF: remember where it focuses (screen pixels)
        {c('r1',FRAME_COUNT)}ldr r0,[r1];subs r0,#1;cmp r0,#41;bhi out;
        {c('r1',FRAMES)}{c('r12',TO_SCREEN)}
        ldrh r2,[r1];ldrh r3,[r1,#4];add r2,r2,r3;mul r2,r2,r12;lsrs r2,r2,#16;
        ldrh r3,[r1,#2];ldrh r0,[r1,#6];add r3,r3,r0;mul r3,r3,r12;lsrs r3,r3,#16;
        cmp r2,#720;bhs out;cmp r3,#480;bhs out;
        orr r2,r2,r3,lsl #16;str r2,[r7,#{LAST_XY}];str r6,[r7,#{LOST_AT}];
        movs r0,#0;strb r0,[r7,#{OBJECT}];strb r0,[r7,#{RETRIED}];str r0,[r7,#{START}];b out;

        @ the stock tracker runs: remember where it last matched well
        object:{c('r1',TRACKER_LIVE)}ldr r0,[r1];cmp r0,#0;beq handover;
        str r6,[r7,#{SEEN}];ldr r0,[r7,#{START}];cmp r0,#0;bne started;str r6,[r7,#{START}];
        started:{c('r1',NEW_TEMPLATE)}ldrb r0,[r1];cmp r0,#1;beq handover;
        {c('r1',MATCH_STATUS)}ldrb r0,[r1];{c('r1',WEAK_MATCHES)}ldrh r1,[r1];orr r0,r0,r1;str r0,[r7,#{WEAK}];
        cmp r0,#0;bne handover;
        {c('r1',CENTRE)}ldr r2,[r1];ldr r3,[r1,#4];
        cmp r2,#170;bhs handover;cmp r3,#110;bhs handover;
        {c('r0',CENTRE_X)}mul r2,r2,r0;lsrs r2,r2,#8;{c('r0',CENTRE_Y)}mul r3,r3,r0;lsrs r3,r3,#8;
        orr r2,r2,r3,lsl #16;str r2,[r7,#{LAST_XY}];str r6,[r7,#{LOST_AT}];
        movs r0,#1;strb r0,[r7,#{OBJECT}];b handover;

        @ not tracking any more: an object is only lost after weak matches
        gone:ldrb r0,[r7,#{OBJECT}];cmp r0,#0;beq lost;
        ldr r0,[r7,#{WEAK}];cmp r0,#0;beq out;
        ldr r1,[r7,#{SEEN}];subs r0,r6,r1;cmp r0,#{SETTLE_MS};blo out;
        ldrb r0,[r7,#{RETRIED}];cmp r0,#0;beq lost;
        ldr r0,[r7,#{START}];subs r1,r1,r0;{c('r0',QUICK_MS)}cmp r1,r0;bhs lost;
        movs r0,#0;str r0,[r7,#{LAST_XY}];b out;

        @ the object tracker goes on from the last place, once per loss
        lost:ldr r2,[r7,#{LAST_XY}];cmp r2,#0;beq out;
        ldr r0,[r7,#{LOST_AT}];subs r0,r6,r0;cmp r0,#{LOST_MS};blo out;
        str r2,[sp,#4];{c('r0',480 << 16 | 720)}str r0,[sp];
        movs r0,#0;str r0,[r7,#{LAST_XY}];str r0,[r7,#{START}];movs r0,#1;strb r0,[r7,#{OURS}];strb r0,[r7,#{RETRIED}];
        mov r0,sp;{invoke(TOUCH_TRACK)}b out;

        released:
        movs r0,#0;str r0,[r7,#{LAST_XY}];str r0,[r7,#{START}];str r0,[r7,#{WEAK}];strb r0,[r7,#{OBJECT}];strb r0,[r7,#{RETRIED}];
        ldr r0,[r7,#{NEXT}];cmp r0,#0;bne waiting;
        add r0,r6,#{ENTER_MS};str r0,[r7,#{NEXT}];b out;          @ the first update after power-on
        waiting:subs r0,r6,r0;cmp r0,#0;blt out;
        cmp r5,#0;beq idle;
        ldrb r0,[r7,#{OURS}];cmp r0,#0;beq out;                   @ started with OK / touch: the user's
        movs r0,#0;strb r0,[r7,#{OURS}];add r0,r6,#{RELEASE_MS};str r0,[r7,#{NEXT}];
        {invoke(LEAVE_TRACKING)}b out;
        idle:movs r0,#0;str r0,[r8,#{ARMED_OFFSET}];strb r0,[r7,#{OURS}];
        {c('r1',BOX_SHOWN)}ldr r1,[r1];cmp r1,#0;bne out;
        {c('r1',UI_SERVICE_PHASE)}ldrb r1,[r1];subs r1,#1;cmp r1,#1;bhi out;
        add r1,r6,#{ENTER_MS};str r1,[r7,#{NEXT}];movs r1,#1;strb r1,[r7,#{AUTO}];
        str r0,[sp];mov r0,sp;{invoke(ENTER_TRACKING_MODE)}b out;

        subject_only:cmp r5,#1;bne out;

        @ back to the tracking mode: armed by a handover during a half-press
        ldr r1,[r8,#{ARMED_OFFSET}];cmp r1,#0;beq handover;
        {c('r1',BOX_SHOWN)}ldr r1,[r1];cmp r1,#0;bne disarm;       @ stock is back in it already
        {c('r1',AF_WORKING)}ldr r1,[r1];cmp r1,#0;bne handover;    @ still half-pressed
        {c('r1',TRACKING)}ldr r1,[r1];cmp r1,#0;bne handover;      @ still tracking
        movs r1,#0;str r1,[r8,#{ARMED_OFFSET}];str r1,[sp];mov r0,sp;{invoke(ENTER_TRACKING_MODE)}b out;
        disarm:movs r1,#0;str r1,[r8,#{ARMED_OFFSET}];

        handover:
        {c('r1',TRACKING)}ldr r0,[r1];cmp r0,#1;bne out;
        {c('r1',TRACKER_LIVE)}ldr r0,[r1];cmp r0,#0;beq out;
        {c('r4',TOUCH_FLAG)}ldr r0,[r4];cmp r0,#0;bne out;
        {c('r1',SUBJECTS)}ldr r0,[r1];subs r0,#1;cmp r0,#4;bhi out;
        @ only with Auto-area AF (people) / (animals), read as the stock frame-column code does
        {c('r1',AREA_MODE)}ldrb r0,[r1];cmp r0,#{AUTO_AREA};bne out;
        {c('r1',DETECT_SELECT)}ldrb r1,[r1];{c('r0',DETECT_KEYS[0])}cmp r1,#0;beq detect_key;{c('r0',DETECT_KEYS[1])}
        detect_key:{invoke(GET_SETTING)}uxtb r0,r0;subs r0,#{PEOPLE};cmp r0,#{ANIMALS - PEOPLE};bhi out;
        {c('r4',TOUCH_FLAG)}
        movs r0,#1;str r0,[r4];dmb ish;
        {c('r1',AF_WORKING)}ldr r1,[r1];cmp r1,#0;beq out;
        movs r1,#1;str r1,[r8,#{ARMED_OFFSET}];
        {leave}
    '''


def add(plan):
    control = plan.features['tracking3d_control']
    choice = int(control['choice'], 16)
    get = int(control['functions']['trk3d_get'], 16)
    entry = plan.address
    from ..card.core_api import owns_gates, shared_hook
    shared = owns_gates(plan)
    # Core builds: skin softening's latch is its own client of the shared hook.
    skin_latch = None if shared else getattr(plan, 'skin_latch', None)
    code = assemble(cave_source(choice, get, skin_latch, shared), entry, 1536)
    plan.alloc(code)
    if shared:
        # Core API v7: a before-client of the shared hook (skin softening's latch, 10, runs first;
        # mods can join with WL_HOOK at 0x101944B0).
        shared_hook(plan, SITE, STOCK, entry, HOOK_PRIORITY, '3D tracking')
        hook = f'Core shared hook (before, priority {HOOK_PRIORITY})'
    else:
        plan.edit(SITE, jump(SITE, entry, len(STOCK)), '3D tracking: detection result writer', STOCK)
        hook = 'exclusive'
    plan.features['tracking3d'] = dict(
        revision=9, site=hex(SITE), hook=hook, area_mode=hex(AREA_MODE), detection_keys=[hex(k) for k in DETECT_KEYS], requires='AF-C and Auto-area AF; subject hand-over: Auto-area AF (people) or (animals)', enter_tracking_mode=hex(ENTER_TRACKING_MODE), cave=hex(entry | 1), size=len(code), flag=hex(TOUCH_FLAG),
        settings_file='WL-3DTRK.CFG', default='off', camera_verified=True)
