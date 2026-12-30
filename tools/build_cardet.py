# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the on-camera car detector research patch: Z30/WL.PATCH for the resident card loader.

No flashing. Once loaded (about 3 s after power-on) the patch records the mailbox hook's CPU
context; from 30 s after load it runs the CPU car detector (research/detect/modules/cardet;
scalar soft-float, or NEON with --neon) on one in 60 of the stock detector's whole-frame
detections, synchronously in the sender's context, and logs timing, boxes and the input image.
Read the log over USB with tools/read_cardet.py. Remove the card file to go back.

The resident is rebuilt from --source unless --resident-dir names the build output of the
resident on the camera; --expect-id checks its id. Needs arm-none-eabi-gcc.

Usage:
  build_cardet.py --source Z_30_0120.bin --output OUTDIR [--expect-id 0xF9EB127C] [--model car_int8.bin]
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    from z30_extensions.features.research import cardet_card
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--model', type=Path, default=cardet_card.DEFAULT_MODEL, help='export_int8 v1 file (Z30D)')
    p.add_argument('--resident-dir', type=Path, help='build output of the resident EG on the camera')
    p.add_argument('--expect-id', type=lambda s: int(s, 0), help='fail unless the resident id is this')
    p.add_argument('--neon', action='store_true', help='NEON kernel (default: scalar, no VFP instructions)')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.container import extract_eg
    eg = extract_eg(a.source.read_bytes())
    if a.resident_dir:
        resident = card.load_resident(a.resident_dir / 'EG209020.BIN', a.resident_dir / 'EG209020.json')
    else:
        resident = card.build_resident(eg)
    if a.expect_id is not None and resident.identity != a.expect_id:
        sys.exit(f'Resident id {resident.identity:#010x} is not the expected {a.expect_id:#010x}')
    patch_path = a.output / 'Z30' / 'WL.PATCH'
    if patch_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {patch_path} (pass --force)')
    model = cardet_card.pack_model(a.model)
    patch, features = cardet_card.build_patch(eg, resident, model=model, neon=a.neon)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    report = dict(resident_id=hex(resident.identity), loader_version=resident.capabilities.get('loader_version'),
                  kernel='neon' if a.neon else 'scalar', model=str(a.model), model_sha256=hashlib.sha256(model).hexdigest(),
                  patch_sha256=hashlib.sha256(blob).hexdigest(), tail_bytes=len(patch.tail),
                  relocs=len(patch.relocs), edits=[e.name for e in patch.edits], init=patch.init,
                  features=features)
    (a.output / 'WL.PATCH.json').write_text(json.dumps(report, indent=2, default=str) + '\n', encoding='utf-8')
    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, {len(patch.relocs)} relocs, '
          f'{len(patch.edits)} edits (resident id {resident.identity:#010x}, loader v{report["loader_version"]})')
    print(f'SHA-256 {report["patch_sha256"]}')


if __name__ == '__main__':
    main()
