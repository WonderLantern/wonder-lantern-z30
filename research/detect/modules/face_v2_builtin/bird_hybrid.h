/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Optional single-subject Flow worker. Coordinates in detections are Q4,
 * patch offsets are integer pixels relative to the 320x224 crop. */
#if !defined(BIRD_FLOW) || !defined(BIRD_WIDE) || !defined(BIRD_320)
#error "Hybrid tracking requires the full 320 Flow model"
#endif
#include "tracking_weights.h"
#ifdef BIRD_PAIR
#include "bird_pair.h"
#endif

#ifndef FLOW_HOST
static int hybrid_valid(const struct qnn_model *m, uint32_t bytes, uint32_t arena,
                        uint32_t ops, uint32_t input, uint32_t output)
{
    return m->magic == QNN_MAGIC && m->bytes == bytes && m->nops == ops &&
        m->arena <= arena && m->arena >= input && m->input <= m->arena-input &&
        m->out_len[0] == output && m->arena >= output && m->out[0] <= m->arena-output;
}
#endif

static int hybrid_large(const struct bird_det *d)
{
    return d->size > 40*16;
}

static int hybrid_inside(int x, int y, int border)
{
    return x >= border && x < (int)BW-border && y >= border && y < (int)BH-border;
}

static int hybrid_single(const struct bird_out *o)
{
    if (!o->n || o->n > 2) return 0;
    const struct bird_det *d = &o->det[0];
    if (!d->eye_ok) return 0;
    if (hybrid_large(d)) {
        if (d->score < 144 || d->size > 136*16) return 0;
        /* Check both full observations. An eye near the boundary can
         * match a clipped patch even if the original reference was safe. */
        if (!hybrid_inside(((d->ex+8)>>4)-(int)BX, ((d->ey+8)>>4)-(int)BY, 32)) return 0;
        if (o->n == 2) {
            const struct bird_det *other = &o->det[1];
            int x = d->ex-other->ex, y = d->ey-other->ey;
            return other->eye_ok && d->is_bird >= 180 && x*x+y*y <= d->size*d->size/64;
        }
        int x = d->ex-d->cx, y = d->ey-d->cy;
        return d->is_bird >= 174 && 4*(x*x+y*y) < d->size*d->size;
    }
    if (o->n == 2) {
        /* A head and a body proposal may share one eye. Two distinct
         * pupils, a large subject or competing scales still cancel tracking. */
        const struct bird_det *a = &o->det[0], *b = &o->det[1];
        int dx = a->cx-b->cx, dy = a->cy-b->cy, ex = a->ex-b->ex, ey = a->ey-b->ey;
        int small = b_min(a->size,b->size), big = b_max(a->size,b->size);
        if (!b->eye_ok || a->score < 128 || a->is_bird < 140 || big > 32*16 ||
            3*big > 4*small || ex*ex+ey*ey > 32*32 || 4*(dx*dx+dy*dy) > small*small) return 0;
    }
    /* The decoder clamps smaller estimates to 16px. At that floor a
     * one-pixel error can already exceed the eye localization budget. */
    return d->size > 16*16;
}

static int hybrid_anchor(struct hybrid_state *h, const struct bird_out *o)
{
    if (!hybrid_single(o)) return 0;
    const struct bird_det *d = &o->det[0];
    int large = hybrid_large(d);
    h->x = (((large ? d->ex : d->cx)+8)>>4) - (int)BX;
    h->y = (((large ? d->ey : d->cy)+8)>>4) - (int)BY;
    /* The small verifier needs a 32px crop, with two pixels of slack. */
    if (!large && !hybrid_inside(h->x,h->y,18)) return 0;
    int hi = 0, lo = 255;
    for (int i=0; i<144; ++i) {
        int v = b_then_px(B->then, h->x+(i%12)*2-12, h->y+(i/12)*2-12);
        h->patch[i] = v;
        hi = b_max(hi,v);
        lo = b_min(lo,v);
    }
    h->ref = *d;
    h->from_extra = h->extra;
    if (large && o->n == 2) {
        h->ref.ex = (h->ref.ex+o->det[1].ex)/2;
        h->ref.ey = (h->ref.ey+o->det[1].ey)/2;
    }
    h->dx = h->dy = 0;
    return hi-lo >= 36;
}

enum hybrid_agreement { DISAGREE, SAME_BOX, SAME_EYE };

