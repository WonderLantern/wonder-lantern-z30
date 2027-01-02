"""Prepare the deterministic, source-image-isolated crop cache for V1 training."""

from pathlib import Path
import sys
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[5]
FACE = ROOT / 'research' / 'detect' / 'face'
sys.path.insert(0, str(FACE))
from data import CACHE

WORK = CACHE / 'eye_e16_v1'


def main():
    z = np.load(CACHE / 'train.npz')
    index, boxes = z['index'], z['boxes']
    eyes = np.load(CACHE / 'eyes-train.npz')['eyes']
    pixels = np.memmap(CACHE / 'train.gray', 'uint8', 'r')
    order = np.random.default_rng(2026).permutation(len(index))
    group = np.zeros(len(index), np.int8)
    group[order[:1280]] = 2
    group[order[1280:1920]] = 1
    image_ids = np.repeat(np.arange(len(index)), index[:, 3])
    valid = (boxes[:, 4] == 0) & (eyes[:, 4] >= 0) & (boxes[:, 2] * boxes[:, 3] >= 14**2)
    items = np.flatnonzero(valid & (group[image_ids] == 0))
    crops = np.empty((len(items), 80, 80), np.uint8)
    labels = np.empty((len(items), 6), np.float32)
    image = -1
    for j, k in enumerate(items):
        current = image_ids[k]
        if current != image:
            at, h, w, _ = index[current]
            source = Image.fromarray(pixels[at : at + h * w].reshape(h, w))
            image = current
        x, y, bw, bh, _ = boxes[k]
        side = float(np.sqrt(bw * bh))
        cx, cy = x + bw / 2, y + bh / 2
        scale = 2.1 * side / 80
        crops[j] = np.asarray(
            source.transform(
                (80, 80),
                Image.Transform.AFFINE,
                (scale, 0, cx - 40 * scale, 0, scale, cy - 40 * scale),
                Image.Resampling.BILINEAR,
                fillcolor=110,
            )
        )
        labels[j, :4] = (eyes[k, :4] - [cx, cy, cx, cy]) / side
        labels[j, 4:] = eyes[k, 4], side
        if j % 15000 == 0:
            print(f'{j}/{len(items)}', flush=True)
    WORK.mkdir(parents=True, exist_ok=True)
    np.savez(WORK / 'crops.npz', x=crops, y=labels, group=group, items=items)
    print(
        f'{len(items)} train crops; image groups train/tune/holdout = '
        f'{int((group == 0).sum())}/{int((group == 1).sum())}/{int((group == 2).sum())}'
    )


if __name__ == '__main__':
    main()
