# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""The one kind of extension settings page: a feature declares its rows, this module writes
the code (text, opening, scrolling, OK, picker, saving).

    PAGE = ListPage('soft', 983, 'Soft focus',
                    [Pick('Style', STYLES), Pick('Strength', LEVELS, field=8, default=1)],
                    slots=..., save=Save(b'WLS1', 'WL-SOFT.CFG', ...))

Rows:
  Option  one choice of the page's own value. OK stores it, saves and goes back; '*' marks
          the current one. The options come first; row i is choice i.
  Pick    a setting of its own: its value stands in the right column, OK opens the shared
          choice picker (menu/picker.py).
  Row     anything else: assembly for the right column and for OK.

A page has any number of rows: longer ones scroll (menu/scroll.py). The text slots of the
title and the rows on the screen are one ring for all pages (menu/slots.py page_rows),
written while the page opens, draws or scrolls; a page owns only the two slots of its row in
the parent page (label and value), the only ones its <key>_labels writes in the global refresh.

Functions made for page <key>: _get (state or 0), _labels, _page_labels, _open, _action,
_pick_<name>, with Save also _save / _restore / _close, with choice also _choice (the stored
option for other tasks). The state after the 44-byte page object: +0 the option, +4 the
settings fd, the rest is the feature's.

Assembly fragments (all optional) may use r0-r3 and r12 unless they say otherwise.
"""
import struct
from dataclasses import dataclass, field as _field, replace

from ...assembly import assemble, constant as c, invoke as n
from .layout import EMPTY_SLOT, MAX_ROWS
from .scroll import ring
from .slots import BLOCKS, shared
from .ui import list_top

MS_CLOCK, UI_SERVICE_PHASE, CREATE_AFTER_MS = 0xC18EB098, 0xC181F6FC, 3000
SHOW_PAGE, SET_FOCUS = 0x1045F732, 0x1045D54C
SHARED_RING = shared('page_rows', 'pages')


@dataclass
class Option:
    text: object                 # English, or (English, (Simplified, Traditional))


@dataclass
class Pick:
    text: object
    options: tuple
    field: int = 0               # state word
    default: int = 0             # choice without state or with a stored value out of range
    xor: int = 0                 # stored word = choice ^ xor
    name: str = ''               # of the callback <key>_pick_<name>
    load: str = ''               # r0 state -> r1 choice (in range)
    store: str = ''              # r4 choice, r6 state; may use r0-r3 and r7
    value: str = ''              # before the choice's text is loaded; 'b put' with another one in r0


@dataclass
class Row:
    text: object
    value: str = ''              # -> r0 the right column's text; r4 the page's option, r5 the row
    ascii: bool = False          # r0 is an ASCII string, not a text resource
    action: str = ''             # OK: r4 page object, r6 state; '' = the page's commit


@dataclass
class Save:
    """A settings record (sound/settings.py): Z30/WL.CFG tag, with the older file of its own."""
    magic: int
    file: str
    enabled: int = 8             # second state word of the record
    enabled_max: int = 0
    options: dict = _field(default_factory=dict)      # further settings_code arguments


def _text(resources, text):
    return resources.alloc(text) if isinstance(text, str) else resources.alloc(*text)


def _table(plan, words):
    return plan.alloc(struct.pack(f'<{len(words)}I', *words))


class ListPage:
    def __init__(self, key, index, title, rows, *, slots, save=None, state_bytes=16, xor=0, default=0,
                 ring_slots=SHARED_RING, wide=False, direct=False, choice=None, focus_current=False,
                 state=None, field=0):
        """slots: (label, value) of the page's row in its parent. xor: stored word = option ^ xor,
        default: the stored word without state. wide: a wide right column. direct: the only row is
        a Pick, and opening the page opens its picker. choice: 'ensure' (restores on first use from
        any task) or 'late' (the same, not before the UI is up). focus_current: open on the option.
        state: the name of the function that returns the state, when it is not the page's own;
        field: the option's word in it."""
        self.PAGE_INDEX, self.key, self.title, self.rows = index, key, title, tuple(rows)
        self.ROWS = len(self.rows)
        self.ROOT_SLOT, self.CURRENT_SLOT = slots
        self.save, self.state_bytes, self.xor, self.default = save, state_bytes, xor, default
        self.WIDE_VALUES, self.direct, self.choice, self.focus_current = wide, direct, choice, focus_current
        self.state, self.field = state, field
        self.options = [row for row in self.rows if isinstance(row, Option)]
        if list(self.rows[:len(self.options)]) != self.options:
            raise ValueError(f'{key}: the options must be the first rows')
        if direct and not (self.ROWS == 1 and isinstance(self.rows[0], Pick)):
            raise ValueError(f'{key}: a direct page has one Pick row')
        self.TITLE_SLOT, marks = ring_slots[0], (len(ring_slots) - 1) // 2
        self.ring = (ring_slots[1:1 + marks], ring_slots[1 + marks:1 + 2 * marks])
        if marks == MAX_ROWS:
            self.LABEL_SLOTS, self.MARK_SLOTS = (ring(part, self.ROWS) for part in self.ring)
        elif self.ROWS <= marks:                       # a short page on a smaller pool
            self.LABEL_SLOTS, self.MARK_SLOTS = (part[:self.ROWS] for part in self.ring)
        else:
            raise ValueError(f'{key}: {self.ROWS} rows need a ring of {MAX_ROWS} slots')
        self.LABEL_SLOT, self.MARK_SLOT = self.LABEL_SLOTS[0], self.MARK_SLOTS[0]

    @property
    def draw(self):
        return None if self.direct else self.key + '_page_labels'

    def _picks(self):
        return [(i, row, f"{self.key}_pick" if self.direct else f"{self.key}_pick_{row.name or i}")
                for i, row in enumerate(self.rows) if isinstance(row, Pick)]

    def reserve(self, plan, f, extra=()):
        """Reserve the page's functions and EXTRA {name: size} of the feature's own, so that the
        fragments given to prepare() can call them. Returns {name: size}."""
        k = self.key
        sizes = {f'{k}_labels': 384, f'{k}_open': 384, f'{k}_action': 320 + 128 * self.ROWS}
        if self.state is None:
            sizes[f'{k}_get'] = 64
        if not self.direct:
            sizes[f'{k}_page_labels'] = 448 + 128 * sum(not isinstance(row, Option) for row in self.rows)
        if self.choice:
            sizes[f'{k}_choice'] = 192
        sizes.update({name: 320 for _, _, name in self._picks()})
        if self.save:
            sizes.update({f'{k}_save': 640, f'{k}_restore': 640, f'{k}_close': 128})
        sizes.update(extra)
        for name, size in sizes.items():
            f[name] = plan.alloc(bytes(size))
        return sizes

    def prepare(self, plan, f, resources, allocation_size, sizes=None, *, page_offset=None, state_offset=None,
                rows=None, load='', summary='', title='', before_open='', after_open='', guard='',
                store='', saved='', commit='', write='', choice_first='', rollback=False, save_options=None):
        """sizes: what reserve() returned (it is called here otherwise); the feature adds the code
        of its own functions to ['codes'] of the result. rows: {row: fields only known in the build}.

        load: -> r4 the option (default: the state word). summary: r4 the option, or the first Pick's
        choice -> r0 the value shown in the parent row. title: -> r0 the title.
        before_open: r0 the menu state block, kept; beq done refuses. after_open: before the page is shown.
        guard: r6 the state, before OK does anything (r5 the row); beq done refuses.
        store: after an option is stored (r5 the word, r6 state). saved: after it is saved (r4 page object).
        commit: replaces storing and saving an option or a plain row (r5 row, r6 state) -> r0 1 when done.
        write: replaces the save call -> r0 1 when done. choice_first: at the start of _choice; b done
        with the row (xor'ed) in r4 ends it. rollback: a failed save puts the previous option back.
        save_options: settings_code arguments only known in the build."""
        k, call = self.key, lambda name: n(f[name])
        field, state = self.field, self.state
        if sizes is None:
            sizes = self.reserve(plan, f)
        self_rows = [replace(row, **(rows or {}).get(i, {})) for i, row in enumerate(self.rows)]
        picks = [(i, self_rows[i], name) for i, _, name in self._picks()]
        page_offset = allocation_size if page_offset is None else page_offset
        state_offset = page_offset + 44 if state_offset is None else state_offset
        own = _text(resources, self.title)
        empty, mark = resources.alloc(''), resources.alloc('*')
        labels = _table(plan, [_text(resources, row.text) for row in self_rows])
        pick_tables, descriptors = {}, {}
        for i, row, name in picks:
            pick_tables[i] = _table(plan, [_text(resources, text) for text in row.options])
            descriptors[i] = plan.alloc(struct.pack('<4I', len(row.options), _text(resources, row.text),
                                                    pick_tables[i], f[name] | 1))
        slot_table = plan.alloc(struct.pack(f'<{len(self.ring[0]) * 2}H', *self.ring[0], *self.ring[1]))
        width = len(self.ring[0])
        get = call(state or f'{k}_get')
        codes = {}
        if self.save:
            from ..sound.settings import settings_code
            chosen = len(self.options) or len(picks[0][1].options)
            persistence = settings_code(
                f, plan.alloc(b'A:\\' + self.save.file.encode() + b'\0'), state_get=f'{k}_get', close=f'{k}_close',
                magic=self.save.magic, enabled_offset=self.save.enabled, selected_offset=0, fd_offset=4,
                enabled_max=self.save.enabled_max, selected_max=chosen - 1, load_sound=False,
                **{**self.save.options, **(save_options or {})})
            codes.update({f'{k}_{new}': persistence[old] for old, new in (
                ('save_settings', 'save'), ('restore_settings', 'restore'), ('settings_close', 'close'))})
        if state is None:
            codes[f'{k}_get'] = f"push {{r4,lr}};{call('get')}cmp r0,#0;beq done;{c('r1', state_offset)}add r0,r0,r1;done:pop {{r4,pc}};"
        if self.options and not load:
            load = (f"{get}movs r4,#{self.default};cmp r0,#0;beq loaded;ldr r4,[r0,#{field}];cmp r4,#{len(self.options) - 1};"
                    f"it hi;movhi r4,#{self.default};loaded:" + (f'eor r4,r4,#{self.xor};' if self.xor else ''))

        def pick_choice(i, row, have_state=False):
            """r1 = the choice of a Pick row."""
            read = row.load or (f'ldr r1,[r0,#{row.field}];' + (f'eor r1,r1,#{row.xor};' if row.xor else '') + f'cmp r1,#{len(row.options) - 1};it hi;movhi r1,#{row.default};')
            return read if have_state else f'{get}movs r1,#{row.default};cmp r0,#0;beq picked_{i};{read}picked_{i}:'
        # Without options r4 is the first Pick's choice: the page's value in its parent.
        current = ''
        if not self.options and picks:
            current = f"{pick_choice(*picks[0][:2])}mov r4,r1;"
        put = lambda slot: f"{c('r1', slot)}movs r2,#0;{call('text')}"
        title_text = title or c('r0', own)
        summary = summary or f"{c('r0', labels if self.options else pick_tables[picks[0][0]])}ldr r0,[r0,r4,lsl #2];"
        codes[f'{k}_labels'] = 'movs r0,#0;bx lr;' if self.ROOT_SLOT == EMPTY_SLOT else f'''push {{r4-r6,lr}};
            {c('r0', own)}{put(self.ROOT_SLOT)}{load or current}{summary}{put(self.CURRENT_SLOT)}
            movs r0,#0;pop {{r4-r6,pc}};'''
        if not self.direct:
            values = ''
            for i, row in enumerate(self_rows):
                if isinstance(row, Pick):
                    text = f"{row.value}{pick_choice(i, row)}{c('r0', pick_tables[i])}ldr r0,[r0,r1,lsl #2];b put;"
                elif isinstance(row, Row) and row.value:
                    text = row.value + ('b put_ascii;' if row.ascii else 'b put;')
                else:
                    continue
                values += f'cmp r5,#{i};bne not_{i};{text}not_{i}:'
            marks = f"cmp r5,r4;bne put;{c('r0', mark)}" if self.options else ''
            slot = lambda column: (f"and r2,r5,#{MAX_ROWS - 1};{c('r1', slot_table + 2 * width * column)}"
                                   f"ldrh r1,[r1,r2,lsl #1];movs r2,#0;")
            codes[f'{k}_page_labels'] = f'''push {{r4-r8,lr}};
                {title_text}{put(self.TITLE_SLOT)}{load}
                movs r5,#0;{call('get')}cmp r0,#0;beq top;{c('r1', page_offset)}add r0,r0,r1;ldrh r5,[r0,#24];
                top:add r7,r5,#{MAX_ROWS};cmp r7,#{self.ROWS};it hi;movhi r7,#{self.ROWS};
                row:cmp r5,r7;bhs done;{c('r0', labels)}ldr r0,[r0,r5,lsl #2];{slot(0)}{call('text')}
                {values}{c('r0', empty)}{marks}
                put:{slot(1)}{call('text')}
                next:adds r5,#1;b row;
                {f"put_ascii:{slot(1)}{call('text_ascii')}b next;" if 'b put_ascii;' in values else ''}
                done:movs r0,#0;pop {{r4-r8,pc}};'''
        if self.direct:
            # The row in the parent opens the picker straight away. menu/ui.py sets this page's
            # parent before every open; it becomes the picker's.
            codes[f'{k}_open'] = f'''push {{r4-r6,lr}};{call('ensure')}cmp r0,#0;beq done;
                {before_open}{c('r1', page_offset + 4)}ldr r5,[r0,r1];
                {pick_choice(0, self_rows[0])}{c('r0', descriptors[0])}mov r2,r5;{call('picker_show')}
                done:movs r0,#0;pop {{r4-r6,pc}};'''
            codes[f'{k}_action'] = f"push {{r4,lr}};{call(f'{k}_open')}pop {{r4,pc}};"
        else:
            first = 'ldr r1,[r1,r4,lsl #2];' if self.focus_current else 'ldr r1,[r1];'
            codes[f'{k}_open'] = f'''push {{r4-r6,lr}};{call('ensure')}cmp r0,#0;beq done;
                {before_open}{list_top(page_offset)}{after_open}{call(f'{k}_page_labels')}
                movs r0,#2;{c('r1', self.PAGE_INDEX)}{n(SHOW_PAGE)}{load if self.focus_current else ''}
                {call('get')}{c('r1', page_offset)}add r0,r0,r1;PAGE_IDS;{first}{n(SET_FOCUS)}
                done:movs r0,#0;pop {{r4-r6,pc}};'''
            actions = ''
            for i, row in enumerate(self_rows):
                if isinstance(row, Pick):
                    act = f"mov r0,r6;{pick_choice(i, row, True)}{c('r0', descriptors[i])}mov r2,r4;{call('picker_show')}"
                elif isinstance(row, Row) and row.action:
                    act = row.action
                else:
                    continue
                actions += f'cmp r5,#{i};bne act_{i};{act}b done;act_{i}:'
            if commit:
                keep, undo = commit, ''
            else:
                keep = ((f'eor r5,r5,#{self.xor};' if self.xor else '') + f'ldr r7,[r6,#{field}];str r5,[r6,#{field}];'
                        f"{store}dmb ish;" + (write or (call(f'{k}_save') if self.save else 'movs r0,#1;')))
                undo = f'str r7,[r6,#{field}];dmb ish;' if rollback else ''
            plain = self.options or commit
            codes[f'{k}_action'] = f'''push {{r4-r8,lr}};mov r4,r0;
                ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{self.ROWS - 1};bhi done;
                {get}cmp r0,#0;beq done;mov r6,r0;{guard}{actions}
                ''' + (f'''{keep}cmp r0,#1;beq back;{undo}
                mov r0,r4;{call('show_error')}b done;
                back:{saved}mov r0,r4;{call('page_return')}''' if plain else '') + 'done:movs r0,#0;pop {r4-r8,pc};'
        # Picker callbacks (r0 choice, r1 picker page): 1 closes the picker, 0 leaves the error popup.
        for i, row, name in picks:
            codes[name] = f'''push {{r4-r8,lr}};mov r4,r0;mov r5,r1;{get}cmp r0,#0;beq done;mov r6,r0;
                {row.store or (f'eor r4,r4,#{row.xor};' if row.xor else '') + f'str r4,[r6,#{row.field}];'}dmb ish;
                {write or (call(f'{k}_save') if self.save else 'movs r0,#1;')}cmp r0,#1;beq done;
                mov r0,r5;{call('show_error')}movs r0,#0;
                done:pop {{r4-r8,pc}};'''
        if self.choice:
            stored = f"{call(f'{k}_get')}movs r4,#{self.default};cmp r0,#0;beq unset;ldr r4,[r0];cmp r4,#{len(self.options) - 1};it hi;movhi r4,#{self.default};unset:"
            # 'late': ensure() reads the card; from a task that runs early in the boot that can hang on slow cards.
            late = (f"{call(f'{k}_get')}cmp r0,#0;bne have;{c('r0', MS_CLOCK)}ldr r0,[r0];{c('r1', CREATE_AFTER_MS)}cmp r0,r1;blo have;"
                    f"{c('r0', UI_SERVICE_PHASE)}ldrb r0,[r0];cmp r0,#0;beq have;") if self.choice == 'late' else ''
            codes[f'{k}_choice'] = f'''push {{r4,lr}};{late}{call('ensure')}have:{choice_first}{stored}
                {f'eor r4,r4,#{self.xor};' if self.xor else ''}done:mov r0,r4;pop {{r4,pc}};'''
        return dict(page_offset=page_offset, state_offset=state_offset,
                    allocation_size=state_offset + self.state_bytes, codes=codes, sizes=sizes)

    def finish(self, plan, f, extension, identifiers):
        """Assemble everything; returns the report entries every page has."""
        ids = _table(plan, identifiers)
        for name, source in extension['codes'].items():
            plan.put(f[name], assemble(source.replace('PAGE_IDS;', c('r1', ids)), f[name], extension['sizes'][name]))
        report = dict(page_index=self.PAGE_INDEX, page_offset=extension['page_offset'],
                      state_offset=extension['state_offset'], controls=list(identifiers),
                      text_slots=dict(title=self.TITLE_SLOT, root=self.ROOT_SLOT, current=self.CURRENT_SLOT,
                                      labels=list(self.LABEL_SLOTS), marks=list(self.MARK_SLOTS)),
                      functions={name: hex(f[name] | 1) for name in extension['sizes']})
        if self.choice:
            report['choice'] = hex(f[f'{self.key}_choice'] | 1)
        return report


def own_slots(name):
    """(label, value) slots of a page's row in its parent: the first two of its block."""
    base, size = BLOCKS[name]
    if size < 2:
        raise ValueError(f'{name} reserves {size} text slots; a page row needs two')
    return base, base + 1
