# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Complete apples-to-apples benchmark for FaceNetV2 + EyeNet + Enhanced Hardware Fusion.

  python research/detect/face/eval_v2.py --face v2_5m v2_9m --eye eye_e16
  python research/detect/face/eval_v2.py --face v2_smoke --eye eye_smoke --skip-val

All v2 models run through exact uint8 integer simulation (`net_v2.int_forward`).
NO leakage into inject2: all fusion weights, MLP regularization, chooser rules, and
thresholds are fitted strictly on inject1, then evaluated frozen on inject2.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import candidates as cd  # noqa: E402
import fuse  # noqa: E402
import fusion as fu  # noqa: E402
import inject_test as it  # noqa: E402
import net_v2 as nv  # noqa: E402
import screen_test as st  # noqa: E402
from data import Wider, batches  # noqa: E402
from train import score_detections  # noqa: E402
from train_eye import CONTEXT, EyeDataset, load_eye  # noqa: E402
from train_v2 import WiderV2, batches_v2, load_v2  # noqa: E402
from yunet_teacher import YuNetTeacher  # noqa: E402

RUNS = HERE / 'runs'
SETS = (('inject1', 'raw1.npz'), ('inject2', 'fuse2.npz'))


def load_inject(name, record):
    folder = HERE / 'data' / name
    out = HERE / 'data' / 'results' / record
    raw = np.load(out)['raw']
    tables = cd.Tables()
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    pictures = np.load(folder / 'pictures.npy', mmap_mode='r')
    truth = json.loads((folder / 'truth.json').read_text())
    images, truths, areas, stock, kept = it.prepare(pictures, truth, results)
    raw_cands = [raw[n, -1].tobytes() for n in kept]
    return np.stack(images), truths, areas, stock, raw_cands, tables


def enhanced_hardware(raw_bytes, tables):
    """Extract hardware candidate squares WITH pre-NMS cluster metadata.

    Returns list of (cx, cy, size, level, cluster_count, mean_level, kind_group).
    """
    ok, n = cd.struct.unpack_from('<2I', raw_bytes, cd.LISTED)
    if ok != 1 or n > cd.MOST:
        return []
    (shape,) = cd.struct.unpack_from('<I', raw_bytes, 16)
    w, h = shape & 0xFFFF, shape >> 16
    rows = []
    for a, b in cd.struct.iter_unpack('<2I', raw_bytes[cd.LISTED + cd.HEAD :][: 8 * n]):
        score, kind, step, x, y = a & 0x3FFFFF, a >> 24 & 31, b & 63, b >> 12 & 1023, b >> 22
        if not 8 <= kind < cd.KINDS or step >= cd.SIZES:
            return []
        size = int(tables.size[step])
        if x + size > w + 2 or y + size > h + 2:
            return []
        grow = max(min(x, y, w - x - size, h - y - size, 2 * int(tables.margin[step])), 0) if tables.adapts[kind] else 0
        limit = [int(v) for v in tables.levels[kind]]
        level = sum(score > v for v in limit)
        low = limit[level - 1] if level else 0
        high = limit[level] if level < 10 else 2 * limit[9]
        part = min((score - low) / max(high - low, 1), 0.999) if score > low else 0.0
        rows.append(
            (32 + x + size * 0.5, (it.H - h) * 0.5 + y + size * 0.5, float(size + 2 * grow), level + part, kind)
        )
    rows.sort(key=lambda r: -r[3])
    used = [False] * len(rows)
    kept = []
    for i, r in enumerate(rows):
        if used[i] or len(kept) == fu.MERGED:
            continue
        bx, by, bs, bl, bk = r
        cluster = [r]
        used[i] = True
        for j in range(i + 1, len(rows)):
            if used[j]:
                continue
            qx, qy, qs, _, _ = rows[j]
            iw = max(0.0, min(bx + bs * 0.5, qx + qs * 0.5) - max(bx - bs * 0.5, qx - qs * 0.5))
            ih = max(0.0, min(by + bs * 0.5, qy + qs * 0.5) - max(by - bs * 0.5, qy - qs * 0.5))
            inter = iw * ih
            union = bs * bs + qs * qs - inter + 1e-6
            if inter / union > 0.4:
                used[j] = True
                cluster.append(rows[j])
        mean_lv = float(np.mean([c[3] for c in cluster]))
        # Kind group: 8..13 typically frontal/slight, others rotated/profile
        kgrp = float(sum(1 for c in cluster if 8 <= c[4] <= 15)) / len(cluster)
        kept.append((bx, by, bs, bl, float(len(cluster)), mean_lv, kgrp))
    return kept


