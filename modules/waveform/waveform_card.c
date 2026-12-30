/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * Multi-mode Exposure Graph payload for Z30 C 1.20 (position-independent Thumb-2).
 *
 * Hooks Z30's native HISTOGRAM_DRAW painter (0x103245FE).
 *   mode == 0: return 0 (fall back to stock monochrome histogram)
 *   mode == 1: Luma Waveform (64x32 BT.601 studio-swing luminance, Z7 II style)
 *   mode == 2: RGB Parade (3-pane R | G | B waveforms, 32x32 per channel)
 *   mode == 3: RGB Overlay Waveform (64x32 full-width additive R/G/B waveform)
 *   mode == 4: RGB Overlay Histogram (64-bin additive R/G/B overlay with Y/C/M/W mixing)
 *
 * Zero pool allocation, zero VG_IMAGE / scissor conflicts, zero recursion.
 */
#include <stdint.h>

#define LUMA_COLS    64u
#define PARADE_COLS  32u
#define HIST_BINS    64u
#define WF_LEVELS    32u
#define SAMPLE_ROWS  32u

/* Compact portrait grid for the 192x72 OpenVG box (cuts OpenVG path count ~4x). */
#define P_LUMA_COLS    32u
#define P_PARADE_COLS  16u
#define P_HIST_BINS    32u
#define P_WF_LEVELS    16u
#define P_SAMPLE_ROWS  16u

#define SRC_W 720u
/* The scanned-out frame is 720x480 in photo live view (3:2) and lower in movie (16:9). */
#define SRC_H_MIN 360u
#define SRC_H_MAX 480u

/* Portrait histogram box in portrait coordinates (matches portrait/layout.py HIST_*). */
#define PORTRAIT_HIST_X 288
#define PORTRAIT_HIST_Y 550
#define PORTRAIT_HIST_W 192
#define PORTRAIT_HIST_H 72

/* Z30 C 1.20 verified addresses (0x103245FE disassembly & af_tracker.c). */
#define LCD_BASE         0x20144000u
#define HIST_TABLE_PTR   0x1073F8ACu   /* *(0x1073F830 + 0x7C) */
#define HIST_CTX_BYTE    0xC1821E29u   /* output context: 0 / 1 / 2 */
#define UI_SERVICE_PHASE 0xC181F6FCu   /* u8: 1 or 2 while live view is settled */
#define VIEW_KIND        0xC18292ACu   /* u8: 0 in photo/video live view */
#define OVERLAY_BUSY0    0xC2016904u   /* u32: non-zero while overlay/dialog busy */
#define OVERLAY_BUSY1    0xC20168F8u   /* u32: non-zero while overlay/dialog busy */

#define RD32(a) (*(const volatile uint32_t *)(uintptr_t)(a))
#define RD8(a)  (*(const volatile uint8_t *)(uintptr_t)(a))

typedef int32_t (*range_fn)(uint32_t addr, uint32_t len, uint32_t op, uint32_t scope);
typedef void (*rect_fn)(const int16_t *rect4, uint32_t color, uint32_t zero);
typedef void (*raw_rect_fn)(const uint32_t *desc8);
typedef void (*commit_fn)(uint32_t flag);

typedef struct {
    uint32_t ori;        /* 0 = landscape (DRAW_RECT), 1/2 = portrait (raw_rect) */
    uint32_t src_h;      /* rows in the scanned-out frame */
    raw_rect_fn raw_rect;
} draw_ctx_t;

#define RANGE_SERVICE ((range_fn)0x10035AACu)  /* ARM mode: even address */
#define DRAW_RECT     ((rect_fn)0x1032B86Du)   /* Thumb */
#define DRAW_COMMIT   ((commit_fn)0x10455E1Bu) /* Thumb */

/* Stock Z30 palette IDs (verified from palette table at 0x107298DC). */
#define COL_BG     0x2F4u /* (  0,   0,   0, 128) */
#define COL_GRID   0x2DAu /* (112, 112, 112, 255) */
#define COL_BORDER 0x2D9u /* (160, 160, 160, 255) */
#define COL_W_LOW  0x2D9u /* (160, 160, 160, 255) */
#define COL_W_MID  0x2D7u /* (216, 216, 216, 255) */
#define COL_W_HIGH 0x001u /* (255, 255, 255, 255) */

/* R / G / B 3-tier density palettes (low / mid / high). */
#define COL_R_LOW  0x002u /* (255,   0,   0, 255) */
#define COL_R_MID  0x025u /* (251,  68,  68, 255) */
#define COL_R_HIGH 0x28Du /* (240,  84,  84, 255) */

