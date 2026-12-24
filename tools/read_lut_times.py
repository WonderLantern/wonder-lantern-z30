# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the Photo LUT segment times of the last 8 photos over USB (ReadMem 0x9FF1, needs Z30/WL.DEV).

It also prints the encode timeline of the last 4 shots (features/photo/encode_timing.py): each
effect's time on each image of the shot (main, previews), with the start offset in the shot,
so the gaps show the stock work in between (mostly the JPEG encoder). The date stamp and the
stock work after the last image (encoding it, writing the card) are not in the timeline.

The LUT hook keeps, for each of the last 8 main images (previews excluded), the total time and
its segments (photo_lut.ST_HIST). The camera does not shoot while USB is connected: shoot with
USB unplugged, then plug in and run this; the times stay in RAM until the camera powers off.
The state sits at [menu block] + state_offset; the menu block pointer is photo_lut.MENU_BLOCK_CELL.

Usage:
  python tools/read_lut_times.py                       (state_offset from a 'full' card build)
  python tools/read_lut_times.py --presets full other  (the presets the WL.PATCH was built with)
  python tools/read_lut_times.py --state-offset 238032 (skip the build)
"""
import argparse
import json
from collections import defaultdict
from statistics import median
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions.features.photo import encode_timing as et, photo_lut as pl

STATE_BYTES = pl.ST_HIST + pl.HIST_ENTRIES * pl.HIST_ENTRY_BYTES


def state_offset(source, presets):
    """The LUT state's offset in the menu block, from an in-memory card build (nothing is written)."""
    from z30_extensions import card
    from z30_extensions.container import extract_eg
    stock = extract_eg(Path(source).read_bytes())
    preset = presets[0] if len(presets) == 1 else presets
    _, report = card.build_card(stock, preset, card.build_resident(stock))
    control = report['features'].get('photo_lut_control')
    if not control:
        raise SystemExit(f'Photo LUT is not in the {" ".join(presets)} build')
    return control['state_offset']


def read(dev, addr, size):
    code, data = dev.run(0x9FF1, (addr, size))
    if code != 0x2001:
        raise SystemExit(f'ReadMem {addr:#x} failed: {code:#x} (WL.DEV on the card?)')
    return bytes(data)


def menu_base(dev):
    base = struct.unpack('<I', read(dev, pl.MENU_BLOCK_CELL, 4))[0]
    if not base:
        raise SystemExit('Menu block not allocated yet')
    return base


def history(dev, offset):
    """(photos so far, entries oldest first, ST_PEER) from the LUT state."""
    state = read(dev, menu_base(dev) + offset, STATE_BYTES)
    count = struct.unpack_from('<I', state, pl.ST_COUNT)[0]
    entries = [struct.unpack_from('<8I', state, pl.ST_HIST + k * pl.HIST_ENTRY_BYTES)
               for k in range(pl.HIST_ENTRIES)]
    # Unused entries are zero; a count outside the last 8 photos is stale or garbage.
    entries = sorted(e for e in entries if 0 < e[0] <= count and count - e[0] < pl.HIST_ENTRIES)
    return count, entries, struct.unpack_from('<I', state, pl.ST_PEER)[0]


def load_line(dev, offset):
    """The last card load of a table (photo_lut.ST_LD_*): total, card reads and, for DLT8 / DLTC / DLTP,
    the expansion left after the last read, the worker's share and the decoders' 1 ms waits."""
    state = read(dev, menu_base(dev) + offset, pl.ST_LD_KIND + 4)
    total, rd, tail, kind = (struct.unpack_from('<I', state, o)[0]
                             for o in (pl.ST_LOAD_MS, pl.ST_LD_READ, pl.ST_LD_DEC, pl.ST_LD_KIND))
    fmt = kind & 0xFF
    name = {0: '64 MiB (or reduced)', 1: 'NU20', 2: 'DLT8', 3: 'DLTC', pl.LD_KIND_DLTP: 'DLTP'}.get(fmt, f'kind {fmt}')
    text = f'Last table load: {name}, total {total} ms, card reads {rd} ms'
    if fmt in (2, 3, pl.LD_KIND_DLTP):
        if tail >> 31:
            err = tail & 0x7FFFFFFF
            why = ('a card read failed' if err == 1 else
                   f'Cr plane {err & 0xFF} failed its sum on the {"worker" if (err >> 16) & 1 else "caller"}'
                   if err & 0x8000 else f'error {err:#x}')
            text += f', FAILED: {why}'
        else:
            text += f', expansion after the last read {tail} ms'
        text += f'; worker expanded {(kind >> 8) & 0xFFF}/256 planes, decoders waited {kind >> 20} x 1 ms'
        table = struct.unpack_from('<I', read(dev, menu_base(dev) + offset + pl.ST_TABLE, 4))[0]
        if table:
            text += '\n' + dlt8_stats(read(dev, table + pl.D2_PAYLOAD_BYTES + pl.DLT8_STATS_OFFSET, pl.DLT8_STATS_BYTES))
    return text


