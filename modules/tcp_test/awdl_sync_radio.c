/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Z30 C 1.20, ARM926 companion. Only the explicit Find AirDrop action.
 * Start and stop run on the existing command task. Never wait for frames
 * on that task, never start a hotspot, never send a Wi-Fi management frame. */
#include "awdl_sync_radio.h"

#define START ((int (*)(unsigned, void *, unsigned, unsigned))0xc107149du)
#define STOP  ((int (*)(unsigned, void *, unsigned, unsigned))0xc10715fbu)
#define MODE  (*(volatile unsigned *)0xc12007f0u)
#define POWER ((int (*)(unsigned, unsigned))0xc10bf5fdu)
#define BAND  ((int (*)(unsigned))0xc10b4377u)
#define SPEC  ((int (*)(uint16_t *, int, unsigned))0xc10c044bu)
#define CHANNEL ((int (*)(uint32_t *, int, unsigned))0xc10bf9a3u)
#define CACHE ((void (*)(const volatile void *, unsigned, int))0xc10a1430u)
#define WIFI ((int (*)(unsigned, void *, unsigned, unsigned, int, unsigned, unsigned))0xc10bf351u)

static volatile struct sync_radio box;

static int summary(uint32_t *out) {
    out[0] = out[1] = out[2] = 0xffffffffu;
    out[3] = 0;
    int rc = WIFI(0x6000u, out, 16, 16, 0, 0, 0);
    if (rc) return rc;
    if ((out[3] & 255) != 0x35) return -101;
    if (out[0] == 0xffffffffu || out[1] > out[0] || out[2] > out[0] - out[1]) return -100;
    unsigned ios = (out[3] >> 8) & 255u, hits = out[3] >> 16;
    if (ios > 8 || ios > hits || hits > out[1] + out[2]) return -102;
    return 0;
}

static unsigned begin(void) {
    uint32_t values[4], channel[3];
    uint16_t ch = (uint16_t)box.requested;
    if (box.mode != 1 || (box.requested != SYNC_149 && box.requested != SYNC_6)) return 2;
    /* Positive handshake before changing band or enabling the counter.
     * The first summary must be fresh: reject a previous radio instance. */
    box.probe = summary(values);
    if (box.probe || values[0]) return 3;
    box.down = POWER(0, 0);
    if (box.down) return 4;
    box.band = BAND(ch == SYNC_149 ? 1u : 2u);
    if (!box.band) box.set = SPEC(&ch, 1, 0);
    box.up = POWER(1, 0);
    if (box.band || box.set || box.up) return 5;
    ch = 0;
    box.read = SPEC(&ch, 0, 0);
    box.selected = ch;
    if (box.read || ch != box.requested) return 6;
    channel[0] = channel[1] = channel[2] = 0;
    box.hw = CHANNEL(channel, 0, 0);
    box.hw_channel = channel[0];
    box.target = channel[1];
    box.scanning = channel[2];
    if (box.hw || box.hw_channel != (ch & 255u) || box.scanning) return 7;

    /* The radio uses the count-only path. No monitor frames over SDIO.
     * Both settings last until the matching stop or radio power-off. */
    uint32_t on = 1;
    box.filter = WIFI(10, &on, 4, 4, 1, 0, 0);
    if (box.filter) return 8;
    on = 1;
    box.listen = WIFI(108, &on, 4, 4, 1, 0, 0);
    if (box.listen) {
        on = 0;
        box.release = WIFI(10, &on, 4, 4, 1, 0, 0);
        CACHE(&box.finished, 64, 1);
        return 9;
    }
    return 10;
}

int awdl_radio_start(unsigned a, void *b, unsigned c, unsigned d) {
    CACHE(&box, sizeof(box), 2);
    box.stage = 1;
    CACHE(&box, 64, 1);
    int result = START(a, b, c, d);
    box.mode = MODE;
    box.stage = begin();
    CACHE(&box, 64, 1);
    return result;
}

int awdl_radio_stop(unsigned a, void *b, unsigned c, unsigned d) {
    if (box.stage == 10 && !box.finished) {
        uint32_t off = 0, counts[4], ch[3];
        box.quiet = WIFI(108, &off, 4, 4, 1, 0, 0);
        off = 0;
        box.release = WIFI(10, &off, 4, 4, 1, 0, 0);
        box.poll = summary(counts);
        if (!box.poll) {
            box.total = counts[0];
            box.psf = counts[1];
            box.mif = counts[2];
            box.ios_nodes = (counts[3] >> 8) & 255u;
            box.ios_frames = counts[3] >> 16;
        }
        ch[0] = ch[1] = ch[2] = 0;
        box.hw_end = CHANNEL(ch, 0, 0);
        box.final_channel = ch[0];
        box.final_target = ch[1];
        box.final_scan = ch[2];
        box.finished = 1;
        CACHE(&box.finished, 64, 1);
    }
    return STOP(a, b, c, d);
}
