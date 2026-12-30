# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the installed R08 through R10 photo update bridge with a simulated Q0 borrower.

The Thumb callback's 1 ms sleeps schedule a virtual worker and mock hardware.
The interleaved tests also run the compiled pair_begin and pair_end on a
second stack. No sensor, actual ISP job or display latency is modeled.
"""

import struct

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

import verify_finder as vf
from compile_core import check
from telemetry import CROSS, MASK, PROOF, R08, R09, R10, TICKS_MS

OBSERVE, REQUEST, STOPPING, READY, JOB, RETURN, RESUMING = 1, 4, 5, 6, 7, 8, 9
BANKS = (vf.MIPU, vf.BUSY0, vf.BUSY1)


class Borrower(vf.Finder):
    def __init__(self, stock, pkg, symbols):
        super().__init__(stock, pkg, symbols)
        core = vf.card.CHECK_BASES[0] + vf.CORE
        layout = core + symbols['lab_layout']
        self.abort = vf.STATE + self.get(layout + 16)
        self.flags = vf.STATE + self.get(layout + 17 * 4) - 12
        image = pkg.tail[vf.CORE : vf.CORE + symbols['lab_layout']]
        windows = {R08: 1450, R09: 350, R10: 175}
        (self.build,) = [tag for tag in windows if struct.pack('<I', tag) in image]
        self.multi = self.build != R08
        self.window_ms = windows[self.build]
        self.begin = core + symbols['pair_begin']
        self.end = core + symbols['pair_end']

    def reset(self):
        super().reset()
        self.record = self.g0 - PROOF - 8 + CROSS + 11 * 32
        self.tail_count = self.record - 10 * 32 + 3 * 4
        self.put(vf.STATE, 1)  # RECORDING during the handoff
        self.put(vf.STATUS, 24)  # ST_FLUSHING
        self.put(vf.STATE + 108432, 1)  # writer_seen
        self.put(vf.STATE + 108436, 2)  # main worker active
        for offset in (20, 24, 28):  # returned, off_done, oem_m_done
            self.put(self.unsafe + offset, 1)
        self.put(vf.REQUEST, REQUEST)
        self.put(vf.VALID, 3)
        self.ready_polls = self.work_polls = self.granted = 0
        self.stop_polls = self.restore_polls = 0
        self.behavior = 'work'
        self.job_ms = 55
        self.worker_active = False
        self.reported_ready = None
        self.worker_waits = 0

    def evidence(self):
        return struct.unpack('<8I', self.u.mem_read(self.record, 32))

    def idle(self):
        return not any(map(self.get, (*BANKS, vf.Q0, vf.Q0 - 4, vf.Q1)))

    def schedule(self, phase):
        if phase == STOPPING:
            self.stop_polls += 1
            if self.behavior == 'changed':
                self.put(self.new_photo, 1)
            if self.stop_polls >= self.busy_ms:
                self.put(vf.MIPU, 0)
            if self.stop_polls >= self.bank_ms:
                self.put(self.bank, 0)
        elif phase == READY:
            check(self.idle() and not self.worker_active, 'Offered Q0 before both banks retired')
            self.ready_polls += 1
            if self.reported_ready is None:
                self.reported_ready = self.now & MASK
                check(self.evidence()[1] == self.reported_ready, 'Authorization tick missing when Q0 became available')
            if self.behavior == 'unclaimed':
                return
            if self.granted or self.behavior == 'cancel':
                self.put(self.record + 8, self.now & MASK)
                self.put(vf.REQUEST, RETURN)
                return
            self.granted += 1
            self.worker_active = True
            self.put(vf.REQUEST, JOB)
            for addr in (vf.Q0 - 4, *BANKS):
                self.put(addr, 1)
        elif phase == JOB:
            check(self.worker_active, 'Unexpected Q0 worker state')
            self.work_polls += 1
            if self.behavior == 'abort':
                self.put(self.abort, 1)
            if self.work_polls >= self.job_ms:
                for addr in (vf.Q0 - 4, *BANKS):
                    self.put(addr, 0)
                self.worker_active = False
                self.put(vf.REQUEST, READY)
        elif phase == RESUMING:
            self.restore_polls += 1
            if self.cfg_poll is not None and self.restore_polls >= self.cfg_poll + self.ready_ms:
                self.put(vf.SW_Q0, 1)
        else:
            raise ValueError(f'Unexpected finder sleep in state {phase}')

    def service(self, u, pc, *_):
        phase = self.get(vf.REQUEST)
        if self.worker_active:
            check(phase == JOB and pc not in (vf.HALT, vf.CONFIG, vf.RESUME, vf.UPDATE), 'Finder preempted JOB')
        if pc in (vf.UPDATE, vf.PHOTO):
            return super().service(u, pc)
        if pc == vf.SLEEP and u.reg_read(UC_ARM_REG_SP) <= vf.WORK_SP:
            check(self.args(1) == (1,), 'Unexpected worker sleep')
            self.worker_waits += 1
            self.now += TICKS_MS
            if self.behavior == 'interleave' and phase in (REQUEST, RETURN):
                u.emu_stop()
                return
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        check(u.reg_read(UC_ARM_REG_SP) > vf.WORK_SP, 'EVF control outside the finder stack')
        rc = 0
        if pc == vf.SLEEP:
            check(self.args(1) == (1,), 'Unexpected finder poll interval')
            self.polls += 1
            check(self.polls <= 5000, 'Unbounded Q0 handoff')
            if self.behavior == 'interleave' and phase == READY:
                check(self.idle() and self.evidence()[1], 'Callback yielded before granting stopped Q0')
                u.emu_stop()
                return
            self.schedule(phase)
            self.now += TICKS_MS
        elif pc == vf.HALT:
            check(phase == STOPPING and self.args(1) == (0,), 'Wrong EVF_STOP owner')
            check(self.get(vf.Q0) and not self.get(self.new_photo), 'Invalid EVF_STOP')
            self.calls.append('stop')
            self.put(vf.Q0, 0)
            self.put(vf.MIPU, int(bool(self.busy_ms)))
            self.put(self.bank, int(bool(self.bank_ms)))
        elif pc == vf.CONFIG:
            check(phase == RESUMING and self.args(3) == (0, vf.CFG, vf.CB), 'Invalid paired EVF_CFG')
            check(self.idle() and not self.get(vf.SW_Q0), 'EVF_CFG while a bank remained busy')
            self.calls.append('cfg')
            self.cfg_poll = self.restore_polls
            self.put(vf.SW_Q0, int(not self.ready_ms))
            rc = self.cfg_rc
        elif pc == vf.RESUME:
            check(phase == RESUMING and self.args(2) == (0, vf.CB), 'Invalid paired EVF_RESUME')
            check(self.get(vf.SW_Q0), 'EVF_RESUME before the software queue was ready')
            self.calls.append('resume')
            self.put(vf.Q0, int(self.resume_rc == 1))
            rc = self.resume_rc
        else:
            raise ValueError(f'Unexpected finder service {pc:#x}')
        u.reg_write(UC_ARM_REG_R0, rc)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def run(self, start, end):
        self.u.emu_start(start | 1, end, count=500_000)
        return self.u.reg_read(UC_ARM_REG_PC)

    def worker(self, routine, saved=None, wait=False):
        u = self.u
        if saved is None:
            u.reg_write(UC_ARM_REG_SP, vf.WORK_SP)
            u.reg_write(UC_ARM_REG_R0, vf.STATE)
            u.reg_write(UC_ARM_REG_LR, vf.STOP | 1)
        else:
            u.context_restore(saved)
            routine = u.reg_read(UC_ARM_REG_LR)
        pc = self.run(routine, vf.STOP)
        if wait:
            check(pc == vf.SLEEP, 'Worker did not yield for the finder')
            return u.context_save()
        check(pc == vf.STOP and u.reg_read(UC_ARM_REG_SP) == vf.WORK_SP, 'Worker did not return cleanly')
        return self.args(1)[0]

    def interleave(self, second_frame, config_error=False, *, repeat=False, jobs=1):
        """Let the actual worker create the request, claim READY and join the callback."""
        if not repeat:
            self.reset()
            self.behavior = 'interleave'
            self.put(vf.REQUEST, OBSERVE)
        previous_grant = self.evidence()[1]
        waits, calls, valid = self.worker_waits, len(self.calls), self.get(vf.VALID)
        check(self.get(vf.REQUEST) == OBSERVE, 'Prior finder callback still active')
        begin = self.worker(self.begin, wait=True)
        check(self.get(vf.REQUEST) == REQUEST, 'Missing pair request')
        self.u.reg_write(UC_ARM_REG_SP, vf.VIEW_SP)
        check(self.run(vf.SITE, self.continuation) == vf.SLEEP, 'Finder did not wait for worker')
        view = self.u.context_save()
        check(self.get(vf.REQUEST) == READY and self.calls[calls:] == ['stop'], 'Early finder return')
        check(self.evidence()[1] != previous_grant and not self.evidence()[7], 'Stale loan or frame evidence')
        for index in range(jobs):
            check(self.worker(self.begin, begin if not index else None) == 1, 'Worker did not claim READY')
            check(self.get(vf.REQUEST) == JOB, 'Worker started a job without owning Q0')
            # Simulate the worker publishing a fenced MIPU completion. The
            # cumulative counters must survive the next loan on this batch.
            self.now += 55 * TICKS_MS
            for counter in (self.record, self.tail_count):
                self.put(counter, self.get(counter) + 1)
            self.put(vf.REQUEST, READY)
        end = self.worker(self.end, wait=True)
        check(self.get(vf.REQUEST) == RETURN and self.evidence()[2], 'Worker did not request return')
        self.u.context_restore(view)
        self.cfg_rc = 9 if config_error else 0
        self.update(resume=True)
        check(self.get(vf.REQUEST) == OBSERVE and not self.evidence()[7], 'Finder forged worker validation')
        if second_frame:
            self.update()
        rc = self.worker(self.end, end)
        frames = self.evidence()[7]
        check(frames == 1 + int(second_frame) == self.get(vf.VALID) - valid, 'Wrong fresh EVF frame count')
        check(rc == int(second_frame and not config_error), 'Worker accepted incomplete restoration')
        check(self.worker_waits - waits == 2 + (0 if second_frame else 240), 'Unexpected fresh-frame deadline')
        check(self.worker(self.end) == rc, 'Repeated pair_end changed the restoration result')
        return dict(
            restored=bool(rc), valid_frames=frames, calls=self.calls[calls:], worker_waits=self.worker_waits - waits
        )

    def exercise(self):
        check(self.evidence() == (0,) * 8, 'Stale pair diagnostics')
        self.update()
        check(self.get(vf.REQUEST) == OBSERVE and not self.worker_active, 'Leaked Q0 loan')
        check(self.calls[-1:] == ['update'] and self.bridges == self.get(vf.HOOKS) == 1, 'Missing stock update')
        check(self.get(vf.VALID) == 3 + int(self.update_rc == 1), 'Wrong post-loan valid counter')
        check(not self.get(vf.DONE) and not self.get(vf.REBUILT), 'Loan masqueraded as final finder rebuild')
        record = self.evidence()
        check(not record[7], 'Callback wrote worker-only timing evidence')
        return dict(
            calls=self.calls.copy(),
            grants=self.granted,
            stop_polls=self.stop_polls,
            ready_polls=self.ready_polls,
            job_polls=self.work_polls,
            restore_polls=self.restore_polls,
            result=hex(record[4]),
        )

    def windows(self):
        """Keep the same batch and worker state across two restored windows."""
        jobs = [2, 2] if self.build == R10 else [5, 3]
        first = self.interleave(True, jobs=jobs[0])
        first_grant = self.evidence()[1]
        first_release = self.evidence()[2]
        self.now += 34 * TICKS_MS
        second = self.interleave(True, repeat=True, jobs=jobs[1])
        last_grant, last_release = self.evidence()[1:3]
        check(self.get(self.private - 8) == first_grant, 'First grant timestamp overwritten')
        check(((last_grant - first_release) & MASK) > 34 * TICKS_MS, 'Overlapping loan windows')
        check(((last_release - last_grant) & MASK) == 55 * jobs[1] * TICKS_MS, 'Bad second window duration')
        check(self.evidence()[0] == self.get(self.tail_count) == sum(jobs), 'Prior paired completions lost')
        check(self.get(vf.VALID) == 7 and self.get(vf.HOOKS) == self.bridges == 4, 'Missing valid updates')
        check(first['calls'] == second['calls'] == ['stop', 'cfg', 'resume', 'update', 'update'], 'Bad loan order')
        metrics = struct.unpack('<8I', self.u.mem_read(self.record + 32, 32))
        # The hook spends 2 ms per restoration waiting on SW_Q0. The
        # simulated 1 ms scheduling delay after RETURN is outside w[6].
        ticks = 55 * TICKS_MS
        check(
            metrics == (2, 2, 2, max(jobs) * ticks, sum(jobs) * ticks, max(jobs), 4 * TICKS_MS, 2),
            f'Bad loan totals {metrics}',
        )
        return dict(synthetic_jobs=jobs, cross12=list(metrics), valid_frames=self.get(vf.VALID) - 3)


def verify(stock, pkg, symbols):
    """Exercise the installed callback. Raise on unsafe reuse or a false restoration."""
    b = Borrower(stock, pkg, symbols)
    cases = {}
    restored = ['stop', 'cfg', 'resume', 'update']
    for name, mode, duration in (
        ('success', 'work', 55),
        ('cancel', 'cancel', 0),
        ('unclaimed_timeout', 'unclaimed', 0),
        ('job_at_timeout', 'work', b.window_ms + 30),
        ('abort_during_job', 'abort', 55),
        ('new_photo_after_stop', 'changed', 0),
    ):
        b.reset()
        b.behavior, b.job_ms = mode, duration
        cases[name] = b.exercise()
        _, grant, release, restored_at, rc, *_ = b.evidence()
        check(b.calls == restored and rc == 0x100 and b.get(vf.Q0) == 1, f'Failed restoration in {name}')
        check(b.granted == int(bool(duration)) and b.work_polls == duration, f'Wrong work duration in {name}')
        check(restored_at == b.now & MASK, f'Wrong restoration timestamp in {name}')
        if mode == 'changed':
            check(not (grant or release or b.ready_polls), 'Loan survived a new photo')
        else:
            check(grant and release and ((restored_at - release) & MASK) <= 3 * TICKS_MS, 'Missing loan timeline')
        if mode == 'unclaimed':
            check(((release - grant) & MASK) == b.window_ms * TICKS_MS, 'Unclaimed timeout or tick wrap')
        if duration:
            check(b.now > MASK and ((release - grant) & MASK) >= duration * TICKS_MS, 'Early Q0 recovery')
    for bank in (vf.BUSY0, vf.BUSY1):
        b.reset()
        b.bank, b.bank_ms = bank, 17
        name = 'bank0_late' if bank == vf.BUSY0 else 'bank1_late'
        cases[name] = b.exercise()
        check(b.stop_polls == 17 and b.granted == 1 and b.calls == restored, f'Bad bank fence in {name}')
    skipped = {
        'new_photo': (b.new_photo, 1),
        'native_error': (b.error, 1),
        'evf_idle': (vf.Q0, 0),
        'other_callback': (vf.CALLBACK, vf.CB + 4),
        'q0_owner': (vf.Q0 - 4, 1),
        'q1_owner': (vf.Q1, 1),
        'busy1': (vf.BUSY1, 1),
        'shutter': (vf.BUTTONS, 0x80000000),
        'photo_phase': (None, 1),
    }
    for name, (address, value) in skipped.items():
        b.reset()
        if address is None:
            b.photo_phase = value
        else:
            b.put(address, value)
        b.exercise()
        check(b.calls == ['update'] and not any(b.evidence()), f'Unsafe Q0 grant in {name}')
    for name, attr, value, actions, rc in (
        ('mipu_timeout', 'busy_ms', 500, ['stop', 'update'], 0xFE),
        ('bank_timeout', 'bank_ms', 500, ['stop', 'update'], 0xFE),
        ('ready_timeout', 'ready_ms', 51, ['stop', 'cfg', 'update'], 0),
        ('config_error', 'cfg_rc', 9, ['stop', 'cfg', 'update'], 9),
        ('resume_error', 'resume_rc', 0, restored, 0),
    ):
        b.reset()
        setattr(b, attr, value)
        cases[name] = b.exercise()
        check(b.calls == actions and b.evidence()[4] == rc and not b.get(vf.Q0), f'False success in {name}')
        if rc == 0xFE:
            check(b.stop_polls == b.restore_polls == 100 and not b.ready_polls, f'Unsafe timeout in {name}')
        if attr == 'ready_ms':
            check(b.restore_polls == 50, 'Incorrect EVF configuration timeout')
    workers = {
        'restored': b.interleave(True),
        'missing_frame': b.interleave(False),
        'bad_config': b.interleave(True, config_error=True),
    }
    b.reset()
    b.put(vf.REQUEST, OBSERVE)
    check(not b.worker(b.begin) and b.worker_waits == 80, 'Missing callback was not cancelled')
    check(b.get(vf.REQUEST) == OBSERVE and b.worker(b.end) == 1, 'Cancellation left a pending request')
    workers['no_callback'] = dict(worker_waits=b.worker_waits)
    # A final job may start strictly before the admission cutoff. Cross
    # the 32-bit timer wrap between grant and admission in both cases.
    cutoff = b.window_ms * TICKS_MS - (80 * TICKS_MS if b.multi else 8_000_000)
    for age, admitted in ((cutoff - 1, True), (cutoff, False)):
        b.reset()
        b.put(vf.Q0, 0)
        b.put(vf.REQUEST, READY)
        b.put(b.record + 4, b.now & MASK)
        b.now += age
        check(b.worker(b.begin) == int(admitted), 'Incorrect final Q0 job deadline')
        check(b.get(vf.REQUEST) == (JOB if admitted else READY), 'Worker changed an expired grant')
    workers['cutoff_ticks'] = cutoff
    blocked = {'unsafe': b.unsafe, 'quarantine': b.quarantine, 'no_g0': b.g0, 'native_error': b.error}
    for name, addr in blocked.items():
        b.reset()
        b.put(vf.REQUEST, OBSERVE)
        b.put(addr, int(name != 'no_g0'))
        check(not b.worker(b.begin) and not b.worker_waits and b.get(vf.REQUEST) == OBSERVE, f'Borrowed in {name}')
    workers['blocked'] = list(blocked)
    if b.multi:
        workers['consecutive'] = b.windows()
        # Keep every positive condition except the one being tested. In
        # particular, a previous failed loan must not retrigger STOP.
        rejected = {
            'missing_frame': (1, 0x100, 0),
            'bad_config': (2, 9, 0),
            'one_job': (2, 0x100, 0x2000),
            'disabled': (2, 0x100, 0x1000),
        }
        for name, (frames, rc, flags) in rejected.items():
            b.reset()
            b.put(vf.REQUEST, OBSERVE)
            b.put(b.tail_count, 1)
            b.put(b.record + 16, rc)
            b.put(b.record + 28, frames)
            b.put(b.flags, flags)
            check(
                not b.worker(b.begin) and not b.worker_waits and b.get(vf.REQUEST) == OBSERVE, f'Reborrowed in {name}'
            )
        workers['blocked_repeat'] = list(rejected)
    return dict(simulated=True, skipped=list(skipped), cases=cases, worker=workers)
