/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * TCP connection trial (Z30 C 1.20 only): the camera joins Wi-Fi, connects to a PC,
 * sends 4096 known bytes, reads a 12-byte answer and closes everything again.
 * It exists to try the stock socket calls on a camera before the Quick Share port.
 * The second trial needs no other network: the camera opens the hotspot "Z30-TEST" with the
 * stock access point call, waits for a phone and answers its browser with one page.
 * The third trial sends a Bluetooth LE advertisement with the name "Z30-BLE" for two minutes and
 * shows its address; in the second minute it is Z30-QSH, with the data of a Quick Share sender.
 * The fourth trial opens a Bluetooth serial connection to a phone's Quick Share
 * service and announces one picture (quickshare.c), so that the phone asks its user. When the user
 * accepts, the camera joins the Wi-Fi network the phone opens and sends the picture there.
 * With WL_AIRDROP, a separate row runs the AirDrop client over an existing Wi-Fi network.
 * It uses A:\Z30\LINUX\AIRDROP.BIN (tools/airdrop_peer.py) and WIFI.CONF.
 * WL_AWDL replaces that path with AirDrop BLE and a local B31M v1 worker.
 * Only A:\Z30\LINUX\AWDL.BIN is read. There is no LAN fallback.
 *
 * The picture is the one playback shows when Quick Share is chosen in its i menu (PLAYBACK), or the newest JPG
 * (START_CONNECT); the phone is one of up to 7 saved ones (START_PHONES), the first unless chosen.
 *
 *   A:\Z30\PHONE.TXT         one phone per line, its Bluetooth address and a name: 11:22:33:44:55:66 My phone
 *   A:\Z30\LINUX\WIFI.CONF   line 1 network name, line 2 password (as Free Wi-Fi)
 *   A:\Z30\TCPTEST.TXT       address of the PC, e.g. 192.168.1.20:5055
 *
 * The PC runs tools/tcp_test_server.py, which must be listening first: a connect to a
 * silent address holds up the network core until it gives up. Nothing runs at power-on;
 * the first OK on "Start TCP test" creates the task that does the work, because the
 * socket calls wait and must not run in the menu task.
 *
 * Run in place from the card patch. The Quick Share build is PIC. With BearSSL the
 * card loader relocates constant pointers. The shared state is aligned to 64 bytes.
 */
#include "quickshare.h"
#ifdef WL_AIRDROP
#include "airdrop_tls.h"
#endif
#ifdef WL_AWDL
#include "awdl_bcm_rx.h"
#ifdef WL_AWDL_SYNC
#include "awdl_sync_radio.h"
struct rx_trial {
    uint8_t program[RX_PROGRAM_SIZE];
    struct sync_radio box;
    uint8_t formatter[768];
};
#else
#include "awdl_discovery.h"
struct rx_trial {
    uint8_t program[RX_PROGRAM_SIZE];
    struct rx_mailbox box;
    struct awdl_discovery discovery;
    uint8_t scratch[RX_LIMIT];
};
#endif
#endif

/* Stock Thumb functions, Z30 C 1.20. */
#define FILE_SET_PATH   ((void (*)(void *, const char *))0x1033829Fu)
#define FILE_OPEN       ((uint32_t (*)(void *, uint32_t, uint32_t))0x103382A3u)
#define FILE_READ       ((uint32_t (*)(void *, void *, uint32_t, uint32_t *))0x10338415u)
#define FILE_WRITE      ((uint32_t (*)(uint32_t, const void *, uint32_t, uint32_t *))0x102C8A6Bu)
#define FILE_CREATE     0x301u
#define FILE_CLOSE      ((uint32_t (*)(void *))0x1033832Fu)
/* The file service below those, as modules/imu_embedding uses it: a number, below 0 when there is no
 * such file; >= 0; != 0 and the new position. */
#define RAW_OPEN        ((int32_t (*)(const char *, uint32_t, uint32_t))0x102C89C5u)
#define RAW_READ        ((int32_t (*)(int32_t, void *, uint32_t, uint32_t *))0x102C8A3Bu)
#define RAW_SEEK        ((int32_t (*)(int32_t, uint32_t, uint64_t, uint32_t, uint64_t *))0x102C8AC7u)
#define RAW_CLOSE       ((int32_t (*)(int32_t))0x102C89EFu)
/* The stock photo index, as USB transfer (0x10336FA8) and playback walk it. A photo is one number: card
 * << 29, folder << 19, file << 5, kind (0 JPG, 1 NEF, ...). (card, folder, 1) finds the folder before one;
 * (filter, 1, photo) the photo before one, or a folder's last for 0. Both lock the index themselves. */
#define PHOTO_FOLDER    ((uint32_t (*)(uint32_t, uint16_t *, uint32_t))0x10362E11u)
#define PHOTO_STEP      ((uint32_t (*)(const void *, uint32_t, uint32_t *))0x104623F7u)
#define PHOTO_OK        0x04370080u
#define PHOTO_RECORD    ((void *(*)(uint32_t))0x10461E41u)  /* 0 when there is no such photo */
#define PHOTO_PATH      ((const char *(*)(void *))0x104621C9u)
#define PHOTO_RELEASE   ((void (*)(void *))0x10461B21u)
#define BEFORE          1u
#define PHOTO_EXISTS    ((uint32_t (*)(const uint32_t *))0x1046229Bu)
#define PHOTO_SHOWN()   (((uint32_t (*)(uint32_t))0x10465985u)(0x3D10u))   /* what the stock playback i menu works on */
/* The automatic screen-off waits while one of its 7 numbers is held; stock uses 0, 1, 3 and 6. */
#define AWAKE_HOLD      ((void (*)(uint32_t))0x10357623u)
#define AWAKE_RELEASE   ((void (*)(uint32_t))0x1035764Fu)
#define AWAKE_NUMBER    5u
#define MS_CLOCK        (*(volatile uint32_t *)0xC18EB098u)
#define SLEEP_MS        ((void (*)(uint32_t))0x1021994Bu)
#define EVENT_CREATE    ((void (*)(void *, const void *))0x10199D79u)
#define EVENT_POST      ((void (*)(void *, uint32_t))0x10199CDDu)
#define EVENT_DISPATCH  ((void (*)(void *))0x10199C91u)
#define TASK_BUILD      ((int (*)(void *, void (*)(void), const void *))0x10219877u)
#define TASK_START      ((int (*)(void *))0x10199CD7u)

#define WIFI_BOOT       ((uint32_t (*)(void))0x103C7D05u)
#define WIFI_POWER      ((void (*)(uint32_t))0x103C7D23u)
#define WIFI_INIT       ((uint32_t (*)(uint32_t, void *))0x10482CA5u)
#define WIFI_DEINIT     ((uint32_t (*)(void *))0x10482CC5u)
#define WIFI_COUNTRY    ((uint32_t (*)(const char *, int, void *))0x10482DA7u)
#define WIFI_CONNECT    ((uint32_t (*)(const void *, void *))0x10482E09u)
#define WIFI_DISCONNECT ((uint32_t (*)(void *))0x10482E29u)
#define WIFI_NETIF_UP   ((uint32_t (*)(const void *, void *))0x10482E41u)
#define WIFI_AP_START   ((uint32_t (*)(const void *, void *))0x10482CDDu)
#define WIFI_AP_STOP    ((uint32_t (*)(void *))0x10482CFDu)
#define WIFI_OK         2u              /* the request was taken; its callback brings the result */
/* The stock table of Wi-Fi event callbacks, 0x9000..0x900E (0x104821F6 writes it). 0x900E brings the end
 * of a join, 0 when it worked; 0x900B says that DHCP brought an address, 0x900C that the core made one up
 * instead, 0x900D that it has none. */
#define WIFI_EVENTS     ((void (*volatile *)(void))0xC1D80BBCu)
#define EVENT_COUNT     15u

/* The stock wireless manager: requests run in its task and end in its callback(request, 1 = done). */
#define RADIO_ON        ((void (*)(void))0x103C7987u)               /* request 0 */
#define RADIO_OFF       ((void (*)(void))0x103C79A7u)               /* request 1 */
#define RADIO_START     ((void (*)(uint32_t, const void *, const void *))0x103C79C7u)   /* 2: mask, Wi-Fi, Bluetooth */
#define RADIO_STOP      ((void (*)(uint32_t))0x103C79D1u)           /* 3 */
#define RADIO_BLUETOOTH 1u
#define RADIO_WIFI      2u              /* may be added while Bluetooth runs (0x103C7C00) */
#define RADIO_RUNNING   (*(volatile uint8_t *)0xC1811A30u)
#define RADIO_CALLBACK  (*(void (*volatile *)(void))0xC1811A34u)
/* Bluetooth LE requests, in the order of the stock advertiser (0x103B1FEA). */
#define LE_ADDRESS      ((uint32_t (*)(void *, void *))0x104828BDu)                     /* 0x2002 */
#define LE_POWER        ((uint32_t (*)(void *, void *))0x104828DDu)                     /* 0x2003 */
#define LE_ADVERT       ((uint32_t (*)(const void *, uint32_t, void *))0x10482953u)     /* 0x2007 */
#define LE_SCAN_ANSWER  ((uint32_t (*)(const void *, uint32_t, void *))0x10482975u)     /* 0x2008 */
#define LE_PARAMETERS   ((uint32_t (*)(const void *, void *))0x10482997u)               /* 0x2009 */
#define LE_START        ((uint32_t (*)(void *))0x104829B7u)                             /* 0x200A */
#define LE_STOP         ((uint32_t (*)(void *))0x104829CFu)                             /* 0x200B */
/* The stock event callback for 0x5001, "advertising has started" (0x5002: has stopped). */
#define LE_STARTED      (*(void (*volatile *)(void))0xC1D80B5Cu)
#define LE_STOPPED      (*(void (*volatile *)(void))0xC1D80B60u)
/* The network core's own state, only read: its LE requests (flags at +4, +0x10, +0x34, +0x58, +0x78,
 * +0x7C), its advertising flags, and the last answer of the Bluetooth chip (event +8, status +0x14). */
#define CORE_LE         0xC1367460u
#define CORE_ADVERT     0xC136FADCu
#define CORE_CHIP       0xC1372340u
#define CORE_OWN_TYPE   0xC13721C8u     /* byte 1: address type in the advertising command, 1 random */
#define BT_OWN_ADDRESS  ((uint32_t (*)(void *, void *))0x104822ADu)                     /* 0x1002 */
/* Serial port 0 is the stock client port: (port, address, callback) connects, looks the service up and
 * opens its channel; the callback brings 0x1100 and 2 (accepted), event 0x4100 then 0 (connected, about
 * 2 s later) or an error. (port, callback) closes: 0x1102. */
#define SPP_OPEN        ((uint32_t (*)(uint32_t, const void *, void *))0x10482655u)
#define SPP_CLOSE       ((uint32_t (*)(uint32_t, void *))0x10482699u)
/* (port, buffer, size, callback): both end at once with the number of bytes, or below 0. Reading takes
 * what has arrived (0: nothing), writing what fits into the core's buffer. */