#define COL_G_LOW  0x027u /* (  0, 196,  56, 255) */
#define COL_G_MID  0x004u /* (  0, 255,   0, 255) */
#define COL_G_HIGH 0x1DAu /* ( 67, 255,  36, 255) */

#define COL_B_LOW  0x02Au /* (  0, 110, 248, 255) */
#define COL_B_MID  0x2FAu /* (  0, 121, 255, 255) */
#define COL_B_HIGH 0x05Du /* ( 52, 119, 255, 255) */

/* Additive RGB mix colours for RGB Overlay Histogram. */
#define COL_YELLOW  0x008u /* R + G */
#define COL_CYAN    0x006u /* G + B */
#define COL_MAGENTA 0x007u /* R + B */
#define COL_WHITE   0x001u /* R + G + B */

__attribute__((optimize("no-tree-loop-distribute-patterns")))
static void zero_bytes(uint8_t *dst, uint32_t n) {
    while (n--) *dst++ = 0u;
}

static int valid_dram(uint32_t addr, uint32_t span) {
    if (!span || (addr & 3u)) return 0;
    if (addr < 0x40000000u || addr + span <= addr || addr + span > 0xFF800000u) return 0;
    return 1;
}

static int invalidate_plane(uint32_t addr, uint32_t bytes) {
    if (addr < 0x80000000u) return 1;
    uint32_t start = addr & ~63u;
    uint32_t end = (addr + bytes + 63u) & ~63u;
    return RANGE_SERVICE(start, end - start, 2u, 2u) > 0;
}

static int read_lcd_planes(uint32_t *h_out, uint32_t *y_out, uint32_t *yp_out,
                           uint32_t *uv_out, uint32_t *uvp_out, int need_uv) {
    uint32_t size = RD32(LCD_BASE + 0x204u);
    uint32_t h = size >> 16;
    if ((size & 0xFFFFu) != SRC_W || h < SRC_H_MIN || h > SRC_H_MAX) return 0;
    *h_out = h;

    uint32_t slot = (RD32(LCD_BASE + 0x260u) >> 8) & 3u;
    uint32_t y = RD32(LCD_BASE + 0x210u + 4u * slot);
    uint32_t yp = RD32(LCD_BASE + 0x240u);
    if (yp < SRC_W || yp > 2048u || (yp & 3u) || !valid_dram(y, yp * h)) return 0;
    *y_out = y;
    *yp_out = yp;

    if (need_uv) {
        uint32_t uv = RD32(LCD_BASE + 0x220u + 4u * slot);
        uint32_t uvp = RD32(LCD_BASE + 0x250u);
        if (uvp < SRC_W || uvp > 2048u || (uvp & 3u) || !valid_dram(uv, uvp * (h / 2u))) return 0;
        *uv_out = uv;
        *uvp_out = uvp;
    }
    return 1;
}

static int read_hist_box(int16_t box[4]) {
    uint32_t obj = RD32(HIST_TABLE_PTR);
    if (obj < 0x10000000u || obj > 0xEE000000u || (obj & 3u)) return 0;
    uint32_t geom = RD32(obj + 0x30u);
    if (geom < 0x10000000u || geom > 0xEE000000u || (geom & 1u)) return 0;

    uint32_t ctx = RD8(HIST_CTX_BYTE);
    if (ctx > 1u) ctx = 2u;
    const volatile int16_t *src = (const volatile int16_t *)(uintptr_t)(geom + 0x0Au + (ctx << 3));
    box[0] = src[0];
    box[1] = src[1];
    box[2] = src[2];
    box[3] = src[3];

    int32_t w = (int32_t)box[2] - (int32_t)box[0];
    int32_t h = (int32_t)box[3] - (int32_t)box[1];
    if (box[0] < 0 || box[1] < 0 || w < 96 || h < (int32_t)WF_LEVELS + 2 ||
        box[2] > 2048 || box[3] > 2048) {
        return 0;
    }
    return 1;
}

static uint32_t pal_to_rgba(uint32_t pal) {
    switch (pal) {
    case COL_BG:      return 0x00000080u;
    case COL_GRID:    return 0x707070FFu;
    case COL_BORDER:  return 0xA0A0A0FFu; /* also COL_W_LOW */
    case COL_W_MID:   return 0xD8D8D8FFu;
    case COL_W_HIGH:  return 0xFFFFFFFFu; /* also COL_WHITE */
    case COL_R_LOW:   return 0xFF0000FFu;
    case COL_R_MID:   return 0xFB4444FFu;
    case COL_R_HIGH:  return 0xF05454FFu;
    case COL_G_LOW:   return 0x00C438FFu;
    case COL_G_MID:   return 0x00FF00FFu;
    case COL_G_HIGH:  return 0x43FF24FFu;
    case COL_B_LOW:   return 0x006EF8FFu;
    case COL_B_MID:   return 0x0079FFFFu;
    case COL_B_HIGH:  return 0x3477FFFFu;
    case COL_YELLOW:  return 0xFFFF00FFu;
    case COL_CYAN:    return 0x00FFFFFFu;
    case COL_MAGENTA: return 0xFF00FFFFu;
    default:          return 0xFFFFFFFFu;
    }
}

