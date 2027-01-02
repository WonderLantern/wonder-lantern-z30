# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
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
BLOCKS = dict(sound_group=(117, 1), zebra=(118, 2), stamp=(126, 2), sound=(145, 28),
              nef=(178, 2), modules=(216, 8), video=(224, 11), aspect=(235, 2), portrait=(200, 2), gyro=(41, 2), trk3d=(60, 2), afcol=(32, 2),
              gyroflow=(43, 1), grain=(90, 2), plut=(54, 5), modelook=(96, 2),
              # Title, 8 labels and 8 values of the settings page on the screen (menu/page.py): one
              # ring for all of them. The second, of 7 rows, is for a page opened from such a page.
              page_rows=(128, 17), page_rows2=(237, 15),
              # LUT strength page (photo/photo_lut_strength_ui.py): its root label and current value.
              plut_st=(14, 2),
              # Starlight: row label, value, and the name on its Fn key.
              star=(16, 3),
              # Pre-capture, Live Photo, subject shield, track recovery, AF jump confirm: row label and value.
              precap=(27, 2), live=(75, 2), shield=(180, 2), trkrec=(182, 2), jumpcf=(184, 2),
              # Built-in FaceNetV2 + EyeNet (photo/face_v2_ui.py): row label and value.
              facev2=(65, 2),
              # Built-in BirdNet + BirdEyeNet (photo/bird_v1_ui.py): row label and value.
              birdv1=(92, 2),
              # Tone mode SDR / HLG / N-Log (video/tone_mode_ui.py): row label and value.
              tonemode=(94, 2),
              # 1080p HQ rows of the stock Frame size/frame rate list (research/cmos_window.py).
              hq1080=(62, 3),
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
              # Hyper P (photo/hyperp_ui.py): row label and current value.
              hyperp=(34, 2),
              # Double-tap OK to P (photo/ok_double_tap_ui.py): row label and current value.
              okdt=(36, 2),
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
    # Network priority (3 rows, experimental, connect/net_priority_ui.py): root + value,
    # borrows choice6 on open. Track recovery (photo/track_recover_ui.py) uses these two when that
    # feature is not in the build.
    netpr_root=(278, 1), netpr_value=(279, 1),
    # Red night mode (4 rows, liveview/red_night_ui.py): root + value, borrows choice6 on open.
    rednight_root=(280, 1), rednight_value=(281, 1),
    # Cloud Color / NP3 Direct-ISP (photo/cloud_np3_ui.py): root + value, shares plut_rows + choice6 on open.
    np3_root=(282, 1), np3_value=(283, 1),
    # Open gate rows appended to the stock Frame size/frame rate list (research/cmos_window.py).
    open_gate=(284, 3),
    # The i menu's LUT strip title: "LUT: OFF" / "NN <name>" (photo/imenu_page2.py)
    plut_name=(287, 1),
    # f2 Fn1/Fn2 Photo LUT ASCII label (photo/fn_zebra.py), loaded with movw
    fn_plut=(288, 1),
    # Photo LUT list (photo/photo_lut_ui.py), loaded with movw / ldrh: labels of screen rows
    # 1..7, then marks of screen rows 1..4 (row 0 uses plut's label and mark)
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


# Shared slot pools. Slots are owned per page: every slot in BLOCKS belongs to the page that
# reserved it, and the framework's global refresh (menu `labels`, run on every extension
# page draw) may only write a page's OWN slots. The low and high free slots ran out, so a
# few pages also share a pool: a pool slot is written only while one of its pages opens
# or draws, so the page on screen owns it. A pool slot must never be written by the global
# refresh (that is how the Status info rows overwrote Focus limit / skin softening).
SHARED_POOLS = dict(
    # Every settings page (menu/page.py) and, one level deeper, the page opened from one.
    page_rows=dict(slots=tuple(range(128, 145)), pages=('pages',)),
    page_rows2=dict(slots=tuple(range(237, 252)), pages=('cdispd', 'tcpph')),
    # Mods detail (the block of Enhanced AF-C, whose own two are 257 and 262).
    choice2=dict(slots=(256, 258, 259, 260, 261), pages=('modsd',)),
    # The choice picker, the Status page's rows and the long lists (the block of Focus limit,
    # whose own two are 264 and 265). Never a settings page: the picker opens on top of one.
    choice6=dict(slots=(263, *range(266, 278)), pages=('status', 'plut', 'picker', 'np3', 'mods', 'modsd')),
    # Photo LUT list rows; the picker takes the last four for the 7th and 8th row of a screen.
    plut_rows=dict(slots=tuple(range(289, 300)), pages=('plut', 'np3', 'picker', 'mods')),
)
_pooled = [slot for pool in SHARED_POOLS.values() for slot in pool['slots']]
if len(set(_pooled)) != len(_pooled) or not set(_pooled) <= {*_owned, *_high}:
    raise ValueError('Shared text slot pools overlap or leave the reserved blocks')


def shared(pool, page):
    """The slots of a shared pool, for one of its declared pages (written on open / draw only)."""
    if page not in SHARED_POOLS[pool]['pages']:
        raise ValueError(f'{page} is not a member of the shared text slot pool {pool}')
    return SHARED_POOLS[pool]['slots']


def check_refresh(writers):
    """writers: {owner: slots it writes in the global refresh}. Each slot has one owner and
    lies outside every shared pool; raises ValueError naming the conflict otherwise."""
    pooled = {slot: name for name, pool in SHARED_POOLS.items() for slot in pool['slots']}
    seen = {}
    for owner, slots in writers.items():
        for slot in set(slots):
            if slot in pooled:
                raise ValueError(f'Text slot {slot} is in the shared pool {pooled[slot]} but {owner} '
                                 'writes it in the global menu refresh')
            if seen.setdefault(slot, owner) != owner:
                raise ValueError(f'Text slot {slot} is written in the global menu refresh by both '
                                 f'{seen[slot]} and {owner}')
