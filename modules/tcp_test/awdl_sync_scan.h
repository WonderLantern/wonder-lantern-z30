/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Z30 C1.20 opt-in Find AirDrop build. Changes the volatile SoftAP
 * download image only while running this action. Never starts an AP. */
#include "awdl_rx_program.h"
#include "awdl_counter.h"
#define SYNC_TAG 0x35525841u
#define SOFTAP_IMAGE ((uint8_t *)0xc116c608u)
#define SYNC_RX      ((volatile uint8_t *)0xc118352eu)
#define SYNC_CODE    ((volatile uint8_t *)0xc11c17f4u)
#define SYNC_CLASS   ((volatile uint8_t *)0xc1177d78u)
#define SYNC_GET     (*(volatile uint32_t *)0xc11ce8dcu)
#define SYNC_START   (*(volatile uint32_t *)0xc10d6624u)
#define SYNC_STOP    (*(volatile uint32_t *)0xc10d662cu)
#define IMAGE_LENGTH 545510u
#define CACHE_LENGTH 545536u
#define SAVE_CODE    0x203b9u
#define COUNTER_CODE 0x1ed1edu

_Static_assert(sizeof(counter) <= 112 && sizeof(count_entry) == 16 && sizeof(classifier) <= 768, "Z30 counter layout");
static const uint8_t saved_entry[16] = {
    0xd4,0xf8,0x08,0x07,0xb9,0xf6,0xdf,0xff,0xa0,0xb1,0x73,0x8a,0x13,0xf0,0x01,0x03
};

static void wipe(void *data, uint32_t size);
static struct rx_trial *scan_memory(struct state *s) {
    return (struct rx_trial *)(((uint32_t)s->scan_memory + 63u) & ~63u);
}

static void scan_reset(struct state *s) {
    uint32_t *p = s->dump[0];
    uint32_t last = p[0] == SYNC_TAG ? p[4] : 0;
    wipe(p, 256u);
    p[0] = SYNC_TAG;
    p[2] = last == SYNC_149 ? SYNC_6 : SYNC_149;
    p[4] = last;
}

static int stock_image(void) {
    static const uint8_t digest[32] = {
        0x3c,0xca,0x35,0x16,0x13,0x1a,0x12,0x47,0x2f,0xe9,0x40,0xea,0x4b,0x04,0x17,0x72,
        0x0b,0x64,0x5b,0x38,0xc4,0x9b,0x46,0xe7,0x81,0x8a,0x92,0x16,0x77,0xfe,0xc9,0x3b
    };
    struct sha256 sha;
    uint8_t hash[32];
    CACHE_DISCARD((void *)0xc116c600u, CACHE_LENGTH);
    sha256_start(&sha);
    sha256_add(&sha, SOFTAP_IMAGE, IMAGE_LENGTH);
    sha256_end(&sha, hash);
    for (unsigned i = 0; i < 32; i++) if (hash[i] != digest[i]) return 0;
    return 1;
}

/* Only the fixed summary handler and a length-checked counter replace
 * the stock monitor-output path. No USB, file or packet input to this code. */
static int sync_bind(struct rx_trial *r, int enable) {
    uint32_t start = (uint32_t)r->program + RX_START + 1;
    uint32_t stop = (uint32_t)r->program + RX_EVENT + 1;
    if (core_word(0xc10d6620u) != 1 || core_word(0xc10d6628u) != 2 ||
        core_word(0xc10d6624u) != (enable ? 0xc107149du : start) ||
        core_word(0xc10d662cu) != (enable ? 0xc10715fbu : stop) ||
        core_word(0xc11ce8dcu) != (enable ? SAVE_CODE : COUNTER_CODE)) return 0;
    CACHE_DISCARD((void *)0xc1183500u, 64);
    CACHE_DISCARD((void *)0xc11c17c0u, 192);
    CACHE_DISCARD((void *)0xc1177d40u, 832);
    for (unsigned i = 0; i < sizeof(counter); i++)
        if (SYNC_CODE[i] != (enable ? 0 : counter[i])) return 0;
    for (unsigned i = 0; i < sizeof(count_entry); i++)
        if (SYNC_RX[i] != (enable ? saved_entry[i] : count_entry[i])) return 0;
    for (unsigned i = 0; i < sizeof(classifier); i++) {
        if (enable) r->formatter[i] = SYNC_CLASS[i];
        else if (SYNC_CLASS[i] != classifier[i]) return 0;
    }
    for (unsigned i = 0; i < sizeof(classifier); i++) SYNC_CLASS[i] = enable ? classifier[i] : r->formatter[i];
    for (unsigned i = 0; i < sizeof(counter); i++) SYNC_CODE[i] = enable ? counter[i] : 0;
    for (unsigned i = 0; i < sizeof(count_entry); i++) SYNC_RX[i] = enable ? count_entry[i] : saved_entry[i];
    SYNC_GET = enable ? COUNTER_CODE : SAVE_CODE;
    CACHE_CLEAN((const void *)0xc11c17c0u, 192);
    CACHE_CLEAN((const void *)0xc1177d40u, 832);
    CACHE_CLEAN((const void *)0xc1183500u, 64);
    CACHE_CLEAN((const void *)0xc11ce8c0u, 64);
    SYNC_STOP = enable ? stop : 0xc10715fbu;
    SYNC_START = enable ? start : 0xc107149du;
    CACHE_CLEAN((const void *)0xc10d6600u, 64);
    return 1;
}

