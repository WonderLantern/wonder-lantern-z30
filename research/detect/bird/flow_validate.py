# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cross-check injection order, isolate sessions and resample original photographs."""

import json
import numpy as np
from flow_seq import MODES, ROOT, stats, timing
from flow_large import ROOT as LARGE
from verify_kd import GROUPS, read


def single(mode):
    names = [fmt.format(mode) for _, _, _, fmt in GROUPS]
    names.extend([f'bird_{mode}_repeat', f'eyes_{mode}_repeat'])
    return np.concatenate([read(name) for name in names])


def series(folder, n):
    x = np.load(folder / 'camera.npz')['raw'][:, -1].copy().view('<u4')
    assert not x[::n, 81].any()
    assert (x[:, 1] == 0x92C0).all() and not x[:, 2].any()
    return x


def hits(group, labels):
    out = []
    for row, label in zip(group, labels, strict=True):
        if label['is_bird']:
            score = stats([row], [label])
            out.append([score['body'][0], score['eyes'][1]])
    return np.array(out).reshape(-1, 4, 2)


def validate():
    wide = single('wide')
    still = single('flow')
    seq = series(ROOT, 4)
    large = series(LARGE, 2)
    assert len(still) == len(wide) == 2156 and len(seq) == 1600 and len(large) == 708
    assert not still[:, 81].any()
    all_ids = np.concatenate([a[:, 24] for a in [still, seq, large]])
    assert len(np.unique(all_ids)) == len(all_ids)
    for group in [still, seq, large]:
        assert (np.diff(group[:, 24]) == 1).all()
    result = dict(frames=len(all_ids), wide=timing(wide), flow=timing(still), paired={})
    labels = json.loads((ROOT / 'truth.json').read_text())
    rows = {m: hits(g, labels[: len(g)]) for m, g in zip(MODES, np.split(seq, len(MODES)), strict=True)}
    n = len(rows['still'])
    idx = np.random.default_rng(230).integers(0, n, (10000, n))
    for mode in MODES[1:]:
        d = rows[mode] - rows['still']
        ci = np.percentile(d.mean(1)[idx].mean(1) * 100, [2.5, 97.5], axis=0)
        result['paired'][mode] = dict(
            sources=n,
            all_four=(rows[mode].sum(1) == 4).sum(0).tolist(),
            still_all_four=(rows['still'].sum(1) == 4).sum(0).tolist(),
            metrics=['body', 'eye10'],
            gained=(d > 0).sum((0, 1)).tolist(),
            lost=(d < 0).sum((0, 1)).tolist(),
            ci95_pp=ci.T.round(2).tolist(),
        )
    print(result)
    (ROOT.parent / 'audit.json').write_text(json.dumps(result, indent=2))


if __name__ == '__main__':
    validate()
