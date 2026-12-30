# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Parse CUB-200-2011, NABirds, and clean bird-free negatives into memmap caches.

  python research/detect/bird/prepare_data.py
  python research/detect/bird/prepare_data.py --max-neg 20000 --longest 640

Dataset part indices:
  - CUB-200-2011 (1-indexed): head={2, 5, 6, 7, 10, 11, 15}, left_eye=7, right_eye=11
  - NABirds      (0-indexed): head={0, 1, 2, 3, 4},          left_eye=3, right_eye=4

Negative sources (strictly excluding birds):
  - WIDER_train images (faces / crowds / indoor / street)
  - Stanford Cars (cars_train / cars_test)
  - COCO val2017 (excludes any image with category_id == 16 'bird')
  - VOC2012 (excludes any image whose XML contains <name>bird</name>)
"""

import argparse
import gc
import hashlib
import json
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
DATA = HERE / 'data'
CACHE = DATA / 'cache'
REPO_DETECT = HERE.parent

WIDER_DIR = REPO_DETECT / 'face' / 'data' / 'WIDER_train' / 'images'
CARS_DIR = REPO_DETECT / 'car' / 'data' / 'extra' / 'stanford_cars' / 'stanford-cars'
COCO_DIR = REPO_DETECT / 'car' / 'data' / 'val2017'
COCO_ANN = REPO_DETECT / 'car' / 'data' / 'annotations' / 'instances_val2017.json'
VOC_DIR = REPO_DETECT / 'car' / 'data' / 'extra' / 'voc12_trainval' / 'VOCdevkit' / 'VOC2012'

CUB_HEAD_PARTS = {2, 5, 6, 7, 10, 11, 15}
CUB_LEFT_EYE = 7
CUB_RIGHT_EYE = 11

NAB_HEAD_PARTS = {0, 1, 2, 3, 4}
NAB_LEFT_EYE = 3
NAB_RIGHT_EYE = 4

SRC_CUB = 0
SRC_NABIRDS = 1
SRC_WIDER = 2
SRC_CARS = 3
SRC_COCO = 4
SRC_VOC = 5

SRC_NAMES = {
    SRC_CUB: 'cub',
    SRC_NABIRDS: 'nabirds',
    SRC_WIDER: 'wider',
    SRC_CARS: 'cars',
    SRC_COCO: 'coco_val2017',
    SRC_VOC: 'voc2012',
}


def compute_dhash(gray_arr: np.ndarray) -> np.uint64:
    small = np.asarray(Image.fromarray(gray_arr).resize((9, 8), Image.Resampling.BILINEAR), dtype=np.int16)
    diff = (small[:, 1:] > small[:, :-1]).flatten()
    val = np.uint64(0)
    for i, bit in enumerate(diff):
        if bit:
            val |= np.uint64(1) << np.uint64(i)
    return val


def load_gray_resized(path: Path, longest: int = 640):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert('L')
        ow, oh = im.size
        scale = min(1.0, longest / float(max(ow, oh)))
        if scale < 1.0:
            nw = max(1, int(round(ow * scale)))
            nh = max(1, int(round(oh * scale)))
            im = im.resize((nw, nh), Image.Resampling.BILINEAR)
        else:
            nw, nh = ow, oh
        arr = np.asarray(im, dtype=np.uint8)
    raw_bytes = path.read_bytes()
    md5 = hashlib.md5(raw_bytes).hexdigest()
    dhash = compute_dhash(arr)
    return arr, ow, oh, nw, nh, md5, dhash


def parse_bird_dataset(root: Path, src_id: int, head_parts: set, left_eye_id: int, right_eye_id: int):
    images = {}
    with (root / 'images.txt').open('r', encoding='utf-8') as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) >= 2:
                images[parts[0]] = parts[1]

    bboxes = {}
    with (root / 'bounding_boxes.txt').open('r', encoding='utf-8') as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) >= 5:
                bboxes[parts[0]] = tuple(float(v) for v in parts[1:5])

    splits = {}
    with (root / 'train_test_split.txt').open('r', encoding='utf-8') as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) >= 2:
                splits[parts[0]] = int(parts[1])

    part_locs = {}
    with (root / 'parts' / 'part_locs.txt').open('r', encoding='utf-8') as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) >= 5:
                img_id = parts[0]
                pid = int(parts[1])
                x, y = float(parts[2]), float(parts[3])
                vis = int(parts[4])
                if vis == 1:
                    part_locs.setdefault(img_id, {})[pid] = (x, y)

    records = []
    img_root = root / 'images'
    for img_id, rel in images.items():
        if img_id not in bboxes or img_id not in splits:
            continue
        path = img_root / rel
        if not path.exists():
            continue
        bx, by, bw, bh = bboxes[img_id]
        if bw < 2.0 or bh < 2.0:
            continue
        pl = part_locs.get(img_id, {})
        records.append(
            dict(
                path=path,
                src=src_id,
                is_train=bool(splits[img_id] == 1),
                bbox=(bx, by, bw, bh),
                parts=pl,
                head_parts=head_parts,
                left_eye_id=left_eye_id,
                right_eye_id=right_eye_id,
            )
        )
    return records


def build_head_and_eyes(rec, sx: float, sy: float, nw: int, nh: int):
    bx, by, bw, bh = rec['bbox']
    bx *= sx
    by *= sy
    bw *= sx
    bh *= sy
    bx = float(np.clip(bx, 0.0, max(nw - 1.0, 0.0)))
    by = float(np.clip(by, 0.0, max(nh - 1.0, 0.0)))
    bw = float(np.clip(bw, 1.0, nw - bx))
    bh = float(np.clip(bh, 1.0, nh - by))

    pl = rec['parts']
    hpts = []
    for pid in rec['head_parts']:
        if pid in pl:
            px, py = pl[pid][0] * sx, pl[pid][1] * sy
            if 0.0 <= px < nw and 0.0 <= py < nh:
                hpts.append((px, py))

    if hpts:
        xs = [p[0] for p in hpts]
        ys = [p[1] for p in hpts]
        hcx = float(np.mean(xs))
        hcy = float(np.mean(ys))
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        hs = float(max(span_x, span_y, 0.22 * max(bw, bh)) * 1.45)
        hvis = 1.0
    else:
        hcx, hcy = bx + bw * 0.5, by + bh * 0.35
        hs = float(max(bw, bh) * 0.35)
        hvis = 0.0

    def eye_xy(pid):
        if pid not in pl:
            return -1.0, -1.0, 0.0
        ex, ey = pl[pid][0] * sx, pl[pid][1] * sy
        if 0.0 <= ex < nw and 0.0 <= ey < nh:
            return float(ex), float(ey), 1.0
        return -1.0, -1.0, 0.0

    ex1, ey1, ev1 = eye_xy(rec['left_eye_id'])
    ex2, ey2, ev2 = eye_xy(rec['right_eye_id'])
    return (
        np.array([bx, by, bw, bh], np.float32),
        np.array([hcx, hcy, hs, hvis], np.float32),
        np.array([ex1, ey1, ev1, ex2, ey2, ev2], np.float32),
    )


def collect_negatives(max_neg: int, seed: int = 2026):
    rng = np.random.default_rng(seed)
    sources = {}
    stats = {}

    # 1. WIDER_train (human faces / scenes)
    if WIDER_DIR.exists():
        imgs = sorted(p for p in WIDER_DIR.rglob('*') if p.suffix.lower() in ('.jpg', '.jpeg', '.png'))
        sources[SRC_WIDER] = imgs
        stats['wider_total'] = len(imgs)

    # 2. Stanford Cars
    if CARS_DIR.exists():
        imgs = sorted(p for p in CARS_DIR.rglob('*') if p.suffix.lower() in ('.jpg', '.jpeg', '.png'))
        sources[SRC_CARS] = imgs
        stats['cars_total'] = len(imgs)

    # 3. COCO val2017 strictly excluding category_id == 16 (bird)
    if COCO_DIR.exists() and COCO_ANN.exists():
        ann = json.loads(COCO_ANN.read_text(encoding='utf-8'))
        bird_ids = {a['image_id'] for a in ann['annotations'] if a.get('category_id') == 16}
        clean = []
        excluded = 0
        for im in ann['images']:
            if im['id'] in bird_ids:
                excluded += 1
                continue
            p = COCO_DIR / im['file_name']
            if p.exists():
                clean.append(p)
        sources[SRC_COCO] = sorted(clean)
        stats['coco_total'] = len(ann['images'])
        stats['coco_bird_excluded'] = excluded
        stats['coco_clean'] = len(clean)

    # 4. VOC2012 strictly excluding <name>bird</name>
    voc_imgs = VOC_DIR / 'JPEGImages'
    voc_anns = VOC_DIR / 'Annotations'
    if voc_imgs.exists() and voc_anns.exists():
        clean = []
        excluded = 0
        for xml_p in sorted(voc_anns.glob('*.xml')):
            root = ET.parse(xml_p).getroot()
            has_bird = any((n.text or '').strip().lower() == 'bird' for n in root.findall('./object/name'))
            if has_bird:
                excluded += 1
                continue
            fname = root.findtext('filename')
            img_p = voc_imgs / (fname if fname else f'{xml_p.stem}.jpg')
            if img_p.exists():
                clean.append(img_p)
        sources[SRC_VOC] = clean
        stats['voc_total'] = excluded + len(clean)
        stats['voc_bird_excluded'] = excluded
        stats['voc_clean'] = len(clean)

    # Balanced sampling across sources up to max_neg
    chosen = []
    if sources:
        quota = max_neg // len(sources) if max_neg > 0 else 10**9
        leftovers = []
        for src_id, paths in sources.items():
            idx = rng.permutation(len(paths))
            take = idx[:quota]
            rest = idx[quota:]
            for i in take:
                chosen.append((paths[i], src_id))
            for i in rest:
                leftovers.append((paths[i], src_id))
            stats[f'{SRC_NAMES[src_id]}_sampled'] = len(take)
        if max_neg > 0 and len(chosen) < max_neg and leftovers:
            extra_n = min(max_neg - len(chosen), len(leftovers))
            e_idx = rng.permutation(len(leftovers))[:extra_n]
            for i in e_idx:
                chosen.append(leftovers[i])
    stats['neg_selected'] = len(chosen)
    return chosen, stats


def popcount64_matches(hashes: np.ndarray, ref_hashes: np.ndarray, max_hamming: int = 4) -> np.ndarray:
    """Return bool mask (len(hashes),) True if any ref_hash is within max_hamming bits."""
    if len(hashes) == 0 or len(ref_hashes) == 0:
        return np.zeros(len(hashes), dtype=bool)
    dup = np.zeros(len(hashes), dtype=bool)
    # Chunked uint64 XOR + popcount via lookup table
    lut = np.array([bin(i).count('1') for i in range(256)], dtype=np.uint8)
    ref_b = ref_hashes.view(np.uint8).reshape(-1, 8)
    for i in range(0, len(hashes), 512):
        chunk = hashes[i : i + 512]
        # Compare in blocks of ref_hashes to bound memory
        c_b = chunk.view(np.uint8).reshape(-1, 8)
        hit = np.zeros(len(chunk), dtype=bool)
        for j in range(0, len(ref_b), 2048):
            r_b = ref_b[j : j + 2048]
            xor_b = np.bitwise_xor(c_b[:, None, :], r_b[None, :, :])
            dist = lut[xor_b].sum(axis=2)
            hit |= (dist <= max_hamming).any(axis=1)
            if hit.all():
                break
        dup[i : i + 512] = hit
    return dup


def write_memmap_split(name: str, items: list, is_pos: bool, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    gray_path = out_dir / f'{name}.gray'
    index = np.zeros((len(items), 4), np.int64)
    offset = 0
    with gray_path.open('wb') as f:
        for i, it in enumerate(items):
            arr = it['arr']
            h, w = arr.shape
            f.write(arr.tobytes())
            index[i] = (offset, h, w, it['src'])
            offset += h * w
    npz_path = out_dir / f'{name}.npz'
    if is_pos:
        boxes = np.stack([it['box'] for it in items], 0) if items else np.zeros((0, 4), np.float32)
        heads = np.stack([it['head'] for it in items], 0) if items else np.zeros((0, 4), np.float32)
        eyes = np.stack([it['eye'] for it in items], 0) if items else np.zeros((0, 6), np.float32)
        np.savez_compressed(npz_path, index=index, boxes=boxes, heads=heads, eyes=eyes)
    else:
        np.savez_compressed(npz_path, index=index)
    print(f'Wrote {name:10}: {len(items):6d} images, {offset / 1e6:7.1f} MB ({gray_path.name})', flush=True)


def check_eyes_inside(items: list):
    total = inside = 0
    for it in items:
        bx, by, bw, bh = it['box']
        tol = 0.08 * max(bw, bh) + 2.0
        e = it['eye']
        for ex, ey, ev in ((e[0], e[1], e[2]), (e[3], e[4], e[5])):
            if ev > 0.5:
                total += 1
                if (bx - tol <= ex <= bx + bw + tol) and (by - tol <= ey <= by + bh + tol):
                    inside += 1
    pct = inside / max(total, 1)
    return inside, total, pct


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--data-dir', type=Path, default=DATA)
    p.add_argument('--cache-dir', type=Path, default=CACHE)
    p.add_argument('--longest', type=int, default=640)
    p.add_argument('--max-neg', type=int, default=20000)
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--skip-nabirds', action='store_true')
    p.add_argument('--seed', type=int, default=2026)
    a = p.parse_args()

    rng = np.random.default_rng(a.seed)
    pos_records = []

    cub_dir = a.data_dir / 'CUB_200_2011'
    if (cub_dir / 'parts' / 'part_locs.txt').exists():
        cub_recs = parse_bird_dataset(cub_dir, SRC_CUB, CUB_HEAD_PARTS, CUB_LEFT_EYE, CUB_RIGHT_EYE)
        print(f'Parsed CUB-200-2011: {len(cub_recs)} images', flush=True)
        pos_records.extend(cub_recs)
    else:
        print('WARNING: CUB_200_2011 not found under', cub_dir, flush=True)

    nab_dir = a.data_dir / 'nabirds'
    if not a.skip_nabirds and (nab_dir / 'parts' / 'part_locs.txt').exists():
        nab_recs = parse_bird_dataset(nab_dir, SRC_NABIRDS, NAB_HEAD_PARTS, NAB_LEFT_EYE, NAB_RIGHT_EYE)
        print(f'Parsed NABirds: {len(nab_recs)} images', flush=True)
        pos_records.extend(nab_recs)
    elif not a.skip_nabirds:
        print('NOTE: NABirds not yet extracted; building cache with available positive datasets.', flush=True)

    if not pos_records:
        raise RuntimeError('No positive bird datasets found!')

    def load_pos(rec):
        try:
            arr, ow, oh, nw, nh, md5, dhash = load_gray_resized(rec['path'], a.longest)
        except Exception:
            return None
        sx, sy = nw / float(max(ow, 1)), nh / float(max(oh, 1))
        box, head, eye = build_head_and_eyes(rec, sx, sy, nw, nh)
        return dict(
            arr=arr, src=rec['src'], is_train=rec['is_train'], box=box, head=head, eye=eye, md5=md5, dhash=dhash
        )

    print(f'Loading & resizing {len(pos_records)} bird images (longest={a.longest}) ...', flush=True)
    with ThreadPoolExecutor(a.threads) as pool:
        loaded = [r for r in pool.map(load_pos, pos_records) if r is not None]
    print(f'Loaded {len(loaded)} valid bird images.', flush=True)

    train_pool = [it for it in loaded if it['is_train']]
    test_items = [it for it in loaded if not it['is_train']]

    # Hold out 10% of official train as pos_val
    order = rng.permutation(len(train_pool))
    n_val = max(1, int(round(len(train_pool) * 0.10)))
    val_idx = set(order[:n_val].tolist())
    val_items = [train_pool[i] for i in range(len(train_pool)) if i in val_idx]
    train_items_raw = [train_pool[i] for i in range(len(train_pool)) if i not in val_idx]

    # Deduplicate pos_train against pos_val + pos_test via MD5 and 64-bit dHash (Hamming <= 4)
    eval_items = val_items + test_items
    eval_md5 = {it['md5'] for it in eval_items}
    eval_dhash = np.array([it['dhash'] for it in eval_items], dtype=np.uint64)

    md5_kept = [it for it in train_items_raw if it['md5'] not in eval_md5]
    n_md5_dup = len(train_items_raw) - len(md5_kept)
    tr_dhash = np.array([it['dhash'] for it in md5_kept], dtype=np.uint64)
    dhash_dup = popcount64_matches(tr_dhash, eval_dhash, max_hamming=4)
    train_items = [it for it, is_d in zip(md5_kept, dhash_dup) if not is_d]
    n_dhash_dup = int(dhash_dup.sum())
    print(f'Dedup pos_train vs val/test: removed {n_md5_dup} MD5 exact + {n_dhash_dup} dHash (Hamming<=4)', flush=True)

    # Also check eyes inside body boxes & capture counts before freeing positive arrays
    all_pos = train_items + val_items + test_items
    ins_all, tot_all, pct_all = check_eyes_inside(all_pos)
    print(f'Eye-inside-body check: {ins_all}/{tot_all} ({pct_all:.2%})', flush=True)
    n_pos_train, n_pos_val, n_pos_test = len(train_items), len(val_items), len(test_items)
    pos_by_src = {SRC_NAMES[s]: sum(1 for it in all_pos if it['src'] == s) for s in (SRC_CUB, SRC_NABIRDS)}

    write_memmap_split('pos_train', train_items, True, a.cache_dir)
    write_memmap_split('pos_val', val_items, True, a.cache_dir)
    write_memmap_split('pos_test', test_items, True, a.cache_dir)

    # Free positive image arrays before loading negatives to keep peak RAM low (Colab friendly)
    del pos_records, loaded, train_pool, test_items, val_items, train_items_raw
    del eval_items, eval_md5, eval_dhash, md5_kept, tr_dhash, dhash_dup, train_items, all_pos
    gc.collect()

    # Build clean negatives
    neg_paths, neg_stats = collect_negatives(a.max_neg, a.seed)
    print(f'Loading {len(neg_paths)} clean bird-free negatives ...', flush=True)
    print('Negative source stats:', json.dumps(neg_stats), flush=True)

    def load_neg(pair):
        path, src_id = pair
        try:
            arr, _, _, _, _, md5, dhash = load_gray_resized(path, a.longest)
        except Exception:
            return None
        return dict(arr=arr, src=src_id, md5=md5, dhash=dhash)

    with ThreadPoolExecutor(a.threads) as pool:
        neg_loaded = [r for r in pool.map(load_neg, neg_paths) if r is not None]
    neg_order = rng.permutation(len(neg_loaded))
    n_nval = max(1, int(round(len(neg_loaded) * 0.10)))
    nval_set = set(neg_order[:n_nval].tolist())
    neg_val = [neg_loaded[i] for i in range(len(neg_loaded)) if i in nval_set]
    neg_train = [neg_loaded[i] for i in range(len(neg_loaded)) if i not in nval_set]

    write_memmap_split('neg_train', neg_train, False, a.cache_dir)
    write_memmap_split('neg_val', neg_val, False, a.cache_dir)

    summary = dict(
        longest=a.longest,
        pos_train=n_pos_train,
        pos_val=n_pos_val,
        pos_test=n_pos_test,
        neg_train=len(neg_train),
        neg_val=len(neg_val),
        dedup_md5_removed=n_md5_dup,
        dedup_dhash_removed=n_dhash_dup,
        eyes_inside=ins_all,
        eyes_total=tot_all,
        eyes_inside_pct=round(pct_all, 5),
        pos_by_src=pos_by_src,
        neg_stats=neg_stats,
    )
    (a.cache_dir / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print('Summary:', json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    main()
