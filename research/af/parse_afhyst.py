# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Summarise an AF-C hysteresis log (A:\\Z30\\HYnnnnnn.BIN from research/af/modules/af_hyst).

Usage: parse_afhyst.py HYnnnnnn.BIN [--list]
Per AF-C pick: candidate count, stock (median) pick, previous main point, its
rank and the returned point. Reports how often the stock pick would have moved
the main point, how often the module kept it, and the value spread.
"""
import struct, sys

NAMES = {0: 'near median', 1: 'wide', 2: 'always'}


def load(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'AFHYST1\0', d[:8]
    count, preset, rb = struct.unpack_from('<3I', d, 8)
    recs = []
    for i in range(count):
        ms, n, mid, picked, prev, result, rank, vk, vp, lo, hi = struct.unpack_from('<I5Hh4i', d, 32 + i * rb)
        recs.append(dict(ms=ms, n=n, mid=mid, picked=picked, prev=prev, result=result, rank=rank,
                         v_picked=vk, v_prev=vp, v_min=lo, v_max=hi))
    return dict(preset=preset, records=recs)


def main(path, *opts):
    s = load(path)
    r = s['records']
    moved = sum(1 for e in r if e['picked'] != e['prev'])
    kept = sum(1 for e in r if e['result'] == e['prev'] and e['picked'] != e['prev'])
    out = sum(1 for e in r if e['result'] != e['prev'])
    missing = sum(1 for e in r if e['rank'] < 0)
    print(f"{path}: preset {s['preset']} ({NAMES.get(s['preset'], '?')}), {len(r)} AF-C picks")
    print(f"  stock pick differs from previous main point: {moved}; kept by the module: {kept}; "
          f"main point still changed: {out}; previous point not a candidate: {missing}")
    if r:
        spans = sorted(e['v_max'] - e['v_min'] for e in r)
        print(f"  candidates per pick: median {sorted(e['n'] for e in r)[len(r) // 2]}; value span median {spans[len(spans) // 2]}")
    if '--list' in opts:
        for e in r:
            print(f"  {e['ms']:7d} n {e['n']:3d} stock {e['picked']:4d} prev {e['prev']:5d} rank {e['rank']:3d} -> {e['result']:4d}"
                  f"  v {e['v_picked']} / {e['v_prev']} [{e['v_min']}..{e['v_max']}]")


if __name__ == '__main__':
    main(*sys.argv[1:])
