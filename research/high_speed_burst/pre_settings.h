/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * An already latched and suppressed SW2 may still be physically held.
 * Retain the stock idle checks for all other inputs and new releases. */
static int pre_idle(struct state *s) {
    if (software_idle()) return 1;
    return LOAD(s->pre.stage)==PRE_DRAIN && s->pre.triggered && LOAD(s->pre.fire) &&
           !LOAD(s->pre.released) && !LOAD(s->new_photo) && !LOAD(s->native.errors) &&
           (word(SW,0)&BITS)==BITS && PHOTO_PHASE()==0u && (word(SW,0)&BITS)==BITS;
}
