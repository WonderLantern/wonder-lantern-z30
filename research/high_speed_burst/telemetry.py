# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Audit a final C20 or C30 C3B1 log, measuring capture separately from file completion.

The v28 log has 96 compact entries but only 26 detailed profiles. Event times
in milliseconds are relative to the first TG edge. Raw ticks use the 48 MHz timer.
"""

import argparse
import hashlib
import io
import json
import struct
import zlib
from itertools import pairwise
from pathlib import Path
from statistics import median

R03 = 0x26122932
R04 = 0x26122933
R05 = 0x26122934
R06 = 0x26122935
R07 = 0x26122936
R08 = 0x26123001
R09 = 0x26123002
R10 = 0x26123003
DUAL20, DUAL30 = 0x27010120, 0x27010130
RESERVE20 = (0x27010320, 0x27010420, 0x27010520)
DEEP30 = (0x27010430, 0x27010530)
FULL = {
    0x27010220: (7348, 100),
    0x27010230: (4898, 46),
    0x27010330: (4898, 46),
    **dict.fromkeys(DEEP30, (4898, 54)),
    **dict.fromkeys(RESERVE20, (7348, 100)),
}
GUARDED = (R06, R07, R08, R09, R10, DUAL20, DUAL30)
WINDOW_LIMITS = {R09: 5, R10: 2}
FINDER = (R05, *GUARDED)
OVERLAPPED = (R03, R04, *FINDER)
C30_LIMITS = {
    0x26122930: 20,
    0x26122931: 20,
    R03: 40,
    R04: 40,
    R05: 40,
    R06: 40,
    R07: 46,
    R08: 46,
    R09: 46,
    R10: 46,
    DUAL30: 46,
}
LINES = {
    0x2612287E: 7348,
    0x26122920: 7348,
    0x26122921: 7348,
    DUAL20: 7348,
    **dict.fromkeys(C30_LIMITS, 4898),
}
PROFILES = 26
CAPACITY = 96
DIAG = 124 + PROFILES * 80 + 432
CROSS = DIAG + 536
PROOF = DIAG + 1880
LENGTH = PROOF + 32 + 16 * CAPACITY + 4
FULL_CAPACITY = 104
FULL_LENGTH = PROOF + 32 + 16 * FULL_CAPACITY + 4
TICKS_MS = 48_000
MASK = 0xFFFFFFFF
EDGE_TOLERANCE = 960  # 20 us at 48 MHz
ACTIVE_TICKS = (3728 * 980 + 2) // 3  # Earliest permitted Group 0 ACK


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _paired_metrics(row, origin, last_end, tail_count, tail_start, last_jpeg):
    """Decode cross[11]. From R09 this covers the first grant and submission, last release and restart."""
    count, grant, release, restored, rc, fallbacks, first, valid = row
    _require(count <= tail_count, 'Paired retirements exceed tail frames')
    granted = bool(grant)
    _require(granted or not any((count, release, first)), 'Paired activity without grant')
    _require(not count or first, 'Missing first paired submission')
    # pair_update can stop the finder, decline a grant, then restart it.
    # In that case only the restart fields are populated.
    needs_restore = bool(granted or restored or rc or valid)

    def relative(tick):
        return ((tick - origin) & MASK) / TICKS_MS if tick else None

    # Order elapsed ticks, never the absolute low words across timer wrap.
    events = [(tick - origin) & MASK for tick in (grant, first, release, restored) if tick]
    _require(not events or events[0] >= last_end, 'Paired grant before final DMA END')
    _require(all(a <= b for a, b in pairwise(events)), 'Paired events out of order')
    if first:
        _require(tail_start is not None and tail_start <= ((first - origin) & MASK) < last_jpeg, 'Invalid paired start')
    restored_ok = bool((release or not granted) and restored and rc == 0x100 and valid >= 2) if needs_restore else None
    return {
        'paired_frames': count,
        'single_tail_frames': tail_count - count,
        'paired_granted': granted,
        'paired_grant_tick': grant,
        'paired_release_tick': release,
        'paired_restored_tick': restored,
        'paired_restore_rc': rc,
        'paired_fallbacks': fallbacks,
        'paired_first_tick': first,
        'paired_evf_frames': valid,
        'paired_restored': restored_ok,
        'paired_grant_ms': relative(grant),
        'paired_first_ms': relative(first),
        'paired_release_ms': relative(release),
        'paired_restored_ms': relative(restored),
        'paired_grant_to_release_ms': ((release - grant) & MASK) / TICKS_MS if release else None,
        'paired_first_to_release_ms': ((release - first) & MASK) / TICKS_MS if first and release else None,
        'paired_restore_ms': ((restored - release) & MASK) / TICKS_MS if release and restored else None,
    }


def _window_metrics(row, paired, build):
    """Use cross[12] to separate cumulative loan time from the span across restarts."""
    stops, grants, restores, longest, total, peak, wait, minimum = row
    count = paired['paired_frames']
    _require(grants <= stops and restores <= stops, 'Invalid paired stop or restart counts')
    _require(bool(grants) == paired['paired_granted'], 'Paired grant count disagrees with clock')
    _require(peak <= min(count, WINDOW_LIMITS[build]) and count <= grants * peak, 'Invalid paired frames per window')
    # R10 reserves the final 80 ms of the 175 ms window for completion.
    # A job already in flight can legitimately delay release past the window.
    _require(longest <= total <= grants * longest, 'Invalid paired window durations')
    release = paired['paired_release_tick']
    span = ((release - paired['paired_grant_tick']) & MASK) if release else None
    if span is not None:
        _require(0 < total <= span, 'Paired occupancy exceeds grant span or is missing')
    # A stop can be denied a grant and still needs a confirmed finder restart.
    # Keep failed restorations in the offline report, but never signal a safe rearm.
    restored = paired['paired_restored']
    if stops or restored is not None or wait or minimum:
        restored = bool(restored and stops == restores > 0 and 2 <= minimum <= paired['paired_evf_frames'])
    return {
        'paired_stops': stops,
        'paired_grants': grants,
        'paired_restores': restores,
        'paired_max_window_ticks': longest,
        'paired_total_window_ticks': total,
        'paired_max_window_frames': peak,
        'paired_window_frame_limit': WINDOW_LIMITS[build],
        'paired_restore_wait_ticks': wait,
        'paired_min_evf_frames': minimum,
        'paired_max_window_ms': longest / TICKS_MS,
        'paired_total_window_ms': total / TICKS_MS,
        'paired_between_windows_ms': (span - total) / TICKS_MS if span is not None else None,
        'paired_restore_wait_ms': wait / TICKS_MS,
        'paired_restored': restored,
    }


def summarize(raw: bytes) -> dict:
    """Return measurements for a completed batch or raise ValueError on inconsistent evidence."""
    full = len(raw) == FULL_LENGTH
    capacity = FULL_CAPACITY if full else CAPACITY
    _require(full or len(raw) == LENGTH, f'Expected a v28 or v29 C3B1 log, got {len(raw)} bytes')

    def words(offset, count):
        return struct.unpack_from(f'<{count}I', raw, offset)

    crc = zlib.crc32(raw[:-4])
    _require(crc == words(len(raw) - 4, 1)[0], 'C3B1 CRC mismatch')
    header = words(0, 31)
    _require(
        header[:2] == (0x31423343, 29 if full else 28) and header[2] in (FULL if full else LINES),
        'Unsupported C3B1 magic, version or build',
    )
    _require(header[29] < (1000 if full else 100), 'Unknown batch number')
    lines = FULL[header[2]][0] if full else LINES[header[2]]
    period = (lines * 980 + 1) // 3  # 490 sensor clocks per line, 48/72 MHz timestamp ratio
    target, n = header[4:6]
    _require(
        2 <= n <= target <= (FULL[header[2]][1] if full else capacity),
        f'Invalid burst count {n}/{target} for rate measurement',
    )
    if lines == 4898 and not full:
        cap = C30_LIMITS[header[2]]
        _require(target <= cap, f'C30 target exceeds the {cap}-frame experimental limit')
    diag = words(DIAG, 48)
    _require(header[3] == 3 and not header[27] and not any(diag[:3]), 'Not a clean ST_SAVED final log')
    ctl = words(DIAG + 1816, 16)
    _require(ctl[0] == 0x53555331 and ctl[1:7] == (n,) * 6, 'Incomplete capture or processing counts')
    _require(ctl[8] in (1, 2) and not ctl[9] and not diag[46], 'Controller error or abnormal stop')
    raw_limit = 25 if header[2] in DEEP30 else 23
    _require(
        0 < ctl[10] <= min(n, raw_limit) and 0 < ctl[11] <= (4 if full else 2) and 0 < ctl[12] <= n,
        'Invalid peak queue depths',
    )
    _require(ctl[13:15] == (0, lines) and diag[43:45] == (period, EDGE_TOLERANCE), 'Unexpected TG timing')
    _require(diag[25:29] == (490, 490, lines, lines), 'Unexpected TG bank configuration')
    _require(diag[31:33] == (n, n), 'Inconsistent G0 queued or notified counts')
    fifo = words(DIAG + 1680, 8)
    span = 70 * 3459072 if full else 235216896
    if header[2] in RESERVE20:
        span += 4 * 31314432
        _require(ctl[10] <= 19 and fifo[1] <= n, 'Invalid C20 reserve accounting')
    _require(fifo[4:] == (n, n, 0, 0) and 0 < fifo[3] <= fifo[2] == span, 'Bad FIFO accounting or quarantine')
    request, ack, g0, returned, jpg_stop, sd_stop, first_sd, last_sd = words(PROOF, 8)
    _require(g0 == returned == 1 and sd_stop <= jpg_stop <= n, 'Incomplete G0 stop or resource return')

    # A burst is shorter than a timer wrap. Convert each event to elapsed ticks
    # before comparing it with any other event, including STOP and handoff.
    edge, end, sizes, close = (words(PROOF + 32 + col * capacity * 4, n) for col in range(4))
    origin = edge[0]

    def elapsed(tick):
        return (tick - origin) & MASK

    edges, ends, closes = ([elapsed(t) for t in column] for column in (edge, end, close))
    _require(origin == diag[45] and elapsed(last_sd) == max(closes), 'Inconsistent first edge or last close')
    _require(sum(sizes) == header[28] and all(600 <= x <= 6_711_180 for x in sizes), 'Invalid JPEG byte counts')
    if not full:
        _require(all(a < b for a, b in pairwise(closes)), 'File close timestamps out of order')
    _require(all(e < d < e + period and d < c for e, d, c in zip(edges, ends, closes)), 'Invalid DMA or close time')

    # Some v89 ISR observations are late. Only accept a late edge with the
    # firmware's matching confirmation and an independently on-time DMA END.
    due = [(i * lines * 980 + 1) // 3 for i in range(n)]
    errors = [e - t for e, t in zip(edges, due)]
    late = [i for i, err in enumerate(errors) if err > EDGE_TOLERANCE]
    if full:
        # v29 closes by queue sequence, while proof[] and filenames use capture generation.
        # The v28 per-profile overlap assumptions no longer apply with two JPEG engines.
        _require(min(errors) >= -EDGE_TOLERANCE and max(errors) <= 120 * 48, 'TG phase out of range')
        _require(all(abs(ends[i] - due[i] - 26785 * 48) <= 960 for i in late), 'Late TG lacks DMA confirmation')
        _require(ends[-1] <= elapsed(request) < elapsed(ack) < edges[-1] + period, 'Invalid G0 ACK')
        _require(elapsed(first_sd) < min(closes) and len(set(closes)) == n, 'Invalid close times')
        return dict(
            build=hex(header[2]),
            batch=header[29],
            frames=n,
            target=target,
            lines=lines,
            period_ticks=period,
            crc32=f'{crc:08x}',
            fps=(n - 1) * 48000000 / edges[-1],
            sizes=list(sizes),
            total_bytes=sum(sizes),
            max_raw=ctl[10],
            max_yc=ctl[11],
            max_jpeg=ctl[12],
            fifo_high=fifo[3],
            tail_slots=2,
            evf_recfg_done=diag[41] == 1,
            reserve_frames=fifo[1] if header[2] in RESERVE20 else 0,
            stop=ctl[8],
            edge_ms=[e / TICKS_MS for e in edges],
            end_ms=[e / TICKS_MS for e in ends],
            close_ms=[c / TICKS_MS for c in closes],
            close_order=sorted(range(n), key=closes.__getitem__),
            last_close_ms=max(closes) / TICKS_MS,
            drain_ms=(max(closes) - edges[-1]) / TICKS_MS,
        )
    witness = words(CROSS + 14 * 32, 5)
    _require(min(errors) >= -EDGE_TOLERANCE and max(errors) <= 120 * 48, 'TG phase out of range')
    _require(witness == (len(late), len(late), 0, 0, 0), 'Unconfirmed late TG observation')
    for index, i in enumerate(late):
        _require(abs(ends[i] - due[i] - 26785 * 48) <= 960, 'Late TG lacks an on-time DMA END')
        if index >= len(late) - 8:  # Only the last eight confirmations remain in the ring.
            record = words(CROSS + (15 + index % 8) * 32, 8)
            _require(record[0] == i and record[2] == edge[i] and record[6:] == (end[i], 1), 'Bad late TG record')

    native = words(CROSS + 8 * 32, 16)
    handoff = words(CROSS, 12)
    _require(handoff[4] + handoff[11] == n and handoff[5] <= handoff[4], 'Invalid foreground or tail counts')
    _require(native[2:8] == (request, 1, n, 1, 0x100B3EA7, n - 1), 'Native stop transaction mismatch')
    _require(not native[13] and not native[15], 'Native writer or handoff error')
    ack_after_last = elapsed(ack) - edges[-1]
    ack_margin = period - EDGE_TOLERANCE - ack_after_last
    _require(native[10] & 0xE == 8 and ack_after_last >= ACTIVE_TICKS and ack_margin > 0, 'Invalid Group 0 ACK')
    _require(
        edges[-1] < elapsed(native[0]) < ends[-1] <= elapsed(native[1]) <= elapsed(request) < elapsed(ack),
        'Invalid OFF/END/policy/request/ack order',
    )
    start, finish = struct.unpack_from('<QQ', raw, 80)
    wall = finish - start
    first_write = elapsed(first_sd)
    last_jpeg = elapsed(words(CROSS + 2 * 32 + 16, 1)[0])
    _require(0 < wall <= MASK and elapsed(start) + wall == elapsed(finish), 'Invalid SD pipeline clock')
    _require(elapsed(start) <= first_write < closes[0] <= closes[-1] <= elapsed(finish), 'Invalid SD window')
    _require(ends[-1] < last_jpeg < closes[-1], 'Invalid last JPEG timestamp')

    mipu_start, mipu, jpeg, sd, attempts = [], [], [], [], []
    io_ticks = [0, 0, 0]
    overlap = []
    jpeg_ends = []
    prev_jpeg_start = 0
    for i in range(min(n, PROFILES)):
        row = words(124 + i * 80, 20)
        _require(row[3] == 1 and not row[7] and not row[11] and row[12] == sizes[i], f'Frame {i} job failed')
        _require(row[16] & 0x200 and not row[16] >> 16, f'Frame {i} JPEG guard missing or changed')
        _require(
            ends[i] <= elapsed(row[0]) < elapsed(row[1]) <= elapsed(row[4]) < elapsed(row[5]) < closes[i]
            and elapsed(row[1]) - elapsed(row[0]) == row[2]
            and elapsed(row[5]) - elapsed(row[4]) == row[6]
            and 0 < sum(row[8:11]) <= closes[i] - elapsed(row[5]),
            f'Frame {i} timing mismatch',
        )
        mipu_start.append(elapsed(row[0]) / TICKS_MS)
        mipu.append(row[2] / TICKS_MS)
        jpeg.append(row[6] / TICKS_MS)
        sd.append(sum(row[8:11]) / TICKS_MS)
        attempts.append(row[13])
        for k in range(3):
            io_ticks[k] += row[8 + k]
        if header[2] in OVERLAPPED:
            _require(row[14] == i % 2, f'Frame {i} unexpected Y/C slot')
            if i >= 2:
                _require(jpeg_ends[i - 2] <= elapsed(row[0]), f'Frame {i} Y/C slot still in use')
        if i > handoff[4]:
            overlap.append(max(0, min(elapsed(row[1]), jpeg_ends[-1]) - max(elapsed(row[0]), prev_jpeg_start)))
        prev_jpeg_start = elapsed(row[4])
        jpeg_ends.append(elapsed(row[5]))

    # v89 through R02 provide I/O timings for only the first 26 files.
    # R03 onward also accumulate all successful JPEG opens, writes and closes.
    covered = len(sd)
    tail_slots = None
    if header[2] in OVERLAPPED:
        *totals, tail_slots = words(CROSS + 3 * 32, 4)
        _require(tail_slots in (1, 2), 'Unknown Q1 schedule')
        _require(tail_slots == 2 or not any(overlap), 'Serial Q1 jobs overlap')
        _require(all(a >= b for a, b in zip(totals, io_ticks)), 'I/O totals smaller than detailed sample')
        _require(covered == n or totals[1] > io_ticks[1], 'Missing unprofiled writes')
        _require(n > PROFILES or totals == io_ticks, 'I/O totals mismatch')
        io_ticks, covered = totals, n
    io_bytes = sum(sizes[:covered])
    _require(0 < io_ticks[1] <= sum(io_ticks) <= closes[covered - 1] - first_write, 'Invalid file service time')
    q1_start = elapsed(handoff[10]) if handoff[11] else None
    if q1_start is not None:
        _require(ends[-1] <= q1_start < last_jpeg, 'Invalid tail clock')
    tail_ms = (last_jpeg - q1_start) / TICKS_MS / handoff[11] if q1_start is not None else None
    paired = {}
    if header[2] == R08 or header[2] in WINDOW_LIMITS:
        paired = _paired_metrics(words(CROSS + 11 * 32, 8), origin, ends[-1], handoff[11], q1_start, last_jpeg)
        if header[2] in WINDOW_LIMITS:
            paired.update(_window_metrics(words(CROSS + 12 * 32, 8), paired, header[2]))

    intervals = [b - a for a, b in pairwise(edges)]
    end_errors = [b - a - period for a, b in pairwise(ends)]
    # R05 onward report reconfiguration independently of capture and file completion.
    # A completed call does not establish the brightness of the restored image.
    has_recfg = header[2] in FINDER
    return {
        'build': hex(header[2]),
        'evf_recfg_done': diag[41] == 1 if has_recfg else None,
        'evf_recfg_wait_ticks': diag[40] if has_recfg else None,
        'evf_recfg_wait_ms': diag[40] / TICKS_MS if has_recfg else None,
        'hook_d_recfg_ret': header[26] if has_recfg else None,
        'new_photo': bool(words(CROSS + 32 + 6 * 4, 1)[0]) if header[2] in GUARDED else None,
        'crc32': f'{crc:08x}',
        'batch': header[29],
        'frames': n,
        'target': target,
        'lines': lines,
        'period_ticks': period,
        'ack_after_last_ms': ack_after_last / TICKS_MS,
        'ack_margin_ms': ack_margin / TICKS_MS,
        'q0_frames': handoff[4],
        # Keep the historical q1_* keys. From R08 they include the paired portion of the tail.
        'q1_frames': handoff[11],
        'q1_first_ms': q1_start / TICKS_MS if q1_start is not None else None,
        'tail_frames': handoff[11],
        'tail_first_ms': q1_start / TICKS_MS if q1_start is not None else None,
        'tail_per_frame_ms': tail_ms,
        **paired,
        'stop_reason': ctl[8],  # 1 normal, 2 pressure
        'fps': (n - 1) * TICKS_MS * 1000 / edges[-1],
        'span_ms': edges[-1] / TICKS_MS,
        'interval_range_ms': [min(intervals) / TICKS_MS, max(intervals) / TICKS_MS],
        'phase_range_us': [min(errors) / 48, max(errors) / 48],
        'end_dt_error_us': [min(end_errors) / 48, max(end_errors) / 48],
        'confirmed_late': len(late),
        'edge_ms': [e / TICKS_MS for e in edges],
        'end_ms': [t / TICKS_MS for t in ends],
        'sizes': list(sizes),
        'close_ms': [c / TICKS_MS for c in closes],
        'detail_count': len(mipu),
        'mipu_start_ms': mipu_start,
        'mipu_ms': mipu,
        'jpeg_ms': jpeg,
        'attempts': attempts,
        'sd_ms': sd,
        'mipu_median_ms': median(mipu),
        'jpeg_after_first_median_ms': median(jpeg[1:]),
        'jpeg_at_stop': jpg_stop,
        'sd_at_stop': sd_stop,
        'jpeg_last_ms': last_jpeg / TICKS_MS,
        'first_sd_ms': first_write / TICKS_MS,
        'last_close_ms': closes[-1] / TICKS_MS,
        'drain_ms': (closes[-1] - edges[-1]) / TICKS_MS,
        'total_bytes': sum(sizes),
        'mean_bytes': sum(sizes) / n,
        'sd_wall_ms': wall / TICKS_MS,
        'sd_mb_s': sum(sizes) * 48 / wall,  # Decimal MB/s over the header's whole pipeline interval.
        'tail_slots': tail_slots,
        'profiled_q1_overlap_ms': [x / TICKS_MS for x in overlap],
        'q1_per_frame_ms': tail_ms,
        'io_frames': covered,
        'io_open_ms': io_ticks[0] / TICKS_MS,
        'io_write_ms': io_ticks[1] / TICKS_MS,
        'io_close_ms': io_ticks[2] / TICKS_MS,
        'write_mb_s': io_bytes * 48 / io_ticks[1],
        'active_io_mb_s': io_bytes * 48 / sum(io_ticks),
        'io_gap_ms': (closes[covered - 1] - first_write - sum(io_ticks)) / TICKS_MS,
        'first_open_to_last_close_mb_s': sum(sizes) * 48 / (closes[-1] - first_write),
        'max_raw': ctl[10],
        'max_yc': ctl[11],
        'max_jpeg': ctl[12],
        'fifo_high': fifo[3],
        'fifo_bytes': fifo[2],
        'fifo_wraps': ctl[15],
    }


def jpeg_name(batch: int, i: int, build=None) -> str:
    if build in FULL:
        return f'J{i:04}.JPG'
    if build in (DUAL20, DUAL30):
        return f'B{batch:03}/J{i:04}.JPG'
    if batch < 36:
        letter = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'[batch]
        return f'J{letter}_{i:04}.JPG'
    return f'J{batch:02}{i:03}.JPG'


def verify_jpegs(summary: dict, folder: Path) -> dict:
    """Check numbered files against a final log. Equal files cannot establish equal exposures."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError('Pillow is needed for --jpeg-dir') from exc
    batch, sizes = summary['batch'], summary['sizes']
    fingerprints = {}
    duplicates = []
    for i, size in enumerate(sizes):
        name = jpeg_name(batch, i, int(summary.get('build', '0'), 16))
        with (folder / name).open('rb') as f:
            data = f.read(size + 1)
        _require(len(data) == size, f'{name} length mismatch')
        _require(data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'), f'{name} JPEG markers')
        with Image.open(io.BytesIO(data), formats=('JPEG',)) as img:
            _require(img.size == (5568, 3712) and img.mode == 'RGB', f'{name} size or colour mode')
            img.load()
        key = hashlib.sha256(data).digest()
        if key in fingerprints:
            duplicates.append([fingerprints[key], name])
        else:
            fingerprints[key] = name
    build = int(summary.get('build', '0'), 16)
    extra = [
        jpeg_name(batch, i, build)
        for i in range(len(sizes), FULL_CAPACITY if build in FULL else CAPACITY)
        if (folder / jpeg_name(batch, i, build)).exists()
    ]
    _require(not extra, f'Unexpected files in batch {batch}: {extra}')
    return dict(decoded=len(sizes), resolution=[5568, 3712], byte_identical_pairs=duplicates)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path, help='Final C3B*.BIN from v89 or C20/C30 experiments')
    parser.add_argument('--jpeg-dir', type=Path, help='Also match, decode and compare JPEG files in this folder')
    args = parser.parse_args()
    try:
        with args.log.open('rb') as stream:
            report = summarize(stream.read(FULL_LENGTH + 1))
        if args.jpeg_dir:
            report['files'] = verify_jpegs(report, args.jpeg_dir)
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