def dlt8_stats(raw):
    """Per core and phase (photo_lut.DLT8_STAT_BYTES records): each batch's cycles, instructions
    and L2 refills on the decoding core's own PMU, and ms. A plain expansion runs ~1.02 M
    instructions a batch (3.9 a word); many more mean other code ran on that core inside the batch."""
    lines = ['Expansion by core and phase (per 4-plane batch):']
    for who in (0, 1):
        for phase in (0, 1):
            n, cyc, ins, l2, ms, cmin, cmax = struct.unpack_from('<7I', raw, (who * 2 + phase) * pl.DLT8_STAT_BYTES)
            label = f'  {("caller", "worker")[who]:6} {("during reads", "after reads ")[phase]}'
            if not n:
                lines.append(f'{label}: no batches')
                continue
            lines.append(f'{label}: {n:2} batches, {ms / n:5.2f} ms, {cyc / n / 1e6:5.2f} M cycles '
                         f'(fewest {cmin / 1e6:.2f} M, most {cmax / 1e6:.2f} M), {ins / n / 1e6:5.2f} M instructions '
                         f'({cyc / max(ins, 1):.2f} cycles each), {l2 / n / 1e3:6.1f} k L2 refills; '
                         f'{cyc / max(ms, 1) / 1e3:.0f} MHz')
    return '\n'.join(lines)


def line(entry):
    n, size, mode, total, load, pre, kernel, post = entry
    # Bits 24..31 stop at 255 (photo_lut._hook_asm); ST_PEER has the last photo's full count.
    strength, bits, slot, peer = mode & 0xFF, (mode >> 8) & 0xFF, (mode >> 16) & 0xFF, mode >> 24
    # Bits 8..15: the reduced-table shift of older builds; since DLTP bit 0 = PLD (photo_lut.KERNEL_PLD).
    tbl = 'PLD on ' if bits & 1 else 'PLD off'
    return (f"#{n:<3} LUT {slot:<2} {size & 0xFFFF}x{size >> 16} {(4 - strength) * 25:>3}% "
            f"{tbl}: total {total:>5} ms = load {load} + pre-cache {pre} "
            f"+ kernel {kernel} + post-cache {post}; worker {peer}{'+' if peer == 255 else ''} strips")


def timeline(dev, offset):
    """encode_timing.parse() of the timeline block after the LUT state."""
    return et.parse(read(dev, menu_base(dev) + offset + et.TL_OFFSET, et.TL_BYTES))


def shot_lines(shots):
    out = []
    for k, (_, entries) in enumerate(shots, 1):
        end = max(off + ms for _, _, off, ms in entries)
        own = et.exclusive(entries)
        per = {}
        for (_, effect, _, _), ms in zip(entries, own):
            per[effect] = per.get(effect, 0) + ms
        busy = sum(per.values())
        out.append(f'Shot {k}: {end} ms from the first effect to the last one done, effects {busy} ms '
                   f'({", ".join(f"{et.EFFECTS[e]} {ms}" for e, ms in sorted(per.items()))}), '
                   f'stock work in between {end - busy} ms')
        for (site, effect, off, ms), mine in zip(entries, own):
            name = et.SITES[site] if site < len(et.SITES) else 'other'
            nested = f'  (call {ms} ms incl. the later effects)' if mine != ms else ''
            out.append(f'  +{off:>5} ms  {name:<13} {et.EFFECTS[effect]:<12} {mine:>5} ms{nested}')
    return out


