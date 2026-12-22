# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Resident USB/Wi-Fi PTP recovery & developer debug suite (ROM-safe).

Installed in the resident firmware (reclaimed ROM space) so USB file recovery
works even when WL.PATCH fails to load or WL.SKIP safe mode is active.

Always-on whitelisted SD file operations (compatible with tools/z30_ptp_xfer.py):
  0x9FF2 BeginWrite(target_id, total_size, expected_crc32)
  0x9FF3 WriteChunk(offset)
  0x9FF4 CommitWrite()
  0x9FF5 AbortWrite()
  0x9FF6 ReadFile(file_id, offset, max_len)

Developer operations (gated by presence of A:\\Z30\\WL.DEV on the SD card;
return 0x2002 GENERAL_ERROR when WL.DEV is absent):
  0x9FF1 ReadMem(address, length)       [NOR/DDR memcpy or aligned MMIO read]
  0x9FF8 Poke32(address, value)         [0xFFFFFFFF=read-only, 0xFFFFFFFE=ping]
  0x9FF9 LoadPatch()                    [hot-load A:\\Z30\\TEST.PAT via loader]

Extensibility:
  The lazily-allocated 104-byte RAM state block (pointer stored at
  DEBUG_STATE_CELL = 0xC1832D40, unused in card builds) reserves +0x60 for an
  optional `ptp_ext_handler(opcode) -> record*` callback so card patches can
  register additional 0x9Fxx opcodes without rehooking 0x102F8C74.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from . import loader as cl

DEBUG_STATE_CELL = 0xC1832D40  # +0x1C of unused page-0 record (unused in card builds)
DEV_PATH = b'A:\\Z30\\WL.DEV\0'
TEST_PAT_PATH = b'A:\\Z30\\TEST.PAT\0'

OP_READMEM = 0x9FF1
OP_BEGIN = 0x9FF2
OP_CHUNK = 0x9FF3
OP_COMMIT = 0x9FF4
OP_ABORT = 0x9FF5
OP_READ = 0x9FF6
OP_POKE = 0x9FF8
OP_LOADPAT = 0x9FF9

LOOKUP = 0x102F8C74
LOOKUP_PROLOGUE = bytes.fromhex('70b5002406460df028fd')
LOOKUP_CALL, LOOKUP_RESUME = 0x103066CE, 0x102F8C7E

DATA_BUFFER = 0x1045AD3C
DATA_CAPACITY = 0x1045AD50
DATA_HEADER = 0x1045AD84
DATA_OUT_GETTER = 0x10306D2F
SEND_DATA = 0x1045AF5A
RESPOND = 0x1045AEB4
CACHE_CLEAN = 0x10204B0C
FILE_DELETE = 0x10338460
FILE_RENAME = 0x103384F6

OK = 0x2001
GENERAL_ERROR = 0x2002
INCOMPLETE = 0x2007
INVALID_PARAMETER = 0x201D

MAX_FILE_SIZE = 64 * 1024 * 1024
WINDOWS = ((0x10000000, 0x14000000), (0x80000000, 0xE0000000))
MMIO_WINDOWS = (
    (0x20380000, 0x20390000), (0x20200000, 0x20206000),
    (0x20068000, 0x2006C000), (0x2C011000, 0x2C012000), (0x203C0000, 0x203D0000),
)
MMIO_LIMIT = 0x1000

