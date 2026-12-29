/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Extra evidence for weak, small proposals. Each head reuses the same
 * auxiliary arena. Only scalar predictions survive the next QNN call. */
#include "tiny_weights.h"
#include "correct_weights.h"
#include "confirm_weights.h"
#include "frontal_weights.h"
#if !defined(FLOW_HOST) || !defined(BIRD_PREPARE_RESIDUAL)
#include "subpixel_weights.h"
#endif

struct tiny_peak { int x, y, gate, peak; };

static int tiny_enabled(void)
{
#ifdef FLOW_HOST
    if (B->hybrid.baseline) return 0;
#endif
    return B->hybrid.mode == 2u;
}

/* The 48px head locates a likely eye in a native-resolution crop. The
 * 24px head checks that point independently and penalises distant peaks.
 * The two 6x6 heatmaps have strides of 8 and 4 pixels, respectively. */
static struct tiny_peak tiny_point(int x, int y, int pupil)
{
    const struct qnn_model *m = (const struct qnn_model *)(pupil ? correct_net : tiny_net);
    int half = pupil ? 12 : 24;
    uint8_t *p = B->eye_arena + m->input;
    for (int j=y-half; j<y+half; j+=2) for (int i=x-half; i<x+half; i+=2) {
        *p++ = b_then_px(B->then,i,j);
        *p++ = b_then_px(B->then,i+1,j);
        *p++ = b_then_px(B->then,i,j+1);
        *p++ = b_then_px(B->then,i+1,j+1);
    }
    qnn_run(m,B->eye_arena,0,m->nops);
    const uint8_t *h = B->eye_arena + m->out[0];
    int gate = 18, at = 0, best = -100;
    for (int i=0; i<36; ++i) {
        gate += h[i*4+3];
        int a = (i%6)*2-5, b = (i/6)*2-5;
        int s = h[4*i] - (pupil ? (a*a+b*b-2)/4 : 0);
        if (s > best) { at = i; best = s; }
    }
    int stride = pupil ? 64 : 128;
    int ex = x*16 + (h[at*4+1]*4-510+(at%6*2-5)*255)*stride/510;
    int ey = y*16 + (h[at*4+2]*4-510+(at/6*2-5)*255)*stride/510;
    return (struct tiny_peak){ex,ey,gate/36,h[4*at]};
}

/* Body and surroundings, resized with the same pixel centres as training. */
static int tiny_context(int x, int y)
{
    const struct qnn_model *m = (const struct qnn_model *)confirm_net;
    b_scale_from_then(B->then,x,y,64*16,B->eye_arena+m->input,32);
    qnn_run(m,B->eye_arena,0,m->nops);
    const uint8_t *p = B->eye_arena+m->out[0];
    int sum = 8;
    for (int i=0; i<16; ++i) sum += p[i*4+3];
    return sum/16;
}

static int tiny_option(struct bird_det *out, const struct bird_site *p, int alt)
{
    int x = p->x, y = p->y;
    if (p->heat < (alt ? 110 : 116) || x < 8 || x >= 312 || y < 8 || y >= 216) return 0;
    struct tiny_peak a = tiny_point(x,y,0);
    if (a.gate < 140 || a.peak < 90) return 0;
    int score = 2*a.gate+2*(p->heat-120)+(p->raw-110)+b_clamp(a.peak-105,-35,40);
    /* Even a perfect pupil can contribute at most 48 more points. */
    if (score < 391-48) return 0;
    struct tiny_peak b = tiny_point((a.x+8)>>4,(a.y+8)>>4,1);
    int dx = b.x-a.x, dy = b.y-a.y, err = dx*dx+dy*dy;
    score += b_clamp((b.gate-150)>>1,-36,32)+b_clamp((b.peak-100)>>1,-16,16);
    if (err > 64*64) score -= 12;
    if ((err > 80*80 && b.gate < 180) || b.gate < 133 || b.peak < 89 || score < 391) return 0;
    if (alt && (err > 48*48 || b.gate < 155 || score < 409)) return 0;
    int context = tiny_context(x*16,y*16);
    if (context < 132+alt*5 || score+context < 391+132+18) return 0;
    if (b.gate >= 138 && err <= 80*80) {
        a.x += 3*dx/4;
        a.y += 3*dy/4;
    }
    *out = (struct bird_det){
        (x+(int)BX)*16, (y+(int)BY)*16, 24*16, a.x+(int)BX*16, a.y+(int)BY*16,
        p->heat, a.gate, 1
    };
    return 1;
}

