# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test of the dsp-log WL.PATCH on the resident card loader.

Boots the real resident loader with the real patch, checks that it loads (S=01,
the load-time function started the logger), drives the two patched mailbox
sites through their writable DRAM alias, then reads the log back through the
patched PTP 0x9FF7 handler exactly as tools/read_dsp_log.py does.
"""
import runpy
import shutil
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R4,
                                   UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP)  # noqa: F401  (PC: test_face_fuse.py)
    import keystone  # noqa: F401
except ImportError:
    Uc = None

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
DATA_BUF, DATA_HDR, REQ_BUF, RET_STOP, DATA_CAP = 0xD0E00000, 0xD0DFF000, 0xD0DFE000, 0xD0DFD000, 0x40000
PARAM = 0xC5100000              # a parameter block in main RAM
IMAGE = 0x8B000000              # a buffer in the image DRAM
NODE = 0xC5101000               # reply list node
DETECT = 0xC5102000             # a person detection block


@unittest.skipUnless(Uc and SOURCE.exists() and shutil.which('arm-none-eabi-gcc'),
                     'needs unicorn, keystone, arm-none-eabi-gcc and Z_30_0120.bin')
class DspLogCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import dsp_log
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}
        cls.patch, cls.features = dsp_log.build_patch(cls.eg, cls.resident)
        cls.blob = card.pack(cls.patch)

    def boot(self):
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.research import ptp_xfer as px
        from tests.test_card_loader import Camera, POOL
        files = {'A:\\Z30\\WL.PATCH': self.blob}
        cam = Camera(self.resident.image, self.functions, files)
        cam.uc.mem_map(POOL + 0x400000, 0x1000000)       # room for the logger's 16 MiB
        cam.uc.mem_map(IMAGE, 0x200000)
        self.sent, self.responses, self.now = [], [], [5_000_000]

        def send_data():
            buf, length = cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2)
            self.sent.append(bytes(cam.uc.mem_read(buf, length)))
            return 1

        def respond():
            self.responses.append(cam.r(UC_ARM_REG_R1))
            return 0

        def time_us():
            cam.uc.mem_write(cam.r(UC_ARM_REG_R0), struct.pack('<Q', self.now[0]))
            return 0
        services = {px.CACHE_CLEAN: lambda: 0, px.DATA_BUFFER: lambda: DATA_BUF, px.DATA_CAPACITY: lambda: DATA_CAP,
                    px.DATA_HEADER: lambda: DATA_HDR, px.SEND_DATA: send_data, px.RESPOND: respond,
                    0x101D8300: time_us}
        for addr, fn in services.items():
            cam.services[addr] = fn
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        self.log = files['A:\\Z30\\WL.LOG'].decode()
        return cam

    def run_at(self, cam, start, until, regs):
        for reg, value in regs.items():
            cam.uc.reg_write(reg, value)
        cam.uc.reg_write(UC_ARM_REG_SP, 0xE0010000 - 0x100)
        cam.uc.emu_start(start | 1, until, count=1_000_000)

    def send(self, cam, cmd, p1, p2):
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.modules.dsp_hook import SEND, SEND_RETURN
        self.run_at(cam, SEND + cl.ALIAS, SEND_RETURN, {UC_ARM_REG_R0: cmd, UC_ARM_REG_R1: p1, UC_ARM_REG_R2: p2,
                                                           UC_ARM_REG_LR: RET_STOP | 1})

    def reply(self, cam, w0, w1, w2):
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.modules.dsp_hook import REPLY, REPLY_RETURN
        cam.uc.mem_write(NODE, struct.pack('<4I', 0, w0, w1, 0))
        self.run_at(cam, REPLY + cl.ALIAS, REPLY_RETURN, {UC_ARM_REG_R0: w2, UC_ARM_REG_R4: NODE})

    def publish(self, cam, ctx):
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.modules.dsp_hook import PUBLISH, PUBLISH_RETURN
        self.run_at(cam, PUBLISH + cl.ALIAS, PUBLISH_RETURN, {UC_ARM_REG_R0: ctx, UC_ARM_REG_LR: RET_STOP | 1})

    def call(self, cam, addr, r0=0, r1=0):
        cam.uc.reg_write(UC_ARM_REG_R0, r0); cam.uc.reg_write(UC_ARM_REG_R1, r1)
        cam.uc.reg_write(UC_ARM_REG_SP, 0xE0010000 - 0x100); cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
        cam.uc.emu_start(addr | 1, RET_STOP, count=5_000_000)
        return cam.uc.reg_read(UC_ARM_REG_R0)

    def trace(self, cam, offset, length):
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.research import ptp_xfer as px
        rec = self.call(cam, px.LOOKUP + cl.ALIAS, r0=px.OP_TRACE)
        execute = struct.unpack('<7I', cam.uc.mem_read(rec, 28))[4]
        out = b''
        while len(out) < length:
            want = min(DATA_CAP, length - len(out))
            cam.uc.mem_write(REQ_BUF, struct.pack('<IHHI2I', 20, 1, px.OP_TRACE, 1, offset + len(out), want))
            self.sent.clear()
            self.call(cam, execute, r1=REQ_BUF)
            self.assertEqual(self.responses[-1], px.OK)
            part = b''.join(self.sent)
            if not part:
                break
            out += part
        return out

    def test_loads_logs_and_reads_back_over_ptp(self):
        cam = self.boot()
        self.assertTrue(self.log.startswith('WL.PATCH S=01 '), self.log)   # load-time function returned 1
        from z30_extensions.features.modules.dsp_hook import DSP_CELL
        self.assertNotEqual(struct.unpack('<I', cam.uc.mem_read(DSP_CELL, 4))[0], 0)
        blk = [0] * 32
        blk[1], blk[2], blk[4], blk[8] = 320, 240, IMAGE, IMAGE + 0x100000 - 0x60000000
        cam.uc.mem_write(PARAM, struct.pack('<32I', *blk))
        cam.uc.mem_write(IMAGE, bytes(range(64)))
        cam.uc.mem_write(IMAGE + 0x100000, bytes(range(64, 128)))
        for k in range(20):
            self.now[0] += 33_000
            cam.uc.mem_write(0xC237E3E4, struct.pack('<I', 2 if k >= 10 else 0))
            self.send(cam, 0x9012, PARAM, k)
            self.reply(cam, 0x80009012, 0x77, k)
        # two person detections: the first one keeps its 320 x 216 window as a frame
        det = [0] * 32
        det[1], det[4], det[6], det[7] = IMAGE + 0x20, 384, 216, 320
        cam.uc.mem_write(DETECT, struct.pack('<32I', *det))
        cam.uc.mem_write(IMAGE, bytes((x * 3 + y) & 0xFF for y in range(256) for x in range(384)))
        self.send(cam, 0x9100, DETECT, 0)
        # publish for that frame: ctx at PARAM + 0x4000, mode record at PARAM + 0x3000
        pub_ctx, mode_rec = PARAM + 0x4000, PARAM + 0x3000
        cam.uc.mem_write(mode_rec, struct.pack('<2I', 0, 0x205))
        cam.uc.mem_write(pub_ctx, struct.pack('<4I', 99, 0, 0, mode_rec))
        cam.uc.mem_write(pub_ctx + 0x1C, struct.pack('<I', 0x39))
        cam.uc.mem_write(pub_ctx + 0x1C4, struct.pack('<I', 1))
        cam.uc.mem_write(pub_ctx + 0x1C8, struct.pack('<9h', 192, 120, 64, 0, 0, 0, 850, 2, -1))
        self.now[0] += 4_000
        self.publish(cam, pub_ctx)
        self.send(cam, 0x9100, DETECT, 0)
        reader = runpy.run_path(str(ROOT / 'tools' / 'read_dsp_log.py'), run_name='reader')
        data, (nev, nfull, seen, nframe) = reader['pack'](lambda off, n: self.trace(cam, off, n) if n else b'')
        self.assertEqual((nev, nfull, seen, nframe), (43, 43, 43, 1))
        out = Path(self.id().replace('.', '_') + '.BIN')
        try:
            out.write_bytes(data)
            parse = runpy.run_path(str(ROOT / 'research' / 'detect' / 'parse_dsplog.py'), run_name='parse')
            head, evs, frames = parse['load'](str(out))
        finally:
            out.unlink(missing_ok=True)
        self.assertEqual(sorted(head['keys']), [(0x9012, 20), (0x9100, 2), (0xAD3F0, 1), (0x80009012, 20)])
        self.assertEqual(len(frames), 1)
        self.assertEqual((frames[0]['w'], frames[0]['h'], frames[0]['addr']), (320, 216, IMAGE + 0x20))
        self.assertEqual(frames[0]['pixels'], bytes(((x + 32) * 3 + y) & 0xFF for y in range(216) for x in range(320)))
        pub = frames[0]['publish']
        self.assertIsNotNone(pub)
        self.assertEqual((pub['ctx'], pub['frame_id'], pub['flags'], pub['mode'], pub['count']),
                         (pub_ctx, 99, 0x39, 0x205, 1))
        self.assertEqual((pub['items'][0]['cx'], pub['items'][0]['cy'], pub['items'][0]['size'],
                          pub['items'][0]['score'], pub['items'][0]['idx1'], pub['items'][0]['idx2']),
                         (192, 120, 64, 850, 2, -1))
        cmd = evs[0]
        self.assertEqual((cmd['kind'], cmd['w'], cmd['subjects']), (0, (0x9012, PARAM, 0), 0))
        self.assertEqual([(p['word'], p['window'], p['addr']) for p in cmd['full']['ptrs']],
                         [(4, 'arm', IMAGE), (8, 'data', IMAGE + 0x100000)])
        self.assertEqual(cmd['full']['ptrs'][1]['data'], bytes(range(64, 128)))
        self.assertEqual((evs[1]['kind'], evs[1]['w']), (1, (0x80009012, 0x77, 0)))
        self.assertEqual(evs[-5]['subjects'], 2)

    def test_ring_goes_on_past_its_end(self):
        from z30_extensions import card
        from z30_extensions.features.research import dsp_log
        stock, type(self).blob = self.blob, card.pack(dsp_log.build_patch(
            self.eg, self.resident, dsp_log.logger_blob('-DRING', '-DFRAME_EVERY=1'))[0])
        try:
            cam = self.boot()
        finally:
            type(self).blob = stock
        det = [0] * 32
        det[1], det[4], det[6], det[7] = IMAGE + 0x20, 384, 8, 32
        cam.uc.mem_write(DETECT, struct.pack('<32I', *det))
        ctx = PARAM + 0x4000
        cam.uc.mem_write(ctx, struct.pack('<4I', 1, 0, 0, PARAM + 0x3000))
        reader = runpy.run_path(str(ROOT / 'tools' / 'read_dsp_log.py'), run_name='reader')
        parse = runpy.run_path(str(ROOT / 'research' / 'detect' / 'parse_dsplog.py'), run_name='parse')

        def read(off, n):
            return self.trace(cam, off, n)

        def take(count, first):
            for k in range(first, first + count):
                cam.uc.mem_write(IMAGE, bytes([k & 0xFF]) * (384 * 8))
                cam.uc.mem_write(ctx + 0x1C4, struct.pack('<I', 1))
                cam.uc.mem_write(ctx + 0x1C8, struct.pack('<9h', k, 120, 64, 0, 0, 0, 850, 2, -1))
                self.now[0] += 33_000
                self.send(cam, 0x9100, DETECT, 0)
                self.publish(cam, ctx)

        def content(slots):
            out = []
            for number, data in slots:
                fr = parse['frame_of'](data, 0, w[21], w[22])
                self.assertEqual(set(fr['pixels']), {number & 0xFF})
                self.assertEqual(fr['publish']['items'][0]['cx'], number)
                out.append(number)
            return out
        w = struct.unpack('<24I', read(0, 96))
        cap = w[17]
        self.assertGreater(cap, 90)
        take(5, 0)
        slots, newest = reader['new_frames'](read, -1)
        self.assertEqual((content(slots), newest), ([0, 1, 2, 3], 3))
        take(cap + 5, 5)                              # past the end: only the newest are still there
        slots, newest = reader['new_frames'](read, cap)
        self.assertEqual((content(slots), newest), (list(range(cap + 1, cap + 9)), cap + 8))
        cam.uc.mem_write(IMAGE, bytes(4))
        self.assertEqual(struct.unpack('<I', read(92, 4))[0], cap + 10)

    def test_patch_shape(self):
        from z30_extensions.features.modules import dsp_hook
        names = [e.name for e in self.patch.edits]
        self.assertEqual(names[:3], ['dsp-mailbox-send-hook', 'dsp-mailbox-reply-hook', 'dsp-publish-hook'])
        self.assertEqual(len(self.patch.init), 1)
        self.assertEqual(self.patch.resident_id, self.resident.identity)
        self.assertIn(dsp_hook.SEND, [e.address for e in self.patch.edits])
        self.assertIn(dsp_hook.PUBLISH, [e.address for e in self.patch.edits])


if __name__ == '__main__':
    unittest.main()
