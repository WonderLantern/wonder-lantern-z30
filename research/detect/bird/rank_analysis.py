# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Freeze model weights and compare the shortlist against top-1; keep held-out images out."""

from functools import partial
import json
import numpy as np
import torch
from eval_rank import OUT, measure, results


def main():
    torch.set_num_threads(3)
    report = {}
    for split in ('test', 'field', 'tiny', 'fresh', 'hw'):
        original = json.loads((OUT / 'metrics.json').read_text())[split]
        report[split] = {'deployed': original}
        for mode, params in [('first', dict(choices=1)), ('higher', dict(cutoff=716)), ('lower', dict(cutoff=660))]:
            a = measure(split, partial(results, **params))
            print(split, mode, a['boxes'][0], a['fp'], np.array(a['eyes'])[:, 1].sum(), flush=True)
            report[split][mode] = a
    (OUT / 'analysis.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
