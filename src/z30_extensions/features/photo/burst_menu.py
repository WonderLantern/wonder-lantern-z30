# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30 C1.20 release page, photo drive strips and the Extensions picker."""

import struct

from .burst_icons import icon

from z30_extensions.assembly import assemble, constant as c, invoke as n, jump
from z30_extensions.features.gyro.native import emit, pack
from z30_extensions.features.menu import framework, images, picker, text
from z30_extensions.features.menu.page import ListPage, Pick, own_slots


def check(ok, message):
    if not ok:
        raise ValueError(message)


OBJECT = 0xC183416C
IDS = (0x7A60, 0x7A61)
SETTERS = (0x104A1589, 0x104A15A1, 0x104A15C3, 0x104A15E5, 0x104A1607)
MODES = ('C20', 'C30')
RELEASE_PAGE, PHOTO_TAB = 0x76, 0x14C4
# Start index, icon setup, icon and title literals, strip root, subrow builder.
STRIPS = (
    (0x10378984, 0x103789A8, 0x10378BFC, 0x10378C18, 0xC201B9D0, 0x10378BE8, 0xC201B34C),
    (0x103E2BA8, 0x103E2BC8, 0x103E2EE8, 0x103E2F10, 0xC201A288, 0x103E2A70, 0xC2019A5C),
)


REAR = 0xC20195EC


