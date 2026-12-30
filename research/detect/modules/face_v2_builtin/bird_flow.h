/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * All coordinates here are in the 320x224 detector crop. Only the worker writes
 * history. The mailbox latches a coherent AF sample before setting busy. */
#include "flow_weights.h"
#ifndef FLOW_HOST
static uint32_t flow_af(const struct seen *f)
{
    /* Same AF window and phase-cell fit as modules/af_tracker. A stale
     * window at idle must not turn into a user-selected focus point. */
    const volatile int16_t *win = (const volatile int16_t *)0xC21A243Eu;
    const volatile uint8_t *display = (const volatile uint8_t *)0xC237C7B4u;
    if (display[0x44] != 6) return 0;
    int x = win[0], y = win[1];
    if (*(const volatile uint16_t *)0xC23A9CB4u != 0x202u &&
        (!*(const volatile uint8_t *)0xC237F680u || display[0x50] != 2)) return 0;
    if (x < 0 || x > 24 || y < 0 || y > 10 || x != win[0] || y != win[1]) return 0;
    int px = ((190*x+510)*(int)f->w+2784)/5568;
    int py = ((284*y+450)*(int)f->h+1856)/3712+(256-(int)f->h)/2-16;
    if (px < 0 || px >= 320 || py < 0 || py >= 224) return 0;
    return 0x80000000u | ((uint32_t)py << 16) | (uint32_t)px;
}

#ifndef BIRD_HYBRID
static void flow_capture(const struct seen *f)
{
    struct flow_state *q = &B->flow;
    q->epoch = B->generation;
#ifdef BIRD_INJECT
    /* A test vector may carry AF and sequence controls in unused top padding.
     * Independent stills never inherit a hint from the preceding photograph. */
    const volatile uint32_t *tag = (const volatile uint32_t *)f->base;
    q->af = 0;
    q->input = 0;
    if (tag[0] == 0x31464142u && tag[1] == ~tag[0]) {
        q->input = tag[2];
        uint32_t hint = tag[3];
        if (hint == 0xffffffffu) q->af = flow_af(f);
        else if ((hint & 65535u) < 320 && (hint >> 16) < 224)
            q->af = hint | 0x80000000u;
    }
#else
    uint32_t stamp = (uint32_t)time_us();
    q->input = B->profile == 2u && q->stamp && stamp-q->stamp < 400000u ? 1u : 0u;
    q->stamp = stamp;
    q->af = B->profile == 4u ? 0u : flow_af(f);
#endif
}
#endif
#endif

static int flow_distance(int x, int y)
{
    int dx = x-(int)(B->flow.af&65535u), dy = y-(int)((B->flow.af>>16)&32767u);
    return dx*dx+dy*dy;
}
static int flow_near(int x, int y)
{
    return B->flow.af ? b_max(0,48-flow_distance(x,y)/32) : 0;
}
static int flow_past(int x,int y)
{
    struct flow_point *p = &B->flow.prev;
    int dx = x-p->x, dy = y-p->y;
    return p->valid ? b_max(0,32-(dx*dx+dy*dy)/12) : 0;
}
static int flow_priority(int x,int y,int center)
{
    int n = flow_near(x,y), p = flow_past(x,y);
    return (B->flow.af ? 2*n : center) + p;
}
static void flow_begin(void)
{
    struct flow_state *q = &B->flow;
    int change = 0;
    for (int i = 0; i < 24; ++i) {
        int v = b_then_px(B->then,(i%6)*52+30,(i/6)*54+28);
        change += b_max(v-q->scene[i],q->scene[i]-v);
        q->scene[i] = v;
    }
    int reset = !q->input || q->previous_epoch != q->epoch || change > 24*34;
#ifdef BIRD_INJECT
    if (q->seq != q->input) reset = 1;
#endif
    if (q->af && q->old_af && flow_distance(q->old_af&65535u,(q->old_af>>16)&32767u)>40*40)
        reset = 1;
    q->previous_epoch = q->epoch;
    q->old_af = q->af;
    q->seq = q->input;
    if (reset) q->prev.valid = 0;
    q->next.valid = q->next.eye = 0;
    q->trace[0] = q->af;
    q->trace[1] = q->prev.valid;
    q->trace[2] = 0;
    q->trace[3] = reset;
}

static int flow_score(int x, int y, int s, int z, int v, int w, int g, int peak, int near, int past)
{
    struct flow_state *q = &B->flow;
    q->next.x = x; q->next.y = y; q->next.gate = g;
    q->next.valid = s >= 113 && g >= 116 && w >= 105;
    int last = past ? b_clamp(q->prev.gate-116,0,60) : 0;
    int a = FLOW_BIAS + s*flow_w[0]+z*flow_w[1]+v*flow_w[2]+w*flow_w[3]+g*flow_w[4]
            +peak*flow_w[5]+near*flow_w[6]+past*flow_w[7]+last*flow_w[8];
    /* A static texture can repeat indefinitely. History alone may stabilize
     * an existing box, but must not authorize a weak new proposal. */
    if (!w || near < 34 || (g < 120 && past < 18)) return 0;
    int bonus = b_clamp((a>>8)+near+past,0,96);
    q->trace[2] = bonus;
    return bonus;
}

static void flow_finish(struct bird_out *o)
{
    struct flow_state *q = &B->flow;
    if (o->n && o->det[0].size <= 640) {
        struct bird_det *d = &o->det[0];
        struct flow_point *p = &q->next;
        p->x = (d->cx+8)/16-(int)BX; p->y = (d->cy+8)/16-(int)BY;
        p->valid = 1; p->gate = d->is_bird; p->eye = d->eye_ok;
        if (p->eye && q->prev.eye && flow_past(p->x,p->y)>=20) {
            int dx = q->prev.ex+16*(p->x-q->prev.x)-d->ex;
            int dy = q->prev.ey+16*(p->y-q->prev.y)-d->ey;
            if (dx*dx+dy*dy <= 48*48) { d->ex += dx/4; d->ey += dy/4; }
        }
        p->ex = d->ex; p->ey = d->ey;
    }
    q->prev = q->next;
    o->epoch = q->epoch;
    for (int i=0; i<4; ++i) o->trace[i]=q->trace[i];
}
