# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay installed C20/C30 rings. JPEG completion is synthetic, no image DMA."""

from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

import boost_core
import exposure
import link_v89
import verify_arm as arm
from compile_core import check
from verify_full import Capture, symbols_for
from verify_pipeline import Pipeline
from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import burst_payload

PRE = arm.STATE + 153544


def verify_repeat(stock, pkg, folder, layout, name):
    """Finish two saved groups and a cancellation with the same selection."""
    _, raw = link_v89.read_core(folder / name)
    b = Pipeline(stock, pkg, layout, name, raw)
    s, put, get = b.s, b.put, b.get
    pre = s + b.size - 344
    active = card.CHECK_BASES[1] + link_v89.ACTIVE
    for addr, value in ((0xC181F6FC, 1), (0xC18A6300, 8), (0xC18A6FF0, 0), (arm.SWITCH, 0)):
        b.cx.map(addr, 4)
        put(addr, value)
    events = []

    def service(u, pc, size, _):
        if pc == 0x1021994A:
            events.append(get(pre))
            if get(pre) == 11:
                put(pre, 10)
            else:
                put(arm.SWITCH, 0)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for pc in (0x1021994A, 0x1020BB8A):
        b.u.hook_add(UC_HOOK_CODE, service, begin=pc, end=pc)
    row, keep = (1, 6) if name == 'C20' else (4, 9)
    put(s + 0x1A798, active)
    put(s + 0x1A6DC, 1)
    put(pre + 12, row, keep)
    put(pre + 40, 14400000)
    for flow in ('save', 'cancel', 'save', 'fault'):
        events.clear()
        put(active, 0)
        put(s, 3, 0xFFFFFFFF, 0, 3)
        put(s + layout['lab'][41] - 20, int(flow != 'fault'))
        put(s + 108428, 2)
        put(pre, 5, 0 if flow == 'cancel' else 123, 1)
        put(pre + 32, get(pre + 4), int(flow == 'cancel'))
        put(pre + 44, keep, 1)
        put(arm.SWITCH, 0x80000000)
        b.cx.call(b.fn['pre_complete'], (s,))
        if flow == 'fault':
            check(not get(pre) and not get(active) and not get(pre + 12), 'Re-armed with retained resources')
            break
        check(events == ([5] if flow == 'cancel' else [11, 10]), f'Unexpected finish sequence {events[:5]}')
        check(get(active) == s and get(s + 108428) == 1 and get(pre) == 1, 'Missing next ticket')
        check((get(pre + 12), get(pre + 16), get(pre + 40)) == (row, keep, 14400000), 'Selection lost')
        check(not any(get(pre + n) for n in (4, 8, 32, 36, 44, 48)), 'Reused previous press')
    return 4


