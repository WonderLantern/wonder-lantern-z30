# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
# Earlier MIT contributions retain their terms (licenses/Wonder-Lantern-Z30-MIT.txt).
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20, one half-press, single frame or three neighboring exposures.

The shared rangefinder owns focus confirmation. A private task follows the task ABI
and five-word request used by research/precapture/jpeg_queue.c. Only the
single-frame path calls the SDK. The triplet uses the existing queue owner.
"""

import struct
from ...assembly import assemble, constant as c, invoke as n
from ..card import ready_banner as ui
from . import mf_rangefinder as mf

# phase (off, wait up, ready, held, outside), OUT sequence, installed, armed_at,
# held_at, OUT point, last SDK result, status, task[16], config[7].
KEYS = 0x101E389C
ATTR = 0x10188776
COUNT = 0x10209F1A
CAP = 0xC18A6FE8
SLOTS = 0xC1885FC8
MODE, DISTANCE = 0xC237C7F9, 0xC2502438
# Queue offsets in research/precapture/jpeg_queue.c (pinned release payload).
QUEUE_REV = 'cb1bb0cbc2621c905623b4b13a40d1d8485d30ed3bb9b67507a453e27039988f'
TRIPLET_TIMEOUT_MS = 5000  # From the first half-press poll, independent of sample freshness.
SINGLE, MECHANICAL, LIMIT, TICKS = 0x1A4, 0x1AC, 0x1C8, 0x1218
# Status values start at 11. Keep the reason after the temporary queue closes.
TRIPLET_STATUS = (
    ('P1 Not live', 'P1 未启动', 'P1 未啟動'),
    ('P2 Epoch', 'P2 批次变化', 'P2 批次變化'),
    ('P3 Decided', 'P3 已触发', 'P3 已觸發'),
    ('P4 Watch', 'P4 未就绪', 'P4 未就緒'),
    ('P5 Drive', 'P5 非单张', 'P5 非單張'),
    ('P6 Shutter', 'P6 非静音', 'P6 非靜音'),
    ('P7 Limit', 'P7 档位变化', 'P7 檔位變化'),
    ('F1 History', 'F1 前帧不足', 'F1 前幀不足'),
    ('F2 No post', 'F2 后帧超时', 'F2 後幀逾時'),
    ('F3 Gap', 'F3 帧间隔', 'F3 幀間隔'),
    ('F4 Expired', 'F4 帧已过期', 'F4 幀已過期'),
    ('Q1 Refused', 'Q1 提交失败', 'Q1 提交失敗'),
    ('Q2 Stop', 'Q2 停止超时', 'Q2 停止逾時'),
    ('Q3 Fault', 'Q3 队列故障', 'Q3 佇列故障'),
    ('Q4 Memory', 'Q4 内存不足', 'Q4 記憶體不足'),
    ('Q5 Slow', 'Q5 快门过慢', 'Q5 快門過慢'),
    ('Q6 Rejected', 'Q6 预拍被拒', 'Q6 預拍被拒'),
    ('F5 No frames', 'F5 无曝光帧', 'F5 無曝光幀'),
)


def prepare(plan):
    state = plan.alloc(struct.pack('<24I7I', *([0] * 24), 1, 32, 16384, 0, 0x542D4C57, 0x504152, 0) + bytes(28))
    # +124 choice, +128 temporary queue, +132 expected epoch, +136 confirmation
    # timestamp, +140 center frame timestamp, +144 poll active, +148 cancelled. Never saved to WL.CFG.
    plan.trap_state = state
    plan.trap_arm = plan.alloc(bytes(384))
    plan.trap_poll = plan.alloc(bytes(2048))
    plan.trap_start3 = plan.alloc(bytes(768))
    plan.trap_submit = plan.alloc(bytes(1280))
    plan.trap_task = plan.alloc(bytes(80))
    plan.trap_callback = plan.alloc(bytes.fromhex('00207047'))  # return 0


def peer_handoff(plan, sizes, apply):
    """A nonzero peer choice cancels the trap before applying its own row.

    The normal image tick retries an unapplied row after the last worker poll
    and temporary queue release. Keep the normal OFF path unconditional.
    """
    if not hasattr(plan, 'trap_arm'):
        return '', '', sizes
    cancel = f'movs r0,#0;{n(plan.trap_arm)}'
    wait = f"""
        {c('r0', plan.trap_state)}dmb ish;ldr r1,[r0,#144];cmp r1,#0;bne done;
        dmb ish;ldr r1,[r0,#128];cmp r1,#0;bne done;
    """
    return cancel, wait, {**sizes, apply: sizes[apply] + 48}


def photo_guard(fail):
    return f"""
        {c('r0', ui.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne {fail};
        {c('r0', ui.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi {fail};
        {c('r0', ui.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne {fail};
        {c('r0', ui.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne {fail};
        {c('r0', MODE)}ldrb r0,[r0];cmp r0,#0;bne {fail};
        {c('r0', DISTANCE)}ldrh r0,[r0];cmp r0,#0;bne {fail};
    """


def install(plan, f):
    state = plan.trap_state
    read = mf.add(plan)
    burst_read, burst_verify, burst_reset = mf.add_precapture(plan, max_gap_ms=150)
    pre = plan.features['jpeg_controller']
    live = plan.features['live_photo']
    if pre['revision'] != QUEUE_REV:
        raise ValueError('Review pre-capture queue layout before enabling MF triplets')
    queue, api = pre['state'], pre['functions']
    info = plan.features['mf_trap'] = dict(
        state=state,
        read=read,
        limits=[1, 3],
        direct_burst=False,
        queue=queue,
        queue_revision=QUEUE_REV,
        controller={
            k: api[k] for k in ('pc_select', 'pc_edge', 'pc_enable', 'pc_status', 'pc_sw2', 'pc_keys', 'pc_poll')
        },
        quality_codes={'NEF': 1, 'JPEG': 3},
        timeout_ms=60000,
        triplet_timeout_ms=TRIPLET_TIMEOUT_MS,
        camera_verified=False,
    )

    def put(name, size, code):
        addr = getattr(plan, 'trap_' + name)
        plan.put(addr, assemble(code, addr, size))
        info[name] = addr

    # r4 = trap state. The caller reserves a separate sample on its stack.
    # Re-reading the same CONFIRMED cycle is OK here: this is a final veto,
    # never a second vote. BUSY leaves the previous phase untouched.
    def recheck(offset, busy, lost, cancel):
        return f"""
            add r0,sp,#{offset};{n(read if offset else burst_verify)}
            cmp r0,#{mf.BUSY};beq {busy};
            cmp r0,#{mf.CONFIRMED};bne {lost};
            ldr r0,[sp,#{offset + mf.GRADE}];cmp r0,#1;bhi {lost};
            ldr r0,[sp,#{offset + mf.XY}];ldr r1,[r4,#20];cmp r0,r1;bne {lost};
            ldr r0,[sp,#{offset + mf.SEQ}];cmp r0,#0;beq {lost};
            ldr r1,[r4,#4];cmp r0,r1;beq {lost};
            {n(KEYS)}ldr r0,[r0,#4];and r0,r0,#0xc0000000;cmp r0,#0x80000000;bne {cancel};
            ldr r0,[r4,#148];cmp r0,#0;bne {cancel};
        """

    # Create only on explicit ON. A failed RTOS creation is never retried.
    put(
        'arm',
        384,
        f"""
        push {{r4,lr}};{c('r4', state)}
        movs r1,#1;str r1,[r4,#148];dmb ish;movs r1,#0;str r1,[r4];dmb ish;
        str r1,[r4,#28];cmp r0,#0;beq done;cmp r0,#2;bhi done;
        str r0,[r4,#124];movs r1,#1;str r1,[r4,#28];
        ldr r1,[r4,#144];cmp r1,#0;bne done;
        ldr r1,[r4,#128];cmp r1,#0;bne done;
        ldr r0,[r4,#8];cmp r0,#2;beq ready;cmp r0,#0;bne done;
        movs r0,#1;str r0,[r4,#8];
        add r0,r4,#32;{c('r1', plan.trap_task | 1)}add r2,r4,#96;{n(0x10219876)}
        cmp r0,#0;bne done;ldr r0,[r4,#32];cmp r0,#1;blt done;
        add r0,r4,#32;{n(0x10199CD6)}cmp r0,#0;bne done;
        movs r0,#2;str r0,[r4,#8];
        ready:{n(f['precap_off'])}cmp r0,#0;beq failed;
        {n(f['live_off'])}cmp r0,#0;beq failed;
        {c('r0', ui.MS_CLOCK)}ldr r0,[r0];str r0,[r4,#12];dmb ish;
        movs r0,#0;str r0,[r4,#148];dmb ish;movs r0,#2;str r0,[r4,#28];movs r0,#1;str r0,[r4];
        done:movs r0,#1;b exit_arm;
        failed:movs r0,#4;str r0,[r4,#28];movs r0,#0;
        exit_arm:pop {{r4,pc}};
    """,
    )
    put(
        'task',
        80,
        f"""
        loop:{n(plan.trap_poll)}movs r0,#20;{n(0x1021994A)}b loop;
    """,
    )
    # Select immediately. If the newest exposure is less than half the last
    # frame interval before confirmation, let the queue collect its successor.
    put(
        'poll',
        2048,
        f"""
        push {{r4-r8,lr}};sub sp,#24;{c('r4', state)}
        movs r0,#1;str r0,[r4,#144];dmb ish;
        ldr r6,[r4];cmp r6,#0;beq done;dmb ish;
        {c('r0', ui.MS_CLOCK)}ldr r5,[r0];ldr r0,[r4,#12];subs r0,r5,r0;
        cmp r6,#6;beq drain;
        movw r1,#60000;cmp r0,r1;bhs timeout;
        {n(KEYS)}ldr r7,[r0,#4];and r7,r7,#0xc0000000;tst r7,#0x40000000;bne cancel;
        {photo_guard('away')}
        cmp r6,#1;bne ready;cmp r7,#0;bne done;
        ldr r0,[r4,#124];cmp r0,#2;bne prepared;
        {n(plan.trap_start3)}cmp r0,#0;bne stop;
        prepared:movs r0,#2;b change;
        ready:cmp r6,#2;bne held;cmp r7,#0;beq done;
        str r5,[r4,#16];{n(burst_reset)}movs r0,#3;b change;
        held:cmp r7,#0;beq cancel;ldr r0,[r4,#16];subs r0,r5,r0;cmp r0,#80;blo done;
        ldr r1,[r4,#124];cmp r1,#2;bne sample_now;
        movw r1,#{TRIPLET_TIMEOUT_MS};cmp r0,r1;bhs timeout;
        mov r0,sp;{n(burst_read)}cmp r0,#{mf.WAIT};beq done;b sampled;
        sample_now:mov r0,sp;{n(read)}
        sampled:
        cmp r0,#{mf.BUSY};beq done;
        ldr r1,[sp,#{mf.SEQ}];cmp r1,#0;beq reset;
        ldr r2,[sp,#{mf.GRADE}];cmp r2,#1;bhi reset;
        ldr r2,[sp,#{mf.XY}];
        cmp r0,#{mf.OUT};bne check_point;
        ldr r0,[sp,#{mf.MS}];ldr r3,[r4,#16];subs r0,r0,r3;blt reset;
        str r1,[r4,#4];str r2,[r4,#20];movs r0,#4;b change;
        check_point:cmp r6,#3;beq done;
        ldr r3,[r4,#20];cmp r2,r3;bne reset;
        cmp r0,#{mf.PENDING};beq pending_focus;
        cmp r0,#{mf.CONFIRMED};bne reset;
        ldr r3,[r4,#4];cmp r1,r3;beq done;
        cmp r6,#5;beq choose;
        ldr r0,[r4];cmp r0,#4;bne done;
        ldr r0,[r4,#124];cmp r0,#2;bne single;
        ldr r0,[sp,#{mf.MS}];str r0,[r4,#136];movs r6,#5;str r6,[r4];b choose;
        pending_focus:movs r0,#4;b change;
        single:
        {n(plan.trap_submit)}str r0,[r4,#24];b done;
        choose:
        {c('r8', queue)}
        ldr r0,[r4,#128];cmp r0,#1;bne conflict;
        ldr r0,[r8,#4];dmb ish;cmp r0,#4;beq fault;
        cmp r0,#1;bne pending;
        ldr r0,[r8,#8];ldr r1,[r4,#132];cmp r0,r1;bne epoch_changed;
        ldr r0,[r8,#28];cmp r0,#0;bne decided;
        ldr r0,[r8,#92];cmp r0,#1;bne not_watching;
        ldr r0,[r8,#{SINGLE}];cmp r0,#1;bne drive;
        ldr r0,[r8,#{MECHANICAL}];cmp r0,#0;bne mechanical;
        ldr r0,[r8,#{LIMIT}];cmp r0,#3;bne limit_changed;
        ldr r1,[r8,#96];dmb ish;cmp r1,#2;blo warmup;cmp r1,#55;bhs expired;
        ldr r7,[r4,#136];subs r0,r5,r7;movw r2,#500;cmp r0,r2;bhs post_timeout;
        {c('r0', queue + TICKS - 4)}add r0,r0,r1,lsl #2;
        ldr r2,[r0];subs r3,r2,r7;cmp r3,#0;blt early;
        subs r0,#4;ldr r5,[r0];subs r3,r5,r7;cmp r3,#0;blt bracket;
        cmp r1,#3;blo warmup;
        mov r2,r5;subs r1,#1;subs r0,#4;ldr r5,[r0];
        subs r3,r5,r7;cmp r3,#0;bge expired;
        bracket:subs r3,r2,r7;subs r7,r7,r5;
        movw r0,#500;cmp r7,r0;bhs gap;cmp r3,r0;bhs gap;
        cmp r7,r3;bhi later;
        cmp r1,#3;blo later;
        mov r2,r5;
        later:mov r7,r2;
        {recheck(0, 'done', 'reset', 'cancel')}
        str r7,[r4,#140];adds r2,r7,#1;
        ldr r0,[r4];cmp r0,#5;bne done;
        movs r0,#2;str r0,[r8,#{LIMIT}];dmb ish;
        mov r0,r8;ldr r1,[r4,#132];movs r3,#1;{n(api['pc_edge'])}
        cmp r0,#0;bne refused;
        movs r0,#9;str r0,[r4,#28];movs r0,#6;b change;
        early:subs r3,r7,r2;subs r0,#4;ldr r0,[r0];subs r0,r2,r0;
        cmp r0,#40;blo done;cmp r0,#200;bhi done;
        lsrs r0,r0,#1;cmp r3,r0;bhi done;b later;
        drain:{c('r8', queue)}
        ldr r0,[r8,#4];cmp r0,#4;beq fault;
        ldr r0,[r8,#112];cmp r0,#0;bne complete;
        ldr r0,[r8,#4];cmp r0,#1;bne complete;
        ldr r0,[r4,#140];subs r0,r5,r0;movw r1,#500;cmp r0,r1;blo done;
        movs r0,#23;b stop;
        pending:ldr r0,[r4,#16];subs r0,r5,r0;movw r1,#1300;cmp r0,r1;blo done;
        mov r0,r8;{n(api['pc_status'])}
        cmp r0,#3;beq fault;cmp r0,#8;beq memory;cmp r0,#10;beq slow;
        cmp r0,#9;beq denied;movs r0,#11;b stop;
        warmup:{c('r0', ui.MS_CLOCK)}ldr r5,[r0];
        ldr r0,[r4,#16];subs r0,r5,r0;movw r2,#1600;cmp r0,r2;bhs too_early;
        cmp r1,#0;beq done;
        ldr r1,[sp,#{mf.MS}];str r1,[r4,#136];b done;
        too_early:cmp r1,#0;bne history;movs r0,#28;b stop;
        conflict:movs r0,#4;b stop;
        epoch_changed:movs r0,#12;b stop;
        decided:movs r0,#13;b stop;
        not_watching:movs r0,#14;b stop;
        drive:movs r0,#15;b stop;
        mechanical:movs r0,#16;b stop;
        limit_changed:movs r0,#17;b stop;
        history:movs r0,#18;b stop;
        post_timeout:movs r0,#19;b stop;
        gap:movs r0,#20;b stop;
        expired:movs r0,#21;b stop;
        refused:movs r0,#22;b stop;
        fault:movs r0,#24;b stop;
        memory:movs r0,#25;b stop;
        slow:movs r0,#26;b stop;
        denied:movs r0,#27;b stop;
        complete:movs r0,#0;b change;
        reset:movs r0,#3;b change;
        away:cmp r6,#1;beq done;ldr r0,[r4,#128];cmp r0,#0;bne cancel;
        cmp r6,#3;blo done;
        cancel:movs r0,#3;b stop;
        timeout:movs r0,#10;
        stop:str r0,[r4,#28];movs r0,#0;
        change:ldr r1,[r4];cmp r1,r6;bne done;str r0,[r4];
        done:ldr r0,[r4,#148];cmp r0,#0;beq cleanup;
        movs r0,#0;str r0,[r4];
        cleanup:ldr r0,[r4];cmp r0,#0;bne out;
        ldr r0,[r4,#128];cmp r0,#0;beq out;
        {c('r0', queue)}movs r1,#0;{n(api['pc_enable'])}
        movs r0,#0;str r0,[r4,#128];
        out:movs r0,#0;dmb ish;str r0,[r4,#144];add sp,#24;pop {{r4-r8,pc}};
    """,
    )
    # Both peers must explicitly be OFF and applied, including after reboot.
    peers = ''.join(
        f"""
        {n(f[key + '_get'])}cmp r0,#0;beq reject;ldr r1,[r0];cmp r1,#0;bne reject;
        ldr r1,[r0,#12];cmp r1,#1;bne reject;
    """
        for key in ('precap', 'live')
    )
    checks = ''.join(
        f'{c("r0", obj["state"])}{n(obj["functions"][fn])}cmp r0,#0;bne reject;'
        for obj, fn in ((pre, 'pc_busy'), (pre, 'pc_row'), (live, 'lp_busy'))
    )
    # Start while the key is up. The existing controller must see a complete
    # release, then borrows H+ and restores single drive after the drain.
    put(
        'start3',
        768,
        f"""
        push {{r4-r6,lr}};{c('r4', state)}
        movs r5,#4;{peers}{checks}
        movs r5,#6;
        movw r0,#0x181a;{n(ATTR)}and r0,r0,#255;
        cmp r0,#1;beq quality;cmp r0,#3;bne reject;
        quality:movw r0,#0x57b;{n(ATTR)}cmp r0,#1;bne reject;
        movw r0,#0x1900;{n(ATTR)}cmp r0,#0;bne reject;
        movw r0,#0x1818;{n(ATTR)}cmp r0,#1;bhi reject;
        {n(KEYS)}ldr r0,[r0,#4];tst r0,#0xc0000000;bne reject;
        {c('r6', queue)}ldr r0,[r6,#8];adds r0,#1;cmp r0,#0;bne epoch;movs r0,#1;
        epoch:str r0,[r4,#132];
        mov r0,r6;movs r1,#4;{c('r2', pre['media'])}{c('r3', plan.features['jpeg_callback'])}
        {n(api['pc_select'])}movs r5,#5;cmp r0,#0;bne reject;
        movs r0,#1;str r0,[r4,#128];movs r5,#0;
        reject:mov r0,r5;pop {{r4-r6,pc}};
    """,
    )
    attrs = ''.join(
        f'movw r0,#{key};{n(ATTR)}cmp r0,#0;bne reject;' for key in (0x188C, 0x182A, 0x182B, 0x1D04, 0x1B2E)
    )
    slots = ''.join(f'movs r0,#{key};{n(0x10061064)}cmp r0,#0;bne reject;' for key in (70, 71))
    sdk = pre['functions']['sdk_entry']
    info.update(
        sdk=sdk,
        callback=plan.trap_callback | 1,
        peers=[f['precap_get'], f['live_get']],
        peer_ui={
            k: f[k]
            for k in (
                'precap_get',
                'precap_save',
                'precap_pick',
                'precap_apply',
                'live_get',
                'live_save',
                'live_pick',
                'live_apply',
            )
        },
        live_select=live['functions']['lp_select'],
        peer_off=[f['precap_off'], f['live_off']],
        busy=[pre['functions']['pc_busy'], pre['functions']['pc_row'], live['functions']['lp_busy']],
    )
    # C1.20 copies request[2] to CAP+0x38 at 0x1020AA08. A one-frame
    # allowance in request[4] cannot terminate continuous release. Only
    # permit single drive AND a zero burst word. Never retry with burst.
    # 0x181A low byte per research/precapture/jpeg_queue.c. Leave quality
    # and NEF compression to the camera. Dual-file RAW+JPEG (0) stays off.
    put(
        'submit',
        1280,
        f"""
        push {{r4-r6,lr}};sub sp,#48;{c('r4', state)}
        movs r0,#4;str r0,[r4,#28];{peers}{checks}
        movs r0,#5;str r0,[r4,#28];{attrs}{slots}
        {c('r0', CAP)}ldrb r1,[r0,#1];cmp r1,#0;bne reject;
        ldrb r1,[r0,#8];cmp r1,#0;bne reject;ldrb r1,[r0,#9];cmp r1,#0;bne reject;
        ldr r1,[r0,#64];cmp r1,#0;bne reject;
        {c('r0', SLOTS)}ldr r1,[r0];cmp r1,#0;bne reject;ldr r1,[r0,#4];cmp r1,#0;bne reject;
        movw r0,#0x3100;{n(0x101993DE)}and r0,r0,#255;cmp r0,#1;bne reject;
        movw r0,#0x11b;{n(0x101F5204)}and r0,r0,#255;cmp r0,#1;beq reject;
        movs r0,#6;str r0,[r4,#28];
        movw r0,#0x181a;{n(ATTR)}and r5,r0,#255;
        cmp r5,#1;beq quality_ok;cmp r5,#3;bne reject;
        quality_ok:
        movw r0,#0x57b;{n(ATTR)}cmp r0,#1;bne reject;
        movw r0,#0x1900;{n(ATTR)}cmp r0,#0;bne reject;
        movw r0,#0x1818;{n(ATTR)}cmp r0,#1;bhi reject;
        movs r0,#0;str r0,[sp];str r0,[sp,#4];str r0,[sp,#8];str r0,[sp,#12];
        movs r0,#1;str r0,[sp,#16];
        mov r0,sp;{n(COUNT)}cmp r0,#1;bne reject;
        movw r0,#0x181a;{n(ATTR)}and r0,r0,#255;cmp r0,r5;bne reject;
        movw r0,#0x1900;{n(ATTR)}cmp r0,#0;bne reject;
        movw r0,#0x1818;{n(ATTR)}cmp r0,#1;bhi reject;
        ldr r0,[sp,#8];cmp r0,#0;bne reject;
        ldr r0,[sp,#16];cmp r0,#1;bne reject;
        movs r0,#7;str r0,[r4,#28];{photo_guard('reject')}
        {recheck(24, 'retry', 'lost', 'reject')}
        movs r0,#0;str r0,[r4];dmb ish;
        mov r0,sp;{c('r1', plan.trap_callback | 1)}{n(sdk)}
        movs r1,#8;cmp r0,#0;bne result;movs r1,#9;
        result:str r1,[r4,#28];b done;
        lost:ldr r0,[r4,#148];cmp r0,#0;bne reject;
        movs r0,#3;str r0,[r4];
        retry:movs r0,#2;str r0,[r4,#28];movs r0,#255;b done;
        reject:movs r0,#0;str r0,[r4];movs r0,#255;
        done:add sp,#48;pop {{r4-r6,pc}};
    """,
    )
