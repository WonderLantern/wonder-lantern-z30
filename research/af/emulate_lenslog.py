# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the lens log module (research/af/modules/lens_log) on a stubbed camera.

Usage: emulate_lenslog.py LENS_LOG.bin [OUT.BIN]
A lens name ("NIKKOR Z DX 16-50mm f/3.5-6.3 VR") is planted at 0xC3A01000 with a
"focus position" word 0x40 bytes after it that moves while the ring is turned, and
the photo focal length (0xC2016DE4) changes once. The module must scan
0xC1800000..0xC3FFFFFF, watch the hit's window and the fixed windows, and log the
focus word's every value, the focal length and the half-press status; nothing
outside its pool and the file may be written.
"""
import struct, sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

NAME = b'NIKKOR Z DX 16-50mm f/3.5-6.3 VR\0'
LENS = 0xC3A01000
FOCUS = LENS + 0x40


def main(path, out=None):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC1800000, 0x2800000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    u.mem_write(LENS, NAME)
    st = dict(handler=0, text='', files={}, fd=None, writes=[])
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    t = [1_000_000]
    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 41)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', t[0])); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x100000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: ret(1)
        elif addr == 0x102C8AFC: name = bytes(u.mem_read(r(0), 32)).split(b'\0')[0].decode(); st['files'][name] = bytearray(); st['fd'] = name; ret(3)
        elif addr == 0x102C8A6A: st['files'][st['fd']] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=400_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    W = lambda a, v: u.mem_write(a, struct.pack('<I', v))
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'Lens log ready', st['text']
    assert call(st['handler'], API, CTX) == 1 and st['text'] == 'Armed: wait 3 s, Run=save', st['text']
    tick = struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0]
    # from here on, the module may write its pool only (and nothing in the camera's RAM)
    def on_write(uc, access, addr, size, value, _):
        if not (POOL <= addr < POOL + 0x100000 or 0x20000000 <= addr < 0x20010000):
            st['writes'].append(addr)
    u.hook_add(UC_HOOK_MEM_WRITE, on_write, begin=0xC1800000, end=0xC4000000)
    W(FOCUS, 100); W(0xC2016DE4, 160)
    for k in range(40):                                     # the scan: 40 MiB in 1 MiB ticks
        t[0] += 50_000; call(tick, 0)
    values = [100, 300, 700, 1500, 2248, 2248, 900, 100]     # the ring turned to the near end and back
    for i, v in enumerate(values):
        st['writes'], keep = [], st['writes']
        u.mem_write(FOCUS, struct.pack('<I', v))
        if i == 4: u.mem_write(0xC2016DE4, struct.pack('<I', 500))
        W(0xC237F680, 1 if i in (5, 6) else 0)
        st['writes'] = keep
        t[0] += 50_000; call(tick, 0)
    assert st['writes'] == [], [hex(a) for a in st['writes'][:5]]
    assert call(st['handler'], API, CTX) == 1 and st['text'].startswith('Saved N1 W'), st['text']
    (name, data), = st['files'].items()
    if out: open(out, 'wb').write(bytes(data))
    return bytes(data)


if __name__ == '__main__':
    main(*sys.argv[1:])
