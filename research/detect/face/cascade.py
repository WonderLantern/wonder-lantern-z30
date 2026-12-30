# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The classifiers of the camera's detection hardware, as numbers.

  python research/detect/face/cascade.py [--raw data/results/raw1.npz] [--image EG.bin]

Groups 0 to 7 of the face detector choose which of the groups 8 to 27 looks at a window; each of those is a sum of
1024 trees, and the number of the group is the "kind" of a candidate (candidates.py). A tree has three nodes: node 0
chooses node 1 or 2, whose answer adds or takes away the tree's weight. A node compares one of 16 feature maps at one
place of a 32 x 32 window with a threshold; the three maps of a tree always differ. Record: 6 bytes with, for each
node, 10 bits of place and 4 bits of map, then one more bit; and 4 bytes with three thresholds and the weight (sign
and 7 bits). How the hardware computes the maps, and what the last bit does, is not known yet.
With --raw, every group's threshold is compared with the scores the camera gave. Reads the user's own EG image.
"""
import argparse
import struct
from pathlib import Path

import numpy as np

from candidates import CODE, IMAGE, LISTED, MOST, Tables

DETECTORS = 0x40022E24                                 # holds the address of the table of detectors
FACE, ANGLES = 0, 4


def detector(tables, number):
    """[(places (n, 3), maps (n, 3), last bit (n,), thresholds (n, 3), weights (n,), group threshold)]."""
    at, = tables.read('<I', tables.read('<I', DETECTORS)[0] + 4 * number)
    data, local, _, groups = tables.read('<4I', at)
    out = []
    for g in range(groups):
        first, size, second, size2, _ = tables.read('<5I', at + 0x9C + 0x14 * g)
        n = size2 // 4
        if size != 6 * n:
            raise ValueError('a group with longer records')
        rows = np.frombuffer(tables.program, np.uint8, 6 * n, data + first - CODE).reshape(n, 6).astype(np.int64)
        word = (rows << (8 * np.arange(6))).sum(1)
        rest = np.frombuffer(tables.program, np.uint8, 4 * n, data + second - CODE).reshape(n, 4).astype(int)
        node = np.stack([word >> 14 * k & 0x3FFF for k in range(3)], 1)
        limit = struct.unpack('<H', bytes(tables.read('<2B', local + 0x900 + 16 * g + (10 if g >= 8 else 0))))[0]
        out.append((node & 1023, node >> 10, word >> 42 & 1, rest[:, :3],
                    np.where(rest[:, 3] > 127, -1, 1) * (rest[:, 3] & 127), limit))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--raw', type=Path)
    p.add_argument('--image', type=Path, default=IMAGE)
    a = p.parse_args()
    tables = Tables(a.image)
    faces = [detector(tables, FACE + k) for k in range(ANGLES)]
    trees = [np.concatenate([g[1] for g in faces[0][:8]]), np.concatenate([g[1] for g in faces[0][8:]])]
    for name, m in zip(('choosing', 'scoring'), trees):
        d = (m[:, 0] != m[:, 1]) & (m[:, 0] != m[:, 2]) & (m[:, 1] != m[:, 2])
        print(f'{name}: {len(m)} trees, {d.mean():.1%} with three different maps')
    if a.raw is None:
        return
    seen = {}
    for r in np.load(a.raw)['raw'][:, -1]:
        r = r.tobytes()
        ok, n = struct.unpack_from('<2I', r, LISTED)
        if ok == 1:
            for score, _ in np.frombuffer(r, '<u4', 2 * min(n, MOST), LISTED + 32).reshape(-1, 2):
                seen.setdefault(int(score) >> 24 & 31, []).append(int(score) & 0x3FFFFF)
    print('group  weights together  threshold at 0/90/180/-90 degrees  camera: count, lowest, highest score')
    for g in range(8, 28):
        s = seen.get(g, [])
        print(f'{g:5} {np.abs(faces[0][g][4]).sum():17} {str([f[g][5] for f in faces]):>34}  {len(s):6} '
              + (f'{min(s):6} {max(s):6}' if s else ''))


if __name__ == '__main__':
    main()
