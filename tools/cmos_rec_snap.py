# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the recording snapshots that the cmos-window patch takes after a 4K movie geometry call.

The patch keeps two slots (slot = seq & 1); each holds a header (seq, preset, geometry object
pointer, delay), optional geometry or auxiliary statistics and the register windows listed in the build
report. This tool reads both slots over USB and writes one JSON file per filled slot, in the same
{"values": {address: word}} form as the live register dumps, plus the object bytes.

    python tools/cmos_rec_snap.py --report build/kit-cmos-window22/cmos-window-report.json --out build/research/rec-snap
"""
import argparse
import json
import struct
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def decode_slot(data, slot, latest, feature):
    """An unused runtime slot contains arbitrary heap data. Only accept published sequences."""
    snap = feature['snapshot']
    presets = feature['window']['presets']
    seq, preset, obj, delay = struct.unpack_from('<4I', data)
    if not seq or seq % snap['slots'] != slot or not 0 <= latest - seq < snap['slots']:
        raise ValueError(f'unpublished or stale sequence {seq} (latest {latest})')
    if preset >= len(presets) or not snap['delay'] <= delay <= snap.get('limit', snap['delay']):
        raise ValueError(f'invalid preset {preset} or tick {delay}')
    offset = snap['header']
    obj_bytes = data[offset:offset + snap['object_bytes']]
    offset += snap['object_bytes']
    values = {}
    for base_hex, size in snap['windows']:
        start = int(base_hex, 16)
        for i in range(0, size, 4):
            values[f'{start + i:#010x}'] = struct.unpack_from('<I', data, offset + i)[0]
        offset += size
    if offset != len(data):
        raise ValueError('slot size does not match report')
    width, height = values['0x20069208'], values['0x2006920c']
    isp = values['0x20380048']
    mode = {1400: 'live-view', 4000: 'recording-front-end'}.get(width, 'unknown')
    result = dict(seq=seq, preset=preset, label=presets[preset]['label'], object=f'{obj:#010x}', delay=delay,
                  object_bytes=obj_bytes.hex(), values=values, mode=mode, capture=[width, height],
                  isp=[isp >> 16, isp & 0xffff])
    if 'auxiliary' in feature:
        stats = {}
        for name, pos in [('single', 16), ('pair', 24)]:
            count, heights = struct.unpack_from('<2I', data, pos)
            stats[name] = dict(hits=count, heights=[heights & 0xffff, heights >> 16])
        result['auxiliary'] = stats
        result['bank_sizes'] = [[n & 0xffff, n >> 16] for n in
                                (values[hex(0x20203280 + i * 0x400)] for i in range(4))]
    return result


LCD_QUEUE = 0xC1D8A450  # 102390D4, channel zero


def lcd_queue(data, pool=()):
    """Decode only resident queue entries. Never follow device pointers."""
    capacity = struct.unpack_from('<I', data, 0x1c)[0]
    head, tail = struct.unpack_from('<II', data, 0x80)
    result = dict(enabled=data[0x588], capacity=capacity, head=head, tail=tail,
                  policy=struct.unpack_from('<I', data, 0x594)[0],
                  transition=data[0x5c0], previous_flag=data[0x590])
    # 10239D52 gates 2 -> 3 on mode 1. In mode 2, the worker skips
    # this check and goes straight to the regular consumer.
    result.update(staged_image=bool(struct.unpack_from('<I', data, 0x634)[0]),
                  staged_rect=bool(struct.unpack_from('<I', data, 0x5cc)[0]),
                  flag_valid=bool(struct.unpack_from('<I', data, 0x58c)[0]),
                  auxiliary_state=data[0x598])
    # Only decode the embedded staging copy when both native references
    # point to it. A retained copy can predate the current display frame.
    if (struct.unpack_from('<I', data, 0x634)[0] == LCD_QUEUE + 0x5d0 and
            struct.unpack_from('<I', data, 0x5cc)[0] == LCD_QUEUE + 0x5c2):
        result['staging_copy'] = dict(flag=data[0x602], rect=struct.unpack_from('<4H', data, 0x5c2),
                                      height=struct.unpack_from('<H', data, 0x5e0)[0])
    if not (0 <= head < capacity <= 8 and tail < capacity):
        return result
    slots = {LCD_QUEUE + 0x108 + i * 0x7c: i for i in range(capacity)}
    def describe(index):
        slot = 0x108 + index * 0x7c
        if not struct.unpack_from('<I', data, slot)[0]:
            return dict(index=index, alternate_layout=True)
        height = struct.unpack_from('<H', data, slot + 0x10)[0]
        y, uv = struct.unpack_from('<2I', data, slot + 0x18)
        rect = struct.unpack_from('<4H', data, slot + 0x64)
        return dict(index=index, height=height, rect=rect, flag=data[slot+0x32],
                    pool_slots=[i for i, address in enumerate(pool) if y and address == y],
                    uv_delta=hex((uv-y) & 0xffffffff),
                    preview=struct.unpack_from('<I', data, slot+0x78)[0] == 0x10098f61)
    result['retained'] = [describe(slots[p]) if p in slots else ('other' if p else None)
                          for p in struct.unpack_from('<3I', data, 0x6b4)]
    entries = []
    result['entries'] = entries
    for i in range((tail - head) % capacity):
        index = (head + i) % capacity
        p = struct.unpack_from('<I', data, 0x20 + index * 4)[0]
        entries.append(describe(index) if slots.get(p) == index else dict(index=index, unexpected_slot=True))
    return result


def sample_lcd(live):
    """USB reads are sequential, never an atomic view of display ownership."""
    queue = live.read(LCD_QUEUE, 0x6c0)
    ring = live.read(0xC1885E30 + 0x2c, 8)
    pool = struct.unpack('<12I', live.read(0xC2345AA8, 48))[::2]
    return dict(queue=lcd_queue(queue, pool), cursors=struct.unpack('<2I', ring),
                imenu_state=live.read(0xC1829070, 1)[0], ui_flags=hex(live.word(0xC1820060)),
                display_route=live.read(0xC1808170, 1)[0])


def follow_lcd(live, page, feature, seconds, out):
    """Keep complete lines if the camera disconnects during a switch."""
    imenu = feature.get('frame_size_rows', {}).get('imenu', {})
    preview = feature['preview']
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open('x', encoding='utf-8') as stream:
        start = time.monotonic()
        count = 0
        while time.monotonic() - start < seconds:
            t = time.monotonic()
            sample = sample_lcd(live)
            sample['preset'] = live.word(page + feature['window']['preset_offset'])
            if 'stats_offset' in imenu and not imenu.get('og_read_only'):
                steps, last, builds = struct.unpack('<3I', live.read(page + imenu['stats_offset'], 12))
                sample.update(steps=steps, last_rows=[last >> 8, last & 255] if steps else None, builds=builds)
            if 'pending_offset' in imenu:
                pending, commits = struct.unpack('<2I', live.read(page + imenu['pending_offset'], 8))
                sample.update(pending_row=pending - 1 if pending else None, commits=commits)
            names = preview['counters']
            raw = live.read(page + preview['stats_offset'], len(names) * 4)
            sample['hits'] = dict(zip(names, struct.unpack(f'<{len(names)}I', raw)))
            sample.update(ms=round((t-start)*1000), span_ms=round((time.monotonic()-t)*1000))
            print(json.dumps(sample), file=stream, flush=True)
            count += 1
            time.sleep(max(0, 0.1 - (time.monotonic() - t)))
    print(f'Saved {count} LCD samples to {out}')


def main():
    from cmos_live import Live
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--lcd-seconds', type=int, help='Sample channel 0 and menu state to a new JSONL --out file')
    parser.add_argument('--stats-only', action='store_true',
                        help='Read counters only, without requiring a recording snapshot or output directory')
    args = parser.parse_args()
    if args.lcd_seconds is not None and (args.lcd_seconds <= 0 or args.stats_only or not args.out):
        parser.error('--lcd-seconds needs a positive duration and --out, without --stats-only')
    if not args.stats_only and args.out is None:
        parser.error('--out is required unless --stats-only is used')
    report = json.loads(args.report.read_text(encoding='utf-8'))
    feature = report['features']['cmos_window']
    snap = feature['snapshot']
    live = Live(report)
    page = live.state()
    if page is None:
        raise SystemExit('Page state not allocated: open the menu once after power-on')
    if args.lcd_seconds:
        return follow_lcd(live, page, feature, args.lcd_seconds, args.out)
    if 'playback' in feature:
        offset = feature['playback']['stats_offset']
        visits, w, h, hits = struct.unpack('<I2HI', live.read(page + offset, 12))
        print('Playback metadata', dict(visits=visits, last_input=[w, h], normalized=hits))
        if 'decoder_stats_offset' in feature['playback']:
            offset = feature['playback']['decoder_stats_offset']
            visits, w, h, hits = struct.unpack('<4I', live.read(page + offset, 16))
            print('Decoder headers', dict(visits=visits, last_input=[w, h], normalized=hits))
        if 'scale' in feature['playback']:
            # Z30 C1.20 retains the last movie scaler job and queue. Only
            # report sizes/deltas when their known movie signatures match.
            job = struct.unpack('<14I', live.read(0xc1f59ac0, 56))
            if job[13] == 0x10542af3 and job[6] == 720:
                print('Last playback scaler', dict(source=job[2:4], lcd=job[6:8],
                      uv_delta=hex((job[5] - job[4]) & 0xffffffff)))
            queue = live.read(0xc2908198, 8 * 0x74)
            frames = Counter()
            for pos in range(0, len(queue), 0x74):
                y, uv = struct.unpack_from('<2I', queue, pos + 0x20)
                rect = struct.unpack_from('<4H', queue, pos + 0x6c)
                if y and uv > y and rect[2] == 720:
                    frames[(rect, hex(uv - y))] += 1
            print('Playback LCD slots (rect, UV delta)', dict(frames))
    rows = feature.get('frame_size_rows', {})
    imenu = rows.get('imenu', {})
    if 'stats_offset' in imenu:
        steps, last, builds = struct.unpack('<3I', live.read(page + imenu['stats_offset'], 12))
        stats = dict(builds=builds, steps=steps, last_rows=[last >> 8, last & 255] if steps else None)
        if 'pending_offset' in imenu:
            pending, commits = struct.unpack('<2I', live.read(page + imenu['pending_offset'], 8))
            stats.update(pending_row=pending - 1 if pending else None, commits=commits)
        if 'preview_offset' in imenu:
            seq, old, hits, released = struct.unpack('<4I', live.read(page + imenu['preview_offset'], 16))
            stats.update(previous_sequence=seq, held_preset=old - 1 if old else None,
                         held_lookups=hits, resumed_sequence=released)
        print('Movie i-menu', stats)
        # Z30 C1.20. The native strip latch and the worker flags can be
        # cleared before USB connects. This is a snapshot, not a history.
        active, released, code, pending, size, rate = struct.unpack(
            '<IIB3xIBB', live.read(0xC290EB68, 18))
        print('Movie format notification snapshot', dict(strip_latch=live.word(0xC182DC94),
              active=active, released=released, code=code, pending=pending, size=size, rate=rate))
        print('LCD channel 0', sample_lcd(live))
    icons = rows.get('icon_remap', {})
    if 'live_view' in icons:
        offset = icons['live_view']['stats_offset']
        calls, matches, fill, edge = struct.unpack('<IIHH', live.read(page + offset, 12))
        print('Live-view movie widget', dict(calls=calls, og=matches, fill=hex(fill), outline=hex(edge)))
    remap = icons.get('remap', {})
    if 'log_offset' in remap:
        slots = remap['entries']
        total, *ids = struct.unpack(f'<I{slots}H', live.read(page + remap['log_offset'], 4 + slots * 2))
        stock = {int(k, 16) for k in remap['mapping']}
        og = {int(v, 16) for v in remap['mapping'].values()}
        recent = Counter(ids[i % slots] for i in range(max(0, total - slots), total))
        print('Movie icon lookups', dict(total=total, stock={hex(i): recent[i] for i in recent if i in stock},
              og={hex(i): recent[i] for i in recent if i in og}))
    if 'movie_plan' in feature:
        offset = feature['movie_plan']['stats_offset']
        spi, plans, mode, pitch, height = struct.unpack('<5I', live.read(page + offset, 20))
        print('4K mode switch', dict(spi_rewrites=spi, standby_plans=plans,
              last_mode=mode.to_bytes(4, 'little').hex(), pitch=pitch, height=height))
    if 'preview' in feature:
        preview = feature['preview']
        names = preview['counters']
        counts = struct.unpack(f'<{len(names)}I', live.read(page + preview['stats_offset'], 4 * len(names)))
        print('Full preview hits', dict(zip(names, counts)))
        if 'graph_offset' in preview:
            slots = preview['graph_slots']
            data = live.read(page + preview['graph_offset'], 32 * slots)
            latest, modes = live.mode_records(page)
            drives = {row['index']: row['drive_type'] for row in modes}
            records = [row for i, row in enumerate(struct.iter_unpack('<8I', data))
                       if row[0] and row[0] % slots == i and 0 <= latest - row[0] < slots]
            for seq, count, height, uv, lcd, lcd_uv, other, bad in sorted(records):
                print('Preview graph', dict(seq=seq, drive=drives.get(seq), copies=count,
                      isp_height=height, isp_uv_delta=hex(uv), lcd_active=lcd, lcd_uv_delta=hex(lcd_uv),
                      non_full_height=other, unexpected_plane_delta=bad))
        if 'probes_offset' in preview:
            probes = live.read(page + preview['probes_offset'], 64)
            for i, (stage, key) in enumerate((('body', 'slot_bytes'), ('submit', 'route'))):
                hits, w, h, detail, mode, outputs, x, y, right, bottom, flag = struct.unpack_from(
                    '<I2H3I4HI', probes, 32 * i)
                print(f'Full recording {stage}', dict(hits=hits, size=[w, h], mode=mode.to_bytes(4, 'little').hex(),
                      outputs=outputs, rect=[x, y, right, bottom], flag_46c=flag, **{key: detail}))
    aux = feature.get('auxiliary', {})
    for label, key in (('4K recording auxiliary', 'stats_offset'), ('4K standby auxiliary', 'standby_stats_offset')):
        if key in aux:
            s_hits, s_h, p_hits, p_h = struct.unpack('<4I', live.read(page + aux[key], 16))
            print(label, dict(single_hits=s_hits, single=[s_h & 0xFFFF, s_h >> 16],
                              pair_hits=p_hits, pair=[p_h & 0xFFFF, p_h >> 16]))
    pdaf = feature.get('window', {}).get('pdaf')
    if pdaf:
        flag = live.word(page + pdaf['flag_offset'])
        a, b = struct.unpack('<2I', live.read(page + pdaf['stats_offset'], 8))
        print('Focus-pixel start rewrite', dict(current=flag, packet_0800=a, packet_081d=b))
    movie = feature.get('movie_aspect', {})
    if 'native_stats_offset' in movie:
        hits = struct.unpack('<3I', live.read(page + movie['native_stats_offset'], 12))
        print('Native OG constructor hits', dict(zip(('yuv', 'encoder', 'mux'), hits)))
    elif 'stats_offset' in movie:
        offset = movie['stats_offset']
        visits, container, scale, changes = struct.unpack('<4I', live.read(page + offset, 16))
        print('Full 4K tkhd', dict(visits=visits, container=container, timescale=scale, corrected=changes))
    if args.stats_only:
        return
    buffer, slot_bytes = live.word(page + snap['buffer_pointer_offset']), snap['slot_bytes']
    if not buffer:
        raise SystemExit('No snapshot taken yet: record a 4K clip first')
    # window22..27 store the committed sequence just before the buffer pointer.
    seq_addr = page + snap.get('sequence_offset', snap['buffer_pointer_offset'] - 4)
    latest = live.word(seq_addr)
    print(f'snapshot buffer {buffer:#010x}, last committed sequence {latest}')
    if not latest:
        raise SystemExit('No completed snapshot in this session')
    args.out.mkdir(parents=True, exist_ok=True)
    for slot in range(snap['slots']):
        base = buffer + slot * slot_bytes
        if slot not in {i % snap['slots'] for i in range(max(1, latest - snap['slots'] + 1), latest + 1)}:
            print(f'slot {slot}: never published')
            continue
        data = bytearray()
        while len(data) < slot_bytes:
            length = min(0x100000, slot_bytes - len(data))
            chunk = live.read(base + len(data), length)
            if len(chunk) != length:
                raise OSError(f'short read in slot {slot}: {len(chunk)} of {length}')
            data.extend(chunk)
        try:
            result = decode_slot(data, slot, latest, feature)
        except ValueError as exc:
            print(f'slot {slot}: skipped ({exc})')
            continue
        seq, label = result['seq'], result['label']
        if live.word(base) != seq or live.word(seq_addr) != latest:
            raise SystemExit('Snapshot changed during read. Retry with recording stopped.')
        name = f'seq{seq:03d}-' + ''.join(ch if ch.isalnum() else '-' for ch in label.split(': ')[-1])
        path = args.out / f'{name}.json'
        path.write_text(json.dumps(result, indent=0), encoding='utf-8')
        print(f"slot {slot}: seq {seq}, {label}, {result['mode']}, capture {result['capture']}, "
              f"ISP {result['isp']}, tick {result['delay']} -> {path}")
        if 'auxiliary' in result:
            print(f"  auxiliary {result['auxiliary']}, banks {result['bank_sizes']}")


if __name__ == '__main__':
    main()
