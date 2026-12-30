/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "quickshare.h"

#define KEEP_ALIVE_MS   10000u
#define P256_SHA512     100u
#define ASK_MS          1000u           /* then ask for a network: phones did not offer one by themselves */
#define OFFER_MS        20000u
#define JOIN_ATTEMPTS   3u
#define LEAVE_MS        15000u
#define FINISH_MS       30000u

/* OfflineFrame kinds, and the kinds of the sharing frames inside. */
enum { CONNECTION_REQUEST = 1, CONNECTION_RESPONSE = 2, PAYLOAD = 3, UPGRADE = 4, KEEP_ALIVE = 5, DISCONNECTION = 6 };
enum { INTRODUCTION = 1, RESPONSE = 2, PAIRED_ENCRYPTION = 3, PAIRED_RESULT = 4, CANCEL = 6 };
enum { HOTSPOT = 3, WIFI_DIRECT = 8 };
/* Upgrade frames. */
enum { PATH_AVAILABLE = 1, LAST_WRITE = 2, SAFE_TO_CLOSE = 3, INTRODUCE = 4, UPGRADE_FAILURE = 5, INTRODUCE_ACK = 6, PATH_REQUEST = 7 };

struct span {
    const uint8_t *p;
    uint32_t n;
};

static void copy_bytes(uint8_t *to, const uint8_t *from, uint32_t size) {
    for (uint32_t i = 0; i < size; ++i) to[i] = from[i];
}

static uint32_t length(const char *text) {
    uint32_t n = 0;
    while (text[n]) ++n;
    return n;
}

static int fail(struct quickshare *q, const char *text, int32_t number) {
    link_note(q->link, QS_FAIL, (uint32_t)number, q->received);
    link_say(q->link, text, number, 1);
    return -1;
}

static void draw(struct quickshare *q, uint8_t *out, uint32_t size) {
    uint8_t block[32];
    for (uint32_t i = 0; i < size; ++i) {
        if (!(i & 31u)) {
            struct sha256 c;
            ++q->drawn;
            sha256_start(&c);
            sha256_add(&c, q->seed, 32);
            sha256_add(&c, &q->drawn, 4);
            sha256_end(&c, block);
        }
        out[i] = block[i & 31u];
    }
}

/* ---- reading protobuf */

static int varint(struct span *in, uint64_t *value) {
    *value = 0;
    for (uint32_t shift = 0; in->n && shift < 64u; shift += 7u) {
        uint8_t b = *in->p++;
        --in->n;
        *value |= (uint64_t)(b & 0x7Fu) << shift;
        if (b < 0x80u) return 1;
    }
    return 0;
}

/* The last field with this number: 1 a number, 2 bytes, 0 there is none or the message is broken. */
static int find(struct span in, uint32_t number, struct span *bytes, uint64_t *value) {
    int found = 0;
    while (in.n) {
        uint64_t key, v = 0;
        uint32_t size = 0, kind;
        if (!varint(&in, &key)) return 0;
        kind = (uint32_t)key & 7u;
        if (kind == 0u) {
            if (!varint(&in, &v)) return 0;
        } else {
            if (kind == 1u) size = 8;
            else if (kind == 5u) size = 4;
            else if (kind != 2u || !varint(&in, &v) || v > in.n) return 0;
            else size = (uint32_t)v;
            if (size > in.n) return 0;
        }
        if (key >> 3 == number) {
            found = kind == 0u ? 1 : 2;
            *value = v;
            bytes->p = in.p;
            bytes->n = size;
        }
        in.p += size;
        in.n -= size;
    }
    return found;
}

/* A field inside fields: path 0x243 is field 3 of field 4 of field 2. */
static int follow(struct span in, uint32_t path, struct span *bytes, uint64_t *value) {
    uint32_t shift = 28;
    while (shift && !(path >> shift & 15u)) shift -= 4u;
    for (;; shift -= 4u) {
        int kind = find(in, path >> shift & 15u, bytes, value);
        if (!shift || kind != 2) return shift ? 0 : kind;
        in = *bytes;
    }
}

static struct span bytes_at(struct span in, uint32_t path) {
    struct span out = {0, 0}, none = {0, 0};
    uint64_t value;
    return follow(in, path, &out, &value) == 2 ? out : none;
}

static uint64_t number_at(struct span in, uint32_t path) {
    struct span bytes;
    uint64_t value = 0;
    return follow(in, path, &bytes, &value) == 1 ? value : 0u;
}

/* ---- building protobuf: from the last field to the first, so that every length is known */

static void begin(struct quickshare *q) {
    q->at = q->end = QS_OUT_MAX - QS_TAIL;
}

