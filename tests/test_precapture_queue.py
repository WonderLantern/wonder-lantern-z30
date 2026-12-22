"""Replay the Z30 JPEG queue through the native scheduler, SD task and finalizer."""
from pathlib import Path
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
from z30_extensions.features.card import ready_banner as osd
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
POOL_BASE, UNIT, SLOT_BYTES = 0xd4e00000, 0x34c800, 0x9e5800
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
        self.reset_machine()

    def reset_machine(self):
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0x10000000, 0x3000000)
        u.mem_write(BASE, self.plan.source)
        for edit in self.plan.edits:
            u.mem_write(BASE+edit.offset, edit.replacement)
        u.mem_map(self.plan.tail_base, 0x10000)
        u.mem_write(self.plan.tail_base, bytes(self.plan.tail))
        u.mem_map(0xc1800000, 0x2000000)
        u.mem_map(ARENA, STRIDE*3)
        u.mem_map(DATA, STRIDE+4096)
        self.put(FILE+0x14, CALLBACK | 1)
        self.events, self.saved, self.chunks, self.rollback = [], {}, [], []
        self.releases, self.notices, self.closed, self.opens = [], [], [], []
        self.inject = None
        self.stops, self.completed, self.starts = [], [], []
        self.attrs = {0x57b:1,0x181a:3,0x1900:1,0x1818:2}
        self.bursts, self.buffers, self.returns, self.submissions = [], [], [], []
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
        for addr in (osd.IMAGE, osd.RECT, osd.VG_GETI, osd.VG_SETI,
                     CALLBACK, 0x10199e0a, 0x10199cdc, 0x10199e4e, 0x103388ba,
                     0x10461ec2, 0x10146de6, 0x10211ef0, 0x10211ee0, 0x10199e04,
                     0x10461e40, 0x10462776, 0x10204b0c, 0x102a2992, 0x102a2998,
                     0x102c8dc6, 0x102c8e00, 0x104617f8, 0x104611c6, 0x102a2a2a,
                     0x103636ae, 0x10461fd0, 0x102b0724, 0x10461c6c, 0x1036361e,
                     0x101993de, 0x10363fe6, 0x10462264, 0x10462270, 0x10363026, 0x10199bb0, 0x10199baa,
                     0x10188776, 0x101884be, 0x101883b2, 0x1018860a, 0x10196452,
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
            self.assertEqual(a,osd.VG_BLEND)
            result = self.blend
        elif pc == osd.VG_SETI:
            self.assertEqual(a,osd.VG_BLEND)
            self.blend = b
        elif pc == CALLBACK:
            self.events.append(a)
            if a == 0x041a0031:
                self.assertEqual(self.get(FILE+0x20), 0)
                self.assertEqual(self.get(self.get(b+12)+0x324), 0)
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
        self.assertEqual(self.available(),71)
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

    def test_stock_start(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(self.bursts,[((0,0,1,0,8),self.get(SLOT))])
        self.assertEqual(self.get(SLOT),self.plan.features['jpeg_callback'])
        self.assertEqual(len(self.submissions),1)
        self.assertEqual(self.get(CAP+8)&255,2)
        self.assertEqual(self.get(CAP+0x38),1)
        self.assertEqual(self.get(CAP+0x3c),8)
        self.assertEqual(self.available(),71)
        self.assertEqual(self.call('icon'),2)
        self.assertEqual(self.buffers,[(POOL_BASE+i*UNIT,SLOT_BYTES) for i in (77,74,71)])
        self.assertEqual(self.call(0x100cc63c,16,0x7c00000),1)

    def test_partial_allocation_rolls_back_under_pressure(self):
        # A stock work extent needs 38 consecutive units. Exercise failure
        # before any lease and after one or two, then check coalescing.
        for free,obtained in ((40,0),(43,1),(46,2)):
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
        first = 600                                   # first exposure after the real press
        pre = [first-90*k for k in (4,3,2,1)]         # pre-capture frames, 90 ms apart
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
        kept = [idents[t] for t in pre[-3:]]          # 300 ms window, three slots
        posts = [idents[t] for t in exposures[len(pre):]]
        self.assertEqual(sorted(self.saved),sorted(kept+posts))
        self.assertEqual({k:self.saved[k] for k in kept+posts},{k:payloads[k] for k in kept+posts})
        # The frame exposed 27 ms before SW0 saw the press is a post frame: the
        # stock path saves it as it comes. The queue writes the kept pre-capture
        # frames after the burst, in exposure order.
        self.assertEqual(self.get(Q+7*4)-1,full-45-self.get(Q+3*4))
        self.assertEqual(self.opens,posts+kept)
        self.assertEqual(self.rollback,[idents[pre[0]]])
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
        self.assertEqual(started[7],71)        # pool 16 free units after the three slots
        steps = [r for r in rows if r[1]==9]
        self.assertEqual(steps[-1][3],DONE)
        self.assertEqual(steps[-1][5],3|(1<<16))   # saved 3, cancelled 1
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
        self.assertEqual(self.available(),71)
        self.assertFalse(self.returns)

    def test_lost_lease_is_never_returned_to_pool(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        # Change the first lease's owner to simulate a recycled descriptor.
        node = NODES+77*0x3c
        self.assertEqual(self.get(node),POOL_BASE+77*UNIT)
        lease=self.get(node+8)
        self.put(lease,OBJ)
        self.assertEqual(self.tick(190,0),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(200,0),OK)
        self.assertEqual(self.tick(210,0),IO_ERROR)
        self.assertNotIn((lease,16),self.returns)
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
        self.assertEqual(self.available(),71)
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
        self.controller(free=47)
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(len(set(self.buffers)),3)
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
        self.assertEqual(self.available(),47)
        self.assertEqual(len(set(self.returns)),3)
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
        self.assertEqual(self.available(),47)
        self.assertEqual(len(self.returns),6)
        self.assertEqual(len(self.bursts),2)

    def test_empty_cancel(self):
        self.controller()
        self.assertEqual(self.press(),STARTED)
        self.assertEqual(self.available(),71)
        self.assertEqual(self.tick(210,0),STOP)
        self.call(0x1020973c,0x04100079,0)
        self.assertEqual(self.tick(220,0),OK)
        self.assertEqual(self.tick(230,0),DONE)
        self.assertEqual(self.available(),80)
        self.assertEqual(len(self.returns),3)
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
                self.assertEqual(len(self.returns),3)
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
        self.assertEqual(len(self.returns),3)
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
        self.assertEqual(self.opens,[48,64,80])
        self.assertEqual(self.saved,{i:expected[i] for i in self.opens})
        self.assertEqual(self.rollback,[16,32])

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
        self.assertEqual(len(self.saved),3)
        self.assertEqual(len(self.rollback),61)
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
