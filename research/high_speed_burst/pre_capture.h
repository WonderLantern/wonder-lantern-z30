/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * One group per press. Shared by the half-press owner and sensor tasks.
 * Keep the numeric ABI independent of either compiler's pointer types. */
#ifndef WL_PRE_CAPTURE_H
#define WL_PRE_CAPTURE_H
enum { PRE_OFF, PRE_WAIT_UP, PRE_READY, PRE_REQUEST, PRE_RUNNING, PRE_DRAIN, PRE_FINAL, PRE_BORROW,
       PRE_OFFER, PRE_STOCK, PRE_RESUME, PRE_FINISH };
#define PRE_UNITS 38u
#define PRE_FIFO_UNITS(p) ((p)->window < HZ ? 16u : PRE_UNITS)
#define PRE_STRIDE 7340032u
struct fast_pre {
    volatile uint32_t stage, fire, released, row;
    uint32_t keep, dropped, pin, shown, triggered, cancel;
    uint32_t window, ready, exported;
    struct pre_jpeg { uint32_t edge, length, output; } bank[16];
    union {
        uint32_t file[25];
        /* Valid only until the starter JPEG returns, before pre_plan. */
        struct { volatile uint32_t starter_image, starter_meta, stock_intent, stock_image; };
    };
};
_Static_assert(sizeof(struct fast_pre)==344, "pre-capture state ABI");
#endif
