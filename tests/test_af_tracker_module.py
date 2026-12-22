# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the built-in AF-C tracker module (modules/af_tracker, v56) on synthetic live views.

The live view sits in the camera's four rotating Y buffers (v46 / v47: 720 x 480,
pitch 768, the bank-0 address changes every tick); the on-screen zone list is what
the camera would show. The module's work area (the loader's block) follows the context
(CTX + 128); the stock clock advances 25 ms a frame. Needs arm-none-eabi-gcc (the module is
compiled here) and unicorn; skipped without them.
"""
import os, random, shutil, struct, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_READ
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, \
        UC_ARM_REG_R5, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
except ImportError:                                   # pragma: no cover
    Uc = None

TRK, WCELL, ZCELL, SCELL = 0xC1832D28, 0xC1832D30, 0xC1832D2C, 0xC1832D40
LCD, BLOCK, GROUP_SIZE, GRID = 0x20144000, 0xC21A23C0, 0xC18851AA, 0xC21B1200
WIN4 = 0xC18852E4                         # AF search window size (cells), stock 11 x 9
BUFS = [0xEEE5A800, 0xEF01E800, 0xEF1E2800, 0xEF3A6800]
PITCH = 768
LOAD, API, CTX, STACK, RET = 0x30000000, 0x20000000, 0x20000100, 0x2000F000, 0x10310000   # v58: the work area ends at 0x20007160
PERIOD = 0xC2379000 + 0x20
# struct G (af_tracker.c): word offsets of the fields the tests read
F = dict(state=16, miss=24, has_prev=32, x=40, y=44, good=60, steer=64, pzx=68, pzy=72, retakes=88, recovers=92)
TMPL = 1172                               # sizeof(struct tmpl): px[576], pc[576], contrast, x, y, t, k
F.update(cur_t=96 + 1164, cur_k=96 + 1168, jumps=96 + 2 * TMPL + 8, softs=96 + 2 * TMPL + 12)   # v58: prev / tmp in the work area
F.update(skipped=F['jumps'] + 52, picks=F['jumps'] + 56, pick_near=F['jumps'] + 60, pick_fb=F['jumps'] + 64, pick_none=F['jumps'] + 68)
CUR = 96                                  # struct tmpl cur (asserted in af_tracker.c)
IDLE, ACQUIRE, TRACK = 0, 1, 2

rng = random.Random(11)


def texture(side, levels, block=8):
    cells = [[rng.choice(levels) for _ in range(side // block + 1)] for _ in range(side // block + 1)]
    return [bytes(cells[y // block][x // block] for x in range(side)) for y in range(side)]


OBJ = 96
TEX_A = texture(OBJ, (20, 60, 200, 240))
TEX_B = texture(OBJ, (40, 90, 160, 230))
SPECKLE = [bytes(((100 + x // 12 + y // 10 + rng.randrange(3)) & 0xFF) for x in range(PITCH)) for y in range(480)]
FLAT = [bytes([118]) * PITCH for _ in range(480)]
# a defocused background: a smooth, wide gradient (no detail an 80 px patch can lock on)
BLUR = [bytes((min(255, 20 + x // 3 + y // 4)) for x in range(PITCH)) for y in range(480)]


def zone_of(px, py):
    zx = min(8, max(0, (px * 5568 // 720 - 800 + 248) // 496))
    zy = min(8, max(0, (py * 3712 // 480 - 552 + 163) // 326))
    return zy * 9 + zx


def cell_of(px, py):
    cx = min(24, max(0, round((px * 5568 / 720 - 800) / 248) + 1))
    cy = min(10, max(0, round((py * 3712 / 480 - 552) * 8 / 7 / 326) + 1))
    return cx, cy


def _has_gcc():
    """True when a POSIX shell with arm-none-eabi-gcc is available (Linux / WSL; build.sh needs sh)."""
    try:
        return subprocess.run(['sh', '-c', 'command -v arm-none-eabi-gcc'], capture_output=True).returncode == 0
    except OSError:
        return False


GCC = _has_gcc()


@unittest.skipIf(Uc is None or not GCC, 'needs unicorn, a POSIX shell and arm-none-eabi-gcc')
class TrackerModuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        elf = Path(tmp) / 'm.elf'
        flags = getattr(cls, 'FLAGS', ['-DSTOCK_TRACK=0']) + os.environ.get('AF_TRACKER_FLAGS', '').split()   # v75: the template tracker (the product starts the stock one)
        subprocess.run(['sh', str(ROOT / 'modules' / 'af_tracker' / 'build.sh'), str(Path(tmp) / 'm.bin'), *flags],
                       check=True, env=dict(os.environ, AF_TRACKER_ELF=str(elf)))
        cls.code = (Path(tmp) / 'm.bin').read_bytes()
        nm = subprocess.run(['arm-none-eabi-nm', str(elf)], capture_output=True, text=True, check=True).stdout
        cls.G = next(int(line.split()[0], 16) for line in nm.splitlines() if line.split()[-1] == 'G')
        shutil.rmtree(tmp)

    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (0xC1832000, 0x1000), (LCD, 0x2000),
                     (0xC2370000, 0x10000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000),
                     (0x10000000, 0x400000), (0xEEE00000, 0x800000), (0xC1885000, 0x1000), (0xC21A0000, 0x20000),
                     (0xC1807000, 0x1000), (0xC23A0000, 0x10000), (0xC25A0000, 0x10000)):   # v91: + the stock tracker's mode, the AF result
            u.mem_map(a, n)
        u.mem_write(LOAD, self.code)
        # the stock IMU task period: [[0xC1807DDC + 4] + 0x1A8] + 0x20 = 50 ms
        u.mem_write(0xC1807DDC + 4, struct.pack('<I', 0xC2378000))
        u.mem_write(0xC2378000 + 0x1A8, struct.pack('<I', 0xC2379000))
        u.mem_write(PERIOD, struct.pack('<I', 50))
        u.mem_write(GROUP_SIZE, struct.pack('<2h', 3, 3))
        u.mem_write(WIN4, struct.pack('<2h', 11, 9))
        u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2))
        u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
        u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
        for o, v in {0x204: 720 | 480 << 16, 0x240: PITCH, 0x260: 0}.items():
            u.mem_write(LCD + o, struct.pack('<I', v))
        self.choice = 1                                   # v59: OFF / ON (3 x 3)
        self.handler = 0
        self.now_us = 1_000_000
        self.step_us = 25_000
        self.us_per_read = 0
        self.inval = []                                   # (start, end) since the tick began
        self.bad_reads = []
        self.reads = 0

        def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])

        def ret(v):
            u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            if addr == 0x10300000:
                self.assertEqual(r(0), 0x4146544B); ret(self.choice)
            elif addr == 0x10300020:
                self.handler = r(0); ret(1)
            elif addr == 0x101D8300:                      # stock microsecond clock: 25 ms a frame
                u.mem_write(r(0), struct.pack('<Q', self.now_us)); ret(0)
                self.now_us += self.us_per_read             # a slow camera: time passes within a tick
            elif addr == 0x10035AAC:
                self.assertIn((r(2), r(3)), ((2, 2), (1, 2))); self.assertEqual(r(0) % 64, 0)   # invalidate; clean (the ZMOD's file)
                self.inval.append((r(0), r(0) + r(1))); ret(1)
        for a in (0x10300000, 0x10300020, 0x10035AAC, 0x101D8300):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)

        def on_read(uc, access, addr, size, value, _):
            self.reads += 1
            if not any(a <= addr and addr + size <= b for a, b in self.inval):
                self.bad_reads.append(addr)
        u.hook_add(UC_HOOK_MEM_READ, on_read, begin=0xEEE00000, end=0xEF600000)
        self.assertEqual(self.call(LOAD, API, CTX), 1)
        self.assertEqual(self.call(self.handler, API, CTX), 1)
        self.seq = 0
        self.frame([], [], half=0)

    # -- helpers ---------------------------------------------------------------------
    def call(self, fn, *args, r5=0):
        u = self.u
        for i, v in enumerate(args):
            u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[i], v)
        u.reg_write(UC_ARM_REG_R5, r5)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=400_000_000)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        return u.reg_read(UC_ARM_REG_R0)

    def g(self, name):
        return struct.unpack('<i', self.u.mem_read(LOAD + self.G + F[name], 4))[0]

    def cell(self, a):
        return struct.unpack('<I', self.u.mem_read(a, 4))[0]

    def frame(self, objs, zones, half=1, bg=SPECKLE, mode=2, area=6):
        self.seq += 1
        a = BUFS[self.seq % 4]
        rows = [bytearray(r) for r in bg]
        for tex, ox, oy in objs:
            for j, line in enumerate(tex):
                if 0 <= oy + j < 480:
                    x0, x1 = max(0, ox), min(720, ox + len(line))
                    if x1 > x0:
                        rows[oy + j][x0:x1] = line[x0 - ox:x1 - ox]
        self.u.mem_write(a, b''.join(bytes(r) for r in rows)); self.u.mem_write(LCD + 0x210, struct.pack('<I', a))
        self.u.mem_write(0xC237C7F8, bytes([area, mode])); self.u.mem_write(0xC237F680, struct.pack('<I', half))
        self.u.mem_write(0xC237D5B0, struct.pack('<I', len(zones)))
        if zones:
            self.u.mem_write(0xC237D5BA, struct.pack(f'<{len(zones)}H', *zones))
        self.inval = []
        self.now_us += self.step_us
        tick = self.cell(TRK)
        if tick:
            self.call(tick, 0)
        self.assertEqual(self.bad_reads, [], 'frame read without a covering invalidate')
        return self.reads

    def window(self):
        return struct.unpack('<2h', self.u.mem_read(BLOCK + 0x7E, 4))

    def clear_window(self):
        self.u.mem_write(BLOCK + 0x7E, struct.pack('<2h', -1, -1))

    def follow(self, start, velocity, ticks, tex=TEX_A, bg=SPECKLE, others=()):
        """Object at start (top-left) moving by velocity per tick; the camera shows its zone."""
        x, y = start
        errs = []
        for i in range(ticks):
            cx, cy = x + OBJ // 2, y + OBJ // 2
            self.frame([(tex, x, y), *others], [zone_of(cx, cy)], bg=bg)
            if self.g('state') == TRACK and self.g('good'):
                errs.append((self.g('x') - cx, self.g('y') - cy))
            x += velocity[0]; y += velocity[1]
        # the track keeps the point it locked (a zone centre on the object): report the drift
        drift = [max(abs(ex - errs[0][0]), abs(ey - errs[0][1])) for ex, ey in errs]
        if errs:
            self.assertLessEqual(max(abs(errs[0][0]), abs(errs[0][1])), OBJ // 2, 'locked off the object')
        return drift, (x, y)

    # -- tests -----------------------------------------------------------------------
    def test_follows_slow_and_fast_motion(self):
        for v in ((4, 0), (16, 0), (32, 8), (48, 0), (64, 16)):
            with self.subTest(v=v):
                self.frame([], [], half=0)
                self.assertEqual(self.g('state'), IDLE)
                ticks = 9 if abs(v[0]) > 40 else 14
                errs, _ = self.follow((60, 150), v, ticks)
                self.assertEqual(self.g('state'), TRACK, v)
                self.assertEqual(self.g('miss'), 0, v)
                # locked within two ticks of the zones showing, never drifting by more than 8 px
                self.assertGreaterEqual(len(errs), ticks - 3, (v, errs))
                self.assertLessEqual(max(errs), 8, (v, errs))

    def test_a_thin_subject_is_followed(self):
        # a 16 px wide dark pole with a few marks, over the speckled background
        pole = [bytes(([30] * 16) if (y // 12) % 3 else ([200] * 16)) for y in range(OBJ)]
        x, y = 200, 150
        drift = []
        for i in range(12):
            self.frame([(pole, x, y)], [zone_of(x + 8, y + 48)])
            if self.g('state') == TRACK and self.g('good'):
                drift.append(self.g('x') - x)
            x += 10
        self.assertEqual(self.g('state'), TRACK)
        self.assertGreaterEqual(len(drift), 9, drift)
        self.assertLessEqual(max(drift) - min(drift), 8, drift)

    def test_a_flat_view_is_never_locked_and_never_steered(self):
        self.clear_window()
        for _ in range(12):
            self.frame([], [zone_of(360, 240)], bg=FLAT)
        self.assertEqual(self.g('state'), ACQUIRE)
        self.assertEqual(self.window(), (-1, -1))           # the camera's search window is left alone

    def test_a_blurred_background_is_not_locked(self):
        self.clear_window()
        for _ in range(12):
            self.frame([(TEX_B, 520, 60)], [zone_of(200, 300)], bg=BLUR)
        self.assertEqual(self.g('state'), ACQUIRE)
        self.assertEqual(self.window(), (-1, -1))

    def test_losing_the_view_stops_steering_and_never_runs_to_a_corner(self):
        errs, (x, y) = self.follow((300, 200), (12, -8), 10)
        self.assertEqual(self.g('state'), TRACK)
        hold = (self.g('x'), self.g('y'))
        for i in range(26):                                    # the view goes flat (lens cap, defocus): 0.6 s at 25 ms (v56)
            self.frame([], [], bg=FLAT)
            self.assertEqual(self.g('good'), 0)
            if self.g('state') == TRACK:
                self.assertEqual((self.g('x'), self.g('y')), hold)  # holds still, no coasting
        self.assertEqual(self.g('state'), ACQUIRE)
        self.assertEqual(self.g('has_prev'), 1)
        # once lost (v57: not while held), no hook steers: the group centre and the pick are the camera's
        cen = 0x20005000
        self.u.mem_write(cen, struct.pack('<2h', 4, 6))
        self.call(self.cell(WCELL), 0x101A9F9D, cen, cen + 8, cen + 16)
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(cen, 4)), (4, 6))

    def test_a_low_contrast_subject_then_a_flat_view_does_not_run_to_the_top_left(self):
        # v53 on hardware: the box ran to the top-left corner. A flat view scored the same at
        # every offset, the first (top-left) one won each tick and the velocity carried it on.
        low = texture(OBJ, (100, 135))
        for i in range(8):
            self.frame([(low, 300 + 12 * i, 200 - 8 * i)], [zone_of(348 + 12 * i, 248 - 8 * i)])
        self.assertEqual((self.g('state'), self.g('good')), (TRACK, 1))
        hold = (self.g('x'), self.g('y'))
        self.clear_window()
        for _ in range(26):
            self.frame([], [zone_of(348, 248)], bg=FLAT)
            self.assertEqual(self.g('good'), 0)
            if self.g('state') == TRACK:                      # v57: held, still steering at the hold
                self.assertEqual((self.g('x'), self.g('y')), hold)
                self.assertEqual(self.window(), cell_of(*hold))
        self.clear_window()
        self.frame([], [zone_of(348, 248)], bg=FLAT)
        self.assertEqual(self.window(), (-1, -1))              # lost: no steering
        self.assertNotEqual(self.g('state'), TRACK)

    def test_a_lost_object_is_found_again_where_it_comes_back(self):
        _, (x, y) = self.follow((150, 200), (4, 0), 12)
        lost_at = (self.g('x'), self.g('y'))
        for _ in range(26):                                    # A hidden for 0.65 s; the camera shows B (far: not locked for 1 s, v56)
            self.frame([(TEX_B, 520, 60)], [zone_of(568, 108)])
        self.assertEqual(self.g('has_prev'), 1)
        self.assertNotEqual(self.g('state'), IDLE)
        for _ in range(20):                                    # A back where it was (searched every 0.2 s)
            self.frame([(TEX_A, x, y), (TEX_B, 520, 60)], [zone_of(568, 108)])
        self.assertEqual(self.g('state'), TRACK)
        self.assertEqual(self.g('has_prev'), 0)
        self.assertLessEqual(abs(self.g('x') - lost_at[0]), 8)

    def test_pick_group_and_zones_agree_with_the_focus(self):
        _, (x, y) = self.follow((250, 180), (6, 0), 10)
        tx, ty = self.g('x'), self.g('y')
        near = cell_of(tx, ty)
        self.assertEqual(self.window(), near)                  # the camera's next window is on the track
        u = self.u
        u.mem_write(GRID, b'\xff' * 5600); u.mem_write(GRID + 0xA, struct.pack('<4h', 0, 0, 24, 10))
        far = (22 if near[0] < 12 else 2, 1 if near[1] > 5 else 9)
        beside = (near[0] + 1, near[1])
        for idx, (cx, cy) in ((7, beside), (8, near), (9, far)):
            u.mem_write(GRID + 0x14 + cy * 500 + cx * 20, struct.pack('<H', idx))
        REQ, TABLE, LST = 0xC21A8000, 0xC21A9000, 0x20007000
        u.mem_write(REQ, struct.pack('<2I', 0, TABLE))
        for idx, kind in {7: 0, 8: 3, 9: 1}.items():
            u.mem_write(TABLE + 16 * idx + 8, struct.pack('<I', kind))
        pick = self.cell(SCELL)
        # the camera picked 9 (far); 8 is on the track but type 3; 7 beside the track, valid
        u.mem_write(LST, struct.pack('<2H', 1, 1) + struct.pack('<HHi', 9, 0, 0))
        self.assertEqual(self.call(pick, 9, LST, r5=REQ), 7)
        self.assertEqual(self.g('steer'), 1)
        pz = (self.g('pzx'), self.g('pzy'))
        cx, cy = beside
        zone = zone_of((800 + 248 * (cx - 1)) * 720 // 5568, (552 + 326 * 7 * (cy - 1) // 8) * 480 // 3712)
        self.assertEqual(pz, (zone % 9 + 1, zone // 9 + 1))
        # the group centre is the zone of the point picked
        cen = 0x20005000
        u.mem_write(cen, struct.pack('<2h', 1, 1))
        self.call(self.cell(WCELL), 0x101A9F9D, cen, cen + 8, cen + 16)
        self.assertEqual(struct.unpack('<2h', u.mem_read(cen, 4)), pz)
        # v67, shown zones: the reported in-focus zones overlapping the tracked subject
        tz = zone_of(tx, ty)
        blk = 0x20006000
        near_z = tz                                            # v67: the zone under the subject
        far_z = 0 if tz > 20 else 80
        listed = [near_z, far_z]
        u.mem_write(blk + 0xBC, struct.pack(f'<{len(listed) + 1}H', len(listed), *listed))
        self.call(self.cell(ZCELL), blk)
        n = struct.unpack('<H', u.mem_read(blk + 0xBC, 2))[0]
        shown = list(struct.unpack(f'<{n}H', u.mem_read(blk + 0xBE, 2 * n)))
        self.assertEqual(shown, [near_z])                      # the far one is not shown
        # v63: none near the track (or none at all): none shown (no green where nothing focused)
        for listed in ([far_z], []):
            u.mem_write(blk + 0xBC, struct.pack(f'<{len(listed) + 1}H', len(listed), *listed))
            self.call(self.cell(ZCELL), blk)
            self.assertEqual(struct.unpack('<H', u.mem_read(blk + 0xBC, 2))[0], 0)
        # a class-list candidate near the track wins over a closer point of another class
        u.mem_write(TABLE + 16 * 8 + 8, struct.pack('<I', 0))
        u.mem_write(LST, struct.pack('<2H', 2, 1) + struct.pack('<HHi', 9, 0, 0) + struct.pack('<HHi', 7, 0, 0))
        self.assertEqual(self.call(pick, 9, LST, r5=REQ), 7)
        u.mem_write(LST, struct.pack('<2H', 1, 1) + struct.pack('<HHi', 9, 0, 0))
        self.assertEqual(self.call(pick, 9, LST, r5=REQ), 8)
        # v58: nothing valid near the track: the valid point of the window nearest the track (9,
        # far), not left to the camera (which may have picked anything)
        for idx in (7, 8):
            u.mem_write(TABLE + 16 * idx + 8, struct.pack('<I', 3))
        self.assertEqual(self.call(pick, 5, LST, r5=REQ), 9)
        self.assertEqual(self.g('steer'), 1)
        # no valid point in the window at all: the camera's pick, and group / zones stay stock
        u.mem_write(TABLE + 16 * 9 + 8, struct.pack('<I', 3))
        self.assertEqual(self.call(pick, 5, LST, r5=REQ), 5)
        self.assertEqual(self.g('steer'), 0)
        u.mem_write(cen, struct.pack('<2h', 2, 3))
        self.call(self.cell(WCELL), 0x101A9F9D, cen, cen + 8, cen + 16)
        z = zone_of(tx, ty)                                    # v57: the group stays on the track's zone
        self.assertEqual(struct.unpack('<2h', u.mem_read(cen, 4)), (z % 9 + 1, z // 9 + 1))

    def test_reads_stay_small(self):
        before = self.frame([], [], half=0)
        _, (x, y) = self.follow((200, 200), (8, 0), 6)
        n0 = self.reads
        self.frame([(TEX_A, x, y)], [zone_of(x + 48, y + 48)])
        self.assertEqual(self.g('state'), TRACK)
        # one tracking tick (v56): coarse up to 40 x 40 + up to four fine 26 x 26 windows (three
        # candidates and the chosen one again); v58: an 8 px template reads 8 words a sample
        self.assertLessEqual(self.reads - n0, 8 * 40 * 40 + 4 * 26 * 26 + 8)
        self.assertGreater(before, -1)

    def test_tracking_ticks_every_25_ms_and_stock_period_comes_back(self):
        self.assertEqual(self.cell(PERIOD), 50)
        self.follow((200, 200), (8, 0), 4)
        self.assertEqual(self.cell(PERIOD), 33)                # v62: 33 ms less the tick's work (none here)
        self.us_per_read = 2000                                 # a slow tick (several ms of work)
        self.follow((240, 200), (4, 0), 3)
        self.assertLess(self.cell(PERIOD), 33)
        self.assertGreaterEqual(self.cell(PERIOD), 6)
        self.us_per_read = 0
        self.frame([], [], half=0)
        self.assertEqual(self.cell(PERIOD), 50)                # released
        self.choice = 0
        self.frame([(TEX_A, 300, 200)], [zone_of(348, 248)])
        self.assertEqual(self.cell(PERIOD), 50)                # OFF: never touched
        self.choice = 1
        self.frame([], [], half=0)
        self.u.mem_write(PERIOD, struct.pack('<I', 10))         # someone else's period (gyro e-VR): left alone
        self.frame([(TEX_A, 300, 200)], [zone_of(348, 248)])
        self.assertEqual(self.cell(PERIOD), 10)

    def test_sub_pixel_steps(self):
        # one pixel a tick: the track must move by about one pixel a tick, not in 4 px jumps
        xs = []
        x = 200
        for i in range(16):
            self.frame([(TEX_A, x, 180)], [zone_of(x + 48, 228)])
            if self.g('state') == TRACK and self.g('good'):
                xs.append(self.g('x') - x)
            x += 1
        self.assertGreaterEqual(len(xs), 12, xs)
        self.assertLessEqual(max(xs) - min(xs), 3, xs)

    def test_a_drifted_template_recovers_on_the_anchor(self):
        self.follow((200, 200), (6, 0), 8)
        x0 = self.g('x')
        # corrupt the adapted template (as if it had drifted onto the background)
        self.u.mem_write(LOAD + self.G + CUR, bytes(500))
        errs, _ = self.follow((248, 200), (6, 0), 6)
        self.assertEqual(self.g('state'), TRACK)
        self.assertEqual(self.g('good'), 1)
        self.assertLessEqual(abs(self.g('x') - (x0 + 6 * 6)), 12)
        self.assertGreaterEqual(self.g('recovers'), 1)

    def test_a_subject_coming_closer_is_held(self):
        # the subject grows 3 % a tick (a person walking towards the camera)
        import itertools
        x, y, scale = 300, 180, 1.0
        held = 0
        for i in range(14):
            side = int(OBJ * scale)
            tex = [bytes(TEX_A[int(r / scale)][int(c / scale)] for c in range(side)) for r in range(side)]
            cx, cy = x + side // 2, y + side // 2
            self.frame([(tex, cx - side // 2, cy - side // 2)], [zone_of(cx, cy)])
            if self.g('state') == TRACK and self.g('good'):
                held += abs(self.g('x') - cx) <= side // 2 and abs(self.g('y') - cy) <= side // 2
            scale *= 1.03; x -= 1; y -= 1
        self.assertGreaterEqual(held, 10, held)

    def test_a_subject_going_away_is_held(self):
        x, y, scale = 260, 140, 1.6
        held = 0
        for i in range(14):
            side = int(OBJ * scale)
            tex = [bytes(TEX_A[int(r / scale)][int(c / scale)] for c in range(side)) for r in range(side)]
            cx, cy = x + side // 2, y + side // 2
            self.frame([(tex, cx - side // 2, cy - side // 2)], [zone_of(cx, cy)])
            if self.g('state') == TRACK and self.g('good'):
                held += abs(self.g('x') - cx) <= side // 2 and abs(self.g('y') - cy) <= side // 2
            scale /= 1.03; x += 1; y += 1
        self.assertGreaterEqual(held, 10, held)

    # -- v56 (2026-11-27): look-alikes, fast moves, size from the zones, blur ----------
    def test_a_look_alike_beside_the_subject_does_not_pull_the_track(self):
        # a second copy of the subject 136 px to the right, still; the subject drifts slowly
        x, y = 200, 180
        on = 0
        for i in range(24):
            self.frame([(TEX_A, x, y), (TEX_A, 336 + 120, 180)], [zone_of(x + 48, y + 48)])
            if self.g('state') == TRACK:
                self.assertLess(abs(self.g('x') - (x + 48)), 40, (i, self.g('x'), x))
                on += self.g('good')
            x += 3 if i < 12 else -3
        self.assertGreaterEqual(on, 20)

    def test_a_blurred_repeating_texture_holds_its_place(self):
        # soft vertical bars every 40 px (a defocused fence / curtain); the camera's zone on it
        bars = [bytes(int(110 + 50 * __import__('math').sin(2 * 3.14159 * (x + 7 * (y // 24)) / 40)) & 255
                      for x in range(PITCH)) for y in range(480)]
        mark = [bytes(30 if (r // 10 + c // 10) % 2 else 220 for c in range(24)) for r in range(24)]
        x, off = 300, None
        for i in range(20):                                     # the camera pans slowly: everything moves together
            sh = 2 * i
            bg = [line[sh:] + line[:sh] for line in bars]
            self.frame([(mark, x - sh, 228)], [zone_of(x - sh + 12, 240)], bg=bg)
            if self.g('state') == TRACK and self.g('good'):
                e = self.g('x') - (x - sh + 12)
                off = e if off is None else off
                self.assertLess(abs(e - off), 16, (i, e, off))  # never a bar (40 px) away from where it locked

    def test_a_fast_move_is_followed(self):
        # 150 px a tick (6000 px/s at 25 ms): outside the near window, found in the whole frame
        x, y = 60, 160
        errs = []
        for i in range(8):
            self.frame([(TEX_A, x, y)], [zone_of(x + 48, y + 48)])
            if i >= 2 and self.g('state') == TRACK and self.g('good'):
                errs.append(max(abs(self.g('x') - (x + 48)), abs(self.g('y') - (y + 48))))
            if i >= 1:
                x += 150 if x < 450 else -150
        self.assertGreaterEqual(len(errs), 5, errs)
        self.assertLessEqual(max(errs), 48, errs)

    def test_an_abrupt_jump_with_a_twin_in_view_is_not_taken(self):
        # the subject vanishes; an identical twin sits elsewhere AND another twin: no unique match, hold
        _, (x, y) = self.follow((200, 200), (4, 0), 8)
        hold = (self.g('x'), self.g('y'))
        for _ in range(6):
            self.frame([(TEX_A, 520, 40), (TEX_A, 40, 340)], [])
        self.assertEqual(self.g('good'), 0)
        self.assertEqual((self.g('x'), self.g('y')), hold)

    def test_an_8px_twin_half_a_sample_off_the_grid_is_not_jumped_to(self):
        # v58: a big subject (8 px block-averaged samples) vanishes; two copies of it elsewhere,
        # one 4 px off the 8 px grid (its coarse score is much worse than it is): no unique match
        big = lambda x, y: [(TEX_A, x, y), (TEX_B, x + 96, y), (TEX_B, x, y + 96), (TEX_A, x + 96, y + 96)]
        z = zone_of(336, 246)
        zones = [z - 10, z - 9, z - 8, z - 1, z, z + 1, z + 8, z + 9, z + 10]
        for _ in range(6):
            self.frame(big(240, 150), zones)
        self.assertEqual((self.g('state'), self.g('cur_k')), (TRACK, 8))
        hold = (self.g('x'), self.g('y'))
        for _ in range(6):
            self.frame(big(8, 4) + big(516, 284), [])
        self.assertEqual(self.g('good'), 0)
        self.assertEqual((self.g('x'), self.g('y')), hold)
        self.assertEqual(self.g('jumps'), 0)

    def test_a_tick_on_a_frame_already_tracked_only_steers(self):
        # v61: ticks can come faster than live-view frames; the same buffer again: no search
        _, (x, y) = self.follow((200, 200), (4, 0), 8)
        u = self.u
        n0 = self.reads; pos = (self.g('x'), self.g('y'))
        tick = self.cell(TRK)
        self.now_us += 16_000; self.call(tick, 0)              # no new frame written
        self.assertEqual(self.reads, n0)
        self.assertEqual((self.g('x'), self.g('y')), pos)
        self.assertEqual((self.g('state'), self.g('good')), (TRACK, 1))

    def test_a_slow_tick_skips_the_whole_frame_search(self):
        # v58: on the camera a tick took 5..60 ms (RC000069). With 2 ms passing per clock read,
        # a miss skips the whole-frame search (budget 3 ms; v63 12 ms; v72 20 ms): a bounded read, no jump
        _, (x, y) = self.follow((200, 200), (4, 0), 8)
        self.us_per_read = 12000
        n0, s0 = self.reads, self.g('skipped')
        self.frame([(TEX_A, 560, 300)], [])                    # gone from where it was
        self.assertEqual(self.g('good'), 0)
        self.assertGreater(self.g('skipped'), s0)
        self.assertLess(self.reads - n0, 90 * 60)              # less than a whole-frame scan
        self.us_per_read = 0
        for _ in range(3):
            self.frame([(TEX_A, 560, 300)], [])                # with time to spare: found anywhere
        self.assertEqual(self.g('good'), 1)
        self.assertTrue(560 <= self.g('x') <= 656 and 300 <= self.g('y') <= 396, (self.g('x'), self.g('y')))

    def test_template_size_follows_the_zones_at_the_half_press(self):
        self.follow((300, 200), (2, 0), 4)
        self.assertEqual((self.g('cur_t'), self.g('cur_k')), (16, 4))        # one zone: 64 px (the floor, v57)
        self.frame([], [], half=0)
        big = [(TEX_A, 240, 150), (TEX_B, 336, 150), (TEX_B, 240, 246), (TEX_A, 336, 246)]
        z = zone_of(336, 246)
        zones = [z - 10, z - 9, z - 8, z - 1, z, z + 1, z + 8, z + 9, z + 10]   # 3 x 3 zones in focus
        for _ in range(4):
            self.frame(big, zones)
        self.assertEqual(self.g('state'), TRACK)
        self.assertEqual(self.g('cur_k'), 8)                                   # 3 x 3 zones: 8 px samples
        self.assertGreaterEqual(self.g('cur_t') * self.g('cur_k'), 104)       # over 100 px

    def test_a_briefly_blurred_subject_is_held(self):
        def blur(tex, r=4):
            n = len(tex)
            out = []
            for y in range(n):
                row = []
                for x in range(n):
                    acc = cnt = 0
                    for yy in range(max(0, y - r), min(n, y + r + 1), 2):
                        for xx in range(max(0, x - r), min(n, x + r + 1), 2):
                            acc += tex[yy][xx]; cnt += 1
                    row.append(acc // cnt)
                out.append(bytes(row))
            return out
        soft = blur(TEX_A)
        _, (x, y) = self.follow((200, 200), (4, 0), 8)
        off = self.g('x') - (x - 4 + 48)                       # where on the subject it locked
        for i in range(4):                                     # defocus / motion blur for 0.1 s
            self.frame([(soft, x, y)], [zone_of(x + 48, y + 48)])
            self.assertEqual(self.g('state'), TRACK)
            if self.g('good'):
                self.assertLessEqual(abs(self.g('x') - (x + 48) - off), 12)
            x += 4
        errs, _ = self.follow((x, y), (4, 0), 6)
        self.assertEqual(self.g('state'), TRACK)
        self.assertEqual(self.g('good'), 1)

    def test_a_fast_motion_blurred_subject_stays_tracked(self):
        # v62: the subject sweeps 24 px a tick and smears 21 px along its path (motion blur; v61 lost it)
        def smear(tex, r=10):
            n = len(tex)
            return [bytes(sum(tex[y][min(n - 1, max(0, x + d))] for d in range(-r, r + 1)) // (2 * r + 1)
                          for x in range(n)) for y in range(n)]
        smeared = smear(TEX_A)
        _, (x, y) = self.follow((100, 200), (24, 0), 5)        # sharp: locked, moving
        held = 0
        for i in range(10):
            self.frame([(smeared, x, y)], [zone_of(x + 48, y + 48)])
            self.assertEqual(self.g('state'), TRACK)
            if self.g('good') and abs(self.g('x') - (x + 48)) <= 24:
                held += 1
            x += 24
        self.assertGreaterEqual(held, 8, held)

    def test_search_window_shrinks_while_tracking_and_comes_back(self):
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(WIN4, 4)), (11, 9))
        self.follow((250, 180), (4, 0), 6)
        self.assertEqual(self.g('state'), TRACK)
        w, h = struct.unpack('<2h', self.u.mem_read(WIN4, 4))
        self.assertLessEqual(w, 5); self.assertLessEqual(h, 5)  # 80 px subject: 5 x 5 cells at most
        self.frame([], [], half=0)                              # released: stock window
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(WIN4, 4)), (11, 9))

    def test_a_short_miss_keeps_steering_on_the_subject(self):
        _, (x, y) = self.follow((250, 180), (0, 0), 6)
        hold = (self.g('x'), self.g('y'))
        self.clear_window()
        for _ in range(4):                                      # 0.1 s of a flat view (a passing blur)
            self.frame([], [], bg=FLAT)
            self.assertEqual(self.g('state'), TRACK)
            self.assertEqual(self.window(), cell_of(*hold))
        cen = 0x20005000
        self.u.mem_write(cen, struct.pack('<2h', 1, 1))
        self.call(self.cell(WCELL), 0x101A9F9D, cen, cen + 8, cen + 16)
        z = zone_of(*hold)
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(cen, 4)), (z % 9 + 1, z // 9 + 1))

    def test_a_small_bird_on_a_soft_sky_is_followed(self):
        # a 20 x 14 px dark bird with a light wing patch over a smooth, slightly mottled sky
        sky = [bytes(min(255, 150 + x // 24 + y // 30 + ((x * 7 + y * 13) % 5)) for x in range(PITCH)) for y in range(480)]
        bird = [bytes((40 if (c - 10) ** 2 / 100 + (r - 7) ** 2 / 49 < 1 else 150) if not (r < 5 and 4 < c < 9) else 210
                      for c in range(20)) for r in range(14)]
        x, y, off, held = 300, 200, None, 0
        for i in range(30):
            self.frame([(bird, x, y)], [zone_of(x + 10, y + 7)], bg=sky)
            if self.g('state') == TRACK and self.g('good'):
                e = (self.g('x') - (x + 10), self.g('y') - (y + 7))
                off = e if off is None else off
                self.assertLessEqual(max(abs(e[0] - off[0]), abs(e[1] - off[1])), 10, (i, e, off))
                held += 1
            x += 6 if i < 15 else -9; y += 2
        self.assertGreaterEqual(held, 24, held)

    def test_movie_af_f_sets_only_the_group_size(self):
        self.choice = 1                                        # v59: ON is always the 3 x 3 group
        u = self.u
        u.mem_write(GROUP_SIZE, struct.pack('<2h', 5, 3))
        n0 = self.reads
        for i in range(20):
            self.frame([(TEX_A, 300, 200)], [zone_of(348, 248)], half=0, mode=4)
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(GROUP_SIZE, 4)), (3, 3))
        self.assertEqual(self.reads, n0)                       # no frame reads, no tracking
        self.assertEqual(self.g('state'), IDLE)
        self.frame([], [], half=0, mode=1)                     # AF-S: the stock 3 x 3
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(GROUP_SIZE, 4)), (3, 3))

    def test_old_size_values_are_not_on(self):
        # v59: the menu returns 0 / 1; anything else (a v58 size row 2 / 3) is OFF in the module
        for v in (2, 3, 7):
            self.choice = v
            self.frame([], [], half=0)
            for _ in range(4):
                self.frame([(TEX_A, 300, 200)], [zone_of(348, 248)])
            self.assertNotEqual(self.g('state'), TRACK, v)

    def test_off_leaves_everything_stock(self):
        self.choice = 0
        self.frame([], [], half=0)
        self.clear_window()
        for _ in range(6):
            self.frame([(TEX_A, 300, 200)], [zone_of(348, 248)])
        self.assertEqual(struct.unpack('<2h', self.u.mem_read(GROUP_SIZE, 4)), (3, 3))
        self.assertEqual(self.window(), (-1, -1))
        self.assertNotEqual(self.g('state'), TRACK)



class StockTrackerTest(TrackerModuleTest):
    """v75, the product build: ON starts the camera's own tracker at the in-focus zones' centre."""
    FLAGS = []

    def setUp(self):
        super().setUp()
        u = self.u
        u.mem_map(0x10400000, 0x100000)                                    # the stock calls
        self.touches, self.exits = [], 0

        def hook(uc, addr, size, _):
            def ret(v):
                u.reg_write(UC_ARM_REG_R0, v); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            if addr == 0x10466586:
                self.assertEqual(u.reg_read(UC_ARM_REG_SP) % 8, 0)
                self.touches.append(struct.unpack('<4h', u.mem_read(u.reg_read(UC_ARM_REG_R0), 8))); ret(1)
            else:
                self.exits += 1; ret(1)
        for a in (0x10466586, 0x1045A21C):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)

    def focus(self, result):
        self.u.mem_write(0xC25A1E70, bytes([result]))

    def frame(self, objs, zones, *a, **k):
        # v91: the request point is the centre of the displayed frames (the stock zone frames)
        rects = [(558 + 496 * (z % 9), 395 + 326 * (z // 9)) for z in zones]
        self.u.mem_write(0xC237CAFC, struct.pack('<I', len(rects)))
        for i, (x, y) in enumerate(rects):
            self.u.mem_write(0xC237C874 + 8 * i, struct.pack('<4h', x, y, x + 484, y + 314))
        return super().frame(objs, zones, *a, **k)

    def tracker(self, on):
        self.u.mem_write(0xC23A9CB4, struct.pack('<H', 0x202 if on else 0))

    def ui(self):
        """the frames ui_cb (ZONE_CELL, trkui_hook) returns: [(col, row)]"""
        cb = self.cell(ZCELL)
        self.assertNotEqual(cb, 0)
        n = self.call(cb, 0xC237D2D4, 0x20008000)
        self.assertLessEqual(n, 9)
        out = []
        for i in range(n):
            x0, y0, x1, y1 = struct.unpack('<4h', self.u.mem_read(0x20008000 + 8 * i, 8))
            self.assertEqual(((x0 - 558) % 496, (y0 - 395) % 326, x1 - x0, y1 - y0), (0, 0, 484, 314))
            out.append(((x0 - 558) // 496, (y0 - 395) // 326))
        return sorted(out)

    def af_points(self, points, main=1000, thr=19200, b=()):
        """the AF's candidate tables (A, B: (cell x, cell y, defocus[, type])) and its run-time pointers"""
        u = self.u
        u.mem_write(0xC1885218, struct.pack('<I', 0xC21A8000)); u.mem_write(0xC188522C, struct.pack('<I', 0xC21A8100))
        u.mem_write(0xC21A8000 + 4, struct.pack('<H', len(points))); u.mem_write(0xC21A8000 + 0x76CC, struct.pack('<H', len(b)))
        u.mem_write(0xC21A8100 + 0x38, struct.pack('<i', thr))
        u.mem_write(BLOCK + 0x54, struct.pack('<i', main))
        for base, pts in ((0xC21B7354, points), (0xC21B7674, b)):
            for i, p in enumerate(pts):
                u.mem_write(base + 16 * i, struct.pack('<HHiII', p[0], p[1], p[2], p[3] if len(p) > 3 else 0, 0))

    def focus_until_request(self, zones=(40,), n=1, ticks=8):
        """v97: the request needs the AF in focus for START_TICKS ticks (and MIN_POINTS points)"""
        self.focus(2)
        for k in range(ticks):
            self.frame([], list(zones), half=1)
            if len(self.touches) >= n: return k + 1
        self.fail('no tracking request')

    def press_and_track(self):
        """a half-press in focus at zone 40 (col 4, row 4): the stock tracker started and running"""
        self.assertEqual(self.focus_until_request(), 4)                    # v97: 4 ticks in focus first
        self.assertEqual(len(self.touches), 1)
        self.tracker(True)
        self.u.mem_write(BLOCK + 0x7E, struct.pack('<2h', 11, 5))          # window centre: zone (4, 4)
        self.frame([], [40], half=1); self.frame([], [40], half=1)          # the pointers latch (two ticks)

    def test_in_focus_zones_around_the_tracker_are_drawn(self):
        self.af_points([(11, 5, 1000), (14, 5, 1200), (9, 5, 50000), (20, 5, 1000), (11, 2, 900, 3)],
                       b=[(11, 6, 800)])
        self.frame([], [], half=0)
        self.assertEqual(self.cell(ZCELL), 0)                              # stock frames while idle
        self.press_and_track()
        # in focus within the 3 x 3 around (4, 4): (4, 4), (5, 4) from A, (4, 5) from B; not the out of
        # focus (3, 4), the far (7, 4) or the 'no point' entry
        self.assertEqual(self.ui(), [(4, 4), (4, 5), (5, 4)])
        self.u.mem_write(BLOCK + 0x7E, struct.pack('<2h', 14, 5))          # the tracker moved right: centre (5, 4)
        self.assertEqual(self.ui(), [(4, 4), (4, 5), (5, 4)])
        self.u.mem_write(BLOCK + 0x7E, struct.pack('<2h', 20, 5))          # centre (7, 4)
        self.assertEqual(self.ui(), [(7, 4)])

    def test_no_frames_before_the_tracker_runs_or_without_focus(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.focus_until_request()
        self.assertEqual(self.ui(), [])                                    # requested, not tracking yet: no box, no frames
        self.tracker(True)
        self.u.mem_write(BLOCK + 0x7E, struct.pack('<2h', 11, 5))
        self.frame([], [40], half=1)
        self.assertEqual(self.ui(), [(4, 4)])
        self.focus(0)
        for _ in range(14):                                                # no focus for over 0.3 s
            self.frame([], [40], half=1)
        self.assertEqual(self.ui(), [])

    def test_an_unreadable_threshold_falls_back(self):
        self.af_points([(11, 5, 1000), (11, 5, 1000), (14, 5, 6000), (11, 6, 3000)])
        self.u.mem_write(0xC188522C, struct.pack('<I', 0x00001234))       # not a DRAM pointer
        self.press_and_track()
        self.assertEqual(self.ui(), [(4, 4), (4, 5)])                      # 4000: 5000 off out, 2000 in

    def test_release_clears_at_once_and_the_box_never_flashes(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.press_and_track()
        self.assertEqual(self.ui(), [(4, 4)])
        self.u.mem_write(0xC237F680, struct.pack('<I', 0))                 # released, before the next tick
        self.assertEqual(self.ui(), [])                                    # no frames from the next frame list build
        self.frame([], [], half=0)
        self.assertEqual(self.exits, 1)
        for _ in range(30):                                                # 0.75 s, the stock tracking still runs
            self.frame([], [], half=0)
            self.assertNotEqual(self.cell(ZCELL), 0)                       # held: no tracking box
            self.assertEqual(self.ui(), [])
        self.tracker(False)
        self.frame([], [], half=0)
        self.assertEqual(self.cell(ZCELL), 0)                              # the stock frames again

    def test_a_quick_re_press_starts_again_while_held(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.press_and_track()
        self.frame([], [], half=0)
        self.tracker(False)
        self.u.mem_write(0xC237F688, struct.pack('<I', 1))                 # the screen's flag clears later
        self.frame([], [40], half=1)                                       # new press, cell still held, no frames shown
        self.assertEqual(len(self.touches), 2)
        self.assertEqual(zone_of(*self.touches[1][2:]), 40)               # at the window centre's zone

    def af_list(self, zones):
        """the AF's own in-focus zone list (selection block +0xBC)"""
        self.u.mem_write(BLOCK + 0xBC, struct.pack(f'<{1 + len(zones)}H', len(zones), *zones))

    def test_a_refused_request_falls_back_to_plain_af_c_frames(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.af_list([40, 41])
        self.focus_until_request()
        for _ in range(41):                                                # 1 s: the tracker never started
            self.frame([], [40], half=1)
        self.assertEqual(self.exits, 1)                                    # left, so it cannot start late
        self.assertNotEqual(self.cell(ZCELL), 0)                           # still ours: no tracking box ever
        self.assertEqual(self.ui(), [(4, 4), (5, 4)])                      # the AF's own in-focus zones

    def test_a_lost_tracking_waits_for_plain_af_c_then_tracks_again(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.press_and_track()
        for _ in range(64):                                                # 1.6 s of tracking: not a quick loss
            self.frame([], [40], half=1)
        self.tracker(False)                                                # the tracker lost the subject
        self.focus(0); self.af_list([])                                    # sky: nothing in focus
        self.frame([], [], half=1)
        self.assertEqual(self.exits, 1)
        self.assertNotEqual(self.cell(ZCELL), 0)
        self.assertEqual(self.ui(), [])                                    # plain AF-C, nothing in focus: no frames
        for _ in range(40):                                                # 1 s of sky: no new request
            self.frame([], [], half=1)
        self.assertEqual(len(self.touches), 1)
        self.focus(2); self.af_list([60, 61])                              # plain AF-C found something
        self.assertEqual(self.ui(), [(6, 6), (7, 6)])                      # its frames, as the stock shows them
        for _ in range(3):
            self.frame([], [], half=1)
        self.assertEqual(len(self.touches), 1)                             # v97: 4 ticks in focus first
        self.frame([], [], half=1)
        self.assertEqual(len(self.touches), 2)
        x, y = self.touches[1][2:]
        self.assertIn(zone_of(x, y), (60, 61))                             # tracked again from there
        self.tracker(True)
        self.frame([], [], half=1)
        self.assertEqual(self.exits, 1)                                    # now tracking
        self.frame([], [], half=0)
        self.assertEqual(self.exits, 2)

    def test_a_flash_of_focus_on_a_tiny_subject_starts_nothing(self):
        # v97, the user: a bird of a few pixels in the sky, in focus for an instant
        self.af_points([(11, 5, 1000)] * 3)
        for _ in range(3):                                                 # three ticks in focus, then lost
            self.focus(2); self.frame([], [40], half=1)
        self.focus(0); self.frame([], [], half=1)
        self.focus(2)
        for _ in range(3):
            self.frame([], [40], half=1)
        self.assertEqual(self.touches, [])
        self.af_points([(11, 5, 1000), (11, 5, 90000), (12, 5, 90000)])  # only one phase point in focus
        for _ in range(10):
            self.frame([], [40], half=1)
        self.assertEqual(self.touches, [])
        self.assertEqual(self.cell(ZCELL), 0)                              # plain stock AF-C: stock frames

    def test_a_quick_loss_is_not_retried_in_this_half_press(self):
        # v97: the tracker lost the subject at once (the lens hunted): plain AF-C until the release
        self.af_points([(11, 5, 1000)] * 3)
        self.press_and_track()
        for _ in range(4):
            self.frame([], [40], half=1)
        self.tracker(False)                                                # lost after 0.2 s
        self.frame([], [40], half=1)
        self.assertEqual(self.exits, 1)
        self.af_list([40])
        for _ in range(60):                                                # 1.5 s in focus: still no new request
            self.frame([], [40], half=1)
        self.assertEqual(len(self.touches), 1)
        self.assertEqual(self.ui(), [(4, 4)])                              # the AF's own frames meanwhile
        self.frame([], [], half=0)
        self.focus_until_request(n=2)                                      # the next half-press tracks again

    def test_a_person_coming_in_hands_back_to_the_stock_subject_af(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.press_and_track()
        self.assertEqual(self.ui(), [(4, 4)])
        self.u.mem_write(0xC237E3E4, struct.pack('<I', 1))                 # a person detected
        self.frame([], [40], half=1)
        self.assertEqual(self.exits, 1)                                    # tracking left at once
        self.assertEqual(self.cell(ZCELL), 0)                              # stock subject frames
        self.tracker(False)
        self.u.mem_write(0xC237E3E4, struct.pack('<I', 0))                 # the person leaves: still stock this press
        for _ in range(5):
            self.frame([], [40], half=1)
        self.assertEqual((len(self.touches), self.cell(ZCELL)), (1, 0))
        self.frame([], [], half=0)
        self.assertEqual(self.exits, 1)                                    # no second exit
        self.frame([], [40], half=1)
        self.assertEqual(len(self.touches), 2)                             # next press: ours again

    def test_menu_off_after_a_tracking_releases_the_frames(self):
        self.af_points([(11, 5, 1000)] * 3)
        self.press_and_track()
        self.choice = 0
        self.frame([], [], half=0)
        self.tracker(False)
        for _ in range(30):
            self.frame([], [], half=0)
        self.assertEqual(self.cell(ZCELL), 0)

    def test_on_starts_the_stock_tracker_once_a_half_press(self):
        self.frame([], [40, 41], half=1)                   # not in focus yet: nothing
        self.assertEqual(self.touches, [])
        self.focus_until_request(zones=(40, 41))
        self.assertEqual(len(self.touches), 1)
        w, h, x, y = self.touches[0]
        self.assertEqual((w, h), (720, 480))
        self.assertEqual(zone_of(x, y) in (40, 41), True)    # between zones 40 and 41
        for _ in range(3):
            self.frame([], [40, 41], half=1)
        self.assertEqual(len(self.touches), 1)               # once a half-press
        self.assertEqual(self.cell(0xC18852E4), struct.unpack('<I', struct.pack('<2h', 11, 9))[0])   # window stock
        self.frame([], [], half=0)
        self.assertEqual(self.exits, 1)                      # released: tracking left
        self.frame([], [], half=0)
        self.assertEqual(self.exits, 1)

    def test_no_request_with_a_subject_af_s_or_off(self):
        self.focus(2)
        self.u.mem_write(0xC237E3E4, struct.pack('<I', 1))  # a person: the stock subject AF
        self.frame([], [40], half=1); self.frame([], [], half=0)
        self.u.mem_write(0xC237E3E4, struct.pack('<I', 0))
        self.frame([], [40], half=1, mode=1); self.frame([], [], half=0)     # AF-S
        self.choice = 0
        self.frame([], [40], half=0); self.frame([], [40], half=1); self.frame([], [], half=0)   # OFF
        self.assertEqual((self.touches, self.exits), ([], 0))


for _name in [n for n in vars(TrackerModuleTest) if n.startswith('test_')]:
    setattr(StockTrackerTest, _name, None)            # only its own tests (the template tracker's are above)


if __name__ == '__main__':
    unittest.main()
