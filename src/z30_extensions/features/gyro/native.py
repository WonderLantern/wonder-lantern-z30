# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Video recording > Electronic VR (page 0x104) and the movie i-menu cell."""

import struct
import zlib

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu import images, text
from . import ui

OBJECT = 0xC18359D4
IMENU = 0xC1829070
STRIP = 0xC201A288
KIND = 0x41
MOVIE_ITEM = 0x0E  # raw grid value in r9, before the two stock lookups
DESCRIPTOR = 0xC186FCD8 + 4 * KIND
# Only the strip uses these indices. No extension value reaches a Nikon property.
COMMANDS = (ui.STOCK_OFF, ui.STOCK_ON, ui.STANDARD, ui.ENHANCED, ui.NATIVE, ui.FLOW_ON)


def pack(*words):
    return struct.pack(f'<{len(words)}I', *words)


def emit(plan, source, size=128):
    address = plan.alloc(bytes(size))
    plan.put(address, assemble(source, address, size))
    return address


def install(plan, f, resources, menu, events):
    from ..menu.framework import seed_record

    im = plan.image
    source = im.rom(im.words(OBJECT + 40, 1)[0])
    header = im.words(source, 6)
    init = im.words(im.words(OBJECT + 16, 1)[0], 1)[0]
    controls = im.read(header[3], 56)
    if (
        init != 0x1048BB51
        or header[5] != 0x20002
        or im.words(header[2], 1) != (0x406,)
        or im.words(header[4], 2) != (0x1139BD24, 0x1139BE14)
        or im.words(0x113A0F8C + 16, 1) != (0x1139E974,)
        or im.words(0x1139E974 + 6 * 16, 2) != (0x256, ui.VR_OFF_FN | 1)
    ):
        raise ValueError('Unexpected movie VR controls')
    # Keep both Nikon choices, their predicates and focus marks intact. The
    # two extra rows open separate pickers, both returning to this same leaf.
    labels = (ui.PAGE.ROOT_SLOT, ui.FLOW_SLOT)

    def table(flags):
        extra = b''.join(
            pack(slot, 0xFFFF, 0xFFFF, 3, flags, 0xFFFF, ident) for slot, ident in zip(labels, menu['ids'])
        )
        return plan.alloc(controls + extra)

    ascii_table, chinese_table = table(0x1200), table(0x3000)
    text.configure_entry(plan, f, ascii_table, chinese_table, menu['select'])
    # As for stock menu leaves, parent to the tab container and let the
    # history return to Electronic VR. Its init requires a live row registry.
    parent = im.words(OBJECT + 4, 1)[0]
    seed = emit(
        plan,
        f"""
        push {{r0-r4,lr}};{n(f[menu['select']])}{n(f['ensure'])}
        {n(f['gyro_labels'])}
        pop {{r0-r4,lr}};{c('r12', init)}bx r12;""",
    )
    mode = emit(
        plan,
        f"""
        push {{r4,lr}};mov r4,r1;{n(f['gyro_commit'])}cmp r0,#1;beq done;
        mov r0,r4;{n(f['show_error'])}movs r0,#0;done:pop {{r4,pc}};""",
    )
    opens = []
    for title, options, callback, field in (
        ('Gyro e-VR', ui.EVR_LABELS, mode, 0),
        ('Gyroflow data', ('OFF', 'ON'), f['gyro_pick_gf'], ui.GYROFLOW_OFFSET),
    ):
        values = plan.alloc(pack(*(resources.alloc(s) for s in options)))
        desc = plan.alloc(pack(len(options), resources.alloc(title), values, callback | 1))
        opens.append(
            emit(
                plan,
                f"""
            push {{r4,lr}};{n(f['ensure'])}{n(f['gyro_get'])}cbz r0,done;
            ldr r1,[r0,#{field}];{c('r0', desc)}{c('r2', parent)}{n(f['picker_show'])}
            done:movs r0,#0;pop {{r4,pc}};""",
            )
        )
    # Selecting Nikon On explicitly means Nikon-only. Take over only the
    # accept events, preserving navigation and the stock return destination.
    originals = []
    for table, command, setter in ((0x1139BD24, ui.STOCK_ON, ui.EVR_ON_FN), (0x1139BE14, ui.STOCK_OFF, ui.EVR_OFF_FN)):
        choose = emit(
            plan,
            f"""
            push {{r4,lr}};{n(f['gyro_get'])}cbz r0,stock;
            ldr r1,[r0];cmp r1,#{ui.OFF};bne change;ldr r1,[r0,#8];cbz r1,stock;
            change:movs r0,#{command};{n(f['gyro_commit'])}pop {{r4,pc}};
            stock:pop.w {{r4,lr}};{c('r12', setter | 1)}bx r12;""",
        )
        originals.append(
            plan.copy_table(table, 15 * 16, [(i * 16 + 4, pack(choose | 1), pack(setter | 1)) for i in (6, 7, 11)])
        )
    dispatch = plan.alloc(pack(*originals, *(events(addr) for addr in opens)))
    rects = []
    for x, dx, w, h in ((72, 0, 702, 48), (158, 4, 670, 44), (72, 0, 152, 48)):
        rects.append(plan.alloc(b''.join(struct.pack('<4H', x, y + dx, w, y + h) for y in (120, 188, 256, 324))))
    geometry = plan.alloc(pack(4, *rects))
    plan.edit(source + 4, pack(geometry), 'Electronic VR: four-row geometry')
    plan.edit(source + 12, pack(ascii_table, dispatch), 'Electronic VR: Gyro and Gyroflow pickers')
    plan.edit(source + 20, pack(0x40004), 'Electronic VR: four visible rows')
    seed_record(plan, OBJECT, seed, 'Electronic VR: seed picker labels')
    return dict(
        page=0x104,
        controls=list(menu['ids']),
        opens=[hex(a | 1) for a in opens],
        imenu=install_strip(plan, f, resources),
    )