static enum hybrid_agreement hybrid_agree(const struct bird_det *a, const struct bird_out *o)
{
    if (!hybrid_single(o)) return DISAGREE;
    const struct bird_det *b = &o->det[0];
    int dx = a->cx-b->cx, dy = a->cy-b->cy;
    int ex = a->ex-b->ex, ey = a->ey-b->ey;
    if (hybrid_large(a) && hybrid_large(b)) {
        int u = b_min(a->size,b->size);
        return ex*ex+ey*ey <= u*u/100 && dx*dx+dy*dy <= u*u/16 ? SAME_BOX : DISAGREE;
    }
    if (ex*ex+ey*ey > 32*32) return DISAGREE;
    int dist = dx*dx+dy*dy;
    if (dist <= 96*96) return SAME_BOX;
    /* At small scales the grid can move a full cell between frames.
     * Only accept the offset with two strong eyes within 1.5 pixels. */
    if (ex*ex+ey*ey <= 24*24 && dist <= 160*160 && a->is_bird >= 145 &&
        b->is_bird >= 170 && b_max(a->size,b->size) <= 32*16) return SAME_BOX;
    /* A body proposal and a head proposal can locate the same eye. Keep
     * the old patch only for strong, similarly sized single detections. */
    int size = b_min(a->size,b->size), big = b_max(a->size,b->size);
    int strong = a->is_bird >= 140 && b->is_bird >= 160 && big*8 <= 9*size;
    int repeated = a->score >= 128 && b->score >= 128 && a->is_bird >= 134 && big*4 <= 5*size;
    if ((strong || repeated) && size <= 32*16 && 4*dist <= size*size) return SAME_EYE;
    return DISAGREE;
}

/* Register against a full-search reference, never a chain of predicted crops.
 * A patch match alone cannot confirm presence or produce a detection. */
enum hybrid_match { NO_MATCH, REGISTERED, NEEDS_CONFIRMATION };

/* Temporary deinterleaving of even and odd columns for the ARM byte SAD.
 * Each candidate uses twelve samples every other row. A second search
 * can use 2*42+23 = 107 rows. The eye network reuses this storage. */
static void hybrid_window_at(int cx, int cy, int radius, int pitch)
{
    int x0 = cx-radius-12, y0 = cy-radius-12;
    int side = 2*radius+23;
    uint16_t columns[107];
    for (int x=0; x<side; ++x) columns[x] = b_tile_x(x0+x);
    for (int y=0; y<side; ++y) {
        uint8_t *row = B->eye_arena+y*pitch;
        const uint8_t *src = B->then+b_tile_y(y0+y);
        for (int x=0; x<side; ++x)
            row[(x&1)*(pitch/2)+(x>>1)] = src[columns[x]];
    }
}

/* The body centre is a poor reference for a moving head. On a previously
 * confirmed large head, centre a new 32x32 verifier on the translated eye.
 * Its heatmap validates the displacement. Only a nearby pupil can refine it. */
static enum hybrid_match hybrid_eye(struct hybrid_state *h, struct bird_det *out, int dx, int dy)
{
    int ex = h->ref.ex+16*dx, ey = h->ref.ey+16*dy;
    const struct qnn_model *m = (const struct qnn_model *)tracking_net;
    int span = h->ref.size*13/10;
    int32_t px = ex-16*(int)BX, py = ey-16*(int)BY;
    b_scale_from_then(B->then,px,py,span,B->eye_arena+m->input,32);
    qnn_run(m,B->eye_arena,0,m->nops);
    const uint8_t *v = B->eye_arena+m->out[0];
    int gate = 0, pos = 0;
    for (int j=0; j<16; ++j) {
        gate += v[4*j+3];
        if (v[4*j] > v[4*pos]) pos = j;
    }
    gate = (gate+8)/16;
    int ux = (v[4*pos+1]*4-510+(pos%4*2-3)*255)*span/2040;
    int uy = (v[4*pos+2]*4-510+(pos/4*2-3)*255)*span/2040;
    int limit = h->locked ? span/5 : span/6;
    if (gate < (h->locked ? 132 : 140) || v[4*pos] < 105 || ux*ux+uy*uy > limit*limit)
        return NO_MATCH;
    uint32_t peak = pupil_refine_span(&px,&py,span/2);
    px += 16*(int)BX;
    py += 16*(int)BY;
    if (peak >= 96 && (px-ex)*(px-ex)+(py-ey)*(py-ey) <= span*span/100) {
        ex += (px-ex)/2;
        ey += (py-ey)/2;
    }
    *out = h->ref;
    out->cx += 16*dx;
    out->cy += 16*dy;
    out->ex = ex;
    out->ey = ey;
    out->is_bird = gate;
    h->dx = dx;
    h->dy = dy;
    return REGISTERED;
}

/* If the usual pair fails on a registered small target, check the body
 * and pupil at different scales. Before lock this may only request another
 * full detection. Never use this path to infer motion from a missing bird. */