static void fill_box(const draw_ctx_t *ctx, int32_t x0, int32_t y0, int32_t x1, int32_t y1, uint32_t color) {
    if (ctx->ori == 0u) {
        int16_t r[4];
        r[0] = (int16_t)x0;
        r[1] = (int16_t)y0;
        r[2] = (int16_t)x1;
        r[3] = (int16_t)y1;
        DRAW_RECT(r, color, 0u);
        return;
    }
    int32_t w = x1 - x0;
    int32_t h = y1 - y0;
    if (w <= 0 || h <= 0) return;
    uint32_t desc[8];
    if (ctx->ori == 2u) {
        desc[0] = (uint32_t)y0;
        desc[1] = (uint32_t)x0;
    } else {
        desc[0] = (uint32_t)(720 - y1);
        desc[1] = (uint32_t)(480 - x1);
    }
    desc[2] = (uint32_t)h;
    desc[3] = (uint32_t)w;
    desc[4] = pal_to_rgba(color);
    desc[5] = 0u;
    desc[6] = 0u;
    desc[7] = 0u;
    ctx->raw_rect(desc);
}

static uint32_t luma_level(uint32_t y) {
    if (y <= 16u) return 0u;
    if (y >= 235u) return WF_LEVELS - 1u;
    /* 9277 / 65536 == 0.1415558 ~= 31 / 219 (zero divisions in inner loop). */
    return ((y - 16u) * 9277u) >> 16;
}

static uint32_t clamp_u8(int32_t v) {
    if (v <= 0) return 0u;
    if (v >= 255) return 255u;
    return (uint32_t)v;
}

static uint32_t luma_ink(uint32_t density) {
    if (density >= 3u) return COL_W_HIGH;
    if (density >= 2u) return COL_W_MID;
    if (density >= 1u) return COL_W_LOW;
    return 0u;
}

static uint32_t parade_ink(uint32_t ch, uint32_t density) {
    if (!density) return 0u;
    if (ch == 0u) return (density >= 3u) ? COL_R_HIGH : ((density >= 2u) ? COL_R_MID : COL_R_LOW);
    if (ch == 1u) return (density >= 3u) ? COL_G_HIGH : ((density >= 2u) ? COL_G_MID : COL_G_LOW);
    return (density >= 3u) ? COL_B_HIGH : ((density >= 2u) ? COL_B_MID : COL_B_LOW);
}

/* 2-bit saturating counter (0..3) packed 4 columns per byte: cuts UI stack usage 4x. */
static inline void sat2_inc(uint8_t *row, uint32_t col) {
    uint32_t idx = col >> 2;
    uint32_t shift = (col & 3u) << 1;
    uint32_t v = (row[idx] >> shift) & 3u;
    if (v < 3u) row[idx] = (uint8_t)(row[idx] + (1u << shift));
}

static inline uint32_t sat2_get(const uint8_t *row, uint32_t col) {
    return (row[col >> 2] >> ((col & 3u) << 1)) & 3u;
}

