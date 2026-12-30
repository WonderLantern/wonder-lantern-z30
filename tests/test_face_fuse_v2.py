# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn verification of FaceNetV2 (QNN2 3-head 12-ch) + EyeNet (eye_e16) in face_fuse."""

import json
import struct
import sys
import unittest

from tests import test_dsp_inject as inject
from tests import test_dsp_log_card as base
from tests import test_face_fuse as ff

try:
    import numpy as np
    import torch
except ImportError:  # pragma: no cover
    np = torch = None

ROOT, FACE = base.ROOT, inject.FACE
INJECT1 = FACE / 'data' / 'inject1'
RAW1 = FACE / 'data' / 'results' / 'raw1.npz'
EYE_QNN = FACE / 'runs' / 'eye_e16' / 'eye.qnn'


@unittest.skipUnless(
    torch
    and base.Uc
    and base.SOURCE.exists()
    and base.shutil.which('arm-none-eabi-gcc')
    and (ROOT / 'build' / 'expeed6' / 'eg.bin').exists()
    and (FACE / 'runs' / 'v2_5m' / 'face.qnn').exists()
    and (FACE / 'runs' / 'v2_9m' / 'face.qnn').exists()
    and EYE_QNN.exists(),
    'needs PyTorch, unicorn, arm-none-eabi-gcc, exported v2_5m/v2_9m/eye_e16 QNN files, and Z_30_0120.bin',
)
class FaceFuseV2Test(unittest.TestCase):
    boot, work, look, words, listed = (getattr(ff.FaceFuseTest, k) for k in ('boot', 'work', 'look', 'words', 'listed'))
    ready, store, trace, call = (getattr(ff.FaceFuseTest, k) for k in ('ready', 'store', 'trace', 'call'))
    send, reply, publish, run_at, frame = (
        getattr(ff.FaceFuseTest, k) for k in ('send', 'reply', 'publish', 'run_at', 'frame')
    )
    block = staticmethod(ff.FaceFuseTest.block)

    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg

        cls.eg = extract_eg(base.SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}
        sys.path[:0] = [str(FACE), str(FACE.parent)]
        cls.addClassCleanup(lambda: [sys.path.remove(str(p)) for p in (FACE, FACE.parent) if str(p) in sys.path])
        import export_v2
        import fusion
        import inject_test

        cls.ev2, cls.fu, cls.it = export_v2, fusion, inject_test
        cls.tables = fusion.cd.Tables()

    def install_v2(self, run_name, add=True, with_chooser=True, with_eye=True):
        from z30_extensions import card
        from z30_extensions.features.research import dsp_inject

        d = FACE / 'runs' / run_name
        model = [(d / 'face.qnn').read_bytes(), (d / 'fusion.bin').read_bytes()]
        if with_chooser:
            model.append((d / 'chooser.bin').read_bytes())
        eye = EYE_QNN.read_bytes() if with_eye else None
        patch, self.features = dsp_inject.build_patch(self.eg, self.resident, model, add=add, eye=eye)
        self.blob = card.pack(patch)

    def _verify_model(self, run_name):
        d = FACE / 'runs' / run_name
        fused = self.fu.unpack((d / 'fusion.bin').read_bytes())
        self.install_v2(run_name, add=True, with_chooser=True, with_eye=True)
        cam = self.ready()
        w0 = self.words()
        self.assertEqual(w0[self.fu.STATE], 1, f'{run_name} fuse_start failed: {w0[self.fu.STATE]:#x}')
        self.assertEqual(w0[self.fu.MODE], 2)

        raw_np = np.load(RAW1)['raw']
        pics = np.load(INJECT1 / 'pictures.npy', mmap_mode='r')
        truth = json.loads((INJECT1 / 'truth.json').read_text())
        results = [[self.it.parse(r.tobytes()) for r in frames] for frames in raw_np]
        images, truths, areas, stocks, kept = self.it.prepare(pics, truth, results)
        # Pick a picture where stock detected >= 1 face AND truth has faces
        pick = next(i for i, (s, tr) in enumerate(zip(stocks, truths)) if len(s) >= 1 and len(tr) >= 1)
        idx = kept[pick]
        frame_img = images[pick]
        area = areas[pick]
        stock = stocks[pick]
        stock_int = [tuple(int(round(v)) for v in f[:4]) for f in results[idx][-1]['items']]
        raw_bytes = raw_np[idx, -1].tobytes()
        ok, n_raw = struct.unpack_from('<2I', raw_bytes, self.fu.cd.LISTED)
        raw_cands = (
            list(struct.iter_unpack('<2I', raw_bytes[self.fu.cd.LISTED + self.fu.cd.HEAD :][: 8 * n_raw]))
            if ok == 1
            else []
        )
        # Match the test picture's exact detector window
        (shape,) = struct.unpack_from('<I', raw_bytes, 16)
        self.block(cam, (shape & 0xFFFF, shape >> 16))

        # Put test picture via the exact host flow (inject_test.run)
        pic = pics[idx]
        self.host.put(self.it.HOLD, 1)
        self.host.put(self.it.SENT, 0)
        slot_at = w0[4]
        self.host.write(slot_at, pic.tobytes())
        self.host.put(self.it.SENT, 1)

        # Detection 1 triggers prepare() -> fuse_task runs Stage 1 + Stage 2 eye_e16
        self.look(cam, stock_int, raw_cands)
        # Detection 2 runs with our freshly computed boxes and triggers fill_eyes()
        self.host.put(self.it.SENT, 2)
        self.host.write(slot_at, pic.tobytes())
        _, entries_after = self.look(cam, stock_int, raw_cands)

        # Read result 0 from slot 0
        res_bytes = self.host.read(slot_at + len(pic.tobytes()), w0[6])
        rec = self.fu.record(res_bytes)
        self.assertIsNotNone(rec)
        self.assertEqual(rec['state'], 1)

        # Verify bit-exact QNN2 output hash & decoded boxes vs Python export_v2
        outs = [h[0] for h in self.ev2.heads_v2(frame_img[None], run_name)]
        want_hash = self.fu.output_hash(outs)
        want_boxes = self.ev2.decode_v2_int(outs)
        self.assertEqual(rec['hash'], want_hash, f'{run_name} QNN2 hash mismatch')
        self.assertEqual(rec['box'], want_boxes, f'{run_name} decoded boxes mismatch')

        # Verify fusion places match bit-for-bit
        hw = self.fu.hardware(raw_bytes, self.tables)
        want_places = self.fu.places(stock_int, hw, want_boxes, area, fused['ratios'])
        if len(stock_int) <= 8 and len(want_places) <= self.fu.RECORDED:
            self.assertEqual([p[:7] for p in rec['place']], want_places, f'{run_name} places mismatch')

        # Verify stock eyes are NOT overwritten when coprocessor already answered
        self.host.put(self.it.SENT, 3)
        self.host.write(slot_at, pic.tobytes())
        _, entries_stock_eye = self.look(cam, stock_int, raw_cands, eyes_for=0)
        # eyes_for=0 writes (90, 50, 6, 6, 700, 110, 51, 6, 6, 650) at entry 0 +0x24
        self.assertEqual(entries_stock_eye[0][18:28], (90, 50, 6, 6, 700, 110, 51, 6, 6, 650))

        # Check whether fill_eyes wrote valid eyes into entry when stock had none
        eye_filled = any(e[22] != 0 or e[27] != 0 for e in entries_after)
        print(
            f'  [{run_name}] OK bit-exact! hash={rec["hash"]:#010x} boxes={len(rec["box"])} '
            f'places={len(rec["place"])} stock_faces={len(stock_int)} added={rec["added"]} '
            f'eye_filled={eye_filled} rec_eyes={rec["eyes"]}',
            flush=True,
        )

    def test_v2_5m_with_eye_e16_bit_exact(self):
        self._verify_model('v2_5m')

    def test_v2_9m_with_eye_e16_bit_exact(self):
        self._verify_model('v2_9m')


if __name__ == '__main__':
    unittest.main()
