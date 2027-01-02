# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train and export a local Mandarin command model without reading the held-out speaker's WAV files."""

import argparse
import json
from pathlib import Path

import numpy as np
import torch
from torch import nn

from .data import COMMANDS, RATE, clips, features, read_pcm
from .network import CHANNELS, SCALE, calibrate, classify, export_c, load, scores, shapes


def augment(pcm, rng):
    speed = rng.uniform(max(0.8, len(pcm) / (4 * RATE)), 1.2)
    anchors = np.linspace(0, len(pcm), rng.integers(5, 13))
    weights = np.r_[0, np.cumsum(rng.uniform(0.63, 1.37, len(anchors) - 1))]
    time = np.interp(np.arange(0, len(pcm), speed), weights / weights[-1] * len(pcm), anchors)
    x = np.interp(time, np.arange(len(pcm)), pcm)
    if rng.random() < 0.65:
        delay = rng.integers(120, 1340)
        x[delay:] += rng.uniform(-0.33, 0.45) * x[:-delay]
    x[1:] += rng.uniform(-0.45, 0.68) * x[:-1]
    x *= np.interp(time, anchors, rng.uniform(0.33, 1.78, len(anchors)))
    noise = rng.normal(0, rng.uniform(4, 6 + np.sqrt(np.mean(x * x)) * 0.39), len(x))
    if rng.random() < 0.25:
        noise += rng.uniform(0, 175) * np.sin(np.arange(len(x)) * (2 * np.pi * rng.uniform(48, 140) / RATE))
    return np.clip(x + noise, -32768, 32767).astype(np.int16)


def prepare(rows, seed):
    rng = np.random.default_rng(seed)
    data, labels = [], []
    for clip in rows:
        pcm = read_pcm(clip.path)
        data.append(features(pcm))
        if clip.label and not data[-1].any():
            raise ValueError(f'positive sample failed the activity gate: {clip.path.name}')
        labels.append(clip.label)
        for _ in range(19 if clip.label else 4):
            spec = features(augment(pcm, rng))
            if spec.any():
                data.append(spec)
                labels.append(clip.label)
    for _ in range(240):
        x = rng.normal(0, rng.uniform(20, 900), RATE)
        i = rng.integers(1200, 6200)
        x[i : i + 4800] += (
            rng.uniform(500, 20000) * rng.uniform(-1, 1, 4800) * np.exp(-np.arange(4800) / rng.uniform(70, 4000))
        )
        data.append(features(x.astype(np.int16)))
        labels.append(0)
    return np.stack(data), np.array(labels)


def network():
    layers = []
    for inputs, outputs in zip(CHANNELS, CHANNELS[1:]):
        layers.extend(
            (nn.Conv2d(inputs, outputs, 3, stride=2, padding=1, bias=False), nn.BatchNorm2d(outputs), nn.ReLU6())
        )
    outputs, inputs = list(shapes())[-1][1]
    return nn.Sequential(*layers, nn.Flatten(), nn.Dropout(0.18), nn.Linear(inputs, outputs))


def quantize(model):
    model.eval()
    out = {}
    for i, shape in shapes():
        layer = nn.utils.fusion.fuse_conv_bn_eval(model[3 * i], model[3 * i + 1]) if len(shape) == 4 else model[-1]
        w = layer.weight.detach().numpy()
        shift = int(np.clip(np.floor(np.log2(127 / np.max(np.abs(w)))), 1, 20))
        out[f'w{i}'] = np.rint(w * (1 << shift)).clip(-127, 127).astype(np.int8)
        out[f'b{i}'] = np.rint(layer.bias.detach().numpy() * SCALE * (1 << shift)).astype(np.int32)
        out[f's{i}'] = np.uint8(shift)
    return out


def train(root, output, seed, epochs):
    rows = clips(root)
    trainset = [r for r in rows if r.split == 'train']
    dev = [r for r in rows if r.split == 'dev']
    if any({p.label for p in group} != {0, 1, 2} for group in (trainset, dev)):
        raise ValueError('both train and dev must contain all labels')
    output.mkdir(parents=True, exist_ok=False)
    torch.manual_seed(seed)
    torch.set_num_threads(4)
    tx, ty = prepare(trainset, seed)
    dx = np.stack([features(read_pcm(r.path)) for r in dev])
    dy = np.array([r.label for r in dev])
    print('training clips by class', np.bincount(ty), flush=True)
    x = torch.from_numpy(tx[:, None]).float() / SCALE
    y = torch.from_numpy(ty).long()
    model = network()
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs)
    loss = nn.CrossEntropyLoss(label_smoothing=0.015)
    for epoch in range(epochs):
        model.train()
        for idx in torch.randperm(len(x)).split(96):
            batch = x[idx].clone()
            if torch.rand(()) < 0.5:
                freq = int(torch.randint(0, 22, ()))
                batch[:, :, :, freq : freq + 2] = 0
            opt.zero_grad(set_to_none=True)
            value = loss(model(batch), y[idx])
            value.backward()
            opt.step()
        schedule.step()
        if epoch % 5 == 4 or epoch == epochs - 1:
            print(epoch + 1, round(value.item(), 4), flush=True)
    model.eval()
    with torch.no_grad():
        fp = model(torch.from_numpy(dx[:, None]).float() / SCALE).numpy()
    archive = quantize(model)
    np.savez(output / 'model.npz', **archive)
    layers = load(output / 'model.npz')
    export_c(layers, output / 'weights.h')
    pred = scores(dx, layers)
    pred[~dx.any(axis=(1, 2))] = 0
    margin = calibrate(pred, dy)
    classes = classify(pred, margin)
    report = dict(
        commands=COMMANDS,
        seed=seed,
        epochs=epochs,
        margin=margin,
        train_clips=len(trainset),
        augmented_clips=len(tx),
        dev_clips=len(dev),
        dev_correct=int(sum(classes == dy)),
        dev_false_actions=int(sum((classes != dy) & (classes != 0))),
        quantized_agreement=int(sum(fp.argmax(axis=1) == pred.argmax(axis=1))),
        weight_bytes=sum(v.nbytes for v in archive.values()),
    )
    (output / 'training.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('corpus', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--seed', type=int, default=173)
    p.add_argument('--epochs', type=int, default=32)
    args = p.parse_args()
    if args.epochs < 1:
        p.error('expected a positive epoch count')
    train(args.corpus, args.output, args.seed, args.epochs)
