# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Per-effect timeline of each shot on the pre-JPEG encode gateway (0x10096EE6).

Every effect hook on the gateway (skin soften, soft focus, photo LUT, film grain) is
registered through wrap(): the gate calls a thunk that reads the millisecond clock,
calls the hook and records {site, effect, start offset, duration} in the current shot
of a small ring in the photo LUT menu state (TL_OFFSET from its state block), where
tools/read_lut_times.py reads it with ReadMem. The thunk records nothing until the menu
state exists, and the hook still runs.

Shots: a call starts a new shot when the current one is empty-ringed, when the same
(site, effect) pair already opened it (the next shot's first call), or after GAP_MS
without any call. Entries are in call-start order; with the fused pipeline (pipeline.py)
calls nest (soft focus contains the photo LUT call, which contains film grain, which
contains 'fused strips'), and exclusive() takes the nested time out. The gaps between a shot's entries are the stock work in between
(the encoder of the previous image, mostly). The date stamp draws inside the gate
itself and is not timed.

Block at TL_OFFSET: +0 current shot (0..SHOTS-1), +4 the last call's end (ms), then
SHOTS shots of +0 start ms, +4 entries, +8 ENTRIES x {info, duration ms} with
info = site << 24 | effect << 16 | start offset in ms (16 bits). Site 0..4 is the
index in date_stamp.CALL_SITES (main, NEF full-size, previews A..C), 7 another caller.
"""

from ...assembly import assemble, constant as c, invoke as n
from . import date_stamp

EFFECTS = ('skin soften', 'soft focus', 'photo LUT', 'film grain', 'fused strips')
SITES = ('main', 'NEF full-size', 'preview A', 'preview B', 'preview C')
SHOTS = 4
ENTRIES = 20
SHOT_BYTES = 8 + ENTRIES * 8
TL_OFFSET = 388                     # photo_lut ST_HIST + HIST_ENTRIES * HIST_ENTRY_BYTES
TL_BYTES = 8 + SHOTS * SHOT_BYTES
GAP_MS = 5000
MS_CLOCK = 0xC18EB098
THUNK_BYTES = 384


def thunk_asm(hook, effect, get, state_offset):
    """thunk(r0=args, r1=ctx, r2=site+5): time hook(r0, r1, r2) into the timeline."""
    sites = ''.join(f'{c("r1", site + 5)}cmp r6,r1;beq tl_site{i};' for i, site in enumerate(date_stamp.CALL_SITES))
    site_set = ''.join(f'tl_site{i}:movs r9,#{i};b tl_key;' for i in range(len(date_stamp.CALL_SITES)))
    shot = lambda dst: f'ldr r0,[r7];movs r1,#{SHOT_BYTES};mla {dst},r0,r1,r7;adds {dst},#8;'
    return (
        'push {r4-r9,lr};sub sp,#4;mov r4,r0;mov r5,r1;mov r6,r2;'
        f'{n(get)}cmp r0,#0;beq tl_plain;{c("r1", state_offset + TL_OFFSET)}add r7,r0,r1;'
        f'{c("r0", MS_CLOCK)}ldr r8,[r0];'
        f'{sites}movs r9,#7;b tl_key;{site_set}'
        f'tl_key:lsls r9,r9,#24;orr r9,r9,#{effect << 16};'
        + shot('r3') +
        'ldr r0,[r3,#4];cmp r0,#0;beq tl_init;'
        'ldr r1,[r3,#8];lsrs r1,r1,#16;lsrs r2,r9,#16;cmp r1,r2;beq tl_new;'
        f'ldr r1,[r7,#4];subs r1,r8,r1;{c("r2", GAP_MS)}cmp r1,r2;bls tl_go;'
        f'tl_new:ldr r0,[r7];adds r0,#1;and r0,r0,#{SHOTS - 1};str r0,[r7];' + shot('r3') +
        'tl_init:str r8,[r3];movs r0,#0;str r0,[r3,#4];'
        # The entry is taken when the call starts (calls can nest: the pipeline chain), and
        # its duration filled in when it returns.
        f'tl_go:movs r2,#0;ldr r1,[r3,#4];cmp r1,#{ENTRIES};bhs tl_call;'
        'add r2,r3,r1,lsl #3;adds r2,#8;adds r1,#1;str r1,[r3,#4];'
        'ldr r1,[r3];subs r1,r8,r1;uxth r1,r1;orr r1,r1,r9;str r1,[r2];movs r1,#0;str r1,[r2,#4];'
        'tl_call:str r2,[sp];'
        f'mov r0,r4;mov r1,r5;mov r2,r6;{n(hook)}'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r7,#4];'
        'ldr r2,[sp];cbz r2,tl_out;subs r0,r0,r8;str r0,[r2,#4];'
        'tl_out:add sp,#4;pop {r4-r9,pc};'
        f'tl_plain:mov r0,r4;mov r1,r5;mov r2,r6;{n(hook)}b tl_out;'
    )


def wrap(plan, hook, effect):
    """The address to register on the gateway for hook: a timing thunk when the photo LUT
    menu state (which holds the timeline) is in the build, else hook itself."""
    from ..card.core_api import owns_gates
    control = plan.features.get('photo_lut_control')
    if control is None or owns_gates(plan):
        return hook
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    thunk = plan.alloc(bytes(THUNK_BYTES))
    plan.put(thunk, assemble(thunk_asm(hook, EFFECTS.index(effect), get, control['state_offset']),
                             thunk, THUNK_BYTES))
    plan.features.setdefault('encode_timing', dict(offset=TL_OFFSET, bytes=TL_BYTES, thunks={}))
    plan.features['encode_timing']['thunks'][effect] = hex(thunk | 1)
    return thunk


def parse(block):
    """Shots of a TL_BYTES block, oldest first: [(start ms, [(site, effect, offset, ms), ...])]."""
    import struct
    current = struct.unpack_from('<I', block, 0)[0] % SHOTS
    shots = []
    for k in range(1, SHOTS + 1):
        base = 8 + ((current + k) % SHOTS) * SHOT_BYTES
        start, count = struct.unpack_from('<2I', block, base)
        entries = []
        for i in range(min(count, ENTRIES)):
            info, ms = struct.unpack_from('<2I', block, base + 8 + i * 8)
            entries.append((info >> 24, (info >> 16) & 0xFF, info & 0xFFFF, ms))
        if entries:
            shots.append((start, entries))
    return shots


def exclusive(entries):
    """Each entry's own ms: its duration less its direct children's. Entries are in call-start
    order, so an entry's parent is the latest earlier entry of the same site whose span holds
    it (1 ms rounding allowed); equal spans nest in call order."""
    parent = []
    for j, (site, _, off, ms) in enumerate(entries):
        parent.append(next((i for i in range(j - 1, -1, -1)
                            if entries[i][0] == site and entries[i][2] <= off
                            and off + ms <= entries[i][2] + entries[i][3] + 1), None))
    own = [ms for _, _, _, ms in entries]
    for j, i in enumerate(parent):
        if i is not None:
            own[i] -= entries[j][3]
    return [max(0, ms) for ms in own]
