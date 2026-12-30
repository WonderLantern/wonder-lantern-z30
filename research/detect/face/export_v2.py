# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Export FaceNetV2 + EyeNet QAT checkpoints to Z30 QNN binaries, fit FFU1/CHS1, and verify parity.

  python research/detect/face/export_v2.py --face v2_5m v2_9m --eye eye_e16
  python research/detect/face/export_v2.py --face v2_5m v2_9m --eye eye_e16 --verify-arm

All fusion weights, chooser weights, and thresholds are fitted STRICTLY on inject1 and
evaluated frozen on inject2 (zero leakage).
"""

import argparse
import json
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import candidates as cd  # noqa: E402
import fuse  # noqa: E402
import fusion as fu  # noqa: E402
import inject_test as it  # noqa: E402
import net_v2 as nv  # noqa: E402
import qnn  # noqa: E402
import refine as rf  # noqa: E402
import screen_test as st  # noqa: E402
from train_eye import load_eye  # noqa: E402
from train_v2 import load_v2  # noqa: E402

RUNS = HERE / 'runs'
SETS = (('inject1', 'raw1.npz'), ('inject2', 'fuse2.npz'))
HEADS_V2 = ((32, 48, 128), (16, 24, 256), (8, 12, 512))  # (rows, cols, cell_size_x16) for s8, s16, s32


def model_to_qnn_net(model, is_face=True):
    """Convert a fused FaceNetV2 or EyeNet into a research/detect/qnn.py net dict."""
    if is_face:
        shape = (64, 96, 16)
        outputs = ['head8', 'head16', 'head32']
    else:
        shape = (24, 24, 4)
        outputs = ['head']
    ops = []
    for name, kind, ins in model.steps:
        o = dict(type=kind, name=name, ins=list(ins), oc=None, stride=1, dil=1)
        if name in model.layers:
            layer = model.layers[name]
            ints = layer.integers()
            # (oc, ic_g, k, k) -> (oc, k, k, ic_g) -> (oc, -1) matching qnn.pack_weights()
            w = torch.from_numpy(ints['w']).permute(0, 2, 3, 1).reshape(ints['w'].shape[0], -1).numpy()
            o.update(
                oc=layer.conv.out_channels,
                stride=layer.conv.stride[0],
                dil=layer.conv.dilation[0],
                w=w,
                M=ints['M'],
                B=ints['B'],
            )
        ops.append(o)
    return dict(name=model.config, shape=shape, ops=ops, outputs=outputs)


def _unshuffle_np(img_u8, r):
    t = F.pixel_unshuffle(torch.from_numpy(np.ascontiguousarray(img_u8))[None, None], r)[0]
    return t.permute(1, 2, 0).numpy().astype(np.int64)


def export_face_qnn(run_name):
    run_dir = RUNS / run_name
    ckpt = run_dir / 'qat.pt'
    model = load_v2(ckpt, device='cpu')
    model.eval().fuse().limit(move=True)
    net = model_to_qnn_net(model, is_face=True)

    frame = qnn.test_frame()
    x = _unshuffle_np(frame, 4)
    tensors = qnn.run(net, x)
    got_pt = nv.int_forward(model, frame[None], device='cpu')
    for name, pt_t in zip(net['outputs'], got_pt):
        q_arr = tensors[name].astype(np.uint8)
        pt_arr = pt_t[0].permute(1, 2, 0).numpy()
        diffs = int((q_arr != pt_arr).sum())
        max_d = int(np.abs(q_arr.astype(int) - pt_arr.astype(int)).max())
        assert diffs == 0, f'{run_name} {name}: {diffs} diffs vs int_forward (max {max_d})'

    blob, info = qnn.pack(net, tensors)
    out = run_dir / 'face.qnn'
    out.write_bytes(blob)
    head = struct.unpack_from(qnn.HEAD, blob)
    print(
        f'Exported {out}: {len(blob):,} bytes, magic={head[0]:#x} ("QNN2"), '
        f'arena={head[3]:,} bytes, macs={head[13] / 1e6:.2f}M, hash={head[14]:#010x} (0 diffs vs int_forward)'
    )
    return out, net, tensors, blob, info


def export_eye_qnn(run_name):
    run_dir = RUNS / run_name
    ckpt = run_dir / 'qat.pt'
    model = load_eye(ckpt, device='cpu')
    model.eval().fuse().limit(move=True)
    net = model_to_qnn_net(model, is_face=False)

    frame = qnn.test_frame()
    crop = frame[60:108, 150:198]
    x = _unshuffle_np(crop, 2)
    tensors = qnn.run(net, x)
    # Compare raw uint8 head directly via _eye_int_head
    u8_pt = _eye_int_head(model, crop[None])
    q_arr = tensors['head'].astype(np.uint8)
    diffs = int((q_arr != u8_pt).sum())
    assert diffs == 0, f'{run_name} head: {diffs} diffs vs PyTorch int forward'

    blob, info = qnn.pack(net, tensors)
    out = run_dir / 'eye.qnn'
    out.write_bytes(blob)
    head = struct.unpack_from(qnn.HEAD, blob)
    print(
        f'Exported {out}: {len(blob):,} bytes, magic={head[0]:#x} ("QNN1"), '
        f'arena={head[3]:,} bytes, macs={head[13] / 1e6:.2f}M, hash={head[14]:#010x} (0 diffs vs int_forward)'
    )
    return out, net, tensors, blob, info


@torch.no_grad()
def _eye_int_head(model, x_u8):
    ints = {k: layer.integers() for k, layer in model.layers.items()}
    ints_t = {
        k: (
            torch.from_numpy(v['w']).double(),
            torch.from_numpy(v['M']).long().view(1, -1, 1, 1),
            torch.from_numpy(v['B']).long().view(1, -1, 1, 1),
        )
        for k, v in ints.items()
    }
    part = torch.from_numpy(np.ascontiguousarray(x_u8)).double()
    t = {'input': F.pixel_unshuffle(part[:, None], 2)}
    for name, kind, ins in model.steps:
        a = t[ins[0]]
        if kind == nv.ADD_SIGNED:
            t[name] = (a + t[ins[1]] - 128.0).clamp(0.0, 255.0)
        else:
            c = model.layers[name].conv
            w, m, b = ints_t[name]
            acc = F.conv2d(a, w, None, c.stride, c.padding, c.dilation, c.groups).round().long()
            t[name] = ((acc * m + b) >> qnn.SHIFT).clamp(0, 255).double()
    return t['head'][0].permute(1, 2, 0).to(torch.uint8).numpy()


def decode_v2_int(outs):
    """Exact integer decoder matching face_fuse.c for 3-head 12-channel QNN2 models.

    outs: [head8 (32, 48, 12), head16 (16, 24, 12), head32 (8, 12, 12)] uint8 arrays.
    Returns list of (cx, cy, hw, hh, score) in 1/16 px and score x 256.
    """
    cells = []
    for k, ((rows, cols, cell), o) in enumerate(zip(HEADS_V2, outs)):
        for y in range(rows):
            for x in range(cols):
                cells.append((o[y, x], x * cell + cell // 2, y * cell + cell // 2, k))
    order = sorted(range(len(cells)), key=lambda i: -int(cells[i][0][0]))[: fu.TOP]
    kept = []
    for i in order:
        o, x, y, k = cells[i]
        v = [int(z) for z in o[:5]]
        score = (v[0] * 4096 + 127) // 255 - 2048
        if score <= fu.FLOOR or len(kept) == fu.KEEP:
            break
        dx, dy = int(fu.OFFSET[v[1]]), int(fu.OFFSET[v[2]])
        hw, hh = int(fu.HALF[v[3]]), int(fu.HALF[v[4]])
        if k == 0:
            dx >>= 1
            dy >>= 1
            hw >>= 1
            hh >>= 1
        elif k == 2:
            dx <<= 1
            dy <<= 1
            hw <<= 1
            hh <<= 1
        box = (x + dx, y + dy, hw, hh, score)
        if all(20 * a < 9 * b for a, b in (fu.overlap(box, prev) for prev in kept)):
            kept.append(box)
    return kept


def heads_v2(images_u8, run_name):
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model = load_v2(RUNS / run_name / 'qat.pt', device=device)
    model.eval().fuse().limit(move=True)
    u8_heads = nv.int_forward(model, images_u8, device=device)
    return [h.permute(0, 2, 3, 1).numpy() for h in u8_heads]


def gather_v2(folder, out_npz, run_name):
    raw = np.load(out_npz)['raw']
    tables = cd.Tables()
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    pictures = np.load(folder / 'pictures.npy', mmap_mode='r')
    truth = json.loads((folder / 'truth.json').read_text())
    images, truths, areas, stock, kept = it.prepare(pictures, truth, results)
    frames = np.stack(images)
    ours = [decode_v2_int(o) for o in zip(*heads_v2(frames, run_name))]
    found = [fu.hardware(raw[n, -1].tobytes(), tables) for n in kept]
    sizes = [[(b[0] / 16, b[1] / 16, np.sqrt(4 * b[2] * b[3]) / 16) for b in f if b[4] > 0] for f in ours]
    ratios = [round(4096 / st.usual_ratio(d, truths)) for d in (stock, sizes)]
    rows = [fu.places(*a, ratios) for a in zip(stock, found, ours, areas)]
    return frames, rows, truths, stock, ratios


def fit_fusion_and_chooser(run_name, check_path, looks=5, below=30.0):
    run_dir = RUNS / run_name
    print(f'\n=== Fitting FFU1 & CHS1 strictly on inject1 for {run_name} ===')
    f1, r1, t1, s1, ratios = gather_v2(HERE / 'data' / SETS[0][0], HERE / 'data' / 'results' / SETS[0][1], run_name)
    f2, r2, t2, s2, _ = gather_v2(HERE / 'data' / SETS[1][0], HERE / 'data' / 'results' / SETS[1][1], run_name)

    def _tally_scores(rows, scores, truths, threshold, add_only=True):
        return st.tally([fu.choose(r, sc, threshold, add_only) for r, sc in zip(rows, scores)], truths)[0]

    base1 = st.tally(s1, t1)[0]
    false1 = st.numbers(base1, -np.inf)[0]
    base2 = st.tally(s2, t2)[0]

    # 5-fold CV on inject1 to pick fusion threshold
    fold = np.random.default_rng(0).permutation(len(r1)) % 5
    cv_scores = [None] * len(r1)
    for k in range(5):
        w = fu.fit(r1, t1, np.flatnonzero(fold != k))
        for n in np.flatnonzero(fold == k):
            cv_scores[n] = [fu.score(r, w) for r in r1[n]]
    levels = np.arange(-512, 1024, 16)
    f_thr = next(
        (
            int(v)
            for v in levels
            if st.numbers(_tally_scores(r1, cv_scores, t1, v, True), -np.inf)[0] <= false1 + fu.EXTRA
        ),
        256,
    )
    weights = fu.fit(r1, t1)
    fu_path = run_dir / 'fusion.bin'
    fu_path.write_bytes(fu.pack(weights, ratios, f_thr))
    print(
        f'Wrote {fu_path} ({fu_path.stat().st_size} bytes): thr={f_thr / 256:.2f}, '
        f'weights={(weights / 4096).round(2).tolist()}, ratios={[round(4096 / r, 3) for r in ratios]}'
    )

    # Evaluate fusion.bin frozen on inject2
    fu.report('inject2 stock', s2, t2, base2)
    sc2_fu = [[fu.score(r, weights) for r in rows] for rows in r2]
    fu.report(
        f'inject2 {run_name} fusion (thr={f_thr / 256:.2f})',
        [fu.choose(r, sc, f_thr, True) for r, sc in zip(r2, sc2_fu)],
        t2,
        base2,
    )

    # Fit chooser.bin strictly on inject1 using r16f_1.8_2
    qnn_path = Path(str(check_path).replace('.qat.pt', '.qnn'))
    if not check_path.exists() or not qnn_path.exists():
        print(f'Skipping chooser.bin (missing {check_path} or {qnn_path})')
        return
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model, context, _ = rf.load_refine(check_path, device)
    chooser = dict(looks=looks, below=round(below * 16), context=round(context * 4096))

    def _run_looks(frames, rows, w_of):
        firsts = [[fu.score(r, w_of(n)) for r in rr] for n, rr in enumerate(rows)]
        asked = [fu.due(rr, ff, chooser) for rr, ff in zip(rows, firsts)]
        cuts = [fu.cut(frames[n], *rows[n][i][:3], chooser['context']) for n, a in enumerate(asked) for i in a]
        got = iter(fu.look(cuts, model))
        return firsts, [{i: next(got) for i in a} for a in asked]

    def _kinds(rows, firsts, truths):
        out = []
        for n, (rr, ff) in enumerate(zip(rows, firsts)):
            order = np.array([f / 256 + 1000 * r[fu.STOCK] for r, f in zip(rr, ff)])
            idx = np.argsort(-order, kind='stable')
            kk = np.full(len(rr), -1)
            if len(idx):
                det = [(rr[j][fu.CX] / 16, rr[j][fu.CY] / 16, rr[j][fu.SIZE] / 16, order[j]) for j in idx]
                kk[idx] = [k for _, k in st.judge(det, truths[n], 1.0)[0]]
            out.append(kk)
        return out

    def _table(rows, firsts, answers, truths):
        ks = _kinds(rows, firsts, truths)
        tbl = [
            (n, i, firsts[n][i], v, fu.log2(rows[n][i][fu.SIZE]), ks[n][i])
            for n, a in enumerate(answers)
            for i, v in a.items()
        ]
        return np.array([x for x in tbl if x[5] >= 0])

    def _fit_crule(t):
        f = fuse.fit(t[:, 2:5] / 256, t[:, 5].astype(float))
        zero = f(np.zeros((1, 3)))[0]
        return np.round(np.array([*(f(np.eye(3)) - zero), zero]) * 4096).astype(int).tolist()

    parts = [fu.fit(r1, t1, np.flatnonzero(fold != k)) for k in range(5)]
    f_cv, a_cv = _run_looks(f1, r1, lambda n: parts[fold[n]])
    tbl_cv = _table(r1, f_cv, a_cv, t1)
    c_rules = [_fit_crule(tbl_cv[fold[tbl_cv[:, 0]] != k]) for k in range(5)]
    sc1_ch = [fu.second(r, f_cv[n], a_cv[n], dict(chooser, weights=c_rules[fold[n]])) for n, r in enumerate(r1)]
    c_thr = next(
        (int(v) for v in levels if st.numbers(_tally_scores(r1, sc1_ch, t1, v, True), -np.inf)[0] <= false1 + fu.EXTRA),
        f_thr,
    )

    f_all, a_all = _run_looks(f1, r1, lambda n: weights)
    chooser['threshold'] = c_thr
    chooser['weights'] = _fit_crule(_table(r1, f_all, a_all, t1))

    ch_path = run_dir / 'chooser.bin'
    ch_path.write_bytes(fu.pack_chooser(**chooser, network=qnn_path.read_bytes()))
    print(f'Wrote {ch_path} ({ch_path.stat().st_size} bytes): thr={c_thr / 256:.2f}, weights={chooser["weights"]}')

    f2_all, a2_all = _run_looks(f2, r2, lambda n: weights)
    sc2_ch = [fu.second(r, f2_all[n], a2_all[n], chooser) for n, r in enumerate(r2)]
    fu.report(
        f'inject2 {run_name} + chooser (thr={c_thr / 256:.2f})',
        [fu.choose(r, sc, c_thr, True) for r, sc in zip(r2, sc2_ch)],
        t2,
        base2,
    )


def verify_arm(exports):
    """Run exported .qnn binaries through ARM Thumb qnn_run in Unicorn and count instructions."""
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = qnn.build(tmp)
    print(f'\n=== Unicorn ARM Thumb qnn_run Verification (code={len(code)} bytes) ===')
    for label, net, tensors, blob, info in exports:
        arena_need = struct.unpack_from('<I', blob, 12)[0]
        emu = qnn.Emu(code, syms)
        # Expand MODEL / ARENA mappings if larger than default 256 KB
        if len(blob) > 0x40000:
            emu.u.mem_map(emu.MODEL + 0x40000, ((len(blob) - 0x40000) + 0xFFFF) & ~0xFFFF)
        if arena_need + 64 > 0x40000:
            emu.u.mem_map(emu.ARENA + 0x40000, ((arena_need + 64 - 0x40000) + 0xFFFF) & ~0xFFFF)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA + info['at']['input'], tensors['input'].astype(np.uint8).tobytes())
        _, insns = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, len(net['ops']))
        for name in net['outputs']:
            want = tensors[name].astype(np.uint8).tobytes()
            got = bytes(emu.u.mem_read(emu.ARENA + info['at'][name], len(want)))
            assert got == want, f'ARM mismatch on {label} {name}!'
        got_h = emu.call('qnn_hash', emu.MODEL, emu.ARENA)[0]
        want_h = qnn.output_hash(tensors, net)
        assert got_h == want_h, f'ARM hash mismatch on {label}: {got_h:#x} != {want_h:#x}'
        macs = struct.unpack_from(qnn.HEAD, blob)[13]
        print(
            f'  {label:8s}: 0 byte diffs, hash={got_h:#010x}, {macs / 1e6:.2f}M MACs, '
            f'{insns / 1e6:.2f}M ARM insns ({insns / macs:.2f}/MAC), arena={arena_need:,} B'
        )


def usb_run_and_compare(run_name, set_dir, out_npz, check_path, limit=1000, hold=4, add=True, score_only=False):
    """Inject pictures into the live Z30 over USB, record hardware results, and verify bit-exact parity."""
    pics = np.load(set_dir / 'pictures.npy', mmap_mode='r')[:limit]
    if score_only:
        z = np.load(out_npz)
        raw = z['raw']
        print(f'Loaded {out_npz}: {len(raw)} pictures (offline score-only)')
    else:
        cam = it.usb()
        w = cam.words(fu.WORDS + 24)
        if w[fu.STATE] != 1:
            raise SystemExit(f'Our detector is not running on the camera (state {w[fu.STATE]:#x})')
        prev_mode = w[fu.MODE]
        cam.put(fu.MODE, 2 if add else 1)
        try:
            raw, words = it.run(cam, pics, hold)
        finally:
            cam.put(fu.MODE, prev_mode)
        out_npz.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out_npz, raw=raw, words=words)
        end_w = cam.words(fu.WORDS + 24)
        print(
            f'\nSaved {out_npz}: {len(raw)} pictures | total looks={end_w[fu.LOOKED]}, '
            f'look_max={end_w[fu.LOOK_MAX]}us, cut_max={end_w[fu.CUT_MAX]}us, late={end_w[fu.LATE]}'
        )

    run_dir = RUNS / run_name
    fused = fu.unpack((run_dir / 'fusion.bin').read_bytes())
    chooser, second_net = None, None
    ch_file = run_dir / 'chooser.bin'
    if ch_file.exists() and check_path.exists():
        chooser = fu.unpack_chooser(ch_file.read_bytes())
        second_net = rf.load_refine(check_path, 'cuda' if torch.cuda.is_available() else 'cpu')[0]
        fused['threshold'] = chooser['threshold']

    tables_ = cd.Tables()
    truth = json.loads((set_dir / 'truth.json').read_text())
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    images, truths, areas, stock, kept = it.prepare(pics, truth, results)
    records = {n: fu.record(raw[n, -1].tobytes()) for n in kept}
    stock = [s[: records[n]['had']] if records[n] else s for n, s in zip(kept, stock)]
    outs = list(zip(*heads_v2(np.stack(images), run_name))) if images else []

    same = dict(network=0, boxes=0, places=0, scores=0)
    hash_diffs = []
    looked = short = looks = 0
    times = []
    chosen = []
    asked = dict(stock=[0, 0], ours=[0, 0])
    for n, out, area, image in zip(kept, outs, areas, images):
        r = records[n]
        if r is None or r['state'] != 1:
            short += 1
            chosen.append([])
            continue
        for side, faces, eyes in (
            ('stock', r['had'], 0 < r['eyes'] <= r['had']),
            ('ours', r['added'] * (r['had'] == 0), r['eyes'] > r['had']),
        ):
            asked[side][0] += faces > 0
            asked[side][1] += bool(faces and eyes)
        times.append([r[k] for k in ('hook', 'prep', 'run', 'decode', 'age')])
        chosen.append(fu.choose([p[:7] for p in r['place']], [p[7] for p in r['place']], fused['threshold'], True))
        if r['hash'] == fu.output_hash(out):
            same['network'] += 1
        else:
            hash_diffs.append(n)
        ours = decode_v2_int(out)
        same['boxes'] += r['box'] == ours
        if r['had'] <= 8 and r['places'] <= fu.RECORDED:
            looked += 1
            rows = fu.places(
                results[n][-1]['items'][: r['had']],
                fu.hardware(raw[n, -1].tobytes(), tables_),
                ours,
                area,
                fused['ratios'],
            )
            if add:
                # add() flips best->stock = 1 in-place before fuse_record() writes F->place
                same['places'] += len(r['place']) == len(rows) and all(
                    (p[:3] + p[4:7]) == (q[:3] + q[4:7]) for p, q in zip(r['place'], rows)
                )
            else:
                same['places'] += [p[:7] for p in r['place']] == rows
            scores, answers = [fu.score(p, fused['weights']) for p in rows], {}
            if chooser is not None:
                asked_for = fu.due(rows, scores, chooser)
                answers = dict(
                    zip(
                        asked_for,
                        fu.look([fu.cut(image, *rows[i][:3], chooser['context']) for i in asked_for], second_net),
                    )
                )
                scores = fu.second(rows, scores, answers, chooser)
            looks += len(answers)
            same['scores'] += [p[7] for p in r['place']] == scores and r['looks'] == answers

    ok_n = len(kept) - short
    print(f'{len(raw)} pictures, {len(kept)} sound, {short} without our boxes.')
    print(
        f'Exact parity vs PC: network {same["network"]}/{ok_n}, boxes {same["boxes"]}/{ok_n}, '
        f'places {same["places"]}/{looked}, scores {same["scores"]}/{looked}'
    )
    if hash_diffs:
        print(f'  WARNING: network hash diffs on {len(hash_diffs)} pictures: {hash_diffs[:20]}')
    if times:
        for name, v in zip(
            ('hook, us', 'frame laid out, us', 'network+eye, us', 'boxes, us', 'age, detections'), np.array(times).T
        ):
            print(f'  {name:20} middle {np.median(v):6.0f}   95 % {np.percentile(v, 95):6.0f}   most {v.max():6.0f}')
    if chooser is not None:
        print(f'  {looks} second looks')
    print(
        f'  eyes found: {asked["stock"][1]}/{asked["stock"][0]} stock-face pictures, '
        f'{asked["ours"][1]}/{asked["ours"][0]} ours-only pictures'
    )
    if truths:
        base = st.tally(stock, truths)[0]
        fu.report('stock', stock, truths, base)
        fu.report(f'camera: stock kept + {run_name} (thr={fused["threshold"] / 256:.2f})', chosen, truths, base)
    if same['boxes'] != ok_n:
        raise SystemExit(f'HARDWARE BOX MISMATCH: boxes {same["boxes"]}/{ok_n}')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--face', nargs='*', default=[])
    p.add_argument('--eye', nargs='*', default=[])
    p.add_argument('--chooser-ckpt', type=Path, default=RUNS / 'chooser2' / 'r16f_1.8_2.qat.pt')
    p.add_argument('--skip-fusion', action='store_true')
    p.add_argument('--verify-arm', action='store_true')
    p.add_argument('--usb-run', help='Run live USB injection test for this v2 model name on connected Z30')
    p.add_argument('--set', type=Path, default=HERE / 'data' / 'inject2')
    p.add_argument('--out', type=Path)
    p.add_argument('--limit', type=int, default=1000)
    p.add_argument('--hold', type=int, default=4)
    p.add_argument('--add', action='store_true')
    p.add_argument('--score-only', action='store_true')
    a = p.parse_args()

    if a.usb_run:
        out = a.out or (HERE / 'data' / 'results' / f'{a.usb_run}_hw{a.limit}.npz')
        usb_run_and_compare(a.usb_run, a.set, out, a.chooser_ckpt, a.limit, a.hold, a.add, a.score_only)
        return

    exports = []
    for run in a.face:
        _, net, tensors, blob, info = export_face_qnn(run)
        exports.append((run, net, tensors, blob, info))
        if not a.skip_fusion:
            fit_fusion_and_chooser(run, a.chooser_ckpt)
    for run in a.eye:
        _, net, tensors, blob, info = export_eye_qnn(run)
        exports.append((run, net, tensors, blob, info))
    if a.verify_arm and exports:
        verify_arm(exports)


if __name__ == '__main__':
    main()
