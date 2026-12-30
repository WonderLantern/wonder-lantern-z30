/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Included by the private, pinned v89 translation unit after struct state. */
_Static_assert(BURST_LIMIT == 96 && RAW_LIMIT == 23, "v89 wire geometry");
_Static_assert((Q20 == 7348 && SHOT_LIMIT == 96) ||
               (Q20 == 4898 && SHOT_LIMIT == 46 && SHOT_LIMIT <= BURST_LIMIT),
               "Unsupported timing/queue pair");
_Static_assert(sizeof(struct state) == 151472, "layout mismatch");
_Static_assert(offsetof(struct state, ctl) == 110456, "bad controller offset");

__attribute__((noinline, used)) U limited_frames(U requested) {
    return requested && requested < SHOT_LIMIT ? requested : SHOT_LIMIT;
}

/* ctl_lock held. Only the main consumer can return an unsubmitted M command.
 * Keep its RAW generation intact and preserve any unrelated JPEG/SD work.
 * The normal BARRIER path waits for those consumers before switching to Q1. */
__attribute__((noinline, used)) void defer_unsubmitted(Control *s, const Command *c) {
    U i = s->m;
    if (s->error || s->mode > BARRIER || !(s->active & START_M) ||
        c->type != START_M || i >= s->visible || i != s->r ||
        c->gen != i || c->slot != i % RAW_COUNT || c->addr != yc_slot(s,i) ||
        s->raw[c->slot] != i + 1u || s->yc[c->addr] != i + 1u) {
        fail(s, E_LEASE);
        return;
    }
    s->yc[c->addr] = 0;
    s->active &= ~START_M;
    s->mode = BARRIER;
}

/* A timeout is not a DMA fence. Leave engine buffers quarantined until reboot.
 * This does not attempt to stop an in-flight IPU transfer. */
__attribute__((noinline, used)) void preview_unconfirmed(struct state *s) {
    STORE(s->unsafe_engine, 1u);
    STORE(s->pipe_abort, 1u);
}

__attribute__((used)) const U lab_layout[] = {
    offsetof(Control, a), offsetof(Control, raw), offsetof(Control, yc),
    offsetof(struct state, unsafe_engine), offsetof(struct state, pipe_abort),
    sizeof(Control), sizeof(Command), sizeof(((struct state *)0)->log),
    offsetof(struct state, entered_main), offsetof(struct state, entered_sd),
    offsetof(struct state, ticket), offsetof(struct state, log),
    offsetof(struct state, native), offsetof(struct state, witness),
    offsetof(struct twof_ctrl, queued), offsetof(struct state, stream_capture_done),
    offsetof(struct state, view_busy), offsetof(struct state, view),
};
