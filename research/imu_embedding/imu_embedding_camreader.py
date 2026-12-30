# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the camera's own MOV reader (stock C1.20) on a file, in Unicorn: does the camera
accept it for playback?

Usage: imu_embedding_camreader.py Z_30_0120.bin|EG209020.BIN CLIP.MOV [CLIP.MOV ...]

0x10301510 (called by the playback side, 0x102EA16E / 0x102EAC76) walks the top level,
loads moov minus udta's content (0x10301156 / 0x103010BC), classifies every box in
it by track kind (0x10300F64 -> 0x10300C28; a trak's kind is its first hdlr,
0x10300B78: vide / soun / tmcd, anything else is error 6), keeps the last box of
each class and checks the tables (0x103006AC). Its file read 0x102FF294 and seek
0x102FF37A are replaced by reads of the clip; the work area (context + moov buffer)
is given 4 MB, so a moov too big for the camera's real work area is not caught here.
Prints the result code (0 = accepted; 6 = rejected) per clip.

Camera, 2026-11-25 (copies of DSC_8150 in DCIM\\104NZ_30): the files that played gave
0 here, the ones that showed "无法显示此文件。" gave 6 (imu_embedding_playtest.py).
"""
import struct, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *
from z30_extensions.container import extract_eg

BASE = 0x10020000
DATA_SRC, DATA_DST, DATA_LEN = 0x11F81C94, 0xC1800000, 0xF8258     # initialised data, copied at boot
READER, FREAD, FSEEK = 0x10301510, 0x102FF294, 0x102FF374 + 6     # 0x102FF37A
RAM, RAM_SIZE = 0x20000000, 0x800000
STACK, CTX, OUT, RET = 0x20100000, 0x20200000, 0x20180000, 0x20190000
WORK = 4 << 20
FH = 0x1234


def make(eg):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(BASE, (len(eg) + 0xFFFF) & ~0xFFFF); u.mem_write(BASE, eg)
    u.mem_map(DATA_DST, (DATA_LEN + 0xFFFF) & ~0xFFFF)
    u.mem_write(DATA_DST, eg[DATA_SRC - BASE:DATA_SRC - BASE + DATA_LEN])
    u.mem_map(RAM, RAM_SIZE + WORK)
    u.mem_write(RET, b'\x00\xbf\x00\xbf')
    return u


def run(u, data):
    pos = [0]
    def ret(uc, v):
        uc.reg_write(UC_ARM_REG_R0, v); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
    def hook(uc, addr, size, _):
        if addr == FREAD:                      # (fh, buf, len) -> 1 when all read
            fh, buf, n = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            chunk = data[pos[0]:pos[0] + n]
            if fh != FH or len(chunk) < n: ret(uc, 0); return
            uc.mem_write(buf, chunk); pos[0] += n; ret(uc, 1)
        elif addr == FSEEK:                    # (fh, -, offset lo, offset hi) -> 1
            lo, hi = uc.reg_read(UC_ARM_REG_R2), uc.reg_read(UC_ARM_REG_R3)
            off = hi << 32 | lo
            if off > len(data): ret(uc, 0); return
            pos[0] = off; ret(uc, 1)
    h = u.hook_add(UC_HOOK_CODE, hook, begin=FREAD, end=FSEEK)
    u.mem_write(CTX, bytes(0x1000)); u.mem_write(OUT, bytes(4))
    sp = STACK - 0x40
    u.mem_write(sp, struct.pack('<I', 0))     # 5th argument: 0
    for r, v in ((UC_ARM_REG_R0, FH), (UC_ARM_REG_R1, CTX), (UC_ARM_REG_R2, OUT), (UC_ARM_REG_R3, WORK),
                 (UC_ARM_REG_SP, sp), (UC_ARM_REG_LR, RET | 1)):
        u.reg_write(r, v)
    try:
        u.emu_start(READER | 1, RET, count=50_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    finally:
        u.hook_del(h)


_CACHE = {}


def accepts(eg, data):
    """the stock reader's result for a file's bytes (0: the camera takes it)"""
    u = _CACHE.get(id(eg))
    if u is None:
        u = _CACHE[id(eg)] = make(eg)
    return run(u, bytes(data))


def load_eg(path):
    """the EG image: from the stock container, or a built EG209020.BIN as it is"""
    raw = Path(path).read_bytes()
    try:
        return extract_eg(raw)
    except Exception:
        return raw


if __name__ == '__main__':
    eg = load_eg(sys.argv[1])
    for p in sys.argv[2:]:
        r = accepts(eg, Path(p).read_bytes())
        print('%-40s %s' % (Path(p).name, 'accepted (0)' if r == 0 else 'rejected (%d)' % r))
