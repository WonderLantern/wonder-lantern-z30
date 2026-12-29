# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20 auto-area bird option. Only linked into the Flow card."""

import struct

from ...assembly import assemble, constant as c, invoke, jump
from ..menu import text
from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 1001
PAGE = ListPage(
    'birdv1',
    PAGE_INDEX,
    ('Auto-area AF (birds)', ('自动区域AF(鸟类)', '自動區域AF(鳥類)')),
    [
        Option(('AF + history', ('对焦点和时序', '對焦點和時序'))),
        Option(('AF only', ('仅对焦点', '僅對焦點'))),
        Option(('Single frame', ('单帧', '單幀'))),
    ],
    choice='late',
    slots=own_slots('birdv1'),
    save=Save(0x33424C57, 'WL-BIRD3.CFG'),
)
# object, rows, area key, auto subject key, animal row, init, animal commit
PAGES = (
    (0xC18341C4, 10, 0x56D, 0x58C, 0x1868, 0x1049E499, 0x1049E619),
    (0xC183597C, 8, 0xC2B, 0xC3D, 0x1AA0, 0x1048C373, 0x1048C4AD),
)


def _code(plan, source, size=96):
    addr = plan.alloc(bytes(size))
    plan.put(addr, assemble(source, addr, size))
    return addr


# Independent of the WLB3 strategy. Two checked boolean words, then two
# reserved words. Only the menu task writes. Frame processing never touches SD.
AREA_TAG = int.from_bytes(b'WBA1', 'little')


TILES = (0xC18431FC, 0xC1865474)


def _status_icons(plan, masks, state):
    # Bind before widget comparison. Substituting PNGs at image lookup
    # leaves the live view and i-menu cache keys unchanged.
    def bind(site, expected, source, name):
        old = bytes.fromhex(expected)
        stub = _code(plan, source + c('r12', site + len(old) + 1) + 'bx r12;', 112)
        plan.edit(site, jump(site, stub, len(old)), name, expected=old)
        return stub

    im = plan.image
    if im.words(0x10326644, 2) != (0x1073F28C, 0x1073F2A0) or any(
        im.read(start + 18, 2) != struct.pack('<H', resource)
        for start, resource in [(0x1073F28C, 0x158D), (0x1073F2A0, 0x1589)]
    ):
        raise ValueError('Unexpected HUD auto-area pair')
    hud = bind(
        0x10326614,
        '0b49002231f810300a4931f81000',
        f"""
        cmp r0,#9; bne stock;
        {c('r1', 0xC237CBB1)} ldrb r1,[r1]; cmp r1,#1; bhi stock;
        {c('r2', state)} ldr r2,[r2,r1,lsl #2]; cbz r2,stock;
        movw r3,#{masks[0x158D]}; movw r0,#{masks[0x1589]}; b finish;
        stock: {c('r1', 0x1073F28C)} ldrh r3,[r1,r0,lsl #1];
        {c('r1', 0x1073F2A0)} ldrh r0,[r1,r0,lsl #1];
        finish: movs r2,#0;
    """,
        'Bird AF: live view fill and outline',
    )
    parents = []
    for bank, (site, expected, row) in enumerate(
        (
            (0x10490576, '606ab9b20022c6f794ff', 'r7'),
            (0x104898AA, '606ab1b20022cdf7fafd', 'r6'),
        )
    ):
        parents.append(
            bind(
                site,
                expected,
                f"""
            movw r0,#0x156a; cmp r5,r0; bne stock;
            {c('r0', state + 4 * bank)} ldr r0,[r0]; cbz r0,stock;
            movw r5,#{masks[0x156A]};
            stock: ldr r0,[r4,#0x24]; uxth r1,{row}; movs r2,#0;
            {invoke(0x104574A8)}
        """,
                'Bird AF: shooting menu summary',
            )
        )
    # A card can finish loading after the first live-view frame. Wait for
    # the GUI's own refresh with a visible AF widget; do not draw from the
    # loader task or start another repaint. Preserve the original screen mask.
    if (
        im.words(0x10324648, 1) != (0x10453AC3,)
        or im.words(0x1073E95C, 1) != (0x10326545,)
        or im.words(0x1073F83C, 1) != (0xC1822B70,)
        or im.words(0xC1822B9C, 2) != (2, 0xC1822B10)
    ):
        raise ValueError('Unexpected GUI refresh handler')
    refresh = bind(
        0x1032431C,
        'ca4803212ff144fe',
        f"""
        {c('r0', state + 20)} ldr r1,[r0]; cbz r1,draw;
        {c('r1', 0xC1822B10)} ldrb r1,[r1,#1]; cmp r1,#1; bne draw;
        movs r1,#0; str r1,[r0]; push {{r2,lr}}; {invoke(0x10326544)} pop.w {{r2,lr}};
        draw: {c('r0', 0x10453AC3)} movs r1,#3; {invoke(0x10453FAC)}
    """,
        'Bird AF: refresh restored HUD once on the GUI task',
    )
    return hud, parents, refresh


