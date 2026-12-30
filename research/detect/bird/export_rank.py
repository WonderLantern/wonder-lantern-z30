# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Export the shortlist projector, four-way ranker and selected local verifier."""

import os
import tempfile
import struct
import numpy as np
import torch
from rank_data import OUT, K, LIMIT
from dense_data import OUT as BASE
from train_rank import inputs
from train_dense import Dense, exact
import export_bird as ex

VERIFIER = 'context'


def networks(peak=None, tail=None, field=None, wide=None):
    yield 'project', OUT / 'project.qnn', LIMIT * 24, LIMIT * 4
    if peak:
        yield 'peak', peak, K * 240, K * 4
    if tail:
        yield 'tail', tail, K * 20, K * 12
    if wide:
        yield 'wide', wide, 2032, 16
        yield 'pair', wide.with_name('pair.qnn'), 2048, 64
    if field:
        yield 'field', field, 1024, 64
        yield 'smallpupil', field.with_name('pupil.qnn'), 256, 64
    yield 'rank', OUT / 'rank.qnn', K * 244, K * 4
    yield 'verify', OUT / f'{VERIFIER}.qnn', 1024, 64


def header(path, peak=None, tail=None, field=None, wide=None):
    lines = []
    if wide:
        import train_scene

        train_scene.header(path.with_name('scene_weights.h'))
    for name, src, features, output in networks(peak, tail, field, wide):
        blob = src.read_bytes()
        h = struct.unpack_from('<16I', blob)
        assert h[0] == 0x314E4E51 and h[1] == len(blob) and h[3] <= 25280
        assert h[4] + features <= h[3] and h[11] == output and h[9] + output <= h[3]
        lines.append(f'static const uint8_t {name}_data[] __attribute__((aligned(8))) = {{')
        for i in range(0, len(blob), 32):
            lines.append(','.join(map(str, blob[i : i + 32])) + ',')
        lines.append('};')
    if field:
        import field_joint

        field_joint.header(path.with_name('field_weights.h'))
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')


def verify():
    os.environ['QNN_UNROLL'] = '1'
    os.environ['QNN_FIRST_PAIR'] = '1'
    os.environ.pop('QNN_EXPAND_PAIR', None)
    torch.set_num_threads(3)
    torch.backends.cuda.matmul.allow_tf32 = False
    f = np.load(OUT / 'dev.npz')
    x = f['example']
    m = Dense(8).eval().fuse()
    m.load_state_dict(torch.load(BASE / 'qat8.pt', map_location='cpu', weights_only=True))
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = x.shape
    q = ex.qnn
    t = q.run(net, x.astype('i8'))
    np.testing.assert_array_equal(t['head'], exact(m, x))
    (OUT / 'project.qnn').write_bytes(q.pack(net, t)[0])
    examples = [
        (x, t['head']),
        (inputs(f)[:1], np.load(OUT / 'dev_rank.npy')[0]),
        (ex._unshuffle_np(f['x'][0, 0], 2), np.load(OUT / f'dev_{VERIFIER}.npy')[0, 0]),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = q.build(tmp)
    for (name, src, _, _), (x, ref) in zip(networks(), examples, strict=True):
        blob = src.read_bytes()
        h = struct.unpack_from(q.HEAD, blob)
        emu = q.Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA + h[4], x.astype('u1').tobytes())
        _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, h[2])
        assert emu.u.mem_read(emu.ARENA + h[9], ref.size) == ref.astype('u1').tobytes()
        print(name, len(blob), h[13], 'MACs', steps, 'ARM instructions', flush=True)


if __name__ == '__main__':
    verify()
