# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""#89 prototype: draw a private Type A texture inside the stock UI composition.

Unicorn only. Runs stock C1.20 image 2 (0x104787F2) on the two 720x480 layer
copies seen in assisted QEMU live view (tools/probe_ui_compose_order_qemu.py):
the lower layer 0xD0959600 with VG_BLEND_SRC (descriptor +0x2C = 1), then the
UI canvas 0xD045F200 with SRC_OVER. Both are wrapped by the stock import
0x1050B7A0 as format 0xC1 (VG_sABGR_8888) and drawn by 0x1050AE18.

A 10-byte jump at 0x10478E76 calls a Thumb stub before the UI copy is set up.
For a kind-1, 720x480, non-SRC copy it saves the matrix, draws each prepared
tile with 0x1050AE18 under its own matrix (the stock y flip plus the tile
offset) and restores the matrix. Tiles are imported once with the same format.

Every OpenVG wrapper is a host stub. Matrix calls and draws are modelled on
the host (straight-alpha SRC / SRC_OVER, nearest pixel); GPU rounding,
premultiplication, scanout, cache maintenance and timing are not. No device
or card output.

    python tools/type_a_compose_lab.py Z_30_0120.bin
"""
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_INTR, UcError
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.assembly import assemble, jump
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import BASE, StockImage

W, H = 720, 480
IMAGE2, SITE, RESUME = 0x104787F2, 0x10478E76, 0x10478E80
WINDOW = bytes.fromhex('41f22119' '0646' '0421' '4846')   # movw sb,#0x1121; mov r6,r0; movs r1,#4; mov r0,sb
IMPORT, PREPARE, DRAW, FINISH = 0x1050B7A0, 0x1050AF3E, 0x1050AE18, 0x1050A306
GETI, SETI, SETFV, GETFV = 0x1050A47C, 0x1050A406, 0x1050A422, 0x1050A4B0
GETMATRIX, LOADMATRIX, IDENTITY = 0x1050A34E, 0x1050A336, 0x1050A322
TRANSLATE, SCALE, ROTATE = 0x1050A37E, 0x1050A39A, 0x1050A3D2
STUB, STATE, DESC, STACK, STOP = 0x30000000, 0x30001000, 0x30002000, 0x3000F000, 0x30010000
TILE_BUF = 0x31000000
LOWER, UI = 0xD0959600, 0xD045F200
FORMAT = 0xC1                    # VG_sABGR_8888: bytes R, G, B, A in memory
MAX_TILES = 9

# Image-2 descriptors captured at 0x104787F2 in assisted QEMU live view (0x48 bytes).
CAPTURED = {
    LOWER: bytes.fromhex('0000000001000000009695d00000000000000000d002e00100000000d002e001'
                         '00000000000000000000000001000000000000000000000000000000000000000000b9c200030001'),
    UI: bytes.fromhex('000000000100000000f245d00000000000000000d002e00100000000d002e001'
                      '000000000000000000000000000000000000000000000000000000000000000000000000030001'),
}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def wrappers(eg):
    """OpenVG API entries: a push whose next few instructions call 0x1050B9EA or 0x1050A2A4."""
    entries = []
    for addr in range(0x1050A2A0, 0x1050B9EA, 2):
        off = addr - BASE
        if eg[off + 1] not in (0xB5, 0xE9):
            continue
        for k in range(0, 22, 2):
            hi, lo = struct.unpack_from('<HH', eg, off + k)
            if hi & 0xF800 == 0xF000 and lo & 0xD000 == 0xD000:
                s = (hi >> 10) & 1
                j1, j2 = (lo >> 13) & 1, (lo >> 11) & 1
                imm = ((hi & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
                imm |= ((1 - (j1 ^ s)) << 23) | ((1 - (j2 ^ s)) << 22) | (s << 24)
                if s:
                    imm -= 1 << 25
                if addr + k + 4 + imm in (0x1050B9EA, 0x1050A2A4):
                    entries.append(addr)
                break
    return entries


def f32(value):
    return struct.unpack('<f', struct.pack('<I', value & 0xFFFFFFFF))[0]


def over(dst, src):
    """Straight-alpha SRC_OVER on uint8 RGBA, the same rule for model and reference."""
    sa = src[..., 3:4].astype(np.float64) / 255
    da = dst[..., 3:4].astype(np.float64) / 255
    oa = sa + da * (1 - sa)
    rgb = src[..., :3] * sa + dst[..., :3] * da * (1 - sa)
    rgb = np.divide(rgb, oa, out=np.zeros_like(rgb), where=oa > 0)
    return np.concatenate([np.rint(rgb), np.rint(oa * 255)], axis=-1).astype(np.uint8)


# ----- synthetic layers ---------------------------------------------------
def lower_layer():
    y, x = np.mgrid[0:H, 0:W]
    img = np.zeros((H, W, 4), np.uint8)
    img[..., 0] = (x * 3) & 255
    img[..., 1] = (y * 5) & 255
    img[..., 2] = 90
    img[..., 3] = np.where((x // 40 + y // 40) % 3 == 0, 0, 255)    # partly transparent
    return img


def ui_layer():
    img = np.zeros((H, W, 4), np.uint8)
    img[273:370, 474:676] = (20, 20, 20, 160)        # histogram panel, semi-transparent
    img[440:470, 600:700] = (255, 255, 255, 255)     # battery, opaque
    img[220:260, 300:340] = (0, 255, 0, 255)         # AF frame border
    img[222:258, 302:338] = 0
    return img


def level_layer(roll, pitch=0.0):
    """A 3-pixel white line with a 1-pixel dark shadow, radius 420, in canvas space."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float64)
    cx, cy = W / 2, H / 2 + pitch
    t = math.radians(roll)
    d = -(x + .5 - cx) * math.sin(t) + (y + .5 - cy) * math.cos(t)
    along = (x + .5 - cx) * math.cos(t) + (y + .5 - cy) * math.sin(t)
    reach = np.abs(along) <= 420
    img = np.zeros((H, W, 4), np.uint8)
    img[reach & (np.abs(d - 2.5) < 0.5)] = (0, 0, 0, 160)
    img[reach & (np.abs(d) < 1.5)] = (248, 248, 248, 255)
    img[(np.abs(x + .5 - cx) < 6) & (np.abs(y + .5 - cy) < 6) & (img[..., 3] == 0)] = (248, 248, 248, 255)
    return img


