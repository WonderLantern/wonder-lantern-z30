/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Link two independent detections by eye appearance across a large step.
 * All samples are from the worker image. Never read a pending input. */
/* Retain all three output maps and both feature scales in their original
 * arena. Compare against the immutable full-scan key frame, never a
 * chain of increasingly dissimilar inputs. A changed tile forces a new
 * global inference. Crops and association always see current pixels. */
static int reuse_maps(const struct hybrid_state *h)
{
    if (!h->feature_age || h->feature_age >= 4u || !tiny_enabled() || h->af) return 0;
    const uint32_t *p = h->pixels, *q = h->snapshot;
    unsigned limit = h->feature_ready ? 48u : 0u, total = 0;
    for (unsigned i=0; i<BW*BH/16; ++i, p+=4, q+=4) {
        unsigned a = __usada8(p[0],q[0],0);
        unsigned b = __usada8(p[1],q[1],0);
        unsigned c = __usada8(p[2],q[2],0);
        unsigned d = __usada8(p[3],q[3],0);
        if (a+b+c+d > limit || a>18 || b>18 || c>18 || d>18) return 0;
        total += a+b+c+d;
    }
    return total <= 2u*BW*BH;
}

static int reuse_descriptor(struct bird_signature *s, const struct bird_det *d)
{
    int x = ((d->ex+8)>>4)-(int)BX, y = ((d->ey+8)>>4)-(int)BY;
    if (!hybrid_inside(x,y,11)) return 0;
    int hi = 0, lo = 255;
    for (int j=0; j<8; ++j) for (int i=0; i<8; ++i) {
        int z = b_then_px(B->then,x+2*i-7,y+2*j-7);
        s->samples[j*8+i] = z;
        hi = b_max(hi,z);
        lo = b_min(lo,z);
    }
    s->head = *d;
    return hi-lo >= 48;
}

static int reuse_match(const struct bird_signature *s, const struct bird_det *d)
{
    const struct bird_det *a = &s->head;
    int size = b_min(a->size,d->size), big = b_max(a->size,d->size);
    int dx = d->cx-a->cx, dy = d->cy-a->cy;
    int tx = d->ex-a->ex, ty = d->ey-a->ey;
    int dist = dx*dx+dy*dy, jump = tx*tx+ty*ty;
    int bound = s->gap ? 44 : 28;
    if (big*2 > 3*size || 4*dist < big*big || dist > (bound+4)*(bound+4)*256 ||
        jump < 10*10*256 || jump > bound*bound*256 ||
        4*((tx-dx)*(tx-dx)+(ty-dy)*(ty-dy)) > size*size) return 0;
    int x = ((d->ex+8)>>4)-(int)BX, y = ((d->ey+8)>>4)-(int)BY;
    if (!hybrid_inside(x,y,11)) return 0;
    int best = 64*14+1;
    for (int v=-3; v<=3; ++v) for (int u=-3; u<=3; ++u) {
        int cost = 6*(u*u+v*v);
        for (int j=0; j<8 && cost<best; ++j) {
            for (int i=0; i<8; ++i) {
                int z = b_then_px(B->then,x+u+2*i-7,y+v+2*j-7)-s->samples[j*8+i];
                cost += z < 0 ? -z : z;
            }
        }
        best = b_min(best,cost);
    }
    return best <= 64*(s->gap ? 11 : 14);
}

#ifdef BIRD_PREDICT
/* Both endpoints must have been observed independently. An intervening
 * local rescue may preserve this reference for one more input, but it
 * cannot provide either endpoint or the velocity. */
static int predict_velocity(const struct bird_signature *s, const struct bird_det *d)
{
    const struct bird_det *a=&s->head;
    int vx=d->ex-a->ex, vy=d->ey-a->ey;
    int dx=d->cx-a->cx-vx, dy=d->cy-a->cy-vy;
    int dist=vx*vx+vy*vy;
    return d->is_bird>=140 && a->is_bird>=140 &&
           dist>=4*4*256 && dist<=28*28*256 && dx*dx+dy*dy<10*10*256 &&
           b_max(a->size,d->size)*2<=b_min(a->size,d->size)*3;
}

#endif

