# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The classifier probe (research/detect/face/probe.py): the camera's side in the emulator (lists of table pieces are
checked, applied and put back), and the PC's side against a stand-in for the hardware that works from the table bytes."""
import struct
import sys
import unittest
from unittest import mock

from tests import test_dsp_inject as inj

base, FACE = inj.base, inj.FACE
EG = inj.ROOT / 'build' / 'expeed6' / 'eg.bin'
AREA, SIZE, ROM = 0xC0C00000, 0xD4680, 0x105B4C4C
np = inj.np


class CameraTest(inj.DspInjectTest):
    """Only the tests of this class: the inherited ones run in test_dsp_inject."""

    def ready(self):
        cam = super().ready()
        cam.uc.mem_map(AREA, 0x100000)
        self.rom = bytes(cam.uc.mem_read(ROM, SIZE))
        cam.uc.mem_write(AREA, self.rom)
        cam.uc.mem_write(0xC18087CC, struct.pack('<I', AREA))
        return cam

    def program(self, cam):
        return bytes(cam.uc.mem_read(AREA, SIZE))

    def give(self, pieces, wanted=1):
        it, host = self.it, self.host
        head = struct.pack('<I', len(pieces)) + b''.join(struct.pack('<2I', at, len(d)) for at, d in pieces)
        host.write(host.words()[it.LIST], head.ljust(0x100, b'\0') + b''.join(d for _, d in pieces))
        host.put(it.LIST_WANTED, wanted)

    def turn(self, cam, angle):
        cam.uc.mem_write(base.DETECT + 0x34, struct.pack('<I', angle))

    def told(self, cam):
        """The angle and the most candidates in the command as the coprocessor gets it."""
        return tuple(struct.unpack('<I', cam.uc.mem_read(base.DETECT + at, 4))[0] for at in (0x34, 0x54))

    PIECES = [(0x24CE8, b'\x12' * 0x318), (0x25318, bytes(range(256)) * 3)]
    PLACE = inj.SPACE + 0x27000 & ~63

    def test_descriptions_come_and_go(self):
        cam, it = self.ready(), self.it
        want = bytearray(self.rom)
        for at, d in self.PIECES:
            want[at:at + len(d)] = d
        self.give(self.PIECES)
        self.frame(cam)
        self.assertEqual(self.program(cam), bytes(want))
        self.host.put(it.LIST_WANTED, 0)
        self.frame(cam)
        self.assertEqual((self.program(cam), self.host.words()[it.LIST_USED]), (self.rom, 0))
        self.give([(0x24CE8, b'\x13' * 0x318)])                              # others may still be in the cache
        self.frame(cam)
        w = self.host.words()
        self.assertEqual((self.program(cam), w[it.LIST_USED], w[it.LIST_WHY]), (self.rom, 0, 5))
        self.give(self.PIECES)
        for _ in range(901):
            self.send(cam, 0x9100, base.DETECT, 0)
        self.assertEqual(self.program(cam), bytes(want))
        for _ in range(3):                                                   # the host is silent
            self.send(cam, 0x9100, base.DETECT, 0)
        w = self.host.words()
        self.assertEqual((self.program(cam) == self.rom, w[it.LIST_USED], w[it.LIST_WANTED], w[it.LEFT]), (True, 0, 0, 1))

    def test_a_picture_with_our_block(self):
        cam, it = self.ready(), self.it
        block = bytes(range(256)) * 11
        self.host.put(it.PLACE, self.PLACE)
        self.host.write(self.host.words()[it.BLOCK], block)
        self.host.write(self.host.first, b'\x33' * 0x18000)
        lines = lambda: bytes(cam.uc.mem_read(self.PLACE - 64, 0xB00 + 128))  # noqa: E731
        self.host.put(it.USE, 2)
        self.host.put(it.SENT, 1)
        self.assertEqual(set(self.frame(cam)), {0x5A})                       # no descriptions yet
        self.assertEqual((self.host.words()[it.REFUSED], set(lines())), (1, {0}))
        self.give(self.PIECES)
        self.host.put(it.LIMIT, 1000)
        for use, told in ((2, (2, 1000)), (0, (0, 0xFFF)), (4, (0, 0xFFF))):
            cam.uc.mem_write(self.PLACE, b'\0' * 0xB00)
            self.block(cam, (320, 228))
            cam.uc.mem_write(base.DETECT + 0x54, struct.pack('<I', 0xFFF))
            self.host.put(it.USE, use)
            self.host.write(self.host.first, b'\x33' * 0x18000)
            sent = self.host.words()[it.DONE]
            self.host.write(self.host.first + sent * self.host.slot, b'\x33' * 0x18000)
            self.host.put(it.SENT, sent + 1)
            self.assertEqual(set(self.frame(cam)), {0x33})
            self.assertEqual(self.told(cam), told)
            self.assertEqual(lines(), b'\0' * 64 + (block if use else b'\0' * 0xB00) + b'\0' * 64)
        self.block(cam, (320, 228))
        self.assertEqual(set(self.frame(cam)), {0x5A})                       # a live frame: the camera's own tables
        self.assertEqual(self.told(cam)[0], 0)
        self.assertEqual(self.host.words()[it.CHANGED], 0)

    def test_a_spoilt_or_moved_block_is_reported(self):
        cam, it = self.ready(), self.it
        self.host.put(it.PLACE, self.PLACE)
        self.host.write(self.host.words()[it.BLOCK], b'\x77' * 0xB00)
        self.host.put(it.USE, 4)
        self.host.put(it.SENT, 1)
        reply = self.reply
        with mock.patch.object(self, 'reply', lambda c, *a: (c.uc.mem_write(self.PLACE + 0xAFC, b'\1'), reply(c, *a))):
            self.frame(cam)
        self.assertEqual((self.host.words()[it.CHANGED], self.host.words()[it.DONE]), (1, 1))
        self.host.put(it.PLACE, self.PLACE + 64)
        self.host.put(it.SENT, 2)
        self.frame(cam)
        self.assertEqual((self.host.words()[it.REFUSED], self.host.words()[it.DONE]), (1, 1))

    def test_other_angles(self):
        cam, it = self.ready(), self.it
        self.give(self.PIECES)
        self.frame(cam)
        self.turn(cam, 3)                                                    # its place in the cache may hold ours now
        self.frame(cam)
        self.assertEqual((self.told(cam)[0], self.host.words()[it.TILTED]), (0, 0))
        self.host.put(it.LIST_WANTED, 0)
        self.turn(cam, 1)
        self.frame(cam)
        self.assertEqual(self.told(cam)[0], 0)

    def test_not_after_the_camera_was_tilted(self):
        cam, it = self.ready(), self.it
        self.turn(cam, 3)
        self.frame(cam)
        self.assertEqual(self.told(cam)[0], 3)                               # untouched without descriptions of ours
        self.turn(cam, 0)
        self.give(self.PIECES)
        self.frame(cam)
        w = self.host.words()
        self.assertEqual((self.program(cam), w[it.LIST_USED], w[it.LIST_WHY]), (self.rom, 0, 4))

    def test_bad_lists_change_nothing(self):
        cam, it = self.ready(), self.it
        ok = (0x25630, b'\x21' * 8)
        for n, bad in enumerate([[(0x1000, b'1234')], [(0x22BFC, b'1' * 8)], [(0xCE5FC, b'1' * 8)], [ok, (0x25632, b'1234')],
                                 [ok, (0xFFFFFFFC, b'1234')], [ok] * 17, []]):
            self.give(bad)
            self.frame(cam)
            w = self.host.words()
            self.assertEqual((w[it.LIST_USED], w[it.LIST_WANTED], w[it.LIST_WHY]), (0, 0, 2), bad)
            self.assertEqual(self.program(cam), self.rom)
        cam.uc.mem_write(AREA + 0x25634, b'\x99')                            # not the program we know
        self.give([ok])
        self.frame(cam)
        self.assertEqual(self.host.words()[it.LIST_WHY], 3)
        cam.uc.mem_write(0xC18087CC, struct.pack('<I', 0x1000))
        self.give([ok])
        self.frame(cam)
        self.assertEqual(self.host.words()[it.LIST_WHY], 1)


