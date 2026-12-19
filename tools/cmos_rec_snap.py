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


def main():
    from cmos_live import Live
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding='utf-8'))
    feature = report['features']['cmos_window']
    snap = feature['snapshot']
    live = Live(report)
    page = live.state()
    if page is None:
        raise SystemExit('Page state not allocated: open the menu once after power-on')
    if 'preview' in feature:
        preview = feature['preview']
        names = preview['counters']
        counts = struct.unpack(f'<{len(names)}I', live.read(page + preview['stats_offset'], 4 * len(names)))
        print('Full preview hits', dict(zip(names, counts)))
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
    if 'movie_aspect' in feature:
        offset = feature['movie_aspect']['stats_offset']
        visits, container, scale, changes = struct.unpack('<4I', live.read(page + offset, 16))
        print('Full 4K tkhd', dict(visits=visits, container=container, timescale=scale, corrected=changes))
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
