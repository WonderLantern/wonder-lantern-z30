/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Single-file AirDrop request bodies. HTTP, TLS and the choice of peer belong to the caller. */
#include "airdrop.h"

#define NAME_MAX_BYTES 63u
#define ODC_HEADER     76u
#define BLOCK_SIZE     32768u

struct plan {
    const char *type;
    uint32_t name_len, archive_len, upload_len;
};

static int letter(char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

static int digit(char c) {
    return c >= '0' && c <= '9';
}

static int extension(const char *s, const char *lower) {
    for (uint32_t i = 0; i < 3u; i++) {
        char c = s[i];
        if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
        if (c != lower[i]) return 0;
    }
    return 1;
}

/* Ask and Upload must agree on the same basename, relative path and file size.
 * Each odc name includes its NUL. There is no padding between odc members. */
static int make_plan(struct plan *p, const struct ad_file *file) {
    if (!file || !file->name || !file->size) return 0;
    const char *name = file->name;
    uint32_t n = 0;
    while (n <= NAME_MAX_BYTES && name[n]) n++;
    if (n < 5u || n > NAME_MAX_BYTES || name[n - 4u] != '.') return 0;
    for (uint32_t i = 0; i < n - 4u; i++) {
        char c = name[i];
        if (!letter(c) && !digit(c) && c != '_' && c != '-') return 0;
    }
    const char *ext = name + n - 3u;
    if (extension(ext, "jpg")) p->type = "public.jpeg";
    else if (extension(ext, "nef")) p->type = "com.nikon.raw-image";
    else if (extension(ext, "mov")) p->type = "com.apple.quicktime-movie";
    else if (extension(ext, "mp4")) p->type = "public.mpeg-4";
    else return 0;

    p->name_len = n;
    p->archive_len = file->size + ODC_HEADER + 2u + n + 1u + ODC_HEADER + sizeof("TRAILER!!!");
    if (p->archive_len < file->size) return 0;
    uint32_t blocks = 1u + (p->archive_len - 1u) / BLOCK_SIZE;
    p->upload_len = 10u + 5u * blocks + p->archive_len + 8u;
    return p->upload_len >= p->archive_len;
}

uint32_t ad_upload_size(const struct ad_file *file) {
    struct plan p;
    return make_plan(&p, file) ? p.upload_len : 0;
}

/* Single-file Ask has 26 objects, one-byte references and two-byte offsets.
 * Discover has only the empty dictionary. All strings fit in 8-bit lengths. */
struct plist {
    uint8_t *out;
    uint32_t cap, pos, count;
    uint16_t offsets[26];
};

static void byte(struct plist *p, uint8_t v) {
    if (p->pos < p->cap) p->out[p->pos] = v;
    p->pos++;
}

static void literal(struct plist *p, const char *s) {
    while (*s) byte(p, (uint8_t)*s++);
}

static void begin(struct plist *p, uint8_t *out, uint32_t cap) {
    p->out = out;
    p->cap = cap;
    p->pos = p->count = 0;
    literal(p, "bplist00");
}

static void object(struct plist *p, uint8_t marker) {
    p->offsets[p->count++] = (uint16_t)p->pos;
    byte(p, marker);
}

/* Each dict is followed by its key objects, then its value objects. */
static void dictionary(struct plist *p, uint32_t pairs) {
    object(p, 0xD0u | pairs);
    for (uint32_t i = 0; i < 2u * pairs; i++) byte(p, p->count + i);
}

static void string(struct plist *p, const char *s, int relative) {
    uint32_t n = 0;
    while (s[n]) n++;
    if (relative) n += 2u;
    if (n < 15u) object(p, 0x50u | n);
    else {
        object(p, 0x5Fu);
        byte(p, 0x10u);
        byte(p, n);
    }
    if (relative) literal(p, "./");
    literal(p, s);
}

static void big_endian(struct plist *p, uint32_t value, uint32_t width) {
    while (width) {
        width--;
        byte(p, width >= 4u ? 0u : value >> (8u * width));
    }
}

static uint32_t finish(struct plist *p) {
    uint32_t table = p->pos, width = table > 255u ? 2u : 1u;
    for (uint32_t i = 0; i < p->count; i++) big_endian(p, p->offsets[i], width);
    big_endian(p, 0, 6);
    byte(p, width);
    byte(p, 1);
    big_endian(p, p->count, 8);
    big_endian(p, 0, 8);
    big_endian(p, table, 8);
    return p->pos <= p->cap ? p->pos : 0;
}

uint32_t ad_discover(uint8_t *out, uint32_t cap) {
    struct plist p;
    if (!out) return 0;
    begin(&p, out, cap);
    dictionary(&p, 0);
    return finish(&p);
}

uint32_t ad_ask(uint8_t *out, uint32_t cap, const struct ad_file *file, const char *sender_id) {
    struct plan plan;
    struct plist p;
    if (!out || !sender_id || !make_plan(&plan, file)) return 0;
    for (uint32_t i = 0; i < 12u; i++) {
        char c = sender_id[i];
        if (!digit(c) && !(c >= 'a' && c <= 'f') && !(c >= 'A' && c <= 'F')) return 0;
    }
    if (sender_id[12]) return 0;

    begin(&p, out, cap);
    dictionary(&p, 7);
    string(&p, "BundleID", 0);
    string(&p, "ConvertMediaFormats", 0);
    string(&p, "Files", 0);
    string(&p, "Items", 0);
    string(&p, "SenderComputerName", 0);
    string(&p, "SenderID", 0);
    string(&p, "SenderModelName", 0);
    string(&p, "com.apple.finder", 0);
    object(&p, 0x08u);               /* false */
    object(&p, 0xA1u);
    byte(&p, 15);                    /* Files[0] */
    object(&p, 0xA0u);               /* empty Items */
    string(&p, "Nikon Z30", 0);
    string(&p, sender_id, 0);
    string(&p, "Nikon Z30", 0);

    dictionary(&p, 5);
    string(&p, "ConvertMediaFormats", 0);
    string(&p, "FileBomPath", 0);
    string(&p, "FileIsDirectory", 0);
    string(&p, "FileName", 0);
    string(&p, "FileType", 0);
    object(&p, 0x08u);
    string(&p, file->name, 1);
    object(&p, 0x08u);
    string(&p, file->name, 0);
    string(&p, plan.type, 0);
    return finish(&p);
}

/* gzip wraps one continuous POSIX odc archive. A DEFLATE block can span the
 * member header, multiple card reads and the end marker. */
struct stream {
    void *ctx;
    uint32_t remaining, block_left, crc;
};

static void little_endian(uint8_t *out, uint32_t n, uint32_t width) {
    for (uint32_t i = 0; i < width; i++) out[i] = (uint8_t)(n >> (8u * i));
}

static uint32_t crc_update(uint32_t crc, const uint8_t *data, uint32_t n) {
    /* Four bits per step of the reflected CRC-32 polynomial 0xEDB88320. */
    static const uint32_t table[16] = {
        0x00000000u, 0x1DB71064u, 0x3B6E20C8u, 0x26D930ACu,
        0x76DC4190u, 0x6B6B51F4u, 0x4DB26158u, 0x5005713Cu,
        0xEDB88320u, 0xF00F9344u, 0xD6D6A3E8u, 0xCB61B38Cu,
        0x9B64C2B0u, 0x86D3D2D4u, 0xA00AE278u, 0xBDBDF21Cu
    };
    while (n--) {
        crc ^= *data++;
        crc = (crc >> 4) ^ table[crc & 15u];
        crc = (crc >> 4) ^ table[crc & 15u];
    }
    return crc;
}

static int emit(struct stream *s, const uint8_t *data, uint32_t n) {
    if (n > s->remaining) return 0;
    while (n) {
        if (!s->block_left) {
            uint8_t header[5];
            s->block_left = s->remaining < BLOCK_SIZE ? s->remaining : BLOCK_SIZE;
            header[0] = s->remaining == s->block_left;  /* BFINAL, BTYPE=00 */
            little_endian(header + 1, s->block_left, 2);
            little_endian(header + 3, ~s->block_left, 2);
            if (ad_write(s->ctx, header, sizeof(header)) != 1) return 0;
        }
        uint32_t part = n < s->block_left ? n : s->block_left;
        s->crc = crc_update(s->crc, data, part);
        if (ad_write(s->ctx, data, part) != 1) return 0;
        data += part;
        n -= part;
        s->block_left -= part;
        s->remaining -= part;
    }
    return 1;
}

static void octal(uint8_t *out, uint32_t n, uint32_t width) {
    while (width) {
        out[--width] = '0' + (n & 7u);
        n >>= 3;
    }
}

static int member(struct stream *s, const struct ad_file *file, uint32_t name_len) {
    uint8_t b[ODC_HEADER + 2u + NAME_MAX_BYTES + 1u];
    const char *name = file ? file->name : "TRAILER!!!";
    uint32_t at = ODC_HEADER;
    for (uint32_t i = 0; i < ODC_HEADER; i++) b[i] = '0';
    octal(b, 070707u, 6);
    octal(b + 36, 1, 6);             /* nlink */
    if (file) {
        octal(b + 12, 1, 6);         /* inode */
        octal(b + 18, 0100644u, 6);
        octal(b + 65, file->size, 11);
        b[at++] = '.';
        b[at++] = '/';
    }
    for (uint32_t i = 0; i <= name_len; i++) b[at++] = (uint8_t)name[i];
    octal(b + 59, at - ODC_HEADER, 6);
    return emit(s, b, at);
}

int ad_upload(void *ctx, const struct ad_file *file, uint8_t *buf, uint32_t cap) {
    static const uint8_t gzip[10] = {0x1F, 0x8B, 8, 0, 0, 0, 0, 0, 0, 3};
    struct plan p;
    uint8_t tail[8];
    if (!buf || !make_plan(&p, file)) return 0;
    uint32_t skip = (0u - (__UINTPTR_TYPE__)buf) & 63u;
    if (skip >= cap || cap - skip < 64u) return 0;
    buf += skip;
    cap = (cap - skip) & ~63u;
    struct stream s = {ctx, p.archive_len, 0, 0xFFFFFFFFu};
    if (ad_write(ctx, gzip, sizeof(gzip)) != 1 || !member(&s, file, p.name_len)) return 0;
    uint32_t left = file->size;
    while (left) {
        uint32_t n = left < cap ? left : cap;
        if (ad_read(ctx, buf, n) != 1 || !emit(&s, buf, n)) return 0;
        left -= n;
    }
    if (!member(&s, 0, sizeof("TRAILER!!!") - 1u) || s.remaining || s.block_left) return 0;
    little_endian(tail, ~s.crc, 4);
    little_endian(tail + 4, p.archive_len, 4);
    return ad_write(ctx, tail, sizeof(tail)) == 1;
}
