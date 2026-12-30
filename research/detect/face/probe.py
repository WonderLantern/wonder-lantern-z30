# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Can the camera's detection hardware run classifiers of ours, and what are its 16 feature maps?

  python research/detect/face/probe.py check SET OUT.npz     camera on USB, level, in live view, detection on "people"

The camera runs the patch of tools/build_dsp_log.py --card --inject. check goes from the smallest change to the largest
and stops at the first step that does not do what it should:
  place   the stock tables in use, our block only lying in its place: nothing else may write there
  same    the stock tables from that place: the candidates must be those of the untouched camera
  raise   one group's threshold raised: its lowest scores must follow
  five    the stock five-group detector in the face detector's place: its groups must answer
  logic   a few trees of ours whose nodes are always true or always false: what each case adds (value() says what it should)
  grey    trees of ours that measure every feature map, on plain grey pictures
  edges   the same on ramps and stripes of several directions, and on noise
Only tables change (cascade.py has the format). The program that the hardware's own sequencer runs is always one of
the stock ones, unchanged: its instructions are only partly understood. The trees fit in an unused part of the table
block, which the coprocessor loads again for every detection. A group needs eight batches to fill the
hardware's eight partial sums (with fewer, sums of earlier detections count too). The camera puts everything back when
this ends, when it hears nothing for about 30 s, and at power-off.

