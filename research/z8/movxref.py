# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import sys
import numpy as np
d=open(sys.argv[1] if len(sys.argv)>1 else 'eg2070_031200.bi','rb').read()
w=np.frombuffer(d[:len(d)//4*4],dtype='<u4').astype(np.int64)
movz=(w & 0xFF800000)==0xD2800000   # movz x, imm16, lsl hw
movk=(w & 0xFF800000)==0xF2800000
rd=w&31; hw=(w>>21)&3; imm=(w>>5)&0xFFFF
n=len(w)
val=np.full(n,-1,np.int64)
idx=np.nonzero(movz & (hw==0))[0]
for i in idx:
    v=int(imm[i]); r=int(rd[i]); j=i+1; k=0
    while j<n and k<6:
        if movk[j] and rd[j]==r: v|=int(imm[j])<<(16*int(hw[j]))
        elif (w[j]&31)==r and not movk[j]: break
        j+=1;k+=1
    val[i]=v if v < (1<<63) else -2
np.save('movval.npy', val)
v=val[val>0]
import collections
print(len(v)); print([(hex(k),c) for k,c in collections.Counter((v>>24).tolist()).most_common(8)])
