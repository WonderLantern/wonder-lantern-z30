# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Paired controls for large targets and negatives. Reuse independent stills
as controls. Inject a translated view, then the exact original, with a
simulated focus hint. Use the second frame only for paired counts."""

import json
import sys
import numpy as np
import torch
import inject_eyes
import inject_bird as inj
from flow_seq import ROOT as SEQ, stats, Replay, KD, verify, timing

ROOT = SEQ.parent / 'large'


def prepare():
    ROOT.mkdir(exist_ok=True)
    rng = np.random.default_rng(230143)
    data, labels, controls, tags = [], [], [], []
    for path, result in [(inject_eyes.ROOT, 'eyes_flow'), (inj.SET_DIR, 'bird_flow_hw250')]:
        frames = np.load(path / 'pictures.npy')
        actual = np.load(inj.OUT_NPZ.with_name(result + '.npz'))['raw'][:, -1].copy().view('<u4')
        for t, p, row in zip(json.loads((path / 'truth.json').read_text()), frames, actual, strict=True):
            if path == inj.SET_DIR:
                if t['is_bird']:
                    continue
                aim = rng.integers([30, 20], [290, 204])
            else:
                x, y, r, b = t['boxes'][0]
                if (r - x) * (b - y) < 80**2:
                    continue
                aim = np.array([(x + r) / 2 - 32, (y + b) / 2 - 16]) + rng.integers(-12, 13, 2)
            controls.append(row)
            for offset in [2, 0]:
                frame = p.copy()
                frame[16:240, 32 + offset : 352] = p[16:240, 32 : 352 - offset]
                frame[16:240, 32 : 32 + offset] = p[16:240, 32:33]
                x, y = np.clip(aim + [offset, 0], [0, 0], [319, 223]).astype(int)
                packed = int(x + (y << 16))
                seq = 5000 + len(controls)
                frame.view('<u4')[0, :4] = [0x31464142, 0xCEB9BEBD, seq, packed]
                tags.append([seq, packed | 0x80000000])
                data.append(frame)
                labels.append(
                    dict(t, boxes=(np.array(t['boxes']) + [offset, 0, offset, 0]).tolist()) if t['is_bird'] else t
                )
    pictures = np.stack(data)
    torch.set_num_threads(3)
    model = Replay(KD / 'guard', field=True, wide=True, flow=True)
    raw = model.raw(pictures[:, 16:240, 32:352], hints=np.array(tags, dtype='u4'))
    assert not raw[::2, 81].any()
    np.save(ROOT / 'pictures.npy', pictures)
    np.save(ROOT / 'host.npy', raw)
    np.save(ROOT / 'control.npy', np.stack(controls))
    (ROOT / 'truth.json').write_text(json.dumps(labels))
    print('paired inputs', len(raw), stats(raw[1::2], labels[1::2]))


def report():
    raw = np.load(ROOT / 'camera.npz')['raw'][:, -1].copy().view('<u4')
    assert (raw[:, 1] == 0x92C0).all() and not raw[:, 2].any() and (np.diff(raw[:, 24]) == 1).all()
    host = np.load(ROOT / 'host.npy')
    verify(host, raw)
    np.testing.assert_array_equal(host[:, 80:84], raw[:, 80:84])
    labels = json.loads((ROOT / 'truth.json').read_text())[1::2]
    old = np.load(ROOT / 'control.npy')
    new = raw[1::2]
    np.testing.assert_array_equal(old[:, 25], new[:, 25])
    result = {k: dict(**stats(v, labels), timing=timing(v)) for k, v in [('still', old), ('joint', new)]}
    changes = np.array(
        [stats([b], [t])['body'][0] - stats([a], [t])['body'][0] for a, b, t in zip(old, new, labels, strict=True)]
    )
    result.update(lost=int((changes < 0).sum()), gained=int((changes > 0).sum()), verified=len(raw))
    print(result)
    (ROOT / 'results.json').write_text(json.dumps(result, indent=2))


if __name__ == '__main__':
    if sys.argv[1] == 'prepare':
        prepare()
    else:
        if sys.argv[1] == 'run':
            assert inj.MODE == 'flow'
            inj.run_usb(set_dir=ROOT, out_npz=ROOT / 'camera.npz', limit=10000)
        report()
