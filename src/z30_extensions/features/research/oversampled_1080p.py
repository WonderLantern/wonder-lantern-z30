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


def helper_source():
    return f'''
        cmp r0, #2;
        it eq;
        moveq r0, #1;
        {c('r1', MOVIE_SIZE_TABLE)}
        add.w r0, r1, r0, lsl #2;
        bx lr;
    '''


HELPER_BYTES = 32


def add(plan):
    helper = plan.alloc(bytes(HELPER_BYTES))
    plan.put(helper, assemble(helper_source(), helper, HELPER_BYTES))

    # 0x1020BFF2 -> b.n 0x1020BFFC; 0x1020C006 -> b.n 0x1020BFFC; 0x1020BFFC -> jump(helper)
    plan.edit(SIZE_LOOKUP_BFF2, bytes.fromhex('03e0'),
              'Oversampled 1080p: 0x1020BFF2 -> 0x1020BFFC', bytes.fromhex('8749'))
    plan.edit(SIZE_LOOKUP_BFFC, jump(SIZE_LOOKUP_BFFC, helper, 8),
              'Oversampled 1080p: 0x1020BFFC -> size lookup helper',
              bytes.fromhex('8449283101eb8000'))
    plan.edit(SIZE_LOOKUP_C006, bytes.fromhex('f9e7'),
              'Oversampled 1080p: 0x1020C006 -> 0x1020BFFC', bytes.fromhex('8249'))

    for address, replacement, label, expected in EDITS:
        plan.edit(address, replacement, label, expected)

    plan.features['oversampled_1080p'] = {
        'route': 'A',
        'helper': hex(helper),
        'movie_size_table': hex(MOVIE_SIZE_TABLE),
        'sites': [hex(SIZE_LOOKUP_BFF2), hex(SIZE_LOOKUP_BFFC), hex(SIZE_LOOKUP_C006)]
                 + [hex(addr) for addr, *_ in EDITS],
    }
