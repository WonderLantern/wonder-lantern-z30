/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * Core runtime v2 for Z30/WL.PATCH (Phase 3), linked into the card tail by
 * z30_extensions.features.card.core_rt at its allocated address.
 *
 *   - core_jpeg_dispatch: the pre-JPEG pixel bus (built-in raw clients + mod clients)
 *   - core_pool_event:    stock pool teardown / is-empty notification (built-in
 *                         listeners such as photo_lut, then the lease manager)
 *   - lease manager:      owner-bound image-pool leases with a busy lock
 *   - get_service:        "wl.camera", "wl.file", "wl.draw", "wl.stock" (v5)
 *   - Mods page (v3/v4):  Extensions > Mods list and per-mod page, MODS.LST toggles,
 *                         register_menu (declarative ACTION / SWITCH / CHOICE items)
 *
 * Body-specific addresses come in as -D constants (RT_*); tables shared with the
 * assembly part of Core come in as linker symbols (--defsym). Nothing here is
 * Z30-specific apart from those constants.
 */
#include "wl_sdk.h"

typedef uint32_t u32;
typedef uint16_t u16;
typedef uint8_t u8;

#define FN(addr, type) ((type)(uintptr_t)((addr) | 1u))

/* ---- tables allocated by core_api.py (linker symbols) ---- */
extern volatile u32 core_ctl[4];            /* owner, sealed, overlay rounds, ticks */
extern volatile u32 core_boot_guard[1];     /* countdown to deleting .BOOTING */
extern volatile u32 core_api_table[];       /* the published wl_core_api_t */
extern volatile u32 core_registry[];        /* count, then 12-word records: name[28], result, diag[4] */
extern volatile u32 core_tick_live[];
extern volatile u32 core_tick_stage[];
extern volatile u32 core_tick_owner[];
extern volatile u32 core_overlay_live[];
extern volatile u32 core_overlay_stage[];
extern volatile u32 core_overlay_owner[];
extern volatile u32 core_ptp_live[];
extern volatile u32 core_ptp_stage[];
extern volatile u32 core_ptp_owner[];
extern volatile u32 core_jpeg_live[];       /* count, {priority, fn, ctx, kind} * n */
extern volatile u32 core_jpeg_stage[];
extern volatile u32 core_jpeg_owner[];
extern volatile u32 core_hook_live[];       /* count, {priority, fn, ctx, slot} * n (v7 shared hooks) */
extern volatile u32 core_hook_stage[];
extern volatile u32 core_hook_owner[];
extern volatile u32 core_service_stage[];   /* count, {0, table, 0, name hash} * n (v8 mod services) */
extern volatile u32 core_service_owner[];
extern volatile u32 core_hook_slots[];      /* per slot: site, length, continue, stock[12], replay[RT_HOOK_REPLAY] */
extern const u32 core_hook_tramp[];         /* per slot: Thumb addresses of its before / after trampolines */
extern const volatile u32 core_pool_listeners[];   /* count, fn(pool_idx) * n */
extern const u32 core_stock_table[];        /* count, then wl_stock_entry_t * count (profile exports) */

#define CTL_OWNER  0
#define CTL_SEALED 1
#define CTL_ROUNDS 2
#define CTL_TICKS  3

#define JPEG_KIND_RAW 0u   /* built-in: fn(args, capture, site) */
#define JPEG_KIND_MOD 1u   /* mod: fn(const wl_jpeg_frame_t *, ctx) */

/* ---- freestanding helpers (gcc may emit calls to these) ---- */
void *memset(void *dst, int value, unsigned int n) {
    u8 *d = (u8 *)dst;
    while (n--) {
        *d++ = (u8)value;
    }
    return dst;
}

void *memcpy(void *dst, const void *src, unsigned int n) {
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    while (n--) {
        *d++ = *s++;
    }
    return dst;
}

static inline void dmb(void) { __asm__ volatile("dmb ish" ::: "memory"); }

typedef void (*cache_fn_t)(void *addr, u32 len);

void core_lease_drop_owner(u32 owner);
u32 core_mod_check(const char *path, u32 crc);
static int file_read(const char *path, void *buf, u32 max, u32 *got);
static void core_write_log(const wl_loader_info_t *info);
static volatile u32 g_log_pending;      /* 1: append the mod report to WL.LOG once the loader is done */

static const char g_list_path[] = "A:\\Z30\\MODS\\MODS.LST";
static const char g_mod_dir[] = "A:\\Z30\\MODS\\";
static const char g_booting_path[] = "A:\\Z30\\MODS\\.BOOTING";
static const char g_test_pat_path[] = "A:\\Z30\\TEST.PAT";

/* ======================= bus registration / staging / seal ======================= */

int core_register_tick(u32 period_ms, void (*fn)(void *), void *ctx) {
    if (!fn || core_ctl[CTL_SEALED]) return 0;
    u32 count = core_tick_stage[0];
    if (count >= RT_MAX_TICK_CBS) return 0;
    u32 ticks = (period_ms + 25u) / 50u;
    if (!ticks) ticks = 1u;
    volatile u32 *e = &core_tick_stage[1u + count * 4u];
    e[0] = ticks;
    e[1] = 0u;
    e[2] = (u32)(uintptr_t)fn;
    e[3] = (u32)(uintptr_t)ctx;
    core_tick_owner[count] = core_ctl[CTL_OWNER];
    core_tick_stage[0] = count + 1u;
    return 1;
}

static int sorted_register(volatile u32 *stage, volatile u32 *owners, u32 max_cbs,
                           u32 kind, u32 priority, u32 fn, u32 ctx) {
    if (!fn || core_ctl[CTL_SEALED]) return 0;
    u32 count = stage[0];
    if (count >= max_cbs) return 0;
    u32 pos = count;
    while (pos > 0u) {
        volatile u32 *prev = &stage[1u + (pos - 1u) * 4u];
        if (prev[0] <= priority) break;
        prev[4] = prev[0];
        prev[5] = prev[1];
        prev[6] = prev[2];
        prev[7] = prev[3];
        owners[pos] = owners[pos - 1u];
        --pos;
    }
    volatile u32 *dst = &stage[1u + pos * 4u];
    dst[0] = priority;
    dst[1] = fn;
    dst[2] = ctx;
    dst[3] = kind;
    owners[pos] = core_ctl[CTL_OWNER];
    stage[0] = count + 1u;
    return 1;
}

int core_register_overlay(u32 priority, void (*fn)(void *), void *ctx) {
    return sorted_register(core_overlay_stage, core_overlay_owner, RT_MAX_OVERLAY_CBS,
                           0u, priority, (u32)(uintptr_t)fn, (u32)(uintptr_t)ctx);
}

int core_register_jpeg(u32 priority, wl_jpeg_pre_fn_t fn, void *ctx) {
    return sorted_register(core_jpeg_stage, core_jpeg_owner, RT_MAX_JPEG_CBS,
                           JPEG_KIND_MOD, priority, (u32)(uintptr_t)fn, (u32)(uintptr_t)ctx);
}

int core_ptp_register(u32 opcode, void *(*fn)(u32, void *), void *ctx) {
    if (!fn || core_ctl[CTL_SEALED]) return 0;
    u32 count = core_ptp_stage[0];
    if (count >= RT_MAX_PTP_CBS) return 0;
    volatile u32 *e = &core_ptp_stage[1u + count * 3u];
    e[0] = opcode;
    e[1] = (u32)(uintptr_t)fn;
    e[2] = (u32)(uintptr_t)ctx;
    core_ptp_owner[count] = core_ctl[CTL_OWNER];
    core_ptp_stage[0] = count + 1u;
    return 1;
}

static void bus_drop(volatile u32 *stage, volatile u32 *owners, u32 stride_words, u32 owner) {
    u32 count = stage[0], dst = 0u;
    for (u32 src = 0u; src < count; ++src) {
        if (owners[src] == owner) continue;
        if (src != dst) {
            owners[dst] = owners[src];
            volatile u32 *s = &stage[1u + src * stride_words];
            volatile u32 *d = &stage[1u + dst * stride_words];
            for (u32 w = 0u; w < stride_words; ++w) d[w] = s[w];
        }
        ++dst;
    }
    stage[0] = dst;
}

static void bus_publish(const volatile u32 *stage, volatile u32 *live, u32 stride_words) {
    u32 count = stage[0];
    u32 total = count * stride_words;
    for (u32 i = 0u; i < total; ++i) live[1u + i] = stage[1u + i];
    dmb();
    live[0] = count;
    dmb();
}

void core_drop_owner(u32 owner) {
    bus_drop(core_tick_stage, core_tick_owner, 4u, owner);
    bus_drop(core_overlay_stage, core_overlay_owner, 4u, owner);
    bus_drop(core_ptp_stage, core_ptp_owner, 3u, owner);
    bus_drop(core_jpeg_stage, core_jpeg_owner, 4u, owner);
    bus_drop(core_hook_stage, core_hook_owner, 4u, owner);
    bus_drop(core_service_stage, core_service_owner, 4u, owner);
    core_lease_drop_owner(owner);
}

