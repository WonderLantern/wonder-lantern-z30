# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The read-only AF log research kit (research/af/modules/af_log, tools/build_af_log.py)."""
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'


def _has_gcc():
    """True when a POSIX shell with arm-none-eabi-gcc is available (Linux/WSL)."""
    try:
        return subprocess.run(['sh', '-c', 'command -v arm-none-eabi-gcc'], capture_output=True).returncode == 0
    except OSError:
        return False


GCC = _has_gcc()
try:
    import unicorn  # noqa: F401
except ImportError:  # pragma: no cover
    unicorn = None


class AfLogModuleTest(unittest.TestCase):
    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_module_logs_changes_and_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog')
            self.assertEqual(script['main'](str(raw)), (30, 40, 20, 30, 40))

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log5_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log5.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG5'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog5')
            self.assertEqual(script['main'](str(raw), True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log6_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log6.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG6'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog6')
            self.assertEqual(script['main'](str(raw), False, True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log7_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log7.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG7'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog7')
            self.assertEqual(script['main'](str(raw), False, False, True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log8_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log8.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG8'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog8')
            self.assertEqual(script['main'](str(raw), False, False, False, True), 10)


    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log12_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log12.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG12'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog12')
            self.assertEqual(script['main'](str(raw), *([False] * 7), True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log11_variant_reads_the_3d_tracking_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log11.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG11', '-DTRK3D_GET=0x12100101u'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog11')
            self.assertEqual(script['main'](str(raw), False, False, False, False, False, False, True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log10_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log10.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG10'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog10')
            self.assertEqual(script['main'](str(raw), False, False, False, False, False, True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_log9_variant_writes_its_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_log9.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_log' / 'build.sh'), str(raw), '-DLOG9'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflog.py'), run_name='aflog9')
            self.assertEqual(script['main'](str(raw), False, False, False, False, True), 10)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_scan_module_finds_tracking_only_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_scan.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_scan' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            out = Path(tmp) / 'SC.BIN'
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afscan.py'), run_name='afscan')
            self.assertTrue(script['main'](str(raw), str(out)))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afscan.py'), run_name='parse')
            found = [c[0] for c in parse['candidates'](parse['load'](str(out)))]
            self.assertIn(0xC2345670, found)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_box_scan_counts_the_shown_not_tracking_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_scan_box.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_scan' / 'build.sh'), str(raw), '-DSCAN_BOX'], check=True)
            out = Path(tmp) / 'SCB.BIN'
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afscan.py'), run_name='afscanbox')
            self.assertTrue(script['main'](str(raw), str(out), True))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afscan.py'), run_name='parsebox')
            s = parse['load'](str(out))
            self.assertTrue(s['box'])
            found = [c[0] for c in parse['candidates'](s)]
            self.assertIn(0xC2345670, found)
            self.assertNotIn(0xC2311110, found)


    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_af_service_box_scan_maps_its_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_scan_afbox.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_scan' / 'build.sh'), str(raw), '-DSCAN_AFBOX'], check=True)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afscan.py'), run_name='afscanafbox')
            self.assertTrue(script['main_afbox'](str(raw), str(Path(tmp) / 'SCA.BIN')))

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_autotrack_ui_variant_hands_in_focus_frames_to_the_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_autotrack.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_autotrack' / 'build.sh'), str(raw),
                            '-DSHOW_ZONES', '-DUI_ZONES'], check=True)
            # the emulator checks the frame list behind 0xC1832D38 while tracking, after the release and after
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afautotrack.py'), run_name='afautoui')['main'](str(raw))

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_autotrack_module_requests_once_per_af_c_press(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_autotrack.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_autotrack' / 'build.sh'), str(raw)], check=True)
            out = Path(tmp) / 'AT.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afautotrack.py'), run_name='afauto')['main'](str(raw), str(out))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afautotrack.py'), run_name='pauto')
            ps = parse['presses'](parse['load'](str(out)))
            # AF-C press, AF-S, subject, screen 1, late-focus AF-C press: requests only in the first and last
            self.assertEqual([any(r['action'] == 1 for r in p['recs']) for p in ps], [True, False, False, False, True])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_af_c_sequence_finds_the_group_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_cseq.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_cseq' / 'build.sh'), str(raw)], check=True)
            out = Path(tmp) / 'CQ.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afcseq.py'), run_name='afcseq')['main'](str(raw), str(out))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afcseq.py'), run_name='pcseq')
            best = parse['candidates'](parse['load'](str(out)))[0]
            self.assertEqual((best[1], best[2]), (0x1234, 'X'))

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_lens_log_finds_the_lens_name_and_logs_the_focus_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'lens_log.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'lens_log' / 'build.sh'), str(raw)], check=True)
            data = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_lenslog.py'), run_name='lenslog')['main'](str(raw))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_lenslog.py'), run_name='plens')
            log = parse['load'](data)
            self.assertEqual([n for _, n in log['hits']], ['NIKKOR Z DX 16-50mm f/3.5-6.3 VR'])
            focus = 0xC3A01040
            self.assertEqual(log['init'][focus], 100)
            self.assertEqual([v for _, a, v in log['records'] if a == focus], [300, 700, 1500, 2248, 900, 100])
            self.assertEqual([v for _, a, v in log['records'] if a == 1], [160, 500])
            self.assertEqual(log['dropped'], 0)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_af_record_finder_finds_the_planted_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_find.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_find' / 'build.sh'), str(raw)], check=True)
            out = Path(tmp) / 'FD.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_affind.py'), run_name='affind')['main'](str(raw), str(out))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_affind.py'), run_name='pfind')
            self.assertEqual([h['addr'] for h in parse['load'](str(out))['hits']], [0xC237C878, 0xC3A01042])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_anchor_module_holds_the_window_on_the_region(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_anchor.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_anchor' / 'build.sh'), str(raw)], check=True)
            data = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afanchor.py'), run_name='afanchor')['main'](str(raw))
            out = Path(tmp) / 'AN.BIN'
            out.write_bytes(data)
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afanchor.py'), run_name='panchor')['load'](str(out))
            self.assertEqual([e['event'] for e in s['records']], [1, 3, 2, 3, 3, 3, 3, 3, 4, 1])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_anchor_diag_logs_every_hook_call_and_block_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_anchor_diag.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_anchor' / 'build.sh'), str(raw), '-DDIAG'], check=True)
            data = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afanchor.py'), run_name='afanchor')['main'](str(raw), '--diag')
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afanchor.py'), run_name='panchor')['load_diag'](data)
            self.assertEqual((s['calls'], s['gated'], s['ticks']), (3, 1, 3))
            self.assertEqual([e['kind'] for e in s['records']], [1, 1, 1, 2, 2])

    @unittest.skipUnless(GCC and unicorn and FIRMWARE.exists(), "needs arm-none-eabi-gcc, unicorn and Z_30_0120.bin")
    def test_window_probe_counts_callers_of_the_window_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_winprobe.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_winprobe' / 'build.sh'), str(raw)], check=True)
            data = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afwinprobe.py'), run_name='afwinprobe')['main'](str(raw))
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afwinprobe.py'), run_name='pwinprobe')['load'](data)
            self.assertEqual(s['callers'][0x101AB0CB], [2, 2])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_imtrack_module_locks_follows_and_returns(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_imtrack.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_imtrack' / 'build.sh'), str(raw)], check=True)
            self.assertLessEqual(raw.stat().st_size, 16384)
            files = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afimtrack.py'), run_name='afimtrack')['main'](str(raw))
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afimtrack.py'), run_name='pimtrack')['load'](files[0])
            self.assertEqual([e['event'] for e in s['records'] if e['event']], [1, 2, 1, 3])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_lvgrab_module_reads_the_scanned_out_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_lvgrab.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_lvgrab' / 'build.sh'), str(raw)], check=True)
            data = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aflvgrab.py'), run_name='aflvgrab')['main'](str(raw))
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_aflvgrab.py'), run_name='plvgrab')['load'](data)
            self.assertEqual(len(s['caps']), 13)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_track_module_follows_the_track_not_the_median(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_track.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_track' / 'build.sh'), str(raw)], check=True)
            files = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aftrack.py'), run_name='aftrack')['main'](str(raw))
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_aftrack.py'), run_name='ptrack')['load'](files[1])
            self.assertEqual((s['picks'], s['changed'], s['unmapped']), (18, 5, 1))
            self.assertEqual([e['event'] for e in s['records'] if e['kind'] == 1][:5], [7, 1, 3, 3, 7])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_hyst_module_keeps_the_previous_main_point(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_hyst.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_hyst' / 'build.sh'), str(raw)], check=True)
            files = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afhyst.py'), run_name='afhyst')['main'](str(raw))
            out = Path(tmp) / 'HY.BIN'
            out.write_bytes(bytes(files[0]))
            s = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afhyst.py'), run_name='physt')['load'](str(out))
            self.assertEqual([e['result'] for e in s['records']], [30, 24, 24])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_tune_module_sets_afc_tables_only_in_afc(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_tune.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_tune' / 'build.sh'), str(raw)], check=True)
            self.assertTrue(runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aftune.py'), run_name='aftune')['main'](str(raw)))
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_tune' / 'build.sh'), str(raw), '-DLOG'], check=True)
            self.assertTrue(runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aftune.py'), run_name='aftune')['main'](str(raw), True))

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_sel_module_logs_the_selection_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_cseq.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_cseq' / 'build.sh'), str(raw), '-DSEL'], check=True)
            out = Path(tmp) / 'CQ.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afcseq.py'), run_name='afcseq')['main'](str(raw), str(out), True)
            recs = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afsel.py'), run_name='psel')['load'](str(out))['records']
            self.assertEqual([(e['afmode'], e['main']) for e in recs], [(1, 40), (1, 40), (2, 30), (2, 41), (2, 22), (2, 50)])
            self.assertEqual(recs[3]['points'], [41, 42, 50])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_find_points_module_finds_the_engine_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_find.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_find' / 'build.sh'), str(raw), '-DFIND_POINTS'], check=True)
            out = Path(tmp) / 'FD.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_affind.py'), run_name='affind')['main'](str(raw), str(out), True)
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_affind.py'), run_name='pfind')
            s = parse['load'](str(out))
            self.assertEqual(s['variant'], 1)
            self.assertIn(0xC3A0200E, [h['addr'] for h in s['hits']])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_handover_module_presses_ok_once_per_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_handover.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_handover' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            script = runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afhandover.py'), run_name='afhand')
            self.assertTrue(script['main'](str(raw)))
            out = Path(tmp) / 'HO.BIN'
            script['main'](str(raw), str(out))
            replay = runpy.run_path(str(ROOT / 'research' / 'af' / 'replay_handover.py'), run_name='replay')
            self.assertEqual(len(replay['replay'](str(out))), 3)     # the C rule (v7) and the replay agree

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_retarget_module_moves_tracker_without_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_retarget.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_retarget' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            out = Path(tmp) / 'RT.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afretarget.py'), run_name='afrt')['main'](str(raw), str(out))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afretarget.py'), run_name='prt')
            hdr, recs = parse['load'](str(out))
            self.assertEqual(hdr['fires'], 2)                    # one from detection updates, one from IMU ticks
            self.assertEqual(hdr['hooks'], 3)
            self.assertEqual(sum(1 for r in recs if r[4] & 2), 12)

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_snapshot_module_finds_the_start_method_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_snap.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_snap' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            out = Path(tmp) / 'SN.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afsnap.py'), run_name='afsnap')['main'](str(raw), str(out))
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afsnap.py'), run_name='psnap')
            found = parse['candidates'](parse['load'](str(out)), [2, 2])
            self.assertEqual([a for a, _ in found], [0xC23812A0])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_snapshot_shown_variant_finds_the_mode_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_snap_shown.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_snap' / 'build.sh'), str(raw), '-DSNAP_SHOWN'], check=True)
            out = Path(tmp) / 'SNS.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afsnap.py'), run_name='afsnaps')['main'](str(raw), str(out), True)
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afsnap.py'), run_name='psnaps')
            found = parse['candidates'](parse['load'](str(out)), 'shown')
            self.assertEqual(found, [(0xC237F684, [1, 0]), (0xC18C723C, [1, 0])])   # the trigger itself, then the mode word

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_snapshot_focus_variant_finds_the_style_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_snap_focus.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_snap' / 'build.sh'), str(raw), '-DSNAP_FOCUS'], check=True)
            out = Path(tmp) / 'SNF.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afsnap.py'), run_name='afsnapf')['main'](str(raw), str(out), False, True)
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afsnap.py'), run_name='psnapf')
            found = parse['candidates'](parse['load'](str(out)), 'focus')
            # the style word in the display info, then the trigger itself; the 3-tick blip is dropped
            self.assertEqual(found, [(0xC2016E40, [0x12, 0x11, 0x10]), (0xC25A1E70, [2, 1, 0])])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_snapshot_area_variant_splits_af_s_and_af_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_snap_area.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_snap' / 'build.sh'), str(raw), '-DSNAP_AREA'], check=True)
            out = Path(tmp) / 'SNA.BIN'
            runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_afsnap.py'), run_name='afsnapa')['main'](str(raw), str(out), False, False, True)
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_afsnap.py'), run_name='psnapa')
            found = dict(parse['candidates'](parse['load'](str(out)), 'area'))
            # only the in-focus results are kept: one AF-S and one AF-C snapshot, told apart by
            # the AF result word planted for each run
            self.assertEqual(found[0xC2585000], [0x901, 0x902])

    @unittest.skipUnless(GCC and unicorn, 'needs arm-none-eabi-gcc and unicorn')
    def test_touchflag_module_sets_only_the_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'af_touchflag.bin'
            subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / 'af_touchflag' / 'build.sh'), str(raw)], check=True)
            self.assertLess(raw.stat().st_size, 16384)
            out = Path(tmp) / 'TF.BIN'
            self.assertEqual(runpy.run_path(str(ROOT / 'research' / 'af' / 'emulate_aftouchflag.py'), run_name='aftf')['main'](str(raw), str(out)), 2)
            parse = runpy.run_path(str(ROOT / 'research' / 'af' / 'parse_aftouchflag.py'), run_name='ptf')
            h, recs = parse['load'](str(out))
            self.assertEqual((h['sets'], len(recs)), (2, 30))


