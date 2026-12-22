# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Native highlight display in photo live view, with a pattern and threshold of its own.

The native callback derives the effective pattern 0x189A from the movie pattern 0x1182. In
photo mode the hook replaces that input: pattern in the low byte, threshold index + 1 in the
second byte, so a change of either is a property change and reaches the request builder
0x1044F398. The builder takes the pattern as a byte (stock uxtb); its hook uses the second
byte, when set, in place of the movie threshold 0x1183. In movie mode that byte is 0.
"""
from ...assembly import assemble, invoke, jump, constant
from .zebra_ui import PATTERN_FIELD, THRESHOLD_FIELD, THRESHOLD_XOR

GATES = (
    # Each window starts at the return address of bl 0x1016fef4 and ends right after bl 0x10164526
    # (no call returns inside the window).
    (0x101777EC, bytes.fromhex('0446' '0bf0ff00' 'ecf798fe'),
     'mov r4, r0; and r0, fp, #0xff;', 'Photo zebra effective-pattern gate'),
    (0x10177916, bytes.fromhex('0746' '1198' '0024' 'c0b2' 'ecf702fe'),
     'mov r7, r0; ldr r0, [sp, #0x44]; movs r4, #0; uxtb r0, r0;', 'Photo zebra availability gate'),
)

# Request builder, right after its read of 0x189A (r0) and 0x1183 (r8): no call or branch inside.
BUILDER = (0x1044F3C2, bytes.fromhex('1a49' 'b9f1000f' '4ff00006' 'c0b2'))
BUILDER_STATE = 0xC1821E24
PATTERN_LOCAL = 0x3C    # stack slot of the pattern in the effective-pattern callback


def add(plan):
    # These callbacks consume the same 34-property dependency record. Validate
    # the binding as well as both instructions before changing mode eligibility.
    if plan.image.words(0x114E8F8C, 6) != (
            0x1182, 0, 0x114E08B0, 0x114E611C, 0x101776FF, 0x1017784B):
        raise ValueError('Unexpected native highlight callback binding')
    if plan.image.words(0x114E08B0, 2) != (34, 0x114E0828):
        raise ValueError('Unexpected native highlight dependency list')
    if plan.image.words(0x1044F42C, 1) != (BUILDER_STATE,):
        raise ValueError('Unexpected native highlight request builder')
    control = plan.features['photo_zebra_control']
    get = plan.features['menu_framework']['functions']['get']
    # The pushes below take 24 bytes. A gate that rejects later still clears the stock slot.
    own = f"""ldr r1,[r0,#{PATTERN_FIELD}];and r1,r1,#1;adds r1,#1;
        ldr r2,[r0,#{THRESHOLD_FIELD}];eor r2,r2,#{THRESHOLD_XOR};and r2,r2,#7;adds r2,#1;
        orr r1,r1,r2,lsl #8;str r1,[sp,#{PATTERN_LOCAL + 24}];"""
    switch = lambda store: f"""cmp r5,#0;bne switch_done;
        push {{r0-r3,r12,lr}};{invoke(int(get,16))}cmp r0,#0;beq disabled;
        {constant('r1',control['state_offset'])}add r0,r0,r1;ldr r3,[r0];cmp r3,#1;bne disabled;{store}
        pop {{r0-r3,r12,lr}};b switch_done;
        disabled:pop {{r0-r3,r12,lr}};b reject;
        switch_done:"""
    hooks = []
    for (address, expected, preamble, name), peaking, accept, reject, store in zip(
            GATES, ('r4', 'r7'), (0x1017780C, 0x10177938), (0x10177820, 0x1017794C), (own, '')):
        entry = plan.address
        code = assemble(f'''
            {preamble}
            push {{r2, r12}};
            {invoke(0x10164526)}
            pop {{r2, r12}};
            {switch(store)}
            push {{r1}};
            cmp r5, #0; bne restore;
            movw r1, #0x2a1; tst r6, r1;
            pop {{r1}}; bne reject;
            b peaking;
          restore:
            pop {{r1}};
          peaking:
            cmp {peaking}, #3; bne reject;
            ldr.w pc, ={accept | 1};
          reject:
            ldr.w pc, ={reject | 1};
        ''', entry, 192)
        plan.alloc(code)
        plan.edit(address, jump(address, entry, len(expected)), name, expected)
        hooks.append(dict(site=hex(address), entry=hex(entry | 1), size=len(code)))
    address, expected = BUILDER
    entry = plan.address
    code = assemble(f'''
        ubfx r1, r0, #8, #8; cbz r1, movie; sub.w r8, r1, #1;
      movie:
        {constant('r1', BUILDER_STATE)}
        mov.w r6, #0; uxtb r0, r0; cmp.w r9, #0;
        ldr.w pc, ={address + len(expected) | 1};
    ''', entry, 64)
    plan.alloc(code)
    plan.edit(address, jump(address, entry, len(expected)), 'Photo zebra threshold', expected)
    hooks.append(dict(site=hex(address), entry=hex(entry | 1), size=len(code)))
    plan.features['photo_zebra'] = dict(
        pattern_property='0x1182', threshold_property='0x1183',
        effective_pattern_property='0x189a', native_threshold_levels=8,
        patches=[hex(address) for address, _, _, _ in GATES] + [hex(BUILDER[0])],
        hooks=hooks,
        controls='Photo switch, pattern and threshold, independent of the movie highlight settings',
        switch_default=0, switch_settings_file='WL-ZEBRA.CFG',
        remaining_native_gates=True, native_request_builder_unchanged=False,
        camera_verified=False, realtime_pixels_verified=False,
        capture_file_integrity_verified=False)
