# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Film-style date stamp drawn on the planes just before the stock JPEG encoder.

The gate replaces the entry of the stock encode gateway 0x10096EE6. Calls from the
step family that owns a capture context (r4) stamp the descriptor in [r0] when the
menu mode is on; every other caller and mode continues into the stock function
with registers intact. The date is the shot time the EXIF writer uses, at
capture info +0x2624 (u16 year, u8 month, day, hour, minute, second).

stamp_draw checks the request, lays out the box, then renders it twice through
stamp_render: once over a single probe row (planes that already carry this stamp
are left alone), then over every row. Each pixel sums bilinear samples of the
core and halation maps of the glyph under it and both neighbours (r8, r10) and
stamp_pixel blends them in. r9 holds the font table and r11 the frame throughout.
The pixel contract is z30_extensions.host.date_stamp.stamp_frame.
"""
import struct

from ...host import date_stamp as host
from ...assembly import assemble, constant as c, invoke as n, jump

ENCODE_GATEWAY = 0x10096EE6
# push.w {r4-r8,lr}; movs r6,#1; mov r5,r0; movs r1,#0
GATE = (ENCODE_GATEWAY, bytes.fromhex('2de9f04101260546 0021'),
        'Date stamp gate at the stock JPEG encode gateway')
RESUME = ENCODE_GATEWAY + 10
# Main, second-main and derived image encodes of the capture-context step family.
CALL_SITES = (0x100A6198, 0x100A6304, 0x100A6540, 0x100A66AE, 0x100A684A)
INFO_FIELD = 0x3A4
DATE_OFFSET = 0x2624
# Capture orientation byte; the stock EXIF Orientation writer 0x102D48E6 reads it
# from the same info block, and 0x101D5F74 latches it with the shot time.
ORIENTATION_OFFSET = 0x2615
COLOR_FIELD = 8     # menu state: +0 mode, +4 settings handle, +8 style (color | glow flag)
CACHE_CLEAN_INVALIDATE = 0x10204B7C
CACHE_CLEAN = 0x10204B0C

F_YB, F_CB, F_YS, F_CS, F_FMT, F_X0, F_Y0, F_TW, F_TH = 0, 4, 8, 12, 16, 20, 24, 28, 32
F_TEXT = 36     # up to 15 glyph codes
F_PAD, F_GLOW, F_RAMP = 52, 56, 60  # map pad in grid units, halation on, the color's palette row
F_STEP, F_G0, F_GY = 64, 68, 72     # 16.16 grid units per pixel, grid of pixel 0, grid of this row
F_V, F_COUNT, F_BASE = 76, 80, 84   # row in the upright box, glyph count, maps of the glyph sampled
F_DW, F_DH, F_ORIENT = 88, 92, 96   # upright text box, and the capture orientation
F_LOCAL, F_ALPHA, F_LIGHT = 100, 104, 108   # glyph-relative grid x, palette tables
F_CURS = 112    # glyph start in grid units, one word per glyph
F_VEND, F_PROBE, F_SEEN, F_MISS = 176, 180, 184, 188    # rows to render; the already-stamped probe
FRAME = 192


def _thumb_bl(site, target):
    offset = target - (site + 4)
    s = (offset >> 24) & 1
    j1 = (~((offset >> 23) ^ s)) & 1
    j2 = (~((offset >> 22) ^ s)) & 1
    return struct.pack('<2H', 0xF000 | (s << 10) | ((offset >> 12) & 0x3FF),
                       0xD000 | (j1 << 13) | (j2 << 11) | ((offset >> 1) & 0x7FF))


def _text():
    """Expand the mode's format tokens (r3) into glyph codes at the r7 cursor."""
    return (f'text_loop:ldrb r0,[r3],#1;cmp r0,#{host.TOKEN_END};beq text_done;'
            f'cmp r0,#{host.TOKEN_SPACE};bne not_space;movs r0,#{host.SPACE};strb r0,[r7],#1;b text_loop;'
            f'not_space:cmp r0,#{host.TOKEN_COLON};bne not_colon;movs r0,#{host.COLON};strb r0,[r7],#1;b text_loop;'
            f'not_colon:cmp r0,#{host.TOKEN_DASH};bne not_dash;movs r0,#{host.DASH};strb r0,[r7],#1;b text_loop;'
            # stamp_draw already validated the capture year as 2000..2099.
            f'not_dash:cmp r0,#{host.FULL_YEAR};bne short_year;movs r0,#20;bl stamp_two;b year_digits;'
            f'short_year:cmp r0,#{host.YEAR};bne field;movs r0,#{host.APOSTROPHE};strb r0,[r7],#1;'
            f'year_digits:ldrh r0,[r5];subw r0,r0,#2000;bl stamp_two;b text_loop;'
            f'field:ldrb r0,[r5,r0];bl stamp_two;b text_loop;'
            f'text_done:')


