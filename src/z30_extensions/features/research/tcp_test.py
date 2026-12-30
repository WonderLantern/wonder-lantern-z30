# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""TCP connection trial (modules/tcp_test, docs/airdrop-feasibility.md): Wi-Fi, one TCP connection
to a PC, 4096 bytes and an answer; or the camera's own hotspot and one page for a phone's browser;
or a Bluetooth LE advertisement, or a Bluetooth connection to a phone's Quick Share service.
The optional AirDrop client uses a pinned peer over LAN or AWDL. The AWDL build also
offers discovery without starting a transfer. Research, card builds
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
    """The original PIC blob or an AirDrop linker bound to this plan's payload address."""
    if not plan.card:
        raise ValueError('The TCP trial exists only as an SD card build')
    ptp_read_name.add(plan)  # its log over USB
    plan.alloc(bytes(-plan.address % (64 if callable(code) else 8)))
    commands = COMMANDS
    native = getattr(code, 'awdl', False)
    sync = getattr(code, 'sync', False)
    if callable(code):
        code = code(plan.address)
        commands += ('start_airdrop', 'playback_airdrop')
        if native:
            commands += ('start_awdl_scan',)  # command 13, AWDL only
    payload = plan.alloc(code)
    stubs = {name: plan.alloc(bytes(48)) for name in commands}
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
    for command, name in enumerate(commands):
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
    if native:
        plan.features['tcp_test']['airdrop'] = dict(
            transport='AWDL/IPv6/TLS 1.2',
            config='Z30/LINUX/AWDL.BIN',
            awdl=True,
            radio='Find AirDrop uses BCM43455 STA events. Photo delivery still requires a B31M v1 data driver.',
            discovery=dict(
                command='start_awdl_scan',
                report_offset=68224,
                report_bytes=148,
                channels=[6, 149],
                dwell_ms=20000,
                psf_per_scan=1,
                data_rx=False,
            ),
            camera_verified=False,
        )
        if sync:
            air = plan.features['tcp_test']['airdrop']
            air['radio'] = 'BCM43455c0 AWDL sync counts only. No photo data driver.'
            air['discovery'].update(
                sync_counter=True,
                ios_classifier=True,
                channels=[149, 6],
                report_bytes=192,
                psf_per_scan=0,
                dwell_ms=15000,
            )
    elif 'start_airdrop' in stubs:
        plan.features['tcp_test']['airdrop'] = dict(
            transport='IPv4/TLS 1.2', config='Z30/LINUX/AIRDROP.BIN', awdl=False, camera_verified=False
        )
