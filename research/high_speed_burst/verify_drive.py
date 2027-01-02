# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the Z30 C 1.20 release controller with the installed C30 limit hook.

The native dispatch and completion functions generate both counters from zero.
The fixture supplies the H+ settings, a successful shot notification, external
services and the C30 ownership latch. It cannot establish when the real button,
exposure and C30 allocation events occur relative to one another.
"""

import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from compile_core import check
from drive_guard import SIZE, STATS
from link_v89 import ACTIVE, CORE, ROOT, card

sys.path.insert(0, str(ROOT / 'tools'))
from native_runtime import Context, RAM, STACK

SITE = 0x10063F90
BEGIN, COMPLETE, RELEASE = 0x10063DB6, 0x100657D6, 0x1006551A
NOTIFY, GET_SETTING = 0x100660F2, 0x101993DE
DRIVE, AUX, BUTTONS = 0xC23A63C0, 0xC18A74D4, 0xC1F87A74
STATE, ARG = RAM + 0x450, RAM + 0x30000
SPEED, MODE, SILENT = 0xC2525578, 0xC2525574, 0xC2525DBC
DISPATCHED, COMPLETED, LIMIT = DRIVE + 0x34, DRIVE + 0x38, DRIVE + 0x3C
HELD_LR, RELEASED_LR = 0x10064027, 0x10064063

# Leave the release state changes, counter updates, limit calculation and
# decision branches in the EG image. Only replace outside dependencies.
SERVICES = {
    0x100617A2: 0,
    0x100617BA: 0,  # AF scheduling
    0x10062A08: 0,
    0x10062B30: 1,  # no inhibition, capture permitted
    0x10062A6A: 0,
    0x10062BCA: 0,
    0x10062C00: 0,
    0x10060B02: 0,
    0x10063980: 0,  # secondary AF transition
    0x10196452: 0,
    0x1019789A: 0,
    0x10192B66: 0,
    0x10192ABC: 0,
    0x10192AE0: 0,
    0x101D8300: 0,  # timestamp
}


class Drive:
    def __init__(self, stock, pkg, symbols, base, install=True):
        cx = self.cx = Context(stock, stock)
        u = self.u = cx.u
        self.active = base + ACTIVE
        self.stats = base + symbols.get('guard_offset', len(pkg.tail) - SIZE) + STATS
        delta = base - pkg.link_base
        cx.map(base, len(pkg.tail))
        u.mem_write(base, card.relocate(pkg.tail, pkg.relocs, delta))
        if install:
            (edit,) = [e for e in pkg.edits if e.address == SITE]
            check(edit.expected == bytes.fromhex('d1e90e239a42fad2'), 'Unexpected drive hook span')
            check(bytes(u.mem_read(SITE, 8)) == edit.expected, 'Drive comparison preimage')
            u.mem_write(SITE, card.relocate(edit.replacement, edit.relocs, delta))
        lab = struct.unpack('<18I', u.mem_read(base + CORE + symbols['lab_layout'], 72))
        abi = struct.unpack('<14I', u.mem_read(base + CORE + symbols['observer_sustain_layout'], 56))
        self.size = self.get(base + CORE + symbols['observer_state_bytes'])
        self.fields = dict(
            phase=STATE,
            ticket=STATE + lab[10],
            candidate=STATE + 104744 + 152,
            new_photo=STATE + lab[3] + 32,
            shutter=STATE + abi[7],
        )
        check((self.size, lab[10], abi[7]) in ((151472, 108428, 112752), (153888, 108428, 113528)), 'Drive ABI')
        cx.map(DRIVE, 0x100)
        cx.map(BUTTONS, 4)
        cx.map(MODE, SILENT - MODE + 4)
        for address in (*SERVICES, GET_SETTING, NOTIFY, SITE):
            u.hook_add(UC_HOOK_CODE, self.observe, begin=address, end=address)
        for address, size in (
            (BUTTONS, 4),
            (DRIVE + 8, 4),
            (MODE, 8),
            (SILENT, 4),
            (0xC2501960, 4),
            (0xC25345B4, 4),
            (0xC2538408, 4),
        ):
            cx.map(address, size)
            u.hook_add(UC_HOOK_MEM_WRITE, self.forbidden, begin=address, end=address + size - 1)

    def forbidden(self, u, kind, address, *_):
        raise ValueError(f'Drive guard wrote a switch or global setting at {address:#x}')

    def get(self, address):
        return struct.unpack('<I', self.u.mem_read(address, 4))[0]

    def put(self, address, value):
        self.u.mem_write(address, struct.pack('<I', value))

    def snapshot(self):
        return [self.u.mem_read(DRIVE + 0x12, 1)[0], self.get(DISPATCHED), self.get(COMPLETED), self.get(LIMIT)]

    def counters(self):
        return struct.unpack('<5I', self.u.mem_read(self.stats, 20))

    def observe(self, u, pc, *_):
        lr = u.reg_read(UC_ARM_REG_LR)
        r0, r1 = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        if pc == SITE:
            self.comparisons.append((lr, r1, self.snapshot()))
            return  # Execute the actual relocated edit or untouched native code.
        if pc == GET_SETTING:
            result = {0x18A6: self.maximum, 0x1123: 200, 0x1D4C: 0}[r0]
        elif pc == NOTIFY:
            if r0 == 0xB0:
                self.dispatches.append((self.get(r1 + 0x18), self.get(r1 + 0x1C)))
            elif r0 == 0xB3:
                self.ends.append((self.get(r1), u.mem_read(r1 + 5, 1)[0]))
            self.events.append(r0)
            result = 0
        else:
            result = SERVICES[pc]
        u.reg_write(UC_ARM_REG_R0, result)
        u.reg_write(UC_ARM_REG_PC, lr)

    def reset(self, maximum=200):
        self.maximum = maximum
        self.dispatches, self.ends, self.events, self.comparisons = [], [], [], []
        self.u.mem_write(STATE, bytes(self.size))
        self.u.mem_write(DRIVE, bytes(0x100))
        self.u.mem_write(AUX, bytes(0x40))
        self.put(DRIVE, 1)
        self.u.mem_write(DRIVE + 0x22, bytes((1, 1)))  # active and selected continuous release
        self.put(MODE, 1)
        self.put(SPEED, 2)
        self.put(SILENT, 1)
        self.put(self.active, 0)
        self.put(ARG, 0)

    def begin(self):
        self.put(BUTTONS, 0xC0000200)
        self.put(DRIVE + 8, 1)
        self.cx.call(BEGIN, (0, 0), limit=4000)
        check(self.snapshot() == [3, 1, 0, self.maximum], 'First native dispatch or limit incorrect')
        check(self.dispatches[-1] == (1, self.maximum), 'Incorrect first B0 request')

    def claim(self, **overrides):
        values = dict(phase=1, ticket=2, candidate=1, new_photo=0, shutter=0)
        for key, value in (values | overrides).items():
            self.put(self.fields[key], value)
        self.put(self.active, STATE)

    def complete(self, success=1):
        self.cx.call(COMPLETE, (success, 0), limit=6000)

    def release(self):
        self.put(BUTTONS, 0x200)
        self.put(DRIVE + 8, 0)
        self.cx.call(RELEASE, (ARG,), limit=4000)

    def result(self):
        return (self.snapshot(), self.dispatches.copy(), self.ends.copy(), self.events.copy())

    def direct(self, *, lr=HELD_LR, pointer=DRIVE, state=3, sent=1, done=1, limit=200, remaining=199):
        """Exercise out-of-sequence operands directly at the eight displaced bytes."""
        self.reset()
        self.claim()
        u = self.u
        u.mem_write(pointer + 0x12, bytes([state]))
        u.mem_write(pointer + 0x34, struct.pack('<4I', sent, done, limit, remaining))
        before = bytes(u.mem_read(pointer, 0x80))
        sp = STACK + 0xF0000
        u.reg_write(UC_ARM_REG_SP, sp)
        u.reg_write(UC_ARM_REG_LR, lr)
        registers = (1, pointer, 0, 0, *range(100, 108))
        for i, value in enumerate(registers):
            u.reg_write(UC_ARM_REG_R0 + i, value)
        # The same caller was previously executed with Context's stop address.
        # Translate it afresh so that emu_start can stop at LR this time.
        u.ctl_flush_tb()
        u.emu_start(SITE | 1, lr & ~1, count=300)
        check(u.reg_read(UC_ARM_REG_PC) == lr & ~1 and u.reg_read(UC_ARM_REG_LR) == lr, 'Incorrect drive return')
        check(u.reg_read(UC_ARM_REG_SP) == sp, 'Drive hook changed SP')
        expected = (int(done >= limit or remaining == 0), pointer if done >= limit else remaining, done, limit)
        actual = tuple(u.reg_read(UC_ARM_REG_R0 + i) for i in range(12))
        check(actual == (*expected, *registers[4:]), 'Pass-through changed comparison outputs')
        check(u.mem_read(pointer, 0x80) == before, 'Out-of-sequence guard modified the release controller')


def _run(bench):
    bench.reset()
    bench.begin()
    bench.complete()
    stock_repeat = bench.result()
    check(stock_repeat[:2] == ([3, 2, 1, 200], [(1, 200), (2, 200)]), 'Unowned H+ did not continue')
    check(bench.comparisons == [(HELD_LR, DRIVE, [3, 1, 1, 200])], 'Unexpected H+ comparison path')
    bench.reset(1)
    bench.begin()
    bench.complete()
    stock_one = bench.result()
    check(stock_one[0] == [5, 1, 1, 1] and stock_one[2] == [(1, 0)], 'Native limit did not end H+')
    bench.release()
    check(bench.snapshot() == [0, 0, 0, 1], 'Native release did not clear shot counts')
    return stock_repeat, stock_one, bench.events.copy()


def _check_guard(bench, reference):
    repeat, one, end_events = reference
    check(bench.counters() == (0,) * 5, 'Unowned native releases touched guard statistics')
    bench.reset()
    bench.begin()
    bench.claim()
    bench.complete()
    held = bench.snapshot()
    check(bench.comparisons == [(HELD_LR, DRIVE, [3, 1, 1, 200])], 'Wrong comparison operands')
    check(held == one[0] and bench.dispatches == [(1, 200)], 'Owned H+ repeated or altered first request')
    check(bench.ends == one[2] and bench.events == one[3], 'Wrong end-of-burst notification')
    hits = bench.counters()
    check(hits == (1, 1, 1, 1, 200), 'Unexpected held-release guard statistics')
    bench.release()
    released = bench.snapshot()
    check(released == [0, 0, 0, 1] and bench.events == end_events, 'Release failed to return to idle')
    bench.put(bench.active, 0)
    bench.begin()  # No reset of the native block. Its own startup must replace the cap.
    bench.complete()
    second = bench.snapshot()
    check(second == repeat[0] and bench.dispatches[1:] == repeat[1], 'Limit leaked into next H+ press')

    cases = {
        'inactive': {},
        'unclaimed': {'ticket': 1},
        'not_recording': {'phase': 2},
        'no_candidate': {'candidate': 0},
        'new_photo': {'new_photo': 1},
        'usb': {'shutter': 1},
        'single_setting': {},
        'cl_setting': {},
        'not_silent': {},
    }
    switches = {'single_setting': (MODE, 0), 'cl_setting': (SPEED, 0), 'not_silent': (SILENT, 0)}
    for case, changes in cases.items():
        bench.reset()
        bench.begin()
        bench.claim(**changes)
        if case == 'inactive':
            bench.put(bench.active, 0)
        if case in switches:
            bench.put(*switches[case])
        bench.complete()
        check(bench.result() == repeat, f'Unexpected cap in {case}')
    bench.reset()
    bench.begin()
    bench.claim()
    bench.release()
    bench.complete()
    check(bench.comparisons == [(RELEASED_LR, DRIVE, [4, 1, 1, 1])], 'Early release used wrong path')
    check(bench.snapshot()[:3] == [0, 0, 0] and len(bench.dispatches) == 1, 'Early release retriggered')
    check(bench.counters() == hits, 'Pass-through counted as a claimed release')
    invalid = dict(
        other_caller=dict(lr=RELEASED_LR),
        other_object=dict(pointer=ARG + 0x100),
        released=dict(state=4),
        pending=dict(done=0),
        queued=dict(sent=2),
        second=dict(sent=2, done=2),
        limit_one=dict(limit=1),
        zero_limit=dict(limit=0),
        exhausted=dict(sent=2, remaining=0),
    )
    for kwargs in invalid.values():
        bench.direct(**kwargs)
    check(bench.counters()[1] == 1, 'Invalid comparison shortened a second group')
    return dict(
        held=held,
        released=released,
        next_press=second,
        passthrough=list(cases),
        early_release=True,
        raw_passthrough=list(invalid),
        guard_stats=hits,
    )


def verify(stock, pkg, symbols):
    """Return a JSON-ready offline report or raise on any unexpected state transition."""
    reference = _run(Drive(stock, pkg, symbols, card.CHECK_BASES[0], install=False))
    reports = {}
    for base in card.CHECK_BASES:
        bench = Drive(stock, pkg, symbols, base)
        check(_run(bench) == reference, 'Installed hook changed unowned native behavior')
        reports[hex(base)] = _check_guard(bench, reference)
    return dict(
        site=hex(SITE),
        fields=['state', 'dispatched', 'completed', 'limit'],
        stock_repeat=reference[0][0],
        native_limit_one=reference[1][0],
        relocated=reports,
        synthetic=['button timing', 'settings', 'C30 claim', 'external services', 'shot completion'],
    )
