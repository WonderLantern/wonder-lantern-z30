# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Body info, diagnostics, and Write-Ahead SD logging for the extended Status page.

Verified Nikon Z30 C 1.20 runtime telemetry addresses:
  - Battery pack voltage (mV):  0xC236CE60 (u32, camera-verified; valid 5000..9500)
  - Lens focal length (0.1 mm): 0xC2016DE4 (u32, camera-verified)
  - Temperature sensors (LSB):  SZ=0xC29FA6EA, MAIN=0xC1D4AC52, WiFi=0xC1D4AC5E
                                (u16, from stock 0x104660DC -> 0x101F034A / 0x1012379A)
  - System uptime (ms):         0xC18EB098 (u32, camera-verified)
  - UI / view state:            view_kind=0xC18292AC, ui_phase=0xC181F6FC,
                                draw_target=0xC1808758 (u8 each)
  - Main image pool:            image_pool_inactive(0)=0x100CC4F2,
                                image_pool_avail(0,0)=0x100CC63C

Write-Ahead SD logging:
  Every log event (SNAP, START, STOP, TICK, ERR) is formatted as a compact
  ASCII line, appended to a bounded 4096-byte rolling RAM buffer (oldest complete
  lines dropped on overflow), and immediately flushed + closed to A:\\Z30\\WL-DIAG.LOG
  (fallback A:\\WL-DIAG.LOG) using the camera-verified FS API.
  The first event after a start is preceded by a "===" line with the build, so that
  each session in the file tells which card file wrote it. Nothing is written at
  start-up itself, and TICK only runs while an extension page is drawn.
  Format and reader: docs/diagnostic-log.md, tools/read_diag_log.py.

Stock exception record:
  When a CPU exception or the watchdog stops the camera, the stock handlers (0x10054680,
  0x10054870) print registers, task and stack, and 0xC2B10052 programs that text into the
  NOR bank at 0x12960000 (at most 0x60000 bytes, first byte ESC). It survives the restart
  until the next one. Export log reads it with the stock reader 0xC2B10038, the one the
  stock A:\\CPUEXCEP.LOG export (0x101F137C) uses, and saves it as A:\\Z30\\WL-EXC.LOG.
  Exporting it after a freeze follows the z7ii-extensions log export (MIT).
"""
import struct
from ...assembly import constant as c, invoke as n
from ..photo.battery_percent import CURVE as BAT_CURVE, VOLT_MAX, VOLT_MIN
from .config_store import (
    CACHE_CLEAN,
    CACHE_CLEAN_INVALIDATE,
    CLOSE,
    CREATE,
    FD_CLOSE,
    FD_WRITE,
    MEMSET,
    OPEN,
    READ,
    SET_PATH,
)
from .layout import HALF_BUFFER, MAX_ROWS, RESULT, SUCCESS

# Verified Z30 C 1.20 telemetry addresses.
BATTERY_MV = 0xC236CE60
FOCAL_TENTHS = 0xC2016DE4
TEMP_SZ = 0xC29FA6EA
TEMP_MAIN = 0xC1D4AC52
TEMP_WIFI = 0xC1D4AC5E
MS_CLOCK = 0xC18EB098
VIEW_KIND = 0xC18292AC
UI_PHASE = 0xC181F6FC
DRAW_TARGET = 0xC1808758
IMAGE_POOL_INACTIVE = 0x100CC4F2
IMAGE_POOL_AVAIL = 0x100CC63C
IMAGE_POOL_COUNT = 0x50

# Persistent auto-log setting in WL.CFG (tag 'WLLG').
DIAG_CFG_TAG = 0x474C4C57
DIAG_LOG_PRIMARY = 'A:\\Z30\\WL-DIAG.LOG'
DIAG_LOG_FALLBACK = 'A:\\WL-DIAG.LOG'
DIAG_TICK_INTERVAL_MS = 30000

# Stock exception record (NOR -> stock RAM print buffer, always NUL-terminated by the reader).
EXC_READ = 0xC2B10038           # () -> r0 = 0x60000-byte buffer; scatter-loaded RAM code
EXC_FIRST_BYTE = 0x1B
EXC_LOG_PRIMARY = 'A:\\Z30\\WL-EXC.LOG'
EXC_LOG_FALLBACK = 'A:\\WL-EXC.LOG'

# Diagnostic state block layout (64-byte aligned inside menu persistent state).
DIAG_LOCK = 0           # u32: CAS lock for SD log I/O
DIAG_AUTO = 4           # u32: 0=OFF, 1=ON (persisted in WL.CFG)
DIAG_COUNT = 8          # u32: entries written this boot
DIAG_LAST_STATUS = 12   # u32: 0=Ready, 1=OK, 2=Failed
DIAG_LAST_MS = 16       # u32: MS_CLOCK of last auto-log tick
DIAG_BUF_LEN = 20       # u32: current valid bytes in DIAG_BUF
DIAG_LOADED = 24        # u32: 1 once existing log tail was read from SD
DIAG_ERR_COUNT = 28     # u32: show_error calls seen this boot
DIAG_ERR_CODE = 32      # u32: RESULT of the last show_error (framework.ERROR_KEYS)
DIAG_ERR_PAGE = 36      # u32: menu page index the last show_error came from
DIAG_EXC_LEN = 40       # u32: bytes of the stock exception record found by the last export
DIAG_HEADER_BYTES = 64
DIAG_LOG_BUF_BYTES = 4096
SESSION_LINE_MAX = 96
DIAG_STATE_BYTES = DIAG_HEADER_BYTES + DIAG_LOG_BUF_BYTES

# Log event tag codes passed to diag_log_write(r0=tag_code).
TAG_SNAP = 0
TAG_START = 1
TAG_STOP = 2
TAG_TICK = 3
TAG_ERR = 4

# Row indices in STATUS_ROWS (kept in sync with framework.STATUS_ROWS).
ROW_PROJECT = 0
ROW_COPYRIGHT = 1
ROW_GITHUB = 2
ROW_CARD = 3
ROW_VERSION = 4
ROW_FEATURES = 5
ROW_SETTINGS = 6
ROW_BATTERY = 7
ROW_FOCAL = 8
ROW_TEMP = 9
ROW_UPTIME = 10
ROW_POOL = 11
ROW_UI_STATE = 12
ROW_LOG_EXPORT = 13
ROW_LOG_AUTO = 14
ROW_HOST = 15
ROW_COUNT = 16

SIZES = dict(
    diag_u32=128,
    diag_str=48,
    diag_bat_pct=160,
    diag_pool_mb=128,
    diag_fmt_val=896,
    diag_put=320,
    diag_exc_export=128,
    diag_log_write=1536,
    diag_restore=128,
    diag_tick=128,
    diag_on_error=128,
    status_rows=640,
    status_action=320,
)


def session_line(status, resident_id=None):
    """The line in front of a session's first event: feature count, resident ID and build."""
    tag = ''.join(ch if 32 <= ord(ch) < 127 else '?' for ch in status['build_tag'])
    ident = f' I={resident_id:08X}' if status['card'] and resident_id is not None else ''
    head = f"=== N={status['features']}{ident} W="
    return (head + tag[:SESSION_LINE_MAX - len(head) - 2] + '\r\n').encode('ascii')


