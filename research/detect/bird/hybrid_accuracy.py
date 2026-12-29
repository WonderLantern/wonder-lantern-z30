# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Measure first-candidate accuracy on identical cold starts and synthetic motion.

A correct eye requires the first center in the annotated bird box and
a visible point within 10% of the annotated head width. These are model
outputs before AF-list confirmation. No lens or camera is accessed.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np
from hybrid_replay import DEFAULT, HERE, Replay, controls
from hybrid_stress import sequence


def observation(label, row):
    proposed = bool(row[30])
    point = proposed and bool(row[47])
    inside = correct = False
    error = -1.0
    norm = -1.0
    if proposed and label['is_bird']:
        a, b, c, d = label['boxes'][0]
        cx, cy, _, ex, ey = row[40:45].view('<i4') / 16
        inside = a <= cx <= c and b <= cy <= d
        visible = [np.hypot(ex - x, ey - y) for x, y, v in label['eyes'] if v > 0]
        if inside and point and visible:
            error = min(visible)
            norm = error / label['scale']
            correct = norm <= 0.1
    return [label['is_bird'], proposed, inside, point, correct, error, norm, row[0], row[6]]


def percent(k, n):
    return round(100 * k / n, 3) if n else None


def summarize(rows):
    active, proposed, inside, points, correct, error, norm, local, screened = rows.reshape(-1, 9).T
    p, n, hit, eyes, ok = [int(a.sum()) for a in (active, proposed, inside, points, correct)]
    visible = error >= 0

    def quantiles(v):
        return np.round(np.percentile(v[visible], [50, 90]), 4).tolist() if visible.any() else []

    return dict(
        frames=len(active),
        positive=p,
        proposed=n,
        body=hit,
        wrong=n - hit,
        empty=len(active) - p,
        body_recall_pct=percent(hit, p),
        body_precision_pct=percent(hit, n),
        eye_predictions=eyes,
        eye_hits=ok,
        eye_recall_pct=percent(ok, p),
        eye_precision_pct=percent(ok, eyes),
        wrong_subject_with_eye=eyes - int(visible.sum()),
        misplaced_eye=int(visible.sum()) - ok,
        no_detection=int(((active > 0) & (proposed == 0)).sum()),
        body_without_eye=int(((inside > 0) & (points == 0)).sum()),
        error_px_p50_p90=quantiles(error),
        error_head_pct_p50_p90=quantiles(norm * 100),
        under_1px=int((visible & (error <= 1)).sum()),
        under_2px=int((visible & (error <= 2)).sum()),
        negative_fp=int(((active == 0) & (proposed > 0)).sum()),
        adjacent=int((rows[:, 1:, 4] * rows[:, :-1, 4]).sum()),
        clips_with_eye=int(rows[:, :, 4].any(axis=1).sum()),
        local=int(local.sum()),
        screened=int(screened.sum()),
    )


def paired_summary(root, names):
    """Pair small-bird clips by source, not by the number of detections."""
    groups = ('tiny_eyes', 'p2_field', 'rank_holdout')
    samples = []
    seen = set()
    for group in groups:
        truth = json.loads((HERE / 'data' / ('inject_' + group) / 'truth.json').read_text())
        with np.load(root / f'accuracy_{group}.npz') as data:
            ids = data['ids']
            metrics = data['metrics']
        sources = {truth[i]['index'] for i in ids}
        if seen & sources or len(sources) != len(ids):
            raise ValueError('Overlapping small-bird source images')
        seen.update(sources)
        if metrics.shape != (len(ids), len(names), 22, 9) or not metrics[:, :, :20, 0].all():
            raise ValueError('Expected 20 positive frames followed by two cuts for each model')
        if metrics[:, :, 20:, 0].any():
            raise ValueError('Expected empty cuts')
        samples.append(metrics[:, :, :20])
    frames = np.concatenate(samples)
    result = {'sources': len(seen), 'groups': groups, 'models': {}}
    for j, name in enumerate(names):
        a = frames[:, j]
        stats = {'first_frame': summarize(a[:, :1]), 'motion': summarize(a)}
        for ref in range(j):
            reference = frames[:, ref, :, 4]
            trial = a[:, :, 4]
            difference = trial - reference
            delta = difference.sum(axis=1)
            # Keep all 20 correlated frames together. Resample within each
            # dataset to preserve the proportions of the original evaluation.
            rng = np.random.default_rng(35199)
            draws = np.zeros(4000)
            offset = 0
            for part in samples:
                n = len(part)
                draws += rng.choice(delta[offset : offset + n], (len(draws), n)).sum(axis=1)
                offset += n
            rates = 100 * draws / difference.size
            # Preserve the original comparison and include the immediately
            # preceding release when --original and --baseline are both set.
            key = 'paired_eyes' if ref == 0 else f'paired_eyes_vs_{names[ref]}'
            stats[key] = {
                'against': names[ref],
                'clips_better': int((delta > 0).sum()),
                'clips_worse': int((delta < 0).sum()),
                'clips_same': int((delta == 0).sum()),
                'gained_frames': int((difference > 0).sum()),
                'lost_frames': int((difference < 0).sum()),
                'recall_change_pp': round(float(100 * difference.mean()), 3),
                'source_bootstrap_95_pp': np.percentile(rates, [2.5, 97.5]).round(3).tolist(),
            }
        result['models'][name] = stats
    return result


