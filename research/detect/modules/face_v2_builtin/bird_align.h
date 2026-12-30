/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Integer registration against the retained key. Coarse samples can only
 * propose a translation. Each overlapping row is checked before reuse. */
static int align_estimate(const uint8_t *cur,const uint8_t *ref,int *dx,int *dy)
{
    int best=6*48, next=best, x0=0, y0=0;
    for (int j=-3; j<=3; ++j) for (int i=-3; i<=3; ++i) {
        int cost=0;
        for (int y=18; y<224 && cost<next; y+=37) {
            const uint8_t *a=cur+b_tile_y(y), *b=ref+b_tile_y(y-j);
            for (int x=20; x<320; x+=40) {
                int z=a[b_tile_x(x)]-b[b_tile_x(x-i)];
                cost+=b_min(16,b_max(z,-z));
            }
        }
        if (cost<best) {
            next=best; best=cost; x0=i; y0=j;
        } else if (cost<next) next=cost;
    }
    if (best>48*5) return 0;
    if (next-best<28) x0=y0=0;
    *dx=x0; *dy=y0;
    return 1;
}

static int align_background(struct hybrid_state *h)
{
    if (!h->feature_ready || !h->feature_age || h->feature_age>=4 ||
        !h->last_eye.valid || !tiny_enabled() || h->af ||
        h->last_eye.head.size<48*16 || h->last_eye.head.size>96*16 ||
        h->last_eye.head.is_bird<180 || h->last_eye.head.score<150 ||
        !h->last_eye.head.eye_ok) return 0;
    const uint8_t *cur=(const uint8_t *)h->pixels,*ref=(const uint8_t *)h->snapshot;
    int dx,dy;
    if (!align_estimate(cur,ref,&dx,&dy)) return 0;
    unsigned total=0;
    if (!(dx|dy)) {
        const uint32_t *a=h->pixels,*b=h->snapshot;
        for (unsigned i=0;i<BW*BH/16;++i,a+=4,b+=4) {
            unsigned u=__usada8(a[0],b[0],0), v=__usada8(a[1],b[1],0);
            unsigned w=__usada8(a[2],b[2],0), z=__usada8(a[3],b[3],0);
            if (u>30 || v>30 || w>30 || z>30 || u+v+w+z>92) return 0;
            total+=u+v+w+z;
        }
    } else for (int y=0; y<224; ++y) {
        const uint8_t *a=cur+b_tile_y(y), *b=ref+b_tile_y(y-dy);
        unsigned previous=0;
        for (int x=0; x<320; x+=4) {
            int u=x-dx;
            uint32_t p,q;
            __builtin_memcpy(&p,a+4*x,4);
            if (u<0 || u>316) {
                q=0;
                for (int k=0; k<4; ++k) q|=(uint32_t)b[b_tile_x(u+k)]<<(8*k);
            } else {
                const uint8_t *t=b+4*(u&~3);
                __builtin_memcpy(&q,t,4);
                if (u&3) {
                    uint32_t w;
                    __builtin_memcpy(&w,t+16,4);
                    q=(q>>(8*(u&3)))|(w<<(32-8*(u&3)));
                }
            }
            unsigned sad=__usada8(p,q,0);
            /* The narrow newly exposed edge has no valid reference.
             * Reject a large jump there, compare the overlap strictly. */
            if (y-dy<0 || y-dy>=224 || u<0 || u>316) {
                if (sad>240) return 0;
                previous=0;
            } else {
                if (sad>30 || sad+previous>51) return 0;
                previous=sad;
            }
            total+=sad;
        }
    }
    if (total>BW*BH*7/2) return 0;
    h->pan_x=dx; h->pan_y=dy; h->aligned=1;
    return 1;
}

static void align_heads(struct hybrid_state *h,unsigned count)
{
    for (unsigned j=0;j<count;++j) {
        struct bird_cand *c=B->cand+j;
        c->cx+=h->pan_x*16; c->cy+=h->pan_y*16;
        c->hcx+=h->pan_x*16; c->hcy+=h->pan_y*16;
        c->ex+=h->pan_x*16; c->ey+=h->pan_y*16;
    }
}
