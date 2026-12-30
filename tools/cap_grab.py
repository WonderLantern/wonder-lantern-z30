# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Grab and average frames from a USB HDMI capture card via ffmpeg DirectShow.

Usage:
  python tools/cap_grab.py list
  python tools/cap_grab.py grab --device "USB Video" --out build/isp-cal/captures/OFF --count 8
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import lv_chart_sample as cs  # noqa: E402


def cmd_list(_a):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'],
                       capture_output=True, text=True)
    for line in (r.stderr or '').splitlines():
        if '"' in line and ('(video)' in line or '(none)' in line or 'Alternative name' in line):
            print(line)


def cmd_grab(a):
    a.out.mkdir(parents=True, exist_ok=True)
    # Discard a few warm-up frames, then save `count` lossless PNG frames.
    skip = a.skip
    total_frames = skip + a.count
    pat = str(a.out / 'raw_%03d.png')
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'dshow']
    if a.size:
        cmd += ['-video_size', a.size]
    cmd += ['-i', f'video={a.device}', '-frames:v', str(total_frames), pat]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'ffmpeg failed ({r.returncode}):\n{r.stderr}')

    acc = None
    kept = []
    for i in range(1, total_frames + 1):
        fp = a.out / f'raw_{i:03d}.png'
        if i <= skip:
            fp.unlink(missing_ok=True)
            continue
        arr = np.asarray(Image.open(fp).convert('RGB'), dtype=np.float64)
        acc = arr if acc is None else (acc + arr)
        kept.append(fp)
    mean = np.clip(np.round(acc / len(kept)), 0, 255).astype(np.uint8)
    mean_path = a.out / 'mean.png'
    Image.fromarray(mean).save(mean_path)
    print(f'Saved {len(kept)} frames -> {mean_path} ({mean.shape[1]}x{mean.shape[0]})')

    if not a.no_sample:
        chart_meta = json.loads(a.chart.read_text())
        pil = Image.fromarray(mean)
        debug = pil.copy()
        patches, markers = cs.sample(mean.astype(np.float64), chart_meta, debug=debug)
        debug.save(a.out / 'debug.png')
        (a.out / 'patches.json').write_text(json.dumps(
            dict(image=str(mean_path), markers=[[round(x, 1), round(y, 1)] for x, y in markers], patches=patches),
            indent=1,
        ))
        print(f'Sampled {len(patches)} patches -> {a.out / "patches.json"} (markers: {[(round(x), round(y)) for x, y in markers]})')


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list')
    g = sub.add_parser('grab')
    g.add_argument('--device', required=True, help='DirectShow video device name')
    g.add_argument('--out', type=Path, required=True)
    g.add_argument('--count', type=int, default=8)
    g.add_argument('--skip', type=int, default=5, help='Warm-up frames to discard')
    g.add_argument('--size', default=None, help='Optional video_size, e.g. 1920x1080')
    g.add_argument('--chart', type=Path, default=cs.DEFAULT_CHART)
    g.add_argument('--no-sample', action='store_true')
    a = p.parse_args()
    dict(list=cmd_list, grab=cmd_grab)[a.cmd](a)


if __name__ == '__main__':
    main()
