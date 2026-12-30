# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Unicorn verification for Route A oversampled 1080p (WL.PATCH).

Applies the linked card patch to a stock EG image in RAM (simulating the
resident card loader at a real DDR tail base) and executes every patched
function in Unicorn:
1. 0x1020BFF2 / 0x1020BFFC / 0x1020C006 (movie output size lookup):
   r0=0 -> 1280x720, r0=1 -> 1920x1080, r0=2 (4K) -> 1920x1080.
2. 0x1014688E (YUV output buffer descriptor):
   r0=2 (4K) -> width=1920, height=1080, padded=1920x1088, x_off=0 (identical to 1080p).
   r0=0 (720p) -> 1280x720, padded=1280x768.
3. 0x1014696E (YUV frame pool allocator):
   r0=2 (4K) -> 0x339800 per frame in A1/A2, original 0xC6CC00 in A3.
4. 0x1035566C (recording mode table selector):
   4K 30p/25p/24p HIGH/NORM -> records 10..15 (1080p 30/25/24p, 1920x1080, M=3, N=15/12);
   1080p and 720p unchanged.
5. 0x102AC590 (H.264 encoder config builder):
   4K 30p/25p/24p -> enc_cfg[0]=1 (1080p), M=3, N=15/12, 1080p bitrates.
6. 0x102CDEA8 / 0x102CDED0 / 0x102CDFE0 / 0x102CE026 (MP4/MOV metadata):
   res=2 (4K) -> width=1920, height=1080, display=1920x1080, screennail=640x360 + 0x0.
