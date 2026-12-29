# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fixed, read-only Z30 C1.20 display RAM samples via the installed WL diagnostic."""
import argparse
import json
from pathlib import Path
import time

from inspect_camera_usb import device_info


def sample(camera):
    def read(address, size):
        rc, data = camera.run(0x9FF1, (address, size))
        if rc != 0x2001 or not data or len(data) != size:
            raise RuntimeError(f'display diagnostic unavailable ({rc:#x})')
        return data

    start = time.monotonic_ns()
    header = read(0xC1808170, 0x38)
    if int.from_bytes(header[52:56], 'little') != 0xC1D611C8:
        raise RuntimeError('unexpected display workspace')
    index = read(0xC181025D, 1)[0]
    if index >= 3:
        raise RuntimeError(f'unexpected LCD table index {index}')
    upper = int.from_bytes(read(0xC1D877B4 + index*0xEA8 + 0x5B8 + 0x1C, 4), 'little')
    channels = read(0xC1D611C8, 3)
    direct_enabled = int.from_bytes(read(0xC1D613F8, 4), 'little')
    counts = read(0xC1D6169F, 6)
    order = read(0xC1D613C4, 4)
    slots = read(0xC1D5725C, 48)
    pointers = read(0xC1D572C4, 72)
    queue = read(0xC1D5E178, 16)
    queue_fields = [int.from_bytes(queue[i:i+4], 'little') for i in range(0, 16, 4)]
    mode = read(0xC18A6811, 3)
    ring = read(0xC1D578C8, 280)
    ring_slots = [(hex(int.from_bytes(ring[i+16:i+20], 'little')),
                           hex(int.from_bytes(ring[i+20:i+24], 'little')))
                          for i in range(0, 280, 28)]
    end = read(0xC1808170, 44)
    return dict(start_ns=start, duration_us=(time.monotonic_ns()-start)//1000,
                output=header[0], depth=header[1], end=list(end[:2]),
                cursor=[int.from_bytes(block[40:44], 'little') for block in (header, end)],
                lcd_index=index, upper_count=upper, messages=sorted(set(ring_slots)),
                ring=ring_slots, recycle=queue_fields,
                channels=list(channels), pools=list(counts), order=list(order),
                slots=[any(slots[k:k+4]) for k in (0,4,8,36,40,44)],
                direct_enabled=direct_enabled, direct_reference=any(pointers[44:48]),
                descriptors=[any(pointers[k:k+4]) for k in (0,20,32)],
                flags=[int.from_bytes(pointers[k:k+4], 'little') for k in (56,68)],
                cap=mode[0], lv=mode[2])


def classify(row):
    # A multi-request USB snapshot can rule out idle, never grant ownership.
    if 'direct_enabled' not in row or 'direct_reference' not in row:
        return 'missing-direct-path-sample'
    if row['direct_enabled'] or row['direct_reference']:
        return 'direct-path-reserved-or-referenced'
    if (row['upper_count'] or row['pools'][2] or row['pools'][5] or
            any(row['slots'] + row['descriptors'] + row['flags']) or row['recycle'][1]):
        return 'activity-or-stale-reference'
    if (row['output'] or row['depth'] or row['end'] != [0, 0] or
            row['cursor'][0] != row['cursor'][1] or row['channels'][2] != 3):
        return 'unstable-or-other-mode'
    return 'no-reference-observed'


def main():
    from ptp_wpd import Camera
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.samples <= 120:
        parser.error('choose 1..120 samples')
    camera = Camera()
    try:
        rc, data = camera.run(0x1001)
        info = device_info(data) if rc == 0x2001 else {}
        if (info.get('model'), info.get('firmware')) != ('Z 30', 'V1.20'):
            raise RuntimeError('expected Z 30 V1.20')
        out = Path('output', f'gr1-usb-{time.time_ns()}.jsonl')
        out.parent.mkdir(exist_ok=True)
        print(out)
        previous = None
        with out.open('x', encoding='utf8') as log:
            for i in range(args.samples):
                if i:
                    time.sleep(0.125)
                row = sample(camera)
                row['observation'] = classify(row)
                print(json.dumps(row), file=log, flush=True)
                state = {k:v for k,v in row.items() if k not in ('start_ns', 'duration_us', 'cursor', 'ring')}
                if state != previous:
                    print(i, state, flush=True)
                previous = state
    finally:
        camera.device.Close()


if __name__ == '__main__':
    main()
