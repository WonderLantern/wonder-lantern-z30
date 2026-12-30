# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay MF05 to MF07 camera logs (tools/mf_log.py) through the shared rangefinder's own code.

Prints one line per half-press, and how often three readings in a row within 17000 would have
confirmed there without looking at the grade. Usage: python tools/replay_mf_rangefinder.py LOG...
"""

import struct
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.features.photo import mf_rangefinder_payload as payload

NAMES = ('invalid', 'weak', 'out', 'pending', 'confirmed', 'busy')
CYCLE = struct.Struct('<25I')
SAMPLE = struct.Struct('<3Ii2I')


class Judge:
    """mf_evaluate in Unicorn: one published sample, updated by one cycle after the other."""

    CODE, DATA, STACK, END = 0xC5000000, 0xC5010000, 0xC5020000, 0xC5030000

    def __init__(self):
        from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB

        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.mem_map(self.CODE, 0x40000)
        self.u.mem_write(self.CODE, payload.CODE)

    def feed(self, cycle):
        from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

        self.u.mem_write(self.DATA + 64, CYCLE.pack(*cycle))
        registers = (UC_ARM_REG_R0, self.DATA), (UC_ARM_REG_R1, self.DATA + 64), (UC_ARM_REG_LR, self.END | 1)
        for register, value in (*registers, (UC_ARM_REG_SP, self.STACK)):
            self.u.reg_write(register, value)
        self.u.emu_start((self.CODE + payload.EVALUATE) | 1, self.END, count=10000)
        sample = SAMPLE.unpack(self.u.mem_read(self.DATA, SAMPLE.size))
        assert self.u.reg_read(UC_ARM_REG_R0) == sample[5]
        return sample


def cycles(blob):
    """(half-press word, struct mf_cycle) of every measurement in a log, once each."""
    if blob[:4] not in (b'MF05', b'MF06', b'MF07'):
        raise ValueError('Needs an MF05, MF06 or MF07 log: earlier ones ran without the trial tolerance')
    last = 0
    for at in range(32, len(blob), 256 if blob[:4] == b'MF05' else 1024):
        r = struct.unpack_from('<64I', blob, at)
        if not r[9] or r[9] == last or r[36] != r[60] or r[36] & 1:
            continue
        last = r[9]
        view = not r[2] & 0xFFFF00FF and 1 <= r[2] >> 8 & 255 <= 2 and not r[30] & 3
        same = not r[29] and r[9] == r[61] and r[31] == r[62] and r[12] == r[15] and r[5] == r[20]
        usable = int(view and same and not r[33] and not r[34])
        stage = r[37:40] + (r[41],) + r[43:48] + r[51:54]
        yield r[3], (usable, r[9], r[40], r[10], r[31], r[15], r[20], r[16], r[11], r[21], *r[17:20], *stage)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for path in sys.argv[1:]:
        judge, parts, was, near = Judge(), [], 1, 0
        for half, cycle in cycles(Path(path).read_bytes()):
            if not parts or (half and not was):
                parts.append((cycle[3], Counter()))
            was = half
            sample, count = judge.feed(cycle), parts[-1][1]
            count[NAMES[sample[5]]] += 1
            near = near + 1 if (cycle[5] + 17000) & 0xFFFFFFFF <= 34000 else 0
            count['ungraded'] += near >= 3
            count['ungraded, weak'] += near >= 3 and cycle[6] == 2
        print(path)
        for start, count in parts:
            print(f'  {(start - parts[0][0]) / 1000:7.3f} s', dict(count))


if __name__ == '__main__':
    main()
