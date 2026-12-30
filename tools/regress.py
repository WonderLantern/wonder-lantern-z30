# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One-command regression: run the test modules in parallel and compare with the baseline.

    python tools/regress.py              # everything (fast + slow modules)
    python tools/regress.py --fast       # only the fast set (no whole-firmware Unicorn/QEMU modules)
    python tools/regress.py -k imenu     # modules whose name contains "imenu"
    python tools/regress.py --times      # also print the time of each module
    python tools/regress.py --update-baseline   # accept the current failures as the baseline

Each test module runs in its own process (``-j`` at a time) with PYTHONPATH=src and
PYTHONUTF8=1. The result lists every failing / erroring test; failures that are not in
tests/regress_baseline.json are NEW and make the exit status 1 (the baseline is empty: the
suite is expected to pass). Tests that pass but are listed in the baseline are reported as
fixed, so the baseline can be shrunk with --update-baseline.

The slow set is SLOW below: modules that build whole firmware images and run them under
Unicorn / QEMU, measured at more than ~25 s each with 12 in parallel. Re-measure with --times after big changes.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
BASELINE = TESTS / 'regress_baseline.json'

# Modules taking more than ~25 s when run 12 at a time (tools/regress.py --times): they
# build whole firmware images and run them under Unicorn.
SLOW = frozenset({
    'test_card_loader', 'test_af_log', 'test_imenu_page2', 'test_card', 'test_imu_embedding', 'test_fonts',
    'test_af_tracker_module', 'test_af_tracker_zmod', 'test_menu_framework', 'test_mod_set', 'test_mod_sdk',
    'test_imenu_lut_name_and_freezes', 'test_level_log', 'test_cardet', 'test_qnn_bench', 'test_ready_banner',
    # The card mod framework is frozen (2026-12-08, docs/card-mod-sdk-plan.md): its modules
    # stay out of --fast whatever they take.
    'test_mod_tools',
})


def modules():
    return sorted(p.stem for p in TESTS.glob('test_*.py'))


