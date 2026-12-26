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
import io
import struct
from pathlib import Path

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu import images

THUMB_SIZE = (102, 76)
BADGE_W, BADGE_H = 112, 32               # width multiple of 16, height multiple of 8 (VG_IMAGE)
BADGE_X, BADGE_Y = 540, 232              # flush with tile #5 right edge (540+112=652), title row
STOCK_DESC_ADDR = 0x11F81C94 + 0x7E3E4   # 37 x 28-byte Picture Control image descriptors in ROM
STOCK_OK_EVENT = 0x103DF769              # stock Picture Control OK -> event (4, 0x100002)
STOCK_TITLE_REFRESH = 0x103CB296         # zero-arg title widget refresh on active display
TARGET, OSD_TARGET = 0xC1808758, 2
UI_SERVICE_PHASE = 0xC181F6FC
MS_CLOCK, BADGE_REDRAW_MS = 0xC18EB098, 150

# OEM 5-tile page hook sites (Z30 C 1.20)
SITE_DESC = (0x103CBB4C, 8)
SITE_LABEL_A = (0x103CBBC0, 8)           # call-free: ldr.w r0,[fp,r4,lsl #3]; uxth r1,r5; b 0x103cbbe0
SITE_LABEL_B = (0x103CBBD8, 8)           # call-free: add.w r0,fp,r4,lsl #3; uxth r1,r5; ldr r0,[r0,#4]
SITE_TITLE = (0x103CB2C4, 8)
SITE_PAGES = (0x103CB8CE, 10)
SITE_FOCUS = (0x103CBEAC, 10)
SITE_PC_PREVIEW = (0x103CB25C, 8)
SITE_INPUT = (0x103CCE5C, 8)
SITE_PC_CLEANUP = (0x103CC126, 10)
SITE_EXIT = (0x103CC248, 10)

STRENGTH_PCTS = (100, 75, 50, 25)
CLOUD_CODE = 0x56
LUT_CODE = 0x52


def _default_sample_path() -> Path:
    return Path(__file__).resolve().parents[3] / 'wl_builder' / 'samples' / 'temple.jpg'


def _render_yf4_rows(prefix: str, yf4_dir: Path | None, sample_path: Path | None = None):
    """Render 17 (code, name, png_bytes) tuples for OFF + 01..16.

    When `yf4_dir` contains valid ZYF4 files with MP01/HS01/RG01 blocks, renders
    each recipe using the RGB65 forward model; missing slots fall back to the
    base sample thumbnail and generic slot name so builds never fail offline.
    """
    from PIL import Image, ImageOps
    import numpy as np
    from ...host.cloud_np3 import whitebox_compiler as model

    sample = sample_path or _default_sample_path()
    original = ImageOps.fit(Image.open(sample).convert('RGB'), THUMB_SIZE, method=Image.Resampling.LANCZOS)
    pre = model.invert_stock_to_pre_lin(np.asarray(original) / 255.0)
    rows = []
    for i in range(17):
        code = f'{prefix}{i:02d}' if i else 'OFF'
        if i == 0:
            name = 'OFF'
            pic = original
        else:
            name = f'Slot {i:02d}'
            pic = original
            if yf4_dir is not None:
                fname = f'B{i:02d}.YF4' if prefix == 'B' else f'LUT{i:02d}.YF4'
                fpath = Path(yf4_dir) / fname
                if fpath.is_file():
                    with fpath.open('rb') as fp:
                        buf = fp.read(1024)
                    if (len(buf) == 1024 and buf[:4] == b'ZYF4'
                            and [buf[k:k + 4] for k in (96, 240, 512)] == [b'MP01', b'HS01', b'RG01']):
                        raw_name = buf[48:96].split(b'\0')[0].decode('ascii', 'ignore').strip()
                        if raw_name:
                            name = raw_name[:22]
                        mp = dict(cmat=struct.unpack_from('<9h', buf, 104),
                                  y2c=struct.unpack_from('<5H', buf, 226))
                        mat, gain = model._mp_floats_from_dict(mp)
                        curves = model._rg_float_from_q(np.frombuffer(buf, '<u2', 195, 520).reshape(3, 65))
                        sectors = np.frombuffer(buf, '<i2', 128, 248).reshape(32, 4)
                        rgb = model.b16_forward_rgb65_hsl(pre, curves, mat, gain, sectors)
                        pic = Image.fromarray(np.rint(rgb * 255).astype('uint8'))
        buf = io.BytesIO()
        pic.convert('RGBA').save(buf, 'PNG', optimize=True)
        rows.append((code, name, buf.getvalue()))
    return rows


