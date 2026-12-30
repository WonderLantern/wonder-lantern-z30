# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Export trained BirdNet (QNN2) and BirdEyeNet (QNN1) checkpoints, verify ARM parity, and run negative FP tests.

python research/detect/bird/export_bird.py --bird b4m b7m --eye be16 be24 --verify-arm --neg-test
"""

import argparse
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

HERE = Path(__file__).resolve().parent
DETECT = HERE.parent
sys.path[:0] = [str(HERE), str(DETECT), str(DETECT / 'face')]

import eval_bird as eb  # noqa: E402
import net_bird as nb  # noqa: E402
import qnn  # noqa: E402

RUNS = HERE / 'runs'
DEFAULT_NEG = DETECT / 'face' / 'data' / 'inject2' / 'pictures.npy'
# Calibrated from real Z30 live-view measurements: v2_9m (14.94M insns -> 97.1 ms), v2_5m (10.23M insns -> 64.2 ms)
NS_PER_INSN_LIVE = 6.4


def model_to_qnn_net(model, is_bird=True):
    if is_bird:
        channels, height, width = model.input_shape
        shape = (height, width, channels)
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


@torch.no_grad()
def _beye_int_head(model, x_u8):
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
        if kind == nb.ADD_SIGNED:
            t[name] = (a + t[ins[1]] - 128.0).clamp(0.0, 255.0)
        else:
            c = model.layers[name].conv
            w, m, b = ints_t[name]
            acc = F.conv2d(a, w, None, c.stride, c.padding, c.dilation, c.groups).round().long()
            t[name] = ((acc * m + b) >> qnn.SHIFT).clamp(0, 255).double()
    return t['head'][0].permute(1, 2, 0).to(torch.uint8).numpy()


def export_bird_qnn(run_name):
    ckpt = eb.resolve_ckpt(run_name)
    model = eb.load_fused_bird(ckpt, device='cpu')
    net = model_to_qnn_net(model, is_bird=True)

    frame = qnn.test_frame()
    x = _unshuffle_np(frame, 4)
    tensors = qnn.run(net, x)
    got_pt = nb.int_forward_bird(model, frame[None], device='cpu')
    for name, pt_t in zip(net['outputs'], got_pt):
        q_arr = tensors[name].astype(np.uint8)
        pt_arr = pt_t[0].permute(1, 2, 0).numpy()
        diffs = int((q_arr != pt_arr).sum())
        max_d = int(np.abs(q_arr.astype(int) - pt_arr.astype(int)).max())
        assert diffs == 0, f'{run_name} {name}: {diffs} diffs vs int_forward_bird (max {max_d})'

    blob, info = qnn.pack(net, tensors)
    out = RUNS / run_name / 'bird.qnn'
    out.write_bytes(blob)
    head = struct.unpack_from(qnn.HEAD, blob)
    magic_s = struct.pack('<I', head[0]).decode('ascii', 'replace')
    print(
        f'Exported {out}: {len(blob):,} B, magic={head[0]:#x} ("{magic_s}"), '
        f'arena={head[3]:,} B, macs={head[13] / 1e6:.2f}M, hash={head[14]:#010x} (0 diffs vs int_forward_bird)'
    )
    return out, net, tensors, blob, info


def export_beye_qnn(run_name):
    ckpt = eb.resolve_ckpt(run_name)
    model, ctx = eb.load_fused_beye(ckpt, device='cpu')
    net = model_to_qnn_net(model, is_bird=False)

    frame = qnn.test_frame()
    crop = frame[60:108, 150:198]
    x = _unshuffle_np(crop, 2)
    tensors = qnn.run(net, x)
    u8_pt = _beye_int_head(model, crop[None])
    q_arr = tensors['head'].astype(np.uint8)
    diffs = int((q_arr != u8_pt).sum())
    assert diffs == 0, f'{run_name} head: {diffs} diffs vs exact int forward'

    blob, info = qnn.pack(net, tensors)
    out = RUNS / run_name / 'bird_eye.qnn'
    out.write_bytes(blob)
    head = struct.unpack_from(qnn.HEAD, blob)
    magic_s = struct.pack('<I', head[0]).decode('ascii', 'replace')
    print(
        f'Exported {out}: {len(blob):,} B, magic={head[0]:#x} ("{magic_s}"), '
        f'arena={head[3]:,} B, macs={head[13] / 1e6:.2f}M, hash={head[14]:#010x}, ctx={ctx} (0 diffs vs int forward)'
    )
    return out, net, tensors, blob, info


def verify_arm(exports):
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = qnn.build(tmp)
    print(f'\n=== Unicorn ARM Thumb qnn_run Verification (code={len(code)} B) ===')
    for label, net, tensors, blob, info in exports:
        arena_need = struct.unpack_from('<I', blob, 12)[0]
        emu = qnn.Emu(code, syms)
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
        est_live_ms = insns * NS_PER_INSN_LIVE / 1e6
        print(
            f'  {label:6s}: 0 byte diffs, hash={got_h:#010x}, {macs / 1e6:.2f}M MACs, '
            f'{insns / 1e6:.2f}M ARM insns ({insns / macs:.2f}/MAC), arena={arena_need:,} B, '
            f'est live Z30 ~{est_live_ms:.1f} ms'
        )


def run_neg_test(neg_path, pairs, gate=0.5):
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    pics = np.load(neg_path)
    print(f'\n=== Real-Z30 Negative FP Test ({neg_path.name}, n={len(pics)} bird-free frames, device={device}) ===')
    for bird_name, eye_name in pairs:
        bird = eb.load_fused_bird(eb.resolve_ckpt(bird_name), device=device)
        eye, ctx = eb.load_fused_beye(eb.resolve_ckpt(eye_name), device=device)
        dets_s1 = []
        bs = 64
        for i in range(0, len(pics), bs):
            chunk = pics[i : i + bs]
            u8_heads = nb.int_forward_bird(bird, chunk, device=device)
            floats = nb.int_bird_heads_to_float(u8_heads, device=device)
            dets_s1 += nb.detect_bird(floats, floor=0.10)
        # Run Stage 2 on all candidates >= 0.30 (fast and reflects real firmware gating)
        dets_check = [d[d[:, 4] >= 0.30] if len(d) else d for d in dets_s1]
        _, kept_m = eb.refine_dets_with_eye(pics, dets_check, eye, ctx, device=device, bird_gate=gate)

        parts = []
        for thr in (0.30, 0.50, 0.70):
            s1_frames = sum(1 for d in dets_s1 if len(d) and (d[:, 4] >= thr).any())
            s1_boxes = sum(int((d[:, 4] >= thr).sum()) for d in dets_s1 if len(d))
            s2_frames = sum(1 for d, m in zip(dets_check, kept_m) if len(d) and ((d[:, 4] >= thr) & m).any())
            s2_boxes = sum(int(((d[:, 4] >= thr) & m).sum()) for d, m in zip(dets_check, kept_m) if len(d))
            parts.append(
                f'thr={thr:.2f}: S1 {s1_frames}/{len(pics)} ({s1_boxes} boxes) -> '
                f'S2 {s2_frames}/{len(pics)} ({s2_boxes} boxes)'
            )
        print(f'  {bird_name}+{eye_name} (gate={gate:.2f}):')
        for line in parts:
            print(f'    {line}')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--bird', nargs='*', default=[])
    p.add_argument('--eye', nargs='*', default=[])
    p.add_argument('--verify-arm', action='store_true')
    p.add_argument('--neg-test', action='store_true')
    p.add_argument('--neg-path', type=Path, default=DEFAULT_NEG)
    p.add_argument('--bird-gate', type=float, default=0.5)
    a = p.parse_args()

    exports = []
    for name in a.bird:
        exports.append((name, *export_bird_qnn(name)[1:]))
    for name in a.eye:
        exports.append((name, *export_beye_qnn(name)[1:]))
    if a.verify_arm and exports:
        verify_arm(exports)
    if a.neg_test:
        pairs = []
        if 'b4m' in a.bird and 'be16' in a.eye:
            pairs.append(('b4m', 'be16'))
        if 'b7m' in a.bird and 'be24' in a.eye:
            pairs.append(('b7m', 'be24'))
        if not pairs and a.bird and a.eye:
            pairs = [(b, e) for b, e in zip(a.bird, a.eye)]
        run_neg_test(a.neg_path, pairs, gate=a.bird_gate)


if __name__ == '__main__':
    main()
