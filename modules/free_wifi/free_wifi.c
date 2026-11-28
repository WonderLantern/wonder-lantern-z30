/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
 *
 * Free Wi-Fi STA toggle payload (PIC Thumb) embedded directly in WL.PATCH.
 *
 * Reads A:\Z30\LINUX\WIFI.CONF:
 *   Line 1: SSID (up to 32 chars)
 *   Line 2: Passphrase (empty = Open, non-empty = WPA2-PSK)
 *   Line 3 (optional): "STATIC a.b.c.d m.n.o.p" (omit for DHCP)
 *   Line 4 (optional): "NOPTPIP" to skip starting the PTP/IP service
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

/* Main-core PTP/IP service (module 0x1031Exxx).  The stock boot already runs
 * prepare -> start -> stop once: that creates the "PTPIP" task (entry
 * 0x1031E530) and leaves 0x1031E5CC registered as the WDC transport source,
 * but the service itself is stopped, so nothing answers an InitCommandRequest.
 * The patch therefore prepares and starts its own instance before listening. */
#define FN_PTPIP_START        ((void (*)(void))0x1035583Du)
#define FN_PTPIP_STOP         ((void (*)(void))0x103558A3u)

/* PcWifiData.c sets the service operating mode to 1 ("connect to computer")
 * before it starts listening (0x103A8034 -> 0x103559B2).  The mode byte lives
 * at 0xC1F7DC28 and is what the protocol engine reads to decide whether it
 * serves PTP/IP at all.  The call takes a try-lock, so it cannot block. */
#define FN_PTPIP_MODE         ((u32  (*)(u32, void *))0x103559B3u)

/* PcWifiData.c "connect to computer" ON path.  It only registers the four
 * callbacks the Wi-Fi stack expects (two protocol callbacks through
 * 0x103558D2, two WLAN callbacks through 0x1039257C) and then sets the mode to
 * 1 through 0x103A8034 -> 0x103559B2.  QEMU confirms it has no blocking call
 * and leaves the PTP/IP context untouched, so it is safe to run before the
 * listener is armed.  The data-mode call 0x1039274E is deliberately NOT used:
 * that one takes a blocking lock and hung the camera when tried. */
#define FN_PTPIP_APP_ON       ((void (*)(void))0x103A7833u)

/* Re-creating the service instance.  NOT called any more: the boot sequence
 * already prepared the "PTPIP" task and its event object, and a second PREPARE
 * was measured in QEMU to overwrite ctx[0] (0x4E000001 -> 0x0000BBFF), i.e. it
 * damages the module state.  START alone is the correct resume. */
#define FN_PTPIP_PREPARE      ((void (*)(void))0x1035579Du)

/* WDC's public listen request (0x103B6FEA): stores the per-connection callback
 * in slot [base+0x1E0] and posts message 0x0A, whose handler calls the
 * network-core TCP listen with the protocol number from the config block.
 * Going through this path -- instead of calling the IPC directly -- is what
 * makes WDC turn an accept into a PTP/IP "connected" event. */
#define FN_WDC_LISTEN         ((u32  (*)(void *, void *))0x10393649u)

/* Diagnostic taps.  WDC keeps a "a peer is connected" flag at +0x27C (set by
 * the network-core IPC handler 0x103B6BC6, cleared by 0x103B6B7C) and stores
 * the listen callback in +0x1E0.  The PTP/IP module keeps the peer address of
 * session 0 at ctx+0x54 once it has accepted a "connected" event.  Reading
 * these three words is enough to tell whether the network core ever tells the
 * main core about an incoming connection. */
#define WDC_BASE            0xC2A0ACA0u
#define WDC_CONNECTED       (*(volatile u8  *)(WDC_BASE + 0x27Cu))
#define WDC_LISTEN_SLOT     (*(volatile u32 *)(WDC_BASE + 0x1E0u))
#define PTPIP_CTX           0xC18111E8u
#define PTPIP_PEER_IP       (*(volatile u32 *)(PTPIP_CTX + 0x54u))
/* Application callback table (mode 0).  START (0x1035583C) clears it, so the
 * number of live slots tells whether APP_ON really re-registered afterwards. */
#define PTPIP_APP_TABLE     0xC1F7DC3Cu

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

