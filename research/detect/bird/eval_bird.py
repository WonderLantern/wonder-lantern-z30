# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exact int8 end-to-end evaluation of BirdNet (Stage 1) + BirdEyeNet (Stage 2).

  python research/detect/bird/eval_bird.py --bird runs/b4m --eye runs/be16
  python research/detect/bird/eval_bird.py --bird runs/b4m --eye runs/be16 --limit 512

Reports on held-out `pos_test` + `neg_val`:
  - Body AP50 & recall by size bucket (16-40, 40-80, 80+)
  - Head hit rate (Stage 1 vs Stage 2 refined)
  - Bird-eye median error, <=5%, <=10% (Stage 1 vs Stage 2 refined)
  - Bird-free false positives on `neg_val` before and after Stage 2 `is_bird_logit` gate
"""

import argparse
from pathlib import Path

import numpy as np
import torch

import net_bird as nb
from train_bird import CACHE, BirdDetDataset, bird_batches, neg_val_frames, score_bird_dets
from train_bird_eye import CONTEXT, _extract_square

HERE = Path(__file__).resolve().parent
RUNS = HERE / 'runs'


def resolve_ckpt(name_or_path):
    p = Path(name_or_path)
    if p.is_file():
        return p
    for base in (p, RUNS / name_or_path):
        for fn in ('qat.pt', 'best.pt'):
            if (base / fn).exists():
                return base / fn
    raise FileNotFoundError(f'No checkpoint found for {name_or_path}')


def load_fused_bird(ckpt_path, device):
    saved = torch.load(ckpt_path, map_location=device, weights_only=True)
    rep = saved.get('rep', any('.rbr_' in k for k in saved['state']))
    m = nb.BirdNet(saved['config'], rep=rep)
    if not any('.bn.' in k for k in saved['state']):
        m.fuse()
    m.load_state_dict(saved['state'])
    m.eval().fuse().limit(move=True)
    return m.to(device)


def load_fused_beye(ckpt_path, device):
    saved = torch.load(ckpt_path, map_location=device, weights_only=True)
    rep = saved.get('rep', any('.rbr_' in k for k in saved['state']))
    m = nb.BirdEyeNet(saved['config'], rep=rep)
    if not any('.bn.' in k for k in saved['state']):
        m.fuse()
    m.load_state_dict(saved['state'])
    m.eval().fuse().limit(move=True)
    return m.to(device), float(saved.get('context', CONTEXT))


def refine_dets_with_eye(frames, dets, eye_model, context, device, bird_gate=0.5):
    crops = []
    meta = []  # (img_idx, det_idx, hcx, hcy, side)
    for ii, (frame, d) in enumerate(zip(frames, dets)):
        for di, row in enumerate(d):
            if row[4] < 0.02:
                continue
            hcx, hcy, hs = float(row[5]), float(row[6]), max(float(row[7]), 6.0)
            side = max(hs * context, 8.0)
            crops.append(_extract_square(frame, hcx, hcy, side, 110))
            meta.append((ii, di, hcx, hcy, side))
    if not crops:
        return dets, [np.ones(len(d), dtype=bool) for d in dets]
    arr = np.stack(crops, 0)
    out = nb.int_forward_bird_eye(eye_model, arr, device=device)  # (K, 8)
    refined = [d.copy() for d in dets]
    kept_masks = [np.ones(len(d), dtype=bool) for d in dets]
    for (ii, di, hcx, hcy, side), o in zip(meta, out):
        is_bird_p = 1.0 / (1.0 + np.exp(-float(o[6])))
        if is_bird_p < bird_gate:
            kept_masks[ii][di] = False
        ex = hcx + float(o[0]) * side
        ey = hcy + float(o[1]) * side
        ev = 1.0 / (1.0 + np.exp(-float(o[2])))
        rhcx = hcx + float(o[3]) * side
        rhcy = hcy + float(o[4]) * side
        rhs = (side * float(np.exp(o[5]))) / context
        refined[ii][di, 5] = rhcx
        refined[ii][di, 6] = rhcy
        refined[ii][di, 7] = rhs
        refined[ii][di, 8] = ex
        refined[ii][di, 9] = ey
        refined[ii][di, 10] = ev
    return refined, kept_masks


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--bird', required=True, help='BirdNet run dir/name or .pt path')
    p.add_argument('--eye', help='Optional BirdEyeNet run dir/name or .pt path')
    p.add_argument('--cache-dir', type=Path, default=CACHE)
    p.add_argument('--limit', type=int)
    p.add_argument('--neg-limit', type=int, default=1000)
    p.add_argument('--bird-gate', type=float, default=0.5)
    a = p.parse_args()

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    bird_ckpt = resolve_ckpt(a.bird)
    bird = load_fused_bird(bird_ckpt, device)
    macs, est_ms = bird.cost()
    print(f'Stage 1 BirdNet: {bird_ckpt} ({bird.config}, {macs:.2f}M MACs, ~{est_ms:.1f} ms SMLAD)')

    eye = None
    context = CONTEXT
    if a.eye:
        eye_ckpt = resolve_ckpt(a.eye)
        eye, context = load_fused_beye(eye_ckpt, device)
        em, ems = eye.cost()
        print(f'Stage 2 BirdEyeNet: {eye_ckpt} ({eye.config}, {em:.2f}M MACs, ~{ems:.1f} ms SMLAD, ctx={context})')

    test_ds = BirdDetDataset('pos_test', False, a.limit, cache_dir=a.cache_dir)
    frames_all, dets_s1, truths, extras = [], [], [], []
    for frames, gts, gex in bird_batches(test_ds, 64):
        u8_heads = nb.int_forward_bird(bird, frames, device=device)
        floats = nb.int_bird_heads_to_float(u8_heads, device=device)
        dets_s1 += nb.detect_bird(floats)
        frames_all += list(frames)
        truths += list(gts)
        extras += list(gex)

    s1 = score_bird_dets(dets_s1, truths, extras)
    print(f'\n[pos_test n={len(test_ds)}] Stage 1 int8:')
    print(
        f'  Body AP50={s1["ap50"]:.4f}  R@0.3={s1["recall"]:.3f} '
        f'(s={s1["r_small"]:.3f} / m={s1["r_med"]:.3f} / l={s1["r_large"]:.3f})'
    )
    print(
        f'  Head hit={s1["head_hit"]:.3f}  '
        f'Eye med={s1["eye_med"]:.2f}% (<=5%: {s1["eye_w5"]:.1%}, <=10%: {s1["eye_w10"]:.1%})'
    )

    if eye is not None:
        dets_s2, kept_m = refine_dets_with_eye(frames_all, dets_s1, eye, context, device, a.bird_gate)
        dets_s2_g = [d[m] for d, m in zip(dets_s2, kept_m)]
        s2_all = score_bird_dets(dets_s2, truths, extras)
        s2_gate = score_bird_dets(dets_s2_g, truths, extras)
        print(f'[pos_test n={len(test_ds)}] Stage 2 int8 (refined, no gate):')
        print(
            f'  Head hit={s2_all["head_hit"]:.3f}  '
            f'Eye med={s2_all["eye_med"]:.2f}% (<=5%: {s2_all["eye_w5"]:.1%}, <=10%: {s2_all["eye_w10"]:.1%})'
        )
        print(f'[pos_test n={len(test_ds)}] Stage 2 int8 (with is_bird>={a.bird_gate}):')
        print(
            f'  Body AP50={s2_gate["ap50"]:.4f}  R@0.3={s2_gate["recall"]:.3f} '
            f'Head hit={s2_gate["head_hit"]:.3f}  '
            f'Eye med={s2_gate["eye_med"]:.2f}% (<=5%: {s2_gate["eye_w5"]:.1%}, <=10%: {s2_gate["eye_w10"]:.1%})'
        )

    n_frames = neg_val_frames(cache_dir=a.cache_dir, limit=a.neg_limit)
    if n_frames:
        neg_dets = []
        for i in range(0, len(n_frames), 64):
            batch = np.stack(n_frames[i : i + 64])
            u8_heads = nb.int_forward_bird(bird, batch, device=device)
            neg_dets += nb.detect_bird(nb.int_bird_heads_to_float(u8_heads, device=device), floor=0.3)
        fp_s1_03 = sum(1 for d in neg_dets if len(d) > 0)
        fp_s1_05 = sum(1 for d in neg_dets if len(d) > 0 and float(d[:, 4].max()) >= 0.5)
        print(f'\n[neg_val n={len(n_frames)}] Bird-free FP:')
        print(
            f'  Stage 1: >=0.3: {fp_s1_03}/{len(n_frames)} ({fp_s1_03 / len(n_frames):.2%}), '
            f'>=0.5: {fp_s1_05}/{len(n_frames)} ({fp_s1_05 / len(n_frames):.2%})'
        )
        if eye is not None:
            _, kept_n = refine_dets_with_eye(n_frames, neg_dets, eye, context, device, a.bird_gate)
            neg_g = [d[m] for d, m in zip(neg_dets, kept_n)]
            fp_s2_03 = sum(1 for d in neg_g if len(d) > 0)
            fp_s2_05 = sum(1 for d in neg_g if len(d) > 0 and float(d[:, 4].max()) >= 0.5)
            print(
                f'  Stage 2 gated (>={a.bird_gate}): '
                f'>=0.3: {fp_s2_03}/{len(n_frames)} ({fp_s2_03 / len(n_frames):.2%}), '
                f'>=0.5: {fp_s2_05}/{len(n_frames)} ({fp_s2_05 / len(n_frames):.2%})'
            )


if __name__ == '__main__':
    main()
