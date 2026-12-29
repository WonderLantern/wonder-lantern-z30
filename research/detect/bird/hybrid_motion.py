# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Move a feathered bird crop across an independently moving negative image.

Use paired host DLLs and identical input times. A synthetic cutout is not
a video of a flying bird. The disappearance test exposes the actual background.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
import v2_data
from hybrid_replay import DEFAULT, HERE, Replay, controls, measure

STEPS = 44
STARTS = (4, 26)


def sources(count, seed, exclude=()):
    used, backgrounds = set(), set()
    for report in exclude:
        for foreground, background in json.loads(report.read_text())['clips']:
            used.add(foreground)
            backgrounds.add(background)
    for group in ('eyes', 'tiny_eyes', 'dense_fresh', 'rank_holdout'):
        truth = json.loads((HERE / 'data' / ('inject_' + group) / 'truth.json').read_text())
        used.update(t['index'] for t in truth)
        backgrounds.update(t['background'] for t in truth if 'background' in t)
    root = v2_data.ROOT / 'all'
    cache = v2_data.Cache(root, json.loads((root / 'manifest.json').read_text()))
    birds, neg = (cache.groups['test', g] for g in ('fine', 'neg'))
    rand = np.random.default_rng(seed)
    free = iter(i for i in rand.permutation(len(neg)) if i not in backgrounds)
    result = []
    for i in rand.permutation(len(birds)):
        if i in used:
            continue
        label = np.array(birds[i]['gt'][0], float)
        width, height = label[2:4] - label[:2]
        if not label[14] or label[6] <= 0 or max(label[10], label[13]) <= 0:
            continue
        if min(width, height) <= 0 or max(width, height) > 2.5 * min(width, height):
            continue
        b = next(free)
        result.append((len(result), int(i), int(b), birds[i], neg[b], label))
        if len(result) == count:
            return cache, result
    raise ValueError('Insufficient unused test images')


def sequence(cache, record, seed, speed=1.0):
    number, _, _, row, bg, gt = record
    rng = np.random.default_rng([seed, number])
    im = Image.fromarray(cache.raw(row))
    width, height = gt[2:4] - gt[:2]
    margin = min(width, height) * 0.18
    box = np.rint(np.r_[gt[:2] - margin, gt[2:4] + margin]).astype(int)
    box[:2] = np.maximum(box[:2], 0)
    box[2:] = np.minimum(box[2:], im.size)
    tile = im.crop(tuple(box))
    bg = np.pad(cache.frame(bg)[0], 8, mode='edge')
    eyes = gt[8:14].reshape(-1, 3)
    size = rng.uniform(*[(22, 36), (42, 65), (82, 98)][number % 3])
    phase = rng.uniform(-np.pi, np.pi)
    anchor = np.array([rng.integers(115, 206), rng.integers(90, 135)])
    frames, labels = [], []
    for j in range(STEPS):
        step = j - STARTS[0]
        dx = round(6 * np.cos(phase + j * 0.13))
        dy = round(4 * np.sin(phase + j * 0.17))
        frame = Image.fromarray(bg[8 + dy : 232 + dy, 8 + dx : 328 + dx])
        if 4 <= j < 22 or 26 <= j < 42:
            scale = size * (1 + 0.12 * np.sin(phase + step * 0.22)) / np.sqrt(width * height)
            w, h = np.rint(np.array(tile.size) * scale).astype(int)
            ratio = np.array([w / tile.width, h / tile.height])
            # Only the foreground moves faster. Keep the scale, camera pan,
            # disappearance interval and source identities unchanged.
            shift = np.array([36 * np.sin(step * speed * 0.28 + phase), 18 * np.sin(step * speed * 0.32)])
            center = (gt[:2] + gt[2:4]) * 0.5
            origin = np.rint(anchor + shift - (center - box[:2]) * ratio).astype(int)
            origin = np.clip(origin, [0, 0], [max(0, 320 - w), max(0, 224 - h)])
            mask = Image.new('L', (w, h), 0)
            mask.paste(255, (2, 2, w - 2, h - 2))
            frame.paste(
                tile.resize((w, h), Image.Resampling.BILINEAR),
                tuple(origin),
                mask.filter(ImageFilter.GaussianBlur(1.5)),
            )
            offset = origin + [32, 16] - box[:2] * ratio
            targets = eyes.copy()
            targets[:, :2] = eyes[:, :2] * ratio + offset
            rect = gt[:4].reshape(2, 2) * ratio + offset
            labels.append(dict(is_bird=True, boxes=[rect.ravel()], eyes=targets, scale=gt[6] * np.sqrt(ratio.prod())))
        else:
            labels.append(dict(is_bird=False))
        frames.append(np.asarray(frame))
    return np.stack(frames), labels


