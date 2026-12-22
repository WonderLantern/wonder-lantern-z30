# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""A private copy of the Z30 C 1.20 SDK capture entry 0x1020A630 without its AF gate.

While the shutter is half pressed the AF state block 0xC23A63C0 (+0, +0x8C) is
non-zero and the stock entry answers 0x1D at 0x1020A722-0x1020A734
(pre-jpeg4 camera trace, AF-S). The JPEG pre-capture controller starts its burst
during the half press it owns, so it calls this copy instead, in which the two AF
getter calls (0x1006316E, 0x10063166) read 0. The stock entry is not edited: a ROM
hook there would start with a call (live-patch race), and every other caller keeps
the stock gate. The Z7II pre-capture plugin copies its SDK entry the same way.

The copy takes [ENTRY, POOL_END): the function and the literal pools it reads.
Literal words and tbb tables are found first and skipped, so data is never decoded
as code, and the decoded instructions must tile [ENTRY, CODE_END) exactly. Every
BL/BLX leaves the copy through an 8-byte veneer (ldr.w pc), so lr still points into
the copy. Internal branches, tbb tables and literal loads are PC-relative and stay
valid in the copy. Nothing in it depends on the copy's address, so card links at
different bases produce the same bytes.
"""
import struct

import capstone
from capstone import arm

from ...assembly import jump
from ...platform.z30_120 import BASE

ENTRY, CODE_END, POOL_END = 0x1020A630, 0x1020AB86, 0x1020ACE8
AF_CALLS = {0x1020A722: 0x1006316E, 0x1020A728: 0x10063166}
ZERO_R0 = bytes.fromhex('0020 00bf')   # movs r0,#0; nop (replaces a 4-byte BL)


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


def _bl(site, target):
    offset = target - (site + 4)
    if offset & 1 or not -(1 << 24) <= offset < (1 << 24):
        raise ValueError(f'BL from {site:#x} to {target:#x} out of range')
    s = (offset >> 24) & 1
    i1, i2 = (offset >> 23) & 1, (offset >> 22) & 1
    j1, j2 = (~i1 ^ s) & 1, (~i2 ^ s) & 1
    hi = 0xF000 | (s << 10) | ((offset >> 12) & 0x3FF)
    lo = 0xD000 | (j1 << 13) | (j2 << 11) | ((offset >> 1) & 0x7FF)
    return struct.pack('<HH', hi, lo)


def add(plan):
    """Put the copy in the plan's tail; returns its Thumb entry address (| 1)."""
    for edit in plan.edits:
        start = BASE + edit.offset
        if start < POOL_END and ENTRY < start + len(edit.expected):
            raise ValueError(f'SDK entry copy: an edit at {start:#x} overlaps the copied range')
    read = lambda address, size: plan.image.read(address, size)
    code = _decode(read)
    calls = [i for i in code if i.mnemonic in ('bl', 'blx')]
    target = lambda i: int(i.op_str.lstrip('#'), 16)
    inside = lambda t: ENTRY <= t < CODE_END   # calls within the copy stay relative
    targets = sorted({target(i) for i in calls if i.address not in AF_CALLS and not inside(target(i))})
    for site, getter in AF_CALLS.items():
        call = next((i for i in calls if i.address == site), None)
        if call is None or int(call.op_str.lstrip('#'), 16) != getter:
            raise ValueError(f'SDK entry copy: {site:#x} is not the AF getter call {getter:#x}')
    body = bytearray(read(ENTRY, POOL_END - ENTRY))
    size = (len(body) + 3) & ~3
    copy = plan.alloc(bytes(size + 8 * len(targets)))
    if copy & 3:
        raise ValueError('SDK entry copy must be word aligned')
    body += bytes(size - len(body))
    veneer = {}
    for n, address in enumerate(targets):
        site = copy + size + 8 * n
        code_bytes = jump(site, address)
        # BL targets are Thumb; BLX immediate targets are ARM (bit 0 clear).
        if any(i.mnemonic == 'blx' and target(i) == address for i in calls):
            code_bytes = code_bytes[:4] + struct.pack('<I', address & ~1)
        veneer[address] = site
        body += code_bytes
    for i in calls:
        at = i.address - ENTRY
        if i.address in AF_CALLS:
            body[at:at + 4] = ZERO_R0
        elif not inside(target(i)):
            if i.mnemonic == 'blx':
                body[at:at + 4] = _bl(copy + at, veneer[target(i)])   # Thumb BL to the veneer
            else:
                body[at:at + 4] = _bl(copy + at, veneer[target(i)])
    plan.put(copy, bytes(body))
    plan.features['sdk_entry_copy'] = dict(address=copy | 1, calls=len(calls), veneers=len(targets),
                                           bytes=len(body), af_calls=[hex(a) for a in AF_CALLS])
    return copy | 1
