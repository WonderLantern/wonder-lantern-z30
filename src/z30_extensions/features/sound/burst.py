# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Segmented C20/C30 playback. The Z8 C sample is a local build input."""

import hashlib
import io
import struct
import wave
from pathlib import Path

from ...assembly import assemble, constant as c, invoke as n
from ..gyro.native import emit, pack
from ..menu.layout import BUSY
from .half_press import SPEAKER

FRAMES = 1920  # 40 ms, 48 kHz stereo s16
SHORT = 1024  # leave a quiet gap between the C30 transients
Z8_FILE = 'Z8-C.wav'
PCM_SHA256 = '683fe585d8b82738d5704423d5354010670cbd227c06e3078cfcf14169a04c0e'


def read_z8_wav(path):
    """Validate the exact 40 ms Type C resource before embedding it."""
    with Path(path).open('rb') as handle:
        data = handle.read(65537)
    if len(data) > 65536:
        raise ValueError(f'{path}: expected a short Z8 C WAV (64 KiB maximum)')
    try:
        with wave.open(io.BytesIO(data), 'rb') as audio:
            if audio.getparams()[:4] != (2, 2, 48000, FRAMES):
                raise ValueError(f'{path}: expected 40 ms of stereo 16-bit 48 kHz PCM')
            pcm = audio.readframes(FRAMES)
    except (wave.Error, EOFError, struct.error) as exc:
        raise ValueError(f'{path}: invalid Z8 C WAV') from exc
    if hashlib.sha256(pcm).hexdigest() != PCM_SHA256:
        raise ValueError(f'{path}: not the verified Z8 Type C sample')
    return pcm


def builtin_click():
    """Use the builder's original first shutter example without an SD read."""
    from ...sound_wav import HEADER_SIZE, example_wav

    samples = struct.unpack_from('<321h', example_wav(1), HEADER_SIZE)
    pcm = bytearray()
    for left, right in zip(samples, samples[1:]):
        for phase in range(6):
            value = left + (right - left) * phase // 6
            pcm.extend(struct.pack('<hh', value, value))
    return fade(pcm, FRAMES)


def clips(pcm):
    if len(pcm) != FRAMES * 4:
        raise ValueError('Expected 40 ms of stereo 16-bit 48 kHz PCM')
    return pcm, fade(pcm, SHORT)


def fade(pcm, frames):
    # Preserve pitch and onset. Fade the final 2 ms of the shorter cut.
    cut = bytearray(pcm[: frames * 4])
    for i in range(96):
        pos = (frames - 1 - i) * 4
        left, right = struct.unpack_from('<hh', cut, pos)
        struct.pack_into('<hh', cut, pos, round(left * i / 95), round(right * i / 95))
    return bytes(cut)


# The stock playback service ended a 240576-sample request after ~916 ms
# and an 86976-sample request after ~447 ms. Keep every DMA under 65536
# stereo frames. Leave room for teardown and startup inside a quiet gap.
STRIDES = (2400 * 4, 1600 * 4)
BLOCK = (25, 27)
BRIDGE = 448


def reserve(plan, layout, limits):
    lab = layout['lab']
    if (layout['size'], lab[10], lab[41], lab[47], lab[0]) != (153888, 108428, 121416, 110464, 2096):
        raise ValueError('Unexpected burst controller audio ABI')
    state = plan.tail_base + layout['state']
    plan.alloc(bytes(-plan.address % 64))
    pcm = plan.burst_sound if plan.burst_sound is not None else builtin_click()
    enabled = True  # Both the synthesized Click and optional local cue start on.
    samples = [(plan.alloc(data), len(data)) for data in (*clips(pcm), fade(pcm, BRIDGE))]
    counts = (limits['C20'], limits['C30'])
    capacity = max(stride * count for stride, count in zip(STRIDES, counts))
    stream = plan.alloc(bytes(capacity))
    rows = []
    for mode, (stride, count, block) in enumerate(zip(STRIDES, counts, BLOCK)):
        if count % block or stride * block >= 65536 * 4:
            raise ValueError('Unexpected PCM block length')
        rows.append(pack(plan.address, count))
        for i in range(count):
            # Shorten only the tail preceding a handoff. At the end of
            # the group let the original cue ring out to its normal length.
            boundary = (i + 1) % block == 0 and i + 1 < count
            src, size = samples[mode + int(boundary)]
            length = 0
            if i % block == 0:
                length = (block - 1) * stride + samples[mode + 1][1] if i + block < count else block * stride
            dest = stream + i * stride
            if (dest | src | size | length) & 63 or size > stride:
                raise ValueError('Unaligned or overlapping PCM slots')
            plan.alloc(pack(dest, src, size, length))
    plan.burst_audio = dict(
        stream=stream,
        capacity=capacity,
        table=plan.alloc(bytes(16)),
        samples=plan.alloc(b''.join(rows)),
        # enabled / last admission / owned menu block / dirty / playback started
        switch=plan.alloc(pack(int(enabled), 0, 0, 0, 0)),
        cue='Z8 C' if hashlib.sha256(pcm).hexdigest() == PCM_SHA256 else 'Click',
        default_enabled=enabled,
        block_frames=dict(zip(('C20', 'C30'), BLOCK)),
        wake=plan.alloc(bytes(256)),
        capture_done=state + lab[15],
        state=state,
        mode=plan.tail_base + layout['control'],
        ticket=state + lab[10],
        admitted=state + lab[47] + lab[0],
        edges=state + lab[41],
        limits=limits,
        camera_verified=False,
    )
    return plan.burst_audio


