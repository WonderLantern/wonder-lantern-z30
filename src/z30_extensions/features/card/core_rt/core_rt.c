/*
 * Core runtime v2 for Z30/WL.PATCH (Phase 3), linked into the card tail by
 * z30_extensions.features.card.core_rt at its allocated address.
 *
 *   - core_jpeg_dispatch: the pre-JPEG pixel bus (built-in raw clients + mod clients)
 *   - core_pool_event:    stock pool teardown / is-empty notification (built-in
 *                         listeners such as photo_lut, then the lease manager)
 *   - lease manager:      owner-bound image-pool leases with a busy lock
 *   - get_service:        "wl.camera", "wl.file", "wl.draw"
 *   - Mods page (v3):     Extensions > Mods list and per-mod page, MODS.LST toggles,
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

/* ---- tables owned by the assembly part (linker symbols) ---- */
extern volatile u32 core_ctl[4];            /* owner, sealed, overlay rounds, ticks */
extern volatile u32 core_jpeg_live[];       /* count, {priority, fn, ctx, kind} * n */
extern const volatile u32 core_pool_listeners[];   /* count, fn(pool_idx) * n */

#define CTL_OWNER  0
#define CTL_SEALED 1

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

const void *core_get_service(u32 hash, u32 min_version) {
    const u32 *table = 0;
    if (hash == wl_fnv1a_32(WL_SERVICE_CAMERA)) table = (const u32 *)&g_camera;
    else if (hash == wl_fnv1a_32(WL_SERVICE_FILE)) table = (const u32 *)&g_file;
#if RT_HAS_DRAW
    else if (hash == wl_fnv1a_32(WL_SERVICE_DRAW)) table = (const u32 *)&g_draw;
#endif
    if (!table || table[0] < min_version) return 0;
    return table;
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
 *   list page    rows 0..4: "[state] name" of MODS.LST entries, row 5: "More (p/n)"
 *   detail page  title "name version", row 0 "Enabled" (MODS.LST), rows 1..4 the
 *                mod's registered items (or "No settings")
 * States: On (loaded), Off, On* (enabled, loads at the next boot), Off* (disabled,
 * still running until power off), Missing, Old Core, No caps, Failed, Err n, Skipped.
 */
extern volatile u32 core_registry[];        /* count, then 12-word records: name[28], result, diag[4] */
extern volatile u32 core_api_table[];       /* the published wl_core_api_t */

#define REC_WORDS   12u
#define REC_NAME    27u
#define REC_RESULT  7u
#define REC_BASE    8u
#define REC_SIZE    9u
#define API_FLAGS   10u
#define API_STATUS  11u
#define API_VERSION 1u
#define META_MAGIC  0x444D4C57u             /* "WLMD" */
#define LIST_ROWS   5u
#define TEXT_MAX    32u
#define MARK_MAX    12u
#define ITEMS       WL_MENU_MAX_ITEMS

typedef struct entry {
    u16 line;           /* offset of the line in buf */
    u16 tok;            /* offset of the file name */
    u8 len;             /* file name length */
    u8 on;              /* listed (1) or commented out (0) */
} entry_t;

static struct {
    u32 len, count, page, detail;
    entry_t e[RT_MAX_MODS];
    char buf[RT_MOD_LIST_BUF + 1];
    char list[LIST_ROWS + 1][TEXT_MAX];
    char summary[MARK_MAX];
    char title[TEXT_MAX];
    char label[ITEMS + 1][TEXT_MAX];
    char mark[ITEMS + 1][MARK_MAX];
} g_mods;

static const wl_menu_page_t *g_menu[RT_MAX_MODS];     /* by registry slot - 1 */
static const char g_list_path[] = "A:\\Z30\\MODS\\MODS.LST";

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

static u32 pages(void) { return g_mods.count ? (g_mods.count + LIST_ROWS - 1u) / LIST_ROWS : 1u; }

static void build_list(void) {
    char tmp[MARK_MAX];
    if (g_mods.page >= pages()) g_mods.page = 0;
    for (u32 row = 0; row < LIST_ROWS; ++row) {
        u32 idx = g_mods.page * LIST_ROWS + row, at = 0;
        char *t = g_mods.list[row];
        t[0] = 0;
        if (idx >= g_mods.count) {
            if (!g_mods.count && !row) set_text(t, TEXT_MAX, "No mods in MODS.LST");
            continue;
        }
        const entry_t *e = &g_mods.e[idx];
        put(t, TEXT_MAX, &at, "[", 1u);
        put(t, TEXT_MAX, &at, entry_state(e, tmp), MARK_MAX);
        put(t, TEXT_MAX, &at, "] ", 2u);
        entry_name(e, t, TEXT_MAX, &at, 0);
    }
    char *nav = g_mods.list[LIST_ROWS];
    nav[0] = 0;
    if (pages() > 1u) {
        u32 at = 0;
        put(nav, TEXT_MAX, &at, "More (", 6u);
        put_u(nav, TEXT_MAX, &at, g_mods.page + 1u);
        put(nav, TEXT_MAX, &at, "/", 1u);
        put_u(nav, TEXT_MAX, &at, pages());
        put(nav, TEXT_MAX, &at, ")", 1u);
    }
}

static const wl_menu_page_t *detail_page(const entry_t *e) {
    u32 slot = 0;
    volatile u32 *rec = entry_rec(e, &slot);
    return rec && rec[REC_RESULT] == 1u ? g_menu[slot - 1u] : 0;
}

static void build_detail(void) {
    char tmp[MARK_MAX];
    for (u32 i = 0; i <= ITEMS; ++i) g_mods.label[i][0] = g_mods.mark[i][0] = 0;
    g_mods.title[0] = 0;
    if (g_mods.detail >= g_mods.count) return;
    const entry_t *e = &g_mods.e[g_mods.detail];
    u32 at = 0;
    entry_name(e, g_mods.title, TEXT_MAX, &at, 1);
    set_text(g_mods.label[0], TEXT_MAX, "Enabled");
    set_text(g_mods.mark[0], MARK_MAX, entry_state(e, tmp));
    const wl_menu_page_t *p = detail_page(e);
    if (!p) {
        set_text(g_mods.label[1], TEXT_MAX, "No settings");
        return;
    }
    if (p->title) set_text(g_mods.title, TEXT_MAX, p->title);
    for (u32 i = 0; i < p->item_count && i < ITEMS; ++i) {
        const wl_menu_item_t *it = &p->items[i];
        at = 0;
        put(g_mods.label[1u + i], TEXT_MAX, &at, it->label, WL_MENU_LABEL_MAX);
        if (it->kind == WL_MENU_ACTION) continue;
        u32 v = p->get(it->id, p->ctx);
        const char *s = it->kind == WL_MENU_SWITCH ? (v ? "On" : "Off")
                        : it->options[v < it->option_count ? v : 0u];
        at = 0;
        put(g_mods.mark[1u + i], MARK_MAX, &at, s, WL_MENU_OPTION_MAX);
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
    reload();
    build_list();
    return g_mods.count;
}

/* OK on a list row: 2 = open the entry's page (detail prepared), 1 = next list page, 0 = nothing. */
u32 core_mods_list_action(u32 row) {
    if (row < LIST_ROWS) {
        u32 idx = g_mods.page * LIST_ROWS + row;
        if (idx >= g_mods.count) return 0;
        g_mods.detail = idx;
        build_detail();
        return 2;
    }
    if (row == LIST_ROWS && pages() > 1u) {
        g_mods.page = (g_mods.page + 1u) % pages();
        build_list();
        return 1;
    }
    return 0;
}

/* OK on a detail row: 1 = done (texts rebuilt), 3 = MODS.LST could not be written, 0 = nothing. */
u32 core_mods_detail_action(u32 row) {
    if (g_mods.detail >= g_mods.count) return 0;
    u32 result = 0;
    if (row == 0u) {
        result = toggle(g_mods.detail) ? 1u : 3u;
        if (result == 3u) reload();     /* show what the card really holds */
    } else {
        const wl_menu_page_t *p = detail_page(&g_mods.e[g_mods.detail]);
        if (!p || row > p->item_count) return 0;
        const wl_menu_item_t *it = &p->items[row - 1u];
        u32 v = 0;
        if (it->kind == WL_MENU_SWITCH) {
            v = p->get(it->id, p->ctx) ? 0u : 1u;
        } else if (it->kind == WL_MENU_CHOICE) {
            v = p->get(it->id, p->ctx) + 1u;
            if (v >= it->option_count) v = 0;
        }
        p->set(it->id, v, p->ctx);
        result = 1u;
    }
    build_list();
    build_detail();
    return result;
}

/* Text for a slot: 0..5 list rows, 8 root summary, 16 detail title, 17..21 detail
 * labels, 24..28 detail values. Never NULL. */
const char *core_mods_text(u32 which) {
    if (which <= LIST_ROWS) return g_mods.list[which];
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
    if (which == 16u) return g_mods.title;
    if (which >= 17u && which <= 17u + ITEMS) return g_mods.label[which - 17u];
    if (which >= 24u && which <= 24u + ITEMS) return g_mods.mark[which - 24u];
    return "";
}
#endif
