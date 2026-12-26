# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Render the builder's flower sample to an external preview beside a YF4 recipe."""

import struct
import zlib
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from . import photo_lut as yf4

THUMB_SIZE = (102, 76)
PNG_CAPACITY = 20 * 1024
SAMPLE = Path(__file__).resolve().parents[2] / 'wl_builder' / 'samples' / 'flower.jpg'
FLOWER_RGB = Path(__file__).resolve().with_name('color_preview_flower.rgb')
_EMPTY_HSL = b'\0' * yf4.HSL_BLOCK_BYTES
_BASE_CACHE = None


def _base_flower_rgb():
    """Return the bundled 102x76x3 uint8 RGB flower sample (derived from wl_builder/samples/flower.jpg)."""
    global _BASE_CACHE
    if _BASE_CACHE is None:
        raw = FLOWER_RGB.read_bytes()
        expected = THUMB_SIZE[0] * THUMB_SIZE[1] * 3
        if len(raw) != expected:
            raise ValueError(f'Unexpected flower sample size: {len(raw)} != {expected}')
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(THUMB_SIZE[1], THUMB_SIZE[0], 3)
        arr.setflags(write=False)
        _BASE_CACHE = arr
    return _BASE_CACHE


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', crc)


def _encode_rgba_png(rgb_u8: np.ndarray) -> bytes:
    """Encode an HxWx3 uint8 RGB array as a canonical 8-bit RGBA single-IDAT PNG without Pillow."""
    h, w, _ = rgb_u8.shape
    rgba = np.empty((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb_u8
    rgba[:, :, 3] = 255
    flat = rgba.reshape(h, w * 4)

    # Filter 1 (Sub): difference from left pixel (4 bytes).
    sub = np.empty((h, 1 + w * 4), dtype=np.uint8)
    sub[:, 0] = 1
    sub[:, 1:5] = flat[:, :4]
    sub[:, 5:] = (flat[:, 4:].astype(np.int16) - flat[:, :-4].astype(np.int16)) & 0xFF

    # Filter 2 (Up): difference from row above.
    up = np.empty((h, 1 + w * 4), dtype=np.uint8)
    up[:, 0] = 2
    up[0, 1:] = flat[0]
    up[1:, 1:] = (flat[1:].astype(np.int16) - flat[:-1].astype(np.int16)) & 0xFF

    # Filter 0 (None): raw scanlines.
    raw = np.empty((h, 1 + w * 4), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = flat

    best_idat = None
    for cand in (sub, up, raw):
        idat = zlib.compress(cand.tobytes(), 9)
        if best_idat is None or len(idat) < len(best_idat):
            best_idat = idat

    ihdr = struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)
    png = b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', ihdr) + _png_chunk(b'IDAT', best_idat) + _png_chunk(b'IEND', b'')
    # Camera accepts just the canonical IHDR / one IDAT / IEND layout.
    if len(png) >= PNG_CAPACITY or png[37:41] != b'IDAT' or int.from_bytes(png[33:37], 'big') + 57 != len(png):
        raise ValueError('Preview exceeds the supported single-IDAT PNG format')
    return png


def _parse_preview_header(buf: bytes, name: str):
    """Parse MP01, optional HS01 (all-zero allowed for monochrome), and RG01 from a 1024-byte YF4 prefix."""
    mp, hs, rg = yf4.MIPU_BLOCK_OFFSET, yf4.HSL_BLOCK_OFFSET, yf4.YF4_HEADER_BYTES
    if len(buf) != yf4.RGB65_FILE_BYTES or buf[:4] != b'ZYF4':
        raise ValueError(f'Unsupported five-tile recipe: {name}')
    if buf[mp : mp + 4] != b'MP01' or buf[rg : rg + 4] != b'RG01':
        raise ValueError(f'Unsupported five-tile recipe: {name}')
    hs_block = buf[hs : hs + yf4.HSL_BLOCK_BYTES]
    if hs_block[:4] == b'HS01':
        hs_flags = struct.unpack_from('<I', hs_block, 4)[0]
        if hs_flags & yf4.HSL_FLAG_VALID:
            sectors = np.frombuffer(hs_block, '<i2', 4 * yf4.HSL_SECTORS, 8).reshape(-1, 4)
        else:
            sectors = np.zeros((yf4.HSL_SECTORS, 4), dtype=np.int16)
    elif hs_block == _EMPTY_HSL:
        sectors = np.zeros((yf4.HSL_SECTORS, 4), dtype=np.int16)
    else:
        raise ValueError(f'Unsupported five-tile recipe: {name}')
    cmat = struct.unpack_from('<9h', buf, mp + 8)
    y2c = struct.unpack_from('<5H', buf, mp + 130)
    curves_q = np.frombuffer(buf, '<u2', 3 * yf4.RGB65_POINTS, rg + 8).reshape(3, -1)
    return cmat, y2c, curves_q, sectors


def render(recipe=None):
    """OFF uses the original flower. Read only the YF4 preview header, never the LUT payload."""
    pic = _base_flower_rgb()
    if recipe is not None:
        from .cloud_np3 import whitebox_compiler as model

        recipe = Path(recipe)
        with recipe.open('rb') as fp:
            buf = fp.read(yf4.RGB65_FILE_BYTES)
        cmat, y2c, curves_q, sectors = _parse_preview_header(buf, recipe.name)
        pre = model.invert_stock_to_pre_lin(pic.astype(np.float64) / 255.0)
        mat, gain = model._mp_floats_from_dict(dict(cmat=cmat, y2c=y2c))
        curves = model._rg_float_from_q(curves_q)
        rgb = model.b16_forward_rgb65_hsl(pre, curves, mat, gain, sectors)
        pic = np.rint(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)
    return _encode_rgba_png(pic)


def write_png(path: Path, data: bytes) -> None:
    """Write PNG bytes through a sibling temporary file with readback verification."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staging = Path(temp.name)
    try:
        staging.write_bytes(data)
        if staging.read_bytes() != data:
            raise OSError(f'Failed to verify {path.name}')
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def _slot_recipe_candidates(folder: str, stem: str, slot: int) -> tuple[str, ...]:
    names = [f'{stem}{slot:02}.YF4']
    if slot <= 9:
        names.append(f'{stem}{slot}.YF4')
        if folder == 'NP3':
            names.append(f'C{slot}.YF4')
    return tuple(names)


def _iter_occupied_slots(z30: Path):
    """Yield (canonical_png_rel, recipe_path) for occupied slots, checking canonical then legacy names."""
    for folder, stem in (('NP3', 'B'), ('LUT', 'LUT')):
        sub = z30 / folder
        if not sub.is_dir():
            continue
        for slot in range(1, 17):
            for name in _slot_recipe_candidates(folder, stem, slot):
                cand = sub / name
                if cand.is_file():
                    yield Path(folder) / f'{stem}{slot:02}.PNG', cand
                    break


def sidecars(z30):
    """Yield relative output paths and bytes for occupied canonical slots only."""
    z30 = Path(z30)
    for folder, stem in [('NP3', 'B'), ('LUT', 'LUT')]:
        for slot in range(1, 17):
            rel = Path(folder) / f'{stem}{slot:02}.YF4'
            if (z30 / rel).is_file():
                yield rel.with_suffix('.PNG'), render(z30 / rel)


def sync(z30):
    """Change only the PNGs for existing recipes, replacing each through a sibling temporary file."""
    z30 = Path(z30)
    pending = dict(sidecars(z30))
    if not pending:
        raise ValueError('No B01..16.YF4 or LUT01..16.YF4 under the selected Z30 folder')
    changed = []
    for rel, data in pending.items():
        path = z30 / rel
        if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
            continue
        write_png(path, data)
        changed.append(rel)
    return changed


def backfill_missing(z30: Path) -> list[Path]:
    """Generate missing canonical PNGs for existing supported recipes under Z30 (including legacy names).

    Empty cards, missing subdirectories, existing PNGs and unsupported legacy recipe formats are skipped.
    Real I/O errors (such as disk full or permission denied) propagate to the caller.
    """
    z30 = Path(z30)
    if not z30.is_dir():
        return []
    created = []
    for png_rel, recipe_path in _iter_occupied_slots(z30):
        png_path = z30 / png_rel
        if png_path.is_file() and 57 < png_path.stat().st_size < PNG_CAPACITY:
            continue
        try:
            data = render(recipe_path)
        except ValueError:
            # Older 512-byte or non-RGB65 recipe on an existing card: leave camera on built-in flower fallback.
            continue
        write_png(png_path, data)
        created.append(png_rel)
    return created


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='Update only the five-tile flower PNGs. Never writes WL.PATCH or YF4.')
    parser.add_argument('z30', type=Path, help='Z30 directory containing NP3 and LUT subdirectories')
    args = parser.parse_args()
    try:
        print(f'Updated {len(sync(args.z30))} preview(s)')
    except (ValueError, OSError) as error:
        parser.error(str(error))
