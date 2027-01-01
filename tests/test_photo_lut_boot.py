# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""photo-lut: 16-slot header scan, custom names, instant MIPU preview and boot restore.

Runs the assembled Photo LUT core + boot preview routine in Unicorn with the framework,
file system and live-view refresh modelled:
  - LUT01..16.YF4 with fallback to legacy LUT1..9.YF4;
  - 32-byte custom titles read from header +48..+79 (default "LUT XX" when blank);
  - instant MIPU preview apply (including clearing MP01 and refreshing live view on OFF);
  - slot stepping that skips empty slots when any LUT files exist;
  - boot restore always returns 1 (so a missing/corrupt file never fails card load).
"""
import struct
import unittest

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.host.photo_lut import (
    MIPU_BLOCK_BYTES,
    MIPU_BLOCK_OFFSET,
    MIPU_MAGIC,
    YF4_HEADER_BYTES,
    YF4_MAGIC,
)

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_CPSR,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_SP,
    )
except ImportError:  # pragma: no cover
    Uc = None

CORE = 0x20000000
BOOT = 0x20006000
HDR_BUF = 0x20007000
MIPU = 0x20008000
CACHE = 0x20009000
STATE = 0x2000B000
OFF_STR = 0x2000C000
EMPTY_STR = 0x2000C020
FONT = 0x2000D000
HUD_STATE = 0x2000F000
STOCK_SNAP = 0x20010000
BITMAP = 0x20012000
PALETTE = 0x20016000
BANKS = 0x20016100
ENSURE, PLUT_GET = 0x20020000, 0x20020100
STOP = 0x20030000
STACK = 0x2003F000


def header(magic=MIPU_MAGIC, title='', yf4_magic=YF4_MAGIC, tag=1):
    data = bytearray(YF4_HEADER_BYTES)
    struct.pack_into('<4I', data, 0, yf4_magic, pl.DLTP_VERSION, YF4_HEADER_BYTES, pl.DLTP_PAYLOAD_BYTES)
    if title:
        raw = title.encode('ascii')[:32]
        data[48:48 + len(raw)] = raw
    struct.pack_into('<I', data, MIPU_BLOCK_OFFSET, magic)
    for k in range(4, MIPU_BLOCK_BYTES, 4):
        struct.pack_into('<I', data, MIPU_BLOCK_OFFSET + k, (tag << 24) | (0x010101 * (k // 4)))
    return bytes(data)


@unittest.skipUnless(Uc, 'needs unicorn')
class BootPreviewTest(unittest.TestCase):
    def make_vm(self, state_ok, slot, files, short=False, pc_val=1, af_sleeps=0):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x40000)
        uc.mem_map(0xC1800000, 0x100000)
        uc.mem_map(pl.AF_WORKING & ~0xFFFFF, 0x100000)
        # af_sleeps: AF (half-press) runs for that many sleeps; -1 = all the time.
        uc.mem_write(pl.AF_WORKING, struct.pack('<I', 1 if af_sleeps else 0))
        af = [af_sleeps]
        core = pl.build_core(
            CORE, PLUT_GET, 0, BITMAP, PALETTE, BANKS, MIPU,
            CACHE, HDR_BUF, OFF_STR, EMPTY_STR, FONT, HUD_STATE,
            ENSURE, PLUT_GET, is_card=True, stock_snap=STOCK_SNAP,
        )
        boot = assemble(
            pl._boot_preview_asm(ENSURE, PLUT_GET, CORE, CACHE),
            BOOT, pl.BOOT_BYTES,
        )
        uc.mem_write(CORE, core)
        uc.mem_write(BOOT, boot)
        uc.mem_write(OFF_STR, b'OFF\0')
        uc.mem_write(EMPTY_STR, b'(Empty)\0')
        uc.mem_write(STATE, struct.pack('<I', slot))
        uc.mem_write(pl.VG_UI_PHASE, bytes([1]))   # live view active (UI_SERVICE_PHASE = 1)
        calls, opened = [], {}

        def ret(value):
            uc.reg_write(UC_ARM_REG_R0, value & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def hook(u, address, size, _):
            r = [u.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
            if address == STOP:
                u.emu_stop()
            elif address == ENSURE:
                ret(STATE if state_ok else 0)
            elif address == PLUT_GET:
                ret(STATE if state_ok else 0)
            elif address == pl.FS_OPEN:
                path = bytes(u.mem_read(r[0], 32)).split(b'\0')[0].decode()
                calls.append(('open', path))
                if path in files:
                    opened[7] = files[path]
                    ret(7)
                else:
                    ret(0xFFFFFFFF)
            elif address == pl.FS_READ:
                data = opened[r[0]][:r[2] - (1 if short else 0)]
                u.mem_write(r[1], data)
                u.mem_write(r[3], struct.pack('<I', len(data)))
                ret(0)
            elif address == pl.FS_CLOSE:
                calls.append(('close', r[0]))
                ret(0)
            elif address == pl.CACHE_CLEAN_INVALIDATE or address == pl.CACHE_CLEAN:
                ret(0)
            elif address == pl.RTOS_SLEEP:
                calls.append(('sleep', r[0]))
                if af[0] > 0:
                    af[0] -= 1
                    if af[0] == 0:
                        u.mem_write(pl.AF_WORKING, struct.pack('<I', 0))
                ret(0)
            elif address == pl.PROP_GET:
                calls.append(('get', r[0]))
                ret(pc_val if r[0] == pl.PICTURE_CONTROL_KEY else 0)
            elif address == pl.PROP_SET:
                calls.append(('set', r[0], r[1]))
                ret(0)
            elif address == pl.LV_REFRESH:
                calls.append(('lv_refresh', r[0], r[1]))
                ret(1)
            elif address == pl.LV_COMMIT:
                calls.append(('lv_commit', r[0]))
                ret(0)
        uc.hook_add(UC_HOOK_CODE, hook)
        return uc, calls

    def call(self, uc, addr, *args):
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            uc.reg_write(reg, val & 0xFFFFFFFF)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start(addr | 1, STOP, count=200000)
        self.assertEqual((uc.reg_read(UC_ARM_REG_PC), uc.reg_read(UC_ARM_REG_SP)), (STOP, STACK))
        return uc.reg_read(UC_ARM_REG_R0)

    def test_selected_lut_preview_is_loaded_canonical_and_legacy(self):
        # Canonical 2-digit names (LUT01..LUT16) and legacy single-digit fallback (LUT2).
        for slot, path in ((1, 'A:\\Z30\\LUT\\LUT01.YF4'),
                           (2, 'A:\\Z30\\LUT\\LUT2.YF4'),
                           (12, 'A:\\Z30\\LUT\\LUT12.YF4'),
                           (16, 'A:\\Z30\\LUT\\LUT16.YF4')):
            hdr = header(title=f'Film Look {slot:02d}', tag=slot)
            uc, calls = self.make_vm(True, slot, {path: hdr}, pc_val=1)
            self.assertEqual(self.call(uc, BOOT), 1)
            mipu = bytes(uc.mem_read(MIPU, MIPU_BLOCK_BYTES))
            self.assertEqual(calls.count(('open', path)), 1)
            self.assertEqual(mipu, hdr[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES])
            # Never calls PROP_SET or RTOS_SLEEP from the IMU task during boot on_load.
            self.assertEqual([c for c in calls if c[0] in ('get', 'set', 'sleep')], [])

    def test_boot_never_nudges_or_sleeps_even_while_af_runs(self):
        # Even if AF is active right after power-on, boot loads the MIPU header and bumps
        # SNAP_GEN without calling PROP_SET or sleeping on the IMU task.
        path = 'A:\\Z30\\LUT\\LUT01.YF4'
        uc, calls = self.make_vm(True, 1, {path: header(tag=1)}, af_sleeps=-1)
        self.assertEqual(self.call(uc, BOOT), 1)
        self.assertEqual(bytes(uc.mem_read(MIPU, 4)), struct.pack('<I', MIPU_MAGIC))
        self.assertEqual([c for c in calls if c[0] in ('get', 'set', 'sleep')], [])

    def test_restore_uses_completed_scan_and_leaves_a_busy_scan_alone(self):
        path = 'A:\\Z30\\LUT\\LUT01.YF4'
        hdr = header(tag=1)
        files = {path: hdr}
        uc, calls = self.make_vm(True, 1, files)
        uc.mem_write(CACHE, struct.pack('<I', 2))
        self.assertEqual(self.call(uc, BOOT), 1)
        self.assertEqual(uc.mem_read(STATE, 4), struct.pack('<I', 1))
        self.assertEqual(uc.mem_read(MIPU, 4), bytes(4))
        uc.mem_write(CACHE, bytes(4))
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_SCAN), 1)
        files.clear()
        calls.clear()
        uc.mem_write(pl.VG_UI_PHASE, bytes([2]))
        self.assertEqual(self.call(uc, BOOT), 1)
        self.assertEqual(uc.mem_read(MIPU, MIPU_BLOCK_BYTES), hdr[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES])
        self.assertEqual(calls, [])

    def test_boot_fills_the_slot_cache_so_ui_lookups_never_open_files(self):
        # Card builds scan the 16 slot headers at load (loader task); afterwards the slot
        # names, stepping and a UI preview read only the RAM cache (no FS_OPEN on the UI task).
        files = {'A:\\Z30\\LUT\\LUT03.YF4': header(title='Cine 03', tag=3),
                 'A:\\Z30\\LUT\\LUT09.YF4': header(title='Cine 09', tag=9)}
        uc, calls = self.make_vm(True, 3, files)
        self.assertEqual(self.call(uc, BOOT), 1)
        self.assertEqual(struct.unpack('<I', uc.mem_read(CACHE, 4))[0] & 0xFF01, 0x0201)
        calls.clear()
        ptr = self.call(uc, CORE + pl.ENTRY_NAME, 9)
        self.assertEqual(bytes(uc.mem_read(ptr, 8)).split(b'\0')[0], b'Cine 09')
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 3, 1), 9)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 9, 1), 1)
        # No card access on the UI task (the Picture Control nudge is expected in live view).
        self.assertEqual([c for c in calls if c[0] == 'open'], [])

    def test_ui_preview_never_scans_an_unscanned_cache(self):
        uc, calls = self.make_vm(True, 0, {'A:\\Z30\\LUT\\LUT02.YF4': header(tag=2)})
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 2, 1), 0)
        ptr = self.call(uc, CORE + pl.ENTRY_NAME, 2)
        self.assertEqual(bytes(uc.mem_read(ptr, 8)).split(b'\0')[0], b'(Empty)')
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 0, 1), 0)  # no selectable slot before scan
        self.assertEqual([c for c in calls if c[0] == 'open'], [])

    def test_broken_slot_does_not_replace_current_preview(self):
        bad = bytearray(header(tag=2))
        struct.pack_into('<I', bad, 4, 4)
        files = {'A:\\Z30\\LUT\\LUT01.YF4': header(), 'A:\\Z30\\LUT\\LUT02.YF4': bytes(bad)}
        uc, calls = self.make_vm(True, 1, files)
        self.call(uc, BOOT)
        previous = bytes(uc.mem_read(MIPU, MIPU_BLOCK_BYTES))
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 1, 1), 0)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 2, 1), 0)
        self.assertEqual(bytes(uc.mem_read(MIPU, MIPU_BLOCK_BYTES)), previous)

    def test_custom_names_step_skip_empty_and_instant_off_clear(self):
        files = {
            'A:\\Z30\\LUT\\LUT01.YF4': header(title='Kodak Portra 400 Warm Vintage  ', tag=1),
            'A:\\Z30\\LUT\\LUT05.YF4': header(title='', tag=5),
            'A:\\Z30\\LUT\\LUT14.YF4': header(title='Fuji Classic Chrome', tag=14),
        }
        uc, calls = self.make_vm(True, 1, files)
        self.assertEqual(self.call(uc, BOOT), 1)
        # Read custom names via plut_slot_name (entry +20).
        def name_of(s):
            ptr = self.call(uc, CORE + pl.ENTRY_NAME, s)
            return bytes(uc.mem_read(ptr, 32)).split(b'\0')[0].decode('ascii')
        self.assertEqual(name_of(0), 'OFF')
        self.assertEqual(name_of(1), 'Kodak Portra 400 Warm Vintage')
        self.assertEqual(name_of(5), 'LUT 05')
        self.assertEqual(name_of(14), 'Fuji Classic Chrome')
        self.assertEqual(name_of(3), '(Empty)')
        # Stepping forward skips empty slots: 0 -> 1 -> 5 -> 14 -> 0, and backward reverses it.
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 0, 1), 1)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 1, 1), 5)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 5, 1), 14)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 14, 1), 0)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 0, -1), 14)
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_NEXT, 14, -1), 5)
        # Switching to OFF clears MP01 magic and nudges Picture Control (0x0526) with 40ms gap when snap not yet filled.
        calls.clear()
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 0, 0), 1)
        self.assertEqual(bytes(uc.mem_read(MIPU, 4)), b'\0\0\0\0')
        self.assertEqual(calls, [
            ('get', pl.PICTURE_CONTROL_KEY),
            ('set', pl.PICTURE_CONTROL_KEY, 2),
            ('sleep', 20),
            ('set', pl.PICTURE_CONTROL_KEY, 1),
        ])
        # UI callers (flags bit 0: LUT page, i menu, Fn+dial) in live view: the generation moves
        # in both instance blocks and the stock Picture Control nudge runs at once (tables only
        # take through the live view's own reconfigure); never LV_REFRESH / LV_COMMIT or the card.
        # In standby (VG_UI_PHASE 0) only the generation moves.
        def gens():
            return [struct.unpack('<I', uc.mem_read(STOCK_SNAP + k * pl.STOCK_SNAP_BYTES + pl.SNAP_GEN, 4))[0]
                    for k in range(pl.SNAP_INSTANCES)]

        nudge = [('get', pl.PICTURE_CONTROL_KEY), ('set', pl.PICTURE_CONTROL_KEY, 2),
                 ('sleep', 20), ('set', pl.PICTURE_CONTROL_KEY, 1)]
        for view, phase in ((0, 1), (3, 1), (3, 2), (3, 0)):
            for slot in (0, 1, 0):
                calls.clear()
                uc.mem_write(pl.VG_VIEW_KIND, bytes([view]))
                uc.mem_write(pl.VG_UI_PHASE, bytes([phase]))
                before = gens()
                self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, slot, 1), 1)
                self.assertEqual(gens(), [before[0] + 1] * pl.SNAP_INSTANCES, (view, phase, slot))
                self.assertEqual(calls, nudge if phase else [], (view, phase, slot))
        uc.mem_write(pl.VG_VIEW_KIND, bytes([0]))
        uc.mem_write(pl.VG_UI_PHASE, bytes([1]))
        # Inside i-menu (VG_VIEW_KIND == 3) or standby (VG_UI_PHASE == 0): plut_apply_preview
        # bumps SNAP_GEN without calling PROP_SET(0x0526) or RTOS_SLEEP (prevents UI deadlock).
        for view, phase in ((3, 1), (0, 0)):
            calls.clear()
            uc.mem_write(pl.VG_VIEW_KIND, bytes([view]))
            uc.mem_write(pl.VG_UI_PHASE, bytes([phase]))
            gen_before = struct.unpack('<I', uc.mem_read(STOCK_SNAP + pl.SNAP_GEN, 4))[0]
            self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 1, 0), 1)
            gen_after = struct.unpack('<I', uc.mem_read(STOCK_SNAP + pl.SNAP_GEN, 4))[0]
            self.assertEqual(gen_after, gen_before + 1)
            self.assertEqual(calls, [], (view, phase))
        uc.mem_write(pl.VG_VIEW_KIND, bytes([0]))
        uc.mem_write(pl.VG_UI_PHASE, bytes([1]))

    def test_nothing_to_restore(self):
        empty = bytes(MIPU_BLOCK_BYTES)
        for state_ok, slot, files, short in (
            (False, 1, {}, False),
            (True, 0, {}, False),
            (True, 17, {}, False),
            (True, 3, {}, False),
            (True, 3, {'A:\\Z30\\LUT\\LUT03.YF4': header()}, True),
            (True, 3, {'A:\\Z30\\LUT\\LUT03.YF4': header(magic=0x12345678)}, False),
        ):
            uc, calls = self.make_vm(state_ok, slot, files, short)
            self.assertEqual(self.call(uc, BOOT), 1)
            self.assertEqual(bytes(uc.mem_read(MIPU, MIPU_BLOCK_BYTES)), empty, (state_ok, slot, short))

    def test_cmat_snapshot_covers_settings_refresh_and_off(self):
        # Exact 100 % compose: the live-view preview mix is checked on its own.
        self.addCleanup(setattr, pl, 'PREVIEW_MIX_QUARTERS', pl.PREVIEW_MIX_QUARTERS)
        pl.PREVIEW_MIX_QUARTERS = 4
        # The i-menu switch runs the live view's settings refresh, whose frames pass no CMAT
        # (param+0x54 = 0). The overlay must compose the new LUT onto the snapshotted stock
        # CMAT, and OFF must write the stock CMAT back (it used to keep the old LUT's matrix).
        from z30_extensions.host import photo_lut as hl
        hook, get_fn, param, handle = 0x20018000, 0x20017F00, 0x20040000, 0x20050000
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x100C0000, 0x00070000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_write(hook, assemble(pl._mipu_hook_asm(get_fn, 0, MIPU, STOCK_SNAP), hook, pl.MIPU_HOOK_BYTES))
        uc.mem_write(pl.MIPU_APPLY_RESUME, assemble('movs r0,#0;pop.w {r4-r8,pc};', pl.MIPU_APPLY_RESUME, 16))
        uc.mem_write(get_fn, assemble(f'movw r0,#{STATE & 0xffff};movt r0,#{STATE >> 16};bx lr;', get_fn, 16))
        for stub in (pl.MIPU_WRITE_CMAT, pl.MIPU_WRITE_TONE, pl.MIPU_WRITE_Y2C, pl.MIPU_WRITE_HSL):
            uc.mem_write(stub, assemble('movs r0,#0;bx lr;', stub, 8))
        cmat_writes = []
        uc.hook_add(UC_HOOK_CODE, lambda u, a, sz, _: cmat_writes.append(
            struct.unpack('<10h', bytes(u.mem_read(u.reg_read(UC_ARM_REG_R1), 20)))),
            begin=pl.MIPU_WRITE_CMAT, end=pl.MIPU_WRITE_CMAT)
        stock = (1300, -200, -76, -150, 1250, -76, -20, -300, 1344, 77)
        uc.mem_write(param + 0x100, struct.pack('<10h', *stock))

        def mp01(cmat):
            return hl.pack_mipu_block(dict(flags=hl.MIPU_FLAG_VALID, cmat=cmat,
                                           tone_r=[i * 256 for i in range(17)], tone_g=[i * 256 for i in range(17)],
                                           tone_b=[i * 256 for i in range(17)], y2c=[1024] * 5))

        def compose(ours):
            out = []
            for r in range(3):
                for col in range(3):
                    v = sum(ours[r * 3 + k] * stock[k * 3 + col] for k in range(3))
                    out.append(max(-4096, min(4095, (v + 512) >> 10)))
            return tuple(out) + (stock[9],)

        def frame(slot, gen, with_cmat, cmat=None, inst=0, stock_at=0x100, entry=hook):
            if cmat is not None:
                uc.mem_write(MIPU, mp01(cmat) + bytes(hl.HSL_BLOCK_BYTES))
            uc.mem_write(STATE, struct.pack('<I', slot))
            for k in range(pl.SNAP_INSTANCES):
                uc.mem_write(STOCK_SNAP + k * pl.STOCK_SNAP_BYTES + pl.SNAP_GEN, struct.pack('<I', gen))
            uc.mem_write(param + 0x54, struct.pack('<I', param + stock_at if with_cmat else 0))
            uc.mem_write(handle + 4, struct.pack('<I', inst))
            cmat_writes.clear()
            uc.reg_write(UC_ARM_REG_SP, STACK)
            uc.reg_write(UC_ARM_REG_R0, handle)
            uc.reg_write(UC_ARM_REG_R1, param)
            lr = pl.MIPU_LV_RETURN_SITES[3]
            uc.reg_write(UC_ARM_REG_LR, lr)
            uc.emu_start(entry | 1, lr & ~1)
            return list(cmat_writes)

        lut_a = [1200, -100, -76, 0, 1024, 0, 0, 0, 1024]
        lut_b = [900, 100, 24, 50, 950, 24, 0, 60, 964]
        self.assertEqual(frame(1, 1, True, lut_a), [compose(lut_a)])
        self.assertEqual(struct.unpack('<10h', bytes(uc.mem_read(STOCK_SNAP + pl.SNAP_CMAT, 20))), stock)
        # LUT switch on a settings-refresh frame (no CMAT): the new LUT on the stock snapshot.
        self.assertEqual(frame(2, 2, False, lut_b), [compose(lut_b)])
        # OFF on such a frame: the stock CMAT back, not the last composed one.
        self.assertEqual(frame(0, 3, False), [stock])

        # Preview mix 50 % (the shipped PREVIEW_MIX_QUARTERS = 2): half the LUT over the stock.
        pl.PREVIEW_MIX_QUARTERS = 2
        half_hook = 0x2001C000
        uc.mem_write(half_hook, assemble(pl._mipu_hook_asm(get_fn, 0, MIPU, STOCK_SNAP), half_hook, pl.MIPU_HOOK_BYTES))
        pl.PREVIEW_MIX_QUARTERS = 4
        half = tuple(max(-4096, min(4095, (f * 2 + s0 * 2 + 2) >> 2)) for f, s0 in zip(compose(lut_a)[:9], stock[:9]))
        self.assertEqual(frame(1, 10, True, lut_a, entry=half_hook), [half + (stock[9],)])
        # Instance 1 keeps its own stock tables and applied generation (Wonder Lantern Z5):
        # instance 0 applying a generation must not stop instance 1 from composing it, and
        # instance 0's stock CMAT must never be composed onto instance 1.
        stock1 = (1100, -60, -16, -90, 1150, -36, -10, -120, 1154, 55)
        uc.mem_write(param + 0x200, struct.pack('<10h', *stock1))
        frame(1, 4, True, lut_a, inst=1, stock_at=0x200)
        self.assertEqual(struct.unpack('<10h', bytes(uc.mem_read(
            STOCK_SNAP + pl.STOCK_SNAP_BYTES + pl.SNAP_CMAT, 20))), stock1)
        self.assertEqual(struct.unpack('<10h', bytes(uc.mem_read(STOCK_SNAP + pl.SNAP_CMAT, 20))), stock)
        self.assertEqual(frame(2, 5, False, lut_b, inst=0), [compose(lut_b)])   # instance 0 applies gen 5
        stock_saved = stock
        stock = stock1
        self.assertEqual(frame(2, 5, False, inst=1), [compose(lut_b)])          # instance 1 still does
        stock = stock_saved

    def test_new_generation_hands_the_stock_the_snapshot_tables(self):
        from z30_extensions.features.video import tone_mode

        # Tables written only after the stock apply do not take on the camera: on a LUT switch
        # the hook passes the snapshot TONE / Y2C / HSL to the stock apply (as a Picture Control
        # change does), HSL as a 22-entry array (the stock walks 22 slots), then clears them.
        hook, get_fn, param, handle, seen = 0x20018000, 0x20017F00, 0x20040000, 0x20050000, 0x20060000
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x100C0000, 0x00070000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_map(tone_mode.SHOOT_MOVIE & ~4095, 4096)
        uc.mem_map(tone_mode.MOVIE_MODE_RAM & ~4095, 4096)
        tone_get, tone = get_fn - 32, 0x20072000
        uc.mem_write(tone_get, assemble(f'ldr r0,={tone};bx lr;', tone_get, 16))
        source = pl._mipu_hook_asm(get_fn, 0, MIPU, STOCK_SNAP, tonemode_get=tone_get)
        uc.mem_write(hook, assemble(source, hook, pl.MIPU_HOOK_BYTES))
        # Stock apply stub (r5 = param): record the three table pointers and the HSL array.
        stub = (f'movw r3,#{seen & 0xffff};movt r3,#{seen >> 16};'
                'ldr r0,[r5,#0x5c];str r0,[r3,#0];ldr r0,[r5,#0x78];str r0,[r3,#4];'
                'ldr r0,[r5,#0x68];str r0,[r3,#8];cbz r0,st_end;movs r1,#0;add r2,r3,#16;'
                'st_cp:ldr r12,[r0,r1,lsl #2];str r12,[r2,r1,lsl #2];adds r1,#1;cmp r1,#22;blo st_cp;'
                'st_end:movs r0,#0;pop.w {r4-r8,pc};')
        uc.mem_write(pl.MIPU_APPLY_RESUME, assemble(stub, pl.MIPU_APPLY_RESUME, 128))
        uc.mem_write(get_fn, assemble(f'movw r0,#{STATE & 0xffff};movt r0,#{STATE >> 16};bx lr;', get_fn, 16))
        for w in (pl.MIPU_WRITE_CMAT, pl.MIPU_WRITE_TONE, pl.MIPU_WRITE_Y2C, pl.MIPU_WRITE_HSL):
            uc.mem_write(w, assemble('movs r0,#0;bx lr;', w, 8))
        snap = STOCK_SNAP
        tone_ptrs = [snap + pl.SNAP_TONE_DATA + i * 412 for i in range(6)]
        hsl_ptrs = [snap + pl.SNAP_HSL_DATA + i * 64 for i in range(12)]
        uc.mem_write(snap + pl.SNAP_TONE_PTRS, struct.pack('<6I', *tone_ptrs))
        uc.mem_write(snap + pl.SNAP_Y2C_PTRS, struct.pack('<4I', 0, 0, 0x20070000, 0x20070400))
        uc.mem_write(snap + pl.SNAP_HSL_PTRS, struct.pack('<12I', *hsl_ptrs))
        for i in range(6):
            uc.mem_write(tone_ptrs[i] + 408, struct.pack('<H', 4095))
        uc.mem_write(snap + pl.SNAP_HSL_DATA + 12 * 64, b'\xAB' * 64)   # what follows the 12 pointers
        uc.mem_write(STATE, struct.pack('<I', 0))                         # LUT OFF: restore path

        def frame(applied, gen):
            uc.mem_write(snap + pl.SNAP_FLAGS, struct.pack('<3I', 7, applied, gen))
            uc.mem_write(seen, bytes(128))
            for off in (0x54, 0x5c, 0x68, 0x78):
                uc.mem_write(param + off, bytes(4))
            uc.mem_write(handle + 4, struct.pack('<I', 0))
            uc.reg_write(UC_ARM_REG_SP, STACK)
            uc.reg_write(UC_ARM_REG_R0, handle)
            uc.reg_write(UC_ARM_REG_R1, param)
            lr = pl.MIPU_LV_RETURN_SITES[3]
            uc.reg_write(UC_ARM_REG_LR, lr)
            uc.emu_start(hook | 1, lr & ~1)
            self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
            got = struct.unpack('<3I', bytes(uc.mem_read(seen, 12)))
            hsl = struct.unpack('<22I', bytes(uc.mem_read(seen + 16, 88)))
            left = [struct.unpack('<I', bytes(uc.mem_read(param + off, 4)))[0] for off in (0x5c, 0x68, 0x78)]
            return got, hsl, left

        for mode, choice, last in ((2, 1, 0), (2, 2, 1), (2, 0, 2), (1, 2, 1)):
            uc.mem_write(tone_mode.SHOOT_MOVIE, bytes([mode == 2]))
            uc.mem_write(tone_mode.MOVIE_MODE_RAM, struct.pack('<I', 2))
            uc.mem_write(tone, struct.pack('<I', choice))
            uc.mem_write(tone + tone_mode.LAST_SEL, struct.pack('<I', last))
            self.assertEqual(frame(1, 2)[0], (0, 0, 0))
            self.assertEqual(uc.mem_read(snap + pl.SNAP_APPLIED, 4), struct.pack('<I', 1))
        # The movie preference is still N-Log, but the SDR rebuild has completed.
        uc.mem_write(tone + tone_mode.LAST_SEL, bytes(4))
        got, hsl, left = frame(1, 2)
        self.assertEqual(got[0], snap + pl.SNAP_TONE_PTRS)
        self.assertEqual(got[1], snap + pl.SNAP_Y2C_PTRS)
        self.assertNotEqual(got[2], 0)
        self.assertEqual(list(hsl), hsl_ptrs + [0] * 10)
        self.assertEqual(left, [0, 0, 0])
        # Same generation: nothing is handed over.
        got, hsl, left = frame(2, 2)
        self.assertEqual(got, (0, 0, 0))
        self.assertEqual(left, [0, 0, 0])

    def test_mipu_overlay_14bit_y2c_and_hs01_compose_restore(self):
        # Exact 100 % compose: the live-view preview mix is checked on its own.
        self.addCleanup(setattr, pl, 'PREVIEW_MIX_QUARTERS', pl.PREVIEW_MIX_QUARTERS)
        pl.PREVIEW_MIX_QUARTERS = 4
        from z30_extensions.host import photo_lut as hl
        mipu_hook_addr = 0x20018000
        get_fn = 0x20017F00
        mipu_code = assemble(
            pl._mipu_hook_asm(get_fn, 0, MIPU, STOCK_SNAP),
            mipu_hook_addr, pl.MIPU_HOOK_BYTES,
        )
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x100C0000, 0x00070000)  # MIPU_APPLY_RESUME + MIPU_WRITE_*
        uc.mem_map(0x20000000, 0x00080000)  # code, state, buffers, stack
        uc.mem_write(mipu_hook_addr, mipu_code)
        # Stubs: MIPU_APPLY_RESUME returns 0 (pop {r4-r8,pc}), get_fn returns STATE, MIPU_WRITE_* return
        uc.mem_write(pl.MIPU_APPLY_RESUME, assemble('movs r0,#0;pop.w {r4-r8,pc};', pl.MIPU_APPLY_RESUME, 16))
        uc.mem_write(get_fn, assemble(f'movw r0,#{STATE & 0xffff};movt r0,#{STATE >> 16};bx lr;', get_fn, 16))
        for stub in (pl.MIPU_WRITE_CMAT, pl.MIPU_WRITE_TONE, pl.MIPU_WRITE_Y2C, pl.MIPU_WRITE_HSL):
            uc.mem_write(stub, assemble('movs r0,#0;bx lr;', stub, 8))

        y2c_writes = {}
        hsl_writes = {}

        def on_code(u, addr, size, _):
            if addr == pl.MIPU_WRITE_Y2C:
                bank, kind, ptr = u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3)
                y2c_writes[(bank, kind)] = struct.unpack('<257H', bytes(u.mem_read(ptr, 514)))
            elif addr == pl.MIPU_WRITE_HSL:
                slot_idx, ptr = u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)
                hsl_writes[slot_idx] = struct.unpack('<32h', bytes(u.mem_read(ptr, 64)))

        uc.hook_add(UC_HOOK_CODE, on_code, begin=0x1011D800, end=0x1011DE00)

        # Build stock param_struct at 0x20040000 with Y2C (stock=6075) and 12 HSL tables (stock a=252,b=22,c=-22,d=252,e=12,f=0)
        param = 0x20040000
        y2c_ptrs = 0x20040200
        y2c_b0 = 0x20040300
        hsl_ptrs = 0x20040600
        hsl_data = 0x20040700
        uc.mem_write(y2c_b0, struct.pack('<258H', *([6075] * 257 + [0])))
        uc.mem_write(y2c_ptrs, struct.pack('<4I', 0, 0, y2c_b0, 0))
        uc.mem_write(param + 0x78, struct.pack('<I', y2c_ptrs))

        stock_vals = (252, 22, -22, 252, 12, 0)  # PC0 A2[0]
        ptrs = []
        for s in range(12):
            addr = hsl_data + s * 64
            v = stock_vals[s // 2]
            uc.mem_write(addr, struct.pack('<32h', *([v] * 32)))
            ptrs.append(addr)
        uc.mem_write(hsl_ptrs, struct.pack('<12I', *ptrs))
        uc.mem_write(param + 0x68, struct.pack('<I', hsl_ptrs))

        # Populate mipu_buf with MP01 (y2c=[1024,1024,1536,1024,1024]) + HS01 (A=320, B=32, E=16, F=-8)
        mp01 = hl.pack_mipu_block(dict(
            flags=hl.MIPU_FLAG_VALID,
            cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
            tone_r=[i * 256 for i in range(17)],
            tone_g=[i * 256 for i in range(17)],
            tone_b=[i * 256 for i in range(17)],
            y2c=[1024, 1024, 1536, 1024, 1024],
        ))
        hs01 = hl.pack_hs01_block(dict(flags=hl.HSL_FLAG_VALID, sectors=[(320, 32, 16, -8)] * 32))
        uc.mem_write(MIPU, mp01 + hs01)
        uc.mem_write(STATE, struct.pack('<I', 1))  # active slot = 1
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))

        # Call mipu_gate with LV return address (0x100C9FBE + 5)
        lv_lr = pl.MIPU_LV_RETURN_SITES[3]
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, 0x20050000)  # mipu_handle
        uc.reg_write(UC_ARM_REG_R1, param)
        uc.reg_write(UC_ARM_REG_LR, lv_lr)
        uc.emu_start(mipu_hook_addr | 1, lv_lr & ~1)

        # 1. Verify 14-bit Y2C_GAIN is NOT clamped to 4095!
        self.assertIn((0, 1), y2c_writes)
        # Our gain is trimmed first (PREVIEW_CHROMA_TRIM_Q10), then multiplies the stock table.
        from z30_extensions.features.photo.photo_lut import PREVIEW_CHROMA_TRIM_Q10 as trim
        for i, ours in ((0, 1024), (128, 1536)):
            g = (ours * trim + 512) >> 10
            self.assertEqual(y2c_writes[(0, 1)][i], (g * 6075 + 512) >> 10)
        self.assertGreater(y2c_writes[(0, 1)][128], 4095)  # 14-bit, not clamped to 12 bits

        # 2. Verify HS01 32-sector 3x3 YCbCr compose for both banks (slots 0..11)
        exp_a = (320 * 252 + 32 * (-22) + 128) >> 8   # 312
        exp_b = (320 * 22 + 32 * 252 + 128) >> 8      # 59
        exp_c = (320 * (-22) - 32 * 252 + 128) >> 8   # -59
        exp_d = (320 * 252 - 32 * 22 + 128) >> 8      # 312
        exp_e = 12 + ((16 * 252 + (-8) * (-22) + 128) >> 8)  # 28
        exp_f = 0 + ((16 * 22 + (-8) * 252 + 128) >> 8)      # -6
        for bank in (0, 1):
            self.assertEqual(hsl_writes[bank + 0][0], exp_a)
            self.assertEqual(hsl_writes[bank + 2][0], exp_b)
            self.assertEqual(hsl_writes[bank + 4][0], exp_c)
            self.assertEqual(hsl_writes[bank + 6][0], exp_d)
            self.assertEqual(hsl_writes[bank + 8][0], exp_e)
            self.assertEqual(hsl_writes[bank + 10][0], exp_f)

        # 3. Switch to OFF and bump mipu_gen -> restores exact raw stock HSL slots 0..11!
        hsl_writes.clear()
        uc.mem_write(STATE, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 2))
        uc.mem_write(param + 0x68, struct.pack('<I', 0))  # steady frame has NULL +0x68
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, 0x20050000)
        uc.reg_write(UC_ARM_REG_R1, param)
        uc.reg_write(UC_ARM_REG_LR, lv_lr)
        uc.emu_start(mipu_hook_addr | 1, lv_lr & ~1)
        for s in range(12):
            self.assertEqual(hsl_writes[s][0], stock_vals[s // 2])

        # 4. Regression: when param+0x78 (Y2C) is NULL on a frame that passes param+0x68 (HSL),
        # plut_snap_stock and plut_mipu_overlay must NOT skip HSL!
        hsl_writes.clear()
        uc.mem_write(STATE, struct.pack('<I', 1))
        uc.mem_write(STOCK_SNAP + pl.SNAP_FLAGS, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP + pl.SNAP_APPLIED, struct.pack('<I', 2))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 2))
        uc.mem_write(param + 0x78, struct.pack('<I', 0))        # NULL Y2C
        uc.mem_write(param + 0x68, struct.pack('<I', hsl_ptrs))  # non-NULL HSL
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, 0x20050000)
        uc.reg_write(UC_ARM_REG_R1, param)
        uc.reg_write(UC_ARM_REG_LR, lv_lr)
        uc.emu_start(mipu_hook_addr | 1, lv_lr & ~1)
        snap_flags = struct.unpack('<I', bytes(uc.mem_read(STOCK_SNAP + pl.SNAP_FLAGS, 4)))[0]
        self.assertTrue(snap_flags & 4)
        for bank in (0, 1):
            self.assertEqual(hsl_writes[bank + 0][0], exp_a)
            self.assertEqual(hsl_writes[bank + 2][0], exp_b)

    def test_boot_nudge_tick_waits_for_settle_and_nudges_once(self):
        uc, calls = self.make_vm(True, 1, {'A:\\Z30\\LUT\\LUT01.YF4': header(tag=1)}, pc_val=1)
        done_addr = 0x20013000
        nudge_addr = 0x20013100
        uc.mem_write(done_addr, b'\0' * 4)
        uc.mem_write(nudge_addr, assemble(
            pl._boot_nudge_tick_asm(MIPU, STOCK_SNAP, done_addr), nudge_addr, pl.BOOT_NUDGE_BYTES))

        # Populate mipu_buf via on_load (must NOT call PROP_SET during on_load)
        self.assertEqual(self.call(uc, BOOT), 1)
        self.assertFalse([c for c in calls if c[0] == 'set'])

        # Before BOOT_NUDGE_AFTER_MS -> does nothing, done stays 0
        uc.mem_write(pl.MS_CLOCK, struct.pack('<I', 500))
        self.call(uc, nudge_addr)
        self.assertFalse([c for c in calls if c[0] == 'set'])
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(done_addr, 4)))[0], 0)

        # Past BOOT_NUDGE_AFTER_MS while AF is working -> waits
        uc.mem_write(pl.MS_CLOCK, struct.pack('<I', 2500))
        uc.mem_write(pl.AF_WORKING, struct.pack('<I', 1))
        self.call(uc, nudge_addr)
        self.assertFalse([c for c in calls if c[0] == 'set'])
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(done_addr, 4)))[0], 0)

        # AF idle, live view settled, SNAP_FLAGS==0 -> nudges Picture Control once and marks done=1
        uc.mem_write(pl.AF_WORKING, struct.pack('<I', 0))
        self.call(uc, nudge_addr)
        sets = [c for c in calls if c[0] == 'set']
        self.assertEqual(sets, [('set', pl.PICTURE_CONTROL_KEY, 2), ('set', pl.PICTURE_CONTROL_KEY, 1)])
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(done_addr, 4)))[0], 1)

        # Second call -> no-op (no extra PROP_SET)
        calls.clear()
        self.call(uc, nudge_addr)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
