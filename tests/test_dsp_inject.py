# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test of the test-picture patch (dsp_inject): the real resident loader loads it, the
host code of research/detect/face/inject_test.py sends pictures and fetches results through the patched PTP
handlers, and the detector's frame, its surroundings and the lists are checked."""
import struct
import sys
import unittest

from tests import test_dsp_log_card as base

ROOT, IMAGE, DETECT, PARAM = base.ROOT, base.IMAGE, base.DETECT, base.PARAM
FACE = ROOT / 'research' / 'detect' / 'face'
AREA = IMAGE                    # the coprocessor's work area
FRAME = IMAGE + 0x40000
SPACE = IMAGE + 0x100220         # the command's workspace, as it lies on the camera
CTX = PARAM + 0x4000
try:
    import numpy as np
    import PIL  # noqa: F401
except ImportError:                                   # pragma: no cover
    np = None


@unittest.skipUnless(np and base.Uc and base.SOURCE.exists() and base.shutil.which('arm-none-eabi-gcc'),
                     'needs numpy, Pillow, unicorn, keystone, arm-none-eabi-gcc and Z_30_0120.bin')
class DspInjectTest(unittest.TestCase):
    boot, run_at, send, reply, publish = (getattr(base.DspLogCardTests, k) for k in ('boot', 'run_at', 'send', 'reply', 'publish'))
    call, trace = base.DspLogCardTests.call, base.DspLogCardTests.trace

    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import dsp_inject
        eg = extract_eg(base.SOURCE.read_bytes())
        cls.resident = card.build_resident(eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}
        cls.patch, cls.features = dsp_inject.build_patch(eg, cls.resident)
        cls.blob = card.pack(cls.patch)
        sys.path.insert(0, str(FACE))
        cls.addClassCleanup(lambda: [sys.path.remove(str(p)) for p in (FACE, FACE.parent) if str(p) in sys.path])
        import candidates
        import inject_test
        cls.it, cls.cd = inject_test, candidates

    def store(self, cam, offset, data):
        """Host -> camera data phase of 0x9FFA; the response code."""
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.research import ptp_xfer as px
        rec = struct.unpack('<7I', cam.uc.mem_read(self.call(cam, px.LOOKUP + cl.ALIAS, r0=px.OP_STORE), 28))
        self.assertEqual((rec[0], rec[1]), (px.OP_STORE, 0))
        cam.uc.mem_write(base.REQ_BUF, struct.pack('<IHHI2I', 16, 1, px.OP_STORE, 1, offset, 0))
        if self.call(cam, rec[4], r1=base.REQ_BUF):
            cam.uc.mem_write(base.DATA_BUF, bytes(data))
            cam.uc.mem_write(base.DATA_HDR, struct.pack('<I', 12 + len(data)))
            self.call(cam, rec[5], r1=base.REQ_BUF)
        return self.responses[-1]

    def ready(self, window=(320, 228)):
        cam = self.boot()
        self.assertTrue(self.log.startswith('WL.PATCH S=01 '), self.log)
        cam.uc.mem_map(AREA + 0x200000, 0x1800000)
        cam.uc.mem_write(0xC18087D0, struct.pack('<I', AREA))
        self.block(cam, window)
        cam.uc.mem_write(PARAM + 0x3000, struct.pack('<2I', 0, 0x205))
        cam.uc.mem_write(CTX, struct.pack('<4I', 1, 0, 0, PARAM + 0x3000))
        cam.uc.mem_write(CTX + 0x1C, struct.pack('<I', 0x39))
        self.host = self.it.Camera(lambda off, n: self.trace(cam, off, n),
                                   lambda off, data: self.assertEqual(self.store(cam, off, data), 0x2001))
        return cam

    @staticmethod
    def block(cam, window, frame=FRAME, stride=384):
        det = [0] * 51
        det[1], det[4], det[6], det[7] = frame + 32 + (256 - window[1]) // 2 * 384, stride, window[1], window[0]
        det[0xC4 // 4], det[0xC8 // 4] = SPACE, 0x28000
        cam.uc.mem_write(DETECT, struct.pack('<51I', *det))

    def frame(self, cam, found=(), spoil=False, raw=(), count=None, refine=True, finished=True, live=None):
        """One detection of the camera on a live frame (0x5A all over); what the coprocessor got to see."""
        cam.uc.mem_write(FRAME - 0x1000, b'\x5A' * (0x18000 + 0x2000))
        if live is not None:
            cam.uc.mem_write(FRAME, live)
        self.now[0] += 33_000
        self.send(cam, 0x9100, DETECT, 0)
        seen = bytes(cam.uc.mem_read(FRAME, 0x18000))
        for at in (FRAME - 0x1000, FRAME + 0x18000):
            self.assertEqual(set(cam.uc.mem_read(at, 0x1000)), {0x5A})
        if spoil:
            cam.uc.mem_write(FRAME, b'\x11' * 0x18000)
        cam.uc.mem_write(SPACE, b'\0' * 0x4000)
        cam.uc.mem_write(SPACE + 0x1B8, struct.pack('<2I', len(raw) if count is None else count, 0x60D00400))
        cam.uc.mem_write(SPACE + 0x1E0, b''.join(struct.pack('<2I', *c) for c in raw))      # ends in 0x400
        self.reply(cam, 0xB100, 0, 0)
        if finished:
            self.reply(cam, 0x1100, 0, 0)
        if refine:                                                           # the next command takes the workspace
            self.send(cam, 0x9140, DETECT, 0)
            cam.uc.mem_write(SPACE, b'\xEE' * 0x4000)
        items = b''.join(struct.pack('<9h', *f[:3], 0, 0, 0, f[3], 0, 0).ljust(0x38, b'\0') for f in found)
        cam.uc.mem_write(CTX + 0x1C4, struct.pack('<I', len(found)) + items)
        self.publish(cam, CTX)
        return seen

    def test_pictures_go_in_and_lists_come_out(self):
        cam, rng = self.ready(), np.random.default_rng(1)
        self.assertEqual(set(self.frame(cam)), {0x5A})                       # no pictures: nothing is touched
        self.assertEqual(self.host.words()[self.it.REPLACED], 0)
        count, hold = 7, 3
        self.host.slots, all_slots = 4, self.host.slots                      # wrap around soon ...
        self.assertGreater(all_slots, 100)
        pool, = struct.unpack('<I', cam.uc.mem_read(self.window(cam), 4))
        code = struct.unpack('<I', cam.uc.mem_read(0xC1832D40, 4))[0] & ~0xFFF
        slots_at = next(a for a in range(code, code + 0x3000, 4)
                        if struct.unpack('<2I', cam.uc.mem_read(a, 8)) == (pool, all_slots))
        cam.uc.mem_write(slots_at + 4, struct.pack('<I', 4))                 # ... on both sides
        pictures = rng.integers(0, 256, (count, 256, 384), np.uint8)
        seen = []

        def camera_works(_):
            done = self.host.words()[self.it.DONE]
            k = len(seen)
            seen.append(self.frame(cam, [(100 + done, 50 + k, 40, 800)] * (k % 3), spoil=k == 5))
        raw, words = self.it.run(self.host, pictures, hold, sleep=camera_works)
        self.assertEqual([seen[i] == pictures[i // hold].tobytes() for i in range(count * hold)], [True] * (count * hold))
        self.assertEqual(raw.shape, (count, hold, 192 + 32 + 8192))
        results = [[self.it.parse(r.tobytes()) for r in f] for f in raw]
        for n, frames in enumerate(results):
            for s, r in enumerate(frames):
                k = n * hold + s
                self.assertEqual((r['state'], r['w'], r['h'], r['flags'], r['mode']), (2, 320, 228, 0x39, 0x205))
                self.assertEqual(r['items'], [(100 + n, 50 + k, 40, 800.0)] * (k % 3))
                self.assertEqual(r['damaged'] > 0, k == 5)
        self.assertEqual([int(words[i]) for i in (self.it.DONE, self.it.REPLACED, self.it.REFUSED, self.it.NO_LIST, self.it.DAMAGED)],
                         [count, count * hold, 0, 0, 1])
        self.assertEqual(set(self.frame(cam)), {0x5A})                       # and the camera is itself again
        kept = self.it.prepare(pictures, [[]] * count, results)[4]
        self.assertEqual(kept, [0, 2, 3, 4, 5, 6])                           # frame 5 is the last of picture 1

    @staticmethod
    def found(score, kind, step, x, y):
        return score | kind << 24, step | x << 12 | y << 22

    def results(self, cam, **kw):
        """The one result of a picture shown for one frame."""
        raw, words = self.it.run(self.host, np.zeros((1, 256, 384), np.uint8), 1, sleep=lambda _: self.frame(cam, **kw))
        return raw[0, 0].tobytes(), words

    def test_all_candidates_come_out(self):
        cam = self.ready()
        few = [self.found(2801, 8, 10, 100, 50), self.found(2802, 8, 10, 100, 50), self.found(1, 8, 24, 300, 208),
               self.found(700, 9, 10, 4, 60)]
        many = [self.found(1000 + i, 8 + i % 20, i % 25, i % 90, i % 2) for i in range(1100)]
        for raw in few, many, []:
            for refine in True, False:
                data, words = self.results(cam, raw=raw, refine=refine)
                head = struct.unpack_from('<8I', data, 192)
                self.assertEqual((head[0], head[1], head[2]), (1, len(raw), 0x60D00400))
                got = [struct.unpack_from('<2I', data, 224 + 8 * i) for i in range(min(len(raw), 1024))]
                self.assertEqual(got, raw[:1024])
                self.assertEqual(words[self.it.NO_RAW], 0)

    def test_no_candidates_without_the_reply_or_a_workspace(self):
        cam = self.ready()
        data, words = self.results(cam, finished=False, raw=[(1, 1)])
        self.assertEqual((struct.unpack_from('<I', data, 192)[0], words[self.it.NO_RAW]), (0, 1))
        cam.uc.mem_write(DETECT + 0xC4, struct.pack('<I', 0x1000))
        data, words = self.results(cam, refine=False)
        self.assertEqual((struct.unpack_from('<I', data, 192)[0], words[self.it.NO_RAW]), (0, 2))
        self.assertEqual(self.it.parse(data[:192])['state'], 2)              # the stock list is there all the same

    @unittest.skipUnless((ROOT / 'build' / 'expeed6' / 'eg.bin').exists(), 'needs build/expeed6/eg.bin')
    def test_candidates_are_read_as_the_program_does(self):
        tables, cam = self.cd.Tables(), self.ready()
        size = int(tables.size[10])
        data, _ = self.results(cam, raw=[self.found(2801, 8, 10, 100, 50), self.found(2802, 8, 10, 100, 50),
                                         self.found(0, 8, 24, 300, 208), self.found(700, 9, 10, 4, 60)])
        rows, count = self.cd.candidates(data, tables)
        self.assertEqual(count, 4)
        self.assertEqual(rows[0, :3].tolist(), [32 + 100 + size / 2, 14 + 50 + size / 2, size])
        self.assertEqual(rows[:, 3].astype(int).tolist(), [9, 10, 0, 5])     # a level starts above its limit
        self.assertEqual(rows[3, 2], size + 2 * 4)                           # grows to the nearest edge, 4 pixels
        self.assertEqual(len(self.cd.merge(rows)), 3)
        self.assertTrue(self.cd.agree(rows, (*rows[0, :3], 900)))
        self.assertFalse(self.cd.agree(rows, (*rows[2, :3], 900)))           # level 0 is not listed by the program
        for bad in (5, 3, 10, 10, 10), (5, 8, 25, 10, 10), (5, 8, 10, 300, 10):
            data, _ = self.results(cam, raw=[self.found(*bad)])
            self.assertIsNone(self.cd.candidates(data, tables)[0])

    def window(self, cam):
        """Address of the {pool, size} words."""
        return int(self.features['dsp_inject']['window'], 16) + self.shift(cam)

    def shift(self, cam):
        from z30_extensions import card
        cell = struct.unpack('<I', cam.uc.mem_read(0xC1832D40, 4))[0]
        return (cell & ~0xFFFF) - card.LINK_BASE

    def test_only_a_known_frame_is_written(self):
        cam = self.ready()
        self.host.write(self.host.first, bytes(range(256)) * 384)
        self.host.put(self.it.SENT, 1)
        bad = [((320, 100), FRAME, 384), ((256, 228), FRAME, 384), ((320, 228), FRAME, 512), ((320, 228), FRAME + 16, 384),
               ((320, 228), AREA - 0x1000, 384), ((320, 228), AREA + 0x1900000 - 0x17000, 384), ((320, 227), FRAME, 384)]
        for n, args in enumerate(bad):
            self.block(cam, *args)
            self.assertEqual(set(self.frame(cam)), {0x5A})
            self.assertEqual(self.host.words()[self.it.REFUSED], n + 1, args)
        self.block(cam, (288, 208))
        self.assertEqual(self.frame(cam), bytes(range(256)) * 384)
        w = self.host.words()
        self.assertEqual((w[self.it.DONE], w[self.it.REPLACED]), (1, 1))

    def test_writes_stay_in_the_buffer(self):
        cam = self.ready()
        size = struct.unpack('<I', cam.uc.mem_read(self.window(cam) + 4, 4))[0]
        self.assertEqual(self.store(cam, size - 4, b'abcd'), 0x2001)
        self.assertEqual(self.trace(cam, size - 4, 4), b'abcd')
        self.assertEqual(self.store(cam, size - 4, b'12345'), 0x201D)
        self.assertEqual(self.store(cam, size, b'1'), 0x201D)
        self.assertEqual(self.store(cam, 0xFFFFFFFC, b'12345678'), 0x201D)
        self.assertEqual(self.trace(cam, size - 4, 4), b'abcd')

    def test_a_camera_that_does_not_detect(self):
        self.ready()
        with self.assertRaises(SystemExit):
            self.it.run(self.host, np.zeros((1, 256, 384), np.uint8), 9)
        raw, _ = self.it.run(self.host, np.zeros((2, 256, 384), np.uint8), 1, patience=0.0)
        self.assertEqual(len(raw), 0)
        with self.assertRaises(SystemExit):                                  # its pictures are still waiting
            self.it.run(self.host, np.zeros((1, 256, 384), np.uint8), 1)


if __name__ == '__main__':
    unittest.main()