void core_seal(void) {
    bus_publish(core_tick_stage, core_tick_live, 4u);
    bus_publish(core_overlay_stage, core_overlay_live, 4u);
    bus_publish(core_ptp_stage, core_ptp_live, 3u);
    bus_publish(core_jpeg_stage, core_jpeg_live, 4u);
    bus_publish(core_hook_stage, core_hook_live, 4u);
    core_ctl[CTL_OWNER] = 0u;
    core_ctl[CTL_SEALED] = 1u;
    core_api_table[11u] |= WL_CORE_STATUS_SEALED;
    dmb();
}

/* ============================ bus dispatchers ============================ */

void core_tick_dispatch(void) {
    if (g_log_pending) {
        const wl_loader_info_t *info = (const wl_loader_info_t *)(uintptr_t)core_api_table[3u];
        if (*(volatile u32 *)(uintptr_t)info->cell_addr & RT_LOADER_DONE) {
            g_log_pending = 0u;
            core_write_log(info);
        }
    }
    u32 guard = core_boot_guard[0];
    if (guard) {
        u32 ticks = core_ctl[CTL_TICKS] + 1u;
        core_ctl[CTL_TICKS] = ticks;
        if (guard > 1u) {
            core_boot_guard[0] = guard - 1u;
        } else {
#if RT_HAS_DRAW
            int ready = core_ctl[CTL_ROUNDS] >= RT_BOOT_CLEAR_OVERLAY_ROUNDS ||
                        ticks >= RT_BOOT_CLEAR_MAX_TICKS;
#else
            int ready = 1;
#endif
            if (ready) {
                core_boot_guard[0] = 0u;
                FN(RT_FILE_DELETE, u32 (*)(const char *))(g_booting_path);
            }
        }
    }
    u32 n = core_tick_live[0];
    for (u32 i = 0u; i < n; ++i) {
        volatile u32 *e = &core_tick_live[1u + i * 4u];
        u32 next = e[1] + 1u;
        if (next >= e[0]) {
            e[1] = 0u;
            ((void (*)(void *))(uintptr_t)e[2])((void *)(uintptr_t)e[3]);
        } else {
            e[1] = next;
        }
    }
}

void core_overlay_dispatch(void) {
    core_ctl[CTL_ROUNDS] = core_ctl[CTL_ROUNDS] + 1u;
    u32 n = core_overlay_live[0];
    for (u32 i = 0u; i < n; ++i) {
        const volatile u32 *e = &core_overlay_live[1u + i * 4u];
        ((void (*)(void *))(uintptr_t)e[1])((void *)(uintptr_t)e[2]);
    }
}

void *core_ptp_dispatch(u32 opcode) {
    u32 n = core_ptp_live[0];
    for (u32 i = 0u; i < n; ++i) {
        const volatile u32 *e = &core_ptp_live[1u + i * 3u];
        if (e[0] != opcode) continue;
        void *rec = ((void *(*)(u32, void *))(uintptr_t)e[1])(opcode, (void *)(uintptr_t)e[2]);
        if (rec) return rec;
    }
    return 0;
}

/* ======================= PTP ModFileOp (0x9FFA) ======================= */

u32 core_ptp_mod_idle(void) { return 0u; }

u32 core_ptp_mod_file(void *session, const u32 *cmd) {
    (void)session;
    u32 resp = RT_PTP_INVALID_PARAM;
    if (cmd && cmd[0] >= 28u) {
        u32 op = cmd[3];
        char name[16];
        memcpy(name + 0, &cmd[4], 4u);
        memcpy(name + 4, &cmd[5], 4u);
        memcpy(name + 8, &cmd[6], 4u);
        name[12] = 0;
        char path[48];
        u32 pos = 0u;
        while (g_mod_dir[pos]) {
            path[pos] = g_mod_dir[pos];
            ++pos;
        }
        u32 nlen = 0u;
        int bad = 0;
        while (nlen < 12u && name[nlen]) {
            char ch = name[nlen];
            if (ch == '/' || ch == '\\' || ch == ':') {
                bad = 1;
                break;
            }
            path[pos++] = ch;
            ++nlen;
        }
        path[pos] = 0;
        if (!bad && nlen) {
            if (op == 1u) {
                FN(RT_FILE_DELETE, u32 (*)(const char *))(path);
                u32 rc = FN(RT_FILE_RENAME, u32 (*)(const char *, const char *))(g_test_pat_path, path);
                resp = rc == RT_SUCCESS ? RT_PTP_OK : RT_PTP_GENERAL_ERROR;
            } else if (op == 2u) {
                u32 rc = FN(RT_FILE_DELETE, u32 (*)(const char *))(path);
                resp = rc == RT_SUCCESS ? RT_PTP_OK : RT_PTP_GENERAL_ERROR;
            } else if (op == 3u && cmd[0] >= 32u) {
                resp = core_mod_check(path, cmd[7]) ? RT_PTP_OK : RT_PTP_GENERAL_ERROR;
            }
        }
    }
    FN(RT_PTP_RESPOND, void (*)(const void *, u32, u32, u32, u32))(cmd, resp, 0u, 0u, 0u);
    return 0u;
}

typedef struct ptp_mod_rec {
    u32 opcode, f1, f2, f3;
    u32 (*handler)(void *, const u32 *);
    u32 (*idle1)(void);
    u32 (*idle2)(void);
} ptp_mod_rec_t;

static const ptp_mod_rec_t g_ptp_mod_rec = {
    RT_OP_MOD_FILE, 1u, 0u, 0u, core_ptp_mod_file, core_ptp_mod_idle, core_ptp_mod_idle,
};

const void *core_ptp_mod_lookup(u32 opcode, void *ctx) {
    (void)opcode;
    (void)ctx;
    return &g_ptp_mod_rec;
}

/* =========================== MODS.LST loader & init =========================== */

static int file_open_raw(u32 obj[12], const char *path, u32 mode) {
    memset(obj, 0, 48u);
    obj[2] = 0xFFFFFFFFu;
    FN(RT_SET_PATH, u32 (*)(void *, const char *))(obj, path);
    if (FN(RT_OPEN, u32 (*)(void *, u32, u32))(obj, mode, 0u) == RT_SUCCESS) return 1;
    if ((int32_t)obj[2] >= 0) FN(RT_FD_CLOSE, u32 (*)(u32))(obj[2]);
    return 0;
}

static void cache_range(void *buf, u32 len);

/*
 * The resident loader reads a .PAT body into a fresh pool block with the native READ,
 * which fills it by DMA, and checks the CRC without cache maintenance. That block is
 * usually the one the previous .PAT body used, whose lines the CPU still holds from
 * the previous CRC pass, so the check sees the old bytes (S=07 on the camera while the
 * card file is good). Allocate the block the loader will get (same size), clean and
 * invalidate it, and free it, so the loader's DMA read lands in uncached memory.
 */
static void core_prime_body(const wl_loader_info_t *info, const char *path) {
    u32 obj[12], head[6], n = 0u;
    if (!file_open_raw(obj, path, 0u)) return;
    u32 rc = FN(RT_READ, u32 (*)(void *, void *, u32, u32 *))(obj, head, sizeof(head), &n);
    FN(RT_CLOSE, u32 (*)(void *))(obj);
    if (rc != RT_SUCCESS || n != sizeof(head) || head[4] < 8u || head[4] > RT_MOD_BODY_MAX) return;
    void *block = info->pool_alloc(head[4], 0u);
    if (!block) return;
    cache_range(block, head[4]);
    info->pool_free(block);
}

static const wl_loader_info_t *g_info;

void core_load_mods(const wl_loader_info_t *info) {
    g_info = info;
    u32 obj[12];
    if (file_open_raw(obj, g_booting_path, 0u)) {
        FN(RT_CLOSE, u32 (*)(void *))(obj);
        core_api_table[11u] |= WL_CORE_STATUS_CRASH_SKIP;
        return;
    }
    if (!file_open_raw(obj, g_list_path, 0u)) return;
    char *buf = (char *)info->pool_alloc(RT_MOD_LIST_BUF, 0u);
    if (!buf) {
        FN(RT_CLOSE, u32 (*)(void *))(obj);
        return;
    }
    u32 total = 0u;
    while (total < RT_MOD_LIST_BUF - 1u) {
        u32 n = 0u;
        u32 rc = FN(RT_READ, u32 (*)(void *, void *, u32, u32 *))(obj, buf + total, (RT_MOD_LIST_BUF - 1u) - total, &n);
        if (rc != RT_SUCCESS || !n) break;
        total += n;
    }
    buf[total] = 0;
    FN(RT_CLOSE, u32 (*)(void *))(obj);

    if (file_open_raw(obj, g_booting_path, RT_CREATE)) {
        FN(RT_CLOSE, u32 (*)(void *))(obj);
        core_ctl[CTL_ROUNDS] = 0u;
        core_ctl[CTL_TICKS] = 0u;
        core_boot_guard[0] = RT_BOOT_CLEAR_TICKS;
    }

    const char *p = buf;
    for (;;) {
        while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') ++p;
        if (!*p) break;
        if (*p == '#' || *p == ';') {
            while (*p && *p != '\n') ++p;
            if (*p == '\n') ++p;
            continue;
        }
        char path[64];
        u32 pos = 0u;
        while (g_mod_dir[pos]) {
            path[pos] = g_mod_dir[pos];
            ++pos;
        }
        u32 dir_len = pos;
        u32 tok_len = 0u;
        while (*p && *p != '\r' && *p != '\n' && *p != ' ' && *p != '\t' && *p != '#' && *p != ';') {
            if (tok_len < 47u) path[pos++] = *p;
            ++tok_len;
            ++p;
        }
        path[pos] = 0;
        if (tok_len) {
            u32 idx = core_registry[0];
            if (idx >= RT_MAX_MODS) break;
            volatile u32 *rec = &core_registry[1u + idx * 12u];
            core_ctl[CTL_OWNER] = idx + 1u;
            for (u32 w = 0u; w < 12u; ++w) rec[w] = 0u;
            volatile char *name = (volatile char *)rec;
            for (u32 k = 0u; k < 27u && path[dir_len + k]; ++k) name[k] = path[dir_len + k];
            u32 diag[4];
            core_prime_body(info, path);
            int res = info->load_file(path, diag);
            if (res == 7) {             /* CRC mismatch: prime again and read once more */
                core_prime_body(info, path);
                res = info->load_file(path, diag);
            }
            rec[7] = (u32)res;
            rec[8] = diag[0];
            rec[9] = diag[1];
            rec[10] = diag[2];
            rec[11] = diag[3];
            core_registry[0] = idx + 1u;
            if (res == 1) core_api_table[9u] = core_api_table[9u] + 1u;
            else core_drop_owner(idx + 1u);
        }
        while (*p && *p != '\n') ++p;
        if (*p == '\n') ++p;
    }
    info->pool_free(buf);
}

