# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""1080p clips from the 4K readout, route D (docs/oversampled-1080p.md): the 1080p HQ rows of the movie frame size
list (preset oversampled-1080p, cmos_window.py), and standalone research card builds.

The stock 4K 24/25/30p pipeline stays as it is, up to and including the 3840 x 2160 frame. The hardware job that
writes that frame also makes three reduced copies of it. One is 1920 x 1080, exactly half, normally written only
for an external display. D0 has it written while a 4K clip is recorded and logs where it is; the clip stays 4K.
D0b also copies it into the recording frame's own buffer just before that frame goes to the encoder. The clip stays
4K, with the copy visible as garbage in its upper part. D1 describes that copy to the encoder, and has the encoder
and the file say 1920 x 1080.

Camera, 2026-12-24: D0 records, one copy per frame. The first D1 stopped the recording and froze the camera: it
changed the recording frame's own description, which the firmware fills in once and reuses (0x10098E46), so the next
4K frame for that buffer was set up as 1080p. The encoder's queue takes its own copy of the description
(0x102ACD0A), so D1 now passes one of ours and leaves the frame alone. It records good 1080p: 31 s at 24p, 11 s
at 25p, 3 min at 30p. The hardware averages 2 x 2 pixels; copying takes 20 ms on average and 42 ms at most at 24p,
24 ms and 43 ms at 30p (one frame is 33 ms) without a lost frame in 31 s.

The copy is taken before the hardware's BT.601 to BT.709 step, so it is BT.601 where the recording frame is BT.709
(both full range). D1 leaves the pixels alone and writes matrix 6 (BT.601) instead of 1 into the H.264 stream and the
file's colour atom. Primaries and transfer stay BT.709. The tags are right in a 24p MOV from the camera.

The clip's cover and thumbnails are made from the first recorded frame once it has gone to the encoder. The copy is
over it by then, so they were garbled in the first clips. They now get the same 1080p description.

With switch, the address of a word, all of this happens only while that word is set. Several sites also belong to
Live Photo or Open Gate; their code runs whenever this one has nothing to do.
"""
import struct

from ...assembly import assemble, constant as c, invoke, jump
from ...platform.z30_120 import BASE

GATE = 0x10099434       # r5 = frame context, r7 = stage, r4 = job; r2 = 1 is still needed: is the 1080p copy written?
COLUMNS = ((0x1009ADBC, '90f8d4105046fff711fe'), (0x1009AF26, '90f8d4105046fff75cfd'))   # r0 = settings
EXPAND = 0x1009A9E8     # lists the copy's buffers, one per frame that the rate table column keeps
EVERY_FRAME = 4         # column of 0xC1885C20: every frame at 30p, 25p and 24p (rows 4, 5, 6)
SUBMIT = 0x1009ED7C     # r4 = frame context: the finished frame goes to the encoder's queue
ENCODE = 0x102C9B84     # encoder size, 4K class
LEVEL = 0x102DFC46      # AVC level by height; r6 = height
MUX = 0x102EF40C        # track size; r2 = width, [r1, #4] = height
NCLC, NCLX = 0x102FEF34, 0x102FEF3E     # return the colour atom's body for MOV and MP4: *r0 = address, *r1 = length
COVER = 0x1009F888      # makes the cover from r0 = the first frame's description, r1 = what it is for
MATRIX_ARG = 0x5c       # stack argument of the function around LEVEL that becomes the stream's matrix_coefficients
BT601 = 6               # H.273; the firmware always writes 1 (BT.709)
ENCODER_CLASS = 0xC1D6EAD8      # first byte: 0 = 4K
DMA, CLOCK = 0x101E2772, 0xC18EB098
MEMCPY, CLEAN_INV, CLEAN = 0x10199CF0, 0x10204B7C, 0x10204B0C
EXTERNAL = 104  # spare word between the target descriptor and trace ring
WIDTH, HEIGHT = 1920, 1080
LUMA = WIDTH * HEIGHT
FRAME_BYTES = 0x68      # what is copied of a frame from its description on, as for Open Gate's cover
CHROMA_AT = WIDTH * (1088 + 4)  # as in the stock 1080p recording frame

MAGIC = b'OSD1'
COUNTERS = ('submits', 'ready', 'copied', 'fallback', 'dma_errors', 'repeats', 'max_ms', 'sum_ms', 'gated', 'previous',
            'tag_601')      # 1 from a D1 file's track size until its colour atom is written
SOURCE_AT, TARGET_AT, RING_AT, RING = 48, 76, 112, 32     # two frame descriptions (28 bytes each), then the ring
STATE_BYTES = RING_AT + RING * 16                         # {luma, chroma, frame number, ms}
AT = {name: 4 + 4 * i for i, name in enumerate(COUNTERS)}


def movie_4k(settings, scratch, no, state):
    """Go to NO unless SETTINGS are a 4K 30/25/24p movie without the external display's own 1080p copy."""
    s, t = settings, scratch
    return f'''ldrb.w {t},[{s}];cmp.w {t},#1;bne {no};ldrb.w {t},[{s},#0x4d5];cmp.w {t},#2;bne {no};
        ldrb.w {t},[{s},#0x4d6];sub.w {t},{t},#4;cmp.w {t},#2;bhi {no};
        ldrb.w {t},[{s},#0xac];and.w {t},{t},#4;
        push {{r3}};{c('r3',state)}str.w {t},[r3,#{EXTERNAL}];pop {{r3}};
        cmp.w {t},#0;bne {no};'''


