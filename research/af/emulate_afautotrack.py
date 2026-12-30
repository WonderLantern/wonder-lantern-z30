# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF auto-tracking module (research/af/modules/af_autotrack) on a stubbed camera.

Usage: emulate_afautotrack.py AF_AUTOTRACK.bin [OUT.BIN]
Half-presses in this order (stock touch request 0x10466586 and exit 0x1045A21C
are stubs that record their calls):
 1. AF-C auto area, in focus, no subject, frames around (1000..2000, 800..1400)
    -> exactly one touch request {720, 480, centroid in pixels}, and one exit
    when the half-press is released;
 2. AF-S (mode 1) in focus -> nothing;   3. AF-C with a subject -> nothing;
 4. AF-C in focus but the tracking box shown (screen 1) -> nothing;
 5. AF-C not in focus, then in focus later in the same press -> one request.
"""
import struct, sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

HALF, SHOWN, TRK, AREA, AFMODE = 0xC237F680, 0xC237F684, 0xC237F688, 0xC237C7F8, 0xC237C7F9
RESULT, SUBJ, NFR, FR = 0xC25A1E70, 0xC237E3E4, 0xC237CAFC, 0xC237C874


def main(path, out=None):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC2370000, 0x10000), (0xC25A0000, 0x10000),
                 (0xC1832000, 0x1000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000), (0x10000000, 0x500000), (0xC23A0000, 0x10000), (0xC21A0000, 0x20000), (0xC1810000, 0x10000), (0xC1880000, 0x10000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    st = dict(handler=0, text='', files={}, fd=None, touch=[], exit=0, sp=[])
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
        elif addr == 0x10466586:
            sp = u.reg_read(UC_ARM_REG_SP); st['sp'].append(sp % 8)
            st['touch'].append(struct.unpack('<4h', u.mem_read(r(0), 8))); ret(1)
        elif addr == 0x1045A21C:
            st['sp'].append(u.reg_read(UC_ARM_REG_SP) % 8); st['exit'] += 1; ret(1)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE, 0x10466586, 0x1045A21C):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=50_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    W = lambda a, v: u.mem_write(a, struct.pack('<I', v))
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'AF auto-tracking ready', st['text']
    assert call(st['handler'], API, CTX) == 1 and st['text'] == 'Auto-tracking armed, Run=save', st['text']
    tick = struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0]
    frames = [(1000, 800, 1484, 1114), (1496, 800, 1980, 1114), (1000, 1126, 1484, 1440)]
    def state(half=0, mode=2, area=6, result=0, subjects=0, shown=0, trk=0, fr=frames, tm=None):
        W(HALF, half); W(SHOWN, shown); W(TRK, trk); u.mem_write(0xC23A9CB4, struct.pack('<H', tm if tm is not None else 0x202 if trk else 0x200)); W(RESULT, result); W(SUBJ, subjects); W(NFR, len(fr))
        u.mem_write(AREA, bytes([area, mode]))
        u.mem_write(FR, b''.join(struct.pack('<4h', *f) for f in fr))
    def run(n, **kw):
        for _ in range(n):
            state(**kw); t[0] += 50_000; call(tick, 0)
    run(5)
    ui = b'No frame hook' in code                                   # v82 autotrack-ui: frame callback in 0xC1832D2C
    MSG, OUT = 0x20004000, 0x20005000
    def ui_list(box_mode=1, box=(1000, 1200, 1552, 1752)):
        cb = struct.unpack('<I', u.mem_read(0xC1832D2C, 4))[0]
        if not cb: return None
        u.mem_write(MSG, bytes(0x300)); u.mem_write(MSG + 0x24, bytes([box_mode]))
        u.mem_write(MSG + (0x2CA if box_mode == 1 else 0x42), struct.pack('<4h', *box))
        n = call(cb & ~1, MSG, OUT)
        return [struct.unpack_from('<4h', u.mem_read(OUT + 8 * i, 8)) for i in range(n)]
    run(3, half=1, result=1); run(10, half=1, result=2); run(5, half=1, result=2, trk=1)                # press 1
    if ui:
        # v87: in-focus zones the stock AF-C way: candidate points within the threshold of the main
        # point's defocus, inside the 3 x 3 around the window centre (12, 5) -> zone (6, 4)
        z = lambda c, r: (558 + 496 * c, 395 + 326 * r, 558 + 496 * c + 484, 395 + 326 * r + 314)
        BLK = 0xC21A23C0
        u.mem_write(BLK + 0x7E, struct.pack('<2h', 12, 5)); u.mem_write(BLK + 0x54, struct.pack('<i', 500))
        u.mem_write(BLK + 0x64, struct.pack('<H', 1))
        u.mem_write(0xC1885218, struct.pack('<I', 0xC1886000)); u.mem_write(0xC188522C, struct.pack('<I', 0xC1887000))
        u.mem_write(0xC1887038, struct.pack('<i', 1000))
        pts = [(12, 5, 600, 0), (14, 5, 1400, 0), (10, 4, 3000, 0), (12, 8, 500, 0), (13, 4, 500, 3)]
        u.mem_write(0xC1886004, struct.pack('<H', len(pts))); u.mem_write(0xC188D6CC, struct.pack('<H', 1))
        u.mem_write(0xC21B7354, b''.join(struct.pack('<HHiII', x, y, d, ty, 0) for x, y, d, ty in pts))
        u.mem_write(0xC21B7674, struct.pack('<HHiII', 11, 4, 450, 0, 0))              # table B: (11, 4) -> zone (5, 3)
        run(2, half=1, result=2, trk=1)                                             # v90: pointers latched after two equal ticks
        # v89: cell -> zone by the tracking-box fit (the stock chain is not set here): x = 190 cx + 510,
        # y = 284 cy + 450: centre (12, 5) -> (4, 4); (14, 5) -> (5, 4), (10, 4) -> (3, 3), B (11, 4) -> (4, 3)
        assert ui_list() == [z(4, 3), z(4, 4), z(5, 4)], ui_list()
        u.mem_write(BLK + 0x54, struct.pack('<i', 2900))                            # main defocus moves: only (10, 4)
        assert ui_list() == [z(3, 3)], ui_list()
        u.mem_write(BLK + 0x54, struct.pack('<i', 500))
        # pointers not set (0): A's 25-entry window and the fallback threshold 4000, B ignored
        u.mem_write(0xC1885218, struct.pack('<I', 0)); u.mem_write(0xC188522C, struct.pack('<I', 0))
        run(2, half=1, result=2, trk=1)
        assert ui_list() == [z(3, 3), z(4, 4), z(5, 4)], ui_list()
        u.mem_write(BLK + 0x54, struct.pack('<i', 9000)); assert ui_list() == [], ui_list()
        u.mem_write(0xC1885218, struct.pack('<I', 0xC1886000)); u.mem_write(0xC188522C, struct.pack('<I', 0xC1887000))
        u.mem_write(BLK + 0x54, struct.pack('<i', 500))
        # v90: a pointer seen only once (or outside DRAM / 0xC8xxxxxx) is not used: still the fallback
        run(1, half=1, result=2, trk=1); assert ui_list() == [z(3, 3), z(4, 4), z(5, 4)], ui_list()
        run(1, half=1, result=2, trk=1); assert ui_list() == [z(4, 3), z(4, 4), z(5, 4)], ui_list()
        u.mem_write(0xC188522C, struct.pack('<I', 0xC5000000)); run(2, half=1, result=2, trk=1)
        assert ui_list() == [z(3, 3), z(4, 3), z(4, 4), z(5, 4)], ui_list()     # threshold pointer outside: fallback 4000
        u.mem_write(0xC188522C, struct.pack('<I', 0xC1887000)); run(2, half=1, result=2, trk=1)
        # the stock chain set: P = 0xC1889000, set 0, sub (A) 1 -> entry 0xC1885380, tables cx / 3, cy / 2
        u.mem_write(0xC188521C, struct.pack('<I', 0xC1889000)); u.mem_write(0xC1889020, struct.pack('<I', 0))
        u.mem_write(0xC18891A8, struct.pack('<2I', 1, 1))
        u.mem_write(0xC1885384, struct.pack('<2I', 0xC188A000, 0xC188A100))
        u.mem_write(0xC188A000, b''.join(struct.pack('<hh', c // 3, -1) for c in range(25)))
        u.mem_write(0xC188A100, b''.join(struct.pack('<h', c // 2) for c in range(11)))
        run(2, half=1, result=2, trk=1)
        assert ui_list() == [z(4, 3), z(4, 4), z(5, 4)], ui_list()     # drawn by the fit; the table is only logged
        u.mem_write(0xC188521C, struct.pack('<I', 0))
        u.mem_write(BLK + 0x7E, struct.pack('<2h', 24, 10)); assert ui_list() == [], ui_list()   # tracker far away
        u.mem_write(BLK + 0x7E, struct.pack('<2h', 12, 5))
        run(7, half=1, result=1, trk=1); assert ui_list() == [], ui_list()   # out of focus > 300 ms: no frame
        run(1, half=1, result=2, trk=1); assert ui_list() == [z(4, 3), z(4, 4), z(5, 4)]
        snaps = 1
    run(3, trk=1)
    if ui: assert ui_list() == [], ui_list()                        # released, stock still tracking: no frames, no box
    run(5, trk=0)
    if ui: assert ui_list() == [], ui_list()                        # held 0.6 s after the release (no frames)
    run(15, trk=0)
    if ui: assert ui_list() is None                                 # tracking over: cell cleared
    run(10, half=1, mode=1, result=2); run(3)                                                           # AF-S
    run(10, half=1, result=2, subjects=1); run(3)                                                       # subject
    run(10, half=1, result=2, shown=1); run(3, shown=1); run(3)                                         # screen 1
    run(5, half=1, result=1); run(5, half=1, result=0); run(5, half=1, result=2)                         # press 5
    if ui: assert ui_list() == [], ui_list()                        # v85: cell set on the request, before the stock tracking
    run(3)
    if ui:
        run(4, trk=1); assert ui_list() == [], ui_list()            # quick release: the stock tracking starts late, no box
        run(25); assert ui_list() is None
        # v86: a quick re-press while the screen flag F688 of the last tracking is still set
        before, ex = len(st['touch']), st['exit']
        run(3, half=1, result=2)                                    # press 6: request
        run(1, trk=1)                                               # release: exit
        assert ui_list() == [], ui_list()
        run(1, half=1, result=2, trk=1)                             # re-press, the tracker still runs: wait
        assert len(st['touch']) == before + 1
        run(1, half=1, result=2, trk=1, tm=0x200)                   # tracker off, F688 still 1: request at once
        assert len(st['touch']) == before + 2, st['touch']
        run(1, trk=1, tm=0x200); run(30)
        st['touch'] = st['touch'][:before]; st['exit'] = ex
    cx = sum(f[0] + f[2] for f in frames) // (2 * len(frames)); cy = sum(f[1] + f[3] for f in frames) // (2 * len(frames))
    want = (720, 480, cx * 720 // 5568, cy * 480 // 3712)
    assert st['touch'] == [want, want] and st['exit'] == 2, (st['touch'], st['exit'])
    assert all(v == 0 for v in st['sp']), st['sp']                  # 8-byte aligned at every stock call
    assert call(st['handler'], API, CTX) == 1 and st['text'] == ('Saved R4 X4 T' if ui else 'Saved R2 X2 T') + st['text'].split('T')[-1], st['text']
    assert struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0] == 0
    (name, data), = st['files'].items()
    assert name.startswith('A:\\Z30\\AT') and data[:8] in (b'AFAUTO2\0', b'AFAUTO3\0'), name
    if out: open(out, 'wb').write(bytes(data))
    print(name, len(data), 'bytes; requests', st['touch'], 'exits', st['exit'], '- OK')
    return bytes(data)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