def icon(label):
    """64 x 32 grey masks matching the two stock electronic VR choices."""
    font = {
        'G': (14, 17, 16, 23, 17, 17, 14),
        'F': (31, 16, 16, 30, 16, 16, 16),
        '+': (0, 4, 4, 31, 4, 4, 0),
        '1': (4, 12, 4, 4, 4, 4, 14),
        ':': (0, 4, 4, 0, 4, 4, 0),
        'S': (15, 16, 16, 14, 1, 1, 30),
    }
    raw = bytearray(65 * 32)
    scale = min(4, 64 // (6 * len(label) - 1))
    for i, char in enumerate(label):
        for y, row in enumerate(font[char]):
            for x in range(5):
                if row & (16 >> x):
                    left = (64 - (6 * len(label) - 1) * scale) // 2 + (6 * i + x) * scale
                    top = (32 - 7 * scale) // 2 + y * scale
                    for j in range(top, top + scale):
                        start = j * 65 + 1 + left
                        raw[start : start + scale] = bytes([255]) * scale

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    header = struct.pack('>IIBBBBB', 64, 32, 8, 0, 0, 0, 0)
    return images.PNG_SIGNATURE + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')


def install_strip(plan, f, resources):
    """The movie Electronic VR cell owns kind 0x41. Preview only moves the
    highlight. Consume the pending selection once at the stock strip exit.
    """
    if plan.image.words(0x112FE440 + 8 * MOVIE_ITEM, 2) != (MOVIE_ITEM, KIND) or plan.image.words(
        0x112FE5E0 + 4 * MOVIE_ITEM, 1
    ) != (0x103E3DED,):
        raise ValueError('Unexpected movie i Electronic VR mapping')

    def hook(site, old, handler, name):
        old = bytes.fromhex(old)
        plan.edit(site, jump(site, handler, len(old)), 'Movie i Electronic VR: ' + name, expected=old)

    # In Open gate the only compatible choices are OFF and Gyroflow.
    # Store their two icons after the regular six for the same stock renderer.
    compact = 'og_active' in f
    ids = plan.alloc(bytes(16 if compact else 12))

    def put_icons(first):
        values = [0x1272, 0x1273, *range(first, first + 4)]
        if compact:
            values.extend((values[0], values[5]))
        plan.put(ids, struct.pack(f'<{len(values)}H', *values))

    images.defer(plan, [(icon(s), images.MASK) for s in ('GS', 'G+', 'G1:1', 'GF')], put_icons)
    # Create the stock title widgets first. Use the same localized binding
    # as the photo strip on both displays, including portrait orientation.
    from ..photo.imenu_page2 import strip_title_code

    titles = plan.alloc(pack(*(0x406 for _ in COMMANDS)))
    names = ('OFF', 'ON', *ui.EVR_LABELS[:3], ui.LABELS[ui.GYROFLOW_ROW])
    records = plan.alloc(pack(*(resources.alloc(s) for s in names)))
    bind = emit(plan, strip_title_code(f['text_bind']), 320)
    title = emit(
        plan,
        f"""
        cmp r0,#6;it hs;bxhs lr;push {{r4,lr}};
        {c('r1', records)}ldr r0,[r1,r0,lsl #2];movs r1,#{ui.FLOW_SLOT};
        movs r2,#{text.OUTLINE_STYLE};{n(f['text'])}
        movs r0,#{ui.FLOW_SLOT};{n(bind)}pop {{r4,pc}};""",
    )
    commands = plan.alloc(bytes(COMMANDS))
    # After Nikon's availability check. Resume before the separate frame-size
    # route for every other cell, including the disabled Open Gate shortcut.
    enter = emit(
        plan,
        f"""
        cmp r4,#7;beq seven;movw r0,#0x188c;{n(ui.GET)}
        cmp r0,#1;bne stock;cmp r4,#{KIND};bne stock;cmp r9,#{MOVIE_ITEM};bne stock;
        {c('r1', IMENU)}movs r0,#0;str r0,[r1,#0x3c];movs r0,#2;{n(0x103DD60A)}
        movs r0,#0;pop.w {{r1-r9,pc}};
        stock:{c('r12', 0x103DF727)}bx r12;
        seven:{c('r12', 0x103DF7AB)}bx r12;""",
    )
    hook(0x103DF71A, '072c45d041f68c0086f02ff9', enter, 'open strip')
    # state +12 is transient. The low byte is initial index + 1 (zero
    # means inactive). Bit 8 records which strip was actually opened.
    initial = f"""movw r0,#{ui.EVR};{n(ui.GET)}
        ldr r1,[r5,#8];cmp r1,#1;beq flow;cbz r0,ready;
        ldr r1,[r5];cmp r1,#{ui.OFF};ite lo;addlo r0,r1,#2;movhs r0,#1;b ready;
        flow:movs r0,#5;
        ready:adds r1,r0,#1;"""
    icons = f'movs r0,#6;{c("r1", ids)}'
    decode = ''
    if compact:
        short_title = emit(
            plan,
            f"""cmp r0,#1;it hi;bxhi lr;it eq;moveq r0,#5;
            {c('r12', title | 1)}bx r12;""",
        )
        initial = f"""{n(f['og_active'])}cbz r0,regular;
            ldr r0,[r5,#8];and r0,r0,#1;addw r1,r0,#257;b selected;
            regular:{initial}selected:"""
        icons += """ldr r2,[r5,#12];tst r2,#256;beq render;movs r0,#2;adds r1,#12;render:"""
        decode = """tst r1,#256;beq regular;uxtb r1,r1;cmp r2,#1;bhi done;
            subs r1,#1;cmp r1,r2;beq done;cmp r2,#1;it eq;moveq r2,#5;b apply;
            regular:"""

    def callback(label):
        regular = c('r0', title | 1)
        if not compact:
            return regular
        return (
            regular
            + f"""ldr r1,[r5,#12];tst r1,#256;beq {label};
            {c('r0', short_title | 1)}{label}:"""
        )

    setup = emit(
        plan,
        f"""
        push {{r3-r5,lr}};mov r4,r0;{n(f['ensure'])}{n(f['gyro_get'])}movs r5,r0;beq fallback;
        {c('r0', STRIP + 0x18)}{c('r1', IMENU + 0x90)}{n(0x1042E196)}
        {initial}str r1,[r5,#12];
        {c('r1', IMENU + 0x80)}movs r2,#1;strd r0,r2,[r1,#4];
        movs r0,#4;{n(0x103DFEAC)}
        {callback('bind')}movs r1,#0;movs r2,#0;movs r3,#0;str r1,[sp];{n(0x103E4886)}
        {icons}movs r2,#0;movs r3,#0;{n(0x103DFF2E)}
        {c('r0', STRIP)}{n(0x104C1002)}{c('r0', titles)}{n(0x103E00DC)}
        {callback('paint')}mov r3,r0;ldrb r0,[r5,#12];subs r0,#1;blx r3;
        mov r0,r4;pop.w {{r3-r5,lr}};{c('r12', 0x103DFF9F)}bx r12;
        fallback:{c('r1', IMENU + 0x90)}{c('r0', STRIP + 0x18)}{c('r12', 0x103E3DF5)}bx r12;""",
        384,
    )
    hook(0x103E3DEC, '38b5b1490446b148', setup, 'compatible choices')
    # Nikon passes a step count pointer as the fifth argument. Never send
    # values 2..5 to the binary property setter, even while scrolling.
    step = emit(
        plan,
        f"""
        push {{r0-r4,lr}};{c('r0', IMENU)}ldrb r0,[r0];cmp r0,#2;bne stock;
        {n(f['gyro_get'])}cbz r0,stock;ldr r0,[r0,#12];cbz r0,stock;
        pop.w {{r0-r4,lr}};ldr r1,[sp];movs r0,#1;str r0,[r1];bx lr;
        stock:pop.w {{r0-r4,lr}};{c('r12', 0x1042D713)}bx r12;""",
    )
    cancel = emit(
        plan,
        f"""
        push {{r0-r2,lr}};{n(f['gyro_get'])}cbz r0,stock;
        movs r1,#0;str r1,[r0,#12];
        stock:pop.w {{r0-r2,lr}};{c('r12', 0x1042E2A5)}bx r12;""",
    )
    desc = 0x112F9BE8
    mirror = plan.copy_table(desc, 32, [(20, pack(step | 1, cancel | 1), pack(0x1042D713, 0x1042E2A5))])
    plan.edit(DESCRIPTOR, pack(mirror), 'Movie i Electronic VR: preview and cancel', expected=pack(desc))
    finish = emit(
        plan,
        f"""
        push {{r4,lr}};{n(f['gyro_get'])}cbz r0,done;
        ldr r1,[r0,#12];movs r2,#0;str r2,[r0,#12];cbz r1,done;
        {c('r2', STRIP)}ldr r2,[r2,#16];cbz r2,done;ldr r2,[r2,#8];cmp r2,#6;bhs done;
        {decode}subs r1,#1;cmp r1,r2;beq done;
        apply:{c('r0', commands)}ldrb r0,[r0,r2];{n(f['gyro_commit'])}
        done:pop {{r4,pc}};""",
        160,
    )
    leave = emit(
        plan,
        f"""
        {c('r5', IMENU)}ldrb r0,[r5];cmp r0,#2;bne exit;
        {n(0x1042B700)}cmp r0,#{KIND};bne original;{n(finish)}
        exit:{c('r12', 0x103DFE61)}bx r12;
        original:{c('r12', 0x103DFE55)}bx r12;""",
    )
    hook(0x103DFE4A, '2e4da83d2878022805d1', leave, 'commit on exit')
    return dict(
        kind=KIND,
        setup=hex(setup),
        step=hex(step),
        cancel=hex(cancel),
        finish=hex(finish),
        title=hex(title),
        bind=hex(bind),
        names=names,
        commands=list(COMMANDS),
    )