def _cache_rows():
    """Run the maintenance function in r0 over each stamped row of both planes.

    Row by row keeps every call inside the stock line-maintenance branch instead
    of its whole-cache service, and leaves the rest of the frame alone.
    """
    return (f'stamp_rows:push {{r4-r7,lr}};mov r4,r0;'
            f'ldr r5,[r11,#{F_Y0}];ldr r6,[r11,#{F_TH}];adds r6,r6,r5;'
            f'rows_y:cmp r5,r6;bhs rows_y_done;'
            f'ldr r0,[r11,#{F_YB}];ldr r1,[r11,#{F_YS}];mla r0,r1,r5,r0;'
            f'ldr r1,[r11,#{F_X0}];adds r0,r0,r1;ldr r1,[r11,#{F_TW}];blx r4;'
            f'adds r5,#1;b rows_y;'
            f'rows_y_done:ldr r5,[r11,#{F_Y0}];ldr r0,[r11,#{F_FMT}];cmp r0,#2;bne rows_c;'
            f'lsrs r5,r5,#1;adds r6,#1;lsrs r6,r6,#1;'
            f'rows_c:cmp r5,r6;bhs rows_done;'
            f'ldr r0,[r11,#{F_CB}];ldr r1,[r11,#{F_CS}];mla r0,r1,r5,r0;'
            f'ldr r1,[r11,#{F_X0}];adds r0,r0,r1;ldr r1,[r11,#{F_TW}];adds r1,#1;bic r1,r1,#1;blx r4;'
            f'adds r5,#1;b rows_c;'
            f'rows_done:pop {{r4-r7,pc}};')


def _sample(name, width, height, origin, shift):
    """r0 = bilinear byte of the map at r0 for glyph-relative 16.16 grid r1, r2; matches host._sample."""
    return (f'{name}:push {{r4,lr}};' + c('r3', origin << 16) + 'add r1,r1,r3;add r2,r2,r3;'
            + (f'asr r1,r1,#{shift};asr r2,r2,#{shift};' if shift else '')
            + f'sub r1,r1,#0x8000;sub r2,r2,#0x8000;'
            f'asr r3,r1,#16;cmp r3,#{width - 1};bhs {name}_zero;'
            f'asr r12,r2,#16;cmp r12,#{height - 1};bhs {name}_zero;'
            f'movs r4,#{width};mla r0,r12,r4,r0;add r0,r0,r3;ubfx r1,r1,#8,#8;ubfx r2,r2,#8,#8;'
            f'ldrb r3,[r0];ldrb r4,[r0,#1];subs r4,r4,r3;mul r4,r4,r1;add r3,r3,r4,asr #8;'
            f'ldrb r12,[r0,#{width}];ldrb r4,[r0,#{width + 1}];subs r4,r4,r12;mul r4,r4,r1;add r12,r12,r4,asr #8;'
            f'subs r12,r12,r3;mul r12,r12,r2;add r0,r3,r12,asr #8;pop {{r4,pc}};'
            f'{name}_zero:movs r0,#0;pop {{r4,pc}};')


