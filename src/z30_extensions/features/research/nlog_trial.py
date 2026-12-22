# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Research (card builds): read a dormant N-Log/HLG setting as on and let movies record.

Question (docs/nlog-z6-comparison.md): Z30 C1.20 keeps the Z6 N-Log rules. Settings
0x1B01 and 0x1B02 exist with storage and a ROM default 0, but no menu sets them.
Z6 settings map to Z30 by +0x500 here (same read order in Z6 0x10129910 / Z30
0x100809C6, same MovieRecord snapshot slot), so Z6 N-Log 0x1602 is Z30 0x1B02 and Z6
0x1601 (most likely HDMI output data depth 10 bit; stock Z6 N-Log is 10-bit HDMI only)
is Z30 0x1B01. v1 forced 0x1B01 alone, v2 0x1B02 alone; neither changed the image.
Mode 'both' (v3) forces the two together. Nothing is written to the stored settings.

Two edits:
  - every settings read ends in 0x100F303C(key, &value); a hook in front answers the
    forced key with value 1 (return 1, like a found key) and passes every other key on
    to whatever already hooks that entry (m900 in full) or to the stock prologue;
  - the movie record-start check at 0x102AEFA0 (N-Log/HLG on -> message 0x681
    "Cannot record videos while N-Log is set") branches straight to 0x102AEFD0, the
    stock continuation when both settings read 0.

Expected side effects, from the stock readers of 0x1B01/0x1B02: auto power-off is
held off (0x1008E862 standby reasons), some functions that stock disables under
N-Log/HLG are disabled (0x10080A00, 0x10083A92, 0x100858B4), HDMI asks for mode 4
(N-Log) or 2 (HLG). Remove the card file to return to stock.
"""
import struct
from ...assembly import assemble

GETTER = 0x100F303C
GETTER_STOCK = bytes.fromhex('38b50c4600212160')  # push {r3-r5,lr}; mov r4,r1; movs r1,#0; str r1,[r4]
GETTER_RESUME = GETTER + len(GETTER_STOCK)
OTHER_HOOK_PREFIX = bytes.fromhex('004b1847')      # ldr r3,[pc,#0]; bx r3 (m900's jump)
OUR_JUMP_PREFIX = bytes.fromhex('004b1847')

CHECK = 0x102AEFA0
CHECK_STOCK = bytes.fromhex('41f60130')  # movw r0,#0x1b01
CHECK_CONTINUE = 0x102AEFD0
KEYS = {'1b02': (0x1B02,), '1b01': (0x1B01,), 'both': (0x1B01, 0x1B02)}
HOOK_SIZE = 64


def branch_w(site, target):
    """Thumb-2 B.W (T4) from site to target."""
    offset = target - (site + 4)
    if offset % 2 or not -(1 << 24) <= offset < (1 << 24):
        raise ValueError('B.W target out of range')
    imm = (offset >> 1) & 0xFFFFFF
    s = (imm >> 23) & 1
    i1, i2 = (imm >> 22) & 1, (imm >> 21) & 1
    j1, j2 = (1 - (i1 ^ s)), (1 - (i2 ^ s))
    hw1 = 0xF000 | (s << 10) | ((imm >> 11) & 0x3FF)
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | (imm & 0x7FF)
    return struct.pack('<HH', hw1, hw2)


def _take_over_getter(plan):
    """Remove an earlier `ldr r3,[pc];bx r3;.word hook` edit on GETTER and return its hook."""
    from ...platform.z30_120 import BASE
    for edit in plan.edits:
        if edit.offset == GETTER - BASE:
            if len(edit.replacement) != 8 or edit.replacement[:4] != OTHER_HOOK_PREFIX:
                raise ValueError(f'{edit.name}: unexpected hook on the settings read, cannot chain')
            plan.edits.remove(edit)
            return struct.unpack_from('<I', edit.replacement, 4)[0] & ~1
    return None


def add(plan, mode='1b02'):
    keys = KEYS[mode]
    im = plan.image
    if im.read(GETTER, len(GETTER_STOCK)) != GETTER_STOCK:
        raise ValueError('Unexpected stock settings read entry')
    if im.read(CHECK, 4) != CHECK_STOCK:
        raise ValueError('Unexpected stock movie record-start check')
    previous = _take_over_getter(plan)
    hook = plan.alloc(bytes(HOOK_SIZE))
    chain = (f'ldr.w pc,={previous | 1};' if previous else
             f'push {{r3-r5,lr}};mov r4,r1;movs r1,#0;str r1,[r4];ldr.w pc,={GETTER_RESUME | 1};')
    match = f'movw r2,#{keys[0]};uxth r3,r0;cmp r3,r2;'
    for k in keys[1:]:
        match += f'beq nl_on;movw r2,#{k};cmp r3,r2;'
    source = (f'{match}bne nl_next;'
              f'nl_on:movs r0,#1;str r0,[r1];bx lr;'
              f'nl_next:{chain}')
    plan.put(hook, assemble(source, hook, HOOK_SIZE))
    plan.edit(GETTER, OUR_JUMP_PREFIX + struct.pack('<I', hook | 1),
              f'nlog-trial: read {"+".join(f"{k:#06x}" for k in keys)} as 1', GETTER_STOCK)
    plan.edit(CHECK, branch_w(CHECK, CHECK_CONTINUE), 'nlog-trial: skip the N-Log/HLG record block', CHECK_STOCK)
    plan.features['nlog_trial'] = dict(mode=mode, keys=[hex(k) for k in keys], hook=hex(hook | 1),
                                       chained=previous and hex(previous | 1),
                                       record_check=hex(CHECK), continue_at=hex(CHECK_CONTINUE),
                                       stored_setting_unchanged=True, device_verified=False)
