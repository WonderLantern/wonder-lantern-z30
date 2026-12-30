# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the int8 engine's speed test over USB and report it.

  python tools/qnn_bench.py read --report build/kit-qnn-bench1/qnn-bench-report.json --out build/research/qnn1.qnb
  python tools/qnn_bench.py report build/research/qnn1.qnb

The test runs from about 30 s to 3 minutes after the patch loads; read only sends PTP 0x9FF1
(ReadMemory), and the camera must not have been switched off since.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools'), str(ROOT / 'research' / 'detect')]
OPCODE, LOADER_CELL, MAGIC = 0x9FF1, 0xC1832D30, 0x31424E51
HEAD, STAT, PHASE = '<18I', '<8I', '<10I6I3I'
MAX_OPS, STATS, PHASE_COUNT = 40, 45, 12
S_PREP, S_ROI_PREP, S_DET, S_ROI, S_TICK = range(MAX_OPS, STATS)
STATES = {0: 'task not running yet', 1: 'waiting 30 s', 2: 'running', 3: 'finished',
          0xE1: 'the task could not be created', 0xE2: 'the task could not be started'}
KINDS = ('idle', 'whole networks', 'every 33 ms')
MHZ = 400                                    # docs/lut-dual-core-research.md, measured


def read(report, out):
    from ptp_wpd import Camera
    camera = Camera()

    def memory(address, length):
        data = b''
        while len(data) < length:
            code, part = camera.run(OPCODE, [address + len(data), min(0x8000, length - len(data))])
            if code != 0x2001 or not part:
                raise SystemExit(f'ReadMemory({address + len(data):#x}) answered {code:#06x}')
            data += part
        return data[:length]

    cell, = struct.unpack('<I', memory(LOADER_CELL, 4))
    base = cell & 0xFFFF0000
    if not cell & 0x8000 or not 0x80000000 <= base < 0xE0000000:
        raise SystemExit(f'Loader cell {cell:#010x}: no loaded card patch')
    at, size = struct.unpack('<2I', memory(base + report['qnn_bench']['window'] - int(report['link_base'], 16), 8))
    if not 0x80000000 <= at < 0xE0000000 or not 0 < size < 0x10000:
        raise SystemExit('The speed test is not running (another patch loaded, or no memory)')
    data = memory(at, size)
    parse(data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f'Saved {out}: {len(data)} bytes')


def parse(data):
    h = struct.unpack_from(HEAD, data)
    if h[0] != MAGIC or h[14] != STATS or h[15] != PHASE_COUNT:
        raise SystemExit('Not a speed test of this version')
    at = struct.calcsize(HEAD)
    stats = [struct.unpack_from(STAT, data, at + 32 * i) for i in range(STATS)]
    at += 32 * STATS
    return h, stats, [struct.unpack_from(PHASE, data, at + 76 * i) for i in range(PHASE_COUNT)]


def cache(par):
    if par & 1:
        return 'fault'
    return {0: 'non-cacheable', 1: 'strongly-ordered', 3: 'device', 5: 'write-back, write-allocate', 6: 'write-through',
            7: 'write-back'}.get(par >> 4 & 7, 'reserved') + f' (PAR {par:#010x})'


def text(data):
    import qnn
    h, stats, phases = parse(data)
    out = [f'state: {STATES.get(h[2], h[2])}, {h[4]} of {PHASE_COUNT} phases; core {h[7] & 3}, CPSR {h[6]:#x}, PMCR {h[8]:#x}, rc {h[9]:#x}',
           f'memory: data {cache(h[16])}, code {cache(h[17])}',
           f'outputs: {h[12]} runs checked, {h[13]} wrong']
    div = 64 if h[8] & 8 else 1

    def line(name, s, macs=0):
        n, cyc, us_min, us_max, us_sum, ins, l1d, l1i = s
        if not n:
            return f'  {name:16} not run'
        cyc *= div
        row = (f'  {name:16} {cyc / MHZ / 1000:7.2f} ms best  {us_sum / n / 1000:7.2f} mean {us_max / 1000:7.2f} max  '
               f'CPI {cyc / max(ins, 1):4.2f}  L1D {l1d:6} L1I {l1i:5}')
        return row + (f'  {cyc / macs:5.2f} cycles/MAC' if macs else '')
    i = 0
    for net, t, _, info in qnn.bench_models():
        out.append(f"{net['name']} network, op by op ({sum(info['macs']) / 1e6:.2f} M MAC):")
        rows = stats[i:i + len(net['ops'])]
        i += len(net['ops'])
        out += [line(f"{o['name']} {qnn.NAMES[o['type']]}", s, m) for o, s, m in zip(net['ops'], rows, info['macs'])]
        out.append(line('  in one go', stats[S_DET if net['name'] == 'det' else S_ROI], sum(info['macs'])))
    out += ['input scaling and the paced tick (best times are cycles at 400 MHz):', line('frame scaling', stats[S_PREP]),
            line('ROI scaling', stats[S_ROI_PREP]), line('33 ms tick', stats[S_TICK])]
    out.append('phases (the frame words are guesses at live-view counters; compare them between phases):')
    for n, p in enumerate(phases[:h[4]]):
        sec = max(p[2] - p[1], 1) / 1e6
        delta = [(p[13 + k] - p[10 + k]) & 0xFFFFFFFF for k in range(3)]
        out.append(f'  {n:2} {KINDS[p[0]]:15} {sec:5.1f} s  {p[3] / sec:6.1f} /s  late {p[4]} skipped {p[5]}  busy {p[6] / sec / 1e4:4.1f} %  '
                   f'longest work {p[7] / 1000:.1f} ms, gap {p[8] / 1000:.1f} ms  wrong {p[9]}  frame words: changes/s '
                   + ' '.join(f'{v / sec:.1f}' for v in p[16:19]) + '  delta ' + ' '.join(str(d) for d in delta))
    return '\n'.join(out)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)
    r = sub.add_parser('read')
    r.add_argument('--report', type=Path, required=True)
    r.add_argument('--out', type=Path, required=True)
    s = sub.add_parser('report')
    s.add_argument('file', type=Path)
    a = p.parse_args()
    if a.command == 'read':
        read(json.loads(a.report.read_text(encoding='utf-8')), a.out)
        a.file = a.out
    print(text(a.file.read_bytes()))


if __name__ == '__main__':
    main()
