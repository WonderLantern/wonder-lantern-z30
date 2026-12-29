# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Face detector for the camera's CPU: the network, its quantized form, decoding and QNN1 export.

Built from exactly the operators of research/detect/modules/qnn. Every activation is clipped to
[0, 6] and stored as uint8 with the one scale 6 / 255, additions included, so quantization needs
no calibration: a tensor means the same in training, in the integer reference and on the camera.

Output, 8 channels at stride 8 and 16: face logit, dx, dy, log w, log h (in strides), 3 unused;
each clipped to RANGE and stored as uint8.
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
STEP = TOP / 255
STRIDES = (8, 16)
LO = (-8.0, -2.0, -2.0, -1.5, -1.5, 0.0, 0.0, 0.0)
HI = (8.0, 2.0, 2.0, 2.5, 2.5, 1.0, 1.0, 1.0)
# name: (input width, height), channels at stride 4, 8, 16, blocks at stride 8, 16
CONFIGS = {
    's144': ((144, 96), (24, 48, 88), (2, 2)),
    's192': ((192, 128), (16, 32, 72), (2, 2)),
    's192w': ((192, 128), (12, 40, 72), (1, 2)),
    's192d': ((192, 128), (12, 32, 64), (2, 4)),
    's192x': ((192, 128), (24, 48, 96), (2, 3)),     # about twice the time: what a larger budget would buy
    # the whole 384 x 256 frame, 4 x 4 pixels as 16 channels, and a separable first layer: no more work than s192
    's384': ((192, 128), (16, 32, 72), (2, 2)),
    's384w': ((192, 128), (24, 32, 72), (2, 2)),
    # teachers, never on the camera
    't144': ((144, 96), (64, 160, 320), (4, 4)),
    't192': ((192, 128), (64, 160, 320), (4, 4)),
}

GAIN = 14.0             # largest weight allowed in training; the kernel stops at 0.125 x 127


def ste_round(x):
    return x + (torch.round(x) - x).detach()


def activation(x, quant):
    x = x.clamp(0, TOP)
    return ste_round(x / STEP) * STEP if quant else x


