# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20: extend only the two AF-area OK grids of the stock i menu."""

import struct
import zlib
from ...assembly import assemble, constant as c, invoke, jump
from ..menu import images


def icon(plan, width, height, *, outline=False):
    # AF brackets, focus rectangle and an original bird head in the upper
    # right. The same 46 x 32 glyph is centered in the larger menu cell.
    head = (
        '     #####        ',
        '   #########      ',
        '  ###########     ',
        ' ########  ###    ',
        ' #######    ##    ',
        '########    ###   ',
        '#########  ## ### ',
        '############# ####',
        '############# ### ',
        '############# #   ',
        '###########       ',
        '##########        ',
        '##########        ',
        '###########       ',
        '############      ',
        '#############     ',
    )

    def pixel(x, y):
        x -= (width - 46) // 2
        y -= (height - 32) // 2
        if not (0 <= x < 46 and 0 <= y < 32):
            return 0
        if x >= 28 and y < 16 and head[y][x - 28] == '#':
            return 255
        if (x - 37) ** 2 + (y - 7) ** 2 < 13 * 13:
            return 0
        edge = min(x, 45 - x)
        if 3 <= edge < 13 and 2 <= y <= 29 and (edge < 7 or y < 6 or y >= 26):
            return 0 if edge == 3 and y in (2, 29) else 255
        return 255 if 9 <= x <= 36 and 8 <= y <= 23 else 0

    def chunk(key, data):
        return struct.pack('>I', len(data)) + key + data + struct.pack('>I', zlib.crc32(key + data))

    def sample(x, y):
        value = pixel(x, y)
        if not outline:
            return value
        if value:
            return 0
        # The boot overlay may still contain the animal silhouette. Give
        # the subject cutout its own dark backing on the outline layer.
        edge = min(x, width - 1 - x)
        if y in (2, height - 3) and 6 <= edge <= 16:
            return 255
        if x >= 28 and y <= 19 and (x - 39) ** 2 + (y - 9) ** 2 <= 14**2:
            return 255
        return max(pixel(x + i, y + j) for i in range(-2, 3) for j in range(-2, 3) if i * i + j * j <= 5)

    raw = b''.join(b'\0' + bytes(sample(x, y) for x in range(width)) for y in range(height))
    png = images.PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0))
    png += chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    return images.register(plan, [(png, images.MASK)])


