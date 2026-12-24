# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""The one scrolling list of every extension page.

Each page is a stock list: geometry for one screen (MAX_ROWS), the header's low half the
total rows and its high half the rows a screen. The stock code then does the paging for
keys, dial and touch alike, keeps the first visible row in page +24 (always a multiple of
the rows a screen) and the cursor in +22, and draws the scrollbar. The highlighted row is
+22 plus +24, the row OK takes.

Text comes in two ways:
  own slots     every row has its own text slots, written by the global refresh. Nothing
                more to do: feature pages, the root and the category pages.
  screen ring   row i takes slots[i % MAX_ROWS], for lists longer than their slots (Status,
                Photo LUT, Cloud Color, the choice picker, Mods). The page's row writer
                fn(page object) writes the rows from +24 on; it runs when the page opens
                and draws, and through rows_build_hook whenever the stock list rebuilds its
                row widgets after moving the window.
"""
from ...assembly import constant as c, invoke as n
from .layout import EMPTY_SLOT, MAX_ROWS

# Stock list row-widget rebuild (page, hide). Every stock path that moves the window stores
# +24 and calls it. The first ten bytes (push.w {r0,r1,r4-r11,lr}; movs r5,r0;
# mov.w r6,#0) are replayed by the hook.
ROWS_BUILD = 0x1045C99C
ROWS_BUILD_ENTRY = bytes.fromhex('2de9f34f 0500 4ff00006')


def ring(slots, rows):
    """The text slot of each of ROWS rows on a screen ring of MAX_ROWS slots."""
    if len(slots) != MAX_ROWS or len(set(slots)) != MAX_ROWS:
        raise ValueError(f'A screen ring needs {MAX_ROWS} different text slots')
    return tuple(slots[i % MAX_ROWS] for i in range(rows))


def check_rows(index, rows, has_writer):
    """ROWS: (label slot, value slot) of each row of page INDEX. No two rows of a screen may
    share a slot, and rows that share one across screens need a row writer."""
    for part in zip(*rows):
        for first in range(0, len(part), MAX_ROWS):
            screen = [slot for slot in part[first:first + MAX_ROWS] if slot != EMPTY_SLOT]
            if len(set(screen)) != len(screen) and len(rows) > MAX_ROWS:
                raise ValueError(f'Owned menu page {index}: two rows of a screen share a text slot')
        used = [slot for slot in part if slot != EMPTY_SLOT]
        if len(set(used)) != len(used) and len(rows) > MAX_ROWS and not has_writer:
            raise ValueError(f'Owned menu page {index}: rows share text slots but no row writer fills them')


def hook_code(f, writers):
    """rows_build_hook: writers is [(page index, row writer function name)]."""
    cases = ''.join(f"{c('r3', index)}cmp r2,r3;bne rb_not_{index};mov r0,r4;{n(f[name])}b rb_skip;rb_not_{index}:"
                    for index, name in writers)
    return ('cmp r1,#0;bne rb_orig;cmp r0,#0;beq rb_orig;push {r0-r4,lr};mov r4,r0;'
            f'ldrh r2,[r4,#2];{cases}'
            'rb_skip:pop {r0-r4,lr};'
            'rb_orig:push.w {r0,r1,r4-r11,lr};movs r5,r0;mov.w r6,#0;'
            f"{c('r12', ROWS_BUILD + 10 + 1)}bx r12;")


def header_code(offset):
    """fn(page r0, rows r1): the page's header copied to page + OFFSET (28 bytes of its state)
    with ROWS as the total, for lists whose length is only known when they open."""
    return (f'push {{r4,lr}};{c("r4", offset)}add r4,r0,r4;ldr r2,[r0,#40];cmp r2,r4;beq set;'
            'movs r3,#0;cp:ldr r12,[r2,r3];str r12,[r4,r3];adds r3,#4;cmp r3,#28;blo cp;'
            f'set:mov r2,r1;cmp r2,#{MAX_ROWS};it hi;movhi r2,#{MAX_ROWS};orr r1,r1,r2,lsl #16;'
            'str r1,[r4,#20];dmb ish;str r4,[r0,#40];pop {r4,pc};')
