# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Stock face detection against ours on the same pictures, put straight into the camera's detector.

  python research/detect/face/inject_test.py make SET             pictures from WIDER FACE's validation images
  python research/detect/face/inject_test.py run SET OUT.npz      camera on USB, in live view; --limit 20 to try
  python research/detect/face/inject_test.py score SET OUT.npz

The camera runs the patch of tools/build_dsp_log.py --card --inject: before the stock detector starts, its
384 x 256 grey frame is replaced by one of ours, for a few frames in a row; what it finds is read back. No
lens, no screen. This compares the detectors, not how they do with noise, blur or poor light.
The hardware's full list of candidates comes back too, for candidates.py. Counting is that of screen_test.py. The stock detector looks at 320 x 228 pixels or less of the frame:
faces that reach beyond that are ignored for both, and our networks get the rest of the frame blanked.
"""
import argparse
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(HERE.parent), str(ROOT / 'tools'), str(ROOT / 'src')]

import screen_test as st  # noqa: E402

W, H, PICTURE = 384, 256, 384 * 256
MAGIC = b'DSPINJ4\0'
SENT, HOLD, LIST_WANTED, LIMIT, USE, LIST, BLOCK, PLACE = range(8, 16)
DONE, SEEN, REPLACED, REFUSED, SLOWEST, NO_LIST, DAMAGED, SHAPE, LAST_STRIDE, LAST_ADDR, NO_RAW = range(16, 27)
LIST_USED, LIST_WHY, ANGLE, LEFT, SPACE, SPACE_BYTES, CHANGED, TILTED = range(27, 35)
CHUNK = 0x10000


# --- pictures ---------------------------------------------------------------------------------

def pick(rng, img, boxes, with_face):
    """(x, y, scale) of a frame with one face at a random size and place, or with none, or None."""
    h, w = img.shape
    whole = min(W / w, H / h)
    if with_face:
        side = np.sqrt(boxes[:, 2] * boxes[:, 3])
        good = np.flatnonzero((boxes[:, 4] == 0) & (side >= 14))
        if not len(good):
            return None
        k = rng.choice(good)
        scale = np.exp(rng.uniform(np.log(21), np.log(150))) / side[k]
        if not whole <= scale <= 1.5:
            return None
        want = (boxes[k, 0] + boxes[k, 2] / 2 - rng.uniform(0.2, 0.8) * W / scale,
                boxes[k, 1] + boxes[k, 3] / 2 - rng.uniform(0.2, 0.8) * H / scale)
        room = (w - W / scale, h - H / scale)
        return (*(float(np.clip(a, 0, r)) if r > 0 else r / 2 for a, r in zip(want, room)), scale)
    for _ in range(30):
        scale = whole * np.exp(rng.uniform(0, np.log(3)))
        x, y = (rng.uniform(0, r) if r > 0 else r / 2 for r in (w - W / scale, h - H / scale))
        if ((boxes[:, 0] > x + W / scale) | (boxes[:, 0] + boxes[:, 2] < x) |
                (boxes[:, 1] > y + H / scale) | (boxes[:, 1] + boxes[:, 3] < y)).all():
            return x, y, scale
    return None


def draw(val, faces, empty, seed, used=()):
    """(image number, view) for every picture; each source image is used once at most, those in `used` never."""
    rng = np.random.default_rng(seed)
    want = np.array([True] * faces + [False] * empty)
    rng.shuffle(want)
    unused, out = [i for i in rng.permutation(len(val.index)) if i not in used], []
    for with_face in want:
        for at in range(len(unused)):
            i = unused[at]
            start, h, w, _ = val.index[i]
            view = pick(rng, val.pixels[start:start + h * w].reshape(h, w), val.boxes[i], with_face)
            if view:
                break
        else:
            raise SystemExit('Not enough suitable images: ask for fewer')
        del unused[at]
        out.append((int(i), view))
    return out


def make(folder, faces, empty, seed, others=()):
    """others: seeds of sets made with the usual numbers, none of whose images may come again."""
    from data import Wider
    folder.mkdir(parents=True, exist_ok=False)
    val, used = Wider('val', False), set()
    for other in others:
        used |= {i for i, _ in draw(val, 750, 250, other)}
    pictures, truth = [], []
    for i, view in draw(val, faces, empty, seed, used):
        start, h, w, _ = val.index[i]
        frame, boxes = val.view(val.pixels[start:start + h * w].reshape(h, w), val.boxes[i], *view, W, H, st.GREY)
        pictures.append(frame)
        truth.append(boxes.tolist())
    np.save(folder / 'pictures.npy', np.stack(pictures))
    (folder / 'truth.json').write_text(json.dumps(truth))
    print(f'{folder}: {len(truth)} pictures, {empty} of them without a face, {len(used)} images left out')


# --- camera -----------------------------------------------------------------------------------

class Camera:
    """The patch's buffer: read(offset, bytes), write(offset, data)."""

    def __init__(self, read, write):
        self.read, self.write = read, write
        head = read(0, 32)
        if head[:8] != MAGIC:
            raise SystemExit(f'No picture buffer (got {head[:8]!r}): is the --inject WL.PATCH of this version loaded? See Z30/WL.LOG')
        self.slots, self.slot, self.first, self.results, self.result, self.frames = struct.unpack_from('<6I', head, 8)

    def words(self, count=35):
        return struct.unpack(f'<{count}I', self.read(0, 4 * count))

    def put(self, word, value):
        self.write(word * 4, struct.pack('<I', value))


