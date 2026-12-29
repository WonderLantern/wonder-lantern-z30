# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Create new evaluation-only composites after locking the rank firmware."""

import json
import sys
import torch
import p2_tiny_eyes as tiny
from dense_extra import FRESH
from rank_data import OUT
from verify_p2 import inj, compare, eyes, sparse_timing, inject_eyes

ROOT = inj.HERE / 'data/inject_rank_holdout'


def make():
    tiny.make(ROOT, 329872, (tiny.ROOT, FRESH))
    new = json.loads((ROOT / 'truth.json').read_text())
    for folder in [tiny.ROOT, FRESH, inject_eyes.ROOT]:
        old = json.loads((folder / 'truth.json').read_text())
        for key in ['index', 'background']:
            assert {t[key] for t in new}.isdisjoint(t[key] for t in old if key in t)
    print(len(new), flush=True)


def assess():
    torch.set_num_threads(3)
    names = {n: 'holdout_' + n for n in ('p2', 'rank')}
    report = dict(
        pairs=compare('holdout_p2', ROOT, *names.values(), folder=OUT, labels=('p2', 'rank')),
        eyes=eyes(ROOT, names),
        time=sparse_timing.check(ROOT, {k: [v] for k, v in names.items()}),
    )
    print(report)
    (OUT / 'holdout.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    if sys.argv[1] == 'make':
        make()
    elif sys.argv[1] == 'assess':
        assess()
    elif sys.argv[1] == 'run':
        assert inj.MODE in ('rank', 'p2', 'kd', 'guard', 'real', 'wide', 'flow')
        path = inj.OUT_NPZ.with_name('holdout_' + inj.MODE + '.npz')
        inj.run_usb(set_dir=ROOT, out_npz=path)
        inject_eyes.score(path, ROOT)
