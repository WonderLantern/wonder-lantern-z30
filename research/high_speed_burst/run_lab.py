# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Validate two locally compiled v89 variants before exporting either standalone candidate."""

import argparse
import json
from pathlib import Path

import exposure
import drive_guard
import scenarios
import telemetry
import verify_arm
import verify_drive
import verify_finder
from compile_core import KIT_SHA, PROFILES, check, digest, read_kit
from link_v89 import ROOT, card, load_in_unicorn, read_core, relink
from z30_extensions import restore_check


def run(a):
    kit = read_kit(a.zip)
    stock = a.eg.read_bytes()
    drive = a.drive.read_bytes()
    resident = card.load_resident(a.resident / card.RESIDENT_NAME, a.resident / card.REPORT_NAME)
    baseline = telemetry.summarize(kit['evidence/C3B015.BIN'])
    rows = exposure.samples(stock, drive)
    checks = restore_check.check_resident(stock, resident.image, resident.report)
    check(checks.ok, checks.problems)
    orig = card.parse(kit['bin/WL.PATCH'])
    report = dict(
        camera_verified=False,
        source_zip_sha256=KIT_SHA,
        stock_sha256=digest(stock),
        drive_sha256=digest(drive),
        resident_sha256=digest(resident.image),
        resident_id=hex(resident.identity),
        resident_restore=checks.describe(),
        v89_loader=load_in_unicorn(resident, orig),
        v89_batch15=baseline,
        controller_replay=scenarios.run(*read_core(a.out / 'model'), baseline),
        profiles={},
    )
    exports = {}
    for name, (lines, limit, tag) in PROFILES.items():
        code, syms = read_core(a.out / name)
        pkg, linked = relink(kit['bin/WL.PATCH'], name, code, syms)
        blob = card.pack(pkg)
        if a.usb:
            from usb_variant import usb_build

            blob = usb_build(resident, blob)
            pkg = card.parse(blob)
        if tag in telemetry.GUARDED:
            blob = card.pack(drive_guard.attach(pkg))
            pkg = card.parse(blob)
        checked = card._restore_check(stock, resident, pkg, [], False)
        loaded = load_in_unicorn(resident, pkg)
        tests = verify_arm.verify(stock, drive, pkg, syms, lines, limit, rows)
        if tag in telemetry.FINDER:
            tests['finder'] = verify_finder.verify(stock, pkg, syms)
        if tag in telemetry.GUARDED:
            tests['drive'] = verify_drive.verify(stock, pkg, syms)
        hz = 72e6 / (490 * lines)
        deadline = ((lines * 980 + 1) // 3 - 960) / 48000
        info = dict(
            build=hex(tag),
            camera_verified=False,
            ceiling=limit,
            lines=lines,
            theoretical_fps=hz,
            ack_deadline_ms=deadline,
            margin_if_v89_ack_ms=deadline - baseline['ack_after_last_ms'],
            sustained_mb_s_at_sample_size=baseline['mean_bytes'] * hz / 1e6,
            core_bytes=len(code),
            patch_bytes=len(blob),
            sha256=digest(blob),
            restore=checked,
            **linked,
            **loaded,
            **tests,
        )
        report['profiles'][name] = info
        exports[a.out / name / 'Z30' / 'WL.PATCH'] = blob
    for path, blob in exports.items():
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(blob)
        check(path.read_bytes() == blob, 'Patch readback mismatch')
        print(path, digest(blob))
    (a.out / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('Saved offline results to', a.out / 'report.json')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('zip', type=Path)
    p.add_argument('out', type=Path, help='Same output folder as compile_core.py')
    p.add_argument('--usb', action='store_true', help='Enable the optional WL.DEV USB test interface')
    p.add_argument('--eg', type=Path, default=ROOT / 'build/expeed6/eg.bin')
    p.add_argument('--drive', type=Path, default=ROOT / 'build/research/cmos-dump-camera/drive-data.bin')
    p.add_argument('--resident', type=Path, default=ROOT / 'build/kit-cmos-window42')
    run(p.parse_args())


if __name__ == '__main__':
    main()
