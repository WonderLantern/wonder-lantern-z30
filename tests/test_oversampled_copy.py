# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Route D of the oversampled 1080p research, replayed in Unicorn: software only, no DMA, resizer or encoder."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import arm_const as arm
    import keystone  # noqa: F401
except ImportError:
    arm = None

STATE_RUN = 0xC2C70000
HALF, HALF_AUX, SETTINGS_LOCAL = 0xC3500000, 0xC3500100, 0xC3500200
HALF_LUMA = 0x40C00000
CLOCK = 0xC18EB098


@unittest.skipUnless(arm and SOURCE.exists(), 'needs Unicorn, Keystone and the stock firmware')
class OversampledCopy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import oversampled_copy as route
        cls.card, cls.route = card, route
        cls.stock = extract_eg(SOURCE.read_bytes())
        resident = card.build_resident(cls.stock)
        cls.image = resident.image
        # False: D0, 'probe': D0b, True: D1
        cls.patches = {copy: card.link_standalone(
            cls.stock, resident, lambda plan, copy=copy: route.add(plan, copy=bool(copy), encode=copy is True),
            name='test') for copy in (False, 'probe', True)}

    def machine(self, copy):
        from replay_video_handoff import Handoff
        h = Handoff(self.image, scatter=True)
        patch, features = self.patches[copy]
        delta = STATE_RUN - patch.link_base
        h.u.mem_write(STATE_RUN, self.card.relocate(patch.tail, patch.relocs, delta))
        for edit in patch.edits:
            self.assertEqual(h.u.mem_read(edit.address, len(edit.expected)), edit.expected)
            h.u.mem_write(edit.address, self.card.relocate(edit.replacement, edit.relocs, delta))
        h.state = STATE_RUN + features['oversampled_1080p']['trace_offset']
        h.transfers, h.dma_result = [], 0
        h.stub(self.route.DMA, lambda: self.dma(h))
        return h

    def dma(self, h):
        h.transfers.append((h.reg(0), h.reg(1), h.reg(2)))
        h.put(CLOCK, h.word(CLOCK) + 4)
        return h.dma_result == len(h.transfers)

    def trace(self, h):
        return self.route.decode(bytes(h.u.mem_read(h.state, self.route.STATE_BYTES)))

    def frame(self, h, back=2):
        """The recording frame and the half-size copy's description, both filled in by stock code."""
        from replay_video_handoff import CTX, BACK
        h.descriptors(back, back)
        h.put(BACK + 0xac, 1)
        h.put(HALF + 4, HALF_AUX)
        h.put(HALF_AUX, HALF_LUMA)
        h.call(0x10145F60, HALF, BACK)
        h.put(CTX + 0xa0, HALF)

    def test_the_stock_copy_is_exactly_half(self):
        from replay_video_handoff import TASK, DST
        h = self.machine(True)
        self.frame(h)
        self.assertEqual(h.get(HALF + 0x18, 'BB6H'), (2, 0, 1920, 1920, 1920, 1088, 1920, 1080))
        self.assertEqual(h.get(HALF + 0x2c, '2I'), (HALF_LUMA, HALF_LUMA + 0x848700))
        self.assertLessEqual(0x848700 + 1920 * 544, 0xC6CC00)
        self.assertEqual(h.get(DST + 0x22, '4H'), (3840, 2160, 128, 0))
        h.tiles()
        h.setup()
        h.u.mem_write(0xC18F16B0, bytes(0x1c))
        h.call(0x100E85A0, TASK, 0xC3603000, 0xC3603040, stop=0x100E888A)
        x0, _, dx, _, _, dy, size = h.get(0xC18F16B0, '7I')
        self.assertEqual((x0, dx, dy, size & 0x3fff), (64 << 16, 65536, 65536, 1920))
        self.assertGreaterEqual(size >> 16, 1080)

    def test_the_copy_is_switched_on_with_the_4k_output(self):
        from replay_video_handoff import TASK, CTX, BACK, STAGE
        for copy in self.patches:
            h = self.machine(copy)
            for back, rate, external, recording, expected in (
                    (2, 6, 1, 1, 1), (2, 5, 1, 1, 1), (2, 4, 1, 1, 1), (2, 6, 1, 0, 0), (2, 2, 1, 1, 0),
                    (1, 6, 1, 1, 0), (0, 6, 1, 1, 0), (2, 6, 5, 0, 1)):
                self.frame(h, back)
                h.u.mem_write(BACK + 0x4d6, bytes([rate]))
                h.put(BACK + 0xac, external)
                h.put(CTX + 0x30, recording)
                h.put(CTX + 0x38, 0)
                h.put(STAGE + 0x78, 0)
                h.setup()
                self.assertEqual(h.word(TASK + 0x7ec), expected, (back, rate, external, recording))
                self.assertEqual(h.word(TASK + 0x7f4), recording)
                self.assertEqual(h.word(TASK + 0x7e8), 1)               # the screen's own copy, as before
            self.assertEqual(self.trace(h)['gated'], 3)

    def test_every_frame_gets_its_own_buffer(self):
        from replay_video_handoff import BACK
        for site, _ in self.route.COLUMNS:
            for back, rate, external, column in ((2, 4, 1, 4), (2, 5, 1, 4), (2, 6, 1, 4), (2, 2, 1, 6), (1, 4, 1, 6),
                                                 (2, 4, 5, 6)):
                h = self.machine(False)
                self.frame(h, back)
                h.u.mem_write(BACK + 0x4d6, bytes([rate]))
                h.put(BACK + 0xac, external)
                h.u.mem_write(BACK + 0xd4, bytes([6]))
                h.call(site, BACK, 0, 5, 0xC2345CEC, stop=self.route.EXPAND, regs={10: rate})
                self.assertEqual((h.reg(0), h.reg(1), h.reg(2), h.reg(3)), (rate, column, 5, 0xC2345CEC))
                self.assertEqual(h.u.reg_read(arm.UC_ARM_REG_LR), (site + 10) | 1)
        # The table itself, from the firmware's start-up data: column 4 keeps every frame at 30p, 25p and 24p.
        h = self.machine(False)
        for rate in (4, 5, 6):
            self.assertEqual([h.call(0x100E696C, n, rate, 4) for n in range(1, 61)], [1] * 60)

    def submit(self, h):
        from replay_video_handoff import CTX
        queued = []
        h.put(CTX + 0x10, 0)
        h.put(CTX + 0x2c, 0)
        h.u.reg_write(arm.UC_ARM_REG_R5, 0x5555)
        saved = {n: 0x1000 + n for n in (6, 7, 8, 9, 10, 11)}
        h.call(self.route.SUBMIT, stop=0x1009ED8A, regs={4: CTX, 5: 0x5555, **saved})
        for n, value in {**saved, 4: CTX, 5: 0x5555}.items():
            self.assertEqual(h.reg(n), value)
        from replay_video_handoff import STACK_TOP
        self.assertEqual((h.reg(0), h.u.reg_read(arm.UC_ARM_REG_SP)), (STACK_TOP, STACK_TOP))
        pointer, count = h.get(STACK_TOP, '2I')
        self.assertEqual(count, 1)
        return pointer, struct.unpack('<2B9H2I', h.u.mem_read(pointer, 28))

    def test_observer_leaves_the_recorded_frame_alone(self):
        from replay_video_handoff import DST
        h = self.machine(False)
        self.frame(h)
        before = bytes(h.u.mem_read(DST, 0x68))
        for _ in range(3):
            pointer, _ = self.submit(h)
            self.assertEqual(pointer, DST + 0x18)
        self.assertEqual(h.u.mem_read(DST, 0x68), before)
        self.assertEqual(h.transfers, [])
        trace = self.trace(h)
        self.assertEqual([trace[k] for k in ('submits', 'ready', 'copied', 'fallback', 'repeats')], [3, 3, 0, 0, 2])
        self.assertEqual(trace['frames'][-1]['luma'], hex(HALF_LUMA))
        self.assertEqual(trace['source']['size'], [1920, 1080])

    def test_copy_makes_a_stock_1080p_frame(self):
        from replay_video_handoff import DST
        h = self.machine(True)
        # What the stock firmware would have put there for a 1080p clip in the same buffer.
        self.frame(h, 1)
        expected = bytes(h.u.mem_read(DST + 0x18, 28))
        self.frame(h)
        before = bytes(h.u.mem_read(DST, 0x68))
        pointer, frame = self.submit(h)
        self.assertEqual(h.u.mem_read(pointer, 28), expected)
        self.assertEqual(h.u.mem_read(DST, 0x68), before)
        target = frame[11]
        self.assertEqual(h.transfers, [(target, HALF_LUMA, 1920 * 1080),
                                       (frame[12], HALF_LUMA + 0x848700, 1920 * 540)])
        self.assertGreaterEqual(frame[12] - target, 1920 * 1080)
        self.assertLessEqual(frame[12] - target + 1920 * 540, 0xC6CC00)
        trace = self.trace(h)
        self.assertEqual([trace[k] for k in ('submits', 'copied', 'fallback', 'dma_errors', 'max_ms', 'sum_ms')],
                         [1, 1, 0, 0, 8, 8])

    def test_probe_copies_but_the_clip_stays_4k(self):
        from replay_video_handoff import DST
        h = self.machine('probe')
        self.frame(h)
        before = bytes(h.u.mem_read(DST, 0x68))
        pointer, frame = self.submit(h)
        self.assertEqual((pointer, frame[6:8]), (DST + 0x18, (3840, 2160)))
        self.assertEqual(h.u.mem_read(DST, 0x68), before)
        self.assertEqual([size for *_, size in h.transfers], [1920 * 1080, 1920 * 540])
        trace = self.trace(h)
        self.assertEqual((trace['copied'], trace['target']['size']), (1, [1920, 1080]))
        sites = {edit.address for edit in self.patches['probe'][0].edits}
        self.assertFalse(sites & {self.route.ENCODE, self.route.LEVEL, self.route.MUX, self.route.NCLC,
                                  self.route.NCLX})

    def test_no_usable_copy_still_gives_the_encoder_its_size(self):
        from replay_video_handoff import CTX, DST
        for case in ('none', 'format', 'size'):
            h = self.machine(True)
            self.frame(h)
            if case == 'none':
                h.put(CTX + 0xa0, 0)
            elif case == 'format':
                h.u.mem_write(HALF + 0x18, bytes([1, 2]))
            elif case == 'size':
                h.u.mem_write(HALF + 0x22, struct.pack('<H', 1280))
            luma, chroma = h.get(DST + 0x2c, '2I')
            _, frame = self.submit(h)
            self.assertEqual(frame[:10], (2, 0, 3984, 3984, 3984, 2176, 1920, 1080, 1088, 0), case)
            self.assertEqual(frame[11:], (luma, chroma))
            self.assertEqual(self.trace(h)['fallback'], 1)

    def test_partial_dma_completes_only_the_failed_plane(self):
        for plane in (1, 2):
            h = self.machine(True)
            self.frame(h)
            h.dma_result = plane
            copies = []
            h.cache_ops.clear()
            h.stub(self.route.MEMCPY, lambda: copies.append(tuple(h.reg(i) for i in range(3))) or 0)
            _, frame = self.submit(h)
            self.assertEqual(len(h.transfers), 2)
            dst, src, size = h.transfers[plane - 1]
            self.assertEqual(copies, [(dst, src, size)])
            self.assertEqual(h.cache_ops, [(self.route.CLEAN_INV, src, size), (self.route.CLEAN, dst, size)])
            self.assertEqual((frame[2], frame[6], frame[7]), (1920, 1920, 1080))
            self.assertEqual(self.trace(h)['dma_errors'], 1)
            self.assertEqual(self.trace(h)['fallback'], 0)

    def test_external_display_keeps_the_whole_4k_path(self):
        from replay_video_handoff import BACK, CTX, DST

        h = self.machine(True)
        self.frame(h)
        h.put(BACK + 0xac, 5)
        h.u.mem_write(BACK + 0x4d6, bytes([4]))
        h.put(CTX + 0x30, 1)
        h.setup()
        pointer, frame = self.submit(h)
        self.assertEqual((pointer, frame[6:8], h.transfers), (DST + 0x18, (3840, 2160), []))
        h.call(0x1009F884, DST + 0x18, 1, stop=0x1009F8B2)
        self.assertEqual(h.reg(8), DST + 0x18)
        h.call(self.route.ENCODE, stop=self.route.ENCODE + 8)
        self.assertEqual((h.u.reg_read(arm.UC_ARM_REG_LR), h.reg(3)), (3840, 2160))
        info, params = 0xC3700000, 0xC3701000
        h.put(params, 3840, 2160)
        h.call(self.route.MUX, info, params, 3840, stop=self.route.MUX + 10)
        self.assertEqual(h.get(info + 0x430, '2I'), (3840, 2160))
        h.put(BACK + 0xac, 1)
        h.setup()
        self.assertEqual(self.submit(h)[1][6:8], (1920, 1080))

    def test_every_hook_runs_all_it_displaced(self):
        """Each site, where the patch must not matter: the same registers and memory as stock, at the next instruction."""
        from replay_video_handoff import Handoff
        patch, _ = self.patches[True]
        area, size = 0xC3700000, 0x4000
        for edit in patch.edits:
            if edit.address in (self.route.ENCODE, self.route.NCLC, self.route.NCLX,
                                *(site for site, _ in self.route.COLUMNS)):
                continue                # no hook, or never returns to the site; tested on their own
            after = edit.address + len(edit.expected)
            results = []
            for h in (Handoff(self.image, scatter=True), self.machine(True)):
                h.put(self.route.ENCODER_CLASS, 1)
                h.u.mem_write(area, bytes(i * 7 % 251 for i in range(size)))
                h.put(area + 0x144, area + 0x2000)              # settings: not a 4K movie
                h.u.mem_write(area + 0x2000, bytes([2]))
                h.put(area + 0xa8, area + 0x1000)
                h.put(area + 0x1018, 0, 0, 0, 0, 0, 0, 0)
                regs = {n: area for n in range(12)} | {2: 1920, 6: 1080}
                h.call(edit.address, stop=after, regs=regs)
                # r12 and the flags' own user are checked elsewhere; no site's next code reads r12.
                results.append(([h.reg(n) for n in range(12)], bytes(h.u.mem_read(area, size)),
                                h.u.reg_read(arm.UC_ARM_REG_SP), h.u.reg_read(arm.UC_ARM_REG_CPSR) >> 28
                                if edit.address == self.route.LEVEL else 0))
            if edit.address == self.route.GATE:
                for regs, *_ in results:
                    regs[1] = 0         # overwritten by the next call's argument or result
            if edit.address == self.route.SUBMIT:
                for regs, *_ in results:
                    regs[0] = 0         # the next instruction sets it
            self.assertEqual(results[0], results[1], hex(edit.address))

    def test_a_reused_frame_gets_the_same_hardware_job(self):
        """The firmware describes a recording frame once and then uses it again and again (0x10098E46 passes 0)."""
        from replay_video_handoff import CTX, DST, TASK
        for copy in self.patches:
            h = self.machine(copy)
            self.frame(h)
            jobs = []
            for _ in range(3):
                # What the pool does with a returned frame: relink it, keep its description.
                h.put(DST + 0x10, 0)
                self.assertEqual(h.call(0x100F46A8, 0, DST), DST)
                h.put(CTX + 0x30, 1)
                h.setup()
                jobs.append((bytes(h.u.mem_read(DST + 0x18, 28)), bytes(h.u.mem_read(TASK, 0x800))))
                self.submit(h)
            self.assertEqual(jobs[0], jobs[1], copy)
            self.assertEqual(jobs[1], jobs[2], copy)

    def test_only_the_half_size_clip_is_tagged_bt601(self):
        from replay_video_handoff import Handoff, REQUEST, SUBMIT
        import verify_native_og as og
        info, params = 0xC3700000, 0xC3701000
        stock = Handoff(self.image, scatter=True)
        for h, half in ((stock, False), (self.machine(True), True)):
            h.u.mem_map(og.MMIO, 0x2000)
            for mode in (0, 1, 2):
                h.u.mem_write(REQUEST + 0x6e, bytes([mode, 4, 0]))
                h.call(0x102AC590, REQUEST, og.CONFIG)
                self.assertEqual(h.call(0x102C9B5E, stop=0x102C9C2C), 0)
                h.call(0x102DFF5C, SUBMIT, 0, 0, 0)
                matrix = 6 if half and mode == 0 else 1
                # Range, primaries, transfer and matrix, then the encoder's registers made from them.
                self.assertEqual(h.get(SUBMIT + 0x10, 'I3B'), (1, 1, 1, matrix))
                self.assertEqual((h.word(og.MMIO + 0xe68), h.word(og.MMIO + 0xe6c)), (0x3701, 0x100 | matrix))

            def atom(getter):
                h.call(getter, info, info + 4)
                address, size = h.get(info, '2I')
                return bytes(h.u.mem_read(address, size))

            for getter, kind, tail in ((0x102EB7D2, b'nclc', b''), (0x102EB7DA, b'nclx', b'\x80')):
                plain, tagged = (kind + struct.pack('>3H', 1, 1, m) + tail for m in (1, 6))
                self.assertEqual(atom(getter), plain)           # no file before: as when trimming a clip
                for size, expected in (((3840, 2160), tagged if half else plain), ((1920, 1080), plain),
                                       ((3840, 2160), tagged if half else plain)):
                    h.put(params, *size)
                    h.call(0x102EF402, info + 0x100, params, stop=0x102EF416)
                    self.assertEqual(atom(getter), expected, (size, half))
                    self.assertEqual(atom(getter), plain)       # used once

    def test_encoder_and_track_size(self):
        from replay_video_handoff import DST, REQUEST, SUBMIT
        import verify_native_og as og
        h = self.machine(True)
        h.u.mem_map(og.MMIO, 0x2000)
        for mode, size in ((0, (1920, 1080)), (1, (1920, 1080)), (2, (1280, 720))):
            for rate in (2, 3, 4):
                h.u.mem_write(REQUEST + 0x6e, bytes([mode, rate, 0]))
                h.call(0x102AC590, REQUEST, og.CONFIG)
                m, n = h.get(og.CONFIG + 2, '2H')
                self.assertEqual(h.call(0x102C9B5E, stop=0x102C9C2C), 0)
                self.assertEqual(h.get(SUBMIT + 2, '2H'), size)
                h.call(0x102DFF5C, SUBMIT, 0, 0, 0)
                blocks = h.word(og.MMIO + 0xc80)
                level = h.get(SUBMIT + 0x61, 'B')[0]
                crop = h.get(SUBMIT + 0x64, 'I4H')
                if mode == 0:
                    self.assertEqual((level, m), (51, 1))
                    own = blocks, crop
                elif mode == 1:
                    self.assertLess(level, 51)
                    self.assertEqual(own, (blocks, crop))              # 1088 coded lines, 1080 shown: as stock
                    self.assertEqual(crop, (1, 0, 0, 0, 4))
        for rate in (2, 3, 4):
            for container in (0, 1):
                og.headers(h, 3840, 1920, 1080, rate, container)
                og.headers(h, 1920, 1920, 1080, rate, container)
        # The encoder's queue takes the description by value, so ours may change with the next frame.
        self.frame(h)
        pointer, frame = self.submit(h)
        self.assertNotEqual(pointer, DST + 0x18)
        queued = []
        h.u.mem_write(0xC18110C0, bytes([1]))
        h.stub(0x10199BB0, lambda: 0)
        h.stub(0x10199BAA, lambda: 0)
        h.stub(0x10483ADA, lambda: queued.append(bytes(h.u.mem_read(h.reg(2), 28))) or 1)
        h.put(REQUEST, pointer, 1, 0)
        h.call(0x102ACCB2, REQUEST)
        self.assertEqual([struct.unpack('<2B9H2I', q) for q in queued], [frame])


