/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Z30 C1.20 network core, ARM926 Thumb. Only active for an explicit,
 * unassociated AirDrop discovery session. No firmware commands in the RX task. */
#include "awdl_bcm_rx.h"

#define START_STA ((int (*)(unsigned, void *, unsigned, unsigned))0xc107149du)
#define WIFI_MODE (*(volatile unsigned *)0xc12007f0u)
#define EVENT_MASK ((int (*)(uint8_t *, int, unsigned))0xc10bfb41u)
#define CHANSPEC ((int (*)(uint16_t *, int, unsigned))0xc10c044bu)
#define MPC ((int (*)(uint32_t *, int, unsigned))0xc10bfd55u)
#define OWN_ADDR ((int (*)(uint8_t *, int, unsigned))0xc10bfac7u)
#define ACTION_COMPLETE ((void (*)(unsigned))0xc10c1631u)
#define ANNOUNCE ((int (*)(const uint8_t *, unsigned, const uint8_t *, const uint8_t *, \
                            unsigned, unsigned, unsigned, unsigned, unsigned))0xc10c06abu)
#define STOCK_EVENT ((void (*)(unsigned, const uint8_t *))0xc10b58e7u)
#define CACHE ((void (*)(const volatile void *, unsigned, int))0xc10a1430u)

static volatile struct rx_mailbox box;

/* One PSF per explicit scan. The chip supplies the real transmitter address,
 * MAC header and sequence. No external frame, destination or identity input.
 * This first synchronization window starts a local, low-priority cluster. */
static void announce(uint16_t channel) {
    static const uint8_t bssid[6] = {0,0x25,0,0xff,0x94,0x73};
    static const uint8_t all[6] = {255,255,255,255,255,255};
    uint8_t addr[6];
    for (unsigned i = 0; i < sizeof(addr); ++i) ((volatile uint8_t *)addr)[i] = 0;
    uint8_t psf[164];
    box.tx.addr_result = OWN_ADDR(addr, 0, 0);
    if (box.tx.addr_result || (addr[0] & 1) ||
        !(addr[0] | addr[1] | addr[2] | addr[3] | addr[4] | addr[5])) return;
    for (unsigned i = 0; i < sizeof(psf); i++) psf[i] = 0;
    psf[0] = 0x7f; psf[2] = 0x17; psf[3] = 0xf2; psf[4] = 8; psf[5] = 0x10;
    psf[16] = 4; psf[17] = 73;
    uint8_t *sync = psf + 19;
    sync[0] = sync[3] = (uint8_t)channel;
    sync[1] = 64;
    sync[5] = sync[11] = sync[13] = sync[15] = 16;
    sync[7] = 110; sync[10] = 0x18;
    sync[17] = sync[18] = sync[19] = sync[20] = 3;
    sync[27] = 4;
    sync[33] = 15; sync[34] = sync[36] = 3;
    sync[37] = sync[38] = 255;
    for (unsigned i = 0; i < 16; i++) {
        sync[39 + 2*i] = (uint8_t)channel;
        sync[40 + 2*i] = channel == RX_CHANNEL_6 ? 81 : 124;
    }
    psf[92] = 5; psf[93] = 21;
    psf[106] = psf[110] = 1;
    psf[116] = 21; psf[117] = 2; psf[119] = 0x34; psf[120] = 1;
    psf[121] = 24; psf[122] = 40;
    psf[136] = psf[144] = psf[148] = 1;
    for (unsigned i = 0; i < 6; ++i)
        sync[21+i] = psf[100+i] = psf[124+i] = psf[130+i] = addr[i];
    box.tx.attempted = 1;
    box.tx.result = ANNOUNCE(psf, sizeof(psf), bssid, all, channel & 255u, 32, 0x574c0001u, 0, 0);
    for (unsigned i = 0; i < sizeof(psf); ++i) ((volatile uint8_t *)psf)[i] = 0;
    for (unsigned i = 0; i < sizeof(addr); ++i) ((volatile uint8_t *)addr)[i] = 0;
}

