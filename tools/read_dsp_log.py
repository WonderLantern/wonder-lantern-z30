# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the DSP mailbox log from a camera running the dsp-log WL.PATCH.

The patch (tools/build_dsp_log.py --card) logs from load (about 3 s after
power-on) into a pool buffer and serves it through PTP 0x9FF7. This tool reads
the live header, then the filled part of every table, and writes the same
packed file the SD module would (research/detect/parse_dsplog.py reads it; its
--png DIR writes the captured frames with the detection boxes). Reading does not
stop the log; read again later for more.

--follow DIR (a patch built with --ring): saves every new frame, with its header and
the stock detections, as DIR/NNNNNN.slot until Ctrl+C. Start it again and it goes on;
frames older than the camera's ring (about 190) are lost, and it says so.

Examples:
  python tools/read_dsp_log.py --out DS-card.BIN                  (USB)
  python tools/read_dsp_log.py --ip 192.168.1.136 --out DS-card.BIN
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

MAGICS = {b'DSPLOG2\0': 16, b'DSPLOG3\0': 24, b'DSPLOG4\0': 24}      # header words; the key table follows
NKEYS = 64


def pack(read):
    """read(offset, length) -> bytes from the pool window.

    Returns (packed file, (nev, nfull, events, nframe))."""
    head = read(0, 24 * 4 + NKEYS * 8)
    words = MAGICS.get(head[:8])
    if words is None:
        raise SystemExit(f'No DSP log in the window (got {head[:8]!r}); is the dsp-log WL.PATCH loaded? '
                         'Check Z30/WL.LOG for S=01')
    hdr = words * 4 + NKEYS * 8
    head = head[:hdr]
    w = list(struct.unpack_from(f'<{words}I', head, 0))
    rec_bytes, nfull, nev, ev_off, full_off, ev_bytes = w[2], w[3], w[4], w[10], w[11], w[14]
    events = read(ev_off, nev * ev_bytes)
    fulls = read(full_off, nfull * rec_bytes)
    frames, nframe = b'', 0
    w[10], w[11] = hdr, hdr + len(events)
    if words >= 24:
        nframe, frame_off, slot = w[15], w[16], w[18]
        frames = read(frame_off, nframe * slot)
        w[16] = hdr + len(events) + len(fulls)
    return struct.pack(f'<{words}I', *w) + head[words * 4:] + events + fulls + frames, (nev, nfull, w[5], nframe)


def new_frames(read, last):
    """Frames numbered above LAST that the camera still holds: ([(number, slot bytes)], newest number
    or None without a ring log). Frame n is in slot n % cap; a slot rewritten while it was read is dropped."""
    w = struct.unpack('<24I', read(0, 96))
    if struct.pack('<2I', *w[:2]) not in MAGICS:
        raise SystemExit('No DSP log in the window; is the dsp-log WL.PATCH loaded? Check Z30/WL.LOG for S=01')
    total, frame_off, cap, slot = w[23], w[16], w[17], w[18]
    if w[15] and not total:
        raise SystemExit('This patch was not built with --ring')
    out = []
    for n in range(max(last + 1, total - cap + 1), total - 1):      # the newest one may still wait for its detections
        at = frame_off + n % cap * slot
        data = read(at, slot)
        again = read(at, 8)
        if data[:8] == again and data[:4] != b'\xff\xff\xff\xff':
            out.append((n, data))
    return out, total - 2


def follow(read, folder, pause=0.5):
    import time
    folder.mkdir(parents=True, exist_ok=True)
    state = folder / 'last.txt'                       # camera time restarts with the camera: so does the count
    last, saved = -1, len(list(folder.glob('*.slot')))
    if state.exists():
        last = int(state.read_text())
    print('Following, Ctrl+C stops', flush=True)
    try:
        while True:
            total = struct.unpack('<I', read(92, 4))[0]
            if total - 2 < last:
                print('\nThe camera was restarted')
                last = -1
            frames, newest = new_frames(read, last)
            for n, data in frames:
                (folder / f'{saved:06d}.slot').write_bytes(data)
                saved += 1
            if frames and last >= 0 and frames[0][0] > last + 1:
                print(f'\n{frames[0][0] - last - 1} frames were lost')
            last = max(last, newest)
            state.write_text(str(last))
            print(f'\r{saved} frames saved', end='', flush=True)
            time.sleep(pause)
    except KeyboardInterrupt:
        print()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30', help='USB WPD device name substring')
    p.add_argument('--chunk', type=lambda s: int(s, 0), default=0x10000)
    p.add_argument('--out', type=Path)
    p.add_argument('--follow', type=Path, metavar='DIR')
    a = p.parse_args()
    if (a.out is None) == (a.follow is None):
        p.error('Give --out FILE or --follow DIR')
    from read_trace import read_window
    from z30_extensions.features.research import nor_dump
    from z30_ptp_xfer import PtpIpClient, WpdClient
    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    chunk = min(a.chunk, nor_dump.TRACE_MAX)
    print(f'Reading the DSP log via {client.name}')
    if a.follow:
        import contextlib
        import io

        def read(off, n):
            with contextlib.redirect_stdout(io.StringIO()):          # no progress line per frame
                return read_window(client, off, n, chunk)
        return follow(read, a.follow)
    data, (nev, nfull, seen, nframe) = pack(lambda off, n: read_window(client, off, n, chunk) if n else b'')
    a.out.write_bytes(data)
    print(f'Saved {a.out}: {nev} events stored of {seen} seen, {nfull} full records, {nframe} frames '
          f'({len(data)} bytes)')
    print(f'Next: python research/detect/parse_dsplog.py {a.out} --png FRAMES')


if __name__ == '__main__':
    main()
