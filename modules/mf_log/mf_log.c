/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * MF07. One display worker, no camera calls during sampling. */
#include <stdint.h>
typedef uint32_t u32;
typedef volatile u32 vu;
#define W(a) (*(vu *)(uintptr_t)(a))
#define H(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define B(a) (*(volatile uint8_t *)(uintptr_t)(a))
#define M 0xC21A23C0u
#define LCD 0x20144000u
#define MAGIC 0x3730464du
#define FENCE() __asm__ volatile("dmb ish" ::: "memory")
enum { CAP = 3072, WORDS = 256 };
struct state {
    vu magic, count, last, calls, capacity, bytes, version, spare;
    vu *pool;
    vu generation, af_ms, af_d, af_grade;
    vu ui, drawn, posted, painted;
    u32 peak, smooth, seen, hits, previous, cell;
    vu af_frame, downstream_seq, downstream[23];
    u32 legacy, vote_gen, votes, confirms, vote_cell;
    vu grid[191], scratch[64];
    u32 saved;
    vu windows, styles, green, last_style;

};
_Static_assert(sizeof(struct state)==1252, "MF07 state");
#define ALLOC ((u32 (*)(u32,u32))0x10211F4Du)

static void init(struct state *s) {
    if (s->pool) return;
    u32 p=ALLOC(CAP*WORDS*4,0);
    if (!p || (p&3)) return;
    s->pool=(vu *)p;
    s->capacity=CAP;
    s->bytes=WORDS*4;
    s->version=7;
    FENCE();
    s->magic=MAGIC;
}

/* Approximate cell centres from af_tracker v48. Return zero outside the
 * visible plane. Leave room for the 64 px brackets and the filter halo. */
static u32 centre(u32 cell) {
    u32 x=cell&65535, y=cell>>16;
    if (x>24 || y>10) return 0;
    x=(552+248*x)*720/5568;
    y=(552+326*7*((int)y-1)/8)*480/3712;
    if (x<32 || x>688 || y<32 || y>448) return 0;
    return x|(y<<10);
}

/* Same display plane and RAM windows as af_tracker. Fixed 48x48 local LCD region,
 * sampled every other pixel. No image data is retained. */
static int fits(u32 p,u32 n,u32 lo,u32 hi) { return p>=lo && p<=hi-n; }
// AF worker only. Called between odd and even generations after the
// original measurement finalizer. Publish no pointers or uninitialized slots.
static int af_ram(u32 p, u32 size) {
    return !(p&3) && fits(p,size,0xc1800000u,0xce9e0000u);
}