static enum hybrid_match hybrid_recheck(struct hybrid_state *h, struct bird_det *out, int dx, int dy)
{
    int mx = h->ref.ex+16*dx, my = h->ref.ey+16*dy;
    int cx = ((h->ref.cx+8)>>4)-(int)BX+dx, cy = ((h->ref.cy+8)>>4)-(int)BY+dy;
    if (h->ref.size > 32*16 || h->ref.is_bird < (h->locked ? 145 : 160) || h->af ||
        cx < 18 || cy < 18 || cx >= 302 || cy >= 206) return NO_MATCH;
    struct tiny_peak a = tiny_point(cx,cy,0);
    if (a.gate < 172 || a.peak < 105) return NO_MATCH;
    struct tiny_peak b = tiny_point((a.x+8)>>4,(a.y+8)>>4,1);
    int x = b.x-a.x, y = b.y-a.y;
    if (b.gate < 154 || b.peak < 95 || x*x+y*y > 48*48) return NO_MATCH;
    x = a.x+3*x/4+16*(int)BX-mx;
    y = a.y+3*y/4+16*(int)BY-my;
    if (x*x+y*y > 32*32) return NO_MATCH;
    *out = h->ref;
    out->cx += 16*dx;
    out->cy += 16*dy;
    out->ex = mx+x/2;
    out->ey = my+y/2;
    out->is_bird = a.gate;
    h->dx = dx;
    h->dy = dy;
    return h->locked ? REGISTERED : NEEDS_CONFIRMATION;
}

