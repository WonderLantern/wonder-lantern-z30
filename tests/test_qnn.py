# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""int8 engine (research/detect/modules/qnn): the SMLAD code in Unicorn must match the integer
reference in research/detect/qnn.py byte for byte, tensor by tensor."""
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'research' / 'detect'))
try:
    import numpy as np
    import qnn
    from unicorn import Uc  # noqa: F401
    HAVE = shutil.which('arm-none-eabi-gcc') is not None
except ImportError:                                   # pragma: no cover
    HAVE = False


@unittest.skipUnless(HAVE, 'needs arm-none-eabi-gcc, numpy and Unicorn')
class QnnTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            cls.code, cls.syms = qnn.build(tmp)

    def check(self, net, blob, info, tensors):
        """Every op on its own, compared before a later op can reuse the memory."""
        emu = qnn.Emu(self.code, self.syms)
        arena, = struct.unpack_from('<I', blob, 12)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA, b'\xA5' * (arena + 64))
        emu.u.mem_write(emu.ARENA + info['at']['input'], tensors['input'].astype(np.uint8).tobytes())
        for i, o in enumerate(net['ops']):
            emu.call('qnn_run', emu.MODEL, emu.ARENA, i, i + 1)
            want = tensors[o['name']].astype(np.uint8).tobytes()
            self.assertEqual(bytes(emu.u.mem_read(emu.ARENA + info['at'][o['name']], len(want))), want, o['name'])
        self.assertEqual(emu.call('qnn_hash', emu.MODEL, emu.ARENA)[0], qnn.output_hash(tensors, net))
        self.assertEqual(bytes(emu.u.mem_read(emu.ARENA + arena, 64)), b'\xA5' * 64)
        self.assertEqual(bytes(emu.u.mem_read(emu.MODEL, len(blob))), blob)

    def test_networks_match_reference(self):
        for net, tensors, blob, info in qnn.bench_models():
            with self.subTest(net=net['name']):
                self.check(net, blob, info, tensors)
                for name in net['outputs']:
                    self.assertGreater(len(np.unique(tensors[name])), 50, name)

    def test_extreme_weights_and_inputs(self):
        for seed, make in ((11, qnn.det_net), (12, qnn.roi_net)):
            net = make()
            rng = np.random.default_rng(seed)
            qnn.fill(net, rng.integers(0, 256, net['shape']), seed)
            for o in net['ops']:
                if 'w' in o:
                    o['w'] = np.where(o['w'] < 0, -127, 127)
            for x in (np.zeros(net['shape'], np.int64), np.full(net['shape'], 255), rng.integers(0, 2, net['shape']) * 255):
                tensors = qnn.run(net, x)
                blob, info = qnn.pack(net, tensors)
                self.check(net, blob, info, tensors)

    def test_odd_and_even_channel_groups(self):
        for ic, oc in ((4, 4), (8, 12), (12, 4), (20, 8), (16, 20), (24, 16), (32, 4),
                       (36, 36), (40, 80), (48, 12), (64, 8), (68, 68), (80, 4), (96, 8), (100, 4)):
            net = dict(name='pw', shape=(2, 3, ic), outputs=['s'],
                       ops=[qnn.op(qnn.PW, 'p', ['input'], oc), qnn.op(qnn.DW3, 'd', ['p'], None),
                            qnn.op(qnn.ADD, 's', ['p', 'd'], oc)])
            tensors = qnn.fill(net, np.random.default_rng(ic).integers(0, 256, net['shape']), oc)
            blob, info = qnn.pack(net, tensors)
            self.check(net, blob, info, tensors)

    def test_hybrid_direct_input_and_paired_requantization(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, syms = qnn.build(tmp, 'hybrid')
        rng = np.random.default_rng(72126)
        for ic in (4, 12, 16, 20, 24, 32, 36, 40, 48, 64, 68, 80, 96, 100):
            with self.subTest(ic=ic):
                net = dict(
                    name='hybrid', shape=(4, 6, ic), outputs=['head'],
                    ops=[qnn.op(qnn.DW3, 'stem', ['input'], None, stride=2),
                         qnn.op(qnn.PW, 'mix', ['stem'], 20),
                         qnn.op(qnn.DW3, 'head', ['mix'], None, dil=2)],
                )
                pixels = rng.integers(0, 256, net['shape'])
                tensors = qnn.fill(net, pixels, ic)
                blob, info = qnn.pack(net, tensors)
                emu = qnn.Emu(code, syms)
                emu.u.mem_write(emu.MODEL, blob)
                image = pixels.astype(np.uint8).tobytes()
                emu.u.mem_write(emu.FRAME, image)
                arena, = struct.unpack_from('<I', blob, 12)
                emu.u.mem_write(emu.ARENA, b'\xA5' * (arena + 64))
                for i, op in enumerate(net['ops']):
                    if i == 0:
                        emu.call('qnn_input_dw3', emu.MODEL, emu.ARENA, emu.FRAME)
                    else:
                        emu.call('qnn_run', emu.MODEL, emu.ARENA, i, i + 1)
                    want = tensors[op['name']].astype(np.uint8).tobytes()
                    pos = emu.ARENA + info['at'][op['name']]
                    self.assertEqual(bytes(emu.u.mem_read(pos, len(want))), want, op['name'])
                self.assertEqual(bytes(emu.u.mem_read(emu.FRAME, len(image))), image)
                self.assertEqual(bytes(emu.u.mem_read(emu.ARENA + arena, 64)), b'\xA5' * 64)

    def test_hybrid_score_only_matches_dense_without_touching_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, syms = qnn.build(tmp, 'hybrid')
        rng = np.random.default_rng(229)
        for ic, h, w in ((20, 28, 40), (24, 14, 20), (24, 7, 10)):
            with self.subTest(ic=ic, h=h):
                net = dict(name='scores', shape=(h, w, ic), outputs=['head'],
                           ops=[qnn.op(qnn.PW, 'head', ['input'], 12),
                                qnn.op(qnn.DW3, 'tail', ['head'], None)])
                pixels = rng.integers(0, 256, net['shape'])
                tensors = qnn.fill(net, pixels, ic)
                blob, info = qnn.pack(net, tensors)
                emu = qnn.Emu(code, syms)
                emu.u.mem_write(emu.MODEL, blob)
                arena, start = struct.unpack_from('<2I', blob, 12)
                emu.u.mem_write(emu.ARENA, b'\xA5' * (arena + 64))
                emu.u.mem_write(emu.ARENA + start, pixels.astype(np.uint8).tobytes())
                pos = emu.ARENA + info['at']['head']
                expected = bytearray(emu.u.mem_read(pos, h * w * 12))
                dense = tensors['head'].astype(np.uint8).tobytes()
                expected[::12] = dense[::12]
                emu.call('qnn_scores12', emu.MODEL, emu.ARENA, 0)
                self.assertEqual(emu.u.mem_read(pos, len(expected)), expected)
                emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, 1)
                self.assertEqual(bytes(emu.u.mem_read(pos, len(dense))), dense)
                self.assertEqual(bytes(emu.u.mem_read(emu.ARENA + arena, 64)), b'\xA5' * 64)

    def test_signed_adds_and_qnn2_three_outputs(self):
        rng = np.random.default_rng(7)
        net = dict(
            name='v2_tiny',
            shape=(4, 6, 4),
            outputs=['h1', 'h2', 'h3'],
            ops=[
                qnn.op(qnn.PW, 's1', ['input'], 8),
                qnn.op(qnn.DW3, 's2_dw', ['s1'], None, stride=2),
                qnn.op(qnn.PW, 's2_pw', ['s2_dw'], 8),
                qnn.op(qnn.ADD_SIGNED, 'res', ['s2_pw', 's2_pw'], 8),
                qnn.op(qnn.UPADD_SIGNED, 'up', ['s1', 'res'], 8),
                qnn.op(qnn.PW, 'h1', ['up'], 12),
                qnn.op(qnn.PW, 'h2', ['res'], 12),
                qnn.op(qnn.PW, 'h3', ['s2_pw'], 12),
            ],
        )
        for x in (
            rng.integers(0, 256, net['shape']),
            np.zeros(net['shape'], np.int64),
            np.full(net['shape'], 255),
        ):
            tensors = qnn.fill(net, x, 13)
            blob, info = qnn.pack(net, tensors)
            self.assertEqual(struct.unpack_from('<I', blob, 0)[0], qnn.MAGIC_V2)
            self.check(net, blob, info, tensors)

    def test_shared_window_packing(self):
        frame = np.random.default_rng(31).integers(0, 256, (256, 384), dtype=np.uint8)
        emu = qnn.Emu(self.code, self.syms)
        emu.u.mem_write(emu.FRAME, frame.tobytes())
        for compact, height, width in ((0, 256, 384), (1, 224, 320)):
            for w, h in ((320, 228), (288, 128), (320, 222), (288, 226), (320, 256)):
                with self.subTest(compact=compact, w=w, h=h):
                    expected = np.full_like(frame, 110)
                    y = (256 - h) // 2
                    expected[y:y+h, 32:32+w] = frame[y:y+h, 32:32+w]
                    if compact:
                        expected = expected[16:240, 32:352]
                    cells = expected.reshape(height // 4, 4, width // 4, 4).transpose(0, 2, 1, 3)
                    size = cells.size
                    emu.u.mem_write(emu.ARENA, bytes([0xA5]) * (size + 32))
                    emu.call('qnn_pack_window', emu.FRAME, w, h, emu.ARENA, compact)
                    self.assertEqual(
                        bytes(emu.u.mem_read(emu.ARENA, size + 32)), cells.tobytes() + bytes([0xA5]) * 32
                    )

    def test_input_scaling(self):
        frame = qnn.test_frame()
        raw = np.full((256, 400), 0xA5, np.uint8)
        raw[:, :384] = frame
        emu = qnn.Emu(self.code, self.syms)
        emu.u.mem_write(emu.FRAME, raw.tobytes())
        emu.call('qnn_prep_frame', emu.FRAME, 400, emu.ARENA)
        self.assertEqual(bytes(emu.u.mem_read(emu.ARENA, 144 * 96)), qnn.prep_frame(frame).astype(np.uint8).tobytes())
        for x, y, size in (qnn.ROI, (-20, -30, 100), (300, 200, 160), (10, 10, 20), (64, 0, 256)):
            emu.call('qnn_prep_roi', emu.FRAME, 400, x, y, size, emu.ARENA)
            self.assertEqual(bytes(emu.u.mem_read(emu.ARENA, 48 * 48)),
                             qnn.prep_roi(frame, x, y, size).astype(np.uint8).tobytes(), (x, y, size))


if __name__ == '__main__':
    unittest.main()