/* ============================ WL.LOG mod report ============================ */
/*
 * The resident loader writes its one WL.LOG line (truncating the file) after Core's
 * init has returned, and sets DONE in its cell once that line is on the card. On the
 * first tick after that, Core rewrites WL.LOG as: the loader's line, one CORE line,
 * and one MOD line per MODS.LST entry, so the card says what loaded and why the rest
 * did not (tools/read_wl_log.py reads it):
 *
 *   CORE A=<api version> N=<loaded> L=<listed> X=<core_status: 1 crash skip, 2 sealed>
 *   MOD <file> S=<load result> B=<tail base> T=<tail size> E=<edit count> F=<detail>
 *
 * S uses the loader's result codes (loader.RESULTS); B T E F are load_file's diag[4].
 */
#define LOG_KEEP 256u       /* bytes of the loader's line kept in front */
#define LOG_LINE 96u        /* room per CORE / MOD line */

static const char g_log_path[] = "A:\\Z30\\WL.LOG";

static void log_str(char *buf, u32 *at, const volatile char *s, u32 max) {
    for (u32 k = 0u; k < max && s[k]; ++k) buf[(*at)++] = s[k];
}

static void log_field(char *buf, u32 *at, char label, u32 v, u32 digits) {
    buf[(*at)++] = ' ';
    buf[(*at)++] = label;
    buf[(*at)++] = '=';
    while (digits--) {
        u32 d = (v >> (digits * 4u)) & 15u;
        buf[(*at)++] = (char)(d < 10u ? '0' + d : 'A' + d - 10u);
    }
}

static void log_eol(char *buf, u32 *at) {
    buf[(*at)++] = '\r';
    buf[(*at)++] = '\n';
}

static void core_write_log(const wl_loader_info_t *info) {
    u32 count = core_registry[0];
    char *buf = (char *)info->pool_alloc(LOG_KEEP + (1u + count) * LOG_LINE, 0u);
    if (!buf) return;
    u32 at = 0u;
    file_read(g_log_path, buf, LOG_KEEP, &at);
    if (at && buf[at - 1u] != '\n') log_eol(buf, &at);
    log_str(buf, &at, "CORE", 4u);
    log_field(buf, &at, 'A', core_api_table[1u], 2u);
    log_field(buf, &at, 'N', core_api_table[9u], 2u);
    log_field(buf, &at, 'L', count, 2u);
    log_field(buf, &at, 'X', core_api_table[11u], 2u);
    log_eol(buf, &at);
    for (u32 i = 0u; i < count; ++i) {
        const volatile u32 *rec = &core_registry[1u + i * 12u];
        log_str(buf, &at, "MOD ", 4u);
        log_str(buf, &at, (const volatile char *)rec, 27u);
        log_field(buf, &at, 'S', rec[7], 2u);
        log_field(buf, &at, 'B', rec[8], 8u);
        log_field(buf, &at, 'T', rec[9], 8u);
        log_field(buf, &at, 'E', rec[10], 8u);
        log_field(buf, &at, 'F', rec[11], 8u);
        log_eol(buf, &at);
    }
    u32 obj[12];
    if (file_open_raw(obj, g_log_path, RT_CREATE)) {
        u32 n = 0u;
        FN(RT_CACHE_CLEAN, cache_fn_t)(buf, at);
        FN(RT_FD_WRITE, u32 (*)(u32, const void *, u32, u32 *))(obj[2], buf, at, &n);
        FN(RT_CLOSE, u32 (*)(void *))(obj);
    }
    info->pool_free(buf);
}

int core_init(const wl_loader_info_t *info, u32 tail_base, u32 tail_size) {
    (void)tail_base;
    (void)tail_size;
    core_api_table[3u] = (u32)(uintptr_t)info;
    volatile u32 *cell = (volatile u32 *)(uintptr_t)info->debug_cell_addr;
    if (cell) {
        u8 *state = (u8 *)(uintptr_t)*cell;
        if (!state) {
            state = (u8 *)info->pool_alloc(RT_DEBUG_STATE_BYTES, 0u);
            if (!state) return 1;
            memset(state, 0, RT_DEBUG_STATE_BYTES);
            *cell = (u32)(uintptr_t)state;
        }
        *(volatile u32 *)(state + 0x60u) = (u32)(uintptr_t)core_ptp_dispatch;
        *(volatile u32 *)(state + 0x64u) = (u32)(uintptr_t)core_api_table;
        dmb();
        core_ptp_register(RT_OP_MOD_FILE, (void *(*)(u32, void *))core_ptp_mod_lookup, 0);
        core_load_mods(info);
        if (core_registry[0] || (core_api_table[11u] & WL_CORE_STATUS_CRASH_SKIP)) g_log_pending = 1u;
        core_seal();
    }
    return 1;
}

/* =============================== JPEG bus =============================== */

static u32 site_kind(u32 site) {
    if (site == RT_SITE0) return WL_JPEG_SITE_MAIN;
    if (site == RT_SITE1) return WL_JPEG_SITE_SECOND;
    if (site == RT_SITE2) return WL_JPEG_SITE_DERIVED;
    if (site == RT_SITE3) return WL_JPEG_SITE_DERIVED + 1u;
    return WL_JPEG_SITE_DERIVED + 2u;
}

/* Stock encoder descriptor (*args): u8 format, u16 y stride @2, c stride @4,
 * u16 width @0xA, height @0xC, y plane @0x14, c plane @0x18. */
static int make_frame(wl_jpeg_frame_t *f, void *args, void *capture, u32 site) {
    if (!args) return 0;
    const u8 *d = *(const u8 *const *)args;
    if (!d) return 0;
    u32 fmt = d[0];
    if (fmt != WL_PIX_NV16 && fmt != WL_PIX_NV12) return 0;
    u32 w = *(const u16 *)(d + 0xA), h = *(const u16 *)(d + 0xC);
    u32 ys = *(const u16 *)(d + 2), cs = *(const u16 *)(d + 4);
    u8 *y = *(u8 *const *)(d + 0x14), *c = *(u8 *const *)(d + 0x18);
    if (!w || !h || ys < w || cs < w || !y || !c) return 0;
    f->size = sizeof(*f);
    f->format = fmt;
    f->width = w;
    f->height = h;
    f->y = y;
    f->c = c;
    f->y_stride = ys;
    f->c_stride = cs;
    f->site = site_kind(site);
    f->raw_args = args;
    f->raw_capture = capture;
    return 1;
}

/* Row by row keeps each call inside the stock line-maintenance branch (no whole-cache op). */
static void frame_rows(const wl_jpeg_frame_t *f, u32 fn_addr) {
    cache_fn_t fn = FN(fn_addr, cache_fn_t);
    u32 len = (f->width + 1u) & ~1u;
    for (u32 row = 0; row < f->height; ++row) {
        fn(f->y + row * f->y_stride, f->width);
    }
    u32 crows = f->format == WL_PIX_NV12 ? (f->height + 1u) >> 1 : f->height;
    for (u32 row = 0; row < crows; ++row) {
        fn(f->c + row * f->c_stride, len);
    }
}

/* Called by the Core-owned gate at the stock encode gateway for capture-context sites. */
void core_jpeg_dispatch(void *args, void *capture, u32 site) {
    u32 n = core_jpeg_live[0];
    wl_jpeg_frame_t frame;
    int have = -1;
    for (u32 i = 0; i < n; ++i) {
        const volatile u32 *e = &core_jpeg_live[1u + i * 4u];
        u32 fn = e[1], ctx = e[2], kind = e[3];
        if (kind == JPEG_KIND_RAW) {
            ((void (*)(void *, void *, u32))(uintptr_t)fn)(args, capture, site);
            continue;
        }
        if (have < 0) {
            have = make_frame(&frame, args, capture, site);
        }
        if (!have) {
            continue;
        }
        frame_rows(&frame, RT_CACHE_CLEAN_INVALIDATE);
        ((wl_jpeg_pre_fn_t)(uintptr_t)fn)(&frame, (void *)(uintptr_t)ctx);
        frame_rows(&frame, RT_CACHE_CLEAN);
    }
}

