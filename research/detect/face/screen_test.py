# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Stock face detection against ours, on what the camera sees of pictures on a computer screen.

  python research/detect/face/screen_test.py make SET            slides from WIDER FACE's validation images
  python research/detect/face/screen_test.py show SET            full screen; Space starts, Esc stops
  python tools/read_dsp_log.py --follow FRAMES                   at the same time, camera on USB
  python research/detect/face/screen_test.py score SET FRAMES    (or a file of read_dsp_log.py --out)

The camera runs the frame log (tools/build_dsp_log.py --card --ring): it saves the grey frame that the
stock detector reads together with what the detector found in it. Our networks then get the very
same pixels. Four white squares give the place of the screen in the frame, a row of black and white
cells the number of the slide, so the marked faces can be carried over into the camera's frame.

Faces of 20 frame pixels and up count; smaller, invalid or cut ones are ignored for both. A detection is
right when its centre lies in the face and its size, after taking out the detector's usual ratio to the
marked size, is within a factor of two (the stock boxes are squares, the marks are not). Our threshold is
set so that it gives as many false alarms as the stock detector.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import parse_dsplog  # noqa: E402

SW, SH = 1920, 1080
PHOTO = (60, 40, 1860, 980)                # the picture's area on the slide
SQUARES = [(200, 200), (1720, 200), (1720, 880), (200, 880)]       # centres, calibration slide
SQUARE = 90                                # half their side
CELLS, CELL_W, CELL_Y, CELL_H = 16, 110, 1000, 60                  # white, 10 bits, 4 check bits, black
CELL_X = (SW - CELLS * CELL_W) // 2
GREY = 110
SCALE = 6.4                                # slide pixels per frame pixel, about, when the screen fills the view
SMALLEST, BUCKETS = 20, ((20, 40), (40, 80), (80, 999))
SECONDS = 3.0


# --- slides -----------------------------------------------------------------------------------

def code(number):
    bits = [number >> i & 1 for i in range(10)]
    check = (number ^ number >> 4 ^ number >> 8 ^ 0b0101) & 15
    return [1] + bits + [check >> i & 1 for i in range(4)] + [0]


def slide(photo, at, number):
    page = Image.new('RGB', (SW, SH), (GREY,) * 3)
    page.paste(photo, at)
    draw = ImageDraw.Draw(page)
    for i, bit in enumerate(code(number)):
        x = CELL_X + i * CELL_W
        draw.rectangle([x, CELL_Y, x + CELL_W - 1, CELL_Y + CELL_H - 1], fill=(255,) * 3 if bit else (0,) * 3)
    return page


def calibration():
    page = Image.new('RGB', (SW, SH), (25,) * 3)
    draw = ImageDraw.Draw(page)
    for x, y in SQUARES:
        draw.rectangle([x - SQUARE, y - SQUARE, x + SQUARE - 1, y + SQUARE - 1], fill=(255,) * 3)
    return page