def _pixel():
    """Blend r2 = core, r3 = halation values into stored pixel r0 = x, r1 = y; matches host.stamp_frame."""
    return (f'stamp_pixel:push {{r4-r8,lr}};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;'
            f'ldr r0,[r11,#{F_YS}];ldr r1,[r11,#{F_YB}];mla r8,r5,r0,r1;add r8,r8,r4;ldrb r0,[r8];'
            # Halation adds light in proportion to the headroom; its share of the result is the tint.
            f'movs r12,#0;cmp r7,#0;beq px_core;cmp r0,#{host.Y_WHITE};bhs px_core;'
            f'ldr r1,[r11,#{F_LIGHT}];ldrb r1,[r1,r7];rsb r2,r0,#{host.Y_WHITE};mul r2,r2,r1;lsrs r2,r2,#8;'
            f'adds r0,r0,r2;lsls r2,r2,#8;adds r1,r0,#1;udiv r12,r2,r1;usat r12,#8,r12;'
            f'px_core:ldr r1,[r11,#{F_ALPHA}];ldrb r7,[r1,r6];'
            f'ldr r3,[r11,#{F_RAMP}];add r6,r6,r6,lsl #1;add r6,r6,r3;'
            f'cmp r7,#0;beq px_luma;ldrb r1,[r6];cmp r7,#255;beq px_opaque;subs r1,r1,r0;mul r1,r1,r7;add r0,r0,r1,asr #8;'
            f'b px_luma;px_opaque:mov r0,r1;'
            f'px_luma:strb r0,[r8];'
            # One chroma pair per even column, and per even row of a 4:2:0 frame.
            f'tst r4,#1;bne px_out;ldr r1,[r11,#{F_FMT}];cmp r1,#2;bne px_pair;tst r5,#1;bne px_out;lsrs r5,r5,#1;'
            f'px_pair:ldr r0,[r11,#{F_CS}];ldr r1,[r11,#{F_CB}];mla r8,r5,r0,r1;add r8,r8,r4;'
            f'ldrb r0,[r8];ldrb r1,[r8,#1];cmp r12,#0;beq px_chroma_core;'
            f'ldrb r2,[r3,#768];subs r2,r2,r0;mul r2,r2,r12;add r0,r0,r2,asr #8;'
            f'ldrb r2,[r3,#769];subs r2,r2,r1;mul r2,r2,r12;add r1,r1,r2,asr #8;'
            f'px_chroma_core:cmp r7,#0;beq px_store;cmp r7,#255;bne px_blend;ldrb r0,[r6,#1];ldrb r1,[r6,#2];b px_store;'
            f'px_blend:'
            f'ldrb r2,[r6,#1];subs r2,r2,r0;mul r2,r2,r7;add r0,r0,r2,asr #8;'
            f'ldrb r2,[r6,#2];subs r2,r2,r1;mul r2,r2,r7;add r1,r1,r2,asr #8;'
            f'px_store:strb r0,[r8];strb r1,[r8,#1];'
            f'px_out:pop {{r4-r8,pc}};')


def _check():
    """Probe r0 = x, r1 = y, r2 = core: count opaque pixels that already hold their exact color."""
    return (f'stamp_check:push {{r4-r6,lr}};mov r4,r0;mov r5,r1;'
            f'ldr r3,[r11,#{F_ALPHA}];ldrb r3,[r3,r2];cmp r3,#255;bne chk_out;'
            f'ldr r3,[r11,#{F_RAMP}];add r2,r2,r2,lsl #1;add r6,r2,r3;'
            f'ldr r0,[r11,#{F_YS}];ldr r1,[r11,#{F_YB}];mla r0,r5,r0,r1;ldrb r0,[r0,r4];ldrb r1,[r6];'
            f'cmp r0,r1;bne chk_miss;'
            f'tst r4,#1;bne chk_seen;ldr r1,[r11,#{F_FMT}];cmp r1,#2;bne chk_pair;tst r5,#1;bne chk_seen;lsrs r5,r5,#1;'
            f'chk_pair:ldr r0,[r11,#{F_CS}];ldr r1,[r11,#{F_CB}];mla r0,r5,r0,r1;add r0,r0,r4;'
            f'ldrb r1,[r0];ldrb r2,[r6,#1];cmp r1,r2;bne chk_miss;ldrb r1,[r0,#1];ldrb r2,[r6,#2];cmp r1,r2;bne chk_miss;'
            f'chk_seen:ldr r0,[r11,#{F_SEEN}];adds r0,#1;str r0,[r11,#{F_SEEN}];b chk_out;'
            f'chk_miss:movs r0,#1;str r0,[r11,#{F_MISS}];'
            f'chk_out:pop {{r4-r6,pc}};')


