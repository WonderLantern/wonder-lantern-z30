# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research (card builds): movie slow shutter P1 -- slow Tv in the movie live view only (2026-12-10).

docs/movie-slow-shutter-research.md. The sensor task hands the timing message
MESSAGE (0x3C bytes: +8 Tv unit, +0xC Tv, +0x24 frame-rate setting, +0x38 policy)
to the native handler 0x10117C30 on event bit 0x10. With policy 0 the native code
0x1013EE1E lowers the sensor frame rate when the Tv is slower than the frame
(1/15 -> 14.985 fps, 1/8 -> 7.49, 1/4 -> 3.75; P0, 2026-12-10: policy 0 in every
movie live view, the stock Tv never slower than 1/25).

The 12 bytes at SITE (add.w r0, r8, #4; bl 0x10117C30; bl 0x100EFA74) jump to
`slow_timing`, which does the same, except that it hands the handler a private
copy of the message with Tv = CHOICE when all of these hold (as Z7II's
movie_slow_shutter live_timing does; the producer's message is never written):
  * CHOICE (state +4, Tv in 1/192 EV, 0 = off) is set -- written over USB with
    Poke32 (tools/slow_shutter_probe.py p1-set), never by the camera;
  * the sensor request type is 6 (4K) or 7 (1080p), the message's frame-rate
    setting 4..6 (30/25/24p) and policy 0;
  * the recorder state byte REC (0xC18C9D70 +1, 1 while a clip records, 0 idle;
    0x102874E8, imu_embedding.c) is 0, or KEEP_REC (state +0x1C) is set: the P2
    experiment that keeps the slow Tv while recording (what the stock recorder
    does with a 7.5 fps sensor; camera 2026-12-10: policy stays 0 while recording);
  * the message's Tv unit is 192 and its Tv is faster than CHOICE.
A message is logged in a 64-entry ring (state +0x40, 16 bytes each) when it differs
from the last logged one (Tv, unit, type, recorder state, setting, policy, override;
a message comes every frame, so logging every one kept only the last two seconds,
camera 2026-12-10). REC_CALLS counts calls while the recorder state is not 0. So the
policy and the recorder state around a clip's start and stop can be read after the
clip (P0 could not: the camera does not record with USB connected).

Not handled (P2): restoring the stock Tv when a clip starts without a new timing
message. Set CHOICE to 0 and turn the dial once before recording.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump

SITE = 0x100F0016
STOCK = bytes.fromhex('08f10400 27f009fe fff729fd')   # add.w r0,r8,#4; bl 0x10117C30; bl 0x100EFA74
RESUME = 0x100F0022
HANDLER = 0x10117C30
AFTER = 0x100EFA74
REQUEST = 0xC18E4EBC
REC = 0xC18C9D71
MS_CLOCK = 0xC18EB098

MAGIC = 0x31504C53          # 'SLP1'
CHOICE, CALLS, OVERRIDES, INDEX, RESULT, REC_CALLS, KEEP_REC = 4, 8, 0xC, 0x10, 0x14, 0x18, 0x1C
SCRATCH, LAST = 0x20, 0x30     # 12 bytes each: an entry's +4..+15 (the call number byte stays 0)
RING, ENTRIES, ENTRY = 0x40, 64, 16
# Stop latch (VFR study): the first non-zero stop reason of the record task
# (byte [0xC18110C0 + 1]: 1 user, 2 length 0x200, 3 video queue 0x400, 4 output queue 0x800,
# 5 error 0x1000) with the recorder state in bits 8..15 and the encoded frame count
# [0xC1F68D90 + 0x6C] in bits 16..31; STOP_MS holds the ms clock. The probe clears it.
STOP, STOP_MS = 0x2C, 0x3C
REC_CONTROL = 0xC18110C0
STATE_BYTES = RING + ENTRIES * ENTRY
# Ring entry: +0 ms clock, +4 message Tv, +8 message Tv unit (u16), +10 request type,
# +11 recorder state, +12 message setting, +13 message policy, +14 overridden, +15 call number (low byte)
CHOICES = {'off': 0, '1/15': 750, '1/8': 576, '1/4': 384}
CODE_BYTES = 384


def source(state):
    return f'''
        add.w r0, r8, #4;
        bl slow_timing;
        {n(AFTER)}
        {c('r12', RESUME | 1)} bx r12;
    slow_timing:
        push {{r4, r5, r6, r7, lr}};
        sub sp, #0x44;
        mov r4, r0;
        {c('r5', state)}
        ldr r0, [r5, #{CALLS}]; adds r0, #1; str r0, [r5, #{CALLS}];
        movs r7, #0;
        ldr r6, [r5, #{CHOICE}];
        cmp r6, #0; beq log;
        {c('r1', REQUEST)} ldrb r1, [r1];
        cmp r1, #6; beq type_ok; cmp r1, #7; bne log;
    type_ok:
        ldrb r1, [r4, #0x24]; subs r1, #4; cmp r1, #2; bhi log;
        ldrb r1, [r4, #0x38]; cmp r1, #0; bne log;
        {c('r1', REC)} ldrb r1, [r1]; cbz r1, rec_ok;
        ldr r1, [r5, #{KEEP_REC}]; cmp r1, #0; beq log;
    rec_ok:
        ldrh r1, [r4, #8]; cmp r1, #0xC0; bne log;
        ldr r1, [r4, #0xC]; cmp r1, r6; ble log;
        movs r2, #0;
    copy:
        ldr r3, [r4, r2]; str r3, [sp, r2]; adds r2, #4; cmp r2, #0x3C; blo copy;
        str r6, [sp, #0xC];
        movs r7, #1;
        ldr r0, [r5, #{OVERRIDES}]; adds r0, #1; str r0, [r5, #{OVERRIDES}];
    log:
        add.w r0, r5, #{SCRATCH};
        ldr r1, [r4, #0xC]; str r1, [r0];
        ldrh r1, [r4, #8]; strh r1, [r0, #4];
        {c('r1', REQUEST)} ldrb r1, [r1]; strb r1, [r0, #6];
        {c('r1', REC)} ldrb r1, [r1]; strb r1, [r0, #7];
        cbz r1, idle;
        ldr r1, [r5, #{REC_CALLS}]; adds r1, #1; str r1, [r5, #{REC_CALLS}];
    idle:
        ldrb r1, [r4, #0x24]; strb r1, [r0, #8];
        ldrb r1, [r4, #0x38]; strb r1, [r0, #9];
        strb r7, [r0, #10];
        movs r1, #0; strb r1, [r0, #11];
        ldr r1, [r5, #{SCRATCH}]; ldr r2, [r5, #{LAST}]; cmp r1, r2; bne new;
        ldr r1, [r5, #{SCRATCH + 4}]; ldr r2, [r5, #{LAST + 4}]; cmp r1, r2; bne new;
        ldr r1, [r5, #{SCRATCH + 8}]; ldr r2, [r5, #{LAST + 8}]; cmp r1, r2; beq logged;
    new:
        ldr r0, [r5, #{INDEX}]; adds r1, r0, #1; str r1, [r5, #{INDEX}];
        and r0, r0, #{ENTRIES - 1}; lsls r0, r0, #4; add r0, r5; adds r0, #{RING};
        {c('r1', MS_CLOCK)} ldr r1, [r1]; str r1, [r0];
        ldr r1, [r5, #{SCRATCH}]; str r1, [r0, #4]; str r1, [r5, #{LAST}];
        ldr r1, [r5, #{SCRATCH + 4}]; str r1, [r0, #8]; str r1, [r5, #{LAST + 4}];
        ldr r1, [r5, #{SCRATCH + 8}]; str r1, [r0, #12]; str r1, [r5, #{LAST + 8}];
        ldr r1, [r5, #{CALLS}]; strb r1, [r0, #15];
    logged:
        ldr r1, [r5, #{STOP}]; cbnz r1, latched;
        {c('r2', REC_CONTROL)} ldrb r1, [r2, #1]; cbz r1, latched;
        ldrb r3, [r2]; orr r1, r1, r3, lsl #8;
        {c('r2', RECORD_BLOCK)} ldr r3, [r2, #0x6C]; orr r1, r1, r3, lsl #16;
        str r1, [r5, #{STOP}];
        {c('r2', MS_CLOCK)} ldr r2, [r2]; str r2, [r5, #{STOP_MS}];
    latched:
        mov r0, r4;
        cmp r7, #0; beq call; mov r0, sp;
    call:
        {n(HANDLER)}
        str r0, [r5, #{RESULT}];
        add sp, #0x44;
        pop {{r4, r5, r6, r7, pc}};
    '''


# P2 counting probe (2026-12-10): the frame upload 0x102ACCB2(request) pushes each YUV
# descriptor of request {descriptors, count, repeats} repeats + 1 times into the video
# queue (docs/movie-slow-shutter-research.md, P2 static analysis). Its 10-byte prologue
# jumps to `upload_count`, which counts calls by caller (the return addresses of the three
# graph callbacks) and, while recording, the request fields, the queue depth (lists 0 + 1)
# and the interval between calls; then it runs the prologue and resumes.
#
# P2 repeats (2026-12-10, camera: every 1080p recorded frame comes from the callback at
# 0x1009ED8A, one descriptor, no repeats, at most 9 queue entries): when KEEP_REC bit 0
# is set (and bit 1, NO_REPEAT, is clear), the choice is set, the call is from that
# callback with {1 descriptor, 0 repeats}, the sensor request is 1080p (type 7) at
# 30/25/24p and its frame period (+0xA0 lines x +0xA8 line length, 72 MHz ticks) is
# longer than the output period, the hook adds sensor - output ticks to a credit and
# sets request[2] to the number of whole output frames in it (at most MAX_REPEATS); the
# native upload then queues the same buffer repeats + 1 times. When the queue (lists 0 + 1)
# would reach QUEUE_LIMIT it adds no repeats and drops the credit.
UPLOAD = 0x102ACCB2
UPLOAD_STOCK = bytes.fromhex('2de9f04f 544d 8046 89b0')   # push.w {r4-r11,lr}; ldr r5,=0xC18110C0; mov r8,r0; sub sp,#0x24
UPLOAD_RESUME = 0x102ACCBC
UPLOAD_STATE = 0xC18110C0
VIDEO_QUEUE = 0xC1F68C6C
QUEUE_COUNT = 0x10483C6A
SITES = (0x1009ED8E, 0x100A6A06, 0x100A6A44)   # return addresses in the three graph callbacks
UP_MAGIC = 0x314C5055       # 'UPL1'
UP_CALLS, UP_SITES, UP_OTHER, UP_REC_CALLS, UP_LR = 4, 8, 0x14, 0x18, 0x1C
UP_COUNT, UP_REPEATS, UP_MAX_DEPTH, UP_DEPTH, UP_LAST_MS, UP_MAX_GAP, UP_ODD = 0x20, 0x24, 0x28, 0x2C, 0x30, 0x34, 0x38
UP_MIN_GAP, UP_DESC = 0x3C, 0x40
UP_ADDED, UP_REP_FRAMES, UP_CLIPPED, UP_PERIOD, UP_CREDIT, UP_LAST_SET, UP_SKIP = 0x60, 0x64, 0x68, 0x6C, 0x70, 0x74, 0x78
UP_RING = 0x7C              # address of the sample ring (written at build time)
UP_BYTES = 0x80
# Diagnostic sample ring (2026-12-10, experiment 2 stalled after 45 encoded frames): one
# 32-byte sample per upload while recording, after the repeat decision. Ring: +0 index,
# then SAMPLES entries: +0 ms, +4 list 0 count (u8), +5 list 1 count, +6 repeats set,
# +7 the record task's skip counter, +8 its submitted-frame counter ([0xC1F68D90 + 8]),
# +0xC [0xC1F68D90 + 0xC], +0x10 list 0 head Y, +0x14 list 1 head Y, +0x18 list 0 head
# repeat flag (u8), +0x19 list 1 head repeat flag, +0x1A 0x55 (written), +0x1C this upload's Y.
QUEUE_PEEK = 0x10483C18
RECORD_BLOCK = 0xC1F68D90
SAMPLES, SAMPLE = 128, 32
RING_BYTES = 4 + SAMPLES * SAMPLE
UP_CODE_BYTES = 960
NO_REPEAT = 2               # KEEP_REC bit 1: slow while recording, without repeats (experiment 1)
MAX_REPEATS, QUEUE_LIMIT = 15, 48     # the native recorder posts 0x400 at 50 entries with repeats
# Output frame period in 72 MHz ticks for the request's frame-rate setting 4/5/6 (29.97/25/23.976p)
OUTPUT_TICKS = (2402400, 2880000, 3003000)
SKIP_COUNTER = 0xC1F68D94   # the record task's repeat skip counter ([0xC1F68D90 + 4], 0x102AC2EA)


def upload_source(state, slow_state, table):
    checks = ''.join(f'''
        {c('r1', ret | 1)} cmp lr, r1; bne not_{i};
        ldr r0, [r5, #{UP_SITES + 4 * i}]; adds r0, #1; str r0, [r5, #{UP_SITES + 4 * i}]; b counted;
    not_{i}:''' for i, ret in enumerate(SITES))
    return f'''
        push {{r0-r7, lr}};
        mov r4, r0;
        {c('r5', state)}
        ldr r0, [r5, #{UP_CALLS}]; adds r0, #1; str r0, [r5, #{UP_CALLS}];
        str lr, [r5, #{UP_LR}];
        {checks}
        ldr r0, [r5, #{UP_OTHER}]; adds r0, #1; str r0, [r5, #{UP_OTHER}];
    counted:
        ldr r1, [r4]; cbz r1, no_desc;
        add.w r2, r5, #{UP_DESC}; movs r3, #0;
    copy:
        ldr r0, [r1, r3]; str r0, [r2, r3]; adds r3, #4; cmp r3, #0x1C; blo copy;
    no_desc:
        {c('r1', REC)} ldrb r1, [r1];
        cmp r1, #0; bne recording;
        movs r0, #0; str r0, [r5, #{UP_LAST_MS}]; str r0, [r5, #{UP_CREDIT}];
        b done;
    recording:
        ldr r0, [r5, #{UP_REC_CALLS}]; adds r0, #1; str r0, [r5, #{UP_REC_CALLS}];
        ldr r1, [r4, #4]; str r1, [r5, #{UP_COUNT}];
        ldr r2, [r4, #8]; str r2, [r5, #{UP_REPEATS}];
        cmp r1, #1; bne odd; cmp r2, #0; beq even;
    odd:
        ldr r0, [r5, #{UP_ODD}]; adds r0, #1; str r0, [r5, #{UP_ODD}];
    even:
        {c('r0', VIDEO_QUEUE)} movs r1, #0; {n(QUEUE_COUNT)} mov r6, r0;
        {c('r0', VIDEO_QUEUE)} movs r1, #1; {n(QUEUE_COUNT)} add r6, r0;
        str r6, [r5, #{UP_DEPTH}];
        ldr r0, [r5, #{UP_MAX_DEPTH}]; cmp r6, r0; bls depth_ok; str r6, [r5, #{UP_MAX_DEPTH}];
    depth_ok:
        {c('r0', SKIP_COUNTER)} ldr r0, [r0];
        ldr r1, [r5, #{UP_SKIP}]; cmp r0, r1; bls skip_ok; str r0, [r5, #{UP_SKIP}];
    skip_ok:
        {c('r7', slow_state)}
        ldr r0, [r7, #{KEEP_REC}]; tst r0, #1; beq no_repeat; tst r0, #{NO_REPEAT}; bne no_repeat;
        ldr r0, [r7, #{CHOICE}]; cmp r0, #0; beq no_repeat;
        ldr r0, [r5, #{UP_LR}]; {c('r1', SITES[0] | 1)} cmp r0, r1; bne no_repeat;
        ldr r0, [r4, #4]; cmp r0, #1; bne no_repeat;
        ldr r0, [r4, #8]; cmp r0, #0; bne no_repeat;
        {c('r7', REQUEST)}
        ldrb r0, [r7]; cmp r0, #7; bne no_repeat;
        ldrb r0, [r7, #0x5F]; subs r0, #4; cmp r0, #2; bhi no_repeat;
        {c('r1', table)} ldr.w r3, [r1, r0, lsl #2];
        ldr.w r0, [r7, #0xA0]; ldrh.w r1, [r7, #0xA8]; muls r0, r1, r0;
        str r0, [r5, #{UP_PERIOD}];
        add.w r1, r3, r3, lsr #5; cmp r0, r1; bls not_slow;
        ldr r2, [r5, #{UP_CREDIT}]; add r2, r0; subs r2, r2, r3;
        movs r1, #0;
    count_repeats:
        cmp r2, r3; blt counted_repeats;
        cmp r1, #{MAX_REPEATS}; bhs counted_repeats;
        subs r2, r2, r3; adds r1, #1; b count_repeats;
    counted_repeats:
        adds r0, r6, r1; adds r0, #1; cmp r0, #{QUEUE_LIMIT}; blo room;
        ldr r0, [r5, #{UP_CLIPPED}]; add r0, r1; str r0, [r5, #{UP_CLIPPED}];
        movs r1, #0; movs r2, #0;
    room:
        str r2, [r5, #{UP_CREDIT}];
        str r1, [r5, #{UP_LAST_SET}];
        str r1, [r4, #8];
        cmp r1, #0; beq no_repeat;
        ldr r0, [r5, #{UP_ADDED}]; add r0, r1; str r0, [r5, #{UP_ADDED}];
        ldr r0, [r5, #{UP_REP_FRAMES}]; adds r0, #1; str r0, [r5, #{UP_REP_FRAMES}];
        b no_repeat;
    not_slow:
        movs r0, #0; str r0, [r5, #{UP_CREDIT}];
    no_repeat:
        ldr r7, [r5, #{UP_RING}];
        ldr r0, [r7]; adds r1, r0, #1; str r1, [r7];
        and r0, r0, #{SAMPLES - 1}; lsls r0, r0, #5; add r7, r0; adds r7, #4;
        {c('r0', MS_CLOCK)} ldr r0, [r0]; str r0, [r7];
        {c('r0', VIDEO_QUEUE)} movs r1, #0; {n(QUEUE_COUNT)} strb r0, [r7, #4];
        {c('r0', VIDEO_QUEUE)} movs r1, #1; {n(QUEUE_COUNT)} strb r0, [r7, #5];
        ldr r0, [r4, #8]; strb r0, [r7, #6];
        {c('r1', RECORD_BLOCK)}
        ldr r0, [r1, #4]; strb r0, [r7, #7];
        ldr r0, [r1, #8]; str r0, [r7, #8];
        ldr r0, [r1, #0xC]; str r0, [r7, #0xC];
        movs r0, #0; str r0, [r7, #0x10]; str r0, [r7, #0x14]; str r0, [r7, #0x18];
        movs r0, #0x55; strb r0, [r7, #0x1A];
        ldr r1, [r4]; cbz r1, no_src; ldr r0, [r1, #0x14]; str r0, [r7, #0x1C];
    no_src:
        sub sp, #8;
        {c('r0', VIDEO_QUEUE)} movs r1, #0; mov r2, sp; {n(QUEUE_PEEK)}
        cbz r0, no_head0;
        ldr r1, [sp]; cbz r1, no_head0;
        ldr r0, [r1, #0x14]; str r0, [r7, #0x10]; ldrb r0, [r1, #0x1C]; strb r0, [r7, #0x18];
    no_head0:
        {c('r0', VIDEO_QUEUE)} movs r1, #1; mov r2, sp; {n(QUEUE_PEEK)}
        cbz r0, no_head1;
        ldr r1, [sp]; cbz r1, no_head1;
        ldr r0, [r1, #0x14]; str r0, [r7, #0x14]; ldrb r0, [r1, #0x1C]; strb r0, [r7, #0x19];
    no_head1:
        add sp, #8;
        {c('r0', MS_CLOCK)} ldr r0, [r0];
        ldr r1, [r5, #{UP_LAST_MS}]; str r0, [r5, #{UP_LAST_MS}];
        cbz r1, done;
        subs r2, r0, r1;
        ldr r3, [r5, #{UP_MAX_GAP}]; cmp r2, r3; bls gap_max_ok; str r2, [r5, #{UP_MAX_GAP}];
    gap_max_ok:
        ldr r3, [r5, #{UP_MIN_GAP}]; cmp r2, r3; bhs done; str r2, [r5, #{UP_MIN_GAP}];
    done:
        pop.w {{r0-r7, lr}};
        push.w {{r4-r11, lr}};
        {c('r5', UPLOAD_STATE)}
        mov r8, r0;
        sub sp, #0x24;
        {c('r12', UPLOAD_RESUME | 1)} bx r12;
    '''


def add_upload_count(plan, slow_state):
    if plan.image.read(UPLOAD, len(UPLOAD_STOCK)) != UPLOAD_STOCK:
        raise ValueError('Unexpected stock bytes at the frame upload 0x102ACCB2')
    table = plan.alloc(struct.pack('<3I', *OUTPUT_TICKS))   # before the state: the probe finds it at code - UP_BYTES
    ring = plan.alloc(bytes(RING_BYTES))
    state = plan.alloc(struct.pack('<I', UP_MAGIC) + bytes(UP_MIN_GAP - 4) + struct.pack('<I', 0xFFFFFFFF)
                       + bytes(UP_RING - UP_MIN_GAP - 4) + struct.pack('<I', ring))
    code = plan.alloc(bytes(UP_CODE_BYTES))
    plan.put(code, assemble(upload_source(state, slow_state, table), code, UP_CODE_BYTES))
    plan.edit(UPLOAD, jump(UPLOAD, code, len(UPLOAD_STOCK)), 'slow-preview upload counter and repeats', expected=UPLOAD_STOCK)
    return state, code


# VFR study (2026-12-10): a slow clip stops by itself after about 9 s, and the record
# task's stop latch says "user stop" (reason 1): the movie app task (0x10286460, event
# group 0xC2908550, state 0xC18C9D70) told the movie control task to stop. Its stop
# requests are event 0x20 (the stop API 0x102872CE, called from the UI 0x101609A4 /
# 0x101638A2) and 0x1000 (warning code 5 from the movie control callback 0x10286D0E, with
# the sub-reason byte [0xC2908A78 + 0xC]); 0x100/0x200/0x400/0x2000 are warnings 1/2/3/6.
# The 8-byte prologue of the app task's event handler jumps to `app_trace`, which logs
# every event set it handles while the recorder state is not 0 (32-entry ring), then runs
# the prologue and resumes.
APP_TASK = 0x10286460
APP_STOCK = bytes.fromhex('2de9f04f 85b0 0546')   # push.w {r4-r11,lr}; sub sp,#0x14; mov r5,r0
APP_STATE = 0xC18C9D70
APP_INFO = 0xC2908A78
APP_MAGIC = 0x31545041     # 'APT1'
APP_INDEX, APP_RING, APP_ENTRIES, APP_ENTRY = 4, 0x10, 32, 16
APP_BYTES = APP_RING + APP_ENTRIES * APP_ENTRY
# Entry: +0 ms, +4 event bits, +8 app state word [0xC18C9D70] (byte 1 = recorder state),
# +12 sub-reason [0xC2908A78 + 0xC], +13 record task state, +14 record task stop reason
APP_CODE_BYTES = 128


def app_source(state):
    return f'''
        {c('r1', REC)} ldrb r1, [r1]; cmp r1, #0; beq done;
        {c('r2', state)}
        ldr r3, [r2, #{APP_INDEX}]; adds r1, r3, #1; str r1, [r2, #{APP_INDEX}];
        and r3, r3, #{APP_ENTRIES - 1}; lsls r3, r3, #4; add r3, r2; adds r3, #{APP_RING};
        {c('r1', MS_CLOCK)} ldr r1, [r1]; str r1, [r3];
        str r0, [r3, #4];
        {c('r1', APP_STATE)} ldr r1, [r1]; str r1, [r3, #8];
        {c('r1', APP_INFO)} ldrb r1, [r1, #0xC]; strb r1, [r3, #12];
        {c('r1', REC_CONTROL)} ldrb r2, [r1]; strb r2, [r3, #13]; ldrb r2, [r1, #1]; strb r2, [r3, #14];
    done:
        push.w {{r4, r5, r6, r7, r8, r9, r10, r11, lr}};
        sub sp, #0x14;
        mov r5, r0;
        {c('r12', (APP_TASK + len(APP_STOCK)) | 1)} bx r12;
    '''


def add_app_trace(plan):
    if plan.image.read(APP_TASK, len(APP_STOCK)) != APP_STOCK:
        raise ValueError('Unexpected stock bytes at the movie app task handler 0x10286460')
    state = plan.alloc(struct.pack('<I', APP_MAGIC) + bytes(APP_BYTES - 4))   # the probe finds it at code - APP_BYTES
    code = plan.alloc(bytes(APP_CODE_BYTES))
    plan.put(code, assemble(app_source(state), code, APP_CODE_BYTES))
    plan.edit(APP_TASK, jump(APP_TASK, code, len(APP_STOCK)), 'slow-preview movie app event trace', expected=APP_STOCK)
    return state, code


def add(plan):
    if not getattr(plan, 'card', False):
        raise ValueError('slow_preview is a card research build (its state block must be RAM)')
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the sensor timing dispatch')
    state = plan.alloc(struct.pack('<I', MAGIC) + bytes(STATE_BYTES - 4))
    code = plan.alloc(bytes(CODE_BYTES))
    plan.put(code, assemble(source(state), code, CODE_BYTES))
    plan.edit(SITE, jump(SITE, code, len(STOCK)), 'slow-preview timing hook', expected=STOCK)
    upload_state, upload_code = add_upload_count(plan, state)
    app_state, app_code = add_app_trace(plan)
    plan.features['slow_preview'] = dict(
        site=hex(SITE), handler=hex(HANDLER), code=hex(code | 1), state=hex(state),
        state_layout=dict(magic=hex(MAGIC), choice=CHOICE, calls=CALLS, overrides=OVERRIDES,
                          index=INDEX, result=RESULT, rec_calls=REC_CALLS, keep_rec=KEEP_REC, ring=RING, entries=ENTRIES, entry=ENTRY),
        choices=CHOICES, rec_state=hex(REC), request=hex(REQUEST),
        note='Tv rewritten in a private copy of the timing message; movie types 6/7, 30/25/24p, '
             'policy 0, not recording; choice set over USB (Poke32), default off',
        upload_count=dict(site=hex(UPLOAD), code=hex(upload_code | 1), state=hex(upload_state),
                          callers=[hex(r) for r in SITES], queue=hex(VIDEO_QUEUE)),
        app_trace=dict(site=hex(APP_TASK), code=hex(app_code | 1), state=hex(app_state)),
        camera_verified=False)
    return state