7. 0x10143CD2 (frontend buffer planner):
   4K ([r1, #0x4d5]==2) STILL plans 4000x2268 (stride 6000) — frontend untouched!
"""
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import card
from z30_extensions.features.research import oversampled_1080p as route
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import BASE

TAIL_RUN = 0xC2C70000
RAM_BASE = 0xC0000000
RAM_SIZE = 0x04000000
STACK_TOP = 0xC3F00000
RET_SENTINEL = 0x10020000


def apply_card_patch(stock_eg, patch, tail_base):
    """Apply a parsed card.CardPatch into (rom_bytes, tail_bytes) relocated at tail_base."""
    rom = bytearray(stock_eg)
    delta = tail_base - patch.link_base
    tail = card.relocate(patch.tail, patch.relocs, delta)
    for edit in patch.edits:
        data = card.relocate(edit.replacement, edit.relocs, delta)
        addr = edit.address
        if BASE <= addr < BASE + len(rom):
            rom[addr - BASE:addr - BASE + len(data)] = data
    return bytes(rom), bytes(tail)


def make_uc(rom, tail, tail_base):
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    rom_size = (len(rom) + 0xFFF) & ~0xFFF
    uc.mem_map(BASE, rom_size)
    uc.mem_write(BASE, rom)
    uc.mem_map(RAM_BASE, RAM_SIZE)
    uc.mem_write(tail_base, tail)
    return uc


def call(uc, addr, args=(), stubs=None, max_insns=5000):
    stubs = stubs or {}
    uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
    uc.reg_write(UC_ARM_REG_LR, RET_SENTINEL | 1)
    for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
        uc.reg_write(reg, val)

    def hook(u, a, sz, _):
        if a in stubs:
            stubs[a](u)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR) | 1)

    h = uc.hook_add(UC_HOOK_CODE, hook)
    try:
        uc.emu_start(addr | 1, RET_SENTINEL, count=max_insns)
    finally:
        uc.hook_del(h)
    return uc.reg_read(UC_ARM_REG_R0)


def verify_observer(uc, stock, patch, tail):
    from oversampled_trace import decode
    from unicorn import arm_const as regs
    sites = {e.address for e in patch.edits}
    legacy = route.TRACE_SITE in sites
    scaler = route.TRACE_SITE if legacy else route.MODE0_SITE
    assert sites == {route.JOB_SITE, scaler, 0x102F8C74, 0x103BC43E}
    reference = make_uc(stock, b'', TAIL_RUN)
    trace = TAIL_RUN + tail.index(b'OSB1' if legacy else route.OBSERVE_MAGIC)
    job, request, output, block, params = (0xc3000000 + i*0x10000 for i in range(5))
    addresses = [getattr(regs, f'UC_ARM_REG_R{i}') for i in range(13)] + [UC_ARM_REG_SP, UC_ARM_REG_LR]
    for width, height, grid, src, enabled in ((1920,1080,(32,136),(1866,1058),1),
                                             (3840,2160,(32,17),(3980,2240),1),
                                             (720,404,(12,7),(1400,794),1),
                                             (1920,1080,(30,136),(1392,782),0)):
        for branch in range(3):
            for site in (scaler, route.JOB_SITE):
                results = []
                for u in (reference, uc):
                    def put(addr, *values):
                        u.mem_write(addr, struct.pack(f'<{len(values)}I', *values))
                    put(job+0xc, 0, enabled)
                    put(params+0x388, enabled)
                    put(job+0x3c, *src, width, height)
                    put(job+0x475c, *grid)
                    put(request, request+0x1000, int(branch == 2))
                    put(request+0x1144, request+0x2000)
                    put(request+0x2107, int(branch == 1))
                    put(block+4, block+16)
                    put(block+20, 0x40000)
                    put(params+0x398, *src, width, height, *src)
                    put(params+0x430, *grid)
                    values = [42,43,44,45,job+0x4758,request,0x30000,output,job,block,0,1,23,STACK_TOP,0x10020001]
                    if site == scaler:
                        values[4:6] = [params, job+0x4758]
                        put(job+0x475c, 0, 0)
                    for reg, value in zip(addresses, values):
                        u.reg_write(reg, value)
                    u.emu_start(site | 1, site+12, count=200)
                    assert u.reg_read(regs.UC_ARM_REG_PC) == site+12
                    results.append(([u.reg_read(r) for r in addresses],
                                    [u.mem_read(addr, size) for addr, size in
                                     ((job,0x4770),(output,0x150),(params,0x450),(request,0x2200),(block,32))]))
                assert results[0] == results[1]
            if width != 720 and enabled:
                snapshot = decode(uc.mem_read(trace,260), True, legacy)[f'output_{width}']
                assert snapshot['job']['builder'] == ('0x100ef060','0x100ef318','0x100ef6de')[branch]
                assert snapshot['job']['source'] == snapshot['source'] == src
                assert snapshot['job']['block_bytes'] == 0x40000
                assert snapshot['job']['grid'] == snapshot['packing'] == grid
    for key, s in decode(uc.mem_read(trace,260), True, legacy).items():
        expected = 6 if legacy and key == 'output_1920' else 3
        assert s['hits'] == s['job_hits'] == expected
    print('PASS observer: 4 sites only, 24 stock/observer comparisons and decoded snapshots')


def verify_a4(uc, tail):
    """Replay the B2 4K source, margins and mode, with synthetic context and buffers."""
    from oversampled_trace import decode
    req, ctx, settings, src, dst, job, size, grid, aux = (0xc1000000 + i*0x100000 for i in range(9))

    def put(addr, *values):
        uc.mem_write(addr, struct.pack(f'<{len(values)}I', *values))

    def run(addr, *args):
        result = call(uc, addr, args, max_insns=5000000)
        assert uc.reg_read(UC_ARM_REG_PC) == RET_SENTINEL
        return result

    put(req, ctx, 0, job, req+0x100, 2, 2, 2, 2)
    put(req+0x30, aux, 1, 0, src, dst, 1)
    put(ctx+0x144, settings)
    put(settings, 1)
    put(settings+0x608, 1)
    put(settings+0x4d5, 0x402)
    put(src+0x22, 3980 | (2240 << 16))
    put(dst+4, dst+0x100)
    put(dst+0x100, 0x40000000)
    run(0x1014688e, dst, settings+0x4d5)
    uc.reg_write(UC_ARM_REG_R0, req)
    uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
    uc.emu_start(0x100ef7b9, 0x100ef818, count=5000)
    assert uc.reg_read(UC_ARM_REG_PC) == 0x100ef818
    assert uc.mem_read(job+12,1) == b'\0'
    assert uc.mem_read(job+0x30,2) == bytes([6,6])
    put(job+0x4750, size)
    put(job+0x4758, grid, 0, 0, aux)
    assert run(0x10250bec, job) == 21760
    run(0x100eefb8, job+12, size+16, size+20)
    assert struct.unpack('<II',uc.mem_read(size+16,8)) == (32,17)
    assert run(0x1025127e, job) == 1
    assert run(0x102507ca, job, job+0x130) == 1
    assert run(0x10250df6, job, job+0x130) == 1
    trace = TAIL_RUN + tail.index(route.OBSERVE_MAGIC)
    row = decode(uc.mem_read(trace,260), True)['output_1920']
    assert row['hits'] == 1 and row['packing'] == (32,17), row
    assert row['active'] == (3976,2236) and row['scale_q16'] == (135714,135683), row
    assert row['destination'] == (1920,1080)
    print('PASS A4 mode 0 with B2 geometry: 32x17 plus 32 entries = 23040 bytes')


def main():
    stock = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    patch_file = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'output/oversampled-1080p-a1/Z30/WL.PATCH'
    patch = card.parse(patch_file.read_bytes())
    rom, tail = apply_card_patch(stock, patch, TAIL_RUN)
    uc = make_uc(rom, tail, TAIL_RUN)
    sites = {e.address for e in patch.edits}
    if route.JOB_SITE in sites and 0x10139F44 in sites:
        from stock_video_paths import verify
        return verify(uc, make_uc(stock, b'', TAIL_RUN), sites, TAIL_RUN, STACK_TOP)
    square = route.JOB_SITE in sites and 0x100ef136 in sites
    if route.JOB_SITE in sites and not square:
        return verify_observer(uc, stock, patch, tail)
    diagnostic = route.TRACE_SITE in sites or square
    if diagnostic:
        for site in route.POOL_SITES:
            assert rom[site-BASE:site-BASE+2] == stock[site-BASE:site-BASE+2]

    # 1. Movie size lookup: 0x1020BFF2 / 0x1020BFFC / 0x1020C006
    for fn in (0x1020BFF2, 0x1020BFFC, 0x1020C006):
        for idx, expected in ((0, (1280, 720)), (1, (1920, 1080)), (2, (1920, 1080))):
            ptr = call(uc, fn, (idx,))
            if diagnostic:
                table = 0x115A4CB4 if fn == route.SIZE_LOOKUP_C006 else route.MOVIE_SIZE_TABLE
                assert ptr == table + min(idx, 1)*4
            w, h = struct.unpack('<HH', uc.mem_read(ptr, 4))
            assert (w, h) == expected, f'{fn:#x}({idx}) -> {w}x{h}, expected {expected}'
    print('PASS [1/8] 0x1020BFF2/BFFC/C006 movie size lookups (4K -> 1920x1080, 1080p/720p intact)')

    # 2. YUV buffer descriptor 0x1014688E
    def stub_zero(u):
        dst, n = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        u.mem_write(dst, b'\x00' * n)

    def stub_noop(u):
        u.reg_write(UC_ARM_REG_R0, 0)

    # 0x1014688E calls 0x10199C40 (memset zero) and ends by branching into 0x101461xx;
    # stop right at 0x10146916 after filling +0x1e/+0x20/+0x22/+0x24/+0x26/+0x28.
    for res_code, exp_wh, exp_pad, exp_xoff in (
        (0, (1280, 720), (1280, 768), 0),
        (1, (1920, 1080), (1920, 1088), 0),
        (2, (1920, 1080), (1920, 1088), 0),
    ):
        desc = 0xC3000000
        buf_ptr = 0xC3000200
        res_ptr = 0xC3000300
        uc.mem_write(desc, b'\x00' * 0x80)
        uc.mem_write(buf_ptr, struct.pack('<I', 0xC3100000))
        uc.mem_write(desc + 4, struct.pack('<I', buf_ptr))
        uc.mem_write(res_ptr, bytes([res_code]))
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, RET_SENTINEL | 1)
        uc.reg_write(UC_ARM_REG_R0, desc)
        uc.reg_write(UC_ARM_REG_R1, res_ptr)
        h = uc.hook_add(UC_HOOK_CODE, lambda u, a, sz, _: (
            stub_zero(u) or u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR) | 1)
        ) if a == 0x10199C40 else None)
        try:
            uc.emu_start(0x1014688E | 1, 0x10146916, count=500)
        finally:
            uc.hook_del(h)
        pad_w, pad_h, w, h_out, xoff = struct.unpack('<5H', uc.mem_read(desc + 0x1E, 10))
        assert (w, h_out) == exp_wh, f'0x1014688E({res_code}) wh={w}x{h_out}'
        assert (pad_w, pad_h) == exp_pad, f'0x1014688E({res_code}) pad={pad_w}x{pad_h}'
        assert xoff == exp_xoff, f'0x1014688E({res_code}) xoff={xoff}'
    print('PASS [2/8] 0x1014688E YUV descriptor (4K -> 1920x1080, pad 1920x1088, x_off=0)')

    # 3. Verify frame size and pool size passed to 0x100CC7BC.
    alloc_sizes = {}
    for res_code in (1, 2):
        res_ptr = 0xC3000300
        uc.mem_write(res_ptr, bytes([res_code]))
        uc.mem_write(0xC266488C + 0x44, struct.pack('<I', 0))
        uc.mem_write(0xC18C7550 + 0x0C, struct.pack('<I', 0))
        uc.mem_write(0xC2664734 + 0x2C * 4, struct.pack('<I', 0xC3200000))
        captured = {}

        def on_alloc(u):
            p = u.reg_read(UC_ARM_REG_R0)
            captured['frame_size'] = struct.unpack('<I', u.mem_read(p + 8, 4))[0]
            captured['total_size'] = struct.unpack('<I', u.mem_read(p + 4, 4))[0]
            u.reg_write(UC_ARM_REG_R0, 1)

        stubs = {
            0x10141C94: lambda u: u.reg_write(UC_ARM_REG_R0, 1),
            0x100CC710: lambda u: u.reg_write(UC_ARM_REG_R0, 1),
            0x10199BB0: stub_noop,
            0x10199BAA: stub_noop,
            0x100CC7BC: on_alloc,
            0x1014693C: lambda u: u.emu_stop(),
        }
        call(uc, 0x1014696E, (res_ptr, 0x12), stubs=stubs)
        alloc_sizes[res_code] = captured
        expected_size = 0xc6cc00 if diagnostic and res_code == 2 else 0x339800
        assert captured['frame_size'] == expected_size, f'res={res_code} frame_size={captured}'
        assert captured['total_size'] == expected_size * 0x12
    print('PASS [3/8] 0x1014696E YUV pool allocator', [hex(v['frame_size']) for v in alloc_sizes.values()])

    # 4. Recording mode table selector 0x1035566C
    mode_in = 0xC3000400
    idx_out = 0xC3000410
    expected_map = {
        (0, 2, 0): 10, (0, 2, 1): 11,   # 4K 30p -> 1080p 30p HIGH/NORM
        (0, 3, 0): 12, (0, 3, 1): 13,   # 4K 25p -> 1080p 25p HIGH/NORM
        (0, 4, 0): 14, (0, 4, 1): 15,   # 4K 24p -> 1080p 24p HIGH/NORM
        (1, 0, 0): 6,  (1, 0, 1): 7,    # 1080p 60p intact
        (1, 2, 0): 10, (1, 2, 1): 11,   # 1080p 30p intact
        (1, 5, 0): 16, (1, 5, 1): 17,   # 1080p 120p intact
    }
    for key, exp_rec in expected_map.items():
        uc.mem_write(mode_in, bytes(key))
        uc.mem_write(idx_out, b'\xff')
        call(uc, 0x1035566C, (mode_in, idx_out))
        got = uc.mem_read(idx_out, 1)[0]
        assert got == exp_rec, f'0x1035566C{key} -> {got}, expected {exp_rec}'
    print('PASS [4/8] 0x1035566C mode selector (4K 30/25/24p -> 1080p rows 10..15; 1080p intact)')

    # 5. Encoder config builder 0x102AC590
    def stub_memcpy(u):
        dst, src, n = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)
        u.mem_write(dst, bytes(u.mem_read(src, n)))

    req_buf = 0xC3000500
    enc_out = 0xC3000600
    for fps_code, exp_n in ((2, 15), (3, 12), (4, 12)):
        uc.mem_write(req_buf, b'\x00' * 0x80)
        uc.mem_write(req_buf + 0x6E, bytes([0, fps_code, 0]))  # 4K HIGH
        uc.mem_write(enc_out, b'\x00' * 0x20)
        call(uc, 0x102AC590, (req_buf, enc_out),
             stubs={0x10199C40: stub_zero, 0x10199BDC: stub_memcpy})
        res_out, fps_out, m_out, n_out = struct.unpack('<BBHH', uc.mem_read(enc_out, 6))
        assert res_out == 1, f'enc_cfg res={res_out}, expected 1 (1080p)'
        assert m_out == 3 and n_out == exp_n, f'enc_cfg M={m_out} N={n_out}'
    print('PASS [5/8] 0x102AC590 encoder config builder (4K 30/25/24p -> res=1 [1080p], M=3, N=15/12)')

    # 6. MP4/MOV metadata writers: 0x102CDEA8, 0x102CDED0, 0x102CDFE0, 0x102CE026
    meta_in = 0xC3000700
    meta_out = 0xC3000800
    uc.mem_write(meta_in, b'\x00' * 0x10)
    uc.mem_write(meta_in + 5, bytes([2]))  # 4K
    uc.mem_write(meta_out, b'\x00' * 0x100)
    assert call(uc, 0x102CDEA8, (meta_in, meta_out)) == 1
    assert call(uc, 0x102CDED0, (meta_in, meta_out)) == 1
    assert call(uc, 0x102CDFE0, (meta_in, meta_out)) == 1
    assert call(uc, 0x102CE026, (meta_in, meta_out), stubs={0x1021B2A0: stub_zero}) == 1
    w1, h1 = struct.unpack('<HH', uc.mem_read(meta_out + 0xA0, 4))
    w2, h2 = struct.unpack('<HH', uc.mem_read(meta_out + 0xB2, 4))
    tw, th, sw, sh = struct.unpack('<4H', uc.mem_read(meta_out + 0xB6, 8))
    assert (w1, h1) == (1920, 1080), f'meta +a0/+a2 = {w1}x{h1}'
    assert (w2, h2) == (1920, 1080), f'meta +b2/+b4 = {w2}x{h2}'
    assert (tw, th, sw, sh) == (640, 360, 0, 0), f'screennail = {tw}x{th}, {sw}x{sh}'
    print('PASS [6/8] 0x102CDEA8/ED0/FE0/026 MP4/MOV metadata (4K -> 1920x1080, 1080p screennail)')

    # 7. Frontend buffer planner 0x10143CD2: verify 4K STILL plans 4000x2268 (untouched!)
    plan_out = 0xC3000900
    settings = 0xC3001000
    uc.mem_write(plan_out, b'\x00' * 0x20)
    uc.mem_write(settings, b'\x00' * 0x3000)
    uc.mem_write(settings + 0, bytes([1, 0]))          # movie mode
    uc.mem_write(settings + 4, struct.pack('<I', 0))   # recording intermediate (not LV)
    uc.mem_write(settings + 0x4D5, bytes([2]))         # 4K
    uc.mem_write(settings + 0x4D6, bytes([2]))         # 30p (not 60/50p)
    call(uc, 0x10143CD2, (plan_out, settings))
    stride, fw, fh = struct.unpack('<3H', uc.mem_read(plan_out + 2, 6))
    assert (stride, fw, fh) == (6000, 4000, 2268), f'0x10143CD2 -> stride={stride} {fw}x{fh}'
    print('PASS [7/8] 0x10143CD2 frontend buffer planner (4K still plans 4000x2268, stride 6000)')

    # 8. IPU backend job builder 0x100EF060: verify 4K ([0x4d5]==2) uses 1080p output mode (6,3 / 0x40)
    req_ipu = 0xC3004000
    job_buf = 0xC3004100
    ctx_obj = 0xC3004200
    in_desc = 0xC3004600
    out_desc = 0xC3004700
    uc.mem_write(req_ipu, b'\x00' * 0x100)
    uc.mem_write(job_buf, b'\x00' * 0x200)
    uc.mem_write(ctx_obj, b'\x00' * 0x200)
    uc.mem_write(in_desc, b'\x00' * 0x80)
    uc.mem_write(out_desc, b'\x00' * 0x80)
    uc.mem_write(req_ipu + 0x00, struct.pack('<I', ctx_obj))
    uc.mem_write(req_ipu + 0x08, struct.pack('<I', job_buf))
    uc.mem_write(req_ipu + 0x34, struct.pack('<I', 1))          # enable output
    uc.mem_write(req_ipu + 0x3C, struct.pack('<I', in_desc))
    uc.mem_write(req_ipu + 0x40, struct.pack('<I', out_desc))
    uc.mem_write(ctx_obj + 0x144, struct.pack('<I', settings))  # settings[0x4d5] == 2 (4K)
    uc.mem_write(ctx_obj + 0x150, struct.pack('<I', 0))         # no warp
    uc.mem_write(in_desc + 0x22, struct.pack('<HH', 3976, 2236))
    uc.mem_write(out_desc + 0x22, struct.pack('<HH', 1920, 1080))
    uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
    uc.reg_write(UC_ARM_REG_LR, RET_SENTINEL | 1)
    uc.reg_write(UC_ARM_REG_R0, req_ipu)
    uc.emu_start(0x100EF060 | 1, 0x100EF1D0, count=500)
    # job_buf + 0x0C is r1 in 0x100EF060
    r1_base = job_buf + 0x0C
    out_w, out_h = struct.unpack('<II', uc.mem_read(r1_base + 0x38, 8))
    m24, m25 = uc.mem_read(r1_base + 0x24, 2)
    align8 = struct.unpack('<I', uc.mem_read(r1_base + 0x08, 4))[0]
    assert (out_w, out_h) == (1920, 1080), f'IPU out={out_w}x{out_h}'
    assert (m24, m25, align8) == (6, 6 if square else 3, 0x40), f'IPU mode=({m24},{m25}) align={align8:#x}'
    print(f'PASS [8/8] 0x100EF060 IPU job builder (4K -> 1920x1080, mode 6/{m25}, align 0x40)')

    if square:
        verify_a4(uc, tail)
    elif diagnostic:
        from oversampled_trace import decode
        trace = TAIL_RUN + tail.index(route.TRACE_MAGIC) + 4
        params = 0xC3100000
        # Drive the actual packer through the relocated probe, including
        # a non-recording output that must leave both snapshots unchanged.
        for slot, src, dst in ((0,(1866,1058),(1920,1080)), (1,(4000,2268),(1920,1080)),
                               (None,(4000,2268),(720,404))):
            uc.mem_write(r1_base + 0x30, struct.pack('<4I', *src, *dst))
            call(uc, 0x102507CA, (job_buf, params))
            uc.mem_write(job_buf+0x4758, struct.pack('<I', 0xC3200000))
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.reg_write(UC_ARM_REG_R0, job_buf)
            uc.reg_write(UC_ARM_REG_R1, params)
            uc.emu_start(0x10250DF7, route.TRACE_SITE+12, count=2_000_000)
            assert uc.mem_read(job_buf+0x475c, 8) == uc.mem_read(params+0x430, 8)
            if slot is not None:
                row = struct.unpack('<16I', uc.mem_read(trace + 64*slot, 64))
                assert row[0] == 1 and row[2:8] == (*src, *dst, *src), row
                assert row[14:] == ((63681,64193), (136475,137533))[slot], row
        snapshots = decode(uc.mem_read(trace-4, 132))
        assert [s['hits'] for s in snapshots.values()] == [1, 1]
        assert snapshots['source_under_3072']['source'] == (1866, 1058)
        assert snapshots['source_3072_or_wider']['source'] == (4000, 2268)
        print('PASS A3 independent scaler snapshots and original packer stores')
    print('ALL UNICORN CHECKS PASSED')


if __name__ == '__main__':
    main()
