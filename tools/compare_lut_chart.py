# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare aligned chart colours from a reference and multiple sRGB renders of one shot.

Use a fixed neutral render of the same NEF as reference. The on-screen chart's
nominal sRGB codes do not account for the monitor, room lighting or lens.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from eval_lut_preview import delta_e2000, srgb_to_lab
from lv_chart_sample import sample


def colors(path, chart):
    with Image.open(path) as image:
        patches, _ = sample(np.asarray(image.convert('RGB'), dtype=float), chart)
    return srgb_to_lab(np.array([item['rgb'] for item in patches]) / 255)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('chart', type=Path, help='JSON from make_lut_chart.py')
    parser.add_argument('reference', type=Path)
    parser.add_argument('renders', type=Path, nargs='+')
    args = parser.parse_args()
    chart = json.loads(args.chart.read_text(encoding='utf-8'))
    ref = colors(args.reference, chart)
    names = [p['name'] for p in chart['patches']]
    grey = np.array([name.startswith('grey_') for name in names])
    print('render\tmean_de00\tp95_de00\tmax_de00\tworst_patch\tgrey_mean_dL')
    for path in args.renders:
        lab = colors(path, chart)
        de = delta_e2000(ref, lab)
        print(path.name, f'{de.mean():.3f}', f'{np.percentile(de, 95):.3f}', f'{de.max():.3f}',
              names[de.argmax()], f'{(lab[grey, 0] - ref[grey, 0]).mean():+.3f}', sep='\t')


if __name__ == '__main__':
    main()
