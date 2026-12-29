# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Trace miss locations on one-bird scenes and check paired detections."""

import json
from collections import Counter
import numpy as np
from verify_kd import GROUPS, read
from field_data import OUT, KD


def outcome(t, row):
    """Only the final selected rank candidate is recorded, not all proposals."""
    l, u, r, b = t['boxes'][0]

    def inside(x, y):
        return l <= x <= r and u <= y <= b

    if any(inside(x / 16, y / 16) for x, y, *_ in row[40 : 40 + int(row[30]) * 8].reshape(-1, 8)):
        return 'hit'
    if row[30]:
        return 'other_detection'
    cell, s, _, _, _, _, local, _ = map(int, row[72:80])
    if not s:
        return 'no_rank_winner'
    x = cell // 4 % 40 * 8 + cell % 2 * 4 + 2 + 32
    y = cell // 160 * 8 + cell // 2 % 2 * 4 + 2 + 16
    if not inside(x, y):
        return 'rank_winner_outside'
    return 'local_reject' if local else 'precheck_reject'


def audit(on_camera=True, wide=False):
    folder = OUT.parent / 'wide01' if wide else OUT
    previous = OUT if wide else KD / 'guard'
    modes = ('real', 'wide') if wide else ('guard', 'real')
    report = {}
    for group, split, root, pattern in GROUPS:
        truth = json.loads((root / 'truth.json').read_text())
        if on_camera:
            old, new = [read(pattern.format(k)) for k in modes]
        else:
            old, new = [np.load(path / (split + '_raw.npy')) for path in (previous, folder)]
            if split == 'test':
                ix = [t['index'] for t in truth]
                old, new = old[ix], new[ix]
        np.testing.assert_array_equal(old[:, 25], new[:, 25])
        if group not in ('field', 'tiny', 'fresh', 'holdout'):
            continue
        pairs = Counter()
        rows = []
        for i, (t, a, b) in enumerate(zip(truth, old, new, strict=True)):
            assert len(t['boxes']) == 1
            x, y = outcome(t, a), outcome(t, b)
            pairs[x, y] += 1
            rows.append([i, x, y])
        report[group] = dict(transitions={f'{a} -> {b}': v for (a, b), v in pairs.items()}, frames=rows)
        print(group, report[group]['transitions'])
    if on_camera:
        (folder / 'audit.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    import sys

    audit(wide='--wide' in sys.argv)