static void tiny_extend(struct bird_out *o)
{
    struct hybrid_state *h = &B->hybrid;
    if (!tiny_enabled() || h->af) return;
    if (o->n) {
        const struct bird_det *d = &o->det[0];
        if (o->n == 1 && d->size <= 24*16 && d->score < 142 && d->is_bird < 180 &&
            tiny_context(d->cx-16*(int)BX,d->cy-16*(int)BY) < 110) o->n = 0;
        return;
    }
    /* A moving anchor gets its own spatial check after full detection.
     * A second, unrelated grid peak must not displace it here. */
    if (h->armed && !h->from_extra) return;
    if (tiny_option(o->det,&h->site[0],0) || tiny_option(o->det,&h->site[1],1))
        h->extra = o->n = 1;
}

/* Refine only fresh full results, after association. A correction cannot
 * feed back into the next registration or alter a locked local track. */
static void tiny_adjust(struct bird_out *o)
{
    if (!tiny_enabled() || !o->n || B->hybrid.extra) return;
    struct bird_det *d = &o->det[0];
    if (!d->eye_ok || d->size > 40*16) return;
    int ex = d->ex-16*(int)BX, ey = d->ey-16*(int)BY;
    struct tiny_peak b = tiny_point((ex+8)>>4,(ey+8)>>4,1);
    int dx = b.x-ex, dy = b.y-ey, err = dx*dx+dy*dy;
    if (b.gate < 160 || b.peak < 96 || err > 48*48) return;
    if ((d->size != 24*16 || d->score < 128) && err < 24*24) return;
    d->ex += 3*dx/4;
    d->ey += 3*dy/4;
}

#ifdef BIRD_FRONTAL
/* Recover a weak body only after the normal pipeline returns empty.
 * Single-eye regression often lands between a frontal bird's pupils.
 * In addition to the two heatmaps require independent body and head
 * evidence. Never change an existing eye, a track or an AF selection. */