def run_v2_int(model, images_u8, device):
    """Run FaceNetV2 via exact int_forward and decode with metadata."""
    u8_heads = nv.int_forward(model, images_u8, device=device)
    fl_heads = nv.int_heads_to_float(u8_heads, device=device)
    return nv.detect_v2(fl_heads, floor=0.02, nms=0.45, keep=30, return_meta=True)


def build_places_v2(stock, hw_enh, dets, metas, areas, ratios):
    """Merge stock list, enhanced hardware candidates, and v2 detections into feature rows.

    Feature vector (11 dims):
      0: on_stock (0/1)
      1: stock_points ((pts-700)/100 or 0)
      2: our_logit (or -6.0)
      3: hw_level (or -1.0)
      4: log_size
      5: has_hw (0/1)
      6: cluster_count (log1p)
      7: mean_hw_level (or -1.0)
      8: hw_kind_group (0..1)
      9: our_aspect_log (|log(w/h)|)
     10: our_stride_id (-1 none, 0 s8, 1 s16, 2 s32)
    """
    all_rows = []
    for st_l, hw_l, d, m, area in zip(stock, hw_enh, dets, metas, areas):
        rows = []

        def find_or_add(cx, cy, size):
            for r in rows:
                dist = np.hypot(r['cx'] - cx, r['cy'] - cy)
                if dist < 0.5 * max(r['size'], size) and 0.5 < r['size'] / max(size, 1e-3) < 2.0:
                    return r
            r = dict(
                cx=cx,
                cy=cy,
                size=size,
                stock=0,
                pts=0.0,
                ours=-6.0,
                level=-1.0,
                cluster=0.0,
                mean_lv=-1.0,
                kgrp=0.0,
                aspect=0.0,
                stride=-1.0,
            )
            rows.append(r)
            return r

        for cx, cy, size, pts in st_l:
            r = find_or_add(float(cx), float(cy), float(size) / ratios[0])
            r['stock'] = 1
            r['pts'] = max(r['pts'], (float(pts) - 700.0) / 100.0)
        for cx, cy, size, lv, cl, mlv, kgrp in hw_l:
            r = find_or_add(cx, cy, size / ratios[0])
            if lv > r['level']:
                r['level'] = lv
                r['cluster'] = np.log1p(cl)
                r['mean_lv'] = mlv
                r['kgrp'] = kgrp
        for (x1, y1, x2, y2, sc), sid in zip(d[:, :5], m):
            cx, cy = float((x1 + x2) * 0.5), float((y1 + y2) * 0.5)
            if not (area[0] <= cx <= area[2] and area[1] <= cy <= area[3]):
                continue
            w, h = max(float(x2 - x1), 1.0), max(float(y2 - y1), 1.0)
            p = float(np.clip(sc, 1e-4, 1.0 - 1e-4))
            logit = float(np.log(p / (1.0 - p)))
            r = find_or_add(cx, cy, float(np.sqrt(w * h)) / ratios[1])
            if logit > r['ours']:
                r['ours'] = logit
                r['aspect'] = abs(float(np.log(w / h)))
                r['stride'] = float(sid)
        all_rows.append(rows)
    return all_rows


