# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline tests for tools/ptp_remote_client.py (no camera required)."""

import binascii
import struct
import sys
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from z30_extensions.features.card import debug_ptp as px
from z30_extensions.features.research import ptp_remote as pr
import ptp_remote_client as rc


class FakePtpClient:
    """In-memory mock of the Z30 resident debug_ptp (0x9FF1..0x9FF9) + 0x9FFC protocol."""

    def __init__(self, *, canvas_ptr=0xC4000000, wl_log=b'WL.PATCH S=01 B=D0010000 V=0205 R=6926A9DF\n'):
        self.name = 'FakeZ30'
        self.canvas_ptr = canvas_ptr
        self.canvas = bytes([(i * 13) & 0xFF for i in range(rc.UI_CANVAS_BYTES)])
        self.wl_log = wl_log
        self.mem = {
            rc.UI_CANVAS_PTR_ADDR: struct.pack('<I', canvas_ptr),
            rc.INPUT_RING_IDX_ADDR: bytes([3, 2, 0, 0]),
        }
        slot = bytearray(0x64)
        struct.pack_into('<I', slot, 0x00, 0xC1818814)
        struct.pack_into('<5I', slot, 0x04, 0x200, 0x200, 0, 0, 0)
        struct.pack_into('<5I', slot, 0x18, 0x1, 0x0, 0x1, 0x1, 0x0)
        struct.pack_into('<4I', slot, 0x54, 1, 0, 0, 0)
        self.mem[rc.INPUT_RING_ADDR + 2 * rc.INPUT_RING_STRIDE] = bytes(slot)

        self.uploads = {}
        self.in_flight = None
        self.aborted = 0
        self.closed = 0
        self.fail_chunk_at = None
        self.raise_on_chunk_at = None
        self.raise_exc_cls = OSError
        self.loaded = False
        self.playback_planes = None
        self.graphics = {}
        self.load_patch_calls = 0
        self.load_patch_status = 1
        self.remote_calls = []
        self.remote_result = pr.RESULT_APPLIED
        self.remote_synth_override = None
        self.lv_require_remote_mode = False
        self.lv_remote_mode_supported = True
        self.lv_remote_mode_flag = 0
        self.lv_remote_mode_calls = []
        self.lv_started = False
        self.lv_start_calls = 0
        self.lv_end_calls = 0
        self.lv_in_menu = False
        self.lv_jpeg = b'\xff\xd8\xff\xe0FAKEJPEG\xff\xd9'
        self.touch_calls = []
        self.touch_supported = True
        self.reboot_calls = []
        self.reboot_supported = True
        self.capture_calls = []
        self.record_calls = []
        self.selector = 0
        self.application = self.control = 0
        self.deleted = []
        self.media_objects = {
            0x20000001: ('DSC_0001.JPG', b'\xff\xd8\xff\xe0PHOTO1\xff\xd9'),
            0x20000002: ('DSC_0002.MOV', b'\x00\x00\x00\x18ftypqt  MOVIE2'),
        }

    def close(self):
        self.closed += 1

    def no_data(self, opcode, params=()):
        if opcode == rc.OP_CONTROL_MODE:
            self.control = params[0]
            return px.OK
        if opcode == rc.OP_APPLICATION_MODE:
            self.application = params[0]
            return px.OK
        if opcode == rc.OP_DELETE_OBJECT:
            handle, fmt = params
            if fmt or handle not in self.media_objects:
                return px.INVALID_PARAMETER
            self.deleted.append(handle)
            del self.media_objects[handle]
            return px.OK
        if opcode == px.OP_BEGIN:
            target_id, total_size, expected_crc = params
            self.in_flight = {'target_id': target_id, 'total': total_size, 'crc': expected_crc, 'buf': bytearray()}
            return px.OK
        if opcode == px.OP_COMMIT:
            assert self.in_flight is not None
            data = bytes(self.in_flight['buf'])
            if len(data) != self.in_flight['total']:
                return px.GENERAL_ERROR
            if (binascii.crc32(data) & 0xFFFFFFFF) != self.in_flight['crc']:
                return px.GENERAL_ERROR
            self.uploads[self.in_flight['target_id']] = data
            self.in_flight = None
            return px.OK
        if opcode == px.OP_ABORT:
            self.in_flight = None
            self.aborted += 1
            return px.OK
        if opcode == pr.OP_SET_REMOTE_MODE:
            if not self.lv_remote_mode_supported:
                return 0x2005
            (mode,) = params
            self.lv_remote_mode_calls.append(mode)
            self.lv_remote_mode_flag = 1 if mode in (1, 2) else 0
            return px.OK
        if opcode == rc.OP_START_LIVEVIEW:
            self.lv_start_calls += 1
            if self.lv_require_remote_mode and not self.lv_remote_mode_flag:
                return rc.PTP_ACCESS_DENIED
            self.lv_started = True
            return px.OK
        if opcode == rc.OP_END_LIVEVIEW:
            self.lv_end_calls += 1
            self.lv_started = False
            return px.OK
        if opcode == pr.OP_SOFT_REBOOT:
            if not self.reboot_supported:
                return 0x2005
            (delay_sec,) = params
            self.reboot_calls.append(delay_sec)
            return px.OK
        if opcode in (rc.OP_CAPTURE_MEDIA, rc.OP_AF_AND_CAPTURE_MEDIA):
            if self.lv_require_remote_mode and not self.lv_remote_mode_flag:
                return rc.PTP_ACCESS_DENIED
            self.capture_calls.append((opcode, params))
            return px.OK
        if opcode in (rc.OP_START_MOVIE_REC, rc.OP_END_MOVIE_REC):
            if self.lv_require_remote_mode and not self.lv_remote_mode_flag:
                return rc.PTP_ACCESS_DENIED
            self.record_calls.append(opcode)
            return px.OK
        return px.INVALID_PARAMETER

    def write_data(self, opcode, params, payload):
        if opcode == rc.OP_SET_PROPERTY and self.control and params == (rc.PROP_SELECTOR,):
            self.selector = payload[0]
            return px.OK
        if opcode != px.OP_CHUNK or self.in_flight is None:
            return px.GENERAL_ERROR
        (offset,) = params
        if offset != len(self.in_flight['buf']):
            return px.INVALID_PARAMETER
        if self.raise_on_chunk_at is not None and offset == self.raise_on_chunk_at:
            raise self.raise_exc_cls('USB pipe disconnected')
        if self.fail_chunk_at is not None and offset == self.fail_chunk_at:
            return px.GENERAL_ERROR
        self.in_flight['buf'].extend(payload)
        return px.OK

    def read_data(self, opcode, params=()):
        if opcode == rc.OP_GET_PROPERTY:
            if params == (rc.PROP_SELECTOR,):
                return px.OK, bytes([self.selector])
            if params == (rc.PROP_RECORD_PROHIBIT,):
                return px.OK, struct.pack('<I', (0 if self.application else 0x4000) | (0 if self.selector else 0x2000))
        if opcode == px.OP_READMEM:
            addr, length = params
            if addr in self.mem and len(self.mem[addr]) >= length:
                return px.OK, self.mem[addr][:length]
            if self.canvas_ptr <= addr < self.canvas_ptr + len(self.canvas):
                off = addr - self.canvas_ptr
                return px.OK, self.canvas[off : off + length]
            return px.INVALID_PARAMETER, b''
        if opcode == px.OP_READ:
            file_id, offset, max_len = params
            if file_id != 0:
                return px.INVALID_PARAMETER, b''
            return px.OK, self.wl_log[offset : offset + max_len]
        if opcode == 0x1007:
            if params == (0xFFFFFFFF, 0, 0):
                handles = sorted(self.media_objects)
                return px.OK, struct.pack(f'<I{len(handles)}I', len(handles), *handles)
            return px.OK, bytes(4)
        if opcode == 0x1008:
            (handle,) = params
            if handle not in self.media_objects:
                return 0x2009, b''
            fname, blob = self.media_objects[handle]
            name_u16 = (fname + '\0').encode('utf-16le')
            info = bytes(8) + struct.pack('<I', len(blob)) + bytes(40) + bytes([len(fname) + 1]) + name_u16
            return px.OK, info
        if opcode == 0x1009:
            (handle,) = params
            if handle not in self.media_objects:
                return px.INVALID_PARAMETER, b''
            return px.OK, self.media_objects[handle][1]
        if opcode == rc.OP_GET_THUMB:
            (handle,) = params
            if handle not in self.media_objects:
                return px.INVALID_PARAMETER, b''
            return px.OK, self.lv_jpeg
        if opcode == 0x101B:
            handle, offset, max_len = params
            if handle not in self.media_objects:
                return px.INVALID_PARAMETER, b''
            return px.OK, self.media_objects[handle][1][offset : offset + max_len]
        if opcode == rc.OP_GET_LIVEVIEW_IMAGE:
            if not self.lv_started or self.lv_in_menu:
                return rc.PTP_NOT_IN_LIVEVIEW, b''
            return px.OK, (b'\x00' * 0x180) + self.lv_jpeg
        if opcode == rc.ui.OP:
            if self.loaded and params and params[0] in self.graphics:
                return px.OK, self.graphics[params[0]]
            if self.loaded and params == (rc.ui.PLAYBACK,) and self.playback_planes is not None:
                return px.OK, self.playback_planes
            return (px.OK, self.canvas) if self.loaded else (0x2005, b'')
        if opcode == px.OP_LOADPAT:
            self.loaded = self.load_patch_status == 1
            self.load_patch_calls += 1
            return px.OK, struct.pack('<5I', self.load_patch_status, 0xD0020000, 0x1200, 0, 0)
        if opcode == pr.OP_REMOTE_INPUT:
            if params == (0, 0):
                return px.OK, struct.pack('<2I', pr.REMOTE_MAGIC, pr.REMOTE_ABI)
            seq, action_id = params
            self.remote_calls.append((seq, action_id))
            if self.remote_synth_override is not None:
                synth = self.remote_synth_override
            else:
                kind = pr.ACTIONS[action_id - 1][1]
                synth = 3 if kind == pr.KIND_BUTTON else 1
            return px.OK, struct.pack('<2I', self.remote_result, synth)
        if opcode == pr.OP_REMOTE_TOUCH:
            if not self.touch_supported:
                return 0x2005, b''
            seq, packed_xy, contact = params
            x, y = packed_xy & 0xFFFF, (packed_xy >> 16) & 0xFFFF
            self.touch_calls.append((seq, x, y, contact))
            return px.OK, struct.pack('<2I', pr.RESULT_APPLIED, 1)
        return px.INVALID_PARAMETER, b''


