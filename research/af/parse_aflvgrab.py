# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read a live-view grab (A:\\Z30\\LGnnnnnn.BIN from research/af/modules/af_lvgrab, v46).

Usage: parse_aflvgrab.py LGnnnnnn.BIN [OUTDIR]
Prints the LCD controller register log (+0x110, +0x1200, format, size, Y / UV
bank addresses, pitches, +0x260) and every capture (press, kind, bank,
address, size, read time, pixel sum, zones on screen). With OUTDIR, writes each
capture as an 8-bit greyscale PNG.
"""
import struct, sys, zlib
from pathlib import Path

REG_NAMES = ('0x110', '0x1200', 'fmt', 'size', 'Y0', 'Y1', 'Y2', 'Y3', 'UV0', 'UV1', 'UV2', 'UV3', 'Ypitch', 'UVpitch', '0x260')
KINDS = {1: 'full', 2: 'small', 3: 'bank'}
REGS, CAPS, HDR = 256, 64, 32


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] == b'AFLVGR1\0', d[:8]
    used, nreg, ncap = struct.unpack_from('<3I', d, 8)
    regs = [struct.unpack_from('<16I', d, HDR + 64 * i) for i in range(nreg)]
    caps = []
    for i in range(ncap):
        f = struct.unpack_from('<12I8H', d, HDR + REGS * 64 + 64 * i)
        c = dict(zip(('ms', 'kind', 'press', 'bank', 'y', 'w', 'h', 'pitch', 'us', 'offset', 'bytes', 'sum'), f[:12]))
        c['zones'] = [z for z in f[13:13 + min(f[12], 6)]]
        c['invalidated'] = f[19]          # v47; v46 files have the 7th zone here
        c['pixels'] = d[c['offset']:c['offset'] + c['bytes']] if c['bytes'] else b''
        caps.append(c)
    return dict(used=used, regs=regs, caps=caps)


def png(path, w, h, pix):
    raw = b''.join(b'\0' + pix[r * w:(r + 1) * w] for r in range(h))
    chunk = lambda t, b: struct.pack('>I', len(b)) + t + b + struct.pack('>I', zlib.crc32(t + b) & 0xFFFFFFFF)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def main(path, outdir=None):
    s = load(path)
    print(f"{path}: {s['used']} bytes, {len(s['regs'])} register changes, {len(s['caps'])} captures")
    for r in s['regs']:
        print(f'  {r[0]:7d} ' + ' '.join(f'{n}={v:#x}' for n, v in zip(REG_NAMES, r[1:])))
    for i, c in enumerate(s['caps']):
        print(f"  cap {i:2d} {c['ms']:7d} press {c['press']} {KINDS.get(c['kind'], c['kind']):5s} bank {c['bank']} "
              f"y {c['y']:#010x} {c['w']}x{c['h']} pitch {c['pitch']} {c['us']} us inv {c['invalidated']} sum {c['sum']} zones {c['zones']}")
        if outdir and c['pixels'] and len(c['pixels']) == c['w'] * c['h']:
            Path(outdir).mkdir(parents=True, exist_ok=True)
            png(Path(outdir) / f"cap{i:02d}_p{c['press']}_{KINDS.get(c['kind'])}_b{c['bank']}_{c['ms']}.png", c['w'], c['h'], c['pixels'])


if __name__ == '__main__':
    main(*sys.argv[1:])