def _render():
    """Every pixel of the upright box: sum the maps of the glyph under it and both neighbours.

    r4 = u, r5 = its 16.16 grid x, r7 = glyph under it, r6 = glyph sampled,
    r8 = core sum, r10 = halation sum.
    """
    return (
        f'stamp_render:push {{r4-r10,lr}};'
        f'row_loop:ldr r0,[r11,#{F_V}];ldr r1,[r11,#{F_VEND}];cmp r0,r1;bhs render_done;'
        f'ldr r1,[r11,#{F_STEP}];ldr r2,[r11,#{F_G0}];mla r0,r0,r1,r2;str r0,[r11,#{F_GY}];'
        f'movs r4,#0;mov r5,r2;movs r7,#0;'
        f'col_loop:ldr r0,[r11,#{F_DW}];cmp r4,r0;bhs row_next;'
        f'advance:adds r0,r7,#1;ldr r1,[r11,#{F_COUNT}];cmp r0,r1;bhs advanced;'
        f'add r1,r11,#{F_CURS};ldr r1,[r1,r0,lsl #2];lsls r1,r1,#16;cmp r5,r1;blt advanced;mov r7,r0;b advance;'
        f'advanced:movs r8,#0;movs r10,#0;subs r6,r7,#1;'
        f'near_loop:adds r0,r7,#1;cmp r6,r0;bgt near_done;'
        f'cmp r6,#0;blt near_next;ldr r0,[r11,#{F_COUNT}];cmp r6,r0;bhs near_next;'
        f'add r0,r11,#{F_TEXT};ldrb r0,[r0,r6];movw r1,#{host.GLYPH_BYTES};mul r0,r0,r1;add r0,r0,r9;'
        f'add r1,r11,#{F_CURS};ldr r1,[r1,r6,lsl #2];sub r1,r5,r1,lsl #16;'
        f'str r0,[r11,#{F_BASE}];str r1,[r11,#{F_LOCAL}];ldr r2,[r11,#{F_GY}];bl sample_core;add r8,r8,r0;'
        f'ldr r0,[r11,#{F_GLOW}];cmp r0,#0;beq near_next;'
        f'ldr r0,[r11,#{F_BASE}];movw r1,#{host.CORE_BYTES};add r0,r0,r1;'
        f'ldr r1,[r11,#{F_LOCAL}];ldr r2,[r11,#{F_GY}];bl sample_halo;add r10,r10,r0;'
        f'near_next:adds r6,#1;b near_loop;'
        f'near_done:orrs r0,r8,r10;beq px_next;'
        # Upright (u, v) to stored (x, y), as host.stamp_frame turns a portrait stamp.
        f'ldr r0,[r11,#{F_V}];ldr r12,[r11,#{F_ORIENT}];'
        f'cmp r12,#{host.ORIENT_CW};beq xy_cw;cmp r12,#{host.ORIENT_CCW};beq xy_ccw;'
        f'ldr r2,[r11,#{F_X0}];add r2,r2,r4;ldr r3,[r11,#{F_Y0}];add r3,r3,r0;b xy_set;'
        f'xy_cw:ldr r2,[r11,#{F_X0}];add r2,r2,r0;ldr r3,[r11,#{F_DW}];subs r3,r3,r4;subs r3,#1;'
        f'ldr r1,[r11,#{F_Y0}];add r3,r3,r1;b xy_set;'
        f'xy_ccw:ldr r2,[r11,#{F_DH}];subs r2,r2,r0;subs r2,#1;ldr r1,[r11,#{F_X0}];add r2,r2,r1;'
        f'ldr r3,[r11,#{F_Y0}];add r3,r3,r4;'
        f'xy_set:mov r0,r2;mov r1,r3;usat r2,#8,r8;usat r3,#8,r10;'
        f'ldr r12,[r11,#{F_PROBE}];cmp r12,#0;bne xy_probe;bl stamp_pixel;b px_next;xy_probe:bl stamp_check;'
        f'px_next:adds r4,#1;ldr r0,[r11,#{F_STEP}];add r5,r5,r0;b col_loop;'
        f'row_next:ldr r0,[r11,#{F_V}];adds r0,#1;str r0,[r11,#{F_V}];b row_loop;'
        f'render_done:pop {{r4-r10,pc}};')