def install(plan, f):
    from .audio import CACHE_CLEAN

    a = plan.burst_audio
    a.update(active=plan.burst_active, pre=plan.fast_pre[1])
    # The sole producer clears the previous group only after its DMA released
    # BUSY. No work in the JPEG/sensor path. Empty slots stay silent on abort.
    a['clear'] = emit(
        plan,
        f"""
        push {{r4-r6,lr}};{c('r4', a['switch'])}ldr r0,[r4,#12];cbz r0,done;
        {n(f['get'])}cbz r0,done;ldr r0,[r0,#{BUSY}];cbnz r0,done;dmb ish;
        {c('r5', a['stream'])}{c('r6', a['capacity'])}
        mov r0,r5;mov r1,r6;{n(0x10199C40)}
        mov r0,r5;mov r1,r6;{n(CACHE_CLEAN)}
        movs r0,#0;str r0,[r4,#12];
        done:pop {{r4-r6,pc}};
    """,
        128,
    )
    # Each admission publishes its TG timestamp first. Never replay an old
    # admission, start in mid-group or write past the last aligned PCM slot.
    tick = f"""
        push {{r4-r10,lr}};{c('r4', a['switch'])}
        {c('r0', a['active'])}ldr r0,[r0];{c('r1', a['state'])}cmp r0,r1;bne done;
        dmb ish;ldr r1,[r0];cmp r1,#1;bne done;
        {c('r1', a['ticket'])}ldr r1,[r1];cmp r1,#2;bne done;
        {c('r1', a['pre'])}ldr r1,[r1];cmp r1,#0;bne done;
        {c('r0', a['mode'])}ldr r5,[r0];subs r5,#1;cmp r5,#1;bhi done;
        {c('r0', a['admitted'])}ldr r6,[r0];ldr r1,[r4,#4];cmp r6,r1;bls done;
        {c('r7', a['samples'])}add r7,r7,r5,lsl #3;ldr r0,[r7,#4];ldr r7,[r7];cmp r6,r0;bhi done;
        str r6,[r4,#4];ldr r0,[r4];cmp r0,#1;bne done;
        dmb ish;subs r6,#1;{c('r0', a['edges'])}ldr r2,[r0,r6,lsl #2];
        mrrc p15,0,r0,r1,c14;subs r0,r0,r2;{c('r1', 12 * 48000)}cmp r0,r1;bhs done;
        add r7,r7,r6,lsl #4;ldr r9,[r7];ldr r10,[r7,#8];
        ldr r0,[r7,#12];cmp r0,#0;beq next;
        cmp r6,#0;bne handoff;
        ldr r0,[r4,#12];cmp r0,#0;bne done;
        {n(f['get'])}mov r8,r0;cmp r0,#0;beq done;b claim;
        handoff:ldr r8,[r4,#8];cmp r8,#0;beq done;
        ldr r0,[r8,#{BUSY}];subs r0,#5;cmp r0,r5;beq retry;
        claim:{c('r0', SPEAKER)}ldrb r0,[r0];cmp r0,#0;bne retry;
        add r0,r8,#{BUSY};movs r1,#0;adds r2,r5,#5;{n(f['cas'])}cmp r0,#1;bne done;
        {c('r0', a['table'])}add r0,r0,r5,lsl #3;ldr r1,[r7,#12];strd r9,r1,[r0];
        movs r0,#0;str r0,[r4,#16];str r0,[r4,#8];movs r0,#1;str r0,[r4,#12];b fill;
        retry:cmp r6,#0;beq done;str r6,[r4,#4];b done;
        next:ldr r8,[r4,#8];cmp r8,#0;beq done;
        ldr r0,[r8,#{BUSY}];subs r0,#5;cmp r0,r5;bne done;
        fill:mov r0,r9;ldr r1,[r7,#4];mov r2,r10;{n(0x10199BDC, thumb=False)}
        mov r0,r9;mov r1,r10;{n(CACHE_CLEAN)}
        ldr r0,[r7,#12];cmp r0,#0;beq done;dmb ish;mov r0,r8;{n(f['queue'])}
        cmp r0,#1;it eq;streq r8,[r4,#8];
        done:pop {{r4-r10,pc}};
    """
    a['tick'] = emit(plan, tick, 448)
    _worker(plan, a)
    return a


