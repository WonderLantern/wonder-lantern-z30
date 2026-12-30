# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read-only replay of existing Z30 HS01 probes. Never fits to the new presets."""
import argparse
import json
from pathlib import Path

from preview96_capacity import Model, ev, hl, initial, np


def replay(root, batch, manifest, name):
    probe = next(p for p in json.loads((root / manifest).read_text(encoding='utf8')) if p['name'] == name)

    def patches(label):
        src = root / batch / label / 'patches.json'
        return {p['name']: p['rgb'] for p in json.loads(src.read_text(encoding='utf8'))['patches']}

    off, on = patches('OFF'), patches(name)
    if off.keys() != on.keys():
        raise ValueError('Unpaired patches')
    stock = np.asarray(list(off.values())) / 255
    target = np.asarray([on[k] for k in off]) / 255
    pre = hl._invert_stock_to_pre_lin(stock, y_scale=1., a6_table=hl.Z30_STD_A6_V5_33)
    curve = np.tile(ev.U65, (3, 1))
    frame = stock, pre, ev.srgb_to_lab(target), curve, np.zeros(6), np.ones(5), 1.
    model = Model(frame)
    params = initial(frame, np.asarray(probe['hs01']['sectors']), 'hs')
    # Report complete phase sweep, not just a best-fit point.
    return {'batch': batch, 'probe': name, 'n': len(stock),
            'phase': {str(k/4): ev.stats(model.error(params, phase=k/4)) for k in range(-6, 7)}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    results = [replay(args.root, 'captures', 'probes/probes.json', 'CAL_HSL_SEC')]
    for batch in ['captures_v2', 'captures_v3']:
        results.append(replay(args.root, batch, 'probes_v2/probes_v2.json', 'CAL_HS01_V2'))
    print(json.dumps(results, indent=2))
