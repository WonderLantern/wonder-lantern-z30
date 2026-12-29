# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""TCP connection trial (modules/tcp_test, docs/airdrop-feasibility.md): Wi-Fi, one TCP connection
to a PC, 4096 bytes and an answer; or the camera's own hotspot and one page for a phone's browser;
or a Bluetooth LE advertisement, or a
Bluetooth connection to a phone's Quick Share service, which then gets a photo. Research, card builds
only (tools/build_tcp_test.py). Nothing runs before OK on its menu page or on its row of the playback
i menu (tcp_test_ui.py), except that one more USB command is registered at load (ptp_read_name.py)."""

import struct
import subprocess
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c, invoke as n
from . import ptp_read_name

STATE_BYTES, STATUS_OFFSET, STATUS_BYTES = 74432, 16, 32
# The menu's texts in struct state, ROW_BYTES each: the chosen phone, then the list.
ROW_BYTES, PHONE_ROWS = 24, 7
PHONE_TEXT = 52
PHONE_LIST = PHONE_TEXT + ROW_BYTES
COMMANDS = (
    'start',
    'event',
    'entry',
    'start_ap',
    'wifi',
    'start_ble',
    'start_name',
    'start_connect',
    'start_phones',
    'pick_phone',
    'playback',
)


def compile_code(root):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'tcp.bin'
        subprocess.run(
            ['sh', (Path(root) / 'modules' / 'tcp_test' / 'build.sh').as_posix(), out.as_posix()], check=True
        )
        code = out.read_bytes()
    return code + bytes(-len(code) % 4)


def add(plan, code):
    """Before the menu framework, whose page starts it."""
    if not plan.card:
        raise ValueError('The TCP trial exists only as an SD card build')
    ptp_read_name.add(plan)  # its log over USB
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    stubs = {name: plan.alloc(bytes(48)) for name in COMMANDS}
    plan.alloc(bytes(-plan.address % 64))
    head = (
        struct.pack('<4I', stubs['event'] | 1, stubs['entry'] | 1, 0, 0)
        + b'Not run'.ljust(STATUS_BYTES, b'\0')
        + struct.pack('<I', stubs['wifi'] | 1)
    )
    head += b'First saved'.ljust(ROW_BYTES, b'\0')
    if len(head) != PHONE_LIST:
        raise ValueError('The trial state and its menu texts do not match')
    state = plan.alloc(head + bytes(STATE_BYTES - len(head)))
    for command, name in enumerate(COMMANDS):
        # The stock callback's three arguments: the event, its result, and one more on the stack.
        plan.put(
            stubs[name],
            assemble(
                f'push {{r2-r4,lr}};mov r2,r0;mov r3,r1;movs r0,#{command};{c("r1", state)}{n(payload)}pop {{r2-r4,pc}};',
                stubs[name],
                48,
            ),
        )
    plan.features['tcp_test'] = dict(
        state=hex(state),
        status=hex(state + STATUS_OFFSET),
        payload=hex(payload),
        payload_bytes=len(code),
        functions={k: hex(v | 1) for k, v in stubs.items()},
        camera_verified=False,
    )
