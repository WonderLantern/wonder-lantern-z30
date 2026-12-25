# SPDX-License-Identifier: MIT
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