def rear_strip(plan, hook, ctl, read, icons, titles, flags):
    """Extend selector 7 inside the stock Fn overlay, leaving the key dispatcher intact."""
    rows = plan.alloc(plan.image.read(0xC1870CCC, 100) + pack(0, 3, 0, 0, 0) * 2)
    for address, new, old in (
        (0x1030EE60, icons, 0xC1870C60),
        (0x1030EE68, rows, 0xC1870CCC),
        (0x1030EE6C, titles, 0xC1870C98),
    ):
        plan.edit(address, pack(new), 'Release key strip', pack(old))

    # Widget 0x100 normally takes a localized stock string (kind 1).
    # The modal picker is closed during the overlay, so its label slots can
    # hold the two ASCII captions. Change kind through 0 as required by
    # the native widget API, then use the usual caption redraw.
    names = plan.alloc(b'C20\0C30\0')
    slots = plan.alloc(pack(*picker.LABEL_SLOTS[1:3]))
    caption = emit(
        plan,
        f"""
        push {{r4-r6,lr}};{n(0x10324244)}ldr r1,[r0,#12];movw r0,#256;{n(0x10454210)}
        mov r5,r0;cbz r5,done;movs r1,#0;movs r2,#0;{n(0x104546C2)}
        cmp r4,#5;blo normal;subs r4,#5;
        {c('r0', names)}add r0,r0,r4,lsl #2;{c('r1', slots)}ldr r6,[r1,r4,lsl #2];
        mov r1,r6;movs r2,#101;{n(0x10454EFE)}movs r2,#2;b set;
        normal:{c('r1', titles)}ldr r6,[r1,r4,lsl #2];movs r2,#1;
        set:mov r0,r5;mov r1,r6;{n(0x104546C2)}mov r0,r6;{n(0x1030CC68)}
        done:pop.w {{r4-r6,lr}};{c('r12', 0x1030EAEF)}bx r12;""",
        176,
    )
    hook(0x1030EAE4, caption, 'e14850f82400fef7bdf8')

    # Requested index, last index handed to the animator, signed dial movement.
    # Publish pending only after the cursor is valid. Neither virtual index may
    # reach the five-entry drive translator or the normal property cache.
    cursor = plan.alloc(bytes(12))
    start = emit(
        plan,
        f"""
        push {{r0,r1}};{c('r0', 0x188C)}{n(0x10465984)}cbnz r0,movie;
        {read}pop {{r1,r2}};cbz r0,normal;adds r0,#4;b ready;
        normal:mov r0,r1;ready:movs r1,#7;str r1,[r4];
        {c('r2', cursor)}strd r0,r0,[r2];{c('r2', ctl)}{c('r3', REAR)}
        str r3,[r2,#20];adds r1,r0,#1;str r1,[r2,#4];b setup;
        movie:pop {{r0,r1}};setup:strd r0,r7,[r4,#8];
        {c('r0', flags)}{c('r2', 0xC1870C72)}{c('r1', icons)}
        {c('r12', 0x1030EB95)}bx r12;""",
        160,
    )
    hook(0x1030EB8A, start, 'c4e90207bc48b44ab349')

    # Reuse the firmware's wrapped, multi-detent stepper (16-byte entries).
    # Notify the overlay via the usual dial property. The UI task commits
    # only the final choice on close, even if animation is still catching up.
    steps = plan.alloc(pack(0, 0, 0, 1) * 7)
    dial = emit(
        plan,
        f"""
        push.w {{r4-r11,lr}};{c('r2', ctl)}ldr r3,[r2,#4];cbz r3,stock;
        ldr r2,[r2,#20];{c('r3', REAR)}cmp r2,r3;beq preview;
        stock:movs.w r8,r0;{c('r12', 0x100852E9)}bx r12;
        preview:sub sp,#0x34;mov r8,r0;mov r6,r1;movs r7,#0;
        {c('r5', cursor)}cbz r0,subdial;mov r3,r0;ldr r2,[r5];
        movs r1,#1;str r1,[sp];movs r1,#7;{c('r0', steps)}{n(0x10081F48)}
        str r8,[r5,#8];str r0,[r5];movs r2,#1;movs r0,#5;str r0,[sp];
        str r8,[sp,#4];mov r0,sp;add r1,sp,#4;{n(0x1019908C)}
        subdial:cbz r6,done;movs r4,#6;ldr r0,[r5];cmp r0,#1;beq cl;
        cmp r0,#4;bne done;{c('r12', 0x10085417)}bx r12;
        cl:{c('r12', 0x100853E7)}bx r12;
        done:{c('r12', 0x10085413)}bx r12;""",
        208,
    )
    hook(0x100852E0, dial, '2de9f04f5fea0008')

    # Supply a native change record for the main row. Leave speed and
    # delay updates to the original shadow-property comparison.
    poll = emit(
        plan,
        f"""
        {c('r1', ctl)}ldr r2,[r1,#4];cbz r2,stock;ldr r1,[r1,#20];
        {c('r2', REAR)}cmp r1,r2;bne stock;
        {c('r1', cursor)}ldrd r2,r3,[r1];cmp r2,r3;beq stock;
        strb r3,[r0,#28];strb r2,[r0,#30];str r2,[r1,#4];
        ldr r2,[r1,#8];str r2,[r0];movs r2,#0;str r2,[r0,#4];
        movs r2,#7;strb r2,[r0,#32];movs r2,#1;strb r2,[r0,#8];mov r0,r2;bx lr;
        stock:push.w {{r4-r11,lr}};{c('r4', 0xC2016DEC)}sub sp,#0x1c;
        {c('r12', 0x1030EBB9)}bx r12;""",
    )
    hook(0x1030EBB0, poll, '2de9f04fb34c87b0')
    return dict(start=start, caption=caption, dial=dial, poll=poll, cursor=cursor, rows=rows)


