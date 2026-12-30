# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Score finished models on WIDER FACE's validation set (never used to choose anything).

  python research/detect/face/evaluate.py RUN [RUN ...] [--kernel 4] [--sheet DIR]

RUN: a folder under runs/. Reports the quantized model (qat.pt), or the float one. --kernel N runs
face.qnn in the camera's kernel (Unicorn) on N validation images and compares every output byte with
the trained network. --sheet writes a page of validation images with the detections (green), at the
threshold that gives one false alarm in ten images, and the marked faces (white).
"""
import argparse
import tempfile
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw

import net as fn
from data import Wider
from net import qnn
from train import evaluate, load

RUNS = Path(__file__).resolve().parent / 'runs'


def kernel_check(model, blob, dataset, count):
    """Differing output bytes and the largest difference over COUNT images, and instructions per run."""
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = qnn.build(tmp)
    head = np.frombuffer(blob[:64], '<u4')
    lo, hi = np.array(fn.LO), np.array(fn.HI)
    wrong = largest = total = 0
    for i in range(count):
        frame = torch.from_numpy(dataset[i * 97][0])[None].float()
        x = torch.round(fn.to_input(frame, model).double() / fn.STEP) * fn.STEP    # float32 misrounds exact halves
        with torch.no_grad():
            want = [np.round((o[0].permute(1, 2, 0).double().numpy() - lo) / (hi - lo) * 255).astype(int) for o in model.cpu().double()(x)]
        emu = qnn.Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA + int(head[4]), torch.round(x[0] / fn.STEP).permute(1, 2, 0).to(torch.uint8).numpy().tobytes())
        _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, int(head[2]))
        for k, w in enumerate(want):
            got = np.frombuffer(bytes(emu.u.mem_read(emu.ARENA + int(head[9 + k]), int(head[11 + k]))), np.uint8).reshape(w.shape)
            diff = np.abs(got.astype(int) - w)
            wrong, largest, total = wrong + int((diff > 0).sum()), max(largest, int(diff.max())), total + diff.size
    return wrong, total, largest, steps


def sheet(model, dataset, threshold, path, device):
    page = Image.new('L', (384 * 4, 256 * 4)).convert('RGB')
    for n in range(16):
        frame, truth = dataset[n * 199 + 7]
        with torch.no_grad():
            found = fn.detect(model(fn.to_input(torch.from_numpy(frame)[None].to(device).float(), model)), model.size)[0]
        im = Image.fromarray(frame).convert('RGB')
        draw = ImageDraw.Draw(im)
        for b in truth[truth[:, 4] == 0]:
            draw.rectangle([float(v) for v in b[:4]], outline=(255, 255, 255))
        for b in found[found[:, 4] > threshold]:
            draw.rectangle([float(v) for v in b[:4]], outline=(0, 255, 0), width=2)
        page.paste(im, (n % 4 * 384, n // 4 * 256))
    path.parent.mkdir(parents=True, exist_ok=True)
    page.save(path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('runs', nargs='+')
    p.add_argument('--kernel', type=int, default=0)
    p.add_argument('--sheet', type=Path)
    a = p.parse_args()
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    val = Wider('val', False)
    for name in a.runs:
        run = RUNS / name
        path = run / 'qat.pt' if (run / 'qat.pt').exists() else run / 'best.pt'
        model = load(path, device)
        r = evaluate(model, val, torch.device(device))
        print(f"{name:14} {path.stem:4} {model.config:6} {model.cost()[0]:5.2f} M {model.cost()[1]:5.1f} ms  val AP50 {r['ap50']:.4f}  "
              f"recall {r['recall']:.3f} (20-40: {r['recall_20']:.3f}, 40-80: {r['recall_40']:.3f}, 80+: {r['recall_80']:.3f}) "
              f"at score {r['threshold']:.3f}, {r['faces']} faces", flush=True)
        if a.sheet:
            sheet(model, val, r['threshold'], a.sheet / f'{name}.png', device)
        if a.kernel and (run / 'face.qnn').exists():
            wrong, total, largest, steps = kernel_check(model, (run / 'face.qnn').read_bytes(), val, a.kernel)
            print(f'{"":14} camera kernel: {wrong} of {total} output bytes differ, by at most {largest}; {steps / 1e6:.2f} M instructions', flush=True)


if __name__ == '__main__':
    main()
