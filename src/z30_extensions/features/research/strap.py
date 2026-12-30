# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Drive the SoC strap bit the bootloader samples, and report what it latches.

The Z30 bootloader (`LAPP`, `0x100125a8`) takes the SAPP path when bit 9 of
`0x0428201C` reads 1 at reset. The Z5 SAPP payload writes that same register
with `0x02000200` to drive bit 9 high (bit 9 plus the per-bit write enable at
bit 25), so the register is writable from software rather than being a
read-only input port.

This feature drives the bit once at load time, records the before/after values
in a scratch word that the `0x9FF7` window exposes, and then puts the register
back the way it found it. Nothing is reset, so the camera keeps booting
normally and the answer can be read back over PTP.
"""

from ...assembly import assemble, constant as c
from ... import card
from . import ptp_xfer as px

STRAP = 0x0428201C
LED = 0x04282020               # card access LED, known-good masked output
BANK0 = 0x04282000
DRIVE_HIGH = 0x02000200        # bit 9 + the per-bit write enable at bit 25
DRIVE_LOW = 0x02000000         # same write enable, bit 9 cleared
PLAIN_HIGH = 0x00000200        # bit 9 with no write-enable bits
SCRATCH = 0xC1BFF000           # all-zero across six EG RAM snapshots
SCRATCH_SIZE = 0x50
LOAD_SIZE = 256


def add(plan):
    """Add the strap probe; returns the feature record."""
    info = px.add(plan, trace=(SCRATCH, SCRATCH_SIZE))

    address = plan.alloc(bytes(LOAD_SIZE))
    source = f'''
        push {{r4-r8,lr}}; sub sp,#8;
        {c('r4', SCRATCH)}
        {c('r5', BANK0)}
        movs r7,#0;
    dump:
        ldr r6,[r5,r7,lsl #2]; str r6,[r4,r7,lsl #2];
        adds r7,#1; cmp r7,#16; blo dump;
        {c('r5', LED)}
        ldr r8,[r5];
        {c('r6', DRIVE_HIGH)}
        str r6,[r5]; dsb sy;
        ldr r6,[r5]; str r6,[r4,#0x40];
        str r8,[r5]; dsb sy;
        {c('r5', STRAP)}
        ldr r8,[r5];
        {c('r6', DRIVE_HIGH)}
        str r6,[r5]; dsb sy;
        ldr r6,[r5]; str r6,[r4,#0x44];
        {c('r6', PLAIN_HIGH)}
        str r6,[r5]; dsb sy;
        ldr r6,[r5]; str r6,[r4,#0x48];
        str r8,[r5]; dsb sy;
        movs r0,#1; add sp,#8; pop {{r4-r8,pc}};
    '''
    plan.put(address, assemble(source, address, LOAD_SIZE))
    plan.on_load(address)

    plan.features['strap'] = dict(
        strap=STRAP,
        led=LED,
        drive_high=DRIVE_HIGH,
        drive_low=DRIVE_LOW,
        plain_high=PLAIN_HIGH,
        scratch=SCRATCH,
        window=dict(base=SCRATCH, size=SCRATCH_SIZE),
        on_load=address,
        ptp_xfer=info,
    )
    return plan.features['strap']


def build_patch(source, resident):
    """Build a standalone WL.PATCH (ptp_xfer + strap probe) at all three link bases."""
    return card.link_standalone(source, resident, add, 'strap', init_count=1)[0]
