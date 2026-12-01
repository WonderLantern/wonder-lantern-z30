# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
"""Direct-capture Photo LUT on Z30 before the stock JPEG encoder (0x10096EE6).

Ports the 64 MiB pre-expanded YUV 3D LUT (.YF4) lookup architecture from
WonderLantern Z6-Testflight onto Z30's verified pre-JPEG encode gateway:
  - Runs BEFORE film-grain and date-stamp when combined on 0x10096EE6.
  - Allocates one reusable 64 MiB buffer from Z30's 845 MiB image pool
    (0x100CC512) and streams A:\\Z30\\LUT\\LUT1..4.YF4 in 256 KiB chunks.
  - Hooks stock pool deactivation 0x100CC710 to automatically release the
    64 MiB lease before mode switches (Photo <-> Video <-> Playback) so
    teardown never blocks and stale pool pointers are never dereferenced.
  - Supports both NV16 (fmt=1, 4:2:2) and NV12 (fmt=2, 4:2:0) planes with
    ATS1CPW page validation and cacheable/non-cacheable row maintenance.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ...host.photo_lut import (
    LUT_SLOTS,
    MIPU_BLOCK_BYTES,
    MIPU_BLOCK_OFFSET,
    MIPU_MAGIC,
    YF4_FILE_BYTES,
    YF4_HEADER_BYTES,
    YF4_PAYLOAD_BYTES,
)
from . import date_stamp, photo_lut_popup as popup_art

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
POOL_IS_EMPTY = 0x100CC6F6
POOL_IS_EMPTY_EXPECTED = bytes.fromhex('70b5054600f0c9f82846')
POOL_IS_EMPTY_RESUME = POOL_IS_EMPTY + len(POOL_IS_EMPTY_EXPECTED)
POOL_TEARDOWN = 0x100CC710
POOL_TEARDOWN_EXPECTED = bytes.fromhex('70b50124064600f0bbf8')
POOL_TEARDOWN_RESUME = POOL_TEARDOWN + len(POOL_TEARDOWN_EXPECTED)
POOL_OWNER_TAG = 0           # Match stock 0x10140ECC (owner=0, never an unmapped tag)
POOL_DRAM_LO = 0x8A600000
POOL_DRAM_HI = 0xBF300000
POOL_CANDIDATES = (0x10, 0x00, 0x11, 0x2C)
LOAD_CHUNK = 0x40000         # 256 KiB (< 0x45000 stock line-maintenance threshold)
# The live view re-derives its pipeline tables when the picture settings change: the frame
# loop calls LV_REFRESH(0, LV_SETTINGS) (0x1009DF38), which pushes them through the MIPU
# writer (MIPU_APPLY, where the preview is laid over), and then LV_COMMIT(0) (0x1009DFBA),
# which latches them. Both lock, and do nothing while the live view is not running.
LV_REFRESH, LV_SETTINGS, LV_COMMIT = 0x100AA664, 0xC23469BC, 0x100AA6CE
BOOT_BYTES = 512

# Capture-context encode call sites (return address = site + 5)
SITE_MAIN = 0x100A619D
SITE_SECOND = 0x100A6309
SITE_PREV_A = 0x100A6545
SITE_PREV_B = 0x100A66B3
SITE_PREV_C = 0x100A684F
INFO_FIELD = 0x3A4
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

CORE_BYTES = 3840
GATE_BYTES = 192
TEARDOWN_GATE_BYTES = 160
MIPU_HOOK_BYTES = 1024

# Stock Z30 C 1.20 EXPEED 6 MIPU hardware pipeline (verified in Z_30_0120.bin)
MIPU_APPLY = 0x100C93B6
MIPU_APPLY_EXPECTED = bytes.fromhex('2de9f0410d4604464ff00007')  # push.w {r4-r8,lr}; mov r5,r1; mov r4,r0; mov.w r7,#0
MIPU_APPLY_RESUME = MIPU_APPLY + len(MIPU_APPLY_EXPECTED)
MIPU_WRITE_CMAT = 0x1011D838    # (mipu_handle, int16[10] cmat)
MIPU_WRITE_TONE = 0x1011D8E8    # (mipu_handle, bank, ch, uint16[206] tone)
MIPU_WRITE_Y2C = 0x1011DD96     # (mipu_handle, bank, kind=1, uint16[258] y2c)
# Live View / Video return addresses calling 0x100C93B6 (Still Capture 0x42180801 is NOT listed!)
MIPU_LV_RETURN_SITES = (
    0x100C9AA8 + 5,  # MIPU1 LiveView/Video init (0x42180802)
    0x100C9BE2 + 5,  # MIPU0 LiveView/Video init (0x42180802)
    0x100C9BF2 + 5,  # MIPU1 LiveView/Video init (0x42180802)
    0x100C9FBE + 5,  # MIPU0 LiveView/Video per-frame refresh
    0x100C9FD2 + 5,  # MIPU1 LiveView/Video per-frame refresh
)

# Stock Z30 DISP1 LCD overlay registers (hardware-verified in z30-hardware-map.md)
LCD_OVERLAY_EN = 0x20146110
LCD_COLOR_ADDR = 0x20146440
LCD_ALPHA_ADDR = 0x201464C0
LCD_COLOR_STRIDE = 0x20146500
LCD_ALPHA_STRIDE = 0x20146540
LCD_VRAM_LO = 0xCD900000
# Centered 1:1 native Nikon-style modal dialog: 384x88 at (168, 196).
POP_X, POP_Y, POP_W, POP_H = popup_art.POS_X, popup_art.POS_Y, popup_art.WIDTH, popup_art.HEIGHT


def _popup_asm(bitmap_addr, palette_addr, banks_addr):
    """plut_draw_popup(r0=clear_flag): centered 384x88 stock-style Nikon modal dialog.

    Blits a 1:1 native-resolution 16-color indexed sprite (YCbCrA palette) directly
    to DISP1 overlay VRAM, cleans D-cache (CACHE_CLEAN) on every written color/alpha
    row so DISP1 DMA sees solid pixels immediately, and tracks up to 2 ping-pong
    alpha banks in banks_addr so clear mode erases every touched bank cleanly.
    """
    return (
        'plut_draw_popup:push {r4-r11,lr};'
        'mov r4,r0;'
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
        'pop_clr_done:movs r0,#0;str r0,[r4,#0];str r0,[r4,#4];dsb sy;b pop_out;'

        # Helper: pop_clear_alpha(r0=alpha_base) -> zeroes 384x88 alpha + CACHE_CLEAN each row.
        'pop_clear_alpha:push {r4-r7,lr};'
        f'{c("r1", POP_Y * 0x2d0 + POP_X)}add r4,r0,r1;movs r5,#{POP_H};'
        f'pop_ca_row:mov r1,r4;movs r2,#{POP_W // 4};movs r0,#0;'
        'pop_ca_col:str r0,[r1],#4;subs r2,#1;bne pop_ca_col;'
        f'mov r0,r4;movw r1,#{POP_W};{n(CACHE_CLEAN)}'
        'add r4,r4,#0x2d0;subs r5,#1;bne pop_ca_row;'
        'pop {r4-r7,pc};'

        # Paint mode: record alpha_base in banks_addr (2-slot tracker for DISP1 ping-pong).
        f'pop_paint:{c("r0", banks_addr)}'
        'ldr r1,[r0,#0];cmp r1,#0;beq pop_rec0;cmp r1,r7;beq pop_rec_ok;'
        'str r7,[r0,#4];b pop_rec_ok;'
        'pop_rec0:str r7,[r0,#0];'
        'pop_rec_ok:'
        f'{c("r0", POP_Y * 0x5a0 + POP_X * 2)}add r6,r6,r0;'
        f'{c("r0", POP_Y * 0x2d0 + POP_X)}add r7,r7,r0;'
        # Blit 384x88 4-bit indexed sprite 1:1 (192 pixel pairs per row) + CACHE_CLEAN each row.
        f'{c("r5", bitmap_addr)}movs r8,#{POP_H};'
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
        'dsb sy;'
        'pop_out:pop {r4-r11,pc};'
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
        'add r7,r7,#0x1000;b cp_loop;'
        'cp_done:mov r0,r8;pop {r4-r9,pc};'
        'cp_bad_mode:movs r0,#0;pop {r4-r9,pc};'
        'cp_bad_trans:movw r0,#0x100;pop {r4-r9,pc};'
        'cp_bad_mem:movw r0,#0x200;pop {r4-r9,pc};'
    )


def _apply_nv16_asm():
    """plut_apply_nv16(r0=desc_block{yb,cb,w,h,ys,cs,table,cached}).

    Uses 32-byte (8-word) LDMIA/STMIA bursts into an L1-cached stack buffer,
    4-pixel (2-pair) unrolled word loads/stores with PLD prefetch to hide
    64 MiB DRAM lookup latency, and updates the LCD progress bar every 128 rows
    on full-size frames (height >= 512).
    """
    # Stack layout (104 bytes):
    # [0]=ys, [4]=cs, [8]=cached, [12]=width, [16]=rows_left, [20]=y_row, [24]=uv_row, [28]=x_rem
    # [32..63]=y_buf (32B), [64..95]=uv_buf (32B), [96]=total_rows
    return (
        'plut_apply_nv16:push {r4-r11,lr};sub sp,#104;'
        'ldr r4,[r0,#0];ldr r5,[r0,#4];'
        'ldr r1,[r0,#8];str r1,[sp,#12];'
        'ldr r1,[r0,#12];str r1,[sp,#16];str r1,[sp,#96];'
        'ldr r1,[r0,#16];str r1,[sp,#0];'
        'ldr r1,[r0,#20];str r1,[sp,#4];'
        'ldr r8,[r0,#24];'
        'ldr r1,[r0,#28];str r1,[sp,#8];'
        # Show centered 'LUT ...' toast once for full-size frames (height >= 512).
        'ldr r1,[sp,#96];cmp r1,#512;blo nv16_row;'
        'movs r0,#0;bl plut_draw_popup;'
        'nv16_row:ldr r7,[sp,#16];cmp r7,#0;beq nv16_done;'
        'ldr r6,[sp,#12];'
        'ldr r0,[sp,#8];cbz r0,nv16_no_ci;'
        f'mov r0,r4;mov r1,r6;{n(CACHE_CLEAN_INVALIDATE)}'
        f'mov r0,r5;mov r1,r6;{n(CACHE_CLEAN_INVALIDATE)}'
        'nv16_no_ci:str r4,[sp,#20];str r5,[sp,#24];str r6,[sp,#28];'

        # 32-byte burst loop: 8 iterations of 4 pixels (2 pairs) with word load/store + PLD prefetch.
        'nv16_burst:ldr r11,[sp,#28];cmp r11,#32;blo nv16_tail;'
        'add r12,sp,#32;ldmia r4,{r0-r3,r6,r7,r9,r10};stmia r12,{r0-r3,r6,r7,r9,r10};'
        'add r12,sp,#64;ldmia r5,{r0-r3,r6,r7,r9,r10};stmia r12,{r0-r3,r6,r7,r9,r10};'
        'add r6,sp,#32;add r7,sp,#64;movs r11,#8;'
        'nv16_bquad:ldr r0,[r6];ldr r1,[r7];'
        # idx0 = (cr0<<16)|(cb0<<8), idx1 = (cr1<<16)|(cb1<<8)
        'uxth r2,r1;lsls r2,r2,#8;lsrs r3,r1,#16;lsls r3,r3,#8;'
        # Prefetch pair 1 entries while pair 0 loads from DRAM
        'ubfx r12,r0,#16,#8;orr r12,r3,r12;pld [r8,r12,lsl #2];'
        'lsrs r12,r0,#24;orr r12,r3,r12;pld [r8,r12,lsl #2];'
        # Pair 0 lookup (a0 -> r9, a1 -> r10)
        'uxtb r12,r0;orr r9,r2,r12;ldr r9,[r8,r9,lsl #2];'
        'ubfx r1,r0,#8,#8;cmp r12,r1;beq nv16_qs0;'
        'orr r10,r2,r1;ldr r10,[r8,r10,lsl #2];b nv16_qd0;'
        'nv16_qs0:mov r10,r9;'
        # Pack pair 0 Y -> r2[15:0], UV -> lr[15:0]
        'nv16_qd0:uxtb r2,r9;uxtb r12,r10;orr r2,r2,r12,lsl #8;'
        'ubfx r1,r9,#8,#8;ubfx r12,r10,#8,#8;add r1,r1,r12;adds r1,#1;lsrs lr,r1,#1;'
        'ubfx r1,r9,#16,#8;ubfx r12,r10,#16,#8;add r1,r1,r12;adds r1,#1;lsrs r1,#1;orr lr,lr,r1,lsl #8;'
        # Pair 1 lookup (b0 -> r9, b1 -> r10)
        'ubfx r12,r0,#16,#8;orr r9,r3,r12;ldr r9,[r8,r9,lsl #2];'
        'lsrs r1,r0,#24;cmp r12,r1;beq nv16_qs1;'
        'orr r10,r3,r1;ldr r10,[r8,r10,lsl #2];b nv16_qd1;'
        'nv16_qs1:mov r10,r9;'
        # Pack pair 1 Y -> r2[31:16], UV -> lr[31:16], then single 32-bit word stores
        'nv16_qd1:uxtb r12,r9;orr r2,r2,r12,lsl #16;uxtb r12,r10;orr r2,r2,r12,lsl #24;str r2,[r6],#4;'
        'ubfx r1,r9,#8,#8;ubfx r12,r10,#8,#8;add r1,r1,r12;adds r1,#1;lsrs r1,#1;orr lr,lr,r1,lsl #16;'
        'ubfx r1,r9,#16,#8;ubfx r12,r10,#16,#8;add r1,r1,r12;adds r1,#1;lsrs r1,#1;orr lr,lr,r1,lsl #24;str lr,[r7],#4;'
        'subs r11,#1;bne nv16_bquad;'
        'add r12,sp,#32;ldmia r12,{r0-r3,r6,r7,r9,r10};stmia r4!,{r0-r3,r6,r7,r9,r10};'
        'add r12,sp,#64;ldmia r12,{r0-r3,r6,r7,r9,r10};stmia r5!,{r0-r3,r6,r7,r9,r10};'
        'ldr r11,[sp,#28];subs r11,#32;str r11,[sp,#28];b nv16_burst;'

        # Tail loop for width % 32 (even pixels < 32)
        'nv16_tail:ldr r9,[sp,#28];'
        'nv16_col:cmp r9,#0;beq nv16_row_end;'
        'ldrb r0,[r4,#0];ldrb r1,[r4,#1];'
        'ldrb r2,[r5,#0];ldrb r3,[r5,#1];'
        'lsls r2,r2,#8;orr r2,r2,r3,lsl #16;'
        'orr r10,r2,r0;ldr r10,[r8,r10,lsl #2];'
        'cmp r0,r1;beq nv16_same;'
        'orr r11,r2,r1;ldr r11,[r8,r11,lsl #2];b nv16_store;'
        'nv16_same:mov r11,r10;'
        'nv16_store:strb r10,[r4],#1;strb r11,[r4],#1;'
        'ubfx r0,r10,#8,#8;ubfx r1,r11,#8,#8;add r0,r0,r1;adds r0,#1;lsrs r0,#1;strb r0,[r5],#1;'
        'ubfx r0,r10,#16,#8;ubfx r1,r11,#16,#8;add r0,r0,r1;adds r0,#1;lsrs r0,#1;strb r0,[r5],#1;'
        'subs r9,#2;b nv16_col;'

        'nv16_row_end:ldr r4,[sp,#20];ldr r5,[sp,#24];ldr r6,[sp,#12];'
        'ldr r0,[sp,#8];cbz r0,nv16_no_cl;'
        f'mov r0,r4;mov r1,r6;{n(CACHE_CLEAN)}'
        f'mov r0,r5;mov r1,r6;{n(CACHE_CLEAN)}'
        'nv16_no_cl:ldr r0,[sp,#0];add r4,r4,r0;ldr r0,[sp,#4];add r5,r5,r0;'
        'ldr r7,[sp,#16];subs r7,#1;str r7,[sp,#16];'
        # Refresh popup every 256 rows on full-size frames so both DISP1 ping-pong banks stay solid.
        'ldr r1,[sp,#96];cmp r1,#512;blo nv16_row;'
        'tst r7,#0xff;bne nv16_row;cmp r7,#0;beq nv16_row;'
        'movs r0,#0;bl plut_draw_popup;b nv16_row;'
        'nv16_done:ldr r1,[sp,#96];cmp r1,#512;blo nv16_exit;'
        'movs r0,#1;bl plut_draw_popup;'
        'nv16_exit:add sp,#104;pop {r4-r11,pc};'
    )


def _apply_nv12_asm():
    """plut_apply_nv12(r0=desc_block{yb,cb,w,h,ys,cs,table,cached})."""
    return (
        'plut_apply_nv12:push {r4-r11,lr};sub sp,#28;'
        'ldr r4,[r0,#0];ldr r5,[r0,#4];ldr r6,[r0,#8];ldr r7,[r0,#12];'
        'ldr r1,[r0,#16];str r1,[sp,#0];ldr r1,[r0,#20];str r1,[sp,#4];'
        'ldr r8,[r0,#24];ldr r1,[r0,#28];str r1,[sp,#8];'
        'nv12_row:cmp r7,#2;blo nv12_done;'
        'ldr r1,[sp,#0];add r12,r4,r1;str r12,[sp,#20];'
        'ldr r0,[sp,#8];cbz r0,nv12_no_ci;'
        f'mov r0,r4;mov r1,r6;{n(CACHE_CLEAN_INVALIDATE)}'
        f'ldr r0,[sp,#20];mov r1,r6;{n(CACHE_CLEAN_INVALIDATE)}'
        f'mov r0,r5;mov r1,r6;{n(CACHE_CLEAN_INVALIDATE)}'
        'nv12_no_ci:str r4,[sp,#12];str r5,[sp,#16];ldr r12,[sp,#20];mov r9,r6;'
        'nv12_col:cmp r9,#0;beq nv12_row_end;'
        'ldrb r2,[r5,#0];ldrb r3,[r5,#1];lsls r2,r2,#8;orr r2,r2,r3,lsl #16;'
        'ldrb r0,[r4,#0];orr r0,r2,r0;ldr r10,[r8,r0,lsl #2];strb r10,[r4],#1;'
        'ldrb r0,[r4,#0];orr r0,r2,r0;ldr r11,[r8,r0,lsl #2];strb r11,[r4],#1;'
        'ubfx r0,r10,#8,#8;ubfx r1,r11,#8,#8;add r0,r0,r1;str r0,[sp,#24];'
        'ubfx r0,r10,#16,#8;ubfx r1,r11,#16,#8;add r3,r0,r1;'
        'ldrb r0,[r12,#0];orr r0,r2,r0;ldr r10,[r8,r0,lsl #2];strb r10,[r12],#1;'
        'ldrb r0,[r12,#0];orr r0,r2,r0;ldr r11,[r8,r0,lsl #2];strb r11,[r12],#1;'
        'ldr r0,[sp,#24];ubfx r1,r10,#8,#8;add r0,r0,r1;ubfx r1,r11,#8,#8;add r0,r0,r1;adds r0,#2;lsrs r0,#2;strb r0,[r5],#1;'
        'ubfx r0,r10,#16,#8;add r3,r3,r0;ubfx r1,r11,#16,#8;add r3,r3,r1;adds r3,#2;lsrs r3,#2;strb r3,[r5],#1;'
        'subs r9,#2;b nv12_col;'
        'nv12_row_end:ldr r4,[sp,#12];ldr r5,[sp,#16];'
        'ldr r0,[sp,#8];cbz r0,nv12_no_cl;'
        f'mov r0,r4;mov r1,r6;{n(CACHE_CLEAN)}'
        f'ldr r0,[sp,#20];mov r1,r6;{n(CACHE_CLEAN)}'
        f'mov r0,r5;mov r1,r6;{n(CACHE_CLEAN)}'
        'nv12_no_cl:ldr r0,[sp,#0];add r4,r4,r0,lsl #1;ldr r0,[sp,#4];add r5,r5,r0;'
        'subs r7,#2;'
        f'tst r7,#0x7e;bne nv12_row;cmp r7,#2;blo nv12_done;movs r0,#1;{n(RTOS_SLEEP)}b nv12_row;'
        'nv12_done:add sp,#28;pop {r4-r11,pc};'
    )


def _pool_and_load_asm(mipu_buf):
    """plut_release_pool(r0=state) and plut_ensure_loaded(r0=state, r1=slot) -> 1 or error."""
    return (
        'plut_release_pool:push {r4-r5,lr};mov r4,r0;'
        f'ldr r5,[r4,#{ST_WRAPPER}];cmp r5,#0;beq rel_done;'
        f'ldr r1,[r4,#{ST_POOL_IDX}];movs r2,#0;'
        f'str r2,[r4,#{ST_WRAPPER}];str r2,[r4,#{ST_TABLE}];str r2,[r4,#{ST_LOADED_SLOT}];'
        f'dmb sy;mov r0,r5;{n(POOL_FREE)}'
        'rel_done:pop {r4-r5,pc};'

        'plut_ensure_loaded:push {r4-r9,lr};sub sp,#544;'
        'mov r4,r0;mov r5,r1;'
        f'ldr r6,[r4,#{ST_TABLE}];cmp r6,#0;beq need_alloc;'
        f'ldr r0,[r4,#{ST_LOADED_SLOT}];cmp r0,r5;beq load_ok;'
        'b do_sd_load;'

        # Scan all 80 stock pools (0..0x4F) for an active pool with >= 64 MiB available.
        # Record the most specific failure reason in r9 (R_POOL_NO_AVAIL -> ALLOC_NULL -> RANGE -> PAGE).
        f'need_alloc:movs r7,#0;movs r9,#{R_POOL_NO_AVAIL};'
        'pool_scan:cmp r7,#0x50;bhs pool_scan_fail;'
        f'mov r0,r7;{n(POOL_INACTIVE)}cmp r0,#0;bne pool_next;'
        f'mov r0,r7;{c("r1", YF4_PAYLOAD_BYTES)}{n(POOL_AVAIL)}cmp r0,#1;blo pool_next;'
        f'{c("r0", POOL_OWNER_TAG)}mov r1,r7;{c("r2", YF4_PAYLOAD_BYTES)}{n(POOL_ALLOC)}'
        f'cmp r0,#0;bne got_wrapper;movs r9,#{R_POOL_ALLOC_NULL};b pool_next;'
        'got_wrapper:mov r8,r0;ldr r1,[r8,#4];cmp r1,#0;beq bad_range;'
        'ldr r6,[r1,#0];ldr r2,[r1,#4];'
        f'{c("r3", YF4_PAYLOAD_BYTES)}cmp r2,r3;blo bad_range;'
        f'{c("r3", POOL_DRAM_LO)}cmp r6,r3;blo bad_range;'
        f'{c("r3", POOL_DRAM_HI - YF4_PAYLOAD_BYTES)}cmp r6,r3;bhi bad_range;'
        'tst r6,#0x3f;bne bad_range;'
        'mov r0,r6;add r1,r0,#0x1000;movs r2,#0;bl plut_check_pages;'
        'cmp r0,#2;bne bad_page;'
        f'str r8,[r4,#{ST_WRAPPER}];str r7,[r4,#{ST_POOL_IDX}];str r6,[r4,#{ST_TABLE}];dmb sy;'
        'b do_sd_load;'
        f'bad_range:movs r9,#{R_POOL_RANGE};b free_try_next;'
        f'bad_page:movs r9,#{R_POOL_PAGE};'
        f'free_try_next:mov r0,r8;mov r1,r7;{n(POOL_FREE)}'
        'pool_next:adds r7,#1;b pool_scan;'
        'pool_scan_fail:mov r0,r9;b load_exit;'

        # Build "A:\\Z30\\LUT\\LUT1.YF4\0" at sp+512 (20 bytes).
        'do_sd_load:'
        f'movs r0,#0;str r0,[r4,#{ST_LOADED_SLOT}];'
        f'{c("r0", MS_CLOCK)}ldr r9,[r0];'
        'add r0,sp,#512;'
        + c('r1', int.from_bytes(b'A:\\Z', 'little')) + 'str r1,[r0,#0];'
        + c('r1', int.from_bytes(b'30\\L', 'little')) + 'str r1,[r0,#4];'
        + c('r1', int.from_bytes(b'UT\\L', 'little')) + 'str r1,[r0,#8];'
        + c('r1', int.from_bytes(b'UT0.', 'little')) + 'str r1,[r0,#12];'
        + c('r1', int.from_bytes(b'YF4\x00', 'little')) + 'str r1,[r0,#16];'
        'add r1,r5,#48;strb r1,[r0,#14];'
        f'movs r1,#0;movs r2,#0x20;{n(FS_OPEN)}'
        f'mov r8,r0;cmp r8,#0;bge open_ok;movs r0,#{R_FS_OPEN};b load_exit;'
        'open_ok:movs r0,#0;str r0,[sp,#536];'
        f'mov r0,r8;movs r1,#0;movs r2,#2;add r3,sp,#536;{n(FS_SEEK)}'
        f'ldr r0,[sp,#536];{c("r1", YF4_FILE_BYTES)}cmp r0,r1;beq size_ok;'
        f'mov r0,r8;{n(FS_CLOSE)}movs r0,#{R_FS_SIZE};b load_exit;'
        'size_ok:movs r0,#0;str r0,[sp,#536];'
        f'mov r0,r8;movs r1,#0;movs r2,#0;add r3,sp,#536;{n(FS_SEEK)}'
        # Read 512-byte header into 64B-aligned pool buffer r6 with cache maintenance (FS_READ uses DMA!),
        # then extract optional 'MP01' MIPU preview block at +0x60 before streaming the 64 MiB payload.
        f'mov r0,r6;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#536];mov r0,r8;mov r1,r6;movw r2,#{YF4_HEADER_BYTES};add r3,sp,#536;{n(FS_READ)}'
        f'cmp r0,#0;bne read_fail;ldr r0,[sp,#536];cmp r0,#{YF4_HEADER_BYTES};bne read_fail;'
        f'mov r0,r6;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'{c("r2", mipu_buf)}movs r0,#0;str r0,[r2,#0];dmb sy;'
        f'ldr r0,[r6,#{MIPU_BLOCK_OFFSET}];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne no_mipu_hdr;'
        f'add r0,r6,#{MIPU_BLOCK_OFFSET + 4};adds r1,r2,#4;movs r3,#{(MIPU_BLOCK_BYTES - 4) // 4};'
        'mipu_cp:ldr r7,[r0],#4;str r7,[r1],#4;subs r3,#1;bne mipu_cp;'
        f'dmb sy;{c("r0", MIPU_MAGIC)}str r0,[r2,#0];dmb sy;'
        'no_mipu_hdr:'
        # Stream 64 MiB payload in 256 KiB chunks directly into image-pool buffer r6.
        'movs r0,#0;bl plut_draw_popup;'
        'movs r7,#0;'
        f'chunk_loop:{c("r0", YF4_PAYLOAD_BYTES)}cmp r7,r0;bhs chunks_done;'
        f'add r0,r6,r7;{c("r1", LOAD_CHUNK)}{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#536];mov r0,r8;add r1,r6,r7;{c("r2", LOAD_CHUNK)}add r3,sp,#536;{n(FS_READ)}'
        f'cmp r0,#0;bne read_fail;ldr r0,[sp,#536];{c("r1", LOAD_CHUNK)}cmp r0,r1;bne read_fail;'
        f'add r0,r6,r7;{c("r1", LOAD_CHUNK)}{n(CACHE_CLEAN_INVALIDATE)}'
        f'{c("r0", LOAD_CHUNK)}add r7,r7,r0;'
        f'tst r7,#0x003c0000;bne chunk_loop;movs r0,#1;{n(RTOS_SLEEP)}b chunk_loop;'
        'chunks_done:'
        'movs r0,#1;bl plut_draw_popup;'
        f'mov r0,r8;{n(FS_CLOSE)}'
        f'dmb sy;str r5,[r4,#{ST_LOADED_SLOT}];'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];subs r0,r0,r9;str r0,[r4,#{ST_LOAD_MS}];'
        'load_ok:movs r0,#1;b load_exit;'
        f'read_fail:movs r0,#1;bl plut_draw_popup;mov r0,r8;{n(FS_CLOSE)}movs r0,#{R_FS_READ};'
        'load_exit:add sp,#544;pop {r4-r9,pc};'
    )


def _boot_preview_asm(ensure, plut_get, buffer, mipu_buf):
    """Load-time (IMU task): framework state, then the selected LUT's preview block; returns 1."""
    return (
        'push {r4-r8,lr};sub sp,#32;'
        f'{n(ensure)}cmp r0,#0;beq boot_done;{n(plut_get)}cmp r0,#0;beq boot_done;'
        f'ldr r5,[r0,#{ST_SLOT}];cmp r5,#0;beq boot_done;cmp r5,#{LUT_SLOTS};bhi boot_done;'
        # "A:\Z30\LUT\LUTn.YF4" at sp (20 bytes), as plut_ensure_loaded builds it.
        'mov r0,sp;'
        + c('r1', int.from_bytes(b'A:\\Z', 'little')) + 'str r1,[r0,#0];'
        + c('r1', int.from_bytes(b'30\\L', 'little')) + 'str r1,[r0,#4];'
        + c('r1', int.from_bytes(b'UT\\L', 'little')) + 'str r1,[r0,#8];'
        + c('r1', int.from_bytes(b'UT0.', 'little')) + 'str r1,[r0,#12];'
        + c('r1', int.from_bytes(b'YF4\x00', 'little')) + 'str r1,[r0,#16];'
        'add r1,r5,#48;strb r1,[r0,#14];'
        f'movs r1,#0;movs r2,#0x20;{n(FS_OPEN)}mov r8,r0;cmp r8,#0;blt boot_done;'
        f'{c("r6", buffer)}mov r0,r6;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#24];mov r0,r8;mov r1,r6;movw r2,#{YF4_HEADER_BYTES};add r3,sp,#24;{n(FS_READ)}'
        f'mov r7,r0;mov r0,r8;{n(FS_CLOSE)}'
        f'cmp r7,#0;bne boot_done;ldr r0,[sp,#24];cmp r0,#{YF4_HEADER_BYTES};bne boot_done;'
        f'mov r0,r6;movw r1,#{YF4_HEADER_BYTES};{n(CACHE_CLEAN_INVALIDATE)}'
        f'ldr r0,[r6,#{MIPU_BLOCK_OFFSET}];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne boot_done;'
        f'{c("r2", mipu_buf)}movs r0,#0;str r0,[r2,#0];dmb sy;'
        f'add r0,r6,#{MIPU_BLOCK_OFFSET + 4};adds r1,r2,#4;movs r3,#{(MIPU_BLOCK_BYTES - 4) // 4};'
        'boot_cp:ldr r7,[r0],#4;str r7,[r1],#4;subs r3,#1;bne boot_cp;'
        f'dmb sy;{c("r0", MIPU_MAGIC)}str r0,[r2,#0];dmb sy;'
        # If the live view already runs, let it take the preview now (else its start does).
        f'movs r0,#0;{c("r1", LV_SETTINGS)}{n(LV_REFRESH)}cmp r0,#0;beq boot_done;movs r0,#0;{n(LV_COMMIT)}'
        'boot_done:movs r0,#1;add sp,#32;pop {r4-r8,pc};'
    )


