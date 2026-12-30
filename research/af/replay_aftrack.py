# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline replay of the AF-C image tracker on a recording (RCnnnnnn.BIN, v51 preset 3).

Usage: replay_aftrack.py RCnnnnnn.BIN [OUTDIR] [--radius N] [--thr-base B] [--thr-mul M]
Runs the tracker logic of research/af/modules/af_imtrack (lock on the camera's zones after
3 frames, mean-normalised SAD, alpha-beta, lost after 4 misses, previous region
searched in a wide window and switched back to after 2 hits) on the recorded
180 x 120 frames, in units of those frames. Defaults follow v52: template 20 x 20
(80 x 80 live-view pixels), search +-24 samples (the camera searches +-48 px every
50 ms; the recording is every 100 ms), lost after 4 frames (8 camera ticks),
coasting on the velocity meanwhile.
Prints events and, with OUTDIR, writes each frame with the camera's zones (grey)
and the track (white), and a contact sheet.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_afrecord import load, zone_box, W, H
from parse_afimtrack import png_gray

T = 20                                   # v52: 20 x 20 samples = 80 x 80 live-view pixels


def set_template(n):
    global T
    T = n


def patch(px, cx, cy):
    x0, y0 = cx - T // 2, cy - T // 2
    if x0 < 0 or y0 < 0 or x0 + T > W or y0 + T > H:
        return None
    return [px[(y0 + r) * W + x0 + c] for r in range(T) for c in range(T)]


def contrast(t):
    m = sum(t) // len(t)
    return sum(abs(v - m) for v in t) // len(t)


WEIGHT = None                             # centre weighting (v53): None or the centre weight


def weights():
    lo, hi = T // 4, T - T // 4
    return [WEIGHT if (lo <= r < hi and lo <= c < hi) else 1 for r in range(T) for c in range(T)]


def score(px, t, cx, cy):
    p = patch(px, cx, cy)
    if p is None:
        return 10 ** 6
    d = (sum(p) - sum(t)) // len(t)
    if not WEIGHT:
        return sum(abs(a - b - d) for a, b in zip(p, t)) // len(t)
    w = weights()
    return sum(k * abs(a - b - d) for k, a, b in zip(w, p, t)) // sum(w)


def search(px, t, cx, cy, rad):
    best = (10 ** 6, cx, cy)
    for dy in range(-rad, rad + 1):
        for dx in range(-rad, rad + 1):
            s = score(px, t, cx + dx, cy + dy)
            if s < best[0]:
                best = (s, cx + dx, cy + dy)
    return best


