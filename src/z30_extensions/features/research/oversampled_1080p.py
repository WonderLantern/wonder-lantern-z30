# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research (card builds): Route A oversampled 1080p at 24/25/30p (Issue #63).

Keeps the stock 4K 24/25/30p sensor readout (CMOS drive type 6: 5600x3174,
starting row 308), frontend RAWRS (code 8: 5600x3174 -> 4000x2268, LiveView
code 4: 1400x794), crop (3976x2236), and AF/PDAF calibration completely
untouched. Redirects only the backend YUV output buffers, H.264 encoder,
recording mode table selection, and MP4/MOV metadata from 3840x2160 to
1920x1080 when a 4K 24/25/30p mode is selected in the camera menu.

Sites (all verified against Z30 C 1.20):
- 0x1020BFF2 / 0x1020BFFC / 0x1020C006: movie output (width, height) lookup
  tables (0x115A4CA8 / 0x115A4CB4); clamp index 2 (4K) -> 1 (1920x1080).
- 0x101468E2 (in 0x1014688E): movie YUV descriptor padded size; branch 4K
  (3984x2176, x_off=0x80) to the 1080p path (1920x1088, x_off=0).
- 0x101469AA (in 0x1014696E): movie YUV pool frame size; use 0x339800 (1080p)
  instead of 0xC6CC00 (4K).
- 0x10355676 (in 0x1035566C): recording mode table (0x10713154) selector;
  redirect res=0 (4K) to the res=1 (1080p) branch so 4K 30/25/24p uses rows
  10..15 (1920x1080, M=3, N=15/12, 1080p bitrates, compatible with bitrate
  profiles).
- 0x102AC5CE (in 0x102AC590): H.264 encoder config builder; store res=1
  (1080p) instead of 0 (4K) so 0x102C9B5E configures 1920x1080 / Level 4.1.
- 0x102CDEB4 / 0x102CDEDC / 0x102CDFFA / 0x102CE04C: MP4/MOV metadata header
  writers; emit 1920x1080 and 1080p thumbnail layout instead of 3840x2160.
