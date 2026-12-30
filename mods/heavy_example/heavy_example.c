/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * Heavy-algorithm mod template (Phase 3): the pattern a model-inference mod such as
 * bird-eye detection follows, with a toy "model" so it stays small.
 *
 *   - Weights live on the card (A:\Z30\MODS\HEAVY.BIN) and are read into a shared
 *     image-pool lease, not into the mod's own tail. The lease can be reclaimed by
 *     the stock pool teardown at any mode switch; `generation` tells us when the
 *     weights must be read again.
 *   - Loading is blocking SD I/O, so it happens on the tick bus, never on the JPEG
 *     or overlay bus. The JPEG bus only uses the weights if they are loaded and the
 *     lease can be locked without waiting.
 *   - "Inference" runs on every captured main image (pre-JPEG bus, after all
 *     built-ins): it finds the brightest 16x16 luma block, weighted by the first
 *     weight byte. The result box is drawn on the live view for 2 s through the
 *     portable "wl.draw" service.
 *   - No fixed body address is used: one .PAT for every body whose Core offers the
 *     JPEG bus, leases and services.
 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.example.heavy",
    .version = WL_VER(1, 0),
    .min_core_api = 2,
    .priority = 80,
    .required_caps = WL_CORE_FLAG_JPEG_PRE | WL_CORE_FLAG_LEASE | WL_CORE_FLAG_SERVICES,
    .name = "Heavy mod example",
    .author = "Wonder Lantern"
);

#define WEIGHTS_PATH  "A:\Z30\MODS\HEAVY.BIN"
#define WEIGHTS_BYTES (1u << 20)        /* 1 MiB lease */
#define BLOCK         16u
#define SHOW_MS       2000u
#define BOX_RGBA      0xFF00FF00u       /* opaque green */

static const wl_core_api_t *g_api;
static const wl_camera_ops_t *g_cam;
static const wl_file_ops_t *g_file;
static const wl_draw_ops_t *g_draw;     /* NULL without an overlay bus */
static wl_lease_t *g_weights;
static volatile uint32_t g_loaded_gen;  /* lease generation the weights were read into */
static volatile uint32_t g_weights_bytes;

/* Latest result, in live-view coordinates (720 x 480 OSD), and when it was found. */
static volatile int32_t g_box[4];
static volatile uint32_t g_box_ms;
static volatile uint32_t g_box_valid;
static uint32_t g_drawn;

static void on_lease_lost(wl_lease_t *lease, void *ctx) {
    (void)lease;
    (void)ctx;
    g_loaded_gen = 0;   /* contents gone; the tick reloads after the next acquire */
}

/* Tick bus (blocking work allowed): (re)load the weights into the lease when needed. */
static void on_tick(void *ctx) {
    (void)ctx;
    uint8_t *base = (uint8_t *)g_api->lease_acquire(g_weights);
    if (!base) {
        return;                         /* pool inactive (e.g. playback) or busy: try later */
    }
    if (g_loaded_gen != g_weights->generation) {
        uint32_t got = 0;
        if (g_file->read(WEIGHTS_PATH, base, WEIGHTS_BYTES, &got) && got) {
            g_weights_bytes = got;
            g_loaded_gen = g_weights->generation;
        }
    }
    g_api->lease_release(g_weights);
}

/* Pre-JPEG bus: toy inference on the captured luma plane. Never blocks. */
static void on_jpeg(const wl_jpeg_frame_t *f, void *ctx) {
    (void)ctx;
    if (f->site != WL_JPEG_SITE_MAIN || f->width < BLOCK || f->height < BLOCK) {
        return;
    }
    const uint8_t *w = (const uint8_t *)g_api->lease_acquire(g_weights);
    if (!w) {
        return;
    }
    if (g_loaded_gen == g_weights->generation && g_weights_bytes) {
        uint32_t gain = (uint32_t)w[0] + 1u, best = 0, bx = 0, by = 0;
        uint32_t step_x = f->width / 32u > BLOCK ? f->width / 32u : BLOCK;
        uint32_t step_y = f->height / 24u > BLOCK ? f->height / 24u : BLOCK;
        for (uint32_t y = 0; y + BLOCK <= f->height; y += step_y) {
            for (uint32_t x = 0; x + BLOCK <= f->width; x += step_x) {
                uint32_t sum = 0;
                for (uint32_t j = 0; j < BLOCK; j += 4u) {
                    const uint8_t *row = f->y + (y + j) * f->y_stride + x;
                    for (uint32_t i = 0; i < BLOCK; i += 4u) {
                        sum += row[i];
                    }
                }
                sum *= gain;
                if (sum > best) {
                    best = sum;
                    bx = x;
                    by = y;
                }
            }
        }
        g_box[0] = (int32_t)(bx * 720u / f->width);
        g_box[1] = (int32_t)(by * 480u / f->height);
        g_box[2] = (int32_t)(step_x * 720u / f->width) + 8;
        g_box[3] = (int32_t)(step_y * 480u / f->height) + 8;
        g_box_ms = g_cam->ms();
        g_box_valid = 1u;
    }
    g_api->lease_release(g_weights);
}

static void outline(int32_t x, int32_t y, int32_t w, int32_t h, int clear) {
    const int32_t t = 3;
    if (clear) {
        g_draw->clear_rect(x - t, y - t, w + 2 * t, h + 2 * t);
        return;
    }
    g_draw->fill_rect(x - t, y - t, w + 2 * t, t, BOX_RGBA);
    g_draw->fill_rect(x - t, y + h, w + 2 * t, t, BOX_RGBA);
    g_draw->fill_rect(x - t, y, t, h, BOX_RGBA);
    g_draw->fill_rect(x + w, y, t, h, BOX_RGBA);
}

/* Overlay bus: show the last result for SHOW_MS, then erase it once. */
static void on_overlay(void *ctx) {
    (void)ctx;
    if (!g_draw || !g_cam->is_photo_liveview()) {
        return;
    }
    if (g_box_valid && g_cam->ms() - g_box_ms < SHOW_MS) {
        outline(g_box[0], g_box[1], g_box[2], g_box[3], 0);
        g_drawn = 1u;
    } else if (g_drawn) {
        outline(g_box[0], g_box[1], g_box[2], g_box[3], 1);
        g_drawn = 0u;
        g_box_valid = 0u;
    }
}

int wl_mod_init(const wl_core_api_t *api) {
    g_api = api;
    g_cam = (const wl_camera_ops_t *)wl_get_service(api, WL_SERVICE_CAMERA, 1u);
    g_file = (const wl_file_ops_t *)wl_get_service(api, WL_SERVICE_FILE, 1u);
    g_draw = (const wl_draw_ops_t *)wl_get_service(api, WL_SERVICE_DRAW, 1u);
    if (!g_cam || !g_file) {
        return 0;
    }
    g_weights = wl_lease_create(api, WEIGHTS_BYTES, on_lease_lost, 0);
    if (!g_weights) {
        return 0;
    }
    if (!wl_register_tick(api, 500u, on_tick, 0) || !wl_register_jpeg_pre(api, 90u, on_jpeg, 0)) {
        return 0;
    }
    if (g_draw && !wl_register_overlay(api, 90u, on_overlay, 0)) {
        return 0;
    }
    return 1;
}