def _state(plan, f, page, state):
    from . import bird_strip

    masks = {
        0x156A: bird_strip.icon(plan, 72, 36),
        0x1589: bird_strip.icon(plan, 50, 36, outline=True),
        0x158D: bird_strip.icon(plan, 46, 32),
    }
    page['masks'] = masks
    hud, parents, refresh = _status_icons(plan, masks, state)
    tiles = _code(
        plan,
        ''.join(
            f"""
        {c('r2', state + 4 * bank)} ldr r2,[r2]; movw r3,#0x158d;
        cbz r2,selected{bank}; movw r3,#{masks[0x158D]}; selected{bank}: mov r2,r3;
        {c('r3', tile)} str r2,[r3];
    """
            for bank, tile in enumerate(TILES)
        )
        + 'dmb ish; bx lr;',
        96,
    )

    # r0 is the flag address, r1 is the requested boolean. A failed
    # write leaves the in-memory choice usable and the next commit retries.
    change = _code(
        plan,
        f"""
        push {{r4,lr}}; {c('r4', state)}
        ldr r2,[r0]; cmp r2,r1; bne update;
        ldr r2,[r4,#16]; cmp r2,#1; bne done;
        update: str r1,[r0]; {invoke(tiles)}
        {c('r0', AREA_TAG)} mov r1,r4; {invoke(f['cfg_write'])}
        rsb r0,r0,#1; str r0,[r4,#16];
        done: pop {{r4,pc}};
    """,
        112,
    )
    page['change'] = change
    # Called after the framework's boot_ensure. Invalid records never
    # turn an ordinary animal selection into bird recognition.
    restore = _code(
        plan,
        f"""
        push {{r4,lr}}; sub sp,#16; {c('r0', AREA_TAG)} mov r1,sp; {invoke(f['cfg_read'])}
        cmp r0,#1; bne done; ldr r0,[sp]; ldr r1,[sp,#4]; orr r2,r0,r1; cmp r2,#1; bhi done;
        ldr r2,[sp,#8]; ldr r3,[sp,#12]; orrs r2,r3; bne done;
        {c('r4', state)} str r0,[r4]; str r1,[r4,#4]; {invoke(tiles)}
        orrs r0,r1; str r0,[r4,#20];
        done: movs r0,#1; add sp,#16; pop {{r4,pc}};
    """,
        128,
    )
    plan.on_load(restore)
    plan.features['bird_status'] = dict(
        flags=state,
        change=change,
        restore=restore,
        tag=AREA_TAG,
        hud=hud,
        refresh=refresh,
        parents=parents,
        masks=masks,
    )


def commit_code(page, bank, enable):
    # This is also used inside stock prologues. Preserve argument registers,
    # link register and eight-byte stack alignment for the config store.
    return f"""
        push {{r0-r4,lr}}; {c('r0', page['bird_flags'] + 4 * bank)}
        movs r1,#{enable}; {invoke(page['change'])} pop.w {{r0-r4,lr}};
    """


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    # Separate flags per AF property bank. Never store a non-stock enum in camera settings.
    state = plan.alloc(bytes(24))
    _state(plan, f, page, state)
    page['bird_flags'] = state
    plan.birdv1_choice = _code(
        plan,
        f"""
        push {{r4,lr}}; {c('r4', state)} {c('r0', 0xC237C7B4)}
        ldrb r1,[r0,#0x44]; cmp r1,#6; bne off;
        ldrb r1,[r0,#0x3fd]; cmp r1,#0; bne second;
        {c('r0', 0x58C)} b check;
        second: adds r4,#4; {c('r0', 0xC3D)}
        check: ldr r1,[r4]; cbz r1,off;
        {invoke(0x10465984)} cmp r0,#2; bne off;
        {invoke(f['birdv1_choice'])} adds r0,#2; pop {{r4,pc}};
        off: movs r0,#0; pop {{r4,pc}};
    """,
        128,
    )
    return page