The coprocessor's data cache keeps what it has read of the tables, some of it for good (measured: a new threshold is
used after one busy picture, a new detector pointer never). So nothing changes in a place it has read: the
description and the table block go to the end of the detection's workspace, which the coprocessor drops from its cache
at the start of every detection. Only the detector pointers of the camera angles 1 to 3 change, once, to point there;
they are not used as long as the camera is level.
"""
import argparse
import struct
import time
from pathlib import Path

import numpy as np

import inject_test as it
from candidates import CODE, IMAGE, LISTED, MOST, Tables
from cascade import DETECTORS

DESC, TABLE = 0x318, 0xB00                             # bytes of a detector's description and of its table block
ROOM = 0x28C, 0x500                                    # unused in the five-group detector's block, and loaded with it;
                                                       # the sequencer's program ends just before it
PARAMS, ROW, LIMIT_AT = 0x900, 16, 10                  # the groups' parameters in the block
LOCAL = 0x2000, 0x37000                                # where the hardware's memory holds the data of the two detectors
FACE, FIVE = 0, 8                                      # numbers in the table of detectors
WHY = ('fine', 'no program area', 'bad list', 'the program is not the stock one',
       'the camera was not level at first: switch it off and on, level', 'other descriptions were used before: switch it off and on')
SHOWN, MOST_FOUND = 1, 1000
OURS, WATCH = 1, 4                                     # the angle whose pointer is ours; 4: stock tables, block in place
DESC_AT, DESC_USED = 0x620, 0x2CC                      # a description fits into the part of the block that is never loaded
SPACE, FROM_END = 0x28000, 0x1000                      # the workspace's size, and where in it the block goes
GATE, TREES, PART = 16, 64, 8                          # trees in group 0, in the others, and in one of their 8 batches
GATE_AT, TREES_AT = (0x418, 0xA58), (0x290, 0x950)      # places in the block: maps and places, thresholds and weights
SLOT = 0x1000                                          # the hardware's memory has two places for a block: this one is used
COUNTS = 0x510                                         # in the block: batch sizes less 1, of group 0 and of the others
BASE = 319                                             # a score is this and what the 64 trees add
PLACE = 16 * 32 + 16                                   # the middle of the window
LEVELS = tuple(range(0, 256, 15))
LIMITS = tuple(range(5, 256, 5))
STEPS = 'place', 'same', 'raise', 'five', 'logic'         # where check can start


class Stock:
    """The face detector's and the five-group detector's description and block, at angle 0."""

    def __init__(self, tables):
        def of(number):
            at, = tables.read('<I', tables.read('<I', DETECTORS)[0] + 4 * number)
            block = tables.read('<I', at + 4)[0]
            return at - CODE, bytes(tables.read(f'<{DESC}B', at)), block - CODE, bytes(tables.read(f'<{TABLE}B', block))
        _, self.desc, _, self.block = of(FACE)
        self.pointers = tables.read('<I', DETECTORS)[0] - CODE + 4 * (FACE + 1)
        _, self.five_desc, _, self.five_block = of(FIVE)

    def pieces(self, place):
        """The change for the camera; place: the block's address as the coprocessor sees it."""
        return [(self.pointers, struct.pack('<I', place + DESC_AT) * 3)]

    @staticmethod
    def together(desc, block, place):
        assert len(block) == TABLE and not any(block[DESC_AT:DESC_AT + DESC_USED]) and not any(desc[DESC_USED:])
        return block[:DESC_AT] + desc[:4] + struct.pack('<I', place) + desc[8:DESC_USED] + block[DESC_AT + DESC_USED:]

    def limit(self, group):
        return struct.unpack_from('<H', self.block, PARAMS + ROW * group + LIMIT_AT)[0]

    def same(self):
        return self.desc, self.block

    def raised(self, group, by):
        block = bytearray(self.block)
        at = PARAMS + ROW * group + LIMIT_AT
        struct.pack_into('<H', block, at, struct.unpack_from('<H', block, at)[0] + by)
        return self.desc, bytes(block)

    def five(self):
        """Its data stays where the coprocessor put it at start: only the offsets change."""
        desc = bytearray(self.five_desc)
        for g in range(struct.unpack_from('<I', desc, 12)[0]):
            for at in (0x9C + 0x14 * g, 0xA4 + 0x14 * g):
                struct.pack_into('<I', desc, at, struct.unpack_from('<I', desc, at)[0] + LOCAL[1] - LOCAL[0])
        return bytes(desc), self.five_block

    def own(self, trees):
        """Group 0 lets every window go on; groups 1 to 4 all have the same trees, so that the best of the four is that
        group's score. trees: up to 64 rows of tree()."""
        if len(trees) > TREES:
            raise ValueError(f'{len(trees)} trees, there is room for {TREES}')
        trees = np.concatenate([trees, always(TREES - len(trees), 0)])
        desc, block = bytearray(self.five_desc), bytearray(self.five_block)
        struct.pack_into('<2I', desc, 0x10, 0, 0)      # every group has three-node trees
        struct.pack_into('<2I', block, COUNTS, 0x3FFF, PART - 1)
        for (first, second), rows in ((GATE_AT, always(GATE, 100)), (TREES_AT, trees)):
            n = len(rows)
            assert not any(block[first:first + 6 * n]) and not any(block[second:second + 4 * n])
            block[first:first + 6 * n] = rows[:, :6].tobytes()
            block[second:second + 4 * n] = rows[:, 6:].tobytes()
        for g in range(5):
            (first, second), n, batch = (TREES_AT, TREES, 2 * PART) if g else (GATE_AT, GATE, GATE)
            struct.pack_into('<5I', desc, 0x9C + 0x14 * g, first + SLOT - LOCAL[0] & 0xFFFFFFFF, 6 * n,
                             second + SLOT - LOCAL[0] & 0xFFFFFFFF, 4 * n, 2 * PART if g < 4 else 0)
            struct.pack_into('<I', desc, 0x18 + 4 * g, n)
            struct.pack_into('<H', block, 8 * g + 6, batch)
            block[PARAMS + ROW * g + 2:PARAMS + ROW * (g + 1)] = bytes(ROW - 2)      # no early end, threshold 0
        return bytes(desc), bytes(block)


def tree(maps, limits, weight, if_not=0, if_so=0, places=(PLACE,) * 3):
    """One tree's 10 bytes. Node k is true when map maps[k] at places[k] (x + 32 y) reaches limits[k]. The first node
    chooses: the third decides if it is true, the second if not. True adds weight, false takes weight + 1 away;
    if_so and if_not turn that round for the third and the second."""
    if len(set(maps)) != 3:
        raise ValueError('the three maps of a tree must differ')
    word = if_so << 42
    for k, (p, m) in enumerate(zip(places, maps)):
        word |= (p | m << 10) << 14 * k
    return np.frombuffer(word.to_bytes(6, 'little') + bytes([*limits, weight | if_not << 7]), np.uint8)


def value(nodes, weight, if_not, if_so):
    """What a tree adds, as tree() says."""
    a, b, c = nodes
    return weight if (c != if_so if a else b != if_not) else -weight - 1


