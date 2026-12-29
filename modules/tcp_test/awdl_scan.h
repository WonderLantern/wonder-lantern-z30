/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Included only by tcp_test.c for the Z30 native research kit. */
#include "awdl_rx_program.h"

#define STA_HANDLER (*(volatile uint32_t *)0xc10d6624u)
#define RX_BRANCH   ((volatile uint32_t *)0xc10c1dd0u)
#define RX_LEGACY   (*(volatile uint32_t *)0xc10c1d24u)
#define TX_DONE     (*(volatile uint32_t *)0xc10c1d2cu)
#define STA_ORIGINAL 0xc107149du
#define SCAN_TAG 0x31525841u /* AXR1: aggregate diagnostics at state + 68224 */

static void wipe(void *data, uint32_t size);

static struct rx_trial *scan_memory(struct state *s) {
    return (struct rx_trial *)(((uint32_t)s->scan_memory + 63u) & ~63u);
}

static void scan_reset(struct state *s) {
    uint32_t *report = s->dump[0];
    /* A busy radio or an unsuccessful setup must not count as a scan. */
    uint32_t last = report[0] == SCAN_TAG ? report[36] : 0;
    wipe(report, 64u * 4);
    report[0] = SCAN_TAG;
    report[2] = last == RX_CHANNEL_6 ? RX_CHANNEL_149 : RX_CHANNEL_6;
    report[36] = last;
}

/* A9 updates the STA table word and two action event cases while Wi-Fi
 * is down. Check the instructions on both transitions.
 * The radio chip itself is running the camera's unmodified STA image. */
static int scan_bind(struct rx_trial *r, int enable) {
    uint32_t start = (uint32_t)r->program + RX_START + 1;
    uint32_t event = (uint32_t)r->program + RX_EVENT + 1;
    if (core_word(0xc107149cu) != 0xb085b5f0u || core_word(0xc10d6620u) != 1 ||
        core_word(0xc10d6624u) != (enable ? STA_ORIGINAL : start) ||
        core_word(0xc10c1d24u) != (enable ? 0xd0512d38u : 0xd0532d3bu) ||
        core_word(0xc10c1d2cu) != (enable ? 0x2d4be04cu : 0x2d4be050u) ||
        core_word(0xc10c1dd0u) != (enable ? 0x20010021u : 0x47184b00u) ||
        core_word(0xc10c1dd4u) != (enable ? 0xe7e30280u : event)) return 0;
    RX_BRANCH[1] = enable ? event : 0xe7e30280u;
    RX_BRANCH[0] = enable ? 0x47184b00u : 0x20010021u;
    CACHE_CLEAN((const void *)0xc10c1dc0u, 64);
    /* Case 56 previously jumped to "return 0". It now uses the identical
     * default return directly below. 59 and 60 join 75. The handler still
     * signals 0x1000 for 60, with the same original return convention. */
    RX_LEGACY = enable ? 0xd0532d3bu : 0xd0512d38u;
    TX_DONE = enable ? 0x2d4be050u : 0x2d4be04cu;
    CACHE_CLEAN((const void *)0xc10c1d00u, 64);
    STA_HANDLER = enable ? start : STA_ORIGINAL;
    CACHE_CLEAN((const void *)0xc10d6600u, 64);
    return 1;
}

static void scan_cleanup(struct state *s) {
    uint32_t *report = s->dump[0];
    if (!report[1]) return;
    /* Never reuse the union while the companion could still be executing. */
    if (s->answered != 2 || RADIO_RUNNING) {
        status(s, "RX stop timeout", 0, 0);
        return;
    }
    if (!report[15] || s->answer_result != 1u) {
        status(s, report[15] ? "RX off failed" : "RX stop unconfirmed", 0, 0);
        return;
    }
    struct rx_trial *r = scan_memory(s);
    report[3] = scan_bind(r, 0);
    if (!report[3] && (core_word(0xc10d6624u) == (uint32_t)r->program + RX_START + 1 ||
                        core_word(0xc10c1dd4u) == (uint32_t)r->program + RX_EVENT + 1)) {
        status(s, "RX restart needed", 0, 0);
        return;
    }
    CACHE_DISCARD(&r->box, sizeof(r->box));
    wipe(r, sizeof(*r));
    CACHE_CLEAN(r, sizeof(*r));
    report[1] = 0;
}