static void raw(struct quickshare *q, const uint8_t *data, uint32_t size) {
    q->at -= size;
    copy_bytes(q->out + q->at, data, size);
}

static void put_varint(struct quickshare *q, uint64_t value) {
    uint8_t digits[10];
    uint32_t n = 0;
    do {
        digits[n] = (uint8_t)((value & 0x7Fu) | (value > 0x7Fu ? 0x80u : 0u));
        value >>= 7;
        ++n;
    } while (value);
    raw(q, digits, n);
}

static void put_number(struct quickshare *q, uint32_t field, uint64_t value) {
    put_varint(q, value);
    put_varint(q, field << 3);
}

/* Everything built since the message ended at end becomes one field. */
static void wrap(struct quickshare *q, uint32_t field, uint32_t end) {
    put_varint(q, end - q->at);
    put_varint(q, field << 3 | 2u);
}

static void put_bytes(struct quickshare *q, uint32_t field, const uint8_t *data, uint32_t size) {
    raw(q, data, size);
    wrap(q, field, q->at + size);
}

static void put_random(struct quickshare *q, uint32_t field, uint32_t size) {
    q->at -= size;
    draw(q, q->out + q->at, size);
    wrap(q, field, q->at + size);
}

/* OfflineFrame and the sharing Frame look alike: version 1, then kind and its content. */
static void wrap_frame(struct quickshare *q, uint32_t kind, uint32_t field) {
    if (field) wrap(q, field, q->end);
    put_number(q, 1, kind);
    wrap(q, 2, q->end);
    put_number(q, 1, 1);
}

/* ---- frames */

static int send_out(struct quickshare *q) {
    uint32_t size = q->end - q->at;
    uint8_t head[4] = {(uint8_t)(size >> 24), (uint8_t)(size >> 16), (uint8_t)(size >> 8), (uint8_t)size};
    raw(q, head, 4);
    if (!q->quiet) link_note(q->link, QS_OUT, q->sent, size);
    q->last_send = link_now();
    if (link_send(q->link, q->wire, q->out + q->at, size + 4u)) return 0;
    return fail(q, "Fail: send", (int32_t)q->sent);
}

static void sign(const uint8_t key[32], const uint8_t *data, uint32_t size, uint8_t out[32]) {
    struct hmac c;
    hmac_start(&c, key, 32);
    sha256_add(&c.inner, data, size);
    hmac_end(&c, out);
}

static int send_sealed(struct quickshare *q) {
    uint8_t iv[16];
    uint32_t pad, header, size;
    wrap(q, 1, q->end);
    /* The sequence number is the field behind the frame. */
    size = q->end - q->at;
    ++q->sent;
    q->end = q->at + size;
    {
        uint8_t field[6] = {2u << 3};
        uint32_t n = 1, v = q->sent;
        for (; v > 0x7Fu; v >>= 7) field[n++] = (uint8_t)(v | 0x80u);
        field[n++] = (uint8_t)v;
        copy_bytes(q->out + q->end, field, n);
        q->end += n;
    }
    pad = 16u - ((q->end - q->at) & 15u);
    for (uint32_t i = 0; i < pad; ++i) q->out[q->end++] = (uint8_t)pad;
    draw(q, iv, 16);
    aes256_cbc(&q->send_aes, iv, q->out + q->at, q->end - q->at, 1);
    wrap(q, 2, q->end);
    header = q->at;
    put_number(q, 2, 1);                /* metadata: kind 13, version 1 */
    put_number(q, 1, 13);
    wrap(q, 6, header);
    put_bytes(q, 5, iv, 16);
    put_number(q, 2, 2);                /* AES-256-CBC */
    put_number(q, 1, 1);                /* HMAC-SHA256 */
    wrap(q, 1, header);
    q->out[q->end] = 2u << 3 | 2u;
    q->out[q->end + 1u] = 32;
    sign(q->send_mac, q->out + q->at, q->end - q->at, q->out + q->end + 2u);
    wrap(q, 1, q->end);
    q->end += 34u;
    return send_out(q);
}

static int send_frame(struct quickshare *q) {
    return q->plain ? send_out(q) : send_sealed(q);
}

/* What lies in out goes as one piece of a payload; kind 1 bytes, 2 a file. */
static int send_piece(struct quickshare *q, uint64_t id, uint32_t kind, uint32_t total, uint32_t offset, uint32_t last) {
    uint32_t header;
    if (q->at != q->end) wrap(q, 3, q->end);
    put_number(q, 2, offset);
    put_number(q, 1, last);
    wrap(q, 3, q->end);
    header = q->at;
    put_number(q, 4, 0);
    put_number(q, 3, total);
    put_number(q, 2, kind);
    put_number(q, 1, id);
    wrap(q, 2, header);
    put_number(q, 1, 1);
    wrap_frame(q, PAYLOAD, 4);
    return send_frame(q);
}