__attribute__((used,noinline))
void snapshot_grid(struct state *s) {
    vu *g=s->grid;
    u32 t=W(0xc1885218u), recipe=W(0xc188521cu);
    for(u32 j=0;j<191;j++) g[j]=0;
    if (!af_ram(t,0xb240)) return;
    g[0]=1;
    g[1]=H(t+4);
    g[2]=H(t+0x76cc);
    if (af_ram(recipe,0x1b0)) {
        g[0]|=2;
        g[3]=W(recipe+0x1a8);
        g[4]=W(recipe+0x1ac);
        g[5]=W(recipe+0x78);
        g[6]=W(recipe+0x80);
        g[7]=W(recipe+0x10);
    }
    // Use the unused A[25..49] slots only for small grids. No source pointers exported.
    if (g[1]<=25 && recipe==0xc2192384u && t==0xc2193628u) {
        const u32 ctx=0xc2192380u, f=ctx+0x11d8, q=ctx+0x10224;
        g[19]=7;
        g[70]=s->windows; g[71]=s->styles; g[72]=s->green; g[73]=s->last_style;
        g[74]=W(f+8); g[75]=W(f+12); g[76]=W(f+0x18); g[77]=W(f+0x1c);
        g[78]=W(f+0x38); g[79]=W(M+0xb8);
        for(u32 j=0;j<4;j++) {
            g[80+j]=W(recipe+0x1bc+4*j);
            u32 a=M+0x92+4*j;
            g[84+j]=H(a)|((u32)H(a+2)<<16);
        }
        for(u32 j=0;j<2;j++) {
            u32 id=g[3+j], src=q+0x350c*j;
            if(id<4) {
                g[88+2*j]=W(0xc21b79c4u+8*id);
                g[89+2*j]=W(0xc21b79c8u+8*id);
            }
            g[92+j]=H(src);
            if(H(src)) {
                g[94+2*j]=W(src+4);
                g[95+2*j]=W(src+0x10);
            }
        }
        for(u32 j=0;j<15;j++) g[98+j]=W(ctx+0x125c+4*j);
        if(g[1]) {g[113]=W(t+0x1f8);g[114]=W(t+0x204);}
    }
    g[8]=W(M+0xa8);
    g[9]=W(M+0xac);
    g[10]=W(M+0x178);
    g[11]=W(M+0x17c);
    for(u32 bank=0;bank<2;bank++) {
        u32 grid=g[3+bank], n=g[1+bank];
        if ((g[0]&2) && grid<4) {
            g[12+3*bank]=W(0xc21b7994u+4*grid);
            g[13+3*bank]=W(0xc21b79a4u+8*grid);
            g[14+3*bank]=W(0xc21b79e4u+4*grid);
        }
        if(n>(bank?25u:50u)) {g[0]|=4u<<bank;continue;}
        for(u32 j=0;j<n;j++) {
            u32 a=(bank?0xc21b7674u:0xc21b7354u)+16*j;
            u32 p=t+(bank?0x76d8u:0x10u)+0x260*j;
            u32 xy=W(a), x=xy&65535, y=xy>>16;
            u32 k=W(a+8), prior=W(a+12), q=W(p+4);
            u32 idx=(bank?50u:0u)+j;
            u32 flags=(W(p+0x1e8)!=xy) | ((x>255 || y>255)<<1) |
                      ((k>3 || prior>3 || q>3)<<2) | ((W(p)==0x7fffffffu)<<3);
            g[20+2*idx]=(x&255)|((y&255)<<8)|((k&15)<<16)|((prior&15)<<20)|((q&15)<<24)|(flags<<28);
            g[21+2*idx]=W(a+4);
            // Distinguish invalid-coordinate sentinels from ordinary grid cells.
            g[170+idx/4]|=((u32)(x==65535) | ((u32)(y==65535)<<1))<<((idx%4)*8);
        }
    }
}

static void scores(vu *r) {
    if (W(LCD+0x204)!=((480u<<16)|720u)) return;
    u32 slot=(W(LCD+0x260)>>8)&3, pitch=W(LCD+0x240), y=W(LCD+0x210+4*slot);
    if (pitch<720 || pitch>2048 || ((pitch|y)&3)) return;
    u32 n=pitch*480;
    if (!(fits(y,n,0xC0000000,0xCE9E0000) || fits(y,n,0xCEA00000,0xD4DCB400) ||
          fits(y,n,0xD4E00000,0xE55E8000) || fits(y,n,0xE5600000,0xFF8EB400))) return;
    u32 light=0, energy=0, squares=0, gradient=0, clipped=0, fingerprint=0;
    u32 pos=centre(r[16]);
    if (!pos) return;
    u32 top=(pos>>10)-24, left=(pos&1023)-24;
    for (u32 row=top;row<top+48;row+=2) {
        u32 p=y+pitch*row+left;
        for (u32 x=0;x<48;x+=2,p+=2) {
            int v=B(p), a=B(p-1), b=B(p+1), c=B(p-pitch), d=B(p+pitch);
            int lap=4*v-a-b-c-d;
            energy+=(u32)(lap*lap);
            gradient+=(u32)((a-b)*(a-b)+(c-d)*(c-d));
            light+=v;
            squares+=v*v;
            clipped+=(v<=4 || v>=251);
            fingerprint=fingerprint*33u+(u32)v;
        }
    }
    r[23]=gradient; r[24]=squares; r[25]=energy; r[26]=light;
    r[27]=clipped; r[28]=fingerprint;
    if (((W(LCD+0x260)>>8)&3)==slot && W(LCD+0x210+4*slot)==y && W(LCD+0x240)==pitch)
        r[22]=slot+1;
}

