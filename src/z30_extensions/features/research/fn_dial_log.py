# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Research (card builds): log the stock settings service while Fn + dial is used.

Question: where does the stock enter its "Fn held with a hold + dial function" state
(which keeps the command dials from changing exposure), and where does a dial step
change exposure when it does not? Read through USB 0x9FF1 ReadMemory
(tools/fn_dial_log.py); nothing is written to the card.

Two entry hooks. Where another feature already hooks the entry (imenu_page2 hooks both),
its edit is taken over: the log runs first and then jumps to that feature's hook, else the
displaced stock instructions are replayed:
  - setting write 0x1021A0C6 (behind SET 0x10465990): every call goes into a ring of
    RING entries (key | 1 << 24, value, caller lr, ms clock);
  - setting read 0x10219F32 (behind GET 0x10465984): only for the Fn1 / Fn2 function
    keys (photo 0x1141 / 0x1144, movie 0x1170 / 0x1173), one row per caller site
    (caller lr, key, last value, count, last ms), SITES rows.

Call probes (PROBES): entry hooks on the dial-mode path and the stock State-2 dial strip.
Each writes a ring entry (2 << 24 | probe << 16 | low half of the logged word, r0, caller
lr, ms clock), the logged word being r1 or what the probe names, then replays its displaced
instructions (PC-relative loads as constants).

Buffer (plan.alloc, in the card tail): +0 magic 'FDL1', +4 ring writes (ldrex/strex),
+8 ring size, +12 site rows, +16 ring, then the site rows.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n, jump

MAGIC = 0x314C4446  # 'FDL1'
RING, SITES = 512, 64           # RING: a power of two
RING_AT, ENTRY = 16, 16
SITES_AT, SITE = RING_AT + RING * ENTRY, 20
BYTES = SITES_AT + SITES * SITE
MS_CLOCK = 0xC18EB098
KEYS = (0x1141, 0x1144, 0x1170, 0x1173)

GET_REAL = 0x10219F32
GET_WINDOW = 10            # push {r4,lr}; mov r4,r0; bl 0x10219F04; cmp r0,#0
GET_CALL, GET_RESUME = 0x10219F04, 0x10219F3C
SET_REAL = 0x1021A0C6
SET_STOCK = bytes.fromhex('2de9f0410027054680b2')  # push.w {r4-r8,lr}; movs r7,#0; mov r5,r0; uxth r0,r0
SET_RESUME = SET_REAL + len(SET_STOCK)
SIZES = dict(fdl_set=128, fdl_get=192, fdl_get_tramp=48)
# name, site, window, displaced instructions (replayed), resume, logged word (assembly into r2)
PROBES = (
    ('dial_mode', 0x10085426, bytes.fromhex('70b50446ff48'), 10,
     'push {r4-r6,lr};mov r4,r0;' + c('r0', 0xC1811B3C) + 'mov r5,r1;ldrb r0,[r0,#0x1e];', 0x10085430,
     c('r2', 0xC1811B3C) + 'ldrb r2,[r2,#0x1e];'),
    ('ui_mode', 0x1052E242, bytes.fromhex('2de9f041'), 10,
     'push.w {r4-r8,lr};' + c('r6', 0xC2588E6C) + 'mov r4,r0;movs r5,#1;', 0x1052E24C, 'mov r2,r1;'),
    ('strip_state', 0x103DD60A, bytes.fromhex('70b5'), 10,
     'push {r4-r6,lr};' + c('r5', 0xC1829118) + 'mov r4,r0;subs r5,#0xa8;ldrb r0,[r5];', 0x103DD614,
     'mov r2,r1;'),
    ('strip_type', 0x103DFEAC, None, 8,
     c('r1', 0xC201A2A0) + 'push {r4,lr};subs r1,#0x18;' + c('r2', 0xC1829118), 0x103DFEB4, 'mov r2,r1;'),
    ('strip_items', 0x103DFF2E, bytes.fromhex('70b5'), 10,
     'push {r4-r6,lr};' + c('r4', 0xC2019A40) + 'movs r6,#1;' + c('r5', 0xC18290F0) + 'str r0,[r4];',
     0x103DFF38, 'ldrh r2,[r1];'),
    ('strip_items2', 0x103DFF4A, bytes.fromhex('70b5'), 10,
     'push {r4-r6,lr};' + c('r4', 0xC2019A40) + c('r5', 0xC18290F0) + 'ldr r6,[sp,#0x10];str r0,[r4];',
     0x103DFF54, 'ldrh r2,[r2];'),
    ('strip_consume', 0x103DFF9E, bytes.fromhex('38b50446'), 10,
     'push {r3-r5,lr};mov r4,r0;' + c('r0', 0xC18290F0) + 'movs r5,#0;mov r3,sp;', 0x103DFFA8, 'mov r2,r1;'),
)


def take_over(plan, site, window):
    """Remove an earlier jump edit at SITE and return its target (thumb bit clear), else None."""
    from ...platform.z30_120 import BASE
    for edit in plan.edits:
        if edit.offset == site - BASE:
            break
    else:
        return None
    pad = 2 if site % 4 else 0
    if len(edit.replacement) != window or edit.replacement[:4 + pad] != jump(site, 0, window)[:4 + pad]:
        raise ValueError(f'{edit.name}: not a jump edit, cannot chain the log')
    plan.edits.remove(edit)
    return struct.unpack_from('<I', edit.replacement, 4 + pad)[0] & ~1


