# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Photo zebra page: switch, pattern and threshold of its own, apart from the movie settings.

Every row opens the shared choice picker. Saved in Z30/WL.CFG (tag WLZ1).
State after the 44-byte page object (16 bytes); all zero is the default:
  +0  switch (0 OFF, 1 ON); the Fn key flips it too (fn_zebra.py)
  +4  settings fd
  +8  pattern (0 stock pattern 1, 1 stock pattern 2)
  +12 threshold: stock index XOR 1, so that 0 (also what records written before this
      setting restore) is index 1 = 248, the stock default
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import BLOCKS

PAGE_INDEX = 963
ROWS = 3
SWITCH_ROW, PATTERN_ROW, THRESHOLD_ROW = range(ROWS)
# The block's seven slots: the title is also the root label and row 0's label, and row 0's
# value (ON / OFF) is also the page's current value in the parent menus.
TITLE_SLOT = ROOT_SLOT = LABEL_SLOT = BLOCKS['zebra'][0]
MARK_SLOT = LABEL_SLOT + ROWS
CURRENT_SLOT = MARK_SLOT + SWITCH_ROW
MAGIC = 0x315A4C57  # WLZ1
PATTERN_FIELD, THRESHOLD_FIELD = 8, 12
PATTERNS = ('Pattern 1', 'Pattern 2')
THRESHOLDS = ('255', '248', '235', '224', '213', '202', '191', '180')   # stock order
THRESHOLD_XOR = 1
SIZES = dict(zebra_get=96, zebra_labels=320, zebra_open=160, zebra_action=256,
             zebra_pick_switch=64, zebra_pick_pattern=64, zebra_pick_threshold=64, zebra_commit=192,
             zebra_save=640, zebra_restore=640, zebra_close=128)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker (menu/picker.py): the rows call picker_show."""
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    table = lambda items: plan.alloc(struct.pack(f'<{len(items)}I', *items))
    titles = [resources.alloc(s) for s in ('Photo zebra', 'Pattern', 'Threshold')]
    options = [table([resources.alloc(s) for s in texts]) for texts in (('OFF', 'ON'), PATTERNS, THRESHOLDS)]
    labels, values = table(titles), table(options)
    descriptors = table([plan.alloc(struct.pack('<4I', count, title, option, f[callback] | 1))
                         for count, title, option, callback in zip(
                             (2, len(PATTERNS), len(THRESHOLDS)), titles, options,
                             ('zebra_pick_switch', 'zebra_pick_pattern', 'zebra_pick_threshold'))])
    path = plan.alloc(b'A:\\WL-ZEBRA.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='zebra_get', close='zebra_close',
        magic=MAGIC, enabled_offset=PATTERN_FIELD, selected_offset=0, fd_offset=4,
        enabled_max=len(PATTERNS) - 1, selected_max=1, load_sound=False, restore_enabled=True,
        extra_offset=THRESHOLD_FIELD, extra_max=len(THRESHOLDS) - 1)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'zebra_save'), ('restore_settings', 'zebra_restore'),
        ('settings_close', 'zebra_close'))}
    codes['zebra_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # Row values as choice numbers: r5 switch, r6 pattern, r7 threshold (stock index).
    choices = f'''{call('zebra_get')}movs r5,#0;movs r6,#0;movs r7,#{THRESHOLD_XOR};cmp r0,#0;beq ready;
        ldr r5,[r0];and r5,r5,#1;ldr r6,[r0,#{PATTERN_FIELD}];and r6,r6,#1;
        ldr r7,[r0,#{THRESHOLD_FIELD}];eor r7,r7,#{THRESHOLD_XOR};and r7,r7,#{len(THRESHOLDS) - 1};
        ready:'''
    codes['zebra_labels'] = f'''push {{r4-r7,lr}};sub sp,#12;
        {choices}str r5,[sp];str r6,[sp,#4];str r7,[sp,#8];movs r4,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];add r1,r4,#{LABEL_SLOT};movs r2,#0;{call('text')}
        {c('r0',values)}ldr r0,[r0,r4,lsl #2];ldr r1,[sp,r4,lsl #2];ldr r0,[r0,r1,lsl #2];
        add r1,r4,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r4,#1;cmp r4,#{ROWS};bne loop;
        movs r0,#0;add sp,#12;pop {{r4-r7,pc}};'''
    codes['zebra_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        ZEBRA_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['zebra_action'] = f'''push {{r4-r8,lr}};mov r4,r0;
        ldrh r8,[r4,#22];ldrh r0,[r4,#24];add r8,r8,r0;cmp r8,#{ROWS - 1};bhi done;
        {choices}mov r1,r5;cmp r8,#{PATTERN_ROW};it eq;moveq r1,r6;it hi;movhi r1,r7;
        {c('r0',descriptors)}ldr r0,[r0,r8,lsl #2];mov r2,r4;{call('picker_show')}
        done:movs r0,#0;pop {{r4-r8,pc}};'''
    # Picker callbacks (r0 choice, r1 picker page): store, then the shared commit.
    for name, field, convert in (('switch', 0, ''), ('pattern', PATTERN_FIELD, ''),
                                 ('threshold', THRESHOLD_FIELD, f'eor r4,r4,#{THRESHOLD_XOR};')):
        codes[f'zebra_pick_{name}'] = f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;
            {call('zebra_get')}cmp r0,#0;beq done;{convert}str r4,[r0,#{field}];dmb ish;
            mov r0,r5;{call('zebra_commit')}
            done:pop {{r4-r6,pc}};'''
    # Notify the native pattern dependency and put the movie pattern back: the effective
    # pattern (zebra.py) is derived again on menu return. Then save; 1 closes the picker.
    codes['zebra_commit'] = f'''push {{r4-r6,lr}};mov r4,r0;
        movw r0,#0x1182;{n(0x10465984)}mov r6,r0;cmp r6,#2;bhi save;
        movw r0,#0x1182;movs r1,#0;cmp r6,#0;it eq;moveq r1,#1;{n(0x10465990)}
        movw r0,#0x1182;mov r1,r6;{n(0x10465990)}
        save:{call('zebra_save')}cmp r0,#1;beq done;
        mov r0,r4;{call('show_error')}movs r0,#0;
        done:pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset+16, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['zebra_open'] = extension['codes']['zebra_open'].replace('ZEBRA_IDS;', c('r1',ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['photo_zebra_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='WL-ZEBRA.CFG',
        pattern_offset=extension['state_offset'] + PATTERN_FIELD,
        threshold_offset=extension['state_offset'] + THRESHOLD_FIELD,
        patterns=list(PATTERNS), thresholds=list(THRESHOLDS), default_pattern=0, default_threshold=1,
        restore_policy='First custom-menu initialization; OFF before initialization',
        functions={k: hex(f[k]|1) for k in SIZES}, physical_verified=False)
