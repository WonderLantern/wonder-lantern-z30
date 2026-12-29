# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the level log module (research/level/modules/level_log) on a stubbed camera.

Usage: emulate_levellog.py LEVEL_LOG.bin [OUT.BIN]
An "angle" word at ANGLE changes only while the camera is tilted (TILT phase and
WATCH), a "noise" word at NOISE changes on every tick, and the accelerometer bytes
at [IMU_ROOT+4]+0x22 follow the angle. The module must pick ANGLE's block as a
candidate and not NOISE's, log ANGLE and the accelerometer in WATCH, and write
nothing outside its pool and the file.
"""
import struct, sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

ANGLE, NOISE, IMUSTATE = 0xC2500040, 0xC2600080, 0xC1900000


def main(path, out=None):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC1800000, 0x2800000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(0xC1807DDC + 4, struct.pack('<I', IMUSTATE))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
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
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'Level log ready', st['text']
    assert call(st['handler'], API, CTX) == 1 and st['text'].startswith('Armed'), st['text']
    tick = struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0]
    def on_write(uc, access, addr, size, value, _):
        if not (POOL <= addr < POOL + 0x100000 or 0x20000000 <= addr < 0x20010000):
            st['writes'].append(addr)
    u.hook_add(UC_HOOK_MEM_WRITE, on_write, begin=0xC1800000, end=0xC4000000)
    angles = []
    for k in range(1000):                                   # 50 s of 50 ms ticks
        ms = k * 50
        tilted = ms >= 20000
        ang = (k * 7) % 300 - 150 if tilted else 0
        keep = st['writes']
        u.mem_write(ANGLE, struct.pack('<i', ang)); u.mem_write(NOISE, struct.pack('<I', k))
        u.mem_write(IMUSTATE + 0x22, struct.pack('<3h', 16000, ang * 10, 5))
        st['writes'] = keep
        if ms >= 42000: angles.append(ang)
        t[0] = 1_000_000 + ms * 1000; call(tick, 0)
    assert st['writes'] == [], [hex(a) for a in st['writes'][:5]]
    assert call(st['handler'], API, CTX) == 1 and st['text'].startswith('Saved C'), st['text']
    (name, data), = st['files'].items()
    assert name.startswith('A:\\Z30\\LV'), name
    if out: open(out, 'wb').write(bytes(data))
    return bytes(data)


if __name__ == '__main__':
    main(*sys.argv[1:])
