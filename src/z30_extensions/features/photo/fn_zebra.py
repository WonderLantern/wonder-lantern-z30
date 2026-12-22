# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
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



def prepare(plan, f, resources, allocation_size, star=False, hidden=False):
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
        enabled_max=ROWS - 1, selected_max=ROWS - 1, load_sound=False, restore_enabled=True,
        extra_offset=12 if star else None, extra_max=2)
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
    if star or hidden:
        # Hidden page. Its label, mark and title slots belong to the visible starlight,
        # pre-capture and Live Photo pages.
        codes['fnkey_labels'] = 'movs r0,#0;bx lr;'
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 448, codes=codes)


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
PSEUDO = 0x60              # function code the overview sees for a shadow zebra assignment
PLUT_TITLE_SLOT = BLOCKS['fn_plut'][0]  # dedicated ASCII text slot 288 ("Photo LUT", all languages)
STAR_PSEUDO, STAR_TEXT = 0x62, 0xFFFE
PLUT_TEXT = 0xFFFF         # sentinel in NAMES table -> rendered via PLUT_TITLE_SLOT in f2 overview
PLUT_PSEUDO = 0x61         # function code the overview sees for a shadow Photo LUT assignment
# Shooting loop upstream action filter (0x102F763E -> 0x103598AE(action)): hook the call-free
# window at 0x103598BA (after bl KEY_MAP_FN and bl UI_STATE_FN; KEY_MAP_FN leaves all dial codes
# untouched). Returning 0 drops the action (r4 = 0xBB) before exposure/shutter/aperture/UI handlers.
ACTION_FILTER = 0x103598AE
ACTION_FILTER_HOOK = 0x103598BA
ACTION_FILTER_STOCK = bytes.fromhex('1128204603d2bde81040')  # cmp r0,#0x11; mov r0,r4; bhs 0x103598c8; pop.w {r4,lr}
ACTION_FILTER_RESUME = 0x103598C4
ACTION_FILTER_BHS = 0x103598C8
# Multi-key/hold action mapper (0x102F7536 -> 0x103063D0(action, flag)): when Fn1/Fn2 is held,
# stock calls this BEFORE ACTION_FILTER and converts dial codes 0x45..0x48 into 1! Hooking here
# catches Fn+dial before it is swallowed and returns 0xBB (drop) when consumed.
DIAL_MAP_FN = 0x103063D0
DIAL_MAP_STOCK = bytes.fromhex('362817d025dc0d284cd009dc')
UI_STATE_FN = 0x10310C4C   # returns 0 in live view
# Stock "Fn held" state (0x1008xxxx module, 2026-12-11 research): each button binding (76 bytes)
# keeps at +0x2C the key of its hold + dial function and at +0x38 the dial mode looked up from it
# (0x10085B40, table 0x107251B8: function code -> mode 0..0x16, None -> 0). A press stores the
# mode in [0xC1811B3C + 0x1D] (0x10083544); while it is non-zero the dials go to the mode
# dispatch (0x10085426) and not to exposure (0x1008570C). A shadow Photo LUT button gets
# BIND_MODE, which no stock function uses: the stock blocks exposure and draws no list of its
# own (UI id 0); every mode reader takes it (validity 0x10081B72 says yes, the dispatch returns).
# Checked on each key event in the binding scan (0x100836C2), so it follows WL-FNKEY.CFG.
BIND_MODE = 0x19
BIND_SCAN = 0x100836C2
BIND_SCAN_STOCK = bytes.fromhex('9af83800d0b1e26857f82810')  # ldrb.w r0,[sl,#0x38]; cbz r0,skip; ldr r2,[r4,#0xc]; ldr.w r1,[r7,r8,lsl #2]
BIND_SCAN_RESUME, BIND_SCAN_SKIP = BIND_SCAN + 12, 0x100836FE
BIND_GET = 0x101990A0      # the module's settings read (key) -> value
KEY_MAP_FN = 0x10359810    # called by stock ACTION_FILTER
# Physical key-hold state struct at 0xC200A7A0 (returned by 0x102F1412(1), literal at 0x102F15EC;
# checked at 0x102F1560 / 0x102F2EDE): bit 14 (0x4000) of u16 at +0x04 = Fn1 held, +0x2C = Fn2 held.
FN1_HOLD_ADDR = 0xC200A7A4
FN2_HOLD_ADDR = 0xC200A7CC
FN_HOLD_MASK = 0x4000
STOCK_ROWS = 42
ROW_ENTRY = 0x1001         # flags of a stock function row (stock text, icon at +20)
ROW_ENTRY_DYNAMIC = 0x1201 # flags of a dynamic ASCII text slot row (icon at +20, same as imenu_page2)
FIND_CONTROL = 0x10454210  # (control id, registry) -> widget
WIDGET_SET = 0x104546C2    # (widget, text_id_or_slot, kind: 1=stock, 2=dynamic ASCII)
TEXT_SLOT_ASCII = 0x10454EFE  # (char* ascii, slot, style=0): always writes 1-byte ASCII in all languages
# Hook starts at bl 0x104546c6's return (0x103D3310) and ends right after bl FIND_CONTROL (0x103D331A).
OVERVIEW_NAME_SET = (0x103D3310, bytes.fromhex('e16840f6400080f07bff'))  # ldr r1,[r4,#0xc]; movw r0,#0x840; bl FIND_CONTROL
OVERVIEW_NAME_SET_RESUME = 0x103D3320