def _load_badge_font(size: int):
    from PIL import ImageFont
    for path in (
        '/System/Library/Fonts/Supplemental/Arial Bold.ttf',
        '/System/Library/Fonts/Helvetica.ttc',
        '/System/Library/Fonts/SFNS.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
    ):
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                pass
    return ImageFont.load_default()


def _draw_nikon_front_dial(img, x0: int, y0: int, size: int = 28):
    """Draw the authentic Nikon sub-command (front) dial icon: dome cap + flat base + top curved double-arrow.

    Rendered at 4x supersampling and downsampled with LANCZOS for crisp anti-aliased outlines
    matching the stock Nikon Z30 front-dial symbol shown on double-row i-menu strips.
    """
    from PIL import Image, ImageDraw
    s = 4
    w, h = size * s, size * s
    hi = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi)
    black = (0, 0, 0, 255)
    fill = (210, 214, 220, 255)
    white = (248, 250, 252, 255)

    # 1. Top curved double-headed arrow (◄══►) matching Nikon's front-dial icon
    # Outer black outline polygon + inner silver-white fill
    arrow_outer = [
        (4, 10), (14, 1), (18, 6), (26, 4), (36, 4), (44, 6), (48, 1), (58, 10),
        (56, 17), (43, 17), (45, 13), (36, 11), (26, 11), (17, 13), (19, 17), (6, 17),
    ]
    # Scale from 62x62 reference grid to w x h
    sc = lambda pts: [(p[0] * w / 62.0, p[1] * h / 62.0) for p in pts]
    d.polygon(sc(arrow_outer), fill=black)
    arrow_inner = [
        (8, 10), (14, 5), (16, 9), (26, 7), (36, 7), (46, 9), (48, 5), (54, 10),
        (52, 14), (47, 14), (48, 11), (36, 9), (26, 9), (14, 11), (15, 14), (10, 14),
    ]
    d.polygon(sc(arrow_inner), fill=white)

    # 2. Semi-circular dome cap facing UP (y=20..49)
    dome_box = (8 * w / 62.0, 20 * h / 62.0, 54 * w / 62.0, 74 * h / 62.0)
    d.chord(dome_box, start=180, end=360, fill=fill, outline=black, width=int(3.2 * s / 2))

    # 3. Flat rectangular base bar under dome (y=47..56)
    base_box = (6 * w / 62.0, 47 * h / 62.0, 56 * w / 62.0, 57 * h / 62.0)
    d.rectangle(base_box, fill=fill, outline=black, width=int(3.0 * s / 2))

    icon = hi.resize((size, size), Image.Resampling.LANCZOS)
    img.alpha_composite(icon, (x0, y0))


