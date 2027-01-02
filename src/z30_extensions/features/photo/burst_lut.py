# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fast LUT for the private Q0/Q1 still commands shared by C20 and C30."""

from dataclasses import dataclass

from ...assembly import constant as c, invoke as n, jump
from ..gyro.native import emit, pack
from ..video.tone_mode import SHOOT_MOVIE
from . import photo_lut as lut
from .burst_menu import check

# Both pinned ARM cores use align64(state->priv_q0_raw)->cmd in run_mipu_job
# and tail_job. Check the adjacent state offsets before relying on this ABI.
PRIVATE_BANK = 145952
CMD = 0x34


def _freeze(f, buf, seq, frozen, warm):
    """Arm only. A zero strength tag disables this group, otherwise tag = strength + 1."""
    return f"""
        push {{r4-r8,lr}};{c('r4', frozen)}movs r0,#0;str r0,[r4];dmb sy;
        {n(f['fastlut_get'])}cmp r0,#0;beq done;ldr r0,[r0];cmp r0,#1;bne done;
        {c('r5', seq)}ldr r6,[r5];tst r6,#1;bne done;dmb sy;
        {n(f['plut_get'])}cmp r0,#0;beq done;
        ldr r1,[r0,#{lut.ST_SLOT}];subs r1,#1;cmp r1,#{lut.LUT_SLOTS};bhs done;
        ldr r7,[r0,#{lut.ST_STRENGTH}];cmp r7,#3;bhi done;
        {c('r0', buf)}ldr r1,[r0];{c('r2', lut.MIPU_MAGIC)}cmp r1,r2;bne done;
        ldr r1,[r0,#4];tst r1,#{lut.MIPU_FLAG_VALID};beq done;
        adds r1,r4,#4;movs r2,#{lut.MIPU_EXT_TOTAL_BYTES // 4};
        copy:ldr r3,[r0],#4;str r3,[r1],#4;subs r2,#1;bne copy;
        dmb sy;ldr r0,[r5];cmp r0,r6;bne done;
        mov r0,r7;{n(warm)}adds r7,#1;dmb sy;str r7,[r4];dmb sy;
        done:pop {{r4-r8,pc}};
    """


def _apply(bank, frozen, prepare, replay):
    """Run after the burst observer. Never touch EVF, OEM handoff or the dual slave."""
    sites = ''.join(f'{c("r12", site)}cmp lr,r12;beq candidate;' for site in lut.MIPU_STILL_RETURN_SITES)
    return f"""
        {c('r12', frozen)}ldr r12,[r12];cmp r12,#0;beq stock;
        {c('r12', bank)}add r12,r12,#63;bic r12,r12,#63;add r12,r12,#{CMD};
        cmp r1,r12;bne stock;{sites}b stock;
        candidate:{c('r12', SHOOT_MOVIE)}ldrb r12,[r12];cmp r12,#0;bne stock;
        ldrb r12,[r0,#4];cmp r12,#1;bne apply;
        ldr r12,[r1,#0xcc];cmp r12,#0;bne stock;
        apply:push {{r4-r8,lr}};mov r4,r0;mov r5,r1;bl stock;
        movs r6,r0;bne done;
        {c('r3', frozen)}ldr r2,[r3];subs r2,#1;cmp r2,#3;bhi done;dmb sy;
        mov r0,r5;movs r1,#0;{n(prepare)}mov r0,r4;{n(replay)}
        done:mov r0,r6;pop {{r4-r8,pc}};
        stock:push.w {{r4-r8,lr}};mov r5,r1;mov r4,r0;mov.w r7,#0;
        .balign 4;ldr.w pc,[pc,#0];.word {lut.MIPU_APPLY_RESUME | 1};
    """


@dataclass(frozen=True)
class Tables:
    writer: int
    field: int
    flag: int
    snap: int
    count: int
    size: int
    inputs: int
    originals: int
    outputs: int
    composed: int


def _tables(plan):
    # The overlay sees a private parameter struct. Y2C uses slots 2/3, not 0/1.
    for writer, field, flag, snap, count, size in (
        (lut.MIPU_WRITE_CMAT, 0x54, 8, lut.SNAP_CMAT, 1, 20),
        (lut.MIPU_WRITE_TONE, 0x5C, 1, lut.SNAP_TONE_PTRS, 6, 412),
        (lut.MIPU_WRITE_RGB65, 0x64, 16, lut.SNAP_RGB65_PTRS, 6, 132),
        (lut.MIPU_WRITE_Y2C, 0x78, 2, lut.SNAP_Y2C_PTRS, 2, 516),
        (lut.MIPU_WRITE_HSL, 0x68, 4, lut.SNAP_HSL_PTRS, 12, 64),
    ):
        pad = 8 if writer == lut.MIPU_WRITE_Y2C else 0
        yield Tables(
            writer,
            field,
            flag,
            snap,
            count,
            size,
            plan.alloc(bytes(pad + 4 * count)),
            plan.alloc(bytes(size * count)),
            plan.alloc(bytes(4 * count)),
            plan.alloc(bytes(size * count)),
        )


