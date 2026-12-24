# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the square-pixel 3:2 recording of a linked card patch in Unicorn. No camera or SD card I/O.

  python tools/verify_native_og.py                       # the full preset, built here
  python tools/verify_native_og.py --kit build/kit-...   # a kit of build_cmos_window_card.py --native-og

Synthetic menu state, B3 settings, pools, and SPS/PPS placeholders. This
checks software configuration, not DMA, hardware encoding or media playback.
"""
import argparse, itertools
import json
from pathlib import Path
import struct

from unicorn import arm_const as arm

from replay_video_handoff import Handoff, TASK, DST, GRID, ROOT, STACK_TOP, REQUEST, SUBMIT
from verify_oversampled_1080p import card
from video_rot_fixture import CONFIGURE, VIDEO_CONSTRUCTOR, object_bytes, parameters
from z30_extensions.features.menu.layout import STATE_ANCHOR, MAGIC
from z30_extensions.features.research import cmos_window as cw, native_og

MENU = 0xC3500000
CONFIG = 0xC1D6EAD8
OBJ, PARAM, ENTRY = 0xC3600000, 0xC3603000, 0xC3604000
MMIO = 0x24070000
W, H = native_og.WIDTH, native_og.HEIGHT


def machine(resident, patch, base):
    h = Handoff(resident, scatter=True)
    if base < 0xC0000000:
        h.u.mem_map(base, (len(patch.tail) + 4095) & ~4095)
    h.u.mem_map(MMIO, 0x2000)
    delta = base - patch.link_base
    h.u.mem_write(base, card.relocate(patch.tail, patch.relocs, delta))
    for edit in patch.edits:
        assert h.u.mem_read(edit.address, len(edit.expected)) == edit.expected, hex(edit.address)
        h.u.mem_write(edit.address, card.relocate(edit.replacement, edit.relocs, delta))
    h.put(STATE_ANCHOR + 16, MENU)
    h.put(MENU + 56, MAGIC)
    return h


def encoder(h, mode, rate, quality, width, height):
    h.u.mem_write(REQUEST + 0x6e, bytes([mode, rate, quality]))
    h.call(0x102AC590, REQUEST, CONFIG)
    assert h.get(CONFIG, 'BB') == (mode, rate)
    assert h.call(0x102C9B5E, stop=0x102C9C2C) == 0
    assert h.word(0xC1808868 + 0x24) == SUBMIT
    assert h.get(SUBMIT + 2, 'HH') == (width, height)
    h.call(0x102DFF5C, SUBMIT, 0, 0, 0)
    assert h.word(MMIO + 0xe00) & 0x1fff == width
    assert h.word(MMIO + 0xe04) == height
    if mode == 0:
        assert h.get(SUBMIT + 0x60, 'BB') == (100, 51)
        assert h.word(MMIO + 0xc80) == width * height // 256
        assert width % 128 == 0 and height <= 2160       # whole scaler tiles, the stock number of rows
        assert height % 16 == 0 and h.get(SUBMIT + 0x64, 'I4H') == (0,) * 5      # no SPS cropping


def input_ring(h):
    # Explicitly join the descriptor and the 20-byte queue item. Execute
    # three real pushes, the drain and buffer-list constructor, no DMA.
    pitch, uv_pitch = h.get(DST + 0x1a, 'HH')
    width, height, left, top = h.get(DST + 0x22, '4H')
    y, uv = h.get(DST + 0x2c, 'II')
    assert pitch == uv_pitch == 3984 and top == 0
    expected = []
    for i in range(3):
        offset = i * 0xc6cc00 + left
        item = struct.pack('<HHIHHIHH', width, height, y + offset, pitch, 0, uv + offset, uv_pitch, 0)
        h.u.mem_write(PARAM, item)
        assert h.call(0x102BBEF0, PARAM) == 1
        expected.extend([pitch * height * 3 // 2, y + offset, uv + offset])
    assert h.call(0x102C9684, 0, 0, stop=0x102C9788) == SUBMIT
    assert h.get(SUBMIT, '10I') == (3, *expected)
    assert h.get(SUBMIT + 0x4c, 'IH') == (expected[0], pitch)


def playback(h):
    h.stub(0x10199e04, lambda: 0)
    h.stub(0x1053f6e8, lambda: 0)
    y = 0xf716a400

    def allocate():
        h.put(h.reg(2), y)
        return 0

    h.stub(0x10542b20, allocate)
    h.put(cw.MOVIE_OUTPUT, 1)
    for w, ht, decoded, lcd in ((W, H, W, 480), (3840, 2160, 3840, 400),
                                (3840, 2532, 3840, 480), (W, H, W, 480)):
        decoded_h = H if w == W else 2160
        h.u.mem_write(PARAM, bytes(0x5c))
        h.put(PARAM + 4, w, ht)
        h.call(cw.DECODER_EVENT, 0x43060010, PARAM)
        assert h.get(cw.DECODER_INFO + 4, 'II') == (decoded, decoded_h)
        h.u.mem_write(cw.MOVIE_LCD, struct.pack('<I6H', 1, 720, 400, 0, 40, 720, 440))
        h.u.mem_write(STACK_TOP + 0x58, struct.pack('<I2HI16x', 1, 720, 400, 1))
        h.put(OBJ + 0x30, 0xa3398000)
        h.call(cw.MOVIE_SCALE, stop=0x10542c64, regs={4: 0, 5: OBJ + 12, 6: OBJ})
        frame = h.get(STACK_TOP + 0x20, '12I')
        assert frame[:4] == (0xa3398000, 0xa3398000 + decoded * decoded_h, decoded, decoded_h), frame
        assert frame[8:] == (y, y + 720 * lcd, 720, lcd), frame


def subjects(h, og):
    """Faces, bodies and eyes: drawn by the stock overlay where the screen shows them."""
    task, settings, done, message = PARAM, PARAM + 0x200, PARAM + 0x1800, PARAM + 0x800
    saved = bytes(h.u.mem_read(PARAM, 0x2000))
    faces = [(10, 40, 8, 8), (154, 102, 40, 40), (300, 200, 9, 9), (380, 30, 32, 32), (4, 6, 6, 6), (230, 40, 0, 0)]

    def record(code):
        x, y, _, _, sx, sy, w, ht = struct.unpack('<8H', h.u.mem_read(0x115A9748 + 0x264 * code - 12, 16))
        assert (w, ht) == (384, 216)
        return 2 * x, 2 * y, sx / 128, sy / 128     # the start counts pairs of pixels

    # screen = f(front-end pixel): standby 1390 x 918 from (5, 6); recording 3840 x 2560 from (82, 18)
    x0, y0, sx, sy = record(5)
    standby = lambda x, y: ((x0 + sx * x - 5) * 720 / 1390, 2 + (y0 + sy * y - 6) * 476 / 918)
    rx, ry, tx, ty = record(8)
    movie = lambda x, y: ((rx + tx * x - 82) * 720 / 3840, 2 + (ry + ty * y - 18) * 476 / 2560)
    cases = [(0, 0x202, 5, (384, 216), movie), (0, 0x202, 2, (384, 216), movie), (1, 0x202, 5, (384, 216), standby),
             (0, 0x202, 1, (384, 216), None), (0, 0x201, 5, (384, 216), None), (1, 0x201, 5, (384, 216), None),
             (0, 0x202, 5, (384, 256), None), (1, 0x202, 5, (384, 256), None)]
    for live, mode, rate, sizes, screen in cases:
        screen = screen if og else None
        h.u.mem_write(PARAM, bytes(0x2000))
        h.put(task + 0x144, settings)
        h.put(settings, 1, live)
        h.u.mem_write(settings + 0x4d4, struct.pack('<HB', mode, rate))
        h.u.mem_write(settings + 0x1488, b'\x03')
        h.call(0x100AB43A, stop=0x100AB446, regs={6: task, 4: done, 5: 0x55, 8: 1})
        assert (h.reg(0), h.reg(1)) == (settings + 0x1000, 3)
        h.u.mem_write(done + 0xba, struct.pack('<2H', *sizes))
        h.put(done + 0x17c, 0x1234)
        h.put(message + 0x38, len(faces))
        for i, face in enumerate(faces):
            for at in native_og.SUBJECT_RECTS:
                h.u.mem_write(message + 0x3c + i * 0x40 + at, struct.pack('<4h', *face))
        h.call(0x100AB904, stop=0x100AB90C, regs={4: done, 5: message, 6: 6, 7: 7})
        assert h.word(message + 0xfec) == 0x1234 and (h.reg(4), h.reg(5), h.reg(6), h.reg(7)) == (done, message, 6, 7)
        for i, (x, y, w, ht) in enumerate(faces):
            for at in native_og.SUBJECT_RECTS:
                got = h.get(message + 0x3c + i * 0x40 + at, '4h')
                if screen is None or not w:
                    assert got == (x, y, w, ht), (got, live, mode, sizes)
                    continue
                want = screen(x, y)
                drawn = got[0] * 720 / 384, 38 + got[1] * 404 / 216         # the stock overlay
                want = min(max(want[0], 0), 383 * 1.875), min(max(want[1], 38), 38 + 215 * 404 / 216)
                assert max(abs(drawn[0] - want[0]), abs(drawn[1] - want[1])) <= 4, (got, drawn, want, live)
                assert got[2:] == ((w + w // 32, ht + ht // 32) if screen is movie else (w, ht))
        # the quick message must land where the list puts the same face
        for tracked in (7, 0xffffffff):
            for i, face in enumerate(faces):
                h.u.mem_write(message, struct.pack('<I2HI2B4hHI', 1, *sizes, tracked, 1, 0, *face, 0, 0x55))
                before = bytes(h.u.mem_read(message, 0x1c))
                h.call(0x10196328, stop=0x10196330, regs={0: 0xABC, 4: message, 5: 1})
                assert [h.reg(r) for r in (0, 1, 2, 4, 5)] == [0xC237F068, message, 0x1c, message, 0xABC]
                after = bytes(h.u.mem_read(message, 0x1c))
                if screen is None or tracked == 0xffffffff or not face[2]:
                    assert after == before
                    continue
                listed = list(h.get(message + 0x3c + i * 0x40 + 6, '4h'))
                listed[1] = max(listed[1], listed[3] // 4)      # leaves room for eyes above the centre
                assert list(struct.unpack_from('<4h', after, 14)) == listed
                assert after[:14] == before[:14] and after[22:] == before[22:]
    h.u.mem_write(PARAM, saved)


def decoded_uv(h):
    """The decoder must put the colours where the players read them: at width * height."""
    for w, ht, kind in ((W, H, 0), (3840, 2160, 0), (3840, H, 0), (W, 2160, 0), (1920, 1080, 1), (1280, 720, 2)):
        h.put(cw.DECODER_INFO + 4, w, ht)
        h.u.mem_write(PARAM, bytes([kind, 5]) + bytes(6))
        h.call(0x1055ED8E, stop=0x1055EDA2, regs={5: PARAM})
        stock = {0: (0x7E9000, 2160), 1: (0x1FE000, 1080), 2: (0xE1000, 720)}[kind]
        assert (h.reg(0), h.reg(1)) == ((W * H, 2160) if (w, ht) == (W, H) else stock), (w, ht, h.reg(0), h.reg(1))
    assert W * H * 3 // 2 <= 0xBDD800


def pool(h, large, w, ht):
    """The 4K decoder has 7 frame buffers, the others 12: every place that decides must agree."""
    h.put(cw.DECODER_INFO + 4, w, ht)
    asked = []
    h.stub(0x1053f6aa, lambda: asked.append(h.reg(0)) or 0)
    seen = {0x1053fe02: 0, 0x1053fdf0: 0}
    for site in seen:
        h.stub(site, lambda site=site: seen.update({site: seen[site] + 1}) or 0)
    h.call(0x1053fe50, stop=0x1053ff0a, regs={4: OBJ})
    count = 7 if large else 12
    assert set(seen.values()) == {count}, (w, ht, seen)
    ring = 0xC3605000
    pointer = ((0x105408FA + 4) & ~3) + 0x38C
    index = h.word(pointer)
    h.u.mem_write(index, bytes([count - 1]))
    h.call(0x105408E6, 1)
    assert h.get(index, 'B') == (0,), (w, ht)
    for start, stop, base in ((0x10540D3A, 0x10540D58, 5), (0x105411BA, 0x105411D4, 8)):
        h.put(ring + 4, w, ht)
        # 1 / 0: the two values the stock code has in r4 / r5 (r8) there
        h.call(start, stop=stop, regs={base: ring, 4: 1, **({5: 0} if base == 8 else {8: 0})})
        assert h.get(STACK_TOP, 'B') == (1 if large else 0,), (hex(start), w, ht)


def file_class(h):
    """The size class the player gives a clip (0 = 4K, 1 = 1080p, 5 = unknown: not played)."""
    for w, ht, wanted, kept in ((W, H, 0, H), (3840, 2160, 0, 2160), (3840, 2532, 0, 2160), (1920, 1080, 1, 1080),
                                (1280, 720, 2, 720), (W, 2160, 0, 2160), (1920, H, 5, H)):
        h.put(PARAM, 0)
        h.u.mem_write(PARAM + 2, struct.pack('<H', w))
        h.call(cw.PLAYBACK_SITE, stop=0x104E590C, regs={0: ht, 4: PARAM, 5: 0, 6: 1})
        assert h.get(PARAM + 4, 'HB') == (kept, wanted), (w, ht, h.get(PARAM + 4, 'HB'))


def scaler(h, og, at=native_og.CROP_AT[0]):
    """The tile list of one recorded frame: the stock buffer layout, and for Open Gate the right pixels."""
    tiles = h.tiles()
    assert tiles['target'] == (3840, 2160) and tiles['grid'] == (32, 17) and tiles['published_grid'] == (32, 18)
    size = PARAM, PARAM + 4
    # The hardware's own size, from the list: must be the buffer's pitch and lines (3984 x 2176).
    h.put(STACK_TOP, *size)
    h.u.reg_write(arm.UC_ARM_REG_SP, STACK_TOP)
    h.call(0x100E6F88, GRID, 32, 17, 0)
    assert h.get(PARAM, '2I') == h.get(DST + 0x1e, '2H') == (3984, 2176), (h.get(PARAM, '2I'), h.get(DST + 0x1e, '2H'))
    grid = [[struct.unpack('<10I', h.u.mem_read(GRID + 40 * (r * 32 + c), 40)) for c in range(32)] for r in range(18)]
    corners = [[[(x & 0x7fffff) / 256 for x in tile[:8]] for tile in line] for line in grid]
    if not og:
        assert tiles['margins'] == (2, 2, 2, 2)
        return grid
    assert tiles['source'] == (3980, 2628), tiles
    assert tiles['margins'] == (at, (3980 - at - 4800) & 0xffffffff, 2, native_og.BOTTOM & 0xffffffff), tiles
    step = 128 * 1.25
    assert at + 24 * step <= 3980 and 2 + 16 * step <= 2594      # the picture ends there (docs)
    for r in range(18):
        for c in range(1, 32):          # column 0 is the 128 pixels before the picture
            x0, y0, x1, y1, x2, y2, x3, y3 = corners[r][c]
            left, top = at + step * (min(c, 24) - 1), 2 + step * min(r, 15)
            for got, want in ((x0, left), (x2, left), (x1, left + step), (x3, left + step),
                              (y0, top), (y1, top), (y2, top + step), (y3, top + step)):
                assert abs(got - want) < 0.6, (r, c, got, want)
            assert 0 <= x0 < x1 <= 3980 and 0 <= y0 < y2 <= 2628, (r, c)
    return grid


def cover(h, og):
    """The clip's cover: the middle of the picture for Open Gate, else the recorded frame as it is."""
    for w, ht in ((3840, 2160), (1920, 1080), (1280, 720)):
        frame = bytearray(range(0x68))
        struct.pack_into('<4H', frame, 0x0a, w, ht, 128, 0)
        h.u.mem_write(PARAM, bytes(frame))
        h.call(0x1009F884, PARAM, 0x12345678, stop=0x1009F8B2)
        reg = lambda name: h.u.reg_read(getattr(arm, 'UC_ARM_REG_' + name))
        used = bytes(h.u.mem_read(reg('R8'), 0x68))
        cut = og and w == 3840
        if cut:
            x, y = 128 + (W - 1920) // 2, (H - 1080) // 2
            assert x + 1920 <= 128 + W and y + 1080 <= H and reg('R8') != PARAM
            struct.pack_into('<4H', frame, 0x0a, 1920, 1080, x, y)
        else:
            assert reg('R8') == PARAM
        assert used == frame and h.u.mem_read(PARAM + 0x0a, 4) == struct.pack('<2H', w, ht)
        kind = h.u.mem_read(reg('R0'), 1)[0]
        assert kind == {3840: 1 if cut else 2, 1920: 1, 1280: 0}[w] and reg('R7') == 0x12345678 and reg('R4') == reg('R6') == 1


