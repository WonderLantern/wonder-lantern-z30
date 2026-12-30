/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Optional two-scale head and pupil verifier. Its corrections never become
 * patch anchors or inputs to the background scan. All positions use Q4. */
#if defined(FLOW_HOST) || defined(BIRD_PEAK_HINT)
/* Scale the sampling lattice, not the input image. Both feature tensors
 * are already live at the end of the global pass. The 4x4 inner lattice
 * has stride size/4. The outer 2x2 lattice spans the head and shoulders. */
static void peak_describe(const struct qnn_model *m, const uint8_t *arena,
                          int x, int y, int size, uint8_t *out)
{
    const uint8_t *fine = arena+m->op[34].in;
    const uint8_t *coarse = arena+m->op[35].in;
    for (int j=-3; j<=3; j+=2) {
        int row = b_clamp((y+j*size/8)>>7,0,27);
        for (int i=-3; i<=3; i+=2) {
            int col = b_clamp((x+i*size/8)>>7,0,39);
            __builtin_memcpy(out,fine+(row*40+col)*20,20);
            out += 20;
        }
    }
    for (int j=-1; j<=1; j+=2) {
        int row = b_clamp((y+j*size/2)>>8,0,13);
        for (int i=-1; i<=1; i+=2) {
            int col = b_clamp((x+i*size/2)>>8,0,19);
            __builtin_memcpy(out,coarse+(row*20+col)*24,24);
            out += 24;
        }
    }
}
#endif
#ifdef BIRD_PEAK
#include "pair_weights.h"
#include "bird_verify.h"
#ifdef BIRD_PEAK_HINT
/* A skip leaves the original detection untouched. Never consult a stale
 * feature tensor during a local step or a sliced background refresh. */
static int peak_score(int x, int y, int size, const int16_t *weights,
                      const int32_t *bias, const int16_t *out, int score)
{
    uint8_t *features = B->eye_arena;
#ifdef BIRD_ALIGN
    /* Region metadata is in current pixels, the retained feature grids
     * still belong to the unshifted key. */
    x-=B->hybrid.pan_x*16;
    y-=B->hybrid.pan_y*16;
#endif
    peak_describe(B->model,B->arena,x,y,size,features);
    for (int i=0; i<16; ++i) {
        int z = bias[i];
        const int16_t *w = weights+i*416;
        for (int j=0; j<416; ++j) z += w[j]*features[j];
        if (z > 0) score += (z >> 10)*out[i];
    }
    return score;
}

static int peak_needed(int x, int y, int size)
{
    return peak_score(x,y,size,hint_w,hint_b,hint_v,HINT_BASE) >= HINT_LIMIT;
}
#endif

static int peak_route(void)
{
    const uint8_t *p = B->eye_arena+B->eye->op[B->eye->nops-1].in;
    int value = ROUTE_BIAS;
    for (int y=0; y<6; y+=2) {
        for (int x=0; x<6; x+=2) {
            const uint8_t *a = p+(6*y+x)*80;
            const int16_t *w = route_weights+((y/2)*3+x/2)*80;
            for (int k=0; k<80; ++k)
                value += (a[k]+a[k+80]+a[k+480]+a[k+560])*w[k];
        }
    }
    return value >= 18350;
}

struct peak_point { int x,y; };

static struct peak_point peak_position(const uint8_t *v, int index, int span)
{
    const uint8_t *p = v + index*8;
    int dx = (index%12*2-11)*255 + 4*p[1]-510;
    int dy = (index/12*2-11)*255 + 4*p[2]-510;
    return (struct peak_point){dx*span/6120,dy*span/6120};
}

/* Confirm the same pair after changing the sampling scale and centering
 * the tighter crop on the proposed midpoint. Both eye positions must
 * match independently. Only scalar values survive the arena reuse. */
static int peak_repeat(int x, int y, int size, struct peak_point p, struct peak_point q,
                       int rescue, int confident)
{
#ifdef BIRD_PAIR
    B->hybrid.pair_pick = -1;
#endif
    int cx = (p.x+q.x)/2, cy = (p.y+q.y)/2;
    const struct qnn_model *m = (const struct qnn_model *)peak_net;
    int span = size*9/8;
    b_scale_from_then(B->then,x+cx,y+cy,span,B->eye_arena+m->input,48);
    verify_run(m,B->eye_arena,1,0);
#ifdef FLOW_HOST
    B->hybrid.front[0] += 2;
#endif
    const uint8_t *v = B->eye_arena+m->out[0];
    int pose=72, vis=72, left=0, right=0;
    int radius = rescue ? size/16 : size/22;
    for (int i=0; i<144; ++i) {
        pose += v[i*8+7];
        vis += v[i*8+3];
        if (v[i*8] < 110) continue;
        struct peak_point a = peak_position(v,i,span);
        int dx = cx+a.x-p.x, dy = cy+a.y-p.y;
        if (dx*dx+dy*dy <= radius*radius) left = b_max(left,v[i*8]);
        dx = cx+a.x-q.x;
        dy = cy+a.y-q.y;
        if (dx*dx+dy*dy <= radius*radius) right = b_max(right,v[i*8]);
    }
    pose /= 144;
    vis /= 144;
    if (left < 116 || right < 112 || pose < 126 || vis < 138) return 0;
    if (!rescue && (pose < 140 || right < 118)) return 0;
    if (rescue && !confident && (pose < 140 || vis < 152 || left+right < 243)) return 0;
    return 1;
}

