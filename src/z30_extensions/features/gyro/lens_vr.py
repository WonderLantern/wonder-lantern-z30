# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2027 everburstSun
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Where the Z30 (C 1.20) keeps the lens's VR state, and how to read it.

The body asks a Z lens for its status with command 0x20 over the lens serial bus. The
0x102-byte answer is double buffered: a counter per command (0xC28E4F00 + 4 * index)
goes up with every answer and its bit 0 picks the buffer that is complete
(0x100FBC98). The last 17 bytes are about VR. The stock e-VR reads them through the
property IDs in FIELDS (getters 0x100FA4FA..0x100FA724) and its own debug print names
them: m_iLVR_inf, m_iLVR_x / _y, m_iLVR_tx / _ty ("LVR": lens VR).

What is known is the layout, checked by running the stock getters (tests/test_lens_vr.py).
What the state numbers and the units mean is not in the Z30 firmware:
docs/lens-vr-state.md says what has been measured on the camera.
"""
import struct
from typing import NamedTuple

# lens command 0x20, entry 7 of the command table 0x115C4514
STATUS_INDEX = 7
STATUS_LENGTH = 0x102
COUNTERS = 0xC28E4F00
STATUS_COUNTER = COUNTERS + 4 * STATUS_INDEX
STATUS_BUFFERS = (0xC28E0B80, 0xC28E0CC0)
# Which command the lens's status comes from (0x10184630): 2 and 3 use command 0x76, whose
# 12-byte answer has no VR part; any other value command 0x20 (camera: 0)
LENS_KIND = 0xC18C9486
KINDS_WITHOUT = (2, 3)
# the same answer inside the metadata of every movie frame: the lens kind, then the packet
META_SNAPSHOT = 0x257C
META_STATUS = META_SNAPSHOT + 1

INVALID = 0x8000                       # the lens has no value (camera: all six while it is idle)
VR_FIRST, VR_LAST = 0xF1, 0x100        # the VR part
VR_BYTES = VR_LAST - VR_FIRST + 1
# Status byte 0xDF: 8 single-bit properties (0x3047..0x304E). Camera-verified:
# 0x31 when VR is active (bit 0 = 0x304C), 0x70 when VR is off/parked (bit 6 = 0x304A).
VR_FLAGS_OFFSET = 0xDF
VR_ACTIVE_BIT = 0x01                   # property 0x304C
VR_LOCKED_BIT = 0x40                   # property 0x304A

# name: (property ID, packet offset, kind)
FIELDS = {
    'mode': (0x3007, 0xF1, 'u8'),
    'inf_a': (0x3037, 0xF2, 'high'), 'inf_b': (0x3038, 0xF2, 'low'),
    'inf2_a': (0x3039, 0xF3, 'high'), 'inf2_b': (0x303A, 0xF3, 'low'),
    'x': (0x306C, 0xF5, 's16'), 'y': (0x306D, 0xF7, 's16'),
    'x2': (0x303E, 0xF9, 's16'), 'y2': (0x303F, 0xFB, 's16'),
    'tx': (0x303C, 0xFD, 's16'), 'ty': (0x303D, 0xFF, 's16'),
}


class LensVr(NamedTuple):
    mode: int
    inf_a: int
    inf_b: int
    inf2_a: int
    inf2_b: int
    x: int | None                      # None: INVALID
    y: int | None
    x2: int | None
    y2: int | None
    tx: int | None
    ty: int | None


def _state(value):
    """A 4-bit state as the stock getters return it: 1, 2 or 3, anything else is 0."""
    return value if value in (1, 2, 3) else 0


def decode_vr(part):
    """The VR part of a status packet (VR_BYTES bytes from VR_FIRST)."""
    if len(part) != VR_BYTES:
        raise ValueError(f'The VR part has {VR_BYTES} bytes, not {len(part)}')
    mode, inf, inf2, _, *words = struct.unpack('<4B6h', part)
    words = [None if w == INVALID - 0x10000 else w for w in words]
    return LensVr(mode, _state(inf >> 4), _state(inf & 15), _state(inf2 >> 4), _state(inf2 & 15), *words)


def decode_status(packet):
    """A whole command 0x20 answer."""
    if len(packet) < STATUS_LENGTH:
        raise ValueError(f'A status packet has {STATUS_LENGTH:#x} bytes, not {len(packet):#x}')
    return decode_vr(packet[VR_FIRST:VR_LAST + 1])
