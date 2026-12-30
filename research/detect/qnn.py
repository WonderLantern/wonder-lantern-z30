# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""int8 models for research/detect/modules/qnn: shapes, packing (QNN1), the integer reference and
a Unicorn runner that counts instructions.

  python research/detect/qnn.py          instructions and multiply-accumulates of both networks

det_net: Z30TinyDetV2's shape (144 x 96, 8-bit head). roi_net: a 48 x 48 crop -> 6 x 6 x 8.
Weights are random and requantization is set from the test frame, so activations are spread over
0..255; the networks are for timing and detect nothing. A trained model packs the same way.
"""
import struct
import subprocess
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
MODULE = HERE / 'modules' / 'qnn'
CONV3, DW3, PW, ADD, UPADD, ADD_SIGNED, UPADD_SIGNED = 1, 2, 3, 4, 5, 6, 7
NAMES = {CONV3: 'conv3x3', DW3: 'dw3x3', PW: 'conv1x1', ADD: 'add', UPADD: 'up+add',
         ADD_SIGNED: 'add_s', UPADD_SIGNED: 'up+add_s'}
HEAD, OP = '<16I', '<4B6H5I'
MAGIC = 0x314E4E51
MAGIC_V2 = 0x324E4E51
SHIFT = 34
FRAME_W, FRAME_H = 384, 256
ROI = (150, 60, 90)                      # qnn_bench.c ROI_X, ROI_Y, ROI_SIZE


def test_frame():
    """qnn_bench.c make_frame."""
    y, x = np.mgrid[0:FRAME_H, 0:FRAME_W].astype(np.uint32)
    noise = ((x * 40503 + y * 30029) * np.uint32(2654435761)) >> 28      # uint32, wraps
    return (((x >> 1) + (y >> 1) + (((x >> 5) ^ (y >> 5)) & 1) * 60 + noise) & 255).astype(np.uint8)


def _mean4(img, ys, xs):
    s = img.astype(np.int64)
    a = s[np.ix_(ys, xs)] + s[np.ix_(ys, xs + 1)] + s[np.ix_(ys + 1, xs)] + s[np.ix_(ys + 1, xs + 1)]
    return (a + 2) >> 2


def _focus(img):
    return np.stack([img[0::2, 0::2], img[0::2, 1::2], img[1::2, 0::2], img[1::2, 1::2]], -1)


def prep_frame(img):
    return _focus(_mean4(img, np.arange(96) * 8 // 3, np.arange(144) * 8 // 3))


def prep_roi(img, x, y, size):
    step = size * 256 // 48
    at = (np.arange(48) * step + step // 2 - 128) >> 8
    return _focus(_mean4(img, np.clip(y + at, 0, 254), np.clip(x + at, 0, 382)))


def op(kind, name, ins, oc, stride=1, dil=1):
    return dict(type=kind, name=name, ins=ins, oc=oc, stride=stride, dil=dil)


def det_net():
    ops = [op(CONV3, 'stem', ['input'], 16, 2)]
    last = 'stem'

    def dwsep(name, oc, stride=1, dil=1, res=False):
        nonlocal last
        ops.append(op(DW3, name + '.dw', [last], None, stride, dil))
        ops.append(op(PW, name + '.pw', [name + '.dw'], oc))
        if res:
            ops.append(op(ADD, name, [last, name + '.pw'], oc))
        last = name if res else name + '.pw'
    dwsep('s1a', 40, 2); dwsep('s1b', 40, res=True); dwsep('s1c', 40, dil=2, res=True)
    p3 = last
    dwsep('s2a', 80, 2); dwsep('s2b', 80, res=True); dwsep('s2c', 80, dil=2, res=True)
    ops.append(op(PW, 'lat', [last], 40))
    ops.append(op(UPADD, 'fpn', [p3, 'lat'], 40))
    last = 'fpn'
    dwsep('p3', 40, res=True)
    ops += [op(PW, 'head3', [last], 8), op(PW, 'head4', ['lat'], 8)]
    return dict(name='det', shape=(48, 72, 4), ops=ops, outputs=['head3', 'head4'])


def roi_net():
    ops = [op(CONV3, 'stem', ['input'], 16, 2),
           op(DW3, 'a.dw', ['stem'], None), op(PW, 'a.pw', ['a.dw'], 32),
           op(DW3, 'b.dw', ['a.pw'], None, 2), op(PW, 'b.pw', ['b.dw'], 64),
           op(DW3, 'c.dw', ['b.pw'], None), op(PW, 'c.pw', ['c.dw'], 64), op(ADD, 'c', ['b.pw', 'c.pw'], 64),
           op(PW, 'head', ['c'], 8)]
    return dict(name='roi', shape=(24, 24, 4), ops=ops, outputs=['head'])


def _windows(x, stride, dil):
    """(oh, ow, 9, c) windows of a 3x3 with padding = dilation."""
    h, w, c = x.shape
    p = np.pad(x, ((dil, dil), (dil, dil), (0, 0)))
    ys, xs = np.arange((h - 1) // stride + 1) * stride, np.arange((w - 1) // stride + 1) * stride
    return np.stack([p[np.ix_(ys + i * dil, xs + j * dil)] for i in range(3) for j in range(3)], 2)


def _accumulate(o, x):
    if o['type'] == PW:
        return x @ o['w'].T
    win = _windows(x, o['stride'], o['dil'])
    if o['type'] == DW3:
        return np.einsum('hwkc,ck->hwc', win, o['w'])
    return win.reshape(*win.shape[:2], -1) @ o['w'].T          # conv3: 9 positions x ic


def _add(o, a, b):
    if o['type'] in (UPADD, UPADD_SIGNED):
        b = b.repeat(2, 0).repeat(2, 1)
    if o['type'] in (ADD_SIGNED, UPADD_SIGNED):
        return np.clip(a + b - 128, 0, 255)
    return np.minimum(a + b, 255)


def run(net, x):
    """The integer reference: every tensor by name."""
    t = dict(input=x.astype(np.int64))
    for o in net['ops']:
        ins = [t[i] for i in o['ins']]
        t[o['name']] = (_add(o, *ins) if o['type'] in (ADD, UPADD, ADD_SIGNED, UPADD_SIGNED) else
                        np.clip((_accumulate(o, ins[0]) * o['M'] + o['B']) >> SHIFT, 0, 255))
    return t


def fill(net, x, seed):
    """Random weights; M and B put each channel's output on this input at about 60 +- 50."""
    rng = np.random.default_rng(seed)
    t = dict(input=x.astype(np.int64))
    for o in net['ops']:
        ins = [t[i] for i in o['ins']]
        ic = ins[0].shape[2]
        if o['type'] in (ADD, UPADD, ADD_SIGNED, UPADD_SIGNED):
            t[o['name']] = _add(o, *ins)
            continue
        o['oc'] = o['oc'] or ic
        o['w'] = rng.integers(-127, 128, (o['oc'], {PW: ic, DW3: 9, CONV3: 9 * ic}[o['type']]))
        acc = _accumulate(o, ins[0])
        scale = np.minimum(50.0 / np.maximum(acc.std((0, 1)), 1.0), 0.12)
        o['M'] = np.round(scale * 2 ** SHIFT).astype(np.int64)
        o['B'] = np.round((60 - acc.mean((0, 1)) * scale) * 2 ** SHIFT).astype(np.int64) + (1 << SHIFT - 1)
        t[o['name']] = np.clip((acc * o['M'] + o['B']) >> SHIFT, 0, 255)
    return t


