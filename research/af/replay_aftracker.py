# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay recorded live views (RCnnnnnn.BIN, af_imtrack preset 3) through the built-in
tracker module (modules/af_tracker) itself, on Unicorn.

Usage: replay_aftracker.py RCnnnnnn.BIN [OUT.png]
Each 180 x 120 recorded frame (every fourth pixel, every second 50 ms tick) is
blown up to 720 x 480 and fed as one tick with the zones the camera showed; a gap
over 300 ms between frames is a new half-press. Prints, per frame, the state and
the track position; with OUT.png, a contact sheet with the track box (white) and
the camera's zones (grey). Needs arm-none-eabi-gcc and unicorn (as the tests).
"""
import struct, sys, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests')); sys.path.insert(0, str(ROOT / 'research' / 'af'))
import test_af_tracker_module as tm
import parse_afrecord as pr


def upsample(pix):
    rows = []
    for y in range(120):
        line = bytes(b for b in pix[y * 180:(y + 1) * 180] for _ in range(4)) + bytes(48)
        rows.extend([line] * 4)
    return rows


def png(path, w, h, rgb):
    raw = b''.join(b'\0' + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def replay(path):
    frames = pr.load(Path(path).read_bytes())
    tm.TrackerModuleTest.setUpClass()
    t = tm.TrackerModuleTest('test_off_leaves_everything_stock')
    t.setUp()
    # recorded frames are 100 ms apart: keep the module at the stock tick (no 25 ms ticks), so
    # its tick-counted timeouts are not stretched four times
    t.u.mem_write(tm.PERIOD, (0).to_bytes(4, 'little'))
    out, last = [], None
    for f in frames:
        if last is not None and f['ms'] - last > 300:
            t.frame([], [], half=0)
        last = f['ms']
        t.step_us = 0; t.now_us = 1_000_000 + 1000 * f['ms']      # the recording's own clock
        t.frame([], f['zones'], bg=upsample(f['pixels']))
        st = t.g('state'); good = t.g('good')
        out.append(dict(ms=f['ms'], zones=f['zones'], state=st, good=good, x=t.g('x'), y=t.g('y'), pix=f['pixels']))
    return out


def sheet(out, path, cols=10):
    W, H = 180, 120
    rows = (len(out) + cols - 1) // cols
    img = bytearray(W * cols * H * rows * 3)
    for i, f in enumerate(out):
        ox, oy = (i % cols) * W, (i // cols) * H
        for y in range(H):
            for x in range(W):
                v = f['pix'][y * W + x]; o = ((oy + y) * W * cols + ox + x) * 3
                img[o:o + 3] = bytes((v, v, v))
        def box(x0, y0, x1, y1, c):
            for x in range(max(0, x0), min(W, x1 + 1)):
                for y in (y0, y1):
                    if 0 <= y < H: o = ((oy + y) * W * cols + ox + x) * 3; img[o:o + 3] = c
            for y in range(max(0, y0), min(H, y1 + 1)):
                for x in (x0, x1):
                    if 0 <= x < W: o = ((oy + y) * W * cols + ox + x) * 3; img[o:o + 3] = c
        for z in f['zones']:
            box(*pr.zone_box(z), bytes((0, 200, 0)))
        if f['state'] == 2:
            cx, cy = f['x'] // 4, f['y'] // 4
            box(cx - 10, cy - 10, cx + 10, cy + 10, bytes((255, 255, 0)) if f['good'] else bytes((255, 0, 0)))
    png(path, W * cols, H * rows, img)


def main(path, image=None):
    out = replay(path)
    good = sum(1 for f in out if f['state'] == 2 and f['good'])
    for i, f in enumerate(out):
        print(f"{i:3d} {f['ms']:7d} ms state {f['state']} good {f['good']} track ({f['x']:3d},{f['y']:3d}) zones {f['zones']}")
    print(f'{path}: {len(out)} frames, {good} tracked with a good match')
    if image:
        sheet(out, image)


if __name__ == '__main__':
    main(*sys.argv[1:])
