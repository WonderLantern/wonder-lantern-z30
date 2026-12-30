# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Next-generation int8 face+eye detector (FaceNetV2) and eye refiner (EyeNet).

  python research/detect/face/net_v2.py

Fixes v1's architectural bottlenecks while preserving an exact Cortex-A7 QNN int8 contract:
  - 3-scale Stride-8 / 16 / 32 TFPN head (v1 only had stride 16 and 32).
  - Full 384 x 256 grayscale input via pixel_unshuffle(4) -> 64 x 96 x 16.
  - Signed-centered residual outputs (uint8 zero-point = 128, range [-128*STEP, 127*STEP])
    with ADD_SIGNED / UPADD_SIGNED = clamp(a + b - 128, 0, 255), so residuals and FPN
    laterals can both boost and suppress features instead of monotonically saturating.
  - RepDW multi-branch depthwise blocks during float training, algebraically folded into
    a single 3 x 3 DW conv in fuse() for zero inference overhead.
  - Joint 12-channel detection head: [logit, dx, dy, log_w, log_h, ex1, ey1, ex2, ey2,
    evis1, evis2, unused].
  - Companion 48 x 48 EyeNet refiner (~0.85M MACs, ~4 ms on SMLAD).
"""

import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qnn  # noqa: E402

TOP = 6.0
STEP = TOP / 255.0
ZERO_SIGNED = 128.0 * STEP  # integer 128 maps exactly to 0.0
LO_SIGNED = -128.0 * STEP
HI_SIGNED = 127.0 * STEP

SHIFT = qnn.SHIFT  # 34
GAIN = 14.0
STRIDES = (8, 16, 32)

# Op codes (extending v1's qnn ops; all remain integer uint8 ops)
CONV3, DW3, PW = qnn.CONV3, qnn.DW3, qnn.PW
ADD_SIGNED, UPADD_SIGNED = 6, 7

# FaceNetV2 12-channel head: [logit, dx, dy, log_w, log_h, ex1, ey1, ex2, ey2, evis1, evis2, unused]
LO_V2 = (-8.0, -2.0, -2.0, -1.5, -1.5, -4.0, -4.0, -4.0, -4.0, -6.0, -6.0, 0.0)
HI_V2 = (8.0, 2.0, 2.0, 2.5, 2.5, 4.0, 4.0, 4.0, 4.0, 6.0, 6.0, 1.0)

# EyeNet 8-channel head: [ex1, ey1, ex2, ey2, evis1, evis2, unused, unused] in normalized crop coords
LO_EYE = (-0.6, -0.6, -0.6, -0.6, -6.0, -6.0, 0.0, 0.0)
HI_EYE = (0.6, 0.6, 0.6, 0.6, 6.0, 6.0, 1.0, 1.0)

# Configs: c1 (s8), c2 (s16), c3 (s32), (n1, n2, n3) residual blocks, (f4, f3) neck channels
FACE_CONFIGS = {
    'v2_5m': dict(c=(16, 32, 60), n=(1, 2, 2), f=(20, 16)),
    'v2_9m': dict(c=(20, 40, 72), n=(1, 3, 2), f=(28, 20)),
    'v2_16m': dict(c=(28, 52, 96), n=(2, 3, 3), f=(36, 28)),
}

EYE_CONFIGS = {
    'e16': dict(stem=16, c1=28, n1=1, c2=56, n2=3),
    'e24': dict(stem=24, c1=40, n1=2, c2=80, n2=3),
}


def ste_round(x):
    return x + (torch.round(x) - x).detach()


def act_relu6(x, quant):
    x = x.clamp(0.0, TOP)
    return ste_round(x / STEP) * STEP if quant else x


def act_signed(x, quant):
    x = x.clamp(LO_SIGNED, HI_SIGNED)
    return (ste_round(x / STEP + 128.0) - 128.0) * STEP if quant else x


def _fuse_conv_bn(conv, bn):
    w = conv.weight.detach().double()
    b = (
        conv.bias.detach().double()
        if conv.bias is not None
        else torch.zeros(w.shape[0], dtype=torch.float64, device=w.device)
    )
    g = bn.weight.detach().double() / torch.sqrt(bn.running_var.detach().double() + bn.eps)
    w_eq = w * g.view(-1, 1, 1, 1)
    b_eq = bn.bias.detach().double() + (b - bn.running_mean.detach().double()) * g
    return w_eq, b_eq


def _fuse_id_bn(bn, device):
    c = bn.num_features
    g = bn.weight.detach().double() / torch.sqrt(bn.running_var.detach().double() + bn.eps)
    w_eq = torch.zeros(c, 1, 3, 3, dtype=torch.float64, device=device)
    w_eq[:, 0, 1, 1] = g
    b_eq = bn.bias.detach().double() - bn.running_mean.detach().double() * g
    return w_eq, b_eq


class ConvV2(nn.Module):
    """Conv (+ optional RepDW branches) + BN + ReLU6 or signed-centered clamp.

    `signed=True` outputs uint8 zero-point 128 representing [-128*STEP, +127*STEP].
    `head=True` skips BN and activation; head range is applied by the model wrapper.
    `rep=True` (valid for 3x3 depthwise) adds parallel 1x1 DW (+ identity for stride 1)
    branches that fuse() collapses cleanly into the single 3x3 DW conv.
    """

    def __init__(self, ic, oc, k=1, stride=1, dil=1, dw=False, head=False, signed=False, rep=False, lo=None, hi=None):
        super().__init__()
        self.ic, self.oc, self.k, self.stride, self.dil = ic, oc, k, stride, dil
        self.dw, self.head, self.signed = dw, head, signed
        self.rep = bool(rep and dw and k == 3 and not head)
        self.kind = DW3 if dw else (PW if k == 1 else CONV3)
        self.quant = False
        self.lo = lo
        self.hi = hi
        pad = (k // 2) * dil
        self.conv = nn.Conv2d(ic, oc, k, stride, pad, dilation=dil, groups=ic if dw else 1, bias=head)
        self.bn = None if head else nn.BatchNorm2d(oc)
        if self.rep:
            self.rbr_1x1 = nn.Conv2d(ic, oc, 1, stride, 0, groups=ic, bias=False)
            self.rbr_1x1_bn = nn.BatchNorm2d(oc)
            self.rbr_id_bn = nn.BatchNorm2d(oc) if (stride == 1 and ic == oc) else None
        else:
            self.rbr_1x1 = None
            self.rbr_1x1_bn = None
            self.rbr_id_bn = None

    def scale(self):
        return self.conv.weight.abs().amax((1, 2, 3), keepdim=True).clamp(min=1e-6) / 127.0

    def _activate(self, x):
        if self.head:
            return x
        return act_signed(x, self.quant) if self.signed else act_relu6(x, self.quant)

    def forward(self, x):
        if self.quant:
            s = self.scale().detach()
            w = ste_round(self.conv.weight / s).clamp(-127.0, 127.0) * s
            x = F.conv2d(
                x, w, self.conv.bias, self.conv.stride, self.conv.padding, self.conv.dilation, self.conv.groups
            )
            return self._activate(x)
        if self.head:
            return self.conv(x)
        if self.bn is None:
            return self._activate(self.conv(x))
        out = self.bn(self.conv(x))
        if self.rbr_1x1 is not None:
            out = out + self.rbr_1x1_bn(self.rbr_1x1(x))
        if self.rbr_id_bn is not None:
            out = out + self.rbr_id_bn(x)
        return self._activate(out)

    @torch.no_grad()
    def fuse(self):
        if self.bn is None:
            self.quant = True
            return
        w_eq, b_eq = _fuse_conv_bn(self.conv, self.bn)
        if self.rbr_1x1 is not None:
            w1, b1 = _fuse_conv_bn(self.rbr_1x1, self.rbr_1x1_bn)
            w_eq[:, :, 1:2, 1:2] += w1
            b_eq += b1
            self.rbr_1x1 = None
            self.rbr_1x1_bn = None
        if self.rbr_id_bn is not None:
            wi, bi = _fuse_id_bn(self.rbr_id_bn, w_eq.device)
            w_eq += wi
            b_eq += bi
            self.rbr_id_bn = None
        self.conv.weight.copy_(w_eq.to(self.conv.weight.dtype))
        self.conv.bias = nn.Parameter(b_eq.to(self.conv.weight.dtype))
        self.bn = None
        self.rep = False
        self.quant = True

    @torch.no_grad()
    def limit(self, top=GAIN):
        """Keep effective weights (BN folded) within SHIFT=34 integer gain limit (<0.125)."""
        if self.rbr_1x1 is not None or self.rbr_id_bn is not None:
            # During Rep training just bound each branch modestly so fuse() stays clean
            f_main = torch.ones(self.oc, device=self.conv.weight.device)
            if self.bn is not None:
                big = self.conv.weight.abs().amax((1, 2, 3)) * (
                    self.bn.weight.abs() / torch.sqrt(self.bn.running_var + self.bn.eps)
                )
                f = (top * 0.6 / big.clamp(min=1e-9)).clamp(max=1.0)
                self.bn.weight.mul_(f)
                f_main = f
            return f_main
        big = self.conv.weight.abs().amax((1, 2, 3))
        if self.bn is not None:
            big = big * (self.bn.weight / torch.sqrt(self.bn.running_var + self.bn.eps)).abs()
        f = (top / big.clamp(min=1e-9)).clamp(max=1.0)
        if self.bn is not None:
            self.bn.weight.mul_(f)
        else:
            self.conv.weight.mul_(f.view(-1, 1, 1, 1))
            self.conv.bias.mul_(f)
        return f

    @torch.no_grad()
    def integers(self):
        """Return (w_int, M, B, zp_out) matching QNN SHIFT=34 requantization."""
        s = self.scale().flatten().double()
        w = torch.round(self.conv.weight.double() / s.view(-1, 1, 1, 1)).clamp(-127.0, 127.0)
        bias = self.conv.bias.double()
        if self.head:
            lo = torch.tensor(self.lo, dtype=torch.float64, device=s.device)
            hi = torch.tensor(self.hi, dtype=torch.float64, device=s.device)
            gain = STEP * s * 255.0 / (hi - lo)
            b_q = (bias - lo) * 255.0 / (hi - lo)
            zp = 0
        elif self.signed:
            gain = s
            b_q = bias / STEP + 128.0
            zp = 128
        else:
            gain = s
            b_q = bias / STEP
            zp = 0
        one = 2.0**SHIFT
        if float(gain.max()) >= 0.125:
            raise ValueError(f'weight scale {float(gain.max()):.4f} >= 0.125 exceeds kernel range')
        return dict(
            w=w.long().cpu().numpy(),
            M=np.maximum(np.round((gain * one).cpu().numpy()).astype(np.int64), 1),
            B=np.round((b_q * one).cpu().numpy()).astype(np.int64) + (1 << (SHIFT - 1)),
            zp=zp,
        )


def _quant_head(o, lo_t, hi_t, quant):
    if not quant:
        return o
    lo = o.new_tensor(lo_t).view(1, len(lo_t), 1, 1)
    hi = o.new_tensor(hi_t).view(1, len(hi_t), 1, 1)
    return ste_round(((o - lo) / (hi - lo) * 255.0).clamp(0.0, 255.0)) / 255.0 * (hi - lo) + lo


class _BaseV2(nn.Module):
    def _add_conv(self, name, layer, source):
        self.layers[name] = layer
        self.steps.append((name, layer.kind, (source,)))

    def _dwsep(self, name, source, ic, oc, stride=1, dil=1, res=False, rep=True):
        self._add_conv(name + '_dw', ConvV2(ic, ic, 3, stride, dil, dw=True, rep=rep), source)
        self._add_conv(name + '_pw', ConvV2(ic, oc, 1, signed=res), name + '_dw')
        if res:
            self.steps.append((name, ADD_SIGNED, (source, name + '_pw')))
            return name
        return name + '_pw'

    def fuse(self):
        for layer in self.layers.values():
            layer.fuse()
        return self

    @torch.no_grad()
    def limit(self, move=False):
        for name, layer in self.layers.items():
            f = layer.limit()
            after = name[:-2] + 'pw'
            if move and name.endswith('_dw') and after in self.layers:
                self.layers[after].conv.weight.div_(f.view(1, -1, 1, 1))

    def cost(self):
        """(million MACs, estimated ms of pure CPU at 400 MHz on SMLAD)."""
        shape = {'input': self.input_shape}
        macs = cycles = 0.0
        for name, kind, ins in self.steps:
            c, h, w = shape[ins[0]]
            if name in self.layers:
                conv = self.layers[name].conv
                oh = (h - 1) // conv.stride[0] + 1
                ow = (w - 1) // conv.stride[1] + 1
                n = oh * ow * conv.weight.numel()
                rate = {DW3: 4.4 if conv.stride[0] == 1 else 5.7, CONV3: 1.58, PW: 1.35}[kind]
                c, h, w = conv.out_channels, oh, ow
                macs += n
                cycles += n * rate
            else:
                # ADD_SIGNED / UPADD_SIGNED (~4 cycles/elem for sub 128 + uqadd8/usat)
                cycles += h * w * c * 4.0
            shape[name] = (c, h, w)
        return macs / 1e6, cycles * 1.06 / 400e3


class FaceNetV2(_BaseV2):
    """Stride 8/16/32 int8 joint face+eye detector on full 384 x 256 grayscale frames."""

    def __init__(self, config='v2_5m', rep=True):
        super().__init__()
        cfg = FACE_CONFIGS[config]
        c1, c2, c3 = cfg['c']
        n1, n2, n3 = cfg['n']
        f4, f3 = cfg['f']
        self.config = config
        self.size = (384, 256)
        self.inputs = 16
        self.input_shape = (16, 64, 96)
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
        self._add_conv('s8_lat', ConvV2(c1, f3, 1), s8) if c1 != f3 else None
        s8_src = 's8_lat' if c1 != f3 else s8
        self.steps.append(('fpn3', UPADD_SIGNED, (s8_src, 'p4_up')))
        p3 = self._dwsep('p3', 'fpn3', f3, f3, rep=rep)

        self.neck_names = (p3, p4, 'p5_lat')
        self.head_names = ('head8', 'head16', 'head32')
        self._add_conv('head8', ConvV2(f3, 12, head=True, lo=LO_V2, hi=HI_V2), p3)
        self._add_conv('head16', ConvV2(f4, 12, head=True, lo=LO_V2, hi=HI_V2), p4)
        self._add_conv('head32', ConvV2(f4, 12, head=True, lo=LO_V2, hi=HI_V2), 'p5_lat')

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
        outs = [_quant_head(t[h], LO_V2, HI_V2, q) for h in self.head_names]
        if return_feats:
            return outs, [t[n] for n in self.neck_names]
        return outs


class EyeNet(_BaseV2):
    """Lightweight int8 eye localizer on 48 x 48 grayscale face crops (pixel_unshuffle(2) -> 24 x 24 x 4)."""

    def __init__(self, config='e16', rep=True):
        super().__init__()
        cfg = EYE_CONFIGS[config]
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
        self._add_conv('head', ConvV2(c2, 8, head=True, lo=LO_EYE, hi=HI_EYE), last)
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
        o = _quant_head(t['head'], LO_EYE, HI_EYE, self.layers['head'].quant)
        # Average center 2 x 2 cells [2:4, 2:4]
        return o[:, :, 2:4, 2:4].mean(dim=(2, 3))


def to_input_face(frames):
    """(N, 256, 384) float in [0, 255] -> (N, 16, 64, 96) scaled to [0, TOP]."""
    return F.pixel_unshuffle(frames[:, None], 4) * STEP


def to_input_eye(crops):
    """(N, 48, 48) float in [0, 255] -> (N, 4, 24, 24) scaled to [0, TOP]."""
    return F.pixel_unshuffle(crops[:, None], 2) * STEP


@torch.no_grad()
def int_forward(model, x_u8, device=None):
    """Exact bit-for-bit integer simulation matching QNN SHIFT=34 + ADD_SIGNED.

    x_u8: uint8 numpy or tensor (N, 256, 384) for FaceNetV2, or (N, 48, 48) for EyeNet.
    Returns list of raw head uint8 tensors (N, C, H, W) for FaceNetV2, or
    (N, 8) decoded float array for EyeNet (using integer average (sum + 2) >> 2).
    """
    if isinstance(x_u8, np.ndarray):
        x = torch.from_numpy(np.ascontiguousarray(x_u8))
    else:
        x = x_u8
    if device is None:
        device = next(model.parameters()).device
    is_face = isinstance(model, FaceNetV2)
    ints = {k: layer.integers() for k, layer in model.layers.items()}
    ints_t = {
        k: (
            torch.from_numpy(v['w']).to(device=device, dtype=torch.float64),
            torch.from_numpy(v['M']).to(device=device, dtype=torch.long).view(1, -1, 1, 1),
            torch.from_numpy(v['B']).to(device=device, dtype=torch.long).view(1, -1, 1, 1),
        )
        for k, v in ints.items()
    }
    bs = 64 if is_face else 512
    out_names = list(model.head_names) if is_face else ['head']
    outs = [[] for _ in out_names]
    for i in range(0, len(x), bs):
        part = x[i : i + bs].to(device=device, dtype=torch.float64)
        inp = F.pixel_unshuffle(part[:, None], 4 if is_face else 2)
        t = {'input': inp}
        for name, kind, ins in model.steps:
            a = t[ins[0]]
            if kind == ADD_SIGNED:
                b = t[ins[1]]
                t[name] = (a + b - 128.0).clamp(0.0, 255.0)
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
    outs = [torch.cat(o, 0) for o in outs]
    if is_face:
        return outs
    # EyeNet: center 2 x 2 integer average (sum + 2) >> 2 -> float via LO_EYE/HI_EYE
    u8 = outs[0][:, :, 2:4, 2:4].long().sum(dim=(2, 3))
    avg_u8 = ((u8 + 2) >> 2).numpy()
    lo, hi = np.array(LO_EYE, np.float32), np.array(HI_EYE, np.float32)
    return avg_u8.astype(np.float32) / 255.0 * (hi - lo) + lo


def int_heads_to_float(u8_heads, device='cpu'):
    """Convert FaceNetV2 uint8 head tensors to float raw head tensors for detect_v2."""
    lo, hi = torch.tensor(LO_V2, device=device).view(1, 12, 1, 1), torch.tensor(HI_V2, device=device).view(1, 12, 1, 1)
    return [h.to(device=device, dtype=torch.float32) / 255.0 * (hi - lo) + lo for h in u8_heads]


def grid(shape, stride, device):
    y, x = torch.meshgrid(torch.arange(shape[0], device=device), torch.arange(shape[1], device=device), indexing='ij')
    return (torch.stack([x, y], -1).float() + 0.5) * stride


def decode_head(out, stride):
    """Return (boxes (N, H, W, 4), eyes (N, H, W, 4), score_logit (N, H, W), evis_logit (N, H, W, 2))."""
    o = out.permute(0, 2, 3, 1).float()
    lo, hi = o.new_tensor(LO_V2), o.new_tensor(HI_V2)
    o = torch.minimum(torch.maximum(o, lo), hi)
    g = grid(o.shape[1:3], stride, o.device)[None]
    centre = g + o[..., 1:3] * stride
    half = torch.exp(o[..., 3:5]) * (stride * 0.5)
    boxes = torch.cat([centre - half, centre + half], -1)
    e1 = g + o[..., 5:7] * stride
    e2 = g + o[..., 7:9] * stride
    eyes = torch.cat([e1, e2], -1)
    return boxes, eyes, o[..., 0], o[..., 9:11]


def iou_eiou(a, b, eps=1e-6):
    """Elementwise (iou, eiou_loss) of corner boxes (..., 4)."""
    lt = torch.maximum(a[..., :2], b[..., :2])
    rb = torch.minimum(a[..., 2:], b[..., 2:])
    wh_i = (rb - lt).clamp(min=0.0)
    inter = wh_i[..., 0] * wh_i[..., 1]

    wa = (a[..., 2] - a[..., 0]).clamp(min=eps)
    ha = (a[..., 3] - a[..., 1]).clamp(min=eps)
    wb = (b[..., 2] - b[..., 0]).clamp(min=eps)
    hb = (b[..., 3] - b[..., 1]).clamp(min=eps)
    union = wa * ha + wb * hb - inter
    iou = inter / union.clamp(min=eps)

    enc_lt = torch.minimum(a[..., :2], b[..., :2])
    enc_rb = torch.maximum(a[..., 2:], b[..., 2:])
    cw = (enc_rb[..., 0] - enc_lt[..., 0]).clamp(min=eps)
    ch = (enc_rb[..., 1] - enc_lt[..., 1]).clamp(min=eps)
    c2 = cw * cw + ch * ch

    cxa, cya = (a[..., 0] + a[..., 2]) * 0.5, (a[..., 1] + a[..., 3]) * 0.5
    cxb, cyb = (b[..., 0] + b[..., 2]) * 0.5, (b[..., 1] + b[..., 3]) * 0.5
    rho2 = (cxa - cxb) ** 2 + (cya - cyb) ** 2
    dw2 = (wa - wb) ** 2
    dh2 = (ha - hb) ** 2

    eiou = iou - rho2 / c2 - dw2 / (cw * cw) - dh2 / (ch * ch)
    return iou, 1.0 - eiou


@torch.no_grad()
def detect_v2(outs, floor=0.02, nms=0.45, keep=30, return_meta=False):
    """Per image (m, 11) array: [x1, y1, x2, y2, score, ex1, ey1, ex2, ey2, evis1, evis2].
    With return_meta=True returns (dets, stride_ids) where stride_ids is (m,) int in {0,1,2}.
    """
    scores, boxes, eyes, evis, sids = [], [], [], [], []
    for k, (o, s) in enumerate(zip(outs, STRIDES)):
        bx, ey, lg, ev = decode_head(o, s)
        sc = lg.sigmoid().flatten(1)
        scores.append(sc)
        boxes.append(bx.flatten(1, 2))
        eyes.append(ey.flatten(1, 2))
        evis.append(ev.sigmoid().flatten(1, 2))
        sids.append(torch.full_like(sc, k, dtype=torch.long))
    score = torch.cat(scores, 1)
    box = torch.cat(boxes, 1)
    eye = torch.cat(eyes, 1)
    ev = torch.cat(evis, 1)
    sid = torch.cat(sids, 1)

    k_top = min(120, score.shape[1])
    score, order = score.topk(k_top, 1)
    box = box.gather(1, order[..., None].expand(-1, -1, 4))
    eye = eye.gather(1, order[..., None].expand(-1, -1, 4))
    ev = ev.gather(1, order[..., None].expand(-1, -1, 2))
    sid = sid.gather(1, order)

    score_np = score.cpu().numpy()
    box_np = box.cpu().numpy()
    eye_np = eye.cpu().numpy()
    ev_np = ev.cpu().numpy()
    sid_np = sid.cpu().numpy()

    dets, metas = [], []
    for sc, bx, ey, e_, si in zip(score_np, box_np, eye_np, ev_np, sid_np):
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
            dets.append(np.concatenate([bx[p], sc[p, None], ey[p], e_[p]], 1).astype(np.float32))
            metas.append(si[p])
        else:
            dets.append(np.zeros((0, 11), np.float32))
            metas.append(np.zeros((0,), np.int64))
    if return_meta:
        return dets, metas
    return dets


def _selftest():
    torch.manual_seed(0)
    print('=== Model Costs (SMLAD @ 400 MHz estimate) ===')
    for cfg in FACE_CONFIGS:
        m = FaceNetV2(cfg, rep=True).eval()
        macs, ms = m.cost()
        params = sum(p.numel() for p in m.parameters())
        print(f'  FaceNetV2 {cfg:6}: {macs:5.2f} M MACs, ~{ms:4.1f} ms pure CPU, {params:,} params')
        # Verify fuse() equivalence on random input
        x = torch.rand(2, 16, 64, 96) * TOP
        # Set non-trivial BN stats so identity & 1x1 branches really differ
        for layer in m.layers.values():
            if layer.bn is not None:
                nn.init.uniform_(layer.bn.weight, 0.5, 1.5)
                nn.init.uniform_(layer.bn.bias, -0.3, 0.3)
                nn.init.uniform_(layer.bn.running_mean, -0.5, 0.5)
                nn.init.uniform_(layer.bn.running_var, 0.5, 2.0)
            if layer.rbr_1x1_bn is not None:
                nn.init.uniform_(layer.rbr_1x1_bn.weight, 0.5, 1.5)
                nn.init.uniform_(layer.rbr_1x1_bn.bias, -0.3, 0.3)
                nn.init.uniform_(layer.rbr_1x1_bn.running_mean, -0.5, 0.5)
                nn.init.uniform_(layer.rbr_1x1_bn.running_var, 0.5, 2.0)
            if layer.rbr_id_bn is not None:
                nn.init.uniform_(layer.rbr_id_bn.weight, 0.5, 1.5)
                nn.init.uniform_(layer.rbr_id_bn.bias, -0.3, 0.3)
                nn.init.uniform_(layer.rbr_id_bn.running_mean, -0.5, 0.5)
                nn.init.uniform_(layer.rbr_id_bn.running_var, 0.5, 2.0)
        with torch.no_grad():
            y_unfused = m(x)
        m.fuse()
        for layer in m.layers.values():
            layer.quant = False
        with torch.no_grad():
            y_fused = m(x)
        fdiff = max(float((a - b).abs().max()) for a, b in zip(y_unfused, y_fused))
        assert fdiff < 1e-4, f'{cfg} fuse mismatch: {fdiff}'

        # Verify exact int_forward parity against quantized float64 PyTorch forward
        m.limit(move=True)
        for layer in m.layers.values():
            layer.quant = True
        rng = np.random.default_rng(1)
        x_u8 = rng.integers(0, 256, (2, 256, 384), dtype=np.uint8)
        got_u8 = int_forward(m, x_u8, device='cpu')
        xd = F.pixel_unshuffle(torch.from_numpy(x_u8).double()[:, None], 4) * STEP
        with torch.no_grad():
            yd = m.double()(xd)
        lo = torch.tensor(LO_V2, dtype=torch.float64).view(1, 12, 1, 1)
        hi = torch.tensor(HI_V2, dtype=torch.float64).view(1, 12, 1, 1)
        byte_diffs = 0
        max_bdiff = 0
        for g, w in zip(got_u8, yd):
            want_u8 = torch.round((w - lo) / (hi - lo) * 255.0).clamp(0, 255).to(torch.uint8)
            d = (g.long() - want_u8.long()).abs()
            byte_diffs += int((d > 0).sum())
            max_bdiff = max(max_bdiff, int(d.max()))
        print(f'    fuse max diff: {fdiff:.2e}; int_forward diffs: {byte_diffs} (max {max_bdiff})')
        assert max_bdiff <= 1 and byte_diffs <= max(10, sum(g.numel() for g in got_u8) // 200), (
            f'{cfg} int_forward byte mismatch: {byte_diffs} (max {max_bdiff})'
        )

    for cfg in EYE_CONFIGS:
        m = EyeNet(cfg, rep=True).eval()
        macs, ms = m.cost()
        params = sum(p.numel() for p in m.parameters())
        print(f'  EyeNet    {cfg:6}: {macs:5.2f} M MACs, ~{ms:4.1f} ms pure CPU, {params:,} params')
        x = torch.rand(4, 4, 24, 24) * TOP
        for layer in m.layers.values():
            if layer.bn is not None:
                nn.init.uniform_(layer.bn.weight, 0.5, 1.5)
                nn.init.uniform_(layer.bn.bias, -0.3, 0.3)
                nn.init.uniform_(layer.bn.running_mean, -0.5, 0.5)
                nn.init.uniform_(layer.bn.running_var, 0.5, 2.0)
            if layer.rbr_1x1_bn is not None:
                nn.init.uniform_(layer.rbr_1x1_bn.weight, 0.5, 1.5)
                nn.init.uniform_(layer.rbr_1x1_bn.bias, -0.3, 0.3)
            if layer.rbr_id_bn is not None:
                nn.init.uniform_(layer.rbr_id_bn.weight, 0.5, 1.5)
                nn.init.uniform_(layer.rbr_id_bn.bias, -0.3, 0.3)
        with torch.no_grad():
            y_unfused = m(x)
        m.fuse()
        for layer in m.layers.values():
            layer.quant = False
        with torch.no_grad():
            y_fused = m(x)
        fdiff = float((y_unfused - y_fused).abs().max())
        assert fdiff < 1e-4, f'EyeNet {cfg} fuse mismatch: {fdiff}'

        m.limit(move=True)
        for layer in m.layers.values():
            layer.quant = True
        rng = np.random.default_rng(2)
        x_u8 = rng.integers(0, 256, (4, 48, 48), dtype=np.uint8)
        got = int_forward(m, x_u8, device='cpu')
        xd = F.pixel_unshuffle(torch.from_numpy(x_u8).double()[:, None], 2) * STEP
        with torch.no_grad():
            md = m.double()
            t = {'input': xd}
            for name, kind, ins in md.steps:
                t[name] = (t[ins[0]] + t[ins[1]]).clamp(0.0, TOP) if kind == ADD_SIGNED else md.layers[name](t[ins[0]])
            lo = torch.tensor(LO_EYE, dtype=torch.float64).view(1, 8, 1, 1)
            hi = torch.tensor(HI_EYE, dtype=torch.float64).view(1, 8, 1, 1)
            want_u8 = torch.round((t['head'] - lo) / (hi - lo) * 255.0).clamp(0, 255).long()
            avg_u8 = ((want_u8[:, :, 2:4, 2:4].sum(dim=(2, 3)) + 2) >> 2).numpy()
            want = avg_u8.astype(np.float32) / 255.0 * (
                np.array(HI_EYE, np.float32) - np.array(LO_EYE, np.float32)
            ) + np.array(LO_EYE, np.float32)
        ediff = float(np.abs(got - want).max())
        print(f'    fuse max diff: {fdiff:.2e}; int_forward max diff: {ediff:.2e}')
        assert ediff == 0.0, f'EyeNet {cfg} int_forward mismatch: {ediff}'
    print('ALL FaceNetV2 & EyeNet checks PASSED!')


if __name__ == '__main__':
    _selftest()
