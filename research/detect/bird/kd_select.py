# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Quantized checkpoint interpolation and negative-set score calibration."""

import sys
import torch
import numpy as np
from kd_replay import OUT, dd, usb, evaluate, p2_data
import train_bird_v2


def mix(ep, shared, high):
    a = usb.model('b7m_320')
    b = usb.model('b7m_320', OUT / ep)
    with torch.no_grad():
        for k, v in a.layers.items():
            f = high if k.startswith(('p3', 'head8', 'p4_up')) else shared
            for u, w in zip(v.parameters(), b.layers[k].parameters(), strict=True):
                u.lerp_(w, f)
    return a


def stats(m, x):
    v = p2_data.Frozen(m)
    maps = np.concatenate([v(x[i : i + 128], packed=True) for i in range(0, len(x), 128)])
    heads = [maps[:, i * 12 : j * 12 : 12].max(1) for i, j in [(0, 1120), (1120, 1400), (1400, 1470)]]
    return np.round(np.percentile(heads, [50, 85, 95, 98], axis=1).T, 1), maps[:, 17640:40040].astype(float)


def sweep(spec):
    ids = [i for i, (src, _) in enumerate(dd.truth('cal')) if src == 'neg'][-640:]
    imgs = dd.frames('cal')[ids]
    old, p3 = stats(usb.model('b7m_320'), imgs)
    print('old', old.tolist(), p3.mean(), flush=True)
    for name, ep, shared, high in spec:
        m = mix(ep, shared, high)
        scores, feat = stats(m, imgs)
        bias = round(np.median((scores - old)[0, 1:]))
        print(
            name,
            scores.tolist(),
            'P3 mean/diff',
            round(feat.mean(), 2),
            round(abs(feat - p3).mean(), 2),
            'subtract',
            bias,
            flush=True,
        )
        with torch.no_grad():
            m.layers['head8'].conv.bias[0] -= bias * 16 / 255
        dest = OUT / name / 'b7m_320'
        dest.mkdir(parents=True, exist_ok=True)
        torch.save(
            dict(
                state=m.state_dict(),
                config='b7m',
                size=(320, 224),
                phase='qat',
                rep=False,
                source=ep,
                shared=shared,
                high=high,
                bias=bias,
            ),
            dest / 'qat.pt',
        )
        evaluate([name], ['dev', 'cal'])


def select(name):
    src = OUT / name / 'b7m_320'
    dest = OUT / 'selected/b7m_320'
    dest.mkdir(parents=True, exist_ok=True)
    (dest / 'qat.pt').write_bytes((src / 'qat.pt').read_bytes())
    model = usb.model('b7m_320', dest.parent)
    train_bird_v2.export(model, dest / 'bird.qnn', False)
    (dest.parent / 'source.txt').write_text(name)


if __name__ == '__main__':
    torch.set_num_threads(3)
    if '--hard' in sys.argv:
        sweep(
            [
                ('reg5', 'hard05', 1.0, 1.0),
                ('protect', 'hard05', 0.0, 1.0),
                ('safe', 'hard05', 0.0, 0.25),
                ('protect1', 'hard01', 0.0, 0.15),
            ]
        )
    elif len(sys.argv) > 1:
        select(sys.argv[1])
    else:
        sweep(
            [
                ('full', 'ep09', 1.0, 1.0),
                ('half', 'ep09', 0.5, 0.5),
                ('low', 'ep09', 0.18, 0.25),
                ('branch', 'ep09', 0.0, 0.5),
                ('branch2', 'ep05', 0.0, 0.25),
                ('branch3', 'ep01', 0.0, 0.35),
            ]
        )