static void draw_luma_waveform(const draw_ctx_t *ctx, int32_t bx, int32_t by, int32_t bw, int32_t bh,
                               uint32_t y_addr, uint32_t yp) {
    uint8_t plot[WF_LEVELS][LUMA_COLS / 4u];
    uint16_t sx_lut[LUMA_COLS];
    int16_t x_lut[LUMA_COLS + 1u];
    uint32_t cols = (ctx->ori == 0u) ? LUMA_COLS : P_LUMA_COLS;
    uint32_t levels = (ctx->ori == 0u) ? WF_LEVELS : P_WF_LEVELS;
    zero_bytes(&plot[0][0], sizeof(plot));

    for (uint32_t col = 0u; col <= cols; ++col) {
        x_lut[col] = (int16_t)(bx + 1 + (int32_t)(col * (uint32_t)(bw - 2)) / (int32_t)cols);
    }

    if (ctx->ori == 0u) {
        for (uint32_t col = 0u; col < cols; ++col) {
            sx_lut[col] = (uint16_t)(((2u * col + 1u) * SRC_W) / (2u * cols));
        }
        for (uint32_t sr = 0u; sr < SAMPLE_ROWS; ++sr) {
            uint32_t sy = ((2u * sr + 1u) * ctx->src_h) / (2u * SAMPLE_ROWS);
            const volatile uint8_t *line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
            for (uint32_t col = 0u; col < cols; ++col) {
                uint32_t lv = luma_level(line[sx_lut[col]]);
                sat2_inc(plot[lv], col);
            }
        }
    } else {
        for (uint32_t sr = 0u; sr < P_SAMPLE_ROWS; ++sr) {
            sx_lut[sr] = (uint16_t)(((2u * sr + 1u) * SRC_W) / (2u * P_SAMPLE_ROWS));
        }
        for (uint32_t col = 0u; col < cols; ++col) {
            uint32_t sc = (ctx->ori == 2u) ? (cols - 1u - col) : col;
            uint32_t sy = ((2u * sc + 1u) * ctx->src_h) / (2u * cols);
            const volatile uint8_t *line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
            for (uint32_t sr = 0u; sr < P_SAMPLE_ROWS; ++sr) {
                uint32_t lv = luma_level(line[sx_lut[sr]]) >> 1;
                sat2_inc(plot[lv], col);
            }
        }
    }

    fill_box(ctx, bx, by, bx + bw, by + bh, COL_BG);
    for (int32_t line = 0; line <= 4; ++line) {
        int32_t gy = by + ((bh - 1) * line) / 4;
        fill_box(ctx, bx, gy, bx + bw, gy + 1, COL_GRID);
    }
    fill_box(ctx, bx, by, bx + 1, by + bh, COL_BORDER);
    fill_box(ctx, bx + bw - 1, by, bx + bw, by + bh, COL_BORDER);

    for (uint32_t row = 0u; row < levels; ++row) {
        int32_t y0 = by + 1 + (int32_t)((levels - 1u - row) * (uint32_t)(bh - 2)) / (int32_t)levels;
        int32_t y1 = by + 1 + (int32_t)((levels - row) * (uint32_t)(bh - 2)) / (int32_t)levels;
        if (y1 <= y0) y1 = y0 + 1;

        uint32_t col = 0u;
        while (col < cols) {
            uint32_t start = col++;
            uint32_t ink = luma_ink(sat2_get(plot[row], start));
            while (col < cols && luma_ink(sat2_get(plot[row], col)) == ink) ++col;
            if (ink) {
                int32_t x0 = x_lut[start];
                int32_t x1 = x_lut[col];
                if (x1 <= x0) x1 = x0 + 1;
                fill_box(ctx, x0, y0, x1, y1, ink);
            }
        }
    }
}

