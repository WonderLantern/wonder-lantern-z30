# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the relocated UI hooks with stubbed camera services, no camera required."""

import io
import json
from PIL import Image
import struct
from types import SimpleNamespace
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0 as R, UC_ARM_REG_LR as LR, UC_ARM_REG_SP as SP, UC_ARM_REG_PC as PC
from build_flow import card, DEST, ROOT, extract_eg
from z30_extensions.features.card import debug_ptp as dbg
from z30_extensions.features.photo.bird_area import PAGES
from z30_extensions.features.photo.bird_strip import icon


def verify(patch_path=DEST / 'Z30/WL.PATCH', metadata=DEST / 'link.json', base=0xC2CE0000):
    patch = card.parse(patch_path.read_bytes())
    meta = json.loads(metadata.read_text())
    delta = base - card.LINK_BASE
    stop = base + 0x100000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(0xC1800000, 0x1800000)
    u.mem_map(0x10300000, 0x200000)
    u.mem_write(base, card.relocate(patch.tail, patch.relocs, delta))
    # Exercise actual control flow, including branches back into the first
    # instructions of a loop. Executing only the trampoline misses those.
    stock = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    for a, length in [(0x1030BBA6, 38), (0x10325D60, 18), (0x1032AE44, 44), (0x1032B000, 8)]:
        off = a - 0x10020000
        u.mem_write(a, bytes(stock[off : off + length]))
        for edit in patch.edits:
            if a <= edit.address < a + length:
                assert u.mem_read(edit.address, len(edit.expected)) == edit.expected
                u.mem_write(edit.address, card.relocate(edit.replacement, edit.relocs, delta))
    stack = stop + 0x10000
    events = []
    mocks = {}
    status = meta['bird_status']
    cfg = meta['menu_framework']['functions']
    read, write = [(int(cfg['cfg_' + name], 16) & ~1) + delta for name in ('read', 'write')]
    settings = bytearray(16)

    def word(a):
        return struct.unpack('<I', u.mem_read(a, 4))[0]

    def put(a, v):
        u.mem_write(a, struct.pack('<I', v))

    def hook(uc, pc, size, _):
        if pc in (read, write):
            assert uc.reg_read(R) == status['tag']
            ptr = uc.reg_read(R + 1)
            if pc == read:
                uc.mem_write(ptr, bytes(settings))
            elif mocks[write]:
                settings[:] = uc.mem_read(ptr, 16)
        if pc in mocks:
            events.append((pc, uc.reg_read(R), uc.reg_read(R + 1), uc.reg_read(R + 2)))
            uc.reg_write(R, mocks[pc])
            uc.reg_write(PC, uc.reg_read(LR))

    u.hook_add(UC_HOOK_CODE, hook)

    def call(addr, arg=0, end=stop):
        events.clear()
        u.reg_write(R, int(arg))
        u.reg_write(SP, stack)
        u.reg_write(LR, stop + 1)
        u.emu_start(addr | 1, end, count=1200)
        assert u.reg_read(PC) == end, hex(u.reg_read(PC))
        return u.reg_read(R)

    for i in (1, 2):
        assert call(base + patch.init[i]) == 1
    handler = word(word(dbg.DEBUG_STATE_CELL) + dbg.S_EXT_HANDLER)
    for op in (0x9FF0, 0x9FFC, 0x9FFD, 0x9FFE, 0x9FFF):
        assert word(call(handler, op)) == op
    assert not call(handler, 0x1001)
    print('USB controls, UI and reboot OK')
    mocks.update({read: 1, write: 1})
    masks = {int(k): v for k, v in status['masks'].items()}
    tiles = (0xC18431FC, 0xC1865474)
    pairs = [
        0x107A,
        0x10B3,
        0x10B5,
        0x10B9,
        0x10B7,
        0x10B1,
        0x1585,
        0x1582,
        0x158A,
        0x158D,
        0x107B,
        0x10B4,
        0x10B6,
        0x10BA,
        0x10B8,
        0x10B2,
        0x1587,
        0x1584,
        0x158C,
        0x1589,
    ]
    u.mem_map(0x1073F000, 0x1000)
    u.mem_write(0x1073FA2A, bytes(stock[0x71FA2A : 0x71FA2A + 20]))
    u.mem_write(0x1073F28C, struct.pack('<20H', *pairs))
    mocks[0x104574A8] = 0
    restore = status['restore'] + delta
    assert patch.init.index(restore - base) > 0
    flags = status['flags'] + delta
    for a, b, reserved in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0), (1, 0, 3)]:
        settings[:] = struct.pack('<4I', a, b, reserved, 0)
        for tile in tiles:
            put(tile, 0x158D)
        u.mem_write(flags, bytes(24))
        assert call(restore) == 1
        assert (word(flags), word(flags + 4)) == ((a, b) if max(a, b) <= 1 and not reserved else (0, 0))
        mocks.update(dict.fromkeys([0x1032591C, 0x10326544, 0x1036BBEA, 0x103719C6, 0x10453A98, 0x104BE1E8], 0))
        mocks[0x103250D6] = 1
        mocks[0x10453FAC] = 0
        pending = bool(word(flags) or word(flags + 4))
        assert word(flags + 20) == int(pending)
        for visible in (0, 1, 1):
            u.mem_write(0xC1822B10, bytes(97))
            u.mem_write(0xC1822B11, bytes([visible]))
            u.reg_write(R + 4, stack + 128)
            u.reg_write(R + 5, 0)
            u.reg_write(R + 7, stack + 24)
            u.reg_write(R + 8, stack + 48)
            call(0x1030BBA6, end=0x1030BBCC)
            assert [v[1] for v in events if v[0] == 0x1032591C] == list(range(66))
            assert u.reg_read(SP) == stack
            assert u.reg_read(R + 4) == stack + 128 and u.reg_read(R + 5) == 0
            expected = bool(visible and pending)
            assert [u.mem_read(0xC1822B10 + i, 1)[0] for i in (0, 48, 96)] == [0] * 3
            assert [v[0] for v in events].count(0x104BE1E8) == 19
            assert u.reg_read(R + 7) == stack + 24 and u.reg_read(R + 8) == stack + 48
            u.reg_write(R + 2, 5)
            call(status['refresh'] + delta, end=0x10324324)
            assert events[-1] == (0x10453FAC, 0x10453AC3, 3, 5)
            assert [v[0] for v in events].count(0x10326544) == int(expected)
            if visible:
                pending = False
        assert not word(flags + 20)
        for bank in (0, 1):
            u.mem_write(0xC237CBB1, bytes([bank]))
            active = word(flags + bank * 4)
            assert word(tiles[bank]) == (masks[0x158D] if active else 0x158D)
            for row in range(10):
                fill, outline = pairs[row], pairs[row + 10]
                if row == 9 and active:
                    fill, outline = masks[fill], masks[outline]
                assert call(status['hud'] + delta, row, 0x10326622) == outline
                assert u.reg_read(R + 3) == fill and u.reg_read(R + 2) == 0
            for current in (0x156A, 0x1572, 0x18B):
                u.reg_write(R + 4, stack + 128)
                u.reg_write(R + 5, current)
                call(status['parents'][bank] + delta, end=(0x10490580, 0x104898B4)[bank])
                assert u.reg_read(R + 5) == (masks[current] if active and current == 0x156A else current)
    mocks[read] = 0
    settings[:] = struct.pack('<4I', 1, 1, 0, 0)
    assert call(restore) == 1 and not word(flags)
    mocks[read] = 1
    mocks[write] = 0
    u.reg_write(R + 1, 1)
    call(status['change'] + delta, flags)
    assert word(flags + 16) == 1
    mocks[write] = 1
    u.reg_write(R + 1, 1)
    call(status['change'] + delta, flags)
    assert not word(flags + 16) and settings == struct.pack('<4I', 1, 0, 0, 0)
    print(
        'All 66 widgets and stock paint loop, restore flags, reject invalid config, retry failed write, isolate icons OK'
    )
    images = meta['images']

    def dimensions(image_id):
        offset = image_id - int(images['first_image'], 16)
        assert 0 <= offset < images['count']
        addr = int(images['table'], 16) + delta + 20 * offset
        assert word(addr) == 0x100
        png = word(addr + 16)
        assert u.mem_read(png, 8) == b'\x89PNG\r\n\x1a\n'
        w, h = struct.unpack('>II', u.mem_read(png + 16, 8))
        assert (w, h) in [(46, 32), (50, 36), (72, 36)]
        plan = SimpleNamespace()
        icon(plan, w, h, outline=w == 50)
        assert u.mem_read(png, word(addr + 4)) == plan.extra_images[0][0]
        return w, h

    # For an already rendered animal icon, no old fill or outline pixels
    # should remain transparent when the restored subject is drawn over it.
    for index in (0x158D, 0x1589):
        addr = 0x10E41BFC + 20 * index - 0x10020000
        pointer = struct.unpack_from('<I', stock, addr + 16)[0] - 0x10020000
        length = struct.unpack_from('<I', stock, addr + 4)[0]
        old = Image.open(io.BytesIO(stock[pointer : pointer + length]))
        if index == 0x158D:
            old_fill = old
        else:
            old_edge = old
    plan = SimpleNamespace()
    icon(plan, 46, 32)
    icon(plan, 50, 36, outline=True)
    fill, edge = [Image.open(io.BytesIO(data)) for data, _ in plan.extra_images]
    for y in range(36):
        for x in range(50):
            inside = 2 <= x < 48 and 2 <= y < 34
            if old_edge.getpixel((x, y)) or (inside and old_fill.getpixel((x - 2, y - 2))):
                assert edge.getpixel((x, y)) or (inside and fill.getpixel((x - 2, y - 2))), (x, y)
    print('HUD covers all preloaded animal pixels')
    for bank, (obj, count, area, key, animal, init, commit) in enumerate(PAGES):
        data = meta[f'bird_af{bank}']
        strip = meta[f'bird_strip{bank}']
        flag = data['flag'] + delta
        u.mem_write(0xC237CBB1, bytes([bank]))
        assert dimensions(masks[0x1589]) == (50, 36)
        assert word(data['controls'] + delta + 28 * (count - 1) + 20) == 0x156A
        assert dimensions(strip['mask']) == (46, 32)
        assert dimensions(word(data['controls'] + delta + 28 * count + 20)) == (72, 36)
        assert flag == strip['flag'] + delta
        assert word(data['controls'] + delta + 28 * count + 24) == data['ident']
        for j, (wrap, stock) in enumerate(data['hooks']):
            put(flag, int(j < 2 * count))
            call(wrap + delta, end=stock & ~1)
            assert word(flag) == int(j >= 2 * count)
            assert word(tiles[bank]) == (strip['mask'] if word(flag) else 0x158D)
        mocks.update({data[k] + delta: 0 for k in ('select', 'labels', 'profile')})
        mocks.update(
            {
                a: 0
                for a in (init - 1, 0x1045F7C8, 0x1045D54C, 0x10460B34, 0x103E4886, 0x103DFF2E, 0x104C1002, 0x103E00DC)
            }
        )
        mocks[0x10465984] = 2
        display = 0xC237C7B4
        u.mem_write(display + 0x44, b'\x06')
        u.mem_write(display + 0x3FD, bytes([bank]))
        for profile in range(3):
            mocks[data['profile'] + delta] = profile
            assert call(data['choice'] + delta) == 2 + profile
        mocks[0x10465984] = 1
        assert call(data['choice'] + delta) == 0
        size = 9 - bank
        put(flag, 0)
        u.reg_write(R + 2, size)
        call(strip['confirm'] + delta, end=commit - 1)
        assert word(flag) == 1 and word(tiles[bank]) == strip['mask']
        u.mem_write(flags, bytes(24))
        assert call(restore) == 1 and word(flag) == 1
        call(strip['reset'] + delta, 602, (0x1042B31A, 0x1042B2E4)[bank])
        assert word(flag) == 0 and u.reg_read(R + 4) == 6 and u.reg_read(R + 5) == 2
        assert word(tiles[bank]) == 0x158D
        assert call(restore) == 1 and not word(flag)
        assert len(strip['grids']) == (12, 2)[bank]
        for grid in strip['grids']:
            e = next(e for e in patch.edits if e.address == grid + 8 * (size + 1))
            assert len(e.expected) == 8 and not any(e.expected)
        put(flag, 0)
        assert call(data['choice'] + delta) == 0
        print('AF area and i grid', bank, 'OK')


if __name__ == '__main__':
    verify()
