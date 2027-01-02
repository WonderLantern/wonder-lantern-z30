# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2027 everburstSun
# https://github.com/WonderLantern/wonder-lantern-z30
"""Lens VR state: our decoder against the stock firmware's own getters, and the USB probe."""

import random
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions.features.gyro import lens_vr as lv  # noqa: E402

try:
    import unicorn
except ImportError:  # pragma: no cover
    unicorn = None


def packet(rng):
    data = bytearray(rng.randbytes(lv.STATUS_LENGTH))
    for at in (0xF2, 0xF3):  # states the stock getters accept, and some they do not
        data[at] = rng.choice((0, 1, 2, 3, 4, 15)) << 4 | rng.choice((0, 1, 2, 3, 4, 15))
    if rng.random() < 0.3:
        struct.pack_into('<H', data, rng.choice(range(0xF5, 0x100, 2)), lv.INVALID)
    return bytes(data)


class DecodeTest(unittest.TestCase):
    def test_layout(self):
        part = struct.pack('<4B6h', 7, 0x21, 0x30, 0xAA, -5, 6, 70, -80, 900, -1000)
        self.assertEqual(lv.decode_vr(part), lv.LensVr(7, 2, 1, 3, 0, -5, 6, 70, -80, 900, -1000))

    def test_invalid_position_and_states(self):
        got = lv.decode_vr(struct.pack('<4B6h', 0, 0x4F, 0x00, 0, -0x8000, -0x8000, 0, 0, 0, 0))
        self.assertEqual((got.x, got.y, got.inf_a, got.inf_b), (None, None, 0, 0))

    def test_idle_lens(self):
        """the VR part read from the camera with the lens idle (2027-01-01)"""
        got = lv.decode_vr(bytes.fromhex('00320000' + '0080' * 6))
        self.assertEqual(got, lv.LensVr(0, 3, 2, 0, 0, None, None, None, None, None, None))

    def test_sizes(self):
        self.assertEqual(lv.VR_BYTES, 16)
        with self.assertRaises(ValueError):
            lv.decode_vr(bytes(15))
        with self.assertRaises(ValueError):
            lv.decode_status(bytes(lv.STATUS_LENGTH - 1))


