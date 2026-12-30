/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Scalar equivalents for host replay. qnn.h, qnn.c and bird_fuse.c are
 * included by kd_replay.py so all gating logic stays shared with the ARM build. */
#include <string.h>
#include <stdlib.h>
static int clip8(int x){return x<0?0:x>255?255:x;}
static uint32_t sat4(uint32_t x,uint32_t y,int sign){
    uint32_t r=0;
    for(int i=0;i<32;i+=8)
        r|=(uint32_t)clip8((int)((x>>i)&255)+sign*(int)((y>>i)&255))<<i;
    return r;
}
#define __uqadd8(a,b) sat4(a,b,1)
#define __uqsub8(a,b) sat4(a,b,-1)
#define __builtin_memcpy memcpy
static int __usada8(uint32_t a,uint32_t b,int s){
    for(int i=0;i<32;i+=8)s+=abs((int)((a>>i)&255)-(int)((b>>i)&255));
    return s;
}
static int __smlad(int a,int b,int c){return (short)a*(short)b+(a>>16)*(b>>16)+c;}
static int __uxtb16(uint32_t a){return a&0xff00ff;}
static int __sxtb16(uint32_t a){return (uint16_t)(int8_t)a+(int8_t)(a>>16)*65536;}
static uint8_t req(int acc,struct qnn_rq q){
    return clip8((int)(((int64_t)acc*q.m+4294967296LL*q.hi+q.lo)>>34));
}
void qnn_pw2(const uint8_t *a,const uint8_t *b,const int16_t *w,const struct qnn_rq *rq,
             uint8_t *oa,uint8_t *ob,uint32_t ic4,uint32_t oc2){
    for(unsigned i=0;i<oc2;i++){
        int a0=0,a1=0,b0=0,b1=0;
        for(unsigned j=0;j<ic4*4;j+=4,w+=8){
            a0+=a[j]*w[0]+a[j+2]*w[1]+a[j+1]*w[4]+a[j+3]*w[5];
            a1+=a[j]*w[2]+a[j+2]*w[3]+a[j+1]*w[6]+a[j+3]*w[7];
            b0+=b[j]*w[0]+b[j+2]*w[1]+b[j+1]*w[4]+b[j+3]*w[5];
            b1+=b[j]*w[2]+b[j+2]*w[3]+b[j+1]*w[6]+b[j+3]*w[7];
        }
        oa[2*i]=req(a0,rq[2*i]);oa[2*i+1]=req(a1,rq[2*i+1]);
        ob[2*i]=req(b0,rq[2*i]);ob[2*i+1]=req(b1,rq[2*i+1]);
    }
}
void qnn_dw4(const uint8_t *p,uint32_t dx,uint32_t dy,const int16_t *w,const struct qnn_rq *rq,
             uint8_t *out,uint32_t n4){
    for(unsigned i=0;i<4*n4;i++){
        int acc=0,k=i%4;
        for(int j=0;j<9;j++)acc+=p[i+j/3*dy+j%3*dx]*w[i/4*40+j/2*8+2*(k%2*2+k/2)+j%2];
        out[i]=req(acc,rq[i]);
    }
}
#ifdef BIRD_COLLECT
static __declspec(thread) uint32_t *capture;
#endif
// INSERT_IMPLEMENTATION
__declspec(dllexport) void replay(int n,const struct qnn_model *net,const struct qnn_model *eye,
 const uint8_t *images,const uint8_t *maps,uint32_t *res){
    int i;
#ifdef BIRD_FLOW
    struct flow_state saved={0};
    #pragma omp parallel for num_threads(8) if(res[122]==0)
#else
    #pragma omp parallel for num_threads(8)
#endif
    for(i=0;i<n;++i){
        struct bird_state state;
        uint8_t arena[180000],aux[30000];
        struct bird_out out={0};
        B=&state;
        B->arena=arena; B->eye_arena=aux; B->model=net; B->eye=eye;
        memcpy(B->then,images+i*71680,71680);
#ifdef BIRD_COLLECT
        uint32_t *w=res+424*i;
        capture=w+128;
#else
        uint32_t *w=res+128*i;
#endif
        if(maps){
#ifdef BIRD_KD_GUARD
            const uint8_t *v=maps+i*(1470*12+1120*40+280*24);
            memcpy(arena+net->op[32].out,v+1470*12+1120*20+280*24,1120*20);
#else
            const uint8_t *v=maps+i*(1470*12+1120*20+280*24);
#endif
            memcpy(arena+net->out[0],v,1120*12);v+=1120*12;
            memcpy(arena+net->out[1],v,280*12);v+=280*12;
            memcpy(arena+net->rsv,v,70*12);v+=70*12;
            memcpy(arena+net->op[34].in,v,1120*20);v+=1120*20;
            memcpy(arena+net->op[35].in,v,280*24);
        }else{
            memcpy(arena+net->input,B->then,71680);
            qnn_run(net,arena,0,net->nops);
        }
#ifdef BIRD_FLOW
        if(w[122]) state.flow=saved;
        else memset(&state.flow,0,sizeof(state.flow));
        state.flow.input=w[120];state.flow.af=w[121];
#endif
        w[1]=0x92c0;w[25]=qnn_hash(net,arena);
        w[29]=decode_birds();
        refine_birds(w[29],&out);
#ifdef BIRD_FLOW
        if(w[122]) saved=state.flow;
        memcpy(w+80,out.trace,16);
#endif
        w[30]=out.n;
#ifdef BIRD_P2
        memcpy(w+36,out.p2,16);
#endif
        memcpy(w+40,out.det,32*out.n);
#ifdef BIRD_RANK
        memcpy(w+72,out.rank,32);
#endif
    }
}