/* ============================ shared hooks (v7) ============================ */

#define SLOT_WORDS (6u + RT_HOOK_REPLAY / 4u)
#define SLOT_REPLAY 6u                     /* word index of the replay in a slot */
#define HOOK_AFTER 0x100u                  /* chain code: slot | HOOK_AFTER for after-clients */

/* Called by a slot trampoline with the saved {r0-r12, lr} of the hooked code; SLOT is the slot,
 * | HOOK_AFTER after the displaced instructions ran. */
void core_hook_dispatch(u32 *regs, u32 slot) {
    u32 n = core_hook_live[0];
    for (u32 i = 0; i < n; ++i) {
        const volatile u32 *e = &core_hook_live[1u + i * 4u];
        if (e[3] == slot) {
            ((wl_hook_fn_t)(uintptr_t)e[1])(regs, (void *)(uintptr_t)e[2]);
        }
    }
}

/* One resident apply_edits() record: write NEW over SIZE bytes at ADDRESS that hold OLD. */
static int put_code(u32 address, const u8 *old, const u8 *new_bytes, u32 size) {
    u32 rec[2u + 2u * RT_HOOK_REPLAY / 4u];
    u8 *b = (u8 *)&rec[2];
    if (!g_info || !g_info->apply_edits || size > RT_HOOK_REPLAY) return 0;
    rec[0] = address;
    rec[1] = size;                      /* u16 size, u16 relocs = 0 */
    for (u32 i = 0; i < size; ++i) {
        b[i] = old[i];
        b[size + i] = new_bytes[i];
    }
    return g_info->apply_edits(rec, 1u, 0u) == 0;
}

/* Thumb-2 jump to TARGET in LEN bytes at SITE (as assembly.jump), NOPs after it. */
static int jump_bytes(u8 *out, u32 site, u32 target, u32 len) {
    u32 n = (site & 2u) ? 6u : 4u;
    if ((site & 1u) || len < n + 4u || ((len - n - 4u) & 1u)) return 0;
    out[0] = 0xDFu; out[1] = 0xF8u; out[2] = (site & 2u) ? 0x04u : 0x00u; out[3] = 0xF0u;
    if (n == 6u) { out[4] = 0x00u; out[5] = 0xBFu; }
    for (u32 i = 0; i < 4u; ++i) out[n + i] = (u8)((target | 1u) >> (8u * i));
    for (u32 i = n + 4u; i < len; i += 2u) { out[i] = 0x00u; out[i + 1u] = 0xBFu; }
    return 1;
}

/* Chain FN before (or with WL_HOOK_AFTER in PRIORITY, after) the stock code at H->site. The first client of a site installs its slot:
 * the replay goes to Core's slot, the site gets a jump to the slot's trampoline (both through
 * apply_edits, which checks the stock bytes). Later clients only join the chain. */
int core_hook_add(const wl_hook_t *h, wl_hook_fn_t fn, void *ctx, u32 priority) {
    if (!h || !fn || core_ctl[CTL_SEALED] || h->magic != WL_HOOK_MAGIC || h->length < 8u ||
        h->length > sizeof(h->expected) || !h->replay_length || h->replay_length > RT_HOOK_REPLAY) {
        return 0;
    }
    u32 slot = RT_HOOK_SLOTS, free_slot = RT_HOOK_SLOTS;
    for (u32 i = 0; i < RT_HOOK_SLOTS; ++i) {
        volatile u32 *s = &core_hook_slots[i * SLOT_WORDS];
        if (s[0] == h->site) { slot = i; break; }
        if (!s[0] && free_slot == RT_HOOK_SLOTS) free_slot = i;
    }
    if (slot < RT_HOOK_SLOTS) {
        const volatile u8 *stock = (const volatile u8 *)&core_hook_slots[slot * SLOT_WORDS + 3u];
        if (core_hook_slots[slot * SLOT_WORDS + 1u] != h->length) return 0;
        for (u32 i = 0; i < h->length; ++i) {
            if (stock[i] != h->expected[i]) return 0;
        }
    } else {
        if (free_slot == RT_HOOK_SLOTS) return 0;
        volatile u32 *s = &core_hook_slots[free_slot * SLOT_WORDS];
        /* Replay, then ldr.w pc,[pc,#0] to the slot's after-trampoline (the replay is 4-aligned). */
        u8 code[RT_HOOK_REPLAY], jump[16];
        u32 size = h->replay_length + 8u, after = core_hook_tramp[free_slot * 2u + 1u];
        if ((h->replay_length & 3u) || size > RT_HOOK_REPLAY) return 0;
        for (u32 i = 0; i < h->replay_length; ++i) code[i] = h->replay[i];
        code[h->replay_length] = 0xDFu; code[h->replay_length + 1u] = 0xF8u;
        code[h->replay_length + 2u] = 0x00u; code[h->replay_length + 3u] = 0xF0u;
        for (u32 i = 0; i < 4u; ++i) code[h->replay_length + 4u + i] = (u8)((after | 1u) >> (8u * i));
        s[2] = (h->site + h->length) | 1u;
        if (!jump_bytes(jump, h->site, core_hook_tramp[free_slot * 2u], h->length)) return 0;
        /* The slot is Core RAM nothing has run yet: plain stores, cleaned to memory; the site's
         * apply_edits below invalidates the instruction cache before the jump can be taken. */
        for (u32 i = 0; i < size; ++i) ((volatile u8 *)&s[SLOT_REPLAY])[i] = code[i];
        FN(RT_CACHE_CLEAN, cache_fn_t)((void *)&s[SLOT_REPLAY], size);
        if (!put_code(h->site, h->expected, jump, h->length)) return 0;
        for (u32 i = 0; i < h->length; ++i) ((volatile u8 *)&s[3])[i] = h->expected[i];
        s[1] = h->length;
        s[0] = h->site;
        slot = free_slot;
    }
    u32 code = slot | ((priority & WL_HOOK_AFTER) ? HOOK_AFTER : 0u);
    return sorted_register(core_hook_stage, core_hook_owner, RT_MAX_HOOK_CBS, code, priority & ~WL_HOOK_AFTER,
                           (u32)(uintptr_t)fn, (u32)(uintptr_t)ctx);
}

/* ============================ image-pool leases ============================ */

typedef struct lease_rec {
    wl_lease_t pub;                 /* must stay first: handed out to mods */
    u32 in_use;
    u32 owner;
    volatile u32 busy;
    void *wrapper;                  /* stock pool allocation handle */
    u32 pool_idx;
    wl_lease_release_fn_t on_release;
    void *ctx;
} lease_rec_t;

static lease_rec_t g_leases[RT_MAX_LEASES];

static lease_rec_t *lease_rec(wl_lease_t *pub) {
    uintptr_t p = (uintptr_t)pub, lo = (uintptr_t)&g_leases[0];
    if (p < lo || p >= (uintptr_t)&g_leases[RT_MAX_LEASES] || (p - lo) % sizeof(lease_rec_t)) {
        return 0;
    }
    lease_rec_t *r = (lease_rec_t *)pub;
    return r->in_use ? r : 0;
}

static int try_lock(lease_rec_t *r) {
    u32 expected = 0;
    return __atomic_compare_exchange_n(&r->busy, &expected, 1u, 0, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED);
}

static void unlock(lease_rec_t *r) {
    __atomic_store_n(&r->busy, 0u, __ATOMIC_RELEASE);
}

/* Scan the stock pools for an active one with a contiguous block (as photo_lut). */
static int lease_alloc_mem(lease_rec_t *r) {
    u32 bytes = r->pub.bytes;
    for (u32 idx = 0; idx < RT_POOL_COUNT; ++idx) {
        if (FN(RT_POOL_INACTIVE, u32 (*)(u32))(idx) != 0u) continue;
        if (FN(RT_POOL_AVAIL, u32 (*)(u32, u32))(idx, bytes) < 1u) continue;
        void *w = FN(RT_POOL_ALLOC, void *(*)(u32, u32, u32))(RT_POOL_OWNER_TAG, idx, bytes);
        if (!w) continue;
        const u32 *info = ((u32 *const *)w)[1];
        u32 base = info ? info[0] : 0u, got = info ? info[1] : 0u;
        if (!info || got < bytes || base < RT_POOL_DRAM_LO || base > RT_POOL_DRAM_HI - bytes || (base & 63u)) {
            FN(RT_POOL_FREE, u32 (*)(void *, u32))(w, idx);
            continue;
        }
        r->wrapper = w;
        r->pool_idx = idx;
        r->pub.generation = r->pub.generation + 1u;
        dmb();
        r->pub.base = (void *)(uintptr_t)base;
        return 1;
    }
    return 0;
}

static void lease_free_mem(lease_rec_t *r) {
    void *w = r->wrapper;
    if (!w) return;
    r->pub.base = 0;
    r->wrapper = 0;
    dmb();
    FN(RT_POOL_FREE, u32 (*)(void *, u32))(w, r->pool_idx);
}

