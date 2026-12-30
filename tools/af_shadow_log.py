# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the AF shadow log over USB and compare rules on it (docs/af-shadow-log.md).

  python tools/af_shadow_log.py read --report build/kit-af-log1/af-log-report.json --out build/research/af1.afl
  python tools/af_shadow_log.py report build/research/af1.afl

read only sends PTP 0x9FF1 (ReadMemory); the camera must not have been switched off since the shots.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
OPCODE, LOADER_CELL, READY, FILE_MAGIC = 0x9FF1, 0xC1832D30, 0x4C534657, b'WLAFLOG1'
HEAD = '<8I8I'
NONE = 0x7FFFFFFF
RAW, SPEED, MOTION, DRIVE, OUT, REPORT, SAMPLE = 92, 104, 114, 129, 136, 155, 160
MAX_AGE_MS = 1500
CONFIRM, HELD, PASSED, RELEASED, LEFT = 168, 2, 5, 8, 9     # the jump confirm's menu choice; +1 its verdict, +3 its band


def read(report, out):
    from ptp_wpd import Camera
    camera, chunk = Camera(), 0x8000

    def memory(address, length):
        data = b''
        while len(data) < length:
            code, part = camera.run(OPCODE, [address + len(data), min(chunk, length - len(data))])
            if code != 0x2001 or not part:
                raise SystemExit(f'ReadMemory({address + len(data):#x}) answered {code:#06x}')
            data += part
        return data[:length]

    cell, = struct.unpack('<I', memory(LOADER_CELL, 4))
    base = cell & 0xFFFF0000
    if not cell & 0x8000 or not 0x80000000 <= base < 0xE0000000:
        raise SystemExit(f'Loader cell {cell:#010x}: no loaded card patch')
    state = base + report['af_shadow_log']['state'] - int(report['link_base'], 16)
    head = memory(state, 64)
    magic, pool, size, *_ = w = struct.unpack(HEAD, head)
    print(f'state {state:#x}: pool {pool:#x} ({size} bytes), AF cycles {w[8]}, tracker frames {w[9]}, calls {w[11:14]}')
    if magic != READY:
        raise SystemExit('The log is not running (another patch loaded, or no memory)')
    af = min(w[8], w[4]) * w[3] * 4
    track = min(w[9], w[6]) * w[5] * 4
    data = FILE_MAGIC + head + memory(pool, af) + memory(pool + w[7], track)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f'Saved {out}: {len(data)} bytes')


def load(path):
    """(AF records, tracker records): tuples of words, oldest first, unfinished ones left out."""
    data = Path(path).read_bytes()
    if data[:8] != FILE_MAGIC:
        raise SystemExit(f'{path} is not an AF shadow log')
    w = struct.unpack_from(HEAD, data, 8)
    at, result = 72, []
    for words, count in ((w[3], min(w[8], w[4])), (w[5], min(w[9], w[6]))):
        rows = [struct.unpack_from(f'<{words}I', data, at + i * words * 4) for i in range(count)]
        at += count * words * 4
        result.append(sorted(r for r in rows if r[0]))
    return result


def signed(v):
    return v - (1 << 32) if v >> 31 else v


def runs(rows):
    """AF records split where the half-press, the mode or the numbering breaks."""
    out = []
    for r in rows:
        if not out or r[0] != out[-1][-1][0] + 1 or r[1] - out[-1][-1][1] > 400 or (r[2] ^ out[-1][-1][2]) >> 16 & 255:
            out.append([])
        out[-1].append(r)
    return out


def fit(samples, window, weighted):
    """Line through (t, x), newest first: (x at the newest t, slope)."""
    t0 = samples[0][0]
    rows = [(t - t0, x, 1 - (t0 - t) / window if weighted else 1.0) for t, x in samples if t0 - t < window]
    if len(rows) < 3:
        return samples[0][1], 0.0
    total = sum(w for *_, w in rows)
    mt, mx = sum(t * w for t, _, w in rows) / total, sum(x * w for _, x, w in rows) / total
    den = sum(w * (t - mt) ** 2 for t, _, w in rows)
    slope = sum(w * (t - mt) * (x - mx) for t, x, w in rows) / den if den else 0.0
    return mx - mt * slope, slope


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else float('nan')


