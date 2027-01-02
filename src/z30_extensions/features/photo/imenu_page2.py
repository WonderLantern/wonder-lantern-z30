# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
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
from ...host.date_stamp import FORMATS as DATE_FORMATS, STYLE_MAX as STAMP_STYLE_MAX
from ..menu import images
from ..menu.slots import BLOCKS
from ..menu.text import OUTLINE_STYLE, TextResources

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
DOWN = (0x103DF620, bytes.fromhex('10b54bf082ff0f49'))   # function entry (push {r4,lr}; bl CURRENT; ldr r1,=IMENU)
DOWN_HOOK = (0x103DF626, bytes.fromhex('0f4900244978072908d0'))  # call-free window right after bl CURRENT
DOWN_EQ7 = 0x103DF642
# Cell builder: ldr r0,[r4,#8]; ldr.w r0,[r0,r5,lsl #2]; bl GET
BUILD = (0x1042C76E, bytes.fromhex('a06850f8250039f006f9'))
# f1 grid (page 0x14C) and its item list (0x14D)
F1_CELL = 0xC182E854                    # halfword: the focused f1 cell
F1_MOVE = 0x103D2E5A                    # (cell pointer, delta, wrap)
F1_ICONS = 0x103D301C                   # (page object) redraw the 12 cell icons
ACTIVE_PAGE = 0x1046109A
LOOKUP = 0x103D2CDA                     # item code -> name / icon row
F1_READS = {                            # each window ends right after bl GET (no return-into-patch race)
    'imenu_f1_icons': (0x103D303C, bytes.fromhex('0646a88892f0a0fc')),          # mov r6,r0; ldrh r0,[r5,#4]; bl GET
    'imenu_f1_title': (0x103D2E0A, bytes.fromhex('01eb8000808892f0b8fd')),      # add.w r0,r1,r0,lsl #2; ldrh r0,[r0,#4]; bl GET
    'imenu_f1_mark': (0x103D30A2, bytes.fromhex('01eb8000808892f06cfc')),       # add.w r0,r1,r0,lsl #2; ldrh r0,[r0,#4]; bl GET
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
    dict(key='np3', code=0x56, label='Cloud Color', translations=('云创色彩', '雲創色彩'),
         slot=BLOCKS['np3_root'][0], placeholder=0x0F),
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
OK_HOOK = (0x103DF6C2, bytes.fromhex('0027814600974cf01af8'))   # movs r7,#0; mov sb,r0; str r7,[sp]; bl 0x1042B700
OK_NEXT_CALL = 0x1042B700
# Stock i-menu sub-pages: item -> sub-state -> panel kind; each kind has a descriptor
# {kind, key, key, options -> (option table, count, kind, key), 0, handler} through a RAM
# pointer table. Our items get a copy bound to a virtual key (VKEY_*, group 0xFE: no stock
# property) whose handler is our dial-strip step, never the stock option-list handler: OK on
# any of our cells opens our own State-2 dial strip with our own options (the date stamp's
# formats too; it used to open a lent stock OFF / ON sub-page, which listed the carrier's
# options and could hang).
SUB_DESCRIPTORS = 0xC186FCD8            # kind -> descriptor (scatter RAM)
DESCRIPTOR_WORDS = 8                    # 32 bytes; +0x18 and +0x1C are callbacks (0x1042E28C, 0x1042C56E)
VKEY_STAMP = 0xFE01                     # group 0xFE: no stock property
SETTING_GET = (0x10219F32, bytes.fromhex('10b50446fff7e5ff0028'))   # function entry
SETTING_GET_HOOK = (0x10219F3A, bytes.fromhex('002807d0204640f29a22'))  # cmp r0,#0; beq 0x10219F4E; mov r0,r4; movw r2,#0x29a
SETTING_GET_ZERO = 0x10219F4E
SETTING_GET_CHECK = 0x10219F04
# What the photo grid shows for the carrier item (item index 0x24), all in scatter RAM: the title
# table entry (index, text kind, text) the i-menu title widget picks by the focused item,
# and the cell's (setting value -> image) table. Lent to our item with the descriptor.
TITLE_TABLE, TITLE_ROWS = 0xC1841E98, 38      # 20-byte entries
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
# 12 verified Z30 carriers in preference order (first 10 have GENERIC_HANDLER; non-P1 items first,
# Silent photography 0x21 placed after 0x19/0x0F; P1 items as last-resort fallback). With 12 carriers
# and 12 cells per page (at most 6 extensions + 6 stock), every extension on ANY page is guaranteed
# a free, non-colliding carrier.
CARRIER_POOL = (
    # (code, index, kind, setting)
    (0x0C, 0x22, 0x34, 0x1125),  # Exposure delay mode (GEN)
    (0x1A, 0x24, 0x36, 0x1128),  # Apply settings to live view (GEN)
    (0x06, 0x0B, 0x16, 0x0527),  # Long exposure NR (GEN)
    (0x13, 0x0E, 0x1A, 0x052A),  # Active D-Lighting (GEN)
    (0x19, 0x0D, 0x19, 0x0529),  # High ISO NR (GEN)
    (0x0F, 0x14, 0x21, 0x056C),  # Flash mode (GEN)
    (0x21, 0x1D, 0x2E, 0x057B),  # Silent photography (GEN)
    (0x16, 0x02, 0x06, 0x0505),  # Image size (P1 fallback, GEN)
    (0x1B, 0x0F, 0x1B, 0x052F),  # Picture Control (P1 fallback, GEN)
    (0x00, 0x0C, 0x17, 0x0528),  # Quality / WB (P1 fallback, GEN)
    (0x09, 0x23, 0x35, 0x1126),  # Shutter type (non-GEN)
    (0x0E, 0x12, 0x1F, 0x0566),  # Flash compensation (non-GEN)
)
CARRIER_REC_BYTES = 40                        # 10 words per carrier record
EXT_REC_BYTES = 32                            # 8 words per extension record
# Our items that borrow a stock carrier dynamically from CARRIER_POOL:
STAMP_FORMATS = 1 + len(DATE_FORMATS)  # OFF followed by the persisted format numbers
BORROWS = dict(
    stamp=dict(carrier=0x1A, kind=0x36, setting=0x1128, index=0x24, vkey=0xFE01,
               images=tuple(str(k) for k in range(STAMP_FORMATS))),
    aspect=dict(carrier=0x0C, kind=0x34, setting=0x1125, index=0x22, vkey=0xFE02,
                images=tuple(str(k) for k in range(7))),
    grain=dict(carrier=0x21, kind=0x2E, setting=0x57B, index=0x1D, vkey=0xFE03,
               images=('0', '1', '2')),
    plut=dict(carrier=0x09, kind=0x35, setting=0x1126, index=0x23, vkey=0xFE04,
              images=tuple(str(k) for k in range(17))),
    soft=dict(carrier=0x06, kind=0x16, setting=0x527, index=0x0B, vkey=0xFE05,
              images=('0', '1', '2', '3', '4', '5', '6')),
    skin=dict(carrier=0x13, kind=0x1A, setting=0x52A, index=0x0E, vkey=0xFE06,
              images=('0', '1', '2', '3')),
    np3=dict(carrier=0x0F, kind=0x21, setting=0x56C, index=0x14, vkey=0xFE07,
             images=tuple(str(k) for k in range(17))),
)
# Native State-2 horizontal dial-strip dispatcher (single hook at 0x103DFD66, right after bl 0x1042b65e).
STRIP_DISPATCH = (0x103DFD66, bytes.fromhex('044641f68c0085f00afe'))  # mov r4,r0; movw r0,#0x188c; bl GET
STRIP_DISPATCH_DONE = 0x103DFDC0
# Stock State-2 highlight-change title updater (0x103DF0A0): runs on every D-pad / touch / dial move
# with r7 = highlighted bottom-row index, r6 = top-row index, r4 = stock item kind.
STRIP_MOVE = (0x103DF0CA, bytes.fromhex('202c38d006dc092c35d0'))       # cmp r4,#0x20; beq +0x70; bgt +0xc; cmp r4,#9; beq +0x6a
STRIP_MOVE_DONE = 0x103DF1F0                  # restore display 0 if mode==1 and return from 0x103DF0A0
# State-2 exit (0x103DFE0E): runs on OK / cancel / half-press when leaving the dial strip.
STRIP_EXIT = (0x103DFE0E, bytes.fromhex('70b500212c206ef03afc'))       # push {r4-r6,lr}; movs r1,#0; movs r0,#0x2c; bl 0x1044e68c
STRIP_ENTER = 0x103DD60A                      # (2) enter State 2 dial strip
STRIP_OBJ = 0xC201A288
STRIP_TOP = 0xC2019A5C                        # 20-byte per-bottom-item top-row descriptor array (up to 37 entries)
STRIP_BIND = 0x1042E196
STRIP_CUR_IDX = 0x1042E1C6
STRIP_SET_TYPE = 0x103DFEAC                   # (4) single-row, (3) double-row
STRIP_SET_CBS = 0x103E4886                    # (cb0, cb1, cb2, cb3, cb4)
STRIP_CB2_STOCK = 0x103E043F                  # stock generic cb2: sync STRIP_TOP[0..bot_cnt-1].cur
STRIP_SET_ITEMS = 0x103DFF2E                  # (cnt, u16_ids, 0, 0) single-row
STRIP_SET_ITEMS_2ROW = 0x103DFF4A             # (cnt, 1, u16_ids, STRIP_TOP, 0) double-row
STRIP_REFRESH = 0x104C1002                    # (STRIP_OBJ)
STRIP_REFRESH_DIM = 0x104C0A46                # () refresh top/bottom row dim & highlight state
STRIP_ORIENT = 0x104C194A                     # () -> 2 when portrait
STRIP_DISP_SEL = 0x104C1950                   # (disp: 0=LCD, 2=EVF/HDMI) select strip display container
STRIP_CONT_GET = 0x104C1944                   # () -> State-2 strip container for selected display
STRIP_TITLE_PREP = 0x103DF02C                 # (0) stock strip title prep
STRIP_TITLE_CREATE = 0x103E0026               # (0) create stock State-2 strip title widget on selected display
STRIP_DISP_MODE = 0x1045C3EE                  # () -> 1=LCD, 4=EVF/HDMI
STRIP_LCD_ACTIVE = 0x103DEDDA                 # () -> non-zero when LCD strip should repaint
STRIP_CONT_REPAINT = 0x10454218               # (cont, 0x10453AFD) repaint strip container
STRIP_REPAINT_CB = 0x10453AFD
STRIP_CONSUME = 0x103DFF9E                    # (action: 0 = show, 0x45..0x48 = dial step)
STRIP_ITEMS = ('aspect', 'grain', 'plut', 'stamp', 'soft', 'skin', 'np3')
STEPPED = ()                                  # all 6 items use native State-2 dial strips (single or double row)
GRAIN_STYLES = 3                              # host/film_grain.py STYLES: OFF, FUJI400, HP5
SOFT_MODES = 7                                # 0 OFF, 1..3 White L/M/S, 4..6 Black L/M/S
SKIN_LEVELS = 4                               # 0 OFF, 1 Low, 2 Mid, 3 Strong
from .date_stamp import COLOR_FIELD as STAMP_STYLE_FIELD         # noqa: E402  style word in the stamp state
STAMP_STYLES = STAMP_STYLE_MAX + 1            # 4 colors, then the same 4 with glow
from ...host.photo_lut import SLOTS as _PLUT_SLOTS           # noqa: E402
LUT_SLOTS = len(_PLUT_SLOTS)                  # host/photo_lut.py SLOTS: OFF, LUT 01..16
# The live view re-derives its pipeline tables when the picture settings change: the frame
# loop calls LV_REFRESH(0, LV_SETTINGS) (0x1009DF38), which pushes them through the MIPU
# writer that photo_lut's preview hooks (0x100C93B6). It locks, and does nothing while the
# live view is not running. A LUT changed from the i menu asks for the same refresh and then
# the commit the loop does after it (0x1009DFBA).
from .photo_lut import (ENTRY_NAME, ENTRY_NEXT, ENTRY_PICKER, ENTRY_PICKER_ON,   # noqa: E402  (latch: MIPU 0x1011C15A)
                         ENTRY_PREVIEW, LV_SETTINGS)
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
# so without the card page 1 is stock. BADGE: the page badge is on the screen; BADGE_BOX: the
# 4 x s16 physical (x0, y0_down, x1, y1_down) box actually drawn (so portrait erase clears the
# exact pixels drawn even after VIEW_KIND, NAV_STATE or orientation changes).
PAGE, CODES, TITLE_KIND, STAMP_LAST, LENT, OVERRIDES, BADGE = 0, 4, 16, 20, 24, 28, 40
LENT_CARRIER, STRIP_EXT, EXT_DESCS = 44, 52, 56
BADGE_BOX = 56 + 7 * 48                       # 392: 4 x s16 physical box of last drawn badge
STRIP_DIRTY = BADGE_BOX + 8                   # 400: dirty bits (0=plut, 1=grain, 2=soft, 3=skin, 4=stamp, 5=np3) flushed on State-2 exit
STRIP_TW = STRIP_DIRTY + 4                    # widest LUT strip title width since strip opened (B112 space-padding)
STRIP_CNT = STRIP_TW + 4                      # active bottom-row count in LUT strip (1..17)
STRIP_VALS = STRIP_CNT + 4                    # u8[17] slot numbers in LUT strip (padded to 20 bytes)
STRIP_BOT_IDS = STRIP_VALS + 20               # u16[17] image IDs in LUT strip (padded to 36 bytes)
BADGE_PAGE = STRIP_BOT_IDS + 36               # last drawn page (0/1, or 0xFFFFFFFF after in-grid CLEAR)
BADGE_TIME = BADGE_PAGE + 4                   # MS_CLOCK of last badge draw
STRIP_ORIGINAL = BADGE_TIME + 4               # LUT slot, LUT strength, Cloud slot before preview
# Known extension cells absent from this build are shown as stock. Keep
# their codes separate from the live grid until that particular cell is edited.
HIDDEN2 = STRIP_ORIGINAL + 12
HIDDEN1 = HIDDEN2 + SLOTS
STATE_BYTES = HIDDEN1 + SLOTS
SUCCESS = 0x04370080
STATE_SIZES = dict(imenu_state=64, imenu_save=320, imenu_save1=320, imenu_restore=768)
SIZES = dict(imenu_get=128, imenu_build=160, imenu_lookup=64, imenu_labels=512,
             imenu_choose_ext=128, imenu_ok=512, imenu_ok_stock=32, imenu_setting_get=768, imenu_setting_set=1152,
             imenu_lend=1024, imenu_draw=256, imenu_repoint=64, imenu_cell_step=64,
             imenu_f1_icons=64, imenu_f1_title=256, imenu_f1_mark=64,
             imenu_up_stock=32, imenu_down_stock=64, imenu_up=384, imenu_down=384,
             imenu_f1_up=160, imenu_f1_down=160, imenu_choose=320,
             imenu_avail=128, imenu_avail_stock=32, imenu_left=320, imenu_right=320,
             imenu_left_stock=32, imenu_right_stock=48, imenu_badge=416,
             imenu_badge_erase=256, imenu_badge_clear=256, imenu_strip_title=320,
             imenu_plut_title=96, imenu_plut_text=416,
             imenu_np3_title=96, imenu_np3_text=416,
             imenu_strip_dispatch=2048, imenu_strip_move=256, imenu_strip_exit=320,
             imenu_color_begin=128, imenu_color_restore=192,
             imenu_strip_dial_step=384,
             imenu_strip_cb0=1152, imenu_strip_cb1=640, imenu_strip_cb3=256, imenu_strip_cb4=192)
# The page badge (card builds with the overlay hook): "1/2" / "2/2" right of the i-menu title
# (title clear 88..632 x 228..272), drawn after the stock images while the photo grid shows.
BADGE_X, BADGE_Y, BADGE_W, BADGE_H = 644, 234, 64, 32
VIEW_KIND, TARGET, OSD_TARGET, MENU_VIEW = 0xC18292AC, 0xC1808758, 2, 3
UI_SERVICE_PHASE = 0xC181F6FC
MS_CLOCK, BADGE_REDRAW_MS = 0xC18EB098, 150
PLUT_TITLE_SLOT = BLOCKS['plut_name'][0]        # high slot 287: dynamic LUT name in State-2 strip title
VG_CLEAR = 0x1047797E
# Graphics dispatcher CLEAR call: hook the call-free 12-byte copy right before mov r0,sp; bl VG_CLEAR.
CLEAR_SITE = (0x103BC188, bytes.fromhex('017c8df81810007d8df81900'))
CLEAR_RESUME = 0x103BC19C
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
    for site, stock in (UP, DOWN, DOWN_HOOK, OK, OK_HOOK, BUILD, DRAW, F1_UP, F1_DOWN,
                        SETTING_GET, SETTING_GET_HOOK, SETTING_SET, LEFT, RIGHT, AVAIL,
                        STRIP_DISPATCH, STRIP_MOVE, STRIP_EXIT, CLEAR_SITE,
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
    known = [item['code'] for item in EXTENSIONS]
    allowed = plan.alloc(bitmap(allowed_codes() + known))
    allowed1 = plan.alloc(bitmap(known))
    absent = set(known) - {item['code'] for item in items}
    hidden = plan.alloc(bitmap(absent)) if absent else None
    init_file = f'''mov r0,sp;movs r1,#48;{n(0x10199c40)}
        mvn r0,#0;str r0,[sp,#8];mov r0,sp;{c('r1',path)}{n(0x1033829e)}'''
    codes = {}
    # imenu_state: the block, or 0 before the framework state exists. Never allocates.
    codes['imenu_state'] = f'''push {{r4,lr}};{n(f['get'])}cmp r0,#0;beq done;
        {c('r1',offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    for name, magic, field, shadow in (('imenu_save', MAGIC, CODES, HIDDEN2),
                                       ('imenu_save1', MAGIC1, OVERRIDES, HIDDEN1)):
        merge = f'''add r1,r4,#{shadow};mov r2,sp;movs r3,#{SLOTS};
            merge:ldrb r0,[r1],#1;cmp r0,#0;it ne;strbne r0,[r2];adds r2,#1;subs r3,#1;bne merge;''' if absent else ''
        codes[name] = f'''push {{r4,lr}};sub sp,#24;{n(s['imenu_state'])}mov r4,r0;cmp r4,#0;beq fail;
            ldr r0,[r4,#{field}];str r0,[sp];ldr r0,[r4,#{field + 4}];str r0,[sp,#4];
            ldr r0,[r4,#{field + 8}];str r0,[sp,#8];movs r0,#0;str r0,[sp,#12];
            {merge}{c('r0',magic)}mov r1,sp;{n(f['cfg_write'])}b done;
            fail:movs r0,#0;done:add sp,#24;pop {{r4,pc}};'''
    # Page 2 (WIM2, or the legacy WL-IMENU.CFG), then page 1's extension items (WIM1): each byte 0
    # or a known extension item. Reject corrupt pages before publishing any cells.
    def publish(field, shadow):
        if not absent:
            return ''.join(f'ldr r0,[sp,#{52 + off}];str r0,[r4,#{field + off}];' for off in (0, 4, 8))
        # The live grid already contains the correct per-cell defaults.
        return f'''movs r5,#0;{c('r6', hidden)}
            cell{field}:add r1,sp,#52;ldrb r0,[r1,r5];lsrs r1,r0,#5;ldr r1,[r6,r1,lsl #2];
            and r2,r0,#31;lsrs r1,r1,r2;tst r1,#1;
            add r2,r4,r5;ite ne;strbne r0,[r2,#{shadow}];strbeq r0,[r2,#{field}];
            adds r5,#1;cmp r5,#{SLOTS};bne cell{field};'''

    clear = ''.join(f'str r0,[r4,#{HIDDEN2 + off}];' for off in range(0, 2 * SLOTS, 4)) if absent else ''
    codes['imenu_restore'] = f'''push {{r4-r6,lr}};sub sp,#80;{n(s['imenu_state'])}mov r4,r0;cmp r4,#0;beq out;
        movs r0,#0;{clear}str r0,[r4,#{OVERRIDES}];str r0,[r4,#{OVERRIDES + 4}];str r0,[r4,#{OVERRIDES + 8}];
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
        {publish(CODES, HIDDEN2)}
        b done;
        unopened:ldr r0,[sp,#8];cmp r0,#0;blt done;{n(0x102c89ee)}
        done:{c('r0',MAGIC1)}add r1,sp,#52;{n(f['cfg_read'])}cmp r0,#1;bne out;
        movs r5,#0;{c('r6',allowed1)}
        check1:add r0,sp,#52;ldrb r0,[r0,r5];cmp r0,#0;beq next1;cmp r0,#{CODE_LIMIT - 1};bhi out;
        lsrs r1,r0,#5;ldr r1,[r6,r1,lsl #2];and r0,r0,#31;lsrs r1,r1,r0;lsls r1,r1,#31;beq out;
        next1:adds r5,#1;cmp r5,#{SLOTS};bne check1;
        {publish(OVERRIDES, HIDDEN1)}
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


def strip_title_code(text_bind):
    # imenu_strip_title(r0=slot): bind the State-2 dial-strip title widget on both LCD (disp 0)
    # and EVF/HDMI (disp 2) strip containers (0x104C1950 / 0x104C1944, matching Z30 stock
    # 0x103DF0EA..0x103DF1FE and Z5 imenu_strip_title) and repaint only the active display's
    # container via stock 0x10454218(cont, 0x10453AFD).
    return f'''push {{r4-r10,lr}};mov r6,r0;
        {n(STRIP_DISP_MODE)}mov r9,r0;
        movs r0,#0;{n(STRIP_TITLE_PREP)}
        {c('r10', IMENU)}movs r7,#0;
        st_loop:lsls r0,r7,#1;{n(STRIP_DISP_SEL)}{n(STRIP_CONT_GET)}mov r8,r0;cmp r8,#0;beq st_next;
        ldr r0,[r10,#0x94];cmp r0,#1;beq st_port;
        cmp r7,#0;ite eq;ldreq r0,[r10,#0x14];ldrne r0,[r10,#0x18];b st_find;
        st_port:movw r0,#0x911;
        st_find:mov r1,r8;{n(FIND_CONTROL)}cmp r0,#0;beq st_next;mov r4,r0;
        movs r1,#0;movs r2,#0;{n(WIDGET_SET)}
        mov r0,r4;mov r1,r6;{n(text_bind)}
        movs r1,#1;str r1,[r4,#0x28];str r1,[r4,#0x44];
        cmp r7,#0;bne st_p1;
        cmp r9,#1;beq st_paint;{n(STRIP_LCD_ACTIVE)}cmp r0,#0;beq st_next;b st_paint;
        st_p1:cmp r9,#4;bne st_next;
        st_paint:mov r0,r8;{c('r1', STRIP_REPAINT_CB)}{n(STRIP_CONT_REPAINT)}
        st_next:adds r7,#1;cmp r7,#2;blo st_loop;
        cmp r9,#1;bne st_done;movs r0,#0;{n(STRIP_DISP_SEL)}
        st_done:pop {{r4-r10,pc}};'''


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
    text, text_ascii, text_bind = (int(framework[k], 16) & ~1 for k in ('text', 'text_ascii', 'text_bind'))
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
    # Dynamic carrier pool (CARRIER_POOL): collect stock descriptors, titles, and scatter-RAM refs
    # for all 12 verified carriers so imenu_lend can assign any free carrier on the active page.
    providers = dict(stamp=plan.features.get('date_stamp_control'), aspect=plan.features.get('aspect_profiles'),
                     grain=plan.features.get('film_grain_control'), plut=plan.features.get('photo_lut_control'),
                     soft=plan.features.get('soft_focus_control'), skin=plan.features.get('skin_soften_control'),
                     np3=plan.features.get('cloud_np3_control'))
    scatter = im.read(SCATTER_RAM, SCATTER_BYTES)
    carriers = []
    for c_code, c_idx, c_kind, c_set in CARRIER_POOL:
        slot_addr = SUB_DESCRIPTORS + c_kind * 4
        stock_desc = im.words(slot_addr, 1)[0]
        dw = list(im.words(stock_desc, DESCRIPTOR_WORDS))
        if dw[:3] != [c_kind, c_set, c_set]:
            raise ValueError(f'Unexpected carrier {c_code:#x} sub-page descriptor')
        opts = im.words(dw[3], 4)
        if opts[2:] != (c_kind, c_set):
            raise ValueError(f'Unexpected carrier {c_code:#x} options')
        t_entry = next(TITLE_TABLE + k * 20 for k in range(TITLE_ROWS)
                       if im.words(TITLE_TABLE + k * 20, 1)[0] == c_idx)
        st = im.words(t_entry, 3)
        if st[1] != STOCK_TITLE_KIND:
            raise ValueError(f'Unexpected carrier {c_code:#x} title')
        tbl, cnt = next(im.words(CELL_IMAGES + k * 12 + 4, 2) for k in range(38)
                        if im.words(CELL_IMAGES + k * 12, 1)[0] == c_idx)
        sig, refs = im.read(tbl, cnt * 20), []
        for copy in range(SCATTER_RAM, SCATTER_RAM + SCATTER_BYTES - len(sig), 4):
            if scatter[copy - SCATTER_RAM:copy - SCATTER_RAM + len(sig)] != sig:
                continue
            for ref in range(SCATTER_RAM, SCATTER_RAM + SCATTER_BYTES - 8, 4):
                if struct.unpack_from('<2I', scatter, ref - SCATTER_RAM) == (copy, cnt):
                    refs.append((ref, copy, cnt))
        if not refs or tbl not in {copy for _, copy, _ in refs}:
            raise ValueError(f'Unexpected carrier {c_code:#x} image widgets')
        refs_addr = plan.alloc(b''.join(struct.pack('<3I', *r) for r in refs))
        carriers.append(dict(code=c_code, index=c_idx, kind=c_kind, slot_address=slot_addr,
                             stock_descriptor=stock_desc, title_entry=t_entry, stock_title=st,
                             refs=refs_addr, ref_count=len(refs),
                             flags=1 if dw[5] == GENERIC_HANDLER else 0))
    carrier_tbl = plan.alloc(b''.join(
        struct.pack('<10I', cr['code'], cr['index'], cr['kind'], cr['slot_address'],
                    cr['stock_descriptor'], cr['title_entry'], cr['stock_title'][2],
                    cr['refs'], cr['ref_count'], cr['flags'])
        for cr in carriers))
    carrier_by_code = {cr['code']: cr for cr in carriers}

    borrows = []
    ext_recs = [struct.pack('<8I', 0, 0, 0, 0, 0, 0, 0, 0)] * len(EXTENSIONS)
    for item in (item for item in items if item['key'] in BORROWS and providers[item['key']]):
        ext_idx = item['code'] - FIRST_EXTENSION
        b = dict(BORROWS[item['key']], key=item['key'], code=item['code'], slot=item['slot'],
                 bit=1 << ext_idx, ext_idx=ext_idx)
        cr = carrier_by_code[b['carrier']]
        b.update(slot_address=cr['slot_address'], stock_descriptor=cr['stock_descriptor'],
                 title_entry=cr['title_entry'], stock_title=cr['stock_title'],
                 refs=cr['refs'], ref_count=cr['ref_count'])
        values = LUT_SLOTS if item['key'] in ('plut', 'np3') else len(b['images'])
        b['option_table'] = plan.alloc(b''.join(struct.pack('<2I', k, k) for k in range(values)))
        names = [f"{item['key']}_{suffix}" for suffix in b['images']]
        b['images'] = images.register(plan, [(icon_file(name), images.MASK) for name in names])
        b['cell_images'] = plan.alloc(b''.join(struct.pack('<5I', k, 0, b['images'] + min(k, len(names) - 1), 0, 0)
                                               for k in range(values)))
        b['count'] = values
        b['strip_ids'] = plan.alloc(struct.pack(f'<{values}H', *(b['images'] + min(k, len(names) - 1) for k in range(values))))
        # Register double-row strip secondary icon arrays.
        if item['key'] == 'grain':
            lv_first = images.register(plan, [(icon_file(f'grain_lv_{k}'), images.MASK) for k in range(6)])
            b['bot_ids'] = plan.alloc(struct.pack('<6H', *(lv_first + k for k in range(6))))
            b['top_ids'] = b['strip_ids']  # OFF / FUJI / HP5
        elif item['key'] == 'stamp':
            st_first = images.register(plan, [(icon_file(f'stamp_st_{k}'), images.MASK) for k in range(STAMP_STYLES)])
            b['top_ids'] = plan.alloc(struct.pack(f'<{STAMP_STYLES}H', *(st_first + k for k in range(STAMP_STYLES))))
            b['bot_ids'] = b['strip_ids']  # OFF + all formats
        elif item['key'] == 'soft':
            st_first = images.register(plan, [(icon_file(f'soft_st_{k}'), images.MASK) for k in range(3)])
            lv_first = images.register(plan, [(icon_file(f'soft_lv_{k}'), images.MASK) for k in range(3)])
            b['top_ids'] = plan.alloc(struct.pack('<3H', *(st_first + k for k in range(3))))
            b['bot_ids'] = plan.alloc(struct.pack('<3H', *(lv_first + k for k in range(3))))
        elif item['key'] == 'plut':
            str_first = images.register(plan, [(icon_file(f'plut_str_{k}'), images.MASK) for k in range(4)])
            b['top_ids'] = plan.alloc(struct.pack('<4H', *(str_first + k for k in range(4))))
            b['bot_ids'] = b['strip_ids']  # OFF, 1..16
        handler = f['imenu_strip_dial_step'] | 1
        need_gen = 0
        # The LUT cell's title (grid focus and the dial strip) is the dynamic LUT name slot, so
        # every stock redraw of the title shows "NN <name>" (imenu_plut_text keeps it current).
        title_slot = (PLUT_TITLE_SLOT if item['key'] == 'plut' and 'core_cell' in providers['plut']
                      else b['slot'])
        ext_recs[ext_idx] = struct.pack('<8I', b['code'], title_slot, b['vkey'], b['cell_images'],
                                        b['count'], b['option_table'], handler, need_gen)
        borrows.append(b)
    ext_tbl = plan.alloc(b''.join(ext_recs))
    by_key = {b['key']: b for b in borrows}
    # Picker is superseded by native double-row State-2 dial strip for Photo LUT.
    plut_control = providers.get('plut') or {}
    plut_core_cell = int(plut_control['core_cell'], 16) if 'plut' in by_key and 'core_cell' in plut_control else 0
    np3_control = providers.get('np3') or {}
    np3_core_cell = int(np3_control['core_cell'], 16) if 'np3' in by_key and 'core_cell' in np3_control else 0
    picker = False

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
    restore_descriptor = (
        f"cmp r5,#0;bne lent;ldr r0,[r4,#8];{c('r1',PHOTO_KEYS)}cmp r0,r1;"
        f"ite eq;moveq r0,#1;movne r0,#0;{fn('imenu_lend')}lent:"
        if borrows else ''
    )
    codes = {}
    # imenu_get(key): GET, except a slot key: page 2's item while page 2 is shown, on page 1 the
    # cell's extension item when it has one.
    codes['imenu_get'] = f'''push {{r4-r6,lr}};mov r4,r0;movw r1,#{FIRST_KEY};subs r5,r4,r1;cmp r5,#{SLOTS - 1};bhi stock;
        {fn('imenu_state')}cmp r0,#0;beq stock;ldr r1,[r0,#{PAGE}];cmp r1,#1;bne page1;
        adds r0,#{CODES};ldrb r0,[r0,r5];pop {{r4-r6,pc}};
        page1:adds r0,#{OVERRIDES};ldrb r0,[r0,r5];cmp r0,#0;beq stock;pop {{r4-r6,pc}};
        stock:mov r0,r4;{n(GET)}pop {{r4-r6,pc}};'''
    # The live i-menu builder: our items resolve to their dynamically assigned free carrier code.
    codes['imenu_build'] = f'''{restore_descriptor}ldr r0,[r4,#8];ldr.w r0,[r0,r5,lsl #2];{fn('imenu_get')}
        subs r1,r0,#{FIRST_EXTENSION};cmp r1,#{len(EXTENSIONS) - 1};bhi go;
        push {{r1}};{fn('imenu_state')}pop {{r1}};cmp r0,#0;beq fb;
        adds r0,#{LENT_CARRIER};ldrb r2,[r0,r1];cmp r2,#0;beq fb;
        subs r2,#1;movs r3,#{CARRIER_REC_BYTES};mul r2,r2,r3;{c('r0',carrier_tbl)}ldr r0,[r0,r2];b go;
        fb:{c('r2',placeholders)}ldrb r0,[r2,r1];
        go:{back(BUILD[0] + 10)}'''
    # imenu_lookup(code): the stock item row (code, name text, image, list rows), or ours.
    codes['imenu_lookup'] = f'''push {{r4,lr}};mov r4,r0;{c('r1',entries)}movs r2,#{max(len(items), 1)};
        loop:ldr r3,[r1];cmp r3,r4;beq found;adds r1,#16;subs r2,#1;bne loop;
        mov r0,r4;pop {{r4,lr}};{back(LOOKUP)}
        found:mov r0,r1;pop {{r4,pc}};'''
    codes['imenu_f1_icons'] = f'''mov r6,r0;ldrh r0,[r5,#4];{fn('imenu_get')}{fn('imenu_lookup')}{back(0x103D3048)}'''
    codes['imenu_f1_mark'] = f'''add.w r0,r1,r0,lsl #2;ldrh r0,[r0,#4];{fn('imenu_get')}{fn('imenu_lookup')}{back(0x103D30B0)}'''
    # The f1 grid title: the whole rest of 0x103D2DE4 (r5 = page; r4-r6 saved by it). Our
    # items bind the title widget to their text slot; a stock item afterwards gets the
    # widget's own kind back.
    codes['imenu_f1_title'] = f'''add.w r0,r1,r0,lsl #2;push {{r0,r1}};{fn('imenu_labels')}pop {{r0,r1}};ldrh r0,[r0,#4];{fn('imenu_get')}{fn('imenu_lookup')}mov r6,r0;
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
    # opening and on every move) and on every live i-menu grid build (imenu_lend).
    # In the live i-menu (VIEW_KIND == MENU_VIEW), use OUTLINE_STYLE (101 / CJK 89) so our
    # item titles have the same 2px black outline as stock titles; in the f1 menu keep style 0.
    put_labels = ''.join(f"{c('r0',record)}movw r1,#{item['slot']};mov r2,r5;{n(text)}"
                         for item, record in zip(items, records))
    codes['imenu_labels'] = f'''push {{r4,r5,lr}};
        movs r5,#0;{c('r0',VIEW_KIND)}ldrb r0,[r0];cmp r0,#{MENU_VIEW};it eq;moveq r5,#{OUTLINE_STYLE};
        {put_labels}
        {c('r0',LANGUAGE_KEY)}{n(GET)}cmp r0,#{SIMPLIFIED};beq uni;cmp r0,#{TRADITIONAL};beq uni;
        {c('r1',ascii_table)}b put;uni:{c('r1',unicode_table)}
        put:{c('r4',list_header)}str r1,[r4,#12];
        movs r1,#{LIST_ROWS + len(items)};strh r1,[r4,#20];pop {{r4,r5,pc}};'''
    # One of our list rows: on page 2 the item goes to page 2, on page 1 it becomes the cell's
    # extension item (the stock setting keeps its item); no stock call.
    codes['imenu_choose_ext'] = f'''push {{r4,lr}};mov r4,r1;
        {fn('imenu_state')}cmp r0,#0;beq ret;
        {c('r2',F1_CELL)}ldrsh.w r2,[r2];cmp r2,#{SLOTS - 1};it hi;movhi r2,#0;
        ldr r1,[r0,#{PAGE}];cmp r1,#1;bne page1;
        add r0,r2;movs r1,#0;strb r1,[r0,#{HIDDEN2}];strb r4,[r0,#{CODES}];dmb ish;{fn('imenu_save')}b ret;
        page1:add r0,r2;movs r1,#0;strb r1,[r0,#{HIDDEN1}];strb r4,[r0,#{OVERRIDES}];dmb ish;{fn('imenu_save1')}
        ret:movs r0,#1;pop {{r4,pc}};'''
    # The stock up / down handlers, replayed (the literal as a constant).
    codes['imenu_up_stock'] = f'''{c('r0',IMENU)}push {{r4,lr}};movs r4,#0;ldrb r0,[r0,#1];{back(UP[0] + 8)}'''
    codes['imenu_down_stock'] = f'''push {{r4,lr}};{n(CURRENT)}{c('r1',IMENU)}movs r4,#0;ldrb r1,[r1,#1];
        cmp r1,#7;beq d_eq7;{back(DOWN_HOOK[0] + len(DOWN_HOOK[1]))}d_eq7:{back(DOWN_EQ7)}'''
    for name, edge, step in (('imenu_up', 'bhs', 'adds r1,r5,#6'), ('imenu_down', 'blo', 'subs r1,r5,#6')):
        # The stock handler first; a flip only when it left the cursor on the edge row of
        # the photo grid (in the portrait 4x3 layout the stock-hooked move always wraps).
        # imenu_down enters at DOWN_HOOK (0x103DF626) where push {r4,lr} already ran.
        if name == 'imenu_down':
            enter_f, ret_f, tail_f = 'push {r5-r8};', 'pop {r5-r8};pop {r4,pc};', 'pop {r5-r8};pop {r4,lr};'
        else:
            enter_f, ret_f, tail_f = 'push {r4-r7,lr};sub sp,#4;', 'add sp,#4;pop {r4-r7,pc};', 'add sp,#4;pop {r4-r7,lr};'
        close = (f"{picker_on('no_picker')}mvn r0,#0;{core(ENTRY_PICKER)}{refresh}movs r0,#0;{ret_f}"
                 f"no_picker:" if picker else '')
        codes[name] = f'''{enter_f}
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
            out:mov r0,r6;{ret_f}
            plain:{tail_f}{back(f[name + '_stock'])}'''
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
        add r0,r2;ldrb r1,[r0,#{OVERRIDES}];ldrb r2,[r0,#{HIDDEN1}];orrs r1,r2;beq plain;
        movs r1,#0;strb r1,[r0,#{HIDDEN1}];strb r1,[r0,#{OVERRIDES}];dmb ish;{fn('imenu_save1')}
        b plain;
        page2:
        {c('r6',F1_CELL)}ldrsh.w r6,[r6];cmp r6,#{SLOTS - 1};it hi;movhi r6,#0;
        movw r0,#{FIRST_KEY};add r0,r6;{n(GET)}str r0,[sp];
        mov r0,r7;blx r5;mov r7,r0;
        movw r0,#{FIRST_KEY};add r0,r6;ldr r1,[sp];{n(SET)}
        {fn('imenu_state')}cmp r0,#0;beq ret;add r0,r6;movs r1,#0;strb r1,[r0,#{HIDDEN2}];
        strb r4,[r0,#{CODES}];dmb ish;{fn('imenu_save')}
        ret:mov r0,r7;add sp,#4;pop {{r4-r7,pc}};
        plain:mov r0,r7;mov r12,r5;add sp,#4;pop {{r4-r7,lr}};bx r12;'''
    # Dynamic carrier lending: runs on every photo grid build (r5 == 0). Restores any previously
    # lent carriers, scans the 12 cells on the active page, and assigns each extension item a
    # completely unused carrier from CARRIER_POOL (never colliding with stock items on that page).
    plut_lend_text = ''
    if 'plut' in by_key and plut_core_cell:
        plut_get_fn = int(providers['plut']['functions']['plut_get'], 16) & ~1
        plut_lend_text = (f"ldr r0,[r7,#{LENT}];tst r0,#{by_key['plut']['bit']};beq lend_out;"
                          f"{n(plut_get_fn)}movs r1,#0;cmp r0,#0;beq pl_txt;ldr r1,[r0];"
                          f"pl_txt:mov r0,r1;{fn('imenu_plut_text')}")
    if borrows:
        n_car = len(carriers)
        # The grid title of a lent cell reads our text slot (kind 2 ASCII / 3 Unicode by the
        # language), so the labels are written here, on every photo grid build: after power-on
        # (page 1 can hold our items; no flip has written them yet) and after a language change.
        codes['imenu_lend'] = f'''push {{r4-r11,lr}};sub sp,#12;str r0,[sp,#4];{fn('imenu_state')}mov r7,r0;cmp r7,#0;beq lend_out;
            movs r4,#0;
            rst_lp:add r0,r7,#{LENT_CARRIER};ldrb r1,[r0,r4];cmp r1,#0;beq rst_nx;
            movs r2,#0;strb r2,[r0,r4];subs r1,#1;movs r2,#{CARRIER_REC_BYTES};mul r1,r1,r2;
            {c('r8',carrier_tbl)}add r8,r8,r1;
            ldr r0,[r8,#12];ldr r1,[r8,#16];str r1,[r0];
            ldr r0,[r8,#20];movs r1,#{STOCK_TITLE_KIND};ldr r2,[r8,#24];str r1,[r0,#4];str r2,[r0,#8];
            ldr r0,[r8,#28];ldr r1,[r8,#32];movs r2,#0;movs r3,#0;{fn('imenu_repoint')}
            rst_nx:adds r4,#1;cmp r4,#{len(EXTENSIONS)};blo rst_lp;
            movs r0,#0;str r0,[r7,#{LENT}];
            ldr r0,[sp,#4];cmp r0,#0;beq lend_restore_only;
            {fn('imenu_labels')}
            movs r5,#0;movs r6,#0;movs r4,#0;
            sc_lp:movw r0,#{FIRST_KEY};add r0,r4;{fn('imenu_get')}mov r2,r0;
            subs r1,r2,#{FIRST_EXTENSION};cmp r1,#{len(EXTENSIONS) - 1};bhi sc_st;
            lsls r0,r1,#5;{c('r3',ext_tbl)}ldr r0,[r3,r0];cmp r0,#0;beq sc_nx;
            movs r0,#1;lsls r0,r0,r1;orr r5,r5,r0;b sc_nx;
            sc_st:movs r1,#0;{c('r3',carrier_tbl)}
            sc_cl:ldr r0,[r3];cmp r0,r2;beq sc_hit;adds r3,#{CARRIER_REC_BYTES};adds r1,#1;cmp r1,#{n_car};blo sc_cl;b sc_nx;
            sc_hit:movs r0,#1;lsls r0,r0,r1;orr r6,r6,r0;
            sc_nx:adds r4,#1;cmp r4,#{SLOTS};blo sc_lp;
            cmp r5,#0;beq lend_done;
            {c('r0',LANGUAGE_KEY)}{n(GET)}movs r1,#2;cmp r0,#{SIMPLIFIED};it eq;moveq r1,#3;
            cmp r0,#{TRADITIONAL};it eq;moveq r1,#3;str r1,[sp,#8];
            movs r4,#0;
            as_lp:movs r0,#1;lsls r0,r0,r4;tst r5,r0;beq as_nx;
            lsls r1,r4,#5;{c('r9',ext_tbl)}add r9,r9,r1;
            movs r10,#0;
            as_ci:movs r0,#1;lsls r0,r0,r10;tst r6,r0;bne as_cin;
            movs r1,#{CARRIER_REC_BYTES};mul r1,r10,r1;{c('r8',carrier_tbl)}add r8,r8,r1;
            ldr r0,[r9,#28];cmp r0,#0;beq as_ok;ldr r1,[r8,#36];tst r1,#1;beq as_cin;
            as_ok:movs r0,#1;lsls r0,r0,r10;orr r6,r6,r0;
            ldr r0,[r7,#{LENT}];movs r1,#1;lsls r1,r1,r4;orr r0,r0,r1;str r0,[r7,#{LENT}];
            add r0,r7,#{LENT_CARRIER};add r1,r10,#1;strb r1,[r0,r4];
            movs r1,#48;mul r1,r4,r1;add r11,r7,#{EXT_DESCS};add r11,r11,r1;
            ldr r0,[r8,#16];movs r1,#0;
            as_cp:ldr r2,[r0,r1];str r2,[r11,r1];adds r1,#4;cmp r1,#32;blo as_cp;
            ldr r0,[r8,#8];str r0,[r11,#0];
            ldr r1,[r9,#8];str r1,[r11,#4];str r1,[r11,#8];
            add r2,r11,#32;str r2,[r11,#12];
            ldr r3,[r9,#20];str r3,[r2,#0];
            ldr r3,[r9,#16];str r3,[r2,#4];
            str r0,[r2,#8];str r1,[r2,#12];
            ldr r3,[r9,#24];str r3,[r11,#20];
            movs r3,#0;str r3,[r11,#28];
            ldr r0,[r8,#12];str r11,[r0];
            ldr r0,[r8,#20];ldr r1,[sp,#8];ldr r2,[r9,#4];str r1,[r0,#4];str r2,[r0,#8];
            ldr r0,[r8,#28];ldr r1,[r8,#32];ldr r2,[r9,#12];ldr r3,[r9,#16];{fn('imenu_repoint')}
            b as_nx;
            as_cin:add r10,r10,#1;cmp r10,#{n_car};blo as_ci;
            as_nx:adds r4,#1;cmp r4,#{len(EXTENSIONS)};blo as_lp;
            lend_done:dmb ish;{plut_lend_text}
            lend_out:add sp,#12;pop {{r4-r11,pc}};
            lend_restore_only:dmb ish;b lend_out;'''
    else:
        codes['imenu_lend'] = 'bx lr;'
    # imenu_repoint(refs, n, ours, count): each (widget, stock table, stock count) gets ours, or
    # its stock table back when ours is 0.
    codes['imenu_repoint'] = '''push {r4-r6,lr};cmp r1,#0;beq done;
        loop:ldr r4,[r0];cmp r2,#0;bne mine;ldr r5,[r0,#4];ldr r6,[r0,#8];b put;
        mine:mov r5,r2;mov r6,r3;put:str r5,[r4];str r6,[r4,#4];adds r0,#12;subs r1,#1;bne loop;
        done:pop {r4-r6,pc};'''
    # The grid draw loop (r3 item index, r5 the cell widget): match against dynamically lent carriers.
    draw_tail = f"ldr.w r1,[fp,#0x6c];mov r7,fp;ldr.w r0,[fp,#4];{back(DRAW[0] + 10)}"
    if borrows:
        codes['imenu_draw'] = f'''cmp r5,#0;beq go;push {{r0-r4,r6-r7,lr}};mov r6,r3;{fn('imenu_state')}
            cmp r0,#0;beq dr_done;mov r7,r0;movs r4,#0;
            dr_lp:add r0,r7,#{LENT_CARRIER};ldrb r1,[r0,r4];cmp r1,#0;beq dr_nx;
            subs r1,#1;movs r2,#{CARRIER_REC_BYTES};mul r1,r1,r2;{c('r0',carrier_tbl)}add r0,r0,r1;
            ldr r1,[r0,#4];cmp r1,r6;bne dr_nx;
            lsls r1,r4,#5;{c('r0',ext_tbl)}add r0,r0,r1;ldr r1,[r0,#12];str r1,[r5,#4];ldr r1,[r0,#16];str r1,[r5,#8];b dr_done;
            dr_nx:adds r4,#1;cmp r4,#{len(EXTENSIONS)};blo dr_lp;
            dr_done:pop {{r0-r4,r6-r7,lr}};
            go:{draw_tail}'''
    else:
        codes['imenu_draw'] = draw_tail
    # OK on the photo grid (either page): our items open the native State-2 dial strip directly.
    stamp_b = by_key.get('stamp')
    stripped = [b for b in borrows if b['key'] in STRIP_ITEMS]
    fns = {key: {k: int(v, 16) & ~1 for k, v in providers[key]['functions'].items()} for key in by_key}
    strip_ok_case = (
        ''.join(f"cmp r4,#{b['code']};beq open_strip;" for b in stripped)
        + (f"b no_strip;open_strip:{n(ensure)}{c('r1',IMENU)}movs r0,#0;str r0,[r1,#0x3c];"
           f"movs r0,#2;{n(STRIP_ENTER)}movs r0,#0;pop.w {{r1-r9,pc}};no_strip:" if stripped else '')
    )
    codes['imenu_cell_step'] = 'movs r0,#0;bx lr;'
    codes['imenu_ok'] = f'''movs r7,#0;mov sb,r0;str r7,[sp];
        {c('r0',IMENU)}ldrb r0,[r0,#1];cmp r0,#0;bne stock_ok;
        cmp r5,#{SLOTS - 1};bhi stock_ok;movw r0,#{FIRST_KEY};add r0,r5;{fn('imenu_get')}mov r4,r0;
        {strip_ok_case}
        stock_ok:{n(OK_NEXT_CALL)}{back(OK_HOOK[0] + len(OK_HOOK[1]))}'''
    # The stock setting read / write, with our virtual keys answered from the features' state.
    # imenu_setting_get enters at SETTING_GET_HOOK (0x10219F3A), where push {r4,lr} already ran.
    get_cases = set_cases = ''
    if stamp_b:
        stamp = fns['stamp']
        # Writing a format selects it and saves, as the date stamp page does.
        get_cases += f'''movw r12,#{stamp_b['vkey']};cmp r0,r12;bne g_stamp;
            {n(stamp['stamp_get'])}cmp r0,#0;beq g_stamp_got;ldr r0,[r0];
            cmp r0,#{STAMP_FORMATS - 1};it hi;movhi r0,#0;
            g_stamp_got:pop {{r4,pc}};g_stamp:'''
        set_cases += f'''movw r12,#{stamp_b['vkey']};cmp r2,r12;bne s_stamp;
            push {{r4-r6,lr}};mov r6,r1;cmp r6,#{STAMP_FORMATS - 1};bhi s_stamp_done;{n(ensure)}{n(stamp['stamp_get'])}
            cmp r0,#0;beq s_stamp_done;str r6,[r0];dmb ish;{n(stamp['stamp_save'])}
            s_stamp_done:movs r0,#1;pop {{r4-r6,pc}};s_stamp:'''
    if 'aspect' in by_key:
        # The selected profile (0 OFF .. 6); writing one selects it like the aspect page.
        get_cases += f'''movw r12,#{by_key['aspect']['vkey']};cmp r0,r12;bne g_aspect;
            {n(fns['aspect']['aspect_get'])}cmp r0,#0;beq g_aspect_got;ldr r0,[r0];
            g_aspect_got:pop {{r4,pc}};g_aspect:'''
        set_cases += f'''movw r12,#{by_key['aspect']['vkey']};cmp r2,r12;bne s_aspect;
            push {{r4,lr}};mov r4,r1;{n(ensure)}mov r0,r4;{n(fns['aspect']['aspect_select'])}movs r0,#1;pop {{r4,pc}};s_aspect:'''
    if 'grain' in by_key:
        # The style (0 OFF, 1 FUJI400, 2 HP5); writing one sets it and saves, as the page does.
        get_cases += f'''movw r12,#{by_key['grain']['vkey']};cmp r0,r12;bne g_grain;
            {n(fns['grain']['grain_get'])}cmp r0,#0;beq g_grain_got;ldr r0,[r0];
            g_grain_got:pop {{r4,pc}};g_grain:'''
        set_cases += f'''movw r12,#{by_key['grain']['vkey']};cmp r2,r12;bne s_grain;
            push {{r4-r6,lr}};mov r6,r1;cmp r6,#{GRAIN_STYLES - 1};bhi s_grain_done;{n(ensure)}{n(fns['grain']['grain_get'])}
            cmp r0,#0;beq s_grain_done;str r6,[r0];dmb ish;{n(fns['grain']['grain_save'])}
            s_grain_done:movs r0,#1;pop {{r4-r6,pc}};s_grain:'''
    if 'plut' in by_key:
        # The selected slot (0 OFF, 1..4); writing one selects it like the LUT page.
        get_cases += f'''movw r12,#{by_key['plut']['vkey']};cmp r0,r12;bne g_plut;
            {n(fns['plut']['plut_get'])}cmp r0,#0;beq g_plut_got;ldr r0,[r0];
            g_plut_got:pop {{r4,pc}};g_plut:'''
        set_cases += f'''movw r12,#{by_key['plut']['vkey']};cmp r2,r12;bne s_plut;
            push {{r4,lr}};mov r4,r1;{n(ensure)}mov r0,r4;{n(fns['plut']['plut_select'])}
            cbz r0,s_plut_done;mov r0,r4;{fn('imenu_plut_title')}movs r0,#1;s_plut_done:pop {{r4,pc}};s_plut:'''
    if 'soft' in by_key:
        # Combined soft mode (0 OFF, 1..3 White L/M/S, 4..6 Black L/M/S).
        get_cases += f'''movw r12,#{by_key['soft']['vkey']};cmp r0,r12;bne g_soft;
            {n(fns['soft']['soft_get'])}cmp r0,#0;beq g_soft_got;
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
            {n(fns['skin']['skin_get'])}cmp r0,#0;beq g_skin_got;ldr r0,[r0];
            g_skin_got:pop {{r4,pc}};g_skin:'''
        set_cases += f'''movw r12,#{by_key['skin']['vkey']};cmp r2,r12;bne s_skin;
            push {{r4-r6,lr}};mov r6,r1;cmp r6,#{SKIN_LEVELS - 1};bhi s_skin_done;{n(ensure)}{n(fns['skin']['skin_get'])}
            cmp r0,#0;beq s_skin_done;str r6,[r0];dmb ish;{n(fns['skin']['skin_save'])}
            s_skin_done:movs r0,#1;pop {{r4-r6,pc}};s_skin:'''
    if 'np3' in by_key:
        get_cases += f'''movw r12,#{by_key['np3']['vkey']};cmp r0,r12;bne g_np3;
            {n(fns['np3']['np3_get'])}cmp r0,#0;beq g_np3_got;ldr r0,[r0];
            g_np3_got:pop {{r4,pc}};g_np3:'''
        set_cases += f'''movw r12,#{by_key['np3']['vkey']};cmp r2,r12;bne s_np3;
            push {{r4,lr}};mov r4,r1;{n(ensure)}mov r0,r4;{n(fns['np3']['np3_select'])}
            cbz r0,s_np3_done;mov r0,r4;{fn('imenu_np3_title')}movs r0,#1;s_np3_done:pop {{r4,pc}};s_np3:'''
    codes['imenu_setting_get'] = f'''mov r3,r0;mov r0,r4;{get_cases}cmp r3,#0;beq sg_zero;mov r0,r4;movw r2,#0x29a;
        {back(SETTING_GET_HOOK[0] + len(SETTING_GET_HOOK[1]))}sg_zero:{back(SETTING_GET_ZERO)}'''
    codes['imenu_setting_set'] = f'''uxth r2,r0;{set_cases}push.w {{r4-r8,lr}};movs r7,#0;mov r5,r0;uxth r0,r0;{back(SETTING_SET[0] + 10)}'''
    codes['imenu_ok_stock'] = 'bx lr;'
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
        # The page badge, from the overlay draw hook (after every stock image draw) and cleared
        # on any stock CLEAR too: shown only while the photo i-menu grid is active (view 3,
        # IMENU[0]==0 State 0 grid, IMENU[1]==0 photo, NAV_STATE==0). We record the actual
        # physical box [sp+0x18..0x1E] after VG_IMAGE (which portrait_image rewrites in place)
        # and erase that exact box with portrait R_BYPASS=1 so it never lingers in portrait mode,
        # on State-2 dial strips, or when closing the i-menu without a subsequent VG_IMAGE.
        from ..card.ready_banner import descriptor as vg_descriptor, PIXEL_ALIGN
        from .photo_lut import VG_IMAGE, VG_RECT, VG_GETI, VG_SETI, VG_BLEND, VG_BLEND_SRC
        badge_descriptors = []
        for page in (1, 2):
            plan.alloc(bytes((-plan.address) % PIXEL_ALIGN))
            pixels = plan.alloc(badge_pixels(im, page))
            badge_descriptors.append(plan.alloc(vg_descriptor(pixels, BADGE_W, BADGE_H, BADGE_X, BADGE_Y)))
        portrait_ctrl = plan.features.get('portrait_ui_control')
        if portrait_ctrl:
            p_get = int(portrait_ctrl['functions']['portrait_get'], 16) & ~1
            bypass_on = f'{n(p_get)}mov r5,r0;cbz r0,byp_on;ldr r1,[r5,#12];str r1,[sp,#0x20];movs r1,#1;str r1,[r5,#12];byp_on:'
            bypass_off = 'cbz r5,byp_off;ldr r1,[sp,#0x20];str r1,[r5,#12];byp_off:'
        else:
            bypass_on = bypass_off = ''
        # imenu_badge_erase(r0=imenu_state): erase the saved physical badge box and clear BADGE.
        codes['imenu_badge_erase'] = f'''push {{r4-r6,lr}};sub sp,#0x28;mov r4,r0;
            ldrsh.w r0,[r4,#{BADGE_BOX}];ldrsh.w r1,[r4,#{BADGE_BOX + 2}];
            ldrsh.w r2,[r4,#{BADGE_BOX + 4}];ldrsh.w r3,[r4,#{BADGE_BOX + 6}];
            subs r2,r2,r0;ble er_zero;subs r1,r3,r1;ble er_zero;rsb r3,r3,#480;
            str r0,[sp];str r3,[sp,#4];str r2,[sp,#8];str r1,[sp,#12];
            movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];
            movw r0,#{VG_BLEND};{n(VG_GETI)}mov r6,r0;
            movw r0,#{VG_BLEND};movw r1,#{VG_BLEND_SRC};{n(VG_SETI)}
            {bypass_on}
            mov r0,sp;{n(VG_RECT)}
            {bypass_off}
            movw r0,#{VG_BLEND};mov r1,r6;{n(VG_SETI)}
            er_zero:movs r0,#0;str r0,[r4,#{BADGE}];
            add sp,#0x28;pop {{r4-r6,pc}};'''
        codes['imenu_badge'] = f'''push {{r4-r6,lr}};sub sp,#0x60;
            {c('r0',TARGET)}ldrb r0,[r0];cmp r0,#{OSD_TARGET};bne out;
            {c('r0',UI_SERVICE_PHASE)}ldrb r0,[r0];cmp r0,#1;beq bd_ph_ok;cmp r0,#2;bne out;
            bd_ph_ok:{fn('imenu_state')}mov r4,r0;cmp r0,#0;beq out;
            {c('r0',VIEW_KIND)}ldrb r0,[r0];cmp r0,#{MENU_VIEW};bne hide;
            {c('r0',IMENU)}ldrh r0,[r0];cmp r0,#0;bne hide;
            {c('r0',NAV_STATE)}ldrb r0,[r0];cmp r0,#0;bne hide;
            ldr r5,[r4,#{PAGE}];{c('r0',MS_CLOCK)}ldr r6,[r0];
            ldr r0,[r4,#{BADGE}];cmp r0,#0;beq do_draw;
            ldr r0,[r4,#{BADGE_PAGE}];cmp r0,r5;bne do_draw;
            ldr r0,[r4,#{BADGE_TIME}];subs r0,r6,r0;cmp r0,#{BADGE_REDRAW_MS};blo out;
            do_draw:cmp r5,#1;beq two;{c('r1',badge_descriptors[0])}b draw;two:{c('r1',badge_descriptors[1])}
            draw:mov r0,sp;movs r2,#0x5c;{n(0x10199BDC, thumb=False)}mov r0,sp;{n(VG_IMAGE)}
            ldr r0,[r4,#{BADGE}];cmp r0,#0;beq save_box;
            ldrd r0,r1,[sp,#0x18];ldrd r2,r3,[r4,#{BADGE_BOX}];
            cmp r0,r2;bne erase_old;cmp r1,r3;beq mark_on;
            erase_old:mov r0,r4;{fn('imenu_badge_erase')}
            save_box:ldrd r0,r1,[sp,#0x18];strd r0,r1,[r4,#{BADGE_BOX}];
            mark_on:movs r0,#1;str r0,[r4,#{BADGE}];str r5,[r4,#{BADGE_PAGE}];str r6,[r4,#{BADGE_TIME}];b out;
            hide:ldr r0,[r4,#{BADGE}];cmp r0,#0;beq out;
            mov r0,r4;{fn('imenu_badge_erase')}
            out:add sp,#0x60;pop {{r4-r6,pc}};'''
        # Graphics dispatcher CLEAR hook: erase the badge immediately when a CLEAR runs outside
        # the photo i-menu grid (e.g. closing i-menu to a clean live view with no VG_IMAGE draw).
        # On an in-grid CLEAR, invalidate BADGE_PAGE so the next VG_IMAGE redraws the badge once.
        codes['imenu_badge_clear'] = f'''ldrb r1,[r0,#0x10];strb.w r1,[sp,#0x18];
            ldrb r0,[r0,#0x14];strb.w r0,[sp,#0x19];
            mov r0,sp;{n(VG_CLEAR)}
            push {{r0-r4,lr}};
            {c('r0',TARGET)}ldrb r0,[r0];cmp r0,#{OSD_TARGET};bne cl_out;
            {c('r0',UI_SERVICE_PHASE)}ldrb r0,[r0];cmp r0,#1;beq cl_ph_ok;cmp r0,#2;bne cl_out;
            cl_ph_ok:{fn('imenu_state')}mov r4,r0;cmp r0,#0;beq cl_out;
            ldr r0,[r4,#{BADGE}];cmp r0,#0;beq cl_out;
            {c('r0',VIEW_KIND)}ldrb r0,[r0];cmp r0,#{MENU_VIEW};bne cl_hide;
            {c('r0',IMENU)}ldrh r0,[r0];cmp r0,#0;bne cl_hide;
            {c('r0',NAV_STATE)}ldrb r0,[r0];cmp r0,#0;bne cl_hide;
            mvn r0,#0;str r0,[r4,#{BADGE_PAGE}];b cl_out;
            cl_hide:mov r0,r4;{fn('imenu_badge_erase')}
            cl_out:pop {{r0-r4,lr}};
            str r5,[r4,#0x18];{back(CLEAR_RESUME)}'''
        plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [f['imenu_badge']]
    codes['imenu_strip_title'] = strip_title_code(text_bind)
    # imenu_plut_title(r0=slot): format "LUT: OFF" or "NN <custom LUT name>" into PLUT_TITLE_SLOT
    # and bind the State-2 strip title widget to it so switching LUTs in the i-menu shows the name.
    if 'plut' in by_key:
        plut_fallback_slot = by_key['plut']['slot']
        if plut_core_cell:
            codes['imenu_plut_title'] = f'''push {{r4,lr}};mov r4,r0;{fn('imenu_plut_text')}
                cmp r0,#0;beq pt_fb;movw r0,#{PLUT_TITLE_SLOT};{fn('imenu_strip_title')}pop {{r4,pc}};
                pt_fb:movs r0,#{plut_fallback_slot};{fn('imenu_strip_title')}pop {{r4,pc}};'''
            # imenu_plut_text(r0=slot) -> 1 when PLUT_TITLE_SLOT holds "LUT: OFF" / "NN <name>",
            # 0 without the photo_lut core. While in State 2 (dial strip), pads with spaces on both
            # sides to STRIP_TW (widest title drawn since strip opened, matching Z5 B112) so
            # shrinking titles cleanly erase old tail pixels.
            codes['imenu_plut_text'] = f'''push {{r4-r8,lr}};sub sp,#64;mov r4,r0;
                cmp r4,#{LUT_SLOTS - 1};it hi;movhi r4,#0;
                {c('r5', plut_core_cell)}ldr r5,[r5];cmp r5,#0;beq pt_no;
                mov r0,sp;cmp r4,#0;bne pt_slot;
                {c('r1', int.from_bytes(b'LUT:', 'little'))}str r1,[r0,#0];
                {c('r1', int.from_bytes(b' OFF', 'little'))}str r1,[r0,#4];
                movs r1,#0;strb r1,[r0,#8];movs r6,#8;b pt_pad;
                pt_slot:movs r1,#10;udiv r2,r4,r1;mls r3,r2,r1,r4;
                adds r2,#48;strb r2,[r0,#0];adds r3,#48;strb r3,[r0,#1];
                movs r1,#32;strb r1,[r0,#2];movs r1,#0;strb r1,[r0,#3];
                mov r0,r4;add r12,r5,#{ENTRY_NAME + 1};blx r12;
                add r1,sp,#3;movs r2,#0;
                pt_cp:ldrb r3,[r0,r2];strb r3,[r1,r2];cmp r3,#0;beq pt_len;
                adds r2,#1;cmp r2,#16;blo pt_cp;movs r3,#0;strb r3,[r1,r2];
                pt_len:adds r6,r2,#3;
                pt_pad:mov r0,sp;
                {c('r1', IMENU)}ldrb r1,[r1,#0];cmp r1,#2;bne pt_put;
                {fn('imenu_state')}cmp r0,#0;beq pt_raw;mov r7,r0;
                ldr r8,[r7,#{STRIP_TW}];cmp r6,r8;bhi pt_grow;
                cmp r8,r6;beq pt_raw;cmp r8,#24;bhi pt_raw;
                subs r1,r8,r6;lsrs r2,r1,#1;subs r3,r1,r2;
                add r0,sp,#24;mov r1,r0;movs r5,#32;
                pt_pl:cmp r2,#0;beq pt_pm;strb r5,[r1],#1;subs r2,#1;b pt_pl;
                pt_pm:mov r2,sp;mov r4,r6;
                pt_pmc:cmp r4,#0;beq pt_pr;ldrb r12,[r2],#1;strb r12,[r1],#1;subs r4,#1;b pt_pmc;
                pt_pr:cmp r3,#0;beq pt_pz;strb r5,[r1],#1;subs r3,#1;b pt_pr;
                pt_pz:movs r5,#0;strb r5,[r1];b pt_put;
                pt_grow:str r6,[r7,#{STRIP_TW}];
                pt_raw:mov r0,sp;
                pt_put:movw r1,#{PLUT_TITLE_SLOT};movs r2,#{OUTLINE_STYLE};{n(text_ascii)}
                movs r0,#1;b pt_done;
                pt_no:movs r0,#0;
                pt_done:add sp,#64;pop {{r4-r8,pc}};'''
        else:
            codes['imenu_plut_title'] = f'''push {{r4,lr}};movs r0,#{plut_fallback_slot};{fn('imenu_strip_title')}pop {{r4,pc}};'''
            codes['imenu_plut_text'] = 'movs r0,#0;bx lr;'
    else:
        codes['imenu_plut_title'] = 'bx lr;'
        codes['imenu_plut_text'] = 'movs r0,#0;bx lr;'

    if 'np3' in by_key:
        np3_fallback_slot = by_key['np3']['slot']
        if np3_core_cell:
            codes['imenu_np3_title'] = f'''push {{r4,lr}};mov r4,r0;{fn('imenu_np3_text')}
                cmp r0,#0;beq nt_fb;movw r0,#{PLUT_TITLE_SLOT};{fn('imenu_strip_title')}pop {{r4,pc}};
                nt_fb:movw r0,#{np3_fallback_slot};{fn('imenu_strip_title')}pop {{r4,pc}};'''
            codes['imenu_np3_text'] = f'''push {{r4-r8,lr}};sub sp,#64;mov r4,r0;
                cmp r4,#{LUT_SLOTS - 1};it hi;movhi r4,#0;
                {c('r5', np3_core_cell)}ldr r5,[r5];cmp r5,#0;beq nt_no;
                mov r0,sp;cmp r4,#0;bne nt_slot;
                {c('r1', int.from_bytes(b'NP3:', 'little'))}str r1,[r0,#0];
                {c('r1', int.from_bytes(b' OFF', 'little'))}str r1,[r0,#4];
                movs r1,#0;strb r1,[r0,#8];movs r6,#8;b nt_pad;
                nt_slot:movs r1,#66;strb r1,[r0,#0];
                movs r1,#10;udiv r2,r4,r1;mls r3,r2,r1,r4;
                adds r2,#48;strb r2,[r0,#1];adds r3,#48;strb r3,[r0,#2];
                movs r1,#32;strb r1,[r0,#3];movs r1,#0;strb r1,[r0,#4];
                mov r0,r4;add r12,r5,#9;blx r12;
                add r1,sp,#4;movs r2,#0;
                nt_cp:ldrb r3,[r0,r2];strb r3,[r1,r2];cmp r3,#0;beq nt_len;
                adds r2,#1;cmp r2,#16;blo nt_cp;movs r3,#0;strb r3,[r1,r2];
                nt_len:adds r6,r2,#4;
                nt_pad:mov r0,sp;
                {c('r1', IMENU)}ldrb r1,[r1,#0];cmp r1,#2;bne nt_put;
                {fn('imenu_state')}cmp r0,#0;beq nt_raw;mov r7,r0;
                ldr r8,[r7,#{STRIP_TW}];cmp r6,r8;bhi nt_grow;
                cmp r8,r6;beq nt_raw;cmp r8,#24;bhi nt_raw;
                subs r1,r8,r6;lsrs r2,r1,#1;subs r3,r1,r2;
                add r0,sp,#24;mov r1,r0;movs r5,#32;
                nt_pl:cmp r2,#0;beq nt_pm;strb r5,[r1],#1;subs r2,#1;b nt_pl;
                nt_pm:mov r2,sp;mov r4,r6;
                nt_pmc:cmp r4,#0;beq nt_pr;ldrb r12,[r2],#1;strb r12,[r1],#1;subs r4,#1;b nt_pmc;
                nt_pr:cmp r3,#0;beq nt_pz;strb r5,[r1],#1;subs r3,#1;b nt_pr;
                nt_pz:movs r5,#0;strb r5,[r1];b nt_put;
                nt_grow:str r6,[r7,#{STRIP_TW}];
                nt_raw:mov r0,sp;
                nt_put:movw r1,#{PLUT_TITLE_SLOT};movs r2,#{OUTLINE_STYLE};{n(text_ascii)}
                movs r0,#1;b nt_done;
                nt_no:movs r0,#0;
                nt_done:add sp,#64;pop {{r4-r8,pc}};'''
        else:
            codes['imenu_np3_title'] = f'''push {{r4,lr}};movw r0,#{np3_fallback_slot};{fn('imenu_strip_title')}pop {{r4,pc}};'''
            codes['imenu_np3_text'] = 'movs r0,#0;bx lr;'
    else:
        codes['imenu_np3_title'] = 'bx lr;'
        codes['imenu_np3_text'] = 'movs r0,#0;bx lr;'

    # imenu_strip_dial_step(r0=kind, r1=action, r2=wrap_bot, r3=wrap_top, [sp]=steps_out) -> 1/0:
    # Called by stock 0x1042E234 via desc[5] during State-2 dial turns (0x45..0x48).
    # Only dial actions 0x45..0x48 are stepped; action=0 (initial open via OK) must return 0.
    ds_cases = ''
    if 'aspect' in by_key:
        ds_cases += f"cmp r5,#{by_key['aspect']['code']};beq ds_ok;"
    if 'skin' in by_key:
        ds_cases += f"cmp r5,#{by_key['skin']['code']};beq ds_ok;"
    if 'np3' in by_key:
        ds_cases += f"cmp r5,#{by_key['np3']['code']};beq ds_ok;"
    if 'stamp' in by_key:
        ds_cases += (f"cmp r5,#{by_key['stamp']['code']};bne ds_nd;"
                     f"cmp r4,#0x45;beq ds_ok;cmp r4,#0x46;beq ds_ok;"
                     f"{n(fns['stamp']['stamp_get'])}cmp r0,#0;beq ds_no;ldr r0,[r0];cmp r0,#0;bne ds_ok;b ds_no;ds_nd:")
    if 'grain' in by_key:
        ds_cases += (f"cmp r5,#{by_key['grain']['code']};bne ds_ng;"
                     f"cmp r4,#0x47;beq ds_ok;cmp r4,#0x48;beq ds_ok;"
                     f"{n(fns['grain']['grain_get'])}cmp r0,#0;beq ds_no;ldr r0,[r0];cmp r0,#0;bne ds_ok;b ds_no;ds_ng:")
    if 'soft' in by_key:
        ds_cases += (f"cmp r5,#{by_key['soft']['code']};bne ds_ns;"
                     f"cmp r4,#0x47;beq ds_ok;cmp r4,#0x48;beq ds_ok;"
                     f"{n(fns['soft']['soft_get'])}cmp r0,#0;beq ds_no;ldr r0,[r0];cmp r0,#0;bne ds_ok;b ds_no;ds_ns:")
    if 'plut' in by_key:
        ds_cases += (f"cmp r5,#{by_key['plut']['code']};bne ds_np;"
                     f"cmp r4,#0x45;beq ds_p_bot;cmp r4,#0x46;beq ds_p_bot;"
                     f"{n(fns['plut']['plut_get'])}cmp r0,#0;beq ds_no;ldr r0,[r0];cmp r0,#0;bne ds_ok;b ds_no;"
                     f"ds_p_bot:ldr r0,[r7,#{STRIP_CNT}];cmp r0,#2;bhs ds_ok;b ds_no;ds_np:")
    codes['imenu_strip_dial_step'] = f'''push {{r4-r7,lr}};mov r4,r1;ldr r6,[sp,#20];movs r0,#0;str r0,[r6];
        subs r0,r4,#0x45;cmp r0,#3;bhi ds_no;
        {fn('imenu_state')}cmp r0,#0;beq ds_no;mov r7,r0;ldr r5,[r7,#{STRIP_EXT}];
        {ds_cases}
        ds_no:movs r0,#0;pop {{r4-r7,pc}};
        ds_ok:movs r0,#1;str r0,[r6];pop {{r4-r7,pc}};'''

    # Both engines share WCL1. A successful preview also clears the other
    # engine, so snapshot both before the first edit, never the JPEG pool.
    if 'plut' in by_key:
        get_lut = n(fns['plut']['plut_get'])
        get_cloud = n(fns['np3']['np3_get'])
        codes['imenu_color_begin'] = f'''push {{r4,lr}};mov r4,r0;
            ldr r1,[r4,#{STRIP_DIRTY}];tst r1,#33;bne ready;
            {get_lut}cbz r0,done;ldr r1,[r0];str r1,[r4,#{STRIP_ORIGINAL}];
            ldr r1,[r0,#64];str r1,[r4,#{STRIP_ORIGINAL + 4}];
            {get_cloud}cbz r0,done;ldr r1,[r0];str r1,[r4,#{STRIP_ORIGINAL + 8}];
            ready:movs r0,#1;done:pop {{r4,pc}};'''
        # Restore via the cached preview API, including its Picture Control
        # handling. When the old mode was OFF or its cache is no longer
        # valid, clear the edited engine. Never retry an OFF preview.
        codes['imenu_color_restore'] = f'''push {{r4-r8,lr}};mov r4,r0;mov r5,r1;
            {get_lut}movs r6,r0;beq done;{get_cloud}movs r7,r0;beq done;
            ldr r1,[r4,#{STRIP_ORIGINAL + 4}];str r1,[r6,#64];
            ldr r1,[r4,#{STRIP_ORIGINAL}];ldr r2,[r4,#{STRIP_ORIGINAL + 8}];
            str r1,[r6];str r2,[r7];dmb ish;
            cbnz r2,cloud;cbnz r1,lut;
            off:tst r5,#32;bne cloud;
            lut:mov r0,r6;{c('r3', plut_core_cell)}ldr r3,[r3];cbz r3,done;
            adds r3,#{ENTRY_PREVIEW + 1};b preview;
            cloud:mov r0,r7;mov r1,r2;{c('r3', np3_core_cell)}ldr r3,[r3];cbz r3,done;
            adds r3,#5;
            preview:mov r8,r1;movs r2,#1;blx r3;
            cmp r0,#1;beq done;cmp r8,#0;beq done;
            movs r1,#0;movs r2,#0;str r1,[r6];str r2,[r7];dmb ish;b off;
            done:pop {{r4-r8,pc}};'''

    # imenu_strip_cb0(r0=bot_idx, r1=top_idx): rear dial (or single-row strip) live update.
    # Deferred SD save (matching Z5): updates RAM + live-view preview only and sets STRIP_DIRTY;
    # imenu_strip_exit flushes once when exiting State 2 (zero SD I/O during rapid switching).
    cb0_cases = ''
    if 'aspect' in by_key:
        cb0_cases += (f"cmp r6,#{by_key['aspect']['code']};bne c0_na;"
                      f"cmp r4,#{ASPECT_PROFILES - 1};bhi c0_out;"
                      f"{n(fns['aspect']['aspect_get'])}cmp r0,#0;beq c0_out;ldr r1,[r0];cmp r1,r4;beq c0_out;"
                      f"{n(ensure)}mov r0,r4;{n(fns['aspect']['aspect_select'])}b c0_out;c0_na:")
    if 'skin' in by_key:
        cb0_cases += (f"cmp r6,#{by_key['skin']['code']};bne c0_nk;"
                      f"cmp r4,#{SKIN_LEVELS - 1};bhi c0_out;"
                      f"{n(fns['skin']['skin_get'])}cmp r0,#0;beq c0_out;ldr r1,[r0];cmp r1,r4;beq c0_out;"
                      f"str r4,[r0];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#8;str r0,[r7,#{STRIP_DIRTY}];b c0_out;c0_nk:")
    if 'stamp' in by_key:
        # The format (0 OFF, 1..5) applies at once (the next shot); saved on State-2 exit.
        cb0_cases += (f"cmp r6,#{by_key['stamp']['code']};bne c0_nd;"
                      f"cmp r4,#{STAMP_FORMATS - 1};bhi c0_out;"
                      f"{n(ensure)}{n(fns['stamp']['stamp_get'])}cmp r0,#0;beq c0_out;ldr r1,[r0];cmp r1,r4;beq c0_out;"
                      f"str r4,[r0];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#16;str r0,[r7,#{STRIP_DIRTY}];"
                      f"{n(STRIP_REFRESH_DIM)}b c0_out;c0_nd:")
    if 'grain' in by_key:
        # bot_idx 0..5 = strength 1..6 -> strength_code = (bot_idx + 4) % 6 at [grain_state + 8].
        cb0_cases += (f"cmp r6,#{by_key['grain']['code']};bne c0_ng;"
                      f"cmp r4,#5;bhi c0_out;{n(fns['grain']['grain_get'])}cmp r0,#0;beq c0_out;mov r5,r0;"
                      f"ldr r1,[r5];cmp r1,#0;beq c0_out;"
                      f"adds r2,r4,#4;cmp r2,#6;it hs;subhs r2,r2,#6;"
                      f"ldr r1,[r5,#8];cmp r1,r2;beq c0_out;str r2,[r5,#8];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#2;str r0,[r7,#{STRIP_DIRTY}];b c0_out;c0_ng:")
    if 'soft' in by_key:
        # bot_idx 0..2 = level Low/Mid/Strong at [soft_state + 8].
        cb0_cases += (f"cmp r6,#{by_key['soft']['code']};bne c0_ns;"
                      f"cmp r4,#2;bhi c0_out;{n(fns['soft']['soft_get'])}cmp r0,#0;beq c0_out;mov r5,r0;"
                      f"ldr r1,[r5];cmp r1,#0;beq c0_out;"
                      f"ldr r1,[r5,#8];cmp r1,r4;beq c0_out;str r4,[r5,#8];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#4;str r0,[r7,#{STRIP_DIRTY}];b c0_out;c0_ns:")
    if 'plut' in by_key:
        # bot_idx maps through STRIP_VALS[0..STRIP_CNT-1] -> slot (0=OFF or installed 1..16).
        # Instant RAM MIPU preview (flags=1, zero SD I/O); WL.CFG save deferred to imenu_strip_exit.
        # WCL1 includes both engines. Only mark the edited strip dirty on success.
        plut_prev_cb0 = (
            f"{c('r3', plut_core_cell)}ldr r3,[r3];cmp r3,#0;beq c0_p_ok;"
            f"adds r3,#{ENTRY_PREVIEW + 1};mov r0,r5;mov r1,r4;movs r2,#1;blx r3;c0_p_ok:"
            if plut_core_cell else ''
        )
        cb0_cases += (f"cmp r6,#{by_key['plut']['code']};bne c0_np;"
                      f"ldr r1,[r7,#{STRIP_CNT}];cmp r4,r1;bhs c0_out;"
                      f"add r1,r7,#{STRIP_VALS};ldrb r4,[r1,r4];"
                      f"{n(fns['plut']['plut_get'])}cmp r0,#0;beq c0_out;mov r5,r0;"
                      f"mov r0,r7;{fn('imenu_color_begin')}cmp r0,#0;beq c0_out;"
                      f"ldr r1,[r5];cmp r1,r4;beq c0_p_title;"
                      f"push {{r1,r2}};str r4,[r5];dmb ish;{plut_prev_cb0}pop {{r1,r2}};"
                      f"cmp r0,#1;beq c0_p_accepted;str r1,[r5];dmb ish;mov r4,r1;b c0_p_title;c0_p_accepted:"
                      f"cmp r4,#0;bne c0_p_dirty;movs r0,#0;str r0,[r5,#24];"
                      f"c0_p_dirty:ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#1;str r0,[r7,#{STRIP_DIRTY}];"
                      f"{n(STRIP_REFRESH_DIM)}"
                      f"c0_p_title:mov r0,r4;{fn('imenu_plut_title')}b c0_out;c0_np:")
    if 'np3' in by_key:
        np3_prev_cb0 = (
            f"{c('r3', np3_core_cell)}ldr r3,[r3];cmp r3,#0;beq c0_n_ok;"
            f"adds r3,#5;mov r0,r5;mov r1,r4;movs r2,#1;blx r3;c0_n_ok:"
            if np3_core_cell else ''
        )
        cb0_cases += (f"cmp r6,#{by_key['np3']['code']};bne c0_nn;"
                      f"ldr r1,[r7,#{STRIP_CNT}];cmp r4,r1;bhs c0_out;"
                      f"add r1,r7,#{STRIP_VALS};ldrb r4,[r1,r4];"
                      f"{n(fns['np3']['np3_get'])}cmp r0,#0;beq c0_out;mov r5,r0;"
                      f"mov r0,r7;{fn('imenu_color_begin')}cmp r0,#0;beq c0_out;"
                      f"ldr r1,[r5];cmp r1,r4;beq c0_n_title;"
                      f"push {{r1,r2}};str r4,[r5];dmb ish;{np3_prev_cb0}pop {{r1,r2}};"
                      f"cmp r0,#1;beq c0_n_accepted;str r1,[r5];dmb ish;mov r4,r1;b c0_n_title;c0_n_accepted:"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#32;str r0,[r7,#{STRIP_DIRTY}];"
                      f"c0_n_title:mov r0,r4;{fn('imenu_np3_title')}b c0_out;c0_nn:")
    codes['imenu_strip_cb0'] = f'''push {{r3-r7,lr}};mov r4,r0;
        {fn('imenu_state')}cmp r0,#0;beq c0_out;mov r7,r0;ldr r6,[r7,#{STRIP_EXT}];
        {cb0_cases}
        c0_out:pop {{r3-r7,pc}};'''

    # imenu_strip_cb1(r0=bot_idx, r1=top_idx): front dial live update on double-row strips.
    # Deferred SD save: sets STRIP_DIRTY, flushed once on State-2 exit.
    cb1_cases = ''
    if 'grain' in by_key:
        cb1_cases += (f"cmp r6,#{by_key['grain']['code']};bne c1_ng;"
                      f"cmp r4,#2;bhi c1_out;{n(fns['grain']['grain_get'])}cmp r0,#0;beq c1_out;mov r5,r0;"
                      f"{c('r1', STRIP_TOP)}movs r2,#6;"
                      f"c1_gl:str r4,[r1,#8];adds r1,#20;subs r2,#1;bne c1_gl;"
                      f"ldr r1,[r5];cmp r1,r4;beq c1_out;str r4,[r5];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#2;str r0,[r7,#{STRIP_DIRTY}];"
                      f"{n(STRIP_REFRESH_DIM)}b c1_out;c1_ng:")
    if 'soft' in by_key:
        cb1_cases += (f"cmp r6,#{by_key['soft']['code']};bne c1_ns;"
                      f"cmp r4,#2;bhi c1_out;{n(fns['soft']['soft_get'])}cmp r0,#0;beq c1_out;mov r5,r0;"
                      f"{c('r1', STRIP_TOP)}movs r2,#3;"
                      f"c1_sl:str r4,[r1,#8];adds r1,#20;subs r2,#1;bne c1_sl;"
                      f"ldr r1,[r5];cmp r1,r4;beq c1_out;str r4,[r5];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#4;str r0,[r7,#{STRIP_DIRTY}];"
                      f"{n(STRIP_REFRESH_DIM)}b c1_out;c1_ns:")
    if 'stamp' in by_key:
        # Top row: the style (color, then color with glow), the same on every format column.
        cb1_cases += (f"cmp r6,#{by_key['stamp']['code']};bne c1_nd;"
                      f"cmp r4,#{STAMP_STYLE_MAX};bhi c1_out;{n(ensure)}{n(fns['stamp']['stamp_get'])}cmp r0,#0;beq c1_out;mov r5,r0;"
                      f"{c('r1', STRIP_TOP)}movs r2,#{STAMP_FORMATS};"
                      f"c1_dl:str r4,[r1,#8];adds r1,#20;subs r2,#1;bne c1_dl;"
                      f"ldr r1,[r5,#{STAMP_STYLE_FIELD}];cmp r1,r4;beq c1_out;str r4,[r5,#{STAMP_STYLE_FIELD}];dmb ish;"
                      f"ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#16;str r0,[r7,#{STRIP_DIRTY}];b c1_out;c1_nd:")
    if 'plut' in by_key:
        plut_prev_cb1 = (
            f"{c('r3', plut_core_cell)}ldr r3,[r3];cmp r3,#0;beq c1_p_ok;"
            f"adds r3,#{ENTRY_PREVIEW + 1};mov r0,r5;ldr r1,[r5];movs r2,#1;blx r3;c1_p_ok:"
            if plut_core_cell else ''
        )
        cb1_cases += (f"cmp r6,#{by_key['plut']['code']};bne c1_np;"
                      f"cmp r4,#3;bhi c1_out;{n(fns['plut']['plut_get'])}cmp r0,#0;beq c1_out;mov r5,r0;"
                      f"ldr r2,[r7,#{STRIP_CNT}];cmp r2,#0;beq c1_out;ldr r1,[r5];cmp r1,#0;beq c1_out;"
                      f"mov r0,r7;{fn('imenu_color_begin')}cmp r0,#0;beq c1_out;"
                      f"ldr r6,[r5,#64];cmp r6,r4;beq c1_top;"
                      f"str r4,[r5,#64];dmb ish;{plut_prev_cb1}cmp r0,#1;beq c1_dirty;"
                      f"str r6,[r5,#64];dmb ish;mov r4,r6;b c1_top;"
                      f"c1_dirty:ldr r0,[r7,#{STRIP_DIRTY}];orr r0,r0,#1;str r0,[r7,#{STRIP_DIRTY}];"
                      f"c1_top:ldr r2,[r7,#{STRIP_CNT}];cmp r2,#0;beq c1_out;cmp r2,#{LUT_SLOTS};bhi c1_out;{c('r1', STRIP_TOP)}"
                      f"c1_pl:str r4,[r1,#8];adds r1,#20;subs r2,#1;bne c1_pl;b c1_out;c1_np:")
    codes['imenu_strip_cb1'] = f'''push {{r3-r7,lr}};mov r4,r1;
        {fn('imenu_state')}cmp r0,#0;beq c1_out;mov r7,r0;ldr r6,[r7,#{STRIP_EXT}];
        {cb1_cases}
        c1_out:pop {{r3-r7,pc}};'''

    # imenu_strip_cb3(r0=bot_idx) -> 1 when bottom row should be dimmed (grain/soft OFF), else 0.
    cb3_cases = ''
    if 'grain' in by_key:
        cb3_cases += (f"cmp r4,#{by_key['grain']['code']};bne c3_ng;"
                      f"{n(fns['grain']['grain_get'])}cmp r0,#0;beq c3_dim;ldr r0,[r0];cmp r0,#0;beq c3_dim;b c3_ok;c3_ng:")
    if 'soft' in by_key:
        cb3_cases += (f"cmp r4,#{by_key['soft']['code']};bne c3_ns;"
                      f"{n(fns['soft']['soft_get'])}cmp r0,#0;beq c3_dim;ldr r0,[r0];cmp r0,#0;beq c3_dim;b c3_ok;c3_ns:")
    codes['imenu_strip_cb3'] = f'''push {{r4,lr}};{fn('imenu_state')}cmp r0,#0;beq c3_ok;ldr r4,[r0,#{STRIP_EXT}];
        {cb3_cases}
        c3_ok:movs r0,#0;pop {{r4,pc}};
        c3_dim:movs r0,#1;pop {{r4,pc}};'''

    # imenu_strip_cb4() -> 1 when top row should be dimmed (plut OFF), else 0.
    cb4_cases = ''
    if 'plut' in by_key:
        cb4_cases += (f"cmp r4,#{by_key['plut']['code']};bne c4_np;"
                      f"{n(fns['plut']['plut_get'])}cmp r0,#0;beq c4_dim;ldr r0,[r0];cmp r0,#0;beq c4_dim;b c4_ok;c4_np:")
    if 'stamp' in by_key:
        cb4_cases += (f"cmp r4,#{by_key['stamp']['code']};bne c4_nd;"
                      f"{n(fns['stamp']['stamp_get'])}cmp r0,#0;beq c4_dim;ldr r0,[r0];cmp r0,#0;beq c4_dim;b c4_ok;c4_nd:")
    codes['imenu_strip_cb4'] = f'''push {{r4,lr}};{fn('imenu_state')}cmp r0,#0;beq c4_ok;ldr r4,[r0,#{STRIP_EXT}];
        {cb4_cases}
        c4_ok:movs r0,#0;pop {{r4,pc}};
        c4_dim:movs r0,#1;pop {{r4,pc}};'''

    # Single State-2 strip dispatcher at 0x103DFD5E: handles all single-row (aspect, skin) and
    # double-row (grain, soft, plut) strips regardless of which dynamic carrier was lent.
    sd_check = ''.join(f"cmp r6,#{b['code']};beq sd_mine;" for b in stripped)
    sd_branches = ''
    if 'aspect' in by_key:
        b = by_key['aspect']
        sd_branches += f'''cmp r6,#{b['code']};bne sd_na;
            movs r0,#0;{n(fns['aspect']['aspect_get'])}cmp r0,#0;it ne;ldrne r0,[r0];
            {c('r1', IMENU + 0x80)}movs r2,#1;movs r3,#0;strd r0,r2,[r1,#4];str r3,[r1,#12];
            movs r0,#4;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb0'] | 1)}movs r1,#0;movs r2,#0;movs r3,#0;str r1,[sp];{n(STRIP_SET_CBS)}
            movs r0,#{b['count']};{c('r1', b['strip_ids'])}movs r2,#0;movs r3,#0;{n(STRIP_SET_ITEMS)}
            movs r7,#{b['slot']};b sd_finish;sd_na:'''
    if 'skin' in by_key:
        b = by_key['skin']
        sd_branches += f'''cmp r6,#{b['code']};bne sd_nk;
            movs r0,#0;{n(fns['skin']['skin_get'])}cmp r0,#0;it ne;ldrne r0,[r0];
            {c('r1', IMENU + 0x80)}movs r2,#1;movs r3,#0;strd r0,r2,[r1,#4];str r3,[r1,#12];
            movs r0,#4;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb0'] | 1)}movs r1,#0;movs r2,#0;movs r3,#0;str r1,[sp];{n(STRIP_SET_CBS)}
            movs r0,#{b['count']};{c('r1', b['strip_ids'])}movs r2,#0;movs r3,#0;{n(STRIP_SET_ITEMS)}
            movs r7,#{b['slot']};b sd_finish;sd_nk:'''
    if 'stamp' in by_key:
        b = by_key['stamp']
        # Top: style (4 colors, then with glow; wrap=1); Bottom: format OFF + 5 (wrap=1).
        sd_branches += f'''cmp r6,#{b['code']};bne sd_nd;
            movs r7,#0;movs r8,#0;{n(fns['stamp']['stamp_get'])}cmp r0,#0;beq sd_d0;
            ldr r8,[r0];cmp r8,#{STAMP_FORMATS - 1};it hi;movhi r8,#0;
            ldr r7,[r0,#{STAMP_STYLE_FIELD}];cmp r7,#{STAMP_STYLE_MAX};it hi;movhi r7,#0;
            sd_d0:{c('r1', IMENU + 0x80)}movs r2,#1;movs r3,#1;strd r8,r2,[r1,#4];str r3,[r1,#12];
            movs r0,#3;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb4'] | 1)}str r0,[sp];
            {c('r0', f['imenu_strip_cb0'] | 1)}{c('r1', f['imenu_strip_cb1'] | 1)}{c('r2', STRIP_CB2_STOCK)}{c('r3', f['imenu_strip_cb3'] | 1)}{n(STRIP_SET_CBS)}
            {c('r0', STRIP_TOP)}movs r1,#{STAMP_FORMATS};movs r2,#{STAMP_STYLES};movs r3,#1;{c('r8', b['top_ids'])}
            sd_dl:str r2,[r0,#0];strb r3,[r0,#4];str r7,[r0,#8];str r3,[r0,#12];str r8,[r0,#16];adds r0,#20;subs r1,#1;bne sd_dl;
            movs r0,#0;str r0,[sp];movs r0,#{STAMP_FORMATS};movs r1,#1;{c('r2', b['bot_ids'])}{c('r3', STRIP_TOP)}{n(STRIP_SET_ITEMS_2ROW)}
            movs r7,#{b['slot']};b sd_finish;sd_nd:'''
    if 'grain' in by_key:
        b = by_key['grain']
        # Top: style (OFF/FUJI/HP5, wrap=1); Bottom: strength 1..6 (clamp=0), bot = (sc + 2) % 6.
        sd_branches += f'''cmp r6,#{b['code']};bne sd_ng;
            movs r7,#0;movs r8,#2;{n(fns['grain']['grain_get'])}cmp r0,#0;beq sd_g0;
            ldr r7,[r0];cmp r7,#2;it hi;movhi r7,#0;
            ldr r8,[r0,#8];cmp r8,#5;it hi;movhi r8,#0;adds r8,#2;cmp r8,#6;it hs;subhs r8,r8,#6;
            sd_g0:{c('r1', IMENU + 0x80)}movs r2,#0;movs r3,#1;strd r8,r2,[r1,#4];str r3,[r1,#12];
            movs r0,#3;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb4'] | 1)}str r0,[sp];
            {c('r0', f['imenu_strip_cb0'] | 1)}{c('r1', f['imenu_strip_cb1'] | 1)}{c('r2', STRIP_CB2_STOCK)}{c('r3', f['imenu_strip_cb3'] | 1)}{n(STRIP_SET_CBS)}
            {c('r0', STRIP_TOP)}movs r1,#6;movs r2,#3;movs r3,#1;{c('r8', b['top_ids'])}
            sd_gl:str r2,[r0,#0];strb r3,[r0,#4];str r7,[r0,#8];str r3,[r0,#12];str r8,[r0,#16];adds r0,#20;subs r1,#1;bne sd_gl;
            movs r0,#0;str r0,[sp];movs r0,#6;movs r1,#1;{c('r2', b['bot_ids'])}{c('r3', STRIP_TOP)}{n(STRIP_SET_ITEMS_2ROW)}
            movs r7,#{b['slot']};b sd_finish;sd_ng:'''
    if 'soft' in by_key:
        b = by_key['soft']
        # Top: style (OFF/White/Black, wrap=1); Bottom: level L/M/S (clamp=0).
        sd_branches += f'''cmp r6,#{b['code']};bne sd_ns;
            movs r7,#0;movs r8,#1;{n(fns['soft']['soft_get'])}cmp r0,#0;beq sd_s0;
            ldr r7,[r0];cmp r7,#2;it hi;movhi r7,#0;
            ldr r8,[r0,#8];cmp r8,#2;it hi;movhi r8,#1;
            sd_s0:{c('r1', IMENU + 0x80)}movs r2,#0;movs r3,#1;strd r8,r2,[r1,#4];str r3,[r1,#12];
            movs r0,#3;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb4'] | 1)}str r0,[sp];
            {c('r0', f['imenu_strip_cb0'] | 1)}{c('r1', f['imenu_strip_cb1'] | 1)}{c('r2', STRIP_CB2_STOCK)}{c('r3', f['imenu_strip_cb3'] | 1)}{n(STRIP_SET_CBS)}
            {c('r0', STRIP_TOP)}movs r1,#3;movs r2,#3;movs r3,#1;{c('r8', b['top_ids'])}
            sd_sl:str r2,[r0,#0];strb r3,[r0,#4];str r7,[r0,#8];str r3,[r0,#12];str r8,[r0,#16];adds r0,#20;subs r1,#1;bne sd_sl;
            movs r0,#0;str r0,[sp];movs r0,#3;movs r1,#1;{c('r2', b['bot_ids'])}{c('r3', STRIP_TOP)}{n(STRIP_SET_ITEMS_2ROW)}
            movs r7,#{b['slot']};b sd_finish;sd_ns:'''
    if 'plut' in by_key:
        b = by_key['plut']
        # Top: strength 100/75/50/25% (clamp=0); Bottom: OFF + installed LUTs on card (wrap=1,
        # built from RAM cache via plut_list with zero SD I/O, matching Z5).
        sd_branches += f'''cmp r6,#{b['code']};bne sd_np;
            movs r7,#0;movs r8,#0;{n(fns['plut']['plut_get'])}cmp r0,#0;beq sd_p_ls;
            ldr r8,[r0];cmp r8,#{LUT_SLOTS - 1};it hi;movhi r8,#0;
            ldr r7,[r0,#64];cmp r7,#3;it hi;movhi r7,#0;
            sd_p_ls:add r0,r9,#{STRIP_VALS};{n(fns['plut']['plut_list'])}
            cmp r0,#0;bne sd_p_cnt;movs r0,#1;movs r1,#0;strb r1,[r9,#{STRIP_VALS}];
            sd_p_cnt:str r0,[r9,#{STRIP_CNT}];mov r5,r0;
            movs r0,#0;movs r1,#0;add r2,r9,#{STRIP_VALS};add r3,r9,#{STRIP_BOT_IDS};{c('r12', b['bot_ids'])}
            sd_p_map:ldrb r10,[r2,r0];cmp r10,r8;it eq;moveq r1,r0;
            ldrh r10,[r12,r10,lsl #1];strh r10,[r3,r0,lsl #1];
            adds r0,#1;cmp r0,r5;blo sd_p_map;
            ldrb r10,[r2,r1];str r10,[sp,#4];
            {c('r0', IMENU + 0x80)}movs r2,#1;movs r3,#0;strd r1,r2,[r0,#4];str r3,[r0,#12];
            movs r0,#3;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb4'] | 1)}str r0,[sp];
            {c('r0', f['imenu_strip_cb0'] | 1)}{c('r1', f['imenu_strip_cb1'] | 1)}{c('r2', STRIP_CB2_STOCK)}{c('r3', f['imenu_strip_cb3'] | 1)}{n(STRIP_SET_CBS)}
            {c('r0', STRIP_TOP)}mov r1,r5;movs r2,#4;movs r3,#1;movs r10,#0;{c('r8', b['top_ids'])}
            sd_pl:str r2,[r0,#0];strb r3,[r0,#4];str r7,[r0,#8];str r10,[r0,#12];str r8,[r0,#16];adds r0,#20;subs r1,#1;bne sd_pl;
            movs r0,#0;str r0,[sp];mov r0,r5;movs r1,#1;add r2,r9,#{STRIP_BOT_IDS};{c('r3', STRIP_TOP)}{n(STRIP_SET_ITEMS_2ROW)}
            movs r7,#{b['slot']};b sd_finish;sd_np:'''
    if 'np3' in by_key:
        b = by_key['np3']
        sd_branches += f'''cmp r6,#{b['code']};bne sd_nn;
            movs r8,#0;{n(fns['np3']['np3_get'])}cmp r0,#0;beq sd_n_ls;
            ldr r8,[r0];cmp r8,#{LUT_SLOTS - 1};it hi;movhi r8,#0;
            sd_n_ls:add r0,r9,#{STRIP_VALS};{n(fns['np3']['np3_list'])}
            cmp r0,#0;bne sd_n_cnt;movs r0,#1;movs r1,#0;strb r1,[r9,#{STRIP_VALS}];
            sd_n_cnt:str r0,[r9,#{STRIP_CNT}];mov r5,r0;
            movs r0,#0;movs r1,#0;add r2,r9,#{STRIP_VALS};add r3,r9,#{STRIP_BOT_IDS};{c('r12', b['strip_ids'])}
            sd_n_map:ldrb r10,[r2,r0];cmp r10,r8;it eq;moveq r1,r0;
            ldrh r10,[r12,r10,lsl #1];strh r10,[r3,r0,lsl #1];
            adds r0,#1;cmp r0,r5;blo sd_n_map;
            ldrb r10,[r2,r1];str r10,[sp,#4];
            {c('r0', IMENU + 0x80)}movs r2,#1;movs r3,#0;strd r1,r2,[r0,#4];str r3,[r0,#12];
            movs r0,#4;{n(STRIP_SET_TYPE)}
            {c('r0', f['imenu_strip_cb0'] | 1)}movs r1,#0;movs r2,#0;movs r3,#0;str r1,[sp];{n(STRIP_SET_CBS)}
            mov r0,r5;add r1,r9,#{STRIP_BOT_IDS};movs r2,#0;movs r3,#0;{n(STRIP_SET_ITEMS)}
            movw r7,#{b['slot']};b sd_finish;sd_nn:'''
    plut_finish_title = (
        (f"cmp r6,#{by_key['plut']['code']};bne sd_t_np3;ldr r0,[sp,#4];{fn('imenu_plut_title')}b sd_t_done;sd_t_np3:"
         if 'plut' in by_key else '')
        + (f"cmp r6,#{by_key['np3']['code']};bne sd_t_std;ldr r0,[sp,#4];{fn('imenu_np3_title')}b sd_t_done;sd_t_std:"
           if 'np3' in by_key else 'sd_t_std:')
    )
    codes['imenu_strip_dispatch'] = f'''mov r4,r0;push {{r5-r10,lr}};sub sp,#8;
        movw r0,#0x188c;{n(GET)}cmp r0,#0;bne sd_done;
        {n(CURRENT)}cmp r0,#{SLOTS - 1};bhi sd_stock;
        movw r1,#{FIRST_KEY};add r0,r1;{fn('imenu_get')}mov r6,r0;
        {sd_check}b sd_stock;
        sd_mine:{fn('imenu_state')}cmp r0,#0;beq sd_stock;mov r9,r0;
        str r6,[r9,#{STRIP_EXT}];movs r0,#0;str r0,[r9,#{STRIP_TW}];
        {c('r0', IMENU)}ldr r4,[r0,#0x3c];
        {c('r0', STRIP_OBJ + 0x18)}{c('r1', IMENU + 0x90)}{n(STRIP_BIND)}
        {sd_branches}
        b sd_stock;
        sd_finish:{c('r0', STRIP_OBJ)}{n(STRIP_REFRESH)}
        movs r0,#0;{n(STRIP_DISP_SEL)}movs r0,#0;{n(STRIP_TITLE_CREATE)}
        movs r0,#2;{n(STRIP_DISP_SEL)}movs r0,#0;{n(STRIP_TITLE_CREATE)}
        {plut_finish_title}
        mov r0,r7;{fn('imenu_strip_title')}
        sd_t_done:mov r0,r4;{n(STRIP_CONSUME)}
        add sp,#8;pop {{r5-r10,lr}};{back(STRIP_DISPATCH_DONE)}
        sd_stock:movw r0,#0x188c;{n(GET)}
        sd_done:add sp,#8;pop {{r5-r10,lr}};{back(STRIP_DISPATCH[0] + len(STRIP_DISPATCH[1]))}'''
    # Hook inside stock State-2 cursor-move title updater (0x103DF0CA): r7 = highlighted bottom-row
    # index, r4 = stock item kind. For Photo LUT, map r7 through STRIP_VALS[] -> slot, update the
    # strip title immediately on every D-pad / touch / dial move (before OK is pressed), and jump
    # to STRIP_MOVE_DONE (0x103DF1F0) so stock does not overwrite our dynamic title.
    if 'plut' in by_key or 'np3' in by_key:
        sm_plut = (
            f"cmp r1,#{by_key['plut']['code']};bne sm_chk_np3;"
            f"ldr r1,[r0,#{STRIP_CNT}];cmp r7,r1;bhs sm_p_zero;"
            f"add r1,r0,#{STRIP_VALS};ldrb r0,[r1,r7];b sm_p_go;"
            f"sm_p_zero:movs r0,#0;"
            f"sm_p_go:{fn('imenu_plut_title')}"
            f"pop {{r0-r3,lr}};{back(STRIP_MOVE_DONE)}"
            f"sm_chk_np3:"
            if 'plut' in by_key else ''
        )
        sm_np3 = (
            f"cmp r1,#{by_key['np3']['code']};bne sm_done;"
            f"ldr r1,[r0,#{STRIP_CNT}];cmp r7,r1;bhs sm_n_zero;"
            f"add r1,r0,#{STRIP_VALS};ldrb r0,[r1,r7];b sm_n_go;"
            f"sm_n_zero:movs r0,#0;"
            f"sm_n_go:{fn('imenu_np3_title')}"
            f"pop {{r0-r3,lr}};{back(STRIP_MOVE_DONE)}"
            if 'np3' in by_key else ''
        )
        codes['imenu_strip_move'] = f'''push {{r0-r3,lr}};
            {fn('imenu_state')}cmp r0,#0;beq sm_done;
            ldr r1,[r0,#{STRIP_EXT}];
            {sm_plut}{sm_np3}
            sm_done:pop {{r0-r3,lr}};
            cmp r4,#0x20;beq sm_live;bgt sm_gt;cmp r4,#9;beq sm_live;
            {back(STRIP_MOVE[0] + 10)}
            sm_gt:{back(0x103DF0DE)}
            sm_live:{back(0x103DF140)}'''
    else:
        codes['imenu_strip_move'] = (f'cmp r4,#0x20;beq sm_live;bgt sm_gt;cmp r4,#9;beq sm_live;'
                                     f'{back(STRIP_MOVE[0] + 10)}'
                                     f'sm_gt:{back(0x103DF0DE)}sm_live:{back(0x103DF140)}')
    # Hook at State-2 exit (0x103DFE0E): flush any deferred WL.CFG writes once when leaving the
    # dial strip (OK, cancel, half-press) and clear STRIP_EXT / STRIP_TW.
    flush_cases = ''
    if 'plut' in by_key:
        flush_cases += f'''tst r5,#33;beq se_np;tst r5,#32;bne se_cloud;
            {n(fns['plut']['plut_save'])}b se_check;
            se_cloud:{n(fns['np3']['np3_save'])}
            se_check:cmp r0,#1;beq se_np;mov r0,r4;mov r1,r5;{fn('imenu_color_restore')}se_np:'''
    if 'grain' in by_key:
        flush_cases += f"tst r5,#2;beq se_ng;{n(fns['grain']['grain_save'])}se_ng:"
    if 'soft' in by_key:
        flush_cases += f"tst r5,#4;beq se_ns;{n(fns['soft']['soft_save'])}se_ns:"
    if 'skin' in by_key:
        flush_cases += f"tst r5,#8;beq se_nk;{n(fns['skin']['skin_save'])}se_nk:"
    if 'stamp' in by_key:
        flush_cases += f"tst r5,#16;beq se_nd;{n(fns['stamp']['stamp_save'])}se_nd:"
    codes['imenu_strip_exit'] = f'''push {{r0-r6,lr}};
        {fn('imenu_state')}cmp r0,#0;beq se_done;mov r4,r0;
        movs r1,#0;str r1,[r4,#{STRIP_EXT}];str r1,[r4,#{STRIP_TW}];
        ldr r5,[r4,#{STRIP_DIRTY}];cmp r5,#0;beq se_done;
        str r1,[r4,#{STRIP_DIRTY}];dmb ish;
        {flush_cases}
        se_done:pop {{r0-r6,lr}};
        push {{r4-r6,lr}};movs r1,#0;movs r0,#0x2c;{n(0x1044E68C)}{back(STRIP_EXIT[0] + 10)}'''

    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))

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
    for name, (site, stock) in (('imenu_up', UP), ('imenu_down', DOWN_HOOK), ('imenu_ok', OK_HOOK),
                                ('imenu_setting_get', SETTING_GET_HOOK), ('imenu_setting_set', SETTING_SET),
                                ('imenu_draw', DRAW), ('imenu_strip_dispatch', STRIP_DISPATCH),
                                ('imenu_strip_move', STRIP_MOVE), ('imenu_strip_exit', STRIP_EXIT),
                                ('imenu_f1_up', F1_UP), ('imenu_f1_down', F1_DOWN), ('imenu_avail', AVAIL),
                                *((('imenu_badge_clear', CLEAR_SITE),) if overlay else ())):
        plan.edit(site, jump(site, f[name], len(stock)), f'i menu page 2: {name}', stock)
    plan.features['imenu_page2'] = dict(
        slots=[hex(FIRST_KEY), hex(FIRST_KEY + SLOTS - 1)], cursor_key=hex(CURSOR_KEY),
        list_events=hex(table), thunks=[hex(t | 1) for t in thunks],
        items=[dict(key=item['key'], code=hex(item['code']), slot=item['slot'], image=hex(image), control_id=hex(ident),
                    placeholder=hex(item['placeholder'])) for item, image, ident in zip(items, item_images, ids)],
        lookup_entries=hex(entries),
        carrier_pool=[hex(cr['code']) for cr in carriers],
        carrier_table=hex(carrier_tbl),
        ext_table=hex(ext_tbl),
        borrows={b['key']: dict(carrier=hex(b['carrier']), kind=hex(b['kind']), vkey=hex(b['vkey']), bit=b['bit'],
                                ext_idx=b['ext_idx'], title_entry=hex(b['title_entry']),
                                cell_images=hex(b['cell_images']), images=hex(b['images']),
                                refs=hex(b['refs']), ref_count=b['ref_count'])
                 for b in borrows},
        list_tables=dict(ascii=hex(ascii_table), unicode=hex(unicode_table)),
        functions={k: hex(v | 1) for k, v in f.items()},
        flip='up on the top row / down on the bottom row of the photo i menu and the f1 grid',
        page1_items='extension items on page 1 too (WIM1), the stock setting keeps its item',
        always_available=hex(AVAIL[0]), lut_picker=False,
        double_row_strips=['grain', 'soft', 'plut', 'stamp'],
        badge=(dict(box=[BADGE_X, BADGE_Y, BADGE_W, BADGE_H], text=['1/2', '2/2']) if overlay else None),
        stock_setting_written=False, camera_verified=False)
