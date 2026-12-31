# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn verification of Custom DISP runtime hooks, masks, level_get, and menu UI."""
import struct
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.liveview.custom_disp_ui import (
    DEFAULT_ENABLED, DEFAULT_PAGES, DISP_OFFSET, HIST_MASKS, HIST_MASK_COUNT, REPAINT,
    SNAPSHOT, STOCK_HIST_MASK,
)
from z30_extensions.features.liveview.full_info_windows import WINDOWS
from z30_extensions.features.menu.layout import MAGIC, STATE_ANCHOR
from z30_extensions.platform.z30_120 import BASE

STOCK_BIN = Path('Z_30_0120.bin')
RETURN_SENTINEL = 0x10000010


def _build_full():
    eg = extract_eg(STOCK_BIN.read_bytes())
    return build(eg, 'full')


def _make_uc(image, report):
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    rom_size = ((len(image) + 0xFFFF) & ~0xFFFF)
    uc.mem_map(BASE, rom_size)
    uc.mem_write(BASE, image)

    # Map scatter RAM covering STATE_ANCHOR (0xC1832D24), HIST_MASKS (0xC1826718),
    # SNAPSHOT (0xC2016A68), plus a state block and stack.
    uc.mem_map(0xC1800000, 0x00100000)
    uc.mem_map(0xC2000000, 0x00100000)
    uc.mem_map(0xC3000000, 0x00100000)  # state block + stack

    state_base = 0xC3010000
    stack_top = 0xC30F0000

    # Anchor the menu state block so menu_framework.get() returns state_base.
    uc.mem_write(STATE_ANCHOR + 16, struct.pack('<I', state_base))
    uc.mem_write(state_base + 56, struct.pack('<I', MAGIC))

    # Initialize Custom DISP state to defaults.
    cdisp_ctrl = report['features']['custom_disp_control']
    cdisp_state = state_base + cdisp_ctrl['state_offset']
    uc.mem_write(cdisp_state, struct.pack('<2I', DEFAULT_ENABLED, DEFAULT_PAGES))
    uc.mem_write(HIST_MASKS, struct.pack(f'<{HIST_MASK_COUNT}I', *([STOCK_HIST_MASK] * HIST_MASK_COUNT)))
    return uc, state_base, cdisp_state, stack_top


def _call(uc, addr, stack_top, r0=0, r1=0, r2=0, cpsr=None):
    uc.reg_write(UC_ARM_REG_SP, stack_top)
    uc.reg_write(UC_ARM_REG_LR, RETURN_SENTINEL | 1)
    uc.reg_write(UC_ARM_REG_R0, r0)
    uc.reg_write(UC_ARM_REG_R1, r1)
    uc.reg_write(UC_ARM_REG_R2, r2)
    if cpsr is not None:
        uc.reg_write(UC_ARM_REG_CPSR, cpsr)
    uc.emu_start(addr | 1, RETURN_SENTINEL, timeout=2_000_000)
    return (uc.reg_read(UC_ARM_REG_R0),
            uc.reg_read(UC_ARM_REG_R1),
            uc.reg_read(UC_ARM_REG_CPSR))


