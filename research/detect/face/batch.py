# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run a list of trainings, two at a time: python research/detect/face/batch.py LIST.txt

Each line: a name (the folder under runs/) and train.py's arguments. Finished names (result.json
present) are skipped, so an interrupted list can be started again.
"""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def one(line):
    name, *args = line.split()
    out = HERE / 'runs' / name
    result = out / 'result.json'
    if not result.exists():
        out.mkdir(parents=True, exist_ok=True)
        (out / 'log.jsonl').unlink(missing_ok=True)
        with (out / 'console.txt').open('w', encoding='utf-8') as f:
            code = subprocess.run([sys.executable, str(HERE / 'train.py'), '--out', str(out), *args], stdout=f,
                                  stderr=subprocess.STDOUT).returncode
        if code or not result.exists():
            return print(f'{name}: FAILED ({code}), see {out / "console.txt"}', flush=True)
    r = json.loads(result.read_text())
    last = [json.loads(row) for row in (out / 'log.jsonl').read_text().splitlines()]
    top = max((row for row in last if 'ap50' in row), key=lambda row: row['ap50'])
    print(f"{name:14} dev AP50 {r.get('best', r.get('ap50')):.4f} quantized {r['quantized']:.4f}  recall {top['recall']:.3f} "
          f"(20-40: {top['recall_20']:.3f}, 40-80: {top['recall_40']:.3f}, 80+: {top['recall_80']:.3f})  {' '.join(args)}", flush=True)


if __name__ == '__main__':
    lines = [t for t in Path(sys.argv[1]).read_text(encoding='utf-8').splitlines() if t.strip() and not t.startswith('#')]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, lines))