static void draw_rgb_parade(const draw_ctx_t *ctx, int32_t bx, int32_t by, int32_t bw, int32_t bh,
                            uint32_t y_addr, uint32_t yp, uint32_t uv_addr, uint32_t uvp) {
    uint8_t plot[3][WF_LEVELS][PARADE_COLS / 4u];
    uint16_t sx_lut[PARADE_COLS];
    uint32_t cols = (ctx->ori == 0u) ? PARADE_COLS : P_PARADE_COLS;
    uint32_t levels = (ctx->ori == 0u) ? WF_LEVELS : P_WF_LEVELS;
    zero_bytes(&plot[0][0][0], sizeof(plot));

    if (ctx->ori == 0u) {
        for (uint32_t col = 0u; col < cols; ++col) {
            sx_lut[col] = (uint16_t)(((2u * col + 1u) * SRC_W) / (2u * cols));
        }
        for (uint32_t sr = 0u; sr < SAMPLE_ROWS; ++sr) {
            uint32_t sy = ((2u * sr + 1u) * ctx->src_h) / (2u * SAMPLE_ROWS);
            const volatile uint8_t *y_line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
            const volatile uint8_t *uv_line = (const volatile uint8_t *)(uintptr_t)(uv_addr + (sy >> 1) * uvp);

            for (uint32_t col = 0u; col < cols; ++col) {
                uint32_t sx = sx_lut[col];
                uint32_t uv_x = sx & ~1u;
                int32_t yv = (int32_t)y_line[sx];
                int32_t cb = (int32_t)uv_line[uv_x] - 128;
                int32_t cr = (int32_t)uv_line[uv_x + 1u] - 128;

                int32_t c = (yv <= 16) ? 0 : ((yv - 16) * 298);
                uint32_t r = clamp_u8((c + 409 * cr + 128) >> 8);
                uint32_t g = clamp_u8((c - 100 * cb - 208 * cr + 128) >> 8);
                uint32_t b = clamp_u8((c + 516 * cb + 128) >> 8);

                sat2_inc(plot[0][r >> 3], col);
                sat2_inc(plot[1][g >> 3], col);
                sat2_inc(plot[2][b >> 3], col);
            }
        }
    } else {
        for (uint32_t sr = 0u; sr < P_SAMPLE_ROWS; ++sr) {
            sx_lut[sr] = (uint16_t)(((2u * sr + 1u) * SRC_W) / (2u * P_SAMPLE_ROWS));
        }
        for (uint32_t col = 0u; col < cols; ++col) {
            uint32_t sc = (ctx->ori == 2u) ? (cols - 1u - col) : col;
            uint32_t sy = ((2u * sc + 1u) * ctx->src_h) / (2u * cols);
            const volatile uint8_t *y_line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
            const volatile uint8_t *uv_line = (const volatile uint8_t *)(uintptr_t)(uv_addr + (sy >> 1) * uvp);

            for (uint32_t sr = 0u; sr < P_SAMPLE_ROWS; ++sr) {
                uint32_t sx = sx_lut[sr];
                uint32_t uv_x = sx & ~1u;
                int32_t yv = (int32_t)y_line[sx];
                int32_t cb = (int32_t)uv_line[uv_x] - 128;
                int32_t cr = (int32_t)uv_line[uv_x + 1u] - 128;

                int32_t c = (yv <= 16) ? 0 : ((yv - 16) * 298);
                uint32_t r = clamp_u8((c + 409 * cr + 128) >> 8);
                uint32_t g = clamp_u8((c - 100 * cb - 208 * cr + 128) >> 8);
                uint32_t b = clamp_u8((c + 516 * cb + 128) >> 8);

                sat2_inc(plot[0][r >> 4], col);
                sat2_inc(plot[1][g >> 4], col);
                sat2_inc(plot[2][b >> 4], col);
            }
        }
    }

    fill_box(ctx, bx, by, bx + bw, by + bh, COL_BG);
    for (int32_t line = 0; line <= 4; ++line) {
        int32_t gy = by + ((bh - 1) * line) / 4;
        fill_box(ctx, bx, gy, bx + bw, gy + 1, COL_GRID);
    }

    int32_t pane_w = (bw - 4) / 3;
    int32_t div1 = bx + 1 + pane_w;
    int32_t div2 = div1 + 1 + pane_w;
    fill_box(ctx, bx, by, bx + 1, by + bh, COL_BORDER);
    fill_box(ctx, div1, by, div1 + 1, by + bh, COL_GRID);
    fill_box(ctx, div2, by, div2 + 1, by + bh, COL_GRID);
    fill_box(ctx, bx + bw - 1, by, bx + bw, by + bh, COL_BORDER);

    int32_t pane_x[3] = { bx + 1, div1 + 1, div2 + 1 };
    int32_t pane_widths[3] = { pane_w, pane_w, (bx + bw - 1) - (div2 + 1) };

    for (uint32_t ch = 0u; ch < 3u; ++ch) {
        int32_t px = pane_x[ch];
        int32_t pw = pane_widths[ch];
        for (uint32_t row = 0u; row < levels; ++row) {
            int32_t y0 = by + 1 + (int32_t)((levels - 1u - row) * (uint32_t)(bh - 2)) / (int32_t)levels;
            int32_t y1 = by + 1 + (int32_t)((levels - row) * (uint32_t)(bh - 2)) / (int32_t)levels;
            if (y1 <= y0) y1 = y0 + 1;

            uint32_t col = 0u;
            while (col < cols) {
                uint32_t start = col++;
                uint32_t ink = parade_ink(ch, sat2_get(plot[ch][row], start));
                while (col < cols && parade_ink(ch, sat2_get(plot[ch][row], col)) == ink) ++col;
                if (ink) {
                    int32_t x0 = px + (int32_t)(start * (uint32_t)pw) / (int32_t)cols;
                    int32_t x1 = px + (int32_t)(col * (uint32_t)pw) / (int32_t)cols;
                    if (x1 <= x0) x1 = x0 + 1;
                    fill_box(ctx, x0, y0, x1, y1, ink);
                }
            }
        }
    }
}

static uint32_t mask_to_color(uint32_t mask) {
    /* bit 0 = R, bit 1 = G, bit 2 = B */
    if (mask == 7u) return COL_WHITE;
    if (mask == 3u) return COL_YELLOW;
    if (mask == 6u) return COL_CYAN;
    if (mask == 5u) return COL_MAGENTA;
    if (mask == 1u) return COL_R_MID;
    if (mask == 2u) return COL_G_MID;
    return COL_B_MID;
}

