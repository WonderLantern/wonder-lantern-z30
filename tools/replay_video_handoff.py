# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Z30 C1.20 B3 video handoff experiment. No camera I/O or patch creation.

Execute native code with synthetic pools and a private downstream settings copy.
The front and back pieces are explicitly joined here, not by an emulated RTOS.
"""
import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

from verify_oversampled_1080p import (ROOT, RET_SENTINEL, STACK_TOP, TAIL_RUN,  # noqa: F401  (for verify_native_og.py)
                                      extract_eg, make_uc)
from z30_extensions.platform.z30_120 import SCATTER

SRC, DST, CTX, AUX, FRONT, BACK, PLAN, STAGE, TASK, JOB, POOL, GRID, NODES = (
    0xc3000000 + i*0x10000 for i in range(13))
QUEUE, REQUEST, ENCODER, MUX = 0xc1f68c6c, 0xc1f68ed8, 0xc1f68cc8, 0xc1f69750
SLOTS, LISTS, PAYLOAD, SUBMIT = (0xc3200000 + i*0x10000 for i in range(4))
REGS = [getattr(arm, f'UC_ARM_REG_R{i}') for i in range(13)]


class Handoff:
    def __init__(self, stock, *, scatter=False):
        self.u = make_uc(stock, b'', TAIL_RUN)
        if scatter:
            source, destination, size, _ = SCATTER
            self.copy(destination, source, size)
        self.node = NODES
        self.allocation = 0
        self.events = []
        self.node_sizes = []
        # Single-threaded mutexes, event notifications, local allocator and cache.
        for address in (0x10199bb0, 0x10199baa, 0x1021cd56, 0x1021cd38,
                        0x10199e12, 0x10199e0a, 0x10211f5e):
            self.stub(address, lambda: 0)
        self.cache_ops = []
        for address in (0x10204b0c, 0x10204b7c):
            self.stub(address, lambda a=address: self.cache_ops.append((a, self.reg(0), self.reg(1))) or 0)
        self.stub(0x10199cdc, self.event)
        self.stub(0x10211f4c, self.alloc_node)
        self.stub(0x10146db0, self.alloc_grid)
        self.stub(0x10218576, lambda: self.reg(0))  # Synthetic identity mapping
        self.stub(0x102e9cc8, lambda: POOL)
        self.stub(0x103967bc, lambda: SUBMIT)
        # Initialize dispatch slot 9 and its stock vtable in simulated RAM.
        self.put(0xc181099c+9*4, 0x10245c11)
        self.copy(0xc1810378, 0x11f9200c, 32)
        self.put(0xc18109ec, 1)
        self.put(POOL+4, POOL+16)
        self.put(POOL+16, GRID)

    def put(self, address, *words):
        self.u.mem_write(address, struct.pack(f'<{len(words)}I', *words))

    def get(self, address, fmt='I'):
        return struct.unpack('<'+fmt, self.u.mem_read(address, struct.calcsize('<'+fmt)))

    def word(self, address):
        return self.get(address)[0]

    def copy(self, dest, src, size):
        self.u.mem_write(dest, bytes(self.u.mem_read(src, size)))

    def reg(self, n):
        return self.u.reg_read(REGS[n])

    def stub(self, address, func):
        def handle(u, *args):
            u.reg_write(REGS[0], func())
            u.reg_write(arm.UC_ARM_REG_PC, u.reg_read(arm.UC_ARM_REG_LR))
        self.u.hook_add(UC_HOOK_CODE, handle, begin=address, end=address)

    def event(self):
        self.events.append((self.reg(0), self.reg(1)))
        return 0

    def alloc_node(self):
        self.node_sizes.append(self.reg(0))
        self.node += 64
        assert self.node < GRID and self.reg(0) <= 64
        return self.node

    def alloc_grid(self):
        assert self.reg(1) == 0x4a
        self.allocation = self.reg(2)
        assert 0 < self.allocation < 0x40000
        return POOL

    def call(self, start, *args, stop=RET_SENTINEL, regs=None):
        u = self.u
        u.reg_write(arm.UC_ARM_REG_SP, STACK_TOP)
        u.reg_write(arm.UC_ARM_REG_LR, RET_SENTINEL | 1)
        for i, v in {**dict(enumerate(args)), **(regs or {})}.items():
            u.reg_write(REGS[i], v)
        try:
            u.emu_start(start | 1, stop, count=10_000_000)
        except Exception as exc:
            raise RuntimeError(f'{start:#x} at {u.reg_read(arm.UC_ARM_REG_PC):#x}') from exc
        pc = u.reg_read(arm.UC_ARM_REG_PC)
        assert pc == stop, (hex(start), hex(pc), hex(stop))
        return self.reg(0)

    def descriptors(self, front, back):
        # +4d4 and zero displacement are assumed. +4d5/6, +107 and +608 are from B3.
        self.put(FRONT, 1, 0)
        self.put(FRONT+0x608, 1)
        self.put(FRONT+0x2564, 2)
        self.u.mem_write(FRONT+0x4d4, bytes([2, front, 6]))
        self.put(FRONT+0xac, 1)
        self.put(SRC+4, AUX)
        self.put(AUX, 0x40000000)
        code = self.call(0x100f6d54, FRONT)
        self.call(0x10143cd2, PLAN, FRONT)
        self.call(0x10145752, SRC, FRONT, 0x21)
        self.copy(BACK, FRONT, 0x3000)
        self.u.mem_write(BACK+0x4d5, bytes([back]))
        self.put(CTX+0x144, BACK)
        self.put(CTX+0x94, SRC)
        self.put(CTX+0xa8, DST)
        self.put(CTX+0x30, 1)
        self.put(CTX+0xd, 10 if back == 1 else 16)
        self.put(DST+4, AUX+16)
        self.put(AUX+16, 0x50000000)
        self.call(0x1014688e, DST, BACK+0x4d5)
        return code, self.get(PLAN+2, '3H'), self.get(SRC+0x22, '4H')

    def tiles(self):
        self.put(STAGE+0x3ce0, POOL)
        self.u.mem_write(STACK_TOP, bytes(0x48))
        self.call(0x1009cd18, stop=0x100ef92a, regs={
            4: CTX, 5: STAGE, 6: 0, 8: AUX+0x100, 9: 0, 11: JOB})
        assert self.reg(11) == 1
        # The submitted descriptor is returned in r9 and owned by the task.
        self.put(STAGE+0x3ce0, self.reg(9))
        return dict(flag=self.word(STACK_TOP+0x34), extra=self.get(STACK_TOP+0x44,'B')[0],
                    tile=self.get(JOB+0x30,'2B'), grid=self.get(JOB+0x475c,'2I'),
                    published_grid=self.get(STAGE+0x3ce0+0x144,'2I'), requested=self.allocation,
                    source=self.get(JOB+0x3c,'2I'), target=self.get(JOB+0x44,'2I'),
                    margins=self.get(JOB+0x4c,'4I'), q16=self.get(JOB+0x130+0x438,'2I'))

    def setup(self):
        self.call(0x1009f554, CTX, TASK+4)
        self.call(0x10099252, CTX, STAGE, 0, TASK)
        assert self.word(TASK+0x738) == DST and self.word(TASK+0x784) == STAGE+0x3ce0
        return self.call(0x100991be, self.get(CTX+0xd, 'B')[0], 0)

