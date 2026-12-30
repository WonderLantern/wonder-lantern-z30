# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pure PyTorch GPU loader for YuNet (face_detection_yunet_2023mar.onnx, MIT).

  python research/detect/face/yunet_teacher.py

Loads weights directly via a minimal protobuf parser (no `onnx` dependency) into a
frozen PyTorch module so distillation runs on the GPU at native 384 x 256 resolution
with zero CPU/ONNXRuntime overhead. Self-tests exact parity with onnxruntime on
640 x 640 and benchmarks recall & throughput at native 384 x 256 on inject2.
"""

import struct
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

HERE = Path(__file__).resolve().parent
YUNET_ONNX = HERE / 'data' / 'yunet' / 'face_detection_yunet_2023mar.onnx'
STRIDES = (8, 16, 32)


def _read_varint(buf, i):
    val = shift = 0
    while True:
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, i
        shift += 7


def _parse_msg(buf):
    i, out = 0, []
    n = len(buf)
    while i < n:
        tag, i = _read_varint(buf, i)
        fn, wt = tag >> 3, tag & 7
        if wt == 0:
            val, i = _read_varint(buf, i)
        elif wt == 1:
            val = buf[i : i + 8]
            i += 8
        elif wt == 2:
            length, i = _read_varint(buf, i)
            val = buf[i : i + length]
            i += length
        elif wt == 5:
            val = buf[i : i + 4]
            i += 4
        else:
            raise ValueError(f'Unsupported protobuf wire type {wt}')
        out.append((fn, wt, val))
    return out


def _parse_tensor(buf):
    dims, name, dtype = [], '', 0
    raw, floats = b'', []
    for fn, wt, val in _parse_msg(buf):
        if fn == 1:
            if wt == 0:
                dims.append(val)
            else:
                j = 0
                while j < len(val):
                    d, j = _read_varint(val, j)
                    dims.append(d)
        elif fn == 2:
            dtype = val
        elif fn == 4:
            if wt == 5:
                floats.append(struct.unpack('<f', val)[0])
            else:
                floats.extend(struct.unpack(f'<{len(val) // 4}f', val))
        elif fn == 8:
            name = val.decode('utf-8')
        elif fn == 9:
            raw = val
    if dtype == 1:  # FLOAT
        arr = np.frombuffer(raw, '<f4').copy() if raw else np.asarray(floats, np.float32)
        return name, arr.reshape(dims) if dims else arr
    return name, None


def _load_onnx_weights(path=YUNET_ONNX):
    """Return {node_name: (weight_np, bias_np, conv_attrs)} from the ONNX graph."""
    data = Path(path).read_bytes()
    graph = next(val for fn, _, val in _parse_msg(data) if fn == 7)
    gfields = _parse_msg(graph)
    inits = {}
    for fn, _, val in gfields:
        if fn == 5:
            name, arr = _parse_tensor(val)
            if arr is not None:
                inits[name] = arr
    convs = {}
    for fn, _, val in gfields:
        if fn != 1:
            continue
        ins, op, name, attrs = [], '', '', {}
        for f2, _, v2 in _parse_msg(val):
            if f2 == 1:
                ins.append(v2.decode('utf-8'))
            elif f2 == 3:
                name = v2.decode('utf-8')
            elif f2 == 4:
                op = v2.decode('utf-8')
            elif f2 == 5:
                aname, ai, aints = '', None, []
                for f3, w3, v3 in _parse_msg(v2):
                    if f3 == 1:
                        aname = v3.decode('utf-8')
                    elif f3 == 3:
                        ai = v3
                    elif f3 == 8:
                        if w3 == 0:
                            aints.append(v3)
                        else:
                            j = 0
                            while j < len(v3):
                                d, j = _read_varint(v3, j)
                                aints.append(d)
                if aints:
                    attrs[aname] = aints
                elif ai is not None:
                    attrs[aname] = ai
        if op == 'Conv':
            w = inits[ins[1]]
            b = inits[ins[2]] if len(ins) > 2 else None
            convs[name] = (w, b, attrs)
    return convs


def _make_conv(convs, name):
    w, b, attrs = convs[name]
    oc, ic_g, kh, kw = w.shape
    group = int(attrs.get('group', 1))
    stride = tuple(int(v) for v in attrs.get('strides', (1, 1)))
    pads = tuple(int(v) for v in attrs.get('pads', (0, 0, 0, 0)))
    assert pads[0] == pads[2] and pads[1] == pads[3], f'Asymmetric pad in {name}: {pads}'
    dil = tuple(int(v) for v in attrs.get('dilations', (1, 1)))
    layer = nn.Conv2d(
        ic_g * group,
        oc,
        (kh, kw),
        stride=stride,
        padding=(pads[0], pads[1]),
        dilation=dil,
        groups=group,
        bias=b is not None,
    )
    with torch.no_grad():
        layer.weight.copy_(torch.from_numpy(w))
        if b is not None:
            layer.bias.copy_(torch.from_numpy(b))
    return layer


class _DPUnit(nn.Module):
    def __init__(self, convs, pw_name, dw_name, relu=True):
        super().__init__()
        self.pw = _make_conv(convs, pw_name)
        self.dw = _make_conv(convs, dw_name)
        self.relu = relu

    def forward(self, x):
        x = self.dw(self.pw(x))
        return F.relu(x, inplace=False) if self.relu else x


class YuNetTeacher(nn.Module):
    """Frozen PyTorch replica of face_detection_yunet_2023mar.onnx (MIT)."""

    def __init__(self, onnx_path=YUNET_ONNX):
        super().__init__()
        c = _load_onnx_weights(onnx_path)
        self.conv0 = _make_conv(c, 'Conv_0')
        self.m0_u2 = _DPUnit(c, 'Conv_2', 'Conv_3')
        self.m1_u1 = _DPUnit(c, 'Conv_6', 'Conv_7')
        self.m1_u2 = _DPUnit(c, 'Conv_9', 'Conv_10')
        self.m2_u1 = _DPUnit(c, 'Conv_12', 'Conv_13')
        self.m2_u2 = _DPUnit(c, 'Conv_15', 'Conv_16')
        self.m3_u1 = _DPUnit(c, 'Conv_19', 'Conv_20')
        self.m3_u2 = _DPUnit(c, 'Conv_22', 'Conv_23')
        self.m4_u1 = _DPUnit(c, 'Conv_26', 'Conv_27')
        self.m4_u2 = _DPUnit(c, 'Conv_29', 'Conv_30')
        self.m5_u1 = _DPUnit(c, 'Conv_33', 'Conv_34')
        self.m5_u2 = _DPUnit(c, 'Conv_36', 'Conv_37')
        self.m5_u3 = _DPUnit(c, 'Conv_39', 'Conv_40')

        self.neck_4 = _DPUnit(c, 'Conv_45', 'Conv_46')
        self.neck_3 = _DPUnit(c, 'Conv_51', 'Conv_52')

        self.cls = nn.ModuleList([_DPUnit(c, f'Conv_{54 + i}', f'Conv_{55 + i}', relu=False) for i in (0, 2, 4)])
        self.bbox = nn.ModuleList([_DPUnit(c, f'Conv_{60 + i}', f'Conv_{61 + i}', relu=False) for i in (0, 2, 4)])
        self.obj = nn.ModuleList([_DPUnit(c, f'Conv_{66 + i}', f'Conv_{67 + i}', relu=False) for i in (0, 2, 4)])
        self.kps = nn.ModuleList([_DPUnit(c, f'Conv_{72 + i}', f'Conv_{73 + i}', relu=False) for i in (0, 2, 4)])

        for p in self.parameters():
            p.requires_grad_(False)
        self.eval()

    def forward_raw(self, x):
        """x: (N, 3, H, W) float in [0, 255]. Returns (cls_list, obj_list, bbox_list, kps_list, feats)."""
        x = F.relu(self.conv0(x))
        x = F.max_pool2d(self.m0_u2(x), 2, 2)
        x = self.m1_u2(self.m1_u1(x))
        s8 = self.m2_u2(self.m2_u1(x))
        x = F.max_pool2d(s8, 2, 2)
        s16 = self.m3_u2(self.m3_u1(x))
        x = F.max_pool2d(s16, 2, 2)
        s32 = self.m4_u2(self.m4_u1(x))
        x = F.max_pool2d(s32, 2, 2)
        p5 = self.m5_u3(self.m5_u2(self.m5_u1(x)))
        p4 = self.neck_4(F.interpolate(p5, scale_factor=2, mode='nearest') + s32)
        p3 = self.neck_3(F.interpolate(p4, scale_factor=2, mode='nearest') + s16)
        feats = (p3, p4, p5)
        return (
            [h(f) for h, f in zip(self.cls, feats)],
            [h(f) for h, f in zip(self.obj, feats)],
            [h(f) for h, f in zip(self.bbox, feats)],
            [h(f) for h, f in zip(self.kps, feats)],
            feats,
        )

    @torch.no_grad()
    def forward(self, gray):
        """gray: (N, H, W) float in [0, 255].

        Returns dict with:
          score: list of 3 tensors (N, H/s, W/s) = sqrt(sigmoid(cls) * sigmoid(obj))
          boxes: list of 3 tensors (N, H/s, W/s, 4) decoded (x1, y1, x2, y2) in input pixels
          eyes:  list of 3 tensors (N, H/s, W/s, 4) decoded (ex1, ey1, ex2, ey2) in input pixels
          feats: tuple of 3 tensors (p3, p4, p5), each (N, 64, H/s, W/s)
        YuNet's grid uses at = [0, 1, ..., W/s - 1] (NO +0.5 offset).
        """
        x = gray[:, None].expand(-1, 3, -1, -1) if gray.ndim == 3 else gray
        cls_l, obj_l, bbox_l, kps_l, feats = self.forward_raw(x)
        scores, boxes, eyes = [], [], []
        for s, cl, ob, bb, kp in zip(STRIDES, cls_l, obj_l, bbox_l, kps_l):
            _, _, fh, fw = cl.shape
            yy, xx = torch.meshgrid(
                torch.arange(fh, device=x.device, dtype=x.dtype),
                torch.arange(fw, device=x.device, dtype=x.dtype),
                indexing='ij',
            )
            at = torch.stack([xx, yy], -1)[None]  # (1, fh, fw, 2)
            sc = torch.sqrt((cl[:, 0].sigmoid() * ob[:, 0].sigmoid()).clamp(min=0.0))
            b = bb.permute(0, 2, 3, 1)
            centre = (at + b[..., :2]) * s
            half = torch.exp(b[..., 2:4].clamp(-10.0, 10.0)) * (s * 0.5)
            bx = torch.cat([centre - half, centre + half], -1)
            k = kp.permute(0, 2, 3, 1)
            e1 = (at + k[..., 0:2]) * s
            e2 = (at + k[..., 2:4]) * s
            scores.append(sc)
            boxes.append(bx)
            eyes.append(torch.cat([e1, e2], -1))
        return dict(score=scores, boxes=boxes, eyes=eyes, feats=feats)

    @torch.no_grad()
    def detect(self, gray, floor=0.1, nms=0.45, keep=50):
        """Per image (m, 9) array: x1, y1, x2, y2, score, ex1, ey1, ex2, ey2."""
        out = self(gray)
        n = gray.shape[0]
        sc = torch.cat([v.flatten(1) for v in out['score']], 1)
        bx = torch.cat([v.flatten(1, 2) for v in out['boxes']], 1)
        ey = torch.cat([v.flatten(1, 2) for v in out['eyes']], 1)
        sc, order = sc.topk(min(200, sc.shape[1]), 1)
        bx = bx.gather(1, order[..., None].expand(-1, -1, 4))
        ey = ey.gather(1, order[..., None].expand(-1, -1, 4))
        sc_np, bx_np, ey_np = sc.cpu().numpy(), bx.cpu().numpy(), ey.cpu().numpy()
        results = []
        for s, b, e in zip(sc_np, bx_np, ey_np):
            m = s > floor
            s, b, e = s[m], b[m], e[m]
            kept = []
            while len(s) and len(kept) < keep:
                kept.append((b[0], s[0], e[0]))
                if len(s) == 1:
                    break
                iw = np.clip(np.minimum(b[1:, 2], b[0, 2]) - np.maximum(b[1:, 0], b[0, 0]), 0, None)
                ih = np.clip(np.minimum(b[1:, 3], b[0, 3]) - np.maximum(b[1:, 1], b[0, 1]), 0, None)
                inter = iw * ih
                a0 = max((b[0, 2] - b[0, 0]) * (b[0, 3] - b[0, 1]), 1e-6)
                a1 = np.maximum((b[1:, 2] - b[1:, 0]) * (b[1:, 3] - b[1:, 1]), 1e-6)
                alive = inter / (a0 + a1 - inter + 1e-6) < nms
                s, b, e = s[1:][alive], b[1:][alive], e[1:][alive]
            if kept:
                results.append(np.array([[*b_, s_, *e_] for b_, s_, e_ in kept], np.float32))
            else:
                results.append(np.zeros((0, 9), np.float32))
        return results


def _selftest():
    import json
    import sys
    import onnxruntime as ort

    sys.path[:0] = [str(HERE), str(HERE.parent)]
    import fusion as fu
    import inject_test as it
    import screen_test as st

    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    img = rng.uniform(0, 255, (1, 3, 640, 640)).astype(np.float32)

    sess = ort.InferenceSession(str(YUNET_ONNX), providers=['CPUExecutionProvider'])
    ort_names = [o.name for o in sess.get_outputs()]
    ort_out = dict(zip(ort_names, sess.run(None, {sess.get_inputs()[0].name: img})))

    model = YuNetTeacher().eval()
    with torch.no_grad():
        cls_l, obj_l, bbox_l, kps_l, _ = model.forward_raw(torch.from_numpy(img))

    max_diff = 0.0
    for i, s in enumerate(STRIDES):
        checks = {
            f'cls_{s}': cls_l[i].sigmoid().permute(0, 2, 3, 1).reshape(1, -1, 1).numpy(),
            f'obj_{s}': obj_l[i].sigmoid().permute(0, 2, 3, 1).reshape(1, -1, 1).numpy(),
            f'bbox_{s}': bbox_l[i].permute(0, 2, 3, 1).reshape(1, -1, 4).numpy(),
            f'kps_{s}': kps_l[i].permute(0, 2, 3, 1).reshape(1, -1, 10).numpy(),
        }
        for name, got in checks.items():
            diff = float(np.abs(got - ort_out[name]).max())
            max_diff = max(max_diff, diff)
            print(f'  {name:8} max abs diff = {diff:.2e}')
    assert max_diff < 1e-4, f'YuNetTeacher mismatch vs onnxruntime: {max_diff}'
    print(f'ONNX parity OK (max diff {max_diff:.2e})')

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    model = model.to(device)
    if device.type == 'cuda':
        dummy = torch.rand(64, 256, 384, device=device) * 255.0
        for _ in range(5):
            _ = model(dummy)
        torch.cuda.synchronize()
        t0 = time.perf_counter()
        for _ in range(30):
            _ = model(dummy)
        torch.cuda.synchronize()
        ms = (time.perf_counter() - t0) * 1000.0 / 30.0
        print(f'RTX throughput at native 384x256, batch 64: {ms:.2f} ms/batch')

    # Benchmark native 384x256 on inject2
    folder = fu.RUNS.parent / 'data' / 'inject2'
    raw_path = fu.RUNS.parent / 'data' / 'results' / 'fuse2.npz'
    if raw_path.exists():
        raw = np.load(raw_path)['raw']
        results = [[it.parse(r.tobytes()) for r in f] for f in raw]
        pictures = np.load(folder / 'pictures.npy', mmap_mode='r')
        truth = json.loads((folder / 'truth.json').read_text())
        images, truths, areas, stock, kept = it.prepare(pictures, truth, results)
        dets = []
        for i in range(0, len(images), 64):
            batch = torch.from_numpy(np.stack(images[i : i + 64])).to(device).float()
            for d in model.detect(batch, floor=0.1, nms=0.45, keep=50):
                dets.append(
                    [
                        (
                            float((x1 + x2) * 0.5),
                            float((y1 + y2) * 0.5),
                            float(np.sqrt(max((x2 - x1) * (y2 - y1), 1.0))),
                            float(sc),
                        )
                        for x1, y1, x2, y2, sc in d[:, :5]
                    ]
                )
        rows = st.tally(dets, truths)[0]
        for ft in (19, 32):
            thr = st.level_for(rows, ft)
            f, got, of, parts = st.numbers(rows, thr)
            print(
                f'Native 384x256 YuNet @{f} false (thr={thr:.3f}): {got / of:.1%}  '
                + '/'.join(f'{a / max(b, 1):.0%}' for a, b in parts)
            )


if __name__ == '__main__':
    _selftest()
