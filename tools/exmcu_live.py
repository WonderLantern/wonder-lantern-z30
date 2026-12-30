# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pull and decode live ExMCU TX/RX traffic over USB (WPD) or Wi-Fi (PTP/IP) via 0x9FF7.

Usage:
  python tools/exmcu_live.py                       # snapshot once over USB
  python tools/exmcu_live.py --watch               # stream new frames live over USB
  python tools/exmcu_live.py --save build/mcu.json # save decoded JSON
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from z30_extensions.features.research import exmcu_trace as et, ptp_xfer as px
from z30_ptp_xfer import WpdClient, PtpIpClient


def read_ring(client):
    buf = bytearray()
    offset = 0
    while offset < et.RING_BYTES:
        want = min(et.RING_BYTES - offset, 0x10000)
        code, part = client.read_data(px.OP_TRACE, (offset, want))
        if code != px.OK:
            raise OSError(f'ReadTrace failed at offset {offset}: {code:#06x}')
        if not part:
            break
        buf.extend(part)
        offset += len(part)
    return et.parse_ring(bytes(buf))


def fmt_rec(r):
    hx = r['payload'].hex(' ')
    trunc = '...' if r['length'] > len(r['payload']) else ''
    return f"#{r['seq']:5d} {r['ms']:8d}ms {r['dir']} CH={r['ch']:02X}({r['ch_name']:<13}) Q{r['queue']} len={r['length']:3d} | {hx}{trunc}"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30')
    p.add_argument('--watch', action='store_true', help='Poll continuously for new ExMCU frames')
    p.add_argument('--interval', type=float, default=0.5)
    p.add_argument('--save', type=Path, help='Save captured records to JSON')
    a = p.parse_args()

    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    seen_seq = 0
    all_recs = []

    try:
        while True:
            hdr, recs = read_ring(client)
            new = [r for r in recs if r['seq'] > seen_seq]
            if not a.watch:
                print(f"Ring: write_seq={hdr['write_seq']}, showing {len(recs)} buffered records:")
            for r in new:
                print(fmt_rec(r))
                seen_seq = r['seq']
                all_recs.append(dict(r, payload=r['payload'].hex()))
            if not a.watch:
                break
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass

    if a.save:
        a.save.parent.mkdir(parents=True, exist_ok=True)
        a.save.write_text(json.dumps(all_recs, indent=2) + '\n', encoding='utf-8')
        print(f'Saved {len(all_recs)} records to {a.save}')


if __name__ == '__main__':
    main()
