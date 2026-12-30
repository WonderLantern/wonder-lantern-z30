# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Repeat only a completed rectangular marker test without changing its live code."""
import json
import struct
import time

from gr1_marker import (use_region, OUT, RID, STATE, RECORDS, CODE, MERGE, COLOR, HEADER, N,
                        build, card, image, require, timing)


def rearm(base, data):
    require(0xC1800000 <= base <= 0xC7A00000-len(data) and base%65536==0, 'unexpected marker base')
    original = image(base,True,True)
    require(len(data)==len(original), 'size')
    for a,b in ((0,HEADER),(CODE,STATE),(MERGE,COLOR)):
        require(data[a:b]==original[a:b], 'different marker code')
    require(struct.unpack_from('<4sIII',data,HEADER)==(b'GR1D',N,N,N*8), 'still active')
    require(struct.unpack_from('<I',data,STATE)[0]==2 and
            struct.unpack_from('<I',data,RECORDS+127*32)[0] in (1,32), 'unclean exit')
    # Only telemetry and state flags. Keep all published graphics and readiness bits.
    spans = [(RECORDS,RECORDS+N*32),(STATE+104,STATE+116),(STATE,STATE+16),(HEADER+4,HEADER+16)]
    edits = [card.CardEdit(base+a,data[a:b],bytes(b-a),[]) for a,b in spans]
    blob = card.pack(card.CardPatch(RID, b'GR1R', [], edits))
    class Buffer:
        def __init__(self):
            self.buf = bytearray(data)
        def read(self,addr,n):
            return self.buf[addr-base:addr-base+n]
        def write(self,addr,src):
            if addr==0xC4000000 and src==b'GR1R':
                return
            require((addr-base,addr-base+len(src)) in spans,'out of scope')
            self.buf[addr-base:addr-base+len(src)]=src
    sim = Buffer()
    card.load(card.parse(blob),sim,0xC4000000,RID)
    require(sim.buf[COLOR:]==data[COLOR:] and sim.buf[STATE+64:STATE+96]==data[STATE+64:STATE+96]
            and not any(sim.buf[HEADER+4:HEADER+16]),'replay check')
    return blob


def repeat(run=False):
    from inspect_camera_usb import device_info
    from z30_ptp_xfer import WpdClient, do_push
    client = WpdClient('Z 30')
    def read(op,*args):
        rc,data = client.read_data(op,args)
        require(rc==0x2001 and data, 'device response')
        return bytes(data)
    def get(a,n):
        b=read(0x9FF1,a,n)
        require(len(b)==n,'length')
        return b
    try:
        info=device_info(read(0x1001))
        require((info['model'],info['firmware'])==('Z 30','V1.20'),'model')
        require(b'V=0205 R=6926A9DF' in read(0x9FF6,0,0,160),'loader')
        last=json.loads(sorted(OUT.glob('marker-*.json'))[-1].read_text())
        require(last.get('protection')=='rectangle','missing original log')
        region=last.get('region',1)
        use_region(region)
        print('region',region,flush=True)
        base=last['base']
        require(0xC1800000<=base<0xC79E0000 and base%65536==0,'base')
        patch=card.parse(build(True,True))
        for e in patch.edits:
            require(get(e.address,len(e.expected))==card.relocate(e.replacement,e.relocs,base-patch.link_base),
                    'restart detected or different program')
        def snapshot():
            return b''.join(get(base+i,4096) for i in range(0,0x14000,4096))
        blob=rearm(base,snapshot())
        require(get(0xC1D572F0,4)==struct.pack('<I',0xC1D83BBC) and
                get(0xC1808170,1)==bytes(1) and get(0xC18A6811,3)[::2]==bytes([9,2]),'owner changed')
        slot=int.from_bytes(get(0xC1D838A4,4),'little')
        require(slot in (0,5),'unknown focus slot')
        x,y,r,b=struct.unpack('<4h',get(0xC1D61572+32*slot,8))
        print('AF',slot,x,y,r,b,flush=True)
        if not run:
            return
        require(r-x==48 and b-y==42 and (r<=320 or x>=400 or b<=56 or y>=88),'start outside marker')
        path=OUT/'marker-repeat.pat'
        path.write_bytes(blob)
        do_push(client,'test-pat',path,32768)
        status,_,size,edits,_=struct.unpack('<5I',read(0x9FF9))
        require((status,size,edits)==(1,4,4),f'loader {status}')
        print('Repeat started',flush=True)
        time.sleep(20)
        data=snapshot()
        rows=timing.decode(data[HEADER:timing.SIZE+128*N])
        records=[struct.unpack_from('<8I',data,RECORDS+32*i) for i in range(N)]
        path=OUT/f'marker-{time.time_ns()}.json'
        summary=dict(protection='rectangle',region=region,base=base,state=struct.unpack_from('<II',data,STATE),
                     records=records,rows=rows,sweep=True,overlap=struct.unpack_from('<II',data,STATE+108),
                     retained=struct.unpack_from('<I',data,STATE+104)[0],
                     recovery=struct.unpack_from('<II',data,STATE+8),ready=list(data[STATE+64:STATE+96]))
        path.write_text(json.dumps(summary),encoding='utf8')
        print(path,len(rows),summary['overlap'],rows[-1].get('gr1_mask'))
    finally:
        client.device.Close()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeat',action='store_true',help='replace TEST.PAT and repeat the marker once')
    repeat(parser.parse_args().repeat)