def tiles_for(level):
    """Centre tile plus up to four per side along the main axis; 16x8 aligned boxes.

    Aligned boxes overlap. Each level pixel is owned by one tile and the others
    keep it transparent, otherwise a semi-transparent edge is blended twice."""
    ys, xs = np.nonzero(level[..., 3])
    if not len(xs):
        return []
    horizontal = np.ptp(xs) >= np.ptp(ys)
    axis, size = (xs, W) if horizontal else (ys, H)
    centre = size // 2
    edges = [centre - 48, centre + 48]
    span_lo, span_hi = axis.min(), axis.max() + 1
    step_lo = max(1, math.ceil((edges[0] - span_lo) / 4))
    step_hi = max(1, math.ceil((span_hi - edges[1]) / 4))
    cuts = sorted({max(span_lo, edges[0] - k * step_lo) for k in range(5)} |
                  {min(span_hi, edges[1] + k * step_hi) for k in range(5)})
    boxes = []
    for a, b in zip(cuts, cuts[1:]):
        sel = (axis >= a) & (axis < b)
        if not sel.any():
            continue
        x0, x1 = xs[sel].min() & ~15, min(W, (xs[sel].max() + 16) & ~15)
        y0, y1 = ys[sel].min() & ~7, min(H, (ys[sel].max() + 8) & ~7)
        owner = np.zeros((H, W), bool)
        owner[ys[sel], xs[sel]] = True
        boxes.append((int(x0), int(y0), int(x1 - x0), int(y1 - y0), owner))
    require(len(boxes) <= MAX_TILES, 'too many tiles')
    return boxes


