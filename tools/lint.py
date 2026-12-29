# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the lint and format checks that CI runs (settings: [tool.ruff] in pyproject.toml).

Lint covers every Python file. Format covers only the files added since FORMAT_BASE: the older
ones keep their layout, so that blame stays useful and open branches still merge.

Usage:
    python tools/lint.py [--fix]
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The last commit before the format check existed. Moving it forward exempts more files.
FORMAT_BASE = 'c415c5807d75c7f0c19260e3e540b7e4a714ecb2'


def git_paths(*args):
    cmd = ['git', '-c', 'core.safecrlf=false', *args, '-z', '--', '*.py']  # safecrlf: no line-ending warnings
    out = subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout
    return {p for p in out.decode('utf-8').split('\0') if p}


def new_files():
    """Python files FORMAT_BASE does not have, committed or not. A renamed old file is not new."""
    added = git_paths('diff', '--name-only', '--diff-filter=A', '-M', '-l0', FORMAT_BASE)
    untracked = git_paths('ls-files', '--others', '--exclude-standard')
    return sorted(p for p in added | untracked if (ROOT / p).is_file())


def ruff(*args):
    return subprocess.run([sys.executable, '-m', 'ruff', *args], cwd=ROOT).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--fix', action='store_true', help='apply the safe lint fixes and format the new files')
    args = parser.parse_args()

    if subprocess.run([sys.executable, '-m', 'ruff', '--version'], stdout=subprocess.DEVNULL).returncode:
        sys.exit("ruff is not installed: python -m pip install -e '.[dev]'")
    base = subprocess.run(['git', 'cat-file', '-e', FORMAT_BASE + '^{commit}'], cwd=ROOT, stderr=subprocess.DEVNULL)
    if base.returncode:
        sys.exit(f'Commit {FORMAT_BASE[:7]} is not in this clone: git fetch --unshallow')

    failed = ruff('check', *(['--fix'] if args.fix else []), '.')
    files = new_files()
    if files:
        failed |= ruff('format', *([] if args.fix else ['--diff']), *files)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