wl_lease_t *core_lease_create(u32 bytes, wl_lease_release_fn_t on_release, void *ctx) {
    if (!bytes || core_ctl[CTL_SEALED]) return 0;
    for (u32 i = 0; i < RT_MAX_LEASES; ++i) {
        lease_rec_t *r = &g_leases[i];
        if (r->in_use) continue;
        memset(r, 0, sizeof(*r));
        r->pub.bytes = (bytes + 63u) & ~63u;
        r->owner = core_ctl[CTL_OWNER];
        r->on_release = on_release;
        r->ctx = ctx;
        dmb();
        r->in_use = 1u;
        return &r->pub;
    }
    return 0;
}

void *core_lease_acquire(wl_lease_t *pub) {
    lease_rec_t *r = lease_rec(pub);
    if (!r || !try_lock(r)) return 0;
    if (!r->pub.base && !lease_alloc_mem(r)) {
        unlock(r);
        return 0;
    }
    return r->pub.base;
}

void core_lease_release(wl_lease_t *pub) {
    lease_rec_t *r = lease_rec(pub);
    if (r) unlock(r);
}

int core_lease_free(wl_lease_t *pub) {
    lease_rec_t *r = lease_rec(pub);
    if (!r || !try_lock(r)) return 0;
    lease_free_mem(r);
    unlock(r);
    return 1;
}

#if RT_HAS_MENU
static void menu_drop_owner(u32 owner);
#endif

/* Rolls back every lease (and the menu page) of a mod whose load failed (called by
 * Core's drop_owner). */
void core_lease_drop_owner(u32 owner) {
#if RT_HAS_MENU
    menu_drop_owner(owner);
#endif
    for (u32 i = 0; i < RT_MAX_LEASES; ++i) {
        lease_rec_t *r = &g_leases[i];
        if (!r->in_use || r->owner != owner) continue;
        lease_free_mem(r);
        r->in_use = 0;
    }
}

/* Stock teardown / is-empty of pool_idx: reclaim every idle lease there. A lease
 * that is locked (in use by a callback) is left alone, exactly as photo_lut does. */
void core_pool_event(u32 pool_idx) {
    u32 n = core_pool_listeners[0];
    for (u32 i = 0; i < n; ++i) {
        ((void (*)(u32))(uintptr_t)core_pool_listeners[1u + i])(pool_idx);
    }
    for (u32 i = 0; i < RT_MAX_LEASES; ++i) {
        lease_rec_t *r = &g_leases[i];
        if (!r->in_use || !r->wrapper || r->pool_idx != pool_idx || !try_lock(r)) continue;
        lease_free_mem(r);
        if (r->on_release) r->on_release(&r->pub, r->ctx);
        unlock(r);
    }
}

/* ================================ services ================================ */

static u32 cam_ms(void) { return *(volatile const u32 *)RT_MS_CLOCK; }
static u32 cam_ui_phase(void) { return *(volatile const u8 *)RT_UI_PHASE; }
static u32 cam_view_kind(void) { return *(volatile const u8 *)RT_VIEW_KIND; }

static int cam_is_photo_liveview(void) {
    u32 phase = cam_ui_phase();
    if (*(volatile const u8 *)RT_TARGET != RT_OSD_TARGET) return 0;
    if (cam_view_kind() != 0u) return 0;
    if (phase != 1u && phase != 2u) return 0;
    if (*(volatile const u32 *)RT_BUSY0 || *(volatile const u32 *)RT_BUSY1) return 0;
    return 1;
}

static const wl_camera_ops_t g_camera = {
    1u, sizeof(wl_camera_ops_t), cam_ms, cam_ui_phase, cam_view_kind, cam_is_photo_liveview,
};

#define READ_CHUNK 0x40000u

static void cache_range(void *buf, u32 len) {
    FN(RT_CACHE_CLEAN_INVALIDATE, cache_fn_t)(buf, len);
}

static int file_read(const char *path, void *buf, u32 max, u32 *got) {
    u32 obj[12];
    u32 total = 0, n;
    int ok = 1;
    if (got) *got = 0;
    if (!path || (!buf && max)) return 0;
    memset(obj, 0, sizeof(obj));
    obj[2] = 0xFFFFFFFFu;
    FN(RT_SET_PATH, u32 (*)(void *, const char *))(obj, path);
    if (FN(RT_OPEN, u32 (*)(void *, u32, u32))(obj, 0u, 0u) != RT_SUCCESS) {
        if ((int32_t)obj[2] >= 0) FN(RT_FD_CLOSE, u32 (*)(u32))(obj[2]);
        return 0;
    }
    while (total < max) {
        u32 chunk = max - total < READ_CHUNK ? max - total : READ_CHUNK;
        u8 *dst = (u8 *)buf + total;
        cache_range(dst, chunk);
        n = 0;
        u32 rc = FN(RT_READ, u32 (*)(void *, void *, u32, u32 *))(obj, dst, chunk, &n);
        cache_range(dst, chunk);
        if (rc != RT_SUCCESS) {
            ok = 0;
            break;
        }
        if (!n) break;
        total += n;
        if (n < chunk) break;
    }
    FN(RT_CLOSE, u32 (*)(void *))(obj);
    if (got) *got = total;
    return ok;
}

static const wl_file_ops_t g_file = {1u, sizeof(wl_file_ops_t), file_read};

#if RT_HAS_DRAW
static void draw_rect(int32_t x, int32_t y, int32_t w, int32_t h, u32 rgba) {
    int32_t r[7] = {x, RT_SCREEN_H - y - h, w, h, (int32_t)rgba, 0, 0};
    FN(RT_VG_RECT, void (*)(void *))(r);
}

static void draw_fill_rect(int32_t x, int32_t y, int32_t w, int32_t h, u32 rgba) {
    if (w > 0 && h > 0) draw_rect(x, y, w, h, rgba);
}

static void draw_clear_rect(int32_t x, int32_t y, int32_t w, int32_t h) {
    if (w <= 0 || h <= 0) return;
    u32 old = FN(RT_VG_GETI, u32 (*)(u32))(RT_VG_BLEND);
    FN(RT_VG_SETI, void (*)(u32, u32))(RT_VG_BLEND, RT_VG_BLEND_SRC);
    draw_rect(x, y, w, h, 0u);
    FN(RT_VG_SETI, void (*)(u32, u32))(RT_VG_BLEND, old);
}

static int draw_image(const void *pixels, int32_t w, int32_t h, int32_t x, int32_t y) {
    u8 d[0x5C] __attribute__((aligned(4)));
    if (!pixels || ((uintptr_t)pixels & 255u) || w <= 0 || h <= 0 || (w & 15) || (h & 7)) return 0;
    memset(d, 0, sizeof(d));
    *(u32 *)(d + 0) = 1u;                               /* type 1, class 0 */
    *(u32 *)(d + 8) = (u32)(uintptr_t)pixels;
    *(int16_t *)(d + 0x14) = (int16_t)w;                /* source box 0, 0, w, h */
    *(int16_t *)(d + 0x16) = (int16_t)h;
    *(int16_t *)(d + 0x18) = (int16_t)x;                /* screen box, y down */
    *(int16_t *)(d + 0x1A) = (int16_t)y;
    *(int16_t *)(d + 0x1C) = (int16_t)(x + w);
    *(int16_t *)(d + 0x1E) = (int16_t)(y + h);
    d[0x20] = 0xFF;                                     /* alpha */
    *(int16_t *)(d + 0x40) = 360;                       /* angle, as the stock icons */
    *(u32 *)(d + 0x4C) = (u32)w;
    *(u32 *)(d + 0x50) = (u32)h;
    FN(RT_VG_IMAGE, void (*)(void *))(d);
    return 1;
}

static const wl_draw_ops_t g_draw = {
    1u, sizeof(wl_draw_ops_t), draw_fill_rect, draw_clear_rect, draw_image,
};
#endif

/* "wl.stock" (v5): the profile's exported names, for the SDK entry stub of each mod. */
static const wl_stock_entry_t *stock_find(u32 hash) {
    const wl_stock_entry_t *e = (const wl_stock_entry_t *)&core_stock_table[1];
    for (u32 i = 0; i < core_stock_table[0]; ++i) {
        if (e[i].hash == hash) return &e[i];
    }
    return 0;
}

/* Compare where the loader writes: code through its writable DRAM alias, RAM as is. */
static int stock_is_stock(const wl_stock_entry_t *e, u32 len) {
    u32 at = e ? e->address : 0;
    if (!e || !len || len > e->length || len > sizeof(e->stock) || at + len < at) return 0;
    if (at >= RT_CODE_LO && at + len <= RT_CODE_HI) at += RT_CODE_ALIAS;
    else if (at < RT_RAM_LO || at + len > RT_RAM_HI) return 0;
    const volatile u8 *now = (const volatile u8 *)(uintptr_t)at;
    for (u32 i = 0; i < len; ++i) {
        if (now[i] != e->stock[i]) return 0;
    }
    return 1;
}

static const wl_stock_ops_t g_stock = {1u, sizeof(wl_stock_ops_t), stock_find, stock_is_stock};