static void scan_poll(struct rx_trial *r, uint32_t *report) {
    volatile struct rx_mailbox *box = &r->box;
    CACHE_DISCARD(&r->box.stats, 64);
    uint32_t end = box->stats.published;
    report[4] = box->stats.events;
    report[5] = end;
    report[6] = box->stats.rejected;
    report[12] = box->stats.completions;
    report[13] = box->stats.tx_status;
    report[14] = box->stats.cookie_ok;
    uint32_t seen = report[7];
    if (end - seen > RX_SLOTS) {
        report[8] += end - seen - RX_SLOTS;
        seen = end - RX_SLOTS;
    }
    while (seen != end) {
        volatile struct rx_slot *slot = &box->slots[seen % RX_SLOTS];
        CACHE_DISCARD((void *)slot, sizeof(*slot));
        uint32_t seq = (++seen) * 2;
        uint32_t n = slot->length;
        if (slot->sequence != seq || n < 40 || n > RX_LIMIT) {
            report[8]++;
            continue;
        }
        for (uint32_t j = 0; j < n; ++j) r->scratch[j] = slot->mpdu[j];
        CACHE_DISCARD((void *)slot, 64);
        if (slot->sequence != seq) {
            report[8]++;
            continue;
        }
        if (awdl_discovery_receive(&r->discovery, r->scratch, n, MS_CLOCK) == 1) report[9]++;
    }
    report[7] = seen;
    struct awdl_counts counts;
    awdl_discovery_counts(&r->discovery, MS_CLOCK, &counts);
    if (counts.nodes > report[10]) report[10] = counts.nodes;
    if (counts.services > report[11]) report[11] = counts.services;
}

static void scan_awdl(struct state *s) {
    static const uint32_t none[3] = {0,0,0};
    /* C1.20 requires a nonempty country string. Reuse the network core's
     * own default (including revision) before the A9 sends the STA request. */
    uint32_t region = core_word(0xc1200808u);
    uint32_t wifi[3] = {0, (uint32_t)&region, core_word(0xc120080cu)};
    if ((region & 0xffff0000u) || (region & 255u) < 'A' || (region & 255u) > 'Z' ||
        (region >> 8) < 'A' || (region >> 8) > 'Z') {
        status(s, "RX region unknown", 0, 0);
        return;
    }
    struct rx_trial *r = scan_memory(s);
    uint32_t *report = s->dump[0];
    wipe(r, sizeof(*r));
    for (uint32_t i = 0; i < sizeof(rx_program); ++i) r->program[i] = rx_program[i];
    r->box.setup.requested = report[2];
    CACHE_CLEAN(r, RX_PROGRAM_SIZE + sizeof(r->box));
    if (RADIO_RUNNING != RADIO_BLUETOOTH || !scan_bind(r, 1)) {
        status(s, "RX core mismatch", 0, 0);
        return;
    }
    report[1] = 1;
    status(s, "AWDL Wi-Fi", 0, 0);
    s->answered = 0;
    RADIO_START(RADIO_WIFI, wifi, none);
    int started = answered(s, WIFI_OK, 2u, 1u, "Fail: AWDL Wi-Fi");
    volatile struct rx_setup *info = &r->box.setup;
    for (uint32_t i = 0; i < 300; i++) {
        CACHE_DISCARD(&r->box.setup, 64);
        if (info->stage >= 2 || !started) break;
        SLEEP_MS(20);
    }
    for (uint32_t i = 0; i < 64; i++) ((uint8_t *)(report+16))[i] = ((volatile uint8_t *)info)[i];
    CACHE_DISCARD(&r->box.tx, 64);
    report[32] = r->box.tx.enabled;
    report[33] = r->box.tx.attempted;
    report[34] = (uint32_t)r->box.tx.addr_result;
    report[35] = (uint32_t)r->box.tx.result;
    if (!started) return;
    if (info->stage != 5 || info->channel != report[2] || !info->subscribed) {
        status(s, "RX setup stage", info->stage, 1);
        return;
    }
    for (uint32_t i = 0; i < 400 && s->on_air == 1; i++) {
        scan_poll(r, report);
        if (i % 20 == 0) status(s, report[2] == RX_CHANNEL_6 ? "AWDL ch6" : "AWDL ch149", 20-i/20, 1);
        SLEEP_MS(50);
    }
    scan_poll(r, report);
    if (s->on_air == 1) report[36] = report[2];
    if (report[11]) status(s, "AirDrop peers", report[11], 1);
    else if (report[10]) status(s, "AWDL nodes", report[10], 1);
    else if (s->on_air != 1) status(s, "BLE stopped", 0, 0);
    else status(s, "No AWDL ch", report[2] & 255u, 1);
}
