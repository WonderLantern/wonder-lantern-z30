# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Everything the camera's detection hardware found, not just the faces the stock program lists.

  python research/detect/face/candidates.py SET OUT.npz [--image EG.bin]

OUT comes from inject_test.py run (a patch built since 2026-12-24). The hardware leaves candidates with a score;
the coprocessor's program turns the score into a level from 0 to 10 and lists levels 8, 9 and 10 only (800, 900 and
1000 points). This reads the whole list, checks it against the stock faces, and counts how many real faces
and false alarms there are from each level up. The program's tables are read from the EG image, see
docs/subject-detect-research.md and ba2.py.
"""
import argparse
import json
import struct
from pathlib import Path

import numpy as np

import inject_test as it
import screen_test as st
from ba2 import LENGTH, PROGRAM

LISTED, HEAD, MOST = 192, 32, 1024
IMAGE = it.ROOT / 'build' / 'expeed6' / 'eg.bin'
KINDS, SIZES = 28, 25                                  # kinds 8 to 27 have levels; window sizes 226 down to 20
SIZE, MARGIN, LEVELS = 0x40023258, 0x400231F8, 0x60004F40
ADAPTS = 0x40022E50                                    # holds the table's address
DATA = 0xCE778                                         # where the program keeps its initial data
CODE, RAM = 0x40000000, 0x60000000


class Tables:
    """The coprocessor program's own tables."""

    def __init__(self, image=IMAGE):
        with open(image, 'rb') as f:
            f.seek(PROGRAM)
            self.program = f.read(LENGTH)
        flags, = self.read('<I', ADAPTS)
        self.adapts = np.array(self.read(f'<{KINDS}B', flags), bool)
        self.size = np.array(self.read(f'<{SIZES}H', SIZE))
        self.margin = np.array(self.read(f'<{SIZES}H', MARGIN))
        self.levels = np.array(self.read(f'<{KINDS * 10}I', LEVELS)).reshape(KINDS, 10)
        if self.size[0] != 226 or self.size[-1] != 20 or self.levels[8, 9] != 2801:
            raise SystemExit(f'{image} is not the C 1.20 EG image')

    def read(self, form, address):
        return struct.unpack_from(form, self.program, address - RAM + DATA if address >= RAM else address - CODE)


def candidates(result, tables):
    """(rows (cx, cy, size, level) in the 384 x 256 frame, level with a fraction; how many the camera had) of one
    raw result, or (None, 0) without a sound list."""
    head = struct.unpack_from('<8I', result, LISTED) if len(result) > LISTED else (0,)
    if head[0] != 1:
        return None, 0
    n = min(head[1], MOST)
    word = np.frombuffer(result, '<u4', 2 * n, LISTED + HEAD).reshape(n, 2).astype(np.int64)
    score, kind = word[:, 0] & 0x3FFFFF, word[:, 0] >> 24 & 31
    step, x, y = word[:, 1] & 63, word[:, 1] >> 12 & 1023, word[:, 1] >> 22
    r = it.parse(bytes(result[:LISTED]))
    w, h = r['w'], r['h']
    if ((kind < 8) | (kind >= KINDS) | (step >= SIZES)).any():
        return None, head[1]
    size = tables.size[step]
    if ((x + size > w + 2) | (y + size > h + 2)).any():
        return None, head[1]
    # A few kinds are of a tighter window: it grows as far as the frame allows (program, 0x5182).
    grow = np.minimum.reduce([x, y, w - x - size, h - y - size, 2 * tables.margin[step]])
    grow = np.where(tables.adapts[kind], np.maximum(grow, 0), 0)
    x1, y1, _, _ = it.window(r)
    limit = tables.levels[kind]
    level = (score[:, None] > limit).sum(1)
    low = np.where(level > 0, limit[np.arange(n), np.maximum(level, 1) - 1], 0)
    high = np.where(level < 10, limit[np.arange(n), np.minimum(level, 9)], limit[:, 9] * 2)
    part = np.clip((score - low) / np.maximum(high - low, 1), 0, 0.999)
    return np.stack([x1 + x + size / 2, y1 + y + size / 2, size + 2 * grow, level + part], 1), head[1]


def merge(rows, overlap=0.4):
    """One row for each place, the best: rows overlap when their squares do (intersection over union)."""
    rows, kept = rows[np.argsort(-rows[:, 3], kind='stable')], []
    while len(rows):
        best = rows[0]
        kept.append(best)
        both = [np.clip(np.minimum(rows[:, k] + rows[:, 2] / 2, best[k] + best[2] / 2) -
                        np.maximum(rows[:, k] - rows[:, 2] / 2, best[k] - best[2] / 2), 0, None) for k in (0, 1)]
        inter = both[0] * both[1]
        rows = rows[inter / (rows[:, 2] ** 2 + best[2] ** 2 - inter) <= overlap]
    return np.array(kept).reshape(-1, 4)


def agree(rows, item):
    """Whether a stock face is among the candidates: same place and size, and a level the program lists."""
    cx, cy, size, _ = item
    return bool(len(rows)) and bool(((np.hypot(rows[:, 0] - cx, rows[:, 1] - cy) < 0.3 * size) & (rows[:, 3] >= 7.999) &
                                     (np.abs(np.log(rows[:, 2] / size)) < 0.5)).any())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('set', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--image', type=Path, default=IMAGE)
    a = p.parse_args()
    raw, tables = np.load(a.out)['raw'], Tables(a.image)
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    pictures = np.load(a.set / 'pictures.npy', mmap_mode='r')
    truth = json.loads((a.set / 'truth.json').read_text())
    _, truths, _, stock, kept = it.prepare(pictures, truth, results)
    rows, counts = zip(*(candidates(raw[n, -1].tobytes(), tables) for n in kept))
    good = [k for k, r in enumerate(rows) if r is not None]
    print(f'{len(kept)} pictures, {len(good)} with a sound candidate list; candidates in a picture: '
          f'median {np.median(counts):.0f}, 95 % up to {np.percentile(counts, 95):.0f}, most {max(counts)} '
          f'({sum(c > MOST for c in counts)} cut off at {MOST})')
    if not good:
        raise SystemExit('No candidates to count')
    known = [agree(rows[k], item) for k in good for item in stock[k]]
    print(f'{sum(known)} of {len(known)} stock faces are among them (nearly all must be, or this reading is wrong)')
    truths, stock = [truths[k] for k in good], [stock[k] for k in good]
    found = [merge(rows[k]) for k in good]
    print(f"{'':12} {'false':>6} {'found':>13}  " + ''.join(f'{f"{x}-{y}" if y < 999 else f"{x}+":>16}' for x, y in st.BUCKETS))

    def show(name, tallied, level):
        f, got, of, parts = st.numbers(tallied, level)
        print(f'{name:12} {f:6d} {got:4d}/{of:<4d} {got / max(of, 1):4.0%}  ' + ''.join(f'{f"{x}/{y} {x / max(y, 1):.0%}":>16}' for x, y in parts))
    show('stock', st.tally(stock, truths)[0], -np.inf)
    ratio = st.usual_ratio([f[f[:, 3] >= 8] for f in found], truths)
    tallied = []
    for f, t in zip(found, truths):
        out, hit, sides = st.judge(f, t, ratio)
        tallied.append((np.array([s for s, k in out if k == 0]), hit, sides))
    for level in range(10, -1, -1):
        show(f'level {level}+', tallied, level - 1e-6)


if __name__ == '__main__':
    main()
