# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Standalone Cloud Color (NP3 Direct-ISP) core runtime.

Separate from the 64 MiB / NU20 Photo LUT pipeline (Z30\\LUT\\), and exclusive with it:
  - Scans A:\\Z30\\NP3\\B01..16.YF4 (fallback B1..9.YF4 / C1..9.YF4)
  - Stores titles and 1 KiB MP01+HS01+RG01 Direct-ISP tables in its own RAM cache
  - Populates its own np3_mipu_buf consumed by photo_lut's MIPU_APPLY hook when Photo LUT is OFF
  - Choosing a preset switches Photo LUT OFF (np3_apply_preview in RAM, WCL1 on save);
    at boot a saved Photo LUT wins over a saved preset
  - Locks Picture Control (0x0526) to Standard (1) while active so Creative/Monochrome bases
    never corrupt calibrated Direct-ISP overlays
"""
import struct
from .color_mode import PC
from ...assembly import assemble, constant as c, invoke as n
from ...host.photo_lut import (
    MIPU_BLOCK_OFFSET,
    MIPU_EXT_TOTAL_BYTES,
    MIPU_FLAG_DIRECT_ISP,
    MIPU_FLAG_RGB65,
    MIPU_FLAG_VALID,
    MIPU_MAGIC,
    MIPU_TOTAL_BYTES,
    RGB65_BLOCK_BYTES,
    RGB65_FLAG_VALID,
    RGB65_MAGIC,
    YF4_HEADER_BYTES,
    YF4_MAGIC,
)

NP3_CORE_BYTES = 1792
NP3_BOOT_BYTES = 256
NP3_STD_GUARD_BYTES = 384


def _np3_core_asm(np3_cache, np3_hdr_buf, np3_mipu_buf, off_str, empty_str, stock_snap,
                  plut_get=0, mipu_buf=0):
    """Standalone Cloud Color (NP3 Direct-ISP) core block.

    Entry table (from np3_core_addr):
      +0:  np3_scan_slots(force) -> found_count
      +4:  np3_apply_preview(state, slot, flags) -> 1 or 0
      +8:  np3_slot_name(slot) -> ascii_ptr
      +12: np3_next_slot(cur_slot, delta) -> slot
    """
    from . import photo_lut as pl

    # Cover both engines and the generation bump with the same publication
    # sequence. Never leave it odd over file I/O or the property nudge.
    begin = f'{c("r2", stock_snap + pl.SNAP_SEQ)}ldr r0,[r2];adds r0,#1;str r0,[r2];dmb sy;'
    end = f'dmb sy;{c("r2", stock_snap + pl.SNAP_SEQ)}ldr r0,[r2];adds r0,#1;str r0,[r2];dmb sy;'
    lut_off = '' if not plut_get else (
        f'{n(plut_get)}cmp r0,#0;beq nap_lut_buf;movs r1,#0;'
        f'str r1,[r0,#{pl.ST_SLOT}];str r1,[r0,#{pl.ST_CODE}];'
        f'nap_lut_buf:movs r1,#0;{c("r3", mipu_buf)}str r1,[r3,#0];dmb sy;'
    )
    return (
        'b.w np3_scan_slots;b.w np3_apply_preview;b.w np3_slot_name;b.w np3_next_slot;'

        # np3_open_slot(r0=slot 1..16) -> fd or <0.
        # Tries A:\Z30\NP3\B01..16.YF4, then B1..9.YF4, then C1..9.YF4.
        'np3_open_slot:push {r4,lr};sub sp,#24;mov r4,r0;'
        f'cmp r4,#1;blo nos_fail;cmp r4,#{pl.LUT_SLOTS};bhi nos_fail;'
        'mov r0,sp;'
        + c('r1', int.from_bytes(b'A:\\Z', 'little')) + 'str r1,[r0,#0];'
        + c('r1', int.from_bytes(b'30\\N', 'little')) + 'str r1,[r0,#4];'
        + c('r1', int.from_bytes(b'P3\\B', 'little')) + 'str r1,[r0,#8];'
        + c('r1', int.from_bytes(b'00.Y', 'little')) + 'str r1,[r0,#12];'
        + c('r1', int.from_bytes(b'F4\x00\x00', 'little')) + 'str r1,[r0,#16];'
        'movs r1,#10;udiv r2,r4,r1;mls r3,r2,r1,r4;'
        'adds r2,#48;strb r2,[r0,#12];adds r3,#48;strb r3,[r0,#13];'
        f'movs r1,#0;movs r2,#0x20;{n(pl.FS_OPEN)}'
        'cmp r0,#0;bge nos_done;'
        'cmp r4,#9;bhi nos_done;'
        # Fallback 1: A:\Z30\NP3\B1..9.YF4
        'mov r0,sp;'
        + c('r1', int.from_bytes(b'0.YF', 'little')) + 'str r1,[r0,#12];'
        + c('r1', int.from_bytes(b'4\x00\x00\x00', 'little')) + 'str r1,[r0,#16];'
        'add r1,r4,#48;strb r1,[r0,#12];'
        f'movs r1,#0;movs r2,#0x20;{n(pl.FS_OPEN)}'
        'cmp r0,#0;bge nos_done;'
        # Fallback 2: A:\Z30\NP3\C1..9.YF4
        'mov r0,sp;movs r1,#67;strb r1,[r0,#11];'
        f'movs r1,#0;movs r2,#0x20;{n(pl.FS_OPEN)}b nos_done;'
        'nos_fail:mvn r0,#0;'
        'nos_done:add sp,#24;pop {r4,pc};'

        # np3_scan_slots(r0=force) -> found_count.
        'np3_scan_slots:push {r4-r10,lr};sub sp,#16;'
        f'{c("r4", np3_cache)}'
        'cmp r0,#0;bne nsc_try_lock;'
        'ldr r1,[r4,#0];tst r1,#1;beq nsc_try_lock;'
        'lsrs r0,r1,#8;b nsc_ret;'
        'nsc_try_lock:ldrex r1,[r4];tst r1,#2;bne nsc_busy;'
        'orr r2,r1,#2;strex r3,r2,[r4];cmp r3,#0;bne nsc_try_lock;dmb sy;'
        'cmp r0,#0;bne nsc_start;'
        'tst r1,#1;beq nsc_start;'
        'str r1,[r4];dmb sy;lsrs r0,r1,#8;b nsc_ret;'
        'nsc_busy:clrex;ldr r0,[r4,#0];lsrs r0,r0,#8;b nsc_ret;'
        'nsc_start:movs r5,#1;movs r10,#0;'
        f'nsc_loop:cmp r5,#{pl.LUT_SLOTS};bhi nsc_done;'
        f'subs r0,r5,#1;movw r1,#{pl.CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;add r6,r4,r0;'
        'movs r0,#0;str r0,[r6,#0];str r0,[r6,#36];'
        f'str r0,[r6,#{36 + MIPU_TOTAL_BYTES}];'
        'mov r0,r5;bl np3_open_slot;mov r7,r0;cmp r7,#0;blt nsc_empty;'
        f'{c("r8", np3_hdr_buf)}mov r0,r8;movw r1,#{YF4_HEADER_BYTES};{n(pl.CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#0];mov r0,r7;mov r1,r8;movw r2,#{YF4_HEADER_BYTES};mov r3,sp;{n(pl.FS_READ)}'
        f'cmp r0,#0;bne nsc_close_empty;ldr r0,[sp,#0];cmp r0,#{YF4_HEADER_BYTES};bne nsc_close_empty;'
        f'mov r0,r8;movw r1,#{YF4_HEADER_BYTES};{n(pl.CACHE_CLEAN_INVALIDATE)}'
        f'ldr r0,[r8,#0];{c("r1", YF4_MAGIC)}cmp r0,r1;bne nsc_close_empty;'
        f'ldr r0,[r8,#{MIPU_BLOCK_OFFSET}];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne nsc_close_empty;'
        f'ldr r0,[r8,#{MIPU_BLOCK_OFFSET + 4}];tst r0,#{MIPU_FLAG_DIRECT_ISP};beq nsc_close_empty;'
        f'tst r0,#{MIPU_FLAG_VALID};beq nsc_close_empty;'
        'movs r9,#3;'
        # Copy custom title from hdr+48..+79 into cache+4..+35
        'add r0,r8,#48;adds r1,r6,#4;movs r2,#0;'
        'nsc_name:ldrb r3,[r0,r2];cmp r3,#32;blo nsc_name_end;cmp r3,#126;bhi nsc_name_end;'
        'strb r3,[r1,r2];adds r2,#1;cmp r2,#31;blo nsc_name;'
        'nsc_name_end:movs r3,#0;strb r3,[r1,r2];'
        'cmp r2,#0;bne nsc_cp_mp;'
        'movs r3,#66;strb r3,[r1,#0];'
        'movs r2,#10;udiv r0,r5,r2;mls r3,r0,r2,r5;adds r0,#48;strb r0,[r1,#1];adds r3,#48;strb r3,[r1,#2];'
        'movs r0,#0;strb r0,[r1,#3];'
        # Copy 408 B MP01+HS01 block into cache+36..+443
        f'nsc_cp_mp:add r0,r8,#{MIPU_BLOCK_OFFSET};adds r1,r6,#36;movs r2,#{MIPU_TOTAL_BYTES // 4};'
        'nsc_mp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne nsc_mp;'
        # Read optional 400 B RG01 block into cache+36+408.
        # If MIPU_FLAG_RGB65 is advertised but the second sector is missing/truncated/corrupt,
        # reject the slot (nsc_close_empty) rather than exposing a dangling RGB65 flag.
        f'ldr r0,[r8,#{MIPU_BLOCK_OFFSET + 4}];tst r0,#{MIPU_FLAG_RGB65};beq nsc_close_ok;'
        f'mov r0,r8;movw r1,#{RGB65_BLOCK_BYTES};{n(pl.CACHE_CLEAN_INVALIDATE)}'
        f'movs r0,#0;str r0,[sp,#0];mov r0,r7;mov r1,r8;movw r2,#{RGB65_BLOCK_BYTES};mov r3,sp;{n(pl.FS_READ)}'
        f'cmp r0,#0;bne nsc_close_empty;ldr r0,[sp,#0];cmp r0,#{RGB65_BLOCK_BYTES};bne nsc_close_empty;'
        f'mov r0,r8;movw r1,#{RGB65_BLOCK_BYTES};{n(pl.CACHE_CLEAN_INVALIDATE)}'
        f'ldr r0,[r8,#0];{c("r1", RGB65_MAGIC)}cmp r0,r1;bne nsc_close_empty;'
        f'ldr r0,[r8,#4];tst r0,#{RGB65_FLAG_VALID};beq nsc_close_empty;'
        f'mov r0,r8;add r1,r6,#{36 + MIPU_TOTAL_BYTES};movs r2,#{RGB65_BLOCK_BYTES // 4};'
        'nsc_rg:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne nsc_rg;'
        f'nsc_close_ok:mov r0,r7;{n(pl.FS_CLOSE)}'
        'str r9,[r6,#0];adds r10,#1;b nsc_next;'
        f'nsc_close_empty:mov r0,r7;{n(pl.FS_CLOSE)}'
        'nsc_empty:movs r0,#0;str r0,[r6,#0];'
        'nsc_next:adds r5,#1;b nsc_loop;'
        'nsc_done:lsls r0,r10,#8;orr r0,r0,#1;dmb sy;str r0,[r4,#0];dmb sy;'
        'mov r0,r10;'
        'nsc_ret:add sp,#16;pop {r4-r10,pc};'

        # np3_apply_preview(r0=state, r1=slot, r2=flags) -> 1 or 0.
        # Matches plut_apply_preview: never calls LV_REFRESH/LV_COMMIT from the UI task (which
        # races the live-view task and freezes the i-menu). Instead bumps SNAP_GEN and uses the
        # safe 0x0526 Picture Control nudge (forcing Standard=1 base when slot > 0).
        'np3_apply_preview:push {r3-r11,lr};mov r11,r0;mov r4,r0;mov r5,r1;mov r9,r2;mov r10,r1;'
        f'cmp r5,#{pl.LUT_SLOTS};bhi nap_fail;'
        'cmp r5,#0;bne nap_slot;'
        f'{begin}{c("r8", np3_mipu_buf)}movs r0,#0;str r0,[r8,#0];str r0,[r8,#{MIPU_TOTAL_BYTES}];dmb sy;b nap_refresh;'
        f'nap_slot:{c("r6", np3_cache)}ldr r0,[r6,#0];tst r0,#1;bne nap_cached;'
        'tst r9,#1;bne nap_fail;movs r0,#0;bl np3_scan_slots;'
        f'nap_cached:dmb sy;subs r0,r5,#1;movw r1,#{pl.CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;add r6,r6,r0;'
        'ldr r0,[r6,#0];tst r0,#1;beq nap_fail;'
        f'{begin}{c("r8", np3_mipu_buf)}movs r1,#0;str r1,[r8,#0];dmb sy;'
        f'adds r0,r6,#40;adds r1,r8,#4;movs r2,#{(MIPU_EXT_TOTAL_BYTES - 4) // 4};'
        'nap_cp:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne nap_cp;'
        f'dmb sy;{c("r0", MIPU_MAGIC)}str r0,[r8,#0];dmb sy;'
        + lut_off +
        f'nap_refresh:{c("r4", stock_snap)}ldr r0,[r4,#{pl.SNAP_GEN}];adds r0,#1;str r0,[r4,#{pl.SNAP_GEN}];'
        f'{c("r1", stock_snap + pl.STOCK_SNAP_BYTES)}str r0,[r1,#{pl.SNAP_GEN}];dmb sy;mov r5,r0;{end}'
        f'{c("r0", pl.VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq nap_ph_ok;cmp r0,#2;bne nap_ret;'
        'nap_ph_ok:tst r9,#1;bne nap_nudge;'
        f'{c("r0", pl.VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#{pl.IMENU_VIEW};beq nap_ret;'
        f'ldr r0,[r4,#{pl.SNAP_FLAGS}];tst r0,#1;beq nap_nudge;'
        'movs r6,#3;'
        f'nap_wait:movs r0,#6;{n(pl.RTOS_SLEEP)}'
        f'ldr r0,[r4,#{pl.SNAP_APPLIED}];cmp r0,r5;beq nap_ret;'
        'subs r6,#1;bne nap_wait;'
        f'nap_nudge:{c("r0", pl.PICTURE_CONTROL_KEY)}{n(pl.PROP_GET)}mov r6,r0;'
        f'cmp r11,#0;beq nap_set;ldr r0,[r11,#{PC}];cmp r10,#0;beq nap_restore;'
        f'cmp r0,#0;bne nap_set;cmp r6,#255;bhi nap_set;adds r0,r6,#1;str r0,[r11,#{PC}];b nap_set;'
        f'nap_restore:cmp r0,#0;beq nap_set;subs r6,r0,#1;movs r0,#0;str r0,[r11,#{PC}];'
        'nap_set:'
        f'movs r1,#1;cmp r6,#1;it eq;moveq r1,#2;{c("r0", pl.PICTURE_CONTROL_KEY)}{n(pl.PROP_SET)}'
        f'movs r0,#20;{n(pl.RTOS_SLEEP)}'
        'cmp r10,#0;it ne;movne r6,#1;'
        f'{c("r0", pl.PICTURE_CONTROL_KEY)}mov r1,r6;{n(pl.PROP_SET)}'
        'nap_ret:movs r0,#1;pop {r3-r11,pc};'
        'nap_fail:movs r0,#0;pop {r3-r11,pc};'

        # np3_slot_name(r0=slot) -> ascii_ptr
        f'np3_slot_name:cmp r0,#0;bne nsn_chk;{c("r0", off_str)}bx lr;'
        f'nsn_chk:cmp r0,#{pl.LUT_SLOTS};bhi nsn_empty;'
        f'{c("r1", np3_cache)}ldr r2,[r1,#0];tst r2,#1;beq nsn_empty;'
        f'subs r0,r0,#1;movw r2,#{pl.CACHE_ENTRY_BYTES};mul r0,r0,r2;adds r0,#4;add r1,r1,r0;'
        'ldr r2,[r1,#0];tst r2,#1;beq nsn_empty;'
        'adds r0,r1,#4;bx lr;'
        f'nsn_empty:{c("r0", empty_str)}bx lr;'

        # np3_next_slot(r0=cur_slot, r1=delta) -> next populated slot in 0..16
        'np3_next_slot:push {r4-r7,lr};mov r4,r0;mov r5,r1;'
        f'{c("r6", np3_cache)}ldr r0,[r6,#0];tst r0,#1;bne nns_go;'
        'movs r0,#0;b nns_ret;'
        'nns_go:movs r7,#17;'
        'nns_step:adds r4,r4,r5;'
        'cmp r4,#0;bge nns_hi;movs r4,#16;b nns_chk;'
        'nns_hi:cmp r4,#16;ble nns_chk;movs r4,#0;'
        'nns_chk:cmp r4,#0;beq nns_found;'
        f'subs r0,r4,#1;movw r1,#{pl.CACHE_ENTRY_BYTES};mul r0,r0,r1;adds r0,#4;ldr r0,[r6,r0];'
        'tst r0,#1;bne nns_found;'
        'subs r7,#1;bne nns_step;movs r4,#0;'
        'nns_found:mov r0,r4;'
        'nns_ret:pop {r4-r7,pc};'
    )


def _np3_boot_asm(ensure, np3_get, np3_core_addr, plut_get=0):
    """on_load: restore Cloud Color, scan Z30\\NP3\\, and load saved B01..B16 into np3_mipu_buf.

    A card written by an older build can hold both a Photo LUT and a preset: the LUT wins and
    the preset is set OFF in RAM only (no card write at load; the next save writes it)."""
    from . import photo_lut as pl

    return (
        'push {r4-r6,lr};'
        f'movs r0,#0;{n(np3_core_addr + 0)}'
        f'{n(ensure)}cmp r0,#0;beq nb_done;'
        f'{n(np3_get)}cmp r0,#0;beq nb_done;mov r4,r0;'
        f'ldr r1,[r4];cmp r1,#0;beq nb_done;cmp r1,#{pl.LUT_SLOTS};bhi nb_done;'
        + ('' if not plut_get else (
            f'{n(plut_get)}cmp r0,#0;beq nb_apply;ldr r1,[r0,#{pl.ST_SLOT}];cmp r1,#0;beq nb_apply;'
            'movs r1,#0;str r1,[r4];dmb ish;b nb_done;nb_apply:ldr r1,[r4];'
        )) +
        f'mov r0,r4;movs r2,#1;{n(np3_core_addr + 4)}'
        'cmp r0,#1;beq nb_done;movs r0,#0;str r0,[r4];'
        'nb_done:movs r0,#1;pop {r4-r6,pc};'
    )


def _np3_std_guard_tick_asm(np3_mipu_buf, stock_snap, check_menu_block=False, np3_get=0, recover=0, flash_boot=0):
    """IMU-task guard: while Cloud Color (np3_mipu_buf) is active and live view is idle,
    ensure Picture Control (0x0526) is Standard (1) so Carbon/Monochrome/Creative bases
    never corrupt the calibrated 1 KiB Direct-ISP hardware overlay.
    """
    from . import photo_lut as pl

    mb_guard = (
        f'{c("r0", pl.MENU_BLOCK_CELL)}ldr r0,[r0];cmp r0,#0;beq nsg_done;'
        if check_menu_block else ''
    )
    return (
        'push {r4-r6,lr};'
        + mb_guard +
        f'{c("r0", pl.MS_CLOCK)}ldr r0,[r0];{c("r1", pl.BOOT_NUDGE_AFTER_MS)}cmp r0,r1;blo nsg_done;'
        f'{c("r0", pl.VG_UI_PHASE)}ldrb r0,[r0];cmp r0,#1;beq nsg_ph;cmp r0,#2;bne nsg_done;'
        f'nsg_ph:{c("r0", pl.VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne nsg_done;'
        f'{c("r0", pl.AF_WORKING)}ldr r0,[r0];cmp r0,#0;bne nsg_done;'
        + (f'{n(np3_get)}cmp r0,#0;beq nsg_done;ldr r1,[r0,#28];cmp r1,#0;bne nsg_ready;'
           f'movs r1,#1;str r1,[r0,#28];{n(flash_boot)}nsg_ready:' if flash_boot else '') +
        (n(recover) if recover else '') +
        (f'{n(np3_get)}cmp r0,#0;beq nsg_done;mov r6,r0;ldr r1,[r6];cmp r1,#0;bne nsg_active;'
         f'ldr r1,[r6,#{PC}];cmp r1,#0;beq nsg_done;subs r1,#1;movs r0,#0;str r0,[r6,#{PC}];'
         f'{c("r0", pl.PICTURE_CONTROL_KEY)}{n(pl.PROP_SET)}b nsg_bump;nsg_active:' if np3_get else '') +
        f'{c("r4", np3_mipu_buf)}ldr r0,[r4,#0];{c("r1", MIPU_MAGIC)}cmp r0,r1;bne nsg_done;'
        f'ldr r0,[r4,#4];tst r0,#{MIPU_FLAG_DIRECT_ISP};beq nsg_done;'
        f'{c("r0", pl.PICTURE_CONTROL_KEY)}{n(pl.PROP_GET)}'
        + (f'ldr r1,[r6,#{PC}];cmp r1,#0;bne nsg_check;cmp r0,#255;bhi nsg_done;adds r1,r0,#1;str r1,[r6,#{PC}];' if np3_get else '') +
        'nsg_check:cmp r0,#1;beq nsg_done;'
        f'{c("r0", pl.PICTURE_CONTROL_KEY)}movs r1,#1;{n(pl.PROP_SET)}'
        f'nsg_bump:{c("r5", stock_snap)}ldr r0,[r5,#{pl.SNAP_GEN}];adds r0,#1;str r0,[r5,#{pl.SNAP_GEN}];'
        f'{c("r1", stock_snap + pl.STOCK_SNAP_BYTES)}str r0,[r1,#{pl.SNAP_GEN}];dmb sy;'
        'nsg_done:pop {r4-r6,pc};'
    )


def install(plan, np3_cache, np3_hdr_buf, np3_mipu_buf, off_str, empty_str, stock_snap,
            ram_offset, ensure, is_card, plut_get=0, mipu_buf=0):
    """Install standalone Cloud Color core, Standard-base guard, and card boot restore."""
    from .photo_lut import ramify

    np3_ctrl = plan.features.get('cloud_np3_control')
    if not np3_ctrl:
        return 0
    np3_core_addr = plan.alloc(bytes(NP3_CORE_BYTES))
    np3_core_src = _np3_core_asm(np3_cache, np3_hdr_buf, np3_mipu_buf, off_str, empty_str, stock_snap,
                                 plut_get=plut_get, mipu_buf=mipu_buf)
    if ram_offset is not None:
        np3_core_src = ramify(np3_core_src, ram_offset)
    plan.put(np3_core_addr, assemble(np3_core_src, np3_core_addr, NP3_CORE_BYTES))
    plan.put(int(np3_ctrl['core_cell'], 16), struct.pack('<I', np3_core_addr))

    np3_get_fn = int(np3_ctrl['functions']['np3_get'], 16) & ~1
    from . import color_mode, photo_lut_ui
    lut = plan.features['photo_lut_control']['functions']
    recovery = plan.alloc(bytes(256))
    recovery_src = color_mode.recover(plut_get, np3_get_fn, int(lut['plut_select'], 16) & ~1,
                                      int(np3_ctrl['functions']['np3_select'], 16) & ~1, photo_lut_ui.FAILED_SLOT)
    plan.put(recovery, assemble(recovery_src, recovery, 256))
    np3_boot = plan.alloc(bytes(NP3_BOOT_BYTES))
    plan.put(np3_boot, assemble(_np3_boot_asm(ensure, np3_get_fn, np3_core_addr, plut_get=plut_get),
                                np3_boot, NP3_BOOT_BYTES))
    if is_card:
        plan.on_load(np3_boot)
    guard_addr = plan.alloc(bytes(NP3_STD_GUARD_BYTES))
    guard_src = _np3_std_guard_tick_asm(np3_mipu_buf, stock_snap, check_menu_block=ram_offset is not None, np3_get=np3_get_fn,
                                        recover=recovery, flash_boot=0 if is_card else np3_boot)
    if ram_offset is not None:
        guard_src = ramify(guard_src, ram_offset)
    plan.put(guard_addr, assemble(guard_src, guard_addr, NP3_STD_GUARD_BYTES))
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [guard_addr]

    plan.features['cloud_np3'] = dict(
        core=hex(np3_core_addr | 1),
        guard=hex(guard_addr | 1), recovery=hex(recovery | 1),
        mipu_buf=hex(np3_mipu_buf),
        cache_addr=hex(np3_cache),
    )
    return np3_core_addr