static void draw_rgb_histogram(const draw_ctx_t *ctx, int32_t bx, int32_t by, int32_t bw, int32_t bh,
                               uint32_t y_addr, uint32_t yp, uint32_t uv_addr, uint32_t uvp) {
    uint16_t bins[3][HIST_BINS];
    uint16_t sx_lut[HIST_BINS];
    uint32_t nbins = (ctx->ori == 0u) ? HIST_BINS : P_HIST_BINS;
    uint32_t srows = (ctx->ori == 0u) ? SAMPLE_ROWS : P_SAMPLE_ROWS;
    uint32_t shift = (ctx->ori == 0u) ? 2u : 3u;
    zero_bytes((uint8_t *)&bins[0][0], sizeof(bins));

    for (uint32_t col = 0u; col < nbins; ++col) {
        sx_lut[col] = (uint16_t)(((2u * col + 1u) * SRC_W) / (2u * nbins));
    }

    /* Sample srows x nbins pixels across the frame. */
    for (uint32_t sr = 0u; sr < srows; ++sr) {
        uint32_t sy = ((2u * sr + 1u) * ctx->src_h) / (2u * srows);
        const volatile uint8_t *y_line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
        const volatile uint8_t *uv_line = (const volatile uint8_t *)(uintptr_t)(uv_addr + (sy >> 1) * uvp);

        for (uint32_t col = 0u; col < nbins; ++col) {
            uint32_t sx = sx_lut[col];
            uint32_t uv_x = sx & ~1u;
            int32_t yv = (int32_t)y_line[sx];
            int32_t cb = (int32_t)uv_line[uv_x] - 128;
            int32_t cr = (int32_t)uv_line[uv_x + 1u] - 128;

            int32_t c = (yv <= 16) ? 0 : ((yv - 16) * 298);
            uint32_t r = clamp_u8((c + 409 * cr + 128) >> 8);
            uint32_t g = clamp_u8((c - 100 * cb - 208 * cr + 128) >> 8);
            uint32_t b = clamp_u8((c + 516 * cb + 128) >> 8);

            bins[0][r >> shift]++;
            bins[1][g >> shift]++;
            bins[2][b >> shift]++;
        }
    }

    /* Scale cap: min(peak, 4 * mean) across all 3 channels (same as stock histogram). */
    uint32_t peak = 1u;
    for (uint32_t ch = 0u; ch < 3u; ++ch) {
        for (uint32_t i = 0u; i < nbins; ++i) {
            if (bins[ch][i] > peak) peak = bins[ch][i];
        }
    }
    uint32_t cap = srows * 4u; /* 4 * mean = (srows * nbins * 4) / nbins */
    if (peak > cap) peak = cap;

    fill_box(ctx, bx, by, bx + bw, by + bh, COL_BG);
    for (int32_t i = 1; i <= 3; ++i) {
        int32_t gx = bx + (bw * i) / 4;
        fill_box(ctx, gx, by, gx + 1, by + bh, COL_GRID);
    }
    fill_box(ctx, bx, by, bx + bw, by + 1, COL_BORDER);
    fill_box(ctx, bx, by + bh - 1, bx + bw, by + bh, COL_BORDER);
    fill_box(ctx, bx, by, bx + 1, by + bh, COL_BORDER);
    fill_box(ctx, bx + bw - 1, by, bx + bw, by + bh, COL_BORDER);

    int32_t inner_h = bh - 2;
    int32_t bot = by + bh - 1;

    for (uint32_t i = 0u; i < nbins; ++i) {
        int32_t x0 = bx + 1 + (int32_t)(i * (uint32_t)(bw - 2)) / (int32_t)nbins;
        int32_t x1 = bx + 1 + (int32_t)((i + 1u) * (uint32_t)(bw - 2)) / (int32_t)nbins;
        if (x1 <= x0) x1 = x0 + 1;

        /* Heights for R, G, B in 0..inner_h */
        int32_t h[3];
        uint32_t id[3] = { 0u, 1u, 2u };
        for (uint32_t ch = 0u; ch < 3u; ++ch) {
            uint32_t v = ((uint32_t)bins[ch][i] * (uint32_t)inner_h) / peak;
            if (v > (uint32_t)inner_h) v = (uint32_t)inner_h;
            h[ch] = (int32_t)v;
        }

        /* Sort 3 channels ascending by height so we draw 3 non-overlapping additive bands. */
        if (h[id[0]] > h[id[1]]) { uint32_t t = id[0]; id[0] = id[1]; id[1] = t; }
        if (h[id[1]] > h[id[2]]) { uint32_t t = id[1]; id[1] = id[2]; id[2] = t; }
        if (h[id[0]] > h[id[1]]) { uint32_t t = id[0]; id[0] = id[1]; id[1] = t; }

        int32_t h0 = h[id[0]], h1 = h[id[1]], h2 = h[id[2]];
        if (h0 > 0) {
            fill_box(ctx, x0, bot - h0, x1, bot, COL_WHITE);
        }
        if (h1 > h0) {
            uint32_t m = (1u << id[1]) | (1u << id[2]);
            fill_box(ctx, x0, bot - h1, x1, bot - h0, mask_to_color(m));
        }
        if (h2 > h1) {
            uint32_t m = (1u << id[2]);
            fill_box(ctx, x0, bot - h2, x1, bot - h1, mask_to_color(m));
        }
    }
}

