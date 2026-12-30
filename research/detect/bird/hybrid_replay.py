# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare real Flow and hybrid worker decisions on translated stills. MSVC x64, no USB."""

import argparse
import ctypes
import json
from pathlib import Path
import subprocess

import numpy as np

import flow_headers
import kd_replay
from verify_kd import read

HERE = Path(__file__).resolve().parent
DEFAULT = HERE.parents[2] / 'build/af-hybrid/current'


def compile_host(out, *, prepare_residual=False, hybrid_dir=None):
    """Build the real worker, or the frozen proposal generator for residual training."""
    out.mkdir(parents=True, exist_ok=True)
    flow_headers.write(out, hybrid=True, prepare_residual=prepare_residual, hybrid_dir=hybrid_dir)
    for name in ('sparse', 'p2', 'rank', 'flow'):
        path = out / f'{name}_weights.h'
        path.write_text(path.read_text().replace('__attribute__((aligned(8)))', ''))
    code = kd_replay.host_source().split('__declspec(dllexport) void replay(')[0]
    # Replay the actual publication rules against a host-sized AF list.
    # Each input gets one chance to publish after its worker has completed.
    fuse = (HERE.parent / 'modules/face_v2_builtin/bird_fuse.c').read_text()
    code += '\n#define barrier() ((void)0)\n#define BIRD_SURE_DEFAULT 2u\n'
    code += 'enum { BIRD_OFF, BIRD_ANIMAL_ADD, BIRD_ONLY };\n'
    code += fuse[fuse.index('static int b_known_idx') : fuse.index('uint32_t bird_init(')]
    publish = fuse[fuse.index('void bird_publish(') : fuse.index('#ifdef BIRD_INJECT\nint bird_inject_waits')]
    code += publish.replace('uint32_t ctx,', 'uintptr_t ctx,').replace('uint32_t entry =', 'uintptr_t entry =')
    code = '#define FLOW_HOST 1\n' + code + (HERE / 'hybrid_host.c').read_text()
    (out / 'hybrid.c').write_text(code, encoding='utf8')
    flags = '320 TARGETED BODY PROTECT_LARGE ONE P2 RANK FLOW WIDE FIELD KD KD_GUARD HYBRID'.split()
    if prepare_residual:
        flags.append('PREPARE_RESIDUAL')
    subprocess.run(
        [
            'cl.exe',
            '/nologo',
            '/O2',
            '/std:c11',
            '/LD',
            '/utf-8',
            '/I' + str(out.resolve()),
            '/I' + str(HERE.parent / 'modules/face_v2_builtin'),
            *['/DBIRD_' + flag for flag in flags],
            'hybrid.c',
            '/Fe:hybrid.dll',
        ],
        cwd=out,
        check=True,
    )