class TestPngEncoder(unittest.TestCase):
    def test_encode_small_rgba(self):
        rgba = bytes([255, 0, 0, 255, 0, 255, 0, 128])
        png = rc.encode_rgba_png(rgba, width=2, height=1)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        pos = 8
        chunks = {}
        while pos < len(png):
            length, tag = struct.unpack_from('>I4s', png, pos)
            data = png[pos + 8 : pos + 8 + length]
            (crc,) = struct.unpack_from('>I', png, pos + 8 + length)
            self.assertEqual(crc, binascii.crc32(tag + data) & 0xFFFFFFFF)
            chunks[tag] = data
            pos += 12 + length
        self.assertEqual(struct.unpack('>IIBBBBB', chunks[b'IHDR']), (2, 1, 8, 6, 0, 0, 0))
        self.assertEqual(zlib.decompress(chunks[b'IDAT']), b'\x00' + rgba)
        self.assertIn(b'IEND', chunks)


class TestRemoteSession(unittest.TestCase):
    def test_independent_sequences_and_nonzero_wrap(self):
        fake = FakePtpClient()
        with (
            patch.object(rc.time, 'time', return_value=12345),
            patch.object(rc.secrets, 'randbelow', side_effect=[0xFFFFFFFE, 99]),
        ):
            a = rc.RemoteSession(client=fake)
            b = rc.RemoteSession(client=fake)
        self.assertEqual(a.send_remote_action('up')['seq'], 0xFFFFFFFF)
        self.assertEqual(b.send_remote_action('down')['seq'], 100)
        self.assertEqual(a.send_remote_action('up')['seq'], 1)

    def test_standalone_shots_are_read_only_and_reject_short_frames(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        self.assertEqual(sess.capture_screen_png(probe_fast=True)[1], fake.canvas_ptr)
        fake.loaded = True
        with tempfile.TemporaryDirectory() as tmp:
            result = rc.run_script(sess, f'shot:{tmp}/probe.png')
            self.assertIsNone(result[0]['canvas_ptr'])
        fake.canvas = b'bad'
        with self.assertRaisesRegex(RuntimeError, 'UI frame'):
            sess.capture_screen_png(probe_fast=True)
        self.assertEqual(fake.load_patch_calls, 0)
        self.assertFalse(fake.uploads)
        self.assertFalse(fake.remote_calls)

    def test_capture_screen_and_reject_bad_ptr(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        png, ptr = sess.capture_screen_png()
        self.assertEqual(ptr, 0xC4000000)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))

        fake.mem[rc.UI_CANVAS_PTR_ADDR] = struct.pack('<I', 0x00001000)
        with self.assertRaises(RuntimeError):
            sess.capture_screen_png()

    def test_read_log_and_input_ring(self):
        fake = FakePtpClient(wl_log=b'line1\nline2\n')
        sess = rc.RemoteSession(client=fake)
        self.assertEqual(sess.read_wl_log(), 'line1\nline2\n')
        idx, slot = sess.read_latest_input()
        self.assertEqual(idx, 2)
        self.assertEqual(slot['source'], 0xC1818814)
        self.assertEqual(slot['groups'][0]['down'], 0x200)
        self.assertEqual(slot['groups'][1]['pressed'], 0x1)
        self.assertEqual(slot['dials'], [1, 0, 0, 0])
        diff = rc.format_input_diff(None, slot)
        self.assertIn('g1(down=0x00000001', diff)
        self.assertIn('dials=[0x00000001', diff)

    def test_load_patch_failure_raises_and_stops_enable(self):
        fake = FakePtpClient()
        fake.load_patch_status = 0x0D
        sess = rc.RemoteSession(client=fake, chunk_size=1024)
        with self.assertRaisesRegex(RuntimeError, '0x0d'):
            sess.load_test_patch()

        sess.prepared_test_pat = True
        with self.assertRaisesRegex(RuntimeError, '0x0d'):
            sess.enable_remote()

    def test_media_size_mismatch(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        for size, parts in [(9, [b'abc']), (2, [b'abc']), (5_000_000, [b'abc', b''])]:
            with self.subTest(size=size):
                fake.read_data = lambda op, args: (px.OK, parts.pop(0))
                with self.assertRaises(RuntimeError):
                    sess._download_object_unlocked(1, size)

    def test_old_bundle_rejected_without_reloading_or_injecting(self):
        fake = FakePtpClient()
        fake.loaded = True
        read = fake.read_data
        sess = rc.RemoteSession(client=fake)
        sess.enable_remote()
        for response in [(px.INVALID_PARAMETER, b''), (px.OK, struct.pack('<2I', pr.REMOTE_MAGIC, 99))]:

            def legacy(op, args=()):
                if op == pr.OP_REMOTE_INPUT and args == (0, 0):
                    return response
                return read(op, args)

            fake.read_data = legacy
            for call in (
                sess.enable_remote,
                lambda: sess.send_remote_action('disp'),
                lambda: sess.send_touch_tap(1, 1),
                sess.soft_reboot,
            ):
                with self.assertRaisesRegex(RuntimeError, 'TEST.PAT'):
                    call()
            self.assertIsNone(sess.capture_screen_png(probe_fast=True)[1])
        self.assertEqual(fake.load_patch_calls, 0)
        self.assertFalse(fake.remote_calls or fake.touch_calls or fake.reboot_calls)

    def test_remote_action_incomplete_and_duplicate_handling(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)

        # Complete button (synth_bits=3) succeeds
        res = sess.send_remote_action('right')
        self.assertEqual(res['synth_bits'], 3)
        self.assertFalse(res['duplicate'])

        # Partial button (synth_bits=1: press without release) must fail
        fake.remote_synth_override = 1
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            sess.send_remote_action('ok')

        # Unexecuted button (synth_bits=0) must fail
        fake.remote_synth_override = 0
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            sess.send_remote_action('left')

        # Dial with synth_bits=1 succeeds; synth_bits=0 fails
        fake.remote_synth_override = 1
        self.assertEqual(sess.send_remote_action('main_right')['synth_bits'], 1)
        fake.remote_synth_override = 0
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            sess.send_remote_action('main_left')

        # Duplicate seq returns duplicate=True and stops batch script
        fake.remote_synth_override = 0
        fake.remote_result = pr.RESULT_DUPLICATE
        dup = sess.send_remote_action('ok')
        self.assertTrue(dup['duplicate'])
        with self.assertRaisesRegex(RuntimeError, 'duplicate'):
            rc.run_script(sess, 'ok,right')
        self.assertEqual(fake.remote_calls[-1][1], pr.ACTION_IDS['ok'])

    def test_push_abort_and_transport_error_resets_session(self):
        fake = FakePtpClient()
        fake.fail_chunk_at = 1024
        sess = rc.RemoteSession(client=fake, chunk_size=1024)
        with self.assertRaises(RuntimeError):
            sess.push_bytes('wl-patch', b'A' * 2048)
        self.assertEqual(fake.aborted, 1)

        fake2 = FakePtpClient()
        fake2.raise_on_chunk_at = 1024
        sess2 = rc.RemoteSession(client=fake2, chunk_size=1024)
        with self.assertRaises(OSError):
            sess2.push_bytes('wl-patch', b'B' * 2048)
        self.assertEqual(fake2.aborted, 1)
        self.assertEqual(fake2.closed, 1)
        self.assertEqual(sess2.transport_name(), '未连接')

        # RuntimeError from transport mid-upload must also abort cleanly
        fake3 = FakePtpClient()
        fake3.raise_on_chunk_at = 1024
        fake3.raise_exc_cls = RuntimeError
        sess3 = rc.RemoteSession(client=fake3, chunk_size=1024)
        with self.assertRaises(RuntimeError):
            sess3.push_bytes('wl-patch', b'C' * 2048)
        self.assertEqual(fake3.aborted, 1)
        self.assertIsNone(fake3.in_flight)

        # Zero or negative chunk_size must be rejected before touching camera
        with self.assertRaises(ValueError):
            rc.RemoteSession(client=fake, chunk_size=0)
        with self.assertRaises(ValueError):
            rc.RemoteSession(client=fake, chunk_size=-512)

    def test_script_two_phase_validation_and_batch_execution(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)

        # Invalid step at the end must reject BEFORE executing step 1
        with self.assertRaises(ValueError):
            rc.run_script(sess, 'back,right,shutter')
        self.assertEqual(fake.remote_calls, [])

        with tempfile.TemporaryDirectory() as tmp:
            shot_path = Path(tmp) / 'step1.png'
            res = rc.run_script(sess, f'back,wait:0,shot:{shot_path},key:right,log')
            self.assertEqual(len(res), 5)
            self.assertEqual(res[0]['result']['action'], 'back')
            self.assertTrue(shot_path.is_file())
            self.assertTrue(shot_path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertEqual(res[3]['result']['action'], 'right')
            self.assertIn('WL.PATCH S=01', res[4]['text'])

    def test_visible_folder_missing_patch_cannot_be_trusted(self):
        fake = FakePtpClient()
        session = rc.RemoteSession(client=fake, prepared_test_pat=True)
        root = struct.pack('<II', 1, 42)
        folder = bytes(52) + bytes([4]) + 'Z30\0'.encode('utf-16le')
        with patch.object(fake, 'read_data', side_effect=[(px.OK, item) for item in (root, folder, bytes(4))]):
            with self.assertRaisesRegex(RuntimeError, '未找到') as caught:
                session._verify_card_patch_unlocked(0x6926A9DF)
        self.assertNotIsInstance(caught.exception, rc.PreparedCardRequired)

    def test_hidden_card_and_short_frame_do_not_trigger_load(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        with self.assertRaisesRegex(RuntimeError, 'TEST.PAT'):
            sess.enable_remote()
        fake.loaded = True
        fake.canvas = b'bad'
        with self.assertRaisesRegex(RuntimeError, 'UI frame'):
            sess.enable_remote()
        self.assertFalse(fake.uploads)
        self.assertEqual(fake.load_patch_calls, 0)
        self.assertFalse(fake.remote_calls)

    def test_concurrent_enable_remote_serializes_cleanly(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake, chunk_size=1024)
        sess.prepared_test_pat = True
        results = []
        errors = []

        def worker():
            try:
                results.append(sess.enable_remote())
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        # Second call returns cached ready state instead of reloading TEST.PAT twice
        self.assertEqual(fake.load_patch_calls, 1)
        self.assertEqual(sorted(r['already_enabled'] for r in results), [False, True])

        # A new session must probe the camera before loading.
        sess.close()
        sess._client = fake
        reloaded = sess.enable_remote()
        self.assertTrue(reloaded['already_enabled'])
        self.assertEqual(fake.load_patch_calls, 1)
        self.assertFalse(fake.uploads)
        self.assertEqual(sess.capture_screen_png(), (rc.encode_rgba_png(fake.canvas), None))
        fake.loaded = False
        self.assertEqual(sess.capture_screen_png()[1], fake.canvas_ptr)
        sess.enable_remote()
        self.assertEqual(fake.load_patch_calls, 2)

    def test_enable_remote_with_local_firmware_when_available(self):
        self.assertEqual(
            rc.parse_resident_id_from_log('WL.PATCH S=01 V=0205 R=6926A9DF F=00000000\n'),
            0x6926A9DF,
        )
        self.assertIsNone(rc.parse_resident_id_from_log('WL.PATCH S=01\n'))
        try:
            rc.find_stock_source()
        except FileNotFoundError:
            self.skipTest('Z_30_0120.bin not found in repo root or Z30_FIRMWARE')

        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake, chunk_size=1024)
        blob = pr.build_patch_bytes(rc.extract_eg(rc.find_stock_source().read_bytes()), 0x6926A9DF)
        read = fake.read_data

        def objects(op, params=()):
            if op == 0x1007:
                return px.OK, struct.pack('<II', 1, 1 if params[-1] == 0xFFFFFFFF else 2)
            if op == 0x1008:
                name = 'Z30' if params[0] == 1 else 'TEST.PAT'
                return px.OK, bytes(8) + struct.pack('<I', len(blob)) + bytes(40) + bytes([len(name) + 1]) + (
                    name + '\0'
                ).encode('utf-16le')
            if op == 0x1009:
                return px.OK, content
            return read(op, params)

        fake.read_data = objects
        content = bytes(len(blob))
        with self.assertRaisesRegex(RuntimeError, 'TEST.PAT'):
            sess.enable_remote()
        self.assertEqual(fake.load_patch_calls, 0)

        content = blob
        first = sess.enable_remote()
        self.assertEqual(first['resident_id'], '0x6926a9df')
        self.assertEqual(first['load_patch']['status'], 1)
        self.assertFalse(fake.uploads)

        second = sess.enable_remote()
        self.assertTrue(second['already_enabled'])
        self.assertEqual(fake.load_patch_calls, 1)

    def test_liveview_native_and_windows_remote_mode_fallback(self):
        # 1. macOS-style native path: 0x9201 succeeds without calling 0x9FFE
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        res = sess.start_liveview()
        self.assertEqual(res, {'liveview': True, 'remote_mode': False})
        self.assertEqual(fake.lv_remote_mode_calls, [])
        self.assertEqual(sess.capture_liveview_jpeg(), fake.lv_jpeg)

        # In-menu (0xA00B) returns None cleanly
        fake.lv_in_menu = True
        self.assertIsNone(sess.capture_liveview_jpeg())
        fake.lv_in_menu = False

        sess.stop_liveview()
        self.assertEqual(fake.lv_end_calls, 1)
        self.assertEqual(fake.lv_remote_mode_calls, [])

        # 2. Windows WPD/MTP path: 0x9201 returns 0x200F -> falls back to 0x9FFE(1) -> retries 0x9201
        fake_win = FakePtpClient()
        fake_win.lv_require_remote_mode = True
        sess_win = rc.RemoteSession(client=fake_win)
        res = sess_win.start_liveview()
        self.assertEqual(res, {'liveview': True, 'remote_mode': True})
        self.assertEqual(fake_win.lv_remote_mode_calls, [1])
        self.assertEqual(fake_win.lv_start_calls, 2)
        self.assertEqual(sess_win.capture_liveview_jpeg(), fake_win.lv_jpeg)

        # Disconnect cleanly sends EndLiveView + SetRemoteMode(0)
        sess_win.disconnect()
        self.assertEqual(fake_win.lv_end_calls, 1)
        self.assertEqual(fake_win.lv_remote_mode_calls, [1, 0])
        self.assertFalse(sess_win.liveview_active())

        # 3. Windows with old TEST.PAT lacking 0x9FFE gives clear error
        fake_old = FakePtpClient()
        fake_old.lv_require_remote_mode = True
        fake_old.lv_remote_mode_supported = False
        sess_old = rc.RemoteSession(client=fake_old)
        with self.assertRaisesRegex(RuntimeError, 'TEST.PAT'):
            sess_old.start_liveview()

    def test_keys_and_taps_share_nonzero_sequence(self):
        fake = FakePtpClient()
        session = rc.RemoteSession(client=fake)
        session._seq = 0xFFFFFFFF
        session.send_touch_tap(360, 240, hold_ms=0)
        self.assertEqual([event[0] for event in fake.touch_calls], [0xFFFFFFFF, 1])
        self.assertEqual(session.send_remote_action('up')['seq'], 2)

    def test_remote_touch_tap_and_script_tap(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)

        # Out-of-bounds rejected before touching camera
        with self.assertRaises(ValueError):
            sess.send_touch_tap(720, 100)
        with self.assertRaises(ValueError):
            sess.send_touch_tap(100, -1)
        self.assertEqual(fake.touch_calls, [])

        res = sess.send_touch_tap(680, 155, hold_ms=0)
        self.assertEqual((res['x'], res['y']), (680, 155))
        self.assertEqual([(x, y, c) for _s, x, y, c in fake.touch_calls], [(680, 155, 1), (680, 155, 0)])

        # Script tap:x:y works and invalid tap rejects before execution
        with self.assertRaises(ValueError):
            rc.run_script(sess, 'back,tap:999:10')
        self.assertEqual(fake.remote_calls, [])
        out = rc.run_script(sess, 'tap:360:240')
        self.assertEqual(out[0]['result']['x'], 360)
        self.assertEqual(out[0]['result']['y'], 240)

    def test_soft_reboot_validation_and_session_close(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)

        for bad in (0, 7, 31, True, '8'):
            with self.assertRaises(ValueError):
                sess.soft_reboot(bad)
        self.assertEqual(fake.reboot_calls, [])

        self.assertEqual(rc.parse_script('reboot,reboot:12'), [('reboot', 8, 'reboot'), ('reboot', 12, 'reboot:12')])
        with self.assertRaises(ValueError):
            rc.parse_script('reboot:5')

        sess.start_liveview()
        res = sess.soft_reboot(8)
        self.assertEqual(res, {'rebooting': True, 'delay_sec': 8})
        self.assertEqual(fake.reboot_calls, [8])
        # Ends active LiveView cleanly before dispatching 0x9FF0 SoftReboot
        self.assertEqual(fake.lv_end_calls, 1)
        self.assertEqual(fake.closed, 1)

        # --script "reboot,back" auto-enables before reboot and re-enables after reboot
        fake2 = FakePtpClient()
        sess2 = rc.RemoteSession(client=fake2, prepared_test_pat=True)
        orig_reboot = sess2.soft_reboot

        def fast_reboot(sec, *, wait_reconnect=False, reconnect_timeout=40.0):
            r = orig_reboot(sec, wait_reconnect=False)
            fake2.loaded = False
            sess2._client = fake2
            return {**r, 'reconnected': True}

        sess2.soft_reboot = fast_reboot
        out = rc.run_script(sess2, 'reboot,back')
        self.assertEqual([step['step'] for step in out], ['reboot', 'back'])
        self.assertEqual(fake2.load_patch_calls, 2)
        self.assertEqual(fake2.reboot_calls, [8])
        self.assertEqual(len(fake2.remote_calls), 1)

    def test_independent_display_layers(self):
        fake = FakePtpClient()
        fake.loaded = True
        fake.playback_planes = bytes([128]) * (2 * rc.ui.PLANE_SIZE)
        fake.mem[rc.IMAGE_SURFACE_PTR] = struct.pack('<I', fake.canvas_ptr)
        header = struct.pack('<4I', rc.ui.GR_MAGIC, 0, 32, 0x2130)
        region = struct.pack('<4H', 4, 1, 204, 180) + bytes([16, 235, 128, 128, 81, 81, 90, 240, 255, 255, 128, 0])
        fake.graphics = {rc.ui.GR1: header + region, rc.ui.GR0: struct.pack('<4I', rc.ui.GR_MAGIC, 0, 0, 0)}
        sess = rc.RemoteSession(client=fake)
        with patch.object(fake, 'read_data', wraps=fake.read_data) as read:
            result = sess.capture_layer('gr1')
            read.assert_called_once_with(rc.ui.OP, (rc.ui.GR1,))
            self.assertEqual(result['gr1_mask'], 32)
            read.reset_mock()
            self.assertEqual(
                sess.capture_layer('playback')['data'],
                rc.encode_rgba_png(bytes([128, 128, 128, 255]) * rc.ui.PLANE_SIZE),
            )
            read.assert_called_once_with(rc.ui.OP, (rc.ui.PLAYBACK,))
        rgba, _ = rc._decode_graphics(header + region, rc.ui.GR1)
        pos = (180 * 720 + 204) * 4
        self.assertEqual(rgba[pos : pos + 8], bytes([0, 0, 0, 255, 255, 255, 255, 255]))
        self.assertGreater(rgba[pos + 8], 250)
        self.assertEqual(rgba[pos + 11], 128)
        self.assertFalse(any(rgba[:pos] + rgba[pos + 12 :]))
        self.assertEqual(sess.capture_layer('gr0')['gr0_mask'], 0)
        self.assertEqual(sess.capture_layer('image')['data'], rc.encode_rgba_png(fake.canvas))
        self.assertEqual(sess.capture_layer('ui')['data'], rc.encode_rgba_png(fake.canvas))
        self.assertFalse(fake.remote_calls)
        self.assertFalse(fake.uploads)
        self.assertFalse(fake.lv_start_calls)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'gr1.png'
            entries = rc.run_script(sess, f'layer:gr1:{out}')
            self.assertEqual(entries[0]['layer'], 'gr1')
            self.assertEqual(out.read_bytes(), result['data'])
        with self.assertRaises(ValueError):
            rc.run_script(sess, 'menu,layer:bogus:test.png')
        self.assertFalse(fake.remote_calls)
        for packet in (
            header,
            header + region[:-1],
            header + region + b'x',
            header + struct.pack('<4H', 4, 1, 718, 0) + region[8:],
        ):
            with self.assertRaises(ValueError):
                rc._decode_graphics(packet, rc.ui.GR1)
        with self.assertRaises(ValueError):
            sess.capture_layer('graphics')
        fake.playback_planes = None
        with self.assertRaises(RuntimeError):
            sess.capture_layer('playback')

    def test_playback_script_without_liveview(self):
        fake = FakePtpClient()
        fake.loaded = True
        fake.canvas = bytes(rc.UI_CANVAS_BYTES)
        fake.playback_planes = bytes([128]) * (2 * rc.ui.PLANE_SIZE)
        sess = rc.RemoteSession(client=fake)
        with tempfile.TemporaryDirectory() as tmp, patch.object(rc.time, 'sleep'):
            path = Path(tmp) / 'index.png'
            rc.run_script(sess, f'playback,shot:{path},playback')
            self.assertEqual(path.read_bytes(), rc.encode_rgba_png(bytes([128, 128, 128, 255]) * rc.ui.PLANE_SIZE))
        self.assertFalse(fake.lv_started)
        self.assertEqual(sess.capture_screen_png(probe_fast=True)[0], rc.encode_rgba_png(fake.canvas))
        fake.playback_planes = None
        self.assertEqual(sess.capture_screen_png(playback=True)[0], rc.encode_rgba_png(fake.canvas))
        fake.playback_planes = b'short'
        with self.assertRaisesRegex(RuntimeError, 'UI frame'):
            sess.capture_screen_png(playback=True)

    def test_mode_restore_and_playback(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        with patch.object(rc.time, 'sleep'):
            sess.start_liveview()
            sess.set_mode('video')
            self.assertEqual((fake.control, fake.application, fake.selector), (1, 1, 1))
            sess.send_remote_action('playback')
            self.assertEqual(fake.remote_calls[-1][1], pr.ACTION_IDS['playback'])
            self.assertFalse(fake.lv_started)
            self.assertIsNone(sess.capture_liveview_jpeg())
            sess.send_remote_action('playback')
            self.assertTrue(fake.lv_started)
            self.assertEqual((fake.control, fake.application, fake.selector), (0, 0, 0))
            sess.start_recording()
            with self.assertRaises(RuntimeError):
                sess.set_mode('photo')
            sess.disconnect()
            self.assertEqual(fake.record_calls[-1], rc.OP_END_MOVIE_REC)
            self.assertFalse(fake.lv_started)
            self.assertEqual((fake.control, fake.application, fake.selector), (0, 0, 0))

    def test_mode_failure_and_cleanup_guards(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)
        with patch.object(fake, 'write_data', return_value=px.INVALID_PARAMETER), self.assertRaises(RuntimeError):
            sess.set_mode('video')
        self.assertEqual((fake.control, fake.application), (0, 0))
        with self.assertRaises(ValueError):
            rc.parse_script('capture,record:nan')
        before = list(fake.media_objects)
        with patch.object(rc.time, 'sleep'):
            for handle in [0xFFFFFFFF, 8, 9]:
                fake.media_objects[handle] = ('TEST.JPG', b'bad')
                with self.assertRaises(RuntimeError):
                    sess._finish_test(before, video=False)
                if handle == 0xFFFFFFFF:
                    del fake.media_objects[handle]
            self.assertFalse(fake.deleted)
            del fake.media_objects[9]
            fake.media_objects[8] = ('TEST.JPG', b'\xff\xd8TEST\xff\xd9')
            self.assertTrue(sess._finish_test(before, video=False)['deleted'])
            self.assertEqual(fake.deleted, [8])
            self.assertEqual(list(fake.media_objects), before)

    def test_capture_record_and_pull_latest_media(self):
        fake = FakePtpClient()
        sess = rc.RemoteSession(client=fake)

        cap = sess.capture_photo(af=False)
        self.assertTrue(cap['captured'])
        self.assertEqual(fake.capture_calls[-1], (rc.OP_CAPTURE_MEDIA, (0xFFFFFFFF, 0)))

        af_cap = sess.capture_photo(af=True)
        self.assertTrue(af_cap['af'])
        self.assertEqual(fake.capture_calls[-1], (rc.OP_AF_AND_CAPTURE_MEDIA, (0xFFFFFFFF, 0)))

        rec = sess.record_movie(0.01)
        self.assertTrue(rec['recorded'])
        self.assertEqual(fake.record_calls, [rc.OP_START_MOVIE_REC, rc.OP_END_MOVIE_REC])

        with tempfile.TemporaryDirectory() as tmp:
            pulled = sess.pull_latest_media(Path(tmp), count=1)
            self.assertEqual(len(pulled), 1)
            self.assertEqual(pulled[0]['filename'], 'DSC_0002.MOV')
            self.assertEqual(Path(pulled[0]['path']).read_bytes(), fake.media_objects[0x20000002][1])

            lv_out = Path(tmp) / 'lv.jpg'
            thumb_out = Path(tmp) / 'thumb.jpg'
            out = rc.run_script(sess, f'lv:{lv_out},thumb:{thumb_out}')
            self.assertEqual(len(out), 2)
            self.assertEqual(lv_out.read_bytes(), fake.lv_jpeg)
            self.assertEqual(thumb_out.read_bytes(), fake.lv_jpeg)
            self.assertEqual(out[1]['filename'], 'DSC_0002.MOV')

        with self.assertRaises(ValueError):
            rc.parse_script('lv:')
        with self.assertRaises(ValueError):
            rc.parse_script('thumb:')

            out = rc.run_script(sess, f'capture,disp,playback,delete,pull:{tmp}')
            self.assertEqual([s['step'] for s in out], ['capture', 'disp', 'playback', 'delete', f'pull:{tmp}'])
            self.assertEqual(out[-1]['files'][0]['filename'], 'DSC_0002.MOV')


if __name__ == '__main__':
    unittest.main()