static inline void nib_or(uint8_t *row, uint32_t col, uint32_t bit) {
    uint32_t idx = col >> 1;
    uint32_t shift = (col & 1u) << 2;
    row[idx] = (uint8_t)(row[idx] | (bit << shift));
}

static inline uint32_t nib_get(const uint8_t *row, uint32_t col) {
    return (row[col >> 1] >> ((col & 1u) << 2)) & 0xFu;
}

static void draw_rgb_overlay_waveform(const draw_ctx_t *ctx, int32_t bx, int32_t by, int32_t bw, int32_t bh,
                                      uint32_t y_addr, uint32_t yp, uint32_t uv_addr, uint32_t uvp) {
    uint8_t mask[WF_LEVELS][LUMA_COLS / 2u];
    uint16_t sx_lut[LUMA_COLS];
    int16_t x_lut[LUMA_COLS + 1u];
    uint32_t cols = (ctx->ori == 0u) ? LUMA_COLS : P_LUMA_COLS;
    uint32_t levels = (ctx->ori == 0u) ? WF_LEVELS : P_WF_LEVELS;
    zero_bytes(&mask[0][0], sizeof(mask));

    for (uint32_t col = 0u; col <= cols; ++col) {
        x_lut[col] = (int16_t)(bx + 1 + (int32_t)(col * (uint32_t)(bw - 2)) / (int32_t)cols);
    }

    if (ctx->ori == 0u) {
        for (uint32_t col = 0u; col < cols; ++col) {
            sx_lut[col] = (uint16_t)(((2u * col + 1u) * SRC_W) / (2u * cols));
        }
        for (uint32_t sr = 0u; sr < SAMPLE_ROWS; ++sr) {
            uint32_t sy = ((2u * sr + 1u) * ctx->src_h) / (2u * SAMPLE_ROWS);
            const volatile uint8_t *y_line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
            const volatile uint8_t *uv_line = (const volatile uint8_t *)(uintptr_t)(uv_addr + (sy >> 1) * uvp);

            for (uint32_t col = 0u; col < cols; ++col) {
                uint32_t sx = sx_lut[col];
                uint32_t uv_x = sx & ~1u;
                int32_t yv = (int32_t)y_line[sx];
                int32_t cb = (int32_t)uv_line[uv_x] - 128;
                int32_t cr = (int32_t)uv_line[uv_x + 1u] - 128;

                int32_t c = (yv <= 16) ? 0 : ((yv - 16) * 298);
                uint32_t r = clamp_u8((c + 409 * cr + 128) >> 8);
                uint32_t g = clamp_u8((c - 100 * cb - 208 * cr + 128) >> 8);
                uint32_t b = clamp_u8((c + 516 * cb + 128) >> 8);

                nib_or(mask[r >> 3], col, 1u);
                nib_or(mask[g >> 3], col, 2u);
                nib_or(mask[b >> 3], col, 4u);
            }
        }
    } else {
        for (uint32_t sr = 0u; sr < P_SAMPLE_ROWS; ++sr) {
            sx_lut[sr] = (uint16_t)(((2u * sr + 1u) * SRC_W) / (2u * P_SAMPLE_ROWS));
        }
        for (uint32_t col = 0u; col < cols; ++col) {
            uint32_t sc = (ctx->ori == 2u) ? (cols - 1u - col) : col;
            uint32_t sy = ((2u * sc + 1u) * ctx->src_h) / (2u * cols);
            const volatile uint8_t *y_line = (const volatile uint8_t *)(uintptr_t)(y_addr + sy * yp);
            const volatile uint8_t *uv_line = (const volatile uint8_t *)(uintptr_t)(uv_addr + (sy >> 1) * uvp);

            for (uint32_t sr = 0u; sr < P_SAMPLE_ROWS; ++sr) {
                uint32_t sx = sx_lut[sr];
                uint32_t uv_x = sx & ~1u;
                int32_t yv = (int32_t)y_line[sx];
                int32_t cb = (int32_t)uv_line[uv_x] - 128;
                int32_t cr = (int32_t)uv_line[uv_x + 1u] - 128;

                int32_t c = (yv <= 16) ? 0 : ((yv - 16) * 298);
                uint32_t r = clamp_u8((c + 409 * cr + 128) >> 8);
                uint32_t g = clamp_u8((c - 100 * cb - 208 * cr + 128) >> 8);
                uint32_t b = clamp_u8((c + 516 * cb + 128) >> 8);

                nib_or(mask[r >> 4], col, 1u);
                nib_or(mask[g >> 4], col, 2u);
                nib_or(mask[b >> 4], col, 4u);
            }
        }
    }

    fill_box(ctx, bx, by, bx + bw, by + bh, COL_BG);
    for (int32_t line = 0; line <= 4; ++line) {
        int32_t gy = by + ((bh - 1) * line) / 4;
        fill_box(ctx, bx, gy, bx + bw, gy + 1, COL_GRID);
    }
    fill_box(ctx, bx, by, bx + 1, by + bh, COL_BORDER);
    fill_box(ctx, bx + bw - 1, by, bx + bw, by + bh, COL_BORDER);

    for (uint32_t row = 0u; row < levels; ++row) {
        int32_t y0 = by + 1 + (int32_t)((levels - 1u - row) * (uint32_t)(bh - 2)) / (int32_t)levels;
        int32_t y1 = by + 1 + (int32_t)((levels - row) * (uint32_t)(bh - 2)) / (int32_t)levels;
        if (y1 <= y0) y1 = y0 + 1;

        uint32_t col = 0u;
        while (col < cols) {
            uint32_t start = col++;
            uint32_t m = nib_get(mask[row], start);
            while (col < cols && nib_get(mask[row], col) == m) ++col;
            if (m) {
                int32_t x0 = x_lut[start];
                int32_t x1 = x_lut[col];
                if (x1 <= x0) x1 = x0 + 1;
                fill_box(ctx, x0, y0, x1, y1, mask_to_color(m));
            }
        }
    }
}

