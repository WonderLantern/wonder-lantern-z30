# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""N-Log trial (research, card builds): the record-check branch encodes to the stock
continuation, and on top of m900 the settings-read hook answers only the forced key and
chains every other key to m900's hook."""
import struct, unittest
from pathlib import Path

try:
    import capstone
except ImportError:  # optional disassembler, used to sanity-check emitted bytes
    capstone = None

from z30_extensions.features.research import nlog_trial as nt

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'


def disasm(code, address):
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    return [(i.mnemonic, i.op_str) for i in md.disasm(code, address)]


@unittest.skipUnless(capstone, 'needs capstone')
class BranchTest(unittest.TestCase):
    def test_record_check_skip(self):
        self.assertEqual(nt.branch_w(nt.CHECK, nt.CHECK_CONTINUE), bytes.fromhex('00f016b8'))
        self.assertEqual(disasm(nt.branch_w(nt.CHECK, nt.CHECK_CONTINUE), nt.CHECK),
                         [('b.w', f'#{nt.CHECK_CONTINUE:#x}')])

    def test_backward_and_far(self):
        for site, target in ((0x10001000, 0x10000F00), (0x10000000, 0x10F00000)):
            self.assertEqual(disasm(nt.branch_w(site, target), site), [('b.w', f'#{target:#x}')])


@unittest.skipUnless(SOURCE.exists() and capstone, 'needs Z_30_0120.bin and capstone')
class PlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())

    def plan(self):
        from z30_extensions.plan import Plan
        return Plan(self.stock, tail_base=0x20000000, card=True)

    def edits(self, plan):
        from z30_extensions.platform.z30_120 import BASE
        return {BASE + e.offset: e for e in plan.edits}

    def test_chains_to_m900(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        m900 = plan.features['m900']['read_hook']
        nt.add(plan, '1b01')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 2)
        info = plan.features['nlog_trial']
        self.assertEqual((info['keys'], info['chained']), (['0x1b01'], m900))
        hook = int(info['hook'], 16) & ~1
        self.assertEqual(edits[nt.GETTER].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook | 1))
        self.assertEqual(edits[nt.CHECK].replacement, nt.branch_w(nt.CHECK, nt.CHECK_CONTINUE))
        code = plan.tail[hook - plan.tail_base:hook - plan.tail_base + nt.HOOK_SIZE]
        ins = disasm(code, hook)
        self.assertEqual(ins[0], ('movw', 'r2, #0x1b01'))
        self.assertEqual(ins[4:7], [('movs', 'r0, #1'), ('str', 'r0, [r1]'), ('bx', 'lr')])
        self.assertEqual(ins[7][0], 'ldr.w')
        literal = (hook + 0x10 + 4) & ~3
        self.assertEqual(struct.unpack_from('<I', plan.tail, literal - plan.tail_base)[0], int(m900, 16))

    def test_alone_replays_the_stock_prologue(self):
        plan = self.plan()
        nt.add(plan)
        info = plan.features['nlog_trial']
        self.assertIsNone(info['chained'])
        self.assertEqual(info['keys'], ['0x1b02'])
        hook = int(info['hook'], 16) & ~1
        ins = disasm(plan.tail[hook - plan.tail_base:hook - plan.tail_base + nt.HOOK_SIZE], hook)
        self.assertEqual(ins[7:11], [('push', '{r3, r4, r5, lr}'), ('mov', 'r4, r1'), ('movs', 'r1, #0'),
                                     ('str', 'r1, [r4]')])


class BothKeysTest(PlanTest):
    def test_both_answers_1b01_and_1b02(self):
        plan = self.plan()
        nt.add(plan, 'both')
        info = plan.features['nlog_trial']
        self.assertEqual(info['keys'], ['0x1b01', '0x1b02'])
        hook = int(info['hook'], 16) & ~1
        ins = disasm(plan.tail[hook - plan.tail_base:hook - plan.tail_base + nt.HOOK_SIZE], hook)
        self.assertEqual(ins[:7], [('movw', 'r2, #0x1b01'), ('uxth', 'r3, r0'), ('cmp', 'r3, r2'),
                                   ins[3], ('movw', 'r2, #0x1b02'), ('cmp', 'r3, r2'), ins[6]])
        self.assertEqual((ins[3][0], ins[6][0]), ('beq', 'bne'))
        self.assertEqual(ins[7:10], [('movs', 'r0, #1'), ('str', 'r0, [r1]'), ('bx', 'lr')])
        self.assertEqual(int(ins[3][1].lstrip('#'), 16), hook + 0x12)  # nl_on: movs r0,#1