/* The sharing frame in out goes as one payload: its bytes, then an empty last piece. */
static int send_sharing(struct quickshare *q, uint32_t kind, uint32_t field) {
    uint64_t id;
    uint32_t total;
    draw(q, (uint8_t *)&id, 8);
    id = (id >> 1) | 1u;
    wrap_frame(q, kind, field);
    total = q->end - q->at;
    if (send_piece(q, id, 1, total, 0, 0) < 0) return -1;
    begin(q);
    return send_piece(q, id, 1, total, total, 1);
}

static int keep_alive(struct quickshare *q, uint32_t answer) {
    begin(q);
    put_number(q, 1, answer);
    wrap_frame(q, KEEP_ALIVE, 6);
    return send_frame(q);
}

/* An upgrade frame; what belongs to the event is already in out. */
static void wrap_upgrade(struct quickshare *q, uint32_t event) {
    put_number(q, 1, event);
    wrap_frame(q, UPGRADE, 5);
}

/* Turns the last offer down; the phone then tries another network or stays. */
static int refuse(struct quickshare *q) {
    begin(q);
    put_bytes(q, 2, q->offer, q->offer_size);
    q->offer_size = 0;
    wrap_upgrade(q, UPGRADE_FAILURE);
    return send_frame(q);
}

/* The next frame: 1 there is one, 0 none in time, -1 failed. */
static int read_frame(struct quickshare *q, uint32_t timeout, struct span *out) {
    uint32_t start = link_now(), size;
    q->have -= q->used;
    for (uint32_t i = 0; i < q->have; ++i) q->frame[i] = q->frame[i + q->used];
    q->used = 0;
    for (;;) {
        int got;
        if (q->have >= 4u) {
            size = (uint32_t)q->frame[0] << 24 | (uint32_t)q->frame[1] << 16 | (uint32_t)q->frame[2] << 8 | q->frame[3];
            if (!size || size > QS_FRAME_MAX) return fail(q, "Fail: frame", (int32_t)size);
            if (q->have >= 4u + size) break;
        }
        got = link_receive(q->link, q->wire, q->frame + q->have, sizeof(q->frame) - q->have);
        if (got < 0) {
            q->over = 1;
            return fail(q, "Phone closed", (int32_t)q->received);
        }
        q->have += (uint32_t)got;
        if (got) continue;
        if (link_now() - start >= timeout) return 0;
        link_nap(20);
    }
    q->used = 4u + size;
    out->p = q->frame + 4;
    out->n = size;
    link_note(q->link, QS_IN, q->received, size);
    return 1;
}

/* Decrypts in place; returns the frame inside, empty when anything is wrong. */
static struct span unseal(struct quickshare *q, struct span in) {
    struct span none = {0, 0}, body = bytes_at(in, 0x1), signature = bytes_at(in, 0x2);
    struct span iv = bytes_at(body, 0x15), text = bytes_at(body, 0x2);
    uint8_t expected[32], differs = 0;
    uint32_t pad;
    if (signature.n != 32u || iv.n != 16u || !text.n || (text.n & 15u)) return none;
    sign(q->receive_mac, body.p, body.n, expected);
    for (uint32_t i = 0; i < 32u; ++i) differs |= expected[i] ^ signature.p[i];
    if (differs) return none;
    aes256_cbc(&q->receive_aes, iv.p, (uint8_t *)text.p, text.n, 0);
    pad = text.p[text.n - 1u];
    if (!pad || pad > 16u) return none;
    for (uint32_t i = 1; i <= pad; ++i) if (text.p[text.n - i] != pad) return none;
    text.n -= pad;
    if (number_at(text, 0x2) != ++q->received) return none;
    return bytes_at(text, 0x1);
}