__attribute__((section(".text.entry"), used))
uint32_t wf_paint(uint32_t object, uint32_t mode, uint32_t ori, uint32_t raw_rect_addr) {
    if (mode == 0u || mode > 4u) return 0u;

    /* Guard LCD MMIO (0x20144000) so standby/early boot/wake transitions never read gated clocks. */
    uint32_t phase = RD8(UI_SERVICE_PHASE);
    if (phase != 1u && phase != 2u) return 0u;
    if (RD8(VIEW_KIND) != 0u) return 0u;
    if (RD32(OVERLAY_BUSY0) != 0u || RD32(OVERLAY_BUSY1) != 0u) return 0u;

    draw_ctx_t ctx;
    int32_t bx, by, bw, bh;
    if (object == 0u && (ori == 1u || ori == 2u) && (raw_rect_addr & 1u) != 0u) {
        ctx.ori = ori;
        ctx.raw_rect = (raw_rect_fn)(uintptr_t)raw_rect_addr;
        bx = PORTRAIT_HIST_X;
        by = PORTRAIT_HIST_Y;
        bw = PORTRAIT_HIST_W;
        bh = PORTRAIT_HIST_H;
    } else {
        if (object < 0x80000000u || object > 0xEE000000u || (object & 3u)) return 0u;
        if (RD32(object + 0x28u) == 0u) return 0u;
        ctx.ori = 0u;
        ctx.raw_rect = (raw_rect_fn)0;
        int16_t box[4];
        if (!read_hist_box(box)) return 0u;
        bx = box[0];
        by = box[1];
        bw = (int32_t)box[2] - bx;
        bh = (int32_t)box[3] - by;
    }

    int need_uv = (mode != 1u);
    uint32_t y_addr = 0u, yp = 0u, uv_addr = 0u, uvp = 0u;
    if (!read_lcd_planes(&ctx.src_h, &y_addr, &yp, &uv_addr, &uvp, need_uv)) return 0u;

    if (!invalidate_plane(y_addr, yp * ctx.src_h)) return 0u;
    if (need_uv && !invalidate_plane(uv_addr, uvp * (ctx.src_h / 2u))) return 0u;
    __asm__ volatile("dsb" ::: "memory");

    if (mode == 1u) {
        draw_luma_waveform(&ctx, bx, by, bw, bh, y_addr, yp);
    } else if (mode == 2u) {
        draw_rgb_parade(&ctx, bx, by, bw, bh, y_addr, yp, uv_addr, uvp);
    } else if (mode == 3u) {
        draw_rgb_overlay_waveform(&ctx, bx, by, bw, bh, y_addr, yp, uv_addr, uvp);
    } else {
        draw_rgb_histogram(&ctx, bx, by, bw, bh, y_addr, yp, uv_addr, uvp);
    }

    if (ctx.ori == 0u) {
        DRAW_COMMIT(RD8(HIST_CTX_BYTE) == 1u ? 1u : 0u);
    }
    return 1u;
}
