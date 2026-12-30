# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the v89 queue dispatcher in Unicorn, using batch 15 as a timing reference."""

import struct
from statistics import mean

from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP


LINES = {'C20': 7348, 'C30': 4898}
SHOT_LIMITS = {'C20': 96, 'C30': 46}
SPEEDS = (36.22, 46, 80, 110)  # Aggregate MB/s during active SD service, including file close.
LIMIT = 6_711_180
STOPS = {1: 'target', 2: 'raw', 3: 'fifo', 4: 'error'}


def _fit(t: dict) -> tuple[list[int], dict]:
    """Use the first 26 detailed rows for throughput. Keep the last 16 SD closes for comparison."""
    if len(t['sizes']) != 42 or t.get('batch', 15) != 15 or t.get('lines', 7348) != 7348:
        raise ValueError('The replay is calibrated to the 42-frame C20 v89 batch 15')
    sizes, closes, starts = t['sizes'], t['close_ms'], t['mipu_start_ms']
    # C3B015 handoff.first_q1_ms and handoff.processed. The first Q1 job
    # runs alongside SD transfers. Never add this interval to each close.
    q1_start, processed = t['q1_first_ms'], t['q0_frames']
    if q1_start is None or not processed or processed + t['q1_frames'] != len(sizes):
        raise ValueError('Missing Q0/Q1 handoff evidence')
    cut = t['sd_at_stop']
    n = len(t['sd_ms'])
    front_rate = sum(sizes[:cut]) / (closes[cut - 1] - t['first_sd_ms']) / 1000
    tail_rate = sum(sizes[cut:n]) / (closes[n - 1] - q1_start) / 1000
    # Include initial one-off JPEG retry and worker overhead. The MIPU
    # start interval after frame 2 reflects the two-slot pair's cadence,
    # so use it once on the JPEG side, not as another delay on both jobs.
    q0 = mean(t['mipu_ms'])
    first = t['first_sd_ms'] - starts[0] - q0
    pair = (starts[-1] - starts[2]) / (len(starts) - 3)
    q1 = (t['jpeg_last_ms'] - q1_start) / (len(sizes) - processed) - pair
    front_jpeg_end = t['first_sd_ms'] + (processed - 1) * pair
    pause = q1_start - max(front_jpeg_end, closes[cut - 1])
    dma = t['end_ms'][-1] - t['edge_ms'][-1]
    costs = [round(1000 * ms) for ms in (starts[0], q0, first, pair, q1, pause, dma)]
    return costs, {
        'lines': LINES,
        'profile_limits': SHOT_LIMITS,
        'template_ms': costs[0] / 1000,
        'q0_ms': costs[1] / 1000,
        'first_jpeg_service_ms': costs[2] / 1000,
        'pair_service_ms': costs[3] / 1000,
        'jpeg_hardware_mean_after_first_ms': round(mean(t['jpeg_ms'][1:]), 3),
        'q1_ms': costs[4] / 1000,
        'handoff_ms': costs[5] / 1000,
        'last_dma_ms': costs[6] / 1000,
        'profiled_file_io_mb_s': round(sum(sizes[:n]) / sum(t['sd_ms']) / 1000, 4),
        'front_mb_s': front_rate,
        'tail_mb_s': tail_rate,
        'pipeline_wall_mb_s': t['sd_mb_s'],
        'scope': (
            'Batch 15 sizes repeat. Synthetic TG edges, positive DMA and retirement fences, '
            'fixed service times in both modes. The speed sweep assumes active file throughput '
            'including close. The measured pipeline wall rate also includes startup and handoff. '
            'ack_ms marks entry into the Q1 drain, separate from native TG stop acknowledgement. '
            'C30 beyond 46 frames probes queue capacity outside the experimental profile. '
            'No sensor, LCD, AF, interrupt jitter, JPEG bitstream or physical card is simulated.'
        ),
    }


def _execute(code: bytes, symbols: dict[str, int], args: list[int]) -> tuple[int, ...]:
    # The flat image is linked at zero. A fresh mapping zeros all BSS,
    # including static Control, even if a previous case stopped on error.
    stop = 0x10000
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    cpu.mem_map(0, 2 * stop)
    cpu.mem_write(0, code)
    cpu.mem_write(symbols['inputs'], struct.pack('<256I', *args))
    cpu.reg_write(UC_ARM_REG_SP, 2 * stop)
    cpu.reg_write(UC_ARM_REG_LR, stop | 1)
    cpu.emu_start(symbols['replay'] | 1, stop, count=2_000_000)
    if cpu.reg_read(UC_ARM_REG_PC) != stop:
        raise RuntimeError('Controller replay did not return within the instruction budget')
    return struct.unpack('<32I', cpu.mem_read(symbols['result'], 128))


