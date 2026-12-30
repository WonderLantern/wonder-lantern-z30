# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read A3/A4, stock B1/B2/B3 or half-size copy (D0/D0b/D1) traces after stopping video, before power-off.

--pair (D0b, D1) saves the last frame's half-size copy and what is left of the same frame in 4K, brightness only and not
compressed, for compare_oversampled_half.py: do not record or change modes in between. D0's copies are above
0xE0000000, which ReadMemory refuses (camera, 2026-12-24); D0b and D1 move them into the recording frame's buffer."""
import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions.features.research import oversampled_copy
from z30_extensions.features.research.oversampled_1080p import OBSERVE_MAGIC, TRACE_MAGIC


def decode(data, stock=False, legacy=False):
    magic = b"OSB1" if legacy else OBSERVE_MAGIC
    if len(data) != (260 if stock else 132) or data[:4] != (magic if stock else TRACE_MAGIC):
        raise ValueError('Trace mismatch. Check the loaded patch and the build report.')
    result = {}
    labels = ('output_1920', 'output_3840') if stock else ('source_under_3072', 'source_3072_or_wider')
    for offset, label in zip((4, 68), labels):
        row = struct.unpack_from('<16I', data, offset)
        result[label] = dict(hits=row[0])
        if row[0]:
            result[label].update(mode=[row[1] & 255, row[1] >> 8 & 255],
                                 source=row[2:4], destination=row[4:6], active=row[6:8],
                                 margins=[v / 256 for v in row[8:12]], packing=row[12:14],
                                 scale_q16=row[14:], scale=[v / 65536 for v in row[14:]])
        if stock:
            job = struct.unpack_from('<16I', data, offset + 128)
            result[label]['job_hits'] = job[0]
            if job[0]:
                result[label]['job'] = dict(mode=job[1] & 255, enabled=job[2], alignment=job[3],
                    packing_mode=[job[4] & 255, job[4] >> 8 & 255], source=job[5:7], destination=job[7:9],
                    requested=job[9], block_bytes=job[10], grid=job[11:13],
                    grid_bytes=job[11]*job[12]*40, status=job[13], extra=job[14],
                    builder=('0x100ef060', '0x100ef318', '0x100ef6de')[job[15]])
    return result


def same_frame(read, target):
    """(4K, half) brightness of one frame from its buffer: the rows of the 4K picture that the copy did not overwrite."""
    import numpy as np
    route = oversampled_copy
    if target['size'] != [route.WIDTH, route.HEIGHT] or target['pitch'] != [route.WIDTH] * 2:
        raise ValueError(f'The last frame has no half-size copy: {target}')
    base, pitch = int(target['luma'], 16), 3984
    first = -(-(route.CHROMA_AT + route.LUMA // 2) // pitch) + 1 & ~1

    def rows(address, width, stride, count, step=0x10000):
        size = stride * count
        raw = b''.join(read(address + at, min(step, size - at)) for at in range(0, size, step))
        return np.frombuffer(raw, np.uint8).reshape(count, stride)[:, :width]
    full = rows(base + pitch * first, pitch, pitch, 2160 - first)[:, 128:128 + 3840]
    return full, rows(base + route.WIDTH * (first // 2), route.WIDTH, route.WIDTH, route.HEIGHT - first // 2)


def read_trace(report, pair=None):
    from ptp_wpd import Camera
    camera = Camera()

    def read(addr, size):
        code, data = camera.run(0x9ff1, [addr, size])
        if code != 0x2001 or len(data) != size:
            raise OSError(f'Trace read failed, response {code:#x}')
        return data

    cell, = struct.unpack('<I', read(0xc1832d30, 4))
    base = cell & 0xffff0000
    offset = report['trace_offset']
    if not cell & 0x8000 or not 0x80000000 <= base < 0xe0000000:
        raise ValueError('No loaded card patch')
    stock = report['route'] in ('stock-B1', 'stock-B2', 'A4')
    length = 260 if stock else 132
    if report['route'] == 'stock-B3':
        import stock_video_paths
        length = stock_video_paths.SIZE
    half = report['route'] in ('D0', 'D0b', 'D1')
    if half:
        length = oversampled_copy.STATE_BYTES
    if not 0 <= offset <= report['tail_bytes'] - length:
        raise ValueError('Trace outside patch')
    raw = read(base + offset, length)
    if report['route'] == 'stock-B3':
        return stock_video_paths.decode(raw)
    if half:
        result = oversampled_copy.decode(raw)
        if pair:
            import numpy as np
            full, copy = same_frame(read, result['target'])
            np.savez_compressed(pair, full=full, half=copy)
        return result
    return decode(raw, stock, report['route'] == 'stock-B1')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--pair', type=Path, help='D0b, D1: .npz with one frame in 4K and half size')
    args = parser.parse_args()
    text = json.dumps(read_trace(json.loads(args.report.read_text('utf-8')), args.pair), indent=2)
    if args.out:
        args.out.write_text(text + '\n', encoding='utf-8')
    print(text)
