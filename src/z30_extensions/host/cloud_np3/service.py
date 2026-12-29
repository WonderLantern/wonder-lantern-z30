# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
# Copyright (c) 2026 Mikuder
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# From Miku-Z/z30-direct-isp-tool (see licenses/Z30-Direct-ISP-Tool-MIT.txt).
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cloud Color (.NP3 -> 1 KiB Direct-ISP .YF4) conversion with the white-box Flexible Color engine."""
import hashlib
import os
import struct
import time
from pathlib import Path

NP3_SLOTS = 16
WHITEBOX_ASSETS = Path(__file__).resolve().parent / 'assets' / 'kaiji_fc_assets.npz'


def unsupported_reason(recipe) -> str:
    """Why the white-box engine cannot convert RECIPE (np3.read_np3), or '' when it can."""
    from . import whitebox_compiler
    if whitebox_compiler.can_compile_whitebox(recipe):
        return ''
    if recipe.get('version') != '0310' or recipe.get('internal_base') != 0x20:
        return (f"Only Flexible Color (0310) recipes are supported; this one is "
                f"{recipe.get('version')} {recipe.get('base_name')}")
    return 'Flexible Color recipes with the legacy Hue slider changed are not supported'


def read_supported_np3(np3_path):
    """Return the recipe of a Flexible Color .NP3 the engine can evaluate; ValueError if it cannot."""
    from .. import np3
    recipe = np3.read_np3(np3_path)
    reason = unsupported_reason(recipe)
    if reason:
        raise ValueError(reason)
    if recipe['tone_curve'] is not None:
        from . import whitebox_fc
        head = whitebox_fc.parse_np3_records(Path(np3_path).read_bytes())[np3.TAG_CURVE]
        # Bytes 2-3 are the curve's input range, byte 8 its control point count. The engine evaluates
        # the control points, not the 257 stored samples.
        if head[3] <= head[2] or head[8] < 2:
            raise ValueError('The tone curve in this recipe has no control points; save it again in NX Studio')
    return recipe


def render_np3_grid(np3_path, size=33):
    """The look of a Flexible Color .NP3 as a (size, size, size, 3) RGB grid indexed [b, g, r], 0..1.

    This is what compile_np3 fits the camera's tables to, without the fit (about 6 s)."""
    import numpy as np
    from . import whitebox_compiler, whitebox_fc
    read_supported_np3(np3_path)
    evaluate = whitebox_compiler.WhiteboxDirectEvaluator(np3_path, assets=whitebox_fc.load_assets(WHITEBOX_ASSETS))
    axis = np.linspace(0.0, 1.0, size)
    b, g, r = np.meshgrid(axis, axis, axis, indexing='ij')
    return evaluate(np.stack((r, g, b), axis=-1))


def compile_np3(np3_path):
    """Return (recipe, (MP01, HS01, RG01)) for a Flexible Color .NP3; ValueError if unsupported."""
    from . import whitebox_compiler
    recipe = read_supported_np3(np3_path)
    return recipe, whitebox_compiler.compile_np3_whitebox_to_isp(np3_path, asset_path=WHITEBOX_ASSETS)


def _clean_title(title, fallback='CloudNP3') -> str:
    raw = str(title or '').strip()
    clean = ''.join(ch for ch in raw if 32 <= ord(ch) <= 126).strip()
    if not clean and fallback and fallback != title:
        clean = ''.join(ch for ch in str(fallback).strip() if 32 <= ord(ch) <= 126).strip()
    return (clean or 'CloudNP3')[:31]


def _pack_rgb65_yf4(mipu, hs01, rg01, title) -> bytes:
    from . import compiler
    mipu = dict(mipu, flags=int(mipu['flags']) | compiler.MIPU_FLAG_DIRECT_ISP | compiler.MIPU_FLAG_RGB65)
    mipu_blob = compiler.pack_mipu_block(mipu)
    hs_blob = compiler.pack_hs01_block(hs01)
    rg_blob = compiler.pack_rg01_block(rg01)
    digest = hashlib.sha256(mipu_blob + hs_blob + rg_blob).digest()
    label = title.encode('ascii', 'replace')[:31].ljust(32, b'\0')
    header = bytearray(compiler.RGB65_FILE_BYTES)
    struct.pack_into('<4I', header, 0, compiler.YF4_MAGIC, 1, compiler.YF4_HEADER_BYTES, 0)
    header[16:48] = digest
    header[48:80] = label
    header[compiler.MIPU_BLOCK_OFFSET:compiler.MIPU_BLOCK_OFFSET + compiler.MIPU_BLOCK_BYTES] = mipu_blob
    header[compiler.HSL_BLOCK_OFFSET:compiler.HSL_BLOCK_OFFSET + compiler.HSL_BLOCK_BYTES] = hs_blob
    header[compiler.YF4_HEADER_BYTES:compiler.YF4_HEADER_BYTES + compiler.RGB65_BLOCK_BYTES] = rg_blob
    return bytes(header)


def convert_np3_to_yf4(np3_path, out_path, title='') -> dict:
    """Convert a Flexible Color .NP3 into a 1,024-byte Direct-ISP RGB65 .YF4 file."""
    from . import compiler
    started = time.time()
    np3_path = Path(np3_path)
    out_path = Path(out_path)
    recipe, (mipu, hs01, rg01) = compile_np3(np3_path)
    fallback_name = recipe.get('name') or np3_path.stem
    clean_title = _clean_title((title or '').strip() or fallback_name, fallback=fallback_name)
    blob = _pack_rgb65_yf4(mipu, hs01, rg01, clean_title)
    if len(blob) != compiler.RGB65_FILE_BYTES:
        raise ValueError(f'Compiled .YF4 has {len(blob)} bytes, expected {compiler.RGB65_FILE_BYTES}')

    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + '.part')
    try:
        part.write_bytes(blob)
        if part.stat().st_size != compiler.RGB65_FILE_BYTES:
            raise ValueError(f'Written .YF4 is {part.stat().st_size} bytes, expected {compiler.RGB65_FILE_BYTES}')
        os.replace(part, out_path)
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise
    elapsed = time.time() - started
    return dict(
        bytes=len(blob),
        title=clean_title,
        elapsed_s=round(elapsed, 2),
        file=str(out_path),
    )
