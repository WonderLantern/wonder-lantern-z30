# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Parse A:\\Z30\\L1DUMP.BIN and print CPU/MMU registers + Memory/MMIO map.

Also supports comparing the runtime L1 table against the stock boot L1 table at
0x10030000 in Z_30_0120.bin, or inspecting the stock boot L1 table standalone
with --boot-only.

Usage:
  python tools/parse_l1_dump.py L1DUMP.BIN [--firmware Z_30_0120.bin] [--json out.json]
  python tools/parse_l1_dump.py --boot-only --firmware Z_30_0120.bin
"""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

BOOT_L1_VA = 0x10030000
EG_BASE = 0x10020000

ARM_PARTS = {
    0xC05: 'Cortex-A5',
    0xC07: 'Cortex-A7',
    0xC08: 'Cortex-A8',
    0xC09: 'Cortex-A9',
    0xC0F: 'Cortex-A15',
    0xD03: 'Cortex-A53',
}


def _decode_midr(midr):
    impl = (midr >> 24) & 0xFF
    var = (midr >> 20) & 0xF
    part = (midr >> 4) & 0xFFF
    rev = midr & 0xF
    name = ARM_PARTS.get(part, f'part {part:#05x}') if impl == 0x41 else f'impl {impl:#04x} part {part:#05x}'
    return f'{name} r{var}p{rev}'


def _decode_sctlr(sctlr):
    bits = [
        (0, 'M(MMU)'), (1, 'A(Align)'), (2, 'C(DCache)'), (11, 'Z(BP)'),
        (12, 'I(ICache)'), (13, 'V(HighVec)'), (28, 'TRE'), (29, 'AFE'), (30, 'TE'),
    ]
    return ' '.join(f'{name}={1 if (sctlr >> b) & 1 else 0}' for b, name in bits)


def _fmt_size(n):
    if n >= 0x100000 and n % 0x100000 == 0:
        return f'{n // 0x100000} MiB'
    if n >= 0x400 and n % 0x400 == 0:
        return f'{n // 0x400} KiB'
    return f'{n:#x}'


def _is_mmio(mem_type):
    return 'Device' in mem_type or 'Strongly-ordered' in mem_type


def _print_regions(title, regions):
    print(f'\n## {title} ({len(regions)} merged regions)\n')
    print(f'{"VA Range":<23} {"PA Range":<23} {"Size":>8}  {"Kind":<10} {"Dom":>3} {"AP":<12} {"XN":>2} {"S":>1}  {"Memory Type"}')
    print('-' * 116)
    for r in regions:
        va_s = f'{r["va"]:08x}-{r["va_end"] - 1:08x}'
        if r['pa'] is not None and r['pa_end'] is not None:
            pa_s = f'{r["pa"]:08x}-{r["pa_end"] - 1:08x}'
            if r['pa'] != r['va']:
                pa_s += '*'
        elif r['pa'] is not None:
            pa_s = f'{r["pa"]:08x}'
        else:
            pa_s = '-'
        ap_s = r.get('ap_str') or '-'
        dom_s = str(r['domain']) if r['domain'] is not None else '-'
        xn_s = str(r['xn']) if r['xn'] is not None else '-'
        s_s = str(r['s']) if r.get('s') is not None else '-'
        tag = ' [MMIO]' if _is_mmio(r['mem_type']) else ''
        print(f'{va_s:<23} {pa_s:<23} {_fmt_size(r["size"]):>8}  {r["kind"]:<10} {dom_s:>3} {ap_s:<12} {xn_s:>2} {s_s:>1}  {r["mem_type"]}{tag}')


def _boot_l1(firmware_path):
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import l1_dump
    eg = extract_eg(firmware_path.read_bytes())
    raw = struct.unpack_from('<4096I', eg, BOOT_L1_VA - EG_BASE)
    entries = [l1_dump.decode_l1_entry(i, d) for i, d in enumerate(raw)]
    return raw, entries, l1_dump.merge_l1_regions(entries)


def _print_diff(boot_raw, run_raw, tre=False):
    from z30_extensions.features.research import l1_dump
    diffs = []
    for i, (b, r) in enumerate(zip(boot_raw, run_raw)):
        if b != r:
            diffs.append((i, b, r))
    print(f'\n## Runtime vs Stock Boot L1 Diff ({len(diffs)} / 4096 entries changed)\n')
    if not diffs:
        print('(identical)')
        return
    # Group contiguous diff runs with same (r_pa - b_pa) or same descriptor pattern
    groups = []
    for i, b, r in diffs:
        be = l1_dump.decode_l1_entry(i, b, tre=tre)
        re = l1_dump.decode_l1_entry(i, r, tre=tre)
        if groups:
            g = groups[-1]
            if (g['end_idx'] + 1 == i
                    and g['boot_kind'] == be['kind'] and g['run_kind'] == re['kind']
                    and g['boot_type'] == be['mem_type'] and g['run_type'] == re['mem_type']
                    and g['boot_ap'] == be.get('ap_str') and g['run_ap'] == re.get('ap_str')
                    and ((g['run_pa_delta'] is None and re['pa'] is None)
                         or (g['run_pa_delta'] is not None and re['pa'] is not None
                             and re['pa'] - re['va'] == g['run_pa_delta']))):
                g['end_idx'] = i
                continue
        groups.append(dict(
            start_idx=i, end_idx=i,
            boot_kind=be['kind'], run_kind=re['kind'],
            boot_type=be['mem_type'], run_type=re['mem_type'],
            boot_ap=be.get('ap_str'), run_ap=re.get('ap_str'),
            boot_pa0=be['pa'], run_pa0=re['pa'],
            run_pa_delta=(re['pa'] - re['va']) if re['pa'] is not None else None,
        ))
    for g in groups:
        va0, va1 = g['start_idx'] << 20, ((g['end_idx'] + 1) << 20) - 1
        sz = (g['end_idx'] - g['start_idx'] + 1) << 20
        b_pa = f'{g["boot_pa0"]:08x}' if g['boot_pa0'] is not None else '-'
        r_pa = f'{g["run_pa0"]:08x}' if g['run_pa0'] is not None else '-'
        print(f'  VA {va0:08x}-{va1:08x} ({_fmt_size(sz):>7}): '
              f'boot[{g["boot_kind"]} pa={b_pa} {g["boot_ap"] or "-"} {g["boot_type"]}] -> '
              f'run[{g["run_kind"]} pa={r_pa} {g["run_ap"] or "-"} {g["run_type"]}]')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('dump', type=Path, nargs='?', help='Path to L1DUMP.BIN')
    p.add_argument('--firmware', type=Path, help='Path to Z_30_0120.bin (for boot L1 comparison)')
    p.add_argument('--boot-only', action='store_true', help='Inspect stock boot L1 table from --firmware only')
    p.add_argument('--json', type=Path, help='Write parsed result to JSON')
    a = p.parse_args()

    if a.boot_only:
        if not a.firmware:
            p.error('--boot-only requires --firmware')
        raw, entries, regions = _boot_l1(a.firmware)
        _print_regions('Stock Boot L1 Table (0x10030000)', regions)
        mmio = [r for r in regions if _is_mmio(r['mem_type'])]
        _print_regions('MMIO / Device Regions (Boot L1)', mmio)
        if a.json:
            a.json.write_text(json.dumps(dict(boot_regions=regions), indent=2) + '\n', encoding='utf-8')
        return

    if not a.dump:
        p.error('Specify L1DUMP.BIN or --boot-only')

    from z30_extensions.features.research import l1_dump
    parsed = l1_dump.parse_dump(a.dump.read_bytes())
    h = parsed['header']
    print('## CPU & MMU Registers\n')
    print(f'  MIDR       = {h["midr"]:#010x}  ({_decode_midr(h["midr"])})')
    print(f'  MPIDR      = {h["mpidr"]:#010x}  (CPU {h["mpidr"] & 3}, Cluster {(h["mpidr"] >> 8) & 0xF})')
    print(f'  CPSR       = {h["cpsr"]:#010x}  (mode {h["cpsr"] & 0x1F:#04x})')
    print(f'  CTR        = {h["ctr"]:#010x}  (I-line={4 << (h["ctr"] & 0xF)}B, D-line={4 << ((h["ctr"] >> 16) & 0xF)}B)')
    print(f'  ID_MMFR0   = {h["id_mmfr0"]:#010x}')
    print(f'  SCTLR      = {h["sctlr"]:#010x}  ({_decode_sctlr(h["sctlr"])})')
    print(f'  ACTLR      = {h["actlr"]:#010x}')
    print(f'  TTBR0      = {h["ttbr0"]:#010x}  (base {h["ttbr0"] & ~0x3FFF:#010x}, PAR={h["ttbr0_par"]:#010x})')
    print(f'  TTBR1      = {h["ttbr1"]:#010x}')
    print(f'  TTBCR      = {h["ttbcr"]:#010x}')
    print(f'  DACR       = {h["dacr"]:#010x}')
    print(f'  PRRR/NMRR  = {h["prrr"]:#010x} / {h["nmrr"]:#010x}')
    print(f'  VBAR       = {h["vbar"]:#010x}')
    print(f'  CONTEXTIDR = {h["contextidr"]:#010x}')
    cbar_note = '' if (h['flags'] & l1_dump.FLAG_HAS_CBAR) else ' (not read)'
    print(f'  CBAR       = {h["cbar"]:#010x}{cbar_note}')
    print(f'  tail_base  = {h["tail_base"]:#010x}')
    print(f'  L2 tables  = {h["l2_dumped"]} dumped / {h["l2_total"]} total')

    if parsed['regions']:
        _print_regions('Runtime L1 Memory Map', parsed['regions'])
        mmio = [r for r in parsed['regions'] if _is_mmio(r['mem_type'])]
        _print_regions('MMIO / Device Regions (Runtime L1)', mmio)

    if a.firmware and parsed['l1_raw']:
        boot_raw, _, _ = _boot_l1(a.firmware)
        _print_diff(boot_raw, parsed['l1_raw'], tre=bool((h['sctlr'] >> 28) & 1))

    if a.json:
        out = dict(
            header=h,
            regions=parsed['regions'],
            l2_records=[dict(r, entries=list(r['entries'])) for r in parsed['l2_records']],
        )
        a.json.write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
        print(f'\nWrote JSON to {a.json}')


if __name__ == '__main__':
    main()
