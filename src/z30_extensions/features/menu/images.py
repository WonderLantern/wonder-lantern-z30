# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Our own images, served as new image IDs after the stock ones.

The stock image table (20-byte entries: format bytes, PNG length at +4, PNG
pointer at +16) is in read-only flash; its only reader is hooked so IDs from
FIRST_IMAGE come from a table of ours. Features call register() while they
build; build() calls install() once at the end, which writes that table and
the hook. The menu tab icon registers first, so it keeps IDs 0x15E6...
"""
import struct

from ...assembly import assemble, jump

RESOURCES = 0xC1810194          # image resource globals; +0x28 = image table (20-byte entries)
IMAGE_LOOKUP = 0x104ED4E2       # the only reader of the image table
IMAGE_CLAMP = 0x104ED418        # stock ID check, called first
IMAGE_TABLE = 0x10E41BFC
FIRST_IMAGE = 0x15E6            # first ID after the stock images (0..0x15E5)
PNG_SIGNATURE = bytes.fromhex('89504e470d0a1a0a')
PALETTE, MASK = b'\0\0\0\0', bytes.fromhex('00010000')   # format bytes: colour PNGs / 8-bit grey masks (stock icons)


def register(plan, images):
    """images: (PNG bytes, format) pairs. Returns the ID of the first one."""
    registered = plan.__dict__.setdefault('extra_images', [])
    for data, kind in images:
        if data[:8] != PNG_SIGNATURE or kind not in (PALETTE, MASK):
            raise ValueError('Images must be PNGs with a known format')
    first = FIRST_IMAGE + len(registered)
    registered.extend(images)
    return first


def install(plan):
    images = getattr(plan, 'extra_images', [])
    if not images:
        return
    im = plan.image
    last = im.read(IMAGE_TABLE + (FIRST_IMAGE - 1) * 20, 20)
    if im.read(struct.unpack_from('<I', last, 16)[0], 8) != PNG_SIGNATURE:
        raise ValueError('Unexpected stock image table')
    entries = b''.join(kind + struct.pack('<I8xI', len(data), plan.alloc(data)) for data, kind in images)
    table = plan.alloc(entries)
    stub = plan.alloc(bytes(96))
    plan.put(stub, assemble(f'''
        push {{r4,r5,r6,lr}}; mov r4,r1; mov r5,r0; movs r1,#0;
        ldr.w r12,={IMAGE_CLAMP | 1}; blx r12;
        ldr r1,[r5]; ldr r2,={RESOURCES}; ldr r2,[r2,#0x28];
        movw r3,#{FIRST_IMAGE}; subs r0,r1,r3; blo lookup; cmp r0,#{len(images)}; bhs lookup;
        mov r1,r0; ldr r2,={table};
        lookup: add.w r1,r1,r1,lsl #2; add.w r2,r2,r1,lsl #2;
        ldrb r1,[r2]; strb r1,[r4]; ldrb r1,[r2,#1]; strb r1,[r4,#1];
        ldr r1,[r2,#4]; str r1,[r4,#4]; ldr r1,[r2,#16]; str r1,[r4,#16];
        pop {{r4,r5,r6,pc}};
    ''', stub, 96))
    stock_lookup = im.read(IMAGE_LOOKUP, 10)
    plan.edit(IMAGE_LOOKUP, jump(IMAGE_LOOKUP, stub, 10), 'Images: lookup with our images', expected=stock_lookup)
    plan.features['images'] = dict(first_image=hex(FIRST_IMAGE), count=len(images), table=hex(table),
                                   image_lookup=hex(stub))
