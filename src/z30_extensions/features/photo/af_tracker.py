# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""AF-C tracking: an image tracker for auto-area AF-C, built in (docs/af-tracker.md).

Menu: photo shooting menu -> AF-C tracking: OFF / ON (default ON; the zone group is
always 3x3 since v59), saved to WL-AFTRK.CFG (features/photo/af_tracker_ui.py). Photo
AF-C (v91): the stock tracker leads in the background, the screen shows the stock
auto-area frames only where the AF is in focus around it (research v79..v90, after
the subject-free tracking of EXPEED 7 bodies); movie AF-F:
the 3x3 group only (the stock size).

What it installs (dormant at boot; every cell is zero in stock data):
  (v97, review of PR 50: the product runs the stock tracker (STOCK_TRACK=1), which never
  steers the pick or the window, so afsel_hook (cell 0xC1832D40, also the ready banner's
  QEMU test state) and afwin_hook (cell 0xC1832D30, the card loader's status word: a
  card build called the status word as a function) are no longer installed; the
  research ZMOD of the template tracker still uses them in research builds.)
  * trkui_hook (v91): while the tracker's ui_cb sits in cell 0xC1832D2C, the screen's
    frame list builder draws the frames it returns (the stock auto-area AF-C zones in
    focus inside the 3 x 3 around the stock tracker) instead of the tracking box;
    the module sets the cell only while its stock tracking runs (v59..v90: afzone_hook,
    the zone list filter of the template tracker, on the same cell);
  * imu_hook (tracker=loader): the stock IMU task calls the tracker every tick
    (50 ms in photo mode, its own cell 0xC1832D28); while that cell is zero, a
    good accelerometer read during an auto-area AF-C half-press (photo) or in
    auto-area AF-F (movie: the module only sets the zone group size) calls the loader;
  * the loader: asks the menu (OFF: leaves the cell zero and returns), copies the
    module code (modules/af_tracker, photo/af_tracker_payload.py) into a pool block,
    makes it visible to both cores, calls its entry with a private API whose
    get_property answers AFTRK_KEY with the menu choice, and runs its handler
    once, which arms the four hook cells. Any failure leaves the cell at FAILED
    and every stock path as it was.
