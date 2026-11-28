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
/* 0x1039C384 stores its argument in the transport registry's source slot; the
 * PTP/IP module installs 0x1031E5CD there during attach.  Replacing it with a
 * pass-through wrapper is the only way to observe transport events without
 * patching stock code. */
#define FN_SET_SOURCE         ((void (*)(void *))0x1039C385u)
#define FN_PTPIP_SOURCE       ((void (*)(u32, const u32 *))0x1031E5CDu)
/* 0x1031EA30(r0, flags): PTP/IP session bookkeeping.  Flag 0x02000000 asks it
 * to create the two sessions, reading their connection numbers from the nodes
 * the transport registered.  Stock only ever gets this from the transport's
 * "connected" command handler (0x1031E59A), which our listen path never sees. */
#define FN_PTPIP_SESSION      ((void (*)(u32, u32))0x1031EA31u)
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
/* 0x1039274E(mode): configure the WLAN data path (PcWifiData uses mode 3 for
 * PTP/IP).  It takes a blocking lock inside 0x102F92E4, so it is only called
 * once a peer is known to be connected and the WLAN stack is otherwise idle. */
#define FN_WLAN_DATA_MODE     ((void (*)(u32))0x1039274Fu)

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
#define FN_PTPIP_STOCK_LISTEN ((u32  (*)(void))0x103A78BBu)
#define FN_POOL_ALLOC         ((void *(*)(void *))0x10218A1Fu)
#define FN_POOL_INSERT        ((void *(*)(void *, void *))0x10218AD7u)
#define FN_TASK_SIGNAL        ((void (*)(u32))0x1031F8F5u)
#define SESSION_POOL          ((void *)0xC1F7DC94u)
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
/* Connection number recorded for session 0 / session 1.  A "connected" event
 * is only accepted when the number it carries equals one of these. */
#define PTPIP_SESSION0_CONN (*(volatile u8  *)(PTPIP_CTX + 0x58u))
#define PTPIP_SESSION1_CONN (*(volatile u8  *)(PTPIP_CTX + 0x68u))
/* Application callback table (mode 0).  START (0x1035583C) clears it, so the
 * number of live slots tells whether APP_ON really re-registered afterwards. */
#define PTPIP_APP_TABLE     0xC1F7DC3Cu
/* PTP/IP mode the application asked for (1 = PcWifiData "connect to computer"). */
#define PTPIP_MODE_BYTE     (*(volatile u8  *)0xC1F7DC28u)
/* WLAN data-path mode byte; 0 means nobody ever configured the data path. */
#define WLAN_DATA_MODE      (*(volatile u8  *)0xC18CAA10u)

/* Register an application callback in the PTP/IP event table.  mode 0 targets
 * the table at 0xC1F7DC3C, mode 1 the one at +0x18; each holds six slots and
 * the dispatcher (0x1031E4C4 / 0x1031E4EA) calls every slot with
 * (event code, payload pointer). */
#define FN_PTPIP_REG_CB     ((u32 (*)(u32, void *))0x103558D3u)

/* Probe cells live outside the PTP/IP context (0xC18111E8) on purpose: the
 * module's STOP clears that whole block, and the menu row is only redrawn when
 * the toggle is pressed, so the values have to survive until the next press. */
#define PTPIP_EV_CODE       (*(volatile u32 *)0xC1811AA0u)
/* Source-wrapper counters: the WDC transport calls the registered "source"
 * (stock: 0x1031E5CD) for every transport event.  We install our own wrapper
 * that records what arrived and then passes it straight to stock, so nothing
 * downstream changes. */
#define PTPIP_SRC_EV        (*(volatile u32 *)0xC1811AC0u)
#define PTPIP_SRC_CNT       (*(volatile u32 *)0xC1811AC4u)
#define PTPIP_SRC_W0        (*(volatile u32 *)0xC1811AC8u)
#define PTPIP_SRC_W1        (*(volatile u32 *)0xC1811ACCu)
#define PTPIP_EV_W0         (*(volatile u32 *)0xC1811AA4u)
#define PTPIP_EV_W1         (*(volatile u32 *)0xC1811AA8u)
#define PTPIP_EV_COUNT      (*(volatile u32 *)0xC1811AACu)
#define PTPIP_EV_CODE1      (*(volatile u32 *)0xC1811AB0u)
#define PTPIP_SEEDED        (*(volatile u32 *)0xC1811AB4u)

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

