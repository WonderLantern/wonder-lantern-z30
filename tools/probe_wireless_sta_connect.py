# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Unicorn verification of stock Z30 C1.20 main-CPU Wi-Fi STA IPC chain.

Executes the original main-CPU SDK wrappers:
  - 0x10482CA4: wifi_init(mode, cb)          -> group 2 / cmd 0x5B
  - 0x10482DA6: wifi_set_country(cc, rev,cb) -> group 2 / cmd 0x64
  - 0x10482E08: wifi_connect(cfg, cb)        -> group 2 / cmd 0x67 (0x6C-byte struct)
  - 0x10482E40: wifi_netif_up(cfg, cb)       -> group 2 / cmd 0x69 (0x0C-byte struct)
  - 0x10482E28: wifi_disconnect(cb)          -> group 2 / cmd 0x68
  - 0x10482CC4: wifi_deinit(cb)              -> group 2 / cmd 0x5C
"""
import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import StockImage, sha256


def probe(data):
    from native_runtime import Context, RAM
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                   UC_ARM_REG_R3, UC_ARM_REG_PC, UC_ARM_REG_LR)

    StockImage(data)
    regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)

    def ret(u, val=0):
        u.reg_write(UC_ARM_REG_R0, val)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    context = Context(data, data)
    u = context.u

    # Prepare buffers in RAM
    cc_addr = RAM + 0x100
    u.mem_write(cc_addr, b'US\0\0')

    # wifi_connect_cfg (0x6C bytes):
    #   +0x00: SSID (36 bytes, NUL-terminated)
    #   +0x24: security_mode (u32: 0=Open, 1=WPA2-PSK)
    #   +0x28: passphrase (68 bytes, NUL-terminated)
    conn_addr = RAM + 0x200
    conn_cfg = bytearray(0x6C)
    ssid = b'TestAP_5G'
    psk = b'12345678'
    conn_cfg[0:len(ssid)] = ssid
    struct.pack_into('<I', conn_cfg, 0x24, 1)
    conn_cfg[0x28:0x28 + len(psk)] = psk
    u.mem_write(conn_addr, bytes(conn_cfg))

    # wifi_netif_cfg (0x0C bytes):
    #   +0x00: ip[4]
    #   +0x04: mask[4]
    #   +0x08: dhcp (u8: 1=DHCP, 0=static)
    netif_addr = RAM + 0x300
    netif_cfg = struct.pack('<4B4BB3x', 0, 0, 0, 0, 0, 0, 0, 0, 1)
    u.mem_write(netif_addr, netif_cfg)

    events = []
    cb_dummy = 0x103C7715

    def hook(emu, address, size, _):
        r0, r1, r2, r3 = [emu.reg_read(r) for r in regs]
        if address == 0x10476C7C:
            payload = list(struct.unpack('<4I', emu.mem_read(r2, 16)))
            events.append(dict(kind='ipc', group=r0, command=r1, mode=r3, payload=payload))
            ret(emu, 2)
        elif address == 0x10204B0C:
            events.append(dict(kind='cache_clean', addr=r0, length=r1))
            ret(emu, 0)
        elif address == 0x10482F8A:
            events.append(dict(kind='cb_register', cb=r0, event_id=r1))
            ret(emu, 0)
        elif address == 0x10482F9E:
            ret(emu, 0)
        elif address == 0x102354E8:
            s = bytes(emu.mem_read(r0, 32)).split(b'\0')[0]
            ret(emu, len(s))
        else:
            ret(emu, 0)

    for addr in (0x10476C7C, 0x10204B0C, 0x10482F8A, 0x10482F9E, 0x102354E8):
        u.hook_add(UC_HOOK_CODE, hook, begin=addr, end=addr)

    calls = [
        ('wifi_init',        0x10482CA4, (0, cb_dummy),                    0x5B, [0, 0, 0, 0], None),
        ('wifi_set_country', 0x10482DA6, (cc_addr, 0xFFFFFFFF, cb_dummy),  0x64, [cc_addr, 0xFFFFFFFF, 0, 0], None),
        ('wifi_connect',     0x10482E08, (conn_addr, cb_dummy),            0x67, [conn_addr, 0, 0, 0], (conn_addr, 0x6C)),
        ('wifi_netif_up',    0x10482E40, (netif_addr, cb_dummy),           0x69, [netif_addr, 0, 0, 0], (netif_addr, 0x0C)),
        ('wifi_disconnect',  0x10482E28, (cb_dummy,),                      0x68, [0, 0, 0, 0], None),
        ('wifi_deinit',      0x10482CC4, (cb_dummy,),                      0x5C, [0, 0, 0, 0], None),
    ]

    results = []
    for name, entry, args, expected_cmd, expected_payload, expected_clean in calls:
        events.clear()
        rv = context.call(entry, args, limit=3000)
        ipc = [e for e in events if e['kind'] == 'ipc']
        cleans = [e for e in events if e['kind'] == 'cache_clean']
        assert rv == 2, f'{name} returned {rv}'
        assert len(ipc) == 1 and ipc[0]['group'] == 2 and ipc[0]['command'] == expected_cmd, f'{name} ipc={ipc}'
        assert ipc[0]['payload'] == expected_payload, f'{name} payload={ipc[0]["payload"]}'
        if expected_clean is not None:
            assert any(c['addr'] == expected_clean[0] and c['length'] == expected_clean[1] for c in cleans), f'{name} cleans={cleans}'
        results.append(dict(name=name, entry=hex(entry), ret=rv, ipc=ipc[0], cleans=cleans))

    return dict(stock_eg_sha256=sha256(data), status='passed', calls=results)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=Path('Z_30_0120.bin'))
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    report = probe(extract_eg(args.source.read_bytes()))
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + '\n', encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
