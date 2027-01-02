# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the compiled C30 finder handoff and the installed photo update bridge.

The two simulated tasks have separate stacks and share the patch state. Firmware
services, hardware readiness, dirty IQ flags and the 48 MHz timer are synthetic.
These checks cannot establish ISP output, image brightness or real-time latency.
"""

import argparse
import json
import struct
import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from compile_core import check, digest
from link_v89 import CORE, ROOT, card, read_core
from telemetry import FINDER, MASK, PROOF, TICKS_MS

sys.path.insert(0, str(ROOT / 'tools'))
from native_runtime import Context, RAM, STACK, STOP

# Z30 C 1.20 call site, firmware services and data, independent of link order.
SITE = 0x1009DF34
PHOTO, SLEEP = 0x1020BB8A, 0x1021994A
INIT, HALT, CONFIG, RESUME, UPDATE = 0x10098EE8, 0x100AA70A, 0x100AA5CE, 0x100AA62C, 0x100AA664
CFG, CB, IQ = 0xC23469BC, 0x10098F61, 0xC1885E38
Q0, CALLBACK, Q1 = 0xC236BB9C, 0xC236BBBC, 0xC236C488
BUSY0, BUSY1, SW_Q0, MIPU = 0xC1801D00, 0xC1801D04, 0xC1809088, 0xC1809090
BUTTONS, TABLE = 0xC1F87A74, 0xC3000000

# Fixed v89 shell ABI. Resolve worker and hook code via the build's symbol map.
STATE = RAM + 0x450
STATUS, REQUEST, VALID = STATE + 12, STATE + 110344, STATE + 144380
HOOKS, REBUILT, DONE, RESULT, WAIT = range(REQUEST + 4, REQUEST + 24, 4)
PEAK = VALID + 4
REQUESTED, RUNNING = 2, 3
WORK_SP, VIEW_SP = STACK + 0xD0000, STACK + 0xF0000


class Finder:
    def __init__(self, stock, pkg, symbols):
        cx = Context(stock, stock)
        self.u = u = cx.u
        base = card.CHECK_BASES[0]
        delta = base - pkg.link_base
        cx.map(base, len(pkg.tail))
        u.mem_write(base, card.relocate(pkg.tail, pkg.relocs, delta))
        self.dual = 'burst_ctl' in symbols
        if self.dual:
            self.put(base + symbols['burst_ctl'], symbols['burst_mode'])
            self.put(base + symbols['burst_ctl'] + 8, STATE)
        (edit,) = [e for e in pkg.edits if e.address == SITE]
        self.continuation = SITE + len(edit.expected)
        check(bytes(u.mem_read(SITE, len(edit.expected))) == edit.expected, 'EVF update preimage')
        u.mem_write(SITE, card.relocate(edit.replacement, edit.relocs, delta))

        self.finish = base + CORE + symbols['lv_finish']
        hook = base + CORE + symbols['hook_evf_update']
        layout = struct.unpack('<18I', u.mem_read(base + CORE + symbols['lab_layout'], 72))
        self.size = self.get(base + CORE + symbols['observer_state_bytes'])
        self.unsafe, self.g0 = STATE + layout[3], STATE + layout[11] + PROOF + 8
        self.private, self.error = STATE + layout[12] - 8, STATE + layout[12] + 80
        self.new_photo = self.unsafe + 32
        self.quarantine = STATE + self.get(base + CORE + symbols['observer_tg_lines_off']) - 4
        self.valid = STATE + symbols.get('evf_valid_offset', 144380)
        self.peak = self.valid + 4
        check((self.size, self.quarantine - REQUEST) in ((151472, 96), (153888, 104)), 'Unexpected state layout')
        cx.map(BUTTONS, 4)
        cx.map(CFG, 0x400)
        cx.map(Q0 - 4, Q1 - Q0 + 8)
        cx.map(TABLE, 0x3A0C)
        self.put(0xC1832D34, RAM)
        self.put(RAM + 0x38, 0x5A33534E)

        def entered(u, *_):
            check(self.args(3) == (STATE, 0, CFG), 'Wrong arguments from photo update bridge')
            self.bridges += 1

        u.hook_add(UC_HOOK_CODE, entered, begin=hook, end=hook)
        for addr in (SLEEP, PHOTO, INIT, HALT, CONFIG, RESUME, UPDATE):
            u.hook_add(UC_HOOK_CODE, self.service, begin=addr, end=addr)
        # MRRC p15,0,Rt,Rt2,c14. Register allocation can change with each link.
        for p in range(symbols.get('burst_start', CORE), CORE + symbols['lab_layout'], 2):
            x, y, z, w = pkg.tail[p : p + 4]
            if x >> 4 == 5 and y == 0xEC and z == 14 and w & 15 == 15:
                u.hook_add(UC_HOOK_CODE, self.clock, (w >> 4, x & 15), begin=base + p, end=base + p)

    def put(self, addr, value):
        self.u.mem_write(addr, struct.pack('<I', value))

    def get(self, addr):
        return struct.unpack('<I', self.u.mem_read(addr, 4))[0]

    def args(self, n):
        return tuple(self.u.reg_read(UC_ARM_REG_R0 + i) for i in range(n))

    def clock(self, u, pc, size, regs):
        lo, hi = regs
        u.reg_write(UC_ARM_REG_R0 + lo, self.now & MASK)
        u.reg_write(UC_ARM_REG_R0 + hi, self.now >> 32)
        u.reg_write(UC_ARM_REG_PC, (pc + size) | 1)

    def reset(self):
        if self.dual:
            self.u.mem_write(0xC181F6FC, bytes([1]))
            self.u.mem_write(0xC18A6300, bytes([8]))
        self.u.mem_write(STATE, bytes(self.size))
        self.u.mem_write(IQ, bytes([1, 7, 0xCA]))
        for addr in (Q0 - 4, Q1, BUSY0, BUSY1, MIPU, BUTTONS):
            self.put(addr, 0)
        for addr in (self.g0, self.private, Q0, SW_Q0):
            self.put(addr, 1)
        self.put(STATUS, 3)
        self.put(CALLBACK, CB)
        self.put(CFG + 0x360, TABLE)
        self.now = (1 << 32) - 6 * TICKS_MS - 1
        self.sleeps = self.polls = self.bridges = self.photo_phase = 0
        self.cfg_rc, self.resume_rc, self.update_rc = 0, 1, 1
        self.busy_ms, self.ready_ms = 1, 2
        self.bank, self.bank_ms, self.cfg_poll = BUSY0, 0, None
        self.calls = []
        self.pause_init = False

    def service(self, u, pc, *_):
        rc = 0
        if pc == PHOTO:
            rc = self.photo_phase
        elif pc == SLEEP:
            (ms,) = self.args(1)
            self.now += ms * TICKS_MS
            if ms == 2:
                check(self.get(REQUEST) in (REQUESTED, RUNNING), 'Worker waited without a request')
                self.sleeps += 1
                check(self.sleeps <= 302, 'Worker did not give up its unclaimed request')
                u.emu_stop()  # Yield to the finder task. The worker resumes at LR.
                return
            check(ms == 1 and self.get(REQUEST) == RUNNING, 'Unexpected poll')
            self.polls += 1
            if self.get(MIPU) and self.polls == self.busy_ms:
                self.put(MIPU, 0)
            if self.polls == self.bank_ms:
                self.put(self.bank, 0)
            if self.cfg_poll is not None and self.polls == self.cfg_poll + self.ready_ms:
                self.put(SW_Q0, 1)
        elif pc == UPDATE:
            check(self.args(2) == (0, CFG), 'Wrong EVF_UPDATE context or descriptor')
            self.calls.append('update')
            rc = self.update_rc
        else:
            check(self.get(REQUEST) == RUNNING and u.reg_read(UC_ARM_REG_SP) > WORK_SP, 'Wrong reconfiguration owner')
            if pc == INIT:
                self.calls.append('init')
                if self.pause_init:
                    u.emu_stop()
                    return
            elif pc == HALT:
                check(self.args(1) == (0,) and self.get(Q0) == 1 and not self.get(self.new_photo), 'Unsafe EVF_STOP')
                self.calls.append('stop')
                self.put(Q0, 0)
                self.put(MIPU, int(bool(self.busy_ms)))
                self.put(self.bank, int(bool(self.bank_ms)))
            elif pc == CONFIG:
                check(self.args(3) == (0, CFG, CB), 'Wrong EVF_CFG parameters')
                check(not any(map(self.get, (MIPU, BUSY0, BUSY1, SW_Q0))), 'EVF_CFG while busy')
                self.calls.append('cfg')
                self.cfg_poll = self.polls
                self.put(SW_Q0, int(not self.ready_ms))
                rc = self.cfg_rc
            elif pc == RESUME:
                check(self.args(2) == (0, CB) and self.get(SW_Q0), 'Wrong EVF_RESUME or unready software queue')
                self.calls.append('resume')
                self.put(Q0, int(self.resume_rc == 1))
                rc = self.resume_rc
        u.reg_write(UC_ARM_REG_R0, rc)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def run(self, start, end):
        self.u.emu_start(start | 1, end, count=100_000)
        return self.u.reg_read(UC_ARM_REG_PC)

    def update(self, dirty=20, resume=False):
        u = self.u
        if resume:
            start = u.reg_read(UC_ARM_REG_LR)
        else:
            check(0 <= dirty <= 100, 'Invalid simulated dirty count')
            u.mem_write(TABLE + 0x39A8, bytes([0x80]) * dirty + bytes(100 - dirty))
            u.reg_write(UC_ARM_REG_SP, VIEW_SP)
            start = SITE
        pc = self.run(start, self.continuation)
        if self.pause_init and pc == INIT:
            return
        check(pc == self.continuation and u.reg_read(UC_ARM_REG_SP) == VIEW_SP, 'Update bridge did not return')
        check(self.args(1) == (self.update_rc,), 'Lost stock EVF_UPDATE result')

    def finish_batch(self, flags=(), interrupt=False, hold_init=False):
        """Run the worker until it sleeps. Inject actual hook executions on their own stack."""
        u = self.u
        status = self.get(STATUS)
        u.reg_write(UC_ARM_REG_SP, WORK_SP)
        u.reg_write(UC_ARM_REG_R0, STATE)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        entry, paused = self.finish, None
        while (pc := self.run(entry, STOP)) != STOP:
            check(pc == SLEEP, f'Unexpected worker yield at {pc:#x}')
            entry = u.reg_read(UC_ARM_REG_LR)
            saved = u.context_save()
            if self.sleeps <= len(flags):
                if interrupt and self.sleeps == 3:
                    self.put(self.new_photo, 1)
                self.update(flags[self.sleeps - 1])
            elif hold_init and self.sleeps == 300:
                self.pause_init = True
                self.update()
                check(self.get(REQUEST) == RUNNING, 'Callback did not claim the last request')
                paused = u.context_save()
            elif paused is not None:
                check(self.get(REQUEST) == RUNNING, 'Timeout cancelled an active callback')
                u.context_restore(paused)
                self.pause_init = False
                self.update(resume=True)
                paused = None
            u.context_restore(saved)
        check(u.reg_read(UC_ARM_REG_SP) == WORK_SP and not self.get(REQUEST), 'Worker leaked stack or request')
        check(self.get(STATUS) == status, 'Reconfiguration changed capture status')
        check(self.get(HOOKS) == self.bridges == self.calls.count('update'), 'Missing or duplicate EVF_UPDATE')
        check(self.get(self.valid) == self.bridges * int(self.update_rc == 1), 'Incorrect valid frame counter')
        check(bytes(u.mem_read(IQ + 2, 1)) == bytes([0xCA]), 'IQ write exceeded the two-byte field')
        return dict(
            calls=self.calls.copy(),
            worker_waits=self.sleeps,
            rebuilt=self.get(REBUILT),
            peak=self.get(self.peak),
            done=self.get(DONE),
            result=hex(self.get(RESULT)),
            wait_ticks=self.get(WAIT),
        )


def verify(stock, pkg, symbols):
    b = Finder(stock, pkg, symbols)
    cases = {}
    b.reset()
    cases['success'] = b.finish_batch((0, 20, 25, 100, 20))
    pipeline = ['init', 'update', 'update', 'stop', 'cfg', 'resume', 'update', 'update', 'update']
    check(b.calls == pipeline and b.sleeps == 5 and b.get(REBUILT) == 4 and b.get(b.peak) == 100, 'Wrong rebuild order')
    check((b.get(DONE), b.get(RESULT), b.get(WAIT)) == (1, 25 << 16 | 0x100, 3 * TICKS_MS), 'Wrong recovery evidence')
    check(b.now > MASK and bytes(b.u.mem_read(IQ, 2)) == bytes([0, 1]), 'Timer wrap or IQ cleanup')
    b.update_rc = 7
    b.update()
    check(b.calls == pipeline + ['update'] and b.get(b.valid) == 5, 'Unrequested update triggered another rebuild')

    # The engine's software flag can go idle before its hardware bank does.
    for i, bank in enumerate((BUSY0, BUSY1)):
        b.reset()
        b.bank, b.bank_ms = bank, 17
        cases[f'bank{i}_late'] = b.finish_batch((0, 20, 20, 20, 20))
        check(b.calls == pipeline and b.get(DONE) == 1 and b.cfg_poll == 17, 'Did not wait for hardware idle')
        check(b.get(WAIT) == 19 * TICKS_MS, 'Incorrect hardware wait')

    skipped = {
        'unsaved': (STATUS, 30),
        'no_g0': (b.g0, 0),
        'no_private_q0': (b.private, 0),
        'quarantine': (b.quarantine, 1),
        'unsafe': (b.unsafe, 1),
        'new_photo': (b.new_photo, 1),
        'native_error': (b.error, 1),
        'evf_idle': (Q0, 0),
        'other_callback': (CALLBACK, CB + 4),
        'other_queue': (Q0 - 4, 1),
        'q1': (Q1, 1),
        'busy1': (BUSY1, 1),
        'shutter': (BUTTONS, 0x80000000),
        'photo_phase': (None, 1),
    }
    if 'burst_ctl' in symbols:
        skipped.update(menu=(0xC181F6FC, 4), playback=(0xC18A6300, 1))
    for name, (address, value) in skipped.items():
        b.reset()
        if address is None:
            b.photo_phase = value
        else:
            b.put(address, value)
        b.finish_batch()
        check(not b.sleeps and not b.calls and b.get(IQ) & 0xFFFF == 0x701, f'Unexpected recovery for {name}')

    # Stock handoff uses 1 to observe updates before the worker requests a
    # rebuild. Even repeated successful callbacks must leave the finder alone.
    b.reset()
    b.put(REQUEST, 1)
    b.put(b.private, 0)
    for _ in range(5):
        b.update()
    check(b.calls == ['update'] * 5 and b.get(REQUEST) == 1 and b.get(b.valid) == 5, 'Observation triggered repair')

    for name, flags, sleeps, hooks in (
        ('missing_update', [], 300, 0),
        ('below_threshold', [0, 19, 19], 300, 3),
        ('new_photo_during_update', [0, 20, 20], 3, 3),
        ('invalid_table', [0, 20], 2, 2),
        ('running_at_timeout', [], 301, 1),
    ):
        b.reset()
        if name == 'invalid_table':
            b.put(CFG + 0x360, 0)
        interrupt = name == 'new_photo_during_update'
        cases[name] = b.finish_batch(flags, interrupt, name == 'running_at_timeout')
        check(b.sleeps == sleeps and b.bridges == hooks and not b.get(DONE), f'Bad fallback for {name}')
        check(b.calls == (['init'] if hooks else []) + ['update'] * hooks, f'Unexpected STOP for {name}')
        if interrupt:
            check(b.get(IQ) & 0xFFFF == 0x701, 'IQ changed after a new photo')

    for name, field, value, polls, rc, actions in (
        ('busy_timeout', 'busy_ms', 101, 100, 0x1FE, ['stop', 'resume']),
        ('bank_timeout', 'bank_ms', 101, 100, 0x1FE, ['stop', 'resume']),
        ('ready_timeout', 'ready_ms', 51, 51, 0, ['stop', 'cfg']),
        ('cfg_error', 'cfg_rc', 9, 3, 0x109, ['stop', 'cfg', 'resume']),
        ('resume_error', 'resume_rc', 0, 3, 0, ['stop', 'cfg', 'resume']),
    ):
        b.reset()
        setattr(b, field, value)
        cases[name] = b.finish_batch([0, 20, 20])
        check(b.calls == ['init', 'update', 'update', *actions, 'update'], f'Wrong calls for {name}')
        check(b.get(WAIT) == polls * TICKS_MS and b.polls == polls, f'Wrong timeout for {name}')
        check(not b.get(DONE) and b.get(RESULT) == (20 << 16 | rc), f'False success for {name}')
    return dict(simulated=True, skipped=list(skipped), cases=cases)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path, nargs='?', default=ROOT / 'build/research/burst-r07-usb')
    p.add_argument('--eg', type=Path, default=ROOT / 'build/expeed6/eg.bin')
    args = p.parse_args()
    report = json.loads((args.build / 'report.json').read_text(encoding='utf-8'))
    info = report['profiles']['C30']
    folder = args.build / 'C30'
    code, symbols = read_core(folder)
    blob = (folder / 'Z30/WL.PATCH').read_bytes()
    stock = args.eg.read_bytes()
    check(int(info['build'], 16) in FINDER and digest(blob) == info['sha256'], 'Expected a finder build')
    check(digest(stock) == report['stock_sha256'], 'Stock EG mismatch')
    pkg = card.parse(blob)
    check(pkg.tail[CORE : CORE + len(code)] == code, 'Symbols and installed code differ')
    print(json.dumps(dict(sha256=digest(blob), **verify(stock, pkg, symbols)), indent=2))


if __name__ == '__main__':
    main()
