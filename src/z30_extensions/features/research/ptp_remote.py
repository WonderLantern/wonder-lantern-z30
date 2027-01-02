# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""USB/Wi-Fi PTP command 0x9FFC RemoteInput(seq, action_id): menu remote control.

Intended as a standalone hot-loadable TEST.PAT (loaded via resident 0x9FF9
LoadPatch without modifying WL.PATCH or the resident firmware). Chains onto
DEBUG_STATE_CELL + 0x60 so it can coexist with Core API (0x9FFA) and ReadNamed
(0x9FFB).

Implemented restrictions:
  - Gated by A:\\Z30\\WL.DEV on the SD card (returns 0x2002 when absent).
  - Restricts direct action IDs to 18 body inputs (D-pad, OK, Back/i, Menu,
    Main/Sub Dials, DISP, Playback, Delete, Zoom +/-, AE-L/AF-L, ISO);
    shutter and movie switches are not in the 0x9FFC action table (still
    capture and movie recording use stock PTP opcodes 0x9207/0x9205/0x920A/0x920B).
    (Note: sending OK in a destructive menu context is still controlled by
    the caller.)
  - Sequence deduplication: repeating the last non-zero `seq` skips injection
    and returns result=2 so retries do not re-trigger the same step.
  - Button actions attempt a Press + Release pair through stock 0x102F0D14,
    0x102F1844, and UI wakeup 0x1046283C / 0x10462894(handle, 2), returning a
    bitmask (`synth_bits`: bit 0 = press/dial, bit 1 = release) so callers can
    detect incomplete delivery.
  - On reboot, the in-RAM module is cleared automatically; A:\\Z30\\TEST.PAT
    remains on the SD card until overwritten or deleted, and is not auto-loaded
    at boot.

Verification status:
  - Offline (Unicorn): all 18 actions verified against stock Z30 C1.20 switch
    table (0x107267CC / 0x1072E3B0 ID_SW table), decoder (0x102F0E38), and UI
    event table (0x1073B400).
  - Hardware (Z30 C1.20, Resident Loader 2.5): hot-load, MENU toggle, D-pad
    navigation, i-menu, DISP cycle, Zoom +/-, ISO double-tap Auto-ISO toggle,
    0x9207 capture, and 0x101B media pull verified via macOS USB.