static enum hybrid_match hybrid_local(struct hybrid_state *h, struct bird_det *out, int radius)
{
    int large = hybrid_large(&h->ref);
    int limit = large ? (h->locked ? 2450 : 1900) : (h->locked ? 1800 : 1440);
    if (!large && h->ref.is_bird >= 160) limit = limit*6/5;
    /* Zoom changes the aligned patch. A noisier match on an established
     * track must still pass the large-eye or the two-scale small-eye test. */
    int normal_limit = limit;
    if (h->locked && h->ref.is_bird >= 156) limit = limit*7/5;
    int cost, dx = 0, dy = 0, step, pitch, photo;
    for (int pass=0;; ++pass) {
        int inner = pass ? b_max(radius,13) : 0;
        if (pass) radius = radius == 18 ? 42 : 24;
        pitch = pass ? 128 : 64;
        hybrid_window_at(h->x+h->dx,h->y+h->dy,radius,pitch);
        cost = limit+1;
        /* Bound the exact search using the last registered displacement.
         * Add one so an equally good earlier cell still wins in raster
         * order. Only zero SAD at zero distance is a unique optimum. */
        if (!pass) {
            const uint8_t *p = B->eye_arena+radius*pitch+(radius&1)*(pitch/2)+(radius>>1);
            int sad = 0;
            for (int j=0; j<12 && sad<cost; ++j) {
                for (int i=0; i<12; i+=4) {
                    uint32_t a,b;
                    __builtin_memcpy(&a,p+2*pitch*j+i,4);
                    __builtin_memcpy(&b,h->patch+12*j+i,4);
                    sad = __usada8(a,b,sad);
                }
            }
            if (!sad) {
                cost = step = photo = 0;
                break;
            }
            if (sad < cost) cost = sad+1;
        }
        for (int y=-radius; y<=radius; ++y) for (int x=-radius; x<=radius; ++x) {
            int d2 = x*x+y*y;
            if (pass && (d2 < inner*inner || d2 >= radius*radius)) continue;
            int dist = pass ? d2/2 : (radius > 12 ? d2 : 2*d2);
            if (dist >= cost) continue;
            int u = x+radius;
            const uint8_t *p = B->eye_arena+(y+radius)*pitch+(u&1)*(pitch/2)+(u>>1);
            for (int j=0; j<12 && dist<cost; ++j) {
                for (int i=0; i<12; i+=4) {
                    uint32_t a,b;
                    __builtin_memcpy(&a,p+2*pitch*j+i,4);
                    __builtin_memcpy(&b,h->patch+12*j+i,4);
                    dist = __usada8(a,b,dist);
                }
            }
            if (dist < cost) { cost = dist; dx = x; dy = y; }
        }
        step = dx*dx+dy*dy;
        if (cost <= limit && step < radius*radius) {
            photo = cost - (pass ? step/2 : (radius > 12 ? step : 2*step));
            break;
        }
        if (pass || h->af || (!h->locked && h->ref.is_bird < 145)) return NO_MATCH;
    }
    /* On nearly identical registered small patches, the current pair and
     * pupil already suffice. Exclude motion from the photometric error. */
    h->refine_local = large || photo > 125;
    int moving = step >= 9;
    int changed = 0;
    /* A fast pan alone is not evidence of a head turn. Compare aligned
     * samples before the eye network reuses the registration scratch. */
    if (h->locked && !large && moving) {
        int u = radius+dx;
        const uint8_t *p = B->eye_arena+(radius+dy)*pitch+(u&1)*(pitch/2)+(u>>1);
        for (int y=0; y<12 && changed<4; ++y) for (int x=0; x<12; ++x) {
            int d = p[y*2*pitch+x]-h->patch[y*12+x];
            changed += d >= 24 || d <= -24;
        }
    }
    dx += h->dx;
    dy += h->dy;
    int cx = h->x+dx, cy = h->y+dy, gate, pos;
    if (cx < 16 || cx >= 304 || cy < 16 || cy >= 208) return 0;
    if (h->previous_af) {
        int ax = cx-(int)(h->previous_af&65535u);
        int ay = cy-(int)((h->previous_af>>16)&32767u);
        if (ax*ax+ay*ay > 48*48) return 0;
    }
    if (large) return hybrid_eye(h,out,dx,dy);
    if (cost > normal_limit) return hybrid_recheck(h,out,dx,dy);
    const uint8_t *p = pair_check(cx,cy,&gate,&pos);
    /* Require stronger evidence to start a track than to maintain it. */
    int peak = p[pos*4];
    if (gate < 130 || peak < 102) return hybrid_recheck(h,out,dx,dy);
    int32_t ex = cx*16+(p[pos*4+1]*4-510+(pos%4*2-3)*255)*512/2040;
    int32_t ey = cy*16+(p[pos*4+2]*4-510+(pos/4*2-3)*255)*512/2040;
    pupil_refine_using(&ex,&ey,128,(const struct qnn_model *)smallpupil_data);
    ex += (int)BX*16;
    ey += (int)BY*16;
    int mx = h->ref.ex+16*dx, my = h->ref.ey+16*dy;
    int error = (ex-mx)*(ex-mx)+(ey-my)*(ey-my);
    if (error > 64*64) return hybrid_recheck(h,out,dx,dy);
    /* Ordinary acquisition needs one-pixel agreement. During a fast turn
     * allow a strong pair to request a second full detection, never to
     * publish a local result or bridge a missing detection on its own. */
    enum hybrid_match match = REGISTERED;
    if (!h->locked) {
        int tiny = h->ref.size < 24*16 && h->ref.score >= 128 && peak >= 120;
        if (error > 16*16 || (!tiny && (peak < 138 || gate < 135))) {
            int aligned = gate >= 135 && peak >= 120 && h->ref.is_bird >= 145 &&
                          h->ref.size <= 32*16 && error <= 16*16;
            if (!moving) return NO_MATCH;
            if (gate < 150 && !aligned) return hybrid_recheck(h,out,dx,dy);
            match = NEEDS_CONFIRMATION;
        }
    }
    *out = h->ref;
    out->cx += 16*dx;
    out->cy += 16*dy;
    /* Keep the original confirmation tolerance. Once locked, trust the
     * current pupil more during motion than during a stationary hold. */
    int divisor = changed >= 4 ? 2 : 4;
    if (changed >= 4 && step >= 16) h->rapid = 1;
    out->ex = mx+(ex-mx)/divisor;
    out->ey = my+(ey-my)/divisor;
    out->is_bird = gate;
    h->dx = dx;
    h->dy = dy;
    return match;
}

static void hybrid_buffers(struct hybrid_state *h)
{
    h->pixels = h->images[0];
    h->snapshot = h->images[1];
}

/* Both buffers are owned by the worker until it releases BIRD_READING.
 * Keep the current image and hand the previous snapshot to the producer.
 * B->then still points at the current image throughout refinement. */
static void hybrid_snapshot(struct hybrid_state *h)
{
    uint32_t *prev = h->snapshot;
    h->snapshot = h->pixels;
    h->pixels = prev;
}

#include "bird_screen.h"

enum hybrid_result { HYBRID_FULL, HYBRID_LOCAL, HYBRID_SCREEN };

#ifdef BIRD_REUSE
#include "bird_reuse.h"
#ifdef BIRD_ALIGN
#include "bird_align.h"
#endif
#ifdef BIRD_DELTA
#include "bird_delta.h"
#endif
#endif

/* After a verified small eye disappears, a weak, distant, much larger
 * region is poor evidence of a new subject. Never publish the old box
 * instead. A strong replacement, an AF hint or a timeout ends the guard. */