def add(plan):
    im = plan.image
    if im.read(SET_REAL, len(SET_STOCK)) != SET_STOCK:
        raise ValueError('Unexpected stock setting write entry')
    get_stock = im.read(GET_REAL, GET_WINDOW)
    if get_stock[:4] != bytes.fromhex('10b50446') or get_stock[8:] != bytes.fromhex('0028'):
        raise ValueError('Unexpected stock setting read entry')
    set_next = take_over(plan, SET_REAL, len(SET_STOCK))
    get_next = take_over(plan, GET_REAL, GET_WINDOW)
    buf = plan.alloc(struct.pack('<4I', MAGIC, 0, RING, SITES) + bytes(BYTES - 16))
    sizes = dict(SIZES)
    f = {name: plan.alloc(bytes(size)) for name, size in sizes.items()}
    keys = ''.join(f'movw r1,#{k};cmp r5,r1;beq g_log;' for k in KEYS)
    codes = dict(
        # r0 key, r1 value, lr the caller: one ring entry, then the stock entry.
        fdl_set=f'''push {{r0-r7,lr}};{c('r4', buf)}
            s_retry:ldrex r5,[r4,#4];adds r7,r5,#1;strex r6,r7,[r4,#4];cmp r6,#0;bne s_retry;
            ubfx r5,r5,#0,#{RING.bit_length() - 1};add r5,r4,r5,lsl #4;adds r5,#{RING_AT};
            uxth r0,r0;orr r0,r0,#0x1000000;str r0,[r5];ldr r0,[sp,#4];str r0,[r5,#4];
            str lr,[r5,#8];{c('r0', MS_CLOCK)}ldr r0,[r0];str r0,[r5,#12];
            pop {{r0-r7,lr}};''' + (
            f'ldr.w pc,={set_next | 1};' if set_next else
            f'push.w {{r4-r8,lr}};movs r7,#0;mov r5,r0;uxth r0,r0;ldr.w pc,={SET_RESUME | 1};'),
        fdl_get_tramp=(f'ldr.w pc,={get_next | 1};' if get_next else
                       f'''push {{r4,lr}};mov r4,r0;{n(GET_CALL)}cmp r0,#0;ldr.w pc,={GET_RESUME | 1};'''),
        # The stock read runs first; Fn function keys then update their caller's row.
        fdl_get=f'''push {{r4-r6,lr}};mov r5,r0;mov r6,lr;{n(f['fdl_get_tramp'])}
            {keys}pop {{r4-r6,pc}};
            g_log:{c('r4', buf + SITES_AT)}movs r2,#0;
            g_loop:ldr r1,[r4];cmp r1,r6;beq g_hit;cmp r1,#0;beq g_claim;
            adds r4,#{SITE};adds r2,#1;cmp r2,#{SITES};blo g_loop;pop {{r4-r6,pc}};
            g_claim:str r6,[r4];
            g_hit:str r5,[r4,#4];str r0,[r4,#8];ldr r1,[r4,#12];adds r1,#1;str r1,[r4,#12];
            {c('r1', MS_CLOCK)}ldr r1,[r1];str r1,[r4,#16];pop {{r4-r6,pc}};''',
    )
    probes = []
    for index, (name, site, head, window, replay, resume, logged) in enumerate(PROBES):
        stock = im.read(site, window)
        if head and stock[:len(head)] != head:
            raise ValueError(f'Unexpected stock code at {site:#x} ({name})')
        chained = take_over(plan, site, window)
        f[f'probe_{name}'] = plan.alloc(bytes(160))
        sizes[f'probe_{name}'] = 160
        codes[f'probe_{name}'] = f'''push {{r0-r7,lr}};{logged}{c('r4', buf)}
            p_retry:ldrex r5,[r4,#4];adds r7,r5,#1;strex r6,r7,[r4,#4];cmp r6,#0;bne p_retry;
            ubfx r5,r5,#0,#{RING.bit_length() - 1};add r5,r4,r5,lsl #4;adds r5,#{RING_AT};
            uxth r2,r2;{c('r6', 0x2000000 | index << 16)}orr r2,r2,r6;str r2,[r5];ldr r0,[sp];str r0,[r5,#4];
            str lr,[r5,#8];{c('r0', MS_CLOCK)}ldr r0,[r0];str r0,[r5,#12];
            pop {{r0-r7,lr}};''' + (f'ldr.w pc,={chained | 1};' if chained else f'{replay}ldr.w pc,={resume | 1};')
        probes.append((name, site, window, stock, chained))
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], sizes[name]))
    for name, site, window, stock, chained in probes:
        plan.edit(site, jump(site, f[f'probe_{name}'], window), f'fn-dial-log: probe {name}', stock)
    plan.edit(SET_REAL, jump(SET_REAL, f['fdl_set'], len(SET_STOCK)), 'fn-dial-log: setting writes', SET_STOCK)
    plan.edit(GET_REAL, jump(GET_REAL, f['fdl_get'], GET_WINDOW), 'fn-dial-log: Fn key reads', get_stock)
    plan.features['fn_dial_log'] = dict(buffer=hex(buf), chained=dict(set=set_next and hex(set_next),
                                                                       get=get_next and hex(get_next)), ring=RING, sites=SITES, ring_at=RING_AT,
                                        sites_at=SITES_AT, bytes=BYTES, probes=[p[0] for p in PROBES], keys=[hex(k) for k in KEYS],
                                        functions={k: hex(v | 1) for k, v in f.items()})