def evaluate(root, models, group, workers):
    folder = HERE / 'data' / ('inject_' + group)
    labels = json.loads((folder / 'truth.json').read_text())
    frames = np.load(folder / 'pictures.npy', mmap_mode='r')[:, 16:240, 32:352]

    def include(t):
        if group == 'bird':
            return not t['is_bird']
        a, b, c, d = t['boxes'][0]
        return group != 'eyes' or (c - a) * (d - b) >= 80**2

    indices = [i for i, t in enumerate(labels) if include(t)]

    def one(i):
        clips, targets = sequence(frames[i], labels[i])
        meta = controls(len(clips), len(clips))
        return np.array(
            [
                [observation(t, r) for t, r in zip(targets, runtime.run(clips, meta), strict=True)]
                for runtime in models.values()
            ]
        )

    with ThreadPoolExecutor(workers) as pool:
        data = np.stack(list(pool.map(one, indices)))
    np.savez_compressed(root / f'accuracy_{group}.npz', ids=indices, metrics=data)
    out = {'images': len(indices)}
    for j, name in enumerate(models):
        a = data[:, j, :-2]
        out[name] = {
            'first_frame': summarize(a[:, :1]),
            'motion': summarize(a),
            'after_cut': summarize(data[:, j, -2:]),
        }
        if j:
            delta = (a[:, :, 4] - data[:, 0, :-2, 4]).sum(1)
            out[name]['paired_eye_change'] = {
                'better': int((delta > 0).sum()),
                'worse': int((delta < 0).sum()),
                'lost_sources': np.asarray(indices)[delta < 0].tolist(),
                'gained_frames': int(delta[delta > 0].sum()),
                'lost_frames': int(-delta[delta < 0].sum()),
            }
    return out


class OriginalFlow:
    """Use the full Flow worker with its original heads on each supplied frame."""

    def __init__(self, worker):
        self.worker = worker

    def run(self, frames, meta):
        return self.worker.run(frames, meta, False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--original', action='store_true', help='Include pre-hybrid full Flow on identical inputs')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--groups', nargs='+', default=['tiny_eyes', 'p2_field', 'rank_holdout', 'eyes', 'bird'])
    args = parser.parse_args()
    models = {}
    worker = Replay(args.out)
    if args.original:
        models['original'] = OriginalFlow(worker)
    if args.baseline:
        models['baseline'] = Replay(args.baseline)
    models['trial'] = worker
    report = {}
    for group in args.groups:
        r = evaluate(args.out, models, group, args.workers)
        report[group] = r
        print(
            group,
            [
                (
                    k,
                    r[k]['motion']['body'],
                    r[k]['motion']['eye_hits'],
                    r[k]['motion']['wrong'],
                    r[k]['motion']['eye_precision_pct'],
                )
                for k in models
            ],
            flush=True,
        )
        (args.out / 'accuracy.json').write_text(json.dumps(report, indent=2))
    if {'tiny_eyes', 'p2_field', 'rank_holdout'} <= report.keys():
        summary = paired_summary(args.out, list(models))
        (args.out / 'accuracy_small.json').write_text(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