static void append_hex2(char *dst, u32 value, u32 max_len)
{
    static const char hexd[] = "0123456789ABCDEF";
    char buf[3];
    buf[0] = hexd[(value >> 4) & 0xFu];
    buf[1] = hexd[value & 0xFu];
    buf[2] = '\0';
    append_str(dst, buf, max_len);
}

static void append_hex4(char *dst, u32 value, u32 max_len)
{
    static const char hexd[] = "0123456789ABCDEF";
    char buf[5];
    u32 i;
    for (i = 0u; i < 4u; i++)
        buf[i] = hexd[(value >> ((3u - i) * 4u)) & 0xFu];
    buf[4] = '\0';
    append_str(dst, buf, max_len);
}

/* Application-level probe: the PTP/IP dispatcher calls this with the event code
 * and a payload pointer, so record both in scratch cells the status row shows.
 * This is the first half of the plan to answer PTP/IP ourselves: once the
 * payload layout is known the same callback can parse the packet and reply. */
static void ptpip_probe_cb(u32 code, const u32 *payload)
{
    /* The 0xA5A5 tag proves in the status row that this callback really ran;
     * without it a zero could just as well be untouched memory. */
    PTPIP_EV_CODE = 0xA5A50000u | (code & 0xFFFFu);
    if (PTPIP_EV_CODE1 == 0u)
        PTPIP_EV_CODE1 = 0xA5A50000u | (code & 0xFFFFu);
    PTPIP_EV_W0 = (payload != 0) ? payload[0] : 0u;
    PTPIP_EV_W1 = (payload != 0) ? payload[1] : 0u;
    PTPIP_EV_COUNT = PTPIP_EV_COUNT + 1u;

    /* Do NOT touch the session pool from here: this callback runs inside the
     * PTP/IP task, which holds the pool lock while dispatching, so allocating
     * or inserting a node here deadlocks the whole camera (seen in v26). */
}

/* Pass-through transport source.  The WDC transport calls whatever sits in the
 * registry's source slot with (event, payload); stock installs 0x1031E5CD
 * there.  Recording the event and then forwarding it keeps every downstream
 * behaviour identical, so this observes without changing anything. */
static void ptpip_source_cb(u32 ev, const u32 *payload)
{
    PTPIP_SRC_EV = ev;
    PTPIP_SRC_CNT = PTPIP_SRC_CNT + 1u;
    PTPIP_SRC_W0 = (payload != 0) ? payload[0] : 0u;
    PTPIP_SRC_W1 = (payload != 0) ? payload[1] : 0u;
    FN_PTPIP_SOURCE(ev, payload);
}

