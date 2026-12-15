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
    p.add_argument('--preset', nargs='*', default=['full'])
    p.add_argument('--menu-tab', action='store_true', default=True)
    p.add_argument('--no-menu-tab', action='store_false', dest='menu_tab')
    p.add_argument('--ptp-xfer', action='store_true')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.build import resolve_presets
    from z30_extensions.container import extract_eg

    patch_path = a.output / 'Z30' / 'WL.PATCH'
    loader_path = a.output / 'Z30' / 'WL-LOADER.JSON'
    info_path = a.output / 'oversampled-1080p.json'
    for path in (patch_path, info_path):
        if path.exists() and not a.force:
            sys.exit(f'Refusing to overwrite {path} (pass --force)')
    stock = extract_eg(a.source.read_bytes())
    if a.resident_dir:
        resident = card.load_resident(a.resident_dir / card.RESIDENT_NAME, a.resident_dir / card.REPORT_NAME)
    else:
        resident = card.build_resident(stock)
    selected, features = resolve_presets(a.preset)
    preset = selected[0] if len(selected) == 1 else selected
    tag = card.default_build_tag()
    patch, report = card.build_card(stock, preset, resident, menu_tab=a.menu_tab, build_tag=tag,
                                    ptp_xfer=a.ptp_xfer, oversampled_1080p=True)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    info = dict(report['features']['oversampled_1080p'],
                presets=selected, features=features, resident_id=hex(resident.identity),
                patch_bytes=len(blob), **report['card'])
    info_path.write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print(f'Built {patch_path}: {len(blob)} bytes, resident id {resident.identity:#010x}')
    print(f'Report -> {info_path}')


if __name__ == '__main__':
    main()
