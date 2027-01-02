"""Train the V1 e16 eye refiner and export the QNN1 file used by the built-in module."""

from pathlib import Path
import copy, math, sys, time
import numpy as np
import torch
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[5]
FACE = ROOT / 'research' / 'detect' / 'face'
DETECT = FACE.parent
sys.path[:0] = [str(FACE), str(DETECT)]
import net_v2 as nv
import train_eye as upstream
from data import CACHE

WORK = CACHE / 'eye_e16_v1'
import export_v2

export_v2.RUNS = FACE / 'runs'
from export_v2 import export_eye_qnn

DEVICE = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
BATCH = 512


def crop_validation(split):
    out = WORK / f'eval{split}.npz'
    if out.exists():
        return np.load(out)
    z = np.load(CACHE / 'train.npz')
    index, boxes = z['index'], z['boxes']
    eyes = np.load(CACHE / 'eyes-train.npz')['eyes']
    group = np.load(WORK / 'crops.npz')['group']
    image_ids = np.repeat(np.arange(len(index)), index[:, 3])
    valid = (group[image_ids] == split) & (boxes[:, 4] == 0) & (eyes[:, 4] >= 0) & (boxes[:, 2] * boxes[:, 3] >= 14**2)
    pixels = np.memmap(CACHE / 'train.gray', 'uint8', 'r')
    samples = []
    for k in np.flatnonzero(valid):
        at, h, w, _ = index[image_ids[k]]
        samples.append(upstream.crop_eye_sample(pixels[at : at + h * w].reshape(h, w), boxes[k], eyes[k], train=False))
    x, y, side = map(np.stack, zip(*samples))
    np.savez(out, x=x, y=y, s=side, ids=image_ids[valid])
    return np.load(out)


def augment(images, labels):
    n = len(images)
    random = torch.rand(n, 9, device=DEVICE)
    shift = (random[:, :2] - 0.5) * 0.30
    scale = torch.exp((random[:, 2] - 0.5) * 0.4) * 1.4
    quarter = (random[:, 3] < 0.20).float() * torch.sign(random[:, 4] - 0.5) * math.pi / 2
    tight = random[:, 5] < 0.36
    shift = torch.where(tight[:, None], shift * 0.26, shift)
    scale = torch.where(tight, 1.4 + (scale - 1.4) * 0.3, scale)
    roll = torch.where(random[:, 6] < 0.48, (random[:, 7] - 0.5) * 0.60, 0.0)
    angle = quarter + roll
    c, s = angle.cos(), angle.sin()
    rotation = torch.stack([c, -s, s, c], 1).view(-1, 2, 2)
    theta = torch.cat([rotation * scale[:, None, None], 2 * shift[:, :, None]], 2) / 2.1
    grid = F.affine_grid(theta, (n, 1, 48, 48), align_corners=False)
    crop = F.grid_sample(images.float()[:, None], grid, padding_mode='border', align_corners=False)[:, 0]
    points = torch.bmm(labels[:, :4].reshape(-1, 2, 2) - shift[:, None], rotation) / scale[:, None, None]
    flip = random[:, 8] < 0.5
    crop = torch.where(flip[:, None, None], crop.flip(2), crop)
    flipped = torch.stack([-points[:, [1, 0], 0], points[:, [1, 0], 1]], 2)
    points = torch.where(flip[:, None, None], flipped, points)
    visible = (points.abs().amax(2) <= 0.5).float()
    target = torch.cat([points.reshape(n, 4), labels[:, 4:5], visible], 1)
    noise = torch.rand(n, 5, 1, 1, device=DEVICE)
    soft = F.avg_pool2d(crop[:, None], 3, 1, 1, count_include_pad=False)[:, 0]
    crop = crop + (soft - crop) * (noise[:, 0] < 0.20) * noise[:, 1]
    crop = (crop - 128) * (0.75 + 0.47 * noise[:, 2]) + 128 + 44 * (noise[:, 3] - 0.5)
    crop += torch.randn_like(crop) * torch.where(noise[:, 4] < 0.25, 52 * noise[:, 4], 1.0)
    return nv.to_input_eye(crop.round().clamp(0, 255)), target


