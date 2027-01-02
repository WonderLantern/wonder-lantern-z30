/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* LCD feedback is downstream of the IPU. Never write the encoder's Y/C. */
static int lcd_owned(U before, U slot, U y, U uv) {
    volatile U *lcd = (volatile U *)LCD_BASE;
    return lcd[0x204/4] == LCD_SIZE_720 && lcd[0x260/4] == before &&
           lcd[0x210/4+slot] == y && lcd[0x220/4+slot] == uv;
}

/* Occupancy is only a display sample. Admission still owns the precise
 * decision under ctl_lock. The last segment pulses as frames advance. */
__attribute__((used,noinline)) U burst_meter(U y, U pitch, U admitted, U retired, U bytes, U tag) {
    U capacity = OUT_BYTES - 2u*OUT_WINDOW;
    U raw = admitted - retired;
    U headroom = raw < RAW_LIMIT ? (RAW_LIMIT-raw)*216u/RAW_LIMIT : 0;
    U io = bytes < capacity ? ((capacity-bytes)>>8)*216u/(capacity>>8) : 0;
    U left = headroom < io ? headroom : io;
    if (!y || (y & 63u) || pitch < 720u || pitch > 2048u || (pitch & 63u)) return 0;
    for (U row = 0; row < 8; ++row) {
        B *p = (B *)(uintptr_t)(y + (452u+row)*pitch + 256u);
        /* All four cache lines are replaced, including the dark surround. */
        memset(p, 16, 256);
        if (row >= 2 && row < 6) {
            memset(p+4, 235, left);
            memset(p+4+left, 68, 216-left);
            memset(p+228, (tag & 1u) ? 235 : 100, 24);
        }
        CLEAN(p, 256);
    }
    __asm__ volatile("dsb sy" ::: "memory");
    return left;
}