/* UI low byte: hidden, unavailable, near, confirmed, 6 strong then 6 weak arrows.
 * High byte: 0..12 local sharpness. Never count a repeated AF publication twice. */
__attribute__((used,noinline))
void guide(struct state *s, vu *r) {
    u32 ui=0, now=r[1], old=s->legacy & 255;
    u32 elapsed=now-s->previous;
    if (elapsed>120 || !old || s->cell!=r[16]) {
        s->peak=s->smooth=s->hits=s->seen=0;
        old=0;
    }
    s->previous=now;
    s->cell=r[16];
    if ((r[2]&0xffff00ff) || (r[30]&3)) goto publish;
    u32 pos=centre(r[16]);
    if (!pos || !r[22]) {
        s->hits=s->smooth=s->peak=0;
        ui=1;
        goto publish;
    }
    u32 e=r[25]/576, g=r[23]/576;
    u32 score=e+g;
    s->smooth=old ? (s->smooth+score)/2 : score;
    // Half-life about 1.1 seconds regardless of the display sampling rate.
    u32 peak=s->peak-((s->peak*elapsed)>>11)*5/4;
    if (peak<480) peak=480;
    if (peak<s->smooth) peak=s->smooth;
    s->peak=peak;
    ui=((12*s->smooth+peak/2)/peak)<<8;
    u32 d=r[12], q=r[5], gen=r[9];
    if (r[29] || !gen || now-r[10]>85 || r[15]!=d || r[20]!=q ||
        q>2 || d==0x7fffffff || !r[21] || r[19]>2 || r[18]!=d ||
        r[11]!=r[16] || r[17]!=r[16]) {
        s->hits=0;
        ui|=1;
        goto publish;
    }
    u32 neg=d>>31, mag=neg ? 0u-d : d;
    u32 fresh=gen!=s->seen;
    s->seen=gen;
    if (mag>(old==3 ? 22000u : 17000u)) {
        s->hits=0;
        ui|=4+6*(q==2)+3*neg+(mag>70000)+(mag>200000);
    } else {
        u32 sharp=e>=100 && g>=140 && r[27]<120 &&
            100*s->smooth>=peak*(old==3 ? 65u : q==2 ? 85u : 75u);
        if (!sharp) s->hits=0;
        else if (fresh && s->hits<3) s->hits++;
        ui|=(sharp && (old==3 || s->hits>=(q==2 ? 3u : 2u))) ? 3 : 2;
    }
publish:
    r[4]=ui;
    FENCE();
    s->legacy=ui;
}

// Keep the old guide isolated. Only a matched successful native verdict
// can confirm focus. The progress bar remains independent of the verdict.
__attribute__((used,noinline))
void native_guide(struct state *s, vu *r) {
    u32 legacy=r[4]&255, ui=r[4]&0xf00, gen=r[9], d=r[12], q=r[5];
    r[28]=legacy;
    u32 mag=(d>>31)?0u-d:d;
    if (legacy<2 || !r[36] || (r[36]&1) || r[36]!=r[60] ||
        gen!=r[37] || gen!=r[61] || r[31]!=r[38] || r[31]!=r[62] ||
        r[39] || !r[43] || r[51] || r[44]!=d || r[45]!=q || r[52]!=d) {
        s->votes=s->confirms=s->vote_gen=0;
        ui|=legacy?1:0;
    } else {
        if (r[16]!=s->vote_cell || (gen!=s->vote_gen && gen-s->vote_gen!=2)) {
            s->votes=s->confirms=0;
        }
        s->vote_cell=r[16];
        u32 limit=q==2?17000u:9400u;
        u32 vote=mag<=limit?0u:((d>>31)?2u:1u);
        u32 pass=r[43]==2 && r[53]==1 && r[41]==1 && q<2 && r[47]==1 && mag<=9400;
        if (!pass) s->confirms=0;
        if (gen!=s->vote_gen) {
            s->vote_gen=gen;
            s->votes=((s->votes<<2)|vote)&1023;
            if (pass && s->confirms<2) s->confirms++;
        }
        if (pass && s->confirms>=2) ui|=3;
        else if (!vote) ui|=2;
        else {
            u32 agree=0;
            for (u32 i=0;i<5;i++) agree+=((s->votes>>(2*i))&3)==vote;
            ui|=agree>=4 ? 4+6*(q==2)+3*(vote==2)+(mag>70000)+(mag>200000) : 1;
        }
    }
    r[4]=ui;
    FENCE();
    s->ui=ui;
}