# ----- Unicorn ------------------------------------------------------------
class Lab:
    def __init__(self, eg, inject):
        StockImage(eg)
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(eg) + 0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, eg)
        for a, n in ((0x30000000, 0x20000), (TILE_BUF, 0x400000), (0xC1800000, 0x100000),
                     (0xC1D00000, 0x100000), (0xC2000000, 0x100000), (0xC2A00000, 0x100000),
                     (0xD0000000, 0x1000000)):
            u.mem_map(a, n)
        # 0x102185D4 memory-region table: one region covering every address.
        u.mem_write(0xC2A1BE0C, struct.pack('<I', 0xFFFFFFFF))
        self.state = {0x1100: 0x1400, 0x1104: 0x2001, 0x1105: 0x1F00, 0x1170: 0, 0x1102: 1}
        self.fv = {0x1121: [0.0] * 4, 0x1171: [1.0] * 4 + [0.0] * 4}
        self.matrix = np.eye(3)
        self.log, self.handles, self.next_handle = [], {}, 0x2C000000
        self.surface = np.full((H, W, 4), (255, 0, 255, 255), np.uint8)   # stale target
        self.svc = 0
        self.stub_insns = 0
        u.hook_add(UC_HOOK_CODE, self.on_stub, begin=STUB, end=STUB + 0x3FF)
        if inject:
            self.install()
        self.api = set(wrappers(eg))
        require({IMPORT, PREPARE, DRAW, FINISH, GETI, SETI, LOADMATRIX, TRANSLATE} <= self.api, 'wrapper scan')
        u.hook_add(UC_HOOK_INTR, self.on_svc)
        u.hook_add(UC_HOOK_CODE, self.on_api, begin=0x1050A2A0, end=0x1050B9EA)
        for fake in (0x103BD330, 0x10477076, 0x104772A6, 0x10476FC8):
            u.hook_add(UC_HOOK_CODE, self.on_helper, begin=fake, end=fake + 1)

    def install(self):
        u = self.u
        require(bytes(u.mem_read(SITE, 10)) == WINDOW, 'stock bytes at the site')
        u.mem_write(SITE, jump(SITE, STUB, 10))
        call = lambda a: f'movw r12, #{(a | 1) & 0xFFFF}; movt r12, #{a >> 16}; blx r12;'
        # STATE +4 tile count, +8 tiles {tx, ty float bits, data, w | h << 16},
        # +0xC0 saved matrix, +0x100 tile matrix. The matrix is the stock y flip:
        # {1, 0, 0, 0, -1, 0, tx, ty, 1} with ty = 480 - top. Like image 2 itself,
        # each tile is imported (0xC1), prepared (0x1050AF3E) and drawn on every
        # composition; no handle is kept between compositions.
        body = f'''
            push {{r0-r3, r12, lr}};
            ldr r0, [r4, #0x2c]; cmp r0, #0; bne out;
            ldr r0, [r4, #4]; cmp r0, #1; bne out;
            ldr r0, [r4, #0x14]; movw r1, #0x2d0; movt r1, #0x1e0; cmp r0, r1; bne out;
            movw r0, #{STATE & 0xFFFF}; movt r0, #{STATE >> 16};
            ldr r1, [r0, #4]; cmp r1, #0; beq out;
            push {{r4-r8, lr}};
            mov r4, r0;
            add r0, r4, #0xc0; {call(GETMATRIX)}
            add r7, r4, #0x100;
            movs r0, #0; str r0, [r7, #4]; str r0, [r7, #8]; str r0, [r7, #12]; str r0, [r7, #20];
            movt r0, #0x3f80; str r0, [r7]; str r0, [r7, #32];
            movt r0, #0xbf80; str r0, [r7, #16];
            movs r5, #0;
            tile: ldr r1, [r4, #4]; cmp r5, r1; bhs restore;
            add r6, r4, #8; add r6, r6, r5, lsl #4;
            ldr r0, [r6]; str r0, [r7, #24]; ldr r0, [r6, #4]; str r0, [r7, #28];
            mov r0, r7; {call(LOADMATRIX)}
            sub sp, #16;
            ldr r0, [r6, #8]; str r0, [sp]; movs r0, #1; str r0, [sp, #4]; movs r0, #0; str r0, [sp, #8];
            ldr r3, [r6, #12]; uxth r1, r3; lsrs r2, r3, #16; mul r3, r1, r2; lsls r3, r3, #2;
            movs r0, #{FORMAT}; {call(IMPORT)}
            add sp, #16;
            movs r8, r0; beq next;
            {call(PREPARE)}
            mov r0, r8; {call(DRAW)}
            next: adds r5, #1; b tile;
            restore: add r0, r4, #0xc0; {call(LOADMATRIX)}
            pop {{r4-r8, lr}};
            out: pop {{r0-r3, r12, lr}};
            movw sb, #0x1121; mov r6, r0; movs r1, #4; mov r0, sb;
            ldr.w pc, ={RESUME | 1};'''
        self.stub = assemble(body, STUB, 0x400)
        u.mem_write(STUB, self.stub)

    def set_layers(self, lower, ui):
        self.u.mem_write(LOWER, lower.tobytes())
        self.u.mem_write(UI, ui.tobytes())

    def set_level(self, level):
        """Copy the tiles of LEVEL into private buffers (16-byte aligned) and publish them.
        On the camera the buffers then need the clean image 2 applies to cacheable
        sources (0x102185C2 region test, 0x10204B0C), once per texture change."""
        boxes = tiles_for(level)
        records = []
        for i, (x, y, w, h, owner) in enumerate(boxes):
            data = TILE_BUF + i * 0x40000
            part = np.where(owner[y:y + h, x:x + w, None], level[y:y + h, x:x + w], 0)
            self.u.mem_write(data, np.ascontiguousarray(part, np.uint8).tobytes())
            records.append(struct.pack('<ffII', x, H - y, data, w | h << 16))
        self.u.mem_write(STATE + 4, struct.pack('<I', len(records)) + b''.join(records))
        return boxes

    # ----- host OpenVG ---------------------------------------------------
    def args(self, n):
        u = self.u
        regs = [u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        extra = struct.unpack(f'<{n - 4}I', u.mem_read(u.reg_read(UC_ARM_REG_SP), 4 * (n - 4)))
        return regs + list(extra)

    def ret(self, value=0):
        self.u.reg_write(UC_ARM_REG_R0, value & 0xFFFFFFFF)
        self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))

    def on_stub(self, uc, addr, size, _):
        self.stub_insns += 1

    def on_svc(self, uc, number, _):
        self.svc += 1

    def on_helper(self, uc, addr, size, _):
        if addr == 0x103BD330:      # (2, out): current target width | height << 16
            uc.mem_write(self.args(4)[1], struct.pack('<HH', W, H))
        self.ret(0)

    def multiply(self, m):
        self.matrix = self.matrix @ m

    def draw(self, handle):
        img = self.handles[handle]
        if not img['rgba']:
            return                            # only the 0xC1 layers are modelled
        src = np.frombuffer(self.u.mem_read(img['data'], img['w'] * img['h'] * 4),
                            np.uint8).reshape(img['h'], img['w'], 4)
        jj, ii = np.mgrid[0:img['h'], 0:img['w']]
        pts = np.stack([ii + .5, jj + .5, np.ones_like(ii, float)]).reshape(3, -1)
        sx, sy, _ = self.matrix @ pts
        sx, sy = np.floor(sx).astype(int), np.floor(sy).astype(int)
        ok = (sx >= 0) & (sx < W) & (sy >= 0) & (sy < H)
        flat = src.reshape(-1, 4)[ok]
        sx, sy = sx[ok], sy[ok]
        if self.state[0x1104] == 0x2000:
            self.surface[sy, sx] = flat
        else:
            self.surface[sy, sx] = over(self.surface[sy, sx], flat)

    def on_api(self, uc, addr, size, _):
        if addr not in self.api:
            return
        a = self.args(7)
        lr = uc.reg_read(UC_ARM_REG_LR) & ~1
        name = hex(addr)
        if addr == GETI:
            name = 'vgGeti'; self.ret(self.state.get(a[0], 0)); return self.trace(name, lr, a)
        if addr == SETI:
            name = 'vgSeti'; self.state[a[0]] = a[1]
        elif addr in (GETFV, SETFV):
            key, n, ptr = a[:3]
            if addr == GETFV:
                uc.mem_write(ptr, struct.pack(f'<{n}f', *self.fv.get(key, [0.0] * n)[:n]))
            else:
                self.fv[key] = list(struct.unpack(f'<{n}f', uc.mem_read(ptr, 4 * n)))
            name = 'vgGetfv' if addr == GETFV else 'vgSetfv'
        elif addr == GETMATRIX:
            uc.mem_write(a[0], struct.pack('<9f', *self.matrix.T.reshape(-1))); name = 'vgGetMatrix'
        elif addr == LOADMATRIX:
            self.matrix = np.array(struct.unpack('<9f', uc.mem_read(a[0], 36))).reshape(3, 3).T
            name = 'vgLoadMatrix'
        elif addr == IDENTITY:
            self.matrix = np.eye(3); name = 'vgLoadIdentity'
        elif addr == TRANSLATE:
            self.multiply(np.array([[1, 0, f32(a[0])], [0, 1, f32(a[1])], [0, 0, 1]])); name = 'vgTranslate'
        elif addr == SCALE:
            self.multiply(np.diag([f32(a[0]), f32(a[1]), 1])); name = 'vgScale'
        elif addr == ROTATE:
            r = math.radians(f32(a[0])); c, s = math.cos(r), math.sin(r)
            self.multiply(np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])); name = 'vgRotate'
        elif addr == IMPORT:
            h = self.next_handle; self.next_handle += 0x10000
            self.handles[h] = dict(w=a[1], h=a[2], data=a[4],
                                   rgba=a[0] == FORMAT and a[3] == a[1] * a[2] * 4)
            name = 'import'; self.trace(name, lr, a); self.ret(h); return
        elif addr == DRAW:
            name = 'draw'; self.draw(a[0])
        elif addr == FINISH:
            name = 'vgFinish'
        elif addr == PREPARE:
            name = 'prepare'
        self.trace(name, lr, a)
        self.ret(0)

    def trace(self, name, lr, a):
        self.log.append(dict(api=name, lr=lr, args=a[:4], matrix=self.matrix.round(6).tolist(),
                             state=dict(self.state)))

    def native(self, entry, *args):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, STACK - 0x100)
        for reg, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(reg, v)
        u.mem_write(STACK - 0x100, struct.pack(f'<{max(0, len(args) - 4)}I', *args[4:]))
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        if entry in getattr(self, 'api', ()):
            u.reg_write(UC_ARM_REG_PC, entry | 1)
            self.on_api(u, entry, 2, None)
            return u.reg_read(UC_ARM_REG_R0)
        try:
            u.emu_start(entry | 1, STOP, count=2_000_000)
        except UcError as error:
            raise RuntimeError(f'{error} at {u.reg_read(UC_ARM_REG_PC):#x}') from error
        require(u.reg_read(UC_ARM_REG_PC) == STOP, f'{entry:#x} did not return')
        return u.reg_read(UC_ARM_REG_R0)

    def compose(self, descriptors=None):
        start = len(self.log)
        for d in descriptors or (CAPTURED[LOWER], CAPTURED[UI]):
            self.u.mem_write(DESC, d)
            self.log.append(dict(api='image2'))
            self.native(IMAGE2, DESC)
        return self.log[start:]