def controls(length, period):
    ix = np.arange(length, dtype='<u4')
    return np.column_stack([ix // period + 1, ix * 0, ix + 1, (ix + 1) * 33367, ix * 0 + 2]).astype('<u4')


class Replay:
    def __init__(self, out):
        self.net = (kd_replay.OUT / 'guard/bird.qnn').read_bytes()
        self.eye = (kd_replay.BASE / 'be24/bird_eye.qnn').read_bytes()
        for data, limit in ((self.net, 180000), (self.eye, 30000)):
            header = np.frombuffer(data, '<u4', 16)
            if header[1] != len(data) or header[3] > limit:
                raise ValueError('Unexpected Flow model dimensions')
        self.fn = ctypes.CDLL(str((out / 'hybrid.dll').resolve())).hybrid_replay
        self.fn.argtypes = [ctypes.c_int] + [ctypes.c_void_p] * 5 + [ctypes.c_int]
        self.fn.restype = None

    def run(self, images, meta, enable=True):
        """Select original Flow (0), the hybrid worker (1) or hybrid without empty screening (2)."""
        if enable not in (0, 1, 2):
            raise ValueError('Invalid hybrid replay mode')
        n = len(images)
        if not n or images.shape != (n, 224, 320) or images.dtype != np.uint8 or meta.shape != (n, 5):
            raise ValueError('Expected N nonempty 224x320 uint8 images and N controls of length 5')
        packed = np.ascontiguousarray(images.reshape(n, 56, 4, 80, 4).transpose(0, 1, 3, 2, 4))
        meta = np.ascontiguousarray(meta, dtype='<u4')
        result = np.zeros((n, 128), '<u4')
        self.fn(n, self.net, self.eye, packed.ctypes.data, meta.ctypes.data, result.ctypes.data, enable)
        np.testing.assert_array_equal(result[:, 1], meta[:, 2])
        np.testing.assert_array_equal(result[:, 2], meta[:, 0])
        return result


def measure(labels, rows):
    scores = []
    for t, w in zip(labels, rows, strict=True):
        if not t['is_bird']:
            scores.append((0, 0, int(w[30] > 0), 0))
            continue
        l, u, r, b = t['boxes'][0]
        det = w[40 : 40 + 8 * w[30]].view('<i4').reshape(-1, 8)
        ds = [d for d in det if l <= d[0] / 16 <= r and u <= d[1] / 16 <= b]
        dist = [
            np.hypot(d[3] / 16 - x, d[4] / 16 - y) / t['scale'] for d in ds if d[7] for x, y, v in t['eyes'] if v > 0
        ]
        scores.append((int(bool(ds)), int(min(dist, default=100) <= 0.1), 0, int(len(det) > 0 and not ds)))
    return np.array(scores)


def compare(labels, full, hybrid):
    # All five backbone slices must reconstruct exactly the image that started the scan.
    idx = np.flatnonzero(hybrid[:, 3])
    assert (idx >= 5).all()
    np.testing.assert_array_equal(hybrid[idx, 25], full[idx - 5, 25])
    audits = np.flatnonzero(hybrid[:, 7])
    assert (audits >= 9).all()
    np.testing.assert_array_equal(hybrid[audits, 25], full[audits - 9, 25])
    direct = (hybrid[:, 0] == 0) & (hybrid[:, 6] == 0)
    np.testing.assert_array_equal(hybrid[direct, 25], full[direct, 25])
    a = measure(labels, full)
    b = measure(labels, hybrid)
    return dict(
        frames=len(labels),
        positive=sum(bool(t['is_bird']) for t in labels),
        local=int(hybrid[:, 0].sum()),
        refresh=len(idx),
        screened=int(hybrid[:, 6].sum()),
        full_checks=len(audits),
        metrics=['bird', 'eye10', 'false_image', 'wrong_subject'],
        full=a.sum(0).tolist(),
        hybrid=b.sum(0).tolist(),
        gained=(b > a).sum(0).tolist(),
        lost=(a > b).sum(0).tolist(),
    )


def translated(group, period):
    root = HERE / 'data' / ('inject_' + group)
    labels = json.loads((root / 'truth.json').read_text())
    raw = np.load(root / 'pictures.npy')[:, 16:240, 32:352]
    old = read({'p2_field': 'field_flow', 'rank_holdout': 'holdout_flow', 'bird': 'bird_flow_hw250'}[group])
    rng = np.random.default_rng(8417)
    for t, im, baseline in zip(labels, raw, old, strict=True):
        if group == 'bird' and t['is_bird']:
            continue
        pad = np.pad(im, 12, mode='edge').astype('i2')
        images = []
        truth = []
        for step in range(period):
            dx = round(6 * np.sin(step * 0.37))
            dy = round(3 * np.sin(step * 0.43))
            a = pad[12 - dy : 236 - dy, 12 - dx : 332 - dx]
            if step:
                a = (a + rng.integers(-3, 4, dtype='i2') + rng.integers(-2, 3, a.shape, dtype='i2')).clip(0, 255)
            images.append(a.astype('u1'))
            ref = dict(t)
            if t['is_bird']:
                ref.update(
                    boxes=(np.array(t['boxes']) + [dx, dy, dx, dy]).tolist(),
                    eyes=(np.array(t['eyes']) + [dx, dy, 0]).tolist(),
                )
            truth.append(ref)
        yield np.stack(images), truth, baseline


def run_group(model, group, period, out):
    first = []
    labels = []
    full = []
    hybrid = []
    for images, truth, baseline in translated(group, period):
        meta = controls(period, period)
        f = model.run(images, meta, False)
        h = model.run(images, meta)
        # Compare the original worker to its camera capture. Hybrid may
        # add a verified eye or reject background after the same backbone.
        w = f[0]
        np.testing.assert_array_equal(w[[25, 30]], baseline[[25, 30]])
        np.testing.assert_array_equal(w[40 : 40 + 8 * w[30]], baseline[40 : 40 + 8 * w[30]])
        np.testing.assert_array_equal(h[0, 25], baseline[25])
        direct = model.run(images[:1], meta[:1], 2)
        np.testing.assert_array_equal(direct[0], h[0])
        first.append(int(h[:, 0].sum()))
        labels.extend(truth)
        full.append(f)
        hybrid.append(h)
    f, h = np.concatenate(full), np.concatenate(hybrid)
    report = compare(labels, f, h)
    report.update(sources=len(first), sources_with_local=sum(i > 0 for i in first))
    np.savez(out / (group + '.npz'), full=f, hybrid=h, period=period)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--period', type=int, default=24)
    args = parser.parse_args()
    if args.build:
        compile_host(args.out)
    runtime = Replay(args.out)
    results = {}
    for name in ('p2_field', 'bird', 'rank_holdout'):
        results[name] = run_group(runtime, name, args.period, args.out)
        print(name, results[name], flush=True)
    (args.out / 'summary.json').write_text(json.dumps(results, indent=2))