@unittest.skipUnless(FIRMWARE.exists(), 'needs Z_30_0120.bin')
class AfLogFirmwareTest(unittest.TestCase):
    def test_research_eg_has_host_and_imu_hook_without_gyro_evr(self):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import CARD_FEATURES, build, resolve_presets
        _, features = resolve_presets('full')
        _, report = build(extract_eg(FIRMWARE.read_bytes()), [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker', *CARD_FEATURES)],
                          module_host=True, imu_hook=True)
        self.assertIn('module-host', report['enabled_features'])
        self.assertIn('imu-hook', report['enabled_features'])
        self.assertNotIn('gyro-evr', report['enabled_features'])

    def test_window_probe_eg_hooks_the_builder_entry_only(self):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import CARD_FEATURES, build, resolve_presets
        from z30_extensions.features.research import afwin_hook
        _, features = resolve_presets('full')
        stock = extract_eg(FIRMWARE.read_bytes())
        image, report = build(stock, [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker', *CARD_FEATURES)], module_host=True, imu_hook=True, win_hook=True)
        self.assertIn('afwin-hook', report['enabled_features'])
        site = afwin_hook.SITE - 0x10020000
        self.assertNotEqual(image[site:site + 8], stock[site:site + 8])
        self.assertEqual(image[site + 8:site + 0x44], stock[site + 8:site + 0x44])
        both, report = build(stock, [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker', *CARD_FEATURES)], module_host=True, imu_hook=True,
                             win_hook=True, afsel_hook=True, zone_hook=True)
        for feature in ('afsel-hook', 'afwin-hook', 'afzone-hook'):
            self.assertIn(feature, report['enabled_features'])
        from z30_extensions.features.research import afzone_hook
        zone = afzone_hook.SITE - 0x10020000
        self.assertEqual(both[zone:zone + 4], bytes.fromhex('dff804f0'))
        self.assertEqual(both[zone + 10:zone + 14], stock[zone + 10:zone + 14])   # the pop.w is kept
