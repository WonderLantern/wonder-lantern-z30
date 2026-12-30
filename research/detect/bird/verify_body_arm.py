# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Validate the four models and optimized kernel against the CPU reference."""

import os
import struct
import tempfile
import numpy as np
import export_bird as ex
import usb_v2_check as usb
from body_eval import model, Body, Pupil, OUT

q = ex.qnn
if not os.getenv('QNN_UNROLL'):
    os.environ['QNN_EXPAND_PAIR'] = '1'
with tempfile.TemporaryDirectory() as tmp:
    code, syms = q.build(tmp)
for m, size, ds, path in [
    (usb.model('b7m_320'), (224, 320), 4, usb.OUT / 'b7m_320/bird.qnn'),
    (usb.model('be24'), (48, 48), 2, usb.OUT / 'be24/bird_eye.qnn'),
    (model(Body, 'qat.pt'), (32, 32), 2, OUT / 'body.qnn'),
    (model(Pupil, 'pupil_qat.pt'), (16, 16), 2, OUT / 'pupil.qnn'),
]:
    net = ex.model_to_qnn_net(m, ds == 4)
    net['shape'] = (size[0] // ds, size[1] // ds, ds * ds)
    frame = np.random.default_rng(271).integers(0, 256, size, dtype=np.uint8)
    t = q.run(net, ex._unshuffle_np(frame, ds))
    blob = path.read_bytes()
    test, info = q.pack(net, t)
    assert test[:56] == blob[:56] and test[60:] == blob[60:]
    head = struct.unpack_from(q.HEAD, blob)
    emu = q.Emu(code, syms)
    emu.u.mem_write(emu.MODEL, blob)
    emu.u.mem_write(emu.ARENA + head[4], t['input'].astype('u1').tobytes())
    _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, head[2])
    for k in net['outputs']:
        data = t[k].astype('u1').tobytes()
        assert emu.u.mem_read(emu.ARENA + info['at'][k], len(data)) == data
    print(path.name, steps, 'instructions: exact', flush=True)
