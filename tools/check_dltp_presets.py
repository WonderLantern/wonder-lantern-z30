# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare the two capture compilers on bundled cubes. No SD card or firmware needed."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys
import zipfile
import numpy as np

from eval_lut_preview import delta_e2000, srgb_to_lab
from lv_preview_check import ycc_to_rgb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions.host import photo_lut as lut

ARCHIVE = Path(lut.__file__).parents[1] / 'builtin_luts.zip'


def reference(size, rows):
    """32,768 repeatable in-gamut addresses, without JPEG or spatial subsampling."""
    rng = np.random.default_rng(82)
    ycc = rng.integers(0, 256, (180000, 3))
    rgb = ycc_to_rgb(ycc)
    keep = ((rgb >= 0) & (rgb <= 255)).all(axis=1)
    points = ycc[keep][:32768]
    assert len(points) == 32768
    cube = np.asarray(rows).reshape(size, size, size, 3)
    ideal = lut.trilinear_cube_numpy(cube, rgb[keep][:32768] / 255)
    return points @ np.array([1, 256, 65536]), srgb_to_lab(ideal)


def check(name):
    with zipfile.ZipFile(ARCHIVE) as archive:
        size, rows = lut.parse_cube_text(archive.read(name).decode('utf-8-sig'))
    result = [name]
    indices, ideal = reference(size, rows)
    for precise in (False, True):
        try:
            raw = (lut.generate_precise_payload(size, rows) if precise else
                   lut.generate_yf4_payload(lut.resample_to_65_u16(size, rows)))
            blob, stats = lut.compress_yf4_payload_to_dltp(raw, with_stats=True)
            if lut.expand_dltp_payload(blob) != raw:
                raise ValueError('DLTP round trip mismatch')
            ycc = np.frombuffer(raw, np.uint8).reshape(-1, 4)[indices, :3].astype(float)
            de = delta_e2000(ideal, srgb_to_lab(ycc_to_rgb(ycc) / 255))
            result.extend((stats['dict_entries'], stats['used_bytes'],
                           f'{de.mean():.5f}', f'{np.percentile(de, 95):.5f}'))
        except ValueError as error:
            result.extend(('FAIL', str(error), '-', '-'))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, default=1, help='parallel workers (allow ~1 GiB each)')
    args = parser.parse_args()
    with zipfile.ZipFile(ARCHIVE) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith('.cube')]
    print('preset', *(f'{mode}_{field}' for mode in ('legacy', 'precise')
                      for field in ('dict', 'used_bytes', 'mean_de00', 'p95_de00')), sep='\t', flush=True)
    failed = False
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for row in pool.map(check, names):
            print(*row, sep='\t', flush=True)
            failed |= 'FAIL' in row
    sys.exit(int(failed or not names))
