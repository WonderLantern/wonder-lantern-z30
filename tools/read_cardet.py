# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the car detector log from a camera running the cardet WL.PATCH.

The patch (tools/build_cardet.py) records the hook's CPU context, then (30 s after load) runs
the detector on one in 60 stock whole-frame detections and logs timing, boxes and the 160 x 112
input image into a pool buffer served through PTP 0x9FF7. This tool reads the header and the filled slots, writes them to --out, and prints the
report of research/detect/cardet.py log (which recomputes every run from its logged image).
Reading does not stop the log.

Examples:
  python tools/read_cardet.py --out CD.BIN                  (USB)
  python tools/read_cardet.py --out CD.BIN --png cardet-frames
  python tools/read_cardet.py --ip 192.168.1.136 --out CD.BIN
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / 'research' / 'detect'))


def read_log(read):
    """read(offset, length) -> bytes of the window. Returns the header plus the stored slots."""
    import cardet
    head = read(0, 0x40)
    if head[:8] not in cardet.LOG_MAGICS:
        raise SystemExit(f'No cardet log in the window (got {head[:8]!r}); is the cardet WL.PATCH loaded? '
                         'Check Z30/WL.LOG for S=01')
    h = dict(zip(cardet.LOG_HDR, struct.unpack_from('<16I', head, 0)))
    body = read(h['hdr_bytes'], h['nrec'] * h['slot_bytes']) if h['nrec'] else b''
    return head + read(0x40, h['hdr_bytes'] - 0x40) + body if h['hdr_bytes'] > 0x40 else head + body


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30', help='USB WPD device name substring')
    p.add_argument('--chunk', type=lambda s: int(s, 0), default=0x10000)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--model', type=Path, default=ROOT / 'research' / 'detect' / 'car' / 'runs' / 'car_w100' / 'car_int8.bin')
    p.add_argument('--png', type=Path, help='write every logged run as a PNG with its boxes')
    a = p.parse_args()
    from read_trace import read_window
    from z30_extensions.features.research import nor_dump
    from z30_ptp_xfer import PtpIpClient, WpdClient
    import cardet
    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    chunk = min(a.chunk, nor_dump.TRACE_MAX)
    print(f'Reading the cardet log via {client.name}')
    data = read_log(lambda off, n: read_window(client, off, n, chunk) if n else b'')
    a.out.write_bytes(data)
    print(f'Saved {a.out} ({len(data)} bytes)')
    h, recs, bad = cardet.check_log(data, cardet.pack(cardet.read_z30d(a.model)), a.png)
    print(cardet.log_report(h, recs, bad))
    for seq, want, got in bad[:5]:
        print(f'  run {seq}: reference {want} camera {got}')


if __name__ == '__main__':
    main()
