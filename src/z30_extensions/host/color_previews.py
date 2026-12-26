# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Render the builder's flower sample to an external preview beside a YF4 recipe."""

import io
import struct
from pathlib import Path

from . import photo_lut as yf4

THUMB_SIZE = (102, 76)
PNG_CAPACITY = 20 * 1024
SAMPLE = Path(__file__).resolve().parents[2] / 'wl_builder' / 'samples' / 'flower.jpg'


def render(recipe=None):
    """OFF uses the original flower. Read only the YF4 preview header, never the LUT payload."""
    from PIL import Image, ImageOps

    with Image.open(SAMPLE) as source:
        pic = ImageOps.fit(source.convert('RGB'), THUMB_SIZE, method=Image.Resampling.LANCZOS)
    if recipe is not None:
        import numpy as np
        from .cloud_np3 import whitebox_compiler as model

        with recipe.open('rb') as fp:
            buf = fp.read(yf4.RGB65_FILE_BYTES)
        mp, hs, rg = yf4.MIPU_BLOCK_OFFSET, yf4.HSL_BLOCK_OFFSET, yf4.YF4_HEADER_BYTES
        if (
            len(buf) != yf4.RGB65_FILE_BYTES
            or buf[:4] != b'ZYF4'
            or [buf[k : k + 4] for k in (mp, hs, rg)] != [b'MP01', b'HS01', b'RG01']
        ):
            raise ValueError(f'Unsupported five-tile recipe: {recipe.name}')
        pre = model.invert_stock_to_pre_lin(np.asarray(pic) / 255.0)
        mat, gain = model._mp_floats_from_dict(
            dict(cmat=struct.unpack_from('<9h', buf, mp + 8), y2c=struct.unpack_from('<5H', buf, mp + 130))
        )
        curves = model._rg_float_from_q(np.frombuffer(buf, '<u2', 3 * yf4.RGB65_POINTS, rg + 8).reshape(3, -1))
        sectors = np.frombuffer(buf, '<i2', 4 * yf4.HSL_SECTORS, hs + 8).reshape(-1, 4)
        rgb = model.b16_forward_rgb65_hsl(pre, curves, mat, gain, sectors)
        pic = Image.fromarray(np.rint(np.clip(rgb, 0, 1) * 255).astype('uint8'))
    pic.info.clear()  # discard the sample JPEG colour profile and EXIF before encoding
    out = io.BytesIO()
    pic.convert('RGBA').save(out, 'PNG', optimize=True)
    png = out.getvalue()
    # Camera accepts just the canonical IHDR / one IDAT / IEND layout.
    if len(png) >= PNG_CAPACITY or png[37:41] != b'IDAT' or int.from_bytes(png[33:37], 'big') + 57 != len(png):
        raise ValueError('Preview exceeds the supported single-IDAT PNG format')
    return png


def sidecars(z30):
    """Yield relative output paths and bytes for occupied slots only."""
    for folder, stem in [('NP3', 'B'), ('LUT', 'LUT')]:
        for slot in range(1, 17):
            rel = Path(folder) / f'{stem}{slot:02}.YF4'
            if (z30 / rel).is_file():
                yield rel.with_suffix('.PNG'), render(z30 / rel)


def sync(z30):
    """Change only the PNGs for existing recipes, replacing each through a sibling temporary file."""
    from tempfile import NamedTemporaryFile

    pending = dict(sidecars(z30))
    if not pending:
        raise ValueError('No B01..16.YF4 or LUT01..16.YF4 under the selected Z30 folder')
    changed = []
    for rel, data in pending.items():
        path = z30 / rel
        if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
            continue
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            staging = Path(temp.name)
        try:
            staging.write_bytes(data)
            if staging.read_bytes() != data:
                raise OSError(f'Failed to verify {rel}')
            staging.replace(path)
            changed.append(rel)
        finally:
            staging.unlink(missing_ok=True)
    return changed


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='Update only the five-tile flower PNGs. Never writes WL.PATCH or YF4.')
    parser.add_argument('z30', type=Path, help='Z30 directory containing NP3 and LUT subdirectories')
    args = parser.parse_args()
    try:
        print(f'Updated {len(sync(args.z30))} preview(s)')
    except (ValueError, OSError) as error:
        parser.error(str(error))