def render_strength_badges():
    """Render 4 raw RGBA8888 (VG_sABGR_8888) 112x32 buffers: 100%, 75%, 50%, 25% + Nikon front-dial icon."""
    from PIL import Image, ImageDraw
    font = _load_badge_font(22)
    yellow = (245, 200, 25, 255)
    black = (0, 0, 0, 255)
    buffers = []
    for pct in STRENGTH_PCTS:
        label = f'{pct}%'
        img = Image.new('RGBA', (BADGE_W, BADGE_H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        # Right-aligned bold yellow percentage with crisp 2px black outline (no heavy box, matches stock OSD)
        bbox = d.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = 72 - tw - bbox[0]
        ty = (BADGE_H - th) // 2 - bbox[1] - 1
        for ox in (-2, -1, 0, 1, 2):
            for oy in (-2, -1, 0, 1, 2):
                if ox or oy:
                    d.text((tx + ox, ty + oy), label, font=font, fill=black)
        d.text((tx, ty), label, font=font, fill=yellow)
        # Authentic Nikon front-dial icon (dome + top double-arrow) right of percentage
        _draw_nikon_front_dial(img, x0=78, y0=2, size=28)
        buffers.append(img.tobytes('raw', 'RGBA'))
    return buffers


def add(plan, cloud_dir: Path | None = None, lut_dir: Path | None = None,
        sample_path: Path | None = None):
    """Install the unified 5-tile preview UI for Cloud Color and Photo LUT."""
    imenu = plan.features.get('imenu_page2')
    np3_ctrl = plan.features.get('cloud_np3_control')
    lut_ctrl = plan.features.get('photo_lut_control')
    if not (imenu and np3_ctrl and lut_ctrl):
        return
    ok_hook_cell = imenu.get('ok_five_cell')
    if not ok_hook_cell:
        return

    ensure = int(plan.features['menu_framework']['functions']['ensure'], 16) & ~1
    np3_get = int(np3_ctrl['functions']['np3_get'], 16) & ~1
    np3_save = int(np3_ctrl['functions']['np3_save'], 16) & ~1
    np3_core_cell = int(np3_ctrl['core_cell'], 16)
    lut_get = int(lut_ctrl['functions']['plut_get'], 16) & ~1
    lut_save = int(lut_ctrl['functions']['plut_save'], 16) & ~1
    lut_core_cell = int(lut_ctrl['core_cell'], 16)

    cloud_rows = _render_yf4_rows('B', cloud_dir, sample_path)
    lut_rows = _render_yf4_rows('L', lut_dir, sample_path)

    # Register 17 Cloud Color PNGs (OFF + B01..B16) + 16 Photo LUT PNGs (L01..L16, sharing OFF)
    cloud_first = images.register(plan, [(png, images.PALETTE) for _, _, png in cloud_rows])
    lut_first = images.register(plan, [(png, images.PALETTE) for _, _, png in lut_rows[1:]])
    cloud_ids = tuple(range(cloud_first, cloud_first + 17))
    lut_ids = (cloud_first,) + tuple(range(lut_first, lut_first + 16))

    overlay = getattr(plan, 'overlay_available', False)

    # Session state block (64 B):
    # +0  mode (0=stock, 1=cloud, 2=photo_lut)
    # +4  orig_cloud, +8 orig_lut, +12 orig_lut_status, +16 confirmed
    # +20 np_ptr, +24 lut_ptr, +28 changed, +32 preview_cb
    # +36 orig_strength, +40 orig_cloud_pc
    # +44 badge_drawn (0/1), +48 badge_last_str, +52 badge_time, +56..63 badge_box (4 x s16)
    flag = plan.alloc(bytes(64))

    cloud_labels = plan.alloc(b''.join(code.encode().ljust(4, b'\0') for code, _, _ in cloud_rows))
    lut_labels = plan.alloc(b''.join(code.encode().ljust(4, b'\0') for code, _, _ in lut_rows))
    cloud_titles = plan.alloc(b''.join(
        (f'{code}  {name}' if i else 'OFF').encode('ascii').ljust(32, b'\0')
        for i, (code, name, _) in enumerate(cloud_rows)
    ))
    if overlay:
        # Plan 2: clean title bar (strength + front-dial icon drawn safely via VG_IMAGE overlay)
        lut_titles = plan.alloc(b''.join(
            (f'{code}  {name}' if i else 'OFF').encode('ascii').ljust(32, b'\0')
            for i, (code, name, _) in enumerate(lut_rows)
        ))
    else:
        # Fallback (flash builds without overlay): inline percentage in title bar
        lut_title_blobs = []
        for i, (code, name, _) in enumerate(lut_rows):
            for pct in STRENGTH_PCTS:
                text = f'{code} {name[:20]}  {pct}%' if i else 'OFF'
                lut_title_blobs.append(text.encode('ascii').ljust(32, b'\0'))
        lut_titles = plan.alloc(b''.join(lut_title_blobs))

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
        site, win = site_info
        start = emit(source + f' ldr.w pc,={site + win + 1};', size)
        expected = plan.image.read(site, win)
        plan.edit(site, jump(site, start, win), label, expected=expected)
        return start

    active = f'{c("r12", flag)}ldr.w r12,[r12];cmp.w r12,#0;beq stock;'

    # Entry callback invoked by imenu_ok when r4 == 0x56 or 0x52: returns 1 to open 5-tile page, 0 to fallback.
    entry = emit(f'''push {{r1-r5,lr}}; mov r4,r0; {c("r5", flag)}movs r2,#0; str r2,[r5];
        cmp r4,#{CLOUD_CODE}; beq enter_cloud;
        cmp r4,#{LUT_CODE}; bne fail;
        {n(ensure)}
        {n(np3_get)}cmp r0,#0; beq fail; str r0,[r5,#20];
        ldr r1,[r0]; str r1,[r5,#4]; ldr r1,[r0,#16]; str r1,[r5,#40];
        {n(lut_get)}cmp r0,#0; beq fail; str r0,[r5,#24];
        ldr r1,[r0]; cmp r1,#16; bhi fail; str r1,[r5,#8];
        ldr r1,[r0,#24]; str r1,[r5,#12];
        ldr r1,[r0,#64]; cmp r1,#3; bhi fail; str r1,[r5,#36];
        {c("r0", lut_core_cell)}ldr r0,[r0]; cmp r0,#0; beq fail;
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
        {c("r0", np3_core_cell)}ldr r0,[r0]; cmp r0,#0; beq fail;
        adds r0,#5; str r0,[r5,#32];
        movs r2,#0; str r2,[r5,#16]; str r2,[r5,#28];
        movs r2,#1; str r2,[r5];
        movs r0,#1; pop {{r1-r5,pc}};
        fail: movs r0,#0; pop {{r1-r5,pc}};''', 384)
    plan.put(int(ok_hook_cell, 16), struct.pack('<I', entry | 1))

    preview = emit(f'''push {{r4-r6,lr}}; {c("r4", flag)}ldr r0,[r4];
        cmp r0,#1; ite eq; ldreq r5,[r4,#20]; ldrne r5,[r4,#24];
        ldr r6,[r5]; str r1,[r5]; dmb ish;
        mov r0,r5; movs r2,#1; ldr r3,[r4,#32]; blx r3;
        cmp r0,#1; beq ok; str r6,[r5]; dmb ish; b done;
        ok: str r0,[r4,#28]; done: pop {{r4-r6,pc}};''', 96)

    strength_step = emit(f'''push {{r4-r6,lr}}; {c("r4", flag)}ldr r5,[r4,#24];
        ldr r2,[r5]; cbz r2,done;
        ldr r6,[r5,#64]; adds r0,r6,r1; cmp r0,#3; bhi done;
        str r0,[r5,#64]; dmb ish;
        mov r0,r5; mov r1,r2; movs r2,#1; ldr r3,[r4,#32]; blx r3;
        cmp r0,#1; beq applied;
        str r6,[r5,#64]; dmb ish; b done;
        applied: str r0,[r4,#28]; mvn r0,#0; str r0,[r4,#48]; {n(STOCK_TITLE_REFRESH)}
        done: pop {{r4-r6,pc}};''', 128)

    hook(SITE_DESC, 112, 'Color five-tile: thumbnail descriptors', f'''mov r3,r10; mov r2,r4; mov r1,r6; mov r0,r11;
        {active} cmp r3,#17; bhs stock;
        cmp.w r12,#1; beq is_cloud;
        {c("r1", lut_images)}b calc;
        is_cloud: {c("r1", cloud_images)}
        calc: rsb r12,r3,r3,lsl #3; add.w r1,r1,r12,lsl #2; stock: nop;''')

    label_override = emit(f'''{active} cmp r4,#17; bhs stock;
        cmp.w r12,#1; beq is_cloud;
        {c("r0", lut_labels)}b calc;
        is_cloud: {c("r0", cloud_labels)}
        calc: add.w r0,r0,r4,lsl #2; stock: ldr.w pc,=0x103cbbe1;''', 96)
    hook(SITE_LABEL_A, 64, 'Color five-tile: tile labels (A)',
         f'ldr.w r0,[fp,r4,lsl #3]; uxth r1,r5; {c("r12", label_override | 1)}bx r12;')
    hook(SITE_LABEL_B, 64, 'Color five-tile: tile labels (B)',
         f'add.w r0,fp,r4,lsl #3; uxth r1,r5; ldr r0,[r0,#4]; {c("r12", label_override | 1)}bx r12;')

    if overlay:
        title_lut_code = f'{c("r6", lut_titles)}add.w r6,r6,r1,lsl #5; b show;'
    else:
        title_lut_code = (
            f'{c("r2", flag)}ldr r2,[r2,#24]; ldr r2,[r2,#64]; cmp r2,#3; it hi; movhi r2,#0;'
            f'orr r1,r2,r1,lsl #2; {c("r6", lut_titles)}add.w r6,r6,r1,lsl #5; b show;'
        )
    hook(SITE_TITLE, 160, 'Color five-tile: title text', f'''mov r5,r0; {active} sub.w r1,r4,#0x8000; cmp r1,#17; bhs stock;
        cmp.w r12,#1; beq is_cloud;
        {title_lut_code}
        is_cloud: {c("r6", cloud_titles)}add.w r6,r6,r1,lsl #5;
        show: movs r4,#200; movs r7,#2; mov r0,r6; ldr.w pc,=0x103cb303;
        stock: ldr r0,=0xc182d0ac; ldrb r0,[r0,#7]; cmp r0,#2;''')

    hook(SITE_PAGES, 128, 'Color five-tile: 4 pages & initial slot', f'''ldr r0,[sp,#8]; {active} movs r0,#4; str r0,[r11,#48];
        ldr r0,=0xc187f178; add.w r8,r0,r6,lsl #5; add.w r8,r8,r6,lsl #4;
        {c("r0", flag)}cmp.w r12,#1; ite eq; ldreq r0,[r0,#4]; ldrne r0,[r0,#8];
        stock: movs r1,#5; .byte 0x90,0xfb,0xf1,0xf9; movs r5,#0; ldr.w pc,=0x103cb927;''')

    hook(SITE_FOCUS, 160, 'Color five-tile: private panel descriptor', f'''{active} {c("r1", panels)}add.w r1,r1,r6,lsl #4;
        add.w r1,r1,r6,lsl #3; ldr r2,[r5,#40]; movs r3,#0;
        copy: ldr r0,[r2,r3]; str r0,[r1,r3]; adds r3,#4; cmp r3,#24; blo copy;
        movs r0,#17; strh r0,[r1,#20]; str r1,[r5,#40]; mov.w r8,#0;
        {c("r0", flag)}cmp.w r12,#1; ite eq; ldreq r0,[r0,#4]; ldrne r0,[r0,#8];
        add.w r0,r0,#0x8000;
        stock: uxth r4,r0; mov r0,r5; mov r1,r4; {n(0x1045D54C)}''')

    hook(SITE_PC_PREVIEW, 80, 'Color five-tile: suppress stock PC preview', f'''{active} movs r0,#0; pop {{r4-r6,pc}};
        stock: ldrh r2,[r0,#24]; movw r4,#0x526; ldrh r3,[r0,#22];''')

    hook(SITE_INPUT, 384, 'Color five-tile: keys, dials, touch, strength, OK', f'''push {{r4-r6,lr}}; mov r5,r0; {n(0x103CD254)}
        {active} cmp r5,#0x13; beq stock; cmp r5,#0x14; beq stock; cmp r5,#0x1f; beq stock;
        {c("r6", flag)}cmp r5,#0x58; beq touch; cmp r5,#0x1b; bne keys;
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
        move: {n(preview)}cmp r0,#1; beq stock; b stay;
        str_up: mov.w r1,#-1; {n(strength_step)}b stay;
        str_dn: movs r1,#1; {n(strength_step)}
        stay: movs r0,#0; pop {{r4-r6,pc}}; stock: nop;''')

    hook(SITE_PC_CLEANUP, 80, 'Color five-tile: suppress stock PC cleanup', f'''{active} bx lr;
        stock: ldr r0,=0xc182d0ac; push {{r4-r6,lr}}; movw r4,#0x526; ldrb r0,[r0,#7];''')

    hook(SITE_EXIT, 256, 'Color five-tile: unified cancel/exit restore', f'''{active} {c("r4", flag)}ldr r0,[r4,#16]; cmp r0,#0; bne clear;
        ldr r0,[r4,#28]; cmp r0,#0; beq clear;
        ldr r0,[r4]; cmp r0,#2; beq cancel_lut;
        ldr r1,[r4,#4]; {n(preview)}
        ldr r1,[r4,#8]; cmp r1,#0; beq clear;
        ldr r5,[r4,#24]; str r1,[r5]; dmb ish;
        {c("r3", lut_core_cell)}ldr r3,[r3]; cmp r3,#0; beq lut_st; adds r3,#17;
        mov r0,r5; movs r2,#1; blx r3;
        lut_st: ldr r0,[r4,#12]; str r0,[r5,#24]; b clear;
        cancel_lut: ldr r5,[r4,#24]; ldr r0,[r4,#36]; str r0,[r5,#64]; dmb ish;
        ldr r1,[r4,#8]; {n(preview)}
        ldr r1,[r4,#8]; cmp r1,#0; beq restore_cloud;
        ldr r0,[r4,#12]; str r0,[r5,#24];
        restore_cloud: ldr r1,[r4,#4]; cmp r1,#0; beq clear;
        ldr r5,[r4,#20]; ldr r0,[r4,#40]; str r0,[r5,#16];
        str r1,[r5]; dmb ish;
        {c("r3", np3_core_cell)}ldr r3,[r3]; cmp r3,#0; beq clear; adds r3,#5;
        mov r0,r5; movs r2,#1; blx r3;
        clear: movs r0,#0; str r0,[r4]; stock: pop.w {{r4-r6,lr}}; movs r0,#0; ldr.w pc,=0x10456ba7;''')

    badge_draw = None
    if overlay:
        # Safe OpenVG overlay badge (same proven mechanism as imenu_page2's 1/2 page badge):
        # Zero widget-tree mutation. Drawn at (BADGE_X, BADGE_Y) only while mode==2 and LUT!=OFF;
        # erased cleanly via VG_RECT (VG_BLEND_SRC) when switching to OFF or leaving the page.
        from ..card.ready_banner import descriptor as vg_descriptor, PIXEL_ALIGN
        from .photo_lut import VG_IMAGE, VG_RECT, VG_GETI, VG_SETI, VG_BLEND, VG_BLEND_SRC
        badge_descs = []
        for pix in render_strength_badges():
            plan.alloc(bytes((-plan.address) % PIXEL_ALIGN))
            addr = plan.alloc(pix)
            badge_descs.append(plan.alloc(vg_descriptor(addr, BADGE_W, BADGE_H, BADGE_X, BADGE_Y)))
        desc_table = plan.alloc(struct.pack('<4I', *badge_descs))

        portrait_ctrl = plan.features.get('portrait_ui_control')
        if portrait_ctrl:
            p_get = int(portrait_ctrl['functions']['portrait_get'], 16) & ~1
            bypass_on = f'{n(p_get)}mov r5,r0;cbz r0,byp_on;ldr r1,[r5,#12];str r1,[sp,#0x20];movs r1,#1;str r1,[r5,#12];byp_on:'
            bypass_off = 'cbz r5,byp_off;ldr r1,[sp,#0x20];str r1,[r5,#12];byp_off:'
        else:
            bypass_on = bypass_off = ''

        badge_erase = emit(f'''push {{r4-r6,lr}}; sub sp,#0x28; mov r4,r0;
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
            add sp,#0x28; pop {{r4-r6,pc}};''', 256)

        badge_draw = emit(f'''push {{r4-r6,lr}}; sub sp,#0x60;
            {c("r0", TARGET)}ldrb r0,[r0]; cmp r0,#{OSD_TARGET}; bne out;
            {c("r0", UI_SERVICE_PHASE)}ldrb r0,[r0]; cmp r0,#1; beq ph_ok; cmp r0,#2; bne out;
            ph_ok: {c("r4", flag)}ldr r0,[r4]; cmp r0,#2; bne hide;
            ldr r1,[r4,#24]; cmp r1,#0; beq hide;
            ldr r0,[r1]; cmp r0,#0; beq hide;
            ldr r5,[r1,#64]; cmp r5,#3; it hi; movhi r5,#0;
            {c("r0", MS_CLOCK)}ldr r6,[r0];
            ldr r0,[r4,#44]; cmp r0,#0; beq do_draw;
            ldr r0,[r4,#48]; cmp r0,r5; bne do_draw;
            ldr r0,[r4,#52]; subs r0,r6,r0; cmp r0,#{BADGE_REDRAW_MS}; blo out;
            do_draw: {c("r0", desc_table)}ldr r1,[r0,r5,lsl #2];
            mov r0,sp; movs r2,#0x5c; {n(0x10199BDC, thumb=False)}
            mov r0,sp; {n(VG_IMAGE)}
            ldr r0,[r4,#44]; cmp r0,#0; beq save_box;
            ldrd r0,r1,[sp,#0x18]; ldrd r2,r3,[r4,#56];
            cmp r0,r2; bne erase_old; cmp r1,r3; beq mark_on;
            erase_old: mov r0,r4; {n(badge_erase)}
            save_box: ldrd r0,r1,[sp,#0x18]; strd r0,r1,[r4,#56];
            mark_on: movs r0,#1; str r0,[r4,#44]; str r5,[r4,#48]; str r6,[r4,#52]; b out;
            hide: ldr r0,[r4,#44]; cmp r0,#0; beq out;
            mov r0,r4; {n(badge_erase)}
            out: add sp,#0x60; pop {{r4-r6,pc}};''', 384)
        plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [badge_draw]

    plan.features['color_five_ui'] = dict(
        flag=hex(flag),
        entry=hex(entry | 1),
        cloud_ids=[hex(i) for i in cloud_ids],
        lut_ids=[hex(i) for i in lut_ids],
        layout='overlay-badge-v2' if overlay else 'title-strength-v1',
        badge_draw=hex(badge_draw | 1) if badge_draw else None,
        badge_box=[BADGE_X, BADGE_Y, BADGE_W, BADGE_H] if overlay else None,
    )
