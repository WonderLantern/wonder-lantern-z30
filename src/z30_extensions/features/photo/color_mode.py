# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One WL.CFG record for both colour engines. Only the active slot is exposed to hooks."""
from ...assembly import constant as c, invoke as n
from ..menu.layout import RESULT

TAG = int.from_bytes(b'WCL1', 'little')
STOCK, LUT, CLOUD = 0, 1, 2
# Spare words in the NP3 page before its header. PC is encoded as value + 1 (Auto is 0).
LAST_CLOUD, PC, ACTIVE, PREVIOUS = 12, 16, 20, 24
RECOVERING = 36
SAVE_BYTES = 512


def save(f, last_lut):
    """r0 = preferred engine if both slots are nonzero during a menu change.
    Payload: mode, last LUT, last Cloud, packed strength / saved PC / fallback.
    Active and fallback encode stock as 0, LUT as 1..16 and Cloud as 17..32.
    The dial strip already applied its choice in RAM before calling this routine.
    """
    from .photo_lut import PICTURE_CONTROL_KEY, PROP_GET
    from .photo_lut_ui import PENDING as lut_pending
    from .cloud_np3_ui import PENDING as cloud_pending
    call = lambda key: n(f[key])
    return f"""
        push {{r4-r10,lr}};sub sp,#16;mov r10,r0;
        {call('plut_get')}movs r4,r0;beq fail;
        {call('np3_get')}movs r5,r0;beq fail;
        ldr r6,[r4];ldr r7,[r5];ldr r8,[r4,#{last_lut}];ldr r9,[r5,#{LAST_CLOUD}];
        cmp r10,#{CLOUD};beq stage_cloud;
        ldrb r0,[r4,#{lut_pending}];cmp r0,#0;it ne;subne r6,r0,#1;b staged;
        stage_cloud:ldr r0,[r5,#{cloud_pending}];cmp r0,#0;it ne;subne r7,r0,#1;
        staged:cmp r6,#16;bhi fail;cmp r7,#16;bhi fail;
        cmp r6,#0;beq no_lut;mov r8,r6;
        cmp r7,#0;beq lut;cmp r10,#{CLOUD};beq cloud;
        lut:movs r7,#0;movs r0,#{LUT};b pack;
        no_lut:movs r0,#{STOCK};cmp r7,#0;beq pack;
        cloud:movs r6,#0;mov r9,r7;movs r0,#{CLOUD};
        pack:str r0,[sp];str r8,[sp,#4];str r9,[sp,#8];
        mov r10,r6;cmp r7,#0;it ne;addne r10,r7,#16;
        movs r0,#0;cmp r7,#0;beq strength;
        ldr r0,[r5,#{PC}];cmp r0,#0;bne strength;
        {c('r0', PICTURE_CONTROL_KEY)}{n(PROP_GET)}cmp r0,#255;bhi fail;adds r0,#1;
        strength:ldrb r1,[r4,#{lut_pending + 1}];cmp r1,#0;ite eq;ldreq r1,[r4,#64];subne r1,r1,#1;
        cmp r1,#3;bhi fail;orr r1,r1,r0,lsl #8;
        ldr r2,[r5,#{ACTIVE}];cmp r2,r10;it eq;ldreq r2,[r5,#{PREVIOUS}];
        ldr r3,[r5,#{RECOVERING}];cmp r3,#0;it ne;movne r2,#0;
        orr r1,r1,r2,lsl #24;str r1,[sp,#12];
        {c('r0', TAG)}mov r1,sp;{call('cfg_write')}cmp r0,#1;bne fail;
        str r8,[r4,#{last_lut}];str r9,[r5,#{LAST_CLOUD}];
        ldr r0,[sp,#12];lsrs r1,r0,#24;str r1,[r5,#{PREVIOUS}];
        uxtb r1,r0;str r1,[r4,#64];
        str r10,[r5,#{ACTIVE}];
        cmp r7,#0;beq publish;ubfx r0,r0,#8,#16;str r0,[r5,#{PC}];
        movs r0,#0;str r0,[r4,#24];
        publish:str r6,[r4];str r7,[r5];dmb ish;movs r6,#1;movs r7,#0;b report;
        fail:movs r6,#0;movs r7,#8;
        report:{call('get')}cmp r0,#0;it ne;strne r7,[r0,#{RESULT}];
        mov r0,r6;add sp,#16;pop {{r4-r10,pc}};
    """


def restore(f, last_lut):
    """Read WCL1 after legacy WPL2/WNP1. Import both histories on old cards, LUT wins ties."""
    return f"""
        push {{r4-r8,lr}};sub sp,#16;
        {n(f['plut_get'])}movs r4,r0;beq done;
        {n(f['np3_get'])}movs r5,r0;beq done;
        {c('r0', TAG)}mov r1,sp;{n(f['cfg_read'])}cmp r0,#1;bne legacy;
        ldr r6,[sp];ldr r7,[sp,#4];ldr r8,[sp,#8];ldr r0,[sp,#12];
        cmp r6,#{CLOUD};bhi invalid;cmp r7,#16;bhi invalid;cmp r8,#16;bhi invalid;
        uxtb r1,r0;cmp r1,#3;bhi invalid;lsrs r2,r0,#24;cmp r2,#32;bhi invalid;
        ubfx r0,r0,#8,#16;cmp r0,#256;bhi invalid;str r2,[r5,#{PREVIOUS}];
        str r1,[r4,#64];cmp r6,#{CLOUD};it eq;streq r0,[r5,#{PC}];b publish;
        legacy:ldr r7,[r4];ldr r8,[r5];movs r6,#{CLOUD};cmp r7,#0;it ne;movne r6,#{LUT};b publish;
        invalid:movs r6,#0;movs r7,#0;movs r8,#0;
        publish:str r7,[r4,#{last_lut}];str r8,[r5,#{LAST_CLOUD}];
        cmp r6,#{LUT};it ne;movne r7,#0;cmp r6,#{CLOUD};it ne;movne r8,#0;
        str r7,[r4];str r8,[r5];cmp r8,#0;it ne;addne r7,r8,#16;str r7,[r5,#{ACTIVE}];dmb ish;
        done:movs r0,#0;add sp,#16;pop {{r4-r8,pc}};
    """

def recover(plut_get, np3_get, lut_select, cloud_select, failed_slot):
    """Idle task only. Never write settings or change Picture Control inside the JPEG hook."""
    return f"""
        push {{r4-r6,lr}};
        {n(plut_get)}movs r4,r0;beq done;
        ldr r6,[r4,#{failed_slot}];cmp r6,#0;beq done;
        ldr r0,[r4,#52];cmp r0,#0;bne done;
        movs r0,#0;str r0,[r4,#{failed_slot}];
        ldr r0,[r4];cmp r0,r6;bne done;
        {n(np3_get)}movs r5,r0;beq done;
        ldr r0,[r5,#{ACTIVE}];cmp r0,r6;bne done;
        movs r0,#1;str r0,[r5,#{RECOVERING}];
        ldr r0,[r5,#{PREVIOUS}];cmp r0,r6;beq stock;
        cmp r0,#16;bls lut;subs r0,#16;{n(cloud_select)}b check;
        lut:{n(lut_select)}
        check:cmp r0,#1;beq clear;
        stock:movs r0,#0;{n(lut_select)}
        clear:movs r0,#0;str r0,[r5,#{RECOVERING}];
        done:pop {{r4-r6,pc}};
    """