WRITE_TARGETS = (
    ('wl-patch', 'A:\\Z30\\WL.PATCH', 'A:\\Z30\\WL-XFER.TMP'),
    ('eg-bin', 'A:\\EG209020.BIN', 'A:\\WL-FWUP.TMP'),
    ('zimage', 'A:\\Z30\\LINUX\\ZIMAGE', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('z30-dtb', 'A:\\Z30\\LINUX\\Z30.DTB', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('autorun', 'A:\\Z30\\LINUX\\AUTORUN.SH', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('wifi-conf', 'A:\\Z30\\LINUX\\WIFI.CONF', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('core-zmod', 'A:\\Z30\\CORE.ZMOD', 'A:\\Z30\\WL-XFER.TMP'),
    ('test-pat', 'A:\\Z30\\TEST.PAT', 'A:\\Z30\\WL-TEST.TMP'),
    ('wl-skip', 'A:\\Z30\\WL.SKIP', 'A:\\Z30\\WL-SKIP.TMP'),
)

READ_TARGETS = (
    ('wl-log', 'A:\\Z30\\WL.LOG'),
    ('l1-dump', 'A:\\Z30\\L1DUMP.BIN'),
    ('mcu-log', 'A:\\Z30\\MCULOG.BIN'),
    ('dryrun', 'A:\\Z30\\LINUX\\DRYRUN.TXT'),
    ('wl-patch', 'A:\\Z30\\WL.PATCH'),
    ('lut1', 'A:\\Z30\\LUT\\LUT1.YF4'),
    ('lut2', 'A:\\Z30\\LUT\\LUT2.YF4'),
    ('lut3', 'A:\\Z30\\LUT\\LUT3.YF4'),
    ('lut4', 'A:\\Z30\\LUT\\LUT4.YF4'),
)

# Dynamically allocated RAM state block (104 bytes):
#   +0x00..+0x5F: ptp_xfer session state (96 bytes)
#   +0x60: optional ptp_ext_handler(opcode) -> record*
#   +0x64: reserved
STATE_BYTES = 104
S_STATE, S_TARGET, S_TOTAL, S_EXP_CRC = 0x00, 0x04, 0x08, 0x0C
S_WRITTEN, S_CRC, S_COUNT, S_OPEN = 0x10, 0x14, 0x18, 0x1C
S_FOBJ, S_FD = 0x20, 0x28
S_EXT_HANDLER = 0x60

SIZES = dict(
    wrapper=288,
    idle=8,
    get_state=96,
    check_dev=128,
    crc_update=64,
    close_tmp=112,
    begin=352,
    chunk_pre=176,
    chunk_data=336,
    commit=352,
    abort=176,
    read_file=448,
    read_mem=576,
    poke=256,
    load_pat=256,
)


def _alloc_cstr(plan, text):
    return plan.alloc(text.encode('ascii') + b'\x00')


def add(plan, *, load_file_fn):
    """Install resident PTP file-transfer & WL.DEV-gated debug suite into `plan`."""
    if plan.image.words(DEBUG_STATE_CELL, 1) != (0,):
        raise ValueError('Debug state pointer cell is not zero in stock data')
    actual = plan.image.read(LOOKUP, len(LOOKUP_PROLOGUE))
    if actual != LOOKUP_PROLOGUE:
        raise ValueError(f'Unexpected PTP record lookup prologue: {actual.hex()}')

    w_dst_tbl = plan.alloc(struct.pack(f'<{len(WRITE_TARGETS)}I', *[_alloc_cstr(plan, d) for _, d, _ in WRITE_TARGETS]))
    w_tmp_tbl = plan.alloc(struct.pack(f'<{len(WRITE_TARGETS)}I', *[_alloc_cstr(plan, t) for _, _, t in WRITE_TARGETS]))
    r_tbl = plan.alloc(struct.pack(f'<{len(READ_TARGETS)}I', *[_alloc_cstr(plan, p) for _, p in READ_TARGETS]))
    dev_path_addr = plan.alloc(DEV_PATH)
    test_pat_addr = plan.alloc(TEST_PAT_PATH)

    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}

    rec_readmem = plan.alloc(struct.pack('<7I', OP_READMEM, 1, 0, 0, f['read_mem'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_begin = plan.alloc(struct.pack('<7I', OP_BEGIN, 1, 0, 0, f['begin'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_chunk = plan.alloc(struct.pack('<7I', OP_CHUNK, 0, 0, DATA_OUT_GETTER,
                                       f['chunk_pre'] | 1, f['chunk_data'] | 1, f['idle'] | 1))
    rec_commit = plan.alloc(struct.pack('<7I', OP_COMMIT, 1, 0, 0, f['commit'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_abort = plan.alloc(struct.pack('<7I', OP_ABORT, 1, 0, 0, f['abort'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_read = plan.alloc(struct.pack('<7I', OP_READ, 1, 0, 0, f['read_file'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_poke = plan.alloc(struct.pack('<7I', OP_POKE, 1, 0, 0, f['poke'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_loadpat = plan.alloc(struct.pack('<7I', OP_LOADPAT, 1, 0, 0, f['load_pat'] | 1, f['idle'] | 1, f['idle'] | 1))

    call = lambda name: n(f[name])
    codes = {}

    codes['idle'] = 'movs r0,#0; bx lr;'

    # Return RAM state block pointer in r0 (lazily allocated and zeroed on first use), or 0 on OOM.
    codes['get_state'] = f'''
        push {{r4,lr}}; {c('r4', DEBUG_STATE_CELL)} ldr r0,[r4]; cmp r0,#0; bne gs_ret;
        movs r0,#{STATE_BYTES}; movs r1,#0; {n(cl.POOL_ALLOC)} cmp r0,#0; beq gs_ret;
        push {{r0}}; movs r1,#{STATE_BYTES}; {n(cl.MEMSET)} pop {{r0}};
        str r0,[r4];
    gs_ret:
        pop {{r4,pc}};
    '''

    # Return r0 = 1 if A:\Z30\WL.DEV exists on the SD card, else 0.
    codes['check_dev'] = f'''
        push {{r4,lr}}; sub sp,#48;
        mov r0,sp; movs r1,#48; {n(cl.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', dev_path_addr)} {n(cl.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {n(cl.OPEN)} {c('r1', cl.SUCCESS)} cmp r0,r1; beq cd_yes;
        ldr r0,[sp,#8]; cmp r0,#0; blt cd_no; {n(cl.FD_CLOSE)}
    cd_no:
        movs r0,#0; b cd_done;
    cd_yes:
        mov r0,sp; {n(cl.CLOSE)} movs r0,#1;
    cd_done:
        add sp,#48; pop {{r4,pc}};
    '''

    codes['wrapper'] = f'''
        movw r1,#{OP_READMEM}; cmp r0,r1; bne c1; {c('r0', rec_readmem)} bx lr;
    c1: movw r1,#{OP_BEGIN};   cmp r0,r1; bne c2; {c('r0', rec_begin)}   bx lr;
    c2: movw r1,#{OP_CHUNK};   cmp r0,r1; bne c3; {c('r0', rec_chunk)}   bx lr;
    c3: movw r1,#{OP_COMMIT};  cmp r0,r1; bne c4; {c('r0', rec_commit)}  bx lr;
    c4: movw r1,#{OP_ABORT};   cmp r0,r1; bne c5; {c('r0', rec_abort)}   bx lr;
    c5: movw r1,#{OP_READ};    cmp r0,r1; bne c6; {c('r0', rec_read)}    bx lr;
    c6: movw r1,#{OP_POKE};    cmp r0,r1; bne c7; {c('r0', rec_poke)}    bx lr;
    c7: movw r1,#{OP_LOADPAT}; cmp r0,r1; bne ext; {c('r0', rec_loadpat)} bx lr;
    ext:
        {c('r1', DEBUG_STATE_CELL)} ldr r1,[r1]; cmp r1,#0; beq stock;
        ldr r2,[r1,#{S_EXT_HANDLER}]; cmp r2,#0; beq stock;
        push {{r0,lr}}; blx r2; cmp r0,#0; beq ext_none; add sp,#4; pop {{pc}};
    ext_none:
        pop {{r0,lr}};
    stock:
        push {{r4,r5,r6,lr}}; movs r4,#0; mov r6,r0; {n(LOOKUP_CALL)}
        {c('r12', LOOKUP_RESUME | 1)} bx r12;
    '''

    codes['crc_update'] = f'''
        push {{r4,lr}}; {c('r4', 0xEDB88320)}
    byte_loop:
        cmp r2,#0; beq crc_done;
        ldrb r3,[r1],#1; eors r0,r3; movs r3,#8;
    bit_loop:
        lsrs r0,r0,#1; bcc bit_next; eors r0,r4;
    bit_next:
        subs r3,#1; bne bit_loop;
        subs r2,#1; bne byte_loop;
    crc_done:
        pop {{r4,pc}};
    '''

    # r0 = delete_tmp flag (1 to delete tmp file too)
    codes['close_tmp'] = f'''
        push {{r4,r5,lr}}; mov r5,r0;
        {c('r4', DEBUG_STATE_CELL)} ldr r4,[r4]; cmp r4,#0; beq ct_ret;
        ldr r0,[r4,#{S_OPEN}]; cmp r0,#0; beq maybe_del;
        add r0,r4,#{S_FOBJ}; {n(cl.CLOSE)}
        movs r0,#0; str r0,[r4,#{S_OPEN}];
        mvn r0,#0; str r0,[r4,#{S_FD}];
    maybe_del:
        cmp r5,#0; beq ct_done;
        ldr r1,[r4,#{S_TARGET}]; cmp r1,#{len(WRITE_TARGETS)}; bhs ct_done;
        {c('r0', w_tmp_tbl)} ldr r0,[r0,r1,lsl #2]; {n(FILE_DELETE)}
    ct_done:
        movs r0,#0; str r0,[r4,#{S_STATE}];
    ct_ret:
        pop {{r4,r5,pc}};
    '''

    # 0x9FF2 BeginWrite(target_id, total_size, expected_crc32)
    codes['begin'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
        {call('get_state')} movs r5,r0; beq bg_err;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#3; blo bg_bad;
        ldr r6,[r4,#12]; cmp r6,#{len(WRITE_TARGETS)}; bhs bg_bad;
        ldr r7,[r4,#16]; cmp r7,#0; beq bg_bad;
        {c('r0', MAX_FILE_SIZE)} cmp r7,r0; bhi bg_bad;
        ldr r8,[r4,#20];
        movs r0,#1; {call('close_tmp')}
        str r6,[r5,#{S_TARGET}]; str r7,[r5,#{S_TOTAL}]; str r8,[r5,#{S_EXP_CRC}];
        movs r0,#0; str r0,[r5,#{S_WRITTEN}]; mvn r0,#0; str r0,[r5,#{S_CRC}];
        add r0,r5,#{S_FOBJ}; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r5,#{S_FD}];
        add r0,r5,#{S_FOBJ}; {c('r1', w_tmp_tbl)} ldr r1,[r1,r6,lsl #2]; {n(cl.SET_PATH)}
        add r0,r5,#{S_FOBJ}; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne bg_open_fail;
        movs r0,#1; str r0,[r5,#{S_OPEN}]; str r0,[r5,#{S_STATE}];
        movw r1,#{OK}; b bg_resp;
    bg_open_fail:
        ldr r0,[r5,#{S_FD}]; cmp r0,#0; blt bg_err; {n(cl.FD_CLOSE)}
    bg_err:
        movw r1,#{GENERAL_ERROR}; b bg_resp;
    bg_bad:
        movw r1,#{INVALID_PARAMETER};
    bg_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    '''

    # 0x9FF3 WriteChunk(offset) pre_cb
    codes['chunk_pre'] = f'''
        push {{r4,r5,lr}}; sub sp,#8; mov r4,r1;
        {c('r5', DEBUG_STATE_CELL)} ldr r5,[r5]; cmp r5,#0; beq cp_err;
        ldr r0,[r5,#{S_STATE}]; cmp r0,#1; bne cp_err;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#1; blo cp_bad;
        ldr r0,[r4,#12]; ldr r1,[r5,#{S_WRITTEN}]; cmp r0,r1; bne cp_bad;
        movs r0,#1; add sp,#8; pop {{r4,r5,pc}};
    cp_bad:
        movw r1,#{INVALID_PARAMETER}; b cp_resp;
    cp_err:
        movw r1,#{GENERAL_ERROR};
    cp_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,r5,pc}};
    '''

    # 0x9FF3 WriteChunk data_cb
    codes['chunk_data'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
        {c('r5', DEBUG_STATE_CELL)} ldr r5,[r5]; cmp r5,#0; beq cd_err;
        ldr r0,[r5,#{S_STATE}]; cmp r0,#1; bne cd_err;
        {n(DATA_HEADER)} cmp r0,#0; beq cd_err;
        ldr r6,[r0]; cmp r6,#12; blo cd_bad; subs r6,#12; beq cd_ok;
        ldr r0,[r5,#{S_WRITTEN}]; adds r1,r0,r6; bcs cd_bad;
        ldr r2,[r5,#{S_TOTAL}]; cmp r1,r2; bhi cd_bad;
        {n(DATA_BUFFER)} mov r7,r0;
        movs r0,#0; str r0,[r5,#{S_COUNT}];
        ldr r0,[r5,#{S_FD}]; mov r1,r7; mov r2,r6; add r3,r5,#{S_COUNT}; {n(cl.FD_WRITE)}
        cmp r0,#0; bne cd_err;
        ldr r0,[r5,#{S_COUNT}]; cmp r0,r6; bne cd_err;
        ldr r0,[r5,#{S_CRC}]; mov r1,r7; mov r2,r6; {call('crc_update')} str r0,[r5,#{S_CRC}];
        ldr r0,[r5,#{S_WRITTEN}]; adds r0,r0,r6; str r0,[r5,#{S_WRITTEN}];
    cd_ok:
        movw r1,#{OK}; b cd_resp;
    cd_bad:
        movw r1,#{INVALID_PARAMETER}; b cd_resp;
    cd_err:
        movw r1,#{GENERAL_ERROR};
    cd_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    '''

    # 0x9FF4 CommitWrite()
    codes['commit'] = f'''
        push {{r4-r7,lr}}; sub sp,#8; mov r4,r1;
        {c('r5', DEBUG_STATE_CELL)} ldr r5,[r5]; cmp r5,#0; beq cm_err;
        ldr r0,[r5,#{S_STATE}]; cmp r0,#1; bne cm_err;
        ldr r0,[r5,#{S_WRITTEN}]; ldr r1,[r5,#{S_TOTAL}]; cmp r0,r1; bne cm_abort;
        ldr r0,[r5,#{S_CRC}]; mvns r0,r0; ldr r1,[r5,#{S_EXP_CRC}]; cmp r0,r1; bne cm_abort;
        movs r0,#0; {call('close_tmp')}
        ldr r6,[r5,#{S_TARGET}];
        {c('r0', w_dst_tbl)} ldr r7,[r0,r6,lsl #2];
        mov r0,r7; {n(FILE_DELETE)}
        {c('r0', w_tmp_tbl)} ldr r0,[r0,r6,lsl #2]; mov r1,r7; {n(FILE_RENAME)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne cm_err;
        movw r1,#{OK}; b cm_resp;
    cm_abort:
        movs r0,#1; {call('close_tmp')}
    cm_err:
        movw r1,#{GENERAL_ERROR};
    cm_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r7,pc}};
    '''

    # 0x9FF5 AbortWrite()
    codes['abort'] = f'''
        push {{r4,lr}}; sub sp,#8; mov r4,r1;
        movs r0,#1; {call('close_tmp')}
        movw r1,#{OK};
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,pc}};
    '''

    # 0x9FF6 ReadFile(file_id, offset, max_len)
    codes['read_file'] = f'''
        push {{r4-r9,lr}}; sub sp,#64; mov r4,r1;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#3; blo rf_bad;
        ldr r5,[r4,#12]; cmp r5,#{len(READ_TARGETS)}; bhs rf_bad;
        ldr r6,[r4,#16]; ldr r7,[r4,#20];
        {n(DATA_CAPACITY)} cmp r7,r0; it hi; movhi r7,r0;
        {n(DATA_BUFFER)} mov r8,r0;
        add r0,sp,#8; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[sp,#16];
        add r0,sp,#8; {c('r1', r_tbl)} ldr r1,[r1,r5,lsl #2]; {n(cl.SET_PATH)}
        add r0,sp,#8; movs r1,#0; movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne rf_open_fail;
        movs r9,#0;
    rf_skip:
        cmp r6,#0; beq rf_read;
        mov r2,r6; cmp r2,r7; it hi; movhi r2,r7;
        cmp r2,#0; beq rf_close;
        movs r0,#0; str r0,[sp,#56];
        add r0,sp,#8; mov r1,r8; add r3,sp,#56; {n(cl.READ)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne rf_close;
        ldr r0,[sp,#56]; cmp r0,#0; beq rf_close;
        subs r6,r6,r0; b rf_skip;
    rf_read:
        cmp r7,#0; beq rf_close;
        movs r0,#0; str r0,[sp,#56];
        add r0,sp,#8; mov r1,r8; mov r2,r7; add r3,sp,#56; {n(cl.READ)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne rf_close;
        ldr r9,[sp,#56];
    rf_close:
        add r0,sp,#8; {n(cl.CLOSE)}
        cmp r9,#0; beq rf_send;
        mov r0,r8; mov r1,r9; {n(CACHE_CLEAN)}
    rf_send:
        mov r0,r4; mov r1,r8; mov r2,r9; mvn r3,#0; {n(SEND_DATA)}
        movw r1,#{OK}; cmp r0,#0; bne rf_resp;
        movw r1,#{INCOMPLETE}; b rf_resp;
    rf_open_fail:
        ldr r0,[sp,#16]; cmp r0,#0; blt rf_err; {n(cl.FD_CLOSE)}
    rf_err:
        movw r1,#{GENERAL_ERROR}; b rf_resp;
    rf_bad:
        movw r1,#{INVALID_PARAMETER};
    rf_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#64; pop {{r4-r9,pc}};
    '''

    # 0x9FF1 ReadMem(address, length) — gated by A:\Z30\WL.DEV
    win_checks = ''.join(
        f"{c('r0', lo)} cmp r5,r0; blo rw{i}; {c('r0', hi)} cmp r1,r0; bls rm_copy; rw{i}:"
        for i, (lo, hi) in enumerate(WINDOWS)
    )
    mmio_checks = ''.join(
        f"{c('r0', lo)} cmp r5,r0; blo rm{i}; {c('r0', hi)} cmp r1,r0; bls rm_mmio; rm{i}:"
        for i, (lo, hi) in enumerate(MMIO_WINDOWS)
    )
    codes['read_mem'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
        {call('check_dev')} cmp r0,#1; bne rm_denied;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#2; blo rm_bad;
        ldr r5,[r4,#12]; ldr r6,[r4,#16];
        {n(DATA_CAPACITY)} cmp r6,r0; it hi; movhi r6,r0;
        adds r1,r5,r6; bcs rm_bad;
        {win_checks}{mmio_checks} b rm_bad;
    rm_mmio:
        orr r0,r5,r6; tst r0,#3; bne rm_bad;
        {c('r0', MMIO_LIMIT)} cmp r6,r0; bhi rm_bad;
        {n(DATA_BUFFER)} mov r7,r0;
        mov r0,r7; mov r1,r5; mov r2,r6;
    rm_mloop:
        cmp r2,#0; beq rm_flush; ldr r3,[r1],#4; str r3,[r0],#4; subs r2,#4; b rm_mloop;
    rm_copy:
        {n(DATA_BUFFER)} mov r7,r0;
        mov r0,r7; mov r1,r5; mov r2,r6;
    rm_cloop:
        cmp r2,#0; beq rm_flush; ldrb r3,[r1],#1; strb r3,[r0],#1; subs r2,#1; b rm_cloop;
    rm_flush:
        cmp r6,#0; beq rm_send;
        mov r0,r7; mov r1,r6; {n(CACHE_CLEAN)}
    rm_send:
        mov r0,r4; mov r1,r7; mov r2,r6; mvn r3,#0; {n(SEND_DATA)}
        movw r1,#{OK}; cmp r0,#0; bne rm_resp;
        movw r1,#{INCOMPLETE}; b rm_resp;
    rm_denied:
        movw r1,#{GENERAL_ERROR}; b rm_resp;
    rm_bad:
        movw r1,#{INVALID_PARAMETER};
    rm_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    '''

    # 0x9FF8 Poke32(address, value) — gated by A:\Z30\WL.DEV
    codes['poke'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
        {call('check_dev')} cmp r0,#1; bne pk_denied;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#2; blo pk_bad;
        ldr r5,[r4,#12]; ldr r6,[r4,#16];
        adds r0,r6,#2; beq pk_nold;
        adds r0,r6,#1; beq pk_read;
        str r6,[r5]; dsb sy;
    pk_read:
        ldr r7,[r5]; b pk_send;
    pk_nold:
        {c('r7', 0xDEADBEEF)}
    pk_send:
        {n(DATA_BUFFER)} mov r8,r0;
        str r7,[r8];
        mov r0,r8; movs r1,#4; {n(CACHE_CLEAN)}
        mov r0,r4; mov r1,r8; movs r2,#4; mvn r3,#0; {n(SEND_DATA)}
        movw r1,#{OK}; cmp r0,#0; bne pk_resp;
        movw r1,#{INCOMPLETE}; b pk_resp;
    pk_denied:
        movw r1,#{GENERAL_ERROR}; b pk_resp;
    pk_bad:
        movw r1,#{INVALID_PARAMETER};
    pk_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    '''

    # 0x9FF9 LoadPatch() — hot-load A:\Z30\TEST.PAT via loader.load_file, gated by A:\Z30\WL.DEV
    # Sends 20 bytes: {u32 result, u32 tail_base, u32 tail_size, u32 edits, u32 detail}.
    codes['load_pat'] = f'''
        push {{r4-r7,lr}}; sub sp,#24; mov r4,r1;
        {call('check_dev')} cmp r0,#1; bne lp_denied;
        {c('r0', test_pat_addr)} add r1,sp,#8; {n(load_file_fn)} mov r5,r0;
        {n(DATA_BUFFER)} mov r6,r0;
        str r5,[r6,#0];
        ldr r0,[sp,#8];  str r0,[r6,#4];
        ldr r0,[sp,#12]; str r0,[r6,#8];
        ldr r0,[sp,#16]; str r0,[r6,#12];
        ldr r0,[sp,#20]; str r0,[r6,#16];
        mov r0,r6; movs r1,#20; {n(CACHE_CLEAN)}
        mov r0,r4; mov r1,r6; movs r2,#20; mvn r3,#0; {n(SEND_DATA)}
        movw r1,#{OK}; cmp r0,#0; bne lp_resp;
        movw r1,#{INCOMPLETE}; b lp_resp;
    lp_denied:
        movw r1,#{GENERAL_ERROR};
    lp_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#24; pop {{r4-r7,pc}};
    '''

    for name, src in codes.items():
        clean = '\n'.join(line.split('//', 1)[0].strip() for line in src.splitlines() if line.split('//', 1)[0].strip())
        plan.put(f[name], assemble(clean, f[name], SIZES[name]))

    plan.edit(LOOKUP, jump(LOOKUP, f['wrapper'], length=len(LOOKUP_PROLOGUE)),
              'resident PTP debug & file-transfer suite', LOOKUP_PROLOGUE)

    info = dict(
        lookup_site=hex(LOOKUP),
        state_cell=hex(DEBUG_STATE_CELL),
        dev_gate=DEV_PATH[:-1].decode(),
        test_patch=TEST_PAT_PATH[:-1].decode(),
        opcodes=dict(
            read_mem=hex(OP_READMEM), begin=hex(OP_BEGIN), chunk=hex(OP_CHUNK),
            commit=hex(OP_COMMIT), abort=hex(OP_ABORT), read=hex(OP_READ),
            poke=hex(OP_POKE), load_patch=hex(OP_LOADPAT),
        ),
        write_targets={i: dict(name=name, dst=dst, tmp=tmp) for i, (name, dst, tmp) in enumerate(WRITE_TARGETS)},
        read_targets={i: dict(name=name, path=path) for i, (name, path) in enumerate(READ_TARGETS)},
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    plan.features['debug_ptp'] = info
    return info
