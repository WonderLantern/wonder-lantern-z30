/*
 * The film_grain pixel code of the built-in feature (modules/film_grain/film_grain.c), compiled into
 * this mod unchanged: one source for both. Its own translation unit, because the
 * three payloads each define struct call, state enums and helpers of the same names.
 * O2 like the payload build (modules/film_grain), for the per-row loops.
 */
#pragma GCC optimize ("O2")
#include "../../modules/film_grain/film_grain.c"
