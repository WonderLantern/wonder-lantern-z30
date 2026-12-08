/*
 * Core runtime v2 for Z30/WL.PATCH (Phase 3), linked into the card tail by
 * z30_extensions.features.card.core_rt at its allocated address.
 *
 *   - core_jpeg_dispatch: the pre-JPEG pixel bus (built-in raw clients + mod clients)
 *   - core_pool_event:    stock pool teardown / is-empty notification (built-in
 *                         listeners such as photo_lut, then the lease manager)
 *   - lease manager:      owner-bound image-pool leases with a busy lock
 *   - get_service:        "wl.camera", "wl.file", "wl.draw"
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

/* Rolls back every lease of a mod whose load failed (called by Core's drop_owner). */
void core_lease_drop_owner(u32 owner) {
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
