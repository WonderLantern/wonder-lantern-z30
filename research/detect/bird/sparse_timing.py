# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Verify paired S1 hashes, repeated detections and diagnostic wall times."""

import json
import numpy as np
import torch
import inject_bird as inj
import inject_eyes
import net_bird as nb
import usb_v2_check as usb
import export_bird as exporter
from sparse_data import OUT


def timing(w):
    a = w[:, 26:28].sum(1) / 1000
    return dict(
        frames=len(w),
        median_ms=float(np.median(a)),
        mean_ms=float(a.mean()),
        p95_ms=float(np.percentile(a, 95)),
        s1_p95_ms=float(np.percentile(w[:, 26], 95) / 1000),
    )


def check(root, groups):
    pics = np.load(root / 'pictures.npy')[:, 16:240, 32:352].copy()
    model = usb.model('b7m_320')
    net = exporter.model_to_qnn_net(model)
    arrays = [x.permute(0, 2, 3, 1).numpy() for x in nb.int_forward_bird(model, pics)]
    hashes = [
        exporter.qnn.output_hash({k: a[i] for k, a in zip(net['outputs'], arrays, strict=True)}, net)
        for i in range(len(pics))
    ]
    result = {}
    for name, runs in groups.items():
        series = []
        for f in runs:
            raw = np.load(inj.OUT_NPZ.with_name(f + '.npz'))['raw'][:, -1].copy().view('<u4')
            assert (raw[:, 1] == 0x92C0).all() and not raw[:, 2].any()
            np.testing.assert_array_equal(raw[:, 25], hashes)
            assert (raw[:, 30] <= 2).all()
            if series:
                np.testing.assert_array_equal(raw[:, 30], series[0][:, 30])
                for a, b in zip(series[0], raw, strict=True):
                    end = 40 + int(a[30]) * 8
                    np.testing.assert_array_equal(a[40:end], b[40:end])
            series.append(raw)
        result[name] = dict(runs=list(map(timing, series)), pooled=timing(np.concatenate(series)))
    return result


if __name__ == '__main__':
    torch.set_num_threads(3)
    report = {
        'bird': check(
            inj.SET_DIR,
            dict(
                base=['bird_sparse_control', 'bird_sparse_control_repeat'],
                fast=['bird_sparse_fast_hw250', 'bird_sparse_fast_repeat'],
                sparse=['bird_sparse_hw250'],
            ),
        ),
        'eye': check(inject_eyes.ROOT, dict(base=['eyes_targeted'], fast=['eyes_sparse_fast'], sparse=['eyes_sparse'])),
    }
    (OUT / 'timing.json').write_text(json.dumps(report, indent=2))
    for group, items in report.items():
        for name, value in items.items():
            print(group, name, value['pooled'])