"""

import struct

from ...assembly import assemble, constant as c, invoke as n
from ... import card
from ..card import debug_ptp as px, loader as cl

OP_SOFT_REBOOT = 0x9FF0
OP_REMOTE_INPUT = 0x9FFC
OP_SET_REMOTE_MODE = 0x9FFE
OP_REMOTE_TOUCH = 0x9FFF

# Stock Z30 C1.20 clean soft-reboot (volatile DDR RAM wake-up + BSShutdown, 0 NVRAM writes)
RTC_GET_MS = 0x10222042
WAKE_RAM_STRUCT = 0xC23A51E8  # +0x04: u8 enable, +0x20: u64 wake_ms
SHUTDOWN_DISPATCH = 0x1028EB6C  # dispatches event 0x05030002 to Sysc BootShutDown
REBOOT_MIN_SEC = 8
REBOOT_DEFAULT_SEC = 8
REBOOT_MAX_SEC = 30

# Stock Z30 C1.20 remote live-view mode flag & enter handler
REMOTE_SET = 0x10306A60  # (value): [0xC18CA824+0x14] = value
REMOTE_ENTER = 0x103924F6  # stock connection-kind-3 handler: set-up calls, then REMOTE_SET(1)

# Stock Z30 C1.20 touch queue push (mutex-protected, paired with UI_WAKE_HANDLE/SET)
TOUCH_PUSH = 0x102F0A36
TOUCH_PACKET_BYTES = 60
UI_WIDTH = 720
UI_HEIGHT = 480

# Stock Z30 C1.20 input ring & injection entry points
INPUT_RING_ADDR = 0xC2008EA0
INPUT_RING_IDX_ADDR = 0xC182004C
INPUT_RING_STRIDE = 0x190
INPUT_COPY_BYTES = 0x18C
DEFAULT_SOURCE = 0xC1818814
DEFAULT_HOLD_G0 = 0x00000200
INPUT_PUSH = 0x102F0D14
INPUT_NOTIFY = 0x102F1844
UI_WAKE_HANDLE = 0x1046283C
UI_WAKE_SET = 0x10462894
UI_WAKE_BIT = 2

KIND_BUTTON = 0
KIND_DIAL = 1

# Whitelisted navigation actions:
#   action_id (1-based) -> (name, kind, msg_offset, mask_or_delta, stock_action_code)
ACTIONS = (
    ('up', KIND_BUTTON, 0x04, 0x00000020, 0x04),
    ('down', KIND_BUTTON, 0x04, 0x00000010, 0x05),
    ('left', KIND_BUTTON, 0x04, 0x00000040, 0x03),
    ('right', KIND_BUTTON, 0x04, 0x00000080, 0x02),
    ('ok', KIND_BUTTON, 0x18, 0x00000001, 0x1B),
    ('back', KIND_BUTTON, 0x18, 0x00000400, 0x1F),
    ('menu', KIND_BUTTON, 0x18, 0x00008000, 0x1C),
    ('main_left', KIND_DIAL, 0x54, 0xFFFFFFFF, 0x45),
    ('main_right', KIND_DIAL, 0x54, 0x00000001, 0x46),
    ('sub_left', KIND_DIAL, 0x58, 0xFFFFFFFF, 0x47),
    ('sub_right', KIND_DIAL, 0x58, 0x00000001, 0x48),
    ('disp', KIND_BUTTON, 0x2C, 0x00100000, 0x29),
    ('playback', KIND_BUTTON, 0x18, 0x00000002, 0x1A),
    ('delete', KIND_BUTTON, 0x18, 0x00004000, 0x1D),
    ('zoom_in', KIND_BUTTON, 0x18, 0x00000008, 0x18),
    ('zoom_out', KIND_BUTTON, 0x18, 0x00000004, 0x19),
    ('ae_l', KIND_BUTTON, 0x04, 0x00002000, 0x0D),
    ('iso', KIND_BUTTON, 0x18, 0x20000000, 0x22),
)

ACTION_IDS = {name: idx + 1 for idx, (name, *_rest) in enumerate(ACTIONS)}

# RemoteInput(0, 0) is a read-only ABI query. Bump on incompatible changes
# to the key map, touch, reboot or other bundled remote operations.
REMOTE_MAGIC = 0x5A33524D
REMOTE_ABI = 1

RESULT_APPLIED = 1
RESULT_DUPLICATE = 2

SIZES = dict(
    idle=8,
    handler=160,
    install=96,
    check_dev=128,
    remote_input=704,
    set_remote_mode=112,
    remote_touch=320,
    soft_reboot=192,
)


def add(plan):
    """Install 0x9FFC RemoteInput into a card patch plan (0 ROM edits)."""
    dev_path_addr = plan.alloc(px.DEV_PATH)
    action_tbl = plan.alloc(
        b''.join(struct.pack('<3I', kind, offset, value) for _name, kind, offset, value, _act in ACTIONS)
    )
    # Runtime cells in tail: [0]=prev_ext_handler, [4]=last_seq, [8]=last_touch_seq
    rt_cells = plan.alloc(bytes(12))
    msg_buf = plan.alloc(bytes(INPUT_RING_STRIDE))
    touch_buf = plan.alloc(bytes(64))
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}

    record = plan.alloc(
        struct.pack(
            '<7I',
            OP_REMOTE_INPUT,
            1,
            0,
            0,
            f['remote_input'] | 1,
            f['idle'] | 1,
            f['idle'] | 1,
        )
    )
    remote_mode_record = plan.alloc(
        struct.pack(
            '<7I',
            OP_SET_REMOTE_MODE,
            1,
            0,
            0,
            f['set_remote_mode'] | 1,
            f['idle'] | 1,
            f['idle'] | 1,
        )
    )
    touch_record = plan.alloc(
        struct.pack(
            '<7I',
            OP_REMOTE_TOUCH,
            1,
            0,
            0,
            f['remote_touch'] | 1,
            f['idle'] | 1,
            f['idle'] | 1,
        )
    )
    reboot_record = plan.alloc(
        struct.pack(
            '<7I',
            OP_SOFT_REBOOT,
            1,
            0,
            0,
            f['soft_reboot'] | 1,
            f['idle'] | 1,
            f['idle'] | 1,
        )
    )
    fallback_state = plan.alloc(
        bytes(px.S_EXT_HANDLER) + struct.pack('<I', f['handler'] | 1) + bytes(px.STATE_BYTES - px.S_EXT_HANDLER - 4)
    )

    codes = {}
    codes['idle'] = 'movs r0,#0; bx lr;'

    # ptp_ext_handler(r0 = opcode) -> record* or chains to previous handler
    codes['handler'] = f"""
        movw r1,#{OP_REMOTE_INPUT}; cmp r0,r1; bne h_chk_rm;
        {c('r0', record)} bx lr;
    h_chk_rm:
        movw r1,#{OP_SET_REMOTE_MODE}; cmp r0,r1; bne h_chk_rt;
        {c('r0', remote_mode_record)} bx lr;
    h_chk_rt:
        movw r1,#{OP_REMOTE_TOUCH}; cmp r0,r1; bne h_chk_sr;
        {c('r0', touch_record)} bx lr;
    h_chk_sr:
        movw r1,#{OP_SOFT_REBOOT}; cmp r0,r1; bne h_chain;
        {c('r0', reboot_record)} bx lr;
    h_chain:
        {c('r1', rt_cells)} ldr r2,[r1,#0]; cmp r2,#0; beq h_none;
        bx r2;
    h_none:
        movs r0,#0; bx lr;
    """

    # on_load() -> 1: chain onto DEBUG_STATE_CELL + 0x60 without clobbering existing handlers
    codes['install'] = f"""
        {c('r0', px.DEBUG_STATE_CELL)} ldr r1,[r0]; cmp r1,#0; bne ins_have;
        {c('r1', fallback_state)} str r1,[r0];
        movs r0,#1; bx lr;
    ins_have:
        ldr r2,[r1,#{px.S_EXT_HANDLER}];
        {c('r3', f['handler'] | 1)} cmp r2,r3; beq ins_done;
        {c('r0', rt_cells)} str r2,[r0,#0];
        str r3,[r1,#{px.S_EXT_HANDLER}];
    ins_done:
        movs r0,#1; bx lr;
    """

    # Return r0 = 1 if A:\Z30\WL.DEV exists on the SD card, else 0.
    codes['check_dev'] = f"""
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
    """

    # 0x9FFC RemoteInput(seq, action_id) -> sends 8 bytes {u32 result, u32 synth_bits}
    codes['remote_input'] = f"""
        push {{r4-r10,lr}}; sub sp,#8; mov r4,r1;
        {n(f['check_dev'])} cmp r0,#1; bne ri_denied;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#2; blo ri_bad;
        ldr r5,[r4,#12];
        ldr r6,[r4,#16];
        cmp r6,#0; bne ri_action;
        cmp r5,#0; bne ri_bad;
        {c('r8', REMOTE_MAGIC)} {c('r10', REMOTE_ABI)} b ri_send;
    ri_action:
        subs r0,r6,#1; cmp r0,#{len(ACTIONS)}; bhs ri_bad;

        // Deduplicate non-zero seq so USB retries never double-press OK
        cmp r5,#0; beq ri_do;
        {c('r1', rt_cells)} ldr r2,[r1,#4]; cmp r2,r5; bne ri_do;
        movs r8,#{RESULT_DUPLICATE}; movs r10,#0; b ri_send;

    ri_do:
        // Scan up to 16 slots backward in 0xC2008EA0 for the most recent button/dial packet,
        // skipping empty slots ([0]==0) and TOUCH_PUSH packets ([0]==1, which zero +0x04..+0x18C).
        {c('r0', INPUT_RING_IDX_ADDR)} ldrb r0,[r0];
        movs r3,#16;
        {c('r7', msg_buf)}
        {c('r8', INPUT_RING_ADDR)}
        movw r9,#{INPUT_RING_STRIDE};
    ri_scan:
        subs r0,r0,#1; and r0,r0,#15;
        mul r1,r0,r9; add r1,r8,r1;
        ldr r2,[r1,#0]; cmp r2,#1; bhi ri_found;
        subs r3,r3,#1; bne ri_scan;

        // Ring has only empty or touch slots: zero msg_buf and seed default source/hold.
        mov r0,r7; movw r1,#{INPUT_COPY_BYTES}; {n(cl.MEMSET)}
        {c('r0', DEFAULT_SOURCE)} str r0,[r7,#0];
        movw r0,#{DEFAULT_HOLD_G0}; str r0,[r7,#4];
        b ri_norm;

    ri_found:
        mov r2,r7; movw r3,#{INPUT_COPY_BYTES};
    ri_copy:
        ldr r0,[r1],#4; str r0,[r2],#4; subs r3,r3,#4; bne ri_copy;

    ri_norm:
        // Neutralize all 4 switch groups: prev=down, changed=pressed=released=0
        add r1,r7,#4; movs r2,#4; movs r3,#0;
    ri_gloop:
        ldr r0,[r1,#0]; str r0,[r1,#4];
        str r3,[r1,#8]; str r3,[r1,#12]; str r3,[r1,#16];
        adds r1,r1,#20; subs r2,r2,#1; bne ri_gloop;
        // Clear dial delta words (+0x54..+0x60)
        str r3,[r7,#0x54]; str r3,[r7,#0x58]; str r3,[r7,#0x5C]; str r3,[r7,#0x60];

        // Look up action table entry (12 bytes each)
        subs r0,r6,#1; movs r1,#12; mul r0,r0,r1;
        {c('r1', action_tbl)} add r1,r1,r0;
        ldr r2,[r1,#0];
        ldr r8,[r1,#4];
        ldr r9,[r1,#8];
        movs r10,#0;
        cmp r2,#{KIND_DIAL}; beq ri_dial;

        // Button tap: Frame 1 = PRESS
        add r3,r7,r8;
        ldr r0,[r3,#0]; bic r0,r0,r9;
        orr r1,r0,r9;
        str r1,[r3,#0];
        str r0,[r3,#4];
        str r9,[r3,#8];
        str r9,[r3,#12];
        movs r2,#0; str r2,[r3,#16];
        mov r0,r7; {n(INPUT_PUSH)} cmp r0,#0; beq ri_rel;
        orr r10,r10,#1;
        mov r0,r7; {n(INPUT_NOTIFY)} cmp r0,#0; beq ri_rel;
        {n(UI_WAKE_HANDLE)} movs r1,#{UI_WAKE_BIT}; {n(UI_WAKE_SET)}

    ri_rel:
        // Button tap: Frame 2 = RELEASE
        add r3,r7,r8;
        ldr r1,[r3,#0]; bic r0,r1,r9;
        str r0,[r3,#0];
        str r1,[r3,#4];
        str r9,[r3,#8];
        movs r2,#0; str r2,[r3,#12];
        str r9,[r3,#16];
        mov r0,r7; {n(INPUT_PUSH)} cmp r0,#0; beq ri_done;
        orr r10,r10,#2;
        mov r0,r7; {n(INPUT_NOTIFY)} cmp r0,#0; beq ri_done;
        {n(UI_WAKE_HANDLE)} movs r1,#{UI_WAKE_BIT}; {n(UI_WAKE_SET)}
        b ri_done;

    ri_dial:
        // Dial step: write +1 or -1 to +0x54 (main) or +0x58 (sub)
        str r9,[r7,r8];
        mov r0,r7; {n(INPUT_PUSH)} cmp r0,#0; beq ri_done;
        orr r10,r10,#1;
        mov r0,r7; {n(INPUT_NOTIFY)} cmp r0,#0; beq ri_done;
        {n(UI_WAKE_HANDLE)} movs r1,#{UI_WAKE_BIT}; {n(UI_WAKE_SET)}

    ri_done:
        {c('r1', rt_cells)} str r5,[r1,#4];
        movs r8,#{RESULT_APPLIED};

    ri_send:
        {n(px.DATA_BUFFER)} mov r6,r0;
        str r8,[r6,#0];
        str r10,[r6,#4];
        mov r0,r6; movs r1,#8; {n(px.CACHE_CLEAN)}
        mov r0,r4; mov r1,r6; movs r2,#8; mvn r3,#0; {n(px.SEND_DATA)}
        movw r1,#{px.OK}; cmp r0,#0; bne ri_resp;
        movw r1,#{px.INCOMPLETE}; b ri_resp;
    ri_denied:
        movw r1,#{px.GENERAL_ERROR}; b ri_resp;
    ri_bad:
        movw r1,#{px.INVALID_PARAMETER};
    ri_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r10,pc}};
    """

    # 0x9FFE SetRemoteMode(mode): 0 clear, 1 flag only, 2 stock enter handler (gated by A:\Z30\WL.DEV)
    codes['set_remote_mode'] = f"""
        push {{r4,lr}}; sub sp,#8; mov r4,r1;
        {n(f['check_dev'])} cmp r0,#1; bne rm_denied;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#1; blo rm_bad;
        ldr r0,[r4,#12]; cmp r0,#2; bhi rm_bad; beq rm_enter;
        {n(REMOTE_SET)} b rm_ok;
    rm_enter:
        {n(REMOTE_ENTER)}
    rm_ok:
        movw r1,#{px.OK}; b rm_resp;
    rm_denied:
        movw r1,#{px.GENERAL_ERROR}; b rm_resp;
    rm_bad:
        movw r1,#{px.INVALID_PARAMETER};
    rm_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4,pc}};
    """

    # 0x9FFF RemoteTouch(seq, packed_xy, contact) -> sends 8 bytes {u32 result, u32 queued}
    # packed_xy = (y << 16) | x, 0 <= x < 720, 0 <= y < 480, contact in {0, 1}.
    codes['remote_touch'] = f"""
        push {{r4-r9,lr}}; sub sp,#12; mov r4,r1;
        {n(f['check_dev'])} cmp r0,#1; bne rt_denied;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#3; blo rt_bad;
        ldr r5,[r4,#12];
        ldr r6,[r4,#16];
        ldr r7,[r4,#20];
        uxth r8,r6;
        lsrs r9,r6,#16;
        movw r0,#{UI_WIDTH}; cmp r8,r0; bhs rt_bad;
        movw r0,#{UI_HEIGHT}; cmp r9,r0; bhs rt_bad;
        cmp r7,#1; bhi rt_bad;

        // Deduplicate non-zero seq
        cmp r5,#0; beq rt_do;
        {c('r1', rt_cells)} ldr r2,[r1,#8]; cmp r2,r5; bne rt_do;
        movs r8,#{RESULT_DUPLICATE}; movs r9,#0; b rt_send;

    rt_do:
        {c('r0', touch_buf)} movs r1,#{TOUCH_PACKET_BYTES}; {n(cl.MEMSET)}
        {c('r6', touch_buf)}
        movs r0,#1; str r0,[r6,#0];
        strb r7,[r6,#8];
        strb r0,[r6,#9];
        strh r8,[r6,#0x12];
        strh r9,[r6,#0x14];
        mov r0,r6; {n(TOUCH_PUSH)} mov r9,r0;
        cmp r0,#0; beq rt_done;
        movs r9,#1;
        {n(UI_WAKE_HANDLE)} movs r1,#{UI_WAKE_BIT}; {n(UI_WAKE_SET)}

    rt_done:
        {c('r1', rt_cells)} str r5,[r1,#8];
        movs r8,#{RESULT_APPLIED};

    rt_send:
        {n(px.DATA_BUFFER)} mov r6,r0;
        str r8,[r6,#0];
        str r9,[r6,#4];
        mov r0,r6; movs r1,#8; {n(px.CACHE_CLEAN)}
        mov r0,r4; mov r1,r6; movs r2,#8; mvn r3,#0; {n(px.SEND_DATA)}
        movw r1,#{px.OK}; cmp r0,#0; bne rt_resp;
        movw r1,#{px.INCOMPLETE}; b rt_resp;
    rt_denied:
        movw r1,#{px.GENERAL_ERROR}; b rt_resp;
    rt_bad:
        movw r1,#{px.INVALID_PARAMETER};
    rt_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
        movs r0,#0; add sp,#12; pop {{r4-r9,pc}};
    """

    # 0x9FF0 SoftReboot(delay_sec): volatile DDR RAM wake alarm + clean stock BSShutdown.
    # Gated by A:\Z30\WL.DEV; delay_sec in [3, 30]; writes zero NVRAM/flash.
    codes['soft_reboot'] = f"""
        push {{r4-r7,lr}}; sub sp,#12; mov r4,r1;
        {n(f['check_dev'])} cmp r0,#1; bne sr_denied;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#1; blo sr_bad;
        ldr r5,[r4,#12];
        cmp r5,#{REBOOT_MIN_SEC}; blo sr_bad;
        cmp r5,#{REBOOT_MAX_SEC}; bhi sr_bad;

        {n(RTC_GET_MS)}
        movw r2,#1000; mul r2,r5,r2;
        adds r0,r0,r2; adc r1,r1,#0;

        {c('r6', WAKE_RAM_STRUCT)}
        str r0,[r6,#0x20];
        str r1,[r6,#0x24];
        movs r2,#1; strb r2,[r6,#4];

        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; movw r1,#{px.OK}; mov r0,r4; {n(px.RESPOND)}
        {n(SHUTDOWN_DISPATCH)}
        movs r0,#0; add sp,#12; pop {{r4-r7,pc}};
    sr_denied:
        movw r1,#{px.GENERAL_ERROR}; b sr_err;
    sr_bad:
        movw r1,#{px.INVALID_PARAMETER};
    sr_err:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
        movs r0,#0; add sp,#12; pop {{r4-r7,pc}};
    """

    for name, src in codes.items():
        clean = '\n'.join(line.split('//', 1)[0].strip() for line in src.splitlines() if line.split('//', 1)[0].strip())
        plan.put(f[name], assemble(clean, f[name], SIZES[name]))

    plan.on_load(f['install'])
    info = dict(
        opcode=hex(OP_REMOTE_INPUT),
        remote_mode_opcode=hex(OP_SET_REMOTE_MODE),
        touch_opcode=hex(OP_REMOTE_TOUCH),
        reboot_opcode=hex(OP_SOFT_REBOOT),
        dev_gate=px.DEV_PATH[:-1].decode(),
        actions={name: idx + 1 for idx, (name, *_r) in enumerate(ACTIONS)},
        rt_cells=hex(rt_cells),
        msg_buf=hex(msg_buf),
        touch_buf=hex(touch_buf),
        record=hex(record),
        remote_mode_record=hex(remote_mode_record),
        touch_record=hex(touch_record),
        reboot_record=hex(reboot_record),
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    plan.features['ptp_remote'] = info
    return info


def minimal_resident(resident_id: int, eg_bytes: bytes):
    """Construct a minimal Resident descriptor for building a remote TEST.PAT.

    Only intended for standalone TEST.PAT builds targeting Resident Loader 2.5+
    when the original EG209020.json build report is unavailable.
    """
    from ..menu import cjk_fonts
    from ...platform.fonts import CJK_FONTS

    return card.Resident(
        identity=resident_id & 0xFFFFFFFF,
        image=eg_bytes,
        symbols={},
        capabilities={
            'format': card.FORMAT,
            'sections': list(card.card_loader.SECTIONS),
            'code': [hex(card.BASE), hex(card.DRAM_END)],
            'ram': [hex(card.RAM_LO), hex(card.RAM_HI)],
            'init_abi': 1,
            'glyphs': {str(f): ''.join(sorted(cjk_fonts.label_chars(f))) for f in CJK_FONTS},
        },
        report={},
    )


def build_patch(source, resident):
    """Build the remote and its volatile menu hook in one TEST.PAT."""
    from . import ptp_menu, ptp_ui_frame

    def combined(plan):
        remote = add(plan)
        ptp_ui_frame.add(plan, remote['functions'])
        ptp_menu.add(plan)

    return card.link_standalone(source, resident, combined, 'ptp_remote', init_count=2)[0]


def build_patch_bytes(eg_bytes: bytes, resident_id: int) -> bytes:
    """Link and pack a standalone TEST.PAT for `resident_id` from decoded EG bytes."""
    resident = minimal_resident(resident_id, eg_bytes)
    return card.pack(build_patch(eg_bytes, resident))
