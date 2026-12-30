# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Does the camera average 2 x 2 pixels for its half-size copy, or keep one of four?

  python tools/compare_oversampled_half.py pair.npz      # from oversampled_trace.py --pair, after a D0b or D1 recording

Compares the copy with several ways to halve the same frame's 4K picture; the smallest error wins. Needs fine detail
in the lower two thirds of the picture.
"""
import argparse
from pathlib import Path

import numpy as np


def candidates(frame):
    """{name: half-size picture} from a full-size one."""
    f = frame.astype(np.float32)
    result = {f'one pixel ({x},{y})': f[y::2, x::2] for y in (0, 1) for x in (0, 1)}
    result['2 x 2 average'] = sum(result.values()) / 4
    result['1 x 2 average, columns dropped'] = (f[0::2, 0::2] + f[1::2, 0::2]) / 2
    result['2 x 1 average, rows dropped'] = (f[0::2, 0::2] + f[0::2, 1::2]) / 2
    return result


def compare(frames, half):
    """[(error, name, frame index)], best first. Brightness offset and gain between the two are fitted."""
    h = half.astype(np.float32)[8:-8, 8:-8]
    rows = []
    for index, frame in enumerate(frames):
        for name, picture in candidates(frame).items():
            p = picture[8:-8, 8:-8]
            gain = ((p - p.mean()) * (h - h.mean())).mean() / max(p.var(), 1e-6)
            rows.append((float(np.sqrt(((h - h.mean() - gain * (p - p.mean())) ** 2).mean())), name, index))
    return sorted(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('pair', type=Path)
    a = p.parse_args()
    data = np.load(a.pair)
    print(f"4K part {data['full'].shape}, copy {data['half'].shape}, contrast {data['half'].std():.1f}")
    for error, name, _ in compare([data['full']], data['half']):
        print(f'{error:7.3f}  {name}')


if __name__ == '__main__':
    main()