def always(n, weight):
    """n trees that add weight."""
    return np.repeat(tree((0, 1, 2), (0, 0, 0), weight)[None], n, 0)


# --- the experiments --------------------------------------------------------------------------

CASES = [(a, b, c, if_not, if_so) for if_not in (0, 1) for if_so in (0, 1) for a in (0, 1) for b in (0, 1) for c in (0, 1)]
WEIGHTS = 1, 2, 4, 9, 18, 37, 75                       # 2 w + 1 is more than all before it together


def logic():
    """(trees, the cases they hold), 7 at a time. A node's threshold is 0 where the case has 1, 255 where it has 0."""
    for k in range(0, len(CASES), len(WEIGHTS)):
        part = CASES[k:k + len(WEIGHTS)]
        rows = [tree((0, 1, 2), [0 if v else 255 for v in case[:3]], w, *case[3:]) for w, case in zip(WEIGHTS, part)]
        yield np.concatenate([np.stack(rows), always(TREES - len(rows), 20)]), part


def signs(score, count):
    """Which of a list's first `count` trees were added; None if that cannot be."""
    less, out = BASE + 20 * (TREES - count) + sum(WEIGHTS[:count]) - score, []
    for w in reversed(WEIGHTS[:count]):
        out.append(less < 2 * w + 1)
        less -= 0 if out[-1] else 2 * w + 1
    return out[::-1] if less == 0 else None


def ladder(m, limits, place=PLACE):
    """Trees that count how many of `limits` map m reaches at a place: 5 each on top of FLOOR."""
    others = [k for k in (0, 1, 2) if k != m][:2]
    rows = [tree((m, *others), (int(t), 0, 0), 2, if_not=1, places=(place, 0, 0)) for t in limits]
    return np.concatenate([np.stack(rows), always(TREES - len(rows), 20)])


def reached(score, count):
    """How many limits of a ladder of `count` were reached."""
    return (np.asarray(score) - BASE - 20 * (TREES - count) + 3 * count) / 5


# --- camera -----------------------------------------------------------------------------------

def install(cam, pieces, patience=5.0, sleep=time.sleep):
    """Have the camera put the descriptions in place."""
    w = cam.words()
    head = struct.pack('<I', len(pieces)) + b''.join(struct.pack('<2I', at, len(d)) for at, d in pieces)
    cam.write(w[it.LIST], head.ljust(0x100, b'\0') + b''.join(d for _, d in pieces))
    cam.put(it.LIST_WANTED, 1)
    end = time.monotonic() + patience
    while time.monotonic() < end:
        w = cam.words()
        if w[it.LIST_USED] == 1:
            return
        if w[it.LIST_WANTED] == 0:
            raise SystemExit(f'The camera refused the tables: {WHY[min(w[it.LIST_WHY], 5)]}')
        sleep(0.05)
    raise SystemExit('The camera did not take the tables. Is it in live view with subject detection on "people"?')


def found(result):
    """(scores, kinds, sizes, x, y) of one raw result, or None without a list."""
    ok, n = struct.unpack_from('<2I', result, LISTED)
    if ok != 1:
        return None
    a = np.frombuffer(result, '<u4', 2 * min(n, MOST), LISTED + 32).reshape(-1, 2).astype(np.int64)
    return a[:, 0] & 0x3FFFFF, a[:, 0] >> 24 & 31, a[:, 1] & 63, a[:, 1] >> 12 & 1023, a[:, 1] >> 22