# ----- checks -------------------------------------------------------------
def from_stub(e):
    return STUB <= e.get('lr', 0) < STUB + 0x400


def strip(log):
    return [(e['api'], e.get('lr'), e.get('args') if e['api'] in ('vgSeti', 'import') else None)
            for e in log if not from_stub(e)]


def canvas(surface):
    return surface[::-1]                     # surface rows are y-up, canvas rows top-down


def check(eg):
    lower, ui = lower_layer(), ui_layer()
    stock = Lab(eg, inject=False)
    stock.set_layers(lower, ui)
    stock_log = stock.compose()
    require(np.array_equal(canvas(stock.surface), over(lower, ui)), 'stock composite model')
    result = dict(stock=dict(finish=sum(e['api'] == 'vgFinish' for e in stock_log),
                             draws=sum(e['api'] == 'draw' for e in stock_log), svc=stock.svc))

    lab = Lab(eg, inject=True)
    lab.set_layers(lower, ui)
    lab.u.mem_write(STATE + 4, bytes(4))
    empty = lab.compose()
    require(strip(empty) == strip(stock_log) and np.array_equal(lab.surface, stock.surface),
            'no-tile run differs from stock')
    stock_log = stock.compose()          # warm state: later passes skip first-time vgSeti calls

    rows, previous = [], None
    for roll, pitch in ((10, 0), (10.5, 0), (27, -16), (42.8, 0), (-165, 8), (90, 0)):
        level = level_layer(roll, pitch)
        boxes = lab.set_level(level)
        lab.surface[:] = (255, 0, 255, 255)       # stale content, never cleared by us
        log = lab.compose()
        ours = [i for i, e in enumerate(log) if e['api'] == 'draw' and from_stub(e)]
        stock_draws = [i for i, e in enumerate(log) if e['api'] == 'draw' and not from_stub(e)]
        require(len(ours) == len(boxes) and stock_draws[0] < min(ours) and max(ours) < stock_draws[1],
                'tiles must sit between the two layer copies')
        require(strip(log) == strip(stock_log), 'stock calls changed')
        imports = sum(e['api'] == 'import' for e in log)
        ui_draw = log[stock_draws[1]]
        require(ui_draw['matrix'] == stock_log[[i for i, e in enumerate(stock_log) if e['api'] == 'draw'][1]]['matrix']
                and ui_draw['state'] == [e for e in stock_log if e['api'] == 'draw'][1]['state'],
                'state at the UI draw differs')
        expect = over(over(lower, level), ui)
        got = canvas(lab.surface)
        require(np.array_equal(got, expect), f'composite mismatch at {roll}')
        visible = level[..., 3] > 0
        semi = visible & (ui[..., 3] > 0) & (ui[..., 3] < 255)
        hidden = visible & (ui[..., 3] == 255)
        stale = int(np.all(got == (255, 0, 255, 255), axis=-1).sum())
        changed_from_last = None if previous is None else int(np.any(got != previous, axis=-1).sum())
        previous = got.copy()
        # Same pose with the graph box of the current Type A (bit 2) cut from the texture.
        avoided = level.copy()
        avoided[273:370, 474:676] = 0
        lab.set_level(avoided)
        lab.surface[:] = (255, 0, 255, 255)
        before = lab.stub_insns
        lab.compose()
        stub_insns = lab.stub_insns - before
        require(np.array_equal(canvas(lab.surface), over(over(lower, avoided), ui)), 'avoided composite')
        semi_after = int((semi & (avoided[..., 3] > 0)).sum())
        rows.append(dict(roll=roll, pitch=pitch, tiles=len(boxes),
                         stub_instructions=stub_insns, under_semi_ui_after_avoid=semi_after,
                         tile_bytes=sum(b[2] * b[3] * 4 for b in boxes),
                         level_pixels=int(visible.sum()), under_opaque_ui=int(hidden.sum()),
                         under_semi_ui=int(semi.sum()), stale_pixels=stale,
                         changed_from_previous=changed_from_last))
    result['poses'] = rows

    skipped = {}
    for name, edit in (('src_copy', (0x2C, 1)), ('kind_2', (4, 2)), ('half_size', (0x14, 0x00F00168))):
        d = bytearray(CAPTURED[UI]); struct.pack_into('<I', d, edit[0], edit[1])
        log = lab.compose([CAPTURED[LOWER], bytes(d)])
        skipped[name] = sum(e['api'] == 'draw' and from_stub(e) for e in log)
    require(not any(skipped.values()), 'stub drew on a skipped copy')
    result['skipped_tile_draws'] = skipped
    result['finish_per_compose'] = sum(e['api'] == 'vgFinish' for e in log)
    result['imports_per_compose'] = dict(stock=sum(e['api'] == 'import' for e in stock_log),
                                         with_level=imports)
    result['stub_bytes'] = len(lab.stub)
    result['import_format'] = hex(FORMAT)
    return result


if __name__ == '__main__':
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'Z_30_0120.bin'
    print(json.dumps(check(extract_eg(source.read_bytes())), indent=1))
