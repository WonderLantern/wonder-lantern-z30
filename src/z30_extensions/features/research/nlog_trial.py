# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Research (card builds): read a dormant N-Log/HLG setting as on and let movies record.

Question (docs/nlog-z6-comparison.md): Z30 C1.20 keeps the Z6 N-Log rules. Settings
0x1B01 and 0x1B02 exist with storage and a ROM default 0, but no menu sets them.
Z6 settings map to Z30 by +0x500 here (same read order in Z6 0x10129910 / Z30
0x100809C6, same MovieRecord snapshot slot), so Z6 N-Log 0x1602 is Z30 0x1B02 and Z6
0x1601 (most likely HDMI output data depth 10 bit; stock Z6 N-Log is 10-bit HDMI only)
is Z30 0x1B01. v1 forced 0x1B01 alone, v2 0x1B02 alone; neither changed the image.
Mode 'both' (v3) forces the two together. Nothing is written to the stored settings.

Two edits:
  - every settings read ends in 0x100F303C(key, &value); a hook in front answers the
    forced key with value 1 (return 1, like a found key) and passes every other key on
    to whatever already hooks that entry (m900 in full) or to the stock prologue;
  - the movie record-start check at 0x102AEFA0 (N-Log/HLG on -> message 0x681
    "Cannot record videos while N-Log is set") branches straight to 0x102AEFD0, the
    stock continuation when both settings read 0.

