# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Host integer replay of B7M + real firmware C decoding and verification (MSVC x64)."""

import ctypes
from pathlib import Path
import subprocess
import json
from types import SimpleNamespace
import numpy as np
import torch
import dense_data as dd
import dense_extra
import rank_holdout
import p2_data
import usb_v2_check as usb
import export_body
import export_p2
import export_rank
import eval_p2
from kd_teacher import OUT

HERE = Path(__file__).resolve().parent
BASE = HERE / 'runs_v2/local01/full'
TMP = OUT / 'host'
dd.EXTRA.update(fresh=dense_extra.FRESH, holdout=rank_holdout.ROOT)


def host_source():
    """Share the same integer kernels, packing and decoder with compact student replay."""
    q = HERE.parent / 'modules/qnn'
    f = HERE.parent / 'modules/face_v2_builtin'
    s = (q / 'qnn.c').read_text()
    impl = s[s.index('#define AT') : s.index('static inline uint8_t mean4')].replace('__attribute__((may_alias))', '')
    s = (f / 'bird_fuse.c').read_text()
    impl += s[s.index('#define STRIDE') : s.index('static void b_prepare')]
    impl += s[s.index('static inline uint8_t b_then_px') : s.index('static int b_known_idx')]
    impl = impl.replace('static struct bird_state *B;', 'static __declspec(thread) struct bird_state *B;')
    return (q / 'qnn.h').read_text() + '\n' + (HERE / 'kd_host.c').read_text().replace('// INSERT_IMPLEMENTATION', impl)


def build(kd=False, guard=False, field=False, collect=False, wide=False, flow=False):
    TMP.mkdir(parents=True, exist_ok=True)
    f = HERE.parent / 'modules/face_v2_builtin'
    export_body.header(HERE / 'runs_v2/body01', TMP / 'sparse_weights.h')
    export_p2.header(TMP / 'p2_weights.h')
    export_rank.header(
        TMP / 'rank_weights.h',
        OUT / 'peak4.qnn' if kd else None,
        OUT / 'guard/tail.qnn' if guard else None,
        OUT.parent / 'field01/qat.qnn' if field else None,
        OUT.parent / 'wide01/wide.qnn' if wide else None,
    )
    for path in TMP.glob('*_weights.h'):
        path.write_text(path.read_text().replace('__attribute__((aligned(8)))', ''))
    flags = 'INJECT 320 TARGETED BODY PROTECT_LARGE ONE P2 RANK'.split()
    if collect:
        flags.append('COLLECT')
    if flow:
        from flow_train import header

        header(TMP / 'flow_weights.h')
        flags.extend(['FLOW'])
        source_flow = '#define FLOW_HOST 1\n'
    else:
        source_flow = ''
    if wide:
        flags.append('WIDE')
    if field:
        flags.append('FIELD')
    if kd:
        flags.append('KD')
    if guard:
        flags.append('KD_GUARD')
    (TMP / 'host.c').write_text(source_flow + host_source(), encoding='utf-8')
    subprocess.run(
        [
            'cl.exe',
            '/nologo',
            '/O2',
            '/openmp',
            '/std:c11',
            '/LD',
            '/utf-8',
            '/I' + str(f),
            *['/DBIRD_' + v for v in flags],
            'host.c',
            '/Fe:'
            + (
                'flow.dll'
                if flow
                else 'wide.dll'
                if (wide or flow)
                else 'collect.dll'
                if collect
                else 'field.dll'
                if field
                else 'guard.dll'
                if guard
                else 'context.dll'
                if kd
                else 'host.dll'
            ),
        ],
        cwd=TMP,
        check=True,
    )


def runtime(guard=False, kd=False, field=False, collect=False, wide=False, flow=False):
    name = (
        'flow.dll'
        if flow
        else 'wide.dll'
        if (wide or flow)
        else 'collect.dll'
        if collect
        else 'field.dll'
        if field
        else 'guard.dll'
        if guard
        else 'context.dll'
        if kd
        else 'host.dll'
    )
    fn = ctypes.CDLL(str(TMP / name)).replay
    fn.restype = None
    fn.argtypes = [ctypes.c_int] + [ctypes.c_void_p] * 5
    return fn