def finish(plan, f, extension, identifiers):
    plan.features['bird_v1_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        profiles=['AF + history', 'AF only', 'Single frame'],
        setting='WLB3',
        selection='AF-area mode, photo/movie flags in WL.CFG WBA1',
    )


def install(plan, f, page, menu):
    from ..menu.framework import seed_record
    from . import bird_strip

    bank = menu['bird_area']
    obj, count, area, subject, animal, init, commit = PAGES[bank]
    bird_strip.install(plan, f, page, bank)
    mask = page['masks'][0x156A]
    im = plan.image
    source = im.rom(im.words(obj + 40, 1)[0])
    header = im.words(source, 6)
    controls = im.read(header[3], 28 * count)
    proto = list(struct.unpack('<7I', controls[-28:]))
    original = im.words(im.words(obj + 16, 1)[0], 1)[0]
    if original != init or (header[5] & 65535) != count or proto[-1] != animal or proto[0] != 0x61C:
        raise ValueError('Unexpected AF-area page')
    if proto[5] != 0x156A:
        raise ValueError('Unexpected animal row mask')
    (ident,) = menu['ids']
    flag = page['bird_flags'] + bank * 4
    name = menu['name']

    def table(style):
        row = proto.copy()
        row[5] = mask
        row[0], row[4], row[6] = page['root_slot'], style, ident
        return plan.alloc(controls + struct.pack('<7I', *row))

    ascii_table = table(0x1201)
    text.configure_entry(plan, f, ascii_table, table(0x3001), menu['select'])
    # Preserve OK, touch, return, help and scroll behavior. Commit through the
    # animal handler for the stock auto-area DSP stream; only our flag differs.
    events = []
    hooks = []
    for index in [*range(count), count - 1]:
        start = im.words(header[4] + 4 * index, 1)[0]
        data = bytearray()
        seen = set()
        for j in range(24):
            event, handler, check, action = im.words(start + 16 * j, 4)
            if event in (0x256, 0x27E):
                if not handler or (index == count - 1 and handler != commit):
                    raise ValueError('Unexpected AF-area commit')
                enable = int(len(events) == count)
                wrapped = _code(
                    plan,
                    f"""
                    {commit_code(page, bank, enable)}
                    {c('r12', handler)} bx r12;
                """,
                    56,
                )
                hooks.append((wrapped, handler))
                handler = wrapped | 1
                seen.add(event)
            data.extend(struct.pack('<4I', event, handler, check, action))
            if event == 0x31E:
                break
        if event != 0x31E or len(seen) != 2:
            raise ValueError('Incomplete AF-area event list')
        events.append(plan.alloc(data))

    dispatch = plan.alloc(struct.pack(f'<{len(events)}I', *events))
    plan.edit(source + 12, struct.pack('<2I', ascii_table, dispatch), name + ' controls')
    plan.edit(source + 20, struct.pack('<I', header[5] + 1), name + ' count')
    entry = _code(
        plan,
        f"""
        push {{r0-r6,lr}}; mov r4,r0; {invoke(f[menu['select']])} {invoke(f['labels'])}
        ldmia.w sp,{{r0-r3}}; {invoke(init)} mov r5,r0;
        {c('r0', flag)} ldr r0,[r0]; cmp r0,#0; beq done;
        {c('r0', area)} {invoke(0x10465984)} cmp r0,#6; bne done;
        {c('r0', subject)} {invoke(0x10465984)} cmp r0,#2; bne done;
        mov r0,r4; {c('r1', animal)} movs r2,#0; {invoke(0x1045F7C8)}
        {invoke(0x10460B34)} cmp r0,#1; beq mark;
        mov r0,r4; {c('r1', ident)} {invoke(0x1045D54C)}
        mark: mov r0,r4; {c('r1', ident)} movs r2,#1; {invoke(0x1045F7C8)}
        done: mov r0,r5; add sp,#16; pop {{r4-r6,pc}};
    """,
        240,
    )
    seed_record(plan, obj, entry, name)
    plan.features[name] = dict(
        flag=flag,
        entry=entry,
        init=init,
        ident=ident,
        hooks=hooks,
        select=f[menu['select']],
        labels=f['labels'],
        profile=f['birdv1_choice'],
        choice=plan.birdv1_choice,
        dispatch=dispatch,
        controls=ascii_table,
    )