def verify_handoff(stock, pkg, folder, layout, name):
    """Exercise the installed worker while a simulated owner polls the offer."""
    _, raw = link_v89.read_core(folder / name)
    b = Pipeline(stock, pkg, layout, name, raw)
    s, put, get = b.s, b.put, b.get
    pre = s + b.size - 344
    active = card.CHECK_BASES[1] + link_v89.ACTIVE
    regs, image = 0xC1801000, 0xC1802000
    b.cx.map(regs, 0x2000)
    for addr in (0xC1801D04, 0xC236C488, 0xC18A6FF0):
        b.cx.map(addr, 4)
        put(addr, 0)

    def service(u, pc, size, _):
        if pc == 0x1021994A:
            polls.append(get(pre))
            check(get(active) == s and not get(pre + 48), 'Lost observer or exported before release')
            if case == 'accept':
                put(pre, 9 if len(polls) == 1 else 10)
            elif case == 'defer':
                put(pre, 10)
        u.reg_write(UC_ARM_REG_R0, int(pc != 0x1021994A))
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for pc in (0x1021994A, b.fn['p16_owned']):
        b.u.hook_add(UC_HOOK_CODE, service, begin=pc, end=pc)
    cases = dict(accept=2, defer=1, cancel=0, timeout=100, inactive=0)
    for case, expected in cases.items():
        polls = []
        b.u.mem_write(s, bytes(b.size))
        owner = 0 if case == 'inactive' else s
        put(active, owner)
        put(pre, 5, 701, 0, 1, 6, 5, 0, 9, 701, int(case == 'cancel'))
        put(s + 0x1A798, active)
        put(s + 0x1A6DC, 1)  # u_lock
        put(s + 0x1A7A4, 1, 1)  # ISP template and clone
        put(s + 0x1C1EC, 1, 1, 1)  # returned, off_done, oem_m_done
        put(s + 0x1DA30, 1)  # g0_ok
        put(s + 0x1BB70, 1)  # stream_capture_done
        b.cx.call(b.fn['pre_stock_first'], (s,))
        check(get(pre) == 5 and get(active) == owner and len(polls) == expected, f'{name} handoff {case}')
        if case == 'accept':
            check(polls == [8, 9], 'Invalid offer sequence')
            put(s, 1)
            put(pre, 9)
            put(pre + 252, 1, 0)
            put(regs + 16, image)
            new_photo = s + 0x1C1F8
            b.cx.call(b.fn['observer_record'], (s, 31, regs))
            check(get(pre + 256) == image and not get(new_photo), 'Rejected requested mechanical image')
            b.cx.call(b.fn['hook_mipu'], (s, 1, image + 0x1000, image))
            check(not get(new_photo), 'Mechanical image aborted pre-release export')
            b.cx.call(b.fn['observer_record'], (s, 31, regs))
            check(get(new_photo) == 1, 'Second allocation escaped capture guard')
    return list(cases)


