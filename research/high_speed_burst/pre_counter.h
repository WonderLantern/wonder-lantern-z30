/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Render current/target on the LCD copy only, never on source YC. */
static void pre_draw(struct state *s,U y,U uv,U yp,U uvp) {
    static const unsigned short glyph[]={
        075557,026227,071747,071717,055711,074717,074757,071111,075757,075717,011244,0
    };
    U cap=s->pre.keep, now=LOAD(s->pre.ready);
    if (cap>30 || !cap || now>cap || yp<720 || uvp<720) return;
    U d[5]={now<10?11:now/10,now%10,10,cap<10?11:cap/10,cap%10};
    B *a=(B *)(uintptr_t)y+398*yp, *b=(B *)(uintptr_t)uv+199*uvp;
    INVALIDATE(a,24*yp);
    INVALIDATE(b,12*uvp);
    __asm__ volatile("dsb sy" ::: "memory");
    /* The fast finder bypasses the normal OpenVG clock. Draw its working
     * variant (stacked frames and dot) beside the count on this copy. */
    for (U i=0;i<24;i++) memset(a+i*yp+296,20,104);
    for (U i=0;i<12;i++) memset(b+i*uvp+296,128,104);
    for (U i=0;i<3;i++) {
        B *box=a+(3+3*i)*yp+299+3*i;
        for (U j=0;j<12;j++) {
            memset(box+j*yp,240,17);
            if (j>=2 && j<10) memset(box+j*yp+2,20,13);
        }
    }
    for (U j=0;j<6;j++) {
        U inset=(j==0 || j==5);
        memset(a+(12+j)*yp+311+inset,240,6-2*inset);
    }
    for (U i=0;i<5;i++) for (U j=0;j<15;j++)
        if (glyph[d[i]] & (1u<<(14-j)))
            for (U k=0;k<3;k++)
                memset(a+(4+3*(j/3)+k)*yp+328+i*14+3*(j%3),240,3);
    CLEAN_INVALIDATE(a,24*yp);
    CLEAN_INVALIDATE(b,12*uvp);
    __asm__ volatile("dsb sy" ::: "memory");
}