int awdl_radio_start(unsigned a, void *b, unsigned c, unsigned d) {
    volatile struct rx_setup *s = &box.setup;
    CACHE(&box, sizeof(box), 2);
    s->stage = 1;
    CACHE(s, sizeof(*s), 1);
    int rc = START_STA(a, b, c, d);
    s->mode = WIFI_MODE;
    uint8_t mask[28] __attribute__((aligned(4)));
    for (unsigned i = 0; i < sizeof(mask); ++i) mask[i] = 0;
    uint16_t ch = 0;
    unsigned stage = 2;
    if (s->mode == 4) {
        /* event_msgs is global to this radio instance. Preserve every other bit. */
        stage = 3;
        s->mask_read = EVENT_MASK(mask, 0, 0);
        if (s->mask_read) goto done;
        mask[7] |= 0x18;  /* legacy RX (59) and TX completion (60) */
        mask[9] |= 8;  /* WLC_E_ACTION_FRAME_RX (75) */
        s->mask_set = EVENT_MASK(mask, 1, 0);
        if (s->mask_set) goto done;
        mask[7] = mask[9] = 0;
        s->mask_check = EVENT_MASK(mask, 0, 0);
        s->subscribed = !s->mask_check && (mask[9] & 8);
        s->legacy = !s->mask_check && (mask[7] & 8);
        box.tx.enabled = !s->mask_check && (mask[7] & 16);
        if (!s->subscribed) goto done;
        /* Keep an unassociated STA awake until the normal radio power-off.
         * This is an in-memory setting of this instance only. */
        stage = 6;
        uint32_t mpc = 0;
        s->mpc_result = MPC(&mpc, 0, 0);
        if (s->mpc_result) goto done;
        s->mpc_before = mpc;
        if (mpc) {
            mpc = 0;
            s->mpc_result = MPC(&mpc, 1, 0);
            if (s->mpc_result) goto done;
        }
        mpc = 1;
        s->mpc_result = MPC(&mpc, 0, 0);
        s->mpc_after = mpc;
        if (s->mpc_result || mpc) goto done;
        stage = 4;
        s->chan_read = CHANSPEC(&ch, 0, 0);
        s->original = ch;
        if (s->chan_read) goto done;
        if (s->requested != RX_CHANNEL_6 && s->requested != RX_CHANNEL_149) goto done;
        ch = (uint16_t)s->requested;
        s->chan_set = CHANSPEC(&ch, 1, 0);
        if (s->chan_set) goto done;
        ch = 0;
        s->chan_check = CHANSPEC(&ch, 0, 0);
        s->channel = ch;
        if (!s->chan_set && !s->chan_check && ch == s->requested) {
            if (box.tx.enabled) announce(ch);
            stage = 5;
        }
    }
done:
    CACHE(&box.tx, sizeof(box.tx), 1);
    s->stage = stage;
    CACHE(s, sizeof(*s), 1);
    return rc;
}

static uint32_t be32(const uint8_t *p) {
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

/* C10C1BF0 has checked the event envelope including 72 + datalen.
 * brcmf_rx_mgmt_data precedes a body, without the MAC header. Construct
 * a canonical header only for our local parser. It is never retransmitted. */
static int accept(const uint8_t *p) {
    uint32_t n = be32(p + 44);
    uint32_t kind = be32(p + 28);
    if ((kind != 75 && kind != 59) || be32(p + 32)) return 0;
    const uint8_t *src = p + 48, *body = p + 72;
    if (kind == 59 && n >= 16 && be32(body) == 0x7f0017f2u) {
        if (n > RX_LIMIT - 24) return 0;
        n += 16; /* old format can omit rx_mgmt_data */
    } else {
        if (n < 32 || n > 16 + RX_LIMIT - 24) return 0;
        body += 16;
    }
    if ((src[0] & 1) || !(be32(src) | src[4] | src[5])) return 0;
    if (be32(body) != 0x7f0017f2u || body[4] != 8 || body[5] != 0x10 ||
        (body[6] != 0 && body[6] != 3) || body[7]) return 0;
    static const uint8_t header[24] = {0xd0,0,0,0, 255,255,255,255,255,255,
                                       0,0,0,0,0,0, 0,0x25,0,0xff,0x94,0x73,0,0};
    uint32_t i = box.stats.published;
    volatile struct rx_slot *slot = &box.slots[i % RX_SLOTS];
    slot->sequence = 2*i + 1;
    CACHE(slot, 64, 1);
    for (unsigned j = 0; j < 24; j++) slot->mpdu[j] = header[j];
    for (unsigned j = 0; j < 6; j++) slot->mpdu[10+j] = src[j];
    for (unsigned j = 0; j < n-16; j++) slot->mpdu[24+j] = body[j];
    slot->length = n + 8;
    CACHE(slot->mpdu, slot->length, 1);
    slot->sequence = 2*i + 2;
    CACHE(slot, 64, 1);
    box.stats.published = i + 1;
    return 1;
}

__attribute__((used,noinline)) static void receive_event(const uint8_t *p) {
    if (be32(p + 28) == 60) {
        box.stats.completions++;
        box.stats.tx_status = be32(p + 32);
        box.stats.cookie_ok = be32(p + 44) >= 4 && be32(p + 72) == 0x01004c57u;
        CACHE(&box.stats, sizeof(box.stats), 1);
        ACTION_COMPLETE(0x1000);
        return;
    }
    box.stats.events++;
    if (!accept(p)) box.stats.rejected++;
    CACHE(&box.stats, sizeof(box.stats), 1);
    if (be32(p + 28) != 59) STOCK_EVENT(0x400, p);
}

/* Rejoin the exact stock epilogue of the event-75 branch. */
__attribute__((naked)) void awdl_radio_event(void) {
    __asm__ volatile("movs r0, r4\n bl receive_event\n movs r0, #0\n pop {r3-r7,pc}");
}