class Replay:
    def __init__(self, folder=BASE, field=False, collect=False, wide=False, flow=False):
        self.flow = flow
        self.collect = collect
        self.guard = folder == OUT / 'guard'
        self.run = runtime(self.guard, folder == OUT / 'selected', field, collect, wide, flow)
        self.eye = (BASE / 'be24/bird_eye.qnn').read_bytes()
        self.net = (BASE / 'b7m_320/bird.qnn').read_bytes()
        self.has_blob = folder in (BASE, OUT / 'selected', OUT / 'guard')
        if self.guard:
            self.net = (folder / 'bird.qnn').read_bytes()
        elif self.has_blob:
            self.net = (folder / 'b7m_320/bird.qnn').read_bytes()
        self.frozen = p2_data.Frozen(usb.model('b7m_320', BASE if self.guard else folder))
        # The student and baseline have identical QNN layout. Only the outputs
        # of the student's integer feature extractor are copied to the arena.
        assert np.frombuffer(self.net, '<u4', 16)[3] <= 180000
        assert np.frombuffer(self.eye, '<u4', 16)[3] <= 30000

    def raw(self, frames, cpu=False, hints=None):
        if cpu and not self.has_blob:
            raise ValueError('CPU replay requires an exported model')
        assert frames.dtype == np.uint8 and frames.shape[1:] == (224, 320)
        res = np.zeros((len(frames), 424 if self.collect else 128), '<u4')
        if hints is not None:
            assert self.flow and hints.shape == (len(frames), 2)
            res[:, 120:122] = hints
            res[:, 122] = 1
        for i in range(0, len(frames), 128):
            x = frames[i : i + 128]
            im = np.ascontiguousarray(x.reshape(-1, 56, 4, 80, 4).transpose(0, 1, 3, 2, 4))
            a = None if cpu else np.ascontiguousarray(self.frozen(x, packed=True, keep_dw=self.guard))
            if a is not None:
                assert a.dtype == np.uint8 and a.shape == (len(x), 46760 + 22400 * self.guard)
            self.run(len(x), self.net, self.eye, im.ctypes.data, None if cpu else a.ctypes.data, res[i:].ctypes.data)
        return res


def measure(split, w):
    truth = dd.truth(split)
    preds = [list(v[40 : 40 + 8 * v[30]].view('i4').reshape(-1, 8).astype(int)) for v in w]

    def replay(_):
        return SimpleNamespace(n=len(w), truth=truth), preds, w[:, 72:80]

    r = eval_p2.measure('fresh' if split == 'holdout' else split, replay)
    if split in ('dev', 'cal', 'test'):
        fine = [i for i, (s, gt) in enumerate(truth) if s == 'fine']
        for i in fine:
            truth[i][0] = 'wild'
        r['all_boxes'] = eval_p2.measure('all', replay)['boxes']
    return r


def verify(w, actual):
    for j in [25, 29, 30, *range(36, 40), *range(72, 80)]:
        np.testing.assert_array_equal(w[:, j], actual[:, j], err_msg=f'word {j}')
    for a, b in zip(w, actual, strict=True):
        np.testing.assert_array_equal(a[40 : 40 + 8 * a[30]], b[40 : 40 + 8 * a[30]])


def check():
    x = dd.frames('hw')
    m = Replay()
    w = m.raw(x)
    actual = np.load(HERE / 'data/results/bird_rank_hw250.npz')['raw'][:, -1].copy().view('<u4')
    print('host', measure('hw', w), flush=True)
    verify(w, m.raw(x, cpu=True))
    verify(w, actual)
    print('matched 250 camera frames and CPU model')


def evaluate(folders, splits):
    for folder in folders:
        dest = OUT / folder
        dest.mkdir(exist_ok=True)
        m = Replay(BASE if folder == 'base' else dest)
        for split in splits:
            w = m.raw(dd.frames(split))
            r = measure(split, w)
            print(folder, split, r, flush=True)
            np.save(dest / (split + '_raw.npy'), w)
            (dest / (split + '.json')).write_text(json.dumps(r, indent=2))


if __name__ == '__main__':
    import sys

    torch.set_num_threads(3)
    if len(sys.argv) == 1:
        build()
        check()
    else:
        folders = sys.argv[1].split(',')
        if 'guard' in folders:
            build(True, True)
        if 'selected' in folders:
            build(True)
        if set(folders) - {'guard', 'selected'}:
            build()
        evaluate(folders, sys.argv[2].split(','))
