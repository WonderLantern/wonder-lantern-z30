"""The live-view icon of the active colour engine: Unicorn runs of its draw callback."""
import struct
import unittest

from z30_extensions.assembly import assemble
from z30_extensions.features.card import ready_banner as osd
from z30_extensions.features.photo import color_badge as badge
from z30_extensions.features.portrait.layout import locate
from z30_extensions.features.research import precapture_osd

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, \
        UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

CODE, STOP = 0x10F10000, 0x10F20000
PLUT_GET, NP3_GET = 0x10F00000, 0x10F00100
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
        u.mem_write(CODE, assemble(badge.draw_asm(STATE, TEMPLATES, PLUT_GET, NP3_GET), CODE, badge.DRAW_BYTES))
        for address in TEMPLATES:
            u.mem_write(address, struct.pack('<I', address))
        self.blend, self.returns = 0x2001, {PLUT_GET: LUT_STATE, NP3_GET: NP3_STATE}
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
            r0 = self.blend
        elif address == osd.VG_SETI:
            self.blend = r1
        elif address == osd.IMAGE:
            self.log.append(TEMPLATES.index(struct.unpack('<I', u.mem_read(r0, 4))[0]) + 1)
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
        self.u.mem_write(LUT_STATE, struct.pack('<I', lut))
        self.u.mem_write(NP3_STATE, struct.pack('<I', cloud))
        self.u.reg_write(UC_ARM_REG_SP, STACK)
        self.u.reg_write(UC_ARM_REG_LR, STOP | 1)
        self.u.emu_start(CODE | 1, STOP, count=5000)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(self.blend, 0x2001)
        return self.log

    def test_icon_follows_the_active_engine(self):
        self.assertEqual(self.draw(), [])
        self.assertEqual(self.draw(lut=3), [badge.LUT])
        self.assertEqual(self.draw(lut=5), [badge.LUT])          # painted again after every stock image
        self.assertEqual(self.draw(cloud=16), ['erase', badge.CLOUD])
        self.assertEqual(self.draw(), ['erase'])
        self.assertEqual(self.draw(), [])

    def test_state_not_allocated_yet(self):
        self.returns = {PLUT_GET: 0, NP3_GET: 0}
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
