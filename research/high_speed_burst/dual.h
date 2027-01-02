/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
static int photo_view(void) {
    U phase = octet(0xc181f6fcu);
    return (phase == 1 || phase == 2) && octet(0xc18a6300u) == 8;
}

static int menu_idle(void) {
    return octet(0xc181f6fcu) == 4 && octet(0xc18a6300u) == 1 &&
           !*ADDR_EVF_Q0 && !*ADDR_HW_BUSY0;
}

static void batch_dir(char *path, U b) {
    MEMCPY(path, "A:\\Z30\\B000", 12);
    path[9] += b / 10u;
    path[10] += b % 10u;
}

static void fmt_stream_jpg(char *path, U b, U i) {
    batch_dir(path, b);
    MEMCPY(path + 11, "\\J0000.JPG", 11);
    path[15] += i / 10u;
    path[16] += i % 10u;
}