class Selector(ListPage):
    def prepare(self, plan, f, resources, *args, **kwargs):
        self.f = f
        self.labels = [
            resources.alloc(
                f'{name}  JPEG  {name[1:]} fps  {self.limits[name]}F',
                tuple(f'{name}  JPEG  {name[1:]} fps  {self.limits[name]}{unit}' for unit in ('张', '張')),
            )
            for name in MODES
        ]
        self.picker_setup = plan.alloc(bytes(96))

        # The value widget holds the icon. Put the active mark in the
        # label without changing the parent page's summary.
        def label(option, prefix):
            if isinstance(option, str):
                return resources.alloc(prefix + option)
            english, localized = option
            return resources.alloc(prefix + english, tuple(prefix + t for t in localized))

        tables = []
        for active in (1, 2):
            labels = [
                label(option, '* ' if index == active else '') for index, option in enumerate(self.rows[0].options)
            ]
            tables.append(plan.alloc(pack(*labels)))
        self.marked = plan.alloc(pack(*tables))
        f['release_select'] = plan.alloc(bytes(128))
        self.release_menu = dict(object=OBJECT, select='release_select', ids=IDS, first_row=5)
        # The selector returns a boolean, not a settings error code.
        self.on_error = plan.alloc(bytes(224))
        kwargs['write'] = f'cmp r0,#1;beq done;{n(self.on_error)}'
        return super().prepare(plan, f, resources, *args, **kwargs)

    def install_error(self, plan):
        from ..menu.layout import RESULT
        from ..menu.framework import ERROR_KEYS

        peers = ''.join(
            f'{n(self.f[key])}cmp r0,#0;beq busy;ldr r1,[r0];cmp r1,#0;bne peer;'
            for key in ('precap_get', 'live_get')
            if key in self.f
        )
        asm = f"""
            push {{r4,lr}};{n(self.f['get'])}movs r4,r0;beq done;
            {peers}
            movw r0,#0x57b;{n(0x10465984)}cmp r0,#1;bne format;
            movw r0,#0x181a;{n(0x10465984)}uxtb r0,r0;cmp r0,#3;bne format;
            busy:movs r1,#{ERROR_KEYS.index('burst_busy')};b store;
            peer:movs r1,#{ERROR_KEYS.index('burst_peer')};b store;
            format:movs r1,#{ERROR_KEYS.index('burst_format')};
            store:str r1,[r4,#{RESULT}];done:movs r0,#0;pop {{r4,pc}};
        """
        plan.put(self.on_error, assemble(asm, self.on_error, 224))

    def install_icons(self, plan, first):
        ids = plan.features['choice_picker']['controls']

        def controls(flags):
            rows = [pack(picker.LABEL_SLOTS[0], 0xFFFF, 0xFFFF, 1, 0x1209, picker.MARK_SLOTS[0], ids[0])]
            for i in (1, 2):
                rows.append(pack(picker.LABEL_SLOTS[i], 0xFFFF, 0xFFFF, 1, flags, first + i - 1, ids[i]))
            return plan.alloc(b''.join(rows))

        self.f['burst_icons'] = plan.alloc(bytes(128))
        text.configure_entry(plan, self.f, controls(0x1201), controls(0x3001), 'burst_icons')

        # Same icon and label rectangles as the native release list. Only
        # replace the two arrays in the picker's per-open geometry copy.
        def boxes(x0, x1, pad):
            return plan.alloc(b''.join(struct.pack('<4H', x0, y + pad, x1, y + 48 - pad) for y in (62, 114, 166)))

        label_boxes, icon_boxes = boxes(158, 670, 4), boxes(72, 152, 0)
        callback = self.f['burst_pick' if self.direct else 'burst_pick_0']
        # At +44 the picker state holds options (+8), current (+12) and callback (+16).
        code = f"""ldr r1,[r0,#60];{c('r2', callback | 1)}cmp r1,r2;bne done;
            ldr r2,[r0,#40];ldr r2,[r2,#4];
            {c('r1', label_boxes)}str r1,[r2,#8];{c('r1', icon_boxes)}str r1,[r2,#12];
            ldr r1,[r0,#56];cbz r1,icons;subs r1,#1;{c('r2', self.marked)}
            ldr r2,[r2,r1,lsl #2];str r2,[r0,#52];
            icons:{c('r2', self.f['burst_icons'] | 1)}bx r2;done:bx lr;"""
        plan.put(self.picker_setup, assemble(code, self.picker_setup, 96))