static void frontal_check(struct bird_out *o, const struct bird_cand *c, int gate, int guard)
{
    struct hybrid_state *h = &B->hybrid;
    if (o->n || h->af || h->locked || h->armed || h->recent || h->extra || h->site[0].heat >= 120 ||
        c->score < 120 || c->score >= BIRD_NORMAL_MIN ||
        c->hs < 40*16 || c->hs > 136*16 || c->hw*c->hh <= 320*320 ||
        c->hvis < 135 || c->evis < 200) return;
    if (c->score >= BIRD_RESCUE_MIN && (gate < 155 || guard < 0)) return;
    if (body_score(c) < 112) return;
    int span = (int)(((uint32_t)c->hs * CTX_4096) >> 12);
#ifdef FLOW_HOST
    h->front[0] = 1;
#endif
    const struct qnn_model *m = (const struct qnn_model *)frontal_net;
    b_scale_from_then(B->then,c->hcx,c->hcy,span,B->eye_arena+m->input,48);
    qnn_run(m,B->eye_arena,0,m->nops);
    const uint8_t *head = B->eye_arena+m->out[0];
    int x[2], y[2], peak[2], sum = 36;
    for (int k=0; k<2; ++k) {
        const uint8_t *v = head+4*k;
        int j = 0;
        for (int i=0; i<36; ++i) {
            sum += v[8*i+3];
            if (v[8*i] > v[8*j]) j = i;
        }
        peak[k] = v[8*j];
        x[k] = (v[8*j+1]*4-510+(j%6*2-5)*255)*span/3060;
        y[k] = (v[8*j+2]*4-510+(j/6*2-5)*255)*span/3060;
    }
    int confidence = sum/72;
    int width = x[1]-x[0], tilt = y[1]-y[0];
#ifdef FLOW_HOST
    h->front[2] = confidence;
#endif
    if (confidence < 150 || b_min(peak[0],peak[1]) < 105 ||
        width*10 < span || width*8 > 3*span || tilt*10 < -span || tilt*10 > span) return;
    /* Below the normal crop threshold be24 has not run yet. */
    if (c->score < BIRD_RESCUE_MIN) {
        b_scale_from_then(B->then,c->hcx,c->hcy,span,B->eye_arena+B->eye->input,48);
        qnn_run(B->eye,B->eye_arena,0,B->eye->nops);
        const uint8_t *v = B->eye_arena+B->eye->out[0];
        gate = (v[14*8+6]+v[15*8+6]+v[20*8+6]+v[21*8+6]+2)/4;
        if (gate < 155 || bird_guard() < 0) return;
    }
    if (gate+confidence < 315) return;
    int cx = c->hcx+(int)BX*16, cy = c->hcy+(int)BY*16;
    /* Confirm on distinct frames as usual. Select the screen-left eye
     * consistently instead of alternating when peak strengths cross. */
    o->det[0] = (struct bird_det){cx+(x[0]+x[1])/2,cy+(y[0]+y[1])/2,c->hs,
                                  cx+x[0],cy+y[0],(c->score+confidence)/2,confidence,1};
    o->n = 1;
#ifdef FLOW_HOST
    h->front[1] = 1;
#endif
}
#endif

#if !defined(FLOW_HOST) || !defined(BIRD_PREPARE_RESIDUAL)
/* Estimate the remaining eye displacement in the current image. Average
 * the central four cells to avoid jumping by one grid step at cell edges.
 * Keep the corrected coordinates out of the tracker and its full scan. */
static void refine_eye_output(struct bird_out *o)
{
    if (!tiny_enabled() || !o->n) return;
    struct bird_det *d = &o->det[0];
    if (!d->eye_ok || d->size > 160*16) return;
    int ex = d->ex-16*(int)BX, ey = d->ey-16*(int)BY;
    int small = d->size <= 40*16;
    int span = small ? b_max(d->size*7/8,14*16) : b_min(d->size*5/4,160*16);
    const struct qnn_model *m = (const struct qnn_model *)subpixel_net;
    b_scale_from_then(B->then,ex,ey,span,B->eye_arena+m->input,32);
    qnn_run(m,B->eye_arena,0,m->nops);
    const uint8_t *v = B->eye_arena+m->out[0];
    int gate = 8, peak = 0, wx = 0, wy = 0, total = 0;
    for (int i=0; i<16; ++i) {
        gate += v[4*i+3];
        peak = b_max(peak,v[4*i]);
        if (i == 5 || i == 6 || i == 9 || i == 10) {
            int w = b_clamp(v[4*i]-80,0,80);
            w *= w;
            wx += w*(v[4*i+1]*4-510+(i%4*2-3)*255);
            wy += w*(v[4*i+2]*4-510+(i/4*2-3)*255);
            total += w;
        }
    }
    gate /= 16;
    if (!total || gate < 145 || peak < 98) return;
    int dx = (wx/total)*span/2040, dy = (wy/total)*span/2040;
    int limit = span*9/64;
    if (dx*dx+dy*dy > limit*limit) return;
    int weight = small && gate >= 185 ? 4 : 3;
    d->ex += dx*weight/4;
    d->ey += dy*weight/4;
}
#endif
