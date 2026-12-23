# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The page checks before a photo LUT (plut_check_pages, pipe_alias), run on unicorn with its MMU on.

Both translate one address per 1 MiB section instead of one per 4 KiB page. The table walks, the
faults and the descriptor reads are unicorn's own, over real first- and second-level tables. Its
PAR has no memory attributes: Machine adds those from the same tables and checks at every
translation that its reading of them agrees with unicorn's. Each result is compared with the
code that translated every page (OLD_CHECK, OLD_LOOP: commit 81f8b3b)."""
import random
import struct
import unittest

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import photo_lut, pipeline as pipe

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, \
        UC_ARM_REG_R4, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A7
except ImportError:  # pragma: no cover
    Uc = None

OLD_CHECK = (
    'plut_check_pages:push {r4-r9,lr};'
    'mov r4,r0;mov r5,r1;mov r6,r2;'
    'mrs r0,cpsr;and r0,r0,#31;cmp r0,#0x13;beq cp_priv;cmp r0,#0x1f;bne cp_bad_mode;'
    'cp_priv:mrc p15,#0,r0,c1,c0,#0;tst r0,#1;beq cp_bad_mode;'
    'mrc p15,#0,r0,c2,c0,#2;tst r0,#0x80000000;bne cp_bad_mode;'
    'bic r7,r4,#0xff0;bic r7,r7,#0x00f;movs r8,#1;mov r9,r7;'
    'cp_loop:cmp r7,r5;bhs cp_done;'
    'mrs r3,cpsr;cpsid i;'
    'mcr p15,#0,r7,c7,c8,#1;isb;mrc p15,#0,r0,c7,c4,#0;'
    'tst r3,#0x80;bne cp_keep_i;cpsie i;cp_keep_i:'
    'cmp r6,#0;beq cp_no_store;cmp r7,r9;bne cp_no_store;str r0,[r6];'
    'cp_no_store:tst r0,#1;bne cp_bad_trans;'
    'tst r0,#2;bne cp_super;'
    'bic r1,r0,#0xff0;bic r1,r1,#0x00f;b cp_pa;'
    'cp_super:and r1,r0,#0xff000000;bic r2,r7,#0xff000000;bic r2,r2,#0x00000ff0;bic r2,r2,#0xf;orr r1,r1,r2;'
    'cp_pa:cmp r1,r7;bne cp_bad_trans;'
    'ubfx r1,r0,#4,#3;cmp r1,#1;beq cp_bad_mem;cmp r1,#3;beq cp_bad_mem;'
    'ubfx r2,r0,#2,#2;orr r1,r1,r2;cmp r1,#0;it ne;movne r8,#2;'
    'tst r0,#2;beq cp_step_4k;'
    'and r7,r7,#0xff000000;add r7,r7,#0x01000000;b cp_loop;'
    'cp_step_4k:add r7,r7,#0x1000;b cp_loop;'
    'cp_done:mov r0,r8;pop {r4-r9,pc};'
    'cp_bad_mode:movs r0,#0;pop {r4-r9,pc};'
    'cp_bad_trans:movw r0,#0x100;pop {r4-r9,pc};'
    'cp_bad_mem:movw r0,#0x200;pop {r4-r9,pc};'
)
OLD_LOOP = (
    'pal_chk:sub r6,r0,r5;lsrs r7,r0,#12;lsls r7,r7,#12;sub r4,r4,#1;lsrs r4,r4,#12;lsls r4,r4,#12;'
    'pal_plp:sub r0,r7,r5;mrs r3,cpsr;cpsid i;'
    'mcr p15,#0,r7,c7,c8,#1;isb sy;mrc p15,#0,r1,c7,c4,#0;'
    'mcr p15,#0,r0,c7,c8,#1;isb sy;mrc p15,#0,r2,c7,c4,#0;'
    'tst r3,#0x80;bne pal_pi;cpsie i;pal_pi:'
    'tst r1,#1;bne pal_no;tst r2,#1;bne pal_no;'
    'ubfx r3,r2,#4,#3;cmp r3,#5;bne pal_no;'
    'lsrs r1,r1,#12;lsrs r2,r2,#12;cmp r1,r2;bne pal_no;'
    'cmp r7,r4;beq pal_ok;add r7,r7,#0x1000;b pal_plp;'
    'pal_ok:mov r0,r6;pop {r4-r7,pc};pal_mfail:pop {r0,r1,r2,r3};pal_no:movs r0,#0;pop {r4-r7,pc};'
)

CODE, SETUP, PAR_OUT, STACK, DONE = 0x10000000, 0x10008000, 0x1000C000, 0x10010000, 0x10018000
CHECK, CHECK_OLD, ALIAS, ALIAS_OLD = (CODE + 0x1000 * k for k in range(4))
TABLE = 0xC2AD4000            # TTBR0 on the camera
MIB = 1 << 20
SECTION, SUPER = 2, 2 | 1 << 18
PXN = 1
# Attributes of the camera's sections (docs/z30-hardware-map.md): uncached DRAM and its cached alias.
UNCACHED, CACHED = 0x14420, 0x14424
READ_ONLY, DEVICE = 1 << 15, 0x0C04      # APX with AP 01; AP 11, B only: shareable device
WIDTH, ROWS = 5568, 3712


def small(attributes):
    """Section attributes (TEX, AP, APX, S, C, B) at their places in a 4 KiB page's entry."""
    a = attributes
    return 2 | a & 0xC | (a >> 10 & 3) << 4 | (a >> 12 & 7) << 6 | (a >> 15 & 1) << 9 | (a >> 16 & 1) << 10