__attribute__((section(".text.entry"),used))
void mf_log(struct state *s,u32 start) {
    if (start) { init(s); return; }
    if (s->magic!=MAGIC) return;
    FENCE();
    s->calls++;
    u32 now=W(0xC18EB098), phase=B(0xC181F6FC);
    if (now-s->last<14 || B(0xC18292AC) || phase-1>1) return;
    s->last=now;
    u32 i=s->count;
    vu *r=s->scratch;
    r[0]=0;
    FENCE();
    r[1]=now;
    r[2]=B(0xC237C7F9)|(phase<<8)|((u32)H(0xC2502438)<<16);
    r[3]=W(0xC237F680);
    r[4]=W(M+0x18);
    r[5]=W(M);
    r[6]=W(M+4);
    r[7]=W(M+8);
    r[8]=W(M+12);
    // Nonblocking snapshot. An odd generation means AF is publishing.
    r[9]=s->generation;
    FENCE();
    r[10]=s->af_ms;
    r[15]=s->af_d;
    r[11]=W(M+0x50);
    r[12]=W(M+0x54);
    r[13]=H(M+0x60);
    r[14]=W(M+0x64);
    r[16]=H(M+0x7e)|((u32)H(M+0x80)<<16);
    for(u32 j=17;j<29;j++) r[j]=0;
    if(r[14]<=1 && r[13]<(r[14]?50u:25u)) {
        u32 a=(r[14]?0xC21B7354u:0xC21B7674u)+16*r[13];
        for(u32 j=0;j<3;j++) r[17+j]=W(a+4*j);
        r[21]=1;
    }
    r[20]=s->af_grade;
    FENCE();
    r[29]=(W(M+0x18)!=r[4]) | ((W(M+0x54)!=r[12])<<1) |
          ((H(M+0x60)!=r[13])<<2) | ((W(M+0x64)!=r[14])<<3) |
          ((W(M)!=r[5])<<4) | ((W(M+4)!=r[6])<<5) |
          (((r[9]&1) || s->generation!=r[9])<<6);
    r[30]=(W(0xC2016904)!=0) | ((W(0xC20168F8)!=0)<<1) | ((u32)B(0xC1808758)<<8);
    if (!(r[30]&3)) scores(r);

    // Take both snapshots without waiting on AF.
    const u32 ctx=0xC2192380u;
    r[31]=s->af_frame;
    r[32]=W(ctx+0x128c);
    r[33]=W(ctx+0xc);
    r[34]=W(ctx+0x38);
    r[35]=W(M-4);
    r[36]=s->downstream_seq;
    FENCE();
    for (u32 j=0;j<23;j++) r[37+j]=s->downstream[j];
    FENCE();
    r[60]=s->downstream_seq;
    r[61]=s->generation;
    r[62]=W(ctx+0x2b8);
    guide(s,r);
    native_guide(s,r);
    // Render every display tick. Store one copy per AF update, including no-point frames.
    if(r[9] && r[9]==s->saved) return;
    vu *out=s->pool+(i%CAP)*WORDS;
    out[0]=0;
    FENCE();
    for (u32 j=1;j<63;j++) out[j]=r[j];
    for (u32 j=0;j<191;j++) out[64+j]=s->grid[j];
    FENCE();
    out[63]=s->generation;
    if (!(r[9]&1) && r[9]==out[63] && !r[29]) s->saved=r[9];
    out[255]=i+1;
    FENCE();
    out[0]=i+1;
    FENCE();
    s->count=i+1;
}
