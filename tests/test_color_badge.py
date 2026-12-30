# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The live-view icon of the active colour engine: Unicorn runs of its draw callback."""
import struct
import unittest
from pathlib import Path

from z30_extensions.assembly import assemble
from z30_extensions.features.card import icon_clip, ready_banner as osd
from z30_extensions.features.photo import color_badge as badge
from z30_extensions.features.portrait.layout import locate
from z30_extensions.features.research import precapture_osd

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, \
        UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
CODE, CLIP, STOP = 0x10F10000, 0x10F18000, 0x10F20000
PLUT_GET, NP3_GET, PORTRAIT_GET, PORTRAIT = 0x10F00000, 0x10F00100, 0x10F00200, 0x20008000
LUT_STATE, NP3_STATE, STATE, STACK = 0x20001000, 0x20002000, 0x20003000, 0x20010000
TEMPLATES = (0x20004000, 0x20005000)
RECT = (badge.X, 480 - badge.Y - badge.H, badge.W, badge.H, 0, 0, 0)


class PixelTests(unittest.TestCase):
    def test_icons_differ_and_repaint_the_same(self):
        icons = [badge.pixels(cloud) for cloud in (False, True)]
        self.assertNotEqual(*icons)
        for icon in icons:
            self.assertEqual(len(icon), badge.W * badge.H * 4)
            self.assertEqual(set(icon[3::4]), {0, 255})

    def test_outline_keeps_every_transparent_edge_pixel_out(self):
        from z30_extensions.features.research import live_photo_osd
        for rgba, m in ((badge.pixels(False), badge), (badge.pixels(True), badge),
                        (live_photo_osd.pixels(), precapture_osd), (precapture_osd.pixels(False), precapture_osd),
                        (precapture_osd.pixels(True), precapture_osd)):
            rects = icon_clip.outline(rgba, m.W, m.H, m.X, m.Y)
            self.assertLessEqual(len(rects), icon_clip.MAX_RECTS)
            inside = {(i, 479 - j) for x, y, w, h in rects for j in range(y, y + h) for i in range(x, x + w)}
            opaque = {(m.X + i % m.W, m.Y + i // m.W) for i, a in enumerate(rgba[3::4]) if a}
            self.assertEqual(inside, opaque)

    def test_turned_outline_is_the_turned_icon(self):
        """Boxes as portrait_image writes them; portrait_point maps the panel to the upright screen."""
        rgba, (x, y, w, h) = badge.pixels(True), (badge.X, badge.Y, badge.W, badge.H)
        _, px, py, _, _ = locate(x, y, w, h)
        opaque = {(px + i % w, py + i // w) for i, a in enumerate(rgba[3::4]) if a}
        for grip in (1, 2):
            rects = icon_clip.turned(icon_clip.outline(rgba, w, h, x, y), x, y, w, h, grip)
            panel = {(i, 479 - j) for a, b, c, d in rects for j in range(b, b + d) for i in range(a, a + c)}
            self.assertEqual({(479 - Y, X) if grip == 2 else (Y, 719 - X) for X, Y in panel}, opaque)

    def test_side_row_is_aligned_and_clear_of_stock_elements(self):
        """Stock boxes near the left edge, read on the camera (build/research/portrait-*.jsonl)."""
        stock = ((2, 42, 82, 36), (90, 42, 36, 36), (90, 46, 56, 30), (68, 48, 2, 44), (2, 86, 54, 36),
                 (2, 128, 80, 48), (6, 134, 80, 48), (2, 188, 36, 36), (40, 194, 67, 24), (2, 273, 46, 30),
                 (2, 312, 36, 36), (2, 354, 72, 36), (93, 358, 80, 48), (2, 396, 60, 32))
        icons = [(m.X, m.Y, m.W, m.H) for m in (badge, precapture_osd)]
        for place in (lambda *box: box, lambda *box: locate(*box)[1:]):
            first, second = (place(*box) for box in icons)
            self.assertEqual(first[1::2], second[1::2])            # one row, equal height
            self.assertEqual(first[0] + first[2], second[0])       # side by side
            for x, y, w, h in (first, second):
                for box in stock:
                    sx, sy, sw, sh = place(*box)
                    self.assertFalse(x < sx + sw and sx < x + w and y < sy + sh and sy < y + h, box)

    def test_portrait_position_is_on_screen(self):
        status, x, y, w, h = locate(badge.X, badge.Y, badge.W, badge.H)
        self.assertEqual(status, 1)
        self.assertTrue(0 <= x and x + w <= 480 and 0 <= y and y + h <= 720)


@unittest.skipUnless(Uc, 'needs unicorn')
class DrawTests(unittest.TestCase):
    def setUp(self):
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in ((0x10000000, 0x1000000), (0x20000000, 0x20000), (0xC0000000, 0x3000000)):
            u.mem_map(base, size)
        u.mem_write(CODE, assemble(badge.draw_asm(STATE, TEMPLATES, PLUT_GET, NP3_GET, CLIP), CODE, badge.DRAW_BYTES))
        u.mem_write(CLIP, assemble(icon_clip.draw_asm(PORTRAIT_GET), CLIP, 384))
        box = badge.X, badge.Y, badge.W, badge.H
        self.outlines, self.mode = [], 0
        for address, cloud in zip(TEMPLATES, (False, True)):
            rects = icon_clip.outline(badge.pixels(cloud), badge.W, badge.H, badge.X, badge.Y)
            self.outlines.append([sum(o, []) for o in (rects, *(icon_clip.turned(rects, *box, g) for g in (1, 2)))])
            u.mem_write(address, struct.pack('<I', address))
            u.mem_write(address + icon_clip.TABLE, icon_clip.table(rects, *box))
        self.scissor, self.rects, self.max_rects = 1, [10, 20, 300, 200], 32
        self.blend, self.returns = 0x2001, {PLUT_GET: LUT_STATE, NP3_GET: NP3_STATE, PORTRAIT_GET: 0}
        u.hook_add(UC_HOOK_CODE, self.hook)
        u.mem_write(osd.TARGET, bytes([osd.OSD_TARGET]))
        u.mem_write(osd.UI_SERVICE_PHASE, b'\1')

    def hook(self, u, address, size, _):
        r0, r1, r2 = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if address in self.returns:
            r0 = self.returns[address]
        elif address == 0x10199BDC:
            u.mem_write(r0, bytes(u.mem_read(r1, r2)))
        elif address == osd.VG_GETI:
            r0 = {osd.VG_BLEND: self.blend, icon_clip.VG_SCISSORING: self.scissor,
                  icon_clip.VG_MAX_SCISSOR_RECTS: self.max_rects}[r0]
        elif address == osd.VG_SETI:
            if r0 == icon_clip.VG_SCISSORING:
                self.scissor = r1
            else:
                self.assertEqual(r0, osd.VG_BLEND)
                self.blend = r1
        elif address in (icon_clip.VG_VECTOR_SIZE, icon_clip.VG_GETIV, icon_clip.VG_SETIV):
            self.assertEqual(r0, icon_clip.VG_SCISSOR_RECTS)
            if address == icon_clip.VG_VECTOR_SIZE:
                r0 = len(self.rects)
            elif address == icon_clip.VG_GETIV:
                u.mem_write(r2, struct.pack(f'<{r1}i', *self.rects[:r1]))
            else:
                self.rects = list(struct.unpack(f'<{r1}i', u.mem_read(r2, 4 * r1)))
        elif address == osd.IMAGE:
            icon = TEMPLATES.index(struct.unpack('<I', u.mem_read(r0, 4))[0])
            if self.max_rects >= 32 and len(self.stock) <= 32:
                self.assertEqual((self.scissor, self.rects), (1, self.outlines[icon][self.mode]))
            else:
                self.assertEqual((self.scissor, self.rects), self.before)
            self.log.append(icon + 1)
        elif address == osd.RECT:
            self.assertEqual(self.blend, osd.VG_BLEND_SRC)
            self.assertEqual(struct.unpack('<7I', u.mem_read(r0, 28)), RECT)
            self.log.append('erase')
        else:
            return
        u.reg_write(UC_ARM_REG_R0, r0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def draw(self, lut=0, cloud=0):
        self.log = []
        self.stock, self.before = self.rects, (self.scissor, self.rects)
        self.u.mem_write(LUT_STATE, struct.pack('<I', lut))
        self.u.mem_write(NP3_STATE, struct.pack('<I', cloud))
        self.u.reg_write(UC_ARM_REG_SP, STACK)
        self.u.reg_write(UC_ARM_REG_LR, STOP | 1)
        self.u.emu_start(CODE | 1, STOP, count=5000)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(self.blend, 0x2001)
        self.assertEqual((self.scissor, self.rects), self.before)       # the stock's scissor is put back
        return self.log

    def test_portrait_uses_the_turned_outline(self):
        self.returns[PORTRAIT_GET] = PORTRAIT
        for switch, bypass, mode, expected in ((1, 0, 0, 0), (1, 0, 1, 1), (1, 0, 2, 2), (0, 0, 2, 0), (1, 1, 1, 0)):
            self.u.mem_write(PORTRAIT, struct.pack('<5I', switch, 0, 0, bypass, mode))
            self.mode = expected
            self.assertIn(badge.CLOUD, self.draw(cloud=1))
            self.assertEqual(self.draw(lut=1), ['erase', badge.LUT])

    @unittest.skipUnless(SOURCE.exists(), 'needs the stock firmware')
    def test_turned_outline_is_where_portrait_ui_draws(self):
        """The real portrait_image moves the descriptor to the outline's bounding box, at the same angle."""
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        from z30_extensions.platform.z30_120 import BASE
        image, report = build(extract_eg(SOURCE.read_bytes()), ['shutter-sound', 'portrait-ui'], menu_tab=True)
        move = int(report['features']['portrait_ui']['functions']['portrait_image'], 16)
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFF)
        u.mem_write(BASE, image)
        u.mem_map(0xC1800000, 0x800000)
        u.mem_map(0x80000000, 0x4000)
        for m in (badge, precapture_osd):
            box = m.X, m.Y, m.W, m.H
            for grip, angle in ((1, 270), (2, 90)):
                u.mem_write(0x80000000, osd.descriptor(0, m.W, m.H, m.X, m.Y))
                for reg, value in ((UC_ARM_REG_R0, 0x80000000), (UC_ARM_REG_R1, grip), (UC_ARM_REG_R2, 0),
                                   (UC_ARM_REG_SP, 0x80003800), (UC_ARM_REG_LR, 0x80001001)):
                    u.reg_write(reg, value)
                u.emu_start(move | 1, 0x80001000, count=5000)
                self.assertEqual(u.reg_read(UC_ARM_REG_PC), 0x80001000)
                x0, y0, x1, y1 = struct.unpack('<4h', u.mem_read(0x80000018, 8))
                self.assertEqual(struct.unpack('<h', u.mem_read(0x80000040, 2))[0], angle)
                self.assertEqual(icon_clip.turned([[m.X, 480 - m.Y - m.H, m.W, m.H]], *box, grip),
                                 [[x0, 480 - y1, x1 - x0, y1 - y0]])

    def test_scissor_states(self):
        for scissor, rects, limit in ((0, [], 32), (0, [0, 0, 720, 480], 32), (1, [1, 2, 3, 4] * 8, 32),
                                      (1, [1, 2, 3, 4] * 9, 32), (1, [1, 2, 3, 4], 4)):
            self.scissor, self.rects, self.max_rects = scissor, rects, limit
            self.assertEqual(self.draw(cloud=1), [badge.CLOUD])

    def test_icon_follows_the_active_engine(self):
        self.assertEqual(self.draw(), [])
        self.assertEqual(self.draw(lut=3), [badge.LUT])
        self.assertEqual(self.draw(lut=5), [badge.LUT])          # painted again after every stock image
        self.assertEqual(self.draw(cloud=16), ['erase', badge.CLOUD])
        self.assertEqual(self.draw(), ['erase'])
        self.assertEqual(self.draw(), [])

    def test_state_not_allocated_yet(self):
        self.returns = {PLUT_GET: 0, NP3_GET: 0, PORTRAIT_GET: 0}
        self.assertEqual(self.draw(lut=1, cloud=1), [])

    def test_other_pages_draw_nothing_and_leave_no_ghost(self):
        for address, value, reset in ((osd.VIEW_KIND, 3, 0), (osd.UI_SERVICE_PHASE, 0, 1),
                                      (osd.UI_SERVICE_PHASE, 3, 2), (osd.OVERLAY_BUSY[0], 1, 0),
                                      (osd.OVERLAY_BUSY[1], 1, 0)):
            self.draw(cloud=1)
            self.u.mem_write(address, bytes([value]))
            self.assertEqual(self.draw(cloud=1), [])
            self.u.mem_write(address, bytes([reset]))
            self.assertEqual(self.draw(), ['erase'])
        self.u.mem_write(osd.TARGET, bytes([osd.OSD_TARGET + 1]))
        self.assertEqual(self.draw(cloud=1), [])


if __name__ == '__main__':
    unittest.main()