class Machine:
    def __init__(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A7)
        u.mem_map(CODE, 0x300000)
        u.mem_map(0xC0000000, 0x20000000)
        self.l1 = {}
        self.l2 = {}
        self.sites = []
        new = photo_lut._check_pages_asm()
        self.load(CHECK, new[:new.index('plut_cache_range:')])
        self.load(CHECK_OLD, OLD_CHECK)
        src = pipe.pipe_asm(CODE, 0, CODE, CODE)
        new = src[src.index('pipe_alias:'):src.index('pipe_alloc:')]
        self.load(ALIAS, new)
        self.load(ALIAS_OLD, new[:new.index('pal_chk:')] + OLD_LOOP)
        u.mem_write(pipe.CACHE_CLEAN, assemble('bx lr;', pipe.CACHE_CLEAN, 16))
        # MMU on: r1 = TTBCR, one table for TTBR0 and TTBR1, domain 1 a client, an empty TLB.
        u.mem_write(SETUP, assemble(
            f'{c("r0", TABLE | 0x6A)}mcr p15,#0,r0,c2,c0,#0;mcr p15,#0,r0,c2,c0,#1;mcr p15,#0,r1,c2,c0,#2;'
            f'{c("r0", 0x55555555)}mcr p15,#0,r0,c3,c0,#0;mrc p15,#0,r0,c1,c0,#0;orr r0,r0,#1;mcr p15,#0,r0,c1,c0,#0;'
            'mcr p15,#0,r0,c8,c7,#0;isb sy;bx lr;', SETUP, 0x100))
        self.clear()

    def load(self, address, source):
        code = assemble(source, address, 0x1000)
        self.u.mem_write(address, code)
        for off in range(0, len(code) - 3, 2):
            w1, w2 = struct.unpack_from('<2H', code, off)
            if w1 == 0xEE07 and w2 & 0xFDF == 0xF18:    # ATS1CPR / ATS1CPW
                self.u.hook_add(UC_HOOK_CODE, self.on_ats, (w2 >> 12, bool(w2 & 0x20)), address + off, address + off)
            elif w1 == 0xEE17 and w2 & 0xFFF == 0xF14:             # PAR: seen by the next instruction
                self.u.hook_add(UC_HOOK_CODE, self.on_par, w2 >> 12, address + off + 4, address + off + 4)
            elif w1 == 0xEE12 and w2 & 0xFFF == 0xF50:             # TTBCR: the same
                self.u.hook_add(UC_HOOK_CODE, self.on_ttbcr, w2 >> 12, address + off + 4, address + off + 4)

    def on_ttbcr(self, u, address, size, register):
        u.reg_write(UC_ARM_REG_R0 + register, u.reg_read(UC_ARM_REG_R0 + register) | self.long)

    def on_ats(self, u, address, size, operands):
        register, write = operands
        self.ats = u.reg_read(UC_ARM_REG_R0 + register if register < 13 else UC_ARM_REG_LR), write
        self.log.append(self.ats)

    def on_par(self, u, address, size, register):
        raw = u.reg_read(UC_ARM_REG_R0 + register)
        want = self.walk(*self.ats)
        if self.ats[0] >> 12 in self.stale:
            want = self.stale[self.ats[0] >> 12]
        elif raw & 1 != want & 1 or not raw & 1 and (raw ^ want) & 0xFFFFF002:
            raise AssertionError(f'{self.ats[0]:#x}: PAR {raw:#x}, the test reads the tables as {want:#x}')
        u.reg_write(UC_ARM_REG_R0 + register, want)

    def word(self, address):
        return struct.unpack('<I', self.u.mem_read(address, 4))[0]

    def walk(self, va, write):
        """The PAR the camera's core gives for va (TEX remap off, domain 1 a client). After a fault
        its address bits mean nothing: va's here, so that code looking only at them goes wrong."""
        fault = va & 0xFFFFF000
        entry = self.word(TABLE + (va >> 20) * 4)       # memory: pipe_alias adds entries
        if not entry & 3:
            return fault | 0xB
        if entry & 2:
            tex, cb, ap = entry >> 12 & 7, entry >> 2 & 3, entry >> 10 & 3 | (entry >> 15 & 1) << 2
            par = entry & 0xFF000000 | 2 if entry & 1 << 18 else entry & 0xFFF00000 | va & 0xFF000
        else:
            entry = self.word((entry & ~0x3FF) + (va >> 12 & 255) * 4)
            if not entry & 2:
                return fault | 0xF
            tex, cb, ap = entry >> 6 & 7, entry >> 2 & 3, entry >> 4 & 3 | (entry >> 9 & 1) << 2
            par = entry & 0xFFFFF000
        if ap in (0, 4) or write and ap > 3:
            return fault | 0x1B
        policy = (0, 5, 6, 7)
        if tex & 4:
            inner, outer = policy[cb], tex & 3
        elif tex == 0 and cb < 2:
            inner, outer = 1 + 2 * cb, 0
        else:
            inner = outer = {(0, 2): 6, (0, 3): 7, (1, 0): 0, (1, 3): 5}[tex, cb]
            outer &= 3
        return par | inner << 4 | outer << 2

    def clear(self):
        self.l1.clear()
        self.l2.clear()
        self.stale = {}                 # {va >> 12: PAR} of a translation older than the tables
        self.section(0x10000000, 0x0C00)
        self.section(0x10200000, 0x0C00)
        self.section(TABLE, CACHED)

    def section(self, va, attributes, pa=None, kind=SECTION, n=1):
        pa = va if pa is None else pa
        for k in range(n):
            entry = pa + k * MIB & 0xFF000000 if kind & 1 << 18 else pa + k * MIB | 1 << 5
            self.l1[(va >> 20) + k] = entry & ~0xFFFDF | attributes | kind

    def pages(self, va, attributes, table, pa=None, bad=()):
        """A second-level table at table for va's MiB; bad = {page: entry}."""
        pa = va if pa is None else pa
        entries = [pa & 0xFFF00000 | k << 12 | small(attributes) for k in range(256)]
        for k, entry in dict(bad).items():
            entries[k] = entry
        self.l1[va >> 20] = table | 1 << 5 | 1
        self.l2[table] = entries

    def run(self, entry, *args, ttbcr=0, mode=0x33):
        """Call entry with the tables as described; returns (r0, first PAR, translations)."""
        u, words = self.u, [0] * 4096
        for k, value in self.l1.items():
            words[k] = value
        u.mem_write(TABLE, struct.pack('<4096I', *words))
        for table, entries in self.l2.items():
            u.mem_write(table, struct.pack('<256I', *entries))
        # Bit 31 (long descriptors) is only shown to the code: the tables here are short ones.
        self.long = ttbcr & 1 << 31
        u.reg_write(UC_ARM_REG_R1, ttbcr & 7)
        u.reg_write(UC_ARM_REG_CPSR, 0x33)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(SETUP | 1, DONE)
        self.log = []
        u.mem_write(PAR_OUT, b'\xA5' * 4)
        u.reg_write(UC_ARM_REG_CPSR, mode)
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), args):
            u.reg_write(reg, value)
        for k in range(8):
            u.reg_write(UC_ARM_REG_R4 + k, 0x44440000 + k)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(entry | 1, DONE)
        kept = [u.reg_read(UC_ARM_REG_R4 + k) for k in range(8)], u.reg_read(UC_ARM_REG_SP), \
            u.reg_read(UC_ARM_REG_CPSR) & 0xBF
        if kept != ([0x44440000 + k for k in range(8)], STACK, mode & 0xBF):
            raise AssertionError(f'registers, sp or the interrupt mask changed: {kept}')
        return u.reg_read(UC_ARM_REG_R0), struct.unpack('<I', u.mem_read(PAR_OUT, 4))[0], self.log


