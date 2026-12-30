# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Decode a Nikon Z firmware container (Z30 / Z8 scheme): XOR mask C[col] ^ R[row] ^ B[block]
recovered from the plaintext statistics (zero bytes, zero-byte pairs, permutation masks).
Usage: decode_nikon_container.py Z_8_0312.bin OUT.bin  (writes the decoded container; module CRCs are
printed per module by the caller). On the Z30 C 1.20 container it matches the exact decoder except
8 data-heavy 64 KiB block masks. Research only; no firmware is distributed."""
import sys, struct, binascii
import numpy as np
raw=open(sys.argv[1],'rb').read()
body=np.frombuffer(raw[32:],dtype=np.uint8)
n=len(body); nb=(n+65535)//65536
pad=np.zeros(nb*65536,dtype=np.uint8); pad[:n]=body
A=pad.reshape(nb,256,256)  # [block,row,col]
valid=np.zeros(nb*65536,bool); valid[32:n]=True; V=valid.reshape(nb,256,256)
def mode(x):
    c=np.bincount(x.ravel(),minlength=256); return int(c.argmax())
# columns: enc[b,r,c]^enc[b,r,0] for zero plaintext -> C[c]^C[0]
C=np.zeros(256,np.uint8)
ref=A[:,:,0]
for c in range(256):
    m=V[:,:,c]&V[:,:,0]
    C[c]=mode((A[:,:,c]^ref)[m])
X=A^C[None,None,:]
B=np.zeros(nb,np.uint8)
for b in range(nb):
    m=V[b,0,:]
    B[b]=mode(X[b,0,:][m]) if m.any() else 0
R=np.zeros(256,np.uint8)
for it in range(4):
    Y=X^B[:,None,None]
    for r in range(256):
        R[r]=mode(Y[:,r,:][V[:,r,:]])
    R^=R[0]
    Z=X^R[None,:,None]
    score=np.zeros((256,256))
    for k in range(256):
        bs=[bb for bb in range(k,nb,256) if V[bb].any()]
        if not bs: continue
        data=np.concatenate([Z[bb].ravel() for bb in bs])
        same=data[:-1][data[:-1]==data[1:]]
        score[k]=np.bincount(same,minlength=256)+0.01*np.bincount(data,minlength=256)
    # the block masks are a permutation of 0..255 (as in the Z30 C 1.20 container)
    order=np.dstack(np.unravel_index(np.argsort(-score,axis=None),score.shape))[0]
    used_k=set(); used_v=set(); Bk=np.zeros(256,np.uint8)
    for k,v in order:
        if k in used_k or v in used_v: continue
        Bk[k]=v; used_k.add(k); used_v.add(v)
        if len(used_k)==256: break
    for bb in range(nb): B[bb]=Bk[bb%256]
Y=X^B[:,None,None]
dec=(Y^R[None,:,None]).ravel()[:n].copy()
dec[:32]=body[:32]
out=dec.tobytes()
print(out[:32], struct.unpack_from('>4I',out,32))
for i in range(4):
    name,start,size,r0,r1=struct.unpack_from('>16s4I',out,48+i*32)
    print(name,start,size,r0,r1)
print('crc', binascii.crc_hqx(out[:-16],0)==int.from_bytes(out[-16:-14],'big'), out[-16:].hex())
open(sys.argv[2],'wb').write(out)
