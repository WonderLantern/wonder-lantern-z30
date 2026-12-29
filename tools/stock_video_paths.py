# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""B3: observe stock Z30 recording without changing any sensor, IPU or encoder setting.

Use build_oversampled_1080p.py --stock-paths, verify_oversampled_1080p.py PATCH,
then stock_video_paths.py --report REPORT --out SNAPSHOT before powering down.
"""
import argparse
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions.assembly import assemble, constant as c, jump

MAGIC = b'OSB3'
DRIVE, PLAN, ENCODER, JOB = 0x10139F44, 0x10143E24, 0x102AC620, 0x100EF886
# Header: magic, drive sequence, most recent drive, overflow count, then 64 byte events.
# At +80 three planner slots, at +128 two encoder slots. No pixels or object pointers.
START, STRIDE, SLOTS = 256, 96, 32
SIZE = START + STRIDE*SLOTS
WINDOWS = {
    DRIVE: '2de9f84f05460c46',
    PLAN: 'a088e18820816181',
    ENCODER: '0699a1600799e160',
    JOB: '6068c7f84401a068c7f84801',
}


def add(plan):
    state = plan.alloc(MAGIC + bytes(SIZE-4))

    def tap(site, capacity, body):
        displaced = bytes.fromhex(WINDOWS[site])
        stub = plan.alloc(bytes(capacity))
        # Save 24 bytes. No calls. Original instructions execute with the incoming sp.
        code = f"""
            push {{r0-r3,r12,lr}};mrs r12,apsr;
            {body}
        resume:
            msr apsr_nzcvq,r12;pop {{r0-r3,r12,lr}};
        """
        # Emit the original bytes verbatim (no PC-relative operands at these sites).
        raw = assemble(code, stub, capacity-24)
        after = stub + len(raw) + len(displaced)
        plan.put(stub, raw + displaced + jump(after, site+len(displaced), 10 if after%4 else 8))
        plan.edit(site, jump(site, stub, len(displaced)), f'Stock video observer {site:#x}', displaced)

    tap(DRIVE, 96, f"""
        cmp r0,#4;bne resume;cmp r1,#0;beq resume;
        ldrb r0,[r1];{c('r1',state)}
        ldr r2,[r1,#4];and r3,r2,#63;adds r3,#16;
        strb r0,[r1,r3];str r0,[r1,#8];adds r2,#1;str r2,[r1,#4];
    """)
    tap(PLAN, 128, f"""
        ldrh r0,[r4,#4];{c('r1',state+80)}
        movw r2,#1866;cmp r0,r2;beq save;
        adds r1,#16;cmp r0,#4000;beq save;
        adds r1,#16;movw r2,#1400;cmp r0,r2;bne resume;
    save:
        ldrh r0,[r4,#2];str r0,[r1,#4];
        ldr r0,[r4,#4];str r0,[r1,#8];
        {c('r2',state)}ldr r0,[r2,#8];str r0,[r1,#12];
        ldr r0,[r1];adds r0,#1;str r0,[r1];
    """)
    tap(ENCODER, 128, f"""
        ldrb r0,[r4];cmp r0,#1;bhi resume;
        {c('r1',state+128)}add r1,r1,r0,lsl #5;
        ldrh r0,[r5,#0x6e];str r0,[r1,#4];
        ldrh r0,[r4];str r0,[r1,#8];
        ldrh r0,[r4,#2];str r0,[r1,#12];
        ldrh r0,[r4,#4];str r0,[r1,#16];
        ldr r0,[sp,#0x30];str r0,[r1,#20];
        ldr r0,[sp,#0x34];str r0,[r1,#24];
        {c('r2',state)}ldr r0,[r2,#8];str r0,[r1,#28];
        ldr r0,[r1];adds r0,#1;str r0,[r1];
    """)
    # r8 is the job, r5 is the request. At the BL return the saved outer LR is
    # at sp+0x74+32 before this tap. Only inspect the normal request variant.
    tap(JOB, 448, f"""
        ldr r0,[r5,#4];cmp r0,#0;bne resume;
        ldr r0,[r5];cmp r0,#0;beq resume;
        ldr r1,[r0,#0x144];ldrb r2,[r1];cmp r2,#1;bne resume;
        ldrb r2,[r0,#0xd];ldrb r3,[r1,#0x4d5];orr r2,r2,r3,lsl #8;
        ldrb r3,[r1,#0x4d6];orr r2,r2,r3,lsl #16;
        ldrb r3,[r1,#4];orr r2,r2,r3,lsl #24;
        ldrb r3,[r8,#0xc];ldrb r0,[r8,#0x10];orr r3,r3,r0,lsl #8;
        ldrb r0,[r5,#0x44];orr r3,r3,r0,lsl #16;
        ldr r0,[r5,#0x40];cmp r0,#0;beq no_dst;orr r3,r3,#0x1000000;
    no_dst:
        {c('r1',state+START)}mov lr,#{SLOTS};
    seek:
        ldr r0,[r1];cmp r0,#0;beq found;
        ldr r0,[r1,#8];cmp r0,r3;bne next;
        ldr r0,[r1,#20];cmp r0,r2;bne next;
        push {{r2,r3}};
        ldr r0,[sp,#0xb4];ldr r2,[r1,#4];cmp r0,r2;bne miss;
        ldr r0,[r8,#0x3c];ldr r2,[r1,#12];cmp r0,r2;bne miss;
        ldr r0,[r8,#0x44];ldr r2,[r1,#16];cmp r0,r2;
    miss:
        pop {{r2,r3}};beq found;
    next:
        adds r1,#{STRIDE};subs lr,lr,#1;bne seek;
        {c('r1',state)}ldr r0,[r1,#12];adds r0,#1;str r0,[r1,#12];b resume;
    found:
        ldr r0,[sp,#0xac];str r0,[r1,#4];str r3,[r1,#8];str r2,[r1,#20];
        ldr r0,[r8,#0x3c];str r0,[r1,#12];ldr r0,[r8,#0x44];str r0,[r1,#16];
        ldrh r0,[r8,#0x30];str r0,[r1,#24];ldr r0,[r8,#0x14];str r0,[r1,#28];
        ldr r0,[r8,#0x4c];str r0,[r1,#32];ldr r0,[r8,#0x50];str r0,[r1,#36];
        ldr r0,[r8,#0x54];str r0,[r1,#40];ldr r0,[r8,#0x58];str r0,[r1,#44];
        ldr r0,[r4,#4];str r0,[r1,#48];ldr r0,[r4,#8];str r0,[r1,#52];
        str r6,[r1,#56];ldr r0,[r9,#4];ldr r0,[r0,#4];str r0,[r1,#60];
        str r11,[r1,#64];{c('r2',state)}ldr r0,[r2,#8];str r0,[r1,#68];
        ldr r0,[r8,#0x40];str r0,[r1,#72];ldr r0,[r8,#0x48];str r0,[r1,#76];
        ldr r0,[r5];ldr r0,[r0,#0x144];
        ldrb r2,[r0,#0x107];str r2,[r1,#80];ldrb r2,[r0,#0x608];str r2,[r1,#84];
        ldr r2,[r5,#0x34];str r2,[r1,#88];
        ldr r2,[r1];adds r2,#1;str r2,[r1];
    """)
    plan.features['stock_video_trace'] = dict(route='stock-B3', trace_offset=state-plan.tail_base,
                                             sites=[hex(site) for site in WINDOWS], trace_bytes=SIZE)


def decode(raw):
    if len(raw) != SIZE or raw[:4] != MAGIC:
        raise ValueError('No B3 trace at this location')
    n, drive, overflow = struct.unpack_from('<3I', raw, 4)
    result = dict(commands=n, drives=[raw[16+i%64] for i in range(max(0,n-64),n)],
                  last_drive=drive, overflow=overflow, plans=[], encoders=[], jobs=[])
    for offset in (80,96,112):
        count, pitch, dims, sensor = struct.unpack_from('<4I', raw, offset)
        if count:
            result['plans'].append(dict(hits=count, pitch=pitch, size=[dims&65535,dims>>16], drive=sensor))
    for offset in (128,160):
        count, req, cfg, m, gop, peak, avg, sensor = struct.unpack_from('<8I',raw,offset)
        if count:
            result['encoders'].append(dict(hits=count, request=[req&255,req>>8], config=[cfg&255,cfg>>8],
                                           M=m,N=gop,peak=peak,average=avg,drive=sensor))
    for offset in range(START,SIZE,STRIDE):
        r = struct.unpack_from('<24I',raw,offset)
        if r[0]:
            result['jobs'].append(dict(hits=r[0], caller=hex((r[1]&~1)-4), mode=r[2]&255,
                flag=(r[2]>>8)&255, extra=(r[2]>>16)&255, has_target=r[2]>>24,
                kind=r[5]&255, resolution=(r[5]>>8)&255, rate=(r[5]>>16)&255, view=r[5]>>24,
                source=[r[3],r[18]], target=[r[4],r[19]], tile=[r[6]&255,r[6]>>8], alignment=r[7],
                margins=r[8:12], grid=r[12:14], requested=r[14], block=r[15], status=r[16],
                drive=r[17], setting107=r[20], setting608=r[21], request34=r[22]))
    return result


if __name__ == '__main__':
    from oversampled_trace import read_trace
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text('utf-8'))
    if report['route'] != 'stock-B3':
        parser.error('Expected stock B3 report')
    snapshots = read_trace(report)
    args.out.write_text(json.dumps(snapshots, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(snapshots))


def verify(uc, stock, sites, base, sp):
    """Check linked hooks against the four displaced stock windows."""
    from unicorn import arm_const as regs
    assert sites == set(WINDOWS) | {0x102F8C74, 0x103BC43E}
    assert uc.mem_read(base,4) == MAGIC
    addresses = [getattr(regs, f'UC_ARM_REG_R{i}') for i in range(13)]
    addresses += [regs.UC_ARM_REG_SP, regs.UC_ARM_REG_LR, regs.UC_ARM_REG_CPSR]
    a, req, ctx, cfg, job, desc, dst = (0xc2000000 + i*65536 for i in range(7))
    tests = 0

    def check(site, row, variant=0):
        nonlocal tests
        result = []
        for u in (stock,uc):
            def put(addr,*values):
                u.mem_write(addr,struct.pack(f'<{len(values)}I',*values))
            values = [4,a,2,3,a,req,23040,dst,job,desc,10,1,12,sp,0x10020001,0xa0000033]
            if site == DRIVE:
                put(a,row)
                values[0] = 3 if variant else 4
            elif site == PLAN:
                put(a,6000<<16,row | (2268<<16))
            elif site == ENCODER:
                put(a,row | (4<<8) | (3<<16),12)
                put(req+0x6e,row | (4<<8))
                put(sp+0x18,30000000,24000000)
            else:
                put(sp+0x94,0x1009cf41+4*variant)
                put(req,ctx,0)
                put(req+0x34,row%2)
                put(req+0x40,dst,row%3)
                put(ctx+0x144,cfg)
                put(cfg,1,0)
                put(cfg+0x4d5,0x401)
                put(job+12,0,row%2,64)
                put(job+0x30,0x306)
                put(job+0x3c,1800+row,1040,1920,1080,2,2,2,2)
                put(desc+4,desc+16)
                put(desc+20,65536)
                put(a+4,32,17)
            for reg,val in zip(addresses,values):
                u.reg_write(reg,val)
            stop = site+len(bytes.fromhex(WINDOWS[site]))
            u.emu_start(site|1,stop,count=3000)
            assert u.reg_read(regs.UC_ARM_REG_PC) == stop
            result.append(([u.reg_read(r) for r in addresses],
                [u.mem_read(p, n) for p,n in ((a,128),(dst,512),(job,256),(req,256),(sp,256))]))
        assert result[0] == result[1], (hex(site),result[0][0],result[1][0])
        tests += 1

    for i in range(66):
        check(DRIVE,6+i%2)
    check(DRIVE,9,1)
    for w in (1866,4000,1400,100):
        check(PLAN,w)
    for res in (0,1,2):
        check(ENCODER,res)
    check(JOB,0)
    check(JOB,0)
    check(JOB,0,1)
    for i in range(1,SLOTS+1):
        check(JOB,i)
    info = decode(uc.mem_read(base,SIZE))
    assert info['drives'] == [6,7]*32 and info['commands'] == 66
    assert [p['size'][0] for p in info['plans']] == [1866,4000,1400]
    assert [e['M'] for e in info['encoders']] == [3,3]
    assert [e['average'] for e in info['encoders']] == [24000000]*2
    assert info['overflow'] == 2 and len(info['jobs']) == SLOTS
    assert info['jobs'][0]['caller'] == '0x1009cf3c' and info['jobs'][0]['hits'] == 2
    assert info['jobs'][1]['caller'] == '0x1009cf40'
    assert info['jobs'][2]['request34'] == info['jobs'][2]['flag'] == 1
    print(f'PASS B3: {tests} stock/linked comparisons, register/flag preservation, drive wrap and job overflow')
