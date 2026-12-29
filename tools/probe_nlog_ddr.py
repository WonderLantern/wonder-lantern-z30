# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20 N-Log trials. Read DDR and capture LV via the remote-diagnostics checkout."""

import argparse
import json
import struct
import sys
import time
import zlib
from pathlib import Path

from PIL import Image
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'build/remote-diagnostics/tools'), str(ROOT / 'build/remote-diagnostics/src')]
from z30_extensions.container import extract_eg
from z30_extensions import card


def words(data):
    return struct.unpack(f'<{len(data) // 4}I', data)


def sample(read, rom, diag, size, patch_range, custom_gamma, clip_high, sparse=False):
    def word(addr):
        return words(read(addr, 4))[0]

    def stock(addr, size):
        start = addr - 0x10020000
        return rom[start : start + size]

    def bounded(addr, low, high, size):
        if addr % 4 or not low <= addr <= high - size:
            raise ValueError(f'Unexpected DDR pointer {addr:#x}')
        return read(addr, size)

    before = words(read(diag, size))
    job = words(read(0xC26F9CF0, 20))
    sb = words(read(0xC2346D18, 44))
    bundle = read(0xC26FDA78, 64)
    ptrs = words(bundle)
    mode = next(
        (name for name, addr in [('nlog', 0x11801130), ('hlg', 0x11801170)] if bundle == stock(addr, 64)), 'unknown'
    )
    if bundle == stock(0x11801130, 52) + stock(0x11801170 + 52, 4) + stock(0x11801130 + 56, 8):
        mode = 'nlog_hlg13'
    if bundle == stock(0x11801130, 36) + stock(0x11801170 + 36, 4) + stock(0x11801130 + 40, 24):
        mode = 'nlog_hlg9'
    reference = stock(ptrs[9], 2460) if mode != 'unknown' else b''
    if custom_gamma is not None:
        expected = bytearray(stock(0x11801130, 64))
        struct.pack_into('<I', expected, 36, custom_gamma)
        if bundle == expected:
            mode = 'nlog_clipped' if clip_high else 'nlog_floor'
            reference = (
                np.clip(np.frombuffer(stock(0x117FB322, 2460), '<u2'), 12288, 16384 if clip_high else 32767)
                .astype('<u2')
                .tobytes()
            )
    params = words(read(0xC236BC28, 72))
    cfg = params[17]
    ea = bounded(cfg, 0xC3B00000, 0xC3C00000, 0xF0)[0xEA:0xED] if cfg else b''
    if sparse and (params[0] == 0 or params[11] == 0):
        return dict(
            before=before,
            after=words(read(diag, size)),
            bundle=mode,
            movie=word(0xC2501718),
            ea_ec=ea.hex(),
            bank=read(0xC2749F58, 8).hex(),
            gamma_matches=[],
            lut_match=None,
            params=[hex(params[0]), hex(params[11])],
        )
    if (params[0], params[11]) != (0xC236C1E4, 0xC236C2E8):
        raise ValueError(f'Unexpected params {params}')
    # One transfer covers both indirections. The camera keeps running during USB reads.
    indirect = words(read(params[0], 0x108))
    base = indirect[0] - 0x798
    if any(ptr != base + 0x798 + i * 412 for i, ptr in enumerate(indirect[:6])) or indirect[-1] != base + 0x1140:
        raise ValueError('Inconsistent driver table pointers')
    if base < patch_range[1] and base + 0x3A05 > patch_range[0]:
        raise ValueError('Driver table overlaps patch')
    gamma = bounded(base + 0x798, 0xC2B00798, 0xC3000000, 0x9A8)
    lut = bounded(indirect[-1], 0xC2B00000, 0xC3000000, 514)
    flags = bounded(base + 0x39E8, 0xC2B00000, 0xC3000000, 29)[1:]
    ctx = bounded(job[4], 0xC3B00000, 0xC3C00000, 12)
    return dict(
        before=before,
        after=words(read(diag, size)),
        bundle=mode,
        movie=word(0xC2501718),
        effective=word(0xC250195C),
        job_base=hex(job[0]),
        ctx8=ctx[8],
        sb35c=hex(sb[0]),
        sb360=hex(sb[1]),
        sb384=sb[10] & 255,
        cfg=hex(cfg),
        ea_ec=ea.hex(),
        bank=read(0xC2749F58, 8).hex(),
        driver_base=hex(base),
        offsets=[hex(p - base) for p in (*indirect[:6], indirect[-1])],
        valid=(flags[:7] + flags[24:28]).hex(),
        gamma_matches=[gamma[i * 412 : i * 412 + 410] == reference[i * 410 : (i + 1) * 410] for i in range(6)]
        if mode != 'unknown'
        else [],
        first=struct.unpack_from('<3H', gamma),
        lut_match=mode != 'unknown' and lut == stock(ptrs[13], 514),
        lut_points=[struct.unpack_from('<H', lut, i * 2)[0] for i in (0, 204, 205, 256)],
    )