def prepare_data(plan, session):
    """Allocate read-only tables and strings used by diagnostics & logging."""
    curve = plan.alloc(b''.join(struct.pack('<2H', mv, pct) for mv, pct in BAT_CURVE))
    tags = [plan.alloc(name.encode('ascii') + b'\0')
            for name in ('SNAP', 'START', 'STOP', 'TICK', 'ERR')]
    tag_table = plan.alloc(struct.pack('<5I', *tags))
    return dict(
        curve=curve,
        curve_len=len(BAT_CURVE),
        tag_table=tag_table,
        log_primary=plan.alloc(DIAG_LOG_PRIMARY.encode('ascii') + b'\0'),
        log_fallback=plan.alloc(DIAG_LOG_FALLBACK.encode('ascii') + b'\0'),
        exc_primary=plan.alloc(EXC_LOG_PRIMARY.encode('ascii') + b'\0'),
        exc_fallback=plan.alloc(EXC_LOG_FALLBACK.encode('ascii') + b'\0'),
        dash=plan.alloc(b'--\0'),
        mv_unit=plan.alloc(b'mV \0'),
        mv_only=plan.alloc(b'mV\0'),
        mm_unit=plan.alloc(b'mm\0'),
        mb_unit=plan.alloc(b' MB\0'),
        sz_pfx=plan.alloc(b'SZ:\0'),
        m_pfx=plan.alloc(b' M:\0'),
        w_pfx=plan.alloc(b' W:\0'),
        v_pfx=plan.alloc(b'V:\0'),
        p_pfx=plan.alloc(b' P:\0'),
        t_pfx=plan.alloc(b' T:\0'),
        ok_pfx=plan.alloc(b'OK #\0'),
        # Log line fragments.
        log_c=plan.alloc(b' C=\0'),
        log_b=plan.alloc(b' B=\0'),
        log_f=plan.alloc(b' F=\0'),
        log_t=plan.alloc(b' T=\0'),
        log_p=plan.alloc(b' P=\0'),
        log_u=plan.alloc(b' U=\0'),
        log_e=plan.alloc(b' E=\0'),
        log_r=plan.alloc(b' R=\0'),
        log_g=plan.alloc(b' G=\0'),
        log_x=plan.alloc(b' X=\0'),
        crlf=plan.alloc(b'\r\n\0'),
        session=plan.alloc(session),
        session_len=len(session),
    )


