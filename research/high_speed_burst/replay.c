/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Offline v89 controller replay. No firmware calls, MMIO or host time.
 * Include the DevKit src directory. The MODEL_PHASE branch substitutes
 * synthetic sensor edges only in this harness, never in a camera build.
 *
 * inputs[0..9]: requested frames, TG lines, first template ready (from
 * edge 0), Q0 MIPU service, first JPEG service, subsequent JPEG service,
 * Q1 MIPU service, handoff pause, last edge to DMA fence, optional
 * 1-based SD failure index. inputs[10] selects serial tail processing.
 * inputs[16+i] is JPEG bytes, [128+i] is
 * SD service through close. All external times are microseconds.
 */
#define MODEL_PHASE 1
#include "stream/controller.h"

uint32_t inputs[256];
uint32_t result[32];

enum { EDGE, TEMPLATE, LAST_DMA, MIPU, JPEG, SD, ACK, EVENT_COUNT };
enum { FULL = 1, RAW_PRESSURE, FIFO_PRESSURE, FAILED };
enum { BAD_ARGUMENT = 1, TIME_OVERFLOW, NO_EVENT, BAD_COMMAND, BAD_DRAIN, OVERLAP };

static u64 phase(u32 edge) {
    /* 490 clocks per line, 72 MHz TG, 48 MHz counter. */
    return (edge * inputs[1] * 980u + 1u) / 3u;
}

static u32 edge_us(u32 edge) {
    return ((u32)phase(edge) + 24u) / 48u;
}

static u32 after(u32 now, u32 delay) {
    if (delay >= UINT32_MAX - now) {
        result[0] = TIME_OVERFLOW;
        return UINT32_MAX;
    }
    return now + delay;
}

static int valid_input(void) {
    if (!inputs[0] || inputs[0] > BURST_LIMIT || inputs[0] > 96u ||
        !inputs[1] || inputs[1] > (UINT32_MAX - 1u) / (96u * 980u) ||
        inputs[9] > inputs[0]) return 0;
    for (u32 k = 2; k <= 8; ++k)
        if (inputs[k] == UINT32_MAX || (!inputs[k] && k != 2 && k != 7)) return 0;
    for (u32 i = 0; i < inputs[0]; ++i)
        if (!inputs[128+i]) return 0;
    return 1;
}

/* Check the entire new hardware window against every JPEG still awaiting
 * file close, including the current SD transfer, independently of q.used. */
static int disjoint(const JQueue *q, const Command *c) {
    if (c->n != OUT_WINDOW || (c->addr & 511u) || c->addr < q->base[0] ||
        c->addr - q->base[0] > q->span - OUT_WINDOW) return 0;
    for (u32 i = q->pop; i < q->put; ++i) {
        const Ticket *t = &q->ticket[i & OUT_MASK];
        if (t->addr < c->addr + c->n && c->addr < t->addr + t->length) return 0;
    }
    return 1;
}

static void dispatch(Control *s, u32 *due, u32 now) {
    /* Like pump_ctl(), issue all runnable consumers at the current time. */
    for (u32 k = 0; k < 4; ++k) {
        Command c = issue(s, (u64)now * 48u);
        if (!c.type) return;
        if (c.gen >= inputs[0]) break;
        if (c.type == START_M && due[MIPU] == UINT32_MAX)
            due[MIPU] = after(now, inputs[s->mode == SUSTAIN ? 6 : 3]);
        else if (c.type == START_J && due[JPEG] == UINT32_MAX) {
            if (!disjoint(&s->q, &c)) {
                result[0] = OVERLAP;
                return;
            }
            due[JPEG] = after(now, inputs[c.gen ? 5 : 4]);
        } else if (c.type == START_SD && due[SD] == UINT32_MAX &&
                 c.n == inputs[16+c.gen])
            due[SD] = after(now, inputs[128+c.gen]);
        else break;
    }
    result[0] = BAD_COMMAND;
}