def _draw(table):
    return (
        f'stamp_draw:push {{r4-r11,lr}};sub sp,#{FRAME + 4};mov r11,sp;'
        f'mov r4,r1;mov r6,r2;movw r1,#{DATE_OFFSET};adds r5,r0,r1;'
        + c('r9', table)
        # r3 = saved style: range-checked, then the glow flag picks the pad and the
        # halation, and the color index selects a palette row.
        + f'cmp r3,#{host.STYLE_MAX};bhi stamp_out;'
        f'movs r0,#{host.CORE_PAD};movs r1,#0;tst r3,#{host.GLOW_FLAG};beq style_set;'
        f'movs r0,#{host.HALO_PAD};movs r1,#1;'
        f'style_set:str r0,[r11,#{F_PAD}];str r1,[r11,#{F_GLOW}];and r3,r3,#{host.GLOW_FLAG - 1};'
        f'movw r0,#{host.RAMP_BYTES};mul r3,r3,r0;add r3,r3,r9;'
        + c('r0', host.TABLE_RAMPS) + f'add r3,r3,r0;str r3,[r11,#{F_RAMP}];'
        + c('r0', host.TABLE_ALPHA) + f'add r0,r0,r9;str r0,[r11,#{F_ALPHA}];'
        + c('r0', host.TABLE_LIGHT) + f'add r0,r0,r9;str r0,[r11,#{F_LIGHT}];'
        # Descriptor: only the formats the stock encoder accepts, full planes.
        f'ldrb r0,[r4];cmp r0,#1;beq format_ok;cmp r0,#2;bne stamp_out;'
        f'format_ok:str r0,[r11,#{F_FMT}];'
        f'ldrh r0,[r4,#0xA];cmp r0,#0;beq stamp_out;ldrh r1,[r4,#0xC];cmp r1,#0;beq stamp_out;'
        f'ldrh r2,[r4,#2];cmp r2,r0;blo stamp_out;str r2,[r11,#{F_YS}];'
        f'ldrh r2,[r4,#4];cmp r2,r0;blo stamp_out;str r2,[r11,#{F_CS}];'
        f'ldr r2,[r4,#0x14];cmp r2,#0;beq stamp_out;str r2,[r11,#{F_YB}];'
        f'ldr r2,[r4,#0x18];cmp r2,#0;beq stamp_out;str r2,[r11,#{F_CB}];'
        # An unset or corrupt shot time leaves the photo untouched.
        f'ldrh r0,[r5];subw r0,r0,#2000;cmp r0,#99;bhi stamp_out;'
        f'ldrb r0,[r5,#2];subs r0,#1;cmp r0,#11;bhi stamp_out;'
        f'ldrb r0,[r5,#3];subs r0,#1;cmp r0,#30;bhi stamp_out;'
        f'ldrb r0,[r5,#4];cmp r0,#23;bhi stamp_out;'
        f'ldrb r0,[r5,#5];cmp r0,#59;bhi stamp_out;'
        # Orientation as the EXIF writer reads it; only its two portrait codes turn the stamp.
        f'ldrb r0,[r5,#-{DATE_OFFSET - ORIENTATION_OFFSET}];cmp r0,#{host.ORIENT_CW};it hi;movhi r0,#0;'
        f'str r0,[r11,#{F_ORIENT}];'
        f'add r7,r11,#{F_TEXT};subs r3,r6,#1;movs r0,#{host.FORMAT_BYTES};mul r3,r3,r0;add r3,r3,r9;'
        + c('r0', host.TABLE_FORMATS) + 'add r3,r3,r0;'
        + _text()
        + f'add r6,r11,#{F_TEXT};subs r6,r7,r6;str r6,[r11,#{F_COUNT}];'
        # Geometry, signed so a stamp that cannot fit is skipped. Each glyph's start is kept.
        + f'ldrh r8,[r4,#0xA];movw r0,#{host.MIN_SCALE};cmp r8,r0;it lo;movlo r8,r0;'
        f'add r2,r11,#{F_TEXT};' + c('r3', host.TABLE_ADVANCES) + 'add r3,r3,r9;movs r0,#0;movs r1,#0;'
        f'width_loop:add r10,r11,#{F_CURS};str r0,[r10,r1,lsl #2];'
        f'ldrb r10,[r2,r1];ldrb r10,[r3,r10];add r0,r0,r10;adds r1,#1;cmp r1,r6;blo width_loop;'
        # The box reaches the maps' pad on every side.
        f'subs r0,#{host.TRAILING_GAP};ldr r2,[r11,#{F_PAD}];add r0,r0,r2,lsl #1;mul r0,r0,r8;'
        f'movw r1,#{host.SCALE_DIVISOR};udiv r0,r0,r1;str r0,[r11,#{F_DW}];'
        f'movs r0,#{host.GLYPH_HEIGHT};add r0,r0,r2,lsl #1;mul r0,r0,r8;udiv r0,r0,r1;str r0,[r11,#{F_DH}];'
        # The stored box turns a quarter for portrait; each stored edge keeps its margin.
        f'ldr r0,[r11,#{F_DW}];ldr r1,[r11,#{F_DH}];ldr r2,[r11,#{F_ORIENT}];cmp r2,#0;beq box_set;'
        f'mov r12,r0;mov r0,r1;mov r1,r12;'
        f'box_set:str r0,[r11,#{F_TW}];str r1,[r11,#{F_TH}];'
        f'ldrh r3,[r4,#0xA];movs r12,#{host.MARGIN_X_DIVISOR};udiv r12,r3,r12;'
        f'cmp r2,#{host.ORIENT_CCW};beq x_set;subs r12,r3,r12;subs r12,r12,r0;'
        f'x_set:cmp r12,#0;blt stamp_out;add r2,r12,r0;cmp r2,r3;bgt stamp_out;'
        f'bic r12,r12,#1;str r12,[r11,#{F_X0}];'
        f'ldr r2,[r11,#{F_ORIENT}];ldrh r3,[r4,#0xC];movs r12,#{host.MARGIN_Y_DIVISOR};udiv r12,r3,r12;'
        f'cmp r2,#{host.ORIENT_CW};beq y_set;subs r12,r3,r12;subs r12,r12,r1;'
        f'y_set:cmp r12,#0;blt stamp_out;add r2,r12,r1;cmp r2,r3;bgt stamp_out;'
        f'bic r12,r12,#1;str r12,[r11,#{F_Y0}];'
        # Sampling step and the grid position of the first pixel's centre.
        + c('r0', host.SCALE_DIVISOR << 16) + f'udiv r0,r0,r8;str r0,[r11,#{F_STEP}];'
        f'ldr r1,[r11,#{F_PAD}];lsls r1,r1,#16;rsb r1,r1,r0,lsr #1;str r1,[r11,#{F_G0}];'
        # The stamp shares its first and last cache lines with neighbouring pixels.
        + c('r0', CACHE_CLEAN_INVALIDATE | 1) + 'bl stamp_rows;'
        # Planes that already carry this stamp are left alone: probe one row first.
        f'movs r0,#0;str r0,[r11,#{F_SEEN}];str r0,[r11,#{F_MISS}];movs r0,#1;str r0,[r11,#{F_PROBE}];'
        f'ldr r0,[r11,#{F_PAD}];adds r0,#{host.PROBE_ROW};mul r0,r0,r8;movw r1,#{host.SCALE_DIVISOR};udiv r0,r0,r1;'
        f'str r0,[r11,#{F_V}];adds r0,#1;str r0,[r11,#{F_VEND}];bl stamp_render;'
        f'ldr r0,[r11,#{F_MISS}];cmp r0,#0;bne draw_all;ldr r0,[r11,#{F_SEEN}];cmp r0,#0;bne draw_done;'
        f'draw_all:movs r0,#0;str r0,[r11,#{F_PROBE}];str r0,[r11,#{F_V}];ldr r0,[r11,#{F_DH}];str r0,[r11,#{F_VEND}];'
        f'bl stamp_render;draw_done:'
        + c('r0', CACHE_CLEAN | 1) + 'bl stamp_rows;'
        f'stamp_out:add sp,#{FRAME + 4};pop {{r4-r11,pc}};'
        f'stamp_two:movs r1,#10;udiv r2,r0,r1;mls r0,r2,r1,r0;strb r2,[r7],#1;strb r0,[r7],#1;bx lr;'
        + _cache_rows() + _render() + _pixel() + _check()
        + _sample('sample_core', host.CORE_W, host.CORE_H, host.CORE_PAD, 0)
        + _sample('sample_halo', host.HALO_W, host.HALO_H, host.HALO_PAD, 1))