class PreCapture(Capture):
    def prepare_pre_capture(self):
        self.put(arm.RELEASE, 1, 2)
        self.put(arm.SWITCH, 0x80000000)
        self.put(PRE, 3, 0, 0, 1, self.keep, 0, 0, 0, 0, 0, self.window)

    def next_generation(self):
        return self.frame + 1 - self.get(PRE + 20)[0]

    def inject(self, i):
        super().inject(i)
        if not i:
            self.target = self.hold + 3
            check(self.get(PRE) == (4,), 'Half press did not start capture')
            self.put(arm.SWITCH, 0x80000000)
        if i == 2:
            self.put(arm.TWOF + 164, 1)
        if self.window == arm.T0 and i >= 3 and i % 3 == 0:
            self.put(PRE + 52 + 12 * ((i // 3) % 16), (self.origin + self.phase(i - 2)) & arm.MASK, 1024, 0)
        if i == self.hold:
            self.put(arm.SWITCH, 0 if self.cancel else 0xC0000000)
            if not self.cancel:
                self.put(PRE + 4, (self.now - self.early) & arm.MASK)

    def finish_pre_capture(self, n, diag, native, done):
        total = self.frame + 1
        check(
            self.frame == self.hold and n + self.get(PRE + 20)[0] == total,
            f'premature stop {self.frame}/{self.hold}, n={n}, {self.get(diag, 5)}, {self.get(PRE, 13)}',
        )
        ready = self.get(PRE + 44)[0]
        check(ready == min(self.keep, self.hold - 1), f'LCD reported {ready}/{self.keep}')
        check(not any(self.get(self.control + self.layout[0] + 8, 4)), 'premature engine ticket')
        self.put(self.control + self.layout[0] + 40, 1)
        self.cx.call(self.fn('pump_ctl'), (arm.STATE,))
        check(not self.get(self.control + self.layout[0] + 28)[0], 'Unsealed pre-release queue')
        # The native stop proof counts physical frames, including discarded ones.
        edge = self.origin + self.phase(total - 1)
        end = edge + 26785 * 48
        ack = edge + 26951 * 48
        self.now = ack + 32
        self.put(arm.TWOF + 216, total - 1)
        self.put(
            arm.STATE + native,
            *arm.ticks64(edge + 96000),
            *arm.ticks64(end + 50),
            *arm.ticks64(end + 100),
            1,
            total,
            0x100B3EA7,
            1,
        )
        self.put(arm.STATE + 55560, total + 1)
        self.put(arm.STATE + 80164 + ((total - 1) % 1024) * 24, 94, total - 1, *arm.ticks64(end), 6, 0)
        self.put(arm.STATE + 80164 + (total % 1024) * 24, 94, total, *arm.ticks64(ack), 8, 0)
        self.cx.call(self.fn('after_tg_off'), (arm.STATE, 0))
        self.cx.call(self.fn('finish_native'), (arm.STATE, 0))
        good = self.get(arm.STATE + self.layout[11] + arm.PROOF + 8)[0]
        check(self.get(arm.STATE + done) == (1,) and good == 1, f'Stop proof {self.get(diag, 5)}')
        self.cx.call(self.fn('pre_plan'), (arm.STATE,))
        raw = self.get(arm.STATE + self.lab[41], n)
        selected = [(rank, e) for rank, e in zip(self.get(PRE + 244, n), raw) if rank]
        for k in range(16):
            e, size, rank = self.get(PRE + 52 + 12 * k, 3)
            if rank:
                check(size > 0, 'empty JPEG')
                selected.append((rank, e))
        fire = edge + 1300 * 48 + 200 - self.early
        expected = (
            []
            if self.cancel
            else [
                (self.origin + self.phase(i)) & arm.MASK
                for i in range(total)
                if 0 <= fire - self.origin - self.phase(i) < self.window
            ][-self.keep :]
        )
        check(sorted(selected) == list(enumerate(expected, 1)), f'files {sorted(selected)}, expected {expected}')
        # Sparse input across the low-word clock wrap. Reject a frame
        # exactly one window old and another just after the trigger.
        fire = 368
        self.put(PRE + 32, fire, 0)
        self.put(self.control + self.layout[0], 4)
        self.u.mem_write(PRE + 52, bytes(16 * 12))
        edges = [fire - self.window, fire - self.window + 1, fire - 1, fire + 1]
        self.put(arm.STATE + self.lab[41], *(v & arm.MASK for v in edges))
        self.cx.call(self.fn('pre_plan'), (arm.STATE,))
        check(self.get(PRE + 244, 4) == (0, 1, 2, 0), 'Incorrect cutoff across clock wrap')
        return len(selected)


def verify(stock, drive, pkg, folder, layout):
    rows = exposure.samples(stock, drive)
    report = {}
    for mode, (name, (lines, limit, _)) in enumerate(boost_core.PROFILES.items(), 1):
        sy = symbols_for(folder, layout, mode, name)
        report[f'{name}-repeat'] = verify_repeat(stock, pkg, folder, layout, name)
        report[f'{name}-handoff'] = verify_handoff(stock, pkg, folder, layout, name)
        for tenths, hold, cancel, early in [
            (3, 45, False, 0),
            (5, 72, False, 0),
            (10, 3, False, 0),
            (10, 90, True, 0),
            (10, 123, False, 100000),
            (10, mode * 300 + 320, False, 0),
        ]:
            b = PreCapture(stock, drive, pkg, sy, lines)
            b.install_stubs(pkg)
            b.check_irq_gates()
            b.keep = (mode + 1) * tenths
            b.window = tenths * (arm.T0 // 10)
            b.hold, b.cancel, b.early = hold, cancel, early
            key = f'{name}-{tenths}-{hold}'
            report[key] = b.capture(rows[1920], limit, 'pre')
    return report


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('stock', 'drive', 'patch', 'folder'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(
        verify(
            extract_eg(args.stock.read_bytes()),
            args.drive.read_bytes(),
            card.parse(args.patch.read_bytes()),
            args.folder,
            dict(burst_payload.load()[1]['layout'], guard=0),
        )
    )