def _hook_asm(get, state_offset):
    """photo_lut_hook(r0=args, r1=ctx, r2=site): called from 0x10096EE6 gate."""
    return (
        'photo_lut_hook:push {r4-r11,lr};sub sp,#40;'
        'mov r4,r0;mov r5,r1;mov r6,r2;'
        f'{n(get)}cmp r0,#0;beq hook_out;'
        f'{c("r1", state_offset)}add r7,r0,r1;'
        f'ldr r8,[r7,#{ST_SLOT}];cmp r8,#0;bne slot_active;'
        # Slot is OFF: if we still hold a 64 MiB lease and are not busy, release it.
        f'ldr r0,[r7,#{ST_WRAPPER}];cmp r0,#0;beq hook_out;'
        f'add r0,r7,#{ST_BUSY};ldrex r1,[r0];cmp r1,#0;bne hook_clrex;'
        'movs r2,#1;strex r3,r2,[r0];cmp r3,#0;bne hook_out;dmb sy;'
        'mov r0,r7;bl plut_release_pool;'
        f'dmb sy;movs r0,#0;str r0,[r7,#{ST_BUSY}];b hook_out;'
        'hook_clrex:clrex;b hook_out;'

        f'slot_active:cmp r8,#{LUT_SLOTS};bhi hook_out;'
        f'ldr.w r0,[r5,#{INFO_FIELD}];cmp r0,#0;beq hook_out;'
        f'ldrb.w r1,[r0,#{KIND_OFFSET}];movs r9,#0;'
        f'{c("r0", SITE_MAIN)}cmp r6,r0;bne chk_second;'
        f'cmp r1,#{KIND_JPEG};beq site_ok;cmp r1,#{KIND_RAW_JPEG};beq site_ok;b hook_out;'
        f'chk_second:{c("r0", SITE_SECOND)}cmp r6,r0;bne chk_prev;'
        f'cmp r1,#{KIND_RAW};beq site_ok;b hook_out;'
        f'chk_prev:{c("r0", SITE_PREV_A)}cmp r6,r0;beq is_prev;'
        f'{c("r0", SITE_PREV_B)}cmp r6,r0;beq is_prev;'
        f'{c("r0", SITE_PREV_C)}cmp r6,r0;bne hook_out;'
        f'is_prev:cmp r1,#{KIND_JPEG};bne hook_out;movs r9,#1;'

        # Acquire busy guard so pool teardown cannot free our table mid-frame.
        f'site_ok:add r0,r7,#{ST_BUSY};ldrex r1,[r0];cmp r1,#0;bne hook_clrex;'
        'movs r2,#1;strex r3,r2,[r0];cmp r3,#0;bne hook_out;dmb sy;'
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

        # Check Y plane pages via ATS1CPW.
        'ldr r0,[sp,#0];ldr r1,[sp,#12];subs r1,#1;ldr r2,[sp,#16];mla r1,r1,r2,r0;ldr r2,[sp,#8];add r1,r1,r2;'
        'cmp r1,r0;bls err_desc;'
        'ldr r2,[sp,#4];cmp r2,r0;bls no_ov1;cmp r1,r2;bhi err_desc;'
        f'no_ov1:add r2,r7,#{ST_PAR};bl plut_check_pages;'
        'cmp r0,#0;beq err_mode;cmp r0,#0x100;beq err_trans;cmp r0,#0x200;beq err_mem;'
        'subs r0,#1;str r0,[sp,#28];'                # cached = (pages == 2)

        # Check UV plane pages via ATS1CPW.
        'ldr r0,[sp,#4];ldr r1,[sp,#12];cmp r11,#2;it eq;lsreq r1,r1,#1;'
        'subs r1,#1;ldr r2,[sp,#20];mla r1,r1,r2,r0;ldr r2,[sp,#8];add r1,r1,r2;'
        'cmp r1,r0;bls err_desc;movs r2,#0;bl plut_check_pages;'
        'cmp r0,#0;beq err_mode;cmp r0,#0x100;beq err_trans;cmp r0,#0x200;beq err_mem;'
        'cmp r0,#2;bne uv_cache_done;movs r0,#1;str r0,[sp,#28];'

        # Ensure the 64 MiB .YF4 table for slot r8 is resident in image pool.
        'uv_cache_done:mov r0,r7;mov r1,r8;bl plut_ensure_loaded;'
        'cmp r0,#1;bne err_code;'
        f'ldr r0,[r7,#{ST_TABLE}];str r0,[sp,#24];'

        # Apply YF4 transform in place.
        'mov r0,sp;cmp r11,#2;beq run_nv12;'
        'bl plut_apply_nv16;b apply_done;'
        'run_nv12:bl plut_apply_nv12;'
        'apply_done:'
        f'movs r0,#{R_OK};b record_done;'

        f'err_desc:movs r0,#{R_DESCRIPTOR};b record_done;'
        f'err_mode:movs r0,#{R_MODE};b record_done;'
        f'err_trans:movs r0,#{R_TRANSLATION};b record_done;'
        f'err_mem:movs r0,#{R_MEMORY};b record_done;'
        'err_code:'
        'record_done:cmp r9,#0;bne release_busy;'
        f'str r0,[r7,#{ST_CODE}];cmp r0,#{R_OK};bne release_busy;'
        f'{c("r1", MS_CLOCK)}ldr r1,[r1];ldr r2,[sp,#32];subs r1,r1,r2;str r1,[r7,#{ST_MS}];'
        f'ldr r1,[r7,#{ST_COUNT}];adds r1,#1;str r1,[r7,#{ST_COUNT}];'
        f'release_busy:dmb sy;movs r0,#0;str r0,[r7,#{ST_BUSY}];'
        'hook_out:add sp,#40;pop {r4-r11,pc};'
    )


