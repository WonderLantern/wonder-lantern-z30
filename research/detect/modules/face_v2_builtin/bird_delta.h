/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Exact spatial updates of Flow's first two residual stages.
 * Ops 4 and 12 are the only live tensors at the cut before op 13.
 * Op 0 normally fills all the scratch buffer. After it, padding uses
 * at most 25,200 bytes. Store the two key tensors in the unused tail. */
enum { DELTA_FINE=115200, DELTA_MID=137600, DELTA_END=147680 };

struct delta_box { int l,t,r,b; }; /* inclusive */

static int delta_supported(const struct qnn_model *m)
{
    /* This layout is specific to the frozen 320px Flow backbone. */
    return m->hash == 1985292161u && m->nops == 37 && m->arena >= DELTA_END &&
           m->scratch == 89600 && m->op[4].out == 22400 && m->op[12].out == 0;
}

static void delta_transfer(uint8_t *a, uint8_t *b, unsigned words)
{
    uint32_t *d = (uint32_t *)a;
    const uint32_t *s = (const uint32_t *)b;
    for (unsigned i=0; i<words; ++i) d[i] = s[i];
}

static int delta_region(const struct hybrid_state *h, struct delta_box *b)
{
    if (!h->feature_age || h->af || !tiny_enabled()) return 0;
    const uint32_t *a=h->pixels, *s=h->snapshot;
    int l=80,t=56,r=-1,bottom=-1;
#ifdef BIRD_STRIPE
    /* Find the first and last different tile on each row. No comparison
     * is needed inside that interval because it will all be refreshed.
     * Large foreground displacements can span two widely separated heads. */
    for (int y=0; y<56; ++y,a+=320,s+=320) {
        int i=0,j=316;
        while (i<=j && a[i]==s[i] && a[i+1]==s[i+1] && a[i+2]==s[i+2] && a[i+3]==s[i+3]) i+=4;
        if (i>j) continue;
        while (j>i && a[j]==s[j] && a[j+1]==s[j+1] && a[j+2]==s[j+2] && a[j+3]==s[j+3]) j-=4;
        l=b_min(l,i/4); r=b_max(r,j/4); t=b_min(t,y); bottom=y;
        if ((r-l+1)*(y-t+1)>1600) return 0;
    }
#else
    for (int y=0; y<56; ++y) {
        for (int x=0; x<80; ++x,a+=4,s+=4) {
            if (a[0]==s[0] && a[1]==s[1] && a[2]==s[2] && a[3]==s[3]) continue;
            l=b_min(x,l); r=b_max(x,r); t=b_min(t,y); bottom=y;
            if (r-l>45 || y-t>32 || (r-l+1)*(y-t+1)>900) return 0;
        }
    }
#endif
    if (r<0) return 0; /* Scheduled key-frame refresh. */
    *b=(struct delta_box){l,t,r,bottom};
    return 1;
}

#ifdef BIRD_DENOISE
/* Experimental single-step update. Ignore bounded sensor noise outside
 * the changed rectangle. Never propagate this approximation to a new key. */
static int delta_noise(struct hybrid_state *h, struct delta_box *box)
{
    if (h->feature_age!=1u || h->af || !tiny_enabled()) return 0;
#ifdef BIRD_HALO
    if (h->last_eye.valid || h->armed || h->locked || h->recent || h->pair_side ||
        h->peak_candidate || h->site[0].heat>=116 || h->site[1].heat>=110) return 0;
#endif
    const uint32_t *a=h->pixels, *b=h->snapshot;
    int l=80,t=56,r=-1,bottom=-1;
    unsigned total=0, count=0;
    for (int y=0; y<56; ++y) for (int x=0; x<80; ++x,a+=4,b+=4) {
        unsigned u=__usada8(a[0],b[0],0), v=__usada8(a[1],b[1],0);
        unsigned w=__usada8(a[2],b[2],0), z=__usada8(a[3],b[3],0);
        if (u<=29 && v<=29 && w<=29 && z<=29 && u+v+w+z<=88) {
            total+=u+v+w+z;
            continue;
        }
        l=b_min(x,l); r=b_max(x,r); t=b_min(t,y); bottom=y;
        ++count;
        if (r-l>45 || y-t>32 || (r-l+1)*(y-t+1)>900) return 0;
    }
    if (count<4 || total>BW*BH*7/2) return 0;
#ifdef BIRD_HALO
    if (count<16 || (r-l+9)*(bottom-t+9)>1450) return 0;
    *box=(struct delta_box){b_max(0,l-4),b_max(0,t-4),b_min(79,r+4),b_min(55,bottom+4)};
#else
    *box=(struct delta_box){b_max(0,l-1),b_max(0,t-1),b_min(79,r+1),b_min(55,bottom+1)};
#endif
    h->approximate=1;
    return 1;
}
#endif

/* Forward support of the strided 3x3 convolution. Input cell 2i+1
 * contributes to both i and i+1. Include whole pairs for qnn_pw2. */
static struct delta_box delta_down(struct delta_box a, int w, int h)
{
    return (struct delta_box){a.l/2 & ~1,a.t/2,b_min(w-1,((a.r+1)/2)|1),b_min(h-1,(a.b+1)/2)};
}

static struct delta_box delta_grow(struct delta_box a, int radius, int w, int h)
{
    return (struct delta_box){b_max(0,a.l-radius)&~1,b_max(0,a.t-radius),
                              b_min(w-1,(a.r+radius)|1),b_min(h-1,a.b+radius)};
}

