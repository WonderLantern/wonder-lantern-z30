/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Ordered 8x8 heatmaps for a rejected head. The auxiliary network and
 * the spatial verifier must agree on each eye independently. */
#include "stereo_weights.h"

static struct peak_point pair_xy(const uint8_t *v, int cell, int span)
{
    const uint8_t *p = v+cell*8;
    int dx = (cell%8*2-7)*255 + 4*p[1]-510;
    int dy = (cell/8*2-7)*255 + 4*p[2]-510;
    return (struct peak_point){dx*span/4080,dy*span/4080};
}

static int pair_accept(struct bird_out *o, int previous, const struct bird_cand *c,
                       struct peak_point p, struct peak_point q, int first_left, int s)
{
    struct hybrid_state *h = &B->hybrid;
    int x=c->hcx, y=c->hcy, size=c->hs;
    /* This observation cannot advance the normal AF confirmation history.
     * Associate adjacent pairs by the measured midpoint, and keep the
     * original side while both pupils remain visible. */
    int mx=x+(p.x+q.x)/2, my=y+(p.y+q.y)/2;
    int same=previous && b_alike(mx-h->pair_x,my-h->pair_y,size,h->pair_size);
    h->pair_x=mx; h->pair_y=my; h->pair_size=size;
    h->pair_side=same ? previous : (first_left ? 1 : 2);
    struct peak_point eye=h->pair_side==1 ? p : q;
    o->linked=same ? 2 : 3;
    x+=(int)BX*16; y+=(int)BY*16;
    o->det[0] = (struct bird_det){x+(p.x+q.x)/2,y+(p.y+q.y)/2,size,x+eye.x,y+eye.y,
                                 (unsigned)(c->score+s)/2,(unsigned)s,1};
    o->n=1;
#ifdef FLOW_HOST
    h->research[6] += 4;
#endif
    return 1;
}

#ifdef BIRD_ZOOM
static int pair_strong(const struct bird_cand *c)
{
    const struct hybrid_state *h=&B->hybrid;
    /* Only shorten an already requested wide verification. A rescue
     * initiated by the ordered net or near a recent primary is ambiguous. */
    return h->pair_pick>0 && (!h->last_primary || h->seq-h->last_primary>3u) &&
           c->score>=128 && c->evis>=224 && c->hs>=48*16 && c->hs<=136*16;
}
#endif

#ifdef BIRD_STEREO
#include "bird_stereo.h"
#endif