@unittest.skipUnless(Uc, 'needs unicorn')
class PageCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = Machine()

    def setUp(self):
        self.m.clear()

    def check(self, begin, end, **how):
        """plut_check_pages, old and new: the same result and first PAR. -> (r0, new, old counts)"""
        old = self.m.run(CHECK_OLD, begin, end, PAR_OUT, **how)
        new = self.m.run(CHECK, begin, end, PAR_OUT, **how)
        self.assertEqual(new[:2], old[:2], f'{begin:#x}..{end:#x}')
        self.assertLessEqual({va for va, write in new[2] if write}, {va for va, _ in old[2]})
        return new[0], len(new[2]), len(old[2])

    def alias(self, va, size, **how):
        """pipe_alias, old and new: the same result and the same first-level table afterwards."""
        old = self.m.run(ALIAS_OLD, va, size, **how)
        table = bytes(self.m.u.mem_read(TABLE, 0x4000))
        new = self.m.run(ALIAS, va, size, **how)
        self.assertEqual(new[0], old[0], f'{va:#x} + {size:#x}')
        self.assertEqual(bytes(self.m.u.mem_read(TABLE, 0x4000)), table)
        return new[0], len(new[2]), len(old[2])

    def camera_map(self):
        """The uncached DRAM above 0xCD900000 and its stock alias (docs/z30-hardware-map.md 2.1)."""
        self.m.section(0xCD900000, UNCACHED, n=807)
        self.m.section(0x34000000, CACHED, pa=0xCEA00000, n=100)

    # plut_check_pages

    def test_full_photo(self):
        """Both planes of 5568x3712 NV16, page by page and by section."""
        self.camera_map()
        size, totals = WIDTH * ROWS, [0, 0, 0, 0]
        for y in (0xCF123440, 0xD8123440):          # inside the stock alias; mapped on demand
            totals[:] = 0, 0, 0, 0
            for plane in (y, y + size):
                code, new, old = self.check(plane, plane + size)
                self.assertEqual(code, 1)
                totals[0] += old
                totals[1] += new
                r0, new, old = self.alias(plane, size)
                self.assertEqual(r0, plane - (0x9AA00000 if y < 0xD4E00000 else 0x94E00000))
                totals[2] += old
                totals[3] += new
                self.m.l1 = {k: v for k, v in self.m.l1.items() if not 0x400 <= k < 0x6D7}
            # Two translations a section (the page, its descriptor), four with the alias; 41 sections.
            self.assertEqual(totals, [10094, 82, 20188, 164])

    def test_unaligned_ranges(self):
        self.m.section(0xD0000000, CACHED, n=4)
        top = 0xD0100000
        for begin, end, sections in (
                (top - 0x40, top + 0x40, 2), (top - 0x1000, top + 1, 2), (top, top + 1, 1), (top + 0x123, top + 0x124, 1),
                (top + 0xFFFFF, top + 0x100000, 1), (top + 0xFF000, top + 0x100001, 2), (top, top + 0x100000, 1),
                (top + 0x7F040, top + 0x1FF000, 2), (top - 0x80000, top + 0x200040, 4), (top, top, 0), (top + 64, top, 0)):
            with self.subTest(begin=hex(begin), end=hex(end)):
                code, new, _ = self.check(begin, end)
                self.assertEqual((code, new), (2 if sections else 1, 2 * sections))
        # The pages past the end of the range are not looked at.
        self.m.section(top + 0x200000, CACHED | READ_ONLY)
        self.assertEqual(self.check(top, top + 0x200000)[0], 2)
        self.assertEqual(self.check(top, top + 0x200001)[0], 0x100)

    def test_bad_section_in_the_middle(self):
        base, bad = 0xD0000000, 0xD0200000
        good = dict(attributes=UNCACHED)
        for name, want, change in (
                ('other PA', 0x100, dict(good, pa=bad + MIB)), ('read-only', 0x100, dict(attributes=UNCACHED | READ_ONLY)),
                ('device', 0x200, dict(attributes=DEVICE)), ('strongly ordered', 0x200, dict(attributes=0x0C00)),
                ('cached', 2, dict(attributes=CACHED)), ('PXN', 1, dict(good, kind=SECTION | PXN)), ('unmapped', 0x100, None)):
            with self.subTest(name):
                self.m.clear()
                self.m.section(base, UNCACHED, n=5)
                if change:
                    self.m.section(bad, **change)
                else:
                    del self.m.l1[bad >> 20]
                self.assertEqual(self.check(base + 0x12345, base + 0x412345)[0], want)

    def test_second_level_table(self):
        """One bad 4 KiB page is found, wherever it is. The table lies in the MiB it maps, so its
        entry even has the section's base: only the entry's type tells them apart."""
        base = 0xD0000000
        bad = {'read-only': lambda va: va | small(UNCACHED | READ_ONLY), 'unmapped': lambda va: 0,
               'other PA': lambda va: va + 0x1000 | small(UNCACHED), 'device': lambda va: va | small(DEVICE)}
        for name, entry in bad.items():
            for page in (1, 137, 255):
                for table in (base + MIB + 0x400, 0xC2B00000):
                    with self.subTest(name, page=page, table=hex(table)):
                        self.m.clear()
                        self.m.section(base, UNCACHED, n=3)
                        va = base + MIB + page * 0x1000
                        self.m.pages(base + MIB, UNCACHED, table, bad={page: entry(va)})
                        self.assertEqual(self.check(base, base + 3 * MIB)[0], 0x200 if name == 'device' else 0x100)
        self.m.pages(base + MIB, UNCACHED, base + MIB + 0x400)
        code, new, old = self.check(base, base + 3 * MIB)
        self.assertEqual((code, new, old), (1, 2 + 2 * 256 + 2, 768))

    def test_supersection(self):
        self.m.section(0xD0000000, CACHED, kind=SUPER, n=16)
        self.m.section(0xD1000000, CACHED, n=2)
        self.assertEqual(self.check(0xD0312345, 0xD1080000), (2, 1 + 2, 1 + 128))
        self.m.section(0xD1000000, CACHED | READ_ONLY)
        self.assertEqual(self.check(0xD0312345, 0xD1080000)[0], 0x100)
        self.m.section(0xD0000000, CACHED, pa=0xD2000000, kind=SUPER, n=16)
        self.assertEqual(self.check(0xD0312345, 0xD0412345)[0], 0x100)

    def test_top_of_the_address_space(self):
        self.m.section(0xFFE00000, UNCACHED, n=2)
        self.assertEqual(self.check(0xFFE80000, 0xFFF80000), (1, 4, 256))
        self.assertEqual(self.check(0xFFE80000, 0xFFFFF000), (1, 4, 383))
        # A range that ends in the last page: the old loop went on at address 0 and refused it.
        end = 0xFFFFFF00
        self.assertEqual(self.m.run(CHECK_OLD, 0xFFE80000, end, 0)[0], 0x100)
        for kind in (SECTION, SUPER):
            self.m.section(0xFF000000, UNCACHED, kind=kind, n=16)
            self.assertEqual(self.m.run(CHECK, 0xFFE80000, end, 0)[0], 1)

    def test_no_section_steps_without_a_readable_table(self):
        """Another table layout, or a table that is not at VA = PA: every page, no fault."""
        self.m.section(0xD0000000, UNCACHED, n=2)
        pages = (1, 512, 512)
        self.assertEqual(self.check(0xD0000000, 0xD0200000, ttbcr=1), pages)           # split with TTBR1
        self.assertEqual(self.check(0xD0000000, 0xD0200000, ttbcr=0x80000000)[0], 0)
        self.assertEqual(self.check(0xD0000000, 0xD0200000), (1, 4, 512))
        self.assertEqual(self.check(0xD0000000, 0xD0200000, mode=0x30), (0, 0, 0))     # user mode
        self.assertEqual(self.check(0xD0000000, 0xD0200000, mode=0xB3), (1, 4, 512))   # interrupts stay off
        for change in (dict(pa=TABLE + MIB), None):
            if change:
                self.m.section(TABLE, CACHED, **change)
            else:
                del self.m.l1[TABLE >> 20]
            self.assertEqual(self.check(0xD0000000, 0xD0200000), (1, 512 + 512, 512))
        # What lies at the table's VA then is not the table, even if it looks like one.
        self.m.section(TABLE, CACHED, pa=TABLE + MIB)
        self.m.u.mem_write(TABLE + MIB, struct.pack('<4096I', *(k << 20 | UNCACHED | 0x22 for k in range(4096))))
        self.m.pages(0xD0100000, UNCACHED, 0xC2B00000, bad={99: 0})
        self.assertEqual(self.check(0xD0000000, 0xD0200000)[0], 0x100)

    def test_section_that_is_not_the_one_translated(self):
        """The entry has another base than the PAR (a translation from before a table change): the
        section says nothing about the other pages."""
        self.m.section(0xD0000000, UNCACHED, pa=0xD0300000)
        self.m.stale = {0xD0000 + k: 0xD0000000 | k << 12 for k in range(256)}
        self.assertEqual(self.check(0xD0000000, 0xD0100000), (1, 512, 256))
        self.m.stale[0xD0077] = 0xB
        self.assertEqual(self.check(0xD0000000, 0xD0100000)[0], 0x100)

    # pipe_alias

    def test_alias_finds_a_bad_side(self):
        va, al = 0xCEA00000, 0x34000000
        for side, base, attributes in (('plane', va, UNCACHED), ('alias', al, CACHED)):
            for name, change in (('other PA', dict(attributes=attributes, pa=va + 5 * MIB)), ('unmapped', None),
                                 ('read-only', dict(attributes=attributes | READ_ONLY)),
                                 ('uncached', dict(attributes=UNCACHED))):
                with self.subTest(side, change=name):
                    self.m.clear()
                    self.m.section(va, UNCACHED, n=4)
                    self.m.section(al, CACHED, pa=va, n=4)
                    self.assertEqual(self.alias(va + 0x80040, 2 * MIB), (al + 0x80040, 4 * 3, 2 * 513))
                    if change:
                        self.m.section(base + 2 * MIB, **dict(dict(pa=va + 2 * MIB), **change))
                    else:
                        del self.m.l1[(base >> 20) + 2]
                    good = side == 'plane' and name == 'uncached'
                    self.assertEqual(self.alias(va + 0x80040, 2 * MIB)[0], al + 0x80040 if good else 0)
                    self.assertEqual(self.alias(va + 0x80040, MIB)[0], al + 0x80040)     # not reached

    def test_alias_second_level_table(self):
        """One bad page on either side; the tables lie in the MiB they map (see above)."""
        va, al, mid = 0xCEA00000, 0x34000000, 0xCEB00000
        for side, base, attributes in (('plane', va, UNCACHED), ('alias', al, CACHED)):
            for name, entry in (('read-only', small(attributes | READ_ONLY)), ('unmapped', 0), ('other PA', None), ('good', 0)):
                for page in (1, 137, 255):
                    with self.subTest(side, page=page, change=name):
                        self.m.clear()
                        self.m.section(va, UNCACHED, n=3)
                        self.m.section(al, CACHED, pa=va, n=3)
                        pa = mid + page * 0x1000
                        entry_ = pa + 0x1000 | small(attributes) if entry is None else entry and entry | pa
                        self.m.pages(base + MIB, attributes, mid + 0x800, pa=mid, bad={} if name == 'good' else {page: entry_})
                        self.assertEqual(self.alias(va, 3 * MIB)[0], al if name == 'good' else 0)

    def test_alias_supersections_go_page_by_page(self):
        self.m.section(0xCF000000, UNCACHED, kind=SUPER, n=16)
        self.m.section(0x34600000, CACHED, pa=0xCF000000, n=16)
        r0, _, old = self.alias(0xCF000000, 2 * MIB)
        self.assertEqual((r0, old), (0, 4))         # a supersection's PAR has no PA[23:12]
        # The first page of the plane matches, so only the next page tells.
        self.assertEqual(self.alias(0xCF000000, 0x1000)[0], 0x34600000)
        self.assertEqual(self.alias(0xCF000000, 0x1040)[0], 0)

    def test_alias_mapped_on_demand(self):
        """The entries pipe_alias has just written are sections too; it refuses other tables."""
        self.m.section(0xD8000000, UNCACHED, n=3)
        self.assertEqual(self.alias(0xD8040000, 0x200000), (0x43240000, 4 * 3, 2 * 512))
        self.m.section(0x43300000, CACHED | READ_ONLY, pa=0xD8100000)
        self.assertEqual(self.alias(0xD8040000, 0x200000)[0], 0)
        self.m.pages(0xD8100000, UNCACHED, 0xD8100400)
        self.assertEqual(self.alias(0xD8040000, 0x200000)[0], 0)

    # Random tables

    def scramble(self, rng, va, pa, attributes, n):
        """n MiB from va -> pa: mostly good sections, some of everything else."""
        for k in range(n):
            v, p = va + k * MIB, pa + k * MIB
            kind = rng.choices(('good', 'pages', 'page', 'pa', 'attributes', 'unmapped'), (70, 9, 9, 4, 4, 4))[0]
            other = rng.choice((UNCACHED, CACHED, attributes | READ_ONLY, DEVICE))
            table = rng.choice((p | rng.randrange(4) << 10, 0xC2B00000 + (v >> 20 & 0x3FF) * 0x400))
            if kind in ('pages', 'page'):
                at = rng.randrange(256)
                bad = rng.choice((0, p + (at << 12) | small(other), p + (at << 12 ^ 0x1000) | small(attributes)))
                self.m.pages(v, attributes, table, pa=p, bad={at: bad} if kind == 'page' else {})
            elif kind != 'unmapped':
                self.m.section(v, other if kind == 'attributes' else attributes, pa=p + MIB * (kind == 'pa'),
                               kind=SECTION | rng.randrange(2))

    def test_random_tables(self):
        rng, seen, steps = random.Random(1), {}, [0, 0]
        for case in range(1500):
            self.m.clear()
            attributes = rng.choice((UNCACHED, CACHED))
            self.scramble(rng, 0xD0D00000, 0xD0D00000, attributes, 6)
            if rng.random() < .3:
                self.m.section(0xD1000000, attributes, pa=rng.choice((0xD1000000, 0xD1000000, 0xD2000000)), kind=SUPER, n=16)
            begin = 0xD0D00000 + rng.choice((0, rng.randrange(0, 4 * MIB), rng.randrange(1, 5) * MIB - rng.randrange(1, 0x2001)))
            size = rng.choice((rng.randrange(1, 0x3000), rng.randrange(1, 3 * MIB), rng.randrange(1, 3) * MIB))
            with self.subTest(case=case):
                code, new, old = self.check(begin, min(begin + size, 0xD1300000 - 1))
            seen[code] = seen.get(code, 0) + 1
            steps[0] += new
            steps[1] += old
        self.assertEqual(set(seen), {1, 2, 0x100, 0x200})
        self.assertGreater(min(seen.values()), 5)
        self.assertLess(steps[0], steps[1])

    def test_random_aliases(self):
        rng, seen = random.Random(2), [0, 0]
        for case in range(1500):
            self.m.clear()
            if case % 4:
                va, al = 0xCEA00000, 0x34000000
                self.scramble(rng, al, va, CACHED, 5) if case % 4 != 1 else self.m.section(al, CACHED, pa=va, n=5)
            else:                                    # mapped on demand
                va, al = 0xD8000000, 0x43200000
                for k in range(5):
                    if rng.random() < .3:
                        self.m.section(al + k * MIB, CACHED, pa=va + (k + (rng.random() < .1)) * MIB)
            self.scramble(rng, va, va, UNCACHED, 5) if case % 4 != 2 else self.m.section(va, UNCACHED, n=5)
            begin = va + rng.choice((0, rng.randrange(0, 2 * MIB) & ~63, MIB - 64 * rng.randrange(1, 129)))
            with self.subTest(case=case):
                r0 = self.alias(begin, rng.choice((rng.randrange(1, 0x3000), rng.randrange(1, 3 * MIB), 2 * MIB)))[0]
                self.assertIn(r0, (0, begin - va + al))
            seen[bool(r0)] += 1
        self.assertGreater(min(seen), 50)


if __name__ == '__main__':
    unittest.main()