/* Gather only border windows. Interior samples already have the exact
 * layout required by the shared ARM kernel, including the packed input. */
static void delta_depth(unsigned index, const uint8_t *input, struct delta_box rect)
{
    const struct qnn_model *m=B->model;
    const struct qnn_op *o=m->op+index;
    const int16_t *w=(const int16_t *)((const uint8_t *)m+o->w);
    const struct qnn_rq *q=(const struct qnn_rq *)((const uint8_t *)m+o->rq);
    unsigned c=o->ic, pitch=c*o->iw;
    uint32_t edge[9*9];
    for (int y=rect.t; y<=rect.b; ++y) {
        int j=y*o->stride-1;
        uint8_t *dst=B->arena+o->out+(y*o->ow+rect.l)*c;
        for (int x=rect.l; x<=rect.r; ++x,dst+=c) {
            int i=x*o->stride-1;
            if (i>=0 && i+2<o->iw && j>=0 && j+2<o->ih) {
                qnn_dw4(input+j*pitch+i*c,c,pitch,w,q,dst,c/4);
            } else {
                uint32_t *next=edge;
                for (int v=j; v<=j+2; ++v) for (int u=i; u<=i+2; ++u) {
                    if ((unsigned)u<o->iw && (unsigned)v<o->ih) {
                        const uint32_t *p=(const uint32_t *)(input+v*pitch+u*c);
                        for (unsigned k=0;k<c/4;++k) *next++=p[k];
                    } else {
                        for (unsigned k=0;k<c/4;++k) *next++=0;
                    }
                }
                qnn_dw4((const uint8_t *)edge,c,3*c,w,q,dst,c/4);
            }
        }
    }
}

static void delta_point(unsigned index, struct delta_box rect)
{
    const struct qnn_model *m=B->model;
    const struct qnn_op *o=m->op+index;
    const int16_t *w=(const int16_t *)((const uint8_t *)m+o->w);
    const struct qnn_rq *q=(const struct qnn_rq *)((const uint8_t *)m+o->rq);
    for (int y=rect.t; y<=rect.b; ++y) {
        unsigned first=y*o->ow+rect.l;
        const uint8_t *a=B->arena+o->in+first*o->ic;
        uint8_t *b=B->arena+o->out+first*o->oc;
        for (int x=rect.l; x<=rect.r; x+=2,a+=2*o->ic,b+=2*o->oc)
            qnn_pw2(a,a+o->ic,w,q,b,b+o->oc,o->ic/4,o->oc/2);
    }
}

static void delta_add(unsigned index, unsigned target, struct delta_box rect)
{
    const struct qnn_op *o=B->model->op+index;
    for (int y=rect.t; y<=rect.b; ++y) {
        unsigned offset=(y*o->ow+rect.l)*o->oc;
        const uint32_t *a=(const uint32_t *)(B->arena+o->in+offset);
        const uint32_t *b=(const uint32_t *)(B->arena+o->in2+offset);
        uint32_t *d=(uint32_t *)(B->arena+target+offset);
        unsigned count=(rect.r-rect.l+1)*o->oc/4;
        for (unsigned i=0; i<count; ++i) {
            uint32_t pos=__uqsub8(b[i],0x80808080u), neg=__uqsub8(0x80808080u,b[i]);
            d[i]=__uqsub8(__uqadd8(a[i],pos),neg);
        }
    }
}

static void delta_prefix(struct hybrid_state *h)
{
    const struct qnn_model *m=B->model;
    uint8_t *a=B->arena;
    struct delta_box box;
#ifdef BIRD_MEMO
    if (!h->feature_age) h->memo=0;
#endif
    if (!delta_supported(m)) {
        qnn_input_dw3(m,a,B->then);
        qnn_run(m,a,1,13);
        return;
    }
    if (!delta_region(h,&box)
#ifdef BIRD_DENOISE
        && !delta_noise(h,&box)
#endif
    ) {
        qnn_input_dw3(m,a,B->then);
        qnn_run(m,a,1,13);
#ifdef BIRD_MEMO
        /* Op zero uses the entire scratch area, including the memo slots. */
        h->memo = 0;
#endif
        delta_transfer(a+DELTA_FINE,a+22400,5600);
        delta_transfer(a+DELTA_MID,a,2520);
        return;
    }
    /* First expand the changed support forward. Then grow each input
     * backwards for the neighbouring cells needed by the next layer. */
    struct delta_box fine=delta_grow(delta_down(box,40,28),1,40,28);
    struct delta_box stem=delta_grow(fine,1,40,28);
    struct delta_box mid=delta_grow(delta_down(fine,20,14),2,20,14);
    struct delta_box skip=delta_grow(mid,1,20,14);
    struct delta_box input=delta_grow(skip,1,20,14);
    delta_depth(0,B->then,stem);
    delta_point(1,stem);
    delta_depth(2,a,fine);
    delta_point(3,fine);
    delta_add(4,DELTA_FINE,fine);
    delta_depth(5,a+DELTA_FINE,input);
    delta_point(6,input);
    delta_depth(7,a+5600,skip);
    delta_point(8,skip);
    delta_add(9,44800,skip);
    delta_depth(10,a+44800,mid);
    delta_point(11,mid);
    delta_add(12,DELTA_MID,mid);
    delta_transfer(a+22400,a+DELTA_FINE,5600);
    delta_transfer(a,a+DELTA_MID,2520);
#ifdef FLOW_HOST
    h->research[3]=(fine.r-fine.l+1)*(fine.b-fine.t+1);
#endif
}