static const u32 *core_service(u32 hash) {
    if (hash == wl_fnv1a_32(WL_SERVICE_CAMERA)) return (const u32 *)&g_camera;
    if (hash == wl_fnv1a_32(WL_SERVICE_STOCK)) return (const u32 *)&g_stock;
    if (hash == wl_fnv1a_32(WL_SERVICE_FILE)) return (const u32 *)&g_file;
#if RT_HAS_DRAW
    if (hash == wl_fnv1a_32(WL_SERVICE_DRAW)) return (const u32 *)&g_draw;
#endif
    return 0;
}

/* v8 mod services: read straight from the stage, so a mod's wl_mod_init() sees the services
 * of the mods loaded before it; after the seal nothing changes it any more. */
static const u32 *mod_service(u32 hash) {
    u32 n = core_service_stage[0];
    for (u32 i = 0; i < n; ++i) {
        const volatile u32 *e = &core_service_stage[1u + i * 4u];
        if (e[3] == hash) return (const u32 *)(uintptr_t)e[1];
    }
    return 0;
}

const void *core_get_service(u32 hash, u32 min_version) {
    const u32 *table = core_service(hash);
    if (!table) table = mod_service(hash);
    if (!table || table[0] < min_version) return 0;
    return table;
}

/* v8: publish TABLE (first word: its version) under HASH for other mods. Only while mods load;
 * the name must be free (Core's services included). Dropped with the mod if its init fails. */
int core_service_add(u32 hash, const void *table) {
    if (!table || core_ctl[CTL_SEALED] || core_service(hash) || mod_service(hash)) return 0;
    return sorted_register(core_service_stage, core_service_owner, RT_MAX_SERVICES, hash, 0u,
                           (u32)(uintptr_t)table, 0u);
}

/* ======================= USB mod sync: ModFileOp CHECK (Phase 5) ======================= */

static u8 g_check_buf[1024];

static u32 crc32_update(u32 crc, const u8 *p, u32 n) {
    while (n--) {
        crc ^= *p++;
        for (u32 k = 0; k < 8u; ++k) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
    }
    return crc;
}

/* 1 when PATH exists and its CRC-32 (zlib) is CRC, else 0. Runs in the PTP task. */
u32 core_mod_check(const char *path, u32 crc) {
    u32 obj[12];
    u32 sum = 0xFFFFFFFFu, n, ok = 1;
    memset(obj, 0, sizeof(obj));
    obj[2] = 0xFFFFFFFFu;
    FN(RT_SET_PATH, u32 (*)(void *, const char *))(obj, path);
    if (FN(RT_OPEN, u32 (*)(void *, u32, u32))(obj, 0u, 0u) != RT_SUCCESS) {
        if ((int32_t)obj[2] >= 0) FN(RT_FD_CLOSE, u32 (*)(u32))(obj[2]);
        return 0;
    }
    for (;;) {
        n = 0;
        cache_range(g_check_buf, sizeof(g_check_buf));
        if (FN(RT_READ, u32 (*)(void *, void *, u32, u32 *))(obj, g_check_buf, sizeof(g_check_buf), &n) != RT_SUCCESS) {
            ok = 0;
            break;
        }
        cache_range(g_check_buf, sizeof(g_check_buf));
        if (!n || n > sizeof(g_check_buf)) break;
        sum = crc32_update(sum, g_check_buf, n);
    }
    FN(RT_CLOSE, u32 (*)(void *))(obj);
    return ok && (sum ^ 0xFFFFFFFFu) == crc;
}

/* ============================ Mods page (Phase 4) ============================ */
#if RT_HAS_MENU
/*
 * The menu pages (features/card/mods_ui.py) only show text this part prepares:
 *   list page    six rows "[state] name" of MODS.LST entries
 *   detail page  "name version" with its MODS.LST state (OK toggles it), then the
 *                mod's registered items (or "No settings")
 * Both are scrolling lists: when they do not fit, up on the first row / down on the
 * last one shows the previous / next page (core_mods_scroll, as the Photo LUT page).
 * Their titles are fixed (mods_ui.py): nothing is written to a title bar, which would
 * break the stock back-button drawing.
 * States: On (loaded), Off, On* (enabled, loads at the next boot), Off* (disabled,
 * still running until power off), Missing, Old Core, No caps, Failed, Err n, Skipped.
 */
#define REC_WORDS   12u
#define REC_NAME    27u
#define REC_RESULT  7u
#define REC_BASE    8u
#define REC_SIZE    9u
#define API_FLAGS   10u
#define API_STATUS  11u
#define API_VERSION 1u
#define META_MAGIC  0x444D4C57u             /* "WLMD" */
#define LIST_ROWS   6u                    /* list rows on the screen */
#define TEXT_MAX    48u                   /* UTF-8; a menu slot shows up to 24 characters */
#define MARK_MAX    32u
#define ITEMS       WL_MENU_MAX_ITEMS     /* items a page may register (v4: 16) */
#define DROWS       5u                    /* detail rows on the screen */
#define NO_SCROLL   0xFFFFFFFFu           /* core_mods_scroll: leave the key to the stock menu */
#define NO_EDIT     0xFFFFFFFFu           /* g_mods.edit: no CHOICE is being adjusted */
#define TR_SEP      0x1Fu                 /* WL_TEXT("English", "简体", "繁體") separator */

typedef struct entry {
    u16 line;           /* offset of the line in buf */
    u16 tok;            /* offset of the file name */
    u8 len;             /* file name length */
    u8 on;              /* listed (1) or commented out (0) */
} entry_t;

static struct {
    u32 len, count, top, detail, dtop;    /* top / dtop: first entry on the screen */
    u32 edit;                             /* item whose value up/down/the dial step (v6), or NO_EDIT */
    u32 lang;                             /* 0 other, 1 Simplified, 2 Traditional: read on open */
    entry_t e[RT_MAX_MODS];
    char buf[RT_MOD_LIST_BUF + 1];
    char list[LIST_ROWS][TEXT_MAX];
    char summary[MARK_MAX];
    char label[DROWS][TEXT_MAX];
    char mark[DROWS][MARK_MAX];
} g_mods;

static const wl_menu_page_t *g_menu[RT_MAX_MODS];     /* by registry slot - 1 */

static void menu_drop_owner(u32 owner) {
    if (owner && owner <= RT_MAX_MODS) g_menu[owner - 1u] = 0;
}

int core_menu_register(const wl_menu_page_t *p) {
    u32 owner = core_ctl[CTL_OWNER];
    if (core_ctl[CTL_SEALED] || !owner || owner > RT_MAX_MODS || g_menu[owner - 1u]) return 0;
    if (!p || p->size < sizeof(*p) || !p->items || !p->get || !p->set) return 0;
    if (!p->item_count || p->item_count > ITEMS) return 0;
    for (u32 i = 0; i < p->item_count; ++i) {
        const wl_menu_item_t *it = &p->items[i];
        if (!it->label) return 0;
        if (it->kind == WL_MENU_CHOICE) {
            if (!it->options || it->option_count < 2u || it->option_count > WL_MENU_MAX_OPTIONS) return 0;
            for (u32 k = 0; k < it->option_count; ++k) {
                if (!it->options[k]) return 0;
            }
        } else if (it->kind != WL_MENU_ACTION && it->kind != WL_MENU_SWITCH) {
            return 0;               /* nested WL_MENU_PAGE and unknown kinds */
        }
    }
    g_menu[owner - 1u] = p;
    return 1;
}

static void *move(void *dst, const void *src, u32 n) {
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    if (d < s) {
        while (n--) *d++ = *s++;
    } else {
        while (n--) d[n] = s[n];
    }
    return dst;
}

/* Append printable ASCII of src (at most `take` bytes) to dst[max] at *at. */
static void put(char *dst, u32 max, u32 *at, const char *src, u32 take) {
    for (u32 i = 0; src && i < take && src[i] && *at + 1u < max; ++i) {
        u8 ch = (u8)src[i];
        dst[(*at)++] = (char)(ch >= 32u && ch < 127u ? ch : '?');
    }
    dst[*at] = 0;
}

static void put_u(char *dst, u32 max, u32 *at, u32 v) {
    char tmp[11];
    u32 n = 0;
    do {
        tmp[n++] = (char)('0' + v % 10u);
        v /= 10u;
    } while (v && n < sizeof(tmp));
    while (n && *at + 1u < max) dst[(*at)++] = tmp[--n];
    dst[*at] = 0;
}

static void set_text(char *dst, u32 max, const char *src) {
    u32 at = 0;
    put(dst, max, &at, src, max);
}

/* Menu language: 0 other (ASCII text), 1 Simplified Chinese, 2 Traditional Chinese. */
static u32 menu_language(void) {
    u32 v = FN(RT_SETTING_READ, u32 (*)(u32))(RT_LANG_KEY);
    return v == RT_LANG_HANS ? 1u : v == RT_LANG_HANT ? 2u : 0u;
}

/*
 * Append text in the menu language (Core API v6): src is "English" or
 * WL_TEXT's "English\x1fSimplified\x1fTraditional" (UTF-8). Chinese falls back to
 * Simplified, then English; other languages show the English part as ASCII ('?' for
 * anything else). Chinese text is copied as UTF-8, whole characters only.
 */
