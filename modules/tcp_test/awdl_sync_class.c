/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Receive-side classification, called only for recognized AWDL actions.
 * Keep local sender equality inside this chip instance. The host can only
 * request the first 16 bytes, containing aggregate counts. */
#include <stdint.h>
struct observation {
    uint32_t received, psf, mif;
    uint8_t reserved, nodes;
    uint16_t hits;
    uint8_t recent[8][6];
};
#define OBS ((volatile struct observation *)0x206a80u)

__attribute__((section(".classify")))
void observe_ios(const uint8_t *p, unsigned n) {
    if (n < 40 || n > 2346 || (p[1] & 0x47) || (p[22] & 15) || (p[10] & 1)) return;
    unsigned present = 0;
    for (unsigned j = 0; j < 6; j++) {
        if (p[4+j] != 255) return;
        present |= p[10+j];
    }
    if (!present) return;
    unsigned sync = 0, ios = 0, at = 40;
    while (n-at >= 3) {
        uint8_t t = p[at];
        unsigned size = p[at+1] | (unsigned)p[at+2] << 8;
        at += 3;
        if (size > n-at) return;
        if (t == 4) {
            if (sync || size < 31) return;
            sync = 1;
        } else if (t == 21) {
            /* AWDL Version TLV, class 2 per Wireshark packet-awdl.c. */
            if (ios || size != 2 || !p[at] || p[at+1] != 2) return;
            ios = 1;
        }
        at += size;
    }
    while (at < n) if (p[at++]) return;
    if (!sync || !ios) return;
    if (OBS->hits != 65535u) OBS->hits++;
    unsigned count = OBS->nodes;
    if (count >= 8) return;
    for (unsigned i = 0; i < count; ++i) {
        unsigned diff = 0;
        for (unsigned j = 0; j < 6; ++j) diff |= OBS->recent[i][j] ^ p[10+j];
        if (!diff) return;
    }
    for (unsigned j = 0; j < 6; ++j) OBS->recent[count][j] = p[10+j];
    OBS->nodes = (uint8_t)(count + 1);
}
