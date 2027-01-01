# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""CMOS research page with a 4K readout-window experiment, on top of cmos_spi.

When a preset is selected, the CMOS serial-write observer recognises the 4K
main drive-mode packet (`81 00 00`, 24 bytes, type bytes 0C 21, stock start
row 308 and line count 3174 at registers 0x000A/0x000C), copies it to a page
buffer, replaces those two little-endian fields and lets the stock writer send
the copy. Every other packet, the drive data in RAM and NOR are unchanged.
Sensor registers are volatile: power-cycling restores stock behaviour, and
selecting Stock stops the rewrite at the next drive-mode change.

Rows: Save CMOS data, Arm SPI log, Window test (opens the shared choice picker
with the presets). The status column shows the active preset; logs are read over
USB (ptp_read).
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ..menu.slots import BLOCKS, page_slots
from . import cmos_dump as cd
from . import cmos_spi as cs

PAGE_INDEX = cd.PAGE_INDEX
ROWS = 3
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('video', ROWS)
SIGNATURE = (0x81, 0x00, 0x00, 0x0C, 0x21)
STOCK_START, STOCK_LINES = 308, 3174
# window12 (2026-12-19): moving the start row (308 -> 106, with or without extra lines) gave faint
# yellow stripes and false AF; reading 222 more lines below row 308 did not. The focus-pixel
# correction and the AF readout follow rows inside the readout window. window13 probes the row
# period of that pattern: start-row shifts only (line count unchanged), at most 6 picker choices.
# window13: shifts 48 and 96 clean, 32/64/128 striped, AF fine in all -> period 6, 12, 24 or 48 (even
# shifts only: an odd one swaps the Bayer row phase). window14 separates them near the ~111-row shift
# a centred 3:2 window needs, plus one taller candidate (200 / 3396, needs 24p).
# window14: shifts 108/114/120/144 all clean with AF -> period 6 (or 3); 200 / 3396 clean but AF
# failed. window15 separates the sensor reading more lines from the downstream size changes: a
# preset value is (start, sensor lines) or (start, sensor lines, downstream lines); the capture,
# crop, live-view and drive-data heights follow the downstream lines (3174 = stock downstream).
# window16: AF fails only for the 108 shift with 3396 lines (0/48/96 fine) -> with extra lines
# keep the shift a multiple of 24; 212 / 3396 (shift 96) is the working 3:2 readout window.
# window17 (recording): a preset value is (start, sensor lines[, downstream lines[, record]]); with
# record set, the 4K recording intermediate (front-end record b code 8, 5600 x lines -> 4000 x
# REC; buffer plan 4000 x 2268) carries every line read. The encoder output stays 3840 x 2160.
# window17 on camera: the taller intermediate recorded fine but the output field of view did not
# change. window18 stretched 0x101449CE's crop: no effect (its consumer 0x100F6DEA is `bx lr`).
# window19 stretches the resizer geometry built by 0x10145752 instead.
# window19 on camera: recording carries every line (vertical squeeze 0.935 = 2240/2396).
# window20: full 3:2. Photo live view starts at row 106 and spans the 3728-line photo height, so
# 116 / 3726 (rows 116..3842; shift 192 = 8 x 24, lines a multiple of 6) is the full-height window;
# 164 / 3558 (shift 144) is a step between. Readout at the 4K line rate: 3726 x 10.5 us = 39.2 ms < 41.7 ms.
# window20 on camera: recording fine, but below a fixed sensor row (~3430-3480, the stock 4K window's
# bottom) defect / focus-pixel correction and shading are missing; extra rows above are clean.
# window21 keeps the bottom at the stock end row 3482 and only grows upward (shift a multiple of 24).
PICKER_LABELS = ('Stock', 'Up 192 rec', 'Up 288 rec', '3:2 full rec')
PRESETS = (('Window: stock', None),
           ('Window: up 192 rec', (116, 3366, 3366, True)),
           ('Window: up 288 rec', (20, 3462, 3462, True)),
           ('Window: 3:2 full rec', (116, 3726, 3726, True)))