static void hybrid_switch(struct hybrid_state *h, struct bird_out *o)
{
    if (h->mode != 2u || h->af || !o->n) return;
    if (o->n > 1) {
        h->recent = 0;
        return;
    }
    const struct bird_det *d = &o->det[0];
    if (d->eye_ok && d->size <= 32*16 && d->is_bird >= 155) {
        h->recent = h->seq;
        h->recent_x = d->cx;
        h->recent_y = d->cy;
        h->recent_size = d->size;
    } else if (h->recent && d->size >= 3*h->recent_size && d->is_bird < 145) {
        int x = d->cx-h->recent_x, y = d->cy-h->recent_y;
        if (x*x+y*y > 64*64*256) {
            o->n = 0;
            B->flow.prev.valid = 0;
        }
    } else if (d->is_bird >= 155) h->recent = 0;
}

static void hybrid_flow(uint32_t seen, uint32_t stamp, uint32_t epoch, uint32_t af, int history)
{
    B->input_seen = seen;
    B->flow.epoch = epoch;
    B->flow.input = history && B->flow.stamp && stamp-B->flow.stamp < 400000u;
    B->flow.stamp = stamp;
    B->flow.af = af;
}

/* A moving, previously detected small bird can fall between detector
 * cells. Recheck a nearby peak of THIS full scan at the registered centre.
 * Never fill an empty frame from motion alone or chain consecutive misses.
 * The fresh eye and gate come from the crop, the scale from the reference. */
static int hybrid_recover(const struct hybrid_state *h, const struct bird_det *prediction,
                          struct bird_det *out)
{
    if (h->af || h->missed || h->from_extra || h->ref.size > 32*16 ||
        h->ref.is_bird < 160 || prediction->is_bird < 145 || h->dx*h->dx+h->dy*h->dy < 9) return 0;
    int x = ((prediction->cx+8)>>4)-(int)BX, y = ((prediction->cy+8)>>4)-(int)BY;
    for (int j=0; j<2; ++j) {
        struct bird_site site = h->site[j];
        int dx = x-site.x, dy = y-site.y;
        if (site.heat < 116 || dx*dx+dy*dy > 100) continue;
        site.x = x;
        site.y = y;
        struct bird_det d;
        if (!tiny_option(&d,&site,j) || d.is_bird < 165) continue;
        dx = d.ex-prediction->ex;
        dy = d.ey-prediction->ey;
        if (dx*dx+dy*dy > 32*32) continue;
        d.cx = prediction->cx;
        d.cy = prediction->cy;
        d.size = prediction->size;
        *out = d;
        return 1;
    }
    return 0;
}

