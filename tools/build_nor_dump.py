# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build WL.PATCH containing nor_dump: ptp_xfer (0x9FF2..0x9FF6) + NOR read (0x9FF7).

The patch keeps every `ptp_xfer` operation (push/pull whitelisted SD card files
over USB or Wi-Fi) and adds `0x9FF7 ReadTrace(offset, max_len)`, which returns
bytes from the NOR window.  Offset 0 is the 128 KiB boot region (LAPP).

Usage:
  python tools/build_nor_dump.py --source Z_30_0120.bin --resident-dir output/card-banner-v1 --output output/nor-dump
  python tools/z30_ptp_xfer.py push --target wl-patch output/nor-dump/Z30/WL.PATCH
  python tools/read_trace.py --length 0x20000 --out LAPP.BIN
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--base', type=lambda s: int(s, 0), help='Trace window base (default: NOR 0x10000000)')
    p.add_argument('--size', type=lambda s: int(s, 0), help='Trace window size (default: 64 MiB NOR)')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import nor_dump

    resident = card.load_resident(a.resident_dir / 'EG209020.BIN', a.resident_dir / 'EG209020.json')
    patch_path = a.output / 'Z30' / 'WL.PATCH'
    if patch_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {patch_path} (pass --force)')

    kw = {}
    if a.base is not None:
        kw['base'] = a.base
    if a.size is not None:
        kw['size'] = a.size
    eg = extract_eg(a.source.read_bytes())
    patch = nor_dump.build_patch(eg, resident, **kw)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)

    window_base = kw.get('base', nor_dump.NOR_BASE)
    window_size = kw.get('size', nor_dump.NOR_SIZE)
    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, {len(patch.edits)} edits (resident id {resident.identity:#010x})')
    print('  ptp_xfer: 0x9FF2 BeginWrite, 0x9FF3 WriteChunk, 0x9FF4 CommitWrite, '
          '0x9FF5 AbortWrite, 0x9FF6 ReadFile')
    print(f'  0x9FF7 ReadTrace: {window_base:#010x} + offset, up to '
          f'{min(window_size, nor_dump.TRACE_MAX):#x} bytes per call')
    print(f'  boot region: {nor_dump.BOOT_BASE:#010x}..{nor_dump.BOOT_BASE + nor_dump.BOOT_SIZE:#010x} '
          f'({nor_dump.BOOT_SIZE // 1024} KiB) -> python tools/read_trace.py --offset 0 '
          f'--length {nor_dump.BOOT_SIZE:#x} --out LAPP.BIN')


if __name__ == '__main__':
    main()
