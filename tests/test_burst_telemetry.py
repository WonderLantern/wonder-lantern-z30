# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Synthetic C3B1 records exercise the offline parser without camera files."""

import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.high_speed_burst.telemetry import jpeg_name, summarize, verify_jpegs

R03 = 0x26122932
R04 = 0x26122933
R05 = 0x26122934
R06 = 0x26122935
R07 = 0x26122936
R08 = 0x26123001
R09 = 0x26123002
R10 = 0x26123003
DUAL20, DUAL30 = 0x27010120, 0x27010130
VERSIONS = (
    (0x2612287E, 7348),
    (0x26122920, 7348),
    (0x26122930, 4898),
    (0x26122921, 7348),
    (0x26122931, 4898),
    (R03, 4898),
    (R04, 4898),
    (R05, 4898),
    (R06, 4898),
    (R07, 4898),
    (R08, 4898),
    (R09, 4898),
    (R10, 4898),
    (DUAL20, 7348),
    (DUAL30, 4898),
)


def put(buf, offset, *values):
    struct.pack_into(f'<{len(values)}I', buf, offset, *(v & 0xFFFFFFFF for v in values))


def seal(buf):
    put(buf, 6084, zlib.crc32(buf[:-4]))
    return bytes(buf)


def fixture(build=0x2612287E, lines=7348, n=2, origin=0xFFF00000):
    """Cross the 32-bit counter wrap during the first frame."""
    buf = bytearray(6088)
    period = round(lines * 980 / 3)
    target = 20 if lines == 4898 else 96
    if build in (R03, R04, R05, R06, R07, R08, R09, R10, DUAL20, DUAL30):
        target = 96 if build == DUAL20 else 46 if build in (R07, R08, R09, R10, DUAL30) else 40
        put(buf, 3268, n * 5 * 48000, n * 100 * 48000, n * 5 * 48000, 2)
    put(buf, 0, 0x31423343, 28, build, 3, target, n)
    put(buf, 112, n * 5_000_000, 15)
    put(buf, 2636 + 25 * 4, 490, 490, lines, lines)
    put(buf, 2636 + 31 * 4, n, n)
    put(buf, 2636 + 43 * 4, period, 960, origin)
    put(buf, 4316, 0xD4E00000, 0, 235216896, 111113216, n, n, 0, 0)
    put(buf, 4452, 0x53555331, *([n] * 6), 3, 1, 0, 2, 2, 1, 0, lines, 0)
    for i in range(n):
        edge = origin + round(i * lines * 980 / 3)
        end = edge + 26785 * 48
        m = origin + (100 + 60 * i) * 48000
        j = m + 55 * 48000
        close = origin + (350 + 125 * i) * 48000
        if i < 26:
            put(
                buf,
                124 + 80 * i,
                m,
                j,
                55 * 48000,
                1,
                j,
                j + 54 * 48000,
                54 * 48000,
                0,
                5 * 48000,
                100 * 48000,
                5 * 48000,
                0,
                5_000_000,
                1,
                i % 2,
                1,
                0x200,
            )
        for col, val in enumerate([edge, end, 5_000_000, close]):
            put(buf, 4548 + col * 384 + i * 4, val)
    put(buf, 4516, end + 30, end + 40, 1, 1, 0, 0, origin + 230 * 48000, close)
    put(buf, 3428, edge + 96_000, end + 20, end + 30, 1, n, 1, 0x100B3EA7, n - 1)
    put(buf, 3172 + 4 * 4, n, 0)
    put(buf, 3428 + 10 * 4, 0x88)
    put(buf, 3252, j + 54 * 48000 + 100)
    struct.pack_into('<QQ', buf, 80, origin + 90 * 48000, close + 2 * 48000)
    return buf


PAIR = 3172 + 11 * 32
WINDOWS = PAIR + 32


def paired_fixture(count=2, rc=0x100, valid=3):
    # Wrap the low timer word between the first submission and release.
    origin = 2**32 - 260 * 48000
    tick = lambda ms: origin + ms * 48000
    buf = fixture(R08, 4898, 6, origin)
    put(buf, 3172 + 4 * 4, 2, 0)
    put(buf, 3172 + 10 * 4, tick(220), 4)
    put(buf, PAIR, count, tick(209), tick(336), tick(350), rc, 1, tick(220) if count else 0, valid)
    put(buf, 2636 + 40 * 4, 912_000, 1)
    return buf


