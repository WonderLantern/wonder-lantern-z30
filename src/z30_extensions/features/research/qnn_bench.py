# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Speed test of the int8 engine (research/detect/modules/qnn) on the camera.

Research, card builds only (tools/build_qnn_bench.py). No stock code is hooked: a load-time
function starts qnn_bench.c's task, which runs two networks on a made-up frame for about 2.5
minutes and stops. tools/qnn_bench.py reads the result through PTP 0x9FF1.
"""
import sys
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c

ROOT = Path(__file__).resolve().parents[4]
LOAD_SIZE = 48


def payload():
    """(code with bench_load at offset 0, detector blob, ROI blob); needs arm-none-eabi-gcc and numpy."""
    sys.path.insert(0, str(ROOT / 'research' / 'detect'))
    import qnn
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = qnn.build(tmp, 'bench')
    if syms['bench_load'] != 0:
        raise ValueError('bench_load is not the entry')
    return (code,) + tuple(blob for _, _, blob, _ in qnn.bench_models())


def add(plan, parts):
    if not plan.card:
        raise ValueError('The int8 speed test exists only as an SD card build')
    at = []
    for part in parts:
        plan.alloc(bytes(-plan.address % 32))
        at.append(plan.alloc(part))
    plan.alloc(bytes(-plan.address % 8))
    window = plan.alloc(bytes(8))
    load = plan.alloc(bytes(LOAD_SIZE))
    plan.put(load, assemble(f'''push {{r4, lr}}; {c('r0', window)} {c('r1', at[1])} {c('r2', at[2])}
        {c('r12', at[0] | 1)} blx r12; movs r0, #1; pop {{r4, pc}};''', load, LOAD_SIZE))
    plan.on_load(load)
    plan.features['qnn_bench'] = dict(window=window, code=hex(at[0]), code_bytes=len(parts[0]),
                                      model_bytes=[len(p) for p in parts[1:]], on_load=hex(load), camera_verified=False)
