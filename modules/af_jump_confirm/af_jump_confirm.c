/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF jump confirm (docs/af-jump-confirm.md): in AF-C, one measurement that jumps far away does not
 * move the lens until the next one agrees.
 *
 * Runs in the AF task right after the stock check 0x101B2518, which decides whether a measurement
 * still belongs to the followed subject. Where stock answers no, the lens waits (the lock-on), so a
 * "no" for one cycle is all it takes to hold. This only turns a stock "yes" into "no" for one cycle
 * and answers "yes" in the cycle after it: stock had already agreed to both places, and without that
 * its lock-on, misled by the skipped measurement, could refuse them for up to a second. A "no" of stock's own is left
 * alone, as is the first search of a half-press (two agreeing measurements come first), except: when
 * three measurements in a row agree on another place, the lock-on ends early and the lens goes there.
 *
 * Position independent, no writable data: the state is the menu page's block. */
#include <stdint.h>
typedef uint32_t u32;
typedef int32_t s32;

#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define BYTE(a) (*(volatile uint8_t *)(uintptr_t)(a))
/* stock, no side effects: a defocus in 1/1000 of its unit -> lens steps * 256, with the lens's factors */
#define TO_STEPS ((u32 (*)(const s32 *factors, s32 defocus, s32 *steps))0x101D85EDu)

#define DECISION 0xC1885978u        /* pointers: [2] ctx + 4, [6] samples, newest first, [7] speed entry */
#define LENS_FACTORS (700u - 4u)
#define AF_MODE 0xC237C7F9u         /* 2 AF-C */
#define HALF_PRESS 0xC237F680u
#define VIEW_KIND 0xC18292ACu       /* 0 photo live view */
#define MS_CLOCK 0xC18EB098u
#define NONE 0x7FFFFFFF
enum { ON = 1, COMPARE = 2, GAP_MS = 250, BAND_DEFOCUS = 130, BAND_MIN = 4, STEADY = 2, AGREE = 3, DECIDED = 255 };
enum { ACCEPTED = 1, HELD = 2, CONFIRMED = 3, RETURNED = 4, PASSED = 5, THIRD = 6, STOCK_WAITS = 7,
       RELEASED = 8, LEFT = 9 };

struct state {                      /* features/photo/af_jump_confirm_ui.py */
    u32 mode, fd, unused;
    u32 tick, steady, waiting;
    s32 place, pending;             /* the accepted lens position, and the one to confirm */
    u32 verdict; s32 position, band;     /* of this cycle, for the AF log */
    u32 held, confirmed, returned, passed;
    u32 agree; s32 other;           /* while stock waits: how many agree, and where */
    u32 released, left;
    u32 edge;                       /* SW0 can change twice between AF decisions */
};
_Static_assert(sizeof(struct state) == 80, "features/photo/af_jump_confirm_ui.py STATE_BYTES");

static void reset_tracking(struct state *s)
{
    s->steady = s->waiting = s->agree = 0;
    s->place = s->pending = s->other = 0;
}

static int ram(u32 a) { return !(a & 3u) && a >= 0x80000000u && a < 0xE0000000u; }
static u32 apart(s32 a, s32 b) { return a > b ? (u32)a - (u32)b : (u32)b - (u32)a; }

/* same: the stock answer, 1 the followed subject, 0 not */
__attribute__((section(".text.entry"), used))
void jump_confirm(u32 *same, struct state *s)
{
    u32 now = WORD(MS_CLOCK), ctx = WORD(DECISION + 8u), sample = WORD(DECISION + 24u), speed = WORD(DECISION + 28u);
    s32 unit = 0;
    s->verdict = 0;
    if ((s->mode != ON && s->mode != COMPARE) || BYTE(VIEW_KIND) || !WORD(HALF_PRESS) || BYTE(AF_MODE) != 2u
        || !ram(ctx) || !ram(sample) || !ram(speed) || WORD(speed) == 1u) {     /* 1: stock follows a movement */
        reset_tracking(s);
        return;
    }
    s32 x = (s32)WORD(sample + 4u);
    if (WORD(sample + 40u) > 1u || x == NONE ||
        TO_STEPS((const s32 *)(uintptr_t)(ctx + LENS_FACTORS), BAND_DEFOCUS, &unit)) {
        reset_tracking(s);
        return;
    }
    if (__atomic_exchange_n(&s->edge, 0, __ATOMIC_ACQUIRE) || now - s->tick > GAP_MS)
        reset_tracking(s);
    s->tick = now;
    u32 band = apart(unit, 0) / 256u;
    if (band < BAND_MIN) band = BAND_MIN;
    s->position = x; s->band = (s32)band;
    u32 near = apart(x, s->place) <= band, verdict = ACCEPTED;
    if (s->waiting) {
        s->waiting = 0;
        if (near) { verdict = RETURNED; s->returned++; }
        else {
            if (apart(x, s->pending) <= band) { verdict = CONFIRMED; s->confirmed++; s->steady = STEADY; }
            else { verdict = THIRD; s->steady = 1; }             /* a third place: never hold twice */
        }
        *same = 1;
    } else if (*same != 1u) {
        s->verdict = STOCK_WAITS;
        if (!s->steady || s->agree == DECIDED) return;
        if (near) { s->agree = 0; return; }
        if (s->agree && apart(x, s->other) > band * 5u / 8u) s->agree = 0;
        s->agree++;
        s->other = x;                                            /* each near the one before: also a steady movement */
        if (s->agree < AGREE) return;
        if (s->mode == COMPARE && (s->released + s->left) & 1u) {   /* every other wait as stock */
            s->agree = DECIDED; s->left++; s->verdict = LEFT;
            return;
        }
        verdict = RELEASED; s->released++; s->steady = STEADY;
        *same = 1;
    } else if (s->steady < STEADY) {
        s->steady = near ? s->steady + 1u : 1u;
    } else if (!near) {
        if (s->mode == COMPARE && (s->held + s->passed) & 1u) {  /* every other jump as stock */
            verdict = PASSED; s->passed++; s->steady = 1;
        } else {
            s->pending = x; s->waiting = 1; s->held++;
            s->verdict = HELD;
            s->agree = 0;
            *same = 0;
            return;
        }
    }
    s->place = x; s->agree = 0;
    s->verdict = verdict;
}