def monitor(h, og):
    """The reduced copy for the screen: starts and steps of the resizer (16.16), all output pixels inside the picture."""
    for (w, ht, pitch, lines, x), (dw, dh) in itertools.product(
            ((3840, 2160, 3984, 2176, 128), (3840, 2160, 3840, 2160, 0), (1920, 1080, 2064, 1088, 128)),
            ((720, 476), (720, 404), (1920, 1080), (640, 480))):
        cut = og and pitch == 3984 and (dw, dh) == (720, 476)
        h.u.mem_write(PARAM, bytes(0x1c))
        h.put(STACK_TOP, x // 2, 0, dw, dh, 768, 512, 0, PARAM)
        h.call(0x100E6E0C, w // 2, ht // 2, pitch // 2, lines // 2)
        x0, y0, dx, _, _, dy = h.get(PARAM, '6I')
        sw, sh = (W // 2, H // 2) if cut else (w // 2, ht // 2)
        if sw >= dw:
            assert (dx, dy) == ((sw << 16) // dw, (sh << 16) // dh), (dx, dy, sw, dw)
        assert x // 2 << 16 <= x0 and x0 + dx * (dw - 1) <= x // 2 + sw - 1 << 16
        assert y0 + dy * (dh - 1) <= sh - 1 << 16
        # The resizer's centre is the picture's centre.
        assert abs(x0 + dx * (dw - 1) / 2 - ((x // 2 << 16) + ((sw - 1) << 15))) < 65536


def monitor_graph(h, og):
    """The same through the stock setup of the whole recording job, with the frame's real description:
    three copies, sizes as read from the camera while it had recorded Open Gate (2026-12-22)."""
    copies = ((0x410, 0xC18F16B0, 1920, 1080, 1920, 1090), (0x270, 0xC18F1750, 720, 476, 768, 512),
              (0x5b0, 0xC18F17F0, 1024, 576, 1024, 582))
    for offset, regs, w, ht, pitch, lines in copies:
        h.u.mem_write(regs, bytes(0x1c))
        h.u.mem_write(TASK + offset, struct.pack('<BB2x7H', 2, 0, 0, pitch, lines, w, ht, 0, 0))
    h.call(0x100E85A0, TASK, PARAM, PARAM + 0x40, stop=0x100E888A)
    for offset, regs, w, ht, pitch, lines in copies:
        x0, _, dx, _, _, dy, size = h.get(regs, '7I')
        sw, sh = (W // 2, H // 2) if og and w == 720 else (1920, 1080)
        assert (dx, dy) == ((sw << 16) // w, (sh << 16) // ht), (w, dx, dy, og)
        assert 64 << 16 <= x0 and x0 + dx * (w - 1) <= (64 + sw - 1) << 16
        assert size & 0x3fff == pitch and ht <= size >> 16 <= lines, (w, size & 0x3fff, size >> 16, lines)


def headers(h, source, width, height, rate, container):
    cfg = bytearray(parameters())
    struct.pack_into('<4I', cfg, 0, source, 1080 if source == 1920 else 2160, 1000 if rate == 3 else 1001,
                     {2: 30000, 3: 25000, 4: 24000}[rate])
    h.u.mem_write(PARAM, bytes(cfg))
    h.u.mem_write(OBJ, object_bytes(OBJ))
    h.u.mem_write(OBJ, bytes([container]))
    assert h.call(CONFIGURE, OBJ, PARAM) == 0
    assert h.u.mem_read(PARAM, len(cfg)) == cfg
    assert h.get(OBJ + 0x430, 'II') == (width, height)
    assert h.call(VIDEO_CONSTRUCTOR, OBJ) == 0
    assert h.u.mem_read(OBJ + 0x12d, 8) == struct.pack('>II', width << 16, height << 16)
    for writer in (0x102EC8E8, 0x102ECA2A):
        h.put(OBJ + 0x1f0, ENTRY)
        h.put(STACK_TOP, 4, ENTRY + 0x400)
        h.u.mem_write(ENTRY, bytes(256))
        assert h.call(writer, OBJ, PARAM, 8, PARAM + 8) == 0
        assert h.u.mem_read(ENTRY + 4, 4) == b'avc1'
        assert h.u.mem_read(ENTRY + 32, 4) == struct.pack('>HH', width, height)


def verify(resident, patch, report):
    state = MENU + report['state_offset']
    aspect = report.get('movie_aspect', report)
    assert aspect['coded'] == [W, H] and W * 2 == H * 3
    assert cw.TKHD_SITE not in {e.address for e in patch.edits}
    flags = None                                        # stock tile list from the previous non-og pass
    for base in (0x8A000000, 0xC3430000):
        for preset, mode in ((0, 0), (3, 0), (1, 0), (2, 0), (None, 0), (3, 1)):
            h = machine(resident, patch, base)
            if preset is None:
                h.put(STATE_ANCHOR + 16, 0)
            else:
                h.put(state + cw.WINDOW_PRESET, preset)
            h.put(state + cw.SNAP_BUF, 0xC3700000)
            original, height = (1920, 1080) if mode else (3840, 2160)
            og = preset == 3 and not mode
            coded = (W, H) if og else (original, height)
            code, plan, source = h.descriptors(2 - mode, 2 - mode)
            assert h.get(DST + 0x22, '2H') == (original, height)
            if not mode:
                assert h.get(DST + 0x1e, '2H') == (3984, 2176)
                assert h.get(DST + 0x26, '2H') == (128, 0)
                y, uv = h.get(DST + 0x2c, '2I')
                assert uv - y + 3984 * height // 2 <= 0xc6cc00
            if og:
                assert (code, plan, source) == (8, (6000, 4000, 2656), (3980, 2628, 10, 14))
            if not mode and preset in (0, 3, None):
                grid = scaler(h, og)
                if og:
                    assert flags == [tile[8] for line in grid for tile in line]     # as the stock list
                    assert h.setup() == 9
                    monitor_graph(h, True)
                else:
                    flags = [tile[8] for line in grid for tile in line]
                    assert h.setup() == 9
                    monitor_graph(h, False)
            for rate in (2, 3, 4):
                for quality in (0, 1):
                    encoder(h, mode, rate, quality, *coded)
                for container in (0, 1):
                    headers(h, original, *coded, rate, container)
            hits = h.get(state + aspect['native_stats_offset'], '3I')
            assert hits == ((0, 6, 6) if og else (0, 0, 0)), hits
            cover(h, preset == 3)
            monitor(h, preset == 3)
            if not mode:
                input_ring(h)
            playback(h)
            for w, ht, expected in ((W, H, 0), (3840, 2160, 0), (4096, 2160, 0),
                                    (W, 1080, 1), (1920, 1080, 1), (1280, 720, 2)):
                assert h.call(cw.DECODER_CLASS, w, ht) == expected
            for w, ht, large in ((W, H, 1), (3840, 2160, 1), (4096, 2160, 1), (1920, 1080, 0), (1280, 720, 0)):
                pool(h, large, w, ht)
            file_class(h)
            decoded_uv(h)
            subjects(h, preset == 3)
    print('PASS: two relocations, Full/Stock/other presets/no menu/1080p, AVC, tkhd, avc1 and decoder class')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--kit', type=Path)
    parser.add_argument('--source', type=Path, default=ROOT / 'Z_30_0120.bin')
    args = parser.parse_args()
    if args.kit:
        report = json.loads((args.kit / 'cmos-window-report.json').read_text())['features']['cmos_window']
        return verify((args.kit / card.RESIDENT_NAME).read_bytes(), card.parse((args.kit / card.PATCH_PATH).read_bytes()),
                      report)
    from z30_extensions.container import extract_eg
    stock = extract_eg(args.source.read_bytes())
    resident = card.build_resident(stock)
    patch, report = card.build_card(stock, 'full', resident, menu_tab=True)
    verify(resident.image, patch, report['features']['open_gate'])


if __name__ == '__main__':
    main()