/* 8-byte listen request understood by WDC (0x103B6FEA -> message 0x0A) */
struct wdc_listen_cfg {
    u32 ip;             /* +0x00: 0 = any address */
    u16 port;           /* +0x04 */
    u8  mode;           /* +0x06: 3 = PTP/IP, 2 = smart device */
    u8  pad;            /* +0x07 */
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

static void append_hex8(char *dst, u32 value, u32 max_len)
{
    static const char hexd[] = "0123456789ABCDEF";
    char tmp[9];
    for (u32 i = 0; i < 8u; i++)
        tmp[i] = hexd[(value >> ((7u - i) * 4u)) & 0x0Fu];
    tmp[8] = '\0';
    append_str(dst, tmp, max_len);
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

static u32 load_wifi_cfg(struct wifi_connect_cfg *conn, struct wifi_netif_cfg *netif,
                         u32 *want_ptpip)
{
    u8 file_obj[40];
    char buf[192];
    u32 got = 0;

    *want_ptpip = 1u;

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
        p = parse_line(p, end, line3, sizeof(line3));
        if (line3[0] == 'S' && line3[1] == 'T' && line3[2] == 'A' &&
            line3[3] == 'T' && line3[4] == 'I' && line3[5] == 'C' && line3[6] == ' ') {
            const char *q = parse_ipv4(line3 + 7, netif->ip);
            while (*q == ' ') q++;
            parse_ipv4(q, netif->mask);
            netif->dhcp = 0u;
        }
    }

    if (p < end) {
        char line4[64];
        parse_line(p, end, line4, sizeof(line4));
        if (line4[0] == 'N' && line4[1] == 'O' && line4[2] == 'P' &&
            line4[3] == 'T' && line4[4] == 'P' && line4[5] == 'I' && line4[6] == 'P')
            *want_ptpip = 0u;
    }
    return 1u;
}

__attribute__((section(".text.entry")))
u32 free_wifi_toggle(struct free_wifi_state *st)
{
    if (!st)
        return 0u;

    if (st->state != 0u) {
        FN_PTPIP_STOP();
        FN_SLEEP_MS(100u);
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
    u32 want_ptpip = 1u;
    u32 seen = 0u;
    u32 slot = 0u;
    u32 peer = 0u;
    u32 apps = 0u;
    if (!load_wifi_cfg(&conn, &netif, &want_ptpip)) {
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

    /* Allow DHCP to finish, bind WDC Wi-Fi PTP/IP transport, re-arm the PTP/IP
     * service, then listen on TCP 15740.  The service must be up before the
     * listen socket so that the first accept event has a registered source. */
    FN_SLEEP_MS(1500u);
    FN_WDC_TRANSPORT_INIT();

    if (want_ptpip != 0u) {
        struct wdc_listen_cfg listen;

        /* No PREPARE here: stock already prepared at boot (task + event object
         * exist).  A second PREPARE was measured in QEMU to overwrite ctx[0]
         * from 0x4E000001 to 0x0000BBFF, i.e. it damages the module state. */
        FN_PTPIP_START();
        FN_SLEEP_MS(50u);
        FN_PTPIP_APP_ON();
        FN_SLEEP_MS(50u);

        /* Ask WDC for the listener (protocol 3 = PTP/IP, as PcWifiData.c uses).
         * Calling the network-core IPC directly would skip WDC's per-connection
         * callback, so no "connected" event would ever reach the PTP/IP stack. */
        listen.ip = 0u;
        listen.port = 15740u;
        listen.mode = 3u;
        listen.pad = 0u;
        FN_WDC_LISTEN(&listen, (void *)dummy_cb);
        slot = WDC_LISTEN_SLOT;

        /* Wait up to 15 s for the first peer.  The menu task blocks here, so a
         * client that keeps retrying lands within a second or two and the wait
         * ends early; the numbers are then shown in the menu status row. */
        for (u32 i = 0; i < 60u; i++) {
            if (WDC_CONNECTED != 0u) {
                seen = 1u;
                if (PTPIP_PEER_IP != 0u)
                    break;
            }
            FN_SLEEP_MS(250u);
        }
        peer = PTPIP_PEER_IP;

        /* How many application callbacks are still registered?  Stock START
         * wipes the table, so a 0 here means APP_ON did not stick. */
        for (u32 i = 0; i < 6u; i++) {
            if (((volatile u32 *)PTPIP_APP_TABLE)[i] != 0u)
                apps++;
        }
    } else {
        FN_TCP_LISTEN(0u, 15740u, 3u);
    }

    st->state = 1u;
    st->last_err = 0u;
    if (want_ptpip != 0u) {
        char at[4];

        /* The menu row is narrow and truncates from the right, so the value we
         * need most -- the peer address the PTP/IP stack recorded -- goes
         * first.  "IP6601A8C0 C1L1A1" */
        copy_str(st->text, "IP", sizeof(st->text));
        append_hex8(st->text, peer, sizeof(st->text));
        append_str(st->text, seen != 0u ? " C1" : " C0", sizeof(st->text));
        append_str(st->text, slot != 0u ? "L1" : "L0", sizeof(st->text));
        at[0] = 'A';
        at[1] = (char)('0' + (apps > 9u ? 9u : apps));
        at[2] = '\0';
        append_str(st->text, at, sizeof(st->text));
    } else {
        copy_str(st->text, "ON:", sizeof(st->text));
        {
            char ssid8[9];
            u32 n = 0;
            while (n < 8u && conn.ssid[n] != '\0') {
                ssid8[n] = conn.ssid[n];
                n++;
            }
            ssid8[n] = '\0';
            append_str(st->text, ssid8, sizeof(st->text));
        }
        append_str(st->text, " noPTP", sizeof(st->text));
    }
    return 1u;
}
