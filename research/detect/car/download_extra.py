# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Download extra car & natural-scene images for Teacher distillation:
  1. Stanford Cars (16,185 crisp car photos across 196 models, ~1.96 GB from AWS S3)
  2. PASCAL VOC 2012 trainval (17,125 diverse street/nature/indoor photos, ~2.00 GB)

Extracts into research/detect/car/data/extra/ and writes data/extra_unlabeled.jsonl
so distill_label.py automatically includes all ~33,300 extra images for distillation
while keeping val.jsonl completely separate and clean.

Usage:
  python research/detect/car/download_extra.py
"""
import argparse
import json
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / 'data'
IMG_EXTS = {'.jpg', '.jpeg', '.png'}

EXTRA_SOURCES = {
    'stanford_cars': (
        'stanford-cars.tgz',
        ['https://s3.amazonaws.com/fast-ai-imageclas/stanford-cars.tgz'],
        'r:gz',
    ),
    'voc12_trainval': (
        'VOCtrainval_11-May-2012.tar',
        [
            'https://pjreddie.com/media/files/VOCtrainval_11-May-2012.tar',
            'http://host.robots.ox.ac.uk/pascal/VOC/voc2012/VOCtrainval_11-May-2012.tar',
        ],
        'r:',
    ),
}


def download(url: str, dst: Path) -> None:
    tmp = dst.with_suffix(dst.suffix + '.part')
    for attempt in range(1, 8):
        existing = tmp.stat().st_size if tmp.exists() else 0
        headers = {'User-Agent': 'Mozilla/5.0'}
        if existing > 0:
            headers['Range'] = f'bytes={existing}-'
            print(f'[{dst.name}] Resuming from {existing / 1e6:.1f} MB (attempt {attempt}/7)', flush=True)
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
                last_bucket = done // (50 << 20)
                with open(tmp, mode) as out:
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        bucket = done // (50 << 20)
                        if bucket != last_bucket:
                            last_bucket = bucket
                            if total:
                                print(f'[{dst.name}] {done / 1e6:.1f} / {total / 1e6:.1f} MB ({100 * done / total:.1f}%)', flush=True)
                            else:
                                print(f'[{dst.name}] {done / 1e6:.1f} MB', flush=True)
                if total and done < total:
                    print(f'[{dst.name}] Truncated at {done / 1e6:.1f} / {total / 1e6:.1f} MB, retrying...', flush=True)
                    continue
                tmp.replace(dst)
                print(f'[{dst.name}] Done ({dst.stat().st_size / 1e6:.1f} MB)', flush=True)
                return
        except Exception as exc:
            print(f'[{dst.name}] Error on attempt {attempt}/7: {exc}', flush=True)
    raise RuntimeError(f'Failed to complete download of {dst.name} from {url}')


def fetch_and_extract(extra_dir: Path, key: str, keep_archives: bool) -> None:
    name, urls, mode = EXTRA_SOURCES[key]
    marker = extra_dir / f'.done_{key}'
    if marker.exists():
        print(f'[{key}] Already extracted', flush=True)
        return
    dst = extra_dir / name
    if not dst.exists() or dst.stat().st_size < 10_000_000:
        last_err = None
        for url in urls:
            try:
                download(url, dst)
                break
            except Exception as exc:
                print(f'[{key}] Failed {url}: {exc}', flush=True)
                last_err = exc
        else:
            raise RuntimeError(f'Failed to download {key}: {last_err}')

    print(f'[{key}] Extracting {dst.name}...', flush=True)
    target = extra_dir / key
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(dst, mode) as tf:
        members = [m for m in tf.getmembers() if m.isfile() and Path(m.name).suffix.lower() in IMG_EXTS]
        tf.extractall(target, members=members, filter='data')
    if not keep_archives:
        dst.unlink(missing_ok=True)
    marker.write_text('ok\n', encoding='utf-8')
    print(f'[{key}] Extracted {len(members)} images', flush=True)


def build_extra_manifest(data_dir: Path) -> None:
    extra_dir = data_dir / 'extra'
    rows = []
    for key in EXTRA_SOURCES:
        sub = extra_dir / key
        if not sub.exists():
            continue
        files = sorted(
            p for p in sub.rglob('*')
            if p.suffix.lower() in IMG_EXTS and not any('Segmentation' in part for part in p.parts)
        )
        print(f'Indexing {key}: {len(files)} images...', flush=True)
        for p in files:
            rel = p.relative_to(data_dir).as_posix()
            rows.append({'path': rel, 'source': key})
    out = data_dir / 'extra_unlabeled.jsonl'
    out.write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')
    print(f'Wrote {out}: {len(rows)} extra images ready for Teacher distillation', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', type=Path, default=DATA_DIR)
    ap.add_argument('--keep-archives', action='store_true')
    args = ap.parse_args()
    extra_dir = args.data_dir / 'extra'
    extra_dir.mkdir(parents=True, exist_ok=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(fetch_and_extract, extra_dir, k, args.keep_archives) for k in EXTRA_SOURCES]
        for f in futs:
            f.result()

    build_extra_manifest(args.data_dir)


if __name__ == '__main__':
    main()
