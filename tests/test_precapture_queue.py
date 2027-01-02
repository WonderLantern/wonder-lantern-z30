# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the Z30 JPEG queue through the native scheduler, SD task and finalizer."""
from pathlib import Path
import gc
import io
import json
import os
import struct
import sys
import unittest

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP,
                                   UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
except ImportError:
    Uc = None

try:
    import capstone
except ImportError:  # sdk_entry_copy, imported via precapture_queue_lab in setUpClass, disassembles stock code with it
    capstone = None

from z30_extensions.platform.z30_120 import BASE
from z30_extensions.features.card import icon_clip, ready_banner as osd
from z30_extensions.features.research import precapture_osd as badge

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
EG = os.environ.get('Z30_STOCK_EG')
CAMERA = ROOT / 'build/research/precapture-camera-first-original.jpg'
Q, ARENA, STACK = 0xc3000000, 0xc4000000, 0xc2f00000
REQ, OWNER, INFO, TAG, OBJ = 0xc2000000, 0xc2010000, 0xc2020000, 0xc2030000, 0xc2040000
BANKS, HEADER, DATA = 0xc2050000, 0xc2060000, 0xc9000000
FILE, CALLBACK, RETURN = 0xc1885fa8, 0x10001000, 0x10000010
CAP, CLOCK, SW0 = 0xc18a6fe8, 0xc18eb098, 0xc1f87a74
OK, BUSY, INVALID, STOP, IO_ERROR, TIMEOUT, DONE = range(7)
NO_MEMORY, REFUSED, STARTED = range(7,10)
POOL, MEDIA_CELL, NODES = 0xc1dbb8a0, TAG+512, 0xc2400000
POOL_BASE, UNIT, SLOT_BYTES = 0xd4e00000, 0x34c800, 0xd32000
HALF, FULL = 0x80000000, 0xc0000000
SDK_OK = 0x04370080
EPOCH = 51
MEDIA = 123
SLOT = 0xc23a5504 + 0x46*4
COMPLETE = CALLBACK + 256
DETAIL = BANKS + 512
STRIDE = 8*1024*1024


@unittest.skipUnless(Uc and capstone and (EG or SOURCE.exists()),
                     'requires Unicorn, capstone and Z30 C1.20')
