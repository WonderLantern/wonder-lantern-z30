/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Resolve ambiguous eye peaks after a rejected frontal head. Save only
 * sparse pupil positions before running the ordered net in the same arena. */
#ifdef BIRD_ZOOM
/* Two independent 48px networks agreed at the wide scale. Verify the
 * midpoint again on a tighter, ordered crop without a third 48px pass. */
static int stereo_zoom(const struct bird_cand *c, struct peak_point p, struct peak_point q)
{
    const struct qnn_model *m=(const struct qnn_model *)pair_net;
    int cx=(p.x+q.x)/2,cy=(p.y+q.y)/2,span=c->hs*9/8;
    b_scale_from_then(B->then,c->hcx+cx,c->hcy+cy,span,B->eye_arena+m->input,32);
    verify_run(m,B->eye_arena,1,0);
    const uint8_t *v=B->eye_arena+m->out[0];
    int a=32,b=32,left=0,right=0,radius=c->hs/12;
    for (int i=0;i<64;++i) {
        a+=v[i*8+3]; b+=v[i*8+7];
        if (v[i*8]>=114) {
            struct peak_point l=pair_xy(v,i,span);
            int dx=cx+l.x-p.x,dy=cy+l.y-p.y;
            if (dx*dx+dy*dy<=radius*radius) left=b_max(left,v[8*i]);
        }
        if (v[i*8+4]>=114) {
            struct peak_point r=pair_xy(v+4,i,span);
            int dx=cx+r.x-q.x,dy=cy+r.y-q.y;
            if (dx*dx+dy*dy<=radius*radius) right=b_max(right,v[8*i+4]);
        }
    }
#ifdef FLOW_HOST
    B->hybrid.experiment[3]=1;
#endif
    a/=64; b/=64;
    return a>=148 && b>=130 && a+b>=294 && left && right && left+right>=240;
}
#endif

static int stereo_check(struct bird_out *o, int previous, const struct bird_cand *c, int quick)
{
#ifndef BIRD_ZOOM
    (void)quick;
#endif
    int size=c->hs, span=size*3/2;
    const uint8_t *v=B->eye_arena+((const struct qnn_model *)peak_net)->out[0];
    struct { int16_t x,y; uint8_t score; } points[16];
    int n=0, s=72, t=72;
    for (int i=0;i<144;++i) {
        s+=v[8*i+3]; t+=v[8*i+7];
        if (v[8*i]<107) continue;
        if (n==16) return 0;
        struct peak_point p=peak_position(v,i,span);
        points[n].x=p.x; points[n].y=p.y; points[n++].score=v[8*i];
    }
    s/=144; t/=144;
    if (n<2 || s<142 || t<121 || s+t<272) return 0;
    /* A weak proposal also needs a confident independent bird score. */
    if (c->score<120 && s<162) return 0;
    const struct qnn_model *m=(const struct qnn_model *)stereo_net;
    b_scale_from_then(B->then,c->hcx,c->hcy,span,B->eye_arena+m->input,48);
    verify_run(m,B->eye_arena,3,0);
#ifdef FLOW_HOST
    B->hybrid.research[6]+=16;
#endif
    const uint8_t *a=B->eye_arena+m->out[0];
    int l=0,r=0,bird=72,pose=72;
    for (int i=0;i<144;++i) {
        if (a[i*8]>a[l*8]) l=i;
        if (a[i*8+4]>a[r*8+4]) r=i;
        bird+=a[i*8+3]; pose+=a[i*8+7];
    }
    bird/=144; pose/=144;
    if (bird<148 || pose<130 || bird+pose<294 || a[l*8]<113 || a[r*8+4]<113) return 0;
    struct peak_point p=peak_position(a,l,span), q=peak_position(a+4,r,span);
    int width=q.x-p.x, tilt=q.y-p.y, u=p.x+q.x, w=p.y+q.y;
    if (width*100<10*span || width*100>43*span || 8*b_max(tilt,-tilt)>span ||
        4*(u*u+w*w)>span*span) return 0;
    int left=0,right=0,radius=b_min(size/12,width/3);
    for (int i=0;i<n;++i) {
        int x=points[i].x-p.x, y=points[i].y-p.y;
        if (x*x+y*y<=radius*radius) left=b_max(left,points[i].score);
        x=points[i].x-q.x; y=points[i].y-q.y;
        if (x*x+y*y<=radius*radius) right=b_max(right,points[i].score);
    }
    if (!left || !right || left+right<228 || s+t+bird+pose<590) return 0;
    int first_left=left>=right;
#ifdef FLOW_HOST
    unsigned original=B->hybrid.front[0];
    B->hybrid.research[6]+=8;
#endif
    int confirmed;
#ifdef BIRD_ZOOM
    if (quick) confirmed=stereo_zoom(c,p,q);
    else
#endif
        confirmed=peak_repeat(c->hcx,c->hcy,size,first_left?p:q,first_left?q:p,1,0);
#ifdef FLOW_HOST
    B->hybrid.front[0]=original;
#endif
    if (!confirmed) return 0;
#ifdef FLOW_HOST
    B->hybrid.research[6]+=32;
#endif
    return pair_accept(o,previous,c,p,q,first_left,s);
}
