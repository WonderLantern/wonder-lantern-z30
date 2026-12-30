# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Bounded LCD timing experiment for the Z30 C1.20 WL 2.5 test loader.

Three checked callback pointers. No display writes, no queue operations by the
observer. The two single-producer streams stop independently and never wrap.
"""
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions import card
from z30_extensions.assembly import assemble, constant as c, invoke
from gr1_native_contracts import Driver, CTX, require, extract_eg
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_PC, UC_ARM_REG_SP

RID = 0x6926A9DF
IRQ, WORKER = 0x1029F165, 0x10283DE5
SITES = ((0xC18014F4, IRQ, 0), (0x1069DC50, WORKER, 256), (0x1069DC98, WORKER, 256))
N = 128
HEADER = 1024
IRQ_LOG = HEADER + 64
TASK_LOG = IRQ_LOG + 16*N
SIZE = TASK_LOG + 128*N
MAGIC = b'GR1T'
OUT = ROOT / 'output' / 'gr1-timing'
FIELDS = ('tick', 'high', 'gate', 'gr0_mask', 'gr1_mask', 'gr0_queue', 'gr1_queue',
          'gr0_next', 'gr0_submitted', 'gr0_current', 'gr1_next', 'gr1_submitted',
          'gr1_current', 'gr1_registered', 'gr1_upper', 'event')


# Marker mask bit tested by the sparse task skip. gr1_marker.use_region sets it.
MARKER_BIT = 2

DETAIL = dict(gr0_status=0x20146100, gr1_status=0x20147100, gr0_format=0x20146200,
              gr1_format=0x20147200, gr1_canvas=0x20147204, priority=0x20145480,
              size5=0x20147414, color5=0x20147490, alpha5=0x201474D4,
              stride5=0x20147514, alpha_stride5=0x20147554, position5=0x20147594,
              gr0_alpha0=0x201464C0, gr0_size0=0x20146400, gr0_color=0x20146440,
              gr1_color=0x20147440)


def code(base, detail=False, *, marker=False, sparse=False):
    # IRQ argument points to the original context and already-acknowledged status.
    # No CPU/OS lock, allocator, disk access or MMIO read in the IRQ observer.
    irq = f'''
        push {{r0-r5}}
        {c('r4', base+HEADER)}
        ldr r5,[r4,#4]
        cmp r5,#{N}
        bhs pass_irq
        mrrc p15,#0,r2,r3,c14
        add.w r0,r4,r5,lsl #4
        strd r2,r3,[r0,#64]
        ldr r2,[r1,#4]
        str r2,[r0,#72]
        {c('r2', 0xC1808170)}
        ldrb r2,[r2,#1]
        str r2,[r0,#76]
        dmb sy
        adds r5,#1
        str r5,[r4,#4]
    pass_irq:
        pop {{r0-r5}}
        {c('r12', IRQ)}
        bx r12
    '''
    # Only read LCD registers while the known LCD context is active.
    # An unchanged gate sample is not evidence of a hardware latch.
    fields = [(0x20145224, 'ldr'), (0x201465C0, 'ldr'), (0x201475C0, 'ldr'),
              (0xC1D5D168, 'ldr'), (0xC1D5E17C, 'ldr'),
              (0xC1D572C0, 'ldr'), (0xC1D572D4, 'ldr'), (0xC1D572E0, 'ldr'),
              (0xC1D572C4, 'ldr'), (0xC1D572D8, 'ldr'), (0xC1D572E4, 'ldr'),
              (0xC1D616A1, 'ldrb'), (0xC1D87D88, 'ldr')]
    if detail:
        fields.extend((a, 'ldr') for a in DETAIL.values())
    snapshot = ''.join(f"{c('r2', a)} {op} r3,[r2]; str r3,[r6,#{i*4}];"
                       for i, (a, op) in zip([*range(2,15), *range(16,32)], fields))
    after_worker = invoke(base+0x8D00) if marker else ''
    # In the longer marker run only every eighth task is sampled. The IRQ
    # stream remains a short, independent reference and is not paired by index.
    skip = f'''
        ldr r2,[r4,#12]; adds r2,#1; str r2,[r4,#12]
        tst r2,#7
        beq sample_task
        {invoke(WORKER)}
        {c('r2',base+0x9400)}
        ldr r3,[r2]
        cmp r3,#1
        bne skip_done
        {c('r2',0x201475C0)}
        ldr r3,[r2]
        tst r3,#{MARKER_BIT}
        bne skip_done
        subs r5,#1
        orr r5,r5,#256
        {after_worker}
    skip_done:
        pop {{r4-r8,pc}}
    sample_task:
    ''' if sparse and marker else ''
    task = f'''
        push {{r4-r8,lr}}
        {c('r4', base+HEADER)}
        ldr r5,[r4,#8]
        cmp r5,#{N}
        bhs pass_task
        {c('r2', 0xC1808170)}
        ldrb r3,[r2]
        cmp r3,#0
        bne pass_task
        ldr r3,[r2,#28]
        {c('r2', 0xC18014E4)}
        cmp r3,r2
        bne pass_task
        ldr r3,[r0,#16]
        {c('r2', 0x4206001F)}
        cmp r3,r2
        bne pass_task
        {skip}
        ldr r7,[r0,#20]
        {c('r6', base+TASK_LOG)}
        add.w r6,r6,r5,lsl #{8 if detail else 7}
        bl snapshot
        {invoke(WORKER)}
        {after_worker}
        adds r6,#{128 if detail else 64}
        bl snapshot
        dmb sy
        adds r5,#1
        str r5,[r4,#8]
        pop {{r4-r8,pc}}
    pass_task:
        pop {{r4-r8,lr}}
        {c('r12', WORKER)}
        bx r12
    snapshot:
        mrrc p15,#0,r2,r3,c14
        strd r2,r3,[r6]
        {snapshot}
        str r7,[r6,#60]
        bx lr
    '''
    return (assemble(irq, base, 256).ljust(256, b'\0') +
            assemble(task, base+256, HEADER-256).ljust(HEADER-256, b'\0') +
            (b'GR1D' if detail else MAGIC) + bytes(SIZE-HEADER-4 + (128*N if detail else 0)))


def build(detail=False):
    base = card.LINK_BASE
    tail = code(base, detail)
    second, third = card.CHECK_BASES
    relocs = card.find_relocs(tail, code(second, detail), second-base, 'display trace')
    require(card.relocate(tail, relocs, third-base) == code(third, detail), 'link check')
    def word(v):
        return struct.pack('<I', v)
    edits = [card.CardEdit(a, word(old), word(base+off+1), [(0, card.ABS32)])
             for a, old, off in SITES]
    return card.pack(card.CardPatch(RID, tail, relocs, edits))


def verify(blob, detail=False):
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    patch = card.parse(blob)
    base = 0xC6000000
    d = Driver(extract_eg((ROOT / 'Z_30_0120.bin').read_bytes()))
    d.setup_worker()
    d.u.mem_map(base, 65536)
    d.u.mem_map(0xC1D87000, 4096)
    d.put(0xC180818C, 0xC18014E4)
    d.put(0xC18014F4, IRQ)
    d.put(0xC18014E8, 0x4000)
    d.put(0xC18014F0, 111)
    tail = card.relocate(patch.tail, patch.relocs, base-patch.link_base)
    if detail:
        for i, addr in enumerate(DETAIL.values()):
            d.put(addr, 0x123400+i)
    require(tail == code(base, detail), 'relocation mismatch')
    d.u.mem_write(base, tail)
    for e in patch.edits:
        require(d.u.mem_read(e.address, 4) == e.expected, 'callback mismatch')
        d.u.mem_write(e.address, card.relocate(e.replacement, e.relocs, base-patch.link_base))
    # Unicorn has no camera physical timer. Replace only the timer read in simulation.
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    clock = []
    def timer(u, pc, size, _):
        clock.append(pc)
        u.reg_write(UC_ARM_REG_R2, len(clock))
        u.reg_write(UC_ARM_REG_R3, 0)
        u.reg_write(UC_ARM_REG_PC, (pc+4)|1)
    for start, end in ((0,256), (256,HEADER)):
        for ins in md.disasm(tail[start:end], base+start):
            if ins.mnemonic == 'mrrc':
                d.u.hook_add(UC_HOOK_CODE, timer, begin=ins.address, end=ins.address)
    from gr1_native_contracts import ENQUEUE, GLOBAL
    from unicorn.arm_const import UC_ARM_REG_R1
    for i in range(N+2):
        status = 0x110000 if i % 2 else 0x10000
        d.put(0x20145214, status)
        require(d.call(0x10288084, 0xC18014E4, stop=ENQUEUE) == 0xC1D4AF98, 'IRQ object')
        event = d.u.reg_read(UC_ARM_REG_R1)
        require(event == (6 if i % 2 else 2) and d.mmio == [(0x20145214, status)], 'IRQ altered')
        msg = 0xC1D578C8 + 28*d.get(GLOBAL+0x28)
        d.call(0x1029F108, event)
        d.put(GLOBAL+28, CTX)
        d.call(WORKER, msg)
        reference = d.mmio.copy()
        d.put(GLOBAL+28, 0xC18014E4)
        ret = d.call(d.get(SITES[1+i%2][0]), msg)
        require(ret == 1 and d.mmio == reference, 'worker changed register writes')
        require(d.u.reg_read(UC_ARM_REG_SP) == CTX+0xF000, 'stack imbalance')
    raw = bytes(d.u.mem_read(base+HEADER, len(tail)-HEADER))
    require(len(clock) == 3*N, 'trace capacity')
    rows = decode(raw)
    require(len(rows) == N*3, 'incomplete timeline')
    if detail:
        require(all(rows[1][k] == 0x123400+i for i,k in enumerate(DETAIL)), 'detail mismatch')
    for i, row in enumerate(rows):
        require(row['tick'] == i+1 and row['kind'] == ('irq','entry','exit')[i%3], 'order')
    print('Verified callback forwarding, IRQ acknowledgement, task writes, stack and capacity')


def decode(raw):
    magic, irq, task = struct.unpack_from('<4sII', raw)
    step = 128 if magic == b'GR1D' else 64
    require(magic in (MAGIC, b'GR1D') and max(irq,task) <= N and len(raw) == TASK_LOG-HEADER+2*N*step, 'trace header')
    rows = []
    for i in range(irq):
        lo, hi, status, depth = struct.unpack_from('<4I', raw, 64+16*i)
        rows.append(dict(kind='irq', tick=lo+(hi<<32), status=hex(status), depth=depth))
    for i in range(task*2):
        offset = TASK_LOG-HEADER+step*i
        row = dict(zip(FIELDS, struct.unpack_from('<16I', raw, offset)))
        if step == 128:
            row.update(zip(DETAIL, struct.unpack_from('<16I', raw, offset+64)))
        row['tick'] += row.pop('high') << 32
        row['kind'] = 'exit' if i%2 else 'entry'
        rows.append(row)
    return sorted(rows, key=lambda row:row['tick'])


def capture(blob, detail=False):
    import time
    from inspect_camera_usb import device_info
    from z30_ptp_xfer import WpdClient, do_push
    client = WpdClient('Z 30')

    def read(op, *params):
        rc, data = client.read_data(op, params)
        require(rc == 0x2001 and data, f'WL diagnostic returned {rc:#x}')
        return bytes(data)

    def get(a, n):
        data = read(0x9FF1, a, n)
        require(len(data) == n, 'short diagnostic read')
        return data

    try:
        info = device_info(read(0x1001))
        require((info['model'], info['firmware']) == ('Z 30', 'V1.20'), 'wrong camera')
        require(b'V=0205 R=6926A9DF' in read(0x9FF6, 0, 0, 160), 'unknown loader')
        require(get(0xC18014E4, 20) == struct.pack('<5I', 0x143, 0x4000, 0x10000, 111, IRQ)
                and get(0xC1808170, 1) == bytes(1) and get(0xC1D611C8, 3) == bytes([3]*3)
                and get(0xC181025D, 1) == bytes(1), 'unexpected LCD context')
        for addr, old, off in SITES:
            require(get(addr, 4) == struct.pack('<I', old), 'display callback already in use')
        path = OUT / 'TEST.PAT'
        require(path.read_bytes() == blob == build(detail), 'test file changed')
        do_push(client, 'test-pat', path, 32768)
        status, base, size, edits, failure = struct.unpack('<5I', read(0x9FF9))
        print('loader', status, hex(base), size, edits, hex(failure), flush=True)
        require(status == 1 and size == len(card.parse(blob).tail) and edits == len(SITES), 'loader refused trace')
        require(base % 65536 == 0 and 0xC1800000 <= base < 0xC7A00000, 'unexpected trace base')
        time.sleep(4)
        for addr, _, offset in SITES:
            require(get(addr, 4) == struct.pack('<I', base+offset+1), 'callback changed')
        raw = b''.join(get(base+j, min(4096, size-j)) for j in range(HEADER, size, 4096))
        rows = decode(raw)
        path = OUT / f'trace-{time.time_ns()}.json'
        path.write_text(json.dumps(rows), encoding='utf8')
        print(path, len(rows))
    finally:
        client.device.Close()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-test-pat', action='store_true',
                        help='overwrite Z30/TEST.PAT and run until restart on the connected body')
    parser.add_argument('--region5', action='store_true', help='include region 5 register samples')
    args = parser.parse_args()
    blob = build(args.region5)
    verify(blob, args.region5)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'TEST.PAT').write_bytes(blob)
    if args.run_test_pat:
        capture(blob, args.region5)
