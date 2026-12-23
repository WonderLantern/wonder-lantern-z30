# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One LUT a photo, which load failures mark a LUT as bad, and the "LUT not applied" dialog.

The real hook on Unicorn; the card load, the page checks and the pixel pass are stubs that log
the slot asked for and can change the selected slot during the load, as the Fn dial does."""
import struct
import unittest
from pathlib import Path

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import photo_lut as pl, photo_lut_popup as art, photo_lut_ui as ui

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
GET_MENU = 0x10501C00
CODE, GET, DONE = 0x12000000, 0x12008000, 0x12009000
STATE, LOADS, PASSES, RESULT, DIAL, MIPU = (0x20000000, 0x20003000, 0x20003100, 0x20003200, 0x20003204, 0x20003300)
ARGS, DESC, CTX, OTHER_CTX, INFO = 0x20004000, 0x20004100, 0x20005000, 0x20006000, 0x20007000
NOTICE = 0x20008000
STACK = 0x21000000
KEEP = 0xFF                 # DIAL: leave the selected slot alone during the load
PREVIEWS = (pl.SITE_PREV_C, pl.SITE_PREV_B, pl.SITE_PREV_A)

STUBS = (
    'plut_release_pool:bx lr;plut_check_pages:movs r0,#1;bx lr;plut_cache_range:bx lr;'
    # loads: [count, slots...]; passes: the count of pixel passes
    f'plut_ensure_loaded:{c("r2", LOADS)}ldr r3,[r2];adds r3,#1;str r3,[r2];str r1,[r2,r3,lsl #2];'
    f'{c("r2", DIAL)}ldr r3,[r2];cmp r3,#{KEEP};it ne;strne r3,[r0];movs r3,#{KEEP};str r3,[r2];'
    f'{c("r2", RESULT)}ldr r0,[r2];bx lr;'
    f'plut_split:{c("r2", PASSES)}ldr r3,[r2];adds r3,#1;str r3,[r2];movs r0,#0;bx lr;')


@unittest.skipUnless(Uc, 'needs unicorn')
class ShotLutTest(unittest.TestCase):
    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, STATE, STACK - 0x10000):
            u.mem_map(base, 0x10000)
        u.mem_map(pl.MS_CLOCK & ~0xFFF, 0x1000)
        u.mem_write(CODE, assemble(pl._hook_asm(GET, 0, MIPU, track_failure=True, notice=NOTICE) + STUBS, CODE, 0x2000))
        u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
        self.put(ARGS, DESC)
        u.mem_write(DESC, struct.pack('<BxHH4xHH6xII', 1, 640, 640, 640, 424, 0x30000000, 0x32000000))
        for ctx in (CTX, OTHER_CTX):
            self.put(ctx + pl.INFO_FIELD, INFO)
        self.kind(pl.KIND_JPEG)
        self.put(RESULT, pl.R_OK)
        self.put(DIAL, KEEP)
        self.put(STATE + pl.ST_SLOT, 1)
        self.clock(0xFFFFFF00)       # the ms clock wraps during the first test photo

    def put(self, address, value):
        self.u.mem_write(address, struct.pack('<I', value))

    def word(self, address):
        return struct.unpack('<I', self.u.mem_read(address, 4))[0]

    def clock(self, ms):
        self.put(pl.MS_CLOCK, ms & 0xFFFFFFFF)

    def kind(self, kind):
        self.u.mem_write(INFO + pl.KIND_OFFSET, bytes([kind]))

    def encode(self, *sites, ctx=CTX):
        """Run the hook at each site; the slots loaded for the images that got a LUT pass."""
        got = []
        for site in sites:
            self.put(LOADS, 0)
            passes = self.word(PASSES)
            self.u.mem_write(STACK - 0x400, b'\xA5' * 0x400)
            for reg, value in ((UC_ARM_REG_R0, ARGS), (UC_ARM_REG_R1, ctx), (UC_ARM_REG_R2, site),
                               (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, DONE | 1)):
                self.u.reg_write(reg, value)
            self.u.emu_start(CODE | 1, DONE, count=20000)
            self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), STACK)
            self.assertEqual(self.word(STATE + pl.ST_BUSY), 0)
            loads, done = self.word(LOADS), self.word(PASSES) - passes
            self.assertLessEqual(done, loads)
            got.append(self.word(LOADS + 4) if done else None)
        return got

    def test_plain_photo(self):
        self.assertEqual(self.encode(pl.SITE_MAIN, *PREVIEWS), [1] * 4)
        self.assertEqual(self.word(STATE + ui.FAILED_SLOT), 0)

    def test_slot_changed_during_the_load(self):
        """The photo keeps its LUT, main image and previews alike; the next one takes the new choice."""
        for new in (2, 0):
            with self.subTest(new=new):
                self.setUp()
                self.put(DIAL, new)
                self.assertEqual(self.encode(pl.SITE_MAIN), [1])
                self.assertEqual(self.word(STATE + pl.ST_CODE), pl.R_OK)
                self.assertEqual(self.word(STATE + pl.ST_T_LOAD), 0)      # both stamps were taken
                self.clock(0x300)
                self.assertEqual(self.encode(*PREVIEWS), [1] * 3)
                self.assertEqual(self.word(STATE + pl.ST_SLOT), new)
                self.assertEqual(self.word(STATE + ui.FAILED_SLOT), 0)
                self.clock(0x500)
                self.assertEqual(self.encode(pl.SITE_MAIN, *PREVIEWS), [new or None] * 4)

    def test_lut_switched_on_after_the_main_image(self):
        self.put(STATE + pl.ST_SLOT, 0)
        self.assertEqual(self.encode(pl.SITE_MAIN), [None])
        self.put(STATE + pl.ST_SLOT, 3)
        self.assertEqual(self.encode(*PREVIEWS), [None] * 3)
        self.assertEqual(self.encode(pl.SITE_MAIN, *PREVIEWS), [3] * 4)

    def test_record_is_for_this_photo_only(self):
        self.encode(pl.SITE_MAIN)
        self.put(STATE + pl.ST_SLOT, 4)
        self.assertEqual(self.encode(pl.SITE_PREV_A, ctx=OTHER_CTX), [4])          # another photo
        self.assertEqual(self.encode(pl.SITE_PREV_A), [1])
        self.clock(0xFFFFFF00 + pl.SHOT_WINDOW_MS)
        self.assertEqual(self.encode(pl.SITE_PREV_A), [1])
        self.clock(0xFFFFFF00 + pl.SHOT_WINDOW_MS + 1)                             # an old record
        self.assertEqual(self.encode(pl.SITE_PREV_A), [4])

    def test_raw_photo_without_a_main_image(self):
        self.kind(pl.KIND_RAW)
        self.put(STATE + pl.ST_SLOT, 6)
        self.assertEqual(self.encode(pl.SITE_SECOND, pl.SITE_PREV_C, pl.SITE_PREV_B), [6] * 3)

    def direct_isp(self, on):
        self.put(MIPU, pl.MIPU_MAGIC)
        self.put(MIPU + 4, pl.MIPU_FLAG_DIRECT_ISP if on else 0)

    def test_direct_isp_flag_belongs_to_the_selected_slot(self):
        self.direct_isp(False)
        self.assertEqual(self.encode(pl.SITE_MAIN), [1])
        self.put(STATE + pl.ST_SLOT, 5)
        self.direct_isp(True)                       # slot 5 needs no pixel pass; this photo's slot 1 does
        self.assertEqual(self.encode(*PREVIEWS), [1] * 3)
        self.assertEqual(self.encode(pl.SITE_MAIN), [None])
        self.put(STATE + pl.ST_SLOT, 1)             # and the other way round
        self.direct_isp(False)
        self.assertEqual(self.encode(*PREVIEWS), [None] * 3)

    def test_only_a_bad_file_marks_the_slot(self):
        bad = {pl.R_FS_OPEN, pl.R_FS_SIZE, pl.R_FS_READ}
        for code in (pl.R_POOL_NO_AVAIL, pl.R_FS_OPEN, pl.R_FS_SIZE, pl.R_FS_READ,
                     pl.R_POOL_ALLOC_NULL, pl.R_POOL_RANGE, pl.R_POOL_PAGE):
            with self.subTest(code=code):
                self.setUp()
                self.put(RESULT, code)
                self.assertEqual(self.encode(pl.SITE_MAIN), [None])
                self.assertEqual(self.word(STATE + pl.ST_CODE), code)
                self.assertEqual(self.word(STATE + ui.FAILED_SLOT), 1 if code in bad else 0)
                self.put(RESULT, pl.R_OK)
                self.assertEqual(self.encode(pl.SITE_MAIN), [1])
                self.assertEqual(self.word(STATE + ui.FAILED_SLOT), 0)

    def test_failed_main_image_asks_for_the_notice_and_leaves_the_previews(self):
        self.encode(pl.SITE_MAIN)
        self.assertEqual(self.word(NOTICE + pl.P_NOTICE), 0)
        for code in (pl.R_POOL_NO_AVAIL, pl.R_FS_READ):
            with self.subTest(code=code):
                self.setUp()
                self.put(STATE + pl.ST_WRAPPER, 0x1234)     # a table is held: the previews keep it
                self.put(RESULT, code)
                self.assertEqual(self.encode(pl.SITE_MAIN), [None])
                self.assertEqual(self.word(NOTICE + pl.P_NOTICE), 1)
                self.assertEqual(self.word(NOTICE + pl.P_NOTICE_MS), 0xFFFFFF00)
                self.put(RESULT, pl.R_OK)                   # room again, but this photo has no LUT
                self.assertEqual(self.encode(*PREVIEWS), [None] * 3)
                self.assertEqual(self.word(LOADS), 0)
                self.assertEqual(self.encode(pl.SITE_MAIN, *PREVIEWS), [1] * 4)   # the next one does
        self.put(NOTICE + pl.P_NOTICE, 2)                   # one is on screen: left to run out
        self.put(RESULT, pl.R_POOL_NO_AVAIL)
        self.encode(pl.SITE_MAIN)
        self.assertEqual(self.word(NOTICE + pl.P_NOTICE), 2)

    def test_failure_is_not_blamed_on_a_later_choice(self):
        self.put(RESULT, pl.R_FS_READ)
        self.put(DIAL, 2)
        self.assertEqual(self.encode(pl.SITE_MAIN), [None])
        self.assertEqual(self.word(STATE + ui.FAILED_SLOT), 0)


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class NoticeDialogTest(unittest.TestCase):
    """The dialog code and its tick with both sprites, on a flat overlay."""
    CODE, DATA, VRAM, ALPHA, RET = 0x10500000, 0x10510000, 0xCE000000, 0xCE100000, 0x80001000

    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.platform.z30_120 import StockImage
        image = StockImage(extract_eg(SOURCE.read_bytes()))
        work, cls.palette = art.sprite_and_palette(image)
        cls.sprites = (work, art.notice_sprite(image))
        cls.checks = [art.check_table(s, cls.palette) for s in cls.sprites]

    def setUp(self):
        self.orientation(0)

    def orientation(self, value):
        """0 landscape, 1 / 2 the two upright ways (through the portrait UI's switch)."""
        menu, turn = self.DATA + 0xF000, pl.PORTRAIT_ORIENTATION
        self.popup, banks = self.DATA + 0xF100, self.DATA + 0xF200
        check, palette = self.DATA + 0x8800, self.DATA + 0xF300
        source = pl._popup_asm(self.DATA, palette, banks, self.popup, get=GET_MENU, portrait_offset=0,
                               check=check, notice=True)
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in ((self.CODE, 0x2000), (self.DATA, 0x10000), (self.VRAM, 0x200000), (0x20146000, 0x1000),
                           (pl.MS_CLOCK & ~0xFFF, 0x1000), (pl.VG_UI_PHASE & ~0xFFF, 0x1000),
                           (0x10204000, 0x1000), (turn & ~0xFFF, 0x1000), (0x80000000, 0x4000)):
            u.mem_map(base, size)
        u.mem_write(self.CODE, assemble(source, self.CODE, 0x1800))
        u.mem_write(GET_MENU, assemble(f'{c("r0", menu)}bx lr;', GET_MENU, 64))
        u.mem_write(turn, assemble(f'movs r0,#{value};bx lr;', turn, 64))
        u.mem_write(menu, struct.pack('<I', 1))
        u.mem_write(self.DATA, b''.join(self.sprites))
        u.mem_write(check, b''.join(self.checks))
        u.mem_write(palette, self.palette)
        for cache in (pl.CACHE_CLEAN, pl.CACHE_CLEAN_INVALIDATE):
            u.mem_write(cache, bytes.fromhex('7047'))
        for reg, value in ((pl.LCD_OVERLAY_EN, 1), (pl.LCD_COLOR_STRIDE, 0x5A0), (pl.LCD_ALPHA_STRIDE, 0x2D0),
                           (pl.LCD_COLOR_ADDR, self.VRAM), (pl.LCD_ALPHA_ADDR, self.ALPHA), (pl.VG_UI_PHASE, 1)):
            u.mem_write(reg, struct.pack('<I', value))
        head = source[:source.index("plut_popup_tick:")] + 'plut_popup_tick:nop;'
        self.tick_at = self.CODE + len(assemble(head, self.CODE, 0x1800)) - 2

    def run_at(self, entry, ms, mode=0):
        self.u.mem_write(pl.MS_CLOCK, struct.pack('<I', ms))
        self.u.reg_write(UC_ARM_REG_R0, mode)
        self.u.reg_write(UC_ARM_REG_SP, 0x80003F00)
        self.u.reg_write(UC_ARM_REG_LR, self.RET | 1)
        self.u.emu_start(entry | 1, self.RET)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), 0x80003F00)

    def draw(self, mode, ms):
        self.run_at(self.CODE, ms, mode)

    def tick(self, ms):
        self.run_at(self.tick_at, ms)

    def ask(self, ms):
        self.u.mem_write(self.popup + pl.P_NOTICE, struct.pack('<2I', 1, ms))

    def notice(self):
        return struct.unpack('<I', self.u.mem_read(self.popup + pl.P_NOTICE, 4))[0]

    def screen(self):
        """'' nothing, 'work' / 'notice' = exactly that sprite, by the alpha of the landscape box."""
        alpha = bytes(self.u.mem_read(self.ALPHA, 720 * 480))
        if not any(alpha):
            return ''
        table = [struct.unpack_from('<I', self.palette, 4 * k)[0] >> 24 for k in range(16)]
        for name, sprite in zip(('work', 'notice'), self.sprites):
            if all(alpha[(pl.POP_Y + y) * 720 + pl.POP_X + x] == table[art._index(sprite, x, y)]
                   for y in range(1, pl.POP_H - 1) for x in range(pl.POP_W)):
                return name
        return 'mixed'

    def test_after_the_work_dialog_then_gone(self):
        self.ask(1000)
        self.draw(pl.POP_PAINT, 1010)                 # grain or soft focus still work on the photo
        self.draw(pl.POP_KEEP, 1100)
        self.tick(1150)
        self.assertEqual((self.screen(), self.notice()), ('work', 1))
        self.draw(pl.POP_DONE, 1200)
        self.tick(1200 + pl.POPUP_HOLD_MS)
        self.assertEqual((self.screen(), self.notice()), ('', 1))
        self.tick(1800)
        self.assertEqual((self.screen(), self.notice()), ('notice', 2))
        self.u.mem_write(self.ALPHA, bytes(720 * 480))        # the camera's UI redrew the overlay
        self.tick(1900)
        self.assertEqual(self.screen(), 'notice')
        self.tick(1800 + pl.NOTICE_MS - 1)
        self.assertEqual(self.screen(), 'notice')
        self.tick(1800 + pl.NOTICE_MS)
        self.assertEqual((self.screen(), self.notice()), ('', 0))
        self.tick(9000)
        self.assertEqual(self.screen(), '')

    def test_new_work_takes_the_box(self):
        self.ask(1000)
        self.tick(1000)
        self.assertEqual(self.screen(), 'notice')
        self.draw(pl.POP_PAINT, 1500)
        self.assertEqual((self.screen(), self.notice()), ('work', 0))
        self.tick(1000 + pl.NOTICE_MS)                # not cut short by the notice's time
        self.assertEqual(self.screen(), 'work')

    def test_waits_for_the_live_view_but_not_for_long(self):
        self.ask(1000)
        self.u.mem_write(pl.VG_UI_PHASE, bytes([0]))
        self.tick(1100)
        self.assertEqual((self.screen(), self.notice()), ('', 1))
        self.u.mem_write(pl.VG_UI_PHASE, bytes([1]))
        self.u.mem_write(pl.LCD_OVERLAY_EN, bytes(4))         # overlay off: tried again
        self.tick(1200)
        self.assertEqual((self.screen(), self.notice()), ('', 1))
        self.u.mem_write(pl.LCD_OVERLAY_EN, bytes([1]))
        self.tick(1300)
        self.assertEqual(self.screen(), 'notice')
        self.orientation(0)
        self.ask(1000)
        self.tick(1000 + pl.NOTICE_WAIT_MS + 1)
        self.assertEqual((self.screen(), self.notice()), ('', 0))

    def test_upright(self):
        table = [struct.unpack_from('<I', self.palette, 4 * k)[0] >> 24 for k in range(16)]
        for turn in (1, 2):
            with self.subTest(turn=turn):
                self.orientation(turn)
                self.ask(1000)
                self.tick(1000)
                alpha = bytes(self.u.mem_read(self.ALPHA, 720 * 480))
                at = (lambda x, y: (pl.POP_W - 1 - y, x)) if turn == 2 else (lambda x, y: (y, pl.POP_H - 1 - x))
                for y in range(1, pl.POP_P_H - 1):
                    for x in range(pl.POP_P_W):
                        self.assertEqual(alpha[(pl.POP_P_Y + y) * 720 + pl.POP_P_X + x],
                                         table[art._index(self.sprites[1], *at(x, y))], (x, y))
                self.tick(1000 + pl.NOTICE_MS)
                self.assertFalse(any(self.u.mem_read(self.ALPHA, 720 * 480)))


if __name__ == '__main__':
    unittest.main()
