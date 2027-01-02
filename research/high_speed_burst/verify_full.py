# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Full-preset ARM replay with v97's free-slot ABI and synthetic peripherals."""

import struct

import boost_core
import burst_icons
import exposure
import link_v89 as v
import verify_arm as arm
import verify_drive
import verify_finder
import verify_selector
from compile_core import check
from verify_dual import Bench
from verify_pipeline import Pipeline
from z30_extensions.features.menu import images


def symbols_for(folder, layout, mode, name):
    start = layout['offsets'][name]
    _, raw = v.read_core(folder / name)
    symbols = {k: s + start - v.CORE for k, s in raw.items()}
    lab = layout['lab']
    symbols.update(
        burst_ctl=layout['control'],
        burst_mode=mode,
        burst_start=start,
        raw_limit=19 if name == 'C20' else 25,
        gen_slot=lab[30],
        guard_offset=layout['guard'],
        evf_valid_offset=lab[22],
        lab=lab,
    )
    return symbols


class Capture(Bench):
    proof_capacity = 104

    def arm(self):
        super().arm()
        self.lab = self.symbols['lab']
        self.u.mem_write(arm.STATE + 151472, bytes(153888 - 151472))
        self.put(arm.STATE + self.lab[19], 1)
        self.retired_set = set()

    def retire_raw(self):
        # Simulate the consumer independently. Alternate between newest and
        # oldest READY generations so slot != generation % 25 after reuse.
        if self.frame == 2:
            self.put(arm.TWOF + 164, 1)
        if self.frame == 26:
            self.put(arm.TRACE_COUNT, 768)
        first, cadence = getattr(self, 'retirement_us', (142000, 58500))
        if self.retired >= self.retire_budget or self.phase(self.frame) < (first + self.retired * cadence) * 48:
            return
        a, raw = self.layout[:2]
        admitted, visible, m, r = self.get(self.control + a, 4)
        check(admitted == self.frame and self.retired == r == m < visible, 'Consumer ahead of capture')
        states = arm.STATE + self.lab[31]
        ready = [
            (g - 1, k)
            for k, g in enumerate(self.get(self.control + raw, 25))
            if g and self.u.mem_read(states + k, 1)[0] == 2
        ]
        gen, slot = (max if r % 3 else min)(ready)
        check(gen not in self.retired_set, 'RAW retired twice')
        self.retired_set.add(gen)
        self.put(self.control + raw + 4 * slot, 0)
        self.u.mem_write(states + slot, bytes(1))
        self.retired += 1
        self.put(self.control + a + 8, *([self.retired] * 4))

    def check_long_capture(self, count):
        check(self.get(self.control + self.layout[0], 2) == (count, count), 'Incomplete visibility')
        check(self.retired == self.retire_budget, 'Missing retirement')
        slots = self.u.mem_read(arm.STATE + self.lab[30], count)
        check(max(slots) < min(25, self.symbols['raw_limit'] + 2), 'Invalid sensor slot')
        owners = self.get(self.control + self.layout[1], 25)
        remaining = set(range(count)) - self.retired_set
        check({x - 1 for x in owners if x} == remaining, 'Missing generation')
        check(all(owners[slots[i]] == i + 1 for i in remaining), 'Wrong live slot')
        if count >= 40:
            check(any(k != i % 25 for i, k in enumerate(slots)), 'Free-slot reuse not exercised')
        edges, ends = self.capture_timestamps(arm.STATE + self.lab[41], count)
        for i, (edge, end) in enumerate(zip(edges, ends)):
            due = self.origin + self.phase(i)
            check(edge == due & arm.MASK and end == (due + 26785 * 48) & arm.MASK, 'Edge or DMA END mismatch')


def capture(stock, drive, pkg, symbols, lines, limit):
    rows = exposure.samples(stock, drive)
    b = Capture(stock, drive, pkg, symbols, lines)
    for tv, row in rows.items():
        b.arm()
        b.exposure(tv, row)
    b.install_stubs(pkg)
    b.check_irq_gates()
    trials = {}
    needed = limit - symbols['raw_limit']
    if lines == 4898:
        # Keep the slow consumer case and separately exercise an on-time
        # 55 ms MIPU with first completion just after 100 ms.
        trials['slow'] = b.capture(rows[1920], limit, 'early_h_plus', retire_budget=25, target=limit)
        b.retirement_us = (108000, 55000)
    for budget in (needed - 1, needed):
        trials[str(budget)] = b.capture(rows[1920], limit, 'early_h_plus', retire_budget=budget, target=limit)
    for fault in ('bank', 'drift', 'ack', 'release'):
        trials[fault] = b.capture(rows[1920], limit, fault, 6 if fault == 'release' else 0)
    return dict(exposures=len(rows), trials=trials)