def prediction(rows, horizon):
    """|error| of each rule HORIZON ms ahead, against where the subject was then measured."""
    errors = {}
    for run in runs([r for r in rows if r[2] >> 16 & 255 == 2]):
        good = [(r[RAW + 3] / UNITS_PER_MS, signed(r[RAW + 1]), r) for r in run if signed(r[RAW + 1]) != NONE and r[SAMPLE] < 2]
        for i in range(6, len(good)):
            t, x, r = good[i]
            later = [(a, b) for a, b in zip(good[i:], good[i + 1:]) if a[0] <= t + horizon <= b[0] and b[0] > a[0]]
            if not later:
                continue
            a, b = later[0]
            truth = a[1] + (b[1] - a[1]) * (t + horizon - a[0]) / (b[0] - a[0])
            past = [(g[0], g[1]) for g in good[i::-1]]
            rules = dict(hold=x, stock=stock_line(r, horizon), fit150=line(past, 150, True, horizon),
                         fit300=line(past, 300, True, horizon), fit300_flat=line(past, 300, False, horizon))
            if rules['stock'] is None:                       # every rule on the same moments
                continue
            for name, value in rules.items():
                errors.setdefault(r[SPEED] == 1, {}).setdefault(name, []).append(abs(value - truth))
    return errors


def line(past, window, weighted, horizon):
    x, slope = fit(past, window, weighted)
    return x + slope * horizon


def stock_line(r, horizon):
    """The camera's own line: speed entry +0x1C position at time +0x14, +8 speed * 65536 per time unit."""
    slope, t, x = signed(r[SPEED + 2]), r[SPEED + 5], signed(r[SPEED + 7])
    if NONE in (slope, x) or signed(r[RAW + 1]) == NONE or not t:
        return None
    ahead = (r[RAW + 3] - t & 0xFFFFFFFF) + horizon * UNITS_PER_MS
    return x + slope * ahead / 65536 if ahead < 1e7 else None


UNITS_PER_MS = 1.0


def calibrate(rows):
    """The unit of the stock sample time against the millisecond clock."""
    ratios = [(b[RAW + 3] - a[RAW + 3] & 0xFFFFFFFF) / (b[1] - a[1]) for run in runs(rows)
              for a, b in zip(run, run[4:]) if b[1] > a[1]]
    return quantile(ratios, .5) if ratios else 1.0


def shield(rows):
    """modules/subject_shield on the logged inputs, in Unicorn: how often it would have changed the point."""
    from af_shadow_replay import Shield
    replay, out = Shield(), []
    for r in rows:
        if not r[2] & 1 or r[2] >> 8 & 255:
            replay.gap()
            continue
        change = replay.step(r)
        if change is not None:
            out.append((r, change))
    return out


