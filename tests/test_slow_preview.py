# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Movie slow shutter P1 (research slow_preview): the timing hook hands the native handler a
private copy with the chosen Tv only in movie live view (types 6/7, 30/25/24p, policy 0,
not recording, Tv faster than the choice); the producer's message is never written, and
every call is logged."""
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R8, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R11
except ImportError:  # pragma: no cover
    Uc = None

MESSAGE = 0xC239BBC0
SEEN = 0xC2300F00     # the handler stub stores its r0 and the Tv it saw here
STACK = 0xC2300000
DEPTHS = 0xC2300E00   # the queue-count stub returns these (lists 0 and 1)
HEADS = 0xC2300C00    # the queue-peek stub points at these (list 0, list 1)


@unittest.skipUnless(SOURCE.exists() and Uc, 'needs Z_30_0120.bin and unicorn')
class HookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.assembly import assemble
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import slow_preview as sp
        from z30_extensions.plan import Plan
        cls.sp = sp
        cls.plan = Plan(extract_eg(SOURCE.read_bytes()), tail_base=0x20000000, card=True)
        cls.state = sp.add(cls.plan)
        cls.code = int(cls.plan.features['slow_preview']['code'], 16) & ~1
        cls.handler = assemble(f'''ldr r1,[r0,#0xC]; movw r2,#{SEEN & 0xFFFF}; movt r2,#{SEEN >> 16};
                                   str r0,[r2]; str r1,[r2,#4]; movs r0,#0x55; bx lr;''', sp.HANDLER, 32)

    def run_hook(self, choice=576, kind=6, setting=5, policy=0, recording=0, unit=192, tv=891, repeat=1, keep=0,
                 control=b'\0\0', encoded=0, latch=None):
        sp = self.sp
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        mu.mem_map(0x20000000, 0x100000)
        mu.mem_map(0x10000000, 0x700000)
        mu.mem_map(0xC1800000, 0xC00000)
        mu.mem_write(0x20000000, bytes(self.plan.tail))
        mu.mem_write(sp.HANDLER, self.handler)
        mu.mem_write(sp.AFTER, bytes.fromhex('7047'))          # bx lr
        mu.mem_write(self.state + sp.CHOICE, struct.pack('<I', choice))
        mu.mem_write(self.state + sp.KEEP_REC, struct.pack('<I', keep))
        mu.mem_write(sp.REQUEST, bytes([kind]))
        mu.mem_write(sp.REC, bytes([recording]))
        mu.mem_write(sp.MS_CLOCK, struct.pack('<I', 123456))
        mu.mem_write(sp.REC_CONTROL, control)
        mu.mem_write(sp.RECORD_BLOCK + 0x6C, struct.pack('<I', encoded))
        if latch is not None:
            mu.mem_write(self.state + sp.STOP, struct.pack('<I', latch))
        message = bytearray(0x3C)
        struct.pack_into('<HxxiI', message, 8, unit, tv, 0x11223344)
        message[0x24], message[0x38], message[0x3B] = setting, policy, 0xA5
        mu.mem_write(MESSAGE, bytes(message))
        mu.reg_write(UC_ARM_REG_R8, MESSAGE - 4)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        for _ in range(repeat):
            mu.reg_write(UC_ARM_REG_SP, STACK)
            mu.emu_start(self.code | 1, sp.RESUME, count=2000)
        seen_ptr, seen_tv = struct.unpack('<Ii', bytes(mu.mem_read(SEEN, 8)))
        words = struct.unpack('<7I', bytes(mu.mem_read(self.state, 28)))
        entry = bytes(mu.mem_read(self.state + sp.RING, sp.ENTRY))
        self.assertEqual(bytes(mu.mem_read(MESSAGE, 0x3C)), bytes(message), 'message written')
        self.assertEqual(mu.reg_read(UC_ARM_REG_SP), STACK)
        self.stop = struct.unpack('<II', bytes(mu.mem_read(self.state + sp.STOP, 4))
                                  + bytes(mu.mem_read(self.state + sp.STOP_MS, 4)))
        return seen_ptr, seen_tv, words, entry

    def test_stop_latch(self):
        self.run_hook()
        self.assertEqual(self.stop, (0, 0))
        _, _, _, entry = self.run_hook(control=bytes([1, 3]), encoded=45, recording=1)
        self.assertEqual(self.stop, (3 | 1 << 8 | 45 << 16, 123456))
        self.assertEqual(entry[11], 1, 'logging unchanged')
        self.run_hook(control=bytes([2, 1]), encoded=99, latch=0x1234)
        self.assertEqual(self.stop[0], 0x1234, 'keeps the first reason until cleared')

    def test_overrides_in_movie_live_view(self):
        for kind in (6, 7):
            for setting in (4, 5, 6):
                ptr, tv, words, entry = self.run_hook(kind=kind, setting=setting)
                self.assertNotEqual(ptr, MESSAGE)
                self.assertEqual(tv, 576)
                self.assertEqual(words[0], self.sp.MAGIC)
                self.assertEqual(words[1:5], (576, 1, 1, 1))
                self.assertEqual(words[5], 0x55)
                ms, mtv, unit, k, rec, st, pol, over, n = struct.unpack('<IiHBBBBBB', entry)
                self.assertEqual((ms, mtv, unit, k, rec, st, pol, over, n), (123456, 891, 192, kind, 0, setting, 0, 1, 1))

    def test_keep_while_recording(self):
        ptr, tv, words, entry = self.run_hook(recording=1, keep=1)
        self.assertNotEqual(ptr, MESSAGE)
        self.assertEqual((tv, words[3], words[6], entry[11], entry[14]), (576, 1, 1, 1, 1))
        ptr, tv, _, _ = self.run_hook(recording=0, keep=1)
        self.assertEqual(tv, 576)

    def test_repeated_message_is_logged_once(self):
        _, tv, words, entry = self.run_hook(repeat=3, recording=1)
        self.assertEqual(words[2], 3)            # calls
        self.assertEqual(words[4], 1)            # log entries
        self.assertEqual(words[6], 3)            # calls while recording
        self.assertEqual(entry[11], 1)
        _, _, words, _ = self.run_hook(repeat=3)
        self.assertEqual((words[2], words[3], words[4], words[6]), (3, 3, 1, 0))

    def test_stock_otherwise(self):
        cases = [dict(choice=0), dict(kind=9), dict(kind=8), dict(setting=2), dict(setting=7),
                 dict(policy=1), dict(recording=1), dict(unit=96), dict(tv=576), dict(tv=500)]
        for case in cases:
            ptr, tv, words, entry = self.run_hook(**case)
            self.assertEqual(ptr, MESSAGE, case)
            self.assertEqual(words[2:4], (1, 0), case)
            self.assertEqual(words[6], int(case.get('recording', 0) != 0), case)
            self.assertEqual(entry[14], 0, case)

    def test_edit_and_copy_keeps_the_tail(self):
        sp = self.sp
        edit = self.plan.edits[0]
        self.assertEqual(edit.expected, sp.STOCK)
        _, _, _, _ = self.run_hook()
        ptr, _, _, _ = self.run_hook()
        self.assertTrue(STACK - 0x100 < ptr < STACK)


    def test_probe_finds_the_state_from_the_jump(self):
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        import slow_shutter_probe as probe
        edit = self.plan.edits[0]
        tail = bytes(self.plan.tail)
        sp = self.sp

        class Fake:
            def read(_, address, length):
                if address == sp.SITE:
                    return bytes(edit.replacement)
                return tail[address - 0x20000000:address - 0x20000000 + length]
        p1 = probe.P1(Fake())
        self.assertEqual(p1.state, self.state)
        self.assertEqual(probe.parse_choice('1/8'), 576)
        self.assertEqual(probe.parse_choice('off'), 0)


@unittest.skipUnless(SOURCE.exists() and Uc, 'needs Z_30_0120.bin and unicorn')
class UploadCountTest(unittest.TestCase):
    """The upload counter counts by caller and resumes the stock prologue unchanged."""
    @classmethod
    def setUpClass(cls):
        from z30_extensions.assembly import assemble
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import slow_preview as sp
        from z30_extensions.plan import Plan
        cls.sp = sp
        cls.plan = Plan(extract_eg(SOURCE.read_bytes()), tail_base=0x20000000, card=True)
        sp.add(cls.plan)
        info = cls.plan.features['slow_preview']['upload_count']
        cls.state, cls.code = int(info['state'], 16), int(info['code'], 16) & ~1
        cls.slow_state = int(cls.plan.features['slow_preview']['state'], 16)
        # queue count stub: the counts of lists 0 and 1 are words at DEPTHS
        cls.count = assemble(f'movw r2,#{DEPTHS & 0xFFFF}; movt r2,#{DEPTHS >> 16}; ldr.w r0,[r2,r1,lsl #2]; bx lr;',
                             sp.QUEUE_COUNT, 16)
        # queue peek stub: *r2 = HEADS + 32 * list, returns 1
        cls.peek = assemble(f'movw r3,#{HEADS & 0xFFFF}; movt r3,#{HEADS >> 16}; add.w r3,r3,r1,lsl #5; '
                            'str r3,[r2]; movs r0,#1; bx lr;', sp.QUEUE_PEEK, 24)

    def run_upload(self, lr, recording=1, count=1, repeats=0, ms=1000, runs=1, depths=(3, 2),
                   keep=0, choice=0, kind=7, setting=4, ticks=(4004, 2400), requests=None):
        from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_R8, UC_ARM_REG_R4
        sp = self.sp
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        mu.mem_map(0x20000000, 0x100000)
        mu.mem_map(0x10000000, 0x700000)
        mu.mem_map(0xC1800000, 0xC00000)
        mu.mem_write(0x20000000, bytes(self.plan.tail))
        mu.mem_write(sp.QUEUE_COUNT, self.count)
        mu.mem_write(sp.QUEUE_PEEK, self.peek)
        for k in (0, 1):
            mu.mem_write(HEADS + 32 * k + 0x14, struct.pack('<I', 0xA0000000 + k))
            mu.mem_write(HEADS + 32 * k + 0x1C, struct.pack('<I', k))
        mu.mem_write(sp.RECORD_BLOCK, struct.pack('<4I', 0, 2, 77, 99))
        mu.mem_write(sp.REC, bytes([recording]))
        mu.mem_write(DEPTHS, struct.pack('<2I', *depths))
        mu.mem_write(self.slow_state + sp.KEEP_REC, struct.pack('<I', keep))
        mu.mem_write(self.slow_state + sp.CHOICE, struct.pack('<I', choice))
        mu.mem_write(sp.REQUEST, bytes([kind]))
        mu.mem_write(sp.REQUEST + 0x5F, bytes([setting]))
        mu.mem_write(sp.REQUEST + 0xA0, struct.pack('<I', ticks[0]))
        mu.mem_write(sp.REQUEST + 0xA8, struct.pack('<H', ticks[1]))
        request, desc = 0xC2200000, 0xC2200100
        mu.mem_write(request, struct.pack('<III', desc, count, repeats))
        mu.mem_write(desc, bytes(range(28)))
        self.ring = None
        for k in range(runs):
            mu.mem_write(request + 8, struct.pack('<I', repeats))
            mu.mem_write(sp.MS_CLOCK, struct.pack('<I', ms + 33 * k))
            mu.reg_write(UC_ARM_REG_SP, STACK)
            mu.reg_write(UC_ARM_REG_LR, lr | 1)
            mu.reg_write(UC_ARM_REG_R0, request)
            mu.reg_write(UC_ARM_REG_R4, 0x44444444)
            mu.emu_start(self.code | 1, sp.UPLOAD_RESUME, count=3000)
            self.assertEqual(mu.reg_read(UC_ARM_REG_R8), request)
            self.assertEqual(mu.reg_read(UC_ARM_REG_R5), sp.UPLOAD_STATE)
            self.assertEqual(mu.reg_read(UC_ARM_REG_SP), STACK - 36 - 0x24)
            pushed = struct.unpack('<9I', bytes(mu.mem_read(STACK - 36, 36)))
            self.assertEqual(pushed[0], 0x44444444)           # r4 as the caller left it
            self.assertEqual(pushed[8], lr | 1)               # lr: back to the graph callback
            if requests is not None:
                requests.append(struct.unpack('<I', bytes(mu.mem_read(request + 8, 4)))[0])
        words = struct.unpack('<32I', bytes(mu.mem_read(self.state, 0x80)))
        ring = words[self.sp.UP_RING // 4]
        self.ring = bytes(mu.mem_read(ring, 4 + 4 * self.sp.SAMPLE))
        return words

    def test_counts_by_caller(self):
        sp = self.sp
        for i, site in enumerate(sp.SITES):
            words = self.run_upload(site, recording=0)
            self.assertEqual(words[0], sp.UP_MAGIC)
            self.assertEqual(words[1], 1)
            self.assertEqual(words[2 + i], 1)
            self.assertEqual(words[sp.UP_REC_CALLS // 4], 0)
        words = self.run_upload(0x10000000, recording=0)
        self.assertEqual(words[sp.UP_OTHER // 4], 1)

    def test_recording_fields(self):
        sp = self.sp
        words = self.run_upload(sp.SITES[0], count=1, repeats=0, runs=3)
        w = lambda off: words[off // 4]
        self.assertEqual((w(sp.UP_REC_CALLS), w(sp.UP_COUNT), w(sp.UP_REPEATS), w(sp.UP_ODD)), (3, 1, 0, 0))
        self.assertEqual((w(sp.UP_DEPTH), w(sp.UP_MAX_DEPTH)), (5, 5))
        self.assertEqual((w(sp.UP_MAX_GAP), w(sp.UP_MIN_GAP), w(sp.UP_LAST_MS)), (33, 33, 1066))
        self.assertEqual(bytes(struct.pack('<7I', *words[sp.UP_DESC // 4:sp.UP_DESC // 4 + 7])), bytes(range(28)))
        words = self.run_upload(sp.SITES[1], count=2, repeats=1)
        self.assertEqual(words[sp.UP_ODD // 4], 1)

    def slow(self, **kw):
        sp = self.sp
        args = dict(lr=sp.SITES[0], keep=1, choice=576, runs=4)
        args.update(kw)
        requests = []
        words = self.run_upload(requests=requests, **args)
        return requests, (lambda off: words[off // 4])

    def test_repeats_follow_the_sensor_period(self):
        sp = self.sp
        # 1/8: 4004 x 2400 = 9609600 ticks = 4 output frames of 2402400 -> 3 repeats each
        requests, w = self.slow()
        self.assertEqual(requests, [3, 3, 3, 3])
        self.assertEqual((w(sp.UP_ADDED), w(sp.UP_REP_FRAMES), w(sp.UP_CLIPPED), w(sp.UP_CREDIT)), (12, 4, 0, 0))
        self.assertEqual(w(sp.UP_PERIOD), 9609600)
        # 1/15 at 1.5 output frames: the credit alternates 0 and 1 repeat
        requests, w = self.slow(ticks=(3003, 1200))      # 3603600 ticks = 1.5 output frames
        self.assertEqual(requests, [0, 1, 0, 1])
        # 25p (setting 5): 4 x 2880000 = 11520000 ticks
        requests, _ = self.slow(setting=5, ticks=(4800, 2400))
        self.assertEqual(requests, [3, 3, 3, 3])
        # capped
        requests, _ = self.slow(ticks=(60000, 2400))
        self.assertEqual(requests[0], sp.MAX_REPEATS)

    def test_no_repeats_otherwise(self):
        sp = self.sp
        stock = dict(ticks=(1001, 2400))                # 2402400: the output period itself
        for case in (dict(keep=0), dict(keep=1 | sp.NO_REPEAT), dict(choice=0), dict(lr=sp.SITES[1]),
                     dict(kind=6), dict(setting=2), dict(recording=0), dict(count=2), dict(repeats=1), stock):
            requests, w = self.slow(**case)
            expected = case.get('repeats', 0)
            self.assertEqual(requests, [expected] * 4, case)
            self.assertEqual(w(sp.UP_ADDED), 0, case)

    def test_samples(self):
        sp = self.sp
        requests, w = self.slow(depths=(4, 7), runs=3)
        index = struct.unpack_from('<I', self.ring)[0]
        self.assertEqual(index, 3)
        ms, l0, l1, rep_, skip, frames, other, h0, h1, f0, f1, mark, _, y = struct.unpack_from(
            '<IBBBBIIIIBBBBI', self.ring, 4 + 2 * sp.SAMPLE)
        self.assertEqual((ms, l0, l1, rep_, skip, frames, other), (1066, 4, 7, 3, 2, 77, 99))
        self.assertEqual((h0, h1, f0, f1, mark, y), (0xA0000000, 0xA0000001, 0, 1, 0x55, 0x17161514))
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        import slow_shutter_probe as probe
        edit = next(e for e in self.plan.edits if e.offset == sp.UPLOAD - 0x10020000)
        ring_base = struct.unpack_from('<I', bytes(self.plan.tail), self.state - 0x20000000 + sp.UP_RING)[0]
        data = {sp.UPLOAD: bytes(edit.replacement), self.state + sp.UP_RING: struct.pack('<I', ring_base),
                ring_base: self.ring + bytes(sp.RING_BYTES - len(self.ring))}

        class Fake:
            def read(_, address, length):
                return data[address][:length]
        index, samples = probe.upload_samples(Fake())
        self.assertEqual((index, len(samples), samples[2]['list1'], samples[2]['repeats'], samples[2]['ok']), (3, 3, 7, 3, True))
        # not recording: no sample
        self.slow(recording=0)
        self.assertEqual(struct.unpack_from('<I', self.ring)[0], 0)

    def test_queue_room(self):
        sp = self.sp
        requests, w = self.slow(depths=(30, 15))         # 45 + 3 + 1 >= 48
        self.assertEqual(requests, [0, 0, 0, 0])
        self.assertEqual((w(sp.UP_CLIPPED), w(sp.UP_CREDIT)), (12, 0))
        requests, _ = self.slow(depths=(30, 13))         # 43 + 3 + 1 < 48
        self.assertEqual(requests, [3, 3, 3, 3])

    def test_probe_reads_the_counter(self):
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        import slow_shutter_probe as probe
        sp = self.sp
        edit = next(e for e in self.plan.edits if e.offset == sp.UPLOAD - 0x10020000)
        tail = bytes(self.plan.tail)

        class Fake:
            def read(_, address, length):
                if address == sp.UPLOAD:
                    return bytes(edit.replacement)
                return tail[address - 0x20000000:address - 0x20000000 + length]
        result = probe.upload_count(Fake())
        self.assertEqual(int(result['state'], 16), self.state)
        self.assertEqual(result['calls'], 0)
        self.assertIsNone(result['gap_ms']['min'])


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(SOURCE.exists() and Uc, 'needs Z_30_0120.bin and unicorn')
class AppTraceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import slow_preview as sp
        from z30_extensions.plan import Plan
        cls.sp = sp
        cls.plan = Plan(extract_eg(SOURCE.read_bytes()), tail_base=0x20000000, card=True)
        sp.add(cls.plan)
        info = cls.plan.features['slow_preview']['app_trace']
        cls.code, cls.state = int(info['code'], 16) & ~1, int(info['state'], 16)

    def run_task(self, bits, recording):
        sp = self.sp
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        mu.mem_map(0x20000000, 0x100000)
        mu.mem_map(0x10000000, 0x700000)
        mu.mem_map(0xC1800000, 0x1200000)
        mu.mem_write(0x20000000, bytes(self.plan.tail))
        mu.mem_write(sp.REC, bytes([recording]))
        mu.mem_write(sp.APP_STATE, bytes([0, recording, 2, 0]))
        mu.mem_write(sp.APP_INFO + 0xC, bytes([7]))
        mu.mem_write(sp.REC_CONTROL, bytes([1, 0]))
        mu.mem_write(sp.MS_CLOCK, struct.pack('<I', 4242))
        mu.reg_write(UC_ARM_REG_R0, bits)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        for reg, value in ((UC_ARM_REG_R4, 0x44), (UC_ARM_REG_R11, 0xBB)):
            mu.reg_write(reg, value)
        mu.emu_start(self.code | 1, self.sp.APP_TASK + 8, count=200)
        self.assertEqual(mu.reg_read(UC_ARM_REG_SP), STACK - 36 - 0x14)
        self.assertEqual(mu.reg_read(UC_ARM_REG_R5), bits)
        self.assertEqual(mu.reg_read(UC_ARM_REG_R0), bits)
        saved = struct.unpack('<9I', bytes(mu.mem_read(STACK - 36, 36)))
        self.assertEqual((saved[0], saved[7]), (0x44, 0xBB))
        index = struct.unpack('<I', bytes(mu.mem_read(self.state + sp.APP_INDEX, 4)))[0]
        entry = bytes(mu.mem_read(self.state + sp.APP_RING, sp.APP_ENTRY))
        return index, entry

    def test_logs_while_recording(self):
        index, entry = self.run_task(0x20, 1)
        self.assertEqual(index, 1)
        self.assertEqual(struct.unpack('<IIIBBB', entry[:15]), (4242, 0x20, 0x00020100, 7, 1, 0))

    def test_idle_not_logged(self):
        index, _ = self.run_task(0x20, 0)
        self.assertEqual(index, 0)
