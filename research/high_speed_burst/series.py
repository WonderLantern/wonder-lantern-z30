# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Audit C20 and C30 readbacks, including per-burst JPEG subdirectories."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

if __package__:
    from .telemetry import FULL, FULL_CAPACITY, OVERLAPPED, jpeg_name, summarize
else:
    from telemetry import FULL, FULL_CAPACITY, OVERLAPPED, jpeg_name, summarize


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_frame(path, size):
    from PIL import Image, ImageStat

    with path.open('rb') as handle:
        data = handle.read(size + 1)
    require(len(data) == size and data[:2] == b'\xff\xd8' and data[-2:] == b'\xff\xd9', f'Bad JPEG {path.name}')
    with Image.open(io.BytesIO(data), formats=('JPEG',)) as im:
        require(im.size == (5568, 3712) and im.mode == 'RGB', f'Wrong size or mode {path.name}')
        im.load()
        rgb = hashlib.sha256(im.tobytes()).hexdigest()
        avg = ImageStat.Stat(im.resize((696, 464), Image.Resampling.BOX).convert('L')).mean[0]
    return hashlib.sha256(data).hexdigest(), rgb, round(avg, 3)


def audit(logs, out, images=False, posts=False):
    rows, batches = [], []
    seen = set()
    digests, pixels = set(), set()
    for log in logs:
        result = summarize(log.read_bytes())
        batch = result['batch']
        n = result['frames']
        build = int(result['build'], 16)
        require(build in OVERLAPPED or build in FULL, f'Expected a supported overlapping scheduler in {log.name}')
        if build in FULL:
            valid = log.name == 'C3B.BIN' and log.parent.name == f'B{batch:03}'
            require(not posts, 'v29 uses C3B.BIN without the legacy USB post schema')
        else:
            valid = log.name == f'C3B{batch:03}.BIN'
        require(batch not in seen and valid, 'Duplicate batch or incorrect log name')
        label = log.parent.name if build in FULL else log.stem
        seen.add(batch)
        if posts:
            post = json.loads((log.parent / 'post.json').read_text(encoding='utf-8'))
            mode = json.loads((log.parent / 'mode.json').read_text(encoding='utf-8'))
            require(post['11'] == [n, n, n, n, 0, 1, 1, batch], 'Inconsistent capture, close or return count')
            require(post['5'][1:6] == [0, 3, 0, 3, 0] and not post['4'][0], 'Still busy or quarantined')
            require(post['5'][6] >= 2 and not post['14'][3], 'Missing live view evidence')
            require(post['15'][6:] == [result['target'], n] and mode['cap'] == result['target'], 'Limit mismatch')
            require(result['tail_slots'] == (1 if mode['serial'] else 2), 'Wrong scheduler')
            result.update(preview_rendered=post['13'][2], evf_frames=post['5'][6], idle=True)
        for i, size in enumerate(result['sizes']):
            name = jpeg_name(batch, i, build)
            edge = result['edge_ms'][i]
            row = [
                label,
                result['tail_slots'],
                i + 1,
                name,
                size,
                round(edge, 6),
                round(edge - result['edge_ms'][i - 1], 6) if i else '',
                round(result['end_ms'][i], 6),
                round(result['close_ms'][i], 6),
            ]
            if images:
                digest, rgb, avg = read_frame(log.parent / name, size)
                digests.add(digest)
                pixels.add(rgb)
                row.extend([avg, digest, rgb])
            rows.append(row)
        if images:
            for i in range(n, FULL_CAPACITY if build in FULL else 96):
                require(not (log.parent / jpeg_name(batch, i, build)).exists(), 'Extra JPEG in batch')
        print(label, n, result['tail_slots'], round(result['fps'], 5), round(result['drain_ms'], 2), flush=True)
        batches.append(result)
    require(batches, 'No logs')
    out.mkdir(parents=True, exist_ok=True)
    labels = ['批次', '尾段槽数', '张序', '文件', '字节', '帧边沿毫秒', '相邻间隔毫秒', 'DMA完成毫秒', '文件关闭毫秒']
    if images:
        labels += ['平均亮度', 'JPEG SHA-256', 'RGB SHA-256']
    with (out / 'frames.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(labels)
        writer.writerows(rows)
    summary = dict(frames=len(rows), jpeg_bytes=sum(r[4] for r in rows), batches=batches)
    recfg = [b['evf_recfg_done'] for b in batches if b['evf_recfg_done'] is not None]
    if recfg:
        summary.update(evf_recfg_reported=len(recfg), evf_recfg_confirmed=sum(recfg))
        print(f'EVF reconfiguration confirmed for {sum(recfg)}/{len(recfg)} reporting batches', flush=True)
    paired = [b for b in batches if 'paired_frames' in b]
    if paired:
        summary.update(
            paired_batches=len(paired),
            paired_grants=sum(b['paired_granted'] for b in paired),
            paired_restore_required=sum(b['paired_restored'] is not None for b in paired),
            paired_restorations=sum(b['paired_restored'] is True for b in paired),
            paired_frames=sum(b['paired_frames'] for b in paired),
            paired_fallbacks=sum(b['paired_fallbacks'] for b in paired),
            single_tail_frames=sum(b['single_tail_frames'] for b in paired),
        )
        print(
            f'Paired frames {summary["paired_frames"]}, '
            f'finder restarts confirmed {summary["paired_restorations"]}/{summary["paired_restore_required"]}',
            flush=True,
        )
    # The existing paired_* summary counts batches. From R09 these totals count individual windows.
    windows = [b for b in paired if 'paired_stops' in b]
    if windows:
        summary.update(
            paired_window_batches=len(windows),
            paired_window_stops=sum(b['paired_stops'] for b in windows),
            paired_window_grants=sum(b['paired_grants'] for b in windows),
            paired_window_restores=sum(b['paired_restores'] for b in windows),
            paired_max_window_frames=max(b['paired_max_window_frames'] for b in windows),
            paired_max_window_ms=max(b['paired_max_window_ms'] for b in windows),
            paired_total_window_ms=sum(b['paired_total_window_ms'] for b in windows),
            paired_restore_wait_ms=sum(b['paired_restore_wait_ms'] for b in windows),
            paired_min_evf_frames=min((b['paired_min_evf_frames'] for b in windows if b['paired_stops']), default=None),
        )
        print(
            f'Finder stops {summary["paired_window_stops"]}, grants {summary["paired_window_grants"]}, '
            f'restarts {summary["paired_window_restores"]}, longest loan {summary["paired_max_window_ms"]:.2f} ms',
            flush=True,
        )
    if images:
        summary.update(decoded=len(rows), distinct_files=len(digests), distinct_rgb=len(pixels))
    (out / 'hardware.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'input', type=Path, help='Folder containing R03–R10 or dual-mode C3B logs, recursively searched'
    )
    parser.add_argument('output', type=Path)
    parser.add_argument('--images', action='store_true', help='Fully decode and hash files next to each log')
    parser.add_argument('--posts', action='store_true', help='Cross-check USB post.json and mode.json next to each log')
    args = parser.parse_args()
    logs = [path for pattern in ('C3B???.BIN', 'C3B.BIN') for path in args.input.rglob(pattern)]
    audit(sorted(logs), args.output, args.images, args.posts)
