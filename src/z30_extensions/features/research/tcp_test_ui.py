# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Quick Share and optional AirDrop LAN or AWDL trials. Extensions sends the newest JPG, while
the playback i menu sends the displayed photo. OK on Result refreshes the task status."""

import struct
from functools import partial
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
# The two persistent slots of the parent row double as the two playback labels.
# A playback row cannot borrow the page's transient text slots.
SHARING = ListPage(
    'tcptst',
    PAGE_INDEX,
    'Quick Share',
    [PAGE.rows[0], Row('Quick Share'), Row('AirDrop newest'), *PAGE.rows[2:5], Row('BLE advert'), Row('Rename advert')],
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


def prepare(plan, f, resources, allocation_size, *, page=PAGE):
    trial = plan.features['tcp_test']
    sizes = page.reserve(plan, f)
    # render writes this page's texts again; then the stock redraw request (as menu/ui.py's action).
    redraw = f'mov r0,r4;{n(f["render"])}{c("r0", 0x10453AC3)}movs r1,#3;movs r2,#7;{n(0x10453FAC)}'
    start = lambda name: dict(action=_call(plan, name) + redraw)
    rows = [
        dict(value=c('r0', int(trial['state'], 16) + tcp_test.PHONE_TEXT), ascii=True, action=n(f['tcpph_open'])),
        start('start_connect'),
    ]
    title, summary = '', 'OK'
    native = trial.get('airdrop', {}).get('awdl', False)
    if page is SHARING:
        title = c('r0', resources.alloc('Quick Share / AirDrop'))
        summary = 'AirDrop (AWDL)' if native else 'AirDrop (LAN)'
        rows[1]['value'] = c('r0', resources.alloc('Newest JPG'))
        hint = 'AWDL trial' if native else 'IP in AIRDROP.BIN'
        rows.append(dict(value=c('r0', resources.alloc(hint)), **start('start_airdrop')))
    rows.append(dict(value=c('r0', int(trial['status'], 16)), ascii=True, action=redraw))
    rows.extend(start(command) for command in ('start', 'start_ap', 'start_ble'))
    if native:
        rows[-1]['value'] = c('r0', resources.alloc('AirDrop wake'))
        rows.append(dict(text='Find AirDrop', **start('start_awdl_scan')))
    else:
        rows.append(start('start_name'))
    return page.prepare(
        plan,
        f,
        resources,
        allocation_size,
        sizes=sizes,
        title=title,
        summary=c('r0', resources.alloc(summary)),
        rows=dict(enumerate(rows)),
    )


# The stock i menu of playback: page 0x2D of page group 3, 13 rows of which stock hides some as it opens
# (by control ID, so a row at the end moves nothing). Every row has its own event table; PLAYBACK_BACK
# closes the menu and shows the picture again, as the stock back key does.
PLAYBACK_MENU, PLAYBACK_ROWS = 0xC183F468 + 0x2D * 44, 13
PLAYBACK_BACK, PLAYBACK_BACK_EVENT, PLAYBACK_OK = 0x1051DDA6, 0x24F, {0x256, 0x25B, 0x27E}
TEXT_ROW, UTF16_ROW = 0x1200, 0x3000  # the row flags: a stock row's, with a text slot


def _playback_events(plan, table, command):
    """Keep stock navigation in each copy and replace only the three OK handlers."""
    send = plan.alloc(bytes(48))
    code = f'push {{r3,lr}};{_call(plan, command)}pop {{r3,lr}};{c("r12", PLAYBACK_BACK | 1)}bx r12;'
    plan.put(send, assemble(code, send, 48))
    words, seen = [], set()
    for k in range(64):
        event, handler, predicate, destination = plan.image.words(table + 16 * k, 4)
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
    return send | 1, struct.pack(f'<{len(words)}I', *words)


def install_playback_row(plan, f, page, menu):
    """Append send actions to the stock playback i menu without moving stock rows."""
    from ..menu import text as ui_text

    im = plan.image
    source = im.rom(im.words(PLAYBACK_MENU + 40, 1)[0])
    header = im.words(source, 7)
    if im.words(PLAYBACK_MENU, 1)[0] != 0x2D0003 or header[5] != 7 << 16 | PLAYBACK_ROWS:
        raise ValueError('Unexpected stock playback i menu')
    stock = im.read(header[3], PLAYBACK_ROWS * 28)
    actions = [('tcp_test_playback', 'playback', page['root_slot'])]
    if 'airdrop' in plan.features['tcp_test']:
        actions.append(('airdrop_playback', 'playback_airdrop', page['value_slot']))
    table = im.words(header[4], 1)[0]
    handlers = [_playback_events(plan, table, command) for _, command, _ in actions]
    rows = []
    for flags in (TEXT_ROW, UTF16_ROW):
        extra = b''.join(
            struct.pack('<7I', slot, 0xFFFF, 0xFFFF, 3, flags, 0xFFFF, ident)
            for (_, _, slot), ident in zip(actions, menu['ids'], strict=True)
        )
        rows.append(plan.alloc(stock + extra))
    ui_text.configure_entry(plan, f, *rows, menu['select'])
    pointers = []
    for index, (key, _, slot) in enumerate(actions):
        send, data = handlers[index]
        events = plan.alloc(data)
        pointers.append(events)
        plan.features[key] = dict(
            page=hex(PLAYBACK_MENU),
            row=PLAYBACK_ROWS + index,
            control_id=menu['ids'][index],
            label_slot=slot,
            events=hex(events),
            send=hex(send),
            camera_verified=False,
        )
    dispatch = plan.alloc(im.read(header[4], PLAYBACK_ROWS * 4) + struct.pack(f'<{len(pointers)}I', *pointers))
    plan.edit(source + 12, struct.pack('<2I', rows[0], dispatch), 'Quick Share trial: playback i menu rows')
    plan.edit(source + 20, struct.pack('<I', header[5] + len(actions)), 'Quick Share trial: playback i menu row count')


def finish(plan, f, extension, identifiers):
    spec = extension['spec']
    plan.features['tcp_test_control'] = dict(spec.finish(plan, f, extension, identifiers), camera_verified=False)


def finish_phones(plan, f, extension, identifiers):
    plan.features['tcp_test_phones'] = dict(PHONES.finish(plan, f, extension, identifiers), camera_verified=False)


# What menu/framework.py register() takes.
PHONES_PAGE = SimpleNamespace(PAGE_INDEX=PHONES_INDEX, PAGE=PHONES, prepare=prepare_phones, finish=finish_phones)
SHARING_PAGE = SimpleNamespace(
    PAGE_INDEX=PAGE_INDEX, PAGE=SHARING, prepare=partial(prepare, page=SHARING), finish=finish
)
