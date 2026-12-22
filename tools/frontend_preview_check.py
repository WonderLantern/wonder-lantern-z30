# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""How close is the page's JS effect preview to the table the camera applies?

The page preview (page.html pvApply) interpolates the .cube nodes directly in RGB; the
camera applies the generated 64 MiB DLTP table (the look resampled to 65^3 and quantized
to YCbCr). This tool measures per-pixel CIE dE2000 of the JS preview against that exact
table, plus the LUT's own effect (source vs table) as the scale reference.

  # one JSON per sample from the page (see frontend/tools/preview-fidelity.mjs):
  python tools/frontend_preview_check.py --sample-json "$TEMP/wlz-fidelity/flower-film-look.json" --preset film-look

Modes:
  --sample-json PATH --preset ID   the per-pixel comparison described above
  --emit-grid --preset ID          print {"ok":true,"size":N,"grid_b64":...} of the host
                                   preview grid (lut_preview.cube_grid, what gui.py's
                                   preview_lut serves the page) for preview-fidelity.mjs

The generated .YF4 table is cached in %TEMP%/wlz-fidelity/ — intermediate products stay
out of the repository.
"""
import argparse
import base64
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from z30_extensions.host import builtin_luts, lut_preview  # noqa: E402
from z30_extensions.host import photo_lut as hl  # noqa: E402
import eval_lut_preview as ev  # noqa: E402
import lv_preview_check as lv  # noqa: E402


def emit_grid(preset):
    """The host preview grid for PRESET, as the page's preview_lut serves it."""
    size, grid = lut_preview.cube_grid(builtin_luts.read_preset_cube_text(preset))
    print(json.dumps(dict(ok=True, preset=preset, size=size,
                          grid_b64=base64.b64encode(grid).decode('ascii'))))


def ensure_table(preset):
    """Path of the DLTP table for PRESET, built through the normal tabling pipeline."""
    table = Path(tempfile.gettempdir()) / 'wlz-fidelity' / f'{preset}.YF4'
    if not table.exists():
        table.parent.mkdir(parents=True, exist_ok=True)
        hl.build_dltp_from_cube_text(builtin_luts.read_preset_cube_text(preset), table, title=preset)
    return table


def check(sample_json, preset):
    """Per-pixel dE2000 of the JSON's JS preview against the preset's exact table."""
    data = json.loads(Path(sample_json).read_text())
    before = np.array(data['before'], np.float64).reshape(-1, 3)
    after = np.array(data['after'], np.float64).reshape(-1, 3)
    table = ensure_table(preset)
    ideal = lv.apply_yf4(table, before)
    lab = lambda rgb: ev.srgb_to_lab(np.asarray(rgb) / 255.0)
    de_preview = ev.delta_e2000(lab(ideal), lab(after))
    de_effect = ev.delta_e2000(lab(before), lab(ideal))
    print(f'{Path(sample_json).name}  {data["width"]}x{data["height"]}  {len(before)} px  preset {preset}')
    print(f'preview error (JS preview vs table): {lv.stats(de_preview)}')
    print(f'LUT effect    (source vs table):    {lv.stats(de_effect)}')


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument('--sample-json', type=Path, help='the JSON written by frontend/tools/preview-fidelity.mjs')
    p.add_argument('--emit-grid', action='store_true', help='print the host preview grid and exit')
    p.add_argument('--preset', required=True, help='built-in LUT preset id (e.g. film-look)')
    a = p.parse_args()
    if a.emit_grid:
        emit_grid(a.preset)
    elif a.sample_json:
        check(a.sample_json, a.preset)
    else:
        p.error('one of --emit-grid or --sample-json is required')


if __name__ == '__main__':
    main()