def _worker(plan, a):
    # The stock photo IMU loop sleeps for ~50 ms. Use the same event/dispatch
    # ABI as the JPEG workers, but run on the other core below AF and file I/O.
    from ..photo.parallel import DISPATCH, EVENT_CREATE, EVENT_POST, RTOS_SLEEP, TASK_BUILD, TASK_START

    task = a['task'] = plan.alloc(bytes(52))
    config = plan.alloc(pack(2, 32, 8192, 0) + b'WL-BSND\0' + bytes(4))
    ready = plan.alloc(bytes(4))
    entry = emit(plan, f"""push {{r4,lr}};{c('r0', task)}{n(DISPATCH)}pop {{r4,pc}};""", 32)
    gates = f"""
        {c('r0', a['switch'])}ldr r0,[r0];cmp r0,#1;bne done;
        {c('r0', a['active'])}ldr r0,[r0];{c('r1', a['state'])}cmp r0,r1;bne done;
        dmb sy;{c('r0', a['pre'])}ldr r1,[r0];ldr r0,[r0,#12];orrs r0,r1;bne done;
    """
    # One bounded stream split at silent gaps. After an early release let the final 40 ms cue
    # finish, then ask the stock service to stop the remaining silence. Its
    # completion callback alone releases BUSY, including if stop is rejected.
    a['worker'] = emit(
        plan,
        f"""
        push {{r4-r6,lr}};{c('r5', a['switch'])}
        movs r0,#0;str r0,[r5,#4];str r0,[r5,#8];{n(a['clear'])}
        poll:{gates}
        {c('r0', a['ticket'])}ldr r4,[r0];cmp r4,#1;beq standby;cmp r4,#2;bne done;
        {n(a['tick'])}{c('r0', a['capture_done'])}ldr r0,[r0];cmp r0,#0;bne done;
        movs r0,#2;b sleep;
        standby:movs r0,#5;
        sleep:{n(RTOS_SLEEP)}b poll;
        done:ldr r4,[r5,#8];cbz r4,reset;
        movs r0,#100;{n(RTOS_SLEEP)}
        ldr r0,[r5,#16];cbz r0,reset;dmb ish;
        ldr r0,[r4,#{BUSY}];subs r0,#5;cmp r0,#1;bhi reset;
        {n(0x101DBA7C)}
        reset:movs r0,#0;str r0,[r5,#4];str r0,[r5,#8];pop {{r4-r6,pc}};
    """,
        288,
    )
    # Serialized UI arm and menu callbacks only. Create once, park in the
    # dispatcher between groups. A failed audio task never rejects a capture.
    wake = f"""
        push {{r4-r6,lr}};{gates}
        {c('r4', task)}{c('r5', config)}{c('r6', ready)}
        ldr r0,[r6];cmp r0,#1;beq post;cmp r0,#0;bne failed;
        movs r0,#2;str r0,[r6];add r0,r4,#32;add r1,r5,#16;{n(EVENT_CREATE)}
        ldr r0,[r4,#32];cmp r0,#0;ble failed;
        {c('r0', a['worker'] | 1)}str r0,[r4,#44];movs r0,#1;str r0,[r4,#48];
        mov r0,r4;{c('r1', entry | 1)}mov r2,r5;{n(TASK_BUILD)}cmp r0,#0;bne failed;
        ldr r0,[r4];cmp r0,#0;ble failed;
        mov r0,r4;{n(TASK_START)}cmp r0,#0;bne failed;
        movs r0,#1;str r0,[r6];dmb sy;
        post:mov r0,r4;movs r1,#1;{n(EVENT_POST)}cmp r0,#0;beq done;
        failed:{c('r0', a['switch'])}movs r1,#0;str r1,[r0];
        done:pop {{r4-r6,pc}};
    """
    plan.put(a['wake'], assemble(wake, a['wake'], 256))
