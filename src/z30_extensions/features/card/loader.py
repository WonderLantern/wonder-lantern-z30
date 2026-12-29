# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Resident loader v2.5 for Z30/WL.PATCH (see card.py for the file and its checks).

Runs from the stock IMU task: the accelerometer call at 0x1021C360 jumps to a
stub that makes the stock call, gives the loader one tick, then takes the stock
branch with the stock result (same contract as imu_hook). The loader waits
START ticks (0.5 s) after the task starts, checks for the safe-mode skip file
(A:\\Z30\\WL.SKIP), then tries to open WL.PATCH (with FAT32 8.3 fallbacks)
every EVERY ticks and gives up at LIMIT ticks, so a camera without the file
stays stock. A read failure before RETRY_UNTIL is retried like a missing file.

Extensibility (v2.4, INIT_ABI 2 — backward-compatible with ABI 1):
- INFO service table exports load_file(path, diag_out), apply_edits, crc32,
  cjk_font_table, version_code, resident_id, and the resident symbol table
  (FNV-1a 32-bit hash -> address, size) so loaded patches/modules can
  dynamically load secondary .PAT files and discover resident ROM assets.
- Universal patches: header.resident_id == 0 is accepted on any v2.4+ resident.
- Transient metadata (RELOCS, EDITS, INIT) is read into a temporary pool buffer
  and freed immediately after loading; only the 64 KiB-aligned TAIL stays in RAM.
- v2.5: the body is read by the native READ, which fills the pool block by DMA; the
  block is cleaned+invalidated before and after the read so the CRC pass does not see
  cache lines left from the previous body in the same block (v2.4 reported S=07 for
  good .PAT files loaded after another one).
- Failure diagnostics: validate/call_init return the failing address/offset,
  which write_log records as F=<hex> in Z30/WL.LOG.

CELL (+0x0C of the unused page-0 menu record) holds the state:
  bits 0-11 tick count while trying; bit 15 done;
  bits 8-11 result code once done; bits 16-31 the tail base on success.