def rows_to_xy(all_rows, truths, indices, cols):
    xs, ys = [], []
    for n in indices:
        ranked = sorted(all_rows[n], key=lambda r: -(1e3 * r['stock'] + r['ours'] + r['level']))
        scores = [1e6 - i for i in range(len(ranked))]
        kinds = [
            k
            for _, k in st.judge([(r['cx'], r['cy'], r['size'], s) for r, s in zip(ranked, scores)], truths[n], 1.0)[0]
        ]
        for r, k in zip(ranked, kinds):
            if k >= 0:
                fv = [
                    r['stock'],
                    r['pts'],
                    r['ours'],
                    r['level'],
                    np.log(max(r['size'], 1.0)),
                    float(r['level'] >= 0),
                    r['cluster'],
                    r['mean_lv'],
                    r['kgrp'],
                    r['aspect'],
                    r['stride'],
                ]
                xs.append([fv[c] for c in cols])
                ys.append(float(k))
    return np.array(xs, np.float32), np.array(ys, np.float32)


def feat_matrix(rows, cols):
    out = []
    for r in rows:
        fv = [
            r['stock'],
            r['pts'],
            r['ours'],
            r['level'],
            np.log(max(r['size'], 1.0)),
            float(r['level'] >= 0),
            r['cluster'],
            r['mean_lv'],
            r['kgrp'],
            r['aspect'],
            r['stride'],
        ]
        out.append([fv[c] for c in cols])
    return np.array(out, np.float32) if out else np.zeros((0, len(cols)), np.float32)


def fit_mlp(x, y, hidden=8, wd=0.05, steps=600):
    mean = x.mean(0)
    std = x.std(0) + 1e-6
    xn = torch.from_numpy((x - mean) / std)
    yt = torch.from_numpy(y)
    torch.manual_seed(0)
    net = nn.Sequential(nn.Linear(x.shape[1], hidden), nn.ReLU(), nn.Linear(hidden, 1))
    opt = torch.optim.AdamW(net.parameters(), lr=0.03, weight_decay=wd)
    for _ in range(steps):
        loss = F.binary_cross_entropy_with_logits(net(xn).squeeze(-1), yt)
        opt.zero_grad()
        loss.backward()
        opt.step()
    net.eval()

    @torch.no_grad()
    def predict(z):
        if len(z) == 0:
            return np.zeros((0,), np.float32)
        zn = torch.from_numpy((z - mean) / std)
        return net(zn).squeeze(-1).numpy()

    return predict


def print_line(name, tally_rows, thr, base_rows):
    f, got, of, parts = st.numbers(tally_rows, thr)
    rng = np.random.default_rng(0)
    k = rng.integers(0, len(tally_rows), (500, len(tally_rows)))
    a = np.array([(np.sum(x[0] > thr), np.sum(np.asarray(x[1]) > thr)) for x in tally_rows])
    b = np.array([(np.sum(x[0] > -np.inf), np.sum(np.asarray(x[1]) > -np.inf)) for x in base_rows])
    faces = np.array([len(x[2]) for x in tally_rows])
    gain = (a[k, 1].sum(1) - b[k, 1].sum(1)) / np.maximum(faces[k].sum(1), 1)
    pstr = '/'.join(f'{x / max(y, 1):.0%}' for x, y in parts)
    print(
        f'{name:46} {f:3} false  {got / max(of, 1):5.1%}  {pstr:13}  vs stock {np.percentile(gain, 2.5):+.1%}..{np.percentile(gain, 97.5):+.1%}'
    )


def eval_face_val(name, model, device):
    val = Wider('val', False)
    dets, truths = [], []
    for frames, gts in batches(val, 64):
        d, _ = run_v2_int(model, frames, device)
        dets += [x[:, :5] for x in d]
        truths += list(gts)
    r = score_detections(dets, truths)
    macs, ms = model.cost()
    print(
        f'VAL  {name:12} {macs:5.2f}M ~{ms:4.1f}ms  AP50 {r["ap50"]:.4f}  '
        f'R@0.1 {r["recall"]:.3f} ({r["recall_20"]:.3f}/{r["recall_40"]:.3f}/{r["recall_80"]:.3f})  '
        f'R@0.02 {r["strict"]:.3f}'
    )


