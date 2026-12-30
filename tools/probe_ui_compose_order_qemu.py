# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""QEMU-only diagnostic for #89: order of stock UI draws in assisted live view.

Records, in guest order, vgClear / vgDrawImage / vgDrawPath / vgFinish, the
vgSeti calls that change blend, scissor, matrix or image mode, the image-2
entry (0x104787F2) and the proposed texture site (0x10478E76). Each draw keeps
the OpenVG context words that match a known surface, so the render target can
be told apart. Guest code is not patched; no pixel is written.

Run inside WSL: python3 tools/probe_ui_compose_order_qemu.py \
    --qemu-root <z30-qemu> --output-dir <dir> [--seconds 2]
"""
import argparse
import json
import socket
import sys
import time
from pathlib import Path

VG_CTX = 0xC1D6E1FC
SITES = {
    0x1050AAD6: 'vgClear', 0x1050B5F0: 'vgDrawImage', 0x1050AE18: 'vgDrawPath',
    0x1050A306: 'vgFinish', 0x1050A406: 'vgSeti', 0x104787F2: 'image2',
    0x10478E76: 'image2_site', 0x104785D4: 'ui_clear', 0x10477C9C: 'image1',
    0x1050B7A0: 'image_import', 0x1050AF3E: 'image_prepare',
}
SETI_KEEP = {0x1100, 0x1104, 0x1105, 0x1131, 0x1106}
KNOWN = {
    0xD045F200: 'ui-canvas', 0xD0959600: 'image-surface', 0xD2BFD600: 'canvas3',
    0xECCA7000: 'bank0', 0xECEE7000: 'bank1', 0xED127000: 'bank2',
}
CAP = 4000


def read(remote, address, length):
    data = bytearray()
    while len(data) < length:
        step = min(0x1000, length - len(data))
        data += remote.memory(address + len(data), step)
    return bytes(data)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu-root', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--seconds', type=float, default=2.0)
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve() / 'tools'))
    from display_session import Session
    from liveview_session import start, refresh, DEVICE_ENV

    out = a.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    records = []
    state = {'armed': False}

    def arm(remote, on):
        for site in SITES:
            reply = remote.command(('Z1,{:x},2' if on else 'z1,{:x},2').format(site))
            assert reply == 'OK' or not on, (hex(site), reply)

    class ObservedSession(Session):
        def run_for(self, seconds):
            if not state['armed']:
                super().run_for(seconds)
                return
            remote = self.remote
            deadline = time.monotonic() + seconds
            arm(remote, True)
            try:
                while time.monotonic() < deadline and len(records) < CAP:
                    remote.send('c')
                    remote.sock.settimeout(max(.01, deadline - time.monotonic()))
                    try:
                        packet = remote.receive()
                    except socket.timeout:
                        remote.sock.sendall(b'\x03')
                        remote.sock.settimeout(5)
                        self.packet = remote.receive()
                        break
                    self.packet = packet
                    thread = packet.split('thread:')[1].split(';')[0]
                    assert remote.command('Hg' + thread) == 'OK'
                    regs = {k: (int(v, 16) if isinstance(v, str) else v)
                            for k, v in remote.registers().items()}
                    pc = regs['r15'] & ~1
                    name = SITES.get(pc, hex(pc))
                    keep = name != 'vgSeti' or regs['r0'] in SETI_KEEP
                    if keep:
                        rec = dict(n=len(records), site=name, lr=hex(regs['r14']), thread=thread,
                                   r=[hex(regs[f'r{i}']) for i in range(4)])
                        if name in ('vgDrawImage', 'vgDrawPath', 'vgClear', 'image2_site'):
                            ctx = read(remote, VG_CTX, 0x80)
                            rec['ctx'] = [(hex(VG_CTX + i), KNOWN[v]) for i in range(0, 0x80, 4)
                                          if (v := int.from_bytes(ctx[i:i+4], 'little')) in KNOWN]
                        if name == 'image_import':
                            rec['stack'] = read(remote, regs['r13'], 16).hex()
                        if name == 'image2' and 0xC0000000 <= regs['r0'] < 0xD8000000:
                            d = read(remote, regs['r0'], 0x48)
                            rec['desc'] = d.hex()
                        records.append(rec)
                    arm(remote, False)
                    assert remote.command('Hc' + thread) == 'OK'
                    remote.send('s')
                    remote.sock.settimeout(5)
                    self.packet = remote.receive()
                    assert remote.command('Hc-1') == 'OK'
                    arm(remote, True)
            finally:
                arm(remote, False)

    s = ObservedSession(str(out), device_env=DEVICE_ENV)
    try:
        start(s)
        refresh(s)
        s.run_for(.4)
        state['armed'] = True
        s.run_for(a.seconds)
        state['armed'] = False
        s.frame('01-compose')
    finally:
        (out / 'order.json').write_text(json.dumps(records, indent=1))
        s.close()
    print('records', len(records))


if __name__ == '__main__':
    main()