def verify_create_new(stock):
    """Run the C 1.20 open flag decoder and last-component lookup branches.

    Only directory lookup results and the release of its scratch buffer
    are simulated. No physical filesystem operations.
    """
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import (
        UC_ARM_REG_R0,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_PC,
        UC_ARM_REG_SP,
    )

    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for page in (0x10296000, 0x10297000, 0x1029C000):
        u.mem_map(page, 4096)
        u.mem_write(page, stock[page - 0x10020000 : page - 0x10020000 + 4096])
    sp, fd, vol = 0x200000, 0x201000, 0x202000
    u.mem_map(sp, 0x3000)
    u.reg_write(UC_ARM_REG_SP, sp)

    def run(start, stop):
        u.emu_start(start | 1, stop, count=80)
        check(u.reg_read(UC_ARM_REG_PC) == stop, 'Unexpected filesystem path')

    u.mem_write(sp + 20, struct.pack('<I', fd))
    u.reg_write(UC_ARM_REG_R5, 0x101)
    u.reg_write(UC_ARM_REG_R6, 0)
    run(0x10296F12, 0x10296F80)
    check(u.mem_read(fd + 2, 1) == b'\x12', 'OPEN no longer uses exclusive create')
    u.reg_write(UC_ARM_REG_R4, fd)
    u.reg_write(UC_ARM_REG_R7, vol)
    for fs in (1, 2, 3, 4):
        u.mem_write(vol + 0x3A, bytes([fs]))
        for found in (0, 1, 123):
            u.reg_write(UC_ARM_REG_R5, found)
            run(0x1029C500, 0x1029C5DA)
            run(0x1029C5DE, 0x1029C1D2)
            check(u.reg_read(UC_ARM_REG_R0) == 0x80000002, 'Existing file accepted')
        u.reg_write(UC_ARM_REG_R5, 0x80000010)
        run(0x1029C500, 0x1029C548 if fs == 4 else 0x1029C526)
        u.reg_write(UC_ARM_REG_R5, 0x80000017)
        run(0x1029C500, 0x1029C5F8)
    return dict(flags='0x101', existing_rejected=12, missing_created_branch=4, other_errors=4)


def verify(stock, drive, resident, pkg, folder, layout):
    reports = {'loader': v.load_in_unicorn(resident, pkg)}
    first = layout['ui']['first_image'] - images.FIRST_IMAGE
    check(first >= 0, 'Burst icons overlap stock images')
    for i, width in enumerate((72, 64, 68)):
        for j, name in enumerate(('C20', 'C30')):
            entry = layout['image_table'] + 20 * (first + 2 * i + j)
            kind, size, address = struct.unpack_from('<4sI8xI', pkg.tail, entry)
            start = address - pkg.link_base
            check(
                kind == images.MASK and pkg.tail[start : start + size] == burst_icons.icon(name, width),
                f'Incorrect {name} {width}px mask in package',
            )
    reports['icon_masks'] = 6
    reports['create_new'] = verify_create_new(stock)
    for mode, (name, (lines, limit, _)) in enumerate(boost_core.PROFILES.items(), 1):
        print('replaying', name, flush=True)
        sy = symbols_for(folder, layout, mode, name)
        tests = capture(stock, drive, pkg, sy, lines, limit)
        tests['finder'] = verify_finder.verify(stock, pkg, sy)
        tests['drive'] = verify_drive.verify(stock, pkg, sy)
        code, raw = v.read_core(folder / name)
        start = layout['offsets'][name]
        check(pkg.tail[start : start + len(code)] == code, 'Core changed after linking')
        p = Pipeline(stock, pkg, layout, name, raw)
        tests['irq_retry_cases'] = p.irq_retry(layout['irq'])
        tests['simulated_pipeline'] = dict(
            latest=p.scheduling(limit, True),
            fifo=p.scheduling(limit, False),
            vsync=p.display(),
            dispatch_paths=2 * len(layout['routes']),
        )
        tests['simulated_pipeline']['delayed_sd'] = p.scheduling(limit, True, 75)
        if name == 'C30':
            tests['prefix_cases'] = p.prefix_cases()
            tests['simulated_pipeline']['stop_race'] = p.scheduling(limit, True, stop_race=True)
        reports[name] = tests
    if 'pre_plan' in raw:
        from verify_pre import verify as verify_pre_capture

        reports['pre_capture'] = verify_pre_capture(stock, drive, pkg, folder, layout)
    reports['selector'] = verify_selector.exercise(stock, pkg, layout, v.read_core(folder / 'C30')[1])
    return reports