#define SPP_READ        ((uint32_t (*)(uint32_t, void *, uint32_t, void *))0x104826B9u)          /* 0x1103 */
#define SPP_WRITE       ((uint32_t (*)(uint32_t, const void *, uint32_t, void *))0x104826DFu)    /* 0x1104 */
#define PIECE_BYTES     1024u
#define NOISE_WORDS     64u
/* The stock callbacks for 0x4000..0x400E (pairing, link) and 0x4100..0x4105 (serial port). */
#define BT_EVENTS       ((void (*volatile *)(void))0xC1D80AD8u)
#define BT_EVENT_COUNT  21u
/* In the network core's program: which service port 0 looks up. Its Bluetooth start reads both. */
#define CORE_QUERY      (*(volatile uint32_t *)0xC1031194u)
#define CORE_QUERY_SIZE (*(volatile uint16_t *)0xC1030F7Au)     /* movs r1, #size */
#define STOCK_QUERY     0xC10D5BCCu
#define STOCK_QUERY_SIZE 0x2112u
/* The end of its connect, and its routine that drops the hardware address of an IP address. */
#define CORE_CONNECT    ((volatile uint32_t *)0xC1093490u)
#define CORE_FORGET     0xC107CF5Fu
#define CORE_PORT       0xC136F4B4u     /* what the start made of them: pointer, size */
#define CONNECT_TRIES   6u
#define LE_DATA_BYTES   30u             /* stock always passes 30 */

#define SOCK_SOCKET     ((int (*)(int, int, int))0x104831E9u)
#define SOCK_BIND       ((int (*)(int, const void *, uint32_t))0x104831FFu)
#define SOCK_LISTEN     ((int (*)(int, int))0x10483227u)
#define SOCK_ACCEPT     ((int (*)(int, void *, uint32_t *))0x1048329Du)
#define SOCK_SELECT     ((int (*)(int, void *, void *, void *, const void *))0x1048355Bu)
#define SOCK_CONNECT    ((int (*)(int, const void *, uint32_t))0x104832D5u)
#define SOCK_SEND       ((int (*)(int, const void *, uint32_t, uint32_t))0x104832FDu)
#define SOCK_RECV       ((int (*)(int, void *, uint32_t, uint32_t))0x104833B5u)
#define SOCK_CLOSE      ((int (*)(int))0x10483443u)
#define SOCK_SETOPT     ((int (*)(int, uint32_t, uint32_t, const void *, uint32_t))0x104834B9u)
#define SOCK_ERRNO      ((int (*)(void))0x10483655u)
#define CACHE_CLEAN     ((void (*)(const void *, uint32_t))0x10204B0Du)
#define CACHE_DISCARD   ((void (*)(void *, uint32_t))0x104836A9u)

#define SOL_SOCKET      0xFFFFu
#define SO_SNDTIMEO     0x1005u
#define SO_RCVTIMEO     0x1006u

#define STATUS_MAX      20u
#define SEND_BYTES      4096u
#define ANSWER_BYTES    12u
/* Copies of the network core's Bluetooth state, for tools/read_ble_dump.py: 4 of 16 + 1536 bytes. */
#define DUMPS           4u
#define DUMP_WORDS      388u
#define ROW_BYTES       24u             /* one line of a menu list */
#define PHONE_ROWS      7u
#define PATH_BYTES      40u
#define CACHE_ALIGNED   __attribute__((aligned(64)))

enum { CMD_START = 0, CMD_RUN = 1, CMD_TASK = 2, CMD_START_AP = 3, CMD_WIFI = 4, CMD_START_BLE = 5, CMD_START_NAME = 6,
       CMD_START_CONNECT = 7, CMD_START_PHONES = 8, CMD_PICK_PHONE = 9, CMD_PLAYBACK = 10,
       CMD_START_AIRDROP = 11, CMD_PLAYBACK_AIRDROP = 12, CMD_START_AWDL_SCAN = 13 };
enum { NOBODY = 0, SEEN = 1, BAD_PASSWORD = 2, JOINED = 3 };

struct state {
    void (*on_event)(uint32_t);         /* +0, +4: stubs made by tcp_test.py, which call */
    void (*task_entry)(void);           /*         tcp_test(CMD_RUN / CMD_TASK, state) */
    uint32_t task_state;                /* 0 not made, 1 running, 2 failed */
    volatile uint32_t busy;
    char status[32];                    /* +16: the menu row's text */
    void (*on_wifi)(void);              /* +48: stub, tcp_test(CMD_WIFI, state, event, result) */
    /* +52: what the menu shows, tcp_test.py has the offsets. The choice, then the list. */
    char phone_text[ROW_BYTES], phone_rows[PHONE_ROWS][ROW_BYTES];
    uint32_t chosen_photo;              /* 0: the newest */
    uint32_t chosen_phone;              /* number of its line */
    uint8_t phones[PHONE_ROWS][6];
    uint32_t phone_count;
    volatile uint32_t listed;           /* the menu can show the list */
    char path[PATH_BYTES], photo_name[ROW_BYTES];
    volatile uint32_t init_result, ap_result;   /* 0 no answer yet, else result + 1 */
    volatile uint32_t phone;            /* how far a phone got */
    volatile uint32_t joined, address;  /* result + 1 of a join; 1 DHCP, 2 made up, 3 none */
    int32_t socket;                     /* to the phone's network, 0 none */
    int32_t photo;                      /* the open file */
    uint32_t photo_size;
    void (*events[EVENT_COUNT])(void);  /* what the event table held */
    uint32_t file[10];
    uint32_t config[7];                 /* core, priority, stack, 0, name[8], 0 */
    uint32_t trial;                     /* the command that started the task */
    volatile uint32_t on_air;           /* 1 after 0x5001 (started), 2 after 0x5002 (stopped) */
    volatile uint32_t answered, answer_result;  /* last radio or LE answer: request + 1, result */
    char text[512];
    uint8_t answer[ANSWER_BYTES];
    /* The stock task object: event at +32, callback at +44, event mask at +48. */
    uint32_t task[32] CACHE_ALIGNED;
    /* Buffers the network core reads and writes: whole cache lines, not on the stack. */
    uint8_t in[64] CACHE_ALIGNED;
    uint8_t addr[64] CACHE_ALIGNED;
    uint32_t timeout[16] CACHE_ALIGNED;
    struct {
        char ssid[36];
        uint32_t security;              /* 0 open, 1 WPA2 */
        char password[68];
    } wifi CACHE_ALIGNED;
    struct {
        uint8_t ip[4], mask[4], dhcp, pad[3];
    } netif CACHE_ALIGNED;
    /* What the network core's access point handler (0xC107182A) reads. */
    struct {
        uint8_t channel, r1[3];         /* 1..11 */
        uint32_t security;              /* 0 open, else WPA2 */
        char ssid[36];
        char password[68];
        uint8_t ip[4], mask[4], dhcp_first[4], dhcp, r2[3];
    } ap CACHE_ALIGNED;
    uint32_t ready[16] CACHE_ALIGNED;   /* select: one bit per socket */
    uint32_t length[16] CACHE_ALIGNED;
    /* Bluetooth LE: each in its own cache lines, the network core reads and writes them. */
    uint8_t le_address[64] CACHE_ALIGNED;
    uint8_t le_power[64] CACHE_ALIGNED;
    uint8_t le_advert[64] CACHE_ALIGNED;
    uint8_t le_scan[64] CACHE_ALIGNED;
    struct {
        uint8_t kind, own_address, r1, channels;
        uint16_t fast_min, fast_max;    /* 0.625 ms */
        uint32_t fast_ms;
        uint16_t slow_min, slow_max;
        uint32_t slow_ms, r2[2];
    } le_parameters CACHE_ALIGNED;
    char le_name[64] CACHE_ALIGNED;
    uint8_t phone_address[64] CACHE_ALIGNED;
    uint8_t query[64] CACHE_ALIGNED;    /* read by the network core */
    uint32_t forget[16] CACHE_ALIGNED;  /* run by it, see forget_old_addresses */
    uint32_t forgot[16] CACHE_ALIGNED;  /* written by it: how often, last result (0 dropped one) */
    void (*bt_events[BT_EVENT_COUNT])(void);
    uint32_t log_count;
    volatile uint32_t closed;           /* the phone's side ended the connection */
    uint32_t stuck;                     /* a request never ended: no other one may follow */
    uint32_t noise_count, noise[NOISE_WORDS];       /* cycle counter at every Bluetooth event */
    union {
        struct quickshare share;
#ifdef WL_AIRDROP
        struct ad_session air;
#ifdef WL_AWDL
        uint8_t scan_memory[sizeof(struct rx_trial) + 63];
#endif
#endif
    };
    uint8_t piece[PIECE_BYTES] CACHE_ALIGNED;       /* written by the network core only */
    uint8_t out[SEND_BYTES] CACHE_ALIGNED;
    uint32_t dump[DUMPS][DUMP_WORDS] CACHE_ALIGNED;
};
_Static_assert(sizeof(struct state) == 74432, "STATE_BYTES in features/research/tcp_test.py");

static void no_callback(void *arg) {
    (void)arg;
}

/* "TEXT" or "TEXT number". */
static void status(struct state *s, const char *text, int32_t number, int show) {
    char digits[12];
    uint32_t at = 0, n = 0;
    uint32_t v = number < 0 ? 0u - (uint32_t)number : (uint32_t)number;
    while (text[at] && at < STATUS_MAX) {
        s->status[at] = text[at];
        ++at;
    }
    if (show) {
        if (at < STATUS_MAX) s->status[at++] = ' ';
        if (number < 0 && at < STATUS_MAX) s->status[at++] = '-';
        do {
            digits[n++] = (char)('0' + v % 10u);
            v /= 10u;
        } while (v);
        while (n && at < STATUS_MAX) s->status[at++] = digits[--n];
    }
    s->status[at] = 0;
}