def v1_loss(prediction, target):
    base = upstream.eye_loss(prediction, target)
    delta = (prediction[:, :4] - target[:, :4]).view(-1, 2, 2)
    radius = (delta.square().sum(2) + 0.000025).sqrt()
    weight = target[:, 5:7] * torch.where(target[:, 4:5] == 0, 1.0, 0.38)
    radial = ((radius + 0.025 * torch.log1p(radius / 0.012)) * weight).sum() / weight.sum().clamp_min(1.0)
    return base + 0.62 * radial


def validation_stats(prediction, target):
    error = np.linalg.norm((prediction[:, :4] - target[:, :4]).reshape(-1, 2, 2), axis=2) * 140
    visible = target[:, 5:].min(1) > 0.5
    clear = target[:, 4] == 0
    hard = ~clear

    def row(mask):
        e = error[mask & visible].ravel()
        return {
            'eyes': len(e),
            'median_pct': round(float(np.median(e)), 4),
            'hit5_pct': round(float((e <= 5).mean() * 100), 3),
            'hit10_pct': round(float((e <= 10).mean() * 100), 3),
        }

    return {'clear': row(clear), 'hard': row(hard)}


def main():
    if not torch.cuda.is_available():
        raise SystemExit('V1 training expects a CUDA GPU')
    torch.manual_seed(2027)
    np.random.seed(2027)
    torch.backends.cudnn.allow_tf32 = True
    cache = np.load(WORK / 'crops.npz')
    images = torch.from_numpy(cache['x']).to(DEVICE)
    labels = torch.from_numpy(cache['y']).to(DEVICE)
    dev = crop_validation(1)
    vx = nv.to_input_eye(torch.from_numpy(dev['x']).to(DEVICE).float())
    vy = dev['y']
    folder = FACE / 'runs' / 'eye_e16'
    folder.mkdir(parents=True, exist_ok=True)
    model = nv.EyeNet('e16', rep=True).to(DEVICE, memory_format=torch.channels_last)
    batches = len(images) // BATCH
    best = None
    for quantized, epochs, lr in ((False, 60, 0.006), (True, 10, 0.0003)):
        if quantized:
            model = copy.deepcopy(best).train().fuse().requires_grad_(True)
            model.limit(move=True)
        average = copy.deepcopy(model).eval().requires_grad_(False)
        optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01, fused=True)
        best_score = 1e9
        avg_params = [x for x in average.state_dict().values() if x.is_floating_point()]
        src_params = [x for x in model.state_dict().values() if x.is_floating_point()]
        for epoch in range(epochs):
            start = time.perf_counter()
            order = torch.randperm(len(images), device=DEVICE)[: batches * BATCH].view(batches, BATCH)
            model.train()
            for step, ids in enumerate(order):
                global_step = epoch * batches + step
                batch, target = augment(images[ids], labels[ids])
                batch = batch.contiguous(memory_format=torch.channels_last)
                optimizer.param_groups[0]['lr'] = lr * min(
                    (global_step + 1) / (45 if quantized else 160),
                    0.02 + 0.49 * (1 + math.cos(math.pi * global_step / (epochs * batches))),
                )
                optimizer.zero_grad(set_to_none=True)
                loss = v1_loss(model(batch), target)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 10.0, foreach=True)
                optimizer.step()
                model.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(avg_params, src_params, max(0.006, 9 / (global_step + 10)))
            with torch.no_grad():
                outputs = np.concatenate(
                    [
                        nv.int_forward(average, z, device=DEVICE)
                        for z in np.array_split(dev['x'], max(1, (len(dev['x']) + 511) // 512))
                    ]
                )
            metrics = validation_stats(outputs, vy)
            score = metrics['clear']['median_pct'] + 0.25 * metrics['hard']['median_pct']
            if score < best_score:
                best_score = score
                best = copy.deepcopy(average)
                torch.save(
                    {
                        'config': 'e16',
                        'rep': not quantized,
                        'state': average.state_dict(),
                        'result': metrics,
                        'epoch': epoch + 1,
                    },
                    folder / ('qat.pt' if quantized else 'best.pt'),
                )
            print(('qat' if quantized else 'fp'), epoch + 1, metrics, round(time.perf_counter() - start, 2), flush=True)
    export_eye_qnn('eye_e16')


if __name__ == '__main__':
    main()
