# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One native/extension AF page. Only the UI task reads and writes the settings file."""

from ...assembly import constant as c, invoke as n
from ..menu.layout import RESULT
from ..menu.page import ListPage, Pick
from . import af_jump_confirm_ui as jump
from . import af_tracker_ui as tracker
from . import subject_shield_ui as shield
from . import track_recover_ui as recover

PAGE_INDEX = tracker.PAGE_INDEX
MAGIC = 0x31454157  # WAE1: custom bits, mode, reserved, reserved
ON, OFF, CUSTOM = range(3)  # zero-initialized ON, as in WAT1
RECOMMENDED = 0b0011
# Keep the first 12 bytes in each worker's state. The C payloads own the rest.
JUMP = 16
SHIELD = JUMP + jump.STATE_BYTES
RECOVER = SHIELD + shield.STATE_BYTES
OPTIONS = (
    ('tracker', 'Enhanced AF-C', tracker.MAGIC),
    ('jump', ('AF jump confirm', ('对焦跳变确认', '對焦跳變確認')), jump.MAGIC),
    ('shield', ('Subject shield *', ('主体防遮挡 *', '主體防遮擋 *')), shield.MAGIC),
    ('recover', ('Track recovery *', ('跟踪找回 *', '追蹤找回 *')), recover.MAGIC),
)
# The parent row displays the mode. Editing a switch copies the displayed set to Custom.
MODE = Pick(('Mode', ('模式', '模式')), ('OFF', 'ON', ('Custom', ('自定义', '自訂'))), name='mode')
PAGE = ListPage(
    'aftrk',
    PAGE_INDEX,
    ('AF enhancement', ('对焦增强', '對焦增強')),
    [MODE, *(Pick(label, ('OFF', 'ON'), name=name) for name, label, _ in OPTIONS)],
    slots=(tracker.PAGE.ROOT_SLOT, tracker.PAGE.CURRENT_SLOT),
    state_bytes=RECOVER + recover.STATE_BYTES,
)


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(
        plan,
        f,
        dict(
            aftrk_choice=128,
            aftrk_apply=112,
            aftrk_restore=512,
            aftrk_commit=160,
            shield_get=64,
            jumpcf_get=64,
            trkrec_get=96,
        ),
    )
    call = lambda key: n(f[key])
    # Mode picker rows OFF/ON/Custom map to stored modes 1/0/2.
    flip = 'cmp {r},#2;it lo;eorlo {r},{r},#1;'
    rows = {
        0: dict(load='ldr r1,[r0];' + flip.format(r='r1'), store='mov r0,r4;' + flip.format(r='r0') + 'ldr r1,[r6,#8];')
    }
    for bit in range(len(OPTIONS)):
        rows[bit + 1] = dict(
            load=f'ldr r1,[r0,#12];ubfx r1,r1,#{bit},#1;',
            store=f'ldr r1,[r6,#12];bfi r1,r4,#{bit},#1;movs r0,#{CUSTOM};',
        )
    page = PAGE.prepare(
        plan, f, resources, allocation_size, sizes, rows=rows, write=f'mov r2,r6;{call("aftrk_commit")}'
    )
    code = page['codes']
    # r0 mode, r1 saved custom preferences, r2 state. Never change live choices on failed writes.
    code['aftrk_commit'] = f"""
        push {{r4-r6,lr}};sub sp,#16;mov r4,r0;mov r5,r1;mov r6,r2;
        str r5,[sp];str r4,[sp,#4];movs r0,#0;str r0,[sp,#8];str r0,[sp,#12];
        {c('r0', MAGIC)}mov r1,sp;{call('cfg_write')}cmp r0,#1;bne done;
        mov r0,r4;mov r1,r5;mov r2,r6;{call('aftrk_apply')}movs r0,#1;
        done:mov r4,r0;{call('get')}movs r1,#8;cmp r4,#1;it eq;moveq r1,#0;
        cmp r0,#0;it ne;strne r1,[r0,#{RESULT}];mov r0,r4;add sp,#16;pop {{r4-r6,pc}};"""
    code['aftrk_apply'] = f"""
        str r0,[r2];str r1,[r2,#8];cmp r0,#{ON};it eq;moveq r1,#{RECOMMENDED};
        cmp r0,#{OFF};it eq;moveq r1,#0;
        ubfx r3,r1,#1,#1;str r3,[r2,#{JUMP}];
        ubfx r3,r1,#2,#1;str r3,[r2,#{SHIELD}];
        ubfx r3,r1,#3,#1;str r3,[r2,#{RECOVER}];
        str r1,[r2,#12];dmb ish;bx lr;"""
    # Import old per-feature WL.CFG records only until the first successful WAE1 save.
    # The old AF-C row stored ON as zero. Compare was a diagnostic, never enable it implicitly.
    migrate = ''
    for bit, (_, _, tag) in enumerate(OPTIONS):
        invert = 'eor r1,r1,#1;' if bit == 0 else ''
        migrate += f"""
            {c('r0', tag)}mov r1,sp;{call('cfg_read')}cmp r0,#1;bne skip_{bit};
            ldr r1,[sp,#4];cmp r1,#1;bhi skip_{bit};{invert}
            bfi r5,r1,#{bit},#1;movs r6,#{CUSTOM};skip_{bit}:"""
    code['aftrk_restore'] = f"""
        push {{r4-r6,lr}};sub sp,#16;{call('aftrk_get')}mov r4,r0;cmp r4,#0;beq done;
        {c('r0', MAGIC)}mov r1,sp;{call('cfg_read')}cmp r0,#1;bne legacy;
        ldr r5,[sp];ldr r6,[sp,#4];cmp r5,#15;bhi legacy;cmp r6,#{CUSTOM};bls apply;
        legacy:movs r5,#1;movs r6,#{ON};{migrate}
        cmp r6,#{ON};it eq;moveq r5,#{RECOMMENDED};
        apply:mov r0,r6;mov r1,r5;mov r2,r4;{call('aftrk_apply')}
        done:movs r0,#0;add sp,#16;pop {{r4-r6,pc}};"""
    # 3D owns the stock tracker while active. Do not change either saved preference.
    override = f'{call("trk3d_choice")}cmp r0,#1;beq off;' if 'trk3d_choice' in f else ''
    code['aftrk_choice'] = f"""
        push {{r4,lr}};{call('ensure')}{override}{call('aftrk_get')}cbz r0,off;
        ldr r0,[r0,#12];and r0,r0,#1;pop {{r4,pc}};
        off:movs r0,#0;pop {{r4,pc}};"""
    for key, offset in [('shield_get', SHIELD), ('jumpcf_get', JUMP), ('trkrec_get', RECOVER)]:
        code[key] = f'push {{r4,lr}};{call("aftrk_get")}cbz r0,done;add.w r0,r0,#{offset};done:pop {{r4,pc}};'
    plan.aftrk_choice, plan.shield_get = f['aftrk_choice'], f['shield_get']
    plan.jumpcf_get, plan.trkrec_get = f['jumpcf_get'], f['trkrec_get']
    return page


def finish(plan, f, extension, identifiers):
    control = PAGE.finish(plan, f, extension, identifiers)
    control.update(
        default='ON',
        settings_file='Z30/WL.CFG (WAE1)',
        choice=hex(f['aftrk_choice'] | 1),
        switches=[name for name, _, _ in OPTIONS],
    )
    plan.features['af_enhance_control'] = control
    plan.features['af_tracker_control'] = control
