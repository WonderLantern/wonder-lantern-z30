# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the JPEG pre-capture trace over USB (pre-jpeg2 and later).

Needs the pre-jpeg card patch on the camera, "Measure JPEG only" (pre-jpeg2) or either
Measure or a "Pre-capture" row selected in its menu page (selecting clears
the trace, Off stops it), and the camera connected over USB. Read-only: only
the 0x9FF1 ReadMemory operation is sent. The trace's runtime address is the loaded
tail base (loader cell bits 16-31) plus the trace's offset from the link base, both
from the build report.

  python tools/precapture_trace.py --report build/kit-pre-jpeg2/pre-jpeg-report.json --out build/research/pre-trace.json
  python tools/precapture_trace.py --file WL_PRE.TRC   # from the card
  python tools/precapture_trace.py --load build/research/pre-trace.json --photos DIR   # compare with EXIF times
"""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

OPCODE, LOADER_CELL = 0x9FF1, 0xC1832D30
MAGIC, HEADER, ENTRY = 0x31545150, 16, 32
TYPES = {1: 'keys', 2: 'event', 3: 'enter', 4: 'owner', 5: 'save', 6: 'leave',
         7: 'ctrl', 8: 'decide', 9: 'step', 10: 'gate', 11: 'fault', 12: 'mode', 13: 'spi', 14: 'sensor'}
# research/precapture/jpeg_queue.c eligible_mask / admitted_mask bits.
ELIGIBLE = ('flag 0xC18292AC', 'UI state not 1/2', 'word 0xC2016904', 'word 0xC20168F8',
            'release mode not H/H+ (0x1900)', 'silent off (0x57B)', 'not JPEG or RAW (0x181A)',
            'attr 0x188C', 'attr 0x182A', 'attr 0x182B', 'save target (0x1D04)',
            '0x101F5204(0x11B) == 1', 'card not ready (0x3100)')
ADMITTED = ('attr 0x1B2E', '0x1020BBC4()', '0x1020BC2E()', '0x1020BB8A()', '0x1006316E()',
            '0x10063166()', '0x10065964()', '0x1020BAEC()', '0x10062CEC() false',
            'callback slot 0x46 used', 'callback slot 0x47 used', 'CAP+0x40 count',
            'file slot busy', 'file slot +4 busy', 'waiting for AF to focus')
REFUSE = ('', 'key changed', 'no media', 'media changed')


def bits(mask, names):
    return ', '.join(names[i] if i < len(names) else f'bit {i}' for i in range(24) if mask >> i & 1) or '-'
RESULTS = ('OK', 'BUSY', 'INVALID', 'STOP', 'IO_ERROR', 'TIMEOUT', 'DONE', 'NO_MEMORY',
           'REFUSED', 'STARTED')
PHASES = ('IDLE', 'LIVE', 'SEALED', 'FINISHED', 'FAULT')
STATES = ('TRACKED', 'QUEUED', 'COPYING', 'CAPTURED', 'FORWARDED', 'RETIRED', 'NATIVE_DONE',
          'WRITING', 'SAVED', 'CANCELLED')


def name(table, value):
    return table[value] if value < len(table) else hex(value)


def parse(head, raw):
    """Rows from the 16-byte header and the entries."""
    magic, count, capacity, _ = struct.unpack('<4I', head)
    if magic != MAGIC:
        raise SystemExit(f'No trace (magic {magic:#x}): select "Measure" or "Pre" first')
    rows = []
    for i in range(min(count, capacity, len(raw) // ENTRY)):
        seq, kind, ms, *values = struct.unpack_from('<8I', raw, i * ENTRY)
        if seq != i + 1:
            continue   # entry still being written
        rows.append(dict(seq=seq, type=TYPES.get(kind, kind), ms=ms, values=[hex(v) for v in values]))
    return dict(count=count, capacity=capacity, dropped=max(0, count - capacity), rows=rows)


def read_trace(report):
    from ptp_wpd import Camera
    camera = Camera()

    def read(address, length):
        out = b''
        while len(out) < length:
            n = min(4096, length - len(out))
            code, data = camera.run(OPCODE, [address + len(out), n])
            if code != 0x2001 or not data:
                raise OSError(f'ReadMemory({address + len(out):#x}, {n}) answered {code:#06x}')
            out += data[:n]
        return out

    cell, = struct.unpack('<I', read(LOADER_CELL, 4))
    base = cell & 0xFFFF0000
    if not (cell & 0x8000) or not 0x80000000 <= base < 0xE0000000:
        raise SystemExit(f'Loader cell {cell:#010x}: no loaded card patch')
    link = int(report['link_base'], 16)
    trace = base + report['jpeg_controller']['trace'] - link
    head = read(trace, HEADER)
    magic, count, capacity, _ = struct.unpack('<4I', head)
    raw = read(trace + HEADER, min(count, capacity) * ENTRY) if magic == MAGIC else b''
    return dict(tail_base=hex(base), trace=hex(trace), **parse(head, raw))


def describe(row):
    v = [int(x, 16) for x in row['values']]
    kind = row['type']
    if kind == 'keys':
        return f"SW0 {v[0] >> 30:02b} (was {v[1] >> 30:02b})   [bit1 = full, bit0 = half]"
    if kind == 'event':
        state = v[3]
        return (f"event {v[0]:#x} arg {v[1]:#x} delta {v[2]}  CAP+0x40 {state & 0xFFFF} -> {v[4] & 0xFFFF}"
                f"  stage {state >> 16 & 255} +0x38 {state >> 24}  queue units {v[4] >> 16}")
    if kind == 'enter':
        return f"file job request {v[0]:#x} +0x7c {v[1]} id {v[2]:#x} owner {v[3]:#x} slot {v[4]:#x}"
    if kind == 'owner':
        return f"  owner +0x10 {v[0]} +0x14 {v[1]} +0x18 {v[2]:#x} lease {v[3]:#x} info {v[4]:#x}"
    if kind == 'save':
        return f"save request {v[0]:#x} mode {v[1]} record {v[2]:#x} slot {v[3]:#x}"
    if kind == 'leave':
        return f"leave request {v[0]:#x} +0x10c {v[1]} slot {v[2]:#x}"
    if kind == 'ctrl':
        free = 'n/a' if v[4] == 0xFFFFFFFF else v[4]
        return (f"controller {name(RESULTS, v[0])}  phase {name(PHASES, v[1] & 255)} fault {name(RESULTS, v[1] >> 8 & 255)}"
                f" enabled {v[1] >> 16 & 255} latch {v[1] >> 24}  units {v[2] & 0xFFFF} tracked {v[2] >> 16}"
                f"  edge {v[3]:#x}  pool16 free units {free}")
    if kind == 'decide':
        return (f"  -> {'queue takes' if v[2] else 'stock saves'} ticket {v[1]} id {v[3] >> 8:#x}"
                f" state {name(STATES, v[3] & 255)}  t {v[4] & 0xFFFF} ms  edge {v[4] >> 16}")
    if kind == 'gate':
        e = v[1]
        return (f"admission {REFUSE[v[0]] if v[0] < len(REFUSE) else v[0]}  eligible: {bits(e, ELIGIBLE)}"
                f"{f' (ui {e >> 24})' if e else ''}  admitted: {bits(v[2], ADMITTED)}  after {v[3]} ms"
                f"  SW0 {v[4] >> 30:02b} latch {v[4] & 255}")
    if kind == 'mode' and v[0] == 5:
        return (f"mechanical {'burst' if v[2] & 1 else 'shot'} requested, SDK result {v[1]:#x},"
                f" {v[3]} ms after the silent burst ended (call took {v[4]} ms), 0x1818 = {v[2] >> 8}")
    if kind == 'mode' and v[0] == 7:
        unit, tv = ((v[1] & 0xFFFF) ^ 0x8000) - 0x8000, (v[2] ^ 0x80000000) - 0x80000000
        text = {2: 'Bulb', 3: 'Time'}.get(v[3]) or (f'{2 ** (-tv / unit):.3f} s' if unit > 0 and abs(tv / unit) < 20 else f'raw {v[1]:#x} {tv}')
        return f'left to stock: shutter too slow ({text})'
    if kind == 'mode' and v[0] == 8:
        return f"SW2 suppressed ({'burst' if v[1] == 1 else 'transition'}) [0xc23a63c8]={v[2]:#x} shot={v[3]} phase={name(PHASES, v[4])}"
    if kind == 'mode':
        op = {1: 'silent H+ set', 2: 'user settings back', 3: 'left alone (flash bracket or unknown value)',
              4: 'setting refused',
              6: 'mechanical shot given up'}.get(v[0], v[0])
        return (f"{op} in {v[3]} ms, still borrowed {v[1]:04b}  user: silent {v[2] & 255} release {v[2] >> 8 & 255}"
                f" continuous {v[2] >> 16 & 255} timer {v[2] >> 24}  capture side: silent {v[4] & 255}"
                f" 0x1900 {v[4] >> 8 & 255} 0x20A {v[4] >> 16 & 255}")
    if kind == 'spi':
        lines, length = v[1] & 0xFFFF, v[1] >> 16
        tv = (v[4] ^ 0x80000000) - 0x80000000
        return (f"sensor type {v[0] & 255}: {v[0] >> 8 & 255} writes from register {v[0] >> 16:#06x}"
                f" at clock {v[2]} for {v[3]} ms, frame {lines} x {length} = {lines * length / 72000:.1f} ms, Tv {tv}")
    if kind == 'sensor':
        return (f"still drive type asked by {v[2]:#x}: kind {v[0] & 255} variant {v[0] >> 8 & 255}"
                f" ({'27.0' if v[0] >> 8 & 255 == 2 else '48.6'} ms readout) c {v[0] >> 16 & 255} d {v[0] >> 24}"
                f" e {v[1] & 255} f {v[1] >> 8 & 255}  current type {v[3]}, queue {name(PHASES, v[4])}")
    if kind == 'fault':
        return (f"FAULT {name(RESULTS, v[0])} at jpeg_queue.c:{v[1]}  phase {name(PHASES, v[2] & 255)}"
                f"  CAP+8 {v[2] >> 8 & 255} +1 {v[2] >> 16 & 255} +9 {v[2] >> 24}  queue units {v[3] & 0xFFFF}"
                f"  CAP+0x40 {v[3] >> 16}  accepted {v[4]}")
    if kind == 'step':
        return (f"write-back {name(RESULTS, v[0])} cursor {v[1]} saved {v[2] & 0xFFFF} cancelled {v[2] >> 16}"
                f" dropped {v[3] & 0xFFFF} fault {name(RESULTS, v[3] >> 16)} id {v[4]:#x}")
    return str(row['values'])


def summary(data):
    rows = data['rows']
    print(f"tail {data['tail_base']}  trace {data['trace']}  {data['count']} entries"
          + (f"  ({data['dropped']} dropped: trace full)" if data['dropped'] else ''))
    start = rows[0]['ms'] if rows else 0
    for row in rows:
        print(f"{row['ms'] - start:7d} ms  {row['type']:5s}  {describe(row)}")
    for kind, label in (('event', '0x04100078 (count event)'), ('enter', 'file job start'),
                        ('leave', 'file job done')):
        times = [r['ms'] for r in rows if r['type'] == kind and
                 (kind != 'event' or int(r['values'][0], 16) == 0x04100078)]
        if len(times) >= 2:
            gaps = [b - a for a, b in zip(times, times[1:])]
            span = times[-1] - times[0]
            print(f"{label}: {len(times)}, intervals {min(gaps)}-{max(gaps)} ms, "
                  f"mean {span / len(gaps):.1f} ms = {1000 * len(gaps) / span:.2f} /s" if span else '')


def photo_times(folder):
    from datetime import datetime
    from PIL import Image
    out = []
    for path in sorted(Path(folder).glob('*.JPG')):
        exif = Image.open(path).getexif().get_ifd(0x8769)
        stamp = datetime.strptime(exif[36867], '%Y:%m:%d %H:%M:%S').timestamp()
        out.append((path.name, stamp + float('0.' + exif.get(37521, '0').strip())))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--report', type=Path, help='pre-jpeg-report.json of the build on the camera')
    p.add_argument('--file', type=Path, help='WL_PRE.TRC copied from the card (pre-jpeg7 and later)')
    p.add_argument('--load', type=Path, help='a saved trace instead of reading the camera')
    p.add_argument('--out', type=Path)
    p.add_argument('--photos', type=Path, help='folder with the burst JPEGs, to compare EXIF times')
    a = p.parse_args()
    if a.load:
        data = json.loads(a.load.read_text(encoding='utf-8'))
    elif a.file:
        blob = a.file.read_bytes()
        data = dict(tail_base='-', trace=str(a.file), **parse(blob[:HEADER], blob[HEADER:]))
    elif a.report:
        data = read_trace(json.loads(a.report.read_text(encoding='utf-8')))
    else:
        p.error('give --report, --file or --load')
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(data, indent=1) + '\n', encoding='utf-8')
    summary(data)
    if a.photos:
        shots = photo_times(a.photos)
        events = [r['ms'] for r in data['rows'] if r['type'] == 'event' and
                  int(r['values'][0], 16) == 0x04100078]
        print('photo            EXIF offset   count-event offset')
        for i, (name, t) in enumerate(shots):
            e = events[i] - events[0] if i < len(events) else None
            print(f"{name:14s} {1000 * (t - shots[0][1]):8.0f} ms   {'' if e is None else f'{e:8d} ms'}")


if __name__ == '__main__':
    main()
