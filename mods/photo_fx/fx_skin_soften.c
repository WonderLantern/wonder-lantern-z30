/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * The skin_soften pixel code of the built-in feature (modules/skin_soften/skin_soften.c), compiled into
 * this mod unchanged: one source for both. Its own translation unit, because the
 * three payloads each define struct call, state enums and helpers of the same names.
 * O2 like the payload build (modules/skin_soften), for the per-row loops.
 */
#pragma GCC optimize ("O2")
#include "../../modules/skin_soften/skin_soften.c"