static inline int reuse_sad(const struct bird_signature *s, int x, int y, int cost, int best)
{
    int col=31+x;
    const uint8_t *p=B->eye_arena+(31+y)*80+(col&1)*40+(col>>1);
    for (int a=0; a<8 && cost<best; ++a) {
        for (int b=0; b<8; b+=4) {
            uint32_t u,v;
            __builtin_memcpy(&u,p+a*160+b,4);
            __builtin_memcpy(&v,s->samples+a*8+b,4);
            cost=__usada8(u,v,cost);
        }
    }
    return cost;
}

/* One fast step from a high-confidence full observation. Check all
 * displacements, including slow ones: an equally plausible stationary
 * feature must veto a fast jump. A private relay may be consumed once. */
static int reuse_flight(struct bird_out *o, const struct bird_signature *s, int relay)
{
    struct hybrid_state *h = &B->hybrid;
#if defined(BIRD_GLIDE) && defined(BIRD_PREDICT)
    int extra=relay || (!s->seed && !s->velocity);
#else
    (void)relay;
#endif
    if (!s->valid || h->af || !tiny_enabled()) return 0;
#ifdef BIRD_PREDICT
#ifdef BIRD_GLIDE
    if (s->bridge || (extra && (s->head.is_bird<142 || s->head.score<119 || s->head.size>48*16)) ||
        (!s->seed && s->head.size>48*16)) return 0;
#else
    if (s->bridge || (!s->seed && (!s->velocity || s->head.size>48*16))) return 0;
#endif
#else
    if (!s->seed) return 0;
#endif
    const struct bird_det *d = &s->head;
    int x = ((d->ex+8)>>4)-(int)BX, y = ((d->ey+8)>>4)-(int)BY;
    int diff = 0;
    for (int i=0; i<64; ++i) {
        int z = b_then_px(B->then,x+2*(i%8)-7,y+2*(i/8)-7)-s->samples[i];
        diff += z < 0 ? -z : z;
    }
    if (diff <= 64*14) return 0;
    hybrid_window_at(x,y,26,80);
    int best = 64*12+1, dx = 0, dy = 0;
#ifdef BIRD_PREDICT
    /* The motion estimate only narrows the cost bound. Keep all competing
     * displacements and preserve the original raster order on ties. */
    if (s->velocity) {
        int u=b_clamp(s->vx,-26,26), v=b_clamp(s->vy,-26,26);
        if (u*u+v*v<=26*26)
            best=b_min(best,reuse_sad(s,u,v,(u*u+v*v)/8,best)+1);
    }
#endif
    for (int j=-26; j<=26; ++j) for (int i=-26; i<=26; ++i) {
        int dist = j*j+i*i;
        if (dist>26*26) continue;
        int cost=reuse_sad(s,i,j,dist/8,best);
        if (cost<best) { best=cost; dx=i; dy=j; }
    }
    if (best>64*12 || !hybrid_inside(x+dx,y+dy,18)) return 0;
#ifdef BIRD_PREDICT
    int extended=!s->seed || dx*dx+dy*dy<12*12;
    if (extended) {
        int du=dx-s->vx, dv=dy-s->vy;
#ifdef BIRD_GLIDE
        if (!s->velocity || du*du+dv*dv>13*13) extra=1;
        if (dx*dx+dy*dy<4*4 || best>64*10) return 0;
#else
        if (!s->velocity || du*du+dv*dv>13*13 || dx*dx+dy*dy<4*4 || best>64*10) return 0;
#endif
    }
#else
    if (dx*dx+dy*dy<12*12) return 0;
#endif
#if defined(BIRD_GLIDE) && defined(BIRD_PREDICT)
    /* A short pan can move background texture just like a pupil.
     * Do not acquire on it. Only an established trajectory can slow
     * below 8 px, with a tighter appearance check and forward motion. */
    if (extra) {
        int dist=dx*dx+dy*dy;
        int error=(dx-s->vx)*(dx-s->vx)+(dy-s->vy)*(dy-s->vy);
        if (best>64*10 || dist<6*6 || (relay && error>16*16)) return 0;
        if (dist<8*8 && (!relay || best>64*8 || error>8*8 || dx*s->vx+dy*s->vy<=0))
            return 0;
    }
#endif
    int cx = ((d->cx+8)>>4)-(int)BX+dx, cy = ((d->cy+8)>>4)-(int)BY+dy;
    struct tiny_peak a = tiny_point(cx,cy,0);
    if (a.gate<145 || a.peak<95) return 0;
    struct tiny_peak b = tiny_point(x+dx,y+dy,1);
    int ex = d->ex+16*(dx-(int)BX), ey = d->ey+16*(dy-(int)BY);
    int ax = a.x-ex, ay = a.y-ey, bx = b.x-ex, by = b.y-ey;
    if (b.gate<155 || b.peak<96 || ax*ax+ay*ay>48*48 || bx*bx+by*by>32*32) return 0;
#ifdef BIRD_PREDICT
    if (extended && (a.gate<152 || b.gate<160 || bx*bx+by*by>24*24)) return 0;
#ifdef BIRD_GLIDE
    if (extra && (a.gate<155 || b.gate<163 || ax*ax+ay*ay>40*40 || bx*bx+by*by>24*24)) return 0;
#ifdef FLOW_HOST
    if (extra) h->experiment[0]=relay ? 2 : 1;
#endif
#endif
#endif
    o->n = 1;
    o->seen = h->seq;
    o->epoch = h->epoch;
    o->det[0] = *d;
    o->det[0].cx += 16*dx;
    o->det[0].cy += 16*dy;
    o->det[0].ex += 16*dx + bx/2;
    o->det[0].ey += 16*dy + by/2;
    o->det[0].is_bird = a.gate;
#if defined(BIRD_GLIDE) && defined(BIRD_PREDICT)
    /* A single repeat is private to the supplementary route. Preserve
     * the independent full-scan observation used by normal association. */
    if (!relay) {
        struct bird_signature *r=&h->relay;
        r->vx=dx; r->vy=dy; r->velocity=1; r->bridge=0; r->seed=0;
        r->valid=best<=64*10 && b.gate>=160 && reuse_descriptor(r,o->det);
    }
#endif
#ifdef FLOW_HOST
    h->research[5] = 1;
#endif
    return 1;
}

