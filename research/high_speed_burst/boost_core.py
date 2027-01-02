# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the v97 scheduler/preview from a pinned, locally supplied Z30BOOST repo.

Upstream C and headers are MIT, Copyright (c) 2026 Z30BOOST contributors.
No upstream build scripts are run. Keep the MIT notice with combined builds.
"""

import subprocess
from pathlib import Path

from compile_core import HEADERS, check, replace, compile_arm

REV = '904b2e0d514d30496c253a706fa3143e0f8d9a2a'
PROFILES = {'C20': (7348, 100, 0x27010520), 'C30': (4898, 54, 0x27010530)}


def source(repo, path):
    data = subprocess.check_output(['git', '--no-replace-objects', '-C', str(repo), 'show', f'{REV}:{path}'])
    return data.decode('utf-8').replace('\r\n', '\n')


def adapt_preview(t):
    i = t.index('static void view_kick_yc(')
    j = t.index('__attribute__', i)
    t = t[:i] + '#include "view_dispatch.h"\n' + t[j:]
    t = replace(t, '    v->pixels = ipu_ctx;', '    v->pending = 0u;\n    v->pixels = ipu_ctx;')
    # Remember the address pair for each borrowed bank, including the
    # original scanout. Do not clear a register now owned by another view.
    i = t.index('static void view_disarm(')
    j = t.index('__attribute__', i)
    t = (
        t[:i]
        + """static void lcd_snapshot(struct View *v, volatile U *lcd, U offset) {
    U *p = (U *)(void *)(v->tone+offset);
    p[0]=lcd[0x204/4]; p[1]=lcd[0x260/4];
    for (U k=0; k<3; ++k) {
        p[2+2*k]=lcd[0x210/4+k];
        p[3+2*k]=lcd[0x220/4+k];
    }
}
static int banks_owned(struct View *v, volatile U *lcd) {
    /* Bank zero belongs to Nikon. It can rotate before EVF resume. */
    for (U k=1; k<3; ++k) {
        if (!(v->desc[18] & k)) continue;
        if (lcd[0x210/4+k]!=v->borrowed[2*k] || lcd[0x220/4+k]!=v->borrowed[2*k+1]) return 0;
    }
    return lcd[0x204/4]==LCD_SIZE_720;
}
__attribute__((used,noinline)) static void view_disarm(struct state *s) {
    if (!s || !s->view.desc[18]) return;
    volatile U *lcd=(volatile U *)LCD_BASE;
    struct View *v=&s->view;
    /* The LCD scans Pool 28, not the RAW, YC or JPEG rings. OEM may
     * already have changed display mode during handoff. Never abort
     * file completion for a missed flip or touch a reassigned bank. */
    lcd_snapshot(v,lcd,0x220);
    if (!banks_owned(v, lcd) || !lcd[0x210/4] || !lcd[0x220/4]) { v->desc[18]=0; return; }
    lcd[0x260/4]=0;
    __asm__ volatile("dsb sy" ::: "memory");
    SLEEP(20u);
    lcd_snapshot(v,lcd,0x240);
    if ((lcd[0x260/4] & 0x30300u) || !banks_owned(v, lcd)) {
        v->desc[18]=0;
        return;
    }
    for (U k=1; k<=2; ++k) if (v->desc[18] & k) {
        lcd[0x210/4+k]=0;
        lcd[0x220/4+k]=0;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    v->desc[18]=0;
}

"""
        + t[j:]
    )
    t = replace(
        t,
        '    /* Arm bank 1',
        """    lcd_snapshot(v,(volatile U *)LCD_BASE,0x200);
    if (v->desc[18] && (!banks_owned(v, (volatile U *)LCD_BASE) ||
        ybank[0]!=v->borrowed[0] || uvbank[0]!=v->borrowed[1])) return 0;
    v->borrowed[0]=ybank[0]; v->borrowed[1]=uvbank[0];
    /* Arm bank 1""",
    )
    for k in (1, 2):
        mark = f'            v->desc[18] |= {k}u;'
        t = replace(t, mark, f'            v->borrowed[{2 * k}]=y{k}; v->borrowed[{2 * k + 1}]=uv{k};\n' + mark)
    # The reference's fallback can draw into the active bank on a missed
    # latch. Skip that preview instead. Never borrow a third bank from OEM.
    t = replace(
        t,
        'if (!(valid_mask & (1u << cur_req))) {',
        'if (cur_req != cur_act || cur_act > 1u || (valid_mask & 3u) != 3u || !preview_active(s)) {',
    )
    i = t.index('    U next_slot = cur_req;')
    j = t.index('    U y  = ybank[next_slot];', i)
    t = (
        t[:i]
        + """    U next_slot = cur_act ^ 1u;
    if (ybank[0] == ybank[1] || uvbank[0] == uvbank[1]) return 0;
    int can_flip = 1;
"""
        + t[j:]
    )
    t = replace(
        t, '    U done = LOAD(s->ipu_done);', '    U done = LOAD(s->ipu_done);\n    if (!done) preview_unconfirmed(s);'
    )
    t = replace(
        t,
        'if (done == 1u && preview_active(s)) {',
        """if (done == 1u && preview_active(s) &&
        lcd_matches(reg260_b, next_slot, y, uv)) {""",
    )
    t = replace(
        t,
        '(valid_mask & 4u) && bmode < 2u',
        """(valid_mask & 4u) && (v->desc[18] & 2u) && bmode < 2u &&
            lcd_matches(reg260_b, 2, ybank[2], uvbank[2])""",
    )
    t = replace(
        t,
        '            if (!drc) {\n                view_draw_border_only',
        """            if (!drc && preview_active(s) &&
                lcd_matches(reg260_b, 2, ybank[2], uvbank[2])) {
                view_draw_border_only""",
    )
    t = replace(
        t,
        '                    if (((reg260_a >> 16) & 3u) == 2u) break;',
        """                    if (((reg260_a >> 16) & 3u) == 2u) {
                        ((U *)(void *)(v->tone+0x280))[0]++;
                        break;
                    }""",
    )
    t = replace(
        t,
        '        if (!did_3bank_flash) {',
        '        if (!did_3bank_flash && preview_active(s) && lcd_matches(reg260_b, next_slot, y, uv)) {',
    )
    t = replace(
        t,
        'static int preview_active(',
        """static int lcd_matches(U banks, U slot, U y, U uv) {
    volatile U *lcd = (volatile U *)LCD_BASE;
    return lcd[0x204/4] == LCD_SIZE_720 && lcd[0x260/4] == banks &&
           lcd[0x210/4+slot] == y && lcd[0x220/4+slot] == uv;
}
static int preview_active(""",
    )
    return t


def reserve_controller(t):
    t = replace(
        t, '#define RAW_LIMIT 23u', '#define RAW_LIMIT (23u-EXTRA_BANKS)\n#define SENSOR_SLOTS (RAW_COUNT-EXTRA_BANKS)'
    )
    t = replace(t, 'if (!allow_slot0 && k == 0u)', 'if (k>=SENSOR_SLOTS || (!allow_slot0 && k == 0u))')
    t = replace(t, 'if (slot >= RAW_COUNT || s->raw[slot]', 'if (slot >= SENSOR_SLOTS || s->raw[slot]')
    i = t.index('static int can_finish_yc(')
    j = t.index('static Command issue(', i)
    return (
        t[:i]
        + """static int can_finish_yc(const Control *s) {
    return jq_headroom(&s->q, s->m - s->j);
}

"""
        + t[j:]
    )


def preview_leases(t):
    # The IPU still reads a Y/C slot after its JPEG reader has finished.
    # Keep it out of the writer's free list, leaving SD and JPEG runnable.
    t = replace(
        t, 'static Command issue(Control *s, u64 now)', 'static Command issue(Control *s, u64 now, u32 reading)'
    )
    t = replace(
        t,
        'if (s->yc_state[y] == YSLOT_FREE && !s->yc[y])',
        'if (y != reading && s->yc_state[y] == YSLOT_FREE && !s->yc[y])',
    )
    t = replace(t, 'if (y_free >= yc_lim) { fail(s, E_LEASE); return idle; }', 'if (y_free >= yc_lim) return idle;')
    return t


def capture_priority(t):
    # pump_ctl and preview promotion serialize on ctl_lock. Cancel an
    # unsubmitted preview before publishing the replacement writer.
    t = replace(
        t,
        'Command c = issue(&s->ctl, now);',
        """U reading = LOAD(s->view_busy) ? LOAD(s->view_slot) : YC_COUNT;
        Command c = issue(&s->ctl, now, reading);
        if (c.type==START_M && s->view.pending && (s->view.pending&255u)==c.addr)
            s->view.pending=0;""",
    )
    t = replace(
        t,
        'if (mok && !LOAD(s->returned)) view_kick_yc(s, cm.addr, cm.gen);',
        """if (mok && !LOAD(s->returned)) {
                U backlog = LOAD(s->ctl.a) - s->ctl.r;
                if (backlog < 8u || !(s->ctl.m & (backlog < 14u ? 1u : 3u)))
                    view_kick_yc(s, cm.addr, cm.gen);
            }""",
    )
    return t


def reserve_storage(t):
    # The last four leases are never submitted to the sensor. Keep them
    # through handoff and recovery until the SD consumer has joined.
    t = replace(
        t,
        '    /* Optional 2-unit Pool 16',
        """    _Static_assert(BURST_LIMIT <= JPEG_TICKETS, "ticket count");
    for (U k=0; k<EXTRA_BANKS; ++k) {
        U i=SENSOR_SLOTS+k, h=s->raw_pool_h[i], p=s->raw_pool_bk[i];
        if (!raw_layout(h) || word(h,0x34)!=p || s->twof.frames[i].submitted) {
            s->quarantine=1; return 0;
        }
        s->ctl.q.bank[k]=(p+511u)&~511u;
    }
    s->ctl.q.span=JPEG_CAPACITY;
    /* Optional 2-unit Pool 16""",
    )
    t = replace(
        t,
        'static int owns_window(struct state *s,U dst) {',
        """static int owns_window(struct state *s,U dst) {
    if (dst & 511u) return 0;
    if (dst < 0xc0000000u) {
        for (U k=0; k<EXTRA_BANKS; ++k) {
            U bank=s->ctl.q.bank[k];
            if (!bank || dst<bank || dst-bank>JPEG_BANK_BYTES-OUT_WINDOW) continue;
            U i=SENSOR_SLOTS+k, h=s->raw_pool_h[i], p=s->raw_pool_bk[i];
            return raw_layout(h) && word(h,0x34)==p && bank==((p+511u)&~511u) &&
                   !s->twof.frames[i].submitted && !s->ctl.raw[i];
        }
        return 0;
    }""",
    )
    t = replace(t, '        if (s->ctl.raw[i]) continue;', '        if (i>=SENSOR_SLOTS || s->ctl.raw[i]) continue;')
    t = replace(
        t,
        '        if (k<f->queued || k<=f->active_index',
        '        if (k>=SENSOR_SLOTS || k<f->queued || k<=f->active_index',
    )
    t = replace(
        t,
        'static void release_raw_ring(struct state *s) {',
        'static void release_raw_ring(struct state *s, int keep_jpeg) {',
    )
    t = replace(
        t,
        '        U h = s->raw_pool_h[i];\n        if (h) {',
        '        if (keep_jpeg && i>=SENSOR_SLOTS) continue;\n        U h = s->raw_pool_h[i];\n        if (h) {',
    )
    t = replace(
        t,
        '            if (s->log.proof.g0_ok) release_raw_ring(s);',
        '            if (s->log.proof.g0_ok) release_raw_ring(s,1);',
    )
    check(t.count('release_raw_ring(s);') == 2, 'RAW teardown changed')
    t = t.replace('release_raw_ring(s);', 'release_raw_ring(s,0);')
    t = replace(
        t, 'q->span!=OUT_BYTES || q->span!=s->parts[0].span', 'q->span!=JPEG_CAPACITY || OUT_BYTES!=s->parts[0].span'
    )
    t = replace(t, 'L->queue[1] = s->ctl.q.base[1];', 'L->queue[1] = s->ctl.q.bank_frames;')
    return t


def direct_create(t):
    # C 1.20 maps 0x101 to create-new. The path lookup rejects a collision
    # with 0x80000002 before a file descriptor is returned (verify_full).
    check('int32_t fd = OPEN(path, 0x101u, 0u);' in t, 'Missing create-new open')
    t = replace(
        t,
        '    fmt_stream_jpg(jpath, batch_idx, i);',
        '    U probe=ticks32();\n    fmt_stream_jpg(jpath, batch_idx, i);',
    )
    t = replace(
        t,
        '    int ok = write_direct_file(s, jpath, dst, n, 0, &o_t, &w_t, &c_t, &rc);',
        """    probe=ticks32()-probe;
    int ok = write_direct_file(s, jpath, dst, n, 0, &o_t, &w_t, &c_t, &rc);
    U *t=(U *)(void *)(s->view.tone+0x300)+4*seq;
    t[0]=probe; t[1]=o_t; t[2]=w_t; t[3]=c_t;""",
    )
    return t


def deeper_c30(t):
    # The primary JPEG task owns successive output windows during capture.
    # The unused suffix of its previous window is already invalidated.
    # Never infer overlap across wrap, secondary copies or OEM handoff.
    t = replace(
        t,
        'static U guard(B *base, U cap, U span, U check) {',
        """__attribute__((used,noinline))
static U prepared_prefix(U seq, U pos, U prev, U bytes) {
    U span = seq==1u ? 7340032u : 3u*OUT_UNIT-65536u;
    if (!seq || !prev || bytes<600u || bytes>OUT_MAX ||
        (pos&511u) || (prev&511u) || pos<=prev ||
        pos-prev!=((bytes+511u)&~511u) || pos-prev>=span) return 0;
    return span-(pos-prev);
}
static U guard(B *base, U cap, U span, U check) {""",
    )
    t = replace(
        t,
        """    cache_op(dst, max_bytes, 1);
    guard(dst, max_bytes, span, 0u);""",
        """    U prefix=0;
    if (seq && seq<BURST_LIMIT && !LOAD(s->stream_stop_g0) && !LOAD(s->returned) &&
        !s->ctl.jpg2_mode && !s->ctl.j2_done_cnt) {
        const Ticket *prev=&s->sealed[seq-1u];
        prefix=prepared_prefix(seq,pos,prev->addr,prev->length);
    }
    cache_op(dst+prefix, max_bytes-prefix, 1);
    guard(dst, max_bytes, span, 0u);""",
    )
    # Keep an independent free-slot test at launch. Each recycled sensor
    # handle must have passed both DMA END and M_RETIRED, including A_copy.
    return replace(
        t,
        'Hardware-grounded backpressure: let Pool 0 (23 RAW slots)',
        'Hardware-grounded backpressure: let Pool 0 (25 RAW slots)',
    )


def handoff30(t):
    # Stop foreground dispatch at the final edge. A job selected just
    # before that edge must be returned to READY, not consumed twice or
    # submitted when the OEM display is already taking Q0 back.
    t = replace(
        t,
        '            if (!LOAD(s->returned) && LOAD(s->off_done) && *ADDR_EVF_Q0) {',
        '            if (!LOAD(s->returned) && LOAD(s->stream_stop_g0)) {',
    )
    t = replace(
        t,
        '    U free=0u;\n    if (*ADDR_EVF_Q0 || *ADDR_HW_BUSY0',
        '    U free=0u;\n    if (LOAD(s->stream_stop_g0)) return -1;\n    if (*ADDR_EVF_Q0 || *ADDR_HW_BUSY0',
    )
    t = replace(
        t,
        '        s->log.err_detail=0x47010000u|i;',
        '        if (LOAD(s->stream_stop_g0)) return -1;\n        s->log.err_detail=0x47010000u|i;',
    )
    t = replace(
        t,
        '            int mok = run_mipu_job(s, &cm);',
        """            int mok = run_mipu_job(s, &cm);
            if (mok < 0) {
                spin_lock(&s->ctl_lock);
                defer_unsubmitted(&s->ctl, &cm);
                unlock(&s->ctl_lock);
                continue;
            }""",
    )
    return replace(
        t, 'if (mok && !LOAD(s->returned)) {', 'if (mok && !LOAD(s->returned) && !LOAD(s->stream_stop_g0)) {'
    )


def adapt(t, profile):
    t = direct_create(capture_priority(t))
    if profile == 'C20':
        t = reserve_storage(t)
    i = t.index('__attribute__((used,noinline)) void view_worker(')
    j = t.index('__attribute__', i + 1)
    t = t[:i] + t[j:]
    t = replace(
        t,
        '            if (LOAD(s->view_busy) && LOAD(s->view_slot) == cm.addr) {',
        '            if (LOAD(s->view_busy) && view_reuse_busy(s, cm.addr)) {',
    )
    lines, limit, tag = PROFILES[profile]
    t = replace(t, '#define BUILD           0x26123097u', f'#define BUILD           {tag:#x}u')
    t = replace(
        t,
        '#define DEFAULT_MAX_FRAMES BURST_LIMIT',
        f'#define DEFAULT_MAX_FRAMES {limit}u\n_Static_assert(Q20 == {lines}u, "period");',
    )
    t = replace(
        t, 's->max_frames && s->max_frames < BURST_LIMIT ? s->max_frames : BURST_LIMIT', 'limited_frames(s->max_frames)'
    )
    t = replace(
        t, '    volatile U ipu_csc_mode, border_mode;', '    volatile U ipu_csc_mode, border_mode, oldest_first;'
    )
    t = replace(t, 'static int burst_allocate(', '#include "boost_policy.h"\nstatic int burst_allocate(')
    t = replace(
        t,
        '    U ticket = 1u;\n    if (!__atomic_compare_exchange_n(&s->ticket, &ticket, 2u,',
        """    U drive = word(0xc2525574u, 0);
    if (drive && !(drive == 1 && word(0xc2525578u, 0) == 2)) return;
    if (word(0xc2525dbcu, 0) != 1 || word(0xc25018f0u, 0) || word(0xc2501620u, 0) ||
        (word(0xc2501708u, 0) & 255u) != 3u) return;
    if (!s->shutter_mode && !(word(SW, 0) & 0x80000000u)) return;
    U ticket = 1u;
    if (!__atomic_compare_exchange_n(&s->ticket, &ticket, 2u,""",
    )
    t = replace(
        t,
        '    view_disarm(s);\n    for (unsigned i',
        '    view_disarm(s);\n    if (LOAD(s->unsafe_engine)) return;\n    for (unsigned i',
    )
    t = replace(
        t,
        '    view_disarm(s);\n    shrink_yc_ring_for_handoff(s);',
        '    view_disarm(s);\n    if (LOAD(s->unsafe_engine)) return 0;\n    shrink_yc_ring_for_handoff(s);',
    )
    # Keep the tested finder handoff, including the menu/playback fence.
    hook = '__attribute__((used,noinline)) U hook_evf_update('
    t = replace(
        t,
        hook,
        '#define DUAL_BURST\nstatic int in_live_view(void);\n#define photo_view in_live_view\n'
        '#include "finder.h"\n' + hook,
    )
    t = replace(
        t,
        '    U ret=EVF_UPDATE(ctx_idx,evf_state);',
        '    if (observe && LOAD(s->evf_reinit_frames)==LV_REQUEST) lv_update(s,evf_state);\n'
        '    U ret=EVF_UPDATE(ctx_idx,evf_state);',
    )
    t = replace(
        t,
        '    STORE(s->evf_reinit_frames,0u);\n    U *bridge=',
        '    lv_finish(s);\n    STORE(s->evf_reinit_frames,0u);\n    U *bridge=',
    )
    t = replace(
        t,
        '        s->early_evf=s->evf_valid=',
        '        s->hook_d_rebuilt=s->hook_d_recfg_done=s->hook_d_recfg_ret=s->hook_d_recfg_wait=s->evf_peak=0u;\n'
        '        s->early_evf=s->evf_valid=',
    )
    t = replace(
        t,
        'return !in_live_view() && !*ADDR_EVF_Q0 && !*ADDR_HW_BUSY0;',
        'return octet(0xc181f6fcu)==4 && octet(0xc18a6300u)==1 && !*ADDR_EVF_Q0 && !*ADDR_HW_BUSY0;',
    )
    prefer = 's->ctl.prefer_latest = (s->ctl.mode == FAST) ? 1u : 0u;'
    check(t.count(prefer) == 3, 'Unexpected dispatch points')
    t = t.replace(prefer, 's->ctl.prefer_latest = s->ctl.mode == FAST && !s->oldest_first;')
    i = t.index(
        '            if (!LOAD(s->returned) && LOAD(s->off_done) && *ADDR_EVF_Q0) {', t.index('        if (take_m) {')
    )
    j = t.index('            if (LOAD(s->view_busy)', i)
    k = t.index('            int mok = run_mipu_job', j)
    t = (
        t[:i]
        + t[j:k]
        + """            if (LOAD(s->pipe_abort)) break;
            if (!LOAD(s->returned) && LOAD(s->off_done) && *ADDR_EVF_Q0) {
                spin_lock(&s->ctl_lock);
                defer_unsubmitted(&s->ctl, &cm);
                unlock(&s->ctl_lock);
                continue;
            }
"""
        + t[k:]
    )
    if profile == 'C30':
        t = handoff30(deeper_c30(t))
    # Reserve a fresh directory before arming. Do not reuse a directory
    # with holes or trust an unsuccessful mkdir. Preserve JPEG indices.
    i = t.index('    char logp[32];', t.index('static int find_free_batch_slot_from'))
    j = t.index('        *out_idx = b;', i)
    t = (
        t[:i]
        + """    char path[32];
    for (unsigned b = start; b < 1000; b++) {
        fmt_batch_log_point(path, b, 0);
        int32_t fd = OPEN(path, 0, 0);
        if (fd >= 0) { if (CLOSE(fd)) return 0; continue; }
        if ((U)fd != FILE_MISSING) return 0;
        fmt_batch_dir(path, b);
        if (MKDIR(path, 0)) continue;
"""
        + t[j:]
    )
    for spaces in (16, 8):
        pad = ' ' * spaces
        code = pad + 'char bdir[32];\n' + pad + 'fmt_batch_dir(bdir, batch_idx);\n' + pad + '(void)MKDIR(bdir, 0u);'
        t = replace(t, code, '')
    i = t.index('    if (!LOAD(s->pre_batch_ok)) {', t.index('else if (s->status == ST_SAVED) set_phase'))
    j = t.index('    STORE(s->wake, 0u);', i)
    t = t[:i] + t[j:]
    i = t.index('                unsigned pbi = 0u;')
    j = t.index('                view_arm(s,', i)
    t = t[:i] + t[j:]
    t = replace(
        t,
        '            s->active_ptr = active_slot;',
        """            if (!LOAD(s->pre_batch_ok)) {
                unsigned slot;
                if (!find_free_batch_slot_from(LOAD(s->batch_hint), &slot)) {
                    s->status = ST_IO;
                    unlock(&s->u_lock);
                    return;
                }
                STORE(s->pre_batch_idx, slot);
                STORE(s->batch_hint, slot+1);
                STORE(s->pre_batch_ok, 1);
            }
            s->active_ptr = active_slot;""",
    )
    return t + '\n#define BOOST97\n#include "dual_choice.h"\n'


def prepare(repo, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'Z30BOOST-LICENSE.txt').write_text(source(repo, 'LICENSE'), encoding='utf-8')
    for name, (period, _, _) in PROFILES.items():
        for path in (*HEADERS, 'patch.c'):
            text = source(repo, 'c20/' + path)
            if path == 'jpeg_fifo.h' and name == 'C20':
                text = (
                    text[: text.index('typedef struct {\n    uint32_t base[2]')] + '#include "jpeg_reserve.h"\n#endif\n'
                )
            elif path == 'jpeg_fifo.h':
                # C30 has one contiguous allocation. An armed pre-release
                # reserves less than a standalone burst to leave OEM space.
                text = replace(
                    text, 'if (OUT_BYTES - q->used < pad + OUT_WINDOW)', 'if (q->span - q->used < pad + OUT_WINDOW)'
                )
                text = replace(text, 'if (OUT_BYTES - q->used < pad + need)', 'if (q->span - q->used < pad + need)')
                assert text.count('if (p == OUT_BYTES)') == 2
                text = text.replace('if (p == OUT_BYTES)', 'if (p == q->span)')
            elif path == 'stream/controller.h':
                text = replace(text, '#define Q20 7348u', f'#define Q20 {period}u')
                # The 32-bit product wraps at about 30 s. Split before multiplying.
                text = replace(
                    text,
                    '(edge * Q20 * 980u + 1u) / 3u',
                    '(u64)(edge / 3u) * (Q20 * 980u) + (edge % 3u * Q20 * 980u + 1u) / 3u',
                )
                if name == 'C20':
                    text = reserve_controller(text)
                else:
                    text = replace(text, '#define RAW_LIMIT 23u', '#define RAW_LIMIT RAW_COUNT')
                    text = replace(
                        text, ': (s->stop && ready_cnt >= 1u);', ': (s->mode == BARRIER && s->stop && ready_cnt >= 1u);'
                    )
                text = preview_leases(text)
            elif path == 'preview/frame.h':
                text = replace(text, 'B tone[4096];', 'B tone[4096-28]; U pending, borrowed[6];')
            elif path == 'preview/bridge.h':
                text = adapt_preview(text)
                bar = 'static void view_draw_runway_bar(struct state *s, U y_addr, U uv_addr, U yp, U uvp) {'
                text = replace(
                    text,
                    bar,
                    '#include "pre_counter.h"\n'
                    + bar
                    + '\n    if (s->pre.keep) { pre_draw(s,y_addr,uv_addr,yp,uvp); return; }',
                )
                text = replace(
                    text, 'U bmode = LOAD(s->border_mode);', 'U bmode = s->pre.keep ? 2u : LOAD(s->border_mode);'
                )
                if name == 'C20':
                    text = replace(text, 'OUT_BYTES - OUT_WINDOW', 'JPEG_CAPACITY - OUT_WINDOW')
            elif path == 'patch.c':
                from pre_core import adapt as add_pre_capture

                text = add_pre_capture(adapt(text, name))
            elif path == 'phase_witness.h':
                text = replace(text, 'f->active_index!=i', 'physical(s,f->active_index)!=i')
            dst = folder / name / path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text, encoding='utf-8', newline='\n')
        compile_arm(folder / name, name)
