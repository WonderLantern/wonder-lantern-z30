/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
_Static_assert(BURST_LIMIT == 104 && RAW_COUNT == 25 && YC_COUNT == 4, "v97 controller");
_Static_assert(offsetof(struct state, ticket) == 108428, "capture ABI");

__attribute__((noinline, used)) U limited_frames(U requested) {
    return requested && requested < DEFAULT_MAX_FRAMES ? requested : DEFAULT_MAX_FRAMES;
}

/* The enqueued M command has not been submitted yet. Restore the exact
 * generation (latest-first can make slot, generation and sequence differ). */
__attribute__((used,noinline)) void defer_unsubmitted(Control *s, const Command *c) {
    U r = c->slot, y = c->addr, g = c->gen;
    if (s->error || s->mode > BARRIER || !(s->active & START_M) || c->type != START_M ||
        r >= RAW_COUNT || y >= YC_COUNT || g >= s->a || c->seq != s->m ||
        s->raw_state[r] != RSLOT_MIPU || s->raw[r] != g+1 || s->raw_gen[r] != g ||
        s->yc_state[y] != YSLOT_MIPU || s->yc[y] != g+1 || s->yc_gen[y] != g) {
        fail(s, E_LEASE);
        return;
    }
    s->raw_state[r] = RSLOT_READY;
    s->yc_state[y] = YSLOT_FREE;
    s->yc[y] = 0;
    s->active &= ~START_M;
    s->mode = BARRIER;
}

__attribute__((used,noinline)) void preview_unconfirmed(struct state *s) {
    STORE(s->unsafe_engine, 1u);
    STORE(s->pipe_abort, 1u);
}

#define FIELD(name) offsetof(struct state, name)
__attribute__((used)) const U lab_layout[] = {
    offsetof(Control,a), offsetof(Control,raw), offsetof(Control,yc),
    FIELD(unsafe_engine), FIELD(pipe_abort), sizeof(Control), sizeof(Command), sizeof(C3BLog),
    FIELD(entered_main), FIELD(entered_sd), FIELD(ticket), FIELD(log), FIELD(native), FIELD(witness),
    offsetof(struct twof_ctrl, queued), FIELD(stream_capture_done), FIELD(view_busy), FIELD(view),
    FIELD(new_photo), FIELD(entered_jpg2), FIELD(border_mode), FIELD(oldest_first),
    FIELD(evf_valid), FIELD(evf_reinit_frames), FIELD(priv_submit_used), FIELD(log.proof),
    FIELD(ipu_done), FIELD(twof.armed), FIELD(twof.a_candidate), FIELD(ctl.lff_picks),
    FIELD(ctl.gen_slot), FIELD(ctl.raw_state), FIELD(ctl.raw_gen), FIELD(ctl.maxraw),
    FIELD(ctl.yc_state), FIELD(ctl.yc_gen), FIELD(evf_peak), FIELD(hook_d_rebuilt),
    FIELD(ctl.prefer_latest), FIELD(ctl.jpg2_addr), FIELD(log.crc), FIELD(log.proof.edge),
    FIELD(cmd_m), FIELD(cmd_j), FIELD(cmd_sd), FIELD(cmd_j2), FIELD(cmd_tail), FIELD(ctl)
};
#undef FIELD
