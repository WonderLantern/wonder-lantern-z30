# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Execute the linked dispatcher and display code with synthetic I/O completions."""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC

from compile_core import check
from link_v89 import ACTIVE, card
from native_runtime import Context, STACK


class Pipeline:
    def __init__(self, stock, pkg, layout, name, raw):
        self.cx = cx = Context(stock, stock)
        self.u = u = cx.u
        base = card.CHECK_BASES[1]
        delta = base - pkg.link_base
        cx.map(base, len(pkg.tail))
        u.mem_write(base, card.relocate(pkg.tail, pkg.relocs, delta))
        self.lab = layout['lab']
        self.s = base + layout['state']
        self.size = layout['size']
        offset = layout['offsets'][name]
        self.fn = {k: base + offset + a for k, a in raw.items()}
        for site, full, burst in layout['routes']:
            (e,) = (e for e in pkg.edits if e.address == site)
            u.mem_write(site, card.relocate(e.replacement, e.relocs, delta))
            cases = [(0, full, 0), (1, burst, 0)]
            pre = self.s + self.size - 344
            if site == 0x103BC43E and layout.get('peers') and 'pre_plan' in raw:
                cases.extend((self.s, full if stage in (1, 2) else burst, stage) for stage in range(1, 8))
            for flag, target, stage in cases:
                if stage:
                    self.put(pre, stage)
                self.put(base + ACTIVE, flag)
                for k in range(4):
                    u.reg_write(UC_ARM_REG_R0 + k, 0x123400 + k)
                u.reg_write(UC_ARM_REG_CPSR, (u.reg_read(UC_ARM_REG_CPSR) & 0xFFFFFFF) | 0xB0000000)
                cx.block(site, (target + delta) & ~1)
                check(u.reg_read(UC_ARM_REG_CPSR) >> 28 == 11, 'Hook changed flags')
                check(all(u.reg_read(UC_ARM_REG_R0 + k) == 0x123400 + k for k in range(4)), 'Hook changed argument')
            if len(cases) > 2:
                self.put(pre, 0)
        self.put(base + ACTIVE, 0)
        for p in range(offset, offset + raw['lab_layout'], 2):
            x, y, z, w = pkg.tail[p : p + 4]
            if x >> 4 == 5 and y == 0xEC and z == 14 and w & 15 == 15:
                u.hook_add(UC_HOOK_CODE, self.clock, (w >> 4, x & 15), begin=base + p, end=base + p)
        self.now = 48000

    def irq_retry(self, entries):
        u, s = self.u, self.s
        for idx, offset in enumerate(entries):
            a = card.CHECK_BASES[1] + offset
            counter = s + (55556 if idx < 4 else 55560)

            def lose(u, pc, size, _):
                nonlocal attempts
                attempts += 1
                if attempts <= failed:
                    u.reg_write(UC_ARM_REG_R0 + 2, 1)
                    u.reg_write(UC_ARM_REG_PC, (pc + 4) | 1)

            hook = u.hook_add(UC_HOOK_CODE, lose, begin=a + 16, end=a + 16)
            for failed in range(4):
                attempts = 0
                self.put(counter, 5)
                self.put(s + 55568, 0)
                u.reg_write(UC_ARM_REG_R0, s)
                self.cx.block(a, a + (112 if failed == 3 else 24))
                check(
                    attempts == min(failed + 1, 3)
                    and self.get(counter) == 5 + int(failed < 3)
                    and self.get(s + 55568) == int(failed == 3),
                    'Incorrect IRQ retry',
                )
            u.hook_del(hook)
        return len(entries) * 4

    def clock(self, u, pc, size, regs):
        self.now += 480
        u.reg_write(UC_ARM_REG_R0 + regs[0], self.now)
        u.reg_write(UC_ARM_REG_R0 + regs[1], 0)
        u.reg_write(UC_ARM_REG_PC, (pc + 4) | 1)

    def put(self, a, *values):
        self.u.mem_write(a, struct.pack(f'<{len(values)}I', *values))

    def get(self, a):
        return struct.unpack('<I', self.u.mem_read(a, 4))[0]

    def scheduling(self, count, latest, stall=0, stop_race=False):
        lab, s, u = self.lab, self.s, self.u
        u.mem_write(s, bytes(self.size))
        ctl = s + lab[47]
        a = ctl + lab[0]
        banks = [(0xD4E00000, 70 * 3459072)]
        slots = 25
        if count == 100:
            slots = 21
            banks.extend((base, 31314432) for base in (0x90000000, 0x96000000, 0x92000000, 0x94000000))
            self.put(ctl + 48 + 120 * 16, *(base for base, size in banks[1:]))
        self.put(ctl, banks[0][0], 0, sum(size for base, size in banks))
        live = {}
        image_size = 5320000 if stall else 5000000
        self.put(a + 40, 1)
        u.mem_write(s + lab[38], bytes([latest]))
        self.put(s + lab[39], 0xE4000000, 1)
        if stall:
            # Hold slot zero on the IPU, with slot one queued for preview
            # although its JPEG reader has finished. MIPU must take one.
            self.put(s + lab[16], 1, 0)
            pending = s + lab[17] + 192 + 4096 - 28
            self.put(pending, (8 << 8) | 1)
        check(
            self.cx.call(self.fn['limited_frames'], (0,)) == count
            and self.cx.call(self.fn['limited_frames'], (104,)) == count
            and self.cx.call(self.fn['limited_frames'], (7,)) == 7,
            'Frame limits',
        )
        issued, written = [], []
        admitted = secondary = 0
        deferred = None
        returned = False
        for step in range(count * 4):
            while admitted < count and admitted - len(issued) < 8:
                slot = admitted % slots
                if self.get(ctl + lab[1] + 4 * slot):
                    slot = next(i for i in range(slots) if not self.get(ctl + lab[1] + 4 * i))
                self.put(ctl + lab[1] + 4 * slot, admitted + 1)
                u.mem_write(s + lab[31] + slot, b'\x02')
                u.mem_write(s + lab[32] + slot * 2, struct.pack('<H', admitted))
                u.mem_write(s + lab[30] + admitted, bytes([slot]))
                admitted += 1
                self.put(a, admitted, admitted)
            if deferred is not None and not returned and not self.get(a + 28) and self.get(a + 8) == self.get(a + 16):
                # Model OEM acknowledgement after outstanding encoders and
                # the active writer quiesce. Resume on the two-slot tail.
                self.put(a + 24, 3)
                returned = True
            self.cx.call(self.fn['pump_ctl'], (s,))
            active = self.get(a + 28)
            check(active and not self.get(a + 36), f'Stalled at {step}: {self.get(a + 36)}')
            for bit, off in zip((1, 2, 4, 32, 16), lab[42:47]):
                if not active & bit:
                    continue
                kind, gen, slot, addr, length, seq = struct.unpack('<6I', u.mem_read(s + off, 24))
                check(kind == bit, 'Wrong command')
                if bit in (2, 16):
                    end = addr + 4 * 3459072
                    check(
                        addr % 512 == 0 and any(base <= addr and end <= base + n for base, n in banks),
                        'JPEG window outside bank',
                    )
                    check(all(end <= p or addr >= p + n for p, n in live.values()), 'Overwrote unclosed file')

                def done(event, index, n=0):
                    self.put(STACK + 0xF0000, n, 1, seq)
                    self.cx.call(self.fn['complete_slot'], (ctl, event, gen, index))
                    check(not self.get(a + 36), f'Completion error {event}: {self.get(a + 36)}')

                if bit == 1:
                    if stop_race and admitted == count and deferred is None:
                        self.put(a + 32, 1)
                        self.cx.call(self.fn['defer_unsubmitted'], (ctl, s + off))
                        check(
                            self.get(a + 24) == 1
                            and not (self.get(a + 28) & 1)
                            and not self.get(a + 36)
                            and self.get(ctl + lab[1] + 4 * slot) == gen + 1
                            and not self.get(ctl + lab[2] + 4 * addr),
                            'Lost a queued RAW at handoff',
                        )
                        deferred = gen
                        continue
                    if stall:
                        check(addr != 0 and not self.get(pending), 'Preview lease collision')
                    expected = set(range(admitted)) - set(issued)
                    check(
                        gen == (max(expected) if latest and issued and not returned else min(expected)), 'Preview order'
                    )
                    issued.append(gen)
                    done(2, addr)
                    done(3, slot)
                elif bit == 4:
                    if step < stall:
                        continue
                    check(seq == len(written) and live.pop(gen) == (addr, length), 'Wrong file ticket')
                    written.append(gen)
                    done(5, 0, length)
                elif bit == 16:
                    done(9, 0, length)
                    live[gen] = addr, length
                elif bit == 32:
                    secondary += 1
                    done(8, slot, image_size + gen)
                elif step % 4 != 1:
                    # Delay some primary completions to exercise the second JPEG engine.
                    done(4, slot, image_size + gen)
                    live[gen] = addr, image_size + gen
            if len(written) == count:
                break
        check(secondary and sorted(written) == list(range(count)) and not self.get(ctl + 16), 'Incomplete drain')
        check(not live, 'Unclosed file')
        if stop_race:
            check(returned and written.count(deferred) == 1, 'Deferred frame not committed exactly once')
        high = self.get(ctl + 20)
        used = self.get(ctl + 48 + 120 * 16 + 16) if count == 100 else 0
        if stall and count == 100:
            check(high > banks[0][1] and used >= 16, 'Did not exercise all reserve banks')
        elif stall:
            check(200000000 < high <= banks[0][1] and not used, 'Unexpected C30 FIFO pressure')
        return dict(
            written=len(written),
            secondary=secondary,
            first=issued[:6],
            latest_picks=self.get(s + lab[29]),
            high=high,
            reserve_frames=used,
            deferred=deferred,
        )

    def prefix_cases(self):
        base = 0xD4E00000
        count = 0
        for n in (600, 5119999, 5300000, 6711180):
            size = (n + 511) & ~511
            end = base + size
            for seq, dst, prev, length, expected in (
                (1, end, base, n, 7340032 - size),
                (4, end, base, n, 3 * 3459072 - 65536 - size),
                (0, end, base, n, 0),
                (2, base, end, n, 0),
                (2, end + 512, base, n, 0),
                (2, end - 512, base, n, 0),
                (2, end + 1, base, n, 0),
                (2, end, base, 0, 0),
            ):
                check(
                    self.cx.call(self.fn['prepared_prefix'], (seq, dst, prev, length)) == expected,
                    'Incorrect JPEG cache overlap',
                )
                count += 1
        return count

    def display(self):
        u, cx, lab, s = self.u, self.cx, self.lab, self.s
        lcd, handle, ctx, y0 = 0x20144000, 0xC1900000, 0xC1940000, 0xEEE5A800
        for page in (lcd, handle, ctx, 0xC236B000):
            cx.map(page, 4096)
        cx.map(y0, 0x1C4000)
        u.mem_write(
            handle + 24,
            struct.pack('<BB9H3I', 1, 0, 5568, 5568, 0, 0, 5568, 3712, 5568, 3712, 0, 0x90000000, 0x92000000, 0),
        )
        plane = 768 * 480
        flips = []

        def latch():
            req = (self.get(lcd + 0x260) >> 8) & 3
            flips.append(req)
            self.put(lcd + 0x260, req * 0x10100)

        def service(u, pc, size, _):
            ret = 0
            if pc == 0x100E9B08:
                desc = self.get(ctx + 0x760)
                y, uv = self.get(desc + 20), self.get(desc + 24)
                u.mem_write(y, b'Z' * plane)
                u.mem_write(uv, b'\x80' * (plane // 2))
                self.put(s + lab[26], 1)
                ret = 1
            elif pc == 0x101F4B18:
                d = u.reg_read(UC_ARM_REG_R0)
                _, _, _, w, h, _, src, dst = struct.unpack('<6H2I', u.mem_read(d, 20))
                check(dst in (y0 + 2 * plane, y0 + 0x12D400 + plane), 'DMA target')
                u.mem_write(dst, bytes(u.mem_read(src, w * h)))
            elif pc == 0x1021994A:
                if failure == 'timeout' and u.reg_read(UC_ARM_REG_R0) == 20:
                    self.put(lcd + 0x260, 1 << 16)
                else:
                    latch()
            u.reg_write(UC_ARM_REG_R0, ret)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        for pc in (0x10204B0C, 0x10204B48, 0x10204B7C, 0x100E9B08, 0x101F4B18, 0x1021994A):
            u.hook_add(UC_HOOK_CODE, service, begin=pc, end=pc)
        reports = {}
        for mode, failure in [(0, ''), (1, ''), (2, ''), (0, 'timeout'), (0, 'ownership'), (0, 'rotation')]:
            flips.clear()
            u.mem_write(s, bytes(self.size))
            u.mem_write(lcd, bytes(4096))
            self.put(lcd + 0x204, 0x01E002D0)
            self.put(lcd + 0x210, y0)
            self.put(lcd + 0x220, y0 + 0x12D400)
            for offset in (0x240, 0x250):
                self.put(lcd + offset, 768)
            self.put(s + lab[17], ctx)
            self.put(s + lab[17] + 96, 80 * 48000)
            self.put(s + lab[17] + 180, 1)
            self.put(s + lab[20], mode)
            for address in (s, s + lab[27], s + lab[28]):
                self.put(address, 1)
            for tag in (1, 2):
                result = cx.call(self.fn['view_sample_yc'], (s, handle, tag, self.now))
                check(result and self.get(lcd + 0x214) == y0 + plane, 'No live view')
                latch()
                check(u.mem_read(y0 + (tag % 2) * plane, 1) == b'Z', 'Rim leaked to clean bank')
                if mode != 2:
                    check(u.mem_read(y0 + 2 * plane, 1) == b'\xff', 'Flash missing')
                    check(u.mem_read(y0 + 2 * plane + 360, 1) == (b'Z' if mode else b'\xff'), 'Rim style')
            check(flips == ([1, 0] if mode == 2 else [2, 1, 2, 0]), 'Wrong vsync order')
            reports[failure or str(mode)] = flips.copy()
            if not failure and mode == 0:
                busy = s + lab[16]
                self.put(busy - 4, 1, 1, 0, 3)
                self.put(s + 110400, handle, handle, handle, handle)
                kick, reuse = self.fn['view_kick_yc'], self.fn['view_reuse_busy']
                cx.call(kick, (s, 1, 6))
                check(cx.call(reuse, (s, 0)) == 1, 'Active IPU source released')
                check(cx.call(reuse, (s, 1)) == 0, 'Unsubmitted preview blocked capture')
                cx.call(kick, (s, 2, 8))
                cx.call(kick, (s, 3, 10))
                cx.call(self.fn['view_worker'], (s, 1))
                check(
                    not self.get(busy) and self.get(s + lab[17] + 16) == 11 and self.get(s + lab[17] + 32) == 4,
                    'Pending preview not coalesced',
                )
                check(self.get(s + lab[17] + 192 + 640) == 4, 'Wrong flash latch count')
                reports['pending_tags'] = [4, 11]
            if failure == 'ownership':
                self.put(lcd + 0x218, 0xEEEE0000)
            if failure == 'rotation':
                self.put(lcd + 0x210, y0 + 0x1C4000)
                self.put(lcd + 0x220, y0 + 0x1C4000 + 0x12D400)
            cx.call(self.fn['view_disarm'], (s,))
            check(not self.get(s + lab[3]) and not self.get(s + lab[4]), 'Display blocked file completion')
            for offset in (0x214, 0x218, 0x224, 0x228):
                check(bool(self.get(lcd + offset)) == (failure in ('timeout', 'ownership')), 'Incorrect bank release')
        return reports
