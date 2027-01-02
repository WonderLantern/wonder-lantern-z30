# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Borrow silent JPEG only for ordinary C20/C30. Never change settings while scrolling."""

from ...assembly import assemble, constant as c, invoke as n
from ..gyro.native import emit

GET, SET = 0x10465984, 0x10465990
SHUTTER, PHASE = 0xC1F87A74, 0x1020BB8A


def get(key):
    return f'movw r0,#{key};{n(GET)}'


def write(key, value):
    return f'movw r0,#{key};movs r1,#{value};{n(SET)}'


class Modes:
    """Keep the controller and its pre-capture entry points unchanged."""

    def __init__(self, plan, core):
        self.core = core
        self.ui = dict(core)
        self.ui['burst_select'] = plan.alloc(bytes(1088))
        self.ui['burst_stock'] = plan.alloc(bytes(144))
        self.ui['burst_finish'] = plan.alloc(bytes(112))
        # lock, pending, previous format + 1, borrowed silent, standard and Live rows
        # +24/28/32: previous drive, speed and timer, encoded as value + 1.
        self.state = plan.alloc(bytes(36))
        self.tick = plan.alloc(bytes(128))
        plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), self.tick]
        plan.burst_return_settings = plan.alloc(bytes(80))

    def install(self, plan, ctl, f):
        state = self.state
        active = plan.burst_active
        pre = plan.fast_pre[1]
        select = self.ui['burst_select']
        original = self.core['burst_select']
        lock = f'{c("r4", state)}mov r0,r4;movs r1,#0;movs r2,#1;{n(f["cas"])}'
        unlock = 'movs r1,#0;dmb ish;str r1,[r4];'
        idle = emit(
            plan,
            f"""
            push {{r4,lr}};{c('r4', SHUTTER)}ldr r0,[r4];lsrs r0,#30;bne busy;
            {n(PHASE)}cbnz r0,busy;ldr r0,[r4];lsrs r0,#30;bne busy;
            movs r0,#1;pop {{r4,pc}};busy:movs r0,#0;pop {{r4,pc}};""",
            60,
        )

        # Suspend idle peers in RAM. Their existing apply functions serialize
        # against the draw task. Never save the transient OFF rows to WL.CFG.
        checks, stop, resume = '', '', ''
        peers = []
        for key, feature, busy, slot in (
            ('precap', 'jpeg_controller', 'pc_busy', 16),
            ('live', 'live_photo', 'lp_busy', 20),
        ):
            if feature not in plan.features:
                continue
            api = plan.features[feature]
            offset = plan.features['precapture_control' if key == 'precap' else 'live_photo_control']['state_offset']
            addr = c('r7', offset) + 'add r7,r6;'
            apply = f[key + '_apply']
            peers.append(dict(offset=offset, apply=apply, busy=api['functions'][busy]))
            checks += f"""
                {addr}ldr r0,[r7,#16];cmp r0,#0;bne fail;
                ldr r0,[r7];adds r0,#1;ldr r1,[r7,#12];cmp r0,r1;bne fail;
                {c('r0', api['state'])}{n(api['functions'][busy])}cmp r0,#0;bne fail;"""
            stop += f"""
                {addr}ldr r0,[r7];cmp r0,#0;beq {key}_off;
                str r0,[r4,#{slot}];movs r0,#0;str r0,[r7];str r0,[r7,#12];dmb ish;{n(apply)}
                {key}_off:ldr r0,[r7,#12];cmp r0,#1;bne fail;
                ldr r0,[r7,#16];cmp r0,#0;bne fail;"""
            resume += f"""
                ldr r5,[r4,#{slot}];cbz r5,{key}_done;{n(f[key + '_get'])}cmp r0,#0;beq retry;
                ldr r1,[r0];cbnz r1,{key}_done;
                str r5,[r0];movs r1,#0;str r1,[r0,#12];dmb ish;
                {key}_done:"""
        ensure = f'{n(f["ensure"])}movs r6,r0;beq fail;' if peers else ''

        # Only undo writes we still own. Retry a rejected restore on a later
        # idle draw. Resumed peers use their normal next-frame apply path.
        remember, release_drive = '', ''
        for key, wanted, maximum, slot in ((0x209, 1, 4, 24), (0x20A, 2, 2, 28), (8, 0, 1, 32)):
            remember += f"""
                {get(key)}cmp r0,#{maximum};bhi fail;cmp r0,#{wanted};beq same_{slot};
                adds r0,#1;str r0,[r4,#{slot}];same_{slot}:"""
            release_drive = (
                f"""
                ldr r5,[r4,#{slot}];cbz r5,next_{slot};{get(key)}cmp r0,#{wanted};bne clear_{slot};
                movw r0,#{key};subs r1,r5,#1;{n(SET)}cmp r0,#0;beq retry;
                clear_{slot}:movs r0,#0;str r0,[r4,#{slot}];next_{slot}:"""
                + release_drive
            )
        restore = emit(
            plan,
            f"""
            push {{r4-r6,lr}};{c('r4', state)}ldr r0,[r4,#4];cmp r0,#0;beq done;
            {c('r0', active)}ldr r0,[r0];cmp r0,#0;bne retry;
            {n(idle)}cmp r0,#0;beq retry;
            {release_drive}
            ldr r5,[r4,#8];cbz r5,silent;{get(0x502)}cmp r0,#3;bne clear_fmt;
            movw r0,#0x502;subs r1,r5,#1;{n(SET)}cmp r0,#0;beq retry;
            clear_fmt:movs r0,#0;str r0,[r4,#8];
            silent:ldr r5,[r4,#12];cbz r5,peers;{get(0x57B)}cmp r0,#1;bne clear_silent;
            {write(0x57B, 0)}cmp r0,#0;beq retry;
            clear_silent:movs r0,#0;str r0,[r4,#12];
            peers:{resume}
            movs r0,#0;str r0,[r4,#16];str r0,[r4,#20];str r0,[r4,#4];
            done:movs r0,#1;pop {{r4-r6,pc}};retry:movs r0,#0;pop {{r4-r6,pc}};""",
            512,
        )
        plan.put(
            self.tick,
            assemble(
                f"""
            {c('r0', state)}ldr r1,[r0,#4];cbz r1,skip;
            {c('r1', active)}ldr r1,[r1];cbnz r1,skip;
            push {{r4,lr}};{lock}cbz r0,done;{n(restore)}{unlock}
            done:pop {{r4,pc}};skip:bx lr;""",
                self.tick,
                128,
            ),
        )

        # Guard before touching Nikon settings, including the flash bracket
        # that Nikon would cancel on enabling silent photography. Change only
        # 0x502, leaving JPEG compression and size alone (as in jpeg_queue.c).
        code = f"""
            push {{r4-r10,lr}};mov r5,r1;{lock}cmp r0,#0;beq out;
            cmp r5,#0;beq commit;cmp r5,#2;bhi fail;
            {get(0x188C)}cmp r0,#0;bne fail;{n(idle)}cmp r0,#0;beq fail;
            {c('r0', ctl)}ldr r1,[r0,#24];ldr r1,[r1];cmp r1,#0;beq fail;
            {c('r1', active)}ldr r1,[r1];cmp r1,#0;beq free;
            {n(self.core['burst_current'])}cmp r0,#0;beq fail;
            {c('r0', pre)}ldr r0,[r0];cmp r0,#0;beq commit;cmp r0,#2;bhi fail;
            {c('r0', ctl)}movs r1,#0;{n(original)}cmp r0,#1;bne fail;
            free:{n(restore)}cmp r0,#0;beq fail;
            {get(0x502)}mov r8,r0;cmp r0,#1;bls fmt_ok;cmp r0,#3;bne fail;
            fmt_ok:{get(0x57B)}mov r9,r0;cmp r0,#1;beq check_peers;cmp r0,#0;bne fail;
            {get(0x570)}cmp r0,#2;bne check_peers;
            {get(0x571)}cmp r0,#0;bne fail;{get(0x57E)}cmp r0,#0;bne fail;
            check_peers:{ensure}{checks}
            movs r0,#1;str r0,[r4,#4];{remember}{stop}
            cmp r8,#3;beq silent;add r0,r8,#1;str r0,[r4,#8];
            {write(0x502, 3)}cmp r0,#0;beq fail;
            silent:cmp r9,#1;beq commit;movs r0,#1;str r0,[r4,#12];
            {write(0x57B, 1)}cmp r0,#0;beq fail;
            commit:{c('r0', ctl)}mov r1,r5;{n(original)}mov r5,r0;b finish;
            fail:movs r5,#0;
            finish:{n(restore)}mov r0,r5;{unlock}
            out:pop {{r4-r10,pc}};"""
        plan.put(select, assemble(code, select, 1088))

        # The stock release list and both dial strips share the same commit.
        stock, finish = self.ui['burst_stock'], self.ui['burst_finish']
        # A deliberate change to a Nikon row wins over the previous drive,
        # including an explicit choice of H+ itself.
        plan.put(
            stock,
            assemble(
                f"""
            push {{r4-r6,lr}};mov r5,r1;{lock}cbz r0,out;
            {c('r0', ctl)}mov r1,r5;{n(self.core['burst_stock'])}mov r5,r0;
            {c('r0', active)}ldr r0,[r0];cbnz r0,keep;
            str r0,[r4,#24];str r0,[r4,#28];str r0,[r4,#32];{n(restore)}
            keep:mov r0,r5;{unlock}out:pop {{r4-r6,pc}};""",
                stock,
                144,
            ),
        )
        plan.put(
            finish,
            assemble(
                f"""
            ldr r1,[r0,#4];cbz r1,done;movs r2,#0;str r2,[r0,#4];
            ldr r2,[r0,#20];cbz r2,done;ldr r2,[r2,#16];cbz r2,done;
            ldr r2,[r2,#8];cmp r2,#7;bhs done;subs r1,#1;cmp r1,r2;beq done;
            cmp r2,#5;blo native;subs r1,r2,#4;{c('r12', select | 1)}bx r12;
            native:mov r1,r2;{c('r12', stock | 1)}bx r12;done:bx lr;""",
                finish,
                112,
            ),
        )
        release = plan.burst_return_settings
        plan.put(
            release,
            assemble(
                f"""
            {c('r0', state)}ldr r1,[r0,#4];cbz r1,ok;
            push {{r4,lr}};{c('r0', ctl)}movs r1,#0;{n(select)}
            {c('r1', state)}ldr r1,[r1,#4];cmp r1,#0;it ne;movne r0,#0;pop {{r4,pc}};
            ok:movs r0,#1;bx lr;""",
                release,
                80,
            ),
        )
        return dict(state=state, tick=self.tick, select=select, peers=peers, release=release)
