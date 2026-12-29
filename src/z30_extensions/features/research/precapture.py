# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pre-capture (docs/jpeg-precapture-queue.md): hook the controller compiled from
research/precapture/jpeg_queue.c into the firmware. Compiling is in tools/precapture_queue_lab.py;
builds use the committed precapture_payload.py.
"""
from ...assembly import assemble, constant, invoke, jump
from . import precapture_osd, sdk_entry_copy

TEXT = 0x24000000               # link address of the payload; its code is position independent
FILE = 0xc1885fa8
ENTER, LEAVE, SAVE, SW2 = 0x100a6e32, 0x100a6e8c, 0x1009fc28, 0x1006384c
SDK_ENTRY_OFFSET = 16396
MEDIA_OFFSET = 16392            # after the queue and the icon's 8-byte draw state
STATE_SIZE = 16400              # without the trace block


def add_hooks(plan, data, queue, *, trace=True, live=None):
    """trace=False: without the two read-only sensor observers (Open gate owns one of the sites).
    live=(state, lp_photo): Live Photo is in the build too. It watches the same photo-file callback,
    so its call runs in this LEAVE hook, and capture.py draws one icon for both."""
    addr = plan.alloc(bytes.fromhex(data['code']))
    f = {name: addr + offset - TEXT for name, offset in data['functions'].items()}
    # Preserve the stock request callbacks on both sides of the SD task.
    # Each BLX is last in its edit, so no return address lies inside the edit.
    def hook(addr, expected, source):
        target = plan.alloc(bytes(128))
        plan.put(target, assemble(source, target, 128))
        old = bytes.fromhex(expected)
        plan.edit(addr, jump(addr, target, len(old)), 'JPEG queue replay', old)

    state = constant('r0', queue)
    callback = plan.alloc(bytes(32))
    plan.put(callback, assemble(f'''
        mov r1,r0;{state}{constant('r12',f['pc_complete']|1)}bx r12;
    ''', callback, 32))
    plan.features['jpeg_callback'] = callback | 1
    # Stock constructs (current, previous, changed, rising, falling). Observe
    # the original pair without mutating the snapshot or calling the SDK.
    hook(0x101e3388, 'a4f5c6762a68301d', f'''
        sub.w r6,r4,#0x18c;ldr r2,[r5];adds r0,r6,#4;
        push {{r0-r3,r12,lr}};ldr r1,[r4];
        {state}{invoke(f['pc_keys'])}
        pop {{r0-r3,r12,lr}};adds r0,r6,#4;ldr.w pc,=0x101e3391;''')
    # Physical SW2 down: suppress bit 0x01 in [0xc23a63c0 + 8] while an owned pre-capture
    # burst or mechanical-shot transition is active, so 0x1020ab86 / 0x10064eb6 sends STOP
    # immediately even while the shutter button stays pressed.
    hook(SW2, 'fb4808b5c06828b1', f'''
        push {{r3,lr}};{state}{invoke(f['pc_sw2'])}
        cbnz r0,skip;{constant('r0', 0xc23a63c0)}ldr r0,[r0,#0xc];cbz r0,zero;
        ldr.w pc,=0x10063855;zero:ldr.w pc,=0x10063861;skip:pop {{r3,pc}};''')
    if plan.image.words(0x102098e4, 1) != (0x0410007f,):
        raise ValueError('Unexpected capture listener table')
    original = plan.alloc(bytes(48))
    plan.put(original, assemble(f'''
        push.w {{r2-r10,lr}};{constant('r2',0x0410007f)}mov r6,r1;
        ldr.w pc,=0x10209745;''', original, 48))
    hook(0x1020973c, '2de9fc47684a0e46', f'''
        mov r2,r1;mov r1,r0;{state}{constant('r3',original|1)}
        {constant('r12',f['pc_input']|1)}bx r12;''')
    hook(ENTER, 'ff4d2146fd486a699047', f'''
        {state}mov r1,r4;{invoke(f['pc_enter'])}
        {constant('r5', FILE)}mov r1,r4;{constant('r0', 0x041a0030)}
        ldr r2,[r5,#0x14];{constant('lr', ENTER+11)}bx r2;''')
    photo_done = f"{constant('r0', live[0])}mov r1,r4;{invoke(live[1])}" if live else ''
    hook(LEAVE, 'e74821466a69401c9047', f'''
        {photo_done}{state}mov r1,r4;{invoke(f['pc_leave'])}
        push {{r0,r1}};mov r1,r4;{constant('r0', 0x041a0031)}
        ldr r2,[r5,#0x14];blx r2;pop {{r1,r2}};
        {state}{invoke(f['pc_ack'])}{constant('lr', LEAVE+11)}bx lr;''')
    hook(SAVE, '0020394605f13002', f'''
        {state}mov r1,r4;mov r2,r7;add r3,r5,#0x30;{invoke(f['pc_intercept'])}
        cmp r0,#1;bne original;
        movs r0,#0;{constant('lr', SAVE+13)}bx lr;
        original:movs r0,#0;mov r1,r7;add.w r2,r5,#0x30;
        {constant('r12', SAVE+9)}bx r12;''')
    if trace:
        # Read-only sensor timing observers: the CMOS serial writer and the drive-type selector.
        # pc_sensor sees r0-r3, r12, lr and then the two stacked arguments.
        hook(0x1019d868, '2de9f04387b00746', f'''
            push {{r0-r3,r12,lr}};mov r2,r1;mov r1,r0;{state}{invoke(f['pc_spi'])}
            pop {{r0-r3,r12,lr}};push.w {{r4-r9,lr}};sub sp,#0x1c;mov r7,r0;
            ldr.w pc,=0x1019d871;''')
        hook(0x1013d7de, '70b503460020dde90445', f'''
            push {{r0-r3,r12,lr}};mov r1,sp;mov r2,lr;{state}{invoke(f['pc_sensor'])}
            pop {{r0-r3,r12,lr}};push {{r4-r6,lr}};mov r3,r0;movs r0,#0;ldrd r4,r5,[sp,#0x10];
            ldr.w pc,=0x1013d7e9;''')
    # Private SDK entry without the half-press AF gate; its address lives in
    # the state block after the media word (+16396, relocated with the tail).
    f['sdk_entry'] = sdk_entry_copy.add(plan)
    if plan.tail_base <= queue < plan.address:
        plan.put(queue + SDK_ENTRY_OFFSET, f['sdk_entry'].to_bytes(4, 'little'))
    if not live:
        precapture_osd.add(plan, queue, f['pc_icon'], queue+16384)
    return f
