# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""SW0 and JPEG dispatcher probes preserve the stock contract and report isolated shots."""
import io
import json
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from z30_extensions.assembly import assemble, constant, jump
from z30_extensions.features.photo import shot_timing as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import read_lut_times as reader
from read_lut_times import capture_times

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn import arm_const as arm
except ImportError:
    Uc = None


class CaptureTest(unittest.TestCase):
    def test_readmem_to_json(self):
        menu, offset = 0x30000000, 238580
        base = menu + offset
        trace = bytearray(st.TRACE_BYTES)
        struct.pack_into('<I', trace, 0, st.MAGIC)
        for lane, t in [('press', 100), ('in0', 620), ('out0', 700)]:
            struct.pack_into('<III', trace, 4 + st.LANES.index(lane) * st.LANE_BYTES, 1, t, 0)
        timeline = bytearray(reader.et.TL_BYTES)
        struct.pack_into('<4I', timeline, 8, 200, 1, 0, 350)
        blocks = {st.MENU_BLOCK_CELL: struct.pack('<I', menu), base: bytes(reader.STATE_BYTES),
                  base + reader.et.TL_OFFSET: timeline, base + st.STATE_BYTES: trace}

        def run(op, request):
            addr, size = request
            self.assertEqual(op, 0x9FF1)
            self.assertEqual(len(blocks[addr]), size)
            return 0x2001, blocks[addr]

        fake = SimpleNamespace(Camera=lambda: SimpleNamespace(run=run))
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'sample.json'
            args = ['reader', '--state-offset', str(offset), '--shot-timing', '--save-history', str(dest)]
            with (patch.dict(sys.modules, ptp_wpd=fake), patch.object(sys, 'argv', args),
                  patch.object(reader, 'diag_lines', return_value=[]),
                  patch.object(reader, 'load_line', return_value=''), redirect_stdout(io.StringIO())):
                reader.main()
            snapshot = json.loads(dest.read_text())
            self.assertEqual(snapshot['captures'], [dict(press=100, selector=0, before_gate=100,
                                                        effects_span=350, after_gate=70, save=80, total=600)])
            self.assertEqual(snapshot['events']['out0'], [[700, 0]])

    def test_wraparound_and_ambiguity(self):
        shots = [(20, [(0, 0, 0, 20), (2, 0, 50, 10)])]
        events = dict(press=[(0xfffffff0, 0)], in0=[(100, 0)], out0=[(155, 0)], in1=[], out1=[])
        self.assertEqual(list(capture_times(shots, events)), [
            dict(press=0xfffffff0, selector=0, before_gate=36, effects_span=60,
                 after_gate=20, save=55, total=171)])
        self.assertFalse(list(capture_times(shots * 2, events)))
        for change in (dict(out0=[]), dict(out0=[(155, 2)]), dict(in0=[(70, 0)]),
                       dict(in1=[(81, 0)]), dict(out0=[], out1=[(155, 0)])):
            self.assertFalse(list(capture_times(shots, events | change)))
        with self.assertRaises(ValueError):
            st.parse(bytes(st.TRACE_BYTES))


@unittest.skipUnless(Uc, 'needs unicorn')
class TrampolineTest(unittest.TestCase):
    def test_stock_resume_and_trace(self):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        code, data, offset = 0x20000000, 0x30000000, 0x100
        stack = data + 0x8000
        for addr, length in ((0x10000000, 0x400000), (code, 4096), (data, 0x8000),
                             (st.MENU_BLOCK_CELL & ~4095, 4096), (st.MS_CLOCK & ~4095, 4096)):
            u.mem_map(addr, length)

        def put(addr, val):
            u.mem_write(addr, struct.pack('<I', val))

        def get(addr):
            return struct.unpack('<I', u.mem_read(addr, 4))[0]

        def run(site, t, edge=0):
            put(st.MS_CLOCK, t)
            put(data + 0x200c, edge)
            u.reg_write(arm.UC_ARM_REG_SP, stack)
            u.reg_write(arm.UC_ARM_REG_R0, data + 0x2000)
            u.reg_write(arm.UC_ARM_REG_R4, data + 0x3000)
            u.reg_write(arm.UC_ARM_REG_R5, data + 0x4000)
            u.reg_write(arm.UC_ARM_REG_R7, 123)
            u.emu_start(site | 1, site + 12, count=256)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_PC), site + 12)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_LR), site + 13)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_SP), stack)

        for i, (site, expected, source) in enumerate(st.hooks(offset)):
            target = code + 256 * i
            u.mem_write(site, jump(site, target, len(expected)))
            u.mem_write(target, assemble(source, target, 256))
        # SW1 constructor saves its arguments. Save dispatcher returns an
        # injected status and advances the clock by 37 ms.
        u.mem_write(0x101dd502, assemble('strd r1,r2,[r0];bx lr;', 0x101dd502, 32))
        stub = (constant('r3', data + 0x5000) + 'stmia r3!,{r0-r2};ldr r0,[r3];'
                + constant('r3', st.MS_CLOCK) + 'ldr r1,[r3];adds r1,#37;str r1,[r3];bx lr;')
        u.mem_write(st.DISPATCH, assemble(stub, st.DISPATCH, 64))
        trace = data + offset + st.STATE_BYTES
        run(st.SW0, 1, 0x40000000)
        run(st.SAVE[0], 2)
        put(st.MENU_BLOCK_CELL, data)
        run(st.SW0, 3, 0x80000000)
        self.assertEqual(get(trace), 0)
        put(data + 0x3004, 42)
        put(data + 0x4004, 99)
        for i in range(18):
            run(st.SW0, i + 10, 0x40000000)
        self.assertEqual(get(data + 0x3000 - 0x174), 42)
        self.assertEqual(get(data + 0x3004 - 0x174), 99)
        for sel, site in enumerate(st.SAVE):
            put(data + 0x500c, sel * 2)
            run(site, 100 + 100 * sel)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_R0), sel * 2)
            self.assertEqual(struct.unpack('<III', u.mem_read(data + 0x5000, 12)),
                             (sel, 123, data + 0x4030))
        events = st.parse(u.mem_read(trace, st.TRACE_BYTES))
        self.assertEqual([t for t, _ in events['press']], list(range(12, 28)))
        self.assertEqual(events['out0'], [(137, 0)])
        self.assertEqual(events['out1'], [(237, 2)])
        self.assertEqual(events['in1'][0][0], 200)