class Recorder(unittest.TextTestResult):
    """Collects (test id, outcome, detail) for the worker's JSON report."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.records.append((test.id(), 'ok', ''))

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.records.append((test.id(), 'FAIL', self.failures[-1][1]))

    def addError(self, test, err):
        super().addError(test, err)
        self.records.append((test.id(), 'ERROR', self.errors[-1][1]))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.records.append((test.id(), 'skip', reason))

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.records.append((test.id(), 'ok', 'expected failure'))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.records.append((test.id(), 'FAIL', 'unexpected success'))


def worker(module, out):
    """Run one test module in this process and write its records to OUT (JSON)."""
    sys.path[:0] = [str(TESTS), str(ROOT), str(ROOT / 'src')]   # some tests import tests.<module>
    os.chdir(ROOT)
    start = time.monotonic()
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
        with open(os.devnull, 'w') as sink:
            result = unittest.TextTestRunner(stream=sink, resultclass=Recorder, verbosity=0).run(suite)
        records = result.records
    except Exception as error:      # an import error: the whole module fails
        records = [(module, 'ERROR', f'{type(error).__name__}: {error}')]
    Path(out).write_text(json.dumps(dict(module=module, seconds=time.monotonic() - start, records=records)),
                         encoding='utf-8')


def run_module(module, timeout):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'result.json'
        env = dict(os.environ, PYTHONUTF8='1', PYTHONPATH=os.pathsep.join(
            filter(None, [str(ROOT / 'src'), os.environ.get('PYTHONPATH')])))
        start = time.monotonic()
        try:
            proc = subprocess.run([sys.executable, __file__, '--worker', module, str(out)], cwd=ROOT, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
            log = proc.stdout.decode('utf-8', 'replace')
        except subprocess.TimeoutExpired:
            return dict(module=module, seconds=time.monotonic() - start,
                        records=[(module, 'ERROR', f'timed out after {timeout} s')])
        if not out.exists():
            return dict(module=module, seconds=time.monotonic() - start,
                        records=[(module, 'ERROR', f'worker exited with {proc.returncode}:\n{log[-4000:]}')])
        return json.loads(out.read_text(encoding='utf-8'))


def load_baseline():
    return set(json.loads(BASELINE.read_text(encoding='utf-8'))) if BASELINE.exists() else set()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--fast', action='store_true', help='only the modules not in SLOW')
    parser.add_argument('--slow', action='store_true', help='only the modules in SLOW')
    parser.add_argument('-k', dest='keyword', action='append', default=[],
                        help='only modules whose name contains this (repeatable)')
    parser.add_argument('-j', '--jobs', type=int, default=min(os.cpu_count() or 4, 12))
    parser.add_argument('--timeout', type=int, default=1800, help='seconds per module')
    parser.add_argument('--times', action='store_true', help='print the time of each module')
    parser.add_argument('-v', '--verbose', action='store_true', help='print the traceback of each failure')
    parser.add_argument('--update-baseline', action='store_true',
                        help='write the current failures as tests/regress_baseline.json')
    parser.add_argument('--json', help='also write the full result to this file')
    parser.add_argument('--worker', nargs=2, metavar=('MODULE', 'OUT'), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        return worker(*args.worker)

    selected = [m for m in modules()
                if (not args.fast or m not in SLOW) and (not args.slow or m in SLOW)
                and (not args.keyword or any(k in m for k in args.keyword))]
    if not selected:
        parser.error('no test module selected')
    unknown = SLOW - set(modules())
    if unknown:
        print(f'warning: SLOW lists missing modules: {", ".join(sorted(unknown))}')
    print(f'Running {len(selected)} test modules, {args.jobs} at a time ...', flush=True)
    start = time.monotonic()
    # The slowest modules first, so the run does not end waiting on one of them.
    order = sorted(selected, key=lambda m: m not in SLOW)
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda m: run_module(m, args.timeout), order))
    wall = time.monotonic() - start

    records = [r for result in results for r in result['records']]
    counts = {k: sum(1 for _, outcome, _ in records if outcome == k) for k in ('ok', 'FAIL', 'ERROR', 'skip')}
    failing = {test: (outcome, detail) for test, outcome, detail in records if outcome in ('FAIL', 'ERROR')}
    baseline = load_baseline()
    ran = {test for test, _, _ in records}
    new = sorted(set(failing) - baseline)
    known = sorted(set(failing) & baseline)
    fixed = sorted(t for t in baseline - set(failing) if t in ran)

    if args.times:
        print('\nModule times:')
        for result in sorted(results, key=lambda r: -r['seconds']):
            tag = 'slow' if result['module'] in SLOW else 'fast'
            print(f"  {result['seconds']:7.1f} s  {tag}  {result['module']}  ({len(result['records'])} tests)")
    for title, tests in (('NEW failures', new), ('Known failures (baseline)', known), ('Fixed (in baseline, now passing)', fixed)):
        if tests:
            print(f'\n{title}:')
            for test in tests:
                outcome = failing.get(test, ('ok', ''))[0]
                print(f'  {outcome:5} {test}')
                if args.verbose and test in failing:
                    print('        ' + failing[test][1].rstrip().replace('\n', '\n        '))
    print(f"\n{len(records)} tests in {len(selected)} modules, {wall:.1f} s: {counts['ok']} ok, "
          f"{counts['FAIL']} failed, {counts['ERROR']} errors, {counts['skip']} skipped; "
          f"{len(new)} new failure(s), {len(fixed)} fixed")
    if args.json:
        Path(args.json).write_text(json.dumps(dict(results=results, new=new, fixed=fixed), indent=1), encoding='utf-8')
    if args.update_baseline:
        BASELINE.write_text(json.dumps(sorted(failing), indent=1) + '\n', encoding='utf-8', newline='\n')
        print(f'Baseline written: {len(failing)} failing test(s) in {BASELINE.relative_to(ROOT)}')
        return 0
    print('PASS' if not new else 'FAIL')
    return 1 if new else 0


if __name__ == '__main__':
    sys.exit(main())
