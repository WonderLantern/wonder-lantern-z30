# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Direct-capture Photo LUT on Z30 before the stock JPEG encoder (0x10096EE6).

Ports the 64 MiB pre-expanded YUV 3D LUT (.YF4) lookup architecture from
WonderLantern Z6-Testflight onto Z30's verified pre-JPEG encode gateway:
  - Runs BEFORE film-grain and date-stamp when combined on 0x10096EE6.
  - Streams DLTP v5 batches from Z30/LUT/LUT01..16.YF4 and expands the
    64 MiB table in place in a reusable image pool allocation.
  - Hooks stock pool deactivation 0x100CC710 to automatically release the
    64 MiB lease before mode switches (Photo <-> Video <-> Playback) so
    teardown never blocks and stale pool pointers are never dereferenced.
  - Supports both NV16 (fmt=1, 4:2:2) and NV12 (fmt=2, 4:2:0) planes with
    ATS1CPW page validation and cacheable/non-cacheable row maintenance.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ...host.photo_lut import (
    DLT8_BLOCK_BYTES,
    DLTC_BLOCK_BYTES,
    DLTC_MAX_BATCH_BYTES,
    DLTP_FILE_BYTES,
    DLTP_PAYLOAD_BYTES,
    DLTP_RGB65_FILE_BYTES,
    DLTP_VERSION,
    HSL_FLAG_VALID,
    HSL_MAGIC,
    LUT_NAME_BYTES,
    LUT_SLOTS,
    MIPU_BLOCK_BYTES,
    MIPU_BLOCK_OFFSET,
    MIPU_EXT_TOTAL_BYTES,
    MIPU_FLAG_DIRECT_ISP,
    MIPU_FLAG_RGB65,
    MIPU_MAGIC,
    MIPU_TOTAL_BYTES,
    Q16_BASE_OFFSET,
    Q16_K,
    RGB65_BLOCK_BYTES,
    RGB65_EXT_BYTES,
    RGB65_FILE_BYTES,
    RGB65_FLAG_VALID,
    RGB65_MAGIC,
    YS01_FLAG_VALID,
    YS01_MAGIC,
    YF4_HEADER_BYTES,
    YF4_MAGIC,
)
from . import date_stamp, encode_timing, parallel, pipeline, photo_lut_hud as hud_art, photo_lut_popup as popup_art

# Stock Z30 C 1.20 addresses
MS_CLOCK = 0xC18EB098
RTOS_SLEEP = 0x1021994A      # dly_tsk(ms) used inside stock capture task (0x1009FA04)
CACHE_CLEAN_INVALIDATE = 0x10204B7C
CACHE_CLEAN = 0x10204B0C
FS_OPEN = 0x102C89C4
FS_READ = 0x102C8A3A
FS_SEEK = 0x102C8A98
FS_CLOSE = 0x102C89EE

# Stock Z30 C 1.20 image-pool manager (0x8A600000..0xBF2FFFFF)
POOL_INACTIVE = 0x100CC4F2   # (pool_idx) -> 0 if active
POOL_ALLOC = 0x100CC512      # (owner, pool_idx, bytes) -> wrapper* (wrapper[1] -> {base, bytes})
POOL_FREE = 0x100CC588       # (wrapper*, pool_idx) -> rc
POOL_AVAIL = 0x100CC63C      # (pool_idx, bytes) -> free contiguous count
POOL_IS_EMPTY = 0x100CC704
POOL_IS_EMPTY_EXPECTED = bytes.fromhex('0446284600f0b6f8')
POOL_IS_EMPTY_RESUME = POOL_IS_EMPTY + len(POOL_IS_EMPTY_EXPECTED)
POOL_TEARDOWN = 0x100CC710
POOL_TEARDOWN_EXPECTED = bytes.fromhex('70b50124064600f0bbf8')
POOL_TEARDOWN_RESUME = POOL_TEARDOWN + len(POOL_TEARDOWN_EXPECTED)
POOL_OWNER_TAG = 0           # Match stock 0x10140ECC (owner=0, never an unmapped tag)
POOL_DRAM_LO = 0x8A600000
POOL_DRAM_HI = 0xBF300000
POOL_CANDIDATES = (0x10, 0x00, 0x11, 0x2C)
LOAD_CHUNK = 0x40000         # 256 KiB (< 0x45000 stock line-maintenance threshold)
# The resident table (host.photo_lut DLTP, #82): the Q16 layout, one Cr plane every D2_PLANE_STRIDE
# bytes (plane Cr ^ 128) and in it Cb row r at word 256 r + r // 8, so the 128 B beyond each 256 KiB
# plane (D2 pad, breaking the 256 KiB set aliasing) is spread as one word after every 8 rows.
D2_CR_PAD = 128
D2_PLANE_STRIDE = LOAD_CHUNK + D2_CR_PAD
D2_PAYLOAD_BYTES = 256 * D2_PLANE_STRIDE  # 64 MiB + 32 KiB (0x04008000)
# DLTP loads: DLT8_BATCH Cr planes are read at a time into the top of their own region and expanded
# in place (the encoder checks every group's output stays below the input still to be read); the
# DLTC block (dictionary, plane sums, batch sizes) sits after the table.
DLT8_BATCH = 4
# DLTP decode statistics after the block (DLT8_STATS_OFFSET; zeroed by each load): 4 records of
# DLT8_STAT_BYTES, record (who * 2 + phase), phase 0 = batches claimed while the card is still
# being read, 1 = after the last read. Each: +0 batches, +4 cycles, +8 instructions, +12 L2 refills
# (this core's PMU), +16 ms, +20 fewest cycles in a batch, +24 most.
DLT8_STAT_BYTES = 32
DLT8_STATS_BYTES = 4 * DLT8_STAT_BYTES
DLT8_STATS_OFFSET = DLTC_BLOCK_BYTES   # from the block (pool + D2_PAYLOAD_BYTES)
DLTC_RING_OFFSET = DLT8_STATS_OFFSET + DLT8_STATS_BYTES   # 1 KiB a core (who): DLTC's row above
D2_POOL_BYTES = D2_PAYLOAD_BYTES + DLTC_RING_OFFSET + 2 * 1024
DLT8_BATCHES = 256 // DLT8_BATCH
# Dual-core DLT8 (plut_d8_fn through parallel.par_for): the caller reads batches and publishes
# how many are in (J_READ); both cores claim the next batch (J_NEXT, LDREX/STREX) once it is in
# and expand its planes in order. A batch is one core's: expanding a plane in place overwrites
# the compressed input of the batch's earlier planes (plane 2's last rows reach plane 0's input,
# plane 3's reach planes 0-2), so two cores on one batch could corrupt each other.
# J_ERR: 1 a failed read, else 0x8000 | who << 16 | Cr plane whose sum did not match.
# The job block sits on plut_ensure_loaded's stack:
J_POOL, J_DICT, J_FD, J_STATE, J_READ, J_NEXT, J_ERR, J_WPLANES, J_WAITS, J_STARTED, J_T0, J_TEND = range(0, 48, 4)
J_READFN, J_TIMEFN, J_KEEPFN = 48, 52, 56   # the core's plut_ld_read / plut_ld_time / plut_ld_keep (Thumb)
J_BYTES = 60
DLT8_CODE_BYTES = 1536   # plut_d8_fn + plut_dltc_plane, assembled outside the core (_dlt8_asm)
DLT8_WAIT_LIMIT = 2000
DLT8_WORKER_MIN_LEFT = 4   # the worker expands after its last read only while this many batches are unclaimed
DLT8_READER_WAIT = 50   # ms the caller leaves the reading to a worker that has not claimed it yet   # a decoder gives up after this many 1 ms sleeps without a plane to take
# One table kind, the full 64 MiB DLTP table: a mode that leaves no D2_POOL_BYTES block in any
# image pool (RAW+JPEG and others can) shoots without the LUT (R_POOL_NO_AVAIL).
# Native Picture Control property nudge: toggling 0x0526 (eDSID_Setting_PictureControl) to an
# adjacent valid value (1=Standard / 2=Neutral) and back with a 40ms gap makes Nikon's own
# live-view loop rebuild fresh CMAT + TONE_LUT + Y2C_GAIN and pass them through our MIPU hook.
LV_REFRESH, LV_SETTINGS, LV_COMMIT = 0x100AA664, 0xC23469BC, 0x100AA6CE
PROP_GET, PROP_SET = 0x10465984, 0x10465990
PICTURE_CONTROL_KEY = 0x0526
BOOT_BYTES = 640

# OpenVG live-view overlay constants (identical to ready_banner.py — zero flicker!).
VG_IMAGE = 0x10477C9C
VG_RECT = 0x1047743C
VG_GETI, VG_SETI = 0x1050A47C, 0x1050A406
VG_BLEND, VG_BLEND_SRC = 0x1104, 0x2000
VG_TARGET, VG_OSD_TARGET = 0xC1808758, 2
VG_VIEW_KIND = 0xC18292AC
VG_UI_PHASE = 0xC181F6FC
AF_WORKING = 0xC237F680      # 1 while half-pressed / AF-ON (tracking3d/tracking.py)
BOOT_AF_WAIT, BOOT_AF_POLL_MS = 40, 50   # boot nudge waits up to ~2 s for AF to end
VG_BUSY0, VG_BUSY1 = 0xC2016904, 0xC20168F8
HUD_IDLE, HUD_SHOWING, HUD_ERASE, HUD_PICKER, HUD_ERASE_PICKER = 0, 1, 2, 3, 4

# Capture-context encode call sites (return address = site + 5)
SITE_MAIN = 0x100A619D
SITE_SECOND = 0x100A6309
SITE_PREV_A = 0x100A6545
SITE_PREV_B = 0x100A66B3
SITE_PREV_C = 0x100A684F
INFO_FIELD = 0x3A4
MAIN_PLANE_FIELD = 0x30C
SECOND_PLANE_FIELD = 0x310
OUT_BLOCK_FIELD = 0x320
PREV_B_DONE_OFFSET = 0x14
PREV_C_DONE_OFFSET = 0x18
KIND_OFFSET = 0x228
KIND_RAW_JPEG, KIND_RAW, KIND_JPEG = 0, 1, 3

# State word byte offsets (must match photo_lut_ui.py)
ST_SLOT = 0
ST_FD = 4
ST_LOADED_SLOT = 8
ST_TABLE = 12
ST_WRAPPER = 16
ST_POOL_IDX = 20
ST_CODE = 24
ST_MS = 28
ST_COUNT = 32
ST_CALLS = 36
ST_PAR = 40
ST_SIZE = 44
ST_SITE = 48
ST_BUSY = 52
ST_LOAD_MS = 56
ST_SHIFT = 60          # 0 (was the chroma bits a reduced table dropped; only the full table is left)
ST_STRENGTH = 64       # LUT strength: 0=100%, 1=75%, 2=50%, 3=25%
# Segment times (ms) of the last main image (previews excluded), written with ST_MS: the table
# check/load (non-zero only when the table was read from the card), the cache clean+invalidate
# before the kernel, the kernel itself (lookups + strength blending), and the cache clean after.
ST_T_LOAD = 68
ST_T_PRE = 72
ST_T_KERNEL = 76
ST_T_POST = 80
# History of the last HIST_ENTRIES main images, so several photos can be read in one USB session
# (the camera does not shoot while USB is connected): ST_HIST_POS is the next entry (0..7), the
# entries sit after the UI's page header copy (photo_lut_ui.HEADER + 28 = 132). Entry words:
#   +0 count (ST_COUNT after this photo)  +4 size (w | h << 16)
#   +8 strength | shift << 8 | slot << 16  +12 total ms  +16 load  +20 pre  +24 kernel  +28 post
ST_HIST_POS = 84
ST_PEER = 88           # strips the worker did on the last main image (bit 30: the hook ran on core 1,
                       # bit 31: the worker timed out)
# Last card load of a table (ST_LOAD_MS is its total): ST_LD_READ = ms in the card reads (with
# their cache maintenance, a sum of per-read ms-clock differences); for DLT8 files ST_LD_DEC = ms
# from the last read until every plane is expanded. ST_LD_KIND = file kind (LD_KIND_DLTP; earlier
# builds: 0 64 MiB, 1 NU20, 2 DLT8, 3 DLTC) | planes the worker expanded << 8 (12 bits) | decoder
# 1 ms waits << 20 (12 bits).
ST_LD_READ = 92
ST_LD_DEC = 96
ST_LD_KIND = 100
LD_KIND_DLTP = 5
ST_HIST = 132
HIST_ENTRIES = 8
HIST_ENTRY_BYTES = 32

# Result codes
R_OK = 1
R_POOL_NO_AVAIL = 2
R_DESCRIPTOR = 3
R_MODE = 4
R_TRANSLATION = 5
R_MEMORY = 6
R_FS_OPEN = 7
R_FS_SIZE = 8
R_FS_READ = 9
R_POOL_ALLOC_NULL = 10
R_POOL_RANGE = 11
R_POOL_PAGE = 12
R_POOL_ALLOC = R_POOL_NO_AVAIL
# A photo's images are encoded one after another; a record of the same context idle for longer than
# this belongs to an earlier photo.
SHOT_WINDOW_MS = 5000

CORE_BYTES = 24576
# NV16 100 % fast tiles prefetch each next row (PLD): 'on', 'off', or 'ab' = on for every other
# photo (ST_COUNT odd before the photo), for an on-camera comparison in one sitting. The history
# entry's bits 8..15 (mode >> 8) record it: 1 = PLD.
KERNEL_PLD = 'on'

# Dual-core images (docs/lut-dual-core-research.md): images of SPLIT_MIN_ROWS rows or more
# (the main image and the largest preview) are processed in SPLIT_ROWS-row strips through
# parallel.par_for, shared with its worker task on the second core. (An earlier version handed
# strips over with the stock IPI call: the other core ran them with IRQs masked and the live
# view shook and sometimes hung after the shot.)
SPLIT_ENABLED = True
SPLIT_ROWS = 16
SPLIT_MIN_ROWS = 512
# plut_split's strip argument on its stack: the image descriptor (48 bytes), then these.
S_KERNEL, S_FMT, S_ROWS = 48, 52, 56
GATE_BYTES = 256
TEARDOWN_GATE_BYTES = 208
MIPU_HOOK_BYTES = 4608

# Snapshot of the camera's live stock TONE_LUT (6x412B), Y2C_GAIN (2x516B), and 32-sector
# per-hue HSL matrices (param+0x68 slots 0..11, 12x64B) captured inside mipu_lv_hit:
#   +0x000  u32 flags        (bit 0 = tone_ok, bit 1 = y2c_ok, bit 2 = hsl_ok)
#   +0x004  u32 applied_gen  (last mipu_gen applied to hardware)
#   +0x008  u32 mipu_gen     (bumped on every LUT switch / boot load)
#   +0x00C  u32 tone_ptrs[6] (24 B: pointers to +0x034 + i*412, or 0)
#   +0x024  u32 y2c_ptrs[4]  (16 B: [0, 0, &y2c[0], &y2c[1]])
#   +0x034  u16 stock_tone[6][206] (2472 B)
#   +0x9DC  u16 stock_y2c[2][258]  (1032 B)
#   +0xDE4  u32 hsl_ptrs[12]       (48 B: pointers to +0xE14 + i*64, or 0)
#   +0xE14  s16 stock_hsl[12][32]  (768 B)
#   +0x1114 s16 stock_cmat[10]     (20 B, flags bit 3; param+0x54)
# The CMAT is in the snapshot because the live view's settings refresh (the i-menu LUT switch:
# LV_REFRESH) passes +0x54 = 0: without it a switch kept the previous LUT's composed matrix
# under the new LUT's curves (odd colours until the menu restarted the live view), and OFF
# left it in place.
SNAP_FLAGS = 0x000
SNAP_APPLIED = 0x004
SNAP_GEN = 0x008
SNAP_TONE_PTRS = 0x00C
SNAP_Y2C_PTRS = 0x024
SNAP_TONE_DATA = 0x034
SNAP_Y2C_DATA = 0x9DC
SNAP_HSL_PTRS = 0xDE4
SNAP_HSL_DATA = 0xE14
SNAP_CMAT = 0x1114
# One snapshot block per MIPU instance (handle byte +4 = 0 / 1), like Wonder Lantern Z5's
# lut_lv.inc: each instance has its own stock tables and its own applied generation. A shared
# block composed instance 1 onto instance 0's stock tables, and once one instance marked the
# generation applied the other kept the previous LUT (odd colours after i-menu switches).
# SNAP_GEN is bumped in both blocks together.
SNAP_INSTANCES = 2
# Generation this live-view call may mark applied (#93): SNAP_GEN read on entry, before the
# slot, strength and parameters, or the unchanged SNAP_APPLIED when the parameters the call
# used belong to another generation. Marking the generation current at the end let a call
# that composed the previous LUT confirm a switch made meanwhile, and the next frame (CMAT
# only) never wrote the new curves.
SNAP_ACK = 0x1128
# Block 0 only: write sequence of the shared mipu_buf (odd while a writer is in it). Writers
# bump it around the copy and the SNAP_GEN bump; readers take a private copy and retry when
# it changed, so one call never mixes two LUTs' parameters (#93).
SNAP_SEQ = 0x112C
# Live-view diagnostics per instance (read with ReadMem 0x9FF1, see tools/read_lut_lv.py):
#   +0 hook calls  +4 TONE passes seen  +8 CMAT passes seen  +12 TONE writes  +16 CMAT writes
#   +20 restores   +24 Y2C writes       +28 composes with a new generation
SNAP_DIAG = 0x1130
SNAP_RGB65_PTRS = 0x1150   # 6 x u32 pointers (24 B) to SNAP_RGB65_DATA + i*132 (flags bit 4)
SNAP_RGB65_DATA = 0x1168   # 6 x 66 u16 (792 B) stock param+0x64 65/129-pt RGB curves
# Private copies of mipu_buf per instance (#93): +0 current copy (0 none, 1 / 2), +4 / +8 the
# SNAP_GEN each copy belongs to, +16 two MIPU_EXT_TOTAL_BYTES buffers. A copy is refreshed only
# when SNAP_GEN moves, into the buffer not in use; when a writer is active the call keeps the
# previous complete copy instead of reading a half-written one.
SNAP_PRM = 0x1480
PRM_BYTES = 16 + 2 * MIPU_EXT_TOTAL_BYTES
YS01_OFF = MIPU_TOTAL_BYTES + RGB65_BLOCK_BYTES   # YS01 in mipu_buf (and its private copies)
STOCK_SNAP_BYTES = (SNAP_PRM + PRM_BYTES + 63) // 64 * 64  # per instance (64-byte aligned)
# Still captures (Direct ISP) keep their own private copies after the two live-view blocks.
SNAP_STILL_PRM = SNAP_INSTANCES * STOCK_SNAP_BYTES
SNAP_AREA_BYTES = SNAP_STILL_PRM + (PRM_BYTES + 63) // 64 * 64
# Card builds create A:\Z30\WL.DEV at load so the resident ReadMem works for the counters.
DEV_PROBE = False
DEV_PATH = b'A:\\Z30\\WL.DEV\0'

# In-RAM LUT slot cache: 4-byte header (bit 0 = scanned, bits 8..15 = found count)
# followed by LUT_SLOTS entries of 884 bytes each:
#   +0   u32 flags  (bit 0 = exists, bit 1 = valid MP01 preview block)
#   +4   char[32]   NUL-terminated ASCII custom title (from YF4 header +48..+79)
#   +36  u8[848]    MP01 (144 B) + HS01 (264 B) + optional RG01 (400 B) + optional YS01 (40 B)
CACHE_ENTRY_BYTES = 4 + LUT_NAME_BYTES + MIPU_EXT_TOTAL_BYTES  # 884
CACHE_BYTES = 4 + LUT_SLOTS * CACHE_ENTRY_BYTES                # 14148
HUD_STATE_BYTES = 16  # +0 phase (0=IDLE, 1=SHOWING, 2=ERASE, 3=PICKER, 4=ERASE_PICKER), +4 shown_ms, +8 boot_done, +12 pad
BOOT_LOAD_AFTER_MS = 3000

# Core entry table offsets (from core_addr)
ENTRY_HOOK = 0
ENTRY_RELEASE = 4
ENTRY_ENSURE = 8
ENTRY_SCAN = 12
ENTRY_PREVIEW = 16
ENTRY_NAME = 20
ENTRY_NEXT = 24
ENTRY_HUD = 28
ENTRY_TICK = 32
ENTRY_OPEN = 36
ENTRY_PICKER = 40
ENTRY_PICKER_ON = 44   # plut_picker_on() -> 1 while the i-menu LUT picker is up
ENTRY_POPUP_TICK = 48  # plut_popup_tick(): erase the capture dialog after the shot's LUT work
ENTRY_POPUP = 52       # plut_draw_popup(mode): the dialog every pre-JPEG effect shares
# The i-menu photo grid (imenu_page2): the picker is drawn only while it shows.
IMENU_VIEW, IMENU_SUBSTATE, IMENU_NAV_STATE = 3, 0xC1829070 + 1, 0xC182D8C4

# Stock Z30 C 1.20 EXPEED 6 MIPU hardware pipeline (verified in Z_30_0120.bin)
MIPU_APPLY = 0x100C93B6
MIPU_APPLY_EXPECTED = bytes.fromhex('2de9f0410d4604464ff00007')  # push.w {r4-r8,lr}; mov r5,r1; mov r4,r0; mov.w r7,#0
MIPU_APPLY_RESUME = MIPU_APPLY + len(MIPU_APPLY_EXPECTED)
MIPU_WRITE_CMAT = 0x1011D838    # (mipu_handle, int16[10] cmat)
MIPU_WRITE_TONE = 0x1011D8E8    # (mipu_handle, bank, ch, uint16[206] tone)
MIPU_WRITE_RGB65 = 0x1011DAD6   # (mipu_handle, bank, ch, uint16[66] rgb65/129)
MIPU_WRITE_Y2C = 0x1011DD96     # (mipu_handle, bank, kind=1, uint16[258] y2c)
MIPU_WRITE_HSL = 0x1011DC48     # (mipu_handle, slot_0_21, int16[32] hsl_row)
# Stock EXPEED 6 B17/A6 Y2C_GAIN tables reach 7137 in Standard and 10046 in Creative PCs (14-bit).
MIPU_Y2C_MAX = 16383
# Live-view preview chroma trim (Q10) on the LUT's own Y2C gain, before strength blending.
# The host model matches the LUTs (chroma ratio ~1.00 on the built-in presets), but on the
# camera the preview reads stronger than the saved JPEG (user report 2026-12-09): the stock
# chroma gain behind the LUT is not the constant STOCK_Y2C_BOOST the host fits against.
PREVIEW_CHROMA_TRIM_Q10 = 870   # 0.85
# Live-view preview mix (quarters of the LUT strength): the MIPU fit (3x3 matrix + curves) is
# only an approximation of the 3D LUT, so the preview shows part of it over the stock colours
# and the scene stays easy to read (user request 2026-12-09: 50 %, or even 25 %). Photos keep
# the full 3D LUT. Weight = max(1, (strength_weight * MIX + 2) >> 2) in quarters: 100 % -> 2,
# 75 % -> 2, 50 % -> 1, 25 % -> 1 with MIX = 2.
PREVIEW_MIX_QUARTERS = 2
# Live View / Video return addresses calling 0x100C93B6 (Still Capture 0x42180801 is NOT listed!)
MIPU_LV_RETURN_SITES = (
    0x100C9AA8 + 5,  # MIPU1 LiveView/Video init (0x42180802)
    0x100C9BE2 + 5,  # MIPU0 LiveView/Video init (0x42180802)
    0x100C9BF2 + 5,  # MIPU1 LiveView/Video init (0x42180802)
    0x100C9FBE + 5,  # MIPU0 LiveView/Video per-frame refresh
    0x100C9FD2 + 5,  # MIPU1 LiveView/Video per-frame refresh
)
# Still Capture (0x42180801) return addresses calling 0x100C93B6 (only active when
# MIPU_FLAG_DIRECT_ISP is set in mipu_buf+4; 64 MiB .YF4 LUTs pass straight through).
MIPU_STILL_RETURN_SITES = (
    0x100C9A54 + 5,  # MIPU1 Still Capture init (0x42180801)
    0x100C9B72 + 5,  # MIPU0 Dual-Pipe Still Capture init (0x42180801, [r5+0xcc] != 0)
    0x100C9B88 + 5,  # MIPU1 Dual-Pipe Still Capture init (0x42180801, [r5+0xcc] != 0)
    0x100C9B9A + 5,  # MIPU0 Single-Pipe Still Capture init (0x42180801, [r5+0xcc] == 0)
)

# Stock Z30 DISP1 LCD overlay registers (hardware-verified in z30-hardware-map.md)
LCD_OVERLAY_EN = 0x20146110
LCD_COLOR_ADDR = 0x20146440
LCD_ALPHA_ADDR = 0x201464C0
LCD_COLOR_STRIDE = 0x20146500
LCD_ALPHA_STRIDE = 0x20146540
LCD_VRAM_LO = 0xCD900000
# Centered 1:1 native Nikon-style modal dialog: 384x88 at (168, 196) in landscape,
# rotated 90/270 deg to 88x384 at (316, 48) in portrait UI mode.
POP_X, POP_Y, POP_W, POP_H = popup_art.POS_X, popup_art.POS_Y, popup_art.WIDTH, popup_art.HEIGHT
POP_P_X, POP_P_Y, POP_P_W, POP_P_H = 316, 48, POP_H, POP_W
PORTRAIT_ORIENTATION = 0x1021B5F6
# plut_draw_popup modes; the popup stays up until POPUP_HOLD_MS after the last effect work of a
# shot. One dialog serves every pre-JPEG effect (skin soften, soft focus, LUT, grain): the others
# reach it through parallel.par_busy, and par_for keeps it up (POP_KEEP) after each chunk.
#   POP_PAINT  show it (and mark work under way)
#   POP_CLEAR  erase it now
#   POP_DONE   work over: stamp the time (the tick erases POPUP_HOLD_MS later)
#   POP_KEEP   if it is shown and POPUP_CHECK_MS passed since the last check: repaint it, but
#              only when the overlay lost it (sampled alpha rows differ): cheap from hot loops
#   POP_NOTICE show the "LUT not applied" sprite (plut_popup_tick only, with P_NOTICE = 2)
POP_PAINT, POP_CLEAR, POP_DONE, POP_KEEP, POP_NOTICE = 0, 1, 2, 3, 4
POPUP_HOLD_MS = 500
POPUP_CHECK_MS = 20
# While effect work is under way (+12 working) the tick never erases the dialog, unless nothing
# repainted it for this long (a stuck flag must not leave it on screen for good).
POPUP_WORK_TIMEOUT_MS = 5000
# The kernels keep it every POPUP_REPAINT_ROWS rows and the table load after every chunk: the
# stock UI flips between two overlay banks and redraws them, which wiped a dialog painted once.
POPUP_REPAINT_ROWS = 128
# The notice after a photo whose first image got no LUT (no 64 MiB free, a bad file): the hook only
# asks for it; the tick paints it on the photo live view once the "Processing..." is gone, for
# NOTICE_MS, and drops it when that view is not back within NOTICE_WAIT_MS. Effect work takes the
# box over; a notice that was up for less than NOTICE_SEEN_MS then comes back after the work.
NOTICE_MS, NOTICE_SEEN_MS, NOTICE_WAIT_MS = 2000, 1000, 10000
# +0 shown (2: its erase was refused, or is overdue: only on the photo live view from now on),
# +4 ms of last paint/work, +8 shape (1=land, 2=port, 0 = erased), +12 working, +16 ms of
# last keep check, +20 notice (0 none, 1 asked for, 2 on screen), +24 ms it was asked for / painted,
# +28 a tick is running (it is called from two contexts: the other one leaves at once)
P_NOTICE, P_NOTICE_MS, P_TICK = 20, 24, 28
POPUP_STATE_BYTES = 32

# Flash builds (v105): the buffers the code writes live in RAM, in the extension menu block
# (photo_lut_ui reserves RAM_BYTES at ram_offset). The EG range, the tail included, is
# read-only on the camera (docs/card-loader-probe.md); 9dab688 kept them in the tail and the
# first store (IMU tick 3 s after power on, the menu's LUT names) was a permission fault that
# hung the camera. Code is written against marker addresses RAM_MARK + offset; ramify()
# turns every movw/movt of a marker into [menu block] + ram_offset + offset at run time.
RAM_MARK = 0xFEE00000
MENU_BLOCK_CELL = 0xC1832D24 + 16     # menu/layout.py STATE_ANCHOR + 16: the menu block


def _round(value, step):
    return (value + step - 1) // step * step


def ram_layout():
    """Offsets (64-aligned) of the writable buffers inside the RAM area, and its size."""
    from .photo_lut_hud import PICKER_PIXEL_BYTES
    parts = (('banks', 8), ('popup_state', POPUP_STATE_BYTES), ('mipu_buf', MIPU_EXT_TOTAL_BYTES),
             ('np3_mipu_buf', MIPU_EXT_TOTAL_BYTES), ('np3_cache', CACHE_BYTES),
             ('np3_hdr_buf', YF4_HEADER_BYTES),
             ('cache', CACHE_BYTES), ('hdr_buf', YF4_HEADER_BYTES), ('hud_state', HUD_STATE_BYTES),
             ('stock_snap', SNAP_AREA_BYTES), ('hud_pixels', PICKER_PIXEL_BYTES + 256),
             )
    layout, offset = {}, 0
    for name, size in parts:
        layout[name] = offset
        offset = _round(offset + size, 64)
    return layout, offset


def _add_chunks(reg, value):
    out = ''
    for mask in (0xF00000, 0x0FF000):
        if value & mask:
            out += f'add.w {reg},{reg},#{value & mask};'
    if value & 0xFFF:
        out += f'addw {reg},{reg},#{value & 0xFFF};'
    if value >> 24:
        raise ValueError('RAM offset out of range')
    return out


def ramify(src, ram_offset):
    """Replace marker constants with the run-time address in the menu block (one register)."""
    import re
    layout, size = ram_layout()
    pixels = layout['hud_pixels']

    def repl(m):
        reg, value = m.group(1), int(m.group(2)) | (int(m.group(3)) << 16)
        if not RAM_MARK <= value < RAM_MARK + size:
            return m.group(0)
        offset = value - RAM_MARK
        head = (f'movw {reg}, #{MENU_BLOCK_CELL & 0xFFFF}; movt {reg}, #{MENU_BLOCK_CELL >> 16};'
                f'ldr {reg},[{reg}];')
        if pixels <= offset < size:      # 256-byte aligned VG pixel buffer
            return (head + _add_chunks(reg, ram_offset + pixels) +
                    f'add.w {reg},{reg},#255;bic {reg},{reg},#255;' + _add_chunks(reg, offset - pixels))
        return head + _add_chunks(reg, ram_offset + offset)
    out = re.sub(r'movw (\w+), #(\d+); movt \1, #(\d+);', repl, src)
    left = [v for v in re.findall(r'#(\d+)', out) if RAM_MARK <= int(v) < RAM_MARK + size]
    if left:
        raise ValueError('A RAM marker is used outside a movw/movt pair')
    return out