@unittest.skipUnless(SOURCE.exists() and capstone, 'needs Z_30_0120.bin and capstone')
class V4Test(PlanTest):
    def test_v4_patches_real_nlog_pipeline(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        m900 = plan.features['m900']['read_hook']
        nt.add(plan, 'v4')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 5)
        info = plan.features['nlog_trial']
        self.assertEqual((info['mode'], info['keys'], info['forced_value'], info['chained']),
                         ('v4', ['0x146d'], 0, m900))
        hook = int(info['hook'], 16) & ~1
        self.assertEqual(edits[nt.GETTER].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook | 1))
        self.assertEqual(edits[nt.CHECK].replacement, nt.branch_w(nt.CHECK, nt.CHECK_CONTINUE))
        code = plan.tail[hook - plan.tail_base:hook - plan.tail_base + nt.HOOK_SIZE]
        ins = disasm(code, hook)
        self.assertEqual(ins[0], ('movw', 'r2, #0x146d'))
        self.assertEqual(ins[4:8], [('movs', 'r0, #0'), ('str', 'r0, [r1]'), ('movs', 'r0, #1'), ('bx', 'lr')])
        self.assertEqual(ins[8][0], 'ldr.w')
        self.assertEqual(disasm(edits[nt.IS_NLOG_HDMI_CALL].replacement, nt.IS_NLOG_HDMI_CALL),
                         [('bl', f'#{nt.IS_NLOG_MOVIE_CHECK:#x}')])
        self.assertEqual(disasm(edits[nt.IS_NLOG_CAP_CALL].replacement, nt.IS_NLOG_CAP_CALL),
                         [('b', '#0x10463b1e')])
        self.assertEqual(edits[nt.IS_NLOG_10BIT_CHK].replacement, nt.THUMB_NOP * 2)

    def test_v5_adds_isp_nlog_bpl_nops(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        m900 = plan.features['m900']['read_hook']
        nt.add(plan, 'v5')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 10)
        info = plan.features['nlog_trial']
        self.assertEqual((info['mode'], info['keys'], info['forced_value'], info['chained']),
                         ('v5', ['0x146d'], 0, m900))
        self.assertEqual(info['isp_nlog_bpl_nops'], [hex(a) for a, _, _ in nt.ISP_NLOG_BPL_GATES])
        for addr, stock_bytes, _ in nt.ISP_NLOG_BPL_GATES:
            self.assertEqual(edits[addr].expected, stock_bytes)
            self.assertEqual(edits[addr].replacement, nt.THUMB_NOP)

    def test_v6_adds_mipu_nlog_hooks_without_bpl_nops(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        m900 = plan.features['m900']['read_hook']
        nt.add(plan, 'v6')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 7)
        info = plan.features['nlog_trial']
        self.assertEqual((info['mode'], info['keys'], info['forced_value'], info['chained']),
                         ('v6', ['0x146d'], 0, m900))
        self.assertNotIn('isp_nlog_bpl_nops', info)
        for addr, _, _ in nt.ISP_NLOG_BPL_GATES:
            self.assertNotIn(addr, edits)
        hooks = info['mipu_nlog_hooks']
        hook1 = int(hooks['job_prep'], 16) & ~1
        hook2 = int(hooks['mipu_tbl'], 16) & ~1
        self.assertEqual(edits[nt.JOB_PREP_SITE].expected, nt.JOB_PREP_STOCK)
        self.assertEqual(edits[nt.JOB_PREP_SITE].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook1 | 1))
        self.assertEqual(edits[nt.MIPU_TBL_SITE].expected, nt.MIPU_TBL_STOCK)
        self.assertEqual(edits[nt.MIPU_TBL_SITE].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook2 | 1))
        ins1 = disasm(plan.tail[hook1 - plan.tail_base:hook1 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook1)
        ins2 = disasm(plan.tail[hook2 - plan.tail_base:hook2 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook2)
        self.assertEqual(ins1[:4], [('ldr', 'r4, [r0, #0x20]'), ('mov', 'r5, r0'),
                                    ('ldr', 'r3, [r0]'), ('str', 'r3, [r4]')])
        self.assertEqual(ins2[:2], [('mov', 'r4, r0'), ('ldr', 'r0, [r0, #0x28]')])
        self.assertTrue(int(hooks['diag'], 16) >= plan.tail_base)

    def test_v7_pure_mipu_nlog_hooks_only(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        m900 = plan.features['m900']['read_hook']
        getter_before = self.edits(plan)[nt.GETTER].replacement
        nt.add(plan, 'v7')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 3)  # m900 + 2 v7 hooks only
        self.assertEqual(edits[nt.GETTER].replacement, getter_before)
        self.assertEqual(edits[nt.GETTER].replacement, nt.OTHER_HOOK_PREFIX + struct.pack('<I', int(m900, 16)))
        for untouched in (nt.CHECK, nt.IS_NLOG_HDMI_CALL, nt.IS_NLOG_CAP_CALL, nt.IS_NLOG_10BIT_CHK):
            self.assertNotIn(untouched, edits)
        for addr, _, _ in nt.ISP_NLOG_BPL_GATES:
            self.assertNotIn(addr, edits)
        info = plan.features['nlog_trial']
        self.assertEqual((info['mode'], info['keys'], info['forced_value']), ('v7', [], None))
        hooks = info['mipu_nlog_hooks']
        hook1 = int(hooks['job_prep'], 16) & ~1
        hook2 = int(hooks['mipu_tbl'], 16) & ~1
        self.assertEqual(edits[nt.JOB_PREP_SITE].expected, nt.JOB_PREP_STOCK)
        self.assertEqual(edits[nt.JOB_PREP_SITE].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook1 | 1))
        self.assertEqual(edits[nt.MIPU_TBL_SITE].expected, nt.MIPU_TBL_STOCK)
        self.assertEqual(edits[nt.MIPU_TBL_SITE].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook2 | 1))
        ins1 = disasm(plan.tail[hook1 - plan.tail_base:hook1 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook1)
        ins2 = disasm(plan.tail[hook2 - plan.tail_base:hook2 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook2)
        self.assertEqual(ins1[:4], [('ldr', 'r4, [r0, #0x20]'), ('mov', 'r5, r0'),
                                    ('ldr', 'r3, [r0]'), ('str', 'r3, [r4]')])
        self.assertEqual(ins2[:2], [('mov', 'r4, r0'), ('ldr', 'r0, [r0, #0x28]')])
        self.assertTrue(int(hooks['diag'], 16) >= plan.tail_base)

    def test_v8_sets_static_rebuild_flag_in_mipu_hook(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v8')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 3)
        info = plan.features['nlog_trial']
        self.assertEqual((info['mode'], info['force_static_rebuild']), ('v8', True))
        hooks = info['mipu_nlog_hooks']
        hook2 = int(hooks['mipu_tbl'], 16) & ~1
        ins2 = disasm(plan.tail[hook2 - plan.tail_base:hook2 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook2)
        idx = ins2.index(('strb', 'r2, [r0, #8]'))
        self.assertEqual(ins2[idx + 1], ('strb', 'r2, [r4, #0x14]'))

    def test_v9_full_rebuild_and_mipu_log_bit_hook(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v9')
        edits = self.edits(plan)
        self.assertEqual(len(plan.edits), 4)
        info = plan.features['nlog_trial']
        self.assertEqual((info['mode'], info['force_static_rebuild']), ('v9', True))
        hooks = info['mipu_nlog_hooks']
        hook2 = int(hooks['mipu_tbl'], 16) & ~1
        hook3 = int(hooks['mipu_log_bit'], 16) & ~1
        ins2 = disasm(plan.tail[hook2 - plan.tail_base:hook2 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook2)
        idx = ins2.index(('strb', 'r2, [r0, #8]'))
        self.assertEqual(ins2[idx + 1], ('strh', 'r2, [r4, #0x14]'))
        self.assertEqual(edits[nt.MIPU_LOG_BIT_SITE].expected, nt.MIPU_LOG_BIT_STOCK)
        self.assertEqual(edits[nt.MIPU_LOG_BIT_SITE].replacement, nt.OUR_JUMP_PREFIX + struct.pack('<I', hook3 | 1))
        ins3 = disasm(plan.tail[hook3 - plan.tail_base:hook3 - plan.tail_base + nt.MIPU_HOOK_SIZE], hook3)
        self.assertIn(('strb.w', 'r0, [r1, #0xea]'), ins3)

    def test_v10_upload_and_hlg_controls(self):
        from z30_extensions.features.photo import long_exposure
        for mode in ('v10', 'v10b'):
            plan = self.plan()
            long_exposure.add(plan)
            nt.add(plan, mode)
            hooks = plan.features['nlog_trial']['mipu_nlog_hooks']
            edits = self.edits(plan)
            self.assertNotIn(nt.MIPU_LOG_BIT_SITE, edits)

            def code(name):
                addr = int(hooks[name], 16) & ~1
                offset = addr - plan.tail_base
                return disasm(plan.tail[offset:offset + nt.MIPU_HOOK_SIZE], addr)

            tbl = code('mipu_tbl')
            idx = tbl.index(('strb', 'r2, [r0, #8]'))
            if mode == 'v10b':
                self.assertNotIn(nt.UPLOAD_SITE, edits)
                self.assertEqual(tbl[idx-1], ('movs', 'r2, #2'))
                self.assertEqual(tbl[idx+1:idx+3], [('movs', 'r2, #1'), ('strh', 'r2, [r4, #0x14]')])
            else:
                self.assertEqual(edits[nt.UPLOAD_SITE].expected, nt.UPLOAD_STOCK)
                self.assertEqual(tbl[idx+1], ('strh', 'r2, [r4, #0x14]'))
                upload = code('upload')
                self.assertEqual(edits[nt.UPLOAD_SITE].replacement[:4], bytes.fromhex('dff800f0'))
                self.assertIn(('cmp', 'lr, r3'), upload)
                self.assertIn(('str', 'r1, [r2, r0]'), upload)
                self.assertIn(('bx', 'lr'), upload)
                self.assertIn(('movs', 'r1, #1'), upload)

    def test_no_hook_over_mipu_clear_loop_entry(self):
        from z30_extensions.platform.z30_120 import BASE
        from z30_extensions.features.photo import long_exposure
        # BLT at 0x101c052c returns to the LDR inside the rejected v11 window.
        start = 0x101c052c - BASE
        self.assertEqual(disasm(self.stock[start:start+2], BASE + start), [('blt', '#0x101c0522')])
        for mode in ('v9', 'v10', 'v10b', 'v11', 'v12', 'v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20'):
            plan = self.plan()
            long_exposure.add(plan)
            nt.add(plan, mode)
            for address, edit in self.edits(plan).items():
                self.assertFalse(address < 0x101c0522 < address + len(edit.replacement))

    def test_v11_changes_only_data_literal_and_lut13(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        previous = set(self.edits(plan))
        nt.add(plan, 'v11')
        edits = self.edits(plan)
        self.assertEqual(set(edits) - previous, {nt.JOB_PREP_SITE, nt.MIPU_TBL_SITE, 0x101c058c})
        literal = edits[0x101c058c]
        self.assertEqual(literal.expected, struct.pack('<I', 0x11801130))
        offset = struct.unpack('<I', literal.replacement)[0] - plan.tail_base
        self.assertEqual(offset % 4, 0)
        pair = plan.image.read(0x11801130, 128)
        self.assertEqual(plan.tail[offset:offset+128], pair[:52] + pair[116:120] + pair[56:])
        self.assertEqual(plan.image.read(0x101c0502, 2), bytes.fromhex('2249'))

    def test_v12_uses_hlg_gamma_but_stock_nlog_lut13(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        previous = set(self.edits(plan))
        nt.add(plan, 'v12')
        edits = self.edits(plan)
        self.assertEqual(set(edits) - previous, {nt.JOB_PREP_SITE, nt.MIPU_TBL_SITE, 0x101c058c})
        offset = struct.unpack('<I', edits[nt.BUNDLE_LITERAL].replacement)[0] - plan.tail_base
        pair = plan.image.read(0x11801130, 128)
        self.assertEqual(plan.tail[offset:offset+128], pair[:36] + pair[100:104] + pair[40:])

    def test_v13_gamma_floor(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        previous = set(self.edits(plan))
        nt.add(plan, 'v13')
        edits = self.edits(plan)
        self.assertEqual(set(edits) - previous, {nt.JOB_PREP_SITE, nt.MIPU_TBL_SITE, nt.BUNDLE_LITERAL})
        offset = struct.unpack('<I', edits[nt.BUNDLE_LITERAL].replacement)[0] - plan.tail_base
        pair = plan.tail[offset:offset+128]
        orig = plan.image.read(nt.NLOG_BUNDLE, 128)
        self.assertEqual(pair[:36] + pair[40:], orig[:36] + orig[40:])
        start = struct.unpack_from('<I', pair, 36)[0] - plan.tail_base
        stock = struct.unpack('<1230H', plan.image.read(0x117fb322, 2460))
        actual = struct.unpack_from('<1230H', plan.tail, start)
        self.assertEqual(actual, tuple(max(v, 12288) for v in stock))

    def test_v14_copy_trace(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v14')
        hooks = plan.features['nlog_trial']['mipu_nlog_hooks']
        hook = int(hooks['copy_hook'], 16) & ~1
        offset = hook - plan.tail_base
        self.assertEqual(plan.tail[offset:offset+34], nt.COPY_STOCK[:-2])
        self.assertEqual(self.edits(plan)[nt.COPY_SITE].replacement,
                         bytes.fromhex('dff800f0') + struct.pack('<I', hook | 1))
        self.assertEqual(hook - int(hooks['trace'], 16), nt.TRACE_SIZE)
        self.assertEqual(disasm(nt.COPY_STOCK, nt.COPY_SITE)[-2], ('blo', '#0x1011e73e'))

    def test_v15_clips_all_six_curves(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v15')
        hooks = plan.features['nlog_trial']['mipu_nlog_hooks']
        self.assertIn('trace', hooks)
        offset = int(hooks['gamma_copy'], 16) - plan.tail_base
        actual = struct.unpack_from('<1230H', plan.tail, offset)
        for i in range(6):
            curve = actual[205*i:205*(i+1)]
            self.assertEqual((curve[0], curve[-1]), (12288, 16384))
            self.assertEqual(sorted(curve), list(curve))

    def test_v16_replays_control_stores(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v16')
        edits = self.edits(plan)
        self.assertIn('controls', plan.features['nlog_trial']['mipu_nlog_hooks'])
        for site, (stock, base, unit, value, ret) in nt.CONTROL_WRITES.items():
            expected = bytes.fromhex(stock)
            store = expected[:-2] if ret else expected
            self.assertEqual(disasm(store, site)[-1], ('str', f'r{value}, [r{base}, r{unit}]'))
            hook = struct.unpack_from('<I', edits[site].replacement, 4)[0] - 1
            offset = hook - plan.tail_base
            self.assertEqual(plan.tail[offset:offset+len(store)], store)
            self.assertEqual(site % 4, 0)

    def test_v17_keeps_stock_flags_after_prime(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v17')
        hooks = plan.features['nlog_trial']['mipu_nlog_hooks']
        self.assertIn('controls', hooks)
        addr = int(hooks['mipu_tbl'], 16) & ~1
        offset = addr - plan.tail_base
        ops = disasm(plan.tail[offset:offset+nt.MIPU_HOOK_SIZE], addr)
        idx = ops.index(('strh', 'r2, [r4, #0x14]'))
        self.assertEqual(ops[idx-1][0], 'cbnz')
        self.assertEqual(ops[idx-2], ('ldr', 'r1, [r1]'))

    def test_v18_changes_only_mode_hook(self):
        from z30_extensions.features.photo import long_exposure
        plans = []
        for mode in ('v16', 'v18'):
            plan = self.plan()
            long_exposure.add(plan)
            nt.add(plan, mode)
            plans.append(plan)
        a, b = plans
        offset = struct.unpack_from('<I', self.edits(b)[nt.UPLOAD_SITE].replacement, 4)[0] - b.tail_base - 1
        self.assertEqual(a.tail[:offset], b.tail[:offset])
        self.assertEqual(a.tail[offset+128:], b.tail[offset+128:])
        self.assertNotEqual(a.tail[offset:offset+128], b.tail[offset:offset+128])

    def test_v19_selects_existing_bit15_path(self):
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v19')
        edit = self.edits(plan)[nt.ENABLE_SITE]
        self.assertEqual(edit.expected, nt.ENABLE_STOCK)
        self.assertIn(0x1011c5f0, self.edits(plan))
        hook = int(plan.features['nlog_trial']['mipu_nlog_hooks']['enable_test'], 16)
        self.assertEqual(edit.replacement, bytes.fromhex('dff800f0') + struct.pack('<I', hook))
        offset = hook - 1 - plan.tail_base
        code = plan.tail[offset:offset+64]
        self.assertIn(struct.pack('<I', 0x100c97f9), code)
        self.assertIn(struct.pack('<I', nt.ENABLE_SITE + 9), code)

    def test_v20_combines_only_the_two_controls(self):
        from z30_extensions.features.photo import long_exposure
        tails = {}
        for mode in ('v18', 'v19', 'v20'):
            plan = self.plan()
            long_exposure.add(plan)
            nt.add(plan, mode)
            tails[mode] = bytes(plan.tail)
        site = self.edits(plan)[nt.UPLOAD_SITE]
        offset = struct.unpack_from('<I', site.replacement, 4)[0] - 1 - plan.tail_base
        self.assertEqual(tails['v20'], tails['v19'][:offset] + tails['v18'][offset:offset+128]
                         + tails['v19'][offset+128:])

    def test_v21_init_params_trace(self):
        from z30_extensions.assembly import jump
        from z30_extensions.features.photo import long_exposure
        plan = self.plan()
        long_exposure.add(plan)
        nt.add(plan, 'v21')
        edit = self.edits(plan)[nt.APPLY_INIT_SITE]
        self.assertEqual(edit.expected, nt.APPLY_INIT_STOCK)
        hooks = plan.features['nlog_trial']['mipu_nlog_hooks']
        hook = int(hooks['init_hook'], 16)
        init_log = int(hooks['init_log'], 16)
        self.assertIsNone(hooks['init_chained'])
        self.assertEqual(edit.replacement, jump(nt.APPLY_INIT_SITE, hook, len(nt.APPLY_INIT_STOCK)))
        try:
            from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
            from unicorn import arm_const as ac
        except ImportError:
            return
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        # Map tail, movie mode/diag page, stack, dev/params DDR, and stop sentinel pages.
        tail_base = plan.tail_base
        mu.mem_map(tail_base, 0x100000)
        mu.mem_write(tail_base, bytes(plan.tail))
        mu.mem_map(0xC2501000, 0x1000)
        mu.mem_write(0xC2501718, struct.pack('<I', 2))
        mu.mem_map(0xC2300000, 0x10000)
        mu.mem_map(0x100C9000, 0x1000)
        mu.mem_map(0x22000000, 0x1000)
        # Fake dev with unit=0 at +4
        dev = 0xC2301000
        mu.mem_write(dev + 4, b'\x00')
        # Fake params[0x00..0xd3] and sub-blocks
        params = 0xC2302000
        sub_base = 0xC2303000
        expected_subs = {}
        cur = sub_base
        for idx, (off, nwords) in enumerate(nt.INIT_SUB_DESCS):
            if off == 0x04:
                mu.mem_write(params + off, struct.pack('<I', 0xdeadbeef))
                expected_subs[(off, nwords)] = bytes(nwords * 4)
            else:
                pat = b''.join(struct.pack('<I', 0xA0000000 | (idx << 12) | w) for w in range(nwords))
                mu.mem_write(cur, pat)
                mu.mem_write(params + off, struct.pack('<I', cur))
                expected_subs[(off, nwords)] = pat
                cur += (nwords * 4 + 0x10) & ~0xF
        sp_init = 0x22000F00
        sentinel_lr = 0x100C9FB3
        # Case 1: init call (r2=1, unit=0)
        mu.reg_write(ac.UC_ARM_REG_R0, dev)
        mu.reg_write(ac.UC_ARM_REG_R1, params)
        mu.reg_write(ac.UC_ARM_REG_R2, 1)
        mu.reg_write(ac.UC_ARM_REG_R3, 0x12345678)
        mu.reg_write(ac.UC_ARM_REG_R4, 0x11111111)
        mu.reg_write(ac.UC_ARM_REG_R5, 0x55555555)
        mu.reg_write(ac.UC_ARM_REG_R6, 0x22222222)
        mu.reg_write(ac.UC_ARM_REG_R7, 0x33333333)
        mu.reg_write(ac.UC_ARM_REG_R8, 0x44444444)
        mu.reg_write(ac.UC_ARM_REG_SP, sp_init)
        mu.reg_write(ac.UC_ARM_REG_LR, sentinel_lr)
        mu.emu_start(hook, nt.APPLY_INIT_RESUME, count=2000)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_PC), nt.APPLY_INIT_RESUME)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R4), dev)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R5), params)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R7), 0)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R0), dev)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R1), params)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R2), 1)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_R3), 0x12345678)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_SP), sp_init - 24)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_LR), sentinel_lr)
        hdr = struct.unpack('<8I', mu.mem_read(init_log, 32))
        self.assertEqual(hdr[:6], (1, 1, 1, 0, 0, 0))
        slot0 = bytes(mu.mem_read(init_log + 32, nt.INIT_LOG_SLOT_SIZE))
        self.assertEqual(struct.unpack_from('<8I', slot0, 0),
                         (1, 0, 1, 0x12345678, sentinel_lr, 2, 0, params))
        self.assertEqual(slot0[0x20:0xF4], bytes(mu.mem_read(params, 212)))
        pos = 0xF4
        for off, nwords in nt.INIT_SUB_DESCS:
            self.assertEqual(slot0[pos:pos + nwords * 4], expected_subs[(off, nwords)])
            pos += nwords * 4
        self.assertEqual(pos, nt.INIT_LOG_SLOT_SIZE)
        # Case 2: per-frame call (r2=0, unit=0, params[0x00..0x24]=0)
        mu.mem_write(params, bytes(40))
        mu.reg_write(ac.UC_ARM_REG_R0, dev)
        mu.reg_write(ac.UC_ARM_REG_R1, params)
        mu.reg_write(ac.UC_ARM_REG_R2, 0)
        mu.reg_write(ac.UC_ARM_REG_R3, 0)
        mu.reg_write(ac.UC_ARM_REG_LR, 0x100C9FC3)
        mu.reg_write(ac.UC_ARM_REG_SP, sp_init)
        mu.emu_start(hook, nt.APPLY_INIT_RESUME, count=2000)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_PC), nt.APPLY_INIT_RESUME)
        self.assertEqual(mu.reg_read(ac.UC_ARM_REG_SP), sp_init - 24)
        hdr2 = struct.unpack('<8I', mu.mem_read(init_log, 32))
        self.assertEqual(hdr2, (2, 1, 1, 0, 1, 0, 0x100C9FC3, 0))
        self.assertEqual(bytes(mu.mem_read(init_log + 32, nt.INIT_LOG_SLOT_SIZE)), slot0)
        slot8 = bytes(mu.mem_read(init_log + 32 + 8 * nt.INIT_LOG_SLOT_SIZE, nt.INIT_LOG_SLOT_SIZE))
        self.assertEqual(struct.unpack_from('<2I', slot8, 0), (2, 0))

    def test_v21_chains_ahead_of_photo_lut_hook(self):
        from z30_extensions.assembly import jump
        plan = self.plan()
        prev = 0x20005000
        plan.edit(nt.APPLY_INIT_SITE, jump(nt.APPLY_INIT_SITE, prev, len(nt.APPLY_INIT_STOCK)),
                  'fake photo_lut MIPU_APPLY hook', nt.APPLY_INIT_STOCK)
        nt.add(plan, 'v21')
        hooks = plan.features['nlog_trial']['mipu_nlog_hooks']
        self.assertEqual(hooks['init_chained'], hex(prev | 1))
        edit = self.edits(plan)[nt.APPLY_INIT_SITE]
        self.assertEqual(edit.replacement, jump(nt.APPLY_INIT_SITE, int(hooks['init_hook'], 16),
                                                len(nt.APPLY_INIT_STOCK)))
