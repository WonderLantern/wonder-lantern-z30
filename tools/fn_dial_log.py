# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the fn-dial-log research buffer over USB (tools/build_fn_dial_log.py kits).

Finds the tail base in Z30/WL.LOG, reads the buffer with 0x9FF1 ReadMemory and prints
the setting writes (ring, oldest first) and the Fn function key read sites.

  python tools/fn_dial_log.py build/kit-fn-dial-log                 # print
  python tools/fn_dial_log.py build/kit-fn-dial-log --save a.json   # also keep a snapshot
  python tools/fn_dial_log.py build/kit-fn-dial-log --since a.json  # only what is new since it
"""
import argparse
import json
import re
import struct
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
warnings.filterwarnings('ignore')


def read_memory(client, address, size):
    out = b''
    while len(out) < size:
        resp, data = client.read_data(0x9FF1, (address + len(out), min(4096, size - len(out))))
        if resp != 0x2001 or not data:
            sys.exit(f'ReadMemory {address + len(out):#x} failed: {resp:#06x}')
        out += bytes(data)
    return out[:size]


def snapshot(kit):
    from z30_ptp_xfer import WpdClient
    info = json.loads((Path(kit) / 'fn-dial-log.json').read_text(encoding='utf-8'))
    client = WpdClient('Z 30')
    resp, log = client.read_data(0x9FF6, (0, 0, 4096))   # ReadFile(wl-log, offset, length)
    text = bytes(log).decode('ascii', 'replace') if resp == 0x2001 else ''
    match = re.search(r'B=([0-9A-F]{8})', text)
    if not match:
        sys.exit(f'No tail base in WL.LOG ({resp:#06x}): {text!r}')
    base = int(match.group(1), 16)
    address = base + int(info['buffer'], 16) - int(info['link_base'], 16)
    raw = read_memory(client, address, info['bytes'])
    magic, writes, ring, sites = struct.unpack_from('<4I', raw, 0)
    if magic != 0x314C4446:
        sys.exit(f'No log at {address:#x} (magic {magic:#x}): is the fn-dial-log WL.PATCH loaded?')
    entries = []
    for seq in range(max(0, writes - ring), writes):
        key, value, lr, ms = struct.unpack_from('<4I', raw, info['ring_at'] + (seq % ring) * 16)
        entries.append(dict(seq=seq, kind=key >> 24, probe=(key >> 16) & 0xFF, key=key & 0xFFFF,
                            value=value, caller=lr & ~1, ms=ms))
    rows = []
    for i in range(sites):
        lr, key, value, count, ms = struct.unpack_from('<5I', raw, info['sites_at'] + i * 20)
        if lr:
            rows.append(dict(caller=lr & ~1, key=key, value=value, count=count, ms=ms))
    return dict(probes=info.get('probes', []), address=address, writes=writes, sets=entries, gets=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('kit')
    p.add_argument('--save', type=Path)
    p.add_argument('--since', type=Path)
    a = p.parse_args()
    snap = snapshot(a.kit)
    if a.save:
        a.save.write_text(json.dumps(snap, indent=1) + '\n', encoding='utf-8')
    old = json.loads(a.since.read_text(encoding='utf-8')) if a.since else None
    print(f'buffer {snap["address"]:#x}, {snap["writes"]} setting writes')
    first = old['writes'] if old else 0
    for e in snap['sets']:
        if e['seq'] < first:
            continue
        if e.get('kind') == 2:
            name = snap['probes'][e['probe']] if e['probe'] < len(snap['probes']) else e['probe']
            print(f'  {name:<13} {e["ms"]:>10} r0 {e["value"]:#x} w {e["key"]:#x}  from {e["caller"]:#010x}')
        else:
            print(f'  SET {e["ms"]:>10} key {e["key"]:#06x} = {e["value"]:#x}  from {e["caller"]:#010x}')
    before = {(g['caller'], g['key']): g['count'] for g in (old['gets'] if old else [])}
    print('Fn key reads (caller, key, last value, count, last ms):')
    for g in snap['gets']:
        new = g['count'] - before.get((g['caller'], g['key']), 0)
        if new:
            print(f'  GET {g["caller"]:#010x} key {g["key"]:#06x} = {g["value"]:#x}  x{new}  last {g["ms"]}')


if __name__ == '__main__':
    main()