class Run:
    def __init__(self, cam, stock, sleep=time.sleep):
        self.cam, self.stock, self.sleep, self.kept = cam, stock, sleep, {}
        w = cam.words()
        if w[it.SENT] != w[it.DONE]:
            raise SystemExit('The camera still has pictures waiting')
        if w[it.LIST_USED]:
            raise SystemExit('Tables of an earlier run are still in place: wait 30 s')
        cam.put(it.USE, 0)

    def install(self, raw):
        """raw: a result with a list of candidates, where the coprocessor noted that list's address."""
        w = self.cam.words()
        if w[it.SPACE_BYTES] != SPACE:
            raise SystemExit(f'The workspace has {w[it.SPACE_BYTES]:#x} bytes, not {SPACE:#x}')
        place = w[it.SPACE] + SPACE - FROM_END & ~63
        seen = struct.unpack_from('<I', raw, LISTED + 8)[0] - (w[it.SPACE] + 0x2CF & ~0xFF)      # its address minus the ARM's
        if not 0x60000000 <= place + seen & 0xFFFFFFFF < 0x61500000 or seen & 0xFF:
            raise SystemExit(f'The list of candidates is not where it should be ({seen & 0xFFFFFFFF:#x})')
        self.cam.put(it.PLACE, place)
        self.place = place + seen & 0xFFFFFFFF
        install(self.cam, self.stock.pieces(self.place), sleep=self.sleep)

    def __call__(self, name, tables, pictures):
        """found() of every picture. tables: None for the camera's own, (description, block), or the bytes
        of a block that only lies in its place."""
        cam = self.cam
        before = cam.words()
        if tables is not None:
            cam.write(before[it.BLOCK], tables if isinstance(tables, bytes) else self.stock.together(*tables, self.place))
        cam.put(it.LIMIT, MOST_FOUND)
        cam.put(it.USE, 0 if tables is None else WATCH if isinstance(tables, bytes) else OURS)
        raw, w = it.run(cam, pictures, SHOWN, sleep=self.sleep)
        self.kept[name] = raw
        if len(raw) < len(pictures):
            raise SystemExit(f'{name}: the camera stopped')
        if w[it.CHANGED] != before[it.CHANGED]:
            raise SystemExit(f'{name}: something else wrote where our block was')
        if tables is not None and not w[it.LIST_USED]:
            raise SystemExit(f'{name}: the camera went back to its own tables meanwhile')
        return [found(r[-1].tobytes()) for r in raw]


def flat(levels):
    return np.stack([np.full((it.H, it.W), v, np.uint8) for v in levels])


def directed():
    """(names, pictures): brightness rising towards an angle (0 right, 90 down), stripes across an angle, noise."""
    y, x = np.mgrid[:it.H, :it.W].astype(float)
    names, out = [], []
    for angle in range(0, 360, 45):
        v = x * np.cos(np.deg2rad(angle)) + y * np.sin(np.deg2rad(angle))
        names.append(f'ramp {angle}')
        out.append(60 + 160 * (v - v.min()) / (v.max() - v.min()))
    for angle in range(0, 180, 45):
        v = x * np.cos(np.deg2rad(angle)) + y * np.sin(np.deg2rad(angle))
        names.append(f'stripes {angle}')
        out.append(128 + 70 * np.sin(v * 2 * np.pi / 24))
    names.append('noise')
    out.append(np.random.default_rng(1).integers(0, 256, (it.H, it.W)))
    return names, np.stack(out).round().astype(np.uint8)


def total(results):
    return sum(len(r[0]) for r in results if r)


