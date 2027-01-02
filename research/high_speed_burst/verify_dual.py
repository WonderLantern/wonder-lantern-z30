# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise both paths in the same relocated SD image."""

import exposure
import verify_arm
import verify_finder
import verify_drive
from compile_core import PROFILES, check
from link_v89 import CORE, read_core


class Bench(verify_arm.Bench):
    def arm(self):
        super().arm()
        for key, value in ((0x188C, 0), (0x181A, 3), (8, 0)):
            self.cx.seed(key, value)
        self.put(self.base + self.symbols['burst_ctl'], self.symbols['burst_mode'], 0, verify_arm.STATE)


def verify(stock, drive, pkg, folder, layout):
    reports = {}
    rows = exposure.samples(stock, drive)
    for mode, (name, (lines, limit, _)) in enumerate(PROFILES.items(), 1):
        offset = layout['offsets'][name]
        code, raw = read_core(folder / name)
        check(pkg.tail[offset : offset + len(code)] == code, 'Core changed after linking')
        symbols = {k: s + offset - CORE for k, s in raw.items()}
        symbols.update(burst_ctl=layout['control'], burst_mode=mode, burst_start=offset)
        print('replaying', name, flush=True)
        tests = verify_arm.verify(stock, drive, pkg, symbols, lines, limit, rows, bench_type=Bench)
        if name == 'C20':
            bench = Bench(stock, drive, pkg, symbols, lines)
            bench.install_stubs(pkg)
            for budget in (72, 73):
                tests['capture'][f'c20_retired_{budget}'] = bench.capture(
                    rows[1920], limit, 'early_h_plus', retire_budget=budget, target=limit
                )
        tests['finder'] = verify_finder.verify(stock, pkg, symbols)
        tests['drive'] = verify_drive.verify(stock, pkg, symbols)
        reports[name] = tests
    from verify_selector import exercise

    reports['selector'] = exercise(stock, pkg, layout, raw)
    return reports
