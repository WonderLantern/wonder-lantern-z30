# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Use exactly the same candidate decisions as the camera, including new checks."""

import sys
import json
import torch
import numpy as np
from kd_replay import Replay, dd, build, measure, verify
from field_data import KD, OUT


def run(wide=False, flow=False):
    folder = OUT.parent / 'flow01' if flow else OUT.parent / 'wide01' if wide else OUT
    torch.set_num_threads(3)
    build(True, True, True, wide=wide, flow=flow)
    model = Replay(KD / 'guard', field=True, wide=wide, flow=flow)
    for split in sys.argv[1:] or ['dev', 'cal', 'test', 'hw', 'field', 'tiny', 'fresh', 'holdout']:
        imgs = dd.frames(split)
        a = model.raw(imgs)
        if split == 'hw':
            verify(a, model.raw(imgs, True))
        r = measure(split, a)
        b = np.load((OUT.parent / 'wide01' if flow else OUT if wide else KD / 'guard') / (split + '_raw.npy'))
        r.update(
            dropped=int(((a[:, 30] == 0) & (b[:, 30] > 0)).sum()),
            gained=int(((b[:, 30] == 0) & (a[:, 30] > 0)).sum()),
            checks=int((a[:, 77] >= (16 << 20 if wide else 4096)).sum()),
        )
        print(split, r, flush=True)
        np.save(folder / (split + '_raw.npy'), a)
        (folder / (split + '.json')).write_text(json.dumps(r, indent=2))


if __name__ == '__main__':
    wide = '--wide' in sys.argv
    if wide:
        sys.argv.remove('--wide')
    flow = '--flow' in sys.argv
    if flow:
        sys.argv.remove('--flow')
    run(wide or flow, flow)
