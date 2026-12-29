# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30TinyDet: ultra-lightweight single-class car detector for Nikon Z30 Cortex-A7.

Input:  (N, 1, 112, 160) float32 in [0, 1]  (2x2 downsampled from Z30's 320x228 8-bit grey)
Output: (N, 5, 14, 20)   stride-8 grid predictions:
          ch 0: obj_logit   (car presence probability via sigmoid)
          ch 1: tx          (sigmoid -> cell x offset in [0, 1])
          ch 2: ty          (sigmoid -> cell y offset in [0, 1])
          ch 3: tw          (exp(clamp(tw)) * STRIDE -> box width in input pixels)
          ch 4: th          (exp(clamp(th)) * STRIDE -> box height in input pixels)

Architecture budget:
  - ~48K parameters (~48 KB in INT8, fits in Cortex-A7 L2 cache & WL.PATCH)
  - ~10.4 MMACs per inference (~10-25 ms on Cortex-A7 with integer C / NEON)
  - All ops are Conv2d (3x3 / 1x1 / DW 3x3) + BatchNorm2d (foldable) + ReLU6 + Nearest2x
    so INT8 quantization and standalone C inference are trivial and exact.
"""
import math
import torch
import torch.nn as nn
import torch.nn.functional as F

IN_W = 160
IN_H = 112
STRIDE = 8
GRID_W = IN_W // STRIDE   # 20
GRID_H = IN_H // STRIDE   # 14


def conv_bn_relu6(cin: int, cout: int, k: int = 3, s: int = 1, p: int = 1, g: int = 1, d: int = 1) -> nn.Sequential:
    return nn.Sequential(
        nn.Conv2d(cin, cout, kernel_size=k, stride=s, padding=p, dilation=d, groups=g, bias=False),
        nn.BatchNorm2d(cout),
        nn.ReLU6(inplace=True),
    )


class DWSep(nn.Module):
    """Depthwise kxk (with optional dilation) + Pointwise 1x1 block with optional residual skip."""

    def __init__(self, cin: int, cout: int, s: int = 1, k: int = 3, d: int = 1, residual: bool = False):
        super().__init__()
        self.use_res = residual and (cin == cout) and (s == 1)
        pad = (k // 2) * d
        self.dw = conv_bn_relu6(cin, cin, k=k, s=s, p=pad, g=cin, d=d)
        self.pw = conv_bn_relu6(cin, cout, k=1, s=1, p=0, g=1, d=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        y = self.pw(self.dw(x))
        return x + y if self.use_res else y


def focus_slice(x: torch.Tensor) -> torch.Tensor:
    """Space-to-depth 2x2 Focus slice: (N, C, H, W) -> (N, 4C, H/2, W/2), 0 MACs, 0 pixel loss."""
    return torch.cat([
        x[:, :, 0::2, 0::2],
        x[:, :, 0::2, 1::2],
        x[:, :, 1::2, 0::2],
        x[:, :, 1::2, 1::2],
    ], dim=1)


class Z30TinyDetV2(nn.Module):
    """EdgeNet-V32 inspired 60fps car detector (~3.3M MACs, ~40 KB INT8, 144x96 3:2 grey).

    Architecture:
      - Input 144x96x1 (exact 3:2 matching Z30 sensor, multiples of 16)
      - Focus 2x2 slice (0 MACs, lossless) + Conv3x3 s2 (4->16) -> 36x24
      - 5 Residual DW-Sep blocks + Dilated 3x3 DW (d=2, 5x5 receptive field at 3x3 cost!)
      - All channels multiples of 8 (16 / 40 / 80) for 100% ARM NEON vectorization
      - Dual-scale P3 (18x12, stride 8) + P4 (9x6, stride 16) FPN + shared 1x1 head
    """
    IN_W = 144
    IN_H = 96
    STRIDES = (8, 16)

    def __init__(self, width: float = 1.0):
        super().__init__()
        def ch(v): return max(8, int(round(v * width / 8.0)) * 8)
        c1, c2, c3 = ch(16), ch(40), ch(80)

        # 144x96x1 --Focus--> 72x48x4 --Conv3x3 s2--> 36x24xc1
        self.stem = conv_bn_relu6(4, c1, k=3, s=2, p=1)
        # 36x24 -> 18x12 (P3, stride 8): downsample + Res#1 + Res#2 (dilated d=2)
        self.s1 = nn.Sequential(
            DWSep(c1, c2, s=2, k=3, d=1),
            DWSep(c2, c2, s=1, k=3, d=1, residual=True),
            DWSep(c2, c2, s=1, k=3, d=2, residual=True),
        )
        # 18x12 -> 9x6 (P4, stride 16): downsample + Res#3 + Res#4 (dilated d=2)
        self.s2 = nn.Sequential(
            DWSep(c2, c3, s=2, k=3, d=1),
            DWSep(c3, c3, s=1, k=3, d=1, residual=True),
            DWSep(c3, c3, s=1, k=3, d=2, residual=True),
        )

        # Top-down FPN + Res#5 + shared 1x1 head
        self.fpn_lat = conv_bn_relu6(c3, c2, k=1, s=1, p=0)
        self.p3_out = DWSep(c2, c2, s=1, k=3, d=1, residual=True)
        self.head = nn.Conv2d(c2, 5, kernel_size=1, stride=1, padding=0, bias=True)
        self._init_head()

    def _init_head(self) -> None:
        nn.init.normal_(self.head.weight, std=0.01)
        nn.init.zeros_(self.head.bias)
        self.head.bias.data[0] = -math.log((1.0 - 0.01) / 0.01)
        self.head.bias.data[3] = 1.0
        self.head.bias.data[4] = 1.0

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        x = self.stem(focus_slice(x))                          # (N, c1, 24, 36)
        p3 = self.s1(x)                                        # (N, c2, 12, 18)
        p4 = self.s2(p3)                                       # (N, c3,  6,  9)
        lat = self.fpn_lat(p4)                                 # (N, c2,  6,  9)
        up = F.interpolate(lat, size=p3.shape[-2:], mode='nearest')
        f3 = self.p3_out(p3 + up)
        return self.head(f3), self.head(lat)


def decode_predictions_multi(preds, strides=(8, 16), in_w: int = 192, in_h: int = 128,
                             score_thr: float = 0.35, nms_iou: float = 0.45, max_det: int = 12):
    """Decode multi-scale (pred_p3, pred_p4) into per-image [x1, y1, x2, y2, score] with cross-scale NMS."""
    if isinstance(preds, torch.Tensor):
        preds = (preds,)
        strides = (STRIDE,)
    n = preds[0].shape[0]
    device = preds[0].device
    per_img_boxes = [[] for _ in range(n)]
    per_img_scores = [[] for _ in range(n)]

    for pred, stride in zip(preds, strides):
        _, _, gh, gw = pred.shape
        ys, xs = torch.meshgrid(torch.arange(gh, device=device), torch.arange(gw, device=device), indexing='ij')
        obj = torch.sigmoid(pred[:, 0])
        peak = F.max_pool2d(obj.unsqueeze(1), kernel_size=3, stride=1, padding=1).squeeze(1)
        keep_mask = (obj == peak) & (obj >= score_thr)

        cx = (xs.unsqueeze(0) + torch.sigmoid(pred[:, 1])) * stride
        cy = (ys.unsqueeze(0) + torch.sigmoid(pred[:, 2])) * stride
        bw = torch.exp(pred[:, 3].clamp(-2.5, 4.0)) * stride
        bh = torch.exp(pred[:, 4].clamp(-2.5, 4.0)) * stride

        x1 = (cx - 0.5 * bw).clamp(0.0, float(in_w))
        y1 = (cy - 0.5 * bh).clamp(0.0, float(in_h))
        x2 = (cx + 0.5 * bw).clamp(0.0, float(in_w))
        y2 = (cy + 0.5 * bh).clamp(0.0, float(in_h))

        for i in range(n):
            m = keep_mask[i]
            if m.any():
                per_img_scores[i].append(obj[i][m])
                per_img_boxes[i].append(torch.stack([x1[i][m], y1[i][m], x2[i][m], y2[i][m]], dim=-1))

    results = []
    for i in range(n):
        if not per_img_scores[i]:
            results.append([])
            continue
        scores = torch.cat(per_img_scores[i], dim=0)
        boxes = torch.cat(per_img_boxes[i], dim=0)
        order = torch.argsort(scores, descending=True)
        boxes, scores = boxes[order], scores[order]

        kept = []
        while len(scores) > 0 and len(kept) < max_det:
            b0, s0 = boxes[0], scores[0]
            kept.append([float(b0[0]), float(b0[1]), float(b0[2]), float(b0[3]), float(s0)])
            if len(scores) == 1:
                break
            rest = boxes[1:]
            ix1 = torch.maximum(b0[0], rest[:, 0])
            iy1 = torch.maximum(b0[1], rest[:, 1])
            ix2 = torch.minimum(b0[2], rest[:, 2])
            iy2 = torch.minimum(b0[3], rest[:, 3])
            inter = (ix2 - ix1).clamp(min=0) * (iy2 - iy1).clamp(min=0)
            a0 = (b0[2] - b0[0]).clamp(min=0) * (b0[3] - b0[1]).clamp(min=0)
            ar = (rest[:, 2] - rest[:, 0]).clamp(min=0) * (rest[:, 3] - rest[:, 1]).clamp(min=0)
            iou = inter / (a0 + ar - inter + 1e-6)
            sel = iou < nms_iou
            boxes, scores = rest[sel], scores[1:][sel]
        results.append(kept)
    return results


class Z30TinyDet(nn.Module):
    def __init__(self, width: float = 1.0):
        super().__init__()
        c1 = max(8, int(round(16 * width)))
        c2 = max(16, int(round(32 * width)))
        c3 = max(32, int(round(64 * width)))
        c4 = max(48, int(round(96 * width)))

        # 160x112 -> 80x56
        self.stem = conv_bn_relu6(1, c1, k=3, s=2, p=1)
        # 80x56 -> 40x28
        self.s1 = nn.Sequential(DWSep(c1, c2, s=2), DWSep(c2, c2, s=1))
        # 40x28 -> 20x14 (stride 8)
        self.s2 = nn.Sequential(DWSep(c2, c3, s=2), DWSep(c3, c3, s=1), DWSep(c3, c3, s=1))
        # 20x14 -> 10x7 (stride 16)
        self.s3 = nn.Sequential(DWSep(c3, c4, s=2), DWSep(c4, c4, s=1))

        # Tiny FPN: project stride-16 -> c3, nearest 2x upsample, add to stride-8, refine
        self.fpn_lat = conv_bn_relu6(c4, c3, k=1, s=1, p=0)
        self.fpn_out = DWSep(c3, c3, s=1)

        # Anchor-free single-class head: (obj, tx, ty, tw, th)
        self.head = nn.Conv2d(c3, 5, kernel_size=1, stride=1, padding=0, bias=True)
        self._init_head()

    def _init_head(self) -> None:
        nn.init.normal_(self.head.weight, std=0.01)
        nn.init.zeros_(self.head.bias)
        self.head.bias.data[0] = -math.log((1.0 - 0.01) / 0.01)
        self.head.bias.data[3] = 1.386
        self.head.bias.data[4] = 1.386

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.stem(x)
        x = self.s1(x)
        p3 = self.s2(x)                                        # (N, c3, 14, 20)
        p4 = self.s3(p3)                                       # (N, c4,  7, 10)
        up = F.interpolate(self.fpn_lat(p4), size=p3.shape[-2:], mode='nearest')
        feat = self.fpn_out(p3 + up)
        return self.head(feat)


def decode_predictions(pred: torch.Tensor, score_thr: float = 0.35, nms_iou: float = 0.45, max_det: int = 8):
    """Decode (N, 5, 14, 20) raw logits into per-image list of [x1, y1, x2, y2, score] in 160x112 coords."""
    n, _, gh, gw = pred.shape
    device = pred.device
    ys, xs = torch.meshgrid(torch.arange(gh, device=device), torch.arange(gw, device=device), indexing='ij')

    obj = torch.sigmoid(pred[:, 0])                            # (N, gh, gw)
    peak = F.max_pool2d(obj.unsqueeze(1), kernel_size=3, stride=1, padding=1).squeeze(1)
    keep_mask = (obj == peak) & (obj >= score_thr)

    cx = (xs.unsqueeze(0) + torch.sigmoid(pred[:, 1])) * STRIDE
    cy = (ys.unsqueeze(0) + torch.sigmoid(pred[:, 2])) * STRIDE
    bw = torch.exp(pred[:, 3].clamp(-2.5, 4.0)) * STRIDE
    bh = torch.exp(pred[:, 4].clamp(-2.5, 4.0)) * STRIDE

    x1 = (cx - 0.5 * bw).clamp(0.0, float(IN_W))
    y1 = (cy - 0.5 * bh).clamp(0.0, float(IN_H))
    x2 = (cx + 0.5 * bw).clamp(0.0, float(IN_W))
    y2 = (cy + 0.5 * bh).clamp(0.0, float(IN_H))

    results = []
    for i in range(n):
        m = keep_mask[i]
        if not m.any():
            results.append([])
            continue
        scores = obj[i][m]
        boxes = torch.stack([x1[i][m], y1[i][m], x2[i][m], y2[i][m]], dim=-1)
        order = torch.argsort(scores, descending=True)
        boxes, scores = boxes[order], scores[order]

        kept = []
        while len(scores) > 0 and len(kept) < max_det:
            b0, s0 = boxes[0], scores[0]
            kept.append([float(b0[0]), float(b0[1]), float(b0[2]), float(b0[3]), float(s0)])
            if len(scores) == 1:
                break
            rest = boxes[1:]
            ix1 = torch.maximum(b0[0], rest[:, 0])
            iy1 = torch.maximum(b0[1], rest[:, 1])
            ix2 = torch.minimum(b0[2], rest[:, 2])
            iy2 = torch.minimum(b0[3], rest[:, 3])
            inter = (ix2 - ix1).clamp(min=0) * (iy2 - iy1).clamp(min=0)
            a0 = (b0[2] - b0[0]).clamp(min=0) * (b0[3] - b0[1]).clamp(min=0)
            ar = (rest[:, 2] - rest[:, 0]).clamp(min=0) * (rest[:, 3] - rest[:, 1]).clamp(min=0)
            iou = inter / (a0 + ar - inter + 1e-6)
            sel = iou < nms_iou
            boxes, scores = rest[sel], scores[1:][sel]
        results.append(kept)
    return results


def to_z30_frame_box(x1: float, y1: float, x2: float, y2: float, det_h: int = 228):
    """Convert a 160x112 box into Z30 384x256 whole-frame (cx, cy, size) square box.

    Matches Z30's 320x228 detection window (offset col=32, row=(256-det_h)//2).
    """
    sx = 320.0 / IN_W
    sy = float(det_h) / IN_H
    col_off = 32.0
    row_off = (256.0 - det_h) * 0.5
    cx = (x1 + x2) * 0.5 * sx + col_off
    cy = (y1 + y2) * 0.5 * sy + row_off
    size = max((x2 - x1) * sx, (y2 - y1) * sy)
    return int(round(cx)), int(round(cy)), int(round(size))


def count_params_and_macs(model: nn.Module, in_w: int = IN_W, in_h: int = IN_H) -> tuple[int, int]:
    params = sum(p.numel() for p in model.parameters())
    macs = 0
    hooks = []

    def conv_hook(m: nn.Conv2d, inp, out):
        nonlocal macs
        _, _, oh, ow = out.shape
        kh, kw = m.kernel_size
        macs += oh * ow * m.out_channels * (m.in_channels // m.groups) * kh * kw

    for m in model.modules():
        if isinstance(m, nn.Conv2d):
            hooks.append(m.register_forward_hook(conv_hook))
    with torch.no_grad():
        model.eval()
        dev = next(model.parameters()).device
        model(torch.zeros(1, 1, in_h, in_w, device=dev))
    for h in hooks:
        h.remove()
    return params, macs


if __name__ == '__main__':
    m1 = Z30TinyDet()
    p1, macs1 = count_params_and_macs(m1)
    print(f'Z30TinyDet (v1):   {p1:,} params ({p1 / 1024:.1f} KB INT8), {macs1 / 1e6:.2f} MMACs @ {IN_W}x{IN_H}')
    m2 = Z30TinyDetV2()
    p2, macs2 = count_params_and_macs(m2, Z30TinyDetV2.IN_W, Z30TinyDetV2.IN_H)
    print(f'Z30TinyDetV2 (v2): {p2:,} params ({p2 / 1024:.1f} KB INT8), {macs2 / 1e6:.2f} MMACs @ {Z30TinyDetV2.IN_W}x{Z30TinyDetV2.IN_H}')