def rec_lines(value):
    """Recording-intermediate lines for a preset value, 0 = stock 2268. The code 8 front end
    decimates vertically 14 -> 10 with a fixed phase pattern; round down to a multiple of 8."""
    if len(value) < 4 or not value[3]:
        return 0
    return (down_lines(value) * 10 // 14) & ~7


def down_lines(value):
    """Line count the downstream (capture, crop, live view, drive data) is set to for a preset value."""
    return value[2] if len(value) > 2 else value[1]


def lv_lines(lines):
    """4K live-view lines for a readout height: stock 794, otherwise lines/4 rounded down to even."""
    return 794 if lines == STOCK_LINES else (lines // 4) & ~1


LV_LINES = (794,) + tuple(lv_lines(down_lines(v)) for _, v in PRESETS[1:])
assert len(PICKER_LABELS) == len(PRESETS)
WINDOW_PRESET = cs.STATE_BYTES
WINDOW_BUFFER = cs.STATE_BYTES + 4
# Per-mode capture records (ROM): the lookups 0x100F6630 (0x178-byte records, table 0x115A81E4,
# u16 height at +0) and 0x100F665A (0x94-byte records, table 0x115A8274, u16 height at +0x16)
# feed the capture/ISP window registers (0x20069D00 ...). 0x100F6CE0 reads the first table too.
# With a preset active the 4K records (capture codes 4 and 8) are served from a RAM copy whose
# height is the preset line count; with Stock the ROM record pointer is returned unchanged.
LOOKUP_SPLIT = 0x100F65FC
LOOKUPS = dict(
    a=dict(site=0x100F6630, prologue=bytes.fromhex('10b50446fff7e2ff'), table=0x115A81E4, size=0x178, height=0,
           records=(0x115A67E0, 0x115A6C48)),
    b=dict(site=0x100F665A, prologue=bytes.fromhex('10b50446fff7cdfff449'), table=0x115A8274, size=0x94, height=0x16,
           records=(0x115A7B80, 0x115A7D3C), lv_output=0x6C,
           # A card patch is applied live, so its hook window may not hold a call that returns inside
           # it: record b is hooked after its bl 0x100F65FC and the ldr of the table base, at
           # 0x100F6664 (adds r1,#0x90; adds.w r1,r1,r4,lsl #3; beq). Entered there with r0 = the
           # split result, r1 = table base - 0x90, r4 = capture code and {r4,lr} on the stack.
           hook=0x100F6664, hook_prologue=bytes.fromhex('903111ebc40102d0')))
# Record b is the front-end resize: +0x16 input lines, +0x1A output width, +0x6C output lines.
# The 4K live-view record (code 4) decimates 4:1 with a fixed phase pattern (5600x3174 -> 1400x794),
# the same pattern photo live view uses for 3728 -> 932. With a preset its output is preset/4 lines
# (even), so the live view carries the whole readout instead of its top 3174 lines.
LV_RECORD = 0x115A7B80
REC_RECORD = 0x115A7D3C    # record b, capture code 8: 4K recording, 5600 x 3174 -> 4000 x 2268 (+0x6C)
REC_STOCK = 2268
# Both direct callers of the aspect getter (0x10143D62 and 0x10143EB6)
# are photo paths. Movie standby uses constants. Leave the getter stock.
LV_SIZE_GETTER = 0x1020C010
FRAME_BYTES = 0x10143E72
FRAME_BYTES_PROLOGUE = bytes.fromhex('70b5437800214e4c00f50052')
# Buffer planner 0x10143CD2(plan, settings) fills {type u8, ..., pitch u16 @2, width @4, height @6,
# width @8, height @0xA}. In 4K movie mode it hard-codes live view 1400x794 (0x10143DD0/DD4) and the
# recording intermediate 4000x2268. With a preset a planned 1400x794 becomes 1400 x (preset/4, even);
# pitch and every other plan are unchanged.
# Display crop table (static RAM, base 0xC18DCEA0, 0x20-byte entries {src w, src h, x, y, crop w, crop h,
# crop w, crop h} as u32): the two 4K live-view entries are source 1400x794 cropped to 139x x 782.
# Window test rewrites their heights per preset (source preset/4, crop source-12) and only over a value
# it recognises; Stock restores 794/782.
# Values are per preset (index 0 = Stock); any of them is recognised as the field's current value.
DISPLAY_FIELDS = tuple((entry + off, tuple(h - trim for h in LV_LINES)) for entry in (0xC18DCF00, 0xC18DCF20)
                       for off, trim in ((4, 0), (0x14, 12), (0x1C, 12)))
# Resize geometry 0x10145752(obj, settings, kind): in 4K movie mode (settings[0] = 1, [4] = 0,
# [0x4D5] = 2, [0x4D6] >= 2) the block at 0x10145A44 picks per-rate entries from the ROM tables at
# 0x115720AC: input 3980x2240 at (10,14) of the 4000x2268 intermediate (obj +0x1E..+0x28) and
# output 3976x2236 at (2,2) (+0x38..+0x3E); pitch and the buffer layout below are derived from
# them. With a recording preset the hook serves both heights + the intermediate's extra lines.
GEOMETRY = 0x10145752
GEOMETRY_SITE = 0x10145A44
GEOMETRY_RESUME = 0x1014598E
GEOMETRY_BYTES = bytes.fromhex('95f8d454714e71488c3606eb85077830143606eb8508143600eb850095e7')
GEOMETRY_TABLE = 0x115720AC
# Full 4K preview on the internal LCD. Keep the native 6-line vertical
# margins and 1-pixel horizontal trim on the 1392-wide ISP surface.
FULL_PRESET = PICKER_LABELS.index('3:2 full rec')
PREVIEW_H = LV_LINES[FULL_PRESET] - 12
PREVIEW_REF_H = 1268
PREVIEW_LCD_H = 476
PREVIEW_TOP = (480 - PREVIEW_LCD_H) // 2
PREVIEW_BODY = 0x10145DBA
PREVIEW_SITES = {
    'preview_isp': (0x10145938, bytes.fromhex('dff8d4c295f8d4540cf1500cf5e7')),
    'preview_body': (0x10145E3C, bytes.fromhex('0420009404aa3b46')),
    'preview_submit': (0x1009E58C, bytes.fromhex('1d9a41f24471444863181832')),
    'preview_graph': (0x1009F5A8, bytes.fromhex('d5f8a800002801d0')),
}
PREVIEW_COUNTERS = ('standby_isp', 'standby_body', 'standby_submit', 'rec_body', 'rec_submit')
# The native MOV video constructor writes the integer half of the 16.16
# tkhd height here. The displaced BL returns exactly at the end of the edit.
TKHD_SITE = 0x102EEEEE
TKHD_BYTES = bytes.fromhex('d4f8341404f2311062f131fb')
TKHD_HEIGHT = 2532  # measured Full field of view, tested on DSC_1195.MOV
# MoviePlayApplicationService caches width, height and resolution class at
# 0xC29024B8 +2/+4/+6. 0x103E5C5E derives UV from width * align16(height).
# Normalize the local height before BOTH the store and the class switch.
PLAYBACK_SITE = 0x104E58C6
PLAYBACK_BYTES = bytes.fromhex('80b24ff0050804274ff00209b0f5347f4ff0030aa080')
# window43: the application cache was already 3840x2160, but the independent
# demux completion (event 0x43060010) copied 3840x2532 into the decoder.
# Both start and restart classify the latter as 1080p at 0x10540B3E.
DECODER_EVENT = 0x10540058
DECODER_COPY = 0x105400AC
DECODER_BYTES = bytes.fromhex('d7485c220c46f03859f492ed')
DECODER_INFO = 0xC1F5C898
DECODER_CLASS = 0x10540B3E
# window44: the Z30 submitted 720x400 at y=40. Each LCD frame has
# contiguous Y/UV planes and the observed pool step was 0x151800.
MOVIE_LCD = 0xC290263C
MOVIE_OUTPUT = 0xC290800C  # +0x1c in 0x10501C4C, cleared at 0x10501EE4
MOVIE_SCALE = 0x10542BD0
MOVIE_SCALE_BYTES = bytes.fromhex('05f154001c220546')
MOVIE_SUBMIT = 0x1050182C
MOVIE_SUBMIT_BYTES = bytes.fromhex('c4e91b10009204f16c02')
MOVIE_LCD_H = 480  # 3:2, maintain the stock 16-line alignment
assert 720 * MOVIE_LCD_H * 2 <= 0x151800
assert PREVIEW_H == 918 and 2 * 1392 * PREVIEW_H <= 0xB7C600
assert 768 * 512 <= 0x12D400 and 0x12D400 + 768 * 256 <= 0x1C4000
# Recording ring 0x100B33EC -> 0x101452DA(obj, 4): 4 x 0x351A00 from the pool at 0x87AB1400 (next pool at
# 0x88800000). Fixed-rate line store: 0x351A00 / 1504 bytes = 2313 lines, the intermediate row where
# processing stopped on camera in every recording preset (window16-23). Under a recording preset the
# request becomes 3 x 4 MiB (2789 lines) in the same pool.
ALLOC_SITE = 0x101452FC
ALLOC_RESUME = 0x10145304
ALLOC_BYTES = bytes.fromhex('3d48cde902040146')
ALLOC_STOCK = (4, 0x351A00)
ALLOC_REC = (3, 0x400000)
ALLOC_POOL = 0xD46800
# Per-mode sensor size 0x10132128(mode, size, offset): codes 4 and 8 (4K live view / recording) get
# 5600 x 3174 via `movw r6,#0xc66` at 0x10132158. window25 on camera: the RAW intermediate itself has
# uncorrected focus-pixel rows from row ~2265 (= 3174 / 1.4) down, so under a preset the height
# becomes the preset's readout lines.
SENSOR_SIZE = 0x10132128
SENSOR_SITE = 0x10132158
SENSOR_RESUME = 0x10132162
SENSOR_BYTES = bytes.fromhex('40f66646092d40f22240')   # movw r6,#0xc66; cmp r5,#9; movw r0,#0x422
SENSOR_STOCK = 3174
RESIZE_IN = (3980, 2240)
RESIZE_AT = (2, 2)       # of the output rectangle in the input
RESIZE_OUT = (3976, 2236)
PLANNER = 0x10143CD2
PLANNER_PROLOGUE = bytes.fromhex('2de9f05f044602220326')
LOOKUP_XY = 0x100F6CE0
LOOKUP_XY_PROLOGUE = bytes.fromhex('70b514460546fff7')
WINDOW_RECORDS = WINDOW_BUFFER + 24 + 4
RECORD_OFFSETS = dict(a=WINDOW_RECORDS, b=WINDOW_RECORDS + 2 * LOOKUPS['a']['size'])
# Capture crop window: 0x100CB682(rec) is the only caller path of the writer 0x1011FD80, which
# programs 0x2006BA00..0C from rec+0x1E/+0x20/+0x22/+0x24 (x, y, width, height; stock 0, 0,
# 5600, 3174 in 4K). With a preset active a 5600x3174 rec is passed as a copy whose height is
# the preset line count; the firmware's own struct is never written.
CROP_WRAPPER = 0x100CB682
CROP_WRAPPER_BYTES = bytes.fromhex('01467948006854f07abb')
CROP_WRITER = 0x1011FD80
CROP_CONTEXT = 0xC180913C
CROP_BYTES = 0x28
CROP_COPY = WINDOW_RECORDS + 2 * (LOOKUPS['a']['size'] + LOOKUPS['b']['size'])
# The two auxiliary descriptor builders share five 4K rate entries (1000x567,
# 500x284). Only the heights change. Stock code computes pitches, crops and bases.
AUX_SINGLE = 0x101451CA
AUX_PAIR = 0x101454DC
AUX_SITES = {
    'aux_single': (0x10145238, bytes.fromhex('02278180072642880021')),
    'aux_pair': (0x101455A0, bytes.fromhex('3988e18379882184318861867188a186')),
}
AUX_TABLE = 0x11571D50
AUX_HEIGHTS = tuple(((rec_lines(v) if v else REC_STOCK) // 4,
                     ((rec_lines(v) if v else REC_STOCK) + 7) // 8) for _, v in PRESETS)
assert all(q * 4512 <= ALLOC_STOCK[1] and q * 4512 <= 0x5B3200
           and 0x5B3200 + e * 1504 <= 0x6ABC00 for q, e in AUX_HEIGHTS)
# 4K movie standby (settings[0] = 1, [4] != 0, [0x4D5] = 2) takes the same builders from
# base + 0x50: five 350x199 entries, pair 175x100 at +0x78 (pitches 1584 / 528). window29
# users saw a dirty translucent band over exactly the extra standby rows while recording
# (aux fixed by window28) was clean. Heights follow the live view: ceil(lines/4), ceil(lines/8);
# Full gives 350x233 / 175x117, the stock 3:2 photo standby entries of the same table.
AUX_STANDBY = 0x11571D3C
AUX_STANDBY_HEIGHTS = tuple(((lv + 3) // 4, (lv + 7) // 8) for lv in LV_LINES)
assert AUX_STANDBY_HEIGHTS[0] == (199, 100) and AUX_STANDBY_HEIGHTS[-1] == (233, 117)
assert all(q * 1584 <= 0x5B3200 and e * 528 <= 0x6ABC00 - 0x5B3200 for q, e in AUX_STANDBY_HEIGHTS)

# Window27 captured live view after 2000 writes. Gate on the recording DMA
# dimensions and keep the original object address for identification only.
SNAP_COUNT = CROP_COPY + CROP_BYTES
SNAP_OBJ = SNAP_COUNT + 4
SNAP_SEQ = SNAP_OBJ + 4
SNAP_BUF = SNAP_SEQ + 4         # runtime slot buffer (allocated on the first 4K geometry call)
SNAP_PRESET = SNAP_BUF + 4
AUX_STATS = SNAP_PRESET + 4       # cumulative hits and last heights for each builder
PREVIEW_STATS = AUX_STATS + 16
PREVIEW_PROBES = PREVIEW_STATS + 4 * len(PREVIEW_COUNTERS)
TKHD_STATS = PREVIEW_PROBES + 2 * 32
AUX_STANDBY_STATS = TKHD_STATS + 16   # standby single hits/heights, pair hits/heights
PDAF_FLAG = AUX_STANDBY_STATS + 16    # focus-pixel start row for this sequence, 0 = leave packets
PDAF_BUFFER = PDAF_FLAG + 4           # 0x0800 packet copy at +0, 0x081D at +16
PDAF_STATS = PDAF_BUFFER + 32         # rewrites of the 0x0800 and 0x081D packets
PLAYBACK_STATS = PDAF_STATS + 8  # visits, last input w/h, matched clips (visits)
SWITCH_STATS = PLAYBACK_STATS + 12  # rewritten SPI packets, standby plans, mode, pitch, height
DECODER_STATS = SWITCH_STATS + 20  # valid headers, last width, original height, corrections
GRAPH_STATS = DECODER_STATS + 16
GRAPH_SLOTS = 16
MOVIE_TAG = GRAPH_STATS + 32 * GRAPH_SLOTS
ICON_LOG_ENTRIES = 512
ICON_LOG_OFFSET = MOVIE_TAG + 4
HUD_ICON_STATS = ICON_LOG_OFFSET + 4 + 2 * ICON_LOG_ENTRIES  # selector calls, OG selections, last fill/outline pair
SNAP_DELAY = 48                  # earliest sample, in CMOS serial writes
SNAP_FALLBACK = 96               # capture the front end even if both ISP channels are idle
SNAP_LIMIT = 2000
SNAP_WINDOWS = ((0x20068000, 0x4000), (0x20200000, 0x6000), (0x20380000, 0x10000), (0x203C0000, 0x10000),
                (0x2C011000, 0x1000))
SNAP_ALLOC = 0x10211F4C          # (bytes, 0) -> pinned buffer or 0; called once from the geometry hook
SNAP_OBJ_BYTES = 0
SNAP_HEADER = 32                  # seq, armed preset, object pointer, tick, AUX_STATS
SNAP_SLOT = SNAP_HEADER + SNAP_OBJ_BYTES + sum(size for _, size in SNAP_WINDOWS)
STATUS = cs.STATUS + tuple(label for label, _ in PRESETS)
WINDOW_STATUS = len(cs.STATUS)
SIZES = dict(cs.SIZES, bitrate_labels=448, bitrate_action=256, spi_hook=1024, window_cycle=1024,
             size_hook=192, size_original=32, record_fix_a=192, record_fix_b=256, lookup_a=96, lookup_b=96, lookup_b_tail=96,
             lookup_xy=64, crop_hook=160, plan_hook=256, plan_original=24, geometry_hook=384, sensor_hook=128, snap_tick=512,
             frame_bytes=160, frame_bytes_original=32, playback_height=224, decoder_copy=208,
             movie_tag=64, movie_scale=240, movie_submit=144,
             aux_single=192, aux_pair=224, aux_heights=128,
             preview_match=336, preview_isp=176, preview_body=144, preview_submit=192, preview_graph=288,
             preview_probe=128, tkhd_height=160,
             window_set=1024, window_pick=64)
# Open gate rows at the end of the stock Frame size/frame rate list (page 205, 13 rows:
# 4K 30/25/24p, 1080 120..24p, three slow-motion). Each stock row's OK handler stores the
# (size, rate, 0) triple through 0x10465998 and returns to the movie menu; the page's init
# (record word 0, 0x104860A8) focuses the row of the current triple. An Open gate row sets
# the Full preset, then runs the stock 4K row of its rate; every stock row first clears a
# preset. The init focus moves from the stock 4K row to its Open gate row while Full is set.
FRAME_PAGE = 0xC1835060
FRAME_ROWS = 13
FRAME_HANDLERS = (0x10487487, 0x1048749D, 0x104874B3, 0x104874C9, 0x104874DF, 0x104874F5, 0x1048750B,
                  0x1048751F, 0x10487535, 0x10487565, 0x1048757B, 0x10487591, 0x104875A7)
OG_SOURCE_ROWS = (0, 1, 2)
OG_LABELS = ('Open gate 3:2; 30p', 'Open gate 3:2; 25p', 'Open gate 3:2; 24p')
# Nikon C1.20 movie electronic VR property and its two menu handlers.
EVR = 0xC2F
EVR_ON_FN, EVR_OFF_FN = 0x1048BB9C, 0x1048BBA6
OG_SLOT = BLOCKS['open_gate'][0]
REFRESH_BLOCKS = ('open_gate',)
OK_EVENTS = (0x256, 0x25B, 0x27E)
SIZES.update({f'og_row{i}': 144 for i in range(len(OG_LABELS))})
SIZES.update({f'fs_wrap{i}': 64 for i in range(FRAME_ROWS)})
# 1080p HQ rows after them (hq=True, docs/oversampled-1080p.md): the camera records the stock 4K mode of the same
# rate, and oversampled_copy.py makes 1080p of it while the word at page['hq']['flag'] is set. The choice is saved
# (WL.CFG): the camera itself only remembers 4K, and would go back to it after every power-off.
HQ_LABELS = ('1080p HQ; 30p', '1080p HQ; 25p', '1080p HQ; 24p')
HQ_SLOT = BLOCKS['hq1080'][0]
HQ_MAGIC = 0x31514857   # WHQ1
HQ_SIZES = {**{f'hq_row{i}': 64 for i in range(len(HQ_LABELS))}, 'hq_set': 256, 'hq_on': 128, 'hq_restore': 128,
            # These also end an HQ choice.
            **{name: 96 for name in SIZES if name.startswith('fs_wrap')}}
SIZES.update(og_focus=128, init_framesize=96, select_framesize=128, image_remap=224)
# Stock 0x10132128(request, size_out, offset_out) returns the sensor raw size per capture
# code (5600x3174 for the 4K codes 4 and 8). With a preset active the wrapper reports
# the preset's line count for exactly that size, so capture is configured for the taller
# sensor window. Every other size is returned unchanged.
RAW_SIZE = 0x10132128
RAW_SIZE_PROLOGUE = bytes.fromhex('f0b5002414805480')  # push {r4-r7,lr}; movs r4,#0; strh r4,[r2]; strh r4,[r2,#2]
RAW_WIDTH = 5600
# Drive data (RAM copy at [CTX+0x14]) holds a 0x80-byte geometry record per drive type at
# 0x5000 + type*0x80; +0x40..+0x46 are the capture window x, y, width, height. Window test
# writes the 4K record height (type 6) in RAM only, and only over a value it recognises.
GEOMETRY_HEIGHT = 0x5000 + 6 * 0x80 + 0x46
# Two further 4K line counts in drive data: the 4K SIF record (fields 1, 707, 260, 0, 0, 850, 28, 0,
# 5656, 5600, 56, 186, 3174, 2828, 3, 512, 7, 12, 12, 12, 7 from 0xCE0) and the size table at 0xF01AA
# (5600 at +0xC, 3174 at +0x10). window35 and earlier used 0x8E0 + 6*0xA0 + 0x58 = 0xD38 for the SIF
# height, which holds 0, so that field was never rewritten. The SIF height is at 0xCF8. With the
# focus-pixel first row 7 and period 12, (3174 - 7) / 12 rounds up to 264, the number of
# focus-pixel rows corrected in every preset; the yellow rows start at window row 7 + 12 * 264.
SIF_HEIGHT = 0xCE0 + 2 * 12
HEIGHT_OFFSETS = (GEOMETRY_HEIGHT, SIF_HEIGHT, 0xF01B6)
# window37: the SIF focus-pixel phase. In 4K, SIF 0x20061274 = (mode 2, first row 7) and 0x2006127C = 7
# come from SIF record fields 16 and 20 (both 7, periods 12/12/12 between them); photo live view
# has mode 0 there. With a preset both fields become 7 + upward shift (same phase, period 12), so
# the corrected rows follow the sensor rows. Rewritten only over 7/199/295 with 12/12/12 between.
SIF_PDAF = (0xCE0 + 2 * 16, 0xCE0 + 2 * 20)
SIF_PDAF_FIRST = (7,) + tuple(7 + STOCK_START - v[0] for _, v in PRESETS[1:])
assert SIF_PDAF_FIRST == (7, 199, 295, 199)
# Drive data 0xF0208 holds 3 u16 per mode (photo 285/12/264, 4K 7/12/264, 1080p 0). window32
# rewrote the 4K first row (7 -> 199) in RAM when a preset was picked: the value reached RAM but
# the yellow rows in DSC_1207 did not move and no RAM copy of the table exists, so it is not
# read while recording. Not installed any more.
# Sensor registers 0x0802 and 0x081E are 315 in the 4K (and photo live-view) main sequence:
# 308 + 7, and 315 + 88 * 36 = 3483 ends at the stock 4K window bottom (0x0804 = 88). If the
# sensor's focus-pixel correction counts these from the readout start, moving the start up by
# 192 rows leaves the lowest 192 focus-pixel rows uncorrected, as seen. window33 sent
# 315 + upward shift in the 0x0800 / 0x081D packets after a rewritten 4K main packet: the
# rewrite reached the sensor but the yellow rows in DSC_1209 did not move and no new rows
# appeared at the top. Not installed any more (cmos_spi keeps the optional rewrite).
PDAF_STOCK_FIRST = 315
PDAF_FIRST = (PDAF_STOCK_FIRST,) + tuple(PDAF_STOCK_FIRST + STOCK_START - v[0] for _, v in PRESETS[1:])
assert PDAF_FIRST == (315, 507, 603, 507)


def _preview(plan, f, page, observe=True):
    """Adjust native preview descriptors before planning and match the queued LCD rectangle."""
    from ...assembly import jump
    for name in ('preview_match', 'preview_probe', *PREVIEW_SITES):
        f[name] = plan.alloc(bytes(SIZES[name]))
    sizes = plan.alloc(struct.pack('<6H', 1392, PREVIEW_H, 1390, PREVIEW_H, 1920, PREVIEW_REF_H))
    rect = plan.alloc(struct.pack('<4H', 0, PREVIEW_TOP, 720, PREVIEW_TOP + PREVIEW_LCD_H))
    codes = page['codes']
    # Sample before matching so a rejected recording frame is diagnosable
    # even if no delayed register snapshot was published. No saved pointers.
    # r0 = settings, r1 = packed size, r2 = stage offset, r3 = slot bytes / route.
    codes['preview_probe'] = f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;mov r6,r2;
        push {{r2,r3}};{n(f['get'])}pop {{r2,r3}};cbz r0,done;
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};bne done;
        {c('r1',page['state_offset'] + PREVIEW_PROBES)}add r0,r1;add r0,r6;
        str r5,[r0,#4];str r3,[r0,#8];
        ldr.w r1,[r4,#0x4d4];str r1,[r0,#12];ldrb.w r1,[r4,#0xac];str r1,[r0,#16];
        ldr.w r1,[r4,#0xcc];str r1,[r0,#20];ldr.w r1,[r4,#0xd0];str r1,[r0,#24];
        ldrb.w r1,[r4,#0x46c];str r1,[r0,#28];ldr r1,[r0];adds r1,#1;str r1,[r0];
    done:pop {{r4-r6,pc}};'''
    # r0 = capture settings, r1 = byte offset in the standby counters.
    # During recording only the LCD branch is eligible, with the same mode
    # (+0x4D6: 6 at 24p, 4 at 30p measured on DSC_1213, 5 assumed for 25p)
    # checks as the recording geometry. Only the LCD stages depend on the
    # panel rectangle. The 4K standby ISP can be built before that is ready.
    # On i-menu changes the last standby jobs can still be from the
    # preceding drive request. Keep their ISP, LCD and submit geometry
    # together. A selector change is a request boundary, not a DMA fence.
    codes['preview_match'] = f'''push {{r4,lr}};mov r4,r1;
        ldrh r1,[r0];cmp r1,#1;bne skip;
        ldrh.w r1,[r0,#0x4d4];movw r2,#0x202;cmp r1,r2;bne skip;
        cmp r4,#0;bne outputs;ldr r1,[r0,#4];cmp r1,#0;beq skip;b standby;
    outputs:
        ldrb.w r1,[r0,#0xac];cmp r1,#1;beq panel;
        cmp r1,#5;bne skip;ldr r1,[r0,#4];cmp r1,#0;bne skip;
        ldrb.w r1,[r0,#0x46c];cmp r1,#1;bne skip;
    panel:
        ldrh.w r1,[r0,#0xb6];cmp r1,#720;bne skip;
        ldrh.w r1,[r0,#0xb8];cmp r1,#480;bne skip;
        ldr.w r1,[r0,#0xcc];cmp r1,#{38 << 16};bne skip;
        ldr.w r1,[r0,#0xd0];{c('r2',720 | (442 << 16))}cmp r1,r2;bne skip;
        ldr r1,[r0,#4];cmp r1,#1;beq standby;cmp r1,#0;bne skip;
        ldrb.w r1,[r0,#0x4d6];cmp r1,#2;beq recording;cmp r1,#4;blo skip;cmp r1,#6;bhi skip;
    recording:adds r4,#8;
    standby:{n(f['get'])}cmp r0,#0;beq skip;
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r1,[r0,r1];
        cmp r4,#8;bhi selected;
        {c('r2',page['state_offset'] + IMENU_PREVIEW)}add r2,r0;
        ldr r3,[r2,#4];cbz r3,selected;
        {c('r12',page['state_offset'] + cs.ct.LOG_INDEX)}ldr r12,[r0,r12];
        ldr r1,[r2];cmp r1,r12;bne advanced;
        ldr r1,[r2,#8];adds r1,#1;str r1,[r2,#8];
        subs r1,r3,#1;b selected;
    advanced:movs r1,#0;str r1,[r2,#4];str r12,[r2,#12];
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r1,[r0,r1];
    selected:cmp r1,#{FULL_PRESET};bne skip;
        {c('r1',page['state_offset'] + PREVIEW_STATS)}add r1,r0;
        ldr r2,[r1,r4];adds r2,#1;str r2,[r1,r4];movs r0,#1;pop {{r4,pc}};
    skip:movs r0,#0;pop {{r4,pc}};'''
    # The stock tail derives pitch and UV from the selected input. Support
    # both 0x1b pool layouts from 0x10145B3A. Exclude half-height and record.
    codes['preview_isp'] = f'''push {{r0-r3,r12,lr}};
        ldrb.w r1,[r5,#0x4d4];{c('r2',GEOMETRY_TABLE + 0x50)}add.w r9,r2,r1,lsl #2;
        cmp.w r10,#0x1b;bne keep;
        {c('r2',GEOMETRY_TABLE + 8)}cmp r0,r2;bne keep;adds r2,#0x28;cmp r8,r2;bne keep;
        ldr r1,[r4,#4];ldr r1,[r1,#4];{c('r2',0x1105800)}cmp r1,r2;beq match;
        {c('r2',0xb7c600)}cmp r1,r2;bne keep;
    match:
        mov r0,r5;movs r1,#0;{n(f['preview_match'])}cbz r0,keep;
        {c('r0',sizes)}str r0,[sp];add.w r8,r0,#4;add.w r9,r0,#8;
    keep:ldrb.w r5,[r5,#0x4d4];pop {{r0-r3,r12,lr}};{c('r12',0x10145993)}bx r12;'''
    # Give the native allocator the active size before it rounds to 768x512.
    # The class 0x1c slot and fixed UV offset are unchanged.
    codes['preview_body'] = f'''ldrh r0,[r6];cmp r0,#1;bne keep;ldr r0,[r6,#4];cbnz r0,match;
        mov r0,r6;ldr r1,[sp,#0x10];movs r2,#0;ldr r3,[r5,#4];ldr r3,[r3,#4];{n(f['preview_probe'])}
    match:ldr r0,[sp,#0x10];{c('r1',720 | (404 << 16))}cmp r0,r1;bne keep;
        ldr r0,[r5,#4];ldr r0,[r0,#4];cmp r0,#0x1c4000;bne keep;
        mov r0,r6;movs r1,#4;{n(f['preview_match'])}cbz r0,keep;
        movw r0,#{PREVIEW_LCD_H};strh.w r0,[sp,#0x12];
    keep:movs r0,#4;str r4,[sp];add r2,sp,#0x10;mov r3,r7;{c('r12',0x10145E45)}bx r12;'''
    # Submit copies two rectangle words. Only replace the pointer when the
    # local surface really contains the expanded image for this LCD.
    codes['preview_submit'] = f'''ldr r2,[sp,#0x74];adds r2,#0x18;
        add.w r1,r4,#0xcc;cmp r2,r1;bne keep;
        ldrh r1,[r4];cmp r1,#1;bne keep;ldr r1,[r4,#4];cbnz r1,match;
        mov r0,r4;ldrh.w r1,[sp,#0x12];ldrh.w r3,[sp,#0x14];orr.w r1,r1,r3,lsl #16;
        ldr r3,[sp,#0x6c];push {{r2,lr}};movs r2,#32;{n(f['preview_probe'])}pop {{r2,lr}};
    match:
        ldrh.w r1,[sp,#8];cmp r1,#2;bne keep;
        ldrh.w r1,[sp,#0x12];cmp r1,#720;bne keep;
        ldrh.w r1,[sp,#0x14];cmp r1,#{PREVIEW_LCD_H};bne keep;
        push {{r2,lr}};mov r0,r4;movs r1,#8;{n(f['preview_match'])}pop {{r2,lr}};cbz r0,keep;
        {c('r2',rect)}
    keep:movw r1,#0x1744;{c('r0',0x10098F61)}adds r3,r4,r1;{c('r12',0x1009E599)}bx r12;'''
    # Observe the graph's own copies after all four native copies. Keep only
    # dimensions and plane deltas per selector sequence, never frame pointers.
    codes['preview_graph'] = f'''push {{r0-r3,r6-r8,lr}};
        add.w r6,r4,#0x14;addw r7,r4,#0x254;
        ldrh r1,[r6,#0x1a];cmp r1,#1392;bne done;
        ldrh r1,[r7,#0x1a];cmp r1,#768;bne done;
        {n(f['get'])}cmp r0,#0;beq done;
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};beq observe;
        {c('r1',page['state_offset'] + IMENU_COMMITS)}ldr r1,[r0,r1];cmp r1,#0;beq done;
    observe:
        {c('r1',page['state_offset'] + cs.ct.LOG_INDEX)}ldr r8,[r0,r1];cmp r8,#0;beq done;
        {c('r1',page['state_offset'] + GRAPH_STATS)}add r0,r1;
        and r1,r8,#{GRAPH_SLOTS - 1};add.w r0,r0,r1,lsl #5;
        ldr r1,[r0];cmp r1,r8;beq update;
        movs r1,#0;str r1,[r0,#4];str r1,[r0,#24];str r1,[r0,#28];
    update:
        movs r1,#0;str r1,[r0];dmb ish;
        ldr r1,[r0,#4];adds r1,#1;str r1,[r0,#4];
        ldrh r1,[r6,#0x20];str r1,[r0,#8];
        ldr r2,[r6,#0x30];ldr r3,[r6,#0x2c];subs r2,r3;str r2,[r0,#12];
        ldrh r3,[r7,#0x24];str r3,[r0,#16];
        ldr r3,[r7,#0x30];ldr r7,[r7,#0x2c];subs r3,r7;str r3,[r0,#20];
        movw r7,#{PREVIEW_H};cmp r1,r7;beq planes;
        ldr r7,[r0,#24];adds r7,#1;str r7,[r0,#24];
    planes:
        movw r7,#1392;mul r1,r7,r1;cmp r1,r2;bne bad;
        {c('r7',0x12d400)}cmp r3,r7;beq publish;
    bad:ldr r7,[r0,#28];adds r7,#1;str r7,[r0,#28];
    publish:dmb ish;str r8,[r0];
    done:pop {{r0-r3,r6-r8,lr}};
        ldr.w r0,[r5,#0xa8];cmp r0,#0;beq resume;str.w r0,[r4,#0x734];
    resume:{c('r12',0x1009F5B5)}bx r12;'''
    for name, (site, original) in PREVIEW_SITES.items():
        if name == 'preview_graph' and not observe:
            continue                    # only records what the graph got
        plan.edit(site, jump(site, f[name], len(original)), '4K Full preview: ' + name, original)


def _legacy_track_height(plan, f, page):
    """Set only the display height of the current Full 4K MOV video track (24p, 25p or 30p timescale)."""
    from ...assembly import jump
    f['tkhd_height'] = plan.alloc(bytes(SIZES['tkhd_height']))
    # Use the stock big-endian writer. Keep the shared configuration, avc1,
    # SPS, matrix and fractional half of the track dimensions unchanged.
    page['codes']['tkhd_height'] = f'''ldr.w r1,[r4,#0x434];cmp r1,#2160;bne write;
        ldr.w r0,[r4,#0x430];cmp r0,#3840;bne write;
        {n(f['get'])}cbz r0,stock;
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};bne stock;
        {c('r1',page['state_offset'] + TKHD_STATS)}add r0,r1;
        ldr r1,[r0];adds r1,#1;str r1,[r0];ldrb r1,[r4];str r1,[r0,#4];
        ldr.w r2,[r4,#0x43c];str r2,[r0,#8];cmp r1,#0;bne stock;
        movw r3,#24000;cmp r2,r3;beq rate;movw r3,#25000;cmp r2,r3;beq rate;movw r3,#30000;cmp r2,r3;bne stock;
    rate:
        ldr r1,[r0,#12];adds r1,#1;str r1,[r0,#12];movw r1,#{TKHD_HEIGHT};b write;
    stock:ldr.w r1,[r4,#0x434];
    write:addw r0,r4,#0x131;{c('lr',(TKHD_SITE + len(TKHD_BYTES)) | 1)}{c('r12',0x1045155D)}bx r12;'''
    plan.edit(TKHD_SITE, jump(TKHD_SITE, f['tkhd_height'], len(TKHD_BYTES)),
              'Full 4K MOV video track display height', TKHD_BYTES)


def _movie_aspect(plan, f, page, native):
    from ...assembly import jump
    # Playback may precede menu allocation. The card payload is writable
    # RAM. Direct EG builds must use the menu state instead of ROM.
    f['movie_tag'] = plan.alloc(bytes(SIZES['movie_tag']))
    if plan.card:
        page['codes']['movie_tag'] = c('r0', plan.alloc(bytes(4))) + 'bx lr;'
    else:
        page['codes']['movie_tag'] = f'''push {{r4,lr}};{n(f['bitrate_get'])}cbz r0,done;
            {c('r1',MOVIE_TAG)}add r0,r1;done:pop {{r4,pc}};'''
    tag = n(f['movie_tag'])  # 0 unknown, 1 ordinary, 2 Full
    native_clip = native_scale = native_class = ''
    if native:
        from . import native_og
        page['native_og'] = native_og.add(plan, f['get'], page['state_offset'], WINDOW_PRESET,
                                          FULL_PRESET, DECODER_CLASS, TKHD_STATS)
        native_clip = f'''movw r12,#{native_og.WIDTH};cmp r2,r12;bne legacy;
            movw r12,#{native_og.HEIGHT};cmp r3,r12;bne resume;b mark;legacy:'''
        native_scale = f'''movw r2,#{native_og.WIDTH};cmp r1,r2;bne legacy;
            ldr r1,[r0,#8];movw r2,#{native_og.HEIGHT};cmp r1,r2;beq scale;b keep;legacy:'''
        # The stock code goes on to pick the size class by the height: 2160 is 4K, unknown ones do not play.
        native_class = f'''movw r12,#{native_og.HEIGHT};cmp r0,r12;bne known;
            ldrh r1,[r4,#2];movw r12,#{native_og.WIDTH};cmp r1,r12;bne known;movw r0,#2160;known:'''
    else:
        _legacy_track_height(plan, f, page)

    # The clip may predate this boot. Do not depend on the current preset or
    # an allocated menu state. Never write back to the file or media database.
    f['playback_height'] = plan.alloc(bytes(SIZES['playback_height']))
    page['codes']['playback_height'] = f'''uxth r0,r0;ldrh r1,[r4,#2];
        push {{r0-r3,r12,lr}};{tag}cbz r0,stats;movs r3,#0;str r3,[r0];
    stats:
        {n(f['get'])}cbz r0,check;
        {c('r1',page['state_offset'] + PLAYBACK_STATS)}add r0,r1;
        ldr r1,[r0];adds r1,#1;str r1,[r0];ldrd r2,r3,[sp];strh r3,[r0,#4];strh r2,[r0,#6];
    check:mov r2,r0;ldrd r0,r1,[sp];cmp r1,#3840;bne done;
        movw r3,#{TKHD_HEIGHT};cmp r0,r3;bne done;
        movw r0,#2160;str r0,[sp];cbz r2,done;
        ldr r1,[r2,#8];adds r1,#1;str r1,[r2,#8];
    done:pop {{r0-r3,r12,lr}};mov.w r8,#5;movs r7,#4;mov.w r9,#2;
        mov.w sl,#3;strh r0,[r4,#4];{native_class}cmp.w r0,#720;
        {c('r12',(PLAYBACK_SITE + len(PLAYBACK_BYTES)) | 1)}bx r12;'''
    plan.edit(PLAYBACK_SITE, jump(PLAYBACK_SITE, f['playback_height'], len(PLAYBACK_BYTES)),
              'Decode Open Gate MOV using the coded 4K height', PLAYBACK_BYTES)

    # Replay the original ARM memcpy, then normalize only its private result
    # before the stock callback signals readiness. Never edit parser input.
    f['decoder_copy'] = plan.alloc(bytes(SIZES['decoder_copy']))
    page['codes']['decoder_copy'] = f'''mov r4,r1;movs r2,#0x5c;{c('r0',DECODER_INFO)}
        {n(0x10199BDC, thumb=False)}
        {tag}cbz r0,valid;movs r3,#1;str r3,[r0];
    valid:
        ldr r0,[r4,#0x58];cbnz r0,resume;
        {n(f['get'])}cbz r0,check;
        {c('r1',page['state_offset'] + DECODER_STATS)}add r0,r1;
        ldr r1,[r0];adds r1,#1;str r1,[r0];ldrd r2,r3,[r4,#4];strd r2,r3,[r0,#4];
    check:{c('r1',DECODER_INFO)}ldrd r2,r3,[r1,#4];{native_clip}cmp r2,#3840;bne resume;
        movw r2,#{TKHD_HEIGHT};cmp r3,r2;bne resume;
        movw r2,#2160;str r2,[r1,#8];
    mark:push {{r0,r1}};{tag}cbz r0,publish;
        movs r2,#2;str r2,[r0];
    publish:pop {{r0,r1}};dmb ish;cbz r0,resume;
        ldr r1,[r0,#12];adds r1,#1;str r1,[r0,#12];
    resume:{c('r12',(DECODER_COPY + len(DECODER_BYTES)) | 1)}bx r12;'''
    plan.edit(DECODER_COPY, jump(DECODER_COPY, f['decoder_copy'], len(DECODER_BYTES)),
              'Use coded dimensions before movie decoder initialization', DECODER_BYTES)

    # 0x1053FB88 has just copied the output configuration onto this job's
    # stack. 0x10543C16 consumes it and 0x10542C1A computes UV = Y + w*h.
    # Only change the measured internal LCD path, with no second output.
    f['movie_scale'] = plan.alloc(bytes(SIZES['movie_scale']))
    page['codes']['movie_scale'] = f'''
        {tag}cmp r0,#0;beq keep;ldr r0,[r0];cmp r0,#2;bne keep;
        ldr r0,[sp,#0x58];cmp r0,#1;bne keep;ldr r0,[sp,#0x64];cbnz r0,keep;
        ldr r0,[sp,#0x60];cmp r0,#1;bne keep;
        {c('r1',720 | (400 << 16))}ldr r0,[sp,#0x5c];cmp r0,r1;bne keep;
        {c('r2',MOVIE_LCD)}ldr r0,[r2];cmp r0,#1;bne keep;
        ldr r0,[r2,#4];cmp r0,r1;bne keep;ldr r0,[r2,#8];cmp r0,#{40 << 16};bne keep;
        ldr r0,[r2,#12];{c('r1',720 | (440 << 16))}cmp r0,r1;bne keep;
        {c('r0',DECODER_INFO)}ldr r1,[r0,#4];{native_scale}cmp r1,#3840;bne keep;
        ldr r1,[r0,#8];cmp r1,#2160;bne keep;
    scale:movw r0,#{MOVIE_LCD_H};strh.w r0,[sp,#0x5e];
    keep:add.w r0,r5,#0x54;movs r2,#0x1c;mov r5,r0;
        {c('r12',MOVIE_SCALE + len(MOVIE_SCALE_BYTES) + 1)}bx r12;'''
    plan.edit(MOVIE_SCALE, jump(MOVIE_SCALE, f['movie_scale'], len(MOVIE_SCALE_BYTES)),
              'Scale Full movies to the 3:2 panel', MOVIE_SCALE_BYTES)
    # Use the actual queued plane spacing, so a prior stock frame never
    # inherits the new rectangle when the clip or output changes.
    f['movie_submit'] = plan.alloc(bytes(SIZES['movie_submit']))
    page['codes']['movie_submit'] = f'''
        cmp r5,#0;bne keep;cmp r1,#{40 << 16};bne keep;
        {c('r12',720 | (440 << 16))}cmp r0,r12;bne keep;
        push {{r0-r3}};ldr r0,[r4,#0x24];ldr r1,[r4,#0x20];subs r0,r1;
        {c('r1',720 * MOVIE_LCD_H)}cmp r0,r1;bne restore;
        {tag}cbz r0,compare;ldr r0,[r0];
    compare:cmp r0,#2;
    restore:pop {{r0-r3}};bne keep;
        movs r1,#0;{c('r0',720 | (MOVIE_LCD_H << 16))}
    keep:strd r1,r0,[r4,#0x6c];str r2,[sp];add.w r2,r4,#0x6c;
        {c('r12',MOVIE_SUBMIT + len(MOVIE_SUBMIT_BYTES) + 1)}bx r12;'''
    plan.edit(MOVIE_SUBMIT, jump(MOVIE_SUBMIT, f['movie_submit'], len(MOVIE_SUBMIT_BYTES)),
              'Match movie LCD rectangle to the scaled Y/UV frame', MOVIE_SUBMIT_BYTES)


def _hq_codes(plan, f, page):
    """The 1080p HQ choice. hq_set(on) stores and saves it; hq_on() for the i menu: is an HQ row the current size?"""
    hq, codes = page['hq'], page['codes']
    call = lambda name: n(f[name])
    cells = f'''{c('r1',hq['ids'])}{c('r3',CELL_IMAGES + 8)}ldrh r2,[r1];cbz r2,drawn;str r2,[r3];
        ldrh r2,[r1,#2];str r2,[r3,#20];ldrh r2,[r1,#4];str r2,[r3,#40];drawn:'''
    # Menu task. window_set puts the readout and the i-menu images back to stock 4K first.
    codes['hq_set'] = f'''push {{r4-r6,lr}};sub sp,#16;mov r4,r0;{call('bitrate_get')}cmp r0,#0;beq done;
        movs r1,#0;{call('window_set')}{c('r5',hq['flag'])}ldr r6,[r5];str r4,[r5];dmb ish;
        cbz r4,drawn;{cells}
        cmp r4,r6;beq done;movs r1,#0;strd r4,r1,[sp];strd r1,r1,[sp,#8];
        {c('r0',HQ_MAGIC)}mov r1,sp;{call('cfg_write')}
    done:add sp,#16;pop {{r4-r6,pc}};'''
    codes['hq_restore'] = f'''push {{r4,lr}};sub sp,#16;{c('r0',HQ_MAGIC)}mov r1,sp;{call('cfg_read')}cmp r0,#1;bne done;
        ldr r0,[sp];cmp r0,#1;bne done;{c('r4',hq['flag'])}str r0,[r4];
        {cells}
    done:movs r0,#0;add sp,#16;pop {{r4,pc}};'''
    # The size may have changed outside this list (a menu reset, or without the card): then the choice is over.
    get = n(0x10465984)
    codes['hq_on'] = f'''push {{r4,r5,lr}};sub sp,#12;{c('r4',hq['flag'])}ldr r0,[r4];cmp r0,#0;beq done;
        movw r0,#0xc02;{get}mov r5,r0;movw r0,#0xc03;{get}mov r4,r0;movw r0,#0xc04;{get}mov r2,r0;
        movs r3,#0xff;str r3,[sp,#4];mov r0,r5;mov r1,r4;add r3,sp,#4;{n(0x1042DFE0)}
        ldr r1,[sp,#4];cbz r0,over;movs r0,#1;cmp r1,#{len(HQ_LABELS)};blo done;
    over:movs r0,#0;{call('hq_set')}movs r0,#0;
    done:add sp,#12;pop {{r4,r5,pc}};'''


def _frame_rows(f, codes, hq=None, *, guard_evr=False):
    """OK handlers of the Open gate rows and the wrapped stock rows (r0-r3 kept for the stock tail)."""
    call = lambda name: n(f[name])
    # Every other row ends an HQ choice.
    leave = f"{c('r0',hq['flag'])}ldr r0,[r0];cbz r0,plain;movs r0,#0;{call('hq_set')}plain:" if hq else ''
    # Do this before leaving HQ or changing the readout. One readback,
    # no retries. If the body refuses Off, leave the old size intact.
    check = ''
    if guard_evr:
        read = f"movw r0,#{EVR};{n(0x10465984)}"
        check = f"""{call('bitrate_get')}cbz r0,refuse;{read}cbz r0,ready;
            {n(EVR_OFF_FN)}{read}cbz r0,ready;
            refuse:pop {{r0-r4,lr}};movs r0,#0;bx lr;ready:"""
    for i, row in enumerate(OG_SOURCE_ROWS):
        if hq:
            codes[f'hq_row{i}'] = f"""push {{r0-r4,lr}};movs r0,#1;{call('hq_set')}
                pop {{r0-r4,lr}};{c('r12',FRAME_HANDLERS[row])}bx r12;"""
        codes[f'og_row{i}'] = f"""push {{r0-r4,lr}};{check}{leave}{call('bitrate_get')}cbz r0,skip;
            movs r1,#{FULL_PRESET};{call('window_set')}
        skip:pop {{r0-r4,lr}};{c('r12',FRAME_HANDLERS[row])}bx r12;"""
    for row, handler in enumerate(FRAME_HANDLERS):
        codes[f'fs_wrap{row}'] = f"""push {{r0-r4,lr}};{leave}{call('bitrate_get')}cbz r0,skip;
            {c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];cbz r1,skip;movs r1,#0;{call('window_set')}
        skip:pop {{r0-r4,lr}};{c('r12',handler)}bx r12;"""


FRAME_ICONS = (0xB09, 0xB07, 0xB05)     # stock 4K 30/25/24p list icons: 72x36 8-bit grey masks
# Each rate has a large mask/colour pair and a compact family of four
# (star/plain and their outlined variants). Keep each native canvas and rate.
MOVIE_ICONS = FRAME_ICONS + tuple(i + 1 for i in FRAME_ICONS) + tuple(range(0xCEF, 0xCFB))

# Live-view widget 0x18. The stock selector indexes a table of two u16s
# after its switch on the display snapshot's movie-format byte.
HUD_SELECTOR = 0x10327F06
HUD_FORMAT = 0xC2016A68 + 0x1E2
HUD_PAIR_SITE = 0x10327F74
HUD_PAIR_BYTES = bytes.fromhex('a249 01eb8002 31f82030')
HUD_PAIRS = 0x1073F3DA
HUD_4K_IDS = (0xCF7, 0xCF8, 0xCF3, 0xCF4, 0xCEF, 0xCF0)
MOVIE_MENU_TABLES = (0x10751710, 0x107517E0)
MOVIE_MENU_SITE = 0x10489152
MOVIE_MENU_BYTES = bytes.fromhex('01ebc000 a9b2 8088 86b2')
IMENU_MOVIE_SYNC = 0x1042D1A4
IMENU_OK_ROUTE = 0x103DF726
IMENU_SAVED = 0xC201A2A0
# Movie i menu, item 0x40 (frame size/frame rate). Its dial strip is built by
# the movie strip table entry for movie item 1; the item descriptor's +0x14
# handler steps the properties for dial events 0x45 (back) and 0x46 (next).
# Both tables are in EG above the writable DRAM copy: hook the functions.
IMENU_STRIP_TABLE = 0x112FE5E0
IMENU_STRIP_FRAME = 0x103E329A
IMENU_DESCRIPTOR = 0x112FC4A4
IMENU_STEP = 0x1042EF24
STRIP_FRAME_PROLOGUE = bytes.fromhex('2de9ff5f40f602468346')   # push.w {r0-r12,lr}; movw r6,#0xc02; mov fp,r0
STEP_PROLOGUE = bytes.fromhex('2de9f04f40f602480c46')          # push.w {r4-r11,lr}; movw r8,#0xc02; mov r4,r1
STRIP_IDS = 0xC1871C2C          # 13 u16 bottom-row image IDs; rows 5..9 per image quality
STRIP_QUALITY_IDS = 0xC1871C46  # (row, quality) -> image ID for rows 5..9
STRIP_ENABLED = 0xC1871C84      # 13 words, one per bottom item
STRIP_TITLES = 0xC1871CB8       # 13 title text IDs
STRIP_TOP = 0xC2019A5C          # 20-byte top-row record per bottom item
STRIP_OBJ = 0xC201A288
CELL_IMAGES = 0xC1864E04        # i-menu cell (value, 0, image, 0, 0); values 0..2 are the 4K rates
CELL_4K = (0xCF7, 0xCF3, 0xCEF)
STRIP_ITEMS = FRAME_ROWS + len(OG_LABELS)
FORMAT_KEYS = 0x1074B104        # 0xC02, 0xC03, 0xC04
IMENU_IDS = HUD_ICON_STATS + 12                  # u16[16] bottom-row IDs
IMENU_ENABLED = IMENU_IDS + 2 * STRIP_ITEMS      # u32[16]
IMENU_TITLES = IMENU_ENABLED + 4 * STRIP_ITEMS   # u32[16]
IMENU_KIND = IMENU_TITLES + 4 * STRIP_ITEMS      # stock title widget kind
IMENU_STATS = IMENU_KIND + 4                     # Open gate steps, last (from << 8 | to), strip builds
IMENU_PENDING = IMENU_STATS + 12                 # one-based selection, zero outside a staged transition
IMENU_COMMITS = IMENU_PENDING + 4
# Old selector sequence, old preset + 1 while waiting, held lookups, new sequence.
IMENU_PREVIEW = IMENU_COMMITS + 4
STATE_BYTES = IMENU_PREVIEW + 16


def og_compact(first):
    """OG image IDs of the compact 30p/25p/24p family (strip items and i-menu cell)."""
    return [first + MOVIE_ICONS.index(i) for i in CELL_4K]


def _install_imenu(plan, f, og_ids, og_strings, *, experimental_switch=False, hq=False):
    """Keep the stock 13 choices and lock the size cell while Open Gate is active.

    The experimental 16-item strip is retained for offline investigation.
    It froze on hardware in both directions, even with delayed commit.
    Production of card kits uses the default read-only behavior.
    """
    from ...assembly import jump
    from ..menu.text import OUTLINE_STYLE
    im = plan.image
    if im.words(IMENU_STRIP_TABLE + 4, 1)[0] != IMENU_STRIP_FRAME | 1:
        raise ValueError('Unexpected movie i-menu strip table')
    if im.words(IMENU_DESCRIPTOR + 0x14, 1)[0] != IMENU_STEP | 1:
        raise ValueError('Unexpected movie i-menu frame size handler')
    if im.read(FORMAT_KEYS, 12) != struct.pack('<3I', 0xC02, 0xC03, 0xC04):
        raise ValueError('Unexpected movie format keys')
    if any(tuple(im.words(CELL_IMAGES + 20 * i, 3)) != (i, 0, ident) for i, ident in enumerate(CELL_4K)):
        raise ValueError('Unexpected movie i-menu cell images')
    if tuple(struct.unpack('<3H', im.read(STRIP_IDS, 6))) != CELL_4K:
        raise ValueError('Unexpected movie i-menu strip images')
    if im.read(IMENU_STRIP_FRAME, 10) != STRIP_FRAME_PROLOGUE or im.read(IMENU_STEP, 10) != STEP_PROLOGUE:
        raise ValueError('Unexpected movie i-menu frame size prologues')
    get, state = n(0x10465984), n(f['bitrate_get'])
    full = f"{c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};"
    def put(size, source):
        address = plan.alloc(bytes(size))
        plan.put(address, assemble(source, address, size))
        return address
    if hq and experimental_switch:
        raise ValueError('The experimental i-menu strip has no 1080p HQ items')
    # Also locked while a 1080p HQ row is the size: go to NO unless one of the two is.
    size = 128 if hq else 96
    locked = lambda no: f"beq locked;{n(f['hq_on'])}cmp r0,#0;beq {no};locked:" if hq else f'bne {no};'
    if not experimental_switch:
        # The live strip can hang the camera when crossing the OG boundary.
        # Keep both native lists and their exit handlers intact. While Full
        # is active, block item 0x40 before OK or a dial can open a list.
        # Nikon's binary VR cell writes the property
        # directly. Block it in Full only. HQ retains the stock VR choices.
        vr_lock = 'og_active' in f
        vr_ok = f"cmp r4,#0x41;bne size;{n(f['og_active'])}cbz r0,movie;b deny;size:" if vr_lock else ''
        vr_dial = f"cmp r5,#0x41;bne size;{n(f['og_active'])}cbz r0,stock;b done;size:" if vr_lock else ''
        route = put(size + 32, f'''cmp r0,#1;bne photo;{vr_ok}cmp r4,#0x40;bne movie;
            {state}cbz r0,movie;{full}{locked('movie')}
        deny:movs r0,#0;pop.w {{r1-r9,pc}};
        movie:movs r0,#1;mov r3,sp;mov r2,r9;{c('r12',0x103DF7B3)}bx r12;
        photo:mov r3,sp;mov r2,r9;{c('r0',0x112FE094)}{c('r12',0x103DF731)}bx r12;''')
        plan.edit(IMENU_OK_ROUTE, jump(IMENU_OK_ROUTE, route, 10),
                  'Open gate: keep the i-menu size cell read-only in Full',
                  bytes.fromhex('01286b464a4641d0ed48'))
        # Dispatch after the native item lookup. r4 is still the default
        # deny result. Keep the original availability checks for other items.
        dial = put(size + 32, f'''mov r5,r0;{vr_dial}cmp r5,#0x40;bne stock;
            {state}cbz r0,stock;{full}{locked('stock') + 'b done;' if hq else 'beq done;'}
        stock:mov r0,r5;cmp r0,#0x3e;beq done;bgt upper;
            {c('r12',0x1042E0A1)}bx r12;
        upper:{c('r12',0x1042E0C3)}bx r12;
        done:{c('r12',0x1042E18D)}bx r12;''')
        plan.edit(0x1042E098, jump(0x1042E098, dial),
                  'Open gate: block dial entry to the movie size strip in Full',
                  bytes.fromhex('3e28054676d010dc'))
        # A directly dispatched step must not change an active OG rate.
        step = put(size, f'''push {{r0-r4,lr}};{state}cbz r0,stock;{full}{locked('stock')}
            pop {{r0-r4,lr}};movs r0,#0;bx lr;
        stock:pop {{r0-r4,lr}};push.w {{r4-r11,lr}};movw r8,#0xc02;mov r4,r1;
            {c('r12',IMENU_STEP+11)}bx r12;''')
        plan.edit(IMENU_STEP, jump(IMENU_STEP, step, len(STEP_PROLOGUE)),
                  'Open gate: ignore direct i-menu size steps in Full', STEP_PROLOGUE)
        return dict(items=FRAME_ROWS, og_read_only=True, ok_route=hex(route | 1),
                    dial=hex(dial | 1), step=hex(step | 1), stats_offset=IMENU_STATS)
    # The normal OK destination is a separate stock-only page. After the
    # cell availability check, reuse the movie dial strip for this item only.
    # Action zero opens it without advancing. Preserve the stock fallback
    # for the photo grid, other movie items and an uninitialised extension.
    if im.words(0x112FE518, 1) != (1,) or im.words(0x103DFAE4, 1) != (0x112FE094,):
        raise ValueError('Unexpected i-menu movie key or photo table')
    route = put(128, f'''cmp r0,#1;bne photo;cmp r4,#0x40;bne movie;
        cmp r9,#1;bne movie;{state}cbz r0,movie;
        {c('r1',0xC1829070)}movs r0,#0;str r0,[r1,#0x3c];
        movs r0,#2;{n(0x103DD60A)}movs r0,#0;pop.w {{r1-r9,pc}};
    movie:movs r0,#1;mov r3,sp;mov r2,r9;{c('r12',0x103DF7B3)}bx r12;
    photo:mov r3,sp;mov r2,r9;{c('r0',0x112FE094)}{c('r12',0x103DF731)}bx r12;''')
    plan.edit(IMENU_OK_ROUTE, jump(IMENU_OK_ROUTE, route, 10),
              'Open gate: open the extended movie size strip on i-menu OK',
              bytes.fromhex('01286b464a4641d0ed48'))
    clear = put(96, f'''push {{r4,lr}};{state}cbz r0,done;{full}bne done;
        movs r1,#0;{n(f['window_set'])}
    done:pop {{r4,pc}};''')
    # Apply at the native strip exit, before the stock final format lookup.
    # Reuse the same preset + three-property batch as the shooting menu.
    # List cancel (1042D570) and grid redraw must never commit a stale row.
    handlers = plan.alloc(struct.pack('<16I', *(f['fs_wrap%d' % i] | 1 for i in range(FRAME_ROWS)),
                                     *(f['og_row%d' % i] | 1 for i in range(len(OG_LABELS)))))
    # Only on a boundary crossing, run the strip teardown before applying
    # the row. Resume at the first grid context selection, with r0 restored
    # to zero. The original caller saves r4-r6 and uses r5 as the UI base.
    if im.read(0x103DFE5C, 28) != bytes.fromhex('4df0a2f9002052f078f9e1f003fafff74eff0120fff7dcf800202c70'):
        raise ValueError('Unexpected movie strip teardown')
    redraw = put(16, f'''movs r0,#0;{c('r12',0x103DFE79)}bx r12;''')
    sync = put(384, f'''push {{r3-r5,lr}};mov r5,lr;{state}cmp r0,#0;beq resume;
        {c('r4',IMENU_PENDING)}add r4,r0;ldr r1,[r4];movs r2,#0;str r2,[r4];
        {c('r2',0x1042D409)}cmp r5,r2;bne strip;{n(clear)}b resume;
    strip:{c('r2',0x103DFE61)}cmp r5,r2;bne resume;
        subs r1,#1;cmp r1,#{STRIP_ITEMS};bhs resume;
        {c('r2',WINDOW_PRESET)}ldr r2,[r0,r2];
        cmp r1,#{FRAME_ROWS};blo stock_target;
        cmp r2,#{FULL_PRESET};beq apply;b hold;
    stock_target:cmp r2,#{FULL_PRESET};bne apply;
    hold:
        push {{r0-r3}};movs r0,#0;{n(0x10432156)}{n(0x104C1270)}{n(0x103DFD0A)}
        movs r0,#1;{n(0x103DF02C)}
        {c('r3',0xC1829070)}movs r0,#0;strb r0,[r3];pop {{r0-r3}};
        {c('r3',redraw | 1)}str r3,[sp,#12];
        {c('r3',cs.ct.LOG_INDEX)}ldr r3,[r0,r3];
        ldr r5,[r4,#12];cbz r5,arm;ldr r5,[r4,#8];cmp r5,r3;beq apply;
    arm:movs r5,#0;str r5,[r4,#16];str r5,[r4,#20];
        str r3,[r4,#8];adds r2,#1;dmb ish;str r2,[r4,#12];dmb ish;
    apply:
        {c('r2',handlers)}ldr.w r2,[r2,r1,lsl #2];blx r2;
        ldr r1,[r4,#4];adds r1,#1;str r1,[r4,#4];
    resume:movs r4,#0;mov r0,sp;str r4,[sp];{c('r12',IMENU_MOVIE_SYNC+9)}bx r12;''')
    plan.edit(IMENU_MOVIE_SYNC, jump(IMENU_MOVIE_SYNC, sync),
              'Open gate: apply the staged i-menu format at strip exit', bytes.fromhex('38b5002468460094'))
    # og_virtual(state) -> 0..15, or 0xff for an unknown triple.
    virtual = put(192, f'''push {{r4-r6,lr}};sub sp,#8;mov r6,r0;
        {c('r1',IMENU_PENDING)}ldr r0,[r6,r1];subs r0,#1;cmp r0,#{STRIP_ITEMS};blo out;
        movw r0,#0xc02;{get}mov r4,r0;movw r0,#0xc03;{get}mov r5,r0;movw r0,#0xc04;{get}mov r2,r0;
        movs r3,#0;str r3,[sp];mov r0,r4;mov r1,r5;mov r3,sp;{n(0x1042DFE0)}cbz r0,bad;
        ldr r4,[sp];cmp r4,#{len(OG_LABELS)};bhs keep;mov r0,r6;{full}bne keep;adds r4,#{FRAME_ROWS};
    keep:mov r0,r4;b out;
    bad:movs r0,#0xff;
    out:add sp,#8;pop {{r4-r6,pc}};''')
    # A staged step does not write movie properties. Sending the native
    # provisional notification here would set C290EB68 and defer the
    # worker at 10287B9C while the row handler changes the drive geometry.
    # Let the normal exit finish any earlier, genuinely native step.
    stage = put(32, f'''{c('r2',IMENU_PENDING)}adds r1,#1;str r1,[r0,r2];bx lr;''')
    # The stock handler and strip setup, past their hooked prologues.
    stock_step = put(32, f'''push.w {{r4-r11,lr}};movw r8,#0xc02;mov r4,r1;{c('r12',IMENU_STEP + 11)}bx r12;''')
    stock_setup = put(32, f'''push.w {{r0-r12,lr}};movw r6,#0xc02;mov r11,r0;{c('r12',IMENU_STRIP_FRAME + 11)}bx r12;''')
    step = put(512, f'''push {{r4-r11,lr}};sub sp,#12;
        mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;ldr.w r8,[sp,#48];
        cmp r5,#0x45;beq ours;cmp r5,#0x46;bne stock;
    ours:{state}movs r9,r0;beq stock;{n(virtual)}mov r10,r0;cmp r0,#0xff;beq stock;
        movs r0,#0x48;movs r1,#0;{n(0x104BACBC)}cmp r0,#0;beq allowed;movs r0,#0;b ret;
    allowed:cmp r5,#0x46;bne back;
        add r11,r10,#1;cmp r11,#{STRIP_ITEMS};bne apply;mov.w r11,#0;b apply;
    back:subs r11,r10,#1;bpl apply;mov.w r11,#{STRIP_ITEMS - 1};
    apply:cmp r11,#{FRAME_ROWS};bhs stage;cmp r10,#{FRAME_ROWS};bhs stage;
        {c('r1',IMENU_PENDING)}ldr r0,[r9,r1];cbz r0,step_stock;
    stage:mov r0,r9;mov r1,r11;{n(stage)}b moved;
    step_stock:mov r0,r4;mov r1,r5;mov r2,r6;mov r3,r7;add.w r12,sp,#8;str.w r12,[sp];
        {n(stock_step)}cmp r0,#0;beq ret;
    moved:mov r0,r9;{n(virtual)}cmp r5,#0x46;bne steps_back;sub r1,r0,r10;b steps;
    steps_back:sub r1,r10,r0;
    steps:ands r1,r1,#15;bne count;movs r1,#{STRIP_ITEMS};
    count:cmp r0,#0xff;bne store;movs r1,#1;
    store:str r1,[r8];{c('r2',IMENU_STATS)}add r2,r9;ldr r3,[r2];adds r3,#1;str r3,[r2];
        lsl.w r1,r10,#8;orr.w r1,r1,r0;str r1,[r2,#4];movs r0,#1;b ret;
    stock:mov r0,r4;mov r1,r5;mov r2,r6;mov r3,r7;str.w r8,[sp];{n(stock_step)}
    ret:add sp,#12;pop {{r4-r11,pc}};''')
    if STRIP_ITEMS != 16:
        raise ValueError('The step count wraps modulo 16')
    plan.edit(IMENU_STEP, jump(IMENU_STEP, step, len(STEP_PROLOGUE)), 'Open gate: i-menu frame size dial steps',
              STEP_PROLOGUE)
    # Strip title: the stock setter (0x103E0142) for both displays, binding the
    # widget to the Open gate text slot instead of a text ID. The widget's own
    # kind is kept for the stock titles.
    strings = plan.alloc(struct.pack(f'<{len(og_strings)}I', *og_strings))
    def bind(control, tag):
        return f'''ldr r0,[r6,#{control}];{n(0x10454210)}cmp r0,#0;beq skip{tag};mov r4,r0;
            ldr r0,[r4,#12];cmp r0,#2;beq set{tag};cmp r0,#3;beq set{tag};{c('r1',IMENU_KIND)}str r0,[r8,r1];
        set{tag}:movs r0,#0;str r0,[r4,#0x3c];movs r0,#1;str r0,[r4,#0x28];str r0,[r4,#0x44];
            movw r0,#{0x2ED if control == 0x14 else 0x2F4};str r0,[r4,#0x40];mov r0,r4;mov r1,r7;{n(f['text_bind'])}'''
    title = put(576, f'''push {{r4-r8,lr}};mov r7,r0;{state}movs r8,r0;beq done;
        {c('r0',strings)}ldr.w r0,[r0,r7,lsl #2];movw r1,#{OG_SLOT};add r7,r1;mov r1,r7;
        movs r2,#{OUTLINE_STYLE};{n(f['text'])}
        movs r0,#0;{n(0x103DF02C)}{c('r6',0xC1829070)}
        movs r0,#0;{n(0x104C1950)}{n(0x104C1944)}movs r5,r0;beq done;mov r1,r0;
        {bind(0x14, 0)}
        {n(0x1045C3EE)}cmp r0,#1;beq paint0;{n(0x103DEDDA)}cmp r0,#0;beq skip0;
    paint0:mov r0,r5;{c('r1',0x10453AFD)}{n(0x10454218)}
    skip0:movs r0,#2;{n(0x104C1950)}{n(0x104C1944)}movs r5,r0;beq done;mov r1,r0;
        {bind(0x18, 1)}
        {n(0x1045C3EE)}cmp r0,#4;bne skip1;mov r0,r5;{c('r1',0x10453AFD)}{n(0x10454218)}
    skip1:{n(0x1045C3EE)}cmp r0,#1;bne done;movs r0,#0;{n(0x104C1950)}
    done:pop {{r4-r8,pc}};''')
    # Before a stock title: give a widget bound to a text slot its kind back.
    reset = put(320, f'''push {{r4-r8,lr}};{state}movs r5,r0;beq done;{c('r1',IMENU_KIND)}ldr r6,[r5,r1];
        cmp r6,#0;beq done;{c('r8',0xC1829070)}movs r4,#0;
    loop:lsls r0,r4,#1;{n(0x104C1950)}{n(0x104C1944)}cmp r0,#0;beq next;mov r1,r0;
        ldr r0,[r8,#0x14];cmp r4,#0;beq find;ldr r0,[r8,#0x18];
    find:{n(0x10454210)}cmp r0,#0;beq next;mov r7,r0;ldr r1,[r7,#12];cmp r1,#2;beq kind;cmp r1,#3;bne next;
    kind:movs r1,#0;movs r2,#0;{n(0x104546C2)}mov r0,r7;movs r1,#0;mov r2,r6;{n(0x104546C2)}
    next:adds r4,#1;cmp r4,#2;blo loop;
        {n(0x1045C3EE)}cmp r0,#1;bne done;movs r0,#0;{n(0x104C1950)}
    done:pop {{r4-r8,pc}};''')
    cb0 = put(96, f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;cmp r4,#{FRAME_ROWS};blo stock;
        sub r0,r4,#{FRAME_ROWS};{n(title)}pop {{r4-r6,pc}};
    stock:{n(reset)}mov r0,r4;mov r1,r5;pop {{r4-r6,lr}};{c('r12',0x103E328D)}bx r12;''')
    # The stock dim test treats every bottom item below 13 alike.
    cb3 = put(32, f'''movs r0,#0;{c('r12',0x103E3239)}bx r12;''')
    # The stock setup (0x103E329A) with 16 bottom items, their IDs, enabled
    # words, top-row records and titles in the page state; the cursor starts on
    # the Open gate item when Full is set for a 4K rate.
    setup = put(1024, f'''push {{r4-r11,lr}};sub sp,#20;mov r11,r0;{state}movs r10,r0;bne ours;
        mov r0,r11;add sp,#20;pop {{r4-r11,lr}};{c('r12',stock_setup | 1)}bx r12;
    ours:{c('r1',IMENU_PENDING)}movs r0,#0;str r0,[r10,r1];
        movw r0,#0xc02;{get}mov r8,r0;movw r0,#0xc03;{get}mov r5,r0;
        movw r0,#0xc04;{get}mov r4,r0;movw r0,#0xc05;{get}mov r9,r0;
        {c('r2',0xC18290F0)}movs r3,#4;str r3,[r2,#0x10];
        {c('r0',IMENU_SAVED)}movw r2,#0xc02;str r2,[r0];str r8,[r0,#4];movw r2,#0xc03;str r2,[r0,#8];
        str r5,[r0,#12];movw r2,#0xc04;str r2,[r0,#16];str r4,[r0,#20];movw r2,#0xc05;str r2,[r0,#24];
        str r9,[r0,#28];movs r3,#0;str r3,[sp,#12];mov r0,r8;mov r1,r5;mov r2,r4;add r3,sp,#12;{n(0x1042DFE0)}
        ldr r0,[sp,#12];cmp r0,#{len(OG_LABELS)};bhs cursor;mov r0,r10;{full}bne cursor;
        ldr r0,[sp,#12];adds r0,#{FRAME_ROWS};str r0,[sp,#12];
    cursor:mov r0,r9;{n(0x1042EB82)}mov r5,r0;movs r0,#3;{n(0x103DFEAC)}
        {c('r0',cb0 | 1)}{c('r1',0x103E324B)}{c('r2',0x103E043F)}{c('r3',cb3 | 1)}movs r6,#0;str r6,[sp];{n(0x103E4886)}
        {c('r3',STRIP_QUALITY_IDS)}{c('r2',STRIP_IDS)}movs r1,#5;
    quality:add.w r6,r3,r1,lsl #2;ldrh.w r6,[r6,r9,lsl #1];strh.w r6,[r2,r1,lsl #1];adds r1,#1;cmp r1,#9;bls quality;
        {c('r3',IMENU_IDS)}add r3,r10;movs r1,#0;
    ids:ldrh.w r6,[r2,r1,lsl #1];strh.w r6,[r3,r1,lsl #1];adds r1,#1;cmp r1,#{FRAME_ROWS};blo ids;
        {c('r2',og_ids)}ldrh r6,[r2];strh r6,[r3,#{2 * FRAME_ROWS}];ldrh r6,[r2,#2];strh r6,[r3,#{2 * FRAME_ROWS + 2}];
        ldrh r6,[r2,#4];strh r6,[r3,#{2 * FRAME_ROWS + 4}];
        {c('r2',STRIP_ENABLED)}{c('r7',IMENU_ENABLED)}add r7,r10;movs r1,#0;
    enabled:ldr.w r6,[r2,r1,lsl #2];str.w r6,[r7,r1,lsl #2];adds r1,#1;cmp r1,#{FRAME_ROWS};blo enabled;
        movs r6,#1;str r6,[r7,#{4 * FRAME_ROWS}];str r6,[r7,#{4 * FRAME_ROWS + 4}];str r6,[r7,#{4 * FRAME_ROWS + 8}];
        str r7,[sp];ldr r1,[sp,#12];str r1,[sp,#4];movs r1,#1;str r1,[sp,#8];
        mov r2,r3;movs r0,#{STRIP_ITEMS};{c('r3',STRIP_TOP)}{n(0x103DFF66)}
        mov r0,r5;{n(0x103E4A64)}
        {c('r0',STRIP_TOP)}add.w r1,r0,#{20 * FRAME_ROWS};ldm r0,{{r2,r3,r4,r6,r7}};
        stm r1!,{{r2,r3,r4,r6,r7}};stm r1!,{{r2,r3,r4,r6,r7}};stm r1!,{{r2,r3,r4,r6,r7}};
        {c('r0',STRIP_OBJ)}{n(0x104C1002)}
        {c('r2',STRIP_TITLES)}{c('r3',IMENU_TITLES)}add r3,r10;movs r1,#0;
    titles:ldr.w r6,[r2,r1,lsl #2];str.w r6,[r3,r1,lsl #2];adds r1,#1;cmp r1,#{FRAME_ROWS};blo titles;
        ldr r6,[r2];str r6,[r3,#{4 * FRAME_ROWS}];ldr r6,[r2,#4];str r6,[r3,#{4 * FRAME_ROWS + 4}];
        ldr r6,[r2,#8];str r6,[r3,#{4 * FRAME_ROWS + 8}];
        mov r0,r3;{n(0x103E00DC)}
        ldr r0,[sp,#12];subs r0,#{FRAME_ROWS};bmi shown;{n(title)}
    shown:mov r0,r11;{n(0x103DFF9E)}
        {c('r1',IMENU_STATS + 8)}add r1,r10;ldr r0,[r1];adds r0,#1;str r0,[r1];
        add sp,#20;pop {{r4-r11,pc}};''')
    plan.edit(IMENU_STRIP_FRAME, jump(IMENU_STRIP_FRAME, setup, len(STRIP_FRAME_PROLOGUE)),
              'Open gate: i-menu frame size strip items', STRIP_FRAME_PROLOGUE)
    return dict(ok_route=hex(route | 1), setup=hex(setup | 1), step=hex(step | 1), cb0=hex(cb0 | 1), title=hex(title | 1),
                virtual=hex(virtual | 1), stage=hex(stage | 1), sync=hex(sync | 1),
                pending_offset=IMENU_PENDING, preview_offset=IMENU_PREVIEW, staged_notify=False,
                commit_after_teardown=True,
                ids_offset=IMENU_IDS, stats_offset=IMENU_STATS, items=STRIP_ITEMS)


def _install_movie_menu_icon(plan, get_state, first, hq=None):
    """Select the summary icon before the shooting menu updates its widget."""
    from ...assembly import jump
    for table in MOVIE_MENU_TABLES:
        if any(tuple(plan.image.words(table + 8 * i, 2)) != (i, icon)
               for i, icon in enumerate(FRAME_ICONS)):
            raise ValueError('Unexpected movie shooting menu icon table')
    size = 160 if hq else 96
    hook = plan.alloc(bytes(size))
    choice = f'''beq og;{c('r1',hq['flag'])}ldr r1,[r1];cmp r1,#0;beq finish;movw r6,#{hq['first']};add r6,r4;b finish;
        og:''' if hq else 'bne finish;'
    # Both menu branches supply a row in r0 and a table in r1. Keep the
    # stock icon for all other rows, independent of the playback tag.
    plan.put(hook, assemble(f'''
        push {{r4,lr}};mov r4,r0;add.w r0,r1,r0,lsl #3;ldrh r6,[r0,#4];
        cmp r4,#3;bhs finish;{n(get_state)}cbz r0,finish;
        {c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};{choice}
        movw r6,#{first};add r6,r4;
    finish:
        pop {{r4,lr}};mov r0,r6;uxth r1,r5;movs r2,#0;
        {c('r12',MOVIE_MENU_SITE + len(MOVIE_MENU_BYTES) + 1)}bx r12;
    ''', hook, size))
    plan.edit(MOVIE_MENU_SITE, jump(MOVIE_MENU_SITE, hook, len(MOVIE_MENU_BYTES)),
              'Open gate: select movie shooting menu summary icon', MOVIE_MENU_BYTES)
    return dict(site=hex(MOVIE_MENU_SITE), first=hex(first))


def _install_hud_icons(plan, get_state, first, hq=None):
    """Bind distinct IDs before the widget compares its old and new image."""
    from ...assembly import jump
    im = plan.image
    if (im.words(0x10328200, 1)[0] != HUD_PAIRS or
            im.read(HUD_PAIRS, 12) != struct.pack('<6H', *HUD_4K_IDS)):
        raise ValueError('Unexpected Z30 live-view movie icon pairs')
    ids = [first + MOVIE_ICONS.index(i) for i in HUD_4K_IDS]
    pairs = plan.alloc(struct.pack('<6H', *ids))
    size, choice = 144, 'bne select_pair;'
    if hq:
        hq_pairs = plan.alloc(struct.pack('<6H', *(hq['first'] + MOVIE_ICONS.index(i) for i in HUD_4K_IDS)))
        size, choice = 192, f'''beq og;{c('r1',hq['flag'])}ldr r1,[r1];cmp r1,#0;beq select_pair;
            {c('r6',hq_pairs)}b select_pair;og:'''
    hook = plan.alloc(bytes(size))
    # r0 is the stock row. Resume before ldrh r0,[r2,#2] so both layers
    # come from the same row, including on the stock single-layer path.
    plan.put(hook, assemble(f'''
        push {{r4-r6,lr}};mov r4,r0;{c('r6',HUD_PAIRS)}
        {n(get_state)}movs r5,r0;beq select_pair;
        {c('r1',HUD_ICON_STATS)}add r5,r1;
        ldr r2,[r5];adds r2,#1;str r2,[r5];
        cmp r4,#3;bhs select_pair;
        {c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};{choice}
        {c('r6',pairs)}ldr r2,[r5,#4];adds r2,#1;str r2,[r5,#4];
    select_pair:
        mov r0,r4;mov r1,r6;add.w r2,r1,r0,lsl #2;ldrh r3,[r2];
        cbz r5,finish;ldrh r6,[r2,#2];strh r3,[r5,#8];strh r6,[r5,#10];
    finish:
        pop {{r4-r6,lr}};{c('r12',HUD_PAIR_SITE + len(HUD_PAIR_BYTES) + 1)}bx r12;
    ''', hook, size))
    plan.edit(HUD_PAIR_SITE, jump(HUD_PAIR_SITE, hook, len(HUD_PAIR_BYTES)),
              'Open gate: select live-view movie fill and outline IDs', HUD_PAIR_BYTES)
    return dict(site=hex(HUD_PAIR_SITE), ids=list(map(hex, ids)), stats_offset=HUD_ICON_STATS)


def _icon_pixels(data, indexed=False):
    """Decode stock grey masks or two-colour, one-bit indexed icons."""
    import zlib
    width, height, depth, kind, _, _, interlace = struct.unpack('>2I5B', data[16:29])
    if (depth, kind, interlace) != ((1, 3, 0) if indexed else (8, 0, 0)):
        raise ValueError('Unexpected movie icon format')
    raw, at = b'', 8
    while at < len(data):
        size, tag = struct.unpack('>I4s', data[at:at + 8])
        if tag == b'IDAT':
            raw += data[at + 8:at + 8 + size]
        at += size + 12
    raw = zlib.decompress(raw)
    stride = (width + 7) // 8 if indexed else width
    rows, prior = [], bytearray(stride)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - 1] if x else 0
            b, c = prior[x], prior[x - 1] if x else 0
            if kind == 1: line[x] = (line[x] + a) & 255
            elif kind == 2: line[x] = (line[x] + b) & 255
            elif kind == 3: line[x] = (line[x] + (a + b) // 2) & 255
            elif kind == 4:
                p0 = a + b - c; pa, pb, pc = abs(p0 - a), abs(p0 - b), abs(p0 - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
            elif kind:
                raise ValueError('Unknown PNG filter')
        rows.append(bytearray(255 * ((line[x // 8] >> (7 - x % 8)) & 1) for x in range(width))
                    if indexed else line)
        prior = line
    return width, height, rows


def _grey_png(data):
    return _icon_pixels(data)


def _png(width, height, rows, indexed_source=None):
    import zlib
    chunk = lambda tag, body: (struct.pack('>I', len(body)) + tag + body
                               + struct.pack('>I', zlib.crc32(tag + body) & 0xFFFFFFFF))
    if indexed_source is not None:
        # Retain the original PLTE and transparent index, including focus colours.
        head = indexed_source[:indexed_source.index(b'IDAT') - 4]
        rows = [bytes(sum((v >= 128) << (7 - j) for j, v in enumerate(row[x:x + 8]))
                      for x in range(0, width, 8)) for row in rows]
    else:
        head = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>2I5B', width, height, 8, 0, 0, 0, 0))
    return (head
            + chunk(b'IDAT', zlib.compress(b''.join(b'\0' + bytes(r) for r in rows), 9)) + chunk(b'IEND', b''))


def open_gate_icons(im):
    """The stock 4K 30/25/24p icons with "OG" in place of "2160" (its "0" as O, and a G made from it)."""
    from ..menu.images import IMAGE_TABLE
    out = []
    for icon in FRAME_ICONS:
        entry = im.read(IMAGE_TABLE + icon * 20, 20)
        size, pointer = struct.unpack_from('<I', entry, 4)[0], struct.unpack_from('<I', entry, 16)[0]
        width, height, rows = _grey_png(im.read(pointer, size))
        if (width, height, entry[:4]) != (72, 36, bytes.fromhex('00010000')):
            raise ValueError('Unexpected stock frame size icon')
        letter_o = [bytearray(rows[y][32:41]) for y in range(9, 27)]     # the "0" of 2160, 18 x 9
        letter_g = [bytearray(line) for line in letter_o]
        for y in (4, 5, 6):                       # open the right side below the top arc
            letter_g[y][5:] = bytes(4)
        for y in (7, 8):                          # the bar into the bowl
            letter_g[y][4:] = bytes([255] * 5)
        # A taller film frame than the stock 44 x 36 strip: 32 wide, thinner sprocket bands
        # (solid, holes, holes, solid) so the opening is 28 rows instead of 24.
        left, right = 6, 38
        for y in range(36):
            line = bytearray(44)
            band = y if y < 4 else 35 - y if y >= 32 else None
            if band is not None:
                for x in range(left, right):
                    line[x] = 255 if band in (0, 3) or (x - left) % 4 in (1, 2) else 0
            rows[y][0:44] = line
        x = left + (right - left - 22) // 2
        for glyph in (letter_o, letter_g):
            for y in range(9, 27):
                rows[y][x:x + len(glyph[0])] = glyph[y - 9]
            x += len(glyph[0]) + 4
        out.append(_png(width, height, rows))
    return out


def movie_icons(im):
    """Use the existing OG film frame in every size, preserving each rate badge."""
    from ..menu.images import IMAGE_TABLE, MASK, PALETTE
    large = open_gate_icons(im)
    yield from ((data, MASK) for data in large)
    mark = _grey_png(large[0])[2]
    for ident in MOVIE_ICONS[len(large):]:
        entry = im.read(IMAGE_TABLE + ident * 20, 20)
        kind = entry[:4]
        if kind not in (MASK, PALETTE):
            raise ValueError('Unknown video icon type')
        data = im.read(struct.unpack_from('<I', entry, 16)[0], struct.unpack_from('<I', entry, 4)[0])
        indexed = kind == PALETTE
        w, h, pixels = _icon_pixels(data, indexed)
        if (w, h) == (72, 36):
            for y in range(h):
                pixels[y][:44] = mark[y][:44]
        elif (w, h) in ((64, 32), (68, 36)):
            # The compact canvas has a 38x32 left part. Outlined icons
            # add a two-pixel border on all sides for bright backgrounds.
            pad = (h - 32) // 2
            glyph = [bytearray(38 + 2 * pad) for _ in range(h)]
            for y in range(32):
                for x in range(28):
                    glyph[y + pad][5 + x + pad] = mark[(y * 36 + 18) // 32][6 + (x * 32 + 16) // 28]
            _put_glyph(pixels, glyph, pad)
        else:
            raise ValueError('Unexpected 4K icon dimensions')
        yield _png(w, h, pixels, data if indexed else None), kind


def _put_glyph(pixels, glyph, outline):
    """The left part of a compact icon: plain, or as the edge around it."""
    for y, line in enumerate(glyph):
        if outline:
            for x, value in enumerate(line):
                edge = max(max(r[max(0, x - 2):x + 3]) for r in glyph[max(0, y - 2):y + 3])
                pixels[y][x] = edge - value
        else:
            pixels[y][:len(line)] = line


# The stock 1080 30/25/24p icons, in the order of MOVIE_ICONS.
HQ_STOCK_ICONS = (0x277, 0x275, 0x273, 0x278, 0x276, 0x274, *range(0xCC7, 0xCD3))
HQ_LETTERS = {7: ('##..##..####.', '##..##.##..##', '##..##.##..##', '######.##..##', '##..##.##..##', '##..##.##.##.',
                  '##..##..###.#'),
              6: ('##..##..####.', '##..##.##..##', '######.##..##', '##..##.##..##', '##..##.##.##.', '##..##..###.#')}


def hq_glyph(rows, width, letters):
    """The left WIDTH columns of a stock 1080 icon, with a small HQ in the upper left of its film frame."""
    glyph = [bytearray(line[:width]) for line in rows]
    band = max(y for y in range(8) if any(glyph[y]))        # the frame's last line above the number
    for y in range(max(band + 1, len(letters))):
        glyph[y][:len(letters[0]) + 2] = bytes(len(letters[0]) + 2)
    for y, line in enumerate(letters):
        glyph[y][:len(line)] = bytes(255 * (pixel == '#') for pixel in line)
    return glyph


def hq_icons(im):
    """The icons of the 1080p HQ rows, in the order of MOVIE_ICONS: the stock 1080 ones, marked HQ."""
    from ..menu.images import IMAGE_TABLE, MASK, PALETTE
    def stock(ident):
        entry = im.read(IMAGE_TABLE + ident * 20, 20)
        kind = entry[:4]
        if kind not in (MASK, PALETTE):
            raise ValueError('Unknown video icon type')
        data = im.read(struct.unpack_from('<I', entry, 16)[0], struct.unpack_from('<I', entry, 4)[0])
        return data, kind, _icon_pixels(data, kind == PALETTE)
    small = hq_glyph(stock(0xCCF)[2][2], 38, HQ_LETTERS[6])
    for ident in HQ_STOCK_ICONS:
        data, kind, (w, h, pixels) = stock(ident)
        if (w, h) == (72, 36):
            _put_glyph(pixels, hq_glyph(pixels, 44, HQ_LETTERS[7]), 0)
        elif (w, h) == (64, 32):
            _put_glyph(pixels, hq_glyph(pixels, 38, HQ_LETTERS[6]), 0)
        elif (w, h) == (68, 36):        # outlined: the edge around the plain one
            glyph = [bytearray(42) for _ in range(h)]
            for y, line in enumerate(small, 2):
                glyph[y][2:40] = line
            _put_glyph(pixels, glyph, 2)
        else:
            raise ValueError('Unexpected 1080 icon dimensions')
        yield _png(w, h, pixels, data if kind == PALETTE else None), kind


def install_frame_rows(plan, f, page, menu, ascii_entry_flags=0x1201, unicode_entry_flags=0x3001):
    """Append the Open gate rows to the stock frame size list (framework native-menu hook)."""
    from ..menu import text as ui_text
    from ..menu.framework import seed_record
    im = plan.image
    source = im.rom(im.words(FRAME_PAGE + 40, 1)[0])
    header = im.words(source, 7)
    if header[5] & 65535 != FRAME_ROWS:
        raise ValueError('Unexpected stock frame size list')
    stock = im.read(header[3], FRAME_ROWS * 28)
    def events(table, handler, replacement):
        words, seen = [], False
        for k in range(64):
            event, fn, predicate, destination = im.words(table + 16 * k, 4)
            if event in OK_EVENTS and fn == handler:
                fn, seen = replacement | 1, True
            words += (event, fn, predicate, destination)
            if event == 0x31E:
                break
        else:
            raise ValueError('Missing frame size event terminator')
        if not seen:
            raise ValueError('Unexpected frame size OK handler')
        return plan.alloc(struct.pack(f'<{len(words)}I', *words))
    tables = im.words(header[4], FRAME_ROWS)
    dispatch = [events(tables[row], FRAME_HANDLERS[row], f[f'fs_wrap{row}']) for row in range(FRAME_ROWS)]
    hq = page.get('hq')
    # The rows of ours: name, label slot, its stock 4K row.
    ours = [(f'og_row{i}', OG_SLOT + i, row) for i, row in enumerate(OG_SOURCE_ROWS)]
    ours += [(f'hq_row{i}', HQ_SLOT + i, row) for i, row in enumerate(OG_SOURCE_ROWS)] if hq else []
    if len(menu['ids']) != len(ours):
        raise ValueError('The frame size rows need one ID each')
    dispatch += [events(tables[row], FRAME_HANDLERS[row], f[name]) for name, _, row in ours]
    from ..menu.images import defer
    report = dict(icons=[], imenu=_install_imenu(plan, f, page['og_ids'], page['og_strings'], hq=bool(hq)))
    def added(flags):
        out = bytearray()
        for (_, slot, row), ident in zip(ours, menu['ids']):
            entry = bytearray(stock[row * 28:(row + 1) * 28])
            struct.pack_into('<I', entry, 0, slot)
            struct.pack_into('<I', entry, 16, flags)
            struct.pack_into('<I', entry, 24, ident)
            out += entry
        return bytes(out)
    unicode_table = plan.alloc(stock + added(unicode_entry_flags))
    ascii_table = plan.alloc(stock + added(ascii_entry_flags))
    def icons(first):
        # The image IDs are known only once the menu tab icon has registered.
        chosen = dict(flag=hq['flag'], first=first + len(MOVIE_ICONS) + len(FRAME_ICONS)) if hq else None
        report['live_view'] = _install_hud_icons(plan, f['bitrate_get'], first, chosen)
        report['shooting_menu'] = _install_movie_menu_icon(plan, f['bitrate_get'], first, chosen)
        if hq:
            plan.put(hq['ids'], struct.pack('<4H', *og_compact(chosen['first']), 0))
            report['hq_first'] = hex(chosen['first'])
            for i in range(len(HQ_LABELS)):
                for table in (unicode_table, ascii_table):
                    plan.put(table + (FRAME_ROWS + len(OG_LABELS) + i) * 28 + 20, struct.pack('<I', chosen['first'] + i))
        # Cell images while Full is set, also used by the experimental strip.
        plan.put(page['og_ids'], struct.pack('<4H', *og_compact(first), 0))
        report['imenu']['og_ids'] = [hex(i) for i in og_compact(first)]
        for i in range(len(OG_LABELS)):
            for table in (unicode_table, ascii_table):
                plan.put(table + (FRAME_ROWS + i) * 28 + 20, struct.pack('<I', first + i))
        report['icons'] += [hex(first + i) for i in range(len(OG_LABELS))]
        # The parent menu can draw before the frame page loses focus. Give
        # ordinary list choices their own IDs instead of testing active page.
        for i, row in enumerate(OG_SOURCE_ROWS):
            if struct.unpack_from('<I', stock, row * 28 + 20)[0] != FRAME_ICONS[i]:
                raise ValueError('Unexpected stock 4K list row')
            for table in (unicode_table, ascii_table):
                plan.put(table + row * 28 + 20, struct.pack('<I', first + len(MOVIE_ICONS) + i))
        # The HUD, shooting menu and i menu select OG IDs directly. Only an
        # active OG clip may reinterpret stock IDs.
        # Keep non-video requests out of the ring. Repeated AF redraws
        # exhausted the entire window44 log before USB was connected.
        lut = plan.alloc(struct.pack('<6H', *(first + MOVIE_ICONS.index(i) for i in range(0xb05, 0xb0b))))
        plan.put(f['image_remap'], assemble(f"""push {{r4-r6,lr}};mov r4,r0;
            subw r1,r4,#0xb05;cmp r1,#6;bhs compact;
            {c('r2',lut)}ldrh.w r5,[r2,r1,lsl #1];b matched;
        compact:subw r1,r4,#0xcef;cmp r1,#12;bhs done;
            movw r5,#{first + 6};add r5,r1;
        matched:
            {c('r1',MOVIE_OUTPUT)}ldrb r1,[r1];cbz r1,log;
            {n(f['movie_tag'])}cbz r0,log;ldr r1,[r0];cmp r1,#2;bne log;
            mov r4,r5;
        log:
            {n(f['bitrate_get'])}cbz r0,done;{c('r2',ICON_LOG_OFFSET)}add r2,r0;
            ldr r3,[r2];ubfx r1,r3,#0,#{ICON_LOG_ENTRIES.bit_length() - 1};add.w r1,r2,r1,lsl #1;
            strh r4,[r1,#4];adds r3,#1;str r3,[r2];
        done:mov r0,r4;pop {{r4-r6,pc}};""", f['image_remap'], SIZES['image_remap']))
        report['remap'] = dict(function=hex(f['image_remap'] | 1), log_offset=ICON_LOG_OFFSET, entries=ICON_LOG_ENTRIES,
                               mapping={hex(i): hex(first + j) for j, i in enumerate(MOVIE_ICONS)})
    plan.image_remap = f['image_remap']
    from ..menu.images import IMAGE_TABLE
    resources = list(movie_icons(im))
    for ident in FRAME_ICONS:
        entry = im.read(IMAGE_TABLE + ident * 20, 20)
        size, ptr = struct.unpack_from('<I8xI', entry, 4)
        resources.append((im.read(ptr, size), entry[:4]))
    if hq:
        resources += hq_icons(im)
    defer(plan, resources, icons)
    ui_text.configure_entry(plan, f, ascii_table, unicode_table, 'select_framesize')
    dispatch_table = plan.alloc(struct.pack(f'<{len(dispatch)}I', *dispatch))
    plan.edit(source + 12, struct.pack('<2I', ascii_table, dispatch_table), 'Frame size list: Open gate rows')
    plan.edit(source + 20, struct.pack('<I', (header[5] & 0xFFFF0000) | (FRAME_ROWS + len(ours))),
              'Frame size list: row count with Open gate')
    original = im.words(im.words(FRAME_PAGE + 16, 1)[0], 1)[0]
    if original != 0x104860A9:
        raise ValueError('Unexpected frame size list init')
    ids = plan.alloc(struct.pack(f'<{len(menu["ids"])}H', *menu['ids']) + bytes(2 * (len(menu['ids']) & 1)))
    call = lambda name: n(f[name])
    codes = page['codes']
    # Select the label kind and write the labels before the stock init builds the rows.
    codes['init_framesize'] = f"""push {{r4,r5,r6,lr}};mov r4,r0;{call('select_framesize')}{call('labels')}
        mov r0,r4;{n(original)}mov r5,r0;mov r0,r4;{call('og_focus')}mov r0,r5;pop {{r4,r5,r6,pc}};"""
    # The row of ours for the current rate: Open gate's, or HQ's three further on.
    chosen = f'''beq og;{c('r1',hq['flag'])}ldr r1,[r1];cmp r1,#0;beq done;movs r6,#{len(OG_LABELS)};b row;
        og:movs r6,#0;row:''' if hq else 'bne done;'
    # og_focus(page): with Full set and a stock 4K row chosen, focus its Open gate row the
    # way the stock init does (0x1045D54C scroll unless 0x10460B34 says touch, 0x1045F7C8).
    codes['og_focus'] = f"""push {{r4,r5,r6,lr}};mov r4,r0;{call('bitrate_get')}cbz r0,done;
        {c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];cmp r1,#{FULL_PRESET};{chosen}
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r0;cmp r5,#{len(OG_SOURCE_ROWS) - 1};bhi done;{'add r5,r6;' if hq else ''}
        {c('r0',ids)}ldrh r5,[r0,r5,lsl #1];
        {n(0x10460B34)}cmp r0,#1;beq focus;mov r0,r4;mov r1,r5;{n(0x1045D54C)}
    focus:mov r0,r4;mov r1,r5;movs r2,#1;{n(0x1045F7C8)}
    done:pop {{r4,r5,r6,pc}};"""
    seed_record(plan, FRAME_PAGE, f['init_framesize'], 'Seed the Open gate frame size rows')
    return dict(object=hex(FRAME_PAGE), first_row=FRAME_ROWS, ids=[hex(i) for i in menu['ids']],
                labels=list(OG_LABELS), label_slot=OG_SLOT, icons=report['icons'], icon_remap=report, source_rows=list(OG_SOURCE_ROWS),
                handlers=[hex(h) for h in FRAME_HANDLERS], source=hex(source),
                og_rows=[hex(f[f'og_row{i}'] | 1) for i in range(len(OG_LABELS))],
                wraps=[hex(f[f'fs_wrap{i}'] | 1) for i in range(FRAME_ROWS)],
                og_focus=hex(f['og_focus'] | 1), init=hex(f['init_framesize'] | 1), imenu=report['imenu'],
                **(dict(hq=dict(labels=list(HQ_LABELS), label_slot=HQ_SLOT,
                                rows=[hex(f[f'hq_row{i}'] | 1) for i in range(len(HQ_LABELS))])) if hq else {}))


def prepare(plan, f, resources, allocation_size, *, native_og=False, observe=True, hq=False):
    """observe=False (features/research/open_gate.py): the rewrites only. No research page, packet or
    drive-mode log, register snapshots or their buffer."""
    table = plan.alloc(b''.join(struct.pack('<2H', *value[:2]) for _, value in PRESETS[1:]))
    # Same layout; the high halfword is the downstream line count.
    down_table = plan.alloc(b''.join(struct.pack('<2H', value[0], down_lines(value)) for _, value in PRESETS[1:]))
    stock = struct.pack('<2H', STOCK_START, STOCK_LINES)
    page = cs.prepare(plan, f, resources, allocation_size, sizes=SIZES, observe=observe,
                      window=dict(preset_offset=WINDOW_PRESET, buffer_offset=WINDOW_BUFFER, table=table,
                                  presets=len(PRESETS) - 1, signature=SIGNATURE, stock=stock,
                                  rewrite_counter=SWITCH_STATS))
    for name in ('window_cycle', 'window_set', 'window_pick', 'size_hook', 'size_original'):
        f[name] = plan.alloc(bytes(SIZES[name]))
    for name in ('bitrate_labels', 'bitrate_action'):
        f[name] = plan.alloc(bytes(SIZES[name]))
    codes, strings = page['codes'], page['strings']
    page['allocation_size'] = page['state_offset'] + STATE_BYTES
    _preview(plan, f, page, observe)
    _movie_aspect(plan, f, page, native_og)
    options = plan.alloc(struct.pack(f'<{len(PICKER_LABELS)}I', *(resources.alloc(s) for s in PICKER_LABELS)))
    picker_desc = plan.alloc(struct.pack('<4I', len(PICKER_LABELS), resources.alloc('Window test'), options,
                                         f['window_pick'] | 1))
    statuses = plan.alloc(struct.pack(f'<{len(STATUS)}I', *(resources.alloc(s) for s in STATUS)))
    og_strings = [resources.alloc(label) for label in OG_LABELS]
    page['og_strings'] = og_strings
    # Compact OG IDs, written once the images register (install_frame_rows).
    page['og_ids'] = plan.alloc(bytes(8))
    cell_stock = plan.alloc(struct.pack('<4H', *CELL_4K, 0))
    for name in ('og_focus', 'init_framesize', 'select_framesize', 'image_remap',
                 *(f'og_row{i}' for i in range(len(OG_LABELS))), *(f'fs_wrap{i}' for i in range(FRAME_ROWS))):
        f[name] = plan.alloc(bytes({**SIZES, **(HQ_SIZES if hq else {})}[name]))
    if hq:
        page['hq'] = dict(flag=plan.alloc(bytes(4)), ids=plan.alloc(bytes(8)),
                          strings=[resources.alloc(label) for label in HQ_LABELS])
        for name, size in HQ_SIZES.items():
            if name not in f:
                f[name] = plan.alloc(bytes(size))
        _hq_codes(plan, f, page)
    _frame_rows(f, codes, page.get('hq'), guard_evr=not observe)
    rows = plan.alloc(struct.pack('<3I', strings['action'], resources.alloc('Arm SPI log'),
                                  resources.alloc('Window test')))
    call = lambda name: n(f[name])
    codes['bitrate_labels'] = f'''push {{r4,r5,lr}};sub sp,#4;
        {c('r0',strings['title'])}movs r1,#{TITLE_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}movs r1,#{ROOT_SLOT};movs r2,#0;{call('text')}
        movs r5,#0;
    rows:{c('r0',rows)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}add r1,r5,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};blo rows;
        {''.join(f"{c('r0',og)}movw r1,#{OG_SLOT + i};movs r2,#0;{call('text')}" for i, og in enumerate(og_strings))}
        {call('bitrate_get')}movs r4,#{WINDOW_STATUS};cmp r0,#0;beq put;
        ldr r4,[r0,#{cd.STATUS_OFF}];cmp r4,#{len(STATUS)-1};it hi;movhi r4,#0;
        put:{c('r0',statuses)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call('text')}
        movs r0,#0;add sp,#4;pop {{r4,r5,pc}};'''
    codes['bitrate_action'] = f'''push {{r4,r5,lr}};sub sp,#4;mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r0;cmp r5,#{ROWS-1};bhi done;
        {call('bitrate_get')}cmp r0,#0;beq done;
        cmp r5,#0;bne row1;{call('cmos_export')}b refresh;
        row1:cmp r5,#1;bne row2;{call('spi_arm')}b refresh;
        row2:{c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];{c('r0',picker_desc)}mov r2,r4;PICKER_SHOW;b done;
        refresh:{call('bitrate_labels')}mov r0,r4;{call('page_return')}
        done:movs r0,#0;add sp,#4;pop {{r4,r5,pc}};'''
    # Menu task: next preset (wraps to Stock); the status column names it.
    heights = [STOCK_LINES] + [down_lines(value) for _, value in PRESETS[1:]]
    known = ''.join(f'movw r1,#{h};cmp r3,r1;beq known;' for h in heights)
    display_tables = [plan.alloc(struct.pack(f'<{len(values)}H', *values) + bytes(2 * (len(values) & 1)))
                      for _, values in DISPLAY_FIELDS]
    display_block = ''.join(
        f"{c('r2',address)}ldrh r3,[r2];"
        + ''.join(f"movw r1,#{v};cmp r3,r1;beq dm{i};" for v in sorted(set(values)))
        + f"b dn{i};dm{i}:{c('r1',display_tables[i])}ldrh r1,[r1,r0,lsl #1];strh r1,[r2];dn{i}:"
        for i, (address, values) in enumerate(DISPLAY_FIELDS))
    # window_cycle(state): next preset (wraps to Stock); kept for the offline checks.
    codes['window_cycle'] = f'''{c('r1',WINDOW_PRESET)}ldr r1,[r0,r1];adds r1,#1;
        {c('r12', f['window_set'] | 1)}bx r12;'''
    # Picker callback (row, picker page): apply the chosen preset; nonzero returns to the CMOS page.
    codes['window_pick'] = f'''push {{r4,lr}};mov r4,r0;{call('bitrate_get')}cmp r0,#0;beq done;
        mov r1,r4;{call('window_set')}movs r0,#1;done:pop {{r4,pc}};'''
    # window_set(state, preset): store it (out of range -> Stock), name it in the status column,
    # rewrite the display crop entries and the three 4K heights in the drive data.
    sif_first = plan.alloc(struct.pack(f'<{len(SIF_PDAF_FIRST)}H', *SIF_PDAF_FIRST) + bytes(2 * (len(SIF_PDAF_FIRST) & 1)))
    codes['window_set'] = f'''push {{r4,lr}};mov r4,r0;mov r0,r1;
        cmp r0,#{len(PRESETS)-1};it hi;movhi r0,#0;{c('r1',WINDOW_PRESET)}
        dmb ish;str r0,[r4,r1];adds r0,#{WINDOW_STATUS};str r0,[r4,#{cd.STATUS_OFF}];
        {c('r1',WINDOW_PRESET)}ldr r0,[r4,r1];
        {c('r1',cell_stock)}cmp r0,#{FULL_PRESET};bne cell;{c('r1',page['og_ids'])}
    cell:ldrh r2,[r1];cmp r2,#0;beq cell_done;{c('r3',CELL_IMAGES + 8)}str r2,[r3];
        ldrh r2,[r1,#2];str r2,[r3,#20];ldrh r2,[r1,#4];str r2,[r3,#40];
    cell_done:
        {display_block}
        {c('r2',cd.CTX + cd.BLOB_FIELD)}ldr r2,[r2];tst r2,#3;bne done;
        {c('r1',cd.RAM_LOW)}cmp r2,r1;blo done;{c('r1',cd.RAM_HIGH - cd.BLOB_BYTES)}cmp r2,r1;bhi done;
        mov r12,r2;
        {c('r1',WINDOW_PRESET)}ldr r0,[r4,r1];mov lr,r0;movw r3,#{STOCK_LINES};cmp r0,#0;beq chosen;
        {c('r1',down_table)}subs r0,#1;ldr r3,[r1,r0,lsl #2];lsrs r3,r3,#16;
    chosen:mov r4,r3;
        {''.join(f"{c('r2',off)}add r2,r12;ldrh r3,[r2];{known.replace('known', f'k{i}')}b s{i};k{i}:strh r4,[r2];s{i}:" for i, off in enumerate(HEIGHT_OFFSETS))}
        {c('r2',SIF_PDAF[0] + 2)}add r2,r12;ldrh r3,[r2];cmp r3,#12;bne pdone;ldrh r3,[r2,#2];cmp r3,#12;bne pdone;
        ldrh r3,[r2,#4];cmp r3,#12;bne pdone;
        {c('r1',sif_first)}mov r0,lr;ldrh r4,[r1,r0,lsl #1];
        {''.join(f"{c('r2',off)}add r2,r12;ldrh r3,[r2];{''.join(f'movw r1,#{v};cmp r3,r1;beq pk{i};' for v in sorted(set(SIF_PDAF_FIRST)))}b ps{i};pk{i}:strh r4,[r2];ps{i}:" for i, off in enumerate(SIF_PDAF))}
    pdone:
        dmb ish;
    done:pop {{r4,pc}};'''
    codes['size_original'] = f'''push {{r4-r7,lr}};movs r4,#0;strh r4,[r2];strh r4,[r2,#2];
        {c('r12', RAW_SIZE + 8 + 1)}bx r12;'''
    codes['size_hook'] = f'''push {{r4,r5,lr}};sub sp,#4;mov r4,r1;{call('size_original')}str r0,[sp];
        ldrh r0,[r4];movw r1,#{RAW_WIDTH};cmp r0,r1;bne done;
        ldrh r0,[r4,#2];movw r1,#{STOCK_LINES};cmp r0,r1;bne done;
        {call('get')}cmp r0,#0;beq done;{c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r0,[r0,r1];
        cmp r0,#0;beq done;cmp r0,#{len(PRESETS)-1};bhi done;
        {c('r1',down_table)}subs r0,#1;ldr r1,[r1,r0,lsl #2];lsrs r1,r1,#16;strh r1,[r4,#2];
        done:ldr r0,[sp];add sp,#4;pop {{r4,r5,pc}};'''
    rec_table = plan.alloc(struct.pack(f'<{len(PRESETS) - 1}H', *(rec_lines(v) for _, v in PRESETS[1:]))
                           + bytes(2 * ((len(PRESETS) - 1) & 1)))
    lv_table = plan.alloc(struct.pack(f'<{len(LV_LINES) - 1}H', *LV_LINES[1:]) + bytes(2 * ((len(LV_LINES) - 1) & 1)))
    f['lookup_b_tail'] = plan.alloc(bytes(SIZES['lookup_b_tail']))
    for name in ('record_fix_a', 'record_fix_b', 'lookup_a', 'lookup_b', 'lookup_xy', 'crop_hook',
                 'frame_bytes', 'frame_bytes_original', 'plan_hook', 'plan_original',
                 'geometry_hook', 'sensor_hook', 'snap_tick', 'aux_heights', *AUX_SITES):
        f[name] = plan.alloc(bytes(SIZES[name]))
    def lv_patch(spec):
        if 'lv_output' not in spec:
            return ''
        # r2 = preset index - 1 (still live from the table load above).
        return f'''{c('r1',LV_RECORD)}cmp r4,r1;bne lvskip;{c('r1',lv_table)}ldrh r3,[r1,r2,lsl #1];
            strh r3,[r7,#{spec['lv_output']}];lvskip:
            {c('r1',REC_RECORD)}cmp r4,r1;bne recskip;{c('r1',rec_table)}ldrh r3,[r1,r2,lsl #1];cbz r3,recskip;
            strh r3,[r7,#{spec['lv_output']}];recskip:'''
    for key, spec in LOOKUPS.items():
        first, second = spec['records']
        word, shift = spec['height'] & ~3, (spec['height'] & 2) * 8
        # r0 = record pointer or 0. Returns the pointer, or the preset copy for a 4K record.
        codes[f'record_fix_{key}'] = f'''push {{r4-r7,lr}};mov r4,r0;cmp r4,#0;beq done;
            movs r7,#0;{c('r1',first)}cmp r4,r1;beq found;movs r7,#{spec['size']};{c('r1',second)}cmp r4,r1;bne done;
        found:{call('get')}cmp r0,#0;beq done;{c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r0,r1];
            cmp r2,#0;beq done;cmp r2,#{len(PRESETS)-1};bhi done;
            {c('r1',down_table)}subs r2,#1;ldr r6,[r1,r2,lsl #2];lsrs r6,r6,#16;
            {c('r1',page['state_offset'] + RECORD_OFFSETS[key])}add r0,r1;add r7,r0;
            movs r5,#0;
        copy:ldr r3,[r4,r5];cmp r5,#{word};bne store;bfi r3,r6,#{shift},#16;
        store:str r3,[r7,r5];adds r5,#4;cmp r5,#{spec['size']};blo copy;
            {lv_patch(spec)}dmb ish;mov r4,r7;
        done:mov r0,r4;pop {{r4-r7,pc}};'''
        # Same contract as the stock lookup (r0 = capture code, r1 = variant); record via the fix.
        tail = f'''{c('r1',spec['table'])}add r1,r1,r4,lsl #3;ldr r2,[r1,#4];cmp r2,r0;ble none;
            movw r2,#{spec['size']};muls r0,r2,r0;ldr r1,[r1];add r0,r1;{call(f'record_fix_{key}')}pop {{r4,pc}};
        none:movs r0,#0;pop {{r4,pc}};'''
        codes[f'lookup_{key}'] = f'''push {{r4,lr}};mov r4,r0;{n(LOOKUP_SPLIT)}{tail}'''
        if 'hook' in spec:
            codes[f'lookup_{key}_tail'] = tail
    codes['lookup_xy'] = f'''push {{r4,lr}};mov r4,r2;{call('lookup_a')}cmp r0,#0;beq done;
        ldrh r1,[r0,#6];strh r1,[r4];ldrh r0,[r0,#2];strh r0,[r4,#2];movs r0,#1;
        done:pop {{r4,pc}};'''
    codes['crop_hook'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r1,[r4,#0x22];movw r2,#{RAW_WIDTH};cmp r1,r2;bne go;
        ldrh r1,[r4,#0x24];movw r2,#{STOCK_LINES};cmp r1,r2;bne go;
        {call('get')}cmp r0,#0;beq go;{c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r0,r1];
        cmp r2,#0;beq go;cmp r2,#{len(PRESETS)-1};bhi go;
        {c('r1',down_table)}subs r2,#1;ldr r6,[r1,r2,lsl #2];lsrs r6,r6,#16;
        {c('r1',page['state_offset'] + CROP_COPY)}add r5,r0,r1;movs r1,#0;
    copy:ldr r2,[r4,r1];str r2,[r5,r1];adds r1,#4;cmp r1,#{CROP_BYTES};blo copy;
        strh r6,[r5,#0x24];dmb ish;mov r4,r5;
    go:mov r1,r4;{c('r0',CROP_CONTEXT)}ldr r0,[r0];{c('r12',CROP_WRITER | 1)}pop {{r4-r6,lr}};bx r12;'''
    # Match the auxiliary builders' normal 4K movie branch. The photo
    # 16:9 and non-4K standby branches can also produce 1400x794.
    movie_guard = '''ldrh r1,[r3];cmp r1,#1;bne done;
        ldrb.w r1,[r3,#0x4d5];cmp r1,#2;bne done;'''
    # The parallel byte-count function rounds to 512 before the pool
    # applies its own minimum. Keep both calculations consistent without
    # changing the pool count, minimum or stride. Relocate its literal load.
    def frame_bytes(pitch, height):
        return (pitch * height + 511) & ~511
    sizes = plan.alloc(b''.join(struct.pack('<2I', frame_bytes(2112, LV_LINES[i]),
                                           frame_bytes(6000, rec_lines(v) if v and rec_lines(v) else REC_STOCK))
                               for i, (_, v) in enumerate(PRESETS)))
    codes['frame_bytes_original'] = f'''push {{r4-r6,lr}};ldrb r3,[r0,#1];movs r1,#0;
        {c('r4',0x2A446A0)}add.w r2,r0,#0x2000;{c('r12',(FRAME_BYTES + len(FRAME_BYTES_PROLOGUE)) | 1)}bx r12;'''
    codes['frame_bytes'] = f'''push {{r4-r6,lr}};mov r4,r0;{call('frame_bytes_original')}mov r5,r0;
        mov r3,r4;{movie_guard}
        {c('r6',sizes)}ldr r1,[r6];cmp r5,r1;beq pick;
        adds r6,#4;ldr r1,[r6];cmp r5,r1;bne done;
    pick:{call('get')}cbz r0,done;{c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r1,[r0,r1];
        cmp r1,#{len(PRESETS)-1};bhi done;ldr r5,[r6,r1,lsl #3];
    done:mov r0,r5;pop {{r4-r6,pc}};'''
    codes['plan_original'] = f'''push.w {{r4-r12,lr}};mov r4,r0;movs r2,#2;movs r6,#3;
        {c('r12', PLANNER + len(PLANNER_PROLOGUE) + 1)}bx r12;'''
    # 1400x794 (4K live view) -> lv_table; 4000x2268 (4K recording intermediate) -> rec_table (0 = keep).
    codes['plan_hook'] = f'''mov r3,r1;push {{r3-r7,lr}};mov r4,r0;{call('plan_original')}mov r5,r0;
        ldr r3,[sp];{movie_guard}
        ldrh r1,[r4,#4];movw r2,#1400;cmp r1,r2;bne rec;ldrh r1,[r4,#6];movw r2,#794;cmp r1,r2;bne done;
        movw r7,#794;{c('r6',lv_table)}b pick;
    rec:movw r2,#4000;cmp r1,r2;bne done;ldrh r1,[r4,#6];movw r2,#{REC_STOCK};cmp r1,r2;bne done;
        movw r7,#{REC_STOCK};{c('r6',rec_table)}
    pick:{call('get')}cmp r0,#0;beq done;{c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r0,r1];
        cmp r2,#0;beq done;cmp r2,#{len(PRESETS)-1};bhi done;
        subs r2,#1;ldrh r6,[r6,r2,lsl #1];cmp r6,#0;beq done;
        strh r6,[r4,#6];ldrh r1,[r4,#0xa];cmp r1,r7;bne done;strh r6,[r4,#0xa];
        movw r1,#794;cmp r7,r1;bne done;
        {c('r1',page['state_offset'] + SWITCH_STATS)}add r0,r1;
        ldr r3,[sp];ldr.w r1,[r3,#0x4d4];str r1,[r0,#8];
        ldrh r1,[r4,#2];str r1,[r0,#12];str r6,[r0,#16];
        ldr r1,[r0,#4];adds r1,#1;str r1,[r0,#4];
    done:mov r0,r5;pop {{r3-r7,pc}};'''
    # r0 = statistics offset from the state base, r1 = per-preset height table
    # (index 0 = stock). Return the two heights packed in r0. The original
    # builders do the remaining calculations.
    aux_table = plan.alloc(b''.join(struct.pack('<2H', *heights) for heights in AUX_HEIGHTS))
    standby_table = plan.alloc(b''.join(struct.pack('<2H', *heights) for heights in AUX_STANDBY_HEIGHTS))
    codes['aux_heights'] = f'''push {{r4,r5,r6,lr}};mov r4,r0;mov r5,r1;{call('get')}cmp r0,#0;beq stock;
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r0,r1];
        cmp r2,#{len(PRESETS)-1};bhi stock;ldr r3,[r5,r2,lsl #2];
        {c('r1',page['state_offset'])}add r1,r0;add r1,r4;
        ldr r2,[r1];adds r2,#1;str r3,[r1,#4];str r2,[r1];mov r0,r3;pop {{r4,r5,r6,pc}};
    stock:ldr r0,[r5];pop {{r4,r5,r6,pc}};'''
    single, pair = AUX_SITES.values()
    # Single builder has already pushed five words. Save five here for aligned calls.
    codes['aux_single'] = f'''push {{r0,r2-r4,lr}};{c('r3',AUX_TABLE)}subs r3,r2,r3;cmp r3,#16;bhi standby;
        {c('r0',AUX_STATS)}{c('r1',aux_table)}b look;
    standby:{c('r3',AUX_STANDBY)}subs r3,r2,r3;cmp r3,#16;bhi keep;
        {c('r0',AUX_STANDBY_STATS)}{c('r1',standby_table)}
    look:{call('aux_heights')}uxth r1,r0;
    keep:pop {{r0,r2-r4,lr}};movs r7,#2;strh r1,[r0,#4];movs r6,#7;ldrh r2,[r0,#2];movs r1,#0;
        {c('r12',(single[0] + len(single[1])) | 1)}bx r12;'''
    codes['aux_pair'] = f'''ldrh r1,[r7];strh r1,[r4,#0x1e];ldrh r1,[r6];strh r1,[r4,#0x32];
        push {{r0,r2,r3,lr}};add.w r3,r7,#0x78;cmp r3,r6;bne keep;
        {c('r3',AUX_TABLE)}subs r3,r7,r3;cmp r3,#16;bhi standby;
        {c('r0',AUX_STATS + 8)}{c('r1',aux_table)}b look;
    standby:{c('r3',AUX_STANDBY)}subs r3,r7,r3;cmp r3,#16;bhi keep;
        {c('r0',AUX_STANDBY_STATS + 8)}{c('r1',standby_table)}
    look:{call('aux_heights')}
        strh r0,[r4,#0x20];lsrs r1,r0,#16;b save;
    keep:ldrh r1,[r7,#2];strh r1,[r4,#0x20];ldrh r1,[r6,#2];
    save:strh r1,[r4,#0x34];pop {{r0,r2,r3,lr}};
        {c('r12',(pair[0] + len(pair[1])) | 1)}bx r12;'''
    geo = b''
    for _, v in PRESETS[1:]:
        d = rec_lines(v) - REC_STOCK if v and rec_lines(v) else 0
        out, at = (RESIZE_OUT[0], RESIZE_OUT[1] + d), RESIZE_AT
        geo += struct.pack('<6H', RESIZE_IN[0], RESIZE_IN[1] + d, *out, *at)
    geo_table = plan.alloc(geo)
    # Replaces the movie-path block 0x10145A44..0x10145A62 (same register results), then may point
    # r0 (input size), r8 (output size) and r6 (output position, still without its index r5 * 4)
    # at the preset's entries; resumes at 0x1014598E.
    codes['geometry_hook'] = f'''ldrb.w r5,[r5,#0x4d4];{c('r6',GEOMETRY_TABLE + 0x8c)}add.w r7,r6,r5,lsl #2;
        adds r6,#0x14;add.w r8,r6,r5,lsl #2;adds r6,#0x14;{c('r0',GEOMETRY_TABLE + 0x78)}add.w r0,r0,r5,lsl #2;
        push {{r0-r3,r5,r12}};ldr r1,[r0];{c('r2',RESIZE_IN[0] | RESIZE_IN[1] << 16)}cmp r1,r2;bne out;
        ldr r1,[r8];{c('r2',RESIZE_OUT[0] | RESIZE_OUT[1] << 16)}cmp r1,r2;bne out;
        {call('get')}cmp r0,#0;beq out;
        SNAP_ARM
        {c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r0,r1];
        cmp r2,#0;beq out;cmp r2,#{len(PRESETS)-1};bhi out;
        {c('r1',geo_table)}subs r2,#1;add.w r2,r2,r2,lsl #1;add.w r1,r1,r2,lsl #2;str r1,[sp];add.w r8,r1,#4;
        ldr r2,[sp,#16];add.w r6,r1,#8;sub.w r6,r6,r2,lsl #2;
    out:pop {{r0-r3,r5,r12}};{c('r12',GEOMETRY_RESUME | 1)}bx r12;'''
    snap_arm = f'''{c('r1',page['state_offset'] + SNAP_OBJ)}str r4,[r0,r1];
        mov r5,r0;{c('r1',page['state_offset'] + SNAP_BUF)}ldr r2,[r0,r1];cbnz r2,armed;
        {c('r0',2 * SNAP_SLOT)}movs r1,#0;{n(SNAP_ALLOC)}cbz r0,noarm;{c('r1',page['state_offset'] + SNAP_BUF)}str r0,[r5,r1];
    armed:{c('r1',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r5,r1];
        {c('r1',page['state_offset'] + SNAP_PRESET)}str r2,[r5,r1];dmb ish;
        {c('r1',page['state_offset'] + SNAP_COUNT)}{c('r2',SNAP_LIMIT)}str r2,[r5,r1];
    noarm:mov r0,r5;'''
    codes['geometry_hook'] = codes['geometry_hook'].replace('SNAP_ARM', snap_arm if observe else '')
    # Replaces 0x10132158..0x10132162 (movw r6,#0xc66; cmp r5,#9; movw r0,#0x422), resumes at the bhs.
    sensor_table = plan.alloc(b''.join(struct.pack('<H', down_lines(v) if v else SENSOR_STOCK) for _, v in PRESETS)
                              + bytes(2 * (len(PRESETS) & 1)))
    codes['sensor_hook'] = f'''push {{r0-r3,r12,lr}};{call('get')}movw r6,#{SENSOR_STOCK};cmp r0,#0;beq out;
        {c('r2',page['state_offset'] + WINDOW_PRESET)}ldr r2,[r0,r2];cmp r2,#{len(PRESETS)-1};bhi out;
        {c('r1',sensor_table)}ldrh r6,[r1,r2,lsl #1];
    out:pop {{r0-r3,r12,lr}};movw r0,#0x422;{c('r12',SENSOR_RESUME | 1)}cmp r5,#9;bx r12;'''
    copy_windows = ''.join(f'''{c('r1',base)}{c('r2',size)}
    w{i}:ldr r3,[r1],#4;str r3,[r6],#4;subs r2,#4;bne w{i};''' for i, (base, size) in enumerate(SNAP_WINDOWS))
    # Bound the polling period. Never commit a 1400-wide live-view sample.
    # Prefer a configured auxiliary bank or 4K ISP, but record the front end
    # alone if these blocks stay idle. Never dereference the old object pointer.
    rec_heights = plan.alloc(b''.join(struct.pack('<H', rec_lines(v) if v else REC_STOCK) for _, v in PRESETS))
    codes['snap_tick'] = f'''push {{r4-r6,lr}};mov r4,r0;{c('r1',SNAP_COUNT)}ldr r0,[r4,r1];cmp r0,#0;beq done;
        subs r0,#1;str r0,[r4,r1];movw r3,#{SNAP_LIMIT};subs r3,r3,r0;cmp r3,#{SNAP_DELAY};blo done;
        {c('r1',0x20069208)}ldr r0,[r1];movw r2,#4000;cmp r0,r2;bne done;
        ldr r0,[r1,#4];{c('r1',SNAP_PRESET)}ldr r5,[r4,r1];cmp r5,#{len(PRESETS)-1};bhi done;
        {c('r1',rec_heights)}ldrh r6,[r1,r5,lsl #1];cmp r0,r6;bne done;
        cmp r3,#{SNAP_FALLBACK};bhs take;
        {c('r1',0x20380048)}ldr r0,[r1];lsrs r0,r0,#16;cmp r0,r2;beq take;
        {c('r1',0x203C0048)}ldr r0,[r1];lsrs r0,r0,#16;cmp r0,r2;beq take;
        {c('r1',0x20203280)}movs r2,#4;movw r6,#1000;
    bank:ldr r0,[r1];uxth r0,r0;cmp r0,r6;beq take;add.w r1,r1,#0x400;subs r2,#1;bne bank;b done;
    take:{c('r1',SNAP_COUNT)}movs r0,#0;str r0,[r4,r1];
        {c('r1',SNAP_SEQ)}ldr r5,[r4,r1];adds r5,#1;
        {c('r1',SNAP_BUF)}ldr r6,[r4,r1];cmp r6,#0;beq done;
        and r0,r5,#1;{c('r1',SNAP_SLOT)}muls r0,r1,r0;add r6,r0;
        movs r0,#0;str r0,[r6];add r6,#4;
        {c('r1',SNAP_PRESET)}ldr r0,[r4,r1];str r0,[r6],#4;
        {c('r1',SNAP_OBJ)}ldr r1,[r4,r1];str r1,[r6],#4;str r3,[r6],#4;
        {c('r1',AUX_STATS)}add r1,r4;movs r2,#4;
    stats:ldr r3,[r1],#4;str r3,[r6],#4;subs r2,#1;bne stats;
        {copy_windows}
        and r0,r5,#1;{c('r1',SNAP_SLOT)}muls r0,r1,r0;{c('r6',SNAP_BUF)}ldr r6,[r4,r6];add r6,r0;dmb ish;str r5,[r6];
        {c('r1',SNAP_SEQ)}str r5,[r4,r1];
    done:pop {{r4-r6,pc}};'''
    hooked = codes['spi_hook']
    assert hooked.count('nowin:') == 1, 'spi hook layout changed'
    if observe:
        codes['spi_hook'] = hooked.replace('nowin:', f"nowin:mov r0,r4;{call('snap_tick')}")
    from ...assembly import jump as _jump
    for name, (site, original) in AUX_SITES.items():
        plan.edit(site, _jump(site, f[name], len(original)), '4K auxiliary descriptor: ' + name, original)
    actual = plan.image.read(GEOMETRY_SITE, len(GEOMETRY_BYTES))
    if actual != GEOMETRY_BYTES:
        raise ValueError(f'Unexpected resize-geometry movie block: {actual.hex()}')
    plan.edit(GEOMETRY_SITE, _jump(GEOMETRY_SITE, f['geometry_hook'], len(GEOMETRY_BYTES)),
              'Preset-height 4K recording resize geometry', GEOMETRY_BYTES)
    # window24 enlarged the ring at ALLOC_SITE (3 x 4 MiB): applied on camera, band unchanged -> not installed.
    actual = plan.image.read(SENSOR_SITE, len(SENSOR_BYTES))
    if actual != SENSOR_BYTES:
        raise ValueError(f'Unexpected sensor size site: {actual.hex()}')
    plan.edit(SENSOR_SITE, _jump(SENSOR_SITE, f['sensor_hook'], len(SENSOR_BYTES)),
              'Preset readout height in the 4K sensor size', SENSOR_BYTES)
    actual = plan.image.read(PLANNER, len(PLANNER_PROLOGUE))
    if actual != PLANNER_PROLOGUE:
        raise ValueError(f'Unexpected buffer planner prologue: {actual.hex()}')
    plan.edit(PLANNER, _jump(PLANNER, f['plan_hook'], len(PLANNER_PROLOGUE)), 'Preset-height 4K live-view plan',
              PLANNER_PROLOGUE)
    plan.edit(FRAME_BYTES, _jump(FRAME_BYTES, f['frame_bytes'], len(FRAME_BYTES_PROLOGUE)),
              '4K movie buffer bytes match the planned height',
              FRAME_BYTES_PROLOGUE)
    actual = plan.image.read(CROP_WRAPPER, len(CROP_WRAPPER_BYTES))
    if actual != CROP_WRAPPER_BYTES:
        raise ValueError(f'Unexpected crop writer wrapper: {actual.hex()}')
    plan.edit(CROP_WRAPPER, _jump(CROP_WRAPPER, f['crop_hook'], len(CROP_WRAPPER_BYTES)),
              'Pass a preset-height copy of the 4K crop window', CROP_WRAPPER_BYTES)
    for key, spec in LOOKUPS.items():
        actual = plan.image.read(spec['site'], len(spec['prologue']))
        if actual != spec['prologue']:
            raise ValueError(f"Unexpected capture-record lookup prologue at {spec['site']:#x}: {actual.hex()}")
        site, displaced, target = spec['site'], spec['prologue'], f[f'lookup_{key}']
        if 'hook' in spec:
            site, displaced, target = spec['hook'], spec['hook_prologue'], f[f'lookup_{key}_tail']
            if plan.image.read(site, len(displaced)) != displaced:
                raise ValueError(f'Unexpected capture-record lookup body at {site:#x}')
        plan.edit(site, _jump(site, target, len(displaced)), 'Serve preset-height 4K capture record', displaced)
    actual = plan.image.read(LOOKUP_XY, 8)
    if actual != LOOKUP_XY_PROLOGUE:
        raise ValueError(f'Unexpected capture-record offset lookup prologue: {actual.hex()}')
    plan.edit(LOOKUP_XY, _jump(LOOKUP_XY, f['lookup_xy']), 'Capture-record offsets via the preset lookup',
              LOOKUP_XY_PROLOGUE)
    actual = plan.image.read(RAW_SIZE, 8)
    if actual != RAW_SIZE_PROLOGUE:
        raise ValueError(f'Unexpected sensor raw-size getter prologue: {actual.hex()}')
    from ...assembly import jump
    plan.edit(RAW_SIZE, jump(RAW_SIZE, f['size_hook']), 'Report preset line count as sensor raw height',
              RAW_SIZE_PROLOGUE)
    return page


def finish(plan, f, extension, identifiers):
    # The picker registers after this page, so its entry is known only now.
    codes = extension['codes']
    codes['bitrate_action'] = codes['bitrate_action'].replace('PICKER_SHOW;', n(f['picker_show']))
    sizes = SIZES.copy()
    if 'native_og' in extension:
        del sizes['tkhd_height']
    cs.finish(plan, f, extension, identifiers, sizes=sizes)
    feature = plan.features.pop('cmos_spi')
    feature.update(rows=ROWS, window=dict(
        signature=bytes(SIGNATURE).hex(), registers=dict(start='0x000A', lines='0x000C'),
        stock=dict(start=STOCK_START, lines=STOCK_LINES),
        presets=[dict(label=label, start=v[0], lines=v[1], downstream_lines=down_lines(v)) if v else dict(label=label)
                 for label, v in PRESETS],
        preset_offset=WINDOW_PRESET, buffer_offset=WINDOW_BUFFER, status_base=WINDOW_STATUS,
        behaviour='4K main drive-mode packet copied and rewritten in RAM; drive data and NOR unchanged',
        height_offsets=[hex(o) for o in HEIGHT_OFFSETS],
        capture_records={k: dict(site=hex(v['site']), table=hex(v['table']), size=hex(v['size']),
                                 height=hex(v['height']), records=[hex(r) for r in v['records']],
                                 state_offset=RECORD_OFFSETS[k]) for k, v in LOOKUPS.items()},
        crop=dict(wrapper=hex(CROP_WRAPPER), writer=hex(CROP_WRITER), fields='+0x22 width, +0x24 height',
                  state_offset=CROP_COPY),
        raw_size_getter=dict(site=hex(RAW_SIZE), displaced=RAW_SIZE_PROLOGUE.hex(),
                             rule=f'{RAW_WIDTH}x{STOCK_LINES} reported as {RAW_WIDTH}x<preset lines> while a preset is active')))
    feature['status_codes'] = list(STATUS)
    if 'frame_rows' in extension:
        feature['frame_size_rows'] = extension['frame_rows']
    feature['preview'] = dict(preset=FULL_PRESET, isp=[1392, PREVIEW_H], active=[1390, PREVIEW_H],
                              reference=[1920, PREVIEW_REF_H], lcd=[720, PREVIEW_LCD_H], top=PREVIEW_TOP,
                              stats_offset=PREVIEW_STATS, counters=PREVIEW_COUNTERS, probes_offset=PREVIEW_PROBES,
                              graph_offset=GRAPH_STATS, graph_slots=GRAPH_SLOTS,
                              sites={name: hex(site) for name, (site, _) in PREVIEW_SITES.items()})
    feature['movie_aspect'] = extension.get('native_og') or dict(
        site=hex(TKHD_SITE), stats_offset=TKHD_STATS, preset=FULL_PRESET,
        coded=[3840, 2160], display=[3840, TKHD_HEIGHT], timescales=[24000, 25000, 30000])
    feature['playback'] = dict(site=hex(PLAYBACK_SITE), stats_offset=PLAYBACK_STATS,
                               input=[3840, TKHD_HEIGHT], decoded=[3840, 2160],
                               decoder_copy=hex(DECODER_COPY), decoder_stats_offset=DECODER_STATS,
                               scale=hex(MOVIE_SCALE), submit=hex(MOVIE_SUBMIT), lcd=[720, MOVIE_LCD_H])
    feature['movie_plan'] = dict(planner=hex(PLANNER), size=hex(FRAME_BYTES), stats_offset=SWITCH_STATS)
    feature['auxiliary'] = dict(table=hex(AUX_TABLE), heights=AUX_HEIGHTS, stats_offset=AUX_STATS,
                                standby_table=hex(AUX_STANDBY), standby_heights=AUX_STANDBY_HEIGHTS,
                                standby_stats_offset=AUX_STANDBY_STATS,
                                sites={name: hex(site) for name, (site, _) in AUX_SITES.items()})
    feature['snapshot'] = dict(buffer='runtime', buffer_pointer_offset=SNAP_BUF, sequence_offset=SNAP_SEQ,
                               slots=2, slot_bytes=SNAP_SLOT, header=SNAP_HEADER,
                               object_bytes=SNAP_OBJ_BYTES, delay=SNAP_DELAY, fallback=SNAP_FALLBACK, limit=SNAP_LIMIT,
                               windows=[[hex(b), size] for b, size in SNAP_WINDOWS],
                               layout='slot = seq & 1: seq (written last), armed preset, geometry pointer, tick, '
                                      'single hits/heights, pair hits/heights, then each window')
    plan.features['cmos_window'] = feature
