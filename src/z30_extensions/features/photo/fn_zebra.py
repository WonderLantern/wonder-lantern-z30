# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Experimental: "Highlight display" as a Fn1 / Fn2 function in the stock custom controls.

Research: docs/quick-access-research.md.

The stock Fn1 / Fn2 function lists (custom setting f2, pages 0x14F / 0x151) get a
43rd row with the stock "Highlight display" text (0x3F9) and icon (0x111D, the movie
i-menu one). Choosing it runs the stock None row first, so the stock setting holds
None (0), then records the button in WL-FNKEY.CFG (a "shadow" assignment). While
the stock setting of that button is None and the record names it:
  - the list opens with the new row marked and focused (init tail hooks),
  - the f2 overview shows the stock highlight icon and name for that button (the
    function code read there becomes PSEUDO, which a copy of the stock code -> name,
    icon table maps),
  - a press in photo live view toggles the photo zebra switch (handler entry hooks).
Choosing any stock function for the button clears the record (hook in the stock
post-choice routine 0x103D8D30). Without the card the button is simply None.

The row tables the stock list code keeps per Fn page (20-byte info rows, 6-byte
up/down rows) are copied with one more entry, and the searches over them count 43.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu.ui import list_top
from ..menu.slots import BLOCKS

PAGE_INDEX = 977   # 970-973 categories, 974 status, 975 film grain, 976 photo LUT / Free Wi-Fi
ROWS = 3           # OFF, Fn1, Fn2: the row number is the button number
LABEL_SLOT, MARK_SLOT = BLOCKS['fnkey'][0], BLOCKS['fnkey2'][0]
TITLE_SLOT, ROOT_SLOT = BLOCKS['fnkey3'][0], BLOCKS['fnkey3'][0] + 1
CURRENT_SLOT = BLOCKS['fnkey4'][0]
MAGIC = 0x4B464C57  # WLFK
TITLE = ('Fn zebra key', ('Fn键切换高光', 'Fn鍵切換高光'))
SIZES = dict(fnkey_get=96, fnkey_labels=384, fnkey_open=160, fnkey_action=384,
             fnkey_save=640, fnkey_restore=640, fnkey_close=128)



