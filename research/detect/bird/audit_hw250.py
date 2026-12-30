# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read-only audit of the archived bird-v1 injection run. No camera required."""

import json
import struct
from pathlib import Path

import numpy as np


def main():
    data = Path(__file__).resolve().parent / 'data'
    truth = json.loads((data / 'inject_bird/truth.json').read_text(encoding='utf-8'))
    with np.load(data / 'results/bird_b7m_be24_hw250.npz') as f:
        raw = f['raw']
    assert raw.shape == (len(truth), 4, 512) and raw.dtype == np.uint8
    bird = {i for i, t in enumerate(truth) if t['is_bird']}
    eligible = {i for i in bird if truth[i]['boxes']}
    print('positive / eligible / negative:', len(bird), len(eligible), len(truth) - len(bird))
    print(
        'boxes / at most two per image:',
        sum(len(t['boxes']) for t in truth),
        sum(min(2, len(t['boxes'])) for t in truth),
    )
    timings = []
    rows = []
    bins = np.zeros((3, 2), dtype=int)
    # Same last-record convention and greedy center matching as inject_bird.py.
    for i, (t, buf) in enumerate(zip(truth, raw[:, -1])):
        w = struct.unpack('<128I', buf.tobytes())
        assert w[1] == 0x92C0 and w[2] == 0 and w[30] <= 2
        timings.append((min(2, w[29]), w[26], w[27], w[26] + w[27]))
        hits = set()
        for k in range(w[30]):
            x, y, _, _, _, score, gate, _ = w[40 + 8 * k : 48 + 8 * k]
            matches = [j for j, (a, b, c, d) in enumerate(t['boxes']) if a <= x / 16 <= c and b <= y / 16 <= d]
            if matches or i not in bird:
                rows.append((i, score, gate))
            if score >= 128 and gate >= 160:
                hits.update([j for j in matches if j not in hits][:1])
        for j, (a, b, c, d) in enumerate(t['boxes']):
            size = ((c - a) * (d - b)) ** 0.5
            bins[int(size >= 40) + int(size >= 80)] += (int(j in hits), 1)
    print('128/160 small, mid, large [hit, total]:', bins.tolist())

    def counts(s, g):
        ids = {i for i, a, b in rows if a >= s and b >= g}
        return len(ids & bird), len(ids - bird)

    print('128/160 and 124/140 (hit images, FP images):', counts(128, 160), counts(124, 140))
    # Descriptive upper envelope only. The device already discarded weaker candidates.
    pairs = [counts(s, g) for s in {0, *(a for _, a, _ in rows)} for g in {0, *(b for _, _, b in rows)}]
    for cap in (0, 2, 3, 8):
        print('FP cap / best archived hits:', cap, max(n for n, fp in pairs if fp <= cap))
    a = np.asarray(timings)
    print('ROI count, n, p50/p95 ms [S1, post-S1, combined]')
    for k in (0, 1, 2):
        group = a[a[:, 0] == k, 1:]
        print(k, len(group), (np.percentile(group, [50, 95], axis=0) / 1000).round(2).tolist())


if __name__ == '__main__':
    main()
