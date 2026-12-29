# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Summarize saved v16-v20 USB controls and gamma uploads, one boot per file."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path


def summarize(path):
    with path.open(encoding='utf-8') as stream:
        meta = json.loads(next(stream))
        rows = [json.loads(line) for line in stream]
    controls = {}
    transfers = {}
    for row in rows:
        for values, target in ((row['controls'], controls), (row['transfers'], transfers)):
            for event in values:
                if target.setdefault(event[0], event) != event:
                    raise ValueError(f'Inconsistent overlapping snapshots at sequence {event[0]}')
    frames = defaultdict(list)
    for _, addr, value, frame, count, lr in sorted(controls.values()):
        frames[frame].append((addr, value, count, lr))
    patterns = Counter()
    paired = 0
    for frame, events in frames.items():
        start = events[0][2]
        end = events[-1][2]
        if end - start == 6 and all(i in transfers and transfers[i][7] == frame for i in range(start + 1, end + 1)):
            if [transfers[i][1] for i in range(start + 1, end + 1)] == [0x20383900 + 416 * j for j in range(6)]:
                paired += 1
        patterns[tuple((hex(addr), hex(value), count - start) for addr, value, count, lr in events)] += 1
    return dict(
        mode=meta['mode'],
        controls=len(controls),
        transfers=len(transfers),
        matched_six=paired,
        frame_sizes=dict(Counter(map(len, frames.values()))),
        last_trace=rows[-1]['trace_header'],
        banks=sorted({r['bank'] for r in rows}),
        patterns=patterns.most_common(),
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', type=Path, nargs='+')
    for path in parser.parse_args().files:
        print(path, json.dumps(summarize(path)))