/* Handles one frame. Returns the kind of a complete sharing frame (then in message), 0 or -1. */
static int poll(struct quickshare *q, uint32_t timeout) {
    struct span in, bytes, piece;
    uint64_t value;
    uint32_t kind;
    int got = read_frame(q, timeout, &in);
    if (got < 0) return -1;
    if (!q->leaving && link_now() - q->last_send >= KEEP_ALIVE_MS && keep_alive(q, 0) < 0) return -1;
    if (!got) return 0;
    if (find(in, 1, &bytes, &value) == 1) {         /* bytes when encrypted */
        kind = (uint32_t)number_at(in, 0x21);
        if (!q->plain && kind != KEEP_ALIVE && kind != DISCONNECTION) return fail(q, "Fail: open frame", (int32_t)kind);
    } else if (q->plain) {
        return fail(q, "Fail: closed frame", (int32_t)q->received);
    } else {
        in = unseal(q, in);
        if (!in.n) return fail(q, "Fail: decrypt", (int32_t)q->received);
        kind = (uint32_t)number_at(in, 0x21);
    }
    link_note(q->link, QS_STEP, 0x100u + kind, (uint32_t)number_at(in, 0x2422));
    if (kind == KEEP_ALIVE) return q->leaving || number_at(in, 0x261) ? 0 : keep_alive(q, 1);
    if (kind == DISCONNECTION) {
        q->over = 1;
        return fail(q, "Phone left", (int32_t)q->received);
    }
    if (kind == UPGRADE) {
        uint32_t event = (uint32_t)number_at(in, 0x251);
        link_note(q->link, QS_UPGRADE, event, (uint32_t)number_at(in, 0x2521));
        q->events |= 1u << (event & 31u);
        if (event != PATH_AVAILABLE || q->leaving) return 0;
        bytes = bytes_at(in, 0x252);
        if (bytes.n > sizeof(q->offer)) return fail(q, "Fail: offer", (int32_t)bytes.n);
        copy_bytes(q->offer, bytes.p, bytes.n);
        q->offer_size = bytes.n;
        return q->keep_offers ? 0 : refuse(q);
    }
    if (kind != PAYLOAD || number_at(in, 0x2422) != 1u) return 0;
    value = number_at(in, 0x2421);
    if (value != q->message_id) q->message_size = 0;
    q->message_id = value;
    piece = bytes_at(in, 0x2433);
    if (piece.n > QS_MESSAGE_MAX - q->message_size) return fail(q, "Fail: message", (int32_t)piece.n);
    copy_bytes(q->message + q->message_size, piece.p, piece.n);
    q->message_size += piece.n;
    if (!(number_at(in, 0x2431) & 1u)) return 0;
    in.p = q->message;
    in.n = q->message_size;
    q->message_size = 0;
    kind = (uint32_t)number_at(in, 0x21);
    link_note(q->link, QS_STEP, 0x200u + kind, in.n);
    if (kind == CANCEL) return fail(q, "Phone cancelled", (int32_t)q->received);
    if (kind == RESPONSE) q->message_id = number_at(in, 0x231);        /* read by ask */
    return (int)(kind & 0xFFu);
}

/* 1 when it came, 0 not in time, -1 failed. */
static int expect(struct quickshare *q, uint32_t kind, uint32_t timeout) {
    for (uint32_t start = link_now(); link_now() - start < timeout;) {
        int got = poll(q, 1000);
        if (got < 0) return -1;
        if ((uint32_t)got == kind) return 1;
    }
    return 0;
}

/* ---- key exchange */

static void hkdf(const uint8_t *key, const uint8_t *salt, uint32_t salt_size, struct span info, struct span more, uint8_t out[32]) {
    static const uint8_t first[1] = {1};
    uint8_t middle[32];
    struct hmac c;
    hmac_start(&c, salt, salt_size);
    sha256_add(&c.inner, key, 32);
    hmac_end(&c, middle);
    hmac_start(&c, middle, 32);
    sha256_add(&c.inner, info.p, info.n);
    sha256_add(&c.inner, more.p, more.n);
    sha256_add(&c.inner, first, 1);
    hmac_end(&c, out);
}

static struct span text(const char *t) {
    struct span out = {(const uint8_t *)t, length(t)};
    return out;
}

static void hash(struct span in, uint8_t out[32]) {
    struct sha256 c;
    sha256_start(&c);
    sha256_add(&c, in.p, in.n);
    sha256_end(&c, out);
}

/* The four digits both sides show. */
static uint32_t pin(const uint8_t auth[32]) {
    int32_t value = 0, factor = 1;
    for (uint32_t i = 0; i < 32u; ++i) {
        value = (value + (int32_t)(signed char)auth[i] * factor) % 9973;
        factor = factor * 31 % 9973;
    }
    return (uint32_t)(value < 0 ? -value : value);
}

