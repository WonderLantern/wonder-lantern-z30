# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pages of the Quick Share trial: which saved phone gets the photos, sending the newest one, how far
it is, and the older trials. The photo itself is chosen in playback: Quick Share, the last row of the
stock i menu there, sends the picture on the screen (install_playback_row). A trial runs in its own task, so the page does not update by itself: OK on Result shows how far it is."""

import struct
from types import SimpleNamespace

from ...assembly import assemble, constant as c, invoke as n
from ..menu.layout import EMPTY_SLOT
from ..menu.page import ListPage, Row, own_slots
from ..menu.slots import shared
from . import tcp_test

PAGE_INDEX, PHONES_INDEX = 986, 987  # the Mods pages': build.py refuses both in one build
# The subject shield's two slots: that feature is never in the same build.
PAGE = ListPage(
    'tcptst',
    PAGE_INDEX,
    'Quick Share',
    [
        Row('Phone'),
        Row('Send newest'),
        Row('Result'),
        Row('Start TCP test'),
        Row('Start hotspot'),
        Row('Start BLE advert'),
        Row('Rename stock advert'),
    ],
    slots=own_slots('shield'),
    wide=True,
)
# Opened from that page, so the rows of both are in the widget tree: it has a slot ring of its own.
PHONES = ListPage(
    'tcpph',
    PHONES_INDEX,
    'Phone',
    [Row(str(i + 1)) for i in range(tcp_test.PHONE_ROWS)],
    slots=(EMPTY_SLOT, EMPTY_SLOT),
    wide=True,
    ring_slots=shared('page_rows2', 'tcpph'),
)


def _call(plan, name):
    return n(int(plan.features['tcp_test']['functions'][name], 16))


def prepare_phones(plan, f, resources, allocation_size):
    """Before the page that opens it."""
    state, sizes = int(plan.features['tcp_test']['state'], 16), PHONES.reserve(plan, f)
    text = lambda row: c('r0', state + tcp_test.PHONE_LIST + row * tcp_test.ROW_BYTES)
    return PHONES.prepare(
        plan,
        f,
        resources,
        allocation_size,
        sizes=sizes,
        summary=text(0),
        before_open=f'push {{r0,r1}};{_call(plan, "start_phones")}pop {{r0,r1}};',
        guard=f'mov r0,r5;{_call(plan, "pick_phone")}cmp r0,#0;beq done;',  # an empty row
        commit='movs r0,#1;',
        rows={row: dict(value=text(row), ascii=True) for row in range(PHONES.ROWS)},
    )


def prepare(plan, f, resources, allocation_size):
    trial = plan.features['tcp_test']
    sizes = PAGE.reserve(plan, f)
    # render writes this page's texts again; then the stock redraw request (as menu/ui.py's action).
    redraw = f'mov r0,r4;{n(f["render"])}{c("r0", 0x10453AC3)}movs r1,#3;movs r2,#7;{n(0x10453FAC)}'
    start = lambda name: dict(action=_call(plan, name) + redraw)
    ok = resources.alloc('OK')
    return PAGE.prepare(
        plan,
        f,
        resources,
        allocation_size,
        sizes=sizes,
        summary=c('r0', ok),
        rows={
            0: dict(
                value=c('r0', int(trial['state'], 16) + tcp_test.PHONE_TEXT), ascii=True, action=n(f['tcpph_open'])
            ),
            1: start('start_connect'),
            2: dict(value=c('r0', int(trial['status'], 16)), ascii=True, action=redraw),
            3: start('start'),
            4: start('start_ap'),
            5: start('start_ble'),
            6: start('start_name'),
        },
    )


# The stock i menu of playback: page 0x2D of page group 3, 13 rows of which stock hides some as it opens
# (by control ID, so a row at the end moves nothing). Every row has its own event table; PLAYBACK_BACK
# closes the menu and shows the picture again, as the stock back key does.
PLAYBACK_MENU, PLAYBACK_ROWS = 0xC183F468 + 0x2D * 44, 13
PLAYBACK_BACK, PLAYBACK_BACK_EVENT, PLAYBACK_OK = 0x1051DDA6, 0x24F, {0x256, 0x25B, 0x27E}
TEXT_ROW, UTF16_ROW = 0x1200, 0x3000  # the row flags: a stock row's, with a text slot


def install_playback_row(plan, f, page, menu):
    """Append Quick Share to the playback i menu (menu/framework.py, native menus)."""
    from ..menu import text as ui_text

    im = plan.image
    source = im.rom(im.words(PLAYBACK_MENU + 40, 1)[0])
    header = im.words(source, 7)
    if im.words(PLAYBACK_MENU, 1)[0] != 0x2D0003 or header[5] != 7 << 16 | PLAYBACK_ROWS:
        raise ValueError('Unexpected stock playback i menu')
    stock = im.read(header[3], PLAYBACK_ROWS * 28)
    send = plan.alloc(bytes(48))
    plan.put(
        send,
        assemble(
            f'push {{r3,lr}};{_call(plan, "playback")}pop {{r3,lr}};{c("r12", PLAYBACK_BACK | 1)}bx r12;', send, 48
        ),
    )
    words, table, seen = [], im.words(header[4], 1)[0], set()
    for k in range(64):
        event, handler, predicate, destination = im.words(table + 16 * k, 4)
        if event in PLAYBACK_OK:
            handler, predicate = send | 1, 0
            seen.add(event)
        elif event == PLAYBACK_BACK_EVENT and handler == PLAYBACK_BACK | 1:
            seen.add(event)
        words += (event, handler, predicate, destination)
        if event == 0x31E:
            break
    if words[-4] != 0x31E or seen != PLAYBACK_OK | {PLAYBACK_BACK_EVENT}:
        raise ValueError('Unexpected stock playback i menu events')
    rows = [
        plan.alloc(stock + struct.pack('<7I', page['root_slot'], 0xFFFF, 0xFFFF, 3, flags, 0xFFFF, menu['ids'][0]))
        for flags in (TEXT_ROW, UTF16_ROW)
    ]
    ui_text.configure_entry(plan, f, *rows, menu['select'])
    events = plan.alloc(struct.pack(f'<{len(words)}I', *words))
    dispatch = plan.alloc(im.read(header[4], PLAYBACK_ROWS * 4) + struct.pack('<I', events))
    plan.edit(source + 12, struct.pack('<2I', rows[0], dispatch), 'Quick Share trial: playback i menu rows')
    plan.edit(source + 20, struct.pack('<I', header[5] + 1), 'Quick Share trial: playback i menu row count')
    plan.features['tcp_test_playback'] = dict(
        page=hex(PLAYBACK_MENU),
        row=PLAYBACK_ROWS,
        control_id=menu['ids'][0],
        label_slot=page['root_slot'],
        events=hex(events),
        send=hex(send | 1),
        camera_verified=False,
    )


def finish(plan, f, extension, identifiers):
    plan.features['tcp_test_control'] = dict(PAGE.finish(plan, f, extension, identifiers), camera_verified=False)


def finish_phones(plan, f, extension, identifiers):
    plan.features['tcp_test_phones'] = dict(PHONES.finish(plan, f, extension, identifiers), camera_verified=False)


# What menu/framework.py register() takes.
PHONES_PAGE = SimpleNamespace(PAGE_INDEX=PHONES_INDEX, PAGE=PHONES, prepare=prepare_phones, finish=finish_phones)