# Per button: list page, key, None row callback, init tail, row info table and its users.
# Each tail window starts at bl 0x10460B34's return and ends right after bl 0x1045D54C.
BUTTONS = (
    dict(button=1, page=0x14F, key=0x1141, none=0x103D9022,
         tail=0x103D3C78, tail_stock=bytes.fromhex('012803d02146304689f064fc'),
         info=0x1074D1C0, info_literals=(0x103DB1D8, 0x103DB5E8, 0x103D3D6C, 0x103D392C),
         info_array=0xC182E900,
         press=0x1036938C, press_stock=bytes.fromhex('70b50546c748002490f84400')),
    dict(button=2, page=0x151, key=0x1144, none=0x103D9876,
         tail=0x103D4048, tail_stock=bytes.fromhex('012803d02146304689f07cfa'),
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
OVERVIEW_ICON = (0x103D367E, bytes.fromhex('696a01293ed0298a02293fd0'))  # call-free 3-way table select before bl GET
OVERVIEW_ICON_RESUME = 0x103D369A
OVERVIEW_NAME = (0x103D32B0, bytes.fromhex('0490042104aa3046'))          # call-free window right after bl GET (r7 still live)
POST = (0x103D8D30, bytes.fromhex('10b540f24d1468b1'))              # push {r4,lr}; movw r4,#0x14d; cbz r0,...
POST_ZERO = 0x103D8D54
PRESS_BYTES = 12
SIZES_HOOK = dict(fn_shadow=160, fn_plut_shadow=160, fn_key_shadow=96, fn_take=160, fn_toggle=192, fn_clear=160,
                  fn_choose1=96, fn_choose2=96, fn_choose_plut1=96, fn_choose_plut2=96,
                  fn_tail1=144, fn_tail2=144, fn_icon=144, fn_name=112, fn_name_set=128,
                  fn_post=96, fn_press1=64, fn_press2=64, fn_screen1=48, fn_screen2=48,
                  fn_dial_try=576, fn_dial_filter=112, fn_dial_map=128,
                  fn_lut_mode=96, fn_bind_scan=96)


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
        if im.read(b['tail'], len(b['tail_stock'])) != b['tail_stock'] or im.read(b['press'], PRESS_BYTES) != b['press_stock']:
            raise ValueError('Unexpected stock Fn list or press handler')
        if any(im.words(a, 1)[0] != b['info'] for a in b['info_literals'] + (b['info_array'],)):
            raise ValueError('Unexpected stock Fn row info table')
    if any(im.words(a, 1)[0] != STEPS for a in STEP_LITERALS) or any(im.words(a, 1)[0] != NAMES for a in NAME_LITERALS):
        raise ValueError('Unexpected stock Fn step or name table')
    if any(im.read(a, 2) != bytes.fromhex('2a21') for a in ROW_COUNTS) or any(im.read(a, 2) != v for a, v in NAME_COUNTS):
        raise ValueError('Unexpected stock Fn row counts')
    for site, stock in (OVERVIEW_ICON, OVERVIEW_NAME, OVERVIEW_NAME_SET, POST):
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
    if names[0] != (0, 0x22C, 0xD1) or any(code in (PSEUDO, PLUT_PSEUDO) for code, _, _ in names):
        raise ValueError('Unexpected stock function name table')
    if im.read(ACTION_FILTER_HOOK, len(ACTION_FILTER_STOCK)) != ACTION_FILTER_STOCK:
        raise ValueError('Unexpected stock action filter entry')
    if im.read(DIAL_MAP_FN, len(DIAL_MAP_STOCK)) != DIAL_MAP_STOCK:
        raise ValueError('Unexpected stock dial map entry')


def add(plan):
    """After the menu framework (state, WL-FNKEY.CFG), photo-zebra and/or photo-lut."""
    im = plan.image
    check_stock(im)
    menu = plan.features['menu_framework']['functions']
    zebra_feat = plan.features.get('photo_zebra_control')
    zebra = zebra_feat['functions'] if zebra_feat else None
    plut_ctrl = plan.features.get('photo_lut_control')
    plut_feat = plan.features.get('photo_lut')
    has_plut = bool(plut_ctrl and plut_feat)
    star = plan.features.get('starlight')
    if not zebra and not has_plut and not star:
        return
    control = plan.features['fn_zebra_control']['functions']
    ext = lambda table, name: n(int(table[name], 16))

    extra_defs = []
    if zebra:
        extra_defs.append(dict(key='zebra', pseudo=PSEUDO, text=HIGHLIGHT_TEXT, row_text=HIGHLIGHT_TEXT,
                               row_flags=ROW_ENTRY, icon=HIGHLIGHT_ICON,
                               state_off=0, choose_prefix='fn_choose', shadow_fn='fn_shadow'))
    if has_plut:
        from importlib.resources import files
        from ..menu import images
        plut_png = files('z30_extensions.platform').joinpath('imenu_icon_plut.png').read_bytes()
        plut_icon = images.register(plan, [(plut_png, images.MASK)])
        extra_defs.append(dict(key='plut', pseudo=PLUT_PSEUDO, text=PLUT_TEXT, row_text=PLUT_TITLE_SLOT,
                               row_flags=ROW_ENTRY_DYNAMIC, icon=plut_icon,
                               state_off=8, choose_prefix='fn_choose_plut', shadow_fn='fn_plut_shadow'))
    sizes = SIZES_HOOK.copy()
    star_label = None
    if star:
        from ..liveview.starlight import FN_SLOT
        if any(im.words(NAMES + i * 12, 1)[0] == STAR_PSEUDO for i in range(NAME_ROWS)):
            raise ValueError('Starlight Fn code already used')
        star_label = plan.alloc(b'Starlight view\0')
        extra_defs.append(dict(key='star', pseudo=STAR_PSEUDO, text=STAR_TEXT, row_text=FN_SLOT,
                               row_flags=ROW_ENTRY_DYNAMIC, icon=HIGHLIGHT_ICON,
                               state_off=12, choose_prefix='fn_choose_star', shadow_fn='fn_star_shadow'))
        sizes.update(fn_star_shadow=160, fn_choose_star1=96, fn_choose_star2=96,
                     fn_key_shadow=160, fn_tail1=224, fn_tail2=224, fn_name_set=192)
    n_extra = len(extra_defs)
    total_rows = STOCK_ROWS + n_extra
    all_ids = free_ids(plan, len(BUTTONS) * n_extra)
    # Per button: list of control IDs corresponding to extra_defs.
    ids_by_btn = [[all_ids[bi + ei * len(BUTTONS)] for ei in range(n_extra)] for bi in range(len(BUTTONS))]
    ids = [ids_by_btn[bi][0] for bi in range(len(BUTTONS))]

    f = {name: plan.alloc(bytes(size)) for name, size in sizes.items()}
    plut_ascii_label = plan.alloc(b'Photo LUT\0') if has_plut else 0
    strip_info = None
    if has_plut:
        from . import fn_lut_strip
        strip_info = fn_lut_strip.add(plan, control, plut_ctrl, plut_feat, menu,
                                      plut_ascii_label, PLUT_TITLE_SLOT)
    fn = lambda name: n(f[name])
    codes = {}
    # fn_shadow(button): 1 while stock function is None and zebra record (offset 0) names the button.
    codes['fn_shadow'] = f'''push {{r4,lr}};mov r4,r0;
        cmp r4,#1;bne fn2;{c('r0',BUTTONS[0]['key'])}b read;fn2:{c('r0',BUTTONS[1]['key'])}
        read:{n(GET)}uxtb r0,r0;cmp r0,#0;bne no;
        {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq no;
        ldr r0,[r0];cmp r0,r4;bne no;movs r0,#1;pop {{r4,pc}};
        no:movs r0,#0;pop {{r4,pc}};'''
    # fn_plut_shadow(button): 1 while stock function is None and plut record (offset 8) names the button.
    codes['fn_plut_shadow'] = (
        f'''push {{r4,lr}};mov r4,r0;
        cmp r4,#1;bne fn2;{c('r0',BUTTONS[0]['key'])}b read;fn2:{c('r0',BUTTONS[1]['key'])}
        read:{n(GET)}uxtb r0,r0;cmp r0,#0;bne no;
        {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq no;
        ldr r0,[r0,#8];cmp r0,r4;bne no;movs r0,#1;pop {{r4,pc}};
        no:movs r0,#0;pop {{r4,pc}};'''
        if has_plut else 'movs r0,#0;bx lr;'
    )
    # fn_key_shadow(setting key): returns PSEUDO (0x60) for zebra, PLUT_PSEUDO (0x61) for plut, or 0.
    key_checks = ''
    if zebra:
        key_checks += f"mov r0,r4;{fn('fn_shadow')}cmp r0,#0;beq chk_plut;movs r0,#{PSEUDO};pop {{r4,pc}};chk_plut:"
    if has_plut:
        key_checks += f"mov r0,r4;{fn('fn_plut_shadow')}cmp r0,#0;beq no;movs r0,#{PLUT_PSEUDO};pop {{r4,pc}};"
    if star:
        codes['fn_star_shadow'] = f'''push {{r4,lr}};mov r4,r0;
            cmp r4,#1;bne fn2;{c('r0',BUTTONS[0]['key'])}b read;fn2:{c('r0',BUTTONS[1]['key'])}
            read:{n(GET)}uxtb r0,r0;cmp r0,#0;bne no;
            {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq no;
            ldr r0,[r0,#12];cmp r0,r4;bne no;movs r0,#1;pop {{r4,pc}};
            no:movs r0,#0;pop {{r4,pc}};'''
        key_checks = f"mov r0,r4;{fn('fn_star_shadow')}cmp r0,#0;beq other;movs r0,#{STAR_PSEUDO};pop {{r4,pc}};other:" + key_checks
    codes['fn_key_shadow'] = f'''push {{r4,lr}};
        {c('r1',BUTTONS[0]['key'])}cmp r0,r1;bne k2;movs r4,#1;b go;
        k2:{c('r1',BUTTONS[1]['key'])}cmp r0,r1;bne no;movs r4,#2;
        go:{key_checks}
        no:movs r0,#0;pop {{r4,pc}};'''
    # fn_toggle: flip the photo zebra switch, re-derive the native pattern, save.
    codes['fn_toggle'] = (
        f'''push {{r4-r6,lr}};
        {ext(zebra,'zebra_get')}cmp r0,#0;beq done;
        ldr r1,[r0];cmp r1,#0;ite eq;moveq r1,#1;movne r1,#0;str r1,[r0];dmb ish;
        {c('r0',HIGHLIGHT)}{n(GET)}mov r6,r0;cmp r6,#2;bhi save;
        {c('r0',HIGHLIGHT)}movs r1,#0;cmp r6,#0;it eq;moveq r1,#1;{n(SET)}
        {c('r0',HIGHLIGHT)}mov r1,r6;{n(SET)}
        save:{ext(zebra,'zebra_save')}
        done:pop {{r4-r6,pc}};'''
        if zebra else 'bx lr;'
    )
    # fn_take(button): photo mode and a zebra shadow assignment -> toggle; 1 when taken.
    codes['fn_take'] = (
        f'''push {{r4,lr}};mov r4,r0;
        {c('r0',MODE)}ldrb r0,[r0,#0x44];cmp r0,#0;bne no;
        mov r0,r4;{fn('fn_shadow')}cmp r0,#0;beq no;
        {fn('fn_toggle')}movs r0,#1;pop {{r4,pc}};
        no:movs r0,#0;pop {{r4,pc}};'''
        if zebra else 'movs r0,#0;bx lr;'
    )
    clear_star = ''
    if star:
        fallback = (f"mov r0,r4;{fn('fn_shadow')}cmp r0,#0;beq no;{fn('fn_toggle')}b taken;"
                    if zebra else 'b no;')
        codes['fn_take'] = f'''push {{r4,lr}};mov r4,r0;
            {c('r0',MODE)}ldrb r0,[r0,#0x44];cmp r0,#0;bne no;
            mov r0,r4;{fn('fn_star_shadow')}cmp r0,#0;beq other;
            {ext(star['functions'],'star_toggle')}
            taken:movs r0,#1;pop {{r4,pc}};
            other:{fallback}no:movs r0,#0;pop {{r4,pc}};'''
        clear_star = 'ldr r1,[r0,#12];cmp r1,r4;bne chk0;movs r1,#0;str r1,[r0,#12];movs r5,#1;chk0:'
    # fn_clear(button): a stock function was chosen for it; drop any shadow record pointing to it.
    codes['fn_clear'] = f'''push {{r4-r5,lr}};mov r4,r0;movs r5,#0;
        {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq done;
        {clear_star}ldr r1,[r0];cmp r1,r4;bne chk8;movs r1,#0;str r1,[r0];movs r5,#1;
        chk8:ldr r1,[r0,#8];cmp r1,r4;bne maybe_save;movs r1,#0;str r1,[r0,#8];movs r5,#1;
        maybe_save:cmp r5,#0;beq done;dmb ish;{ext(control,'fnkey_save')}
        done:pop {{r4-r5,pc}};'''
    # Post-choice routine (r0: 0 Fn1, 1 Fn2, r1: old value): clear, then the stock entry.
    codes['fn_post'] = f'''push {{r0-r4,lr}};cmp r0,#1;bhi stock;adds r0,#1;{fn('fn_clear')}
        stock:pop {{r0-r4,lr}};push {{r4,lr}};movw r4,#0x14d;cmp r0,#0;beq zero;
        ldr.w pc,={POST[0] + 8 | 1};zero:ldr.w pc,={POST_ZERO | 1};'''
    # Overview: the function code read for a button row; PSEUDO/PLUT_PSEUDO for shadow assignments.
    codes['fn_icon'] = f'''ldr r1,[r5,#0x24];cmp r1,#1;beq ic_p2;
        ldrh r1,[r5,#0x10];cmp r1,#2;beq ic_p3;
        {c('r1',0x1074c89c)}b ic_calc;
        ic_p2:{c('r1',0x1074c9dc)}b ic_calc;
        ic_p3:{c('r1',0x1074c93c)}
        ic_calc:add.w r0,r0,r0,lsl #2;add.w r0,r1,r0,lsl #2;
        ldrh r0,[r0,#14];push {{r0,r1}};{n(GET)}ldr r1,[sp];cmp r0,#0;bne done;
        mov r0,r1;{fn('fn_key_shadow')}
        done:add sp,#8;ldr.w pc,={OVERVIEW_ICON_RESUME | 1};'''
    codes['fn_name'] = f'''cmp r0,#0;bne done;
        ldrh r0,[r7,#14];{fn('fn_key_shadow')}
        done:str r0,[sp,#16];movs r1,#4;add r2,sp,#16;mov r0,r6;
        ldr.w pc,={OVERVIEW_NAME[0] + len(OVERVIEW_NAME[1]) | 1};'''
    # Overview name widget: PLUT_TEXT (0xFFFF) renders dynamic ASCII slot PLUT_TITLE_SLOT ("Photo LUT").
    star_name = (f'''movw r12,#{STAR_TEXT};cmp sl,r12;bne ns_other;
        push {{r0,r1}};{c('r0',star_label)}movs r1,#{FN_SLOT};movs r2,#0;{n(TEXT_SLOT_ASCII)}pop {{r0,r1}};
        movs r1,#{FN_SLOT};movs r2,#2;b ns_go;ns_other:''' if star else '')
    plut_name = (f'''movw r12,#{PLUT_TEXT};cmp sl,r12;bne ns_stock;
        push {{r0}};{c('r0',plut_ascii_label)}{c('r1',PLUT_TITLE_SLOT)}movs r2,#0;{n(TEXT_SLOT_ASCII)}pop {{r0}};
        {c('r1',PLUT_TITLE_SLOT)}movs r2,#2;b ns_go;''' if has_plut else '')
    codes['fn_name_set'] = (
        f'''ldr r1,[r4,#0xc];movw r0,#0x840;{n(FIND_CONTROL)}{star_name}{plut_name}
        ns_stock:mov r1,sl;movs r2,#1;
        ns_go:{n(WIDGET_SET)}ldr.w pc,={OVERVIEW_NAME_SET_RESUME | 1};'''
        if has_plut or star else f'''ldr r1,[r4,#0xc];movw r0,#0x840;{n(FIND_CONTROL)}mov r1,sl;{n(0x104546C6)}ldr.w pc,={OVERVIEW_NAME_SET_RESUME | 1};'''
    )
    for bi, b in enumerate(BUTTONS):
        k = b['button']
        # Choose zebra row: stock None first (clears both records via fn_post), then write offset 0.
        codes[f'fn_choose{k}'] = f'''push {{r4,lr}};{n(b['none'])}mov r4,r0;
            {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq done;
            movs r1,#{k};str r1,[r0];dmb ish;{ext(control,'fnkey_save')}
            done:mov r0,r4;pop {{r4,pc}};'''
        # Choose Photo LUT row: stock None first (clears both records via fn_post), then write offset 8.
        codes[f'fn_choose_plut{k}'] = (
            f'''push {{r4,lr}};{n(b['none'])}mov r4,r0;
            {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq done;
            movs r1,#{k};str r1,[r0,#8];dmb ish;{ext(control,'fnkey_save')}
            done:mov r0,r4;pop {{r4,pc}};'''
            if has_plut else 'movs r0,#0;bx lr;'
        )
        # List init tail (r4: the control id to focus and mark). Populate pure 1-byte ASCII slot 288 first.
        plut_lbl_init = (f"{c('r0',plut_ascii_label)}{c('r1',PLUT_TITLE_SLOT)}movs r2,#0;{n(TEXT_SLOT_ASCII)}"
                         if has_plut else '')
        if star:
            codes[f'fn_choose_star{k}'] = f'''push {{r4,lr}};{n(b['none'])}mov r4,r0;
                {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq done;
                movs r1,#{k};str r1,[r0,#12];dmb ish;{ext(control,'fnkey_save')}
                done:mov r0,r4;pop {{r4,pc}};'''
            plut_lbl_init += f"{c('r0',star_label)}movs r1,#{FN_SLOT};movs r2,#0;{n(TEXT_SLOT_ASCII)}"
        tail_checks = ''
        for ei, edef in enumerate(extra_defs):
            ident = ids_by_btn[bi][ei]
            tail_checks += f"movs r0,#{k};{fn(edef['shadow_fn'])}cmp r0,#0;beq nxt_{ei};movw r4,#{ident};b keep;nxt_{ei}:"
        codes[f'fn_tail{k}'] = f'''push {{r0,r5}};{plut_lbl_init}{tail_checks}
            keep:pop {{r0,r5}};cmp r0,#1;beq skip;
            mov r1,r4;mov r0,r6;{n(0x1045D54C)}
            skip:ldr.w pc,={b['tail'] + len(b['tail_stock']) | 1};'''
        # Press in live view: taken by zebra, or the stock entry replayed.
        codes[f'fn_press{k}'] = f'''push {{r4-r6,lr}};mov r5,r0;push {{r1-r3}};
            movs r0,#{k};{fn('fn_take')}pop {{r1-r3}};cmp r0,#0;beq stock;
            movs r0,#0;pop {{r4-r6,pc}};
            stock:{c('r0',MODE)}movs r4,#0;ldrb.w r0,[r0,#0x44];
            ldr.w pc,={b['press'] + PRESS_BYTES | 1};'''
    # Live-view Fn1/Fn2 hold + main/sub dial handler shared by DIAL_MAP_FN (0x103063D0) and
    # ACTION_FILTER (0x103598AE): 0x45/0x48 = step -1, 0x46/0x47 = step +1.
    # fn_dial_try(r0=action) -> 1 if consumed (Photo LUT cycled + HUD drawn), 0 otherwise.
    if has_plut:
        plut_fns = plut_ctrl['functions']
        next_slot_fn = int(plut_feat['next_slot'], 16) & ~1
        draw_hud_fn = int(plut_feat['draw_hud'], 16) & ~1
        strip_name_cb = int(strip_info['functions']['strip_name_cb'], 16) & ~1
        codes['fn_dial_try'] = f'''push {{r4-r9,lr}};sub sp,#4;mov r4,r0;
            subs r0,r4,#0x45;cmp r0,#4;blo d_grp;
            subs r0,r4,#0x83;cmp r0,#4;blo d_grp;
            subs r0,r4,#0x8a;cmp r0,#4;blo d_grp;
            subs r0,r4,#0x99;cmp r0,#4;blo d_grp;
            subs r0,r4,#0x9d;cmp r0,#4;bhs d_no;
            d_grp:movs r9,#0;cmp r0,#2;blo d_main;
            movs r9,#1;cmp r0,#2;beq d_fwd;b d_back;
            d_main:cmp r0,#1;beq d_fwd;
            d_back:mvn r5,#0;b d_chk_st;
            d_fwd:movs r5,#1;
            d_chk_st:{n(UI_STATE_FN)}cmp r0,#9;beq d_state9;cmp r0,#0;bne d_no;
            {c('r0',MODE)}ldrb r0,[r0,#0x44];cmp r0,#0;bne d_no;
            {c('r0',FN1_HOLD_ADDR)}ldrh r0,[r0];tst r0,#{FN_HOLD_MASK};beq d_chk_fn2;
            movs r0,#1;{fn('fn_plut_shadow')}cmp r0,#0;bne d_take;
            d_chk_fn2:{c('r0',FN2_HOLD_ADDR)}ldrh r0,[r0];tst r0,#{FN_HOLD_MASK};beq d_no;
            movs r0,#2;{fn('fn_plut_shadow')}cmp r0,#0;beq d_no;
            d_take:{ext(menu,'ensure')}cmp r0,#0;beq d_yes;
            {ext(plut_fns,'plut_get')}cmp r0,#0;beq d_yes;
            ldr r0,[r0];mov r1,r5;{n(next_slot_fn)}mov r6,r0;
            {ext(plut_fns,'plut_select')}
            mov r0,r6;{n(draw_hud_fn)}
            b d_yes;
            d_state9:{c('r0',fn_lut_strip.STRIP_STATE)}ldrb r0,[r0,#1];
            cmp r0,#{fn_lut_strip.STRIP_TYPE};bne d_no;
            {ext(control,'fnkey_get')}mov r7,r0;cmp r7,#0;beq d_yes;
            cmp r9,#1;beq d_s9_str;
            ldr r8,[r7,#{fn_lut_strip.ST_COUNT}];cmp r8,#1;bhi d_s9_move;
            movs r0,#0;movs r1,#0;{n(strip_name_cb)}{n(fn_lut_strip.STRIP_COMMIT_OSD)}
            b d_yes;
            d_s9_move:{ext(plut_fns,'plut_get')}cmp r0,#0;beq d_yes;
            ldr r6,[r0];add r1,r7,#{fn_lut_strip.ST_SLOTS};movs r2,#0;
            d_s9_find:ldrb r3,[r1,r2];cmp r3,r6;beq d_s9_found;
            adds r2,#1;cmp r2,r8;blo d_s9_find;
            ldr r2,[r7,#{fn_lut_strip.ST_LAST_IDX}];cmp r2,r8;it hs;movhs r2,#0;
            d_s9_found:adds r2,r2,r5;cmp r2,#0;bge d_s9_hi;subs r2,r8,#1;b d_s9_pick;
            d_s9_hi:cmp r2,r8;it hs;movhs r2,#0;
            d_s9_pick:ldrb r6,[r1,r2];str r5,[r7,#{fn_lut_strip.ST_LAST_DIR}];
            mov r0,r6;{ext(plut_fns,'plut_select')}
            {n(fn_lut_strip.STRIP_TICK_FN)}{n(fn_lut_strip.STRIP_COMMIT_OSD)}
            b d_yes;
            d_s9_str:{ext(plut_fns,'plut_get')}cmp r0,#0;beq d_yes;
            ldr r1,[r0];cmp r1,#0;beq d_yes;
            ldr r2,[r0,#{fn_lut_strip.PLUT_STRENGTH_OFF}];cmp r2,#{fn_lut_strip.STR_COUNT - 1};it hi;movhi r2,#0;
            adds r2,r2,r5;and r2,r2,#{fn_lut_strip.STR_COUNT - 1};
            str r5,[r7,#{fn_lut_strip.ST_STR_DIR}];
            mov r0,r2;{ext(plut_fns,'plut_set_strength')}
            {n(fn_lut_strip.STRIP_TICK_FN)}{n(fn_lut_strip.STRIP_COMMIT_OSD)}
            d_yes:movs r0,#1;add sp,#4;pop {{r4-r9,pc}};
            d_no:movs r0,#0;add sp,#4;pop {{r4-r9,pc}};'''
        codes['fn_dial_filter'] = f'''push {{r0,r1}};mov r0,r4;{fn('fn_dial_try')}cmp r0,#0;beq df_stock;
            pop {{r0,r1}};movs r0,#0;pop {{r4,pc}};
            df_stock:pop {{r0,r1}};
            cmp r0,#0x11;mov r0,r4;bhs df_bhs;pop.w {{r4,lr}};
            ldr.w pc,={ACTION_FILTER_RESUME | 1};
            df_bhs:ldr.w pc,={ACTION_FILTER_BHS | 1};'''
        codes['fn_dial_map'] = f'''push {{r0,r1,lr}};{fn('fn_dial_try')}cmp r0,#0;beq dm_stock;
            pop {{r0,r1,lr}};movs r0,#0xbb;bx lr;
            dm_stock:pop {{r0,r1,lr}};
            cmp r0,#0x36;beq dm_36;bgt dm_gt36;
            cmp r0,#0x0d;beq dm_0d;bgt dm_gt0d;
            ldr.w pc,={DIAL_MAP_FN + 12 | 1};
            dm_36:ldr.w pc,={0x10306404 | 1};
            dm_gt36:ldr.w pc,={0x10306422 | 1};
            dm_0d:ldr.w pc,={0x10306474 | 1};
            dm_gt0d:ldr.w pc,={0x103063F0 | 1};'''
        # fn_lut_mode(key) -> BIND_MODE for the photo Fn1 / Fn2 key of a shadow Photo LUT button, else 0.
        # Runs in the dial module's task: no file access (no ensure), the module's own settings read.
        codes['fn_lut_mode'] = f'''push {{r4,lr}};
            {c('r1',BUTTONS[0]['key'])}cmp r0,r1;bne lm2;movs r4,#1;b lm_go;
            lm2:{c('r1',BUTTONS[1]['key'])}cmp r0,r1;bne lm_no;movs r4,#2;
            lm_go:{n(BIND_GET)}uxtb r0,r0;cmp r0,#0;bne lm_no;
            {c('r0',MODE)}ldrb r0,[r0,#0x44];cmp r0,#0;bne lm_no;
            {ext(control,'fnkey_get')}cmp r0,#0;beq lm_no;
            ldr r0,[r0,#8];cmp r0,r4;bne lm_no;movs r0,#{BIND_MODE};pop {{r4,pc}};
            lm_no:movs r0,#0;pop {{r4,pc}};'''
        # Binding scan: a binding without a stock mode (or with ours) gets fn_lut_mode of its key.
        codes['fn_bind_scan'] = f'''ldrb.w r0,[sl,#0x38];cbz r0,bs_chk;cmp r0,#{BIND_MODE};bne bs_have;
            bs_chk:push {{r1-r4,r12,lr}};ldr.w r0,[sl,#0x2c];{fn('fn_lut_mode')}strb.w r0,[sl,#0x38];
            pop {{r1-r4,r12,lr}};cmp r0,#0;beq bs_skip;
            bs_have:ldr r2,[r4,#0xc];ldr.w r1,[r7,r8,lsl #2];ldr.w pc,={BIND_SCAN_RESUME | 1};
            bs_skip:ldr.w pc,={BIND_SCAN_SKIP | 1};'''
    else:
        codes['fn_lut_mode'] = 'movs r0,#0;bx lr;'
        codes['fn_bind_scan'] = 'bx lr;'
        codes['fn_dial_try'] = 'movs r0,#0;bx lr;'
        codes['fn_dial_filter'] = 'movs r0,#0;bx lr;'
        codes['fn_dial_map'] = 'movs r0,#0;bx lr;'

    # Screen tables with screen 6 (first row = STOCK_ROWS), searched with 7 rows.
    screen_tables = []
    for k, (table, pointer, site, stock) in enumerate(SCREENS, 1):
        copy = plan.alloc(im.read(table, 6 * 8) + struct.pack('<2I', NEW_SCREEN, STOCK_ROWS))
        screen_tables.append(copy)
        codes[f'fn_screen{k}'] = f'''ldrh r2,[r7,#16];movs r1,#7;{c('r0',copy)}mov r3,r5;
            ldr.w pc,={SCREEN_SEARCH | 1};'''
        plan.edit(pointer, struct.pack('<I', copy), f'Fn{k} list: screens by kind', struct.pack('<I', table))
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], sizes[name]))
    for k, (table, pointer, site, stock) in enumerate(SCREENS, 1):
        plan.edit(site, jump(site, f[f'fn_screen{k}'], len(stock)), f'Fn{k} list: screen search', stock)

    # The new rows: control, events, row info.
    report_rows = []
    for bi, b in enumerate(BUTTONS):
        obj = im.words(0xC1832D24 + b['page'] * 44, 11)
        source = im.rom(obj[10])
        header = im.words(source, 7)
        if header[5] & 0xFFFF != STOCK_ROWS:
            raise ValueError('Unexpected stock Fn list rows')
        controls = bytearray(im.read(header[3], STOCK_ROWS * 28))
        none_row = controls[-28:]
        dispatch = list(im.words(header[4], STOCK_ROWS))
        none_dispatch = dispatch[-1]
        info = bytearray(im.read(b['info'], STOCK_ROWS * INFO_BYTES))
        none_info = info[-INFO_BYTES:]

        for ei, edef in enumerate(extra_defs):
            ident = ids_by_btn[bi][ei]
            row = bytearray(none_row)
            struct.pack_into('<2I', row, 0, edef['row_text'], 0xFFFF)
            struct.pack_into('<I', row, 16, edef['row_flags'])
            struct.pack_into('<2I', row, 20, edef['icon'], ident)
            controls += row
            choose_fn = f[f"{edef['choose_prefix']}{b['button']}"] | 1
            events = []
            for k in range(32):
                quad = list(im.words(none_dispatch + k * 16, 4))
                if quad[1] == b['none'] | 1:
                    quad[1] = choose_fn
                events += quad
                if quad[0] == 0x31E:
                    break
            else:
                raise ValueError('Missing stock event terminator')
            dispatch.append(plan.alloc(struct.pack(f'<{len(events)}I', *events)))
            extra = bytearray(none_info)
            struct.pack_into('<H', extra, 0, ident)
            struct.pack_into('<H', extra, 16, NEW_SCREEN)
            info += extra
            report_rows.append(dict(button=f"Fn{b['button']}", key=edef['key'], page=hex(b['page']),
                                    control_id=hex(ident), choose=hex(choose_fn)))

        plan.edit(source + 12, struct.pack('<2I', plan.alloc(bytes(controls)),
                                           plan.alloc(struct.pack(f'<{len(dispatch)}I', *dispatch))),
                  f"Fn{b['button']} list: extension rows", struct.pack('<2I', header[3], header[4]))
        plan.edit(source + 20, struct.pack('<I', (header[5] & 0xFFFF0000) | total_rows),
                  f"Fn{b['button']} list: row count", struct.pack('<I', header[5]))
        copy = plan.alloc(bytes(info))
        for literal in b['info_literals']:
            plan.edit(literal, struct.pack('<I', copy), f"Fn{b['button']} list: row info", struct.pack('<I', b['info']))
        plan.edit(im.rom(b['info_array']), struct.pack('<I', copy), f"Fn{b['button']} list: row info by kind",
                  struct.pack('<I', b['info']))
        for r in report_rows:
            if r['button'] == f"Fn{b['button']}":
                r['info'] = hex(copy)

    # Up/down steps: give Fn1 and Fn2 separate copies so 1 or 2+ extra rows never collide.
    # Fn2's lookups add +0xFC to its literal, so step_copy2 has 0xFC bytes of padding in front.
    stock_steps = im.read(STEPS, 2 * STOCK_ROWS * 6)
    step_copies = []
    for bi in range(len(BUTTONS)):
        base = bi * STOCK_ROWS * 6
        part = bytearray(stock_steps[base:base + STOCK_ROWS * 6])
        if (struct.unpack_from('<hh', part, 41 * 6 + 2) != (-1, 2) or
                struct.unpack_from('<hh', part, 6 + 2) != (-2, 1)):
            raise ValueError('Unexpected stock Fn up/down steps')
        struct.pack_into('<h', part, 41 * 6 + 4, 1)  # None down -> first extra row
        for ei in range(n_extra):
            down_step = 1 if ei + 1 < n_extra else 2  # last extra row wraps to row 1 (+2)
            part += struct.pack('<Hhh', ids_by_btn[bi][ei], -1, down_step)
        if bi == 0:
            step_copies.append(plan.alloc(bytes(part)))
        else:
            step_copies.append(plan.alloc(bytes(STOCK_ROWS * 6) + bytes(part)))
    for literal, copy in zip(STEP_LITERALS, step_copies):
        plan.edit(literal, struct.pack('<I', copy), 'Fn lists: up/down steps', struct.pack('<I', STEPS))
    for site in ROW_COUNTS:
        plan.edit(site, bytes([total_rows, 0x21]), f'Fn lists: {total_rows} rows in the row searches', bytes.fromhex('2a21'))
    # Overview: the stock name/icon table plus our shadow pseudo codes.
    extra_names = b''.join(struct.pack('<3I', edef['pseudo'], edef['text'], edef['icon']) for edef in extra_defs)
    name_copy = plan.alloc(im.read(NAMES, NAME_ROWS * 12) + extra_names)
    for literal in NAME_LITERALS:
        plan.edit(literal, struct.pack('<I', name_copy), 'Fn overview: function names', struct.pack('<I', NAMES))
    for site, stock in NAME_COUNTS:
        plan.edit(site, bytes([NAME_ROWS + n_extra, stock[1]]), 'Fn overview: name count', stock)
    for name, (site, stock) in (('fn_icon', OVERVIEW_ICON), ('fn_name', OVERVIEW_NAME), ('fn_post', POST)):
        plan.edit(site, jump(site, f[name], len(stock)), f'Fn custom controls: {name}', stock)
    if has_plut or star:
        plan.edit(OVERVIEW_NAME_SET[0], jump(OVERVIEW_NAME_SET[0], f['fn_name_set'], len(OVERVIEW_NAME_SET[1])),
                  'Fn overview: dynamic Photo LUT name', OVERVIEW_NAME_SET[1])
    for b in BUTTONS:
        k = b['button']
        plan.edit(b['tail'], jump(b['tail'], f[f'fn_tail{k}'], len(b['tail_stock'])), f'Fn{k} list: mark the shadow row', b['tail_stock'])
        if zebra or star:
            plan.edit(b['press'], jump(b['press'], f[f'fn_press{k}'], PRESS_BYTES), f'Fn{k} press: highlight display',
                      b['press_stock'])
    if has_plut:
        plan.edit(ACTION_FILTER_HOOK, jump(ACTION_FILTER_HOOK, f['fn_dial_filter'], len(ACTION_FILTER_STOCK)),
                  'Fn+dial: switch Photo LUT in live view (action filter)', ACTION_FILTER_STOCK)
        plan.edit(DIAL_MAP_FN, jump(DIAL_MAP_FN, f['fn_dial_map'], len(DIAL_MAP_STOCK)),
                  'Fn+dial: switch Photo LUT in live view (multi-key dial map)', DIAL_MAP_STOCK)
        if im.read(BIND_SCAN, len(BIND_SCAN_STOCK)) != BIND_SCAN_STOCK:
            raise ValueError('Unexpected stock Fn binding scan')
        plan.edit(BIND_SCAN, jump(BIND_SCAN, f['fn_bind_scan'], len(BIND_SCAN_STOCK)),
                  'Fn+dial: Photo LUT button holds the dials (stock Fn state, no exposure)', BIND_SCAN_STOCK)
    report_rows.sort(key=lambda r: (0 if r['key'] == 'zebra' else 1, r['button']))
    plan.features['fn_zebra'] = dict(
        rows=report_rows, steps=hex(step_copies[0]), steps_fn2=hex(step_copies[1]),
        screens=[hex(x) for x in screen_tables], names=hex(name_copy),
        pseudo_code=hex(PSEUDO), plut_pseudo_code=hex(PLUT_PSEUDO) if has_plut else None,
        text=hex(HIGHLIGHT_TEXT), icon=hex(HIGHLIGHT_ICON),
        handlers=[dict(button=f"Fn{b['button']}", site=hex(b['press']), resume=hex(b['press'] + PRESS_BYTES),
                       photo_key=hex(b['key']), entry=hex(f[f"fn_press{b['button']}"] | 1)) for b in BUTTONS],
        dial_filter=dict(site=hex(ACTION_FILTER), entry=hex(f['fn_dial_filter'] | 1)) if has_plut else None,
        bind_mode=hex(BIND_MODE) if has_plut else None,
        functions={k: hex(v | 1) for k, v in f.items()},
        condition='photo mode, stock function None (0), WL-FNKEY.CFG names this button',
        action=('toggle starlight / ' if star else '') + 'toggle photo zebra (press) / cycle Photo LUT with live preview HUD (Fn hold + dial)',
        stock_setting_written=False, camera_verified=False)
