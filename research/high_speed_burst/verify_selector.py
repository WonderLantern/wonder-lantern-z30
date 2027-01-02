# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Drive the relocated selectors, task registration and one-shot state in Unicorn."""

import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_LR, UC_ARM_REG_PC

from native_runtime import Context, RAM, STACK
from z30_extensions.features.menu import picker as choices
from compile_core import check
from dual_menu import REAR, STRIPS, IDS, OBJECT
from link_v89 import ACTIVE, READY, card


def exercise(stock, pkg, layout, raw=None, *, layout_base=None):
    cx = Context(stock, stock)
    u = cx.u
    base = card.CHECK_BASES[1]
    delta = base - pkg.link_base
    cx.map(base, len(pkg.tail))
    u.mem_write(base, card.relocate(pkg.tail, pkg.relocs, delta))
    for e in pkg.edits:
        cx.map(e.address, len(e.expected))
        u.mem_write(e.address, card.relocate(e.replacement, e.relocs, delta))
    # card.build_card reports addresses from the last verification link.
    # Research builds pass the layout of the first link instead.
    if layout_base is not None:
        delta = base - layout_base
    ui = layout['ui']
    full = bool(ui.get('options'))
    # Only live view and the flash frame use burst_option and the display ABI.
    # The optional sound row owns a separate switch and worker.
    audio = layout.get('sound')
    display_options = ui['options'][:2]
    if full:
        check(len(ui['options']) == 2 + int(bool(audio)), 'Unexpected burst option count')
    task_count = 5 if full else 4
    state, ctl = base + layout['state'], base + layout['control']
    if raw is None:
        from z30_extensions.features.photo.burst_payload import load

        fn = {k: base + addr for k, addr in load()[1]['functions'].items()}
    else:
        fn = {k: base + layout['offsets']['C30'] + addr for k, addr in raw.items()}

    def put(a, value):
        u.mem_write(a, struct.pack('<I', value))

    def word(a):
        return struct.unpack('<I', u.mem_read(a, 4))[0]

    props = {0x502: 3, 0x570: 0, 0x188C: 0, 0x57B: 1, 0x181A: 3, 0x209: 0, 0x20A: 0, 8: 0}
    props.update({0x111B: 0, 0x1122: 0, 0x1400: 0})
    paths, dirs, tasks = [], [], []
    sound_task = audio['task'] + delta if audio else None
    sound_posts = []
    rendered = {}
    transitions = []
    shown = []
    menu_ram = RAM + 0x10000
    menu_open = False
    fail = False
    auto = layout.get('auto_mode')
    reject_setting = None

    def service(machine, pc, size, data):
        a, b = machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)
        rc = 0
        if pc == 0x10465984:
            rc = props[a]
        elif pc == 0x10465990:
            if a != reject_setting:
                props[a] = b
                if a == 0x502:
                    props[0x181A] = b
                rc = 1
        elif pc == 0x102C89C4:
            paths.append(bytes(u.mem_read(a, 20)).split(b'\0')[0].decode())
            rc = 0x80000001 if fail else 0x80000010
        elif pc == 0x102C8C26:
            dirs.append(bytes(u.mem_read(a, 12)).split(b'\0')[0].decode())
            rc = int(len(dirs) == 1)
        elif pc == 0x10199D78:
            put(a, 1)
        elif pc == 0x10219876 and a == sound_task:
            check(not word(a), 'Burst sound task started twice')
            put(a, task_count + 1)
        elif pc == 0x10199CDC:
            check(a == sound_task and b == 1, 'Unexpected sound event')
            sound_posts.append(word(a + 44))
        elif pc == 0x10219876:
            tasks.append(b)
            put(a, len(tasks))
        elif pc == ui['getter'] + delta:
            rc = RAM
        elif pc in (ui['get'] + delta, ui['ensure'] + delta):
            rc = menu_ram if menu_open or (pc == ui['ensure'] + delta and layout.get('peers')) else 0
        elif pc == ui['text'] + delta:
            rendered[b] = a
        elif pc == 0x1045F732:
            shown.append(b)
        elif pc in (0x10462B28, 0x10486076, 0x10484EC8):
            transitions.append((pc, a, b))
        machine.reg_write(UC_ARM_REG_R0, rc)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    for addr in (
        0x10465984,
        0x10465990,
        0x102C89C4,
        0x102C8C26,
        0x10199D78,
        0x10219876,
        0x10199CD6,
        0x10199CDC,
        0x1020BB8A,
        0x10460D56,
        ui['getter'] + delta,
        ui['get'] + delta,
        ui['ensure'] + delta,
        ui['text'] + delta,
        0x1045F732,
        0x1045D54C,
        0x10462B28,
        0x10486076,
        0x10484EC8,
        0x1044F398,
        0x104574A8,
    ):
        u.hook_add(UC_HOOK_CODE, service, begin=addr, end=addr)
    cx.map(0xC1F87A74, 4)
    put(base + READY, 1)
    actions = [v + delta for v in ui['actions']]
    header = word(OBJECT + 40)
    check(header == ui['controls'] and word(header + 20) == 0x70007, 'Native release row count')
    for lang in (0, 26, 27):
        props[0x1400] = lang
        rendered.clear()
        cx.call(ui['select_text'] + delta, (OBJECT,))
        for index, action in enumerate(actions):
            row = word(header + 12) + 28 * index
            if index >= 5:
                check(word(row + 16) == (0x3001 if lang else 0x1201), 'Release translation format')
                check(word(row + 20) == ui['first_image'] + index - 5, 'Release glyph')
                check(rendered[word(row)] == ui['labels'][index - 5] + delta, 'First draw omitted release name')
            events = word(word(header + 16) + index * 4)
            for event in (5, 10):
                check(word(events + event * 16 + 4) == action + 1, 'Missing release action')
    picker = ui['picker'] + delta
    current = lambda: cx.call(fn['burst_current'], (ctl,))

    def check_finder(mode):
        from unicorn.arm_const import UC_ARM_REG_R2, UC_ARM_REG_R3

        for idx in range(16):
            u.reg_write(UC_ARM_REG_R0, idx)
            cx.block(0x1032A6AC, 0x1032A6C2)
            face = u.reg_read(UC_ARM_REG_R3)
            outline = word(STACK + 0xF0000)
            pair = struct.unpack('<HH', u.mem_read(0x1073F7E6 + 4 * idx, 4))
            if mode and idx == 8:
                pair = (ui['first_image'] + 3 + mode, ui['first_image'] + 1 + mode)
            check((outline, face) == pair, 'Wrong finder release icon or outline')
            check(
                [u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)] == [52, 1, 0],
                'Finder widget dispatch',
            )

    check_finder(0)

    def check_options(mode):
        nonlocal menu_open
        if not full:
            return
        menu_open = True
        parent = menu_ram + ui['page_offset']
        page = menu_ram + ui['picker_page']
        for lang, unit, offset in ((0, 'F', 0), (26, '张', 4), (27, '張', 8)):
            props[0x1400] = lang
            shown.clear()
            cx.call((int(ui['native']['direct'], 16) & ~1) + delta)
            check(shown == [ui['path'][-1]['opens']], 'Native and custom pages differ')
            put(parent + 22, 0)
            rendered.clear()
            cx.call(ui['action'] + delta, (parent,))
            check(shown[-1] == choices.PAGE_INDEX, 'Missing burst choice page')
            controls = word(word(page + 40) + 12)
            check(word(page + 60) == picker + 1 and word(page + 56) == mode, 'Wrong picker or current mode')
            for i, name in enumerate(('C20', 'C30'), 1):
                row = controls + 28 * i
                check(word(row + 16) == (0x3001 if lang else 0x1201), 'Picker icon format')
                check(word(row + 20) == ui['first_image'] + i - 1, 'Picker icon order')
                check(word(row) == choices.LABEL_SLOTS[i], 'Wrong picker label slot')
                count = str(ui['limits'][name]) + unit
                label = ('* ' if mode == i else '') + name + '  ' + count
                release = f'{name}  JPEG  {name[1:]} fps  {count}'
                for ptr, expected in ((rendered[word(row)], label), (ui['labels'][i - 1] + delta, release)):
                    data = (expected + '\0').encode('utf-16-le' if lang else 'ascii')
                    check(u.mem_read(word(ptr + offset), len(data)) == data, 'Wrong localized burst count')
            # The next ordinary picker must recover both text columns and its own callback.
            for option in (1, 2):
                put(parent + 22, option)
                cx.call(ui['action'] + delta, (parent,))
                rows = word(word(page + 40) + 12)
                check(word(page + 60) == ui['options'][option - 1] + delta + 1, 'Other picker callback changed')
                for i in range(option + 1):
                    check(
                        word(rows + 28 * i + 16) == 0x1209 and word(rows + 28 * i + 20) == choices.MARK_SLOTS[i],
                        'Release icons leaked into another picker',
                    )
        menu_open = False

    check_options(0)

    def check_shortcut():
        check(
            transitions[-2] == (0x10462B28, 0x76, 0x14C4) and transitions[-1][:2] == (0x10486076, 0x20008),
            'Wrong release shortcut',
        )
        transitions.clear()

    from unicorn.arm_const import UC_ARM_REG_R9

    for kind in (29, 30, 31):
        u.reg_write(UC_ARM_REG_R4, kind)
        u.reg_write(UC_ARM_REG_R9, kind)
        cx.block(0x103DF6E4, 0x103DF7E8 if kind == 30 else 0x103DF6EC)
        if kind == 30:
            check_shortcut()
        else:
            check(not transitions, 'Unrelated i-menu routing')
    for key, movie in ((7, 0), (7, 1), (6, 0), (8, 0)):
        u.reg_write(UC_ARM_REG_R4, RAM)
        u.reg_write(UC_ARM_REG_R0, 1)
        u.mem_write(RAM + 1, bytes([key]))
        props[0x188C] = movie
        cx.block(0x1030BFC8, 0x1030BFD2)
        check(not transitions, 'Rear button diverted from Fn overlay')
    invalid = ((0x188C, 1), (0x181A, 1), (0x502, 2)) if auto else ((0x188C, 1), (0x57B, 0), (0x181A, 1))
    for key, bad in invalid:
        prior, props[key] = props[key], bad
        check(not cx.call(actions[5]) and not current() and not tasks, 'Invalid camera state allowed')
        props[key] = prior
    for peer in layout.get('peers', ()):
        put(menu_ram + peer + 12, 1)
    for peer in layout.get('peers', ()):
        for field, value in ((0, 1), (12, 0), (12, 2), (16, 1)):
            put(menu_ram + peer + field, value)
            check(not cx.call(actions[5]) and not current() and not tasks, 'Capture memory already in use')
            put(menu_ram + peer + field, int(field == 12))
    check(cx.call(actions[5]) and current() == 1, 'C20 not armed')
    if layout.get('peers'):
        menu_open = True
        errors = []

        def reject(machine, pc, size, data):
            errors.append(pc)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

        error = layout['error'] + delta
        h = u.hook_add(UC_HOOK_CODE, reject, begin=error, end=error)
        check(len(layout['peer_picks']) == len(layout['peers']), 'Missing capture pick')
        for peer, pick in zip(layout['peers'], layout['peer_picks']):
            check(not cx.call(pick + delta, (1, menu_ram)) and not word(menu_ram + peer), 'Capture overwrote burst')
        check(len(errors) == len(layout['peers']), 'Missing conflict feedback')
        u.hook_del(h)
        menu_open = False
    check_options(1)
    check(word(base + ACTIVE) == state and len(tasks) == task_count, 'Task registration')
    if full:
        lab = layout['lab']
        check(tasks == [word(base + layout['tasks'] + i * 4) for i in (0, 2, 4, 6, 10)], 'Task table')
        drive = word(0x102225EC) - 0x48
        cx.map(drive, 32)
        for stage in (0, 1, 2):
            put(base + ACTIVE, state if stage else 0)
            put(state + lab[27] + 4, stage)
            for rel in range(5):
                u.mem_write(drive + 5, bytes([rel]))
                for sub in (2, 5, 6):
                    u.mem_write(drive + 29, bytes([sub]))
                    expected = stage == 1 if stage else 1 <= rel <= 3 and sub == 2
                    check(cx.call(0x102224FE) == expected, 'Stock follow-up gate')
                u.reg_write(UC_ARM_REG_R0, rel)
                cx.block(0x1045A7F8, 0x1045A800)
                check(u.reg_read(UC_ARM_REG_R4) == (rel or (3 if stage else 0)), 'Single-shot display')
        put(state + lab[27] + 4, 1)
        for index, address in enumerate(display_options):
            for option in (*range(index + 2), 0):
                check(cx.call(address + delta, (option, RAM)) == 1, 'Rejected display option')
                check(
                    word(state + lab[21 - index]) == option and word(ctl + 28 + index * 4) == option, 'Display option'
                )
        if audio:
            # Run the real wake path through the RTOS post. The audio worker
            # itself is exercised by test_burst_sound.
            switch = audio['switch'] + delta
            callback = (audio['worker'] + delta) | 1
            check(sound_posts == [callback], 'C20 did not wake burst sound')
            check(word(switch) == 1, 'Burst sound should start enabled')
            for enabled in (0, 1):
                check(cx.call(ui['options'][2] + delta, (enabled, RAM)) == 1, 'Rejected burst sound option')
                check(word(switch) == enabled and not word(ctl + 28) and not word(ctl + 32), 'Burst sound switch')
                check(sound_posts == [callback] * (1 + enabled), 'Burst sound wake requests')
    check(dirs == ['A:\\Z30\\B000', 'A:\\Z30\\B001'] and len(paths) == 2, 'Directory collision')
    check(cx.call(picker, (2, RAM)) and current() == 2, 'Extensions C30 selection')
    check_options(2)
    check(len(dirs) == 2 and len(tasks) == task_count, 'ARM leaked directories or tasks')
    ticket = state + (layout['lab'][10] if raw is None else word(fn['lab_layout'] + 40))
    put(ticket, 2)
    if full:
        for index, address in enumerate(display_options):
            cx.call(address + delta, (1, RAM))
            check(not word(state + lab[21 - index]) and not word(ctl + 28 + index * 4), 'Changed option during capture')
    for a in actions:
        cx.call(a)
        check(word(ctl) == 2 and word(base + ACTIVE) == state and props[0x209] == int(full), 'Stolen capture')
    put(ticket, 1)
    for i, action in enumerate(actions[:5]):
        cx.call(action)
        check(not current() and not word(base + ACTIVE), 'Stock mode did not disarm')
        check_finder(0)
        check(props[8] == int(i == 4), 'Timer')
        if i < 4:
            check(props[0x209] == int(i != 0) and (i == 0 or props[0x20A] == i - 1), 'Stock drive')
        check(cx.call(actions[5]) and current() == 1, 'Rearm failed')
    check(props[8] == 0 and props[0x209] == 1 and props[0x20A] == 2, 'Timer to H+')
    for mode in (1, 2):
        cx.call(actions[4 + mode])
        check_finder(mode)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_R5, RAM)
        cx.block(0x104A1514, 0x104A151C)
        check(u.reg_read(UC_ARM_REG_R4) == IDS[mode - 1], 'Missing focus')
        from unicorn.arm_const import UC_ARM_REG_R6

        for table in (0xC1843690, 0xC18430DC):
            put(RAM + 516, RAM + 544)
            put(RAM + 548, table)
            u.reg_write(UC_ARM_REG_R1, RAM + 512)
            u.reg_write(UC_ARM_REG_R5, RAM + 544)
            u.reg_write(UC_ARM_REG_R6, 0)
            cx.block(0x104383E0, 0x104383E8)
            if table == 0xC1843690:
                check(word(word(RAM + 548) + 48) == ui['first_image'] + 1 + mode, 'i-menu badge')
                check(word(word(RAM + 548) + 28) == 0x1464, 'Changed stock H icon')
            else:
                check(word(RAM + 548) == table, 'Unrelated grid cell')
        u.reg_write(UC_ARM_REG_R4, RAM)
        cx.block(0x104904CE, 0x104904D8)
        check(u.reg_read(UC_ARM_REG_R5) == ui['first_image'] + mode - 1, 'Photo menu badge')
    for idx, (site, setup, ip, tp, strip, sub, _) in enumerate(STRIPS):
        cx.map(strip, 32)
        put(strip + 16, RAM + 256)
        for choice in (5, 6, 4, 0, 5):
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_R4, 0)
            u.reg_write(UC_ARM_REG_R5, RAM + 32)
            cx.block(site + 4, site + (12 if idx else 14))
            initial = current() + 4 if current() else 0
            check(word(ctl + 4) == initial + 1 and word(ctl + 20) == strip, 'Strip entry')
            cx.block(setup, setup + 8)
            check(u.reg_read(UC_ARM_REG_R0) == 7 and u.reg_read(UC_ARM_REG_R1) == word(ip), 'Icon list')
            check(
                word(ip) == ui['icons'] + delta and word(word(tp) + 24) == 0x396 and word(sub) >= base, 'Strip literals'
            )
            check(
                struct.unpack('<HH', u.mem_read(word(ip) + 10, 4)) == (ui['first_image'] + 2, ui['first_image'] + 3),
                'Strip icon order',
            )
            put(RAM + 264, choice)
            put(RAM + 24, strip)
            u.reg_write(UC_ARM_REG_R0, RAM)
            cx.block(0x104C1278, 0x104C1282)
            check(not word(ctl + 4) and current() == max(choice - 4, 0), 'Incorrect strip commit')
            expected = ui['first_image'] + choice - 3 if choice >= 5 else 0x1466
            check(word(ui['badges'] + delta + 48) == expected, 'Stale badge after dial commit')
        put(ctl + 4, 6)
        put(STACK + 0xF0000, RAM + 500)
        for direction in (0x45, 0x46):
            check(cx.call(ui['step'] + delta, (0, direction)) == 1 and word(RAM + 500) == 1, 'Step count')
        for selected, key in ((1, 0x1122), (4, 0x111B)):
            put(RAM + 264, selected)
            before = props.copy()
            check(cx.call(ui['step'] + delta, (0, 0x47)) == 1, 'Subrow step')
            before[key] += 1
            check(props == before and current() == 1, 'Wrong subrow or premature drive change')
        put(RAM + 264, 5)
        check(not cx.call(ui['step'] + delta, (0, 0x47)), 'Spurious burst subrow')
        cx.call(ui['cancel'] + delta, (0, 0))
        put(RAM + 264, 6)
        cx.call(fn['burst_finish'], (ctl,))
        check(current() == 1 and not word(ctl + 4), 'Cancel changed mode')
    # Exercise the firmware's real signed stepper and animation decoder.
    # The mocked property service records notifications without running RTOS tasks.
    from unicorn.arm_const import UC_ARM_REG_R2

    writes = []

    def notify(machine, pc, size, data):
        keys, values, count = [machine.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)]
        writes.append([(word(keys + i * 4), word(values + i * 4)) for i in range(count)])
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    u.hook_add(UC_HOOK_CODE, notify, begin=0x1019908C, end=0x1019908C)
    row, record = 0xC2019380, RAM + 640
    cx.map(row, 0x300)
    cx.map(0xC2016A68, 0x708)
    cx.map(0xC1811C8C, 12)
    cx.map(0xC1813874, 0x200)
    for table in (0xC1813924, 0xC1813A14):
        for i in range(4):
            put(table + i * 16, i)
            put(table + i * 16 + 12, 1)
    cx.map(0xC182D054, 32)
    cx.map(0xC201BFD8, 0x410)
    put(0xC182D054 + 24, REAR)
    put(REAR + 12, 0xC1828BE4 + 0x5C + 7 * 20)
    put(REAR + 16, row)
    for address in (0x104C1BF8, 0x10310C4C, 0x1032427E):
        u.hook_add(UC_HOOK_CODE, service, begin=address, end=address)
    props[0x188C] = 1
    cx.call(0x1030EB62)
    check(not word(ctl + 4) and word(row) == 5, 'Movie selector modified')
    props[0x188C] = 0
    cx.call(0x1030EB62)
    check(word(row) == 7 and word(row + 8) == 5 and word(ctl + 4) == 6, 'Rear entry')
    check(word(row + 20) == ui['icons'] + delta and word(row + 24) == ui['button']['rows'] + delta, 'Rear tables')
    caption_text = {}
    widget = RAM + 800

    def caption_service(machine, pc, size, data):
        a, b, style = [machine.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)]
        if pc == 0x10454EFE:
            check(style == 101, 'Caption style')
            caption_text[b] = bytes(u.mem_read(a, 4))
        machine.reg_write(UC_ARM_REG_R0, widget)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    for address in (0x10324244, 0x10454210, 0x10454EFE, 0x104ED078, 0x1030BC9C):
        u.hook_add(UC_HOOK_CODE, caption_service, begin=address, end=address)
    put(widget + 12, 1)
    for index in (5, 6, 0, 1, 2, 3, 4, 5):
        u.reg_write(UC_ARM_REG_R4, index)
        cx.block(0x1030EAE4, 0x1030EAEE)
        if index < 5:
            check(word(widget + 12) == 1 and word(widget + 8) == word(word(0x1030EE6C) + 4 * index), 'Native caption')
        else:
            check(
                word(widget + 12) == 2 and caption_text[word(widget + 8)] == (b'C20\0', b'C30\0')[index - 5],
                'Burst caption',
            )
    for steps in (1, 1, -1, -2, -3, 3, 2, 4, -5, -8, 10, -1, 3, -2):
        old = word(row + 8)
        expected = (old + steps) % 7
        cx.call(0x100852E0, (steps & 0xFFFFFFFF, 0))
        check(writes.pop() == [(5, steps & 0xFFFFFFFF)], 'Premature drive change')
        u.mem_write(record, bytes(36))
        check(cx.call(0x1030EBB0, (record,)) == 1, 'Missed rear step')
        cx.call(0x1030C55E, (record, 0))
        check(
            word(record + 12) == abs(steps) % 7 and word(record + 20) == (0x46 if steps > 0 else 0x45),
            'Rear animation direction or length',
        )
        for _ in range(word(record + 12)):
            cx.call(0x104C15D4, (word(record + 20),))
        check(word(row + 8) == expected, 'Native rear row index')
        check(current() == 1 and not cx.call(0x1030EBB0, (record,)), 'Repeated or premature change')
        for direction, value in ((1, 1), (0xFFFFFFFF, 0)):
            cx.call(0x100852E0, (0, direction))
            if expected in (1, 4):
                key, offset = (0x1122, 0xDD) if expected == 1 else (0x111B, 0x155)
                check(writes.pop() == [(key, value), (6, direction)], 'Rear subdial property')
                u.mem_write(0xC2016A68 + offset, bytes([value]))
                u.mem_write(record, bytes(36))
                put(record + 4, direction)
                check(cx.call(0x1030EBB0, (record,)) == 1, 'Missing subdial update')
                cx.call(0x1030C55E, (record, 0))
                check(
                    word(record + 12) == 1 and word(record + 20) == (0x47 if value else 0x48), 'Rear subdial direction'
                )
                cx.call(0x104C15D4, (word(record + 20),))
                check(
                    word(word(row + 24) + 20 * expected + 8) == value and word(row + 8) == expected, 'Wrong rear subrow'
                )
                u.mem_write(0xC2016DEC + offset, bytes([value]))
            check(not writes, 'Unexpected subdial event')
    for dest in (6, 0, 5):
        cx.call(0x100852E0, ((dest - word(row + 8)) % 7, 0))
        put(RAM + 24, REAR)
        u.reg_write(UC_ARM_REG_R0, RAM)
        cx.block(0x104C1278, 0x104C1282)
        check(not word(ctl + 4) and current() == max(0, dest - 4), 'Rear quick release')
        if dest != 5:
            cx.call(0x1030EB62)
            check(word(row + 8) == dest, 'Rear reopen')
    check(cx.call(picker, (0, RAM)) and not current(), 'OFF')
    if 'burst_preselect' in fn:
        pre = state + layout['size'] - 344
        props.update({0x57B: 0, 0x209: 0, 0x20A: 0, 0x181A: 1, 0x502: 1})
        user = props.copy()
        probes = len(paths), len(dirs)
        for mode in (1, 2):
            for row, tenths in enumerate((3, 5, 10), 1):
                check(cx.call(fn['burst_preselect'], (ctl, mode, row)) and current() == mode, 'Arm pre-release')
                check(props == user, 'Standby changed the shutter, quality or drive')
                check_finder(0)
                check(word(pre) == 1 and word(pre + 12) == 3 * (mode - 1) + row, 'Wrong standby mode')
                check(word(pre + 16) == tenths * (mode + 1) and word(pre + 40) == tenths * 4800000, 'Window')
                check((len(paths), len(dirs)) == probes, 'Early directory reservation')
                check(cx.call(fn['burst_preselect'], (ctl, mode, 0)) and not current() and not word(pre), 'Cancel')
        props.update({0x57B: 1, 0x181A: 3, 0x502: 3})
    cases = 0
    if auto:
        tick = auto['tick'] + delta
        pending = auto['state'] + delta + 4
        menu_open = True

        def formats():
            return props[0x57B], props[0x502], props[0x181A]

        def rear(dest):
            cx.call(0x1030EB62)
            cx.call(0x100852E0, ((dest - word(word(REAR + 16) + 8)) % 7, 0))
            put(RAM + 24, REAR)
            u.reg_write(UC_ARM_REG_R0, RAM)
            cx.block(0x104C1278, 0x104C1282)

        for silent in (0, 1):
            for fmt in (0, 1, 3):
                props.update({0x57B: silent, 0x502: fmt, 0x181A: fmt})
                previous = formats()
                rear(5)
                check(current() == 1 and formats() == (1, 3, 3), 'Rear C20 did not borrow silent JPEG')
                cx.call(tick)
                rear(6)
                check(current() == 2 and formats() == (1, 3, 3), 'Switching C20 to C30 lost the loan')
                rear(0)
                check(not current() and not word(pending) and formats() == previous, 'Rear exit did not restore')
                check(cx.call(actions[6]) and current() == 2, 'Photo release C30')
                check(cx.call(picker, (0, RAM)) and formats() == previous, 'Exit from extension picker')
                check(props[0x209] == 0 and not props[8], 'OFF did not restore the original single drive')
                cases += 1
        for drive in (0, 1, 2, 3, 4):
            cx.call(actions[drive])
            saved = tuple(props[k] for k in (0x209, 0x20A, 8))
            check(cx.call(actions[5]) and cx.call(actions[6]), 'Drive round trip')
            check(cx.call(auto['release'] + delta), 'Handoff to pre-capture')
            check(tuple(props[k] for k in (0x209, 0x20A, 8)) == saved, 'Lost original drive')
        cx.call(actions[0])
        props.update({0x57B: 0, 0x502: 1, 0x181A: 1})
        for reject_setting in (0x502, 0x57B):
            check(not cx.call(actions[5]) and not current(), 'Ignored rejected property')
            check(formats() == (0, 1, 1) and not word(pending), 'Failed setting leaked')
        reject_setting = None
        props.update({0x570: 2, 0x571: 1, 0x57E: 0})
        check(not cx.call(actions[6]) and formats() == (0, 1, 1), 'Flash bracket changed')
        props.update({0x570: 0, 0x571: 0})
        check(cx.call(picker, (1, RAM)) and current() == 1, 'Extension C20')
        # Simulate the controller relinquishing its ticket after the last write.
        check(cx.call(fn['burst_select'], (ctl, 0)) and not current(), 'Simulated group end')
        check(formats() == (1, 3, 3), 'Controller touched borrowed settings')
        reject_setting = 0x502
        cx.call(tick)
        check(word(pending), 'Dropped failed restore')
        reject_setting = None
        cx.call(tick)
        check(formats() == (0, 1, 1) and not word(pending), 'Post-capture restore')
        check(props[0x209] == 0, 'Post-capture drive')
        check(cx.call(actions[5]), 'Explicit H+ entry')
        cx.call(actions[3])
        check(formats() == (0, 1, 1) and props[0x209] == 1 and props[0x20A] == 2, 'Explicit H+ lost')
        for item in auto['peers']:
            peer = menu_ram + item['offset']
            put(peer, 1)
            put(peer + 12, 2)

            def apply_peer(machine, pc, size, data):
                put(peer + 12, word(peer) + 1)
                machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

            site = item['apply'] + delta
            h = u.hook_add(UC_HOOK_CODE, apply_peer, begin=site, end=site)
            check(cx.call(actions[5]) and not word(peer), 'Idle peer was not suspended')
            cx.call(actions[0])
            check(word(peer) == 1 and not word(peer + 12) and formats() == (0, 1, 1), 'Resume peer')
            u.hook_del(h)
            put(peer, 0)
            put(peer + 12, 1)
        menu_open = False
    # No spare group available. A failed reservation must not publish a
    # ticket or silently overwrite an earlier burst.
    u.mem_write(state, bytes(layout.get('size', 151472)))
    put(state + 4, 0xFFFFFFFF)
    probes = len(paths)
    props[0x209] = 0
    props[8] = 1
    fail = True
    check(not cx.call(actions[5]) and not word(base + ACTIVE) and not word(ticket), 'ARM on storage fault')
    check(props[8] == 1 and len(paths) - probes == 1, 'Storage fault changed drive or kept probing')
    if auto:
        check(formats() == (0, 1, 1) and not word(pending), 'Storage fault changed image settings')
    meter = check_meter(cx, fn['burst_meter']) if not full else None
    return dict(
        stock=5,
        strips=3,
        rear_dial=True,
        auto_mode=cases,
        translations=3,
        tasks=task_count,
        directories=dirs,
        probes=probes,
        busy_guard=True,
        meter=meter,
        picker_states=9 if full else 0,
    )


def check_meter(cx, target):
    u = cx.u
    cleaned = []

    def clean(machine, pc, size, data):
        cleaned.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    u.hook_add(UC_HOOK_CODE, clean, begin=0x10204B0C, end=0x10204B0C)
    pitch = 768
    y = RAM + 0x10000
    buffer = bytes([0xA5]) * (pitch * 720)
    limit = (68 - 10) * 3459072
    widths = []
    for raw, used, expected in ((0, 0, 216), (12, 0, 103), (0, limit // 2, 108), (23, 0, 0), (0, limit, 0)):
        cleaned.clear()
        u.mem_write(y, buffer)
        u.mem_write(STACK + 0xF0000, struct.pack('<II', used, 1))
        width = cx.call(target, (y, pitch, raw, 0))
        check(width == expected, 'Wrong buffer meter')
        check(cleaned == [(y + i * pitch + 256, 256) for i in range(452, 460)], 'LCD cache line range')
        got = bytearray(u.mem_read(y, len(buffer)))
        for address, size in cleaned:
            start = address - y
            got[start : start + size] = buffer[start : start + size]
        check(got == buffer, 'Meter wrote outside the LCD strip')
        widths.append(width)
    return widths
