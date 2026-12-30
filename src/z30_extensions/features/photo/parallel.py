# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""par_for: run row chunks of a photo effect on both cores (docs/lut-dual-core-research.md).

par_for(r0=fn, r1=arg, r2=count, r3=step) -> chunks the other core did | flags
calls fn(arg, begin, end, who) over [0, count) in chunks of step rows, on the caller's task
(who = 0) and on a worker task bound to the second core (who = 1), and returns once every
chunk is done. Chunks run in any order and concurrently: fn keeps per-`who` scratch. The
worker is a low-priority task (core 1's stock tasks preempt it, IRQs stay on), created on the
first call with the stock event + dispatcher. Without a worker (not created, failed, still
busy with the last job) or with a single chunk, fn(arg, 0, count, 0) runs once on the caller.
Flags: bit 30 the caller ran on core 1, bit 31 the worker timed out (its chunk in progress
outlived PAR_TIMEOUT_MS).

The job block lives in the photo LUT menu state (PAR_OFFSET, 64-aligned at run time), found
through the menu getter, so it is writable RAM on flash and card builds alike. Layout: +0 fn,
+4 arg, +8 count, +12 step, +16 next row (LDREX/STREX), +20 worker busy, +24 worker chunks,
+28 worker state (0 none, 1 ready, 2 failed), +32 the failing step's result, +64 task object
(event at +32, callback +44, mask +48), +192 task config.

The shared effects dialog: par_busy(r0=mode) calls the photo LUT core's plut_draw_popup
(photo_lut.POP_*) through a cell photo_lut fills (set_popup), and does nothing while it is 0.
Effects call it with POP_PAINT / POP_DONE around their work on a full-size image
(busy_open / busy_close); par_for calls POP_KEEP on the caller after each of its chunks, so
one cheap check keeps the dialog up through every effect's passes.

Publishing a job first parks the row counter at 0xFFFFFFFF (nothing to take), then writes
fn/arg/step/count, then resets the counter: a worker waking up late can only ever take chunks
of the job it then reads.
"""

from ...assembly import assemble, constant as c, invoke as n
from .encode_timing import TL_BYTES, TL_OFFSET

PAR_OFFSET = TL_OFFSET + TL_BYTES   # in the photo LUT state, after the encode timeline
PAR_BYTES = 64 + 256
P_FN, P_ARG, P_COUNT, P_STEP, P_NEXT, P_BUSY, P_DONE, P_READY, P_RC = 0, 4, 8, 12, 16, 20, 24, 28, 32
P_TASK, P_CONFIG = 64, 192
JOB_BYTES = 256

WORKER_CORE = 2          # task config core field: bit mask of processors, 2 = the second core
# Stock Z30 static priorities (0x1206AC78..0x1206CBDC): live-view/AF/ISP 10-24, WTDG_C1/C2 & STGEN_A 22,
# AWB 26, FILESRV/CARDPS/OPENVG 28, SCN_ANLZ/SCN_DTCT/USB 30, Wi-Fi/BLE/PTP/logs 32-40.
# 29 stays below watchdog, live-view, AF, SD card I/O and OpenVG while preempting background work on core 1.
WORKER_PRIORITY = 29
WORKER_STACK = 2048
WORKER_NAME = b'WL-PARW\0'
PAR_TIMEOUT_MS = 2000

MS_CLOCK = 0xC18EB098
RTOS_SLEEP = 0x1021994A
TASK_BUILD, TASK_START, ZERO_FILL = 0x10219876, 0x10199CD6, 0x10199C40
EVENT_CREATE, EVENT_POST, DISPATCH = 0x10199D78, 0x10199CDC, 0x10199C90
CODE_BYTES = 800
ENTRY_BUSY = 4           # par_for at +0 (b.w), par_busy at +4
POP_PAINT, POP_DONE, POP_KEEP = 0, 2, 3      # photo_lut plut_draw_popup modes
BUSY_MIN_ROWS = 512      # the dialog is for full-size images (the LUT kernels' rule)


def par_asm(get, state_offset, popup_cell=0):
    """par_for at offset 0, then its helpers (par_busy only with popup_cell)."""
    keep = f'movs r0,#{POP_KEEP};bl par_busy;' if popup_cell else ''
    return (
        # par_for(fn, arg, count, step)
        'par_for:push {r4-r11,lr};sub sp,#8;mov r4,r0;mov r5,r1;mov r6,r2;mov r10,r3;'
        'bl par_job;movs r7,r0;beq pf_one;cmp r6,r10;bls pf_one;'
        f'bl par_init;ldr r0,[r7,#{P_READY}];cmp r0,#1;bne pf_one;'
        f'dmb sy;ldr r0,[r7,#{P_BUSY}];cmp r0,#0;bne pf_one;'
        f'mvn r0,#0;str r0,[r7,#{P_NEXT}];dmb sy;'
        f'str r4,[r7,#{P_FN}];str r5,[r7,#{P_ARG}];str r10,[r7,#{P_STEP}];str r6,[r7,#{P_COUNT}];'
        f'movs r0,#0;str r0,[r7,#{P_DONE}];dmb sy;str r0,[r7,#{P_NEXT}];dmb sy;'
        f'add r0,r7,#{P_TASK};movs r1,#1;{n(EVENT_POST)}'
        f'pf_lp:bl par_take;cmp r0,#0;blt pf_fin;mov r2,r1;mov r1,r0;mov r0,r5;movs r3,#0;blx r4;{keep}b pf_lp;'
        # Wait for the worker's chunk in progress, sleeping so that core's lower tasks run.
        # Park P_NEXT first so a late wakeup takes nothing; if the wait outlives PAR_TIMEOUT_MS,
        # record bit 31 and keep waiting until P_BUSY clears so callers never free buffers in use.
        f'pf_fin:mvn r0,#0;str r0,[r7,#{P_NEXT}];dmb sy;{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[sp];movs r8,#0;'
        f'pf_wait:{keep}dmb sy;ldr r0,[r7,#{P_BUSY}];cmp r0,#0;beq pf_done;'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];ldr r1,[sp];subs r0,r0,r1;{c("r1", PAR_TIMEOUT_MS)}cmp r0,r1;'
        f'blo pf_sleep;mov r8,#0x80000000;'
        f'pf_sleep:movs r0,#1;{n(RTOS_SLEEP)}b pf_wait;'
        f'pf_done:dmb sy;ldr r0,[r7,#{P_DONE}];orr r0,r0,r8;'
        'mrc p15,#0,r1,c0,c0,#5;and r1,r1,#3;cmp r1,#1;it eq;orreq r0,r0,#0x40000000;b pf_out;'
        'pf_one:mov r0,r5;movs r1,#0;mov r2,r6;movs r3,#0;blx r4;movs r0,#0;'
        'pf_out:add sp,#8;pop {r4-r11,pc};'

        # par_job() -> the 64-aligned job block, 0 before the menu state exists.
        f'par_job:push {{r4,lr}};{n(get)}cmp r0,#0;beq pj_out;'
        f'{c("r1", state_offset + PAR_OFFSET + 63)}add r0,r0,r1;bic r0,r0,#63;pj_out:pop {{r4,pc}};'

        # par_take(r7=job) -> r0 = begin, r1 = end; r0 = -1 when no chunk is left.
        f'par_take:add r2,r7,#{P_NEXT};'
        f'pt_lp:ldrex r0,[r2];ldr r1,[r7,#{P_COUNT}];cmp r0,r1;bhs pt_none;'
        f'ldr r3,[r7,#{P_STEP}];add r3,r0,r3;strex r12,r3,[r2];cmp r12,#0;bne pt_lp;dmb sy;'
        'cmp r3,r1;it lo;movlo r1,r3;bx lr;'
        'pt_none:clrex;dmb sy;mvn r0,#0;bx lr;'

        # Worker task: the dispatcher callback (r0 = event bits) takes chunks until none is left.
        f'par_worker_cb:push {{r4-r8,lr}};bl par_job;movs r7,r0;beq pw_out;'
        f'movs r0,#1;str r0,[r7,#{P_BUSY}];dmb sy;'
        f'pw_lp:bl par_take;cmp r0,#0;blt pw_done;mov r2,r1;mov r1,r0;ldr r0,[r7,#{P_ARG}];'
        f'movs r3,#1;ldr r4,[r7,#{P_FN}];blx r4;'
        f'ldr r0,[r7,#{P_DONE}];adds r0,#1;str r0,[r7,#{P_DONE}];b pw_lp;'
        f'pw_done:dmb sy;movs r0,#0;str r0,[r7,#{P_BUSY}];dmb sy;pw_out:pop {{r4-r8,pc}};'
        f'par_worker_entry:bl par_job;add r0,r0,#{P_TASK};{n(DISPATCH)}pw_hold:b pw_hold;'

        # par_init(r7=job): once, the event flag and the task bound to WORKER_CORE.
        f'par_init:push {{r4-r6,lr}};mov r4,r7;ldr r0,[r4,#{P_READY}];cmp r0,#0;bne pi_out;'
        f'movs r0,#2;str r0,[r4,#{P_READY}];add r6,r4,#{P_TASK};add r5,r4,#{P_CONFIG};'
        f'mov r0,r6;movs r1,#{JOB_BYTES - P_TASK};{n(ZERO_FILL)}'
        f'movs r0,#{WORKER_CORE};str r0,[r5];movs r0,#{WORKER_PRIORITY};str r0,[r5,#4];'
        f'movw r0,#{WORKER_STACK};str r0,[r5,#8];'
        f'{c("r0", int.from_bytes(WORKER_NAME[:4], "little"))}str r0,[r5,#16];'
        f'{c("r0", int.from_bytes(WORKER_NAME[4:], "little"))}str r0,[r5,#20];'
        f'add r0,r6,#32;add r1,r5,#16;{n(EVENT_CREATE)}ldr r0,[r6,#32];cmp r0,#0;ble pi_fail;'
        'adr.w r0,par_worker_cb;adds r0,#1;str r0,[r6,#44];movs r0,#1;str r0,[r6,#48];'
        f'mov r0,r6;adr.w r1,par_worker_entry;adds r1,#1;mov r2,r5;{n(TASK_BUILD)}cmp r0,#0;bne pi_fail;'
        'ldr r0,[r6];cmp r0,#0;ble pi_fail;'
        f'mov r0,r6;{n(TASK_START)}cmp r0,#0;bne pi_fail;'
        f'dmb sy;movs r0,#1;str r0,[r4,#{P_READY}];pi_out:pop {{r4-r6,pc}};'
        f'pi_fail:str r0,[r4,#{P_RC}];pop {{r4-r6,pc}};'
        # par_busy(r0=mode): tail-call the dialog through its cell (0 = no dialog in the build).
        + (f'par_busy:{c("r1", popup_cell)}ldr r1,[r1];cbz r1,pb_out;bx r1;pb_out:bx lr;' if popup_cell else
           'par_busy:bx lr;')
    )


def ensure(plan):
    """par_for's address (even), assembled once per build; 0 when the photo LUT menu state
    (which holds the job block) is not in the build: callers then run single-core."""
    if 'photo_parallel' in plan.features:
        return int(plan.features['photo_parallel']['par_for'], 16) & ~1
    control = plan.features.get('photo_lut_control')
    if control is None:
        return 0
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    cell = plan.alloc(bytes(4))
    addr = plan.alloc(bytes(CODE_BYTES))
    src = 'b.w par_for;b.w par_busy;' + par_asm(get, control['state_offset'], cell)
    plan.put(addr, assemble(src, addr, CODE_BYTES))
    plan.features['photo_parallel'] = dict(
        par_for=hex(addr | 1), par_busy=hex((addr + ENTRY_BUSY) | 1), popup_cell=hex(cell),
        job=f'photo LUT state + {PAR_OFFSET} (64-aligned)',
        worker=f'core field {WORKER_CORE}, priority {WORKER_PRIORITY}, stack {WORKER_STACK}')
    return addr


def busy(plan):
    """par_busy's address (even), 0 without par_for in the build."""
    par_for = ensure(plan)
    return par_for + ENTRY_BUSY if par_for else 0


def set_popup(plan, popup):
    """Point par_busy at the dialog (photo_lut's plut_draw_popup entry)."""
    import struct
    if ensure(plan):
        plan.put(int(plan.features['photo_parallel']['popup_cell'], 16), struct.pack('<I', popup | 1))
        plan.features['photo_parallel']['popup'] = hex(popup | 1)


def busy_open(busy_fn, args='r4', label='bo'):
    """Hook fragment: show the dialog when the image (args[0] = descriptor, rows at +12) is
    full size. ARGS holds the stock encode argument block; clobbers r0-r3, r12."""
    if not busy_fn:
        return ''
    return (f'ldr r0,[{args}];cbz r0,{label}_x;ldrh r0,[r0,#12];cmp r0,#{BUSY_MIN_ROWS};blo {label}_x;'
            f'movs r0,#{POP_PAINT};{n(busy_fn)}{label}_x:')


def busy_close(busy_fn, args='r4', label='bc'):
    """Hook fragment: the effect's work is over (same full-size test as busy_open)."""
    if not busy_fn:
        return ''
    return (f'ldr r0,[{args}];cbz r0,{label}_x;ldrh r0,[r0,#12];cmp r0,#{BUSY_MIN_ROWS};blo {label}_x;'
            f'movs r0,#{POP_DONE};{n(busy_fn)}{label}_x:')