"""
from ...assembly import assemble, constant as c, jump

MOVIE_SIZE_TABLE = 0x115A4CA8

# Branch sites (address, replacement, label, expected stock bytes).
EDITS = (
    # 0x100EF136: in 0x100EF060 (IPU backend job builder), beq 0x100EF16E -> nop
    # Matches 0x101468E2: uses 1080p IPU output mode ([+0x24]=6, [+0x25]=3, [+8]=0x40)
    # instead of 4K split/128-byte mode ([+0x24]=7, [+0x25]=7, [+8]=0x80).
    (0x100EF136, bytes.fromhex('00bf'), 'Oversampled 1080p: IPU job output mode 4K -> 1080p (6,3 / 0x40)', bytes.fromhex('1ad0')),
    # 0x101468E2: in 0x1014688E (YUV buffer descriptor), r0==2 -> b 0x10146900 (1920x1088)
    (0x101468E2, bytes.fromhex('0de0'), 'Oversampled 1080p: YUV descriptor 4K -> 1920x1088', bytes.fromhex('8021')),
    # 0x101469AA: in 0x1014696E (YUV pool allocator), beq 0x101469E4 -> nop (0x339800 per frame)
    (0x101469AA, bytes.fromhex('00bf'), 'Oversampled 1080p: YUV pool frame size 4K -> 1080p', bytes.fromhex('1bd0')),
    # 0x10355676: in 0x1035566C (mode table selector), cbz r4, 0x10355682 -> cbz r4, 0x103556AE (1080p rows)
    (0x10355676, bytes.fromhex('d4b1'), 'Oversampled 1080p: mode selector 4K -> 1080p rows', bytes.fromhex('24b1')),
    # 0x102AC532: in 0x102AC4E6 (H.264 ref buffer alloc), cbz r0, 0x102AC55E -> nop (1080p 0x8FF000)
    (0x102AC532, bytes.fromhex('00bf'), 'Oversampled 1080p: H.264 ref buffer 4K -> 1080p', bytes.fromhex('a0b1')),
    # 0x102AC5CE: in 0x102AC590 (H.264 encoder cfg builder), cbz r1, 0x102AC5F4 -> cbz r1, 0x102AC5F8 (res=1)
    (0x102AC5CE, bytes.fromhex('99b1'), 'Oversampled 1080p: encoder config res 4K -> 1080p', bytes.fromhex('89b1')),
    # 0x102AC706: in 0x102AC64E (recorder stream buffer), cbz r0, 0x102AC766 -> nop (1080p)
    (0x102AC706, bytes.fromhex('00bf'), 'Oversampled 1080p: recorder stream buffer 4K -> 1080p', bytes.fromhex('70b3')),
    # 0x102CDEB4: in 0x102CDEA8 (MP4/MOV width), beq 0x102CDEC6 (3840) -> beq 0x102CDEC0 (1920)
    (0x102CDEB4, bytes.fromhex('04d0'), 'Oversampled 1080p: muxer metadata width 4K -> 1920', bytes.fromhex('07d0')),
    # 0x102CDEDC: in 0x102CDED0 (MP4/MOV height), beq 0x102CDEEE (2160) -> beq 0x102CDEE8 (1080)
    (0x102CDEDC, bytes.fromhex('04d0'), 'Oversampled 1080p: muxer metadata height 4K -> 1080', bytes.fromhex('07d0')),
    # 0x102CDFFA: in 0x102CDFE0 (MP4/MOV display w/h), beq 0x102CE014 -> beq 0x102CE00A (1920x1080)
    (0x102CDFFA, bytes.fromhex('06d0'), 'Oversampled 1080p: muxer display size 4K -> 1920x1080', bytes.fromhex('0bd0')),
    # 0x102CE04C: in 0x102CE026 (MP4/MOV screennail), beq 0x102CE062 -> beq 0x102CE054 (1080p layout)
    (0x102CE04C, bytes.fromhex('02d0'), 'Oversampled 1080p: muxer screennail 4K -> 1080p', bytes.fromhex('09d0')),
)

# Movie size lookup entry points (0x1020BFF2, 0x1020BFFC, 0x1020C006).
SIZE_LOOKUP_BFF2 = 0x1020BFF2
SIZE_LOOKUP_BFFC = 0x1020BFFC
SIZE_LOOKUP_C006 = 0x1020C006


def helper_source(table=MOVIE_SIZE_TABLE):
    return f'''
        cmp r0, #2;
        it eq;
        moveq r0, #1;
        {c('r1', table)}
        add.w r0, r1, r0, lsl #2;
        bx lr;
    '''


HELPER_BYTES = 32


POOL_SITES = (0x101469AA, 0x102AC532, 0x102AC706)
TRACE_SITE = 0x1024C1A8
TRACE_MAGIC = b'OSA3'
OBSERVE_MAGIC = b'OSB2'
MODE0_SITE = 0x1024E3BE
JOB_SITE = 0x100EF886


def add_trace(plan, *, observe=False):
    """A3 groups by source width, B2 by output width for enabled mode 0 jobs."""
    # At the common return from both packers, r4 still owns the entire
    # parameter block. No deferred pointers or calls on the frame path.
    state = plan.alloc(OBSERVE_MAGIC + bytes(256) if observe else TRACE_MAGIC + bytes(128))
    site = MODE0_SITE if observe else TRACE_SITE
    select = f'''
        ldr r0,[r4,#0x388];cmp r0,#1;bne resume;
        {c('r1', state + 4)}
        ldr r0,[r4,#0x3a0];cmp r0,#1920;beq selected;
        cmp r0,#3840;bne resume;adds r1,#64;
    selected:
    ''' if observe else f'''
        ldr r0,[r4,#0x3a0];cmp r0,#1920;bne resume;
        ldr r0,[r4,#0x3a4];cmp r0,#1080;bne resume;
        {c('r1', state + 4)}
        ldr r0,[r4,#0x398];cmp r0,#3072;it hs;addhs r1,#64;
    '''
    stub = plan.alloc(bytes(192))
    fields = [0x394, *range(0x398, 0x3c0, 4), *range(0x430, 0x440, 4)]
    copy = ''.join(f'ldr r0,[r4,#{offset}];str r0,[r1,#{4*i}];'
                   for i, offset in enumerate(fields, 1))
    # r0 is overwritten by the displaced code, flags by the next CMP.
    plan.put(stub, assemble(f'''
        push {{r1,r2}};
        {select}
        ldr r2,[r1];adds r2,#1;
        {copy}
        str r2,[r1];
    resume:
        pop {{r1,r2}};
        ldr r0,[r4,#0x430];str r0,[r5,#4];
        ldr r0,[r4,#0x434];str r0,[r5,#8];
        ldr.w pc,={site + 13};
    ''', stub, 192))
    plan.edit(site, jump(site, stub, 12), '1080p: record scaler geometry',
              bytes.fromhex('d4f830046860d4f83404a860'))
    return state


def observe_stock(plan):
    """B2: preserve the entire stock video pipeline, including the two size tables."""
    state = add_trace(plan, observe=True)
    # After the stock builder returns: r6 is the class 0x4a allocation request,
    # r4 = r8+0x4758. Read only job scalars and the existing buffer descriptor.
    stub = plan.alloc(bytes(192))
    copy = ''.join(f'ldr r0,[r8,#{off}];str r0,[r1,#{4*i}];'
                   for i, off in enumerate((0xc, 0x10, 0x14, 0x30, 0x3c, 0x40, 0x44, 0x48), 1))
    plan.put(stub, assemble(f'''
        push {{r1,r2}};
        ldr r0,[r8,#0x10];cmp r0,#1;bne resume;
        ldrb r0,[r8,#0xc];cmp r0,#0;bne resume;
        {c('r1', state + 132)}
        ldr r0,[r8,#0x44];cmp r0,#1920;beq selected;
        cmp r0,#3840;bne resume;adds r1,#64;
    selected:
        ldr r2,[r1];adds r2,#1;
        {copy}
        str r6,[r1,#36];
        ldr r0,[r9,#4];ldr r0,[r0,#4];str r0,[r1,#40];
        ldr r0,[r4,#4];str r0,[r1,#44];
        ldr r0,[r4,#8];str r0,[r1,#48];
        str r11,[r1,#52];
        ldrb r0,[r5,#0x44];str r0,[r1,#56];
        ldr r0,[r5,#4];cmp r0,#0;bne alternate;
        ldr r0,[r5];ldr r0,[r0,#0x144];ldrb r0,[r0,#0x107];
        cmp r0,#0;beq store;movs r0,#1;b store;
    alternate:
        movs r0,#2;
    store:
        str r0,[r1,#60];str r2,[r1];
    resume:
        pop {{r1,r2}};
        ldr r0,[r4,#4];str r0,[r7,#0x144];
        ldr r0,[r4,#8];str r0,[r7,#0x148];
        ldr.w pc,={JOB_SITE + 13};
    ''', stub, 192))
    plan.edit(JOB_SITE, jump(JOB_SITE, stub, 12), 'B2: observe stock video job',
              bytes.fromhex('6068c7f84401a068c7f84801'))
    plan.features['stock_video_trace'] = dict(route='stock-B2', trace_offset=state-plan.tail_base,
                                             sites=[hex(MODE0_SITE), hex(JOB_SITE)])


def add(plan, *, diagnostic=False, square_tiles=False):
    diagnostic = diagnostic or square_tiles
    helper = plan.alloc(bytes(HELPER_BYTES))
    plan.put(helper, assemble(helper_source(), helper, HELPER_BYTES))

    # 0x1020BFF2 -> b.n 0x1020BFFC; 0x1020C006 -> b.n 0x1020BFFC; 0x1020BFFC -> jump(helper)
    plan.edit(SIZE_LOOKUP_BFF2, bytes.fromhex('03e0'),
              'Oversampled 1080p: 0x1020BFF2 -> 0x1020BFFC', bytes.fromhex('8749'))
    plan.edit(SIZE_LOOKUP_BFFC, jump(SIZE_LOOKUP_BFFC, helper, 8),
              'Oversampled 1080p: 0x1020BFFC -> size lookup helper',
              bytes.fromhex('8449283101eb8000'))
    if diagnostic:
        # Keep the distinct secondary table and pointer identity for non-4K modes.
        second = plan.alloc(bytes(HELPER_BYTES))
        plan.put(second, assemble(helper_source(0x115A4CB4), second, HELPER_BYTES))
        plan.edit(SIZE_LOOKUP_C006, jump(SIZE_LOOKUP_C006, second, 10),
                  '1080p: secondary size table', bytes.fromhex('8249343101eb80007047'))
    else:
        plan.edit(SIZE_LOOKUP_C006, bytes.fromhex('f9e7'),
                  'Oversampled 1080p: 0x1020C006 -> 0x1020BFFC', bytes.fromhex('8249'))

    edits = [e for e in EDITS if not diagnostic or e[0] not in POOL_SITES]
    for address, replacement, label, expected in edits:
        if square_tiles and address == 0x100EF136:
            # BEQ 0x100EF1BC. Reuse the stock 6/6 stores and 64-byte alignment.
            # For enabled 1920x1080 this retains the 4K 32x17 grid and extra row.
            replacement = bytes.fromhex('41d0')
            label = 'A4: 64x64 IPU tiles for 4K selection'
        plan.edit(address, replacement, label, expected)

    plan.features['oversampled_1080p'] = {
        'route': 'A',
        'helper': hex(helper),
        'movie_size_table': hex(MOVIE_SIZE_TABLE),
        'sites': [hex(SIZE_LOOKUP_BFF2), hex(SIZE_LOOKUP_BFFC), hex(SIZE_LOOKUP_C006)]
                 + [hex(addr) for addr, *_ in edits],
    }
    if square_tiles:
        observe_stock(plan)
        trace = plan.features['stock_video_trace']
        info = plan.features['oversampled_1080p']
        info.update(route='A4', trace_offset=trace['trace_offset'], stock_pools=True)
        info['sites'].extend(trace['sites'])
    elif diagnostic:
        info = plan.features['oversampled_1080p']
        info.update(trace_offset=add_trace(plan) - plan.tail_base, stock_pools=True)
        info['sites'].append(hex(TRACE_SITE))
