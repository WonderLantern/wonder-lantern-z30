# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run stock C1.20 display routines in isolated Unicorn RAM. No device I/O."""
from itertools import permutations
import json
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_MEM_WRITE, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import BASE, StockImage

GLOBAL = 0xC1808170
WORK = 0xC1D611C8
CTX, ARG, STOP = 0x30000000, 0x30000100, 0x30000200
ENQUEUE = 0x10199CDC
REGISTER, REMOVE, CAN_REMOVE = 0x10282766, 0x10282860, 0x10282730


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class Driver:
    def __init__(self, eg):
        StockImage(eg)
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for addr, size in ((BASE, (len(eg)+4095) & ~4095), (CTX, 65536),
                           (0xC1800000, 65536), (0xC1D50000, 0x20000), (0x20140000, 0x8000)):
            u.mem_map(addr, size)
        u.mem_write(BASE, eg)
        self.put(GLOBAL + 0x34, WORK)
        self.put(GLOBAL + 0x1C, CTX)
        self.mmio = []
        u.hook_add(UC_HOOK_MEM_WRITE, lambda uc, op, a, n, v, data: self.mmio.append((a, v)),
                   begin=0x20140000, end=0x20147FFF)

    def put(self, a, v, size=4):
        self.u.mem_write(a, v.to_bytes(size, 'little'))

    def get(self, a, size=4):
        return int.from_bytes(self.u.mem_read(a, size), 'little')

    def call(self, entry, *args, stop=STOP):
        self.mmio.clear()
        u = self.u
        for reg, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(reg, v)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.reg_write(UC_ARM_REG_SP, CTX + 0xF000)
        u.emu_start(entry | 1, stop, count=5000)
        require(u.reg_read(UC_ARM_REG_PC) == stop, hex(entry))
        return u.reg_read(UC_ARM_REG_R0)

    def pool(self):
        results = []
        for output in (0, 1):
            count = WORK + 0x4D7 + output*3 + 2
            slots = 0xC1D5725C + output*36
            for active in (0, 1):
                for state in range(4):
                    self.put(GLOBAL, active, 1)
                    self.put(WORK+2, state, 1)
                    allowed = self.call(CAN_REMOVE, 2, output)
                    require(allowed == (active != output or state == 0), 'unexpected removal gate')
                    self.u.mem_write(ARG, struct.pack('<BBHHBxIII', output, 2, 720, 480, 11,
                                                      2, 0xD0000000, 0xD0200000))
                    require(self.call(REGISTER, ARG) == 1 and not self.mmio, 'register')
                    require(self.get(count, 1) == 2 and self.get(slots+4) == 0xD0200000, 'pool')
                    require(self.call(REGISTER, ARG) == 0, 'capacity')
                    require(self.call(REMOVE, ARG) == allowed and not self.mmio, 'remove')
                    if not allowed:
                        require(self.get(count, 1) == 2, 'blocked release changed pool')
                        # Fixture change only. It is not a safe way to stop the real channel.
                        self.put(WORK+2, 0, 1)
                        require(self.call(REMOVE, ARG) == 1, 'idle remove')
                    require(not self.get(count, 1) and not self.get(slots, 12), 'release')
                    results.append(allowed)
        return dict(cases=len(results), blocked=results.count(0), released_after_idle=results.count(0))

    def order(self):
        mapping = {1: 2, 2: 3, 3: 1, 4: 0}
        cases = 0
        for offset in (0, 0x4000):
            self.put(CTX+4, offset)
            for order in permutations(mapping):
                self.u.mem_write(ARG, bytes(order))
                word = sum(mapping[v] << (4*i) for i, v in enumerate(order))
                require(self.call(0x10282F90, ARG) == 1, 'priority setter')
                require(self.mmio == [(0x20141480+offset, word)], 'priority register')
                require(self.u.mem_read(WORK+0x1FC, 4) == bytes(order), 'cache')
                self.call(0x1028919A, CTX, ARG)
                require(self.u.mem_read(ARG, 4) == bytes(map(mapping.get, order)), 'priority readback')
                cases += 1
        return dict(roundtrips=cases)

    def coexistence(self):
        # Two independently supplied address lists, same format and geometry.
        self.put(WORK+2, 3, 1)
        for address in (0xD0000000, 0xD0200000):
            self.u.mem_write(ARG, struct.pack('<BBHHBxII', 0, 2, 720, 480, 11, 1, address))
            require(self.call(REGISTER, ARG) == 1, 'second client rejected')
        require(self.get(WORK+0x4D9, 1) == 2, 'missing second registration')
        require(self.call(REMOVE, ARG) == 0, 'unexpected release on active output')
        self.put(WORK+2, 0, 1)
        require(self.call(REMOVE, ARG) == 1, 'second client release')
        require(self.get(0xC1D5725C) == 0xD0000000 and self.get(WORK+0x4D9, 1) == 1,
                'first client lost')
        return dict(independent_lists_accepted=2, exclusive=False)

    def upper_pool(self):
        # LCD output 1 maps to driver output 0. Upper slot 0 matches USB observations.
        self.u.mem_map(0xC1810000, 4096)
        self.u.mem_map(0xC1D87000, 0x2000)
        self.put(WORK+2, 3, 1)
        def counts():
            return [self.call(0x104B8B44, 1, 2), self.get(WORK+0x4D9, 1)]

        addresses = (0xD0000000, 0xD0100000, 0xD0200000)
        self.u.mem_write(ARG, struct.pack('<IIHHII3I', 1, 2, 720, 480, 5, 3, *addresses))
        require(self.call(0x104B8A48, ARG) == 1 and counts() == [3, 3], 'upper pool setup')
        self.u.mem_write(ARG, struct.pack('<IIHHIII', 1, 2, 720, 480, 5, 1, 0xD0300000))
        require(self.call(0x104B8A48, ARG) == 0, 'fourth address accepted')
        full = counts()
        self.u.mem_write(ARG, struct.pack('<IIII', 1, 2, 1, addresses[0]))
        require(self.call(0x104B8AD2, ARG) == 0, 'active removal accepted')
        blocked = counts()
        require(full == [4, 3] and blocked == [3, 3], 'unexpected accounting')
        require(self.u.mem_read(0xC1D5725C, 12) == struct.pack('<3I', *addresses), 'lost pool')
        return dict(after_full=full, after_blocked_remove=blocked)

    def false_idle(self):
        self.u.mem_map(0xC1810000, 4096)
        self.u.mem_map(0xC1D87000, 0x2000)
        self.put(WORK+2, 3, 1)
        self.u.mem_write(ARG, struct.pack('<IIHHIII', 1, 2, 720, 480, 5, 1, 0xD0000000))
        require(self.call(0x104B8A48, ARG) == 1, 'single registration')
        self.u.mem_write(ARG, struct.pack('<IIII', 1, 2, 1, 0xD0000000))
        require(self.call(0x104B8AD2, ARG) == 0, 'active removal')
        stale = [self.call(0x104B8B44, 1, 2), self.get(WORK+0x4D9, 1)]
        require(stale == [0, 1] and self.get(0xC1D5725C) == 0xD0000000, 'false idle')
        return stale

    def mask_source(self):
        self.put(CTX+4, 0x4000)
        for gr0 in (0, 1):
            self.put(0x201465C0, gr0 << 1)
            self.put(0x201475C0, (1-gr0) << 1)
            self.call(0x10289980, CTX, 1, 1, ARG)
            require(self.get(ARG+20) == gr0, 'unexpected mask source')
        # No pointer to this getter is stored in the image; a capstone bl scan
        # of 0x10020000-0x10680000 also found no caller.
        image = bytes(self.u.mem_read(BASE, 0x2000000))
        require(struct.pack('<I', 0x10289981) not in image, 'getter pointer found')
        return dict(gr1_getter_reads='0x201465c0', mismatches=2, pointer_literals=0)

    def formats(self):
        # 10284688 maps the request enum to the channel format byte, 10289b00
        # packs it into GR1 +0x200 and 1029d292 checks region alignment.
        # The table says nothing about whether hw 0 has per-pixel alpha.
        self.put(CTX+4, 0x4000)
        rect, scale, extra, desc, region = ARG, ARG+16, ARG+32, ARG+64, ARG+128
        self.u.mem_write(rect, struct.pack('<4h', 0, 0, 720, 480))
        self.u.mem_write(scale, bytes([0, 1, 1, 0, 1, 1]))
        self.u.mem_write(extra, bytes(4))
        table = {}
        for enum in range(11, 18):
            self.put(CTX+0xF000, desc)
            require(self.call(0x10284688, enum, rect, scale, extra) == 1, 'format enum')
            hw = self.get(desc, 1)
            require(self.call(0x10289B00, CTX, 1, desc) == 0, 'format setter')
            writes = [(a, v) for a, v in self.mmio if a == 0x20147200]
            require(len(writes) == 1 and not [a for a, v in self.mmio if a < 0x20147000],
                    'format register')
            widths = {}
            for inst, kind in ((0, 0), (1, 0x143)):
                self.put(CTX, kind)
                step = next(w for w in range(2, 64, 2) if self._region_ok(region, hw, w))
                widths[f'inst{inst}'] = step
            self.put(CTX, 0)
            table[enum] = dict(hw=hw, gr1_200=hex(writes[0][1]), min_width=widths)
        require([v['hw'] for v in table.values()] == list(range(7)), 'enum mapping')
        return table

    def _region_ok(self, region, hw, width):
        inst = 1 if self.get(CTX) == 0x143 else 0
        self.u.mem_write(region, struct.pack('<HHIIHHHH', width, 8, 0xD0000000, 0xD0100000,
                                             1024, 1024, 0, 0))
        self.put(CTX+0xF000, 480)
        return self.call(0x1029D292, region, inst, hw, 720) == 1

    def setup_worker(self, queue_full=False):
        """Exercise stock descriptor rotation. OS calls and unrelated channels are stubbed."""
        pending, submitted, current = 0xC1D572C4, 0xC1D572D8, 0xC1D572E4
        events = []
        callback = CTX + 0x800
        recycle = 0xC1D5E174
        self.u.mem_write(recycle, struct.pack('<5I', CTX+0x740, 0, 3 if queue_full else 0, 3, 4))
        self.put(CTX+4, 0x4000)
        self.put(WORK+0x4F9, 3, 1)
        self.put(0xC1807EC4, 0x10282A79)

        def intercept(u, pc, size, data):
            r0, r1 = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            if pc == 0x1028A790:
                require(r0 == recycle, 'wrong return queue')
                events.append(('rejected' if queue_full else 'return', self.get(r1)))
                return
            elif pc == 0x10281824:
                require(r1 == 1, 'GR1 plane ID')
                events.append(('configure', r0))
                return
            elif pc == callback:
                events.append(('callback', r0))
            elif pc == 0x1021157C:
                require(r0 == 0xC1D5728C, 'queue')
                events.append(('post', self.get(r1+16), self.get(r1+20)))
            elif pc == 0x1028855C:
                events.append(('gate', r1))
                return
            u.reg_write(UC_ARM_REG_R0, 1)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        for pc in (0x10199BB0, 0x10199BAA, 0x10199E04, 0x10284C58, 0x1028345E,
                   0x10283428, 0x10283264, 0x1028321A, 0x1027FBA4, 0x10281824,
                   0x10283C9A, 0x102831F4, 0x1027F480, 0x1028A790,
                   0x1021157C, 0x1028855C, 0x1021CE38, 0x1021CE24, callback):
            self.u.hook_add(UC_HOOK_CODE, intercept, begin=pc, end=pc+1)

        def tick(item=0, visible=True, event=None):
            events.clear()
            cursor = self.get(GLOBAL+0x28)
            if event is None:
                event = 6 if cursor % 2 else 2
            msg = 0xC1D578C8 + 28*cursor
            self.call(0x1029F108, event)
            require(events == [('post', 0x4206001F, event)] and
                    self.get(msg+24) == msg and self.get(GLOBAL+0x28) == (cursor+1) % 10,
                    'event dispatch')
            self.put(pending, item)
            self.call(0x10283DE4, msg)
            gate = [v for a, v in self.mmio if a == 0x20145224]
            require(gate == [0, 1], 'update gate')
            if item:
                require(self.mmio[0] == (0x20145224, 0) and self.mmio[-1] == (0x20145224, 1), 'gate scope')
                require(not any(0x20146000 <= a < 0x20147000 for a, v in self.mmio), 'GR0 write')
            if item and visible:
                require(self.get(0x20147480) == self.get(item+16) and
                        self.get(0x201474C4) == self.get(item+20) and self.get(0x201475C0) == 2,
                        f'GR1 submission {self.mmio}')
            # Consume only simulated queue entries, after the worker exits.
            writes = self.mmio.copy()
            if queue_full:
                require(self.get(recycle+8) == 3, 'full queue changed')
            else:
                for action in events:
                    if action[0] == 'return':
                        require(self.call(0x1028A7E6, recycle, ARG) == 1 and
                                self.get(ARG) == action[1], 'return queue mismatch')
                require(self.get(recycle+8) == 0, 'unconsumed returns')
            self.mmio[:] = writes
            return list(events)

        self.put(CTX, 0x143)
        self.put(0x20146200, 0x30016)
        self.put(0xC1D58BFC, 720)
        self.put(0xC1D58C00, 480)
        self.put(WORK+0x4D3, 17, 1)
        return tick

    def worker(self, queue_full=False):
        tick = self.setup_worker(queue_full)
        pending, submitted, current = 0xC1D572C4, 0xC1D572D8, 0xC1D572E4
        callback = CTX + 0x800
        a, b = CTX+0x1000, CTX+0x2000
        # Cached GR1 region 1 geometry, 64x32 at (320,220).
        self.u.mem_write(WORK+0x252+320+32, struct.pack('<16H', 64,32,64,32,
                         0,0,64,32,0,0,64,32,320,220,384,252))
        for addr, color in ((a, 0xD0000000), (b, 0xD0200000)):
            self.put(addr, 17, 1)
            self.u.mem_write(addr+8, struct.pack('<4I', 1, 1, color, color+4096))
            self.put(addr+0x300, 1)
            self.put(addr+0x304, 1)
            self.u.mem_write(addr+0x308, bytes([0,1,1,0,1,1]))
            self.u.mem_write(addr+0x318, struct.pack('<4H', 0,0,720,480))
            self.put(addr+0x314, 1)
        tick(a)
        require(self.get(submitted) == a and self.get(0xC1D572FC) == 1, 'A staging')
        tick(b)
        require(self.get(current) == a and self.get(submitted) == b and self.get(0xC1D57308) == 1,
                'A current, B staged')
        actions = tick()
        if queue_full:
            require(('rejected', a) in actions, 'queue failure not exercised')
            retry = tick()
            require(self.get(current) == a and self.get(submitted) == b and
                    ('rejected', a) in retry, 'lost descriptor on full recycle queue')
            return dict(old_retained=True, submitted_retained=True, retried=True)
        require(self.get(current) == b and ('return', a) in actions, 'A return')
        require(actions.index(('return', a)) < actions.index(('gate', 0)), 'return order')
        require(('return', b) not in tick(), 'idle IRQ cannot release last buffer')
        # A zero-region descriptor can retire B without borrowing B's backing memory.
        empty = CTX+0x3000
        self.u.mem_write(empty, bytes(self.u.mem_read(a, 0x320)))
        self.u.mem_write(empty+8, bytes(0x2F8))
        self.put(empty+0x300, 0)
        self.put(empty+0x314, 0)
        actions = tick(empty, visible=False)
        require(self.get(0x201475C0) == 0 and self.get(submitted) == empty, 'empty rejected')
        require(('return', b) not in actions, 'premature release')
        actions = tick()
        require(('return', b) in actions and self.get(current) == empty, 'B still held')
        require(self.get(0x201475C0) == 0, 'mask resurrected')
        old_addresses = [self.get(0x20147480), self.get(0x201474C4)]
        require(old_addresses == [self.get(b+16), self.get(b+20)], 'unexpected address erase')
        self.put(a+0x314, 0)
        self.put(a+0x310, callback | 1)
        actions = tick(a)
        require(actions.index(('configure', a)) < actions.index(('callback', 0x42063003))
                < actions.index(('gate', 1)), 'callback timing')
        # Invalid second-plane pointer. A return or callback alone does not mean success.
        self.put(b+20, self.get(b+20)+1)
        actions = tick(b, visible=False)
        require(self.get(0x20147480) == self.get(a+16) and self.get(0x201474C4) == self.get(a+20),
                'invalid region replaced active addresses')
        require(('return', b) in actions and self.get(submitted) != b, 'failure return path')
        # Region 1 valid, region 2 invalid. Does the stock worker roll back region 1?
        self.put(b+20, self.get(b+20)-1)
        self.put(b+0x300, 2)
        self.u.mem_write(b+8+76, struct.pack('<4I', 2, 1, 0xD0300000, 0xD0301001))
        self.u.mem_write(WORK+0x252+320+64, struct.pack('<16H', 64,32,64,32,
                         0,0,64,32,0,0,64,32,400,220,464,252))
        actions = tick(b, visible=False)
        require(('return', b) in actions, 'second plane failure')
        partial = (self.get(0x20147480) == self.get(b+16) and
                   self.get(0x201474C4) == self.get(b+20) and self.get(0x201475C0) & 2 != 0)
        require(partial and self.get(current) == a and self.get(submitted) != b,
                'partial commit behaviour changed')
        return dict(return_on_third_tick=True, idle_retains_current=True,
                    callback_before_gate_close=True, plane_setup='stock', empty_retires_b=True,
                    addresses_remain_after_hide=True, invalid_returned=True,
                    region1_survives_region2_failure=partial)

    def irq(self):
        cases = 0
        self.put(CTX+4, 0x4000)
        for irq in (111, 112, 113):
            self.put(CTX+12, irq)
            self.put(CTX+16, 0x1029F165)
            for flag in (1, 2, 4, 16, 0x10000, 0x100000, 0x110000, 0x10010):
                self.put(0x20145214, flag)
                require(self.call(0x10288084, CTX, stop=ENQUEUE) == 0xC1D4AF98, 'event object')
                require(self.mmio == [(0x20145214, flag)], 'interrupt acknowledgement')
                expected = (flag & 65535) | (2 if flag & 0x10000 else 0) | (4 if flag & 0x100000 else 0)
                if irq == 112:
                    expected <<= 16
                require(self.u.reg_read(UC_ARM_REG_R1) == expected, 'IRQ event mask')
                cases += 1
        return dict(cases=cases, event_object='0xc1d4af98', bit16_event=['0x2','0x20000','0x2'])


def check(eg):
    return dict(upper=Driver(eg).upper_pool(), false_idle=Driver(eg).false_idle(),
                pool=Driver(eg).pool(), coexistence=Driver(eg).coexistence(),
                priority=Driver(eg).order(), irq=Driver(eg).irq(),
                mask=Driver(eg).mask_source(), worker=Driver(eg).worker(),
                queue_full=Driver(eg).worker(queue_full=True), formats=Driver(eg).formats())


if __name__ == '__main__':
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'Z_30_0120.bin'
    print(json.dumps(check(extract_eg(source.read_bytes())), indent=2))
