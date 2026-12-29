# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Download and prepare COCO 2017 val + PASCAL VOC 2007 datasets for Z30 car detector.

Creates:
  research/detect/car/data/
    val2017/            (5,000 COCO val2017 images: ~535 car + ~4,465 negatives)
    annotations/        (instances_val2017.json)
    VOCdevkit/VOC2007/  (9,963 VOC 2007 images: ~1,434 car + ~8,529 negatives)
    train.jsonl         (VOC2007 trainval + VOC2007 test + 80% COCO val2017)
    val.jsonl           (20% COCO val2017 + 15% VOC2007 test, clean real-world val)

Usage:
  python research/detect/car/download_data.py
"""
import argparse
import json
import tarfile
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / 'data'

SOURCES = {
    'coco_val': (
        'val2017.zip',
        ['http://images.cocodataset.org/zips/val2017.zip'],
    ),
    'coco_ann': (
        'annotations_trainval2017.zip',
        ['http://images.cocodataset.org/annotations/annotations_trainval2017.zip'],
    ),
    'voc07_trainval': (
        'VOCtrainval_06-Nov-2007.tar',
        [
            'https://pjreddie.com/media/files/VOCtrainval_06-Nov-2007.tar',
            'http://host.robots.ox.ac.uk/pascal/VOC/voc2007/VOCtrainval_06-Nov-2007.tar',
            'https://huggingface.co/datasets/Mercity/pascal-voc-2007/resolve/main/VOCtrainval_06-Nov-2007.tar',
        ],
    ),
    'voc07_test': (
        'VOCtest_06-Nov-2007.tar',
        [
            'https://pjreddie.com/media/files/VOCtest_06-Nov-2007.tar',
            'http://host.robots.ox.ac.uk/pascal/VOC/voc2007/VOCtest_06-Nov-2007.tar',
            'https://huggingface.co/datasets/Mercity/pascal-voc-2007/resolve/main/VOCtest_06-Nov-2007.tar',
        ],
    ),
}


def download(url: str, dst: Path) -> None:
    tmp = dst.with_suffix(dst.suffix + '.part')
    for attempt in range(1, 6):
        existing = tmp.stat().st_size if tmp.exists() else 0
        headers = {'User-Agent': 'Mozilla/5.0'}
        if existing > 0:
            headers['Range'] = f'bytes={existing}-'
            print(f'Resuming {dst.name} from {existing / 1e6:.1f} MB (attempt {attempt}/5)', flush=True)
        else:
            print(f'Downloading {url} -> {dst.name}', flush=True)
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
                last_mb = done // (20 << 20)
                with open(tmp, mode) as out:
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        mb = done // (20 << 20)
                        if mb != last_mb:
                            last_mb = mb
                            if total:
                                print(f'  {done / 1e6:.1f} / {total / 1e6:.1f} MB ({100 * done / total:.1f}%)', flush=True)
                            else:
                                print(f'  {done / 1e6:.1f} MB', flush=True)
                if total and done < total:
                    print(f'  Truncated at {done / 1e6:.1f} / {total / 1e6:.1f} MB, retrying...', flush=True)
                    continue
                tmp.replace(dst)
                print(f'Saved {dst.name} ({dst.stat().st_size / 1e6:.1f} MB)', flush=True)
                return
        except Exception as exc:
            print(f'  Error on attempt {attempt}/5: {exc}', flush=True)
            time.sleep(3 * attempt)
    raise RuntimeError(f'Failed to complete download of {dst.name} from {url}')


def ensure_file(data_dir: Path, key: str) -> Path:
    name, urls = SOURCES[key]
    dst = data_dir / name
    if dst.exists() and dst.stat().st_size > 1_000_000:
        print(f'Already downloaded: {dst.name}', flush=True)
        return dst
    last_err = None
    for url in urls:
        try:
            download(url, dst)
            return dst
        except Exception as exc:
            print(f'  Failed {url}: {exc}', flush=True)
            last_err = exc
    raise RuntimeError(f'Could not download {name}: {last_err}')


def extract_all(data_dir: Path, keep_archives: bool = False) -> None:
    coco_val_dir = data_dir / 'val2017'
    if not coco_val_dir.exists() or len(list(coco_val_dir.glob('*.jpg'))) < 4000:
        zpath = ensure_file(data_dir, 'coco_val')
        print(f'Extracting {zpath.name}...', flush=True)
        with zipfile.ZipFile(zpath, 'r') as zf:
            zf.extractall(data_dir)
        if not keep_archives:
            zpath.unlink(missing_ok=True)
    else:
        print('COCO val2017 already extracted', flush=True)

    ann_file = data_dir / 'annotations' / 'instances_val2017.json'
    if not ann_file.exists():
        zpath = ensure_file(data_dir, 'coco_ann')
        print(f'Extracting instances_val2017.json from {zpath.name}...', flush=True)
        with zipfile.ZipFile(zpath, 'r') as zf:
            zf.extract('annotations/instances_val2017.json', data_dir)
        if not keep_archives:
            zpath.unlink(missing_ok=True)
    else:
        print('COCO instances_val2017.json already extracted', flush=True)

    voc_jpg = data_dir / 'VOCdevkit' / 'VOC2007' / 'JPEGImages'
    if not voc_jpg.exists() or len(list(voc_jpg.glob('*.jpg'))) < 9000:
        for key in ('voc07_trainval', 'voc07_test'):
            try:
                tpath = ensure_file(data_dir, key)
                print(f'Extracting {tpath.name}...', flush=True)
                with tarfile.open(tpath, 'r:') as tf:
                    tf.extractall(data_dir, filter='data')
                if not keep_archives:
                    tpath.unlink(missing_ok=True)
            except Exception as exc:
                print(f'WARNING: skipping {key} ({exc})', flush=True)
    else:
        print('VOC2007 already extracted', flush=True)


def build_manifests(data_dir: Path, include_bus_truck: bool = True) -> None:
    train_rows, val_rows = [], []

    # 1. COCO 2017 val
    ann_path = data_dir / 'annotations' / 'instances_val2017.json'
    print('Indexing COCO val2017 annotations...', flush=True)
    coco = json.loads(ann_path.read_text(encoding='utf-8'))
    cat_by_name = {c['name']: c['id'] for c in coco['categories']}
    pos_ids = {cat_by_name['car']}
    ign_ids = set()
    if include_bus_truck:
        pos_ids.update({cat_by_name['bus'], cat_by_name['truck']})
    else:
        ign_ids.update({cat_by_name['bus'], cat_by_name['truck']})

    boxes_by_img = {}
    ignore_by_img = {}
    for a in coco['annotations']:
        cid = a['category_id']
        if cid not in pos_ids and cid not in ign_ids:
            continue
        x, y, bw, bh = a['bbox']
        if bw < 6 or bh < 6:
            continue
        box = [round(x, 1), round(y, 1), round(x + bw, 1), round(y + bh, 1)]
        if cid in ign_ids or a.get('iscrowd', 0):
            ignore_by_img.setdefault(a['image_id'], []).append(box)
        else:
            boxes_by_img.setdefault(a['image_id'], []).append(box)

    coco_pos, coco_neg = [], []
    for im in sorted(coco['images'], key=lambda x: x['id']):
        rel = f"val2017/{im['file_name']}"
        if not (data_dir / rel).exists():
            continue
        boxes = boxes_by_img.get(im['id'], [])
        ign = ignore_by_img.get(im['id'], [])
        row = {'path': rel, 'w': im['width'], 'h': im['height'], 'boxes': boxes, 'ignore': ign, 'source': 'coco'}
        (coco_pos if boxes else coco_neg).append(row)

    # Deterministic 80/20 split of COCO val2017
    for group in (coco_pos, coco_neg):
        for i, row in enumerate(group):
            (val_rows if i % 5 == 0 else train_rows).append(row)

    # 2. PASCAL VOC 2007 (if downloaded)
    voc_dir = data_dir / 'VOCdevkit' / 'VOC2007'
    voc_ann = voc_dir / 'Annotations'
    if voc_ann.exists():
        print('Indexing PASCAL VOC 2007 annotations...', flush=True)
        voc_pos_names = {'car', 'bus'} if include_bus_truck else {'car'}
        voc_ign_names = set() if include_bus_truck else {'bus'}
        voc_pos, voc_neg = [], []
        for xml_path in sorted(voc_ann.glob('*.xml')):
            root = ET.parse(xml_path).getroot()
            fname = root.findtext('filename')
            rel = f'VOCdevkit/VOC2007/JPEGImages/{fname}'
            if not (data_dir / rel).exists():
                continue
            size = root.find('size')
            w = int(size.findtext('width'))
            h = int(size.findtext('height'))
            boxes, ign = [], []
            for obj in root.findall('object'):
                name = obj.findtext('name')
                if name not in voc_pos_names and name not in voc_ign_names:
                    continue
                diff = int(obj.findtext('difficult') or '0')
                bb = obj.find('bndbox')
                box = [
                    round(float(bb.findtext('xmin')), 1),
                    round(float(bb.findtext('ymin')), 1),
                    round(float(bb.findtext('xmax')), 1),
                    round(float(bb.findtext('ymax')), 1),
                ]
                if box[2] - box[0] < 6 or box[3] - box[1] < 6:
                    continue
                if name in voc_ign_names or diff:
                    ign.append(box)
                else:
                    boxes.append(box)
            row = {'path': rel, 'w': w, 'h': h, 'boxes': boxes, 'ignore': ign, 'source': 'voc07'}
            (voc_pos if boxes else voc_neg).append(row)

        # 85/15 split for VOC2007
        for group in (voc_pos, voc_neg):
            for i, row in enumerate(group):
                (val_rows if i % 7 == 0 else train_rows).append(row)

    for name, rows in (('train.jsonl', train_rows), ('val.jsonl', val_rows)):
        out = data_dir / name
        out.write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')
        pos = sum(1 for r in rows if r['boxes'])
        neg = len(rows) - pos
        nbox = sum(len(r['boxes']) for r in rows)
        print(f'Wrote {out}: {len(rows)} images ({pos} car [{nbox} boxes], {neg} negative)', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', type=Path, default=DATA_DIR)
    ap.add_argument('--keep-archives', action='store_true')
    ap.add_argument('--car-only', action='store_true', help='Only treat car as positive (bus/truck as ignore)')
    args = ap.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    extract_all(args.data_dir, keep_archives=args.keep_archives)
    build_manifests(args.data_dir, include_bus_truck=not args.car_only)


if __name__ == '__main__':
    main()
