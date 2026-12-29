# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cache complete 80x56 subcell coverage, including frames with no legacy proposals."""

import json
import numpy as np
import torch
from p2_data import OUT as P2, Frozen
import p2_field
import p2_tiny_eyes

OUT = P2.parent / 'dense01'
SPLITS = ['dev', 'train', 'cal', 'test', 'hw', 'field', 'tiny']
EXTRA = {'field': p2_field.ROOT, 'tiny': p2_tiny_eyes.ROOT}


def frames(split):
    if split in EXTRA:
        return np.load(EXTRA[split] / 'pictures.npy')[:, 16:240, 32:352]
    return np.memmap(P2 / (split + '.gray'), mode='r', dtype='u1').reshape(-1, 224, 320)


def truth(split):
    if split not in EXTRA:
        return json.loads((P2 / (split + '.json')).read_text())
    records = json.loads((EXTRA[split] / 'truth.json').read_text())
    data = []
    for t in records:
        box = (np.array(t['boxes'][0]) - [32, 16, 32, 16]).tolist()
        eyes = (np.array(t['eyes']) - [32, 16, 0]).flatten().tolist()
        data.append(['fine', [box + [0, 0, t['scale'], 1] + eyes + [1]]])
    return data


def main():
    OUT.mkdir(exist_ok=True)
    torch.set_num_threads(4)
    net = Frozen()
    for split in SPLITS:
        dest = OUT / (split + '.npy')
        if dest.exists():
            continue
        pics = frames(split)
        temp = OUT / (split + '.partial')
        a = np.lib.format.open_memmap(temp, mode='w+', dtype='u1', shape=(len(pics), 28, 40, 24))
        for j in range(0, len(pics), 128):
            a[j : j + 128] = net(pics[j : j + 128], dense=True)
            if j % 4096 == 0:
                print(split, j, len(pics), flush=True)
        del a
        temp.replace(dest)
        print(split, 'cached', flush=True)


if __name__ == '__main__':
    main()