for name in [n for n in dir(inj.DspInjectTest) if n.startswith('test_')]:
    setattr(CameraTest, name, None)


class Hardware:
    """A camera whose detector works from the table bytes on plain grey pictures (0 stands for a busy one), and whose
    coprocessor never sees a change in program bytes that it has read before."""
    SPACE, SEEN_AT = 0xC0000220, 0x60D00400 - 0xC0000400

    def __init__(self, pr, stock, tables, grey, wrong=None):
        self.pr, self.stock, self.grey, self.wrong = pr, stock, grey, wrong
        self.ram, self.read, self.block, self.header = bytearray(tables.program), {}, None, [0] * 35
        self.header[pr.it.SPACE], self.header[pr.it.SPACE_BYTES] = self.SPACE, 0x28000
        self.header[pr.it.BLOCK] = 0x3100

    def words(self):
        return list(self.header)

    def put(self, at, value):
        self.header[at] = value

    def write(self, at, data):
        assert at == 0x3100 and len(data) == 0xB00
        self.block = data

    def install(self, _, pieces, sleep=None):
        for at, d in pieces:
            self.ram[at:at + len(d)] = d
        self.header[self.pr.it.LIST_USED] = 1

    def cached(self, at, n):
        out = bytearray()
        for k in range(at & ~31, at + n, 32):
            out += self.read.setdefault(k, bytes(self.ram[k:k + 32]))
        return bytes(out[at & 31:(at & 31) + n])

    def run(self, _, pictures, hold, sleep=None):
        if self.wrong == 'spoilt' and self.header[self.pr.it.USE]:
            self.header[self.pr.it.CHANGED] += 1
        return [[self.raw(self.detect(int(p[0, 0])))] for p in pictures], self.words()

    def raw(self, found):
        words = np.array([(s | k << 24, 0) for s, k in zip(*found)], '<u4').reshape(-1, 2)
        head = bytearray(self.pr.LISTED + 32)
        struct.pack_into('<3I', head, self.pr.LISTED, 1, len(words), 0x60D00400)
        return np.frombuffer(bytes(head) + words.tobytes(), np.uint8)

    def detect(self, level):
        pr, code, it = self.pr, self.pr.CODE, self.pr.it
        use = self.header[it.USE]
        angle = 0 if use == pr.WATCH else use
        at, = struct.unpack('<I', self.cached(0x27DDC + 4 * angle, 4))
        place = self.header[it.PLACE] + self.SEEN_AT
        assert (at >> 28 == 6) == (angle == 1)
        desc = self.block[at - place:][:0x2CC] if angle else self.cached(at - code, pr.DESC)
        where, = struct.unpack_from('<I', desc, 4)
        assert not angle or where == place and where % 64 == 0
        block = self.block if angle else self.cached(where - code, pr.TABLE)
        busy = level == 0
        if block[0x100:pr.ROOM[0]] == self.stock.block[0x100:pr.ROOM[0]]:
            s = np.arange(1382, 1700 if busy else 1382)
            low = 0 if self.wrong == 'raise' else struct.unpack_from('<H', block, 0x98A)[0]
            s = s[s >= low]
            return s + (self.wrong == 'same' and angle > 0), np.full(len(s), 8)
        assert block[0x100:pr.ROOM[0]] == self.stock.five_block[0x100:pr.ROOM[0]]
        if struct.unpack_from('<I', desc, 0x1C)[0] > 100:
            return np.arange(100 * busy) + 900, np.arange(100 * busy) % 4 + 1
        values = [self.grey(m, level) for m in range(16)]
        best = max((self.group(desc, block, g, values), g) for g in range(1, 5))
        n = 100 * (best[0] > 0 and self.group(desc, block, 0, values) > 0)
        return np.full(n, best[0]), np.full(n, best[1])

    def group(self, desc, block, g, values):
        """As measured on the camera; the arithmetic of the addresses is the loader's (block at 0x61501000)."""
        first, size, second, size2, _ = struct.unpack_from('<5I', desc, 0x9C + 0x14 * g)
        first, second = ((v + 0x61502000 & 0xFFFFFFFF) - 0x61501000 for v in (first, second))
        n, batch = struct.unpack_from('<I', desc, 0x18 + 4 * g)[0], struct.unpack_from('<H', block, 8 * g + 6)[0]
        part = struct.unpack_from('<I', block, 0x514)[0] + 1
        assert (size, size2) == (6 * n, 4 * n) and (batch == n if g == 0 else (batch, n) == (2 * part, 8 * part))
        total = 0 if g == 0 else 319
        for i in range(n):
            word = int.from_bytes(block[first + 6 * i:first + 6 * i + 6], 'little')
            t = block[second + 4 * i:second + 4 * i + 4]
            a, b, c = (values[word >> 14 * k + 10 & 15] >= t[k] for k in range(3))
            yes = c != (word >> 42 & 1) if a else b != t[3] >> 7
            total += (t[3] & 127) if yes else -(t[3] & 127) - 1
        return total


