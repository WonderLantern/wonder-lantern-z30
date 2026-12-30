# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a split-isolated, disk-backed grayscale cache. Never use v1 caches."""

import hashlib
import json
import subprocess
import tarfile
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

import prepare_data as pd
from download_data import CUB_URLS, NABIRDS_URLS

W, H = 320, 224
ROOT = Path(__file__).resolve().parent / 'data_v2'
SOURCES = ('fine', 'wild', 'neg')


def fetch(name, urls, kind):
    path = ROOT / name
    if path.exists():
        return path
    partial = path.with_suffix('.partial')
    for url in urls:
        for attempt in range(2):
            cmd = [
                'curl',
                '-fsSL',
                '--retry',
                '4',
                '--connect-timeout',
                '30',
                '--speed-limit',
                '1024',
                '--speed-time',
                '120',
                '-C',
                '-',
                '-o',
                str(partial),
                url,
            ]
            print('Downloading', name, url, flush=True)
            rc = subprocess.run(cmd).returncode
            if rc == 0 and (zipfile.is_zipfile(partial) if kind == 'zip' else tarfile.is_tarfile(partial)):
                partial.replace(path)
                return path
            if rc in (0, 33) or attempt:
                partial.unlink(missing_ok=True)
    raise RuntimeError(f'Download failed: {name}. Supply the archive in {ROOT} and rerun.')


def coco(name):
    key = ('zips/' if name.startswith('train') else 'annotations/') + name
    return fetch(
        name, ['https://s3.amazonaws.com/images.cocodataset.org/' + key, 'https://images.cocodataset.org/' + key], 'zip'
    )


def fine_rows(nab):
    for i, (folder, archive, urls, parts, left, right) in enumerate(
        [
            ('CUB_200_2011', 'cub.tgz', CUB_URLS, pd.CUB_HEAD_PARTS, 7, 11),
            ('nabirds', 'nabirds.tgz', NABIRDS_URLS, pd.NAB_HEAD_PARTS, 3, 4),
        ]
    ):
        if i and not nab:
            continue
        root = ROOT / folder
        if not (root / '.complete').exists():
            path = fetch(archive, urls, 'tar')
            with tarfile.open(path) as tar:
                for m in tar:
                    if not m.isfile() or not m.name.lstrip('./').startswith(folder + '/'):
                        continue
                    if not (ROOT / m.name).resolve().is_relative_to(root.resolve()):
                        raise ValueError(m.name)
                    # Extract regular file contents only, ignoring archive ownership/modes.
                    dst = ROOT / m.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(m) as inp, dst.open('wb') as out:
                        for block in iter(lambda: inp.read(1 << 20), b''):
                            out.write(block)
            if not (root / 'images.txt').exists():
                raise RuntimeError(f'Unexpected archive layout for {folder}')
            (root / '.complete').touch()
            path.unlink()
        records = pd.parse_bird_dataset(root, i, parts, left, right)
        if not records or not any(left in r['parts'] or right in r['parts'] for r in records):
            raise RuntimeError(f'Missing eye annotations: {folder}')
        for r in records:
            yield r


def group(key):
    k = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % 100
    return 'test' if k < 15 else 'cal' if k < 20 else 'dev' if k < 25 else 'mine' if k < 35 else 'train'