Escape hatch: in photo mode nothing runs before the first auto-area AF-C half-press
with the menu not OFF, so Setup -> Firmware version and the menu (OFF) stay reachable
after boot in photo mode; movie auto-area AF-F starts it without a half-press.
Power off resets every hook.
"""
from ...assembly import assemble, constant, invoke
from ..modules.files import ABI, API_BYTES, CONTEXT_BYTES
from ..research import trkui_hook
from ..modules import imu_hook
from ..modules.cache import sync_shared_code
from .af_tracker_payload import CODE, SHA256, SIZE

TRK_CELL = imu_hook.TRK_CELL
BUSY = 2
FAILED = 0xFFFF
POOL_ALLOC = 0x10211F4C
POOL_FREE = 0x10211F5E
MEMCPY = 0x10199BDC          # ARM
BZERO = 0x10199C40
GET_PROPERTY = 0x10465985
AFTRK_KEY = 0x4146544B       # "AFTK" (modules/af_tracker/af_tracker.c)
BUILTIN_MAX = 16384
CHOICE_OFF = 0


# v56 (2026-11-27): the tracker's sample / prefix-sum / score buffers live in the loader's
# block, right after the handler slot (af_tracker.c WORK_OFF = 128 bytes after the context,
# WORK_BYTES = 26040), zeroed with the rest; the payload itself no longer carries them.
# v58: + the lost-patch and scratch templates (2 x 1172 bytes): 28384.
WORK_BYTES = 28384


def layout(code_size):
    ctx = (code_size + 7) & ~7
    api = ctx + CONTEXT_BYTES
    slot = api + 32
    work = slot + 32
    assert work - ctx == 128, 'af_tracker.c WORK_OFF'
    return dict(ctx=ctx, api=api, slot=slot, work=work, total=work + WORK_BYTES)


def add(plan, choice, gyro_autostart=None, install_imu=True):
    """choice: aftrk_choice (the menu row); gyro_autostart: the gyro e-VR loader when
    gyro-evr is built too (the one IMU stub serves both). install_imu=False: another
    feature (imu-embedding) installs the IMU stub and chains the loader (plan.imu_tracker)."""
    code = bytes(CODE)
    if len(code) != SIZE or not code or len(code) > BUILTIN_MAX or len(code) % 4:
        raise ValueError('AF-C tracker payload is truncated or too large')
    trkui_hook.add(plan)
    lay = layout(len(code))
    c = constant
    blob = plan.alloc(code)
    noop = plan.alloc(bytes(8))
    plan.put(noop, assemble('movs r0,#1; bx lr;', noop, 8))
    sethandler = plan.alloc(bytes(32))
    plan.put(sethandler, assemble(f'''
        {c('r1', TRK_CELL)} ldr r1,[r1];
        {c('r2', lay['slot'])} str r0,[r1,r2]; movs r0,#1; bx lr;
    ''', sethandler, 32))
    getter = plan.alloc(bytes(32))
    plan.put(getter, assemble(f'''
        {c('r12', AFTRK_KEY)} cmp r0,r12; beq mine;
        ldr.w pc,={GET_PROPERTY | 1};
        mine: ldr.w pc,={choice | 1};
    ''', getter, 32))
    getter |= 1
    sync = plan.alloc(bytes(256))
    raw = sync_shared_code(sync, BUILTIN_MAX)
    if len(raw) > 256:
        raise ValueError('Shared cache routine exceeds its slot')
    plan.put(sync, raw)
    # In the IMU task. The block pointer sits in the cell only while the loader runs
    # (the IMU stub that calls the tick runs in this same task, after it returns);
    # the run handler replaces it with the tick.
    # v97 (review of PR 50): push six registers (24 bytes) so the callees see SP % 8 == 0
    # as on entry; every failure before the module's run handler has armed a cell frees
    # the block (after it, the cells may point into it: it stays, the cell says FAILED).
    loader = plan.alloc(bytes(416))
    plan.put(loader, assemble(f'''
        push {{r3-r7,lr}};
        {c('r4', TRK_CELL)} movs r0,#{BUSY}; str r0,[r4];
        {c('r0', AFTRK_KEY)} {invoke(getter)} cmp r0,#{CHOICE_OFF}; beq idle;
        {c('r0', lay['total'])} movs r1,#0; {invoke(POOL_ALLOC)}
        cmp r0,#0; beq fail; mov r5,r0; tst r5,#7; bne fail_free;
        mov r0,r5; {c('r1', blob)} {c('r2', len(code))} {invoke(MEMCPY, thumb=False)}
        {c('r0', lay['ctx'])} add r0,r5,r0; {c('r1', lay['total'] - lay['ctx'])} {invoke(BZERO)}
        {c('r6', lay['api'])} add r6,r5,r6;
        movs r0,#{ABI}; str r0,[r6]; movs r0,#{API_BYTES}; str r0,[r6,#4];
        {c('r0', getter)} str r0,[r6,#8];
        {c('r0', noop | 1)} str r0,[r6,#12]; {c('r0', sethandler | 1)} str r0,[r6,#16];
        dmb ish; str r5,[r4];
        mov r0,r5; {c('r1', len(code))} {invoke(sync)}
        cmp r0,#1; bne fail_free;
        {c('r7', lay['ctx'])} add r7,r5,r7;
        mov r0,r6; mov r1,r7; orr r3,r5,#1; blx r3;
        cmp r0,#1; bne fail_free;
        {c('r0', lay['slot'])} ldr r3,[r5,r0]; tst r3,#1; beq fail_free;
        mov r0,r6; mov r1,r7; blx r3;
        ldr r0,[r4]; {c('r1', imu_hook.TRK_RUNNING)} cmp r0,r1; blo fail;
        cmp r0,r5; beq fail;
        pop {{r3-r7,pc}};
        fail_free: {c('r0', FAILED)} str r0,[r4]; dmb ish;
        mov r0,r5; {invoke(POOL_FREE)}
        pop {{r3-r7,pc}};
        fail: {c('r0', FAILED)} str r0,[r4];
        pop {{r3-r7,pc}};
        idle: movs r0,#0; str r0,[r4];
        pop {{r3-r7,pc}};
    ''', loader, 416))
    if install_imu:
        imu_hook.add(plan, autostart=gyro_autostart, tracker=loader, clip_trigger=bool(gyro_autostart))
    else:
        plan.imu_tracker = loader
    plan.features['af_tracker'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/af_tracker/af_tracker.c',
        cell=hex(TRK_CELL), code=hex(blob), loader=hex(loader), property_shim=hex(getter),
        key=hex(AFTRK_KEY), layout={k: hex(v) for k, v in lay.items()},
        trigger='IMU task: tracker cell zero, good accelerometer read, auto-area AF-C with a half-press '
                '(photo) or auto-area AF-F (movie, group size only), menu not OFF',
        escape='In photo mode nothing runs before the first auto-area AF-C half-press with the menu not OFF')
    return loader
