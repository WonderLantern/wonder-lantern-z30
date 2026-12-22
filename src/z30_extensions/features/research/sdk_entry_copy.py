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
The range is fixed stock code, checked by its SHA-256, so the call sites are listed
here and building needs no disassembler (the builder program has none).
tests/test_sdk_entry_copy.py finds them again by following the control flow. Every
BL/BLX leaves the copy through an 8-byte veneer (ldr.w pc), so lr still points into
the copy. Internal branches, tbb tables and literal loads are PC-relative and stay
valid in the copy. Nothing in it depends on the copy's address, so card links at
different bases produce the same bytes.
"""
import hashlib
import struct

from ...assembly import jump
from ...platform.z30_120 import BASE

ENTRY, CODE_END, POOL_END = 0x1020A630, 0x1020AB86, 0x1020ACE8
AF_CALLS = {0x1020A722: 0x1006316E, 0x1020A728: 0x10063166}
BODY_SHA256 = 'b4eb0676ea04bd276e85e960f07aed358c7847c7f05db6e2899a2a992cfa173f'    # [ENTRY, POOL_END)
# Every BL/BLX in [ENTRY, CODE_END), relative to ENTRY.
CALL_OFFSETS = (
    0xe,   0x2a,  0x3a,  0x4e,  0x58,  0x66,  0x6e,  0xd8,  0xde,  0xe6,  0xf2,  0xf8,  0xfe,  0x108, 0x126, 0x140,
    0x150, 0x15e, 0x172, 0x190, 0x19c, 0x1a8, 0x1b4, 0x1be, 0x1ce, 0x1d8, 0x1e4, 0x1f0, 0x1f6, 0x200, 0x21a, 0x222,
    0x240, 0x27a, 0x284, 0x2a6, 0x2b6, 0x2ca, 0x2da, 0x2ea, 0x2f0, 0x304, 0x308, 0x31a, 0x32c, 0x338, 0x34a, 0x35a,
    0x362, 0x366, 0x378, 0x37e, 0x386, 0x38c, 0x3a2, 0x3ac, 0x3b8, 0x3be, 0x3ca, 0x3d2, 0x3ee, 0x422, 0x42e, 0x436,
    0x43c, 0x444, 0x44a, 0x452, 0x456, 0x45a, 0x46c, 0x478, 0x480, 0x48c, 0x492, 0x49c, 0x4a6, 0x4b2, 0x4b6, 0x4ba,
    0x4cc, 0x4d6, 0x4dc, 0x4e2, 0x4e8, 0x4f2, 0x4fe, 0x502, 0x506, 0x518, 0x526, 0x52c, 0x532, 0x538, 0x53e, 0x54a,
)
ZERO_R0 = bytes.fromhex('0020 00bf')   # movs r0,#0; nop (replaces a 4-byte BL)


def _calls(body):
    """[(address, target, is_blx)] of the BL/BLX instructions in BODY (the stock bytes from ENTRY)."""
    if hashlib.sha256(body).hexdigest() != BODY_SHA256:
        raise ValueError('SDK entry copy: the copied range is not the stock Z30 C 1.20 code')
    calls = []
    for offset in CALL_OFFSETS:
        hi, lo = struct.unpack_from('<HH', body, offset)
        if hi & 0xF800 != 0xF000 or lo & 0xC000 != 0xC000:
            raise ValueError(f'SDK entry copy: no call at {ENTRY + offset:#x}')
        s, blx = (hi >> 10) & 1, not lo & 0x1000
        i1, i2 = ~((lo >> 13) ^ s) & 1, ~((lo >> 11) ^ s) & 1
        delta = (i1 << 23) | (i2 << 22) | ((hi & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
        address = ENTRY + offset
        pc = address + 4
        calls.append((address, (pc & ~3 if blx else pc) + delta - (s << 24), blx))
    return calls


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
    body = bytearray(plan.image.read(ENTRY, POOL_END - ENTRY))
    calls = _calls(body)
    inside = lambda t: ENTRY <= t < CODE_END   # calls within the copy stay relative
    targets = sorted({t for at, t, _ in calls if at not in AF_CALLS and not inside(t)})
    stock = {at: t for at, t, _ in calls}
    for site, getter in AF_CALLS.items():
        if stock.get(site) != getter:
            raise ValueError(f'SDK entry copy: {site:#x} is not the AF getter call {getter:#x}')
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
        if any(blx and t == address for _, t, blx in calls):
            code_bytes = code_bytes[:4] + struct.pack('<I', address & ~1)
        veneer[address] = site
        body += code_bytes
    for address, target, _ in calls:
        at = address - ENTRY
        if address in AF_CALLS:
            body[at:at + 4] = ZERO_R0
        elif not inside(target):
            body[at:at + 4] = _bl(copy + at, veneer[target])   # a BLX becomes a Thumb BL to its veneer
    plan.put(copy, bytes(body))
    plan.features['sdk_entry_copy'] = dict(address=copy | 1, calls=len(calls), veneers=len(targets),
                                           bytes=len(body), af_calls=[hex(a) for a in AF_CALLS])
    return copy | 1