/* Follow a pupil through a change of detector. The 8x8 reference is
 * separate from the main track. A failed registration cannot yield an eye.
 * Coordinates are relative to the 320x224 input, in sixteenths. */
static int peak_register(int x, int y, int size, struct peak_point *result)
{
    const struct hybrid_state *h = &B->hybrid;
    if (!h->peak_size || 4*size < 3*h->peak_size || 3*size > 4*h->peak_size) return 0;
    int dx = x-h->peak_x, dy = y-h->peak_y;
    if (9*(dx*dx+dy*dy) > size*size) return 0;
    int u = (h->peak_ex+8)>>4, v = (h->peak_ey+8)>>4;
    int best = 641, sx = 0, sy = 0;
    for (int j=-7; j<=7; ++j) for (int i=-7; i<=7; ++i) {
        int cost = i*i+j*j;
        for (int a=0; a<8 && cost<best; ++a) {
            for (int b=0; b<8; ++b) {
                int t = b_then_px(B->then,u+i+2*b-7,v+j+2*a-7)-h->peak_patch[8*a+b];
                cost += t < 0 ? -t : t;
            }
        }
        if (cost < best) { best=cost; sx=i; sy=j; }
    }
    if (best > 640) return 0;
    result->x = h->peak_ex+16*sx-x;
    result->y = h->peak_ey+16*sy-y;
    return 1;
}

/* The previous ordinary eye can choose between two newly verified
 * pupils. Never copy its position into the dual-scale output. */
static struct peak_point peak_select(int x, int y, int size, struct peak_point a, struct peak_point b)
{
    struct peak_point p;
    if (!peak_register(x,y,size,&p)) return a;
    int dx = a.x-p.x, dy = a.y-p.y, ex = b.x-p.x, ey = b.y-p.y;
    int d2 = ex*ex+ey*ey;
    return d2 < dx*dx+dy*dy && 36*d2 <= size*size ? b : a;
}

static void peak_remember(struct bird_out *o, int verified, int local)
{
    struct hybrid_state *h = &B->hybrid;
    struct bird_det *d = o->det;
    if (!o->n || !d->eye_ok || d->size < 48*16 || d->size > 136*16 ||
        h->af || !tiny_enabled() || (local ? h->from_extra : h->extra)) {
        h->peak_size = 0;
        return;
    }
    int x = d->cx-(int)BX*16, y = d->cy-(int)BY*16;
    int dx = d->ex-d->cx, dy = d->ey-d->cy;
    struct peak_point p;
    /* A frontal head can alternate between valid ordinary detections.
     * Reject a single jump across the bill only when the previous
     * pupil still matches the current pixels on its original side. */
    int old = h->peak_ex-h->peak_x;
    int crossed = !local && h->peak_route && h->peak_size && !h->peak_age &&
        old*dx < 0 && 6*b_max(dx-old,old-dx) > d->size;
    /* Bridge at most three ordinary detections after a verified pair.
     * Require a current eye on the same head and a fresh texture match.
     * The bridged position must not update either tracking template. */
    if (!verified && (h->peak_age > 0 || crossed) && 16*(dx*dx+dy*dy) < d->size*d->size &&
        peak_register(x,y,d->size,&p) && 9*(p.x*p.x+p.y*p.y) < d->size*d->size &&
        (!crossed || (p.x*dx < 0 && 6*b_max(p.x-dx,dx-p.x) > d->size))) {
        d->ex = d->cx+p.x;
        d->ey = d->cy+p.y;
        /* Move only the search origin, keeping the verified texture
         * and the original size fixed until another pair is confirmed. */
        h->peak_ex = x+p.x;
        h->peak_ey = y+p.y;
        h->peak_x = x;
        h->peak_y = y;
        h->peak_age = h->peak_age > 1 ? h->peak_age-1 : -1;
        return;
    }
    h->peak_ex = d->ex-(int)BX*16;
    h->peak_ey = d->ey-(int)BY*16;
    int u = (h->peak_ex+8)>>4, v = (h->peak_ey+8)>>4;
    int hi = 0, lo = 255;
    for (int i=0; i<64; ++i) {
        int t = b_then_px(B->then,u+2*(i%8)-7,v+2*(i/8)-7);
        h->peak_patch[i] = t;
        hi = b_max(t,hi);
        lo = b_min(t,lo);
    }
    h->peak_x = x;
    h->peak_y = y;
    h->peak_size = hi-lo >= 48 ? d->size : 0;
    h->peak_age = verified ? 3 : 0;
}

