# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Execute the dormant coprocessor mailbox hooks (dsp_hook) against the stock code."""
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                   UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R12,
                                   UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_CPSR)
except ImportError:  # pragma: no cover
    Uc = None

MODULE = 0x30000000
REGS = None if Uc is None else (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP)


def research_features():
    from z30_extensions.build import CARD_FEATURES, resolve_presets
    _, features = resolve_presets('full')
    # the extension root holds 8 rows: the module host is the 9th without nef-menu
    return [f for f in features if f != 'nef-menu' and f not in CARD_FEATURES]


@unittest.skipUnless(FIRMWARE.exists() and Uc, 'needs Z_30_0120.bin and Unicorn')
class DspHookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        cls.stock = extract_eg(FIRMWARE.read_bytes())
        cls.image, cls.report = build(cls.stock, research_features(), module_host=True, dsp_hook=True)

    def machine(self, image, cell):
        from z30_extensions.features.modules.dsp_hook import DSP_CELL
        from z30_extensions.platform.z30_120 import BASE
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, image)
        u.mem_map(0xC1832000, 0x1000)
        u.mem_map(0x20000000, 0x10000)                 # stack, node
        u.mem_map(MODULE, 0x1000)
        u.mem_write(DSP_CELL, struct.pack('<I', cell))
        calls = []

        def module_cb(uc, addr, size, _):
            sp = uc.reg_read(UC_ARM_REG_SP)
            calls.append(tuple(uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)) + (sp % 8,))
            for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R12):
                uc.reg_write(reg, 0x5555)              # AAPCS scratch: the hook must restore
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, module_cb, begin=MODULE, end=MODULE + 1)
        return u, calls

    def run_to(self, u, start, stop):
        stops = []

        def hit(uc, addr, size, _):
            stops.append(addr); uc.emu_stop()
        u.hook_add(UC_HOOK_CODE, hit, begin=stop, end=stop + 1)
        u.emu_start(start | 1, 0, count=200)
        return stops

    def run_send(self, image, cell=0, cmd=0x9012):
        from z30_extensions.features.modules.dsp_hook import SEND, SEND_RETURN
        u, calls = self.machine(image, cell)
        u.reg_write(UC_ARM_REG_R0, cmd); u.reg_write(UC_ARM_REG_R1, 0x20001000); u.reg_write(UC_ARM_REG_R2, 0x22)
        u.reg_write(UC_ARM_REG_R3, 0x33); u.reg_write(UC_ARM_REG_R4, 0x44); u.reg_write(UC_ARM_REG_R5, 0x55)
        u.reg_write(UC_ARM_REG_R6, 0x66); u.reg_write(UC_ARM_REG_LR, 0x10000001); u.reg_write(UC_ARM_REG_SP, 0x20008000)
        stops = self.run_to(u, SEND, SEND_RETURN)
        sp = u.reg_read(UC_ARM_REG_SP)
        frame = struct.unpack('<4I', u.mem_read(sp, 16))           # push {r4,r5,r6,lr}
        nzcv = u.reg_read(UC_ARM_REG_CPSR) >> 28                    # consumed by bpl at the return
        return stops, tuple(u.reg_read(r) for r in REGS), frame, nzcv, calls

    def run_reply(self, image, cell=0):
        from z30_extensions.features.modules.dsp_hook import REPLY, REPLY_RETURN
        u, calls = self.machine(image, cell)
        node = 0x20002000
        u.mem_write(node, struct.pack('<4I', 0, 0x8000900E, 0x11223344, 0))
        u.reg_write(UC_ARM_REG_R0, 0xAABBCCDD); u.reg_write(UC_ARM_REG_R4, node)
        u.reg_write(UC_ARM_REG_R5, 0x2402000C); u.reg_write(UC_ARM_REG_R6, 0x66)
        u.reg_write(UC_ARM_REG_SP, 0x20008000)
        stops = self.run_to(u, REPLY, REPLY_RETURN)
        regs = tuple(u.reg_read(r) for r in REGS)
        return stops, regs, bytes(u.mem_read(node, 16)), calls

    def run_publish(self, image, cell=0, skip1=0):
        from z30_extensions.features.modules.dsp_hook import PUBLISH, PUBLISH_RETURN
        u, calls = self.machine(image, cell)
        ctx = 0x20003000
        u.mem_write(ctx, struct.pack('<2I', 0x1234, skip1))
        u.reg_write(UC_ARM_REG_R0, ctx); u.reg_write(UC_ARM_REG_R1, 0x11); u.reg_write(UC_ARM_REG_R2, 0x22)
        u.reg_write(UC_ARM_REG_R3, 0x33); u.reg_write(UC_ARM_REG_R4, 0x44); u.reg_write(UC_ARM_REG_R5, 0x55)
        u.reg_write(UC_ARM_REG_R6, 0x66); u.reg_write(UC_ARM_REG_LR, 0x10000001); u.reg_write(UC_ARM_REG_SP, 0x20008000)
        stops = self.run_to(u, PUBLISH, PUBLISH_RETURN)
        sp = u.reg_read(UC_ARM_REG_SP)
        frame = struct.unpack('<2I', u.mem_read(sp + 0x38, 8))      # push {r4, lr} before sub sp, #0x38
        return stops, tuple(u.reg_read(r) for r in REGS), frame, calls

    def test_send_dormant_matches_stock(self):
        from z30_extensions.features.modules.dsp_hook import SEND_RETURN
        for cmd in (0x9012, 0x2000):                                # bit 13 clear / set: both bpl outcomes
            stock = self.run_send(self.stock, cmd=cmd)
            self.assertEqual(stock[0], [SEND_RETURN])
            self.assertEqual(self.run_send(self.image, cmd=cmd), stock)
            # stock state at 0x1019E5B8: r4 = cmd, r5 = p2, r6 = p1, r0 = cmd << 18
            self.assertEqual(stock[1][4:7], (cmd, 0x22, 0x20001000))
            self.assertEqual(stock[2], (0x44, 0x55, 0x66, 0x10000001))

    def test_send_armed_calls_module_first(self):
        stock = self.run_send(self.stock)
        stops, regs, frame, nzcv, calls = self.run_send(self.image, MODULE | 1)
        self.assertEqual((stops, regs, frame, nzcv), stock[:4])
        self.assertEqual(calls, [(0x9012, 0x20001000, 0x22, 0, 0)])  # kind 0, 8-byte aligned stack

    def test_reply_dormant_matches_stock(self):
        from z30_extensions.features.modules.dsp_hook import REPLY_RETURN, ACK
        stock = self.run_reply(self.stock)
        self.assertEqual(stock[0], [REPLY_RETURN])
        self.assertEqual(stock[1][:2], (4, ACK))                    # r0 = 4, r1 = ack register
        self.assertEqual(stock[2][12:], struct.pack('<I', 0xAABBCCDD))
        self.assertEqual(self.run_reply(self.image), stock)

    def test_reply_armed_reports_the_three_words(self):
        stock = self.run_reply(self.stock)
        stops, regs, node, calls = self.run_reply(self.image, MODULE | 1)
        self.assertEqual((stops, regs[:2], regs[4:], node), (stock[0], stock[1][:2], stock[1][4:], stock[2]))
        self.assertEqual(calls, [(0x8000900E, 0x11223344, 0xAABBCCDD, 1, 0)])

    def test_publish_dormant_matches_stock(self):
        from z30_extensions.features.modules.dsp_hook import PUBLISH_RETURN
        for skip1 in (0, 1):
            stock = self.run_publish(self.stock, skip1=skip1)
            self.assertEqual(stock[0], [PUBLISH_RETURN])
            self.assertEqual(self.run_publish(self.image, skip1=skip1), stock)
            self.assertEqual(stock[1][1], skip1)
            self.assertEqual(stock[1][4], 0x20003000)
            self.assertEqual(stock[2], (0x44, 0x10000001))

    def test_publish_armed_calls_module_first(self):
        stock = self.run_publish(self.stock)
        stops, regs, frame, calls = self.run_publish(self.image, MODULE | 1)
        self.assertEqual((stops, regs, frame), stock[:3])
        self.assertEqual(calls, [(0x20003000, 0, 0, 2, 0)])         # kind 2, 8-byte aligned stack

    def test_report_and_conflicts(self):
        from z30_extensions.build import build
        from z30_extensions.features.modules.dsp_hook import SEND, REPLY, DSP_CELL
        self.assertIn('dsp-hook', self.report['enabled_features'])
        self.assertEqual(self.report['features']['dsp_hook']['cell'], hex(DSP_CELL))
        names = {e['name'] for e in self.report['edits']} if 'edits' in self.report else None
        if names is not None:
            self.assertTrue({'dsp-mailbox-send-hook', 'dsp-mailbox-reply-hook'} <= names)
        for kwargs in (dict(dsp_hook=True), dict(module_host=True, dsp_hook=True, face_hook=True)):
            with self.assertRaises(ValueError):
                build(self.stock, research_features(), **kwargs)
        self.assertEqual(self.stock[SEND - 0x10020000:SEND - 0x10020000 + 2], bytes.fromhex('70b5'))
        self.assertNotEqual(self.image[REPLY - 0x10020000:REPLY - 0x10020000 + 8],
                            self.stock[REPLY - 0x10020000:REPLY - 0x10020000 + 8])


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs arm-none-eabi-gcc and Unicorn')
class DspLogModuleTest(unittest.TestCase):
    def test_module_logs_follows_pointers_and_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, out = Path(tmp) / 'dsp_log.bin', Path(tmp) / 'DS.BIN'
            subprocess.run(['sh', str(ROOT / 'research' / 'detect' / 'modules' / 'dsp_log' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            emu = runpy.run_path(str(ROOT / 'research' / 'detect' / 'emulate_dsplog.py'), run_name='emu')
            events = emu['main'](str(raw), str(out))
            self.assertEqual(events, emu['EVENTS'])
            parse = runpy.run_path(str(ROOT / 'research' / 'detect' / 'parse_dsplog.py'), run_name='parse')
            head, evs, frames = parse['load'](str(out))
            self.assertEqual((head['nev'], head['events'], head['nfull']), (events, events, emu['FULLS']))
            self.assertEqual((head['prog_region'], head['data_region']), (0x8C000000, 0x8C400000))
            self.assertEqual(sorted(head['keys']), [(0x8010, 1), (0x900E, 1), (0x9012, 30), (0x9014, 200), (0x9100, 61),
                                                    (0x9140, 1), (0x80009012, 30)])
            cmd = evs[0]
            self.assertEqual((cmd['kind'], cmd['w'], cmd['subjects'], cmd['face']), (0, (0x9012, 0xC2400000, 0), 0, 4))
            self.assertEqual(cmd['full']['src'], 0xC2400000)
            self.assertEqual([(p['word'], p['window'], p['addr']) for p in cmd['full']['ptrs']],
                             [(4, 'arm', 0x8B000000), (8, 'data', 0x8B100000)])
            self.assertEqual(cmd['full']['ptrs'][1]['data'], bytes(range(64, 128)))
            reply = evs[1]
            self.assertEqual((reply['kind'], reply['w']), (1, (0x80009012, 0x55, 0)))
            self.assertIsNone(reply['full']['block'])
            self.assertEqual((evs[30]['subjects'], evs[30]['face']), (1, 0x101))
            busy = [e for e in evs if e['w'][0] == 0x9014]
            self.assertEqual([i for i, e in enumerate(busy) if e['full']], list(range(64)) + list(range(64, 200, 16)))
            # one in 30 person detections keeps the 320 x 216 window it reads, with the refine box
            self.assertEqual(len(frames), emu['FRAMES'])
            fr = frames[-1]
            self.assertEqual((fr['cmd'], fr['w'], fr['h'], fr['stride'], fr['addr']), (0x9100, 320, 216, 384, emu['FRAME'] + 0x20))
            self.assertEqual(fr['pixels'], bytes((x + 32 + y) & 0xFF for y in range(216) for x in range(320)))
            self.assertEqual(fr['af_face_box'], [30, 12, 8, 8])
            r = fr['refine']
            self.assertEqual((r['cmd'], r['base'], r['size'], r['x'], r['y']), (0x9140, emu['FRAME'], 82, 168, 26))
            self.assertEqual(parse['refine_box'](fr, max_age_us=10**7), (168 - 32, 26, 82))
            self.assertIsNone(frames[0]['refine']['cmd'] or None)
            with tempfile.TemporaryDirectory() as pngs:
                self.assertEqual(parse['write_pngs'](frames, pngs), emu['FRAMES'])
                self.assertEqual(len(list(Path(pngs).glob('*.png'))), emu['FRAMES'])

if __name__ == '__main__':
    unittest.main()
