# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Post-selection analysis only. Proposal coverage is not detection recall."""

import json
import numpy as np
import torch
import dense_data as dd
import usb_v2_check as usb
from kd_teacher import OUT, Teacher
from kd_replay import BASE, Replay, verify, measure
from verify_kd import retained
from p2_data import Frozen


def cover(truth, scores, step, side):
    order = np.argsort(-scores.astype('f4'), axis=1, kind='stable')[:, :40]
    x = order % side * step + step / 2
    y = order // side * step + step / 2
    best = []
    for i, (_, gt) in enumerate(truth):
        for box in gt:
            l, t, r, b = box[:4]
            if not box[14] or (r - l) * (b - t) >= 1600:
                continue
            k = np.flatnonzero((x[i] >= l) & (x[i] <= r) & (y[i] >= t) & (y[i] <= b))
            best.append(int(k[0]) + 1 if len(k) else 99)
    return {'targets': len(best), **{'top' + str(k): sum(n <= k for n in best) for k in [1, 4, 12, 40]}}


@torch.no_grad()
def coverage(split):
    truth = dd.truth(split)
    ids = [i for i, (s, _) in enumerate(truth) if s == 'wild']
    images = dd.frames(split)[ids]
    truth = [truth[i] for i in ids]
    teacher = Teacher()
    teacher.load_state_dict(torch.load(OUT / 'teacher.pt', map_location='cpu', weights_only=True))
    teacher = teacher.cuda().eval()
    res = {}
    for name, folder in [('rank', BASE), ('full_kd', OUT / 'ep09'), ('selected', OUT / 'selected')]:
        v = Frozen(usb.model('b7m_320', folder))
        maps = np.concatenate([v(images[i : i + 96], packed=True) for i in range(0, len(images), 96)])
        res[name] = cover(truth, maps[:, : 1120 * 12 : 12], 8, 40)
        if name == 'rank':
            t = []
            for i in range(0, len(images), 96):
                p = torch.tensor(v(images[i : i + 96], dense=True), device='cuda')
                x = torch.tensor(images[i : i + 96], device='cuda')
                heat = teacher(x, p)[:, :, :, :4].reshape(-1, 28, 40, 2, 2).transpose(2, 3).reshape(len(x), -1)
                t.append(heat.cpu().numpy())
            res['teacher'] = cover(truth, np.concatenate(t), 4, 80)
    return res


def main():
    torch.set_num_threads(3)
    stats = coverage('test')
    print('raw grid centers', stats, flush=True)
    x = dd.frames('hw')
    for key in ('selected', 'guard'):
        m = Replay(OUT / key)
        w = m.raw(x, cpu=True)
        verify(np.load(OUT / key / 'hw_raw.npy'), w)
        verify(m.raw(x), w)
        print(key, 'checked CPU full graph and GPU', len(w), flush=True)
    base = Replay()
    for split in ['test', 'field', 'tiny', 'fresh', 'holdout', 'hw']:
        a = base.raw(dd.frames(split))
        b = np.load(OUT / 'guard' / (split + '_raw.npy'))
        retained(a, b)
        r = measure(split, a)
        (OUT / 'base' / (split + '.json')).write_text(json.dumps(r, indent=2))
        print(split, 'retained all primary centers and eyes', len(b), 'frames', flush=True)
    (OUT / 'coverage.json').write_text(json.dumps(stats, indent=2))


if __name__ == '__main__':
    main()