def evaluate(runtime, frames, truth, ix, enabled, published=False):
    meta = controls(len(ix), len(ix))
    meta[:, 2] = ix + 1
    meta[:, 3] = (ix + 1) * 33367
    rows = runtime.run(frames[ix], meta, enabled)
    if published:
        # Project the first integer AF entry back to Q4 for the identical
        # evaluator. There is at most one publication attempt per input.
        rows[:, 30] = rows[:, 31] > 0
        rows[:, 40:45] = rows[:, 32:37] * 16
        rows[:, 47] = rows[:, 37] > 0
    else:
        # The first candidate is the one logged by the on-device probe.
        rows[:, 30] = np.minimum(rows[:, 30], 1)
    scores = np.zeros((len(frames), 4), int)
    scores[ix] = measure([truth[i] for i in ix], rows)
    delays = []
    for start, end in zip(STARTS, (22, 42), strict=True):
        hit = np.flatnonzero(scores[start:end, 1])
        delays.append(hit[0] if hit.size else -1)
    return np.array(
        [*scores.sum(0), rows[:, 0].sum(), (scores[1:, 1] * scores[:-1, 1]).sum(), *delays, scores[22:26, 2].sum()],
        dtype=int,
    )


def summarize(a):
    stats = dict(zip(('bird', 'eye', 'false', 'wrong', 'local', 'adjacent'), a[:, :6].sum(0).tolist(), strict=True))
    stats['local_clips'] = int((a[:, 4] > 0).sum())
    stats['gap_false'] = int(a[:, 8].sum())
    for name, delay in [('first', a[:, 6]), ('return', a[:, 7])]:
        hit = delay[delay >= 0]
        stats[name] = dict(clips=len(hit), median_input_periods=float(np.median(hit)) if len(hit) else None)
    return stats


def main(args):
    cache, clips = sources(args.count, args.seed, args.exclude)
    modes = [('full', Replay(args.out), False)]
    if args.baseline:
        modes.append(('previous', Replay(args.baseline), True))
    modes.append(('trial', Replay(args.out), True))
    ix = np.arange(args.phase, STEPS, args.step)

    def one(clip):
        frames, labels = sequence(cache, clip, args.seed, args.speed)
        return np.stack([evaluate(m, frames, labels, ix, e, args.published) for _, m, e in modes])

    with ThreadPoolExecutor(args.workers) as workers:
        data = np.stack(list(workers.map(one, clips)))
    groups = ['tiny', 'medium', 'large']
    report = dict(
        count=args.count,
        seed=args.seed,
        speed=args.speed,
        published=args.published,
        input_indices=ix.tolist(),
        clips=[[r[1], r[2]] for r in clips],
        results={},
    )
    for k, (name, _, _) in enumerate(modes):
        stats = {g: summarize(data[j::3, k]) for j, g in enumerate(groups)}
        stats['all'] = summarize(data[:, k])
        report['results'][name] = stats
        print(name, stats['all'], flush=True)
    path = args.out / f'motion_{args.seed}_{args.count}_{args.step}_{args.phase}'
    if args.speed != 1.0:
        path = path.with_name(path.name + '_x' + str(args.speed).replace('.', 'p'))
    if args.published:
        path = path.with_name(path.name + '_published')
    path.with_suffix('.json').write_text(json.dumps(report, indent=2))
    np.save(path.with_suffix('.npy'), data)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, default=DEFAULT)
    p.add_argument('--baseline', type=Path)
    p.add_argument('--count', type=int, default=240)
    p.add_argument('--seed', type=int, default=91240)
    p.add_argument('--step', type=int, choices=(1, 2, 3), default=1)
    p.add_argument('--phase', type=int, default=0)
    p.add_argument('--speed', type=float, default=1.0, help='Motion frequency multiplier of the foreground only')
    p.add_argument(
        '--published', action='store_true', help='Score the first AF entry. Both hosts must log publication.'
    )
    p.add_argument('--workers', type=int, default=6)
    p.add_argument(
        '--exclude', action='append', type=Path, default=[], help='Exclude pairs of source IDs in an earlier report'
    )
    args = p.parse_args()
    if not 0 <= args.phase < args.step or args.count < 3 or not 0 < args.speed <= 3:
        p.error('Choose a phase in [0, step), at least three images and a speed in (0, 3].')
    main(args)