/* Session seeding (allocating the typed records 14/15 in the module pool at
 * 0xC1F7DC94 and signalling 0x02000000) was tried in v25/v26/v27 and removed:
 * it freezes the camera the moment Wi-Fi is enabled.  The two records alone do
 * not reproduce what stock's "connected" command path sets up, so the module
 * ends in a state it never leaves.  Keep this note until that path is known. */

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
        /* The row is only redrawn when this entry point runs, so report what the
         * PTP/IP layer handed to our callback during the session that just
         * ended: V = tagged event code, A/B = payload words, C = event count. */
        {
            char tail[4];
            st->text[0] = '\0';
            /* The row is a snapshot, so the transport counters are only
             * readable after the fact: switch Wi-Fi off and read them here. */
            append_str(st->text, "OFF E", sizeof(st->text));
            append_hex2(st->text, PTPIP_SRC_EV, sizeof(st->text));
            append_str(st->text, "C", sizeof(st->text));
            append_hex2(st->text, PTPIP_SRC_CNT, sizeof(st->text));
            append_str(st->text, "W", sizeof(st->text));
            append_hex4(st->text, PTPIP_SRC_W0, sizeof(st->text));
            append_str(st->text, " V", sizeof(st->text));
            append_hex2(st->text, PTPIP_EV_CODE >> 24, sizeof(st->text));
            append_hex2(st->text, PTPIP_EV_CODE, sizeof(st->text));
            append_str(st->text, "F", sizeof(st->text));
            append_hex2(st->text, PTPIP_EV_CODE1 >> 24, sizeof(st->text));
            append_hex2(st->text, PTPIP_EV_CODE1, sizeof(st->text));
            tail[0] = 'C';
            tail[1] = (char)('0' + (u32)(PTPIP_EV_COUNT > 9u ? 9u : PTPIP_EV_COUNT));
            tail[2] = '\0';
            append_str(st->text, tail, sizeof(st->text));
        }
        return 1u;
    }

    struct wifi_connect_cfg conn;
    struct wifi_netif_cfg netif;
    u32 want_ptpip = 1u;
    u32 seen = 0u;
    u32 slot = 0u;
    u32 peer = 0u;
    u32 apps = 0u;
    u32 conn0 = 0u;
    u32 conn1 = 0u;
    u32 pmode = 0u;
    u32 dmode = 0u;
    u32 seq = 0u;
    if (!load_wifi_cfg(&conn, &netif, &want_ptpip)) {
        st->last_err = 1u;
        copy_str(st->text, "Missing WIFI.CONF", sizeof(st->text));
        return 0u;
    }

    static const char cc[4] = "US";
    seq = st->last_err + 1u;   /* bring-up counter, shown as N<digit> */
    PTPIP_EV_CODE = 0u;
    PTPIP_SRC_EV = 0u;
    PTPIP_SRC_CNT = 0u;
    PTPIP_SRC_W0 = 0u;
    PTPIP_SRC_W1 = 0u;
    PTPIP_EV_CODE1 = 0u;
    PTPIP_EV_W0 = 0u;
    PTPIP_EV_W1 = 0u;
    PTPIP_EV_COUNT = 0u;
    PTPIP_SEEDED = 0u;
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
        /* Take the source slot but keep forwarding to stock (see the wrapper). */
        FN_SET_SOURCE((void *)ptpip_source_cb);
        FN_SLEEP_MS(20u);
        FN_PTPIP_APP_ON();
        FN_SLEEP_MS(50u);

        /* Register our own application callback in the same table stock uses,
         * so the PTP/IP layer reports its events to us instead of to a handler
         * that only raises UI notifications. */
        (void)FN_PTPIP_REG_CB(0u, (void *)ptpip_probe_cb);
        FN_SLEEP_MS(20u);

        /* The transport never delivers the "connected" command stock uses to
         * give the module its session numbers (0x1031E59A -> flag 0x02000000
         * -> 0x1031EA30), so both stay 0 and every "connected" event is
         * discarded by the number check.  Seed them with the connection number
         * the network core itself reported in InitCommandAck (1) and see
         * whether the gate then opens; the status row shows S<c0><c1>. */
        PTPIP_SESSION0_CONN = 1u;
        PTPIP_SESSION1_CONN = 1u;

        /* Session seeding was tried in v25/v27 and abandoned: creating the two
         * typed records (14/15) in the module's pool and signalling
         * 0x02000000 freezes the camera as soon as Wi-Fi is switched on, both
         * from the event callback (v26, pool lock held by the task) and from
         * this menu task (v27).  The records alone are not what stock does, so
         * the module walks into a state it cannot leave.  Left out until the
         * real "connected" command path is understood. */

        /* Configure the WLAN data path BEFORE the listener exists.  The network
         * core binds its payload route when it creates the listen socket, so a
         * mode set afterwards (v16) leaves D3 but still no route for PTP
         * OperationRequests.  Stock PcWifiData.c does the same ordering:
         * 0x1039274E(mode) first, then 0x10393648(listen). */
        if (WLAN_DATA_MODE != 3u) {
            FN_WLAN_DATA_MODE(3u);
            FN_SLEEP_MS(100u);
        }

        /* Let stock's own listen entry (PcWifiData.c 0x103A78BA) create the
         * listener: it picks the protocol number from [0xC291FB10+4], copies
         * the camera's own address, then calls 0x10393648 itself, so whatever
         * bookkeeping stock performs around the listener happens as well.  If
         * it refuses (mode not 0/1, or already listening) fall back to asking
         * WDC directly, which is what every earlier version did. */
        (void)FN_PTPIP_STOCK_LISTEN();
        FN_SLEEP_MS(200u);
        if (WDC_LISTEN_SLOT == 0u) {
            listen.ip = 0u;
            listen.port = 15740u;
            listen.mode = 3u;
            listen.pad = 0u;
            FN_WDC_LISTEN(&listen, (void *)dummy_cb);
            FN_SLEEP_MS(50u);
        }
        slot = WDC_LISTEN_SLOT;

        /* Wait up to 15 s for the first peer.  The menu task blocks here, so a
         * client that keeps retrying lands within a second or two and the wait
         * ends early; the numbers are then shown in the menu status row. */
        for (u32 i = 0; i < 60u; i++) {
            if (WDC_CONNECTED != 0u) {
                seen = 1u;
                break;
            }
            FN_SLEEP_MS(250u);
        }

        /* Re-assert the session numbers after the transport has finished its
         * own connection bookkeeping, then give the client time to reconnect
         * so the "connected" event can pass the number check. */
        if (seen != 0u) {
            FN_SLEEP_MS(300u);
            PTPIP_SESSION0_CONN = 1u;
            PTPIP_SESSION1_CONN = 1u;
            FN_SLEEP_MS(100u);
        }

        /* The peer address is only stored by a "connected" event, so give the
         * client time to reconnect now that the sessions exist. */
        for (u32 i = 0; i < 40u; i++) {
            if (PTPIP_PEER_IP != 0u)
                break;
            FN_SLEEP_MS(250u);
        }
        peer = PTPIP_PEER_IP;

        /* Which connection numbers did the PTP/IP stack record for its two
         * sessions?  The "connected" event is only accepted when the number it
         * carries matches one of these, so a 0 here means no session was ever
         * created for this connection -- and the peer address could then never
         * be stored, no matter how many times the client reconnects. */
        conn0 = *(volatile u8 *)(PTPIP_CTX + 0x58u);
        conn1 = *(volatile u8 *)(PTPIP_CTX + 0x68u);
        pmode = PTPIP_MODE_BYTE;
        dmode = WLAN_DATA_MODE;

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
    st->last_err = seq;
    if (want_ptpip != 0u) {
        char at[4];
        char sb[5];
        char md[6];

        /* The menu row is narrow and truncates from the right, so the values
         * that decide the next step go first:
         *   S<c0><c1> = connection numbers the PTP/IP stack recorded
         *   M<m>      = PTP/IP mode the app asked for (0xC1F7DC28, want 1)
         *   D<d>      = WLAN data-path mode (0xC18CAA10, 0 = never set)
         *   I<hex>    = peer address stored for the first session
         * e.g. "S11 M1D3 I6601A8C0" */
        /* The row truncates on the right, so the probe values go first:
         *   V<code> = last PTP/IP event code our callback saw
         *   A<w0>   = first payload word, B<w1> = second, C<n> = event count
         * followed by the session / mode diagnostics. */
        st->text[0] = '\0';
        /* Transport-source wrapper counters come first: E<event> C<count>
         * W<first payload word> tell whether the WDC layer hands us transport
         * events at all, and what they carry. */
        append_str(st->text, "E", sizeof(st->text));
        append_hex2(st->text, PTPIP_SRC_EV, sizeof(st->text));
        append_str(st->text, "C", sizeof(st->text));
        append_hex2(st->text, PTPIP_SRC_CNT, sizeof(st->text));
        append_str(st->text, "W", sizeof(st->text));
        append_hex4(st->text, PTPIP_SRC_W0, sizeof(st->text));
        append_str(st->text, " ", sizeof(st->text));
        append_str(st->text, "V", sizeof(st->text));
        append_hex2(st->text, PTPIP_EV_CODE >> 24, sizeof(st->text));
        append_hex2(st->text, PTPIP_EV_CODE, sizeof(st->text));
        append_str(st->text, "A", sizeof(st->text));
        append_hex4(st->text, PTPIP_EV_W0, sizeof(st->text));
        append_str(st->text, "B", sizeof(st->text));
        append_hex4(st->text, PTPIP_EV_W1, sizeof(st->text));
        md[0] = 'C';
        md[1] = (char)('0' + (u32)(PTPIP_EV_COUNT > 9u ? 9u : PTPIP_EV_COUNT));
        md[2] = 'P';
        md[3] = (char)('0' + (u32)(apps > 9u ? 9u : apps));
        md[4] = ' ';
        md[5] = '\0';
        append_str(st->text, md, sizeof(st->text));
        sb[0] = 'S';
        sb[1] = (char)('0' + (conn0 > 9u ? 9u : conn0));
        sb[2] = (char)('0' + (conn1 > 9u ? 9u : conn1));
        sb[3] = ' ';
        sb[4] = '\0';
        append_str(st->text, sb, sizeof(st->text));
        md[0] = 'M';
        md[1] = (char)('0' + (pmode > 9u ? 9u : pmode));
        md[2] = 'D';
        md[3] = (char)('0' + (dmode > 9u ? 9u : dmode));
        md[4] = ' ';
        md[5] = '\0';
        append_str(st->text, md, sizeof(st->text));
        md[0] = 'N';
        md[1] = (char)('0' + (u32)(seq % 10u));
        md[2] = 'E';
        md[3] = (char)('0' + (seen != 0u ? 1u : 0u));
        md[4] = '\0';
        append_str(st->text, md, sizeof(st->text));
        (void)apps;
        (void)slot;
        (void)at;
        (void)peer;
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
