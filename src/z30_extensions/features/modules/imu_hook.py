# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant IMU-task hook for SD modules.

The stock IMU task loop (around 0x1021C2A2..0x1021C580) sleeps one period
(0x1021C358) and reads the accelerometer with 0x1021BC38 at 0x1021C360. A
failed read branches to 0x1021C2F8, which parks the loop for good, so the
stock call, its result and both branches are kept exactly:

    0x1021C360  bl  0x1021BC38      ; r0 = [r4+4] + 0x20
    0x1021C364  cmp r0, #1
    0x1021C366  bne 0x1021C2F8
    0x1021C368  ...                  ; success path

These eight bytes jump to a tail stub that performs the stock call, then,
only while IMU_CELL is non-zero, calls the module as cb(stock_result) in the
IMU task, restores r0 and takes the stock branch. The callback may use the
I2C bus (this task already does) but must not change the stock result.
IMU_CELL is +0x24 of the unused page-0 menu record (evr_hook uses +0x20).
"""
from ...assembly import assemble, jump

SITE = 0x1021C360
SUCCESS = 0x1021C368
FAILURE = 0x1021C2F8
ACCEL_READ = 0x1021BC38
# bl 0x1021BC38; cmp r0,#1; bne 0x1021C2F8
STOCK = bytes.fromhex('fff76afc 0128 c7d1')
IMU_CELL = 0xC1832D48


TRK_CELL = 0xC1832D28        # +0x04 of the page-0 record: the built-in AF-C tracker (af_tracker)
TRK_RUNNING = 0x10000        # values below are states (0 idle, 2 busy, 0xFFFF failed); above, the tick
AFC_AREA_MODE = 0xC237C7F8   # u16: auto-area (6) | AF-C (2) / AF-F (4, movie) << 8
HALF = 0xC237F680


def _autostart_idle(autostart, clip_trigger, done_label):
    """Assembly for idle: when IMU_CELL == 0 and stock_result == 1, start evr_builtin
    if AUTO_CELL == REQUESTED, or (with clip_trigger) if AUTO_CELL == 0 and the
    movie writer has 1..10 open files."""
    if not autostart:
        return ''
    from ..gyro.builtin import AUTO_CELL, REQUESTED
    if not clip_trigger:
        return f'''
        cmp r4, #1; bne {done_label};
        movw r3, #{AUTO_CELL & 0xFFFF}; movt r3, #{AUTO_CELL >> 16}; ldr r3, [r3];
        cmp r3, #{REQUESTED}; bne {done_label};
        ldr.w r12, ={autostart | 1}; blx r12;'''
    from ..gyro.imu_embedding import MOVFS_HOLDER, MAX_FILES
    return f'''
        cmp r4, #1; bne {done_label};
        movw r3, #{AUTO_CELL & 0xFFFF}; movt r3, #{AUTO_CELL >> 16}; ldr r2, [r3];
        cmp r2, #{REQUESTED}; beq gyro_start;
        cmp r2, #0; bne {done_label};
        movw r2, #{MOVFS_HOLDER & 0xFFFF}; movt r2, #{MOVFS_HOLDER >> 16}; ldr r2, [r2];
        cmp r2, #0; beq {done_label};
        ldr r2, [r2]; cmp r2, #0; beq {done_label}; cmp r2, #{MAX_FILES}; bhi {done_label};
        movs r2, #{REQUESTED}; str r2, [r3];
        gyro_start: ldr.w r12, ={autostart | 1}; blx r12;'''


def source(autostart=None, tracker=None, extra=None, clip_trigger=False):
    if tracker:
        return tracker_source(autostart, tracker, extra, clip_trigger=clip_trigger)
    # autostart (evr_builtin): while the module cell is still zero, a good stock
    # read with the built-in request pending (or an open clip) starts the built-in module here.
    auto = f'idle:{_autostart_idle(autostart, clip_trigger, "stock")}' if autostart else ''
    return f'''
        push {{r4, r5}};
        ldr.w r12, ={ACCEL_READ | 1}; blx r12;
        mov r4, r0;
        movw r3, #{IMU_CELL & 0xFFFF}; movt r3, #{IMU_CELL >> 16}; ldr r3, [r3];
        cbz r3, {'idle' if autostart else 'stock'};
        blx r3;
        {'b stock;' if autostart else ''}{auto}
        stock: {call_extra(extra)}mov r0, r4;
        pop {{r4, r5}};
        cmp r0, #1; bne failed;
        ldr.w pc, ={SUCCESS | 1};
        failed: ldr.w pc, ={FAILURE | 1};
    '''


def extras(plan):
    """The every-tick calls features registered (plan.imu_extras: net-priority's tick,
    focus-lock's settings load), in registration order."""
    return tuple(getattr(plan, 'imu_extras', ()))


def call_extra(extra):
    """extra(s) on every IMU tick, r4 (the stock result) kept (callee-saved)."""
    if not extra:
        return ''
    calls = extra if isinstance(extra, (tuple, list)) else (extra,)
    return ''.join(f'ldr.w r12, ={e | 1}; blx r12; ' for e in calls)


def tracker_tail(tracker, extra=None, done='stock'):
    """The tracker / every-tick part of the IMU stub (r4 = the stock read result), shared
    with imu-embedding's own stub (features/gyro/imu_embedding.py): extra(), then the
    tracker cell (tick, or the loader at an auto-area AF-C half-press / AF-F); ends by
    falling through or branching to `done`."""
    if not tracker:
        return call_extra(extra)
    return f'''{call_extra(extra)}movw r3, #{TRK_CELL & 0xFFFF}; movt r3, #{TRK_CELL >> 16}; ldr r3, [r3];
        cmp r3, #{TRK_RUNNING}; blo trk_start;
        mov r0, r4; blx r3;
        b {done};
        trk_start: cbnz r3, {done};
        cmp r4, #1; bne {done};
        movw r3, #{AFC_AREA_MODE & 0xFFFF}; movt r3, #{AFC_AREA_MODE >> 16}; ldrh r3, [r3];
        movw r2, #0x0406; cmp r3, r2; beq trk_load;
        movw r2, #0x0206; cmp r3, r2; bne {done};
        movw r3, #{HALF & 0xFFFF}; movt r3, #{HALF >> 16}; ldr r3, [r3];
        cmp r3, #0; beq {done};
        trk_load: ldr.w r12, ={tracker | 1}; blx r12;
'''


def tracker_source(autostart, tracker, extra=None, clip_trigger=False):
    """With the built-in AF-C tracker: the research / gyro cell as before, then the
    tracker cell. While it holds a tick it is called as tick(stock_result); while it
    is zero, a good read during an auto-area AF-C half-press (photo) or in auto-area
    AF-F (movie, no half-press: the zone group size only) calls the tracker loader
    (it checks the menu, starts the built-in copy, or leaves the cell 0)."""
    gyro = _autostart_idle(autostart, clip_trigger, 'trk')
    return f'''
        push {{r4, r5}};
        ldr.w r12, ={ACCEL_READ | 1}; blx r12;
        mov r4, r0;
        movw r3, #{IMU_CELL & 0xFFFF}; movt r3, #{IMU_CELL >> 16}; ldr r3, [r3];
        cbz r3, idle;
        blx r3;
        b trk;
        idle:{gyro}
        trk: {tracker_tail(tracker, extra)}
        stock: mov r0, r4;
        pop {{r4, r5}};
        cmp r0, #1; bne failed;
        ldr.w pc, ={SUCCESS | 1};
        failed: ldr.w pc, ={FAILURE | 1};
    '''


def add(plan, autostart=None, tracker=None, extra=None, clip_trigger=False):
    extra = tuple(extra or ()) if isinstance(extra, (tuple, list)) else ((extra,) if extra else extras(plan))
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the IMU hook site')
    if plan.image.words(IMU_CELL, 1) != (0,):
        raise ValueError('IMU hook cell is not zero in stock data')
    if tracker and plan.image.words(TRK_CELL, 1) != (0,):
        raise ValueError('Tracker cell is not zero in stock data')
    size = (224 if tracker else 128 if autostart else 96) + (64 if clip_trigger and autostart else 0) + 16 * len(extra)
    code = plan.alloc(bytes(size))
    raw = assemble(source(autostart, tracker, extra, clip_trigger=clip_trigger), code, size)
    for target in (ACCEL_READ, SUCCESS, FAILURE) + ((autostart,) if autostart else ()) + ((tracker,) if tracker else ()) + extra:
        if (target | 1).to_bytes(4, 'little') not in raw:
            raise ValueError('IMU hook lost a stock call or branch target')
    plan.put(code, raw)
    plan.edit(SITE, jump(SITE, code, 8), 'imu-task-hook', expected=STOCK)
    plan.features['imu_hook'] = dict(
        site=hex(SITE), code=hex(code), cell=hex(IMU_CELL),
        callback='cb(stock_accel_result r0) in the stock IMU task after its accel read',
        **(dict(every_tick=[hex(e) for e in extra]) if extra else {}),
        dormant='Stock call and branches run unchanged while the cell is zero',
        **(dict(tracker_cell=hex(TRK_CELL), tracker_loader=hex(tracker),
                tracker_trigger='zero cell + good read + auto-area AF-C (0xC237C7F8 = 0x0206) + half-press, '
                                'or auto-area AF-F (0x0406, movie)')
           if tracker else {}))
    return code