def usb(match='Z 30'):
    from z30_extensions.features.research import ptp_xfer as px
    from z30_ptp_xfer import WpdClient
    client = WpdClient(match)

    def read(offset, length):
        out = b''
        while len(out) < length:
            code, part = client.read_data(px.OP_TRACE, (offset + len(out), min(CHUNK, length - len(out))))
            if code != px.OK or not part:
                raise SystemExit(f'Reading the camera failed: {code:#06x}')
            out += part
        return out

    def write(offset, data):
        for at in range(0, len(data), CHUNK):
            code = client.write_data(px.OP_STORE, (offset + at,), bytes(data[at:at + CHUNK]))
            if code != px.OK:
                raise SystemExit(f'Writing to the camera failed: {code:#06x}')
    return Camera(read, write)


def run(cam, pictures, hold, patience=10.0, sleep=time.sleep):
    """(raw results (n, hold, bytes), last header words). Pictures go into free slots while the camera works;
    a picture's results are fetched before its slot is used again."""
    w = cam.words()
    if w[SENT] != w[DONE]:                            # an earlier run was cut off: let nothing of it follow
        raise SystemExit('The camera still has pictures of an earlier run: wait, or switch it off and on')
    if not 1 <= hold <= cam.frames:
        raise SystemExit(f'1 to {cam.frames} frames a picture')
    cam.put(HOLD, hold)
    base, sent, got, out = w[DONE], 0, 0, []
    moved = time.monotonic()
    while got < len(pictures):
        busy = False
        done = (cam.words()[DONE] - base) & 0xFFFFFFFF
        while got < done:
            at = cam.first + (base + got) % cam.slots * cam.slot + cam.results
            out.append(cam.read(at, hold * cam.result))
            got, busy = got + 1, True
        if sent < len(pictures) and sent - got < cam.slots:
            cam.write(cam.first + (base + sent) % cam.slots * cam.slot, pictures[sent].tobytes())
            sent, busy = sent + 1, True
            cam.put(SENT, base + sent & 0xFFFFFFFF)
        print(f'\r{sent} sent, {got} of {len(pictures)} done', end='', flush=True)
        if busy:
            moved = time.monotonic()
        elif time.monotonic() - moved > patience:
            w = cam.words()
            print(f'\nThe camera stopped: {w[SEEN]} detections seen, {w[REFUSED]} refused, last block '
                  f'{w[SHAPE] & 0xFFFF} x {w[SHAPE] >> 16}, stride {w[LAST_STRIDE]}, at {w[LAST_ADDR]:#x}. '
                  'Is it in live view with subject detection on "people"?')
            break
        else:
            sleep(0.05)
    print()
    raw = np.frombuffer(b''.join(out), np.uint8).reshape(-1, hold, cam.result)
    return raw, np.array(cam.words(), np.uint32)


def parse(result):
    """One result as a dict; items are (cx, cy, size, score)."""
    w = struct.unpack_from('<8I', result, 0)
    items = [struct.unpack_from('<9h', result, 32 + 20 * i) for i in range(min(w[7], 8))]
    return dict(state=w[0], t_us=w[1], copy_us=w[2], damaged=w[3], w=w[4] & 0xFFFF, h=w[4] >> 16, angle=w[5],
                flags=w[6] & 0xFFFF, mode=w[6] >> 16, count=w[7],
                items=[(v[0], v[1], v[2], float(v[6] & 0xFFFF)) for v in items])


