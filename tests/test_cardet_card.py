# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test of the cardet WL.PATCH on the resident card loader.

Boots the real resident loader with the real patch (a synthetic CDT1 model, so the test does
not need the trained export), checks that it loads and arms the hook cell, sends whole-frame
detections through the patched mailbox send site, then reads the log back through the patched
PTP 0x9FF7 handler exactly as tools/read_cardet.py does and recomputes every run.
"""
import runpy
import shutil
import struct
import sys
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC
    import keystone  # noqa: F401
    import torch  # noqa: F401
except ImportError:
    Uc = None

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
sys.path.insert(0, str(ROOT / 'research' / 'detect'))
FRAME = 0x8B000000                # a 384 x 256 detector frame in the image DRAM
DETECT = 0xC5102000               # whole-frame detection parameter block


@unittest.skipUnless(Uc and SOURCE.exists() and shutil.which('arm-none-eabi-gcc'),
                     'needs unicorn, keystone, torch, arm-none-eabi-gcc and Z_30_0120.bin')
class CardetCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import cardet
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import cardet_card
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}
        cls.model = cardet.pack(cardet.synthetic_layers(1))
        cls.patch, cls.features = cardet_card.build_patch(cls.eg, cls.resident, model=cls.model)
        cls.blob = card.pack(cls.patch)

    def boot(self):
        from tests.test_dsp_log_card import DspLogCardTests
        from tests.test_card_loader import POOL
        helper = DspLogCardTests()
        helper.blob, helper.resident, helper.functions = self.blob, self.resident, self.functions
        cam = helper.boot()
        cam.uc.mem_map(FRAME + 0x200000, 0x100000)   # helper maps 2 MiB of image DRAM at FRAME
        cam.uc.reg_write(UC_ARM_REG_C1_C0_2, cam.uc.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
        cam.uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.assertGreater(POOL, 0)
        return helper, cam

    @staticmethod
    def send(cam, cmd, p1):
        """The mailbox send entry with room for one inference (the helper stops at 1M instructions)."""
        from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_LR, UC_ARM_REG_SP
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.modules.dsp_hook import SEND, SEND_RETURN
        from tests.test_dsp_log_card import RET_STOP
        for reg, v in ((UC_ARM_REG_R0, cmd), (UC_ARM_REG_R1, p1), (UC_ARM_REG_R2, 0),
                       (UC_ARM_REG_LR, RET_STOP | 1), (UC_ARM_REG_SP, 0xE0010000 - 0x100)):
            cam.uc.reg_write(reg, v)
        from unicorn.arm_const import UC_ARM_REG_PC
        cam.uc.emu_start((SEND + cl.ALIAS) | 1, SEND_RETURN, count=100_000_000)
        assert cam.uc.reg_read(UC_ARM_REG_PC) == SEND_RETURN, 'send hook did not return to the stock code'

    def test_loads_runs_and_reads_back(self):
        import cardet
        from z30_extensions.features.modules.dsp_hook import DSP_CELL
        from tests.test_cardet import frame
        helper, cam = self.boot()
        self.assertTrue(helper.log.startswith('WL.PATCH S=01 '), helper.log)
        self.assertNotEqual(struct.unpack('<I', cam.uc.mem_read(DSP_CELL, 4))[0], 0)
        # a 384 x 256 frame; the detector reads 320 x 228 from column 32, row 14
        img, raw = frame(5, 384, 256, 384)
        cam.uc.mem_write(FRAME, raw)
        det = [0] * 32
        det[1], det[4], det[6], det[7] = FRAME + 14 * 384 + 32, 384, 228, 320
        cam.uc.mem_write(DETECT, struct.pack('<32I', *det))
        for _ in range(5):                                       # before START_US: probed only
            helper.now[0] += 33_000
            self.send(cam, 0x9100, DETECT)
        helper.now[0] += 31_000_000
        for k in range(61):
            helper.now[0] += 33_000
            self.send(cam, 0x9100 if k % 2 == 0 else 0x92C0, DETECT)
            self.send(cam, 0x9140, DETECT)                       # not a whole-frame detection
        bad_blk = 0xC5103000
        cam.uc.mem_write(bad_blk, struct.pack('<32I', *([0] * 32)))     # width 0: rejected
        for _ in range(60):
            self.send(cam, 0x9100, bad_blk)
        reader = runpy.run_path(str(ROOT / 'tools' / 'read_cardet.py'), run_name='reader')
        data = reader['read_log'](lambda off, n: helper.trace(cam, off, n) if n else b'')
        h, recs, bad = cardet.check_log(data, self.model)
        # after the delay: detections 0 and 60 run; the bad blocks are seen 61..120, 120 is rejected
        self.assertEqual((h['seen'], h['runs'], h['nrec'], h['rejects'], h['overlaps'], h['failures']),
                         (121, 2, 2, 1, 0, 0))
        self.assertEqual([r['seen'] for r in recs], [0, 60])
        self.assertEqual([r['cmd'] for r in recs], [0x9100, 0x9100])
        self.assertEqual(bad, [])
        for r in recs:
            self.assertEqual((r['addr'], r['w'], r['h'], r['stride']), (FRAME + 14 * 384 + 32, 320, 228, 384))
            region = img[14:14 + 228, 32:32 + 320]
            self.assertTrue((r['image'] == cardet.prep_reference(region)).all())
            self.assertGreater(len(r['boxes']), 0)
        # probe: 32 detection sends, then 32 other calls. Unicorn runs in SVC; its CP15 CPACR reads
        # 0, so the probe must skip the FPEXC read (0xFFFFFFFE) rather than fault
        self.assertEqual((h['nprobe'], h['stage'], h['flags']), (64, 0, 0))
        det, other = h['probes'][:32], h['probes'][32:]
        self.assertEqual(len(other), 32)
        self.assertTrue(all(p['kind'] == 0 and p['w0'] in (0x9100, 0x92C0) for p in det))
        self.assertTrue(all(p['w0'] == 0x9140 for p in other))
        self.assertTrue(all(p['cpsr'] & 0x1F == 0x13 for p in h['probes']))
        self.assertTrue(all(p['fpexc'] == (0x40000000 if (p['cpacr'] >> 20) & 3 else 0xFFFFFFFE)
                            for p in h['probes']))
        self.assertEqual(h['t_load_us'] > 0, True)
        report = cardet.log_report(h, recs, bad)
        self.assertIn('SVC', report)
        self.assertIn('2 match, 0 differ', report)

    def test_patch_shape(self):
        names = [e.name for e in self.patch.edits]
        self.assertEqual(names[:3], ['dsp-mailbox-send-hook', 'dsp-mailbox-reply-hook', 'dsp-publish-hook'])
        self.assertEqual(len(self.patch.init), 1)
        self.assertEqual(int(self.features['cardet']['model'], 16) % 8, 0)
        self.assertEqual(int(self.features['cardet']['code'], 16) % 8, 0)


if __name__ == '__main__':
    unittest.main()