class Tools(unittest.TestCase):
    def test_the_comparison_tells_averaging_from_dropping(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('needs NumPy')
        import compare_oversampled_half as tool
        rng = np.random.default_rng(1)
        frames = rng.integers(16, 235, (3, 128, 192), dtype=np.uint8)
        for name, picture in tool.candidates(frames[1]).items():
            noisy = np.clip(picture * 0.95 + 4 + rng.normal(0, 3, picture.shape), 0, 255).astype(np.uint8)
            self.assertEqual(tool.compare(frames, noisy)[0][1:], (name, 1))

    @unittest.skipUnless(arm and SOURCE.exists(), 'needs the build dependencies')
    def test_the_trace_reader_gets_both_sizes_of_one_frame(self):
        import tempfile
        from unittest import mock
        try:
            import numpy as np
        except ImportError:
            self.skipTest('needs NumPy')
        import compare_oversampled_half as tool
        import oversampled_trace
        from z30_extensions.features.research import oversampled_copy as route
        # The buffer as the camera leaves it: the 4K frame, then the copy over its start.
        full = np.random.default_rng(2).integers(16, 235, (2160, 3840), dtype=np.uint8)
        half = tool.candidates(full)['2 x 2 average'].astype(np.uint8)
        frame = np.zeros((2176, 3984), np.uint8)
        frame[:2160, 128:3968] = full
        memory = bytearray(frame.tobytes())
        memory[:half.size] = half.tobytes()
        memory[route.CHROMA_AT:route.CHROMA_AT + half.size // 2] = bytes(half.size // 2)
        state, base, buffer = bytearray(route.STATE_BYTES), 0xC3450000, 0x8A600000
        state[:4] = route.MAGIC
        struct.pack_into('<I', state, route.AT['ready'], 34)
        struct.pack_into('<2B9H2I', state, route.TARGET_AT, 2, 0, 1920, 1920, 1920, 1088, 1920, 1080, 0, 0, 0,
                         buffer, buffer + route.CHROMA_AT)
        for i in range(34):
            struct.pack_into('<4I', state, route.RING_AT + i % 32 * 16, 0xEDE3B000, 0xEE683700, i, i * 42)

        class Camera:
            def run(self, code, params):
                address, size = params
                if address == 0xC1832D30:
                    return 0x2001, struct.pack('<I', base | 0x8000)
                source, start = (state, base) if address >= base else (memory, buffer)
                return 0x2001, bytes(source[address - start:address - start + size])
        report = dict(route='D1', trace_offset=0, tail_bytes=len(state))
        with mock.patch.dict(sys.modules, ptp_wpd=mock.Mock(Camera=Camera)), tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'pair.npz'
            result = oversampled_trace.read_trace(report, target)
            with np.load(target) as data:
                rows = len(data['half'])
                self.assertGreater(rows, 640)
                self.assertTrue((data['full'] == full[-2 * rows:]).all() and (data['half'] == half[-rows:]).all())
                self.assertEqual(tool.compare([data['full']], data['half'])[0][1], '2 x 2 average')
        self.assertEqual([row['frame'] for row in result['frames']], list(range(2, 34)))


if __name__ == '__main__':
    unittest.main()