def eval_face_inject(name, model, device, set1, set2, chooser_path=None):
    im1, t1, a1, s1, rc1, tbl = set1
    im2, t2, a2, s2, rc2, _ = set2
    hw1 = [enhanced_hardware(r, tbl) for r in rc1]
    hw2 = [enhanced_hardware(r, tbl) for r in rc2]
    d1, m1 = run_v2_int(model, im1, device)
    d2, m2 = run_v2_int(model, im2, device)

    # Size ratios calibrated ONLY on inject1
    ours1 = [
        [
            ((x1 + x2) * 0.5, (y1 + y2) * 0.5, np.sqrt(max((x2 - x1) * (y2 - y1), 1.0)))
            for x1, y1, x2, y2, sc in d[:, :5]
            if sc > 0.5
        ]
        for d in d1
    ]
    ratios = (st.usual_ratio(s1, t1), st.usual_ratio(ours1, t1))

    # Standalone int8 on inject2
    st_det2 = [
        [
            ((x1 + x2) * 0.5, (y1 + y2) * 0.5, np.sqrt(max((x2 - x1) * (y2 - y1), 1.0)) / ratios[1], float(sc))
            for x1, y1, x2, y2, sc in d[:, :5]
        ]
        for d in d2
    ]
    base2 = st.tally(s2, t2)[0]
    base1 = st.tally(s1, t1)[0]
    false1 = st.numbers(base1, -np.inf)[0]
    solo2 = st.tally(st_det2, t2)[0]
    print(f'\n--- {name} on held-out inject2 (ratios={ratios[0]:.3f}, {ratios[1]:.3f}) ---')
    print_line('stock', base2, -np.inf, base2)
    for ft in (19, 32):
        thr = st.level_for(solo2, ft)
        print_line(f'{name} standalone int8 @{ft}f', solo2, thr, base2)

    # Build places
    p1 = build_places_v2(s1, hw1, d1, m1, a1, ratios)
    p2 = build_places_v2(s2, hw2, d2, m2, a2, ratios)

    # 1) Linear fusion (6 classic features, fitted ONLY on inject1)
    lin_cols = [0, 1, 2, 3, 4, 5]
    x_tr, y_tr = rows_to_xy(p1, t1, range(len(p1)), lin_cols)
    lin_fn = fuse.fit(x_tr, y_tr)

    def apply_add_only(places, pred_fn, cols):
        out = []
        for rows in places:
            xm = feat_matrix(rows, cols)
            sc = pred_fn(xm)
            out.append(
                [(r['cx'], r['cy'], r['size'], float(s) + (2000.0 if r['stock'] else 0.0)) for r, s in zip(rows, sc)]
            )
        return out

    lin1 = st.tally(apply_add_only(p1, lin_fn, lin_cols), t1)[0]
    lin_thr = st.level_for(lin1, false1 + fu.EXTRA)
    lin2 = st.tally(apply_add_only(p2, lin_fn, lin_cols), t2)[0]
    print_line(f'{name} + hw linear (thr={lin_thr:.2f})', lin2, lin_thr, base2)

    # 2) Non-linear tiny MLP (11 enhanced features, CV weight-decay picked ONLY on inject1)
    enh_cols = list(range(11))
    fold = np.random.default_rng(0).permutation(len(p1)) % 5
    best_wd, best_rec = 0.05, -1.0
    for wd in (0.01, 0.05, 0.2):
        cv_rows = [None] * len(p1)
        for k in range(5):
            xf, yf = rows_to_xy(p1, t1, np.flatnonzero(fold != k), enh_cols)
            fn_k = fit_mlp(xf, yf, hidden=8, wd=wd, steps=400)
            for idx in np.flatnonzero(fold == k):
                xm = feat_matrix(p1[idx], enh_cols)
                sc = fn_k(xm)
                cv_rows[idx] = [
                    (r['cx'], r['cy'], r['size'], float(s) + (2000.0 if r['stock'] else 0.0))
                    for r, s in zip(p1[idx], sc)
                ]
        tr = st.tally(cv_rows, t1)[0]
        rec = st.numbers(tr, st.level_for(tr, false1 + fu.EXTRA))[1]
        if rec > best_rec:
            best_rec, best_wd = rec, wd
    xe_tr, ye_tr = rows_to_xy(p1, t1, range(len(p1)), enh_cols)
    mlp_fn = fit_mlp(xe_tr, ye_tr, hidden=8, wd=best_wd, steps=600)
    mlp1 = st.tally(apply_add_only(p1, mlp_fn, enh_cols), t1)[0]
    mlp_thr = st.level_for(mlp1, false1 + fu.EXTRA)
    mlp2 = st.tally(apply_add_only(p2, mlp_fn, enh_cols), t2)[0]
    print_line(f'{name} + hw MLP(wd={best_wd}, thr={mlp_thr:.2f})', mlp2, mlp_thr, base2)

    # 3) Optional chooser ablation (r16f_1.8_2)
    if chooser_path and Path(chooser_path).exists():
        import refine as rf

        ch_model, ctx, _ = rf.load_refine(chooser_path, str(device))

        @torch.no_grad()
        def run_chooser(images, places, base_fn):
            out = []
            for n, rows in enumerate(places):
                xm = feat_matrix(rows, lin_cols)
                sc = base_fn(xm)
                small = [i for i, r in enumerate(rows) if not r['stock'] and r['size'] < 30.0]
                ask = sorted(small, key=lambda i: -sc[i])[:5]
                ans = {}
                if ask:
                    boxes = torch.tensor(
                        [
                            [
                                rows[i]['cx'] - rows[i]['size'] * 0.5,
                                rows[i]['cy'] - rows[i]['size'] * 0.5,
                                rows[i]['cx'] + rows[i]['size'] * 0.5,
                                rows[i]['cy'] + rows[i]['size'] * 0.5,
                            ]
                            for i in ask
                        ],
                        dtype=torch.float32,
                        device=device,
                    )
                    fr = torch.from_numpy(images[n : n + 1]).to(device).float()
                    wh = torch.zeros(len(ask), dtype=torch.long, device=device)
                    lg, _ = rf.second_look(ch_model, ctx, fr, wh, boxes)
                    for i, v in zip(ask, lg.cpu().numpy()):
                        ans[i] = float(v)
                out.append((sc, ans))
            return out

        c1 = run_chooser(im1, p1, lin_fn)
        c2 = run_chooser(im2, p2, lin_fn)
        # Fit 2nd-stage logistic regression on inject1 asked places
        tx, ty = [], []
        for n, (sc, ans) in enumerate(c1):
            if not ans:
                continue
            order = sorted(range(len(p1[n])), key=lambda i: -(1000.0 * p1[n][i]['stock'] + sc[i]))
            kinds = {
                idx: k
                for idx, (_, k) in zip(
                    order,
                    st.judge(
                        [(p1[n][i]['cx'], p1[n][i]['cy'], p1[n][i]['size'], 1e6 - j) for j, i in enumerate(order)],
                        t1[n],
                        1.0,
                    )[0],
                )
            }
            for i, lv in ans.items():
                if kinds[i] >= 0:
                    tx.append([sc[i], lv, np.log(max(p1[n][i]['size'], 1.0))])
                    ty.append(float(kinds[i]))
        if tx:
            r2_fn = fuse.fit(np.array(tx), np.array(ty))

            def apply_ch(places, ch_res):
                res = []
                for rows, (sc, ans) in zip(places, ch_res):
                    d_out = []
                    for i, r in enumerate(rows):
                        if r['stock']:
                            d_out.append((r['cx'], r['cy'], r['size'], 2000.0 + float(sc[i])))
                        elif r['size'] >= 30.0:
                            d_out.append((r['cx'], r['cy'], r['size'], float(sc[i])))
                        elif i in ans:
                            s2_v = float(r2_fn(np.array([[sc[i], ans[i], np.log(max(r['size'], 1.0))]]))[0])
                            d_out.append((r['cx'], r['cy'], r['size'], s2_v))
                    res.append(d_out)
                return res

            ch1 = st.tally(apply_ch(p1, c1), t1)[0]
            ch_thr = st.level_for(ch1, false1 + fu.EXTRA)
            ch2 = st.tally(apply_ch(p2, c2), t2)[0]
            print_line(f'{name} + hw + r16f chooser (thr={ch_thr:.2f})', ch2, ch_thr, base2)