def _gate(get, state_offset, grain=None, lut=None, pre_hooks=()):
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq gate_hit;' for site in CALL_SITES)
    # Order on 0x10096EE6: skin-soften -> soft-focus -> photo-lut -> film-grain -> date-stamp -> stock JPEG encoder.
    if pre_hooks:
        before = ''.join(f'ldr r0,[sp];mov r1,r4;mov r2,r5;{n(h)}' for h in pre_hooks)
    else:
        before = ''
        if lut:
            from .photo_lut import gate_call as lut_gate_call
            before += lut_gate_call(lut)
        if grain:
            from .film_grain import gate_call
            before += gate_call(grain)
    return (
        f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b gate_out;'
        f'gate_hit:{before}{n(get)}cmp r0,#0;beq gate_out;'
        + c('r1', state_offset)
        + f'ldr r2,[r0,r1];adds r1,#{COLOR_FIELD};ldr r3,[r0,r1];subs r1,r2,#1;cmp r1,#{len(host.FORMATS) - 1};bhi gate_out;'
        f'ldr r0,[sp];ldr r1,[r0];cmp r1,#0;beq gate_out;'
        f'ldr.w r0,[r4,#{INFO_FIELD}];cmp r0,#0;beq gate_out;bl stamp_draw;'
        f'gate_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {RESUME | 1};')