static enum hybrid_result hybrid_detect(struct bird_out *o)
{
    struct hybrid_state *h = &B->hybrid;
    o->from = 0;
    h->aligned=h->pan_x=h->pan_y=h->approximate=0;
    B->then = (const uint8_t *)h->pixels;
    int continuous = h->mode == 2u && h->previous_epoch == h->epoch &&
        h->seq-h->previous <= 3u && h->stamp-h->previous_stamp < 120000u &&
        h->af == h->previous_af;
    int gap = h->seq-h->previous > 1u;
#ifdef BIRD_REUSE
#ifdef BIRD_PAIR
    if (!continuous || gap || h->af || h->seq==h->previous) h->pair_side=0;
#endif
    h->last_eye.gap = gap;
    if (!continuous || h->seq-h->previous > 2u || h->af || h->seq == h->previous)
        h->last_eye.valid = 0;
    if (!continuous || gap || h->af || h->seq == h->previous) {
        h->feature_age = h->feature_ready = 0;
    }
#endif
#if defined(BIRD_GLIDE) && defined(BIRD_PREDICT)
    if (!continuous || gap || h->af || h->seq==h->previous) h->relay.valid=0;
#endif
#ifdef BIRD_PEAK_STEM
    if (!continuous || gap || h->af || h->seq==h->previous) h->review_hold=0;
    else if (h->review_hold) --h->review_hold;
#endif
    if (!continuous) h->armed = 0;
#ifdef BIRD_PEAK
    if (!continuous) h->last_primary = h->peak_follow = 0;
    if (!continuous || gap) h->peak_size = 0;
#endif
    if (!continuous || h->af || h->seq-h->recent > 6u) h->recent = 0;
    int radius = gap ? 18 : (hybrid_large(&h->ref) || h->locked || h->ref.is_bird >= 160 ? 13 : 8);
    h->previous = h->seq;
    h->previous_stamp = h->stamp;
    h->previous_epoch = h->epoch;
    h->previous_af = h->af;
    /* Both the image and the full-search workspace belong to exactly one
     * of the two sliced scans. A changed view cancels the empty scan and
     * performs complete inference on the incoming pixels immediately. */
    int eligible = continuous && !h->af && !h->armed && !h->recent;
#ifdef FLOW_HOST
    if (h->no_screen) eligible = 0;
#endif
    if (eligible && h->quiet == 2u && h->seq-h->scan_seen <= 16u &&
        screen_score(h) <= (h->strict_screen ? 119 : 122)) {
        if (!h->screen_part) {
            hybrid_snapshot(h);
            h->scan_seen = h->seq;
        }
        o->seen = h->seq;
        o->epoch = h->epoch;
        o->n = 0;
        return HYBRID_SCREEN;
    }
    h->screen_part = 0;
    if (!eligible) h->quiet = 0;
    struct bird_det prediction;
    int old_dx = h->dx, old_dy = h->dy;
    enum hybrid_match match = continuous && h->armed ? hybrid_local(h,&prediction,radius) : NO_MATCH;
    /* A two-cycle sampling interval can repeatedly see the same position.
     * Keep two agreeing full results for just the next registered step. */
    if (h->ready && gap && match == REGISTERED && h->dx*h->dx+h->dy*h->dy >= 9)
        h->locked = 1;
    h->ready = 0;
    if (match && h->locked) {
        o->seen = h->seq;
        o->epoch = h->epoch;
        o->n = 1;
        o->det[0] = prediction;
        int sx = h->dx-old_dx, sy = h->dy-old_dy;
        if (match == REGISTERED && !gap && !h->af &&
            (!h->missed || (h->missed == 1 && h->verified_turn)) && prediction.eye_ok &&
            prediction.is_bird >= 130 && sx*sx+sy*sy >= 13*13) {
            o->from = h->seq-1u;
            o->from_x = h->ref.cx + 16*old_dx;
            o->from_y = h->ref.cy + 16*old_dy;
        }
        if (h->recent && !hybrid_large(&prediction)) {
            h->recent = h->seq;
            h->recent_x = prediction.cx;
            h->recent_y = prediction.cy;
        }
        if (!h->part && h->missed != 1) {
            hybrid_snapshot(h);
            h->scan_seen = h->seq;
            h->scan_stamp = h->stamp;
            h->scan_dx = h->dx;
            h->scan_dy = h->dy;
            h->check = prediction;
            h->scan_jump = o->from != 0;
        }
        return HYBRID_LOCAL;
    }
    /* Discard any incomplete scan. A failed local check runs full inference
     * on this same image, without waiting for a subsequent camera cycle. */
    h->part = 0;
    h->verified_turn = 0;
    if (h->locked || (h->mode == 2u && !continuous)) h->suppress = 1;
    hybrid_flow(h->seq,h->stamp,h->epoch,h->af,continuous && !h->locked);
#ifdef BIRD_REUSE
    if (reuse_maps(h)
#ifdef BIRD_ALIGN
        /* Establish a moving lock only with fresh global features. A
         * translated key could otherwise bias the next six local steps. */
        || ((!match || (!h->missed && h->dx*h->dx+h->dy*h->dy<9)) && align_background(h))
#endif
    ) {
        ++h->feature_age;
#ifdef FLOW_HOST
        h->research[4] = 1;
#endif
    } else {
#endif
#ifdef BIRD_DELTA
    delta_prefix(h);
    qnn_run(B->model,B->arena,13,19);
#else
    qnn_input_dw3(B->model,B->arena,B->then);
    qnn_run(B->model,B->arena,1,19);
#endif
#ifdef BIRD_REUSE
    h->feature_age = 1;
#endif
    /* A full search cancels any partial scan. Retain the worker's pixels
     * for refinement, then allow one fresh input during the remaining ops.
     * Releasing at the start instead increased the age of the next result. */
    hybrid_snapshot(h);
#ifndef FLOW_HOST
    __atomic_store_n(&B->busy,BIRD_EMPTY,__ATOMIC_RELEASE);
#endif
    qnn_run(B->model,B->arena,19,34);
    bird_scores();
#ifdef BIRD_REUSE
    }
#endif
    uint32_t count = decode_birds();
#ifdef BIRD_ALIGN
    if (h->aligned) align_heads(h,count);
#endif
#ifdef FLOW_HOST
    h->candidates = count;
#endif
    refine_birds(count,o);
    /* After a dropped input, a verified supplementary eye can be shown
     * on this frame, but cannot stand in for a full observation when
     * choosing the next reference. Keep it out of association until then. */
    int recovered = match && !o->n && hybrid_recover(h,&prediction,o->det);
    if (recovered && !gap) o->n = 1;
    if (h->mode == 2u && !h->af && !h->armed && !h->recent && !o->n && screen_quiet()) {
        if (h->quiet < 2u) ++h->quiet;
        h->scan_seen = h->seq;
    } else h->quiet = 0;
    hybrid_switch(h,o);
    h->rapid = 0;
    unsigned displacement = (unsigned)(h->dx*h->dx+h->dy*h->dy);
    /* A strongly anchored crop may bridge one empty full search. Only
     * a second full detection may start the track across a gap. */
    if (match == REGISTERED && !o->n && !h->missed && (h->ref.score >= 128 || h->ref.is_bird >= 160)) {
        h->motion = displacement >= 9u;
        h->missed = 1;
        o->n = recovered;
        return HYBRID_FULL;
    }
    enum hybrid_agreement agree = match ? hybrid_agree(&prediction,o) : DISAGREE;
    /* Starting with an offset box requires two consecutive full detections.
     * Never combine that exception with a missed detection. */
    if ((agree == SAME_BOX || (agree == SAME_EYE && !h->missed && h->ref.is_bird >= 140)) &&
            (match == REGISTERED || (!h->missed && (o->det[0].is_bird >= 160 ||
             (h->ref.is_bird >= 150 && o->det[0].score >= 128 && o->det[0].is_bird >= 146)))) &&
            3*prediction.size <= 4*o->det[0].size && 3*o->det[0].size <= 4*prediction.size) {
        /* Repeated static texture alone is not sufficient for automatic
         * entry. A nearby active AF point may confirm a stationary bird. */
        h->locked = h->af || displacement >= 9u || (h->missed && h->motion);
        h->ready = !h->locked && !h->missed && agree == SAME_BOX &&
                   h->ref.score >= 128 && o->det[0].score >= 128;
        /* A large step can move the eye relative to the old crop. Rebase
         * only on independent evidence from this frame, never on prediction. */
        int sx = h->dx-old_dx, sy = h->dy-old_dy;
        if (!recovered && (match == NEEDS_CONFIRMATION || (h->locked && o->det[0].is_bird >= 160 &&
                prediction.is_bird >= 150 && sx*sx+sy*sy >= 9))) {
            h->armed = hybrid_anchor(h,o);
            if (!h->armed) h->locked = 0;
            else if (hybrid_large(&prediction)) {
                h->ref.ex = (h->ref.ex+prediction.ex)/2;
                h->ref.ey = (h->ref.ey+prediction.ey)/2;
            }
        } else if (h->locked && hybrid_large(&prediction)) {
            h->ref.ex += (o->det[0].ex-prediction.ex)/2;
            h->ref.ey += (o->det[0].ey-prediction.ey)/2;
        }
    } else {
        h->armed = h->mode == 2u && hybrid_anchor(h,o);
        h->locked = h->motion = 0;
    }
    h->missed = 0;
    if (recovered) o->n = 1;
    tiny_adjust(o);
    return HYBRID_FULL;
}