def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(off='OFF', fn1='Fn1', fn2='Fn2', empty='', mark='*').items()}
    strings['title'] = resources.alloc(TITLE[0], TITLE[1])
    labels = plan.alloc(struct.pack('<3I', strings['off'], strings['fn1'], strings['fn2']))
    path = plan.alloc(b'A:\\WL-FNKEY.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='fnkey_get', close='fnkey_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'fnkey_save'), ('restore_settings', 'fnkey_restore'),
        ('settings_close', 'fnkey_close'))}
    codes['fnkey_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    codes['fnkey_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}movs r1,#{TITLE_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}movs r1,#{ROOT_SLOT};movs r2,#0;{call('text')}
        {call('fnkey_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:add r1,r5,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['fnkey_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        FNKEY_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['fnkey_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('fnkey_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        {call('fnkey_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['fnkey_open'] = extension['codes']['fnkey_open'].replace('FNKEY_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['fn_zebra_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='WL-FNKEY.CFG',
        functions={k: hex(f[k] | 1) for k in SIZES}, physical_verified=False)


# --- stock Fn lists, overview and press ------------------------------------------

MODE = 0xC2016A68          # +0x44: 0 in photo mode, else movie
MODE_LITERAL = 0x103696B0  # the stock press handlers' literal of MODE
GET, SET = 0x10465984, 0x10465990
HIGHLIGHT = 0x1182         # stock highlight pattern; the zebra page nudges it to re-derive
HIGHLIGHT_TEXT = 0x3F9     # stock "Highlight display" (custom setting g, movie i menu)
HIGHLIGHT_ICON = 0x111D    # its icon in the movie i-menu item list
PSEUDO = 0x60              # function code the overview sees for a shadow assignment
STOCK_ROWS = 42
ROW_ENTRY = 0x1001         # flags of a stock function row (stock text, icon at +20)

# Per button: list page, key, None row callback, init tail, row info table and its users.
BUTTONS = (
    dict(button=1, page=0x14F, key=0x1141, none=0x103D9022,
         tail=0x103D3C74, tail_stock=bytes.fromhex('8cf05eff012803d0'),
         info=0x1074D1C0, info_literals=(0x103DB1D8, 0x103DB5E8, 0x103D3D6C, 0x103D392C),
         info_array=0xC182E900,
         press=0x1036938C, press_stock=bytes.fromhex('70b50546c748002490f84400')),
    dict(button=2, page=0x151, key=0x1144, none=0x103D9876,
         tail=0x103D4044, tail_stock=bytes.fromhex('8cf076fd012803d0'),
         info=0x1074D508, info_literals=(0x103DB5F4, 0x103D3D70, 0x103D41C4, 0x103D3934),
         info_array=0xC182E904,
         press=0x103693EE, press_stock=bytes.fromhex('70b50546af48002490f84400')),
)
INFO_BYTES = 20            # (control id, title, button badge, key|help, screen)
# Screens of 7 rows: 0-6 ... 35-41; the new row 42 is screen 6 on its own. Screen -> first
# row tables (8-byte rows), 6 rows each: searched from one literal (Fn2 at +0x30), read
# through a pointer per page kind (scatter RAM).
SCREENS = ((0xC182E980, 0x11FB06E4, 0x103D38B6, bytes.fromhex('3a8a06212b482b4604e0')),   # Fn1: ldrh r2,[r7,#16]; movs r1,#6; ldr r0,=...; mov r3,r5; b search
           (0xC182E9B0, 0x11FB06E8, 0x103D38C0, bytes.fromhex('294806213a8a2b463030')))   # Fn2: ldr r0,=...; movs r1,#6; ldrh r2,[r7,#16]; mov r3,r5; adds r0,#48
SCREEN_SEARCH = 0x103D38CA  # bl 0x1051A17C (table, count, screen, default)
NEW_SCREEN = 6
STEPS = 0x1074E728         # 6-byte rows (control id, up step, down step); Fn2 at +0xFC
STEP_LITERALS = (0x103DB1D4, 0x103DB5EC)
ROW_COUNTS = (0x103DB14E, 0x103DB1C8, 0x103DB254, 0x103DB2D2,   # Fn1 / Fn2 up, down searches
              0x103D37FE, 0x103D380E)                            # move to a row: info search
NAMES = 0x1074CBD8         # (function code, name text, icon), 47 rows
NAME_LITERALS = (0x103D3510, 0x103D3944)
NAME_COUNTS = ((0x103D332A, bytes.fromhex('2f21')), (0x103D3634, bytes.fromhex('2f26')))
NAME_ROWS = 47
OVERVIEW_ICON = (0x103D3694, bytes.fromhex('c08992f075f904a9'))     # ldrh r0,[r0,#14]; bl get; add r1,sp,#16
OVERVIEW_NAME = (0x103D32AA, bytes.fromhex('f88992f06afb04900421'))  # ldrh r0,[r7,#14]; bl get; str r0,[sp,#16]; movs r1,#4
POST = (0x103D8D30, bytes.fromhex('10b540f24d1468b1'))              # push {r4,lr}; movw r4,#0x14d; cbz r0,...
POST_ZERO = 0x103D8D54
PRESS_BYTES = 12
SIZES_HOOK = dict(fn_shadow=160, fn_key_shadow=64, fn_take=160, fn_toggle=192, fn_clear=128,
                  fn_choose1=96, fn_choose2=96, fn_tail1=64, fn_tail2=64, fn_icon=96, fn_name=96,
                  fn_post=96, fn_press1=64, fn_press2=64, fn_screen1=48, fn_screen2=48)


def free_ids(plan, count):
    """Control IDs no stock page and no extension page uses."""
    im = plan.image
    used = set()
    for index in range(955):
        page = im.words(0xC1832D24 + index * 44, 11)
        if not any(page):
            continue
        meta = im.words(page[10], 7)
        for row in range(meta[5] & 65535):
            used.add(struct.unpack('<H', im.read(meta[3] + row * 28 + 24, 2))[0])
    framework = plan.features['menu_framework']
    used.update(i for ids in framework['control_identifiers'].values() for i in ids)
    ids = [i for i in range(0x2E00, 0x2D00, -1) if i not in used][:count]
    if len(ids) != count:
        raise ValueError('No free control IDs for the Fn rows')
    return ids


def check_stock(im):
    for b in BUTTONS:
        if im.read(b['tail'], 8) != b['tail_stock'] or im.read(b['press'], PRESS_BYTES) != b['press_stock']:
            raise ValueError('Unexpected stock Fn list or press handler')
        if any(im.words(a, 1)[0] != b['info'] for a in b['info_literals'] + (b['info_array'],)):
            raise ValueError('Unexpected stock Fn row info table')
    if any(im.words(a, 1)[0] != STEPS for a in STEP_LITERALS) or any(im.words(a, 1)[0] != NAMES for a in NAME_LITERALS):
        raise ValueError('Unexpected stock Fn step or name table')
    if any(im.read(a, 2) != bytes.fromhex('2a21') for a in ROW_COUNTS) or any(im.read(a, 2) != v for a, v in NAME_COUNTS):
        raise ValueError('Unexpected stock Fn row counts')
    for site, stock in (OVERVIEW_ICON, OVERVIEW_NAME, POST):
        if im.read(site, len(stock)) != stock:
            raise ValueError('Unexpected stock custom controls code')
    if im.words(MODE_LITERAL, 1)[0] != MODE:
        raise ValueError('Unexpected live-view mode literal')
    for table, pointer, site, stock in SCREENS:
        if im.read(site, len(stock)) != stock or im.words(pointer, 1)[0] != table:
            raise ValueError('Unexpected stock Fn screen search')
        if [struct.unpack('<2I', im.read(table + i * 8, 8)) for i in range(6)] != [(i, 7 * i) for i in range(6)]:
            raise ValueError('Unexpected stock Fn screen table')
    names = [struct.unpack('<3I', im.read(NAMES + i * 12, 12)) for i in range(NAME_ROWS)]
    if names[0] != (0, 0x22C, 0xD1) or any(code == PSEUDO for code, _, _ in names):
        raise ValueError('Unexpected stock function name table')


def add(plan):
    """After the menu framework (state, WL-FNKEY.CFG) and photo-zebra (the switch)."""
    im = plan.image
    check_stock(im)
    menu = plan.features['menu_framework']['functions']
    zebra = plan.features['photo_zebra_control']['functions']
    control = plan.features['fn_zebra_control']['functions']
    ext = lambda table, name: n(int(table[name], 16))
    ids = free_ids(plan, len(BUTTONS))

    f = {name: plan.alloc(bytes(size)) for name, size in SIZES_HOOK.items()}
    fn = lambda name: n(f[name])
    codes = {}
    # fn_shadow(button): 1 while the stock function is None and the record names the button.
    codes['fn_shadow'] = f'''push {{r4,lr}};mov r4,r0;
        cmp r4,#1;bne fn2;{c('r0',BUTTONS[0]['key'])}b read;fn2:{c('r0',BUTTONS[1]['key'])}
        read:{n(GET)}uxtb r0,r0;cmp r0,#0;bne no;
        {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq no;
        ldr r0,[r0];cmp r0,r4;bne no;movs r0,#1;pop {{r4,pc}};
        no:movs r0,#0;pop {{r4,pc}};'''
    # fn_key_shadow(setting key): the same, by the photo key the overview reads.
    codes['fn_key_shadow'] = f'''{c('r1',BUTTONS[0]['key'])}cmp r0,r1;bne k2;movs r0,#1;b go;
        k2:{c('r1',BUTTONS[1]['key'])}cmp r0,r1;bne no;movs r0,#2;
        go:ldr.w pc,={f['fn_shadow'] | 1};no:movs r0,#0;bx lr;'''
    # fn_toggle: flip the photo zebra switch, re-derive the native pattern, save.
    codes['fn_toggle'] = f'''push {{r4-r6,lr}};
        {ext(zebra,'zebra_get')}cmp r0,#0;beq done;
        ldr r1,[r0];cmp r1,#0;ite eq;moveq r1,#1;movne r1,#0;str r1,[r0];dmb ish;
        {c('r0',HIGHLIGHT)}{n(GET)}mov r6,r0;cmp r6,#2;bhi save;
        {c('r0',HIGHLIGHT)}movs r1,#0;cmp r6,#0;it eq;moveq r1,#1;{n(SET)}
        {c('r0',HIGHLIGHT)}mov r1,r6;{n(SET)}
        save:{ext(zebra,'zebra_save')}
        done:pop {{r4-r6,pc}};'''
    # fn_take(button): photo mode and a shadow assignment -> toggle; 1 when taken.
    codes['fn_take'] = f'''push {{r4,lr}};mov r4,r0;
        {c('r0',MODE)}ldrb r0,[r0,#0x44];cmp r0,#0;bne no;
        mov r0,r4;{fn('fn_shadow')}cmp r0,#0;beq no;
        {fn('fn_toggle')}movs r0,#1;pop {{r4,pc}};
        no:movs r0,#0;pop {{r4,pc}};'''
    # fn_clear(button): a stock function was chosen for it; drop its record.
    codes['fn_clear'] = f'''push {{r4,lr}};mov r4,r0;
        {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq done;
        ldr r1,[r0];cmp r1,r4;bne done;movs r1,#0;str r1,[r0];dmb ish;{ext(control,'fnkey_save')}
        done:pop {{r4,pc}};'''
    # Post-choice routine (r0: 0 Fn1, 1 Fn2, r1: old value): clear, then the stock entry.
    codes['fn_post'] = f'''push {{r0-r4,lr}};cmp r0,#1;bhi stock;adds r0,#1;{fn('fn_clear')}
        stock:pop {{r0-r4,lr}};push {{r4,lr}};movw r4,#0x14d;cmp r0,#0;beq zero;
        ldr.w pc,={POST[0] + 8 | 1};zero:ldr.w pc,={POST_ZERO | 1};'''
    # Overview: the function code read for a button row; PSEUDO for a shadow assignment.
    for name, (site, stock), reg, tail in (
            ('fn_icon', OVERVIEW_ICON, 'r0', 'add r1,sp,#16;'),
            ('fn_name', OVERVIEW_NAME, 'r7', 'str r0,[sp,#16];movs r1,#4;')):
        codes[name] = f'''ldrh r0,[{reg},#14];push {{r0,r1}};{n(GET)}ldr r1,[sp];cmp r0,#0;bne done;
            mov r0,r1;{fn('fn_key_shadow')}cmp r0,#0;beq done;movs r0,#{PSEUDO};
            done:add sp,#8;{tail}ldr.w pc,={site + len(stock) | 1};'''
    for b, ident in zip(BUTTONS, ids):
        k = b['button']
        # The new row: the stock None row first (stock value 0, post routine), then the record.
        codes[f'fn_choose{k}'] = f'''push {{r4,lr}};{n(b['none'])}mov r4,r0;
            {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq done;
            movs r1,#{k};str r1,[r0];dmb ish;{ext(control,'fnkey_save')}
            done:mov r0,r4;pop {{r4,pc}};'''
        # List init tail (r4: the control id to focus and mark).
        codes[f'fn_tail{k}'] = f'''movs r0,#{k};{fn('fn_shadow')}cmp r0,#0;beq keep;movw r4,#{ident};
            keep:{n(0x10460B34)}cmp r0,#1;beq skip;
            ldr.w pc,={b['tail'] + 8 | 1};skip:ldr.w pc,={b['tail'] + 16 | 1};'''
        # Press in live view: taken, or the stock entry replayed (literal as a constant).
        codes[f'fn_press{k}'] = f'''push {{r4-r6,lr}};mov r5,r0;push {{r1-r3}};
            movs r0,#{k};{fn('fn_take')}pop {{r1-r3}};cmp r0,#0;beq stock;
            movs r0,#0;pop {{r4-r6,pc}};
            stock:{c('r0',MODE)}movs r4,#0;ldrb.w r0,[r0,#0x44];
            ldr.w pc,={b['press'] + PRESS_BYTES | 1};'''
    # Screen tables with screen 6 (row 42), searched with 7 rows.
    screen_tables = []
    for k, (table, pointer, site, stock) in enumerate(SCREENS, 1):
        copy = plan.alloc(im.read(table, 6 * 8) + struct.pack('<2I', NEW_SCREEN, STOCK_ROWS))
        screen_tables.append(copy)
        codes[f'fn_screen{k}'] = f'''ldrh r2,[r7,#16];movs r1,#7;{c('r0',copy)}mov r3,r5;
            ldr.w pc,={SCREEN_SEARCH | 1};'''
        plan.edit(pointer, struct.pack('<I', copy), f'Fn{k} list: screens by kind', struct.pack('<I', table))
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES_HOOK[name]))
    for k, (table, pointer, site, stock) in enumerate(SCREENS, 1):
        plan.edit(site, jump(site, f[f'fn_screen{k}'], len(stock)), f'Fn{k} list: screen search', stock)

    # The new rows: control, events, row info.
    report_rows = []
    for b, ident in zip(BUTTONS, ids):
        obj = im.words(0xC1832D24 + b['page'] * 44, 11)
        source = im.rom(obj[10])
        header = im.words(source, 7)
        if header[5] & 0xFFFF != STOCK_ROWS:
            raise ValueError('Unexpected stock Fn list rows')
        controls = im.read(header[3], STOCK_ROWS * 28)
        row = bytearray(controls[-28:])                       # the None row
        struct.pack_into('<2I', row, 0, HIGHLIGHT_TEXT, 0xFFFF)
        struct.pack_into('<I', row, 16, ROW_ENTRY)
        struct.pack_into('<2I', row, 20, HIGHLIGHT_ICON, ident)
        dispatch = list(im.words(header[4], STOCK_ROWS))
        events = []
        for k in range(32):
            quad = list(im.words(dispatch[-1] + k * 16, 4))
            if quad[1] == b['none'] | 1:
                quad[1] = f[f"fn_choose{b['button']}"] | 1
            events += quad
            if quad[0] == 0x31E:
                break
        else:
            raise ValueError('Missing stock event terminator')
        dispatch.append(plan.alloc(struct.pack(f'<{len(events)}I', *events)))
        plan.edit(source + 12, struct.pack('<2I', plan.alloc(controls + bytes(row)),
                                           plan.alloc(struct.pack(f'<{len(dispatch)}I', *dispatch))),
                  f"Fn{b['button']} list: highlight display row", struct.pack('<2I', header[3], header[4]))
        plan.edit(source + 20, struct.pack('<I', (header[5] & 0xFFFF0000) | (STOCK_ROWS + 1)),
                  f"Fn{b['button']} list: row count", struct.pack('<I', header[5]))
        info = bytearray(im.read(b['info'], STOCK_ROWS * INFO_BYTES))
        extra = bytearray(info[-INFO_BYTES:])                 # the None row's info, screen 6
        struct.pack_into('<H', extra, 0, ident)
        struct.pack_into('<H', extra, 16, NEW_SCREEN)
        copy = plan.alloc(bytes(info + extra))
        for literal in b['info_literals']:
            plan.edit(literal, struct.pack('<I', copy), f"Fn{b['button']} list: row info", struct.pack('<I', b['info']))
        plan.edit(im.rom(b['info_array']), struct.pack('<I', copy), f"Fn{b['button']} list: row info by kind",
                  struct.pack('<I', b['info']))
        report_rows.append(dict(button=f"Fn{b['button']}", page=hex(b['page']), control_id=hex(ident),
                                info=hex(copy), choose=hex(f[f"fn_choose{b['button']}"] | 1)))
    # Up/down steps: Fn1 rows 0-41, its new row on Fn2's (never focused) header slot,
    # Fn2 rows 1-41 at +0xFC, its new row after them. None: down +1 to the new row;
    # the new row: up -1, down +2 (wraps to row 1 as None did). Row 1 keeps up -2,
    # which now wraps to the new row (the last row, as None was).
    steps = bytearray(im.read(STEPS, 2 * STOCK_ROWS * 6))
    for base in (0, STOCK_ROWS * 6):
        if (struct.unpack_from('<hh', steps, base + 41 * 6 + 2) != (-1, 2) or
                struct.unpack_from('<hh', steps, base + 6 + 2) != (-2, 1)):
            raise ValueError('Unexpected stock Fn up/down steps')
        struct.pack_into('<h', steps, base + 41 * 6 + 4, 1)
    steps += bytes(6)
    struct.pack_into('<Hhh', steps, STOCK_ROWS * 6, ids[0], -1, 2)
    struct.pack_into('<Hhh', steps, 2 * STOCK_ROWS * 6, ids[1], -1, 2)
    step_copy = plan.alloc(bytes(steps))
    for literal in STEP_LITERALS:
        plan.edit(literal, struct.pack('<I', step_copy), 'Fn lists: up/down steps', struct.pack('<I', STEPS))
    for site in ROW_COUNTS:
        plan.edit(site, bytes([STOCK_ROWS + 1, 0x21]), 'Fn lists: 43 rows in the row searches', bytes.fromhex('2a21'))
    # Overview: the stock name/icon table plus PSEUDO -> highlight display.
    name_copy = plan.alloc(im.read(NAMES, NAME_ROWS * 12) + struct.pack('<3I', PSEUDO, HIGHLIGHT_TEXT, HIGHLIGHT_ICON))
    for literal in NAME_LITERALS:
        plan.edit(literal, struct.pack('<I', name_copy), 'Fn overview: function names', struct.pack('<I', NAMES))
    for site, stock in NAME_COUNTS:
        plan.edit(site, bytes([NAME_ROWS + 1, stock[1]]), 'Fn overview: name count', stock)
    for name, (site, stock) in (('fn_icon', OVERVIEW_ICON), ('fn_name', OVERVIEW_NAME), ('fn_post', POST)):
        plan.edit(site, jump(site, f[name], len(stock)), f'Fn custom controls: {name}', stock)
    for b in BUTTONS:
        k = b['button']
        plan.edit(b['tail'], jump(b['tail'], f[f'fn_tail{k}'], 8), f'Fn{k} list: mark the shadow row', b['tail_stock'])
        plan.edit(b['press'], jump(b['press'], f[f'fn_press{k}'], PRESS_BYTES), f'Fn{k} press: highlight display',
                  b['press_stock'])
    plan.features['fn_zebra'] = dict(
        rows=report_rows, steps=hex(step_copy), screens=[hex(x) for x in screen_tables], names=hex(name_copy), pseudo_code=hex(PSEUDO),
        text=hex(HIGHLIGHT_TEXT), icon=hex(HIGHLIGHT_ICON),
        handlers=[dict(button=f"Fn{b['button']}", site=hex(b['press']), resume=hex(b['press'] + PRESS_BYTES),
                       photo_key=hex(b['key']), entry=hex(f[f"fn_press{b['button']}"] | 1)) for b in BUTTONS],
        functions={k: hex(v | 1) for k, v in f.items()},
        condition='photo mode, stock function None (0), WL-FNKEY.CFG names this button',
        action='toggle the photo zebra switch (WL-ZEBRA.CFG) and re-derive 0x1182',
        stock_setting_written=False, camera_verified=False)
