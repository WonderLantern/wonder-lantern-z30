# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""par_for shares row chunks between the caller and the worker task, or runs them once alone."""
import struct
import unittest

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import parallel as par

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, \
        UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

CODE = 0x10000000
GET = 0x10008000
STATE = 0x20000000
STATE_OFFSET = 0x104          # not 64-aligned: par_job aligns
LOG = 0x20008000              # [0] entries, then (begin, end, who) triples
STACK = 0x21000000
DONE = 0x30000000
STUBS = {
    par.EVENT_CREATE: 'movs r1,#5;str r1,[r0];bx lr;',
    par.TASK_BUILD: 'movs r3,#7;str r3,[r0];movs r0,#0;bx lr;',
    par.TASK_START: 'movs r0,#0;bx lr;',
    par.EVENT_POST: 'movs r0,#0;bx lr;',
    par.ZERO_FILL: 'cbz r1,zf_end;movs r2,#0;zf_lp:strb r2,[r0],#1;subs r1,#1;bne zf_lp;zf_end:bx lr;',
    par.RTOS_SLEEP: 'bx lr;',
}


def _fn(wake_at):
    """fn(arg=LOG, begin, end, who): log the chunk; the caller's wake_at-th chunk runs the worker
    callback to completion, as if the other core took every chunk left at that moment."""
    return (f'test_fn:push {{r4-r6,lr}};mov r4,r0;ldr r5,[r4];add r6,r4,#4;movs r12,#12;mla r6,r5,r12,r6;'
            'stmia r6,{r1-r3};adds r5,#1;str r5,[r4];'
            f'cmp r3,#0;bne fn_out;cmp r5,#{wake_at};bne fn_out;bl par_worker_cb;fn_out:pop {{r4-r6,pc}};')


@unittest.skipUnless(Uc, 'needs unicorn')
class ParallelTest(unittest.TestCase):
    def run_par(self, count, step, wake_at=2, build_rc=0, runs=1, busy=False):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, 0x10190000, 0x10210000, STATE, STACK - 0x10000, DONE, par.MS_CLOCK & ~0xFFF):
            u.mem_map(base, 0x10000)
        src = par.par_asm(GET, STATE_OFFSET) + _fn(wake_at)
        code = assemble(src, CODE, 0x2000)
        u.mem_write(CODE, code)
        u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
        for addr, stub in STUBS.items():
            if addr == par.TASK_BUILD and build_rc:
                stub = f'movs r0,#{build_rc};bx lr;'
            u.mem_write(addr & ~1, assemble(stub, addr & ~1, 64))
        fn = CODE + self.label(src, 'test_fn')
        job = (STATE + STATE_OFFSET + par.PAR_OFFSET + 63) & ~63
        results = []
        for _ in range(runs):
            u.mem_write(LOG, bytes(4))
            if busy:
                u.mem_write(job + par.P_BUSY, struct.pack('<I', 1))
            for reg, val in ((UC_ARM_REG_R0, fn | 1), (UC_ARM_REG_R1, LOG), (UC_ARM_REG_R2, count),
                             (UC_ARM_REG_R3, step), (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, DONE | 1)):
                u.reg_write(reg, val)
            u.emu_start(CODE | 1, DONE)
            n = struct.unpack('<I', u.mem_read(LOG, 4))[0]
            chunks = [struct.unpack_from('<3I', u.mem_read(LOG + 4 + 12 * i, 12)) for i in range(n)]
            results.append((u.reg_read(UC_ARM_REG_R0), chunks))
        word = lambda off: struct.unpack('<I', u.mem_read(job + off, 4))[0]
        return results, word

    @staticmethod
    def label(src, name):
        # Offset of a label: assemble everything before it.
        return len(assemble(src[:src.index(f'{name}:')] + 'nop;', CODE, 0x2000)) - 2

    def covered(self, chunks, count):
        rows = sorted(r for b, e, _ in chunks for r in range(b, e))
        self.assertEqual(rows, list(range(count)))

    def test_shared(self):
        (res, chunks), = self.run_par(100, 16, wake_at=2)[0][:1]
        self.covered(chunks, 100)
        # Caller: chunks 0 and 1, then the worker took the other five (the last one 4 rows).
        self.assertEqual([(b, e) for b, e, w in chunks if w == 0], [(0, 16), (16, 32)])
        self.assertEqual([(b, e) for b, e, w in chunks if w == 1], [(32, 48), (48, 64), (64, 80), (80, 96), (96, 100)])
        self.assertEqual(res, 5)

    def test_again_and_never_woken(self):
        results, word = self.run_par(50, 16, wake_at=99, runs=2)
        for res, chunks in results:
            self.covered(chunks, 50)
            self.assertEqual(res, 0)
            self.assertTrue(all(w == 0 for _, _, w in chunks))
        self.assertEqual(word(par.P_READY), 1)
        self.assertEqual(word(par.P_BUSY), 0)

    def test_alone(self):
        for kw, ready in ((dict(build_rc=3), 2), (dict(busy=True), 1)):
            with self.subTest(**kw):
                results, word = self.run_par(100, 16, **kw)
                self.assertEqual(results[0], (0, [(0, 100, 0)]))
                self.assertEqual(word(par.P_READY), ready)
        results, word = self.run_par(10, 16)          # one chunk: no worker needed or created
        self.assertEqual(results[0], (0, [(0, 10, 0)]))
        self.assertEqual(word(par.P_READY), 0)


if __name__ == '__main__':
    unittest.main()
