# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Replay code for the stock Thumb instructions a hook jump displaces (shared hooks, Core API v7).

replay(site, code) is position-independent Thumb assembly that does what CODE did at SITE and
then continues at SITE + len(CODE): PC-relative instructions become absolute (bl -> blx r12,
adr / ldr literal -> movw/movt), everything else is copied as is. Branches out of the window,
IT blocks and other uses of PC are refused: such a site cannot be shared.
"""
import capstone
from capstone import arm

from .assembly import assemble, constant as c

REPLAY_BYTES = 64

_cs = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
_cs.detail = True


def _pc_base(address):
    return (address + 4) & ~3


def replay(site, code, back=True):
    """Assembly source (assemble at a 4-aligned address; copy to a 4-aligned buffer). BACK:
    end with a jump to SITE + len(CODE); without it the code just ends (padded to 4 bytes)."""
    out, end = [], site
    for insn in _cs.disasm(bytes(code), site):
        end = insn.address + insn.size
        name, ops = insn.mnemonic, insn.operands
        regs = lambda: [insn.reg_name(o.reg) for o in ops if o.type == arm.ARM_OP_REG]
        if name in ('bl', 'blx') and ops and ops[0].type == arm.ARM_OP_IMM:
            target = ops[0].imm
            out.append(c('r12', target | 1 if name == 'bl' else target & ~3) + 'blx r12;')
        elif name == 'adr':
            out.append(c(regs()[0], _pc_base(insn.address) + ops[1].imm))
        elif name.startswith('ldr') and len(ops) == 2 and ops[1].type == arm.ARM_OP_MEM and \
                insn.reg_name(ops[1].mem.base) == 'pc':
            rd = regs()[0]
            if rd in ('pc', 'sp') or name not in ('ldr', 'ldr.w'):
                raise ValueError(f'{insn.address:#x}: {insn.mnemonic} {insn.op_str} cannot be replayed')
            out.append(c(rd, _pc_base(insn.address) + ops[1].mem.disp) + f'ldr {rd},[{rd}];')
        elif (name.split('.')[0] in ('b', 'bx', 'cbz', 'cbnz', 'tbb', 'tbh') or name.startswith('it')
              or (name.startswith('b') and len(name.split('.')[0]) == 3 and name[1:3] in _CONDS)
              or 'pc' in insn.op_str):
            raise ValueError(f'{insn.address:#x}: {insn.mnemonic} {insn.op_str} cannot be replayed')
        else:
            raw = insn.bytes
            out.append(''.join(f'.hword {int.from_bytes(raw[i:i + 2], "little"):#06x};'
                               for i in range(0, len(raw), 2)))
    if end != site + len(code):
        raise ValueError(f'{site:#x}: the displaced bytes do not end on an instruction boundary')
    body = ''.join(out) + '.balign 4;'
    return body + f'ldr.w pc,[pc,#0];.word {end | 1};' if back else body


_CONDS = ('eq', 'ne', 'cs', 'hs', 'cc', 'lo', 'mi', 'pl', 'vs', 'vc', 'hi', 'ls', 'ge', 'lt', 'gt', 'le')


def replay_bytes(site, code):
    """The assembled replay without its jump back (Core appends one), a multiple of 4 bytes."""
    marker = b'WLHK'
    raw = assemble(replay(site, code, back=False) + '.word 0x4B484C57;', 0, REPLAY_BYTES)
    for at in range(0, REPLAY_BYTES - 3, 4):
        if raw[at:at + 4] == marker:
            if at > REPLAY_BYTES - 8:
                raise ValueError(f'{site:#x}: replay too long')
            return raw[:at]
    raise ValueError(f'{site:#x}: replay too long')