static void put_tr(char *dst, u32 max, u32 *at, const char *src) {
    const char *seg[3] = {src, 0, 0};
    u32 n = 1;
    for (const char *q = src; q && *q && n < 3u; ++q) {
        if ((u8)*q == TR_SEP) seg[n++] = q + 1;
    }
    u32 want = g_mods.lang;
    while (want && (!seg[want] || !*seg[want] || (u8)*seg[want] == TR_SEP)) --want;
    const char *s = seg[want];
    if (!s) return;
    if (!want) {
        u32 i = 0;
        while (s[i] && (u8)s[i] != TR_SEP) ++i;
        put(dst, max, at, s, i);
        return;
    }
    for (u32 i = 0; s[i] && (u8)s[i] != TR_SEP;) {
        u32 ch = (u8)s[i], len = ch < 0x80u ? 1u : ch >= 0xF0u ? 4u : ch >= 0xE0u ? 3u : ch >= 0xC0u ? 2u : 1u;
        u32 k = 1;
        while (k < len && ((u8)s[i + k] & 0xC0u) == 0x80u) ++k;
        if (k < len || len == 4u || (ch >= 0x80u && ch < 0xC0u)) {     /* broken or beyond the BMP */
            if (*at + 2u > max) break;
            dst[(*at)++] = '?';
        } else {
            if (*at + len + 1u > max) break;
            for (u32 j = 0; j < len; ++j) dst[(*at)++] = s[i + j];
        }
        i += k;
    }
    dst[*at] = 0;
}

static void set_tr(char *dst, u32 max, const char *src) {
    u32 at = 0;
    dst[0] = 0;
    put_tr(dst, max, &at, src);
}

static u32 upper(u32 ch) { return ch >= 'a' && ch <= 'z' ? ch - 32u : ch; }

static int name_char(u32 ch) {
    return ch > 32u && ch < 127u && ch != '#' && ch != ';';
}

/* Registry record (and its slot) of an entry, or NULL when it was not loaded this boot. */
static volatile u32 *entry_rec(const entry_t *e, u32 *slot) {
    u32 n = core_registry[0];
    u32 len = e->len < REC_NAME ? e->len : REC_NAME;
    if (n > RT_MAX_MODS) n = RT_MAX_MODS;
    for (u32 i = 0; i < n; ++i) {
        volatile u32 *rec = &core_registry[1u + i * REC_WORDS];
        const volatile char *name = (const volatile char *)rec;
        u32 k = 0;
        while (k < len && upper((u8)name[k]) == upper((u8)g_mods.buf[e->tok + k])) ++k;
        if (k == len && name[k] == 0) {
            if (slot) *slot = i + 1u;
            return rec;
        }
    }
    return 0;
}

/* META of a tail Loader kept (loaded, or INIT refused): the first "WLMD" v1 word. */
static const wl_mod_meta_t *rec_meta(volatile u32 *rec) {
    u32 result = rec[REC_RESULT], base = rec[REC_BASE], size = rec[REC_SIZE];
    if ((result != 1u && result != 14u) || !base || (base & 3u)) return 0;
    if (size < sizeof(wl_mod_meta_t) || size > 0x800000u) return 0;
    for (u32 off = 0; off + sizeof(wl_mod_meta_t) <= size; off += 4u) {
        const volatile u32 *w = (const volatile u32 *)(uintptr_t)(base + off);
        if (w[0] == META_MAGIC && (w[1] & 0xFFFFu) == WL_MOD_META_VERSION) {
            return (const wl_mod_meta_t *)(uintptr_t)(base + off);
        }
    }
    return 0;
}

static const char *entry_state(const entry_t *e, char *tmp) {
    volatile u32 *rec = entry_rec(e, 0);
    if (rec) {
        u32 r = rec[REC_RESULT];
        if (r == 1u) return e->on ? "On" : "Off*";
        if (!e->on) return "Off";
        if (r == 2u) return "Missing";
        if (r == 14u) {
            const wl_mod_meta_t *m = rec_meta(rec);
            if (m && m->min_core_api > core_api_table[API_VERSION]) return "Old Core";
            if (m && (m->required_caps & ~core_api_table[API_FLAGS])) return "No caps";
            return "Failed";
        }
        u32 at = 0;
        put(tmp, MARK_MAX, &at, "Err ", 4u);
        put_u(tmp, MARK_MAX, &at, r);
        return tmp;
    }
    if (!e->on) return "Off";
    return (core_api_table[API_STATUS] & WL_CORE_STATUS_CRASH_SKIP) ? "Skipped" : "On*";
}

static void entry_name(const entry_t *e, char *dst, u32 max, u32 *at, int version) {
    volatile u32 *rec = entry_rec(e, 0);
    const wl_mod_meta_t *m = rec ? rec_meta(rec) : 0;
    if (m && m->name[0]) {
        put(dst, max, at, m->name, sizeof(m->name));
        if (version) {
            put(dst, max, at, " ", 1u);
            put_u(dst, max, at, (u32)(m->version >> 8));
            put(dst, max, at, ".", 1u);
            put_u(dst, max, at, (u32)(m->version & 0xFFu));
        }
    } else {
        put(dst, max, at, &g_mods.buf[e->tok], e->len);
    }
}

static void parse(void) {
    u32 i = 0, n = 0;
    while (i < g_mods.len && n < RT_MAX_MODS) {
        u32 line = i, on = 1;
        while (i < g_mods.len && (g_mods.buf[i] == ' ' || g_mods.buf[i] == '\t')) ++i;
        if (i < g_mods.len && (g_mods.buf[i] == '#' || g_mods.buf[i] == ';')) {
            on = 0;
            while (i < g_mods.len && (g_mods.buf[i] == '#' || g_mods.buf[i] == ';' ||
                                       g_mods.buf[i] == ' ' || g_mods.buf[i] == '\t')) ++i;
        }
        u32 tok = i;
        while (i < g_mods.len && name_char((u8)g_mods.buf[i])) ++i;
        u32 len = i - tok;
        /* A commented-out line is a disabled entry only when it names a .PAT file. */
        int pat = len >= 5u && g_mods.buf[i - 4u] == '.' && upper((u8)g_mods.buf[i - 3u]) == 'P' &&
                  upper((u8)g_mods.buf[i - 2u]) == 'A' && upper((u8)g_mods.buf[i - 1u]) == 'T';
        if (len && len < 256u && (on || pat)) {
            entry_t *e = &g_mods.e[n++];
            e->line = (u16)line;
            e->tok = (u16)tok;
            e->len = (u8)len;
            e->on = (u8)on;
        }
        while (i < g_mods.len && g_mods.buf[i] != '\n') ++i;
        ++i;
    }
    g_mods.count = n;
}

/* Core's own menu words (WL_TEXT format, UTF-8 escapes). */
#define T_ON          "On\x1f\xe5\xbc\x80\xe5\x90\xaf\x1f\xe9\x96\x8b\xe5\x95\x9f"
#define T_OFF         "Off\x1f\xe5\x85\xb3\xe9\x97\xad\x1f\xe9\x97\x9c\xe9\x96\x89"
#define T_NO_SETTINGS "No settings\x1f\xe6\x97\xa0\xe8\xae\xbe\xe7\xbd\xae\x1f\xe7\x84\xa1\xe8\xa8\xad\xe5\xae\x9a"

static void build_list(void) {
    char tmp[MARK_MAX];
    if (g_mods.top >= g_mods.count) g_mods.top = 0;
    for (u32 row = 0; row < LIST_ROWS; ++row) {
        u32 idx = g_mods.top + row, at = 0;
        char *t = g_mods.list[row];
        t[0] = 0;
        if (idx >= g_mods.count) {
            if (!g_mods.count && !row) set_tr(t, TEXT_MAX, "No mods in MODS.LST\x1f" "MODS.LST \xe4\xb8\xad\xe6\xb2\xa1\xe6\x9c\x89\xe6\x8f\x92\xe4\xbb\xb6\x1f" "MODS.LST \xe4\xb8\xad\xe6\xb2\x92\xe6\x9c\x89\xe5\xa4\x96\xe6\x8e\x9b");
            continue;
        }
        const entry_t *e = &g_mods.e[idx];
        put(t, TEXT_MAX, &at, "[", 1u);
        put(t, TEXT_MAX, &at, entry_state(e, tmp), MARK_MAX);
        put(t, TEXT_MAX, &at, "] ", 2u);
        entry_name(e, t, TEXT_MAX, &at, 0);
    }
}

static const wl_menu_page_t *detail_page(const entry_t *e) {
    u32 slot = 0;
    volatile u32 *rec = entry_rec(e, &slot);
    return rec && rec[REC_RESULT] == 1u ? g_menu[slot - 1u] : 0;
}

/*
 * The detail page is one list: entry 0 is the mod itself ("name version", value its
 * MODS.LST state, OK toggles it), then the items the mod registered (or "No settings").
 * DROWS of them are on the screen from dtop; up/down at the ends scroll by a page.
 */
static u32 detail_count(void) {
    if (g_mods.detail >= g_mods.count) return 0;
    const wl_menu_page_t *p = detail_page(&g_mods.e[g_mods.detail]);
    return 1u + (p ? p->item_count : 1u);
}

