# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 everburstSun
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""IMU metadata for Gyroflow (imu-embedding): a gyro / accelerometer track inside every movie clip.

The gyro (and accelerometer) samples and every frame's time and focal length go
into the clip itself, as a Gyroflow protobuf metadata track (docs/imu-embedding.md
"文件里写了什么"); no sidecar file. The frame data comes from a hook in front of the stock
per-frame routine (FRAME_SITE); the module appends the track once the stock writer
has closed the clip.

Always on while a clip records, no menu row. The payload of modules/imu_embedding
(its own small gyro back end), the IMU-task hook, the frame hook and the built-in
autostart (evr_builtin, without a menu choice); no e-VR hooks, no stabilizer, no
menu framework. Mutually exclusive with gyro-evr (build.resolve_presets): both
need the one IMU, the one IMU-task hook and the one built-in module cell, and the
built-in module has 32 KB.

The payload is pre-built in imu_embedding_payload.py by tools/build_imu_embedding.py.

Clip start / end are polled, not hooked: the movie writer state behind
MOVFS_HOLDER (research/imu_embedding/imu_embedding_movfs.py runs the stock
routines that change it). The stock words and code the poll reads are checked
below; nothing there is patched.

Start: the IMU-task hook requests the built-in copy while a clip is open. A camera
that boots in photo mode never opens a clip, so the escape hatch (Setup -> Firmware
version) is unchanged.
"""
from ...assembly import assemble, constant, jump
from . import builtin as evr_builtin
from ..modules import imu_hook

MOVFS_HOLDER = 0xC1810EE4      # -> S: [0] open files, [1] newest id; ctx(id) = S + id*0x88 + 0x3F0
CTX_STRIDE, CTX_BASE, CTX_PATH = 0x88, 0x3F0, 0x64
MAX_FILES = 10
RECORDER = 0xC1F696D4          # movie recorder context (0x102AD722); frame width at +0x15C
# Stock literals that hold MOVFS_HOLDER: the writer's init (0x102CAFD8), clip start
# (0x102CAA26), finalise (0x102CA21A) and the context helpers (0x102CB4D2).
HOLDER_LITERALS = (0x102CB3C0, 0x102CAD0C, 0x102CA4A4, 0x102CB530)
RECORDER_LITERAL = 0x102ADAA4
# 0x102CB48E ctx(id): r1 = S; id <= S[2] ? S + id*17*8 + 0x3F0 : 0
CTX_FN = 0x102CB48E
CTX_FN_BYTES = bytes.fromhex('284909688a68824206db00eb001001ebc00000f57c707047')
# 0x102CAAF6: mov r0, fp (ctx + 0x64, the copied path); bl 0x102EB8B6 open(path, ctx)
OPEN_CALL = 0x102CAAF6
OPEN_CALL_BYTES = bytes.fromhex('584620f0ddfe')
OPEN_NEXT = 0x102CA4C8        # the same call for the next file of a clip (0x102CA3B2)
OPEN_NEXT_BYTES = bytes.fromhex('404621f0f4f9')
SIZES = dict(imu=160, frame=112)
# The frame hook: 0x1015DF9E calls the per-frame routine 0x102872F8 (through the
# thunk 0x104762A8) for frames whose metadata starts with 1. We hook the call-free
# 10-byte guard right before it at 0x1015E6DA:
#   ldr.w r0, [r4, #0x144]; ldrb r0, [r0]; cmp r0, #1; bne 0x1015E6F6
# so loading cannot return into the jump. When byte 0 == 1, the stub makes the
# stock call, hands [r4 + 0x144] to imu_frame_hook, and goes on at 0x1015E6F6.
FRAME_SITE = 0x1015E6DA
FRAME_STOCK = bytes.fromhex('d4f84401' '0078' '0128' '08d1')
FRAME_ROUTINE = 0x104762A8     # the stock thunk the site calls (b.w 0x102872F8)
FRAME_RESUME = 0x1015E6F6
FRAME_META = 0x144


def _payload():
    from .imu_embedding_payload import CODE, SHA256, SIZE, FRAME_HOOK
    if len(CODE) != SIZE:
        raise ValueError('imu-embedding payload is truncated')
    return CODE, SHA256, SIZE, FRAME_HOOK


def layout():
    return evr_builtin.layout(_payload()[2])


def check_stock(image):
    """The movie writer words and code the log polls must be the C 1.20 ones."""
    for literal in HOLDER_LITERALS:
        if image.words(literal, 1) != (MOVFS_HOLDER,):
            raise ValueError('Unexpected movie writer state literal')
    if image.words(RECORDER_LITERAL, 1) != (RECORDER,):
        raise ValueError('Unexpected movie recorder context literal')
    if image.read(CTX_FN, len(CTX_FN_BYTES)) != CTX_FN_BYTES:
        raise ValueError('Unexpected movie writer context lookup')
    if (image.read(OPEN_CALL, len(OPEN_CALL_BYTES)) != OPEN_CALL_BYTES or
            image.read(OPEN_NEXT, len(OPEN_NEXT_BYTES)) != OPEN_NEXT_BYTES):
        raise ValueError('Unexpected movie file open call')
    if image.words(MOVFS_HOLDER, 1) != (0,):
        raise ValueError('Movie writer state pointer is not zero in stock data')
    if image.read(FRAME_SITE, len(FRAME_STOCK)) != FRAME_STOCK:
        raise ValueError('Unexpected bytes at the frame hook site')


def frame_source(hook_offset, slot_offset):
    """The frame hook stub: the stock call, then the module, only when AUTO_CELL holds its block
    (an address, not 0 / REQUESTED / BUSY / FAILED) and the block's run handler slot
    is set: evr_builtin publishes the block before the code is synced and entered,
    and the entry fills the slot after that."""
    c = constant
    return f'''
        ldr.w r0,[r4,#{FRAME_META}];
        ldrb r0,[r0];
        cmp r0,#1;
        bne done;
        mov r0,r4;
        ldr.w r12,={FRAME_ROUTINE | 1}; blx r12;
        {c('r0', evr_builtin.AUTO_CELL)} ldr r0,[r0];
        lsrs r1,r0,#28; cmp r1,#0xC; bne done;
        tst r0,#7; bne done;
        {c('r1', slot_offset)} ldr r1,[r0,r1]; tst r1,#1; beq done;
        {c('r1', hook_offset | 1)} add r1,r0;
        ldr.w r0,[r4,#{FRAME_META}];
        blx r1;
        done: ldr.w pc,={FRAME_RESUME | 1};
    '''


def imu_source(autostart, tracker=None, extra=None):
    """imu_hook's IMU-task hook with one more autostart trigger: while the module
    is not armed and no request is pending, an open clip (1..10 open files in the
    movie writer) requests the built-in copy as the e-VR hook does.

    tracker / extra: the built-in Enhanced AF-C loader (af-tracker) and the every-tick
    call (net-priority) when they are built too; the one IMU stub then runs their part
    (imu_hook.tracker_tail) after this one, as imu_hook's own stub does."""
    c = constant
    return f'''
        push {{r4, r5}};
        ldr.w r12, ={imu_hook.ACCEL_READ | 1}; blx r12;
        mov r4, r0;
        {c('r3', imu_hook.IMU_CELL)} ldr r3, [r3];
        cmp r3, #0; beq idle;
        blx r3;
        b stock;
        idle: cmp r4, #1; bne stock;
        {c('r3', evr_builtin.AUTO_CELL)} ldr r2, [r3];
        cmp r2, #{evr_builtin.REQUESTED}; beq start;
        cmp r2, #0; bne stock;
        {c('r2', MOVFS_HOLDER)} ldr r2, [r2];
        cmp r2, #0; beq stock;
        ldr r2, [r2]; cmp r2, #0; beq stock; cmp r2, #{MAX_FILES}; bhi stock;
        movs r2, #{evr_builtin.REQUESTED}; str r2, [r3];
        start: ldr.w r12, ={autostart | 1}; blx r12;
        stock: {imu_hook.tracker_tail(tracker, extra, done='tail_done')}
        tail_done: mov r0, r4;
        pop {{r4, r5}};
        cmp r0, #1; bne failed;
        ldr.w pc, ={imu_hook.SUCCESS | 1};
        failed: ldr.w pc, ={imu_hook.FAILURE | 1};
    '''


