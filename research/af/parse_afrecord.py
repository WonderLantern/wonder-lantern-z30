# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read a live-view recording (A:\\Z30\\RCnnnnnn.BIN from research/af/modules/af_imtrack preset 3, v51).

Usage: parse_afrecord.py RCnnnnnn.BIN [OUTDIR]
Lists the frames (time, zones the camera showed: zone = row * 9 + column) and,
with OUTDIR, writes each 180 x 120 frame (every fourth pixel of the 720 x 480
live view) as a PNG with the camera's zones outlined. load() returns the frames
for offline tracker replay.
"""
import struct, sys
from pathlib import Path

W, H = 180, 120


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] == b'AFRECD1\0', d[:8]
    n, size = struct.unpack_from('<2I', d, 8)
    hdr = struct.unpack_from('<I', d, 28)[0] or 32           # v58 ZMOD: 64-byte frame headers
    frames = []
    for i in range(n):
        o = 32 + i * size
        ms, cnt = struct.unpack_from('<IB', d, o)
        zones = [z for z in d[o + 5:o + 5 + min(cnt, 9)] if z < 81]
        frames.append(dict(ms=ms, zones=zones, pixels=d[o + hdr:o + hdr + W * H], header=d[o:o + hdr]))
    return frames


def zone_box(z):
    """Zone rectangle in 180 x 120 frame coordinates (v31 geometry, 5568 x 3712 sensor units)."""
    i, j = z % 9, z // 9
    x0, y0 = 558 + 496 * i, 395 + 326 * j
    s = W / 5568
    return int(x0 * s), int(y0 * s), int((x0 + 484) * s), int((y0 + 314) * s)


def main(path, outdir=None):
    frames = load(path)
    print(f'{path}: {len(frames)} frames')
    for i, f in enumerate(frames):
        print(f"  {i:3d} {f['ms']:7d} ms zones {f['zones']}")
    if outdir:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from parse_afimtrack import png_gray
        Path(outdir).mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(frames):
            pix = bytearray(f['pixels'])
            for z in f['zones']:
                x0, y0, x1, y1 = zone_box(z)
                for x in range(x0, x1 + 1):
                    for y in (y0, y1):
                        if 0 <= x < W and 0 <= y < H: pix[y * W + x] = 255
                for y in range(y0, y1 + 1):
                    for x in (x0, x1):
                        if 0 <= x < W and 0 <= y < H: pix[y * W + x] = 255
            png_gray(Path(outdir) / f'frame{i:03d}_{f["ms"]}.png', W, H, pix)


if __name__ == '__main__':
    main(*sys.argv[1:])
