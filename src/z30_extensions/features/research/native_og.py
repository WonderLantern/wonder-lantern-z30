# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Experimental square-pixel Full recording on Z30 C1.20, card builds only."""
from ...assembly import assemble, constant, invoke, jump

# Nearest even number of AVC macroblock columns to 2160 * 3840 / 2532.
# The stock serializer writes 27674 instead of 27675 for 3280x2160.
WIDTH, HEIGHT = 3264, 2160
YUV = 0x101468E2
ENCODE = 0x102C9B84
MUX = 0x102EF40A


def add(plan, get, state_offset, preset_offset, full, decoder_class, stats_offset):
    if not plan.card:
        raise ValueError('Native OG requires a research card build')

    def install(site, original, source, label):
        expected = bytes.fromhex(original)
        target = plan.alloc(bytes(112))
        resume = constant('r12', site + len(expected) + 1) + 'bx r12;'
        plan.put(target, assemble(source + resume, target, 112))
        plan.edit(site, jump(site, target, len(expected)), 'Native OG: ' + label, expected)

    # Return Z=1 only for a valid Full preset. The register restore preserves
    # flags. None of these three sites consume flags from the preceding code.
    def match(index):
        # Reuse the inactive legacy tkhd statistics area. Counts are per
        # constructor, not per video frame, and are never used as guards.
        return f'''push {{r0-r3,r12,lr}};{invoke(get)}cmp r0,#0;beq missing;
            {constant('r1', state_offset + preset_offset)}ldr r2,[r0,r1];cmp r2,#{full};bne done;
            {constant('r1', state_offset + stats_offset + index * 4)}ldr r2,[r0,r1];
            add.w r2,r2,#1;str r2,[r0,r1];b done;
        missing:cmp r0,#{full};
        done:pop {{r0-r3,r12,lr}};'''

    # Change only the active rectangle in the 4K destination. Keep the
    # original 3984 pitch, 128 offset, UV plane and split-job allocation.
    install(YUV, '8021 e184 40f69070 e083', f'''
        {match(0)}bne stock;movw r0,#{WIDTH};strh r0,[r4,#0x22];
    stock:movs r1,#128;strh r1,[r4,#0x26];movw r0,#3984;strh r0,[r4,#0x1e];
    ''', '4K YUV destination')

    # The stock caller passes lr in r2 to the hardware parameter constructor.
    # Leave the resolution class, GOP, rate control and reference pools alone.
    install(ENCODE, '40f6007e 40f67003', f'''
        {match(1)}movw lr,#3840;bne height;movw lr,#{WIDTH};
    height:movw r3,#{HEIGHT};
    ''', '4K AVC constructor input')

    # Keep the original 4K mode through the stock metadata classifiers.
    # Change the mux object's private copy before both tkhd and avc1 read it.
    install(MUX, '0a68 c0f83024 4a68 c0f83424', f'''
        ldr r2,[r1];cmp r2,#3840;bne store;
        ldr r3,[r1,#4];cmp r3,#{HEIGHT};bne store;
        {match(2)}bne store;movw r2,#{WIDTH};
    store:str.w r2,[r0,#0x430];ldr r2,[r1,#4];str.w r2,[r0,#0x434];
    ''', 'MOV/MP4 video dimensions')

    # On both start and restart an unknown width otherwise selects 1080p
    # buffers. Route this pair to the existing 4K height check, keeping the
    # actual dimensions intact for the scaler and UV address calculation.
    install(decoder_class, 'b0f5805f 0246 40f67003', f'''
        mov r2,r0;movw r3,#{HEIGHT};movw r12,#{WIDTH};cmp r0,r12;
        beq checked;cmp.w r0,#4096;
    checked:
    ''', 'decoder pool classification')
    return dict(coded=[WIDTH, HEIGHT], display=[WIDTH, HEIGHT], preset=full,
                yuv=hex(YUV), encoder=hex(ENCODE), mux=hex(MUX),
                decoder_class=hex(decoder_class), native_stats_offset=stats_offset,
                camera_verified=False)