def submit_source(state, copy, encode, enabled=''):
    def count(name, value='#1'):
        return f'ldr r0,[r7,#{AT[name]}];adds r0,r0,{value};str r0,[r7,#{AT[name]}];'
    words = lambda source, at: ''.join(f'ldr r0,[{source},#{i}];str r0,[r7,#{at + i}];' for i in range(0, 28, 4))
    # A failed DMA can already have modified its destination. Finish that plane
    # synchronously rather than interpreting a partial 1920-pitch copy as 4K.
    def plane(src, size, label):
        args = f'mov r0,r10;mov r1,{src};{c("r2", size)}'
        return f'''
            {args}{invoke(DMA)}cmp r0,#0;beq {label};
            {count('dma_errors')}
            mov r0,{src};{c('r1',size)}{invoke(CLEAN_INV)}
            {args}{invoke(MEMCPY, thumb=False)}
            mov r0,r10;{c('r1',size)}{invoke(CLEAN)}
            {label}:'''

    # r5 = our description (it doubles as the trace's), a copy of the frame's until the 1080p picture is in place.
    transfer = f'''
        {c('r0', CLOCK)}ldr r0,[r0];mov r11,r0;
        ldr.w r10,[r5,#0x14];{plane('r8', LUMA, 'y_done')}
        {c('r0', CHROMA_AT)}add.w r10,r10,r0;{plane('r9', LUMA // 2, 'uv_done')}
        {c('r0', CLOCK)}ldr r0,[r0];sub.w r1,r0,r11;
        {count('sum_ms', 'r1')}ldr r0,[r7,#{AT['max_ms']}];cmp r1,r0;it hi;strhi r1,[r7,#{AT['max_ms']}];
        {count('copied')}
        movw r0,#{WIDTH};strh r0,[r5,#2];strh r0,[r5,#4];strh r0,[r5,#6];strh r0,[r5,#0xa];
        movw r0,#1088;strh r0,[r5,#8];movw r0,#{HEIGHT};strh r0,[r5,#0xc];
        movs r0,#0;strh r0,[r5,#0xe];strh r0,[r5,#0x10];str.w r10,[r5,#0x18];
        b described;
    missing:{count('fallback')}
        movw r0,#{WIDTH};strh r0,[r5,#0xa];movw r0,#{HEIGHT};strh r0,[r5,#0xc];
        movw r0,#{128 + (3840 - WIDTH) // 2};strh r0,[r5,#0xe];
    described:{'str r5,[sp,#40];' if encode else ''}''' if copy else f'''b done;
    missing:{count('fallback')}'''
    # The encoder is 1920 x 1080 in D1, so every frame must be. Without a usable copy the frame becomes the top
    # middle of the 4K picture: wrong picture, but memory that belongs to it.
    return f'''
        ldr.w r0,[r4,#0xa8];movs r1,#1;adds r0,#0x18;strd r0,r1,[sp];{enabled}
        push.w {{r3-r11,lr}};mov r5,r0;{c('r7', state)}{count('submits')}
        ldrh r0,[r5,#0xa];cmp.w r0,#3840;bne done;ldrh r0,[r5,#0xc];cmp.w r0,#2160;bne done;
        {words('r5', TARGET_AT) + f'add.w r5,r7,#{TARGET_AT};' if copy else ''}
        ldr.w r6,[r4,#0xa0];cmp r6,#0;beq missing;adds r6,#0x18;{words('r6', SOURCE_AT)}
        ldrh r0,[r6];cmp r0,#2;bne missing;movw r1,#{WIDTH};movw r2,#{HEIGHT};
        ldrh r0,[r6,#2];cmp r0,r1;bne missing;ldrh r0,[r6,#4];cmp r0,r1;bne missing;
        ldrh r0,[r6,#0xa];cmp r0,r1;bne missing;ldrh r0,[r6,#0xc];cmp r0,r2;bne missing;
        ldrd r8,r9,[r6,#0x14];cmp.w r8,#0;beq missing;cmp.w r9,#0;beq missing;
        ldr r0,[r7,#{AT['previous']}];cmp r0,r8;bne fresh;{count('repeats')}
    fresh:str.w r8,[r7,#{AT['previous']}];
        ldr r0,[r7,#{AT['ready']}];and r1,r0,#{RING - 1};adds r0,#1;str r0,[r7,#{AT['ready']}];
        add.w r1,r7,r1,lsl #4;adds r1,#{RING_AT};strd r8,r9,[r1];
        ldr.w r0,[r4,#0x148];str r0,[r1,#8];{c('r0', CLOCK)}ldr r0,[r0];str r0,[r1,#12];
        {transfer}
    done:pop.w {{r3-r11,lr}};{'other:' if enabled else ''}RESUME'''