def selector(ctl, fn, limits=None, audio=None):
    ptr = c('r0', ctl)
    read = ptr + n(fn.get('burst_display', fn['burst_current']))
    select = ptr + n(fn['burst_select'])
    full = limits is not None
    if not full:
        limits = {'C20': 96, 'C30': 46}
    options = [('OFF', ('关闭', '關閉')) if full else 'OFF']
    for name in MODES:
        value = f'{name}  {limits[name]}'
        options.append((value + 'F', (value + '张', value + '張')) if full else value + 'F')
    rows = [
        Pick(
            ('Silent JPEG', ('静音摄影 JPEG', '靜音攝影 JPEG')),
            tuple(options),
            load=read + 'mov r1,r0;',
            store='mov r1,r4;' + select,
        )
    ]
    if full:
        for idx, (title, options) in enumerate(
            (
                (
                    ('Live view', ('连拍取景', '連拍取景')),
                    (('Latest 16 Hz', ('最新帧 16 Hz', '最新幀 16 Hz')), ('FIFO', ('按顺序', '按順序'))),
                ),
                (
                    ('Burst frame', ('连拍闪框', '連拍閃框')),
                    (('Full', ('全框', '全框')), ('Corners', ('四角', '四角')), ('OFF', ('关闭', '關閉'))),
                ),
            )
        ):
            addr = c('r0', ctl)
            rows.append(
                Pick(
                    title,
                    options,
                    load=addr + f'ldr r1,[r0,#{28 + 4 * idx}];',
                    store=addr + f'movs r1,#{idx};mov r2,r4;' + n(fn['burst_option']),
                )
            )
    if audio:
        addr = c('r0', audio['switch'])
        rows.append(
            Pick(
                ('Burst sound', ('连拍音效', '連拍音效')),
                (('OFF', ('关闭', '關閉')), audio['cue']),
                load=addr + 'ldr r1,[r0];',
                store=addr + 'str r4,[r0];dmb sy;' + n(audio['wake']) + 'movs r0,#1;',
            )
        )
    page = Selector(
        'burst',
        1015,
        ('Burst JPEG', ('高速连拍', '高速連拍')),
        rows,
        direct=not full,
        wide=True,
        slots=own_slots('burst'),
    )
    page.limits = limits
    return page


