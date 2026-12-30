# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Disassembler for the subject-detection coprocessor's program: Beyond Architecture 2 (BA2), little-endian data.

  python research/detect/ba2.py EG.bin START END        file offsets in the program, hex (code runs at 0x40000000 + offset)

Encodings from https://github.com/alephsecurity/pyba2 (its plugin declares the BSD license). Load and store
offsets are counted in the access size, so K(rA) of a word access means rA + 4 * K. Only instructions known
to pyba2 are decoded; the groups 0xE and 0xF are not. See docs/subject-detect-research.md.
"""
import collections
import sys

PROGRAM, LENGTH = 0x105B4C4C - 0x10020000, 0xD4680          # in the C 1.20 EG image
# mnemonic|operands|encoding
TABLE = """\
bt.movi|rD,G|0x0 00 DD DDD0 GGGG
bt.trap|G|0x0 0000 0000 GGGG
bt.addi|rD,rD,G|0x0 00 DD DDD1 GGGG
bt.nop|G|0x0 00 00 0001 GGGG
bt.mov|rD,rA|0x0 01 DD DDDA AAAA
bt.rfe||0x0 01 00 0000 0000
bt.ei||0x0 01 00 0000 0001
bt.di||0x0 01 00 0000 0010
bt.sys||0x0 01 00 0000 0011
bt.add|rD,rD,rA|0x0 10 DD DDDA AAAA
bt.j|T|0x0 11 TT TTTT TTTT
bn.sb|N(rA),rB|0x2 00 BB BBBA AAAA NNNN NNNN
bn.lbz|rD,N(rA)|0x2 01 DD DDDA AAAA NNNN NNNN
bn.sh|M(rA),rB|0x2 10 BB BBBA AAAA 0MMM MMMM
bn.lhz|rD,M(rA)|0x2 10 DD DDDA AAAA 1MMM MMMM
bn.sw|K(rA),rB|0x2 11 BB BBBA AAAA 00KK KKKK
bn.lwz|rD,K(rA)|0x2 11 DD DDDA AAAA 01KK KKKK
bn.lws|rD,K(rA)|0x2 11 DD DDDA AAAA 10KK KKKK
bn.sd|J(rA),rB|0x2 11 BB BBBA AAAA 110J JJJJ
bn.ld|rD,J(rA)|0x2 11 DD DDDA AAAA 111J JJJJ
bn.addi|rD,rA,O|0x3 00 DD DDDA AAAA OOOO OOOO
bn.andi|rD,rA,N|0x3 01 DD DDDA AAAA NNNN NNNN
bn.ori|rD,rA,N|0x3 10 DD DDDA AAAA NNNN NNNN
bn.sfeqi|rA,O|0x3 11 00 000A AAAA OOOO OOOO
bn.sfnei|rA,O|0x3 11 00 001A AAAA OOOO OOOO
bn.sfgesi|rA,O|0x3 11 00 010A AAAA OOOO OOOO
bn.sfgeui|rA,O|0x3 11 00 011A AAAA OOOO OOOO
bn.sfgtsi|rA,O|0x3 11 00 100A AAAA OOOO OOOO
bn.sfgtui|rA,O|0x3 11 00 101A AAAA OOOO OOOO
bn.sflesi|rA,O|0x3 11 00 110A AAAA OOOO OOOO
bn.sfleui|rA,O|0x3 11 00 111A AAAA OOOO OOOO
bn.sfltsi|rA,O|0x3 11 01 000A AAAA OOOO OOOO
bn.sfltui|rA,O|0x3 11 01 001A AAAA OOOO OOOO
bn.sfeq|rA,rB|0x3 11 01 010A AAAA BBBB B---
bn.sfne|rA,rB|0x3 11 01 011A AAAA BBBB B---
bn.sfges|rA,rB|0x3 11 01 100A AAAA BBBB B---
bn.sfgeu|rA,rB|0x3 11 01 101A AAAA BBBB B---
bn.sfgts|rA,rB|0x3 11 01 110A AAAA BBBB B---
bn.sfgtu|rA,rB|0x3 11 01 111A AAAA BBBB B---
bn.extbz|rD,rA|0x3 11 10 -00A AAAA DDDD D000
bn.extbs|rD,rA|0x3 11 10 -00A AAAA DDDD D001
bn.exthz|rD,rA|0x3 11 10 -00A AAAA DDDD D010
bn.exths|rD,rA|0x3 11 10 -00A AAAA DDDD D011
bn.ff1|rD,rA|0x3 11 10 -00A AAAA DDDD D100
bn.clz|rD,rA|0x3 11 10 -00A AAAA DDDD D101
bn.bitrev|rD,rA|0x3 11 10 -00A AAAA DDDD D110
bn.swab|rD,rA|0x3 11 10 -00A AAAA DDDD D111
bn.mfspr|rD,rA|0x3 11 10 -01A AAAA DDDD D000
bn.mtspr|rA,rB|0x3 11 10 -01A AAAA BBBB B001
bn.abs|rD,rA|0x3 11 10 -10A AAAA DDDD D000
bn.sqr|rD,rA|0x3 11 10 -10A AAAA DDDD D001
bn.sqra|rD,rA|0x3 11 10 -10A AAAA DDDD D010
bn.casei|rA,N|0x3 11 11 -00A AAAA NNNN NNNN
bn.beqi|rB,E,P|0x4 00 00 EEEB BBBB PPPP PPPP
bn.bnei|rB,E,P|0x4 00 01 EEEB BBBB PPPP PPPP
bn.bgesi|rB,E,P|0x4 00 10 EEEB BBBB PPPP PPPP
bn.bgtsi|rB,E,P|0x4 00 11 EEEB BBBB PPPP PPPP
bn.blesi|rB,E,P|0x4 01 00 EEEB BBBB PPPP PPPP
bn.bltsi|rB,E,P|0x4 01 01 EEEB BBBB PPPP PPPP
bn.j|Z|0x4 01 10 ZZZZ ZZZZ ZZZZ ZZZZ
bn.bf|S|0x4 01 11 0010 SSSS SSSS SSSS
bn.bnf|S|0x4 01 11 0011 SSSS SSSS SSSS
bn.bo|S|0x4 01 11 0100 SSSS SSSS SSSS
bn.bno|S|0x4 01 11 0101 SSSS SSSS SSSS
bn.bc|S|0x4 01 11 0110 SSSS SSSS SSSS
bn.bnc|S|0x4 01 11 0111 SSSS SSSS SSSS
bn.entri|F,N|0x4 01 11 1010 FFFF NNNN NNNN
bn.reti|F,N|0x4 01 11 1011 FFFF NNNN NNNN
bn.rtnei|F,N|0x4 01 11 1100 FFFF NNNN NNNN
bn.return||0x4 01 11 1101 --00 ---- ----
bn.jalr|rA|0x4 01 11 1101 --01 AAAA A---
bn.jr|rA|0x4 01 11 1101 --10 AAAA A---
bn.jal|s|0x4 10 ss ssss ssss ssss ssss
bn.mlwz|rD,K(rA),C|0x5 00 DD DDDA AAAA CCKK KKKK
bn.msw|K(rA),rB,C|0x5 01 BB BBBA AAAA CCKK KKKK
bn.mld|rD,H(rA),C|0x5 10 DD DDDA AAAA CC0H HHHH
bn.msd|H(rA),rB,C|0x5 10 BB BBBA AAAA CC1H HHHH
bn.lwza|rD,rA,L|0x5 11 DD DDDA AAAA 1100 LLLL
bn.swa|rA,rB,L|0x5 11 BB BBBA AAAA 1101 LLLL
bn.and|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B000
bn.or|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B001
bn.xor|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B010
bn.nand|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B011
bn.add|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B100
bn.sub|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B101
bn.sll|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B110
bn.srl|rD,rA,rB|0x6 00 DD DDDA AAAA BBBB B111
bn.sra|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B000
bn.ror|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B001
bn.cmov|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B010
bn.mul|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B011
bn.div|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B100
bn.divu|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B101
bn.mac|rA,rB|0x6 01 00 000A AAAA BBBB B110
bn.macs|rA,rB|0x6 01 00 001A AAAA BBBB B110
bn.macsu|rA,rB|0x6 01 00 010A AAAA BBBB B110
bn.macuu|rA,rB|0x6 01 00 011A AAAA BBBB B110
bn.smactt|rA,rB|0x6 01 00 100A AAAA BBBB B110
bn.smacbb|rA,rB|0x6 01 00 101A AAAA BBBB B110
bn.smactb|rA,rB|0x6 01 00 110A AAAA BBBB B110
bn.umactt|rA,rB|0x6 01 00 111A AAAA BBBB B110
bn.umacbb|rA,rB|0x6 01 01 000A AAAA BBBB B110
bn.umactb|rA,rB|0x6 01 01 001A AAAA BBBB B110
bn.msu|rA,rB|0x6 01 01 010A AAAA BBBB B110
bn.msus|rA,rB|0x6 01 01 011A AAAA BBBB B110
bn.addc|rD,rA,rB|0x6 01 DD DDDA AAAA BBBB B111
bn.subb|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B000
bn.flb|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B001
bn.mulhu|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B010
bn.mulh|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B011
bn.mod|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B100
bn.modu|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B101
bn.aadd|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B110
bn.cmpxchg|rD,rA,rB|0x6 10 DD DDDA AAAA BBBB B111
bn.slli|rD,rA,H|0x6 11 DD DDDA AAAA HHHH H-00
bn.srli|rD,rA,H|0x6 11 DD DDDA AAAA HHHH H-01
bn.srai|rD,rA,H|0x6 11 DD DDDA AAAA HHHH H-10
bn.rori|rD,rA,H|0x6 11 DD DDDA AAAA HHHH H-11
fn.add.s|rD,rA,rB|0x7 00 DD DDDA AAAA BBBB B000
fn.sub.s|rD,rA,rB|0x7 00 DD DDDA AAAA BBBB B001
fn.mul.s|rD,rA,rB|0x7 00 DD DDDA AAAA BBBB B010
fn.div.s|rD,rA,rB|0x7 00 DD DDDA AAAA BBBB B011
bn.adds|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B000
bn.subs|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B001
bn.neg|rD,rB|0x7 01 DD DDD0 0000 BBBB B001
bn.xaadd|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B010
bn.xcmpxchg|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B011
bn.max|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B100
bn.min|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B101
bn.lim|rD,rA,rB|0x7 01 DD DDDA AAAA BBBB B110
bn.slls|rD,rA,rB|0x7 10 DD DDDA AAAA BBBB B-00
bn.sllis|rD,rA,H|0x7 10 DD DDDA AAAA HHHH H-01
fn.ftoi.s|rD,rA|0x7 11 10 --0A AAAA DDDD D000
fn.itof.s|rD,rA|0x7 11 10 --0A AAAA DDDD D001
bw.sb|h(rA),rB|0x8 00 BB BBBA AAAA hhhh hhhh hhhh hhhh hhhh hhhh hhhh hhhh
bw.lbz|rD,h(rA)|0x8 01 DD DDDA AAAA hhhh hhhh hhhh hhhh hhhh hhhh hhhh hhhh
bw.sh|i(rA),rB|0x8 10 BB BBBA AAAA 0iii iiii iiii iiii iiii iiii iiii iiii
bw.lhz|rD,i(rA)|0x8 10 DD DDDA AAAA 1iii iiii iiii iiii iiii iiii iiii iiii
bw.sw|w(rA),rB|0x8 11 BB BBBA AAAA 00ww wwww wwww wwww wwww wwww wwww wwww
bw.lwz|rD,w(rA)|0x8 11 DD DDDA AAAA 01ww wwww wwww wwww wwww wwww wwww wwww
bw.lws|rD,w(rA)|0x8 11 DD DDDA AAAA 10ww wwww wwww wwww wwww wwww wwww wwww
bw.sd|v(rA),rB|0x8 11 BB BBBA AAAA 110v vvvv vvvv vvvv vvvv vvvv vvvv vvvv
bw.ld|rD,v(rA)|0x8 11 DD DDDA AAAA 111v vvvv vvvv vvvv vvvv vvvv vvvv vvvv
bw.addi|rD,rA,g|0x9 00 DD DDDA AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.andi|rD,rA,h|0x9 01 DD DDDA AAAA hhhh hhhh hhhh hhhh hhhh hhhh hhhh hhhh
f.abs.s|rD,rA|0x9 01 DD DDDA AAAA 1111 1111 1111 1111 1111 1111 1111 1110
bw.ori|rD,rA,h|0x9 10 DD DDDA AAAA hhhh hhhh hhhh hhhh hhhh hhhh hhhh hhhh
bw.sfeqi|rA,g|0x9 11 01 10-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfnei|rA,g|0x9 11 01 11-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfgesi|rA,g|0x9 11 10 00-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfgeui|rA,g|0x9 11 10 01-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfgtsi|rA,g|0x9 11 10 10-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfgtui|rA,g|0x9 11 10 11-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sflesi|rA,g|0x9 11 11 00-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfleui|rA,g|0x9 11 11 01-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfltsi|rA,g|0x9 11 11 10-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.sfltui|rA,g|0x9 11 11 11-A AAAA gggg gggg gggg gggg gggg gggg gggg gggg
bw.beqi|rB,I,u|0xa 00 00 00II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bnei|rB,I,u|0xa 00 00 01II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgesi|rB,I,u|0xa 00 00 10II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgtsi|rB,I,u|0xa 00 00 11II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.blesi|rB,I,u|0xa 00 01 00II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bltsi|rB,I,u|0xa 00 01 01II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgeui|rB,I,u|0xa 00 01 10II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgtui|rB,I,u|0xa 00 01 11II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bleui|rB,I,u|0xa 00 10 00II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bltui|rB,I,u|0xa 00 10 01II IIIB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.beq|rA,rB,u|0xa 00 10 10AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bne|rA,rB,u|0xa 00 10 11AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bges|rA,rB,u|0xa 00 11 00AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgts|rA,rB,u|0xa 00 11 01AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgeu|rA,rB,u|0xa 00 11 10AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.bgtu|rA,rB,u|0xa 00 11 11AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.jal|z|0xa 01 00 00-- ---- zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.j|z|0xa 01 00 01-- ---- zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.bf|z|0xa 01 00 10-- ---- zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.bnf|z|0xa 01 00 11-- ---- zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.ja|g|0xa 01 01 00-- ---- gggg gggg gggg gggg gggg gggg gggg gggg
bw.jma|rD,z|0xa 01 01 01DD DDD0 zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.jmal|rD,z|0xa 01 01 01DD DDD1 zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.lma|rD,z|0xa 01 01 10DD DDD0 zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.sma|rB,z|0xa 01 01 10BB BBB1 zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
bw.casewi|rB,z|0xa 01 01 11BB BBB0 zzzz zzzz zzzz zzzz zzzz zzzz zzzz zzzz
fw.beq.s|rA,rB,u|0xa 01 10 00AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
fw.bne.s|rA,rB,u|0xa 01 10 01AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
fw.bge.s|rA,rB,u|0xa 01 10 10AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
fw.bgt.s|rA,rB,u|0xa 01 10 11AA AAAB BBBB uuuu uuuu uuuu uuuu uuuu uuuu uuuu
bw.mfspr|rD,rA,o|0xa 10 DD DDDA AAAA oooo oooo oooo oooo oooo oooo ---- -000
bw.mtspr|rA,rB,o|0xa 10 BB BBBA AAAA oooo oooo oooo oooo oooo oooo ---- -001
bw.addci|rD,rA,p|0xa 10 DD DDDA AAAA pppp pppp pppp pppp pppp pppp ---- -010
bw.divi|rD,rA,p|0xa 10 DD DDDA AAAA pppp pppp pppp pppp pppp pppp ---- -011
bw.divui|rD,rA,o|0xa 10 DD DDDA AAAA oooo oooo oooo oooo oooo oooo ---- -100
bw.muli|rD,rA,p|0xa 10 DD DDDA AAAA pppp pppp pppp pppp pppp pppp ---- -101
bw.xori|rD,rA,p|0xa 10 DD DDDA AAAA pppp pppp pppp pppp pppp pppp ---- -110
bw.mulas|rD,rA,rB,H|0xa 11 DD DDDA AAAA BBBB BHHH HH-- ---- ---- ---- --00 0000
bw.muluas|rD,rA,rB,H|0xa 11 DD DDDA AAAA BBBB BHHH HH-- ---- ---- ---- --00 0001
bw.mulras|rD,rA,rB,H|0xa 11 DD DDDA AAAA BBBB BHHH HH-- ---- ---- ---- --00 0010
bw.muluras|rD,rA,rB,H|0xa 11 DD DDDA AAAA BBBB BHHH HH-- ---- ---- ---- --00 0011
bw.mulsu|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --00 0100
bw.mulhsu|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --00 0101
bw.mulhlsu|rD,rQ,rA,rB|0xa 11 DD DDDA AAAA BBBB BQQQ QQ-- ---- ---- ---- --00 0110
bw.smultt|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 0000
bw.smultb|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 0001
bw.smulbb|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 0010
bw.smulwb|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 0011
bw.smulwt|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 0100
bw.umultt|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 1000
bw.umultb|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 1001
bw.umulbb|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 1010
bw.umulwb|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 1011
bw.umulwt|rD,rA,rB|0xa 11 DD DDDA AAAA BBBB B--- ---- ---- ---- ---- --10 1100
bw.smadtt|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 0000
bw.smadtb|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 0001
bw.smadbb|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 0010
bw.smadwb|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 0011
bw.smadwt|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 0100
bw.umadtt|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 1000
bw.umadtb|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 1001
bw.umadbb|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 1010
bw.umadwb|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 1011
bw.umadwt|rD,rA,rB,rR|0xa 11 DD DDDA AAAA BBBB BRRR RR-- ---- ---- ---- --11 1100
bw.copdss|rD,rA,rB,y|0xb 00 DD DDDA AAAA BBBB Byyy yyyy yyyy yyyy yyyy yyyy yyyy
bw.copd|rD,g,H|0xb 01 DD DDDH HHHH gggg gggg gggg gggg gggg gggg gggg gggg
bw.cop|g,x|0xb 10 xx xxxx xxxx gggg gggg gggg gggg gggg gggg gggg gggg
bg.sb|Y(rA),rB|0xc 00 BB BBBA AAAA YYYY YYYY YYYY YYYY
bg.lbz|rD,Y(rA)|0xc 01 DD DDDA AAAA YYYY YYYY YYYY YYYY
bg.sh|X(rA),rB|0xc 10 BB BBBA AAAA 0XXX XXXX XXXX XXXX
bg.lhz|rD,X(rA)|0xc 10 DD DDDA AAAA 1XXX XXXX XXXX XXXX
bg.sw|W(rA),rB|0xc 11 BB BBBA AAAA 00WW WWWW WWWW WWWW
bg.lwz|rD,W(rA)|0xc 11 DD DDDA AAAA 01WW WWWW WWWW WWWW
bg.lws|rD,W(rA)|0xc 11 DD DDDA AAAA 10WW WWWW WWWW WWWW
bg.sd|V(rA),rB|0xc 11 BB BBBA AAAA 110V VVVV VVVV VVVV
bg.ld|rD,V(rA)|0xc 11 DD DDDA AAAA 111V VVVV VVVV VVVV
bg.beqi|rB,I,U|0xd 00 00 00II IIIB BBBB UUUU UUUU UUUU
bg.bnei|rB,I,U|0xd 00 00 01II IIIB BBBB UUUU UUUU UUUU
bg.bgesi|rB,I,U|0xd 00 00 10II IIIB BBBB UUUU UUUU UUUU
bg.bgtsi|rB,I,U|0xd 00 00 11II IIIB BBBB UUUU UUUU UUUU
bg.blesi|rB,I,U|0xd 00 01 00II IIIB BBBB UUUU UUUU UUUU
bg.bltsi|rB,I,U|0xd 00 01 01II IIIB BBBB UUUU UUUU UUUU
bg.bgeui|rB,I,U|0xd 00 01 10II IIIB BBBB UUUU UUUU UUUU
bg.bgtui|rB,I,U|0xd 00 01 11II IIIB BBBB UUUU UUUU UUUU
bg.bleui|rB,I,U|0xd 00 10 00II IIIB BBBB UUUU UUUU UUUU
bg.bltui|rB,I,U|0xd 00 10 01II IIIB BBBB UUUU UUUU UUUU
bg.beq|rA,rB,U|0xd 00 10 10AA AAAB BBBB UUUU UUUU UUUU
bg.bne|rA,rB,U|0xd 00 10 11AA AAAB BBBB UUUU UUUU UUUU
bg.bges|rA,rB,U|0xd 00 11 00AA AAAB BBBB UUUU UUUU UUUU
bg.bgts|rA,rB,U|0xd 00 11 01AA AAAB BBBB UUUU UUUU UUUU
bg.bgeu|rA,rB,U|0xd 00 11 10AA AAAB BBBB UUUU UUUU UUUU
bg.bgtu|rA,rB,U|0xd 00 11 11AA AAAB BBBB UUUU UUUU UUUU
bg.jal|t|0xd 01 00 tttt tttt tttt tttt tttt tttt
bg.j|t|0xd 01 01 tttt tttt tttt tttt tttt tttt
bg.bf|t|0xd 01 10 tttt tttt tttt tttt tttt tttt
bg.bnf|t|0xd 01 11 tttt tttt tttt tttt tttt tttt
bg.addi|rD,rA,Y|0xd 10 DD DDDA AAAA YYYY YYYY YYYY YYYY
fg.beq.s|rA,rB,U|0xd 11 00 00AA AAAB BBBB UUUU UUUU UUUU
fg.bne.s|rA,rB,U|0xd 11 00 01AA AAAB BBBB UUUU UUUU UUUU
fg.bge.s|rA,rB,U|0xd 11 00 10AA AAAB BBBB UUUU UUUU UUUU
fg.bgt.s|rA,rB,U|0xd 11 00 11AA AAAB BBBB UUUU UUUU UUUU
"""

SIG=set('GLIOPTUSVWXYZsptuvigz'); REL=set('PTUSZstuz'); REG=set('ABRDQ')
T=collections.defaultdict(list)
for l in TABLE.splitlines():
    m,a,e=l.split('|'); p=e.split(); enc=format(int(p[0],16),'04b')+''.join(p[1:]); n=len(enc)
    mask=int(''.join('1' if c in'01' else '0' for c in enc),2); val=int(''.join(c if c in'01' else '0' for c in enc),2)
    f={}
    for i,c in enumerate(enc):
        if c not in '01-': f.setdefault(c,[]).append(n-1-i)
    T[int(p[0],16)].append((m,a,n//8,mask,val,f))
SIZE=[2,2,3,3,3,3,3,3,6,6,6,6,4,4,0,0]
def dec(b,o):
    g=b[o]>>4
    if not SIZE[g]: return None
    n=SIZE[g]; w=int.from_bytes(b[o:o+n],'big')
    if g==0 and w>>4==0: return (n,'bt.trap','G',{'G':w&15})
    for m,a,k,mask,val,f in T[g]:
        if w&mask!=val: continue
        v={}
        for c,bits in f.items():
            x=0
            if c in REG:
                for q in bits: x=x*2|(w>>q&1)
            else:
                for i,q in enumerate(bits): x|=(w>>q&1)<<i
                if c in SIG and x>>(len(bits)-1): x-=1<<len(bits)
            v[c]=x+o if c in REL else x
        if m=='bt.movi' and v['D']==0: continue
        if m=='bt.addi' and v['D']==0: continue
        if m=='bt.mov' and v['D']==0 and v['A']<4: continue
        if m=='bn.subs' and v['A']==0: continue
        return (n,m,a,v)
    return None
def text(i):
    n,m,a,v=i; s=''
    for c in a: s+= (str(v[c]) if c in REG else hex(v[c])) if c in v else c
    return f'{m:10} {s}'
END={'bt.j','bn.j','bg.j','bw.j','bn.jr','bn.return','bn.reti','bn.rtnei','bt.rfe','bw.ja'}
def flow(i):
    n,m,a,v=i; t=[v[c] for c in v if c in REL] if (m.split('.')[1][0] in 'bj' and 'bitrev' not in m) else []
    return t,m in END
def crawl(b,starts):
    seen={}; bad=[]; calls=collections.Counter(); todo=list(starts); src={}
    while todo:
        o=todo.pop()
        while 0<=o<len(b)-6 and o not in seen:
            i=dec(b,o)
            if not i: bad.append((o,src.get(o))); break
            seen[o]=i; t,e=flow(i)
            for x in t:
                if i[1].endswith('.jal'): calls[x]+=1
                src.setdefault(x,o); todo.append(x)
            if e: break
            src.setdefault(o+i[0],o); o+=i[0]
    return seen,bad,calls


def main():
    image, start, end = sys.argv[1], int(sys.argv[2], 16), int(sys.argv[3], 16)
    with open(image, 'rb') as f:
        f.seek(PROGRAM)
        b = f.read(LENGTH)
    while start < end:
        i = dec(b, start)
        if not i:
            raise SystemExit(f'{start:#x}: {b[start:start + 6].hex()} is no known instruction')
        print(f'{start:6x}  {b[start:start + i[0]].hex():12}  {text(i)}')
        start += i[0]


if __name__ == '__main__':
    main()
