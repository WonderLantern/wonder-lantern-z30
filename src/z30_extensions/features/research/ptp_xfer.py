# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""USB & Wi-Fi PTP/IP SD-card file push/pull operations (0x9FF2..0x9FF6).

Hooks the stock PTP operation record lookup at 0x102F8C74 (same site as
ptp_read.py) to serve five vendor operations over both USB (WPD/MTP) and
stock Wi-Fi PTP/IP:

  0x9FF2 BeginWrite(target_id, total_size, expected_crc32)  [no data]
  0x9FF3 WriteChunk(offset)                                 [host -> camera]
  0x9FF4 CommitWrite()                                      [no data]
  0x9FF5 AbortWrite()                                       [no data]
  0x9FF6 ReadFile(file_id, offset, max_len)                 [camera -> host]

Optional (remote_lv=True), research only:

  0x9FF8 SetRemoteMode(mode)                                [no data]

The stock live-view operations 0x9201 StartLiveView / 0x9203 GetLiveViewImage
exist on the Z30 but answer 0x200F unless the PTP remote flag
[0xC18CA824+0x14] (getter 0x10306A66) is set. Stock sets it only in
0x103924F6, the handler for connection kind 3 in the callback table at
0xC18CA814; a Windows MTP host never reaches it. mode 0 clears the flag,
1 sets only the flag (setter 0x10306A60), 2 runs the whole stock handler
0x103924F6 (flag plus its five set-up calls). Answers 0x2001, or 0x201D for
a missing parameter or a mode above 2.

Write targets are strictly whitelisted, written sequentially to a same-directory
temp file with running CRC-32 verification, and atomically committed via stock
delete (0x10338460) + rename (0x103384F6) only when size and CRC-32 match.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ... import card
from ..card import loader as cl

OP_BEGIN = 0x9FF2
OP_CHUNK = 0x9FF3
OP_COMMIT = 0x9FF4
OP_ABORT = 0x9FF5
OP_READ = 0x9FF6
OP_TRACE = 0x9FF7
OP_REMOTE = 0x9FF8
OP_STORE = 0x9FFA

REMOTE_SET = 0x10306A60     # (value): [0xC18CA824+0x14] = value
REMOTE_ENTER = 0x103924F6   # stock connection-kind-3 handler: set-up calls, then REMOTE_SET(1)

LOOKUP = 0x102F8C74
LOOKUP_PROLOGUE = bytes.fromhex('70b5002406460df028fd')
LOOKUP_CALL, LOOKUP_RESUME = 0x103066CE, 0x102F8C7E

DATA_BUFFER = 0x1045AD3C
DATA_CAPACITY = 0x1045AD50
DATA_HEADER = 0x1045AD84
DATA_OUT_GETTER = 0x10306D2F  # sets *r2 = DATA_BUFFER(), *r3 = DATA_CAPACITY(), returns 1
SEND_DATA = 0x1045AF5A
RESPOND = 0x1045AEB4
CACHE_CLEAN = 0x10204B0C
FILE_DELETE = 0x10338460
FILE_RENAME = 0x103384F6

OK = 0x2001
GENERAL_ERROR = 0x2002
INCOMPLETE = 0x2007
INVALID_PARAMETER = 0x201D

MAX_FILE_SIZE = 64 * 1024 * 1024  # 64 MiB

