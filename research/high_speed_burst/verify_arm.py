# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise the installed Thumb hooks, capture state machine and stop fences.

The native exposure calculator, shutter packet builder and TG descriptor builder
run from stock EG. Sensor IRQs, time, pool allocations, launch and the optional
consumer in the long capture cases are synthetic. replay.c tests worker scheduling.
No image DMA, codec, display or physical storage is claimed by these checks.
"""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_LR, UC_ARM_REG_PC

from compile_core import check
from exposure import DRIVE, REQUEST, TG_BUFFER, ExposureReplay, shutter_b
from link_v89 import ACTIVE, CORE, card
from native_runtime import RAM
from telemetry import CAPACITY, MASK, PROOF

STATE, TWOF = RAM, RAM + 104744
IRQ_GATES = ((0x12D34, 86, 0x403), (0x12E16, 87, 0x80), (0x12ED8, 94, 6), (0x12FD0, 96, 0xC0000000))
EXP, LINES, CTL = RAM + 108240, RAM + 110444, RAM + 110456
MODE, SWITCH, RAW = 0xC26636BC, 0xC1F87A74, 0xC3500000
RELEASE, SILENT = 0xC2525574, 0xC2525DBC
T0 = 48_000_000
RAW_COUNT, RAW_LIMIT = 25, 23
LONG_TARGET = 40
FIFO_STOP = (68 - 2 * 5) * 3_459_072  # Pool 16, reserve two hardware windows
TRACE_COUNT, TRACE_OVERFLOW = STATE + 212, STATE + 236


def ticks64(t):
    return t & MASK, t >> 32


class Bench:
    log_bytes = 6088
    proof_capacity = CAPACITY
    fifo_stop = FIFO_STOP

    def __init__(self, eg, drive, pkg, symbols, lines):
        self.stock = ExposureReplay(eg, drive)
        self.cx = self.stock.cx
        self.u = self.cx.u
        self.lines = lines
        # The standalone RAW recorder also uses the H+ guard at 24/25 fps.
        self.guarded = lines == 4898 or any(e.address == 0x10063F90 for e in pkg.edits)
        self.base = base = card.CHECK_BASES[0]
        self.symbols = symbols
        self.cx.map(base, len(pkg.tail))
        self.cx.map(RELEASE, SILENT + 4 - RELEASE)
        self.u.mem_write(base, card.relocate(pkg.tail, pkg.relocs, base - pkg.link_base))
        sites = {0x10114DE2, 0x101401F6, 0x1013B60E}
        for edit in pkg.edits:
            if edit.address in sites:
                check(bytes(self.u.mem_read(edit.address, len(edit.expected))) == edit.expected, 'Hook preimage')
                self.u.mem_write(edit.address, card.relocate(edit.replacement, edit.relocs, base - pkg.link_base))
                sites.remove(edit.address)
        check(not sites, 'Missing exposure hook')
        self.layout = self.get(self.fn('lab_layout'), 18)
        self.offsets = self.get(self.fn('observer_sustain_layout'), 14)
        self.control = STATE + self.offsets[11]
        self.free_slots = self.layout[6] == 24
        if self.free_slots:
            check(self.layout[7] == 6216 and self.control == STATE + 110464, 'Unexpected v97 structure')
        else:
            check(self.layout[6:8] == (20, self.log_bytes) and self.control == CTL, 'Unexpected structure')
        self.put(base + ACTIVE, STATE)

    def fn(self, key):
        return self.base + CORE + self.symbols[key]

    def get(self, address, n=1):
        return struct.unpack(f'<{n}I', self.u.mem_read(address, n * 4))

    def put(self, address, *values):
        self.u.mem_write(address, struct.pack(f'<{len(values)}I', *values))

    def arm(self):
        self.u.mem_write(STATE, bytes(151472))
        self.put(STATE, 1, 0xFFFFFFFF)
        self.put(TWOF, 1, 2)

    def exposure(self, tv, row, flag=0, disabled=False):
        self.put(self.base + ACTIVE, 0 if disabled else STATE)
        self.u.mem_write(REQUEST, bytes(0x130))
        self.put(REQUEST, 5)
        self.put(REQUEST + 0x10, 192, tv)
        check(self.cx.call(0x1013F0E2, (REQUEST,)) == 0, 'Stock exposure calculation')
        a, b, fine = row
        self.u.mem_write(REQUEST + 0x3C, bytes([flag]))
        self.u.reg_write(UC_ARM_REG_R0, 0)
        self.cx.block(0x10114DE2, 0x1013F94A)
        expected = None if disabled or flag else shutter_b(a, b, self.lines)
        adjusted = (self.lines, expected, fine) if expected else row
        actual = tuple(self.get(REQUEST + p)[0] for p in (0xA0, 0xB8, 0xBC))
        check(actual == adjusted, f'Tv={tv} changed exposure incorrectly: {actual}')
        self.stock.sensor_packet(actual[1])
        proof = self.get(EXP, 3)
        check(proof == ((expected, fine, expected) if expected else (0, 0, 0)), f'Shutter proof: {proof}')
        self.u.mem_write(TG_BUFFER, bytes(0x58))
        self.cx.call(0x1013B5EC, (DRIVE + 0x19B0, REQUEST))
        target = self.lines if expected else a if flag else 3964
        for p in (TG_BUFFER, TG_BUFFER + 0x2C):
            cycles, period = struct.unpack('<H18xI', self.u.mem_read(p, 24))
            check((cycles + 1, period + 1) == (490, target), f'Wrong TG period at Tv={tv}')
        if expected:
            check(self.get(LINES + 8 * int(self.free_slots), 2) == (self.lines, a - 2 * b), 'Integration changed')
        return dict(tv=tv, a=a, b=b, fine=fine, adjusted_b=expected, tg_lines=target)

    def guards(self, limit):
        probes = (0, 1, 8, 19, 20, 21, 23, 25, 26, 39, 40, 41, 96, 97, 0xFFFFFFFF)
        if self.lines == 4898 and limit >= 46:
            probes += (43, 44, 45, 46, 47, 48)
        for n in probes:
            check(self.cx.call(self.fn('limited_frames'), (n,)) == min(n or limit, limit), 'Bad shot ceiling')
        # Force the pre-submit race while a previous JPEG and an SD write are active.
        a, raw, yc, unsafe, abort, size = self.layout[:6]
        cmd = RAM + 0x50000
        for corrupt in (False, True):
            self.u.mem_write(CTL, bytes(size))
            self.put(CTL + a, 12, 11, 9, 9, 8, 6, 0, 7, 1, 0, 1)
            self.put(CTL + raw + 36, 10, 11, 12)
            self.put(CTL + yc, 9, 10)
            self.put(cmd, 1, 9, 9, int(not corrupt), 0)
            self.cx.call(self.fn('defer_unsubmitted'), (CTL, cmd))
            check(self.get(CTL + raw + 36, 3) == (10, 11, 12), 'Lost RAW')
            check(self.get(CTL + yc, 2) == (9, 10 if corrupt else 0), 'YC reservation')
            check(self.get(CTL + a + 24, 4) == ((0, 7, 1, 9) if corrupt else (1, 6, 1, 0)), 'Wrong barrier')
        self.arm()
        self.cx.call(self.fn('preview_unconfirmed'), (STATE,))
        check(self.get(STATE + unsafe) == self.get(STATE + abort) == (1,), 'IPU timeout did not quarantine')

    def phase(self, i):
        return (i * self.lines * 980 + 1) // 3

    def next_generation(self):
        return self.frame + 1

    def retire_raw(self):
        """Stub one consumer, independent of the target's capture and stop code."""
        # The first DMA END was observed with edge 1. Let the target's next
        # ctl_sync_ready() publish the simulated A copy and subsequent frames.
        if self.frame == 2:
            self.put(TWOF + 164, 1)  # a_copy_ready
        if self.frame == 26:
            self.put(TRACE_COUNT, 768)  # Full optional trace must not block capture.
        # Keep the original 40-frame regression at one retirement per two
        # edges. For longer C30 tests use a synthetic foreground MIPU clock
        # near R06 batches 025 and 027. Pay for startup and the inter-job
        # gaps. Only retire before an IRQ if its completion is already due.
        if self.target > LONG_TARGET:
            due = (142_000 + self.retired * 58_500) * 48
            ready = self.phase(self.frame) >= due
        else:
            ready = self.frame >= 4 and self.frame % 2 == 0
        if not ready or self.retired >= self.retire_budget:
            return
        a, raw = self.layout[:2]
        admitted, visible, m, r = self.get(CTL + a, 4)
        check(admitted == self.frame and self.retired == r == m < visible, 'RAW retirement before visibility')
        owner = CTL + raw + 4 * (r % RAW_COUNT)
        check(self.get(owner) == (r + 1,), 'Wrong RAW generation at retirement')
        self.put(owner, 0)
        self.retired += 1
        # Synthetic M/J/SD completions keep no downstream backlog. The
        # capture code still owns admission, visibility and backpressure.
        self.put(CTL + a + 8, *([self.retired] * 4))

    def install_stubs(self, pkg):
        for addr, n in [(MODE, 4), (SWITCH, 16), (RAW, 0x10000), (0xC2351734, 0x400)]:
            self.cx.map(addr, n)

        def service(addr, function):
            def invoke(u, *_):
                rc = function()
                u.reg_write(UC_ARM_REG_R0, rc or 0)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

            self.u.hook_add(UC_HOOK_CODE, invoke, begin=addr, end=addr)

        def allocate():
            self.handles += 1
            return RAW + 0x100 * self.handles

        def launch():
            leaf = self.u.reg_read(UC_ARM_REG_R0)
            handle = self.get(leaf + 12)[0]
            # Slot 0 uses the separately allocated A copy, never OEM A.
            gen = self.next_generation()
            slot = gen % RAW_COUNT
            if self.free_slots:
                slot = self.u.mem_read(STATE + self.symbols['gen_slot'] + gen, 1)[0]
                check(slot < RAW_COUNT, 'Invalid free slot')
            check(handle == RAW + (slot or RAW_COUNT) * 0x100, 'Unexpected slot')
            a, raw = self.layout[:2]
            admitted, _, _, retired = self.get(self.control + a, 4)
            check(
                admitted == gen and 0 <= gen - retired < self.symbols.get('raw_limit', RAW_LIMIT),
                'Launch past RAW pressure limit',
            )
            check(self.get(self.control + raw + 4 * slot) == (0,), 'Launch into occupied RAW slot')
            backing = self.get(handle + 0x34)[0]
            self.put(TWOF + self.offsets[0], backing + (64 if self.fault == 'bank' else 0))
            return 1

        def sleep():
            check(self.frame + 1 < self.target, 'No progress waiting for simulated IRQ')
            self.frame += 1
            if self.retire_budget:
                self.retire_raw()
            if self.fifo_used is not None and self.frame == self.target - 2:
                # Inject only q.used before deciding whether to queue the
                # final RAW. The worker/FIFO owner is tested by replay.c.
                self.put(CTL + 16, self.fifo_used)
            self.inject(self.frame)
            if self.frame == self.release_at:
                self.put(SWITCH, 0)

        service(0x100CC63C, lambda: 157 - self.handles * 6)
        service(0x10141CDE, allocate)
        service(0x100B4332, launch)
        service(0x1021994A, sleep)
        service(0x10199CDC, lambda: 0)  # Task posting succeeds, workers are not run.

        # MRRC p15,0,Rt,Rt2,c14 reads a 64-bit counter. Hook just those instructions.
        def read_clock(u, pc, size, regs):
            lo, hi = regs
            u.reg_write(UC_ARM_REG_R0 + lo, self.now & 0xFFFFFFFF)
            u.reg_write(UC_ARM_REG_R0 + hi, self.now >> 32)
            u.reg_write(UC_ARM_REG_PC, (pc + 4) | 1)

        for p in range(self.symbols.get('burst_start', CORE), CORE + self.symbols['lab_layout'], 2):
            x, y, z, w = pkg.tail[p : p + 4]
            if x >> 4 == 5 and y == 0xEC and z == 14 and w & 15 == 15:
                pc = self.base + p
                self.u.hook_add(UC_HOOK_CODE, read_clock, (w >> 4, x & 15), begin=pc, end=pc)

    def check_irq_gates(self):
        # Execute the original assembly from its session test to the epilogue.
        # Feed only the captured register inputs and simulated hardware time.
        for offset, _, _ in IRQ_GATES:
            pc = self.base + offset + 0x2E
            check(self.u.mem_read(pc, 4) == bytes.fromhex('53ec0e2f'), 'Unexpected IRQ timer instruction')

            def timer(u, address, size, data):
                u.reg_write(UC_ARM_REG_R0 + 2, T0)
                u.reg_write(UC_ARM_REG_R0 + 3, 0)
                u.reg_write(UC_ARM_REG_PC, (address + 4) | 1)

            self.u.hook_add(UC_HOOK_CODE, timer, begin=pc, end=pc)
        for session, switch in ((0, 0), (1, 0), (0, 0xC0000000)):
            self.arm()
            self.put(STATE + 24, session)
            self.put(SWITCH, switch)
            for index, (offset, tag, raw) in enumerate(IRQ_GATES):
                self.u.reg_write(UC_ARM_REG_R0, STATE)
                self.u.reg_write(UC_ARM_REG_R4, raw)
                self.u.reg_write(UC_ARM_REG_R5, 0)
                self.cx.block(self.base + offset, self.base + offset + 0x86)
                if session or switch:
                    ring = 55588 if index < 2 else 80164
                    event = self.get(STATE + ring + (index % 2) * 24, 6)
                    check(event[0] & 0xFFFF == tag and event[1:] == (index % 2, T0, 0, raw, 0), 'IRQ ring data')
            count = 2 if session or switch else 0
            check(self.get(STATE + 55556, 4) == (count, count, 0, 0), 'IRQ gate mismatch')

    def inject(self, i):
        edge = self.origin + self.phase(i)
        delay = 80 * 48 if i == self.fault_index and self.fault in ('late', 'drift') else 0
        irq = edge + 1300 * 48
        self.now = irq + 200
        self.put(STATE + 55556, 2 * i + 2, i)
        self.put(
            STATE + 55588 + (i % 512) * 48,
            86,
            2 * i,
            *ticks64(edge + delay - 90 * 48),
            0x403,
            0,
            87,
            2 * i + 1,
            *ticks64(edge + delay),
            0x80,
            0,
        )
        if i:
            end = self.origin + self.phase(i - 1) + 26785 * 48
            if i == self.fault_index + 1 and self.fault == 'drift':
                end += 21 * 48
            self.put(STATE + 80164 + ((i - 1) % 1024) * 24, 94, i - 1, *ticks64(end), 6, 0)
        self.put(TWOF + 12, i + 1)
        self.put(TWOF + 24, *ticks64(irq))

    def check_long_capture(self, n):
        a, raw, yc = self.layout[:3]
        check(self.get(CTL + a, 2) == (n, n), 'Incomplete RAW visibility')
        check(self.retired == self.retire_budget, 'Retirement schedule incomplete')
        owners = [0] * RAW_COUNT
        for i in range(self.retired, n):
            owners[i % RAW_COUNT] = i + 1
        check(self.get(CTL + raw, RAW_COUNT) == tuple(owners), 'Wrong RAW owners after wrap')
        check(self.get(CTL + yc + 8) == (n - self.retired,), 'Wrong peak RAW pressure')
        check(self.get(TRACE_COUNT) == (768,) and self.get(TRACE_OVERFLOW)[0] > 0, 'Trace did not saturate')
        # The legacy mask saturates at 25 and the detailed log at 26.
        # The compact proof must still retain every edge and DMA END.
        log, queued = self.layout[11], self.layout[14]
        check(self.get(TWOF + queued + 20) == ((1 << RAW_COUNT) - 1,), 'Unexpected END mask')
        first = STATE + log + PROOF + 32
        edges, ends = self.capture_timestamps(first, n)
        check(edges[0] > edges[-1], 'Timer low word did not wrap')
        for i in range(n):
            due = self.origin + self.phase(i)
            delay = 80 * 48 if self.fault == 'late' and i == self.fault_index else 0
            check(edges[i] == (due + delay) & MASK, f'Bad edge {i} after RAW reuse')
            check(ends[i] == (due + 26785 * 48) & MASK, f'Bad DMA END {i} after RAW reuse')

    def capture_timestamps(self, first, n):
        return self.get(first, n), self.get(first + self.proof_capacity * 4, n)

    def capture(self, tv_row, limit, fault='', release_at=0, *, retire_budget=0, target=LONG_TARGET, fifo_used=None):
        self.arm()
        self.frame = self.handles = 0
        self.retired, self.retire_budget = 0, retire_budget
        self.target = target if retire_budget else limit
        self.fifo_used = fifo_used
        extended = bool(retire_budget and self.target > LONG_TARGET)
        # Wrap the timer's low word 1 ms after the first reused slot's
        # TG edge, before its IRQ96 at 1.3 ms.
        self.origin = (1 << 32) - self.phase(RAW_COUNT) - 48000 if retire_budget else T0
        self.fault_index = 34 if retire_budget else 2
        if extended:
            self.fault_index = self.target - 3
        self.now = self.origin - 500000
        self.fault, self.release_at = fault, release_at
        main, sd, ticket, log, native, witness, queued, done = self.layout[8:16]
        self.put(STATE + main, 1, 1)
        self.put(STATE + sd, 1)
        self.put(STATE + ticket, 1)
        # Physical standby clears max_frames. Exercise its default as well
        # as explicit overrides and the invalid high value in short tests.
        requested = self.target if retire_budget else MASK
        if extended and fault == 'early_h_plus' and self.target == limit:
            requested = 0
        self.put(STATE + self.offsets[9], requested)
        self.put(TWOF, 0, 1)
        self.put(MODE, 1)
        usb = fault == 'usb'
        self.put(SWITCH, 0 if usb else 0xC0000000)
        self.put(STATE + self.offsets[7], int(usb), int(usb))
        image = RAW + 0x4000
        self.put(image, 1)
        self.put(image + 0x3A4, RAW + 0x5000)
        for i in range(26):
            h = RAW + i * 0x100
            self.put(h + 4, 1)
            self.put(h + 0x24, 2 | (8400 << 16), 5600 | (3728 << 16))
            self.put(h + 0x34, 0x8A600000 + i * 31_343_616)
        if self.guarded:
            # Replay the measured DPC backing values in S, CL and H+.
            # Neither an incompatible release mode nor a non-button
            # request may use up the one-shot ticket or a RAW buffer.
            blocked = [(1, 2, 0, 0xC0000200), (1, 0, 1, 0x80000200), (0, 0, 0, 0xC0000200)]
            if not usb:
                blocked.extend([(1, 2, 1, 0x200), (1, 1, 1, 0xC0000200), (0, 0, 1, 0x200)])
            for drive, speed, silent, buttons in blocked:
                self.put(RELEASE, drive, speed)
                self.put(SILENT, silent)
                self.put(SWITCH, 0 if usb else buttons)
                self.cx.call(self.fn('twof_on_alloc_a'), (STATE, image, RAW))
                check(self.get(STATE + ticket) == (1,) and not self.handles, 'Rejected request consumed ticket')
                check(self.get(TWOF, 2) == (0, 1), 'Rejected request changed capture state')
            high = usb or extended or fault in ('h_plus', 'early_h_plus')
            self.put(RELEASE, int(high), 2 if high else 0)
            self.put(SILENT, 1)
            self.put(SWITCH, 0 if usb else 0x80000200 if fault in ('early_alloc', 'early_h_plus') else 0xC0000200)
        if fault == 'pre':
            self.prepare_pre_capture()
        self.cx.call(self.fn('twof_on_alloc_a'), (STATE, image, RAW))
        if fault in ('early_alloc', 'early_h_plus'):
            self.put(SWITCH, 0xC0000200)
        check(self.get(STATE + 24) == (int(usb or self.free_slots),), 'IRQ session mismatch')
        check(self.get(TWOF, 2) == (1, 2) and self.handles == 25, 'RAW ring allocation')
        check(self.get(TWOF + queued + 16) == (self.target,), 'Target not bounded')
        self.exposure(1920, tv_row)
        self.put(TWOF + 184, *ticks64(self.origin - 100000))
        self.put(TWOF + self.offsets[0], 0x8A600000)
        self.put(TWOF + self.offsets[1], 1, 490, 490, self.lines, self.lines, 3)
        self.put(TWOF + self.offsets[4], 0x11022, 0x11122, 3)
        self.inject(0)
        # Searching the IRQ history per edge scales quadratically until wrap.
        self.cx.call(self.fn('twof_run_burst'), (STATE, 0), limit=max(3_000_000, self.target**2 * 240))
        n = self.get(TWOF + queued + 4)[0]
        diag = STATE + log + 2636
        if fault == 'pre':
            return self.finish_pre_capture(n, diag, native, done)
        if fault in ('bank', 'drift'):
            reason = self.get(diag + 8)[0]
            check(reason == (45 if fault == 'bank' else 67), f'Wrong fault result: {reason}')
            check(n == (1 if fault == 'bank' else self.fault_index + 1), 'Wrong failure boundary')
            if retire_budget and fault == 'drift':
                check(self.get(self.control + self.layout[0] + 4) == (n - 1,), 'Published RAW after bad DMA END')
            return dict(rejected=reason, notified=n)
        expected = (
            release_at + 1 if release_at else min(self.symbols.get('raw_limit', RAW_LIMIT) + retire_budget, self.target)
        )
        if fifo_used is not None and fifo_used >= self.fifo_stop:
            expected = self.target - 1
        check(n == expected, f'Unexpected count: {n}, {self.get(diag, 5)}')
        stop = self.get(self.control + self.layout[0] + 32)[0]
        # Reaching the target simply exits the loop. Only release or pressure
        # sets ctl.stop before finish_native normalizes a zero stop to 1.
        pressure = not release_at and n < self.target
        check(stop == (2 if pressure else int(bool(release_at))), f'Acquisition stop {stop} for {n} frames')
        # Inject OEM stop policy, end and ACK after the last bank.
        edge = self.origin + self.phase(n - 1)
        end = edge + 26785 * 48
        ack = edge + (self.phase(1) - 960 if fault == 'ack' else 26951 * 48)
        self.now = ack + 32
        self.put(TWOF + 216, n - 1)
        self.put(STATE + native, *ticks64(edge + 96000), *ticks64(end + 50), *ticks64(end + 100), 1, n, 0x100B3EA7, 1)
        self.put(STATE + 55560, n + 1)
        self.put(STATE + 80164 + ((n - 1) % 1024) * 24, 94, n - 1, *ticks64(end), 6, 0)
        self.put(STATE + 80164 + (n % 1024) * 24, 94, n, *ticks64(ack), 8, 0)
        self.cx.call(self.fn('after_tg_off'), (STATE, 0))
        self.cx.call(self.fn('finish_native'), (STATE, 0))
        good = self.get(STATE + log + PROOF + 8)[0]
        check(self.get(STATE + done) == (1,) and good == int(fault != 'ack'), f'Stop proof: {self.get(diag, 5)}')
        if fault == 'ack':
            check(self.get(diag + 8) == (63,), 'Accepted deadline ACK')
            if retire_budget:
                check(self.get(self.control + self.layout[0] + 4) == (n - 1,), 'Published RAW after bad stop ACK')
        if fault == 'late':
            check(self.get(STATE + witness, 4) == (0, 1, 1, 0), 'Late frame not independently confirmed')
        # fail(E_G0) changes stop to 1 even if the acquisition had stopped under pressure.
        final_stop, error = self.get(self.control + self.layout[0] + 32, 2)
        check(final_stop == (2 if pressure and fault != 'ack' else 1), 'Final stop mismatch')
        check(error == (3 if fault == 'ack' else 0), 'Unexpected final G0 controller state')
        result = dict(notified=n, g0_ok=bool(good), capture_stop=stop, error_reason=self.get(diag + 8)[0])
        if retire_budget and good:
            self.check_long_capture(n)
            result.update(synthetic_retired=self.retired, pending_raw=n - self.retired, verified_edge_end_pairs=n)
        if fifo_used is not None:
            result['synthetic_fifo_used'] = fifo_used
        return result


