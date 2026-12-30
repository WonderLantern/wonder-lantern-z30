# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Match new P2 diagnostics and all fields against the integer replay, with paired timing."""

import json
import csv
import torch
import numpy as np
import inject_eyes
import inject_bird as inj
import p2_tiny_eyes as tiny
import p2_field as field
import sparse_timing
from eval_p2 import OUT, results


def check(split, name):
    r, preds, traces = results(split)
    ids = (
        range(r.n) if split == 'hw' else [t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())]
    )
    raw = np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw'][:, -1].copy().view('<u4')
    np.testing.assert_array_equal(raw[:, 36:40], traces[list(ids)])
    total = 0
    for i, w in zip(ids, raw, strict=True):
        assert w[1] == 0x92C0 and not w[2] and w[30] == len(preds[i])
        for j, d in enumerate(preds[i]):
            np.testing.assert_array_equal(w[40 + j * 8 : 48 + j * 8].view('<i4'), d, err_msg=f'{name} frame {i}')
            total += 1
    print(name, len(raw), total)
    return total


def eyes(root, names):
    counts = {}
    for key, name in names.items():
        p = inj.OUT_NPZ.with_name(name + '.npz')
        error = inject_eyes.score(p, root)
        counts[key] = [int((error <= v).sum()) for v in [0.05, 0.10, 0.15]]
    return counts


def compare(group, root, base, p2, *, folder=OUT, labels=('body_one', 'p2')):
    truth = json.loads((root / 'truth.json').read_text())
    hits = []
    for name in [base, p2]:
        raw = np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw']
        marked = set()
        for i, (t, frame) in enumerate(zip(truth, raw, strict=True)):
            for d in inj.parse_result(frame[-1].tobytes())['dets']:
                for j, (l, u, r, b) in enumerate(t['boxes']):
                    if (i, j) not in marked and l <= d['cx'] <= r and u <= d['cy'] <= b:
                        marked.add((i, j))
                        break
        hits.append(marked)
    with (folder / (group + '_pairs.csv')).open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['frame', 'box', 'scale_px', *labels])
        for i, t in enumerate(truth):
            for j, (l, u, r, b) in enumerate(t['boxes']):
                writer.writerow(
                    [i, j, round(np.sqrt((r - l) * (b - u)), 3), int((i, j) in hits[0]), int((i, j) in hits[1])]
                )
    a, b = hits
    return dict(base=len(a), gained=len(b - a), lost=len(a - b), **{labels[1]: len(b)})


if __name__ == '__main__':
    torch.set_num_threads(3)
    report = dict(bird_boxes=check('hw', 'bird_p2_hw250'), eye_boxes=check('test', 'eyes_p2'))
    report['bird'] = sparse_timing.check(
        inj.SET_DIR,
        dict(
            previous=['bird_body_one_hw250', 'bird_body_one_repeat'],
            base=['bird_p2_control'],
            p2=['bird_p2_hw250', 'bird_p2_repeat'],
        ),
    )
    report['eye'] = sparse_timing.check(
        inject_eyes.ROOT,
        dict(
            previous=['eyes_body_one', 'eyes_body_one_repeat'],
            base=['eyes_p2_control'],
            p2=['eyes_p2', 'eyes_p2_repeat'],
        ),
    )
    report['tiny'] = sparse_timing.check(tiny.ROOT, dict(base=['tiny_body_one'], p2=['tiny_p2']))
    report['field'] = sparse_timing.check(field.ROOT, dict(base=['field_body_one'], p2=['field_p2']))
    report['pairs'] = {}
    for group, root, base, p2 in [
        ('bird', inj.SET_DIR, 'bird_p2_control', 'bird_p2_hw250'),
        ('eye', inject_eyes.ROOT, 'eyes_p2_control', 'eyes_p2'),
        ('tiny', tiny.ROOT, 'tiny_body_one', 'tiny_p2'),
        ('field', field.ROOT, 'field_body_one', 'field_p2'),
    ]:
        report['pairs'][group] = compare(group, root, base, p2)
        print(group, report['pairs'][group])
        for key, val in report[group].items():
            print(group, key, val['pooled'])
    report['visible'] = eyes(inject_eyes.ROOT, dict(base='eyes_p2_control', p2='eyes_p2'))
    report['scaled'] = eyes(tiny.ROOT, dict(base='tiny_body_one', p2='tiny_p2'))
    report['natural'] = eyes(field.ROOT, dict(base='field_body_one', p2='field_p2'))
    (OUT / 'timing.json').write_text(json.dumps(report, indent=2))
