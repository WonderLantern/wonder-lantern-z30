# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The call sites listed in sdk_entry_copy.py, found again with a disassembler, and builds without one."""
import struct
import subprocess
import sys
import unittest
from pathlib import Path

try:
    import capstone
    from capstone import arm
except ImportError:  # pragma: no cover
    capstone = None

from z30_extensions.container import extract_eg
from z30_extensions.features.research import sdk_entry_copy
from z30_extensions.features.research.sdk_entry_copy import CALL_OFFSETS, CODE_END, ENTRY, POOL_END
from z30_extensions.platform.z30_120 import BASE

ROOT = Path(__file__).resolve().parent.parent
FIRMWARE = ROOT / 'Z_30_0120.bin'


def _decode(read):
    """Follow control flow from ENTRY: only reachable instructions are code."""
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    md.detail = True
    code, data, work = {}, set(), [ENTRY]
    while work:
        at = work.pop()
        previous = []
        while at not in code:
            if not ENTRY <= at < CODE_END:
                raise ValueError(f'SDK entry copy: control flow leaves the copy at {at:#x}')
            ins = next(md.disasm(read(at, 4), at, 1), None)
            if ins is None:
                raise ValueError(f'SDK entry copy: cannot decode {at:#x}')
            code[at] = ins
            m, cond = ins.mnemonic, ins.cc not in (arm.ARM_CC_AL, arm.ARM_CC_INVALID)
            for op in ins.operands:
                if op.type == arm.ARM_OP_MEM and op.mem.base == arm.ARM_REG_PC and m not in ('tbb', 'tbh'):
                    word = ((ins.address + 4) & ~3) + op.mem.disp
                    data.update(range(word, word + 4))
            if m in ('tbb', 'tbh'):
                # Bound: cmp rN,#count; bhs default; tbb [pc,rN]
                guard = previous[-2:]
                if (len(guard) != 2 or guard[0].mnemonic != 'cmp' or guard[1].mnemonic != 'bhs'
                        or guard[0].operands[1].type != arm.ARM_OP_IMM):
                    raise ValueError(f'SDK entry copy: no cmp/bhs bound for the table at {at:#x}')
                count, width, table = guard[0].operands[1].imm, 1 if m == 'tbb' else 2, at + 4
                entries = read(table, count * width)
                for k in range(count):
                    step = entries[k] if width == 1 else struct.unpack_from('<H', entries, 2 * k)[0]
                    work.append(table + 2 * step)
                data.update(range(table, table + ((count * width + 1) & ~1)))
                break
            branch = (m in ('b', 'cbz', 'cbnz') or (m.startswith('b') and len(m) == 3 and cond)
                      or m.startswith('b.'))
            if branch and ins.operands and ins.operands[-1].type == arm.ARM_OP_IMM:
                work.append(ins.operands[-1].imm)
                if not cond and m not in ('cbz', 'cbnz'):
                    break
            ends = (not cond and ((m.startswith('pop') and 'pc' in ins.op_str) or m == 'bx'
                    or (m.startswith('ldr') and ins.op_str.startswith('pc'))
                    or (m.startswith('mov') and ins.op_str.startswith('pc'))))
            if ends:
                break
            previous.append(ins)
            at += ins.size
    overlap = [hex(a) for a, i in code.items() if any(b in data for b in range(a, a + i.size))]
    if overlap:
        raise ValueError(f'SDK entry copy: code and literal data overlap at {overlap[:4]}')
    return sorted(code.values(), key=lambda i: i.address)


class SdkEntryCopyTest(unittest.TestCase):
    def test_product_code_imports_no_disassembler(self):
        # The builder program ships none; thumb_reloc serves the opt-in Core API and tools/build_mod.py only.
        users = [p.name for p in (ROOT / 'src').rglob('*.py') if 'import capstone' in p.read_text(encoding='utf-8')]
        self.assertEqual(users, ['thumb_reloc.py'])
        code = ("import sys; sys.modules['capstone'] = None; "
                "import z30_extensions.gui, z30_extensions.card, z30_extensions.features.research.capture")
        subprocess.run([sys.executable, '-c', code], check=True, cwd=ROOT / 'src')

    def test_changed_bytes_are_refused(self):
        with self.assertRaises(ValueError):
            sdk_entry_copy._calls(bytes(POOL_END - ENTRY))

    @unittest.skipUnless(capstone and FIRMWARE.is_file(), 'needs capstone and the stock firmware')
    def test_listed_calls_match_the_control_flow(self):
        eg = extract_eg(FIRMWARE.read_bytes())
        read = lambda address, size: bytes(eg[address - BASE:address - BASE + size])
        found = [(i.address, int(i.op_str.lstrip('#'), 16), i.mnemonic == 'blx')
                 for i in _decode(read) if i.mnemonic in ('bl', 'blx')]
        self.assertEqual(len(found), len(CALL_OFFSETS))
        self.assertEqual(sdk_entry_copy._calls(read(ENTRY, POOL_END - ENTRY)), found)


if __name__ == '__main__':
    unittest.main()
