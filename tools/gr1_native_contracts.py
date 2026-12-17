"""Run stock C1.20 display routines in isolated Unicorn RAM. No device I/O."""
from itertools import permutations
import json
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_MEM_WRITE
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
    return dict(pool=Driver(eg).pool(), coexistence=Driver(eg).coexistence(),
                priority=Driver(eg).order(), irq=Driver(eg).irq(),
                mask=Driver(eg).mask_source(), formats=Driver(eg).formats())


if __name__ == '__main__':
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'Z_30_0120.bin'
    print(json.dumps(check(extract_eg(source.read_bytes())), indent=2))
