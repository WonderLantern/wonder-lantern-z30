# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay a linked --native-og card kit in Unicorn. No camera or SD card I/O.

Synthetic menu state, B3 settings, pools, and SPS/PPS placeholders. This
checks software configuration, not DMA, hardware encoding or media playback.
"""
import argparse
import json
from pathlib import Path
import struct

from replay_video_handoff import Handoff, DST, STACK_TOP, REQUEST, SUBMIT
from verify_oversampled_1080p import card
from video_rot_fixture import CONFIGURE, VIDEO_CONSTRUCTOR, object_bytes, parameters
from z30_extensions.features.menu.layout import STATE_ANCHOR, MAGIC
from z30_extensions.features.research import cmos_window as cw, native_og

MENU = 0xC3500000
CONFIG = 0xC1D6EAD8
OBJ, PARAM, ENTRY = 0xC3600000, 0xC3603000, 0xC3604000
MMIO = 0x24070000


def machine(kit, patch, base):
    h = Handoff((kit / card.RESIDENT_NAME).read_bytes(), scatter=True)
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
    for w, ht, decoded, lcd in ((3264, 2160, 3264, 480), (3840, 2160, 3840, 400),
                                (3840, 2532, 3840, 480), (3264, 2160, 3264, 480)):
        h.u.mem_write(PARAM, bytes(0x5c))
        h.put(PARAM + 4, w, ht)
        h.call(cw.DECODER_EVENT, 0x43060010, PARAM)
        assert h.get(cw.DECODER_INFO + 4, 'II') == (decoded, 2160)
        h.u.mem_write(cw.MOVIE_LCD, struct.pack('<I6H', 1, 720, 400, 0, 40, 720, 440))
        h.u.mem_write(STACK_TOP + 0x58, struct.pack('<I2HI16x', 1, 720, 400, 1))
        h.put(OBJ + 0x30, 0xa3398000)
        h.call(cw.MOVIE_SCALE, stop=0x10542c64, regs={4: 0, 5: OBJ + 12, 6: OBJ})
        frame = h.get(STACK_TOP + 0x20, '12I')
        assert frame[:4] == (0xa3398000, 0xa3398000 + decoded * 2160, decoded, 2160), frame
        assert frame[8:] == (y, y + 720 * lcd, 720, lcd), frame


def headers(h, source, width, height, rate, container):
    cfg = bytearray(parameters())
    struct.pack_into('<4I', cfg, 0, source, height, 1000 if rate == 3 else 1001,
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


def verify(kit):
    patch = card.parse((kit / card.PATCH_PATH).read_bytes())
    report = json.loads((kit / 'cmos-window-report.json').read_text())['features']['cmos_window']
    state = MENU + report['state_offset']
    assert report['movie_aspect']['coded'] == [3264, 2160]
    assert cw.TKHD_SITE not in {e.address for e in patch.edits}
    for base in (0x8A000000, 0xC3430000):
        for preset, mode in ((3, 0), (0, 0), (1, 0), (2, 0), (None, 0), (3, 1)):
            h = machine(kit, patch, base)
            if preset is None:
                h.put(STATE_ANCHOR + 16, 0)
            else:
                h.put(state + cw.WINDOW_PRESET, preset)
            h.put(state + cw.SNAP_BUF, 0xC3700000)
            original, height = (1920, 1080) if mode else (3840, 2160)
            width = native_og.WIDTH if preset == 3 and not mode else original
            code, plan, source = h.descriptors(2 - mode, 2 - mode)
            assert h.get(DST + 0x22, '2H') == (width, height)
            if not mode:
                assert h.get(DST + 0x1e, '2H') == (3984, 2176)
                assert h.get(DST + 0x26, '2H') == (128, 0)
                y, uv = h.get(DST + 0x2c, '2I')
                assert uv - y + 3984 * height // 2 <= 0xc6cc00
            tiles = h.tiles()
            assert tiles['target'] == (width, height)
            if width == native_og.WIDTH:
                assert (code, plan, source) == (8, (6000, 4000, 2656), (3980, 2628, 10, 14))
                assert tiles['margins'] == (2, 2, 2, 2) and tiles['tile'] == (7, 7)
                x, y = tiles['q16']
                assert abs(x - y) < y * 0.005
                print(hex(base), tiles)
                assert h.setup() == 9
            for rate in (2, 3, 4):
                for quality in (0, 1):
                    encoder(h, mode, rate, quality, width, height)
                for container in (0, 1):
                    headers(h, original, width, height, rate, container)
            hits = h.get(state + report['movie_aspect']['native_stats_offset'], '3I')
            assert hits == ((1, 6, 6) if width == native_og.WIDTH else (0, 0, 0)), hits
            if not mode:
                input_ring(h)
            playback(h)
            for w, ht, expected in ((3264, 2160, 0), (3840, 2160, 0), (4096, 2160, 0),
                                    (3264, 1080, 1), (1920, 1080, 1), (1280, 720, 2)):
                assert h.call(cw.DECODER_CLASS, w, ht) == expected
    print('PASS: two relocations, Full/Stock/other presets/no menu/1080p, AVC, tkhd, avc1 and decoder class')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    verify(parser.parse_args().kit)
