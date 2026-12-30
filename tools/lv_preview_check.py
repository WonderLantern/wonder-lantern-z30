# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare the live-view Photo LUT preview with the exact LUT, per colour-chart patch.

Inputs: patch samples (tools/lv_chart_sample.py) of a live-view frame with the LUT
preview off and one with it on, the .YF4 whose 64 MiB table the camera applies to
photos, and optionally a .YF4 header (512 bytes) whose MP01 block the camera uses for
the preview (pull it with `z30_ptp_xfer.py pull --file lutN --max-bytes 512`).

For each patch:
  ideal    = YF4 table applied to the LUT-off colour (what the photo pipeline does)
  measured = LUT-on colour (what the preview shows)
  model    = host model of the MP01 preview (host/photo_lut.py _mipu_forward) on the LUT-off colour
and prints CIE dE2000 of measured vs ideal (the preview error), model vs ideal (what the
fit promises) and measured vs model (how far the camera is from the model).

  python tools/lv_preview_check.py build/lv-grab/chart-off/patches.json build/lv-grab/chart-on/patches.json \
      --yf4 output/photo-lut-v1/Z30/LUT/LUT4.YF4 --header build/lv-grab/LUT4.header
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from z30_extensions.host import photo_lut as hl  # noqa: E402
import eval_lut_preview as ev  # noqa: E402


def rgb_to_ycc(rgb):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    return np.stack((y, 128 - 0.168736 * r - 0.331264 * g + 0.5 * b, 128 + 0.5 * r - 0.418688 * g - 0.081312 * b), -1)


def ycc_to_rgb(ycc):
    y, cb, cr = ycc[..., 0], ycc[..., 1] - 128, ycc[..., 2] - 128
    return np.stack((y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb), -1)


def apply_yf4(path, rgb255):
    """Exact table lookup at the rounded YCbCr of each colour (0..255 RGB in, 0..255 RGB out)."""
    ycc = np.clip(np.round(rgb_to_ycc(rgb255)), 0, 255).astype(np.int64)
    # The v5 file contains a compressed, permuted stream, not raw Y-fast words.
    _, _, payload = hl.read_table_file(path)
    table = np.frombuffer(payload, np.uint8).reshape(256, 256, 256, 4)
    y, cb, cr = ycc.T
    return np.clip(ycc_to_rgb(table[cr, cb, y, :3].astype(np.float64)), 0, 255)


def read_mp01(header):
    blob = header[hl.MIPU_BLOCK_OFFSET:hl.MIPU_BLOCK_OFFSET + hl.MIPU_BLOCK_BYTES]
    v = struct.unpack('<2I9hh17H17H17H5H2H', blob)
    if v[0] != hl.MIPU_MAGIC:
        return None
    return dict(flags=v[1], cmat=list(v[2:11]), tone_r=list(v[12:29]), tone_g=list(v[29:46]),
                tone_b=list(v[46:63]), y2c=list(v[63:68]))


def stats(de):
    return f'mean {de.mean():5.2f}  median {np.median(de):5.2f}  p90 {np.percentile(de, 90):5.2f}  max {de.max():5.2f}'


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument('off', type=Path)
    p.add_argument('on', type=Path)
    p.add_argument('--yf4', type=Path, required=True)
    p.add_argument('--header', type=Path, help='512-byte .YF4 header from the camera (default: the --yf4 header)')
    p.add_argument('--worst', type=int, default=10)
    a = p.parse_args()
    off = json.loads(a.off.read_text())['patches']
    on = json.loads(a.on.read_text())['patches']
    names = [q['name'] for q in off]
    if not names or names != [q['name'] for q in on]:
        p.error('Both images must contain the same nonempty patch list in the same order')
    rgb_off = np.array([q['rgb'] for q in off])
    rgb_on = np.array([q['rgb'] for q in on])
    ideal = apply_yf4(a.yf4, rgb_off)
    lab = lambda rgb: ev.srgb_to_lab(rgb / 255.0)
    de_meas = ev.delta_e2000(lab(ideal), lab(rgb_on))
    de_effect = ev.delta_e2000(lab(rgb_off), lab(ideal))
    print(f'patches: {len(names)}')
    print(f'LUT effect      (off vs ideal):      {stats(de_effect)}')
    print(f'preview error   (measured vs ideal): {stats(de_meas)}')
    header = (a.header or a.yf4).read_bytes()[:hl.YF4_HEADER_BYTES]
    mp = read_mp01(header)
    model = None
    if mp is None:
        print('no MP01 block in the header: skipping the model comparison')
    else:
        model = 255 * ev.model_output(mp, rgb_off / 255.0)
        print(f'fit error       (model vs ideal):    {stats(ev.delta_e2000(lab(ideal), lab(model)))}')
        print(f'model mismatch  (measured vs model): {stats(ev.delta_e2000(lab(model), lab(rgb_on)))}')
    li, lm = lab(ideal), lab(rgb_on)
    print(f'mean shift measured - ideal: dL {np.mean(lm[:, 0] - li[:, 0]):+.1f}  '
          f'da {np.mean(lm[:, 1] - li[:, 1]):+.1f}  db {np.mean(lm[:, 2] - li[:, 2]):+.1f}  '
          f'chroma ratio {np.median(np.hypot(lm[:, 1], lm[:, 2]) / np.maximum(np.hypot(li[:, 1], li[:, 2]), 1e-6)):.2f}')
    print(f'\nworst {a.worst} patches (RGB 0..255): off -> ideal | measured' + (' | model' if model is not None else ''))
    for i in np.argsort(-de_meas)[:a.worst]:
        row = (f'  {names[i]:16s} dE {de_meas[i]:5.1f}  {np.round(rgb_off[i]).astype(int)} -> '
               f'{np.round(ideal[i]).astype(int)} | {np.round(rgb_on[i]).astype(int)}')
        if model is not None:
            row += f' | {np.round(model[i]).astype(int)}'
        print(row)
    print('\ngrey ramp: off -> ideal | measured' + (' | model' if model is not None else ''))
    for i, n in enumerate(names):
        if n.startswith('grey_'):
            row = f'  {n}: {np.round(rgb_off[i]).astype(int)} -> {np.round(ideal[i]).astype(int)} | {np.round(rgb_on[i]).astype(int)}'
            if model is not None:
                row += f' | {np.round(model[i]).astype(int)}'
            print(row)


if __name__ == '__main__':
    main()
