/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Judge every measurement once in the AF task and publish it. No GUI, lens or shutter calls.
 * The addresses are explained in docs/mf-rangefinder.md and docs/mf-window.md. */
#include "source.h"
#define W(a) (*(vu *)(uintptr_t)(a))
#define H(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define B(a) (*(volatile uint8_t *)(uintptr_t)(a))
#define FENCE() __asm__ volatile("dmb ish" ::: "memory")
#define M 0xC21A23C0u
#define CTX 0xC2192380u
#define CLOCK 0xC18EB098u
#define NO_DEFOCUS 0x7FFFFFFFu
enum { MAX_AGE = 85, LIMIT = 9400, NO_GRADE = 3 };

static u32 cell_now(void) { return H(M + 0x7E) | ((u32)H(M + 0x80) << 16); }

/* Photo live view, MF, lens without contacts, no menu over the picture. */
static u32 mf_view(void) {
    return !B(0xC237C7F9) && !H(0xC2502438) && !B(0xC18292AC) && B(0xC181F6FC) - 1u <= 1 &&
           !W(0xC2016904) && !W(0xC20168F8);
}

/* What this cycle says alone: never MF_CONFIRMED. */
static u32 judge(const struct mf_cycle *c) {
    const struct mf_stage *s = &c->stage;
    if (!c->usable || !c->gen || (c->gen & 1) || c->now - c->ms > MAX_AGE ||
        s->gen != c->gen || s->frame != c->frame || s->rc || !s->applied || s->decision_rc ||
        !c->point_ok || c->main_xy != c->cell || c->point_xy != c->cell ||
        (c->cell & 65535) >= 25 || (c->cell >> 16) >= 11 ||
        c->grade > 2 || c->point_kind > 2 || s->grade != c->grade || c->defocus == NO_DEFOCUS ||
        c->point_defocus != c->defocus || s->residual != c->defocus || s->compared != c->defocus)
        return MF_INVALID;
    if (c->grade > 1 || c->point_kind > 1 || s->condition != 1) return MF_WEAK;
    if (c->defocus + LIMIT > 2 * LIMIT) return s->verdict == 2 ? MF_OUT : MF_WEAK;
    return s->applied == 2 && s->verdict == 1 && s->native == 1 ? MF_PENDING : MF_WEAK;
}

/* old is the previously published sample, replaced by the judgement of c. */
__attribute__((used, noinline))
u32 mf_evaluate(struct mf_sample *old, const struct mf_cycle *c) {
    u32 seq = c->gen >> 1, status = judge(c);
    if (status == MF_PENDING && old->xy == c->cell && c->ms - old->ms <= MAX_AGE) {
        /* The next cycle confirms. The same cycle judged again changes nothing. */
        if (old->seq + 1 == seq && (old->status == MF_PENDING || old->status == MF_CONFIRMED)) status = MF_CONFIRMED;
        if (old->seq == seq && old->status == MF_CONFIRMED) status = MF_CONFIRMED;
    }
    old->seq = seq;
    old->ms = c->ms;
    old->xy = c->cell;
    old->defocus = status ? (int32_t)c->defocus : 0;
    old->grade = status ? c->grade : NO_GRADE;
    old->status = status;
    return status;
}

/* AF task, from the stage 12 hook while stage_seq is odd. */
__attribute__((section(".text.entry"), used))
void mf_publish(struct mf_source *s) {
    struct mf_cycle c;
    u32 index = H(M + 0x60), bank = W(M + 0x64);
    c.gen = s->generation;
    c.now = W(CLOCK);
    c.ms = s->ms;
    c.frame = s->frame;
    c.defocus = s->defocus;
    c.grade = s->grade;
    c.cell = cell_now();
    c.main_xy = W(M + 0x50);
    c.point_ok = bank <= 1 && index < (bank ? 50u : 25u);
    c.point_xy = c.point_defocus = c.point_kind = 0;
    if (c.point_ok) {
        u32 a = (bank ? 0xC21B7354u : 0xC21B7674u) + 16 * index;
        c.point_xy = W(a);
        c.point_defocus = W(a + 4);
        c.point_kind = W(a + 8);
    }
    c.stage = s->stage;
    c.usable = mf_view() && !W(CTX + 0xC) && !W(CTX + 0x38) && W(CTX + 0x2B8) == c.frame &&
               W(M + 0x54) == c.defocus && W(M) == c.grade;
    mf_evaluate(&s->latest, &c);
}

/* Any task. MF_BUSY cannot last: a sample older than MAX_AGE is invalid. */
__attribute__((used, noinline))
u32 mf_read(const struct mf_source *s, struct mf_sample *out) {
    const volatile struct mf_source *v = s;
    u32 gen = v->generation, stage = v->stage_seq;
    FENCE();
    out->seq = v->latest.seq;
    out->ms = v->latest.ms;
    out->xy = v->latest.xy;
    out->defocus = v->latest.defocus;
    out->grade = v->latest.grade;
    out->status = v->latest.status;
    FENCE();
    u32 busy = ((gen | stage) & 1) || gen != v->generation || stage != v->stage_seq || out->seq != gen >> 1;
    u32 dead = !out->seq || W(CLOCK) - out->ms > MAX_AGE || out->xy != cell_now() || !mf_view();
    if (dead || busy) {
        out->status = dead ? MF_INVALID : MF_BUSY;
        out->defocus = 0;
        out->grade = NO_GRADE;
    }
    return out->status;
}