def install(plan, f, page, bank):
    from ..menu.text import LANGUAGE_KEY, SIMPLIFIED, TRADITIONAL

    from .bird_area import commit_code, TILES

    n = 9 - bank

    mask = page['masks'][0x158D]
    tile = TILES[bank]
    if plan.image.words(tile, 1) != (0x158D,):
        raise ValueError('Unexpected auto-area tile')
    slot = page['root_slot']
    flag = page['bird_flags'] + 4 * bank
    im = plan.image

    def emit(source, size):
        addr = plan.alloc(bytes(size))
        plan.put(addr, assemble(source, addr, size))
        return addr

    def hook(address, expected, target, name):
        data = bytes.fromhex(expected)
        plan.edit(address, jump(address, target, len(data)), name, expected=data)

    def pack(*words):
        return struct.pack(f'<{len(words)}I', *words)

    # Each grid reserves 16 controls. Row 0 is the caption and row 15
    # is the status bar. Populate the vacant cell immediately after Animal.
    grids = (
        [
            0xC184E3E0,
            0xC184EBC0,
            0xC184EFD8,
            0xC184E7A8,
            0xC184F288,
            0xC184F538,
            0xC1859C48,
            0xC185A2C0,
            0xC185A570,
            0xC185A010,
            0xC185A820,
            0xC185AAD0,
        ],
        [0xC1866C28, 0xC1866F60],
    )[bank]
    captions = {}
    tables = {}
    updated = set()
    for grid in grids:
        title = im.words(im.words(grid, 1)[0], 1)[0]
        source, length = im.words(title + 4, 2)
        if length != n or im.words(source + 20 * (n - 1), 3) != (n - 1, 1, 0x61C):
            raise ValueError('Unexpected i AF captions')
        if source not in captions:
            captions[source] = plan.alloc(im.read(source, n * 20) + pack(n, 2, slot, 0, 0))
        plan.edit(title + 4, pack(captions[source], n + 1), 'AF grid captions')
        cell = im.words(grid + 8 * n, 1)[0]
        widget = im.words(cell + 4, 1)[0]
        spec = list(im.words(widget, 9))
        if spec[2] != n or im.words(spec[1] + 20 * (n - 1), 3) != (n - 1, 0, 0x158D):
            raise ValueError('Unexpected i AF images')
        # Every icon widget consults the same lookup table on redraw.
        # Extend all of them, including the LCD and external display layouts.
        old = spec[1]
        if old not in tables:
            tables[old] = plan.alloc(im.read(old, 20 * n) + pack(n, 0, mask, 0, 0))
        spec[1] = tables[old]
        for j in range(1, n + 1):
            row = im.words(im.words(grid + j * 8, 1)[0] + 4, 1)[0]
            if row not in updated:
                plan.edit(row + 4, pack(spec[1], n + 1), 'AF grid masks', pack(old, n))
                updated.add(row)
        spec[2] = n + 1
        for k in range(3, 7):
            x, y, u, v = struct.unpack('<4H', im.read(spec[k], 8))
            spec[k] = plan.alloc(struct.pack('<4H', x + 120, y, u + 120, v))
        child = plan.copy_table(cell, 20, [(4, pack(plan.alloc(pack(*spec))), pack(widget))])
        plan.edit(grid + 8 * (n + 1), pack(child, 1), 'AF grid bird icon', bytes(8))

    for kind in ([0x23, 0x24, 0x25], [0x26])[bank]:
        desc = im.words(0xC186FCD8 + 4 * kind, 1)[0]
        head = im.words(desc + 12, 1)[0]
        table, length = im.words(head, 2)
        if length != n or im.words(table + 8 * (n - 1), 2) != (602, n - 1):
            raise ValueError('Unexpected AF index table')
        # Local cursor code only. Commit uses the stock animal setter below.
        ptr = plan.alloc(im.read(table, 8 * n) + pack(603, n))
        mirror = plan.copy_table(desc, 32, [(12, pack(plan.alloc(pack(ptr, n + 1))), pack(head))])
        plan.edit(0xC186FCD8 + 4 * kind, pack(mirror), 'AF grid option list', pack(desc))
    if bank == 0:
        page['caption_addrs'] = []
    page['caption_addrs'].extend(addr + 20 * n + 4 for addr in captions.values())
    if bank == 1:
        # The two AF layout types have an independent per-page cap.
        # Redirect their TBB entries to the existing 10 and 9 cell cases.
        plan.edit(
            0x10432E6A, bytes.fromhex('12 1e 14 1a'), 'AF grid page capacity', expected=bytes.fromhex('12 14 18 1a')
        )
        stores = ''.join(c('r1', x) + 'str r0,[r1];' for x in page['caption_addrs'])
        # AF-S/C/A: the still-photo builder overwrites descriptor length
        # after copying the options. Hook the final count and cursor write.
        photo = emit(
            f"""
            {invoke(f['labels'])} {c('r0', LANGUAGE_KEY)} {invoke(0x10465984)}
            cmp r0,#{SIMPLIFIED}; beq zh; cmp r0,#{TRADITIONAL}; beq zh;
            movs r0,#2; b set; zh: movs r0,#3; set: {stores}
            {c('r5', 0xC201D440)} cmp r4,#8; bne done;
            {c('r0', flag - 4)} ldr r0,[r0]; cbz r0,done; movs r4,#9;
            done: movs r0,#10; str r4,[r5,#0x1f4]; strh r0,[r5,#2];
            {c('r12', 0x10431CFB)} bx r12;
        """,
            176,
        )
        hook(0x10431CF0, '874d0920c5f8f4416880', photo, 'i photo AF count')
        cursor = emit(
            f"""
            ldrb r3,[r4]; cmp r3,#0x23; blo stock; cmp r3,#0x26; bhi stock;
            {invoke(f['labels'])} {c('r0', LANGUAGE_KEY)} {invoke(0x10465984)}
            cmp r0,#{SIMPLIFIED}; beq zh; cmp r0,#{TRADITIONAL}; beq zh;
            movs r0,#2; b set; zh: movs r0,#3; set: {stores}
            ldrb r3,[r4]; cmp r3,#0x26; beq second;
            {c('r1', flag - 4)} ldr r1,[r1]; cbz r1,stock;
            {c('r0', 0x56D)} {invoke(0x10465984)} cmp r0,#6; bne stock;
            {c('r0', 0x58C)} {invoke(0x10465984)} cmp r0,#2; bne stock;
            movs r0,#9; pop {{r4-r6,pc}};
            second: {c('r1', flag)} ldr r1,[r1]; cbz r1,stock;
            {c('r0', 0xC2B)} {invoke(0x10465984)} cmp r0,#6; bne stock;
            {c('r0', 0xC3D)} {invoke(0x10465984)} cmp r0,#2; bne stock;
            movs r0,#8; pop {{r4-r6,pc}};
            stock: mov r0,r4; ldrb r3,[r4]; ldrh r1,[r0,#2]; ldr r5,[r0,#0x1f4];
            cmp r3,#0x2f; {c('r12', 0x1042CEC9)} bx r12;
        """.replace('cbz r1,stock;', 'cmp r1,#0; beq stock;'),
            320,
        )
        hook(0x1042CEBE, '23784188d0f8f4512f2b', cursor, 'i AF cursor')
    fallback = (
        'pop.w {r2-r6,lr}; ' + c('r12', 0x10431731) + 'bx r12;'
        if not bank
        else c('r0', 0x112FB4A8) + 'movs r1,#8; mov r3,sp; str r4,[sp]; ' + c('r12', 0x1042BAB9) + 'bx r12;'
    )
    confirm = emit(
        f"""
        cmp r2,#{n}; bne stock;
        {commit_code(page, bank, 1)}
        pop.w {{r2-r6,lr}}; {c('r12', (0x1049E619, 0x1048C4AD)[bank])} bx r12;
        stock: {fallback}
    """,
        104,
    )
    hook(0x1042BAA8 + bank * 8, ('bde87c4005f040be', '1c4808216b460094')[bank], confirm, 'i AF-area bird OK')
    # A stock AF-area dial change or ordinary i-menu commit cancels Bird.
    setter = (0x1042B30E, 0x1042B2D8)[bank]
    reset = emit(
        f"""
        {commit_code(page, bank, 0)}
        push {{r4-r6,lr}}; movs r1,#100; udiv r4,r0,r1; mls r5,r1,r4,r0;
        {c('r12', setter + 13)} bx r12;
    """,
        64,
    )
    hook(setter, '70b56421b0fbf1f401fb1405', reset, 'i AF-area stock selection')
    plan.features[f'bird_strip{bank}'] = dict(
        grids=grids, confirm=confirm, reset=reset, mask=mask, slot=slot, flag=flag
    )