static void snapshot(struct rx_trial *r, uint32_t *p) {
    CACHE_DISCARD(&r->box, sizeof(r->box));
    for (unsigned i = 0; i < sizeof(r->box); i++) ((uint8_t *)(p+16))[i] = ((volatile uint8_t *)&r->box)[i];
}

static void scan_cleanup(struct state *s) {
    uint32_t *p = s->dump[0];
    if (!p[1]) return;
    if (!p[15] || s->answered != 2 || s->answer_result != 1 || RADIO_RUNNING) {
        status(s, "RX stop timeout", 0, 0);
        return;
    }
    struct rx_trial *r = scan_memory(s);
    snapshot(r, p);
    p[3] = sync_bind(r, 0) && stock_image();
    if (!p[3]) {
        status(s, "RX restart needed", 0, 0);
        return;
    }
    const struct sync_radio *b = &r->box;
    if (p[5] && s->status[0] != 'F') {
        if (!b->finished) status(s, "No RX stop event", 0, 0);
        else if (b->poll) status(s, "RX read failed", b->poll, 1);
        else if (b->quiet || b->release) status(s, "RX exit error", 0, 0);
        else if (b->hw_end || b->final_channel != (p[2] & 255u) || b->final_scan)
            status(s, "RX ch changed", b->final_channel, 1);
        else {
            p[4] = p[2];
            if (b->ios_nodes) status(s, "iOS nearby", b->ios_nodes, 1);
            else if (b->mif) status(s, "AWDL MIF", b->mif, 1);
            else if (b->psf) status(s, "AWDL PSF", b->psf, 1);
            else if (b->total) status(s, "No AWDL ch", p[2] & 255u, 1);
            else status(s, "No RX ch", p[2] & 255u, 1);
        }
    }
    wipe(r, sizeof(*r));
    CACHE_CLEAN(r, sizeof(*r));
    p[1] = 0;
}

static void scan_awdl(struct state *s) {
    static const uint32_t none[3] = {0,0,0};
    uint32_t region = core_word(0xc1200808u);
    uint32_t wifi[3] = {1, (uint32_t)&region, core_word(0xc120080cu)};
    if ((region & 0xffff0000u) || (region & 255u) < 'A' || (region & 255u) > 'Z' ||
        (region >> 8) < 'A' || (region >> 8) > 'Z') {
        status(s, "RX region unknown", 0, 0);
        return;
    }
    struct rx_trial *r = scan_memory(s);
    uint32_t *p = s->dump[0];
    wipe(r, sizeof(*r));
    for (unsigned i = 0; i < sizeof(rx_program); i++) r->program[i] = rx_program[i];
    r->box.requested = p[2];
    CACHE_CLEAN(r, sizeof(*r));
    if (RADIO_RUNNING != RADIO_BLUETOOTH || !stock_image() || !sync_bind(r, 1)) {
        status(s, "RX core mismatch", 0, 0);
        return;
    }
    p[1] = 1;
    status(s, "AWDL Wi-Fi", 0, 0);
    s->answered = 0;
    RADIO_START(RADIO_WIFI, wifi, none);
    int started = answered(s, WIFI_OK, 2u, 1u, "Fail: AWDL Wi-Fi");
    volatile struct sync_radio *b = &r->box;
    for (unsigned i = 0; i < 300; i++) {
        CACHE_DISCARD(&r->box, 64);
        if (b->stage >= 2 || !started) break;
        SLEEP_MS(20);
    }
    snapshot(r, p);
    if (!started) return;
    if (b->stage != 10 || b->mode != 1 || b->selected != p[2] || b->hw_channel != (p[2] & 255u)) {
        status(s, "RX setup stage", b->stage, 1);
        return;
    }
    for (unsigned i = 15; i && s->on_air == 1; --i) {
        status(s, p[2] == SYNC_149 ? "AWDL ch149" : "AWDL ch6", i, 1);
        SLEEP_MS(1000);
    }
    p[5] = s->on_air == 1;
    status(s, p[5] ? "Reading AWDL" : "BLE stopped", 0, 0);
}