def _pairs(lo, hi):
    return np.stack([lo, hi], -1).astype('<i2')


def pack_weights(o):
    w = o['w']
    if o['type'] == DW3:                 # per 4 channels: 5 position pairs x channels 0, 2, 1, 3
        k = np.concatenate([w, np.zeros((len(w), 1), w.dtype)], 1).reshape(-1, 4, 5, 2)
        return k.transpose(0, 2, 1, 3)[:, :, [0, 2, 1, 3]].astype('<i2').tobytes()
    q = w.reshape(len(w) // 2, 2, -1, 4).transpose(0, 2, 1, 3)       # (oc/2, ic/4, 2 outputs, 4 inputs)
    return np.stack([_pairs(q[..., 0], q[..., 2]), _pairs(q[..., 1], q[..., 3])], 2).tobytes()


def pack_rq(o):
    return b''.join(struct.pack('<iq', int(m), int(b)) for m, b in zip(o['M'], o['B']))


def output_hash(tensors, net):
    h = 2166136261
    for name in net['outputs']:
        for v in tensors[name].astype(np.uint8).tobytes():
            h = (h ^ v) * 16777619 & 0xFFFFFFFF
    return h


def op_macs(o, shapes):
    oh, ow, oc = shapes[o['name']]
    return {PW: oh * ow * oc * shapes[o['ins'][0]][2], DW3: oh * ow * oc * 9,
            CONV3: oh * ow * oc * 9 * shapes[o['ins'][0]][2]}.get(o['type'], 0)


def _place(net, sizes):
    """First-fit arena offsets by lifetime; outputs live to the end."""
    ops, end = net['ops'], len(net['ops'])
    born = {'input': -1, **{o['name']: i for i, o in enumerate(ops)}}
    dies = {n: max([i for i, o in enumerate(ops) if n in o['ins']], default=end) for n in born}
    dies.update({n: end for n in net['outputs']})
    at = {}
    for n in sorted(born, key=born.get):
        live = sorted((at[k], at[k] + sizes[k]) for k in at if dies[k] >= born[n])
        pos = 0
        for lo, hi in live:
            if pos + sizes[n] <= lo:
                break
            pos = max(pos, hi)
        at[n] = pos
    return at, max(at[n] + sizes[n] for n in at)


def pack(net, tensors):
    shapes = {k: v.shape for k, v in tensors.items()}
    ops = net['ops']
    for o in ops:
        oh, ow, oc = shapes[o['name']]
        ic = shapes[o['ins'][0]][2]
        assert oc % 4 == 0 and ic % 4 == 0 and oh * ow % 2 == 0, o['name']
        assert o['type'] != CONV3 or ic == 4
        if 'M' in o:
            assert np.abs(o['w']).max() <= 127 and 0 < o['M'].min() and o['M'].max() < 1 << 31, o['name']
    at, top = _place(net, {k: (int(np.prod(s)) + 31) & ~31 for k, s in shapes.items()})
    room = 0
    for o in ops:
        if o['type'] in (CONV3, DW3):
            h, w, c = shapes[o['ins'][0]]
            room = max(room, (h + 2 * o['dil']) * (w + 2 * o['dil']) * c)
    macs = [op_macs(o, shapes) for o in ops]
    n = len(ops)
    ends = min(((a, b) for a in range(1, n) for b in range(a + 1, n + 1)),
               key=lambda e: max(sum(macs[:e[0]]), sum(macs[e[0]:e[1]]), sum(macs[e[1]:])))
    table, body, base = b'', b'', 64 + 36 * n
    base_pad = -base % 8
    for o in ops:
        w_at = rq_at = 0
        if 'M' in o:
            w_at = base + base_pad + len(body)
            body += pack_weights(o)
            rq_at = base + base_pad + len(body)
            body += pack_rq(o)
        ih, iw, ic = shapes[o['ins'][0]]
        oh, ow, oc = shapes[o['name']]
        table += struct.pack(OP, o['type'], o['stride'], o['dil'], 0, ic, oc, ih, iw, oh, ow, at[o['ins'][0]],
                             at[o['ins'][-1]], at[o['name']], w_at, rq_at)
    body += bytes(-len(body) % 8)
    outs = (net['outputs'] * 2)[:2]
    lens = [int(np.prod(shapes[k])) for k in net['outputs']] + [0]
    magic = MAGIC
    rsv = 0
    if len(net['outputs']) == 3:
        assert net['ops'][-1]['name'] == net['outputs'][2], '3rd output must be last op for QNN2'
        magic = MAGIC_V2
        rsv = at[net['outputs'][2]]
    elif len(net['outputs']) > 3:
        raise ValueError(f'Unsupported output count: {len(net["outputs"])}')
    head = struct.pack(HEAD, magic, base + base_pad + len(body), n, (top + room + 31) & ~31, at['input'], top,
                       *ends, n, at[outs[0]], at[outs[1]], *lens[:2], sum(macs), output_hash(tensors, net), rsv)
    return head + table + bytes(base_pad) + body, dict(at=at, macs=macs, shapes=shapes)


def bench_models():
    """(net, tensors, blob, info) of both networks, calibrated on the test frame."""
    frame = test_frame()
    out = []
    for net, x, seed in ((det_net(), prep_frame(frame), 1), (roi_net(), prep_roi(frame, *ROI), 2)):
        t = fill(net, x, seed)
        out.append((net, t) + pack(net, t))
    return out


def build(out, *mode):
    subprocess.run(['sh', (MODULE / 'build.sh').as_posix(), Path(out).as_posix(), *mode], check=True)
    text = subprocess.run(['arm-none-eabi-nm', str(Path(out) / 'qnn.elf')], check=True, capture_output=True, text=True).stdout
    syms = {p[2]: int(p[0], 16) & ~1 for p in (line.split() for line in text.splitlines()) if len(p) == 3}
    return (Path(out) / 'qnn.bin').read_bytes(), syms


class Emu:
    CODE, MODEL, ARENA, FRAME, STACK, RET = 0x30000000, 0x31000000, 0x32000000, 0x33000000, 0x34010000, 0x34020000

    def __init__(self, code, syms):
        from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
        self.u, self.syms, self.count = Uc(UC_ARCH_ARM, UC_MODE_THUMB), syms, 0
        for a in (self.CODE, self.MODEL, self.ARENA, self.FRAME, 0x34000000):
            self.u.mem_map(a, 0x40000)
        self.u.mem_write(self.CODE, code)

        def step(*_):
            self.count += 1
        self.u.hook_add(UC_HOOK_CODE, step)

    def call(self, name, *args):
        from unicorn import arm_const as k
        saved = [getattr(k, f'UC_ARM_REG_R{i}') for i in range(4, 12)]
        for i, r in enumerate(saved):
            self.u.reg_write(r, 0xA5A50000 + i)
        sp = self.STACK - 8 * 4
        for i, v in enumerate(args):
            if i < 4:
                self.u.reg_write(getattr(k, f'UC_ARM_REG_R{i}'), v & 0xFFFFFFFF)
            else:
                self.u.mem_write(sp + 4 * (i - 4), struct.pack('<I', v & 0xFFFFFFFF))
        self.u.reg_write(k.UC_ARM_REG_SP, sp)
        self.u.reg_write(k.UC_ARM_REG_LR, self.RET | 1)
        before = self.count
        self.u.emu_start((self.CODE + self.syms[name]) | 1, self.RET)
        assert [self.u.reg_read(r) for r in saved] == [0xA5A50000 + i for i in range(8)], 'saved registers'
        assert self.u.reg_read(k.UC_ARM_REG_SP) == sp
        return self.u.reg_read(k.UC_ARM_REG_R0), self.count - before


def main():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = build(tmp)
    print(f'code {len(code)} bytes')
    for net, t, blob, info in bench_models():
        emu = Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA + info['at']['input'], t['input'].astype(np.uint8).tobytes())
        total = 0
        for i, (o, macs) in enumerate(zip(net['ops'], info['macs'])):
            _, n = emu.call('qnn_run', emu.MODEL, emu.ARENA, i, i + 1)
            total += n
            print(f"  {o['name']:8} {NAMES[o['type']]:8} {macs / 1e3:7.0f} k MAC {n / 1e3:7.0f} k instructions"
                  + (f'  {n / macs:.2f} per MAC' if macs else ''))
        head = struct.unpack_from(HEAD, blob)
        print(f"{net['name']}: {head[13] / 1e6:.2f} M MAC, {total / 1e6:.2f} M instructions, model {len(blob)} bytes, "
              f'arena {head[3]} bytes, slices end at {head[6:9]}')


if __name__ == '__main__':
    main()