static uint32_t crc32(const uint8_t *data, uint32_t size) {
    uint32_t crc = 0xFFFFFFFFu;
    while (size--) {
        crc ^= *data++;
        for (uint32_t bit = 0; bit < 8u; ++bit) crc = crc >> 1 ^ (0xEDB88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

static uint32_t read_config(struct state *s, const char *path, void *out, uint32_t capacity) {
    uint32_t got = 0;
    for (uint32_t i = 0; i < 10u; ++i) s->file[i] = 0;
    s->file[2] = 0xFFFFFFFFu;
    FILE_SET_PATH(s->file, path);
    FILE_OPEN(s->file, 0u, 0u);
    if ((int32_t)s->file[2] < 0) return 0;
    FILE_READ(s->file, out, capacity, &got);
    FILE_CLOSE(s->file);
    return got < capacity ? got : 0;
}

static uint32_t read_text(struct state *s, const char *path) {
    uint32_t got = read_config(s, path, s->text, sizeof(s->text) - 1u);
    s->text[got] = 0;
    return got;
}

/* Copy one line; 0 when it does not fit. */
static int take_line(const char **at, char *out, uint32_t size) {
    const char *p = *at;
    uint32_t n = 0;
    while (*p && *p != '\r' && *p != '\n') {
        if (n + 1u >= size) return 0;
        out[n++] = *p++;
    }
    out[n] = 0;
    if (*p == '\r') ++p;
    if (*p == '\n') ++p;
    *at = p;
    return 1;
}

static int read_wifi(struct state *s) {
    const char *p = s->text;
    if (!read_text(s, "A:\\Z30\\LINUX\\WIFI.CONF")) return 0;
    if (!take_line(&p, s->wifi.ssid, 33u) || !take_line(&p, s->wifi.password, 65u)) return 0;
    s->wifi.security = s->wifi.password[0] ? 1u : 0u;
    s->netif.dhcp = 1u;
    return s->wifi.ssid[0] != 0;
}

/* "a.b.c.d:port" into the 16-byte address the network core expects. */
static int read_address(struct state *s) {
    const char *p = s->text;
    uint32_t value[5];
    if (!read_text(s, "A:\\Z30\\TCPTEST.TXT")) return 0;
    for (uint32_t i = 0; i < 5u; ++i) {
        uint32_t v = 0, digits = 0;
        while (*p >= '0' && *p <= '9' && digits < 5u) {
            v = v * 10u + (uint32_t)(*p++ - '0');
            ++digits;
        }
        if (!digits || v > (i < 4u ? 255u : 65535u)) return 0;
        if (i < 4u && *p++ != (i < 3u ? '.' : ':')) return 0;
        value[i] = v;
    }
    if (!value[4]) return 0;
    s->addr[0] = 16u;
    s->addr[1] = 2u;                     /* IPv4 */
    s->addr[2] = (uint8_t)(value[4] >> 8);
    s->addr[3] = (uint8_t)value[4];
    for (uint32_t i = 0; i < 4u; ++i) s->addr[4u + i] = (uint8_t)value[i];
    return 1;
}

static int wifi_up(struct state *s) {
    uint32_t rc = 0;
    status(s, "Wi-Fi start", 0, 0);
    WIFI_BOOT();
    rc = WIFI_COUNTRY("US", -1, (void *)no_callback);
    if (rc != WIFI_OK) {
        status(s, "Fail: country", (int32_t)rc, 1);
        return 0;
    }
    SLEEP_MS(100u);
    rc = WIFI_INIT(0u, (void *)no_callback);
    if (rc != WIFI_OK) {
        status(s, "Fail: init", (int32_t)rc, 1);
        return 0;
    }
    status(s, "Wi-Fi join", 0, 0);
    for (uint32_t i = 0; i < 24u; ++i) {
        SLEEP_MS(250u);
        rc = WIFI_CONNECT(&s->wifi, (void *)no_callback);
        if (rc == WIFI_OK) break;
    }
    if (rc != WIFI_OK) {
        status(s, "Fail: join", (int32_t)rc, 1);
        return 0;
    }
    for (uint32_t i = 0; i < 32u; ++i) {
        SLEEP_MS(250u);
        rc = WIFI_NETIF_UP(&s->netif, (void *)no_callback);
        if (rc == WIFI_OK) break;
    }
    if (rc != WIFI_OK) {
        status(s, "Fail: address", (int32_t)rc, 1);
        return 0;
    }
    status(s, "Wi-Fi DHCP", 0, 0);
    SLEEP_MS(4000u);
    return 1;
}

static void wifi_down(void) {
    WIFI_DISCONNECT((void *)no_callback);
    SLEEP_MS(200u);
    WIFI_DEINIT((void *)no_callback);
    SLEEP_MS(200u);
    WIFI_POWER(0u);
}

static void exchange(struct state *s, int fd) {
    uint32_t done = 0, crc = crc32(s->out, SEND_BYTES);
    int rc;
    status(s, "Connecting", 0, 0);
    rc = SOCK_CONNECT(fd, s->addr, 16u);
    if (rc != 0) {
        status(s, "Fail: connect", SOCK_ERRNO(), 1);
        return;
    }
    status(s, "Sending", 0, 0);
    while (done < SEND_BYTES) {
        rc = SOCK_SEND(fd, s->out + done, SEND_BYTES - done, 0u);
        if (rc <= 0 || (uint32_t)rc > SEND_BYTES - done) {
            status(s, "Fail: send", rc, 1);
            return;
        }
        done += (uint32_t)rc;
    }
    status(s, "Wait answer", 0, 0);
    done = 0;
    while (done < ANSWER_BYTES) {
        /* Always receive at the start of the cache line, then move the bytes. */
        rc = SOCK_RECV(fd, s->in, ANSWER_BYTES - done, 0u);
        if (rc <= 0 || (uint32_t)rc > ANSWER_BYTES - done) {
            status(s, "Fail: receive", rc, 1);
            return;
        }
        CACHE_DISCARD(s->in, sizeof(s->in));
        for (int i = 0; i < rc; ++i) s->answer[done++] = s->in[i];
        if (done == ANSWER_BYTES) {
            uint32_t back = (uint32_t)s->answer[8] | (uint32_t)s->answer[9] << 8 |
                            (uint32_t)s->answer[10] << 16 | (uint32_t)s->answer[11] << 24;
            static const char magic[8] = {'W', 'L', 'T', 'C', 'P', 'O', 'K', '1'};
            for (uint32_t i = 0; i < 8u; ++i) {
                if (s->answer[i] != (uint8_t)magic[i]) {
                    status(s, "Fail: answer", 0, 0);
                    return;
                }
            }
            if (back != crc) {
                status(s, "Fail: data", 0, 0);
                return;
            }
        }
    }
    status(s, "OK: 4096 bytes", 0, 0);
}

static uint32_t copy(char *out, const char *text) {
    uint32_t n = 0;
    while (text[n]) {
        out[n] = text[n];
        ++n;
    }
    return n;
}

/* One browser: 1 when it got the page. Browsers also open connections they never use. */
static int answer_browser(struct state *s, int fd) {
    static const char page[] =
        "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 59\r\nConnection: close\r\n\r\n"
        "<h1>Z30 hotspot works</h1><p>This page is from the camera.\n";
    uint32_t done = 0, size;
    int rc;
    s->timeout[0] = 3u;
    SOCK_SETOPT(fd, SOL_SOCKET, SO_SNDTIMEO, s->timeout, 16u);
    SOCK_SETOPT(fd, SOL_SOCKET, SO_RCVTIMEO, s->timeout, 16u);
    rc = SOCK_RECV(fd, s->out, SEND_BYTES, 0u);
    if (rc <= 0) return 0;
    size = copy((char *)s->out, page);
    while (done < size) {
        rc = SOCK_SEND(fd, s->out + done, size - done, 0u);
        if (rc <= 0 || (uint32_t)rc > size - done) return 0;
        done += (uint32_t)rc;
    }
    SLEEP_MS(500u);
    return 1;
}

/* The connection trial keeps every event in the space of the state copies. */
static void log_event(struct state *s, uint32_t event, uint32_t a, uint32_t b) {
    uint32_t n = s->log_count, *out = &s->dump[0][4u + 4u * n];
    if (4u * n + 8u > DUMPS * DUMP_WORDS) return;
    out[0] = MS_CLOCK;
    out[1] = event;
    out[2] = a;
    out[3] = b;
    s->log_count = n + 1u;
}

static uint32_t cycles(void) {
    uint32_t v;
    __asm__ volatile("mrc p15,0,%0,c9,c13,0" : "=r"(v));
    return v;
}

/* Init, hotspot and phone events, from the task that receives the network core's messages. */
static void wifi_event(struct state *s, uint32_t event, uint32_t result, uint32_t more) {
    if (s->trial == CMD_START_CONNECT) {
        uint32_t *word = &s->noise[s->noise_count++ % NOISE_WORDS];
        *word = (*word << 7 | *word >> 25) ^ cycles();
        /* Reads and writes are too many; quickshare.c notes the frames. */
        if (event != 0x1103u && event != 0x1104u && event != 0x4102u && event != 0x4103u &&
            event != 0x4104u) log_event(s, event, result, more);
    }
    if (event == 0x4101u) s->closed = 1u;
    if (event < 4u || event == 0x1002u || event == 0x1100u || (event >= 0x1102u && event <= 0x1104u) || (event >= 0x2000u && event < 0x2100u) ||
        (event >= 0x700Du && event <= 0x700Fu)) {
        s->answer_result = result;
        __asm__ volatile("dmb sy");
        s->answered = event + 1u;
    }
    if (event == 0x5001u || event == 0x5002u) s->on_air = event - 0x5000u;
    if (event == 0x4100u) s->init_result = result + 1u;
    if (event == 0x7000u) s->init_result = result + 1u;
    if (event == 0x7002u) s->ap_result = result + 1u;
    if (event == 0x900Eu) s->joined = result + 1u;
    if (event >= 0x900Bu && event <= 0x900Du) s->address = event - 0x900Au;
    if (event == 0x9003u) s->phone = SEEN;
    if (event == 0x9008u) s->phone = BAD_PASSWORD;
    if (event == 0x9009u) s->phone = JOINED;
}

/* 1 when the request succeeded; the status says why not. */
static int wait_result(struct state *s, volatile uint32_t *result, const char *failed) {
    for (uint32_t i = 0; i < 100u && !*result; ++i) SLEEP_MS(100u);
    if (*result == 1u) return 1;
    status(s, failed, *result ? (int32_t)(*result - 1u) : -1, 1);
    return 0;
}

static void serve(struct state *s, int fd) {
    int rc;
    for (uint32_t i = 0; i < 16u; ++i) s->addr[i] = 0;
    s->addr[0] = 16u;
    s->addr[1] = 2u;
    s->addr[2] = 5055u >> 8;
    s->addr[3] = 5055u & 0xFFu;
    if (fd < 1 || fd > 32 || SOCK_BIND(fd, s->addr, 16u) != 0) {
        status(s, "Fail: bind", SOCK_ERRNO(), 1);
        return;
    }
    if (SOCK_LISTEN(fd, 4) != 0) {
        status(s, "Fail: listen", SOCK_ERRNO(), 1);
        return;
    }
    /* Two minutes by the clock, in turns of 5 s, so that the row shows the time left. */
    for (uint32_t start = MS_CLOCK, gone = 0; gone < 120000u; gone = MS_CLOCK - start) {
        status(s, s->phone == JOINED ? "Joined" : s->phone == BAD_PASSWORD ? "Bad password" :
                  s->phone == SEEN ? "Phone seen" : "On air", (int32_t)(120u - gone / 1000u), 1);
        /* Socket numbers start at 1 and take bit number - 1 (0xC1094D4E, 0xC1094904). A bit of a
         * socket that does not exist makes select return at once. */
        s->ready[0] = 1u << (uint32_t)(fd - 1);
        s->timeout[0] = 5u;
        CACHE_CLEAN(s->ready, 64u);
        rc = SOCK_SELECT(fd, s->ready, 0, 0, s->timeout);
        if (rc < 0) {
            status(s, "Fail: select", rc, 1);
            return;
        }
        if (rc == 0) {
            SLEEP_MS(100u);
            continue;
        }
        s->length[0] = 16u;
        CACHE_CLEAN(s->length, 64u);
        rc = SOCK_ACCEPT(fd, s->in, s->length);
        if (rc < 0) {
            status(s, "Fail: accept", SOCK_ERRNO(), 1);
            return;
        }
        int served = answer_browser(s, rc);
        SOCK_CLOSE(rc);
        if (served) {
            status(s, "OK: page sent", 0, 0);
            return;
        }
    }
    status(s, s->phone == JOINED ? "No page, joined" : s->phone == BAD_PASSWORD ? "No page, password" :
              s->phone == SEEN ? "No page, seen" : "No page, no phone", 0, 0);
}

static void run_hotspot(struct state *s) {
    static const uint8_t net[13] = {192, 168, 49, 1, 255, 255, 255, 0, 192, 168, 49, 2, 1};
    uint32_t rc = 0;
    int fd;
    for (uint32_t i = 0; i < sizeof(s->ap); ++i) ((uint8_t *)&s->ap)[i] = 0;
    s->ap.channel = 6u;
    s->ap.security = 1u;
    copy(s->ap.ssid, "Z30-TEST");
    copy(s->ap.password, "z30camera");       /* the trial closes the hotspot by itself */
    for (uint32_t i = 0; i < sizeof(net); ++i) ((uint8_t *)&s->ap)[112u + i] = net[i];
    status(s, "Hotspot start", 0, 0);
    s->init_result = s->ap_result = s->phone = 0;
    for (uint32_t i = 0; i < EVENT_COUNT; ++i) {
        s->events[i] = WIFI_EVENTS[i];
        WIFI_EVENTS[i] = s->on_wifi;
    }
    WIFI_BOOT();
    SLEEP_MS(100u);
    /* Mode 1: as stock for its own hotspot, 2.4 GHz and no country request. */
    rc = WIFI_INIT(1u, (void *)s->on_wifi);
    if (rc != WIFI_OK) {
        status(s, "Fail: init", (int32_t)rc, 1);
    } else if (wait_result(s, &s->init_result, "Fail: init result")) {
        for (uint32_t i = 0; i < 24u; ++i) {
            SLEEP_MS(250u);
            rc = WIFI_AP_START(&s->ap, (void *)s->on_wifi);
            if (rc == WIFI_OK) break;
        }
        if (rc != WIFI_OK) {
            status(s, "Fail: hotspot", (int32_t)rc, 1);
        } else if (wait_result(s, &s->ap_result, "Fail: air result")) {
            fd = SOCK_SOCKET(2, 1, 0);
            if (fd < 0) {
                status(s, "Fail: socket", SOCK_ERRNO(), 1);
            } else {
                serve(s, fd);
                SOCK_CLOSE(fd);
            }
            WIFI_AP_STOP((void *)no_callback);
            SLEEP_MS(500u);
        }
    }
    WIFI_DEINIT((void *)no_callback);
    SLEEP_MS(200u);
    WIFI_POWER(0u);
    for (uint32_t i = 0; i < EVENT_COUNT; ++i) WIFI_EVENTS[i] = s->events[i];
}

static void run_test(struct state *s) {
    int fd;
    status(s, "Reading files", 0, 0);
    if (!read_address(s)) {
        status(s, "Fail: TCPTEST", 0, 0);
        return;
    }
    if (!read_wifi(s)) {
        status(s, "Fail: WIFI", 0, 0);
        return;
    }
    for (uint32_t i = 0; i < SEND_BYTES; ++i) s->out[i] = (uint8_t)(i * 7u + (i >> 8));
    if (wifi_up(s)) {
        fd = SOCK_SOCKET(2, 1, 0);
        if (fd < 0) {
            status(s, "Fail: socket", SOCK_ERRNO(), 1);
        } else {
            s->timeout[0] = 10u;         /* seconds; the rest of the 16 bytes stays 0 */
            if (SOCK_SETOPT(fd, SOL_SOCKET, SO_SNDTIMEO, s->timeout, 16u) != 0 ||
                SOCK_SETOPT(fd, SOL_SOCKET, SO_RCVTIMEO, s->timeout, 16u) != 0) {
                status(s, "Fail: timeout", SOCK_ERRNO(), 1);
            } else {
                exchange(s, fd);
            }
            SOCK_CLOSE(fd);
        }
    }
    wifi_down();
}

static int make_task(struct state *s) {
    static const char name[8] = "WL-TCP";
    if (s->task_state) return s->task_state == 1u;
    s->task_state = 2u;
    s->config[0] = 1u;
    s->config[1] = 32u;
    s->config[2] = 16384u;
    for (uint32_t i = 0; i < 8u; ++i) ((char *)&s->config[4])[i] = name[i];
    EVENT_CREATE(&s->task[8], &s->config[4]);
    if ((int32_t)s->task[8] <= 0) return 0;
    s->task[11] = (uint32_t)s->on_event;
    s->task[12] = 1u;
    if (TASK_BUILD(s->task, s->task_entry, s->config) != 0 || (int32_t)s->task[0] <= 0) return 0;
    if (TASK_START(s->task) != 0) return 0;
    s->task_state = 1u;
    return 1;
}

/* Waits for the answer to one request, up to a minute: stock tries three times to start Bluetooth.
 * The number after a failure: -2 not taken, -1 no answer, else the result. */
static int answered(struct state *s, uint32_t taken, uint32_t request, uint32_t good, const char *failed) {
    for (uint32_t i = 0; taken == WIFI_OK && i < 1200u && s->answered != request + 1u; ++i) SLEEP_MS(50u);
    if (s->answered == request + 1u && s->answer_result == good) {
        s->answered = 0;
        return 1;
    }
    status(s, failed, taken != WIFI_OK ? -2 : s->answered == request + 1u ? (int32_t)s->answer_result : -1, 1);
    s->answered = 0;
    return 0;
}

static uint32_t core_word(uint32_t address) {
    CACHE_DISCARD((void *)(address & ~63u), 64u);
    return *(volatile uint32_t *)address;
}

static void save(struct state *s, uint32_t size) {
    uint32_t got = 0;
    CACHE_CLEAN(s->dump, size);
    for (uint32_t i = 0; i < 10u; ++i) s->file[i] = 0;
    s->file[2] = 0xFFFFFFFFu;
    FILE_SET_PATH(s->file, "A:\\Z30\\L1DUMP.BIN");
    FILE_OPEN(s->file, FILE_CREATE, 0u);
    if ((int32_t)s->file[2] < 0) return;
    FILE_WRITE(s->file[2], s->dump, size, &got);
    FILE_CLOSE(s->file);
}

/* Keeps copy N of the core's LE state and writes all copies of this start to the card. */
static void dump(struct state *s, uint32_t n) {
    static const uint32_t regions[4][2] = {{0xC1367400u, 320u}, {0xC136F9C0u, 576u}, {0xC1372180u, 576u}, {0xC1370FC0u, 64u}};
    uint32_t *out = s->dump[n];
    *out++ = 0x31454C42u;               /* "BLE1" */
    *out++ = n;
    *out++ = MS_CLOCK;
    *out++ = s->on_air;
    for (uint32_t r = 0; r < 4u; ++r) {
        const volatile uint32_t *from = (const volatile uint32_t *)regions[r][0];
        CACHE_DISCARD((void *)regions[r][0], regions[r][1]);
        for (uint32_t i = 0; i < regions[r][1] / 4u; ++i) *out++ = from[i];
    }
    save(s, sizeof(s->dump));
}

static uint32_t hex(char *out, uint32_t value, uint32_t digits) {
    for (uint32_t i = 0; i < digits; ++i) out[i] = "0123456789ABCDEF"[(value >> (4u * (digits - 1u - i))) & 15u];
    return digits;
}

/* "Off PP AAAA EEEE SS": requests still waiting (1 address, 2 data, 4 name, 8 parameters, 16 start,
 * 32 started), the core's advertising flags, and the chip's last event and status. */
static void core_state(struct state *s) {
    static const uint8_t flags[6] = {0x04, 0x10, 0x34, 0x58, 0x78, 0x7C};
    uint32_t waiting = 0, at = 4;
    for (uint32_t i = 0; i < sizeof(flags); ++i) if (core_word(CORE_LE + flags[i])) waiting |= 1u << i;
    copy(s->status, "Off ");
    at += hex(s->status + at, waiting, 2u);
    s->status[at++] = ' ';
    at += hex(s->status + at, core_word(CORE_ADVERT + 0x3Cu), 4u);
    s->status[at++] = ' ';
    at += hex(s->status + at, core_word(CORE_CHIP + 8u), 4u);
    s->status[at++] = ' ';
    at += hex(s->status + at, core_word(CORE_CHIP + 0x14u), 2u);
    s->status[at] = 0;
}

/* Flags and a name; the same name in the scan response, or there the Quick Share sender's service
 * data FE2C, as rquickshare (core_lib/src/hdl/blea.rs) sends it. */
static void name_advert(struct state *s, int quick_share) {
#ifdef WL_AWDL
    if (s->trial == CMD_START_AIRDROP || s->trial == CMD_START_BLE || s->trial == CMD_START_AWDL_SCAN) {
        /* D17, 27 meaningful bytes. The stock API takes 30, zero padded. */
        static const uint8_t air[64] = {2, 1, 6, 0x17, 0xff, 0x4c, 0, 5, 0x12, [17] = 1};
        for (uint32_t i = 0; i < 64u; ++i) {
            s->le_advert[i] = air[i];
            s->le_scan[i] = 0;
        }
#ifdef WL_AWDL_SYNC
        if (s->trial == CMD_START_AWDL_SCAN) s->le_advert[2] = 0x1a; /* Z fc D14/D15 live profile */
#endif
        return;
    }
#endif
    static const uint8_t wake[28] = {27, 0x16, 0x2C, 0xFE, 252, 18, 142, 1, 66, 0, 0, 0, 0, 0,
                                       0, 0, 0, 0, 191, 45, 91, 160, 225, 216, 117, 36, 202, 0};
    static const uint8_t names[2][12] = {{2, 0x01, 0x06, 8, 0x09, 'Z', '3', '0', '-', 'B', 'L', 'E'},
                                         {2, 0x01, 0x06, 8, 0x09, 'Z', '3', '0', '-', 'Q', 'S', 'H'}};
    const uint8_t *advert = names[quick_share];
    for (uint32_t i = 0; i < 64u; ++i) {
        s->le_advert[i] = i < 12u ? advert[i] : 0u;
        s->le_scan[i] = quick_share ? (i < sizeof(wake) ? wake[i] : 0u) : i < 9u ? advert[i + 3u] : 0u;
    }
}

/* Changes what is on the air without stopping it. */
static int replace_advert(struct state *s, int quick_share) {
    void *cb = (void *)s->on_wifi;
    name_advert(s, quick_share);
    s->answered = 0;
    return answered(s, LE_ADVERT(s->le_advert, LE_DATA_BYTES, cb), 0x2007u, 0, "Fail: data") &&
           answered(s, LE_SCAN_ANSWER(s->le_scan, LE_DATA_BYTES, cb), 0x2008u, 0, "Fail: name") &&
           answered(s, LE_START(cb), 0x200Au, 2u, "Fail: start");
}

static int advertise(struct state *s, int quick_share) {
    void *cb = (void *)s->on_wifi;
    static const uint8_t address[6] = {0xC3, 0x5A, 0x30, 0x01, 0x7E, 0xC3};
    name_advert(s, quick_share);
    for (uint32_t i = 0; i < 64u; ++i) {
        s->le_address[i] = i < sizeof(address) ? address[i] : 0u;
        s->le_power[i] = 0;
        ((uint8_t *)&s->le_parameters)[i % sizeof(s->le_parameters)] = 0;
    }
    /* The values of the stock advertiser (0x103B2FCA): 30 s fast, then a second interval without a
     * limit; stock has 1 s there, this has 100 ms, which a phone finds sooner. */
    s->le_parameters.own_address = 2u;
    s->le_parameters.channels = 7u;
    s->le_parameters.fast_min = 48u;
    s->le_parameters.fast_max = 96u;
    s->le_parameters.fast_ms = 30000u;
    s->le_parameters.slow_min = 160u;
    s->le_parameters.slow_max = 240u;
    s->le_parameters.slow_ms = 0xFFFFFFFFu;
    /* The stock wrapper drops the address from the cache before it asks: write it out first. */
    CACHE_CLEAN(s->le_address, 64u);
    CACHE_CLEAN(s->le_power, 64u);
    if (!(answered(s, LE_ADDRESS(s->le_address, cb), 0x2002u, 0, "Fail: address") &&
           answered(s, LE_POWER(s->le_power, cb), 0x2003u, 0, "Fail: power") &&
           answered(s, LE_SCAN_ANSWER(s->le_scan, LE_DATA_BYTES, cb), 0x2008u, 0, "Fail: name") &&
           answered(s, LE_ADVERT(s->le_advert, LE_DATA_BYTES, cb), 0x2007u, 0, "Fail: data") &&
           answered(s, LE_PARAMETERS(&s->le_parameters, cb), 0x2009u, 0, "Fail: params") &&
           answered(s, LE_START(cb), 0x200Au, 2u, "Fail: start"))) return 0;
    /* 2 = the core still has to hand everything to the chip. Stock waits 30 s for 0x5001. */
    status(s, "Wait for radio", 0, 0);
    for (uint32_t i = 0; i < 600u && !s->on_air; ++i) SLEEP_MS(50u);
    if (s->on_air) return 1;
    core_state(s);
    return 0;
}

#ifndef WL_AWDL
/* "On NNN AABBCCDDEEFF" (QS with the Quick Share data): seconds left and the address as phones show it. */
static void show_on_air(struct state *s, const char *what, const uint8_t *address, uint32_t left) {
    uint32_t at = 0;
    status(s, what, (int32_t)left, 1);
    while (s->status[at]) ++at;
    s->status[at++] = ' ';
    for (uint32_t i = 6; i--;) at += hex(s->status + at, address[i], 2u);
    s->status[at] = 0;
}

static void on_air(struct state *s) {
    uint8_t address[6];
    int random = ((core_word(CORE_OWN_TYPE) >> 8) & 1u) != 0;
    for (uint32_t i = 0; i < 6u; ++i) address[i] = s->le_address[5u - i];     /* sent first byte first */
    if (!random) {
        /* The camera's own Bluetooth address; the stock call fills the buffer. */
        s->answered = 0;
        if (BT_OWN_ADDRESS(s->le_power, (void *)s->on_wifi) == WIFI_OK)
            for (uint32_t i = 0; i < 100u && s->answered != 0x1003u; ++i) SLEEP_MS(50u);
        CACHE_DISCARD(s->le_power, 64u);
        for (uint32_t i = 0; i < 6u; ++i) address[i] = s->le_power[i];
    }
    dump(s, 2);
    for (uint32_t start = MS_CLOCK, gone = 0, quick_share = 0; gone < 120000u; gone = MS_CLOCK - start) {
        if (gone > 60000u && !quick_share) {        /* second minute: with the Quick Share data */
            quick_share = 1;
            if (!replace_advert(s, 1)) break;
            SLEEP_MS(1000u);
            dump(s, 3);
        }
        if (s->on_air == 2u) {
            status(s, "Stopped after", (int32_t)(gone / 1000u), 1);
            return;
        }
        show_on_air(s, quick_share ? "QS" : "On", address, 120u - gone / 1000u);
        SLEEP_MS(1000u);
    }
    if (s->status[0] != 'F') status(s, "OK: advert sent", 0, 0);
    LE_STOP((void *)s->on_wifi);
    SLEEP_MS(500u);
}

#endif
static void copy_row(char *out, const char *row) {
    for (uint32_t i = 0; i < ROW_BYTES; ++i) out[i] = row[i];
}

/* "11:22:33:44:55:66 My phone"; the separators may be missing. A name the menu cannot write in ASCII
 * gets a '?' for each other character; without a name the row shows the address. */
static int read_phone(const char **at, uint8_t *address, char *name) {
    const char *p = *at, *first = p;
    uint32_t size = 0;
    for (uint32_t n = 0; n < 12u; ++p) {
        uint32_t c = (uint8_t)*p, v;
        if (c >= '0' && c <= '9') v = c - '0';
        else if ((c | 32u) >= 'a' && (c | 32u) <= 'f') v = (c | 32u) - 'a' + 10u;
        else if (n && !(n & 1u) && (c == ':' || c == '-') && p[1] != (char)c) continue;
        else return 0;
        address[n / 2u] = (uint8_t)(address[n / 2u] << 4 | v);
        ++n;
    }
    if (*p && *p != '\r' && *p != '\n' && *p != ' ' && *p != '\t') return 0;
    while (*p == ' ' || *p == '\t') ++p;
    if (*p && *p != '\r' && *p != '\n') first = p;
    for (p = first; *p && *p != '\r' && *p != '\n'; ++p) {
        uint32_t c = (uint8_t)*p;
        if (size < STATUS_MAX && (c & 0xC0u) != 0x80u) name[size++] = c < ' ' || c > '~' ? '?' : (char)c;
    }
    name[size] = 0;
    *at = p;
    return 1;
}

/* How many phones the file has, 0 when a line is wrong. */
static uint32_t read_phones(struct state *s) {
    const char *p = s->text;
    uint32_t n = 0;
    s->phone_count = 0;
    for (uint32_t i = 0; i < sizeof(s->phone_rows); ++i) ((char *)s->phone_rows)[i] = 0;
    if (!read_text(s, "A:\\Z30\\PHONE.TXT")) return 0;
    if (p[0] == (char)0xEF && p[1] == (char)0xBB && p[2] == (char)0xBF) p += 3;    /* an editor's mark */
    for (;;) {
        while (*p == '\r' || *p == '\n' || *p == ' ') ++p;
        if (!*p || n == PHONE_ROWS) break;
        if (!read_phone(&p, s->phones[n], s->phone_rows[n])) {
            for (uint32_t i = 0; i < sizeof(s->phone_rows); ++i) ((char *)s->phone_rows)[i] = 0;
            return 0;
        }
        ++n;
    }
    s->phone_count = n;
    if (s->chosen_phone >= n) s->chosen_phone = 0;
    if (n) copy_row(s->phone_text, s->phone_rows[s->chosen_phone]);
    return n;
}

/* Port 0 looks up Quick Share instead of the serial port service, or again what stock has. Only
 * between the chip's start and Bluetooth's, and only over the words that belong there. */
static int set_query(struct state *s, int quick_share) {
    static const uint8_t query[26] = {
        0x35, 17, 0x1C, 0xA8, 0x2E, 0xFA, 0x21, 0xAE, 0x5C, 0x3D, 0xDE, 0x9B, 0xBC, 0xF1, 0x6D, 0xA7, 0xB1, 0x6C, 0x5A,
        0x00, 0x64, 0x35, 0x03, 0x09, 0x00, 0x04};     /* that service; 100 bytes; attribute 4, its channel */
    uint32_t pointer = (uint32_t)s->query, size = 0x2100u + sizeof(query);
    CACHE_DISCARD((void *)((uint32_t)&CORE_QUERY & ~63u), 64u);
    CACHE_DISCARD((void *)((uint32_t)&CORE_QUERY_SIZE & ~63u), 64u);
    if (CORE_QUERY != (quick_share ? STOCK_QUERY : pointer) ||
        CORE_QUERY_SIZE != (quick_share ? STOCK_QUERY_SIZE : size)) return 0;
    for (uint32_t i = 0; i < sizeof(query); ++i) s->query[i] = query[i];
    CACHE_CLEAN(s->query, 64u);
    CORE_QUERY = quick_share ? pointer : STOCK_QUERY;
    CORE_QUERY_SIZE = (uint16_t)(quick_share ? size : STOCK_QUERY_SIZE);
    CACHE_CLEAN((const void *)((uint32_t)&CORE_QUERY & ~63u), 64u);
    CACHE_CLEAN((const void *)((uint32_t)&CORE_QUERY_SIZE & ~63u), 64u);
    return 1;
}

/* The phone opens each network with a new hardware address and the same IP address, and the network
 * core goes on calling the old one for 20 minutes, also after it left. So its connect forgets the
 * address first, with its own routine: its last eight bytes before the protocol's connect go to
 * `forget`, which does them afterwards. Stays until the core's program is loaded again. */
static int forget_old_addresses(struct state *s) {
    static const uint16_t forget[18] = {
        0xB508, 0xA802, 0x4B07, 0x4798,     /* push {r3, lr}; add r0, sp, #8; ldr r3, =CORE_FORGET; blx r3 */
        0x4907, 0x680A, 0x3201, 0x600A, 0x6048,     /* ldr r1, =s->forgot; ++r1[0]; r1[1] = r0 */
        0xBC08, 0xBC01,                     /* pop {r3}; pop {r0} */
        0x68A8, 0x2104, 0x466A, 0x47A0,     /* the eight bytes: ldr r0, [r5, #8]; movs r1, #4; mov r2, sp; blx r4 */
        0x4903, 0x4708, 0xBF00};            /* ldr r1, =after them; bx r1 */
    uint32_t code = (uint32_t)s->forget | 1u;
    CACHE_DISCARD((void *)((uint32_t)CORE_CONNECT & ~63u), 64u);
    if (CORE_CONNECT[0] != 0x47084900u || CORE_CONNECT[1] != code) {
        if (CORE_CONNECT[0] != 0x210468A8u || CORE_CONNECT[1] != 0x47A0466Au) return 0;
        for (uint32_t i = 0; i < 9u; ++i) s->forget[i] = forget[2u * i] | (uint32_t)forget[2u * i + 1u] << 16;
        s->forget[9] = CORE_FORGET;
        s->forget[10] = (uint32_t)s->forgot;
        s->forget[11] = ((uint32_t)CORE_CONNECT + 8u) | 1u;
        s->forgot[0] = s->forgot[1] = 0;
        CACHE_CLEAN(s->forget, 64u);
        CACHE_CLEAN(s->forgot, 64u);
        CORE_CONNECT[0] = 0x47084900u;      /* ldr r1, [pc]; bx r1 */
        CORE_CONNECT[1] = code;
        CACHE_CLEAN((const void *)((uint32_t)CORE_CONNECT & ~63u), 64u);
    }
    return 1;
}

static void save_log(struct state *s) {
    uint32_t *out = s->dump[0];
    out[0] = 0x31435442u;               /* "BTC1" */
    out[1] = s->log_count;
    out[2] = (uint32_t)s->query;
    out[3] = 0;
    save(s, 16u + 16u * s->log_count);
}

/* The connections for quickshare.c: wire 0 is serial port 0, wire 1 a socket on the phone's network. */
uint32_t link_now(void) {
    return MS_CLOCK;
}

void link_nap(uint32_t ms) {
    SLEEP_MS(ms);
}

void link_note(void *link, uint32_t event, uint32_t a, uint32_t b) {
    log_event(link, event, a, b);
}

void link_say(void *link, const char *text, int32_t number, int show) {
    status(link, text, number, show);
}

/* What a request came to, -1 when it was not taken. Reads and writes end at once, so this looks often. */
static int request_result(struct state *s, uint32_t taken, uint32_t request) {
    uint32_t start = MS_CLOCK;
    if (taken != WIFI_OK) return -1;
    while (s->answered != request + 1u) {
        if (MS_CLOCK - start > 20000u) {
            s->stuck = 1u;
            log_event(s, 0xF107u, request, 0);
            return -1;
        }
        SLEEP_MS(2u);
    }
    return (int)s->answer_result;
}

/* What fits into the core's buffer now. */
static int spp_write(struct state *s, const uint8_t *data, uint32_t size) {
    if (s->stuck || s->closed) return -1;
    if (size > PIECE_BYTES) size = PIECE_BYTES;
    s->answered = 0;
    return request_result(s, SPP_WRITE(0u, data, size, (void *)s->on_wifi), 0x1104u);
}

int link_send(void *link, uint32_t wire, const uint8_t *data, uint32_t size) {
    struct state *s = link;
    for (uint32_t start = MS_CLOCK; size;) {
        int done = wire ? SOCK_SEND(s->socket, data, size, 0u) : spp_write(s, data, size);
        if (done < 0 || (uint32_t)done > size) return 0;
        data += done;
        size -= (uint32_t)done;
        if (done) start = MS_CLOCK;
        else if (MS_CLOCK - start > 10000u) return 0;
        else SLEEP_MS(10u);
    }
    return 1;
}

static int socket_read(struct state *s, uint32_t size) {
    int got;
    s->ready[0] = 1u << (uint32_t)(s->socket - 1);
    CACHE_CLEAN(s->ready, 64u);
    s->timeout[0] = s->timeout[1] = s->timeout[3] = 0;      /* seconds, 64 bits */
    s->timeout[2] = 1000u;                                  /* and microseconds */
    got = SOCK_SELECT(s->socket, s->ready, 0, 0, s->timeout);
    if (got <= 0) return got;
    got = SOCK_RECV(s->socket, s->piece, size, 0u);
    return got > 0 ? got : -1;                              /* 0: the phone closed */
}

int link_receive(void *link, uint32_t wire, uint8_t *to, uint32_t size) {
    struct state *s = link;
    int got;
    if (size > PIECE_BYTES) size = PIECE_BYTES;
    if (wire) {
        got = socket_read(s, size);
    } else {
        if (s->stuck) return -1;
        s->answered = 0;
        got = request_result(s, SPP_READ(0u, s->piece, size, (void *)s->on_wifi), 0x1103u);
        if (!got && s->closed) return -1;
    }
    if (got < 0 || (uint32_t)got > size) return -1;
    CACHE_DISCARD(s->piece, PIECE_BYTES);
    for (int i = 0; i < got; ++i) to[i] = s->piece[i];
    return got;
}

int link_file(void *link, uint8_t *to, uint32_t size) {
    struct state *s = link;
    while (size) {
        uint32_t got = 0;
        if (RAW_READ(s->photo, to, size, &got) < 0 || !got || got > size) return 0;
        to += got;
        size -= got;
    }
    return 1;
}

static void close_photo(struct state *s) {
    if (s->photo >= 0) RAW_CLOSE(s->photo);
    s->photo = -1;
}

/* The JPG before this one, the newest for 0; 0 when there is none. */
static uint32_t photo_before(uint32_t photo) {
    /* As USB transfer asks for one kind of file. */
    struct { uint8_t card, r1; uint16_t folder; char name[8]; uint32_t kinds; uint8_t state, r2, every, r3; } filter;
    uint16_t folder = (uint16_t)(photo >> 19 & 0x3FFu);
    for (uint32_t i = 0; i < sizeof(filter); ++i) ((uint8_t *)&filter)[i] = 0;
    filter.kinds = 1u;
    filter.state = 7u;
    filter.every = 1u;
    if (!photo) {
        folder = 1000u;
        if (PHOTO_FOLDER(0u, &folder, BEFORE) != PHOTO_OK) return 0;
    }
    for (uint32_t n = 0; n < 900u; ++n) {
        uint32_t found = photo;
        filter.folder = folder;
        if (PHOTO_STEP(&filter, BEFORE, &found) == PHOTO_OK && found && (found & ~15u) != photo) return found & ~15u;
        photo = 0;
        if (PHOTO_FOLDER(0u, &folder, BEFORE) != PHOTO_OK) return 0;
    }
    return 0;
}

/* "A:\DCIM\100NZ_30\DSC_2218.JPG" into path, "DSC_2218.JPG" into photo_name. */
static int photo_path(struct state *s, uint32_t photo) {
    void *record = PHOTO_RECORD(photo);
    const char *path;
    uint32_t n = 0, name = 0;
    if (!record) return 0;
    path = PHOTO_PATH(record);
    if (path) {
        while (path[n] && n < PATH_BYTES - 1u) {
            s->path[n] = path[n];
            if (path[n++] == '\\') name = n;
        }
    }
    s->path[n] = 0;
    PHOTO_RELEASE(record);
    if (!name || n - name < 5u || n - name >= sizeof(s->photo_name)) return 0;
    for (uint32_t i = 0; i <= n - name; ++i) s->photo_name[i] = s->path[name + i];
    return 1;
}

static int open_photo(struct state *s) {
    uint64_t size = 0, start = 0;
    uint8_t *head = s->share.out;
    uint32_t photo = s->chosen_photo ? s->chosen_photo : photo_before(0);
    if (!photo || !photo_path(s, photo)) {
        status(s, "Fail: no photo", 0, 0);
        return 0;
    }
    s->photo = RAW_OPEN(s->path, 0u, 0u);
    if (s->photo >= 0 && RAW_SEEK(s->photo, 0u, 0u, 2u, &size) && size > 2u && size < 0x7FFFFFFFu &&
        RAW_SEEK(s->photo, 0u, 0u, 0u, &start) && !start && link_file(s, head, 2u) && head[0] == 0xFFu && head[1] == 0xD8u &&
        RAW_SEEK(s->photo, 0u, 0u, 0u, &start) && !start) {
        s->photo_size = (uint32_t)size;
        return 1;
    }
    close_photo(s);
    status(s, "Fail: photo file", 0, 0);
    return 0;
}

static void leave_network(struct state *s) {
    if (s->socket > 0) {
        SOCK_CLOSE(s->socket);
        SLEEP_MS(300u);                 /* the phone hears of it before the network is gone */
    }
    s->socket = 0;
    if (s->stuck || !(RADIO_RUNNING & RADIO_WIFI)) return;
    s->answered = 0;
    request_result(s, WIFI_DISCONNECT((void *)s->on_wifi), 0x700Eu);
}

/* Waits for a value an event sets. */
static uint32_t wait_event(volatile uint32_t *value, uint32_t ms) {
    for (uint32_t start = MS_CLOCK; !*value && MS_CLOCK - start < ms;) SLEEP_MS(20u);
    return *value;
}

/* F109 in the log: how far, and with what result. */
static int join_step(struct state *s, uint32_t step, uint32_t result, int good) {
    log_event(s, 0xF109u, step, result);
    if (!good) status(s, "Network, step", (int32_t)step, 1);
    return good;
}

static int join(struct state *s, const struct quickshare_network *network) {
    static const uint32_t none[3] = {0, 0, 0};
    uint32_t wifi[3];
    int rc;
    wifi[0] = 0;                        /* join a network, not open one */
    wifi[1] = (uint32_t)"US";           /* country, its revision */
    wifi[2] = 0xFFFFFFFFu;
    if (!(RADIO_RUNNING & RADIO_WIFI)) {
        status(s, "Wi-Fi start", 0, 0);
        s->answered = 0;
        RADIO_START(RADIO_WIFI, wifi, none);
        rc = answered(s, WIFI_OK, 2u, 1u, "Fail: Wi-Fi");
        if (!join_step(s, 1, (uint32_t)rc, rc)) return 0;
    }
    status(s, "Join phone", 0, 0);
    for (uint32_t i = 0; i < sizeof(s->wifi); ++i) ((uint8_t *)&s->wifi)[i] = 0;
    copy(s->wifi.ssid, network->ssid);
    copy(s->wifi.password, network->password);
    s->wifi.security = 1u;
    for (uint32_t i = 0; i < sizeof(s->netif); ++i) ((uint8_t *)&s->netif)[i] = 0;
    s->netif.dhcp = 1u;
    for (uint32_t n = 0; n < 4u; ++n) {
        s->answered = s->joined = 0;
        rc = request_result(s, WIFI_CONNECT(&s->wifi, (void *)s->on_wifi), 0x700Du);
        if (s->stuck) break;
        if (!rc && wait_event(&s->joined, 15000u) == 1u) break;
        join_step(s, 2, rc ? (uint32_t)rc : s->joined - 1u, 1);
        SLEEP_MS(500u);
    }
    if (!join_step(s, 3, s->joined, s->joined == 1u)) return 0;
    s->answered = s->address = 0;
    rc = request_result(s, WIFI_NETIF_UP(&s->netif, (void *)s->on_wifi), 0x700Fu);
    if (!join_step(s, 4, (uint32_t)rc, !rc)) return 0;
    wait_event(&s->address, 15000u);
    if (!join_step(s, 5, s->address, s->address == 1u)) return 0;
    s->socket = SOCK_SOCKET(2, 1, 0);
    if (!join_step(s, 6, (uint32_t)s->socket, s->socket > 0 && s->socket <= 32)) return 0;
    for (uint32_t i = 0; i < 16u; ++i) s->addr[i] = s->timeout[i] = 0;
    s->addr[0] = 16u;
    s->addr[1] = 2u;
    s->addr[2] = (uint8_t)(network->port >> 8);
    s->addr[3] = (uint8_t)network->port;
    for (uint32_t i = 0; i < 4u; ++i) s->addr[4u + i] = network->gateway[i];
    s->timeout[0] = 10u;
    if (SOCK_SETOPT(s->socket, SOL_SOCKET, SO_SNDTIMEO, s->timeout, 16u) != 0 ||
        SOCK_SETOPT(s->socket, SOL_SOCKET, SO_RCVTIMEO, s->timeout, 16u) != 0) return join_step(s, 7, 0, 0);
    rc = SOCK_CONNECT(s->socket, s->addr, 16u);
    if (rc) log_event(s, 0xF109u, 9u, (uint32_t)SOCK_ERRNO());
    CACHE_DISCARD(s->forgot, 64u);
    log_event(s, 0xF10Bu, s->forgot[0], s->forgot[1]);
    return join_step(s, 8, (uint32_t)rc, !rc);
}

int link_join(void *link, const struct quickshare_network *network) {
    struct state *s = link;
    int good = join(s, network);
    for (uint32_t i = 0; i < sizeof(s->wifi); ++i) ((volatile uint8_t *)&s->wifi)[i] = 0;      /* the password */
    if (!good) leave_network(s);
    return good;
}

/* There is no known random number generator. The seed is a hash of the cycle counter at every Bluetooth
 * event so far and at 128 wake-ups, and of the core's radio state. 0 when the counter hardly varies. */
static int make_seed(struct state *s, uint8_t seed[32]) {
    struct sha256 c;
    uint32_t last = cycles(), before = 0, different = 0;
    sha256_start(&c);
    sha256_add(&c, s->noise, sizeof(s->noise));
    CACHE_DISCARD((void *)0xC1372180u, 576u);
    sha256_add(&c, (const void *)0xC1372180u, 576u);
    for (uint32_t i = 0; i < 128u; ++i) {
        uint32_t now[2];
        SLEEP_MS(1u);
        now[0] = cycles();
        now[1] = MS_CLOCK;
        sha256_add(&c, now, sizeof(now));
        if (now[0] - last != before) ++different;
        before = now[0] - last;
        last = now[0];
    }
    sha256_end(&c, seed);
    log_event(s, 0xF106u, different, last);
    return different > 96u;
}

static void share(struct state *s) {
    struct quickshare_file file;
    int result;
    file.name = s->photo_name;
    file.type = "image/jpeg";
    file.size = s->photo_size;
    s->share.link = s;
    if (!make_seed(s, s->share.seed)) {
        status(s, "Fail: no random", 0, 0);
        return;
    }
    result = quickshare_send(&s->share, "Z30", &file);
    leave_network(s);
    if (result == QS_SENT) status(s, "OK: photo sent", 0, 0);
    else if (result == QS_UNSURE) status(s, "Sent, no answer", 0, 0);
    else if (result == QS_DECLINED) status(s, "OK: declined", 0, 0);
    else if (result == QS_SILENT) status(s, "Nobody answered", 0, 0);
    else if (result == QS_OTHER) status(s, "Phone: not possible", 0, 0);
}

/* 0 when a request never ended: the next one would wait for it for ever. */
static int connect_phone(struct state *s) {
    uint32_t result = 0;
    log_event(s, 0xF000u, core_word(CORE_PORT), core_word(CORE_PORT + 4u));
    for (uint32_t n = 0; n < CONNECT_TRIES; ++n) {
        status(s, "Phone, try", (int32_t)n + 1, 1);
        SLEEP_MS(3000u);
        /* Every second try has the address the other way round: the order is only read from the code. */
        for (uint32_t i = 0; i < 6u; ++i) s->addr[i] = s->phone_address[n & 1u ? 5u - i : i];
        CACHE_CLEAN(s->addr, 64u);
        s->answered = s->init_result = s->closed = 0;
        result = SPP_OPEN(0u, s->addr, (void *)s->on_wifi);
        log_event(s, 0xF001u, n, result);
        if (result != WIFI_OK) {
            result |= 0xEE000000u;                  /* refused at once */
            continue;
        }
        /* The core itself gives up after 147 s. */
        for (uint32_t i = 0; i < 3200u && s->answered != 0x1101u; ++i) SLEEP_MS(50u);
        if (s->answered == 0x1101u && (s->answer_result == 0u || s->answer_result == 2u))
            for (uint32_t i = 0; i < 3200u && !s->init_result; ++i) SLEEP_MS(50u);
        if (s->answered != 0x1101u) {
            status(s, "No answer, power off", 0, 0);
            return 0;
        }
        result = s->init_result ? s->init_result - 1u : s->answer_result;
        if (s->init_result == 1u) {
            status(s, "Connected", 0, 0);
            share(s);
            if (s->stuck) {
                status(s, "No answer, power off", 0, 0);
                return 0;
            }
            s->answered = 0;
            if (SPP_CLOSE(0u, (void *)s->on_wifi) == WIFI_OK)
                for (uint32_t i = 0; i < 400u && s->answered != 0x1103u; ++i) SLEEP_MS(50u);
            return 1;
        }
    }
    copy(s->status, "Fail: phone ");
    s->status[12u + hex(s->status + 12, result, 8u)] = 0;
    return 1;
}

static void start_counter(void) {
    __asm__ volatile("mrc p15,0,r3,c9,c12,0; orr r3,r3,#1; mcr p15,0,r3,c9,c12,0;"
                     "mov r3,#0x80000000; mcr p15,0,r3,c9,c12,1; isb" ::: "r3");
}

#ifdef WL_AWDL
#include "awdl_b31.h"
#ifdef WL_AWDL_SYNC
#include "awdl_sync_scan.h"
#else
#include "awdl_scan.h"
#endif

int ad_socket_read(void *link, uint8_t *out, size_t n) {
    struct ad_session *a = &((struct state *)link)->air;
    uint32_t elapsed = MS_CLOCK - a->started;
    return elapsed < a->timeout ? awdl_read(&a->direct, out, n, a->timeout - elapsed) : -1;
}

static void direct_transfer(struct state *s) {
    struct b31 radio;
    struct awdl_io io;
    /* This must be the AWDL interface address configured in the radio worker. */
    static const uint8_t mac[6] = {2, 0x5a, 0x33, 0x30, 1, 1};
    struct ad_session *a = &s->air;
    if (!b31_open(&radio, &io)) {
        status(s, "No AWDL driver", 0, 0);
        return;
    }
    if (!make_seed(s, a->seed)) {
        status(s, "Fail: no random", 0, 0);
        return;
    }
    /* The TCP sequence and port are public. Keep the TLS seed private. */
    struct hmac h;
    uint8_t entropy[32];
    hmac_start(&h, a->config + 14, 32);
    sha256_add(&h.inner, "AWDL TCP", 8);
    sha256_add(&h.inner, a->seed, sizeof(a->seed));
    hmac_end(&h, entropy);
    awdl_init(&a->direct, &io, mac, entropy);
    status(s, "Find AirDrop", 0, 0);
    if (!awdl_find(&a->direct, 15000)) {
        status(s, a->direct.failed ? "AWDL radio error" : "No AirDrop peer", 0, 0);
        return;
    }
    status(s, "AWDL TCP", 0, 0);
    if (!awdl_connect(&a->direct)) {
        status(s, "AWDL TCP failed", 0, 0);
        return;
    }
    struct ad_file file = {s->photo_name, s->photo_size};
    ad_transfer(a, s, &file);
    awdl_close(&a->direct);
}

static void air_advertised(struct state *s) {
    if (s->on_air != 1) {
        status(s, "BLE stopped", 0, 0);
    } else if (s->trial == CMD_START_AIRDROP) {
        direct_transfer(s);
    } else if (s->trial == CMD_START_AWDL_SCAN) {
        scan_awdl(s);
    } else {
        for (uint32_t t = 15; t && s->on_air == 1; --t) {
            status(s, "AirDrop BLE", t, 1);
            SLEEP_MS(1000u);
        }
        status(s, s->on_air == 1 ? "BLE wake sent" : "BLE stopped", 0, 0);
    }
    if (s->on_air == 1) {
        s->answered = 0;
        /* On C1.20 the stop reply is 2 (pending), followed by LE_STOPPED.
         * Wait for the completion before stopping the radio. */
        uint32_t taken = LE_STOP((void *)s->on_wifi);
        for (uint32_t i = 0; taken == WIFI_OK && i < 100 && s->answered != 0x200Cu; ++i)
            SLEEP_MS(50u);
        if (taken != WIFI_OK || s->answered != 0x200Cu) {
            status(s, "Fail: BLE stop", taken != WIFI_OK ? -2 : -1, 1);
        } else if (s->answer_result == 2) {
            for (uint32_t i = 0; i < 100 && s->on_air != 2; ++i) SLEEP_MS(50u);
            if (s->on_air != 2) status(s, "BLE stop timeout", 0, 0);
        } else if (s->answer_result) {
            status(s, "Fail: BLE stop", s->answer_result, 1);
        }
        s->answered = 0;
    }
}
#endif

static void run_ble(struct state *s, int connect) {
    int ended = 1, changed = 0;
    uint32_t wifi[3] = {0, 0, 0}, bluetooth[3];
    void (*kept)(void), (*kept_started)(void), (*kept_stopped)(void);
    if (RADIO_RUNNING) {                 /* the camera's own Bluetooth or Wi-Fi */
        status(s, "Fail: radio in use", 0, 0);
        return;
    }
    if (connect) {
        if (!read_phones(s)) {
            status(s, "Fail: PHONE.TXT", 0, 0);
            return;
        }
        for (uint32_t i = 0; i < 6u; ++i) s->phone_address[i] = s->phones[s->chosen_phone][i];
        if (!open_photo(s)) return;
        log_event(s, 0xF002u, s->chosen_photo, s->photo_size);
        s->stuck = 0;
        s->socket = 0;
        start_counter();
        for (uint32_t i = 0; i < BT_EVENT_COUNT; ++i) {
            s->bt_events[i] = BT_EVENTS[i];
            BT_EVENTS[i] = s->on_wifi;
        }
        for (uint32_t i = 0; i < EVENT_COUNT; ++i) {
            s->events[i] = WIFI_EVENTS[i];
            WIFI_EVENTS[i] = s->on_wifi;
        }
    }
    copy(s->le_name, "Z30-BLE");
    bluetooth[0] = 0x80620u;             /* class of device and name, as stock (0x103B5F58) */
    bluetooth[1] = (uint32_t)s->le_name;
    bluetooth[2] = 0;
    s->answered = s->on_air = 0;
    kept = RADIO_CALLBACK;
    kept_started = LE_STARTED;
    kept_stopped = LE_STOPPED;
    RADIO_CALLBACK = s->on_wifi;
    LE_STARTED = s->on_wifi;
    LE_STOPPED = s->on_wifi;
    RADIO_ON();
    if (answered(s, WIFI_OK, 0, 1u, "Fail: radio on") && connect) {
        changed = set_query(s, 1);
        if (!changed) status(s, "Fail: core program", 0, 0);
    }
    if (s->status[0] != 'F') {
        RADIO_START(RADIO_BLUETOOTH, wifi, bluetooth);
        if (answered(s, WIFI_OK, 2u, 1u, "Fail: bluetooth")) {
            if (changed) {
                set_query(s, 0);                    /* the start has read it */
                log_event(s, 0xF10Au, (uint32_t)forget_old_addresses(s), 0);
            }
            changed = 0;
            if (advertise(s, connect)) {
                if (connect) {
                    ended = connect_phone(s);
                    if (ended) {
                        s->answered = 0;
                        LE_STOP((void *)s->on_wifi);
                        SLEEP_MS(500u);
                    }
                } else {
#ifdef WL_AWDL
                    air_advertised(s);
#else
                    on_air(s);
#endif
                }
            }
        }
        if (changed) set_query(s, 0);
        if (!ended) {                               /* leave the radio: its requests would wait too */
            save_log(s);
            return;
        }
        s->answered = 0;
        RADIO_STOP(RADIO_BLUETOOTH | ((connect || s->trial == CMD_START_AWDL_SCAN) ? RADIO_RUNNING & RADIO_WIFI : 0u));
        for (uint32_t i = 0; i < 1200u && s->answered != 4u; ++i) SLEEP_MS(50u);
#ifdef WL_AWDL
        /* C1.20 completes STOP with (3, 1). OFF reuses the same callback fields. */
        if (s->trial == CMD_START_AWDL_SCAN)
            s->dump[0][15] = s->answered == 4u && s->answer_result == 1u;
#endif
    }
    s->answered = 0;
    RADIO_OFF();
    for (uint32_t i = 0; i < 1200u && s->answered != 2u; ++i) SLEEP_MS(50u);
    LE_STARTED = kept_started;
    LE_STOPPED = kept_stopped;
    RADIO_CALLBACK = kept;
#ifdef WL_AWDL
    if (s->trial == CMD_START_AWDL_SCAN) scan_cleanup(s);
#endif
    if (connect) {
        for (uint32_t i = 0; i < BT_EVENT_COUNT; ++i) BT_EVENTS[i] = s->bt_events[i];
        for (uint32_t i = 0; i < EVENT_COUNT; ++i) WIFI_EVENTS[i] = s->events[i];
        save_log(s);
    }
}

/* Puts our name into the advertisement stock is sending; radio, address and parameters stay stock's.
 * Waits three minutes for the user to open the stock pairing screen, and again after each stop. */
static void run_name(struct state *s) {
    uint32_t renamed = 0, was = 0, bluetooth = 0;
    uint8_t address[6];
    status(s, "Open pairing screen", 0, 0);
    for (uint32_t start = MS_CLOCK; MS_CLOCK - start < 180000u;) {
        uint32_t now = 0;
        if (RADIO_RUNNING & RADIO_BLUETOOTH) {      /* else the core's memory may not be set up */
            bluetooth = 1;
            now = core_word(CORE_LE + 0x7Cu) == 1u;
        }
        if (now && !was) {
            SLEEP_MS(2000u);                        /* stock finishes its own start first */
            if (!renamed) dump(s, 0);
            if (!replace_advert(s, 0)) return;      /* both parts: phones show the last name */
            uint32_t low = core_word(CORE_LE + 8u), high = core_word(CORE_LE + 12u), at = 8;
            for (uint32_t i = 0; i < 4u; ++i) address[i] = (uint8_t)(low >> (8u * i));
            address[4] = (uint8_t)high;
            address[5] = (uint8_t)(high >> 8);
            copy(s->status, "Renamed ");
            for (uint32_t i = 6; i--;) at += hex(s->status + at, address[i], 2u);
            s->status[at] = 0;
            if (!renamed) {
                SLEEP_MS(1000u);
                dump(s, 1);
            }
            renamed = 1;
        }
        was = now;
        SLEEP_MS(500u);
    }
    if (!renamed) status(s, bluetooth ? "Stock sent no LE" : "Stock BT stayed off", 0, 0);
}

#ifdef WL_AIRDROP
#ifndef WL_AWDL
static int ad_timeout(struct state *s, uint32_t option, uint32_t seconds) {
    s->timeout[0] = seconds;
    s->timeout[1] = s->timeout[2] = s->timeout[3] = 0;
    return SOCK_SETOPT(s->socket, SOL_SOCKET, option, s->timeout, 16u) == 0;
}

/* Use an aligned receive buffer owned by the network core, never a partly
 * occupied cache line in the middle of a TLS record. */
int ad_socket_read(void *link, uint8_t *out, size_t n) {
    struct state *s = link;
    uint32_t elapsed = MS_CLOCK - s->air.started;
    if (elapsed >= s->air.timeout) return -1;
    uint32_t seconds = (s->air.timeout - elapsed + 999u) / 1000u;
    if (seconds != s->timeout[0] && !ad_timeout(s, SO_RCVTIMEO, seconds)) return -1;
    if (n > PIECE_BYTES) n = PIECE_BYTES;
    int got = SOCK_RECV(s->socket, s->piece, n, 0u);
    if (got <= 0 || (uint32_t)got > n) return -1;
    CACHE_DISCARD(s->piece, PIECE_BYTES);
    for (int i = 0; i < got; ++i) out[i] = s->piece[i];
    return got;
}
#endif

static void run_airdrop(struct state *s) {
    if (RADIO_RUNNING) {
        status(s, "Fail: radio in use", 0, 0);
        return;
    }
    if (!open_photo(s)) return;
    /* Read after open_photo: its JPEG check borrows the same union. Keep
     * secrets below LINUX, outside the trial's top-level USB log reader. */
#ifdef WL_AWDL
    uint32_t got = read_config(s, "A:\\Z30\\LINUX\\AWDL.BIN", s->air.config, sizeof(s->air.config));
    if (!ad_address(&s->air, got, s->addr)) {
        status(s, "Check AWDL.BIN", 0, 0);
        return;
    }
    start_counter();
    run_ble(s, 0);
#else
    uint32_t got = read_config(s, "A:\\Z30\\LINUX\\AIRDROP.BIN", s->air.config, sizeof(s->air.config));
    if (!ad_address(&s->air, got, s->addr)) {
        status(s, "Check AIRDROP.BIN", 0, 0);
        return;
    }
    if (!read_wifi(s)) {
        status(s, "Fail: WIFI", 0, 0);
        return;
    }
    if (wifi_up(s)) {
        s->socket = SOCK_SOCKET(2, 1, 0);
        if (s->socket <= 0) {
            status(s, "Fail: socket", SOCK_ERRNO(), 1);
        } else {
            start_counter();
            if (!ad_timeout(s, SO_SNDTIMEO, 15) || !ad_timeout(s, SO_RCVTIMEO, 30)) {
                status(s, "Fail: timeout", SOCK_ERRNO(), 1);
            } else if (SOCK_CONNECT(s->socket, s->addr, 16u)) {
                status(s, "Fail: connect", SOCK_ERRNO(), 1);
            } else if (!make_seed(s, s->air.seed)) {
                status(s, "Fail: no random", 0, 0);
            } else {
                struct ad_file file = {s->photo_name, s->photo_size};
                ad_transfer(&s->air, s, &file);
            }
            SOCK_CLOSE(s->socket);
            s->socket = 0;
        }
    }
    wifi_down();
#endif
}

static void wipe(void *data, uint32_t size) {
    volatile uint8_t *p = data;
    while (size--) *p++ = 0;
}
#endif

static void run(struct state *s) {
    if (s->trial == CMD_START_PHONES) {
        if (!read_phones(s)) copy(s->phone_rows[0], "Check PHONE.TXT");
        s->listed = 1u;
    } else if (s->trial == CMD_START_AP) {
        run_hotspot(s);
    } else if (s->trial == CMD_START_BLE || s->trial == CMD_START_AWDL_SCAN) {
#ifdef WL_AWDL
        AWAKE_HOLD(AWAKE_NUMBER);
        if (s->trial == CMD_START_AWDL_SCAN) scan_reset(s);
        run_ble(s, 0);
        AWAKE_RELEASE(AWAKE_NUMBER);
#else
        run_ble(s, 0);
#endif
    } else if (s->trial == CMD_START_CONNECT || s->trial == CMD_START_AIRDROP) {
        s->photo = -1;
        AWAKE_HOLD(AWAKE_NUMBER);           /* playback's usual 10 s are shorter than a transfer */
#ifdef WL_AIRDROP
        if (s->trial == CMD_START_AIRDROP) {
            run_airdrop(s);
            wipe(&s->share, sizeof(s->share));
            wipe(&s->wifi, sizeof(s->wifi));
            wipe(s->text, sizeof(s->text));
        } else {
            run_ble(s, 1);
        }
#else
        run_ble(s, 1);
#endif
        close_photo(s);
        AWAKE_RELEASE(AWAKE_NUMBER);
    } else if (s->trial == CMD_START_NAME) {
        run_name(s);
    } else {
        run_test(s);
    }
}

/* OK on a row of the list, in the menu task: 1 when there is a phone to choose. A wrong file leaves a
 * message in the first row, and no address anywhere. */
static uint32_t pick(struct state *s, uint32_t row) {
    if (row >= PHONE_ROWS || row >= s->phone_count) return 0;
    s->chosen_phone = row;
    copy_row(s->phone_text, s->phone_rows[row]);
    return 1;
}

/* Capture the displayed JPG (including an NEF+JPG pair) before closing the playback i menu. */
static int take_shown(struct state *s) {
    uint32_t shown = PHOTO_SHOWN(), photo = shown & ~15u;
    if (!photo || !PHOTO_EXISTS(&photo)) {
        copy(s->status, "No JPG ");
        s->status[7u + hex(s->status + 7, shown, 8u)] = 0;
        return 0;
    }
    s->chosen_photo = photo;
    return 1;
}

__attribute__((section(".text.entry"), used))
uint32_t tcp_test(uint32_t command, struct state *s, uint32_t event, uint32_t result, uint32_t more) {
#ifndef WL_AIRDROP
    if (command > CMD_PLAYBACK) return 0;
#endif
#ifndef WL_AWDL
    if (command > CMD_PLAYBACK_AIRDROP) return 0;
#else
    if (command > CMD_START_AWDL_SCAN) return 0;
#endif
    int list = command == CMD_START_PHONES;
    if (command == CMD_WIFI) {
        wifi_event(s, event, result, more);
        return 0;
    }
    if (command == CMD_TASK) {
        EVENT_DISPATCH(s->task);
        for (;;) SLEEP_MS(1000u);
    }
    if (command == CMD_RUN) {
        run(s);
#ifdef WL_AWDL
        if (s->trial == CMD_START_AWDL_SCAN && s->dump[0][1]) return 0;
#endif
        __asm__ volatile("dmb sy");
        s->busy = 0;
        return 0;
    }
    if (s->busy) return 0;
    if (command == CMD_PICK_PHONE) return pick(s, event);
    if (command == CMD_PLAYBACK || command == CMD_PLAYBACK_AIRDROP) {
        if (!take_shown(s)) return 0;
        command = command == CMD_PLAYBACK ? CMD_START_CONNECT : CMD_START_AIRDROP;
    } else if (command == CMD_START_CONNECT || command == CMD_START_AIRDROP) {
        s->chosen_photo = 0;            /* from the menu: the newest */
    }
    if (!make_task(s)) {
        status(s, "Fail: task", 0, 0);
        return 0;
    }
    if (!list) status(s, "Starting", 0, 0);
    s->trial = command;
    s->log_count = 0;
    s->listed = 0;
    s->busy = 1u;
    __asm__ volatile("dmb sy");
    EVENT_POST(s->task, 1u);
    /* The page opens with its rows written; it would not notice them later. */
    for (uint32_t i = 0; list && i < 150u && !s->listed; ++i) SLEEP_MS(10u);
    return 0;
}
