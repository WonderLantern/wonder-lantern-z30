# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live Photo's 1632x1088 frames through the stock code, in Unicorn (docs/live-photo.md). No camera I/O.

Runs the patched frame descriptor, the stock scaler job builder and the patched H.264 constructor,
each with the session's switch on and off. Settings and pools are synthetic; DMA, the ISP and the
hardware encoder are not modelled.

  python tools/verify_live_photo_frame.py
"""
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

from replay_video_handoff import AUX, CTX, DST, FRONT, REQUEST, SRC, SUBMIT, Handoff
from z30_extensions.container import extract_eg
from z30_extensions.features.research import live_photo as lp
from z30_extensions.plan import Plan
from z30_extensions.platform.z30_120 import BASE, SCATTER

TAIL, MMIO, CONFIG = 0x24000000, 0x24070000, 0xC1D6EAD8


def machine(plan, **switches):
    h = Handoff(bytes(plan.source))
    # Initialized data, under the dispatch entries that Handoff seeded.
    seeded = [(at, bytes(h.u.mem_read(at, n))) for at, n in ((0xC1810378, 32), (0xC18109C0, 4), (0xC18109EC, 4))]
    source, destination, size, _ = SCATTER
    h.copy(destination, source, size)
    for at, data in seeded:
        h.u.mem_write(at, data)
    h.u.mem_map(TAIL, 0x20000)
    h.u.mem_map(MMIO, 0x2000)
    h.u.mem_write(TAIL, bytes(plan.tail))
    for edit in plan.edits:
        h.u.mem_write(BASE + edit.offset, edit.replacement)
    feature = plan.features['live_photo']
    for name, value in switches.items():
        h.put(feature['state'] + feature['fields'][name], value)
    return h


def scaler(plan, armed):
    h = machine(plan, armed=armed)
    # Photo live view: settings type 0, the 3:2 frame the sensor is read into.
    h.put(SRC + 4, AUX)
    h.put(AUX, 0x40000000)
    h.call(0x10145752, SRC, FRONT, 0x1B)
    h.put(DST + 4, AUX + 16)
    h.put(AUX + 16, 0x50000000)
    h.call(0x10145F60, DST, FRONT)
    pitch, uv_pitch = h.get(DST + 0x1A, 'HH')
    size = h.get(DST + 0x22, '2H')
    y, uv = h.get(DST + 0x2C, '2I')
    assert pitch == uv_pitch and h.get(DST + 0x26, '2H') == (0, 0) and uv - y == 0x226500
    assert pitch * size[1] <= uv - y and uv - y + pitch * size[1] // 2 <= 0x339800
    h.put(CTX + 0x144, FRONT)
    h.put(CTX + 0x94, SRC)
    h.put(CTX + 0xA8, DST)
    h.put(CTX + 0x30, 1)
    h.put(CTX + 0xD, 10)
    job = h.tiles()
    assert job['target'] == size, job
    return pitch, size, h.get(SRC + 0x22, '2H'), [q / 65536 for q in job['q16']], job


def encoder(plan, square, pitch):
    h = machine(plan, square=square)
    width, height = (1632, 1088) if square else (1920, 1080)
    # As lp's encoder_open: 1080p class, rate code 2.
    h.u.mem_write(CONFIG, struct.pack('<5I', 0x00010201, 15, 24000000, 19200000, 0))
    assert h.call(0x102C9B5E, stop=0x102C9C2C) == 0
    submit = h.word(0xC1808868 + 0x24)
    assert h.get(submit + 2, 'HH') == (width, height), h.get(submit + 2, 'HH')
    h.call(0x102DFF5C, submit, 0, 0, 0)
    assert (h.word(MMIO + 0xE00) & 0x1FFF, h.word(MMIO + 0xE04)) == (width, height)
    blocks = ((width + 15) // 16) * ((height + 15) // 16)
    result = width, height, h.get(submit + 0x60, 'BB'), h.word(MMIO + 0xC80), blocks
    # Three frames in the staging layout of live_photo.c feed(), through the stock input ring.
    expected = []
    for y in (0xDE900000, 0xDEBFE000, 0xDEEFC000):
        h.put(REQUEST, height << 16 | width, y, pitch, y + 0x200000, pitch)
        assert h.call(0x102BBEF0, REQUEST) == 1
        expected += [pitch * height * 3 // 2, y, y + 0x200000]
    assert h.call(0x102C9684, 0, 0, stop=0x102C9788) == SUBMIT
    assert h.get(SUBMIT, '10I') == (3, *expected)
    return result


def main():
    plan = Plan(extract_eg((ROOT / 'Z_30_0120.bin').read_bytes()), tail_base=TAIL)
    lp.add(plan, lp.compile_code())
    for armed, size, pitch in ((0, (1920, 1080), 1920), (1, (1632, 1088), 1664)):
        result = scaler(plan, armed)
        print('armed' if armed else 'stock', result)
        assert result[:2] == (pitch, size)
        x, y = result[3]
        assert (abs(x / y - 1) < 0.005) == bool(armed)
    for square in (0, 1):
        result = encoder(plan, square, 1664 if square else 1920)
        print('encoder', result)
    print('PASS')


if __name__ == '__main__':
    main()
