# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Two-stage int8 bird + bird-eye detection models for Nikon Z30 (EXPEED 6, SMLAD).

  python research/detect/bird/net_bird.py

Stage 1 (`BirdNet`):
  Full 384 x 256 grayscale frame -> pixel_unshuffle(4) -> 64 x 96 x 16,
  Stride-8/16/32 TFPN with signed-centered residuals and RepDW depthwise blocks.
  12-channel head:
    [body_logit, dx, dy, log_w, log_h,
     head_dx, head_dy, head_log_s,
     eye_dx, eye_dy, eye_vis, head_vis]

Stage 2 (`BirdEyeNet`):
  48 x 48 grayscale crop centered on the predicted head square (context = 1.6x)
  -> pixel_unshuffle(2) -> 24 x 24 x 4 -> 6 x 6 head (center 2 x 2 averaged).
  8-channel head:
    [eye_x, eye_y, eye_vis, head_dx, head_dy, head_log_s, is_bird_logit, unused]

Reuses the unified integer QNN building blocks from `research/detect/face/net_v2.py`.
All spatial feature maps have even H * W to satisfy qnn_pw2 packing.
"""

import copy
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

DETECT_DIR = Path(__file__).resolve().parents[1]
if str(DETECT_DIR / 'face') not in sys.path:
    sys.path.insert(0, str(DETECT_DIR / 'face'))

from net_v2 import (  # noqa: E402
    ADD_SIGNED,
    SHIFT,
    STEP,
    STRIDES,
    TOP,
    UPADD_SIGNED,
    ConvV2,
    _BaseV2,
    _quant_head,
    grid,
    iou_eiou as iou_eiou,
    to_input_eye,
    to_input_face,
)

# Stage 1 12-channel head:
# [body_logit, dx, dy, log_w, log_h, head_dx, head_dy, head_log_s, eye_dx, eye_dy, eye_vis, head_vis]
LO_BIRD = (-8.0, -2.0, -2.0, -1.5, -1.5, -4.0, -4.0, -1.5, -4.0, -4.0, -6.0, -6.0)
HI_BIRD = (8.0, 2.0, 2.0, 2.5, 2.5, 4.0, 4.0, 2.5, 4.0, 4.0, 6.0, 6.0)

# Stage 2 8-channel head:
# [eye_x, eye_y, eye_vis, head_dx, head_dy, head_log_s, is_bird_logit, unused]
LO_BEYE = (-0.6, -0.6, -6.0, -0.5, -0.5, -0.8, -8.0, 0.0)
HI_BEYE = (0.6, 0.6, 6.0, 0.5, 0.5, 0.8, 8.0, 1.0)

BIRD_CONFIGS = {
    'b4m': dict(c=(16, 28, 52), n=(1, 2, 2), f=(16, 16)),
    'b7m': dict(c=(20, 36, 68), n=(1, 3, 2), f=(24, 20)),
    # Compact 320x224 research students. Flow's auxiliary heads depend on b7m's internal layout.
    'fast': dict(c=(8, 16, 32), n=(1, 2, 2), f=(12, 8)),
    'mid': dict(c=(12, 20, 40), n=(1, 2, 2), f=(16, 12)),
}

BEYE_CONFIGS = {
    'be16': dict(stem=16, c1=28, n1=1, c2=56, n2=3),
    'be24': dict(stem=24, c1=40, n1=2, c2=80, n2=3),
    'swift': dict(stem=12, c1=20, n1=1, c2=36, n2=2),
}

# Re-export input converters under bird-friendly names
to_input_bird = to_input_face
to_input_beye = to_input_eye


class BirdNet(_BaseV2):
    """Stride 8/16/32 int8 bird body + head + primary eye detector on 384 x 256 grayscale frames."""

    def __init__(self, config='b4m', rep=True, size=(384, 256)):
        super().__init__()
        cfg = BIRD_CONFIGS[config]
        c1, c2, c3 = cfg['c']
        n1, n2, n3 = cfg['n']
        f4, f3 = cfg['f']
        self.config = config
        w, h = size
        if min(w, h) <= 0 or w % 32 or h % 32 or (w // 32 * (h // 32)) % 2:
            raise ValueError(f'unsupported QNN spatial dimensions {size}')
        self.size = (w, h)
        self.inputs = 16
        self.input_shape = (16, h // 4, w // 4)
        self.steps = []
        self.layers = nn.ModuleDict()

        # Stem: (16, 64, 96) -> (c1, 32, 48) [stride 8]
        last = self._dwsep('stem', 'input', 16, c1, stride=2, rep=rep)
        for i in range(n1):
            last = self._dwsep(f's1_{i}', last, c1, c1, res=True, rep=rep)
        s8 = last

        # Stage 2: (c1, 32, 48) -> (c2, 16, 24) [stride 16]
        last = self._dwsep('s2_0', last, c1, c2, stride=2, rep=rep)
        for i in range(1, n2 + 1):
            last = self._dwsep(f's2_{i}', last, c2, c2, dil=2 if i == n2 else 1, res=True, rep=rep)
        s16 = last

        # Stage 3: (c2, 16, 24) -> (c3, 8, 12) [stride 32]
        last = self._dwsep('s3_0', last, c2, c3, stride=2, rep=rep)
        for i in range(1, n3 + 1):
            last = self._dwsep(f's3_{i}', last, c3, c3, dil=2 if i == n3 else 1, res=True, rep=rep)
        s32 = last

        # 3-scale TFPN neck with signed-centered top-down fusion
        self._add_conv('p5_lat', ConvV2(c3, f4, 1), s32)
        self._add_conv('p5_up', ConvV2(f4, f4, 1, signed=True), 'p5_lat')
        self._add_conv('s16_lat', ConvV2(c2, f4, 1), s16)
        self.steps.append(('fpn4', UPADD_SIGNED, ('s16_lat', 'p5_up')))
        p4 = self._dwsep('p4', 'fpn4', f4, f4, rep=rep)

        self._add_conv('p4_up', ConvV2(f4, f3, 1, signed=True), p4)
        if c1 != f3:
            self._add_conv('s8_lat', ConvV2(c1, f3, 1), s8)
            s8_src = 's8_lat'
        else:
            s8_src = s8
        self.steps.append(('fpn3', UPADD_SIGNED, (s8_src, 'p4_up')))
        p3 = self._dwsep('p3', 'fpn3', f3, f3, rep=rep)

        self.neck_names = (p3, p4, 'p5_lat')
        self.head_names = ('head8', 'head16', 'head32')
        self._add_conv('head8', ConvV2(f3, 12, head=True, lo=LO_BIRD, hi=HI_BIRD), p3)
        self._add_conv('head16', ConvV2(f4, 12, head=True, lo=LO_BIRD, hi=HI_BIRD), p4)
        self._add_conv('head32', ConvV2(f4, 12, head=True, lo=LO_BIRD, hi=HI_BIRD), 'p5_lat')

        with torch.no_grad():
            for h in self.head_names:
                self.layers[h].conv.weight.mul_(0.1)
                self.layers[h].conv.bias.copy_(torch.tensor([-4.0] + [0.0] * 11))

    def forward(self, x, return_feats=False):
        t = {'input': x}
        for name, kind, ins in self.steps:
            a = t[ins[0]]
            if kind == ADD_SIGNED:
                t[name] = (a + t[ins[1]]).clamp(0.0, TOP)
            elif kind == UPADD_SIGNED:
                up = F.interpolate(t[ins[1]], scale_factor=2, mode='nearest')
                t[name] = (a + up).clamp(0.0, TOP)
            else:
                t[name] = self.layers[name](a)
        q = self.layers['head8'].quant
        outs = [_quant_head(t[h], LO_BIRD, HI_BIRD, q) for h in self.head_names]
        if return_feats:
            return outs, [t[n] for n in self.neck_names]
        return outs


class BirdEyeNet(_BaseV2):
    """Lightweight 48 x 48 int8 bird-head refiner + eye localizer + birdness verifier."""

    def __init__(self, config='be16', rep=True):
        super().__init__()
        cfg = BEYE_CONFIGS[config]
        st, c1, n1, c2, n2 = cfg['stem'], cfg['c1'], cfg['n1'], cfg['c2'], cfg['n2']
        self.config = config
        self.size = (48, 48)
        self.inputs = 4
        self.input_shape = (4, 24, 24)
        self.steps = []
        self.layers = nn.ModuleDict()

        # (4, 24, 24) -> (st, 12, 12)
        self._add_conv('stem', ConvV2(4, st, 3, stride=2), 'input')
        # Stage 1: (c1, 12, 12)
        last = self._dwsep('s1_0', 'stem', st, c1, stride=1, rep=rep)
        for i in range(1, n1 + 1):
            last = self._dwsep(f's1_{i}', last, c1, c1, res=True, rep=rep)
        # Stage 2: (c2, 6, 6) [36 pixels, even for qnn_pw2]
        last = self._dwsep('s2_0', last, c1, c2, stride=2, rep=rep)
        for i in range(1, n2 + 1):
            last = self._dwsep(f's2_{i}', last, c2, c2, dil=2 if i == n2 else 1, res=True, rep=rep)
        self._add_conv('head', ConvV2(c2, 8, head=True, lo=LO_BEYE, hi=HI_BEYE), last)
        with torch.no_grad():
            self.layers['head'].conv.weight.mul_(0.1)
            self.layers['head'].conv.bias.zero_()

    def forward(self, x):
        t = {'input': x}
        for name, kind, ins in self.steps:
            a = t[ins[0]]
            if kind == ADD_SIGNED:
                t[name] = (a + t[ins[1]]).clamp(0.0, TOP)
            else:
                t[name] = self.layers[name](a)
        o = _quant_head(t['head'], LO_BEYE, HI_BEYE, self.layers['head'].quant)
        # Average center 2 x 2 cells [2:4, 2:4]
        return o[:, :, 2:4, 2:4].mean(dim=(2, 3))


@torch.no_grad()
def _int_exec(model, x_u8, unshuffle_r, out_names, bs, device=None):
    if isinstance(x_u8, np.ndarray):
        x = torch.from_numpy(np.ascontiguousarray(x_u8))
    else:
        x = x_u8
    if device is None:
        device = next(model.parameters()).device
    # Export computes per-channel scales on CPU. CUDA float division by 127
    # can differ by one ULP and change the final QNN integer multipliers.
    layers = model.layers
    if next(model.parameters()).device.type != 'cpu':
        layers = copy.deepcopy(layers).cpu()
    ints = {k: layer.integers() for k, layer in layers.items()}
    ints_t = {
        k: (
            torch.from_numpy(v['w']).to(device=device, dtype=torch.float64),
            torch.from_numpy(v['M']).to(device=device, dtype=torch.long).view(1, -1, 1, 1),
            torch.from_numpy(v['B']).to(device=device, dtype=torch.long).view(1, -1, 1, 1),
        )
        for k, v in ints.items()
    }
    outs = [[] for _ in out_names]
    for i in range(0, len(x), bs):
        part = x[i : i + bs].to(device=device, dtype=torch.float64)
        t = {'input': F.pixel_unshuffle(part[:, None], unshuffle_r)}
        for name, kind, ins in model.steps:
            a = t[ins[0]]
            if kind == ADD_SIGNED:
                t[name] = (a + t[ins[1]] - 128.0).clamp(0.0, 255.0)
            elif kind == UPADD_SIGNED:
                b = F.interpolate(t[ins[1]], scale_factor=2, mode='nearest')
                t[name] = (a + b - 128.0).clamp(0.0, 255.0)
            else:
                c = model.layers[name].conv
                w, m, b = ints_t[name]
                acc = F.conv2d(a, w, None, c.stride, c.padding, c.dilation, c.groups).round().long()
                t[name] = ((acc * m + b) >> SHIFT).clamp(0, 255).to(torch.float64)
        for o, nm in zip(outs, out_names):
            o.append(t[nm].to(torch.uint8).cpu())
    return [torch.cat(o, 0) for o in outs]


@torch.no_grad()
def int_forward_bird(model, x_u8, device=None):
    """Exact bit-for-bit QNN integer simulation for BirdNet. Returns 3 uint8 head tensors."""
    return _int_exec(model, x_u8, 4, list(model.head_names), 64, device)


@torch.no_grad()
def int_forward_bird_eye(model, x_u8, device=None):
    """Exact bit-for-bit QNN integer simulation for BirdEyeNet.

    Returns (N, 8) float32 decoded output using integer average (sum + 2) >> 2.
    """
    outs = _int_exec(model, x_u8, 2, ['head'], 512, device)
    u8 = outs[0][:, :, 2:4, 2:4].long().sum(dim=(2, 3))
    avg_u8 = ((u8 + 2) >> 2).numpy()
    lo, hi = np.array(LO_BEYE, np.float32), np.array(HI_BEYE, np.float32)
    return avg_u8.astype(np.float32) / 255.0 * (hi - lo) + lo


def int_bird_heads_to_float(u8_heads, device='cpu'):
    lo = torch.tensor(LO_BIRD, device=device).view(1, 12, 1, 1)
    hi = torch.tensor(HI_BIRD, device=device).view(1, 12, 1, 1)
    return [h.to(device=device, dtype=torch.float32) / 255.0 * (hi - lo) + lo for h in u8_heads]


def decode_bird_head(out, stride):
    """Return (boxes, head_xy, head_s, eye_xy, body_logit, evis_logit, hvis_logit)."""
    o = out.permute(0, 2, 3, 1).float()
    lo, hi = o.new_tensor(LO_BIRD), o.new_tensor(HI_BIRD)
    o = torch.minimum(torch.maximum(o, lo), hi)
    g = grid(o.shape[1:3], stride, o.device)[None]
    centre = g + o[..., 1:3] * stride
    half = torch.exp(o[..., 3:5]) * (stride * 0.5)
    boxes = torch.cat([centre - half, centre + half], -1)
    head_xy = g + o[..., 5:7] * stride
    head_s = torch.exp(o[..., 7]) * stride
    eye_xy = g + o[..., 8:10] * stride
    return boxes, head_xy, head_s, eye_xy, o[..., 0], o[..., 10], o[..., 11]


@torch.no_grad()
def detect_bird(outs, floor=0.02, nms=0.45, keep=30, return_meta=False):
    """Per-image (m, 11) array: [x1, y1, x2, y2, score, hcx, hcy, hs, ex, ey, evis].

    With return_meta=True returns (dets, stride_ids, hvis_probs).
    """
    scores, boxes, hxy, hs, exy, evis, hvis, sids = [], [], [], [], [], [], [], []
    for k, (o, s) in enumerate(zip(outs, STRIDES)):
        bx, hx, h_s, ex, lg, ev, hv = decode_bird_head(o, s)
        sc = lg.sigmoid().flatten(1)
        scores.append(sc)
        boxes.append(bx.flatten(1, 2))
        hxy.append(hx.flatten(1, 2))
        hs.append(h_s.flatten(1))
        exy.append(ex.flatten(1, 2))
        evis.append(ev.sigmoid().flatten(1))
        hvis.append(hv.sigmoid().flatten(1))
        sids.append(torch.full_like(sc, k, dtype=torch.long))

    score = torch.cat(scores, 1)
    box = torch.cat(boxes, 1)
    hxy_t = torch.cat(hxy, 1)
    hs_t = torch.cat(hs, 1)
    exy_t = torch.cat(exy, 1)
    ev_t = torch.cat(evis, 1)
    hv_t = torch.cat(hvis, 1)
    sid_t = torch.cat(sids, 1)

    k_top = min(120, score.shape[1])
    score, order = score.topk(k_top, 1)
    box = box.gather(1, order[..., None].expand(-1, -1, 4))
    hxy_t = hxy_t.gather(1, order[..., None].expand(-1, -1, 2))
    hs_t = hs_t.gather(1, order)
    exy_t = exy_t.gather(1, order[..., None].expand(-1, -1, 2))
    ev_t = ev_t.gather(1, order)
    hv_t = hv_t.gather(1, order)
    sid_t = sid_t.gather(1, order)

    sc_np = score.cpu().numpy()
    bx_np = box.cpu().numpy()
    hx_np = hxy_t.cpu().numpy()
    hs_np = hs_t.cpu().numpy()
    ex_np = exy_t.cpu().numpy()
    ev_np = ev_t.cpu().numpy()
    hv_np = hv_t.cpu().numpy()
    si_np = sid_t.cpu().numpy()

    dets, metas, hvs = [], [], []
    for sc, bx, hx, h_s, ex, ev, hv, si in zip(sc_np, bx_np, hx_np, hs_np, ex_np, ev_np, hv_np, si_np):
        alive = sc > floor
        picked = []
        for i in range(len(sc)):
            if not alive[i]:
                continue
            picked.append(i)
            if len(picked) >= keep:
                break
            b0 = bx[i]
            iw = np.clip(np.minimum(bx[:, 2], b0[2]) - np.maximum(bx[:, 0], b0[0]), 0, None)
            ih = np.clip(np.minimum(bx[:, 3], b0[3]) - np.maximum(bx[:, 1], b0[1]), 0, None)
            inter = iw * ih
            a0 = max((b0[2] - b0[0]) * (b0[3] - b0[1]), 1e-6)
            a1 = np.maximum((bx[:, 2] - bx[:, 0]) * (bx[:, 3] - bx[:, 1]), 1e-6)
            alive &= (inter / (a0 + a1 - inter + 1e-6)) < nms
        if picked:
            p = np.array(picked)
            row = np.concatenate(
                [
                    bx[p],
                    sc[p, None],
                    hx[p],
                    h_s[p, None],
                    ex[p],
                    ev[p, None],
                ],
                1,
            ).astype(np.float32)
            dets.append(row)
            metas.append(si[p])
            hvs.append(hv[p])
        else:
            dets.append(np.zeros((0, 11), np.float32))
            metas.append(np.zeros((0,), np.int64))
            hvs.append(np.zeros((0,), np.float32))
    if return_meta:
        return dets, metas, hvs
    return dets


def _init_random_bn(model):
    for layer in model.layers.values():
        for bn in (layer.bn, layer.rbr_1x1_bn, layer.rbr_id_bn):
            if bn is not None:
                nn.init.uniform_(bn.weight, 0.5, 1.5)
                nn.init.uniform_(bn.bias, -0.3, 0.3)
                nn.init.uniform_(bn.running_mean, -0.5, 0.5)
                nn.init.uniform_(bn.running_var, 0.5, 2.0)


def _selftest():
    torch.manual_seed(0)
    print('=== Bird Model Costs (SMLAD @ 400 MHz estimate) ===')
    for cfg in BIRD_CONFIGS:
        m = BirdNet(cfg, rep=True).eval()
        macs, ms = m.cost()
        params = sum(p.numel() for p in m.parameters())
        print(f'  BirdNet    {cfg:6}: {macs:5.2f} M MACs, ~{ms:4.1f} ms pure CPU, {params:,} params')
        _init_random_bn(m)
        x = torch.rand(2, 16, 64, 96) * TOP
        with torch.no_grad():
            y_unfused = m(x)
        m.fuse()
        for layer in m.layers.values():
            layer.quant = False
        with torch.no_grad():
            y_fused = m(x)
        fdiff = max(float((a - b).abs().max()) for a, b in zip(y_unfused, y_fused))
        assert fdiff < 1e-4, f'BirdNet {cfg} fuse mismatch: {fdiff}'

        m.limit(move=True)
        for layer in m.layers.values():
            layer.quant = True
        rng = np.random.default_rng(1)
        x_u8 = rng.integers(0, 256, (2, 256, 384), dtype=np.uint8)
        got_u8 = int_forward_bird(m, x_u8, device='cpu')
        xd = F.pixel_unshuffle(torch.from_numpy(x_u8).double()[:, None], 4) * STEP
        with torch.no_grad():
            yd = m.double()(xd)
        lo = torch.tensor(LO_BIRD, dtype=torch.float64).view(1, 12, 1, 1)
        hi = torch.tensor(HI_BIRD, dtype=torch.float64).view(1, 12, 1, 1)
        byte_diffs = 0
        max_bdiff = 0
        for g, w in zip(got_u8, yd):
            want_u8 = torch.round((w - lo) / (hi - lo) * 255.0).clamp(0, 255).to(torch.uint8)
            d = (g.long() - want_u8.long()).abs()
            byte_diffs += int((d > 0).sum())
            max_bdiff = max(max_bdiff, int(d.max()))
        print(f'    fuse max diff: {fdiff:.2e}; int_forward diffs: {byte_diffs} (max {max_bdiff})')
        assert max_bdiff <= 1 and byte_diffs <= max(10, sum(g.numel() for g in got_u8) // 200), (
            f'BirdNet {cfg} int_forward byte mismatch: {byte_diffs} (max {max_bdiff})'
        )
        # Smoke check detect_bird shape
        dets = detect_bird(int_bird_heads_to_float(got_u8), floor=0.0)
        assert len(dets) == 2 and dets[0].shape[1] == 11

    for cfg in BEYE_CONFIGS:
        m = BirdEyeNet(cfg, rep=True).eval()
        macs, ms = m.cost()
        params = sum(p.numel() for p in m.parameters())
        print(f'  BirdEyeNet {cfg:6}: {macs:5.2f} M MACs, ~{ms:4.1f} ms pure CPU, {params:,} params')
        _init_random_bn(m)
        x = torch.rand(4, 4, 24, 24) * TOP
        with torch.no_grad():
            y_unfused = m(x)
        m.fuse()
        for layer in m.layers.values():
            layer.quant = False
        with torch.no_grad():
            y_fused = m(x)
        fdiff = float((y_unfused - y_fused).abs().max())
        assert fdiff < 1e-4, f'BirdEyeNet {cfg} fuse mismatch: {fdiff}'

        m.limit(move=True)
        for layer in m.layers.values():
            layer.quant = True
        rng = np.random.default_rng(2)
        x_u8 = rng.integers(0, 256, (4, 48, 48), dtype=np.uint8)
        got = int_forward_bird_eye(m, x_u8, device='cpu')
        xd = F.pixel_unshuffle(torch.from_numpy(x_u8).double()[:, None], 2) * STEP
        with torch.no_grad():
            md = m.double()
            t = {'input': xd}
            for name, kind, ins in md.steps:
                t[name] = (t[ins[0]] + t[ins[1]]).clamp(0.0, TOP) if kind == ADD_SIGNED else md.layers[name](t[ins[0]])
            lo = torch.tensor(LO_BEYE, dtype=torch.float64).view(1, 8, 1, 1)
            hi = torch.tensor(HI_BEYE, dtype=torch.float64).view(1, 8, 1, 1)
            want_u8 = torch.round((t['head'] - lo) / (hi - lo) * 255.0).clamp(0, 255).long()
            avg_u8 = ((want_u8[:, :, 2:4, 2:4].sum(dim=(2, 3)) + 2) >> 2).numpy()
            want = avg_u8.astype(np.float32) / 255.0 * (
                np.array(HI_BEYE, np.float32) - np.array(LO_BEYE, np.float32)
            ) + np.array(LO_BEYE, np.float32)
        ediff = float(np.abs(got - want).max())
        print(f'    fuse max diff: {fdiff:.2e}; int_forward max diff: {ediff:.2e}')
        assert ediff == 0.0, f'BirdEyeNet {cfg} int_forward mismatch: {ediff}'
    print('ALL BirdNet & BirdEyeNet checks PASSED!')


if __name__ == '__main__':
    _selftest()