def run(code: bytes, symbols: dict[str, int], telemetry: dict) -> dict:
    """Test pressure, handoff and failure containment on the compiled Thumb controller."""
    t = telemetry
    costs, params = _fit(t)

    def case(mode, count, mb_s=None, *, jumbo=False, stall_us=0, bad_jpeg=0, bad_sd=0, slow_m=False, serial=False):
        args = [0] * 256
        args[:10] = [count, LINES[mode], *costs, bad_sd]
        args[10] = int(mode == 'C20' or serial)
        if slow_m:
            args[3] *= 2
        for i in range(count):
            size = LIMIT if jumbo else t['sizes'][i % len(t['sizes'])]
            rate = mb_s or params['front_mb_s' if i < t['sd_at_stop'] else 'tail_mb_s']
            args[16 + i] = LIMIT + 1 if i + 1 == bad_jpeg else size
            args[128 + i] = round(size / rate) + (stall_us if i == 4 else 0)
        r = _execute(code, symbols, args)
        if r[0]:
            raise RuntimeError(f'Model error {r[0]} in {mode}/{count} at {mb_s} MB/s')
        if r[9] > 23 or r[10] > 2 or r[12] > t['fifo_bytes'] or r[3] > count:
            raise AssertionError(f'Queue limit exceeded: {r}')
        if bad_sd:
            if r[1] != 7 or r[8] != bad_sd - 1 or not r[13] or not r[23] & 4:
                raise AssertionError(f'Failed file was retired: {r}')
        elif bad_jpeg:
            if r[1] != 6 or r[7] != bad_jpeg - 1 or not r[23] & 2:
                raise AssertionError(f'Oversized JPEG was published: {r}')
        elif (
            r[1]
            or not r[3]
            or len(set(r[3:9])) != 1
            or r[13]
            or r[23]
            or r[17] + r[19] != r[8]
            or (r[2] == 1) != (r[3] == count)
            or r[15] >= r[16]
            or r[20] <= r[15]
        ):
            raise AssertionError(f'Unexpected stop or incomplete drain: {r}')
        return {
            'mode': mode,
            'tail_slots': 1 if args[10] else 2,
            'requested': count,
            'sd_mb_s': mb_s,
            'stop': STOPS[r[2]],
            'above_profile_limit': count > SHOT_LIMITS[mode],
            'controller_error': r[1],
            'admitted': r[3],
            'saved': r[8],
            'max_raw': r[9],
            'max_yc': r[10],
            'max_jpeg': r[11],
            'fifo_high': r[12],
            'fifo_held': r[13],
            'fifo_wraps': r[14],
            'span_ms': r[15] / 1000,
            'last_close_ms': r[16] / 1000,
            'drain_ms': r[21] / 1000,
            'q0': r[17],
            'sd_before_ack': r[18],
            'q1': r[19],
            'ack_ms': r[20] / 1000,
            'peak_m_age_ms': r[22] / 1000,
            'jpeg_at_stop': r[24],
            'sd_at_stop': r[25],
        }

    measured = {
        k: t[k]
        for k in (
            'max_raw',
            'max_yc',
            'max_jpeg',
            'fifo_high',
            'jpeg_at_stop',
            'sd_at_stop',
            'span_ms',
            'last_close_ms',
            'drain_ms',
        )
    }
    measured.update(saved=len(t['sizes']), q0=t['q0_frames'], q1=t['q1_frames'], ack_ms=t['q1_first_ms'])
    baseline = case('C20', len(t['sizes']))
    delta = {k: round(baseline[k] - v, 4) for k, v in measured.items()}
    sweep = [
        case(mode, n, speed)
        for mode, targets in [('C20', (42, 60, 80, 96)), ('C30', (20, 26, 30, 40, 44, 46, 96))]
        for n in targets
        for speed in SPEEDS
    ]
    stress = {
        'max_jpeg_slow_sd': case('C20', 96, 12, jumbo=True),
        'sd_stall_2s_frame_5': case('C20', 96, 46, stall_us=2_000_000),
        'double_mipu_time': case('C30', 96, 110, slow_m=True),
        'sd_error_frame_7': case('C20', 42, 46, bad_sd=7),
        'oversize_jpeg_frame_3': case('C20', 42, 46, bad_jpeg=3),
        'c30_tail_sd_error': case('C30', 40, 80, bad_sd=32),
        'c30_tail_jpeg_error': case('C30', 40, 80, bad_jpeg=32),
        'c30_stalled_card': case('C30', 40, 60, stall_us=2_000_000),
    }
    if stress['max_jpeg_slow_sd']['stop'] != 'fifo' or stress['double_mipu_time']['stop'] != 'raw':
        raise AssertionError('Both pressure guards must be exercised')
    if not any(s['fifo_wraps'] >= 2 for s in sweep):
        raise AssertionError('No double wrap in the SD speed sweep')
    paired = [case('C30', 40, 74, serial=s) for s in (True, False)]
    if any(x['saved'] != 40 for x in paired) or paired[0]['drain_ms'] <= paired[1]['drain_ms']:
        raise AssertionError('C30 overlap case failed')
    return {
        'tail_comparison': paired,
        'assumptions': params,
        'calibration': {'measured': measured, 'simulated': baseline, 'delta': delta},
        'scenarios': sweep,
        'stress': stress,
    }