def eval_eyes_dev(face_models, eye_models, device, limit=None):
    print('\n=== Eye Localization Benchmark on dev (>=20 px faces, clear=flag 0, hard=flag 1) ===')
    dev_img = WiderV2('dev', False, limit=limit)
    yunet = YuNetTeacher().to(device).eval()

    def score_detector_eyes(label, get_dets_fn):
        errs_c, errs_h, sizes_c = [], [], []
        for frames, gts, g_eyes in batches_v2(dev_img, 64):
            dets = get_dets_fn(frames)
            for d, t, e in zip(dets, gts, g_eyes):
                m = (t[:, 4] == 0) & (e[:, 4] >= 0) & (e[:, 5] > 0.5) & (e[:, 6] > 0.5)
                if not m.any() or len(d) == 0:
                    continue
                tb, te, tf = t[m, :4], e[m, :4], e[m, 4]
                side = np.sqrt(np.maximum((tb[:, 2] - tb[:, 0]) * (tb[:, 3] - tb[:, 1]), 1.0))
                ok = side >= 20.0
                tb, te, tf, side = tb[ok], te[ok], tf[ok], side[ok]
                bx = d[:, :4]
                for k in range(len(tb)):
                    iw = np.clip(np.minimum(bx[:, 2], tb[k, 2]) - np.maximum(bx[:, 0], tb[k, 0]), 0, None)
                    ih = np.clip(np.minimum(bx[:, 3], tb[k, 3]) - np.maximum(bx[:, 1], tb[k, 1]), 0, None)
                    inter = iw * ih
                    ious = inter / ((bx[:, 2] - bx[:, 0]) * (bx[:, 3] - bx[:, 1]) + side[k] ** 2 - inter + 1e-6)
                    bi = int(ious.argmax())
                    if ious[bi] >= 0.5:
                        pe = d[bi, 5:9]
                        err1 = np.hypot(pe[0] - te[k, 0], pe[1] - te[k, 1]) / side[k] * 100.0
                        err2 = np.hypot(pe[2] - te[k, 2], pe[3] - te[k, 3]) / side[k] * 100.0
                        if tf[k] == 0:
                            errs_c.append((err1, err2))
                            sizes_c.append(side[k])
                        else:
                            errs_h.append((err1, err2))
        ec = np.array(errs_c).reshape(-1) if errs_c else np.zeros(0)
        eh = np.array(errs_h).reshape(-1) if errs_h else np.zeros(0)
        sc = np.repeat(sizes_c, 2) if sizes_c else np.zeros(0)
        if len(ec):
            by_sz = []
            for lo, hi in ((20, 40), (40, 80), (80, 999)):
                sm = (sc >= lo) & (sc < hi)
                by_sz.append(f'{np.median(ec[sm]):.1f}%' if sm.any() else '-')
            print(
                f'  {label:24} clear med {np.median(ec):4.1f}% (<=5%:{(ec <= 5).mean():4.0%}, <=10%:{(ec <= 10).mean():4.0%})  '
                f'20/40/80+: {" / ".join(by_sz):18}  hard med {np.median(eh) if len(eh) else 0:4.1f}%'
            )

    score_detector_eyes(
        'YuNet (ref)', lambda fr: yunet.detect(torch.from_numpy(fr).to(device).float(), floor=0.2, keep=50)
    )
    for name, m in face_models:
        score_detector_eyes(f'{name} joint int8', lambda fr, m=m: run_v2_int(m, fr, device)[0])

    # Dedicated EyeNet on upright & 90-deg rotated dev crops
    for name, em in eye_models:
        for mode, fturn in (('upright', False), ('rot90', 1)):
            ds = EyeDataset('dev', False, limit=limit, context=CONTEXT, force_turn=fturn)
            crops, tgts, sides = [], [], []
            for i in range(len(ds)):
                c, t, s = ds[i]
                crops.append(c)
                tgts.append(t)
                sides.append(s)
            crops = np.stack(crops)
            tgts = np.stack(tgts)
            sides = np.array(sides)
            preds = nv.int_forward(em, crops, device=device)
            e1 = np.hypot(preds[:, 0] - tgts[:, 0], preds[:, 1] - tgts[:, 1]) * CONTEXT * 100.0
            e2 = np.hypot(preds[:, 2] - tgts[:, 2], preds[:, 3] - tgts[:, 3]) * CONTEXT * 100.0
            cm = (tgts[:, 4] == 0) & (tgts[:, 5] > 0.5) & (tgts[:, 6] > 0.5) & (sides >= 20)
            hm = (tgts[:, 4] == 1) & (tgts[:, 5] > 0.5) & (tgts[:, 6] > 0.5) & (sides >= 20)
            ec = np.concatenate([e1[cm], e2[cm]])
            eh = np.concatenate([e1[hm], e2[hm]])
            sc = np.concatenate([sides[cm], sides[cm]])
            by_sz = [
                f'{np.median(ec[(sc >= lo) & (sc < hi)]):.1f}%' if ((sc >= lo) & (sc < hi)).any() else '-'
                for lo, hi in ((20, 40), (40, 80), (80, 999))
            ]
            print(
                f'  {name + " " + mode:24} clear med {np.median(ec):4.1f}% (<=5%:{(ec <= 5).mean():4.0%}, <=10%:{(ec <= 10).mean():4.0%})  '
                f'20/40/80+: {" / ".join(by_sz):18}  hard med {np.median(eh) if len(eh) else 0:4.1f}%'
            )


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--face', nargs='*', default=[])
    p.add_argument('--eye', nargs='*', default=[])
    p.add_argument('--chooser', type=Path, default=RUNS / 'chooser2' / 'r16f_1.8_2.qat.pt')
    p.add_argument('--skip-val', action='store_true')
    p.add_argument('--skip-inject', action='store_true')
    p.add_argument('--skip-eyes', action='store_true')
    p.add_argument('--eye-limit', type=int)
    a = p.parse_args()

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    face_models = []
    for name in a.face:
        run = RUNS / name
        ckpt = run / 'qat.pt' if (run / 'qat.pt').exists() else run / 'best.pt'
        m = load_v2(ckpt, device)
        if not next(iter(m.layers.values())).quant:
            m.fuse().limit(move=True)
        face_models.append((name, m))
    eye_models = []
    for name in a.eye:
        run = RUNS / name
        ckpt = run / 'qat.pt' if (run / 'qat.pt').exists() else run / 'best.pt'
        m = load_eye(ckpt, device)
        if not next(iter(m.layers.values())).quant:
            m.fuse().limit(move=True)
        eye_models.append((name, m))

    if not a.skip_val and face_models:
        print('=== WIDER FACE val (4610 faces, exact int8) ===')
        for name, m in face_models:
            eval_face_val(name, m, device)

    if not a.skip_inject and face_models:
        set1 = load_inject(*SETS[0])
        set2 = load_inject(*SETS[1])
        for name, m in face_models:
            eval_face_inject(name, m, device, set1, set2, a.chooser)

    if not a.skip_eyes and (face_models or eye_models):
        eval_eyes_dev(face_models, eye_models, device, limit=a.eye_limit)


if __name__ == '__main__':
    main()