def install(plan, ctl, fn, page=None):
    im = plan.image
    ptr = c('r0', ctl)
    read = ptr + n(fn.get('burst_display', fn['burst_current']))
    standalone = page is None
    if standalone:
        page = selector(ctl, fn)
        framework.add(plan, sound=False, menu_tab=True, burst=page, build_tag='C20-C30', resident_id=0x6926A9DF)
    first = images.register(plan, [(icon(name, width), images.MASK) for width in (72, 64, 68) for name in MODES])
    page.install_icons(plan, first)
    page.install_error(plan)
    menu = plan.features['menu_framework']
    native = next(row for row in menu['native_rows']['photo']['rows'] if row['key'] == 'burst')
    path = menu['menu_paths']['burst']
    check(native['page_index'] == path[-1]['opens'] == page.PAGE_INDEX, 'Missing burst page')
    # The menu framework flattens categories that only have one row.
    parent = menu['category_pages'].get('photo', {}).get('index', framework.PAGE_INDEX)
    check(path[-1]['page'] == parent, 'Missing photo shortcut')
    if standalone:
        images.install(plan)

    def hook(addr, target, old):
        plan.edit(addr, jump(addr, target, len(old) // 2), 'Burst UI', bytes.fromhex(old))

    # Photo finder release widget 0x34. The stock pair is outline, face.
    # Substitute both at dispatch, without changing the shared H+ resources.
    check(im.read(0x1073F7E6 + 8 * 4, 4) == struct.pack('<HH', 0x1467, 0x1466), 'Unexpected H+ finder pair')
    finder = emit(
        plan,
        f"""
        ldrh.w r0,[r1,r0,lsl #2];ldrh r3,[r2,#2];
        movw r1,#0x1466;cmp r3,r1;bne send;
        push {{r0,r3}};{read}mov r1,r0;pop {{r0,r3}};cbz r1,send;
        {c('r3', first + 1)}add r3,r1;adds r0,r3,#2;
        send:movs r1,#1;{c('r12', 0x1032A6BD)}bx r12;""",
    )
    hook(0x1032A6B4, finder, '31f8200001215388')

    source = im.rom(im.words(OBJECT + 40, 1)[0])
    header = im.words(source, 6)
    init = im.words(im.words(OBJECT + 16, 1)[0], 1)[0]
    check(
        header == (0x1000, 0x11471574, 0x11421C84, 0x11425404, 0x11467EF8, 0x50005)
        and init == 0x104A14CB
        and im.words(0x11471594, 1) == (7,),
        'Wrong release page',
    )
    # Only this leaf uses the row-label scratch slots while visible.
    slots = page.ring[0][:2]
    seed = 'push {r0-r4,lr};' + n(page.f['ensure'])

    def controls(flags):
        extra = b''.join(pack(slot, 0xFFFF, 0xFFFF, 1, flags, first + i, IDS[i]) for i, slot in enumerate(slots))
        return plan.alloc(im.read(header[3], 5 * 28) + extra)

    ascii_controls, chinese_controls = controls(0x1201), controls(0x3001)
    # Nikon prefetches controls before the leaf initializer. The row hook
    # calls release_select as well, so bind the strings there on first draw.
    page.f['release_format'] = plan.alloc(bytes(128))
    text.configure_entry(plan, page.f, ascii_controls, chinese_controls, 'release_format')
    for i, slot in enumerate(slots):
        seed += c('r0', page.labels[i]) + c('r1', slot) + 'movs r2,#0;' + n(page.f['text'])
    seed += 'pop.w {r0-r4,lr};' + c('r12', page.f['release_format'] | 1) + 'bx r12;'
    plan.put(page.f['release_select'], assemble(seed, page.f['release_select'], 128))
    init_code = 'push {r0-r4,lr};' + n(page.f['release_select']) + 'pop.w {r0-r4,lr};'
    framework.seed_record(plan, OBJECT, emit(plan, init_code + c('r12', init) + 'bx r12;'), 'Release names')
    focus = emit(
        plan,
        f"""push {{r0,r1}};{read}cbz r0,stock;movw r4,#{IDS[0] - 1};add r4,r0;
        stock:pop {{r0,r1}};cmp r0,#1;beq skip;mov r1,r4;mov r0,r5;
        {c('r12', 0x104A151D)}bx r12;skip:{c('r12', 0x104A1521)}bx r12;""",
    )
    hook(0x104A1514, focus, '012803d021462846')
    tables, actions = [], []
    old = im.words(header[4], 5)
    for idx in range(7):
        ref = idx if idx < 5 else 3
        call = fn['burst_stock'] if idx < 5 else fn['burst_select']
        arg = idx if idx < 5 else idx - 4
        action = emit(plan, f'{ptr}movs r1,#{arg};{c("r12", call | 1)}bx r12;', 24)
        actions.append(action)
        tables.append(
            plan.copy_table(old[ref], 13 * 16, [(i * 16 + 4, pack(action | 1), pack(SETTERS[ref])) for i in (5, 10)])
        )
    plan.edit(source + 4, pack(0x11471594), 'Seven release rows', pack(header[1]))
    plan.edit(
        source + 12,
        pack(ascii_controls, plan.alloc(pack(*tables)), 0x70007),
        'Release controls and events',
        pack(*header[3:]),
    )

    # The normal OK/touch path opens substate 0x1f, not the two dial strips.
    # Use the same direct-to-menu transition as the stock adjacent shortcuts.
    check(
        im.words(OBJECT, 1)[0] == (RELEASE_PAGE << 16) | 2 and im.words(0x112FE094 + 30 * 8, 2) == (30, 31),
        'Unexpected release shortcut',
    )
    shortcut = emit(
        plan,
        f"""push {{r4,lr}};movs r0,#{RELEASE_PAGE};{c('r1', PHOTO_TAB)}
        {n(0x10462B28)}{c('r0', 0x20008)}{n(0x10486076)}pop {{r4,pc}};""",
    )
    panel = emit(
        plan,
        f"""cmp r9,#30;bne stock;{c('r0', 0x188C)}{n(0x10465984)}
        cbnz r0,stock;{n(shortcut)}{c('r12', 0x103DF7E9)}bx r12;
        stock:cmp r4,#0x33;beq first;cmp r4,#0x3a;beq second;
        {c('r12', 0x103DF6ED)}bx r12;first:{c('r12', 0x103DF73F)}bx r12;
        second:{c('r12', 0x103DF749)}bx r12;""",
    )
    hook(0x103DF6E4, panel, '332c2ad03a2c2dd0')

    # H+ is a backing property. Keep its own selectable row intact, and
    # substitute the badge only on the parent and in the i-menu grid.
    photo = emit(
        plan,
        f"""push {{r0,r1}};{read}cbz r0,normal;{c('r5', first - 1)}add r5,r0;
        normal:pop {{r0,r1}};ldr r0,[r4,#36];uxth r1,r7;movs r2,#0;{n(0x104574A8)}
        {c('r12', 0x104904D9)}bx r12;""",
    )
    hook(0x104904CE, photo, '606ab9b20022c6f7e8ff')
    # The photo grid uses 12-byte descriptors and a separate 11-value
    # drive table (including CL speeds and timer durations). Replace just
    # this cell's H+ entry after the grid has restored its stock table.
    grid_table = 0xC1843690
    check(
        im.words(0x112F972C + 23 * 12, 3) == (30, grid_table, 11) and im.words(grid_table + 40, 3) == (6, 0, 0x1466),
        'Unexpected drive cell',
    )
    # Dial confirmation repaints the existing grid without rebuilding
    # its descriptors. Keep a private table even for S and ordinary H+,
    # then update it from the committed mode before the stock repaint.
    badges = plan.copy_table(grid_table, 220)
    update = emit(
        plan,
        f"""push {{r4,lr}};{read}{c('r1', first + 1)}
        cbz r0,stock;add r0,r1;b store;stock:movw r0,#0x1466;
        store:{c('r1', badges)}str r0,[r1,#48];pop {{r4,pc}};""",
    )
    grid = emit(
        plan,
        f"""cbz r5,ready;ldr r2,[r5,#4];{c('r12', grid_table)}
        cmp r2,r12;bne ready;push {{r0-r3,r4,lr}};{n(update)}{c('r1', badges)}str r1,[r5,#4];
        pop.w {{r0-r3,r4,lr}};ready:cmp r0,#0;ldr r1,[r1,#4];ldr.w r1,[r1,r6,lsl #3];
        {c('r12', 0x104383E9)}bx r12;""",
    )
    hook(0x104383E0, grid, '0028496851f83610')

    # Keep timer at index 4. Its icon changes with the timer duration. Redirect
    # the writer and reader of that halfword as well as the strip constructor.
    icons = plan.alloc(im.read(0xC1870C60, 10) + struct.pack('<HH', first + 2, first + 3))
    titles = plan.alloc(im.read(0xC1870C98, 20) + pack(0x396, 0x396))
    flags = plan.alloc(pack(*([1] * 7)))
    button = rear_strip(plan, hook, ctl, read, icons, titles, flags)
    for idx, (site, setup, ip, tp, strip, sub, original) in enumerate(STRIPS):
        # Seven 20-byte subrows, including two empty ones. Never index past
        # the end of the original five-element RAM array.
        rows = plan.alloc(bytes(100) + pack(0, 1, 0, 1, 0) * 2)
        plan.edit(sub, pack(rows), 'Release subrows', pack(original))
        plan.edit(ip, pack(icons), 'Release icons', pack(0xC1870C60))
        plan.edit(tp, pack(titles), 'Release titles', pack(0xC1870C98))
        displaced = ('str r0,[r5,#80];movs r0,#3;strd r1,r4,[r5,#88];', 'adds r5,#4;stm.w r5,{r0,r1,r4};')[idx]
        before = ('286501210320c5e91614', '2d1d012185e81300')[idx]
        start = emit(
            plan,
            f"""
            push {{r0,r1}};{read}pop {{r1,r2}};
            cbz r0,stock;adds r0,#4;b ready;stock:mov r0,r1;ready:
            {c('r2', ctl)}{c('r3', strip)}str r3,[r2,#20];adds r1,r0,#1;str r1,[r2,#4];
            movs r1,#1;{displaced}{c('r12', site + 5 + len(before) // 2)}bx r12;""",
        )
        hook(site + 4, start, before)
        render = emit(
            plan,
            f"""movs r0,#7;{c('r1', icons)}{c('r2', rows)}{c('r3', flags)}
            {c('r12', setup + 9)}bx r12;""",
            48,
        )
        hook(setup, render, ('9a4b05208e4a9349', 'ce4b0520ce4ac649')[idx])

    # Scrolling is a preview. CL and self-timer subrows must follow the
    # preview index, not the drive property that is still pending commit.
    step = emit(
        plan,
        f"""
        {c('r12', ctl)}ldr.w r12,[r12,#4];cmp r12,#0;beq stock;
        cmp r1,#0x45;beq move;cmp r1,#0x46;bne stock;
        move:ldr r1,[sp];movs r0,#1;str r0,[r1];bx lr;
        stock:{c('r12', 0x1042E39D)}bx r12;""",
    )
    subrow = emit(
        plan,
        f"""
        cmp r5,#0x45;beq horizontal;cmp r5,#0x46;beq horizontal;
        ldr r0,[sp,#8];{c('r1', ctl)}ldr r2,[r1,#4];cbz r2,resume;
        ldr r1,[r1,#20];ldr r1,[r1,#16];cbz r1,blocked;ldr r1,[r1,#8];
        cmp r1,#1;beq cl;cmp r1,#4;bne blocked;
        movs r0,#0;movs r1,#1;str r1,[sp,#4];b resume;
        cl:movs r0,#1;movs r1,#0;str r1,[sp,#12];
        resume:{c('r12', 0x1042E3D1)}bx r12;
        horizontal:{c('r12', 0x1042E3DF)}bx r12;
        blocked:{c('r12', 0x1042E52B)}bx r12;""",
    )
    hook(0x1042E3C6, subrow, '452d09d0462d07d00298')
    cancel = emit(plan, f"""{c('r2', ctl)}movs r3,#0;str r3,[r2,#4];{c('r12', 0x1042E2A5)}bx r12;""")
    mirror = plan.copy_table(0x112FC37C, 40, [(20, pack(step | 1, cancel | 1), pack(0x1042E39D, 0x1042E2A5))])
    plan.edit(0xC186FD94, pack(mirror), 'Release preview and cancel', pack(0x112FC37C))
    leave = emit(
        plan,
        f"""
        push {{r0-r3}};ldr r1,[r0,#24];{ptr}ldr r2,[r0,#20];cmp r1,r2;bne unrelated;
        cbz r2,unrelated;{c('r3', REAR)}cmp r2,r3;bne finish;
        ldr r3,[r0,#4];cbz r3,unrelated;ldr r2,[r2,#16];cbz r2,finish;
        {c('r3', button['cursor'])}ldr r3,[r3];str r3,[r2,#8];
        finish:{n(fn['burst_finish'])}{n(update)}unrelated:pop {{r0-r3}};
        movs r4,#0;str r4,[r0,#24];movs r0,#33;{n(0x10460D56)}{c('r12', 0x104C1283)}bx r12;""",
    )
    hook(0x104C1278, leave, '0024846121209ff76afd')
    return dict(
        actions=actions,
        icons=icons,
        first_image=first,
        finder=finder,
        step=step,
        cancel=cancel,
        shortcut=shortcut,
        panel=panel,
        button=button,
        grid=grid,
        badges=badges,
        photo=photo,
        native=native,
        path=path,
        limits=page.limits,
        labels=page.labels,
        action=page.f['burst_action'],
        get=page.f['get'],
        text=page.f['text'],
        ensure=page.f['ensure'],
        page_offset=menu['page_offsets'][str(page.PAGE_INDEX)],
        picker_page=plan.features['choice_picker']['page_offset'],
        picker=page.f['burst_pick' if page.direct else 'burst_pick_0'],
        options=[] if page.direct else [page.f[f'burst_pick_{i}'] for i in range(1, page.ROWS)],
        getter=page.f['burst_get'],
        focus=focus,
        select_text=page.f['release_select'],
        controls=im.words(OBJECT + 40, 1)[0],
    )
