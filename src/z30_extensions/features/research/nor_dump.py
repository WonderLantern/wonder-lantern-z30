# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Read the NOR boot region (LAPP) over USB/Wi-Fi, bundled with `ptp_xfer`.

Why this exists
---------------
The Z30 boot region is NOR `0x10000000..0x1001FFFF` (128 KiB, partition table
in docs/z30-hardware-map.md), the same layout as the Z5 `LAPP` bootloader.  That
code decides whether the camera boots from the SD card, and it is not part of
the update container, so it cannot be read offline.

The running EG cannot see NOR at `0x10000000` either: the stock firmware copies
NOR `0x10000000..0x106FFFFF` (7 MiB) into DRAM `0xCC400000..0xCCAFFFFF` before
it enables the MMU and then remaps that virtual window onto the copy
(docs/card-loader-probe.md: `VA 0x10031000 -> PA 0xCC431000`, delta
`0xBC400000`; docs/z30-hardware-map.md).  The copy is 1:1 over the window -- the
EG only runs from `0x10020000` because DRAM `0xCC420000` holds NOR `0x10020000`
-- so **reading VA `0x10000000` returns NOR `0x10000000`**, i.e. the bootloader.
Sections from `0x10700000` up are still identity mapped onto NOR, so the whole
64 MiB NOR window is readable at its own address.

How
---
`ptp_xfer.add(plan, trace=(base, size))` installs `0x9FF7 ReadTrace(offset,
max_len)`, a raw byte copy from `base + offset` into the stock data-in buffer
followed by the data phase.  It needs no new code, so this feature is exactly
`ptp_xfer` (all of `0x9FF2..0x9FF6`, file push/pull still works) plus a readable
window.  Nothing is written anywhere.

Host side: `python tools/read_trace.py --length 0x20000 --out LAPP.BIN`
(`tools/build_nor_dump.py` builds the patch; `tools/z30_ptp_xfer.py` still
handles the file ops of `0x9FF2..0x9FF6`).
"""
from ... import card
from . import ptp_xfer

NOR_BASE = 0x10000000
NOR_END = 0x14000000                 # end of the NOR XIP window (ptp_read.WINDOWS)
NOR_SIZE = NOR_END - NOR_BASE        # 64 MiB

BOOT_BASE = 0x10000000               # LAPP / BootLoader
BOOT_SIZE = 0x00020000               # 128 KiB

DRAM_ALIAS = 0xCC400000              # where NOR 0x10000000 is copied and remapped
DRAM_WINDOW = 0x00700000             # 7 MiB: NOR 0x10000000..0x106FFFFF

# EG main RAM (docs/z30-hardware-map.md: 0xC1800000..0xC79FFFFF).  The same
# 0x9FF7 opcode reads it by simply pointing the window here instead of at NOR,
# which is how the running firmware's own state becomes readable over USB.
RAM_BASE = 0xC1800000
RAM_END = 0xC7A00000
RAM_SIZE = RAM_END - RAM_BASE

# Readable windows: a plain load from base + offset must not fault.
WINDOWS = ((NOR_BASE, NOR_END), (RAM_BASE, RAM_END))

# 0x1045AD50 (stock data-in buffer capacity) returns this; ReadTrace clamps to it.
TRACE_MAX = 0x1FFFF8


def check_window(base, size):
    """Raise ValueError unless base..base+size lies inside one readable window."""
    if size <= 0:
        raise ValueError(f'Trace window size {size:#x} must be positive')
    for low, high in WINDOWS:
        if base >= low and base + size <= high:
            return
    spans = ', '.join(f'{low:#010x}..{high:#010x}' for low, high in WINDOWS)
    raise ValueError(f'Trace window {base:#010x}+{size:#x} is outside the readable '
                     f'windows {spans}')


def add(plan, base=NOR_BASE, size=NOR_SIZE):
    """Install ptp_xfer (0x9FF2..0x9FF6) + a ReadTrace window (0x9FF7) into a Plan."""
    check_window(base, size)
    ptp_xfer.add(plan, trace=(base, size))
    plan.features['nor_dump'] = dict(
        opcode=hex(ptp_xfer.OP_TRACE), base=hex(base), size=hex(size),
        boot=dict(base=hex(BOOT_BASE), size=hex(BOOT_SIZE)),
        trace_max=hex(TRACE_MAX),
        dram_alias=hex(DRAM_ALIAS), dram_window=hex(DRAM_WINDOW),
        windows=[(hex(low), hex(high)) for low, high in WINDOWS],
        note='VA 0x10000000..0x106FFFFF is the DRAM copy of NOR 0x10000000..; '
             '0x10700000.. is identity mapped NOR; the same opcode reads EG RAM '
             'when built with base=RAM_BASE',
        writes=False,
    )
    return plan.features['nor_dump']


def build_patch(source, resident, base=NOR_BASE, size=NOR_SIZE):
    """Build a standalone WL.PATCH containing nor_dump (= ptp_xfer + ReadTrace)."""
    from ...plan import Plan
    links = {}
    for link_base in (card.LINK_BASE,) + card.CHECK_BASES:
        p = Plan(source, tail_base=link_base, card=True)
        add(p, base, size)
        links[link_base] = p
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    tail_relocs = card.find_relocs(first.tail, second.tail, delta, 'nor_dump')
    edits = []
    for e1, e2 in zip(first.edits, second.edits):
        relocs = card.find_relocs(e1.replacement, e2.replacement, delta, e1.name)
        edits.append(card.CardEdit(card.runtime_address(e1.offset, len(e1.expected)),
                                   e1.expected, e1.replacement, relocs, e1.name))
    if card.relocate(first.tail, tail_relocs, moved) != bytes(third.tail):
        raise ValueError('nor_dump tail relocations do not reproduce the third link')
    for edit, e3 in zip(edits, third.edits):
        if card.relocate(edit.replacement, edit.relocs, moved) != e3.replacement:
            raise ValueError(f'{edit.name}: relocations do not reproduce the third link')
    return card.CardPatch(resident.identity, bytes(first.tail), tail_relocs, edits, [])


def boot_report(blob):
    """Describe a dumped BOOT_BASE/BOOT_SIZE blob (sanity check before analysis)."""
    import hashlib
    import struct
    if not blob:
        return dict(bytes=0, error='empty')
    head = struct.unpack_from('<8I', blob[:32] + bytes(max(0, 32 - len(blob))), 0)
    text = ''.join(chr(b) if 32 <= b < 127 else '.' for b in blob)
    words = [i for i in range(0, len(blob) - 3, 4) if struct.unpack_from('<I', blob, i)[0]]
    return dict(
        bytes=len(blob),
        sha256=hashlib.sha256(blob).hexdigest(),
        first_words=[f'{w:#010x}' for w in head],
        nonzero_words=len(words),
        ascii_runs=sorted({r for r in text.split('.') if len(r) >= 6})[:40],
    )
