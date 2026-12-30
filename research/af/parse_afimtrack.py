# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read an AF-C image tracker log (A:\\Z30\\ITnnnnnn.BIN from research/af/modules/af_imtrack, v48).

Usage: parse_afimtrack.py ITnnnnnn.BIN [OUTDIR] [--list]
Summarises locks, losses and switches back, the match scores, the tick work
time and how far the track and the camera's zones are apart. With OUTDIR,
writes each lock snapshot (180 x 120) as a PNG with the tracked box drawn, and
its template (24 x 24, scaled up).
"""
import struct, sys, zlib
from pathlib import Path

STATES = {0: 'idle', 1: 'acquire', 2: 'track'}
EVENTS = {1: 'lock', 2: 'lost', 3: 'back'}


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] == b'AFITRK1\0', d[:8]
    used, preset, count, nsnap, locks, losts, returns, maxus, recs_at, dir_at, picks, steered = struct.unpack_from('<12I', d, 8)
    keys = ('ms', 'kind', 'state', 'score', 'thr', 'x', 'y', 'oscore', 'zx', 'zy', 'sx', 'sy', 'us', 'event')
    recs = [dict(zip(keys, struct.unpack_from('<IBB5H4BHBx', d, recs_at + 24 * i))) for i in range(count)]
    tside = struct.unpack_from('<I', d, 56)[0] if dir_at >= 128 and struct.unpack_from('<I', d, 56)[0] else 24
    snaps = []
    for i in range(nsnap):
        ms, event, x, y, off, w, h, toff = struct.unpack_from('<8I', d, dir_at + 64 * i)
        snaps.append(dict(ms=ms, event=event, x=x, y=y, w=w, h=h, pixels=d[off:off + w * h], template=d[toff:toff + tside * tside]))
    diag = dict(zip(('calls', 'gate', 'state', 'half', 'n', 'none'), struct.unpack_from('<6I', d, 64))) if dir_at >= 128 else {}
    return dict(preset=preset, locks=locks, losts=losts, returns=returns, maxus=maxus, picks=picks, steered=steered,
                pick_diag=diag, records=recs, snaps=snaps)


def png_gray(path, w, h, pix):
    raw = b''.join(b'\0' + bytes(pix[r * w:(r + 1) * w]) for r in range(h))
    chunk = lambda t, b: struct.pack('>I', len(b)) + t + b + struct.pack('>I', zlib.crc32(t + b) & 0xFFFFFFFF)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def main(path, *args):
    opts = [a for a in args if a.startswith('--')]
    outdir = next((a for a in args if not a.startswith('--')), None)
    s = load(path)
    r = s['records']
    print(f"{path}: preset {s['preset']} ({'steer' if s['preset'] else 'shadow'}), locks {s['locks']}, lost {s['losts']}, "
          f"back {s['returns']}, max tick {s['maxus']} us, {len(r)} ticks, {len(s['snaps'])} snapshots, "
          f"main point steered {s['steered']}/{s['picks']}")
    if s['pick_diag']:
        print('  pick callback: ' + ', '.join(f'{k} {v}' for k, v in s['pick_diag'].items()))
    tr = [e for e in r if e['state'] == 2 and e['score'] != 0xFFFF]
    if tr:
        sc = sorted(e['score'] for e in tr); th = sorted(e['thr'] for e in tr)
        print(f"  tracking ticks {len(tr)}: score median {sc[len(sc) // 2]} (max {sc[-1]}), threshold median {th[len(th) // 2]}")
        far = sum(1 for e in tr if e['sx'] and max(abs(e['zx'] - e['sx']), abs(e['zy'] - e['sy'])) > 1)
        print(f"  track zone vs the camera's zone centroid more than one zone apart: {far}/{len(tr)}")
    us = sorted(e['us'] for e in r if e['state'])
    if us:
        print(f"  tick work: median {us[len(us) // 2]} us, max {us[-1]} us")
    for e in r:
        if e['event']:
            print(f"  {e['ms']:7d} {EVENTS[e['event']]:4s} at ({e['x']},{e['y']}) zone ({e['zx']},{e['zy']}) camera ({e['sx']},{e['sy']})")
    if outdir:
        Path(outdir).mkdir(parents=True, exist_ok=True)
        for i, sn in enumerate(s['snaps']):
            pix = bytearray(sn['pixels'])
            cx, cy = sn['x'] // 4, sn['y'] // 4
            for k in range(-6, 7):                       # 48 x 48 px box at quarter scale = 12 x 12
                for (xx, yy) in ((cx + k, cy - 6), (cx + k, cy + 6), (cx - 6, cy + k), (cx + 6, cy + k)):
                    if 0 <= xx < sn['w'] and 0 <= yy < sn['h']:
                        pix[yy * sn['w'] + xx] = 255
            png_gray(Path(outdir) / f"snap{i:02d}_{EVENTS.get(sn['event'], sn['event'])}_{sn['ms']}.png", sn['w'], sn['h'], pix)
            t = sn['template']
            side = int(len(t) ** 0.5) or 24
            big = bytes(t[(y * side // 96) * side + x * side // 96] for y in range(96) for x in range(96))
            png_gray(Path(outdir) / f"snap{i:02d}_template.png", 96, 96, big)
    if '--list' in opts:
        for e in r:
            print(f"  {e['ms']:7d} {STATES.get(e['state'], e['state']):7s} score {e['score']:5d}/{e['thr']:3d} "
                  f"at ({e['x']:3d},{e['y']:3d}) prev {e['oscore']:5d} zone ({e['zx']},{e['zy']}) camera ({e['sx']},{e['sy']}) {e['us']} us")


if __name__ == '__main__':
    main(*sys.argv[1:])