def window_fixture(restores=2, minimum=2, valid=3, build=R09):
    buf = paired_fixture(count=3, valid=valid)
    put(buf, 8, build)
    # First grant at t=209 ms, end of second window at t=456 ms.
    put(buf, PAIR + 8, (456 - 260) * 48000, (470 - 260) * 48000)
    put(buf, WINDOWS, 2, 2, restores, 147 * 48000, 207 * 48000, 2, 71 * 48000, minimum)
    return buf


class BurstTelemetryTest(unittest.TestCase):
    def test_full_latest_first(self):
        from research.high_speed_burst.series import audit

        for build, lines, n in (
            (0x27010220, 7348, 100),
            (0x27010230, 4898, 46),
            (0x27010330, 4898, 46),
            (0x27010320, 7348, 100),
            (0x27010420, 7348, 100),
            (0x27010520, 7348, 100),
            (0x27010430, 4898, 54),
            (0x27010530, 4898, 54),
        ):
            reserve = build in (0x27010320, 0x27010420, 0x27010520)
            buf = bytearray(6216)
            origin = 0xFFF00000
            put(buf, 0, 0x31423343, 29, build, 3, n, n)
            put(buf, 112, n * 5000000, 852)
            put(buf, 2736, 490, 490, lines, lines)
            put(buf, 2760, n, n)
            put(buf, 2808, round(lines * 980 / 3), 960, origin)
            put(buf, 4316, 0xD4E00000, 0, 70 * 3459072, 111113216, n, n, 0, 0)
            put(buf, 4452, 0x53555331, *([n] * 6), 3, 1, 0, 23, 4, 2, 0, lines, 0)
            if reserve:
                put(buf, 4320, 16, 367392768, 360000000)
                put(buf, 4492, 19)
            if build in (0x27010430, 0x27010530):
                put(buf, 4492, 25)
            first = origin + 300000000
            for i in range(n):
                edge = origin + round(i * lines * 980 / 3)
                end = edge + 26785 * 48
                for k, val in enumerate((edge, end, 5000000, first + (n - i) * 4800000)):
                    put(buf, 4548 + (k * 104 + i) * 4, val)
            put(buf, 4516, end + 30, end + 40, 1, 1, 0, 0, first, first + n * 4800000)
            put(buf, 6212, zlib.crc32(buf[:-4]))
            result = summarize(buf)
            self.assertEqual(result['reserve_frames'], 16 if reserve else 0)
            if build in (0x27010430, 0x27010530):
                self.assertEqual(result['max_raw'], 25)
                invalid = bytearray(buf)
                put(invalid, 4492, 26)
                put(invalid, 6212, zlib.crc32(invalid[:-4]))
                with self.assertRaises(ValueError):
                    summarize(invalid)
            if reserve:
                for offset, value in ((4492, 20), (4320, n + 1), (4324, 70 * 3459072)):
                    invalid = bytearray(buf)
                    put(invalid, offset, value)
                    put(invalid, 6212, zlib.crc32(invalid[:-4]))
                    with self.assertRaises(ValueError):
                        summarize(invalid)
            self.assertEqual(result['close_order'], list(reversed(range(n))))
            self.assertEqual(result['last_close_ms'], result['close_ms'][0])
            self.assertEqual(jpeg_name(852, 99, build), 'J0099.JPG')
            with tempfile.TemporaryDirectory() as tmp:
                log = Path(tmp) / 'B852' / 'C3B.BIN'
                log.parent.mkdir()
                log.write_bytes(buf)
                self.assertEqual(audit([log], Path(tmp) / 'audit')['frames'], n)
            put(buf, 16, n + 1)
            put(buf, 6212, zlib.crc32(buf[:-4]))
            with self.assertRaises(ValueError):
                summarize(buf)

    def test_names_and_jpeg_evidence(self):
        self.assertEqual(jpeg_name(0, 95, DUAL20), 'B000/J0095.JPG')
        self.assertEqual(jpeg_name(99, 45, DUAL30), 'B099/J0045.JPG')
        self.assertEqual(jpeg_name(15, 41), 'JF_0041.JPG')
        self.assertEqual(jpeg_name(35, 95), 'JZ_0095.JPG')
        self.assertEqual(jpeg_name(36, 0), 'J36000.JPG')
        self.assertEqual(jpeg_name(99, 95), 'J99095.JPG')
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Optional JPEG checks need Pillow')
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            first = folder / jpeg_name(15, 0)
            second = folder / jpeg_name(15, 1)
            with Image.new('RGB', (5568, 3712)) as frame:
                frame.save(first)
            data = first.read_bytes()
            sizes = [len(data)] * 2
            record = dict(batch=15, sizes=sizes)
            second.write_bytes(data)
            self.assertEqual(verify_jpegs(record, folder)['byte_identical_pairs'], [[first.name, second.name]])
            first.write_bytes(data[:-1])
            with self.assertRaisesRegex(ValueError, 'length'):
                verify_jpegs(record, folder)
            first.write_bytes(data[:-1] + b'\0')
            with self.assertRaisesRegex(ValueError, 'markers'):
                verify_jpegs(record, folder)

    def test_build_cadence_and_timer_wrap(self):
        for build, lines in VERSIONS:
            with self.subTest(build=build):
                result = summarize(seal(fixture(build, lines)))
                self.assertAlmostEqual(result['fps'], 48_000_000 / round(lines * 980 / 3))
                self.assertEqual(result['last_close_ms'], 475)
                self.assertAlmostEqual(result['drain_ms'], 475 - result['span_ms'])
                self.assertEqual(result['sd_ms'], [110, 110])
                self.assertEqual(result['mipu_start_ms'], [100, 160])
                self.assertAlmostEqual(result['sd_mb_s'], 10 / 0.387)
                self.assertEqual(result['mipu_median_ms'], 55)
                self.assertEqual(result['jpeg_after_first_median_ms'], 54)

    def test_profiles_end_at_26(self):
        result = summarize(seal(fixture(n=42)))
        self.assertEqual(result['frames'], 42)
        self.assertEqual(result['detail_count'], 26)
        self.assertEqual(len(result['sizes']), 42)
        self.assertEqual(len(result['mipu_ms']), 26)

    def test_c30_target_limit(self):
        for build, limit in (
            (0x26122930, 20),
            (0x26122931, 20),
            (R03, 40),
            (R04, 40),
            (R05, 40),
            (R06, 40),
            (R07, 46),
            (R08, 46),
            (R09, 46),
            (R10, 46),
            (DUAL30, 46),
        ):
            with self.subTest(build=build):
                buf = fixture(build, 4898, n=limit)
                self.assertEqual(summarize(seal(buf))['target'], limit)
                put(buf, 16, limit + 1)
                with self.assertRaisesRegex(ValueError, 'C30 target'):
                    summarize(seal(buf))

    def test_r08_paired_window_and_timer_wrap(self):
        buf = paired_fixture()
        r = summarize(seal(buf))
        self.assertEqual((r['tail_frames'], r['q1_frames'], r['paired_frames'], r['single_tail_frames']), (4, 4, 2, 2))
        self.assertEqual((r['tail_first_ms'], r['paired_grant_ms'], r['paired_first_ms']), (220, 209, 220))
        self.assertGreater(r['paired_first_tick'], r['paired_release_tick'])
        self.assertEqual((r['paired_grant_to_release_ms'], r['paired_first_to_release_ms']), (127, 116))
        self.assertEqual((r['paired_release_ms'], r['paired_restored_ms'], r['paired_restore_ms']), (336, 350, 14))
        self.assertEqual((r['paired_restore_rc'], r['paired_evf_frames'], r['paired_fallbacks']), (0x100, 3, 1))
        self.assertIs(r['paired_restored'], True)
        put(buf, 8, R07)
        # Earlier builds used cross[11] for unrelated display observations.
        self.assertNotIn('paired_frames', summarize(seal(buf)))

    def test_r08_no_grant_or_zero_retired(self):
        buf = fixture(R08, 4898, 6)
        for fallback in (0, 1):
            put(buf, PAIR + 20, fallback)
            r = summarize(seal(buf))
            self.assertFalse(r['paired_granted'])
            self.assertIsNone(r['paired_restored'])
            self.assertEqual((r['paired_frames'], r['paired_fallbacks']), (0, fallback))
        buf = paired_fixture(count=0)
        r = summarize(seal(buf))
        self.assertTrue(r['paired_granted'] and r['paired_restored'])
        self.assertIsNone(r['paired_first_to_release_ms'])
        put(buf, PAIR + 4, 0, 0)
        r = summarize(seal(buf))
        self.assertFalse(r['paired_granted'])
        self.assertIs(r['paired_restored'], True)
        self.assertIsNone(r['paired_restore_ms'])

    def test_r08_bad_restoration_remains_measurable(self):
        for rc, valid in ((0x100, 1), (0x101, 4), (0, 0)):
            r = summarize(seal(paired_fixture(rc=rc, valid=valid)))
            self.assertIs(r['paired_restored'], False)
            self.assertTrue(r['evf_recfg_done'])

    def test_r08_rejects_inconsistent_pairing(self):
        for word, value in ((0, 5), (1, 0), (6, 0), (2, 95 * 48000), (3, 70 * 48000)):
            buf = paired_fixture()
            put(buf, PAIR + word * 4, value)
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, '(?i)paired'):
                summarize(seal(buf))

    def test_r09_windows_are_not_one_long_loan(self):
        buf = window_fixture()
        r = summarize(seal(buf))
        self.assertEqual((r['paired_stops'], r['paired_grants'], r['paired_restores']), (2, 2, 2))
        self.assertEqual((r['paired_frames'], r['single_tail_frames'], r['paired_max_window_frames']), (3, 1, 2))
        self.assertEqual((r['paired_max_window_ms'], r['paired_total_window_ms']), (147, 207))
        self.assertEqual((r['paired_grant_to_release_ms'], r['paired_between_windows_ms']), (247, 40))
        self.assertEqual((r['paired_restore_ms'], r['paired_restore_wait_ms']), (14, 71))
        self.assertEqual((r['paired_min_evf_frames'], r['paired_evf_frames']), (2, 3))
        self.assertTrue(r['paired_restored'])
        put(buf, 8, R08)
        self.assertNotIn('paired_stops', summarize(seal(buf)))

    def test_r09_no_grant_cancelled_or_stopped(self):
        buf = fixture(R09, 4898, 6)
        self.assertIsNone(summarize(seal(buf))['paired_restored'])
        buf = paired_fixture(count=0)
        put(buf, 8, R09)
        put(buf, PAIR + 4, 0, 0)
        put(buf, WINDOWS, 1, 0, 1, 0, 0, 0, 80 * 48000, 3)
        r = summarize(seal(buf))
        self.assertTrue(r['paired_restored'])
        self.assertFalse(r['paired_granted'])
        self.assertIsNone(r['paired_between_windows_ms'])
        put(buf, WINDOWS + 8, 0)
        self.assertFalse(summarize(seal(buf))['paired_restored'])
        buf = paired_fixture(count=0)
        put(buf, 8, R09)
        put(buf, WINDOWS, 1, 1, 1, 127 * 48000, 127 * 48000, 0, 80 * 48000, 3)
        r = summarize(seal(buf))
        self.assertTrue(r['paired_restored'])
        self.assertEqual((r['paired_frames'], r['paired_between_windows_ms']), (0, 0))

    def test_r09_insufficient_restarts_are_measurable(self):
        for kw in (dict(restores=1), dict(valid=1), dict(minimum=1), dict(minimum=4)):
            with self.subTest(kw=kw):
                self.assertIs(summarize(seal(window_fixture(**kw)))['paired_restored'], False)

    def test_r09_bad_window_records(self):
        for i, value in ((0, 1), (1, 0), (2, 3), (3, 208 * 48000), (4, 248 * 48000), (5, 1), (5, 4)):
            buf = window_fixture()
            put(buf, WINDOWS + 4 * i, value)
            with self.subTest(i=i, value=value), self.assertRaisesRegex(ValueError, '(?i)paired'):
                summarize(seal(buf))

    def test_r09_five_frame_window_limit(self):
        buf = fixture(R09, 4898, 16, 0)
        put(buf, 3172 + 4 * 4, 9, 0)
        put(buf, 3172 + 10 * 4, 640 * 48000, 7)
        put(buf, PAIR, 5, 635 * 48000, 940 * 48000, 955 * 48000, 0x100, 2, 640 * 48000, 2)
        put(buf, WINDOWS, 1, 1, 1, 305 * 48000, 305 * 48000, 5, 14 * 48000, 2)
        self.assertTrue(summarize(seal(buf))['paired_restored'])
        put(buf, PAIR, 6)
        put(buf, PAIR + 20, 1)
        put(buf, WINDOWS + 20, 6)
        with self.assertRaisesRegex(ValueError, 'frames per window'):
            summarize(seal(buf))

    def test_r10_inflight_completion_can_exceed_175ms(self):
        buf = window_fixture(build=R10)
        put(buf, WINDOWS + 12, 180 * 48000, 238 * 48000)
        r = summarize(seal(buf))
        self.assertEqual((r['paired_max_window_ms'], r['paired_window_frame_limit']), (180, 2))
        self.assertIs(r['paired_restored'], True)
        put(buf, WINDOWS + 20, 3)
        with self.assertRaisesRegex(ValueError, 'frames per window'):
            summarize(seal(buf))
        put(buf, 8, R09)
        self.assertEqual(summarize(seal(buf))['paired_window_frame_limit'], 5)

    def test_r07_pressure_stop(self):
        buf = fixture(R07, 4898, n=43)
        put(buf, 4452 + 8 * 4, 2)
        put(buf, 2636 + 40 * 4, 912_000, 1)
        r = summarize(seal(buf))
        self.assertEqual((r['frames'], r['target'], r['io_frames'], r['stop_reason']), (43, 46, 43, 2))
        self.assertIs(r['new_photo'], False)
        self.assertIs(r['evf_recfg_done'], True)
        put(buf, 3172 + 32 + 24, 1)
        self.assertIs(summarize(seal(buf))['new_photo'], True)

    def test_r04_full_burst_and_incomplete_handoff(self):
        buf = fixture(R04, 4898, n=40)
        self.assertEqual(summarize(seal(buf))['frames'], 40)
        # C3B009 had 40 edges but only 21 published files. Never call it complete.
        put(buf, 12, 30, 40, 21)
        put(buf, 108, 0x29020101)
        with self.assertRaisesRegex(ValueError, 'ST_SAVED'):
            summarize(seal(buf))

    def test_r05_reconfiguration_is_independent_of_capture(self):
        buf = fixture(R05, 4898, n=40)
        result = summarize(seal(buf))
        self.assertEqual((result['frames'], result['io_frames']), (40, 40))
        self.assertIs(result['evf_recfg_done'], False)
        put(buf, 2636 + 40 * 4, 564_000, 1)
        put(buf, 26 * 4, 0x02010100)
        result = summarize(seal(buf))
        self.assertIs(result['evf_recfg_done'], True)
        self.assertEqual(result['evf_recfg_wait_ticks'], 564_000)
        self.assertEqual(result['evf_recfg_wait_ms'], 11.75)
        self.assertEqual(result['hook_d_recfg_ret'], 0x02010100)
        put(buf, 2636 + 41 * 4, 2)
        self.assertIs(summarize(seal(buf))['evf_recfg_done'], False)
        put(buf, 8, R04)
        result = summarize(seal(buf))
        for field in ('evf_recfg_done', 'evf_recfg_wait_ticks', 'evf_recfg_wait_ms', 'hook_d_recfg_ret'):
            self.assertIsNone(result[field])

    def test_r06_complete_and_early_release(self):
        for n in (6, 29, 40):
            with self.subTest(n=n):
                buf = fixture(R06, 4898, n)
                self.assertIs(summarize(seal(buf))['evf_recfg_done'], False)
                put(buf, 2636 + 40 * 4, 912_000, 1)
                put(buf, 26 * 4, 0x140100)
                r = summarize(seal(buf))
                self.assertEqual((r['frames'], r['target'], r['io_frames']), (n, 40, n))
                self.assertIs(r['evf_recfg_done'], True)
                self.assertEqual((r['evf_recfg_wait_ms'], r['hook_d_recfg_ret']), (19, 0x140100))
                put(buf, 4452 + 20, n - 1)
                with self.assertRaisesRegex(ValueError, 'Incomplete'):
                    summarize(seal(buf))

    def test_r03_io_beyond_profile_window(self):
        buf = fixture(R03, 4898, n=40)
        r = summarize(seal(buf))
        self.assertEqual((r['frames'], r['target'], r['io_frames'], r['detail_count']), (40, 40, 40, 26))
        self.assertAlmostEqual(r['write_mb_s'], 50)
        self.assertAlmostEqual(r['active_io_mb_s'], 50 / 1.1)
        self.assertAlmostEqual(r['io_gap_ms'], 595)
        for offset, value in ((16, 41), (3272, 26 * 100 * 48000), (3280, 0), (124 + 56, 1)):
            malformed = bytearray(buf)
            put(malformed, offset, value)
            with self.assertRaises(ValueError):
                summarize(seal(malformed))

    def test_r03_schedule_and_overlap(self):
        buf = fixture(R03, 4898, n=6)
        origin = 0xFFF00000
        put(buf, 3172 + 4 * 4, 2, 0)
        put(buf, 3172 + 10 * 4, origin + 220 * 48000, 4)
        r = summarize(seal(buf))
        self.assertEqual(r['profiled_q1_overlap_ms'], [49.0] * 3)
        put(buf, 3280, 1)
        with self.assertRaisesRegex(ValueError, 'Serial Q1'):
            summarize(seal(buf))

    def test_ack_guard_is_strict_for_both_periods(self):
        for build, lines in VERSIONS:
            with self.subTest(build=build):
                buf = fixture(build, lines)
                edge = struct.unpack_from('<I', buf, 4552)[0]
                deadline = round(lines * 980 / 3) - 960
                put(buf, 4520, edge + deadline - 1)
                result = summarize(seal(buf))
                self.assertEqual(result['ack_margin_ms'], 1 / 48000)
                self.assertEqual(result['ack_after_last_ms'], (deadline - 1) / 48000)
                for offset in [deadline, deadline + 1]:
                    put(buf, 4520, edge + offset)
                    with self.assertRaisesRegex(ValueError, 'ACK'):
                        summarize(seal(buf))

    def test_crc_and_truncation(self):
        valid = seal(fixture())
        for broken in [b'', valid[:-4], valid + b'x', valid[:10] + b'?' + valid[11:]]:
            with self.assertRaises(ValueError):
                summarize(broken)

    def test_reject_inconsistent_evidence_even_with_valid_crc(self):
        for offset, value in [
            (8, 0x26122930),  # wrong timing for this build
            (12, 1),  # unfinished
            (20, 0),
            (20, 1),
            (20, 97),
            (108, 1),  # error detail
            (2636, 1),  # checkpoint
            (4316 + 28, 1),  # quarantine
            (4452 + 20, 1),  # missing JPEG
            (4452 + 36, 1),  # controller error
            (4516 + 12, 0),  # resources not returned
            (4548 + 4, 0),  # bad edge
            (4548 + 2 * 384 + 4, 600),  # total mismatch
            (4548 + 3 * 384 + 4, 0),  # missing close
            (3428, 0),  # OFF out of order
            (3428 + 10 * 4, 0x8A),  # ACK error status
            (124 + 64, 0x10200),  # guard modified
        ]:
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                buf = fixture()
                put(buf, offset, value)
                summarize(seal(buf))

    def test_late_edge_needs_confirmation(self):
        buf = fixture()
        edge = struct.unpack_from('<I', buf, 4552)[0]
        end = struct.unpack_from('<I', buf, 4552 + 384)[0]
        put(buf, 4552, edge + 1440)
        with self.assertRaises(ValueError):
            summarize(seal(buf))
        put(buf, 3172 + 14 * 32, 1, 1)
        put(buf, 3172 + 15 * 32, 1, edge, edge + 1440, edge - 4000, edge + 60000, end - 2400347, end, 1)
        self.assertEqual(summarize(seal(buf))['confirmed_late'], 1)


if __name__ == '__main__':
    unittest.main()
