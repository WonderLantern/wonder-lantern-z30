# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the Live Photo session log over USB (docs/live-photo.md). Read-only: only 0x9FF1 is sent.

  python tools/live_photo_trace.py --report build/kit-live-photo1/live-photo-report.json --out build/research/live-photo.json
  python tools/live_photo_trace.py --load build/research/live-photo.json
"""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

OPCODE, LOADER_CELL, MAGIC = 0x9FF1, 0xC1832D30, 0x3150564C
RESULTS = ('released', 'saved', 'test OK', 'no frames', 'not ready', 'low memory', 'P3 entry failed',
           'encoder error', 'too short', 'no JPEG', 'clip error', 'write error', 'longest clip')
P3 = ('', 'OK', 'refused', 'partial', 'retry', 'left to movie/playback', 'queue full', 'no answer')
BLOCKED = ('flag 0xC18292AC', 'UI not 1/2', 'word 0xC2016904', 'word 0xC20168F8', 'not photo mode', 'card not ready',
           'file slot busy', 'file slot +4 busy', 'shot pending', 'CaptureService phase', 'profile not 2',
           'keep-P3 set', 'encoder in use')


def name(table, value):
    return table[value] if value < len(table) else hex(value)


def describe(kind, a, b, c, d, e):
    if kind == 1:
        return f'session {a}: {name(("off", "test", "live"), b)}, {c} Mbps max, drive {d}, quality {e}'
    if kind == 2:
        return f'refused: {", ".join(t for i, t in enumerate(BLOCKED) if a >> i & 1)}; UI {a >> 24}, profile {b}, phase {c}, encoder {d}, pending {e}'
    if kind == 3:
        return f'{"leave" if a else "enter"} P3: {name(P3, b)}; profile {c & 255}, phase {c >> 8 & 255}, ID2E {d:#x}, ID34 {e:#x}'
    if kind == 4:
        return f'pools ID1D {a:#x} ID2E {b:#x} ID34 {c:#x} ID33 {d:#x} ID31 {e:#x}'
    if kind == 5:
        return f'{a} frames in {b} ms = {d / 10} fps, {c} queue updates, ID1D {e:#x}'
    if kind == 6:
        return f'  frame {a}: slot {b:#x} (+{d:#x}) at {c} ms, {e & 65535}x{e >> 16}'
    if kind == 7:
        return f'encoder stopped: fed {a} (real {b}), {c} access units in {d & 65535} batches, {d >> 16} copy errors, {e} ms'
    if kind == 15:
        return f'frame layout {a & 65535}x{a >> 16}, pitch {b}, UV at {c:#x}, known after {d} ms'
    if kind == 14:
        what = {0: 'stop requested', 1: 'stop confirmed', 3: f'batch of {b}'}.get(a, a)
        return f'  encoder: {what}' + ('' if a == 3 else f', {b} access units') + f', fed {c}, returned {d}, state {e}'
    if kind == 8:
        return f'clip: from {a}, {b} frames, {c} bytes, {d} Mbps max'
    if kind == 10:
        return f'result: {name(RESULTS, a)}; JPEG id {b:#x}, other id {c:#x}, {d} real frames, {e} saved in all'
    if kind == 11:
        return f'FAULT {name(("", "no stop confirmation", "still in P3", "no close confirmation"), a)}: {b:#x} {c:#x} {d:#x} {e:#x}'
    if kind == 13:
        return f'file for id {a:#x}: {name(RESULTS, b)}, MP4 {c} bytes, {d} frames, orientation {e}' if a else f'raw slot: {b} of {c} bytes'
    if kind == 16:
        source = 'local writer' if a == 1 else 'CaptureService notification'
        return f'{source}: file id {b:#x}, result {c}'
    if kind == 17:
        if a == 1:
            return 'waiting for the original JPEG'
        if a == 2:
            source = 'local writer' if c else 'CaptureService notification' if b else 'timeout'
            return f'JPEG wait ended after {d} ms: id {b:#x} ({source})'
        if a == 3:
            return f'JPEG path lookup returned for id {b:#x}: {"found" if c else "missing"}'
        if a == 4:
            return f'JPEG open returned for id {b:#x}: {"opened" if c else "unavailable"}'
    if kind == 18:
        if a == 1:
            return f'power-down deferred while saving (step {b}, {c} ms since capture)'
        return f'power-down may proceed: {name(RESULTS, d)}'
    return f'type {kind}: {a:#x} {b:#x} {c:#x} {d:#x} {e:#x}'


def decode(raw):
    rows = [struct.unpack_from('<8I', raw, i) for i in range(0, len(raw), 32)]
    return sorted([list(r) for r in rows if r[0]])


def read(report):
    from ptp_wpd import Camera
    camera, info = Camera(), report['live_photo']

    def memory(address, length):
        out = b''
        while len(out) < length:
            code, data = camera.run(OPCODE, [address + len(out), min(4096, length - len(out))])
            if code != 0x2001 or not data:
                raise SystemExit(f'ReadMemory({address + len(out):#x}) answered {code:#06x}')
            out += data
        return out[:length]

    cell, = struct.unpack('<I', memory(LOADER_CELL, 4))
    base = cell & 0xFFFF0000
    if not cell & 0x8000 or not 0x80000000 <= base < 0xE0000000:
        raise SystemExit(f'Loader cell {cell:#010x}: no loaded card patch')
    state = base + info['state'] - int(report['link_base'], 16)
    magic, count, capacity, _ = struct.unpack('<4I', memory(state + info['fields']['trace_head'], 16))
    if magic != MAGIC:
        raise SystemExit(f'No log at {state:#x}: choose "Test only" or "Live Photo" in the menu first')
    return dict(count=count, rows=decode(memory(state + info['fields']['trace'], min(count, capacity) * 32)))


def picture(source, target, stock):
    """The raw slot A:\\WL_LIVE.YUV from Test only, as a picture."""
    from PIL import Image
    width, height, pitch = (1920, 1080, 1920) if stock else (1632, 1088, 1664)
    data = Path(source).read_bytes()
    y = Image.frombytes('L', (pitch, height), data[:pitch * height])
    pairs = data[0x226500:0x226500 + pitch * height // 2]
    planes = [Image.frombytes('L', (pitch // 2, height // 2), pairs[i::2]).resize((pitch, height)) for i in (0, 1)]
    Image.merge('YCbCr', (y, *planes)).crop((0, 0, width, height)).convert('RGB').save(target)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--report', type=Path)
    p.add_argument('--out', type=Path)
    p.add_argument('--load', type=Path)
    p.add_argument('--yuv', type=Path, help='WL_LIVE.YUV from Test only, converted to --png')
    p.add_argument('--png', type=Path)
    p.add_argument('--stock-frame', action='store_true', help='1920x1080 slot (before live-photo4)')
    a = p.parse_args()
    if a.yuv and a.png:
        return picture(a.yuv, a.png, a.stock_frame)
    if not a.report and not a.load:
        p.error('Give --report or --load')
    data = json.loads(a.load.read_text()) if a.load else read(json.loads(a.report.read_text(encoding='utf-8')))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(data) + '\n')
    for seq, kind, ms, *values in data['rows']:
        print(f'{seq:5} {ms:9} ms  {describe(kind, *values)}')


if __name__ == '__main__':
    main()