def verify(eg, drive, pkg, symbols, lines, limit, rows, *, bench_type=Bench):
    b = bench_type(eg, drive, pkg, symbols, lines)
    cases = []
    for tv, row in rows.items():
        b.arm()
        cases.append(b.exposure(tv, row))
    for flag, disabled in ((1, False), (0, True)):
        b.arm()
        b.exposure(1920, rows[1920], flag, disabled)
    b.guards(limit)
    b.install_stubs(pkg)
    b.check_irq_gates()
    captures = {
        kind or 'held': b.capture(rows[1920], limit, kind, 6 if kind == 'release' else 0)
        for kind in ('', 'release', 'bank', 'late', 'drift', 'ack', 'usb')
    }
    if limit >= LONG_TARGET:
        # At 16 retirements the stream stops at 39. Exactly 17 allow 40.
        # Inject timing faults after the 26 detailed records have run out.
        for name, fault, budget in (
            ('wrap_pressure', 'usb', 16),
            ('wrap_boundary', 'usb', 17),
            ('wrap_held', 'usb', 18),
            ('wrap_late', 'late', 18),
            ('wrap_drift', 'drift', 18),
            ('wrap_ack', 'ack', 18),
        ):
            captures[name] = b.capture(rows[1920], limit, fault, retire_budget=budget)
    if b.guarded:
        captures['half_press_at_alloc'] = b.capture(rows[1920], limit, 'early_alloc', retire_budget=18)
        captures['usb_h_plus'] = b.capture(rows[1920], limit, 'usb', retire_budget=18)
        captures['physical_h_plus'] = b.capture(rows[1920], limit, 'h_plus', retire_budget=18)
        captures['early_h_plus'] = b.capture(rows[1920], limit, 'early_h_plus', retire_budget=18)
    if lines == 4898 and limit >= 46:
        for target in (44, 46):
            # An additional capture is legal only with fewer than 23 RAW
            # still owned before launch. Test either side and the exact cap.
            needed = target - RAW_LIMIT
            for case, fault, budget in (
                ('pressure', 'h_plus', needed - 1),
                ('boundary', 'usb', needed),
                ('held', 'h_plus', needed + 1),
                ('early_alloc', 'early_h_plus', needed + 1),
                ('late', 'late', needed + 1),
                ('drift', 'drift', needed + 1),
                ('ack', 'ack', needed + 1),
            ):
                captures[f'c30_{target}_{case}'] = b.capture(
                    rows[1920], limit, fault, retire_budget=budget, target=target
                )
        captures['c30_46_release'] = b.capture(rows[1920], limit, 'h_plus', 43, retire_budget=22, target=46)
        for name, used in (('room', b.fifo_stop - 512), ('stop', b.fifo_stop)):
            captures[f'c30_46_fifo_{name}'] = b.capture(
                rows[1920], limit, 'h_plus', retire_budget=23, target=46, fifo_used=used
            )
    return dict(
        exposure=cases,
        fallback_cases=2,
        capture=captures,
        guards=['shot_cap', 'handoff', 'bad_YC', 'IPU_abort', 'IRQ_gates'],
    )
