/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Four different local checks can be live for one frontal candidate.
 * Only reuse a deterministic QNN result on identical packed input bytes. */
enum { MEMO_BASE=147680, MEMO_SLOT=3456, MEMO_END=MEMO_BASE+4*MEMO_SLOT };

#ifdef BIRD_PEAK_STEM
/* The original 48px network has 12 x 12 x 40 features after op 8.
 * Pool into 3 x 3 cells without rounding, matching train_hybrid_stem.py.
 * Only the first 5760 bytes are live at this split. */
static int verify_forward(uint8_t *work)
{
    uint8_t *pooled=work+5760;
    for (unsigned y=0;y<12;y+=4) for (unsigned x=0;x<12;x+=4) {
        for (unsigned c=0;c<40;c+=4) {
            uint32_t a=0,b=0;
            for (unsigned j=0;j<4;++j) for (unsigned i=0;i<4;++i) {
                uint32_t bytes;
                __builtin_memcpy(&bytes,work+((j+y)*12+x+i)*40+c,4);
                a+=bytes&0x00ff00ffu;
                b+=(bytes>>8)&0x00ff00ffu;
            }
            uint32_t value=((a>>4)&0x00ff00ffu)|((b<<4)&0xff00ff00u);
            __builtin_memcpy(pooled,&value,4);
            pooled+=4;
        }
    }
    int score=STEM_BASE;
    for (unsigned k=0;k<16;++k) {
        int z=stem_b[k];
        for (unsigned i=0;i<360;++i) z+=stem_w[k*360+i]*work[5760+i];
        if (z>0) score+=(z>>10)*stem_v[k];
    }
    return score>=STEM_LIMIT;
}
#endif

/* The first full depthwise convolution and both sliced paths invalidate all
 * slots. The exact delta prefix ends just before this reserved scratch tail. */
static int verify_run(const struct qnn_model *m, uint8_t *work, unsigned slot, int allow_exit)
{
    unsigned start=0;
#if defined(BIRD_MEMO) && defined(BIRD_DELTA)
    struct hybrid_state *h=&B->hybrid;
    uint8_t *key=0;
    unsigned bit=1u<<slot;
    unsigned inputs=slot==2 ? 1024 : 2304;
#ifdef BIRD_ZOOM
    /* The second-scale slot can hold a 32px pair or a 48px peak.
     * Do not compare bytes across different network layouts. */
    if (slot==1) {
        unsigned tag=m->out_len[0]==512 ? 32u : 0u;
        if ((h->memo&32u)!=tag) h->memo=(h->memo&~34u)|tag;
        if (tag) inputs=1024;
    }
#endif
    if (h->memo&16u) {
        key=B->arena+MEMO_BASE+slot*MEMO_SLOT;
        const uint8_t *src=work+m->input;
        if (h->memo&bit) {
            unsigned i=0;
            for (;i<inputs;i+=4) {
                uint32_t u,v;
                __builtin_memcpy(&u,src+i,4);
                __builtin_memcpy(&v,key+i,4);
                if (u!=v) break;
            }
            if (i==inputs) {
                for (unsigned j=0;j<m->out_len[0];j+=4)
                    __builtin_memcpy(work+m->out[0]+j,key+inputs+j,4);
#ifdef FLOW_HOST
                h->experiment[1]|=bit;
#endif
                return 1;
            }
        }
        h->memo&=~bit;
        for (unsigned i=0;i<inputs;i+=4) __builtin_memcpy(key+i,src+i,4);
    }
#else
    (void)slot;
#endif
#ifdef BIRD_PEAK_STEM
    if (allow_exit && slot==0 && m->hash==2013886876u && m->arena>=6120 &&
        m->op[8].out==0 && m->op[9].in==0 && !B->hybrid.af) {
        start=9;
        qnn_run(m,work,0,start);
        if (!verify_forward(work)) {
#ifdef FLOW_HOST
            B->hybrid.experiment[2]=1;
#endif
            return 0;
        }
    }
#else
    (void)allow_exit;
#endif
    qnn_run(m,work,start,m->nops);
#if defined(BIRD_MEMO) && defined(BIRD_DELTA)
    if (key) {
        for (unsigned i=0;i<m->out_len[0];i+=4)
            __builtin_memcpy(key+inputs+i,work+m->out[0]+i,4);
        h->memo|=bit;
    }
#endif
    return 1;
}