/* Item on a detail row, or -1 for the mod's own row, "No settings" and empty rows. */
static int row_item(const wl_menu_page_t *p, u32 row) {
    u32 idx = g_mods.dtop + row;
    if (!p || row >= DROWS || idx < 1u || idx > p->item_count) return -1;
    return (int)(idx - 1u);
}

static void build_detail(void) {
    char tmp[MARK_MAX];
    for (u32 i = 0; i < DROWS; ++i) g_mods.label[i][0] = g_mods.mark[i][0] = 0;
    if (g_mods.detail >= g_mods.count) return;
    const entry_t *e = &g_mods.e[g_mods.detail];
    const wl_menu_page_t *p = detail_page(e);
    if (g_mods.dtop >= detail_count()) g_mods.dtop = 0;
    for (u32 row = 0; row < DROWS; ++row) {
        u32 idx = g_mods.dtop + row, at = 0;
        if (idx == 0u) {
            entry_name(e, g_mods.label[row], TEXT_MAX, &at, 1);
            set_text(g_mods.mark[row], MARK_MAX, entry_state(e, tmp));
            continue;
        }
        if (!p) {
            if (idx == 1u) set_tr(g_mods.label[row], TEXT_MAX, T_NO_SETTINGS);
            continue;
        }
        int item = row_item(p, row);
        if (item < 0) continue;
        const wl_menu_item_t *it = &p->items[item];
        put_tr(g_mods.label[row], TEXT_MAX, &at, it->label);
        if (it->kind == WL_MENU_ACTION) continue;
        u32 v = p->get(it->id, p->ctx);
        const char *s = it->kind == WL_MENU_SWITCH ? (v ? T_ON : T_OFF)
                        : it->options[v < it->option_count ? v : 0u];
        int editing = g_mods.edit == (u32)item;
        at = 0;
        if (editing) put(g_mods.mark[row], MARK_MAX, &at, "< ", 2u);
        put_tr(g_mods.mark[row], MARK_MAX - (editing ? 2u : 0u), &at, s);
        if (editing) put(g_mods.mark[row], MARK_MAX, &at, " >", 2u);
    }
}

static int write_list(void) {
    u32 obj[12];
    u32 n = 0;
    memset(obj, 0, sizeof(obj));
    obj[2] = 0xFFFFFFFFu;
    FN(RT_SET_PATH, u32 (*)(void *, const char *))(obj, g_list_path);
    if (FN(RT_OPEN, u32 (*)(void *, u32, u32))(obj, RT_CREATE, 0u) != RT_SUCCESS) {
        if ((int32_t)obj[2] >= 0) FN(RT_FD_CLOSE, u32 (*)(u32))(obj[2]);
        return 0;
    }
    FN(RT_CACHE_CLEAN, cache_fn_t)(g_mods.buf, g_mods.len);
    u32 rc = FN(RT_FD_WRITE, u32 (*)(u32, const void *, u32, u32 *))(obj[2], g_mods.buf, g_mods.len, &n);
    u32 closed = FN(RT_CLOSE, u32 (*)(void *))(obj);
    return rc == 0u && n == g_mods.len && closed == RT_SUCCESS;
}

/* Comment the entry's line out ("#" in front) or back in (drop what precedes the name). */
static int toggle(u32 idx) {
    entry_t *e = &g_mods.e[idx];
    char *b = g_mods.buf;
    if (e->on) {
        if (g_mods.len + 1u > RT_MOD_LIST_BUF) return 0;
        move(b + e->line + 1u, b + e->line, g_mods.len - e->line + 1u);
        b[e->line] = '#';
        g_mods.len += 1u;
    } else {
        u32 cut = (u32)e->tok - e->line;
        move(b + e->line, b + e->tok, g_mods.len - e->tok + 1u);
        g_mods.len -= cut;
    }
    parse();
    return write_list();
}

static void reload(void) {
    u32 got = 0;
    if (!file_read(g_list_path, g_mods.buf, RT_MOD_LIST_BUF, &got)) got = 0;
    g_mods.len = got;
    g_mods.buf[got] = 0;
    parse();
}

/* Opening the list: read MODS.LST again. Returns the number of entries. */
u32 core_mods_open(void) {
    memset(&g_mods, 0, sizeof(g_mods));
    g_mods.edit = NO_EDIT;
    g_mods.lang = menu_language();
    reload();
    build_list();
    return g_mods.count;
}

/* OK on a list row: 2 = open the entry's page (detail prepared), 0 = nothing. */
u32 core_mods_list_action(u32 row) {
    u32 idx = g_mods.top + row;
    if (row >= LIST_ROWS || idx >= g_mods.count) return 0;
    g_mods.detail = idx;
    g_mods.dtop = 0;
    g_mods.edit = NO_EDIT;
    g_mods.lang = menu_language();
    build_detail();
    return 2;
}

/*
 * Up on the first row / down on the last filled row when the list does not fit:
 * move the window by a page (wrapping, as the Photo LUT page) and return the row to
 * focus; NO_SCROLL leaves the key to the stock menu navigation.
 */
static u32 scroll(u32 *top, u32 count, u32 rows, u32 row, u32 down) {
    if (count <= rows) return NO_SCROLL;
    if (*top >= count) *top = 0;
    if (!down) {
        if (row != 0u) return NO_SCROLL;
        *top = *top >= rows ? *top - rows : (count - 1u) / rows * rows;
        u32 left = count - *top;
        return (left < rows ? left : rows) - 1u;
    }
    u32 left = count - *top;
    if (row + 1u < (left < rows ? left : rows)) return NO_SCROLL;
    *top += rows;
    if (*top >= count) *top = 0;
    return 0;
}

/* Up (down 0) or down (1) on `row` of the list (page 0) or the detail page (1); the dial
 * sends the same keys. While a CHOICE is being adjusted they step its value and the
 * focus stays on `row`. */
u32 core_mods_scroll(u32 page, u32 row, u32 down) {
    u32 r;
    if (page == 0u) {
        r = scroll(&g_mods.top, g_mods.count, LIST_ROWS, row, down);
        if (r != NO_SCROLL) build_list();
    } else if (g_mods.edit != NO_EDIT && g_mods.detail < g_mods.count) {
        /* Adjusting a CHOICE (v6): up / the dial back = previous option, down = next. */
        const wl_menu_page_t *p = detail_page(&g_mods.e[g_mods.detail]);
        if (!p || g_mods.edit >= p->item_count || p->items[g_mods.edit].kind != WL_MENU_CHOICE) {
            g_mods.edit = NO_EDIT;
            build_detail();
            return row;
        }
        const wl_menu_item_t *it = &p->items[g_mods.edit];
        u32 v = p->get(it->id, p->ctx), n = it->option_count;
        v = v >= n ? 0u : down ? (v + 1u) % n : (v + n - 1u) % n;
        p->set(it->id, v, p->ctx);
        build_detail();
        r = row;
    } else {
        r = scroll(&g_mods.dtop, detail_count(), DROWS, row, down);
        if (r != NO_SCROLL) build_detail();
    }
    return r;
}

/* OK on a detail row: 1 = done (texts rebuilt), 3 = MODS.LST could not be written, 0 = nothing. */
u32 core_mods_detail_action(u32 row) {
    if (g_mods.detail >= g_mods.count) return 0;
    u32 result = 0;
    if (g_mods.dtop + row == 0u) {
        g_mods.edit = NO_EDIT;
        result = toggle(g_mods.detail) ? 1u : 3u;
        if (result == 3u) reload();     /* show what the card really holds */
    } else {
        const wl_menu_page_t *p = detail_page(&g_mods.e[g_mods.detail]);
        if (!p) return 0;
        int idx = row_item(p, row);
        if (idx < 0) return 0;
        const wl_menu_item_t *it = &p->items[idx];
        u32 v = 0;
        if (it->kind == WL_MENU_CHOICE) {
            /* v6: OK starts adjusting (up / down / the dial step it), OK again ends. */
            g_mods.edit = g_mods.edit == (u32)idx ? NO_EDIT : (u32)idx;
            build_detail();
            return 1u;
        }
        g_mods.edit = NO_EDIT;
        if (it->kind == WL_MENU_SWITCH) v = p->get(it->id, p->ctx) ? 0u : 1u;
        p->set(it->id, v, p->ctx);
        result = 1u;
    }
    build_list();
    build_detail();
    return result;
}

/* Text for a slot: 0..5 list rows, 8 root summary, 17..21 detail labels, 24..28 detail
 * values. Never NULL. (The pages' titles are fixed: nothing is written to a title bar.) */
const char *core_mods_text(u32 which) {
    if (which < LIST_ROWS) return g_mods.list[which];
    if (which == 8u) {
        u32 at = 0;
        if (core_api_table[API_STATUS] & WL_CORE_STATUS_CRASH_SKIP) {
            set_text(g_mods.summary, MARK_MAX, "Safe mode");
        } else {
            put_u(g_mods.summary, MARK_MAX, &at, core_api_table[9]);
            put(g_mods.summary, MARK_MAX, &at, " on", 3u);
        }
        return g_mods.summary;
    }
    if (which >= 17u && which < 17u + DROWS) return g_mods.label[which - 17u];
    if (which >= 24u && which < 24u + DROWS) return g_mods.mark[which - 24u];
    return "";
}
#endif
