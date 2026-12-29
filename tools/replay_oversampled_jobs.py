# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay B2/B3 mode-0 geometry and tile-list sizing offline. No camera I/O."""
import argparse
import json
from pathlib import Path
import struct
from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R4, UC_ARM_REG_R7)

from verify_oversampled_1080p import ROOT, TAIL_RUN, RET_SENTINEL, call, extract_eg, make_uc


def replay(stock, sample, destination, packing, alignment):
    """Use measured scalars, synthetic buffers, zero lens parameters and neutral center."""
    u = make_uc(stock, b'', TAIL_RUN)
    job, params, size, grid, aux = 0xc3000000, 0xc3000130, 0xc3010000, 0xc3100000, 0xc3200000

    def put(addr, *values):
        u.mem_write(addr, struct.pack(f'<{len(values)}I', *values))

    def words(addr, n=1):
        return struct.unpack(f'<{n}I', u.mem_read(addr, 4*n))

    def run(addr, *args):
        result = call(u, addr, args, max_insns=10_000_000)
        assert u.reg_read(UC_ARM_REG_PC) == RET_SENTINEL, hex(addr)
        return result

    record = sample['job']
    # 'enabled' is the historical B2 name. Both values can record.
    flag = record['flag'] if 'flag' in record else record['enabled']
    assert record['mode'] == 0 and flag in (0, 1) and record['extra'] in (0, 1, 2)
    assert record['source'] == sample['source'] and record['destination'] == sample['destination']
    w, h = sample['source']
    put(job+8, 1, 0x100, flag, alignment)
    put(job+0x28, (w-2)*128, (h-2)*128, packing[0] | (packing[1] << 8), 1-flag)
    put(job+0x3c, w, h, *destination, *map(int, sample['margins']))
    put(job+0x4750, size)
    put(job+0x4758, grid, 0, 0, aux)
    base = run(0x10250bec, job)
    assert base == words(size+8)[0]
    run(0x100eefb8, job+12, size+16, size+20)
    cols, rows = words(size+16, 2)
    extra_count = run(0x100ef9ae, h, 128) if record['extra'] == 2 else record['extra']*cols
    requested = base + extra_count*40
    assert run(0x1025127e, job) == 1
    assert run(0x102507ca, job, params) == 1
    extent = [0]

    def high_water(uc, access, address, length, value, user):
        extent[0] = max(extent[0], address+length-grid)

    u.hook_add(UC_HOOK_MEM_WRITE, high_water, begin=grid, end=aux-1)
    assert run(0x10250df6, job, params) == 1
    assert words(job+0x475c, 2) == (cols, rows)
    assert extent[0] <= base == cols*rows*40
    # Type 1 appends one more row after the grid is packed. Run the stock
    # copy and flag adjustment up to the cache operation, with a local memcpy.
    if record['extra'] == 1:
        u.reg_write(UC_ARM_REG_R4, job+0x4758)
        u.reg_write(UC_ARM_REG_R7, size+0x100)
        put(size+0x248, rows)
        u.emu_start(0x100ef8b9, 0x100ef8dc, count=100)
        assert u.reg_read(UC_ARM_REG_PC) == 0x100ef8dc
        dst, src, count = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        assert (dst, src, count) == (grid+base, grid+base-40*cols, 40*cols)
        assert dst+count == grid+requested
        u.mem_write(dst, bytes(u.mem_read(src, count)))
        u.emu_start(0x100ef8e1, 0x100ef92a, count=5000)
        assert u.reg_read(UC_ARM_REG_PC) == 0x100ef92a
        assert words(size+0x248)[0] == rows+1 and extent[0] <= requested
    elif record['extra'] == 2:
        run(0x100eef1a, job)
        # Type 2 writes the first 36 bytes of each 40-byte side record.
        assert extent[0] == requested-4
    scale = words(params+0x438, 2)
    left, right, top, bottom = map(int, sample['margins'])
    active = (w-left-right, h-top-bottom)
    assert words(params+0x3a8, 2) == active
    assert scale == tuple((a << 16)//d for a, d in zip(active, destination))
    if list(destination) == record['destination'] and list(packing) == record['packing_mode']:
        assert requested == record['requested'] and [cols, rows] == record['grid']
        if 'scale_q16' in sample:
            assert list(scale) == sample['scale_q16']
    return dict(source=[w,h], destination=destination, packing=packing, grid=[cols,rows],
                active=active, extra_count=extra_count, requested=requested, scale_q16=scale)


def replay_b3(stock, data):
    for item in data['jobs']:
        if (item['view'] or not item['has_target'] or item['mode'] != 0
                or item['target'] not in ([1920,1080], [3840,2160])):
            continue
        assert item['flag'] == item['request34'] and item['status'] == 1
        job = dict(item, destination=item['target'], packing_mode=item['tile'])
        sample = dict(source=item['source'], destination=item['target'], margins=item['margins'], job=job)
        yield item['kind'], replay(stock, sample, item['target'], item['tile'], item['alignment'])


def compare_b3(stock, data):
    """Hold the B3 UHD source and HD output fixed, vary two independent branches."""
    def recording(kind, size):
        matches = [i for i in data['jobs'] if i['kind'] == kind and i['view'] == 0
                   and i['mode'] == 0 and i['has_target'] and i['target'] == size and i['rate'] == 6]
        if len(matches) != 1:
            raise ValueError(f'Need a unique B3 recording for kind {kind}, rate 6')
        return matches[0]

    hd, uhd = recording(10, [1920,1080]), recording(16, [3840,2160])
    for flag in (0,1):
        for extra in (1,2):
            job = dict(uhd, flag=flag, extra=extra, destination=uhd['target'], packing_mode=uhd['tile'])
            sample = dict(job=job, source=uhd['source'], margins=uhd['margins'], destination=uhd['target'])
            yield flag, extra, replay(stock, sample, hd['target'], hd['tile'], 64*flag)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('--compare', action='store_true', help='B3 only: run four synthetic 4K to HD cases')
    args = parser.parse_args()
    data = json.loads(args.trace.read_text('utf-8'))
    stock = extract_eg((ROOT/'Z_30_0120.bin').read_bytes())
    if 'jobs' in data:
        results = list(replay_b3(stock, data))
        if not results:
            parser.error('No mode 0 recording snapshots')
        for kind, result in results:
            print('kind', kind, result)
        if args.compare:
            for flag, extra, result in compare_b3(stock, data):
                print('synthetic flag', flag, 'extra', extra, result)
        raise SystemExit(0)
    if args.compare:
        parser.error('--compare requires a B3 trace')
    for key in ('output_1920','output_3840'):
        sample = data[key]
        if not sample['hits'] or not sample['job_hits']:
            print(key, 'no matching mode 0 snapshot')
            continue
        job = sample['job']
        print(key, replay(stock, sample, job['destination'], job['packing_mode'], job['alignment']))
    if data['output_3840']['hits'] and data['output_3840']['job_hits']:
        for packing, alignment in (((6,3),64), ((7,7),128), ((6,6),64)):
            print('offline', replay(stock, data['output_3840'], (1920,1080), packing, alignment))
