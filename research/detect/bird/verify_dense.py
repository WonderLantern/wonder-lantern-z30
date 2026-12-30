# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare the dense branch and earlier P2 on identical inputs and verify integer replay."""

import json
import numpy as np
import torch
from eval_dense import OUT, results
from verify_p2 import compare, eyes, inj, field, tiny, inject_eyes, sparse_timing


def check(split, name):
    r, preds, traces = results(split)
    ids = (
        list(range(r.n))
        if split != 'test'
        else [t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())]
    )
    raw = np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw'][:, -1].copy().view('<u4')
    np.testing.assert_array_equal(raw[:, 72:76], traces[ids])
    for i, w in zip(ids, raw, strict=True):
        assert w[1] == 0x92C0 and not w[2] and w[30] == len(preds[i])
        for j, d in enumerate(preds[i]):
            np.testing.assert_array_equal(w[40 + 8 * j : 48 + 8 * j].view('<i4'), d, err_msg=f'{name} frame {i}')
    return dict(
        boxes=int(raw[:, 30].sum()),
        verified=int((raw[:, 74] != 0).sum()),
        new=int((raw[:, 75] & 1).sum()),
        eyes=int((raw[:, 75] >> 1).sum()),
    )


def main():
    torch.set_num_threads(3)
    report = {}
    for group, split, root, base, new in [
        ('bird', 'hw', inj.SET_DIR, 'bird_p2_hw250', 'bird_dense_hw250'),
        ('eye', 'test', inject_eyes.ROOT, 'eyes_p2', 'eyes_dense'),
        ('field', 'field', field.ROOT, 'field_p2', 'field_dense'),
        ('tiny', 'tiny', tiny.ROOT, 'tiny_p2', 'tiny_dense'),
    ]:
        runs = dict(p2=[base], dense=[new])
        if split in ('hw', 'test'):
            for names in runs.values():
                names.append(names[0].replace('_hw250', '') + '_repeat')
        a = dict(pairs=compare(group, root, base, new, folder=OUT, labels=('p2', 'dense')), trace=check(split, new))
        if split != 'hw':
            a['eyes'] = eyes(root, dict(p2=base, dense=new))
        print(group, a, flush=True)
        a['time'] = sparse_timing.check(root, runs)
        for k, v in a['time'].items():
            print(group, k, v['pooled'])
        report[group] = a
    (OUT / 'timing.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
