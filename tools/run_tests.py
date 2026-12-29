# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run unittest modules under tests/ in parallel, one subprocess per module.

Usage:
    python tools/run_tests.py [-j WORKERS] [-v] [test_module ...]
"""
import argparse
import concurrent.futures
import gzip
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / 'tests'

# Start the heaviest modules first so a slow module does not sit at the tail.
HEAVY_FIRST = (
    'test_af_log',
    'test_card_loader',
    'test_card',
    'test_imenu_page2',
    'test_imu_embedding',
    'test_fonts',
    'test_menu_framework',
    'test_shutter_sound',
    'test_fn_zebra',
    'test_film_grain',
    'test_tracking3d_boxes',
    'test_poke',
    'test_tracking3d',
    'test_af_frame_colour',
)

RAN_RE = re.compile(r'Ran (\d+) tests? in [\d.]+s')
SKIP_RE = re.compile(r'skipped=(\d+)')


def prewarm_asm_cache():
    """Build a temporary shared asm_cache.gz once so parallel worker subprocesses skip
    re-assembling identical Thumb-2 functions with Keystone."""
    fw = ROOT / 'Z_30_0120.bin'
    if not fw.is_file():
        return None
    sys.path.insert(0, str(ROOT / 'src'))
    try:
        from z30_extensions import assembly, card
        from z30_extensions.build import CARD_FEATURES, FULL_FEATURES, build
        from z30_extensions.container import extract_eg
        stock = extract_eg(fw.read_bytes())
        rec = {}
        assembly.recorder = rec
        try:
            resident = card.build_resident(stock)
            build(stock, [f for f in FULL_FEATURES if f not in CARD_FEATURES], menu_tab=True)
            card.build_card(stock, ['full'], resident, menu_tab=True)
        finally:
            assembly.recorder = None
        if not rec:
            return None
        fd, tmp_path = tempfile.mkstemp(prefix='wl-asm-cache-', suffix='.gz')
        os.close(fd)
        body = '\n'.join(f'{k} {v.hex()}' for k, v in sorted(rec.items())) + '\n'
        Path(tmp_path).write_bytes(gzip.compress(body.encode('ascii'), compresslevel=1))
        return tmp_path
    except Exception as error:  # noqa: BLE001 - best-effort speedup only, but say so: without it the run is far slower
        print(f'No shared assembly cache: {type(error).__name__}: {error}', flush=True)
        return None


def run_module(module: str, verbose: bool, asm_cache: str = ''):
    t0 = time.monotonic()
    cmd = [sys.executable, '-m', 'unittest', f'tests.{module}']
    if verbose:
        cmd.append('-v')
    # Test this checkout's src/, not a copy pip installed into site-packages (CI installs the
    # package non-editable; repository-only paths such as mods/ exist only next to src/).
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(p for p in (str(ROOT / 'src'), env.get('PYTHONPATH', '')) if p)
    if asm_cache and module != 'test_assembly_cache':
        env['WL_ASM_CACHE'] = asm_cache
    # One BLAS thread per worker: numpy defaults to spawning one thread per core, so N
    # parallel workers multiply into N*cores threads that spend most of their time
    # contending (a ~12s numerical fit measured ~3.5 minutes under 6-way parallelism).
    # Pinning each worker to a single thread keeps the jobs CPUs actually busy.
    for var in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        env.setdefault(var, '1')
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
    )
    dt = time.monotonic() - t0
    return module, proc.returncode, dt, proc.stdout, proc.stderr


def discover_modules(selected):
    if selected:
        return [m[:-3] if m.endswith('.py') else m for m in selected]
    all_mods = sorted(p.stem for p in TESTS_DIR.glob('test_*.py'))
    priority = {name: i for i, name in enumerate(HEAVY_FIRST)}
    return sorted(all_mods, key=lambda name: (priority.get(name, len(priority)), name))


def main():
    parser = argparse.ArgumentParser(description='Run unittest modules in parallel.')
    parser.add_argument('-j', '--jobs', type=int, default=os.cpu_count() or 4,
                        help='Number of parallel worker processes (default: CPU count)')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Pass -v to unittest and print output for all modules')
    parser.add_argument('modules', nargs='*', help='Optional specific test module names')
    parser.add_argument('--shard', metavar='I/N', help='Run only part I of N (1-based), e.g. 1/3')
    args = parser.parse_args()
    # Module output may hold characters a CI console's code page lacks.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')

    modules = discover_modules(args.modules)
    if args.shard:
        part, parts = (int(x) for x in args.shard.split('/'))
        if not 1 <= part <= parts:
            parser.error('--shard wants I/N with 1 <= I <= N')
        modules = modules[part - 1::parts]      # the heavy ones come first, so every part gets its share
    jobs = max(1, min(args.jobs, len(modules)))
    asm_cache = ''
    if len(modules) >= 10 and not os.environ.get('WL_ASM_CACHE'):
        t_warm = time.monotonic()
        asm_cache = prewarm_asm_cache() or ''
        if asm_cache:
            print(f'Pre-warmed shared assembly cache in {time.monotonic() - t_warm:.1f}s', flush=True)
    print(f'Running {len(modules)} test modules with {jobs} workers...', flush=True)

    t0 = time.monotonic()
    failures = []
    total_tests = 0
    total_skipped = 0

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(run_module, mod, args.verbose, asm_cache) for mod in modules]
            for fut in concurrent.futures.as_completed(futures):
                mod, rc, dt, out, err = fut.result()
                ran = 0
                skipped = 0
                m = RAN_RE.search(err)
                if m:
                    ran = int(m.group(1))
                    total_tests += ran
                sm = SKIP_RE.search(err)
                if sm:
                    skipped = int(sm.group(1))
                    total_skipped += skipped
                status = 'OK' if rc == 0 else f'FAIL (exit {rc})'
                skip_note = f', {skipped} skipped' if skipped else ''
                print(f'[{status:4s}] {dt:6.1f}s  {mod} ({ran} tests{skip_note})', flush=True)
                if rc != 0:
                    failures.append((mod, rc, out, err))
                elif args.verbose:
                    if out.strip():
                        print(out, end='', flush=True)
                    if err.strip():
                        print(err, end='', flush=True)
    finally:
        if asm_cache:
            try:
                os.unlink(asm_cache)
            except OSError:
                pass

    elapsed = time.monotonic() - t0
    if failures:
        print('\n' + '=' * 70, flush=True)
        for mod, rc, out, err in sorted(failures):
            print(f'FAILED MODULE: {mod} (exit {rc})', flush=True)
            print('-' * 70, flush=True)
            if out.strip():
                print(out, end='', flush=True)
            if err.strip():
                print(err, end='', flush=True)
            print('=' * 70, flush=True)

    summary = f'Ran {total_tests} tests across {len(modules)} modules in {elapsed:.1f}s'
    if total_skipped:
        summary += f' (skipped={total_skipped})'
    print(summary, flush=True)
    if failures:
        print(f'FAILED ({len(failures)} module(s) failed)', flush=True)
        return 1
    print('OK', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