static uint32_t derive(struct quickshare *q, struct span client, struct span server) {
    uint8_t auth[32], next[32], d2d[32], secure[32], base[32], key[32];
    const struct span none = {0, 0};
    hash(text("D2D"), d2d);
    hash(text("SecureMessage"), secure);
    hkdf(q->shared, (const uint8_t *)"UKEY2 v1 auth", 13, client, server, auth);
    hkdf(q->shared, (const uint8_t *)"UKEY2 v1 next", 13, client, server, next);
    hkdf(next, d2d, 32, text("client"), none, base);
    hkdf(base, secure, 32, text("ENC:2"), none, key);
    aes256_key(&q->send_aes, key);
    hkdf(base, secure, 32, text("SIG:1"), none, q->send_mac);
    hkdf(next, d2d, 32, text("server"), none, base);
    hkdf(base, secure, 32, text("ENC:2"), none, key);
    aes256_key(&q->receive_aes, key);
    hkdf(base, secure, 32, text("SIG:1"), none, q->receive_mac);
    return pin(auth);
}

/* A coordinate as a signed number: no leading zeros, but one when the top bit is set. */
static void put_coordinate(struct quickshare *q, uint32_t field, const uint8_t *value) {
    uint32_t skip = 0;
    uint8_t bytes[33];
    bytes[0] = 0;
    copy_bytes(bytes + 1, value, 32);
    while (skip < 32u && !bytes[skip] && !(bytes[skip + 1u] & 0x80u)) ++skip;
    put_bytes(q, field, bytes + skip, 33u - skip);
}

static int take_coordinate(struct span in, uint8_t out[32]) {
    while (in.n && !*in.p) {
        ++in.p;
        --in.n;
    }
    if (!in.n || in.n > 32u) return 0;
    for (uint32_t i = 0; i < 32u; ++i) out[i] = i < 32u - in.n ? 0u : in.p[i - (32u - in.n)];
    return 1;
}

/* This side can join a hotspot or a Wi-Fi Direct group, but not open one. Right behind begin. */
static void put_metadata(struct quickshare *q, uint32_t field) {
    uint32_t e;
    put_bytes(q, 13, (const uint8_t *)"\1", 1);
    e = q->at;
    put_number(q, 4, 1);
    put_number(q, 2, 1);
    wrap(q, 12, e);
    put_number(q, 6, ~0ull);
    put_number(q, 1, 1);
    wrap(q, field, q->end);
}

static int request_connection(struct quickshare *q, const char *name) {
    uint8_t *endpoint = q->endpoint, head[17];
    uint32_t size = length(name), e;
    draw(q, endpoint, 4);
    for (uint32_t i = 0; i < 4u; ++i) endpoint[i] = (uint8_t)"ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[endpoint[i] & 31u];
    draw(q, head, 17);
    head[0] = 1u << 5;                  /* version 1, name visible, unknown kind of device */
    begin(q);
    put_metadata(q, 7);
    e = q->at;
    raw(q, (const uint8_t *)name, size);
    {
        uint8_t n = (uint8_t)size;
        raw(q, &n, 1);
    }
    raw(q, head, 17);
    wrap(q, 6, e);
    put_number(q, 5, WIFI_DIRECT);
    put_number(q, 5, HOTSPOT);
    put_bytes(q, 2, (const uint8_t *)name, size);
    put_bytes(q, 1, endpoint, 4);
    wrap_frame(q, CONNECTION_REQUEST, 2);
    return send_out(q);
}

