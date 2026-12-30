# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""COCO val2017 real-Z30 USB injection benchmark for BirdNet (b7m) + BirdEyeNet (be24).

python research/detect/bird/inject_bird.py make
python research/detect/bird/inject_bird.py build-patch
python research/detect/bird/inject_bird.py run
"""

import argparse
import binascii
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
DETECT = HERE.parent
ROOT = DETECT.parents[1]
sys.path[:0] = [str(HERE), str(DETECT), str(DETECT / 'face'), str(ROOT / 'src')]

COCO_DIR = DETECT / 'car' / 'data'
VAL_DIR = COCO_DIR / 'val2017'
ANN_PATH = COCO_DIR / 'annotations' / 'instances_val2017.json'
SET_DIR = HERE / 'data' / 'inject_bird'
MODULE_DIR = DETECT / 'modules' / 'bird_inject'
B7M_QNN = HERE / 'runs' / 'b7m' / 'bird.qnn'
BE24_QNN = HERE / 'runs' / 'be24' / 'bird_eye.qnn'

STRIDE, ROWS = 384, 256
WIN_X, WIN_Y, WIN_W, WIN_H = 32, 14, 320, 228
GREY = 110
PICTURE = STRIDE * ROWS
RESULT = 512
FRAMES = 4
HDR = 0x100
SENT, HOLD, DONE, SEEN, REPLACED, DAMAGED, LAST_CMD, BIRD_STATE = range(8, 16)


VARIANTS = {
    '0': (1, 'v1', 'bird_b7m_be24_hw250.npz'),
    '1': (2, '320', 'bird_v2_hw250.npz'),
    'targeted': (3, 'target', 'bird_targeted_hw250.npz'),
    'small_eye': (4, 'small', 'bird_small_eye_hw250.npz'),
    'small_eye_fixed': (5, 'small-fixed', 'bird_small_fixed_hw250.npz'),
    'small_eye_02_fixed': (6, 'small-02-fixed', 'bird_small_02_fixed_hw250.npz'),
    'eye_xy': (7, 'eye-xy', 'bird_eye_xy_hw250.npz'),
    'sparse': (8, 'sparse', 'bird_sparse_hw250.npz'),
    'sparse_fast': (9, 'sparse-fast', 'bird_sparse_fast_hw250.npz'),
    'body': (10, 'body', 'bird_body_hw250.npz'),
    'body_fast': (11, 'body-fast', 'bird_body_fast_hw250.npz'),
    'body_one': (12, 'body-one', 'bird_body_one_hw250.npz'),
    'body_skip': (13, 'body-skip', 'bird_body_skip_hw250.npz'),
    'p2': (14, 'p2', 'bird_p2_hw250.npz'),
    'dense': (15, 'dense', 'bird_dense_hw250.npz'),
    'rank': (16, 'rank', 'bird_rank_hw250.npz'),
    'kd': (17, 'kd', 'bird_kd_hw250.npz'),
    'guard': (18, 'guard', 'bird_guard_hw250.npz'),
    'real': (19, 'real', 'bird_real_hw250.npz'),
    'flow': (21, 'flow', 'bird_flow_hw250.npz'),
    'wide': (20, 'wide', 'bird_wide_hw250.npz'),
}
MODE = os.environ.get('WL_BIRD_320') or '0'
VERSION, BUILD_NAME, RESULT_NAME = VARIANTS[MODE]
FIXED = MODE.endswith('_fixed')
RETRAINED = FIXED or MODE == 'small_eye'
TARGETED = RETRAINED or MODE in (
    'targeted',
    'eye_xy',
    'sparse',
    'sparse_fast',
    'body',
    'body_fast',
    'body_one',
    'body_skip',
    'p2',
    'dense',
    'rank',
    'kd',
    'guard',
    'real',
    'wide',
    'flow',
)
COMPACT = MODE != '0'
OUT_NPZ = HERE / 'data' / 'results' / RESULT_NAME
if COMPACT:
    MODEL_DIR = HERE / ('runs_v2/small_eye_01' if RETRAINED else 'runs_v2/local01/full')
    if MODE == 'small_eye_02_fixed':
        MODEL_DIR = HERE / 'runs_v2/small_eye_02'
    B7M_QNN = MODEL_DIR / 'b7m_320/bird.qnn'
    BE24_QNN = MODEL_DIR / 'be24/bird_eye.qnn'
    if MODE in ('guard', 'real', 'wide', 'flow'):
        B7M_QNN = HERE / 'runs_v2/kd01/guard/bird.qnn'
    if MODE == 'kd':
        MODEL_DIR = HERE / 'runs_v2/kd01/selected'
        B7M_QNN = MODEL_DIR / 'b7m_320/bird.qnn'
    if MODE == 'eye_xy':
        BE24_QNN = HERE / 'runs_v2/eye_xy_01/be24/bird_eye.qnn'


def make_dataset(set_dir=SET_DIR, n_neg=125, seed=42):
    ann = json.loads(ANN_PATH.read_text())
    bird_cat = next(c['id'] for c in ann['categories'] if c['name'] == 'bird')
    img_info = {im['id']: im for im in ann['images']}
    bird_boxes = {}
    for a in ann['annotations']:
        if a['category_id'] == bird_cat and not a.get('iscrowd'):
            x, y, w, h = a['bbox']
            bird_boxes.setdefault(a['image_id'], []).append([x, y, x + w, y + h])

    bird_ids = sorted(i for i in bird_boxes if (VAL_DIR / img_info[i]['file_name']).exists())
    rng = np.random.default_rng(seed)
    all_neg = sorted(i for i in img_info if i not in bird_boxes and (VAL_DIR / img_info[i]['file_name']).exists())
    neg_ids = sorted(rng.choice(all_neg, size=min(n_neg, len(all_neg)), replace=False).tolist())

    # Interleave bird and non-bird images deterministically
    chosen = [(i, True) for i in bird_ids] + [(i, False) for i in neg_ids]
    pics = np.full((len(chosen), ROWS, STRIDE), GREY, dtype=np.uint8)
    truth = []
    total_boxes = 0
    for idx, (img_id, is_bird) in enumerate(chosen):
        im_meta = img_info[img_id]
        im = Image.open(VAL_DIR / im_meta['file_name']).convert('L')
        iw, ih = im.size
        scale = min(WIN_W / iw, WIN_H / ih)
        nw, nh = max(1, round(iw * scale)), max(1, round(ih * scale))
        ox = WIN_X + (WIN_W - nw) // 2
        oy = WIN_Y + (WIN_H - nh) // 2
        resized = im.resize((nw, nh), Image.Resampling.BILINEAR)
        pics[idx, oy : oy + nh, ox : ox + nw] = np.asarray(resized, dtype=np.uint8)
        mapped = []
        if is_bird:
            for x1, y1, x2, y2 in bird_boxes[img_id]:
                bx1 = float(ox + x1 * scale)
                by1 = float(oy + y1 * scale)
                bx2 = float(ox + x2 * scale)
                by2 = float(oy + y2 * scale)
                if min(bx2 - bx1, by2 - by1) >= 12.0:
                    mapped.append([bx1, by1, bx2, by2])
            total_boxes += len(mapped)
        truth.append(
            dict(
                image_id=img_id,
                file_name=im_meta['file_name'],
                is_bird=is_bird,
                boxes=mapped,
            )
        )

    set_dir.mkdir(parents=True, exist_ok=True)
    np.save(set_dir / 'pictures.npy', pics)
    (set_dir / 'truth.json').write_text(json.dumps(truth, indent=2))
    print(
        f'Saved {set_dir}: {len(bird_ids)} real bird images ({total_boxes} boxes >=12px) + {len(neg_ids)} non-bird images'
    )


def build_module_blob():
    from z30_extensions.features.photo import face_v2

    env = os.environ.copy()
    extra = face_v2._find_tool_dirs()
    if extra:
        env['PATH'] = os.pathsep.join(extra + [env.get('PATH', '')])
    sh_exe = shutil.which('sh', path=env.get('PATH')) or 'sh'
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'bird_inject.bin'
        extra_flags = []
        if MODE in (
            'body',
            'body_fast',
            'body_one',
            'body_skip',
            'p2',
            'dense',
            'rank',
            'kd',
            'guard',
            'real',
            'wide',
            'flow',
        ):
            import export_body

            export_body.header(HERE / 'runs_v2/body01', Path(tmp) / 'sparse_weights.h')
            extra_flags = ['-DBIRD_BODY', '-DQNN_EXPAND_PAIR', '-I' + Path(tmp).as_posix()]
            if MODE in (
                'body_fast',
                'body_one',
                'body_skip',
                'p2',
                'dense',
                'rank',
                'kd',
                'guard',
                'real',
                'wide',
                'flow',
            ):
                extra_flags = ['-DBIRD_BODY', '-DBIRD_PROTECT_LARGE', '-DQNN_UNROLL', '-I' + Path(tmp).as_posix()]
            if MODE in ('body_one', 'body_skip', 'p2', 'dense', 'rank', 'kd', 'guard', 'real', 'wide', 'flow'):
                extra_flags.append('-DBIRD_ONE')
            if MODE in ('p2', 'dense', 'rank', 'kd', 'guard', 'real', 'wide', 'flow'):
                import export_p2

                export_p2.header(Path(tmp) / 'p2_weights.h')
                extra_flags.append('-DBIRD_P2')
            if MODE in ('rank', 'kd', 'guard', 'real', 'wide', 'flow'):
                import export_rank

                peak = HERE / 'runs_v2/kd01/peak4.qnn' if MODE in ('kd', 'guard', 'real', 'wide', 'flow') else None
                tail = HERE / 'runs_v2/kd01/guard/tail.qnn' if MODE in ('guard', 'real', 'wide', 'flow') else None
                field = HERE / 'runs_v2/field01/qat.qnn' if MODE in ('real', 'wide', 'flow') else None
                wide = HERE / 'runs_v2/wide01/wide.qnn' if MODE in ('wide', 'flow') else None
                export_rank.header(Path(tmp) / 'rank_weights.h', peak, tail, field, wide)
                if wide:
                    extra_flags.append('-DBIRD_WIDE')
                if MODE == 'flow':
                    import flow_train

                    flow_train.header(Path(tmp) / 'flow_weights.h')
                    extra_flags.append('-DBIRD_FLOW')
                if field:
                    extra_flags.append('-DBIRD_FIELD')
                if tail:
                    extra_flags.append('-DBIRD_KD_GUARD')
                if peak:
                    extra_flags.append('-DBIRD_KD')
                extra_flags.extend(['-DBIRD_RANK', '-DQNN_FIRST_PAIR'])
            if MODE == 'dense':
                import export_dense

                export_dense.header(Path(tmp) / 'dense_weights.h')
                extra_flags.append('-DBIRD_DENSE')
            if MODE == 'body_skip':
                extra_flags.append('-DBIRD_SKIP_DUP')
        if MODE in ('sparse', 'sparse_fast'):
            import export_sparse

            export_sparse.header(HERE / 'runs_v2/sparse01', Path(tmp) / 'sparse_weights.h')
            extra_flags = ['-DBIRD_SPARSE', '-I' + Path(tmp).as_posix()]
            if MODE == 'sparse_fast':
                extra_flags.append('-DBIRD_SPARSE_FAST')
        if RETRAINED:
            cut = (126, 132, 128) if FIXED else json.loads((MODEL_DIR / 'validation.json').read_text())['cut']
            assert len(cut) == 3 and all(type(x) is int and 96 <= x <= 255 for x in cut)
            extra_flags = [f'-DBIRD_{k}_MIN={x}u' for k, x in zip(('SMALL', 'NORMAL', 'RESCUE'), cut)]
        subprocess.run(
            [sh_exe, str(MODULE_DIR / 'build.sh'), str(out), '-DBIRD_REMOTE', f'-DBIRD_INJECT_VERSION={VERSION}']
            + extra_flags
            + (['-DBIRD_TARGETED'] if TARGETED else [])
            + (['-DBIRD_320'] if COMPACT else []),
            check=True,
            env=env,
            stdout=subprocess.DEVNULL,
        )
        return out.read_bytes()


def build_patch(out_dir=ROOT / 'build' / 'card-bird-inject'):
    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import dsp_log

    eg = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    resident = card.build_resident(eg)
    code = build_module_blob()
    data = (B7M_QNN.read_bytes(), BE24_QNN.read_bytes())
    patch, _ = card.link_standalone(
        eg,
        resident,
        lambda p: dsp_log.add(p, code, 'bird_inject', store=True, data=data, remote=True),
        'bird-inject',
        init_count=4,
    )
    print(card._restore_check(eg, resident, patch, (), True))
    blob = card.pack(patch)
    target = Path(out_dir) / 'Z30' / 'WL.PATCH'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(blob)
    crc = binascii.crc32(blob) & 0xFFFFFFFF
    print(
        f'Built {target}: {len(blob):,} B, CRC32={crc:#010x}, resident_id={resident.identity:#010x}, code={len(code):,} B'
    )
    return target


def parse_result(raw_bytes):
    r = struct.unpack_from('<24I', raw_bytes, 0)
    t = struct.unpack_from('<12I', raw_bytes, 24 * 4)
    dets = []
    for i in range(min(t[6], 4)):
        d = struct.unpack_from('<8I', raw_bytes, (24 + 16 + i * 8) * 4)
        dets.append(
            dict(
                cx=d[0] / 16.0,
                cy=d[1] / 16.0,
                size=d[2] / 16.0,
                ex=d[3] / 16.0,
                ey=d[4] / 16.0,
                score=d[5],
                is_bird=d[6],
                eye_ok=bool(d[7]),
            )
        )
    stock_items = []
    for i in range(min(r[5], 8)):
        w0, w1 = r[8 + 2 * i], r[9 + 2 * i]
        stock_items.append((w0 & 0xFFFF, w0 >> 16, w1 & 0xFFFF, w1 >> 16))
    return dict(
        state=r[0],
        cmd=r[1],
        bad=r[2],
        w=r[3] & 0xFFFF,
        h=r[3] >> 16,
        copy_us=r[4],
        stock_had=r[5],
        stock_eyes=r[6],
        ctx_flags=r[7],
        stock_items=stock_items,
        id=t[0],
        hash=t[1],
        run_us=t[2],
        eye_us=t[3],
        hook_us=t[4],
        s1_n=t[5],
        s2_n=t[6],
        added=t[7],
        added_eyes=t[8],
        dets=dets,
    )


def _match_boxes(preds, gt_boxes):
    """preds: [(cx, cy, size)], gt_boxes: [[x1, y1, x2, y2]]. Center inside GT & size within 2x."""
    hit = [False] * len(gt_boxes)
    fp = 0
    for cx, cy, sz in preds:
        best_j = -1
        best_d = 1e9
        for j, (x1, y1, x2, y2) in enumerate(gt_boxes):
            if hit[j]:
                continue
            gs = float(np.sqrt(max((x2 - x1) * (y2 - y1), 1.0)))
            if x1 <= cx <= x2 and y1 <= cy <= y2 and 0.35 * gs <= sz <= 3.0 * gs:
                d = (cx - (x1 + x2) / 2) ** 2 + (cy - (y1 + y2) / 2) ** 2
                if d < best_d:
                    best_d, best_j = d, j
        if best_j >= 0:
            hit[best_j] = True
        else:
            fp += 1
    return hit, fp


def score_results(pics, truth, raw, verify_hash_n=10):
    parsed = [parse_result(raw[i, -1].tobytes()) for i in range(len(raw))]
    cmds = {p['cmd'] for p in parsed if p['cmd']}
    print(f'\nCommands seen: {[hex(c) for c in sorted(cmds)]} (0x92c0=Animal, 0x9100=People)')
    damaged = sum(1 for p in parsed if p['bad'])
    print(f'Integrity: {len(parsed)} images, damaged={damaged}')

    # Hardware timing
    run_ms = np.array([p['run_us'] for p in parsed if p['run_us']]) / 1e3
    eye_ms = np.array([p['eye_us'] for p in parsed if p['eye_us']]) / 1e3
    hook_ms = np.array([p['hook_us'] for p in parsed if p['hook_us']]) / 1e3
    if len(run_ms):
        total_ms = np.array([p['run_us'] + p['eye_us'] for p in parsed if p['run_us']]) / 1e3
        print('Z30 hardware timing:')
        print(f'  S1 + S2  : med={np.median(total_ms):.1f} ms  p95={np.percentile(total_ms, 95):.1f} ms')
        print(
            f'  b7m  (S1): med={np.median(run_ms):.1f} ms  p95={np.percentile(run_ms, 95):.1f} ms  max={run_ms.max():.1f} ms'
        )
        print(
            f'  be24 (S2): med={np.median(eye_ms):.1f} ms  p95={np.percentile(eye_ms, 95):.1f} ms  max={eye_ms.max():.1f} ms'
        )
        print(
            f'  hook pub : med={np.median(hook_ms):.3f} ms  p95={np.percentile(hook_ms, 95):.3f} ms  max={hook_ms.max():.3f} ms'
        )

    # Bit-exact hash check vs CPU qnn.run on first verify_hash_n images
    if verify_hash_n > 0:
        import eval_bird as eb
        import export_bird as exb
        import qnn
        import torch
        import torch.nn.functional as F

        if COMPACT:
            import usb_v2_check

            model = usb_v2_check.model('b7m_320', MODEL_DIR)
            pics = pics[:, 16:240, 32:352]
        else:
            model = eb.load_fused_bird(eb.resolve_ckpt('b7m'), device='cpu')
        net = exb.model_to_qnn_net(model, is_bird=True)
        matched = 0
        for i in range(min(verify_hash_n, len(pics))):
            x = (
                F.pixel_unshuffle(torch.from_numpy(np.ascontiguousarray(pics[i]))[None, None], 4)[0]
                .permute(1, 2, 0)
                .numpy()
                .astype(np.int64)
            )
            tensors = qnn.run(net, x)
            want = qnn.output_hash(tensors, net)
            if parsed[i]['hash'] == want:
                matched += 1
        print(f'Bit-exact QNN2 hash parity vs CPU int64 qnn.run: {matched}/{min(verify_hash_n, len(pics))}')

    # Some bird images contain only boxes below the 12 px annotation cutoff.
    eligible = sum(bool(t['boxes']) for t in truth if t['is_bird'])

    def _match_center(preds, gt_boxes):
        hit = [False] * len(gt_boxes)
        for cx, cy, _sz, _eye in preds:
            for j, (x1, y1, x2, y2) in enumerate(gt_boxes):
                if not hit[j] and x1 <= cx <= x2 and y1 <= cy <= y2:
                    hit[j] = True
                    break
        return hit

    def eval_pred(fn, center_only=True):
        tp_all = gt_all = 0
        bins = {'small(<40)': [0, 0], 'mid(40-80)': [0, 0], 'large(80+)': [0, 0]}
        img_hit = img_tot = 0
        neg_fp_img = neg_tot = neg_fp_box = 0
        eye_on_hit = 0
        for tr, p in zip(truth, parsed):
            preds = fn(p)
            if tr['is_bird']:
                img_tot += 1
                if center_only:
                    hit = _match_center(preds, tr['boxes'])
                else:
                    hit, _ = _match_boxes([(d[0], d[1], d[2]) for d in preds], tr['boxes'])
                if any(hit):
                    img_hit += 1
                    if any(d[3] for d in preds):
                        eye_on_hit += 1
                for ok, (x1, y1, x2, y2) in zip(hit, tr['boxes']):
                    sz = float(np.sqrt(max((x2 - x1) * (y2 - y1), 1.0)))
                    bn = 'small(<40)' if sz < 40 else ('mid(40-80)' if sz < 80 else 'large(80+)')
                    bins[bn][1] += 1
                    bins[bn][0] += int(ok)
                    gt_all += 1
                    tp_all += int(ok)
            else:
                neg_tot += 1
                if preds:
                    neg_fp_img += 1
                    neg_fp_box += len(preds)
        return dict(
            tp=tp_all,
            gt=gt_all,
            bins=bins,
            img_hit=img_hit,
            img_tot=img_tot,
            eye_on_hit=eye_on_hit,
            neg_fp_img=neg_fp_img,
            neg_tot=neg_tot,
            neg_fp_box=neg_fp_box,
        )

    on_dev_bird_added = sum(1 for tr, p in zip(truth, parsed) if tr['is_bird'] and p['added'] > 0)
    on_dev_bird_eyes = sum(1 for tr, p in zip(truth, parsed) if tr['is_bird'] and p['added_eyes'] > 0)
    on_dev_neg_added = sum(1 for tr, p in zip(truth, parsed) if not tr['is_bird'] and p['added'] > 0)
    print(
        f'On-device ctx+0x1C4 added: bird_imgs={on_dev_bird_added}/{sum(t["is_bird"] for t in truth)} '
        f'(eyes={on_dev_bird_eyes}/{max(1, on_dev_bird_added)}), neg_imgs={on_dev_neg_added}/{sum(not t["is_bird"] for t in truth)}'
    )

    s_stock = eval_pred(lambda p: [(cx, cy, sz, p['stock_eyes'] > 0) for cx, cy, sz, _ in p['stock_items']])
    s1, s2 = (132, 100) if COMPACT else (128, 160)
    s_sweet = eval_pred(
        lambda p: [
            (d['cx'], d['cy'], d['size'], d['eye_ok'])
            for d in p['dets']
            if TARGETED or (d['score'] >= s1 and d['is_bird'] >= s2)
        ]
    )
    s_hold = eval_pred(
        lambda p: [
            (d['cx'], d['cy'], d['size'], d['eye_ok']) for d in p['dets'] if d['score'] >= 124 and d['is_bird'] >= 140
        ]
    )

    for label, s in (
        ('Stock camera (as-is)', s_stock),
        ('Targeted 320' if TARGETED else f'Ours b7m+be24 ({s1}/{s2})', s_sweet),
        *(() if COMPACT else (('Ours b7m+be24 hold (124/140)', s_hold),)),
    ):
        bstr = ' / '.join(f'{k}: {v[0]}/{v[1]} ({100 * v[0] / max(1, v[1]):.1f}%)' for k, v in s['bins'].items())
        print(f'\n[{label}]')
        print(
            f'  Bird-image hit : {s["img_hit"]}/{s["img_tot"]} ({100 * s["img_hit"] / max(1, s["img_tot"]):.1f}%) | eye on hit: {s["eye_on_hit"]}/{max(1, s["img_hit"])} ({100 * s["eye_on_hit"] / max(1, s["img_hit"]):.1f}%)'
        )
        if eligible:
            print(f'  Eligible images: {s["img_hit"]}/{eligible} ({100 * s["img_hit"] / eligible:.1f}%)')
        print(f'  Box recall     : {s["tp"]}/{s["gt"]} ({100 * s["tp"] / max(1, s["gt"]):.1f}%) | {bstr}')
        print(
            f'  Non-bird FP    : {s["neg_fp_img"]}/{s["neg_tot"]} ({100 * s["neg_fp_img"] / max(1, s["neg_tot"]):.1f}%, {s["neg_fp_box"]} boxes)'
        )


def run_usb(set_dir=SET_DIR, out_npz=OUT_NPZ, limit=250, hold=4, score_only=False):
    pics = np.load(set_dir / 'pictures.npy')[:limit]
    truth = json.loads((set_dir / 'truth.json').read_text())[:limit]
    if score_only:
        raw = np.load(out_npz)['raw']
    else:
        import inject_test as it

        suffix = chr(ord('A') + VERSION - 10) if VERSION >= 10 else str(VERSION)
        it.MAGIC = f'BRDINJ{suffix}\0'.encode('ascii')
        cam = it.usb()
        w = cam.words(16)
        assert tuple(w[:2]) == struct.unpack('<2I', it.MAGIC), f'Unexpected magic: {[hex(x) for x in w[:2]]}'
        assert w[BIRD_STATE] == 1, f'bird_init failed: {w[BIRD_STATE]:#x}'
        slots, slot_bytes, hdr, pic_bytes, res_bytes, frames = w[2:8]
        print(f'Connected bird_inject: slots={slots}, state={w[BIRD_STATE]}, cmd={w[LAST_CMD]:#x}')
        done0 = w[DONE]
        if (
            w[SENT] != done0
            or not 2 <= slots <= 168
            or tuple(w[3:8]) != (PICTURE + FRAMES * RESULT, HDR, PICTURE, RESULT, FRAMES)
        ):
            raise RuntimeError('Unexpected or busy injection buffer')
        last_progress = time.monotonic()
        cam.put(HOLD, hold)
        raw = np.zeros((len(pics), frames, res_bytes), dtype=np.uint8)
        sent = 0
        done = 0
        t0 = time.monotonic()
        while done < len(pics):
            w = cam.words(16)
            now_done = w[DONE] - done0
            if now_done > done:
                last_progress = time.monotonic()
            if now_done > sent or time.monotonic() - last_progress > 20:
                raise RuntimeError('Injection timeout or invalid counter')
            while done < now_done and done < len(pics):
                at = hdr + ((done0 + done) % slots) * slot_bytes + pic_bytes
                raw[done] = np.frombuffer(cam.read(at, frames * res_bytes), np.uint8).reshape(frames, res_bytes)
                done += 1
            while sent < len(pics) and sent - done < slots - 1:
                at = hdr + ((done0 + sent) % slots) * slot_bytes
                cam.write(at, pics[sent].tobytes())
                sent += 1
                cam.put(SENT, done0 + sent)
            if done < len(pics):
                time.sleep(0.01)
            print(f'\r  {done}/{len(pics)} done ({time.monotonic() - t0:.1f}s)', end='', flush=True)
        print()
        out_npz.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out_npz, raw=raw)
        print(f'Saved {out_npz}')
    score_results(pics, truth, raw)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('make')
    sub.add_parser('build-patch')
    r = sub.add_parser('run')
    r.add_argument('--limit', type=int, default=250)
    r.add_argument('--hold', type=int, default=4)
    r.add_argument('--score-only', action='store_true')
    a = p.parse_args()
    if a.cmd == 'make':
        make_dataset()
    elif a.cmd == 'build-patch':
        build_patch(ROOT / 'build' / f'bird-{BUILD_NAME}-remote')
    else:
        run_usb(limit=a.limit, hold=a.hold, score_only=a.score_only)


if __name__ == '__main__':
    main()