def diag_lines(dev, offset):
    """The pipeline and par_for words (a hung shot: active 1, the stages queued, the worker
    busy or not) and the raw timeline entries (a call still running has 0 ms)."""
    from z30_extensions.features.photo import parallel as par, pipeline as pipe
    base = menu_base(dev) + offset
    p = read(dev, base + pipe.PIPE_OFFSET, pipe.PIPE_BYTES)
    w = lambda off: struct.unpack_from('<I', p, off)[0]
    names = ('active', 'next hook', 'stages', 'ran', 'args', 'ctx', 'site', 'desc', 'flags', 'buf0', 'buf1',
             'pool wrap', 'pool idx', 'buffered', 'result', 'y bytes', 'c bytes', 'c offset')
    out = ['Pipeline: ' + ', '.join(f'{n} {w(4 * k):#x}' for k, n in enumerate(names))]
    out.append(f'  chain stack top {w(pipe.A_SP_ENTRY):#x}, lowest sp {w(pipe.A_SP_LOW):#x}: '
               f'{w(pipe.A_SP_ENTRY) - w(pipe.A_SP_LOW)} bytes at the pipeline calls; whole chain used '
               f'{w(pipe.A_DEPTH)} of {pipe.CHAIN_STACK} bytes')
    def attr(par):
        if par & 1:
            return 'fault'
        inner = {0: 'non-cacheable', 1: 'strongly-ordered', 3: 'device', 5: 'write-back WA', 6: 'write-through',
                 7: 'write-back'}.get((par >> 4) & 7, 'reserved')
        return f'{inner} (outer {(par >> 2) & 3})'
    out.append('  page attributes: ' + ', '.join(f'{name} {w(off):#010x} {attr(w(off))}' for name, off in (
        ('buffer', pipe.A_PAR_BUF), ('stack', pipe.A_PAR_STACK), ('luma plane', pipe.A_PAR_PLANE), ('stage 0 code', pipe.A_PAR_STAGE_CODE),
        ('pipeline code', pipe.A_PAR_PIPE_CODE))))
    for label, times in (('last pass', pipe.A_TIMES), ('last main image', pipe.A_TIMES_MAIN)):
        for who in (0, 1):
            t = [w(times + 32 * who + 4 * k) for k in range(7)]
            out.append(f'  {label}, core {"caller" if who == 0 else "worker"}: {t[6]} strips, copy in {t[0]} ms, '
                       + ', '.join(f'stage {k} {t[1 + k]} ms' for k in range(pipe.MAX_STAGES))
                       + f', copy out {t[5]} ms')
    sctlr, actlr, pmcr = w(pipe.A_SCTLR), w(pipe.A_ACTLR), w(pipe.A_PMCR)
    cyc, ms = w(pipe.A_CYC_MAIN), w(pipe.A_MS_MAIN)
    div = 64 if pmcr & 8 else 1
    out.append(f'  caller core: SCTLR {sctlr:#010x} (MMU {sctlr & 1}, D-cache {sctlr >> 2 & 1}, branch prediction '
               f'{sctlr >> 11 & 1}, I-cache {sctlr >> 12 & 1}), ACTLR {actlr:#010x} (SMP {actlr >> 6 & 1}), '
               f'PMCR {pmcr:#010x}')
    if ms:
        out.append(f'  last main pass: {cyc * div} cycles in {ms} ms on the caller = {cyc * div / ms / 1000:.0f} MHz')
        ev = [w(pipe.A_EV_MAIN + 4 * k) for k in range(4)]
        if ev[0]:
            names = {0x08: 'instructions', 0x03: 'L1D refills', 0x05: 'L1D TLB refills', 0x16: 'L2D accesses',
                     0x17: 'L2D refills', 0x13: 'data accesses', 0x09: 'exceptions'}
            out.append('  caller PMU over it: ' + ', '.join((f'{names.get(e, hex(e))} {v / 1e3:.1f} k' if e == 0x09 else f'{names.get(e, hex(e))} {v / 1e6:.2f} M')
                                                           for e, v in zip(pipe.PMU_EVENTS, ev))
                       + f'; {cyc * div / ev[0]:.2f} cycles an instruction, '
                       + f'{cyc * div / max(ev[1], 1):.0f} cycles per L1D refill')
        wv = [w(pipe.A_WMAIN + 4 * k) for k in range(5)]
        if wv[1]:
            out.append(f'  worker PMU over its strips: {wv[0] / 1e6:.2f} M cycles, '
                       + ', '.join((f'{names.get(e, hex(e))} {v / 1e3:.1f} k' if e == 0x09 else f'{names.get(e, hex(e))} {v / 1e6:.2f} M') for e, v in zip(pipe.PMU_EVENTS, wv[1:]))
                       + f'; {wv[0] / wv[1]:.2f} cycles an instruction')
    out.append('  stages: ' + ', '.join(f'{w(pipe.A_STAGES + 8 * k):#x}({w(pipe.A_STAGES + 8 * k + 4):#x})'
                                        for k in range(pipe.MAX_STAGES)))
    job = (base + par.PAR_OFFSET + 63) & ~63
    j = read(dev, job, 64)
    jw = lambda off: struct.unpack_from('<I', j, off)[0]
    out.append(f'par_for job: fn {jw(par.P_FN):#x} arg {jw(par.P_ARG):#x} count {jw(par.P_COUNT)} '
               f'step {jw(par.P_STEP)} next {jw(par.P_NEXT):#x} busy {jw(par.P_BUSY)} done {jw(par.P_DONE)} '
               f'ready {jw(par.P_READY)} rc {jw(par.P_RC):#x}')
    t = read(dev, base + et.TL_OFFSET, et.TL_BYTES)
    out.append('Timeline raw (per shot: start ms, count, then site/effect/offset/ms):')
    for k in range(et.SHOTS):
        start, cnt = struct.unpack_from('<2I', t, 8 + k * et.SHOT_BYTES)
        ents = [struct.unpack_from('<2I', t, 16 + k * et.SHOT_BYTES + 8 * i) for i in range(min(cnt, et.ENTRIES))]
        out.append(f'  shot slot {k}: start {start} count {cnt}: ' + ' '.join(
            f'[{key >> 24}/{(key >> 16) & 0xFF}/+{key & 0xFFFF}/{ms}]' for key, ms in ents))
    return out