def build_code(f, status, diag_offset, data, label_table, screen_slots_addr):
    """Return Thumb-2 assembly dict for all diagnostics, logging, and Status page routines."""
    call = lambda name: n(f[name])
    s = status['strings']
    card = status['card']
    from .framework import CARD_LOADED, STATUS_INDEX
    from ..card.loader import CELL

    code = {}

    # diag_u32(r0=dst, r1=val) -> r0=end_ptr (null-terminated decimal).
    code['diag_u32'] = '''
        push {r4-r6,lr}; sub sp,#16; mov r4,r0; mov r5,r1;
        add r6,sp,#12; movs r2,#10;
        loop: udiv r3,r5,r2; mls r1,r3,r2,r5; adds r1,#48; strb r1,[r6,#-1]!;
        mov r5,r3; cmp r5,#0; bne loop;
        add r3,sp,#12;
        copy: cmp r6,r3; bhs done; ldrb r1,[r6],#1; strb r1,[r4],#1; b copy;
        done: movs r1,#0; strb r1,[r4]; mov r0,r4; add sp,#16; pop {r4-r6,pc};
    '''

    # diag_str(r0=dst, r1=src) -> r0=end_ptr (points to NUL).
    code['diag_str'] = '''
        loop: ldrb r2,[r1],#1; strb r2,[r0]; cmp r2,#0; beq done; adds r0,#1; b loop;
        done: bx lr;
    '''

    # diag_bat_pct(r0=mv) -> r0=0..100, or 0xFF if outside VOLT_MIN..VOLT_MAX.
    code['diag_bat_pct'] = f'''
        push {{r4-r6,lr}};
        {c('r1', VOLT_MIN)} cmp r0,r1; blo invalid;
        {c('r1', VOLT_MAX)} cmp r0,r1; bhi invalid;
        {c('r4', data['curve'])} ldrh r1,[r4]; cmp r0,r1; bhs full;
        movs r5,#1;
        scan: cmp r5,#{data['curve_len']}; bhs zero;
        add r6,r4,r5,lsl #2; ldrh r2,[r6]; cmp r0,r2; blo next;
        ldrh r1,[r6,#-4]; ldrh r3,[r6,#2]; ldrh r12,[r6,#-2];
        subs r0,r0,r2; subs r1,r1,r2; beq ret_lo;
        subs r12,r12,r3; mul r0,r0,r12; udiv r0,r0,r1; add r0,r0,r3; b out;
        ret_lo: mov r0,r3; b out;
        next: adds r5,#1; b scan;
        full: movs r0,#100; b out;
        zero: movs r0,#0; b out;
        invalid: movs r0,#0xff;
        out: pop {{r4-r6,pc}};
    '''

    # diag_pool_mb() -> r0 = total available MiB across active image pools, or 0xFFFFFFFF if none active.
    code['diag_pool_mb'] = f'''
        push {{r4-r6,lr}}; movs r4,#0; movs r5,#0; movs r6,#0;
        pm_lp: cmp r4,#{IMAGE_POOL_COUNT}; bhs pm_done;
        mov r0,r4; {n(IMAGE_POOL_INACTIVE)} cmp r0,#0; bne pm_next;
        adds r6,#1;
        mov r0,r4; mov.w r1,#0x100000; {n(IMAGE_POOL_AVAIL)}
        add r5,r5,r0;
        pm_next: adds r4,#1; b pm_lp;
        pm_done: cmp r6,#0; beq pm_none;
        mov r0,r5; pop {{r4-r6,pc}};
        pm_none: mvn r0,#0; pop {{r4-r6,pc}};
    '''

    # diag_fmt_val(r0=row_idx, r1=buf, r2=state) -> r0 = 1 if ASCII written to buf, else 0.
    code['diag_fmt_val'] = f'''
        push {{r4-r8,lr}}; mov r4,r0; mov r5,r1; mov r6,r2;
        cmp r4,#{ROW_BATTERY}; beq fmt_bat;
        cmp r4,#{ROW_FOCAL}; beq fmt_focal;
        cmp r4,#{ROW_TEMP}; beq fmt_temp;
        cmp r4,#{ROW_UPTIME}; beq fmt_uptime;
        cmp r4,#{ROW_POOL}; beq fmt_pool;
        cmp r4,#{ROW_UI_STATE}; beq fmt_ui;
        cmp r4,#{ROW_LOG_EXPORT}; beq fmt_log;
        movs r0,#0; b out;

        fmt_bat:
        {c('r0', BATTERY_MV)} ldr r7,[r0];
        mov r0,r7; {call('diag_bat_pct')} mov r8,r0;
        cmp r8,#100; bhi put_dash;
        mov r0,r5; mov r1,r7; {call('diag_u32')}
        {c('r1', data['mv_unit'])} {call('diag_str')}
        mov r1,r8; {call('diag_u32')}
        movs r1,#37; strb r1,[r0],#1; movs r1,#0; strb r1,[r0];
        movs r0,#1; b out;

        fmt_focal:
        {c('r0', FOCAL_TENTHS)} ldr r7,[r0]; cmp r7,#0; beq put_dash;
        movs r2,#10; udiv r8,r7,r2; mls r7,r8,r2,r7;
        mov r0,r5; mov r1,r8; {call('diag_u32')}
        cmp r7,#0; beq focal_unit;
        movs r1,#46; strb r1,[r0],#1; adds r1,r7,#48; strb r1,[r0],#1;
        focal_unit: {c('r1', data['mm_unit'])} {call('diag_str')}
        movs r0,#1; b out;

        fmt_temp:
        mov r0,r5; {c('r1', data['sz_pfx'])} {call('diag_str')}
        {c('r2', TEMP_SZ)} ldrh r1,[r2]; {call('diag_u32')}
        {c('r1', data['m_pfx'])} {call('diag_str')}
        {c('r2', TEMP_MAIN)} ldrh r1,[r2]; {call('diag_u32')}
        {c('r1', data['w_pfx'])} {call('diag_str')}
        {c('r2', TEMP_WIFI)} ldrh r1,[r2]; {call('diag_u32')}
        movs r0,#1; b out;

        fmt_uptime:
        {c('r0', MS_CLOCK)} ldr r7,[r0];
        {c('r2', 1000)} udiv r7,r7,r2;
        {c('r2', 3600)} udiv r8,r7,r2; mls r7,r8,r2,r7;
        movs r2,#60; udiv r3,r7,r2; mls r7,r3,r2,r7;
        mov r0,r5; mov r1,r8; bl put_2d;
        movs r1,#58; strb r1,[r0],#1;
        mov r1,r3; bl put_2d;
        movs r1,#58; strb r1,[r0],#1;
        mov r1,r7; bl put_2d;
        movs r1,#0; strb r1,[r0];
        movs r0,#1; b out;

        put_2d:
        push {{r2,r3,lr}};
        cmp r1,#10; bhs p2_ge10;
        movs r2,#48; strb r2,[r0],#1;
        p2_ge10: {call('diag_u32')} pop {{r2,r3,pc}};

        fmt_pool:
        {call('diag_pool_mb')} cmn r0,#1; beq ret_trans;
        mov r1,r0; mov r0,r5; {call('diag_u32')}
        {c('r1', data['mb_unit'])} {call('diag_str')}
        movs r0,#1; b out;

        fmt_ui:
        mov r0,r5; {c('r1', data['v_pfx'])} {call('diag_str')}
        {c('r2', VIEW_KIND)} ldrb r1,[r2]; {call('diag_u32')}
        {c('r1', data['p_pfx'])} {call('diag_str')}
        {c('r2', UI_PHASE)} ldrb r1,[r2]; {call('diag_u32')}
        {c('r1', data['t_pfx'])} {call('diag_str')}
        {c('r2', DRAW_TARGET)} ldrb r1,[r2]; {call('diag_u32')}
        movs r0,#1; b out;

        fmt_log:
        cmp r6,#0; beq ret_trans;
        {c('r1', diag_offset)} add r7,r6,r1;
        ldr r0,[r7,#{DIAG_LAST_STATUS}]; cmp r0,#1; bne ret_trans;
        mov r0,r5; {c('r1', data['ok_pfx'])} {call('diag_str')}
        ldr r1,[r7,#{DIAG_COUNT}]; {call('diag_u32')}
        movs r0,#1; b out;

        put_dash:
        mov r0,r5; {c('r1', data['dash'])} {call('diag_str')}
        movs r0,#1; b out;

        ret_trans:
        movs r0,#0;
        out: pop {{r4-r8,pc}};
    '''

    # diag_put(r0=buf, r1=len, r2=path, r3=fallback path) -> r0 = 1 once the whole file is
    # written and closed, else 0. sp+0..47 is the FS object, sp+48 the written count.
    code['diag_put'] = f'''
        push {{r4-r8,lr}}; sub sp,#56; mov r6,r0; mov r7,r1; mov r4,r2; mov r5,r3;
        bl open_new; beq opened; mov r4,r5; bl open_new; bne failed;
        opened:
        mov r0,r6; mov r1,r7; {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[sp,#48];
        ldr r0,[sp,#8]; mov r1,r6; mov r2,r7; add r3,sp,#48; {n(FD_WRITE)}
        mov r4,r0; ldr r5,[sp,#48];
        mov r0,sp; {n(CLOSE)}
        {c('r1', SUCCESS)} cmp r0,r1; bne failed;
        cmp r4,#0; bne failed; cmp r5,r7; bne failed;
        movs r0,#1; b out;
        failed: movs r0,#0;
        out: add sp,#56; pop {{r4-r8,pc}};

        open_new:
        mov r8,lr; mov r0,sp; movs r1,#48; {n(MEMSET)}
        mvn r0,#0; str r0,[sp,#8]; mov r0,sp; mov r1,r4; {n(SET_PATH)}
        mov r0,sp; {c('r1', CREATE)} movs r2,#0; {n(OPEN)}
        {c('r1', SUCCESS)} cmp r0,r1; beq on_ret;
        ldr r0,[sp,#8]; cmp r0,#0; blt on_fail; {n(FD_CLOSE)}
        on_fail: movs r0,#1; cmp r0,#0;
        on_ret: bx r8;
    '''

    # diag_exc_export() -> r0 = 0 only if a stock exception record exists and could not be saved.
    code['diag_exc_export'] = f'''
        push {{r4-r6,lr}}; {call('get')} cmp r0,#0; beq done;
        {c('r1', diag_offset)} add r4,r0,r1;
        movs r1,#0; str r1,[r4,#{DIAG_EXC_LEN}];
        {n(EXC_READ)} mov r5,r0; ldrb r1,[r5]; cmp r1,#{EXC_FIRST_BYTE}; bne done;
        mov r6,r5;
        scan: ldrb r1,[r6,#1]!; cmp r1,#0; beq end; cmp r1,#255; bne scan;
        end: subs r1,r6,r5; str r1,[r4,#{DIAG_EXC_LEN}];
        mov r0,r5; {c('r2', data['exc_primary'])} {c('r3', data['exc_fallback'])}
        {call('diag_put')} b ret;
        done: movs r0,#1;
        ret: pop {{r4-r6,pc}};
    '''

    # Snapshot the two contiguous groups of u16 counters on manual export.
    # The key, AF and audio tasks never perform log I/O. G= already names
    # the page of the last error, so the second group has its own HG= key.
    half_stats = ''
    if 'half_af' in f:
        from ..sound.half_press import COUNTERS, GATES, PRESSES, REQUESTS
        half_stats = f'''
            cmp r4,#{TAG_SNAP}; bne stats_done;
            mov r9,r0; {call('get')} mov r1,r0; mov r0,r9;
            cmp r1,#0; beq stats_done;
            ldr r1,[r1,#{HALF_BUFFER}]; cmp r1,#0; beq stats_done;
            ldrh r2,[r1,#{PRESSES}]; ldrh r3,[r1,#{REQUESTS}]; orrs r2,r3; beq stats_done;
            add r10,r1,#{COUNTERS.start}; add r11,r1,#{COUNTERS.stop};
            movs r1,#0; bl group;
            add r11,r10,#{GATES.stop - GATES.start};
            movs r1,#{ord('G')}; bl group; b stats_done;
            group: push {{r4,lr}};
            movs r2,#32; strb r2,[r0],#1;
            movs r2,#{ord('H')}; strb r2,[r0],#1;
            cmp r1,#0; it ne; strbne r1,[r0],#1;
            movs r1,#61;
            stat: strb r1,[r0],#1; ldrh r1,[r10],#2; {call('diag_u32')}
            movs r1,#47; cmp r10,r11; blo stat;
            pop {{r4,pc}};
            stats_done:'''

    # diag_log_write(r0=tag_code 0..4) -> r0 = 1 on full write & close, else 0.
    #   sp+0..47:   FS object (48 bytes)
    #   sp+48..51:  bytes read / written out word
    #   sp+56..end: formatted ASCII line (H= and HG= add up to 95 bytes)
    # append (local): r8 = line, r9 = length; leaves the bytes now in the buffer in r7.
    frame = 316 if half_stats else 208
    code['diag_log_write'] = f'''
        push {{r4-r11,lr}}; sub sp,#{frame}; mov r4,r0;
        cmp r4,#4; it hi; movhi r4,#0;
        {call('get')} cmp r0,#0; beq fail_unlocked;
        {c('r1', diag_offset)} add r5,r0,r1;
        mov r0,r5; movs r1,#0; movs r2,#1; {call('cas')} cmp r0,#1; bne fail_unlocked;
        add r6,r5,#{DIAG_HEADER_BYTES};

        ldr r0,[r5,#{DIAG_LOADED}]; cmp r0,#1; beq fmt_line;
        movs r0,#1; str r0,[r5,#{DIAG_LOADED}];
        movs r0,#0; str r0,[r5,#{DIAG_BUF_LEN}];
        {c('r7', data['log_primary'])} bl load_existing;
        cmp r0,#1; beq new_session;
        {c('r7', data['log_fallback'])} bl load_existing;
        new_session: {c('r8', data['session'])} mov r9,#{data['session_len']}; bl append;
        b fmt_line;

        load_existing:
        push {{r4-r6,lr}};
        add r0,sp,#16; movs r1,#48; {n(MEMSET)}
        mvn r0,#0; str r0,[sp,#24];
        add r0,sp,#16; mov r1,r7; {n(SET_PATH)}
        add r0,sp,#16; movs r1,#0; movs r2,#0; {n(OPEN)}
        {c('r1', SUCCESS)} cmp r0,r1; bne le_open_fail;
        mov r0,r6; {c('r1', DIAG_LOG_BUF_BYTES)} {n(CACHE_CLEAN_INVALIDATE)}
        movs r4,#0;
        le_loop: {c('r2', DIAG_LOG_BUF_BYTES)} subs r2,r2,r4; beq le_done;
        movs r0,#0; str r0,[sp,#64];
        add r0,sp,#16; add r1,r6,r4; add r3,sp,#64; {n(READ)}
        {c('r1', SUCCESS)} cmp r0,r1; bne le_close_fail;
        ldr r0,[sp,#64]; cmp r0,#0; beq le_done;
        add r4,r4,r0; b le_loop;
        le_done: add r0,sp,#16; {n(CLOSE)}
        mov r0,r6; {c('r1', DIAG_LOG_BUF_BYTES)} {n(CACHE_CLEAN_INVALIDATE)}
        str r4,[r5,#{DIAG_BUF_LEN}];
        movs r0,#1; pop {{r4-r6,pc}};
        le_close_fail: add r0,sp,#16; {n(CLOSE)} movs r0,#0; pop {{r4-r6,pc}};
        le_open_fail: ldr r0,[sp,#24]; cmp r0,#0; blt le_ret0; {n(FD_CLOSE)}
        le_ret0: movs r0,#0; pop {{r4-r6,pc}};

        fmt_line:
        add r8,sp,#56; mov r0,r8;
        movs r1,#91; strb r1,[r0],#1;
        {c('r2', MS_CLOCK)} ldr r7,[r2];
        {c('r2', 1000)} udiv r7,r7,r2;
        {c('r2', 3600)} udiv r9,r7,r2; mls r7,r9,r2,r7;
        movs r2,#60; udiv r10,r7,r2; mls r7,r10,r2,r7;
        mov r1,r9; bl lw_2d; movs r1,#58; strb r1,[r0],#1;
        mov r1,r10; bl lw_2d; movs r1,#58; strb r1,[r0],#1;
        mov r1,r7; bl lw_2d;
        movs r1,#93; strb r1,[r0],#1; movs r1,#32; strb r1,[r0],#1;
        {c('r2', data['tag_table'])} ldr r1,[r2,r4,lsl #2]; {call('diag_str')}

        {c('r1', data['log_c'])} {call('diag_str')}
        {c('r2', CELL)} ldrh r1,[r2]; bl lw_hex4;

        {c('r1', data['log_b'])} {call('diag_str')}
        {c('r2', BATTERY_MV)} ldr r1,[r2]; {call('diag_u32')}
        {c('r1', data['mv_only'])} {call('diag_str')}

        {c('r1', data['log_f'])} {call('diag_str')}
        {c('r2', FOCAL_TENTHS)} ldr r7,[r2];
        movs r2,#10; udiv r9,r7,r2; mls r7,r9,r2,r7;
        mov r1,r9; {call('diag_u32')}
        movs r1,#46; strb r1,[r0],#1; adds r1,r7,#48; strb r1,[r0],#1;

        {c('r1', data['log_t'])} {call('diag_str')}
        {c('r2', TEMP_SZ)} ldrh r1,[r2]; {call('diag_u32')}
        movs r1,#47; strb r1,[r0],#1;
        {c('r2', TEMP_MAIN)} ldrh r1,[r2]; {call('diag_u32')}
        movs r1,#47; strb r1,[r0],#1;
        {c('r2', TEMP_WIFI)} ldrh r1,[r2]; {call('diag_u32')}

        {c('r1', data['log_p'])} {call('diag_str')}
        mov r9,r0; {call('diag_pool_mb')} cmn r0,#1; it eq; moveq r0,#0;
        mov r1,r0; mov r0,r9; {call('diag_u32')}
        movs r1,#77; strb r1,[r0],#1;

        {c('r1', data['log_u'])} {call('diag_str')}
        {c('r2', VIEW_KIND)} ldrb r1,[r2]; {call('diag_u32')}
        movs r1,#47; strb r1,[r0],#1;
        {c('r2', UI_PHASE)} ldrb r1,[r2]; {call('diag_u32')}
        movs r1,#47; strb r1,[r0],#1;
        {c('r2', DRAW_TARGET)} ldrb r1,[r2]; {call('diag_u32')}

        {c('r1', data['log_e'])} {call('diag_str')}
        ldr r1,[r5,#{DIAG_ERR_COUNT}]; {call('diag_u32')}
        ldr r1,[r5,#{DIAG_ERR_COUNT}]; cmp r1,#0; beq no_error;
        {c('r1', data['log_r'])} {call('diag_str')}
        ldr r1,[r5,#{DIAG_ERR_CODE}]; {call('diag_u32')}
        {c('r1', data['log_g'])} {call('diag_str')}
        ldr r1,[r5,#{DIAG_ERR_PAGE}]; {call('diag_u32')}
        no_error: ldr r7,[r5,#{DIAG_EXC_LEN}]; cmp r7,#0; beq no_record;
        {c('r1', data['log_x'])} {call('diag_str')}
        mov r1,r7; {call('diag_u32')}
        no_record: {half_stats}
        {c('r1', data['crlf'])} {call('diag_str')}
        sub r9,r0,r8; bl append; b flush;

        append:
        ldr r7,[r5,#{DIAG_BUF_LEN}];
        {c('r2', DIAG_LOG_BUF_BYTES)}
        add r3,r7,r9; cmp r3,r2; bls do_append;
        sub r10,r3,r2;
        trim_scan: cmp r10,r7; bhs reset_buf;
        ldrb r0,[r6,r10]; adds r10,#1; cmp r0,#10; bne trim_scan;
        subs r7,r7,r10;
        movs r0,#0;
        trim_cp: cmp r0,r7; bhs do_append;
        ldrb r1,[r6,r10]; strb r1,[r6,r0]; adds r0,#1; adds r10,#1; b trim_cp;
        reset_buf: movs r7,#0;

        do_append:
        movs r0,#0; add r1,r6,r7;
        app_cp: cmp r0,r9; bhs app_done;
        ldrb r2,[r8,r0]; strb r2,[r1,r0]; adds r0,#1; b app_cp;
        app_done:
        add r7,r7,r9; str r7,[r5,#{DIAG_BUF_LEN}]; bx lr;

        flush:
        mov r0,r6; mov r1,r7; {c('r2', data['log_primary'])} {c('r3', data['log_fallback'])}
        {call('diag_put')} cmp r0,#1; bne w_fail;
        ldr r0,[r5,#{DIAG_COUNT}]; adds r0,#1; str r0,[r5,#{DIAG_COUNT}];
        movs r0,#1; str r0,[r5,#{DIAG_LAST_STATUS}];
        {c('r1', MS_CLOCK)} ldr r1,[r1]; str r1,[r5,#{DIAG_LAST_MS}];
        movs r0,#1; b unlock;

        w_fail: movs r0,#2; str r0,[r5,#{DIAG_LAST_STATUS}]; movs r0,#0;
        unlock: movs r1,#0; dmb ish; str r1,[r5,#{DIAG_LOCK}];
        b out;

        lw_2d:
        push {{r2,r3,lr}};
        cmp r1,#10; bhs lw2_ge;
        movs r2,#48; strb r2,[r0],#1;
        lw2_ge: {call('diag_u32')} pop {{r2,r3,pc}};

        lw_hex4:
        push {{r2-r4,lr}}; movs r2,#12;
        hex_lp: lsr r3,r1,r2; and r3,r3,#15;
        cmp r3,#10; ite lo; addlo r3,#48; addhs r3,#55;
        strb r3,[r0],#1; subs r2,#4; bge hex_lp;
        movs r3,#0; strb r3,[r0]; pop {{r2-r4,pc}};

        fail_unlocked: movs r0,#0;
        out: add sp,#{frame}; pop {{r4-r11,pc}};
    '''

    # diag_restore(): read DIAG_AUTO from WL.CFG; never perform SD write / pool scan during boot ensure().
    code['diag_restore'] = f'''
        push {{r4,lr}}; sub sp,#16;
        {call('get')} cmp r0,#0; beq done;
        {c('r1', diag_offset)} add r4,r0,r1;
        {c('r0', DIAG_CFG_TAG)} mov r1,sp; {call('cfg_read')}
        cmp r0,#1; bne done;
        ldr r0,[sp]; cmp r0,#1; it hi; movhi r0,#0;
        str r0,[r4,#{DIAG_AUTO}];
        done: add sp,#16; pop {{r4,pc}};
    '''

    # diag_tick(): if DIAG_AUTO == 1 and >= 30s elapsed, write a TICK log record.
    code['diag_tick'] = f'''
        push {{r4,lr}};
        {call('get')} cmp r0,#0; beq done;
        {c('r1', diag_offset)} add r4,r0,r1;
        ldr r0,[r4,#{DIAG_AUTO}]; cmp r0,#1; bne done;
        {c('r1', MS_CLOCK)} ldr r1,[r1];
        ldr r2,[r4,#{DIAG_LAST_MS}]; subs r1,r1,r2;
        {c('r2', DIAG_TICK_INTERVAL_MS)} cmp r1,r2; blo done;
        movs r0,#{TAG_TICK}; {call('diag_log_write')}
        done: pop {{r4,pc}};
    '''

    # diag_on_error(r0=page): count the error, keep its code and page for every later line, and
    # immediately flush an ERR log line if DIAG_AUTO == 1.
    code['diag_on_error'] = f'''
        push {{r4,r5,r6,lr}}; ldrh r5,[r0,#2];
        {call('get')} cmp r0,#0; beq done;
        {c('r1', diag_offset)} add r4,r0,r1;
        ldr r1,[r0,#{RESULT}]; str r1,[r4,#{DIAG_ERR_CODE}]; str r5,[r4,#{DIAG_ERR_PAGE}];
        ldr r0,[r4,#{DIAG_ERR_COUNT}]; adds r0,#1; str r0,[r4,#{DIAG_ERR_COUNT}];
        ldr r0,[r4,#{DIAG_AUTO}]; cmp r0,#1; bne done;
        movs r0,#{TAG_ERR}; {call('diag_log_write')}
        done: pop {{r4,r5,r6,pc}};
    '''

    # status_rows(r0=page_or_0): write the 8 visible rows starting at first_visible_row (page+24)
    # into the 8-slot screen ring (STATUS_SCREEN_LABELS / STATUS_SCREEN_VALUES).
    card_val_asm = (
        f"{c('r0', CELL)} ldrh r1,[r0]; movw r2,#{CARD_LOADED}; cmp r1,r2; beq sr_card_ok;"
        f"{c('r0', s['check'])} b sr_put_val; sr_card_ok: {c('r0', s['loaded'])} b sr_put_val;"
        if card else f"{c('r0', s['built_in'])} b sr_put_val;"
    )
    ver_val_asm = (
        f"{n(status['banner_debug']['text'])} b sr_put_val;"
        if status.get('banner_debug') else f"{c('r0', s['version_value'])} b sr_put_val;"
    )
    code['status_rows'] = f'''
        push {{r4-r10,lr}}; sub sp,#64;
        movs r4,#0; cmp r0,#0; beq sr_have_first;
        ldrh r4,[r0,#24];
        sr_have_first:
        {call('get')} mov r5,r0;
        movs r6,#0;
        sr_loop: cmp r6,#{MAX_ROWS}; bhs sr_done;
        add r7,r4,r6; cmp r7,#{ROW_COUNT}; bhs sr_done;
        and r8,r7,#7;
        {c('r2', screen_slots_addr)}
        ldrh r9,[r2,r8,lsl #1];
        adds r2,#16; ldrh r10,[r2,r8,lsl #1];
        {c('r2', label_table)} ldr r0,[r2,r7,lsl #2];
        mov r1,r9; movs r2,#0; {call('text')}

        cmp r7,#{ROW_CARD}; beq sr_card;
        cmp r7,#{ROW_VERSION}; beq sr_ver;
        cmp r7,#{ROW_FEATURES}; beq sr_feat;
        cmp r7,#{ROW_SETTINGS}; beq sr_set;
        cmp r7,#{ROW_LOG_AUTO}; beq sr_auto;
        cmp r7,#{ROW_HOST}; beq sr_host;
        cmp r7,#{ROW_COPYRIGHT}; beq sr_copy;
        cmp r7,#{ROW_PROJECT}; beq sr_proj;
        cmp r7,#{ROW_GITHUB}; beq sr_git;

        mov r0,r7; mov r1,sp; mov r2,r5; {call('diag_fmt_val')}
        cmp r0,#1; bne sr_dyn_trans;
        mov r0,sp; mov r1,r10; movs r2,#0; {call('text_ascii')} b sr_next;

        sr_dyn_trans:
        cmp r7,#{ROW_POOL}; bne sr_log_trans;
        {c('r0', s['inactive'])} b sr_put_val;
        sr_log_trans:
        {c('r0', s['ready'])} cmp r5,#0; beq sr_put_val;
        {c('r1', diag_offset)} add r1,r5,r1; ldr r1,[r1,#{DIAG_LAST_STATUS}];
        cmp r1,#2; bne sr_put_val;
        {c('r0', s['failed'])} b sr_put_val;

        sr_card: {card_val_asm}
        sr_ver: {ver_val_asm}
        sr_feat: {c('r0', s['features_value'])} b sr_put_val;
        sr_set:
        {c('r0', s['saved'])} cmp r5,#0; beq sr_put_val;
        {c('r1', status['flag_offset'])} ldr r1,[r5,r1]; cmp r1,#0; beq sr_put_val;
        {c('r0', s['not_saved'])} b sr_put_val;
        sr_auto:
        {c('r0', s['off'])} cmp r5,#0; beq sr_put_val;
        {c('r1', diag_offset)} add r1,r5,r1; ldr r1,[r1,#{DIAG_AUTO}]; cmp r1,#1; bne sr_put_val;
        {c('r0', s['on'])} b sr_put_val;
        sr_host: {c('r0', s['host_value'])} b sr_put_val;
        sr_copy: {c('r0', s['copyright_value'])} b sr_put_val;
        sr_proj: {c('r0', s['project_value'])} b sr_put_val;
        sr_git: {c('r0', s['github_value'])} b sr_put_val;

        sr_put_val:
        mov r1,r10; movs r2,#0; {call('text')}
        sr_next: adds r6,#1; b sr_loop;
        sr_done: movs r0,#0; add sp,#64; pop {{r4-r10,pc}};
    '''

    # status_action(r0=page, r1=event): OK on Export log or Auto log.
    code['status_action'] = f'''
        push {{r4-r7,lr}}; sub sp,#16; mov r4,r0;
        {call('get')} mov r5,r0; cmp r5,#0; beq sa_done;
        ldrh r6,[r4,#22]; ldrh r0,[r4,#24]; add r6,r6,r0;
        cmp r6,#{ROW_LOG_EXPORT}; beq sa_export;
        cmp r6,#{ROW_LOG_AUTO}; beq sa_auto;
        b sa_done;

        sa_export:
        {call('diag_exc_export')} mov r7,r0;
        movs r0,#{TAG_SNAP}; {call('diag_log_write')}
        cmp r7,#0; bne sa_redraw;
        {c('r1', diag_offset)} add r1,r5,r1; movs r0,#2; str r0,[r1,#{DIAG_LAST_STATUS}];
        b sa_redraw;

        sa_auto:
        {c('r1', diag_offset)} add r7,r5,r1;
        ldr r0,[r7,#{DIAG_AUTO}]; eors r0,r0,#1; str r0,[r7,#{DIAG_AUTO}];
        str r0,[sp]; movs r1,#0; str r1,[sp,#4]; str r1,[sp,#8]; str r1,[sp,#12];
        {c('r0', DIAG_CFG_TAG)} mov r1,sp; {call('cfg_write')}
        cmp r0,#1; beq sa_saved;
        movs r0,#8; str r0,[r5,#{RESULT}];
        mov r0,r4; {call('show_error')} b sa_done;
        sa_saved:
        ldr r0,[r7,#{DIAG_AUTO}]; cmp r0,#1; ite eq; moveq r0,#{TAG_START}; movne r0,#{TAG_STOP};
        {call('diag_log_write')}

        sa_redraw:
        mov r0,r4; {call('status_rows')}
        movs r0,#2; {c('r1', STATUS_INDEX)} {n(0x1045f732)}
        ldr r0,[r4,#40]; ldr r0,[r0,#12]; movs r1,#28; mla r0,r6,r1,r0; ldr r1,[r0,#24];
        mov r0,r4; {n(0x1045d54c)}
        sa_done: movs r0,#0; add sp,#16; pop {{r4-r7,pc}};
    '''

    return code
