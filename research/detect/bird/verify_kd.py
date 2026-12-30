# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Verify all camera outputs against host integer replay and report paired results."""

import json
import sys
import numpy as np
import inject_bird as inj
import inject_eyes
import dense_extra
import rank_holdout
import p2_tiny_eyes
import p2_field
from verify_p2 import compare, eyes
from sparse_timing import timing
from kd_replay import verify, OUT

GROUPS = [
    ('bird', 'hw', inj.SET_DIR, 'bird_{}_hw250'),
    ('eyes', 'test', inject_eyes.ROOT, 'eyes_{}'),
    ('field', 'field', p2_field.ROOT, 'field_{}'),
    ('tiny', 'tiny', p2_tiny_eyes.ROOT, 'tiny_{}'),
    ('fresh', 'fresh', dense_extra.FRESH, 'fresh_{}'),
    ('wild', 'test', dense_extra.WILD, 'wild_{}'),
    ('holdout', 'holdout', rank_holdout.ROOT, 'holdout_{}'),
]


def read(name):
    data = np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw'][:, -1].copy().view('<u4')
    assert (
        len(data) == (156 if name.startswith('field_') else 250)
        and (data[:, 1] == 0x92C0).all()
        and not data[:, 2].any()
    )
    assert data[:, 30].max() <= 4
    return data


def count(truth, data):
    bins = np.zeros((3, 2), int)
    neg = fp = boxes = eye_fp = 0
    for t, row in zip(truth, data, strict=True):
        if not t['is_bird']:
            neg += 1
            fp += int(row[30] > 0)
            boxes += int(row[30])
            eye_fp += int(any(row[47 : 40 + int(row[30]) * 8 : 8]))
            continue
        hit = set()
        for x, y, *_ in row[40 : 40 + int(row[30]) * 8].view('i4').reshape(-1, 8):
            for j, (l, u, r, b) in enumerate(t['boxes']):
                if j not in hit and l <= x / 16 <= r and u <= y / 16 <= b:
                    hit.add(j)
                    break
        for j, (l, u, r, b) in enumerate(t['boxes']):
            size = np.sqrt((r - l) * (b - u))
            bins[int(size >= 40) + int(size >= 80)] += [j in hit, 1]
    return dict(bins=bins.tolist(), neg=neg, fp=fp, boxes=boxes, eye_fp=eye_fp)


def retained(base, new):
    np.testing.assert_array_equal(base[:, 25], new[:, 25])
    assert (new[:, 30] >= base[:, 30]).all()
    for a, b in zip(base, new, strict=True):
        for off in range(40, 40 + int(a[30]) * 8, 8):
            assert list(a[off : off + 3]) == list(b[off : off + 3])
            if a[off + 7]:
                np.testing.assert_array_equal(a[off : off + 8], b[off : off + 8])


def report(mode):
    folder = OUT / ('selected' if mode == 'kd' else 'guard')
    baseline = 'guard' if mode == 'real' else 'rank'
    if mode == 'flow':
        folder = OUT.parent / 'flow01'
        baseline = 'wide'
    if mode == 'wide':
        folder = OUT.parent / 'wide01'
        baseline = 'real'
    if mode == 'real':
        folder = OUT.parent / 'field01'
    result = {}
    for group, split, root, pattern in GROUPS:
        truth = json.loads((root / 'truth.json').read_text())
        names = {k: pattern.format(k) for k in [baseline, mode]}
        raw = {k: read(v) for k, v in names.items()}
        host = np.load(folder / (split + '_raw.npy'))
        if split == 'test':
            host = host[[t['index'] for t in truth]]
        verify(host, raw[mode])
        if mode == 'guard':
            retained(raw['rank'], raw[mode])
        pairs = compare(group, root, *names.values(), folder=folder, labels=(baseline, mode))
        scores = {k: count(truth, v) for k, v in raw.items()}
        summary = dict(pairs=pairs, scores=scores)
        if group not in ('bird', 'wild'):
            summary['eyes'] = eyes(root, names)
        times = {}
        for k, name in names.items():
            runs = [raw[k]]
            if group in ('bird', 'eyes'):
                repeat = read(name.replace('_hw250', '') + '_repeat')
                verify(raw[k], repeat)
                runs.append(repeat)
            times[k] = dict(pooled=timing(np.concatenate(runs)), runs=list(map(timing, runs)))
        summary['time'] = times
        summary['verified_frames'] = sum(t['frames'] for t in times[mode]['runs'])
        print(group, scores[mode], pairs, times[mode]['pooled'], flush=True)
        result[group] = summary
    (folder / 'timing.json').write_text(json.dumps(result, indent=2))
    print(mode, 'matched', sum(r['verified_frames'] for r in result.values()))


if __name__ == '__main__':
    for mode in sys.argv[1:] or ['kd', 'guard']:
        report(mode)