def _gate_asm(hook):
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq gate_hit;' for site in date_stamp.CALL_SITES)
    return (
        f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b gate_out;'
        f'gate_hit:ldr r0,[sp];mov r1,r4;mov r2,r5;{n(hook)}'
        f'gate_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {date_stamp.RESUME | 1};'
    )


def _is_empty_gate_asm(get, state_offset, release_fn):
    """Hook at 0x100CC6F6(r0=pool_idx): release our 64 MiB lease when stock checks emptiness."""
    return (
        'push {r0-r3,r4,lr};mov r4,r0;'
        f'{n(get)}cmp r0,#0;beq emp_out;'
        f'{c("r1", state_offset)}add r1,r0,r1;'
        f'ldr r2,[r1,#{ST_WRAPPER}];cmp r2,#0;beq emp_out;'
        f'ldr r2,[r1,#{ST_POOL_IDX}];cmp r2,r4;bne emp_out;'
        f'add r2,r1,#{ST_BUSY};ldrex r3,[r2];cmp r3,#0;bne emp_clrex;'
        'movs r0,#1;strex r3,r0,[r2];cmp r3,#0;bne emp_out;dmb sy;'
        f'push {{r1,r2}};mov r0,r1;{n(release_fn)}pop {{r1,r2}};'
        'dmb sy;movs r0,#0;str r0,[r2];b emp_out;'
        'emp_clrex:clrex;'
        'emp_out:pop {r0-r3,r4,lr};'
        f'push {{r4,r5,r6,lr}};mov r5,r0;{n(0x100CC890)}mov r0,r5;'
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


def _mipu_hook_asm(get, state_offset, mipu_buf):
    """Hook at 0x100C93B6(r0=mipu_handle, r1=param_struct, r2, r3) for 60fps MIPU Live View LUT preview.

    Only intercepts the 5 Live View / Video return addresses (MIPU0/1 init 0x42180802 and
    per-frame refresh 0x100C9FBE/0x100C9FD2). Still photo capture (0x42180801) passes
    straight through untouched so the exact 64 MiB .YF4 3D LUT runs cleanly at 0x10096EE6.
    """
    lv_checks = ''.join(f'{c("r12", site)}cmp lr,r12;beq mipu_lv_hit;' for site in MIPU_LV_RETURN_SITES)
    return (
        f'mipu_gate:{lv_checks}'
        'mipu_call_stock:'
        'push.w {r4-r8,lr};mov r5,r1;mov r4,r0;mov.w r7,#0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {MIPU_APPLY_RESUME | 1};'

        'mipu_lv_hit:push {r4-r6,lr};mov r4,r0;mov r5,r1;'
        'bl mipu_call_stock;'
        'mov r6,r0;cmp r6,#0;bne mipu_ret;'
        f'{c("r0", mipu_buf)}ldr r0,[r0,#0];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne mipu_ret;'
        f'{n(get)}cmp r0,#0;beq mipu_ret;'
        f'{c("r1", state_offset)}add r0,r0,r1;'
        f'ldr r1,[r0,#{ST_SLOT}];cmp r1,#0;beq mipu_ret;cmp r1,#{LUT_SLOTS};bhi mipu_ret;'
        'mov r0,r4;mov r1,r5;bl plut_mipu_overlay;'
        'mipu_ret:mov r0,r6;pop {r4-r6,pc};'

        # plut_mipu_overlay(r0=mipu_handle, r1=param_struct):
        # Composes compiled CMAT + 3x205 TONE_LUT + 257 Y2C_GAIN onto stock tables and writes via stock HAL.
        'plut_mipu_overlay:push {r4-r11,lr};sub sp,#528;'
        f'mov r4,r0;mov r5,r1;{c("r6", mipu_buf)}'

        # 1. CMAT (3x3 Q10 left-multiply: out = our_cmat * stock_cmat, clamped to signed 13-bit)
        'ldr r7,[r5,#0x54];cmp r7,#0;beq ov_tone;'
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
        'add r0,r9,r9,lsl #1;add r0,r0,r10;strh r11,[sp,r0,lsl #1];'
        'adds r10,#1;cmp r10,#3;blo cm_col;'
        'adds r9,#1;cmp r9,#3;blo cm_row;'
        'ldrh r0,[r7,#18];strh r0,[sp,#18];'
        f'mov r0,r4;mov r1,sp;{n(MIPU_WRITE_CMAT)}'

        # 2. TONE_LUT R/G/B (6 slots: ch=0..2, bank=0..1, 205 uint16 entries, monotonic)
        'ov_tone:ldr r7,[r5,#0x5c];cmp r7,#0;beq ov_y2c;'
        'movs r8,#0;'            # r8 = slot (0..5)
        'tn_slot:ldr r9,[r7,r8,lsl #2];cmp r9,#0;beq tn_next;'
        'ldrh r10,[r9,#408];cmp r10,#256;blo tn_next;'     # r10 = M = stock[204]
        'lsrs r0,r8,#1;movs r1,#34;mul r0,r0,r1;add r0,r6,r0;adds r0,#28;str r0,[sp,#520];'  # curve ptr
        'movs r11,#0;'           # r11 = prev (monotonicity floor)
        'movs r3,#0;'            # r3 = i (0..204)
        'tn_i:ldrh r0,[r9,r3,lsl #1];'
        'lsls r0,r0,#16;udiv r0,r0,r10;'                   # pos in [0..65536]
        'ldr r12,[sp,#520];'
        'cmp r0,#65536;blo tn_interp;'
        'ldrh r0,[r12,#32];b tn_scale;'
        'tn_interp:lsrs r1,r0,#12;ubfx r2,r0,#0,#12;'      # idx = 0..15, frac = 0..4095
        'ldrh r0,[r12,r1,lsl #1];adds r1,#1;ldrh r1,[r12,r1,lsl #1];'
        'subs r1,r1,r0;mul r1,r1,r2;asrs r1,r1,#12;add r0,r0,r1;'
        'tn_scale:mul r0,r0,r10;add r0,r0,#2048;lsrs r0,r0,#12;'
        'cmp r0,r11;it lo;movlo r0,r11;'
        'cmp r0,r10;it hi;movhi r0,r10;'
        'mov r11,r0;strh r0,[sp,r3,lsl #1];'
        'adds r3,#1;cmp r3,#205;blo tn_i;'
        'movs r0,#0;strh r0,[sp,#410];'
        f'mov r0,r4;and r1,r8,#1;lsrs r2,r8,#1;mov r3,sp;{n(MIPU_WRITE_TONE)}'
        'tn_next:adds r8,#1;cmp r8,#6;blo tn_slot;'

        # 3. Y2C_GAIN A/B (2 banks at y2c_tbl[2..3], 257 uint16 entries, 5 anchors at 32/64/128/192/224)
        'ov_y2c:ldr r7,[r5,#0x78];cmp r7,#0;beq ov_done;'
        'movs r8,#0;'            # r8 = bank (0..1)
        'y2_bank:adds r0,r8,#2;ldr r9,[r7,r0,lsl #2];cmp r9,#0;beq y2_next;'
        'ldr r0,[r6,#4];tst r0,#2;beq y2_color;'
        # Pure B&W mode: zero all 129 words (516 bytes) -> instant hardware monochrome!
        'mov r0,sp;movs r1,#0;movs r2,#129;'
        'y2_z:str r1,[r0],#4;subs r2,#1;bne y2_z;b y2_write;'
        'y2_color:add r10,r6,#0x82;movs r3,#0;'             # r10 = y2c[0..4], r3 = i (0..256)
        'y2_i:cmp r3,#32;bhi y2_s1;ldrh r0,[r10,#0];b y2_mul;'
        'y2_s1:cmp r3,#64;bhi y2_s2;ldrh r0,[r10,#0];ldrh r1,[r10,#2];subs r1,r1,r0;subs r2,r3,#32;mul r1,r1,r2;add r0,r0,r1,asr #5;b y2_mul;'
        'y2_s2:cmp r3,#128;bhi y2_s3;ldrh r0,[r10,#2];ldrh r1,[r10,#4];subs r1,r1,r0;subs r2,r3,#64;mul r1,r1,r2;add r0,r0,r1,asr #6;b y2_mul;'
        'y2_s3:cmp r3,#192;bhi y2_s4;ldrh r0,[r10,#4];ldrh r1,[r10,#6];subs r1,r1,r0;subs r2,r3,#128;mul r1,r1,r2;add r0,r0,r1,asr #6;b y2_mul;'
        'y2_s4:cmp r3,#224;bhi y2_s5;ldrh r0,[r10,#6];ldrh r1,[r10,#8];subs r1,r1,r0;subs r2,r3,#192;mul r1,r1,r2;add r0,r0,r1,asr #5;b y2_mul;'
        'y2_s5:ldrh r0,[r10,#8];'
        'y2_mul:ldrh r1,[r9,r3,lsl #1];mul r0,r0,r1;add r0,r0,#512;lsrs r0,r0,#10;'
        'movw r1,#4095;cmp r0,r1;it hi;movhi r0,r1;'
        'strh r0,[sp,r3,lsl #1];adds r3,#1;movw r1,#257;cmp r3,r1;blo y2_i;'
        'movs r0,#0;strh r0,[sp,#514];'
        f'y2_write:mov r0,r4;mov r1,r8;movs r2,#1;mov r3,sp;{n(MIPU_WRITE_Y2C)}'
        'y2_next:adds r8,#1;cmp r8,#2;blo y2_bank;'

        'ov_done:add sp,#528;pop {r4-r11,pc};'
    )


def build_core(address, get, state_offset, bitmap_addr, palette_addr, banks_addr, mipu_buf):
    """Assemble the Photo LUT hook + loader + NV16/NV12 kernels as one block.

    Entry table:
      +0: photo_lut_hook(args, ctx, site)
      +4: plut_release_pool(state)
      +8: plut_ensure_loaded(state, slot)
    """
    src = (
        'b.w photo_lut_hook;b.w plut_release_pool;b.w plut_ensure_loaded;'
        + _hook_asm(get, state_offset)
        + _pool_and_load_asm(mipu_buf)
        + _apply_nv16_asm()
        + _apply_nv12_asm()
        + _popup_asm(bitmap_addr, palette_addr, banks_addr)
        + _check_pages_asm()
    )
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

    bitmap_addr = plan.alloc(popup_art.sprite_bytes())
    palette_addr = plan.alloc(popup_art.palette_bytes())
    banks_addr = plan.alloc(bytes(8))
    mipu_buf = plan.alloc(bytes(MIPU_BLOCK_BYTES))
    core_addr = plan.address
    core_code = build_core(core_addr, get, control['state_offset'], bitmap_addr, palette_addr, banks_addr, mipu_buf)
    plan.alloc(core_code)
    hook_addr = core_addr
    release_addr = core_addr + 4
    if 'core_cell' in control:
        import struct
        plan.put(int(control['core_cell'], 16), struct.pack('<I', core_addr))

    # Install 60fps MIPU Live View / Video preview hook at 0x100C93B6 (Still Capture untouched).
    mipu_addr = plan.address
    mipu_code = assemble(_mipu_hook_asm(get, control['state_offset'], mipu_buf), mipu_addr, MIPU_HOOK_BYTES)
    plan.alloc(mipu_code)
    plan.edit(MIPU_APPLY, jump(MIPU_APPLY, mipu_addr, len(MIPU_APPLY_EXPECTED)),
              'Photo LUT: 60fps MIPU hardware Live View preview', MIPU_APPLY_EXPECTED)

    # Install automatic release gate at 0x100CC6F6 (is_pool_empty) and 0x100CC710 (teardown).
    emp_addr = plan.address
    emp_code = assemble(_is_empty_gate_asm(get, control['state_offset'], release_addr), emp_addr, TEARDOWN_GATE_BYTES)
    plan.alloc(emp_code)
    plan.edit(POOL_IS_EMPTY, jump(POOL_IS_EMPTY, emp_addr, len(POOL_IS_EMPTY_EXPECTED)),
              'Photo LUT: release 64 MiB pool lease when stock checks pool emptiness', POOL_IS_EMPTY_EXPECTED)

    td_addr = plan.address
    td_code = assemble(_teardown_gate_asm(get, control['state_offset'], release_addr), td_addr, TEARDOWN_GATE_BYTES)
    plan.alloc(td_code)
    plan.edit(POOL_TEARDOWN, jump(POOL_TEARDOWN, td_addr, len(POOL_TEARDOWN_EXPECTED)),
              'Photo LUT: release 64 MiB pool lease before mode-switch teardown', POOL_TEARDOWN_EXPECTED)

    info = dict(
        hook=hex(hook_addr | 1),
        release=hex(release_addr | 1),
        core_bytes=len(core_code),
        teardown_site=hex(POOL_TEARDOWN),
        teardown_gate=hex(td_addr | 1),
        mipu_site=hex(MIPU_APPLY),
        mipu_gate=hex(mipu_addr | 1),
        mipu_buf=hex(mipu_buf),
        state_offset=control['state_offset'],
        call_sites=[hex(site) for site in date_stamp.CALL_SITES],
        pool_candidates=[hex(i) for i in POOL_CANDIDATES],
        yf4_file_bytes=YF4_FILE_BYTES,
        camera_verified=False,
    )
    if not downstream:
        gate_addr = plan.address
        gate_code = assemble(_gate_asm(hook_addr), gate_addr, GATE_BYTES)
        plan.alloc(gate_code)
        address, expected, _ = date_stamp.GATE
        plan.edit(address, jump(address, gate_addr, len(expected)),
                  'Photo LUT gate at the stock JPEG encode gateway', expected)
        info.update(gate=hex(address), gate_entry=hex(gate_addr | 1),
                    resume=hex(date_stamp.RESUME | 1))
    if getattr(plan, 'card', False):
        # Card builds: at load, restore the extension settings (the selected LUT) and read just
        # the selected file's MP01 preview block, so the live view shows the LUT from power-on;
        # the 64 MiB table still loads at the first shot (plut_ensure_loaded).
        ensure = int(plan.features['menu_framework']['functions']['ensure'], 16) & ~1
        plut_get = int(control['functions']['plut_get'], 16) & ~1
        buffer = plan.alloc(bytes(YF4_HEADER_BYTES + 64))
        buffer = (buffer + 63) & ~63                       # 64-byte aligned: FS_READ uses DMA
        boot = plan.alloc(bytes(BOOT_BYTES))
        plan.put(boot, assemble(_boot_preview_asm(ensure, plut_get, buffer, mipu_buf), boot, BOOT_BYTES))
        plan.on_load(boot)
        info.update(boot_preview=hex(boot | 1), boot_buffer=hex(buffer))
    plan.features['photo_lut'] = info
