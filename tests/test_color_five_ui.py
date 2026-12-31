# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Five-tile picker registration, asset rendering and build guards."""

import io
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from z30_extensions.build import build, resolve_presets
from z30_extensions.host import color_previews as previews
from z30_extensions.features.photo import color_five_ui as ui


def write_recipes(folder, stem):
    for i in range(1, 17):
        buf = bytearray(1024)
        for offset, tag in [
            (0, b'ZYF4'),
            (48, f'Recipe {i}'.encode()),
            (96, b'MP01'),
            (240, b'HS01'),
            (512, b'RG01'),
        ]:
            buf[offset : offset + len(tag)] = tag
        (folder / f'{stem}{i:02d}.YF4').write_bytes(buf)


class ColorFiveTests(unittest.TestCase):
    def test_dependencies_and_opt_in(self):
        self.assertNotIn('color-five-ui', resolve_presets('full')[1])
        self.assertEqual(resolve_presets('color-five-ui')[1], ['photo-lut', 'color-five-ui'])
        for feature in ('imenu-page2', 'photo-lut', 'color-five-ui'):
            self.assertEqual(resolve_presets(['full', 'color-five-ui'])[1].count(feature), 1)

    def test_require_card(self):
        with self.assertRaisesRegex(ValueError, 'requires --card'):
            build(b'', 'color-five-ui')

    def test_sync_only_changes_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'NP3').mkdir()
            write_recipes(root / 'NP3', 'B')
            (root / 'NP3/B02.YF4').unlink()
            (root / 'WL.PATCH').write_bytes(b'keep')
            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            self.assertEqual(len(previews.sync(root)), 15)
            self.assertFalse((root / 'NP3/B02.PNG').exists())
            self.assertEqual(previews.sync(root), [])
            (root / 'NP3/B01.PNG').write_bytes(b'old')
            self.assertEqual(previews.sync(root), [Path('NP3/B01.PNG')])
            self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))

    def test_external_files(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(list(previews.sidecars(root)), [])
            for folder, stem in [('NP3', 'B'), ('LUT', 'LUT')]:
                (root / folder).mkdir()
                write_recipes(root / folder, stem)
            rows = dict(previews.sidecars(root))
            self.assertEqual(len(rows), 32)
            self.assertIn(Path('NP3/B16.PNG'), rows)
            self.assertIn(Path('LUT/LUT01.PNG'), rows)
            with Image.open(io.BytesIO(previews.render())) as off:
                self.assertEqual(off.convert('RGB').tobytes(), previews.FLOWER_RGB.read_bytes())
            self.assertNotEqual(rows[Path('NP3/B01.PNG')], previews.render())
            for png in rows.values():
                with Image.open(io.BytesIO(png)) as image:
                    self.assertEqual(image.size, (102, 76))
                    image.verify()
            (root / 'NP3/B01.YF4').write_bytes(b'ZYF4')
            with self.assertRaisesRegex(ValueError, 'Unsupported'):
                list(previews.sidecars(root))

    def test_monochrome_zero_hs01_and_corrupt_hs01(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bw = bytearray(1024)
            bw[0:4] = b'ZYF4'
            bw[96:100] = b'MP01'
            # Monochrome LUTs write an all-zero HS01 block (no HSL adjustment).
            bw[512:516] = b'RG01'
            p_bw = root / 'LUT01.YF4'
            self.assertIsNone(previews._parse_preview_header(bw, p_bw.name)[-1])
            bw[240:244] = b'HS01'
            self.assertIsNone(previews._parse_preview_header(bw, p_bw.name)[-1])
            bw[240:244] = bytes(4)
            p_bw.write_bytes(bw)
            png = previews.render(p_bw)
            self.assertLess(len(png), previews.PNG_CAPACITY)
            self.assertEqual(png[37:41], b'IDAT')

            # Corrupted non-zero HS01 without magic must still be rejected.
            bad = bytearray(bw)
            bad[240:244] = b'XXXX'
            p_bad = root / 'LUT02.YF4'
            p_bad.write_bytes(bad)
            with self.assertRaisesRegex(ValueError, 'Unsupported'):
                previews.render(p_bad)

    def test_backfill_skips_unwritable_png_and_retries_later(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'NP3'
            folder.mkdir()
            write_recipes(folder, 'B')
            blocked = folder / 'B01.PNG'
            blocked.mkdir()
            created = previews.backfill_missing(root)
            self.assertEqual(created, [Path(f'NP3/B{i:02}.PNG') for i in range(2, 17)])
            blocked.rmdir()
            self.assertEqual(previews.backfill_missing(root), [Path('NP3/B01.PNG')])

    def test_backfill_missing_legacy_sparse_and_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Empty card returns [] without error.
            self.assertEqual(previews.backfill_missing(root), [])

            np3 = root / 'NP3'
            lut = root / 'LUT'
            np3.mkdir()
            lut.mkdir()
            # Legacy B1.YF4, C2.YF4 (512B old format -> skipped), canonical B03.YF4 with pre-existing PNG,
            # and legacy LUT1.YF4.
            valid = bytearray(1024)
            for off, tag in ((0, b'ZYF4'), (96, b'MP01'), (240, b'HS01'), (512, b'RG01')):
                valid[off : off + len(tag)] = tag
            (np3 / 'B1.YF4').write_bytes(valid)
            (np3 / 'C2.YF4').write_bytes(b'ZYF4' + bytes(508))  # unsupported 512B legacy -> skip cleanly
            (np3 / 'B03.YF4').write_bytes(valid)
            existing_png = previews.render()
            (np3 / 'B03.PNG').write_bytes(existing_png)
            (lut / 'LUT1.YF4').write_bytes(valid)

            created = previews.backfill_missing(root)
            self.assertEqual(created, [Path('NP3/B01.PNG'), Path('LUT/LUT01.PNG')])
            self.assertTrue((np3 / 'B01.PNG').is_file())
            self.assertFalse((np3 / 'B02.PNG').exists())
            self.assertEqual((np3 / 'B03.PNG').read_bytes(), existing_png)  # existing PNG preserved
            self.assertTrue((lut / 'LUT01.PNG').is_file())
            # Second run is a no-op.
            self.assertEqual(previews.backfill_missing(root), [])


try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP
except ImportError:
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
TAIL, STATE, PANEL, STACK, RET = 0x20000000, 0x28001000, 0x28002000, 0x28008000, 0x28009000


@unittest.skipUnless(Uc and SOURCE.is_file(), 'needs Unicorn and stock C 1.20')
class PickerTests(unittest.TestCase):
    """Run linked Thumb hooks, modelling stock widgets, preview and config I/O."""

    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg

        cls.plan, _ = build(
            extract_eg(SOURCE.read_bytes()),
            'color-five-ui',
            card=True,
            tail_base=TAIL,
            resident=dict(cjk_font_table=0x10001000),
            menu_tab=True,
        )

    def test_single_page_keeps_stock_navigation(self):
        from z30_extensions.features.photo import imenu_page2 as menu

        sites = {edit.offset + 0x10020000 for edit in self.plan.edits}
        for site, _ in (menu.UP, menu.DOWN_HOOK, menu.F1_UP, menu.F1_DOWN, menu.CLEAR_SITE):
            self.assertNotIn(site, sites)
        self.assertIn(menu.OK_HOOK[0], sites)
        self.assertIsNone(self.plan.features['imenu_page2']['badge'])

    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0x10000000, 0x2000000)
        u.mem_map(TAIL, (len(self.plan.tail) + 4095) & ~4095)
        u.mem_write(TAIL, bytes(self.plan.tail))
        for edit in self.plan.edits:
            u.mem_write(0x10020000 + edit.offset, edit.replacement)
        u.mem_map(0x28000000, 0x10000)
        features = self.plan.features
        self.flag = int(features['color_five_ui']['flag'], 16)
        self.entry = self.word(int(features['imenu_page2']['ok_five_cell'], 16))
        self.calls = []
        u.mem_write(self.flag + 48, struct.pack('<I', 1))

        def stub(address, result):
            def respond(cpu, pc, *_):
                self.calls.append(pc)
                cpu.reg_write(UC_ARM_REG_R0, result)
                cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

            u.hook_add(UC_HOOK_CODE, respond, begin=address & ~1, end=address & ~1)

        stub(0x103CD254, PANEL)
        stub(0x103CD2D8, 0)
        stub(ui.STOCK_TITLE_REFRESH, 0)
        stub(int(features['menu_framework']['functions']['ensure'], 16), 1)
        for name, prefix, state, offset in [
            ('cloud_np3_control', 'np3', STATE + 256, 4),
            ('photo_lut_control', 'plut', STATE, 16),
        ]:
            control = features[name]
            stub(int(control['functions'][prefix + '_get'], 16), state)
            stub(int(control['functions'][prefix + '_save'], 16), 1)
            callback = state + 0x400
            u.mem_write(int(control['core_cell'], 16), struct.pack('<I', callback))
            stub(callback + offset, 1)

    def word(self, address):
        return struct.unpack('<I', self.u.mem_read(address, 4))[0]

    def run_hook(self, start, arg=0, stop=RET, count=500):
        self.u.reg_write(UC_ARM_REG_R0, arg)
        self.u.reg_write(UC_ARM_REG_SP, STACK)
        self.u.reg_write(UC_ARM_REG_LR, RET | 1)
        self.u.emu_start(start | 1, stop, count=count)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_PC), stop)
        return self.u.reg_read(UC_ARM_REG_R0)

    def test_stock_passthrough(self):
        self.assertEqual(self.run_hook(self.entry, 0x1F), 0)
        self.assertEqual(self.word(self.flag), 0)
        self.run_hook(ui.SITE_INPUT[0], 0x1B, ui.SITE_INPUT[0] + 8)
        self.assertEqual(self.calls, [0x103CD254])

    def test_strength_cancel(self):
        self.u.mem_write(STATE, struct.pack('<I', 1))
        self.assertEqual(self.run_hook(self.entry, ui.LUT_CODE), 1)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 1, 0))
        self.run_hook(ui.SITE_INPUT[0], 0x47)
        self.assertEqual(self.word(STATE + 64), 1)
        self.assertIn(ui.STOCK_TITLE_REFRESH, self.calls)
        self.run_hook(ui.SITE_EXIT[0], stop=0x10456BA6)
        self.assertEqual(self.word(STATE + 64), 0)
        self.assertEqual(self.word(self.flag), 0)

    def test_touch_confirm_last_page(self):
        self.assertEqual(self.run_hook(self.entry, ui.CLOUD_CODE), 1)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 1, 15))
        self.run_hook(ui.SITE_INPUT[0], 0x1B, ui.SITE_INPUT[0] + 8)
        self.assertEqual(self.word(STATE + 256), 16)
        self.assertEqual(self.word(self.flag + 16), 1)
        self.run_hook(ui.SITE_EXIT[0], stop=0x10456BA6)
        self.assertEqual(self.word(STATE + 256), 16)
        self.assertEqual(self.word(self.flag), 0)

    def test_dial_crosses_page_and_ok_saves_strength(self):
        self.u.mem_write(STATE, struct.pack('<I', 4))
        self.assertEqual(self.run_hook(self.entry, ui.LUT_CODE), 1)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 4, 0))
        self.run_hook(ui.SITE_INPUT[0], 0x46, ui.SITE_INPUT[0] + 8)
        self.assertEqual(self.word(STATE), 5)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 0, 5))
        for _ in range(4):
            self.run_hook(ui.SITE_INPUT[0], 5)
        self.assertEqual(self.word(STATE + 64), 3)
        self.run_hook(ui.SITE_INPUT[0], 0x1B, ui.SITE_INPUT[0] + 8)
        save = self.plan.features['photo_lut_control']['functions']['plut_save']
        self.assertIn(int(save, 16) & ~1, self.calls)
        self.run_hook(ui.SITE_EXIT[0], stop=0x10456BA6)
        self.assertEqual(self.word(STATE + 64), 3)
        self.assertEqual(self.word(STATE), 5)

    def test_thumbnail_lookup_scope(self):
        from z30_extensions.features.menu import images
        from unicorn.arm_const import UC_ARM_REG_R1

        self.u.mem_map(images.RESOURCES & ~4095, 4096)
        self.u.mem_write(images.RESOURCES + 0x28, struct.pack('<I', images.IMAGE_TABLE))
        seen = []

        def clamp(cpu, pc, *_):
            seen.append(self.word(STATE))
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        self.u.hook_add(UC_HOOK_CODE, clamp, begin=images.IMAGE_CLAMP, end=images.IMAGE_CLAMP)
        first, count = self.plan.unclamped_image_range
        self.assertEqual(count, 33)
        for ident in [1, first - 1, first, first + 32, first + 33]:
            self.u.mem_write(STATE, struct.pack('<I', ident))
            self.u.reg_write(UC_ARM_REG_R1, PANEL)
            self.run_hook(images.IMAGE_LOOKUP, STATE)
            if first <= ident < first + count:
                self.assertEqual(self.u.mem_read(self.word(PANEL + 16), 8), images.PNG_SIGNATURE)
        self.assertEqual(seen, [1, first - 1, first + 33])

    def test_boot_scan(self):
        from z30_extensions.features.photo import photo_lut as fs
        from z30_extensions.features.card.loader import INFO_FIELDS
        from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

        features = self.plan.features
        scan = features['color_five_ui']['scan']
        boot = int(scan['boot'], 16) & ~1
        self.assertIn(boot, self.plan.init_functions)
        table = self.word(self.plan.image_slot_cell)
        fallback = self.word(table + 16)
        self.u.mem_write(self.flag + 48, bytes(4))
        self.assertEqual(self.run_hook(self.entry, ui.CLOUD_CODE), 0)
        for key in ('cloud_np3', 'photo_lut'):
            cache = int(features[key]['cache_addr'], 16)
            for i in range(16):
                self.u.mem_write(
                    cache + 4 + i * fs.CACHE_ENTRY_BYTES, struct.pack('<I32s', 3, f'Version {i + 1}'.encode())
                )
        info, crc = STATE + 0x800, STATE + 0x900
        self.u.mem_write(info + 4, struct.pack('<I', len(INFO_FIELDS) * 4))
        self.u.mem_write(info + 4 * INFO_FIELDS.index('crc32'), struct.pack('<I', crc | 1))
        png = previews.render()
        broken = bytearray(png)
        broken[55] ^= 1
        requests = []
        closed = []

        def handle(cpu, pc, *_):
            a, b, c, d = (cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            rc = 0
            if pc == fs.FS_OPEN:
                requests.append(bytes(cpu.mem_read(a, 24)).split(b'\0')[0].decode())
                rc = -1 if len(requests) == 2 else 7
            elif pc == fs.FS_SEEK:
                size = previews.PNG_CAPACITY if len(requests) == 3 else len(png)
                cpu.mem_write(d, struct.pack('<I', size if c == 2 else 0))
            elif pc == fs.FS_READ:
                self.assertEqual(b % 64, 0)
                self.assertEqual(c, len(png))
                cpu.mem_write(b, bytes(broken) if len(requests) == 4 else png)
                cpu.mem_write(d, struct.pack('<I', c - 1 if len(requests) == 5 else c))
            elif pc == fs.FS_CLOSE:
                closed.append(a)
            elif pc == crc:
                rc = zlib.crc32(cpu.mem_read(a, b))
            cpu.reg_write(UC_ARM_REG_R0, rc)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        for fn in [fs.FS_OPEN, fs.FS_SEEK, fs.FS_READ, fs.FS_CLOSE, fs.CACHE_CLEAN_INVALIDATE, crc]:
            self.u.hook_add(UC_HOOK_CODE, handle, begin=fn, end=fn)
        self.assertEqual(self.run_hook(boot, info, count=50000), 1)
        self.assertEqual(self.word(self.flag + 48), 29)
        self.assertEqual(len(requests), 32)
        self.assertEqual(requests[0], r'A:\Z30\NP3\B01.PNG')
        self.assertEqual(requests[-1], r'A:\Z30\LUT\LUT16.PNG')
        self.assertEqual(closed, [7] * 31)
        self.assertEqual(self.word(table + 16), fallback)
        for i in range(1, 33):
            ptr = self.word(table + 20 * i + 16)
            if i in (2, 3, 4, 5):
                self.assertEqual(ptr, fallback)
            else:
                self.assertEqual(ptr, int(scan['buffers'], 16) + (i - 1) * previews.PNG_CAPACITY)
                self.assertEqual(self.u.mem_read(ptr, len(png)), png)
        self.assertEqual(self.u.mem_read(int(scan['cloud_titles'], 16) + 32, 15), b'B01  Version 1\0')
        for i, pct in enumerate(ui.STRENGTH_PCTS):
            title = self.u.mem_read(int(scan['lut_titles'], 16) + 16 * 256 + i * 64, 29)
            self.assertEqual(title, f'{"L16 Version 16":<25}{pct:>3d}%'.encode())