def _popup_asm(bitmap_addr, palette_addr, banks_addr, popup_state, get=0, portrait_offset=None, check=0,
               notice=False):
    """plut_draw_popup(r0=mode): centered 384x88 stock-style Nikon modal dialog.

    Modes: POP_PAINT draws it (and marks it shown), POP_CLEAR erases it now, POP_DONE only
    stamps the time. The LUT work of one shot (table load, main image, full-size preview)
    paints and stamps; plut_popup_tick erases once nothing stamped for POPUP_HOLD_MS, so the
    dialog stays up through the whole shot instead of flashing off between images.

    When Portrait UI is enabled and the camera is held upright (ori 1 = 270 deg or ori 2 = 90 deg),
    blits the sprite rotated on the fly into the centered 88x384 physical box (316, 48) and records
    shape=2 in popup_state+8 so pop_clear_alpha erases the exact painted box even if rotated mid-shot.

    POP_KEEP (hot loops, par_for after each chunk) does nothing unless the dialog is shown and
    POPUP_CHECK_MS passed since its last check. A paint over a dialog already shown in the same
    shape first compares sampled rows of the live alpha bank with what the blit leaves there
    (check = photo_lut_popup.check_table, 11 landscape / 24 portrait rows across the whole box
    width): when all match, the overlay lost none of it and the 33 K-pixel blit is skipped; any
    difference (the overlay redrew all or part of the box) repaints. Without check every paint
    blits.

    notice: a second sprite ("LUT not applied") follows the first at bitmap_addr, and its check
    table the first one's; P_NOTICE = 2 selects them ([sp,#24], [sp,#28] = their offsets).
    """
    lf, ls, ln = popup_art.CHECK_LAND
    pf, ps, pn = popup_art.CHECK_PORT
    # The photo live view with no page over it (the HUD's conditions); else leave the tick. r1 only.
    on_view = (
        f'{c("r1", VG_VIEW_KIND)}ldrb r1,[r1];cmp r1,#0;bne pt_unlock;'
        f'{c("r1", VG_BUSY0)}ldr r1,[r1];cmp r1,#0;bne pt_unlock;{c("r1", VG_BUSY1)}ldr r1,[r1];cmp r1,#0;bne pt_unlock;')
    pick_sprite = lambda reg, tmp: f'ldr {tmp},[sp,#24];add {reg},{reg},{tmp};' if notice else ''
    pick = '' if not notice else (
        f'movs r1,#0;movs r2,#0;{c("r0", popup_state)}ldr r0,[r0,#{P_NOTICE}];cmp r0,#2;bne pop_pick;'
        f'movw r1,#{POP_W * POP_H // 2};movw r2,#{ln * POP_W + 2 * pn * POP_P_W};pop_pick:strd r1,r2,[sp,#24];')
    if portrait_offset is not None and get:
        ori_check = (
            f'{n(get)}cmp r0,#0;beq pop_ori_land;'
            f'{c("r1", portrait_offset)}ldr r1,[r0,r1];cmp r1,#1;bne pop_ori_land;'
            f'{n(PORTRAIT_ORIENTATION)}cmp r0,#1;beq pop_ori_ok;cmp r0,#2;beq pop_ori_ok;'
            'pop_ori_land:movs r0,#0;pop_ori_ok:mov r5,r0;'
        )
    else:
        ori_check = 'movs r5,#0;'
    sentinel_check = ''
    if check:
        land_bytes, port_bytes = ln * POP_W, pn * POP_P_W
        # r8 = first sampled alpha row, r9 = expected bytes, r10 = rows left, r11 = words per
        # row, r1 / [sp,#20] = alpha bytes between sampled rows. Each row is cleaned +
        # invalidated first: the stock UI redraws the banks behind the cache.
        sentinel_check = (
            'cmp r9,#0;beq pop_blit;cmp r5,#0;bne pop_sn_port;'
            f'{c("r8", (POP_Y + lf) * 0x2d0 + POP_X)}{c("r9", check)}movs r10,#{ln};movs r11,#{POP_W // 4};'
            f'{c("r0", ls * 0x2d0)}b pop_sn_go;'
            f'pop_sn_port:{c("r8", (POP_P_Y + pf) * 0x2d0 + POP_P_X)}{c("r9", check + land_bytes)}'
            f'cmp r5,#2;beq pop_sn_p90;{c("r9", check + land_bytes + port_bytes)}'
            f'pop_sn_p90:movs r10,#{pn};movs r11,#{POP_P_W // 4};{c("r0", ps * 0x2d0)}'
            'pop_sn_go:str r0,[sp,#20];add r8,r8,r7;' + ('ldr r1,[sp,#28];add r9,r9,r1;' if notice else '') +
            f'pop_sn_row:mov r0,r8;lsls r1,r11,#2;{n(CACHE_CLEAN_INVALIDATE)}'
            'mov r0,r8;mov r1,r11;'
            'pop_sn_w:ldr r2,[r0],#4;ldr r3,[r9],#4;cmp r2,r3;bne pop_blit;subs r1,#1;bne pop_sn_w;'
            'ldr r0,[sp,#20];add r8,r8,r0;subs r10,#1;bne pop_sn_row;'
            'b pop_out;'
            'pop_blit:')
    return (
        'plut_draw_popup:push {r4-r11,lr};sub sp,#32;'
        'mov r4,r0;'
        f'cmp r4,#{POP_DONE};bne pop_keep;'
        f'{c("r0", popup_state)}{c("r1", MS_CLOCK)}ldr r1,[r1];str r1,[r0,#4];movs r1,#0;str r1,[r0,#12];b pop_out;'
        # Effect work takes the box over from a notice.
        f'pop_keep:cmp r4,#{POP_KEEP};beq pop_kept;' +
        (f'cmp r4,#{POP_NOTICE};bne pop_new;movs r4,#0;b pop_go;pop_new:cmp r4,#0;bne pop_go;'
         f'{c("r0", popup_state)}ldr r1,[r0,#{P_NOTICE}];cmp r1,#2;bne pop_go;'
         f'{c("r1", MS_CLOCK)}ldr r1,[r1];ldr r2,[r0,#{P_NOTICE_MS}];str r1,[r0,#{P_NOTICE_MS}];subs r1,r1,r2;'
         f'movw r2,#{NOTICE_SEEN_MS};cmp r1,r2;ite lo;movlo r1,#1;movhs r1,#0;str r1,[r0,#{P_NOTICE}];' if notice else '') +
        'b pop_go;pop_kept:'
        # A notice is kept up by the tick alone (it knows the page), not by some image's rows.
        + (f'{c("r0", popup_state)}ldr r1,[r0,#{P_NOTICE}];cmp r1,#2;beq pop_out;' if notice else '') +
        f'{c("r0", popup_state)}ldr r1,[r0,#0];cmp r1,#0;beq pop_out;'
        f'{c("r2", MS_CLOCK)}ldr r2,[r2];ldr r1,[r0,#16];subs r1,r2,r1;cmp r1,#{POPUP_CHECK_MS};blo pop_out;'
        'str r2,[r0,#16];movs r4,#0;'
        'pop_go:'
        f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq pop_ph_ok;cmp r0,#2;bne pop_out;'
        'pop_ph_ok:'
        f'{c("r0", LCD_OVERLAY_EN)}ldr r1,[r0];tst r1,#1;beq pop_out;'
        f'{c("r0", LCD_COLOR_STRIDE)}ldr r1,[r0];cmp r1,#0x5a0;bne pop_out;'
        f'{c("r0", LCD_ALPHA_STRIDE)}ldr r1,[r0];cmp r1,#0x2d0;bne pop_out;'
        f'{c("r0", LCD_COLOR_ADDR)}ldr r6,[r0];{c("r2", LCD_VRAM_LO)}cmp r6,r2;blo pop_out;'
        f'{c("r0", LCD_ALPHA_ADDR)}ldr r7,[r0];cmp r7,r2;blo pop_out;'
        'cmp r4,#0;beq pop_paint;'

        # Clear mode: clear live alpha bank + any recorded ping-pong banks in banks_addr.
        'mov r0,r7;bl pop_clear_alpha;'
        f'{c("r4", banks_addr)}'
        'ldr r0,[r4,#0];cmp r0,#0;beq pop_clr_b1;cmp r0,r7;beq pop_clr_b1;'
        'bl pop_clear_alpha;'
        'pop_clr_b1:ldr r0,[r4,#4];cmp r0,#0;beq pop_clr_done;cmp r0,r7;beq pop_clr_done;'
        'ldr r1,[r4,#0];cmp r0,r1;beq pop_clr_done;'
        'bl pop_clear_alpha;'
        'pop_clr_done:movs r0,#0;str r0,[r4,#0];str r0,[r4,#4];'
        f'{c("r1", popup_state)}str r0,[r1,#8];str r0,[r1,#12];dsb sy;b pop_out;'

        # Helper: pop_clear_alpha(r0=alpha_base) -> zeroes landscape 384x88 or portrait 88x384 alpha + CACHE_CLEAN.
        'pop_clear_alpha:push {r4-r7,lr};'
        f'{c("r1", popup_state)}ldr r1,[r1,#8];cmp r1,#2;beq pop_ca_port;'
        f'{c("r1", POP_Y * 0x2d0 + POP_X)}add r4,r0,r1;movs r5,#{POP_H};'
        f'pop_ca_row:mov r1,r4;movs r2,#{POP_W // 4};movs r0,#0;'
        'pop_ca_col:str r0,[r1],#4;subs r2,#1;bne pop_ca_col;'
        f'mov r0,r4;movw r1,#{POP_W};{n(CACHE_CLEAN)}'
        'add r4,r4,#0x2d0;subs r5,#1;bne pop_ca_row;'
        'pop {r4-r7,pc};'
        f'pop_ca_port:{c("r1", POP_P_Y * 0x2d0 + POP_P_X)}add r4,r0,r1;movw r5,#{POP_P_H};'
        f'pop_cap_row:mov r1,r4;movs r2,#{POP_P_W // 4};movs r0,#0;'
        'pop_cap_col:str r0,[r1],#4;subs r2,#1;bne pop_cap_col;'
        f'mov r0,r4;movs r1,#{POP_P_W};{n(CACHE_CLEAN)}'
        'add r4,r4,#0x2d0;subs r5,#1;bne pop_cap_row;'
        'pop {r4-r7,pc};'

        # Paint mode: check orientation, clear old box if shape changed, then record alpha_base.
        f'pop_paint:{ori_check}{pick}'
        'movs r4,#1;cmp r5,#0;it ne;movne r4,#2;'
        # r9 = 1: already shown in this shape, so the sentinels may say the blit can be skipped.
        f'{c("r0", popup_state)}movs r9,#0;ldr r1,[r0,#0];cmp r1,#1;bne pop_fresh;'
        'ldr r1,[r0,#8];cmp r1,r4;bne pop_fresh;mov r9,#1;pop_fresh:'
        'ldr r1,[r0,#8];cmp r1,#0;beq pop_shape_ok;cmp r1,r4;beq pop_shape_ok;'
        # Orientation changed while popup was up: erase old shape from live + recorded banks first.
        'mov r0,r7;bl pop_clear_alpha;'
        f'{c("r8", banks_addr)}ldr r0,[r8,#0];cmp r0,#0;beq pop_sc_b1;cmp r0,r7;beq pop_sc_b1;bl pop_clear_alpha;'
        'pop_sc_b1:ldr r0,[r8,#4];cmp r0,#0;beq pop_shape_ok;cmp r0,r7;beq pop_shape_ok;bl pop_clear_alpha;'
        f'pop_shape_ok:{c("r0", popup_state)}movs r1,#1;str r1,[r0,#0];{c("r1", MS_CLOCK)}ldr r1,[r1];str r1,[r0,#4];str r4,[r0,#8];movs r1,#1;str r1,[r0,#12];'
        f'{c("r0", banks_addr)}'
        'ldr r1,[r0,#0];cmp r1,#0;beq pop_rec0;cmp r1,r7;beq pop_rec_ok;'
        'str r7,[r0,#4];b pop_rec_ok;'
        'pop_rec0:str r7,[r0,#0];'
        f'pop_rec_ok:{sentinel_check}cmp r5,#0;bne pop_paint_port;'

        # Landscape blit: 384x88 4-bit indexed sprite 1:1 (192 pixel pairs per row) + CACHE_CLEAN each row.
        f'{c("r0", POP_Y * 0x5a0 + POP_X * 2)}add r6,r6,r0;'
        f'{c("r0", POP_Y * 0x2d0 + POP_X)}add r7,r7,r0;'
        f'{c("r5", bitmap_addr)}{pick_sprite("r5", "r0")}movs r8,#{POP_H};'
        f'pop_row:mov r9,r6;mov r10,r7;movs r11,#{POP_W // 2};{c("r12", palette_addr)}'
        'pop_pair:ldrb r0,[r5],#1;cmp r0,#0;beq pop_skip;'
        'and r1,r0,#15;ldr r2,[r12,r1,lsl #2];'
        'lsrs r1,r0,#4;ldr r3,[r12,r1,lsl #2];'
        'uxtb r0,r2;'
        'uxtb r1,r3;orr r0,r0,r1,lsl #8;'
        'ubfx r1,r2,#8,#8;ubfx r4,r3,#8,#8;add r1,r1,r4;lsrs r1,r1,#1;orr r0,r0,r1,lsl #16;'
        'ubfx r1,r2,#16,#8;ubfx r4,r3,#16,#8;add r1,r1,r4;lsrs r1,r1,#1;orr r0,r0,r1,lsl #24;'
        'str r0,[r9],#4;'
        'lsrs r1,r2,#24;lsrs r4,r3,#24;orr r1,r1,r4,lsl #8;strh r1,[r10],#2;b pop_next;'
        'pop_skip:adds r9,#4;adds r10,#2;'
        'pop_next:subs r11,#1;bne pop_pair;'
        f'mov r0,r6;movw r1,#{POP_W * 2};{n(CACHE_CLEAN)}'
        f'mov r0,r7;movw r1,#{POP_W};{n(CACHE_CLEAN)}'
        'add r6,r6,#0x5a0;add r7,r7,#0x2d0;'
        'subs r8,#1;bne pop_row;'
        'dsb sy;b pop_out;'

        # Portrait blit: 88x384 at (316, 48). r5 = 2 (90 deg CW) or 1 (270 deg CCW).
        f'pop_paint_port:{c("r0", POP_P_Y * 0x5a0 + POP_P_X * 2)}add r6,r6,r0;'
        f'{c("r0", POP_P_Y * 0x2d0 + POP_P_X)}add r7,r7,r0;'
        'cmp r5,#2;bne pop_p_270;'
        f'{c("r0", bitmap_addr)}{pick_sprite("r0", "r1")}str r0,[sp,#0];movs r0,#{POP_W // 2};str r0,[sp,#4];'
        f'movw r0,#{POP_W - 1};str r0,[sp,#8];mvn r0,#0;str r0,[sp,#12];b pop_p_go;'
        f'pop_p_270:{c("r0", bitmap_addr + (POP_H - 1) * (POP_W // 2))}{pick_sprite("r0", "r1")}str r0,[sp,#0];'
        f'mvn r0,#{POP_W // 2 - 1};str r0,[sp,#4];'
        'movs r0,#0;str r0,[sp,#8];movs r0,#1;str r0,[sp,#12];'
        f'pop_p_go:movw r8,#{POP_P_H};'
        'pop_p_row:ldr r0,[sp,#8];lsrs r1,r0,#1;ldr r5,[sp,#0];add r5,r5,r1;'
        'and r1,r0,#1;lsls r1,r1,#2;str r1,[sp,#16];'
        'ldr r1,[sp,#12];add r0,r0,r1;str r0,[sp,#8];'
        f'ldr r4,[sp,#4];mov r9,r6;mov r10,r7;movs r11,#{POP_P_W // 2};{c("r12", palette_addr)}'
        'pop_p_pair:ldrb r0,[r5];add r5,r5,r4;ldrb r1,[r5];add r5,r5,r4;'
        'ldr r2,[sp,#16];lsrs r0,r0,r2;and r0,r0,#15;lsrs r1,r1,r2;and r1,r1,#15;'
        'orr r2,r0,r1;cmp r2,#0;beq pop_p_skip;'
        'ldr r2,[r12,r0,lsl #2];ldr r3,[r12,r1,lsl #2];'
        'uxtb r0,r2;uxtb r1,r3;orr r0,r0,r1,lsl #8;'
        'ubfx r1,r2,#8,#8;ubfx lr,r3,#8,#8;add r1,r1,lr;lsrs r1,r1,#1;orr r0,r0,r1,lsl #16;'
        'ubfx r1,r2,#16,#8;ubfx lr,r3,#16,#8;add r1,r1,lr;lsrs r1,r1,#1;orr r0,r0,r1,lsl #24;'
        'str r0,[r9],#4;'
        'lsrs r1,r2,#24;lsrs lr,r3,#24;orr r1,r1,lr,lsl #8;strh r1,[r10],#2;b pop_p_next;'
        'pop_p_skip:adds r9,#4;adds r10,#2;'
        'pop_p_next:subs r11,#1;bne pop_p_pair;'
        f'mov r0,r6;movs r1,#{POP_P_W * 2};{n(CACHE_CLEAN)}'
        f'mov r0,r7;movs r1,#{POP_P_W};{n(CACHE_CLEAN)}'
        'add r6,r6,#0x5a0;add r7,r7,#0x2d0;'
        'subs r8,#1;bne pop_p_row;'
        'dsb sy;'
        'pop_out:add sp,#32;pop {r4-r11,pc};'

        # plut_popup_tick(): erase the dialog once it is shown and nothing stamped for
        # POPUP_HOLD_MS. Called from the live-view MIPU gate and the overlay draw callback.
        # Guard DISP1 MMIO (0x20146110) with VG_UI_PHASE in {1, 2} so standby/early wake
        # cannot bus-hang when display clocks are gated.
        # P_TICK lets one caller at a time through. An erase the overlay refused is tried again, but
        # not over another page that may hold the box's pixels by then.
        'plut_popup_tick:push {r4-r6,lr};'
        f'{c("r4", popup_state)}ldr r0,[r4,#0];ldr r1,[r4,#{P_NOTICE}];orrs r0,r0,r1;beq pt_out;'
        f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq pt_ph_ok;cmp r0,#2;bne pt_out;'
        f'pt_ph_ok:add r1,r4,#{P_TICK};ldrex r0,[r1];cmp r0,#0;bne pt_clrex;'
        'movs r0,#1;strex r2,r0,[r1];cmp r2,#0;bne pt_out;dmb sy;'
        + ('' if not notice else
           f'ldr r1,[r4,#{P_NOTICE}];cmp r1,#0;beq pt_plain;'
           f'{c("r6", MS_CLOCK)}ldr r6,[r6];ldr r5,[r4,#{P_NOTICE_MS}];subs r0,r6,r5;cmp r1,#2;beq pt_nt_on;'
           # Asked for: the wait starts when the shot's own dialog is gone.
           f'ldr r1,[r4,#0];cmp r1,#0;beq pt_nt_wait;str r6,[r4,#{P_NOTICE_MS}];b pt_plain;'
           f'pt_nt_wait:movw r1,#{NOTICE_WAIT_MS};cmp r0,r1;bhi pt_nt_drop;{on_view}'
           f'str r6,[r4,#{P_NOTICE_MS}];movs r1,#2;str r1,[r4,#{P_NOTICE}];movs r0,#{POP_NOTICE};bl plut_draw_popup;'
           # A paint the overlay refused: still asked for, since the same time.
           f'ldr r0,[r4,#0];cmp r0,#0;bne pt_unlock;str r5,[r4,#{P_NOTICE_MS}];movs r0,#1;str r0,[r4,#{P_NOTICE}];b pt_unlock;'
           # On screen. Another page over the live view: hands off until the view is back.
           f'pt_nt_on:ldr r1,[r4,#0];cmp r1,#0;beq pt_nt_drop;{on_view}movw r1,#{NOTICE_MS};cmp r0,r1;bhs pt_erase;'
           f'movs r0,#{POP_NOTICE};bl plut_draw_popup;b pt_unlock;'
           f'pt_nt_drop:movs r0,#0;str r0,[r4,#{P_NOTICE}];b pt_unlock;pt_plain:') +
        f'ldr r0,[r4,#0];cmp r0,#0;beq pt_unlock;cmp r0,#2;bne pt_first;{on_view}pt_first:'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];ldr r1,[r4,#4];subs r0,r0,r1;'
        f'movw r1,#{POPUP_HOLD_MS};ldr r2,[r4,#12];cbz r2,pt_cmp;movw r1,#{POPUP_WORK_TIMEOUT_MS};'
        'pt_cmp:cmp r0,r1;blo pt_unlock;'
        f'pt_erase:movs r0,#0;str r0,[r4,#0];dmb sy;movs r0,#{POP_CLEAR};bl plut_draw_popup;'
        'ldr r0,[r4,#8];cmp r0,#0;beq pt_erased;movs r0,#2;str r0,[r4,#0];b pt_unlock;'
        f'pt_erased:ldr r0,[r4,#{P_NOTICE}];cmp r0,#2;bne pt_unlock;movs r0,#0;str r0,[r4,#{P_NOTICE}];'
        f'pt_unlock:dmb sy;movs r0,#0;str r0,[r4,#{P_TICK}];b pt_out;'
        'pt_clrex:clrex;'
        'pt_out:pop {r4-r6,pc};'
    )


def _check_pages_asm():
    """plut_check_pages(r0=begin, r1=end, r2=first_par_ptr) -> 0/1/2/0x100/0x200."""
    return (
        'plut_check_pages:push {r4-r9,lr};'
        'mov r4,r0;mov r5,r1;mov r6,r2;'
        'mrs r0,cpsr;and r0,r0,#31;cmp r0,#0x13;beq cp_priv;cmp r0,#0x1f;bne cp_bad_mode;'
        'cp_priv:mrc p15,#0,r0,c1,c0,#0;tst r0,#1;beq cp_bad_mode;'
        'mrc p15,#0,r0,c2,c0,#2;tst r0,#0x80000000;bne cp_bad_mode;'
        'bic r7,r4,#0xff0;bic r7,r7,#0x00f;movs r8,#1;mov r9,r7;'
        'cp_loop:cmp r7,r5;bhs cp_done;'
        'mrs r3,cpsr;cpsid i;'
        'mcr p15,#0,r7,c7,c8,#1;isb;mrc p15,#0,r0,c7,c4,#0;'
        'tst r3,#0x80;bne cp_keep_i;cpsie i;cp_keep_i:'
        'cmp r6,#0;beq cp_no_store;cmp r7,r9;bne cp_no_store;str r0,[r6];'
        'cp_no_store:tst r0,#1;bne cp_bad_trans;'
        'tst r0,#2;bne cp_super;'
        'bic r1,r0,#0xff0;bic r1,r1,#0x00f;b cp_pa;'
        'cp_super:and r1,r0,#0xff000000;bic r2,r7,#0xff000000;bic r2,r2,#0x00000ff0;bic r2,r2,#0xf;orr r1,r1,r2;'
        'cp_pa:cmp r1,r7;bne cp_bad_trans;'
        'ubfx r1,r0,#4,#3;cmp r1,#1;beq cp_bad_mem;cmp r1,#3;beq cp_bad_mem;'
        'ubfx r2,r0,#2,#2;orr r1,r1,r2;cmp r1,#0;it ne;movne r8,#2;'
        # Supersection (PAR bit 1): all 16 MiB share the same PA and attributes; skip to next 16 MiB boundary.
        'tst r0,#2;beq cp_step_4k;'
        'and r7,r7,#0xff000000;add r7,r7,#0x01000000;b cp_loop;'
        'cp_step_4k:add r7,r7,#0x1000;b cp_loop;'
        'cp_done:mov r0,r8;pop {r4-r9,pc};'
        'cp_bad_mode:movs r0,#0;pop {r4-r9,pc};'
        'cp_bad_trans:movw r0,#0x100;pop {r4-r9,pc};'
        'cp_bad_mem:movw r0,#0x200;pop {r4-r9,pc};'

        # plut_cache_range(r0=addr, r1=bytes, r2=cache_fn_thumb): maintain cache in 256 KiB chunks (< 0x45000).
        'plut_cache_range:push {r4-r6,lr};'
        'mov r4,r0;mov r5,r1;mov r6,r2;'
        'cr_loop:cmp r5,#0;beq cr_done;'
        f'mov r0,r4;{c("r1", LOAD_CHUNK)}cmp r5,r1;it lo;movlo r1,r5;'
        'add r4,r4,r1;subs r5,r5,r1;blx r6;b cr_loop;'
        'cr_done:pop {r4-r6,pc};'
    )


def kernels_asm():
    """The DLTP kernels: plut_apply_nv16 (plut_kcall index 0) and plut_apply_nv12 (1), in place."""
    return _apply_nv16_asm() + _apply_nv12_asm()


def _reg(r):
    return {'r12': 12, 'lr': 14}.get(r) if r in ('r12', 'lr') else int(r[1:])


