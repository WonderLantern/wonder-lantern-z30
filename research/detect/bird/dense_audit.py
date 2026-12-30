# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Count candidate/verification misses and verify exact camera boxes on the additional wild set."""

import json
import numpy as np
import torch
from dense_data import OUT, P2
from dense_extra import FRESH, WILD
from eval_dense import results
from verify_p2 import inj, field, tiny


def records(name):
    return np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw'][:, -1].copy().view('<u4')


def main():
    torch.set_num_threads(3)
    r, preds, traces = results('test')
    data = np.load(P2 / 'test.npz')
    outside = (traces[:, 0:1] // 4 != data['idx'][:, :12]).all(1)
    added = traces[:, 3] % 2 == 1
    report = dict(
        frames=r.n,
        outside=int(outside.sum()),
        new=int(added.sum()),
        outside_new=int((outside & added).sum()),
        weak_new=int(((data['s'][:, 0] < 116) & added).sum()),
    )
    for group, root in [('wild', WILD), ('fresh', FRESH), ('field', field.ROOT), ('tiny', tiny.ROOT)]:
        raw = records(group + '_dense')
        old = records(group + '_p2')
        truth = json.loads((root / 'truth.json').read_text())
        if group == 'wild':
            ids = [t['index'] for t in truth]
            np.testing.assert_array_equal(raw[:, 72:76], traces[ids])
            for i, w in zip(ids, raw, strict=True):
                assert w[30] == len(preds[i])
                for j, d in enumerate(preds[i]):
                    np.testing.assert_array_equal(w[40 + 8 * j : 48 + 8 * j].view('<i4'), d)
        np.testing.assert_array_equal(raw[:, 30], old[:, 30] + (raw[:, 75] & 1))
        hits = eligible = confirmed = rescued = 0
        for w, t in zip(raw, truth, strict=True):
            j = int(w[72])
            x = j // 4 % 40 * 8 + j % 2 * 4 + 34
            y = j // 160 * 8 + j % 4 // 2 * 4 + 18
            if any(
                l <= x <= right and top <= y <= b and (right - l) * (b - top) < 40**2 for l, top, right, b in t['boxes']
            ):
                hits += 1
                eligible += int(w[73] >= 119)
                confirmed += int(w[74] > 0)
                rescued += int(w[75] & 1)
        report[group] = dict(peak_hit=hits, above_threshold=eligible, crop_hit=confirmed, new_hit=rescued)
    print(report)
    (OUT / 'audit.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