def cut(img, boxes, x, y, scale):
    """The part of IMG from (x, y) on, SCALE slide pixels per pixel, in the photo area:
    (photo, its place, boxes in slide pixels with the invalid flag)."""
    pw, ph = PHOTO[2] - PHOTO[0], PHOTO[3] - PHOTO[1]
    x1, y1 = min(x + pw / scale, img.width), min(y + ph / scale, img.height)
    photo = img.resize((round((x1 - x) * scale), round((y1 - y) * scale)), Image.Resampling.BICUBIC, (x, y, x1, y1))
    at = (PHOTO[0] + (pw - photo.width) // 2, PHOTO[1] + (ph - photo.height) // 2)
    out = []
    for bx, by, bw, bh, bad in boxes:
        a = np.array([bx - x, by - y, bx + bw - x, by + bh - y]) * scale
        b = np.clip(a, 0, [photo.width, photo.height] * 2)
        if (b[2:] - b[:2]).min() <= 0:
            continue
        shown = np.prod(b[2:] - b[:2]) / np.prod(a[2:] - a[:2])
        out.append([*(b + [*at, *at]).tolist(), int(bad or shown < 0.8)])
    return photo, at, out


def pick(rng, img, boxes, with_face):
    """(x, y, scale) of a cut with one face at a random size, or with none; None when this image has no such cut."""
    pw, ph = PHOTO[2] - PHOTO[0], PHOTO[3] - PHOTO[1]
    whole = min(pw / img.width, ph / img.height)

    def corner(want, scale, length, view):
        room = length - view / scale
        return float(np.clip(want, 0, room)) if room > 0 else 0.0
    if with_face:
        side = np.sqrt(boxes[:, 2] * boxes[:, 3])
        good = np.flatnonzero((boxes[:, 4] == 0) & (side >= 24))
        if not len(good):
            return None
        k = rng.choice(good)
        scale = np.exp(rng.uniform(np.log(21), np.log(120))) * SCALE / side[k]
        if not whole <= scale <= 3.5:                 # not blown up beyond recognition
            return None
        cx, cy = boxes[k, 0] + boxes[k, 2] / 2, boxes[k, 1] + boxes[k, 3] / 2
        return (corner(cx - rng.uniform(0.15, 0.85) * pw / scale, scale, img.width, pw),
                corner(cy - rng.uniform(0.15, 0.85) * ph / scale, scale, img.height, ph), scale)
    for _ in range(30):
        scale = whole * np.exp(rng.uniform(0, np.log(3)))
        x = rng.uniform(0, max(img.width - pw / scale, 1e-6))
        y = rng.uniform(0, max(img.height - ph / scale, 1e-6))
        far = (boxes[:, 0] > x + pw / scale) | (boxes[:, 0] + boxes[:, 2] < x) | \
              (boxes[:, 1] > y + ph / scale) | (boxes[:, 1] + boxes[:, 3] < y)
        if far.all():
            return x, y, scale
    return None


def make(folder, faces, empty, seed):
    from data import annotations
    folder.mkdir(parents=True, exist_ok=False)
    rng = np.random.default_rng(seed)
    items = annotations('val')
    order = iter(rng.permutation(len(items)))
    want = [True] * faces + [False] * empty
    rng.shuffle(want)
    truth = []
    for with_face in want:
        while True:
            path, boxes = items[next(order)]
            img = Image.open(path).convert('RGB')
            view = pick(rng, img, boxes, with_face)
            if view:
                break
        photo, at, marks = cut(img, boxes, *view)
        slide(photo, at, len(truth)).save(folder / f'{len(truth):04d}.jpg', quality=93)
        truth.append(dict(image=path.name, boxes=marks))
    calibration().save(folder / 'calibration.png')
    (folder / 'truth.json').write_text(json.dumps(truth))
    print(f'{folder}: {len(truth)} slides ({faces} with a chosen face, {empty} without), about '
          f'{(len(truth) + 9) * SECONDS / 60:.0f} minutes')


def plan(count):
    """The order of the show: the calibration slide at the start, in the middle and at the end."""
    names = [f'{i:04d}.jpg' for i in range(count)]
    cal = ['calibration.png'] * 3
    return cal + names[:count // 2] + cal + names[count // 2:] + cal


def show(folder, seconds, start):
    import ctypes
    import tkinter
    from PIL import ImageTk
    if sys.platform == 'win32':
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)          # no screen saver until this ends
    count = len(json.loads((folder / 'truth.json').read_text()))
    names = plan(count)[:3] + plan(count)[3 + start:] if start else plan(count)
    root = tkinter.Tk()
    root.attributes('-fullscreen', True)
    root.configure(bg='black', cursor='none')
    label = tkinter.Label(root, bg='black', borderwidth=0)
    label.pack(expand=True, fill='both')
    root.update()
    w, h = root.winfo_screenwidth(), root.winfo_screenheight()
    k = min(w / SW, h / SH)

    def put(img):
        label.image = ImageTk.PhotoImage(img.resize((round(SW * k), round(SH * k)), Image.Resampling.LANCZOS))
        label.configure(image=label.image)

    aim = calibration()
    try:
        font = ImageFont.truetype('msyh.ttc', 44)
    except OSError:
        font = ImageFont.load_default(44)
    ImageDraw.Draw(aim).multiline_text((SW // 2, SH // 2), '相机正对屏幕，四个白方块都要在画面里，\n'
                                       '屏幕四周各留约十分之一的边。\n对好焦后按空格开始，Esc 退出。',
                                       font=font, fill=(150,) * 3, anchor='mm', align='center', spacing=20)
    put(aim)
    running = []

    def step(i):
        if i >= len(names):
            return root.destroy()
        put(Image.open(folder / names[i]))
        root.after(int(seconds * 1000), step, i + 1)

    def begin(_):
        if not running:
            running.append(True)
            step(0)
    root.bind('<space>', begin)
    root.bind('<Escape>', lambda _: root.destroy())
    root.focus_force()
    root.mainloop()


# --- from the camera's frames back to the slides --------------------------------------------------

def homography(src, dst):
    rows, right = [], []
    for (x, y), (u, v) in zip(src, dst):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        right += [u, v]
    return np.append(np.linalg.solve(np.array(rows, float), np.array(right, float)), 1).reshape(3, 3)


def carry(m, points):
    p = np.c_[np.asarray(points, float).reshape(-1, 2), np.ones(np.size(points) // 2)] @ m.T
    return p[:, :2] / p[:, 2:]


def blobs(mask):
    """[(pixels, centre x, centre y, width, height)] of the connected parts, largest first."""
    left, out = mask.copy(), []
    for y, x in zip(*np.nonzero(mask)):
        if not left[y, x]:
            continue
        left[y, x], todo, found = False, [(y, x)], []
        while todo:
            a, b = todo.pop()
            found.append((a, b))
            for c, d in ((a + 1, b), (a - 1, b), (a, b + 1), (a, b - 1)):
                if 0 <= c < mask.shape[0] and 0 <= d < mask.shape[1] and left[c, d]:
                    left[c, d] = False
                    todo.append((c, d))
        ys, xs = np.array(found).T
        out.append((len(xs), xs.mean(), ys.mean(), np.ptp(xs) + 1, np.ptp(ys) + 1))
    return sorted(out, reverse=True)


def find_screen(frame):
    """Slide -> frame homography from a frame of the calibration slide, else None."""
    lo, hi = np.percentile(frame, 30), frame.max()
    if hi - lo < 60:
        return None
    parts = [b for b in blobs(frame > (lo + hi) / 2) if b[0] >= 60 and 0.6 < b[3] / b[4] < 1.7 and b[0] > 0.7 * b[3] * b[4]]
    if len(parts) < 4 or parts[3][0] < 0.5 * parts[0][0] or (len(parts) > 4 and parts[4][0] > 0.5 * parts[3][0]):
        return None
    c = np.array([p[1:3] for p in parts[:4]]) + 0.5
    c = c[np.argsort(c[:, 1])]
    top, low = c[:2][np.argsort(c[:2, 0])], c[2:][np.argsort(-c[2:, 0])]
    m = homography(SQUARES, np.r_[top, low])
    side = np.ptp(carry(m, [(0, 0), (SW, 0), (SW, SH), (0, SH)]), 0)
    return m if 1.4 < side[0] / side[1] < 2.2 else None


def number_of(frame, m, offset, shape):
    """The slide number in the row of cells, or None. Frame pixels are frame[y, x], valid inside the window."""
    x = CELL_X + (np.arange(CELLS) + 0.5) * CELL_W
    spots = np.array([(a + dx, CELL_Y + CELL_H / 2 + dy) for a in x for dx in (-22, 0, 22) for dy in (-8, 8)])
    p = np.floor(carry(m, spots)).astype(int)
    if (p < offset).any() or (p >= np.add(offset, shape)).any():
        return None
    v = frame[p[:, 1], p[:, 0]].reshape(CELLS, -1).mean(1)
    white, black = v[0], v[-1]
    if white - black < 50:
        return None
    level = (v - black) / (white - black)
    if ((level > 0.35) & (level < 0.65)).any():       # between two slides
        return None
    bits = (level > 0.5).astype(int).tolist()
    number = sum(b << i for i, b in enumerate(bits[1:11]))
    return number if bits == code(number) else None


def whole(fr):
    """The logged window in its place in the 384 x 256 frame, and that place (x, y), (w, h)."""
    out, x, y = np.full((256, 384), GREY, np.uint8), 32, (256 - fr['h']) // 2
    out[y:y + fr['h'], x:x + fr['w']] = np.frombuffer(fr['pixels'], np.uint8).reshape(fr['h'], fr['w'])
    return out, (x, y), (fr['w'], fr['h'])


def read_frames(source):
    if source.is_dir():
        found = [parse_dsplog.frame_of(p.read_bytes(), 0, parse_dsplog.FRAME_HDR + 320 * 256,
                                      parse_dsplog.PUB_HDR + parse_dsplog.PUB_LIST) for p in sorted(source.glob('*.slot'))]
        return [f for f in found if f]
    return parse_dsplog.load(source)[2]


def match(frames, count):
    """{slide number: (frame, homography)}: the middle one of each slide's frames."""
    views = [(i, whole(f)) for i, f in enumerate(frames) if f['cmd'] == 0x9100]
    maps = [(i, find_screen(v[0])) for i, v in views]
    maps = [(i, m) for i, m in maps if m is not None]
    seen = {}
    for i, (img, at, shape) in views:
        for _, m in sorted(maps, key=lambda e: abs(e[0] - i)):               # the nearest calibration first
            n = number_of(img, m, at, shape)
            if n is not None and n < count:
                seen.setdefault(n, []).append((i, m))
                break
    return {n: v[len(v) // 2] for n, v in seen.items()}, len(views), len(maps)


# --- score ------------------------------------------------------------------------------------

def judge(dets, truth, ratio):
    """DETS (cx, cy, size, score) against TRUTH (x1, y1, x2, y2, flag) of one frame, best first:
    ([(score, 1 right / 0 false / -1 on an ignored face)], [score that found each real face or -inf])."""
    side = np.sqrt((truth[:, 2] - truth[:, 0]) * (truth[:, 3] - truth[:, 1]))
    real = (truth[:, 4] == 0) & (side >= SMALLEST)
    found, out = np.full(len(truth), -np.inf), []
    for cx, cy, size, score in sorted(dets, key=lambda d: -d[3]):
        inside = (truth[:, 0] <= cx) & (cx <= truth[:, 2]) & (truth[:, 1] <= cy) & (cy <= truth[:, 3])
        fits = inside & (size / ratio < 2 * side) & (size / ratio > side / 2)
        free = fits & real & np.isneginf(found)
        if free.any():
            k = int(np.argmin(np.where(free, np.hypot((truth[:, 0] + truth[:, 2]) / 2 - cx, (truth[:, 1] + truth[:, 3]) / 2 - cy), np.inf)))
            found[k] = score
            out.append((score, 1))
        else:
            out.append((score, -1 if (inside & ~real).any() else 0))
    return out, found[real], side[real]


def usual_ratio(dets, truths):
    r = [d[2] / np.sqrt((t[2] - t[0]) * (t[3] - t[1])) for ds, ts in zip(dets, truths) for d in ds for t in ts
         if t[4] == 0 and t[0] <= d[0] <= t[2] and t[1] <= d[1] <= t[3]]
    return float(np.median(r)) if len(r) >= 5 else 1.0


def tally(dets, truths):
    """Per frame [(false alarm scores, scores of the found faces, face sizes)]."""
    ratio, rows = usual_ratio(dets, truths), []
    for d, t in zip(dets, truths):
        out, found, sides = judge(d, t, ratio)
        rows.append((np.array([s for s, k in out if k == 0]), found, sides))
    return rows, ratio


def numbers(rows, level):
    false = sum(int((f > level).sum()) for f, _, _ in rows)
    found = np.concatenate([g for _, g, _ in rows]) > level
    sides = np.concatenate([s for _, _, s in rows])
    parts = [(int(found[(sides >= a) & (sides < b)].sum()), int(((sides >= a) & (sides < b)).sum())) for a, b in BUCKETS]
    return false, int(found.sum()), len(found), parts


def level_for(rows, false):
    """The lowest threshold with at most FALSE false alarms."""
    scores = np.sort(np.concatenate([f for f, _, _ in rows]))[::-1]
    return float(scores[false]) if len(scores) > false else -np.inf


def network_boxes(images, name):
    """Our network NAME on (n, 256, 384) frames: an (m, 5) array of corner boxes and scores for each."""
    import torch
    import net as fn
    from train import load
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model, out = load(HERE / 'runs' / name / 'qat.pt', device), []
    with torch.no_grad():
        for part in torch.from_numpy(images).split(64):
            out += fn.detect(model(fn.to_input(part.to(device).float(), model)), model.size)
    return out


def compare(images, truths, areas, stock, runs, sheet=None):
    """Print the table: STOCK detections (cx, cy, size, score) of each frame against RUNS on the same
    IMAGES. Only detections centred in the frame's AREA (x1, y1, x2, y2) count."""
    def within(found):
        return [[d for d in ds if a[0] <= d[0] <= a[2] and a[1] <= d[1] <= a[3]] for ds, a in zip(found, areas)]
    stock, boxes = within(stock), {}
    tables = {'stock': tally(stock, truths)}
    for name in runs:
        boxes[name] = network_boxes(images, name)
        tables[name] = tally(within([[((a + c) / 2, (b + d) / 2, np.sqrt(max((c - a) * (d - b), 1e-6)), s)
                                      for a, b, c, d, s in found.tolist()] for found in boxes[name]]), truths)
    base_rows = tables['stock'][0]
    false, base = numbers(base_rows, -np.inf)[:2]
    print(f"{'':8} {'false':>5} {'found':>13}  " + ''.join(f'{f"{a}-{b}" if b < 999 else f"{a}+":>16}' for a, b in BUCKETS))
    rng, levels = np.random.default_rng(0), {}
    for name, (rows, ratio) in tables.items():
        levels[name] = -np.inf if name == 'stock' else level_for(rows, false)
        f, got, of, parts = numbers(rows, levels[name])
        line = f'{name:8} {f:5d} {got:4d}/{of:<4d} {got / max(of, 1):4.0%}  ' + ''.join(f'{f"{a}/{b} {a / max(b, 1):.0%}":>16}' for a, b in parts)
        if name != 'stock':                           # resample the pictures; our threshold is set again each time
            gain = []
            for _ in range(1000):
                k = rng.integers(0, len(rows), len(rows))
                a, b = numbers([base_rows[i] for i in k], -np.inf), [rows[i] for i in k]
                gain.append((numbers(b, level_for(b, a[0]))[1] - a[1]) / max(a[2], 1))
            line += '   against stock {:+.1%} ({:+.1%} to {:+.1%}), score > {:.2f}'.format(
                (got - base) / max(of, 1), *np.percentile(gain, (2.5, 97.5)), levels[name])
        print(line + f'   size x{ratio:.2f}')
    if sheet:
        draw_sheet(sheet, images, truths, stock, boxes[runs[0]], levels[runs[0]])
    return tables


def score(folder, source, runs, sheet):
    truth = json.loads((folder / 'truth.json').read_text())
    frames = read_frames(source)
    seen, usable, cals = match(frames, len(truth))
    print(f'{len(frames)} frames, {usable} of person detection, {cals} of the calibration slide; {len(seen)} of {len(truth)} slides recognised')
    if not seen:
        raise SystemExit('No slide recognised: is the whole screen in the picture, are reflections gone, is the subject "people"?')
    images, truths, areas, stock, silent = [], [], [], [], 0
    for n in sorted(seen):
        i, m = seen[n]
        img, at, shape = whole(frames[i])
        rows = []
        for x1, y1, x2, y2, bad in truth[n]['boxes']:
            p = carry(m, [(x1, y1), (x2, y1), (x2, y2), (x1, y2)])
            lo, hi = p.min(0), p.max(0)
            out = (lo < at).any() or (hi > np.add(at, shape)).any()
            rows.append([*lo, *hi, int(bad or out)])
        pub = frames[i]['publish']
        silent += pub is None
        images.append(img)
        truths.append(np.array(rows, float).reshape(-1, 5))
        areas.append(carry(m, [(PHOTO[0], PHOTO[1]), (PHOTO[2], PHOTO[3])]).ravel())
        stock.append([(d['cx'], d['cy'], d['size'], float(d['score'])) for d in (pub['items'] if pub else [])])
    if silent:
        print(f'WARNING: {silent} frames carry no stock detections record; the stock figures below are too low')
    return compare(np.stack(images), truths, areas, stock, runs, sheet)


def draw_sheet(path, images, truths, stock, ours, level):
    """The first 40 slides as the camera saw them: marked faces white, stock red, ours green."""
    page = Image.new('RGB', (384 * 5, 256 * 8))
    for n, (img, truth, a, b) in enumerate(list(zip(images, truths, stock, ours))[:40]):
        im = Image.fromarray(img).convert('RGB')
        draw = ImageDraw.Draw(im)
        for t in truth[truth[:, 4] == 0]:
            draw.rectangle(t[:4].tolist(), outline=(255, 255, 255))
        for cx, cy, size, _ in a:
            draw.rectangle([cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2], outline=(255, 60, 60), width=2)
        for x1, y1, x2, y2, s in b.tolist():
            if s > level:
                draw.rectangle([x1, y1, x2, y2], outline=(0, 255, 0), width=2)
        page.paste(im, (n % 5 * 384, n // 5 * 256))
    path.parent.mkdir(parents=True, exist_ok=True)
    page.save(path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='what', required=True)
    m = sub.add_parser('make')
    m.add_argument('set', type=Path)
    m.add_argument('--faces', type=int, default=150)
    m.add_argument('--empty', type=int, default=50)
    m.add_argument('--seed', type=int, default=1)
    s = sub.add_parser('show')
    s.add_argument('set', type=Path)
    s.add_argument('--seconds', type=float, default=SECONDS)
    s.add_argument('--start', type=int, default=0, help='go on from this slide')
    c = sub.add_parser('score')
    c.add_argument('set', type=Path)
    c.add_argument('frames', type=Path)
    c.add_argument('--runs', nargs='+', default=['d192', 'd192x'])
    c.add_argument('--sheet', type=Path)
    a = p.parse_args()
    if a.what == 'make':
        make(a.set, a.faces, a.empty, a.seed)
    elif a.what == 'show':
        show(a.set, a.seconds, a.start)
    else:
        score(a.set, a.frames, a.runs, a.sheet)


if __name__ == '__main__':
    main()
