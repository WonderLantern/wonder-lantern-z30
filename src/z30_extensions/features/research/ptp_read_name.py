# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""USB command 0x9FFB ReadNamed(name0, name1, name2, offset, max_len): read any file directly in A:\\Z30\\.

The resident's ReadFile (0x9FF6) knows only the names built into the flashed EG. This one comes with
the card patch, through the resident's hook for more commands (debug_ptp, state +0x60). It only reads,
and takes no path: A:\\Z30\\LINUX holds the Wi-Fi password.

  python tools/z30_ptp_xfer.py pull-name TCPTEST.LOG --out build/TCPTEST.LOG
"""

import struct

from ...assembly import assemble, constant as c, invoke as n
from ..card import debug_ptp as px, loader as cl

OP_READ_NAMED = 0x9FFB
NAME_BYTES = 12
FOLDER = b'A:\\Z30\\'
SIZES = dict(idle=8, read=512, handler=48, install=64)
PATH = 60  # in the stack frame, after the file object (+8) and the byte count (+56)


def add(plan):
    folder = plan.alloc(FOLDER + b'\0')
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    record = plan.alloc(struct.pack('<7I', OP_READ_NAMED, 1, 0, 0, f['read'] | 1, f['idle'] | 1, f['idle'] | 1))
    # Used when no USB command has made the resident's own state block yet.
    state = plan.alloc(
        bytes(px.S_EXT_HANDLER) + struct.pack('<I', f['handler'] | 1) + bytes(px.STATE_BYTES - px.S_EXT_HANDLER - 4)
    )
    codes = dict(
        idle='movs r0,#0;bx lr;',
        handler=f'movw r1,#{OP_READ_NAMED};cmp r0,r1;bne other;{c("r0", record)}bx lr;other:movs r0,#0;bx lr;',
        install=f"""{c('r0', px.DEBUG_STATE_CELL)}ldr r1,[r0];cmp r1,#0;bne have;{c('r1', state)}str r1,[r0];b done;
            have:{c('r2', f['handler'] | 1)}str r2,[r1,#{px.S_EXT_HANDLER}];done:movs r0,#1;bx lr;""",
        read=f"""push {{r4-r9,lr}};sub sp,#100;mov r4,r1;
            ldr r0,[r4];subs r0,#12;lsrs r0,r0,#2;cmp r0,#5;bne bad;
            add r5,sp,#{PATH};{c('r1', folder)}movs r2,#{len(FOLDER)};
            prefix:ldrb r0,[r1],#1;strb r0,[r5],#1;subs r2,#1;bne prefix;
            add r1,r4,#12;movs r2,#{NAME_BYTES};
            name:ldrb r0,[r1],#1;cmp r0,#0;beq named;
            cmp r0,#33;blo bad;cmp r0,#126;bhi bad;cmp r0,#47;beq bad;cmp r0,#58;beq bad;cmp r0,#92;beq bad;
            strb r0,[r5],#1;subs r2,#1;bne name;
            named:cmp r2,#{NAME_BYTES};beq bad;movs r0,#0;strb r0,[r5];
            ldr r6,[r4,#24];ldr r7,[r4,#28];
            {n(px.DATA_CAPACITY)}cmp r7,r0;it hi;movhi r7,r0;
            {n(px.DATA_BUFFER)}mov r8,r0;
            add r0,sp,#8;movs r1,#48;{n(cl.MEMSET)}mvn r0,#0;str r0,[sp,#16];
            add r0,sp,#8;add r1,sp,#{PATH};{n(cl.SET_PATH)}
            add r0,sp,#8;movs r1,#0;movs r2,#0;{n(cl.OPEN)}{c('r1', cl.SUCCESS)}cmp r0,r1;bne unopened;
            movs r9,#0;
            skip:cmp r7,#0;beq close;cmp r6,#0;beq last;
            mov r2,r6;cmp r2,r7;it hi;movhi r2,r7;movs r0,#0;str r0,[sp,#56];
            add r0,sp,#8;mov r1,r8;add r3,sp,#56;{n(cl.READ)}{c('r1', cl.SUCCESS)}cmp r0,r1;bne close;
            ldr r0,[sp,#56];cmp r0,#0;beq close;subs r6,r6,r0;b skip;
            last:movs r0,#0;str r0,[sp,#56];
            add r0,sp,#8;mov r1,r8;mov r2,r7;add r3,sp,#56;{n(cl.READ)}{c('r1', cl.SUCCESS)}cmp r0,r1;bne close;
            ldr r9,[sp,#56];
            close:add r0,sp,#8;{n(cl.CLOSE)}
            cmp r9,#0;beq send;mov r0,r8;mov r1,r9;{n(px.CACHE_CLEAN)}
            send:mov r0,r4;mov r1,r8;mov r2,r9;mvn r3,#0;{n(px.SEND_DATA)}
            movw r1,#{px.OK};cmp r0,#0;bne reply;movw r1,#{px.INCOMPLETE};b reply;
            unopened:ldr r0,[sp,#16];cmp r0,#0;blt failed;{n(cl.FD_CLOSE)}
            failed:movw r1,#{px.GENERAL_ERROR};b reply;
            bad:movw r1,#{px.INVALID_PARAMETER};
            reply:movs r0,#0;str r0,[sp];mov r2,r0;mov r3,r0;mov r0,r4;{n(px.RESPOND)}
            movs r0,#0;add sp,#100;pop {{r4-r9,pc}};""",
    )
    for name, code in codes.items():
        plan.put(f[name], assemble(code, f[name], SIZES[name]))
    plan.on_load(f['install'])
    plan.features['ptp_read_name'] = dict(
        opcode=hex(OP_READ_NAMED), camera_verified=False, functions={k: hex(v | 1) for k, v in f.items()}
    )