def _compose(groups, snap):
    """Redirect every writer to RAM. This code never configures hardware on the UI task."""

    def write(address):
        return f'bl save_{address:x};'

    code = lut._mipu_overlay_asm(snap, write)
    for g in groups:
        # Convert each stock writer's arguments to a slot index and source pointer.
        args = {
            lut.MIPU_WRITE_CMAT: 'mov r3,r1;movs r1,#0;',
            lut.MIPU_WRITE_HSL: 'mov r3,r2;',
            lut.MIPU_WRITE_Y2C: '',
            lut.MIPU_WRITE_TONE: 'add r1,r1,r2,lsl #1;',
            lut.MIPU_WRITE_RGB65: 'add r1,r1,r2,lsl #1;',
        }[g.writer]
        code += f"""
            save_{g.writer:x}:{args}{c('r0', g.composed)}movw r2,#{g.size};mla r0,r1,r2,r0;
            {c('r12', g.outputs)}str r0,[r12,r1,lsl #2];movs r2,#{g.size // 4};b save_words;
        """
    return code + 'save_words:ldr r1,[r3],#4;str r1,[r0],#4;subs r2,#1;bne save_words;bx lr;'


def _replay(groups):
    code = 'push {r4-r6,lr};mov r4,r0;'
    for g in groups:
        args = {
            lut.MIPU_WRITE_CMAT: 'mov r1,r3;',
            lut.MIPU_WRITE_HSL: 'mov r1,r6;mov r2,r3;',
            lut.MIPU_WRITE_Y2C: 'mov r1,r6;movs r2,#1;',
            lut.MIPU_WRITE_TONE: 'and r1,r6,#1;lsrs r2,r6,#1;',
            lut.MIPU_WRITE_RGB65: 'and r1,r6,#1;lsrs r2,r6,#1;',
        }[g.writer]
        code += f"""
            {c('r5', g.outputs)}movs r6,#0;
            wr_{g.field}:ldr r3,[r5,r6,lsl #2];cmp r3,#0;beq next_{g.field};
            mov r0,r4;{args}{n(g.writer)}
            next_{g.field}:adds r6,#1;cmp r6,#{g.count};blo wr_{g.field};
        """
    return code + 'pop {r4-r6,pc};'


def _warm(groups, snap, preview, prepare):
    # The controller creates its actual ISP template only after Frame 0.
    # Seed with the latest stock LV tables. Never lend a live pointer to the compositor.
    code = f'mov r2,r0;{c("r0", preview)}{c("r1", snap)}ldr r1,[r1,#{lut.SNAP_FLAGS}];'
    for g in groups:
        code += f"""{c('r3', snap + g.snap)}tst r1,#{g.flag};it eq;moveq r3,#0;
                    str r3,[r0,#{g.field}];"""
    return code + f'movs r1,#1;{c("r12", prepare | 1)}bx r12;'


def _prepare(groups, frozen, work, compose):
    """r0 = stock command, r1 = new group, r2 = strength. Only rebuild changed tables."""
    # Q0 and Q1 serialize on the same private command bank. Compare contents, not
    # pointers: MIPU_PREP may reuse storage. Never keep borrowed OEM pointers.
    code = f"""
        push {{r4-r11,lr}};sub sp,#4;str r2,[sp];mov r4,r0;{c('r5', work)}mov r6,r1;movs r7,#0;
        movs r10,#0;{c('r0', frozen + 4)}ldr r1,[r0,#4];
        tst r1,#{lut.MIPU_FLAG_RGB65 | lut.MIPU_FLAG_DIRECT_ISP};beq selected;
        ldr r2,[r4,#0x64];cmp r2,#0;beq selected;
        ldr r2,[r0,#{lut.MIPU_TOTAL_BYTES}];{c('r3', lut.RGB65_MAGIC)}cmp r2,r3;bne selected;
        ldr r2,[r0,#{lut.MIPU_TOTAL_BYTES + 4}];tst r2,#{lut.RGB65_FLAG_VALID};beq selected;
        movs r10,#1;tst r1,#{lut.MIPU_FLAG_RGB65};it ne;movne r10,#2;
        selected:
    """
    for g in groups:
        source = f'ldr r2,[r4,#{g.field}];'
        target = c('r0', g.inputs)
        if g.writer == lut.MIPU_WRITE_CMAT:
            source = f'add r2,r4,#{g.field};'
            target += 'ldr r0,[r0];'
        elif g.writer == lut.MIPU_WRITE_Y2C:
            source += 'cmp r2,#0;it ne;addne r2,#8;'
        elif g.writer == lut.MIPU_WRITE_TONE:
            source += 'cmp r10,#2;it eq;moveq r2,#0;'
        elif g.writer == lut.MIPU_WRITE_RGB65:
            source += 'cmp r10,#0;it eq;moveq r2,#0;'
        pad = 8 if g.writer == lut.MIPU_WRITE_Y2C else 0
        code += f"""
            {source}{c('r3', g.inputs + pad)}{c('r8', g.originals)}{c('r9', g.outputs)}
            movs r0,#{g.count};movw r1,#{g.size};bl sync_tables;
            cmp r0,#0;beq unchanged_{g.field};movs r7,#1;{target}
            unchanged_{g.field}:str r0,[r5,#{g.field}];
        """
    # In still mode the only handle read is byte +4 (instance). Use a zeroed
    # dummy in the unused head of the private struct, including at arm time.
    return (
        code
        + f"""
        cmp r7,#0;beq ready;mov r0,r5;mov r1,r5;ldr r2,[sp];{c('r3', (frozen + 4) | 1)}{n(compose)}
        ready:add sp,#4;pop {{r4-r11,pc}};
    """
        + _sync_tables()
    )


