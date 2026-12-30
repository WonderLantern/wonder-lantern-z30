# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One bounded GR1 experiment after the detailed Z30 timing observer.

Merge a temporary region into the active LCD mask. The marker has fixed geometry and color.
Only the alpha address changes between published shapes. No page is recycled.
"""
import argparse
import json
import struct
import time

import gr1_timing as timing
from gr1_timing import card, c, invoke, assemble, require, RID, SITES, OUT, N, HEADER

CODE, STATE, RECORDS, COLOR, LEFT, RIGHT = 0x8D00, 0x9400, 0x9500, 0xB000, 0xB800, 0xBC00
LOCK = 0xC1D62EE4
LCD = 0xC18014E4
GATE = 0x20145224
MASK = 0x201475C0
# Marker hardware region. Region 5 holds the stock AF frame; use --region to change order.
REGION = 1


def use_region(region):
    global REGION, BIT, CA, AA, SIZE_REG, POS_REG
    if region not in (1, 2, 3, 4, 6, 7, 8):
        raise ValueError('marker region must avoid stock regions 0 and 5')
    REGION, BIT = region, 1 << region
    CA, AA = 0x2014747C + 4*region, 0x201474C0 + 4*region
    SIZE_REG, POS_REG = 0x20147400 + 4*region, 0x20147580 + 4*region
    timing.MARKER_BIT = BIT


use_region(1)
SET_REGION, SET_BIT, SET_GATE = 0x102898A2, 0x10289878, 0x10288552


def sweep_code(base):
    # 32 independent pages, published only after drawing and cleaning the
    # corresponding A8 page. The ready flag is monotonic for this power cycle.
    return f"""
        and r1,r5,#31
        {c('r7',base+0xC000)}
        add.w r7,r7,r1,lsl #10
        add.w r0,r4,#64
        ldrb r2,[r0,r1]
        cmp r2,#1
        beq.w selected
        mov r2,r1
        cmp r2,#16
        bls forward
        rsb r2,r2,#32
    forward:
        add.w r2,r2,r2,lsl #1
        add r2,r7,r2
        adds r2,#130
        movs r3,#12
        mov.w r8,#220
    row:
        mov.w r9,#10
    pixel:
        strb r8,[r2],#1
        subs.w r9,r9,#1
        bne pixel
        adds r2,#54
        subs r3,#1
        bne row
        mov r2,r7
        add.w r3,r7,#1024
    clean:
        mcr p15,#0,r2,c7,c10,#1
        adds r2,#32
        cmp r2,r3
        blo clean
        dsb sy
        movs r2,#1
        strb r2,[r0,r1]
    selected:
    """


def marker(base, sweep=False):
    # r5 is the display task sequence. Save its original return value in r0.
    # One nonblocking acquisition of the same mutex used by 0x10281824.
    # Only the owner of our exact color address may remove the extra bit.
    def log(addr, offset):
        return f"{c('r2', addr)} ldr r3,[r2]; str r3,[r6,#{offset}];"
    def check(addr, expected, load='ldr', fail='release'):
        compare = f'cmp r3,#{expected};' if expected < 256 else c('r2',expected)+' cmp r3,r2;'
        return f"{c('r2', addr)} {load} r3,[r2]; {compare} bne.w {fail};"
    select = sweep_code(base) if sweep else f'''
        {c('r7', base+LEFT)}
        cmp r5,#80
        bhs rapid
        tst r5,#16
        b select
    rapid:
        tst r5,#1
    select:
        beq selected
        add.w r7,r7,#1024
    selected:
    '''
    return f'''
        push {{r0,r4-r9,lr}}
        {c('r4', base+STATE)}
        {c('r6', base+RECORDS)}
        add.w r6,r6,r5,lsl #5
        tst r5,#256
        beq scheduled
        bic r5,r5,#256
        {c('r6', base+0xA600)}
        ldr r3,[r4,#8]
        adds r3,#1
        str r3,[r4,#8]
    scheduled:
        {c('r0', LOCK)} movs r1,#0
        {invoke(0x10199BC6)}
        cmp r0,#1
        bne.w done
        {check(0xC1808170, 0, 'ldrh')}
        {check(0xC180818C, LCD)}
        {check(LCD+4, 0x4000)}
        {check(GATE, 1)}
        {log(MASK, 0)}
        {log(AA, 4)}

        {c('r9', MASK)}
        ldr r8,[r9]
        ldr r7,[r4]
        tst r8,#{BIT}
        beq vacant
        cmp r7,#1
        bne.w stop
        {check(CA, base+COLOR, fail='stop')}
        {c('r2', AA)} ldr r3,[r2]
        ldr r2,[r4,#4]
        cmp r2,r3
        bne.w stop
        cmp r5,#112
        bhs.w remove
        b permitted
    vacant:
        cmp r7,#1
        bne first_use
        cmp r5,#112
        bhs.w stop
        {check(CA,base+COLOR,fail='stop')}
        {c('r2', AA)} ldr r3,[r2]
        ldr r2,[r4,#4]
        cmp r2,r3
        bne.w stop
        {check(SIZE_REG,0x00100040,fail='stop')}
        {check(POS_REG,0x00400148,fail='stop')}
        movs r7,#0
        b permitted
    first_use:
        cmp r7,#0
        bne.w stop
        cmp r5,#4
        blo.w release
        cmp r5,#12
        bhs.w stop
    permitted:
        {check(0x20147100,3,fail='cancel')}
        {check(0xC1D572F0,0xC1D83BBC,fail='cancel')}
        bic r2,r8,#{BIT}
        cmp r2,#1
        beq known
        cmp r2,#32
        bne.w cancel
    known:
        {check(0x20146200, 0x30016, fail='cancel')}
        {check(0x20147200, 0x30016, fail='cancel')}
        {check(0x20147204, 0x01E002D0, fail='cancel')}
        {check(0xC1D613F8, 1, fail='cancel')}
        {check(0xC1D616A1, 0, 'ldrb', 'cancel')}
        {check(0xC1D572C4, 0, fail='cancel')}
        {check(0xC1D572D8, 0, fail='cancel')}
        {check(0xC1D572E4, 0, fail='cancel')}
        {check(0xC1D611CA, 3, 'ldrb', 'cancel')}
        movs r0,#0
        tst r8,#32
        it ne
        movne r0,#5
        {c('r1',0xC1D61572)}
        add.w r1,r1,r0,lsl #5
        ldrh r2,[r1]
        ldrh r3,[r1,#2]
        orr.w r2,r2,r3,lsl #16
        str r2,[r6,#8]
        {invoke(base+0xAB00)}
        cmp r0,#0
        beq clear_rows
        movs r3,#0xAF
        str r3,[r6,#16]
        ldr r2,[r4,#108]
        adds r2,#1
        str r2,[r4,#108]
        tst r8,#{BIT}
        beq.w release
        b remove
    clear_rows:
        cmp r7,#0
        bne draw_now
        str r7,[r4,#4]
    draw_now:
        {select}
        ldr r3,[r4,#4]
        cmp r7,r3
        beq.w release
        str r7,[r4,#4]
        str r7,[r4,#24]
        {c('r0', LCD)} movs r1,#0
        {invoke(SET_GATE)}
        {log(GATE, 12)}
        {c('r0', LCD)} movs r1,#1; movs r2,#{REGION}
        add.w r3,r4,#16
        {invoke(SET_REGION)}
        str r0,[r6,#16]
        cmp r0,#0
        bne failed
        movs r3,#1
        str r3,[r4]
        {c('r2', base+0xA600)}
        cmp r6,r2
        bne close_gate
        ldr r3,[r4,#12]
        adds r3,#1
        str r3,[r4,#12]
        b close_gate
    failed:
        movs r3,#2
        str r3,[r4]
        b close_gate
    cancel:
        cmp r7,#1
        bne stop
    remove:
        {c('r0', LCD)} movs r1,#0
        {invoke(SET_GATE)}
        {log(GATE, 12)}
        {c('r0', LCD)} movs r1,#1; movs r2,#{REGION}; movs r3,#0
        {invoke(SET_BIT)}
        movs r3,#2
        str r3,[r4]
    close_gate:
        {log(AA, 20)}
        {c('r0', LCD)} movs r1,#1
        {invoke(SET_GATE)}
        {log(AA, 24)}
        {log(MASK, 28)}
        b release
    stop:
        movs r3,#2
        str r3,[r4]
    release:
        {c('r0', LOCK)}
        {invoke(0x10199BAA)}
    done:
        pop {{r0,r4-r9,pc}}
    '''


OMIT = 0x10281552
OMIT_STOCK = bytes.fromhex('f06900235146e2b208f08df9')
MERGE = 0xA800


def retain_marker(base):
    """Only the missing-entry branch of the stock 10-region loop.

    Explicit entries (including explicit disable) take another path. This
    branch has no call returning into the replaced bytes. Reproduce all four
    arguments and the original LR for the unmodified stock case.
    """
    return f"""
        cmp r4,#{REGION}
        bne stock
        cmp r10,#1
        bne stock
        {c('r0',base+STATE)}
        ldr r1,[r0]
        cmp r1,#1
        bne stock
        {c('r1',base+HEADER+8)}
        ldr r1,[r1]
        cmp r1,#112
        bhi stock
        ldr r1,[r6,#28]
        {c('r2',LCD)}
        cmp r1,r2
        bne stock
        ldrb r1,[r6]
        cmp r1,#0
        bne stock
        ldrb r1,[r6,#1]
        cmp r1,#0
        beq stock
        ldrb r1,[r5]
        cmp r1,#17
        bne stock
        ldr r1,[r5,#0x300]
        cmp r1,#1
        bne stock
        ldr r1,[r5,#8]
        cmp r1,#0
        beq owner
        cmp r1,#5
        bne stock
    owner:
        ldr r1,[r5,#12]
        cmp r1,#1
        bne stock
        {c('r2',MASK)}
        ldr r1,[r2]
        tst r1,#{BIT}
        beq stock
        {c('r2',CA)}
        ldr r1,[r2]
        {c('r3',base+COLOR)}
        cmp r1,r3
        bne stock
        ldr r1,[r2,#68]
        ldr r2,[r0,#4]
        cmp r1,r2
        bne stock
        ldr r0,[r5,#8]
        {invoke(base+0xAB00)}
        {c('r1',base+STATE)}
        cmp r0,#0
        beq keep_marker
        ldr r2,[r1,#112]
        adds r2,#1
        str r2,[r1,#112]
        b stock
    keep_marker:
        mov r0,r1
        ldr r1,[r0,#104]
        adds r1,#1
        str r1,[r0,#104]
        movs r0,#0
        {c('r12',OMIT+13)}
        bx r12
    stock:
        ldr r0,[r6,#28]
        movs r3,#0
        mov r1,r10
        uxtb r2,r4
        {c('lr',OMIT+13)}
        {c('r12',SET_BIT+1)}
        bx r12
    """


def occupied_rectangle(base):
    # Both destination rectangles are cached by 0x10281568 before the
    # per-region loop. Guard the 64x16 hardware region with eight pixels on all sides.
    return assemble(f"""
        {c('r1',0xC1D61572)}
        add.w r1,r1,r0,lsl #5
        ldrsh r2,[r1,#2]
        ldrsh r3,[r1,#6]
        movs r0,#1
        cmp r2,#0
        blt done
        cmp r3,#480
        bgt done
        sub.w r12,r3,r2
        cmp r12,#42
        bne done
        ldrsh r12,[r1]
        ldrsh r1,[r1,#4]
        cmp r12,#0
        blt done
        cmp r1,#720
        bgt done
        sub.w r1,r1,r12
        cmp r1,#48
        bne done
        cmp r3,#56
        ble clear
        cmp r2,#88
        bge clear
        cmp r12,#272
        ble clear
        cmp r12,#400
        blt done
    clear:
        movs r0,#0
    done:
        bx lr
    """,base+0xAB00,128)


def image(base, sweep=False, retain=False):
    raw = bytearray(0x14000 if sweep else 0xC000)
    old = timing.code(base, True, marker=True, sparse=sweep)
    raw[:len(old)] = old
    fn = occupied_rectangle(base)
    raw[0xAB00:0xAB00+len(fn)] = fn
    fn = assemble(marker(base, sweep), base+CODE, STATE-CODE)
    raw[CODE:CODE+len(fn)] = fn
    struct.pack_into('<HHIIHHHHI', raw, STATE+16, 64,16,base+COLOR,base+LEFT,128,64,328,64,1)
    raw[COLOR:LEFT] = bytes((225,225,128,128))*512
    for off, x in ((LEFT, 5), (RIGHT, 45)):
        for y in range(2,14):
            raw[off+y*64+x:off+y*64+x+14] = bytes([220])*14
    if retain:
        fn = assemble(retain_marker(base),base+MERGE,COLOR-MERGE)
        raw[MERGE:MERGE+len(fn)] = fn
    return bytes(raw)


def build(sweep=False, retain=False):
    a,b,d = (card.LINK_BASE, *card.CHECK_BASES)
    raw = image(a,sweep,retain)
    rel = card.find_relocs(raw, image(b,sweep,retain), b-a)
    require(card.relocate(raw, rel, d-a) == image(d,sweep,retain), 'third link')
    edits = [card.CardEdit(addr, struct.pack('<I', old),
                           struct.pack('<I', a+off+1), [(0,card.ABS32)]) for addr,old,off in SITES]
    if retain:
        from z30_extensions.assembly import jump
        require(sweep, 'retention is only for the bounded sweep')
        edits.append(card.CardEdit(OMIT,OMIT_STOCK,jump(OMIT,a+MERGE,12),[(6,card.ABS32)]))
        card._check_return_into_patch(edits)
    return card.pack(card.CardPatch(RID, raw, rel, edits))


def verify(blob, sweep=False, retain=False):
    from gr1_native_contracts import Driver, CTX, GLOBAL, WORK, ENQUEUE, extract_eg, ROOT
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                                  UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_LR, UC_ARM_REG_SP)
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    eg = extract_eg((ROOT/'Z_30_0120.bin').read_bytes())
    patch = card.parse(blob)
    base = 0xC6000000
    tail = card.relocate(patch.tail, patch.relocs, base-patch.link_base)
    require(tail == image(base,sweep,retain), 'relocations')
    cases = ((1,'normal'),(32,'normal'),(1|BIT,'occupied'),(1,'busy'),(1,'foreign'),
                       (1,'takeover'),(32,'gate_busy'),(1,'late_lock'))
    if sweep:
        cases += ((0,'stale'),(1,'inactive'),(32,'no_owner'),
                  (32,'af_refresh'),(32,'lost_address'),(32,'lost_owner'))
    if retain:
        cases += ((1,'overlap'), (32,'overlap'))
    for mask, mode in cases:
        d = Driver(eg)
        d.setup_worker()
        d.u.mem_map(base, 131072)
        d.u.mem_map(0xC1D87000, 4096)
        d.u.mem_write(base, tail)
        for edit in patch.edits:
            if edit.address==OMIT:
                require(d.u.mem_read(OMIT,12)==OMIT_STOCK,'unexpected omission code')
            d.u.mem_write(edit.address, card.relocate(edit.replacement, edit.relocs, base-patch.link_base))
        for a,v in ((GLOBAL+28,LCD),(LCD,0x143),(LCD+4,0x4000),(LCD+12,111),
                    (MASK,mask),(0x20147200,0x30016),(0x20147204,0x1E002D0),
                    (0xC1D613F8,1),(GATE,1),(0x20147440,0xD0C59600),(0x20147490,0xD13E3380)):
            d.put(a,v)
        for slot in (0,5):
            d.u.mem_write(0xC1D61572+32*slot,struct.pack('<4H',204,180,252,222))
        d.put(WORK+2,3,1)
        d.put(0x20147100,0 if mode=='inactive' else 3)
        d.put(0xC1D572F0,0xC1D83BBC if mode!='no_owner' else 0)
        def lock(u,pc,size,data):
            require(u.reg_read(UC_ARM_REG_R0)==LOCK and not u.reg_read(UC_ARM_REG_R1), 'nonblocking lock')
            ok = mode != 'busy' and not (mode == 'late_lock' and 112 <= i <= 115)
            u.reg_write(UC_ARM_REG_R0,int(ok))
            u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
        d.u.hook_add(UC_HOOK_CODE,lock,begin=0x10199BC6,end=0x10199BC6)
        def timer(u,pc,size,data):
            u.reg_write(UC_ARM_REG_R2,i+1)
            u.reg_write(UC_ARM_REG_R3,0)
            u.reg_write(UC_ARM_REG_PC,pc+5)
        md = Cs(CS_ARCH_ARM,CS_MODE_THUMB)
        for start,stop in ((0,256),(256,HEADER)):
            for ins in md.disasm(tail[start:stop],base+start):
                if ins.mnemonic == 'mrrc':
                    d.u.hook_add(UC_HOOK_CODE,timer,begin=ins.address,end=ins.address)
        written = set()
        def pixel_write(u,access,addr,n,value,_):
            require(addr not in written, 'previously exposed pixel overwritten')
            written.add(addr)
        if sweep:
            d.u.hook_add(UC_HOOK_MEM_WRITE, pixel_write, begin=base+0xC000, end=base+0x13FFF)
        step = 8 if sweep else 1
        for call in range((N+2)*step):
            i = call//step
            collision = mode=='overlap' and call in (360,456)
            if collision or (retain and mode=='normal' and call in (2,120,240,360,480,960)):
                packet = CTX+0x6000
                desc = packet+4
                d.put(packet,2)
                d.put(desc,17,1)
                d.put(desc+0x300,1)
                d.put(desc+0x304,1)
                d.u.mem_write(desc+0x308, bytes([0,1,1,0,1,1]))
                d.u.mem_write(desc+0x318, struct.pack('<4H',0,0,720,480))
                region = 5 if mask==32 else 0
                color = 0xD13E3380 if region else 0xD0C59600
                d.u.mem_write(desc+8,struct.pack('<5I4H',region,1,color,color+4032,1,48,42,48,42))
                d.u.mem_write(desc+0x24,struct.pack('<I8H',1,0,0,48,42,0,0,48,42))
                d.u.mem_write(desc+0x38,struct.pack('<I4H',1,204,180,252,222))
                if collision and call==456:
                    d.u.mem_write(desc+0x3C,struct.pack('<4H',200,60,248,102))
                if collision and call==360:
                    d.u.mem_write(desc+0x3C,struct.pack('<4H',330,60,378,102))
                original = d.get(MASK)
                require(d.call(0x102823A0,packet,0)==1,'direct owner failed')
                require((d.get(MASK)==mask) if collision else
                        (d.get(MASK)==original and all((v&BIT)==(original&BIT) for a,v in d.mmio if a==MASK)),
                        'marker flicker during stock commit')
                if call==360 and not collision:
                    cases_xy = [(330,y,h) for y,h in ((14,False),(15,True),(64,True),(87,True),(88,False))]
                    cases_xy += [(x,60,h) for x,h in ((200,False),(272,False),(273,True),(399,True),(400,False),(520,False))]
                    for x,y,hidden in cases_xy:
                        d.u.mem_write(desc+0x3C,struct.pack('<4H',x,y,x+48,y+42))
                        require(d.call(0x102823A0,packet,0)==1, 'overlap submit')
                        require(d.get(MASK)==(mask if hidden else mask|BIT), 'rectangle exclusion')
                        d.put(0xC1D572F0,0xC1D83BBC)
                        if hidden:
                            d.call(base+CODE)
                            require(d.get(MASK)==mask, 'overlay returned while overlapping')
                        d.put(MASK,original)
                if call==240:
                    # Explicit region 1 requests take precedence over the marker.
                    prior = d.get(CA)
                    d.put(desc+8,REGION)
                    require(d.call(0x102823A0,packet,0)==1 and d.get(MASK)==BIT and
                            d.get(CA)==color, 'explicit slot ignored')
                    d.put(desc+8,region)
                    require(d.call(0x102823A0,packet,0)==1 and d.get(MASK)==mask,
                            'foreign address retained')
                    d.put(CA,prior)
                    d.put(AA,d.get(base+STATE+4))
                    d.put(MASK,original)
                    d.put(SIZE_REG,0x100040)
                    d.put(POS_REG,0x400148)
                d.put(0xC1D572F0,0xC1D83BBC)
            if mode == 'takeover' and i==30 and call%step==0:
                d.put(CA,0xD00F0000)
            if mode == 'af_refresh' and i in (24,54,55,92) and call%step==0:
                d.put(MASK,mask)
            if mode in ('lost_address','lost_owner') and i==54 and call%step==0:
                d.put(MASK,mask)
                d.put(CA if mode=='lost_address' else 0xC1D572F0,0)
            if mode == 'foreign':
                d.put(0xC1D616A1,1,1)
            if mode == 'gate_busy':
                d.put(GLOBAL+1,1,1)
            d.put(0x20145214,0x110000 if i%2 else 0x10000)
            require(d.call(0x10288084,LCD,stop=ENQUEUE)==0xC1D4AF98, 'irq')
            msg = 0xC1D578C8+28*d.get(GLOBAL+0x28)
            d.call(0x1029F108,6 if i%2 else 2)
            ret = d.call(d.get(SITES[1+i%2][0]),msg)
            require(ret == 1 and d.u.reg_read(UC_ARM_REG_SP)==CTX+0xF000, 'worker ABI')
            writes = [(a,v) for a,v in d.mmio if a!=GATE]
            require(all(a in (MASK, CA, AA, SIZE_REG,SIZE_REG+0x100,SIZE_REG+0x140,POS_REG)
                        for a,v in writes), 'non-marker MMIO')
            require(all(v & mask == mask for a,v in writes if a==MASK), 'lost stock bit')
            if mode=='overlap' and 360<=call<456:
                require(not writes and d.get(MASK)==mask, 'AF exclusion failed while held')
                continue
            if call%step!=step-1:
                if mode=='overlap' and call==456:
                    require(writes and d.get(MASK)==(mask|BIT), 'not restored after leaving AF rows')
                elif mode=='af_refresh' and i in (24,54,55,92) and call%step==0:
                    require(writes and d.get(MASK)==mask|BIT, 'failed next-task recovery')
                    require(d.get(AA)==base+0xC000+((i-1)%32)*1024, 'wrong recovery page')
                else:
                    require(not writes, 'unscheduled write')
                continue
            if mode in ('lost_address','lost_owner') and i>=54:
                require(not writes and d.get(MASK)==mask,'reclaimed a foreign region')
                continue
            if mode in ('busy','occupied','gate_busy','foreign','stale','inactive','no_owner') or (mode=='takeover' and i>=30):
                require(not writes, 'foreign region changed')
                continue
            active = 4<=i<(116 if mode=='late_lock' else 112)
            require(d.get(MASK)==(mask|BIT if active else mask), f'mask {i} {mode} {d.mmio}')
            if active and i<112:
                phase = (i & 16) if i<80 else (i & 1)
                target = base+(RIGHT if phase else LEFT)
                if sweep:
                    index = min(i,111)%32
                    target = base+0xC000+index*1024
                    x = 2+3*min(index,32-index)
                    expected = bytearray(1024)
                    for y in range(2,14):
                        expected[y*64+x:y*64+x+10] = bytes([220])*10
                    require(d.u.mem_read(target,1024)==expected, 'dynamic texture')
                require(d.get(CA)==base+COLOR and d.get(AA)==target,
                        f'address {i} {mode}')
            require([v for a,v in d.mmio if a==GATE]==[0,1]*(2 if writes else 1), 'gate imbalance')
        require(d.u.mem_read(base+COLOR,4096)==tail[COLOR:0xC000], 'modified texture')
        if retain and mode=='normal':
            require(d.get(base+STATE+104)==10 and d.get(base+STATE+112)==5, 'missing in-gate merge')
        if mode == 'overlap':
            require(d.get(base+STATE+112)==1 and d.get(base+STATE+108)==96, 'overlap counts')
            for j in range(45,57):
                require(d.get(base+RECORDS+32*j+16)==0xAF, 'missing overlap sample')
        if mode == 'af_refresh':
            require(d.get(base+STATE+8)==d.get(base+STATE+12)==4, 'recovery counters')
        if sweep and mode == 'normal':
            require(len(written)==32*120,'unexpected number of drawn pixels')
            require(d.u.mem_read(base+STATE+64,32)==bytes([1])*32,'not all pages generated')
    print('Verified',len(cases),'ownership/timing scenarios,', (N+2)*step, 'worker calls each',flush=True)


def capture(sweep=False, retain=False):
    from inspect_camera_usb import device_info
    from z30_ptp_xfer import WpdClient, do_push
    client = WpdClient('Z 30')
    def read(op,*args):
        rc,data = client.read_data(op,args)
        require(rc==0x2001 and data, f'diagnostic read {rc:#x}')
        return bytes(data)
    def get(addr,n):
        data = read(0x9FF1,addr,n)
        require(len(data)==n,'short read')
        return data
    def word(addr):
        return int.from_bytes(get(addr,4),'little')
    try:
        info = device_info(read(0x1001))
        require((info['model'],info['firmware'])==('Z 30','V1.20'),'model')
        require(b'V=0205 R=6926A9DF' in read(0x9FF6,0,0,160),'loader')
        require(all(word(a)==old for a,old,_ in SITES), 'restart Z30 to restore stock callbacks')
        if retain:
            require(get(OMIT,len(OMIT_STOCK))==OMIT_STOCK, 'stock loop already modified')
        blob = build(sweep,retain)
        verify(blob,sweep,retain)
        require(all(word(a)==old for a,old,_ in SITES),'changed callbacks')
        owner = word(0xC1D572F0)
        require(get(LCD,20)==struct.pack('<5I',0x143,0x4000,0x10000,111,timing.IRQ) and
                word(0xC180818C)==LCD and get(0xC1808170,1)==bytes(1) and
                get(0xC1D611C8,3)==bytes([3]*3) and get(0xC18A6811,3)[::2]==bytes([9,2]) and
                word(0xC1D613F8)==1 and owner==0xC1D83BBC and
                get(0xC1D616A1,1)==bytes(1), 'LCD owner changed')
        path = OUT/'marker-test.pat'
        path.write_bytes(blob)
        do_push(client,'test-pat',path,32768)
        status,base,size,edits,failure = struct.unpack('<5I',read(0x9FF9))
        print('loader',status,size,edits,hex(failure),flush=True)
        require(status==1 and size==len(card.parse(blob).tail) and edits==3+int(retain) and 0xC1800000<=base<0xC7A00000
                and base%65536==0,'unexpected loader reply')
        time.sleep(21 if sweep else 4)
        require(all(word(a)==base+off+1 for a,_,off in SITES),'callbacks changed')
        data = b''.join(get(base+j,4096) for j in range(0,size,4096))
        require(data[COLOR:0xC000]==image(base,sweep,retain)[COLOR:0xC000],'texture mismatch')
        rows = timing.decode(data[HEADER:timing.SIZE+128*N])
        records = [struct.unpack_from('<8I',data,RECORDS+32*i) for i in range(N)]
        path = OUT/f'marker-{time.time_ns()}.json'
        state = struct.unpack_from('<II',data,STATE)
        path.write_text(json.dumps(dict(protection="rectangle",region=REGION,state=state,base=base,records=records,rows=rows,sweep=sweep,overlap=struct.unpack_from('<II',data,STATE+108),retained=struct.unpack_from('<I',data,STATE+104)[0],recovery=struct.unpack_from('<II',data,STATE+8),ready=list(data[STATE+64:STATE+96]))),encoding='utf8')
        print(path, len(rows), state[0], 'final mask',rows[-1].get('gr1_mask'))
    finally:
        client.device.Close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--show-marker',action='store_true',help='replace TEST.PAT and display a temporary marker')
    parser.add_argument('--sweep',action='store_true',help='longer dynamic follow-up after the short marker')
    parser.add_argument('--retain',action='store_true',help='preserve marker through stock omission loop during sweep')
    parser.add_argument('--region',type=int,default=1,help='marker hardware region (default 1; not 0 or 5)')
    args = parser.parse_args()
    use_region(args.region)
    if args.show_marker:
        capture(args.sweep,args.retain)
    else:
        verify(build(args.sweep,args.retain),args.sweep,args.retain)
