# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Native text slots owned by the extension pages, one reserved block per page.

The stock table at 0xC2013368 holds 300 slots of 51 bytes. STOCK_SLOTS lists every
slot stock code writes with an immediate number or names in a menu row; a further
288 stock call sites compute their slot, so the blocks also sit outside everything
a QEMU session observed there. Slots stay below 256 because the owned code loads
them with 8-bit immediates.
"""

SLOT_COUNT = 256
STOCK_SLOTS = frozenset((*range(14), *range(20, 25), 26, 30, 31, 40, 59, 70, *range(72, 75), 77,
                         *range(79, 83), *range(84, 90), *range(100, 115), 177, *range(190, 200), 215))
BLOCKS = dict(sound_group=(117, 1), zebra=(118, 7), stamp=(126, 19), sound=(145, 28),
              nef=(178, 9), modules=(216, 8), video=(224, 11), aspect=(235, 17), portrait=(200, 11), gyro=(41, 13), trk3d=(60, 7), afcol=(32, 7),
              grain=(90, 9), plut=(54, 5), plut_st=(14, 2),
              # Experimental Fn zebra key page (fn_zebra): no free run of 9 is left, so its
              # labels, marks, title/root and current value take four small free runs.
              fnkey=(16, 3), fnkey2=(27, 3), fnkey3=(75, 2), fnkey4=(115, 1),
              # i-menu page 2 extension items (photo/imenu_page2.py): one label each.
              imenu=(19, 1), imenu2=(25, 1), imenu3=(39, 1), imenu4=(69, 1),
              category=(173, 4),  # one title per category page (menu_framework.CATEGORIES)
              # The status page: title, root value, 4 labels, 4 values (menu_framework.STATUS_SLOTS).
              status=(211, 4), status2=(252, 4), status3=(187, 2),
              # Level type (v98, photo/level_ui.py): its root label and current value; the title,
              # labels and marks share Enhanced AF-C's high slots (SHARED_CHOICE), rewritten
              # whenever one of these pages opens (256..299 are all taken).
              level_root=(71, 1), level_value=(78, 1),
              # ISO double press (v100, photo/iso_double_click_ui.py): the same way.
              isodbl_root=(83, 1), isodbl_value=(116, 1),
              # Soft focus (photo/soft_focus_ui.py): root + current value, shares aftrk choice slots.
              soft_root=(99, 1), soft_value=(189, 1),
              # Portrait skin softening (photo/skin_soften_ui.py): root + current value, shares flock choice slots.
              skin_root=(125, 1), skin_value=(67, 1),
              # Image effects category title (menu/framework.py).
              category_effects=(68, 1))
_owned = [slot for base, size in BLOCKS.values() for slot in range(base, base + size)]
if len(set(_owned)) != len(_owned) or max(_owned) >= SLOT_COUNT or STOCK_SLOTS.intersection(_owned):
    raise ValueError('Text slot blocks overlap each other or stock text')


# The stock table holds 300 slots (0xC2013368, 12-byte entries, every one with its 51-byte
# buffer after boot: QEMU). Stock code writes slots up to 215 (the highest immediate any
# stock writer passes is 199; computed ones come from byte tables or row offsets) and a
# QEMU walk through live view and every seventh stock menu page left 256..299 empty
# (73 pages opened; docs/menu-layout.md). Pages whose own code loads their slot numbers with movw (never an
# 8-bit immediate) take blocks there, after the low slots ran out (2026-12-04).
HIGH_SLOT_COUNT = 300
HIGH_BLOCKS = dict(
    # Enhanced AF-C (2 rows, photo/af_tracker_ui.py), page_slots layout
    aftrk=(256, 7),
    # Focus limit (6 rows, photo/focus_lock_ui.py): title, root, current, 6 labels, 6 marks
    flock=(263, 15),
    # Network priority (3 rows, experimental, connect/net_priority_ui.py), page_slots layout
    netpr=(278, 9),
    # Photo LUT list (photo/photo_lut_ui.py), loaded with movw / ldrh: the "Next page" label,
    # then labels of rows 1..5, marks of rows 1..5 and the page number (row 0 uses plut)
    plut_name=(287, 1),
    # f2 Fn1/Fn2 Photo LUT ASCII label (photo/fn_zebra.py), loaded with movw
    fn_plut=(288, 1),
    plut_rows=(289, 11))
_high = [slot for base, size in HIGH_BLOCKS.values() for slot in range(base, base + size)]
if (len(set(_high)) != len(_high) or min(_high) < SLOT_COUNT or max(_high) >= HIGH_SLOT_COUNT
        or set(BLOCKS).intersection(HIGH_BLOCKS)):
    raise ValueError('High text slot blocks overlap or leave 256..299')
BLOCKS.update(HIGH_BLOCKS)


def page_slots(name, rows):
    """Title, root label, row labels, row marks and current value of a choice page."""
    base, size = BLOCKS[name]
    if 3 + 2 * rows > size:
        raise ValueError(f'{name} needs {3 + 2 * rows} text slots but reserves {size}')
    return base, base + 1, base + 2, base + 2 + rows, base + 2 + 2 * rows


# Two-row choice pages without a block of their own (level type, ISO double press) borrow the
# title, two labels and two marks of the Enhanced AF-C page (aftrk): every page writes them again
# when it opens, so only the page on screen owns them. Root label and value stay their own.
def shared_choice():
    base = HIGH_BLOCKS['aftrk'][0]
    return base, base + 2, base + 4


# Choice pages with 3..6 rows without a block of their own (e.g. skin softening) borrow the
# title, labels and marks of the Focus limit page (flock): both pages rewrite them on open.
def shared_choice_multi():
    base = HIGH_BLOCKS['flock'][0]
    return base, base + 3, base + 9
