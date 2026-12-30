# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""H.264 encoder parameter object -> register map (docs/h264-encoder-parameters.md): build the 4K 30p
parameter object with the stock constructor 0x102DFBFE, flip each byte, rerun the stock serializer
0x102DFF5C and print which encoder registers (0x24070000..) change. Uses the inspect_hevc_encoder.py setup."""
import sys, struct
import os; _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(_root, 'tools')); sys.path.insert(0, os.path.join(_root, 'src'))
import inspect_hevc_encoder as ih
from pathlib import Path
from z30_extensions.container import extract_eg
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *
data = extract_eg(Path(sys.argv[1] if len(sys.argv) > 1 else 'Z_30_0120.bin').read_bytes())   # usage: h264map.py Z_30_0120.bin
BASE = ih.BASE
def make(args15, w, h):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(BASE, (len(data) + 4095) & ~4095); u.mem_write(BASE, data)
    s, d, n, _ = ih.SCATTER; u.mem_map(d, (n + 4095) & ~4095); u.mem_write(d, data[s-BASE:s-BASE+n])
    u.mem_map(0x50000000, 0x20000); u.mem_map(0x24070000, 0x2000)
    st = dict(ret=False, w={})
    config, output, stack, stop = 0x50000000, 0x50001000, 0x50018000, 0x5000f000
    def code(uc, a, size, _):
        if a == stop: st['ret'] = True; uc.emu_stop()
        elif a in (0x102e9cc8, 0x103967bc):
            uc.reg_write(UC_ARM_REG_R0, config); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
    def mem(uc, acc, a, size, v, _):
        if 0x24070000 <= a < 0x24072000: st['w'][a] = v
    u.hook_add(UC_HOOK_CODE, code); u.hook_add(UC_HOOK_MEM_WRITE, mem)
    def call(a, args):
        st['ret'] = False; u.reg_write(UC_ARM_REG_SP, stack); u.reg_write(UC_ARM_REG_LR, stop | 1)
        for r, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args): u.reg_write(r, v)
        u.emu_start(a | 1, 0, count=200000); assert st['ret']
    u.mem_write(stack, struct.pack('<15I', *args15, output))
    call(0x102dfbfe, [15, 1, w, h])
    cfg = bytes(u.mem_read(config, 0x1a0))
    return u, st, call, config, cfg
ARGS = [144000000 >> 10, 120000000 >> 10, 29, 1, 20, 1, 0, 0, 0, 5, 1, 1, 1, 1]
u, st, call, config, cfg = make(ARGS, 3840, 2160)
def ser(cfgbytes):
    st['w'] = {}; u.mem_write(config, cfgbytes); call(0x102dff5c, [config, 0, 0, 0]); return dict(st['w'])
base = ser(cfg)
print('registers written', len(base))
for a in sorted(base): print(hex(a), hex(base[a]))
print('--- param object (nonzero) ---')
for o in range(0, 0x1a0, 4):
    v = struct.unpack_from('<I', cfg, o)[0]
    if v: print(hex(o), hex(v), struct.unpack_from('<4B', cfg, o))
print('--- field -> register ---')
for o in range(0x1a0):
    b = bytearray(cfg); b[o] ^= 0x01
    try: w = ser(bytes(b))
    except Exception as e: print(hex(o), 'ERR', e); continue
    diff = {a: (base.get(a), w.get(a)) for a in set(base) | set(w) if base.get(a) != w.get(a)}
    if diff: print(hex(o), cfg[o], {hex(a): (hex(x) if x is not None else None, hex(y) if y is not None else None) for a, (x, y) in diff.items()})
# stack args sensitivity
print('--- constructor args -> param bytes ---')
for i in range(14):
    a2 = list(ARGS); a2[i] = a2[i] + 2 if a2[i] < 1000 else a2[i] * 2
    _, _, _, _, c2 = make(a2, 3840, 2160)
    ch = [hex(o) for o in range(0x1a0) if c2[o] != cfg[o]]
    print('arg', i, ARGS[i], '->', a2[i], 'changes', ch[:12])
