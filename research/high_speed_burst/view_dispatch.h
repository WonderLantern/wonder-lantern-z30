/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* One active IPU source and one replaceable pending preview. Only the
 * MIPU task queues previews or overwrites YC. Keep ctl_lock out of the
 * IPU, vsync, task post and sleep paths. JPEG is a concurrent reader. */
__attribute__((used,noinline)) static void view_kick_yc(struct state *s, U slot, U gen) {
    if (!preview_active(s) || !s->view.pixels || s->view.timeout >= 3u ||
        !LOAD(s->entered_view) || slot >= RING_SLOTS || gen >= BURST_LIMIT ||
        !s->yc_ring[slot]) return;
    spin_lock(&s->ctl_lock);
    if (LOAD(s->view_busy)) {
        s->view.pending = ((gen + 1u) << 8) | slot;
        unlock(&s->ctl_lock);
        return;
    }
    STORE(s->view_slot, slot);
    STORE(s->view_gen, gen);
    STORE(s->view_busy, 1u);
    unlock(&s->ctl_lock);
    if (TASK_POST(s->task_view, 1u)) STORE(s->view_busy, 0u);
}

/* If JPEG returned a pending slot early, prefer the new capture over
 * stalling. A pending preview never grants permission to reuse an active
 * IPU source. The worker promotes pending to active under the same lock. */
__attribute__((used,noinline)) static U view_reuse_busy(struct state *s, U slot) {
    spin_lock(&s->ctl_lock);
    if (s->view.pending && (s->view.pending & 255u) == slot) s->view.pending = 0;
    U busy = LOAD(s->view_busy) && LOAD(s->view_slot) == slot;
    unlock(&s->ctl_lock);
    return busy;
}

__attribute__((used,noinline)) void view_worker(struct state *s, U event) {
    (void)event;
    if (!s || !LOAD(s->view_busy)) return;
    for (;;) {
        U slot = LOAD(s->view_slot), gen = LOAD(s->view_gen);
        if (slot < RING_SLOTS && gen < BURST_LIMIT && preview_active(s)) {
            U h = s->yc_ring[slot];
            if (h) (void)view_sample_yc(s, h, gen+1u, s->log.proof.edge[gen]);
        }
        spin_lock(&s->ctl_lock);
        U next = s->view.pending;
        s->view.pending = 0;
        if (!next || !preview_active(s) || LOAD(s->stream_capture_done)) {
            STORE(s->view_busy, 0u);
            unlock(&s->ctl_lock);
            break;
        }
        STORE(s->view_slot, next & 255u);
        STORE(s->view_gen, (next >> 8) - 1u);
        unlock(&s->ctl_lock);
    }
}