@unittest.skipUnless(unicorn and FIRMWARE.exists(), 'needs Unicorn and Z_30_0120.bin')
class StockGetterTest(unittest.TestCase):
    """Packets through the stock code: its live property read, its per-frame snapshot, our decoder."""

    LIVE, SNAPSHOT, FROM_SNAPSHOT = 0x1017F3AC, 0x10184630, 0x1018425A
    SNAP, IDS, OUT = 0x50010000, 0x50012000, 0x50013000

    @classmethod
    def setUpClass(cls):
        from native_runtime import Context
        from z30_extensions.container import extract_eg

        stock = extract_eg(FIRMWARE.read_bytes())
        cls.cx = Context(stock, stock)
        cls.cx.map(0xC28E0B80, 0x400)
        cls.cx.map(lv.COUNTERS, 0x400)
        cls.u = cls.cx.u
        cls.ids = [i for i, _, _ in lv.FIELDS.values()]
        cls.u.mem_write(cls.IDS, struct.pack(f'<{len(cls.ids)}I', *cls.ids))

    def put(self, current, other, count):
        self.u.mem_write(lv.STATUS_COUNTER, struct.pack('<I', count))
        self.u.mem_write(lv.STATUS_BUFFERS[count & 1], current)
        self.u.mem_write(lv.STATUS_BUFFERS[~count & 1], other)

    def out(self):
        values = {}
        for k, (name, (_, _, kind)) in enumerate(lv.FIELDS.items()):
            raw = bytes(self.u.mem_read(self.OUT + 4 * k, 4))
            values[name] = struct.unpack('<h', raw[:2])[0] if kind == 's16' else raw[0]
        for name in ('x', 'y', 'x2', 'y2', 'tx', 'ty'):
            values[name] = None if values[name] == -0x8000 else values[name]
        return lv.LensVr(**values)

    def test_same_as_stock(self):
        rng = random.Random(30)
        for count in range(40):
            with self.subTest(count=count):
                kind = count % 2
                self.u.mem_write(lv.LENS_KIND, bytes((kind,)))
                current, other = packet(rng), packet(rng)
                self.put(current, other, count)
                want = lv.decode_status(current)
                self.u.mem_write(self.OUT, bytes(0x40))
                self.cx.call(self.LIVE, (len(self.ids), self.IDS, self.OUT))
                self.assertEqual(self.out(), want)
                # the snapshot every frame's metadata holds at META_SNAPSHOT
                self.cx.call(self.SNAPSHOT, (self.SNAP,))
                snap = bytes(self.u.mem_read(self.SNAP, 1 + lv.STATUS_LENGTH))
                self.assertEqual(snap, bytes((kind,)) + current)
                self.u.mem_write(self.OUT, bytes(0x40))
                self.cx.call(self.FROM_SNAPSHOT, (self.SNAP, len(self.ids), self.IDS, self.OUT))
                self.assertEqual(self.out(), want)

    def test_command_table_entry(self):
        op, tx, rx, _, first, second, _ = struct.unpack(
            '<IHHIIII', self.cx.stock.read(0x115C4514 + 24 * lv.STATUS_INDEX, 24)
        )
        self.assertEqual((op, tx, rx, (first, second)), (0x20, lv.STATUS_LENGTH, lv.STATUS_LENGTH, lv.STATUS_BUFFERS))

    def test_vr_flags_bits(self):
        ids_buf = self.IDS + 0x100
        self.u.mem_write(ids_buf, struct.pack('<2I', 0x304C, 0x304A))
        self.u.mem_write(lv.LENS_KIND, bytes((1,)))
        for flags in (0x31, 0x70):
            with self.subTest(flags=hex(flags)):
                pkt = bytearray(lv.STATUS_LENGTH)
                pkt[lv.VR_FLAGS_OFFSET] = flags
                self.put(bytes(pkt), bytes(lv.STATUS_LENGTH), 0)
                self.u.mem_write(self.OUT, bytes(8))
                self.cx.call(self.LIVE, (2, ids_buf, self.OUT))
                active, locked = struct.unpack('<2I', bytes(self.u.mem_read(self.OUT, 8)))
                self.assertEqual(active & 0xFF, int(bool(flags & lv.VR_ACTIVE_BIT)))
                self.assertEqual(locked & 0xFF, int(bool(flags & lv.VR_LOCKED_BIT)))


class FakeCamera:
    """ReadMem over a small RAM: a lens that sends a status every `every` readings"""

    def __init__(self, dev=True, every=3):
        import lens_vr_probe

        self.probe, self.dev, self.every, self.calls, self.now = lens_vr_probe, dev, every, [], 0.0
        self.count = 100
        self.refills = 0  # the next readings of the buffers find them refilled meanwhile

    def packet(self, n):
        data = bytearray(lv.STATUS_LENGTH)
        data[0xF1:0xF4] = bytes((1, 0x11 if n < 110 else 0x21, 0))
        struct.pack_into('<6h', data, 0xF5, n, -n, 0, 0, 3 * n, -3 * n)
        return bytes(data)

    def read_data(self, opcode, params):
        address, size = params
        self.calls.append((opcode, address, size))
        self.now += 0.001
        if not self.dev:
            return 0x2002, b''
        if address == lv.STATUS_COUNTER:
            if sum(a == address for _, a, _ in self.calls) % (2 * self.every) == 0:
                self.count += 1
            return 0x2001, struct.pack('<I', self.count)
        span = bytearray(self.probe.SPAN)
        for n in (self.count - 1, self.count):
            at = lv.STATUS_BUFFERS[n & 1] - self.probe.FIRST
            span[at : at + lv.STATUS_LENGTH] = self.packet(n)
        if self.refills:
            self.refills -= 1
            self.count += 2
        at = address - self.probe.FIRST
        return 0x2001, bytes(span[at : at + size])