"""
import struct

from types import SimpleNamespace

from ...assembly import assemble, constant, invoke, jump
from ...platform import profile as camera_profile

PATH = b'A:\\Z30\\WL.PATCH\0'
PATH_SFN = b'A:\\Z30\\WL~1.PAT\0'   # FAT32 8.3 short alias generated for WL.PATCH
PATH_PAT = b'A:\\Z30\\WL.PAT\0'     # Pure 8.3 fallback filename on FAT32
SKIP_PATH = b'A:\\Z30\\WL.SKIP\0'   # Safe-mode sentinel: presence skips loading and boots stock
LOG_PATH = b'A:\\Z30\\WL.LOG\0'
MAGIC = 0x50434C57          # 'WLCP'
FORMAT = 2
VERSION = '2.5'             # resident loader version (major = FORMAT, minor = loader revision)
VERSION_CODE = 0x0205       # logged as V=0205 in Z30/WL.LOG
SECTIONS = (1, 2, 3, 4)     # TAIL, RELOCS, EDITS, INIT
INIT_ABI = 2
INFO_FIELDS = (
    'abi', 'size', 'sync', 'cell', 'pool_alloc', 'pool_free',
    'version_code', 'resident_id', 'cjk_font_table', 'crc32',
    'apply_edits', 'load_file', 'symbols', 'debug_cell',
)
MAX_BODY = 0x00800000       # 8 MiB
START, EVERY, LIMIT = 10, 10, 600   # ticks of ~50 ms: first try after ~0.5 s, give up after ~30 s
RETRY_UNTIL = 60                    # read failures before this tick retry instead of giving up
DONE = 0x8000


def addresses(profile):
    """The stock addresses the loader builds against, from a CameraProfile (platform/profile.py)."""
    n, d, imu = profile.natives, profile.data, profile.anchor('imu_tick')
    return SimpleNamespace(
        CELL=d['loader_cell'], UI_SERVICE_PHASE=d['ui_service_phase'],
        CODE_LO=profile.code[0], CODE_HI=profile.code[1], ALIAS=profile.alias,
        RAM_LO=profile.ram[0], RAM_HI=profile.ram[1],
        MEMSET=n['memset'], MEMCPY=n['memcpy'], SET_PATH=n['set_path'], OPEN=n['open'], READ=n['read'],
        CLOSE=n['close'], FD_CLOSE=n['fd_close'], FD_WRITE=n['fd_write'],
        POOL_ALLOC=n['pool_alloc'], POOL_FREE=n['pool_free'], CACHE_CI=n['cache_clean_invalidate'],
        SMP_REGISTRY=d['smp_registry'], CPU_COUNT=d['cpu_count'], IPI_SLOT=d['ipi_slot'],
        IPI_HANDLER=d['ipi_handler'], IPI_LOCK=n['ipi_lock'], IPI_UNLOCK=n['ipi_unlock'],
        IPI_CALL=n['ipi_call'], IPI_WAIT_DONE=n['ipi_wait_done'],
        ACCEL_READ=n['accel_read'], IMU_SITE=imu.address, IMU_STOCK=imu.stock,
        IMU_SUCCESS=d['imu_success'], FAILURE=d['imu_failure'],
        SUCCESS=d['fs_success'], CREATE=d['fs_create'],
    )


# Z30 C 1.20 values under their old names, for host tools, research builds and tests that
# are Z30-only. Builds read plan.profile through addresses() instead.
_Z30 = addresses(camera_profile.get())
CELL, UI_SERVICE_PHASE = _Z30.CELL, _Z30.UI_SERVICE_PHASE
CODE_LO, CODE_HI, ALIAS, RAM_LO, RAM_HI = _Z30.CODE_LO, _Z30.CODE_HI, _Z30.ALIAS, _Z30.RAM_LO, _Z30.RAM_HI
MEMSET, MEMCPY = _Z30.MEMSET, _Z30.MEMCPY
SET_PATH, OPEN, READ, CLOSE = _Z30.SET_PATH, _Z30.OPEN, _Z30.READ, _Z30.CLOSE
FD_CLOSE, FD_WRITE = _Z30.FD_CLOSE, _Z30.FD_WRITE
POOL_ALLOC, POOL_FREE, CACHE_CI = _Z30.POOL_ALLOC, _Z30.POOL_FREE, _Z30.CACHE_CI
SMP_REGISTRY, CPU_COUNT, IPI_SLOT, IPI_HANDLER = _Z30.SMP_REGISTRY, _Z30.CPU_COUNT, _Z30.IPI_SLOT, _Z30.IPI_HANDLER
IPI_LOCK, IPI_UNLOCK, IPI_CALL, IPI_WAIT_DONE = _Z30.IPI_LOCK, _Z30.IPI_UNLOCK, _Z30.IPI_CALL, _Z30.IPI_WAIT_DONE
IMU_SITE, IMU_STOCK, IMU_SUCCESS, FAILURE = _Z30.IMU_SITE, _Z30.IMU_STOCK, _Z30.IMU_SUCCESS, _Z30.FAILURE
ACCEL_READ, SUCCESS, CREATE = _Z30.ACCEL_READ, _Z30.SUCCESS, _Z30.CREATE

RESULTS = {
    1: 'loaded', 2: 'no file', 3: 'read failed', 4: 'bad file', 5: 'other resident firmware',
    6: 'no memory', 7: 'CRC mismatch', 8: 'bad structure', 9: 'memory differs from the patch',
    10: 'close failed', 11: 'cache sync failed (nothing written)',
    12: 'cache sync failed after writing (reboot)', 13: 'needs a newer resident loader',
    14: 'a load-time function reported failure', 15: 'skipped (safe mode)',
}
SIZES = dict(
    stub=72, load=384, load_file=960, read_all=96, crc32=64, check_relocs=64, target=96,
    validate=224, apply_relocs=192, peer_park=64, apply_edits=512, write_log=384, sync=160,
    sections=256, check_init=64, call_init=112,
)


def _n(address):
    return invoke(address)


def fnv1a_32(name):
    """32-bit FNV-1a hash for resident symbol table lookups."""
    h = 0x811C9DC5
    for b in name.encode('ascii'):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def pack_symbol_table(entries):
    """Pack [(name, address, size), ...] into {u32 count, (u32 hash, u32 addr, u32 size)*}."""
    rows = [(fnv1a_32(name), addr, size) for name, addr, size in entries]
    if len({h for h, _, _ in rows}) != len(rows):
        raise ValueError('Resident symbol hash collision')
    return struct.pack('<I', len(rows)) + b''.join(struct.pack('<3I', *row) for row in rows)


def _crc_table():
    """The 256 words of the reflected CRC-32 table (poly 0xEDB88320), as the tail stores them."""
    table = []
    for index in range(256):
        value = index
        for _ in range(8):
            value = (value >> 1) ^ 0xEDB88320 if value & 1 else value >> 1
        table.append(value)
    return struct.pack('<256I', *table)


def sources(f, resident_id, strings, info, table, a=_Z30):
    c, call = constant, lambda name: invoke(f[name])
    code = {}
    code['stub'] = f'''
        push {{r4,r5}}; ldr.w r12,={a.ACCEL_READ | 1}; blx r12; mov r4,r0;
        cmp r4,#1; bne stock;
        movw r3,#{a.CELL & 0xFFFF}; movt r3,#{a.CELL >> 16}; ldr r3,[r3]; tst r3,#{DONE}; bne stock;
        ldr.w r12,={f['load'] | 1}; blx r12;
        stock: mov r0,r4; pop {{r4,r5}}; cmp r0,#1; bne failed;
        ldr.w pc,={a.IMU_SUCCESS | 1};
        failed: ldr.w pc,={a.FAILURE | 1};
    '''
    # r0 obj, r1 buffer, r2 length -> 1 when exactly length bytes arrived.
    code['read_all'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r0; mov r5,r1; mov r6,r2;
        more: cmp r6,#0; beq good; movs r0,#0; str r0,[sp];
        mov r0,r4; mov r1,r5; mov r2,r6; mov r3,sp; {_n(a.READ)}
        {c('r1', a.SUCCESS)} cmp r0,r1; bne bad; ldr r0,[sp]; cmp r0,#0; beq bad;
        cmp r0,r6; bhi bad; add r5,r5,r0; sub r6,r6,r0; b more;
        good: movs r0,#1; b done;
        bad: movs r0,#0; done: add sp,#8; pop {{r4-r8,pc}};
    '''
    # r0 data, r1 length -> CRC-32 (reflected, poly 0xEDB88320), one table lookup per byte.
    code['crc32'] = f'''
        push {{r4-r6,lr}}; mvn r2,#0; {c('r4', table)}
        byte: cmp r1,#0; beq done; ldrb r3,[r0],#1; eors r3,r3,r2; uxtb r3,r3;
        lsrs r2,r2,#8; ldr r3,[r4,r3,lsl #2]; eors r2,r2,r3; subs r1,#1; b byte;
        done: mvn r0,r2; pop {{r4-r6,pc}};
    '''
    # r0 relocs, r1 count, r2 limit -> 1 when every offset+4 <= limit, even, kind 0/1.
    code['check_relocs'] = '''
        push {r4,lr};
        loop: cmp r1,#0; beq good; ldr r3,[r0],#4; lsrs r4,r3,#28; cmp r4,#1; bhi bad;
        bic r3,r3,#0xF0000000; tst r3,#1; bne bad; adds r3,#4; cmp r3,r2; bhi bad;
        subs r1,#1; b loop;
        good: movs r0,#1; pop {r4,pc};
        bad: movs r0,#0; pop {r4,pc};
    '''
    # r0 address, r1 size -> writable alias / RAM address, or 0.
    code['target'] = f'''
        adds r2,r0,r1; bcs bad;
        {c('r3', a.CODE_LO)} cmp r0,r3; blo ram; {c('r3', a.CODE_HI)} cmp r2,r3; bhi ram;
        {c('r3', a.ALIAS)} add r0,r0,r3; bx lr;
        ram: {c('r3', a.RAM_LO)} cmp r0,r3; blo bad; {c('r3', a.RAM_HI)} cmp r2,r3; bhi bad; bx lr;
        bad: movs r0,#0; bx lr;
    '''
    # r0 body, r1 body end, r2 out[8]: tail size, relocs, reloc count, edits, edit count,
    # edits end, init, init count -> 0, 8 (structure) or 13 (unknown required section).
    code['sections'] = '''
        push {r4-r10,lr}; mov r4,r0; mov r5,r1; mov r6,r2;
        movs r0,#0; movs r1,#8; mov r2,r6;
        clear: str r0,[r2],#4; subs r1,#1; bne clear;
        add r0,r4,#8; cmp r0,r5; bhi bad; ldrh r0,[r4]; cmp r0,#1; bne bad;
        ldr r1,[r4,#4]; tst r1,#3; bne bad; add r0,r4,#8; adds r0,r0,r1; bcs bad; cmp r0,r5; bhi bad;
        str r1,[r6]; mov r4,r0;
        loop: cmp r4,r5; beq good; add r0,r4,#8; cmp r0,r5; bhi bad;
        ldrh r7,[r4]; ldrh r8,[r4,#2]; ldr r9,[r4,#4]; tst r9,#3; bne bad;
        add r0,r4,#8; adds r10,r0,r9; bcs bad; cmp r10,r5; bhi bad;
        cmp r7,#2; bne not_relocs; str r0,[r6,#4]; lsrs r2,r9,#2; str r2,[r6,#8]; b next;
        not_relocs: cmp r7,#3; bne not_edits; cmp r9,#4; blo bad;
        ldr r2,[r0]; str r2,[r6,#16]; adds r2,r0,#4; str r2,[r6,#12]; str r10,[r6,#20]; b next;
        not_edits: cmp r7,#4; bne unknown; str r0,[r6,#24]; lsrs r2,r9,#2; str r2,[r6,#28]; b next;
        unknown: cmp r7,#1; beq bad; tst r8,#1; bne newer;
        next: mov r4,r10; b loop;
        good: movs r0,#0; pop {r4-r10,pc};
        bad: movs r0,#8; pop {r4-r10,pc};
        newer: movs r0,#13; pop {r4-r10,pc};
    '''
    # r0 offsets, r1 count, r2 tail size -> 1 when every offset is even and inside the tail.
    code['check_init'] = '''
        loop: cmp r1,#0; beq good; ldr r3,[r0],#4; tst r3,#1; bne bad; cmp r3,r2; bhs bad;
        subs r1,#1; b loop;
        good: movs r0,#1; bx lr;
        bad: movs r0,#0; bx lr;
    '''
    # r0 offsets, r1 count, r2 tail base, r3 tail size -> r0 = 0 or 14, r1 = first failing offset (or 0).
    code['call_init'] = f'''
        push {{r4-r10,lr}}; mov r4,r0; mov r5,r1; mov r6,r2; mov r7,r3; movs r8,#0; movs r9,#0;
        loop: cmp r5,#0; beq done; ldr r10,[r4],#4; add r3,r10,r6; orr r3,r3,#1;
        {c('r0', info)} mov r1,r6; mov r2,r7; blx r3; cmp r0,#1; beq next;
        cmp r8,#0; bne next; mov r8,#14; mov r9,r10;
        next: subs r5,#1; b loop;
        done: mov r0,r8; mov r1,r9; pop {{r4-r10,pc}};
    '''
    # r0 first record, r1 count, r2 edits end -> r0 = 0/8/9, r1 = failing edit target address (or 0).
    code['validate'] = f'''
        push {{r4-r10,lr}}; mov r4,r0; mov r5,r1; mov r6,r2; movs r7,#0;
        loop: cmp r5,#0; beq good;
        add r0,r4,#8; cmp r0,r6; bhi bad; ldr r7,[r4]; ldrh r8,[r4,#4]; ldrh r9,[r4,#6];
        cmp r8,#0; beq bad;
        lsl r0,r8,#1; adds r0,#3; bic r0,r0,#3; adds r0,#8; add r10,r4,r0;
        add r0,r10,r9,lsl #2; cmp r0,r6; bhi bad; cmp r0,r4; bls bad;
        mov r0,r10; mov r1,r9; mov r2,r8; {call('check_relocs')} cmp r0,#1; bne bad;
        mov r0,r7; mov r1,r8; {call('target')} cmp r0,#0; beq bad;
        add r1,r4,#8; mov r2,r8;
        compare: ldrb r3,[r0],#1; ldrb r12,[r1],#1; cmp r3,r12; bne differs; subs r2,#1; bne compare;
        add r4,r10,r9,lsl #2; subs r5,#1; b loop;
        good: movs r0,#0; movs r1,#0; pop {{r4-r10,pc}};
        bad: movs r0,#8; mov r1,r7; pop {{r4-r10,pc}};
        differs: movs r0,#9; mov r1,r7; pop {{r4-r10,pc}};
    '''
    # r0 data, r1 relocs, r2 count, r3 delta (multiple of 64 KiB). ABS32 and Thumb MOVT.
    code['apply_relocs'] = '''
        push {r4-r9,lr}; mov r4,r0; mov r5,r1; mov r6,r2; mov r7,r3;
        loop: cmp r6,#0; beq done; ldr r0,[r5],#4; lsrs r1,r0,#28; bic r0,r0,#0xF0000000; add r8,r4,r0;
        cmp r1,#0; bne movt;
        ldrh r0,[r8]; ldrh r1,[r8,#2]; orr r0,r0,r1,lsl #16; add r0,r0,r7;
        strh r0,[r8]; lsrs r0,r0,#16; strh r0,[r8,#2]; b next;
        movt: ldrh r0,[r8]; ldrh r1,[r8,#2];
        uxtb r2,r1; ubfx r3,r1,#12,#3; bfi r2,r3,#8,#3; ubfx r3,r0,#10,#1; bfi r2,r3,#11,#1;
        ubfx r3,r0,#0,#4; bfi r2,r3,#12,#4;
        add r2,r2,r7,lsr #16; uxth r2,r2;
        ubfx r3,r2,#12,#4; bfi r0,r3,#0,#4; ubfx r3,r2,#11,#1; bfi r0,r3,#10,#1;
        ubfx r3,r2,#8,#3; bfi r1,r3,#12,#3; bfi r1,r2,#0,#8;
        strh r0,[r8]; strh r1,[r8,#2];
        next: subs r6,#1; b loop;
        done: dsb sy; pop {r4-r9,pc};
    '''
    # r0 address, r1 length -> 1 when synced.
    code['sync'] = f'''
        cmp r0,#0; beq bad; cmp r1,#0; beq bad;
        {c('r2', MAX_BODY)} cmp r1,r2; bhi bad;
        adds r2,r0,r1; bcs bad;
        bic r0,r0,#31;
        clean: mcr p15,#0,r0,c7,c10,#1; adds r0,#32; cmp r0,r2; blo clean;
        dsb sy; movs r0,#0;
        mcr p15,#0,r0,c7,c1,#0;
        mcr p15,#0,r0,c7,c1,#6;
        dsb sy; isb sy; movs r0,#1; bx lr;
        bad: movs r0,#0; bx lr;
    '''
    # r0 -> {entered, release}. Runs on the peer core via stock IPI (SVC mode, IRQs disabled).
    code['peer_park'] = '''
        movs r1,#1; str r1,[r0]; dsb sy;
        wait: ldr r1,[r0,#4]; cmp r1,#0; beq wait;
        dmb sy; movs r1,#0;
        mcr p15,#0,r1,c7,c5,#0;
        mcr p15,#0,r1,c7,c5,#6;
        dsb sy; isb sy; bx lr;
    '''
    # r0 first record, r1 count, r2 delta -> 0, or 11 when SMP preflight fails (nothing written).
    code['apply_edits'] = f'''
        push {{r4-r11,lr}}; sub sp,#20;
        str r0,[sp,#8]; str r1,[sp,#12];
        mov r4,r0; mov r5,r1; mov r6,r2;
        reloc_loop: cmp r5,#0; beq preflight;
        ldr r7,[r4]; ldrh r8,[r4,#4]; ldrh r9,[r4,#6];
        lsl r0,r8,#1; adds r0,#3; bic r0,r0,#3; adds r0,#8; add r10,r4,r0;
        add r0,r4,#8; add r0,r0,r8; mov r1,r10; mov r2,r9; mov r3,r6; {call('apply_relocs')}
        add r4,r10,r9,lsl #2; subs r5,#1; b reloc_loop;
        preflight: ldr r5,[sp,#12]; cmp r5,#0; beq ok;
        {c('r0', a.SMP_REGISTRY)} ldr r1,[r0]; cmp r1,#1; bne preflight_fail;
        ldr r1,[r0,#4]; cmp r1,#1; bne preflight_fail;
        ldr r1,[r0,#20]; cmp r1,#3; bne preflight_fail;
        {c('r0', a.CPU_COUNT)} ldr r1,[r0]; cmp r1,#2; bne preflight_fail;
        {c('r0', a.IPI_SLOT)} ldr r1,[r0]; {c('r2', a.IPI_HANDLER)} cmp r1,r2; bne preflight_fail;
        movs r0,#0; str r0,[sp]; str r0,[sp,#4]; dsb sy;
        {invoke(a.IPI_LOCK, thumb=False)}
        {c('r0', f['peer_park'] | 1)} mov r1,sp; movs r2,#0; movs r3,#0;
        {invoke(a.IPI_CALL, thumb=False)}
        wait_peer: ldr r0,[sp]; cmp r0,#0; beq wait_peer;
        dmb sy;
        ldr r4,[sp,#8]; ldr r5,[sp,#12];
        write_loop: cmp r5,#0; beq finish_sync;
        ldr r7,[r4]; ldrh r8,[r4,#4]; ldrh r9,[r4,#6];
        lsl r0,r8,#1; adds r0,#3; bic r0,r0,#3; adds r0,#8; add r10,r4,r0;
        mov r0,r7; mov r1,r8; {call('target')} mov r11,r0;
        add r1,r4,#8; add r1,r1,r8; mov r2,r8;
        orr r3,r0,r1; orr r3,r3,r2; tst r3,#1; bne bytes;
        halves: ldrh r3,[r1],#2; strh r3,[r0],#2; subs r2,#2; bne halves; b copied;
        bytes: ldrb r3,[r1],#1; strb r3,[r0],#1; subs r2,#1; bne bytes;
        copied:
        {c('r3', a.CODE_HI)} cmp r7,r3; bhs next_edit;
        bic r0,r11,#31; add r1,r11,r8;
        clean: mcr p15,#0,r0,c7,c10,#1; adds r0,#32; cmp r0,r1; blo clean;
        next_edit: add r4,r10,r9,lsl #2; subs r5,#1; b write_loop;
        finish_sync: dsb sy;
        movs r0,#0;
        mcr p15,#0,r0,c7,c5,#0;
        mcr p15,#0,r0,c7,c5,#6;
        dsb sy; isb sy;
        movs r0,#1; str r0,[sp,#4]; dsb sy;
        {invoke(a.IPI_WAIT_DONE, thumb=False)}
        {invoke(a.IPI_UNLOCK, thumb=False)}
        ok: movs r0,#0; add sp,#20; pop {{r4-r11,pc}};
        preflight_fail: movs r0,#11; add sp,#20; pop {{r4-r11,pc}};
    '''
    # r0 result, r1 diag_out[4] (base, tail_size, edit_count, detail): one line in Z30/WL.LOG.
    code['write_log'] = f'''
        push {{r4-r9,lr}}; sub sp,#160; mov r4,r0; mov r9,r1;
        add r8,sp,#56; {c('r0', strings['log_text'])}
        copy: ldrb r1,[r0],#1; cbz r1,copied; strb r1,[r8],#1; b copy;
        copied: mov r0,r4; movs r2,#4; bl hex; movs r0,#66; bl label;
        ldr r0,[r9,#0]; movs r2,#28; bl hex; movs r0,#84; bl label;
        ldr r0,[r9,#4]; movs r2,#28; bl hex; movs r0,#69; bl label;
        ldr r0,[r9,#8]; movs r2,#28; bl hex; movs r0,#75; bl label;
        {c('r0', a.CELL)} ldr r0,[r0]; ubfx r0,r0,#0,#12; movs r2,#12; bl hex; movs r0,#86; bl label;
        movw r0,#{VERSION_CODE}; movs r2,#12; bl hex; movs r0,#82; bl label;
        {c('r0', resident_id)} movs r2,#28; bl hex; movs r0,#70; bl label;
        ldr r0,[r9,#12]; movs r2,#28; bl hex;
        movs r1,#13; strb r1,[r8],#1; movs r1,#10; strb r1,[r8],#1;
        mov r0,sp; movs r1,#48; {_n(a.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', strings['log'])} {_n(a.SET_PATH)}
        mov r0,sp; {c('r1', a.CREATE)} movs r2,#0; {_n(a.OPEN)} {c('r1', a.SUCCESS)} cmp r0,r1; bne closefd;
        movs r0,#0; str r0,[sp,#48]; ldr r0,[sp,#8]; add r1,sp,#56; sub r2,r8,r1; add r3,sp,#48; {_n(a.FD_WRITE)}
        mov r0,sp; {_n(a.CLOSE)} b done;
        closefd: ldr r0,[sp,#8]; cmp r0,#0; blt done; {_n(a.FD_CLOSE)}
        done: add sp,#160; pop {{r4-r9,pc}};
        label: movs r1,#32; strb r1,[r8],#1; strb r0,[r8],#1; movs r1,#61; strb r1,[r8],#1; bx lr;
        hex: lsr.w r1,r0,r2; and r1,r1,#15; cmp r1,#10; blo digit; adds r1,#7; digit: adds r1,#48;
        strb r1,[r8],#1; subs r2,#4; bpl hex; bx lr;
    '''
    # Exported in INFO: load_file(r0=path_ptr, r1=diag_out[4] or NULL) -> r0 = result code (1=ok, 2=no file, ...).
    # Reads body into a temporary buffer, validates everything, copies only TAIL into a permanent
    # 64 KiB-aligned allocation, relocates/syncs/edits/calls init, then frees the temporary buffer.
    # Frame: file obj 0..47, header 48..71, count 72, temp_alloc 76, tail_alloc 80, tail_base 84,
    # scratch 88, sections[8] 92..123, diag_out 124, detail 128.
    code['load_file'] = f'''
        push {{r4-r11,lr}}; sub sp,#136;
        str r1,[sp,#124]; movs r2,#0; str r2,[sp,#76]; str r2,[sp,#80]; str r2,[sp,#84]; str r2,[sp,#128];
        cmp r1,#0; beq skip_clr;
        str r2,[r1,#0]; str r2,[r1,#4]; str r2,[r1,#8]; str r2,[r1,#12];
        skip_clr:
        mov r4,r0;
        mov r0,sp; movs r1,#48; {_n(a.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; mov r1,r4; {_n(a.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {_n(a.OPEN)} {c('r1', a.SUCCESS)} cmp r0,r1; beq opened;
        ldr r0,[sp,#8]; cmp r0,#0; blt not_found; {_n(a.FD_CLOSE)}
        not_found: movs r10,#2; b ret_out;
        opened:
        mov r10,#3; mov r0,sp; add r1,sp,#48; movs r2,#24; {call('read_all')} cmp r0,#1; bne close_fail;
        mov r10,#4; ldr r0,[sp,#48]; {c('r1', MAGIC)} cmp r0,r1; bne close_fail;
        ldr r0,[sp,#52]; cmp r0,#{FORMAT}; bne close_fail;
        mov r10,#5; ldr r0,[sp,#56]; cbz r0,id_ok; {c('r1', resident_id)} cmp r0,r1; bne close_fail;
        id_ok:
        mov r10,#4; ldr r5,[sp,#64]; cmp r5,#8; blo close_fail; {c('r1', MAX_BODY)} cmp r5,r1; bhi close_fail;
        tst r5,#3; bne close_fail; ldr r0,[sp,#60]; lsls r1,r0,#16; bne close_fail;
        mov r10,#6; mov r0,r5; movs r1,#0; {_n(a.POOL_ALLOC)} cmp r0,#0; beq close_fail;
        str r0,[sp,#76]; mov r4,r0;
        mov r0,r4; mov r1,r5; {_n(a.CACHE_CI)}
        mov r10,#3; mov r0,sp; mov r1,r4; mov r2,r5; {call('read_all')} mov r6,r0;
        mov r0,r4; mov r1,r5; {_n(a.CACHE_CI)} cmp r6,#1; bne close_fail;
        movs r0,#0; str r0,[sp,#72]; mov r0,sp; add r1,sp,#88; movs r2,#1; add r3,sp,#72; {_n(a.READ)}
        {c('r1', a.SUCCESS)} cmp r0,r1; bne close_fail; mov r10,#4; ldr r0,[sp,#72]; cmp r0,#0; bne close_fail;
        mov r10,#10; mov r0,sp; {_n(a.CLOSE)} {c('r1', a.SUCCESS)} cmp r0,r1; bne fail;
        mov r10,#7; mov r0,r4; mov r1,r5; {call('crc32')} ldr r1,[sp,#68]; cmp r0,r1; bne fail;
        mov r0,r4; add r1,r4,r5; add r2,sp,#92; {call('sections')} mov r10,r0; cmp r0,#0; bne fail;
        mov r10,#8; ldr r6,[sp,#92]; ldr r7,[sp,#96]; ldr r8,[sp,#100];
        mov r0,r7; mov r1,r8; mov r2,r6; {call('check_relocs')} cmp r0,#1; bne fail;
        ldr r0,[sp,#116]; ldr r1,[sp,#120]; mov r2,r6; {call('check_init')} cmp r0,#1; bne fail;
        ldr r9,[sp,#104]; mov r0,r9; ldr r1,[sp,#108]; ldr r2,[sp,#112]; {call('validate')}
        mov r10,r0; str r1,[sp,#128]; cmp r0,#0; bne fail;
        mov r10,#6; {c('r0', 0x10000)} add r0,r0,r6; movs r1,#0; {_n(a.POOL_ALLOC)} cmp r0,#0; beq fail;
        str r0,[sp,#80]; {c('r1', 0xFFFF)} add r11,r0,r1; bfc r11,#0,#16; str r11,[sp,#84];
        cmp r6,#0; beq skip_copy;
        mov r0,r11; add r1,r4,#8; mov r2,r6;
        cp_tail: ldr r3,[r1],#4; str r3,[r0],#4; subs r2,#4; bne cp_tail;
        skip_copy:
        ldr r3,[sp,#60]; sub r3,r11,r3; mov r0,r11; mov r1,r7; mov r2,r8; {call('apply_relocs')}
        cmp r6,#0; beq skip_sync;
        mov r10,#11; mov r0,r11; mov r1,r6; {call('sync')} cmp r0,#1; bne fail;
        skip_sync:
        ldr r2,[sp,#60]; sub r2,r11,r2; mov r0,r9; ldr r1,[sp,#108]; {call('apply_edits')} mov r10,r0;
        cmp r10,#11; beq fail;
        ldr r0,[sp,#116]; ldr r1,[sp,#120]; mov r2,r11; mov r3,r6; {call('call_init')}
        cmp r0,#0; beq init_ok; mov r10,r0; str r1,[sp,#128]; b done_keep;
        init_ok: mov r10,#1;
        done_keep:
        ldr r0,[sp,#76]; cmp r0,#0; beq fill_diag; {_n(a.POOL_FREE)}
        fill_diag:
        ldr r1,[sp,#124]; cmp r1,#0; beq ret_out;
        str r11,[r1,#0]; str r6,[r1,#4]; ldr r0,[sp,#108]; str r0,[r1,#8]; ldr r0,[sp,#128]; str r0,[r1,#12];
        b ret_out;
        close_fail: mov r0,sp; {_n(a.CLOSE)}
        fail:
        ldr r0,[sp,#80]; cmp r0,#0; beq free_temp; {_n(a.POOL_FREE)}
        free_temp:
        ldr r0,[sp,#76]; cmp r0,#0; beq fail_diag; {_n(a.POOL_FREE)}
        fail_diag:
        ldr r1,[sp,#124]; cmp r1,#0; beq ret_out;
        ldr r0,[sp,#128]; str r0,[r1,#12];
        ret_out: mov r0,r10; add sp,#136; pop {{r4-r11,pc}};
    '''
    # Boot tick entry: waits for START + UI_SERVICE_PHASE, checks A:\Z30\WL.SKIP (safe mode),
    # then tries WL.PATCH / WL~1.PAT / WL.PAT via load_file.
    # Frame: file obj 0..47 (for skip check), diag[4] 48..63.
    code['load'] = f'''
        push {{r4-r7,lr}}; sub sp,#68;
        {c('r7', a.CELL)} ldr r0,[r7]; tst r0,#{DONE}; bne out;
        adds r0,#1; str r0,[r7]; ubfx r1,r0,#0,#12;
        cmp r1,#{START}; blo out; cmp r1,#{LIMIT}; bhs give_up;
        cmp r1,#{RETRY_UNTIL}; bhs cadence;
        {c('r2', a.UI_SERVICE_PHASE)} ldrb r2,[r2]; cmp r2,#1; beq cadence; cmp r2,#2; bne out;
        cadence: sub r1,r1,#{START}; movs r2,#{EVERY}; udiv r3,r1,r2; mls r3,r3,r2,r1; cmp r3,#0; bne out;
        movs r0,#0; str r0,[sp,#48]; str r0,[sp,#52]; str r0,[sp,#56]; str r0,[sp,#60];
        mov r0,sp; movs r1,#48; {_n(a.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', strings['skip'])} {_n(a.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {_n(a.OPEN)} {c('r1', a.SUCCESS)} cmp r0,r1; beq safe_skip;
        ldr r0,[sp,#8]; cmp r0,#0; blt try_patches; {_n(a.FD_CLOSE)}
        try_patches:
        movs r4,#0; {c('r5', strings['paths'])}
        next_path:
        ldr r0,[r5,r4,lsl #2]; add r1,sp,#48; {call('load_file')} mov r6,r0;
        cmp r6,#2; bne got_result;
        adds r4,#1; cmp r4,#3; blo next_path; b out;
        got_result:
        cmp r6,#3; bne finish_log;
        ldr r0,[r7]; ubfx r0,r0,#0,#12; cmp r0,#{RETRY_UNTIL}; blo out;
        finish_log:
        mov r0,r6; add r1,sp,#48; {call('write_log')}
        ldr r1,[sp,#48]; orr r0,r1,#{DONE}; orr r0,r0,r6,lsl #8; str r0,[r7]; b out;
        safe_skip:
        mov r0,sp; {_n(a.CLOSE)}
        movs r6,#15; b finish_log;
        give_up: mov r0,#{DONE | (2 << 8)}; str r0,[r7];
        out: add sp,#68; pop {{r4-r7,pc}};
    '''
    return code


def add(plan, resident_id, *, cjk_font_table=0, symbol_table=0, debug_cell=0):
    """Install the loader into a resident plan (stock source, normal/reclaimed tail)."""
    a = addresses(plan.profile)
    if plan.image.read(a.IMU_SITE, len(a.IMU_STOCK)) != a.IMU_STOCK:
        raise ValueError('Unexpected stock bytes at the IMU hook site')
    if plan.image.words(a.CELL, 1) != (0,):
        raise ValueError('Card loader cell is not zero in stock data')
    strings = dict(
        path=plan.alloc(PATH), path_sfn=plan.alloc(PATH_SFN), path_pat=plan.alloc(PATH_PAT),
        skip=plan.alloc(SKIP_PATH), log=plan.alloc(LOG_PATH), log_text=plan.alloc(b'WL.PATCH S=\0'),
    )
    strings['paths'] = plan.alloc(struct.pack('<3I', strings['path'], strings['path_sfn'], strings['path_pat']))
    table = plan.alloc(_crc_table())
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    info = plan.alloc(struct.pack(
        f'<{len(INFO_FIELDS)}I',
        INIT_ABI, 4 * len(INFO_FIELDS), f['sync'] | 1, a.CELL, a.POOL_ALLOC | 1, a.POOL_FREE | 1,
        VERSION_CODE, resident_id, cjk_font_table, f['crc32'] | 1,
        f['apply_edits'] | 1, f['load_file'] | 1, symbol_table, debug_cell,
    ))
    for name, source in sources(f, resident_id, strings, info, table, a).items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.edit(a.IMU_SITE, jump(a.IMU_SITE, f['stub'], 8), 'card-loader IMU trigger', expected=a.IMU_STOCK)
    plan.features['card_loader'] = dict(
        site=hex(a.IMU_SITE), cell=hex(a.CELL), path=PATH[:-1].decode(),
        fallback_paths=[PATH_SFN[:-1].decode(), PATH_PAT[:-1].decode()],
        skip_path=SKIP_PATH[:-1].decode(),
        log=LOG_PATH[:-1].decode(), resident_id=hex(resident_id),
        format=FORMAT, version=VERSION, version_code=hex(VERSION_CODE),
        init_abi=INIT_ABI, info=hex(info), info_fields=list(INFO_FIELDS),
        symbol_table=hex(symbol_table),
        functions={k: hex(v) for k, v in f.items()},
    )
    return f