static void reuse_eye(struct bird_out *o, enum hybrid_result path)
{
    struct hybrid_state *h = &B->hybrid;
    struct bird_signature *s = &h->last_eye;
    const struct bird_det *d = o->det;
    int have = s->valid;
    o->linked = 0;
#ifdef BIRD_PREDICT
    if (have && s->bridge) {
#ifdef BIRD_GLIDE
        if (!s->gap && path==HYBRID_FULL && !o->n && reuse_flight(o,&h->relay,1)) {
            o->linked=2;
            s->valid=h->relay.valid=0;
            return;
        }
#endif
        have = !s->gap && path==HYBRID_FULL;
        s->gap = 1;
    }
#endif
    if (!o->n && path == HYBRID_FULL && !s->gap && reuse_flight(o,s,0)) {
        o->linked = 2;
#ifdef BIRD_PREDICT
        s->bridge = 1;
#else
        s->valid = 0;
#endif
        return;
    }
    s->valid = 0;
    if (!tiny_enabled() || h->af || path == HYBRID_SCREEN || o->n != 1 ||
        !d->eye_ok || d->is_bird < 125 || d->score < BIRD_NEW_THR) return;
    /* Two distinct current observations are required. Do not move any
     * of the ordinary association slots to the matched position. */
    if (have && !o->from && d->size <= 68*16 && s->head.size <= 68*16 && reuse_match(s,d)) {
        o->linked = 1;
#ifdef FLOW_HOST
        h->research[2] = 1;
#endif
    }
#ifdef BIRD_PREDICT
    s->velocity=have && !s->gap && predict_velocity(s,d);
    if (s->velocity) {
        s->vx=(d->ex-s->head.ex+8)>>4;
        s->vy=(d->ey-s->head.ey+8)>>4;
    }
    s->bridge=0;
#endif
    s->valid = reuse_descriptor(s,d);
    s->seed = path == HYBRID_FULL && h->feature_age == 1u && d->size <= 40*16 &&
              d->is_bird >= 150 && d->score >= 120;
}
