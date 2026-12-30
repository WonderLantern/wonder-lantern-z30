# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Paired replay. These are transformed stills and simulated AF, not field video."""

import json
import sys
import numpy as np
import torch
import inject_bird as inj
import p2_field
from sparse_timing import timing
from kd_replay import Replay, dd, verify
from field_data import KD

ROOT = KD.parent / 'flow01' / 'sequence'
MODES = ('still', 'history', 'assisted', 'joint', 'wrong')


def vectors():
    rng = np.random.default_rng(14048)
    frames, truth, hints = [], [], []
    for split, path, limit in [('field', p2_field.ROOT, 48), ('hw', inj.SET_DIR, 32)]:
        labels = json.loads((path / 'truth.json').read_text())
        images = dd.frames(split)
        ids = [i for i, t in enumerate(labels) if split == 'field' or not t['is_bird']]
        for i in rng.permutation(ids)[:limit]:
            t = labels[i]
            im = np.pad(images[i], 5, mode='edge').astype(int)
            random = rng.integers([30, 20], [290, 204])
            aim = rng.integers([30, 20], [290, 204])
            if t['is_bird']:
                aim = np.mean(np.array(t['boxes'][0]).reshape(2, 2), 0) - [32, 16]
                aim += rng.integers(-12, 13, 2)
            for x, y, light in [(0, 0, 0), (2, 1, 2), (3, -1, -2), (1, -2, 1)]:
                frames.append(np.clip(im[5 - y : 229 - y, 5 - x : 325 - x] + light, 0, 255).astype('u1'))
                a = dict(t)
                if t['is_bird']:
                    a['boxes'] = (np.array(t['boxes']) + [x, y, x, y]).tolist()
                    a['eyes'] = (np.array(t['eyes']) + [x, y, 0]).tolist()
                truth.append(a)
                hints.append([np.clip(aim + [x, y], [0, 0], [319, 223]), random])
    return np.stack(frames), truth, np.array(hints, dtype='u4')


def prepare():
    ROOT.mkdir(exist_ok=True, parents=True)
    frames, truth, hints = vectors()
    torch.set_num_threads(3)
    model = Replay(KD / 'guard', field=True, wide=True, flow=True)
    pics = []
    host = []
    for k, mode in enumerate(MODES):
        tags = np.zeros((len(frames), 2), 'u4')
        if mode in ('joint', 'wrong', 'history'):
            tags[:, 0] = np.arange(len(frames)) // 4 + 1 + 100 * k
        if mode in ('joint', 'wrong', 'assisted'):
            x, y = hints[:, int(mode == 'wrong')].T
            tags[:, 1] = x | (y << 16) | 0x80000000
        raw = model.raw(frames, hints=tags)
        host.append(raw)
        print(mode, stats(raw, truth), flush=True)
        p = np.full((len(frames), 256, 384), 110, 'u1')
        p[:, 16:240, 32:352] = frames
        header = p.view('<u4')[:, 0, :4]
        header[:, :2] = [0x31464142, 0xCEB9BEBD]
        header[:, 2] = tags[:, 0]
        header[:, 3] = np.where(tags[:, 1], tags[:, 1] & 0x7FFFFFFF, 0xFFFEFFFF)
        pics.append(p)
    np.save(ROOT / 'host.npy', np.concatenate(host))
    np.save(ROOT / 'pictures.npy', np.concatenate(pics))
    (ROOT / 'truth.json').write_text(json.dumps(truth * len(MODES)))


def stats(raw, truth):
    raw = np.asarray(raw)
    hits = fp = total = neg = 0
    eye = np.zeros(3, int)
    for t, row in zip(truth, raw, strict=True):
        if not t['is_bird']:
            neg += 1
            fp += int(row[30] > 0)
            continue
        total += 1
        l, u, r, b = t['boxes'][0]
        ds = [
            d
            for d in row[40 : 40 + int(row[30]) * 8].view('i4').reshape(-1, 8)
            if l <= d[0] / 16 <= r and u <= d[1] / 16 <= b
        ]
        hits += bool(ds)
        distance = [
            np.hypot(d[3] / 16 - x, d[4] / 16 - y) / t['scale'] for d in ds if d[7] for x, y, v in t['eyes'] if v > 0
        ]
        eye += min(distance, default=100) <= np.array([0.05, 0.1, 0.15])
    return dict(
        body=[hits, total],
        fp=[fp, neg],
        eyes=eye.tolist(),
        history=int(raw[:, 81].sum()),
        bonuses=int((raw[:, 82] > 0).sum()),
    )


def report():
    raw = np.load(ROOT / 'camera.npz')['raw'][:, -1].copy().view('<u4')
    assert (raw[:, 1] == 0x92C0).all() and not raw[:, 2].any()
    host = np.load(ROOT / 'host.npy')
    verify(host, raw)
    np.testing.assert_array_equal(host[:, 80:84], raw[:, 80:84])
    truth = json.loads((ROOT / 'truth.json').read_text())
    results = {}
    for mode, rows in zip(MODES, np.split(raw, len(MODES)), strict=True):
        results[mode] = dict(**stats(rows, truth[: len(rows)]), time=timing(rows))
        print(mode, results[mode])
    (ROOT / 'results.json').write_text(json.dumps(results, indent=2))


if __name__ == '__main__':
    if sys.argv[1] == 'prepare':
        prepare()
    else:
        if sys.argv[1] == 'run':
            assert inj.MODE == 'flow'
            inj.run_usb(set_dir=ROOT, out_npz=ROOT / 'camera.npz', limit=10000)
        report()
