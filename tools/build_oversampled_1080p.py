# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a research WL.PATCH: full (or given presets) + Route A oversampled 1080p (Issue #63).

Keeps the stock 4K 24/25/30p sensor readout (type 6: 5600x3174) and frontend
RAWRS (4000x2268) intact while switching backend YUV output, H.264 encoder,
mode table selection, and MP4/MOV metadata to 1920x1080 when 4K 24/25/30p is
selected in the camera menu.

Usage:
  python tools/build_oversampled_1080p.py --source Z_30_0120.bin --output output/oversampled-1080p-a1
  -> output/oversampled-1080p-a1/Z30/WL.PATCH and oversampled-1080p.json
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path)
    p.add_argument('--expect-id', type=lambda v: int(v, 0), help='resident loader id on the camera')
    p.add_argument('--preset', nargs='*')
    trial = p.add_mutually_exclusive_group()
    trial.add_argument('--diagnostic', action='store_true',
                       help='A3 for offline reproduction only. Hung while recording 4K.')
    trial.add_argument('--observe-stock', action='store_true',
                       help='B2: observe stock recording without changing geometry or encoding')
    trial.add_argument('--stock-paths', action='store_true',
                       help='B3: stock sensor, intermediate, job classes and encoder settings')
    trial.add_argument('--square-tiles', action='store_true',
                       help='A4 for offline reproduction only. Recording interrupted, then hung.')
    trial.add_argument('--half-observe', action='store_true',
                       help='D0: 4K clips stay 4K, the stock half-size copy is also written and logged')
    trial.add_argument('--half-probe', action='store_true',
                       help='D0b: also copies it into the recording frame; the clip stays 4K, its upper part is garbage')
    trial.add_argument('--half-copy', action='store_true',
                       help='D1: 4K selection records the stock half-size copy as 1920x1080')
    p.add_argument('--menu-tab', action='store_true', default=True)
    p.add_argument('--no-menu-tab', action='store_false', dest='menu_tab')
    p.add_argument('--ptp-xfer', action='store_true')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.build import resolve_presets
    from z30_extensions.container import extract_eg

    patch_path = a.output / 'Z30' / 'WL.PATCH'
    observer = a.observe_stock or a.stock_paths
    half = a.half_observe or a.half_probe or a.half_copy
    standalone = a.diagnostic or observer or a.square_tiles or half
    if standalone and (a.preset is not None or a.ptp_xfer or not (a.resident_dir or a.expect_id is not None)):
        p.error('Standalone trials require --resident-dir or --expect-id and exclude --preset and --ptp-xfer')
    info_path = a.output / 'oversampled-1080p.json'
    for path in (patch_path, info_path):
        if path.exists() and not a.force:
            sys.exit(f'Refusing to overwrite {path} (pass --force)')
    stock = extract_eg(a.source.read_bytes())
    if a.resident_dir:
        resident = card.load_resident(a.resident_dir / card.RESIDENT_NAME, a.resident_dir / card.REPORT_NAME)
    else:
        resident = card.build_resident(stock)
    if a.expect_id is not None and resident.identity != a.expect_id:
        sys.exit(f'Resident id is {resident.identity:#010x}, not {a.expect_id:#010x}')
    if standalone:
        from build_cmos_window_card import resident_ptp_hook
        from z30_extensions.features.card import ready_banner
        from z30_extensions.features.research import oversampled_1080p, oversampled_copy, ptp_read

        def install(plan):
            if a.stock_paths:
                import stock_video_paths
                stock_video_paths.add(plan)
            elif a.observe_stock:
                oversampled_1080p.observe_stock(plan)
            elif half:
                oversampled_copy.add(plan, copy=not a.half_observe, encode=a.half_copy)
            else:
                oversampled_1080p.add(plan, diagnostic=True, square_tiles=a.square_tiles)
            ptp_read.add(plan, fallback=resident_ptp_hook(resident))
            ready_banner.add(plan, 1)

        if half:
            name = 'oversampled-' + ('d1' if a.half_copy else 'd0b' if a.half_probe else 'd0')
        elif observer:
            name = 'stock-b3' if a.stock_paths else 'stock-b2'
        else:
            name = 'oversampled-a4' if a.square_tiles else 'oversampled-a3'
        patch, details = card.link_standalone(stock, resident, install, name=name, init_count=1)
        selected, features = [], list(details)
        report = dict(features=details, card=dict(edits=len(patch.edits), tail_bytes=len(patch.tail)))
    else:
        selected, features = resolve_presets(['full'] if a.preset is None else a.preset)
        preset = selected[0] if len(selected) == 1 else selected
        tag = card.default_build_tag()
        patch, report = card.build_card(stock, preset, resident, menu_tab=a.menu_tab, build_tag=tag,
                                        ptp_xfer=a.ptp_xfer, oversampled_1080p=True)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    info = dict(report['features']['stock_video_trace' if observer else 'oversampled_1080p'],
                presets=selected, features=features, resident_id=hex(resident.identity),
                patch_bytes=len(blob), **report['card'])
    info_path.write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print(f'Built {patch_path}: {len(blob)} bytes, resident id {resident.identity:#010x}')
    print(f'Report -> {info_path}')


if __name__ == '__main__':
    main()
