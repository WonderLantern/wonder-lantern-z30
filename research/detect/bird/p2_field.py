# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unmodified scenes in the official CUB and NABirds test partitions with small birds and visible eyes."""

import json
import sys
from PIL import Image
import numpy as np
import inject_bird as inj
import inject_eyes
import v2_data as data
import prepare_data as pd

ROOT = inj.HERE / 'data/inject_p2_field'


def make():
    records = []
    for src, (folder, parts, left, right) in enumerate(
        [('CUB_200_2011', pd.CUB_HEAD_PARTS, 7, 11), ('nabirds', pd.NAB_HEAD_PARTS, 3, 4)]
    ):
        path = data.ROOT / folder
        sizes = {}
        if src:
            for line in (path / 'sizes.txt').read_text().splitlines():
                key, w, h = line.split()
                sizes[key] = int(w), int(h)
        for r in pd.parse_bird_dataset(path, src, parts, left, right):
            if r['is_train'] or not ({left, right} & set(r['parts'])):
                continue
            w, h = sizes.get(r['path'].stem, (0, 0))
            if w and np.sqrt(np.prod(r['bbox'][2:])) * min(320 / w, 228 / h) > 41:
                continue
            records.append(r)
    truth = []
    pics = []
    for j in np.random.default_rng(4779).permutation(len(records)):
        r = records[j]
        with Image.open(r['path']) as im:
            ratio = min(320 / im.width, 228 / im.height)
            w, h = round(im.width * ratio), round(im.height * ratio)
            b, head, eyes = pd.build_head_and_eyes(r, w / im.width, h / im.height, w, h)
            if min(b[2:]) < 12 or np.sqrt(b[2] * b[3]) >= 40 or max(eyes[2], eyes[5]) <= 0:
                continue
            x, y = 32 + (320 - w) // 2, 14 + (228 - h) // 2
            p = np.full((256, 384), 110, dtype='u1')
            p[y : y + h, x : x + w] = np.asarray(im.convert('L').resize((w, h), Image.Resampling.BILINEAR))
        eyes = eyes.reshape(2, 3) + [x, y, 0]
        b[:2] += [x, y]
        b[2:] += b[:2]
        if b[1] < 16 or b[3] > 240:
            continue
        truth.append(
            dict(
                source=int(r['src']),
                index=int(j),
                is_bird=True,
                boxes=[b.tolist()],
                eyes=eyes.tolist(),
                scale=float(head[2]),
            )
        )
        pics.append(p)
        if len(pics) == 250:
            break
    assert pics
    ROOT.mkdir(exist_ok=True, parents=True)
    np.save(ROOT / 'pictures.npy', np.stack(pics))
    (ROOT / 'truth.json').write_text(json.dumps(truth))
    print('field', len(pics), np.bincount([t['source'] for t in truth]))


if __name__ == '__main__':
    if sys.argv[1] == 'make':
        make()
    elif sys.argv[1] == 'run':
        assert inj.MODE in ('p2', 'body_one', 'dense', 'rank', 'kd', 'guard', 'real', 'wide', 'flow')
        path = inj.OUT_NPZ.with_name('field_' + inj.MODE + '.npz')
        inj.run_usb(set_dir=ROOT, out_npz=path)
        inject_eyes.score(path, ROOT)
