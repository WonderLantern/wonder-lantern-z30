# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""What the camera computes to put our detector and the stock one together, in whole numbers.

  python research/detect/face/fusion.py fit SET OUT.npz RUN      fits the weights, writes runs/RUN/fusion.bin and
                                                                 prints how it does (five parts, each scored by the others)
  python research/detect/face/fusion.py run SET OUT.npz RUN      pictures through the camera: is it the same, how fast
  python research/detect/face/fusion.py score SET OUT.npz RUN    the same from a file run wrote
  python research/detect/face/fusion.py mode off|watch|add       for the live view, until power-off; --threshold 1.0

fuse.py found out that this helps; here every step is integer arithmetic, so that research/detect/modules/face_fuse
gives the same bytes. The camera runs the patch of tools/build_dsp_log.py --card --inject --model runs/RUN.
Lengths are in 1/16 pixel of the 384 x 256 frame, scores in 1/256. OUT as for candidates.py.

fusion.bin ("FFU1"): magic, bytes, threshold, the two size ratios (x 4096), WEIGHTS + 1 weights (x 4096), then for the
256 values of an output byte: offset of the centre, half the size (16 bits each, for the finer head).
"""
import argparse
import json
import struct
from pathlib import Path

import numpy as np

import candidates as cd
import fuse
import inject_test as it
import screen_test as st

RUNS = Path(__file__).resolve().parent / 'runs'
MAGIC = 0x31554646
HEADS = (16, 24, 256), (8, 12, 512)                     # rows, columns, cell in 1/16 pixel
EXTRA = 10                                              # false alarms in 1000 pictures we allow beyond stock's own
TOP, KEEP, MERGED, ROWS = 100, 30, 64, 128              # of our cells, our boxes, hardware places, places together
FLOOR, NONE, NO_LEVEL = -996, -1536, -256               # our lowest score (2 %), ours and the level where there is none
WEIGHTS = 6                                             # stock, points, ours, level, log2 of the size, level there at all
CX, CY, SIZE, STOCK, POINTS, OURS, LEVEL = range(7)
# modules/face_fuse/face_fuse.h
WORDS, FUSED, RECORDED = 40, 2720, 64
(MODE, EVERY, THRESHOLD, STATE, RAN, PREP, PREP_MAX, TOOK, TOOK_MAX, DECODE, HOOK, HOOK_MAX, ADDED, LATE, AGE_MAX,
 CANDIDATES, HELD, FILLED, EYES, STEADY) = range(WORDS, WORDS + 20)
MODES = 'off', 'watch', 'add'


def tables():
    v = np.arange(256)
    return np.round((-2 + 4 * v / 255) * 256).astype(int), np.round(np.exp(-1.5 + 4 * v / 255) * 128).astype(int)


OFFSET, HALF = tables()


def heads(images, run):
    """The network's output bytes for (n, 256, 384) frames, [(n, rows, columns, 8)] * 2, as the kernel computes them.
    run: a folder's name, or the quantized model."""
    import torch
    import torch.nn.functional as F
    from net import qnn
    from train import load
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model, out = load(RUNS / run / 'qat.pt', device) if isinstance(run, str) else run.to(device), [[], []]
    assert model.inputs == 16
    ints = {k: layer.integers() for k, layer in model.layers.items()}
    ints = {k: (torch.tensor(v['w'], dtype=torch.float64, device=device), *(torch.tensor(v[m], device=device).view(1, -1, 1, 1)
                for m in 'MB')) for k, v in ints.items()}
    for part in np.split(images, range(32, len(images), 32)):
        t = {'input': F.pixel_unshuffle(torch.from_numpy(np.ascontiguousarray(part)).to(device).double()[:, None], 4)}
        for name, kind, ins in model.steps:
            a = t[ins[0]]
            if kind in (qnn.ADD, qnn.UPADD):
                b = t[ins[1]]
                t[name] = (a + (b if kind == qnn.ADD else F.interpolate(b, scale_factor=2, mode='nearest'))).clamp(max=255)
                continue
            c, (w, m, b) = model.layers[name].conv, ints[name]
            k = c.kernel_size[0]
            w = w.reshape(len(w), k, k, -1).permute(0, 3, 1, 2)
            acc = F.conv2d(a, w, None, c.stride, c.padding, c.dilation, c.groups).round().long()
            t[name] = ((acc * m + b) >> qnn.SHIFT).clamp(0, 255).double()
        for o, name in zip(out, ('head3', 'head4')):
            o.append(t[name].permute(0, 2, 3, 1).to(torch.uint8).cpu().numpy())
    return [np.concatenate(o) for o in out]