def summarize(batches, cold_ms=50):
    """One power-on/session per series. Overlapping history windows count once."""
    seen = {}
    groups = defaultdict(list)
    for batch in batches:
        for entry in batch:
            n, size, mode, total, load, pre, kernel, post = entry
            if n in seen:
                if seen[n] != entry:
                    raise ValueError(f'Conflicting shot #{n}: use one camera session per summary')
                continue
            seen[n] = entry
            key = (size, mode & 0xFFFFFF, load >= cold_ms)
            groups[key].append((total, kernel, load))
    if not seen:
        raise ValueError('No LUT shots')
    yield f'{len(seen)} unique shots, {max(seen)-min(seen)+1-len(seen)} missing within range'
    for (size, mode, cold), rows in sorted(groups.items()):
        yield (f'LUT {mode >> 16} {size & 65535}x{size >> 16} {(4 - (mode & 255))*25}% '
               f'PLD {"on" if mode & 256 else "off"} {"cold" if cold else "hot"} '
               f'(load threshold {cold_ms} ms), n={len(rows)}')
        for label, values in zip(('total', 'kernel', 'load'), zip(*rows)):
            p95 = sorted(values)[(95 * len(values) - 1) // 100]
            yield (f'  {label}: P50 {median(values):g}, P95 {p95}, max {max(values)} ms, '
                   f'>=500 ms: {sum(v >= 500 for v in values)}')


def capture_times(shots, events, limit=10000):
    """Match isolated single shots only. Times are unsigned camera milliseconds.

    Require exactly one press, one main timeline and one successful save.
    Reject missing events, bursts and retry paths instead of guessing a latency.
    """
    def elapsed(end, start):
        return (end - start) & 0xFFFFFFFF

    for i, (press, _) in enumerate(events['press']):
        stop = limit
        if i + 1 < len(events['press']):
            stop = min(stop, elapsed(events['press'][i + 1][0], press))

        def window(rows):
            return [(elapsed(t, press), value) for t, value in rows if elapsed(t, press) < stop]

        gates = window(shots)
        if len(gates) != 1:
            continue
        gate, entries = gates[0]
        if not entries or entries[0][0] != 0:
            continue
        last = gate + max(off + duration for _, _, off, duration in entries)
        starts = [(sel, t) for sel in (0, 1) for t, _ in window(events[f'in{sel}'])]
        ends = [(sel, t, rc) for sel in (0, 1) for t, rc in window(events[f'out{sel}'])]
        if len(starts) != 1 or len(ends) != 1:
            continue
        sel, start = starts[0]
        kind, end, rc = ends[0]
        if kind == sel and rc == 0 and last <= start <= end:
            yield dict(press=press, selector=sel, before_gate=gate, effects_span=last - gate,
                       after_gate=start - last, save=end - start, total=end)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--presets', nargs='+', default=['full'])
    parser.add_argument('--source', default=str(ROOT / 'Z_30_0120.bin'))
    parser.add_argument('--state-offset', type=lambda v: int(v, 0))
    parser.add_argument('--shot-timing', action='store_true', help='Read optional WLT1 single-JPEG trace')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--save-history', type=Path, help='Save last 8 entries to a new JSON file')
    action.add_argument('--summary', type=Path, nargs='+', help='Offline, one power-on and scene per series')
    parser.add_argument('--cold-ms', type=int, default=50, help='Classify load >= this many ms as cold')
    args = parser.parse_args()
    if args.summary:
        try:
            batches = [json.loads(path.read_text(encoding='utf-8'))['entries'] for path in args.summary]
            for row in summarize(batches, args.cold_ms):
                print(row)
        except (KeyError, OSError, TypeError, ValueError) as exc:
            parser.error(str(exc))
        return
    offset = args.state_offset if args.state_offset is not None else state_offset(args.source, args.presets)
    print(f'state_offset {offset} ({offset:#x})')
    import ptp_wpd
    dev = ptp_wpd.Camera()
    count, entries, peer_word = history(dev, offset)
    shots = timeline(dev, offset)
    snapshot = dict(count=count, entries=entries, peer_word=peer_word, timeline=shots)
    if args.shot_timing:
        from z30_extensions.features.photo import shot_timing as st
        addr = menu_base(dev) + offset + st.STATE_BYTES
        try:
            events = st.parse(read(dev, addr, st.TRACE_BYTES))
        except ValueError as error:
            parser.error(str(error))
        captures = list(capture_times(shots, events))
        snapshot.update(events=events, captures=captures)
        print('Full press to successful firmware save return (ms), isolated JPEG shots only')
        for item in captures:
            print(('  {press}  to gate {before_gate} + gate span {effects_span} + '
                   'to save {after_gate} + save{selector} {save} = {total} ms').format(**item))
        if len(captures) < len(shots) or not captures:
            print('Unmatched timeline or missing events. Check raw events and save status in the JSON.')
    if args.save_history:
        with args.save_history.open('x', encoding='utf-8') as file:
            json.dump(snapshot, file, indent=2)
    if not entries:
        print('No photo through the LUT yet')
    for entry in entries:
        print(line(entry))
    if peer_word >> 31:
        print(f'Last photo: the worker task timed out ({peer_word & 0xFFFF} strips done)')
    if (peer_word >> 30) & 1:
        print('Last photo: the hook itself ran on core 1 (same core as the worker)')
    if count > len(entries):
        print(f'({count} photos so far; the last {len(entries)} shown)')
    print(load_line(dev, offset))
    print()
    print('Encode timeline (last 4 shots, oldest first):' if shots else 'No encode timeline yet')
    for text in shot_lines(shots):
        print(text)
    print()
    for text in diag_lines(dev, offset):
        print(text)


if __name__ == '__main__':
    main()