def _uxtab(rd, rn, rm, ror=0):
    """UXTAB rd, rn, rm[, ROR #n] (n in 0, 8, 16, 24) as raw Thumb-2."""
    hw1 = 0xFA50 | _reg(rn)
    hw2 = 0xF080 | _reg(rd) << 8 | ((ror // 8) << 4) | _reg(rm)
    return f'.hword {hw1:#06x};.hword {hw2:#06x};'


def _uxtab16(rd, rn, rm, ror=0):
    """UXTAB16 rd, rn, rm[, ROR #n] (rn=None: UXTB16) as raw Thumb-2: keystone's Thumb mode
    has no DSP instructions. The lanes take bytes 0 and 2 of rm rotated right by n."""
    hw1 = 0xFA30 | (15 if rn is None else _reg(rn))
    hw2 = 0xF080 | _reg(rd) << 8 | ((ror // 8) << 4) | _reg(rm)
    return f'.hword {hw1:#06x};.hword {hw2:#06x};'


def _uhsub8(rd, rn, rm):
    """UHSUB8 rd, rn, rm (unsigned halving subtract per byte: floor((rn - rm) / 2)) as raw Thumb-2."""
    return f'.hword {0xFAC0 | _reg(rn):#06x};.hword {0xF060 | _reg(rd) << 8 | _reg(rm):#06x};'


def _uhadd8(rd, rn, rm):
    """UHADD8 rd, rn, rm (unsigned halving add per byte: floor((rn + rm) / 2)) as raw Thumb-2."""
    return f'.hword {0xFA80 | _reg(rn):#06x};.hword {0xF060 | _reg(rd) << 8 | _reg(rm):#06x};'


def _usub8(rd, rn, rm):
    """USUB8 rd, rn, rm (unsigned bytewise subtract) as raw Thumb-2."""
    return f'.hword {0xFAC0 | _reg(rn):#06x};.hword {0xF040 | _reg(rd) << 8 | _reg(rm):#06x};'


def _shadd8(rd, rn, rm):
    """SHADD8 rd, rn, rm (signed halving add per byte: floor((rn + rm) / 2)) as raw Thumb-2."""
    return f'.hword {0xFA80 | _reg(rn):#06x};.hword {0xF020 | _reg(rd) << 8 | _reg(rm):#06x};'


def _pkh(rd, rn, rm, top=False):
    """PKHBT rd, rn, rm, LSL #16 (rn[15:0] | rm[15:0] << 16) or, top, PKHTB rd, rn, rm, ASR #16
    (rn[31:16] << 16 | rm[31:16]) as raw Thumb-2."""
    return f'.hword {0xEAC0 | _reg(rn):#06x};.hword {0x4000 | _reg(rd) << 8 | (0x20 if top else 0) | _reg(rm):#06x};'


def _smulw(rd, rn, rm, top=False):
    """SMULWB (top: SMULWT) rd, rn, rm: (rn * signed rm[15:0] (top: rm[31:16])) >> 16, raw Thumb-2."""
    return f'.hword {0xFB30 | _reg(rn):#06x};.hword {0xF000 | _reg(rd) << 8 | (0x10 if top else 0) | _reg(rm):#06x};'


def _half(dst, a, b):
    """dst = (a + b + 1) >> 1 per byte (exact via a - floor((a - b) / 2)); clobbers r12."""
    return _uhsub8('r12', a, b) + _usub8(dst, a, 'r12')


def _q16_base(reg):
    """reg (the pool) += Q16_BASE_OFFSET: the kernels' table base, signed Cr 0."""
    return f'add.w {reg},{reg},#{Q16_BASE_OFFSET & 0xFF000000};add.w {reg},{reg},#{Q16_BASE_OFFSET & 0xFFFFFF};'


def _blend_out(val, ptr, strength, orig, tmp, zero):
    """str val (LUT result) to [ptr], post-incremented, blended at strength 1..3 (75 / 50 / 25 %)
    with the original word there, bit-exact; orig / tmp scratch, zero holds 0 (strength 1, 3)."""
    if strength == 0:
        return f'str {val},[{ptr}],#4;'
    if strength == 2:
        mix = _uhsub8(tmp, orig, val) + _usub8(orig, orig, tmp)
    elif strength == 1:
        mix = _uhsub8(tmp, val, orig) + _shadd8(tmp, tmp, zero) + _usub8(orig, val, tmp)
    else:
        mix = _uhsub8(tmp, orig, val) + _shadd8(tmp, tmp, zero) + _usub8(orig, orig, tmp)
    return f'ldr {orig},[{ptr}];' + mix + f'str {orig},[{ptr}],#4;'


def _apply_nv16_asm():
    """plut_apply_nv16(r0 = desc {yb, cb, w, h, ys, cs, pool, cached, ..., strength @44}): the
    DLTP NV16 kernel, in place on the planes, every strength bit-exact.

    Per 4 pixels (Y word, UV word): SMULWB / SMULWT of Q16_K by the two UV halfwords give the two
    pairs' rows (256 Cb + Cb / 8 + 65568 signed Cr, the Q16 layout), UXTAB adds each Y; the four
    entries [Y, x, ~Cb, ~Cr] become one Y word (BFI + PKHBT) and, through UHADD8 of each pair and
    one PKHTB + MVN, the UV word: ~((~a + ~b) >> 1) == (a + b + 1) >> 1 per byte. Two groups of
    4 pixels alternate (ga, gb) so a group's table loads issue before the other's arithmetic.
    r11 = Q16_K, lr = groups left, r8 = pool + Q16_BASE_OFFSET.

    At 100 % with word-aligned planes and pitches (the camera's main image) rows take the fast
    path instead (_nv16_fast_asm): 8 pixels a group from one LDRD of Y and one of UV, written
    back with STRD, 8 groups a loop pass.

    Stack (64 B): [0]=ys, [4]=cs, [8]=tile width, [12]=rows left, [16]=y_row, [20]=uv_row,
    [24]=total rows, [28]=strength, [32]=Y base, [36]=UV base, [40]=width, [44]=tile column,
    [48]=fast path (1, 2 with PLD), [52]=fast path passes left / row end, [56] / [60]=Y / UV step
    from a tile row's end to the next row's start (fast tile loop)
    """
    pfx = 'nv16'

    def prep(regs, off):
        b0, b1, b2, b3 = regs
        return (f'ldr r12,[r4,#{off}];ldr {b0},[r5,#{off}];'
                + _smulw(b2, 'r11', b0, True) + _smulw(b0, 'r11', b0)
                + _uxtab(b1, b0, 'r12', 8) + _uxtab(b0, b0, 'r12', 0)
                + _uxtab(b3, b2, 'r12', 24) + _uxtab(b2, b2, 'r12', 16))

    def step(cur, nxt, strength, prep_next=True):
        a0, a1, a2, a3 = cur
        return (
            f'ldr {a0},[r8,{a0},lsl #2];ldr {a1},[r8,{a1},lsl #2];'
            f'ldr {a2},[r8,{a2},lsl #2];ldr {a3},[r8,{a3},lsl #2];'
            + (prep(nxt, 4) if prep_next else '')
            # Byte 1 is the pad: the BFIs leave bytes 2, 3 (the inverted chroma) to the UHADD8s.
            + f'bfi {a0},{a1},#8,#8;bfi {a2},{a3},#8,#8;'
            + _uhadd8('r12', a0, a1) + _uhadd8(a1, a2, a3)
            + _pkh(a0, a0, a2) + _pkh(a3, a1, 'r12', top=True) + f'mvn {a3},{a3};'
            + ('' if strength in (0, 2) else f'movs {a2},#0;')
            + _blend_out(a0, 'r4', strength, a1, 'r12', a2)
            + _blend_out(a3, 'r5', strength, a1, 'r12', a2)
        )

    ga, gb = ('r0', 'r1', 'r2', 'r3'), ('r6', 'r7', 'r9', 'r10')
    loops = ''.join(
        f'{pfx}_s{k}:'
        + step(ga, gb, k) + step(gb, ga, k)
        + f'subs lr,lr,#1;bne {pfx}_s{k};'
        + step(ga, gb, k, False)
        + f'b {pfx}_tail_chk;'
        for k in (0, 2, 1, 3)
    )
    return (
        f'plut_apply_nv16:push {{r4-r11,lr}};sub sp,#64;'
        'ldr r4,[r0,#0];ldr r5,[r0,#4];str r4,[sp,#32];str r5,[sp,#36];'
        'ldr r1,[r0,#8];str r1,[sp,#40];'
        'ldr r1,[r0,#12];str r1,[sp,#24];'
        'ldr r1,[r0,#16];str r1,[sp,#0];'
        'ldr r1,[r0,#20];str r1,[sp,#4];'
        'ldr r1,[r0,#44];uxtb r2,r1;str r2,[sp,#28];'
        # Fast path: 100 % and every row start word-aligned (LDRD / STRD need it); 2 = with PLD
        # (bit 8 of the strength word, KERNEL_PLD).
        f'movs r2,#0;tst r1,#0xFF;bne {pfx}_nf;ubfx r12,r1,#8,#1;ldr r1,[r0,#0];ldr r3,[r0,#4];orrs r1,r1,r3;'
        f'ldr r3,[r0,#16];orrs r1,r1,r3;ldr r3,[r0,#20];orrs r1,r1,r3;tst r1,#3;bne {pfx}_nf;adds r2,r12,#1;'
        f'{pfx}_nf:str r2,[sp,#48];'
        f'ldr r8,[r0,#24];{_q16_base("r8")}movs r1,#0;str r1,[sp,#44];'
        f'movw r11,#{Q16_K & 0xFFFF};movt r11,#{Q16_K >> 16};'
        + (_rect_kernel(pipeline.LUT_RECT_ROWS_PER_LOOP) if pipeline.LUT_RECT_ROWS_PER_LOOP else '') +
        f'ldr r1,[sp,#24];cmp r1,#512;blo {pfx}_tile;'
        'movs r0,#0;bl plut_draw_popup;'
        # 2D tiles: 128 columns while a strip is at most 64 rows, else 516.
        f'{pfx}_tile:ldr r0,[sp,#44];ldr r1,[sp,#40];cmp r0,r1;bhs {pfx}_done;'
        f'sub r1,r1,r0;ldr r2,[sp,#24];cmp r2,#64;bhi {pfx}_tw_big;'
        f'cmp r1,#128;it hi;movhi r1,#128;b {pfx}_tw_ok;'
        f'{pfx}_tw_big:movw r3,#516;cmp r1,r3;it hi;movhi r1,r3;'
        f'{pfx}_tw_ok:str r1,[sp,#8];ldr r4,[sp,#32];add r4,r4,r0;ldr r5,[sp,#36];add r5,r5,r0;'
        'str r2,[sp,#12];'
        f'{pfx}_row:ldr r7,[sp,#12];cmp r7,#0;beq {pfx}_tile_next;'
        f'tst r7,#{POPUP_REPAINT_ROWS - 1};bne {pfx}_np;ldr r1,[sp,#24];cmp r1,#512;blo {pfx}_np;'
        f'movs r0,#{POP_KEEP};bl plut_draw_popup;'
        f'{pfx}_np:'
        # Groups of 4 pixels: (w - 4) / 8 loop passes of two, one more group, then pairs.
        f'str r4,[sp,#16];str r5,[sp,#20];ldr r0,[sp,#48];cmp r0,#0;bne.w {pfx}_fr;'
        f'ldr lr,[sp,#8];cmp lr,#12;blo {pfx}_tail;'
        'sub lr,lr,#4;lsr lr,lr,#3;' + prep(ga, 0) +
        f'ldr r12,[sp,#28];cmp r12,#0;beq {pfx}_s0;cmp r12,#2;beq {pfx}_s2;cmp r12,#1;beq {pfx}_s1;b {pfx}_s3;'
        + loops + _nv16_fast_asm(pfx) +
        f'{pfx}_tail_chk:ldr r9,[sp,#8];ldr r0,[sp,#16];sub r0,r4,r0;subs r9,r9,r0;beq {pfx}_row_end;b {pfx}_col;'
        f'{pfx}_tail:ldr r9,[sp,#8];'
        # A pixel pair: r1 = Y0 | Y1 << 8 | Cb << 16 | Cr << 24.
        f'{pfx}_col:cmp r9,#0;beq {pfx}_row_end;'
        'ldrb r0,[r4,#0];ldrb r1,[r4,#1];ldrh r2,[r5,#0];' + _smulw('r2', 'r11', 'r2') +
        'add r0,r0,r2;ldr r0,[r8,r0,lsl #2];add r1,r1,r2;ldr r3,[r8,r1,lsl #2];'
        + _uhadd8('r1', 'r0', 'r3') + 'mvn r1,r1;bfi r1,r0,#0,#8;bfi r1,r3,#8,#8;'
        f'ldr r2,[sp,#28];cbz r2,{pfx}_twb;'
        'ldrh r0,[r4];ldrh r3,[r5];orr r0,r0,r3,lsl #16;'
        'bl plut_blend_word;mov r1,r0;'
        f'{pfx}_twb:strh r1,[r4],#2;lsrs r1,r1,#16;strh r1,[r5],#2;'
        f'subs r9,#2;b {pfx}_col;'
        f'{pfx}_row_end:ldr r4,[sp,#16];ldr r5,[sp,#20];'
        'ldr r0,[sp,#0];add r4,r4,r0;ldr r0,[sp,#4];add r5,r5,r0;'
        f'ldr r7,[sp,#12];subs r7,#1;str r7,[sp,#12];b {pfx}_row;'
        f'{pfx}_tile_next:ldr r0,[sp,#44];ldr r1,[sp,#8];add r0,r0,r1;str r0,[sp,#44];b {pfx}_tile;'
        f'{pfx}_done:ldr r1,[sp,#24];cmp r1,#512;blo {pfx}_exit;'
        f'movs r0,#{POP_DONE};bl plut_draw_popup;'
        f'{pfx}_exit:add sp,#64;pop {{r4-r11,pc}};'
    )


def _nv16_group(off, post=False):
    """8 NV16 pixels at 100 %: Y bytes [r4 + off, +8), UV [r5 + off, +8), in place (post: off is
    0 and the stores advance r4 and r5 by 64, a pass's first group).

    One LDRD each brings 8 Y and 4 UV pairs; SMULWB / SMULWT give the 4 pairs' Q16 rows and 8
    UXTABs the 8 entry indices, whose 8 table loads all issue before the first use. Each half
    (4 pixels) then packs like the 4-pixel loop: BFI the odd Y into byte 1 (the entries' pad),
    UHADD8 the pair (the BFI leaves the inverted chroma bytes 2 and 3 alone), PKHBT the Y word,
    PKHTB + MVN the UV word. r11 = Q16_K, r8 = table base; r0-r3, r6, r7, r9, r10, r12, lr scratch.
    """
    store = ('strd r0,r1,[r4],#64;strd r2,r3,[r5],#64;' if post
             else f'strd r0,r1,[r4,#{off}];strd r2,r3,[r5,#{off}];')
    return (
        f'ldrd r0,r1,[r4,#{off}];ldrd r2,r3,[r5,#{off}];'
        + _smulw('r6', 'r11', 'r2', True) + _smulw('r2', 'r11', 'r2')
        + _smulw('r7', 'r11', 'r3', True) + _smulw('r3', 'r11', 'r3')
        + _uxtab('r9', 'r2', 'r0', 8) + _uxtab('r2', 'r2', 'r0', 0)
        + _uxtab('r10', 'r6', 'r0', 24) + _uxtab('r6', 'r6', 'r0', 16)
        + _uxtab('r12', 'r3', 'r1', 8) + _uxtab('r3', 'r3', 'r1', 0)
        + _uxtab('lr', 'r7', 'r1', 24) + _uxtab('r7', 'r7', 'r1', 16)
        + ''.join(f'ldr {r},[r8,{r},lsl #2];' for r in ('r2', 'r9', 'r6', 'r10', 'r3', 'r12', 'r7', 'lr'))
        + 'bfi r2,r9,#8,#8;' + _uhadd8('r9', 'r2', 'r9') + 'bfi r6,r10,#8,#8;' + _uhadd8('r10', 'r6', 'r10')
        + 'bfi r3,r12,#8,#8;' + _uhadd8('r12', 'r3', 'r12') + 'bfi r7,lr,#8,#8;' + _uhadd8('lr', 'r7', 'lr')
        + _pkh('r0', 'r2', 'r6') + _pkh('r1', 'r3', 'r7')
        + _pkh('r2', 'r10', 'r9', top=True) + _pkh('r3', 'lr', 'r12', top=True)
        + 'mvn r2,r2;mvn r3,r3;' + store
    )


def _nv16_pass(pld):
    """64 pixels at r4 / r5, which end 64 bytes further on. pld: first prefetch the same 64 bytes
    of the next row of both planes ([sp,#0] / [sp,#4] are the pitches): rows go down a tile, so
    the line is in L1 by the time the next row reaches it."""
    return (('ldr r0,[sp,#0];pld [r4,r0];ldr r0,[sp,#4];pld [r5,r0];' if pld else '')
            + _nv16_group(0, post=True) + ''.join(_nv16_group(8 * k - 64) for k in range(1, 8)))


def _rect_kernel(unroll):
    """Experimental 29 columns of 64x64, alternating down/up. r4/r5 finish
    each pass at x+64, so at a turn only the pitch changes sign. PLD stays
    inside this task, including the final row. Reuse the existing pixel math.
    """
    if unroll not in (1, 2):
        raise ValueError('Expected 1 or 2 rows per rectangle loop')
    row = _nv16_pass(False)
    return (
        'ldr r0,[sp,#48];cmp r0,#2;bne.w rect_skip;ldr r0,[sp,#40];cmp r0,#1856;bne.w rect_skip;'
        'ldr r0,[sp,#24];cmp r0,#64;bne.w rect_skip;ldr r0,[sp,#0];cmp r0,#5568;bne.w rect_skip;'
        'ldr r1,[sp,#4];cmp r1,r0;bne.w rect_skip;movs r1,#29;str r1,[sp,#8];'
        f'rect_col:str r0,[sp,#56];subs r0,#64;str r0,[sp,#60];movs r0,#{64 // unroll};str r0,[sp,#12];'
        'rect_rows:'
        + ''.join(
            ('ldr r0,[sp,#12];cmp r0,#1;beq rect_last;' if i == unroll-1 else '') +
            'ldr r0,[sp,#56];pld [r4,r0];pld [r5,r0];'
            + ('rect_last:' if i == unroll-1 else '') + row +
            ('ldr r0,[sp,#60];add r4,r0;add r5,r0;' if i != unroll-1 else '')
            for i in range(unroll)) +
        'ldr r0,[sp,#12];subs r0,#1;str r0,[sp,#12];beq rect_turn;'
        'ldr r0,[sp,#60];add r4,r0;add r5,r0;b.w rect_rows;'
        'rect_turn:ldr r1,[sp,#8];subs r1,#1;str r1,[sp,#8];beq.w nv16_exit;'
        'ldr r0,[sp,#56];rsbs r0,r0,#0;b.w rect_col;rect_skip:'
    )


def _nv16_fast_asm(pfx):
    """NV16 at 100 %, word-aligned rows ([sp,#48] = 1, or 2 with PLD), entered per row of a tile.

    A tile of a strip (< 512 rows: no popup repaint) whose width is a multiple of 64 runs all its
    remaining rows here ({pfx}_ft0 / _ft1, with PLD): per row only the passes and the step to the
    next row ([sp,#56] / [sp,#60] = pitch - tile width). Otherwise one row: passes of 64 pixels,
    single groups, then the last (< 8) pixels by pairs ({pfx}_col)."""
    def tile(k, pld):
        return (
            f'{pfx}_ft{k}:ldr r0,[sp,#0];ldr r1,[sp,#8];sub r0,r0,r1;str r0,[sp,#56];'
            'ldr r0,[sp,#4];sub r0,r0,r1;str r0,[sp,#60];'
            f'{pfx}_ft{k}_row:ldr r0,[sp,#8];add r0,r0,r4;str r0,[sp,#52];'
            f'{pfx}_ft{k}_pass:' + _nv16_pass(pld) + f'ldr r0,[sp,#52];cmp r4,r0;bne.w {pfx}_ft{k}_pass;'
            'ldr r0,[sp,#56];add r4,r4,r0;ldr r0,[sp,#60];add r5,r5,r0;'
            f'ldr r0,[sp,#12];subs r0,#1;str r0,[sp,#12];bne.w {pfx}_ft{k}_row;b.w {pfx}_tile_next;'
        )
    return (
        f'{pfx}_fr:ldr r1,[sp,#24];cmp r1,#512;bhs {pfx}_frow;ldr r1,[sp,#8];tst r1,#63;bne {pfx}_frow;'
        f'cmp r0,#2;beq.w {pfx}_ft1;b.w {pfx}_ft0;'
        f'{pfx}_frow:ldr r0,[sp,#8];lsrs r0,r0,#6;beq {pfx}_f8;str r0,[sp,#52];'
        f'{pfx}_f64:' + _nv16_pass(False)
        + f'ldr r0,[sp,#52];subs r0,#1;str r0,[sp,#52];bne.w {pfx}_f64;'
        f'{pfx}_f8:ldr r0,[sp,#8];ubfx r0,r0,#3,#3;cmp r0,#0;beq {pfx}_fpx;str r0,[sp,#52];'
        f'{pfx}_f8l:' + _nv16_group(0)
        + f'adds r4,#8;adds r5,#8;ldr r0,[sp,#52];subs r0,#1;str r0,[sp,#52];bne {pfx}_f8l;'
        f'{pfx}_fpx:ldr r9,[sp,#8];and r9,r9,#7;b.w {pfx}_col;'
        + tile(0, False) + tile(1, True)
    )


def _nv12_chroma(a0, a1, a2, a3, out):
    """2x2 block of entries a0..a3 (row 0: a0 a1, row 1: a2 a3): a0 / a2 low halfwords = the two
    Y pairs, out low halfword = Cb | Cr << 8 = (sum + 2) >> 2 each, exactly; clobbers a1, a3.
    With s' the sum of the 4 inverted bytes, (s + 2) >> 2 == 255 - ((s' + 1) >> 2)."""
    return (_uxtab16(out, None, a0, 16) + _uxtab16(out, out, a1, 16)
            + _uxtab16(out, out, a2, 16) + _uxtab16(out, out, a3, 16)
            + f'bfi {a0},{a1},#8,#8;bfi {a2},{a3},#8,#8;'
            + _uxtab16(a1, None, a1, 24) + _uxtab16(a1, a1, a0, 24)
            + _uxtab16(a1, a1, a2, 24) + _uxtab16(a1, a1, a3, 24)
            + f'add {out},{out},#1;ubfx {out},{out},#2,#8;add {a1},{a1},#1;ubfx {a1},{a1},#2,#8;'
            f'orr {out},{out},{a1},lsl #8;mvn {out},{out};')


def _nv12_store(val, tmp, ptr, strength):
    """strh val to [ptr], post-incremented, blended at strength 1..3 with one scratch register:
    half(a, b) as a - floor((a - b) / 2) per byte, == (a + b + 1) >> 1."""
    st = f'strh {val},[{ptr}],#2;'
    if strength == 0:
        return st
    if strength == 2:
        return f'ldrh {tmp},[{ptr}];' + _uhsub8(tmp, val, tmp) + _usub8(val, val, tmp) + st
    if strength == 1:
        return (f'ldrh {tmp},[{ptr}];' + _uhsub8(tmp, val, tmp) + _usub8(tmp, val, tmp)
                + _uhsub8(tmp, val, tmp) + _usub8(val, val, tmp) + st)
    return (f'ldrh {tmp},[{ptr}];' + _uhsub8(val, tmp, val) + _usub8(val, tmp, val)
            + _uhsub8(val, tmp, val) + _usub8(val, tmp, val) + st)


def _apply_nv12_asm():
    """plut_apply_nv12(r0 = desc {yb, cb, w, h, ys, cs, pool, ..., strength @44}): the DLTP NV12
    kernel, in place, every strength bit-exact. A group is one 2x2 block (an UV halfword; Y
    halfwords of row 0 at r4, row 1 at lr), two groups alternating as in plut_apply_nv16.
    r11 = Q16_K, r8 = pool + Q16_BASE_OFFSET, the paired groups end when r5 reaches [sp,#24].

    Stack (60 B): [0]=ys, [4]=cs, [8]=tile width, [12]=rows left, [16]=y0_row, [20]=uv_row,
    [24]=UV end of the paired groups, [32]=strength, [36]=total rows, [40]=Y base, [44]=UV base,
    [48]=width, [52]=tile column
    """
    pfx = 'nv12'

    def prep(regs, off):
        b0, b1, b2, b3 = regs
        return (f'ldrh {b2},[r5,#{off}];' + _smulw(b2, 'r11', b2)
                + f'ldrh r12,[r4,#{off}];' + _uxtab(b1, b2, 'r12', 8) + _uxtab(b0, b2, 'r12', 0)
                + f'ldrh r12,[lr,#{off}];' + _uxtab(b3, b2, 'r12', 8) + _uxtab(b2, b2, 'r12', 0))

    def step(cur, nxt, strength, prep_next=True):
        a0, a1, a2, a3 = cur
        return (
            f'ldr {a0},[r8,{a0},lsl #2];ldr {a1},[r8,{a1},lsl #2];'
            f'ldr {a2},[r8,{a2},lsl #2];ldr {a3},[r8,{a3},lsl #2];'
            + (prep(nxt, 2) if prep_next else '')
            + _nv12_chroma(a0, a1, a2, a3, 'r12')
            + _nv12_store(a0, a1, 'r4', strength) + _nv12_store(a2, a1, 'lr', strength)
            + _nv12_store('r12', a1, 'r5', strength)
        )

    ga, gb = ('r0', 'r1', 'r2', 'r3'), ('r6', 'r7', 'r9', 'r10')
    loops = ''.join(
        f'{pfx}_s{k}:'
        + step(ga, gb, k) + step(gb, ga, k)
        + f'ldr r12,[sp,#24];cmp r5,r12;bne {pfx}_s{k};'
        + step(ga, gb, k, False)
        + f'b {pfx}_tail_chk;'
        for k in (0, 2, 1, 3)
    )
    return (
        'plut_apply_nv12:push {r4-r11,lr};sub sp,#60;'
        'ldr r4,[r0,#0];ldr r5,[r0,#4];str r4,[sp,#40];str r5,[sp,#44];'
        'ldr r1,[r0,#8];str r1,[sp,#48];'
        'ldr r1,[r0,#12];str r1,[sp,#36];'
        'ldr r1,[r0,#16];str r1,[sp,#0];'
        'ldr r1,[r0,#20];str r1,[sp,#4];'
        'ldr r1,[r0,#44];uxtb r1,r1;str r1,[sp,#32];'
        f'ldr r8,[r0,#24];{_q16_base("r8")}movs r1,#0;str r1,[sp,#52];'
        f'movw r11,#{Q16_K & 0xFFFF};movt r11,#{Q16_K >> 16};'
        f'{pfx}_tile:ldr r0,[sp,#52];ldr r1,[sp,#48];cmp r0,r1;bhs {pfx}_done;'
        f'sub r1,r1,r0;ldr r2,[sp,#36];cmp r2,#16;bhi {pfx}_tw_big;'
        f'cmp r1,#130;it hi;movhi r1,#130;b {pfx}_tw_ok;'
        f'{pfx}_tw_big:movw r3,#510;cmp r1,r3;it hi;movhi r1,r3;'
        f'{pfx}_tw_ok:str r1,[sp,#8];ldr r4,[sp,#40];add r4,r4,r0;ldr r5,[sp,#44];add r5,r5,r0;'
        'str r2,[sp,#12];'
        f'{pfx}_row:ldr r7,[sp,#12];cmp r7,#2;blo {pfx}_tile_next;'
        f'tst r7,#{POPUP_REPAINT_ROWS - 2};bne {pfx}_np;ldr r1,[sp,#36];cmp r1,#512;blo {pfx}_np;'
        f'movs r0,#{POP_KEEP};bl plut_draw_popup;'
        f'{pfx}_np:'
        'ldr r1,[sp,#0];add lr,r4,r1;str r4,[sp,#16];str r5,[sp,#20];'
        # Blocks of 2 columns: (w - 2) / 4 loop passes of two, one more block, then the rest.
        f'ldr r9,[sp,#8];cmp r9,#6;blo {pfx}_tail;'
        'subs r9,#2;lsrs r9,r9,#2;add r9,r5,r9,lsl #2;str r9,[sp,#24];' + prep(ga, 0) +
        f'ldr r12,[sp,#32];cmp r12,#0;beq {pfx}_s0;cmp r12,#2;beq {pfx}_s2;cmp r12,#1;beq {pfx}_s1;b {pfx}_s3;'
        + loops +
        f'{pfx}_tail_chk:ldr r9,[sp,#8];ldr r0,[sp,#16];sub r0,r4,r0;subs r9,r9,r0;beq {pfx}_row_end;mov r12,lr;b {pfx}_col;'
        f'{pfx}_tail:ldr r9,[sp,#8];mov r12,lr;'
        f'{pfx}_col:cmp r9,#0;beq {pfx}_row_end;'
        'ldrh r2,[r5,#0];' + _smulw('r2', 'r11', 'r2') +
        'ldrb r0,[r4,#0];add r0,r2,r0;ldr r10,[r8,r0,lsl #2];'
        'ldrb r0,[r4,#1];add r0,r2,r0;ldr r1,[r8,r0,lsl #2];'
        'ldrb r0,[r12,#0];add r0,r2,r0;ldr r6,[r8,r0,lsl #2];'
        'ldrb r0,[r12,#1];add r0,r2,r0;ldr r7,[r8,r0,lsl #2];'
        + _nv12_chroma('r10', 'r1', 'r6', 'r7', 'r3') + _pkh('r6', 'r10', 'r6') + 'mov r7,r3;'
        f'ldr r2,[sp,#32];cbz r2,{pfx}_twb;'
        'push {r12};'
        'ldrh r0,[r4];ldrh r1,[r12];orr r0,r0,r1,lsl #16;mov r1,r6;bl plut_blend_word;mov r6,r0;'
        'ldrh r0,[r5];mov r1,r7;bl plut_blend_word;mov r7,r0;'
        'pop {r12};'
        f'{pfx}_twb:strh r6,[r4],#2;lsrs r6,r6,#16;strh r6,[r12],#2;'
        'strh r7,[r5],#2;'
        f'subs r9,#2;b {pfx}_col;'
        f'{pfx}_row_end:ldr r4,[sp,#16];ldr r5,[sp,#20];'
        'ldr r0,[sp,#0];add r4,r4,r0,lsl #1;ldr r0,[sp,#4];add r5,r5,r0;'
        f'ldr r7,[sp,#12];subs r7,#2;str r7,[sp,#12];b {pfx}_row;'
        f'{pfx}_tile_next:ldr r0,[sp,#52];ldr r1,[sp,#8];add r0,r0,r1;str r0,[sp,#52];b {pfx}_tile;'
        f'{pfx}_done:ldr r1,[sp,#36];cmp r1,#512;blo {pfx}_exit;'
        f'movs r0,#{POP_DONE};bl plut_draw_popup;'
        f'{pfx}_exit:add sp,#60;pop {{r4-r11,pc}};'
    )


def _blend_asm():
    """Bit-exact SWAR strength blending between original YUV and LUT-mapped YUV (the kernels' pair tails).

    plut_blend_word(r0=orig, r1=lut, r2=strength) -> r0 (leaf; preserves r2):
      half(a, b) = a - floor((a - b) / 2) == (a + b + 1) >> 1 per byte
      strength 1 (75%): half(lut, half(orig, lut))
      strength 2 (50%): half(orig, lut)
      strength 3 (25%): half(orig, half(orig, lut))
    """
    return (
        'plut_blend_word:'
        + _uhsub8('r12', 'r0', 'r1') + _usub8('r3', 'r0', 'r12') +
        'cmp r2,#2;beq pbw_50;'
        'cmp r2,#1;it eq;moveq r0,r1;'
        + _uhsub8('r12', 'r0', 'r3') + _usub8('r0', 'r0', 'r12') + 'bx lr;'
        'pbw_50:mov r0,r3;bx lr;'
    )


def _split_asm(par_for, enabled=SPLIT_ENABLED, pipe_stage=0):
    """plut_split(r0=desc, r1=kernel index, r2=fmt, r3=stock image descriptor) -> worker strips.

    With the fused pipeline (pipe_stage, pipeline.py) the LUT is queued as a stage
    (plut_stage_fn, on whatever strip the pipeline hands it) for every image, and the result
    is the pipeline's par_for result; the kernel descriptor's word 28 (plane cacheable) goes
    into the stage flags with bit 0 (needs the chroma plane).

    Images of SPLIT_MIN_ROWS rows or more go through par_for in SPLIT_ROWS-row strips
    (plut_strip_fn); smaller ones run the kernel once as before. Strips never reach the
    kernel's popup paint (h < 512): the caller's strips paint it every 128 of their rows.
    Without par_for (no photo LUT menu state) the kernel runs once.

    plut_kcall(r0=desc, r1=index) tail-calls the kernel: 0 NV16, 1 NV12 (both work in place,
    cached rows or not).
    """
    return (
        'plut_kcall:cmp r1,#1;beq.w plut_apply_nv12;b.w plut_apply_nv16;'

        # plut_strip_fn(r0=arg, r1=begin, r2=end, r3=who): rows [begin, end) of the image.
        'plut_strip_fn:push {r4-r8,lr};sub sp,#48;mov r4,r0;mov r5,r1;mov r8,r3;sub r6,r2,r1;'
        'movs r0,#0;sf_cp:ldr r1,[r4,r0];str r1,[sp,r0];adds r0,#4;cmp r0,#48;blo sf_cp;'
        'str r6,[sp,#12];ldr r3,[r4,#16];ldr r12,[r4,#0];mla r12,r5,r3,r12;str r12,[sp,#0];'
        f'mov r3,r5;ldr r0,[r4,#{S_FMT}];cmp r0,#2;it eq;lsreq r3,r3,#1;ldr r12,[r4,#20];mul r3,r3,r12;'
        f'ldr r12,[r4,#4];add r3,r3,r12;str r3,[sp,#4];mov r0,sp;ldr r1,[r4,#{S_KERNEL}];bl plut_kcall;'
        f'cmp r8,#0;bne sf_out;ldr r1,[r4,#{S_ROWS}];add r1,r1,r6;cmp r1,#128;blo sf_keep;'
        f'movs r1,#0;str r1,[r4,#{S_ROWS}];movs r0,#{POP_KEEP};bl plut_draw_popup;b sf_out;'
        f'sf_keep:str r1,[r4,#{S_ROWS}];sf_out:add sp,#48;pop {{r4-r8,pc}};'

        # plut_stage_fn(r0=arg, r1=strip, r2=who): the pipeline's strip (its own planes and pitches).
        'plut_stage_fn:push {r4-r8,lr};sub sp,#48;mov r4,r0;mov r5,r1;mov r8,r2;'
        'movs r0,#0;sg_cp:ldr r1,[r4,r0];str r1,[sp,r0];adds r0,#4;cmp r0,#48;blo sg_cp;'
        'ldr r0,[r5,#0];str r0,[sp,#0];ldr r0,[r5,#4];str r0,[sp,#4];ldr r6,[r5,#20];str r6,[sp,#12];'
        + (f'ldr r0,[r5,#{pipeline.S_W}];str r0,[sp,#8];' if pipeline.LUT_RECT_ROWS_PER_LOOP else '') +
        'ldr r0,[r5,#8];str r0,[sp,#16];ldr r0,[r5,#12];str r0,[sp,#20];'
        f'mov r0,sp;ldr r1,[r4,#{S_KERNEL}];bl plut_kcall;'
        f'cmp r8,#0;bne sg_out;ldr r1,[r4,#{S_ROWS}];add r1,r1,r6;cmp r1,#128;blo sg_keep;'
        f'movs r1,#0;str r1,[r4,#{S_ROWS}];movs r0,#{POP_KEEP};bl plut_draw_popup;b sg_out;'
        f'sg_keep:str r1,[r4,#{S_ROWS}];sg_out:add sp,#48;pop {{r4-r8,pc}};'

        'plut_split:push {r4-r7,lr};sub sp,#68;mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;'
        + ('' if enabled and par_for else 'b sp_one;') +
        ('' if not (enabled and pipe_stage) else
         'movs r0,#0;sq_cp:ldr r1,[r4,r0];str r1,[sp,r0];adds r0,#4;cmp r0,#48;blo sq_cp;'
         f'str r5,[sp,#{S_KERNEL}];str r6,[sp,#{S_FMT}];movs r0,#0;str r0,[sp,#{S_ROWS}];bl plut_draw_popup;'
         'adr.w r0,plut_stage_fn;adds r0,#1;mov r1,sp;mov r2,r7;'
         f'movs r3,#{1 | pipeline.FLAG_TALL};ldr r12,[r4,#28];cmp r12,#0;it ne;movne r3,#{3 | pipeline.FLAG_TALL};'
         + (f'ldr r12,[r4,#44];cmp r12,#256;it eq;orreq r3,r3,#{pipeline.FLAG_RECT};'
            if pipeline.LUT_RECT_ROWS_PER_LOOP else '') +
         n(pipe_stage) +
         f'mov r4,r0;movs r0,#{POP_DONE};bl plut_draw_popup;mov r0,r4;b sp_out;') +
        f'ldr r0,[r4,#12];cmp r0,#{SPLIT_MIN_ROWS};blo sp_one;'
        'movs r0,#0;sp_cp:ldr r1,[r4,r0];str r1,[sp,r0];adds r0,#4;cmp r0,#48;blo sp_cp;'
        f'str r5,[sp,#{S_KERNEL}];str r6,[sp,#{S_FMT}];movs r0,#0;str r0,[sp,#{S_ROWS}];'
        'bl plut_draw_popup;'
        f'adr.w r0,plut_strip_fn;adds r0,#1;mov r1,sp;ldr r2,[r4,#12];movs r3,#{SPLIT_ROWS};'
        + (n(par_for) if par_for else '') +
        f'mov r4,r0;movs r0,#{POP_DONE};bl plut_draw_popup;mov r0,r4;b sp_out;'
        'sp_one:mov r0,r4;mov r1,r5;bl plut_kcall;movs r0,#0;'
        'sp_out:add sp,#68;pop {r4-r7,pc};'
    )


def _pool_and_load_asm(mipu_buf, par_for=0, dlt8_fn=0):
    """plut_release_pool(r0=state) and plut_ensure_loaded(r0=state, r1=slot) -> 1 or error."""
    return (
        'plut_release_pool:push {r4-r5,lr};mov r4,r0;'
        f'ldr r5,[r4,#{ST_WRAPPER}];cmp r5,#0;beq rel_done;'
        f'ldr r1,[r4,#{ST_POOL_IDX}];movs r2,#0;'
        f'str r2,[r4,#{ST_WRAPPER}];str r2,[r4,#{ST_TABLE}];str r2,[r4,#{ST_LOADED_SLOT}];'
        f'dmb sy;mov r0,r5;{n(POOL_FREE)}'
        'rel_done:pop {r4-r5,pc};'

        'plut_ensure_loaded:push {r4-r11,lr};sub sp,#544;'
        'mov r4,r0;mov r5,r1;'
        f'ldr r6,[r4,#{ST_TABLE}];cmp r6,#0;beq do_open;'
        f'ldr r0,[r4,#{ST_LOADED_SLOT}];cmp r0,r5;beq load_ok;'

        # Open A:\Z30\LUT\LUT%02d.YF4 (or legacy LUT%d.YF4 for 1..9): a DLTP table by its size.
        'do_open:'
        f'movs r0,#0;str r0,[r4,#{ST_LOADED_SLOT}];'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp,#500];'
        'mov r0,r5;bl plut_open_slot;'
        f'mov r8,r0;cmp r8,#0;bge open_ok;movs r0,#{R_FS_OPEN};b load_exit;'
        'open_ok:movs r0,#0;str r0,[sp,#536];'
        f'mov r0,r8;movs r1,#0;movs r2,#2;add r3,sp,#536;{n(FS_SEEK)}'
        'ldr r0,[sp,#536];'
        f'{c("r1", DLTP_FILE_BYTES)}cmp r0,r1;beq size_512;'
        f'{c("r1", DLTP_RGB65_FILE_BYTES)}cmp r0,r1;beq size_1024;'
        f'bad_file:mov r0,r8;{n(FS_CLOSE)}movs r0,#{R_FS_SIZE};b load_exit;'
        f'size_512:movw r0,#{YF4_HEADER_BYTES};str r0,[sp,#508];b size_ok;'
        f'size_1024:movw r0,#{RGB65_FILE_BYTES};str r0,[sp,#508];'
        'size_ok:movs r0,#0;str r0,[sp,#536];'
        f'mov r0,r8;movs r1,#0;movs r2,#0;add r3,sp,#536;{n(FS_SEEK)}'
        'cmp r6,#0;bne have_pool;'

        # Scan all 80 stock pools (0..0x4F) for an active pool with D2_POOL_BYTES contiguous.
        # [sp,#496] = saved fd.
        f'str r8,[sp,#496];movs r7,#0;movs r9,#{R_POOL_NO_AVAIL};'
        'pool_scan:cmp r7,#0x50;bhs pool_scan_fail;'
        f'mov r0,r7;{n(POOL_INACTIVE)}cmp r0,#0;bne pool_next;'
        f'mov r0,r7;{c("r1", D2_POOL_BYTES)}{n(POOL_AVAIL)}cmp r0,#1;blo pool_next;'
        f'{c("r0", POOL_OWNER_TAG)}mov r1,r7;{c("r2", D2_POOL_BYTES)}{n(POOL_ALLOC)}'
        f'cmp r0,#0;bne got_wrapper;movs r9,#{R_POOL_ALLOC_NULL};b pool_next;'
        'got_wrapper:mov r8,r0;ldr r1,[r8,#4];cmp r1,#0;beq bad_range;'
        'ldr r6,[r1,#0];ldr r2,[r1,#4];'
        f'{c("r3", D2_POOL_BYTES)}cmp r2,r3;blo bad_range;'
        f'{c("r2", POOL_DRAM_LO)}cmp r6,r2;blo bad_range;'
        f'{c("r2", POOL_DRAM_HI)}subs r2,r2,r3;cmp r6,r2;bhi bad_range;'
        'tst r6,#0x3f;bne bad_range;'
        'mov r0,r6;add r1,r0,#0x1000;movs r2,#0;bl plut_check_pages;'
        'cmp r0,#2;bne bad_page;'
        f'movs r0,#0;str r0,[r4,#{ST_SHIFT}];'
        f'str r8,[r4,#{ST_WRAPPER}];str r7,[r4,#{ST_POOL_IDX}];str r6,[r4,#{ST_TABLE}];dmb sy;'
        'ldr r8,[sp,#496];b have_pool;'
        f'bad_range:movs r9,#{R_POOL_RANGE};b free_try_next;'
        f'bad_page:movs r9,#{R_POOL_PAGE};'
        f'free_try_next:mov r0,r8;mov r1,r7;{n(POOL_FREE)}'
        'pool_next:adds r7,#1;b pool_scan;'
        f'pool_scan_fail:ldr r0,[sp,#496];{n(FS_CLOSE)}mov r0,r9;b load_exit;'

        # Read 512-byte header into 64B-aligned pool buffer r6 with cache maintenance (FS_READ uses DMA!)
        # and check it is a DLTP table. The live-view parameters (mipu_buf) belong to
        # plut_apply_preview and the boot preview only: a load finishing after a slot switch
        # wrote the previous slot's MP01 / RG01 over the new slot's preview (#93).
        'have_pool:'
        f'mov r0,r6;movw r1,#{YF4_HEADER_BYTES};bl plut_ld_read;cmp r0,#0;bne read_fail;'
        f'ldr r0,[r6,#0];{c("r1", YF4_MAGIC)}cmp r0,r1;bne bad_file;ldr r0,[r6,#4];cmp r0,#{DLTP_VERSION};bne bad_file;'
        # For 1024-byte RGB65 headers, read the second 512-byte block (RG01 + pad) so file offset lands at +0x400.
        f'ldr r0,[sp,#508];movw r1,#{RGB65_FILE_BYTES};cmp r0,r1;bne no_rg01_hdr;'
        f'mov r0,r6;movw r1,#{YF4_HEADER_BYTES};bl plut_ld_read;cmp r0,#0;bne read_fail;'
        'no_rg01_hdr:'
        'movs r0,#0;bl plut_draw_popup;'
        f'movs r0,#0;str r0,[r4,#{ST_LD_READ}];str r0,[r4,#{ST_LD_DEC}];movs r0,#{LD_KIND_DLTP};str r0,[r4,#{ST_LD_KIND}];'

        # Read the DLTC block (dictionary, plane sums, batch sizes) to r9 = table end, then per batch
        # of DLT8_BATCH Cr planes read its stream into the top of its own region and expand each plane
        # in place; a plane whose stream words do not add up to its stored sum fails the load
        # (R_FS_READ), like a short read.
        f'{c("r0", D2_PAYLOAD_BYTES)}add r9,r6,r0;'
        f'movs r0,#0;mov r1,sp;movs r2,#{J_BYTES // 4};d8_zero:str r0,[r1],#4;subs r2,#1;bne d8_zero;'
        f'str r6,[sp,#{J_POOL}];str r9,[sp,#{J_DICT}];str r8,[sp,#{J_FD}];str r4,[sp,#{J_STATE}];'
        f'adr.w r0,plut_ld_read;adds r0,#1;str r0,[sp,#{J_READFN}];adr.w r0,plut_ld_time;adds r0,#1;str r0,[sp,#{J_TIMEFN}];'
        f'adr.w r0,plut_ld_keep;adds r0,#1;str r0,[sp,#{J_KEEPFN}];'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp,#{J_T0}];'
        f'mov r0,r9;movw r1,#{DLTC_BLOCK_BYTES};bl plut_ld_read;cmp r0,#0;bne read_fail;'
        f'movs r0,#{ST_LD_READ};add r1,sp,#{J_T0};bl plut_ld_time;'
        + ('' if not par_for else
           f'{c("r0", dlt8_fn | 1)}mov r1,sp;movs r2,#2;movs r3,#1;{n(par_for)}') +
        # Then on this core whatever is left (everything without a worker; nothing after a full run).
        f'mov r0,sp;movs r1,#0;movs r2,#2;movs r3,#0;{n(dlt8_fn)}'
        # Record the split (also on a failure: then ST_LD_DEC = bit 31 | J_ERR).
        f'ldr r0,[sp,#{J_WPLANES}];usat r0,#12,r0;ldr r1,[sp,#{J_WAITS}];usat r1,#12,r1;'
        f'movs r2,#{LD_KIND_DLTP};orr r2,r2,r0,lsl #8;orr r2,r2,r1,lsl #20;str r2,[r4,#{ST_LD_KIND}];'
        f'ldr r0,[sp,#{J_ERR}];cmp r0,#0;beq d8_ok;orr r0,r0,#0x80000000;str r0,[r4,#{ST_LD_DEC}];b read_fail;'
        f'd8_ok:ldr r0,[sp,#{J_NEXT}];cmp r0,#{DLT8_BATCHES};blo read_fail;'
        f'{c("r1", MS_CLOCK)}ldr r1,[r1];ldr r2,[sp,#{J_TEND}];subs r1,r1,r2;str r1,[r4,#{ST_LD_DEC}];'

        'chunks_done:'
        f'movs r0,#{POP_DONE};bl plut_draw_popup;'
        f'mov r0,r8;{n(FS_CLOSE)}'
        f'dmb sy;str r5,[r4,#{ST_LOADED_SLOT}];'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];ldr r1,[sp,#500];subs r0,r0,r1;str r0,[r4,#{ST_LOAD_MS}];'
        'load_ok:movs r0,#1;b load_exit;'
        f'read_fail:movs r0,#{POP_DONE};bl plut_draw_popup;mov r0,r8;{n(FS_CLOSE)}movs r0,#{R_FS_READ};'
        'load_exit:add sp,#544;pop {r4-r11,pc};'

        # plut_ld_read(r0 = 64-byte aligned buffer, r1 = bytes), r8 = fd -> r0 = 0 when all bytes
        # were read. FS_READ uses DMA: clean+invalidate the buffer before and after.
        f'plut_ld_read:push {{r4,r5,lr}};sub sp,#12;mov r4,r0;mov r5,r1;{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp];mov r0,r8;mov r1,r4;mov r2,r5;mov r3,sp;{n(FS_READ)}'
        'ldr r1,[sp];cmp r0,#0;it eq;subeq r0,r1,r5;cbnz r0,ldr_out;'
        f'mov r0,r4;mov r1,r5;{n(CACHE_CLEAN_INVALIDATE)}movs r0,#0;'
        'ldr_out:add sp,#12;pop {r4,r5,pc};'

        # plut_ld_time(r0 = state field, r1 = &start ms), r4 = state: field += now - start; start = now.
        f'plut_ld_time:{c("r2", MS_CLOCK)}ldr r2,[r2];ldr r3,[r1];str r2,[r1];subs r2,r2,r3;'
        'ldr r3,[r4,r0];add r3,r3,r2;str r3,[r4,r0];bx lr;'
        f'plut_ld_keep:movs r0,#{POP_KEEP};b.w plut_draw_popup;'


    )


# Two packed index words per load. r7 carries the last output across groups.
_DC_WORD = ('uxtb r4,r10;ubfx r5,r10,#8,#8;ubfx r6,r10,#16,#8;lsr r12,r10,#24;'
            'ldr r4,[r2,r4,lsl #2];add r9,r9,r10;ldr r5,[r2,r5,lsl #2];'
            'ldr r6,[r2,r6,lsl #2];add r4,r4,r7;ldr r12,[r2,r12,lsl #2];add r5,r5,r4;'
            'add r6,r6,r5;add r7,r12,r6;stmia r1!,{r4-r7};stmia r8!,{r4-r7};')
_DC_PAIR = 'ldmia r0!,{r10,r11};' + _DC_WORD + _DC_WORD.replace('r10', 'r11')


def _dlt8_asm():
    """plut_d8_fn (par_for's fn for a DLTP load) and plut_dltc_plane, outside the core: they reach
    the core's read / timing / dialog helpers through the job block (J_READFN..J_KEEPFN)."""
    return (
        # plut_d8_fn(r0 = job, r1, r2 = chunk, r3 = who): par_for's fn for a DLT8 load. One call
        # claims the reading (J_STARTED, LDREX/STREX) and reads every batch, publishing J_READ after
        # each; every call then claims batches that are in and expands their planes in order.
        # The worker (who 1) reads, then helps with all but the last few batches: card I/O (FILESRV / CARDPS, priority 28) preempts it on its core
        # anyway, and while it waits in a read that core's other work runs, so the caller expands
        # undisturbed and keeps the dialog up. The caller reads at once when it runs alone (one
        # call over [0, 2)), else only once DLT8_READER_WAIT ms pass with nobody reading.
        # A failed read or plane sum sets J_ERR, which stops everyone. A decoder with nothing to
        # take yet sleeps 1 ms (DLT8_WAIT_LIMIT times at most); every call returns once all are claimed.
        'plut_d8_fn:push {r4-r11,lr};mov r11,r0;mov r5,r3;'
        f'ldr r4,[r11,#{J_STATE}];ldr r6,[r11,#{J_POOL}];ldr r8,[r11,#{J_FD}];ldr r9,[r11,#{J_DICT}];'
        'cmp r5,#0;bne d8f_claim;subs r0,r2,r1;cmp r0,#2;blo d8f_dec;'
        f'd8f_claim:add r2,r11,#{J_STARTED};d8c_lp:ldrex r0,[r2];cmp r0,#0;bne d8c_lost;movs r0,#1;'
        'strex r1,r0,[r2];cmp r1,#0;bne d8c_lp;dmb sy;'
        f'add r0,r9,#{DLT8_STATS_OFFSET};movs r1,#0;movs r2,#{DLT8_STATS_BYTES // 4};d8z:str r1,[r0],#4;subs r2,#1;bne d8z;'
        f'd8r_lp:ldr r7,[r11,#{J_READ}];cmp r7,#{DLT8_BATCHES};bhs d8r_end;ldr r0,[r11,#{J_ERR}];cmp r0,#0;bne d8r_end;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r11,#{J_T0}];'
        # Batch bytes from the block (bits 9+; <= DLTC_MAX_BATCH_BYTES), read to the top of its region
        # (Q16: batch b's planes sit in slots (4 b .. 4 b + 3) ^ 128, the region of batch b ^ 32).
        f'add r1,r9,#{DLT8_BLOCK_BYTES};ldr r1,[r1,r7,lsl #2];tst r1,#3;bne d8r_bad;lsrs r1,r1,#9;beq d8r_bad;lsls r1,r1,#9;'
        f'{c("r0", DLTC_MAX_BATCH_BYTES)}cmp r1,r0;bhi d8r_bad;'
        f'eor r0,r7,#{DLT8_BATCHES // 2};adds r0,#1;{c("r2", DLT8_BATCH * D2_PLANE_STRIDE)}mla r0,r0,r2,r6;subs r0,r0,r1;'
        f'ldr r12,[r11,#{J_READFN}];blx r12;cmp r0,#0;beq d8r_ok;'
        f'd8r_bad:movs r0,#1;str r0,[r11,#{J_ERR}];b d8r_end;'
        f'd8r_ok:movs r0,#{ST_LD_READ};add r1,r11,#{J_T0};ldr r12,[r11,#{J_TIMEFN}];blx r12;'
        f'adds r7,#1;dmb sy;str r7,[r11,#{J_READ}];dmb sy;'
        f'cmp r5,#0;bne d8r_lp;ldr r12,[r11,#{J_KEEPFN}];blx r12;tst r7,#{16 // DLT8_BATCH - 1};bne d8r_lp;movs r0,#1;{n(RTOS_SLEEP)}b d8r_lp;'
        f'd8r_end:{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r11,#{J_TEND}];'
        'd8c_lost:clrex;'
        # This core's PMU: on, counter 0 = instructions (0x08), 1 = L2 data refills (0x17), + cycles.
        'd8f_dec:mrc p15,#0,r0,c9,c12,#0;orr r0,r0,#1;mcr p15,#0,r0,c9,c12,#0;'
        'movs r0,#0;mcr p15,#0,r0,c9,c12,#5;movs r0,#0x08;mcr p15,#0,r0,c9,c13,#1;'
        'movs r0,#1;mcr p15,#0,r0,c9,c12,#5;movs r0,#0x17;mcr p15,#0,r0,c9,c13,#1;'
        f'{c("r0", 0x80000003)}mcr p15,#0,r0,c9,c12,#1;isb sy;movs r10,#0;'
        f'd8d_lp:dmb sy;ldr r0,[r11,#{J_ERR}];cmp r0,#0;bne d8f_out;'
        # After the last read the worker's core is still busy with other work (a batch there took
        # 8-12 ms against the caller's 5), so the worker takes a batch then only while at least
        # DLT8_WORKER_MIN_LEFT are unclaimed: never the last few, which the caller ends sooner.
        f'cbz r5,d8d_go;ldr r0,[r11,#{J_TEND}];cbz r0,d8d_go;ldr r0,[r11,#{J_NEXT}];rsb r0,r0,#{DLT8_BATCHES};'
        f'cmp r0,#{DLT8_WORKER_MIN_LEFT};blo d8f_out;d8d_go:add r2,r11,#{J_NEXT};'
        f'd8d_claim:ldrex r7,[r2];cmp r7,#{DLT8_BATCHES};bhs d8d_none;'
        f'ldr r1,[r11,#{J_READ}];cmp r7,r1;bhs d8d_wait;'
        f'adds r3,r7,#1;strex r12,r3,[r2];cmp r12,#0;bne d8d_claim;dmb sy;lsls r7,r7,#{DLT8_BATCH.bit_length() - 1};'
        # Start of the batch: cycles, instructions, L2 refills, ms and phase (reads still going) on the stack.
        'mrc p15,#0,r0,c9,c13,#0;movs r1,#0;mcr p15,#0,r1,c9,c12,#5;isb sy;mrc p15,#0,r1,c9,c13,#2;'
        'movs r2,#1;mcr p15,#0,r2,c9,c12,#5;isb sy;mrc p15,#0,r2,c9,c13,#2;'
        f'{c("r3", MS_CLOCK)}ldr r3,[r3];'
        f'ldr r12,[r11,#{J_TEND}];cmp r12,#0;beq d8p_ph;mov r12,#1;d8p_ph:push {{r0-r3,r12,lr}};'
        # The batch's stream starts its padded size below the top of its region, after the zeros in
        # front (the size word's bits 0..8); its exclusive end lives in the frame's spare word [sp,#20]
        # from plane to plane.
        f'eor r0,r7,#128;adds r0,#{DLT8_BATCH};{c("r1", D2_PLANE_STRIDE)}mla r0,r0,r1,r6;str r0,[sp,#20];'
        f'add r1,r9,#{DLT8_BLOCK_BYTES};ldr r1,[r1,r7];ubfx r2,r1,#0,#9;lsrs r1,r1,#9;lsls r1,r1,#9;'
        'subs r0,r0,r1;add r0,r0,r2;'
        # r7 = Cr plane, expanded to its Q16 slot r7 ^ 128.
        f'd8d_plane:eor r2,r7,#128;{c("r1", D2_PLANE_STRIDE)}mla r1,r2,r1,r6;'
        f'ldr r12,[sp,#20];add r3,r9,#{DLTC_RING_OFFSET};add r3,r3,r5,lsl #10;'
        'mov r2,r9;bl plut_dltc_plane;cmp r1,#0;beq d8d_bad;mov r12,r1;'
        f'add r1,r9,r7,lsl #2;ldr r1,[r1,#{DLT8_BLOCK_BYTES // 2}];cmp r0,r1;bne d8d_bad;mov r0,r12;'
        f'adds r7,#1;tst r7,#{DLT8_BATCH - 1};bne d8d_plane;ldr r1,[sp,#20];cmp r0,r1;beq d8d_ok;subs r7,#1;'
        f'd8d_bad:orr r0,r7,r5,lsl #16;orr r0,r0,#0x8000;str r0,[r11,#{J_ERR}];add sp,#24;b d8f_out;'
        'd8d_ok:'
        # End of the batch: add its counts to record (who * 2 + phase).
        'mrc p15,#0,r0,c9,c13,#0;movs r1,#0;mcr p15,#0,r1,c9,c12,#5;isb sy;mrc p15,#0,r1,c9,c13,#2;'
        'movs r2,#1;mcr p15,#0,r2,c9,c12,#5;isb sy;mrc p15,#0,r2,c9,c13,#2;'
        f'{c("r3", MS_CLOCK)}ldr r3,[r3];'
        'ldr r12,[sp];subs r0,r0,r12;ldr r12,[sp,#4];subs r1,r1,r12;ldr r12,[sp,#8];subs r2,r2,r12;'
        'ldr r12,[sp,#12];subs r3,r3,r12;ldr r12,[sp,#16];add sp,#24;'
        f'add r12,r9,r12,lsl #5;add r12,r12,r5,lsl #6;add r12,r12,#{DLT8_STATS_OFFSET};'
        'ldr r7,[r12];adds r7,#1;str r7,[r12];ldr r7,[r12,#4];add r7,r0;str r7,[r12,#4];'
        'ldr r7,[r12,#8];add r7,r1;str r7,[r12,#8];ldr r7,[r12,#12];add r7,r2;str r7,[r12,#12];'
        'ldr r7,[r12,#16];add r7,r3;str r7,[r12,#16];'
        'ldr r7,[r12,#20];cmp r7,#0;beq d8s_min;cmp r0,r7;bhs d8s_max;d8s_min:str r0,[r12,#20];'
        'd8s_max:ldr r7,[r12,#24];cmp r0,r7;bls d8s_done;str r0,[r12,#24];d8s_done:'
        f'cmp r5,#0;beq d8d_keep;ldr r0,[r11,#{J_WPLANES}];adds r0,#{DLT8_BATCH};str r0,[r11,#{J_WPLANES}];b d8f_dec;'
        f'd8d_keep:ldr r12,[r11,#{J_KEEPFN}];blx r12;b d8f_dec;'
        f'd8d_wait:clrex;ldr r0,[r11,#{J_WAITS}];adds r0,#1;str r0,[r11,#{J_WAITS}];adds r10,#1;'
        # The caller: read itself if nobody has started after DLT8_READER_WAIT ms; keep the dialog up.
        f'cmp r5,#0;bne d8w_sleep;ldr r0,[r11,#{J_STARTED}];cmp r0,#0;bne d8w_keep;cmp r10,#{DLT8_READER_WAIT};bhs d8f_claim;'
        f'd8w_keep:ldr r12,[r11,#{J_KEEPFN}];blx r12;'
        f'd8w_sleep:cmp r10,#{DLT8_WAIT_LIMIT};bhs d8f_out;movs r0,#1;{n(RTOS_SLEEP)}b d8d_lp;'
        'd8d_none:clrex;'
        'd8f_out:pop {r4-r11,pc};'

        # r0 stream, r1 Q16 output, r2 dictionary, r3 row ring, r12 exclusive batch end.
        # Return r0 sum and r1 next cursor (zero on failure). No read past a group.
        # Most rows have at least 264 bytes left. Near the end count literal groups
        # before touching their data. An op with its high bit set is always invalid.
        'plut_dltc_plane:push {r4-r12,lr};mov r8,r3;movs r9,#0;mov lr,#256;'
        'dc_row:ldr r12,[sp,#32];subs r12,r12,r0;blo dc_bad;cmp r12,#264;bhs dc_read;'
        'cmp r12,#8;blo dc_bad;ldr r3,[r0,#4];movs r4,#8;movs r5,#16;'
        'dc_len:lsls r3,r3,#2;bcs dc_copied;adds r4,#16;'
        'dc_copied:subs r5,#1;bne dc_len;cmp r4,r12;bhi dc_bad;'
        'dc_read:ldr r7,[r0],#4;ldr r3,[r0],#4;add r9,r9,r7;add r9,r9,r3;'
        # Shift out the first high bit and inject a sentinel. N selects the
        # current op. Each subsequent shift puts the next high bit into C.
        'lsls r3,r3,#1;bcs dc_bad;adds r3,#1;'
        'dc_grp:bmi dc_up;' + _DC_PAIR * 2 +
        'dc_next:lsls r3,r3,#2;bcc dc_grp;cbnz r3,dc_bad;'
        'sub r8,r8,#1024;subs lr,#1;beq dc_end;'
        'tst lr,#7;bne dc_row;adds r1,#4;b dc_row;'
        'dc_up:cmp lr,#256;beq dc_bad;'
        + 'ldmia r8!,{r4-r7,r10,r12};stmia r1!,{r4-r7,r10,r12};' * 2 +
        'ldmia r8!,{r4-r7};stmia r1!,{r4-r7};b dc_next;'
        'dc_end:mov r1,r0;b dc_out;dc_bad:movs r1,#0;'
        'dc_out:mov r0,r9;pop {r4-r12,pc};'
    )


def _check_slot_header(reg, fail, prefix):
    """Reject unsupported full tables before they can displace a working preset."""
    return (
        f'ldr r0,[{reg}];{c("r1", YF4_MAGIC)}cmp r0,r1;bne {fail};'
        f'ldr r0,[{reg},#4];cmp r0,#{DLTP_VERSION};beq {prefix}_table;'
        f'cmp r0,#1;bne {fail};ldr r0,[{reg},#12];cmp r0,#0;bne {fail};'
        f'ldr r0,[{reg},#{MIPU_BLOCK_OFFSET}];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne {fail};'
        f'ldr r0,[{reg},#{MIPU_BLOCK_OFFSET + 4}];tst r0,#{MIPU_FLAG_DIRECT_ISP};beq {fail};b {prefix}_valid;'
        f'{prefix}_table:ldr r0,[{reg},#12];{c("r1", DLTP_PAYLOAD_BYTES)}cmp r0,r1;bne {fail};'
        f'{prefix}_valid:'
    )


def _slot_cache_and_hud_asm(mipu_buf, cache_addr, hdr_buf, off_str, empty_str,
                            font_addr, hud_state, ensure, plut_get, is_card, stock_snap,
                            hud_pixels=0, hud_desc=0, picker_desc=0, np3_get=0, np3_mipu_buf=0):
    """Shared slot open/scan/preview/name/step helpers + flicker-free OpenVG live-view HUD & Picker."""
    hx, hy, hw, hh = hud_art.HUD_X, hud_art.HUD_Y, hud_art.HUD_W, hud_art.HUD_H
    htx, hty = hud_art.HUD_TEXT_X, hud_art.HUD_TEXT_Y
    px, py, pw, ph = hud_art.PICKER_X, hud_art.PICKER_Y, hud_art.PICKER_W, hud_art.PICKER_H
    ptx, pty, p_max = hud_art.PICKER_TEXT_X, hud_art.PICKER_TEXT_Y, hud_art.PICKER_MAX_CHARS
    pt_x0, pt_y, pt_w, pt_h = hud_art.PICKER_TILE_X0, hud_art.PICKER_TILE_Y, hud_art.PICKER_TILE_W, hud_art.PICKER_TILE_H
    pt_step, pt_n = hud_art.PICKER_TILE_STEP, hud_art.PICKER_TILES
    g_step, g_h = hud_art.GLYPH_STEP, hud_art.GLYPH_H
    first_ch, max_ch = hud_art.FIRST_CHAR, hud_art.HUD_MAX_CHARS
    timeout_ms = hud_art.HUD_TIMEOUT_MS
    # RGBA8888 (little-endian 0xAABBGGRR, same as ready_banner_image.py):
    bg_rgba = 0xE2121212
    pk_bot_rgba = 0xE8101010
    bd_rgba = 0xFFD0D0D0
    fg_rgba = 0xFFFFFFFF
    sel_bg_rgba = 0xFF00D2FF   # Nikon yellow (R=0xFF, G=0xD2, B=0x00, A=0xFF)
    sel_fg_rgba = 0xFF101010
    tile_bg_rgba = 0xFF282828
    tile_bd_rgba = 0xFF787878

    # Direct builds: once, BOOT_LOAD_AFTER_MS into the UI, load the saved LUT's preview; until
    # then draw nothing. Once boot_done (+8) is set, go on to the HUD / picker drawing.
    from .color_mode import PC
    flash_boot = '' if is_card else (
        f'ldr r0,[r4,#8];cmp r0,#0;bne ht_vg;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];{c("r1", BOOT_LOAD_AFTER_MS)}cmp r0,r1;blo ht_done;'
        f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq ht_fb_ph;cmp r0,#2;bne ht_done;'
        'ht_fb_ph:add r5,r4,#8;ldrex r0,[r5];cmp r0,#0;bne ht_fb_clrex;'
        'movs r1,#1;strex r2,r1,[r5];cmp r2,#0;bne ht_done;dmb sy;'
        f'{n(ensure)}cmp r0,#0;beq ht_done;'
        # Fill the slot cache here (IMU task) so no UI path ever scans the card.
        'movs r0,#0;bl plut_scan_slots;'
        f'{n(plut_get)}cmp r0,#0;beq ht_done;'
        'mov r5,r0;ldr r1,[r5,#0];cmp r1,#0;beq ht_done;'
        f'cmp r1,#{LUT_SLOTS};bhi ht_done;'
        'mov r0,r5;movs r2,#0;bl plut_apply_preview;cmp r0,#1;beq ht_done;movs r0,#0;str r0,[r5];b ht_done;'
        'ht_fb_clrex:clrex;b ht_done;'
    )

    return (
        # plut_open_slot(r0=slot 1..16) -> r0=fd (<0 on failure).
        # Tries A:\Z30\LUT\LUT%02d.YF4 first; falls back to legacy LUT%d.YF4 for 1..9.
        'plut_open_slot:push {r4,lr};sub sp,#24;mov r4,r0;'
        f'cmp r4,#1;blo os_fail;cmp r4,#{LUT_SLOTS};bhi os_fail;'
        'mov r0,sp;'
        + c('r1', int.from_bytes(b'A:\\Z', 'little')) + 'str r1,[r0,#0];'
        + c('r1', int.from_bytes(b'30\\L', 'little')) + 'str r1,[r0,#4];'
        + c('r1', int.from_bytes(b'UT\\L', 'little')) + 'str r1,[r0,#8];'
        + c('r1', int.from_bytes(b'UT00', 'little')) + 'str r1,[r0,#12];'
        + c('r1', int.from_bytes(b'.YF4', 'little')) + 'str r1,[r0,#16];'
        'movs r1,#0;strb r1,[r0,#20];'
        'movs r1,#10;udiv r2,r4,r1;mls r3,r2,r1,r4;'
        'adds r2,#48;strb r2,[r0,#14];adds r3,#48;strb r3,[r0,#15];'
        f'movs r1,#0;movs r2,#0x20;{n(FS_OPEN)}'
        'cmp r0,#0;bge os_done;'
        'cmp r4,#9;bhi os_done;'
        'mov r0,sp;'
        + c('r1', int.from_bytes(b'UT0.', 'little')) + 'str r1,[r0,#12];'
        + c('r1', int.from_bytes(b'YF4\x00', 'little')) + 'str r1,[r0,#16];'
        'add r1,r4,#48;strb r1,[r0,#14];'
        f'movs r1,#0;movs r2,#0x20;{n(FS_OPEN)}b os_done;'
        'os_fail:mvn r0,#0;'
        'os_done:add sp,#24;pop {r4,pc};'

        # plut_scan_slots(r0=force) -> r0=found_count.
        # Bit 1 of cache_addr[0] is an atomic CAS lock preventing concurrent DMA into hdr_buf.
        'plut_scan_slots:push {r4-r10,lr};sub sp,#16;'
        f'{c("r4", cache_addr)}'
        'cmp r0,#0;bne sc_try_lock;'
        'ldr r1,[r4,#0];tst r1,#1;beq sc_try_lock;'
        'lsrs r0,r1,#8;b sc_ret;'
        'sc_try_lock:ldrex r1,[r4];tst r1,#2;bne sc_busy;'
        'orr r2,r1,#2;strex r3,r2,[r4];cmp r3,#0;bne sc_try_lock;dmb sy;'
        'cmp r0,#0;bne sc_start;'
        'tst r1,#1;beq sc_start;'
        'str r1,[r4];dmb sy;lsrs r0,r1,#8;b sc_ret;'
        'sc_busy:clrex;ldr r0,[r4,#0];lsrs r0,r0,#8;b sc_ret;'
        'sc_start:movs r5,#1;movs r10,#0;'
        f'sc_loop:cmp r5,#{LUT_SLOTS};bhi sc_done;'
        f'subs r0,r5,#1;movw r1,#{CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;add r6,r4,r0;'
        'movs r0,#0;str r0,[r6,#0];str r0,[r6,#36];'
        f'str r0,[r6,#{36 + MIPU_TOTAL_BYTES}];str r0,[r6,#{36 + MIPU_TOTAL_BYTES + RGB65_BLOCK_BYTES}];'
        'mov r0,r5;bl plut_open_slot;mov r7,r0;cmp r7,#0;blt sc_empty;'
        f'{c("r8", hdr_buf)}mov r0,r8;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#0];mov r0,r7;mov r1,r8;movw r2,#{YF4_HEADER_BYTES};mov r3,sp;{n(FS_READ)}'
        f'cmp r0,#0;bne sc_close_empty;ldr r0,[sp,#0];cmp r0,#{YF4_HEADER_BYTES};bne sc_close_empty;'
        f'mov r0,r8;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        + _check_slot_header('r8', 'sc_close_empty', 'sc') +
        # Valid YF4 header: copy up to 31 printable ASCII chars from +48..+78 into entry+4.
        'movs r9,#1;add r0,r8,#48;adds r1,r6,#4;movs r2,#0;'
        'sc_ncp:ldrb r3,[r0,r2];cmp r3,#0;beq sc_nend;'
        'cmp r3,#0x20;blo sc_nend;cmp r3,#0x7e;bhi sc_nend;'
        'strb r3,[r1,r2];adds r2,#1;cmp r2,#31;blo sc_ncp;'
        # Trim trailing spaces so padded header fields do not trigger font truncation.
        'sc_nend:cmp r2,#0;beq sc_nterm;subs r3,r2,#1;ldrb r3,[r1,r3];cmp r3,#0x20;bne sc_nterm;subs r2,#1;b sc_nend;'
        'sc_nterm:movs r3,#0;strb r3,[r1,r2];'
        'cmp r2,#0;bne sc_mipu;'
        # Empty header title: fill default "LUT XX".
        + c('r0', int.from_bytes(b'LUT ', 'little')) + 'str r0,[r1,#0];'
        'movs r2,#10;udiv r3,r5,r2;mls r0,r3,r2,r5;'
        'adds r3,#48;strb r3,[r1,#4];adds r0,#48;strb r0,[r1,#5];movs r0,#0;strb r0,[r1,#6];'
        # Optional MP01 (144 B) + HS01 (264 B) preview blocks at +0x60 (408 bytes total).
        f'sc_mipu:ldr r0,[r8,#{MIPU_BLOCK_OFFSET}];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne sc_close_ok;'
        f'add r0,r8,#{MIPU_BLOCK_OFFSET};adds r1,r6,#36;movs r2,#{MIPU_TOTAL_BYTES // 4};'
        'sc_mcp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne sc_mcp;'
        'orr r9,r9,#2;'
        # Optional RG01 (400 B, 3x65-pt RGB curve) at file offset +0x200 when MIPU_FLAG_RGB65 is set,
        # with YS01 (40 B, per-strength Y2C) right after it: an older header has zeros there.
        f'ldr r0,[r8,#{MIPU_BLOCK_OFFSET + 4}];tst r0,#{MIPU_FLAG_RGB65};beq sc_close_ok;'
        f'mov r0,r8;movw r1,#{RGB65_EXT_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#0];mov r0,r7;mov r1,r8;movw r2,#{RGB65_EXT_BYTES};mov r3,sp;{n(FS_READ)}'
        f'cmp r0,#0;bne sc_close_ok;ldr r0,[sp,#0];cmp r0,#{RGB65_EXT_BYTES};bne sc_close_ok;'
        f'mov r0,r8;movw r1,#{RGB65_EXT_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'ldr r0,[r8,#0];{c("r1", RGB65_MAGIC)}cmp r0,r1;bne sc_close_ok;'
        f'mov r0,r8;add r1,r6,#{36 + MIPU_TOTAL_BYTES};movs r2,#{RGB65_EXT_BYTES // 4};'
        'sc_rcp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne sc_rcp;'
        f'sc_close_ok:mov r0,r7;{n(FS_CLOSE)}'
        'sc_store:str r9,[r6,#0];adds r10,#1;b sc_next;'
        f'sc_close_empty:mov r0,r7;{n(FS_CLOSE)}'
        # Missing/invalid file: store "(Empty)" in name field.
        f'sc_empty:{c("r0", empty_str)}adds r1,r6,#4;movs r2,#0;'
        'sc_ecp:ldrb r3,[r0,r2];strb r3,[r1,r2];adds r2,#1;cmp r3,#0;bne sc_ecp;'
        'sc_next:adds r5,#1;b sc_loop;'
        'sc_done:lsls r0,r10,#8;orr r0,r0,#1;str r0,[r4,#0];dmb sy;mov r0,r10;'
        'sc_ret:add sp,#16;pop {r4-r10,pc};'

        # plut_apply_preview(r0=state, r1=slot, r2=flags) -> r0=1 if applied/OFF, 0 if empty/invalid.
        # Instant (<1ms) MIPU preview update from RAM cache + LV_REFRESH/LV_COMMIT; never loads 64 MiB.
        # flags bit 0 (UI callers: menu page, i menu, Fn+dial): never touch the card, sleep or
        # call PROP_SET; LV_REFRESH + LV_COMMIT push the bumped mipu_gen to the live view.
        'plut_apply_preview:push {r3-r9,lr};mov r4,r0;mov r5,r1;mov r9,r2;'
        f'{c("r8", mipu_buf)}'
        'cmp r5,#0;bne ap_slot;'
        f'{c("r1", stock_snap + SNAP_SEQ)}ldr r0,[r1];adds r0,#1;str r0,[r1];dmb sy;'
        'movs r0,#0;str r0,[r8,#0];dmb sy;'
        'tst r9,#1;bne ap_ref_ok;'
        'cmp r4,#0;beq ap_ref_ok;'
        f'ldr r0,[r4,#{ST_WRAPPER}];cmp r0,#0;beq ap_ref_ok;'
        f'add r6,r4,#{ST_BUSY};ldrex r0,[r6];cmp r0,#0;bne ap_clrex;'
        'movs r1,#1;strex r2,r1,[r6];cmp r2,#0;bne ap_ref_ok;dmb sy;'
        'mov r0,r4;bl plut_release_pool;dmb sy;movs r0,#0;str r0,[r6];b ap_ref_ok;'
        'ap_clrex:clrex;'
        'ap_ref_ok:movs r7,#1;b ap_refresh;'
        f'ap_slot:cmp r5,#{LUT_SLOTS};bhi ap_fail;'
        f'{c("r6", cache_addr)}ldr r0,[r6,#0];tst r0,#1;bne ap_cached;'
        'tst r9,#1;bne ap_fail;'
        'movs r0,#0;bl plut_scan_slots;'
        f'ap_cached:subs r0,r5,#1;movw r1,#{CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;add r6,r6,r0;'
        'ldr r7,[r6,#0];tst r7,#1;beq ap_fail;'
        f'{c("r1", stock_snap + SNAP_SEQ)}ldr r0,[r1];adds r0,#1;str r0,[r1];dmb sy;'
        'movs r0,#0;str r0,[r8,#0];dmb sy;'
        'tst r7,#2;beq ap_clr_done;'
        f'adds r0,r6,#40;adds r1,r8,#4;movs r2,#{(MIPU_EXT_TOTAL_BYTES - 4) // 4};'
        'ap_cp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne ap_cp;'
        f'dmb sy;{c("r0", MIPU_MAGIC)}str r0,[r8,#0];dmb sy;'
        'ap_clr_done:and r7,r7,#1;'
        # Photo LUT and Cloud Color are exclusive: a LUT that took switches Cloud Color OFF in
        # RAM (its slot and np3_mipu_buf); WCL1 stores both selections.
        + (f'cmp r7,#0;beq ap_np3_ok;{n(np3_get)}movs r1,#0;cmp r0,#0;beq ap_np3_buf;str r1,[r0];'
           f'ap_np3_buf:{c("r0", np3_mipu_buf)}str r1,[r0,#0];str r1,[r0,#{MIPU_TOTAL_BYTES}];dmb sy;'
           'ap_np3_ok:' if np3_get else '') +
        # Bump mipu_gen. Never sleep or call PROP_SET(0x0526) during standby/early boot
        # (VG_UI_PHASE not in {1, 2}) or while inside the i-menu (VG_VIEW_KIND == 3, where
        # calling PROP_SET from the UI task can re-enter/stall the i-menu; 60Hz LV MIPU picks
        # up mipu_gen on the very next frame with zero stall).
        f'ap_refresh:{c("r4", stock_snap)}ldr r0,[r4,#{SNAP_GEN}];adds r0,#1;str r0,[r4,#{SNAP_GEN}];'
        f'{c("r1", stock_snap + STOCK_SNAP_BYTES)}str r0,[r1,#{SNAP_GEN}];dmb sy;mov r5,r0;'
        f'{c("r1", stock_snap + SNAP_SEQ)}ldr r0,[r1];adds r0,#1;str r0,[r1];dmb sy;'
        f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq ap_ph_ok;cmp r0,#2;bne ap_ret;'
        # UI callers (i-menu dial, picker, Fn+dial, menu page) in live view: the stock Picture
        # Control nudge right away (user choice 2026-12-09). The tone / chroma tables only take
        # when the live view's own reconfigure writes them (device counters: tables written
        # during a running live view, ours or the stock's inside its apply, never showed; the
        # CMAT register did). LV_REFRESH / LV_COMMIT from the UI task raced the live-view task
        # (odd colours, freezes), so only the property changes here.
        'ap_ph_ok:tst r9,#1;bne ap_nudge;'
        'ap_task:'
        f'{c("r0", VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#{IMENU_VIEW};beq ap_ret;'
        f'ldr r0,[r4,#{SNAP_FLAGS}];tst r0,#1;beq ap_nudge;'
        'movs r6,#3;'
        f'ap_wait:movs r0,#6;{n(RTOS_SLEEP)}'
        f'ldr r0,[r4,#{SNAP_APPLIED}];cmp r0,r5;beq ap_ret;'
        'subs r6,#1;bne ap_wait;'
        f'ap_nudge:{c("r0", PICTURE_CONTROL_KEY)}{n(PROP_GET)}mov r6,r0;'
        + (f'{n(np3_get)}cmp r0,#0;beq ap_set;ldr r1,[r0];cmp r1,#0;bne ap_set;'
           f'ldr r1,[r0,#{PC}];cmp r1,#0;beq ap_set;subs r6,r1,#1;movs r1,#0;str r1,[r0,#{PC}];ap_set:'
           if np3_get else '') +
        f'movs r1,#1;cmp r6,#1;it eq;moveq r1,#2;{c("r0", PICTURE_CONTROL_KEY)}{n(PROP_SET)}'
        f'movs r0,#20;{n(RTOS_SLEEP)}'
        f'{c("r0", PICTURE_CONTROL_KEY)}mov r1,r6;{n(PROP_SET)}'
        'ap_ret:mov r0,r7;pop {r3-r9,pc};'
        'ap_fail:movs r0,#0;pop {r3-r9,pc};'


        # plut_slot_name(r0=slot) -> r0=char* (NUL-terminated ASCII). Never scans SD on UI task.
        'plut_slot_name:push {r4-r5,lr};mov r4,r0;'
        f'cmp r4,#0;beq sn_off;cmp r4,#{LUT_SLOTS};bhi sn_off;'
        f'{c("r5", cache_addr)}ldr r0,[r5,#0];tst r0,#1;beq sn_unscanned;'
        f'sn_ok:subs r0,r4,#1;movw r1,#{CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#8;add r0,r5,r0;'
        'pop {r4-r5,pc};'
        f'sn_unscanned:{c("r0", empty_str)}pop {{r4-r5,pc}};'
        f'sn_off:{c("r0", off_str)}pop {{r4-r5,pc}};'

        # plut_next_slot(r0=cur_slot, r1=delta) -> r0=next_slot (skips empty slots when any exist).
        # Never scans SD on UI task: before scanning, only OFF is selectable.
        'plut_next_slot:push {r4-r7,lr};mov r4,r0;movs r5,#1;cmp r1,#0;it lt;mvnlt r5,#0;'
        f'{c("r6", cache_addr)}ldr r0,[r6,#0];tst r0,#1;it eq;moveq r0,#0;'
        f'ns_ready:lsrs r7,r0,#8;movs r2,#{LUT_SLOTS + 1};'
        'ns_step:adds r4,r4,r5;'
        f'cmp r4,#0;it lt;movlt r4,#{LUT_SLOTS};'
        f'cmp r4,#{LUT_SLOTS};it gt;movgt r4,#0;'
        'cmp r4,#0;beq ns_done;cmp r7,#0;beq ns_empty;'
        f'subs r0,r4,#1;movw r1,#{CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;ldr r0,[r6,r0];'
        'tst r0,#1;bne ns_done;'
        'subs r2,#1;bne ns_step;ns_empty:movs r4,#0;'
        'ns_done:mov r0,r4;pop {r4-r7,pc};'

        # plut_draw_hud(r0=slot; <0 requests erase).
        # Renders 384x32 RGBA8888 dark pill + 1px border + native 12x24 pure-white text into
        # 256B-aligned hud_pixels, cleans D-cache, and arms OpenVG drawing via ready_banner's hook.
        'plut_draw_hud:push {r4-r11,lr};sub sp,#48;mov r4,r0;'
        f'{c("r5", hud_state)}'
        'cmp r4,#0;bge hud_paint;'
        f'movs r0,#{HUD_ERASE};str r0,[r5,#0];dmb sy;b hud_out;'

        # Format "LUT: OFF" or "LUT XX: <name>" at sp+0..sp+35.
        'hud_paint:mov r0,sp;'
        + c('r1', int.from_bytes(b'LUT ', 'little')) + 'str r1,[r0,#0];'
        'cmp r4,#0;bne hud_fmt_slot;'
        + c('r1', int.from_bytes(b'LUT:', 'little')) + 'str r1,[r0,#0];'
        + c('r1', int.from_bytes(b' OFF', 'little')) + 'str r1,[r0,#4];'
        'movs r1,#0;strb r1,[r0,#8];b hud_fill;'
        'hud_fmt_slot:movs r1,#10;udiv r2,r4,r1;mls r3,r2,r1,r4;'
        'adds r2,#48;strb r2,[r0,#4];adds r3,#48;strb r3,[r0,#5];'
        'movs r1,#58;strb r1,[r0,#6];movs r1,#32;strb r1,[r0,#7];'
        'mov r0,r4;bl plut_slot_name;mov r1,r0;add r0,sp,#8;movs r2,#0;'
        f'hud_scp:ldrb r3,[r1,r2];strb r3,[r0,r2];cmp r3,#0;beq hud_fill;adds r2,#1;cmp r2,#{max_ch - 8};blo hud_scp;'
        'movs r3,#0;strb r3,[r0,r2];'

        # Fill 384x32 RGBA8888 buffer (hud_pixels) with dark pill + 1px bright border.
        f'hud_fill:{c("r6", hud_pixels)}cmp r6,#0;beq hud_out;'
        'mov r7,r6;movs r8,#0;'
        f'hud_bg_row:cmp r8,#{hh};bhs hud_draw_text;'
        f'movs r0,#0;cmp r8,#0;beq hud_is_bd;cmp r8,#{hh - 1};bne hud_fill_ln;'
        'hud_is_bd:movs r0,#1;'
        f'hud_fill_ln:cmp r0,#0;bne hud_bd_val;{c("r2", bg_rgba)}b hud_fill_go;'
        f'hud_bd_val:{c("r2", bd_rgba)}'
        f'hud_fill_go:mov r9,r7;movw r10,#{hw};'
        'hud_fl:str r2,[r9],#4;subs r10,#1;bne hud_fl;'
        f'{c("r2", bd_rgba)}str r2,[r7,#0];movw r1,#{(hw - 1) * 4};str r2,[r7,r1];'
        f'add r7,r7,#{hw * 4};adds r8,#1;b hud_bg_row;'

        # Rasterize native 12x24 pure-white glyphs into hud_pixels (RGBA8888).
        f'hud_draw_text:add r6,r6,#{hty * hw * 4};movs r8,#0;'
        f'hud_ch_loop:cmp r8,#{max_ch};bhs hud_clean;'
        'ldrb r0,[sp,r8];cmp r0,#0;beq hud_clean;'
        f'subs r0,r0,#{first_ch};cmp r0,#{hud_art.CHAR_COUNT};bhs hud_ch_next;'
        f'movs r2,#{hud_art.GLYPH_BYTES};mul r0,r0,r2;{c("r1", font_addr)}add r9,r1,r0;'
        f'movs r1,#{g_step};mul r10,r8,r1;adds r10,#{htx};'
        'movs r11,#0;'
        f'hud_gr:cmp r11,#{g_h};bhs hud_ch_next;'
        'ldrh r3,[r9,r11,lsl #1];cbz r3,hud_gr_next;'
        f'movw r0,#{hw * 4};mul r1,r11,r0;add r1,r6,r1;'
        'movs r0,#0;'
        'hud_gb:movw r12,#0x8000;lsrs r12,r12,r0;tst r3,r12;beq hud_gb_next;'
        f'add r2,r10,r0;{c("r4", fg_rgba)}str r4,[r1,r2,lsl #2];'
        'hud_gb_next:adds r0,#1;cmp r0,#12;blo hud_gb;'
        'hud_gr_next:adds r11,#1;b hud_gr;'
        'hud_ch_next:adds r8,#1;b hud_ch_loop;'

        f'hud_clean:{c("r0", hud_pixels)}{c("r1", hud_art.HUD_PIXEL_BYTES)}{n(CACHE_CLEAN)}dsb sy;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r5,#4];'
        f'movs r0,#{HUD_SHOWING};str r0,[r5,#0];dmb sy;'
        'hud_out:add sp,#48;pop {r4-r11,pc};'

        # plut_blit_str(r0=str_ptr, r1=dst_xy_ptr, r2=stride_bytes, r3=fg_rgba):
        # Rasterizes a NUL-terminated ASCII string in native 12x24 glyphs into an RGBA8888 buffer.
        'plut_blit_str:push {r4-r11,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;movs r8,#0;'
        'bs_loop:ldrb r0,[r4,r8];cmp r0,#0;beq bs_done;'
        f'subs r0,r0,#{first_ch};cmp r0,#{hud_art.CHAR_COUNT};bhs bs_next;'
        f'movs r1,#{hud_art.GLYPH_BYTES};mul r0,r0,r1;{c("r1", font_addr)}add r9,r1,r0;'
        f'movs r1,#{g_step};mul r10,r8,r1;movs r11,#0;'
        f'bs_gr:cmp r11,#{g_h};bhs bs_next;'
        'ldrh r3,[r9,r11,lsl #1];cbz r3,bs_grn;'
        'mul r1,r11,r6;add r1,r5,r1;movs r0,#0;'
        'bs_gb:movw r12,#0x8000;lsrs r12,r12,r0;tst r3,r12;beq bs_gbn;'
        'add r2,r10,r0;str r7,[r1,r2,lsl #2];'
        'bs_gbn:adds r0,#1;cmp r0,#12;blo bs_gb;'
        'bs_grn:adds r11,#1;b bs_gr;'
        'bs_next:adds r8,#1;b bs_loop;'
        'bs_done:pop {r4-r11,pc};'

        # plut_draw_picker(r0=slot; <0 requests erase):
        # Renders the Nikon Picture-Control-style 576x64 i-menu LUT picker (full custom LUT name on top,
        # horizontal 9-tile slot strip with Nikon-yellow active highlight on bottom) into hud_pixels.
        'plut_draw_picker:push {r4-r11,lr};sub sp,#80;mov r4,r0;'
        f'{c("r5", hud_state)}'
        'cmp r4,#0;bge pk_scan;'
        f'movs r0,#{HUD_ERASE_PICKER};str r0,[r5,#0];dmb sy;b pk_out;'
        f'pk_scan:{c("r6", cache_addr)}ldr r0,[r6,#0];tst r0,#1;bne pk_fmt;'
        'movs r0,#0;bl plut_scan_slots;'
        # Format full title "LUT: OFF" or "LUT XX: <custom name>" (up to 42 chars) at sp+0..47.
        'pk_fmt:mov r0,sp;'
        + c('r1', int.from_bytes(b'LUT ', 'little')) + 'str r1,[r0,#0];'
        'cmp r4,#0;bne pk_fmt_slot;'
        + c('r1', int.from_bytes(b'LUT:', 'little')) + 'str r1,[r0,#0];'
        + c('r1', int.from_bytes(b' OFF', 'little')) + 'str r1,[r0,#4];'
        'movs r1,#0;strb r1,[r0,#8];b pk_bg;'
        'pk_fmt_slot:movs r1,#10;udiv r2,r4,r1;mls r3,r2,r1,r4;'
        'adds r2,#48;strb r2,[r0,#4];adds r3,#48;strb r3,[r0,#5];'
        'movs r1,#58;strb r1,[r0,#6];movs r1,#32;strb r1,[r0,#7];'
        'mov r0,r4;bl plut_slot_name;mov r1,r0;add r0,sp,#8;movs r2,#0;'
        f'pk_scp:ldrb r3,[r1,r2];strb r3,[r0,r2];cmp r3,#0;beq pk_bg;adds r2,#1;cmp r2,#{p_max - 8};blo pk_scp;'
        'movs r3,#0;strb r3,[r0,r2];'
        # Fill 576x64 RGBA8888 background + border + horizontal divider at y=31.
        f'pk_bg:{c("r6", hud_pixels)}cmp r6,#0;beq pk_out;'
        'mov r7,r6;movs r8,#0;'
        f'pk_bg_row:cmp r8,#{ph};bhs pk_title;'
        f'cmp r8,#0;beq pk_ln_bd;cmp r8,#31;beq pk_ln_bd;cmp r8,#{ph - 1};beq pk_ln_bd;'
        f'cmp r8,#31;blo pk_ln_top;{c("r2", pk_bot_rgba)}b pk_ln_go;'
        f'pk_ln_top:{c("r2", bg_rgba)}b pk_ln_go;'
        f'pk_ln_bd:{c("r2", bd_rgba)}'
        f'pk_ln_go:mov r9,r7;movw r10,#{pw};'
        'pk_fl:str r2,[r9],#4;subs r10,#1;bne pk_fl;'
        f'{c("r2", bd_rgba)}str r2,[r7,#0];movw r1,#{(pw - 1) * 4};str r2,[r7,r1];'
        f'add r7,r7,#{pw * 4};adds r8,#1;b pk_bg_row;'
        # Blit full custom LUT title on upper half (x=12, y=4).
        f'pk_title:mov r0,sp;{c("r1", (pty * pw + ptx) * 4)}add r1,r6,r1;'
        f'movw r2,#{pw * 4};{c("r3", fg_rgba)}bl plut_blit_str;'
        # Build avail[] list at sp+48..64 (0=OFF + installed slots 1..16) and find sel_idx (r9).
        'add r7,sp,#48;movs r0,#0;strb r0,[r7,#0];movs r8,#1;movs r9,#0;'
        f'movs r10,#1;{c("r11", cache_addr)}'
        f'pk_av:cmp r10,#{LUT_SLOTS};bhi pk_win;'
        f'subs r0,r10,#1;movw r1,#{CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;ldr r0,[r11,r0];'
        'tst r0,#1;beq pk_av_n;'
        'cmp r10,r4;it eq;moveq r9,r8;'
        'strb r10,[r7,r8];adds r8,#1;'
        'pk_av_n:adds r10,#1;b pk_av;'
        # Sliding window: win_start (sp+72), vis (sp+76).
        f'pk_win:cmp r8,#{pt_n};bhi pk_win_sc;'
        'movs r0,#0;str r0,[sp,#72];str r8,[sp,#76];b pk_tiles;'
        f'pk_win_sc:movs r0,#{pt_n};str r0,[sp,#76];'
        'subs r0,r9,#4;cmp r0,#0;it lt;movlt r0,#0;'
        f'subs r1,r8,#{pt_n};cmp r0,r1;it gt;movgt r0,r1;str r0,[sp,#72];'
        # Draw vis tiles across bottom strip.
        'pk_tiles:movs r8,#0;'                              # r8 = tile index t (0..vis-1)
        'pk_tl:ldr r0,[sp,#76];cmp r8,r0;bhs pk_clean;'
        'ldr r0,[sp,#72];add r0,r0,r8;add r1,sp,#48;ldrb r9,[r1,r0];'  # r9 = slot_num
        f'movs r0,#{pt_step};mul r10,r8,r0;adds r10,#{pt_x0};'         # r10 = tx
        # Pick tile colors based on (slot_num == active_slot).
        f'cmp r9,r4;beq pk_tsel;{c("r11", tile_bg_rgba)}{c("r12", tile_bd_rgba)}b pk_tfill;'
        f'pk_tsel:{c("r11", sel_bg_rgba)}{c("r12", fg_rgba)}'
        # Fill 60x26 tile at (r10, pt_y).
        f'pk_tfill:movs r0,#0;{c("r1", pt_y * pw * 4)}add r1,r6,r1;add r1,r1,r10,lsl #2;'
        f'pk_tr:cmp r0,#{pt_h};bhs pk_tstr;'
        f'mov r2,r1;movs r3,#{pt_w};cmp r0,#0;beq pk_tbd;cmp r0,#{pt_h - 1};beq pk_tbd;mov r7,r11;b pk_tc;'
        'pk_tbd:mov r7,r12;'
        'pk_tc:str r7,[r2],#4;subs r3,#1;bne pk_tc;'
        f'str r12,[r1,#0];str r12,[r1,#{(pt_w - 1) * 4}];'
        f'add r1,r1,#{pw * 4};adds r0,#1;b pk_tr;'
        # Format tile label ("OFF" or "01".."16") at sp+68 and blit centered inside tile.
        'pk_tstr:add r0,sp,#68;cmp r9,#0;bne pk_tnum;'
        + c('r1', int.from_bytes(b'OFF\x00', 'little')) + 'str r1,[r0,#0];movs r7,#11;b pk_tblit;'
        'pk_tnum:movs r1,#10;udiv r2,r9,r1;mls r3,r2,r1,r9;'
        'adds r2,#48;strb r2,[r0,#0];adds r3,#48;strb r3,[r0,#1];movs r2,#0;strb r2,[r0,#2];movs r7,#17;'
        f'pk_tblit:add r1,r10,r7;lsls r1,r1,#2;{c("r2", (pt_y + 1) * pw * 4)}add r1,r1,r2;add r1,r6,r1;'
        f'movw r2,#{pw * 4};cmp r9,r4;beq pk_tfg_s;{c("r3", fg_rgba)}b pk_tgo;'
        f'pk_tfg_s:{c("r3", sel_fg_rgba)}'
        'pk_tgo:bl plut_blit_str;adds r8,#1;b pk_tl;'
        f'pk_clean:{c("r0", hud_pixels)}{c("r1", hud_art.PICKER_PIXEL_BYTES)}{n(CACHE_CLEAN)}dsb sy;'
        f'movs r0,#{HUD_PICKER};str r0,[r5,#0];dmb sy;'
        'pk_out:add sp,#80;pop {r4-r11,pc};'

        # plut_hud_tick(): OpenVG draw callback invoked inside ready_banner's 0x103BC4D0 hook!
        # Draws either the 384x32 top Fn+dial HUD (3s timeout) or the 576x64 i-menu LUT picker.
        'plut_hud_tick:push {r4-r7,lr};sub sp,#0x60;'
        'bl plut_popup_tick;'
        f'{c("r4", hud_state)}'
        + flash_boot +
        'ht_vg:ldr r6,[r4,#0];cmp r6,#0;beq ht_done;'
        f'cmp r6,#{HUD_PICKER};beq ht_pk;cmp r6,#{HUD_ERASE_PICKER};beq ht_pk;'
        f'{c("r0", VG_TARGET)}ldrb r0,[r0];cmp r0,#{VG_OSD_TARGET};bne ht_away;'
        f'{c("r0", VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne ht_away;'
        f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq ht_ph_ok;cmp r0,#2;bne ht_away;'
        f'ht_ph_ok:{c("r0", VG_BUSY0)}ldr r0,[r0];cmp r0,#0;bne ht_away;'
        f'{c("r0", VG_BUSY1)}ldr r0,[r0];cmp r0,#0;bne ht_away;'
        f'cmp r6,#{HUD_ERASE};beq ht_erase;'
        f'{c("r0", MS_CLOCK)}ldr r5,[r0];ldr r7,[r4,#4];subs r7,r5,r7;'
        f'{c("r0", timeout_ms)}cmp r7,r0;bhs ht_erase;'
        f'mov r0,sp;{c("r1", hud_desc)}movs r2,#0x5c;{n(0x10199BDC, thumb=False)}'
        f'{c("r0", hud_pixels)}str r0,[sp,#8];'
        f'mov r0,sp;{n(VG_IMAGE)}b ht_done;'
        # The i-menu picker: drawn on the screen layer while the photo i-menu grid shows (view 3,
        # sub-state 0, grid navigation); anywhere else it is erased once and the state goes idle.
        f'ht_pk:{c("r0", VG_TARGET)}ldrb r0,[r0];cmp r0,#{VG_OSD_TARGET};bne ht_done;'
        f'cmp r6,#{HUD_ERASE_PICKER};beq ht_erase_pk;'
        f'{c("r0", VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#{IMENU_VIEW};bne ht_erase_pk;'
        f'{c("r0", IMENU_SUBSTATE)}ldrb r0,[r0];cmp r0,#0;bne ht_erase_pk;'
        f'{c("r0", IMENU_NAV_STATE)}ldrb r0,[r0];cmp r0,#0;bne ht_erase_pk;'
        'ht_picker:'
        f'mov r0,sp;{c("r1", picker_desc)}movs r2,#0x5c;{n(0x10199BDC, thumb=False)}'
        f'{c("r0", hud_pixels)}str r0,[sp,#8];'
        f'mov r0,sp;{n(VG_IMAGE)}b ht_done;'
        'ht_erase:'
        f'movw r0,#{VG_BLEND};{n(VG_GETI)}mov r6,r0;'
        f'movw r0,#{VG_BLEND};movw r1,#{VG_BLEND_SRC};{n(VG_SETI)}'
        f'movw r0,#{hx};str r0,[sp,#0];movw r0,#{480 - hy - hh};str r0,[sp,#4];'
        f'movw r0,#{hw};str r0,[sp,#8];movs r0,#{hh};str r0,[sp,#12];'
        'movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];'
        f'mov r0,sp;{n(VG_RECT)}'
        f'movw r0,#{VG_BLEND};mov r1,r6;{n(VG_SETI)}'
        f'movs r0,#{HUD_IDLE};str r0,[r4,#0];dmb sy;b ht_done;'
        'ht_erase_pk:'
        f'movw r0,#{VG_BLEND};{n(VG_GETI)}mov r6,r0;'
        f'movw r0,#{VG_BLEND};movw r1,#{VG_BLEND_SRC};{n(VG_SETI)}'
        f'movw r0,#{px};str r0,[sp,#0];movw r0,#{480 - py - ph};str r0,[sp,#4];'
        f'movw r0,#{pw};str r0,[sp,#8];movs r0,#{ph};str r0,[sp,#12];'
        'movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];'
        f'mov r0,sp;{n(VG_RECT)}'
        f'movw r0,#{VG_BLEND};mov r1,r6;{n(VG_SETI)}'
        f'movs r0,#{HUD_IDLE};str r0,[r4,#0];dmb sy;b ht_done;'
        f'ht_away:cmp r6,#{HUD_SHOWING};bne ht_done;movs r0,#{HUD_ERASE};str r0,[r4,#0];'
        'ht_done:add sp,#0x60;pop {r4-r7,pc};'

        # plut_picker_on() -> 1 while the picker is up (drawn, or waiting for the next draw).
        'plut_picker_on:'
        f'{c("r0", hud_state)}ldr r0,[r0,#0];subs r0,#{HUD_PICKER};clz r0,r0;lsrs r0,r0,#5;bx lr;'
    )


def _boot_preview_asm(ensure, plut_get, open_slot_fn, hdr_buf, mipu_buf, stock_snap, scan_fn=None, dev_path=0):
    """Load-time (IMU task): if a LUT is selected, read ONLY its 512-byte header (fast,
    no 16-slot scan at boot), populate mipu_buf, bump mipu_gen, and nudge Picture Control
    (0x0526) with a 40ms gap so Nikon's live-view task rebuilds fresh CMAT + TONE + Y2C
    and populates stock_snap + applies the boot LUT cleanly. Always returns 1.

    With scan_fn (the core's plut_scan_slots) the 16 slot headers are cached here first, in
    the loader's task, so the i menu, the LUT page and Fn+dial never scan the card from the
    UI task (a scan there can block it behind other card I/O until the watchdog resets)."""
    scan = f'movs r0,#0;{n(scan_fn)}' if scan_fn else ''
    dev = ''
    if dev_path:
        from ..card import loader as cl
        # Create A:\Z30\WL.DEV (empty) the way the loader creates WL.LOG: enables ReadMem.
        dev = (
            f'sub sp,#48;mov r0,sp;movs r1,#48;{n(cl.MEMSET)}mvn r0,#0;str r0,[sp,#8];'
            f'mov r0,sp;{c("r1", dev_path)}{n(cl.SET_PATH)}'
            f'mov r0,sp;{c("r1", cl.CREATE)}movs r2,#0;{n(cl.OPEN)}{c("r1", cl.SUCCESS)}cmp r0,r1;bne dev_fd;'
            f'mov r0,sp;{n(cl.CLOSE)}b dev_out;'
            f'dev_fd:ldr r0,[sp,#8];cmp r0,#0;blt dev_out;{n(cl.FD_CLOSE)}'
            'dev_out:add sp,#48;'
        )
    return (
        'push {r4-r8,lr};'
        f'{dev}sub sp,#16;'
        f'{scan}{n(ensure)}cmp r0,#0;beq boot_done;{n(plut_get)}cmp r0,#0;beq boot_done;'
        f'ldr r5,[r0,#{ST_SLOT}];cmp r5,#0;beq boot_done;cmp r5,#{LUT_SLOTS};bhi boot_done;'
        f'mov r0,r5;{n(open_slot_fn)}mov r8,r0;cmp r8,#0;blt boot_invalid;'
        f'{c("r6", hdr_buf)}mov r0,r6;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#0];mov r0,r8;mov r1,r6;movw r2,#{YF4_HEADER_BYTES};mov r3,sp;{n(FS_READ)}'
        f'cmp r0,#0;bne boot_close_done;ldr r0,[sp,#0];cmp r0,#{YF4_HEADER_BYTES};bne boot_close_done;'
        f'mov r0,r6;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        + _check_slot_header('r6', 'boot_close_done', 'boot') +
        f'ldr r0,[r6,#{MIPU_BLOCK_OFFSET}];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne boot_no_preview;'
        f'{c("r2", stock_snap + SNAP_SEQ)}ldr r0,[r2];adds r0,#1;str r0,[r2];dmb sy;'
        f'{c("r2", mipu_buf)}movs r0,#0;str r0,[r2,#0];str r0,[r2,#{MIPU_TOTAL_BYTES}];'
        f'str r0,[r2,#{MIPU_TOTAL_BYTES + RGB65_BLOCK_BYTES}];dmb sy;'
        f'add r0,r6,#{MIPU_BLOCK_OFFSET + 4};adds r1,r2,#4;movs r3,#{(MIPU_TOTAL_BYTES - 4) // 4};'
        'boot_cp:ldr r7,[r0],#4;str r7,[r1],#4;subs r3,#1;bne boot_cp;'
        f'ldr r0,[r6,#{MIPU_BLOCK_OFFSET + 4}];tst r0,#{MIPU_FLAG_RGB65};beq boot_rg_done;'
        f'mov r0,r6;movw r1,#{RGB65_EXT_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#0];mov r0,r8;mov r1,r6;movw r2,#{RGB65_EXT_BYTES};mov r3,sp;{n(FS_READ)}'
        f'cmp r0,#0;bne boot_rg_done;ldr r0,[sp,#0];cmp r0,#{RGB65_EXT_BYTES};bne boot_rg_done;'
        f'mov r0,r6;movw r1,#{RGB65_EXT_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'ldr r0,[r6,#0];{c("r1", RGB65_MAGIC)}cmp r0,r1;bne boot_rg_done;'
        f'{c("r2", mipu_buf)}mov r0,r6;add r1,r2,#{MIPU_TOTAL_BYTES};movs r3,#{RGB65_EXT_BYTES // 4};'
        'boot_rcp:ldr r7,[r0],#4;str r7,[r1],#4;subs r3,#1;bne boot_rcp;'
        f'boot_rg_done:mov r0,r8;{n(FS_CLOSE)}'
        f'{c("r2", mipu_buf)}dmb sy;{c("r0", MIPU_MAGIC)}str r0,[r2,#0];dmb sy;'
        f'{c("r4", stock_snap)}ldr r0,[r4,#{SNAP_GEN}];adds r0,#1;str r0,[r4,#{SNAP_GEN}];'
        f'{c("r1", stock_snap + STOCK_SNAP_BYTES)}str r0,[r1,#{SNAP_GEN}];dmb sy;'
        f'{c("r1", stock_snap + SNAP_SEQ)}ldr r0,[r1];adds r0,#1;str r0,[r1];dmb sy;'
        # Never call PROP_SET(0x0526) or RTOS_SLEEP from the IMU task during on_load:
        # calling the UI/property setter 0.5 s into boot can deadlock the shooting/UI
        # controller before WL.PATCH finishes loading. mipu_lv_hit picks up mipu_gen safely.
        'b boot_done;'
        f'boot_no_preview:mov r0,r8;{n(FS_CLOSE)}b boot_done;'
        f'boot_close_done:mov r0,r8;{n(FS_CLOSE)}'
        f'boot_invalid:{n(plut_get)}cmp r0,#0;beq boot_done;ldr r1,[r0];cmp r1,r5;bne boot_done;movs r1,#0;str r1,[r0];'
        'boot_done:movs r0,#1;add sp,#16;pop {r4-r8,pc};'
    )


BOOT_NUDGE_BYTES = 352
BOOT_NUDGE_AFTER_MS = 2000  # 2 s after boot: WL.PATCH loaded and camera settled in live view


def _boot_nudge_tick_asm(mipu_buf, stock_snap, done_addr, np3_mipu_buf=0):
    """One-shot IMU-task tick (card builds): once the camera settles in live view
    (>= BOOT_NUDGE_AFTER_MS, VG_UI_PHASE in {1, 2}, VG_VIEW_KIND == 0, AF idle), if a boot
    LUT is loaded in mipu_buf (or np3_mipu_buf) and stock_snap still lacks TONE_LUT (SNAP_FLAGS bit 0 == 0),
    nudge Picture Control (0x0526) once so live view rebuilds and applies the boot LUT.
    """
    np3_chk = '' if not np3_mipu_buf else (
        f'{c("r5", np3_mipu_buf)}ldr r0,[r5,#0];{c("r1", MIPU_MAGIC)}cmp r0,r1;beq bn_have;'
    )
    return (
        'push {r4-r6,lr};'
        f'{c("r4", done_addr)}ldr r0,[r4];cmp r0,#0;bne bn_done;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];{c("r1", BOOT_NUDGE_AFTER_MS)}cmp r0,r1;blo bn_done;'
        f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq bn_ph_ok;cmp r0,#2;bne bn_done;'
        f'bn_ph_ok:{c("r0", VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne bn_done;'
        f'{c("r0", AF_WORKING)}ldr r0,[r0];cmp r0,#0;bne bn_done;'
        f'{c("r5", mipu_buf)}ldr r0,[r5,#0];{c("r1", MIPU_MAGIC)}cmp r0,r1;beq bn_have;'
        + np3_chk + 'b bn_mark;'
        f'bn_have:{c("r5", stock_snap)}ldr r0,[r5,#{SNAP_FLAGS}];tst r0,#1;bne bn_mark;'
        'ldrex r0,[r4];cmp r0,#0;bne bn_clrex;'
        'movs r1,#1;strex r2,r1,[r4];cmp r2,#0;bne bn_done;dmb sy;'
        f'ldr r0,[r5,#{SNAP_GEN}];adds r0,#1;str r0,[r5,#{SNAP_GEN}];'
        f'{c("r1", stock_snap + STOCK_SNAP_BYTES)}str r0,[r1,#{SNAP_GEN}];dmb sy;'
        f'{c("r0", PICTURE_CONTROL_KEY)}{n(PROP_GET)}mov r6,r0;'
        f'movs r1,#1;cmp r6,#1;it eq;moveq r1,#2;{c("r0", PICTURE_CONTROL_KEY)}{n(PROP_SET)}'
        f'movs r0,#20;{n(RTOS_SLEEP)}'
        f'{c("r0", PICTURE_CONTROL_KEY)}mov r1,r6;{n(PROP_SET)}'
        'b bn_done;'
        'bn_clrex:clrex;b bn_done;'
        'bn_mark:movs r0,#1;str r0,[r4];dmb sy;'
        'bn_done:pop {r4-r6,pc};'
    )


def _hook_asm(get, state_offset, mipu_buf=0, track_failure=False, notice=0):
    """photo_lut_hook(r0=args, r1=ctx, r2=site): called from 0x10096EE6 gate. notice = the dialog's
    state block when it can show "LUT not applied" (0 without)."""
    from .photo_lut_ui import FAILED_SLOT, SHOT_LIST, SHOT_RECORD_BYTES, SHOT_RECORDS
    # mipu_buf holds the selected slot's parameters: they say nothing about another slot's file.
    direct_isp_skip = '' if not mipu_buf else (
        f'ldr r0,[r7,#{ST_SLOT}];cmp r0,r8;bne slot_cpu;'
        f'{c("r0", mipu_buf)}ldr r1,[r0,#0];{c("r2", MIPU_MAGIC)}cmp r1,r2;bne slot_cpu;'
        f'ldr r1,[r0,#4];tst r1,#{MIPU_FLAG_DIRECT_ISP};bne slot_off_rel;'
        'slot_cpu:'
    )
    # One still on screen is left to run out; one whose time is up but that could not be erased yet
    # (a menu over the live view) is shown again after that (+0 = 2, see plut_popup_tick).
    ask_notice = '' if not notice else (
        f'{c("r0", notice)}{c("r1", MS_CLOCK)}ldr r1,[r1];ldr r2,[r0,#{P_NOTICE}];cmp r2,#2;bne ASK;'
        f'ldr r2,[r0,#{P_NOTICE_MS}];subs r2,r1,r2;movw r3,#{NOTICE_MS};cmp r2,r3;blo ASKED;movs r2,#2;str r2,[r0,#0];'
        f'ASK:str r1,[r0,#{P_NOTICE_MS}];dmb sy;movs r1,#1;str r1,[r0,#{P_NOTICE}];ASKED:')
    return (
        # Frame: [0..47] the kernel's descriptor, [48..60] times and result, [64] this photo's record.
        'photo_lut_hook:push {r4-r11,lr};sub sp,#72;'
        'mov r4,r0;mov r5,r1;mov r6,r2;'
        f'{n(get)}cmp r0,#0;beq hook_out;'
        f'{c("r1", state_offset)}add r7,r0,r1;'
        # One LUT a photo. Its first image (the main one; the full-size preview of a RAW-only photo)
        # opens a record that says "none" until the LUT is on it; the later images of the same
        # capture context follow the record, whatever was selected meanwhile.
        f'ldr r8,[r7,#{ST_SLOT}];movs r0,#0;str r0,[sp,#64];bl shot_find;{c("r0", SITE_MAIN)}cmp r6,r0;beq shot_new;'
        f'{c("r0", SITE_SECOND)}cmp r6,r0;bne shot_known;ldr.w r0,[r5,#{INFO_FIELD}];cmp r0,#0;beq shot_known;'
        f'ldrb.w r0,[r0,#{KIND_OFFSET}];cmp r0,#{KIND_RAW};beq shot_new;cmp r0,#{KIND_RAW_JPEG};beq shot_known;'
        # A new photo of a kind that gets no LUT here: the context's record is an old one.
        'cmp r3,#0;beq shot_ok;movs r0,#0;str r0,[r3,#0];b shot_ok;'
        # Its own record, else the one idle for longest (r2 = its age, r3).
        f'shot_new:cmp r3,#0;bne shot_open;{c("r0", MS_CLOCK)}ldr r0,[r0];addw r1,r7,#{SHOT_LIST};mov r3,r1;'
        f'movs r2,#0;movs r12,#{SHOT_RECORDS};'
        'sn_next:ldr lr,[r1,#8];sub lr,r0,lr;cmp lr,r2;itt hi;movhi r2,lr;movhi r3,r1;'
        f'adds r1,#{SHOT_RECORD_BYTES};subs r12,r12,#1;bne sn_next;'
        f'shot_open:str r5,[r3,#0];movs r0,#0;str r0,[r3,#4];{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r3,#8];str r3,[sp,#64];b shot_ok;'
        f'shot_known:cmp r3,#0;beq shot_ok;{c("r0", MS_CLOCK)}ldr r0,[r0];ldr r1,[r3,#8];subs r1,r0,r1;'
        f'movw r2,#{SHOT_WINDOW_MS};cmp r1,r2;bhi shot_ok;str r0,[r3,#8];str r3,[sp,#64];ldr r8,[r3,#4];'
        # Nothing for this photo, but a LUT is selected: leave its table alone.
        f'cmp r8,#0;bne shot_ok;ldr r0,[r7,#{ST_SLOT}];cmp r0,#0;bne hook_out;'
        'shot_ok:cmp r8,#0;bne slot_active;'
        # Slot is OFF (or Direct-ISP): if we still hold a 64 MiB lease and are not busy, release it.
        f'slot_off_rel:ldr r0,[r7,#{ST_WRAPPER}];cmp r0,#0;beq hook_out;'
        f'add r0,r7,#{ST_BUSY};ldrex r1,[r0];cmp r1,#0;bne hook_clrex;'
        'movs r2,#1;strex r3,r2,[r0];cmp r3,#0;bne hook_out;dmb sy;'
        'mov r0,r7;bl plut_release_pool;'
        f'dmb sy;movs r0,#0;str r0,[r7,#{ST_BUSY}];b hook_out;'
        'hook_clrex:clrex;b hook_out;'
        # r3 = the record of context r5, or 0 (r0-r2 used).
        f'shot_find:addw r3,r7,#{SHOT_LIST};movs r1,#{SHOT_RECORDS};'
        f'sf_next:ldr r0,[r3,#0];cmp r0,r5;beq sf_ret;adds r3,#{SHOT_RECORD_BYTES};subs r1,#1;bne sf_next;movs r3,#0;sf_ret:bx lr;'
        # The table is taken for a moment (a pool release): this image goes without its LUT.
        'busy_held:clrex;cmp r9,#0;bne hook_out;' + ask_notice.replace('ASK', 'busy_ask') + 'b hook_out;'

        f'slot_active:cmp r8,#{LUT_SLOTS};bhi hook_out;'
        + direct_isp_skip +
        f'ldr.w r0,[r5,#{INFO_FIELD}];cmp r0,#0;beq hook_out;'
        f'ldrb.w r1,[r0,#{KIND_OFFSET}];movs r9,#0;'
        f'{c("r0", SITE_MAIN)}cmp r6,r0;bne chk_second;'
        f'cmp r1,#{KIND_JPEG};beq site_ok;cmp r1,#{KIND_RAW_JPEG};beq site_ok;b hook_out;'
        f'chk_second:{c("r0", SITE_SECOND)}cmp r6,r0;bne chk_prev_a;'
        f'cmp r1,#{KIND_RAW};beq site_ok;'
        f'cmp r1,#{KIND_RAW_JPEG};bne hook_out;'
        # RAW+JPEG at SITE_SECOND (NEF full-size preview): stock encodes [ctx+0x310] when
        # non-null, else falls back to [ctx+0x30C] (already LUT-processed at SITE_MAIN).
        f'ldr.w r0,[r5,#{SECOND_PLANE_FIELD}];cmp r0,#0;beq hook_out;'
        f'ldr.w r2,[r5,#{MAIN_PLANE_FIELD}];cmp r0,r2;beq hook_out;'
        'movs r9,#1;b site_ok;'
        # Previews: SITE_PREV_A runs once for JPEG / RAW+JPEG; SITE_PREV_B/C run for JPEG,
        # RAW+JPEG (twice on the same plane: r5=0 sets [out+0x14/0x18]=1, then r5=1), and RAW.
        f'chk_prev_a:{c("r0", SITE_PREV_A)}cmp r6,r0;bne chk_prev_b;'
        f'cmp r1,#{KIND_JPEG};beq prev_ok;cmp r1,#{KIND_RAW_JPEG};beq prev_ok;b hook_out;'
        f'chk_prev_b:{c("r0", SITE_PREV_B)}cmp r6,r0;bne chk_prev_c;'
        f'movs r2,#{PREV_B_DONE_OFFSET};b chk_prev_bc;'
        f'chk_prev_c:{c("r0", SITE_PREV_C)}cmp r6,r0;bne hook_out;'
        f'movs r2,#{PREV_C_DONE_OFFSET};'
        f'chk_prev_bc:cmp r1,#{KIND_JPEG};beq prev_ok;cmp r1,#{KIND_RAW};beq prev_ok;'
        f'cmp r1,#{KIND_RAW_JPEG};bne hook_out;'
        f'ldr.w r0,[r5,#{OUT_BLOCK_FIELD}];cmp r0,#0;beq prev_ok;'
        'ldr r0,[r0,r2];cmp r0,#0;bne hook_out;'
        'prev_ok:movs r9,#1;'

        # Acquire busy guard so pool teardown cannot free our table mid-frame.
        f'site_ok:add r0,r7,#{ST_BUSY};ldrex r1,[r0];cmp r1,#0;bne busy_held;'
        'movs r2,#1;strex r3,r2,[r0];cmp r3,#0;bne site_ok;dmb sy;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp,#32];'
        f'ldr r0,[r7,#{ST_CALLS}];adds r0,#1;str r0,[r7,#{ST_CALLS}];'

        # Validate image descriptor at args[0].
        'ldr r10,[r4,#0];cmp r10,#0;beq err_desc;'
        'ldrb r11,[r10,#0];cmp r11,#1;beq fmt_ok;cmp r11,#2;bne err_desc;'
        'fmt_ok:ldrh r0,[r10,#2];str r0,[sp,#16];'   # ys
        'ldrh r1,[r10,#4];str r1,[sp,#20];'          # cs
        'ldrh r2,[r10,#10];str r2,[sp,#8];'          # width
        'ldrh r3,[r10,#12];str r3,[sp,#12];'         # rows
        'cmp r9,#0;bne no_rec_size;'
        f'orr r1,r2,r3,lsl #16;str r1,[r7,#{ST_SIZE}];str r6,[r7,#{ST_SITE}];'
        'no_rec_size:cmp r2,#16;blo err_desc;cmp r2,#8192;bhi err_desc;'
        'tst r2,#1;bne err_desc;'
        'cmp r3,#8;blo err_desc;cmp r3,#8192;bhi err_desc;'
        'cmp r11,#2;bne no_even_h;tst r3,#1;bne err_desc;'
        'no_even_h:ldr r0,[sp,#16];cmp r0,r2;blo err_desc;'
        'ldr r1,[sp,#20];cmp r1,r2;blo err_desc;'
        'ldr r0,[r10,#20];str r0,[sp,#0];'           # yb
        'ldr r1,[r10,#24];str r1,[sp,#4];'           # cb
        'cmp r0,#0;beq err_desc;cmp r1,#0;beq err_desc;'
        'orr r2,r0,r1;tst r2,#3;bne err_desc;'

        # Check Y plane pages via ATS1CPW and save plane span in [sp,#36].
        'ldr r0,[sp,#0];ldr r1,[sp,#12];subs r1,#1;ldr r2,[sp,#16];mla r1,r1,r2,r0;ldr r2,[sp,#8];add r1,r1,r2;'
        'cmp r1,r0;bls err_desc;subs r2,r1,r0;str r2,[sp,#36];'
        f'add r2,r7,#{ST_PAR};bl plut_check_pages;'
        'cmp r0,#0;beq err_mode;cmp r0,#0x100;beq err_trans;cmp r0,#0x200;beq err_mem;'
        'subs r0,#1;str r0,[sp,#28];'                # cached = (pages == 2)

        # Check UV plane pages via ATS1CPW and save plane span in [sp,#40].
        'ldr r0,[sp,#4];ldr r1,[sp,#12];cmp r11,#2;it eq;lsreq r1,r1,#1;'
        'subs r1,#1;ldr r2,[sp,#20];mla r1,r1,r2,r0;ldr r2,[sp,#8];add r1,r1,r2;'
        'cmp r1,r0;bls err_desc;subs r2,r1,r0;str r2,[sp,#40];'
        # Reject any Y/UV overlap: [yb, yb+ylen) and [cb, cend) intersect iff yb < cend && cb < yend.
        # Covers same base and UV below Y (the old check only caught cb inside Y).
        'ldr r2,[sp,#0];cmp r2,r1;bhs no_ov;ldr r3,[sp,#36];add r3,r3,r2;cmp r0,r3;blo err_desc;'
        'no_ov:movs r2,#0;bl plut_check_pages;'
        'cmp r0,#0;beq err_mode;cmp r0,#0x100;beq err_trans;cmp r0,#0x200;beq err_mem;'
        'cmp r0,#2;bne uv_cache_done;movs r0,#1;str r0,[sp,#28];'

        # Ensure the 64 MiB .YF4 table for slot r8 is resident in image pool.
        'uv_cache_done:mov r0,r7;mov r1,r8;bl plut_ensure_loaded;'
        # A slot chosen during the load is for the next photo: this one keeps r8, and the later
        # choice is not blamed for it. Only a bad or missing file marks the slot as failed (the idle
        # task then goes back to the previous choice); without 64 MiB free just this photo goes without.
        + (f'ldr r1,[r7,#{ST_SLOT}];cmp r1,r8;bne fail_kept;movs r1,#0;cmp r0,#{R_OK};beq fail_set;'
           f'cmp r0,#{R_FS_OPEN};blo fail_kept;cmp r0,#{R_FS_READ};bhi fail_kept;mov r1,r8;'
           f'fail_set:str r1,[r7,#{FAILED_SLOT}];fail_kept:' if track_failure else '') +
        'cmp r0,#1;bne err_code;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp,#48];'
        f'ldr r0,[r7,#{ST_TABLE}];str r0,[sp,#24];'

        # Batch plane cache clean+invalidate once before LUT transform (in 256 KiB chunks).
        'ldr r0,[sp,#28];cbz r0,no_pre_ci;'
        f'ldr r0,[sp,#0];ldr r1,[sp,#36];{c("r2", CACHE_CLEAN_INVALIDATE | 1)}bl plut_cache_range;'
        f'ldr r0,[sp,#4];ldr r1,[sp,#40];{c("r2", CACHE_CLEAN_INVALIDATE | 1)}bl plut_cache_range;'

        # Apply the DLTP table in place: kernel 0 NV16, 1 NV12.
        f'no_pre_ci:{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp,#52];'
        f'ldr r0,[r7,#{ST_STRENGTH}];cmp r0,#3;it hi;movhi r0,#0;'
        + {'off': '', 'on': 'orr r0,r0,#0x100;',
           'ab': f'ldr r1,[r7,#{ST_COUNT}];and r1,r1,#1;orr r0,r0,r1,lsl #8;'}[KERNEL_PLD] +
        'str r0,[sp,#44];'
        'movs r1,#0;cmp r11,#2;it eq;moveq r1,#1;'
        'mov r0,sp;mov r2,r11;mov r3,r10;bl plut_split;str r0,[sp,#60];'
        # Batch plane cache clean once after LUT transform (in 256 KiB chunks).
        f'apply_done:{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp,#56];'
        'ldr r0,[sp,#28];cbz r0,no_post_cl;'
        f'ldr r0,[sp,#0];ldr r1,[sp,#36];{c("r2", CACHE_CLEAN | 1)}bl plut_cache_range;'
        f'ldr r0,[sp,#4];ldr r1,[sp,#40];{c("r2", CACHE_CLEAN | 1)}bl plut_cache_range;'
        f'no_post_cl:movs r0,#{R_OK};b record_done;'

        f'err_desc:movs r0,#{R_DESCRIPTOR};b record_done;'
        f'err_mode:movs r0,#{R_MODE};b record_done;'
        f'err_trans:movs r0,#{R_TRANSLATION};b record_done;'
        f'err_mem:movs r0,#{R_MEMORY};b record_done;'
        'err_code:'
        'record_done:cmp r9,#0;bne release_busy;'
        f'str r0,[r7,#{ST_CODE}];cmp r0,#{R_OK};beq shot_good;'
        # The first image got no LUT: neither do the others (they show in playback), and say so.
        + ask_notice.replace('ASK', 'fail_ask') +
        'b release_busy;shot_good:ldr r3,[sp,#64];ldr r0,[r3,#0];cmp r0,r5;it eq;streq r8,[r3,#4];'
        # r4, r8, r10, r11 are free past this point. r0 = mode word.
        f'ldr r0,[sp,#44];ldr r2,[r7,#{ST_SHIFT}];orr r0,r0,r2,lsl #8;orr r0,r0,r8,lsl #16;'
        # Bits 24..31: strips the worker did (saturated; ST_PEER keeps the flags).
        f'ldr r2,[sp,#60];str r2,[r7,#{ST_PEER}];ubfx r2,r2,#0,#16;usat r2,#8,r2;orr r0,r0,r2,lsl #24;'
        f'{c("r1", MS_CLOCK)}ldr r1,[r1];'
        # Segments from the four timestamps [sp,#32] start, #48 loaded, #52 pre, #56 kernel; r1 = now.
        'ldr r3,[sp,#32];ldr r2,[sp,#48];subs r4,r2,r3;'     # r4 load
        'ldr r9,[sp,#52];subs r12,r9,r2;'                    # r12 pre-cache (r5, r6: context, site)
        'ldr r2,[sp,#56];subs r8,r2,r9;'                     # r8 kernel
        'subs r10,r1,r2;subs r11,r1,r3;'                     # r10 post-cache, r11 total
        f'str r4,[r7,#{ST_T_LOAD}];str r12,[r7,#{ST_T_PRE}];str r8,[r7,#{ST_T_KERNEL}];'
        f'str r10,[r7,#{ST_T_POST}];str r11,[r7,#{ST_MS}];'
        f'ldr r1,[r7,#{ST_COUNT}];adds r1,#1;str r1,[r7,#{ST_COUNT}];'
        f'ldr r2,[r7,#{ST_HIST_POS}];and r2,r2,#{HIST_ENTRIES - 1};add r3,r7,r2,lsl #5;'
        f'adds r2,#1;and r2,r2,#{HIST_ENTRIES - 1};str r2,[r7,#{ST_HIST_POS}];add r3,r3,#{ST_HIST};'
        f'ldr r2,[r7,#{ST_SIZE}];str r1,[r3,#0];str r2,[r3,#4];str r0,[r3,#8];str r11,[r3,#12];'
        'str r4,[r3,#16];str r12,[r3,#20];str r8,[r3,#24];str r10,[r3,#28];'
        # (The record is another photo's by now when that one took it over.)
        f'release_busy:ldr r3,[sp,#64];cmp r3,#0;beq rb_unlock;ldr r0,[r3,#0];cmp r0,r5;bne rb_unlock;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r3,#8];'
        f'rb_unlock:dmb sy;movs r0,#0;str r0,[r7,#{ST_BUSY}];'
        'hook_out:add sp,#72;pop {r4-r11,pc};'
    )


def _gate_asm(hooks):
    if isinstance(hooks, int):
        hooks = (hooks,)
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq gate_hit;' for site in date_stamp.CALL_SITES)
    calls = ''.join(f'ldr r0,[sp];mov r1,r4;mov r2,r5;{n(h)}' for h in hooks)
    return (
        f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b gate_out;'
        f'gate_hit:{calls}'
        f'gate_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {date_stamp.RESUME | 1};'
    )


def _is_empty_gate_asm(get, state_offset, release_fn):
    """Hook at 0x100CC704 (post-check unlock, r0=is_empty, r5=pool_idx): if not empty,
    unlock, release our 64 MiB lease if held in r5, and re-check emptiness."""
    return (
        f'mov r4,r0;mov r0,r5;{n(0x100CC878)}'
        'cmp r4,#0;bne emp_out;'
        f'{n(get)}cmp r0,#0;beq emp_out;'
        f'{c("r1", state_offset)}add r1,r0,r1;'
        f'ldr r2,[r1,#{ST_WRAPPER}];cmp r2,#0;beq emp_out;'
        f'ldr r2,[r1,#{ST_POOL_IDX}];cmp r2,r5;bne emp_out;'
        f'add r2,r1,#{ST_BUSY};ldrex r3,[r2];cmp r3,#0;bne emp_clrex;'
        'movs r0,#1;strex r3,r0,[r2];cmp r3,#0;bne emp_out;dmb sy;'
        f'push {{r1,r2}};mov r0,r1;{n(release_fn)}pop {{r1,r2}};'
        'dmb sy;movs r0,#0;str r0,[r2];'
        f'mov r0,r5;{n(0x100CC890)}mov r0,r5;{n(0x100CC6B6)}mov r4,r0;mov r0,r5;{n(0x100CC878)}'
        'b emp_out;'
        'emp_clrex:clrex;'
        'emp_out:'
        f'.balign 4;ldr.w pc,[pc,#0];.word {POOL_IS_EMPTY_RESUME | 1};'
    )


def _teardown_gate_asm(get, state_offset, release_fn):
    """Hook at 0x100CC710(r0=pool_idx): release our 64 MiB lease before pool deactivation."""
    return (
        'push {r0-r3,r4,lr};mov r4,r0;'
        f'{n(get)}cmp r0,#0;beq td_out;'
        f'{c("r1", state_offset)}add r1,r0,r1;'
        f'ldr r2,[r1,#{ST_WRAPPER}];cmp r2,#0;beq td_out;'
        f'ldr r2,[r1,#{ST_POOL_IDX}];cmp r2,r4;bne td_out;'
        f'add r2,r1,#{ST_BUSY};ldrex r3,[r2];cmp r3,#0;bne td_clrex;'
        'movs r0,#1;strex r3,r0,[r2];cmp r3,#0;bne td_out;dmb sy;'
        f'push {{r1,r2}};mov r0,r1;{n(release_fn)}pop {{r1,r2}};'
        'dmb sy;movs r0,#0;str r0,[r2];b td_out;'
        'td_clrex:clrex;'
        'td_out:pop {r0-r3,r4,lr};'
        f'push {{r4,r5,r6,lr}};movs r4,#1;mov r6,r0;{n(0x100CC890)}'
        f'.balign 4;ldr.w pc,[pc,#0];.word {POOL_TEARDOWN_RESUME | 1};'
    )


def _pool_listener_asm(get, state_offset, release_fn):
    """Core pool listener(r0=pool_idx): the teardown gate's release logic without the stock prologue."""
    return (
        'push {r4,lr};mov r4,r0;'
        f'{n(get)}cmp r0,#0;beq pl_out;'
        f'{c("r1", state_offset)}add r1,r0,r1;'
        f'ldr r2,[r1,#{ST_WRAPPER}];cmp r2,#0;beq pl_out;'
        f'ldr r2,[r1,#{ST_POOL_IDX}];cmp r2,r4;bne pl_out;'
        f'add r2,r1,#{ST_BUSY};ldrex r3,[r2];cmp r3,#0;bne pl_clrex;'
        'movs r0,#1;strex r3,r0,[r2];cmp r3,#0;bne pl_out;dmb sy;'
        f'push {{r1,r2}};mov r0,r1;{n(release_fn)}pop {{r1,r2}};'
        'dmb sy;movs r0,#0;str r0,[r2];b pl_out;'
        'pl_clrex:clrex;'
        'pl_out:pop {r4,pc};'
    )


def _mipu_hook_asm(get, state_offset, mipu_buf, stock_snap, hud_state=None, tick_fn=None, popup_tick=None,
                   np3_mipu_buf=0):
    """Hook at 0x100C93B6(r0=mipu_handle, r1=param_struct, r2, r3) for 60fps MIPU Live View LUT preview.

    Only intercepts the 5 Live View / Video return addresses (MIPU0/1 init 0x42180802 and
    per-frame refresh 0x100C9FBE/0x100C9FD2). Still photo capture (0x42180801) passes
    straight through untouched so the exact 64 MiB .YF4 3D LUT runs cleanly at 0x10096EE6.
    Snapshots stock TONE_LUT and Y2C_GAIN whenever LV_START or a Picture Control refresh passes
    them non-null, so steady AWB LV_REFRESH frames (where stock clears +0x5C/+0x78) can still
    compose or restore all 3 tables (CMAT + TONE + Y2C) identically to LV_START!
    """
    def cur(reg):
        """reg = the snapshot block of the instance being served (per-call stack slot in plut_mipu_overlay)."""
        return f'ldr {reg},[sp,#536];'

    lv_checks = ''.join(f'{c("r12", site)}cmp lr,r12;beq mipu_lv_hit;' for site in MIPU_LV_RETURN_SITES)
    still_checks = ''.join(f'{c("r12", site)}cmp lr,r12;beq mipu_still_chk;' for site in MIPU_STILL_RETURN_SITES)
    hud_check = ''
    if hud_state and tick_fn:
        hud_check = (
            f'{c("r0", hud_state)}ldr r1,[r0,#8];cbz r1,mipu_hud_ok;'
            f'{n(tick_fn)}'
            'mipu_hud_ok:'
        )
    # Every MIPU call (live view runs it each frame) first lets the capture dialog time out.
    popup = f'push {{r0-r5,r12,lr}};{n(popup_tick)}pop {{r0-r5,r12,lr}};' if popup_tick else ''
    return (
        f'mipu_gate:{popup}{lv_checks}{still_checks}'
        # Diagnostics (block 1 +SNAP_DIAG): stock parameter applies from other sites:
        # +0 calls passing TONE, +4 last such caller, +8 all calls, +12 last caller.
        'mipu_other:push {r0-r3};'
        f'{c("r3", stock_snap + STOCK_SNAP_BYTES + SNAP_DIAG)}ldr r2,[r3,#8];adds r2,#1;str r2,[r3,#8];str lr,[r3,#12];'
        'ldr r2,[r1,#0x5c];cbz r2,ng_skip;ldr r2,[r3];adds r2,#1;str r2,[r3];str lr,[r3,#4];'
        'ng_skip:pop {r0-r3};'
        'mipu_call_stock:'
        'push.w {r4-r8,lr};mov r5,r1;mov r4,r0;mov.w r7,#0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {MIPU_APPLY_RESUME | 1};'

        # Still Capture (0x42180801) gate: intercept when Photo LUT Direct-ISP or Cloud Color (NP3) is active.
        'mipu_still_chk:push {r0,r1};'
        f'{c("r0", mipu_buf)}ldr r1,[r0,#0];{c("r12", MIPU_MAGIC)}cmp r1,r12;bne still_chk_np3;'
        f'ldr r1,[r0,#4];tst r1,#{MIPU_FLAG_DIRECT_ISP};bne still_go;'
        'still_chk_np3:'
        + ('' if not np3_mipu_buf else (
            f'{c("r0", np3_mipu_buf)}ldr r1,[r0,#0];{c("r12", MIPU_MAGIC)}cmp r1,r12;bne still_no;'
            f'ldr r1,[r0,#4];tst r1,#{MIPU_FLAG_DIRECT_ISP};bne still_go;'
        ))
        + 'still_no:pop {r0,r1};b mipu_other;'
        'still_go:pop {r0,r1};'
        'mipu_still_hit:push {r4-r8,lr};mov r4,r0;mov r5,r1;'
        'bl mipu_call_stock;'
        'mov r6,r0;cmp r6,#0;bne still_ret;'
        'ldrb r0,[r4,#4];cmp r0,#1;bne still_go2;ldr r0,[r5,#0xcc];cmp r0,#0;bne still_ret;'
        # One complete parameter set for the whole call (#93); none yet: the shared buffer.
        f'still_go2:{c("r0", stock_snap + SNAP_STILL_PRM)}bl plut_take;cmp r0,#0;bne still_have;'
        f'{c("r0", mipu_buf)}'
        f'still_have:mov r7,r0;ldr r1,[r7,#0];{c("r2", MIPU_MAGIC)}cmp r1,r2;bne still_try_np3;'
        f'ldr r1,[r7,#4];tst r1,#{MIPU_FLAG_DIRECT_ISP};beq still_try_np3;'
        f'{n(get)}cmp r0,#0;beq still_try_np3;'
        f'{c("r1", state_offset)}add r0,r0,r1;'
        f'ldr r1,[r0,#{ST_SLOT}];cmp r1,#0;beq still_try_np3;cmp r1,#{LUT_SLOTS};bhi still_try_np3;'
        f'ldr r2,[r0,#{ST_STRENGTH}];cmp r2,#3;it hi;movhi r2,#0;'
        'mov r0,r4;mov r1,r5;orr r3,r7,#1;bl plut_mipu_overlay;b still_ret;'
        # Photo LUT OFF: standalone Cloud Color (np3_mipu_buf) at full strength. The two are
        # exclusive, so a chosen LUT slot never lets Cloud Color through (no stacking on a DLTP LUT).
        'still_try_np3:'
        + ('' if not np3_mipu_buf else (
            f'{n(get)}cmp r0,#0;beq still_np3_go;{c("r1", state_offset)}add r0,r0,r1;'
            f'ldr r1,[r0,#{ST_SLOT}];cmp r1,#0;bne still_ret;'
            f'still_np3_go:{c("r0", np3_mipu_buf)}ldr r1,[r0,#0];{c("r2", MIPU_MAGIC)}cmp r1,r2;bne still_ret;'
            f'ldr r1,[r0,#4];tst r1,#{MIPU_FLAG_DIRECT_ISP};beq still_ret;'
            f'mov r0,r4;mov r1,r5;movs r2,#0;{c("r3", np3_mipu_buf)}orr r3,r3,#1;bl plut_mipu_overlay;'
        ))
        + 'still_ret:mov r0,r6;pop {r4-r8,pc};'

        # A new generation (LUT switched) on a frame that passes no TONE / Y2C / HSL: hand the
        # stock this instance's snapshot tables, as a Picture Control change does, so the stock
        # writes them inside its own apply and the overlay below composes on top. Tables written
        # only after the apply do not take (device 2026-12-09: the LV-start compose, where the
        # stock passed TONE in the same call, showed the full LUT; an i-menu switch, composed
        # from the snapshot after the apply, only showed the CMAT change). The stock walks 22
        # HSL slots (0x100C969C), our snapshot keeps 12: those go through a 22-entry array on
        # this frame. r8 = injected mask; the pointers are cleared again after the overlay.
        'mipu_lv_hit:push {r4-r8,lr};sub sp,#96;mov r4,r0;mov r5,r1;movs r8,#0;push {r2,r3};'
        f'ldrb r0,[r4,#4];cmp r0,#1;bhi inj_done;{c("r1", stock_snap)}bne inj_k0;{c("r2", STOCK_SNAP_BYTES)}add r1,r1,r2;'
        f'inj_k0:ldr r2,[r1,#{SNAP_APPLIED}];ldr r3,[r1,#{SNAP_GEN}];cmp r2,r3;beq inj_done;'
        f'ldr r2,[r1,#{SNAP_FLAGS}];'
        f'tst r2,#1;beq inj_y;ldr r0,[r5,#0x5c];cbnz r0,inj_y;add r0,r1,#{SNAP_TONE_PTRS};str r0,[r5,#0x5c];orr r8,r8,#1;'
        f'inj_y:tst r2,#2;beq inj_h;ldr r0,[r5,#0x78];cbnz r0,inj_h;add r0,r1,#{SNAP_Y2C_PTRS};str r0,[r5,#0x78];orr r8,r8,#2;'
        f'inj_h:tst r2,#4;beq inj_rg;ldr r0,[r5,#0x68];cmp r0,#0;bne inj_rg;{c("r0", SNAP_HSL_PTRS)}add r0,r1,r0;'
        'add r3,sp,#8;movs r2,#0;'
        'inj_hc:ldr r12,[r0,r2,lsl #2];str r12,[r3,r2,lsl #2];adds r2,#1;cmp r2,#12;blo inj_hc;'
        'mov r12,#0;'
        'inj_hz:str r12,[r3,r2,lsl #2];adds r2,#1;cmp r2,#22;blo inj_hz;'
        'str r3,[r5,#0x68];orr r8,r8,#4;'
        f'inj_rg:ldr r2,[r1,#{SNAP_FLAGS}];tst r2,#0x10;beq inj_done;ldr r0,[r5,#0x64];cmp r0,#0;bne inj_done;'
        f'{c("r0", SNAP_RGB65_PTRS)}add r0,r1,r0;str r0,[r5,#0x64];orr r8,r8,#8;'
        'inj_done:pop {r2,r3};mov r0,r4;mov r1,r5;dmb sy;'
        'bl mipu_call_stock;'
        'mov r6,r0;cmp r6,#0;bne mipu_ret;'
        'ldrb r0,[r4,#4];cmp r0,#1;bne mipu_lv_go;ldr r0,[r5,#0xcc];cmp r0,#0;bne mipu_ret;'
        'mipu_lv_go:'
        f'{n(get)}cmp r0,#0;beq mipu_ret;'
        + hud_check +
        # Select this instance's snapshot block (handle byte +4) in per-call stack slot [sp,#88].
        f'ldrb r0,[r4,#4];{c("r1", stock_snap)}cmp r0,#1;bne mipu_k0;{c("r2", STOCK_SNAP_BYTES)}add r1,r1,r2;'
        # The generation this call may confirm: read before the slot, strength and parameters (#93).
        f'mipu_k0:str r1,[sp,#88];ldr r0,[r1,#{SNAP_GEN}];{c("r2", SNAP_ACK)}str r0,[r1,r2];'
        f'{c("r2", SNAP_DIAG)}ldr r0,[r1,r2];adds r0,#1;str r0,[r1,r2];'
        'mov r0,r5;bl plut_snap_stock;'
        # This instance's complete copy of the parameters; another generation's: confirm nothing.
        f'ldr r1,[sp,#88];{c("r0", SNAP_PRM)}add r0,r1,r0;bl plut_take;cmp r0,#0;beq mipu_ret;mov r7,r0;'
        f'ldr r2,[sp,#88];{c("r3", SNAP_ACK)}ldr r0,[r2,r3];cmp r0,r1;beq mipu_tag_ok;'
        f'ldr r0,[r2,#{SNAP_APPLIED}];str r0,[r2,r3];'
        f'mipu_tag_ok:ldr r0,[r7,#0];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne mipu_chk_off;'
        f'{n(get)}cmp r0,#0;beq mipu_chk_off;'
        f'{c("r1", state_offset)}add r0,r0,r1;'
        f'ldr r1,[r0,#{ST_SLOT}];cmp r1,#0;beq mipu_chk_off;cmp r1,#{LUT_SLOTS};bhi mipu_chk_off;'
        f'ldr r2,[r0,#{ST_STRENGTH}];cmp r2,#3;it hi;movhi r2,#0;'
        'mov r0,r4;mov r1,r5;mov r3,r7;bl plut_mipu_overlay;b mipu_ret;'
        # LUT is OFF: check standalone Cloud Color (np3_mipu_buf) first; else restore stock
        # TONE + Y2C from stock_snap if mipu_gen != applied_gen.
        'mipu_chk_off:'
        + ('' if not np3_mipu_buf else (
            f'{n(get)}cmp r0,#0;beq mipu_np3_go;{c("r1", state_offset)}add r0,r0,r1;'
            f'ldr r1,[r0,#{ST_SLOT}];cmp r1,#0;bne mipu_chk_restore;'
            f'mipu_np3_go:{c("r0", np3_mipu_buf)}ldr r1,[r0,#0];{c("r2", MIPU_MAGIC)}cmp r1,r2;bne mipu_chk_restore;'
            f'ldr r1,[r0,#4];tst r1,#{MIPU_FLAG_DIRECT_ISP};beq mipu_chk_restore;'
            f'mov r0,r4;mov r1,r5;movs r2,#0;{c("r3", np3_mipu_buf)}bl plut_mipu_overlay;b mipu_ret;'
        ))
        + f'mipu_chk_restore:ldr r0,[sp,#88];ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq mipu_ret;'
        'mov r1,r0;mov r0,r4;bl plut_restore_stock;'
        'mipu_ret:cmp r8,#0;beq mipu_ret2;movs r0,#0;'
        'tst r8,#1;it ne;strne r0,[r5,#0x5c];tst r8,#2;it ne;strne r0,[r5,#0x78];'
        'tst r8,#4;it ne;strne r0,[r5,#0x68];tst r8,#8;it ne;strne r0,[r5,#0x64];'
        'mipu_ret2:mov r0,r6;add sp,#96;pop {r4-r8,pc};'

        # plut_take(r0=private area) -> r0 = complete parameter copy (0: none yet), r1 = its SNAP_GEN.
        # Copies mipu_buf only when SNAP_GEN moved, into the buffer not in use, and keeps it only
        # when SNAP_SEQ was even and unchanged around the copy; else the previous copy stays (#93).
        'plut_take:push {r4-r8,lr};mov r4,r0;'
        f'{c("r5", stock_snap)}{c("r8", stock_snap + SNAP_SEQ)}ldr r6,[r5,#{SNAP_GEN}];'
        'ldr r0,[r4,#0];cbz r0,tk_copy;subs r0,#1;add r1,r4,#4;ldr r2,[r1,r0,lsl #2];cmp r2,r6;beq tk_have;'
        f'tk_copy:ldr r7,[r8];tst r7,#1;bne tk_old;dmb sy;ldr r6,[r5,#{SNAP_GEN}];'
        'ldr r0,[r4,#0];subs r0,#1;clz r0,r0;lsrs r0,r0,#5;'   # buffer not in use: (current == 1)
        ''
        f'movw r1,#{MIPU_EXT_TOTAL_BYTES};mul r2,r0,r1;add r2,r2,r4;adds r2,#16;'
        f'{c("r1", mipu_buf)}movs r3,#{MIPU_EXT_TOTAL_BYTES // 4};'
        'tk_cp:ldr r12,[r1],#4;str r12,[r2],#4;subs r3,#1;bne tk_cp;'
        f'dmb sy;ldr r1,[r8];cmp r1,r7;bne tk_old;'
        'add r1,r4,#4;str r6,[r1,r0,lsl #2];adds r1,r0,#1;dmb sy;str r1,[r4,#0];'
        'tk_have:add r3,r4,#4;ldr r1,[r3,r0,lsl #2];'
        f'movw r2,#{MIPU_EXT_TOTAL_BYTES};mul r2,r0,r2;add r0,r2,r4;adds r0,#16;pop {{r4-r8,pc}};'
        'tk_old:ldr r0,[r4,#0];cbz r0,tk_none;subs r0,#1;b tk_have;'
        'tk_none:movs r0,#0;pop {r4-r8,pc};'

        # plut_snap_stock(r0=param_struct, r1=snap_ptr): snapshot any non-null stock TONE/Y2C tables into snap_ptr.
        'plut_snap_stock:push {r4-r9,lr};mov r4,r0;mov r5,r1;'
        'ldr r6,[r4,#0x5c];cmp r6,#0;beq sn_y2c;'
        f'{c("r1", SNAP_DIAG + 4)}ldr r0,[r5,r1];adds r0,#1;str r0,[r5,r1];'
        'movs r7,#0;'
        'sn_tn:ldr r8,[r6,r7,lsl #2];cmp r8,#0;beq sn_tn_n;'
        f'movw r0,#412;mul r0,r7,r0;add r9,r5,r0;add r9,r9,#{SNAP_TONE_DATA};'
        f'add r0,r5,#{SNAP_TONE_PTRS};str r9,[r0,r7,lsl #2];'
        'mov r0,r8;mov r1,r9;movs r2,#103;'
        'sn_tcp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne sn_tcp;'
        f'ldr r0,[r5,#{SNAP_FLAGS}];orr r0,r0,#1;str r0,[r5,#{SNAP_FLAGS}];'
        'sn_tn_n:adds r7,#1;cmp r7,#6;blo sn_tn;'
        'sn_y2c:ldr r6,[r4,#0x78];cmp r6,#0;beq sn_hsl;'
        'movs r7,#0;'
        'sn_y2:adds r0,r7,#2;ldr r8,[r6,r0,lsl #2];cmp r8,#0;beq sn_y2_n;'
        f'movw r0,#516;mul r0,r7,r0;{c("r1", SNAP_Y2C_DATA)}add r9,r5,r1;add r9,r9,r0;'
        f'add r0,r5,#{SNAP_Y2C_PTRS + 8};str r9,[r0,r7,lsl #2];'
        'mov r0,r8;mov r1,r9;movs r2,#129;'
        'sn_ycp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne sn_ycp;'
        f'ldr r0,[r5,#{SNAP_FLAGS}];orr r0,r0,#2;str r0,[r5,#{SNAP_FLAGS}];'
        'sn_y2_n:adds r7,#1;cmp r7,#2;blo sn_y2;'
        # Snapshot non-null stock 32-sector HSL matrices (param+0x68 slots 0..11, 12 x 64 B).
        'sn_hsl:ldr r6,[r4,#0x68];cmp r6,#0;beq sn_cmat;'
        'movs r7,#0;'
        'sn_hs:ldr r8,[r6,r7,lsl #2];cmp r8,#0;beq sn_hs_n;'
        f'lsls r0,r7,#6;{c("r1", SNAP_HSL_DATA)}add r9,r5,r1;add r9,r9,r0;'
        f'{c("r0", SNAP_HSL_PTRS)}add r0,r5,r0;str r9,[r0,r7,lsl #2];'
        'mov r0,r8;mov r1,r9;movs r2,#16;'
        'sn_hcp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne sn_hcp;'
        f'ldr r0,[r5,#{SNAP_FLAGS}];orr r0,r0,#4;str r0,[r5,#{SNAP_FLAGS}];'
        'sn_hs_n:adds r7,#1;cmp r7,#12;blo sn_hs;'
        # Snapshot the stock CMAT (param+0x54, 10 x s16) when the frame passes one.
        'sn_cmat:ldr r6,[r4,#0x54];cmp r6,#0;beq sn_rgb;'
        f'{c("r1", SNAP_DIAG + 8)}ldr r0,[r5,r1];adds r0,#1;str r0,[r5,r1];'
        f'{c("r1", SNAP_CMAT)}add r1,r5,r1;movs r2,#10;'
        'sn_ccp:ldrh r3,[r6],#2;strh r3,[r1],#2;subs r2,#1;bne sn_ccp;'
        f'ldr r0,[r5,#{SNAP_FLAGS}];orr r0,r0,#8;str r0,[r5,#{SNAP_FLAGS}];'
        # Snapshot non-null stock 65/129-pt RGB curves (param+0x64 slots 0..5, 6 x 132 B).
        'sn_rgb:ldr r6,[r4,#0x64];cmp r6,#0;beq sn_done;'
        'movs r7,#0;'
        'sn_rg:ldr r8,[r6,r7,lsl #2];cmp r8,#0;beq sn_rg_n;'
        f'movs r0,#132;mul r0,r7,r0;{c("r1", SNAP_RGB65_DATA)}add r9,r5,r1;add r9,r9,r0;'
        f'{c("r0", SNAP_RGB65_PTRS)}add r0,r5,r0;str r9,[r0,r7,lsl #2];'
        'mov r0,r8;mov r1,r9;movs r2,#33;'
        'sn_rcp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne sn_rcp;'
        f'ldr r0,[r5,#{SNAP_FLAGS}];orr r0,r0,#0x10;str r0,[r5,#{SNAP_FLAGS}];'
        'sn_rg_n:adds r7,#1;cmp r7,#6;blo sn_rg;'
        'sn_done:dmb sy;pop {r4-r9,pc};'

        # plut_restore_stock(r0=mipu_handle, r1=snap_ptr): restore raw stock TONE + Y2C + HSL when switching LUT to OFF.
        'plut_restore_stock:push {r4-r7,lr};mov r4,r0;mov r5,r1;'
        f'ldr r6,[r5,#{SNAP_FLAGS}];'
        f'tst r6,#8;beq rs_tone;mov r0,r4;{c("r1", SNAP_CMAT)}add r1,r5,r1;{n(MIPU_WRITE_CMAT)}'
        'rs_tone:tst r6,#1;beq rs_y2c;'
        'movs r7,#0;'
        f'rs_tn:add r0,r5,#{SNAP_TONE_PTRS};ldr r3,[r0,r7,lsl #2];cmp r3,#0;beq rs_tn_n;'
        f'mov r0,r4;and r1,r7,#1;lsrs r2,r7,#1;{n(MIPU_WRITE_TONE)}'
        'rs_tn_n:adds r7,#1;cmp r7,#6;blo rs_tn;'
        'rs_y2c:tst r6,#2;beq rs_hsl;'
        'movs r7,#0;'
        f'rs_y2:add r0,r5,#{SNAP_Y2C_PTRS + 8};ldr r3,[r0,r7,lsl #2];cmp r3,#0;beq rs_y2_n;'
        f'mov r0,r4;mov r1,r7;movs r2,#1;{n(MIPU_WRITE_Y2C)}'
        'rs_y2_n:adds r7,#1;cmp r7,#2;blo rs_y2;'
        'rs_hsl:tst r6,#4;beq rs_rgb;'
        'movs r7,#0;'
        f'rs_hs:{c("r0", SNAP_HSL_PTRS)}add r0,r5,r0;ldr r2,[r0,r7,lsl #2];cmp r2,#0;beq rs_hs_n;'
        f'mov r0,r4;mov r1,r7;{n(MIPU_WRITE_HSL)}'
        'rs_hs_n:adds r7,#1;cmp r7,#12;blo rs_hs;'
        'rs_rgb:tst r6,#0x10;beq rs_done;'
        'movs r7,#0;'
        f'rs_rg:{c("r0", SNAP_RGB65_PTRS)}add r0,r5,r0;ldr r3,[r0,r7,lsl #2];cmp r3,#0;beq rs_rg_n;'
        f'mov r0,r4;and r1,r7,#1;lsrs r2,r7,#1;{n(MIPU_WRITE_RGB65)}'
        'rs_rg_n:adds r7,#1;cmp r7,#6;blo rs_rg;'
        f'rs_done:{c("r1", SNAP_DIAG + 20)}ldr r0,[r5,r1];adds r0,#1;str r0,[r5,r1];'
        f'{c("r1", SNAP_ACK)}ldr r0,[r5,r1];str r0,[r5,#{SNAP_APPLIED}];dmb sy;pop {{r4-r7,pc}};'

        # plut_mipu_overlay(r0=mipu_handle, r1=param_struct, r2=strength 0..3, r3=params | is_still):
        # params = a private copy of mipu_buf (plut_take), so one call uses one LUT throughout;
        # Composes compiled CMAT + 3x205 TONE_LUT + 257 Y2C_GAIN + HS01 onto stock tables,
        # blended by strength weight w = 4 - strength (4=100%, 3=75%, 2=50%, 1=25%).
        # When MIPU_FLAG_DIRECT_ISP is set in mipu_buf+4, uses full strength weight and 1.00x
        # chroma gain (no preview mix / trim) so Live View, Video, and Still Capture match 1:1.
        # When is_still (sp+528) is 1, never reads or mutates Live View's stock_snap block.
        'plut_mipu_overlay:push {r4-r11,lr};sub sp,#544;'
        'mov r4,r0;mov r5,r1;and r0,r3,#1;str r0,[sp,#528];bic r6,r3,#1;'
        f'ldrb r0,[r4,#4];{c("r1", stock_snap)}cmp r0,#1;bne ov_k0;{c("r0", STOCK_SNAP_BYTES)}add r1,r1,r0;'
        'ov_k0:str r1,[sp,#536];'
        # r3 = params: plut_take's copy of mipu_buf (Photo LUT) or np3_mipu_buf (Cloud Color).
        # Direct-ISP (.NP3 / 1 KiB .YF4) and 64 MiB RGB65 .YF4 (1024 B header) both use calibrated
        # full-strength RGB65 + HS01 + 1.00x Y2C in Live View; legacy 512 B .YF4 stays on v0.8.1
        # MP01+HS01 preview mix. Still capture only runs MIPU when MIPU_FLAG_DIRECT_ISP is set.
        f'ldr r0,[r6,#4];and r0,r0,#{MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65};str r0,[sp,#532];'
        'rsb r2,r2,#4;cmp r0,#0;bne ov_w_ok;'
        f'movs r3,#{PREVIEW_MIX_QUARTERS};mul r2,r2,r3;adds r2,#2;lsrs r2,r2,#2;'
        'cmp r2,#1;it lo;movlo r2,#1;'
        'ov_w_ok:str r2,[sp,#524];'

        # 1. CMAT (3x3 Q10 left-multiply: out = our_cmat * stock_cmat, blended with stock by w/4)
        # No CMAT in this frame (settings refresh): use the snapshot when the LUT changed (LV only).
        'ldr r7,[r5,#0x54];cmp r7,#0;bne cm_have;'
        'ldr r0,[sp,#528];cmp r0,#0;bne ov_tone;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_tone;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#8;beq ov_tone;{c("r1", SNAP_CMAT)}add r7,r0,r1;'
        'cm_have:'
        'add r8,r6,#8;'          # r8 = our_cmat[0..8] (int16)
        'movs r9,#0;'            # r9 = row (0..2)
        'cm_row:movs r10,#0;'    # r10 = col (0..2)
        'cm_col:'
        'add r0,r9,r9,lsl #1;lsls r0,r0,#1;add r0,r8,r0;'  # &our[row*3]
        'lsls r1,r10,#1;add r1,r7,r1;'                     # &stock[col]
        'ldrsh r2,[r0,#0];ldrsh r3,[r1,#0];mul r11,r2,r3;'
        'ldrsh r2,[r0,#2];ldrsh r3,[r1,#6];mla r11,r2,r3,r11;'
        'ldrsh r2,[r0,#4];ldrsh r3,[r1,#12];mla r11,r2,r3,r11;'
        'add r11,r11,#512;asrs r11,r11,#10;ssat r11,#13,r11;'
        'add r0,r9,r9,lsl #1;add r0,r0,r10;'
        'ldr r2,[sp,#524];cmp r2,#4;beq cm_st;'
        'ldrsh r3,[r7,r0,lsl #1];rsb r1,r2,#4;'
        'mul r11,r11,r2;mla r11,r3,r1,r11;add r11,r11,#2;asrs r11,r11,#2;ssat r11,#13,r11;'
        'cm_st:strh r11,[sp,r0,lsl #1];'
        'adds r10,#1;cmp r10,#3;blo cm_col;'
        'adds r9,#1;cmp r9,#3;blo cm_row;'
        'ldrh r0,[r7,#18];strh r0,[sp,#18];'
        f'mov r0,r4;mov r1,sp;{n(MIPU_WRITE_CMAT)}'
        'ldr r0,[sp,#528];cmp r0,#0;bne ov_tone;'
        f'{cur("r0")}{c("r1", SNAP_DIAG + 16)}ldr r2,[r0,r1];adds r2,#1;str r2,[r0,r1];'

        # 2. TONE_LUT R/G/B: skipped when MIPU_FLAG_RGB65 + valid RG01 are active (uses param+0x64
        # 65/129-pt instead); otherwise falls back to 17-pt MP01 TONE_LUT.
        f'ov_tone:ldr r0,[sp,#532];cmp r0,#0;beq tn_use_mp01;'
        f'ldr r0,[r6,#4];tst r0,#{MIPU_FLAG_RGB65};beq tn_use_mp01;'
        f'ldr r0,[r6,#{MIPU_TOTAL_BYTES}];{c("r1", RGB65_MAGIC)}cmp r0,r1;bne tn_use_mp01;'
        f'ldr r0,[r6,#{MIPU_TOTAL_BYTES + 4}];tst r0,#{RGB65_FLAG_VALID};bne tn_skip_rgb65;'
        'tn_use_mp01:'
        'ldr r7,[r5,#0x5c];cmp r7,#0;bne tn_have;'
        'ldr r0,[sp,#528];cmp r0,#0;bne ov_rgb65;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_rgb65;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#1;beq ov_rgb65;add r7,r0,#{SNAP_TONE_PTRS};'
        'tn_have:movs r8,#0;'    # r8 = slot (0..5)
        'tn_slot:ldr r9,[r7,r8,lsl #2];cmp r9,#0;beq tn_next;'
        'ldrh r10,[r9,#408];cmp r10,#256;blo tn_next;'     # r10 = M = stock[204]
        'mvn r0,#0;udiv r0,r0,r10;adds r0,#1;str r0,[sp,#516];'  # inv_M = ceil(2^32 / M)
        'lsrs r0,r8,#1;movs r1,#34;mul r0,r0,r1;add r0,r6,r0;adds r0,#28;str r0,[sp,#520];'  # curve ptr
        'movs r11,#0;'           # r11 = prev (monotonicity floor)
        'movs r3,#0;'            # r3 = i (0..204)
        'tn_i:ldrh r0,[r9,r3,lsl #1];'
        'ldr r12,[sp,#516];umull r1,r2,r0,r12;'
        'lsrs r1,r1,#16;orr r0,r1,r2,lsl #16;'             # pos in [0..65536]
        'ldr r12,[sp,#520];'
        'cmp r0,#65536;blo tn_interp;'
        'ldrh r0,[r12,#32];b tn_scale;'
        'tn_interp:lsrs r1,r0,#12;ubfx r2,r0,#0,#12;'      # idx = 0..15, frac = 0..4095
        'ldrh r0,[r12,r1,lsl #1];adds r1,#1;ldrh r1,[r12,r1,lsl #1];'
        'subs r1,r1,r0;mul r1,r1,r2;asrs r1,r1,#12;add r0,r0,r1;'
        'tn_scale:mul r0,r0,r10;add r0,r0,#2048;lsrs r0,r0,#12;'
        'ldr r2,[sp,#524];cmp r2,#4;beq tn_clamp;'
        'ldrh r1,[r9,r3,lsl #1];rsb r12,r2,#4;'
        'mul r0,r0,r2;mla r0,r1,r12,r0;add r0,r0,#2;lsrs r0,r0,#2;'
        'tn_clamp:cmp r0,r11;it lo;movlo r0,r11;'
        'cmp r0,r10;it hi;movhi r0,r10;'
        'mov r11,r0;strh r0,[sp,r3,lsl #1];'
        'adds r3,#1;cmp r3,#205;blo tn_i;'
        'movs r0,#0;strh r0,[sp,#410];'
        f'mov r0,r4;and r1,r8,#1;lsrs r2,r8,#1;mov r3,sp;{n(MIPU_WRITE_TONE)}'
        'ldr r0,[sp,#528];cmp r0,#0;bne tn_next;'
        f'{cur("r0")}{c("r1", SNAP_DIAG + 12)}ldr r2,[r0,r1];adds r2,#1;str r2,[r0,r1];'
        'tn_next:adds r8,#1;cmp r8,#6;blo tn_slot;b ov_rgb65;'
        'tn_skip_rgb65:ldr r0,[sp,#528];cmp r0,#0;bne ov_rgb65;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_rgb65;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#1;beq ov_rgb65;'
        f'add r7,r0,#{SNAP_TONE_PTRS};movs r8,#0;'
        'tn_rs:ldr r3,[r7,r8,lsl #2];cmp r3,#0;beq tn_rsn;'
        f'mov r0,r4;and r1,r8,#1;lsrs r2,r8,#1;{n(MIPU_WRITE_TONE)}'
        'tn_rsn:adds r8,#1;cmp r8,#6;blo tn_rs;'

        # 2b. 65/129-pt RGB curve (RG01 at mipu_buf+408 -> param+0x64 via MIPU_WRITE_RGB65):
        # Active for both Direct-ISP RGB65 (.NP3) and 64 MiB RGB65 .YF4 (1024 B header);
        # legacy 512 B .YF4 falls through to rgb65_no and restores stock param+0x64 on LV gen change.
        f'ov_rgb65:ldr r0,[sp,#532];cmp r0,#0;beq rgb65_no;'
        f'ldr r0,[r6,#{MIPU_TOTAL_BYTES}];{c("r1", RGB65_MAGIC)}cmp r0,r1;bne rgb65_no;'
        f'ldr r0,[r6,#{MIPU_TOTAL_BYTES + 4}];tst r0,#{RGB65_FLAG_VALID};beq rgb65_no;'
        'ldr r7,[r5,#0x64];cmp r7,#0;bne rg_have;'
        'ldr r0,[sp,#528];cmp r0,#0;bne ov_y2c;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_y2c;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#0x10;beq ov_y2c;{c("r1", SNAP_RGB65_PTRS)}add r7,r0,r1;'
        'rg_have:movs r8,#0;'
        'rg_slot:ldr r9,[r7,r8,lsl #2];cmp r9,#0;beq rg_next;'
        'ldrh r0,[r9,#130];ldrh r1,[r9,#128];'             # r0=stock[65], r1=stock[64]
        'cmp r0,#0;beq rg_chk65;cmp r0,r1;blo rg_chk65;movs r10,#66;b rg_cnt_ok;'
        'rg_chk65:cmp r1,#0;beq rg_chk63;ldrh r2,[r9,#126];cmp r1,r2;blo rg_chk63;movs r10,#65;b rg_cnt_ok;'
        'rg_chk63:cmp r0,#0;bne rg_next;cmp r1,#0;bne rg_next;ldrh r2,[r9,#124];cmp r2,#0;beq rg_next;movs r10,#63;'
        f'rg_cnt_ok:lsrs r0,r8,#1;movs r1,#130;mul r0,r0,r1;add r0,r6,r0;add r0,r0,#{MIPU_TOTAL_BYTES + 8};str r0,[sp,#520];'
        'movs r11,#0;movs r3,#0;'
        'rg_i:ldrh r0,[r9,r3,lsl #1];ldr r12,[sp,#520];'
        'movw r1,#4095;cmp r0,r1;blo rg_interp;'
        'ldrh r0,[r12,#128];b rg_blend;'
        'rg_interp:lsrs r1,r0,#6;and r2,r0,#63;'
        'ldrh r0,[r12,r1,lsl #1];adds r1,#1;ldrh r1,[r12,r1,lsl #1];'
        'subs r1,r1,r0;mul r1,r1,r2;adds r1,#32;asrs r1,r1,#6;add r0,r0,r1;'
        'rg_blend:ldr r2,[sp,#524];cmp r2,#4;beq rg_clamp;'
        'ldrh r1,[r9,r3,lsl #1];rsb r12,r2,#4;'
        'mul r0,r0,r2;mla r0,r1,r12,r0;adds r0,#2;lsrs r0,r0,#2;'
        'rg_clamp:cmp r0,r11;it lo;movlo r0,r11;'
        'movw r1,#4095;cmp r0,r1;it hi;movhi r0,r1;'
        'mov r11,r0;strh r0,[sp,r3,lsl #1];'
        'adds r3,#1;cmp r3,r10;blo rg_i;'
        'movs r0,#0;'
        'rg_pad:cmp r3,#66;bhs rg_wr;strh r0,[sp,r3,lsl #1];adds r3,#1;b rg_pad;'
        f'rg_wr:mov r0,r4;and r1,r8,#1;lsrs r2,r8,#1;mov r3,sp;{n(MIPU_WRITE_RGB65)}'
        'rg_next:adds r8,#1;cmp r8,#6;blo rg_slot;b ov_y2c;'
        'rgb65_no:ldr r0,[sp,#528];cmp r0,#0;bne ov_y2c;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_y2c;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#0x10;beq ov_y2c;'
        f'{c("r1", SNAP_RGB65_PTRS)}add r7,r0,r1;movs r8,#0;'
        'rg_rs:ldr r3,[r7,r8,lsl #2];cmp r3,#0;beq rg_rsn;'
        f'mov r0,r4;and r1,r8,#1;lsrs r2,r8,#1;{n(MIPU_WRITE_RGB65)}'
        'rg_rsn:adds r8,#1;cmp r8,#6;blo rg_rs;'

        # 3. Y2C_GAIN A/B: use [r5,#0x78] if non-null, else stock_snap when mipu_gen changed (LV only)!
        'ov_y2c:ldr r7,[r5,#0x78];cmp r7,#0;bne y2_have;'
        'ldr r0,[sp,#528];cmp r0,#0;bne ov_hsl;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_hsl;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#2;beq ov_hsl;add r7,r0,#{SNAP_Y2C_PTRS};'
        # sp+540 = the 5 Y2C anchors to use: MP01's (blended with the strength below), or at
        # 75 / 50 / 25 % the YS01 row for it, fitted for that strength, tagged with bit 0 (as is).
        'y2_have:add r0,r6,#0x82;'
        'ldr r2,[sp,#524];cmp r2,#4;beq y2_src;'
        f'ldr r1,[r6,#{YS01_OFF}];{c("r3", YS01_MAGIC)}cmp r1,r3;bne y2_src;'
        f'ldr r1,[r6,#{YS01_OFF + 4}];tst r1,#{YS01_FLAG_VALID};beq y2_src;'
        'rsb r1,r2,#3;movs r3,#10;mul r1,r1,r3;add r0,r6,r1;'
        f'addw r0,r0,#{YS01_OFF + 8 + 1};'
        'y2_src:str r0,[sp,#540];'
        'movs r8,#0;'    # r8 = bank (0..1)
        'y2_bank:adds r0,r8,#2;ldr r9,[r7,r0,lsl #2];cmp r9,#0;beq y2_next;'
        'ldr r0,[sp,#540];tst r0,#1;bne y2_color;'
        'ldr r0,[r6,#4];tst r0,#2;beq y2_color;'
        # B&W mode: at 100% zero all 129 words; at <100% scale stock chroma by (4-w)/4!
        'ldr r2,[sp,#524];cmp r2,#4;bne y2_bw_blend;'
        'mov r0,sp;movs r1,#0;movs r2,#129;'
        'y2_z:str r1,[r0],#4;subs r2,#1;bne y2_z;b y2_write;'
        'y2_bw_blend:rsb r2,r2,#4;movs r3,#0;'
        'y2_bwl:ldrh r0,[r9,r3,lsl #1];mul r0,r0,r2;add r0,r0,#2;lsrs r0,r0,#2;'
        'strh r0,[sp,r3,lsl #1];adds r3,#1;movw r1,#257;cmp r3,r1;blo y2_bwl;'
        'movs r0,#0;strh r0,[sp,#514];b y2_write;'
        'y2_color:ldr r10,[sp,#540];bic r10,r10,#1;movs r3,#0;'   # r10 = y2c[0..4], r3 = i (0..256)
        'y2_i:cmp r3,#32;bhi y2_s1;ldrh r0,[r10,#0];b y2_mul;'
        'y2_s1:cmp r3,#64;bhi y2_s2;ldrh r0,[r10,#0];ldrh r1,[r10,#2];subs r1,r1,r0;subs r2,r3,#32;mul r1,r1,r2;add r0,r0,r1,asr #5;b y2_mul;'
        'y2_s2:cmp r3,#128;bhi y2_s3;ldrh r0,[r10,#2];ldrh r1,[r10,#4];subs r1,r1,r0;subs r2,r3,#64;mul r1,r1,r2;add r0,r0,r1,asr #6;b y2_mul;'
        'y2_s3:cmp r3,#192;bhi y2_s4;ldrh r0,[r10,#4];ldrh r1,[r10,#6];subs r1,r1,r0;subs r2,r3,#128;mul r1,r1,r2;add r0,r0,r1,asr #6;b y2_mul;'
        'y2_s4:cmp r3,#224;bhi y2_s5;ldrh r0,[r10,#6];ldrh r1,[r10,#8];subs r1,r1,r0;subs r2,r3,#192;mul r1,r1,r2;add r0,r0,r1,asr #5;b y2_mul;'
        'y2_s5:ldrh r0,[r10,#8];'
        'y2_mul:ldr r1,[sp,#532];cmp r1,#0;bne y2_notrim;'
        f'movw r1,#{PREVIEW_CHROMA_TRIM_Q10};mul r0,r0,r1;add r0,r0,#512;lsrs r0,r0,#10;'
        'y2_notrim:ldr r2,[sp,#540];tst r2,#1;bne y2_m2;ldr r2,[sp,#524];cmp r2,#4;beq y2_m2;'
        'rsb r1,r2,#4;lsls r1,r1,#10;mla r0,r0,r2,r1;add r0,r0,#2;lsrs r0,r0,#2;'
        'y2_m2:ldrh r1,[r9,r3,lsl #1];mul r0,r0,r1;add r0,r0,#512;lsrs r0,r0,#10;'
        f'movw r1,#{MIPU_Y2C_MAX};cmp r0,r1;it hi;movhi r0,r1;'
        'strh r0,[sp,r3,lsl #1];adds r3,#1;movw r1,#257;cmp r3,r1;blo y2_i;'
        'movs r0,#0;strh r0,[sp,#514];'
        f'y2_write:mov r0,r4;mov r1,r8;movs r2,#1;mov r3,sp;{n(MIPU_WRITE_Y2C)}'
        'ldr r0,[sp,#528];cmp r0,#0;bne y2_next;'
        f'{cur("r0")}{c("r1", SNAP_DIAG + 24)}ldr r2,[r0,r1];adds r2,#1;str r2,[r0,r1];'
        'y2_next:adds r8,#1;cmp r8,#2;blo y2_bank;'

        # 4. 32-sector per-hue HSL (HS01 at mipu_buf+144): left-multiply Q8 3x3 YCbCr matrix onto
        # stock param+0x68 slots 0..11 (bank 0 = even slots, bank 1 = odd slots). If HS01 is absent,
        # restore stock HSL when mipu_gen changed so switching from HS01 -> MP01 resets cleanly.
        f'ov_hsl:ldr r0,[r6,#{MIPU_BLOCK_BYTES}];{c("r1", HSL_MAGIC)}cmp r0,r1;bne hsl_no;'
        f'ldr r0,[r6,#{MIPU_BLOCK_BYTES + 4}];tst r0,#{HSL_FLAG_VALID};beq hsl_no;'
        'ldr r7,[r5,#0x68];cmp r7,#0;bne hsl_have;'
        'ldr r0,[sp,#528];cmp r0,#0;bne ov_mark;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_mark;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#4;beq ov_mark;{c("r1", SNAP_HSL_PTRS)}add r7,r0,r1;'
        'hsl_have:movs r0,#0;str r0,[sp,#520];'            # sp+520 = bank (0..1)
        'hsl_bank:ldr r0,[sp,#520];movs r1,#0;'
        'hsl_chk:add r2,r0,r1,lsl #1;ldr r3,[r7,r2,lsl #2];cmp r3,#0;beq hsl_bnext;'
        'add r2,sp,#400;str r3,[r2,r1,lsl #2];adds r1,#1;cmp r1,#6;blo hsl_chk;'
        'movs r8,#0;'                                       # r8 = sector k (0..31)
        f'add r9,r6,#{MIPU_BLOCK_BYTES + 8};'               # r9 = &hs01.sectors[k]
        'hsl_k:ldrsh r10,[r9,#0];ldrsh r11,[r9,#2];'        # r10 = A, r11 = B
        'ldr r2,[sp,#524];cmp r2,#4;beq hsl_ab_ok;'
        'rsb r3,r2,#4;lsls r3,r3,#8;mla r10,r10,r2,r3;add r10,r10,#2;asrs r10,r10,#2;'
        'mul r11,r11,r2;add r11,r11,#2;asrs r11,r11,#2;'
        'hsl_ab_ok:'
        # a' = ssat12((A*a + B*c + 128) >> 8), c' = ssat12((A*c - B*a + 128) >> 8)
        'ldr r0,[sp,#400];ldrsh r0,[r0,r8,lsl #1];'         # a
        'ldr r1,[sp,#408];ldrsh r1,[r1,r8,lsl #1];'         # c
        'mul r2,r10,r0;mla r2,r11,r1,r2;add r2,r2,#128;asrs r2,r2,#8;ssat r2,#12,r2;'
        'add r3,sp,#0;strh r2,[r3,r8,lsl #1];'
        'mul r2,r10,r1;mls r2,r11,r0,r2;add r2,r2,#128;asrs r2,r2,#8;ssat r2,#12,r2;'
        'add r3,sp,#128;strh r2,[r3,r8,lsl #1];'
        # e' = ssat12(e + ((E*a + F*c + 128) >> 8))
        'ldrsh r12,[r9,#4];ldrsh r3,[r9,#6];'               # E, F
        'ldr r2,[sp,#524];cmp r2,#4;beq hsl_ef1;'
        'mul r12,r12,r2;add r12,r12,#2;asrs r12,r12,#2;mul r3,r3,r2;add r3,r3,#2;asrs r3,r3,#2;'
        'hsl_ef1:mul r2,r12,r0;mla r2,r3,r1,r2;add r2,r2,#128;asrs r2,r2,#8;'
        'ldr r0,[sp,#416];ldrsh r0,[r0,r8,lsl #1];add r2,r2,r0;ssat r2,#12,r2;'
        'add r3,sp,#256;strh r2,[r3,r8,lsl #1];'
        # b' = ssat12((A*b + B*d + 128) >> 8), d' = ssat12((A*d - B*b + 128) >> 8)
        'ldr r0,[sp,#404];ldrsh r0,[r0,r8,lsl #1];'         # b
        'ldr r1,[sp,#412];ldrsh r1,[r1,r8,lsl #1];'         # d
        'mul r2,r10,r0;mla r2,r11,r1,r2;add r2,r2,#128;asrs r2,r2,#8;ssat r2,#12,r2;'
        'add r3,sp,#64;strh r2,[r3,r8,lsl #1];'
        'mul r2,r10,r1;mls r2,r11,r0,r2;add r2,r2,#128;asrs r2,r2,#8;ssat r2,#12,r2;'
        'add r3,sp,#192;strh r2,[r3,r8,lsl #1];'
        # f' = ssat12(f + ((E*b + F*d + 128) >> 8))
        'ldrsh r12,[r9,#4];ldrsh r3,[r9,#6];'
        'ldr r2,[sp,#524];cmp r2,#4;beq hsl_ef2;'
        'mul r12,r12,r2;add r12,r12,#2;asrs r12,r12,#2;mul r3,r3,r2;add r3,r3,#2;asrs r3,r3,#2;'
        'hsl_ef2:mul r2,r12,r0;mla r2,r3,r1,r2;add r2,r2,#128;asrs r2,r2,#8;'
        'ldr r0,[sp,#420];ldrsh r0,[r0,r8,lsl #1];add r2,r2,r0;ssat r2,#12,r2;'
        'add r3,sp,#320;strh r2,[r3,r8,lsl #1];'
        'adds r9,#8;adds r8,#1;cmp r8,#32;blo hsl_k;'
        # Write 6 composed tables for this bank to hardware via MIPU_WRITE_HSL.
        'movs r8,#0;'
        'hsl_wr:ldr r1,[sp,#520];add r1,r1,r8,lsl #1;lsls r2,r8,#6;add r2,sp,r2;'
        f'mov r0,r4;{n(MIPU_WRITE_HSL)}'
        'adds r8,#1;cmp r8,#6;blo hsl_wr;'
        'hsl_bnext:ldr r0,[sp,#520];adds r0,#1;str r0,[sp,#520];cmp r0,#2;blo hsl_bank;b ov_mark;'
        # No HS01 block: restore stock HSL if mipu_gen changed and stock HSL was snapped (LV only).
        'hsl_no:ldr r0,[sp,#528];cmp r0,#0;bne ov_mark;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_mark;'
        f'ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#4;beq ov_mark;'
        f'{c("r1", SNAP_HSL_PTRS)}add r7,r0,r1;movs r8,#0;'
        'hsl_rs:ldr r2,[r7,r8,lsl #2];cmp r2,#0;beq hsl_rsn;'
        f'mov r0,r4;mov r1,r8;{n(MIPU_WRITE_HSL)}'
        'hsl_rsn:adds r8,#1;cmp r8,#12;blo hsl_rs;'

        # Mark mipu_gen applied once stock TONE is known (LV only; never mutate LV snap on still capture).
        'ov_mark:ldr r0,[sp,#528];cmp r0,#0;bne ov_done;'
        f'{cur("r0")}ldr r1,[r0,#{SNAP_APPLIED}];ldr r2,[r0,#{SNAP_GEN}];cmp r1,r2;beq ov_mk2;'
        f'{c("r1", SNAP_DIAG + 28)}ldr r2,[r0,r1];adds r2,#1;str r2,[r0,r1];'
        f'ov_mk2:ldr r1,[r0,#{SNAP_FLAGS}];tst r1,#1;beq ov_done;'
        f'{c("r1", SNAP_ACK)}ldr r1,[r0,r1];str r1,[r0,#{SNAP_APPLIED}];dmb sy;'
        'ov_done:add sp,#544;pop {r4-r11,pc};'
    )


def build_core(address, get, state_offset, bitmap_addr, palette_addr, banks_addr, mipu_buf,
               cache_addr, hdr_buf, off_str, empty_str, font_addr, hud_state, ensure, plut_get, is_card, stock_snap,
               hud_pixels=0, hud_desc=0, picker_desc=0, popup_state=0, ram_offset=None, portrait_offset=None,
               par_for=0, pipe_stage=0, popup_check=0, dlt8_fn=0, np3_get=0, np3_mipu_buf=0, popup_notice=False):
    """Assemble the Photo LUT hook + loader + NV16/NV12 kernels + cache/HUD as one block.

    Entry table:
      +0:  photo_lut_hook(args, ctx, site)
      +4:  plut_release_pool(state)
      +8:  plut_ensure_loaded(state, slot)
      +12: plut_scan_slots(force)
      +16: plut_apply_preview(state, slot, flags)  (flags bit 0: UI caller, no I/O / waits)
      +20: plut_slot_name(slot)
      +24: plut_next_slot(cur_slot, delta)
      +28: plut_draw_hud(slot)    (<0 erases)
      +32: plut_hud_tick()        (OpenVG draw callback at 0x103BC4D0)
      +36: plut_open_slot(slot)
      +40: plut_draw_picker(slot) (<0 erases)
      +44: plut_picker_on()       (1 while the i-menu picker is shown or pending)
      +48: plut_popup_tick()      (erase the capture dialog once the shot's LUT work is over)
      +52: plut_draw_popup(mode)  (the shared effects dialog; parallel.par_busy calls it)
    """
    entries = ('photo_lut_hook', 'plut_release_pool', 'plut_ensure_loaded', 'plut_scan_slots',
               'plut_apply_preview', 'plut_slot_name', 'plut_next_slot', 'plut_draw_hud', 'plut_hud_tick',
               'plut_open_slot', 'plut_draw_picker', 'plut_picker_on', 'plut_popup_tick', 'plut_draw_popup')
    if ram_offset is None:
        table, guards = ''.join(f'b.w {e};' for e in entries), ''
    else:
        # Flash builds: the buffers are in the menu block, so nothing runs before it exists.
        # Without it each entry returns its "nothing" value (the slot name: "OFF"; the file:
        # -1); the IMU tick creates the block itself after BOOT_LOAD_AFTER_MS as before.
        nothing = dict(plut_slot_name=f'{c("r0", off_str)}', plut_open_slot='mvn r0,#0;')
        table = ''.join(f'b.w g_{e};' for e in entries)
        guards = ''
        for e in entries:
            early = ''
            if e == 'plut_hud_tick':
                early = (f'{c("r0", MS_CLOCK)}ldr r0,[r0];{c("r1", BOOT_LOAD_AFTER_MS)}cmp r0,r1;blo g_{e}_no;'
                         f'{c("r0", VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq g_{e}_ph;cmp r0,#2;bne g_{e}_no;'
                         f'g_{e}_ph:{n(ensure)}')
            guards += (f'g_{e}:push {{r0-r5,r12,lr}};{n(get)}cmp r0,#0;bne g_{e}_go;{early}'
                       f'g_{e}_no:{n(get)}cmp r0,#0;bne g_{e}_go;pop {{r0-r5,r12,lr}};'
                       f'{nothing.get(e, "movs r0,#0;")}bx lr;'
                       f'g_{e}_go:pop {{r0-r5,r12,lr}};b.w {e};')
    src = (
        table + guards
        + _hook_asm(get, state_offset, mipu_buf, track_failure=bool(np3_get), notice=popup_state if popup_notice else 0)
        + _pool_and_load_asm(mipu_buf, par_for, dlt8_fn)
        + _slot_cache_and_hud_asm(
            mipu_buf, cache_addr, hdr_buf, off_str, empty_str,
            font_addr, hud_state, ensure, plut_get, is_card, stock_snap,
            hud_pixels=hud_pixels, hud_desc=hud_desc, picker_desc=picker_desc,
            np3_get=np3_get, np3_mipu_buf=np3_mipu_buf,
        )
        + _split_asm(par_for, pipe_stage=pipe_stage)
        + _blend_asm()
        + kernels_asm()
        + _popup_asm(bitmap_addr, palette_addr, banks_addr, popup_state, get=get, portrait_offset=portrait_offset,
                     check=popup_check, notice=popup_notice)
        + _check_pages_asm()
    )
    if ram_offset is not None:
        src = ramify(src, ram_offset)
    return assemble(src, address, CORE_BYTES)


def gate_call(hook):
    """Gate fragment matching film_grain.gate_call: r4 = ctx, r5 = lr, [sp] = args."""
    return f'ldr r0,[sp];mov r1,r4;mov r2,r5;{n(hook)}'


def add(plan, downstream=False):
    """Install Photo LUT hook (and pool teardown safety hook).

    When film-grain or date-stamp is also in the build (`downstream=True`), they
    own the 0x10096EE6 gate and call this hook FIRST so LUT runs before grain
    and date stamp. Otherwise this module installs the 0x10096EE6 gate itself.
    """
    for site in date_stamp.CALL_SITES:
        if plan.image.read(site, 4) != date_stamp._thumb_bl(site, date_stamp.ENCODE_GATEWAY):
            raise ValueError(f'Unexpected stock encode call at {site:#x}')
    if plan.image.read(POOL_IS_EMPTY, len(POOL_IS_EMPTY_EXPECTED)) != POOL_IS_EMPTY_EXPECTED:
        raise ValueError(f'Unexpected stock pool is-empty entry at {POOL_IS_EMPTY:#x}')
    if plan.image.read(POOL_TEARDOWN, len(POOL_TEARDOWN_EXPECTED)) != POOL_TEARDOWN_EXPECTED:
        raise ValueError(f'Unexpected stock pool teardown entry at {POOL_TEARDOWN:#x}')
    if plan.image.read(MIPU_APPLY, len(MIPU_APPLY_EXPECTED)) != MIPU_APPLY_EXPECTED:
        raise ValueError(f'Unexpected stock MIPU apply entry at {MIPU_APPLY:#x}')

    control = plan.features['photo_lut_control']
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    ensure = int(plan.features['menu_framework']['functions']['ensure'], 16) & ~1
    plut_get = int(control['functions']['plut_get'], 16) & ~1
    is_card = bool(getattr(plan, 'card', False))

    sprite, palette = popup_art.sprite_and_palette(plan.image)
    notice = popup_art.notice_sprite(plan.image)
    check = popup_art.check_table(sprite, palette)
    notice_check = popup_art.check_table(notice, palette) if notice else None
    if notice and bool(check) == bool(notice_check):      # the pair of tables, or none
        sprite, check = sprite + notice, check + notice_check if check else None
    else:
        notice = None
    bitmap_addr = plan.alloc(sprite)
    palette_addr = plan.alloc(palette)
    popup_check = plan.alloc(check) if check else 0
    ram_offset = control.get('ram_offset')
    if ram_offset is not None:
        # Flash builds: markers for the RAM area in the menu block (ramify, ram_layout).
        ram, _ = ram_layout()
        banks_addr, popup_state = RAM_MARK + ram['banks'], RAM_MARK + ram['popup_state']
        mipu_buf, cache_addr = RAM_MARK + ram['mipu_buf'], RAM_MARK + ram['cache']
        np3_mipu_buf, np3_cache = RAM_MARK + ram['np3_mipu_buf'], RAM_MARK + ram['np3_cache']
        np3_hdr_buf = RAM_MARK + ram['np3_hdr_buf']
        hdr_buf = RAM_MARK + ram['hdr_buf']          # 64-byte aligned: FS_READ uses DMA
    else:
        banks_addr = plan.alloc(bytes(8))
        popup_state = plan.alloc(bytes(POPUP_STATE_BYTES))
        mipu_buf = plan.alloc(bytes(MIPU_EXT_TOTAL_BYTES))
        np3_mipu_buf = plan.alloc(bytes(MIPU_EXT_TOTAL_BYTES))
        np3_cache = plan.alloc(bytes(CACHE_BYTES))
        np3_hdr_raw = plan.alloc(bytes(YF4_HEADER_BYTES + 64))
        np3_hdr_buf = (np3_hdr_raw + 63) & ~63
        cache_addr = plan.alloc(bytes(CACHE_BYTES))
        hdr_raw = plan.alloc(bytes(YF4_HEADER_BYTES + 64))
        hdr_buf = (hdr_raw + 63) & ~63  # 64-byte aligned: FS_READ uses DMA
    off_str = plan.alloc(b'OFF\0')
    empty_str = plan.alloc(b'(Empty)\0')
    font_addr = plan.alloc(hud_art.build_font_bitmap(plan.image))
    from ..card.ready_banner import descriptor as vg_descriptor
    if ram_offset is not None:
        hud_state, stock_snap = RAM_MARK + ram['hud_state'], RAM_MARK + ram['stock_snap']
        hud_pixels = RAM_MARK + ram['hud_pixels']      # aligned to 256 at run time (ramify)
    else:
        hud_state = plan.alloc(bytes(HUD_STATE_BYTES))
        stock_snap = plan.alloc(bytes(SNAP_AREA_BYTES))
        # 256-byte aligned shared RGBA8888 sprite buffer (576x64 bottom picker / 384x32 top HUD).
        plan.alloc(bytes((-plan.address) % hud_art.HUD_PIXEL_ALIGN))
        hud_pixels = plan.alloc(bytes(hud_art.PICKER_PIXEL_BYTES))
    hud_desc = plan.alloc(vg_descriptor(hud_pixels, hud_art.HUD_W, hud_art.HUD_H, hud_art.HUD_X, hud_art.HUD_Y))
    picker_desc = plan.alloc(vg_descriptor(hud_pixels, hud_art.PICKER_W, hud_art.PICKER_H, hud_art.PICKER_X, hud_art.PICKER_Y))

    portrait_ctrl = plan.features.get('portrait_ui_control')
    portrait_offset = portrait_ctrl['state_offset'] if portrait_ctrl else None
    # Both may allocate on their first call: before core_addr is taken.
    par_for, pipe_stage = parallel.ensure(plan), pipeline.ensure(plan)
    np3_ctrl = plan.features.get('cloud_np3_control')
    np3_get = int(np3_ctrl['functions']['np3_get'], 16) & ~1 if np3_ctrl else 0
    dlt8_fn = plan.alloc(bytes(DLT8_CODE_BYTES))
    plan.put(dlt8_fn, assemble(_dlt8_asm(), dlt8_fn, DLT8_CODE_BYTES))
    core_addr = plan.address
    core_code = build_core(
        core_addr, get, control['state_offset'], bitmap_addr, palette_addr, banks_addr, mipu_buf,
        cache_addr, hdr_buf, off_str, empty_str, font_addr, hud_state, ensure, plut_get, is_card, stock_snap,
        hud_pixels=hud_pixels, hud_desc=hud_desc, picker_desc=picker_desc, popup_state=popup_state,
        ram_offset=ram_offset, portrait_offset=portrait_offset,
        par_for=par_for, pipe_stage=pipe_stage,
        popup_check=popup_check, dlt8_fn=dlt8_fn, popup_notice=bool(notice),
        np3_get=np3_get, np3_mipu_buf=np3_mipu_buf if np3_ctrl else 0,
    )
    plan.alloc(core_code)
    # The other effects reach the dialog through parallel.par_busy's cell.
    parallel.set_popup(plan, core_addr + ENTRY_POPUP)
    hook_addr = core_addr + ENTRY_HOOK
    release_addr = core_addr + ENTRY_RELEASE
    scan_addr = core_addr + ENTRY_SCAN
    preview_addr = core_addr + ENTRY_PREVIEW
    name_addr = core_addr + ENTRY_NAME
    next_addr = core_addr + ENTRY_NEXT
    hud_addr = core_addr + ENTRY_HUD
    tick_addr = core_addr + ENTRY_TICK
    picker_addr = core_addr + ENTRY_PICKER
    if 'core_cell' in control:
        import struct
        plan.put(int(control['core_cell'], 16), struct.pack('<I', core_addr))

    # Install 60fps MIPU Live View / Video preview hook at 0x100C93B6 (Still Capture untouched).
    mipu_addr = plan.address
    mipu_src = _mipu_hook_asm(get, control['state_offset'], mipu_buf, stock_snap, popup_tick=core_addr + ENTRY_POPUP_TICK,
                              np3_mipu_buf=np3_mipu_buf)
    if ram_offset is not None:
        mipu_src = ramify(mipu_src, ram_offset)
    mipu_code = assemble(mipu_src, mipu_addr, MIPU_HOOK_BYTES)
    plan.alloc(mipu_code)
    plan.edit(MIPU_APPLY, jump(MIPU_APPLY, mipu_addr, len(MIPU_APPLY_EXPECTED)),
              'Photo LUT: 60fps MIPU hardware Live View preview', MIPU_APPLY_EXPECTED)
    # Standalone Cloud Color (NP3 Direct-ISP) core + Standard-base guard (cloud_np3.py).
    from . import cloud_np3
    cloud_np3.install(plan, np3_cache, np3_hdr_buf, np3_mipu_buf, off_str, empty_str, stock_snap,
                      ram_offset, ensure, is_card, plut_get=plut_get, mipu_buf=mipu_buf)
    # Register flicker-free OpenVG HUD draw callback for ready_banner's 0x103BC4D0 hook.
    plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [tick_addr]

    from ..card import core_api
    core_owned = core_api.owns_gates(plan)
    if core_owned:
        # Core owns 0x100CC6F6 / 0x100CC710 and the 0x10096EE6 gate: release as a Core pool listener.
        td_addr = plan.address
        plan.alloc(assemble(_pool_listener_asm(get, control['state_offset'], release_addr), td_addr,
                            TEARDOWN_GATE_BYTES))
        core_api.add_pool_listener(plan, td_addr)
    else:
        # Install automatic release gate at 0x100CC6F6 (is_pool_empty) and 0x100CC710 (teardown).
        emp_addr = plan.address
        emp_code = assemble(_is_empty_gate_asm(get, control['state_offset'], release_addr), emp_addr,
                            TEARDOWN_GATE_BYTES)
        plan.alloc(emp_code)
        plan.edit(POOL_IS_EMPTY, jump(POOL_IS_EMPTY, emp_addr, len(POOL_IS_EMPTY_EXPECTED)),
                  'Photo LUT: release 64 MiB pool lease when stock checks pool emptiness', POOL_IS_EMPTY_EXPECTED)

        td_addr = plan.address
        td_code = assemble(_teardown_gate_asm(get, control['state_offset'], release_addr), td_addr,
                           TEARDOWN_GATE_BYTES)
        plan.alloc(td_code)
        plan.edit(POOL_TEARDOWN, jump(POOL_TEARDOWN, td_addr, len(POOL_TEARDOWN_EXPECTED)),
                  'Photo LUT: release 64 MiB pool lease before mode-switch teardown', POOL_TEARDOWN_EXPECTED)

    info = dict(
        hook=hex(hook_addr | 1),
        release=hex(release_addr | 1),
        scan=hex(scan_addr | 1),
        preview=hex(preview_addr | 1),
        slot_name=hex(name_addr | 1),
        next_slot=hex(next_addr | 1),
        draw_hud=hex(hud_addr | 1),
        draw_picker=hex(picker_addr | 1),
        hud_tick=hex(tick_addr | 1),
        popup_tick=hex((core_addr + ENTRY_POPUP_TICK) | 1),
        popup=hex((core_addr + ENTRY_POPUP) | 1),
        popup_state=hex(popup_state),
        table=f'DLTP v{DLTP_VERSION}',
        core_bytes=len(core_code),
        teardown_site=hex(POOL_TEARDOWN),
        teardown_gate=hex(td_addr | 1) + (' (Core pool listener)' if core_owned else ''),
        mipu_site=hex(MIPU_APPLY),
        mipu_gate=hex(mipu_addr | 1),
        mipu_buf=hex(mipu_buf),
        cache_addr=hex(cache_addr),
        hud_state=hex(hud_state),
        hud_pixels=hex(hud_pixels),
        hud_desc=hex(hud_desc),
        slots=LUT_SLOTS,
        state_offset=control['state_offset'],
        call_sites=[hex(site) for site in date_stamp.CALL_SITES],
        pool_candidates=[hex(i) for i in POOL_CANDIDATES],
        yf4_file_bytes=[DLTP_FILE_BYTES, DLTP_RGB65_FILE_BYTES],
        camera_verified=False,
    )
    plan.jpeg_encode_hooks = list(getattr(plan, 'jpeg_encode_hooks', ())) + [encode_timing.wrap(plan, hook_addr, 'photo LUT')]
    if core_owned:
        info['gate'] = 'Core pre-JPEG bus (priority 30)'
    elif not downstream:
        gate_addr = plan.address
        gate_code = assemble(_gate_asm(pipeline.gate_hooks(plan, plan.jpeg_encode_hooks)), gate_addr, GATE_BYTES)
        plan.alloc(gate_code)
        address, expected, _ = date_stamp.GATE
        plan.edit(address, jump(address, gate_addr, len(expected)),
                  'Photo LUT gate at the stock JPEG encode gateway', expected)
        info.update(gate=hex(address), gate_entry=hex(gate_addr | 1),
                    resume=hex(date_stamp.RESUME | 1))
    if is_card:
        # Card builds: at load, restore the extension settings and read ONLY the selected slot's
        # 512-byte header (fast, 0 SD I/O when OFF). Never call PROP_SET/RTOS_SLEEP during on_load;
        # instead schedule a one-shot deferred boot nudge on plan.imu_extras once live view settles.
        open_addr = core_addr + ENTRY_OPEN
        boot = plan.alloc(bytes(BOOT_BYTES))
        dev_path = plan.alloc(DEV_PATH) if DEV_PROBE else 0
        plan.put(boot, assemble(_boot_preview_asm(ensure, plut_get, open_addr, hdr_buf, mipu_buf, stock_snap,
                                             scan_fn=core_addr + ENTRY_SCAN, dev_path=dev_path), boot, BOOT_BYTES))
        plan.on_load(boot)
        nudge_done = plan.alloc(bytes(4))
        nudge_addr = plan.alloc(bytes(BOOT_NUDGE_BYTES))
        nudge_src = _boot_nudge_tick_asm(mipu_buf, stock_snap, nudge_done, np3_mipu_buf=np3_mipu_buf)
        if ram_offset is not None:
            nudge_src = ramify(nudge_src, ram_offset)
        plan.put(nudge_addr, assemble(nudge_src, nudge_addr, BOOT_NUDGE_BYTES))
        plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [nudge_addr]
        info.update(boot_preview=hex(boot | 1), boot_nudge=hex(nudge_addr | 1),
                    boot_buffer=hex(hdr_buf), slot_cache=hex(cache_addr),
                    stock_snap=hex(stock_snap), mipu_buf=hex(mipu_buf))
    else:
        # Flash builds: run plut_hud_tick from the IMU task (applies boot preview once after 3 s
        # and auto-clears the live-view HUD after 2 s).
        plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [tick_addr]
        info.update(boot_preview=hex(tick_addr | 1) + ' (IMU task, 3 s after boot)', boot_buffer=hex(hdr_buf))
    plan.features['photo_lut'] = info
