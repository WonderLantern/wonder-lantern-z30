# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Opt-in Z30 C1.20 single-JPEG timing, from SW0 full press through stock save return.

The two save paths converge on the file-service finalizer at 0x102C8E00.
Selector 0 reaches it via 0x102B6C7C and 0x10461F06, selector 1 via
0x102B6C0E. A successful dispatcher return is a firmware boundary only.
It cannot establish when the card controller has flushed its internal cache.
"""
import struct

from ...assembly import assemble, constant as c, invoke, jump
from .encode_timing import MS_CLOCK
from .photo_lut import MENU_BLOCK_CELL
from .photo_lut_ui import STATE_BYTES

MAGIC = 0x31544C57  # WLT1
LANES = ('press', 'in0', 'out0', 'in1', 'out1')
COUNT = 16
LANE_BYTES = 4 + COUNT * 8
TRACE_BYTES = 4 + len(LANES) * LANE_BYTES
SW0 = 0x101E3396
SAVE = (0x1009FC28, 0x1009F9B8)
DISPATCH = 0x1033DF28


def _record(offset, lane):
    # Independent single-producer rings. No service calls, I/O, waits or
    # locks in either task. Publish count after timestamp and original r0.
    index = LANES.index(lane)
    check = 'ldr r1,[r0,#12];tst r1,#0x40000000;beq skip_press;' if not index else ''
    return (
        'push {r0-r3,r12,lr};mrs r12,apsr;'
        + check + c('r1', MENU_BLOCK_CELL) + f'ldr r1,[r1];cmp r1,#0;beq skip_{lane};'
        + c('r2', offset + STATE_BYTES) + 'add r1,r1,r2;'
        + c('r2', MAGIC) + 'str r2,[r1];'
        f'addw r1,r1,#{4 + index * LANE_BYTES};ldr r2,[r1];and r3,r2,#{COUNT - 1};'
        'add r3,r1,r3,lsl #3;str r0,[r3,#8];'
        + c('r0', MS_CLOCK) + 'ldr r0,[r0];str r0,[r3,#4];adds r2,#1;dmb ish;str r2,[r1];'
        f'skip_{lane}:msr apsr_nzcvq,r12;pop {{r0-r3,r12,lr}};'
    )


def hooks(offset):
    # Start immediately AFTER the SW0 constructor. The following constructor
    # is tail-called with its original LR. No BL returns inside a live edit.
    yield SW0, bytes.fromhex('6a68a4f5ba706168faf7b0f8'), (
        _record(offset, 'press') +
        'ldr r2,[r5,#4];sub.w r0,r4,#0x174;ldr r1,[r4,#4];'
        + c('lr', SW0 + 13) + 'ldr.w pc,=0x101dd503;'
    )
    for sel, site in enumerate(SAVE):
        expected = bytes.fromhex(('0120' if sel else '0020') + '394605f13002' +
                                 ('9ef2b2fa' if sel else '9ef27af9'))
        yield site, expected, (
            _record(offset, f'in{sel}') +
            f'movs r0,#{sel};mov r1,r7;add.w r2,r5,#0x30;'
            + invoke(DISPATCH) + _record(offset, f'out{sel}')
            + c('lr', site + 13) + 'bx lr;'
        )


def add(plan):
    offset = plan.features['photo_lut_control']['state_offset']
    sites = {}
    for site, expected, source in hooks(offset):
        address = plan.alloc(bytes(256))
        plan.put(address, assemble(source, address, 256))
        plan.edit(site, jump(site, address, length=len(expected)), f'JPEG timing {site:#x}', expected)
        sites[hex(site)] = hex(address)
    plan.features['shot_timing'] = dict(offset=offset + STATE_BYTES, size=TRACE_BYTES, sites=sites)


def parse(raw):
    if len(raw) != TRACE_BYTES or struct.unpack_from('<I', raw)[0] != MAGIC:
        raise ValueError('Missing WLT1 trace. Check the timing patch and take a single JPEG first.')
    events = {}
    for index, lane in enumerate(LANES):
        base = 4 + index * LANE_BYTES
        count, = struct.unpack_from('<I', raw, base)
        events[lane] = [struct.unpack_from('<II', raw, base + 4 + (i % COUNT) * 8)
                        for i in range(max(0, count - COUNT), count)]
    return events