static int pair_ordered(struct bird_out *o, int previous, const struct bird_cand *c, int *eligible)
{
    struct hybrid_state *h = &B->hybrid;
    int x=c->hcx, y=c->hcy, size=c->hs;
    /* The 48px verifier's first output occupies the first 1152 bytes.
     * Do not overwrite it when checking an already evaluated candidate. */
    const struct qnn_model *m = (const struct qnn_model *)pair_net;
    uint8_t *work = B->eye_arena+1152;
    int span = size*3/2;
    b_scale_from_then(B->then,x,y,span,work+m->input,32);
    verify_run(m,work,2,0);
#ifdef FLOW_HOST
    h->research[6] = 1;
#endif
    const uint8_t *a = work+m->out[0];
    int bird=32, pose=32, left=0, right=0;
    for (int i=0; i<64; ++i) {
        if (a[i*8] > a[left*8]) left=i;
        if (a[i*8+4] > a[right*8+4]) right=i;
        bird+=a[i*8+3];
        pose+=a[i*8+7];
    }
    bird /= 64;
    pose /= 64;
    /* Independent evidence from both ordered outputs, even when their
     * geometry did not pass the original two-scale verification. */
    *eligible = bird>=155 && pose>=130 && bird+pose>=295 &&
                a[left*8]>=124 && a[right*8+4]>=124;
#if defined(BIRD_BINO) && defined(BIRD_ZOOM)
    /* Only a strong global head may request another look at ambiguous
     * ordered peaks. The spatial agreement tests still apply to both eyes. */
    if (pair_strong(c) && bird>=144 && pose>=126 && bird+pose>=284 &&
        a[left*8]>=114 && a[right*8+4]>=114) *eligible=1;
#endif
    if (bird < 140 || pose < 126 || bird+pose < 284 ||
        a[left*8] < 114 || a[right*8+4] < 114) return 0;
    struct peak_point p=pair_xy(a,left,span), q=pair_xy(a+4,right,span);
    int width=q.x-p.x, tilt=q.y-p.y, u=p.x+q.x, v=p.y+q.y;
    if (width*100 < 10*span || width*100 > 43*span || 8*b_max(tilt,-tilt) > span ||
        4*(u*u+v*v) > span*span) return 0;
    const struct qnn_model *net = (const struct qnn_model *)peak_net;
    if (!h->pair_pick) {
        b_scale_from_then(B->then,x,y,span,B->eye_arena+net->input,48);
        /* The ordered verifier already supplied positive evidence. */
        verify_run(net,B->eye_arena,0,0);
        h->pair_pick=1;
#ifdef FLOW_HOST
        h->research[6] += 2;
#endif
    }
    const uint8_t *heat = B->eye_arena+net->out[0];
    int ia=-1, ib=-1, s=72, t=72, radius=b_min(size/12,width/3);
    for (int i=0; i<144; ++i) {
        s+=heat[i*8+3];
        t+=heat[i*8+7];
        if (heat[i*8] < 110) continue;
        struct peak_point e=peak_position(heat,i,span);
        int dx=e.x-p.x, dy=e.y-p.y;
        if (dx*dx+dy*dy <= radius*radius && (ia<0 || heat[i*8]>heat[ia*8])) ia=i;
        dx=e.x-q.x; dy=e.y-q.y;
        if (dx*dx+dy*dy <= radius*radius && (ib<0 || heat[i*8]>heat[ib*8])) ib=i;
    }
    s/=144;
    t/=144;
    if (ia<0 || ib<0 || s < 168 || t < 135 || s+t < 304 ||
        heat[ia*8]+heat[ib*8] < 237 || bird+pose+s+t < 613) return 0;
    p=peak_position(heat,ia,span);
    q=peak_position(heat,ib,span);
    int first_left=heat[ia*8]>=heat[ib*8];
    /* A common patch can give both networks the same spurious texture.
     * Recenter and zoom in before registering a new target. */
#ifdef FLOW_HOST
    unsigned original=h->front[0];
    h->research[6] += 8;
#endif
    int confirmed=peak_repeat(x,y,size,first_left?p:q,first_left?q:p,1,0);
#ifdef FLOW_HOST
    h->front[0]=original;
#endif
    if (!confirmed) return 0;
    return pair_accept(o,previous,c,p,q,first_left,s);
}

static int pair_rescue(struct bird_out *o, int previous)
{
    struct hybrid_state *h = &B->hybrid;
    if (!tiny_enabled() || h->af || h->extra || !h->peak_candidate || h->pair_pick < 0 ||
        h->locked || h->armed || h->recent || h->site[0].heat >= 126 ||
        (h->last_primary && h->seq-h->last_primary == 1u)) return 0;
    const struct bird_cand *c = B->cand+(h->pair_pick ? h->pair_pick-1 : 0);
    int size = c->hs, x = c->hcx, y = c->hcy;
    if (size < 36*16 || size > 144*16 || c->hw*c->hh < 584*584 ||
        c->score < 116 || c->hvis < 176 || c->evis < 208 || c->hh*3 < c->hw*2 ||
        x < 8*16 || y < 8*16 || x >= ((int)BW-8)*16 || y >= ((int)BH-8)*16) return 0;
#if defined(BIRD_REJECT) && defined(BIRD_PEAK_SHORTLIST)
    /* Screen new proposals only. Even a weak rank must not interrupt a
     * verified pair on the very next frame. Matching still requires both
     * fresh eye checks and the same midpoint. */
    if (!previous && !h->pair_pick && h->pair_filter < -90112) return 0;
#endif
    int eligible;
#ifdef BIRD_STEREO
    /* pair_ordered may itself request the wide heatmap and set pair_pick. */
    int quick=0;
#ifdef BIRD_ZOOM
    quick=pair_strong(c);
#endif
#endif
    if (pair_ordered(o,previous,c,&eligible)) return 1;
#ifdef BIRD_STEREO
    /* A scale change invalidates the first map. */
    if (eligible && h->pair_pick>0) return stereo_check(o,previous,c,quick);
#endif
    return 0;
}