def _sync_tables():
    # r0=count, r1=bytes per slot, r2=source vector, r3=owned input vector,
    # r6=force, r8=owned data, r9=output vector. A missing slot is part of the key.
    # Return the source only on change. A removed vector clears its outputs
    # but must stay NULL in work, notably for RGB65 -> MP01 tone fallback.
    return """
        sync_tables:push {r4-r7,r10-r11,lr};mov r4,r0;mov r5,r1;mov r7,r3;mov r10,r2;
        mov r11,r4;cmp r6,#0;bne changed;
        check_slot:movs r0,#0;cmp r2,#0;it ne;ldrne r0,[r2],#4;ldr r1,[r3],#4;
        cmp r0,#0;beq absent;cmp r1,#0;beq changed;
        bl same; bne changed; b checked;
        absent:cmp r1,#0;bne changed;
        checked:subs r4,#1;bne check_slot;
        movs r0,#0;pop {r4-r7,r10-r11,pc};
        changed:mov r4,r11;movs r6,#0;
        copy_slot:str r6,[r9],#4;movs r0,#0;cmp r10,#0;it ne;ldrne r0,[r10],#4;
        cmp r0,#0;beq empty;str r8,[r7],#4;mov r12,r5;
        tst r0,#3;bne copy_short;
        copy_word:ldr r1,[r0],#4;str r1,[r8],#4;subs r12,#4;bne copy_word;b copied;
        copy_short:ldrh r1,[r0],#2;strh r1,[r8],#2;subs r12,#2;bne copy_short;b copied;
        empty:str r6,[r7],#4;add r8,r8,r5;
        copied:subs r4,#1;bne copy_slot;
        mov r0,r10;pop {r4-r7,r10-r11,pc};

        same:push {r4-r11,lr};mov r12,r5;tst r0,#3;bne short_cmp;
        block_cmp:ldmia r0!,{r4-r7};ldmia r1!,{r8-r11};
        cmp r4,r8;ittt eq;cmpeq r5,r9;cmpeq r6,r10;cmpeq r7,r11;bne compared;
        sub r12,#16;cmp r12,#16;bhs block_cmp;cmp r12,#0;beq compared;
        word_cmp:ldr r4,[r0],#4;ldr r5,[r1],#4;cmp r4,r5;bne compared;
        subs r12,#4;bne word_cmp;b compared;
        short_cmp:ldrh r4,[r0],#2;ldrh r5,[r1],#2;cmp r4,r5;bne compared;
        subs r12,#2;bne short_cmp;
        compared:pop {r4-r11,pc};
    """


def install(plan, layout, functions):
    """Keep the controller's register-saving observer and replace only its stock replay."""
    base = plan.tail_base
    (bridge,) = [b & ~1 for site, _, b in layout['routes'] if site == lut.MIPU_APPLY]
    replay = bridge + 0x44
    original = lut.MIPU_APPLY_EXPECTED + bytes.fromhex('dff800f0') + pack(lut.MIPU_APPLY_RESUME | 1)
    offset = replay - base
    check(
        plan.tail[offset - 4 : offset] == bytes.fromhex('bde8ff5f')
        and plan.tail[offset : offset + len(original)] == original,
        'Unexpected burst MIPU observer',
    )
    check(layout['size'] == 153888 and layout['lab'][36] + 8 == PRIVATE_BANK, 'Burst private bank ABI')
    bank = base + layout['state'] + PRIVATE_BANK
    frozen = plan.alloc(bytes(4 + lut.MIPU_EXT_TOTAL_BYTES))
    photo = plan.features['photo_lut']
    snap = int(photo['stock_snap'], 16)
    groups = tuple(_tables(plan))
    work = plan.alloc(bytes(128))
    preview = plan.alloc(bytes(128))
    compose = emit(plan, _compose(groups, snap), 2816)
    prepare = emit(plan, _prepare(groups, frozen, work, compose), 768)
    warm = emit(plan, _warm(groups, snap, preview, prepare), 160)
    write = emit(plan, _replay(groups), 256)
    freeze = emit(plan, _freeze(functions, int(photo['mipu_buf'], 16), snap + lut.SNAP_SEQ, frozen, warm), 224)
    apply = emit(plan, _apply(bank, frozen, prepare, write), 256)
    plan.put(replay, jump(replay, apply))
    return dict(
        freeze=freeze,
        apply=apply,
        frozen=frozen,
        bank=bank,
        compose=compose,
        prepare=prepare,
        write=write,
        camera_verified=False,
    )
