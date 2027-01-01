# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Experimental photo AF confirmation, armed only by the physical release switch."""

from ...assembly import constant as c, invoke as n, jump
from ...sound_wav import SHOT_SLOTS
from ..menu.layout import BUSY, ENABLED, HALF_BUFFER, LENGTH, PENDING, RESULT, STATE_SIZE, VOLUME, VOLUME_LEVELS
from ..menu.page import CREATE_AFTER_MS, MS_CLOCK, UI_SERVICE_PHASE
from ..portrait.layout import PHOTO_BACKEND, VIEW_KIND

SITE = 0x101E337E
STOCK = bytes.fromhex('70b5 db4d 743d a5f13c04')
KEY_LITERAL = 0xC1F87CAC
RAW_SW0 = KEY_LITERAL - 0x74 - 0x3C
SW0 = 0xC1F87A74
AF_MODE = 0xC237C7F9
REQUEST_SITE = 0x100655A8
REQUEST_STOCK = bytes.fromhex('06f14000 0560 6078')
HALF_REQUEST = 0xC23A63C0
AF_REQUEST = HALF_REQUEST + 0x8C
REQUEST_LEAD_MS = 100  # Maximum lead over the physical switch sample
AF_SITE = 0x10074040
AF_STOCK = bytes.fromhex('c5f8600f d4f84401 0822 90f84c00 85f8640f')
AF_ACTIVE = 0xC25A1E6C  # u32, followed by a u8 result
SPEAKER = 0xC1885A50  # stock playback state, 0 idle
SPEAKER_WAIT_MS = 300
AF_ACTIVATION = 0x1106  # 1: shutter/AF-ON, 0: AF-ON only (stock page 0x120)
# In the secondary block only. The key task advances the generation on each
# switch edge. An odd generation is armed. The IMU task consumes it with CAS.
PRESS, PLAYING, CONFIRMED, STOP_SENT, WAIT_IDLE = 0, 4, 8, 12, 16
FOCUS_MS, WAIT_AUDIO, SEEN_ACTIVE = 20, 24, 28
OTHER_AF = 32  # only the main block uses BUSY
NEEDS_REQUEST, REQUEST_FOR, REQUEST_MS, KEY_MS = 48, 52, 56, 60
# Only the main block uses this space for a menu page. Each u16 counter
# has a single writer. Export them only on a manual diagnostic snapshot.
COUNTERS = range(64, 78, 2)
PRESSES, ARMED, ACTIVE, FOCUSED, DELAYED, QUEUED, STARTED = COUNTERS
GATES = range(COUNTERS.stop, COUNTERS.stop + 16, 2)
BACKEND_SKIP, VIEW_SKIP, MODE_SKIP, PREACTIVE, REPRESS, REQUESTS, EARLY, RECOVERED = GATES
AUTO, PREVIEW = 1, 2  # PLAYING = 0 selects full-press PCM
HALF_FILE = len(SHOT_SLOTS)
MAX_CHOICE = 1 + len(SHOT_SLOTS)  # OFF, HALF.WAV, the five full-press files
SIZES = dict(
    half_keys=416,
    half_request=192,
    half_af=288,
    half_tick=320,
    half_play=352,
    half_alloc=160,
    half_select=160,
    half_restore=128,
    half_preview=128,
)


def count(base, offset, tmp):
    return f'ldrh {tmp},[{base},#{offset}];adds {tmp},#1;strh {tmp},[{base},#{offset}];'


def install(plan, f):
    # Call-free window ends exactly where pre-capture observes the same switch.
    if (
        plan.image.words(0x101E36F0, 1) != (KEY_LITERAL,)
        or plan.image.words(0x101E3914, 1) != (SW0 - 0x38,)
        or plan.image.read(0x10064FA2, 10) != bytes.fromhex('41f20610 34f11afa 0128')
    ):
        raise ValueError('Unexpected shutter switch or AF activation check')
    plan.edit(SITE, jump(SITE, f['half_keys'], len(STOCK)), 'Sound: physical shutter edges', STOCK)
    if (
        plan.image.words(0x10063410, 1) != (HALF_REQUEST,)
        or plan.image.words(0x10065608, 1) != (AF_REQUEST,)
        or plan.image.read(0x1008DE38, 8) != bytes.fromhex('0420 0af1f6ff 7e60')
    ):
        raise ValueError('Unexpected shutter AF request')
    plan.edit(
        REQUEST_SITE,
        jump(REQUEST_SITE, f['half_request'], len(REQUEST_STOCK)),
        'Sound: observe shutter AF request',
        REQUEST_STOCK,
    )
    if plan.image.words(0x100741E0, 1) != (AF_ACTIVE - 0xF60,):
        raise ValueError('Unexpected AF state base')
    plan.edit(AF_SITE, jump(AF_SITE, f['half_af'], len(AF_STOCK)), 'Sound: observe AF result', AF_STOCK)
    plan.imu_extras = [*getattr(plan, 'imu_extras', ()), f['half_tick']]


