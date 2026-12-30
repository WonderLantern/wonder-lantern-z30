# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Square-pixel 3:2 Full recording on Z30 C1.20, card builds only (docs/open-gate-32-readout.md)."""
from ...assembly import assemble, constant, invoke, jump

# Exactly 3:2, whole 128-pixel scaler tiles (24 x 16). The encoder reads this much of the top left
# of the stock 3840 x 2160 frame (works on camera, 2026-12-22).
WIDTH, HEIGHT = 3072, 2048
STOCK_HEIGHT = 2160
# The scaler keeps writing the stock 3840 x 2160 frame (tile list, buffer and source description are the
# stock ones). Only that job's source margins change, to a rectangle larger than the source: 1.25 source
# pixels per output pixel, both ways, puts CROP, 3:2, into the part the encoder reads.
# The sensor has no picture in the last ~35 of the 2628 source lines; bent by the lens correction they
# were black at the bottom of the frame from source line 2594 on (DSC_2118).
CROP, CROP_AT = (3840, 2560), (70, 2)       # of the 3980 x 2628 source, centred
SOURCE = (3980, 2628)
SPAN = (4800, 2700)                         # what the whole 3840 x 2160 stands for
RIGHT, BOTTOM = SOURCE[0] - CROP_AT[0] - SPAN[0], SOURCE[1] - CROP_AT[1] - SPAN[1]      # -890, -74
TILES, TILE_COLUMNS, TILE_ROWS = (WIDTH // 128, HEIGHT // 128), 32, 18    # used; the list, last row twice
TILE_BYTES = 40
MARGINS = 0x100EF10E    # copies a scaler job's four margins; r0 = request, r1 = job + 12, r12 in use
TILE_LIST = 0x100EF90E  # the 4K movie job has just got its extra last row; r4 = list, r7 = published size
ENCODE = 0x102C9B84
MUX = 0x102EF40C       # right behind the window of features/video/rotation.py; r2 = the width
LEVEL = 0x102DFC46
COVER = 0x1009F888
COVER_SIZE = (1920, 1080)
MONITOR = 0x100E6E0C    # sets up one reduced copy (there are three) of the frame being recorded
MONITOR_SIZE = (720, 476)       # cmos_window.PREVIEW_LCD_H
# Subject detection (faces, bodies, eyes) looks at a 384 x 216 image the capture front end scales from the top of
# its frame: ROM records 0x115A9748 + 0x264 * code, start row and step fixed (read back at 0x2006A370 in standby).
# Stock frames are 16:9, so that is all of them. Open Gate's are taller, and focus, metering and the boxes on the
# screen still take the image as the middle 16:9 of the sensor: everything lands about 20 rows too low.
DETECT_START = 0x100AB43A   # one detection pass takes over its task's settings; r6 = task
SUBJECTS = 0x100AB904       # its finished message; r4 = pass (+0xba image size), r5 = message
# The box on the screen and the focus follow a second, quicker message: the selected subject's face, to which the
# focus task then adds the eye's distance from the face (0x100AFCE8). Received here once per message; r4 = message.
SUBJECT_POINT = 0x10196328
POINT_RECT = 0x0e           # +0x04 image size, +0x08 subject (-1: tracking started by the user, left alone)
DETECT_SIZE = (384, 216)
SUBJECT_LIST, SUBJECT_MAX, SUBJECT_BYTES = 0x38, 24, 0x40       # count, then the entries, in the message
SUBJECT_RECTS = (0x06, 0x18, 0x2c, 0x36)    # face, body, eyes: centre x, y, width, height (int16)
DECODED_UV = 0x1055EDB8     # decoder setup, 4K class: r0 = colour plane offset, r1 = lines
DECODER_SIZE = 0xC1F5C898 + 4       # cmos_window.DECODER_INFO: width, height of the clip being opened
FRAMES, FRAME_RING, FRAME_FLAG, RESTART_FLAG = 0x1053FE78, 0x105408E8, 0x10540D3A, 0x105411BA


def add(plan, get, state_offset, preset_offset, full, decoder_class, stats_offset):
    def install(site, original, source, label, scratch='r12', size=208):
        expected = bytes.fromhex(original)
        target = plan.alloc(bytes(size))
        resume = constant(scratch, site + len(expected) + 1) + f'bx {scratch};'
        plan.put(target, assemble(source + resume, target, size))
        plan.edit(site, jump(site, target, len(expected)), 'Native OG: ' + label, expected)

    # Return Z=1 only for a valid Full preset. The register restore preserves
    # flags. None of these three sites consume flags from the preceding code.
    def match(index):
        # Reuse the inactive legacy tkhd statistics area. Counts are per
        # constructor, not per video frame, and are never used as guards.
        count = '' if index is None else f'''bne done;
            {constant('r1', state_offset + stats_offset + index * 4)}ldr r2,[r0,r1];
            add.w r2,r2,#1;str r2,[r0,r1];'''
        return f'''push {{r0-r3,r12,lr}};{invoke(get)}cmp r0,#0;beq missing;
            {constant('r1', state_offset + preset_offset)}ldr r2,[r0,r1];cmp r2,#{full};{count}
            b done;
        missing:cmp r0,#{full};
        done:pop {{r0-r3,r12,lr}};'''

    # Request +0x34 = 4K movie, +0x3c = source, +0x40 = destination. Only the Full preset has 2628 source lines.
    install(MARGINS, '0369 0b64 4369 4b64 8369 8b64 c369 cb64', f'''
        ldr r3,[r0,#0x10];str r3,[r1,#0x40];ldr r3,[r0,#0x14];str r3,[r1,#0x44];
        ldr r3,[r0,#0x18];str r3,[r1,#0x48];ldr r3,[r0,#0x1c];str r3,[r1,#0x4c];
        ldr r3,[r0,#0x34];cmp r3,#1;bne resume;
        ldr r3,[r0,#0x3c];cmp r3,#0;beq resume;ldrh r3,[r3,#0x24];subw r3,r3,#{SOURCE[1]};cmp r3,#0;bne resume;
        ldr r3,[r0,#0x40];cmp r3,#0;beq resume;ldrh r3,[r3,#0x22];cmp.w r3,#3840;bne resume;
        movs r3,#{CROP_AT[0]};str r3,[r1,#0x40];{constant('r3', RIGHT & 0xffffffff)}str r3,[r1,#0x44];{constant('r3', BOTTOM & 0xffffffff)}str r3,[r1,#0x4c];
    resume:
    ''', '4K movie scaler margins', scratch='r3')

    # Tiles right of and below the used ones would read past the source. Repeat the last used
    # column and row there (left + right margin is only negative for the job above); the encoder never reads them. +0..+0x1c: the corners (x, y), low 23 bits.
    row = TILE_COLUMNS * TILE_BYTES

    def copy(name):
        """Corners of the tile r1 bytes back to the tile at r0, which moves on; +0x20 is the tile's size: keep it."""
        return f'''mov.w r12,#8;
    {name}:subs r2,r0,r1;ldr r2,[r2];ldr r3,[r0];bfi r3,r2,#0,#23;str r3,[r0],#4;subs.w r12,r12,#1;bne {name};
        adds r0,#{TILE_BYTES - 32};'''
    install(TILE_LIST, 'd7f84801 401c c7f84801', f'''
        ldr.w r0,[r7,#0x148];adds r0,#1;str.w r0,[r7,#0x148];cmp r0,#{TILE_ROWS};bne resume;
        ldr r0,[r4,#4];cmp r0,#{TILE_COLUMNS};bne resume;
        movw r1,#0x470c;subs r1,r4,r1;ldrd r2,r3,[r1];adds r2,r2,r3;movw r12,#{SPAN[0] - SOURCE[0]};cmn r2,r12;bne resume;
        push {{r5,r6,r8}};ldr r5,[r4];add.w r0,r5,#{TILES[1] * row};movw r1,#{row};
        movs r6,#{(TILE_ROWS - TILES[1]) * TILE_COLUMNS};
    rows:{copy('below')}subs r6,#1;bne rows;
        movs r1,#{TILE_BYTES};add.w r5,r5,#{(TILES[0] + 1) * TILE_BYTES};movs r6,#{TILE_ROWS};
    line:mov r0,r5;mov.w r8,#{TILE_COLUMNS - TILES[0] - 1};
    next:{copy('right')}subs.w r8,r8,#1;bne next;
        add.w r5,r5,#{row};subs r6,#1;bne line;pop {{r5,r6,r8}};
    resume:
    ''', 'scaler tiles past the source')

    # The stock caller passes lr in r2 to the hardware parameter constructor.
    # Leave the resolution class, GOP, rate control and reference pools alone.
    install(ENCODE, '40f6007e 40f67003', f'''
        {match(1)}movw lr,#3840;movw r3,#{STOCK_HEIGHT};bne stock;movw lr,#{WIDTH};movw r3,#{HEIGHT};
    stock:
    ''', '4K AVC constructor input')

    # Keep the original 4K mode through the stock metadata classifiers.
    # Change the mux object's private copy before both tkhd and avc1 read it.
    install(MUX, 'c0f83024 4a68 c0f83424', f'''
        cmp.w r2,#3840;bne store;
        ldr r3,[r1,#4];cmp r3,#{STOCK_HEIGHT};bne store;
        {match(2)}bne store;movw r2,#{WIDTH};str.w r2,[r0,#0x430];movw r2,#{HEIGHT};b height;
    store:str.w r2,[r0,#0x430];ldr r2,[r1,#4];
    height:str.w r2,[r0,#0x434];
    ''', 'MOV/MP4 video dimensions')

    # The clip's cover and thumbnail are made from the first recorded frame, all 3840 x 2160 of it.
    # Give that code the middle 1920 x 1080 of the picture through a private copy of the frame's
    # description (+0x0a width, height, x, y): the stock 1080p cover, no new scaling.
    x, y = 128 + (WIDTH - COVER_SIZE[0]) // 2, (HEIGHT - COVER_SIZE[1]) // 2
    frame = plan.alloc(bytes(0x68))
    install(COVER, '0124 0f46 4189 8046', f'''
        movs r4,#1;mov r7,r1;ldrh r1,[r0,#10];mov r8,r0;
        cmp.w r1,#3840;bne resume;{match(0)}bne resume;
        {constant('r8', frame)}movs r1,#0;
    copy:ldr r2,[r0,r1];str r2,[r8,r1];adds r1,#4;cmp r1,#0x68;blo copy;
        movw r1,#{COVER_SIZE[1]};strh.w r1,[r8,#12];movw r1,#{x};strh.w r1,[r8,#14];
        movw r1,#{y};strh.w r1,[r8,#16];movw r1,#{COVER_SIZE[0]};strh.w r1,[r8,#10];
    resume:
    ''', 'clip cover frame')

    # While recording, the screen shows a reduced copy of the 3840 x 2160 frame. Reduce only the part
    # that is the picture. r0, r1 = size, r2 = pitch, r3 = lines of the frame, all halved; [sp, #8] and
    # [sp, #12] = the copy's size. Only the camera screen's copy (720 x 476): the stock code derives each
    # copy's line count from the step, 508 of 512 lines here, but too many for the other two buffers.
    install(MONITOR, '2de9fc5f03465c1e', f'''
        cmp.w r0,#1920;bne stock;cmp.w r1,#1080;bne stock;movw r12,#1992;cmp r2,r12;bne stock;
        ldr.w r12,[sp,#8];cmp.w r12,#{MONITOR_SIZE[0]};bne stock;ldr.w r12,[sp,#12];cmp.w r12,#{MONITOR_SIZE[1]};bne stock;
        {match(None)}bne stock;mov.w r0,#{WIDTH // 2};mov.w r1,#{HEIGHT // 2};
    stock:push.w {{r2-r12,lr}};mov r3,r0;subs r4,r3,#1;
    ''', 'recording monitor source')

    # Bring the subjects to the middle 16:9. Standby (1400 x 930): y - 20. Recording (4000 x 2628, of which
    # the picture is 3840 x 2560): the same, and 3 % larger around the middle.
    # [0 = leave alone, 1 = recording, 2 = standby; passes changed; last first face as found (x, y, w, h)]
    detect = plan.alloc(bytes(16))
    install(DETECT_START, 'd6f84401 00f58050 90f88814', f'''
        ldr.w r0,[r6,#0x144];movs r3,#0;
        ldrh r1,[r0];cmp r1,#1;bne set;ldrh.w r1,[r0,#0x4d4];movw r2,#0x202;cmp r1,r2;bne set;
        ldr r1,[r0,#4];cmp r1,#0;bne movie;
        ldrb.w r1,[r0,#0x4d6];cmp r1,#2;beq movie;cmp r1,#4;blo set;cmp r1,#6;bhi set;
    movie:{match(None)}bne set;movs r3,#1;ldr r1,[r0,#4];cmp r1,#0;beq set;movs r3,#2;
    set:{constant('r1', detect)}str r3,[r1];
        add.w r0,r0,#0x1000;ldrb.w r1,[r0,#0x488];
    ''', 'subject detection source')
    # r0 = centre x, y, width, height (int16), r9 = 1 recording, 2 standby; uses r1-r3
    rect = f'''rect:ldrsh.w r1,[r0,#4];cmp r1,#0;ble none;ldrsh.w r2,[r0,#2];
        cmp.w r9,#1;bne rows;
        add.w r1,r1,r1,asr #5;strh r1,[r0,#4];
        ldrsh.w r1,[r0,#6];add.w r1,r1,r1,asr #5;strh r1,[r0,#6];
        ldrsh.w r1,[r0];add.w r1,r1,r1,lsl #3;ldrsh.w r3,[r0];add.w r1,r3,r1,asr #8;subs r1,#7;usat r1,#9,r1;
        movw r3,#{DETECT_SIZE[0] - 1};cmp r1,r3;ble x;mov r1,r3;
    x:strh r1,[r0];add.w r2,r2,r2,asr #5;
    rows:subs r2,#20;usat r2,#8,r2;cmp r2,#{DETECT_SIZE[1] - 1};ble y;movs r2,#{DETECT_SIZE[1] - 1};
    y:strh r2,[r0,#2];
    none:bx lr;'''
    install(SUBJECTS, 'd4f87c01 c5f8ec0f', f'''
        push {{r1-r3,r6-r11,lr}};{constant('r6', detect)}ldr.w r9,[r6];cmp.w r9,#0;beq done;
        ldrh.w r0,[r4,#0xba];cmp.w r0,#{DETECT_SIZE[0]};bne done;ldrh.w r0,[r4,#0xbc];cmp r0,#{DETECT_SIZE[1]};bne done;
        ldr r7,[r5,#{SUBJECT_LIST}];cmp r7,#0;beq done;cmp r7,#{SUBJECT_MAX};bhi done;
        ldr r0,[r6,#4];adds r0,#1;str r0,[r6,#4];
        add.w r8,r5,#{SUBJECT_LIST + 4};ldr.w r0,[r8,#6];str r0,[r6,#8];ldr.w r0,[r8,#10];str r0,[r6,#12];
    subject:{''.join(f'add.w r0,r8,#{at};bl rect;' for at in SUBJECT_RECTS)}
        add.w r8,r8,#{SUBJECT_BYTES};subs r7,#1;bne subject;b done;
    {rect}
    done:pop.w {{r1-r3,r6-r11,lr}};
        ldr.w r0,[r4,#0x17c];str.w r0,[r5,#0xfec];
    ''', 'recorded subjects', size=320)

    install(SUBJECT_POINT, '1c220546 7b482146', f'''
        push {{r0,r3,r6-r9,lr}};{constant('r6', detect)}ldr.w r9,[r6];cmp.w r9,#0;beq done;
        ldrh r0,[r4,#4];cmp.w r0,#{DETECT_SIZE[0]};bne done;ldrh r0,[r4,#6];cmp r0,#{DETECT_SIZE[1]};bne done;
        ldr r0,[r4,#8];adds r0,#1;beq done;
        add.w r0,r4,#{POINT_RECT};bl rect;
        ldrsh.w r1,[r0,#6];cmp r1,#0;ble done;asrs r1,r1,#2;ldrsh.w r2,[r0,#2];cmp r2,r1;bge done;strh r1,[r0,#2];b done;
    {rect}
    done:pop.w {{r0,r3,r6-r9,lr}};
        movs r2,#0x1c;mov r5,r0;{constant('r0', 0xC237F068)}mov r1,r4;
    ''', 'selected subject', size=256)

    # The AVC level goes by the height: below 2160 lines it would be 4.1.
    install(LEVEL, 'a4f84210 b6f5076f 84f82a00', f'''
        strh.w r1,[r4,#0x42];strb.w r0,[r4,#0x2a];
        movw r12,#{WIDTH};cmp r7,r12;bne stock;movw r12,#{HEIGHT};cmp r6,r12;beq resume;
    stock:cmp.w r6,#{STOCK_HEIGHT};
    resume:
    ''', 'AVC level 5.1')

    # On both start and restart an unknown width otherwise selects 1080p
    # buffers. Route this pair to the existing 4K height check, keeping the
    # actual dimensions intact for the scaler and UV address calculation.
    install(decoder_class, 'b0f5805f 0246 40f67003', f'''
        mov r2,r0;movw r3,#{HEIGHT};movw r12,#{WIDTH};cmp r0,r12;
        beq checked;movw r3,#{STOCK_HEIGHT};cmp.w r0,#4096;
    checked:
    ''', 'decoder pool classification')

    # The decoder puts the colour plane of every 4K clip at 3840 * 2160; the players look for it at
    # width * height (wrong colours in playback, kit-og-screen2, 2026-12-22).
    install(DECODED_UV, '6348 40f67001 efe7', f'''
        {constant('r2', DECODER_SIZE)}ldrd r2,r12,[r2];movw r0,#{WIDTH};cmp r2,r0;bne stock;
        movw r0,#{HEIGHT};cmp r12,r0;bne stock;{constant('r0', WIDTH * HEIGHT)}b lines;
    stock:{constant('r0', 3840 * STOCK_HEIGHT)}
    lines:movw r1,#{STOCK_HEIGHT};{constant('r12', 0x1055EDA1)}bx r12;
    ''', 'decoded colour plane')

    # The decoder has 7 frame buffers for 4K and 12 for anything smaller, chosen by width alone in
    # three places: collecting the buffers, stepping the output ring, telling the hardware.
    install(FRAMES, '40f6007a 08f11008', f'''
        add.w r8,r8,#0x10;ldr.w r12,[r8,#4];movw sl,#{WIDTH};cmp r12,sl;beq known;movw sl,#3840;
    known:
    ''', 'decoder frame buffers')
    install(FRAME_RING, '10b5 4968 b1f5805f', f'''
        push {{r4,lr}};ldr r1,[r1,#4];movw r12,#{WIDTH};cmp r1,r12;bne check;mov.w r1,#4096;
    check:cmp.w r1,#4096;
    ''', 'decoder output ring')
    for site, original, load, reg in ((FRAME_FLAG, '6868 b0f5706f 08d0 b0f5805f', 'ldr r0,[r5,#4]', 'r0'),
                                      (RESTART_FLAG, 'd8f80410 b1f5706f 05d0', 'ldr.w r1,[r8,#4]', 'r1')):
        install(site, original, f'''
            {load};movw r12,#{WIDTH};cmp {reg},r12;beq large;cmp.w {reg},#3840;bne check;
        large:mov.w {reg},#4096;
        check:cmp.w {reg},#4096;
        ''', 'decoder 4K flag')
    return dict(coded=[WIDTH, HEIGHT], display=[WIDTH, HEIGHT], preset=full, crop=[*CROP_AT, *CROP],
                margins=hex(MARGINS), tile_list=hex(TILE_LIST), encoder=hex(ENCODE), mux=hex(MUX), level=hex(LEVEL), cover=hex(COVER), monitor=hex(MONITOR), decoded_uv=hex(DECODED_UV), subjects=[hex(DETECT_START), hex(SUBJECTS), hex(SUBJECT_POINT)], subject_state=hex(detect),
                decoder_class=hex(decoder_class), native_stats_offset=stats_offset,
                decoder_width=[hex(a) for a in (FRAMES, FRAME_RING, FRAME_FLAG, RESTART_FLAG)],
                camera_verified=False)
