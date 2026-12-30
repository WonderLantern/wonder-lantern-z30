# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20 offline path checks. No camera connection, files or sensor I/O."""
import os
from pathlib import Path
import struct
import unittest

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0,
                                   UC_ARM_REG_R1, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
                                   UC_ARM_REG_R7)
except ImportError:
    Uc = None
from z30_extensions.features.research import oversampled_1080p
from z30_extensions.plan import Plan
from z30_extensions.platform.z30_120 import BASE, StockImage

EG = os.environ.get('Z30_STOCK_EG')
SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
STOP, STACK, STATE = 0x10000100, 0xC2300000, 0xC18A6FE8
A, B, C, D, E, F = (0xC2100000 + i*4096 for i in range(6))


@unittest.skipUnless(Uc and (EG or SOURCE.exists()), 'requires Unicorn and Z30 C 1.20')
class CapturePaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = StockImage(Path(EG).read_bytes() if EG else extract_eg(SOURCE.read_bytes())).data
        plan = Plan(cls.stock)
        oversampled_1080p.add(plan)
        cls.route_a, _ = plan.finish()

    def machine(self, image):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.mem_map(0x10000000, 0x3000000)
        self.u.mem_write(BASE, image)
        self.u.mem_map(0xC1800000, 0x1000000)

    def stub(self, addr, result=0):
        def simulate(u, *_):
            r0 = u.reg_read(UC_ARM_REG_R0)
            value = result(r0) if callable(result) else result
            u.reg_write(UC_ARM_REG_R0, value)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        self.u.hook_add(UC_HOOK_CODE, simulate, begin=addr, end=addr)

    def call(self, start, arg=A, dest=B, stop=STOP):
        for reg, val in ((UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, STOP | 1),
                         (UC_ARM_REG_R0, arg), (UC_ARM_REG_R1, dest)):
            self.u.reg_write(reg, val)
        self.u.emu_start(start | 1, stop, count=2_000_000 if start == 0x10250DF6 else 4000)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_PC), stop)
        return self.u.reg_read(UC_ARM_REG_R0)

    def put(self, addr, *words):
        self.u.mem_write(addr, struct.pack('<'+'I'*len(words), *words))

    def fields(self, addr, fmt):
        return struct.unpack('<'+fmt, self.u.mem_read(addr, struct.calcsize('<'+fmt)))

    def test_capture_request_dispatch(self):
        self.machine(self.stock)
        self.stub(0x10188776, lambda key: {0x1818: mode}[key])
        # Only the mutex is simulated. Execute native state writes.
        self.stub(0x10199BB0, 1)
        self.stub(0x10199BAA)
        for mode in (2, 3):
            for continuous in (0, 1):
                self.put(A, 0x200, 0, continuous, 0, 8)
                self.put(STATE, 0)
                self.u.reg_write(UC_ARM_REG_R4, A)
                self.u.reg_write(UC_ARM_REG_R5, STATE)
                self.u.reg_write(UC_ARM_REG_R7, 1)
                self.call(0x1020AA06, stop=0x1020AAA6 if continuous else 0x1020AA82)
                self.assertEqual(self.fields(STATE+0x38, 'I'), (continuous,))
                if continuous:
                    self.assertEqual(self.fields(STATE+1, 'B'), (1,))
                else:
                    self.assertEqual(self.u.reg_read(UC_ARM_REG_R7), mode-1)

    def test_capture_count_limited_by_camera(self):
        self.machine(self.stock)
        self.stub(0x10188776, lambda key: {0x182a: 0, 0x182b: 0, 0x1900: setting}[key])
        self.put(A, 0x200, 0, 1, 0, 8)
        for free, setting, expected in ((0, 1, 0), (3, 1, 3), (12, 1, 8), (12, 0, 1), (12, 2, 1)):
            self.put(0xC18A6CA8, free)
            self.assertEqual(self.call(0x10209F1A), expected)

    def test_stop_candidate(self):
        self.machine(self.stock)
        self.stub(0x10199BB0, 1)
        self.stub(0x10199BAA)
        calls = []
        self.stub(0x1020932E, lambda x: calls.append(x) or 0)
        for phase in (0, 1, 2, 3):
            calls.clear()
            self.put(STATE+8, phase)
            self.put(A, 0)
            self.assertEqual(self.call(0x1020AB86), 0)
            self.assertEqual(calls, [0] if phase == 2 else [])
        # Remote capture cleanup passes a single zero word only in mode 2.
        self.stub(0x1020AFDE)
        for mode in (1, 2):
            calls.clear()
            self.put(STATE+8, 2)
            self.put(0xC18CB5F8, 1 | (mode << 8))
            self.call(0x1031682E)
            self.assertEqual(calls, [0] if mode == 2 else [])

    def test_deferred_capture_success_without_request(self):
        self.machine(self.stock)
        self.stub(0x101F5204, lambda key: {0x11b: 1}[key])
        self.stub(0x10163090)
        calls = []
        self.stub(0x10061034, lambda slot: calls.append((slot, self.u.reg_read(UC_ARM_REG_R1))) or 0)
        self.assertEqual(self.call(0x1020A630, 0, B), 0)  # request unmapped
        self.assertEqual(calls, [(0x46, B)])

    def test_stock_movie_flag(self):
        self.machine(self.stock)
        self.put(A+0x144, F)
        for movie in (0, 1):
            for res in (0, 1, 2):
                for view in (0, 1):
                    for alternate in (0, 1):
                        self.put(F, movie, view)
                        self.u.mem_write(F+0x4d5, bytes([res]))
                        self.u.mem_write(F+0x107, bytes([alternate]))
                        self.assertEqual(self.call(0x1009F3AE), int((movie,res,view,alternate)==(1,2,0,0)))

    def test_stock_recording_geometry(self):
        from unicorn.arm_const import UC_ARM_REG_R2
        self.machine(self.stock)
        self.put(A+4, B)
        self.put(B, 0x40000000)
        self.put(F, 1, 0)
        for res, code, rows, plan, src, crop in (
            (1,9,1058,(2800,1866,1058),(1862,1050,2,4),(3,3,1856,1044)),
            (2,8,3174,(6000,4000,2268),(3980,2240,10,14),(2,2,3976,2236)),
        ):
            # Feed the B3 recording settings to the native selector and table readers.
            ratios = (1,1,1,3,1,3,1,1) if res == 1 else (1,1,1,1,5,7,5,7)
            for rate in (2,3,4,6):
                self.u.mem_write(F+0x4d4,bytes([2,res,rate]))
                selected = self.call(0x100F6D54,F)
                self.assertEqual(selected,code)
                a = self.call(0x100F6630, selected, 2)
                b = self.call(0x100F665A, selected, 2)
                self.assertEqual(self.fields(a,'HHH'),(rows,0,5600))
                self.assertEqual(self.fields(b+0x16,'HHH'),(rows,0,plan[1]))
                self.assertEqual(self.fields(b+0x6c,'H'),(0 if res==1 else 2268,))
                self.assertEqual(self.fields(self.call(0x100F6DEC,selected,2),'8I'),ratios)
                self.call(0x10143CD2, C, F)
                self.assertEqual(self.fields(C+2,'3H'),plan)
                self.u.reg_write(UC_ARM_REG_R2,0x21)
                self.call(0x10145752, A, F)
                self.assertEqual(self.fields(A+0x22,'4H'),src)
                self.assertEqual(self.fields(A+0x38,'4H'),crop)

    def test_stock_monitor_and_high_rate_codes(self):
        self.machine(self.stock)
        for res,rate,monitor,record in ((1,6,5,9),(2,6,4,8),(1,0,7,11),(1,1,7,11)):
            self.u.mem_write(F+0x4d4,bytes([2,res,rate]))
            for view,expected in ((1,monitor),(0,record)):
                self.put(F,1,view)
                self.assertEqual(self.call(0x100F6D54,F),expected)

    def test_b3_stock_requests(self):
        """Run the native request builder with the B3 recording contexts."""
        from unicorn.arm_const import UC_ARM_REG_R2, UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R11
        for res, kind, flag, extra, margin, tile, align, source, output in (
            (1,10,0,2,3,(6,3),0,(1862,1050),(1920,1080)),
            (2,16,1,1,2,(7,7),128,(3980,2240),(3840,2160)),
            # Cross the two kinds offline. The flag follows resolution while
            # the extra record format follows kind. Neither row is a camera observation.
            (1,16,0,1,3,(6,3),0,(1862,1050),(1920,1080)),
            (2,10,1,2,2,(7,7),128,(3980,2240),(3840,2160)),
        ):
            self.machine(self.stock)
            self.stub(0x10188436, 0)
            self.put(F,1,0)
            self.u.mem_write(F+0x4d4,bytes([2,res,6]))
            self.put(F+0x608,1)
            self.put(F+0x2564,2)  # Synthetic zero shift.
            self.put(D+0x144,F)
            self.u.mem_write(D+0xd, bytes([kind]))
            self.put(D+0x94,A)
            self.put(D+0xa8,C)
            for desc in (A,C):
                self.put(desc+4,E)
            self.put(E,0x40000000)
            self.u.reg_write(UC_ARM_REG_R2,0x21)
            self.call(0x10145752,A,F)
            self.call(0x1014688E,C,F+0x4d5)
            job = 0xc2200000
            for reg, val in ((UC_ARM_REG_R4,D),(UC_ARM_REG_R5,0xc2210000),
                             (UC_ARM_REG_R6,0),(UC_ARM_REG_R8,B),(UC_ARM_REG_R9,0),
                             (UC_ARM_REG_R11,job)):
                self.u.reg_write(reg,val)
            self.call(0x1009CD18,stop=0x1009CF3C)
            self.assertEqual(self.fields(STACK+0x10,'4I'),(margin,)*4)
            self.assertEqual(self.fields(STACK+0x34,'5I'),(flag,0,A,C,extra))
            self.u.emu_start(0x1009CF3D,0x100EF818,count=4000)
            self.assertEqual(self.u.reg_read(UC_ARM_REG_PC),0x100EF818)
            self.assertEqual(self.fields(job+12,'B'),(0,))
            self.assertEqual(self.fields(job+16,'II'),(flag,align))
            self.assertEqual(self.fields(job+0x30,'BB'),tile)
            self.assertEqual(self.fields(job+0x34,'I'),(1-flag,))
            self.assertEqual(self.fields(job+0x3c,'4I'),source+output)

    def test_recording_modes_and_encoder(self):
        for image, patched in ((self.stock, False), (self.route_a, True)):
            self.machine(image)
            for rate in (2, 3, 4):
                for quality in (0, 1):
                    for res in (0, 1):
                        target = 1 if patched else res
                        mode = bytes([res, rate, quality])
                        self.u.mem_write(A, mode)
                        self.call(0x1035566C)
                        row = target*10 + (rate-2)*2 + quality
                        self.assertEqual(self.fields(B, 'B'), (row,))
                        self.u.mem_write(A+0x6e, mode)
                        self.call(0x102AC590)
                        self.assertEqual(self.fields(B, 'BB'), (target, rate))
                        self.assertEqual(self.u.mem_read(B+8, 8), self.u.mem_read(0x10713154+28*row+20, 8))

    def test_sizes_and_mux(self):
        for image, patched in ((self.stock, False), (self.route_a, True)):
            self.machine(image)
            for idx in range(3):
                target = 1 if patched and idx == 2 else idx
                size = ((1280, 720), (1920, 1080), (3840, 2160))[target]
                for entry in (0x1020BFF2, 0x1020BFFC, 0x1020C006):
                    self.assertEqual(self.fields(self.call(entry, idx), 'HH'), size)
                self.u.mem_write(A+5, bytes([idx]))
                for entry in (0x102CDEA8, 0x102CDED0, 0x102CDFE0, 0x102CE026):
                    self.assertEqual(self.call(entry), 1)
                self.assertEqual(self.fields(B+0xa0, 'HH'), size)
                self.assertEqual(self.fields(B+0xb2, 'HH'), size)
                self.assertEqual(self.fields(B+0xba, 'HH'), (1920,1080) if target == 2 else (0,0))

    def test_buffer_planning_and_ipu_job(self):
        for image, patched in ((self.stock, False), (self.route_a, True)):
            self.machine(image)
            for idx in (1, 2):
                for rate in (2, 3, 4):
                    # Synthetic recording settings. Run the native frontend plan.
                    self.put(F, 1, 0)
                    self.u.mem_write(F+0x4d5, bytes([idx,rate]))
                    self.call(0x10143CD2, E, F)
                    front = (6000,4000,2268) if idx == 2 else (2800,1866,1058)
                    self.assertEqual(self.fields(E+2, '3H'), front)
                    # Native descriptor, initialized with one simulated pool block.
                    self.put(C+4, D)
                    self.put(D, 0x40000000)
                    self.call(0x1014688E, C, F+0x4d5)
                    uhd = idx == 2 and not patched
                    padded = (3984,2176) if uhd else (1920,1088)
                    out = (3840,2160) if uhd else (1920,1080)
                    self.assertEqual(self.fields(C+0x1e, '5H'), (*padded, *out, 128 if uhd else 0))
                    self.u.reg_write(UC_ARM_REG_R7, F+0x4d5)
                    self.u.reg_write(UC_ARM_REG_R6, 1)
                    self.call(0x101469A6, stop=0x101469B2)
                    frame, = self.fields(STACK+8, 'I')
                    self.assertEqual(frame, 0xC6CC00 if uhd else 0x339800)
                    y, uv = self.fields(C+0x2c, 'II')
                    self.assertLessEqual(uv-y+padded[0]*padded[1]//2, frame)
                    # Feed those dimensions to the backend. No pixel simulation.
                    self.put(A, D, 0, B)
                    self.put(A+0x34, 1, 0, E, C)
                    self.put(D+0x144, F)
                    self.u.mem_write(E+0x22, struct.pack('<HH', *front[1:]))
                    self.call(0x100EF7B8, stop=0x100EF818)
                    job = B+12
                    self.assertEqual(self.fields(job+0x30, 'II'), front[1:])
                    self.assertEqual(self.fields(job+0x38, 'II'), out)
                    self.assertEqual(self.fields(job+0x24, 'BB'), (7,7) if uhd else (6,3))
                    self.assertEqual(self.fields(job+8, 'I'), (128 if uhd else 64,))
                    params = 0xc2200000
                    self.call(0x102507CA, B, params)
                    self.put(B+0x4758, 0xc2210000)
                    self.call(0x10250DF6, B, params, stop=0x1024C1A8)
                    self.assertEqual(self.fields(params+0x430, 'II'), (32, 17 if uhd else 136))
                    self.assertEqual(self.fields(params+0x3a8, 'II'), front[1:])
                    scale = (68223, 68798) if uhd else (136475, 137533) if idx == 2 else (63681, 64193)
                    self.assertEqual(self.fields(params+0x438, 'II'), scale)
                    if idx == 2:
                        # A second *synthetic* request uses a centered 3840x2160
                        # region. These are not the measured B3 margins.
                        self.put(A+0x10, 80, 80, 54, 54)
                        self.call(0x100EF7B8, stop=0x100EF818)
                        self.call(0x102507CA, B, params)
                        self.call(0x10250DF6, B, params, stop=0x1024C1A8)
                        self.assertEqual(self.fields(params+0x3a8, 'II'), (3840, 2160))
                        self.assertEqual(self.fields(params+0x438, 'II'),
                                         (65536, 65536) if uhd else (131037, 131011))
                        self.put(A+0x10, 0, 0, 0, 0)

    def test_video_allocations(self):
        for image, patched in ((self.stock, False), (self.route_a, True)):
            self.machine(image)
            for rate in (2, 3, 4):
                for res in (0, 1):
                    uhd = not patched and res == 0
                    self.u.mem_write(A+0x6e, bytes([res, rate]))
                    self.u.reg_write(UC_ARM_REG_R6, A)
                    self.u.reg_write(UC_ARM_REG_R4, B)
                    self.put(STACK, 0x4000000, 0x40000000)
                    self.call(0x102AC52A, stop=0x102AC554)
                    self.assertEqual(self.fields(B+12, 'I')[0]*3+0x8000, 0x23a0800 if uhd else 0x8ff000)
                    self.u.reg_write(UC_ARM_REG_R7, A)
                    self.call(0x102AC6F4, stop=0x102AC728)
                    sizes = self.fields(0xC1F68D54+0x24, 'II')
                    self.assertEqual(sizes, (0x6b49d20,0x405f7e0) if uhd else (0x1896402,0xfa56ea))