def zone_centre(zones):
    pts = [zone_box(z) for z in zones]
    return (sum((a + c) // 2 for a, b, c, d in pts) // len(pts), sum((b + d) // 2 for a, b, c, d in pts) // len(pts))


def replay(frames, radius=24, thr_base=6, thr_mul=2 / 3, min_contrast=12, wide=32, lost_after=4, coast=True):
    st = dict(state='acquire', seen=0, miss=0, x=0, y=0, vx=0, vy=0, cur=None, prev=None, ohits=0)
    out = []
    last_ms = None
    for i, f in enumerate(frames):
        px = f['pixels']
        if last_ms is not None and f['ms'] - last_ms > 300:          # a new half-press
            st.update(state='acquire', seen=0, prev=None)
        last_ms = f['ms']
        ev = ''
        sc = None
        thr = lambda t: thr_base + int(contrast(t) * thr_mul)
        if st['state'] == 'acquire':
            st['seen'] = st['seen'] + 1 if f['zones'] else 0
            if st['seen'] >= 3:
                cx, cy = zone_centre(f['zones'])
                t = patch(px, cx, cy)
                if t is not None and contrast(t) >= min_contrast:
                    st.update(state='track', cur=t, x=cx, y=cy, vx=0, vy=0, miss=0); ev = 'lock'
        elif st['state'] == 'track':
            sc, bx, by = search(px, st['cur'], st['x'] + st['vx'], st['y'] + st['vy'], radius)
            if sc <= thr(st['cur']):
                rx, ry = bx - (st['x'] + st['vx']), by - (st['y'] + st['vy'])
                st['x'] += st['vx'] + rx // 2; st['y'] += st['vy'] + ry // 2
                st['vx'] = max(-6, min(6, st['vx'] + rx // 4)); st['vy'] = max(-6, min(6, st['vy'] + ry // 4))
                st['miss'] = 0
                if sc * 2 <= thr(st['cur']):
                    p = patch(px, bx, by)
                    if p: st['cur'] = [a + (b - a) // 8 for a, b in zip(st['cur'], p)]
            else:
                st['miss'] += 1
                if coast:
                    st['x'] += st['vx']; st['y'] += st['vy']
                if st['miss'] >= lost_after:
                    st.update(prev=(st['cur'], st['x'], st['y']), state='acquire', seen=0, ohits=0); ev = 'lost'
        if st['prev'] is not None:
            t, ox, oy = st['prev']
            s2, bx, by = search(px, t, ox, oy, wide)
            if s2 <= thr(t):
                st['ohits'] += 1
                if st['ohits'] >= 2:
                    st.update(cur=t, x=bx, y=by, vx=0, vy=0, miss=0, state='track', prev=None, ohits=0); ev = 'back'
            else:
                st['ohits'] = 0
        out.append(dict(i=i, ms=f['ms'], state=st['state'], x=st['x'], y=st['y'], score=sc,
                        thr=thr(st['cur']) if st['cur'] else None, event=ev, zones=f['zones']))
    return out


def draw(px, zones, track):
    pix = bytearray(px)
    def rect(x0, y0, x1, y1, v):
        for x in range(x0, x1 + 1):
            for y in (y0, y1):
                if 0 <= x < W and 0 <= y < H: pix[y * W + x] = v
        for y in range(y0, y1 + 1):
            for x in (x0, x1):
                if 0 <= x < W and 0 <= y < H: pix[y * W + x] = v
    for z in zones:
        rect(*zone_box(z), 128)
    if track:
        x, y = track
        rect(x - T // 2, y - T // 2, x + T // 2, y + T // 2, 255)
        rect(x - T // 2 - 1, y - T // 2 - 1, x + T // 2 + 1, y + T // 2 + 1, 0)
    return pix


def main(path, *args):
    opts = dict(radius=24, thr_base=6, thr_mul=2 / 3)
    outdir = None
    it = iter(args)
    for a in it:
        if a == '--radius': opts['radius'] = int(next(it))
        elif a == '--template': set_template(int(next(it)))
        elif a == '--lost-after': opts['lost_after'] = int(next(it))
        elif a == '--wide': opts['wide'] = int(next(it))
        elif a == '--coast': opts['coast'] = True
        elif a == '--weight':
            global WEIGHT
            WEIGHT = int(next(it))
        elif a == '--thr-base': opts['thr_base'] = int(next(it))
        elif a == '--thr-mul': opts['thr_mul'] = float(next(it))
        else: outdir = a
    frames = load(path)
    res = replay(frames, **opts)
    tracked = sum(1 for r in res if r['state'] == 'track')
    print(f'{path}: {len(frames)} frames, tracking in {tracked}; ' +
          ', '.join(f"{r['i']}:{r['event']}" for r in res if r['event']))
    if outdir:
        Path(outdir).mkdir(parents=True, exist_ok=True)
        sheet_cols = 8
        rows = (len(frames) + sheet_cols - 1) // sheet_cols
        sheet = bytearray(sheet_cols * W * rows * H)
        for f, r in zip(frames, res):
            pix = draw(f['pixels'], f['zones'], (r['x'], r['y']) if r['state'] == 'track' else None)
            png_gray(Path(outdir) / f"replay{r['i']:03d}.png", W, H, pix)
            gx, gy = r['i'] % sheet_cols, r['i'] // sheet_cols
            for yy in range(H):
                sheet[(gy * H + yy) * sheet_cols * W + gx * W:(gy * H + yy) * sheet_cols * W + gx * W + W] = pix[yy * W:(yy + 1) * W]
        png_gray(Path(outdir) / 'sheet.png', sheet_cols * W, rows * H, sheet)
    return res


if __name__ == '__main__':
    main(*sys.argv[1:])