def build_core(address, table, get, state_offset, grain=None, lut=None, pre_hooks=()):
    """Gate plus drawing routines, assembled as one unit at address."""
    return assemble(_gate(get, state_offset, grain, lut, pre_hooks) + _draw(table), address, 2048)


def _bus_hook(get, state_offset):
    """stamp_hook(r0=args, r1=capture context, r2=site): the gate's checks as a Core bus client."""
    return (
        f'push {{r4-r6,lr}};mov r5,r0;mov r4,r1;{n(get)}cmp r0,#0;beq hook_out;'
        + c('r1', state_offset)
        + f'ldr r2,[r0,r1];adds r1,#{COLOR_FIELD};ldr r3,[r0,r1];subs r1,r2,#1;cmp r1,#{len(host.FORMATS) - 1};'
        f'bhi hook_out;ldr r1,[r5];cmp r1,#0;beq hook_out;'
        f'ldr.w r0,[r4,#{INFO_FIELD}];cmp r0,#0;beq hook_out;bl stamp_draw;'
        f'hook_out:pop {{r4-r6,pc}};')


def build_bus_core(address, table, get, state_offset):
    """Core-bus hook plus drawing routines, assembled as one unit at address."""
    return assemble(_bus_hook(get, state_offset) + _draw(table), address, 2048)


def add(plan):
    for site in CALL_SITES:
        if plan.image.read(site, 4) != _thumb_bl(site, ENCODE_GATEWAY):
            raise ValueError(f'Unexpected stock encode call at {site:#x}')
    control = plan.features['date_stamp_control']
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    table = plan.alloc(host.font_table())
    from .pipeline import gate_hooks
    pre_hooks = tuple(gate_hooks(plan, getattr(plan, 'jpeg_encode_hooks', ())))
    entry = plan.address          # after anything gate_hooks may allocate: the gate goes here
    grain = plan.features.get('film_grain')
    grain_hook = int(grain['hook'], 16) if grain and 'gate_entry' not in grain else None
    plut = plan.features.get('photo_lut')
    plut_hook = int(plut['hook'], 16) if plut and 'gate_entry' not in plut else None
    from ..card.core_api import owns_gates
    if owns_gates(plan):
        code = build_bus_core(entry, table, get, control['state_offset'])
        plan.alloc(code)
        gate = dict(gate='Core pre-JPEG bus (priority 50)', hook=hex(entry | 1))
        grain_hook = plut_hook = None
    else:
        code = build_core(entry, table, get, control['state_offset'], grain_hook, plut_hook, pre_hooks)
        plan.alloc(code)
        address, expected, name = GATE
        plan.edit(address, jump(address, entry, len(expected)), name, expected)
        gate = dict(gate=hex(address), gate_entry=hex(entry | 1), resume=hex(RESUME | 1))
    plan.features['date_stamp'] = dict(
        **gate, code_bytes=len(code),
        font_table=hex(table), call_sites=[hex(site) for site in CALL_SITES],
        film_grain_first=bool(grain_hook), photo_lut_first=bool(plut_hook),
        date_source=f'capture info +{DATE_OFFSET:#x}, validated before drawing',
        colors_rgb=[list(rgb) for rgb in host.COLORS_RGB], colors_ycbcr=[list(color) for color in host.COLORS],
        pixel_contract='Blended Y/C writes from baked glyph maps; Cb-first interleaving pending on-device check',
        native_parity='tools/verify_date_stamp.py', camera_verified=False,
        limitations=['JPEG only: NEF raw data is never altered.',
                     'Stamped into pixels and cannot be removed from the JPEG afterwards.',
                     'Retouch copies pass through the same step family and are stamped while the mode is on.',
                     'The other stock encode callers (0x1009xxxx family) pass through unstamped.'])
