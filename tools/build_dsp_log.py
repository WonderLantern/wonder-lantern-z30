# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the DSP mailbox log research kit (needs arm-none-eabi-gcc).

--card (recommended): Z30/WL.PATCH for the resident card loader on the camera.
  No flashing: the patch hooks the coprocessor mailbox, starts logging when it is
  loaded (about 3 s after power-on) and serves the log over USB / Wi-Fi PTP
  (read it with tools/read_dsp_log.py). Remove the card file to go back.
  The resident is rebuilt from --source unless --resident-dir names the build
  output of the resident on the camera; --expect-id checks its id.

Without --card: a flash EG (`full` without nef-menu, plus the SD module host
  and dsp-hook) and the SD module Z30/CORE.ZMOD (Run starts, Run saves
  A:\\Z30\\DSnnnnnn.BIN).

See docs/subject-detect-research.md.

Usage:
  build_dsp_log.py --card --source Z_30_0120.bin --output OUTDIR [--expect-id 0xF9EB127C]
  build_dsp_log.py --card --ring --source Z_30_0120.bin --resident-dir KIT --output OUTDIR   (screen_test.py)
  build_dsp_log.py --card --inject --source Z_30_0120.bin --resident-dir KIT --output OUTDIR   (inject_test.py)
    ... --inject --model research/detect/face/runs/RUN ...   (fusion.py)
  build_dsp_log.py --source Z_30_0120.bin --output OUTDIR
"""
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def research_features():
    from z30_extensions.build import resolve_presets
    _, features = resolve_presets('full')
    return [f for f in features if f != 'nef-menu']


def build_card(a):
    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import dsp_inject, dsp_log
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
    model = [(a.model / name).read_bytes() for name in ('face.qnn', 'fusion.bin') + ('chooser.bin',) * a.chooser] if a.model else ()
    eye = a.eye.read_bytes() if a.eye else None
    patch, features = dsp_inject.build_patch(eg, resident, model, a.add, eye=eye) if a.inject else dsp_log.build_patch(eg, resident, dsp_log.logger_blob(*(dsp_log.RING if a.ring else ())))
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    report = dict(resident_id=hex(resident.identity), loader_version=resident.capabilities.get('loader_version'),
                  tail_bytes=len(patch.tail), relocs=len(patch.relocs), edits=[e.name for e in patch.edits],
                  init=patch.init, features=features)
    (a.output / 'WL.PATCH.json').write_text(json.dumps(report, indent=2, default=str) + '\n', encoding='utf-8')
    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, {len(patch.relocs)} relocs, '
          f'{len(patch.edits)} edits (resident id {resident.identity:#010x}, loader v{report["loader_version"]})')


def build_flash(a):
    from z30_extensions.container import extract_eg, CONTAINER_SHA256
    from z30_extensions.build import build
    image, report = build(extract_eg(a.source.read_bytes()), research_features(), module_host=True, dsp_hook=True)
    report['container_sha256'] = CONTAINER_SHA256
    report['research'] = 'dsp-log: read-only coprocessor mailbox log (research/detect/modules/dsp_log)'
    a.output.mkdir(parents=True, exist_ok=True)
    eg, meta = a.output / 'EG209020.BIN', a.output / 'EG209020.json'
    if (eg.exists() or meta.exists()) and not a.force:
        sys.exit(f'{eg} or {meta} exists; refusing to overwrite')
    meta.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    eg.write_bytes(image)
    print(f'Built {eg}: {report["sha256"]}')
    if a.no_zmod:
        return
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / 'dsp_log.bin'
        subprocess.run(['sh', str(ROOT / 'research' / 'detect' / 'modules' / 'dsp_log' / 'build.sh'), str(raw)], check=True)
        (a.output / 'Z30').mkdir(exist_ok=True)
        zmod = a.output / 'Z30' / 'CORE.ZMOD'
        if zmod.exists() and a.force:
            zmod.unlink()
        subprocess.run([sys.executable, str(ROOT / 'tools' / 'prepare_module.py'), '--code', str(raw),
                        '--output', str(zmod)], check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--card', action='store_true', help='WL.PATCH for the resident card loader (no flashing)')
    p.add_argument('--resident-dir', type=Path, help='build output of the resident EG on the camera')
    p.add_argument('--expect-id', type=lambda s: int(s, 0), help='fail unless the resident id is this')
    p.add_argument('--no-zmod', action='store_true', help='flash build: EG only')
    p.add_argument('--ring', action='store_true', help='card patch: keep the newest frames (read_dsp_log.py --follow)')
    p.add_argument('--inject', action='store_true', help='card patch: test pictures instead of the log (inject_test.py)')
    p.add_argument('--add', action='store_true', help='with --model: our detector adds its faces from power-on, not only once fusion.py says so')
    p.add_argument('--chooser', action='store_true', help='with --model: a second look at small faces (its chooser.bin, made by chooser.py)')
    p.add_argument('--model', type=Path, help='with --inject: a folder under research/detect/face/runs whose detector is to work beside the stock one (fusion.py)')
    p.add_argument('--eye', type=Path, help='with --model: optional eye.qnn (EyeNet 48x48 eye refiner)')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()
    if a.model and not a.inject:
        p.error('--model goes with --inject')
    if (a.add or a.chooser or a.eye) and not a.model:
        p.error('--add, --chooser and --eye go with --model')
    (build_card if a.card else build_flash)(a)


if __name__ == '__main__':
    main()
