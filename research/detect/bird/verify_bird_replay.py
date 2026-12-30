# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check saved hardware samples against all integer S1 hashes and selected S2 outputs."""

import json
import numpy as np
import torch
import inject_bird as inj
import export_bird as exporter
import gate_metrics as gm
import net_bird as nb
import usb_v2_check as usb


def verify(folder, replay, result):
    pics = np.load(inj.SET_DIR / 'pictures.npy')[:, 16:240, 32:352].copy()
    raw = np.load(inj.OUT_NPZ.with_name(result + '.npz'))['raw'][:, -1].copy().view('<u4')
    assert len(raw) == len(pics) == 250 and not raw[:, 2].any()
    assert (raw[:, 1] == 0x92C0).all()
    s1 = usb.model('b7m_320', folder)
    net = exporter.model_to_qnn_net(s1)
    tensors = nb.int_forward_bird(s1, pics)
    arrays = [x.permute(0, 2, 3, 1).numpy() for x in tensors]
    gm.ROOT = replay
    r = gm.Replay('hw')
    passed = r.targeted()
    for i, w in enumerate(raw):
        heads = {k: a[i] for k, a in zip(net['outputs'], arrays, strict=True)}
        assert exporter.qnn.output_hash(heads, net) == w[25], (result, i)
        rows = np.flatnonzero((r.i == i) & passed)
        assert len(rows) == w[30], (result, i)
        for j, row in enumerate(rows):
            det = w[40 + 8 * j : 48 + 8 * j].view('<i4')
            xy = (r.xy[row] + [32, 16]) * 16
            eye = (r.ex[row] + [32, 16]) * 16
            expected = np.r_[xy, eye, r.s[row], r.g[row], int(r.v[row] >= 128)]
            np.testing.assert_array_equal(det[[0, 1, 3, 4, 5, 6, 7]], expected, err_msg=f'{result} frame {i}')
    timing = np.percentile(raw[:, 26:28].sum(1) / 1000, [50, 95])
    return dict(hashes=len(raw), detections=int(passed.sum()), median_ms=timing[0], p95_ms=timing[1])


if __name__ == '__main__':
    torch.set_num_threads(3)
    old = inj.HERE / 'runs_v2/targeted'
    new = inj.HERE / 'runs_v2/small_eye_01'
    results = {
        name: verify(folder, replay, name)
        for name, folder, replay in [
            ('bird_targeted_hw250', usb.OUT, old),
            ('bird_targeted_repeat', usb.OUT, old),
            ('bird_small_fixed_hw250', new, new / 'replay'),
        ]
    }
    print(json.dumps(results, indent=2))