def previous_hook(plan, site):
    """The stub another feature's hook at SITE jumps to. Its edit is taken out: ours replaces it."""
    for edit in plan.edits:
        if edit.offset == plan.image.rom(site, 2) - BASE:
            target = struct.unpack_from('<I', edit.replacement, 4 if site % 4 == 0 else 6)[0]
            if edit.replacement != jump(site, target & ~1, len(edit.replacement)):
                raise ValueError(f'The code at {site:#x} is changed, but not by a hook')
            plan.edits.remove(edit)
            return target & ~1, edit.name, len(edit.replacement)
    return None


def add(plan, *, copy, encode=None, switch=None):
    """D0 (copy=False), D0b (encode=False) or D1. switch: D1 only while the word at that address is not 0."""
    encode = copy if encode is None else encode
    if encode and not copy:
        raise ValueError('There is nothing to encode without the copy')
    state = plan.alloc(MAGIC + bytes(STATE_BYTES - 4))
    # Go to "other" while the switch is off. Uses r12 and the flags.
    selected = f"{c('r12', switch)}ldr.w r12,[r12];cmp.w r12,#0;beq other;" if switch else ''
    # HDMI already owns the half-size copy. Apply the same routing decision to
    # encoder setup, track metadata, submitted frames and cover generation.
    enabled = selected + f"{c('r12', state)}ldr.w r12,[r12,#{EXTERNAL}];cmp.w r12,#0;bne other;"
    shared = {}

    def hook(site, expected, source, label, size=192, other=''):
        """RESUME: back to the first instruction that the jump did not displace. At "other", with the registers as they
        came (r12 aside), the code goes on to another feature's hook here, else does OTHER, the displaced code."""
        old = bytes.fromhex(expected)
        resume = f"{c('r12', (site + len(old)) | 1)}bx r12;"
        if other:
            before = previous_hook(plan, site) if switch else None
            if before:
                target, name, length = before
                if length != len(old):
                    raise ValueError(f'{name} displaces other code at {site:#x}')
                shared[hex(site)] = name
                other = f"{c('r12', target | 1)}bx r12;"
            source += f'other:{other}'
        source = source.replace('RESUME', resume)
        target = plan.alloc(bytes(size))
        plan.put(target, assemble(source, target, size))
        plan.edit(site, jump(site, target, len(old)), f'Oversampled {label}', old)

    # The copy is switched on for exactly the frames whose 4K output is (+0x7F4: context +0x30 or +0x38, stage +0x78).
    hook(GATE, 'd5f84401ac30fff7f5fe', f'''{selected}
        ldr.w r1,[r5,#0x144];{movie_4k('r1', 'r12', 'other', state)}
        ldr r0,[r5,#0x30];ldr r1,[r5,#0x38];orrs r0,r1;ldr r1,[r7,#0x78];orrs r0,r1;beq other;
        {c('r1', state)}ldr r0,[r1,#{AT['gated']}];adds r0,#1;str r0,[r1,#{AT['gated']}];movs r0,#1;RESUME
        ''', 'half-size copy on', other=f'ldr.w r0,[r5,#0x144];adds r0,#0xac;{invoke(0x10099228)}RESUME')
    for site, expected in COLUMNS:
        tail = f"mov r0,r10;{c('lr', (site + 10) | 1)}{c('r12', EXPAND | 1)}bx r12;"
        hook(site, expected, f'''{selected}{movie_4k('r0', 'r12', 'other', state)}movs r1,#{EVERY_FRAME};{tail}''',
             'half-size copy of every frame', other='ldrb.w r1,[r0,#0xd4];' + tail)
    hook(SUBMIT, 'd4f8a800 0121 1830 cde90001', submit_source(state, copy, encode, enabled), 'frame to the encoder',
         size=896)
    sites = [GATE, *(site for site, _ in COLUMNS), SUBMIT]
    if encode:
        size = f'movw lr,#{WIDTH};movw r3,#{HEIGHT};'
        hook(ENCODE, '40f6007e40f67003', f'{enabled}{size}RESUME', 'encoder size', size=96,
             other='movw lr,#3840;movw r3,#2160;RESUME')
        # 4K rate control (120 Mbps) needs its level 5.1. The flags are used right after the hook.
        stored = 'strh.w r1,[r4,#0x42];strb.w r0,[r4,#0x2a];'
        hook(LEVEL, 'a4f84210 b6f5076f 84f82a00', f'''{enabled}
            {c('r12', ENCODER_CLASS)}ldrb.w r12,[r12];cmp.w r12,#0;bne other;{stored}
            mov.w r12,#{BT601};str.w r12,[sp,#{MATRIX_ARG}];RESUME''', 'AVC level and colour matrix',
             other=stored + 'cmp.w r6,#2160;RESUME')
        hook(MUX, 'c0f83024 4a68 c0f83424', f'''
            push {{r3}};{c('r12', state)}mov.w r3,#0;str.w r3,[r12,#{AT['tag_601']}];
            cmp.w r2,#3840;bne none;ldr r3,[r1,#4];cmp.w r3,#2160;bne none;
            {enabled.replace('other', 'none')}{c('r12', state)}movs r3,#1;str.w r3,[r12,#{AT['tag_601']}];
            movw r2,#{WIDTH};str.w r2,[r0,#0x430];movw r2,#{HEIGHT};str.w r2,[r0,#0x434];pop {{r3}};RESUME
            none:pop {{r3}};''', 'track size', other='str.w r2,[r0,#0x430];ldr r2,[r1,#4];str.w r2,[r0,#0x434];RESUME')
        # The file's colour atom follows the track size. Used once: trimming a clip in the camera asks for it as well.
        for site, stock, kind, tail in ((NCLC, '0a4b 0a22 0360 0a60', b'nclc', b''),
                                        (NCLX, '084b 0b22 0a33 0360 0a60', b'nclx', b'\x80')):
            table = plan.alloc(kind + struct.pack('>3H', 1, 1, BT601) + tail)
            hook(site, stock, f'''
                {c('r3', state)}ldr r2,[r3,#{AT['tag_601']}];cmp r2,#0;beq stock;
                movs r2,#0;str r2,[r3,#{AT['tag_601']}];{c('r3', table)}b give;
                stock:{c('r3', 0x10713048 + (10 if tail else 0))}
                give:movs r2,#{10 + len(tail)};str r3,[r0];str r2,[r1];bx lr''', 'colour atom')
        frame, shown = plan.alloc(bytes(FRAME_BYTES)), 'movs r4,#1;mov r7,r1;ldrh r1,[r0,#10];mov r8,r0;'
        hook(COVER, '0124 0f46 4189 8046', f'''{enabled}
            ldrh.w r12,[r0,#10];cmp.w r12,#3840;bne other;movs r4,#1;mov r7,r1;
            {c('r8', frame)}movs r1,#0;
            copy:ldr r2,[r0,r1];str.w r2,[r8,r1];adds r1,#4;cmp r1,#{FRAME_BYTES};blo copy;
            movs r1,#0;str.w r1,[r8,#14];movw r1,#1088;strh.w r1,[r8,#8];movw r1,#{HEIGHT};strh.w r1,[r8,#12];
            ldr.w r1,[r8,#0x14];{c('r2', CHROMA_AT)}add r1,r2;str.w r1,[r8,#0x18];
            movw r1,#{WIDTH};strh.w r1,[r8,#2];strh.w r1,[r8,#4];strh.w r1,[r8,#6];strh.w r1,[r8,#10];RESUME''',
             'clip cover frame', other=shown + 'RESUME')
        sites += [ENCODE, LEVEL, MUX, NCLC, NCLX, COVER]
    plan.features['oversampled_1080p'] = dict(
        route='D1' if encode else 'D0b' if copy else 'D0', trace_offset=state - plan.tail_base,
        trace_bytes=STATE_BYTES, sites=[hex(a) for a in sites], camera_verified=False,
        **(dict(switch=hex(switch), switch_offset=switch - plan.tail_base, shared_sites=shared) if switch else {}))


def decode(data):
    if len(data) != STATE_BYTES or data[:4] != MAGIC:
        raise ValueError('Trace mismatch. Check the loaded patch and the build report.')

    def frame(at):
        kind, sub, pitch, uv_pitch, padded, lines, w, h, x, y, _, luma, chroma = struct.unpack_from('<2B9H2I', data, at)
        return dict(type=[kind, sub], pitch=[pitch, uv_pitch], padded=[padded, lines], size=[w, h], offset=[x, y],
                    luma=hex(luma), chroma=hex(chroma))
    result = {name: struct.unpack_from('<I', data, at)[0] for name, at in AT.items()}
    result['previous'] = hex(result['previous'])
    result.update(source=frame(SOURCE_AT), target=frame(TARGET_AT))
    first = max(0, result['ready'] - RING)
    rows = [struct.unpack_from('<4I', data, RING_AT + (i % RING) * 16) for i in range(first, result['ready'])]
    result['frames'] = [dict(luma=hex(a), chroma=hex(b), frame=n, ms=ms) for a, b, n, ms in rows]
    return result
