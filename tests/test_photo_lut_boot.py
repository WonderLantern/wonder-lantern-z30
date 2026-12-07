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
BOOT = 0x20002000
HDR_BUF = 0x20003000
MIPU = 0x20004000
CACHE = 0x20005000
STATE = 0x20007000
OFF_STR = 0x20008000
EMPTY_STR = 0x20008020
FONT = 0x20009000
HUD_STATE = 0x2000B000
STOCK_SNAP = 0x2000C000
BITMAP = 0x2000E000
PALETTE = 0x20012000
BANKS = 0x20012100
ENSURE, PLUT_GET = 0x20020000, 0x20020100
STOP = 0x20030000
STACK = 0x2003F000


def header(magic=MIPU_MAGIC, title='', yf4_magic=YF4_MAGIC, tag=1):
    data = bytearray(YF4_HEADER_BYTES)
    struct.pack_into('<4I', data, 0, yf4_magic, 1, YF4_HEADER_BYTES, 64 * 1024 * 1024)
    if title:
        raw = title.encode('ascii')[:32]
        data[48:48 + len(raw)] = raw
    struct.pack_into('<I', data, MIPU_BLOCK_OFFSET, magic)
    for k in range(4, MIPU_BLOCK_BYTES, 4):
        struct.pack_into('<I', data, MIPU_BLOCK_OFFSET + k, (tag << 24) | (0x010101 * (k // 4)))
    return bytes(data)


@unittest.skipUnless(Uc, 'needs unicorn')
class BootPreviewTest(unittest.TestCase):
    def make_vm(self, state_ok, slot, files, short=False, pc_val=1):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x40000)
        uc.mem_map(0xC1800000, 0x100000)
        core = pl.build_core(
            CORE, PLUT_GET, 0, BITMAP, PALETTE, BANKS, MIPU,
            CACHE, HDR_BUF, OFF_STR, EMPTY_STR, FONT, HUD_STATE,
            ENSURE, PLUT_GET, is_card=True, stock_snap=STOCK_SNAP,
        )
        boot = assemble(
            pl._boot_preview_asm(ENSURE, PLUT_GET, CORE + pl.ENTRY_OPEN, HDR_BUF, MIPU, STOCK_SNAP),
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
                ret(0)
            elif address == pl.PROP_GET:
                calls.append(('get', r[0]))
                ret(pc_val if r[0] == pl.PICTURE_CONTROL_KEY else 0)
            elif address == pl.PROP_SET:
                calls.append(('set', r[0], r[1]))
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
            self.assertEqual(mipu, hdr[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES])
            # Nudges Picture Control (0x0526) 1 -> 2 -> 1 so native LV rebuilds CMAT + TONE + Y2C.
            self.assertIn(('get', pl.PICTURE_CONTROL_KEY), calls)
            self.assertIn(('set', pl.PICTURE_CONTROL_KEY, 2), calls)
            self.assertIn(('set', pl.PICTURE_CONTROL_KEY, 1), calls)
        # When Picture Control is 3 (Vivid), nudges 3 -> 1 -> 3.
        uc, calls = self.make_vm(True, 2, {'A:\\Z30\\LUT\\LUT02.YF4': header(tag=2)}, pc_val=3)
        self.assertEqual(self.call(uc, BOOT), 1)
        self.assertEqual(bytes(uc.mem_read(MIPU, 4)), struct.pack('<I', MIPU_MAGIC))
        self.assertEqual([c for c in calls if c[0] in ('get', 'set')], [
            ('get', pl.PICTURE_CONTROL_KEY),
            ('set', pl.PICTURE_CONTROL_KEY, 1),
            ('set', pl.PICTURE_CONTROL_KEY, 3),
        ])

    def test_custom_names_step_skip_empty_and_instant_off_clear(self):
        files = {
            'A:\\Z30\\LUT\\LUT01.YF4': header(title='Kodak Portra 400 Warm Vintage', tag=1),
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
        self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 0), 1)
        self.assertEqual(bytes(uc.mem_read(MIPU, 4)), b'\0\0\0\0')
        self.assertEqual(calls, [
            ('get', pl.PICTURE_CONTROL_KEY),
            ('set', pl.PICTURE_CONTROL_KEY, 2),
            ('sleep', 20),
            ('set', pl.PICTURE_CONTROL_KEY, 1),
        ])
        # Inside i-menu (VG_VIEW_KIND == 3) or standby (VG_UI_PHASE == 0): plut_apply_preview
        # bumps SNAP_GEN without calling PROP_SET(0x0526) or RTOS_SLEEP (prevents UI deadlock).
        for view, phase in ((3, 1), (0, 0)):
            calls.clear()
            uc.mem_write(pl.VG_VIEW_KIND, bytes([view]))
            uc.mem_write(pl.VG_UI_PHASE, bytes([phase]))
            gen_before = struct.unpack('<I', uc.mem_read(STOCK_SNAP + pl.SNAP_GEN, 4))[0]
            self.assertEqual(self.call(uc, CORE + pl.ENTRY_PREVIEW, STATE, 1), 1)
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

    def test_mipu_overlay_14bit_y2c_and_hs01_compose_restore(self):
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
        self.assertEqual(y2c_writes[(0, 1)][0], 6075)    # 1.0x * 6075 = 6075
        self.assertEqual(y2c_writes[(0, 1)][128], 9113)  # 1.5x * 6075 = 9112.5 -> 9113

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


if __name__ == '__main__':
    unittest.main()