WRITE_TARGETS = (
    ('wl-patch', 'A:\\Z30\\WL.PATCH', 'A:\\Z30\\WL-XFER.TMP'),
    ('eg-bin', 'A:\\EG209020.BIN', 'A:\\WL-FWUP.TMP'),
    ('zimage', 'A:\\Z30\\LINUX\\ZIMAGE', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('z30-dtb', 'A:\\Z30\\LINUX\\Z30.DTB', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('autorun', 'A:\\Z30\\LINUX\\AUTORUN.SH', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('wifi-conf', 'A:\\Z30\\LINUX\\WIFI.CONF', 'A:\\Z30\\LINUX\\WL-XFER.TMP'),
    ('core-zmod', 'A:\\Z30\\CORE.ZMOD', 'A:\\Z30\\WL-XFER.TMP'),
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

# State block layout (96 bytes, in tail RAM):
#   +0x00 state (0=IDLE, 1=RECEIVING)
#   +0x04 target_id
#   +0x08 total_size
#   +0x0C expected_crc
#   +0x10 written
#   +0x14 running_crc
#   +0x18 count_out
#   +0x1C open_flag
#   +0x20..+0x4F 48-byte stock file object (fd at +0x28)
STATE_BYTES = 96
S_STATE, S_TARGET, S_TOTAL, S_EXP_CRC = 0x00, 0x04, 0x08, 0x0C
S_WRITTEN, S_CRC, S_COUNT, S_OPEN = 0x10, 0x14, 0x18, 0x1C
S_FOBJ, S_FD = 0x20, 0x28

SIZES = dict(
    wrapper=192,
    idle=8,
    crc_update=64,
    close_tmp=96,
    begin=320,
    chunk_pre=160,
    chunk_data=320,
    commit=320,
    abort=160,
    read_file=448,
    read_trace=224,
    remote=96,
)


def _alloc_cstr(plan, text):
    return plan.alloc(text.encode('ascii') + b'\x00')


def add(plan, trace=None, trace_window=None, remote_lv=False, store=False, extension=False):
    """Install PTP file push/pull operations into a card-build Plan.

    Optional `trace=(buf_addr, buf_size)` also exposes 0x9FF7 ReadTrace(offset, max_len)
    to stream an in-RAM diagnostic ring buffer directly over USB / PTP-IP.
    `remote_lv=True` also exposes 0x9FF8 SetRemoteMode(mode) (see the module docstring).
    `trace_window=addr` instead names two words {base, size} that the feature fills
    at run time (a buffer from the memory pool); size 0 serves no data.
    `store=True` (needs trace_window) also exposes 0x9FFA WriteWindow(offset) with a data phase from the
    host: it writes into that same buffer, never outside it.
    """
    if store and trace_window is None:
        raise ValueError('store needs trace_window')
    if trace is not None and trace_window is not None:
        raise ValueError('Pass either trace or trace_window')
    state = plan.alloc(bytes(STATE_BYTES))
    w_dst_ptrs = [_alloc_cstr(plan, dst) for _, dst, _ in WRITE_TARGETS]
    w_tmp_ptrs = [_alloc_cstr(plan, tmp) for _, _, tmp in WRITE_TARGETS]
    r_ptrs = [_alloc_cstr(plan, path) for _, path in READ_TARGETS]
    w_dst_tbl = plan.alloc(struct.pack(f'<{len(w_dst_ptrs)}I', *w_dst_ptrs))
    w_tmp_tbl = plan.alloc(struct.pack(f'<{len(w_tmp_ptrs)}I', *w_tmp_ptrs))
    r_tbl = plan.alloc(struct.pack(f'<{len(r_ptrs)}I', *r_ptrs))

    sizes = dict(SIZES, **(dict(wrapper=SIZES['wrapper'] + 24, store_pre=96, store_data=160) if store else {}))
    f = {name: plan.alloc(bytes(size)) for name, size in sizes.items() if name != 'remote' or remote_lv}

    # 7-word stock PTP operation records:
    #   (opcode, kind [1=no-data/data-in, 0=data-out], 0, data_out_getter, pre_cb, data_cb, post_cb)
    rec_begin = plan.alloc(struct.pack('<7I', OP_BEGIN, 1, 0, 0, f['begin'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_chunk = plan.alloc(struct.pack('<7I', OP_CHUNK, 0, 0, DATA_OUT_GETTER,
                                       f['chunk_pre'] | 1, f['chunk_data'] | 1, f['idle'] | 1))
    rec_commit = plan.alloc(struct.pack('<7I', OP_COMMIT, 1, 0, 0, f['commit'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_abort = plan.alloc(struct.pack('<7I', OP_ABORT, 1, 0, 0, f['abort'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_read = plan.alloc(struct.pack('<7I', OP_READ, 1, 0, 0, f['read_file'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_trace = plan.alloc(struct.pack('<7I', OP_TRACE, 1, 0, 0, f['read_trace'] | 1, f['idle'] | 1, f['idle'] | 1))
    rec_remote = (plan.alloc(struct.pack('<7I', OP_REMOTE, 1, 0, 0, f['remote'] | 1, f['idle'] | 1, f['idle'] | 1))
                  if remote_lv else None)

    rec_store = (plan.alloc(struct.pack('<7I', OP_STORE, 0, 0, DATA_OUT_GETTER,
                                        f['store_pre'] | 1, f['store_data'] | 1, f['idle'] | 1)) if store else None)

    call = lambda name: n(f[name])
    codes = {}

    codes['idle'] = 'movs r0,#0; bx lr;'

    trace_branch = (f'movw r1,#{OP_TRACE}; cmp r0,r1; bne stock; {c("r0", rec_trace)} bx lr;'
                    if trace is not None or trace_window is not None else '')
    remote_branch = (f'movw r1,#{OP_REMOTE}; cmp r0,r1; bne stock; {c("r0", rec_remote)} bx lr;'
                     if remote_lv else '')
    if trace_branch:
        trace_branch = trace_branch.replace('bne stock', 'bne c6')
    store_branch = f'movw r1,#{OP_STORE}; cmp r0,r1; bne c0; {c("r0", rec_store)} bx lr; c0:' if store else ''
    codes['wrapper'] = f'''
        {store_branch}
        movw r1,#{OP_BEGIN};  cmp r0,r1; bne c1; {c('r0', rec_begin)}  bx lr;
    c1: movw r1,#{OP_CHUNK};  cmp r0,r1; bne c2; {c('r0', rec_chunk)}  bx lr;
    c2: movw r1,#{OP_COMMIT}; cmp r0,r1; bne c3; {c('r0', rec_commit)} bx lr;
    c3: movw r1,#{OP_ABORT};  cmp r0,r1; bne c4; {c('r0', rec_abort)}  bx lr;
    c4: movw r1,#{OP_READ};   cmp r0,r1; bne c5; {c('r0', rec_read)}   bx lr;
    c5: {trace_branch}
    c6: {remote_branch}
    stock:
        push {{r4,r5,r6,lr}}; movs r4,#0; mov r6,r0; {n(LOOKUP_CALL)}
        {c('r12', LOOKUP_RESUME | 1)} bx r12;
    '''

    # r0 = crc (pre-inverted), r1 = buf, r2 = len -> updated crc in r0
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

    # Close temp file if open (r0 = delete_tmp flag: 1 to delete tmp file too)
    codes['close_tmp'] = f'''
        push {{r4,r5,lr}}; mov r5,r0; {c('r4', state)}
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
        pop {{r4,r5,pc}};
    '''

    # 0x9FF2 BeginWrite(target_id, total_size, expected_crc32)
    codes['begin'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1; {c('r5', state)}
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#3; blo bad_param;
        ldr r6,[r4,#12]; cmp r6,#{len(WRITE_TARGETS)}; bhs bad_param;
        ldr r7,[r4,#16]; cmp r7,#0; beq bad_param;
        {c('r0', MAX_FILE_SIZE)} cmp r7,r0; bhi bad_param;
        ldr r8,[r4,#20];

        // Clean up any previous unfinished session
        movs r0,#1; {call('close_tmp')}

        // Initialize state
        str r6,[r5,#{S_TARGET}];
        str r7,[r5,#{S_TOTAL}];
        str r8,[r5,#{S_EXP_CRC}];
        movs r0,#0; str r0,[r5,#{S_WRITTEN}];
        mvn r0,#0; str r0,[r5,#{S_CRC}];

        // Open temp file for creation/truncation
        add r0,r5,#{S_FOBJ}; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r5,#{S_FD}];
        add r0,r5,#{S_FOBJ}; {c('r1', w_tmp_tbl)} ldr r1,[r1,r6,lsl #2]; {n(cl.SET_PATH)}
        add r0,r5,#{S_FOBJ}; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r6,r0;
        ldr r0,[r5,#{S_FD}]; cmp r0,#0; blt open_err;
        movs r0,#1; str r0,[r5,#{S_OPEN}];
        {c('r1', cl.SUCCESS)} cmp r6,r1; bne open_err;
        movs r0,#1; str r0,[r5,#{S_STATE}];
        movw r1,#{OK}; b resp;
    open_err:
        movs r0,#1; {call('close_tmp')}
        movw r1,#{GENERAL_ERROR}; b resp;
    bad_param:
        movw r1,#{INVALID_PARAMETER};
    resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    '''

    # 0x9FF3 WriteChunk(offset) - pre_cb: validate state & offset, return 1 to accept Data-Out
    codes['chunk_pre'] = f'''
        push {{r4,r5,lr}}; sub sp,#8; mov r4,r1; {c('r5', state)}
        ldr r0,[r5,#{S_STATE}]; cmp r0,#1; bne bad;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#1; blo bad;
        ldr r0,[r4,#12]; ldr r1,[r5,#{S_WRITTEN}]; cmp r0,r1; bne bad;
        movs r0,#1; add sp,#8; pop {{r4,r5,pc}};
    bad:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; movw r1,#{INVALID_PARAMETER};
        mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,r5,pc}};
    '''

    # 0x9FF3 WriteChunk - data_cb: write received DATA_BUFFER to temp file, update CRC
    codes['chunk_data'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1; {c('r5', state)}
        {n(DATA_BUFFER)} mov r6,r0;
        {n(DATA_HEADER)} ldr r7,[r0];
        cmp r7,#12; bls bad_len;
        subs r7,#12;
        ldr r0,[r5,#{S_WRITTEN}]; adds r1,r0,r7; bcs bad_len;
        ldr r2,[r5,#{S_TOTAL}]; cmp r1,r2; bhi bad_len;

        // Update running CRC32
        ldr r0,[r5,#{S_CRC}]; mov r1,r6; mov r2,r7; {call('crc_update')}
        str r0,[r5,#{S_CRC}];

        // Clean D-cache before SD DMA write
        mov r0,r6; mov r1,r7; {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[r5,#{S_COUNT}];
        ldr r0,[r5,#{S_FD}]; mov r1,r6; mov r2,r7; add r3,r5,#{S_COUNT}; {n(cl.FD_WRITE)}
        cmp r0,#0; bne wr_err;
        ldr r0,[r5,#{S_COUNT}]; cmp r0,r7; bne wr_err;
        ldr r0,[r5,#{S_WRITTEN}]; add r0,r0,r7; str r0,[r5,#{S_WRITTEN}];
        movw r1,#{OK}; b resp;
    bad_len:
        movw r1,#{INCOMPLETE}; b resp;
    wr_err:
        movs r0,#1; {call('close_tmp')}
        movw r1,#{GENERAL_ERROR};
    resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    '''

    # 0x9FF4 CommitWrite(): verify size & CRC32, close tmp, delete dst, rename tmp -> dst
    codes['commit'] = f'''
        push {{r4-r7,lr}}; sub sp,#8; mov r4,r1; {c('r5', state)}
        ldr r0,[r5,#{S_STATE}]; cmp r0,#1; bne bad_state;
        ldr r0,[r5,#{S_WRITTEN}]; ldr r1,[r5,#{S_TOTAL}]; cmp r0,r1; bne bad_crc;
        ldr r0,[r5,#{S_CRC}]; mvns r0,r0; ldr r1,[r5,#{S_EXP_CRC}]; cmp r0,r1; bne bad_crc;

        // Close temp file (do not delete)
        add r0,r5,#{S_FOBJ}; {n(cl.CLOSE)}
        mov r6,r0;
        movs r0,#0; str r0,[r5,#{S_OPEN}];
        mvn r0,#0; str r0,[r5,#{S_FD}];
        {c('r1', cl.SUCCESS)} cmp r6,r1; bne fail_del;

        // Delete existing target (ignore error if file did not exist)
        ldr r7,[r5,#{S_TARGET}];
        {c('r0', w_dst_tbl)} ldr r0,[r0,r7,lsl #2]; {n(FILE_DELETE)}

        // Rename tmp -> dst
        {c('r0', w_tmp_tbl)} ldr r0,[r0,r7,lsl #2];
        {c('r1', w_dst_tbl)} ldr r1,[r1,r7,lsl #2];
        {n(FILE_RENAME)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne fail_del;
        movs r0,#0; str r0,[r5,#{S_STATE}];
        movw r1,#{OK}; b resp;
    bad_state:
        movw r1,#{INVALID_PARAMETER}; b resp;
    bad_crc:
    fail_del:
        movs r0,#1; {call('close_tmp')}
        movw r1,#{GENERAL_ERROR};
    resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r7,pc}};
    '''

    # 0x9FF5 AbortWrite()
    codes['abort'] = f'''
        push {{r4,lr}}; sub sp,#8; mov r4,r1;
        movs r0,#1; {call('close_tmp')}
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; movw r1,#{OK};
        mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,pc}};
    '''

    # 0x9FF6 ReadFile(file_id, offset, max_len) -> sends up to max_len bytes from offset
    # Stack: sp+0..47 file object (fd at sp+8), sp+48 count_out, sp+52 respond arg5
    codes['read_file'] = f'''
        push {{r4-r10,lr}}; sub sp,#64; mov r4,r1;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#3; blo rf_bad;
        ldr r5,[r4,#12]; cmp r5,#{len(READ_TARGETS)}; bhs rf_bad;
        ldr r6,[r4,#16];                // offset
        ldr r7,[r4,#20];                // max_len
        {n(DATA_CAPACITY)} cmp r7,r0; it hi; movhi r7,r0;
        {n(DATA_BUFFER)} mov r8,r0;

        // Open whitelisted file for reading
        mov r0,sp; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', r_tbl)} ldr r1,[r1,r5,lsl #2]; {n(cl.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne rf_open_err;

        // Skip `offset` bytes into DATA_BUFFER in chunks of min(offset, 0x10000)
    skip_loop:
        cmp r6,#0; beq do_read;
        movw r2,#0; movt r2,#1;         // 64 KiB
        cmp r6,r2; it lo; movlo r2,r6;
        movs r0,#0; str r0,[sp,#48];
        mov r0,sp; mov r1,r8; add r3,sp,#48; {n(cl.READ)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne rf_close_err;
        ldr r0,[sp,#48]; cmp r0,#0; beq eof_zero;
        subs r6,r6,r0; b skip_loop;

    do_read:
        movs r9,#0;                     // total_read
    rd_loop:
        cmp r9,r7; bhs rd_done;
        movs r0,#0; str r0,[sp,#48];
        mov r0,sp; add r1,r8,r9; sub r2,r7,r9; add r3,sp,#48; {n(cl.READ)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne rf_close_err;
        ldr r0,[sp,#48]; cmp r0,#0; beq rd_done;
        add r9,r9,r0; b rd_loop;

    eof_zero:
        movs r9,#0;
    rd_done:
        mov r0,sp; {n(cl.CLOSE)}
        cmp r9,#0; beq rf_send;
        mov r0,r8; mov r1,r9; {n(CACHE_CLEAN)}
    rf_send:
        mov r0,r4; mov r1,r8; mov r2,r9; mvn r3,#0; {n(SEND_DATA)}
        movw r1,#{OK}; cmp r0,#0; bne rf_resp;
        movw r1,#{INCOMPLETE}; b rf_resp;

    rf_open_err:
        ldr r0,[sp,#8]; cmp r0,#0; blt rf_gen_err;
        {n(cl.FD_CLOSE)} b rf_gen_err;
    rf_close_err:
        mov r0,sp; {n(cl.CLOSE)}
    rf_gen_err:
        movw r1,#{GENERAL_ERROR}; b rf_resp;
    rf_bad:
        movw r1,#{INVALID_PARAMETER};
    rf_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#64; pop {{r4-r10,pc}};
    '''

    if trace is not None or trace_window is not None:
        if trace_window is not None:
            # base and size are read at run time from the feature's window words
            load_size = f"{c('r8', trace_window)} ldr r0,[r8,#4];"
            load_base = 'ldr r1,[r8];'
        else:
            t_addr, t_size = trace
            load_size = c('r0', t_size)
            load_base = c('r1', t_addr)
        codes['read_trace'] = f'''
            push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
            ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#2; blo rt_bad;
            ldr r5,[r4,#12];            // offset
            ldr r6,[r4,#16];            // max_len
            {load_size} cmp r5,r0; bhs rt_zero;
            sub r0,r0,r5; cmp r6,r0; it hi; movhi r6,r0;
            {n(DATA_CAPACITY)} cmp r6,r0; it hi; movhi r6,r0;
            {n(DATA_BUFFER)} mov r7,r0;
            cmp r6,#0; beq rt_send;
            {load_base} add r1,r1,r5;
            mov r0,r7; mov r2,r6;
        rt_cp:
            ldrb r3,[r1],#1; strb r3,[r0],#1; subs r2,#1; bne rt_cp;
            mov r0,r7; mov r1,r6; {n(CACHE_CLEAN)}
            b rt_send;
        rt_zero:
            {n(DATA_BUFFER)} mov r7,r0; movs r6,#0;
        rt_send:
            mov r0,r4; mov r1,r7; mov r2,r6; mvn r3,#0; {n(SEND_DATA)}
            movw r1,#{OK}; cmp r0,#0; bne rt_resp;
            movw r1,#{INCOMPLETE}; b rt_resp;
        rt_bad:
            movw r1,#{INVALID_PARAMETER};
        rt_resp:
            movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
            movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
        '''
    else:
        codes['read_trace'] = 'movs r0,#0; bx lr;'

    # 0x9FFA WriteWindow(offset): copy the data phase into the window, whole or not at all
    if store:
        codes['store_pre'] = f'''
        push {{r4,lr}}; sub sp,#8; mov r4,r1;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#1; blo sp_bad;
        ldr r0,[r4,#12]; {c('r1', trace_window)} ldr r1,[r1,#4]; cmp r0,r1; bhs sp_bad;
        movs r0,#1; add sp,#8; pop {{r4,pc}};
    sp_bad:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; movw r1,#{INVALID_PARAMETER};
        mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,pc}};
        '''
        codes['store_data'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
        {n(DATA_BUFFER)} mov r6,r0;
        {n(DATA_HEADER)} ldr r7,[r0];
        movw r1,#{INCOMPLETE};
        cmp r7,#12; bls sd_resp;
        subs r7,#12;
        ldr r5,[r4,#12]; {c('r8', trace_window)} ldr r0,[r8,#4];
        cmp r5,r0; bhs sd_bad;
        sub r0,r0,r5; cmp r7,r0; bhi sd_bad;
        ldr r0,[r8]; add r0,r0,r5;
    sd_cp:
        ldrb r3,[r6],#1; strb r3,[r0],#1; subs r7,#1; bne sd_cp;
        dmb;
        movw r1,#{OK}; b sd_resp;
    sd_bad:
        movw r1,#{INVALID_PARAMETER};
    sd_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
        '''

    # 0x9FF8 SetRemoteMode(mode): 0 clear, 1 flag only, 2 stock enter handler
    if remote_lv:
        codes['remote'] = f'''
        push {{r4,lr}}; sub sp,#8; mov r4,r1;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#1; blo rm_bad;
        ldr r0,[r4,#12]; cmp r0,#2; bhi rm_bad; beq rm_enter;
        {n(REMOTE_SET)} b rm_ok;
    rm_enter:
        {n(REMOTE_ENTER)}
    rm_ok:
        movw r1,#{OK}; b rm_resp;
    rm_bad:
        movw r1,#{INVALID_PARAMETER};
    rm_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,pc}};
    '''

    if extension:
        from ..card import debug_ptp as dbg
        if not store or trace_window is None or remote_lv:
            raise ValueError('Extension requires a bounded diagnostic window')
        previous = plan.alloc(bytes(4))
        install = plan.alloc(bytes(80))
        codes['wrapper'] = f'''
            movw r1,#{OP_TRACE}; cmp r0,r1; bne check_store;
            {c('r0', rec_trace)} bx lr;
        check_store:
            movw r1,#{OP_STORE}; cmp r0,r1; bne chain;
            {c('r0', rec_store)} bx lr;
        chain:
            {c('r1', previous)} ldr r1,[r1]; bx r1;
        '''
        plan.put(install, assemble(f'''
            {c('r0', dbg.DEBUG_STATE_CELL)} ldr r1,[r0]; cbz r1,fail;
            ldr r2,[r1,#{dbg.S_EXT_HANDLER}]; cbz r2,fail;
            {c('r3', f['wrapper'] | 1)} cmp r2,r3; beq done;
            {c('r0', previous)} str r2,[r0]; dmb;
            str r3,[r1,#{dbg.S_EXT_HANDLER}];
        done: movs r0,#1; bx lr;
        fail: movs r0,#0; bx lr;
        ''', install, 80))
        plan.on_load(install)

    for name, src in codes.items():
        clean = '\n'.join(line.split('//', 1)[0].strip() for line in src.splitlines() if line.split('//', 1)[0].strip())
        plan.put(f[name], assemble(clean, f[name], sizes[name]))

    if extension:
        plan.features['ptp_xfer'] = dict(opcodes=dict(trace=hex(OP_TRACE), store=hex(OP_STORE)),
                                         handler=hex(f['wrapper'] | 1))
        return plan.features['ptp_xfer']
    actual = plan.image.read(LOOKUP, len(LOOKUP_PROLOGUE))
    if actual != LOOKUP_PROLOGUE:
        raise ValueError(f'Unexpected PTP record lookup prologue: {actual.hex()}')
    plan.edit(LOOKUP, jump(LOOKUP, f['wrapper'], length=len(LOOKUP_PROLOGUE)),
              'PTP SD file push/pull operations (0x9FF2..0x9FF6)', LOOKUP_PROLOGUE)

    plan.features['ptp_xfer'] = dict(
        opcodes=dict(begin=hex(OP_BEGIN), chunk=hex(OP_CHUNK), commit=hex(OP_COMMIT),
                     abort=hex(OP_ABORT), read=hex(OP_READ),
                     **(dict(remote=hex(OP_REMOTE)) if remote_lv else {}),
                     **(dict(store=hex(OP_STORE)) if store else {})),
        state=hex(state),
        write_targets={i: dict(name=name, dst=dst, tmp=tmp) for i, (name, dst, tmp) in enumerate(WRITE_TARGETS)},
        read_targets={i: dict(name=name, path=path) for i, (name, path) in enumerate(READ_TARGETS)},
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    return plan.features['ptp_xfer']


def build_standalone_patch(source, resident, remote_lv=False):
    """Build a standalone WL.PATCH containing only ptp_xfer (it takes over the PTP lookup at 0x102F8C74)."""
    return card.link_standalone(source, resident, lambda p: add(p, remote_lv=remote_lv), 'ptp_xfer')[0]
