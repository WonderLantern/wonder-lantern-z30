# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Audit paired cold starts, preserving rejected proposals and visible-eye denominators."""

import argparse
import json
from pathlib import Path

import numpy as np


def observations(rows, labels):
    det = rows[:, 40:45].view('<i4') / 16
    inside = (rows[:, 30] > 0) & (det[:, :2] >= labels[:, :2]).all(1) & (det[:, :2] <= labels[:, 2:4]).all(1)
    eyes = labels[:, 8:14].reshape(-1, 2, 3)
    error = np.linalg.norm(eyes[:, :, :2] - det[:, None, 3:5], axis=2)
    error = np.where(eyes[:, :, 2] > 0, error, np.inf).min(1) / labels[:, 6]
    visible = inside & (rows[:, 47] > 0)
    return inside, visible, visible & (error <= 0.1), error


def compare(rows, current, labels):
    if len(labels) != len(rows) or rows.shape != current.shape or rows.shape[1:] != (128,):
        raise ValueError('Expected a pair of aligned, single-input replays')
    if np.any(labels[:, 6] <= 0) or np.any(np.maximum(labels[:, 10], labels[:, 13]) <= 0):
        raise ValueError('Require a positive head size and at least one visible eye')
    if rows[:, 0].any() or current[:, 0].any():
        raise ValueError('Local tracking steps do not store the cold-start candidates')
    np.testing.assert_array_equal(rows[:, 79:128], current[:, 79:128])
    b0, v0, e0, err0 = observations(rows, labels)
    b1, v1, e1, err1 = observations(current, labels)
    # Cached labels include the AF border. Rejected candidates are local to the network input.
    raw = current[:, 80:128].view('<i4').reshape(-1, 4, 12)
    distance = np.linalg.norm(raw[:, :, 4:6] / 16 + [32, 16] - labels[:, None, 4:6], axis=2)
    near = (distance <= labels[:, 6, None] / 2) & (np.arange(4)[None, :] < current[:, 79, None])
    miss = ~b1
    lead = miss & near[:, 0]
    common = v0 & v1

    def quantiles(x):
        return np.round(np.percentile(100 * x[common], [50, 90]), 3).tolist() if common.any() else []

    return dict(
        n=len(rows),
        body=[int(b0.sum()), int(b1.sum())],
        eye=[int(e0.sum()), int(e1.sum())],
        eye_added_on_new_body=int((e1 & ~b0).sum()),
        eye_added_on_existing_body=int((e1 & ~e0 & b0).sum()),
        eye_lost=int((e0 & ~e1).sum()),
        both_show_eye_on_bird=int(common.sum()),
        paired_eye=[int((e0 & common).sum()), int((e1 & common).sum())],
        paired_error_pct_p50_p90=[quantiles(err0), quantiles(err1)],
        missed=int(miss.sum()),
        missed_wrong_target=int((miss & (current[:, 30] > 0)).sum()),
        missed_near_first=int(lead.sum()),
        missed_near_first_checked=int((lead & (current[:, 13] > 0)).sum()),
        missed_near_2_to_4_only=int((miss & ~near[:, 0] & near[:, 1:].any(1)).sum()),
        missed_away=int((miss & ~near.any(1) & (current[:, 79] > 0)).sum()),
        missed_no_candidate=int((miss & (current[:, 79] == 0)).sum()),
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('labels', type=Path)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    with np.load(args.labels, allow_pickle=False) as f:
        g, tag = f['g'], f['tag']
    with np.load(args.baseline, allow_pickle=False) as f:
        base = f['r'][:, 0]
    with np.load(args.candidate, allow_pickle=False) as f:
        new = f['r'][:, 0]
    report = {}
    for group in ('front', 'profile'):
        use = tag == group
        report[group] = compare(base[use], new[use], g[use])
    result = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(result + '\n')
    print(result)
