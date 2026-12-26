# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Unified 5-tile preview UI for Cloud Color (0x56) and Photo LUT (0x52).

Reuses the stock Nikon Z30 "Set Picture Control" 5-tile horizontal picker
(event (4, 0x100002), 102x76 thumbnails, 4 pages of 5+5+5+2) when pressing OK
on Cloud Color or Photo LUT in the photo i-menu, while keeping:
  - Stock Picture Control completely isolated and intact.
  - Direct-dial State-2 strips on the photo i-menu grid intact.
  - Photo LUT strength (100% / 75% / 50% / 25%) adjustable via front dial
    (0x48/0x47) or Up/Down (4/5), displayed in the title bar and persisted
    together with the selected LUT on OK (restored on cancel/half-press).
"""

import struct
import zlib

from ...assembly import assemble, constant as c, invoke as n, jump
from ...host.color_previews import PNG_CAPACITY, render
from ..menu import images

STOCK_FRONT_DIAL_ID = 0x09BA  # authentic Nikon Z30 front-dial 40x36 mask PNG in stock ROM table
BADGE_W, BADGE_H = 48, 40  # width multiple of 16, height multiple of 8 (VG_IMAGE)
BADGE_X, BADGE_Y = 632, 212  # right beside fixed native '%' (x=621), icon pixels x=638..673
STOCK_DESC_ADDR = 0x11F81C94 + 0x7E3E4  # 37 x 28-byte Picture Control image descriptors in ROM
STOCK_OK_EVENT = 0x103DF769  # stock Picture Control OK -> event (4, 0x100002)
STOCK_TITLE_REFRESH = 0x103CB296  # zero-arg title widget refresh on active display
TARGET, OSD_TARGET = 0xC1808758, 2
UI_SERVICE_PHASE = 0xC181F6FC
MS_CLOCK, BADGE_REDRAW_MS = 0xC18EB098, 150

# OEM 5-tile page hook sites (Z30 C 1.20)
SITE_DESC = (0x103CBB4C, bytes.fromhex('5346224631465846'))
SITE_LABEL_A = (
    0x103CBBC0,
    bytes.fromhex('5bf83400a9b20be0'),
)  # call-free: ldr.w r0,[fp,r4,lsl #3]; uxth r1,r5; b 0x103cbbe0
SITE_LABEL_B = (
    0x103CBBD8,
    bytes.fromhex('0bebc400a9b24068'),
)  # call-free: add.w r0,fp,r4,lsl #3; uxth r1,r5; ldr r0,[r0,#4]
SITE_TITLE = (0x103CB2C4, bytes.fromhex('05466648c0790228'))
SITE_PAGES = (0x103CB8CE, bytes.fromhex('0298052190fbf1f90025'))
SITE_FOCUS = (0x103CBEAC, bytes.fromhex('84b22846214691f04bfb'))
SITE_PC_PREVIEW = (0x103CB25C, bytes.fromhex('028b40f22654c38a'))
SITE_INPUT = (0x103CCE5C, bytes.fromhex('70b5054600f0f8f9'))
SITE_PC_CLEANUP = (0x103CC126, bytes.fromhex('2f4870b540f22654c079'))
SITE_EXIT = (0x103CC248, bytes.fromhex('bde8704000208af0aabc'))

STRENGTH_PCTS = (100, 75, 50, 25)
CLOUD_CODE = 0x56
LUT_CODE = 0x52


def _install_scan(plan, cell, flag, fallback, cloud_titles, lut_titles):
    """After the YF4 scans, publish names and validated PNGs once, before the first picker session."""
    from ..card.loader import INFO_FIELDS
    from .photo_lut import CACHE_ENTRY_BYTES, CACHE_CLEAN_INVALIDATE, FS_OPEN, FS_READ, FS_CLOSE, FS_SEEK

    # Fixed DMA buffers in the card tail. The loader aligns its base to 64 KiB.
    plan.alloc(bytes((-plan.address) % 64))
    buffers = plan.alloc(bytes(32 * PNG_CAPACITY))
    records = bytearray()
    for key, folder, stem, titles, stride in (
        ('cloud_np3', 'NP3', 'B', cloud_titles, 32),
        ('photo_lut', 'LUT', 'LUT', lut_titles, 256),
    ):
        cache = int(plan.features[key]['cache_addr'], 16)
        for i in range(16):
            path = f'A:\\Z30\\{folder}\\{stem}{i + 1:02}.PNG'.encode('ascii')
            records.extend(struct.pack('<II24s', cache + 4 + i * CACHE_ENTRY_BYTES, titles + (i + 1) * stride, path))
    slots = plan.alloc(records)
    header = plan.alloc(fallback[:33])
    end = plan.alloc(fallback[-12:])
    crc_offset = 4 * INFO_FIELDS.index('crc32')
    boot = plan.alloc(bytes(768))
    # r4 = mutable image entry, r5 = slot buffer, r6 = index, r7 = recipe, r8 = title,
    # r9 = slot metadata, r10 = resident CRC service, r11 = successfully loaded images.
    code = f"""
        push {{r4-r11,lr}}; sub sp,#4; mov.w r11,#0; mov.w r10,#0;
        cmp r0,#0; beq begin; ldr r1,[r0,#4]; cmp r1,#{crc_offset + 4}; blo begin;
        ldr r10,[r0,#{crc_offset}];
        begin: {c('r4', cell)}ldr r4,[r4]; adds r4,#20;
        {c('r5', buffers)}{c('r9', slots)}movs r6,#0;
        slot: ldr r7,[r9]; ldr r8,[r9,#4]; ldr r0,[r7]; tst r0,#1; beq next;
        adds r7,#4; cmp r6,#16; bhs lut;
        movs r1,#0;
        cloud_name: ldrb r2,[r7,r1]; add r3,r8,r1; strb r2,[r3,#5]; cbz r2,png;
        adds r1,#1; cmp r1,#22; blo cloud_name; b png;
        lut: movs r1,#0;
        lut_name: ldrb r2,[r7,r1]; cbz r2,png; add r3,r8,r1;
        strb r2,[r3,#4]; strb r2,[r3,#68]; strb r2,[r3,#132]; strb r2,[r3,#196];
        adds r1,#1; cmp r1,#20; blo lut_name;
        png: cmp r10,#0; beq next; add r0,r9,#8; bl read_png; cbz r0,next;
        str r0,[r4,#4]; str r5,[r4,#16]; add r11,r11,#1;
        next: adds r6,#1; adds r4,#20; add r5,r5,#{PNG_CAPACITY}; add r9,r9,#32;
        cmp r6,#32; blo slot;
        {c('r0', flag)}add r11,r11,#1; dmb sy; str r11,[r0,#48]; dmb sy;
        movs r0,#1; add sp,#4; pop {{r4-r11,pc}};

        read_png: push {{r4-r8,lr}}; sub sp,#8;
        movs r1,#0; movs r2,#32; {n(FS_OPEN)} cmp r0,#0; blt bad; mov r4,r0;
        movs r0,#0; str r0,[sp]; mov r0,r4; movs r1,#0; movs r2,#2; mov r3,sp; {n(FS_SEEK)}
        ldr r6,[sp]; cmp r6,#57; bls close_bad; cmp r6,#{PNG_CAPACITY}; bhs close_bad;
        mov r0,r4; movs r1,#0; movs r2,#0; mov r3,sp; {n(FS_SEEK)}
        ldr r0,[sp]; cmp r0,#0; bne close_bad;
        mov r0,r5; mov r1,#{PNG_CAPACITY}; {n(CACHE_CLEAN_INVALIDATE)}
        mov r0,r4; mov r1,r5; mov r2,r6; mov r3,sp; {n(FS_READ)} mov r7,r0;
        mov r0,r4; {n(FS_CLOSE)}
        mov r0,r5; mov r1,#{PNG_CAPACITY}; {n(CACHE_CLEAN_INVALIDATE)}
        cmp r7,#0; bne bad; ldr r0,[sp]; cmp r0,r6; bne bad;
        mov r0,r5; {c('r1', header)}movs r2,#33; bl equal; cbz r0,bad;
        add r7,r5,r6; sub r0,r7,#12; {c('r1', end)}movs r2,#12; bl equal; cbz r0,bad;
        subs r0,r6,#57; rev r0,r0; str r0,[sp]; {c('r0', int.from_bytes(b'IDAT', 'little'))} str r0,[sp,#4];
        add r0,r5,#33; mov r1,sp; movs r2,#8; bl equal; cbz r0,bad;
        add r0,r5,#37; subs r1,r6,#53; blx r10; rev r0,r0; str r0,[sp];
        sub r0,r7,#16; mov r1,sp; movs r2,#4; bl equal; cbz r0,bad;
        mov r0,r6; b out;
        close_bad: mov r0,r4; {n(FS_CLOSE)}
        bad: movs r0,#0;
        out: add sp,#8; pop {{r4-r8,pc}};
        equal: ldrb r3,[r0],#1; ldrb r12,[r1],#1; cmp r3,r12; bne different;
        subs r2,#1; bne equal; movs r0,#1; bx lr;
        different: movs r0,#0; bx lr;
    """
    plan.put(boot, assemble(code, boot, 768))
    plan.on_load(boot)
    return dict(
        boot=hex(boot | 1),
        buffers=hex(buffers),
        capacity=PNG_CAPACITY,
        cloud_titles=hex(cloud_titles),
        lut_titles=hex(lut_titles),
    )


def _decode_gray_png(raw: bytes) -> tuple[int, int, bytes]:
    """Decode an 8-bit grayscale PNG from stock ROM using stdlib zlib (no Pillow dependency)."""
    if raw[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('Stock icon is not a PNG')
    pos, idat = 8, bytearray()
    w = h = 0
    while pos < len(raw):
        clen = struct.unpack_from('>I', raw, pos)[0]
        ctype = raw[pos + 4 : pos + 8]
        cdata = raw[pos + 8 : pos + 8 + clen]
        pos += 12 + clen
        if ctype == b'IHDR':
            w, h, bd, ct, comp, flt, inter = struct.unpack('>IIBBBBB', cdata)
            if (bd, ct, comp, flt, inter) != (8, 0, 0, 0, 0):
                raise ValueError(f'Unexpected stock icon PNG format: {(bd, ct, comp, flt, inter)}')
        elif ctype == b'IDAT':
            idat.extend(cdata)
    rows = zlib.decompress(bytes(idat))
    out = bytearray(w * h)
    stride = w + 1
    for y in range(h):
        flt = rows[y * stride]
        row = rows[y * stride + 1 : (y + 1) * stride]
        base, prev = y * w, (y - 1) * w
        for x in range(w):
            v = row[x]
            a = out[base + x - 1] if x else 0
            b = out[prev + x] if y else 0
            c_val = out[prev + x - 1] if (x and y) else 0
            if flt == 1:
                v = (v + a) & 0xFF
            elif flt == 2:
                v = (v + b) & 0xFF
            elif flt == 3:
                v = (v + ((a + b) >> 1)) & 0xFF
            elif flt == 4:
                p = a + b - c_val
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c_val)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c_val)
                v = (v + pr) & 0xFF
            out[base + x] = v
    return w, h, bytes(out)


def render_front_dial_icon(rom_image) -> bytes:
    """Extract the authentic Nikon front-dial icon (0x09BA) from the stock ROM image table
    and render it as a 48x40 RGBA8888 (VG_sABGR_8888) white icon buffer with transparent edges."""
    entry = rom_image.read(images.IMAGE_TABLE + STOCK_FRONT_DIAL_ID * 20, 20)
    _, length, ptr = struct.unpack_from('<II8xI', entry, 0)
    mw, mh, mask = _decode_gray_png(rom_image.read(ptr, length))
    buf = bytearray(BADGE_W * BADGE_H * 4)
    ox = (BADGE_W - mw) // 2
    oy = (BADGE_H - mh) // 2
    for y in range(mh):
        row_off = y * mw
        dst_row = (oy + y) * BADGE_W + ox
        for x in range(mw):
            a = mask[row_off + x]
            if a:
                off = (dst_row + x) * 4
                buf[off : off + 4] = bytes((a, a, a, a))
    return bytes(buf)


def add(plan):
    """Install the unified 5-tile preview UI for Cloud Color and Photo LUT."""
    imenu = plan.features.get('imenu_page2')
    np3_ctrl = plan.features.get('cloud_np3_control')
    lut_ctrl = plan.features.get('photo_lut_control')
    if not (imenu and np3_ctrl and lut_ctrl):
        raise ValueError('Missing color controls')
    ok_hook_cell = imenu.get('ok_five_cell')
    if not ok_hook_cell:
        raise ValueError('Missing i-menu OK hook')

    ensure = int(plan.features['menu_framework']['functions']['ensure'], 16) & ~1
    np3_get = int(np3_ctrl['functions']['np3_get'], 16) & ~1
    np3_save = int(np3_ctrl['functions']['np3_save'], 16) & ~1
    np3_core_cell = int(np3_ctrl['core_cell'], 16)
    lut_get = int(lut_ctrl['functions']['plut_get'], 16) & ~1
    lut_save = int(lut_ctrl['functions']['plut_save'], 16) & ~1
    lut_core_cell = int(lut_ctrl['core_cell'], 16)

    fallback = render()
    cloud_first, cell = images.register_slots(plan, fallback, 33)
    lut_first = cloud_first + 17
    cloud_ids = tuple(range(cloud_first, cloud_first + 17))
    lut_ids = (cloud_first,) + tuple(range(lut_first, lut_first + 16))

    overlay = getattr(plan, 'overlay_available', False)

    # Session state block (64 B):
    # +0  mode (0=stock, 1=cloud, 2=photo_lut)
    # +4  orig_cloud, +8 orig_lut, +12 orig_lut_status, +16 confirmed
    # +20 np_ptr, +24 lut_ptr, +28 changed, +32 preview_cb
    # +36 orig_strength, +40 orig_cloud_pc
    # +44 badge_drawn (0/1), +48 ready (1 + loaded PNG count), +52 badge_time, +56..63 badge_box (4 x s16)
    flag = plan.alloc(bytes(64))

    cloud = ['OFF'] + [f'B{i:02}' for i in range(1, 17)]
    lut = ['OFF'] + [f'L{i:02}' for i in range(1, 17)]
    cloud_labels = plan.alloc(b''.join(code.encode().ljust(4, b'\0') for code in cloud))
    lut_labels = plan.alloc(b''.join(code.encode().ljust(4, b'\0') for code in lut))
    cloud_titles = plan.alloc(
        b''.join((f'{code}  (Empty)' if i else 'OFF').encode().ljust(32, b'\0') for i, code in enumerate(cloud))
    )
    # The four preformatted percentages stay pinned to the same column on every strength change.
    lut_titles = plan.alloc(
        b''.join(
            (f'{code:<25}{pct:>3d}%' if i else 'OFF').encode().ljust(64, b'\0')
            for i, code in enumerate(lut)
            for pct in STRENGTH_PCTS
        )
    )
    scan = _install_scan(plan, cell, flag, fallback, cloud_titles, lut_titles)

    panels = plan.alloc(bytes(48))
    base_desc = plan.image.read(STOCK_DESC_ADDR, 17 * 28)
    c_desc = bytearray(base_desc)
    for i, ident in enumerate(cloud_ids):
        struct.pack_into('<I', c_desc, i * 28 + 20, ident)
    cloud_images = plan.alloc(bytes(c_desc))

    l_desc = bytearray(base_desc)
    for i, ident in enumerate(lut_ids):
        struct.pack_into('<I', l_desc, i * 28 + 20, ident)
    lut_images = plan.alloc(bytes(l_desc))

    def emit(source: str, size: int) -> int:
        addr = plan.alloc(bytes(size))
        plan.put(addr, assemble(source, addr, size))
        return addr

    def hook(site_info, size: int, label: str, source: str) -> int:
        site, expected = site_info
        win = len(expected)
        start = emit(source + f' ldr.w pc,={site + win + 1};', size)
        plan.edit(site, jump(site, start, win), label, expected=expected)
        return start

    active = f'{c("r12", flag)}ldr.w r12,[r12];cmp.w r12,#0;beq stock;'

    # Entry callback invoked by imenu_ok when r4 == 0x56 or 0x52: returns 1 to open 5-tile page, 0 to fallback.
    entry = emit(
        f"""push {{r1-r5,lr}}; mov r4,r0; {c('r5', flag)}movs r2,#0; str r2,[r5];
        ldr r2,[r5,#48]; cmp r2,#0; beq fail; dmb sy;
        cmp r4,#{CLOUD_CODE}; beq enter_cloud;
        cmp r4,#{LUT_CODE}; bne fail;
        {n(ensure)}
        {n(np3_get)}cmp r0,#0; beq fail; str r0,[r5,#20];
        ldr r1,[r0]; str r1,[r5,#4]; ldr r1,[r0,#16]; str r1,[r5,#40];
        {n(lut_get)}cmp r0,#0; beq fail; str r0,[r5,#24];
        ldr r1,[r0]; cmp r1,#16; bhi fail; str r1,[r5,#8];
        ldr r1,[r0,#24]; str r1,[r5,#12];
        ldr r1,[r0,#64]; cmp r1,#3; bhi fail; str r1,[r5,#36];
        {c('r0', lut_core_cell)}ldr r0,[r0]; cmp r0,#0; beq fail;
        adds r0,#17; str r0,[r5,#32];
        movs r2,#0; str r2,[r5,#16]; str r2,[r5,#28];
        movs r2,#2; str r2,[r5];
        movs r0,#1; pop {{r1-r5,pc}};
        enter_cloud: {n(ensure)}
        {n(np3_get)}cmp r0,#0; beq fail; str r0,[r5,#20];
        ldr r1,[r0]; cmp r1,#16; bhi fail; str r1,[r5,#4];
        ldr r1,[r0,#16]; str r1,[r5,#40];
        {n(lut_get)}cmp r0,#0; beq fail; str r0,[r5,#24];
        ldr r1,[r0]; str r1,[r5,#8]; ldr r1,[r0,#24]; str r1,[r5,#12];
        {c('r0', np3_core_cell)}ldr r0,[r0]; cmp r0,#0; beq fail;
        adds r0,#5; str r0,[r5,#32];
        movs r2,#0; str r2,[r5,#16]; str r2,[r5,#28];
        movs r2,#1; str r2,[r5];
        movs r0,#1; pop {{r1-r5,pc}};
        fail: movs r0,#0; pop {{r1-r5,pc}};""",
        384,
    )
    plan.put(int(ok_hook_cell, 16), struct.pack('<I', entry | 1))

    preview = emit(
        f"""push {{r4-r6,lr}}; {c('r4', flag)}ldr r0,[r4];
        cmp r0,#1; ite eq; ldreq r5,[r4,#20]; ldrne r5,[r4,#24];
        ldr r6,[r5]; str r1,[r5]; dmb ish;
        mov r0,r5; movs r2,#1; ldr r3,[r4,#32]; blx r3;
        cmp r0,#1; beq ok; str r6,[r5]; dmb ish; b done;
        ok: str r0,[r4,#28]; done: pop {{r4-r6,pc}};""",
        96,
    )

    strength_step = emit(
        f"""push {{r4-r6,lr}}; {c('r4', flag)}ldr r5,[r4,#24];
        ldr r2,[r5]; cbz r2,done;
        ldr r6,[r5,#64]; adds r0,r6,r1; cmp r0,#3; bhi done;
        str r0,[r5,#64]; dmb ish;
        mov r0,r5; mov r1,r2; movs r2,#1; ldr r3,[r4,#32]; blx r3;
        cmp r0,#1; beq applied;
        str r6,[r5,#64]; dmb ish; b done;
        applied: str r0,[r4,#28]; {n(STOCK_TITLE_REFRESH)}
        done: pop {{r4-r6,pc}};""",
        128,
    )

    hook(
        SITE_DESC,
        112,
        'Color five-tile: thumbnail descriptors',
        f"""mov r3,r10; mov r2,r4; mov r1,r6; mov r0,r11;
        {active} cmp r3,#17; bhs stock;
        cmp.w r12,#1; beq is_cloud;
        {c('r1', lut_images)}b calc;
        is_cloud: {c('r1', cloud_images)}
        calc: rsb r12,r3,r3,lsl #3; add.w r1,r1,r12,lsl #2; stock: nop;""",
    )

    label_override = emit(
        f"""{active} cmp r4,#17; bhs stock;
        cmp.w r12,#1; beq is_cloud;
        {c('r0', lut_labels)}b calc;
        is_cloud: {c('r0', cloud_labels)}
        calc: add.w r0,r0,r4,lsl #2; stock: ldr.w pc,=0x103cbbe1;""",
        96,
    )
    hook(
        SITE_LABEL_A,
        64,
        'Color five-tile: tile labels (A)',
        f'ldr.w r0,[fp,r4,lsl #3]; uxth r1,r5; {c("r12", label_override | 1)}bx r12;',
    )
    hook(
        SITE_LABEL_B,
        64,
        'Color five-tile: tile labels (B)',
        f'add.w r0,fp,r4,lsl #3; uxth r1,r5; ldr r0,[r0,#4]; {c("r12", label_override | 1)}bx r12;',
    )

    title_lut_code = (
        f'{c("r2", flag)}ldr r2,[r2,#24]; ldr r2,[r2,#64]; cmp r2,#3; it hi; movhi r2,#0;'
        f'orr r1,r2,r1,lsl #2; {c("r6", lut_titles)}add.w r6,r6,r1,lsl #6; b show;'
    )
    hook(
        SITE_TITLE,
        160,
        'Color five-tile: title text',
        f"""mov r5,r0; {active} sub.w r1,r4,#0x8000; cmp r1,#17; bhs stock;
        cmp.w r12,#1; beq is_cloud;
        {title_lut_code}
        is_cloud: {c('r6', cloud_titles)}add.w r6,r6,r1,lsl #5;
        show: movs r4,#200; movs r7,#2; mov r0,r6; ldr.w pc,=0x103cb303;
        stock: ldr r0,=0xc182d0ac; ldrb r0,[r0,#7]; cmp r0,#2;""",
    )

    hook(
        SITE_PAGES,
        128,
        'Color five-tile: 4 pages & initial slot',
        f"""ldr r0,[sp,#8]; {active} movs r0,#4; str r0,[r11,#48];
        ldr r0,=0xc187f178; add.w r8,r0,r6,lsl #5; add.w r8,r8,r6,lsl #4;
        {c('r0', flag)}cmp.w r12,#1; ite eq; ldreq r0,[r0,#4]; ldrne r0,[r0,#8];
        stock: movs r1,#5; .byte 0x90,0xfb,0xf1,0xf9; movs r5,#0; ldr.w pc,=0x103cb927;""",
    )

    hook(
        SITE_FOCUS,
        160,
        'Color five-tile: private panel descriptor',
        f"""{active} {c('r1', panels)}add.w r1,r1,r6,lsl #4;
        add.w r1,r1,r6,lsl #3; ldr r2,[r5,#40]; movs r3,#0;
        copy: ldr r0,[r2,r3]; str r0,[r1,r3]; adds r3,#4; cmp r3,#24; blo copy;
        movs r0,#17; strh r0,[r1,#20]; str r1,[r5,#40]; mov.w r8,#0;
        {c('r0', flag)}cmp.w r12,#1; ite eq; ldreq r0,[r0,#4]; ldrne r0,[r0,#8];
        add.w r0,r0,#0x8000;
        stock: uxth r4,r0; mov r0,r5; mov r1,r4; {n(0x1045D54C)}""",
    )

    hook(
        SITE_PC_PREVIEW,
        80,
        'Color five-tile: suppress stock PC preview',
        f"""{active} movs r0,#0; pop {{r4-r6,pc}};
        stock: ldrh r2,[r0,#24]; movw r4,#0x526; ldrh r3,[r0,#22];""",
    )

    hook(
        SITE_INPUT,
        384,
        'Color five-tile: keys, dials, touch, strength, OK',
        f"""push {{r4-r6,lr}}; mov r5,r0; {n(0x103CD254)}
        {active} cmp r5,#0x13; beq stock; cmp r5,#0x14; beq stock; cmp r5,#0x1f; beq stock;
        {c('r6', flag)}cmp r5,#0x58; beq touch; cmp r5,#0x1b; bne keys;
        touch: mov r4,r0; movs r0,#0; movs r1,#0; {n(0x103CD2D8)} mov r0,r4;
        keys: ldrh r1,[r0,#22]; ldrh r2,[r0,#24];
        cmp r1,#4; bhi stay; cmp r2,#15; bhi stay;
        add r1,r2; cmp r1,#16; bhi stay;
        cmp r5,#0x45; beq left; cmp r5,#3; beq left;
        cmp r5,#0x46; beq right; cmp r5,#2; beq right;
        ldr r3,[r6]; cmp r3,#2; bne not_str;
        cmp r5,#4; beq str_up; cmp r5,#0x48; beq str_up;
        cmp r5,#5; beq str_dn; cmp r5,#0x47; beq str_dn;
        not_str: cmp r5,#0x58; beq sync; cmp r5,#0x1b; bne stay;
        sync: mov r4,r1; ldr r3,[r6];
        cmp r3,#1; ite eq; ldreq r0,[r6,#20]; ldrne r0,[r6,#24];
        ldr r0,[r0]; cmp r1,r0; beq matched;
        {n(preview)}cmp r0,#1; bne stay;
        matched: cmp r5,#0x58; beq stock;
        ldr r3,[r6]; cmp r3,#1; ite eq; ldreq r0,[r6,#20]; ldrne r0,[r6,#24];
        ldr r0,[r0]; cmp r4,r0; bne stay;
        ldr r0,[r6,#28]; cbz r0,close;
        cmp r3,#1; beq do_cloud_save;
        {n(lut_save)}cmp r0,#1; bne stay;
        cbnz r4,mark_ok; ldr r2,[r6,#24]; movs r1,#0; str r1,[r2,#24]; b mark_ok;
        do_cloud_save: {n(np3_save)}cmp r0,#1; bne stay;
        mark_ok: str r0,[r6,#16];
        close: movs r5,#0x1f; b stock;
        left: cbz r1,stay; subs r1,#1; movs r5,#3; b move;
        right: cmp r1,#16; bhs stay; adds r1,#1; movs r5,#2;
        move: {n(preview)}b stock;
        str_up: mov.w r1,#-1; {n(strength_step)}b stay;
        str_dn: movs r1,#1; {n(strength_step)}
        stay: movs r0,#0; pop {{r4-r6,pc}}; stock: nop;""",
    )

    hook(
        SITE_PC_CLEANUP,
        80,
        'Color five-tile: suppress stock PC cleanup',
        f"""{active} bx lr;
        stock: ldr r0,=0xc182d0ac; push {{r4-r6,lr}}; movw r4,#0x526; ldrb r0,[r0,#7];""",
    )

    hook(
        SITE_EXIT,
        256,
        'Color five-tile: unified cancel/exit restore',
        f"""{active} {c('r4', flag)}ldr r0,[r4,#16]; cmp r0,#0; bne clear;
        ldr r0,[r4,#28]; cmp r0,#0; beq clear;
        ldr r0,[r4]; cmp r0,#2; beq cancel_lut;
        ldr r1,[r4,#4]; {n(preview)}
        ldr r1,[r4,#8]; cmp r1,#0; beq clear;
        ldr r5,[r4,#24]; str r1,[r5]; dmb ish;
        {c('r3', lut_core_cell)}ldr r3,[r3]; cmp r3,#0; beq lut_st; adds r3,#17;
        mov r0,r5; movs r2,#1; blx r3;
        lut_st: ldr r0,[r4,#12]; str r0,[r5,#24]; b clear;
        cancel_lut: ldr r5,[r4,#24]; ldr r0,[r4,#36]; str r0,[r5,#64]; dmb ish;
        ldr r1,[r4,#8]; {n(preview)}
        ldr r1,[r4,#8]; cmp r1,#0; beq restore_cloud;
        ldr r0,[r4,#12]; str r0,[r5,#24];
        restore_cloud: ldr r1,[r4,#4]; cmp r1,#0; beq clear;
        ldr r5,[r4,#20]; ldr r0,[r4,#40]; str r0,[r5,#16];
        str r1,[r5]; dmb ish;
        {c('r3', np3_core_cell)}ldr r3,[r3]; cmp r3,#0; beq clear; adds r3,#5;
        mov r0,r5; movs r2,#1; blx r3;
        clear: movs r0,#0; str r0,[r4]; stock: pop.w {{r4-r6,lr}}; movs r0,#0; ldr.w pc,=0x10456ba7;""",
    )

    badge_draw = None
    if overlay:
        # Authentic Nikon front-dial icon (0x09BA from stock ROM) right beside fixed '%' (x=632, y=212).
        # Transparent background + default VG_BLEND_SRC_OVER; left name & right '%' are both native font 0x13.
        from ..card.ready_banner import descriptor as vg_descriptor, PIXEL_ALIGN
        from .photo_lut import VG_IMAGE, VG_RECT, VG_GETI, VG_SETI, VG_BLEND, VG_BLEND_SRC

        plan.alloc(bytes((-plan.address) % PIXEL_ALIGN))
        icon_pixels = plan.alloc(render_front_dial_icon(plan.image))
        icon_desc = plan.alloc(vg_descriptor(icon_pixels, BADGE_W, BADGE_H, BADGE_X, BADGE_Y))

        portrait_ctrl = plan.features.get('portrait_ui_control')
        if portrait_ctrl:
            p_get = int(portrait_ctrl['functions']['portrait_get'], 16) & ~1
            bypass_on = f'{n(p_get)}mov r5,r0;cbz r0,byp_on;ldr r1,[r5,#12];str r1,[sp,#0x20];movs r1,#1;str r1,[r5,#12];byp_on:'
            bypass_off = 'cbz r5,byp_off;ldr r1,[sp,#0x20];str r1,[r5,#12];byp_off:'
        else:
            bypass_on = bypass_off = ''

        badge_erase = emit(
            f"""push {{r4-r6,lr}}; sub sp,#0x28; mov r4,r0;
            ldrsh.w r0,[r4,#56]; ldrsh.w r1,[r4,#58];
            ldrsh.w r2,[r4,#60]; ldrsh.w r3,[r4,#62];
            subs r2,r2,r0; ble er_zero; subs r1,r3,r1; ble er_zero; rsb r3,r3,#480;
            str r0,[sp]; str r3,[sp,#4]; str r2,[sp,#8]; str r1,[sp,#12];
            movs r0,#0; str r0,[sp,#16]; str r0,[sp,#20]; str r0,[sp,#24];
            movw r0,#{VG_BLEND}; {n(VG_GETI)} mov r6,r0;
            movw r0,#{VG_BLEND}; movw r1,#{VG_BLEND_SRC}; {n(VG_SETI)}
            {bypass_on}
            mov r0,sp; {n(VG_RECT)}
            {bypass_off}
            movw r0,#{VG_BLEND}; mov r1,r6; {n(VG_SETI)}
            er_zero: movs r0,#0; str r0,[r4,#44];
            add sp,#0x28; pop {{r4-r6,pc}};""",
            256,
        )

        badge_draw = emit(
            f"""push {{r4-r6,lr}}; sub sp,#0x60;
            {c('r0', TARGET)}ldrb r0,[r0]; cmp r0,#{OSD_TARGET}; bne out;
            {c('r0', UI_SERVICE_PHASE)}ldrb r0,[r0]; cmp r0,#1; beq ph_ok; cmp r0,#2; bne out;
            ph_ok: {c('r4', flag)}ldr r0,[r4]; cmp r0,#2; bne hide_exit;
            ldr r1,[r4,#24]; cmp r1,#0; beq hide_off;
            ldr r0,[r1]; cmp r0,#0; beq hide_off;
            {c('r0', MS_CLOCK)}ldr r6,[r0];
            ldr r0,[r4,#44]; cmp r0,#0; beq do_draw;
            ldr r0,[r4,#52]; subs r0,r6,r0; cmp r0,#{BADGE_REDRAW_MS}; blo out;
            do_draw: {c('r1', icon_desc)}
            mov r0,sp; movs r2,#0x5c; {n(0x10199BDC, thumb=False)}
            mov r0,sp; {n(VG_IMAGE)}
            ldrd r0,r1,[sp,#0x18]; strd r0,r1,[r4,#56];
            movs r0,#1; str r0,[r4,#44]; str r6,[r4,#52]; b out;
            hide_off: movs r0,#0; str r0,[r4,#44]; b out;
            hide_exit: ldr r0,[r4,#44]; cmp r0,#0; beq out;
            mov r0,r4; {n(badge_erase)}
            out: add sp,#0x60; pop {{r4-r6,pc}};""",
            352,
        )
        plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [badge_draw]

    plan.features['color_five_ui'] = dict(
        camera_verified=False,
        scan=scan,
        flag=hex(flag),
        entry=hex(entry | 1),
        cloud_ids=[hex(i) for i in cloud_ids],
        lut_ids=[hex(i) for i in lut_ids],
        layout='plan-a-native-fixed-width-plus-09ba' if overlay else 'title-strength-v1',
        badge_draw=hex(badge_draw | 1) if badge_draw else None,
        badge_box=[BADGE_X, BADGE_Y, BADGE_W, BADGE_H] if overlay else None,
    )