def stalls(rows, far=60):
    """[(first, last record)]: the lens told to stay for two or more cycles, FAR steps from where the
    measurements (median of five) are."""
    out = []
    for run in runs([r for r in rows if r[2] >> 16 & 255 == 2]):
        good, lens, before, now = [], None, None, []
        for r in run:
            before, lens = lens, signed(r[OUT + 4]) if r[OUT + 1] == 1 and signed(r[OUT + 4]) != NONE else lens
            if signed(r[RAW + 1]) != NONE and r[SAMPLE] < 2:
                good.append((r, lens, lens == before))
        for i, (r, lens, still) in enumerate(good + [(None, None, False)]):
            near = sorted(signed(g[0][RAW + 1]) for g in good[max(0, i - 2):i + 3])
            if r and still and lens is not None and abs(lens - near[len(near) // 2]) > (r[CONFIRM + 3] if len(r) > CONFIRM and r[CONFIRM + 3] else far):
                now.append(r)
            else:
                if len(now) > 1:
                    out.append((now[0], now[-1]))
                now = []
    return out


def jumps(rows):
    """{HELD or PASSED: [ms the lens then stood wrong, one per jump]}: what the jump confirm did and what
    stock did with the jumps left to it."""
    found, out = stalls(rows), {HELD: [], PASSED: []}
    for r in rows:
        if len(r) > CONFIRM and r[CONFIRM] and r[CONFIRM + 1] in out:
            out[r[CONFIRM + 1]].append(sum(b[1] - a[1] for a, b in found if r[0] <= a[0] <= r[0] + 3))
    return out


def waits(rows):
    """{RELEASED or LEFT: [(right, ms)]}: lock-on waits in which three measurements agreed on another place,
    ended there or left to stock. right: the next five are nearer to it than to the lens (None: too few);
    ms: how much longer the lens waited."""
    out = {RELEASED: [], LEFT: []}
    for run in runs(rows):
        for i, r in enumerate(run):
            if len(r) <= CONFIRM or not r[CONFIRM] or r[CONFIRM + 1] not in out:
                continue
            new, lens = signed(r[RAW + 1]), r[4] & 0xFFFF
            later = sorted([signed(q[RAW + 1]) for q in run[i + 1:i + 9] if q[SAMPLE] < 2 and signed(q[RAW + 1]) != NONE][:5])
            right = abs(later[len(later) // 2] - new) < abs(later[len(later) // 2] - lens) if len(later) > 2 else None
            end = next((q for q in run[i:] if q[OUT] != 7), run[-1])
            out[r[CONFIRM + 1]].append((right, end[1] - r[1]))
    return out


def report(path):
    global UNITS_PER_MS
    rows, track = load(path)
    print(f'{len(rows)} AF cycles, {len(track)} tracker frames')
    if not rows:
        return
    parts = runs(rows)
    gaps = [b[1] - a[1] for p in parts for a, b in zip(p, p[1:])]
    modes = {m: sum(r[2] >> 16 & 255 == m for r in rows) for m in {r[2] >> 16 & 255 for r in rows}}
    print(f'{len(parts)} half-presses, {(sum(p[-1][1] - p[0][1] for p in parts)) / 1000:.1f} s; '
          f'AF cycle median {quantile(gaps, .5)} ms, 95 % {quantile(gaps, .95)} ms; cycles per AF mode (1 AF-S, 2 AF-C): {modes}')
    print(f'subject detected in {sum(r[6] == 1 for r in rows)} cycles, no usable distance in '
          f'{sum(signed(r[SAMPLE + 1]) == NONE for r in rows)}, '
          f'history cleared by stock in {sum(signed(r[SAMPLE + 1]) != NONE == signed(r[RAW + 1]) for r in rows)}, stock says moving in {sum(r[SPEED] == 1 for r in rows)}')
    times = [b[1] - a[1] for a, b in stalls(rows)]
    print(f'lens left standing far from the subject: {len(times)} times, {sum(times)} ms, longest {max(times, default=0)} ms')
    for kind, name in ((PASSED, 'left to stock'), (HELD, 'confirmed first')):
        e = jumps(rows)[kind]
        if e:
            print(f'jumps {name}: {len(e)}, lens then stood wrong after {sum(x > 0 for x in e)}, {sum(e)} ms, {sum(e) / len(e):.0f} ms per jump')
    for kind, name in ((LEFT, 'left to stock'), (RELEASED, 'ended early')):
        e = waits(rows)[kind]
        if e:
            print(f'waits with three agreeing measurements {name}: {len(e)}, right {sum(a is True for a, _ in e)}, '
                  f'wrong {sum(a is False for a, _ in e)}, lens then waited {sum(b for _, b in e)} ms more')
    UNITS_PER_MS = calibrate(rows)
    print(f'stock time unit: {UNITS_PER_MS:.2f} per ms')
    for horizon in (50, 100):
        for moving, table in sorted(prediction(rows, horizon).items()):
            print(f'{horizon} ms ahead, {"moving" if moving else "not moving"} subject:')
            for name, e in table.items():
                print(f'  {name:12} n {len(e):6}  median {quantile(e, .5):8.1f}  90 % {quantile(e, .9):8.1f}')
    changes = shield(rows)
    print(f'subject shield would have changed {len(changes)} cycles')
    for r, (old, new) in changes[:20]:
        print(f'  cycle {r[0]} at {r[1]} ms: defocus {old} -> {new} (tolerance {r[11]})')
    weak = [r for r in track if r[3] & 0xFFFF]
    print(f'tracker: {len(weak)} weak matches, {sum(r[3] >> 16 & 255 == 1 for r in track)} lost frames')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='command', required=True)
    r = s.add_parser('read')
    r.add_argument('--report', type=Path, required=True)
    r.add_argument('--out', type=Path, required=True)
    s.add_parser('report').add_argument('file', type=Path)
    a = p.parse_args()
    if a.command == 'read':
        if a.out.exists():
            p.error(f'{a.out} exists')
        read(json.loads(a.report.read_text(encoding='utf-8')), a.out)
    else:
        report(a.file)


if __name__ == '__main__':
    main()
