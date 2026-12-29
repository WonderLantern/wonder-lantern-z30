/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Quick Share, sending side: the same messages as tools/quickshare_send.py. After the user accepted,
 * the exchange moves to the Wi-Fi network the phone opens, and the file goes there; without a network
 * it goes over the first connection. The caller brings the connections, the network and the file
 * (link_... below) and random numbers. */
#ifndef QUICKSHARE_H
#define QUICKSHARE_H
#include "crypto.h"

#define QS_FRAME_MAX    16384u          /* largest frame taken from the phone */
#define QS_MESSAGE_MAX  8192u
#define QS_CHUNK        32768u          /* of the file, in one frame */
#define QS_BODY         1024u           /* where it lies in out: room for all headers before it */
#define QS_TAIL         64u             /* behind the message: padding and signature */
#define QS_OUT_MAX      (QS_BODY + QS_CHUNK + QS_TAIL)
#define QS_WIFI_SIZE    1000000u        /* the phone does not look for a faster way for less */

struct quickshare {
    void *link;
    uint8_t seed[32];                   /* set by the caller */
    uint32_t drawn;
    uint32_t have, used;                /* bytes in frame, and how many of them are done with */
    uint32_t sent, received;            /* encrypted frames */
    uint32_t last_send, message_size;
    uint32_t at, end;                   /* the message being built, in out */
    uint32_t wire;                      /* 0 the first connection, 1 the one over the phone's network */
    uint32_t plain;                     /* on wire 1, when the phone's offer says so: no encryption */
    uint32_t leaving;                   /* our last frame on wire 0 is sent */
    uint32_t keep_offers, events;       /* events: one bit per kind of upgrade frame that came */
    uint32_t over;                      /* the phone ended the session */
    uint32_t quiet;
    uint32_t offer_size;
    uint8_t offer[512], endpoint[4];
    uint64_t message_id, file_id;
    struct aes send_aes, receive_aes;
    uint8_t send_mac[32], receive_mac[32];
    uint8_t secret[32], shared[32], point[64];
    uint8_t finish[128], client[256];
    uint32_t finish_size, client_size;
    uint8_t out[QS_OUT_MAX] __attribute__((aligned(64)));
    uint8_t message[QS_MESSAGE_MAX];
    uint8_t frame[4u + QS_FRAME_MAX];
};

struct quickshare_file {
    const char *name, *type;
    uint32_t size;
};

/* What the phone's offer says about its network. */
struct quickshare_network {
    char ssid[33], password[64];
    uint8_t gateway[4];
    uint32_t port, frequency;
};

/* Notes for the log: numbers only, never keys or content. */
enum { QS_STEP = 0xF100, QS_IN = 0xF101, QS_OUT = 0xF102, QS_FAIL = 0xF103, QS_UPGRADE = 0xF104, QS_ANSWER = 0xF105,
       QS_NETWORK = 0xF108 };
enum { QS_FAILED = 0, QS_SENT = 1, QS_DECLINED = 2, QS_SILENT = 3, QS_OTHER = 4, QS_UNSURE = 5 };

/* Runs the whole exchange. QS_UNSURE: everything is sent, but the phone did not end the session.
 * Wipes all keys at the end. After QS_FAILED the status is already set. */
HIDDEN int quickshare_send(struct quickshare *q, const char *name, const struct quickshare_file *file);

HIDDEN int link_send(void *link, uint32_t wire, const uint8_t *data, uint32_t size);   /* 1 when all is on its way */
HIDDEN int link_receive(void *link, uint32_t wire, uint8_t *to, uint32_t size);        /* bytes, 0 none now, -1 closed */
HIDDEN int link_file(void *link, uint8_t *to, uint32_t size);          /* the file's next bytes: 1 when all came */
HIDDEN int link_join(void *link, const struct quickshare_network *network);    /* 1: wire 1 is connected */
HIDDEN uint32_t link_now(void);                                        /* ms */
HIDDEN void link_nap(uint32_t ms);
HIDDEN void link_note(void *link, uint32_t event, uint32_t a, uint32_t b);
HIDDEN void link_say(void *link, const char *text, int32_t number, int show);
#endif