@unittest.skipUnless(np and EG.exists(), 'needs numpy, Pillow and build/expeed6/eg.bin')
class HostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(FACE))
        cls.addClassCleanup(lambda: [sys.path.remove(str(p)) for p in (FACE, FACE.parent) if str(p) in sys.path])
        import cascade
        import probe
        cls.pr, cls.ca = probe, cascade
        cls.tables = probe.Tables()
        cls.stock = probe.Stock(cls.tables)

    def check(self, grey, wrong=None, say=lambda _: None):
        pictures = np.full((4, 256, 384), 77, np.uint8)
        pictures[2] = 0
        cam = Hardware(self.pr, self.stock, self.tables, grey, wrong)
        with mock.patch.object(self.pr, 'install', cam.install), mock.patch.object(self.pr.it, 'run', cam.run):
            return self.pr.check(self.pr.Run(cam, self.stock), self.stock, pictures, say)

    def test_the_maps_come_back(self):
        def grey(m, v):
            return v * 94 // 255 if m == 0 else v if m == 1 else 0
        lines = []
        got = self.check(grey, say=lines.append)
        for m in range(16):
            want = [grey(m, v) // 5 for v in self.pr.LEVELS]
            self.assertEqual(got['grey'][m].tolist(), want, (m, lines))
        self.assertEqual(len(got['rule']), 32)
        names, pictures = self.pr.directed()
        self.assertEqual((len(names), pictures.shape[0], got['edges'].shape), (13, 13, (16, 13)))
        for m in range(16):                                                      # the stand-in knows plain pictures only
            want = [5 * (grey(m, int(q[0, 0])) // 5) for q in pictures]
            self.assertEqual(got['edges'][m].tolist(), want, m)

    def test_it_stops_when_a_step_fails(self):
        for wrong, step in (('spoilt', 'wrote where our block'), ('same', 'contents are the same'), ('raise', 'new threshold')):
            with self.assertRaisesRegex(SystemExit, step):
                self.check(lambda m, v: v, wrong)

    def test_only_tables_change(self):
        """The descriptions never change, the stock detector stays as it is, and the sequencer's program is a stock one."""
        s, own = self.stock, self.pr
        rows = next(own.logic())[0]
        self.assertEqual(s.pieces(0x60D27200), [(0x27DE0, struct.pack('<I', 0x60D27820) * 3)])
        self.assertEqual([self.tables.read('<I', 0x40027DDC + 4 * k)[0] for k in range(4)],
                         [0x40025630, 0x40025318, 0x40025000, 0x40024CE8])
        ladder = own.ladder(5, own.LIMITS)
        for desc, block in (s.same(), s.raised(8, 300), s.five(), s.own(rows), s.own(ladder)):
            both = s.together(desc, block, 0x60D27200)
            self.assertEqual((len(both), both[:0x608], both[0x900:]), (0xB00, block[:0x608], block[0x900:]))     # what is loaded
            self.assertEqual(both[0x620:0x620 + 0x2CC], desc[:4] + struct.pack('<I', 0x60D27200) + desc[8:0x2CC])
            self.assertIn(block[0x100:own.ROOM[0]], (s.block[0x100:own.ROOM[0]], s.five_block[0x100:own.ROOM[0]]))
            sizes = own.COUNTS, own.COUNTS + 8                               # besides these two the parameters are stock
            left = [b[0x500:sizes[0]] + b[sizes[1]:0x900] for b in (block, s.block, s.five_block)]
            self.assertTrue(left[0] in left[1:])
        self.assertEqual(set(s.five_block[own.ROOM[0]:own.ROOM[1]]), {0})    # the room is unused in the stock block,
        self.assertEqual(s.five_block[own.ROOM[0] - 4:own.ROOM[0]], struct.pack('<I', 0xF8000000))   # after the program's end
        with self.assertRaises(ValueError):
            s.own(np.concatenate([rows, rows[:1]]))

    def test_a_tree_is_written_as_the_stock_ones(self):
        places, maps, last, limits, weights, _ = self.ca.detector(self.tables, 0)[9]
        at = self.tables.read('<I', self.tables.read('<I', self.ca.DETECTORS)[0])[0]
        data = self.tables.read('<I', at)[0]
        first, _, second = self.tables.read('<3I', at + 0x9C + 0x14 * 9)
        for i in range(0, 1024, 37):
            stock = bytes(self.tables.read('<6B', data + first + 6 * i)) + bytes(self.tables.read('<4B', data + second + 4 * i))
            ours = self.pr.tree(maps[i].tolist(), limits[i].tolist(), abs(int(weights[i])), int(weights[i] < 0), int(last[i]), places[i].tolist())
            self.assertEqual(ours.tobytes(), stock)


if __name__ == '__main__':
    unittest.main()
