/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef Z30_AIRDROP_H
#define Z30_AIRDROP_H
#include "crypto.h"  /* module integer types and HIDDEN */

struct ad_file {
    const char *name;  /* ASCII basename, up to 63 bytes including the extension */
    uint32_t size;
};

/* Binary plist bodies and gzip body length. Zero indicates invalid input or insufficient room. */
HIDDEN uint32_t ad_discover(uint8_t *out, uint32_t cap);
HIDDEN uint32_t ad_ask(uint8_t *out, uint32_t cap, const struct ad_file *file, const char *sender_id);
HIDDEN uint32_t ad_upload_size(const struct ad_file *file);

/* Keep the file descriptor and name unchanged from Ask until the upload completes.
 * Only call after acceptance. The scratch buffer must contain at least one complete
 * 64-byte cache line. An aligned 8192-byte buffer gives 8192-byte card reads. */
HIDDEN int ad_upload(void *ctx, const struct ad_file *file, uint8_t *buf, uint32_t cap);

/* Both callbacks must consume exactly n bytes before returning 1, or return 0 on failure. */
HIDDEN int ad_read(void *ctx, uint8_t *out, uint32_t n);
HIDDEN int ad_write(void *ctx, const uint8_t *data, uint32_t n);
#endif