def check(run, stock, pictures, say=print, start='place'):
    """The steps from `start` on. Returns what was learned: dict(rule, grey, edges)."""
    before = run('stock', None, pictures)
    say(f'stock: {total(before)} candidates')
    if not total(before):
        raise SystemExit('No candidates at all: wrong pictures or no detection')
    run.install(run.kept['stock'][0][-1].tobytes())
    todo = STEPS[STEPS.index(start):]
    if 'place' in todo:
        run('place', bytes(range(256)) * (TABLE // 256), pictures)
        say('place: nothing else writes there')
    if 'same' in todo:
        noise = differ(before, run('stock again', None, pictures))
        n = differ(before, run('same', stock.same(), pictures))
        say(f'same: {n} of {len(pictures)} pictures differ (between two stock runs: {noise})')
        if n > noise + len(pictures) // 10:
            raise SystemExit('Moving the tables changes the result although their contents are the same')
    if 'raise' in todo:
        higher(run, stock, pictures, say, before)
    if 'five' in todo:
        five = run('five', stock.five(), pictures)
        say(f'five: {total(five)} candidates, kinds {sorted({int(k) for r in five if r for k in r[1]})}')
        if not total(five):
            raise SystemExit('The five-group detector finds nothing in the face detector\'s place')
    return own(run, stock, say)


def differ(a, b):
    """How many pictures have other candidates; scores and kinds only, as positions depend on the angle."""
    return sum((x is None) != (y is None) or x is not None and not all(np.array_equal(p, q) for p, q in zip(x[:3], y[:3]))
               for x, y in zip(a, b))


def higher(run, stock, pictures, say, before):
    kinds, scores = (np.concatenate([r[k] for r in before if r]) for k in (1, 0))
    group = int(np.bincount(kinds).argmax())
    scores = scores[kinds == group]
    by = max(int(np.median(scores)) - stock.limit(group), 1)
    after = run('raise', stock.raised(group, by), pictures)
    left = np.concatenate([r[0][r[1] == group] for r in after if r] or [[]])
    say(f'raise: group {group}, threshold {stock.limit(group)} -> {stock.limit(group) + by}: lowest score {scores.min()} -> '
        f'{left.min() if len(left) else "none left"}, {len(scores)} -> {len(left)} candidates')
    if len(left) and left.min() < stock.limit(group) + by or len(left) == len(scores):
        raise SystemExit('The new threshold is not used')


def own(run, stock, say):
    rule = {}
    for k, (rows, part) in enumerate(logic()):
        seen, = run(f'logic {k}', stock.own(rows), flat([128]))
        if seen is None or not len(seen[0]):
            raise SystemExit('logic: no window came through with trees of ours')
        got = [signs(int(v), len(part)) for v in np.unique(seen[0])]
        if len(got) > 1 or got[0] is None:
            raise SystemExit(f'logic: the scores {np.unique(seen[0])[:6].tolist()} are not a sum of our weights')
        rule.update(zip(part, got[0]))
    wrong = [c for c in CASES if rule[c] != (value(c[:3], 1, *c[3:]) > 0)]
    say(f'logic: {len(CASES) - len(wrong)} of {len(CASES)} cases are as expected {wrong or ""}')
    if wrong:
        raise SystemExit('logic: a tree works in another way')

    def measure(m):
        got = run(f'grey {m}', stock.own(ladder(m, LIMITS)), flat(LEVELS))
        out = []
        for r in got:
            n = reached(np.unique(r[0]), len(LIMITS)) if r is not None and len(r[0]) else [-1]
            out.append(int(n[0]) if len(n) == 1 and n[0] == int(n[0]) else -1)
        return out
    maps = [measure(m) for m in range(16)]
    for m, passed in enumerate(maps):
        say(f'grey, map {m:2}: ' + ' '.join('  ?' if n < 0 else f'{(LIMITS[n - 1] if n else 0):3}' for n in passed))
    say(f'            for {" ".join(f"{v:3}" for v in LEVELS)}   (value to the last multiple of 5)')
    if measure(0) != maps[0]:
        raise SystemExit('grey: map 0 gives other values the second time')
    names, pictures = directed()
    edges = []
    for m in range(16):
        got = run(f'edges {m}', stock.own(ladder(m, LIMITS)), pictures)
        edges.append([5 * float(np.median(reached(r[0], len(LIMITS)))) if r is not None and len(r[0]) else -1 for r in got])
    say('edges, middle value over the windows: ' + ', '.join(names))
    for m, v in enumerate(edges):
        say(f'edges, map {m:2}: ' + ' '.join('  ?' if n < 0 else f'{n:3.0f}' for n in v))
    return dict(rule=rule, grey=np.array(maps), edges=np.array(edges))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='what', required=True)
    c = sub.add_parser('check')
    c.add_argument('set', type=Path)
    c.add_argument('out', type=Path)
    c.add_argument('--pictures', type=int, default=40)
    c.add_argument('--start', choices=STEPS, default='place', help='leave out the steps before this one')
    c.add_argument('--image', type=Path, default=IMAGE)
    a = p.parse_args()
    if a.out.exists():
        raise SystemExit(f'{a.out} exists')
    stock = Stock(Tables(a.image))
    pictures = np.load(a.set / 'pictures.npy', mmap_mode='r')[:a.pictures]
    cam = it.usb()
    run = Run(cam, stock)
    try:
        check(run, stock, pictures, start=a.start)
    finally:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.out, **run.kept)
        cam.put(it.USE, 0)
        cam.put(it.LIST_WANTED, 0)
        print(f'Results in {a.out}; the camera uses its own tables again')


if __name__ == '__main__':
    main()
