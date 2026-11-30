# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
"""Peek/poke one 32-bit register, keeping every `ptp_xfer` operation.

`0x9FF7` normally returns a slice of a read-only window (ReadTrace).  This
feature keeps that PTP record and replaces the body behind it with
``Poke32(address, value)``: the value is written, the same address is read back,
and the four bytes actually present after the write are returned.

That makes the opcode a "does this register accept writes?" probe -- a write
that does not stick comes back as the old value, which is exactly what a
read-only pad-status register does.

Passing ``0xFFFFFFFF`` as the value skips the write and only returns the four
bytes at that address, so the same opcode also works as a plain 32-bit read.
``0xFFFFFFFE`` skips the load as well and returns a fixed ``0xDEADBEEF``, which
isolates a fault in the read-back from one in the reply path.

`ptp_xfer` (0x9FF2..0x9FF6) is still bundled: this module reuses its operation
table, state block and helper addresses, and a WL.PATCH must always carry it.

Usage:
  python tools/build_poke.py --source Z_30_0120.bin --resident-dir output/full-ptp-xfer-mark --output "$env:TEMP\\poke"
  python tools/poke32.py 0x0428201C 0x0000C208
"""
from ...assembly import assemble, constant as c, invoke as n
from ... import card
from . import ptp_xfer as px

OP_POKE = px.OP_TRACE
POKE_SIZE = 224

# px.add() wants a trace window even though this feature replaces the body that
# would read it, so hand it the data buffer; it is never dereferenced.
UNUSED_TRACE = (px.DATA_BUFFER, 4)

# Six registers are pushed on purpose: AAPCS wants SP 8-byte aligned at every
# call, and the `sub sp,#8` below then keeps it aligned for CACHE_CLEAN,
# SEND_DATA and RESPOND.  Pushing five registers leaves SP 4-byte aligned and the
# camera takes a fault inside those helpers (a misaligned LDRD/STRD traps even
# when unaligned word access is allowed), which shows up as a reset mid-command.
_BODY = f'''
    push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
    ldr r0,[r4]; subs r0,#12; lsrs r0,#2; cmp r0,#2; blo pk_bad;
    ldr r5,[r4,#12];
    ldr r6,[r4,#16];
    adds r0,r6,#2; beq pk_nold;
    adds r0,r6,#1; beq pk_read;
    str r6,[r5];
    dsb sy;
pk_read:
    ldr r7,[r5];
    b pk_send;
pk_nold:
    {c('r7', 0xDEADBEEF)};
pk_send:
    {c('r6', px.DATA_BUFFER)}
    str r7,[r6];
    mov r0,r6; movs r1,#4; {n(px.CACHE_CLEAN)}
    mov r0,r4; mov r1,r6; movs r2,#4; mvn r3,#0; {n(px.SEND_DATA)}
    movw r1,#{px.OK}; cmp r0,#0; bne pk_resp;
    movw r1,#{px.INCOMPLETE}; b pk_resp;
pk_bad:
    movw r1,#{px.INVALID_PARAMETER};
pk_resp:
    movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
    movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
'''


def add(plan):
    """Add ptp_xfer plus Poke32 on 0x9FF7."""
    info = px.add(plan, trace=UNUSED_TRACE)
    target = int(info['functions']['read_trace'], 16) & ~1
    src = '\n'.join(line.split('//', 1)[0].strip()
                    for line in _BODY.splitlines()
                    if line.split('//', 1)[0].strip())
    plan.put(target, assemble(src, target, POKE_SIZE))
    plan.features['poke'] = dict(opcode=hex(OP_POKE), function=hex(target | 1),
                                 writes=True,
                                 note='0x9FF7 became Poke32(address, value) -> readback')
    return plan.features['poke']


def build_patch(source, resident):
    """Build a standalone WL.PATCH (ptp_xfer + Poke32) at all three link bases."""
    from ...plan import Plan
    links = {}
    for link_base in (card.LINK_BASE,) + card.CHECK_BASES:
        p = Plan(source, tail_base=link_base, card=True)
        add(p)
        links[link_base] = p
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    tail_relocs = card.find_relocs(first.tail, second.tail, delta, 'poke')
    edits = []
    for e1, e2 in zip(first.edits, second.edits):
        relocs = card.find_relocs(e1.replacement, e2.replacement, delta, e1.name)
        edits.append(card.CardEdit(card.runtime_address(e1.offset, len(e1.expected)),
                                   e1.expected, e1.replacement, relocs, e1.name))
    if card.relocate(first.tail, tail_relocs, moved) != bytes(third.tail):
        raise ValueError('poke tail relocations do not reproduce the third link')
    for edit, e3 in zip(edits, third.edits):
        if card.relocate(edit.replacement, edit.relocs, moved) != e3.replacement:
            raise ValueError(f'{edit.name}: relocations do not reproduce the third link')
    return card.CardPatch(resident.identity, bytes(first.tail), tail_relocs, edits, [])
