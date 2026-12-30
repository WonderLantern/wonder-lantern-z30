# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Paired recall, frame-level traces, frozen trunk hashes and hardware timings."""

import json
import numpy as np
import torch
from eval_rank import OUT, results
from verify_p2 import compare, eyes, inj, field, tiny, inject_eyes, sparse_timing
from dense_extra import FRESH, WILD


def raw(name):
    return np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw'][:, -1].copy().view('<u4')


def check(group, split, root, name):
    r, preds, traces = results(split)
    truth = json.loads((root / 'truth.json').read_text())
    ids = [t['index'] for t in truth] if split == 'test' else list(range(r.n))
    w = raw(name)
    np.testing.assert_array_equal(w[:, 72:80], traces[ids], err_msg=group)
    for i, b in zip(ids, w, strict=True):
        assert b[1] == 0x92C0 and not b[2] and b[30] == len(preds[i])
        for j, d in enumerate(preds[i]):
            np.testing.assert_array_equal(b[40 + 8 * j : 48 + 8 * j].view('<i4'), d, err_msg=f'{name} frame {i}')
    neg = np.array([not t['is_bird'] for t in truth])
    return dict(
        verified=int((w[:, 78] != 0).sum()),
        reranked=int((w[:, 76] != 0).sum()),
        added=int((w[:, 79] & 1).sum()),
        eyes=int((w[:, 79] >> 1).sum()),
        fp=int((w[neg, 30] > 0).sum()),
        neg=int(neg.sum()),
    )


def main():
    torch.set_num_threads(3)
    report = {}
    for group, split, root, pattern in [
        ('bird', 'hw', inj.SET_DIR, 'bird_{}_hw250'),
        ('eye', 'test', inject_eyes.ROOT, 'eyes_{}'),
        ('field', 'field', field.ROOT, 'field_{}'),
        ('tiny', 'tiny', tiny.ROOT, 'tiny_{}'),
        ('fresh', 'fresh', FRESH, 'fresh_{}'),
        ('wild', 'test', WILD, 'wild_{}'),
    ]:
        names = {key: pattern.format(key) for key in ('p2', 'dense', 'rank')}
        runs = {k: [v] for k, v in names.items()}
        if group in ('bird', 'eye'):
            for series in runs.values():
                series.append(series[0].replace('_hw250', '') + '_repeat')
            np.testing.assert_array_equal(raw(runs['rank'][0])[:, 72:80], raw(runs['rank'][1])[:, 72:80])
        a = dict(trace=check(group, split, root, names['rank']))
        for key in ['p2', 'dense']:
            a[key] = compare(group + '_' + key, root, names[key], names['rank'], folder=OUT, labels=(key, 'rank'))
            if key == 'p2':
                assert not a[key]['lost']
        if group not in ('bird', 'wild'):
            a['eyes'] = eyes(root, names)
        print(group, a, flush=True)
        a['time'] = sparse_timing.check(root, runs)
        for k, v in a['time'].items():
            print(k, v['pooled'])
        report[group] = a
    (OUT / 'timing.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
