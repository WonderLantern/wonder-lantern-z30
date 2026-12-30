# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn ARM execution tests for the extended Status / Diagnostics page and Write-Ahead logger."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    import keystone  # noqa: F401
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
except ImportError:  # pragma: no cover
    keystone = None
    UC_HOOK_CODE = None

RESULT = 52     # features/menu/layout.py
EXC_CODE = 0xC2B10000           # RAM code, copied by the stock scatter loader from EXC_CODE_SOURCE
EXC_CODE_SOURCE = 0x12079F00
EXC_BANK = 0x12960000
PAGE_OPEN = 0x1045F732
PAGE_FOCUS = 0x1045D54C
POPUP_DRAW = 0x10453FAC


@unittest.skipUnless(keystone and UC_HOOK_CODE and SOURCE.exists(), 'needs keystone, unicorn and Z_30_0120.bin')
class DiagAndLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'full', menu_tab=True)
        cls.menu = cls.report['features']['menu_framework']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        cls.status = cls.menu['status_page']
        cls.session = f"=== N={cls.status['features']} W=dev"

    def fixture(self, files=None, *, pool_inactive=0, pool_mb=240, short_write=False, close_error=False,
                record=b'\xff' * 16):
        from verify_sound_settings import Fixture
        from z30_extensions.features.menu import diag
        files = {} if files is None else files
        fx = Fixture(self.stock, self.image, self.report, files,
                     short_write=short_write, close_error=close_error, initialize=False, properties={})
        u = fx.u
        fx.slots = {}
        for addr in (diag.BATTERY_MV, diag.FOCAL_TENTHS, diag.TEMP_SZ, diag.TEMP_MAIN, diag.TEMP_WIFI, 0xC2502000):
            fx.map(addr, 0x1000)
        # The stock exception record reader runs from RAM and copies this NOR bank.
        fx.map(EXC_CODE, 0xFB0)
        u.mem_write(EXC_CODE, self.image[EXC_CODE_SOURCE - 0x10020000:][:0xFB0])
        fx.map(EXC_BANK, 0x60000)
        fx.map(0xC1CCACDC, 0x60000)
        u.mem_write(EXC_BANK, record)
        # Seed realistic Z30 body telemetry.
        u.mem_write(diag.BATTERY_MV, struct.pack('<I', 8484))
        u.mem_write(diag.FOCAL_TENTHS, struct.pack('<I', 165))
        u.mem_write(diag.TEMP_SZ, struct.pack('<H', 1234))
        u.mem_write(diag.TEMP_MAIN, struct.pack('<H', 1200))
        u.mem_write(diag.TEMP_WIFI, struct.pack('<H', 1180))
        u.mem_write(diag.MS_CLOCK, struct.pack('<I', 3665000))  # 01:01:05
        u.mem_write(diag.VIEW_KIND, b'\x00')
        u.mem_write(diag.UI_PHASE, b'\x02')
        u.mem_write(diag.DRAW_TARGET, b'\x02')
        u.mem_write(0xC1832D30, struct.pack('<H', 0x8100))

        def on_text(name):
            r0, slot = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            if name == 'text_ascii':
                val = bytes(u.mem_read(r0, 64)).split(b'\0')[0].decode('ascii', 'replace')
            else:
                ptr = struct.unpack('<I', u.mem_read(r0, 4))[0]
                val = bytes(u.mem_read(ptr, 64)).split(b'\0')[0].decode('ascii', 'replace')
            fx.slots[slot] = (name, val)
            fx.ret(0)

        for name in ('text', 'text_ascii'):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d, n=name: on_text(n),
                       begin=self.fn[name], end=self.fn[name])
        for addr, val in (
            (self.fn['text_bind'], 0), (PAGE_OPEN, 0), (PAGE_FOCUS, 0), (POPUP_DRAW, 0),
            (0x102C89C4, 0xFFFFFFFF),
        ):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d, v=val: fx.ret(v), begin=addr, end=addr)
        # Model pool 0 as the single active pool with `pool_mb` 1-MiB blocks when pool_inactive == 0.
        u.hook_add(UC_HOOK_CODE,
                   lambda uc, a, s, d: fx.ret(0 if (not pool_inactive and u.reg_read(UC_ARM_REG_R0) == 0) else 1),
                   begin=diag.IMAGE_POOL_INACTIVE, end=diag.IMAGE_POOL_INACTIVE)
        u.hook_add(UC_HOOK_CODE,
                   lambda uc, a, s, d: fx.ret(pool_mb if u.reg_read(UC_ARM_REG_R0) == 0 else 0),
                   begin=diag.IMAGE_POOL_AVAIL, end=diag.IMAGE_POOL_AVAIL)
        fx.state = fx.call(fx.f['ensure'])
        return fx

    def status_page_ptr(self, fx):
        return fx.state + self.status['page_offset']

    def test_screen1_and_screen2_telemetry_rows(self):
        from z30_extensions.features.menu.framework import STATUS_LABEL_SLOTS, STATUS_ROWS, STATUS_VALUE_SLOTS
        fx = self.fixture()
        page = self.status_page_ptr(fx)
        # Screen 1 (first_visible_row = 0): rows 0..7
        fx.u.mem_write(page + 24, struct.pack('<H', 0))
        fx.call(self.fn['status_rows'], (page,))
        # The project, its author and its repository are the first rows on the page.
        self.assertEqual(STATUS_ROWS[:3], ('project', 'copyright', 'github'))
        for key, label, value in (('project', 'Project', 'Wonder Lantern Z30'),
                                  ('copyright', 'Copyright', 'CaCl2 & contributors'),
                                  ('github', 'GitHub', 'WonderLantern')):
            self.assertEqual(fx.slots[STATUS_LABEL_SLOTS[key]], ('text', label))
            self.assertEqual(fx.slots[STATUS_VALUE_SLOTS[key]], ('text', value))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['battery']], ('text_ascii', '8484mV 100%'))

        # Screen 2 (first_visible_row = 8): rows 8..15
        fx.u.mem_write(page + 24, struct.pack('<H', 8))
        fx.call(self.fn['status_rows'], (page,))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['focal']], ('text_ascii', '16.5mm'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['temp']], ('text_ascii', 'SZ:1234 M:1200 W:1180'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['uptime']], ('text_ascii', '01:01:05'))

        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['pool']], ('text_ascii', '240 MB'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['ui_state']], ('text_ascii', 'V:0 P:2 T:2'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['log_export']], ('text', 'Ready'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['log_auto']], ('text', 'OFF'))
        self.assertEqual(fx.slots[STATUS_LABEL_SLOTS['host']], ('text', 'Host'))

    def test_inactive_pool_and_invalid_sensors(self):
        from z30_extensions.features.menu import diag
        from z30_extensions.features.menu.framework import STATUS_VALUE_SLOTS
        fx = self.fixture(pool_inactive=1)
        fx.u.mem_write(diag.BATTERY_MV, struct.pack('<I', 0))
        fx.u.mem_write(diag.FOCAL_TENTHS, struct.pack('<I', 500))  # exact 50mm
        page = self.status_page_ptr(fx)
        fx.u.mem_write(page + 24, struct.pack('<H', 7))
        fx.call(self.fn['status_rows'], (page,))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['battery']], ('text_ascii', '--'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['focal']], ('text_ascii', '50mm'))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['pool']], ('text', 'Inactive'))

    def test_manual_export_writes_and_closes_log_file(self):
        from z30_extensions.features.menu import diag
        from z30_extensions.features.menu.framework import STATUS_VALUE_SLOTS
        files = {}
        fx = self.fixture(files)
        page = self.status_page_ptr(fx)
        # Position cursor on Export log (first visible row 8)
        fx.u.mem_write(page + 22, struct.pack('<HH', diag.ROW_LOG_EXPORT - 8, 8))
        fx.call(self.fn['status_action'], (page, 0x25B))
        self.assertFalse(fx.opened)  # Write-Ahead: file is closed immediately
        self.assertIn(diag.DIAG_LOG_PRIMARY, files)
        text = files[diag.DIAG_LOG_PRIMARY].decode('ascii')
        self.assertEqual(text, self.session + '\r\n[01:01:05] SNAP C=8100 B=8484mV F=16.5 T=1234/1200/1180 P=240M U=0/2/2 E=0\r\n')
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['log_export']], ('text_ascii', 'OK #1'))

    def export(self, fx):
        from z30_extensions.features.menu import diag
        page = self.status_page_ptr(fx)
        fx.u.mem_write(page + 22, struct.pack('<HH', diag.ROW_LOG_EXPORT - 8, 8))
        fx.call(self.fn['status_action'], (page, 0x25B))

    def test_export_saves_the_stock_exception_record(self):
        from z30_extensions.features.menu import diag
        text = b'\x1b[31m\n**** !! exception !! ****\n' + b' R[0](A1) =00000000\n' * 9000
        for tail in (b'\0', b'\xff' * 4):
            files = {}
            fx = self.fixture(files, record=text + tail)
            self.export(fx)
            self.assertEqual(files[diag.EXC_LOG_PRIMARY], text)
            self.assertTrue(files[diag.DIAG_LOG_PRIMARY].endswith(b' E=0 X=%d\r\n' % len(text)))
            self.assertFalse(fx.opened)
        # A record that fills the bank ends at the byte the stock reader terminates.
        files = {}
        self.export(self.fixture(files, record=b'\x1b' + b'x' * 0x5FFFF))
        self.assertEqual(len(files[diag.EXC_LOG_PRIMARY]), 0x5FFFF)

    def test_export_without_a_record_writes_no_exception_file(self):
        from z30_extensions.features.menu import diag
        for record in (b'\xff' * 16, b'\0' * 16, b'other data'):
            files = {}
            fx = self.fixture(files, record=record)
            self.export(fx)
            self.assertEqual(list(files), [diag.DIAG_LOG_PRIMARY])
            self.assertEqual(fx.word(self.status['diag_offset'] + diag.DIAG_LAST_STATUS), 1)

    def test_a_record_that_cannot_be_saved_shows_failed(self):
        from z30_extensions.features.menu import diag
        fx = self.fixture({}, record=b'\x1b[31mx\0', short_write=True)
        self.assertEqual(fx.call(self.fn['diag_exc_export']), 0)
        fx.short_write = False
        put = self.fn['diag_exc_export']
        fx.u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(0), begin=put, end=put)
        self.export(fx)
        self.assertEqual(fx.word(self.status['diag_offset'] + diag.DIAG_LAST_STATUS), 2)

    def test_half_sound_counts_only_on_explicit_snapshot_after_a_press(self):
        from z30_extensions.features.menu import diag
        from z30_extensions.features.sound import half_press as hp
        fx = self.fixture()
        block = fx.call(self.fn['half_alloc'], (fx.state,))
        self.assertTrue(block)
        for event, counts, suffix in (
            (diag.TAG_SNAP, [0] * 7, ' E=0'),
            (diag.TAG_TICK, [1] * 7, ' E=0'),
            (diag.TAG_SNAP, [9, 8, 7, 6, 3, 5, 4], ' E=0 H=9/8/7/6/3/5/4 HG=1/2/3/4/5/6/7/8'),
        ):
            fx.u.mem_write(block + hp.COUNTERS.start, struct.pack('<7H', *counts))
            gates = range(1, 9) if counts[0] else [0] * 8
            fx.u.mem_write(block + hp.GATES.start, struct.pack('<8H', *gates))
            self.assertEqual(fx.call(self.fn['diag_log_write'], (event,)), 1)
            line = fx.files[diag.DIAG_LOG_PRIMARY].decode('ascii').splitlines()[-1]
            self.assertTrue(line.endswith(suffix), line)
            self.assertFalse(fx.opened)
        fx.u.mem_write(block + hp.COUNTERS.start, bytes(14))
        fx.u.mem_write(block + hp.GATES.start, struct.pack('<8H', 0, 0, 0, 0, 0, 1, 1, 0))
        self.assertEqual(fx.call(self.fn['diag_log_write'], (diag.TAG_SNAP,)), 1)
        self.assertTrue(fx.files[diag.DIAG_LOG_PRIMARY].endswith(b' H=0/0/0/0/0/0/0 HG=0/0/0/0/0/1/1/0\r\n'))

    def test_longest_half_sound_snapshot_keeps_error_and_exception_fields(self):
        from z30_extensions.features.menu import diag
        from z30_extensions.features.sound import half_press as hp
        fx = self.fixture()
        block = fx.call(self.fn['half_alloc'], (fx.state,))
        fx.u.mem_write(block + hp.COUNTERS.start, b'\xff' * (hp.GATES.stop - hp.COUNTERS.start))
        for addr in (diag.MS_CLOCK, diag.BATTERY_MV, diag.FOCAL_TENTHS):
            fx.u.mem_write(addr, b'\xff' * 4)
        for addr in (diag.TEMP_SZ, diag.TEMP_MAIN, diag.TEMP_WIFI):
            fx.u.mem_write(addr, b'\xff' * 2)
        for addr in (diag.VIEW_KIND, diag.UI_PHASE, diag.DRAW_TARGET):
            fx.u.mem_write(addr, b'\xff')
        for offset in (diag.DIAG_ERR_COUNT, diag.DIAG_ERR_CODE, diag.DIAG_ERR_PAGE, diag.DIAG_EXC_LEN):
            fx.u.mem_write(fx.state + self.status['diag_offset'] + offset, b'\xff' * 4)
        self.assertEqual(fx.call(self.fn['diag_log_write'], (diag.TAG_SNAP,)), 1)
        suffix = (' E=4294967295 R=4294967295 G=4294967295 X=4294967295 H='
                  + '/'.join(['65535'] * 7) + ' HG=' + '/'.join(['65535'] * 8) + '\r\n')
        self.assertTrue(fx.files[diag.DIAG_LOG_PRIMARY].decode('ascii').endswith(suffix))
        self.assertFalse(fx.opened)

    def test_auto_log_toggle_persists_boots_ticks_and_flushes_errors(self):
        from z30_extensions.features.menu import diag
        files = {}
        fx = self.fixture(files)
        page = self.status_page_ptr(fx)
        # Toggle Auto log ON (first visible row 8)
        fx.u.mem_write(page + 22, struct.pack('<HH', diag.ROW_LOG_AUTO - 8, 8))
        fx.call(self.fn['status_action'], (page, 0x25B))
        self.assertIn('A:\\Z30\\WL.CFG', files)
        self.assertIn('] START ', files[diag.DIAG_LOG_PRIMARY].decode('ascii'))
        self.assertFalse(fx.opened)

        # Tick before 30s does not write; tick after 30s appends TICK.
        fx.u.mem_write(diag.MS_CLOCK, struct.pack('<I', 3665000 + 10000))
        fx.call(self.fn['diag_tick'])
        lines_before = files[diag.DIAG_LOG_PRIMARY].decode('ascii').splitlines()
        self.assertEqual(lines_before[0], self.session)
        self.assertEqual(len(lines_before), 2)
        fx.u.mem_write(diag.MS_CLOCK, struct.pack('<I', 3665000 + 35000))
        fx.call(self.fn['diag_tick'])
        lines_after = files[diag.DIAG_LOG_PRIMARY].decode('ascii').splitlines()
        self.assertEqual(len(lines_after), 3)
        self.assertIn('] TICK ', lines_after[-1])

        # Error popup immediately flushes an ERR record with its code and page.
        fx.u.mem_write(fx.state + RESULT, struct.pack('<I', 5))
        fx.call(self.fn['show_error'], (page,))
        lines_err = files[diag.DIAG_LOG_PRIMARY].decode('ascii').splitlines()
        self.assertEqual(len(lines_err), 4)
        self.assertIn('] ERR ', lines_err[-1])
        self.assertTrue(lines_err[-1].endswith(' E=1 R=5 G=974'), lines_err[-1])

        # Fresh RAM boot restores Auto log = ON from WL.CFG without performing SD log I/O during boot.
        fx2 = self.fixture(files)
        self.assertEqual(fx2.word(self.status['diag_offset'] + diag.DIAG_AUTO), 1)
        lines_boot = files[diag.DIAG_LOG_PRIMARY].decode('ascii').splitlines()
        self.assertEqual(len(lines_boot), 4)

        # The first event of the new start follows its own session line; the old lines stay.
        self.assertEqual(fx2.call(self.fn['diag_log_write'], (diag.TAG_SNAP,)), 1)
        lines_next = files[diag.DIAG_LOG_PRIMARY].decode('ascii').splitlines()
        self.assertEqual(lines_next[:4], lines_boot)
        self.assertEqual(lines_next[4], self.session)
        self.assertTrue(lines_next[5].endswith(' E=0'), lines_next[5])

    def test_export_after_an_error_names_it_without_auto_log(self):
        from z30_extensions.features.menu import diag
        files = {}
        fx = self.fixture(files)
        page = self.status_page_ptr(fx)
        fx.u.mem_write(fx.state + RESULT, struct.pack('<I', 8))
        fx.call(self.fn['show_error'], (page,))
        self.assertNotIn(diag.DIAG_LOG_PRIMARY, files)
        fx.call(self.fn['dismiss_error'])
        self.assertEqual(fx.call(self.fn['diag_log_write'], (diag.TAG_SNAP,)), 1)
        self.assertTrue(files[diag.DIAG_LOG_PRIMARY].endswith(b' E=1 R=8 G=974\r\n'))

    def test_session_line_is_ascii_and_bounded(self):
        from z30_extensions.features.menu import diag
        status = dict(card=True, features=31, build_tag='12-25 v0.9.1')
        self.assertEqual(diag.session_line(status, 0x6926A9DF), b'=== N=31 I=6926A9DF W=12-25 v0.9.1\r\n')
        line = diag.session_line(dict(status, build_tag='\u6d4b' * 200), 0x6926A9DF)
        self.assertEqual(len(line), diag.SESSION_LINE_MAX)
        self.assertTrue(line.isascii() and line.endswith(b'\r\n'))

    def test_rolling_buffer_bounds_file_size_and_keeps_complete_lines(self):
        from z30_extensions.features.menu import diag
        files = {}
        fx = self.fixture(files)
        for i in range(80):
            fx.u.mem_write(diag.MS_CLOCK, struct.pack('<I', (i + 1) * 1000))
            self.assertEqual(fx.call(self.fn['diag_log_write'], (diag.TAG_SNAP,)), 1)
        raw = files[diag.DIAG_LOG_PRIMARY]
        self.assertLessEqual(len(raw), diag.DIAG_LOG_BUF_BYTES)
        lines = raw.decode('ascii').splitlines()
        self.assertGreaterEqual(len(lines), 45)
        self.assertTrue(all(line.startswith('[') and ' SNAP ' in line for line in lines))
        self.assertTrue(lines[-1].startswith('[00:01:20]'))

    def test_write_failure_sets_failed_and_releases_lock(self):
        from z30_extensions.features.menu import diag
        from z30_extensions.features.menu.framework import STATUS_VALUE_SLOTS
        fx = self.fixture({}, short_write=True)
        self.assertEqual(fx.call(self.fn['diag_log_write'], (diag.TAG_SNAP,)), 0)
        self.assertEqual(fx.word(self.status['diag_offset'] + diag.DIAG_LOCK), 0)
        self.assertEqual(fx.word(self.status['diag_offset'] + diag.DIAG_LAST_STATUS), 2)
        page = self.status_page_ptr(fx)
        fx.u.mem_write(page + 24, struct.pack('<H', 8))
        fx.call(self.fn['status_rows'], (page,))
        self.assertEqual(fx.slots[STATUS_VALUE_SLOTS['log_export']], ('text', 'Failed'))


if __name__ == '__main__':
    unittest.main()
