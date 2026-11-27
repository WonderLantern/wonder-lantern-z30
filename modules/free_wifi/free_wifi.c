/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
 *
 * Free Wi-Fi STA toggle payload (PIC Thumb) embedded directly in WL.PATCH.
 *
 * Reads A:\Z30\LINUX\WIFI.CONF:
 *   Line 1: SSID (up to 32 chars)
 *   Line 2: Passphrase (empty = Open, non-empty = WPA2-PSK)
 *   Line 3 (optional): "STATIC a.b.c.d m.n.o.p" (omit for DHCP)
 */

typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;

/* State block in extension menu RAM (64 bytes) */
struct free_wifi_state {
    u32 state;      /* 0 = OFF, 1 = ON */
    u32 last_err;
    char text[56];  /* ASCII status string (<= 40 chars) */
};

/* Stock Z30 C1.20 Thumb function addresses (bit 0 = 1 for Thumb) */
#define FN_MEMZERO          ((void (*)(void *, u32))0x10199C41u)
#define FN_SLEEP_MS         ((void (*)(u32))0x1021994Bu)
#define FN_FILE_SET_PATH    ((void (*)(void *, const char *))0x1033829Fu)
#define FN_FILE_OPEN        ((u32  (*)(void *, u32, u32))0x103382A3u)
#define FN_FILE_READ        ((u32  (*)(void *, void *, u32, u32 *))0x10338415u)
#define FN_FILE_CLOSE       ((u32  (*)(void *))0x1033832Fu)

#define FN_WIFI_BOOT        ((u32  (*)(void))0x103C7D05u)
#define FN_WIFI_POWER       ((void (*)(u32))0x103C7D23u)
#define FN_WIFI_INIT        ((u32  (*)(u32, void *))0x10482CA5u)
#define FN_WIFI_DEINIT      ((u32  (*)(void *))0x10482CC5u)
#define FN_WIFI_SET_COUNTRY ((u32  (*)(const char *, int, void *))0x10482DA7u)
#define FN_WIFI_CONNECT     ((u32  (*)(const void *, void *))0x10482E09u)
#define FN_WIFI_DISCONNECT  ((u32  (*)(void *))0x10482E29u)
#define FN_WIFI_NETIF_UP    ((u32  (*)(const void *, void *))0x10482E41u)
#define FN_WDC_TRANSPORT_INIT ((void (*)(void))0x103B6E39u)
#define FN_TCP_LISTEN         ((u32  (*)(u32, u32, u32))0x10483035u)
#define FN_TCP_STOP           ((u32  (*)(void))0x1048304Du)

#define STOCK_OK_IPC        2u

/* 0x6C-byte CAM_WIFICONNECT payload */
struct wifi_connect_cfg {
    char ssid[36];      /* +0x00 */
    u32  security;      /* +0x24: 0 = Open, 1 = WPA2-PSK */
    char psk[68];       /* +0x28 */
};

/* 0x0C-byte CAM_WIFINETIFUP payload */
struct wifi_netif_cfg {
    u8 ip[4];           /* +0x00 */
    u8 mask[4];         /* +0x04 */
    u8 dhcp;            /* +0x08: 1 = DHCP, 0 = static */
    u8 pad[3];          /* +0x09 */
};

static void dummy_cb(void *arg)
{
    (void)arg;
}

static void copy_str(char *dst, const char *src, u32 max_len)
{
    u32 i = 0;
    while (i + 1u < max_len && src[i] != '\0') {
        dst[i] = src[i];
        i++;
    }
    dst[i] = '\0';
}

static void append_str(char *dst, const char *src, u32 max_len)
{
    u32 i = 0;
    while (i < max_len && dst[i] != '\0')
        i++;
    u32 j = 0;
    while (i + 1u < max_len && src[j] != '\0')
        dst[i++] = src[j++];
    if (i < max_len)
        dst[i] = '\0';
}

static const char *parse_line(const char *p, const char *end, char *out, u32 max_len)
{
    u32 n = 0;
    while (p < end && *p != '\n' && *p != '\r') {
        if (n + 1u < max_len)
            out[n++] = *p;
        p++;
    }
    out[n] = '\0';
    while (p < end && (*p == '\r' || *p == '\n'))
        p++;
    return p;
}

static const char *parse_ipv4(const char *p, u8 out[4])
{
    for (u32 i = 0; i < 4u; i++) {
        u32 v = 0;
        while (*p >= '0' && *p <= '9') {
            v = v * 10u + (u32)(*p - '0');
            p++;
        }
        out[i] = (u8)v;
        if (i < 3u && *p == '.')
            p++;
    }
    return p;
}

