# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read MF07 over USB without power cycling. No files are written to the camera."""

import argparse
from collections import Counter
import csv
from datetime import datetime
from pathlib import Path
import struct

OPCODE, CAP, MAGIC = 0x9FDB, 3072, 0x3730464D
HEAD = struct.Struct('<8I')
ROW = struct.Struct('<32I')
EXT = struct.Struct('<64I')
GRID = struct.Struct('<256I')


def capacity_of(head):
    magic, _, _, _, cap, size, version, _ = HEAD.unpack(head)
    if (magic, cap, size, version) not in (
        (0x3130464D, 8192, 128, 1),
        (0x3230464D, 16384, 128, 2),
        (0x3330464D, 16384, 128, 3),
        (0x3430464D, 8192, 256, 4),
        (0x3530464D, 8192, 256, 5),
        (0x3630464D, CAP, 1024, 6),
        (MAGIC, CAP, 1024, 7),
    ):
        raise ValueError('No supported MF log in memory')
    return cap


def unpack_head(head):
    _, count, _, calls, *_ = HEAD.unpack(head)
    capacity_of(head)
    return count, calls


def capture(camera):
    def read(start, n):
        code, data = camera.run(OPCODE, [start, n])
        if code != 0x2001 or len(data) != (stride * n if n else HEAD.size):
            raise RuntimeError(f'MF read {start}+{n} returned {code:#x}, {len(data)} bytes')
        return data

    stride = 0
    head = read(0, 0)
    count, calls = unpack_head(head)
    stride = HEAD.unpack(head)[5]
    cap = capacity_of(head)
    print(f'MF{HEAD.unpack(head)[6]:02d}: {count} samples, {calls} display calls')
    if head[:4] in (b'MF03', b'MF04', b'MF05', b'MF06', b'MF07'):
        print('Completed overlay draws', HEAD.unpack(head)[7])
    if not count:
        raise ValueError('No samples: use photo live view before connecting USB')
    # Fetch oldest slots first. A sequence at each end rejects torn or overwritten slots.
    start = max(0, count - cap)
    data = bytearray(head)
    while start < count:
        slot = start % cap
        n = min(32768 // stride, 128, cap - slot, count - start)
        data.extend(read(slot, n))
        start += n
    return bytes(data)


def signed(x):
    return x - (1 << 32) if x >= 1 << 31 else x


def decode(blob):
    count, _ = unpack_head(blob[: HEAD.size])
    cap = capacity_of(blob[: HEAD.size])
    layout = GRID if blob[:4] in (b'MF06', b'MF07') else EXT if blob[:4] in (b'MF04', b'MF05') else ROW
    if len(blob) != HEAD.size + min(count, cap) * layout.size:
        raise ValueError('Incomplete MF file')
    for seq, r in enumerate(layout.iter_unpack(blob[HEAD.size :]), max(1, count - cap + 1)):
        if r[0] != seq or r[-1] != seq:
            continue
        v = dict(
            seq=seq,
            ms=r[1],
            mode=r[2] & 255,
            phase=r[2] >> 8 & 255,
            distance=r[2] >> 16,
            half=r[3],
            sample_time=r[4],
            grade=r[5],
            base=signed(r[6]),
            recipe=signed(r[7]),
            correction=signed(r[8]),
            position=signed(r[9]),
            target=signed(r[10]),
            x=r[11] & 65535,
            y=r[11] >> 16,
            D=signed(r[12]),
            index=r[13],
            bank=r[14],
            rank=r[15],
            cx=r[16] & 65535,
            cy=r[16] >> 16,
            point_x=r[17] & 65535 if r[21] else None,
            point_y=r[17] >> 16 if r[21] else None,
            point_D=signed(r[18]) if r[21] else None,
            kind=r[19] if r[21] else None,
            prior_kind=r[20] if r[21] else None,
            slot=r[22] - 1 if r[22] else None,
            torn=r[29],
            busy=r[30] & 3,
            display=r[30] >> 8,
        )
        for i, key in enumerate(('left', 'center', 'right')):
            v[key] = round(r[23 + 2 * i] / 576, 3) if r[22] else None
            v[key + '_light'] = round(r[24 + 2 * i] / 576, 3) if r[22] else None
        if blob[:4] != b'MF01':
            for k in ('position', 'target', 'rank', 'prior_kind', 'left', 'left_light', 'right', 'right_light'):
                del v[k]
            v.update(
                af_seq=r[9] // 2,
                af_ms=r[10],
                af_D=signed(r[15]),
                af_grade=r[20],
                gradient=round(r[23] / 576, 3) if r[22] else None,
                variance=round(r[24] / 576 - (r[26] / 576) ** 2, 3) if r[22] else None,
                clipped=r[27] if r[22] else None,
                fingerprint=r[28] if r[22] else None,
            )
        if blob[:4] in (b'MF03', b'MF04', b'MF05', b'MF06', b'MF07'):
            del v['sample_time']
            v.update(guide=r[4] & 255, bar=(r[4] >> 8) & 15)
        if layout in (EXT, GRID):
            stable = bool(r[36] and r[36] == r[60] and not r[36] & 1)
            called = stable and r[43] in (1, 2)
            ok = called and r[51] == 0
            v.update(
                af_frame=r[31],
                stage_config=r[32],
                ctx_mode=r[33],
                ctx_area=r[34],
                x_live=signed(r[35]),
                stage_seq=r[36] // 2 if stable else None,
                stage_af_seq=r[37] // 2 if stable else None,
                stage_frame=r[38] if stable else None,
                stage_rc=signed(r[39]) if stable else None,
                stage_ms=r[40] if stable else None,
                # MF04 captured O+34 and O+38. Use verdict for the immediate result.
                delayed_state=r[41] if stable and not r[39] else None,
                raw_o38=r[42] if stable and not r[39] else None,
                decision_seen=int(called),
                decision_rc=signed(r[51]) if called else None,
                matched=int(
                    stable
                    and r[9]
                    and not r[29]
                    and r[9] == r[37] == r[61]
                    and r[31] == r[38] == r[62]
                    and r[12] == r[15]
                    and r[5] == r[20]
                ),
                frame_now=r[62],
            )
            for i, k in enumerate(
                ('R', 'native_grade', 'T', 'condition', 'motion_state', 'residual_global', 'x_native'), 44
            ):
                v[k] = signed(r[i]) if called else None
            for i, k in enumerate(('U', 'verdict', 'aux', 'k318', 'k218', 'k21c', 'native_d', 'native_bias'), 52):
                v[k] = signed(r[i]) if ok else None
            if blob[:4] in (b'MF05', b'MF06', b'MF07'):
                v['legacy_guide'] = r[28]
                v.pop('fingerprint', None)
                v['native_state'] = v['delayed_state']
                v['delayed_state'] = v.pop('raw_o38')
                v['adjusted'] = int(called and r[43] == 2)
                v['effective_T'] = 9400 if v['adjusted'] else v['T']
        if layout is GRID:
            valid = bool(
                r[9] and r[9] == r[63] and not r[9] & 1 and not r[29] and r[64] & 1 and r[15] == r[12] and r[20] == r[5]
            )
            v.update(
                grid_ok=int(valid),
                grid_flags=r[64],
                count_a=r[65],
                count_b=r[66],
                grid_a=r[67] if r[64] & 2 else None,
                grid_b=r[68] if r[64] & 2 else None,
                aim_xy=r[72],
                aim_wh=r[73],
                limit_hi=signed(r[74]),
                limit_lo=signed(r[75]),
            )
            for bank, name in enumerate(('a', 'b')):
                for j, key in enumerate(('pitch', 'origin', 'limit')):
                    v[key + '_' + name] = r[76 + 3 * bank + j] if r[64] & 2 else None
            if blob[:4] == b'MF07':
                keys = (
                    'window_calls style_calls green_calls last_style stride_x stride_y bounds_x bounds_y '
                    'packing alternate clip_a0 clip_a1 clip_b0 clip_b1 rect_a0 rect_a1 rect_b0 rect_b1 '
                    'grid_rect_a0 grid_rect_a1 grid_rect_b0 grid_rect_b1 req_n_a req_n_b '
                    'req_a map_a req_b map_b'
                ).split()
                keys += [f'stage_cfg_{j}' for j in range(15)] + ['raw_xy', 'raw_map']
                v.update(window_ok=int(valid and r[83] == 7), recipe_mode=r[71])
                for j, key in enumerate(keys):
                    v[key] = r[134 + j] if v['window_ok'] else None
            points = list(cells(r)) if valid else []
            v['usable_points'] = sum(p['usable'] for p in points)
            v['unselected_usable'] = sum(p['usable'] and not p['selected'] for p in points)
        yield v


def cells(r):
    for bank, n in enumerate(r[65:67]):
        if n > (25 if bank else 50) or r[64] & (4 << bank):
            continue
        for j in range(n):
            idx = 50 * bank + j
            a, d = r[84 + 2 * idx : 86 + 2 * idx]
            flags = a >> 28
            sentinel = r[234 + idx // 4] >> ((idx % 4) * 8)
            x = 65535 if sentinel & 1 else a & 255
            y = 65535 if sentinel & 2 else (a >> 8) & 255
            k, prior, q = (a >> 16) & 15, (a >> 20) & 15, (a >> 24) & 15
            yield dict(
                seq=r[0],
                af_seq=r[9] // 2,
                ms=r[1],
                bank='AB'[bank],
                index=j,
                x=x,
                y=y,
                D=signed(d),
                kind=k,
                prior=prior,
                grade=q,
                flags=flags,
                selected=int(r[13] == j and r[14] == 1 - bank),
                usable=int(not flags and k < 3 and q < 3 and d != 0x7FFFFFFF),
            )


def report(blob, out):
    rows = list(decode(blob))
    if not rows:
        raise ValueError('No complete samples')
    with out.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    if blob[:4] in (b'MF06', b'MF07'):
        valid = {r['seq'] for r in rows if r['grid_ok']}
        points = out.with_suffix('.points.csv')
        with points.open('x', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(
                f, fieldnames='seq af_seq ms bank index x y D kind prior grade flags selected usable'.split()
            )
            writer.writeheader()
            for r in GRID.iter_unpack(blob[HEAD.size :]):
                if r[0] == r[-1] and r[0] in valid:
                    writer.writerows(cells(r))
        print(
            points,
            'stable grids',
            len(valid),
            'A/B sizes',
            Counter((r['count_a'], r['count_b']) for r in rows if r['grid_ok']).most_common(8),
        )
    n = min(unpack_head(blob[: HEAD.size])[0], capacity_of(blob[: HEAD.size]))
    clean = [
        r for r in rows if not r['torn'] and r['kind'] in (0, 1, 2) and r['grade'] in (0, 1, 2) and r['D'] != 0x7FFFFFFF
    ]
    print(
        f'{len(rows)}/{n} complete, {sum(r["center"] is not None for r in rows)} LCD scores, {len(clean)} stable graded rows'
    )
    print('grades', Counter(r['grade'] for r in rows), 'half', Counter(r['half'] for r in rows))
    if blob[:4] in (b'MF04', b'MF05', b'MF06', b'MF07'):
        paired = {r['stage_seq']: r for r in rows if r['matched'] and r['decision_rc'] == 0 and r['stage_rc'] == 0}
        print(
            'Stage config',
            Counter(r['stage_config'] for r in rows),
            'last stage',
            max(r['stage_seq'] or 0 for r in rows),
            'paired',
            len(paired),
            'T',
            Counter(r['T'] for r in paired.values()).most_common(5),
        )
    print(
        'distinct sample times',
        len({r.get('af_seq', r.get('sample_time')) for r in clean}),
        'identity matches',
        sum(r['base'] + r['recipe'] + r['correction'] == r['D'] for r in clean),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        '--input',
        type=Path,
        help='Reprocess a local .mf01, .mf02, .mf03, .mf04, .mf05, .mf06 or .mf07 instead of reading USB',
    )
    ap.add_argument('--output', type=Path, default=Path('build/research'))
    a = ap.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    name = a.output / ('mf-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    if a.input:
        blob = a.input.read_bytes()
    else:
        from ptp_wpd import Camera

        blob = capture(Camera())
        suffix = '.' + blob[:4].decode('ascii').lower()
        with name.with_suffix(suffix).open('xb') as f:
            f.write(blob)
        print(name.with_suffix(suffix))
    report(blob, name.with_suffix('.csv'))
    print(name.with_suffix('.csv'))


if __name__ == '__main__':
    main()