/* UKEY2 as the client. Returns the PIN, or -1. */
static int handshake(struct quickshare *q, const char *name) {
    static const char protocol[] = "AES_256_CBC-HMAC_SHA256";
    uint8_t digest[64];
    struct span in, inner, client;
    uint32_t e, code;
    int got;
    if (request_connection(q, name) < 0) return -1;
    link_note(q->link, QS_STEP, 1, 0);
    draw(q, q->secret, 32);
    q->secret[0] = (uint8_t)((q->secret[0] & 0x3Fu) | 0x40u);
    p256_multiply(q->secret, p256_base, q->point);
    begin(q);                           /* client finish: sent later, but its hash goes first */
    put_coordinate(q, 2, q->point + 32);
    put_coordinate(q, 1, q->point);
    wrap(q, 2, q->end);
    put_number(q, 1, 1);
    wrap(q, 1, q->end);
    wrap(q, 2, q->end);
    put_number(q, 1, 4);
    q->finish_size = q->end - q->at;
    copy_bytes(q->finish, q->out + q->at, q->finish_size);
    sha512(q->finish, q->finish_size, digest);

    begin(q);
    put_bytes(q, 4, (const uint8_t *)protocol, sizeof(protocol) - 1u);
    e = q->at;
    put_bytes(q, 2, digest, 64);
    put_number(q, 1, P256_SHA512);
    wrap(q, 3, e);
    put_random(q, 2, 32);
    put_number(q, 1, 1);
    wrap(q, 2, q->end);
    put_number(q, 1, 2);
    q->client_size = q->end - q->at;
    copy_bytes(q->client, q->out + q->at, q->client_size);
    if (send_out(q) < 0) return -1;
    link_note(q->link, QS_STEP, 2, 0);

    got = read_frame(q, 15000, &in);
    if (got <= 0) return got < 0 ? -1 : fail(q, "No answer, step", 2);
    inner = bytes_at(in, 0x2);
    if (number_at(in, 0x1) != 3u) return fail(q, "Refused, step", 2);
    if (number_at(inner, 0x1) != 1u || number_at(inner, 0x3) != P256_SHA512 || bytes_at(inner, 0x2).n != 32u ||
        number_at(inner, 0x41) != 1u || !take_coordinate(bytes_at(inner, 0x421), q->point) ||
        !take_coordinate(bytes_at(inner, 0x422), q->point + 32) || !p256_multiply(q->secret, q->point, q->point))
        return fail(q, "Bad key, step", 2);
    inner.p = q->point;
    inner.n = 32;
    hash(inner, q->shared);
    client.p = q->client;
    client.n = q->client_size;
    code = derive(q, client, in);
    link_note(q->link, QS_STEP, 3, 0);

    begin(q);
    raw(q, q->finish, q->finish_size);
    if (send_out(q) < 0) return -1;
    begin(q);
    put_number(q, 1, 100);              /* system: Linux */
    wrap(q, 4, q->end);
    put_number(q, 3, 1);                /* accept */
    put_number(q, 1, 0);
    wrap_frame(q, CONNECTION_RESPONSE, 3);
    if (send_out(q) < 0) return -1;
    got = read_frame(q, 60000, &in);
    if (got <= 0) return got < 0 ? -1 : fail(q, "No answer, step", 3);
    if (number_at(in, 0x21) != CONNECTION_RESPONSE || number_at(in, 0x233) != 1u) return fail(q, "Refused, step", 3);
    return (int)code;
}

/* ---- the phone's network */

static int take_text(struct span in, char *out, uint32_t size) {
    if (!in.n || in.n >= size) return 0;
    for (uint32_t i = 0; i < size; ++i) out[i] = i < in.n ? (char)in.p[i] : 0;
    return 1;
}

static int take_address(struct span in, uint8_t out[4]) {
    for (uint32_t i = 0; i < 4u; ++i) {
        uint32_t v = 0, digits = 0;
        for (; in.n && *in.p >= '0' && *in.p <= '9' && digits < 3u; ++digits, ++in.p, --in.n) v = v * 10u + (uint32_t)(*in.p - '0');
        if (!digits || v > 255u) return 0;
        out[i] = (uint8_t)v;
        if (i < 3u && (!in.n || *in.p++ != '.' || !in.n--)) return 0;
    }
    return !in.n;
}

static int read_offer(struct quickshare *q, struct quickshare_network *out) {
    struct span info = {q->offer, q->offer_size}, access;
    int direct = number_at(info, 0x1) == WIFI_DIRECT;
    if (!direct && number_at(info, 0x1) != HOTSPOT) return 0;
    access = bytes_at(info, direct ? 0x6 : 0x2);
    out->port = (uint32_t)number_at(access, 0x3);
    out->frequency = (uint32_t)number_at(access, direct ? 0x4 : 0x5);
    return out->port && out->port < 65536u && take_text(bytes_at(access, 0x1), out->ssid, sizeof(out->ssid)) &&
           take_text(bytes_at(access, 0x2), out->password, sizeof(out->password)) &&
           take_address(bytes_at(access, direct ? 0x5 : 0x4), out->gateway);
}

/* Exactly this many bytes from the new connection: whatever follows belongs to read_frame. */
static int read_exactly(struct quickshare *q, uint8_t *to, uint32_t size) {
    for (uint32_t start = link_now(); size;) {
        int got = link_receive(q->link, 1, to, size);
        if (got < 0 || (!got && link_now() - start > 10000u)) return 0;
        if (!got) link_nap(20);
        to += got;
        size -= (uint32_t)got;
    }
    return 1;
}