static u32 load_wifi_cfg(struct wifi_connect_cfg *conn, struct wifi_netif_cfg *netif)
{
    u8 file_obj[40];
    char buf[192];
    u32 got = 0;

    FN_MEMZERO(file_obj, sizeof(file_obj));
    ((int *)file_obj)[2] = -1;

    static const char path[] = "A:\\Z30\\LINUX\\WIFI.CONF";
    FN_FILE_SET_PATH(file_obj, path);
    FN_FILE_OPEN(file_obj, 0u, 0u);
    if (((int *)file_obj)[2] < 0)
        return 0u;

    FN_MEMZERO(buf, sizeof(buf));
    FN_FILE_READ(file_obj, buf, sizeof(buf) - 1u, &got);
    FN_FILE_CLOSE(file_obj);
    if (got == 0u)
        return 0u;

    FN_MEMZERO(conn, sizeof(*conn));
    FN_MEMZERO(netif, sizeof(*netif));
    netif->dhcp = 1u;

    const char *p = buf;
    const char *end = buf + got;
    p = parse_line(p, end, conn->ssid, sizeof(conn->ssid));
    if (conn->ssid[0] == '\0')
        return 0u;

    p = parse_line(p, end, conn->psk, sizeof(conn->psk));
    conn->security = (conn->psk[0] != '\0') ? 1u : 0u;

    if (p < end) {
        char line3[64];
        parse_line(p, end, line3, sizeof(line3));
        if (line3[0] == 'S' && line3[1] == 'T' && line3[2] == 'A' &&
            line3[3] == 'T' && line3[4] == 'I' && line3[5] == 'C' && line3[6] == ' ') {
            const char *q = parse_ipv4(line3 + 7, netif->ip);
            while (*q == ' ') q++;
            parse_ipv4(q, netif->mask);
            netif->dhcp = 0u;
        }
    }
    return 1u;
}

__attribute__((section(".text.entry")))
u32 free_wifi_toggle(struct free_wifi_state *st)
{
    if (!st)
        return 0u;

    if (st->state != 0u) {
        FN_TCP_STOP();
        FN_SLEEP_MS(100u);
        FN_WIFI_DISCONNECT((void *)dummy_cb);
        FN_SLEEP_MS(200u);
        FN_WIFI_DEINIT((void *)dummy_cb);
        FN_SLEEP_MS(200u);
        FN_WIFI_POWER(0u);
        st->state = 0u;
        st->last_err = 0u;
        copy_str(st->text, "WiFi OFF", sizeof(st->text));
        return 1u;
    }

    struct wifi_connect_cfg conn;
    struct wifi_netif_cfg netif;
    if (!load_wifi_cfg(&conn, &netif)) {
        st->last_err = 1u;
        copy_str(st->text, "Missing WIFI.CONF", sizeof(st->text));
        return 0u;
    }

    static const char cc[4] = "US";
    FN_WIFI_BOOT();

    u32 rc = 0;
    if ((rc = FN_WIFI_SET_COUNTRY(cc, -1, (void *)dummy_cb)) != STOCK_OK_IPC) {
        st->last_err = rc;
        copy_str(st->text, "Err: country", sizeof(st->text));
        return 0u;
    }
    FN_SLEEP_MS(100u);

    if ((rc = FN_WIFI_INIT(0u, (void *)dummy_cb)) != STOCK_OK_IPC) {
        st->last_err = rc;
        copy_str(st->text, "Err: init", sizeof(st->text));
        return 0u;
    }

    /* CYW43455 SDIO firmware boot is async; poll until network CPU reaches state==4 */
    rc = 0;
    for (u32 i = 0; i < 24u; i++) {
        FN_SLEEP_MS(250u);
        rc = FN_WIFI_CONNECT(&conn, (void *)dummy_cb);
        if (rc == STOCK_OK_IPC)
            break;
    }
    if (rc != STOCK_OK_IPC) {
        st->last_err = rc;
        copy_str(st->text, "Err: conn ", sizeof(st->text));
        char d[2] = { (char)('0' + (rc % 10u)), '\0' };
        append_str(st->text, d, sizeof(st->text));
        return 0u;
    }

    /* Wait for WPA2 association then bring up netif / DHCP */
    rc = 0;
    for (u32 i = 0; i < 32u; i++) {
        FN_SLEEP_MS(250u);
        rc = FN_WIFI_NETIF_UP(&netif, (void *)dummy_cb);
        if (rc == STOCK_OK_IPC)
            break;
    }
    if (rc != STOCK_OK_IPC) {
        st->last_err = rc;
        copy_str(st->text, "Err: netif", sizeof(st->text));
        return 0u;
    }

    /* Allow DHCP to finish, bind WDC Wi-Fi PTP/IP transport, then listen on TCP 15740 */
    FN_SLEEP_MS(1500u);
    FN_WDC_TRANSPORT_INIT();
    FN_TCP_LISTEN(0u, 15740u, 2u);

    st->state = 1u;
    st->last_err = 0u;
    copy_str(st->text, "ON: ", sizeof(st->text));
    append_str(st->text, conn.ssid, 40u);
    return 1u;
}
