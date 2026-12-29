# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Gyro e-VR: in-body gyroscope stabilization and optional Gyroflow metadata track, built in.

What it installs (all dormant at boot, every cell is zero in stock data):
  * evr_hook (request=True): the e-VR result hooks on both VrMx paths. With no
    module running, the path-1 hook asks once for the built-in copy.
  * evr_builtin: the unified module code (modules/gyro_evr, EVR_PRODUCT build,
    including gyroflow_embed.inc), its autostart routine and the get_property
    shim for the Gyro e-VR menu page (e-VR mode + Gyroflow data switch).
  * imu_hook (autostart, clip_trigger=True): after a good stock accelerometer read
    with the request pending — or an open movie clip — starts the built-in copy
    in the IMU task (the task that owns I2C).
  * frame-hook (0x1015E6E4): feeds per-frame timestamps, focal length and exposure
    into the module's Gyroflow ring once the built-in copy is running.
  * frames: the AF / subject frames are mapped into the live view enlarged by the
    stabilizer's extra crop (features/gyro/frames.py).
The Gyro e-VR menu page itself is features/gyro/ui.py (in the extension menu).

Behaviour on the camera (menu: Standard / Enhanced / Native crop / OFF + Gyroflow data ON/OFF)
  * Electronic VR on: gyro stabilization with the chosen crop: yaw/pitch/roll,
    stock IMU period 10 ms, lens-VR cooperation (lens VR on -> the lens keeps
    yaw/pitch, gyro keeps roll).
  * Gyroflow data ON: records 200 Hz gyro + accelerometer + per-frame focal length
    and exposure into a Gyroflow protobuf track appended to each clip after close,
    sharing the same ICM-42605 backend and FIFO drain (works with e-VR on or off).
  * Both OFF (or idle): no gyro reads, IMU registers and period back to stock.
  * Escape hatch: a camera that boots in photo mode never starts it, so Setup -> Firmware version stays reachable.
  * Power off resets every hook and the IMU period.
"""
from ...assembly import assemble, jump
from . import builtin as evr_builtin, frames, imu_embedding as gf
from ..modules import evr_hook, imu_hook
from .payload import CODE, FRAME_HOOK, SHA256, SIZE


def layout():
    return evr_builtin.layout(len(CODE))


def add(plan, install_imu=True):
    """install_imu=False: the AF-C tracker (built after this) installs the one IMU
    stub for both and takes started['autostart'] from plan.gyro_autostart."""
    if len(CODE) != SIZE:
        raise ValueError('gyro e-VR payload is truncated')
    if not 0 < FRAME_HOOK < len(CODE) or FRAME_HOOK & 1:
        raise ValueError('imu_frame_hook offset is outside the gyro e-VR payload')
    gf.check_stock(plan.image)
    evr_hook.add(plan, request=True)
    started = evr_builtin.add(plan, CODE, choice=getattr(plan, 'gyro_choice', None))
    if install_imu:
        imu_hook.add(plan, autostart=started['autostart'], clip_trigger=True)
    else:
        plan.gyro_autostart = started['autostart']
    frame = plan.alloc(bytes(gf.SIZES['frame']))
    raw = assemble(gf.frame_source(FRAME_HOOK, started['layout']['slot']), frame, gf.SIZES['frame'])
    for target in (gf.FRAME_ROUTINE, gf.FRAME_RESUME):
        if (target | 1).to_bytes(4, 'little') not in raw:
            raise ValueError('gyro-evr frame hook lost the stock call or its return')
    plan.put(frame, raw)
    plan.edit(gf.FRAME_SITE, jump(gf.FRAME_SITE, frame, len(gf.FRAME_STOCK)), 'frame-hook', expected=gf.FRAME_STOCK)
    frames.add(plan, SIZE)
    plan.features['gyro_evr'] = dict(payload_sha256=SHA256, payload_bytes=SIZE,
                                     source='modules/gyro_evr/gyro_evr.c (-DEVR_PRODUCT)')
    plan.features['imu_embedding'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE,
        source='modules/gyro_evr/gyroflow_embed.inc (shared gyro-evr backend)',
        output='Gyroflow protobuf track (meta / gpmd, "GyroflowTelemetry") appended to the clip '
               'after the stock writer closes it: an mdat of the samples and a second moov holding '
               'only the trak; the stock file is unchanged (the camera rejects a changed moov); no sidecar',
        temp_file='DSC_nnnn.~GY next to the clip while recording (removed after the track is added)',
        diagnostics='off by default; with A:\\WL-GLOG.ON on the card when a clip opens: A:\\WL-GLOG-DSC_nnnn.TXT (WL-GLOG 3), one per clip',
        always_on=False, menu='Gyro e-VR -> Gyroflow data',
        clip_detection=dict(holder=hex(gf.MOVFS_HOLDER), open_files='S[0]', newest_id='S[1]',
                            context=f'S + id*{gf.CTX_STRIDE:#x} + {gf.CTX_BASE:#x}', path=f'ctx + {gf.CTX_PATH:#x}',
                            hooked=False),
        frame_hook=dict(site=hex(gf.FRAME_SITE), code=hex(frame | 1), module_entry=hex(FRAME_HOOK),
                        meta=f'[r4 + {gf.FRAME_META:#x}]', stock_call=hex(gf.FRAME_ROUTINE | 1),
                        resume=hex(gf.FRAME_RESUME | 1),
                        dormant='Calls only the stock routine until the built-in module is entered'),
        track=dict(format='telemetry-parser gyroflow.proto, protocol 1, one Main per video frame',
                   imu_orientation='XYZ (checked in Gyroflow against camera clips, 2026-11-22)',
                   imu_units='gyro deg/s, accel m/s^2, sample_timestamp_us from the clip\'s first frame',
                   rate_hz='200'),
        camera_verified=False)
    return started
