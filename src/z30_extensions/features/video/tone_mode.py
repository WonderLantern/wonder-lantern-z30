# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Runtime MIPU tone-bundle switch (SDR / HLG / N-Log) for Z30 C 1.20 movie mode.

Reads the live Tone mode option lock-free via plan.tonemode_get (zero SD I/O):
  UI choice 0 = SDR   -> MIPU bundle selector 0 (stock)
  UI choice 1 = HLG   -> MIPU bundle selector 2 (0x11801170, BT.2020)
  UI choice 2 = N-Log -> MIPU bundle selector 1 (0x11801130, BT.2020)

Only acts when movie mode RAM (0xC2501718) == 2. When transitioning back to SDR
from HLG or N-Log, forces one clean rebuild ([r4+0x14]=1, [r4+0x15]=0) so the
stock SDR tables are restored immediately without leaving stale log tables.
"""

import struct
from ...assembly import assemble, invoke

MOVIE_MODE_RAM = 0xC2501718
JOB_PREP_SITE = 0x10139A40
JOB_PREP_RESUME = 0x10139A48
JOB_PREP_STOCK = bytes.fromhex('046a054603682360')
MIPU_TBL_SITE = 0x101C046C
MIPU_TBL_RESUME = 0x101C0474
MIPU_TBL_STOCK = bytes.fromhex('0446806a04f1a403')
JUMP_PREFIX = bytes.fromhex('dff800f0')
HOOK_SIZE = 128


def add(plan):
    if not hasattr(plan, 'tonemode_get'):
        raise ValueError('tone-mode hooks require the tone_mode_ui menu page')
    im = plan.image
    if im.read(JOB_PREP_SITE, len(JOB_PREP_STOCK)) != JOB_PREP_STOCK:
        raise ValueError(f'Unexpected stock MIPU job prep at {JOB_PREP_SITE:#x}')
    if im.read(MIPU_TBL_SITE, len(MIPU_TBL_STOCK)) != MIPU_TBL_STOCK:
        raise ValueError(f'Unexpected stock MIPU table entry at {MIPU_TBL_SITE:#x}')

    last_sel = plan.alloc(bytes(4))
    hook1 = plan.alloc(bytes(HOOK_SIZE))
    hook2 = plan.alloc(bytes(HOOK_SIZE))

    # Hook 1 (JOB_PREP_SITE 0x100A8936): set [job[0]+0x7b]=1 when movie && choice in {1, 2}.
    src1 = (
        'ldr r4,[r0,#0x20];mov r5,r0;ldr r3,[r0];str r3,[r4];'
        'cbz r3,jp_done;'
        'push {r0-r3,r12,lr};'
        f'ldr r1,={MOVIE_MODE_RAM};ldr r2,[r1];cmp r2,#2;bne jp_pop;'
        f'{invoke(plan.tonemode_get)}'
        'cmp r0,#0;beq jp_pop;'
        'ldr r1,[r0];cmp r1,#0;beq jp_pop;cmp r1,#2;bhi jp_pop;'
        'ldr r3,[sp,#12];movs r2,#1;strb.w r2,[r3,#0x7b];'
        f'jp_pop:pop {{r0-r3,r12,lr}};jp_done:ldr.w pc,={JOB_PREP_RESUME | 1};'
    )

    # Hook 2 (MIPU_TBL_SITE 0x101C046C): map UI (0=SDR, 1=HLG, 2=N-Log) -> selector (0, 2, 1).
    # Keep stock SDR completely untouched while last_sel == 0; force one clean rebuild when
    # active or transitioning back to SDR.
    src2 = (
        'mov r4,r0;ldr r0,[r0,#0x28];'
        'cbz r0,mt_done;'
        'push {r0-r2,r12,lr};'
        f'ldr r1,={MOVIE_MODE_RAM};ldr r2,[r1];cmp r2,#2;bne mt_pop;'
        f'{invoke(plan.tonemode_get)}'
        'movs r2,#0;cbz r0,mt_have;'
        'ldr r2,[r0];cmp r2,#2;it hi;movhi r2,#0;'
        'mt_have:cbz r2,mt_sel;eor r2,r2,#3;'
        f'mt_sel:ldr r1,={last_sel};ldr r0,[r1];'
        'cmp r2,#0;bne mt_apply;cmp r0,#0;beq mt_pop;'
        'mt_apply:str r2,[r1];ldr r0,[sp,#0];strb r2,[r0,#8];'
        'movs r2,#1;strh r2,[r4,#0x14];'
        f'mt_pop:pop {{r0-r2,r12,lr}};mt_done:add.w r3,r4,#0xa4;ldr.w pc,={MIPU_TBL_RESUME | 1};'
    )

    plan.put(hook1, assemble(src1, hook1, HOOK_SIZE))
    plan.put(hook2, assemble(src2, hook2, HOOK_SIZE))
    plan.edit(
        JOB_PREP_SITE,
        JUMP_PREFIX + struct.pack('<I', hook1 | 1),
        'tone-mode: set [job[0]+0x7b]=1 for HLG/N-Log in movie mode',
        JOB_PREP_STOCK,
    )
    plan.edit(
        MIPU_TBL_SITE,
        JUMP_PREFIX + struct.pack('<I', hook2 | 1),
        'tone-mode: apply SDR/HLG/N-Log MIPU bundle selector in movie mode',
        MIPU_TBL_STOCK,
    )
    plan.features['tone_mode'] = dict(
        job_prep=hex(hook1 | 1),
        mipu_tbl=hex(hook2 | 1),
        last_sel=hex(last_sel),
        tonemode_get=hex(plan.tonemode_get | 1),
        movie_mode_ram=hex(MOVIE_MODE_RAM),
        selector_map={'0': '0 (SDR)', '1': '2 (HLG)', '2': '1 (N-Log)'},
    )