void replay(void) {
    static Control s;
    u32 due[EVENT_COUNT], now = 0, reason = 0, last_edge = 0, last_close = 0;
    u32 ready = 0, foreground = 0, sd_before_ack = 0, peak_age = 0;
    /* Avoid requiring a C runtime in the emulator. */
    for (u32 i = 0; i < sizeof(s); ++i) ((volatile unsigned char *)&s)[i] = 0;
    for (u32 i = 0; i < 32; ++i) ((volatile u32 *)result)[i] = 0;
    if (!valid_input() || !jq_init(&s.q, 0xd4e00000u, 0)) {
        result[0] = BAD_ARGUMENT;
        return;
    }
    s.serial_tail = inputs[10];
    for (u32 k = 0; k < EVENT_COUNT; ++k) due[k] = UINT32_MAX;
    due[EDGE] = 0;
    due[TEMPLATE] = inputs[2];

    while (!result[0] && !s.error) {
        now = UINT32_MAX;
        for (u32 k = 0; k < EVENT_COUNT; ++k)
            if (due[k] < now) now = due[k];
        if (now == UINT32_MAX) { result[0] = NO_EVENT; break; }

        /* At a tie retire completed jobs before checking the next launch.
         * MIPU service includes its positive retirement fence. */
        if (now == due[SD]) {
            due[SD] = UINT32_MAX;
            complete(&s, FILE_CLOSED, s.w, inputs[16+s.w], inputs[9] != s.w + 1u);
            if (s.error) break;  /* Failed ticket remains owned. */
            last_close = now;
        }
        if (now == due[JPEG]) {
            due[JPEG] = UINT32_MAX;
            complete(&s, J_DONE, s.j, inputs[16+s.j], 1);
            if (s.error) break;
        }
        if (now == due[MIPU]) {
            due[MIPU] = UINT32_MAX;
            u32 gen = s.m;
            complete(&s, M_DONE, gen, 0, 1);
            complete(&s, M_RETIRED, gen, 0, 1);
            if (s.error) break;
            if (s.mode != SUSTAIN) {
                ++foreground;
                peak_age = larger(peak_age, now - edge_us(gen));
            }
        }
        if (now == due[TEMPLATE]) {
            due[TEMPLATE] = UINT32_MAX;
            s.template_ready = 1;
        }
        if (now == due[EDGE]) {
            due[EDGE] = UINT32_MAX;
            last_edge = now;
            /* A new edge confirms its predecessor. Only the final frame
             * gets a separate DMA completion in finish_native(). */
            ready = s.a;
            if (!admit(&s, phase(s.a), 1, 1)) {
                if (!s.error) result[0] = BAD_COMMAND;
                break;
            }
            /* burst_stream checks pressure BEFORE launching the next RAW.
             * A full FIFO or RAW ring ends capture, not the drain. */
            if (s.a == inputs[0]) reason = FULL;
            else if (s.q.used >= OUT_BYTES - 2u * OUT_WINDOW) reason = FIFO_PRESSURE;
            else if (s.a - s.r >= RAW_LIMIT) reason = RAW_PRESSURE;
            if (reason) {
                s.stop = reason == FULL ? 1u : E_PRESSURE;
                plan_handoff(&s);
                due[LAST_DMA] = after(now, inputs[8]);
            } else due[EDGE] = edge_us(s.a);
        }
        if (now == due[LAST_DMA]) {
            due[LAST_DMA] = UINT32_MAX;
            result[24] = s.j;
            result[25] = s.w;
            ready = s.a;
        }
        if (s.template_ready)
            while (s.visible < ready && !s.error)
                complete(&s, READY, s.visible, 0, 1);
        if (now == due[ACK]) {
            due[ACK] = UINT32_MAX;
            s.mode = SUSTAIN;
            result[20] = now;
        }
        dispatch(&s, due, now);
        if (s.mode == BARRIER && s.visible == s.a && !s.active && s.j == s.m) {
            if (s.m != s.r || s.q.pending || s.q.put != s.j || s.q.pop != s.w) {
                result[0] = BAD_DRAIN;
                break;
            }
            s.mode = WAIT_ACK;
            sd_before_ack = s.w;
            due[ACK] = after(now, inputs[7]);
        }
        if (s.mode == SUSTAIN && s.w == s.a) {
            if (s.r != s.a || s.j != s.a || s.m != s.a || s.q.used ||
                s.active || s.q.pending || s.q.put != s.j || s.q.pop != s.w)
                result[0] = BAD_DRAIN;
            break;
        }
    }

    /* result[0] is the model status. Controller errors stay separate. */
    result[1] = s.error;
    result[2] = s.error || result[0] ? FAILED : reason;
    result[3] = s.a;
    result[4] = s.visible;
    result[5] = s.m;
    result[6] = s.r;
    result[7] = s.j;
    result[8] = s.w;
    result[9] = s.maxraw;
    result[10] = s.maxyc;
    result[11] = s.maxjpeg;
    result[12] = s.q.high;
    result[13] = s.q.used;
    result[14] = s.q.switches;
    result[15] = last_edge;
    result[16] = last_close;
    result[17] = foreground;
    result[18] = sd_before_ack;
    result[19] = s.m - foreground;
    result[21] = last_close > last_edge ? last_close - last_edge : 0;
    result[22] = peak_age;
    result[23] = s.active;
}
