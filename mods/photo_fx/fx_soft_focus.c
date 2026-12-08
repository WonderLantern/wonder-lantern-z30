/*
 * The soft_focus pixel code of the built-in feature (modules/soft_focus/soft_focus.c), compiled into
 * this mod unchanged: one source for both. Its own translation unit, because the
 * three payloads each define struct call, state enums and helpers of the same names.
 * O2 like the payload build (modules/soft_focus), for the per-row loops.
 */
#pragma GCC optimize ("O2")
#include "../../modules/soft_focus/soft_focus.c"