def test_custom_disp_runtime_mapping_and_level_get():
    image, report = _build_full()
    assert 'custom_disp' in report['features']
    assert 'custom_disp_control' in report['features']
    assert 'liveview_dual' not in report['features']
    assert report['features']['custom_disp']['disp_hook_count'] == len(WINDOWS)

    uc, _, cdisp_state, stack_top = _make_uc(image, report)
    helpers = report['features']['custom_disp']['helpers']
    fns = report['features']['custom_disp_control']['functions']
    map_info = int(helpers['map_info'], 16)
    map_level = int(helpers['map_level'], 16)
    map_class = int(helpers['map_class'], 16)
    hist_for_disp = int(fns['cdisp_hist_for_disp'], 16)
    level_get = int(fns['cdisp_level_get'], 16)
    cdisp_apply = int(fns['cdisp_apply'], 16)

    # Stock update dispatch already pushed r4 and lr. A pending redraw must
    # survive busy/menu ticks, run once on the GUI task, and preserve dispatch.
    from z30_extensions.features.photo.photo_lut import AF_WORKING
    from z30_extensions.features.portrait.layout import DRAW_BUSY, FULL_PAGE_REDRAW, PHOTO_BACKEND, UI_SERVICE_PHASE

    uc.mem_map(AF_WORKING & ~4095, 4096)
    uc.mem_write(FULL_PAGE_REDRAW, b'\x70\x47')
    uc.mem_write(0x10310C20, b'\x70\x47')
    hits = []
    uc.hook_add(UC_HOOK_CODE, lambda u, *_: hits.append(u.reg_read(UC_ARM_REG_R0)),
                begin=FULL_PAGE_REDRAW, end=FULL_PAGE_REDRAW)
    uc.mem_write(UI_SERVICE_PHASE, b'\x02')
    uc.mem_write(PHOTO_BACKEND, struct.pack('<I', 1))
    uc.mem_write(cdisp_state + REPAINT, struct.pack('<I', 1))
    table = stack_top - 128
    uc.mem_write(table, struct.pack('<II', 123, 456))
    for view, busy, af, count in ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1), (0, 0, 0, 1)):
        uc.mem_write(DRAW_BUSY, struct.pack('<I', busy))
        uc.mem_write(AF_WORKING, struct.pack('<I', af))
        uc.mem_write(stack_top - 8, struct.pack('<II', 0, RETURN_SENTINEL | 1))
        result, _, _ = _call(uc, 0x10310C18, stack_top - 8, table, view)
        assert result == (123, 456)[view] and uc.reg_read(UC_ARM_REG_SP) == stack_top
        assert hits == [0] * count

    # 1. Apply defaults (enabled=1, pages=0x0E060008 -> DISP 2 & 3 have histogram -> 0xCCC).
    _call(uc, cdisp_apply, stack_top)
    masks = struct.unpack(f'<{HIST_MASK_COUNT}I', uc.mem_read(HIST_MASKS, 4 * HIST_MASK_COUNT))
    assert masks == (0xCCC,) * HIST_MASK_COUNT

    # 2. Verify defaults per DISP page 0..4:
    #    DISP 0 = 0x08 (Detail, no hist, no level)
    #    DISP 1 = 0x00 (Simple, no hist, no level)
    #    DISP 2 = 0x06 (Simple, hist, Type A)
    #    DISP 3 = 0x0E (Detail, hist, Type A)
    #    DISP 4 = stock Monitor Off (untouched)
    expected_info = {0: 0, 1: 1, 2: 1, 3: 0, 4: 4}
    expected_level = {0: 0, 1: 0, 2: 3, 3: 3, 4: 4}
    expected_hist = {0: 0, 1: 0, 2: 1, 3: 1, 4: 0}
    expected_type_a = {0: 0, 1: 0, 2: 5, 3: 5, 4: 0}

    # Test APSR flag preservation (Z=1, N=1 -> 0xC0000000 in NZCV).
    base_cpsr = (uc.reg_read(UC_ARM_REG_CPSR) & 0x0FFFFFFF) | 0xC0000000

    for d in range(5):
        uc.mem_write(SNAPSHOT + DISP_OFFSET, bytes([d]))

        r0, _, cpsr = _call(uc, map_info, stack_top, r0=d, cpsr=base_cpsr)
        assert r0 == expected_info[d], f'map_info({d})'
        assert (cpsr & 0xF0000000) == 0xC0000000, 'map_info clobbered APSR'

        r0, _, cpsr = _call(uc, map_level, stack_top, r0=d, cpsr=base_cpsr)
        assert r0 == expected_level[d], f'map_level({d})'
        assert (cpsr & 0xF0000000) == 0xC0000000, 'map_level clobbered APSR'

        r0, _, _ = _call(uc, hist_for_disp, stack_top, r0=d)
        assert r0 == expected_hist[d], f'hist_for_disp({d})'

        ptr, _, _ = _call(uc, level_get, stack_top)
        assert ptr != 0
        val = struct.unpack('<I', uc.mem_read(ptr, 4))[0]
        assert val == expected_type_a[d], f'level_get on DISP {d}'

        # Classifier group 31 (Histogram) with nonzero mask 0xCCC:
        r0, r1, cpsr = _call(uc, map_class, stack_top, r0=d, r1=31, r2=0xCCC, cpsr=base_cpsr)
        assert r0 == expected_info[d]
        assert (cpsr & 0xF0000000) == 0xC0000000, 'map_class clobbered APSR'
        if d <= 3:
            if expected_hist[d]:
                assert (r1 & 0x333) == 0x333
            else:
                assert (r1 & 0xFFF) == 0
        else:
            assert r1 == 0xCCC

        # Classifier group 31 when Portrait UI zeroed mask (r2=0) must stay 0!
        r0, r1, _ = _call(uc, map_class, stack_top, r0=d, r1=31, r2=0)
        assert r1 == 0

    # 3. Custom pages: DISP 0 = Stock level + Hist (0x05), DISP 1 = Type A (0x02),
    #    DISP 2 = Detail + Stock (0x09), DISP 3 = Simple (0x00).
    custom_pages = 0x00090205
    uc.mem_write(cdisp_state + 4, struct.pack('<I', custom_pages))
    _call(uc, cdisp_apply, stack_top)
    masks = struct.unpack(f'<{HIST_MASK_COUNT}I', uc.mem_read(HIST_MASKS, 4 * HIST_MASK_COUNT))
    assert masks == (0x111,) * HIST_MASK_COUNT  # only DISP 0 has histogram

    # DISP 0: Stock level -> map_level=3, level_get=0 (Stock, not Type A!), hist=1, info=1 (Simple)
    uc.mem_write(SNAPSHOT + DISP_OFFSET, bytes([0]))
    assert _call(uc, map_level, stack_top, r0=0)[0] == 3
    assert _call(uc, map_info, stack_top, r0=0)[0] == 1
    assert _call(uc, hist_for_disp, stack_top, r0=0)[0] == 1
    ptr = _call(uc, level_get, stack_top)[0]
    assert struct.unpack('<I', uc.mem_read(ptr, 4))[0] == 0

    # DISP 1: Type A level -> map_level=3, level_get=1 (Type A), hist=0
    uc.mem_write(SNAPSHOT + DISP_OFFSET, bytes([1]))
    assert _call(uc, map_level, stack_top, r0=1)[0] == 3
    assert _call(uc, hist_for_disp, stack_top, r0=1)[0] == 0
    ptr = _call(uc, level_get, stack_top)[0]
    assert struct.unpack('<I', uc.mem_read(ptr, 4))[0] == 1

    # 4. Master switch OFF (enabled=0) -> 100% stock Z30 pass-through.
    uc.mem_write(cdisp_state, struct.pack('<I', 0))
    _call(uc, cdisp_apply, stack_top)
    masks = struct.unpack(f'<{HIST_MASK_COUNT}I', uc.mem_read(HIST_MASKS, 4 * HIST_MASK_COUNT))
    assert masks == (STOCK_HIST_MASK,) * HIST_MASK_COUNT

    for d in range(5):
        uc.mem_write(SNAPSHOT + DISP_OFFSET, bytes([d]))
        assert _call(uc, map_info, stack_top, r0=d)[0] == d
        assert _call(uc, map_level, stack_top, r0=d)[0] == d
        assert _call(uc, hist_for_disp, stack_top, r0=d)[0] == (1 if d == 2 else 0)
        ptr = _call(uc, level_get, stack_top)[0]
        assert struct.unpack('<I', uc.mem_read(ptr, 4))[0] == 0


@unittest.skipUnless(STOCK_BIN.exists(), 'needs Z_30_0120.bin')
class CustomDispTests(unittest.TestCase):
    def test_custom_disp_runtime_mapping_and_level_get(self):
        test_custom_disp_runtime_mapping_and_level_get()


if __name__ == '__main__':
    unittest.main()