/* Continues on wire 1. There is no way back from here: 1 or -1. */
static int move(struct quickshare *q, uint32_t plain, uint32_t acknowledged) {
    struct span answer = {q->message, 0};
    uint32_t e, told = 0, start;
    /* This exchange itself is never encrypted. */
    begin(q);
    put_bytes(q, 3, q->endpoint, 4);
    put_number(q, 2, plain);
    put_bytes(q, 1, q->endpoint, 4);
    wrap(q, 3, q->end);
    wrap_upgrade(q, INTRODUCE);
    q->wire = 1;
    q->events = 0;
    e = (uint32_t)send_out(q);
    q->wire = 0;
    if ((int)e < 0) return -1;
    if (acknowledged) {
        if (!read_exactly(q, q->message, 4)) return fail(q, "No answer, step", 8);
        answer.n = (uint32_t)q->message[2] << 8 | q->message[3];
        if (q->message[0] || q->message[1] || !answer.n || answer.n > QS_MESSAGE_MAX) return fail(q, "Fail: frame", (int32_t)answer.n);
        if (!read_exactly(q, q->message, answer.n)) return fail(q, "No answer, step", 8);
        if (number_at(answer, 0x21) != UPGRADE || number_at(answer, 0x251) != INTRODUCE_ACK) return fail(q, "Refused, step", 8);
        q->message_size = 0;
    }
    link_note(q->link, QS_STEP, 9, plain);
    /* Empty the old connection: each side says when it wrote its last frame and when it read the other's. */
    begin(q);
    wrap_upgrade(q, LAST_WRITE);
    if (send_sealed(q) < 0) return -1;
    q->leaving = 1;
    for (start = link_now(); !told || !(q->events & 1u << SAFE_TO_CLOSE);) {
        if (!told && (q->events & 1u << LAST_WRITE)) {
            begin(q);
            wrap_upgrade(q, SAFE_TO_CLOSE);
            if (send_sealed(q) < 0) return -1;
            told = 1;
            continue;
        }
        if (link_now() - start > LEAVE_MS) return fail(q, "No answer, step", 9);
        if (poll(q, 500) < 0) return -1;
    }
    begin(q);
    wrap_frame(q, DISCONNECTION, 7);
    send_out(q);                        /* not encrypted, not counted; the phone may be gone */
    for (start = link_now(); link_now() - start < 1000u; link_nap(20))
        if (link_receive(q->link, 0, q->frame, sizeof(q->frame)) < 0) break;
    q->have = q->used = q->leaving = q->over = 0;
    q->wire = 1;
    q->plain = plain;
    link_note(q->link, QS_STEP, 10, 0);
    return 1;
}

/* 1 on the phone's network, 0 still on the first connection, -1 failed. */
static int change_network(struct quickshare *q) {
    static const uint8_t mediums[2] = {WIFI_DIRECT, HOTSPOT};
    uint32_t start = link_now(), asked = 0, e, attempts = JOIN_ATTEMPTS;
    int moved = 0;
    link_say(q->link, "Wait for network", 0, 0);
    while (!moved && attempts) {
        struct quickshare_network network;
        uint32_t plain, acknowledged;
        struct span info = {q->offer, 0};
        while (!q->offer_size && link_now() - start < (asked ? OFFER_MS : ASK_MS)) if (poll(q, 200) < 0) return -1;
        if (!q->offer_size && asked) break;
        if (!q->offer_size) {
            link_note(q->link, QS_STEP, 7, 0);
            begin(q);
            put_metadata(q, 2);
            put_bytes(q, 1, mediums, 2);
            wrap(q, 10, q->end);
            put_number(q, 1, WIFI_DIRECT);
            wrap(q, 2, q->end);
            wrap_upgrade(q, PATH_REQUEST);
            if (send_frame(q) < 0) return -1;
            asked = 1;
            start = link_now();
            continue;
        }
        --attempts;
        asked = 1;
        info.n = q->offer_size;
        plain = number_at(info, 0x7) != 0;
        acknowledged = number_at(info, 0x9) != 0;
        e = (uint32_t)read_offer(q, &network);
        if (e) {
            link_note(q->link, QS_NETWORK, network.frequency, network.port);
            e = (uint32_t)link_join(q->link, &network);
        }
        for (uint32_t i = 0; i < sizeof(network); ++i) ((volatile uint8_t *)&network)[i] = 0;
        link_note(q->link, QS_STEP, 8, e);
        if (e) moved = move(q, plain, acknowledged);
        else if (refuse(q) < 0) return -1;
        start = link_now();
    }
    q->keep_offers = 0;
    q->offer_size = 0;
    return moved;
}

/* ---- the file */

