# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cross both detectors and refiners under the same firmware thresholds."""

import json
import argparse
from pathlib import Path
import torch
import numpy as np
import v2_data as d
import v2_candidates as c
import replay_targeted as rt
import usb_v2_check as usb
import gate_metrics as gm
from evaluate_small_eye import measure, choose
from train_small_eye import OUT


def compare(previous=None):
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    report = {}
    validation = {}
    if previous:
        assert (previous / 'b7m_320/bird.qnn').read_bytes() == (OUT / 'b7m_320/bird.qnn').read_bytes()
        early = usb.model('be24', previous).cuda()
    for detector, refiner, cached in [('old', 'new', gm.ROOT), ('new', 'old', OUT / 'replay')]:
        s1 = usb.model('b7m_320', OUT if detector == 'new' else usb.OUT).cuda()
        s2 = usb.model('be24', OUT if refiner == 'new' else usb.OUT).cuda()
        base = usb.model('be24', OUT if detector == 'new' else usb.OUT).cuda()
        crossed = OUT / ('det_' + detector + '_eye_' + refiner)
        crossed.mkdir(exist_ok=True)
        cached.mkdir(exist_ok=True)
        variants = [(detector + '_' + detector, cached, base), (detector + '_' + refiner, crossed, s2)]
        if previous:
            folder = previous / ('replay' if detector == 'new' else 'det_old_eye_new')
            folder.mkdir(exist_ok=True)
            variants.append((detector + '_previous', folder, early))
        for split in ['dev', 'cal', 'hw', 'test']:
            stream = list(rt.hw(s1) if split == 'hw' else c.replay(s1, cache, split, None, True))
            name = split + '.npy'
            truth = split + '.json'
            for key, folder, eye in variants:
                rt.OUT = folder
                rt.collect(split, stream, eye)
                np.testing.assert_array_equal(np.load(cached / name)[:, :10], np.load(folder / name)[:, :10])
                assert (cached / truth).read_bytes() == (folder / truth).read_bytes()
                gm.ROOT = folder
                replay = gm.Replay(split)
                value = measure(replay, (126, 132, 128))
                if key == 'new_new':
                    if split == 'dev':
                        validation['cut'] = choose(replay)
                    validation[split] = dict(fixed=value, adjusted=measure(replay, validation['cut']))
                report.setdefault(split, {})[key] = value
                print(split, key, value, flush=True)
            del stream
    (OUT / 'comparison.json').write_text(json.dumps(report, indent=2))
    (OUT / 'validation.json').write_text(json.dumps(validation, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--previous', type=Path)
    compare(parser.parse_args().previous)