def key_observer(f, sound_code=''):
    """Share the displaced SW0 prologue even when the sound feature is absent."""
    edge = ''
    if 'jumpcf_get' in f:
        from ..photo.af_jump_confirm_ui import EDGE

        edge = f"""
            tst r0,#0x80000000;beq sound;
            {n(f['jumpcf_get'])}cbz r0,sound;
            movs r1,#1;dmb ish;str r1,[r0,#{EDGE}];
            sound:"""
    return f"""
        push {{r4-r6,lr}};{c('r5', KEY_LITERAL)}subs r5,#0x74;sub.w r4,r5,#0x3c;
        push {{r0-r3,r12,lr}};mrs r6,apsr;
        ldr r0,[r4];ldr r1,[r5];eors r0,r1;tst r0,#0xc0000000;beq resume;
        {edge}{sound_code}
        resume:msr apsr_nzcvq,r6;pop {{r0-r3,r12,lr}};
        ldr.w pc,={SITE + len(STOCK) | 1};"""


def code(f, card):
    def call(name):
        return n(f[name])

    # No allocation, card access, audio or property services in the key task.
    # r4 and r5 are the stock current and previous *raw* switch words. Do not
    # infer a press from the AF-ON, face/eye or 3D tracking state.
    def photo(backend='cancel', view='cancel', mode='cancel'):
        return f"""
            {c('r1', PHOTO_BACKEND)}ldr r1,[r1];cmp r1,#1;bne {backend};
            {c('r1', VIEW_KIND)}ldrb r1,[r1];cmp r1,#0;bne {view};
            {c('r1', AF_MODE)}ldrb r1,[r1];subs r1,#1;cmp r1,#2;bhi {mode};"""

    # WAIT_IDLE tracks a physical release with AF still active (even), or
    # its immediate re-press (odd). It expires on the first idle AF sample.
    # A previous success alone cannot identify an unrelated AF operation.
    # Stock can leave the previous result in place while AF is idle.
    # NEEDS_REQUEST is stricter: an idle frame cannot authorize this press.
    # The independent request task marks conflicts in its own OTHER_AF word.
    af_status = f'{c("r1", AF_ACTIVE)}ldr r1,[r1];cmp r1,#0;'
    keys = key_observer(
        f,
        f"""
        {call('get')}cmp r0,#0;beq resume;ldr r0,[r0,#{HALF_BUFFER}];cmp r0,#0;beq resume;
        ldr r2,[r0,#{PRESS}];bic r2,r2,#1;adds r2,#2;
        ldr r1,[r0,#{ENABLED}];cmp r1,#0;beq cancel;
        ldr r1,[r5];lsrs r1,r1,#30;ldr r3,[r4];lsrs r3,r3,#30;
        cmp r1,#0;bne leaving;cmp r3,#2;bne cancel;
        {count('r0', PRESSES, 'r1')}
        {photo('backend_skip', 'view_skip', 'mode_skip')}
        {c('r1', MS_CLOCK)}ldr r1,[r1];str r1,[r0,#{KEY_MS}];
        adds r3,r2,#1;
        {c('r1', AF_REQUEST)}ldr r1,[r1];cmp r1,#0;bne preactive;
        {af_status}beq arm;
        ldr r1,[r0,#{WAIT_IDLE}];cmp r1,#0;beq preactive;adds r1,#2;cmp r1,r2;bne preactive;
        str r3,[r0,#{WAIT_IDLE}];{count('r0', REPRESS, 'r1')}b arm;
        preactive:str r3,[r0,#{NEEDS_REQUEST}];{count('r0', PREACTIVE, 'r1')}
        arm:{count('r0', ARMED, 'r1')}adds r2,#1;b cancel;
        backend_skip:{count('r0', BACKEND_SKIP, 'r1')}b cancel;
        view_skip:{count('r0', VIEW_SKIP, 'r1')}b cancel;
        mode_skip:{count('r0', MODE_SKIP, 'r1')}b cancel;
        leaving:cmp r1,#2;bne cancel;cmp r3,#0;bne cancel;
        ldr r1,[r0,#{PRESS}];tst r1,#1;beq consumed;
        ldr r3,[r0,#{NEEDS_REQUEST}];cmp r3,r1;beq check_seen;
        ldr r3,[r0,#{OTHER_AF}];cmp r3,r1;bne release;
        check_seen:ldr r3,[r0,#{SEEN_ACTIVE}];cmp r3,r1;bne cancel;b release;
        consumed:ldr r1,[r0,#{CONFIRMED}];subs r3,r2,#1;cmp r1,r3;bne cancel;
        release:{af_status}beq cancel;str r2,[r0,#{WAIT_IDLE}];
        cancel:dmb ish;str r2,[r0,#{PRESS}];
        """,
    )
    # 1008DE02 handles the release switch. For source 1 it checks 1106 and
    # requests AF source 4 at 1008DE38. Observe the request BEFORE 100662CC
    # ORs the source into the AF mask. A held mask cannot prove a new cycle.
    # An early request can describe only the next generation after release.
    request = f"""
        add.w r0,r6,#0x40;str r5,[r0];ldrb r0,[r4,#1];
        push {{r0-r3,r7,r8,r12,lr}};mrs r7,apsr;
        {call('get')}cmp r0,#0;beq resume;ldr r0,[r0,#{HALF_BUFFER}];cmp r0,#0;beq resume;
        ldr r1,[r0,#{ENABLED}];cmp r1,#0;beq resume;
        ldrb r1,[r4];cmp r1,#4;bne revoke;
        ldr r1,[r6,#-0x8c];cmp r1,#1;bne revoke;
        ldr r1,[r6];cmp r1,#4;beq resume;cmp r1,#0;bne revoke;
        {count('r0', REQUESTS, 'r1')}
        ldr r1,[r0,#{PRESS}];tst r1,#1;bne tag;
        {c('r2', SW0)}ldr r2,[r2];tst r2,#0xc0000000;bne revoke;
        {count('r0', EARLY, 'r2')}adds r1,#3;
        tag:{c('r2', MS_CLOCK)}ldr r2,[r2];str r2,[r0,#{REQUEST_MS}];b publish;
        revoke:ldr r1,[r0,#{PRESS}];str r1,[r0,#{OTHER_AF}];movs r1,#0;
        publish:dmb ish;str r1,[r0,#{REQUEST_FOR}];
        resume:msr apsr_nzcvq,r7;pop {{r0-r3,r7,r8,r12,lr}};
        ldr.w pc,={REQUEST_SITE + len(REQUEST_STOCK) | 1};"""
    # Observe the stock pair at its writer (10073ED2). Replay both stores,
    # including MOVS' flags. Only the result byte belongs to this sample.
    # An AF-C success or the idle frame between two presses can be shorter
    # than one IMU period. Never play, allocate or call stock services here.
    af = f"""
        str.w r0,[r5,#0xf60];ldr.w r0,[r4,#0x144];movs r2,#8;
        ldrb.w r0,[r0,#0x4c];strb.w r0,[r5,#0xf64];
        push {{r0-r3,r6,r7,r12,lr}};mrs r6,apsr;
        {call('get')}cmp r0,#0;beq resume;ldr r0,[r0,#{HALF_BUFFER}];cmp r0,#0;beq resume;
        ldr r1,[r0,#{PRESS}];dmb ish;ldr r2,[r0,#{WAIT_IDLE}];
        ldr.w r3,[r5,#0xf60];cmp r3,#0;bne active;
        cmp r2,#0;beq resume;cmp r2,r1;bne resume;
        add r0,r0,#{WAIT_IDLE};movs r2,#0;{call('cas')}b resume;
        active:cmp r3,#1;bne resume;tst r1,#1;beq resume;
        movs r7,#0;cmp r2,r1;beq verify;
        ldr r2,[r0,#{NEEDS_REQUEST}];cmp r2,r1;beq verify;
        ldr r2,[r0,#{OTHER_AF}];cmp r2,r1;bne accepted;
        verify:ldr r2,[r0,#{REQUEST_FOR}];cmp r2,r1;bne resume;dmb ish;
        ldr r2,[r0,#{REQUEST_MS}];ldr r3,[r0,#{KEY_MS}];subs r2,r2,r3;
        cmn r2,#{REQUEST_LEAD_MS};blt resume;
        {c('r2', HALF_REQUEST)}ldr r3,[r2];cmp r3,#1;bne resume;
        ldr r3,[r2,#0x8c];cmp r3,#4;bne resume;movs r7,#1;
        accepted:
        ldr r2,[r0,#{SEEN_ACTIVE}];cmp r2,r1;beq result;
        str r1,[r0,#{SEEN_ACTIVE}];{count('r0', ACTIVE, 'r2')}
        result:ldr r2,[sp];cmp r2,#2;bne resume;
        ldr r2,[r0,#{CONFIRMED}];cmp r2,r1;beq resume;
        cmp r7,#0;beq confirm;{count('r0', RECOVERED, 'r2')}
        confirm:{c('r2', MS_CLOCK)}ldr r2,[r2];str r2,[r0,#{FOCUS_MS}];
        {count('r0', FOCUSED, 'r2')}dmb ish;str r1,[r0,#{CONFIRMED}];
        resume:msr apsr_nzcvq,r6;pop {{r0-r3,r6,r7,r12,lr}};
        ldr.w pc,={AF_SITE + len(AF_STOCK) | 1};"""
    # Card builds already restore in the loader's on-load callback. Flash
    # builds need the same settings before the first shot or menu visit.
    late = (
        ''
        if card
        else f"""
        cmp r0,#0;bne have;
        {c('r1', MS_CLOCK)}ldr r1,[r1];{c('r2', CREATE_AFTER_MS)}cmp r1,r2;blo done;
        {c('r1', UI_SERVICE_PHASE)}ldrb r1,[r1];cmp r1,#0;beq done;
        {call('ensure')}have:"""
    )
    held = f"""
        {c('r0', RAW_SW0)}ldr r0,[r0];lsrs r0,r0,#30;cmp r0,#2;bne cancel;
        {c('r0', SW0)}ldr r0,[r0];lsrs r0,r0,#30;cmp r0,#2;bne cancel;"""
    # An earlier auto cue may still own DMA. Ask it to stop once, after
    # its started event. Full shots, previews and file loads take precedence.
    tick = f"""
        push {{r4-r6,lr}};{call('get')}{late}cmp r0,#0;beq done;mov r4,r0;
        ldr r5,[r4,#{HALF_BUFFER}];cmp r5,#0;beq done;
        ldr r6,[r5,#{PRESS}];dmb ish;tst r6,#1;beq done;
        {photo()}
        ldr r0,[r5,#{CONFIRMED}];cmp r0,r6;bne done;dmb ish;
        {c('r0', AF_ACTIVATION)}{n(0x101993DE)}cmp r0,#1;bne cancel;
        {held}
        ldr r0,[r5,#{PRESS}];cmp r0,r6;bne done;
        ldr r0,[r4,#{BUSY}];cmp r0,#0;beq play;cmp r0,#2;blo cancel;cmp r0,#4;bhi cancel;
        ldr r1,[r5,#{PLAYING}];cmp r1,#{AUTO};bne cancel;
        ldr r1,[r4,#{PENDING}];cmp r1,#0;bne cancel;
        cmp r0,#3;bne done;ldr r0,[r5,#{STOP_SENT}];cmp r0,r6;beq done;
        str r6,[r5,#{STOP_SENT}];mov r0,r4;{call('stop')}b done;
        play:mov r0,r4;mov r1,r6;{call('half_play')}b done;
        cancel:add r0,r5,#{PRESS};mov r1,r6;subs r2,r6,#1;{call('cas')}
        done:pop {{r4-r6,pc}};"""
    # r0 main state, r1 armed generation (zero only for manual preview).
    # Keep a confirmed press while stock audio drains. The time limit is
    # relative to the first success, even if AF-C keeps reporting success.
    # Consume the press before submitting once. Never retry a queued job.
    play = f"""
        push {{r4-r6,lr}};mov r4,r0;mov r6,r1;ldr r5,[r4,#{HALF_BUFFER}];
        cmp r6,#0;beq ready;
        ldr r0,[r5,#{ENABLED}];cmp r0,#0;beq cancel;
        ready:ldr r0,[r5,#{LENGTH}];cmp r0,#0;beq cancel;
        {c('r0', 0x188C)}{n(0x101993DE)}cmp r0,#0;bne cancel;
        {c('r0', SPEAKER)}ldrb r3,[r0];cmp r6,#0;bne auto;
        cmp r3,#0;bne busy;b claim;
        auto:{held}
        ldr r0,[r5,#{PRESS}];cmp r0,r6;bne done;
        ldr r0,[r5,#{WAIT_AUDIO}];cmp r0,r6;beq deadline;
        cmp r3,#0;beq consume;
        str r6,[r5,#{WAIT_AUDIO}];{count('r5', DELAYED, 'r0')}
        deadline:{c('r0', MS_CLOCK)}ldr r0,[r0];ldr r1,[r5,#{FOCUS_MS}];subs r0,r0,r1;
        cmp r0,#{SPEAKER_WAIT_MS};bhs cancel;cmp r3,#0;bne done;
        consume:add r0,r5,#{PRESS};mov r1,r6;subs r2,r6,#1;{call('cas')}cmp r0,#1;bne done;
        claim:add r0,r4,#{BUSY};movs r1,#0;movs r2,#2;{call('cas')}cmp r0,#1;bne busy;
        movs r0,#{AUTO};cmp r6,#0;it eq;moveq r0,#{PREVIEW};
        str r0,[r5,#{PLAYING}];dmb ish;mov r0,r4;{call('queue')}
        cmp r6,#0;beq done;cmp r0,#1;bne done;{count('r5', QUEUED, 'r0')}b done;
        cancel:cmp r6,#0;beq busy;
        add r0,r5,#{PRESS};mov r1,r6;subs r2,r6,#1;{call('cas')}b done;
        busy:cmp r6,#0;bne done;movs r0,#5;str r0,[r4,#{RESULT}];
        done:pop {{r4-r6,pc}};"""
    # One lazy allocation, kept for the session like the main sound state.
    # Publish only after clearing the header. The data buffers use DMA.
    alloc = f"""
        push {{r4-r6,lr}};mov r4,r0;ldr r0,[r4,#{HALF_BUFFER}];cmp r0,#0;bne done;
        {c('r0', STATE_SIZE + 63)}movs r1,#0;{n(0x10211F4C)}cmp r0,#0;beq failed;
        mov r6,r0;adds r0,#63;bic r5,r0,#63;mov r0,r5;movs r1,#128;{n(0x10199C40)}
        mvn r0,#0;str r0,[r5,#112];dmb ish;
        add r0,r4,#{HALF_BUFFER};movs r1,#0;mov r2,r5;{call('cas')}cmp r0,#1;beq loaded;
        mov r0,r6;{n(0x10211F5E)}
        loaded:ldr r0,[r4,#{HALF_BUFFER}];cmp r0,#0;bne done;
        failed:movs r1,#7;str r1,[r4,#{RESULT}];movs r0,#0;
        done:pop {{r4-r6,pc}};"""
    # r0 choice (0 OFF, 1 HALF.WAV, 2..6 existing slots), r1 main.
    select = f"""
        push {{r4-r6,lr}};mov r4,r0;mov r5,r1;
        cmp r4,#0;bne load;ldr r6,[r5,#{HALF_BUFFER}];cmp r6,#0;beq done;b store;
        load:cmp r4,#{MAX_CHOICE};bls valid;movs r0,#3;str r0,[r5,#{RESULT}];b done;
        valid:mov r0,r5;{call('half_alloc')}cmp r0,#0;beq done;mov r6,r0;
        subs r0,r4,#2;it mi;movmi r0,#{HALF_FILE};mov r1,r6;{call('load_buffer')}
        cmp r0,#1;bne done;
        store:ldr r0,[r6,#{PRESS}];bic r0,r0,#1;adds r0,#2;str r0,[r6,#{PRESS}];
        movs r0,#0;str r0,[r6,#{CONFIRMED}];str r0,[r6,#{WAIT_IDLE}];dmb ish;str r4,[r6,#{ENABLED}];
        done:pop {{r4-r6,pc}};"""
    # Fourth WLS1 payload word: low byte choice, next byte volume. Old
    # builds zero it. Reject reserved bits and out-of-range values together.
    restore = f"""
        push {{r4-r6,lr}};mov r4,r0;mov r5,r1;cmp r4,#0;beq done;
        uxtb r6,r4;cmp r6,#{MAX_CHOICE};bhi done;lsrs r4,r4,#8;cmp r4,#{len(VOLUME_LEVELS) - 1};bhi done;
        mov r0,r5;{call('half_alloc')}cmp r0,#0;beq done;str r4,[r0,#{VOLUME}];
        mov r0,r6;mov r1,r5;{call('half_select')}
        done:pop {{r4-r6,pc}};"""
    preview = f"""
        push {{r4,lr}};mov r4,r0;{call('half_alloc')}cmp r0,#0;beq done;
        ldr r1,[r0,#{ENABLED}];cmp r1,#0;bne play;
        mov r1,r0;movs r0,#{HALF_FILE};{call('load_buffer')}cmp r0,#1;bne done;
        play:mov r0,r4;movs r1,#0;{call('half_play')}
        done:pop {{r4,pc}};"""
    return dict(
        half_keys=keys,
        half_request=request,
        half_af=af,
        half_tick=tick,
        half_play=play,
        half_alloc=alloc,
        half_select=select,
        half_restore=restore,
        half_preview=preview,
    )
