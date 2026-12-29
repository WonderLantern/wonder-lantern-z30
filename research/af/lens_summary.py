# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Lens identity and focus position from lens logs (LNnnnnnn.BIN, research/af/modules/lens_log).

Usage: lens_summary.py LN*.BIN
Found on the 16-50 and 50-250 logs of 2026-11-27 (docs/lens-focus-lock.md):
  0xC250250C  lens name ("NIKKOR Z DX 16-50mm f/3.5-6.3 VR"), 0xC2502558 u32 serial-like number,
  0xC250246C / 0xC2502470 shortest / longest focal length (0.1 mm), 0xC2016DE4 current focal;
  0xC237C814 (AF display block +0x60) and 0xC2016D8E u8 focus position on the distance
  scale: 0 = nearest, 100 = infinity, at every zoom position;
  0xC28E0BB1 u16 (lens link RX buffer 0xC28E0B80 + 0x31, double-buffered at +0x140):
  0 at infinity, rising towards the near end (16-50: 3323 at 16 mm, 2703 at 50 mm;
  50-250: 4095 at 50 mm, 2148 at 250 mm), so its scale changes with the zoom;
  0xC2502438 u32 lens-unit position (falls towards the near end).
  0xC28E0BB0 u8 (also 0xC2502439): the focus distance in Nikon's code, metres = 0.01 * 10 ** (v / 40)
  (2026-11-28: 16-50 near end 55 = 0.24 m, 50-250 at 50 mm 68 = 0.50 m, the lenses' specified
  minimum focus distances; the far end 119 / 132 = 9.4 / 20 m, shown as infinity).
Prints, per log, the lens, and per zoom (focal) segment the range of each focus field.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_lenslog import load

NAME, SERIAL, FMIN, FMAX, FOCAL = 0xC250250C, 0xC2502558, 0xC250246C, 0xC2502470, 0xC2016DE4
SCALE, SCALE2, FINE, UNIT, DIST = 0xC237C814, 0xC2016D8E, 0xC28E0BB1, 0xC2502438, 0xC28E0BB0


def metres(code):
    return 0.01 * 10 ** (code / 40)


def mem_reader(log):
    mem = dict(log['init'])
    def get(addr, size):
        b = b''.join(mem.get((addr & ~3) + 4 * k, 0).to_bytes(4, 'little') for k in range(2))
        return int.from_bytes(b[addr & 3:(addr & 3) + size], 'little')
    return mem, get


def summary(path):
    log = load(path)
    mem, get = mem_reader(log)
    name = bytes(get(NAME + i, 1) for i in range(48)).split(b'\0')[0].decode('latin1')
    out = dict(file=str(path), name=name, serial=get(SERIAL, 4), focal_min=get(FMIN, 4), focal_max=get(FMAX, 4), segments={})
    focal = 0
    for ms, a, v in log['records']:
        if a == 1:
            focal = v
            continue
        if a > 1:
            mem[a] = v
        if a in (0, 1):
            continue
        seg = out['segments'].setdefault(focal, dict(scale=[255, 0], fine=[65535, 0], unit=[1 << 32, 0], dist=[255, 0]))
        for key, val in (('scale', get(SCALE, 1)), ('fine', get(FINE, 2)), ('unit', get(UNIT, 4)), ('dist', get(DIST, 1))):
            seg[key][0] = min(seg[key][0], val); seg[key][1] = max(seg[key][1], val)
    return out


def main(*paths):
    for p in paths:
        s = summary(p)
        print(f"{Path(p).name}: {s['name']!r} serial {s['serial']} focal {s['focal_min'] / 10:g}-{s['focal_max'] / 10:g} mm")
        for f, seg in sorted(s['segments'].items()):
            if not f:
                continue
            print(f"  {f / 10:g} mm: distance scale {seg['scale'][0]}..{seg['scale'][1]} (0 near, 100 inf), "
                  f"fine {seg['fine'][0]}..{seg['fine'][1]} (0 inf), unit {seg['unit'][0]}..{seg['unit'][1]}, "
                  f"distance code {seg['dist'][0]}..{seg['dist'][1]} = {metres(seg['dist'][0]):.2f}..{metres(seg['dist'][1]):.1f} m")


if __name__ == '__main__':
    main(*sys.argv[1:])
