# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Our face detector beside the stock one (research/detect/modules/face_fuse), end to end in Unicorn: the real
resident loader loads the patch, pictures arrive through the PTP handlers, the network runs as the camera's task would,
and every number must be the one research/detect/face/fusion.py computes."""
import struct
import sys
import unittest

from tests import test_dsp_inject as inject
from tests import test_dsp_log_card as base
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP)

try:
    import numpy as np
    import torch
except ImportError:                                   # pragma: no cover
    np = torch = None

ROOT, FACE, DETECT = base.ROOT, inject.FACE, base.DETECT
SLEEP, TASK_BUILD, TASK_START = 0x1021994A, 0x10219876, 0x10199CD6
DATA = FACE / 'data' / 'inject1', FACE / 'data' / 'results' / 'raw1.npz', FACE / 'runs' / 's384w_long'


@unittest.skipUnless(torch and base.Uc and base.SOURCE.exists() and base.shutil.which('arm-none-eabi-gcc') and
                     (ROOT / 'build' / 'expeed6' / 'eg.bin').exists(),
                     'needs PyTorch, unicorn, keystone, arm-none-eabi-gcc, build/expeed6/eg.bin and Z_30_0120.bin')
class FaceFuseTest(unittest.TestCase):
    Base = inject.DspInjectTest
    send, reply, publish, call, trace = Base.send, Base.reply, Base.publish, Base.call, Base.trace
    ready, store, frame, block = Base.ready, Base.store, Base.frame, staticmethod(Base.block)

    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        cls.eg = extract_eg(base.SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}
        sys.path[:0] = [str(FACE), str(FACE.parent)]
        cls.addClassCleanup(lambda: [sys.path.remove(str(p)) for p in (FACE, FACE.parent) if str(p) in sys.path])
        import fusion
        import inject_test
        cls.fu, cls.it = fusion, inject_test
        cls.tables = fusion.cd.Tables()

    def install(self, qnn, fused, add=False):
        from z30_extensions import card
        from z30_extensions.features.research import dsp_inject
        patch, self.features = dsp_inject.build_patch(self.eg, self.resident, (qnn, fused), add)
        self.blob = card.pack(patch)

    def run_at(self, cam, start, until, regs):
        for reg, value in regs.items():
            cam.uc.reg_write(reg, value)
        cam.uc.reg_write(UC_ARM_REG_SP, 0xE0010000 - 0x100)
        cam.uc.emu_start(start | 1, until, count=20_000_000)
        self.assertEqual(cam.uc.reg_read(base.UC_ARM_REG_PC) & ~1, until & ~1)

    def boot(self):
        """As the injection test's, with the kernel's task calls: the task is run by hand."""
        from tests import test_card_loader
        test, made = self, {}

        class Camera(test_card_loader.Camera):
            def __init__(self, *args):
                super().__init__(*args)

                def build():
                    made.update(task=self.r(UC_ARM_REG_R0), entry=self.r(base.UC_ARM_REG_R1),
                                config=struct.unpack('<8I', self.uc.mem_read(self.r(base.UC_ARM_REG_R2), 32)))
                    self.uc.mem_write(made['task'], struct.pack('<I', 7))
                    return 0

                def start():
                    test.assertEqual(self.r(UC_ARM_REG_R0), made['task'])
                    made['started'] = True
                    return 0
                for addr, fn in {TASK_BUILD: build, TASK_START: start}.items():
                    self.services[addr] = fn
                    self.uc.hook_add(base.UC_HOOK_CODE, self._service, begin=addr, end=addr)
        real, test_card_loader.Camera = test_card_loader.Camera, Camera
        try:
            cam = base.DspLogCardTests.boot(self)
        finally:
            test_card_loader.Camera = real
        self.made = made
        return cam

    def work(self, cam):
        """The task from its start to its first sleep."""
        cam.uc.reg_write(UC_ARM_REG_R0, self.made['task'])
        cam.uc.reg_write(UC_ARM_REG_SP, 0xE0008000)
        cam.uc.reg_write(UC_ARM_REG_LR, base.RET_STOP | 1)
        cam.uc.emu_start(self.made['entry'], SLEEP)
        self.assertEqual(cam.uc.reg_read(base.UC_ARM_REG_PC) & ~1, SLEEP)

    def look(self, cam, found, raw=(), live=None, eyes_for=None):
        """One detection with an eye check: the list as stock's choice of a face sees it, then the published one.
        eyes_for: the entry the coprocessor answers for."""
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.modules.dsp_hook import EYES, EYES_RETURN
        if live is not None:
            cam.uc.mem_write(inject.FRAME, live)
        self.now[0] += 33_000
        self.send(cam, 0x9100, DETECT, 0)
        cam.uc.mem_write(inject.SPACE + 0x1B8, struct.pack('<2I', len(raw), 0x60D00400))
        cam.uc.mem_write(inject.SPACE + 0x1E0, b''.join(struct.pack('<2I', *c) for c in raw))
        self.reply(cam, 0x1100, 0, 0)
        items = b''.join(struct.pack('<9h', *f[:3], 0, 0, 0, f[3], 1, 1).ljust(0x38, b'\0') for f in found)
        cam.uc.mem_write(inject.CTX + 0x1C4, bytes(0x544))
        cam.uc.mem_write(inject.CTX + 0x1C4, struct.pack('<I', len(found)) + items)
        regs = dict(zip((UC_ARM_REG_R0, base.UC_ARM_REG_R1, base.UC_ARM_REG_R2, UC_ARM_REG_LR), (inject.CTX, 0x1111, 0x2222, base.RET_STOP | 1)))
        cam.uc.mem_write(inject.CTX + 0x18C, struct.pack('<I', 0x77))
        self.run_at(cam, EYES + cl.ALIAS, EYES_RETURN, regs)
        from unicorn import arm_const as k
        read = cam.uc.reg_read
        self.assertEqual([read(x) for x in (UC_ARM_REG_R0, base.UC_ARM_REG_R1, base.UC_ARM_REG_R2, k.UC_ARM_REG_R7, k.UC_ARM_REG_R4)],
                         [0x77, 0x1111, 0x2222, inject.CTX, 0xC18A89A8])
        sp = read(UC_ARM_REG_SP)
        self.assertEqual(sp, 0xE0010000 - 0x100 - 52)
        self.assertEqual(struct.unpack('<13I', cam.uc.mem_read(sp, 52))[:3] + struct.unpack('<13I', cam.uc.mem_read(sp, 52))[12:],
                         (inject.CTX, 0x1111, 0x2222, base.RET_STOP | 1))
        early = self.listed(cam)
        self.send(cam, 0x9140, DETECT, 0)
        if eyes_for is not None:
            cam.uc.mem_write(inject.CTX + 0x1C8 + 0x38 * eyes_for + 0x24, struct.pack('<10h', 90, 50, 6, 6, 700, 110, 51, 6, 6, 650))
        self.publish(cam, inject.CTX)
        self.work(cam)
        return early, self.listed(cam)

    def words(self):
        return self.host.words(self.fu.WORDS + 20)

    def listed(self, cam):
        n, = struct.unpack('<I', cam.uc.mem_read(inject.CTX + 0x1C4, 4))
        return [struct.unpack('<28h', cam.uc.mem_read(inject.CTX + 0x1C8 + 0x38 * i, 0x38)) for i in range(n)]

    def random_model(self):
        """A network of the real shape that finds many faces everywhere, and a fusion that uses every weight."""
        import net as fn
        torch.manual_seed(5)
        model = fn.FaceNet('s384w').eval()
        with torch.no_grad():
            for h in 'head3', 'head4':
                model.layers[h].conv.weight.mul_(25)
                model.layers[h].conv.bias.copy_(torch.tensor([3.0] + [0.0] * 7))
            model.limit()
            model.fuse()
        x = torch.randint(0, 256, (96 * 64, 16)).numpy().reshape(64, 96, 16)
        net = model.qnn_net()
        tensors = fn.qnn.run(net, x)
        blob = fn.qnn.pack(net, tensors)[0]
        return model, blob, self.fu.pack([2500, -600, 9000, 2100, 900, 6000, -5000], [3744, 4116], 300)

    def compare(self, cam, model, fused, pictures, lists, raws):
        """Every picture once through the camera's code and through fusion.py."""
        self.host.put(self.fu.MODE, 1)
        seen = []

        def camera_works(_):
            n = self.host.words()[self.it.DONE] - first
            self.frame(cam, lists[n], raw=raws[n])
            seen.append(self.listed(cam))
            self.work(cam)
        first = self.host.words()[self.it.DONE]
        raw, words = self.it.run(self.host, pictures, 1, sleep=camera_works)
        self.assertEqual((len(raw), len(seen)), (len(pictures), 2 * len(pictures)))     # once more until our boxes are there
        fused, results = self.fu.unpack(fused), []
        images = np.full_like(pictures, self.fu.st.GREY)
        images[:, 14:242, 32:352] = pictures[:, 14:242, 32:352]
        for n, out in enumerate(zip(*self.fu.heads(images, model))):
            r = self.fu.record(raw[n, 0].tobytes())
            self.assertEqual((r['state'], r['hash']), (1, self.fu.output_hash(out)))
            ours = self.fu.decode(out)
            self.assertEqual(r['box'], ours)
            rows = self.fu.places(lists[n], self.fu.hardware(raw[n, 0].tobytes(), self.tables), ours, (32, 14, 352, 242), fused['ratios'])
            self.assertEqual(r['places'], len(rows))
            self.assertEqual([p[:7] for p in r['place']], rows[:self.fu.RECORDED])
            self.assertEqual([p[7] for p in r['place']], [self.fu.score(p, fused['weights']) for p in rows][:self.fu.RECORDED])
            results.append(r)
        return results

    def candidates(self, rng, n):
        out = []
        while len(out) < n:
            step = int(rng.integers(0, 25))
            size = int(self.tables.size[step])
            if size <= 228:
                kind = int(rng.integers(8, 28))
                top = int(self.tables.levels[kind][9])
                out.append((int(rng.integers(0, top + top // 4)) | kind << 24, step | int(rng.integers(0, 321 - size)) << 12 | int(rng.integers(0, 229 - size)) << 22))
        return out

    def test_everything_is_the_same_as_on_the_computer(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng = self.ready(), np.random.default_rng(3)
        self.assertEqual((self.words()[self.fu.STATE], self.made['started'], self.made['config'][:3]), (1, True, (2, 31, 8192)))
        pictures = rng.integers(0, 256, (4, 256, 384), np.uint8)
        pictures[1:] = np.repeat(np.repeat(pictures[1:, ::16, ::16], 16, 1), 16, 2)
        lists = [[], [(100, 60, 40, 800), (103, 62, 44, 1000), (300, 200, 90, 0)], [(200, 128, 60, 900)] * 8, [(50, 50, 20, 1000)]]
        raws = [self.candidates(rng, 60), [], self.candidates(rng, 1024), [(5, 5)]]
        got = self.compare(cam, model, fused, pictures, lists, raws)
        self.assertGreater(min(r['boxes'] for r in got), 5)
        self.assertGreater(got[2]['hardware'], 40)
        self.assertEqual([got[1]['hardware'], got[3]['hardware']], [0, 0])       # none; an unsound list

    @unittest.skipUnless(DATA[1].exists() and (DATA[2] / 'fusion.bin').exists(), 'needs the test pictures and the trained model')
    def test_real_pictures(self):
        qnn, fused = ((DATA[2] / name).read_bytes() for name in ('face.qnn', 'fusion.bin'))
        self.install(qnn, fused)
        cam, raw = self.ready(), np.load(DATA[1])['raw'][:, -1]
        pictures = np.load(DATA[0] / 'pictures.npy', mmap_mode='r')
        shape = [self.it.parse(raw[n].tobytes()) for n in range(60)]
        pick = [n for n, r in enumerate(shape) if (r['w'], r['h'], r['damaged']) == (320, 228, 0) and 0 < r['count'] <= 8][:5]
        self.assertEqual(len(pick), 5)
        raws = []
        for n in pick:
            count, = struct.unpack_from('<I', raw[n].tobytes(), 196)
            raws.append(list(struct.iter_unpack('<2I', raw[n].tobytes()[224:224 + 8 * count])))
        self.compare(cam, DATA[2].name, fused, np.stack([pictures[n] for n in pick]), [[tuple(map(int, v)) for v in shape[n]['items']] for n in pick], raws)

    def test_faces_are_added_only_when_asked(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng, stock = self.ready(), np.random.default_rng(4), [(100, 60, 40, 800)]
        live = np.repeat(np.repeat(rng.integers(0, 256, (16, 24), np.uint8), 16, 0), 16, 1).tobytes()
        self.frame(cam, stock, live=live)
        self.work(cam)
        self.assertEqual((self.words()[self.fu.RAN], len(self.listed(cam))), (0, 1))      # switched off at first
        for mode in 1, 2:
            self.host.put(self.fu.MODE, mode)
            for _ in range(4):
                self.frame(cam, stock, live=live, raw=self.candidates(rng, 5))
                self.work(cam)
            found = self.listed(cam)
            self.assertEqual(found[0][:9], (100, 60, 40, 0, 0, 0, 800, 0, 0))             # stock's own stays
            self.assertEqual(len(found) > 1, mode == 2)
        self.assertLessEqual(len(found), 9)
        for e in found[1:]:
            self.assertTrue(32 <= e[0] <= 352 and 14 <= e[1] <= 242 and e[2] == e[3] > 0)
            self.assertEqual((e[4:9], set(e[9:])), ((0, 0, 800, 1, 1), {0}))
        self.assertEqual(self.words()[self.fu.ADDED] > 0, True)
        runs = self.words()[self.fu.RAN]
        for _ in range(9):                                                                # one run for three detections
            self.frame(cam, stock, live=live)
            self.work(cam)
        self.assertEqual(self.words()[self.fu.RAN] - runs, 3)
        self.host.put(self.fu.THRESHOLD, 1 << 20)
        self.frame(cam, stock, live=live)
        self.assertEqual(len(self.listed(cam)), 1)
        self.host.put(self.fu.THRESHOLD, 0)
        full = [(40 + 12 * i, 200, 20, 800) for i in range(24)]
        self.frame(cam, full, live=live)
        self.assertGreater(self.words()[self.fu.AGE_MAX], 0)
        self.assertEqual(len(self.listed(cam)), 24)                                       # no room
        self.host.put(self.fu.EVERY, 1000)
        for _ in range(13):                                                               # our boxes are too old now
            self.frame(cam, stock, live=live)
        self.assertEqual(len(self.listed(cam)), 1)

    def test_ours_are_there_before_the_eye_check(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng, stock = self.ready(), np.random.default_rng(4), [(100, 60, 40, 800)]
        live = np.repeat(np.repeat(rng.integers(0, 256, (16, 24), np.uint8), 16, 0), 16, 1).tobytes()
        self.assertEqual([len(v) for v in self.look(cam, stock, live=live)], [1, 1])      # switched off
        self.host.put(self.fu.MODE, 2)
        for _ in range(4):
            early, late = self.look(cam, stock, live=live)
        self.assertGreater(len(early), 1)
        self.assertEqual(early, late)                                                     # not added a second time
        w = self.words()
        self.assertEqual((w[self.fu.FILLED], w[self.fu.EYES]), (0, 0))
        self.look(cam, [], live=live, eyes_for=0)
        _, late = self.look(cam, stock, live=live, eyes_for=0)                            # stock's own face: not counted
        w = self.words()
        self.assertEqual((w[self.fu.FILLED], w[self.fu.EYES]), (1, 1))
        self.publish(cam, inject.CTX)                                                     # published without a detection
        self.assertEqual(self.listed(cam), late)
        self.assertEqual(self.words()[self.fu.ADDED], w[self.fu.ADDED])

    def test_adding_can_be_on_from_power_on(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused, add=True)
        cam, rng, stock = self.ready(), np.random.default_rng(4), [(100, 60, 40, 800)]
        live = np.repeat(np.repeat(rng.integers(0, 256, (16, 24), np.uint8), 16, 0), 16, 1).tobytes()
        self.assertEqual(self.words()[self.fu.MODE], 2)
        for _ in range(4):
            early, _ = self.look(cam, stock, live=live)
        self.assertGreater(len(early), 1)

    def test_a_face_does_not_flicker(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng = self.ready(), np.random.default_rng(4)
        live = np.repeat(np.repeat(rng.integers(0, 256, (16, 24), np.uint8), 16, 0), 16, 1).tobytes()
        self.host.put(self.fu.MODE, 2)
        for _ in range(4):
            early, _ = self.look(cam, [], live=live)
        self.assertGreater(len(early), 0)
        self.host.put(self.fu.THRESHOLD, 1 << 20)                                         # nothing is good enough
        self.host.put(self.fu.HELD, 1 << 21)                                              # but for what is known
        again, _ = self.look(cam, [], live=live)
        self.assertEqual({e[:3] for e in again} & {e[:3] for e in early}, {e[:3] for e in early})
        self.assertEqual(self.words()[self.fu.STEADY], len(again))
        self.host.put(self.fu.HELD, 0)
        self.assertEqual(len(self.look(cam, [], live=live)[0]), 0)
        self.host.put(self.fu.HELD, 1 << 21)
        self.assertGreater(len(self.look(cam, [], live=live)[0]), 0)                      # gone for one detection only
        self.host.put(self.fu.HELD, 0)
        for _ in range(7):
            self.look(cam, [], live=live)
        self.host.put(self.fu.HELD, 1 << 21)
        self.assertEqual(len(self.look(cam, [], live=live)[0]), 0)                        # forgotten

    def test_a_broken_model_leaves_the_camera_alone(self):
        _, qnn, fused = self.random_model()
        self.install(bytes(4) + qnn[4:], fused)
        cam = self.ready()
        self.assertEqual((self.words()[self.fu.STATE], self.made), (0xE0, {}))
        self.host.put(self.fu.MODE, 2)
        self.frame(cam, [(100, 60, 40, 800)])
        self.assertEqual(len(self.listed(cam)), 1)


if __name__ == '__main__':
    unittest.main()