def overlap(a, b):
    """Shared and joint area of two boxes (cx, cy, half width, half height)."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0] - a[2], b[0] - b[2])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1] - a[3], b[1] - b[3])
    both = w * h if w > 0 and h > 0 else 0
    return both, 4 * a[2] * a[3] + 4 * b[2] * b[3] - both


def decode(outs):
    """Our boxes of one frame, best first: (cx, cy, half width, half height, score). Equal scores: the first cell."""
    cells = []
    for (rows, columns, cell), o in zip(HEADS, outs):
        for y, x in np.ndindex(rows, columns):
            cells.append((o[y, x], x * cell + cell // 2, y * cell + cell // 2, cell // 256))
    order = sorted(range(len(cells)), key=lambda i: -int(cells[i][0][0]))[:TOP]
    kept = []
    for i in order:
        o, x, y, scale = cells[i]
        o = [int(v) for v in o]
        score = (o[0] * 4096 + 127) // 255 - 2048
        if score <= FLOOR or len(kept) == KEEP:
            break
        box = (x + int(OFFSET[o[1]]) * scale, y + int(OFFSET[o[2]]) * scale, int(HALF[o[3]]) * scale, int(HALF[o[4]]) * scale, score)
        if all(20 * a < 9 * b for a, b in (overlap(box, k) for k in kept)):
            kept.append(box)
    return kept


def hardware(raw, tables):
    """Places of the hardware's candidates, best first: (cx, cy, size, level x 256). raw: a result of inject_test.py."""
    ok, n = struct.unpack_from('<2I', raw, cd.LISTED)
    if ok != 1 or n > cd.MOST:
        return []
    shape, = struct.unpack_from('<I', raw, 16)
    w, h = shape & 0xFFFF, shape >> 16
    rows = []
    for a, b in struct.iter_unpack('<2I', raw[cd.LISTED + cd.HEAD:][:8 * n]):
        score, kind, step, x, y = a & 0x3FFFFF, a >> 24 & 31, b & 63, b >> 12 & 1023, b >> 22
        if not 8 <= kind < cd.KINDS or step >= cd.SIZES:
            return []
        size = int(tables.size[step])
        if x + size > w + 2 or y + size > h + 2:
            return []
        grow = max(min(x, y, w - x - size, h - y - size, 2 * int(tables.margin[step])), 0) if tables.adapts[kind] else 0
        limit = [int(v) for v in tables.levels[kind]]
        level = sum(score > v for v in limit)
        low, high = limit[level - 1] if level else 0, limit[level] if level < 10 else 2 * limit[9]
        part = min((score - low) * 256 // max(high - low, 1), 255) if score > low else 0
        rows.append(((32 + x) * 16 + size * 8, ((it.H - h) // 2 + y) * 16 + size * 8, (size + 2 * grow) * 16, level * 256 + part))
    kept = []
    for r in sorted(rows, key=lambda r: -r[3]):
        if len(kept) == MERGED:
            break
        box = r[0], r[1], r[2] // 2, r[2] // 2
        if all(5 * a <= 2 * b for a, b in (overlap(box, (k[0], k[1], k[2] // 2, k[2] // 2)) for k in kept)):
            kept.append(r)
    return kept


def places(stock, found, ours, window, ratios):
    """[[cx, cy, size, on the stock list, its points, our score, level]] of one frame."""
    out = []

    def put(cx, cy, size, **what):
        for r in out:
            d = (r[CX] - cx) ** 2 + (r[CY] - cy) ** 2
            if 4 * d < max(r[SIZE], size) ** 2 and r[SIZE] < 2 * size and size < 2 * r[SIZE]:
                break
        else:
            if len(out) == ROWS:
                return
            r = [cx, cy, size, 0, 0, NONE, NO_LEVEL]
            out.append(r)
        if 'points' in what:
            r[POINTS] = max(r[POINTS], what['points']) if r[STOCK] else what['points']
            r[STOCK] = 1
        r[OURS] = max(r[OURS], what.get('ours', NONE))
        r[LEVEL] = max(r[LEVEL], what.get('level', NO_LEVEL))
    for cx, cy, size, points in stock:
        put(int(cx) * 16, int(cy) * 16, int(size) * 16 * ratios[0] >> 12, points=(int(points) - 700) * 256 // 100)
    for cx, cy, size, level in found:
        put(cx, cy, size * ratios[0] >> 12, level=level)
    for cx, cy, hw, hh, score in ours:
        if window[0] * 16 <= cx <= window[2] * 16 and window[1] * 16 <= cy <= window[3] * 16:
            put(cx, cy, int(np.sqrt(4 * hw * hh)) * ratios[1] >> 12, ours=score)
    return out


def log2(size):
    """x 256, straight between the powers of two."""
    size = max(size, 1)
    n = size.bit_length() - 1
    return n * 256 + (size * 256 >> n) - 256


def features(r):
    return r[STOCK] * 256, r[POINTS], r[OURS], r[LEVEL], log2(r[SIZE]), 256 * (r[LEVEL] >= 0)


def score(r, weights):
    """Log-odds x 256 that a place is a face."""
    return sum(int(w) * f for w, f in zip(weights, (*features(r), 256))) >> 12


def choose(rows, scores, threshold, add_only):
    """(cx, cy, size, score) of the faces the camera would report."""
    return [(r[CX] / 16, r[CY] / 16, r[SIZE] / 16, s / 256 + (1000 if add_only and r[STOCK] else 0))
            for r, s in zip(rows, scores) if s > threshold or add_only and r[STOCK]]


def gather(folder, out, run):
    """(places of every usable picture, truths, stock's found faces, ratios, areas)."""
    raw, tables_ = np.load(out)['raw'], cd.Tables()
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    pictures, truth = np.load(folder / 'pictures.npy', mmap_mode='r'), json.loads((folder / 'truth.json').read_text())
    images, truths, areas, stock, kept = it.prepare(pictures, truth, results)
    ours = [decode(o) for o in zip(*heads(np.stack(images), run))]
    found = [hardware(raw[n, -1].tobytes(), tables_) for n in kept]
    sizes = [[(b[0] / 16, b[1] / 16, np.sqrt(4 * b[2] * b[3]) / 16) for b in f if b[4] > 0] for f in ours]
    ratios = [round(4096 / st.usual_ratio(d, truths)) for d in (stock, sizes)]
    rows = [places(*a, ratios) for a in zip(stock, found, ours, areas)]
    return rows, truths, stock, ratios


def fit(rows, truths, use=None):
    """Integer weights from the pictures USE (all without)."""
    x, y = [], []
    for n in range(len(rows)) if use is None else use:
        ranked = sorted(rows[n], key=lambda r: -(1e3 * r[STOCK] + (r[OURS] + r[LEVEL]) / 256))
        first = [1e6 - i for i in range(len(ranked))]
        kinds = [k for _, k in st.judge([(r[CX] / 16, r[CY] / 16, r[SIZE] / 16, f) for r, f in zip(ranked, first)], truths[n], 1.0)[0]]
        x += [[f / 256 for f in features(r)] for r, k in zip(ranked, kinds) if k >= 0]
        y += [k for k in kinds if k >= 0]
    f = fuse.fit(np.array(x), np.array(y, float))
    zero = f(np.zeros((1, WEIGHTS)))[0]
    return np.round(np.array([*(f(np.eye(WEIGHTS)) - zero), zero]) * 4096).astype(int)


def pack(weights, ratios, threshold):
    body = struct.pack(f'<i2I{WEIGHTS + 1}i', threshold, *ratios, *weights) + np.stack([OFFSET, HALF], 1).astype('<i2').tobytes()
    return struct.pack('<2I', MAGIC, 8 + len(body)) + body


def unpack(blob):
    magic, length, threshold, *rest = struct.unpack_from(f'<2Ii2I{WEIGHTS + 1}i', blob)
    if magic != MAGIC or length != len(blob):
        raise SystemExit('Not a fusion file')
    return dict(threshold=threshold, ratios=rest[:2], weights=rest[2:])


def report(name, chosen, truths, base):
    f, got, of, parts = st.numbers(st.tally(chosen, truths)[0], -np.inf)
    rng, gain, rows = np.random.default_rng(0), [], st.tally(chosen, truths)[0]
    for _ in range(300):
        k = rng.integers(0, len(rows), len(rows))
        gain.append((st.numbers([rows[i] for i in k], -np.inf)[1] - st.numbers([base[i] for i in k], -np.inf)[1]) / max(of, 1))
    print(f'{name:34} {f:3} false  {got / of:.1%}  ' + '/'.join(f'{a / max(b, 1):.0%}' for a, b in parts)
          + '   against stock {:+.1%} to {:+.1%}'.format(*np.percentile(gain, (2.5, 97.5))))


def record(result):
    """What fuse_record() left at the end of one raw result."""
    w = np.frombuffer(result[-FUSED:], '<i4')
    if w[0] not in (1, 2):
        return None
    names = 'state id hash boxes places hardware had hook prep run decode age'.split()
    r = dict(zip(names, w[:12].tolist()), added=int(w[12]), eyes=int(w[13]), eye_points=[(int(v) & 0xFFFF, int(v) >> 16 & 0xFFFF) for v in w[14:16]])
    r['hash'] &= 0xFFFFFFFF
    r['box'] = [tuple(v) for v in w[16:16 + 5 * r['boxes']].reshape(-1, 5).tolist()]
    n = min(r['places'], RECORDED)
    r['place'] = [v for v in w[16 + 5 * KEEP:][:8 * n].reshape(-1, 8).tolist()]
    return r


def output_hash(outs):
    h = 2166136261
    for o in outs:
        for v in o.tobytes():
            h = (h ^ v) * 16777619 & 0xFFFFFFFF
    return h


def compare(folder, raw, run):
    """The camera's own numbers against this file's, picture by picture, and how good they are."""
    fused, tables_ = unpack((RUNS / run / 'fusion.bin').read_bytes()), cd.Tables()
    pictures, truth = np.load(folder / 'pictures.npy', mmap_mode='r'), json.loads((folder / 'truth.json').read_text())
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    images, truths, areas, stock, kept = it.prepare(pictures, truth, results)
    records = {n: record(raw[n, -1].tobytes()) for n in kept}
    stock = [s[:records[n]['had']] if records[n] else s for n, s in zip(kept, stock)]        # with --add ours follow
    outs = list(zip(*heads(np.stack(images), run)))
    same = dict(network=0, boxes=0, places=0, scores=0)
    looked, short, chosen, times = 0, 0, [], []
    asked = dict(stock=[0, 0], ours=[0, 0])                      # pictures with a face of that side, with eyes on one
    for n, out, area in zip(kept, outs, areas):
        r = records[n]
        if r is None or r['state'] != 1:
            short += 1
            chosen.append([])
            continue
        for side, faces, eyes in (('stock', r['had'], 0 < r['eyes'] <= r['had']), ('ours', r['added'] * (r['had'] == 0), r['eyes'] > r['had'])):
            asked[side][0] += faces > 0
            asked[side][1] += bool(faces and eyes)
        times.append([r[k] for k in ('hook', 'prep', 'run', 'decode', 'age')])
        chosen.append(choose([p[:7] for p in r['place']], [p[7] for p in r['place']], fused['threshold'], True))
        same['network'] += r['hash'] == output_hash(out)
        ours = decode(out)
        same['boxes'] += r['box'] == ours
        if r['had'] <= 8 and r['places'] <= RECORDED:             # more faces than a result holds
            looked += 1
            rows = places(results[n][-1]['items'][:r['had']], hardware(raw[n, -1].tobytes(), tables_), ours, area, fused['ratios'])
            same['places'] += [p[:7] for p in r['place']] == rows
            same['scores'] += [p[7] for p in r['place']] == [score(p, fused['weights']) for p in rows]
    print(f'{len(raw)} pictures, {len(kept)} sound, {short} without our boxes. The same as on the computer: network {same["network"]} '
          f'and boxes {same["boxes"]} of {len(kept) - short}, places {same["places"]} and scores {same["scores"]} of {looked}')
    for name, v in zip(('hook, us', 'frame laid out, us', 'network, us', 'boxes, us', 'age, detections'), np.array(times).T):
        print(f'  {name:20} middle {np.median(v):6.0f}   95 % {np.percentile(v, 95):6.0f}   most {v.max():6.0f}')
    print(f'  eyes found: {asked["stock"][1]} of {asked["stock"][0]} pictures with stock faces, {asked["ours"][1]} of {asked["ours"][0]} with only ours')
    base = st.tally(stock, truths)[0]
    report('stock', stock, truths, base)
    report(f'camera: stock kept, above {fused["threshold"] / 256:.2f}', chosen, truths, base)
    return same, looked, short


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='what', required=True)
    f = sub.add_parser('fit')
    f.add_argument('set', type=Path)
    f.add_argument('out', type=Path)
    f.add_argument('run')
    for name in 'run', 'score':
        c = sub.add_parser(name)
        c.add_argument('set', type=Path)
        c.add_argument('out', type=Path)
        c.add_argument('run')
        c.add_argument('--limit', type=int)
        c.add_argument('--hold', type=int, default=4)
        c.add_argument('--add', action='store_true', help='also add our faces to the list, to see whether they get eyes')
    m = sub.add_parser('mode')
    m.add_argument('mode', choices=MODES)
    m.add_argument('--threshold', type=float)
    m.add_argument('--hold', type=float, help='how much lower the threshold is for a face reported a moment ago')
    m.add_argument('--every', type=int, help='detections from one run of our network to the next')
    a = p.parse_args()
    if a.what in ('run', 'mode'):
        cam = it.usb()
        w = cam.words(WORDS + 20)
        if w[STATE] != 1:
            raise SystemExit(f'Our detector does not work on the camera (state {w[STATE]:#x})')
    if a.what == 'mode':
        if a.threshold is not None:
            cam.put(THRESHOLD, round(a.threshold * 256) & 0xFFFFFFFF)
        if a.hold is not None:
            cam.put(HELD, round(a.hold * 256))
        if a.every:
            cam.put(EVERY, a.every)
        cam.put(MODE, MODES.index(a.mode))
        w = cam.words(WORDS + 20)
        print(f'{MODES[w[MODE]]}, threshold {np.int32(np.uint32(w[THRESHOLD])) / 256:.2f}, every {w[EVERY]} detections. So far: {w[it.SEEN]} detections since power-on, {w[RAN]} runs, '
              f'network {w[TOOK]} us (most {w[TOOK_MAX]}), hook {w[HOOK]} us (most {w[HOOK_MAX]}), {w[ADDED]} faces added; '
              f'in {w[FILLED]} detections stock had none, in {w[EYES]} one of ours has eyes, {w[STEADY]} kept steady')
        return None
    if a.what == 'run':
        if a.out.exists():
            p.error(f'{a.out} exists')
        cam.put(MODE, 2 if a.add else 1)
        try:
            raw, words = it.run(cam, np.load(a.set / 'pictures.npy', mmap_mode='r')[:a.limit], a.hold)
        finally:
            cam.put(MODE, w[MODE])
        a.out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.out, raw=raw, words=words)
        return compare(a.set, raw, a.run)
    if a.what == 'score':
        return compare(a.set, np.load(a.out)['raw'], a.run)
    rows, truths, stock, ratios = gather(a.set, a.out, a.run)
    base = st.tally(stock, truths)[0]
    false = st.numbers(base, -np.inf)[0]
    report('stock', stock, truths, base)
    fold, scores = np.random.default_rng(0).permutation(len(rows)) % 5, [None] * len(rows)
    for k in range(5):
        w = fit(rows, truths, np.flatnonzero(fold != k))
        for n in np.flatnonzero(fold == k):
            scores[n] = [score(r, w) for r in rows[n]]

    def count(threshold, add_only):
        return st.numbers(st.tally([choose(r, s, threshold, add_only) for r, s in zip(rows, scores)], truths)[0], -np.inf)[0]
    levels = np.arange(-512, 1024, 16)
    for extra in (0, 5, 10):
        for add_only in (False, True):
            t = next((int(v) for v in levels if count(v, add_only) <= false + extra), None)
            if t is not None:
                report(f'{"stock kept, ours added" if add_only else "all by score"}, above {t / 256:.2f}',
                       [choose(r, s, t, add_only) for r, s in zip(rows, scores)], truths, base)
            if extra == EXTRA and add_only:
                threshold = t
    weights = fit(rows, truths)
    path = RUNS / a.run / 'fusion.bin'
    path.write_bytes(pack(weights, ratios, threshold))
    print(f'{path}: weights {(weights / 4096).round(2).tolist()}, size ratios {[round(4096 / r, 3) for r in ratios]}, '
          f'threshold {threshold / 256:.2f}; most places in a picture {max(map(len, rows))}')


if __name__ == '__main__':
    main()