def add(plan):
    """imu-embedding (never together with gyro-evr: build.resolve_presets refuses it)."""
    code, sha, size, hook_offset = _payload()
    check_stock(plan.image)
    if plan.image.read(imu_hook.SITE, len(imu_hook.STOCK)) != imu_hook.STOCK:
        raise ValueError('Unexpected stock bytes at the IMU hook site')
    if plan.image.words(imu_hook.IMU_CELL, 1) != (0,):
        raise ValueError('IMU hook cell is not zero in stock data')
    started = evr_builtin.add(plan, code)
    tracker, extra = getattr(plan, 'imu_tracker', None), imu_hook.extras(plan)
    stub_size = SIZES['imu'] + (96 if tracker else 0) + 16 * len(extra)
    stub = plan.alloc(bytes(stub_size))
    raw = assemble(imu_source(started['autostart'], tracker, extra), stub, stub_size)
    for target in (imu_hook.ACCEL_READ, imu_hook.SUCCESS, imu_hook.FAILURE, started['autostart']) + \
            ((tracker,) if tracker else ()) + extra:
        if (target | 1).to_bytes(4, 'little') not in raw:
            raise ValueError('imu-embedding IMU hook lost a stock call or branch target')
    plan.put(stub, raw)
    plan.edit(imu_hook.SITE, jump(imu_hook.SITE, stub, 8), 'imu-task-hook', expected=imu_hook.STOCK)
    if not 0 < hook_offset < len(code) or hook_offset & 1:
        raise ValueError('imu_frame_hook offset is outside the payload')
    frame = plan.alloc(bytes(SIZES['frame']))
    raw = assemble(frame_source(hook_offset, started['layout']['slot']), frame, SIZES['frame'])
    for target in (FRAME_ROUTINE, FRAME_RESUME):
        if (target | 1).to_bytes(4, 'little') not in raw:
            raise ValueError('imu-embedding frame hook lost the stock call or its return')
    plan.put(frame, raw)
    plan.edit(FRAME_SITE, jump(FRAME_SITE, frame, len(FRAME_STOCK)), 'frame-hook', expected=FRAME_STOCK)
    plan.features['imu_hook'] = dict(
        site=hex(imu_hook.SITE), code=hex(stub), cell=hex(imu_hook.IMU_CELL),
        callback='cb(stock_accel_result r0) in the stock IMU task after its accel read',
        dormant='Stock call and branches run unchanged while the cell is zero',
        autostart='an open movie clip',
        **(dict(tracker_cell=hex(imu_hook.TRK_CELL), tracker_loader=hex(tracker)) if tracker else {}),
        **(dict(every_tick=[hex(e) for e in extra]) if extra else {}))
    plan.features['imu_embedding'] = dict(
        payload_sha256=sha, payload_bytes=size, source='modules/imu_embedding/imu_embedding.c',
        excludes='gyro-evr (one IMU, IMU-task hook and built-in module)',
        output='Gyroflow protobuf track (meta / gpmd, "GyroflowTelemetry") appended to the clip '
               'after the stock writer closes it: an mdat of the samples and a second moov holding '
               'only the trak; the stock file is unchanged (the camera rejects a changed moov); no sidecar',
        temp_file='DSC_nnnn.~GY next to the clip while recording (removed after the track is added)',
        diagnostics='off by default; with A:\\WL-GLOG.ON on the card when a clip opens: A:\\WL-GLOG-DSC_nnnn.TXT (WL-GLOG 3), one per clip',
        focal_length='per frame from the focal length the screen shows (0xC2016DE4, 0.1 mm), or the clip\'s '
                     'FocalLength tag (NCTG 0x0110920A) for the whole clip when that is missing or does not match',
        exposure_time='per frame from the frame metadata (+0x2B00, 192 * log2(1 / s)), or the clip\'s '
                      'ExposureTime tag (NCTG 0x0110829A) for the whole clip when that is missing or does not match',
        always_on=True, menu=None,
        clip_detection=dict(holder=hex(MOVFS_HOLDER), open_files='S[0]', newest_id='S[1]',
                            context=f'S + id*{CTX_STRIDE:#x} + {CTX_BASE:#x}', path=f'ctx + {CTX_PATH:#x}',
                            hooked=False),
        imu_hook=hex(stub | 1),
        frame_hook=dict(site=hex(FRAME_SITE), code=hex(frame | 1), module_entry=hex(hook_offset),
                        meta=f'[r4 + {FRAME_META:#x}]', stock_call=hex(FRAME_ROUTINE | 1),
                        resume=hex(FRAME_RESUME | 1),
                        dormant='Calls only the stock routine until the built-in module is entered'),
        track=dict(format='telemetry-parser gyroflow.proto, protocol 1, one Main per video frame',
                   imu_orientation='XYZ (checked in Gyroflow against camera clips, 2026-11-22)',
                   imu_units='gyro deg/s, accel m/s^2, sample_timestamp_us from the clip\'s first frame',
                   per_frame='start/end timestamp (first / last row readout: one capture period + 11 ms '
                             '(1080p) / 18.6 ms (4K) after the stock frame time, -/+ half the readout), '
                             'frame number, exposure time, crop, focal length',
                   rate_hz='200'),
        camera_verified=False)
    return started
