# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Colour grids for the builder window's effect preview (sample photos before / after a LUT).

A grid is SIZE^3 RGB bytes over full-range sRGB, red fastest (the .cube order). It is the look
itself, not the camera's quantized table: the .cube nodes, or the white-box engine's output for
an .NP3, which the 1 KiB file written for the camera approximates.
"""
from pathlib import Path

NP3_GRID = 33


def _pack(values):
    import numpy as np
    return np.floor(np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8).tobytes()


def cube_grid(text):
    """(size, bytes) of a .cube document."""
    from . import photo_lut
    size, rows = photo_lut.parse_cube_text(text)
    return size, _pack(rows)


def file_grid(path):
    """(size, bytes) of a .cube or Flexible Color .NP3 file; ValueError if unsupported."""
    path = Path(path)
    if path.suffix.lower() == '.np3':
        from .cloud_np3 import service
        return NP3_GRID, _pack(service.render_np3_grid(path, NP3_GRID))
    return cube_grid(path.read_text(encoding='utf-8-sig'))