static enum hybrid_result hybrid_infer(struct bird_out *o)
{
    enum hybrid_result path = hybrid_detect(o);
#if defined(BIRD_MEMO) && defined(BIRD_DELTA)
    if (path!=HYBRID_FULL || !delta_supported(B->model) || B->model->arena<MEMO_END)
        B->hybrid.memo=0;
    else
        B->hybrid.memo|=16u;
#endif
#if !defined(FLOW_HOST) || !defined(BIRD_PREPARE_RESIDUAL)
    if (path == HYBRID_FULL || (path == HYBRID_LOCAL && B->hybrid.refine_local))
        refine_eye_output(o);
#ifdef BIRD_PEAK
    if (path != HYBRID_SCREEN) {
        int verified = peak_output(o,path == HYBRID_LOCAL);
        peak_remember(o,verified,path == HYBRID_LOCAL);
#ifdef BIRD_PEAK_STEM
        /* Keep a verified acquisition eligible for three further inputs,
         * even across a one-frame loss of the appearance descriptor. */
        if (o->n || B->hybrid.pair_side) B->hybrid.review_hold=4;
#endif
    } else {
        B->hybrid.peak_size = 0;
        B->hybrid.peak_follow = 0;
    }
#endif
    /* A supplementary proposal starts on a grid cell, which may place its
     * verified eye outside the nominal 24px box. Move only the output box
     * by the minimum needed for the eye to be in its middle half. */
    if (o->n && o->det[0].eye_ok && ((path == HYBRID_FULL && B->hybrid.extra) ||
                                    (path == HYBRID_LOCAL && B->hybrid.from_extra))) {
        struct bird_det *d = &o->det[0];
        int margin = d->size/4;
        d->cx = b_clamp(d->cx,d->ex-margin,d->ex+margin);
        d->cy = b_clamp(d->cy,d->ey-margin,d->ey+margin);
    }
#endif
#ifdef BIRD_REUSE
    /* A sliced presence or tracking refresh will overwrite the arena.
     * Non-identical inputs require two independent eye observations. */
    if (path != HYBRID_FULL) B->hybrid.feature_age = B->hybrid.feature_ready = 0;
    else if (B->hybrid.feature_age == 1u)
        B->hybrid.feature_ready = B->hybrid.last_eye.valid && o->n == 1 && o->det[0].eye_ok &&
            B->hybrid.peak_candidate && B->cand[0].hw*B->cand[0].hh >= 960*960 &&
            o->det[0].is_bird >= 155 && o->det[0].score >= 144 && o->det[0].size >= 40*16 &&
            B->hybrid.last_eye.head.score >= 140 && B->hybrid.last_eye.head.is_bird >= 150 &&
            b_alike(o->det[0].ex-B->hybrid.last_eye.head.ex,o->det[0].ey-B->hybrid.last_eye.head.ey,128,128);
#ifdef BIRD_PAIR
    /* A velocity search shares the auxiliary arena and takes priority.
     * Only an untouched rejected crop may reach the ordered verifier. */
    int previous=B->hybrid.pair_side;
    int check_pair=path==HYBRID_FULL && !o->n && !B->hybrid.last_eye.valid;
    B->hybrid.pair_side=0;
#endif
    reuse_eye(o,path);
#ifdef BIRD_PAIR
    if (check_pair) pair_rescue(o,previous);
#endif
#ifdef BIRD_DENOISE
    if (B->hybrid.approximate) B->hybrid.feature_age = B->hybrid.feature_ready = 0;
#endif
#endif
    return path;
}

