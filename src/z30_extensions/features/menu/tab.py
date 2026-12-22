# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""The extension menu as an eighth tab of the stock menu tab bar (build option menu_tab).

The tab bar is stock page 1 (object 0xC1832D50); its seven tabs are the seven
controls of that page, described by RAM metadata at 0xC1872230 (scatter). The
page gets an eighth control, an event table whose 0x256 entry opens the
extension root page, 52 px rows so eight tabs fit above the help icon, and an
eighth entry in the tab -> page table. The menu-open path realizes the tab bar
from this metadata on every MENU press, so card builds (loaded ~3 s after
power-on) show the tab from the next press.

The icon is our own (tools/build_tab_icon.py, five 64 x 60 PNGs, one per tab
state): its images are served as new IDs by a hook on the only image-table
reader, and both readers of the stock icon-set table use a copy with a tenth set.

On menu exit the stock code stores the tab bar row as property 0x3D07 and reads
it back without a range check, so the store is hooked: a row >= 7 is saved as
the setup tab (4), and a camera without the extension never reads 7. Card builds
remember the extension tab in RAM instead (LAST_CELL, cleared by a stock-tab exit):
the restore on MENU (0x10428A64) is wrapped, and after it the tab bar is put back
on the extension tab and the root page on its first row (the stock restore gives
an unknown page the row of 0x3D01). A restart forgets it, as the card's RAM does.
The framework gives the root page the top-level layout (no back icon) and drops
the setup-menu row. See docs/menu-framework.md and docs/menu-tab-research.md.
"""
import struct
from importlib.resources import files

from ...assembly import assemble, constant, jump
from .layout import PAGE_INDEX as ROOT_PAGE
from . import images

TAB_META = 0xC1872230           # RAM: flags, geometry, layout, controls, dispatch, rows, extra
TABS = 7
TAB_ROW = 52                    # 8 x 52 = 416 px, above the help icon at 420
CONTROL_ID = 0x14CF             # free control ID next to the stock tab IDs 0x14C3..0x14C9
ICON = 0x1B6                    # control +0 (the firmware draws the icon set of control +20 instead)
ICON_SETS = 0x10734DB4          # 9 x 6 image IDs, one set per tab (index = control +20)
ICON_SET_LITERALS = (0x1045E958,  # tab widget build (0x1045E578)
                     0x1045F2B0)  # tab refresh (0x1045F19C): My menu, and every tab's
                                  # normal image when the right-hand page is not a stock tab page
ICON_SET_COUNT = 9
ICON_SET = ICON_SET_COUNT       # a tenth set, appended
RESOURCES = 0xC1810194          # image resource globals; +0x28 = image table (20-byte entries)
IMAGE_LOOKUP = 0x104ED4E2       # the only reader of the image table
IMAGE_LOOKUP_END = 0x104ED52E
IMAGE_CLAMP = 0x104ED418        # stock ID check, called first
IMAGE_TABLE = 0x10E41BFC
FIRST_IMAGE = 0x15E6            # first ID after the stock images (0..0x15E5)
PNG_SIGNATURE = bytes.fromhex('89504e470d0a1a0a')
STATES = 5                      # focused, disabled, selected, current, normal
STRIP_IMAGE = FIRST_IMAGE + STATES   # the teal strip beside the tab bar
IMAGES = STATES + 1
STRIPS = 0x10734D74             # 8 x (strip, separator) image IDs, indexed by tab bar row
STRIP_LITERAL = 0x1045DAEC      # its only reference (0x1045D79A)
SETUP_TAB = 4
TEMPLATE_TAB = SETUP_TAB        # event table copied from the setup tab
PAGE_TABLE_LITERAL = 0x10428A40  # literal of the tab -> page halfword table (0x1074BFAC)
STORE_SITE = 0x10428984         # ldrh r1,[r0,#0x18]; ldrh r0,[r0,#0x16]; add r1,r0; movw r0,#0x3d07 (call-free)
STORE_STOCK = bytes.fromhex('018bc08a014443f60750')
STORE_RESUME = 0x1042898E       # bl 0x10465990
PROPERTY_SET = 0x10465990
PAGE_GET = 0x104571FE           # (2, page index) -> page object (the framework's getter hook)
TAB_BAR = 1                     # stock page index of the tab bar
RESTORE = 0x1042897A + 0xEA     # 0x10428A64: on MENU, the tab bar and its page from 0x3D07
RESTORE_STOCK = bytes.fromhex('0121 0220 10b5 2ef0c8fb')   # movs r1,#1; movs r0,#2; push {r4,lr}; bl PAGE_GET
RESTORE_RESUME = RESTORE + len(RESTORE_STOCK)


def icon_files():
    """The five tab icon PNGs drawn by tools/build_tab_icon.py, in state order."""
    root = files('z30_extensions.platform')
    return [root.joinpath(f'menu_tab_icon_{n}.png').read_bytes() for n in range(STATES)]


def strip_file():
    return files('z30_extensions.platform').joinpath('menu_tab_strip.png').read_bytes()


def add_icon(plan):
    """Serve the tab icon as images FIRST_IMAGE.. and give it icon set ICON_SET.

    The images go through the shared image hook (images.py), registered first so
    they keep IDs FIRST_IMAGE... The tab widget build
    and the tab refresh both index the icon sets by control +20; both literals
    move to a copy with a tenth set. Slots 4 and 5 are both the normal image
    (refresh uses slot 4 while a stock tab page is shown, slot 5 otherwise).
    Returns the icon set index.
    """
    im = plan.image
    if any(im.words(literal, 1)[0] != ICON_SETS for literal in ICON_SET_LITERALS):
        raise ValueError('Unexpected stock tab icon set literal')
    if images.register(plan, [(data, images.PALETTE) for data in icon_files() + [strip_file()]]) != FIRST_IMAGE:
        raise ValueError('The menu tab icon must be the first registered image')
    # Icon sets: slots are states 0, 1, 2, 3, 4, 4 (as the stock sets).
    ids = [FIRST_IMAGE + n for n in range(STATES)] + [FIRST_IMAGE + STATES - 1]
    new_sets = plan.alloc(im.read(ICON_SETS, ICON_SET_COUNT * 24) + struct.pack('<6I', *ids))
    for literal in ICON_SET_LITERALS:
        plan.edit(literal, struct.pack('<I', new_sets), 'Menu tab: icon sets with the tab icon',
                  struct.pack('<I', ICON_SETS))
    # Strip: row 7 of the stock table is a spare light grey one; ours is teal.
    if im.words(STRIP_LITERAL, 1)[0] != STRIPS:
        raise ValueError('Unexpected stock tab strip literal')
    strips = bytearray(im.read(STRIPS, 8 * 8))
    struct.pack_into('<I', strips, TABS * 8, STRIP_IMAGE)
    new_strips = plan.alloc(bytes(strips))
    plan.edit(STRIP_LITERAL, struct.pack('<I', new_strips), 'Menu tab: strip beside the tab bar',
              struct.pack('<I', STRIPS))
    return ICON_SET, dict(strips=hex(new_strips), strip_image=hex(STRIP_IMAGE), first_image=hex(FIRST_IMAGE),
                          icon_sets=hex(new_sets), icon_set=ICON_SET)


def add(plan, open_function):
    """open_function: the framework's root `open` (menu_ui), used as the key handler."""
    im = plan.image
    flags, geometry, layout, controls, dispatch, rows, extra = im.words(TAB_META, 7)
    if rows != (TABS << 16) | TABS:
        raise ValueError('Unexpected stock tab bar row count')
    if im.read(STORE_SITE, len(STORE_STOCK)) != STORE_STOCK:
        raise ValueError('Unexpected stock last-tab store')
    icon_set, icon_report = add_icon(plan)
    # Controls: the seven stock tabs plus ours (no alternates; +20 picks the icon set).
    stock_controls = im.read(controls, TABS * 28)
    ours = bytearray(stock_controls[SETUP_TAB * 28:(SETUP_TAB + 1) * 28])
    struct.pack_into('<3I', ours, 0, ICON, 0xFFFF, 0xFFFF)
    struct.pack_into('<I', ours, 20, icon_set)
    struct.pack_into('<I', ours, 24, CONTROL_ID)
    new_controls = plan.alloc(stock_controls + bytes(ours))
    # Geometry: eight 64 x 52 boxes; the stock label rectangles are unused (-1).
    count, boxes, labels, values = im.words(geometry, 4)
    if count != TABS:
        raise ValueError('Unexpected stock tab bar geometry')
    rects = [plan.alloc(struct.pack('<32h', *[v for i in range(8) for v in
                                              (0, i * TAB_ROW, 64, (i + 1) * TAB_ROW)]))
             for _ in ('boxes', 'values')]
    label_rects = plan.alloc(struct.pack('<32h', *([-1] * 32)))
    new_geometry = plan.alloc(struct.pack('<4I', 8, rects[0], label_rects, rects[1]))
    # Events: a copy of the setup tab's table; every event that enters the setup
    # page (right 0x256, OK 0x25B, 0x26F, 0x27E; keys from the table at
    # 0x1073B400) enters the extension root instead. The stock navigation cannot
    # enter page 955 (it leaves the focus on the tab bar), so these call the
    # framework's open, as the setup-menu row did, and stay (0x3BB). Touching a
    # tab is handled elsewhere and needs no event here.
    template = im.words(dispatch + TEMPLATE_TAB * 4, 1)[0]
    template_page = struct.unpack('<8H', im.read(im.words(PAGE_TABLE_LITERAL, 1)[0], 16))[TEMPLATE_TAB]
    words = []
    redirected = []
    for n in range(200):
        event, fn, predicate, destination = im.words(template + n * 16, 4)
        if destination == template_page:
            redirected.append(event)
            fn, predicate, destination = open_function | 1, 0, 0x3BB
        words.extend((event, fn, predicate, destination))
        if event == 0x31E:
            break
    else:
        raise ValueError('Missing tab event-map terminator')
    if sorted(redirected) != [0x256, 0x25B, 0x26F, 0x27E]:
        raise ValueError('Unexpected stock setup tab events')
    events = plan.alloc(struct.pack(f'<{len(words)}I', *words))
    new_dispatch = plan.alloc(struct.pack(f'<{TABS}I', *im.words(dispatch, TABS)) + struct.pack('<I', events))
    # Tab -> page table used when the menu opens on the stored tab.
    page_table = im.words(PAGE_TABLE_LITERAL, 1)[0]
    stock_pages = struct.unpack('<8H', im.read(page_table, 16))
    if stock_pages[TABS] != 0:
        raise ValueError('Unexpected stock tab page table')
    new_pages = plan.alloc(struct.pack('<8H', *stock_pages[:TABS], ROOT_PAGE))
    plan.edit(PAGE_TABLE_LITERAL, struct.pack('<I', new_pages), 'Menu tab: page table with the extension tab',
              struct.pack('<I', page_table))
    # The menu-open path realizes the tab bar from this metadata on every MENU
    # press, so a card loaded later (even with the menu open) takes effect on
    # the next press. Tables first, the row count last: a realize between two
    # writes then sees new tables with the old count, never the reverse.
    for address, value in ((TAB_META + 4, new_geometry), (TAB_META + 12, new_controls),
                           (TAB_META + 16, new_dispatch), (TAB_META + 20, (8 << 16) | 8)):
        plan.edit(address, struct.pack('<I', value), 'Menu tab: eight tabs')
    # Never store the extension tab as the last tab: a stock camera would read 7.
    # Card builds note it in LAST_CELL (halfword: 1 = the extension tab) for the restore.
    remember = bool(getattr(plan, 'card', False))
    last = plan.alloc(bytes(4)) if remember else None
    note = (f'{constant("r2", last)}movs r3,#0;cmp r1,#{TABS};it hs;movhs r3,#1;strh r3,[r2];'
            if remember else '')
    stub = plan.alloc(bytes(64))
    plan.put(stub, assemble(f'''
        ldrh r1,[r0,#0x18]; ldrh r0,[r0,#0x16]; add r1,r0;
        {note}cmp r1,#{TABS}; blo store; movs r1,#{SETUP_TAB};
        store: movw r0,#0x3d07;
        ldr.w pc,={STORE_RESUME | 1};
    ''', stub, 64))
    plan.edit(STORE_SITE, jump(STORE_SITE, stub, len(STORE_STOCK)), 'Menu tab: last-tab store clamp',
              expected=STORE_STOCK)
    restore = None
    if remember:
        if im.read(RESTORE, len(RESTORE_STOCK)) != RESTORE_STOCK:
            raise ValueError('Unexpected stock last-tab restore')
        # after: the stock restore returned (it read 4); back on the extension tab when noted.
        after = plan.alloc(bytes(96))
        plan.put(after, assemble(f'''
            {constant("r4", last)}ldrh r0,[r4];cmp r0,#0;beq done;
            movs r0,#2;movs r1,#{TAB_BAR};{constant("r12", PAGE_GET | 1)}blx r12;cmp r0,#0;beq done;
            movs r1,#0;strh r1,[r0,#24];movs r1,#{TABS};strh r1,[r0,#22];
            movs r0,#2;{constant("r1", ROOT_PAGE)}{constant("r12", PAGE_GET | 1)}blx r12;cmp r0,#0;beq done;
            movs r1,#0;strh r1,[r0,#24];strh r1,[r0,#22];
            done:pop {{r4,pc}};
        ''', after, 96))
        # The wrapper: the stock restore runs with `after` as its return address.
        restore = plan.alloc(bytes(48))
        plan.put(restore, assemble(f'''
            push {{r4,lr}};{constant("r3", after | 1)}mov lr,r3;
            movs r1,#1;movs r0,#2;push {{r4,lr}};{constant("r12", PAGE_GET | 1)}blx r12;
            {constant("r12", RESTORE_RESUME | 1)}bx r12;
        ''', restore, 48))
        plan.edit(RESTORE, jump(RESTORE, restore, len(RESTORE_STOCK)), 'Menu tab: reopen on the extension tab',
                  expected=RESTORE_STOCK)
    plan.features['menu_tab'] = dict(
        tab_index=TABS, root_events=[hex(e) for e in redirected], root_page=ROOT_PAGE, control_id=hex(CONTROL_ID), icon=hex(ICON),
        row_height=TAB_ROW, controls=hex(new_controls), geometry=hex(new_geometry),
        dispatch=hex(new_dispatch), events=hex(events), page_table=hex(new_pages), store_clamp=hex(stub),
        last_tab_cell=hex(last) if remember else None, restore_wrapper=hex(restore) if remember else None,
        last_tab_property='0x3d07', **icon_report)
