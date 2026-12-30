# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fold BatchNorm, calibrate INT8 quantization, verify accuracy, and export for Z30 Cortex-A7.

Supports both Z30TinyDet (v1, 160x112 single-scale) and Z30TinyDetV2 (v2, 192x128 dual-scale).

Usage:
  python research/detect/car/export_int8.py --ckpt research/detect/car/runs/car_v2/best.pt
"""
import argparse
import json
import struct
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader

from dataset import CarDataset, collate_fn
from model import IN_H, IN_W, STRIDE, Z30TinyDet, Z30TinyDetV2, focus_slice
from train import evaluate

HERE = Path(__file__).resolve().parent


def fold_conv_bn(conv: nn.Conv2d, bn: nn.BatchNorm2d) -> tuple[torch.Tensor, torch.Tensor]:
    w = conv.weight.detach().float()
    gamma = bn.weight.detach().float()
    beta = bn.bias.detach().float()
    mean = bn.running_mean.detach().float()
    var = bn.running_var.detach().float()
    scale = gamma / torch.sqrt(var + bn.eps)
    return w * scale.reshape(-1, 1, 1, 1), beta - mean * scale


def extract_folded_layers(model, arch: str) -> list[dict]:
    layers = []

    def add_cbr(name: str, seq: nn.Sequential):
        w, b = fold_conv_bn(seq[0], seq[1])
        c = seq[0]
        layers.append(dict(name=name, w=w, b=b, stride=c.stride[0], pad=c.padding[0],
                           dilation=c.dilation[0], groups=c.groups, relu6=True))

    add_cbr('stem', model.stem)
    for i, blk in enumerate(model.s1):
        add_cbr(f's1_{i}_dw', blk.dw); add_cbr(f's1_{i}_pw', blk.pw)
    for i, blk in enumerate(model.s2):
        add_cbr(f's2_{i}_dw', blk.dw); add_cbr(f's2_{i}_pw', blk.pw)
    if arch == 'v1':
        for i, blk in enumerate(model.s3):
            add_cbr(f's3_{i}_dw', blk.dw); add_cbr(f's3_{i}_pw', blk.pw)
    add_cbr('fpn_lat', model.fpn_lat)
    if arch == 'v2':
        add_cbr('p3_out_dw', model.p3_out.dw); add_cbr('p3_out_pw', model.p3_out.pw)
    else:
        add_cbr('fpn_out_dw', model.fpn_out.dw); add_cbr('fpn_out_pw', model.fpn_out.pw)
    layers.append(dict(name='head', w=model.head.weight.detach().float(),
                       b=model.head.bias.detach().float(), stride=1, pad=0, dilation=1, groups=1, relu6=False))
    return layers


class FakeINT8Net(nn.Module):
    """Exact simulation of Cortex-A7 INT8 inference for both v1 and v2."""

    def __init__(self, layers: list[dict], arch: str):
        super().__init__()
        self.layers = layers
        self.arch = arch
        for lyr in self.layers:
            w = lyr['w']
            w_max = w.abs().amax(dim=(1, 2, 3)).clamp(min=1e-6)
            w_scale = w_max / 127.0
            lyr['w_q'] = torch.round(w / w_scale.reshape(-1, 1, 1, 1)).clamp(-127, 127).to(torch.int8)
            lyr['w_scale'] = w_scale
            lyr['out_scale'] = 6.0 / 255.0 if lyr['relu6'] else None

    def _run(self, x: torch.Tensor, lyr: dict) -> torch.Tensor:
        w_deq = lyr['w_q'].float().to(x.device) * lyr['w_scale'].to(x.device).reshape(-1, 1, 1, 1)
        b = lyr['b'].to(x.device)
        y = F.conv2d(x, w_deq, b, stride=lyr['stride'], padding=lyr['pad'],
                     dilation=lyr.get('dilation', 1), groups=lyr['groups'])
        if lyr['relu6']:
            y = torch.clamp(y, 0.0, 6.0)
            s = lyr['out_scale']
            y = torch.round(y / s).clamp(0, 255) * s
        return y

    @staticmethod
    def _qadd(a: torch.Tensor, b: torch.Tensor, max_val: float = 12.0) -> torch.Tensor:
        s = max_val / 255.0
        return torch.round((a + b) / s).clamp(0, 255) * s

    def forward(self, x: torch.Tensor):
        x = torch.round(x * 255.0).clamp(0, 255) / 255.0
        by = {l['name']: l for l in self.layers}

        if self.arch == 'v1':
            x = self._run(x, by['stem'])
            for i in range(2):
                x = self._run(self._run(x, by[f's1_{i}_dw']), by[f's1_{i}_pw'])
            for i in range(3):
                x = self._run(self._run(x, by[f's2_{i}_dw']), by[f's2_{i}_pw'])
            p3 = x
            for i in range(2):
                x = self._run(self._run(x, by[f's3_{i}_dw']), by[f's3_{i}_pw'])
            lat = self._run(x, by['fpn_lat'])
            up = F.interpolate(lat, size=p3.shape[-2:], mode='nearest')
            feat = self._qadd(p3, up)
            feat = self._run(self._run(feat, by['fpn_out_dw']), by['fpn_out_pw'])
            return self._run(feat, by['head'])

        # v2 (144x96 Focus + 5-Res + Dilated): Focus -> stem -> s1 (P3) -> s2 (P4) -> FPN -> shared head
        x = self._run(focus_slice(x), by['stem'])
        x = self._run(self._run(x, by['s1_0_dw']), by['s1_0_pw'])
        x = self._qadd(x, self._run(self._run(x, by['s1_1_dw']), by['s1_1_pw']))
        x = self._qadd(x, self._run(self._run(x, by['s1_2_dw']), by['s1_2_pw']))
        p3 = x

        x = self._run(self._run(x, by['s2_0_dw']), by['s2_0_pw'])
        x = self._qadd(x, self._run(self._run(x, by['s2_1_dw']), by['s2_1_pw']))
        x = self._qadd(x, self._run(self._run(x, by['s2_2_dw']), by['s2_2_pw']))

        lat = self._run(x, by['fpn_lat'])
        up = F.interpolate(lat, size=p3.shape[-2:], mode='nearest')
        f3_in = self._qadd(p3, up, max_val=18.0)
        f3 = self._qadd(f3_in, self._run(self._run(f3_in, by['p3_out_dw']), by['p3_out_pw']), max_val=24.0)
        return self._run(f3, by['head']), self._run(lat, by['head'])


def write_binary(layers: list[dict], out_bin: Path, arch: str, in_w: int, in_h: int) -> int:
    ver = 2 if arch == 'v2' else 1
    buf = bytearray()
    buf += b'Z30D' + struct.pack('<4I', ver, len(layers), in_w, in_h)
    for lyr in layers:
        wq = lyr['w_q'].cpu().numpy()
        oc, ic, kh, kw = wq.shape
        flags = lyr['groups'] | (int(lyr['relu6']) << 16) | (lyr.get('dilation', 1) << 24)
        buf += struct.pack('<7I', oc, ic, kh, kw, lyr['stride'], lyr['pad'], flags)
        buf += lyr['w_scale'].cpu().numpy().astype('<f4').tobytes()
        buf += lyr['b'].cpu().numpy().astype('<f4').tobytes()
        buf += wq.astype(np.int8).tobytes()
        if len(buf) % 4:
            buf += bytes(4 - len(buf) % 4)
    out_bin.write_bytes(buf)
    print(f'Wrote {out_bin}: {len(buf):,} bytes ({len(buf) / 1024:.1f} KB)')
    return len(buf)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--ckpt', type=Path, required=True)
    ap.add_argument('--data-dir', type=Path, default=HERE / 'data')
    ap.add_argument('--out', type=Path, default=None)
    ap.add_argument('--status-file', type=Path, default=None)
    args = ap.parse_args()

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    ckpt = torch.load(args.ckpt, map_location=device, weights_only=False)
    arch = ckpt.get('arch', 'v1')
    width = ckpt.get('width', 1.0)
    if arch == 'v2':
        in_w, in_h, strides = Z30TinyDetV2.IN_W, Z30TinyDetV2.IN_H, Z30TinyDetV2.STRIDES
        model = Z30TinyDetV2(width=width).to(device)
    else:
        in_w, in_h, strides = IN_W, IN_H, (STRIDE,)
        model = Z30TinyDet(width=width).to(device)
    model.load_state_dict(ckpt.get('ema', ckpt['model']))
    model.eval()

    layers = extract_folded_layers(model, arch)
    qnet = FakeINT8Net(layers, arch).to(device).eval()

    val_ds = CarDataset(args.data_dir, args.data_dir / 'val.jsonl', train=False,
                        in_w=in_w, in_h=in_h, multi_scale=(arch == 'v2'))
    val_loader = DataLoader(val_ds, batch_size=64, shuffle=False, collate_fn=collate_fn)

    fp_m = evaluate(model, val_loader, device, strides=strides, in_w=in_w, in_h=in_h)
    q_m = evaluate(qnet, val_loader, device, strides=strides, in_w=in_w, in_h=in_h)
    print(f'FP32 ({arch}): AP50={fp_m["ap50"]:.4f} P={fp_m["prec"]:.3f} R={fp_m["rec"]:.3f} NegFPR={fp_m["neg_fpr"]:.3f}')
    print(f'INT8 ({arch}): AP50={q_m["ap50"]:.4f} P={q_m["prec"]:.3f} R={q_m["rec"]:.3f} NegFPR={q_m["neg_fpr"]:.3f}')

    out_bin = args.out or args.ckpt.with_name('car_int8.bin')
    nbytes = write_binary(layers, out_bin, arch, in_w, in_h)
    if args.status_file is not None:
        args.status_file.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(dict(
            fp32=fp_m, int8=q_m, bin_path=str(out_bin), bin_bytes=nbytes, finished=True,
        ), ensure_ascii=False)
        try:
            args.status_file.write_text(payload, encoding='utf-8')
        except OSError:
            pass


if __name__ == '__main__':
    main()