class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        from precapture_queue_lab import lab
        from z30_extensions.container import extract_eg
        try:
            cls.plan, cls.f = lab(Path(EG).read_bytes() if EG else extract_eg(SOURCE.read_bytes()))
        except FileNotFoundError as error:
            raise unittest.SkipTest(str(error)) from error

    def setUp(self):
        self.addCleanup(self.free_machine)
        self.reset_machine()

    def free_machine(self):
        # The hooks and the machine refer to each other: without this every test keeps ~100 MB.
        self.u = None
        gc.collect()

    def reset_machine(self):
        self.free_machine()
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0x10000000, 0x3000000)
        u.mem_write(BASE, self.plan.source)
        for edit in self.plan.edits:
            u.mem_write(BASE+edit.offset, edit.replacement)
        u.mem_map(self.plan.tail_base, 0x10000)
        u.mem_write(self.plan.tail_base, bytes(self.plan.tail))
        u.mem_map(0xc1800000, 0x2000000)
        u.mem_map(ARENA, STRIDE*5)
        u.mem_map(DATA, STRIDE+4096)
        self.put(FILE+0x14, CALLBACK | 1)
        self.events, self.saved, self.chunks, self.rollback = [], {}, [], []
        self.releases, self.notices, self.closed, self.opens = [], [], [], []
        self.inject = None
        self.stops, self.completed, self.starts = [], [], []
        self.attrs = {0x57b:1,0x181a:3,0x1900:1,0x1818:0}
        self.tv = (6, 36)                                # 1/64 s
        self.bursts, self.buffers, self.returns, self.submissions = [], [], [], []
        self.shot_modes, self.later = [], []
        self.busy = self.deferred = self.af = 0
        self.called, self.stock_calls = [], 0
        self.paused = None
        self.heap_next = NODES
        self.tasks, self.task_starts, self.delays = [], [], []
        self.worker_input = []
        self.draws, self.clears, self.blend = [], [], 0x2001
        self.ready = 1
        self.sink = bytearray()
        self.active = 0
        self.put(OBJ+8, 99)
        for addr in (osd.IMAGE, osd.RECT, osd.VG_GETI, osd.VG_SETI, icon_clip.VG_SETIV, icon_clip.VG_VECTOR_SIZE,
                     CALLBACK, 0x10199e0a, 0x10199cdc, 0x10199e4e, 0x103388ba,
                     0x10461ec2, 0x10146de6, 0x10211ef0, 0x10211ee0, 0x10199e04,
                     0x10461e40, 0x10462776, 0x10204b0c, 0x102a2992, 0x102a2998,
                     0x102c8dc6, 0x102c8e00, 0x104617f8, 0x104611c6, 0x102a2a2a,
                     0x103636ae, 0x10461fd0, 0x102b0724, 0x10461c6c, 0x1036361e,
                     0x101993de, 0x10363fe6, 0x10462264, 0x10462270, 0x10363026, 0x10199bb0, 0x10199baa,
                     0x10188776, 0x1018917c, 0x101884be, 0x101883b2, 0x1018860a, 0x10196452,
                     0x10361fba, 0x10209202, 0x1022ff04, 0x10063a36, 0x1006316e, COMPLETE,
                     0x10211f4c, 0x10211f5e, 0x10204b7c, 0x101f5204, 0x10063166, 0x10065964,
                     0x10035fdc, 0x10035e6c, 0x10036440, 0x1021994a,
                     0x10199436, 0x10062a08, 0x10062cec, 0x10162eda, 0x103633f6,
                     0x10063174, 0x100652e4, 0x1018aa2a, 0x10195222, 0x10163090):
            u.hook_add(UC_HOOK_CODE, self.service, begin=addr, end=addr)
        self.sdk = self.f['sdk_entry'] & ~1
        self.put(Q+16396, self.f['sdk_entry'])
        for addr in (0x1020a630, self.sdk, 0x100cc588):
            u.hook_add(UC_HOOK_CODE, self.observe, begin=addr, end=addr)
        self.assertLessEqual(self.call('size'), 16384)
        self.assertEqual(self.call('icon'),0)
        self.assertEqual(self.call('enable',1),OK)
        self.assertEqual(self.begin(), OK)

    def put(self, addr, *words):
        self.u.mem_write(addr, struct.pack('<'+'I'*len(words), *words))

    def get(self, addr):
        return struct.unpack('<I', self.u.mem_read(addr, 4))[0]

    def observe(self,u,pc,size,data):
        a,b = u.reg_read(UC_ARM_REG_R0),u.reg_read(UC_ARM_REG_R1)
        if pc == 0x1020a630:
            self.stock_calls += 1
        elif pc == self.sdk:
            self.shot_modes.append((self.attrs.get(0x57b), self.attrs.get(0x1900)))
            self.bursts.append((struct.unpack('<5I',u.mem_read(a,20)),b))
        else:
            self.returns.append((a,b))

    def service(self, u, pc, size, data):
        a,b,c,d = [u.reg_read(reg) for reg in self.regs()]
        self.called.append((pc,a,b))
        result = 0
        if pc == 0x10035fdc:
            self.tasks.append(struct.unpack('<14I',u.mem_read(a,56)))
            result = 0xffffffff if self.inject=='task_create' else 0x010000ff
        elif pc == 0x10035e6c:
            self.assertEqual(b,1)
            result = int(self.inject=='task_config')
        elif pc == 0x10036440:
            self.task_starts.append((a,b))
            result = int(self.inject=='task_start')
        elif pc == 0x1021994a and a == 5:                # a file waiting in the save task
            now = self.get(CLOCK) + 5
            self.put(CLOCK, now)
            while self.later and self.later[0][0] <= now:
                self.later.pop(0)[1]()
        elif pc == 0x1021994a:
            self.delays.append(a)
            if not self.worker_input:
                u.emu_stop()
                return
            self.put(CLOCK,self.get(CLOCK)+a)
            self.put(SW0,self.worker_input.pop(0))
        elif pc == osd.IMAGE:
            self.draws.append(bytes(u.mem_read(a,0x5c)))
        elif pc == osd.RECT:
            self.assertEqual(self.blend,osd.VG_BLEND_SRC)
            self.clears.append(struct.unpack('<7I',u.mem_read(a,28)))
        elif pc == osd.VG_GETI:
            result = {osd.VG_BLEND: self.blend, icon_clip.VG_MAX_SCISSOR_RECTS: 32, icon_clip.VG_SCISSORING: 0}[a]
        elif pc == osd.VG_SETI:
            self.assertIn(a,(osd.VG_BLEND, icon_clip.VG_SCISSORING))
            if a == osd.VG_BLEND:
                self.blend = b
        elif pc == CALLBACK:
            self.events.append(a)
            if a == 0x041a0031:
                self.assertEqual(self.get(FILE+0x20), 0)
                self.assertEqual(self.get(self.get(b+12)+0x324+4*self.get(b+0x7c)), 0)
        elif pc == 0x10199e4e:
            result = self.ready
        elif pc == 0x10146de6:
            self.releases.append((a,b))
        elif pc == 0x10461e40:
            self.active = a
            self.sink.clear()
            self.put(OBJ+16, 0, 0, 0, 0, 0, 0)
            result = 0 if self.inject == 'lookup' else OBJ
        elif pc == 0x10462776:
            self.opens.append(self.active)
            result = 0 if self.inject == 'open' else SDK_OK
        elif pc == 0x102c8dc6:
            self.assertEqual(a, 99)
            self.chunks.append(c)
            n = c-1 if self.inject == 'short' else c
            if self.inject == 'write' or (self.inject == 'second' and len(self.chunks)==2):
                n, result = 0, 0xffffffff
            self.sink.extend(u.mem_read(b,n))
            self.put(d,n)
        elif pc == 0x102c8e00:
            self.closed.append(self.active)
            if self.inject == 'close':
                result = 0xffffffff
        elif pc == 0x10461fd0:
            result = 0 if self.inject == 'flush' else SDK_OK
        elif pc == 0x102b0724 and a == 0x041e0002:
            ident = self.get(b)
            self.assertEqual(ident, self.active)
            self.assertNotIn(ident, self.saved)
            self.saved[ident] = bytes(self.sink)
            self.notices.append(bytes(u.mem_read(b,20)))
        elif pc == 0x10461c6c:
            self.rollback.append(a)
        elif pc == 0x1022ff04:
            self.stops.append((self.get(a),self.get(a+4)))
        elif pc == COMPLETE:
            self.completed.append(a)
        elif pc == 0x10462264:
            result = OBJ+256
        elif pc == 0x102b0724 and a == 0x041e0001:
            self.starts.append(self.get(b))
        elif pc == 0x101993de:
            result = int(self.inject != 'absent')
        elif pc == 0x1036361e and self.inject == 'media':
            result = SDK_OK+7
        elif pc == 0x10461ec2 and self.inject == 'revoked':
            result = 1
        elif pc == 0x10188776:
            result = self.attrs.get(a,0)
        elif pc == 0x1018917c:
            self.assertEqual((a,b),(0x1808,8))
            u.mem_write(c,struct.pack('<hHi',self.tv[0],0,self.tv[1]))
        elif pc == 0x10211f4c:  # metadata only, no JPEG allocations via the heap
            self.assertLess(a,65536)
            result = self.heap_next
            self.heap_next += (a+7)&~7
        elif pc == 0x10204b7c:
            self.buffers.append((a,b))
            if self.inject == 'full':
                self.put(SW0,FULL)
            elif self.inject == 'up':
                self.put(SW0,0)
            elif self.inject == 'late':
                self.put(CLOCK,601)
            elif self.inject == 'swap':
                self.put(MEDIA_CELL,MEDIA+1)
            elif self.inject == 'busy':
                self.busy = 1
            elif self.inject == 'mode':
                self.attrs[0x57b] = 0
        elif pc == 0x101f5204:
            result = self.deferred
        elif pc in (0x1006316e,0x10063166):   # AF state 0xc23a63c0: set while half pressed
            result = self.af
        elif pc == 0x10065964:                # stays an admission gate (generic busy here)
            result = self.busy
        elif pc == 0x10199436:
            u.mem_write(b,bytes(c))
            if self.inject == 'sdk_busy':
                self.busy = 1
        elif pc in (0x10062cec,0x10063174,0x103633f6):
            result = 1
        elif pc == 0x100652e4:
            self.submissions.append(bytes(u.mem_read(a,8)))
            result = 1
            if self.inject == 'early_frame':
                # The capture has started; pause before the entry returns.
                self.inject = None
                u.reg_write(UC_ARM_REG_R0, result)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                self.paused = u.context_save()
                u.emu_stop()
                return
            if self.inject == 'slot_race':
                self.put(SLOT,COMPLETE|1)
        u.reg_write(UC_ARM_REG_R0, result)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    @staticmethod
    def regs():
        return UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

    def call(self, fn, *args, stack=STACK):
        if isinstance(fn, str):
            if fn != 'size':
                args = (Q, *args)
            fn = self.f['pc_'+fn]
        self.u.reg_write(UC_ARM_REG_SP, stack)
        self.u.reg_write(UC_ARM_REG_LR, RETURN|1)
        for reg,value in zip(self.regs(),args):
            self.u.reg_write(reg,value)
        try:
            self.u.emu_start(fn|1, RETURN, count=10000000)
        except Exception as error:
            self.fail_at = hex(self.u.reg_read(UC_ARM_REG_PC))
            raise AssertionError(f'{fn:#x} stopped at {self.fail_at}') from error
        if self.paused is not None and stack == STACK:
            return None    # stopped inside the call (see early_frame)
        self.assertEqual(hex(self.u.reg_read(UC_ARM_REG_PC)),hex(RETURN))
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP),stack)
        return self.u.reg_read(UC_ARM_REG_R0)

    def resume(self):
        context, self.paused = self.paused, None
        self.u.context_restore(context)
        self.u.emu_start(self.u.reg_read(UC_ARM_REG_PC)|1, RETURN, count=10000000)
        self.assertEqual(hex(self.u.reg_read(UC_ARM_REG_PC)),hex(RETURN))
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP),STACK)
        return self.u.reg_read(UC_ARM_REG_R0)

    def controller(self, free=80, initial_tick=True):
        # Use the ROM configuration directly. No injected free-list pointers.
        # Only the backing RAM and the metadata heap are synthetic.
        self.u.mem_write(Q,bytes(16392))
        self.assertEqual(self.call('enable',1),OK)
        self.photo_view()
        self.assertEqual(self.get(0x101410b4),0x11572a04)
        table = self.get(0x101410b4)
        self.assertEqual(self.get(self.get(table+14*4)+4),0x400000)
        config = self.get(table+16*4)
        self.assertEqual(config,0x11573194)
        self.assertEqual(self.get(config+8),UNIT)
        self.assertEqual(self.get(config+4),80*UNIT)
        self.u.mem_map(POOL_BASE,80*UNIT)
        self.put(0xc2664734+16*4,self.get(config+16))
        self.put(MEDIA_CELL,MEDIA)
        self.put(0xc18a6ca8,12)
        self.assertEqual(self.call(0x100cc3a2,config,16),1)
        self.assertEqual(self.get(POOL),POOL_BASE)
        if free<80:
            self.assertTrue(self.call(0x100cc512,OBJ,16,(80-free)*UNIT))
        self.assertEqual(self.available(),free)
        if initial_tick:
            self.assertEqual(self.tick(10,0),BUSY)

    def test_selection_during_install_is_busy_even_for_off(self):
        self.controller(initial_tick=False)
        self.put(Q + (34 + 5*4 + 7 + 8 + 7)*4, 1)  # installed
        before = self.u.mem_read(Q, self.call('size'))
        for mode in range(4):
            self.assertEqual(self.call('select', mode, MEDIA_CELL, self.plan.features['jpeg_callback']), BUSY)
            self.assertEqual(self.u.mem_read(Q, len(before)), before)

    def test_native_task_polls_half_press(self):
        self.controller(initial_tick=False)
        callback = self.plan.features['jpeg_callback']
        self.assertEqual(self.call('install',MEDIA_CELL,callback),OK)
        self.assertEqual(self.call('install',MEDIA_CELL,callback),BUSY)
        self.assertEqual(len(self.tasks),1)
        task,_,trampoline,priority,stack = self.tasks[0][:5]
        self.assertEqual((trampoline,priority,stack),(0x1021986d,32,16384))
        self.assertEqual(self.task_starts,[(0x010000ff,task)])
        # Replay the kernel dispatch convention. Stop at the sixth sleep.
        self.worker_input = [HALF,HALF,HALF,HALF,0]
        self.u.reg_write(UC_ARM_REG_R0,task)
        self.u.reg_write(UC_ARM_REG_R1,task)
        self.u.reg_write(UC_ARM_REG_SP,STACK)
        self.u.emu_start(trampoline,RETURN,count=1_000_000)
        self.assertEqual(self.delays,[50]*6)
        self.assertEqual(len(self.bursts),1)
        self.assertEqual(self.get(SLOT),callback)
        self.assertEqual(self.stops,[(0,0)])
        self.assertEqual(self.available(),60)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(300,0),OK)
        self.assertEqual(self.tick(350,0),DONE)
        self.assertEqual(self.available(),80)

    def test_no_retry_after_partial_task_creation(self):
        for failure in ('task_create','task_config','task_start'):
            with self.subTest(failure=failure):
                self.reset_machine()
                self.controller(initial_tick=False)
                self.inject=failure
                callback = self.plan.features['jpeg_callback']
                self.assertEqual(self.call('install',MEDIA_CELL,callback),IO_ERROR)
                self.assertEqual(self.call('install',MEDIA_CELL,callback),INVALID)
                self.assertEqual(len(self.tasks),1)
                self.assertEqual(len(self.task_starts),int(failure=='task_start'))
                self.assertEqual(self.call('icon'),0)
                self.assertFalse(self.buffers)

    def available(self):
        return self.call(0x100cc63c,16,UNIT)

    def key(self,ms,sw):
        self.put(CLOCK,ms)
        previous = self.get(0xc1f87c38)
        self.put(0xc1f87bfc,sw)
        self.call(0x101e337e)
        self.assertEqual(struct.unpack('<5I',self.u.mem_read(SW0,20)),
                         (sw,previous,sw^previous,sw&~previous,previous&~sw))

    def tick(self,ms,sw=HALF):
        self.key(ms,sw)
        return self.call('tick',MEDIA_CELL,self.plan.features['jpeg_callback'])

    def press(self):
        self.assertEqual(self.tick(100),BUSY)
        self.assertEqual(self.tick(179),BUSY)
        self.assertFalse(self.bursts)
        return self.tick(180)

    def fast_ready(self, **changes):
        self.automatic(**changes)
        self.assertEqual(self.call('select', 0, MEDIA_CELL, self.plan.features['jpeg_callback']), OK)
        self.assertEqual(self.call('fast_bind', ARENA, MEDIA_CELL, self.plan.features['jpeg_callback']), 1)
        self.put(ARENA, 1)
        self.key(70, 0)
        self.call('fast_tick')
        self.assertEqual(self.get(ARENA), 2)
        self.assertEqual(self.call('icon'), 1)
        self.assertFalse(self.writes)

    def fast_half(self):
        for ms in (100, 179, 200, 300, 10000):
            self.key(ms, HALF)
            self.call('fast_tick')
        self.assertEqual(self.get(ARENA), 3)
        self.assertEqual(self.bursts, [((0, 0, 1, 0, 1), self.plan.features['jpeg_callback'])])
        self.assertEqual(self.shot_modes, [(1, 1)])
        self.assertEqual(self.attrs[0x181a], 3)
        self.assertFalse(self.opens or self.buffers)
        self.put(ARENA, 4)
        self.assertEqual(self.call('icon'), 2)

    def test_fast_half_press_only_starts_one_pure_jpeg_group(self):
        self.fast_ready(k502=1)
        original = self.settings.copy()
        self.fast_half()
        self.key(10020, 0)
        self.assertEqual(self.get(ARENA+8), 1)
        self.assertEqual(self.get(ARENA+4), 0)
        self.end_shot()
        self.put(ARENA, 1)
        self.call('fast_tick')
        self.assertEqual(self.settings, original)
        self.assertEqual(len(self.bursts), 1)

    def fast_clock(self):
        ticks = [12345]
        def clock(u, pc, size, regs):
            lo, hi = regs
            u.reg_write(UC_ARM_REG_R0 + lo, ticks[0])
            u.reg_write(UC_ARM_REG_R0 + hi, 0)
            u.reg_write(UC_ARM_REG_PC, (pc+4) | 1)
        for i in range(0, len(self.plan.tail)-3, 2):
            a, b, c, d = self.plan.tail[i:i+4]
            if a >> 4 == 5 and b == 0xec and c == 14 and d & 15 == 15:
                site = self.plan.tail_base + i
                self.u.hook_add(UC_HOOK_CODE, clock, (d >> 4, a & 15), begin=site, end=site)
        return ticks

    def test_fast_mechanical_release_after_handoff_exactly_once(self):
        self.fast_ready(k502=0)
        original = self.settings.copy()
        self.fast_half()
        # The SW2 hook must not replace the earlier physical timestamp.
        ticks = self.fast_clock()
        self.key(10010, FULL)
        self.assertEqual(self.get(ARENA+4), 12345)
        ticks[0] = 98765
        self.assertEqual(self.call('sw2'), 1)
        self.assertEqual(self.get(ARENA+4), 12345)
        self.put(ARENA, 5)
        self.assertEqual(self.call('sw2'), 1)
        self.end_shot()
        self.call('fast_tick')
        self.assertEqual(len(self.bursts), 1)
        self.put(ARENA, 6)
        for ms in (10030, 10040, 10050):
            self.key(ms, 0)
            self.call('fast_tick')
        self.assertEqual(self.shot_modes, [(1, 1), (0, 1)])
        self.assertEqual(self.bursts[-1][0], (0, 0, 0, 0, 1))
        self.assertEqual(self.attrs[0x181a], 0)
        self.end_shot()
        self.call('fast_tick')
        self.assertEqual(self.settings, original)
        self.assertEqual(self.get(ARENA), 0)
        self.assertEqual(self.call('icon'), 0)

    def test_fast_quality_changed_in_standby_and_late_format_ack(self):
        # 2 = a single two-record request, 3 = only a terminal RAW
        # completion was visible despite two DCIM files on C1.20.
        for fmt, files in [(1, (1,)), (0, (0, 1)), (0, (1, 0)), (0, (2,)), (0, (3,))]:
            with self.subTest(fmt=fmt, files=files):
                self.reset_machine()
                self.fast_ready(k502=3)
                self.settings[0x502] = fmt
                self.follow()
                original = self.settings.copy()
                ticks = self.fast_clock()
                self.fast_half()
                self.key(10010, FULL)
                self.end_shot()
                self.key(10030, 0)
                self.put(ARENA, 8)
                self.lag = True
                self.call('fast_tick')
                self.assertEqual(self.settings[0x502], fmt)
                self.assertEqual(self.attrs[0x181a], 3)
                self.assertEqual(len(self.bursts), 1)
                self.lag = False
                self.follow()
                self.call('fast_tick')
                self.assertEqual(self.get(ARENA), 9)
                self.assertEqual(self.attrs[0x181a], fmt)
                self.assertEqual(self.shot_modes, [(1, 1), (0, 1)])
                self.end_shot()
                for index, kind in enumerate(files):
                    self.put(REQ+12, OWNER)
                    self.put(REQ+0x7c, 2 if kind == 2 else 1)
                    self.put(REQ+0xb0, 0x100+(kind & 1))
                    if kind == 2:
                        self.put(REQ+0x140, 0x101)
                    self.call('enter', REQ)
                    if kind >= 2:
                        self.put(REQ+0x7c, 0)
                    ticket = self.call('leave', REQ)
                    self.assertEqual(ticket, 0xffffffff-kind)
                    self.call('fast_tick')
                    self.assertEqual(self.get(ARENA), 9)
                    ticks[0] += 1000
                    self.call('ack', ticket)
                    if kind == 3:
                        self.call('fast_tick')
                        self.assertEqual(self.get(ARENA), 9)
                        ticks[0] += 12000001
                        self.put(FILE+0x20, REQ)
                        self.call('fast_tick')
                        self.assertEqual(self.get(ARENA), 9)
                        self.put(FILE+0x20, 0)
                    self.call('fast_tick')
                    self.assertEqual(self.get(ARENA), 10 if index+1 == len(files) else 9)
                self.assertEqual(self.settings, original)
                self.put(ARENA, 11)
                self.call('fast_tick')
                self.assertEqual(self.get(ARENA), 10)
                self.assertEqual(len(self.bursts), 2)
                # Simulate worker re-arm. A held key cannot start another group.
                self.put(ARENA, 1)
                for ms in (10100, 10300):
                    self.key(ms, HALF)
                    self.call('fast_tick')
                self.assertEqual(self.get(ARENA), 1)
                self.key(10400, 0)
                self.call('fast_tick')
                self.assertEqual(self.get(ARENA), 2)
                self.assertEqual(self.get(ARENA+4), 0)
                self.assertEqual(self.call('icon'), 1)
                for ms in (10500, 10600, 10700):
                    self.key(ms, HALF)
                    self.call('fast_tick')
                self.assertEqual(self.get(ARENA), 3)
                self.assertEqual(len(self.bursts), 3)
                self.assertEqual(self.attrs[0x181a], 3)

    def test_fast_paired_native_writer_passes(self):
        self.fast_ready(k502=0)
        self.fast_clock()
        self.fast_half()
        self.key(10010, FULL)
        self.end_shot()
        self.key(10030, 0)
        self.put(ARENA, 8)
        self.call('fast_tick')
        self.assertEqual(self.get(ARENA), 9)
        self.end_shot()
        self.prepare(0x101, 1234, b'payload')
        self.put(REQ+0x7c, 2)
        self.put(REQ+0x140, 0x100, 0, INFO, BANKS, HEADER)
        self.put(REQ+0x10c, 0xff)  # invalid until the last pass
        self.put(OWNER+0x328, 0xab20)
        files = []

        def writer(u, pc, size, data):
            files.append(self.get(u.reg_read(UC_ARM_REG_R2)))
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        self.u.hook_add(UC_HOOK_CODE, writer, begin=0x1033df28, end=0x1033df28)
        for left, result in [(1, 2), (0, 0)]:
            self.schedule()
            self.call(0x1009fc82, 1)
            self.assertEqual(self.get(REQ+0x7c), left)
            self.assertEqual(self.call(0x100a6e52, REQ), result)
            self.call('fast_tick')
            self.assertEqual(self.get(ARENA), 9 if left else 10)
        self.assertEqual(files, [0x100, 0x101])
        self.put(ARENA, 11)
        self.call('fast_tick')
        self.assertEqual(self.get(ARENA), 10)
        self.assertEqual(len(self.bursts), 2)

    def test_fast_silent_does_not_force_mechanical(self):
        self.fast_ready(k502=3, k57b=1)
        original = self.settings.copy()
        self.fast_half()
        self.end_shot()
        self.put(ARENA, 6, 12345)
        self.call('fast_tick')
        self.assertEqual(self.get(ARENA), 0)
        self.assertEqual(self.settings, original)
        self.assertEqual(len(self.bursts), 1)

    def test_precapture_tv_floor_and_restore(self):
        self.automatic(k205=96, k20e=0)
        def read(u, pc, size, unused):
            u.reg_write(UC_ARM_REG_R0, 3 if pc == 0x103346bc else 1)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        for address in (0x103346bc, 0x10360d8e):
            self.u.hook_add(UC_HOOK_CODE, read, begin=address, end=address)
        for ms, on, want in [(100, 1, 144), (200, 0, 96), (300, 1, 144), (400, 1, 192), (500, 0, 192)]:
            if ms == 400:
                self.settings[0x205] = 192
            self.key(ms, 0)
            self.call('enable', on)
            self.call('speed')
            self.assertEqual(self.settings[0x205], want)

    def test_stock_start(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(self.bursts,[((0,0,1,0,8),self.get(SLOT))])
        self.assertEqual(self.get(SLOT),self.plan.features['jpeg_callback'])
        self.assertEqual(len(self.submissions),1)
        self.assertEqual(self.get(CAP+8)&255,2)
        self.assertEqual(self.get(CAP+0x38),1)
        self.assertEqual(self.get(CAP+0x3c),8)
        self.assertEqual(self.available(),60)
        self.assertEqual(self.call('icon'),2)
        self.assertEqual(self.buffers,[(POOL_BASE+i*UNIT,SLOT_BYTES) for i in (76,72,68,64,60)])
        self.assertEqual(self.call(0x100cc63c,16,0x7c00000),1)

    def test_partial_allocation_rolls_back_under_pressure(self):
        # A stock work extent needs 38 consecutive units. Exercise failure
        # before any lease and after one to four, then check coalescing.
        for free,obtained in ((41,0),(45,1),(49,2),(57,4)):
            with self.subTest(free=free):
                self.reset_machine()
                self.controller(free=free)
                self.assertEqual(self.press(),NO_MEMORY)
                self.assertEqual(len(set(self.returns)),obtained)
                self.assertTrue(all(pool==16 for _,pool in self.returns))
                self.assertEqual(self.available(),free)
                self.assertEqual(self.call(0x100cc63c,16,free*UNIT),1)
                self.assertFalse(self.bursts)
                self.assertFalse(self.buffers)

    def test_fragmentation_preserves_work_extent(self):
        self.controller()
        first = self.call(0x100cc512,OBJ,16,30*UNIT)
        middle = self.call(0x100cc512,OWNER,16,20*UNIT)
        self.assertTrue(first and middle)
        self.assertEqual(self.call(0x100cc588,first,16),1)
        self.assertEqual(self.available(),60)
        self.assertEqual(self.call(0x100cc63c,16,0x7c00000),0)
        self.assertEqual(self.press(),NO_MEMORY)
        self.assertEqual(self.available(),60)
        self.assertFalse(self.bursts)
        self.assertEqual(self.call(0x100cc588,middle,16),1)
        self.assertEqual(self.call(0x100cc63c,16,80*UNIT),1)

    def test_full_tap_between_ticks_keeps_precapture(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.units(1)
        pre = self.frame(16,200)
        self.key(220,FULL)
        self.key(223,HALF)
        self.units(1)
        post = self.frame(32,225)
        self.assertEqual(self.tick(240),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(250),OK)
        self.assertEqual(self.tick(260),OK)
        self.assertEqual(self.tick(270),OK)
        self.assertEqual(self.tick(280),DONE)
        self.assertEqual(self.tick(350),BUSY)
        self.assertEqual(self.tick(500),BUSY)
        self.assertEqual(len(self.bursts),1)
        self.assertEqual(self.saved,{16:pre,32:post})
        self.assertEqual(self.opens,[32,16])
        self.assertEqual(self.available(),80)

    # Camera trace 2026-12-20 (pre-jpeg2, H+, JPEG Basic, docs/jpeg-precapture-queue.md):
    # count events 0x04100078 at these offsets from the first frame after the press,
    # SW0 reported the full press 27 ms after that frame and the release 97 ms after
    # the last; each file job started 500-830 ms after its exposure.
    H_PLUS = (0,96,186,275,365,455,545,634,724,813,903,992,1082,1172,1261,1351,1440)
    KEY_SEEN, RELEASE_AFTER, FILE_LAG = 27, 97, 500

    def test_replay_measured_h_plus_boundary(self):
        self.controller()
        self.u.mem_write(Q+16400,b'\xee'*64)
        self.assertEqual(self.call('trace',1),1)     # Pre traces too (pre-jpeg3)
        self.assertEqual(self.press(),STARTED)
        first = 1000                                  # first exposure after the real press
        pre = [first-90*k for k in range(8,0,-1)]     # pre-capture frames, 90 ms apart
        exposures = pre+[first+o for o in self.H_PLUS]
        full = first+self.KEY_SEEN
        release = exposures[-1]+self.RELEASE_AFTER
        idents = {t:16*(i+1) for i,t in enumerate(exposures)}
        timeline = [(t,0,'unit',t) for t in exposures]
        last = 0
        for t in exposures:                           # serial file jobs, at least FILE_LAG late
            last = max(t+self.FILE_LAG,last+60)
            timeline.append((last,2,'file',t))
        timeline += [(t,1,'tick',None) for t in range(200,release+2000,50)]
        timeline += [(full,0,'key',FULL),(release,0,'key',0)]   # the key task samples SW0 on its own
        payloads, ended = {}, False
        for when,_,kind,t in sorted(timeline):
            if kind=='unit':
                self.put(CLOCK,when)
                self.units(1)
            elif kind=='key':
                self.key(when,t)
            elif kind=='file':
                payloads[idents[t]] = self.frame(idents[t],t)
            else:
                sw = HALF if when<full else FULL if when<release else 0
                result = self.tick(when,sw)
                if when>=release and not ended and result==STOP:
                    self.call(0x1020973c,0x04100079,0)
                    ended = True
        self.assertTrue(ended)
        kept = [idents[t] for t in pre[-5:]]          # 500 ms window, five slots
        posts = [idents[t] for t in exposures[len(pre):]]
        self.assertEqual(sorted(self.saved),sorted(kept+posts))
        self.assertEqual({k:self.saved[k] for k in kept+posts},{k:payloads[k] for k in kept+posts})
        # The frame exposed 27 ms before SW0 saw the press is a post frame: the
        # stock path saves it as it comes. The queue writes the kept pre-capture
        # frames after the burst, in exposure order.
        self.assertEqual(self.get(Q+7*4)-1,full-45-self.get(Q+3*4))
        self.assertEqual(self.opens,posts+kept)
        self.assertEqual(self.rollback,[idents[t] for t in pre[:3]])
        self.assertEqual(self.available(),80)
        # The trace tells the same story without changing it.
        magic,count,capacity,rows = self.trace()
        self.assertEqual(magic,0x31545150)
        self.assertLess(count,capacity)
        self.assertEqual([r[0] for r in rows],list(range(1,count+1)))
        counts = [r for r in rows if r[1]==2 and r[3]==0x04100078]
        self.assertEqual([r[2] for r in counts],exposures)
        self.assertEqual([r[7]>>16 for r in counts],list(range(1,len(exposures)+1)))
        decide = {r[6]>>8:r for r in rows if r[1]==8}
        self.assertEqual(sorted(decide),sorted(idents.values()))
        for t,ident in idents.items():
            self.assertEqual(decide[ident][5],int(t<full-45),ident)   # 1: queue takes it
        ctrl = [r[3] for r in rows if r[1]==7]
        self.assertEqual(ctrl[:2],[BUSY,STARTED])
        self.assertIn(STOP,ctrl)
        self.assertEqual(ctrl[-1],BUSY)
        self.assertIn(DONE,ctrl)
        started = next(r for r in rows if r[1]==7 and r[3]==STARTED)
        self.assertEqual(started[7],60)        # pool 16 free units after the five slots
        steps = [r for r in rows if r[1]==9]
        self.assertEqual(steps[-1][3],DONE)
        self.assertEqual(steps[-1][5],5|(3<<16))   # saved 5, cancelled 3
        # Off stops the trace.
        self.assertEqual(self.call('trace',0),0)
        self.key(5000,HALF)
        self.assertEqual(self.trace()[1],count)

    def test_af_state_does_not_block_own_burst(self):
        # On the camera (pre-jpeg4, AF-S) 0x1006316e/0x10063166 stayed non-zero
        # for the whole half press, so admission timed out and the stock entry
        # would answer 0x1d. The controller ignores them for its own burst only.
        self.controller()
        self.u.mem_write(Q+16400,b'\xee'*64)
        self.assertEqual(self.call('trace',1),1)
        self.af = 1
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(self.stock_calls,0)
        self.assertEqual(len(self.bursts),1)
        self.assertEqual(self.get(SLOT),self.plan.features['jpeg_callback'])
        gate = [r for r in self.trace()[3] if r[1]==10]
        self.assertEqual(gate[-1][5],(1<<4)|(1<<5))   # traced, but not blocking
        # Outside the controller's call the stock gate is unchanged.
        self.put(TAG+96,0,0,1,0,8)
        self.assertEqual(self.call(0x1020a630,TAG+96,COMPLETE|1),0x1d)
        self.af = 0

    def test_sdk_entry_copy_matches_stock(self):
        # Same request, same machine state: the copy calls the same functions with
        # the same arguments and returns the same code, unless the AF state is set.
        for af in (0,1):
            runs = []
            for entry in (0x1020a630, self.f['sdk_entry']):
                with self.subTest(af=af, entry=hex(entry)):
                    self.reset_machine()
                    self.controller()
                    self.af = af
                    self.put(TAG+96,0,0,1,0,8)
                    self.called.clear()
                    rc = self.call(entry,TAG+96,COMPLETE|1)
                    runs.append((rc, list(self.called)))
            if af:
                self.assertEqual(runs[0][0],0x1d)
                self.assertNotEqual(runs[1][0],0x1d)
                self.assertEqual([c for c in runs[1][1] if c[0] in (0x1006316e,0x10063166)],[])
            else:
                af_calls = [c for c in runs[0][1] if c[0] in (0x1006316e,0x10063166)]
                self.assertEqual(len(af_calls),2)
                self.assertEqual(runs[1],(runs[0][0],[c for c in runs[0][1] if c not in af_calls]))

    def test_frame_counted_before_entry_returns(self):
        # Camera (pre-jpeg5): with AF already locked the first frame's count
        # event arrived 45 ms into the SDK call, before the entry registered the
        # completion slot 0x46. That faulted as "not our capture".
        self.controller()
        self.tick(100); self.tick(179)
        self.inject = 'early_frame'
        self.assertIsNone(self.tick(180))
        self.assertEqual(self.get(SLOT),0)
        self.put(TAG+64,1)
        self.call(0x1020973c,0x04100078,TAG+64,stack=STACK-0x10000)
        self.assertEqual(self.get(CAP+0x40),1)
        self.assertEqual(self.resume(),STARTED)
        self.assertEqual(self.get(SLOT),self.plan.features['jpeg_callback'])
        self.assertEqual((self.get(Q+4),self.get(Q+15*4)),(1,0))   # LIVE, no fault
        self.units(2)    # later frames, slot registered
        self.assertEqual((self.get(Q+4),self.get(Q+15*4)),(1,0))

    # ---- Any release mode (automatic controller, as the card build runs it). ----
    USER = {0x57b: 0, 0x209: 0, 0x20a: 1, 8: 0, 0x570: 0, 0x571: 0, 0x57e: 0}   # single, mechanical
    BORROW = [(0x57b, 1), (0x209, 1), (0x20a, 2)]

    def automatic(self, row=2, **changes):
        self.settings, self.writes, self.lag = dict(self.USER), [], False
        self.settings.update({int(k[1:], 16): v for k, v in changes.items()})

        def stock_setting(u, pc, size, data):
            key, value = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            result = self.settings.get(key, 0)
            if pc == 0x10465990:
                self.settings[key] = value
                self.writes.append((key, value))
                if not self.lag:
                    self.follow()
                result = 1
            u.reg_write(UC_ARM_REG_R0, result)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        self.controller(initial_tick=False)
        for site in (0x10465984, 0x10465990):
            self.u.hook_add(UC_HOOK_CODE, stock_setting, begin=site, end=site)
        self.follow()
        self.focus(2)                                    # AF-S, in focus
        self.assertEqual(self.call('enable', 0), OK)
        self.assertEqual(self.call('select', row, MEDIA_CELL, self.plan.features['jpeg_callback']), OK)
        self.assertEqual(self.call('row'), row)
        self.assertEqual(self.cycle(50, 0), BUSY)

    def follow(self):
        """The capture side's own copy of the settings; 0x1900: 0 single, 1 H/H+, 2 L."""
        s = self.settings
        if 0x502 in s:
            self.attrs[0x181a] = s[0x502]
        self.attrs.update({0x57b: s[0x57b], 0x209: s[0x209], 0x20a: s[0x20a], 8: s[8],
                           0x1900: 0 if s[8] or not s[0x209] else 1 if s[0x20a] else 2})

    def focus(self, result, mode=1):
        self.put(0xC25A1E70, result)                     # 0 no result, 1 not in focus, 2 in focus
        self.u.mem_write(0xC237C7F9, bytes([mode]))      # 0 MF, 1 AF-S, 2 AF-C, 3 AF-A, 4 AF-F

    def cycle(self, ms, sw=HALF):
        self.key(ms, sw)
        return self.call('cycle')

    def expose(self, *times):
        for ms in times:
            self.put(CLOCK, ms)
            self.units(1)

    def file(self, ident, ms, at=None, quality=3):
        """One stock file job; the automatic queue binds it to its count event by itself."""
        if at:
            self.put(CLOCK, at)
        payload = self.prepare(ident, ms)
        self.u.mem_write(INFO+0x228, bytes([quality]))
        self.put(OWNER + 0x10, 1, 1, ident)              # a group of one JPEG
        self.schedule()
        self.consume()
        return payload

    def start_burst(self, *steps):
        for t in steps or (100, 150, 200):
            self.assertEqual(self.cycle(t), BUSY, t)
        self.assertEqual(self.cycle(250), STARTED)
        self.assertFalse(self.buffers)                   # nothing leased from the photo pool

    def end_burst(self, ms, sw=0):
        """Stock ends the silent burst; run until the mechanical shot is requested, if any."""
        self.call(0x1020973c, 0x04100079, 0)
        shots = len(self.bursts)
        for t in range(ms, ms + 200, 10):
            self.cycle(t, sw)
            if len(self.bursts) > shots:
                return t
        return None

    def end_shot(self):
        self.call(0x1020973c, 0x04100079, 0)
        self.put(CAP + 0x40, 0)

    def drain_cycles(self, sw=0, limit=3000):
        begin = self.get(CLOCK)
        for t in range(begin + 50, begin + limit, 50):
            if self.cycle(t, sw) == DONE:
                return t
        self.fail('batch not finished')

    def test_single_release_pre_frames_and_a_prompt_mechanical_shot(self):
        self.automatic()
        self.start_burst()
        self.assertEqual(self.writes, self.BORROW)
        self.expose(300, 390, 480, 570, 660, 750, 840)
        self.assertEqual(self.cycle(845), BUSY)
        self.key(850, FULL)                              # dated 805 after the key lag
        self.assertEqual(self.cycle(860, FULL), STOP)    # at once, no frame to wait for
        self.expose(930)                                 # the frame already under way
        fired = self.end_burst(1000, FULL)
        self.assertLessEqual(fired, 1020)
        # Only silent (0x57b) is restored before the one mechanical shot; release/speed follow right after.
        self.assertEqual(self.writes[3:], [(0x57b, 0)])
        self.assertEqual(self.settings, self.USER | {0x209: 1, 0x20a: 2})
        self.assertEqual([r for r, _ in self.bursts], [(0, 0, 1, 0, 56), (0, 0, 0, 0, 1)])
        self.assertEqual(self.shot_modes[-1], (0, 1))
        self.end_shot()
        # Promptly restores 0x20a and 0x209 once the mechanical shot ends, without waiting 1500 ms.
        self.assertEqual(self.cycle(1030, FULL), BUSY)
        self.assertEqual(self.writes[3:], [(0x57b, 0), (0x20a, 1), (0x209, 0)])
        self.assertEqual(self.settings, self.USER)
        frames = {16 * (i + 1): self.file(16 * (i + 1), t)
                  for i, t in enumerate((300, 390, 480, 570, 660, 750, 840, 930))}
        shot = self.file(144, 1100)
        # Stock saved all of them; the queue writes nothing itself.
        self.assertEqual(self.opens, [32, 48, 64, 80, 96, 144])
        self.assertEqual(self.saved, {k: frames[k] for k in (32, 48, 64, 80, 96)} | {144: shot})
        self.assertFalse(self.rollback)
        self.drain_cycles(FULL)
        self.assertEqual(self.opens, [32, 48, 64, 80, 96, 144])
        self.assertEqual(self.rollback, [16, 112, 128])   # 112, 128: silent frames after the press
        for t in range(50, 2500, 50):
            self.cycle(5000 + t, FULL if t < 1000 else 0)
        self.assertEqual(len(self.bursts), 2)
        self.assertEqual(self.available(), 80)

    def test_dropped_frames_are_taken_back_after_the_shot_is_saved(self):
        # Camera (pre-jpeg9): write-back met the stock save of the shot and both failed.
        self.automatic()
        self.start_burst()
        self.expose(300, 1150)
        self.key(1200, FULL)
        self.assertEqual(self.cycle(1210, FULL), STOP)
        self.assertIsNotNone(self.end_burst(1350, 0))
        self.end_shot()
        self.file(16, 300)
        self.file(32, 1150)
        at = self.get(CLOCK)
        for t in range(50, 550, 50):
            self.assertEqual(self.cycle(at + t, 0), BUSY)
        self.assertFalse(self.rollback)
        shot = self.file(48, 1400)                       # its file job comes 0.5 s after the exposure
        self.assertFalse(self.rollback)
        self.assertGreaterEqual(self.drain_cycles(), at + 1500)
        self.assertEqual(self.rollback, [16])
        self.assertEqual(self.saved[48], shot)
        self.assertEqual(sorted(self.saved), [32, 48])

    def test_file_waits_in_the_stock_queue_for_the_press(self):
        for press, saved in ((700, True), (None, False)):
            with self.subTest(press=press):
                self.reset_machine()
                self.automatic(k57b=1)                   # silent: saved as soon as it is decided
                self.start_burst()
                self.expose(300)
                if press:
                    self.later = [(press, lambda: self.put(Q + 7 * 4, press - 45 - self.get(Q + 3 * 4) + 1))]
                self.file(16, 300, at=600)
                self.assertEqual(self.opens, [16] if saved else [])
                self.assertGreaterEqual(self.get(CLOCK), press or 1145)
                self.assertLessEqual(self.get(CLOCK), (press or 1145) + 10)

    def test_saving_waits_for_the_mechanical_shot_but_not_forever(self):
        self.automatic()
        self.start_burst()
        self.expose(300)
        self.key(400, FULL)
        self.file(16, 300, at=600)                       # the shot never comes
        self.assertEqual(self.opens, [16])
        self.assertGreaterEqual(self.get(CLOCK), 1355)
        self.assertLess(self.get(CLOCK), 1370)

    def test_frame_option_keeps_the_newest_five_or_three(self):
        times = tuple(range(300, 1200, 120))             # RAW pace: 118 ms; eight frames
        for row, limit in ((2, 5), (3, 3)):
            with self.subTest(limit=limit):
                self.reset_machine()
                self.automatic(row)
                self.start_burst()
                self.expose(*times)
                self.key(1190, FULL)                     # dated 1145: seven frames before it
                self.assertEqual(self.cycle(1200, FULL), STOP)
                self.assertIsNotNone(self.end_burst(1210, FULL))
                self.end_shot()
                for i, t in enumerate(times):
                    self.file(16 * (i + 1), t)
                before = [16 * (i + 1) for i, t in enumerate(times) if t < 1145]
                self.assertEqual(self.opens[:limit], before[-limit:])
                self.assertNotIn(before[-limit - 1], self.opens)

    def test_frame_with_enough_newer_ones_leaves_before_the_press(self):
        for row, limit in ((2, 5), (3, 3)):
            with self.subTest(limit=limit):
                self.reset_machine()
                self.automatic(row)
                self.start_burst()
                times = [300 + 50 * i for i in range(limit + 1)]
                self.expose(*times)
                self.file(16, 300)
                self.assertFalse(self.opens)             # dropped, long before the time limit
                self.assertLessEqual(self.get(CLOCK), times[-1] + 60)

    def test_raw_frames_are_held_dropped_and_saved_by_stock(self):
        self.automatic(3)
        self.attrs[0x181a] = 1
        written = []

        def stock_save(u, pc, size, data):
            written.append((u.reg_read(UC_ARM_REG_R1), self.get(u.reg_read(UC_ARM_REG_R2))))
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        self.u.hook_add(UC_HOOK_CODE, stock_save, begin=0x102b696a, end=0x102b696a)
        self.start_burst()
        times = (300, 420, 540, 660, 780)
        self.expose(*times)
        self.key(850, FULL)
        self.assertEqual(self.cycle(860, FULL), STOP)
        self.assertIsNotNone(self.end_burst(870, FULL))
        self.end_shot()
        ids = [32 * (i + 1) + 1 for i in range(5)]       # type 1 in the low four bits
        for ident, t in zip(ids, times):
            self.file(ident, t, quality=1)
        self.file(32 * 6 + 1, 1000, quality=1)           # the mechanical shot, stock's own
        self.assertEqual(written, [(1, i) for i in ids[2:] + [193]])
        self.assertEqual(self.get(Q + 15*4), 0)          # no fault
        self.drain_cycles(FULL)
        self.assertEqual(self.rollback, ids[:2])

    def test_raw_plus_jpeg_is_refused(self):
        self.automatic()
        self.attrs[0x181a] = 0
        self.assertEqual(self.call('status'), 6)
        for t in (100, 200, 400):
            self.cycle(t)
        self.assertFalse(self.writes)
        self.assertFalse(self.bursts)
        self.attrs[0x181a] = 1
        self.assertEqual(self.call('status') == 6, False)

    def test_silent_frame_after_the_press_stays_without_a_mechanical_shot(self):
        self.automatic()
        self.start_burst()
        self.expose(300, 390)
        self.key(400, FULL)                              # dated 355
        self.assertEqual(self.cycle(410, FULL), STOP)
        self.attrs[0x1b2e] = 1                           # the SDK never admits the shot
        self.assertIsNone(self.end_burst(500, FULL))
        self.file(16, 300, at=2700)
        self.file(32, 390)
        self.assertEqual(self.opens, [16, 32])

    def test_slow_shutter_is_left_to_stock(self):
        # (steps per EV, value), 0x1818
        for tv, kind in (((24, 139), 0), ((24, 136), 0), ((6, 34), 0), ((192, 960), 0), ((24, 0), 0),
                         ((24, -120), 0), ((24, 288), 2), ((24, 288), 3)):
            with self.subTest(tv=tv, kind=kind):
                self.reset_machine()
                self.automatic()
                self.tv, self.attrs[0x1818] = tv, kind
                for t in (100, 150, 200, 250, 400, 900):
                    self.cycle(t)
                self.cycle(950, FULL)
                self.cycle(1000, 0)
                self.assertFalse(self.writes)            # the user's settings were never touched
                self.assertFalse(self.bursts)
                self.assertFalse(self.stops)
                self.assertEqual(self.call('status'), 10)
                # Faster again: the next press works and the status clears.
                self.tv, self.attrs[0x1818] = (24, 144), 0
                self.cycle(1100, 0)
                for t in (1200, 1290, 1340, 1390):
                    self.cycle(t)
                self.assertEqual(len(self.bursts), 1)
                self.assertNotEqual(self.call('status'), 10)

    def test_shutter_at_the_limit_or_unreadable_still_starts(self):
        for tv in ((24, 144), (24, 140), (6, 36), (192, 1134), (24, 288), (0, 0), (-1, 5)):
            with self.subTest(tv=tv):
                self.reset_machine()
                self.automatic()
                self.tv = tv
                self.start_burst()

    def test_single_shot_request_follows_attribute_1818(self):
        for kind, word in ((0, 0), (1, 0), (2, 1), (3, 1), (4, 0)):
            with self.subTest(kind=kind):
                self.reset_machine()
                self.automatic()
                self.start_burst()
                self.attrs[0x1818] = kind                # Bulb / Time never start a burst
                self.expose(290)
                self.key(300, FULL)
                self.assertEqual(self.cycle(350, FULL), STOP)
                self.assertIsNotNone(self.end_burst(400, FULL))
                self.assertEqual([r for r, _ in self.bursts[1:]], [(0, 0, word, 0, 1)])
                stops = len(self.stops)
                self.cycle(500, FULL)
                self.assertEqual(len(self.stops), stops)
                self.expose(510)
                self.cycle(550, FULL)
                self.assertEqual(len(self.stops), stops + 1)   # one frame, key still down

    def test_mechanical_shot_gives_up_when_settings_do_not_follow(self):
        self.automatic()
        self.start_burst()
        self.expose(290)
        self.key(300, FULL)
        self.assertEqual(self.cycle(350, 0), STOP)
        self.lag = True
        self.assertIsNone(self.end_burst(400))
        for t in range(650, 2600, 50):
            self.cycle(t, 0)
        self.file(16, 290)
        self.drain_cycles()
        self.assertEqual(len(self.bursts), 1)
        self.assertEqual(self.opens, [16])
        self.assertEqual(self.settings, self.USER)

    def test_mechanical_continuous_release_goes_on_with_the_own_shutter(self):
        self.automatic(k209=1, k20a=0)                   # L
        self.start_burst()
        self.assertEqual(self.writes, [(0x57b, 1), (0x20a, 2)])
        self.expose(300, 390)
        self.key(400, FULL)
        self.assertEqual(self.cycle(410, FULL), STOP)
        self.assertIsNotNone(self.end_burst(500, FULL))
        self.assertEqual(self.settings, self.USER | {0x209: 1, 0x20a: 0})
        self.assertEqual(self.bursts[-1][0], (0, 0, 1, 0, 56))
        self.assertEqual(self.shot_modes[-1], (0, 2))
        stops = len(self.stops)
        self.cycle(1500, FULL)
        self.assertEqual(len(self.stops), stops)         # runs while held
        self.cycle(1550, 0)
        self.assertEqual(len(self.stops), stops + 1)
        self.end_shot()
        self.file(16, 300)
        self.file(32, 390)
        self.drain_cycles()
        self.assertEqual(sorted(self.saved), [16])       # 32: the silent frame after the press
        self.assertEqual(self.rollback, [32])

    def test_sw2_hook_suppresses_physical_release_only_while_owned(self):
        sent = []
        self.put(0xc23a63c0, 0, 0, 0, 0)
        self.put(0x10063c44, 0x114eaf4c)

        def send_event(u, pc, size, data):
            ev, arg = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            val = self.get(arg) if arg else 0
            sent.append((ev, val))
            if ev == 0x1b:
                self.put(0xc23a63c8, self.get(0xc23a63c8) | (val & 0xffff))
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        self.u.hook_add(UC_HOOK_CODE, send_event, begin=0x100660f2, end=0x100660f2)
        self.u.hook_add(UC_HOOK_CODE, lambda u, *_: (u.reg_write(UC_ARM_REG_R0, 0), u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))),
                        begin=0x10199bc6, end=0x10199bc6)
        self.automatic()

        # IDLE: physical SW2 forwards normally to event 0x1b.
        self.call(0x1006384c)
        self.assertEqual(sent, [(0x1b, 0x100f0001)])
        self.assertEqual(self.get(0xc23a63c8), 1)
        sent.clear()
        self.put(0xc23a63c8, 0)

        # During calling == 1: do not suppress (if start() fails, press must not be lost).
        self.inject = 'early_frame'
        self.assertEqual(self.cycle(100), BUSY)
        self.assertEqual(self.cycle(150), BUSY)
        self.assertEqual(self.cycle(200), BUSY)          # borrows silent H+
        self.assertIsNone(self.cycle(250))               # pauses inside sdk_entry (calling == 1)
        self.assertIsNotNone(self.paused)
        paused_ctx = self.paused
        self.paused = None
        # Pause happened inside sdk_entry (calling == 1): SW2 must forward.
        self.call(0x1006384c, stack=STACK - 0x1000)
        self.assertEqual(sent, [(0x1b, 0x100f0001)])
        sent.clear()
        self.put(0xc23a63c8, 0)
        self.paused = paused_ctx
        self.assertEqual(self.resume(), STARTED)

        # LIVE (watching == 1, calling == 0): SW2 suppressed, edge recorded, STOP event 0x1d fires.
        self.put(CLOCK, 400)
        self.put(0xc23a63c8, 0x10)                       # SDK burst virtual release bit
        self.call(0x1006384c)
        self.assertEqual(sent, [])
        self.assertEqual(self.get(0xc23a63c8), 0x10)
        edge = self.get(Q + 7 * 4)
        self.assertGreater(edge, 0)
        self.assertNotEqual(edge, 0xffffffff)
        # Real ROM 0x10064eb6 with {0x10, 0} immediately sends 0x1d when bit 0x01 is absent.
        self.put(TAG, 0x10, 0)
        self.call(0x10064eb6, TAG)
        self.assertEqual(sent, [(0x1d, 0)])
        self.assertEqual(self.get(0xc23a63c8), 0)
        sent.clear()

        # Mechanical transition (shot == 1 and shot == 2): SW2 stays suppressed.
        self.assertEqual(self.cycle(410, FULL), STOP)
        self.assertEqual(self.call(0x1020973c, 0x04100079, 0), 0)
        # Keep the mechanical shot pending (0x57b still borrowed) while we probe shot == 1.
        self.lag = True
        self.assertEqual(self.cycle(420, FULL), BUSY)    # seals -> shot == 1, waits for 0x57b
        self.assertEqual(self.get(Q + 4), 2)             # SEALED
        self.call(0x1006384c)
        self.assertEqual(sent, [])
        self.lag = False
        # The test fixture only updates attrs on write when lag is False, so mirror the catch-up.
        self.attrs[0x57b] = self.settings[0x57b]
        # Settings follow -> shot fires (transitions through shot == 2 -> 0)
        for t in range(430, 600, 10):
            self.cycle(t, FULL)
            if len(self.bursts) > 1:
                break
        self.assertEqual(len(self.bursts), 2)
        self.end_shot()
        self.assertEqual(self.cycle(460, FULL), BUSY)    # shot == 0, restores 0x20a/0x209
        self.assertEqual(self.settings, self.USER)
        # After end_shot and restore complete: SW2 forwards normally again.
        self.call(0x1006384c)
        self.assertEqual(sent, [(0x1b, 0x100f0001)])

    def test_stop_clears_stale_physical_sw2_bit_fallback(self):
        rel = []

        def clear_sw2(u, pc, size, data):
            a = u.reg_read(UC_ARM_REG_R0)
            rel.append((self.get(a), self.get(a + 4)))
            self.put(0xc23a63c8, self.get(0xc23a63c8) & ~self.get(a))
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        self.u.hook_add(UC_HOOK_CODE, clear_sw2, begin=0x10065334, end=0x10065334)
        self.automatic()
        self.start_burst()
        self.put(0xc23a63c8, 0x11)                       # stale physical SW2 bit 0x01
        self.key(350, FULL)
        self.assertEqual(self.cycle(360, FULL), STOP)
        self.assertEqual(rel, [(1, 0)])
        self.assertEqual(self.get(0xc23a63c8), 0x10)

    def test_mechanical_continuous_tapped_restores_only_silent_first(self):
        self.automatic(k209=1, k20a=0)                   # L
        self.start_burst()
        self.assertEqual(self.writes, [(0x57b, 1), (0x20a, 2)])
        self.expose(300, 390)
        self.key(400, FULL)
        self.assertEqual(self.cycle(410, FULL), STOP)
        self.assertIsNotNone(self.end_burst(500, 0))     # released before burst ends
        self.assertEqual(self.writes[2:], [(0x57b, 0)])
        self.assertEqual(self.bursts[-1][0], (0, 0, 0, 0, 1))
        self.assertEqual(self.shot_modes[-1], (0, 1))
        self.end_shot()
        self.cycle(520, 0)
        self.assertEqual(self.writes[2:], [(0x57b, 0), (0x20a, 0)])
        self.assertEqual(self.settings, self.USER | {0x209: 1, 0x20a: 0})

    def test_audio_mic_late_confirmation_keeps_first_post_frame(self):
        from research.precapture.arm_lab import ArmMic, NO_EDGE
        from research.precapture.virtual_mic import Format, Scene, packets, render

        self.automatic(k57b=1)
        original = self.settings.copy()
        self.start_burst()
        epoch = self.get(Q + 8)
        fmt = Format()
        source = render(Scene('clap', onset_ms=403, duration_ms=500), fmt)
        mic = ArmMic(self, Q)
        self.assertEqual(mic.begin(fmt, epoch, 250), OK)
        pending = [300, 390, 480, 570, 670]
        decisions = []
        for packet in packets(source, fmt, epoch=epoch):
            now = packet.received_ms + 250
            if now >= 680:
                break
            while pending and pending[0] <= now:
                self.expose(pending.pop(0))
            self.put(CLOCK, now)
            result = mic.feed(packet)
            if result != NO_EDGE:
                self.assertEqual(result, OK)
                decisions.append((now, self.get(Q + 12) + self.get(Q + 28) - 1))
        self.assertFalse(pending)
        self.assertEqual(decisions, [(672, 650)])
        self.finish_audio_single(original)

    def test_audio_mic_manual_and_release_win_during_confirmation(self):
        from research.precapture.arm_lab import ArmMic, NO_EDGE
        from research.precapture.virtual_mic import Format, Scene, packets, render

        fmt = Format(16000, 1)
        source = render(Scene('clap'), fmt)
        for key in (0, FULL):
            with self.subTest(key=key):
                self.reset_machine()
                self.automatic(k57b=1)
                original = self.settings.copy()
                self.start_burst()
                epoch = self.get(Q + 8)
                mic = ArmMic(self, Q)
                self.assertEqual(mic.begin(fmt, epoch, 250), OK)
                outcomes = []
                for p in packets(source, fmt, epoch=epoch, sizes=(160,), lag_ms=0, jitter_ms=0):
                    now = 250 + p.received_ms
                    if now in (300, 390):
                        self.expose(now)
                    if now == 480:
                        self.key(475, key)
                    self.put(CLOCK, now)
                    result = mic.feed(p)
                    if result != NO_EDGE:
                        outcomes.append(result)
                    if now == 490:
                        break
                self.assertEqual(outcomes, [BUSY])
                self.assertEqual(self.cycle(495, key), BUSY if key else STOP)
                self.expose(500)
                if key:
                    self.assertEqual(self.cycle(505, key), STOP)
                self.assertIsNone(self.end_burst(550))
                for i, t in enumerate((300, 390, 500), 1):
                    self.file(i * 16, t)
                end = self.drain_cycles()
                self.cycle(end + 50, 0)
                self.cycle(end + 1600, 0)
                self.assertEqual(sorted(self.rollback), [] if key else [16, 32, 48])
                self.assertEqual(sorted(self.saved), [16, 32, 48] if key else [])
                self.assertEqual(self.settings, original)

    def test_audio_mic_python_and_arm_packet_parity(self):
        from research.precapture.arm_lab import ArmMic, NO_EDGE
        from research.precapture.impact import Framer, Impact
        from research.precapture.virtual_mic import Format, Scene, SCENES, packets, render

        mic = ArmMic(self, Q)
        epoch = EPOCH
        origin = 0
        for index, name in enumerate(SCENES):
            with self.subTest(name=name, epoch=epoch):
                if epoch != EPOCH:
                    origin = 0xffffff90 if index % 2 else 130
                    self.assertEqual(self.begin(epoch, origin), OK)
                fmt = Format((8000, 16000, 32000, 44100, 48000, 96000)[index % 6],
                             2 if name in ('right', 'antiphase') else 1 + index % 2)
                source = render(Scene(name, seed=600 + index), fmt)
                self.assertEqual(mic.begin(fmt, epoch, origin), OK)
                framer, ref = Framer(fmt, epoch), Impact(fmt)
                sizes = (fmt.frames // 2, 37, fmt.frames, 83)
                for packet in packets(source, fmt, sizes=sizes, epoch=epoch):
                    expected = NO_EDGE
                    for block in framer.feed(packet):
                        if ref.feed(block) is not None:
                            expected = OK
                    self.assertEqual(mic.feed(packet), expected, packet.first)
                self.assertEqual(self.get(Q + 28), ref.trigger + 1 if ref.trigger is not None else 0)
                now = (origin + 500) & 0xffffffff
                if ref.trigger is None:
                    self.assertEqual(self.call('edge', epoch, now, 0), OK)
                self.assertEqual(self.call('end', epoch, 0, now), OK)
                self.assertEqual(self.call('step', epoch, now + 1, MEDIA), DONE)
                epoch += 1

    def test_audio_mic_interruption_and_new_epoch(self):
        from research.precapture.arm_lab import ArmMic, BAD_BLOCK, NO_EDGE
        from research.precapture.virtual_mic import Format, Scene, packets, render

        fmt = Format(16000, 1)
        source = render(Scene('switch'), fmt)
        seq = list(packets(source, fmt, epoch=EPOCH, sizes=(fmt.frames,), lag_ms=0, jitter_ms=0))
        mic = ArmMic(self, Q)
        self.assertEqual(mic.begin(fmt, 0, 0), BAD_BLOCK)
        self.assertEqual(mic.begin(fmt, EPOCH, 0), OK)
        for p in seq[:22]:
            self.assertEqual(mic.feed(p), NO_EDGE)
        mic.inhibit(EPOCH, 270)
        for p in seq[22:]:
            self.assertEqual(mic.feed(p), NO_EDGE)
        self.assertEqual(self.get(Q + 28), 0)
        self.assertIn(seq[-1].pcm, bytes(self.u.mem_read(mic.state, 4096)))
        mic.stop(EPOCH)
        self.assertNotIn(seq[-1].pcm, bytes(self.u.mem_read(mic.state, 4096)))
        self.edge(430, 0)
        self.seal(0)
        self.assertEqual(self.drain(), DONE)
        epoch = EPOCH + 1
        self.assertEqual(self.begin(epoch, 1000), OK)
        self.assertEqual(mic.begin(fmt, epoch, 1000), OK)
        mic.stop(EPOCH)
        mic.inhibit(EPOCH, 900)
        for p in seq:
            self.assertEqual(mic.feed(p), NO_EDGE)
        events = []
        for p in packets(source, fmt, epoch=epoch):
            result = mic.feed(p)
            if result != NO_EDGE:
                events.append(result)
        self.assertEqual(events, [OK])
        self.assertEqual(self.get(Q + 28), 211)

    def test_audio_mic_lost_frame_cannot_complete_a_candidate(self):
        from dataclasses import replace
        from research.precapture.arm_lab import ArmMic, NO_EDGE
        from research.precapture.virtual_mic import Format, Scene, packets, render

        fmt = Format(44100, 2)
        src = render(Scene('clap'), fmt)
        seq = list(packets(src, fmt, sizes=(441,), lag_ms=0, jitter_ms=0, epoch=EPOCH))
        mic = ArmMic(self, Q)
        bad = seq[22]
        missing = replace(bad, first=bad.first+1, pcm=bad.pcm[fmt.stride:])
        for action in ('gap', 'release', 'stale', 'early', 'late'):
            with self.subTest(action=action):
                self.assertEqual(mic.begin(fmt, EPOCH, 0), OK)
                for p in seq[:22]:
                    self.assertEqual(mic.feed(p), NO_EDGE)
                if action == 'release':
                    mic.stop(EPOCH)
                next_packet = {'gap': missing, 'release': bad, 'stale': replace(bad, epoch=EPOCH - 1),
                               'early': replace(bad, received_ms=229), 'late': replace(bad, received_ms=251)}[action]
                for p in [next_packet] + seq[23:]:
                    self.assertEqual(mic.feed(p), NO_EDGE)
                self.assertEqual(self.get(Q+28), 0)

    def test_arm_audio_to_automatic_silent_single(self):
        from research.precapture.arm_lab import ArmGate, NO_EDGE

        self.automatic(k57b=1)
        original = self.settings.copy()
        self.start_burst()
        gate = ArmGate(self, Q, self.get(Q + 8), 250)
        quiet = struct.pack('<hh', 100, -100) * 480
        bang = struct.pack('<hhhh', 0, -16000, 0, 16000) * 240
        for t in range(250, 650, 10):
            if t in (300, 390, 480, 570):
                self.expose(t)
            self.put(CLOCK, t + 10)
            self.assertEqual(gate.feed(quiet, t, channels=2), NO_EDGE)
        self.put(CLOCK, 660)
        self.assertEqual(gate.feed(bang, 650, channels=2), OK)
        self.assertEqual(self.cycle(660, HALF), BUSY)
        self.expose(670)
        self.assertEqual(gate.feed(bang, 660, channels=2), NO_EDGE)
        self.finish_audio_single(original)

    def test_arm_audio_matches_integer_rms_reference(self):
        from dataclasses import replace
        from itertools import product
        from random import Random
        from research.precapture.arm_lab import ArmGate, NO_EDGE, STATE
        from tools.audio_trigger_lab import block_level, DEFAULT_RULE
        from tools.trigger_rule import OneShot

        rng = Random(172)
        rule = replace(DEFAULT_RULE, quiet_blocks=1)
        gate = ArmGate(self, Q, EPOCH, 0, rule)
        self.edge(250, 0)  # A matching ARM event must reach pc_edge and get BUSY, without saving a file.
        levels = (0, 1, rule.low - 1, rule.low, rule.low + 1, rule.high - 1, rule.high, rule.high + 1, 16000, 32767)
        for count, channels, level in product((80, 160, 320, 441, 480, 960), (1, 2), levels):
            signals = {
                'alternating': [level if i % 2 else -level for i in range(count)],
                'noise': [rng.randint(-level, level) for _ in range(count)],
                'negative rail': [-32768 if i % 2 else level for i in range(count)],
                'dc': [level] * count,
            }
            for kind, values in signals.items():
                with self.subTest(frames=count, channels=channels, level=level, kind=kind):
                    samples = values if channels == 1 else [x for v in values for x in (0, v)]
                    pcm = struct.pack(f'<{len(samples)}h', *samples)
                    self.put(STATE, EPOCH, 0, 0, 0)
                    reference = OneShot(rule, EPOCH, 0)
                    for tick, block in [(0, bytes(len(pcm))), (10, pcm)]:
                        event = reference.feed(EPOCH, tick, block_level(block, channels), now=tick + 10)
                        result = gate.feed(block, tick, channels=channels)
                        self.assertEqual(result, BUSY if event else NO_EDGE)

    def test_arm_audio_rejects_old_blocks_and_loses_to_cancel(self):
        from research.precapture.arm_lab import ArmGate, NO_EDGE, BAD_BLOCK

        gate = ArmGate(self, Q, EPOCH, 0)
        quiet = bytes(160)
        loud = struct.pack('<hh', -32768, 32767) * 40
        self.assertEqual(gate.feed(quiet[:158], 0), BAD_BLOCK)
        for tick in range(0, 100, 10):
            self.assertEqual(gate.feed(quiet, tick), NO_EDGE)
        self.assertEqual(gate.feed(loud, 100, epoch=EPOCH - 1), NO_EDGE)
        self.assertEqual(gate.feed(loud, 100, delay=9), NO_EDGE)
        self.assertEqual(gate.feed(loud, 100, delay=31), NO_EDGE)
        self.assertEqual(gate.feed(loud, 110), NO_EDGE)
        for tick in range(120, 220, 10):
            self.assertEqual(gate.feed(quiet, tick), NO_EDGE)
        self.edge(220, 0)
        self.assertEqual(gate.feed(loud, 220), BUSY)
        self.assertEqual(gate.feed(loud, 230), NO_EDGE)

    def test_manual_press_beats_delayed_audio(self):
        from tools.audio_trigger_lab import demo_levels, replay

        self.automatic(k57b=1)
        self.start_burst()
        event = replay(demo_levels(), epoch=self.get(Q + 8), start=250)
        self.expose(570, 640)
        self.key(655, FULL)
        self.put(CLOCK, 660)
        self.assertEqual(self.call('edge', event.epoch, event.tick, 1), BUSY)
        self.assertEqual(self.cycle(670, FULL), STOP)
        self.expose(720)
        self.assertIsNone(self.end_burst(770))
        for i, t in enumerate((570, 640, 720), 1):
            self.file(16 * i, t)
        self.drain_cycles()
        self.assertEqual(sorted(self.saved), [16, 32])
        self.assertEqual(self.rollback, [48])

    def test_audio_edge_in_automatic_silent_single(self):
        from tools.audio_trigger_lab import demo_levels, replay

        self.automatic(k57b=1)
        original = self.settings.copy()
        self.start_burst()
        event = replay(demo_levels(), epoch=self.get(Q + 8), start=250)
        self.expose(300, 390, 480, 570)
        self.put(CLOCK, 660)
        self.assertEqual(self.call('edge', event.epoch, event.tick, 1), OK)
        self.assertEqual(self.cycle(660, HALF), BUSY)
        self.expose(670)
        self.finish_audio_single(original)

    def finish_audio_single(self, original):
        self.assertEqual(self.cycle(680, HALF), STOP)
        self.expose(750)
        self.assertIsNone(self.end_burst(800))
        for i, t in enumerate((300, 390, 480, 570, 670, 750), 1):
            self.file(16 * i, t)
        end = self.drain_cycles()
        self.cycle(end + 50, 0)
        self.cycle(end + 1600, 0)
        self.assertEqual(sorted(self.saved), [16, 32, 48, 64, 80])
        self.assertEqual(self.rollback, [96])
        self.assertEqual(len(self.bursts), 1)
        self.assertEqual(self.settings, original)

    def test_silent_release_modes_keep_the_silent_shutter(self):
        # Continuous goes on while held; single keeps one frame after the press. No other shot.
        for single in (False, True):
            with self.subTest(single=single):
                self.reset_machine()
                self.automatic(k57b=1, k209=int(not single), k20a=1)
                self.start_burst()
                self.expose(300)
                self.key(400, FULL)                      # dated 355
                self.assertEqual(self.cycle(410, FULL), BUSY)
                self.expose(420)
                self.assertEqual(self.cycle(430, FULL), STOP if single else BUSY)
                self.expose(510)
                if not single:
                    self.assertEqual(self.cycle(520, FULL), BUSY)
                    self.assertEqual(self.cycle(600, 0), STOP)
                self.assertIsNone(self.end_burst(650))
                for i, t in enumerate((300, 420, 510)):
                    self.file(16 * (i + 1), t)
                self.drain_cycles()
                self.assertEqual(sorted(self.saved), [16, 32] if single else [16, 32, 48])
                self.assertEqual(self.rollback, [48] if single else [])
                self.assertEqual(len(self.bursts), 1)

    def test_self_timer_release_without_a_shot_and_silent_h_plus(self):
        self.automatic(k8=1)
        self.start_burst()
        self.assertEqual(self.writes, self.BORROW + [(8, 0)])
        self.expose(300)
        self.assertEqual(self.cycle(350, 0), STOP)
        self.assertIsNone(self.end_burst(400))
        self.file(16, 300)
        end = self.drain_cycles()
        self.assertFalse(self.saved)
        self.assertEqual(self.rollback, [16])
        self.assertEqual(len(self.bursts), 1)            # released: no mechanical shot
        self.cycle(end + 50, 0)
        self.cycle(end + 1600, 0)
        self.assertEqual(self.settings, self.USER | {8: 1})
        self.reset_machine()
        self.automatic(k57b=1, k209=1, k20a=2)           # already silent H+: nothing to change
        self.cycle(100)
        self.cycle(150)
        self.assertEqual(self.cycle(200), STARTED)
        self.assertFalse(self.writes)

    def test_half_press_without_focus_changes_nothing(self):
        for mode in (1, 2, 3, 4):
            for result in (0, 1):
                with self.subTest(mode=mode, result=result):
                    self.reset_machine()
                    self.automatic()
                    self.focus(result, mode)
                    for t in range(100, 3100, 50):       # no time limit, no setting touched
                        self.assertEqual(self.cycle(t), BUSY, t)
                    self.cycle(3100, 0)
                    self.cycle(4700, 0)
                    self.assertFalse(self.writes)
                    self.assertFalse(self.bursts)
                    # The next press, in focus, starts as usual.
                    self.focus(2, mode)
                    for t in (5000, 5050, 5100):
                        self.assertEqual(self.cycle(t), BUSY, t)
                    self.assertEqual(self.cycle(5150), STARTED)

    def test_starts_when_a_slow_af_gets_there(self):
        self.automatic()
        self.focus(0)
        for t in range(100, 2500, 50):
            self.assertEqual(self.cycle(t), BUSY, t)
        self.assertFalse(self.writes)
        self.focus(2)
        self.assertEqual(self.cycle(2500), BUSY)
        self.assertEqual(self.writes, self.BORROW)
        self.focus(0, 2)                                 # AF-C drops the result between cycles
        self.assertEqual(self.cycle(2550), STARTED)
        # The window counts from the focus, not from the key.
        self.assertGreaterEqual(self.get(Q + 12), 2350)
        self.expose(2600, 2690, 2780, 2870, 2960)
        self.key(3000, FULL)
        self.assertEqual(self.cycle(3010, FULL), STOP)
        self.assertIsNotNone(self.end_burst(3050, FULL))
        self.end_shot()
        for i, t in enumerate((2600, 2690, 2780, 2870, 2960)):
            self.file(16 * (i + 1), t)
        self.assertGreaterEqual(len(self.saved), 4)
        self.assertFalse(self.get(Q + 15 * 4))

    def test_waits_for_the_long_frames_of_starlight_view(self):
        self.automatic()
        self.put(CLOCK, 100)
        self.call('dark')                                # the last live-view frame of starlight view
        for t in range(150, 700, 50):
            self.assertEqual(self.cycle(t), BUSY, t)
        self.assertFalse(self.writes)
        self.assertEqual(self.cycle(750), BUSY)          # borrows the release settings
        self.assertEqual(self.writes, self.BORROW)
        self.assertEqual(self.cycle(800), STARTED)

    def test_full_press_before_focus_is_a_stock_shot(self):
        self.automatic()
        self.focus(0)
        self.cycle(100)
        self.cycle(200)
        self.focus(2)
        for t in range(250, 1000, 50):
            self.cycle(t, FULL)
        self.assertFalse(self.writes)
        self.assertFalse(self.bursts)

    def test_manual_focus_needs_no_af_result(self):
        self.automatic()
        self.focus(0, 0)
        self.start_burst()

    def test_waits_for_the_capture_side_and_gives_up_cleanly(self):
        self.automatic()
        self.lag = True
        for t in range(100, 1100, 50):
            self.assertEqual(self.cycle(t), BUSY, t)
        self.assertFalse(self.bursts)
        self.assertEqual(self.cycle(1100), TIMEOUT)
        self.lag = False
        self.cycle(1150, 0)
        self.cycle(2700, 0)
        self.assertEqual(self.settings, self.USER)
        self.assertEqual(self.available(), 80)
        for t in (3000, 3050, 3100):                     # the next press works again
            self.cycle(t)
        self.assertEqual(self.cycle(3150), STARTED)

    def test_borrowed_settings_respect_the_user(self):
        self.automatic(k570=2, k571=3)                   # silent mode would cancel this bracket
        self.cycle(100)
        self.cycle(150)
        self.assertEqual(self.cycle(200), REFUSED)
        self.assertFalse(self.writes)
        # A quick full press never changes anything.
        self.reset_machine()
        self.automatic()
        for t, sw in ((100, HALF), (150, FULL), (200, FULL), (250, 0)):
            self.cycle(t, sw)
        self.assertFalse(self.writes)
        # The user picks L while H+ is borrowed: that choice stays.
        for t, sw in ((300, HALF), (350, HALF), (400, HALF), (420, 0)):
            self.cycle(t, sw)
        self.assertEqual(self.writes, self.BORROW)
        self.settings[0x20a] = 0
        self.cycle(450, 0)
        self.cycle(2000, 0)
        self.assertEqual(self.settings, self.USER | {0x20a: 0})
        # Switching the feature off gives them back too; so does a fault.
        for fault in (False, True):
            with self.subTest(fault=fault):
                self.reset_machine()
                self.automatic()
                for t in (100, 150, 200):
                    self.cycle(t)
                if fault:
                    self.assertEqual(self.cycle(250), STARTED)
                    self.put(SLOT, CALLBACK | 1)
                    self.put(TAG + 768, 1)
                    self.call(0x1020973c, 0x04100078, TAG + 768)
                    self.assertEqual(self.get(Q + 4), 4)
                    self.put(SLOT, 0)
                    self.put(CAP, 0)
                    self.put(CAP + 8, 0)
                else:
                    self.cycle(210, 0)
                    self.call('select', 0, MEDIA_CELL, 0)
                self.cycle(300, 0)
                self.cycle(1900, 0)
                self.assertEqual(self.settings, self.USER)

    def test_full_ledger_starts_again_while_still_held(self):
        self.automatic()
        self.start_burst()
        for i in range(56):
            self.expose(260 + 90 * i)
        self.assertEqual(self.cycle(5300), STOP)
        self.assertIsNone(self.end_burst(5350, HALF))
        for i in range(56):
            self.file(16 * (i + 1), 260 + 90 * i)
        end = self.drain_cycles(HALF)
        self.assertFalse(self.saved)
        self.assertEqual(len(self.rollback), 56)
        self.assertIn(STARTED, [self.cycle(end + t) for t in range(50, 300, 50)])
        self.assertEqual(len(self.bursts), 2)

    def test_trace_is_saved_to_the_card_after_a_fault(self):
        files, writes = [], []

        def file_call(u, pc, size, data):
            a, b, c, d = [u.reg_read(reg) for reg in self.regs()]
            result = 0
            if pc == 0x102c89c4:
                files.append((bytes(u.mem_read(a, 14)), b, c))
                result = 7
            elif pc == 0x102c8a6a:
                self.assertEqual(a, 7)
                writes.append(bytes(u.mem_read(b, c)))
                self.put(d, c - short)
            u.reg_write(UC_ARM_REG_R0, result)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        short = 0
        for site in (0x102c89c4, 0x102c8a6a, 0x102c89ee):
            self.u.hook_add(UC_HOOK_CODE, file_call, begin=site, end=site)
        self.controller()
        self.assertEqual(self.call('trace', 1), 1)
        self.assertEqual(self.call('save'), 0)            # nothing recorded yet
        self.assertEqual(self.tick(20, HALF), BUSY)
        self.assertEqual(self.tick(101, HALF), STARTED)
        self.put(CLOCK, 5000)
        self.assertEqual(self.call('save'), 0)            # never during a burst
        # A foreign completion callback: the count event faults the batch.
        self.put(SLOT, CALLBACK | 1)
        self.put(TAG + 768, 1)
        self.call(0x1020973c, 0x04100078, TAG + 768)
        self.put(CAP + 8, 0)                              # stage, and +9: stock is idle again
        self.put(CAP, 0)
        self.put(SW0, 0)
        self.put(CLOCK, 6000)
        self.assertEqual(self.call('save'), 0)            # starts the quiet second
        self.put(CLOCK, 6900)
        self.assertEqual(self.call('save'), 0)
        self.put(CLOCK, 7000)
        short = 4
        self.assertEqual(self.call('save'), 0)            # short write: tried again
        short = 0
        self.assertEqual(self.call('save'), 1)
        self.assertEqual(self.call('save'), 0)            # once per change
        self.assertEqual(files, [(b'A:\\WL_PRE.TRC\0', 0x301, 0x20)] * 2)
        import precapture_trace as reader
        data = reader.parse(writes[-1][:16], writes[-1][16:])
        faults = [r for r in data['rows'] if r['type'] == 'fault']
        self.assertTrue(faults)
        line = int(faults[0]['values'][1], 16)
        source = (ROOT / 'research/precapture/jpeg_queue.c').read_text(encoding='utf-8').splitlines()
        self.assertIn('fault(q,INVALID)', source[line - 1])
        self.assertIn(f'jpeg_queue.c:{line}', reader.describe(faults[0]))

    def test_gate_trace_names_the_failing_condition(self):
        # pre-jpeg3 on the camera answered REFUSED, then TIMEOUT, on alternate
        # half presses. The gate entry says which check failed.
        self.controller()
        self.u.mem_write(Q+16400,b'\xee'*64)
        self.assertEqual(self.call('trace',1),1)
        self.attrs[0x57b] = 0                         # silent shooting off
        self.assertEqual(self.tick(100),REFUSED)
        gate = [r for r in self.trace()[3] if r[1]==10]
        self.assertEqual(len(gate),1)
        self.assertEqual(gate[0][3:6],(0,1<<5|1<<24,0))   # eligible bit 5: attribute 0x57b; ui state 1
        self.assertEqual(self.tick(150,0),BUSY)
        self.attrs[0x57b] = 1
        self.put(CAP+0x40,1)                          # stock burst count still set
        self.assertEqual(self.tick(200),BUSY)
        self.assertEqual(self.tick(300),BUSY)
        self.assertEqual(self.tick(700),TIMEOUT)
        gate = [r for r in self.trace()[3] if r[1]==10][1:]
        self.assertEqual([r[5] for r in gate],[0,1<<11,1<<11])   # admitted bit 11: CAP+0x40
        self.assertEqual([r[6] for r in gate],[0,100,500])
        self.assertFalse(self.bursts)

    def test_short_full_during_settle_aborts_start(self):
        self.controller()
        self.assertEqual(self.tick(100),BUSY)
        self.key(121,FULL)
        self.key(124,HALF)
        self.assertEqual(self.tick(181),REFUSED)
        self.assertEqual(self.tick(900),BUSY)
        self.assertFalse(self.buffers)
        self.assertFalse(self.bursts)

    def test_wrong_pool_layout_stays_idle(self):
        self.controller()
        self.put(POOL+8,0x80000)
        self.assertEqual(self.press(),NO_MEMORY)
        self.assertFalse(self.buffers)
        self.assertFalse(self.bursts)
        self.assertFalse(self.returns)

    def test_controller_watchdog_stops_only_owned_burst(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(self.tick(20180),TIMEOUT)
        self.assertEqual(self.tick(20230),TIMEOUT)
        self.assertEqual(self.stops,[(0,0)])
        self.assertEqual(self.available(),60)
        self.assertFalse(self.returns)

    def test_lost_lease_is_never_returned_to_pool(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        # The last allocation is the first checked during rollback.
        node = NODES+60*0x3c
        self.assertEqual(self.get(node),POOL_BASE+60*UNIT)
        lease=self.get(node+8)
        self.put(lease,OBJ)
        self.assertEqual(self.tick(190,0),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(200,0),OK)
        self.assertEqual(self.tick(210,0),IO_ERROR)
        self.assertNotIn((lease,16),self.returns)
        self.assertEqual(len(set(self.returns)),4)
        self.assertEqual(self.tick(310,0),IO_ERROR)
        self.assertEqual(self.get(lease),OBJ)

    def test_no_rearm_on_held_half_when_switch_cycles(self):
        self.controller()
        self.assertEqual(self.tick(100),BUSY)
        self.assertEqual(self.call('enable',0),OK)
        self.assertEqual(self.call('enable',1),OK)
        self.assertEqual(self.tick(300),BUSY)
        self.assertEqual(self.tick(500),BUSY)
        self.assertFalse(self.bursts)

    def test_held_pool_on_write_failure(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.units(1)
        self.frame(16,210)
        self.assertEqual(self.tick(220,FULL),BUSY)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(230,0),OK)
        self.inject='short'
        self.assertEqual(self.tick(240,0),IO_ERROR)
        self.assertEqual(self.tick(250),IO_ERROR)
        self.assertEqual(self.available(),60)
        self.assertFalse(self.returns)
        self.assertEqual(self.call('icon'),0)

    def test_busy_clears_before_deadline(self):
        self.controller()
        self.put(0xc18a6ca8,3)
        self.busy=1
        self.assertEqual(self.press(),BUSY)
        self.assertFalse(self.buffers)
        self.busy=0
        self.assertEqual(self.tick(350),STARTED)
        self.assertEqual(self.get(CAP+0x3c),3)
        self.units(4)
        self.assertEqual(self.get(CAP+0x40),4)
        self.assertEqual(self.tick(435),BUSY)
        self.assertFalse(self.stops)
        self.assertEqual(len(self.bursts),1)

    def test_two_real_bursts_and_late_file(self):
        self.controller(free=58)
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(len(set(self.buffers)),5)
        self.assertEqual(self.available(),38)
        self.units(1)
        pre = self.frame(16,190)
        self.assertEqual(self.tick(240,FULL),BUSY)
        self.units(1)
        post = self.prepare(32,260)
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.assertEqual(self.tick(270,0),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(280,0),OK)
        self.assertEqual(self.tick(290,0),BUSY)
        self.assertEqual(self.available(),38)
        self.assertFalse(self.returns)
        self.consume()
        self.assertEqual(self.tick(300,0),OK)
        self.assertEqual(self.tick(310,0),OK)
        self.assertEqual(self.tick(320,0),DONE)
        self.assertEqual(self.saved,{16:pre,32:post})
        self.assertEqual(self.opens,[32,16])
        self.assertEqual(self.available(),58)
        self.assertEqual(len(set(self.returns)),5)
        self.assertEqual(self.call('icon'),1)
        self.assertEqual(self.tick(330,0),BUSY)
        self.assertEqual(self.tick(340),BUSY)
        self.assertEqual(self.tick(430),STARTED)
        self.assertEqual(self.get(Q+8),2)
        self.units(1)
        self.frame(48,440)
        self.assertEqual(self.tick(460,0),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(470,0),OK)
        self.assertEqual(self.tick(480,0),OK)
        self.assertEqual(self.tick(490,0),DONE)
        self.assertEqual(self.rollback,[48])
        self.assertEqual(self.available(),58)
        self.assertEqual(len(self.returns),10)
        self.assertEqual(len(self.bursts),2)

    def test_empty_cancel(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(self.available(),60)
        self.assertEqual(self.tick(210,0),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(220,0),OK)
        self.assertEqual(self.tick(230,0),DONE)
        self.assertEqual(self.available(),80)
        self.assertEqual(len(self.returns),5)
        self.assertFalse(self.opens)

    def test_no_memory_no_request(self):
        self.controller(free=37)
        self.assertEqual(self.press(),NO_MEMORY)
        self.assertEqual(self.tick(500),BUSY)
        self.assertEqual(self.available(),37)
        self.assertFalse(self.bursts)
        self.assertFalse(self.returns)

    def test_admission_timeout_not_a_start(self):
        self.controller()
        self.busy=1
        self.assertEqual(self.press(),BUSY)
        self.assertEqual(self.tick(599),BUSY)
        self.busy=0
        self.assertEqual(self.tick(600),TIMEOUT)
        self.assertEqual(self.tick(800),BUSY)
        self.assertFalse(self.bursts)
        self.assertFalse(self.buffers)
        self.assertEqual(self.tick(810,0),BUSY)
        self.assertEqual(self.tick(900),BUSY)
        self.assertEqual(self.tick(980),STARTED)

    def test_preflight_rechecks_after_reserving(self):
        for injection in ('up','full','late','swap','busy','mode','sdk_busy'):
            with self.subTest(injection=injection):
                self.reset_machine()
                self.controller()
                self.inject=injection
                self.assertEqual(self.press(),REFUSED)
                self.assertEqual(len(self.bursts),int(injection=='sdk_busy'))
                self.assertEqual(len(self.returns),5)
                self.assertEqual(self.available(),80)
                self.assertFalse(self.submissions)
                self.assertEqual(self.get(SLOT),0)
                self.assertEqual(self.call('icon'),1)

    def test_format_silent_and_callback_guards(self):
        self.controller()
        for i,(attr,value) in enumerate(((0x181a,0),(0x181a,1),(0x57b,0),
                                          (0x1900,0),(0x1900,2),(0x1d04,2))):
            previous=self.attrs.get(attr,0)
            self.attrs[attr]=value
            self.assertEqual(self.tick(100+200*i),REFUSED)
            self.attrs[attr]=previous
            self.assertEqual(self.tick(200+200*i),BUSY)
            self.assertEqual(self.tick(210+200*i,0),BUSY)
        self.deferred=1
        self.assertEqual(self.tick(1400),REFUSED)
        self.deferred=0
        self.assertEqual(self.tick(1500,0),BUSY)
        self.put(SLOT+4,COMPLETE|1)
        self.assertEqual(self.tick(1600),BUSY)
        self.assertEqual(self.tick(1700),BUSY)
        self.assertEqual(self.tick(1800,FULL),BUSY)
        self.put(SLOT+4,0)
        self.assertEqual(self.tick(1900),BUSY)
        self.assertFalse(self.bursts)
        self.assertFalse(self.buffers)

    def test_slot_stolen_during_submission(self):
        self.controller()
        self.inject='slot_race'
        self.assertEqual(self.press(),INVALID)
        self.assertEqual(self.get(SLOT),COMPLETE|1)
        self.assertEqual(self.call('icon'),0)
        self.assertFalse(self.returns)
        self.assertEqual(self.tick(900,0),INVALID)
        self.assertFalse(self.stops)

    def test_no_quota_after_reservation(self):
        self.controller()
        self.put(0xc18a6ca8,1)
        self.assertEqual(self.press(),REFUSED)
        self.assertEqual(self.available(),80)
        self.assertEqual(len(self.returns),5)
        self.assertFalse(self.bursts)

    def begin(self, epoch=EPOCH, start=0, window=300, stride=STRIDE):
        self.put(TAG,ARENA,stride,window,MEDIA)
        return self.call('begin',epoch,start,TAG)

    def build_record(self, ident, tick, parts, pads=(0,0), filler=bytes(512)):
        self.u.mem_write(REQ,bytes(0x4734))
        self.put(REQ+12,OWNER)
        self.put(OWNER+0x3a4,INFO)
        self.put(OWNER+0x320,1,0xab00+ident)
        self.put(REQ+0x7c,1)
        rec = REQ+0xb0
        self.put(rec,ident,0,INFO,BANKS,HEADER)
        self.u.mem_write(INFO+0x228,bytes([3]))
        self.u.mem_write(INFO+0x2624,struct.pack('<H6BHxx',2026,7,6,12,34,56,0,tick%1000))
        self.u.mem_write(0xc2897b20,filler)
        self.put(BANKS,0,0,0,0,0,DETAIL)
        self.put(DETAIL+12,345)
        self.u.mem_write(INFO+0x344,bytes([2]))
        self.u.mem_write(HEADER,bytes(36))
        self.put(TAG,self.get(Q+8),REQ,OWNER,INFO,ident,0xab00+ident,tick)
        ptr = DATA
        for idx,(head,body) in enumerate(zip(parts[::2],parts[1::2])):
            pad = pads[idx] if idx<2 else 0
            self.put(HEADER+idx*12,ptr,0,len(head))
            self.u.mem_write(ptr,head)
            ptr += len(head)+16
            node = BANKS+0x100+idx*32
            self.put(BANKS+(0,12,16)[idx],node)
            self.u.mem_write(node+2,struct.pack('<HH',5568,3712))
            self.put(node+8,ptr,len(body)+2)
            self.u.mem_write(ptr,b'\0\0'+body)
            ptr += len(body)+18
            self.put(rec+(0x2c,0x20,0x24)[idx],len(body)+pad)
        self.put(rec+24,sum(map(len,parts))+sum(pads),0)
        self.data_size = ptr-DATA

    def prepare(self, ident, tick, payload=None):
        payload = payload or b'\xff\xd8'+bytes([ident>>4])*128+b'\xff\xd9'
        self.build_record(ident,tick,[payload[:2],payload[2:]])
        return payload

    def schedule(self):
        self.call(0x100a6dfc, REQ)
        self.assertEqual(self.get(FILE+0x20), REQ)

    def consume(self):
        self.call(0x1009fc82, 1)
        self.assertEqual(self.get(REQ+0x7c), 0)
        self.assertEqual(self.get(OWNER+0x324), 0)
        self.assertEqual(self.call(0x100a6e52,REQ), 0)
        self.u.mem_write(DATA, bytes(self.data_size))
        self.u.mem_write(INFO, bytes(0x265c))
        self.u.mem_write(BANKS, bytes(1024))
        self.u.mem_write(REQ, bytes(0x4734))

    def frame(self, ident,tick,payload=None):
        value = self.prepare(ident,tick,payload)
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.consume()
        return value

    def edge(self,tick,full=1):
        self.assertEqual(self.call('edge',EPOCH,tick,full),OK)

    def seal(self,count,now=700):
        self.assertEqual(self.call('end',EPOCH,count,now),OK)

    def drain(self,now=701):
        for _ in range(66):
            result = self.call('step',EPOCH,now,MEDIA)
            if result!=OK:
                return result
        raise AssertionError('queue failed to drain')

    def test_one(self):
        payload = self.frame(16,100)
        self.assertEqual(self.events,[0x041a0030,0x041a0002,0x041a0031])
        self.assertEqual(self.releases,[(0xab10,14)])
        self.assertEqual(self.opens,[])
        self.edge(130)
        self.seal(1)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.saved,{16:payload})

    def test_audio_edge_keeps_only_the_window_and_native_post(self):
        from tools.audio_trigger_lab import demo_levels, replay

        self.frame(16, 99)
        first = self.frame(32, 100)
        last = self.frame(48, 390)
        event = replay(demo_levels(), epoch=EPOCH)
        self.assertEqual(self.call('edge', event.epoch, event.tick, 1), OK)
        self.assertEqual(self.call('edge', EPOCH, 420, 1), BUSY)
        post = self.frame(64, 430)
        self.seal(4)
        self.assertEqual(self.drain(), DONE)
        self.assertEqual(self.saved, {32: first, 48: last, 64: post})
        self.assertEqual(self.opens, [64, 32, 48])
        self.assertEqual(self.rollback, [16])

    def test_audio_cannot_override_cancel_or_cross_bursts(self):
        from tools.audio_trigger_lab import demo_levels, replay

        self.frame(16, 300)
        old = replay(demo_levels(), epoch=EPOCH - 1)
        self.assertEqual(self.call('edge', old.epoch, old.tick, 1), INVALID)
        self.edge(395, 0)
        event = replay(demo_levels(), epoch=EPOCH)
        self.assertEqual(self.call('edge', event.epoch, event.tick, 1), BUSY)
        self.seal(1)
        self.assertEqual(self.drain(), DONE)
        self.assertEqual(self.saved, {})
        self.assertEqual(self.rollback, [16])

    def test_trigger_boundary_and_stock_post(self):
        pre = self.frame(16,100)
        self.edge(400)
        self.assertEqual(self.call('edge',EPOCH,410,0),BUSY)
        post = self.frame(32,400)
        self.assertEqual(self.saved,{32:post})
        self.seal(2)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.saved,{16:pre,32:post})
        self.assertEqual(self.opens,[32,16])
        self.assertEqual(self.rollback,[])
        self.assertEqual(self.notices[1][16],10)  # original 100 ms, even second

    def test_ring_wrap_and_late_card_task(self):
        frames = {k*16:self.frame(k*16,k*100) for k in range(1,6)}
        self.prepare(96,600)
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.edge(650)
        self.seal(6)
        self.assertEqual(self.drain(),BUSY)
        self.consume()
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(list(self.saved),[64,80,96])
        self.assertEqual(self.saved[64],frames[64])
        self.assertEqual(self.rollback,[16,32,48])
        self.assertEqual(len(self.releases),6)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.begin(epoch=52),OK)
        self.assertEqual(self.call('edge',EPOCH,700,1),INVALID)

    def test_cancel_with_pending_file(self):
        self.frame(16,100)
        self.prepare(32,200)
        self.assertEqual(self.call('track',TAG),OK)
        self.edge(250,0)
        self.seal(2)
        self.assertEqual(self.drain(),BUSY)
        self.schedule()
        self.consume()
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.rollback,[16,32])
        self.assertEqual(self.opens,[])
        self.assertEqual(self.saved,{})

    def test_reordered_jpegs_during_registration(self):
        # Distinct requests and owners. The single SD task uses the same
        # scratch data area for each completed JPEG, in completion order.
        expected = {}
        for k in range(1,6):
            r = REQ+0x100000*k
            owner,info = r+0x10000,r+0x20000
            expected[k*16] = self.prepare(k*16,k*10)
            for src,dst,n in ((REQ,r,0x4734),(OWNER,owner,0x3a8),(INFO,info,0x265c)):
                self.u.mem_write(dst,bytes(self.u.mem_read(src,n)))
            self.put(r+12,owner)
            self.put(r+0xb8,info)
            self.put(owner+0x3a4,info)
            self.put(TAG+4,r,owner,info)
            self.assertEqual(self.call('track',TAG),OK)
        self.edge(60)
        self.seal(5)
        for k in [4,2,5,1,3]:
            r = REQ+0x100000*k
            self.prepare(k*16,k*10)
            # Pretend the controller has its lock while the scheduler runs.
            self.put(Q+17*4,1)
            self.call(0x100a6dfc,r)
            self.call(0x1009fc82,1)
            self.assertEqual(self.call(0x100a6e52,r),0)
            self.put(Q+17*4,0)
            self.assertEqual(self.opens,[])
            self.u.mem_write(r,bytes(0x30000))
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.opens,[16,32,48,64,80])
        self.assertEqual(self.saved,{i:expected[i] for i in self.opens})
        self.assertEqual(self.rollback,[])

    def test_reject_unusable_or_shared_inputs(self):
        self.put(TAG,Q,STRIDE,300,MEDIA)
        self.assertEqual(self.call('begin',52,0,TAG),INVALID)
        self.put(TAG,ARENA,STRIDE,300,0)
        self.assertEqual(self.call('begin',52,0,TAG),INVALID)
        for ident in (0,17,0x20000010):
            self.prepare(ident,30,b'\xff\xd8xx\xff\xd9')
            self.assertEqual(self.call('track',TAG),INVALID)
        self.prepare(16,40)
        self.put(REQ+0x7c,2)
        self.assertEqual(self.call('track',TAG),INVALID)
        self.put(REQ+0x7c,1)
        self.u.mem_write(INFO+0x25ba,bytes([2]))
        self.assertEqual(self.call('track',TAG),INVALID)
        self.assertEqual(self.get(Q+32),0)

    def paint(self, icon=None, clear=False):
        self.draws.clear()
        self.clears.clear()
        descriptor = osd.descriptor(DATA,64,32,2,396)
        # The message wrapper packs a 0x64-byte command to a 0x5c-byte
        # renderer descriptor. Zero padding bytes the wrapper never assigns.
        self.u.mem_write(STACK-0x60,bytes(0x60))
        self.u.mem_write(TAG+256,descriptor[:0x48]+bytes(8)+descriptor[0x48:])
        self.call(osd.ENTRY,TAG+256)
        self.assertEqual(self.draws[0],descriptor)
        self.assertEqual(self.blend,0x2001)
        rect = (badge.X,480-badge.Y-badge.H,badge.W,badge.H,0,0,0)
        self.assertEqual(self.clears,[rect] if clear else [])
        if icon is None:
            self.assertEqual(len(self.draws),1)
            return
        self.assertEqual(len(self.draws),2)
        ptr = struct.unpack_from('<I',self.draws[1],8)[0]
        self.assertEqual(ptr%256,0)
        self.assertEqual(self.draws[1],osd.descriptor(ptr,badge.W,badge.H,badge.X,badge.Y))
        self.assertEqual(self.u.mem_read(ptr,badge.W*badge.H*4),badge.pixels(icon==2))

    def photo_view(self):
        self.u.mem_write(osd.TARGET,bytes([osd.OSD_TARGET]))
        self.u.mem_write(osd.UI_SERVICE_PHASE,bytes([1]))

    def test_viewfinder_icons_follow_capture_and_drain(self):
        self.photo_view()
        self.assertNotEqual(badge.pixels(False),badge.pixels(True))
        self.paint(1)
        self.paint()
        self.watch()
        self.paint(2,clear=True)
        self.units(1)
        self.frame(16,70)
        self.put(CLOCK,150)
        self.put(SW0,0xc0000000)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.paint(2)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.call('poll',EPOCH),OK)
        self.put(CLOCK,260)
        self.paint(2)
        self.assertEqual(self.drain(),DONE)
        self.paint(1,clear=True)
        self.assertEqual(self.call('enable',0),OK)
        self.paint(clear=True)
        self.paint()

    def test_viewfinder_guards_and_deferred_erase(self):
        self.photo_view()
        self.paint(1)
        self.u.mem_write(osd.TARGET,bytes([1]))
        self.put(CLOCK,150)
        self.paint()
        self.photo_view()
        for addr,val,reset in ((osd.VIEW_KIND,1,0),(osd.VIEW_KIND,3,0),
                               (osd.UI_SERVICE_PHASE,0,2),(osd.UI_SERVICE_PHASE,3,1),
                               (osd.OVERLAY_BUSY[0],1,0),(osd.OVERLAY_BUSY[1],1,0)):
            self.u.mem_write(addr,bytes([val]))
            self.paint()
            self.u.mem_write(addr,bytes([reset]))
            self.paint(1,clear=True)
        self.u.mem_write(osd.VIEW_KIND,bytes([3]))
        self.assertEqual(self.call('enable',0),OK)
        self.paint()
        self.u.mem_write(osd.VIEW_KIND,bytes([0]))
        self.paint(clear=True)
        self.paint()

    def test_fault_never_shows_ready(self):
        self.photo_view()
        self.frame(16,70)
        self.paint(2)
        self.edge(120)
        self.seal(1)
        self.inject = 'short'
        self.assertEqual(self.drain(),IO_ERROR)
        self.paint(clear=True)
        self.assertEqual(self.call('enable',1),INVALID)
        self.put(CLOCK,500)
        self.paint()

    def test_enabled_before_arm_and_on_next_batch(self):
        self.edge(1,0)
        self.seal(0)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.call('enable',0),OK)
        self.photo_view()
        self.paint()
        self.assertEqual(self.call('enable',1),OK)
        self.paint(1)
        self.assertEqual(self.begin(epoch=52),OK)
        self.assertEqual(self.call('icon'),1)
        self.put(CLOCK,150)
        self.paint(1)

    def test_disable_keeps_frozen_batch(self):
        self.photo_view()
        payload = self.frame(16,70)
        self.paint(2)
        self.edge(120)
        self.assertEqual(self.call('enable',0),OK)
        self.paint(clear=True)
        self.seal(1)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.saved,{16:payload})
        self.assertEqual(self.begin(epoch=52),INVALID)
        self.paint()

    def test_disable_during_half_press(self):
        self.watch()
        self.units(1)
        self.frame(16,70)
        self.put(CLOCK,100)
        self.assertEqual(self.call('enable',0),OK)
        self.assertEqual(self.call('poll',EPOCH),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.call('poll',EPOCH),OK)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.opens,[])
        self.assertEqual(self.rollback,[16])
        self.assertEqual(self.call('icon'),0)

    def test_expiry_rollover(self):
        self.edge(1,0)
        self.seal(0)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.begin(start=0xfffffe00,epoch=52),OK)
        for ident,tick in [(16,0xfffffe10),(32,0xffffff70),(48,50)]:
            self.prepare(ident,tick)
            self.put(TAG,52)
            self.assertEqual(self.call('track',TAG),OK)
            self.schedule()
            self.consume()
        self.assertEqual(self.call('edge',52,100,1),OK)
        self.assertEqual(self.call('end',52,3,200),OK)
        for _ in range(3):
            self.assertEqual(self.call('step',52,201,MEDIA),OK)
        self.assertEqual(self.call('step',52,201,MEDIA),DONE)
        self.assertEqual(self.rollback,[16])
        self.assertEqual(list(self.saved),[32,48])

    def test_foreign_record_never_swallowed(self):
        self.prepare(16,100)
        self.put(TAG+4*5,0xaa)
        self.assertEqual(self.call('track',TAG),INVALID)
        self.put(TAG+4*5,0xab10)
        self.assertEqual(self.call('track',TAG),OK)
        self.assertEqual(self.call('track',TAG),INVALID)
        self.schedule()
        self.put(REQ+0xb0,32)
        self.consume()
        self.assertEqual(self.opens,[32])
        self.assertEqual(self.get(Q+4),4)
        self.assertEqual(self.drain(),IO_ERROR)
        self.assertEqual(self.rollback,[])

    def trace(self):
        magic,count,capacity,_ = struct.unpack('<4I',self.u.mem_read(Q+16400,16))
        rows = [struct.unpack('<8I',self.u.mem_read(Q+16416+i*32,32)) for i in range(min(count,capacity))]
        return magic,count,capacity,rows

    def test_sensor_observers_leave_the_stock_code_alone(self):
        from unicorn.arm_const import UC_ARM_REG_R7, UC_ARM_REG_R4
        def select(args):                     # stock selector 0x1013d7de, two stacked arguments
            sp = STACK-64
            for r,v in zip((UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2,UC_ARM_REG_R3),args): self.u.reg_write(r,v)
            self.put(sp,args[4]); self.put(sp+4,args[5])
            self.u.reg_write(UC_ARM_REG_SP,sp); self.u.reg_write(UC_ARM_REG_R4,0x44)
            self.u.reg_write(UC_ARM_REG_LR,RETURN|1)
            self.u.emu_start(0x1013d7df,RETURN,count=5000)
            self.assertEqual((self.u.reg_read(UC_ARM_REG_SP),self.u.reg_read(UC_ARM_REG_R4)),(sp,0x44))
            return self.u.reg_read(UC_ARM_REG_R0)
        cases = [(k,v,c,0,e,f) for k in range(9) for v in range(4) for c in (0,1,2) for e in (0,3,7) for f in (0,1)]
        self.assertEqual(self.call('trace',0),0)
        quiet = [select(c) for c in cases]
        original = self.plan.source[0x1013d7de-BASE:0x1013d7de-BASE+10]
        patched = bytes(self.u.mem_read(0x1013d7de,10))
        self.assertNotEqual(original,patched)
        self.u.mem_write(0x1013d7de,original); self.u.ctl_remove_cache(0x1013d7de,0x1013d7e8)
        stock = [select(c) for c in cases]
        self.u.mem_write(0x1013d7de,patched); self.u.ctl_remove_cache(0x1013d7de,0x1013d7e8)
        self.assertEqual(self.call('trace',1),1)
        self.assertEqual([select(c) for c in cases],stock); self.assertEqual(quiet,stock)
        self.assertEqual((select((0,0,0,0,0,0)),select((0,2,0,0,0,0))),(0,1))
        rows = [r for r in self.trace()[3] if r[1]==14]
        self.assertEqual(len(rows),24)                    # each request once, bounded
        self.assertEqual(len({(r[3],r[4],r[5]) for r in rows}),24)
        self.assertEqual({r[5] for r in rows},{RETURN})

        packet, seen = INFO+0x800, []
        self.u.mem_write(packet,bytes.fromhex('02000a6a00'))
        def write(ms,kind,lines=3964,length=882):
            self.put(CLOCK,ms); self.u.mem_write(0xc18e4ebc,bytes([kind]))
            self.put(0xc18e4ebc+0xa0,lines); self.put(0xc18e4ebc+0xa8,length); self.put(0xc18e4ebc+0x14,1152)
            self.u.reg_write(UC_ARM_REG_SP,STACK-64); self.u.reg_write(UC_ARM_REG_LR,RETURN|1)
            self.u.reg_write(UC_ARM_REG_R0,packet); self.u.reg_write(UC_ARM_REG_R1,5)
            self.u.reg_write(UC_ARM_REG_R4,0x1234)
            self.u.emu_start(0x1019d869,0x1019d870,count=5000)
            seen.append(tuple(self.u.reg_read(r) for r in (UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R4,UC_ARM_REG_R7))
                        +(self.u.reg_read(UC_ARM_REG_SP),))
        for t,k in ((100,0),(101,0),(102,0),(120,0),(121,1),(140,9),(150,9)): write(t,k)
        self.assertEqual(set(seen),{(packet,5,0x1234,packet,STACK-64-28-0x1c)})
        self.assertEqual(self.get(STACK-64-28),0x1234)      # the stock prologue's saved r4
        rows = [r for r in self.trace()[3] if r[1]==13]
        self.assertEqual([(r[3]&255,r[3]>>8&255,r[3]>>16,r[5],r[6]) for r in rows],
                         [(0,3,0x0a,100,2),(0,1,0x0a,120,0),(1,1,0x0a,121,0),(9,1,0x0a,140,0)])
        self.put(Q+4,0)                                     # no burst: live view is not logged
        for t in (200,220,240): write(t,9)
        self.assertEqual(len([r for r in self.trace()[3] if r[1]==13]),5)   # only the run left open
        self.assertEqual(rows[0][4],3964|(882<<16)); self.assertEqual(rows[0][7],1152)

    def test_measure_trace_observes_stock_burst(self):
        # Measure mode records keys, capture events and the stock file job
        # read-only: the stock save still writes the JPEG.
        self.u.mem_write(Q,bytes(16392))
        self.u.mem_write(Q+16400,b'\xee'*64)
        callback = self.plan.features['jpeg_callback']
        self.assertEqual(self.call('select',1,MEDIA_CELL,callback),OK)
        magic,count,capacity,_ = self.trace()
        self.assertEqual((magic,count,capacity),(0x31545150,0,1024))
        self.key(90,HALF)
        self.put(TAG+64,1)
        self.put(CLOCK,95)
        self.call(0x1020973c,0x04100078,TAG+64)
        # Live-view frame events are not traced. Their stock handling needs services
        # this harness lacks: return from the stock listener body at once (pop the
        # trampoline's push.w {r2-r10,lr}).
        def skip(u,pc,size,data):
            sp = u.reg_read(UC_ARM_REG_SP)
            u.reg_write(UC_ARM_REG_R0,0)
            u.reg_write(UC_ARM_REG_SP,sp+40)
            u.reg_write(UC_ARM_REG_PC,struct.unpack('<I',u.mem_read(sp+36,4))[0])
        before = self.trace()[1]
        hook = self.u.hook_add(UC_HOOK_CODE,skip,begin=0x10209744,end=0x10209744)
        for event in (0x0410007b,0x0410007c,0x0410007d):
            self.call(0x1020973c,event,TAG+64)
        self.u.hook_del(hook)
        self.assertEqual(self.trace()[1],before)
        frame = self.prepare(16,100)
        self.put(CLOCK,120)
        self.schedule()
        self.put(CLOCK,130)
        self.consume()
        self.assertEqual(self.saved,{16:frame})
        _,count,_,rows = self.trace()
        self.assertEqual([r[0] for r in rows],list(range(1,count+1)))
        types = [r[1] for r in rows]
        self.assertEqual(types[:2],[1,2])
        self.assertEqual(rows[0][3:5],(HALF,0))
        event = rows[1]
        self.assertEqual(event[2:6],(95,0x04100078,TAG+64,1))
        enter = types.index(3)
        self.assertEqual(types[enter:enter+2],[3,4])
        self.assertEqual(rows[enter][2:6],(120,REQ,1,16))
        self.assertEqual(rows[enter][6],OWNER)
        self.assertEqual(rows[enter+1][7],INFO)
        self.assertIn(5,types)
        self.assertEqual(rows[types.index(5)][3],REQ)
        self.assertEqual(rows[types.index(6)][3],REQ)
        self.assertEqual((self.get(Q+4),self.get(Q+15*4)),(0,0))   # still IDLE, no fault
        # Off stops recording; selecting Measure again starts a new trace.
        self.assertEqual(self.call('select',0,MEDIA_CELL,callback),OK)
        self.key(300,0)
        self.assertEqual(self.trace()[1],count)

    def test_untracked_stock(self):
        frame = self.prepare(16,100)
        self.schedule()
        self.consume()
        self.assertEqual(self.saved,{16:frame})
        self.assertEqual(self.get(Q+32),0)
        self.edge(150,0)
        self.seal(0)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.rollback,[])

    def test_wait_for_retirement_and_busy(self):
        self.prepare(16,100)
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.edge(200)
        self.seal(1)
        self.call(0x1009fc82,1)
        self.ready = 0
        self.assertEqual(self.call(0x100a6e52,REQ),1)
        self.assertEqual(self.drain(),BUSY)
        self.assertEqual(self.opens,[])
        self.ready = 1
        self.assertEqual(self.call(0x100a6e52,REQ),0)
        self.assertEqual(self.call('step',EPOCH,710,0),BUSY)
        self.put(FILE+0x24,1)
        self.assertEqual(self.drain(720),BUSY)
        self.put(FILE+0x24,0)
        self.assertEqual(self.drain(730),DONE)
        self.assertEqual(self.opens,[16])

    def test_missing_completion_is_pinned(self):
        self.prepare(16,100)
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.edge(200)
        self.seal(1)
        self.assertEqual(self.drain(20699),BUSY)
        self.assertEqual(self.drain(20700),TIMEOUT)
        self.assertEqual(self.begin(epoch=52),BUSY)

        self.assertEqual(self.rollback,[])
        self.assertEqual(self.opens,[])

    def test_delayed_metadata_and_clean_release(self):
        self.frame(16,10)
        self.edge(20)
        self.seal(1)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.starts,[0])
        self.assertEqual(self.get(OBJ+256+12),5568 | (3712<<16))
        self.assertEqual(self.get(OBJ+256+20)&65535,345)
        self.assertEqual(self.get(OBJ+256)&4096,4096)

    def test_media_changed_between_jobs(self):
        self.frame(16,10)
        self.frame(32,20)
        self.edge(30)
        self.seal(2)
        self.assertEqual(self.call('step',EPOCH,710,MEDIA),OK)
        self.assertEqual(self.call('step',EPOCH,720,MEDIA+1),IO_ERROR)
        self.assertEqual(self.drain(),IO_ERROR)
        self.assertEqual(self.opens,[16])
        self.assertEqual(self.rollback,[])

    def test_card_guard_before_cancel_or_write(self):
        for failure in ('absent','media','revoked'):
            for full in (0,1):
                with self.subTest(failure=failure,full=full):
                    self.reset_machine()
                    self.frame(16,10)
                    self.edge(20,full)
                    self.seal(1)
                    self.inject = failure
                    self.assertEqual(self.drain(),IO_ERROR)
                    self.assertEqual((self.rollback,self.opens,self.starts),([],[],[]))

    def test_slot_change_blocks_stop(self):
        self.watch()
        self.put(SLOT,0)
        self.put(SW0,0)
        self.assertEqual(self.call('poll',EPOCH),INVALID)
        self.assertEqual(self.stops,[])
        self.assertEqual(self.drain(),INVALID)

    def test_native_pressure_stop_and_timeout(self):
        self.watch()
        self.units(9)
        self.assertEqual(self.get(CAP+0x40),9)
        self.assertEqual(self.u.mem_read(CAP+1,1),bytes([2]))
        self.assertEqual(self.stops,[])
        self.units(47)
        self.assertEqual(self.call('poll',EPOCH),STOP)
        self.assertEqual(self.stops,[(0,0)])
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.put(CLOCK,20010)
        self.assertEqual(self.call('poll',EPOCH),TIMEOUT)
        self.assertEqual(self.begin(epoch=52),BUSY)
        self.assertEqual(self.stops,[(0,0)])

    def test_natural_completion(self):
        self.watch()
        self.units(1)
        self.frame(16,20)
        self.put(CLOCK,50)
        self.put(SW0,0xc0000000)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.completed,[0x04100046])
        self.assertEqual(self.get(SLOT),0)
        self.assertEqual(self.call('poll',EPOCH),OK)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.opens,[16])
        self.assertEqual(self.rollback,[])

    def test_wrong_terminal_count(self):
        self.frame(16,100)
        self.edge(200)
        self.assertEqual(self.call('end',EPOCH,0,300),INVALID)
        self.assertEqual(self.begin(epoch=52),BUSY)
        self.assertEqual(self.opens,[])

    def test_bad_frame_does_not_evict(self):
        for i in range(1,4):
            self.frame(i*16,10*i)
        self.frame(64,40,b'\xff\xd8bad')
        for i in (5,6,7,8):
            self.prepare(i*16,10*i)
            if i==5:
                self.put(REQ+0xb0+24,STRIDE+1)
            elif i==6:
                self.put(HEADER,ARENA)
            elif i==7:
                self.put(REQ+0xb0+0x2c,10000)
            else:
                self.put(BANKS+0x100+12,999)
            self.assertEqual(self.call('track',TAG),OK)
            self.schedule()
            self.consume()
        self.edge(100)
        self.seal(8)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(list(self.saved),[16,32,48])
        self.assertEqual(self.rollback,[64,80,96,112,128])

    def test_full_ledger(self):
        for n in range(1,65):
            self.prepare(n*16,n)
            self.assertEqual(self.call('track',TAG),STOP if n>=56 else OK)
            self.schedule()
            self.consume()
        self.prepare(65*16,65)
        self.assertEqual(self.call('track',TAG),INVALID)
        self.edge(66)
        self.seal(64)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(len(self.saved),5)
        self.assertEqual(len(self.rollback),59)
        self.assertEqual(len(set(self.rollback)|set(self.saved)),64)

    def test_six_parts_and_two_fillers(self):
        parts = [b'\xff\xd8abc',b'def',b'ghi',b'jkl',b'mno',b'pqr\xff\xd9']
        filler = bytes(range(256))*2
        self.build_record(16,10,parts,(182,370),filler)
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.consume()
        self.u.mem_write(0xc2897b20,bytes(512))
        self.edge(90)
        self.seal(1)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.saved[16],b''.join(parts[:2])+filler[:182]+
                         b''.join(parts[2:4])+filler[:370]+b''.join(parts[4:]))

    @unittest.skipUnless(CAMERA.exists(), 'optional local JPEG')
    def test_original_jpeg(self):
        from PIL import Image
        raw = CAMERA.read_bytes()
        sample = json.loads(CAMERA.with_name('precapture-camera-first.json').read_text())
        head,primary = sample['segments'][:2]
        pos = head['logical_length']
        end = pos+primary['logical_length']
        pad = primary['padding']
        self.controller()
        # Reproduce the measured main JPEG address with a distinct native
        # lease. Its length here is a test choice, not measured metadata.
        producer = self.call(0x100cc512,OWNER,16,5*UNIT)
        src = self.get(self.get(producer+4))
        self.assertEqual(src+2,primary['address'])
        self.assertEqual(self.press(),STARTED)
        self.units(1)
        self.build_record(16,200,[raw[:pos],raw[pos:end-pad],raw[end:],b''],
                          (pad,0), raw[end-pad:end]+bytes(512-pad))
        self.put(BANKS+0x100+8,src)
        self.u.mem_write(src+2,raw[pos:end-pad])
        self.assertEqual(self.call('track',TAG),OK)
        self.schedule()
        self.consume()
        self.assertEqual(self.call(0x100cc588,producer,16),1)
        self.u.mem_write(src,bytes(end-pos+2))
        self.assertEqual(self.tick(260,FULL),BUSY)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(280,0),OK)
        self.assertEqual(self.tick(300,0),OK)
        self.assertEqual(self.tick(320,0),DONE)
        self.assertEqual(self.available(),80)
        self.assertEqual(self.saved[16],raw)
        self.assertEqual(len(self.chunks),7)
        with Image.open(io.BytesIO(self.saved[16])) as image:
            image.load()
            self.assertEqual(image.size,(5568,3712))

    def test_same_tick_is_not_lost(self):
        payload = self.frame(16,100)
        self.edge(100)
        self.seal(1)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.saved,{16:payload})

    def test_failure_pins_batch_no_retry(self):
        for failure in ('lookup','open','write','short','second','close','flush'):
            with self.subTest(failure=failure):
                self.reset_machine()
                self.frame(16,100,b'\xff\xd8'+bytes(1048576)+b'\xff\xd9')
                self.frame(32,200)
                self.edge(210)
                self.seal(2)
                self.inject = failure
                self.assertEqual(self.drain(),IO_ERROR)
                self.assertEqual(self.drain(),IO_ERROR)
                self.assertEqual(self.begin(epoch=52),BUSY)
                self.assertFalse(self.notices)
                self.assertNotIn(32,self.opens)
                self.assertEqual(self.closed, [] if failure in ('lookup','open') else [16])
                self.assertEqual(self.rollback,[] if failure in ('close','flush') else [16])
                if failure=='second':
                    self.assertEqual(self.chunks,[1048576,4])

    def test_real_post_error_never_replayed(self):
        self.frame(16,100)
        self.edge(110)
        self.inject = 'write'
        self.frame(32,200)
        self.assertEqual(self.drain(),IO_ERROR)
        self.assertEqual(self.opens,[32])
        self.assertEqual(self.closed,[32])
        self.assertEqual(self.rollback,[32])
        self.assertEqual(self.begin(epoch=52),BUSY)

    def watch(self):
        self.put(CAP+8,2)
        self.put(CAP+0x38,1,8,0)
        self.put(CLOCK,10)
        self.put(SW0,0x80000000)
        self.put(SLOT,COMPLETE|1)
        self.assertEqual(self.call('watch',EPOCH,COMPLETE|1),OK)
        self.assertEqual(self.call('poll',EPOCH),BUSY)

    def units(self,n):
        self.put(TAG+64,n)
        self.call(0x1020973c,0x04100078,TAG+64)

    def test_native_terminal_before_last_file(self):
        self.watch()
        self.units(1)
        self.assertEqual(self.get(CAP+0x40),1)
        pre = self.frame(16,70)
        self.put(SW0,0xc0000000)
        self.put(CLOCK,150)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.units(1)
        self.put(SW0,0)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.put(CLOCK,2150)
        self.assertEqual(self.call('poll',EPOCH),STOP)
        self.assertEqual(self.call('end',EPOCH,1,240),INVALID)
        self.assertEqual(self.get(CAP+0x40),2)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.get(CAP+0x40),0)
        self.assertEqual(self.call('poll',EPOCH),OK)
        self.assertEqual(self.drain(2160),BUSY)
        post = self.frame(32,170)
        self.assertEqual(self.drain(2170),DONE)
        self.assertEqual(self.saved,{16:pre,32:post})
        self.assertEqual(self.opens,[32,16])

    def test_native_cancel(self):
        self.watch()
        self.units(1)
        self.frame(16,70)
        self.put(CLOCK,150)
        self.put(SW0,0)
        self.assertEqual(self.call('poll',EPOCH),STOP)
        self.assertEqual(self.get(CAP+8)&255,3)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.assertEqual(self.stops,[(0,0)])
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.call('poll',EPOCH),OK)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.rollback,[16])
        self.assertEqual(self.opens,[])

    def test_short_press_then_half(self):
        self.watch()
        self.put(SW0,0xc0000000)
        self.put(CLOCK,100)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.put(SW0,0x80000000)
        self.put(CLOCK,105)
        self.assertEqual(self.call('poll',EPOCH),BUSY)
        self.units(1)
        self.frame(16,150)
        self.put(CLOCK,200)
        self.assertEqual(self.call('poll',EPOCH),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.call('poll',EPOCH),OK)
        self.assertEqual(self.drain(),DONE)
        self.assertEqual(self.opens,[16])
        self.assertEqual(self.rollback,[])

    def test_cancel_flush_error(self):
        self.frame(16,10)
        self.edge(20,0)
        self.seal(1)
        self.inject = 'flush'
        self.assertEqual(self.drain(),IO_ERROR)
        self.assertEqual(self.drain(),IO_ERROR)
        self.assertEqual(self.rollback,[16])
        self.assertEqual(self.opens,[])

    def test_counter_mismatch(self):
        self.watch()
        self.units(2)
        self.put(CAP+0x40,3)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.drain(),INVALID)
        self.assertEqual(self.begin(epoch=52),BUSY)
