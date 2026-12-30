# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import numpy as np, sys
BASE=int(sys.argv[1],16) if len(sys.argv)>1 else 0x40160000
d=open(sys.argv[2] if len(sys.argv)>2 else 'eg2070_031200.bi','rb').read()
w=np.frombuffer(d[:len(d)//4*4],dtype='<u4')
pc=np.arange(len(w),dtype=np.int64)*4+BASE
adrp=(w & 0x9F000000)==0x90000000
immlo=(w>>29)&3; immhi=(w>>5)&0x7FFFF
imm=((immhi.astype(np.int64)<<2)|immlo)
imm=np.where(imm>=(1<<20), imm-(1<<21), imm)
page=(pc & ~0xfff) + (imm<<12)
rd=w & 31
# next instruction add xD, xN, #imm (64-bit, shift 0 or 12)
nxt=np.roll(w,-1)
isadd=((nxt & 0xFF800000)==0x91000000)
addrn=(nxt>>5)&31
addimm=((nxt>>10)&0xFFF).astype(np.int64)
addimm=np.where((nxt>>22)&1, addimm<<12, addimm)
# also ldr (unsigned imm, 64-bit) xT,[xN,#imm*8]
isldr=((nxt & 0xFFC00000)==0xF9400000)
ldrimm=((nxt>>10)&0xFFF).astype(np.int64)*8
tgt=np.where(adrp&isadd&(addrn==rd), page+addimm, np.where(adrp&isldr&(((nxt>>5)&31)==rd), page+ldrimm, -1))
np.save('xref_tgt.npy', tgt)
print('pairs', int((tgt>=0).sum()))
