# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Expand the Z30 car distillation pool to ~205,000 real-world images.

Adds:
  - COCO 2017 train2017 (118,287 images, ~19.3 GB)
  - COCO 2017 test2017  ( 40,670 images,  ~6.6 GB)
Combined with existing COCO val2017 + VOC 2007 + VOC 2012 + Stanford Cars (45,848 images):
  -> ~204,805 total training images (val.jsonl stays 100% untouched GT!)

Features HTTP Range resume, Content-Length verification, and automatic backoff retry.
Rebuilds data/extra_unlabeled.jsonl so distill_label.py incrementally labels only the new
images without repeating the 45,848 already in distill_train.jsonl.

Usage:
  python research/detect/car/download_200k.py
"""
import argparse
import json
import time
import urllib.request
import zipfile
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / 'data'
IMG_EXTS = {'.jpg', '.jpeg', '.png'}

COCO_BIG = [
    ('coco_train2017', 'train2017.zip', 'http://images.cocodataset.org/zips/train2017.zip'),
    ('coco_test2017', 'test2017.zip', 'http://images.cocodataset.org/zips/test2017.zip'),
]


def download_resumable(url: str, dst: Path) -> None:
    tmp = dst.with_suffix(dst.suffix + '.part')
    for attempt in range(1, 25):
        existing = tmp.stat().st_size if tmp.exists() else 0
        headers = {'User-Agent': 'Mozilla/5.0'}
        if existing > 0:
            headers['Range'] = f'bytes={existing}-'
            print(f'[{dst.name}] Resuming from {existing / 1e6:.1f} MB (attempt {attempt}/24)', flush=True)
        else:
            print(f'[{dst.name}] Downloading {url}', flush=True)
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                status = getattr(resp, 'status', 200)
                cl = int(resp.headers.get('Content-Length') or 0)
                if status == 206 and existing > 0:
                    total = existing + cl if cl else 0
                    mode = 'ab'
                    done = existing
                else:
                    total = cl
                    mode = 'wb'
                    done = 0
                last_bucket = done // (100 << 20)
                t0 = time.time()
                start_done = done
                with open(tmp, mode) as out:
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        bucket = done // (100 << 20)
                        if bucket != last_bucket:
                            last_bucket = bucket
                            dt = max(time.time() - t0, 1e-3)
                            spd = (done - start_done) / dt / 1e6
                            if total:
                                print(f'[{dst.name}] {done / 1e6:.0f} / {total / 1e6:.0f} MB '
                                      f'({100 * done / total:.1f}%) @ {spd:.1f} MB/s', flush=True)
                            else:
                                print(f'[{dst.name}] {done / 1e6:.0f} MB @ {spd:.1f} MB/s', flush=True)
                if total and done < total:
                    print(f'[{dst.name}] Truncated at {done / 1e6:.1f} / {total / 1e6:.1f} MB, retrying...', flush=True)
                    time.sleep(3)
                    continue
                tmp.replace(dst)
                print(f'[{dst.name}] Completed ({dst.stat().st_size / 1e6:.1f} MB)', flush=True)
                return
        except Exception as exc:
            wait = min(30, 3 * attempt)
            print(f'[{dst.name}] Error ({exc}); retrying in {wait}s...', flush=True)
            time.sleep(wait)
    raise RuntimeError(f'Failed to download {dst.name}')


def rebuild_extra_manifest(data_dir: Path) -> None:
    extra_dir = data_dir / 'extra'
    rows = []
    for sub in sorted(p for p in extra_dir.iterdir() if p.is_dir()):
        files = sorted(
            p for p in sub.rglob('*')
            if p.suffix.lower() in IMG_EXTS and not any('Segmentation' in part for part in p.parts)
        )
        print(f'Indexed {sub.name}: {len(files):,} images', flush=True)
        for p in files:
            rows.append({'path': p.relative_to(data_dir).as_posix(), 'source': sub.name})
    out = data_dir / 'extra_unlabeled.jsonl'
    out.write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')
    print(f'Wrote {out}: {len(rows):,} total extra images', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', type=Path, default=DATA_DIR)
    ap.add_argument('--keep-archives', action='store_true')
    args = ap.parse_args()
    extra_dir = args.data_dir / 'extra'
    extra_dir.mkdir(parents=True, exist_ok=True)

    for key, fname, url in COCO_BIG:
        marker = extra_dir / f'.done_{key}'
        if marker.exists():
            print(f'[{key}] Already extracted', flush=True)
            continue
        zpath = extra_dir / fname
        if not zpath.exists() or zpath.stat().st_size < 100_000_000:
            download_resumable(url, zpath)
        print(f'[{key}] Extracting {fname}...', flush=True)
        target = extra_dir / key
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath, 'r') as zf:
            zf.extractall(target)
        if not args.keep_archives:
            zpath.unlink(missing_ok=True)
        marker.write_text('ok\n', encoding='utf-8')
        print(f'[{key}] Extraction complete', flush=True)

    rebuild_extra_manifest(args.data_dir)


if __name__ == '__main__':
    main()
