# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Adapt the pinned C20/C30 source. Preserve OEM physical counters across ring wrap."""

from compile_core import replace


def adapt(t):
    def edit(old, new):
        nonlocal t
        t = replace(t, old, new)

    edit('struct state {', '#include "pre_capture.h"\nstruct state {')
    # Retain a private bounded FIFO, leaving a contiguous allocation for
    # the single OEM photo. No DMA bank changes owners during the shot.
    edit('int ok=get_part(&x[0],OUT_UNITS);', 'int ok=get_part(&x[0],s->pre.keep ? PRE_FIFO_UNITS(&s->pre):OUT_UNITS);')
    edit(
        'if(ok==1 && !jq_init(&s->ctl.q,x[0].base,0u))ok=-1;',
        """if (ok==1 && s->pre.keep) {
        s->ctl.q.base[0]=x[0].base;
        s->ctl.q.span=x[0].span;
    } else if(ok==1 && !jq_init(&s->ctl.q,x[0].base,0u))ok=-1;""",
    )
    if 's->ctl.q.span=JPEG_CAPACITY;' in t:
        edit('s->ctl.q.span=JPEG_CAPACITY;', 'if (!s->pre.keep) s->ctl.q.span=JPEG_CAPACITY;')
        guard = 'q->span!=JPEG_CAPACITY || OUT_BYTES!=s->parts[0].span'
    else:
        guard = 'q->span!=OUT_BYTES || q->span!=s->parts[0].span'
    edit(
        guard,
        '(s->pre.keep ? (q->span!=PRE_FIFO_UNITS(&s->pre)*OUT_UNIT || q->span!=s->parts[0].span) : (' + guard + '))',
    )
    edit('s->log.jpg_units = OUT_UNITS;', 's->log.jpg_units = s->pre.keep ? PRE_FIFO_UNITS(&s->pre):OUT_UNITS;')
    edit(
        '    volatile U j2_last_rc;', '    volatile U j2_last_rc;\n    struct fast_pre pre __attribute__((aligned(8)));'
    )
    edit('#include "boost_policy.h"', '#include "boost_policy.h"\n#include "pre_ring.h"\n#include "pre_settings.h"')
    edit(
        '    if (!s->shutter_mode && !(word(SW, 0) & 0x80000000u)) return;',
        """    if (!s->shutter_mode && !(word(SW, 0) & 0x80000000u) &&
        LOAD(s->pre.stage)!=PRE_REQUEST) return;""",
    )
    edit(
        '    s->status = ST_CAPTURING;',
        """    if (s->pre.keep) STORE(s->pre.stage,PRE_RUNNING);
    s->status = ST_CAPTURING;""",
    )
    edit(
        '    s->twof.image_a = image;',
        """    if (s->pre.keep) {
        STORE(s->pre.starter_meta,meta);
        STORE(s->pre.starter_image,image);
    }
    s->twof.image_a = image;""",
    )
    edit(
        '        s->session = 0u; s->next_gen',
        """        memset(&s->pre,0,sizeof(s->pre));
        s->session = 0u; s->next_gen""",
    )
    # Permanent taps also observe the single native follow-up. Accept
    # exactly one ALLOC after the SDK request, reject any further image.
    edit(
        '        if (k==ALLOC) STORE(s->new_photo,1u);',
        """        if (k==ALLOC) {
            U empty=0;
            if (LOAD(s->pre.stage)==PRE_STOCK && LOAD(s->pre.stock_intent) &&
                ram(r[4],0x3a8u) && !(r[4]&3u) &&
                __atomic_compare_exchange_n(&s->pre.stock_image,&empty,r[4],0,
                    __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) return;
            STORE(s->new_photo,1u);
        }""",
    )
    edit(
        '        if (img_obj!=(B *)(uintptr_t)s->twof.image_a || p!=ADDR_P) {',
        """        if (LOAD(s->pre.stage)==PRE_STOCK && LOAD(s->pre.stock_intent) &&
            img_obj && (U)img_obj==LOAD(s->pre.stock_image))
            return *(volatile U *)(p+0x374u);
        if (img_obj!=(B *)(uintptr_t)s->twof.image_a || p!=ADDR_P) {""",
    )
    edit(
        '        if (k==WRITER && r[6]==s->twof.image_a',
        '        if (k==WRITER && !LOAD(s->writer_seen) && r[6]==s->twof.image_a',
    )
    edit(
        '            STORE(s->native.writer_rc,r[0]);',
        """            if (s->pre.keep && !LOAD(s->pre.exported)) STORE(s->pre.starter_image,0);
            STORE(s->native.writer_rc,r[0]);""",
    )
    edit(
        '    if (!release_foreground_core(s, allow_mid)) return 0;',
        """    if (!release_foreground_core(s, allow_mid)) return 0;
    if (!allow_mid && s->pre.keep && s->pre.triggered && !s->pre.cancel) {
        /* Protect A's cloned ISP template. Only OEM jobs may overlap. */
        for (U n=0;n<400 && !LOAD(s->oem_m_done);n++) SLEEP(2u);
        pre_stock_first(s);
    }""",
    )
    edit(
        'static int give_camera_back_core(struct state *s, int allow_mid) {',
        """static void pre_stock_first(struct state *s);
static int give_camera_back_core(struct state *s, int allow_mid) {""",
    )
    edit(
        '    if (read_phase(s) != RECORDING) return stock;',
        """    if (read_phase(s) != RECORDING || LOAD(s->pre.stage)==PRE_STOCK) return stock;""",
    )
    # Do not treat a recycled lease as the original raw A.
    edit('f->irq96_b30_cnt != i ||', 'f->irq96_b30_cnt != physical(s,i) ||')
    edit('&f->queued, i + 1u,', '&f->queued, physical(s,i) + 1u,')
    assert t.count('f->t_tg1 + phase(i);') == 2
    t = t.replace('f->t_tg1 + phase(i);', 'f->t_tg1 + phase(physical(s,i));')
    for op in ('>', '=='):
        a = t.index('static int burst_wait_frame(')
        b = t.index('static void burst_stream(', a)
        mid = t[a:b].replace(f'n {op} i + 1u', f'n {op} physical(s,i) + 1u')
        assert mid != t[a:b]
        t = t[:a] + mid + t[b:]
    edit('confirm_end(s,i-1u,previous->frame_end)', 'confirm_end(s,physical(s,i)-1u,previous->frame_end)')
    edit('provisional_edge(s,i,due,', 'provisional_edge(s,physical(s,i),due,')
    edit('witness_note_pre(s, i, edge,', 'witness_note_pre(s, physical(s,i), edge,')
    edit(
        'int adm_ok=admit_slot(&s->ctl,age,',
        """age-=phase(physical(s,i))-phase(i);
            int adm_ok=admit_slot(&s->ctl,age,""",
    )
    edit('if (adm_ok && !shutter_held(s)', 'if (adm_ok && !s->pre.keep && !shutter_held(s)')
    edit(
        'if (!shutter_held(s) || LOAD(s->ctl.stop)',
        """if (s->pre.keep) {
                spin_lock(&s->ctl_lock);
                int more=pre_boundary(s,word(SW,0));
                gen=s->ctl.a;
                unlock(&s->ctl_lock);
                if (!more) goto stop_burst;
            }
            if ((!s->pre.keep && !shutter_held(s)) || LOAD(s->ctl.stop)""",
    )
    edit('f->deadline_b = f->t_tg1 + phase(gen + 1u);', 'f->deadline_b = f->t_tg1 + phase(physical(s,gen) + 1u);')
    edit(
        'stop_burst:\n    /* No',
        """stop_burst:
    if (s->pre.keep) {
        spin_lock(&s->ctl_lock);
        if (!s->pre.triggered && LOAD(s->pre.fire)) s->pre.triggered=LOAD(s->pre.fire);
        if (!s->pre.triggered) s->pre.cancel=1;
        if (!s->ctl.stop) s->ctl.stop=1;
        STORE(s->pre.stage,PRE_DRAIN);
        unlock(&s->ctl_lock);
    }
    /* No""",
    )
    edit('f->queued==f->active_index+1u', 'f->queued==physical(s,f->active_index)+1u')
    edit(
        'observed< f->queued && f->irq96_b30_cnt==observed+1u',
        'physical(s,observed)<f->queued && f->irq96_b30_cnt==physical(s,observed)+1u',
    )
    edit(
        's->native.generation!=n || f->stop_deferred+1u!=n',
        's->native.generation!=physical(s,n) || f->stop_deferred+1u!=physical(s,n)',
    )
    edit(
        'f->queued!=n || LOAD(f->irq96_b30_cnt)!=n', 'f->queued!=physical(s,n) || LOAD(f->irq96_b30_cnt)!=physical(s,n)'
    )
    edit('confirm_end(s,n-1u,end)', 'confirm_end(s,physical(s,n)-1u,end)')
    edit(
        '    U64 now = (s->twof.t_tg1',
        """    if (s->pre.keep && !s->pre.exported) {
        if (s->ctl.mode==FAST && LOAD(s->stream_stop_g0)) s->ctl.mode=BARRIER;
        return;
    }
    U64 now = (s->twof.t_tg1""",
    )
    edit(
        '        Command cm = take_m ? s->cmd_m : (Command){0};',
        """        Command cm = take_m ? s->cmd_m : (Command){0};
        int preview = !take_m && pre_preview(s,&cm);
        U preview_edge=preview ? s->log.proof.edge[cm.gen]:0;""",
    )
    edit(
        '        if (take_m) {\n            if (LOAD(s->view_busy)',
        """        if (preview) {
            int ok=run_mipu_job(s,&cm);
            if (ok>0 && !LOAD(s->stream_stop_g0)) view_kick_yc(s,cm.addr,cm.gen);
            if (ok>0 && !pre_encode(s,&cm,preview_edge)) ok=0;
            spin_lock(&s->ctl_lock);
            if (!ok) {
                STORE(s->unsafe_engine,1u); STORE(s->pipe_abort,1u);
                s->status=ST_MIPU_ERR;
            }
            s->pre.pin=0;
            unlock(&s->ctl_lock);
            if (!ok) break;
            continue;
        }
        if (take_m) {
            if (LOAD(s->view_busy)""",
    )
    # No file reservation, JPEG queue, logs or progress files before SW2.
    marker = 'static void menu_action(struct state *s, U row, volatile U *active_slot);'
    edit(marker, '#include "pre_jpeg.h"\n' + marker)
    edit(
        '    fmt_stream_jpg(jpath, batch_idx, i);',
        """    if (s->pre.keep && (i>=RAW_COUNT || !s->pre.exported || !s->pre.file[i] || batch_idx>=1000u)) return 0;
    fmt_stream_jpg(jpath, batch_idx, s->pre.keep ? s->pre.file[i]-1u:i);""",
    )
    edit('            if (!LOAD(s->pre_batch_ok)) {', '            if (!LOAD(s->pre.row) && !LOAD(s->pre_batch_ok)) {')
    edit(
        '    if (LOAD(s->pre_batch_ok)) {',
        """    if (s->pre.keep) {
        batch_idx=1000u;
        have_slot=1;
    } else if (LOAD(s->pre_batch_ok)) {""",
    )
    edit(
        '    if (have_slot) {\n        STORE(s->batch_hint,',
        '    if (have_slot && !s->pre.keep) {\n        STORE(s->batch_hint,',
    )
    edit(
        '    if (!close_fd(s)) { *rc_out = 0xdead0010u;',
        """    if (s->pre.keep && (!s->pre.triggered || s->pre.cancel || s->batch>=1000u)) return 0;
    if (!close_fd(s)) { *rc_out = 0xdead0010u;""",
    )
    edit(
        'if (read_phase(s) == FROZEN && find_free_batch_slot(&batch_idx))',
        'if (!s->pre.keep && read_phase(s) == FROZEN && find_free_batch_slot(&batch_idx))',
    )
    edit(
        'if (!have_slot || s->fd>=0 || !export_c3b_log(s, batch_idx))',
        'if (!s->pre.keep && (!have_slot || s->fd>=0 || !export_c3b_log(s, batch_idx)))',
    )
    edit(
        '            spin_lock(&s->ctl_lock);\n            s->ctl.mode=SUSTAIN;',
        """            if (s->pre.keep && !pre_flush(s,&batch_idx)) {
                s->sd_fault=1u; s->status=ST_IO; STORE(s->pipe_abort,1u); break;
            }
            spin_lock(&s->ctl_lock);
            s->ctl.mode=SUSTAIN;""",
    )
    edit(
        '        __atomic_store_n(s->active_ptr, 0u, __ATOMIC_RELEASE);\n        set_phase(s, FROZEN);',
        """        if (s->pre.keep) STORE(s->pre.stage,PRE_DRAIN);
        __atomic_store_n(s->active_ptr, 0u, __ATOMIC_RELEASE);
        set_phase(s, FROZEN);""",
    )
    # Only the capture worker may reset the observer and publish a new
    # ticket. The owner finishes any outstanding mechanical shot first.
    edit(
        '    STORE(s->wake, 0u);\n    goto done;\ndone:',
        """    STORE(s->wake, 0u);
    if (s->pre.keep && LOAD(s->pre.stage)==PRE_DRAIN) pre_complete(s);
    goto done;
done:""",
    )
    edit(
        '__attribute__((used, noinline)) void c30_worker(struct state *s, U event) {',
        """#include "pre_complete.h"
__attribute__((used, noinline)) void c30_worker(struct state *s, U event) {""",
    )
    edit(
        '        if (active_slot) __atomic_store_n(active_slot, 0u, __ATOMIC_RELEASE);',
        """        STORE(s->pre.stage,PRE_OFF);
        if (active_slot) __atomic_store_n(active_slot, 0u, __ATOMIC_RELEASE);""",
    )
    # Do not steal an unrelated stock shot while waiting for a half press.
    edit(
        '    U drive = word(0xc2525574u, 0);',
        """    if (s->pre.keep && LOAD(s->pre.stage)!=PRE_REQUEST) return;
    U drive = word(0xc2525574u, 0);""",
    )
    edit(
        '    if (!s || (LOAD(s->test_flags) & TF_NO_UI_CONT)) return 0u;',
        """    if (!s || (LOAD(s->test_flags) & TF_NO_UI_CONT)) return 0u;
    if (s->pre.keep && LOAD(s->pre.stage)!=PRE_REQUEST && LOAD(s->pre.stage)!=PRE_RUNNING) return 0;""",
    )
    edit(
        '    U stg = LOAD(s->twof.stage);\n    if (stg == TWOF_ARMED)',
        """    U stg = LOAD(s->twof.stage);
    if (s->pre.keep && stg==TWOF_ARMED && LOAD(s->pre.stage)!=PRE_REQUEST) return stock;
    if (stg == TWOF_ARMED)""",
    )
    # The owned SW2 is suppressed. Its level must not stall the JPEG tail.
    a = t.index('static int stock_live(struct state *s)')
    b = t.index('static int give_camera_back(struct state *s)', a)
    t = t[:a] + t[a:b].replace('software_idle()', 'pre_idle(s)') + t[b:]
    return t
