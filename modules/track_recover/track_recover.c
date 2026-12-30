/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Track recovery (docs/track-recover.md): keep the stock object tracker where it last saw the
 * subject when something covers it.
 *
 * Runs on the tracker's worker right after the stock matcher 0x1019A3E2, once a frame. Stock takes
 * the best match of an 80 x 80 window even when the match is weak, so with the subject covered the
 * box jumps to whatever looks closest. It stays there, and after ten weak frames the search for the
 * lost subject starts from that wrong place. Here a weak match that jumps away is undone, and so are
 * the weak ones after it: the position before the jump goes back into the tracker, so the box, the
 * AF point and the next search window stay there. Stock decides everything else: what is weak, when the
 * subject is lost and when it is found again.
 *
 * The idea (remember the last reliable place) is that of z7ii-extensions' tracking_reacquire. It
 * hands the matcher that place instead; on the Z30 the stage before the matcher (0x1019A114) and
 * the match itself replace it, so that is not done here.
 *
 * Position independent, no writable data: the state is the caller's block. */
#include <stdint.h>
typedef uint32_t u32;

#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define HALF(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define BYTE(a) (*(volatile uint8_t *)(uintptr_t)(a))

#define WORK 0xC23A9FE8u            /* +0x44 position (s16 x, y), +0x2A4 the session's buffer */
#define STATUS 0xC18DCC88u          /* u8: 0 tracking, 1 lost, 0xFF not ready */
#define WEAK 0xC18DCD78u            /* u16: weak matches in a row; stock goes to lost after ten */
#define RECT 0xC29FC93Cu            /* s32 x, y, w, h: the last result, the next window's centre */
#define CENTRE 0xC18DCCC8u          /* s32 x, y: its centre, where the coprocessor searches */
#define OUTPUT 0xC18DCCF8u          /* -> record; +0x204 / +0x208 the centre it reports */
#define VIEW 0xC18292ACu            /* 0 photo live view */
#define MS_CLOCK 0xC18EB098u

/* Not tuned on a camera. The tracker's image is about 170 x 110 units, the box about 12. */
enum { GAP_MS = 250, MAX_STEP = 6 };

struct place { u32 rect[4], centre[2], position; };
struct state {                      /* features/tracking3d/tracking.py RECOVER */
    u32 on, fd, unused;
    u32 valid, tick, session;
    int32_t step;                   /* how far the place moved in the last frame */
    struct place last;              /* the last accepted place */
    u32 held, holds, found;         /* counters for a USB readout */
};
_Static_assert(sizeof(struct state) == 68, "tracking.EXTRA_BYTES");

static int32_t distance(int32_t a, int32_t b) { return a > b ? a - b : b - a; }

static int32_t apart(const u32 *a, const u32 *b)
{
    int32_t dx = distance((int32_t)a[0], (int32_t)b[0]), dy = distance((int32_t)a[1], (int32_t)b[1]);
    return dx > dy ? dx : dy;
}

/* started: the matcher ran on a new template. result: what it returned, 0 = a position. */
__attribute__((section(".text.entry"), used))
void track_recover(struct state *s, u32 started, u32 result)
{
    u32 now = WORD(MS_CLOCK), session = WORD(WORK + 0x2A4u), weak = HALF(WEAK), status = BYTE(STATUS);
    struct place p;
    for (u32 i = 0; i < 4u; i++) p.rect[i] = WORD(RECT + i * 4u);
    p.centre[0] = WORD(CENTRE); p.centre[1] = WORD(CENTRE + 4u);
    p.position = WORD(WORK + 0x44u);

    if (started || result || status > 1u || !session || BYTE(VIEW) || session != s->session ||
        now - s->tick > GAP_MS) { s->valid = 0; s->held = 0; }
    s->tick = now; s->session = session;
    if (result || !session || BYTE(VIEW) || status) return;     /* lost: stock searches round RECT */

    int32_t step = s->valid ? apart(p.centre, s->last.centre) : 0;
    if (weak && s->valid && p.rect[2] == s->last.rect[2] && p.rect[3] == s->last.rect[3]) {
        /* A subject that moves and changes its look at once also matches weakly, but from frame to
         * frame it stays within a box of where it was; a jump to something else does not. */
        if (s->held || step > (int32_t)p.rect[2] + s->step) {
            for (u32 i = 0; i < 4u; i++) WORD(RECT + i * 4u) = s->last.rect[i];
            WORD(CENTRE) = s->last.centre[0]; WORD(CENTRE + 4u) = s->last.centre[1];
            WORD(WORK + 0x44u) = s->last.position;
            u32 out = WORD(OUTPUT);
            if (out) {
                WORD(out + 0x204u) = s->last.centre[0];
                WORD(out + 0x208u) = s->last.centre[1];
            }
            if (!s->held) s->holds++;
            s->held = 1;
            return;
        }
    }
    s->step = s->held ? 0 : step > MAX_STEP ? MAX_STEP : step;
    if (!weak) {
        if (s->held) s->found++;
        s->held = 0;
        s->valid = 1;
    }
    s->last = p;
}
