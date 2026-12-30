# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Map how much of the Z30 C 1.20 EG code the project has looked at.

Finds functions heuristically (Thumb/ARM BL targets plus push prologues),
labels them by the source-file names (`*.c`) their literal pools refer to,
then marks every function whose address appears in the project's notes,
disassembly or source. Read-only; prints JSON for docs/eg-coverage.md.

    python tools/eg_coverage.py --source Z_30_0120.bin --out build/eg_coverage.json
"""
import argparse
import bisect
import collections
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.container import extract_eg  # noqa: E402

BASE = 0x10020000
CODE = (0x10020000, 0x10700000)
# Notes, disassembly and code only: machine traces (.json/.log/.txt) list
# addresses incidentally and would overstate what was studied.
TEXT_SUFFIXES = {'.md', '.asm', '.py', '.c', '.h', '.s', '.S'}
ADDR_RE = re.compile(r'(?<![0-9A-Za-z])(?:0x)?(1[0-6][0-9A-Fa-f]{6})(?![0-9A-Za-z])')
SKIP_DIRS = {'.git', '__pycache__', 'node_modules', 'dist', 'bdist.win-amd64'}


def thumb_bl(hw1, hw2, pc):
    if hw1 & 0xF800 != 0xF000 or hw2 & 0xC000 != 0xC000:
        return None
    s = (hw1 >> 10) & 1
    j1, j2 = (hw2 >> 13) & 1, (hw2 >> 11) & 1
    i1, i2 = 1 - (j1 ^ s), 1 - (j2 ^ s)
    off = (s << 24) | (i1 << 23) | (i2 << 22) | ((hw1 & 0x3FF) << 12) | ((hw2 & 0x7FF) << 1)
    if s:
        off -= 1 << 25
    target = pc + 4 + off
    if hw2 & 0x1000:          # BL -> Thumb
        return target, 'T'
    return target & ~3, 'A'   # BLX -> ARM


def is_thumb_prologue(eg, addr):
    o = addr - BASE
    if o < 0 or o + 4 > len(eg):
        return False
    hw = struct.unpack_from('<H', eg, o)[0]
    if hw & 0xFF00 in (0xB500, 0xB400) and hw & 0xFF:
        return True
    hw2 = struct.unpack_from('<H', eg, o + 2)[0]
    return hw == 0xE92D and hw2 & 0x4000 != 0


def is_arm_prologue(eg, addr):
    o = addr - BASE
    if o < 0 or o + 4 > len(eg) or addr & 3:
        return False
    w = struct.unpack_from('<I', eg, o)[0]
    return w & 0xFFFF4000 == 0xE92D4000


def find_functions(eg):
    end = min(CODE[1], BASE + len(eg)) - BASE
    calls = collections.Counter()
    kinds = {}
    halfs = struct.unpack_from(f'<{end // 2}H', eg, 0)
    for i in range(len(halfs) - 1):
        r = thumb_bl(halfs[i], halfs[i + 1], BASE + i * 2)
        if r and CODE[0] <= r[0] < CODE[1]:
            calls[r[0]] += 1
            kinds[r[0]] = r[1]
    for i in range(0, end - 3, 4):
        w = struct.unpack_from('<I', eg, i)[0]
        if w >> 24 in (0xEB, 0xFA):           # ARM BL / BLX(imm)
            off = (w & 0xFFFFFF)
            if off & 0x800000:
                off -= 1 << 24
            t = BASE + i + 8 + off * 4
            thumb = w >> 24 == 0xFA
            if thumb:
                t += ((w >> 24) & 1) * 2
            if CODE[0] <= t < CODE[1]:
                calls[t] += 1
                kinds[t] = 'T' if thumb else 'A'
    funcs = {}
    for t, n in calls.items():
        ok = is_thumb_prologue(eg, t) if kinds[t] == 'T' else is_arm_prologue(eg, t)
        if ok or n >= 3:
            funcs[t] = (kinds[t], n)
    return funcs


def source_names(eg):
    """Map address of each '*.c' string to its name."""
    names = {}
    for m in re.finditer(rb'[A-Za-z0-9_\-./\\]{2,80}\.(?:c|cpp)\x00', eg):
        name = m.group()[:-1].decode('ascii', 'replace').replace('\\', '/').split('/')[-1]
        names[BASE + m.start()] = name
    return names


def label_functions(eg, starts, names):
    end = min(CODE[1], BASE + len(eg)) - BASE
    labels = collections.defaultdict(collections.Counter)
    for i in range(0, end - 3, 4):
        w = struct.unpack_from('<I', eg, i)[0]
        if w in names:
            j = bisect.bisect_right(starts, BASE + i) - 1
            if j >= 0:
                labels[starts[j]][names[w]] += 1
    return {f: c.most_common(1)[0][0] for f, c in labels.items()}


def scan_mentions(roots):
    found = collections.defaultdict(set)   # addr -> {group}
    for group, root in roots:
        if not root.exists():
            continue
        for path in root.rglob('*'):
            if any(p in SKIP_DIRS for p in path.parts) or not path.is_file():
                continue
            if path.suffix not in TEXT_SUFFIXES or path.stat().st_size > 20_000_000:
                continue
            try:
                text = path.read_text('utf-8', errors='ignore')
            except OSError:
                continue
            for m in ADDR_RE.finditer(text):
                a = int(m.group(1), 16)
                if CODE[0] <= a < CODE[1]:
                    found[a].add(group)
                    found[a].add('kind:' + ('notes' if path.suffix == '.md' else 'asm' if path.suffix in ('.asm', '.s', '.S') else 'code'))
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=ROOT / 'Z_30_0120.bin')
    ap.add_argument('--out', type=Path, default=ROOT / 'build' / 'eg_coverage.json')
    args = ap.parse_args()
    eg = extract_eg(args.source.read_bytes())
    funcs = find_functions(eg)
    starts = sorted(funcs)
    labels = label_functions(eg, starts, source_names(eg))
    parent = ROOT.parent
    roots = [('src', ROOT / 'src'), ('mods', ROOT / 'mods'), ('sdk', ROOT / 'sdk'),
             ('docs', ROOT / 'docs'), ('research', ROOT / 'research'), ('tools', ROOT / 'tools'),
             ('analysis', ROOT / 'analysis'), ('old-analysis', parent / 'analysis'),
             ('qemu', parent / 'z30-qemu' / 'docs'), ('qemu', parent / 'z30-qemu' / 'tools')]
    mentions = scan_mentions(roots)
    touched = collections.defaultdict(set)
    for a, groups in mentions.items():
        j = bisect.bisect_right(starts, a) - 1
        if j >= 0:
            touched[starts[j]] |= groups
    # Every function inherits the nearest preceding label within its module run.
    run_label, mod_of = None, {}
    for f in starts:
        run_label = labels.get(f, run_label)
        mod_of[f] = run_label or '(unlabelled)'
    modules = collections.defaultdict(lambda: {'functions': 0, 'touched': 0, 'patched': 0, 'lo': None, 'hi': None})
    for f in starts:
        m = modules[mod_of[f]]
        m['functions'] += 1
        m['touched'] += f in touched
        m['patched'] += 'src' in touched.get(f, ())
        m['lo'] = f if m['lo'] is None else min(m['lo'], f)
        m['hi'] = f if m['hi'] is None else max(m['hi'], f)
    bins = collections.defaultdict(lambda: [0, 0, 0])
    for f in starts:
        b = (f - BASE) // 0x80000
        bins[b][0] += 1
        bins[b][1] += f in touched
        bins[b][2] += 'src' in touched.get(f, ())
    groups = collections.Counter(g for gs in touched.values() for g in gs)
    out = {
        'functions': len(starts),
        'touched': len(touched),
        'patched_or_hooked': sum('src' in g for g in touched.values()),
        'labelled_functions': len(labels),
        'distinct_mentioned_addresses': len(mentions),
        'touched_by_group': dict(groups),
        'bins_512k': {hex(BASE + b * 0x80000): v for b, v in sorted(bins.items())},
        'modules': {k: {**v, 'lo': hex(v['lo']), 'hi': hex(v['hi'])} for k, v in
                    sorted(modules.items(), key=lambda kv: -kv[1]['functions'])},
        'touched_functions': {hex(f): {'module': mod_of[f], 'groups': sorted(g)} for f, g in sorted(touched.items())},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1, ensure_ascii=False), 'utf-8')
    print(json.dumps({k: out[k] for k in ('functions', 'touched', 'patched_or_hooked', 'labelled_functions',
                                          'distinct_mentioned_addresses', 'touched_by_group', 'bins_512k')}, indent=1))


if __name__ == '__main__':
    main()