static int send_file(struct quickshare *q, uint32_t size) {
    for (uint32_t offset = 0, n; offset < size; offset += n) {
        n = size - offset < QS_CHUNK ? size - offset : QS_CHUNK;
        link_say(q->link, "Sending, percent", (int32_t)(offset / (size / 100u + 1u)), 1);
        if (!(offset % (32u * QS_CHUNK))) link_note(q->link, QS_STEP, 11, offset);
        q->at = QS_BODY;
        q->end = QS_BODY + n;
        if (!link_file(q->link, q->out + QS_BODY, n)) {
            q->quiet = 0;
            begin(q);
            send_sharing(q, CANCEL, 0);
            return fail(q, "Fail: photo", (int32_t)offset);
        }
        if (send_piece(q, q->file_id, 2, size, offset, 0) < 0 || poll(q, 0) < 0) return -1;
        q->quiet = 1;                   /* one note for all these frames is enough */
    }
    q->quiet = 0;
    begin(q);
    return send_piece(q, q->file_id, 2, size, size, 1);
}

/* The phone ends the session; leaving first can fail a complete file. */
static int finish(struct quickshare *q) {
    link_note(q->link, QS_STEP, 12, 0);
    link_say(q->link, "Wait for phone", 0, 0);
    for (uint32_t start = link_now(); link_now() - start < FINISH_MS;) if (poll(q, 500) < 0) return q->over ? QS_SENT : QS_FAILED;
    return QS_UNSURE;
}

static int leave(struct quickshare *q, int result) {
    begin(q);
    wrap_frame(q, DISCONNECTION, 7);
    if (send_frame(q) < 0) return result;
    /* The phone closes; leaving first could cut off the last frames. */
    for (uint32_t start = link_now(); link_now() - start < 2000u; link_nap(20))
        if (link_receive(q->link, q->wire, q->frame, sizeof(q->frame)) < 0) break;
    return result;
}

static int ask(struct quickshare *q, const char *name, const struct quickshare_file *file) {
    int code, got, digits;
    link_say(q->link, "Handshake", 0, 0);
    digits = handshake(q, name);
    if (digits < 0) return QS_FAILED;
    link_say(q->link, "Encrypted", 0, 0);
    link_note(q->link, QS_STEP, 4, 0);
    q->keep_offers = file->size >= QS_WIFI_SIZE;

    begin(q);
    put_random(q, 2, 6);
    put_random(q, 1, 72);
    if (send_sharing(q, PAIRED_ENCRYPTION, 4) < 0) return QS_FAILED;
    got = expect(q, PAIRED_ENCRYPTION, 30000);
    if (got > 0) {
        begin(q);
        put_number(q, 1, 3);            /* cannot tell who the other one is */
        if (send_sharing(q, PAIRED_RESULT, 5) < 0) return QS_FAILED;
        link_note(q->link, QS_STEP, 5, 0);
        got = expect(q, PAIRED_RESULT, 30000);
    }
    if (got <= 0) {
        if (!got) fail(q, "No answer, step", 5);
        return QS_FAILED;
    }

    draw(q, (uint8_t *)&q->file_id, 8);
    q->file_id = q->file_id >> 1 | 1u;
    begin(q);
    put_bytes(q, 5, (const uint8_t *)file->type, length(file->type));
    put_number(q, 4, file->size);
    put_number(q, 3, q->file_id);
    put_number(q, 2, 1);                /* a picture */
    put_bytes(q, 1, (const uint8_t *)file->name, length(file->name));
    wrap(q, 1, q->end);
    if (send_sharing(q, INTRODUCTION, 2) < 0) return QS_FAILED;
    link_note(q->link, QS_STEP, 6, 0);
    link_say(q->link, "See phone, PIN", digits, 1);
    got = expect(q, RESPONSE, 90000);
    if (got < 0) return QS_FAILED;
    code = !got ? QS_SILENT : q->message_id == 1u ? QS_SENT : q->message_id == 2u ? QS_DECLINED : QS_OTHER;
    link_note(q->link, QS_ANSWER, (uint32_t)code, got ? (uint32_t)q->message_id : 0u);
    if (code == QS_SILENT) {
        begin(q);
        if (send_sharing(q, CANCEL, 0) < 0) return code;
    }
    if (code != QS_SENT) return leave(q, code);

    if (q->keep_offers && change_network(q) < 0) return QS_FAILED;
    if (send_file(q, file->size) < 0) return QS_FAILED;
    code = finish(q);
    return code == QS_UNSURE ? leave(q, code) : code;
}

int quickshare_send(struct quickshare *q, const char *name, const struct quickshare_file *file) {
    int result;
    q->drawn = q->have = q->used = q->sent = q->received = q->message_size = 0;
    q->wire = q->plain = q->leaving = q->keep_offers = q->events = q->over = q->quiet = q->offer_size = 0;
    q->message_id = 0;
    q->last_send = link_now();
    result = ask(q, name, file);
    for (volatile uint8_t *p = (volatile uint8_t *)q->seed; p < (volatile uint8_t *)(q + 1); ++p) *p = 0;
    return result;
}
