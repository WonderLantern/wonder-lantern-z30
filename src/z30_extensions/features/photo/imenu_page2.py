# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Experimental: a second page of 12 cells for the photo i menu.

Research: docs/quick-access-research.md ("i 菜单多一行" / "两页 i 菜单").

The stock photo i menu and its f1 customization grid show 12 cells, each read from
the stock settings 0x1135..0x1140 (an item code per cell). A page flag in the menu
framework's state block selects which 12 codes those reads return: page 1 is the
stock settings, page 2 is 12 item codes kept in WL-IMENU.CFG. Nothing new is ever
written to a stock setting, so without the card the i menu is exactly stock.

  - Reads: four `bl GET` sites (the i-menu cell builder 0x1042C740, and the f1
    grid's icons, title and item-list mark) call imenu_get instead, which returns
    the page-2 code for a slot key while page 2 is shown.
  - Flipping, i menu: up on the top row / down on the bottom row (where the stock
    6x2 navigation does not move) switches the page, keeps the column, stores the
    new cell as the stock remembered cursor (0x3D0A) and rebuilds the grid with the
    stock call the i menu itself uses after a setting page (0x103DE6BE).
  - Flipping, f1: the same keys on the f1 grid switch the page, redraw the 12 icons
    (0x103D301C) and move the cursor with the stock grid mover (0x103D2E5A).
  - Choosing in the f1 item list (page 0x14D) on page 2: each row runs its stock
    callback (which stores the item in the stock slot), the stock slot gets its old
    value back, and the item goes to page 2 and WL-IMENU.CFG.

The page flag lives in RAM only: the camera starts on page 1. Touch paging and the
portrait 4x3 layout (which wraps and so never flips) are not done; see the research notes.

Since 2026-12-05:
  - Our items can go on page 1 too: a cell's extension item (WIM1) is shown instead of the
    stock item of that cell; the stock setting keeps its item, so without the card page 1 is
    stock. Choosing a stock item in f1 drops the extension item.
  - Our cells are always available (AVAIL): the stock carriers they borrow are restricted in
    AUTO, scene and effect modes, which greyed our cells there.
  - Card builds with the overlay hook: a "1/2" / "2/2" badge right of the i-menu title, and a
    LUT picker (OK on the LUT cell; left / right and the dials choose; OK, up, down close).
"""
import struct
from importlib.resources import files

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu import images
from ..menu.slots import BLOCKS
from ..menu.text import TextResources

GET, SET = 0x10465984, 0x10465990
FIRST_KEY, SLOTS = 0x1135, 12            # CustomizeImenuStill_* : cell i -> key 0x1135 + i
CURSOR_KEY = 0x3D0A                     # stock remembered photo i-menu cell
# i menu (view kind 3)
IMENU = 0xC1829070                      # +1: sub-state; 0 the photo grid, 0x30 the movie grid
NAV_STATE = 0xC182D8C4                  # 0 while the grid (not a setting page) navigates
NAV_BLOCK = 0xC201D198                  # +0 cell count
CURRENT = 0x1042B52A                    # current cell
GRID_SUBSTATE = 0x103E44BC              # 0 photo / 0x30 movie
REBUILD = 0x103DE6BE                    # (sub-state) rebuild the i-menu screen
UP = (0x103DF600, bytes.fromhex('184810b500244078'))     # ldr r0,=IMENU; push {r4,lr}; movs r4,#0; ldrb r0,[r0,#1]
DOWN = (0x103DF620, bytes.fromhex('10b54bf082ff0f49'))   # push {r4,lr}; bl CURRENT; ldr r1,=IMENU
# Cell builder: ldr r0,[r4,#8]; ldr.w r0,[r0,r5,lsl #2]; bl GET
BUILD = (0x1042C76E, bytes.fromhex('a06850f8250039f006f9'))
# f1 grid (page 0x14C) and its item list (0x14D)
F1_CELL = 0xC182E854                    # halfword: the focused f1 cell
F1_MOVE = 0x103D2E5A                    # (cell pointer, delta, wrap)
F1_ICONS = 0x103D301C                   # (page object) redraw the 12 cell icons
ACTIVE_PAGE = 0x1046109A
LOOKUP = 0x103D2CDA                     # item code -> name / icon row
F1_READS = {                            # ldrh r0,[rX,#4]; bl GET; bl LOOKUP
    'imenu_f1_icons': (0x103D303E, bytes.fromhex('a88892f0a0fcfff749fe')),
    'imenu_f1_title': (0x103D2E0E, bytes.fromhex('808892f0b8fdfff761ff')),
    'imenu_f1_mark': (0x103D30A6, bytes.fromhex('808892f06cfcfff715fe')),
}
PAGES, F1_PAGE = 0xC1832D24, 0x14C
F1_UP = (0x103D84D0, bytes.fromhex('0022fb48911ffaf7c0bc'))     # movs r2,#0; ldr r0,=F1_CELL; subs r1,r2,#6; b.w F1_MOVE
F1_DOWN = (0x103D84DA, bytes.fromhex('0022f8480621faf7bbbc'))   # movs r2,#0; ldr r0,=F1_CELL; movs r1,#6; b.w F1_MOVE
LIST_PAGE, LIST_ROWS = 0x14D, 35
DEFAULTS_TABLE = 0x1074C52C             # f1 cells: 12 x (ids, key, stock default item)
# The f1 item list rows: (stock callback, item code it stores).
LIST = ((0x103D84F8, 0x07), (0x103D8524, 0x15), (0x103D8550, 0x16), (0x103D85D4, 0x0B), (0x103D8600, 0x18),
        (0x103D862C, 0x24), (0x103D8658, 0x1F), (0x103D8684, 0x06), (0x103D86B0, 0x00), (0x103D86DC, 0x19),
        (0x103D8708, 0x13), (0x103D8734, 0x1B), (0x103D8760, 0x0E), (0x103D878C, 0x0D), (0x103D87E4, 0x0F),
        (0x103D8810, 0x01), (0x103D883C, 0x23), (0x103D8868, 0x03), (0x103D8894, 0x1D), (0x103D88CC, 0x11),
        (0x103D88F6, 0x28), (0x103D8920, 0x29), (0x103D894A, 0x2A), (0x103D8974, 0x21), (0x103D899E, 0x20),
        (0x103D89C8, 0x08), (0x103D89F2, 0x0C), (0x103D8A1C, 0x09), (0x103D8A46, 0x1A), (0x103D8A70, 0x22),
        (0x103D8A9A, 0x1E), (0x103D8AC4, 0x05), (0x103D8AEE, 0x04), (0x103D8B18, 0x26), (0x103DD132, 0x31))

# Extension items, only on page 2 (pseudo item codes the stock firmware never sees). Until
# the live i menu draws them (step 2), its cell shows the placeholder stock item.
EXTENSIONS = (
    dict(key='aspect', code=0x50, label='Photo aspect', slot=BLOCKS['imenu'][0], placeholder=0x0C),
    dict(key='grain', code=0x51, label='Film grain', translations=('胶片颗粒', '膠片顆粒'),
         slot=BLOCKS['imenu2'][0], placeholder=0x21),
    dict(key='plut', code=0x52, label='Photo LUT', slot=BLOCKS['imenu3'][0], placeholder=0x09),
    dict(key='stamp', code=0x53, label='Date stamp', slot=BLOCKS['imenu4'][0], placeholder=0x1A),
    dict(key='soft', code=0x54, label='Soft focus', slot=BLOCKS['soft_root'][0], placeholder=0x06),
    dict(key='skin', code=0x55, label='Skin softening', slot=BLOCKS['skin_root'][0], placeholder=0x13),
)
FIRST_EXTENSION = 0x50
NO_ROW = 0x2548                         # lookup "no list row" (movie half)
LIST_ROW_TEMPLATE = 34                  # stock row whose control and events the new rows copy
TITLE_CONTROL = 0x81A                   # f1 grid: the item name above the cells
FIND_CONTROL = 0x10454210               # (control id, registry)
WIDGET_SET = 0x104546C2                 # (widget, id, kind)
WIDGET_SET_KEEP = 0x104546C6            # (widget, id) with the widget's kind
LANGUAGE_KEY, SIMPLIFIED, TRADITIONAL = 0x1400, 26, 27
GRID_INIT, LIST_INIT = 0x103D2F98, 0x103D305A
# OK in the i menu (state 0 action 0x1B): push.w {r1-r9,lr}; bl CURRENT; mov r5,r0
OK = (0x103DF6B4, bytes.fromhex('2de9fe434bf037ff0546'))
# Stock i-menu sub-pages: item -> sub-state -> panel kind; each kind has a descriptor
# {kind, key, key, options -> (option table, count, kind, key), 0, handler} through a RAM
# pointer table. The date-stamp item borrows the sub-page of a stock OFF / ON item (generic
# handler 0x1042D712): while page 2 shows the date stamp (and OK is pressed on it) its
# descriptor is a copy bound to VKEY_STAMP, a key the stock settings never have; the
# setting read / write entries answer that key from the date stamp state.
# The carrier is "apply settings to live view", item 0x1A: OFF / ON like the date stamp, and
# in neither default page (long exposure NR, used for the first camera test, is on page 2's).
SUB_DESCRIPTORS = 0xC186FCD8            # kind -> descriptor (scatter RAM)
DESCRIPTOR_WORDS = 8                    # 32 bytes; +0x18 and +0x1C are callbacks (0x1042E28C, 0x1042C56E)
STAMP_CARRIER = 0x1A                    # item: apply settings to live view
STAMP_KIND = 0x36                       # its sub-page
STAMP_KIND_KEY = 0x1128                 # its stock setting (ApplySettingsToLiveView)
VKEY_STAMP = 0xFE01                     # group 0xFE: no stock property
SETTING_GET = (0x10219F32, bytes.fromhex('10b50446fff7e5ff0028'))   # push {r4,lr}; mov r4,r0; bl 0x10219F04; cmp r0,#0
SETTING_GET_CHECK = 0x10219F04
# What the photo grid shows for the carrier item (item index 0x24), all in scatter RAM: the title
# table entry (index, text kind, text) the i-menu title widget picks by the focused item,
# and the cell's (setting value -> image) table. Lent to the date stamp with the descriptor.
TITLE_TABLE, TITLE_ROWS = 0xC1841E98, 38      # 20-byte entries
STAMP_ITEM_INDEX = 0x24
CELL_IMAGES = 0x112F972C                      # item index -> (value -> image table, count), 38 rows
STOCK_TITLE_KIND = 1
PHOTO_KEYS = 0x1074B60C                       # the photo i-menu key table (descriptor +8)
GENERIC_HANDLER = 0x1042D713                  # the stock option-list sub-page handler
SCATTER_RAM, SCATTER_BYTES = 0xC1800000, 0xF8258
# Our items that borrow a stock item: carrier item code, its sub-page kind, stock setting and
# item index (title entry, cell images), our virtual key and our images (value k -> image k).
# The grid cell gets our (value -> image) table in the draw loop (DRAW); every other widget
# that shows the carrier's value (the dial overlay, the sub-page, the HDMI copies) points at
# a copy of the carrier's table in scatter RAM, and is repointed to ours while lent.
BORROWS = dict(
    stamp=dict(carrier=0x1A, kind=0x36, setting=0x1128, index=0x24, vkey=0xFE01,   # apply settings to live view
               images=('off', 'on'), strip=0xC1871D20, sub_page=True),  # its dial strip: builder 0x103E2D40
    aspect=dict(carrier=0x0C, kind=0x34, setting=0x1125, index=0x22, vkey=0xFE02,  # exposure delay mode
                images=tuple(str(k) for k in range(7))),
    grain=dict(carrier=0x21, kind=0x2E, setting=0x57B, index=0x1D, vkey=0xFE03,   # silent photography
               images=('0', '1', '2')),
    plut=dict(carrier=0x09, kind=0x35, setting=0x1126, index=0x23, vkey=0xFE04,   # electronic front-curtain shutter
              images=tuple(str(k) for k in range(17))),
    soft=dict(carrier=0x06, kind=0x16, setting=0x527, index=0x0B, vkey=0xFE05,   # long exposure NR (excluded from P2)
              images=('0', '1', '2', '3', '4', '5', '6')),
    skin=dict(carrier=0x13, kind=0x1A, setting=0x52A, index=0x0E, vkey=0xFE06,   # active D-Lighting / unused carrier (excluded from P2)
              images=('0', '1', '2', '3')),
)
# Native State-2 horizontal dial-strip builders (0x112FE32C + kind * 4, like Z5 imenu_ext_strip_open).
STRIP_BUILDERS = 0x112FE32C
STRIP_ENTER = 0x103DD60A                      # (2) enter State 2 dial strip
STRIP_OBJ = 0xC201A288
STRIP_BIND = 0x1042E196
STRIP_CUR_IDX = 0x1042E1C6
STRIP_SET_TYPE = 0x103DFEAC                   # (4) single-row horizontal icon strip
STRIP_SET_CBS = 0x103E4886                    # (cb0, 0, 0, 0, 0)
STRIP_GENERIC_CB = 0x103E48AB
STRIP_SET_ITEMS = 0x103DFF2E                  # (cnt, u16_ids, 0, 0)
STRIP_REFRESH = 0x104C1002                    # (STRIP_OBJ)
STRIP_ORIENT = 0x104C194A                     # () -> 2 when portrait
STRIP_SET_TITLE = 0x103E00DC                  # (u32_title_ids)
STRIP_CONSUME = 0x103DFF9E                    # (action: 0 = show, 0x45..0x48 = dial step)
STRIP_ITEMS = ('aspect', 'grain', 'soft', 'skin')
STRIP_BYTES = 256
# Writable .text entries of the 4 carriers' State-2 dial-strip builders: (addr, expected_8B, replay_asm)
STRIP_HOOKS = dict(
    aspect=(0x103E2C5C, bytes.fromhex('38b5a6490546a048'),
            f'push {{r3,r4,r5,lr}};{c("r1", 0xC1829070)}mov r5,r0;{c("r0", 0xC201A288)}ldr.w pc,={0x103E2C65};'),
    grain=(0x103E290E, bytes.fromhex('f8b540f2775607463046'),
           f'push {{r3-r7,lr}};movw r6,#0x577;mov r7,r0;mov r0,r6;ldr.w pc,={0x103E2919};'),
    soft=(0x103E046A, bytes.fromhex('7cb5bc490546bc480024'),
          f'push {{r2-r6,lr}};{c("r1", 0xC18290F0)}mov r5,r0;{c("r0", 0xC201A288)}movs r4,#0;ldr.w pc,={0x103E0475};'),
    skin=(0x103E081E, bytes.fromhex('f8b5064641f2131085f0adf8'),
          f'push {{r3-r7,lr}};mov r6,r0;movw r0,#0x1113;{n(0x10465984)}ldr.w pc,={0x103E082B};'),
)
# Items changed in place by OK / dials (plut keeps its live-view picker + dial step).
STEPPED = ('plut',)
GRAIN_STYLES = 3                              # host/film_grain.py STYLES: OFF, FUJI400, HP5
SOFT_MODES = 7                                # 0 OFF, 1..3 White L/M/S, 4..6 Black L/M/S
SKIN_LEVELS = 4                               # 0 OFF, 1 Low, 2 Mid, 3 Strong
from ...host.photo_lut import SLOTS as _PLUT_SLOTS
LUT_SLOTS = len(_PLUT_SLOTS)                  # host/photo_lut.py SLOTS: OFF, LUT 01..16
# The live view re-derives its pipeline tables when the picture settings change: the frame
# loop calls LV_REFRESH(0, LV_SETTINGS) (0x1009DF38), which pushes them through the MIPU
# writer that photo_lut's preview hooks (0x100C93B6). It locks, and does nothing while the
# live view is not running. A LUT changed from the i menu asks for the same refresh and then
# the commit the loop does after it (0x1009DFBA).
from .photo_lut import (ENTRY_NEXT, ENTRY_PICKER, ENTRY_PICKER_ON,   # noqa: E402  (latch: MIPU 0x1011C15A)
                         LV_REFRESH, LV_SETTINGS, LV_COMMIT)
# The LUT picker (photo_lut core, drawn by the overlay hook of card builds): OK on the LUT cell
# opens it, left / right and the dials choose the previous / next LUT on the card (live preview),
# OK, up or down close it. Without the overlay hook OK steps the LUT as before.
# Left / right in the i menu (state 0 actions 3 / 2): ldr r0,=IMENU; push {r4,lr}; movs r4,#0; ldrb r0,[r0,#1]
LEFT = (0x103DF4C8, bytes.fromhex('664810b500244078'))
# ldr r0,=IMENU; push {r4,lr}; ldrb r0,[r0,#1]; cmp r0,#0x2a; beq 0x103DF5FA
RIGHT = (0x103DF5E2, bytes.fromhex('204810b540782a2806d0'))
RIGHT_SPECIAL = 0x103DF5FA
# Cell availability (0x1042C6A8(cell), after every cell build): looks up the cell's stock item in
# the restriction table (0x1051A19A(0x112FCB34, 0x2F, item)) and stores 0x104BACBC's verdict
# as the cell's "unavailable" word (panel +0x198 + 8 * cell). The cursor skips such cells and
# OK / the dials refuse them. Our items borrow a stock carrier (electronic front-curtain shutter,
# exposure delay mode ...), which the camera restricts in AUTO, scene and effect modes, so our
# cells went grey there. Ours are always available: push {r3-r7,lr}; mov r5,r0; ldr r0,=0xC201D644; adds r0,#0x70
AVAIL = (0x1042C6A8, bytes.fromhex('f8b5054641487030'))
PANEL = 0xC201D440                            # +0 panel kind (0 / 1 photo, 2 movie), +0x198 + 8 * cell: unavailable
PANEL_CELLS = 0xC201D644                      # literal of the availability routine
UNAVAILABLE = 0x198
LV_REFRESH_CALL = (0x1009DF34, 0x1009DF38)    # ldr r1,=LV_SETTINGS; movs r0,#0; bl LV_REFRESH
ASPECT_PROFILES = 7                           # aspect/ui.py NAMES; OK and the dials on the cell step through them
# The i-menu dial actions on the photo grid (0x45-0x48): push {r4,lr}; movs r4,#0; bl 0x1042E068
# (and cbz r0 where the 10-byte window needs it). 0x45 / 0x48 step back, 0x46 / 0x47 forward,
# as in the stock option-list handler.
DIALS = ((0x103DF7EE, bytes.fromhex('10b500244ef039fc28b1'), -1), (0x103DF808, bytes.fromhex('10b500244ef02cfc'), 1),
         (0x103DF822, bytes.fromhex('10b500244ef01ffc28b1'), 1), (0x103DF83C, bytes.fromhex('10b500244ef012fc'), -1))
DIAL_ALLOWED = 0x1042E068
VKEY_ASPECT = 0xFE02
# Grid draw loop, after picking the cell's image table: ldr.w r1,[fp,#0x6c]; mov r7,fp; ldr.w r0,[fp,#4]
DRAW = (0x104383D6, bytes.fromhex('dbf86c105f46dbf80400'))
SETTING_SET = (0x1021A0C6, bytes.fromhex('2de9f0410027054680b2'))   # push.w {r4-r8,lr}; movs r7,#0; mov r5,r0; uxth r0,r0


def built_items(**present):
    """The extension items of the features in this build, in EXTENSIONS order."""
    return [item for item in EXTENSIONS if present.get(item['key'])]


def icon_file(key):
    return files('z30_extensions.platform').joinpath(f'imenu_icon_{key}.png').read_bytes()


def badge_pixels(image, page):
    """BADGE_W x BADGE_H RGBA8888 (0xAABBGGRR) "1/2" / "2/2": page 1 white on dark grey, page 2
    black on Nikon yellow, a 1-pixel light edge. Every pixel opaque, so drawing it again and
    again (once per stock image draw) gives the same picture."""
    from .photo_lut_hud import CHAR_COUNT, FIRST_CHAR, GLYPH_BYTES, GLYPH_H, GLYPH_STEP, GLYPH_W, build_font_bitmap
    font = build_font_bitmap(image)
    background, foreground = (0xFF282828, 0xFFFFFFFF) if page == 1 else (0xFF00D2FF, 0xFF101010)
    edge = 0xFFD0D0D0
    pixels = [background] * (BADGE_W * BADGE_H)
    for x in range(BADGE_W):
        pixels[x] = pixels[(BADGE_H - 1) * BADGE_W + x] = edge
    for y in range(BADGE_H):
        pixels[y * BADGE_W] = pixels[y * BADGE_W + BADGE_W - 1] = edge
    text = f'{page}/2'
    left = (BADGE_W - (len(text) - 1) * GLYPH_STEP - GLYPH_W) // 2
    top = (BADGE_H - GLYPH_H) // 2
    for k, char in enumerate(text):
        index = ord(char) - FIRST_CHAR
        if not 0 <= index < CHAR_COUNT:
            continue
        glyph = font[index * GLYPH_BYTES:(index + 1) * GLYPH_BYTES]
        for y in range(GLYPH_H):
            bits = glyph[y * 2] | glyph[y * 2 + 1] << 8
            for x in range(GLYPH_W):
                if bits & 0x8000 >> x:
                    pixels[(top + y) * BADGE_W + left + k * GLYPH_STEP + x] = foreground
    return struct.pack(f'<{len(pixels)}I', *pixels)


MAGIC = 0x324D4957                      # WIM2: the 12 page-2 item codes
MAGIC1 = 0x314D4957                     # WIM1: page 1, the 12 cells' extension items (0: the stock item)
RECORD = 20                             # magic, 12 codes, ~(xor of the four words)
# In the state block. LENT: bit per borrow. OVERRIDES: page 1, one byte per cell, an extension
# item shown instead of the stock item of that cell (0: none); the stock setting keeps its item,
# so without the card page 1 is stock. BADGE: the page badge is on the screen.
PAGE, CODES, TITLE_KIND, STAMP_LAST, LENT, OVERRIDES, BADGE = 0, 4, 16, 20, 24, 28, 40
STATE_BYTES = 44
SUCCESS = 0x04370080
STATE_SIZES = dict(imenu_state=64, imenu_save=320, imenu_save1=320, imenu_restore=640)
SIZES = dict(imenu_get=128, imenu_build=80, imenu_lookup=64, imenu_labels=512,
             imenu_choose_ext=128, imenu_ok=896, imenu_ok_stock=32, imenu_setting_get=640, imenu_setting_set=1024, imenu_lend=2048, imenu_draw=448, imenu_repoint=64, imenu_cell_step=1024, imenu_dial0=96, imenu_dial1=96, imenu_dial2=96, imenu_dial3=96, imenu_f1_icons=64, imenu_f1_title=256, imenu_f1_mark=64,
             imenu_up_stock=32, imenu_down_stock=32, imenu_up=384, imenu_down=384,
             imenu_f1_up=160, imenu_f1_down=160, imenu_choose=320,
             imenu_avail=128, imenu_avail_stock=32, imenu_left=320, imenu_right=320,
             imenu_left_stock=32, imenu_right_stock=48, imenu_badge=384, imenu_strip_title=128)
# The page badge (card builds with the overlay hook): "1/2" / "2/2" right of the i-menu title
# (title clear 88..632 x 228..272), drawn after the stock images while the photo grid shows.
BADGE_X, BADGE_Y, BADGE_W, BADGE_H = 644, 234, 64, 32
VIEW_KIND, TARGET, OSD_TARGET, MENU_VIEW = 0xC18292AC, 0xC1808758, 2, 3
THUNK = 24
CODE_LIMIT = 96                         # item codes the page-2 bitmap covers (stock < 0x40, ours 0x50..)


def allowed_codes():
    return sorted({code for _, code in LIST})


def stock_defaults(im):
    return [im.words(DEFAULTS_TABLE + i * 12 + 8, 1)[0] for i in range(SLOTS)]


def page2_defaults(im):
    """The first 12 list items (list order) not on stock page 1 and not borrowed as extension carriers."""
    taken = set(stock_defaults(im)) | {b['carrier'] for b in BORROWS.values()}
    return [code for _, code in LIST if code not in taken][:SLOTS]


def check_stock(im):
    for site, stock in (UP, DOWN, OK, BUILD, DRAW, F1_UP, F1_DOWN, SETTING_GET, SETTING_SET, LEFT, RIGHT, AVAIL,
                        *F1_READS.values(), *((site, stock) for site, stock, _ in DIALS)):
        if im.read(site, len(stock)) != stock:
            raise ValueError(f'Unexpected stock i-menu code at {site:#x}')
    if (im.words(0x103DF664, 1)[0] != IMENU      # the literal of LEFT and RIGHT (and UP)
            or im.words((AVAIL[0] + 8 & ~3) + 0x104, 1)[0] != PANEL_CELLS):
        raise ValueError('Unexpected i-menu key or availability literal')
    literal = (LV_REFRESH_CALL[0] + 4 & ~3) + 0x318
    if (im.words(literal, 1)[0] != LV_SETTINGS or im.read(LV_REFRESH_CALL[1], 4) != bytes.fromhex('0cf094fb')
            or im.read(0x1009DFB8, 6) != bytes.fromhex('00200cf088fb')):     # movs r0,#0; bl LV_COMMIT
        raise ValueError('Unexpected live-view refresh call')
    if im.words(0x103DF664, 1)[0] != IMENU or im.words(0x103D88C0, 1)[0] != F1_CELL:
        raise ValueError('Unexpected i-menu or f1 grid literal')
    for i in range(SLOTS):
        if im.words(DEFAULTS_TABLE + i * 12 + 4, 1)[0] != FIRST_KEY + i:
            raise ValueError('Unexpected f1 cell keys')
    if max(allowed_codes()) > 63 or len(page2_defaults(im)) != SLOTS:
        raise ValueError('Unexpected i-menu item codes')
    for callback, code in LIST:
        body = im.read(callback, 48)
        if not any(body[k:k + 2] == bytes([code, 0x21]) for k in range(0, 46, 2)):   # movs r1,#code
            raise ValueError(f'Unexpected f1 list callback {callback:#x}')


def control_ids(plan, count):
    """Control IDs no stock page, extension page or other owned row uses."""
    im = plan.image
    used = set()
    for index in range(955):
        page = im.words(PAGES + index * 44, 11)
        if not any(page):
            continue
        meta = im.words(page[10], 7)
        for row in range(meta[5] & 65535):
            used.add(struct.unpack('<H', im.read(meta[3] + row * 28 + 24, 2))[0])
    framework = plan.features['menu_framework']
    used.update(i for ids in framework['control_identifiers'].values() for i in ids)
    used.update(r['control_id'] for m in framework['native_rows'].values() for r in m['rows'])
    used.update(int(r['control_id'], 16) for r in plan.features.get('fn_zebra', {}).get('rows', ()))
    ids = [i for i in range(0x2DF0, 0x2D00, -1) if i not in used][:count]
    if len(ids) != count:
        raise ValueError('No free control IDs for the i-menu item rows')
    return ids


def bitmap(codes):
    value = 0
    for code in codes:
        value |= 1 << code
    if value >> CODE_LIMIT:
        raise ValueError('Item code beyond the bitmap')
    return struct.pack('<3I', value & 0xFFFFFFFF, value >> 32 & 0xFFFFFFFF, value >> 64)


def prepare_state(plan, f, offset, items=()):
    """Framework hook: a state-only block (page flag and the page-2 codes) and WL-IMENU.CFG.

    Called while the framework lays out its state block; returns the block's offset,
    the new allocation size and the restore function the framework's ensure calls.
    """
    im = plan.image
    check_stock(im)
    s = {name: plan.alloc(bytes(size)) for name, size in STATE_SIZES.items()}
    path = plan.alloc(b'A:\\WL-IMENU.CFG\0')
    defaults = plan.alloc(bytes(page2_defaults(im)))
    allowed = plan.alloc(bitmap(allowed_codes() + [item['code'] for item in items]))
    allowed1 = plan.alloc(bitmap([item['code'] for item in items]))
    init_file = f'''mov r0,sp;movs r1,#48;{n(0x10199c40)}
        mvn r0,#0;str r0,[sp,#8];mov r0,sp;{c('r1',path)}{n(0x1033829e)}'''
    codes = {}
    # imenu_state: the block, or 0 before the framework state exists. Never allocates.
    codes['imenu_state'] = f'''push {{r4,lr}};{n(f['get'])}cmp r0,#0;beq done;
        {c('r1',offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    for name, magic, field in (('imenu_save', MAGIC, CODES), ('imenu_save1', MAGIC1, OVERRIDES)):
        codes[name] = f'''push {{r4,lr}};sub sp,#24;{n(s['imenu_state'])}mov r4,r0;cmp r4,#0;beq fail;
            ldr r0,[r4,#{field}];str r0,[sp];ldr r0,[r4,#{field + 4}];str r0,[sp,#4];
            ldr r0,[r4,#{field + 8}];str r0,[sp,#8];movs r0,#0;str r0,[sp,#12];
            {c('r0',magic)}mov r1,sp;{n(f['cfg_write'])}b done;
            fail:movs r0,#0;done:add sp,#24;pop {{r4,pc}};'''
    # Page 2 (WIM2, or the legacy WL-IMENU.CFG), then page 1's extension items (WIM1): each byte 0
    # or an extension item of this build, else page 1 has none.
    codes['imenu_restore'] = f'''push {{r4-r6,lr}};sub sp,#80;{n(s['imenu_state'])}mov r4,r0;cmp r4,#0;beq out;
        movs r0,#0;str r0,[r4,#{OVERRIDES}];str r0,[r4,#{OVERRIDES + 4}];str r0,[r4,#{OVERRIDES + 8}];
        movs r0,#0;str r0,[r4,#{PAGE}];{c('r1',defaults)}ldm r1,{{r0,r2,r3}};
        str r0,[r4,#{CODES}];str r2,[r4,#{CODES + 4}];str r3,[r4,#{CODES + 8}];
        {c('r0',MAGIC)}add r1,sp,#52;{n(f['cfg_read'])}cmp r0,#1;beq validate;
        {init_file}
        mov r0,sp;movs r1,#0;movs r2,#0;{n(0x103382a2)}{c('r1',SUCCESS)}cmp r0,r1;bne unopened;
        movs r0,#0;str r0,[sp,#40];mov r0,sp;add r1,sp,#48;movs r2,#{RECORD + 1};add r3,sp,#40;{n(0x10338414)}mov r5,r0;
        mov r0,sp;{n(0x1033832e)}{c('r1',SUCCESS)}cmp r0,r1;bne done;cmp r5,r1;bne done;
        ldr r0,[sp,#40];cmp r0,#{RECORD};bne done;
        ldr r0,[sp,#48];{c('r1',MAGIC)}cmp r0,r1;bne done;
        ldr r1,[sp,#52];eor r0,r0,r1;ldr r1,[sp,#56];eor r0,r0,r1;ldr r1,[sp,#60];eor r0,r0,r1;mvn r0,r0;
        ldr r1,[sp,#64];cmp r0,r1;bne done;
        validate:movs r5,#0;{c('r6',allowed)}
        check:add r0,sp,#52;ldrb r0,[r0,r5];cmp r0,#{CODE_LIMIT - 1};bhi done;
        lsrs r1,r0,#5;ldr r1,[r6,r1,lsl #2];and r0,r0,#31;lsrs r1,r1,r0;lsls r1,r1,#31;beq done;
        adds r5,#1;cmp r5,#{SLOTS};bne check;
        ldr r0,[sp,#52];str r0,[r4,#{CODES}];ldr r0,[sp,#56];str r0,[r4,#{CODES + 4}];ldr r0,[sp,#60];str r0,[r4,#{CODES + 8}];
        b done;
        unopened:ldr r0,[sp,#8];cmp r0,#0;blt done;{n(0x102c89ee)}
        done:{c('r0',MAGIC1)}add r1,sp,#52;{n(f['cfg_read'])}cmp r0,#1;bne out;
        movs r5,#0;{c('r6',allowed1)}
        check1:add r0,sp,#52;ldrb r0,[r0,r5];cmp r0,#0;beq next1;cmp r0,#{CODE_LIMIT - 1};bhi out;
        lsrs r1,r0,#5;ldr r1,[r6,r1,lsl #2];and r0,r0,#31;lsrs r1,r1,r0;lsls r1,r1,#31;beq out;
        next1:adds r5,#1;cmp r5,#{SLOTS};bne check1;
        ldr r0,[sp,#52];str r0,[r4,#{OVERRIDES}];ldr r0,[sp,#56];str r0,[r4,#{OVERRIDES + 4}];ldr r0,[sp,#60];str r0,[r4,#{OVERRIDES + 8}];
        out:movs r0,#0;add sp,#80;pop {{r4-r6,pc}};'''
    for name, source in codes.items():
        plan.put(s[name], assemble(source, s[name], STATE_SIZES[name]))
    plan.features['imenu_page2_state'] = dict(
        state_offset=offset, settings_file='Z30/WL.CFG', legacy_settings_file='WL-IMENU.CFG',
        record_bytes=RECORD, magic=hex(MAGIC), page1_magic=hex(MAGIC1),
        page2_defaults=[hex(x) for x in page2_defaults(im)], items=[item['key'] for item in items],
        functions={k: hex(v | 1) for k, v in s.items()})
    return dict(key='imenu', offset=offset, allocation_size=offset + STATE_BYTES,
                restore=(s['imenu_restore'],), functions=s)


def add(plan):
    """After the menu framework (state block, WL-IMENU.CFG)."""
    im = plan.image
    check_stock(im)
    state = {k: int(v, 16) & ~1 for k, v in plan.features['imenu_page2_state']['functions'].items()}
    ensure = int(plan.features['menu_framework']['functions']['ensure'], 16) & ~1
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    fn = lambda name: n(f[name] if name in f else state[name])
    back = lambda address: f'ldr.w pc,={address | 1};'
    framework = plan.features['menu_framework']['functions']
    text, text_bind = (int(framework[k], 16) & ~1 for k in ('text', 'text_bind'))
    present = set(plan.features['imenu_page2_state']['items'])
    items = [item for item in EXTENSIONS if item['key'] in present]
    resources = TextResources(plan)
    records = [resources.alloc(item['label'], item.get('translations')) for item in items]
    first = images.register(plan, [(icon_file(item['key']), images.MASK) for item in items]) if items else 0
    item_images = [first + k for k in range(len(items))]
    ids = control_ids(plan, len(items))
    entries = plan.alloc(b''.join(struct.pack('<4I', item['code'], item['slot'], image, (NO_ROW << 16) | ident)
                                  for item, image, ident in zip(items, item_images, ids))
                         or struct.pack('<4I', 0xFFFFFFFF, 0, 0, 0))
    placeholders = plan.alloc(bytes(item['placeholder'] for item in EXTENSIONS))
    obj = im.words(PAGES + LIST_PAGE * 44, 11)
    list_header, list_source = obj[10], im.rom(obj[10])
    header = im.words(list_source, 7)
    if header[5] & 0xFFFF != LIST_ROWS:
        raise ValueError('Unexpected f1 item list rows')
    controls = im.read(header[3], LIST_ROWS * 28)
    for page, init in ((F1_PAGE, GRID_INIT), (LIST_PAGE, LIST_INIT)):
        if im.words(im.words(PAGES + page * 44 + 16, 1)[0], 1)[0] != init | 1:
            raise ValueError('Unexpected f1 page init record')
    rows_bytes = (LIST_ROWS + len(items)) * 28
    ascii_table, unicode_table = plan.alloc(bytes(rows_bytes)), plan.alloc(bytes(rows_bytes))
    # Borrowed stock items (see BORROWS): each of our items that is in the build lends a stock
    # item's sub-page descriptor (a copy bound to its virtual key), its title entry and its
    # cell images while page 2 shows it (and no real carrier cell).
    providers = dict(stamp=plan.features.get('date_stamp_control'), aspect=plan.features.get('aspect_profiles'),
                     grain=plan.features.get('film_grain_control'), plut=plan.features.get('photo_lut_control'),
                     soft=plan.features.get('soft_focus_control'), skin=plan.features.get('skin_soften_control'))
    borrows = []
    scatter = im.read(SCATTER_RAM, SCATTER_BYTES)
    for bit, item in enumerate(item for item in items if item['key'] in BORROWS and providers[item['key']]):
        b = dict(BORROWS[item['key']], key=item['key'], code=item['code'], slot=item['slot'], bit=1 << len(borrows))
        b['slot_address'] = SUB_DESCRIPTORS + b['kind'] * 4
        b['stock_descriptor'] = im.words(b['slot_address'], 1)[0]
        stock_words = list(im.words(b['stock_descriptor'], DESCRIPTOR_WORDS))
        if stock_words[:3] != [b['kind'], b['setting'], b['setting']] or (
                b.get('sub_page') and stock_words[5] != GENERIC_HANDLER):
            raise ValueError(f"Unexpected {item['key']} carrier sub-page")
        options = im.words(stock_words[3], 4)
        if options[2:] != (b['kind'], b['setting']):
            raise ValueError(f"Unexpected {item['key']} carrier options")
        # The whole descriptor: readers also call its +0x18 / +0x1C callbacks. Our own option
        # list (option k = value k, one per image): the dial steps through it.
        # Values above the icon count (e.g. LUT 05..16) reuse the last icon safely.
        values = LUT_SLOTS if item['key'] == 'plut' else len(b['images'])
        option_table = plan.alloc(b''.join(struct.pack('<2I', k, k) for k in range(values)))
        stock_words[1:4] = [b['vkey'], b['vkey'], plan.alloc(struct.pack('<4I', option_table, values, b['kind'], b['vkey']))]
        # No +0x1C callback: with one, the cell's value is whatever the carrier's callback
        # computes (exposure delay maps its own setting 0x1A2E), not our key (0x1042C55C).
        stock_words[7] = 0
        b['descriptor'] = plan.alloc(struct.pack(f'<{DESCRIPTOR_WORDS}I', *stock_words))
        b['title_entry'] = next(TITLE_TABLE + k * 20 for k in range(TITLE_ROWS)
                                if im.words(TITLE_TABLE + k * 20, 1)[0] == b['index'])
        b['stock_title'] = im.words(b['title_entry'], 3)
        if b['stock_title'][1] != STOCK_TITLE_KIND:
            raise ValueError(f"Unexpected {item['key']} carrier title")
        table, count = next(im.words(CELL_IMAGES + k * 12 + 4, 2) for k in range(38)
                            if im.words(CELL_IMAGES + k * 12, 1)[0] == b['index'])
        names = [f"{item['key']}_{suffix}" for suffix in b['images']]
        b['images'] = images.register(plan, [(icon_file(name), images.MASK) for name in names])
        # Our own table (value k -> image k): the grid cell gets it from the draw-loop hook.
        b['cell_images'] = plan.alloc(b''.join(struct.pack('<5I', k, 0, b['images'] + min(k, len(names) - 1), 0, 0)
                                               for k in range(values)))
        b['count'] = values
        # Every copy of the carrier's table in scatter RAM, and every widget (pointer, count) on it.
        signature, refs = im.read(table, count * 20), []
        for copy in range(SCATTER_RAM, SCATTER_RAM + SCATTER_BYTES - len(signature), 4):
            if scatter[copy - SCATTER_RAM:copy - SCATTER_RAM + len(signature)] != signature:
                continue
            for ref in range(SCATTER_RAM, SCATTER_RAM + SCATTER_BYTES - 8, 4):
                if struct.unpack_from('<2I', scatter, ref - SCATTER_RAM) == (copy, count):
                    refs.append((ref, copy, count))
        if not refs or table not in {copy for _, copy, _ in refs}:
            raise ValueError(f"Unexpected {item['key']} carrier image widgets")
        if 'strip' in b:
            b['stock_strip'] = im.read(b['strip'], 4)
            if b['stock_strip'] != im.read(table + 8, 2) + im.read(table + 28, 2):
                raise ValueError(f"Unexpected {item['key']} carrier dial strip")
        b['refs'] = plan.alloc(b''.join(struct.pack('<3I', *r) for r in refs))
        b['ref_count'] = len(refs)
        if item['key'] in STRIP_ITEMS:
            orig_builder = im.words(STRIP_BUILDERS + b['kind'] * 4, 1)[0]
            if not orig_builder:
                raise ValueError(f"Carrier for {item['key']} has no State-2 dial strip builder")
            b['orig_builder'] = orig_builder
            b['strip_ids'] = plan.alloc(struct.pack(f'<{values}H', *(b['images'] + min(k, len(names) - 1) for k in range(values))))
        borrows.append(b)
    by_key = {b['key']: b for b in borrows}
    # The LUT picker (photo_lut core, see LEFT / RIGHT): only with the overlay draw hook of card builds.
    plut_control = providers.get('plut') or {}
    plut_core_cell = int(plut_control['core_cell'], 16) if 'plut' in by_key and 'core_cell' in plut_control else 0
    picker = bool(plut_core_cell and getattr(plan, 'overlay_available', False))

    def core(entry):
        """Call the photo_lut core entry (its address in the core cell; non-zero once checked)."""
        return f"{c('r12',plut_core_cell)}ldr r12,[r12];add r12,r12,#{entry + 1};blx r12;"

    def picker_on(off):
        """Branch to `off` unless the picker is up."""
        return (f"{c('r12',plut_core_cell)}ldr r12,[r12];cmp r12,#0;beq {off};"
                f"add r12,r12,#{ENTRY_PICKER_ON + 1};blx r12;cmp r0,#0;beq {off};")
    # Keep the focused cell as the remembered cursor and rebuild the grid (as a page flip does).
    refresh = f"{n(CURRENT)}mov r1,r0;{c('r0',CURSOR_KEY)}{n(SET)}{fn('imenu_labels')}{n(GRID_SUBSTATE)}{n(REBUILD)}"
    # Every photo grid build (its first cell) decides the lends for the grid it builds.
    restore_descriptor = (f"cmp r5,#0;bne lent;ldr r0,[r4,#8];{c('r1',PHOTO_KEYS)}cmp r0,r1;bne lent;{fn('imenu_lend')}lent:"
                          if borrows else '')
    codes = {}
    # imenu_get(key): GET, except a slot key: page 2's item while page 2 is shown, on page 1 the
    # cell's extension item when it has one.
    codes['imenu_get'] = f'''push {{r4-r6,lr}};mov r4,r0;movw r1,#{FIRST_KEY};subs r5,r4,r1;cmp r5,#{SLOTS - 1};bhi stock;
        {fn('imenu_state')}cmp r0,#0;beq stock;ldr r1,[r0,#{PAGE}];cmp r1,#1;bne page1;
        adds r0,#{CODES};ldrb r0,[r0,r5];pop {{r4-r6,pc}};
        page1:adds r0,#{OVERRIDES};ldrb r0,[r0,r5];cmp r0,#0;beq stock;pop {{r4-r6,pc}};
        stock:mov r0,r4;{n(GET)}pop {{r4-r6,pc}};'''
    # The live i-menu builder: our items show their placeholder stock item until step 2.
    codes['imenu_build'] = f'''{restore_descriptor}ldr r0,[r4,#8];ldr.w r0,[r0,r5,lsl #2];{fn('imenu_get')}
        subs r1,r0,#{FIRST_EXTENSION};cmp r1,#{len(EXTENSIONS) - 1};bhi go;{c('r2',placeholders)}ldrb r0,[r2,r1];
        go:{back(BUILD[0] + 10)}'''
    # imenu_lookup(code): the stock item row (code, name text, image, list rows), or ours.
    codes['imenu_lookup'] = f'''push {{r4,lr}};mov r4,r0;{c('r1',entries)}movs r2,#{max(len(items), 1)};
        loop:ldr r3,[r1];cmp r3,r4;beq found;adds r1,#16;subs r2,#1;bne loop;
        mov r0,r4;pop {{r4,lr}};{back(LOOKUP)}
        found:mov r0,r1;pop {{r4,pc}};'''
    for name in ('imenu_f1_icons', 'imenu_f1_mark'):
        site = F1_READS[name][0]
        reg = 'r5' if name == 'imenu_f1_icons' else 'r0'
        codes[name] = f'''ldrh r0,[{reg},#4];{fn('imenu_get')}{fn('imenu_lookup')}{back(site + 10)}'''
    # The f1 grid title: the whole rest of 0x103D2DE4 (r5 = page; r4-r6 saved by it). Our
    # items bind the title widget to their text slot; a stock item afterwards gets the
    # widget's own kind back.
    codes['imenu_f1_title'] = f'''push {{r0,r1}};{fn('imenu_labels')}pop {{r0,r1}};ldrh r0,[r0,#4];{fn('imenu_get')}{fn('imenu_lookup')}mov r6,r0;
        movw r0,#{TITLE_CONTROL};ldr r1,[r5,#12];{n(FIND_CONTROL)}cmp r0,#0;beq done;mov r4,r0;
        {c('r2',entries)}cmp r6,r2;blo stock;adds r2,#{16 * len(items)};cmp r6,r2;bhs stock;
        ldr r5,[r4,#12];cmp r5,#2;beq bind;cmp r5,#3;beq bind;
        {fn('imenu_state')}cmp r0,#0;beq bind;str r5,[r0,#{TITLE_KIND}];
        bind:mov r0,r4;ldr r1,[r6,#4];{n(text_bind)}b done;
        stock:ldr r2,[r4,#12];cmp r2,#2;beq reset;cmp r2,#3;bne plain;
        reset:{fn('imenu_state')}cmp r0,#0;beq plain;ldr r5,[r0,#{TITLE_KIND}];cmp r5,#0;beq plain;
        mov r0,r4;movs r1,#0;movs r2,#0;{n(WIDGET_SET)}mov r0,r4;ldr r1,[r6,#4];mov r2,r5;{n(WIDGET_SET)}b done;
        plain:mov r0,r4;ldr r1,[r6,#4];{n(WIDGET_SET_KEEP)}
        done:pop {{r4-r6,pc}};'''
    # Labels into the text slots; the f1 list gets its ASCII or Unicode row table and its 35
    # stock rows + ours (on both pages). Runs each time the f1 grid draws its title (on
    # opening and on every move), so before the list, which only opens from the grid.
    put_labels = ''.join(f"{c('r0',record)}movs r1,#{item['slot']};movs r2,#0;{n(text)}"
                         for item, record in zip(items, records))
    codes['imenu_labels'] = f'''push {{r4,lr}};{put_labels}
        {c('r0',LANGUAGE_KEY)}{n(GET)}cmp r0,#{SIMPLIFIED};beq uni;cmp r0,#{TRADITIONAL};beq uni;
        {c('r1',ascii_table)}b put;uni:{c('r1',unicode_table)}
        put:{c('r4',list_header)}str r1,[r4,#12];
        movs r1,#{LIST_ROWS + len(items)};strh r1,[r4,#20];pop {{r4,pc}};'''
    # One of our list rows: on page 2 the item goes to page 2, on page 1 it becomes the cell's
    # extension item (the stock setting keeps its item); no stock call.
    codes['imenu_choose_ext'] = f'''push {{r4,lr}};mov r4,r1;
        {fn('imenu_state')}cmp r0,#0;beq ret;
        {c('r2',F1_CELL)}ldrsh.w r2,[r2];cmp r2,#{SLOTS - 1};it hi;movhi r2,#0;
        ldr r1,[r0,#{PAGE}];cmp r1,#1;bne page1;
        adds r0,#{CODES};strb r4,[r0,r2];dmb ish;{fn('imenu_save')}b ret;
        page1:adds r0,#{OVERRIDES};strb r4,[r0,r2];dmb ish;{fn('imenu_save1')}
        ret:movs r0,#1;pop {{r4,pc}};'''
    # The stock up / down handlers, replayed (the literal as a constant).
    codes['imenu_up_stock'] = f'''{c('r0',IMENU)}push {{r4,lr}};movs r4,#0;ldrb r0,[r0,#1];{back(UP[0] + 8)}'''
    codes['imenu_down_stock'] = f'''push {{r4,lr}};{n(CURRENT)}{c('r1',IMENU)}{back(DOWN[0] + 8)}'''
    for name, edge, step in (('imenu_up', 'bhs', 'adds r1,r5,#6'), ('imenu_down', 'blo', 'subs r1,r5,#6')):
        # The stock handler first; a flip only when it left the cursor on the edge row of
        # the photo grid (in the portrait 4x3 layout the stock-hooked move always wraps).
        close = (f"{picker_on('no_picker')}mvn r0,#0;{core(ENTRY_PICKER)}{refresh}movs r0,#0;add sp,#4;pop {{r4-r7,pc}};"
                 f"no_picker:" if picker else '')
        codes[name] = f'''push {{r4-r7,lr}};sub sp,#4;
            {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne plain;{close}
            {n(CURRENT)}mov r5,r0;{fn(name + '_stock')}mov r6,r0;
            {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne out;
            {c('r0',NAV_STATE)}ldrb r0,[r0];cmp r0,#0;bne out;
            {c('r0',NAV_BLOCK)}ldr r0,[r0];cmp r0,#{SLOTS};bne out;
            cmp r5,#{SLOTS - 1};bhi out;cmp r5,#6;{edge} out;
            {n(CURRENT)}cmp r0,r5;bne out;
            {n(ensure)}{fn('imenu_state')}cmp r0,#0;beq out;
            ldr r1,[r0,#{PAGE}];eor r1,r1,#1;str r1,[r0,#{PAGE}];dmb ish;
            {step};{c('r0',CURSOR_KEY)}{n(SET)}
            {fn('imenu_labels')}{n(GRID_SUBSTATE)}{n(REBUILD)}movs r6,#0;
            out:mov r0,r6;add sp,#4;pop {{r4-r7,pc}};
            plain:add sp,#4;pop {{r4-r7,lr}};{back(f[name + '_stock'])}'''
    for name, edge, flip, stay in (('imenu_f1_up', 'bhs', 'movs r1,#6', 'mvn r1,#5'),
                                   ('imenu_f1_down', 'blo', 'mvn r1,#5', 'movs r1,#6')):
        codes[name] = f'''push {{r4-r6,lr}};{c('r4',F1_CELL)}ldrsh.w r5,[r4];cmp r5,#{SLOTS - 1};bhi stock;cmp r5,#6;{edge} stock;
            {n(ensure)}{fn('imenu_state')}cmp r0,#0;beq stock;
            ldr r1,[r0,#{PAGE}];eor r1,r1,#1;str r1,[r0,#{PAGE}];dmb ish;
            {n(ACTIVE_PAGE)}{n(F1_ICONS)}
            mov r0,r4;{flip};movs r2,#0;pop {{r4-r6,lr}};{back(F1_MOVE)}
            stock:mov r0,r4;{stay};movs r2,#0;pop {{r4-r6,lr}};{back(F1_MOVE)}'''
    # A list row on page 2: the stock callback runs (stock slot = item), the slot gets its
    # old value back, the item goes to page 2. On page 1 the cell loses its extension item
    # and the stock callback runs as stock. r1: the row's item, r12: its stock callback.
    codes['imenu_choose'] = f'''push {{r4-r7,lr}};sub sp,#4;mov r4,r1;mov r5,r12;mov r7,r0;
        {fn('imenu_state')}cmp r0,#0;beq plain;ldr r1,[r0,#{PAGE}];cmp r1,#1;beq page2;
        {c('r2',F1_CELL)}ldrsh.w r2,[r2];cmp r2,#{SLOTS - 1};bhi plain;
        adds r0,#{OVERRIDES};ldrb r1,[r0,r2];cmp r1,#0;beq plain;movs r1,#0;strb r1,[r0,r2];dmb ish;{fn('imenu_save1')}
        b plain;
        page2:
        {c('r6',F1_CELL)}ldrsh.w r6,[r6];cmp r6,#{SLOTS - 1};it hi;movhi r6,#0;
        movw r0,#{FIRST_KEY};add r0,r6;{n(GET)}str r0,[sp];
        mov r0,r7;blx r5;mov r7,r0;
        movw r0,#{FIRST_KEY};add r0,r6;ldr r1,[sp];{n(SET)}
        {fn('imenu_state')}cmp r0,#0;beq ret;adds r0,#{CODES};strb r4,[r0,r6];dmb ish;{fn('imenu_save')}
        ret:mov r0,r7;add sp,#4;pop {{r4-r7,pc}};
        plain:mov r0,r7;mov r12,r5;add sp,#4;pop {{r4-r7,lr}};bx r12;'''
    # The lends: decided on every photo grid build, for the page it builds. An item lends when
    # the page shown holds it but no real carrier cell. The title's text slot is written by
    # the page flip, before page 2 is ever drawn (the camera starts on page 1).
    if borrows:
        marks = ''.join(f"cmp r2,#{b['code']};it eq;orreq r5,r5,#{b['bit']};cmp r2,#{b['carrier']};it eq;orreq r6,r6,#{b['bit']};"
                        for b in borrows)
        applies = ''
        for b in borrows:
            k = b['key']
            applies += f'''{c('r4',b['slot_address'])}{c('r1',b['stock_descriptor'])}tst r5,#{b['bit']};beq d_{k};{c('r1',b['descriptor'])}
                d_{k}:str r1,[r4];
                {c('r4',b['title_entry'])}tst r5,#{b['bit']};bne to_{k};movs r1,#{STOCK_TITLE_KIND};{c('r2',b['stock_title'][2])}b tp_{k};
                to_{k}:mov r1,r6;movs r2,#{b['slot']};tp_{k}:str r1,[r4,#4];str r2,[r4,#8];'''
            if 'strip' in b:
                stock_pair = struct.unpack('<I', b['stock_strip'])[0]
                applies += f'''{c('r4',b['strip'])}{c('r1',stock_pair)}tst r5,#{b['bit']};beq s_{k};
                    {c('r1',b['images'] | (b['images'] + 1) << 16)}s_{k}:str r1,[r4];'''
            applies += f'''movs r2,#0;tst r5,#{b['bit']};beq r_{k};{c('r2',b['cell_images'])}
                r_{k}:{c('r0',b['refs'])}movs r1,#{b['ref_count']};movs r3,#{b['count']};{fn('imenu_repoint')}'''
        codes['imenu_lend'] = f'''push {{r4-r7,lr}};sub sp,#4;movs r5,#0;{fn('imenu_state')}mov r7,r0;cmp r0,#0;beq apply;
            movs r4,#0;movs r6,#0;
            scan:movw r0,#{FIRST_KEY};add r0,r4;{fn('imenu_get')}mov r2,r0;{marks}adds r4,#1;cmp r4,#{SLOTS};bne scan;bic r5,r5,r6;
            apply:cmp r7,#0;beq kinds;str r5,[r7,#{LENT}];
            kinds:{c('r0',LANGUAGE_KEY)}{n(GET)}movs r6,#2;cmp r0,#{SIMPLIFIED};it eq;moveq r6,#3;
            cmp r0,#{TRADITIONAL};it eq;moveq r6,#3;
            {applies}
            dmb ish;add sp,#4;pop {{r4-r7,pc}};'''
    else:
        codes['imenu_lend'] = 'bx lr;'
    # imenu_repoint(refs, n, ours, count): each (widget, stock table, stock count) gets ours, or
    # its stock table back when ours is 0.
    codes['imenu_repoint'] = '''push {r4-r6,lr};cmp r1,#0;beq done;
        loop:ldr r4,[r0];cmp r2,#0;bne mine;ldr r5,[r0,#4];ldr r6,[r0,#8];b put;
        mine:mov r5,r2;mov r6,r3;put:str r5,[r4];str r6,[r4,#4];adds r0,#12;subs r1,#1;bne loop;
        done:pop {r4-r6,pc};'''
    # The grid draw loop (r3 item index, r5 the cell widget): a lent item with its own image
    # table gets it here (the stock table of item indices is in flash).
    drawn = borrows
    draw_tail = f"ldr.w r1,[fp,#0x6c];mov r7,fp;ldr.w r0,[fp,#4];{back(DRAW[0] + 10)}"
    if drawn:
        swaps = ''.join(f'''cmp r3,#{b['index']};bne n_{b['key']};tst r1,#{b['bit']};beq go;
            {c('r0',b['cell_images'])}str r0,[r5,#4];movs r0,#{b['count']};str r0,[r5,#8];b go;n_{b['key']}:'''
                        for b in drawn)
        codes['imenu_draw'] = f'''cmp r5,#0;beq go;push {{r3,lr}};{fn('imenu_state')}pop {{r3,lr}};cmp r0,#0;beq go;
            ldr r1,[r0,#{LENT}];{swaps}
            go:{draw_tail}'''
    else:
        codes['imenu_draw'] = draw_tail
    # OK on the photo grid (either page). The date stamp: lend its sub-page (any other cell gives
    # it back), then the stock handler opens it. Photo aspect and film grain change in place
    # (imenu_cell_step); so do the dials on their cells. Photo LUT opens / closes the picker when
    # the build has it, else it steps too.
    stamp_b = by_key.get('stamp')
    stepped = [b for b in borrows if b['key'] in STEPPED]
    stripped = [b for b in borrows if b['key'] in STRIP_ITEMS]
    fns = {key: {k: int(v, 16) & ~1 for k, v in providers[key]['functions'].items()} for key in by_key}
    lend_back = (f"{c('r0',stamp_b['slot_address'])}str r5,[r0];dmb ish;" if stamp_b else '')
    stamp_case = (f"cmp r4,#{stamp_b['code']};bne not_stamp;{n(ensure)}{c('r5',stamp_b['descriptor'])}b lend;not_stamp:"
                  if stamp_b else '')
    strip_ok_case = (
        ''.join(f"cmp r4,#{b['code']};beq open_strip;" for b in stripped)
        + (f"b no_strip;open_strip:{n(ensure)}{c('r1',IMENU)}movs r0,#0;str r0,[r1,#0x3c];"
           f"movs r0,#2;{n(STRIP_ENTER)}movs r0,#0;pop {{r4-r6,pc}};no_strip:" if stripped else '')
    )
    # Per item, with r5 = its state block (non-zero), r7 = step (+1 / -1), [sp,#4] = 1 for OK:
    # leave r0 = 1 when the setting changed.
    item_steps = dict(
        aspect=lambda f_: f'''ldr r0,[r5];adds r0,r0,r7;cmp r0,#0;it lt;movlt r0,#{ASPECT_PROFILES - 1};
            cmp r0,#{ASPECT_PROFILES - 1};it gt;movgt r0,#0;{n(f_['aspect_select'])}''',
        # The style only (OFF, FUJI400, HP5), forward on OK and with the dials' direction; the
        # strength stays what the film grain page set.
        grain=lambda f_: f'''ldr r0,[r5];adds r0,r0,r7;cmp r0,#0;it lt;movlt r0,#{GRAIN_STYLES - 1};
            cmp r0,#{GRAIN_STYLES - 1};it gt;movgt r0,#0;str r0,[r5];dmb ish;{n(f_['grain_save'])}movs r0,#1;''',
        # The next / previous LUT on the card (photo_lut core: empty slots skipped), else every slot.
        plut=lambda f_: 'ldr r0,[r5];' + (f'''{c('r12',plut_core_cell)}ldr r12,[r12];cmp r12,#0;beq p_plain;
            mov r1,r7;add r12,r12,#{ENTRY_NEXT + 1};blx r12;b p_sel;''' if plut_core_cell else '') + f'''
            p_plain:adds r0,r0,r7;cmp r0,#0;it lt;movlt r0,#{LUT_SLOTS - 1};cmp r0,#{LUT_SLOTS - 1};it gt;movgt r0,#0;
            p_sel:str r0,[sp,#8];{n(f_['plut_select'])}cmp r0,#0;beq p_done;''' + (
            f"{picker_on('p_changed')}ldr r0,[sp,#8];{core(ENTRY_PICKER)}" if picker else '') + 'p_changed:movs r0,#1;p_done:',
        # Soft focus: 0 OFF, 1..3 White L/M/S, 4..6 Black L/M/S.
        soft=lambda f_: f'''ldr r0,[r5];ldr r1,[r5,#8];cmp r1,#2;it hi;movhi r1,#1;
            cmp r0,#0;beq sf_cur;cmp r0,#1;ite eq;addeq r0,r1,#1;addne r0,r1,#4;
            sf_cur:adds r0,r0,r7;cmp r0,#0;it lt;movlt r0,#{SOFT_MODES - 1};
            cmp r0,#{SOFT_MODES - 1};it gt;movgt r0,#0;
            cmp r0,#0;beq sf_off;cmp r0,#3;bhi sf_blk;
            movs r1,#1;subs r2,r0,#1;b sf_st;
            sf_blk:movs r1,#2;subs r2,r0,#4;b sf_st;
            sf_off:movs r1,#0;ldr r2,[r5,#8];
            sf_st:str r1,[r5];str r2,[r5,#8];dmb ish;{n(f_['soft_save'])}movs r0,#1;''',
        # Portrait skin softening: 0 OFF, 1 Low, 2 Mid, 3 Strong.
        skin=lambda f_: f'''ldr r0,[r5];adds r0,r0,r7;cmp r0,#0;it lt;movlt r0,#{SKIN_LEVELS - 1};
            cmp r0,#{SKIN_LEVELS - 1};it gt;movgt r0,#0;str r0,[r5];dmb ish;{n(f_['skin_save'])}movs r0,#1;''',
    )
    getters = dict(aspect='aspect_get', grain='grain_get', plut='plut_get', soft='soft_get', skin='skin_get')
    if stepped:
        dispatch = ''.join(f"cmp r4,#{b['code']};beq i_{b['key']};" for b in stepped)
        bodies = ''.join(f'''i_{b['key']}:movs r0,#1;str r0,[sp];{n(ensure)}{n(fns[b['key']][getters[b['key']]])}cmp r0,#0;beq done;mov r5,r0;
            {item_steps[b['key']](fns[b['key']])}cmp r0,#0;beq done;b changed;''' for b in stepped)
        # imenu_cell_step(step, ok): on the photo grid (either page) with one of these items focused,
        # change it; on a change keep the cell as the remembered cursor and rebuild. 1 when it
        # was such a cell (the key is then taken, also when the camera refuses the change).
        codes['imenu_cell_step'] = f'''push {{r4-r7,lr}};sub sp,#12;mov r7,r0;str r1,[sp,#4];movs r0,#0;str r0,[sp];
            {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne done;
            {n(CURRENT)}cmp r0,#{SLOTS - 1};bhi done;mov r6,r0;movw r1,#{FIRST_KEY};add r0,r1;{fn('imenu_get')}mov r4,r0;
            {dispatch}b done;
            {bodies}
            changed:mov r1,r6;{c('r0',CURSOR_KEY)}{n(SET)}{fn('imenu_labels')}{n(GRID_SUBSTATE)}{n(REBUILD)}
            done:ldr r0,[sp];add sp,#12;pop {{r4-r7,pc}};'''
        # OK on the LUT cell with the picker: opens it (on the current LUT) or closes it.
        plut_open = (f'''p_open:{c('r12',plut_core_cell)}ldr r12,[r12];cmp r12,#0;beq step;{n(ensure)}
            {picker_on('p_show')}mvn r0,#0;{core(ENTRY_PICKER)}b p_redraw;
            p_show:{n(fns['plut']['plut_get'])}cmp r0,#0;beq p_redraw;ldr r0,[r0];{core(ENTRY_PICKER)}
            p_redraw:{refresh}movs r0,#0;pop {{r4-r6,pc}};''' if picker else '')
        step_case = (
            (f"cmp r4,#{by_key['plut']['code']};beq p_open;" if picker else '')
            + ''.join(f"cmp r4,#{b['code']};beq step;" for b in stepped)
            + f"b lend;step:movs r0,#1;movs r1,#1;{fn('imenu_cell_step')}movs r0,#0;pop {{r4-r6,pc}};"
            + plut_open
        )
    else:
        codes['imenu_cell_step'] = 'movs r0,#0;bx lr;'
        step_case = ''
    # The dials: these cells step; anything else is the stock dial handler.
    for number, (site, stock, delta) in enumerate(DIALS):
        replay = (f"push {{r4,lr}};movs r4,#0;{n(DIAL_ALLOWED)}" +
                  (f"cmp r0,#0;bne cont;{back(site + 0x16)}cont:" if len(stock) == 10 else ''))
        step = f"movs r0,#{delta}" if delta > 0 else f"mvn r0,#{-delta - 1}"
        codes[f'imenu_dial{number}'] = (f'''push {{r4,lr}};{step};movs r1,#0;{fn('imenu_cell_step')}pop {{r4,lr}};cmp r0,#0;beq stock;
            movs r0,#0;bx lr;stock:{replay}{back(site + len(stock))}''' if stepped else f'''{replay}{back(site + len(stock))}''')
    codes['imenu_ok'] = f'''push {{r4-r6,lr}};{c('r5',stamp_b['stock_descriptor']) if stamp_b else ''}
        {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne lend;
        {n(CURRENT)}cmp r0,#{SLOTS - 1};bhi lend;movw r1,#{FIRST_KEY};add r0,r1;{fn('imenu_get')}mov r4,r0;
        {stamp_case}{strip_ok_case}{step_case}
        lend:{lend_back}pop {{r4-r6,lr}};{back(f['imenu_ok_stock'])}'''
    # The stock setting read / write, with our virtual keys answered from the features' state.
    get_cases = set_cases = ''
    if stamp_b:
        stamp = fns['stamp']
        # 1 while a format is on; writing 0 remembers the format and turns it off, 1 brings the
        # remembered one back (Y M D the first time), and the stamp settings are saved.
        get_cases += f'''movw r12,#{stamp_b['vkey']};cmp r0,r12;bne g_stamp;
            push {{r4,lr}};{n(stamp['stamp_get'])}cmp r0,#0;beq g_stamp_got;ldr r0,[r0];cmp r0,#0;it ne;movne r0,#1;
            g_stamp_got:pop {{r4,pc}};g_stamp:'''
        set_cases += f'''movw r12,#{stamp_b['vkey']};cmp r2,r12;bne s_stamp;
            push {{r4-r6,lr}};mov r6,r1;{n(ensure)}{n(stamp['stamp_get'])}cmp r0,#0;beq s_stamp_done;mov r4,r0;
            {fn('imenu_state')}mov r5,r0;ldr r1,[r4];
            cmp r6,#0;bne s_on;cmp r1,#0;beq s_stamp_done;cmp r5,#0;beq s_off;str r1,[r5,#{STAMP_LAST}];
            s_off:movs r1,#0;b s_store;
            s_on:cmp r1,#0;bne s_stamp_done;movs r1,#1;cmp r5,#0;beq s_store;ldr r2,[r5,#{STAMP_LAST}];cmp r2,#0;it ne;movne r1,r2;
            s_store:str r1,[r4];dmb ish;{n(stamp['stamp_save'])}
            s_stamp_done:movs r0,#1;pop {{r4-r6,pc}};s_stamp:'''
    if 'aspect' in by_key:
        # The selected profile (0 OFF .. 6); writing one selects it like the aspect page.
        get_cases += f'''movw r12,#{by_key['aspect']['vkey']};cmp r0,r12;bne g_aspect;
            push {{r4,lr}};{n(fns['aspect']['aspect_get'])}cmp r0,#0;beq g_aspect_got;ldr r0,[r0];
            g_aspect_got:pop {{r4,pc}};g_aspect:'''
        set_cases += f'''movw r12,#{by_key['aspect']['vkey']};cmp r2,r12;bne s_aspect;
            push {{r4,lr}};mov r4,r1;{n(ensure)}mov r0,r4;{n(fns['aspect']['aspect_select'])}movs r0,#1;pop {{r4,pc}};s_aspect:'''
    if 'grain' in by_key:
        # The style (0 OFF, 1 FUJI400, 2 HP5); writing one sets it and saves, as the page does.
        get_cases += f'''movw r12,#{by_key['grain']['vkey']};cmp r0,r12;bne g_grain;
            push {{r4,lr}};{n(fns['grain']['grain_get'])}cmp r0,#0;beq g_grain_got;ldr r0,[r0];
            g_grain_got:pop {{r4,pc}};g_grain:'''
        set_cases += f'''movw r12,#{by_key['grain']['vkey']};cmp r2,r12;bne s_grain;
            push {{r4-r6,lr}};mov r6,r1;cmp r6,#{GRAIN_STYLES - 1};bhi s_grain_done;{n(ensure)}{n(fns['grain']['grain_get'])}
            cmp r0,#0;beq s_grain_done;str r6,[r0];dmb ish;{n(fns['grain']['grain_save'])}
            s_grain_done:movs r0,#1;pop {{r4-r6,pc}};s_grain:'''
    if 'plut' in by_key:
        # The selected slot (0 OFF, 1..4); writing one selects it like the LUT page.
        get_cases += f'''movw r12,#{by_key['plut']['vkey']};cmp r0,r12;bne g_plut;
            push {{r4,lr}};{n(fns['plut']['plut_get'])}cmp r0,#0;beq g_plut_got;ldr r0,[r0];
            g_plut_got:pop {{r4,pc}};g_plut:'''
        set_cases += f'''movw r12,#{by_key['plut']['vkey']};cmp r2,r12;bne s_plut;
            push {{r4,lr}};mov r4,r1;{n(ensure)}mov r0,r4;{n(fns['plut']['plut_select'])}movs r0,#1;pop {{r4,pc}};s_plut:'''
    if 'soft' in by_key:
        # Combined soft mode (0 OFF, 1..3 White L/M/S, 4..6 Black L/M/S).
        get_cases += f'''movw r12,#{by_key['soft']['vkey']};cmp r0,r12;bne g_soft;
            push {{r4,lr}};{n(fns['soft']['soft_get'])}cmp r0,#0;beq g_soft_got;
            ldr r1,[r0];ldr r2,[r0,#8];cmp r2,#2;it hi;movhi r2,#1;
            movs r0,#0;cmp r1,#1;it eq;addeq r0,r2,#1;cmp r1,#2;it eq;addeq r0,r2,#4;
            g_soft_got:pop {{r4,pc}};g_soft:'''
        set_cases += f'''movw r12,#{by_key['soft']['vkey']};cmp r2,r12;bne s_soft;
            push {{r4-r6,lr}};mov r6,r1;cmp r6,#{SOFT_MODES - 1};bhi s_soft_done;{n(ensure)}{n(fns['soft']['soft_get'])}
            cmp r0,#0;beq s_soft_done;
            cmp r6,#0;beq s_sf_off;cmp r6,#3;bhi s_sf_blk;
            movs r1,#1;subs r2,r6,#1;b s_sf_st;
            s_sf_blk:movs r1,#2;subs r2,r6,#4;b s_sf_st;
            s_sf_off:movs r1,#0;ldr r2,[r0,#8];
            s_sf_st:str r1,[r0];str r2,[r0,#8];dmb ish;{n(fns['soft']['soft_save'])}
            s_soft_done:movs r0,#1;pop {{r4-r6,pc}};s_soft:'''
    if 'skin' in by_key:
        # Skin softening level (0 OFF, 1 Low, 2 Mid, 3 Strong).
        get_cases += f'''movw r12,#{by_key['skin']['vkey']};cmp r0,r12;bne g_skin;
            push {{r4,lr}};{n(fns['skin']['skin_get'])}cmp r0,#0;beq g_skin_got;ldr r0,[r0];
            g_skin_got:pop {{r4,pc}};g_skin:'''
        set_cases += f'''movw r12,#{by_key['skin']['vkey']};cmp r2,r12;bne s_skin;
            push {{r4-r6,lr}};mov r6,r1;cmp r6,#{SKIN_LEVELS - 1};bhi s_skin_done;{n(ensure)}{n(fns['skin']['skin_get'])}
            cmp r0,#0;beq s_skin_done;str r6,[r0];dmb ish;{n(fns['skin']['skin_save'])}
            s_skin_done:movs r0,#1;pop {{r4-r6,pc}};s_skin:'''
    codes['imenu_setting_get'] = f'''{get_cases}push {{r4,lr}};mov r4,r0;{n(SETTING_GET_CHECK)}cmp r0,#0;{back(SETTING_GET[0] + 10)}'''
    codes['imenu_setting_set'] = f'''uxth r2,r0;{set_cases}push.w {{r4-r8,lr}};movs r7,#0;mov r5,r0;uxth r0,r0;{back(SETTING_SET[0] + 10)}'''
    codes['imenu_ok_stock'] = f'''push.w {{r1-r9,lr}};{n(CURRENT)}mov r5,r0;{back(OK[0] + 10)}'''
    # imenu_avail(cell): the stock availability, then a photo-grid cell holding one of our items
    # is available whatever its carrier's restriction in the current mode.
    codes['imenu_avail_stock'] = f'''push {{r3-r7,lr}};mov r5,r0;{c('r0',PANEL_CELLS)}adds r0,#0x70;{back(AVAIL[0] + 8)}'''
    codes['imenu_avail'] = f'''push {{r4,lr}};mov r4,r0;{fn('imenu_avail_stock')}
        {c('r0',PANEL)}ldrb r0,[r0];cmp r0,#1;bhi done;cmp r4,#{SLOTS - 1};bhi done;
        movw r0,#{FIRST_KEY};add r0,r4;{fn('imenu_get')}cmp r0,#{FIRST_EXTENSION};blo done;
        {c('r1',PANEL)}add r1,r1,r4,lsl #3;movs r0,#0;str.w r0,[r1,#{UNAVAILABLE}];
        done:pop {{r4,pc}};'''
    if picker:
        # Left / right with the picker up and the LUT cell focused: the previous / next LUT on the
        # card, applied at once (live preview), the picker and the cell redrawn. With the picker up
        # on another cell (touch moved the cursor) the picker closes and the key is stock.
        plut_select, plut_get = fns['plut']['plut_select'], fns['plut']['plut_get']
        codes['imenu_left_stock'] = f'''{c('r0',IMENU)}push {{r4,lr}};movs r4,#0;ldrb r0,[r0,#1];{back(LEFT[0] + 8)}'''
        codes['imenu_right_stock'] = f'''{c('r0',IMENU)}push {{r4,lr}};ldrb r0,[r0,#1];cmp r0,#0x2a;bne go;
            {back(RIGHT_SPECIAL)}go:{back(RIGHT[0] + 10)}'''
        for name, step in (('imenu_left', 'mvn r1,#0'), ('imenu_right', 'movs r1,#1')):
            codes[name] = f'''push {{r4-r6,lr}};
                {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne stock;
                {c('r0',NAV_STATE)}ldrb r0,[r0];cmp r0,#0;bne stock;
                {picker_on('stock')}
                {n(CURRENT)}cmp r0,#{SLOTS - 1};bhi close;movw r1,#{FIRST_KEY};add r0,r1;{fn('imenu_get')}
                cmp r0,#{by_key['plut']['code']};bne close;
                {n(ensure)}{n(plut_get)}cmp r0,#0;beq redraw;ldr r0,[r0];{step};{core(ENTRY_NEXT)}mov r4,r0;
                {n(plut_select)}mov r0,r4;{core(ENTRY_PICKER)}
                redraw:{refresh}movs r0,#0;pop {{r4-r6,pc}};
                close:mvn r0,#0;{core(ENTRY_PICKER)}
                stock:pop {{r4-r6,lr}};{back(f[name + '_stock'])}'''
    overlay = getattr(plan, 'overlay_available', False)
    if overlay:
        # The page badge, from the overlay draw hook (after every stock image draw): on the
        # screen layer while the photo grid shows (view 3, sub-state 0, grid navigation); once
        # elsewhere its box is cleared.
        from ..card.ready_banner import descriptor as vg_descriptor, PIXEL_ALIGN
        from .photo_lut import VG_IMAGE, VG_RECT, VG_GETI, VG_SETI, VG_BLEND, VG_BLEND_SRC
        badge_descriptors = []
        for page in (1, 2):
            plan.alloc(bytes((-plan.address) % PIXEL_ALIGN))
            pixels = plan.alloc(badge_pixels(im, page))
            badge_descriptors.append(plan.alloc(vg_descriptor(pixels, BADGE_W, BADGE_H, BADGE_X, BADGE_Y)))
        codes['imenu_badge'] = f'''push {{r4-r6,lr}};sub sp,#0x60;
            {c('r0',TARGET)}ldrb r0,[r0];cmp r0,#{OSD_TARGET};bne out;
            {fn('imenu_state')}mov r4,r0;cmp r0,#0;beq out;
            {c('r0',VIEW_KIND)}ldrb r0,[r0];cmp r0,#{MENU_VIEW};bne hide;
            {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne hide;
            {c('r0',NAV_STATE)}ldrb r0,[r0];cmp r0,#0;bne hide;
            ldr r0,[r4,#{PAGE}];cmp r0,#1;beq two;{c('r1',badge_descriptors[0])}b draw;two:{c('r1',badge_descriptors[1])}
            draw:mov r0,sp;movs r2,#0x5c;{n(0x10199BDC, thumb=False)}mov r0,sp;{n(VG_IMAGE)}
            movs r0,#1;str r0,[r4,#{BADGE}];b out;
            hide:ldr r0,[r4,#{BADGE}];cmp r0,#0;beq out;
            movw r0,#{VG_BLEND};{n(VG_GETI)}mov r6,r0;movw r0,#{VG_BLEND};movw r1,#{VG_BLEND_SRC};{n(VG_SETI)}
            movw r0,#{BADGE_X};str r0,[sp];movw r0,#{480 - BADGE_Y - BADGE_H};str r0,[sp,#4];
            movs r0,#{BADGE_W};str r0,[sp,#8];movs r0,#{BADGE_H};str r0,[sp,#12];
            movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];mov r0,sp;{n(VG_RECT)}
            movw r0,#{VG_BLEND};mov r1,r6;{n(VG_SETI)}
            movs r0,#0;str r0,[r4,#{BADGE}];
            out:add sp,#0x60;pop {{r4-r6,pc}};'''
        plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [f['imenu_badge']]
    # imenu_strip_title(r0=slot): bind the State-2 dial-strip title widget to our own text slot.
    codes['imenu_strip_title'] = f'''push {{r4-r6,lr}};mov r6,r0;
        {c('r4', IMENU)}ldr r5,[r4,#0x14];{n(STRIP_ORIENT)}cmp r0,#2;it eq;ldreq r5,[r4,#0x18];
        ldr r1,[r4,#0x10];cmp r1,#0;beq done;
        mov r0,r5;{n(FIND_CONTROL)}cmp r0,#0;beq done;
        mov r1,r6;{n(text_bind)}
        done:pop {{r4-r6,pc}};'''
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))

    # Hook writable .text entries of the State-2 dial-strip builders for our strip items (Z5-style native icon strip).
    for b in stripped:
        site, expected, replay = STRIP_HOOKS[b['key']]
        if im.read(site, len(expected)) != expected:
            raise ValueError(f"Unexpected strip builder bytes at {site:#x} for {b['key']}")
        sb = plan.alloc(bytes(STRIP_BYTES))
        sb_src = f'''push {{r3,r4,r5,lr}};mov r4,r0;
            {fn('imenu_state')}cmp r0,#0;beq stock_sb;
            ldr r1,[r0,#{LENT}];tst r1,#{b['bit']};beq stock_sb;
            {c('r0', STRIP_OBJ + 0x18)}{c('r1', IMENU + 0x90)}{n(STRIP_BIND)}
            {n(STRIP_CUR_IDX)}
            {c('r1', IMENU + 0x80)}movs r2,#1;strd r0,r2,[r1,#4];
            movs r0,#4;{n(STRIP_SET_TYPE)}
            movs r0,#0;str r0,[sp];mov r3,r0;mov r2,r0;mov r1,r0;
            {n(STRIP_SET_CBS)}
            movs r0,#{b['count']};{c('r1', b['strip_ids'])}movs r2,#0;movs r3,#0;{n(STRIP_SET_ITEMS)}
            {c('r0', STRIP_OBJ)}{n(STRIP_REFRESH)}
            {c('r0', b['slot'])}{fn('imenu_strip_title')}
            mov r0,r4;pop {{r3,r4,r5,lr}};{c('r12', STRIP_CONSUME | 1)}bx r12;
            stock_sb:mov r0,r4;pop {{r3,r4,r5,lr}};{replay}'''
        plan.put(sb, assemble(sb_src, sb, STRIP_BYTES))
        plan.edit(site, jump(site, sb, len(expected)),
                  f"i menu page 2: State-2 strip builder for {b['key']}", expected)

    # The f1 item list: a copy of its event tables with every row's callback on a thunk.
    dispatch = list(im.words(header[4], LIST_ROWS))
    thunks, copies = [], []
    for row, (callback, code) in enumerate(LIST):
        thunk = plan.alloc(bytes(THUNK))
        plan.put(thunk, assemble(f'''movs r1,#{code};{c('r12',callback | 1)}{back(f['imenu_choose'])}''', thunk, THUNK))
        thunks.append(thunk)
        events, replaced = [], 0
        for k in range(32):
            quad = list(im.words(dispatch[row] + k * 16, 4))
            if quad[1] == callback | 1:
                quad[1] = thunk | 1
                replaced += 1
            events += quad
            if quad[0] == 0x31E:
                break
        else:
            raise ValueError('Missing stock event terminator')
        if replaced != 3:   # right, touch and OK
            raise ValueError(f'f1 list row {row}: expected the stock callback on three events')
        copies.append(plan.alloc(struct.pack(f'<{len(events)}I', *events)))
    # Our rows: the template row's control and events, with our label, icon, ID and thunk.
    template = controls[LIST_ROW_TEMPLATE * 28:(LIST_ROW_TEMPLATE + 1) * 28]
    rows = {0x1201: b'', 0x3001: b''}
    template_callback = LIST[LIST_ROW_TEMPLATE][0] | 1
    template_events = []
    for k in range(32):
        quad = list(im.words(dispatch[LIST_ROW_TEMPLATE] + k * 16, 4))
        template_events.append(quad)
        if quad[0] == 0x31E:
            break
    for item, ident, image in zip(items, ids, item_images):
        thunk = plan.alloc(bytes(THUNK))
        plan.put(thunk, assemble(f"movs r1,#{item['code']};{back(f['imenu_choose_ext'])}", thunk, THUNK))
        thunks.append(thunk)
        for flags in rows:
            row = bytearray(template)
            struct.pack_into('<I', row, 0, item['slot'])
            struct.pack_into('<I', row, 16, flags)
            struct.pack_into('<2I', row, 20, image, ident)
            rows[flags] += bytes(row)
        events = [w for quad in template_events for w in
                  ([quad[0], thunk | 1, *quad[2:]] if quad[1] == template_callback else quad)]
        copies.append(plan.alloc(struct.pack(f'<{len(events)}I', *events)))
    plan.put(ascii_table, controls + rows[0x1201])
    plan.put(unicode_table, controls + rows[0x3001])
    table = plan.alloc(struct.pack(f'<{len(copies)}I', *copies))
    plan.edit(list_source + 12, struct.pack('<I', ascii_table), 'i menu page 2: f1 item list rows', struct.pack('<I', header[3]))

    plan.edit(list_source + 16, struct.pack('<I', table), 'i menu page 2: f1 item list events', struct.pack('<I', header[4]))

    for name, (site, stock) in (('imenu_build', BUILD), *F1_READS.items()):
        plan.edit(site, jump(site, f[name], len(stock)), f'i menu page 2: {name}', stock)
    for name, (site, stock) in (('imenu_up', UP), ('imenu_down', DOWN), ('imenu_ok', OK),
                                ('imenu_setting_get', SETTING_GET), ('imenu_setting_set', SETTING_SET),
                                ('imenu_draw', DRAW),
                                *((f'imenu_dial{k}', (site, stock)) for k, (site, stock, _) in enumerate(DIALS)),
                                ('imenu_f1_up', F1_UP), ('imenu_f1_down', F1_DOWN), ('imenu_avail', AVAIL),
                                *((('imenu_left', LEFT), ('imenu_right', RIGHT)) if picker else ())):
        plan.edit(site, jump(site, f[name], len(stock)), f'i menu page 2: {name}', stock)
    plan.features['imenu_page2'] = dict(
        slots=[hex(FIRST_KEY), hex(FIRST_KEY + SLOTS - 1)], cursor_key=hex(CURSOR_KEY),
        list_events=hex(table), thunks=[hex(t | 1) for t in thunks],
        items=[dict(key=item['key'], code=hex(item['code']), slot=item['slot'], image=hex(image), control_id=hex(ident),
                    placeholder=hex(item['placeholder'])) for item, image, ident in zip(items, item_images, ids)],
        lookup_entries=hex(entries),
        borrows={b['key']: dict(carrier=hex(b['carrier']), kind=hex(b['kind']), vkey=hex(b['vkey']), bit=b['bit'],
                                descriptor=hex(b['descriptor']), title_entry=hex(b['title_entry']),
                                cell_images=hex(b['cell_images']), images=hex(b['images']),
                                refs=hex(b['refs']), ref_count=b['ref_count'])
                 for b in borrows},
        list_tables=dict(ascii=hex(ascii_table), unicode=hex(unicode_table)),
        functions={k: hex(v | 1) for k, v in f.items()},
        flip='up on the top row / down on the bottom row of the photo i menu and the f1 grid',
        page1_items='extension items on page 1 too (WIM1), the stock setting keeps its item',
        always_available=hex(AVAIL[0]), lut_picker=picker,
        badge=(dict(box=[BADGE_X, BADGE_Y, BADGE_W, BADGE_H], text=['1/2', '2/2']) if overlay else None),
        stock_setting_written=False, camera_verified=False)
