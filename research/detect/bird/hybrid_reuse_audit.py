# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Paired AF-list replay on synthetic flight clips. Count runs on the same visible eye."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np
from hybrid_replay import Replay, controls


def runs(side):
    """-1 denotes no correct published eye. Never join across empty frames or clips."""
    lengths = np.zeros_like(side, dtype='i4')
    for i in range(side.shape[1]):
        lengths[:, i] = side[:, i] >= 0
        if i:
            lengths[:, i] += lengths[:, i - 1] * (side[:, i] == side[:, i - 1])
    return lengths


def _score_masks(rows, targets):
    """Keep per-frame masks to distinguish new misses from offsetting gains."""
    if rows.shape != (len(targets), len(targets[0]), 128) or any(len(t) != rows.shape[1] for t in targets):
        raise ValueError('Mismatched worker output and labels')
    present = np.asarray([[t['is_bird'] for t in clip] for clip in targets], dtype=bool)
    labels = [t for clip in targets for t in clip if t['is_bird']]
    shown = rows[:, :, 31] > 0
    indicated = shown & (rows[:, :, 37] > 0)
    body = np.zeros_like(shown)
    side = np.full(present.shape, -1, dtype='i4')
    if labels:
        box = np.array([t['boxes'][0] for t in labels])
        eyes = np.array([t['eyes'] for t in labels])
        scale = np.array([t['scale'] for t in labels])
        r = rows[present].view('<i4')
        body[present] = shown[present] & (r[:, 32:34] >= box[:, :2]).all(1) & (r[:, 32:34] <= box[:, 2:]).all(1)
        error = np.linalg.norm(r[:, None, 35:37] - eyes[:, :, :2], axis=2)
        error[eyes[:, :, 2] <= 0] = np.inf
        side[present] = np.where(
            body[present] & indicated[present] & (error.min(1) <= 0.10 * scale), error.argmin(1), -1
        )
    length = runs(side)
    hits = length > 0
    longest = length.max(1)
    switches = hits[:, 1:] & hits[:, :-1] & (side[:, 1:] != side[:, :-1])
    cache = rows[:, :, 22] > 0
    metrics = dict(
        clips=len(rows),
        frames=present.size,
        positive=present.sum(),
        body=body.sum(),
        eye=hits.sum(),
        points=indicated.sum(),
        off_eye=(indicated & body & ~hits).sum(),
        wrong=(shown & ~body).sum(),
        empty_fp=(shown & ~present).sum(),
        same_pairs=(length >= 2).sum(),
        switches=switches.sum(),
        cache_on_bird=(cache & present).sum(),
        cache_empty=(cache & ~present).sum(),
        partial_on_bird=((rows[:, :, 21] > 0) & present).sum(),
        partial_empty=((rows[:, :, 21] > 0) & ~present).sum(),
        pair_observations=((rows[:, :, 24] & 4) > 0).sum(),
        links=rows[:, :, 20].sum(),
        supplements=rows[:, :, 23].sum(),
        extra_steps=(rows[:, :, 72] == 1).sum(),
        second_steps=(rows[:, :, 72] == 2).sum(),
        memo_frames=(rows[:, :, 73] > 0).sum(),
        early_exits=rows[:, :, 74].sum(),
        noisy_partial_on_bird=((rows[:, :, 29] > 0) & (rows[:, :, 21] > 0) & present).sum(),
        noisy_partial_empty=((rows[:, :, 29] > 0) & (rows[:, :, 21] > 0) & ~present).sum(),
        zoom_rechecks=(rows[:, :, 75] > 0).sum(),
    )
    for n in (1, 2, 3, 5, 8, 10):
        metrics[f'clips_at_least_{n}'] = np.sum(longest >= n)
    events = dict(eye=hits, body=body, wrong=shown & ~body, empty_fp=shown & ~present)
    return {key: int(value) for key, value in metrics.items()}, events, longest


def score(rows, targets):
    metrics, events, longest = _score_masks(rows, targets)
    return metrics, events['eye'], longest


def paired_changes(events, original):
    changes = {}
    for key, mask in events.items():
        changes[key + '_added'] = int((mask & ~original[key]).sum())
        changes[key + '_lost'] = int((original[key] & ~mask).sum())
    return changes


def evaluate(data, clips, hosts, step, cached, workers):
    targets = []
    sources = []
    for name in clips:
        labels = json.loads((data / (name + '.json')).read_text())
        targets.extend(t[::step] for t in labels)
        if not cached:
            sources.append(np.load(data / (name + '.npy'), mmap_mode='r'))
    result = {}
    baseline = None
    for path in hosts:
        if cached:
            matrices = [np.load(path / f'moves_{name}_{step}.npy') for name in clips]
        else:
            net = Replay(path)
            matrices = []
            with ThreadPoolExecutor(workers) as pool:
                for src in sources:
                    control = controls(src.shape[1], src.shape[1])[::step]
                    matrices.append(np.stack(list(pool.map(lambda clip: net.run(clip[::step], control), src))))
        summary, events, longest = _score_masks(np.concatenate(matrices), targets)
        if baseline is None:
            baseline = events, longest
        original, old_runs = baseline
        summary.update(
            paired_changes(events, original),
            longer=int((longest > old_runs).sum()),
            shorter=int((longest < old_runs).sum()),
        )
        result[path.name] = summary
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('hosts', type=Path, nargs='+')
    parser.add_argument('--clips', nargs='+', default=['fly1', 'fly2'])
    parser.add_argument(
        '--cached', action='store_true', help='Read saved moves_<clip>_<step>.npy instead of executing DLLs'
    )
    parser.add_argument('--step', type=int, choices=[1, 2], default=1)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    report = evaluate(args.data, args.clips, args.hosts, args.step, args.cached, args.workers)
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text + '\n')
    print(text)
