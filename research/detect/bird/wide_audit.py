# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Report paired per-box changes, position effects and eye gains, without re-training."""

import csv
import json
from math import comb, hypot
import numpy as np
from field_audit import audit
from verify_kd import GROUPS, read, inj, inject_eyes
from wide_data import OUT


def paired(a, b):
    a, b = np.asarray(a, dtype=bool), np.asarray(b, dtype=bool)
    gains = int((b & ~a).sum())
    losses = int((a & ~b).sum())
    n = gains + losses
    # Exact two-sided McNemar test for discordant observations.
    p = min(1.0, 2 * sum(comb(n, j) for j in range(min(gains, losses) + 1)) / 2**n)
    return dict(n=len(a), old=int(a.sum()), new=int(b.sum()), gained=gains, lost=losses, paired_p=p)


def positions(group, truth):
    with (OUT / (group + '_pairs.csv')).open() as stream:
        rows = list(csv.DictReader(stream))
    counts = {}
    for row in rows:
        l, t, r, b = truth[int(row['frame'])]['boxes'][int(row['box'])]
        size = ((r - l) * (b - t)) ** 0.5
        if size >= 80:
            k = 'large'
        elif size >= 40:
            k = 'mid'
        elif hypot((l + r) / 2 - 192, (t + b) / 2 - 128) <= 48:
            k = 'inner'
        else:
            k = 'outer'
        counts.setdefault(k, []).append((int(row['real']), int(row['wide'])))
    return {k: paired(*zip(*a, strict=True)) for k, a in counts.items()}


def run():
    audit(wide=True)
    report = {}
    for group, split, root, pattern in GROUPS:
        truth = json.loads((root / 'truth.json').read_text())
        names = [pattern.format(v) for v in ('real', 'wide')]
        old, new = map(read, names)
        out = positions(group, truth)
        if 'large' in out:
            assert not out['large']['lost']
        if group not in ('wild', 'bird'):
            e1, e2 = [inject_eyes.score(inj.OUT_NPZ.with_name(name + '.npz'), root) for name in names]
            for i in [5, 10, 15]:
                out[f'eye{i}'] = paired(e1 <= i / 100, e2 <= i / 100)
        else:
            neg = np.array([not t['is_bird'] for t in truth])
            out['false_images'] = paired(old[neg, 30], new[neg, 30])
        report[group] = out
    f = np.load(OUT.parent / 'rank01/test.npz')
    neg = f['src'] == 0
    a, b = [np.load(folder / 'test_raw.npy') for folder in (OUT.parent / 'field01', OUT)]
    np.testing.assert_array_equal(a[:, 25], b[:, 25])
    report['offline_neg'] = paired(a[neg, 30], b[neg, 30])
    report['offline_neg']['rank_only'] = [int((raw[neg, 79] % 2).sum()) for raw in (a, b)]
    (OUT / 'paired.json').write_text(json.dumps(report, indent=2))
    print(report['field'], report['offline_neg'])


if __name__ == '__main__':
    run()
