# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise the combined JPEG effects with their actual Thumb stages on a full-width image.

Compare luma claim sizes with the same 64-row LUT rectangles, and report an optional data-cache estimate
from the fused pass's memory trace. Assumes private 32 KiB, 4-way, 64-byte LRU caches,
no hardware prefetch, coherence traffic, timing or background tasks. The par_for stand-in
alternates workers synchronously. Not a prediction of elapsed time on a camera.
Both runs use today's dispatcher. --ref changes the baseline payloads only.
Use --rows 3712 for full-frame parity without instruction counting.
"""

import argparse
import random
import struct
from unittest.mock import patch

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R3

import bench_photo_fx as b
from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import photo_lut as lut, pipeline as pipe

Y, UV, LUT = 0x41000000, 0x43000000, 0x50000000
PIPE, SPLIT, GET = b.CODE + 0x6000, b.CODE + 0x7000, b.CODE + 0x800
TABLE, STATE, LUT_DESC = b.CTX + 0x5000, b.CTX + 0x6000, b.CTX + 0x7000
MODULES = {'skin_soften': 0x1000, 'soft_focus': 0x3000, 'film_grain': 0x5000}


class Cache:
    def __init__(self):
        self.sets = [[[] for _ in range(128)] for _ in range(2)]
        self.who = 0
        self.claims = self.refs = self.fills = self.dirty = 0
        self.active = False

    def claim(self, u, addr, size, data):
        if self.active:
            self.who = u.reg_read(UC_ARM_REG_R3)
            self.claims += 1

    def access(self, u, op, addr, size, value, data):
        if not self.active:
            return
        line = addr >> 6
        ways = self.sets[self.who][line & 127]
        self.refs += 1
        dirty = op == UC_MEM_WRITE
        for i, (tag, written) in enumerate(ways):
            if tag == line:
                if not i and (written or not dirty):
                    return
                ways.pop(i)
                dirty |= written
                break
        else:
            self.fills += 1
            if len(ways) == 4:
                self.dirty += ways.pop()[1]
        ways.insert(0, (line, dirty))

    def traffic(self):
        pending = sum(d for core in self.sets for ways in core for _, d in ways)
        return (self.fills + self.dirty + pending) * 64


def run(modules, rows, style, skin, grade, trace=False, texture=4, count=True, grain=True, data=None):
    """Run the enabled stages in order, skin -> soft focus -> NV16 LUT -> grain."""
    assert b.W == 5568 and rows % 64 == 0 and 64 <= rows <= 3712
    sample = b.photo(min(rows, 256))
    repeat = (rows + 255) // 256
    plane = (sample * repeat)[: rows * b.W]
    rng = random.Random(82)
    chroma = bytes(128 + ((i // 256) % 5) + rng.randrange(texture) for i in range(len(sample)))
    uv = (chroma * repeat)[: len(plane)]
    stages = ['skin_soften'] if skin else []
    if style:
        stages.append('soft_focus')
    if grade:
        stages.append('lut')
    if grain:
        stages.append('film_grain')
    cache = Cache()
    code = bytearray(0x6000)
    entry = assemble(c('r0', b.ARGS) + c('r1', b.CTX) + c('r2', 0x100A619D) + c('r3', PIPE | 1) + 'bx r3;', b.CODE, 64)
    code[: len(entry)] = entry
    hooks = []
    args = {}
    for i, name in enumerate(stages):
        addr = b.CODE + 0x100 + i * 0x80
        hooks.append(addr | 1)
        if name == 'lut':
            src = c('r0', LUT_DESC) + 'movs r1,#0;movs r2,#1;' + c('r3', b.DESC) + c('r12', SPLIT | 1) + 'bx r12;'
        else:
            off = MODULES[name]
            blob = modules[name]
            assert off + len(blob) <= (0x6000 if off == 0x5000 else off + 0x2000)
            code[off : off + len(blob)] = blob
            block = b.CTX + 0x8000 + i * 0x200
            extra = [b.DATA] if name == 'film_grain' else []
            args[block] = [b.ARGS, b.CTX, 0x100A619D, block + 0x40, *extra, b.HELP | 1, PIPE + 5]
            args[block + 0x40] = {'skin_soften': [3], 'soft_focus': [style, 0, 1], 'film_grain': [2, 0, 3]}[name]
            src = c('r0', block) + c('r3', b.CODE + off + 1) + 'bx r3;'
        stub = assemble(src, addr, 128)
        code[addr - b.CODE : addr - b.CODE + len(stub)] = stub
    getter = assemble(c('r0', STATE) + 'bx lr;', GET, 64)
    code[GET - b.CODE : GET - b.CODE + len(getter)] = getter
    handles = []

    def setup(u):
        handles.append(u)
        u.mem_map(UV, (len(uv) + 4095) & ~4095)
        u.mem_write(UV, uv)
        if grade:
            u.mem_map(LUT, lut.D2_PAYLOAD_BYTES)
            # Populate all Y entries for the chroma pairs actually used.
            for cb, cr in sorted(set(zip(chroma[::2], chroma[1::2]))):
                offset = (cr ^ 128) * lut.D2_PLANE_STRIDE + 4 * (cb * 256 + cb // 8)
                u.mem_write(LUT + offset, rng.randbytes(1024))
            args[LUT_DESC] = [Y, UV, b.W, rows, b.W, b.W, LUT, 0, 0, 0, 0, 256]
            src = (
                'b.w plut_split;'
                + lut._split_asm(b.HELP, True, PIPE + 4)
                + lut._blend_asm()
                + lut.kernels_asm()
                + 'plut_draw_popup:bx lr;'
            )
            u.mem_write(SPLIT, assemble(src, SPLIT, 0x9000))
        args[TABLE] = [len(hooks), *hooks, *([0] * (pipe.MAX_HOOKS - len(hooks))), PIPE + 9]
        for addr, values in args.items():
            u.mem_write(addr, struct.pack(f'<{len(values)}I', *values))
        # As in test_photo_pipeline: stand in for alias translation, keeping
        # the real dispatch, stage arguments, offsets and cacheable flag.
        with patch.object(pipe, 'MAIN_ROWS', min(rows, pipe.MAIN_ROWS)):
            src = pipe.pipe_asm(GET, 0, TABLE, b.HELP, chain_stack=False)
        src = src.replace('bl pipe_alias;', 'nop;').replace('cmp r2,#3712;', f'cmp r2,#{rows};')
        src = src.replace('movs r2,#174;', f'movs r2,#{rows // 64 * 3};')
        u.mem_write(PIPE, assemble(src, PIPE, pipe.CODE_BYTES))
        call = b.HELP + bytes(u.mem_read(b.HELP, 512)).index(assemble('blx r4;', b.HELP, 2))
        u.hook_add(UC_HOOK_CODE, cache.claim, None, call, call)

        def start(uc, addr, size, data):
            cache.active = True
            if trace:
                uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, cache.access)

        u.hook_add(UC_HOOK_CODE, start, None, PIPE + 8, PIPE + 8)

    with patch.object(b, 'PLANE', Y):
        out, ins, _ = b.run(
            bytes(code),
            (0, 0, 0, 0),
            plane,
            rows,
            (),
            data=data or b.grain_data(None),
            faces=((250, rows // 16, 128, rows // 8),),
            count=count,
            setup=setup,
        )
    u = handles.pop()
    for addr in args:
        if b.CTX + 0x8000 <= addr < b.CTX + 0x9000 and addr & 0x40:
            assert u.mem_read(addr + 12, 4) == b'\x01\0\0\0', hex(addr)
    result = bytes(u.mem_read(UV, len(uv)))
    if skin:
        assert any(u.mem_read(b.CTX + 0x8040 + 10 * 4, 4))  # ST_CHANGED
    assert out != plane and (result != uv) == grade
    step = pipe.LUMA_CLAIM_ROWS if style and grain else pipe.PIPE_ROWS_TALL
    assert cache.claims == (rows // 64 * 3 if grade else (rows + step - 1) // step)
    return out, result, ins, cache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace', action='store_true')
    parser.add_argument('--ref', help='baseline payload commit, must support rectangles (default: current files)')
    parser.add_argument('--rows', type=int, choices=(64, 128, 256, 512, 3712), default=64)
    parser.add_argument('--texture', type=int, choices=range(1, 65), metavar='1..64', default=4)
    args = parser.parse_args()
    variants = [
        (claim, {name: b.payload(name, ref) for name in MODULES}, b.grain_data(ref))
        for claim, ref in ((2, args.ref), (pipe.LUMA_CLAIM_ROWS, None))
    ]
    for grade, skin, style, grain in (
        (False, False, 1, True),
        (False, True, 1, False),
        (False, True, 0, True),
        (False, True, 1, True),
        (False, True, 2, True),
        (True, True, 1, True),
        (True, True, 2, True),
    ):
        original = None
        for claim, modules, data in variants:
            with patch.object(pipe, 'LUMA_CLAIM_ROWS', claim):
                y, uv, instructions, stats = run(
                    modules,
                    args.rows,
                    style,
                    skin,
                    grade,
                    args.trace,
                    args.texture,
                    count=args.rows < 3712,
                    grain=grain,
                    data=data,
                )
            if original:
                assert original == (y, uv)
            original = y, uv
            metrics = f' instructions={instructions}' if instructions else ''
            if args.trace:
                metrics += f' references={stats.refs} fills={stats.fills} traffic={stats.traffic()}'
            print(f'{grade=} {skin=} {style=} {grain=} {claim=} jobs={stats.claims}{metrics}', flush=True)


if __name__ == '__main__':
    main()