static int peak_standard(const struct bird_cand *c)
{
    return c->score >= 120 && c->score < 140 && c->hs >= 48*16 && c->hs <= 136*16 &&
        c->hw*c->hh >= 768*768 && c->evis >= 200 && c->hvis >= 160 &&
        c->hh*3 >= c->hw*2 && 4*b_max(c->hcx-c->cx,c->cx-c->hcx) <= 3*c->hw;
}

#ifdef BIRD_PEAK_SHORTLIST
/* Rank only unclaimed heads. Keep the original candidate array intact
 * for tracking and cap the expensive spatial verification at one region. */
static int peak_shortlist(void)
{
    const struct hybrid_state *h = &B->hybrid;
    int winner = -1, best = 0;
    for (unsigned i=0; i<h->peak_candidate && i<4u; ++i) {
        const struct bird_cand *c = B->cand+i;
        if (c->hs < 32*16 || c->hs > 136*16 || c->hw*c->hh < 512*512 ||
            c->evis < 176 || c->hvis < 150 || c->score < 116 || c->score >= 150 ||
            c->hcx < 8*16 || c->hcy < 8*16 || c->hcx >= ((int)BW-8)*16 ||
            c->hcy >= ((int)BH-8)*16) continue;
        int s = peak_score(c->hcx,c->hcy,c->hs,shortlist_w,shortlist_b,shortlist_v,SHORTLIST_BASE);
#if defined(BIRD_PAIR) && defined(BIRD_REJECT)
        if (!i) B->hybrid.pair_filter=s;
#endif
        if (s < SHORTLIST_LIMIT || s < -16384) continue;
        if (winner < 0 || s > best) { best=s; winner=(int)i; }
    }
#ifdef FLOW_HOST
    B->hybrid.research[0] = winner+1;
    B->hybrid.research[1] = best;
#endif
    return winner;
}
#endif

