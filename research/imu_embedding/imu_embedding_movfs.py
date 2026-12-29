# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn check of the stock movie-writer state that the gyro log follows (stage 3).

Usage: emulate_movfs.py Z_30_0120.bin   (or a decoded stock EG image)

The gyro log does not hook any stock code to see a clip start or end. It polls
the movie writer state that the stock MOVFS task keeps in RAM:

    S        = *(uint32_t *)0xC1810EE4      (0 before the writer initialises)
    S[0]     open file count  (+1 when a file is opened, -1 when it is finalised)
    S[1]     id of the newest file (= count after the increment)
    ctx(id)  = S + id * 0x88 + 0x3F0         (0x102CB48E)
    path     = ctx(id) + 0x64, char[32]      ("A:\\DCIM\\...\\DSC_nnnn.~OV" while recording)

This script runs the three stock routines of the MOVFS task that change that
state, with the real request blocks they consume, and stops each one at the
point it calls out to the file system:

  1. 0x102CAA26 clip start (event 1, request posted by 0x102CB094 at S+0x68)
  2. 0x102CA3B2 next file of the same clip (event 0x10, request at S+0x118)
  3. 0x102CA21A finalise (request at S+0x14C), once per open file

and checks the count, the newest id, the path at ctx+0x64 and that the opened
path pointer is exactly ctx+0x64 (the module keys its sidecar on it).
Only the stock code is executed; nothing here is a camera result.
"""
import struct, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *
from z30_extensions.platform.z30_120 import BASE, SCATTER, StockImage

HOLDER = 0xC1810EE4
START, NEXT, FINAL = 0x102CAA26, 0x102CA3B2, 0x102CA21A
OPEN, CLOSE = 0x102EB8B6, 0x102EB8DA
LOCK, UNLOCK = 0x10199BB0, 0x10199BAA
STACK, STOP = 0x60000000, 0x600FF000
CTX_STRIDE, CTX_BASE, PATH = 0x88, 0x3F0, 0x64
# Stub everything the three routines call after the state change: file system,
# muxer, error reporting. Each returns a benign value; OPEN/CLOSE are recorded.
STUBS = {
    0x102EBA16: 0, 0x102F03C8: 0, 0x102EBCD2: 1, 0x102EBCFC: 1, 0x102EF39C: 0, 0x102EF254: 0,
    0x102EBA2E: 1, 0x102EC828: 0, 0x102EB970: 0, 0x102EF37C: 1, 0x102CA09C: 1,
}


def load_eg(path):
    data = Path(path).read_bytes()
    if len(data) != 33939514:
        from z30_extensions.container import extract_eg
        data = extract_eg(data)
    StockImage(data)
    return data


class Movfs:
    def __init__(self, eg):
        img = StockImage(eg)
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(eg) + 0xFFF) & ~0xFFF); u.mem_write(BASE, eg)
        src, dst, size, _ = SCATTER
        u.mem_map(0xC1800000, 0x100000); u.mem_write(dst, eg[src - BASE:src - BASE + size])
        self.events = img.words(0x102CB3A0, 1)[0]
        self.S = self.events + 0x40                     # FUN_102CAFD8: S = event object + 0x40
        u.mem_map(self.S & ~0xFFF, 0x2000)
        u.mem_map(STACK, 0x100000)
        u.mem_write(self.S, bytes(0x9C8)); u.mem_write(HOLDER, struct.pack('<I', self.S))
        self.w(self.S + 8, 10)                          # FUN_102CB036: up to 10 files
        self.opens, self.closes = [], []
        def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
        def ret(v):
            u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        def stub(uc, addr, size, _):
            if addr == LOCK & ~1: ret(1)
            elif addr == UNLOCK & ~1: ret(0)
            elif addr == OPEN:
                self.opens.append(dict(path_ptr=r(0), ctx=r(1), path=self.cstr(r(0)),
                                       count=self.rw(self.S), newest=self.rw(self.S + 4)))
                ret(0)                                   # open fails: the routine returns at once
            elif addr == CLOSE:
                self.closes.append(dict(fd=r(0), count=self.rw(self.S))); ret(1)
            elif addr == 0x102CA0D4:                     # status(id, &a, &b) -> ok
                u.mem_write(r(1), bytes(4)); u.mem_write(r(2), bytes(4)); ret(1)
            else: ret(STUBS[addr])
        for a in [LOCK & ~1, UNLOCK & ~1, OPEN, CLOSE, 0x102CA0D4, *STUBS]:
            u.hook_add(UC_HOOK_CODE, stub, begin=a, end=a + 1)

    def w(self, a, v): self.u.mem_write(a, struct.pack('<I', v & 0xFFFFFFFF))
    def rw(self, a): return struct.unpack('<I', self.u.mem_read(a, 4))[0]
    def cstr(self, a): return bytes(self.u.mem_read(a, 32)).split(b'\0')[0].decode()
    def ctx(self, i): return self.S + i * CTX_STRIDE + CTX_BASE

    def call(self, fn):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000); u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(fn | 1, STOP, count=2_000_000)
        assert u.reg_read(UC_ARM_REG_PC) == STOP, hex(u.reg_read(UC_ARM_REG_PC))
        assert u.reg_read(UC_ARM_REG_SP) == STACK + 0xF0000

    def post_start(self, path):          # what 0x102CB094 stores (flag +0x50, path +0x68)
        S = self.S; self.u.mem_write(S + 0x68, path.encode().ljust(0x20, b'\0'))
        self.u.mem_write(S + 0x88, bytes(0x14 + 4 + 0x38 + 4)); self.w(S + 0x50, 1)

    def post_next(self, path):           # what 0x102CB248 stores (flag +0x60, path +0x118)
        S = self.S; self.u.mem_write(S + 0x118, path.encode().ljust(0x20, b'\0'))
        self.u.mem_write(S + 0x138, bytes(0x14)); self.w(S + 0x60, 1)

    def post_final(self, file_id):       # finalise request: flag +0x64, id (int16) +0x14C
        S = self.S; self.u.mem_write(S + 0x14C, struct.pack('<h', file_id) + bytes(0x12)); self.w(S + 0x64, 1)


def main(path):
    m = Movfs(load_eg(path)); S = m.S
    print('movie writer state S = %#x (holder %#x), file contexts at S + id*0x88 + 0x3F0' % (S, HOLDER))
    p1, p2 = 'A:\\DCIM\\100NZ30\\DSC_0001.~OV', 'A:\\DCIM\\100NZ30\\DSC_0002.~OV'
    m.post_start(p1); m.call(START)
    o = m.opens[-1]
    assert (o['count'], o['newest']) == (1, 1) and o['path'] == p1, o
    assert o['path_ptr'] == m.ctx(1) + PATH and o['ctx'] == m.ctx(1), o
    assert m.rw(S + 0x50) == 0, 'start request consumed'
    print('clip start: count 1, newest id 1, open(ctx(1)+0x64 = "%s")' % o['path'])
    m.post_next(p2); m.call(NEXT)
    o = m.opens[-1]
    assert (o['count'], o['newest']) == (2, 2) and o['path'] == p2 and o['path_ptr'] == m.ctx(2) + PATH, o
    assert m.cstr(m.ctx(1) + PATH) == p1, 'the first file keeps its own context'
    print('next file:  count 2, newest id 2, open(ctx(2)+0x64 = "%s"), ctx(1) untouched' % o['path'])
    m.w(m.ctx(1) + 4, 0x51); m.post_final(1); m.call(FINAL)
    assert m.rw(S) == 1 and m.rw(S + 4) == 2 and m.closes[-1]['fd'] == 0x51, (m.rw(S), m.rw(S + 4), m.closes)
    print('finalise 1: count 1, newest id stays 2 (the open file), closed ctx(1) handle')
    m.w(m.ctx(2) + 4, 0x52); m.post_final(2); m.call(FINAL)
    assert m.rw(S) == 0 and m.closes[-1]['fd'] == 0x52, (m.rw(S), m.closes)
    print('finalise 2: count 0 (no clip open)')
    m.post_start('A:\\DCIM\\100NZ30\\DSC_0003.~OV'); m.call(START)
    o = m.opens[-1]
    assert (o['count'], o['newest']) == (1, 1) and o['path_ptr'] == m.ctx(1) + PATH, o
    print('next clip:  count 1, id 1 again: ctx(1) is reused, so the poll must compare the path, not only ctx')
    m.call(FINAL)                         # no request pending: nothing changes
    assert m.rw(S) == 1, 'finalise without a request keeps the count'
    print('movie writer state OK')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[2] / 'Z_30_0120.bin'))
