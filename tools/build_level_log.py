# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the level-log research kit: an EG with the SD module host and the IMU-task hook,
plus Z30/CORE.ZMOD from research/level/modules/level_log (needs arm-none-eabi-gcc).

The EG is `full` without gyro-evr and af-tracker (both own the IMU hook) plus
module-host and imu-hook, the same EG as build_af_log.py's default. Read only:
see research/level/modules/level_log/level_log.c and docs/level-type-a-research.md.

Usage: build_level_log.py --source Z_30_0120.bin --output OUTDIR
Writes OUTDIR/EG209020.BIN, OUTDIR/EG209020.json and OUTDIR/Z30/CORE.ZMOD.
"""
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--no-zmod', action='store_true', help='EG only (no C compiler needed)')
    a = p.parse_args()
    from z30_extensions.container import extract_eg, CONTAINER_SHA256
    from z30_extensions.build import build, resolve_presets
    _, features = resolve_presets('full')
    research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
    image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True)
    report['container_sha256'] = CONTAINER_SHA256
    report['research'] = 'level-log: stock virtual horizon angle search (research/level/modules/level_log)'
    a.output.mkdir(parents=True, exist_ok=True)
    eg, meta = a.output / 'EG209020.BIN', a.output / 'EG209020.json'
    if eg.exists() or meta.exists():
        sys.exit(f'{eg} or {meta} exists; refusing to overwrite')
    meta.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    eg.write_bytes(image)
    print(f'Built {eg}: {report["sha256"]}')
    if a.no_zmod:
        return
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / 'level_log.bin'
        subprocess.run(['sh', str(ROOT / 'research' / 'level' / 'modules' / 'level_log' / 'build.sh'), str(raw)], check=True)
        (a.output / 'Z30').mkdir(exist_ok=True)
        subprocess.run([sys.executable, str(ROOT / 'tools' / 'prepare_module.py'), '--code', str(raw),
                        '--output', str(a.output / 'Z30' / 'CORE.ZMOD')], check=True)


if __name__ == '__main__':
    main()
