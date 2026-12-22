# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the DSP mailbox log from a camera running the dsp-log WL.PATCH.

The patch (tools/build_dsp_log.py --card) logs from load (about 3 s after
power-on) into a pool buffer and serves it through PTP 0x9FF7. This tool reads
the live header, then the filled part of every table, and writes the same
packed file the SD module would (research/detect/parse_dsplog.py reads it; its
--png DIR writes the captured frames with the detection boxes). Reading does not
stop the log; read again later for more.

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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30', help='USB WPD device name substring')
    p.add_argument('--chunk', type=lambda s: int(s, 0), default=0x10000)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    from read_trace import read_window
    from z30_extensions.features.research import nor_dump
    from z30_ptp_xfer import PtpIpClient, WpdClient
    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    chunk = min(a.chunk, nor_dump.TRACE_MAX)
    print(f'Reading the DSP log via {client.name}')
    data, (nev, nfull, seen, nframe) = pack(lambda off, n: read_window(client, off, n, chunk) if n else b'')
    a.out.write_bytes(data)
    print(f'Saved {a.out}: {nev} events stored of {seen} seen, {nfull} full records, {nframe} frames '
          f'({len(data)} bytes)')
    print(f'Next: python research/detect/parse_dsplog.py {a.out} --png FRAMES')


if __name__ == '__main__':
    main()