/* An independent head and a moving crop can agree on an eye despite a
 * one-cell box offset. This is valid only on the registered jump which
 * started the scan. Never re-anchor on the weaker observation. */
static int hybrid_turn_agrees(const struct hybrid_state *h)
{
    if (!h->scan_jump || h->missed || h->scan.n != 1) return 0;
    const struct bird_det *a = &h->check, *b = h->scan.det;
    int size = b_min(a->size,b->size), big = b_max(a->size,b->size);
    if (!a->eye_ok || !b->eye_ok || a->is_bird < 145 || b->is_bird < 112 || b->score < 126 ||
        size <= 16*16 || big > 32*16 || 2*big > 3*size) return 0;
    int dx = a->cx-b->cx, dy = a->cy-b->cy;
    int ex = a->ex-b->ex, ey = a->ey-b->ey;
    return 4*(dx*dx+dy*dy) <= size*size && ex*ex+ey*ey <= 24*24;
}

/* Run after releasing the mailbox. Never read pixels, stamp, seq, mode,
 * epoch or AF from the mailbox while a new submission may be in flight.
 * Local refinement has already released the shared eye arena. */
static void hybrid_refresh(void)
{
    static const uint8_t end[] = {1,4,11,19,30,34};
    struct hybrid_state *h = &B->hybrid;
    if (h->missed == 1) {
        /* Shift the next scan by one input so periodic motion cannot
         * sample the same detector stride on every six-frame refresh. */
        h->missed = 2;
        h->verified_turn = 0;
        return;
    }
    if (!h->part) qnn_input_dw3(B->model,B->arena,(const uint8_t *)h->snapshot);
    if (h->part < 5) {
        qnn_run(B->model,B->arena,end[h->part],end[h->part+1]);
        if (h->part == 4) bird_scores();
        ++h->part;
        return;
    }
    B->then = (const uint8_t *)h->snapshot;
    hybrid_flow(h->scan_seen,h->scan_stamp,h->previous_epoch,h->previous_af,1);
    refine_birds(decode_birds(),&h->scan);
    ++h->refreshes;
    h->part = 0;
    /* A single empty background result may be a stride-dependent miss.
     * Every intervening input must still pass the local neural checks.
     * A competing subject, a failed current crop, or a second miss revokes it. */
    enum hybrid_agreement agree = hybrid_agree(&h->check,&h->scan);
    /* A shifted box may postpone one refresh, never re-anchor the patch. */
    h->verified_turn = agree == DISAGREE && hybrid_turn_agrees(h);
    if ((!h->scan.n || agree == SAME_EYE || h->verified_turn) && !h->missed) {
        h->missed = 1;
        return;
    }
    h->missed = 0;
    int dx = h->dx-h->scan_dx, dy = h->dy-h->scan_dy;
    h->locked = agree == SAME_BOX && hybrid_anchor(h,&h->scan);
    if (h->locked && (h->rapid || hybrid_large(&h->ref))) {
        h->ref.ex = (h->ref.ex+h->check.ex)/2;
        h->ref.ey = (h->ref.ey+h->check.ey)/2;
    }
    h->armed = h->locked;
    if (!h->locked) {
        h->suppress = 1;
        h->motion = 0;
    }
    h->rapid = 0;
    h->dx = dx;
    h->dy = dy;
    /* The scan is for validation only. It can never overwrite a newer output. */
}
