# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
SECOND = FACE / 'runs' / 'chooser2' / 'r16f_1.8_2.qat.pt'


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

    def install(self, qnn, fused, add=False, chooser=None):
        from z30_extensions import card
        from z30_extensions.features.research import dsp_inject
        patch, self.features = dsp_inject.build_patch(self.eg, self.resident, (qnn, fused) + (chooser,) * (chooser is not None), add)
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
        return self.host.words(self.fu.WORDS + 24)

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

    def random_chooser(self, below=500):
        """A second network of the real shape whose answers vary, and a rule that uses every weight."""
        import net as fn
        import refine
        torch.manual_seed(6)
        model = refine.Refine('r16f')
        for layer in model.layers.values():
            if layer.bn is not None:
                layer.bn.momentum = 1.0                                                   # no layer is flat for pictures like the test's
        with torch.no_grad():
            model.train()(torch.rand(64, 4, 6, 6).repeat_interleave(4, 2).repeat_interleave(4, 3) * fn.TOP)
            model.eval()
            model.layers['head'].conv.weight.mul_(3)
            model.layers['head'].conv.bias.zero_()
            model.limit()
            model.fuse()
        net = model.qnn_net()
        tensors = fn.qnn.run(net, torch.randint(0, 256, (24 * 24, 4)).numpy().reshape(24, 24, 4))
        return model, self.fu.pack_chooser(5, below, 200, 7373, (3000, 5000, -900, 700), fn.qnn.pack(net, tensors)[0])

    def compare(self, cam, model, fused, pictures, lists, raws, second=None, chooser=None):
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
        self.assertEqual(len(raw), len(pictures))
        shown = 0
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
            scores, answers = [self.fu.score(p, fused['weights']) for p in rows], {}
            if chooser:
                rule = self.fu.unpack_chooser(chooser)
                asked = self.fu.due(rows, scores, rule)
                answers = dict(zip(asked, self.fu.look([self.fu.cut(images[n], *rows[i][:3], rule['context']) for i in asked], second)))
                scores = self.fu.second(rows, scores, answers, rule)
            self.assertEqual(r['looks'], answers)
            self.assertEqual([p[7] for p in r['place']], scores[:self.fu.RECORDED])
            shown += 3 if answers else 2                                                 # again until our boxes are there, and the looks
            results.append(r)
        self.assertEqual(len(seen), shown)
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
        self.assertEqual((self.words()[self.fu.STATE], self.made['started'], self.made['config'][:3]), (1, True, (0, 33, 8192)))
        pictures = rng.integers(0, 256, (4, 256, 384), np.uint8)
        pictures[1:] = np.repeat(np.repeat(pictures[1:, ::16, ::16], 16, 1), 16, 2)
        lists = [[], [(100, 60, 40, 800), (103, 62, 44, 1000), (300, 200, 90, 0)], [(200, 128, 60, 900)] * 8, [(50, 50, 20, 1000)]]
        raws = [self.candidates(rng, 60), [], self.candidates(rng, 1024), [(5, 5)]]
        got = self.compare(cam, model, fused, pictures, lists, raws)
        self.assertGreater(min(r['boxes'] for r in got), 5)
        self.assertGreater(got[2]['hardware'], 40)
        self.assertEqual([got[1]['hardware'], got[3]['hardware']], [0, 0])       # none; an unsound list

    def test_second_looks_are_the_same_as_on_the_computer(self):
        model, qnn, fused = self.random_model()
        second, chooser = self.random_chooser()
        self.install(qnn, fused, chooser=chooser)
        cam, rng = self.ready(), np.random.default_rng(3)
        self.assertEqual([self.words()[i] for i in (self.fu.STATE, self.fu.THRESHOLD)], [1, 200])
        pictures = rng.integers(0, 256, (4, 256, 384), np.uint8)
        pictures[1:] = np.repeat(np.repeat(pictures[1:, ::8, ::8], 8, 1), 8, 2)
        corners = [i | 8 << 24 for i in range(4)]
        lists = [[], [(100, 60, 20, 800)], [], [(50, 50, 20, 1000)]]
        raws = [self.candidates(rng, 60), [], [(c, x << 12 | y << 22) for c, x, y in zip(corners, (0, 300, 0, 300), (0, 0, 208, 208))], self.candidates(rng, 9)]
        got = self.compare(cam, model, fused, pictures, lists, raws, second, chooser)
        looks = [v for r in got for v in r['looks'].values()]
        self.assertGreater(len(looks), 10)
        self.assertGreater(len(set(looks)), 5)
        self.assertEqual(self.words()[self.fu.LOOKED], len(looks))

    def test_a_small_face_is_added_only_after_a_second_look(self):
        model, qnn, fused = self.random_model()
        second, chooser = self.random_chooser()
        self.install(qnn, fused, add=True, chooser=chooser)
        cam, rng = self.ready(), np.random.default_rng(4)
        self.host.put(self.fu.SURE, 1)
        live = np.repeat(np.repeat(rng.integers(0, 256, (32, 48), np.uint8), 8, 0), 8, 1).tobytes()
        ratio = self.fu.unpack(fused)['ratios'][0]

        def small():
            return [e for e in self.listed(cam) if (e[2] + 1) * 16 * ratio >> 12 < 500]
        self.host.put(self.fu.THRESHOLD, -20000 & 0xFFFFFFFF)                              # whatever has been looked at
        self.host.put(self.fu.EVERY, 1000)
        for _ in range(2):
            self.look(cam, [], live=live)
        self.assertEqual(self.words()[self.fu.RAN], 0)
        self.host.put(self.fu.EVERY, 3)
        self.look(cam, [], live=live)
        self.assertEqual((self.words()[self.fu.RAN], self.words()[self.fu.LOOKED]), (1, 0))
        self.look(cam, [], live=live)                                                     # our boxes are there: looks are asked for
        self.assertEqual(small(), [])
        looked = self.words()[self.fu.LOOKED]
        self.assertTrue(0 < looked <= 5)
        self.look(cam, [], live=live)
        self.assertTrue(0 < len(small()) <= looked)
        self.assertEqual(self.words()[self.fu.LOOKED], looked)                            # once for each run of our network
        self.host.put(self.fu.EVERY, 1000)
        for _ in range(25):
            self.look(cam, [], live=live)
        self.assertEqual(self.listed(cam), [])                                            # too old

    def test_a_broken_chooser_leaves_the_camera_alone(self):
        _, qnn, fused = self.random_model()
        _, chooser = self.random_chooser()
        self.install(qnn, fused, add=True, chooser=chooser[:64] + bytes(4) + chooser[68:])
        cam = self.ready()
        self.assertEqual((self.words()[self.fu.STATE], self.made), (0xE4, {}))
        self.frame(cam, [(100, 60, 40, 800)])
        self.assertEqual(len(self.listed(cam)), 1)

    @unittest.skipUnless(DATA[1].exists() and (DATA[2] / 'fusion.bin').exists(), 'needs the test pictures and the trained model')
    def test_real_pictures(self):
        self.real_pictures()

    @unittest.skipUnless(DATA[1].exists() and (DATA[2] / 'chooser.bin').exists() and SECOND.exists(), 'needs the test pictures and the trained models')
    def test_real_pictures_with_second_looks(self):
        import refine
        got = self.real_pictures(refine.load_refine(SECOND)[0], (DATA[2] / 'chooser.bin').read_bytes())
        self.assertGreater(sum(len(r['looks']) for r in got), 5)

    def real_pictures(self, second=None, chooser=None):
        qnn, fused = ((DATA[2] / name).read_bytes() for name in ('face.qnn', 'fusion.bin'))
        self.install(qnn, fused, chooser=chooser)
        cam, raw = self.ready(), np.load(DATA[1])['raw'][:, -1]
        pictures = np.load(DATA[0] / 'pictures.npy', mmap_mode='r')
        shape = [self.it.parse(raw[n].tobytes()) for n in range(60)]
        pick = [n for n, r in enumerate(shape) if (r['w'], r['h'], r['damaged']) == (320, 228, 0) and 0 < r['count'] <= 8][:5]
        self.assertEqual(len(pick), 5)
        raws = []
        for n in pick:
            count, = struct.unpack_from('<I', raw[n].tobytes(), 196)
            raws.append(list(struct.iter_unpack('<2I', raw[n].tobytes()[224:224 + 8 * count])))
        return self.compare(cam, DATA[2].name, fused, np.stack([pictures[n] for n in pick]),
                            [[tuple(map(int, v)) for v in shape[n]['items']] for n in pick], raws, second, chooser)

    def test_faces_are_added_only_when_asked(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng, stock = self.ready(), np.random.default_rng(4), [(100, 60, 40, 800)]
        self.host.put(self.fu.SURE, 1)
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
        for _ in range(25):                                                               # our boxes are too old now
            self.frame(cam, stock, live=live)
        self.assertEqual(len(self.listed(cam)), 1)

    def test_ours_are_there_before_the_eye_check(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng, stock = self.ready(), np.random.default_rng(4), [(100, 60, 40, 800)]
        self.host.put(self.fu.SURE, 1)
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
        self.host.put(self.fu.SURE, 1)
        live = np.repeat(np.repeat(rng.integers(0, 256, (16, 24), np.uint8), 16, 0), 16, 1).tobytes()
        self.assertEqual(self.words()[self.fu.MODE], 2)
        for _ in range(4):
            early, _ = self.look(cam, stock, live=live)
        self.assertGreater(len(early), 1)

    def test_a_face_does_not_flicker(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused)
        cam, rng = self.ready(), np.random.default_rng(4)
        self.host.put(self.fu.SURE, 1)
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

    def test_a_new_face_needs_two_runs_in_a_row(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused, add=True)
        cam, rng, there = self.ready(), np.random.default_rng(4), []
        live = np.repeat(np.repeat(rng.integers(0, 256, (16, 24), np.uint8), 16, 0), 16, 1)
        for _ in range(9):
            there.append((self.words()[self.fu.RAN], len(self.look(cam, [], live=live.tobytes())[0]), self.words()[self.fu.UNSURE]))
        self.assertEqual([n > 0 for _, n, _ in there], [runs >= 2 for runs, _, _ in there])
        self.assertTrue(all(wait for runs, _, wait in there if runs == 1))
        got = self.fu.shots(self.host)                                                    # one picture of each, not one for each detection
        self.assertEqual((len(got), {r['who'] for r, _ in got}), (self.words()[self.fu.SHOT_COUNT], {2}))
        self.assertTrue(0 < len(got) <= 8)
        for r, p in got:
            side = r['size'] * 5 // 2
            row, column = ([min(max(r[c] - side // 2 + side * i // 64 >> 4, 0), most) for i in range(64)] for c, most in (('cy', 255), ('cx', 383)))
            np.testing.assert_array_equal(p, live[np.ix_(row, column)])
        self.look(cam, [(100, 60, 200, 800)], live=live.tobytes())
        self.assertEqual([r['who'] for r, _ in self.fu.shots(self.host)[len(got):]].count(1), 1)      # stock's too

    def moving(self, cam, sure=1, every=6):
        self.host.put(self.fu.SURE, sure)
        self.host.put(self.fu.EVERY, every)
        rng = np.random.default_rng(4)
        world = np.repeat(np.repeat(rng.integers(20, 236, (48, 64), np.uint8), 12, 0), 12, 1)
        return lambda x, y: np.clip(world[150 + y:406 + y, 150 + x:534 + x] + rng.integers(-3, 4, (256, 384)), 0, 255).astype(np.uint8).tobytes()

    def test_our_boxes_move_with_the_picture(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused, add=True)
        cam = self.ready()
        view, way, lists, work = self.moving(cam, every=1), [(0, 0)], [], self.work
        for n in range(26):
            self.work = work if n % 5 == 4 else lambda _: None                           # the network needs five detections
            x, y = way[-1]
            way.append((x + 5, y - 3) if n < 17 else (x - 4, y + 2))
            lists.append(self.look(cam, [], live=view(*way[-1]))[0])
        got = [r for r, _ in self.fu.shots(self.host) if r['dx'] or r['dy']]
        self.assertGreater(len(got), 5)
        self.assertGreater(max(r['age'] for r in got), 3)
        offs = []
        for r in got:                                                                     # the camera goes right: the picture goes left
            now, then = way[r['detection']], way[r['detection'] - r['age']]
            off = max(abs(r['dx'] - then[0] + now[0]), abs(r['dy'] - then[1] + now[1]))
            self.assertLessEqual(off, r['size'] / 16 / 4, r)                              # large blocks: little to go by in a small face
            offs.append(off)
        self.assertLessEqual(sorted(offs)[len(offs) * 3 // 4], 1)
        steady = 0
        for n in range(8, 17):                                                            # the same faces, a step further
            before, after = {e[:3] for e in lists[n - 1]}, {e[:3] for e in lists[n]}
            steady += any((x - 5, y + 3, s) in after for x, y, s in before)
        self.assertGreater(steady, 6)

    def test_settings_stay_when_time_goes_by(self):
        """A clock that goes on with every look at it: the times the camera notes must not end up in the host's words."""
        model, qnn, fused = self.random_model()
        second, chooser = self.random_chooser()
        self.install(qnn, fused, add=True, chooser=chooser)

        class Clock(list):
            def __getitem__(clock, i):
                clock[0] = list.__getitem__(clock, 0) + 700
                return list.__getitem__(clock, i)
        cam, there = self.ready(), []
        self.now[:] = [self.now[0]]
        clock = Clock(self.now)
        base_now, self.now = self.now, clock
        self.addCleanup(setattr, self, 'now', base_now)
        view = self.moving(cam, every=3)
        settings = [self.fu.MODE, self.fu.EVERY, self.fu.THRESHOLD, self.fu.STATE, self.fu.HELD, self.fu.SURE, self.fu.SHOTS_AT]
        was = [self.words()[i] for i in settings]
        for n in range(12):
            there += self.look(cam, [], live=view(4 * n, 0))[0]
        w = self.words()
        self.assertEqual([w[i] for i in settings], was)
        self.assertGreater(min(w[i] for i in (self.fu.FOLLOW_MAX, self.fu.TOOK_MAX, self.fu.HOOK_MAX, self.fu.LOOK_MAX, self.fu.CUT_MAX, self.fu.PREP_MAX)), 0)
        self.assertGreater(len(there), 0)

    def test_a_box_whose_picture_is_gone_is_not_added(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused, add=True)
        cam = self.ready()
        view = self.moving(cam, every=1000)
        self.host.put(self.fu.EVERY, 1)
        for _ in range(3):
            there, _ = self.look(cam, [], live=view(0, 0))
        self.host.put(self.fu.EVERY, 1000)
        self.assertGreater(len(there), 0)
        self.look(cam, [], live=view(0, 0))
        self.assertGreater(len(self.look(cam, [], live=view(0, 0))[0]), 0)
        self.assertEqual(self.look(cam, [], live=view(-140, 120))[0], [])
        self.assertEqual(self.look(cam, [(100, 60, 40, 800)], live=bytes(384 * 256))[0][1:], [])        # nothing to go by

    def test_a_box_goes_with_the_face_and_not_with_what_is_behind(self):
        model, qnn, fused = self.random_model()
        self.install(qnn, fused, add=True)
        cam = self.ready()
        view, there = self.moving(cam, every=1), []
        for _ in range(3):
            there, _ = self.look(cam, [], live=view(0, 0))
        self.host.put(self.fu.EVERY, 1000)
        there, _ = self.look(cam, [], live=view(0, 0))
        x, y, size = next(e for e in there if 60 < e[0] < 324 and 50 < e[1] < 206 and e[2] < 60)[:3]
        now = np.frombuffer(view(0, 0), np.uint8).reshape(256, 384).copy()
        other = np.frombuffer(view(-90, 70), np.uint8).reshape(256, 384)
        r = int(size * .7)
        now[y - r:y + r, x - r:x + r] = other[y - r:y + r, x - r:x + r]                  # another thing in front of the same wall
        left, _ = self.look(cam, [], live=now.tobytes())
        self.assertNotIn((x, y), [e[:2] for e in left])
        self.assertLess(len(left), len(there))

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