static int peak_output(struct bird_out *o, int local)
{
    struct hybrid_state *h = &B->hybrid;
#ifdef BIRD_PAIR
    h->pair_pick = 0;
    h->pair_filter = 0;
#endif
    int follow = h->peak_follow && local;
    h->peak_follow = 0;
    if (o->n) h->last_primary = h->seq;
    if (!tiny_enabled() || h->af || (local ? h->from_extra : h->extra)) return 0;
    int rescue = !o->n;
    int pick = 0;
#ifdef BIRD_PEAK_SHORTLIST
    int reranked = 0;
#endif
    struct bird_det *d = o->det;
    int x,y,size;
    if (rescue) {
        /* A one-frame dropout must not promote an unrelated background
         * pair using the last confirmed position. Ordinary reacquisition
         * is unconditional. Only the supplementary route waits one input. */
        if (h->last_primary && h->seq-h->last_primary == 1u) return 0;
        if (local || !h->peak_candidate || h->locked || h->armed || h->recent || h->site[0].heat >= 126) return 0;
        const struct bird_cand *c = B->cand;
#ifdef BIRD_PEAK_SHORTLIST
        if (!peak_standard(c) || !peak_needed(c->hcx,c->hcy,c->hs)) {
            pick=peak_shortlist();
            if (pick < 0) return 0;
            c += pick;
            reranked=1;
        }
#else
        if (!peak_standard(c)) return 0;
#endif
        x = c->hcx;
        y = c->hcy;
        size = c->hs;
    } else {
        if (!d->eye_ok || d->size < 48*16 || d->size > 136*16 || (local ? !follow : !h->peak_route)) return 0;
        x = d->cx-(int)BX*16;
        y = d->cy-(int)BY*16;
        size = d->size;
        /* Only reconsider a point near the center of a large head.
         * A confident lateral eye should never be pulled across the bill. */
        int dx = d->ex-d->cx, dy = d->ey-d->cy;
        if (100*(dx*dx+dy*dy) > size*size) return 0;
    }
    if (x < 8*16 || y < 8*16 || x >= ((int)BW-8)*16 || y >= ((int)BH-8)*16) return 0;
#ifdef BIRD_PEAK_HINT
    if (!local &&
#ifdef BIRD_PEAK_SHORTLIST
        !rescue &&
#endif
        !peak_needed(x,y,size)) return 0;
#endif
    const struct qnn_model *m = (const struct qnn_model *)peak_net;
#ifdef BIRD_PAIR
    if (rescue) h->pair_pick = pick+1;
#endif
    int span = size*3/2;
    b_scale_from_then(B->then,x,y,span,B->eye_arena+m->input,48);
    /* Never prune an eye correction. A single missed correction changes
     * the anchor followed throughout subsequent local steps. */
    int allow_exit = rescue && !h->last_eye.valid && !h->pair_side;
#ifdef BIRD_PEAK_STEM
    allow_exit = allow_exit && !h->review_hold;
#endif
    if (!verify_run(m,B->eye_arena,0,allow_exit)) {
#ifdef BIRD_PEAK_STEM
        /* Never discard two consecutive opportunities on a learned veto. */
        h->review_hold=2;
#endif
#ifdef BIRD_PAIR
        h->pair_pick=-1;
#endif
        return 0;
    }
    const uint8_t *v = B->eye_arena+m->out[0];
    int a=0, b=-1, j=0, vis=72, pose=72;
    for (int i=0; i<144; ++i) {
        if (v[i*8] > v[a*8]) a=i;
        if (v[i*8+4] > v[j*8+4]) j=i;
        vis += v[i*8+3];
        pose += v[i*8+7];
    }
    vis /= 144;
    pose /= 144;
#ifdef FLOW_HOST
    h->front[0] = rescue ? 2 : 1;
    h->front[2] = pose;
#endif
#if defined(BIRD_PAIR) && defined(BIRD_REJECT)
    /* Both supplementary routes impose at least these bounds. */
    if (rescue && (vis<142 || pose<121 || vis+pose<272)) h->pair_pick=-1;
#endif
    if (v[a*8] < 119 || v[j*8+4] < 120 || vis < 144 || pose < 128) return 0;
    for (int i=0; i<144; ++i) {
        int u = i%12-a%12, w = i/12-a/12;
        if (u*u+w*w < 4 || u*u > 25 || w*w > 4) continue;
        if (b < 0 || v[i*8] > v[b*8]) b = i;
    }
    if (b < 0 || v[b*8] < 113) return 0;
    struct peak_point p = peak_position(v,a,span), q = peak_position(v,b,span);
    struct peak_point center = peak_position(v+4,j,span);
    int mx = (p.x+q.x)/2-center.x, my = (p.y+q.y)/2-center.y;
    int width = b_max(p.x-q.x,q.x-p.x), tilt = b_max(p.y-q.y,q.y-p.y);
    if (width*1000 < 115*span || width*100 > 39*span || tilt*100 > 12*span ||
        80*(mx*mx+my*my) > span*span || 100*(p.x*p.x+p.y*p.y) > 9*span*span) return 0;
    if (rescue) {
        /* A weak coarse head alone is insufficient. Require separated eyes,
         * a frontal pose and a second, independent estimate of the center. */
        if (pose < 140 || vis+pose < 320 || v[a*8] < 121 || v[b*8] < 115 ||
            100*width < 14*span || 100*tilt > 8*span) return 0;
#ifdef BIRD_PEAK_SHORTLIST
        /* Reranked heads may have weak global objectness. Require an
         * extra margin on the independent local frontal classifier. */
        if (reranked && pose < 146) return 0;
#endif
        int confident = vis >= 162 && pose >= 154 && vis+pose >= 320;
        if (!peak_repeat(x,y,size,p,q,1,confident)) return 0;
        p = peak_select(x,y,size,p,q);
        *d = (struct bird_det){x+(int)BX*16+center.x,y+(int)BY*16+center.y,size,
                               x+(int)BX*16+p.x,y+(int)BY*16+p.y,
                               (B->cand[pick].score+vis)/2,(unsigned)vis,1};
        h->quiet=0;
        o->n=1;
    } else {
        int old = d->ex-d->cx;
        int delta = p.x+q.x-2*old;
        if (p.x*q.x >= 0 || 5*b_max(delta,-delta) > 3*width ||
            100*b_max(p.x,-p.x) > 28*size || 100*b_max(q.x,-q.x) > 28*size ||
            100*b_max(p.y,-p.y) > 16*size || 100*b_max(q.y,-q.y) > 16*size) return 0;
        int comparable = v[b*8]+12 >= v[a*8];
        if (!follow && !peak_repeat(x,y,size,p,q,0,0)) return 0;
        if (!follow || comparable) p = peak_select(x,y,size,p,q);
        d->ex=d->cx+p.x;
        d->ey=d->cy+p.y;
        h->peak_follow=1;
    }
#ifdef FLOW_HOST
    h->front[1] = rescue ? 2 : 1;
#endif
    return 1;
}
#endif
