# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Teacher labeling for High-Res RGB -> Low-Res Grayscale Knowledge Distillation.

Runs a pretrained high-accuracy RGB Teacher (torchvision Faster R-CNN ResNet50-FPN-v2,
pretrained on full COCO 118K) on either:
  1. An existing manifest (e.g. data/train.jsonl), enriching it with soft Teacher scores
     and uncertain-box ignore masks (data/distill_train.jsonl); OR
  2. Any folder of unlabeled photos / extracted video frames (--image-dir DIR), producing
     a ready-to-train distillation manifest automatically!

Distillation rules:
  - Teacher sees full-resolution RGB; Student sees 160x112 8-bit grayscale.
  - Boxes with score >= pos_thr (default 0.60): positive soft targets [x1, y1, x2, y2, score].
  - Boxes with ign_thr <= score < pos_thr (default 0.25..0.60): ignore regions (neither
    rewarded nor penalized as false positives).
  - Images with no boxes >= ign_thr: clean hard negative scenes.

Usage:
  # Distill from downloaded COCO+VOC train images:
  python research/detect/car/distill_label.py

  # Or distill from your own folder of unlabeled car / street photos or video frames:
  python research/detect/car/distill_label.py --image-dir E:/my_car_frames --out research/detect/car/data/custom_distill.jsonl