class ProbeTest(unittest.TestCase):
    def test_reads_the_complete_buffer(self):
        for count in (100, 101):
            cam = FakeCamera(every=10**6)
            cam.count = count
            self.assertEqual(cam.probe.status(cam), (count, cam.packet(count)))

    def test_refilled_while_read(self):
        cam = FakeCamera(every=10**6)
        cam.refills = 1
        self.assertEqual(cam.probe.status(cam), (102, cam.packet(102)))
        cam.refills = 3
        self.assertIsNone(cam.probe.status(cam))

    def test_watch(self):
        cam, lines, kept = FakeCamera(), [], []
        got = cam.probe.watch(
            cam,
            0.3,
            out=lines.append,
            clock=lambda: cam.now,
            sink=lambda t, count, vr, packet: kept.append((count, vr)),
        )
        self.assertEqual(got['seen'], len(kept))
        self.assertEqual([c for c, _ in kept], list(range(100, 100 + len(kept))))
        self.assertTrue(all(vr.x == c and vr.ty == -3 * c for c, vr in kept))
        self.assertEqual(len(lines), 2, 'the first status and the state change')
        self.assertAlmostEqual(got['rate'], 1 / 0.007, delta=5)
        self.assertIn(0xF2, got['moved'])
        self.assertNotIn(0xF1, got['moved'])
        cam.probe.report(got, lines.append)

    def test_counter_first_skips_unchanged_buffer(self):
        cam = FakeCamera(every=10**6)
        got = cam.probe.watch(cam, 0.05, out=lambda _: None, clock=lambda: cam.now)
        self.assertEqual(got['seen'], 1)
        buf_reads = [a for _, a, _ in cam.calls if a != lv.STATUS_COUNTER]
        self.assertEqual(len(buf_reads), 1)
        self.assertEqual(buf_reads[0], lv.STATUS_BUFFERS[cam.count & 1])

    def test_read_only(self):
        cam = FakeCamera()
        cam.probe.watch(cam, 0.1, out=lambda _: None, clock=lambda: cam.now)
        self.assertEqual({op for op, _, _ in cam.calls}, {cam.probe.READMEM})

    def test_without_the_developer_marker(self):
        cam = FakeCamera(dev=False)
        with self.assertRaisesRegex(cam.probe.NoAccess, 'WL.DEV'):
            cam.probe.status(cam)


class TrackRowTest(unittest.TestCase):
    """Standard FrameMetadata.ois (field 19) and legacy field 101 rows in the research reader"""

    def test_row(self):
        import runpy

        track = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_track.py'))
        row = struct.pack('<i4B4h', -1500, 0x31, 0x21, 0x30, 250, -0x8000, 7, -8, 9)
        self.assertEqual(track['vr_row'](row), (-1500, 250, 0x31, 0x21, 0x30, None, 7, -8, 9))
        imu = [(100.0 + i, (1.0, 2.0, 3.0), (4.0, 5.0, 6.0)) for i in range(3)]
        ois = [(12345.0, -5000.0, 3000.0), (28900.0, 2000.0, -1000.0)]
        slot = track['encode_slot'](640, 4, 10.0, 20.0, 12.0, imu, None, 20000, [row], ois)
        self.assertEqual(len(slot), 640)
        got = track['sample'](slot)
        self.assertEqual(got['frame']['ois'], ois)
        self.assertEqual(got['vr'], [row])
        self.assertEqual(len(got['frame']['imu']), 3)
        # Verify exact LensOISData wire encoding inside FrameMetadata: tag 0x9A 0x01, len 19, f64 + 2*f32
        expected_ois = (
            b'\x9a\x01\x13\x09'
            + struct.pack('<d', ois[0][0])
            + b'\x15'
            + struct.pack('<f', ois[0][1])
            + b'\x1d'
            + struct.pack('<f', ois[0][2])
        )
        self.assertIn(expected_ois, slot)
        empty = track['sample'](track['encode_slot'](640, 4, 10.0, 20.0, 12.0, imu, None))
        self.assertEqual(empty['frame']['ois'], [])
        self.assertEqual(empty['vr'], [])


if __name__ == '__main__':
    unittest.main()