# --- score ------------------------------------------------------------------------------------

def window(r):
    """x1, y1, x2, y2 of what the stock detector looked at."""
    y = (H - r['h']) // 2
    return 32, y, 32 + r['w'], y + r['h']


def prepare(pictures, truth, results):
    """Pictures with a sound result on their last frame -> (images, truths, areas, stock, their numbers)."""
    images, truths, areas, stock, kept = [], [], [], [], []
    for n, frames in enumerate(results):
        r = frames[-1]
        if r['state'] != 2 or r['damaged']:
            continue
        x1, y1, x2, y2 = area = window(r)
        img = np.full((H, W), st.GREY, np.uint8)
        img[y1:y2, x1:x2] = pictures[n][y1:y2, x1:x2]
        t = np.array(truth[n], float).reshape(-1, 5)
        t[(t[:, 0] < x1) | (t[:, 1] < y1) | (t[:, 2] > x2) | (t[:, 3] > y2), 4] = 1
        images.append(img)
        truths.append(t)
        areas.append(area)
        stock.append(r['items'])
        kept.append(n)
    return images, truths, areas, stock, kept


def score(folder, out, runs, sheet):
    data = np.load(out)
    results = [[parse(r.tobytes()) for r in frames] for frames in data['raw']]
    pictures = np.load(folder / 'pictures.npy', mmap_mode='r')
    truth = json.loads((folder / 'truth.json').read_text())
    flat = [r for frames in results for r in frames]
    lists = [r for r in flat if r['state'] == 2]
    print(f"{len(results)} pictures, {len(flat)} frames: {len(lists)} with a list, {sum(r['damaged'] > 0 for r in lists)} written "
          f"over by the camera, {sum(r['count'] > 8 for r in lists)} with more than 8 faces; copying took up to {max(r['copy_us'] for r in flat)} us")
    sizes = {}
    for r in lists:
        sizes[r['w'], r['h']] = sizes.get((r['w'], r['h']), 0) + 1
    print('windows', sizes)
    images, truths, areas, stock, kept = prepare(pictures, truth, results)
    if not images:
        raise SystemExit('No sound results')
    counts = np.array([[r['count'] for r in results[n]] for n in kept])
    print('faces listed on the 1st, 2nd, ... frame of a picture:', counts.sum(0).tolist(),
          f'- the last one counts; {np.mean((counts == counts[:, -1:]).all(1)):.0%} of the pictures gave the same number every time')
    return st.compare(np.stack(images), truths, areas, stock, runs, sheet)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='what', required=True)
    m = sub.add_parser('make')
    m.add_argument('set', type=Path)
    m.add_argument('--faces', type=int, default=750)
    m.add_argument('--empty', type=int, default=250)
    m.add_argument('--seed', type=int, default=1)
    m.add_argument('--without', type=int, nargs='*', default=(), help='seeds of earlier sets whose images must not come again')
    r = sub.add_parser('run')
    r.add_argument('set', type=Path)
    r.add_argument('out', type=Path)
    r.add_argument('--limit', type=int)
    r.add_argument('--hold', type=int, default=4, help='frames for each picture')
    c = sub.add_parser('score')
    c.add_argument('set', type=Path)
    c.add_argument('out', type=Path)
    c.add_argument('--runs', nargs='+', default=['d192', 'd192x'])
    c.add_argument('--sheet', type=Path)
    a = p.parse_args()
    if a.what == 'make':
        return make(a.set, a.faces, a.empty, a.seed, a.without)
    if a.what == 'score':
        return score(a.set, a.out, a.runs, a.sheet)
    if a.out.exists():
        p.error(f'{a.out} exists')
    raw, words = run(usb(), np.load(a.set / 'pictures.npy', mmap_mode='r')[:a.limit], a.hold)
    np.savez_compressed(a.out, raw=raw, words=words)
    print(f'{a.out}: {len(raw)} pictures; {words[REPLACED]} frames replaced, {words[REFUSED]} refused, {words[NO_LIST]} without '
          f'a list, {words[DAMAGED]} written over, {words[NO_RAW]} without candidates, copying up to {words[SLOWEST]} us')


if __name__ == '__main__':
    main()
