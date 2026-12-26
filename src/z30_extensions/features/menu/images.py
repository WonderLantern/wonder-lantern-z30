# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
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


def register_slots(plan, default, count):
    """Allocate mutable image entries sharing a single fallback until the boot scan fills them."""
    if hasattr(plan, 'image_slot_cell'):
        raise ValueError('Only one contiguous image slot range is supported')
    first = register(plan, [(default, PALETTE)] * count)
    plan.unclamped_image_range = first, count
    plan.image_slot_cell = plan.alloc(bytes(4))
    return first, plan.image_slot_cell


def defer(plan, images, done):
    """Register images after every register() call (the menu tab icon must stay first);
    done(first_id) runs in install(), before the table is written."""
    plan.__dict__.setdefault('deferred_images', []).append((images, done))


def install(plan):
    for images, done in plan.__dict__.pop('deferred_images', []):
        done(register(plan, images))
    images = getattr(plan, 'extra_images', [])
    if not images:
        return
    im = plan.image
    last = im.read(IMAGE_TABLE + (FIRST_IMAGE - 1) * 20, 20)
    if im.read(struct.unpack_from('<I', last, 16)[0], 8) != PNG_SIGNATURE:
        raise ValueError('Unexpected stock image table')
    def entries(items):
        return b''.join(kind + struct.pack('<I8xI', len(data), plan.alloc(data)) for data, kind in items)

    if hasattr(plan, 'image_slot_cell'):
        first, count = plan.unclamped_image_range
        i = first - FIRST_IMAGE
        table = plan.alloc(entries(images[:i]) + entries(images[i:i+1]) * count + entries(images[i+count:]))
        plan.put(plan.image_slot_cell, struct.pack('<I', table + 20 * i))
    else:
        table = plan.alloc(entries(images))
    # A feature may remap IDs first (plan.image_remap: r0 = ID in, ID out; r1-r3 free).
    remap_fn = getattr(plan, 'image_remap', None)
    stub_size = 112 if remap_fn else 96   # builds without a remap keep their layout
    bypass = ''
    bounds = getattr(plan, 'unclamped_image_range', None)
    if bounds:
        first, count = bounds
        if first < FIRST_IMAGE or count <= 0 or first + count > FIRST_IMAGE + len(images):
            raise ValueError('Invalid extended image range')
        bypass = f'''ldr r1,[r5]; movw r3,#{first}; subs r0,r1,r3; cmp r0,#{count};
                     blo clamped; mov r0,r5;'''
        stub_size += 32
    limit = f'cmp r0,#{len(images)}' if len(images) <= 255 else f'movw r3,#{len(images)}; cmp r0,r3'
    stub = plan.alloc(bytes(stub_size))
    remap = f'mov r0,r1; ldr.w r12,={remap_fn | 1}; blx r12; mov r1,r0;' if remap_fn else ''
    plan.put(stub, assemble(f'''
        push {{r4,r5,r6,lr}}; mov r4,r1; mov r5,r0; {bypass} movs r1,#0;
        ldr.w r12,={IMAGE_CLAMP | 1}; blx r12;
        clamped: ldr r1,[r5]; {remap}
        ldr r2,={RESOURCES}; ldr r2,[r2,#0x28];
        movw r3,#{FIRST_IMAGE}; subs r0,r1,r3; blo lookup; {limit}; bhs lookup;
        mov r1,r0; ldr r2,={table};
        lookup: add.w r1,r1,r1,lsl #2; add.w r2,r2,r1,lsl #2;
        ldrb r1,[r2]; strb r1,[r4]; ldrb r1,[r2,#1]; strb r1,[r4,#1];
        ldr r1,[r2,#4]; str r1,[r4,#4]; ldr r1,[r2,#16]; str r1,[r4,#16];
        pop {{r4,r5,r6,pc}};
    ''', stub, stub_size))
    stock_lookup = im.read(IMAGE_LOOKUP, 10)
    plan.edit(IMAGE_LOOKUP, jump(IMAGE_LOOKUP, stub, 10), 'Images: lookup with our images', expected=stock_lookup)
    plan.features['images'] = dict(first_image=hex(FIRST_IMAGE), count=len(images), table=hex(table),
                                   image_lookup=hex(stub), remap=hex(remap_fn | 1) if remap_fn else None)