def build(root, smoke=False, nab=True):
    root.mkdir(exist_ok=True, parents=True)
    meta = root / 'manifest.json'
    if meta.exists():
        return json.loads(meta.read_text())
    rng = np.random.default_rng(27)
    rows, seen = [], set()
    with (root / 'gray.bin').open('wb') as stream:

        def put(im, key, src, boxes=None, rec=None, split=None):
            im = im.convert('L')
            w, h = im.size
            im.thumbnail((640, 640), Image.Resampling.BILINEAR)
            sx, sy = im.width / w, im.height / h
            pix = np.asarray(im)
            digest = hashlib.sha256(pix.tobytes()).hexdigest()
            if digest in seen:
                return
            seen.add(digest)
            # Identical perceptual signatures stay in the same partition.
            thumb = np.asarray(im.resize((17, 16)))
            sig = np.packbits(thumb[:, 1:] > thumb[:, :-1]).tobytes().hex()
            split = split or group(sig)
            if rec is not None:
                b, head, eye = pd.build_head_and_eyes(rec, sx, sy, *im.size)
                b[2:] += b[:2]
                boxes = [np.r_[b, head, eye, 1].tolist()]
            else:
                boxes = [
                    [x * sx, y * sy, (x + a) * sx, (y + b) * sy, 0, 0, 0, -1, 0, 0, -1, 0, 0, -1, int(not crowd)]
                    for x, y, a, b, crowd in boxes
                ]
            rows.append(
                dict(id=key, src=src, split=split, hash=digest, sig=sig, at=stream.tell(), shape=pix.shape, gt=boxes)
            )
            stream.write(pix.tobytes())

        if smoke:
            for split in ['train', 'mine', 'dev', 'cal', 'test']:
                for src in SOURCES:
                    for j in range(8):
                        im = Image.fromarray(rng.integers(0, 200, (H, W), dtype=np.uint8))
                        rec = dict(
                            bbox=(40, 40, 100, 80),
                            parts={7: (75, 60), 11: (86, 60)},
                            head_parts={7, 11},
                            left_eye_id=7,
                            right_eye_id=11,
                        )
                        boxes = [[40, 40, 100, 80, 0], [100, 85, 30, 26, 0], [200, 10, 50, 50, 1]]
                        put(
                            im,
                            str(len(rows)),
                            src,
                            boxes if src == 'wild' else [],
                            rec if src == 'fine' else None,
                            split,
                        )
        else:
            ROOT.mkdir(exist_ok=True)
            for r in fine_rows(nab):
                if not r['is_train']:
                    continue  # official test files never enter any training cache
                with Image.open(r['path']) as im:
                    put(im, r['path'].relative_to(ROOT).as_posix(), 'fine', rec=r)
            with zipfile.ZipFile(coco('annotations_trainval2017.zip')) as z:
                with z.open('annotations/instances_train2017.json') as f:
                    ann = json.load(f)
            birds = defaultdict(list)
            for a in ann['annotations']:
                if a['category_id'] == 16:
                    birds[a['image_id']].append([*a['bbox'], a.get('iscrowd', 0)])
            ids = [i['id'] for i in ann['images'] if i['id'] not in birds]
            del ann
            neg = set(map(int, rng.choice(ids, min(40000, len(ids)), replace=False)))
            with zipfile.ZipFile(coco('train2017.zip')) as z:
                for j, idx in enumerate(sorted(neg | set(birds))):
                    name = f'train2017/{idx:012d}.jpg'
                    if j % 5000 == 0:
                        print('COCO', j, flush=True)
                    with z.open(name) as f, Image.open(f) as im:
                        put(im, name, 'neg' if idx in neg else 'wild', birds.get(idx, []))
    assert len({r['id'] for r in rows}) == len(rows)
    assert len({r['sig'] for r in rows}) == len({(r['sig'], r['split']) for r in rows})
    tmp = meta.with_suffix('.tmp')
    tmp.write_text(json.dumps(rows, separators=(',', ':')))
    tmp.replace(meta)
    return rows


class Cache:
    def __init__(self, root, rows):
        self.pix = np.memmap(root / 'gray.bin', dtype=np.uint8, mode='r')
        self.groups = defaultdict(list)
        for r in rows:
            self.groups[r['split'], r['src']].append(r)
        for split in ('train', 'dev', 'mine', 'cal', 'test'):
            print(split, {s: len(self.groups[split, s]) for s in SOURCES})
            assert all(self.groups[split, s] for s in SOURCES)

    def raw(self, r):
        h, w = r['shape']
        return self.pix[r['at'] : r['at'] + w * h].reshape(h, w)

    def frame(self, r, rng=None, small=False):
        im = Image.fromarray(self.raw(r))
        gt = np.asarray(r['gt'], np.float32).reshape(-1, 15).copy()
        scale = min(W / im.width, 228 / im.height)
        if rng is not None:
            scale *= rng.uniform(0.65, 1.18)
        if small and len(gt):
            scale = rng.uniform(12, 56) / max(1, *(gt[0, 2:4] - gt[0, :2]))
            scale = min(scale, W / im.width, H / im.height)
        w, h = max(1, round(im.width * scale)), max(1, round(im.height * scale))
        x, y = (W - w) // 2, (228 - h) // 2 - 2
        if rng is not None:
            x, y = (int(rng.uniform(0, k)) if k > 0 else k // 2 for k in (W - w, H - h))
        if small:
            pool = self.groups['train', 'neg']
            bg = pool[int(rng.integers(len(pool)))]
            canvas = Image.fromarray(self.frame(bg)[0])
        else:
            canvas = Image.new('L', (W, H), 110)
        tile = im.resize((w, h), Image.Resampling.BILINEAR)
        if small:
            mask = Image.new('L', (w, h), 0)
            mask.paste(255, (1, 1, max(1, w - 1), max(1, h - 1)))
            canvas.paste(tile, (x, y), mask.filter(ImageFilter.GaussianBlur(1)))
        else:
            canvas.paste(tile, (x, y))
        gt[:, [0, 2, 4, 8, 11]] = gt[:, [0, 2, 4, 8, 11]] * scale + x
        gt[:, [1, 3, 5, 9, 12]] = gt[:, [1, 3, 5, 9, 12]] * scale + y
        gt[:, 6] *= scale
        if rng is not None and rng.random() < 0.5:
            canvas = canvas.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            gt[:, [0, 2, 4, 8, 11]] = W - gt[:, [2, 0, 4, 8, 11]]
            gt[:, 8:14] = gt[:, [11, 12, 13, 8, 9, 10]]
        for a, b, c in [(4, 5, 7), (8, 9, 10), (11, 12, 13)]:
            gt[(gt[:, c] > 0) & ((gt[:, a] < 0) | (gt[:, a] >= W) | (gt[:, b] < 0) | (gt[:, b] >= H)), c] = 0
        gt[:, [0, 2]] = gt[:, [0, 2]].clip(0, W)
        gt[:, [1, 3]] = gt[:, [1, 3]].clip(0, H)
        gt[(gt[:, 2:4] - gt[:, :2]).min(1) < (8 if rng is not None else 12), 14] = 0
        return np.asarray(canvas), gt