Expected side effects, from the stock readers of 0x1B01/0x1B02: auto power-off is
held off (0x1008E862 standby reasons), some functions that stock disables under
N-Log/HLG are disabled (0x10080A00, 0x10083A92, 0x100858B4), HDMI asks for mode 4
(N-Log) or 2 (HLG). Remove the card file to return to stock.
"""
import struct
from ...assembly import assemble

GETTER = 0x100F303C
GETTER_STOCK = bytes.fromhex('38b50c4600212160')  # push {r3-r5,lr}; mov r4,r1; movs r1,#0; str r1,[r4]
GETTER_RESUME = GETTER + len(GETTER_STOCK)
OTHER_HOOK_PREFIX = bytes.fromhex('004b1847')      # ldr r3,[pc,#0]; bx r3 (m900's jump)
OUR_JUMP_PREFIX = bytes.fromhex('004b1847')

CHECK = 0x102AEFA0
CHECK_STOCK = bytes.fromhex('41f60130')  # movw r0,#0x1b01
CHECK_CONTINUE = 0x102AEFD0

# v4: real N-Log setting 0x146D (0=On, 1=Off) and HDMI/10-bit gates inside
# is_nlog_active (0x10463AFA).
IS_NLOG_HDMI_CALL = 0x10463B00
IS_NLOG_HDMI_STOCK = bytes.fromhex('f7f7e3fb')       # bl #0x1045b2ca (movie && hdmi)
IS_NLOG_MOVIE_CHECK = 0x1045B27E                      # movie mode check without hdmi
IS_NLOG_CAP_CALL = 0x10463B14
IS_NLOG_CAP_STOCK = bytes.fromhex('6946')             # mov r1,sp (skip mov r0,r6; bl 0x1045542a; cbz)
IS_NLOG_CAP_SKIP = bytes.fromhex('03e0')              # b #0x10463b1e (call-free window)
IS_NLOG_10BIT_CHK = 0x10463B20
IS_NLOG_10BIT_STOCK = bytes.fromhex('019800b1')       # ldr r0,[sp,#4]; cbz r0,0x10463b26
THUMB_NOP = bytes.fromhex('00bf')

# v5: bypass HDMI-active bit 2 (0xc237c380 & 4) bpl gates at the 5 pure ISP/N-Log
# sites; each site still gates on [rY, #0x46c] == 0 so photo mode & N-Log OFF stay stock.
ISP_NLOG_BPL_GATES = (
    (0x10099286, bytes.fromhex('02d5'), 'skip SDR tone/gain 0x1009f3d4'),
    (0x1009CC70, bytes.fromhex('11d5'), 'enter N-Log ISP builder 0x100eec86'),
    (0x100B97A8, bytes.fromhex('02d5'), 'skip SDR MIPU tone map 0x1010e044'),
    (0x100EF0AE, bytes.fromhex('02d5'), 'enter N-Log color/gamma mode 0x100ef13a'),
    (0x10155F68, bytes.fromhex('06d5'), 'enable N-Log liveview helper flag'),
)

# v6: pure MIPU N-Log injection (no v5 bpl NOPs that break DMA geometry/stride).
MOVIE_MODE_RAM = 0xC2501718  # property 0x181e: 2 = Movie mode
EFF_NLOG_RAM = 0xC250195C    # property 0x18a5: 0 = effective N-Log ON
JOB_PREP_SITE = 0x10139A40   # ldr r4,[r0,#0x20]; mov r5,r0; ldr r3,[r0]; str r3,[r4]
JOB_PREP_STOCK = bytes.fromhex('046a054603682360')
JOB_PREP_RESUME = 0x10139A48
MIPU_TBL_SITE = 0x101C046C   # mov r4,r0; ldr r0,[r0,#0x28]; add.w r3,r4,#0xa4
MIPU_TBL_STOCK = bytes.fromhex('0446806a04f1a403')
MIPU_TBL_RESUME = 0x101C0474
MIPU_LOG_BIT_SITE = 0x100AAAF8  # ldrb.w r0,[r0,#0x384]; cbz r0,#0x100aab04; cmp r0,#2
MIPU_LOG_BIT_STOCK = bytes.fromhex('90f8840310b10228')
UPLOAD_SITE = 0x1011E5B8  # after the stock literal load, before bx lr
UPLOAD_STOCK = bytes.fromhex('0079603280041150')
BUNDLE_LITERAL = 0x101C058C  # PC-relative LDR at 0x101c0502
NLOG_BUNDLE = 0x11801130
MIPU_HOOK_SIZE = 112

KEYS = {'1b02': (0x1B02,), '1b01': (0x1B01,), 'both': (0x1B01, 0x1B02), 'v4': (0x146D,), 'v5': (0x146D,), 'v6': (0x146D,), 'v7': (), 'v8': (), 'v9': (), 'v10': (), 'v10b': (), 'v11': (), 'v12': (), 'v13': (), 'v14': (), 'v15': (), 'v16': (), 'v17': (), 'v18': (), 'v19': (), 'v20': (), 'v21': ()}
HOOK_SIZE = 64


def branch_w(site, target):
    """Thumb-2 B.W (T4) from site to target."""
    offset = target - (site + 4)
    if offset % 2 or not -(1 << 24) <= offset < (1 << 24):
        raise ValueError('B.W target out of range')
    imm = (offset >> 1) & 0xFFFFFF
    s = (imm >> 23) & 1
    i1, i2 = (imm >> 22) & 1, (imm >> 21) & 1
    j1, j2 = (1 - (i1 ^ s)), (1 - (i2 ^ s))
    hw1 = 0xF000 | (s << 10) | ((imm >> 11) & 0x3FF)
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | (imm & 0x7FF)
    return struct.pack('<HH', hw1, hw2)


def bl_w(site, target):
    """Thumb-2 BL (T1) from site to target."""
    offset = target - (site + 4)
    if offset % 2 or not -(1 << 24) <= offset < (1 << 24):
        raise ValueError('BL target out of range')
    imm = (offset >> 1) & 0xFFFFFF
    s = (imm >> 23) & 1
    i1, i2 = (imm >> 22) & 1, (imm >> 21) & 1
    j1, j2 = (1 - (i1 ^ s)), (1 - (i2 ^ s))
    hw1 = 0xF000 | (s << 10) | ((imm >> 11) & 0x3FF)
    hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | (imm & 0x7FF)
    return struct.pack('<HH', hw1, hw2)


def _take_over_getter(plan):
    """Remove an earlier `ldr r3,[pc];bx r3;.word hook` edit on GETTER and return its hook."""
    from ...platform.z30_120 import BASE
    for edit in plan.edits:
        if edit.offset == GETTER - BASE:
            if len(edit.replacement) != 8 or edit.replacement[:4] != OTHER_HOOK_PREFIX:
                raise ValueError(f'{edit.name}: unexpected hook on the settings read, cannot chain')
            plan.edits.remove(edit)
            return struct.unpack_from('<I', edit.replacement, 4)[0] & ~1
    return None


COPY_SITE = 0x1011E734
COPY_STOCK = bytes.fromhex('f0b59d080427002309e0067907fb0314b60452f823c044f806c05b1c9bb2ab42f3d3f0bd')
TRACE_SIZE = 16 + 64 * 40


def _trace_gamma(plan, diag, hooks):
    """Replay the position-independent stock loop and log completed overlapping transfers."""
    if plan.image.read(COPY_SITE, len(COPY_STOCK)) != COPY_STOCK:
        raise ValueError('Unexpected MIPU upload loop')
    ring = plan.alloc(bytes(TRACE_SIZE))
    # Keep the complete original loop, including both local branches, up to POP.
    hook = plan.alloc(bytes(256))
    prefix = COPY_STOCK[:-2]
    # r4 is the last unshifted target, r6 the unit offset, ip the last word.
    # Only use r4..r7 saved by the stock PUSH. r0..r3, ip and lr stay intact.
    asm = (
        'cmp r3,#0;beq done;'
        'ldr r7,=0x203842bc;cmp r1,r7;bhs done;'
        'ldr r7,=0x20383900;cmp r4,r7;blo done;'
        f'ldr r7,={ring};ldr r4,[r7];and r4,r4,#63;'
        'add r4,r4,r4,lsl #2;add r4,r7,r4,lsl #3;adds r4,#16;'
        'str r1,[r4,#4];str r2,[r4,#8];str r3,[r4,#12];'
        'str r6,[r4,#16];str lr,[r4,#20];str ip,[r4,#24];'
        f'ldr r6,={diag+8};ldr r6,[r6];str r6,[r4,#28];'
        'movs r6,#0;str r6,[r4,#32];str r6,[r4,#36];'
        'lsrs r6,r2,#29;cmp r6,#6;bne unusual;'
        'ldr r6,[r2];str r6,[r4,#32];cmp r3,#103;bne unusual;'
        'ldr r6,[r2,#200];str r6,[r4,#36];ldr r6,[r4,#32];'
        'ldr r5,=0x30003000;cmp r6,r5;beq publish;'
        'ldr r6,[r7,#4];adds r6,#1;str r6,[r7,#4];'
        'ldr r6,[r4,#28];str r6,[r7,#8];b publish;'
        'unusual:ldr r6,[r7,#12];adds r6,#1;str r6,[r7,#12];'
        'publish:ldr r6,[r7];adds r6,#1;str r6,[r4];str r6,[r7];'
        'done:cmp r3,r3;pop {r4,r5,r6,r7,pc};'
    )
    plan.put(hook, prefix + assemble(asm, hook + len(prefix), 256 - len(prefix)))
    plan.edit(COPY_SITE, bytes.fromhex('dff800f0') + struct.pack('<I', hook | 1),
              'nlog-trial: trace completed MIPU gamma transfers', COPY_STOCK[:8])
    hooks.update(trace=hex(ring), copy_hook=hex(hook | 1))


# Position-independent Thumb windows. Each tuple identifies the store base,
# unit offset, data register and any final return to replay after logging.
CONTROL_WRITES = {
    0x1011D8D4: ('037914349b04e250', 4, 3, 2, ''),
    0x1011DCC0: ('08799104585070bd', 3, 1, 0, 'pop {r4,r5,r6,pc}'),
    0x1011DACC: ('221f097980041150', 2, 0, 1, ''),
    0x1011DC40: ('c87b91045850f0bd', 3, 1, 0, 'pop {r4,r5,r6,r7,pc}'),
    0x1011DD58: ('4432800411507047', 2, 0, 1, 'bx lr'),
    0x1011E5B8: ('0079603280041150', 2, 0, 1, ''),
    0x1011E5C4: ('0079643280041150', 2, 0, 1, ''),
    0x1011C5F0: ('21798904685070bd', 5, 1, 0, 'pop {r4,r5,r6,pc}'),
    0x1011C1B0: ('0079503a80041150', 2, 0, 1, ''),
    0x1011BC84: ('0120e03a89045050', 2, 1, 0, ''),
}
ENABLE_SITE = 0x1011C5DC
ENABLE_STOCK = bytes.fromhex('0e46017904469435')
CONTROL_SIZE = 4 + 128 * 24

# v21: capture LiveView init params+0x00..0x24 (plus +0x34, +0x54, +0xa0) at 0x100C93B6.
# Chains ahead of photo_lut's existing 12-byte hook at MIPU_APPLY (0x100C93B6) via assembly.jump.
APPLY_INIT_SITE = 0x100C93B6
APPLY_INIT_STOCK = bytes.fromhex('2de9f0410d4604464ff00007')  # push.w {r4-r8,lr}; mov r5,r1; mov r4,r0; mov.w r7,#0
APPLY_INIT_RESUME = APPLY_INIT_SITE + len(APPLY_INIT_STOCK)
INIT_LOG_SLOTS = 9
INIT_LOG_SLOT_SIZE = 1024
INIT_LOG_SIZE = 32 + INIT_LOG_SLOTS * INIT_LOG_SLOT_SIZE
INIT_SUB_DESCS = (
    (0x00, 17), (0x04, 13), (0x0C, 20), (0x10, 9), (0x14, 9), (0x18, 6),
    (0x1C, 3), (0x20, 3), (0x24, 6), (0x54, 44), (0xA0, 60), (0x34, 5),
)


def _take_over_mipu_apply(plan):
    """Remove an earlier jump() edit on APPLY_INIT_SITE (photo_lut) and return its hook."""
    from ...platform.z30_120 import BASE
    prefix = bytes.fromhex('dff804f000bf')
    for edit in plan.edits:
        if edit.offset == APPLY_INIT_SITE - BASE:
            if len(edit.replacement) != 12 or edit.replacement[:6] != prefix:
                raise ValueError(f'{edit.name}: unexpected hook on MIPU_APPLY, cannot chain')
            plan.edits.remove(edit)
            return struct.unpack_from('<I', edit.replacement, 6)[0] & ~1
    return None


def _trace_init_params(plan, diag, hooks):
    """Capture init events (slots 0..5 first 6, 6..7 rolling latest) and u0 frame 1/60 (slot 8)."""
    from ...assembly import jump
    if plan.image.read(APPLY_INIT_SITE, len(APPLY_INIT_STOCK)) != APPLY_INIT_STOCK:
        raise ValueError(f'Unexpected stock MIPU apply entry at {APPLY_INIT_SITE:#x}')
    previous = _take_over_mipu_apply(plan)
    init_log = plan.alloc(bytes(INIT_LOG_SIZE))
    desc = plan.alloc(b''.join(struct.pack('<BB', off, nwords) for off, nwords in INIT_SUB_DESCS))
    hook = plan.alloc(bytes(384))
    chain = (f'ldr.w pc,={previous | 1};' if previous else
             'push.w {r4-r8,lr};mov r5,r1;mov r4,r0;mov.w r7,#0;'
             f'ldr.w pc,={APPLY_INIT_RESUME | 1};')
    src = (
        'push.w {r0-r8,ip,lr};'
        f'ldr r6,={init_log};'
        'ldr r4,[r6];adds r4,#1;str r4,[r6];'
        'ldrb r7,[r0,#4];'
        'mov r8,r2;'
        'tst r1,#3;bne chk_done;'
        'lsrs r5,r1,#29;cmp r5,#6;bne chk_done;'
        'movs r5,#0;'
        'chk_loop:ldr ip,[r1,r5];orr.w r8,r8,ip;adds r5,#4;cmp r5,#40;bne chk_loop;'
        'chk_done:cmp r8,#0;beq not_init;'
        'ldr r4,[r6,#4];adds r5,r4,#1;str r5,[r6,#4];'
        'cbnz r7,u1_init;'
        'ldr r5,[r6,#8];adds r5,#1;str r5,[r6,#8];b pick_slot;'
        'u1_init:ldr r5,[r6,#12];adds r5,#1;str r5,[r6,#12];'
        'pick_slot:cmp r4,#6;blo capture_slot;'
        'and.w r4,r4,#1;adds r4,#6;b capture_slot;'
        'not_init:str lr,[r6,#24];'
        'lsls r5,r7,#16;uxth ip,r2;orr.w r5,r5,ip;str r5,[r6,#28];'
        'cbnz r7,u1_frame;'
        'ldr r5,[r6,#16];adds r5,#1;str r5,[r6,#16];'
        'cmp r5,#1;beq cap_slot8;cmp r5,#60;beq cap_slot8;b exit_hook;'
        'u1_frame:ldr r5,[r6,#20];adds r5,#1;str r5,[r6,#20];b exit_hook;'
        'cap_slot8:movs r4,#8;'
        'capture_slot:add.w r4,r6,r4,lsl #10;adds r4,#32;'
        'ldr r5,[r6];str r5,[r4];'
        'str r7,[r4,#4];str r2,[r4,#8];str r3,[r4,#12];str lr,[r4,#16];'
        f'ldr r5,={MOVIE_MODE_RAM};ldr r5,[r5];str r5,[r4,#20];'
        f'ldr r5,={diag + 8};ldr r5,[r5];str r5,[r4,#24];'
        'str r1,[r4,#28];adds r4,#32;'
        'tst r1,#3;bne bad_params;'
        'lsrs r0,r1,#29;cmp r0,#6;bne bad_params;'
        'movs r2,#53;mov r5,r1;'
        'copy_p:ldr r0,[r5],#4;str r0,[r4],#4;subs r2,#1;bne copy_p;b do_subs;'
        'bad_params:movs r1,#0;movs r0,#0;movs r2,#53;'
        'zero_p:str r0,[r4],#4;subs r2,#1;bne zero_p;'
        f'do_subs:ldr r6,={desc};movs r7,#{len(INIT_SUB_DESCS)};'
        'sub_loop:ldrb r0,[r6],#1;ldrb r2,[r6],#1;'
        'cbz r1,sub_zero;'
        'ldr r5,[r1,r0];tst r5,#3;bne sub_zero;'
        'lsrs r0,r5,#29;cmp r0,#6;bne sub_zero;'
        'sub_copy:ldr r0,[r5],#4;str r0,[r4],#4;subs r2,#1;bne sub_copy;b sub_next;'
        'sub_zero:movs r0,#0;'
        'sub_z:str r0,[r4],#4;subs r2,#1;bne sub_z;'
        'sub_next:subs r7,#1;bne sub_loop;'
        f'exit_hook:pop.w {{r0-r8,ip,lr}};{chain}'
    )
    plan.put(hook, assemble(src, hook, 384))
    plan.edit(APPLY_INIT_SITE, jump(APPLY_INIT_SITE, hook, len(APPLY_INIT_STOCK)),
              'nlog-trial v21: trace LiveView init params+0x00..0x24 at 0x100c93b6', APPLY_INIT_STOCK)
    hooks.update(init_log=hex(init_log), init_hook=hex(hook | 1), init_desc=hex(desc),
                 init_chained=previous and hex(previous | 1))


def _trace_controls(plan, diag, hooks, force_mode=False):
    """Log the original stores, tagged with build and completed gamma counters."""
    ring = plan.alloc(bytes(CONTROL_SIZE))
    gamma = int(hooks['trace'], 16)
    hooks['controls'] = hex(ring)
    for site, (stock, base, unit, value, ret) in CONTROL_WRITES.items():
        expected = bytes.fromhex(stock)
        if plan.image.read(site, 8) != expected:
            raise ValueError(f'Unexpected MIPU control store at {site:#x}')
        prefix = expected[:-2] if ret else expected
        end = ret or f'ldr.w pc,={site + 9}'
        hook = plan.alloc(bytes(128))
        override = ''
        if force_mode and site == UPLOAD_SITE:
            # Same movie caller as v10. Stock ADDS and LSLS restore NZCV.
            # Retain the original r1 for the caller after logging the actual store.
            prefix = b''
            override = (
                f'push {{r1,r3}};ldr r3,=0x100ca06b;cmp lr,r3;bne normal;'
                f'ldr r3,={MOVIE_MODE_RAM};ldr r3,[r3];cmp r3,#2;bne normal;'
                'ldrb r3,[r0,#4];cbnz r3,normal;movs r1,#1;'
                'normal:ldrb r0,[r0,#4];adds r2,#0x60;lsls r0,r0,#18;str r1,[r2,r0];'
            )
            end = 'pop {r1,r3};' + end
        # Non-flag-setting instructions only. Preserve LR and all live registers.
        scratch = 'r5' if override else 'ip'
        saved = '{r5,r6,r7}' if override else '{r6,r7,ip}'
        asm = (
            f'push.w {saved};ldr r6,={ring};ldr r7,[r6];'
            'and.w r7,r7,#127;add.w r7,r7,r7,lsl #1;add.w r7,r6,r7,lsl #3;'
            f'add.w {scratch},r{base},r{unit};str {scratch},[r7,#8];str r{value},[r7,#12];'
            f'ldr {scratch},={diag+8};ldr {scratch},[{scratch}];str {scratch},[r7,#16];'
            f'ldr {scratch},={gamma};ldr {scratch},[{scratch}];str {scratch},[r7,#20];str lr,[r7,#24];'
            f'ldr {scratch},[r6];add.w {scratch},{scratch},#1;str {scratch},[r7,#4];str {scratch},[r6];'
            f'pop.w {saved};{end};'
        )
        plan.put(hook, prefix + assemble(override + asm, hook + len(prefix), 128 - len(prefix)))
        plan.edit(site, bytes.fromhex('dff800f0') + struct.pack('<I', hook | 1),
                  f'nlog-trial: observe MIPU store {site:#x}', expected)


def add(plan, mode='1b02'):
    keys = KEYS[mode]
    im = plan.image
    if mode in ('v7', 'v8', 'v9', 'v10', 'v10b', 'v11', 'v12', 'v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21'):
        if im.read(JOB_PREP_SITE, len(JOB_PREP_STOCK)) != JOB_PREP_STOCK:
            raise ValueError(f'Unexpected stock MIPU job prep at {JOB_PREP_SITE:#x}')
        if im.read(MIPU_TBL_SITE, len(MIPU_TBL_STOCK)) != MIPU_TBL_STOCK:
            raise ValueError(f'Unexpected stock MIPU table entry at {MIPU_TBL_SITE:#x}')
        if mode == 'v9' and im.read(MIPU_LOG_BIT_SITE, len(MIPU_LOG_BIT_STOCK)) != MIPU_LOG_BIT_STOCK:
            raise ValueError(f'Unexpected stock MIPU log-bit site at {MIPU_LOG_BIT_SITE:#x}')
        full = mode in ('v9', 'v10', 'v10b', 'v11', 'v12', 'v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21')
        selector = 2 if mode == 'v10b' else 1
        # Keep the rebuild halfword at 0x0001 even with the HLG selector.
        force_rebuild = ('movs r2,#1;strh r2,[r4,#0x14];' if selector == 2
                         else 'strh r2,[r4,#0x14];' if full
                         else 'strb r2,[r4,#0x14];' if mode == 'v8' else '')
        diag = plan.alloc(bytes(32 if mode == 'v10' else 24 if full else 20))
        if mode == 'v17':
            # Prime exactly once per patch load in movie mode. Subsequent calls
            # keep both incoming flags, including any stock rebuild request.
            force_rebuild = (f'ldr r1,={diag + 12};ldr r1,[r1];cbnz r1,primed;'
                             'strh r2,[r4,#0x14];primed:')
        hook1 = plan.alloc(bytes(MIPU_HOOK_SIZE))
        hook2 = plan.alloc(bytes(MIPU_HOOK_SIZE))
        src1 = (
            'ldr r4,[r0,#0x20];mov r5,r0;ldr r3,[r0];str r3,[r4];'
            'push {r1,r2};'
            f'ldr r1,={diag};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            'cbz r3,jp_done;'
            f'ldr r1,={MOVIE_MODE_RAM};ldr r2,[r1];cmp r2,#2;bne jp_done;'
            'movs r2,#1;strb.w r2,[r3,#0x7b];'
            f'ldr r1,={diag + 4};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            f'jp_done:pop {{r1,r2}};ldr.w pc,={JOB_PREP_RESUME | 1};'
        )
        src2 = (
            'mov r4,r0;ldr r0,[r0,#0x28];'
            f'ldr r1,={diag + 8};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            f'ldr r1,={diag + 16};ldrh r2,[r4,#0x14];str r2,[r1];'
            'cbz r0,mt_done;'
            f'ldr r1,={MOVIE_MODE_RAM};ldr r2,[r1];cmp r2,#2;bne mt_done;'
            f'movs r2,#{selector};strb r2,[r0,#8];{force_rebuild}'
            f'ldr r1,={diag + 12};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            f'mt_done:add.w r3,r4,#0xa4;ldr.w pc,={MIPU_TBL_RESUME | 1};'
        )
        plan.put(hook1, assemble(src1, hook1, MIPU_HOOK_SIZE))
        plan.put(hook2, assemble(src2, hook2, MIPU_HOOK_SIZE))
        plan.edit(JOB_PREP_SITE, OUR_JUMP_PREFIX + struct.pack('<I', hook1 | 1),
                  f'nlog-trial {mode}: set [job[0]+0x7b]=1 when 0x181e==2', JOB_PREP_STOCK)
        tbl_desc = ('set ctx selector 1 and prime once on first movie call' if mode == 'v17'
                    else f'set [ctx+8]={selector}, [r4+0x14]=1, [r4+0x15]=0 when 0x181e==2' if full
                    else 'set [ctx+8]=1 and [r4+0x14]=1 when 0x181e==2' if mode == 'v8'
                    else 'set [ctx+8]=1 when 0x181e==2')
        plan.edit(MIPU_TBL_SITE, OUR_JUMP_PREFIX + struct.pack('<I', hook2 | 1),
                  f'nlog-trial {mode}: {tbl_desc}', MIPU_TBL_STOCK)
        hooks_info = dict(job_prep=hex(hook1 | 1), mipu_tbl=hex(hook2 | 1), diag=hex(diag))
        if mode in ('v11', 'v12', 'v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21'):
            # The selector adds 64 for HLG. Preserve both tables in contiguous
            # storage. Never detour 0x101c051c: BLT re-enters at 0x101c0522.
            pair = bytearray(im.read(NLOG_BUNDLE, 128))
            index, expected = ((13, (0x117fc6d6, 0x117ff2bc)) if mode == 'v11'
                               else (9, (0x117fb322, 0x117fdf08)))
            pos = 4 * index
            if struct.unpack_from('<I60xI', pair, pos) != expected:
                raise ValueError(f'Unexpected stock LUT {index} pointers')
            if mode in ('v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21'):
                # Diagnostic only: raise the toe and optionally clip highlights.
                values = struct.unpack('<1230H', im.read(expected[0], 2460))
                ceiling = 16384 if mode in ('v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21') else 32767
                gamma = plan.alloc(struct.pack('<1230H', *(min(ceiling, max(12288, v)) for v in values)))
                struct.pack_into('<I', pair, pos, gamma)
                hooks_info['gamma_copy'] = hex(gamma)
            else:
                pair[pos:pos+4] = pair[pos+64:pos+68]
            copy = plan.alloc(bytes(pair))
            plan.edit(BUNDLE_LITERAL, struct.pack('<I', copy),
                      f'nlog-trial {mode}: N-Log with modified table {index} via bundle literal',
                      struct.pack('<I', NLOG_BUNDLE))
            hooks_info['bundle_copy'] = hex(copy)
        if mode in ('v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21'):
            _trace_gamma(plan, diag, hooks_info)
        if mode in ('v16', 'v17', 'v18', 'v19', 'v20'):
            _trace_controls(plan, diag, hooks_info, force_mode=mode in ('v18', 'v20'))
        if mode == 'v21':
            _trace_init_params(plan, diag, hooks_info)
        if mode in ('v19', 'v20'):
            # Isolate the factory bit-15 path. No additional register accesses:
            # only select the stock ORR branch for the unit-0 movie apply caller.
            enable = plan.alloc(bytes(64))
            plan.put(enable, assemble(
                'mov r6,r1;ldrb r1,[r0,#4];mov r4,r0;cbnz r1,keep;'
                'push {r2,r3};ldr r2,=0x100c97f9;cmp lr,r2;bne restore;'
                f'ldr r2,={MOVIE_MODE_RAM};ldr r2,[r2];cmp r2,#2;bne restore;'
                'movs r6,#1;restore:pop {r2,r3};'
                f'keep:adds r5,#0x94;ldr.w pc,={ENABLE_SITE+9};', enable, 64))
            plan.edit(ENABLE_SITE, bytes.fromhex('dff800f0') + struct.pack('<I', enable | 1),
                      f'nlog-trial {mode}: test stock MIPU bit 15 on movie apply', ENABLE_STOCK)
            hooks_info['enable_test'] = hex(enable | 1)
        if mode == 'v10':
            if im.read(UPLOAD_SITE, 8) != UPLOAD_STOCK:
                raise ValueError('Unexpected stock MIPU upload')
            hook3 = plan.alloc(bytes(MIPU_HOOK_SIZE))
            # Intercept only the stock call. Leave the config and adjacent bytes intact.
            src3 = (
                'push {r1,r3};ldrb r0,[r0,#4];ldr r3,=0x100ca06b;cmp lr,r3;bne upload;'
                f'ldr r3,={MOVIE_MODE_RAM};ldr r3,[r3];cmp r3,#2;bne upload;'
                f'ldr r3,={diag + 20};str r1,[r3,#4];str r0,[r3,#8];'
                'ldr r1,[r3];adds r1,#1;str r1,[r3];movs r1,#1;'
                'upload:adds r2,#0x60;lsls r0,r0,#18;str r1,[r2,r0];pop {r1,r3};bx lr;'
            )
            plan.put(hook3, assemble(src3, hook3, MIPU_HOOK_SIZE))
            plan.edit(UPLOAD_SITE, bytes.fromhex("dff800f0") + struct.pack('<I', hook3 | 1),
                      'nlog-trial v10: override stock MIPU mode argument in movie mode', UPLOAD_STOCK)
            hooks_info['upload'] = hex(hook3 | 1)
        if mode == 'v9':
            hook3 = plan.alloc(bytes(MIPU_HOOK_SIZE))
            src3 = (
                f'ldr r3,={MOVIE_MODE_RAM};ldr r3,[r3];cmp r3,#2;bne lb_stock;'
                'movs r0,#1;strb.w r0,[r1,#0xea];'
                f'ldr r3,={diag + 20};ldr r0,[r3];adds r0,#1;str r0,[r3];'
                'bx lr;'
                'lb_stock:ldrb.w r0,[r0,#0x384];cbz r0,lb_store;cmp r0,#2;bne lb_ret;movs r0,#1;'
                'lb_store:strb.w r0,[r1,#0xea];'
                'lb_ret:bx lr;'
            )
            plan.put(hook3, assemble(src3, hook3, MIPU_HOOK_SIZE))
            plan.edit(MIPU_LOG_BIT_SITE, OUR_JUMP_PREFIX + struct.pack('<I', hook3 | 1),
                      'nlog-trial v9: set [params+0xa0]+0xea=1 (0x20380e14=1) when 0x181e==2',
                      MIPU_LOG_BIT_STOCK)
            hooks_info['mipu_log_bit'] = hex(hook3 | 1)
        plan.features['nlog_trial'] = dict(
            mode=mode, keys=[], forced_value=None, hook=None, chained=None,
            record_check=None, continue_at=None, stored_setting_unchanged=True,
            device_verified=False, force_static_rebuild=(mode in ('v8', 'v9', 'v10', 'v10b', 'v11', 'v12', 'v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21')),
            mipu_nlog_hooks=hooks_info,
        )
        return
    is_real_pipeline = mode in ('v4', 'v5', 'v6')
    forced_val = 0 if is_real_pipeline else 1
    if im.read(GETTER, len(GETTER_STOCK)) != GETTER_STOCK:
        raise ValueError('Unexpected stock settings read entry')
    if im.read(CHECK, 4) != CHECK_STOCK:
        raise ValueError('Unexpected stock movie record-start check')
    if is_real_pipeline:
        if im.read(IS_NLOG_HDMI_CALL, len(IS_NLOG_HDMI_STOCK)) != IS_NLOG_HDMI_STOCK:
            raise ValueError('Unexpected stock is_nlog_active HDMI check')
        if im.read(IS_NLOG_CAP_CALL, len(IS_NLOG_CAP_STOCK)) != IS_NLOG_CAP_STOCK:
            raise ValueError('Unexpected stock is_nlog_active cap check')
        if im.read(IS_NLOG_10BIT_CHK, len(IS_NLOG_10BIT_STOCK)) != IS_NLOG_10BIT_STOCK:
            raise ValueError('Unexpected stock is_nlog_active 10-bit check')
    if mode == 'v5':
        for addr, stock_bytes, desc in ISP_NLOG_BPL_GATES:
            if im.read(addr, len(stock_bytes)) != stock_bytes:
                raise ValueError(f'Unexpected stock ISP N-Log bpl at {addr:#x} ({desc})')
    if mode == 'v6':
        if im.read(JOB_PREP_SITE, len(JOB_PREP_STOCK)) != JOB_PREP_STOCK:
            raise ValueError(f'Unexpected stock MIPU job prep at {JOB_PREP_SITE:#x}')
        if im.read(MIPU_TBL_SITE, len(MIPU_TBL_STOCK)) != MIPU_TBL_STOCK:
            raise ValueError(f'Unexpected stock MIPU table entry at {MIPU_TBL_SITE:#x}')
    previous = _take_over_getter(plan)
    hook = plan.alloc(bytes(HOOK_SIZE))
    chain = (f'ldr.w pc,={previous | 1};' if previous else
             f'push {{r3-r5,lr}};mov r4,r1;movs r1,#0;str r1,[r4];ldr.w pc,={GETTER_RESUME | 1};')
    match = f'movw r2,#{keys[0]};uxth r3,r0;cmp r3,r2;'
    for k in keys[1:]:
        match += f'beq nl_on;movw r2,#{k};cmp r3,r2;'
    on_body = ('movs r0,#0;str r0,[r1];movs r0,#1;bx lr;' if forced_val == 0
               else 'movs r0,#1;str r0,[r1];bx lr;')
    source = (f'{match}bne nl_next;'
              f'nl_on:{on_body}'
              f'nl_next:{chain}')
    plan.put(hook, assemble(source, hook, HOOK_SIZE))
    plan.edit(GETTER, OUR_JUMP_PREFIX + struct.pack('<I', hook | 1),
              f'nlog-trial: read {"+".join(f"{k:#06x}" for k in keys)} as {forced_val}', GETTER_STOCK)
    plan.edit(CHECK, branch_w(CHECK, CHECK_CONTINUE), 'nlog-trial: skip the N-Log/HLG record block', CHECK_STOCK)
    info = dict(mode=mode, keys=[hex(k) for k in keys], forced_value=forced_val, hook=hex(hook | 1),
                chained=previous and hex(previous | 1),
                record_check=hex(CHECK), continue_at=hex(CHECK_CONTINUE),
                stored_setting_unchanged=True, device_verified=False)
    if is_real_pipeline:
        plan.edit(IS_NLOG_HDMI_CALL, bl_w(IS_NLOG_HDMI_CALL, IS_NLOG_MOVIE_CHECK),
                  f'nlog-trial {mode}: bypass HDMI-connected gate in is_nlog_active', IS_NLOG_HDMI_STOCK)
        plan.edit(IS_NLOG_CAP_CALL, IS_NLOG_CAP_SKIP,
                  f'nlog-trial {mode}: bypass HDMI cap call in is_nlog_active', IS_NLOG_CAP_STOCK)
        plan.edit(IS_NLOG_10BIT_CHK, THUMB_NOP * 2,
                  f'nlog-trial {mode}: bypass 10-bit EDID gate in is_nlog_active', IS_NLOG_10BIT_STOCK)
        info['is_nlog_active_edits'] = dict(
            hdmi_call=hex(IS_NLOG_HDMI_CALL),
            hdmi_target=hex(IS_NLOG_MOVIE_CHECK),
            cap_call=hex(IS_NLOG_CAP_CALL),
            tenbit_check=hex(IS_NLOG_10BIT_CHK),
        )
    if mode == 'v5':
        for addr, stock_bytes, desc in ISP_NLOG_BPL_GATES:
            plan.edit(addr, THUMB_NOP, f'nlog-trial v5: {desc}', stock_bytes)
        info['isp_nlog_bpl_nops'] = [hex(a) for a, _, _ in ISP_NLOG_BPL_GATES]
    if mode == 'v6':
        diag = plan.alloc(bytes(16))
        hook1 = plan.alloc(bytes(MIPU_HOOK_SIZE))
        hook2 = plan.alloc(bytes(MIPU_HOOK_SIZE))
        src1 = (
            'ldr r4,[r0,#0x20];mov r5,r0;ldr r3,[r0];str r3,[r4];'
            'push {r1,r2};'
            f'ldr r1,={diag};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            'cbz r3,jp_done;'
            f'ldr r1,={MOVIE_MODE_RAM};ldr r2,[r1];cmp r2,#2;bne jp_done;'
            f'ldr r1,={EFF_NLOG_RAM};ldr r2,[r1];cbnz r2,jp_done;'
            'movs r2,#1;strb.w r2,[r3,#0x7b];'
            f'ldr r1,={diag + 4};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            f'jp_done:pop {{r1,r2}};ldr.w pc,={JOB_PREP_RESUME | 1};'
        )
        src2 = (
            'mov r4,r0;ldr r0,[r0,#0x28];'
            f'ldr r1,={diag + 8};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            'cbz r0,mt_done;'
            f'ldr r1,={MOVIE_MODE_RAM};ldr r2,[r1];cmp r2,#2;bne mt_done;'
            f'ldr r1,={EFF_NLOG_RAM};ldr r2,[r1];cbnz r2,mt_done;'
            'movs r2,#1;strb r2,[r0,#8];'
            f'ldr r1,={diag + 12};ldr r2,[r1];adds r2,#1;str r2,[r1];'
            f'mt_done:add.w r3,r4,#0xa4;ldr.w pc,={MIPU_TBL_RESUME | 1};'
        )
        plan.put(hook1, assemble(src1, hook1, MIPU_HOOK_SIZE))
        plan.put(hook2, assemble(src2, hook2, MIPU_HOOK_SIZE))
        plan.edit(JOB_PREP_SITE, OUR_JUMP_PREFIX + struct.pack('<I', hook1 | 1),
                  'nlog-trial v6: set [job[0]+0x7b]=1 when 0x181e==2 && 0x18a5==0', JOB_PREP_STOCK)
        plan.edit(MIPU_TBL_SITE, OUR_JUMP_PREFIX + struct.pack('<I', hook2 | 1),
                  'nlog-trial v6: set [ctx+8]=1 when 0x181e==2 && 0x18a5==0', MIPU_TBL_STOCK)
        info['mipu_nlog_hooks'] = dict(job_prep=hex(hook1 | 1), mipu_tbl=hex(hook2 | 1), diag=hex(diag))
    plan.features['nlog_trial'] = info