class Conv(nn.Module):
    """Convolution + BatchNorm + clip; fuse() folds the BatchNorm away and turns quantization on."""

    def __init__(self, ic, oc, k=1, stride=1, dil=1, dw=False, head=False):
        super().__init__()
        self.conv = nn.Conv2d(ic, oc, k, stride, k // 2 * dil, dil, ic if dw else 1, bias=head)
        self.bn = None if head else nn.BatchNorm2d(oc)
        self.kind = qnn.DW3 if dw else qnn.PW if k == 1 else qnn.CONV3
        self.head, self.quant = head, False

    def scale(self):
        return self.conv.weight.abs().amax((1, 2, 3), keepdim=True).clamp(min=1e-6) / 127

    def forward(self, x):
        if not self.quant:
            x = self.conv(x)
            return x if self.head else activation(self.bn(x), False)
        s = self.scale().detach()
        w = ste_round(self.conv.weight / s).clamp(-127, 127) * s
        x = F.conv2d(x, w, self.conv.bias, self.conv.stride, self.conv.padding, self.conv.dilation, self.conv.groups)
        return x if self.head else activation(x, True)

    @torch.no_grad()
    def fuse(self):
        if self.bn is not None:
            g = self.bn.weight / torch.sqrt(self.bn.running_var + self.bn.eps)
            self.conv.weight.mul_(g.view(-1, 1, 1, 1))
            self.conv.bias = nn.Parameter(self.bn.bias - self.bn.running_mean * g)
            self.bn = None
        self.quant = True

    @torch.no_grad()
    def limit(self, top=GAIN):
        """Keep the weights, BatchNorm included, within what the kernel's requantization can hold
        (a scale below 0.125, so weights below 15.9). Returns each channel's factor."""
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
        """w (rows as qnn.fill makes them), M, B."""
        s = self.scale().flatten().double()
        w = torch.round(self.conv.weight.double() / s.view(-1, 1, 1, 1)).clamp(-127, 127)
        w = w.permute(0, 2, 3, 1).reshape(len(s), -1).long().cpu().numpy()
        bias = self.conv.bias.double()
        if self.head:
            lo, hi = (torch.tensor(v, dtype=torch.float64, device=s.device) for v in (LO, HI))
            gain, bias = STEP * s * 255 / (hi - lo), (bias - lo) * 255 / (hi - lo)
        else:
            gain, bias = s, bias / STEP
        one = 2.0 ** qnn.SHIFT
        if gain.max() >= 0.125:
            raise ValueError(f'a weight scale of {float(gain.max()):.3f} does not fit the kernel')
        return dict(w=w, M=np.maximum(np.round((gain * one).cpu().numpy()).astype(np.int64), 1),
                    B=np.round((bias * one).cpu().numpy()).astype(np.int64) + (1 << qnn.SHIFT - 1))


class FaceNet(nn.Module):
    def __init__(self, config='s144'):
        super().__init__()
        self.config = config
        self.size, (c1, c2, c3), blocks = CONFIGS[config]
        self.inputs = 16 if config.startswith('s384') else 4
        self.steps = []                         # (name, kind, inputs), in the order they run
        self.layers = nn.ModuleDict()
        if self.inputs == 16:
            last = self._dwsep('stem', 'input', 16, c1, 2)
        else:
            self._add('stem', Conv(4, c1, 3, 2), 'input')
            last = 'stem'
        for stage, (ic, oc, n) in enumerate(((c1, c2, blocks[0]), (c2, c3, blocks[1])), 1):
            last = self._dwsep(f's{stage}_0', last, ic, oc, 2)
            for i in range(1, n + 1):
                last = self._dwsep(f's{stage}_{i}', last, oc, oc, 1, 2 if i == n else 1)
            if stage == 1:
                p3 = last
        self._add('lat', Conv(c3, c2), last)
        self.steps.append(('fpn', qnn.UPADD, (p3, 'lat')))
        last = self._dwsep('p3', 'fpn', c2, c2, 1)
        self._add('head3', Conv(c2, 8, head=True), last)
        self._add('head4', Conv(c2, 8, head=True), 'lat')
        with torch.no_grad():
            for h in ('head3', 'head4'):
                self.layers[h].conv.weight.mul_(0.1)
                self.layers[h].conv.bias.copy_(torch.tensor([-4.0] + [0.0] * 7))

    def _add(self, name, layer, source):
        self.layers[name] = layer
        self.steps.append((name, layer.kind, (source,)))

    def _dwsep(self, name, source, ic, oc, stride, dil=1):
        self._add(name + '_dw', Conv(ic, ic, 3, stride, dil, dw=True), source)
        self._add(name + '_pw', Conv(ic, oc), name + '_dw')
        if ic != oc or stride != 1:
            return name + '_pw'
        self.steps.append((name, qnn.ADD, (source, name + '_pw')))
        return name

    def forward(self, x):
        """x: (n, 4, h / 2, w / 2) in [0, 6]. Returns the two raw heads, clipped to RANGE when quantized."""
        t = {'input': x}
        for name, kind, ins in self.steps:
            a = t[ins[0]]
            if kind == qnn.ADD:
                t[name] = (a + t[ins[1]]).clamp(max=TOP)
            elif kind == qnn.UPADD:
                t[name] = (a + F.interpolate(t[ins[1]], scale_factor=2, mode='nearest')).clamp(max=TOP)
            else:
                t[name] = self.layers[name](a)
        out = [t['head3'], t['head4']]
        if self.layers['head3'].quant:
            lo, hi = (x.new_tensor(v).view(1, 8, 1, 1) for v in (LO, HI))
            out = [ste_round(((o - lo) / (hi - lo) * 255).clamp(0, 255)) / 255 * (hi - lo) + lo for o in out]
        return out

    def fuse(self):
        for layer in self.layers.values():
            layer.fuse()
        return self

    @torch.no_grad()
    def limit(self, move=False):
        """Bring every layer within the kernel's gain; with `move`, a depthwise layer's cut goes into
        the pointwise layer after it (equal but for the clipping), for models trained without the limit."""
        for name, layer in self.layers.items():
            f = layer.limit()
            after = name[:-2] + 'pw'
            if move and name.endswith('_dw') and after in self.layers:
                self.layers[after].conv.weight.div_(f.view(1, -1, 1, 1))

    def qnn_net(self):
        """The fused network as research/detect/qnn.py describes one."""
        w, h = self.size
        ops = []
        for name, kind, ins in self.steps:
            o = dict(type=kind, name=name, ins=list(ins), oc=None, stride=1, dil=1)
            if name in self.layers:
                layer = self.layers[name]
                o.update(oc=layer.conv.out_channels, stride=layer.conv.stride[0], dil=layer.conv.dilation[0], **layer.integers())
            ops.append(o)
        return dict(name=self.config, shape=(h // 2, w // 2, self.inputs), ops=ops, outputs=['head3', 'head4'])

    def cost(self):
        """(million multiply-accumulates, estimated ms of pure CPU at 400 MHz), with the cycles per
        multiply-accumulate measured on the camera (docs/subject-detect-research.md)."""
        shape = {'input': (self.inputs, self.size[1] // 2, self.size[0] // 2)}
        macs = cycles = 0
        for name, kind, ins in self.steps:
            c, h, w = shape[ins[0]]
            if name in self.layers:
                conv = self.layers[name].conv
                h, w = (h - 1) // conv.stride[0] + 1, (w - 1) // conv.stride[0] + 1
                n = h * w * conv.weight.numel()
                rate = {qnn.DW3: 4.4 if conv.stride[0] == 1 else 5.7, qnn.CONV3: 1.58, qnn.PW: 1.35}[kind]
                c, macs, cycles = conv.out_channels, macs + n, cycles + n * rate
            else:
                cycles += h * w * c * 3
            shape[name] = (c, h, w)
        return macs / 1e6, cycles * 1.06 / 400e3


def to_input(frames, model):
    """uint8-valued 384 x 256 frames (n, 256, 384), float -> the network's input, as qnn_prep_frame does."""
    size = model.size
    if model.inputs == 16:
        return F.pixel_unshuffle(frames[:, None], 4) * STEP
    if size == (192, 128):
        s = frames[:, 0::2, 0::2] + frames[:, 0::2, 1::2] + frames[:, 1::2, 0::2] + frames[:, 1::2, 1::2]
    else:
        ys = torch.arange(size[1], device=frames.device) * 256 // size[1]
        xs = torch.arange(size[0], device=frames.device) * 384 // size[0]
        a, b = frames[:, ys], frames[:, ys + 1]
        s = a[:, :, xs] + a[:, :, xs + 1] + b[:, :, xs] + b[:, :, xs + 1]
    return F.pixel_unshuffle(torch.floor((s + 2) / 4)[:, None], 2) * STEP


def grid(shape, stride, device):
    y, x = torch.meshgrid(torch.arange(shape[0], device=device), torch.arange(shape[1], device=device), indexing='ij')
    return (torch.stack([x, y], -1).float() + 0.5) * stride


def boxes_of(out, stride):
    """(n, h, w, 4) corner boxes in input pixels of one raw head."""
    o = out.permute(0, 2, 3, 1).float()
    lo, hi = o.new_tensor(LO), o.new_tensor(HI)
    o = torch.minimum(torch.maximum(o, lo), hi)
    centre = grid(o.shape[1:3], stride, o.device) + o[..., 1:3] * stride
    half = torch.exp(o[..., 3:5]) * stride / 2
    return torch.cat([centre - half, centre + half], -1)


def iou(a, b):
    """Elementwise IoU and generalized IoU of corner boxes."""
    lt, rb = torch.maximum(a[..., :2], b[..., :2]), torch.minimum(a[..., 2:], b[..., 2:])
    inter = (rb - lt).clamp(min=0).prod(-1)
    union = (a[..., 2:] - a[..., :2]).prod(-1) + (b[..., 2:] - b[..., :2]).prod(-1) - inter
    hull = (torch.maximum(a[..., 2:], b[..., 2:]) - torch.minimum(a[..., :2], b[..., :2])).prod(-1)
    v = inter / union.clamp(min=1e-6)
    return v, v - (hull - union) / hull.clamp(min=1e-6)


@torch.no_grad()
def detect(outs, size, floor=0.02, nms=0.45, keep=30):
    """Per image an (m, 5) array: corner box in 384 x 256 frame pixels and score, best first."""
    score = torch.cat([o[:, 0].flatten(1) for o in outs], 1).float().sigmoid()
    box = torch.cat([boxes_of(o, s).flatten(1, 2) for o, s in zip(outs, STRIDES)], 1) * (384 / size[0])
    score, order = score.topk(min(100, score.shape[1]), 1)
    box = box.gather(1, order[..., None].expand(-1, -1, 4))
    pair, _ = iou(box[:, :, None], box[:, None])
    score, box, pair = score.cpu().numpy(), box.cpu().numpy(), pair.cpu().numpy()
    result = []
    for s, b, p in zip(score, box, pair):
        alive, picked = s > floor, []
        for i in range(len(s)):
            if alive[i] and len(picked) < keep:
                picked.append(i)
                alive &= p[i] < nms
        result.append(np.concatenate([b[picked], s[picked, None]], 1))
    return result


if __name__ == '__main__':
    for key in CONFIGS:
        n = FaceNet(key)
        print(key, '%.2f M multiply-accumulates, about %.1f ms of pure CPU for one whole run' % n.cost(),
              sum(p.numel() for p in n.parameters()), 'parameters')