def main():
    from ptp_remote_client import RemoteSession

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    source = ROOT / 'Z_30_0120.bin'
    rom = extract_eg(source.read_bytes())
    info = json.loads((args.kit / 'nlog-trial.json').read_text())
    offset = int(info['mipu_nlog_hooks']['diag'], 16) - int(info['link_base'], 16)
    args.output.mkdir(parents=True, exist_ok=False)
    session = RemoteSession(source=str(source))
    try:
        log = session.read_wl_log().strip()
        print(log)
        patch = session.pull_card_file('wl-patch')
        parsed = card.parse(patch)
        fields = card.parse_loader_log(log)['raw']
        base = int(fields['B'], 16)
        if (
            fields['S'] != '01'
            or fields['V'] != '0205'
            or fields['R'] != '6926A9DF'
            or int(fields['F'], 16)
            or int(fields['T'], 16) != len(parsed.tail)
            or int(fields['E'], 16) != len(parsed.edits)
            or parsed.resident_id != 0x6926A9DF
            or not 0xC0000000 <= base <= 0xE0000000 - len(parsed.tail)
            or not 0 <= offset <= len(parsed.tail) - 32
            or patch != (args.kit / 'Z30/WL.PATCH').read_bytes()
        ):
            raise RuntimeError('Check active loader and SD patch')
        diag = base + offset
        tail = card.relocate(parsed.tail, parsed.relocs, base - parsed.link_base)
        if session.read_mem(diag + 32, 96) != tail[offset + 32 : offset + 128]:
            raise RuntimeError('Loaded hook does not match kit')
        if words(session.read_mem(0xC2501718, 4))[0] != 2:
            raise RuntimeError('Movie mode required')
        custom_gamma = None
        if 'gamma_copy' in info['mipu_nlog_hooks']:
            custom_gamma = int(info['mipu_nlog_hooks']['gamma_copy'], 16) - parsed.link_base + base
        with (args.output / 'samples.jsonl').open('x') as out:
            print(json.dumps(dict(log=log, crc=hex(zlib.crc32(patch)), mode=info['mode'])), file=out)
            for i in range(8):
                row = sample(
                    session.read_mem,
                    rom,
                    diag,
                    32 if info['mode'] == 'v10' else 24,
                    (base, base + len(parsed.tail)),
                    custom_gamma,
                    info['mode'] in ('v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21'),
                    sparse=info['mode'] == 'v17',
                )
                if 'trace' in info['mipu_nlog_hooks']:
                    addr = int(info['mipu_nlog_hooks']['trace'], 16) - parsed.link_base + base
                    if not base <= addr <= base + len(parsed.tail) - 2576:
                        raise ValueError('Trace outside patch')
                    raw = session.read_mem(addr, 2576)
                    header = words(raw[:16])
                    entries = list(struct.iter_unpack('<10I', raw[16:]))
                    row['trace_header'] = header
                    row['transfers'] = sorted(
                        e
                        for j, e in enumerate(entries)
                        if max(0, header[0] - 64) < e[0] <= header[0] and (e[0] - 1) % 64 == j
                    )
                    print('trace', header, len(row['transfers']))
                if 'controls' in info['mipu_nlog_hooks']:
                    addr = int(info['mipu_nlog_hooks']['controls'], 16) - parsed.link_base + base
                    if not base <= addr <= base + len(parsed.tail) - 3076:
                        raise ValueError('Control trace outside patch')
                    raw = session.read_mem(addr, 3076)
                    count = words(raw[:4])[0]
                    row['control_count'] = count
                    row['controls'] = sorted(
                        e
                        for j, e in enumerate(struct.iter_unpack('<6I', raw[4:]))
                        if max(0, count - 128) < e[0] <= count and (e[0] - 1) % 128 == j
                    )
                    print('controls', count, len(row['controls']))
                if i >= 2:
                    path = args.output / f'{i}.jpg'
                    session.capture_liveview_shot(path)
                    pixels = np.asarray(Image.open(path).convert('YCbCr'))
                    row['y'] = np.percentile(pixels[:, :, 0], [1, 5, 50, 95, 99]).tolist()
                    row['cbcr'] = pixels.mean(axis=(0, 1))[1:].round(2).tolist()
                print(json.dumps(row), file=out, flush=True)
                print(
                    {k: v for k, v in row.items() if k not in ('transfers', 'controls')}
                    if not i
                    else (
                        i,
                        row['before'],
                        row['bundle'],
                        sum(row['gamma_matches']),
                        row['lut_match'],
                        row['ea_ec'],
                        row.get('y'),
                    )
                )
                time.sleep(0.3)
        if 'init_log' in info['mipu_nlog_hooks']:
            addr = int(info['mipu_nlog_hooks']['init_log'], 16) - parsed.link_base + base
            size = 32 + 9 * 1024
            if not base <= addr <= base + len(parsed.tail) - size:
                raise ValueError('Init log outside patch')
            raw = session.read_mem(addr, size)
            (args.output / 'init_log.bin').write_bytes(raw)
            hdr = words(raw[:32])
            print(
                f'init_log @ {addr:#010x} ({len(raw)} B): '
                f'total={hdr[0]} init={hdr[1]} u0_init={hdr[2]} u1_init={hdr[3]} '
                f'u0_frame={hdr[4]} u1_frame={hdr[5]} '
                f'last_lr={hdr[6]:#010x} last_unit_r2={hdr[7]:#010x}'
            )
    finally:
        session.close()


if __name__ == '__main__':
    main()
