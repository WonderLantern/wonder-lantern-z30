# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Grab live-view frames from the Z30 over USB with the stock Nikon live-view operations.

Needs a card patch built with `tools/build_card.py ... --ptp-remote-lv`. That patch adds
0x9FF8 SetRemoteMode(mode), which sets the remote flag the stock StartLiveView
(0x9201) checks. Without the flag, 0x9201 answers 0x200F. Uses the inbox Windows WPD
driver (tools/ptp_wpd.py), so no driver change is needed.

  python tools/lv_grab.py on [--mode 1|2]   # flag on (1: flag only, 2: stock enter handler), StartLiveView
  python tools/lv_grab.py grab --out build/lv-grab/lut-on --count 8
  python tools/lv_grab.py off               # EndLiveView, flag off
  python tools/lv_grab.py probe             # one frame, print the header around the JPEG

The camera has been seen to keep serving one stale frame after a while; grab warns
when every frame is the same JPEG, and off + on brings live view back.

grab saves each frame as NNN.jpg (the JPEG inside the GetLiveViewImage data) plus the
raw data as NNN.bin, and the mean of all frames as mean.png. Averaging removes JPEG and
sensor noise when the scene is static (a colour chart).

Whether these frames carry the Photo LUT preview is not yet confirmed: the preview is
laid over the live-view MIPU stage, and the remote live-view JPEG is expected to be
encoded after it. Compare a frame with the LUT preview on and off to check.
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

OP_START, OP_END, OP_IMAGE, OP_REMOTE = 0x9201, 0x9202, 0x9203, 0x9FF8
CODES = {0x2001: 'OK', 0x2005: 'operation not supported (patch without --ptp-remote-lv?)',
         0x200F: 'access denied (remote flag not set or camera refused)', 0x2019: 'device busy',
         0x201D: 'invalid parameter', 0xA004: 'Nikon: invalid status',
         0xA00B: 'Nikon: not in live view'}


def describe(code):
    return f'{code:#06x} {CODES.get(code, "")}'.rstrip()


def jpeg_span(data):
    """(start, end) of the JPEG inside GetLiveViewImage data, or None."""
    start = data.find(b'\xff\xd8\xff')
    if start < 0:
        return None
    end = data.rfind(b'\xff\xd9')
    return (start, end + 2 if end > start else len(data))


def open_camera():
    from ptp_wpd import Camera
    camera = Camera()
    print(f'Opened {camera.name}')
    return camera


def wait_frame(camera, seconds=5.0):
    deadline = time.monotonic() + seconds
    while True:
        code, data = camera.run(OP_IMAGE)
        if code == 0x2001 and data and jpeg_span(data):
            return data
        if time.monotonic() > deadline:
            raise SystemExit(f'GetLiveViewImage: {describe(code)}')
        time.sleep(0.1)


def cmd_on(camera, a):
    code, _ = camera.run(OP_REMOTE, [a.mode], read=False)
    print(f'SetRemoteMode({a.mode}): {describe(code)}')
    if code != 0x2001:
        raise SystemExit(1)
    code, _ = camera.run(OP_START, read=False)
    print(f'StartLiveView: {describe(code)}')
    if code != 0x2001:
        raise SystemExit(1)
    data = wait_frame(camera)
    print(f'First frame: {len(data)} bytes')


def cmd_off(camera, a):
    code, _ = camera.run(OP_END, read=False)
    print(f'EndLiveView: {describe(code)}')
    code, _ = camera.run(OP_REMOTE, [0], read=False)
    print(f'SetRemoteMode(0): {describe(code)}')


def cmd_probe(camera, a):
    data = wait_frame(camera)
    start, end = jpeg_span(data)
    print(f'{len(data)} bytes, JPEG at {start:#x}..{end:#x} ({end - start} bytes), {len(data) - end} after')
    for o in range(0, min(start, 0x200), 16):
        print(f'{o:04x}  {data[o:o + 16].hex(" ")}')


def cmd_grab(camera, a):
    import io
    import numpy as np
    from PIL import Image
    a.out.mkdir(parents=True, exist_ok=True)
    total, size, seen, repeats = None, None, set(), 0
    for i in range(a.count):
        data = wait_frame(camera)
        start, end = jpeg_span(data)
        repeat = data[start:end] in seen
        repeats += repeat
        seen.add(data[start:end])
        (a.out / f'{i:03d}.bin').write_bytes(data)
        (a.out / f'{i:03d}.jpg').write_bytes(data[start:end])
        img = np.asarray(Image.open(io.BytesIO(data[start:end])).convert('RGB'), dtype=np.float64)
        if total is None:
            total, size = np.zeros_like(img), img.shape
        if img.shape != size:
            raise SystemExit(f'Frame {i} is {img.shape}, first was {size}')
        total += img
        print(f'{i:03d}: {len(data)} bytes, {img.shape[1]}x{img.shape[0]}' + (' (same JPEG as before)' if repeat else ''))
        time.sleep(a.interval)
    mean = np.clip(np.round(total / a.count), 0, 255).astype(np.uint8)
    Image.fromarray(mean).save(a.out / 'mean.png')
    print(f'Saved {a.count} frames and mean.png to {a.out}')
    if repeats == a.count - 1 and a.count > 1:
        print('Warning: every frame is the same JPEG; live view has probably stalled. Run off, then on.')


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    on = sub.add_parser('on')
    on.add_argument('--mode', type=int, choices=(1, 2), default=1)
    sub.add_parser('off')
    sub.add_parser('probe')
    grab = sub.add_parser('grab')
    grab.add_argument('--out', type=Path, required=True)
    grab.add_argument('--count', type=int, default=8)
    grab.add_argument('--interval', type=float, default=0.2)
    a = p.parse_args()
    camera = open_camera()
    dict(on=cmd_on, off=cmd_off, probe=cmd_probe, grab=cmd_grab)[a.command](camera, a)


if __name__ == '__main__':
    main()
