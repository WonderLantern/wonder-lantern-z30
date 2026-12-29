# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the DSP mailbox log module (research/detect/modules/dsp_log) init / Run /
mailbox events / save on a stubbed camera.

Usage: emulate_dsplog.py DSP_LOG.bin OUT.BIN (SD module payload from build.sh; writes the saved file)
Returns the number of stored events.
"""
import struct
import sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

CELL = 0xC1832D40
PARAM = 0xC2400000            # a parameter block in main RAM
IMAGE = 0x8B000000            # "image" buffers in the image DRAM
PROG, DATA = 0x8C000000, 0x8C400000
DETECTS = 61
EVENTS = 30 * 2 + 2 + 200 + DETECTS + 1
FULLS = 30 * 2 + 2 + 64 + len(range(64, 200, 16)) + DETECTS + 1   # first 64 of a key, then one in 16
FRAMES = 3                    # detections 0, 30 and 60
FRAME = 0x8B180000            # a 384 x 256 detector frame
DETECT, REFINE = PARAM + 0x200, PARAM + 0x400


def main(path, out):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x900000), (0xC1832000, 0x1000), (0xC1808000, 0x1000), (0xC237E000, 0x2000),
                 (PARAM, 0x1000), (IMAGE, 0x200000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000),
                 (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2))
    u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(0xC18087CC, struct.pack('<2I', PROG, DATA))
    STUB = {'get': 0x10300001, 'text': 0x10300011, 'handler': 0x10300021}
    u.mem_write(API, struct.pack('<5I', 2, 20, STUB['get'], STUB['text'], STUB['handler']))
    t = [1_000_000]
    st = dict(handler=0, text='', files={}, fd=None, cleans=0, allocs=[])

    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 41)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', t[0])); ret(0)
        elif addr == 0x10211F4C: st['allocs'].append(r(0)); ret(POOL)
        elif addr == 0x10035AAC: st['cleans'] += 1; ret(1)
        elif addr == 0x102C8AFC: name = bytes(u.mem_read(r(0), 32)).split(b'\0')[0].decode(); st['files'][name] = bytearray(); st['fd'] = name; ret(3)
        elif addr == 0x102C8A6A: st['files'][st['fd']] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    # the module must never read below the DRAM floor (MMIO, coprocessor IPC window)
    bad = []
    u.hook_add(UC_HOOK_MEM_READ, lambda uc, acc, a, n, v, d: None if LOAD <= a < LOAD + 0x10000 else bad.append(a),
               begin=0x20100000, end=0x7FFFFFFF)
    RET = 0x10310000

    def call(fn, *args):
        for i, v in enumerate(args):
            u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=50_000_000)
        return u.reg_read(UC_ARM_REG_R0)

    assert call(LOAD, API, CTX) == 1 and st['handler'] and st['text'] == 'DSP log ready', st
    assert struct.unpack('<I', u.mem_read(CELL, 4))[0] == 0, 'armed before Run'
    assert call(st['handler'], API, CTX) == 1 and st['text'].startswith('Logging'), st
    cb = struct.unpack('<I', u.mem_read(CELL, 4))[0]
    assert cb & 1, hex(cb)
    # parameter block: a direct image pointer at +0x10, a coprocessor data-window pointer
    # at +0x20 (0x2B100000 + 0x60000000 = 0x8B100000), a small word, sizes
    blk = [0] * 32
    blk[0], blk[1], blk[2], blk[3] = 0x12345678, 640, 480, 640
    blk[4], blk[8], blk[9] = IMAGE, 0x2B100000, 0x1000
    u.mem_write(PARAM, struct.pack('<32I', *blk))
    u.mem_write(IMAGE, bytes(range(64)))
    u.mem_write(IMAGE + 0x100000, bytes(range(64, 128)))
    for k in range(30):
        t[0] += 33_000
        # a face from the 16th frame on: subject count 1, face state 0x101
        u.mem_write(0xC237E3E4, struct.pack('<I', 1 if k >= 15 else 0))
        u.mem_write(0xC237E2C0, struct.pack('<I', 0x101 if k >= 15 else 4))
        call(cb, 0x9012, PARAM, 0, 0)                      # detection-like command with a block
        call(cb, 0x8000_9012, 0x55, k, 1)                  # its reply (no block)
    call(cb, 0x900E, 0, 0, 0)                              # command without a block
    call(cb, 0x8010, 0x00001234, 0, 0)                     # small word, not a pointer
    for k in range(200):                                   # a busy key: full records are sampled
        call(cb, 0x9014, PARAM, k, 0)
    # detection frames: a 384 x 256 frame at FRAME; the person pass reads 320 x 216 from +0x20,
    # a refine (0x9140) names the frame base and a box; one in 30 detections is captured
    u.mem_write(FRAME, bytes((x + y) & 0xFF for y in range(256) for x in range(384)))
    u.mem_write(0xC237F624, struct.pack('<4i', 30, 12, 8, 8))           # stock AF face box
    det = [0] * 32
    det[1], det[4], det[6], det[7], det[8] = FRAME + 0x20, 384, 216, 320, 216
    u.mem_write(DETECT, struct.pack('<32I', *det))
    ref = [0] * 32
    ref[0], ref[0x60 // 4], ref[0x68 // 4], ref[0x70 // 4] = FRAME, 82, 26 << 16 | 168, 0xFFFFFFF9
    u.mem_write(REFINE, struct.pack('<32I', *ref))
    for k in range(DETECTS):
        t[0] += 33_000
        if k == 40:
            call(cb, 0x9140, REFINE, 0, 0)
        call(cb, 0x9100, DETECT, 0, 0)
    assert not bad, [hex(a) for a in bad[:4]]
    assert call(st['handler'], API, CTX) == 1 and st['text'] == f'Saved {EVENTS} events', st
    assert struct.unpack('<I', u.mem_read(CELL, 4))[0] == 0, 'still armed after save'
    assert st['allocs'] == [8 << 20] and st['cleans'] == 4, st          # header, events, full records, frames
    (name, data), = st['files'].items()
    assert name.startswith('A:\\Z30\\DS') and name.endswith('.BIN'), name
    open(out, 'wb').write(data)
    # events after the save are ignored
    call(cb, 0x9012, PARAM, 0, 0)
    print('file', name, len(data), 'bytes - OK')
    return EVENTS


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
