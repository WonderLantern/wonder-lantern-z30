#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Static check: no extension code stores into the firmware image (EG code, data and tail).

On the camera the whole EG range 0x10000000..0x13FFFFFF is privileged read-only
(docs/card-loader-probe.md: the boot page table maps it AP=101; the first 7 MiB run
from a DRAM copy that is mapped read-only too, the rest, the tail included, is the
flash itself). A store there is a permission fault: the task that makes it never
returns (photo-lut 9dab688: the IMU tick and the menu stored into buffers allocated
in the tail, the camera hung 3 s after power on and on MENU).

The check builds an image with assembly.placed collecting every function the build
assembles, disassembles each one (Capstone, Thumb), follows the constants it loads
into registers (movw/movt pairs, PC-relative literals, add/sub of an immediate, mov)
inside straight-line code and reports every store whose base register holds an
address in the read-only range. Card builds are not checked (the loader runs the
tail from RAM).

Usage: check_rom_writes.py --source Z_30_0120.bin [PRESET ...]   (default: full)
Exit status 1 with a list when it finds a store.
"""
import argparse
import sys
from pathlib import Path

ROM = (0x10000000, 0x14000000)


def _branch_targets(insns):
    targets = set()
    for i in insns:
        if i.group(1) or i.mnemonic.startswith(('b', 'cb')):   # jumps / calls
            for op in i.operands:
                if op.type == 2:   # IMM
                    targets.add(op.imm & ~1)
    return targets


def scan_function(address, code, read_word):
    """Return [(insn address, text, target)] of stores into ROM in one function."""
    import capstone
    from capstone import arm
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    md.detail = True
    insns = list(md.disasm(code, address))
    targets = _branch_targets(insns)
    # Registers loaded with one constant (a movw/movt pair) and never written otherwise keep
    # it across labels (a loop over a buffer: the base is set before the loop label).
    defs = {}
    for k, i in enumerate(insns):
        ops = i.operands
        m = i.mnemonic.split('.')[0]
        if ops and ops[0].type == arm.ARM_OP_REG and not m.startswith(('str', 'stm', 'cmp', 'cmn', 'tst', 'teq', 'push', 'b', 'cb')):
            if m in ('movw', 'movt') and ops[1].type == arm.ARM_OP_IMM:
                defs.setdefault(ops[0].reg, []).append((m, ops[1].imm))
            else:
                defs.setdefault(ops[0].reg, []).append(None)
        if m.startswith(('pop', 'ldm')):
            for op in ops:
                if op.type == arm.ARM_OP_REG:
                    defs.setdefault(op.reg, []).append(None)
    steady = {}
    for reg, d in defs.items():
        if len(d) == 2 and d[0] and d[1] and d[0][0] == 'movw' and d[1][0] == 'movt':
            steady[reg] = (d[1][1] << 16) | d[0][1]
    known = {}
    found = []
    stores = ('str', 'strb', 'strh', 'strd', 'stm', 'stmia', 'stmdb', 'stmea', 'strex', 'strexb', 'strexh')
    for i in insns:
        if i.address in targets:
            known = {r: v for r, v in steady.items() if r in known}
        m = i.mnemonic.split('.')[0]
        ops = i.operands
        base_mn = m.rstrip('s') if m not in ('mrs', 'msr', 'cps') else m
        if m.startswith(stores) and not m.startswith('strex') or m.startswith('strex'):
            mem = [op for op in ops if op.type == arm.ARM_OP_MEM]
            reg = mem[0].mem.base if mem else (ops[0].reg if m.startswith('stm') and ops else None)
            if reg in known:
                disp = mem[0].mem.disp if mem else 0
                target = (known[reg] + disp) & 0xFFFFFFFF
                if ROM[0] <= target < ROM[1]:
                    found.append((i.address, f'{i.mnemonic} {i.op_str}', target))
            if m.startswith('stm') and '!' in i.op_str and ops:
                known.pop(ops[0].reg, None)
            continue
        written = [op.reg for op in ops[:1] if op.type == arm.ARM_OP_REG]
        if m == 'movw' and len(ops) == 2 and ops[1].type == arm.ARM_OP_IMM:
            known[ops[0].reg] = ops[1].imm & 0xFFFF
        elif m == 'movt' and len(ops) == 2 and ops[1].type == arm.ARM_OP_IMM:
            r = ops[0].reg
            known[r] = ((ops[1].imm & 0xFFFF) << 16) | (known.get(r, 0) & 0xFFFF) if r in known else None
            if known[r] is None:
                del known[r]
        elif m == 'ldr' and len(ops) == 2 and ops[1].type == arm.ARM_OP_MEM and ops[1].mem.base == arm.ARM_REG_PC \
                and ops[1].mem.index == 0:
            word = read_word(((i.address + 4) & ~3) + ops[1].mem.disp)
            if word is None:
                known.pop(ops[0].reg, None)
            else:
                known[ops[0].reg] = word
        elif base_mn in ('add', 'sub', 'addw', 'subw') and len(ops) == 3 and ops[1].type == arm.ARM_OP_REG \
                and ops[2].type == arm.ARM_OP_IMM and ops[1].reg in known:
            sign = -1 if base_mn.startswith('sub') else 1
            known[ops[0].reg] = (known[ops[1].reg] + sign * ops[2].imm) & 0xFFFFFFFF
        elif base_mn in ('add', 'sub', 'addw', 'subw') and len(ops) == 2 and ops[1].type == arm.ARM_OP_IMM \
                and ops[0].reg in known:
            sign = -1 if base_mn.startswith('sub') else 1
            known[ops[0].reg] = (known[ops[0].reg] + sign * ops[1].imm) & 0xFFFFFFFF
        elif base_mn in ('add', 'sub') and len(ops) == 3 and all(op.type == arm.ARM_OP_REG for op in ops) \
                and (ops[1].reg in known or (base_mn == 'add' and ops[2].reg in known)):
            # constant base + register index: still a pointer into the same buffer
            base_value = known.get(ops[1].reg, known.get(ops[2].reg))
            if ROM[0] <= base_value < ROM[1]:
                known[ops[0].reg] = base_value
            else:
                known.pop(ops[0].reg, None)
        elif m == 'mov' and len(ops) == 2 and ops[1].type == arm.ARM_OP_REG and ops[1].reg in known:
            known[ops[0].reg] = known[ops[1].reg]
        elif m in ('bl', 'blx'):
            for r in (arm.ARM_REG_R0, arm.ARM_REG_R1, arm.ARM_REG_R2, arm.ARM_REG_R3, arm.ARM_REG_R12, arm.ARM_REG_LR):
                known.pop(r, None)
        elif m.startswith(('ldm', 'pop')):
            for op in ops:
                if op.type == arm.ARM_OP_REG:
                    known.pop(op.reg, None)
        elif m.startswith('ldr') and ops and ops[0].type == arm.ARM_OP_REG:
            known.pop(ops[0].reg, None)
            if m.startswith('ldrd') and len(ops) > 1 and ops[1].type == arm.ARM_OP_REG:
                known.pop(ops[1].reg, None)
        else:
            for r in written:
                known.pop(r, None)
        # Conditional (IT-block) definitions are not tracked as constants.
        if i.mnemonic.endswith(('eq', 'ne', 'lt', 'gt', 'le', 'ge', 'hi', 'lo', 'hs', 'ls', 'mi', 'pl', 'cc', 'cs')) \
                and written and m not in ('movw', 'movt'):
            for r in written:
                known.pop(r, None)
    return found


def check(source, presets=('full',)):
    """Build presets with function recording; return (report, findings)."""
    from z30_extensions import assembly
    from z30_extensions.build import build
    assembly.placed = []
    try:
        image, report = build(source, list(presets))
        placed = list(assembly.placed)
    finally:
        assembly.placed = None
    base = 0x10020000
    data = image if isinstance(image, (bytes, bytearray)) else Path(image).read_bytes()

    def read_word(address):
        offset = address - base
        if 0 <= offset <= len(data) - 4:
            return int.from_bytes(data[offset:offset + 4], 'little')
        return None
    findings = []
    seen = set()
    covered = []
    for address, raw in placed:
        if (address, raw) in seen:
            continue
        seen.add((address, raw))
        covered.append((address, address + len(raw)))
        for hit in scan_function(address, bytes(raw), read_word):
            findings.append((address,) + hit)
    # Everything else in the tail (compiled C payloads, tables) is swept linearly; data
    # decoded as code can show up here, so these are listed apart for review.
    payload = []
    start = int(report['append_address'], 16)
    end = base + len(data)
    covered.sort()
    gaps, cursor = [], start
    for a, b in covered:
        if a > cursor:
            gaps.append((cursor, a))
        cursor = max(cursor, b)
    if cursor < end:
        gaps.append((cursor, end))
    for a, b in gaps:
        a = (a + 1) & ~1
        if b - a < 4:
            continue
        for hit in scan_function(a, data[a - base:b - base], read_word):
            payload.append((a,) + hit)
    report['_rom_write_payload_findings'] = payload
    return report, sorted(set(findings))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('presets', nargs='*', default=['full'])
    a = p.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from z30_extensions.container import extract_eg
    supplied = a.source.read_bytes()
    try:
        source = extract_eg(supplied)
    except Exception:
        source = supplied
    report, findings = check(source, a.presets or ['full'])
    for function, at, text, target in findings:
        print(f'function {function:#x}: {at:#x} {text} -> {target:#x} (read-only EG range)')
    for region, at, text, target in report['_rom_write_payload_findings']:
        print(f'payload/data {region:#x}: {at:#x} {text} -> {target:#x} (review)')
    print(f'{len(findings)} store(s) into the read-only EG range')
    return 1 if findings else 0


if __name__ == '__main__':
    raise SystemExit(main())