"""
import argparse
import json
import time
from pathlib import Path

import torch
from PIL import Image, ImageDraw
from torch.utils.data import DataLoader, Dataset
from torchvision.models.detection import FasterRCNN_ResNet50_FPN_V2_Weights, fasterrcnn_resnet50_fpn_v2
from torchvision.transforms.functional import to_tensor
from tqdm import tqdm

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / 'data'

# COCO category IDs for torchvision FasterRCNN (1-indexed): 3=car, 6=bus, 8=truck
CAR_ONLY_IDS = {3}
VEHICLE_IDS = {3, 6, 8}
IMG_EXTS = {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}


class RawImageDataset(Dataset):
    def __init__(self, items: list[tuple[str, Path]]):
        self.items = items

    def __len__(self):
        return len(self.items)

    def __getitem__(self, idx: int):
        rel, full = self.items[idx]
        im = Image.open(full).convert('RGB')
        w, h = im.size
        return rel, w, h, to_tensor(im)


def _collate(batch):
    rels, ws, hs, tensors = zip(*batch)
    return list(rels), list(ws), list(hs), list(tensors)


def collect_items(args) -> tuple[Path, list[tuple[str, Path]]]:
    if args.image_dir is not None:
        root = args.image_dir.resolve()
        files = sorted(p for p in root.rglob('*') if p.suffix.lower() in IMG_EXTS)
        return root, [(p.relative_to(root).as_posix(), p) for p in files]

    root = args.data_dir.resolve()
    manifests = [args.manifest] if args.manifest else [root / 'train.jsonl', root / 'extra_unlabeled.jsonl']
    items = []
    seen = set()
    for m in manifests:
        if not m.exists():
            continue
        for l in m.read_text(encoding='utf-8').splitlines():
            if not l.strip():
                continue
            rel = json.loads(l)['path']
            if rel not in seen and (root / rel).exists():
                seen.add(rel)
                items.append((rel, root / rel))
    return root, items


def write_status(path: Path | None, payload: dict) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    for _ in range(5):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            time.sleep(0.02)
    try:
        path.write_text(tmp.read_text(encoding='utf-8'), encoding='utf-8')
    except OSError:
        pass


@torch.no_grad()
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--data-dir', type=Path, default=DATA_DIR)
    ap.add_argument('--manifest', type=Path, default=None, help='Source manifest (default: data/train.jsonl)')
    ap.add_argument('--image-dir', type=Path, default=None, help='Optional folder of unlabeled RGB images')
    ap.add_argument('--out', type=Path, default=None, help='Output jsonl (default: data/distill_train.jsonl)')
    ap.add_argument('--pos-thr', type=float, default=0.60, help='Teacher score >= pos_thr -> soft positive')
    ap.add_argument('--ign-thr', type=float, default=0.25, help='ign_thr <= score < pos_thr -> ignore zone')
    ap.add_argument('--car-only', action='store_true', help='Only distill COCO car (exclude bus/truck)')
    ap.add_argument('--batch', type=int, default=8)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--limit', type=int, default=0, help='Optional max images (e.g. 16 for smoke test)')
    ap.add_argument('--status-file', type=Path, default=None, help='Optional JSON file for live dashboard progress')
    ap.add_argument('--preview-dir', type=Path, default=None, help='Optional folder to save sample Teacher previews')
    args = ap.parse_args()

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    print(f'Teacher device: {device}' + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    root, items = collect_items(args)
    if args.limit > 0:
        items = items[:args.limit]
    if not items:
        raise SystemExit('No images found to label.')

    out_path = args.out or (args.data_dir / 'distill_train.jsonl')
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Incremental resume: preserve already-labeled images so expanding the dataset never repeats work
    existing_rows = []
    done_paths = set()
    if out_path.exists():
        for line in out_path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            existing_rows.append(r)
            done_paths.add(r['path'])

    todo_items = [(rel, full) for (rel, full) in items if rel not in done_paths]
    print(f'Total pool: {len(items)} images | Already labeled: {len(done_paths)} | Remaining: {len(todo_items)}', flush=True)
    if not todo_items:
        print(f'All {len(items)} images are already labeled in {out_path}.')
        return

    weights = FasterRCNN_ResNet50_FPN_V2_Weights.DEFAULT
    teacher = fasterrcnn_resnet50_fpn_v2(weights=weights, min_size=512, max_size=800).to(device).eval()
    target_ids = CAR_ONLY_IDS if args.car_only else VEHICLE_IDS

    ds = RawImageDataset(todo_items)
    loader = DataLoader(ds, batch_size=args.batch, shuffle=False,
                        num_workers=0 if args.limit else args.workers,
                        pin_memory=(device.type == 'cuda'), collate_fn=_collate)

    n_done = len(existing_rows)
    n_pos_imgs = sum(1 for r in existing_rows if r.get('boxes'))
    n_pos_boxes = sum(len(r.get('boxes', [])) for r in existing_rows)
    n_ign_boxes = sum(len(r.get('ignore', [])) for r in existing_rows)
    ring_idx = 0
    ring_size = 12
    t0 = time.time()
    new_done = 0
    last_stat = 0.0
    last_img_save = 0.0
    preview_ver = 0
    if args.preview_dir is not None:
        args.preview_dir.mkdir(parents=True, exist_ok=True)
    use_amp = device.type == 'cuda'
    amp_dtype = torch.bfloat16 if (use_amp and torch.cuda.is_bf16_supported()) else torch.float16

    with open(out_path, 'a', encoding='utf-8') as fout:
        for rels, ws, hs, tensors in tqdm(loader, desc='Teacher labeling'):
            gpu_imgs = [t.to(device, non_blocking=True) for t in tensors]
            with torch.amp.autocast('cuda', enabled=use_amp, dtype=amp_dtype):
                preds = teacher(gpu_imgs)
            now_b = time.time()
            saved_in_batch = False
            for rel, w, h, pred in zip(rels, ws, hs, preds):
                boxes_np = pred['boxes'].float().cpu().numpy()
                labels_np = pred['labels'].cpu().numpy()
                scores_np = pred['scores'].float().cpu().numpy()

                pos_boxes, ign_boxes = [], []
                for box, lab, sc in zip(boxes_np, labels_np, scores_np):
                    if int(lab) not in target_ids or sc < args.ign_thr:
                        continue
                    x1, y1, x2, y2 = [round(float(v), 1) for v in box]
                    if x2 - x1 < 6.0 or y2 - y1 < 6.0:
                        continue
                    if sc >= args.pos_thr:
                        pos_boxes.append([x1, y1, x2, y2, round(float(sc), 4)])
                    else:
                        ign_boxes.append([x1, y1, x2, y2, round(float(sc), 4)])

                if pos_boxes:
                    n_pos_imgs += 1
                    n_pos_boxes += len(pos_boxes)
                    if args.preview_dir is not None and not saved_in_batch and (now_b - last_img_save >= 0.8 or ring_idx < ring_size):
                        last_img_save = now_b
                        saved_in_batch = True
                        im = Image.open(root / rel).convert('RGB')
                        im.thumbnail((320, 224))
                        sx, sy = im.size[0] / max(w, 1), im.size[1] / max(h, 1)
                        draw = ImageDraw.Draw(im)
                        for b in ign_boxes:
                            draw.rectangle([b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy], outline=(255, 200, 40), width=1)
                        for b in pos_boxes:
                            draw.rectangle([b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy], outline=(40, 240, 120), width=2)
                            draw.text((b[0] * sx + 2, max(0, b[1] * sy - 10)), f'{b[4]:.2f}', fill=(40, 240, 120))
                        slot = args.preview_dir / f'teacher_{ring_idx % ring_size:02d}.png'
                        tmp_png = slot.with_suffix('.tmp.png')
                        im.save(tmp_png)
                        try:
                            tmp_png.replace(slot)
                        except OSError:
                            pass
                        ring_idx += 1
                        preview_ver += 1
                n_ign_boxes += len(ign_boxes)
                row = {
                    'path': rel,
                    'w': int(w),
                    'h': int(h),
                    'boxes': pos_boxes,
                    'ignore': ign_boxes,
                    'source': 'teacher_frcnn_v2',
                }
                fout.write(json.dumps(row) + '\n')
                n_done += 1
                new_done += 1
            fout.flush()
            now = time.time()
            if args.status_file and (now - last_stat >= 1.2 or new_done == len(todo_items)):
                last_stat = now
                dt = max(now - t0, 1e-3)
                write_status(args.status_file, dict(
                    done=n_done, total=len(items), new_done=new_done, new_total=len(todo_items),
                    pos_imgs=n_pos_imgs, pos_boxes=n_pos_boxes, ign_boxes=n_ign_boxes,
                    rate_ips=round(new_done / dt, 1), elapsed_s=round(dt, 1),
                    preview_ver=preview_ver, finished=(new_done == len(todo_items)),
                ))

    dt = max(time.time() - t0, 1e-3)
    write_status(args.status_file, dict(
        done=n_done, total=len(items), new_done=new_done, new_total=len(todo_items),
        pos_imgs=n_pos_imgs, pos_boxes=n_pos_boxes, ign_boxes=n_ign_boxes,
        rate_ips=round(new_done / dt, 1), elapsed_s=round(dt, 1),
        preview_ver=preview_ver, finished=True,
    ))
    print(f'Updated {out_path}: {n_done} total images ({n_pos_imgs} car [{n_pos_boxes} soft boxes], '
          f'{n_done - n_pos_imgs} negative, {n_ign_boxes} ignore boxes)')


if __name__ == '__main__':
    main()
