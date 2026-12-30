# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Distill 320x224 detectors and optional crop verifiers. Local data only, no USB operations."""

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

import net_bird as nb
import train_bird_v2 as training
import usb_v2_check as baseline
import v2_candidates as candidates
import v2_data as data
import v2_loss as losses


def detector_loss(student, teacher, gt):
    hard = losses.detection(student, gt, small_gain=1.45)
    soft = 0.0
    for pred, target in zip(student, teacher, strict=True):
        pred = pred.float()
        # Preserve high-confidence locations without overwhelming them with background cells.
        mask = (target[:, 0] + 1.6).sigmoid().square() + 0.0001
        cls = F.smooth_l1_loss(pred[:, 0], target[:, 0], reduction='none')
        geometry = F.smooth_l1_loss(pred[:, 1:], target[:, 1:], reduction='none').mean(1)
        soft = soft + ((cls + 0.65 * geometry) * mask).sum() / mask.sum().clamp_min(1.0)
    return hard + 0.14 * soft


def eye_loss(student, teacher, gt):
    pred = student.float()
    diff = F.smooth_l1_loss(pred, teacher, reduction='none', beta=0.06)
    eye = diff[:, :2].mean(1) * teacher[:, 2].sigmoid()
    geometry = diff[:, 3:6].mean(1)
    location = ((eye + 0.5 * geometry) * (gt[:, 10] > 0).float()).mean()
    return losses.refinement(pred, gt, False) + 0.35 * location + 0.045 * diff[:, [2, 6]].mean()


def objective(teacher, loss):
    teacher.eval().requires_grad_(False)

    def distill(inputs, student, gt):
        with torch.no_grad():
            target = teacher(inputs.float())
        return loss(student, target, gt)

    return distill


def run(name, output, *, swift=False, smoke=False):
    root = data.ROOT / 'all'
    manifest = hashlib.sha256((root / 'manifest.json').read_bytes()).hexdigest()
    config = json.loads((baseline.OUT / 'config.json').read_text())
    if config['manifest'] != manifest:
        raise ValueError('Training data split differs from the teacher manifest')
    cache = data.Cache(root, data.build(root))
    folder = output / ('smoke' if smoke else 'full') / name
    folder.mkdir(parents=True, exist_ok=True)
    args = SimpleNamespace(
        seed=31229,
        device='cuda',
        workers=0,
        smoke=smoke,
        epochs=1 if smoke else 100,
        qat=1 if smoke else 16,
        steps=2 if smoke else 256,
    )
    teachers = {
        k: hashlib.sha256((baseline.OUT / k / 'qat.pt').read_bytes()).hexdigest() for k in ('b7m_320', 'be16', 'be24')
    }
    text = json.dumps(
        dict(version=1, args=vars(args), net=nb.BIRD_CONFIGS[name], manifest=manifest, teachers=teachers), indent=2
    )
    cfg = folder / 'config.json'
    if cfg.exists() and cfg.read_text() != text:
        raise ValueError('Existing checkpoints have different settings. Use a new output directory.')
    cfg.write_text(text)
    torch.manual_seed(args.seed)
    teacher = baseline.model('b7m_320').cuda()
    student = nb.BirdNet(name, size=(320, 224))
    print(name, student.cost(), flush=True)
    model = training.train(
        student,
        training.Samples(cache, args.steps * (4 if smoke else 64)),
        lambda m: candidates.evaluate_s1(m, cache, 8 if smoke else 512),
        folder,
        args,
        distill=objective(teacher, detector_loss),
    )
    report = dict(
        export=training.export(model, folder / 'bird.qnn', False),
        dev=candidates.evaluate_s1(model, cache, 8 if smoke else 512),
    )
    if not smoke:
        for eye in ('be16', 'be24'):
            report[eye] = candidates.calibrate(model, baseline.model(eye), cache, False)
    (folder / 'report.json').write_text(json.dumps(report, indent=2))
    if not swift or smoke:
        return

    # Mine on a separate split after freezing the detector. Never use evaluation crops for updates.
    torch.manual_seed(3113)
    pools, _ = candidates.collect(model, cache, 'mine')
    dev, _ = candidates.collect(model, cache, 'dev', 512)
    if not all(pools.values()):
        raise ValueError('Missing positive or hard-negative crops')
    val = DataLoader(training.Samples(cache, 4096, dev, 'dev'), batch_size=256, collate_fn=training.collate)
    eye_args = SimpleNamespace(seed=3113, device='cuda', workers=0, smoke=False, eye_epochs=72, qat=16, dual=False)
    eye_teacher = baseline.model('be24').cuda()
    for label in ('be16', 'be24'):
        print(label, training.evaluate_eye(baseline.model(label).cuda(), val, False))
    verifier = training.train(
        nb.BirdEyeNet('swift'),
        training.Samples(cache, 128 * 96, pools),
        lambda m: training.evaluate_eye(m, val, False),
        folder / 'swift',
        eye_args,
        eye=True,
        distill=objective(eye_teacher, eye_loss),
    )
    result = training.export(verifier, folder / 'swift/bird_eye.qnn', True)
    result['calibration'] = candidates.calibrate(model, verifier, cache, False)
    (folder / 'swift/report.json').write_text(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name', choices=('fast', 'mid'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--swift', action='store_true', help='Train a matching compact eye verifier')
    parser.add_argument('--smoke', action='store_true', help='Check the detector training and integer export only')
    options = parser.parse_args()
    torch.set_num_threads(2)
    run(options.name, options.out, swift=options.swift, smoke=options.smoke)
