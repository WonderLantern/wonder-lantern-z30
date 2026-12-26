# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Trace research Thumb routines with modelled display, clock and queue services."""

import hashlib
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT))
from z30_extensions import card
from z30_extensions.features.portrait.layout import (
    ORIENTATION,
    PHOTO_BACKEND,
    R_MODE,
    R_PENDING,
    R_BYPASS,
    locate,
    panel_box,
)
from z30_extensions.features.liveview import custom_disp_ui
from z30_extensions.features.liveview.custom_disp_ui import SNAPSHOT, DISP_OFFSET
from z30_extensions.features.photo import mf_assist as mf, level, mf_trap as trap
from z30_extensions.features.card import ready_banner as rb
from z30_extensions.features.card import loader as fs

try:
    import capstone as cs
except ImportError:
    cs = None

DIR = ROOT / 'output/mf-trap'
MASK = 0xFFFFFFFF


class Trace:
    def __init__(self, base):
        report = json.loads((DIR / 'mf-assist.json').read_text())
        blob = (DIR / card.PATCH_PATH).read_bytes()
        assert hashlib.sha256(blob).hexdigest() == report['sha256']
        p = card.parse(blob)
        self.base = base
        self.tail = bytearray(card.relocate(p.tail, p.relocs, base - p.link_base))
        self.addr = {k: int(v, 16) + base - p.link_base for k, v in report['mf'].items() if isinstance(v, str)}
        delta = base - p.link_base
        tr = report['trap']
        self.path = tr['menu_path']
        self.addr['picker'] = (int(tr['picker'], 16) & ~1) + delta
        for k in ('arm', 'poll', 'submit', 'visible', 'cdisp', 'sdk', 'callback', 'start3'):
            self.addr[k] = tr[k] + delta
        self.q = tr['queue'] + delta
        self.api = {k: v + delta for k, v in tr['controller'].items()}
        self.calls = []
        self.edge = None
        self.select_result = 0
        self.pc_status = 2
        self.t = tr['state'] + delta
        self.peers = [x + delta for x in tr['peers']]
        self.peer_ui = {k: v + delta for k, v in tr['peer_ui'].items()}
        self.live_select = tr['live_select'] + delta
        self.peer_off = [x + delta for x in tr['peer_off']]
        self.disabled = []
        self.fail_save = None
        self.busy = [x + delta for x in tr['busy']]
        self.requests = []
        self.after_count = {}
        self.attrs = {0x1900: 0, 0x57B: 1, 0x181A: 3}
        self.visible = True
        self.capacity = 5
        self.rc = 0
        self.inputs_disp = SNAPSHOT + DISP_OFFSET
        self.state = self.addr['state']
        self.write(self.state, mf.DEFAULT)
        self.inputs = {
            rb.TARGET: 2,
            rb.UI_SERVICE_PHASE: 1,
            rb.VIEW_KIND: 0,
            rb.MS_CLOCK: 1000,
            mf.MODE: 0,
            mf.DISTANCE: 0,
            rb.OVERLAY_BUSY[0]: 0,
            rb.OVERLAY_BUSY[1]: 0,
        }
        self.inputs.update(
            {0x3000: 1, self.inputs_disp: 2, 0x1234: 0, 0x2000: 0, 0x200C: 1, trap.SLOTS: 0, trap.SLOTS + 4: 0}
        )
        self.inputs.update({trap.CAP + i: 0 for i in (1, 8, 9, 64)})
        self.md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB)
        self.md.detail = True
        self.code = {}
        self.addr['config'] = self.addr['tick'] - 512
        assert self.addr['config'] - base in p.init
        self.files = set()
        self.posts = []
        self.inputs.update(
            {
                mf.GROUP_BYTE: 3,
                mf.GROUP_BEFORE: 3,
                0x4000: 1,
                0x4000 + R_MODE: 0,
                0x4000 + R_PENDING: 0,
                0x4000 + R_BYPASS: 0,
                PHOTO_BACKEND: 1,
            }
        )
        self.orientation = 0
        for name in ('tick', 'draw', 'config', 'refresh', 'arm', 'poll', 'submit', 'visible', 'start3', 'picker'):
            pc = self.addr[name]
            for i in self.md.disasm(bytes(self.tail[pc - base : pc - base + 1536]), pc):
                self.code[i.address] = i
                if i.mnemonic.startswith('pop') and name != 'visible':
                    break
        self.stack = bytearray(512)

    def loc(self, a):
        return (self.stack, a - 0x60000000) if a >= 0x60000000 else (self.tail, a - self.base)

    def read(self, a, w=4):
        if a in self.inputs:
            return self.inputs[a] & MASK
        b, i = self.loc(a)
        assert 0 <= i <= len(b) - w
        return int.from_bytes(b[i : i + w], 'little')

    def write(self, a, v, w=4):
        if a == mf.GROUP_BEFORE:
            assert w == 1
            self.inputs[a] = v & 255
            return
        assert (
            self.t <= a <= self.t + 152 - w
            or self.state <= a <= self.state + 40 - w
            or 0x60000000 <= a <= 0x60000200 - w
            or a == self.q + trap.LIMIT
        )
        b, i = self.loc(a)
        b[i : i + w] = (v & MASK).to_bytes(4, 'little')[:w]

    def run(self, fn, arg=0):
        from capstone.arm import ARM_OP_IMM

        regs = {'sp': 0x60000200, 'r0': arg, 'r1': 0}
        pc = self.addr[fn]
        tiles = []
        flag = 0
        for _ in range(1000):
            ins = self.code[pc]
            op = ins.mnemonic.split('.')[0]
            args = ins.operands
            pc += ins.size

            def reg(k):
                return ins.reg_name(args[k].reg)

            def val(k):
                a = args[k]
                return (a.imm if a.type == ARM_OP_IMM else regs[reg(k)] << a.shift.value) & MASK

            if op == 'push':
                regs['sp'] -= len(args) * 4
            elif op == 'pop':
                assert regs['sp'] + len(args) * 4 == 0x60000200
                return regs['r0'] if fn in ('refresh', 'submit', 'arm', 'visible', 'start3', 'picker') else tiles
            elif op in ('mov', 'movs', 'movw'):
                regs[reg(0)] = val(1)
            elif op == 'movt':
                regs[reg(0)] = (val(0) & 65535) | (val(1) << 16)
            elif op in ('mvn', 'mvns'):
                regs[reg(0)] = MASK ^ val(1)
            elif op in ('add', 'adds', 'subs', 'sub', 'rsbs', 'orr', 'orrs'):
                x, y = val(-2), val(-1)
                flag = (
                    x + y
                    if op.startswith('add')
                    else y - x
                    if op == 'rsbs'
                    else x | y
                    if op.startswith('orr')
                    else x - y
                ) & MASK
                regs[reg(0)] = flag
            elif op == 'lsrs':
                regs[reg(0)] = val(0) >> val(1)
            elif op == 'and':
                regs[reg(0)] = val(1) & val(2)
            elif op == 'ubfx':
                regs[reg(0)] = (val(1) >> val(2)) & ((1 << val(3)) - 1)
            elif op == 'udiv':
                regs[reg(0)] = val(1) // val(2)
            elif op == 'mls':
                regs[reg(0)] = val(3) - val(1) * val(2)
            elif op in ('ldr', 'ldrb', 'ldrh', 'str', 'strb', 'strh'):
                a = args[1].mem
                addr = regs[ins.reg_name(a.base)] + a.disp + (regs[ins.reg_name(a.index)] if a.index else 0)
                w = {'b': 1, 'h': 2}.get(op[-1], 4)
                if op.startswith('ldr'):
                    regs[reg(0)] = self.read(addr, w)
                else:
                    self.write(addr, val(0), w)
            elif op == 'cmp':
                flag = val(0) - val(1)
            elif op == 'tst':
                flag = val(0) & val(1)
            elif op == 'blx':
                f = val(0) & ~1
                assert regs['sp'] % 8 == 0
                r = regs['r0']
                result = 0
                if f == self.addr['visible']:
                    result = int(self.visible)
                elif f == self.addr['arm']:
                    result = self.run('arm', r)
                elif fn == 'picker':
                    # The menu framework's page-state getter.
                    assert self.base <= f < self.base + len(self.tail)
                    result = 0x2000
                elif f == self.addr['cdisp']:
                    result = 0x3000
                elif f == 0x10219876:
                    self.write(r, 42)
                elif f == 0x10199CD6:
                    assert r == self.t + 32
                elif f == trap.KEYS:
                    result = 0x1230
                elif f == trap.ATTR:
                    result = self.attrs.get(r, 0)
                elif f in self.peer_off:
                    self.disabled.append(f)
                    result = int(f != self.fail_save)
                elif f in self.peers:
                    result = 0x2000
                elif f in self.busy or f in (0x10061064, 0x101F5204):
                    result = 0
                elif f == 0x101993DE:
                    result = 1
                elif f == trap.COUNT:
                    result = min(self.capacity, self.read(r + 16))
                    self.attrs.update(self.after_count)
                elif f == self.addr['start3']:
                    result = self.run('start3')
                elif f == self.api['pc_status']:
                    assert r == self.q
                    result = self.pc_status
                elif f == self.api['pc_select']:
                    assert r == self.q and regs['r1'] == 3 and regs['r2'] == r + 16392 and regs['r3'] & 1
                    self.calls.append('select')
                    result = self.select_result
                    if not result:
                        self.write(r + trap.LIMIT, 3)
                elif f == self.api['pc_edge']:
                    assert r == self.q and regs['r1'] == self.read(r + 8) and regs['r3'] == 1
                    assert self.read(r + trap.LIMIT) == 2 and self.edge is None
                    self.calls.append('edge')
                    self.edge = regs['r2']
                elif f == self.api['pc_enable']:
                    assert r == self.q and regs['r1'] == 0
                    self.calls.append('disable')
                elif f == self.addr['submit']:
                    assert self.read(self.t) == 0
                    result = self.run('submit')
                elif f == self.addr['sdk'] & ~1:
                    assert regs['r1'] == self.addr['callback']
                    result = self.rc
                    self.requests.append([self.read(r + j) for j in range(0, 20, 4)])
                elif f == self.addr['portrait_get'] & ~1:
                    result = 0x4000
                elif f == ORIENTATION:
                    result = self.orientation
                elif f == level.GUI_FLAG:
                    result = 1234
                elif f == level.SET_FLAG:
                    assert r == 1234 and regs['r1'] == 4
                    assert self.inputs[mf.GROUP_BEFORE] != self.inputs[mf.GROUP_BYTE]
                    self.posts.append(self.inputs[rb.MS_CLOCK])
                elif f == fs.MEMSET:
                    for j in range(0, regs['r1'], 4):
                        self.write(r + j, 0)
                elif f == fs.SET_PATH:
                    path = self.tail[regs['r1'] - self.base :].split(b'\0')[0].decode()
                elif f == fs.OPEN:
                    assert regs['r1'] == 0 and regs['r2'] == 0
                    if path in self.files:
                        self.write(r + 8, 5)
                        result = fs.SUCCESS
                elif f == fs.CLOSE:
                    assert self.read(r + 8) == 5
                    result = fs.SUCCESS
                elif f == 0x10199BDC:
                    for j in range(0, 92, 4):
                        self.write(r + j, self.read(regs['r1'] + j))
                elif f == rb.IMAGE:
                    idx, rem = divmod(self.read(r + 8) - self.addr['atlas'], mf.WIDTH * mf.HEIGHT * 4)
                    assert not rem and 0 <= idx < 4
                    assert self.read(r + 24, 2) == mf.X and self.read(r + 26, 2) == mf.Y
                    assert self.read(r + 28, 2) == mf.X + mf.WIDTH
                    assert self.read(r + 30, 2) == mf.Y + mf.HEIGHT
                    tiles.append(idx)
                elif f == rb.RECT:
                    assert [self.read(r + 4 * i) for i in range(4)] == [78, 54, 50, 30]
                    tiles.append('erase')
                elif f not in (rb.VG_GETI, rb.VG_SETI):
                    assert fn == 'draw' and self.base <= f < self.base + len(self.tail)
                regs.update(r0=result, r1=None, r2=None, r3=None, ip=None)
            elif op in ('b', 'beq', 'bne', 'bge', 'blo', 'bhs', 'bhi', 'blt'):
                if {
                    'b': True,
                    'beq': flag == 0,
                    'bne': flag != 0,
                    'bge': 0 <= flag <= 0x7FFFFFFF,
                    'blt': flag < 0 or flag > 0x7FFFFFFF,
                    'blo': flag < 0,
                    'bhs': flag >= 0,
                    'bhi': flag > 0,
                }[op]:
                    pc = val(0)
            elif op != 'dmb':
                raise AssertionError(ins.mnemonic)
        raise AssertionError('trace exceeded limit')

    def frame(self, d, bank=1, chosen=0, quality=0, offset=0, dt=41):
        a = mf.A if bank else mf.B
        self.inputs.update(
            {mf.MEAS + 84: d, mf.MEAS + 96: chosen, mf.MEAS + 100: bank, a + 4: d + offset, a + 8: quality}
        )
        self.inputs[rb.MS_CLOCK] += dt
        self.run('tick')
        return self.run('draw')


class MenuLabels(unittest.TestCase):
    def test_manual_lens_label_is_opt_in(self):
        _, stock = custom_disp_ui.pages(SimpleNamespace())
        _, assisted = custom_disp_ui.pages(SimpleNamespace(trap_state=0x20000000))
        self.assertIs(stock, custom_disp_ui.DETAIL_PAGE)
        self.assertEqual(assisted.rows[:-1], stock.rows)
        self.assertEqual(assisted.rows[-1].text, ('Manual lens focus aid', ('手动头合焦指示', '手動頭合焦指示')))
        self.assertIs(custom_disp_ui.pages(SimpleNamespace())[1], stock)


@unittest.skipUnless(cs and (ROOT / 'Z_30_0120.bin').exists(), 'needs stock firmware and Capstone')
class Assist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.build_mf_assist import build_card

        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        directory = patch.object(sys.modules[__name__], 'DIR', Path(tmp.name))
        directory.start()
        cls.addClassCleanup(directory.stop)
        build_card(DIR)

    def test_three_way_menu_handoff(self):
        try:
            from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
            from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
        except ImportError:
            self.skipTest('needs Unicorn')
        t = Trace(card.LINK_BASE)
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(t.base, (len(t.tail) + 4095) & ~4095)
        u.mem_write(t.base, bytes(t.tail))
        u.mem_map(0x10000, 0x4000)
        u.mem_map(rb.MS_CLOCK & ~4095, 4096)

        def write(a, v):
            u.mem_write(a, v.to_bytes(4, 'little'))

        def read(a):
            return int.from_bytes(u.mem_read(a, 4), 'little')

        write(t.t + 8, 2)
        rows = {'precap': 0x11000, 'live': 0x12000}
        for row in rows.values():
            write(row + 12, 1)
        selected = []
        saved = []

        def intercept(cpu, pc, size, data):
            result = 0
            if pc in t.peers:
                result = list(rows.values())[t.peers.index(pc)]
            elif pc in (t.peer_ui['precap_save'], t.peer_ui['live_save']):
                saved.append(pc)
                result = 1
            elif pc in (t.api['pc_select'], t.live_select):
                selected.append((pc, cpu.reg_read(UC_ARM_REG_R1)))
            elif pc not in t.busy:
                return
            cpu.reg_write(UC_ARM_REG_R0, result)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        u.hook_add(UC_HOOK_CODE, intercept)

        def call(entry, choice=0):
            u.reg_write(UC_ARM_REG_R0, choice)
            u.reg_write(UC_ARM_REG_R1, 0)
            u.reg_write(UC_ARM_REG_SP, 0x14000)
            u.reg_write(UC_ARM_REG_LR, 0x10001)
            u.emu_start(entry | 1, 0x10000, count=1000)
            self.assertEqual(u.reg_read(UC_ARM_REG_PC), 0x10000)

        for key, select, mode in [('precap', t.api['pc_select'], 3), ('live', t.live_select, 2)]:
            for choice in (1, 2):
                call(t.peer_ui[key + '_pick'], 1)
                self.assertEqual(read(rows[key]), 1)
                saved.clear()
                call(t.addr['arm'], choice)
                self.assertEqual(read(t.t), 1)
                self.assertEqual(read(rows[key]), 0)
                self.assertEqual(read(rows[key] + 12), 1)
                self.assertEqual(saved, [t.peer_ui[key + '_save']])
                call(t.peer_ui[key + '_pick'], 0)
                self.assertEqual(read(t.t), 1)
                selected.clear()
                # A worker in flight or a borrowed queue must defer the new controller.
                guard = 144 if choice == 1 else 128
                write(t.t + guard, 1)
                call(t.peer_ui[key + '_pick'], 1)
                self.assertEqual(read(t.t), 0)
                self.assertEqual(read(t.t + 148), 1)
                self.assertEqual(read(rows[key] + 12), 0)
                self.assertFalse(selected)
                write(t.t + guard, 0)
                call(t.peer_ui[key + '_apply'])
                self.assertEqual(selected, [(select, mode)])
                self.assertEqual(read(rows[key] + 12), 2)

    def test_exclusion_on_arm(self):
        for mode in (1, 2):
            t = Trace(card.LINK_BASE)
            self.assertEqual(t.run('picker', 0), 1)
            self.assertFalse(t.disabled)
            self.assertEqual(t.run('picker', mode), 1)
            self.assertEqual(t.disabled, t.peer_off)
            for off in t.peer_off:
                t.fail_save = off
                self.assertEqual(t.run('picker', mode), 0)
                self.assertEqual(t.read(t.t), 0)
                self.assertFalse(t.requests)

    def test_photo_picker(self):
        for base in card.CHECK_BASES:
            t = Trace(base)
            self.assertEqual([x['page'] for x in t.path], [955, 970])
            self.assertEqual(t.path[-1]['row'], 7)
            for mode in (1, 0, 2, 0):
                self.assertEqual(t.run('picker', mode), 1)
                self.assertEqual(t.read(t.t), int(mode != 0))
                if mode:
                    self.assertEqual(t.read(t.t + 124), mode)
                self.assertEqual(t.read(t.t + 20), 12)
            self.assertFalse(t.requests)

    def test_indicator_pixels(self):
        t = Trace(card.LINK_BASE)
        offset = t.addr['atlas'] - t.base
        size = mf.WIDTH * mf.HEIGHT * 4
        for index in range(4):
            icon = t.tail[offset + index * size : offset + (index + 1) * size]
            self.assertEqual(icon, mf.indicator(index))
            self.assertEqual(set(icon[3::4]), {0, 255})
            self.assertEqual(icon[:4], bytes(4))
            self.assertEqual(icon[-4:], bytes(4))
            pixels = [(mf.X + j % mf.WIDTH, mf.Y + j // mf.WIDTH) for j, alpha in enumerate(icon[3::4]) if alpha]
            x, y = zip(*pixels)
            self.assertEqual((min(x), max(x) + 1), [(80, 92), (114, 126), (92, 114), (80, 126)][index])
            self.assertTrue(398 <= min(y) <= max(y) < 424)
            self.assertEqual(min(y) + max(y) + 1, 822)
        for y in range(mf.HEIGHT):
            start = offset + y * mf.WIDTH * 4
            a = t.tail[start : start + mf.WIDTH * 4]
            b = t.tail[start + size : start + size + mf.WIDTH * 4]
            self.assertEqual(a[3::4], b[3::4][::-1])

    def armed(self, base, index, mode=1, quality=3):
        t = Trace(base)
        t.write(t.t + 4, index)
        t.attrs[0x181A] = quality
        t.run('arm', mode)
        self.assertEqual(t.read(t.t), 1)
        t.run('poll')
        self.assertEqual(t.read(t.t), 2)
        t.inputs[0x1234] = 0x80000000
        t.run('poll')
        self.assertEqual(t.read(t.t), 3)
        return t

    def approach(self, t):
        for d in (0, 1, 2, 3, 4):
            t.frame(d)
            t.run('poll')
        self.assertFalse(t.requests)
        for d in (30000, 12000, 9000):
            t.frame(d)
            t.run('poll')
        self.assertEqual(t.read(t.t), 4)
        t.frame(7500)

    def buffered(self, base, quality=1):
        t = self.armed(base, 0, 2, quality)
        self.assertEqual(t.calls, ['select'])
        self.approach(t)
        t.run('poll')
        self.assertEqual(t.read(t.t), 5)
        green = t.inputs[rb.MS_CLOCK]
        t.inputs.update(
            {
                t.q + 4: 1,
                t.q + 8: 1,
                t.q + 92: 1,
                t.q + trap.SINGLE: 1,
                t.q + trap.MECHANICAL: 0,
                t.q + 28: 0,
                t.q + 112: 0,
            }
        )
        return t, green

    def exposures(self, t, ticks):
        t.inputs[t.q + 96] = len(ticks)
        for i, v in enumerate(ticks):
            t.inputs[t.q + trap.TICKS + 4 * i] = v & MASK
        t.inputs[rb.MS_CLOCK] = ticks[-1] + 10
        t.run('poll')

    def test_triplet(self):
        for base in card.CHECK_BASES:
            for quality, offsets, center in [
                (1, [-295, -160, -25, 110], -25),
                (3, [-160, -70, 20], 20),
                (1, [-200, -70, 70], -70),
            ]:
                t, g = self.buffered(base, quality)
                self.exposures(t, [g + i for i in offsets])
                self.assertEqual(t.edge, g + center + 1)
                self.assertEqual(t.read(t.t), 6)
                t.run('poll')
                t.inputs[t.q + 112] = 1
                for _ in range(5):
                    t.run('poll')
                self.assertEqual(t.read(t.t), 0)
                self.assertEqual(t.calls, ['select', 'edge', 'disable'])
                self.assertFalse(t.requests)

    def test_triplet_diagnostics(self):
        for key, value, reason in [
            (4, 4, 24),
            (8, 2, 12),
            (28, 1, 13),
            (92, 0, 14),
            (trap.SINGLE, 0, 15),
            (trap.MECHANICAL, 1, 16),
            (trap.LIMIT, 5, 17),
        ]:
            t, g = self.buffered(card.LINK_BASE)
            t.inputs[t.q + key] = value
            self.exposures(t, [g - 150, g - 10, g + 70])
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertFalse(t.requests)
            self.assertEqual(t.read(t.t + 28), reason)

    def test_pre_start_and_rejection(self):
        for status, reason in [(2, 11), (3, 24), (8, 25), (9, 27), (10, 26)]:
            t, g = self.buffered(card.LINK_BASE)
            t.inputs[t.q + 4] = 0
            t.pc_status = status
            t.run('poll')
            self.assertEqual(t.calls, ['select'])
            t.inputs[rb.MS_CLOCK] = g + 1100
            t.run('poll')
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertEqual(t.read(t.t + 28), reason)

    def test_early_green_and_slow_raw(self):
        t, g = self.buffered(card.LINK_BASE)
        t.inputs[t.q + 4] = 0
        t.run('poll')
        t.inputs[t.q + 4] = 1
        t.inputs[t.q + 96] = 0
        t.run('poll')
        self.assertEqual(t.calls, ['select'])
        t.frame(6100, dt=140)
        self.exposures(t, [g + 130])
        self.assertEqual(t.read(t.t + 136), g + 140)
        self.exposures(t, [g + 130, g + 280])
        self.assertEqual(t.edge, g + 281)
        self.assertFalse(t.requests)

    def test_late_poll_and_too_old(self):
        for offsets, center in [
            ([-300, -150, -10, 130, 270], -10),
            ([-120, 20, 160], 20),
            ([-90, 360], 360),
            ([-70, 10, 150, 290], None),
        ]:
            t, g = self.buffered(card.LINK_BASE)
            self.exposures(t, [g + i for i in offsets])
            if center is None:
                self.assertEqual(t.calls, ['select', 'disable'])
                self.assertEqual(t.read(t.t + 28), 21)
            else:
                self.assertEqual(t.edge, g + center + 1)

    def test_missing_exposures(self):
        for n, reason in [(0, 28), (1, 18)]:
            t, g = self.buffered(card.LINK_BASE)
            t.inputs[t.q + 96] = n
            t.inputs[rb.MS_CLOCK] = g + 1400
            t.run('poll')
            self.assertEqual(t.read(t.t + 28), reason)
            self.assertEqual(t.calls, ['select', 'disable'])

    def test_timeout_requires_explicit_rearm(self):
        for base in card.CHECK_BASES:
            t = self.armed(base, 0, 2, 1)
            t.frame(35000, dt=3200)
            t.run('poll')
            self.assertEqual(t.read(t.t + 28), 10)
            self.assertEqual(t.read(t.t), 0)
            self.assertEqual(t.read(t.t + 128), 0)
            for d in (18000, 5000, 2000, 1000):
                t.frame(d)
                t.run('poll')
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertFalse(t.requests)
            t.inputs[0x1234] = 0
            t.run('poll')
            self.assertEqual(t.run('picker', 2), 1)
            t.run('poll')
            self.assertEqual(t.read(t.t), 2)
            self.assertEqual(t.calls, ['select', 'disable', 'select'])

    def test_wait_for_post_timeout(self):
        t, g = self.buffered(card.LINK_BASE)
        self.exposures(t, [g - 150, g - 10, g + 70])
        t.inputs[rb.MS_CLOCK] = g + 510
        t.run('poll')
        self.assertEqual(t.calls, ['select', 'edge', 'disable'])
        self.assertEqual(t.read(t.t + 28), 23)
        t, g = self.buffered(card.LINK_BASE)
        t.inputs[t.q + 96] = 2
        t.inputs[t.q + trap.TICKS + 4] = g - 10
        t.inputs[rb.MS_CLOCK] = g + 30
        t.run('poll')
        self.assertEqual(t.read(t.t), 5)
        t.inputs[rb.MS_CLOCK] = g + 351
        t.run('poll')
        self.assertEqual(t.calls, ['select'])
        t.inputs[rb.MS_CLOCK] = g + 501
        t.run('poll')
        self.assertEqual(t.calls, ['select', 'disable'])
        self.assertEqual(t.read(t.t + 28), 19)

    def test_cancel_temporary_queue(self):
        for key, value in ((0x1234, 0), (0x1234, 0xC0000000), (rb.MS_CLOCK, 5000), (rb.VIEW_KIND, 1)):
            t = self.armed(card.LINK_BASE, 0, 2)
            t.inputs[key] = value
            t.run('poll')
            self.assertEqual(t.calls, ['select', 'disable'])
            self.assertFalse(t.requests)
        for key in (0x181A, 0x57B, 0x1900, 0x1818):
            t = Trace(card.LINK_BASE)
            t.attrs[key] = 2
            t.run('arm', 2)
            t.run('poll')
            self.assertFalse(t.calls)
            self.assertEqual(t.read(t.t), 0)

    def test_single_even_with_legacy_limit(self):
        # One SDK call alone does not bound exposures. The third word is
        # CAP+0x38 (continuous release). Refuse any nonzero value here.
        for base in card.CHECK_BASES:
            for index in (0, 1, 2, 255):
                t = self.armed(base, index)
                t.visible = False
                t.attrs[0x1818] = index % 2
                self.approach(t)
                for _ in range(20):
                    t.run('poll')
                    t.frame(500)
                self.assertEqual(t.requests, [[0, 0, 0, 0, 1]])
                self.assertEqual(t.read(t.t), 0)

    def test_nef_single(self):
        for base in card.CHECK_BASES:
            t = self.armed(base, 2)
            t.attrs[0x181A] = 1
            self.approach(t)
            for _ in range(20):
                t.run('poll')
                t.frame(500)
            self.assertEqual(t.requests, [[0, 0, 0, 0, 1]])
            self.assertEqual(t.read(t.t), 0)
            self.assertEqual(t.read(t.t + 28), 9)

    def test_nef_rejects_mode_change_and_unsupported_quality(self):
        for quality, late in [
            (0, {}),
            (2, {}),
            (255, {}),
            (1, {0x181A: 0}),
            (1, {0x181A: 3}),
            (3, {0x181A: 1}),
            (1, {0x1900: 1}),
            (1, {0x1900: 3}),
            (1, {0x1818: 2}),
        ]:
            with self.subTest(quality=quality, late=late):
                t = self.armed(card.LINK_BASE, 0)
                t.attrs[0x181A] = quality
                t.after_count.update(late)
                self.approach(t)
                t.run('poll')
                self.assertFalse(t.requests)
                self.assertEqual(t.read(t.t), 0)
                self.assertEqual(t.read(t.t + 28), 6)

    def test_never_fall_back_to_continuous(self):
        for attr, value in [(0x1900, 1), (0x1900, 2), (0x1900, 3), (0x1818, 2), (0x1818, 3), (0x1818, 4)]:
            for late in (False, True):
                t = self.armed(card.LINK_BASE, 0)
                self.approach(t)
                (t.after_count if late else t.attrs)[attr] = value
                t.run('poll')
                t.attrs[attr] = 0
                t.run('poll')
                self.assertFalse(t.requests)
                self.assertEqual(t.read(t.t), 0)
                self.assertEqual(t.read(t.t + 28), 6)

    def test_cancel_or_refuse(self):
        for key, value in [
            (0x1234, 0),
            (0x1234, 0xC0000000),
            (0x2000, 1),
            (0x200C, 0),
            (trap.CAP + 8, 1),
            (trap.SLOTS, 1),
            (rb.MS_CLOCK, 62000),
            (rb.VIEW_KIND, 1),
            (mf.MODE, 1),
            (mf.DISTANCE, 3),
            (0x57B, 0),
            (0x181A, 0),
            (0x1900, 3),
            (0x182A, 1),
        ]:
            with self.subTest(key=key, value=value):
                t = self.armed(card.LINK_BASE, 1)
                self.approach(t)
                if key in t.inputs:
                    t.inputs[key] = value
                else:
                    t.attrs[key] = value
                t.run('poll')
                self.assertEqual(t.read(t.t), 0)
                self.assertFalse(t.requests)

    def test_stale_and_off(self):
        t = self.armed(card.LINK_BASE, 0)
        self.approach(t)
        t.inputs[rb.MS_CLOCK] += 110
        t.run('poll')
        self.assertEqual(t.read(t.t), 3)
        t.run('arm', 0)
        t.frame(10)
        t.run('poll')
        self.assertFalse(t.requests)

    def test_refusal(self):
        t = self.armed(card.LINK_BASE, 2)
        t.rc = 29
        self.approach(t)
        for _ in range(5):
            t.run('poll')
        self.assertEqual(len(t.requests), 1)
        self.assertEqual(t.read(t.t + 28), 8)
        self.assertEqual(t.read(t.t + 24), 29)
        self.assertEqual(t.read(t.t), 0)

    def test_visibility(self):
        t = Trace(card.LINK_BASE)
        self.assertEqual(t.read(t.t + 20), 12)
        for mask in (12, 0, 1, 2, 4, 8, 15):
            t.write(t.t + 20, mask)
            for page in range(5):
                t.inputs[t.inputs_disp] = page
                self.assertEqual(t.run('visible'), mask >> page & 1)
        t.inputs[0x3000] = 0
        t.inputs[t.inputs_disp] = 2
        self.assertEqual(t.run('visible'), 0)

    def test_stationary(self):
        for base in card.CHECK_BASES:
            t = Trace(base)
            self.assertEqual(t.run('refresh'), 0)
            t.inputs.update({mf.MEAS + 84: 12, mf.MEAS + 96: 0, mf.MEAS + 100: 1, mf.A + 4: 12, mf.A + 8: 0})
            # First paint, no repaint storm for the same sign, then a new
            # direction once the stock UI consumes the previous request.
            t.run('tick')
            self.assertEqual(t.run('refresh'), 1)
            self.assertEqual(t.inputs[mf.GROUP_BEFORE], 252)
            self.assertEqual(t.run('refresh'), 0)
            t.inputs[rb.MS_CLOCK] += 50
            self.assertEqual(t.run('refresh'), 1)
            self.assertEqual(t.run('draw'), [mf.FRONT])
            t.inputs[mf.GROUP_BEFORE] = 3
            t.inputs[rb.MS_CLOCK] += 50
            t.run('tick')
            self.assertEqual(t.run('refresh'), 0)
            t.inputs[mf.MEAS + 84] = t.inputs[mf.A + 4] = -20
            t.inputs[rb.MS_CLOCK] += 50
            t.run('tick')
            t.inputs[mf.GROUP_BEFORE] = 7
            self.assertEqual(t.run('refresh'), 1)
            self.assertEqual(t.inputs[mf.GROUP_BEFORE], 7)
            self.assertEqual(t.run('draw'), ['erase', mf.BACK])
            self.assertEqual(t.posts, [1000, 1050, 1150])
            for addr in (mf.MODE, mf.DISTANCE, rb.VIEW_KIND, *rb.OVERLAY_BUSY, rb.UI_SERVICE_PHASE):
                old = t.inputs[addr]
                t.inputs[addr] = 3
                t.inputs[rb.MS_CLOCK] += 60
                t.run('tick')
                self.assertEqual(t.run('refresh'), 0)
                t.inputs[addr] = old
            self.assertEqual(len(t.posts), 3)

    def test_refresh_selects_stock_battery_redraw(self):
        try:
            from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
            from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
        except ImportError:
            self.skipTest('needs Unicorn')
        from z30_extensions.container import extract_eg

        stock = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
        t = Trace(card.LINK_BASE)
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(t.base, (len(t.tail) + 4095) & ~4095)
        u.mem_write(t.base, bytes(t.tail))
        u.mem_map(0x10000, 0x4000)
        for a in {
            x & ~4095 for x in (level.GUI_FLAG, level.SET_FLAG, mf.GROUP_BYTE, rb.MS_CLOCK, 0x1036AF8A, 0x1036B0DC)
        }:
            u.mem_map(a, 4096)
            if a == 0x1036A000 or a == 0x1036B000:
                u.mem_write(a, bytes(stock[a - 0x10020000 : a - 0x10020000 + 4096]))

        def intercept(cpu, pc, size, data):
            if pc not in [t.addr['visible'] & ~1, t.addr['portrait_get'] & ~1, level.GUI_FLAG, level.SET_FLAG]:
                return
            cpu.reg_write(UC_ARM_REG_R0, int(pc != t.addr['portrait_get'] & ~1))
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        u.hook_add(UC_HOOK_CODE, intercept)
        u.mem_write(t.state + 20, (0x80000002).to_bytes(4, 'little'))
        u.mem_write(rb.MS_CLOCK, (1200).to_bytes(4, 'little'))
        u.mem_write(mf.GROUP_BYTE, bytes([4] * 8))
        u.reg_write(UC_ARM_REG_SP, 0x14000)
        u.reg_write(UC_ARM_REG_LR, 0x10001)
        u.emu_start(t.addr['refresh'] | 1, 0x10000, count=180)
        self.assertEqual(u.reg_read(UC_ARM_REG_PC), 0x10000)
        self.assertEqual(u.mem_read(mf.GROUP_BYTE, 8), bytes([4] * 7 + [251]))
        # Run the original comparison through the first conditional branch.
        u.emu_start(0x1036AF8B, 0x1036AFF0, count=10)
        self.assertEqual(u.reg_read(UC_ARM_REG_PC), 0x1036AFF0)

    def test_portrait_handoff(self):
        for base in card.CHECK_BASES:
            t = Trace(base)
            self.assertEqual(t.frame(18000), [mf.FRONT])
            for mode, pose in [(0, 1), (1, 2), (2, 1), (5, 1), (0, 2), (2, 0)]:
                t.inputs[0x4000 + R_MODE] = mode
                t.orientation = pose
                self.assertEqual(t.frame(-18000 - mode, dt=60), [])
                self.assertEqual(t.run('refresh'), 0)
                self.assertEqual(t.read(t.state + 32), 0)
            self.assertEqual(t.inputs[mf.GROUP_BEFORE], 3)
            t.inputs[0x4000 + R_MODE] = 0
            self.assertEqual(t.run('refresh'), 1)
            self.assertEqual(t.run('draw'), [mf.BACK])

    def test_stable_portrait_draw_and_refresh(self):
        for pose in (1, 2):
            t = Trace(card.LINK_BASE)
            t.inputs[0x4000 + R_MODE] = t.orientation = pose
            for address, bad in [(0x4000 + R_PENDING, 1), (0x4000 + R_BYPASS, 1), (PHOTO_BACKEND, 0)]:
                original = t.inputs[address]
                t.inputs[address] = bad
                self.assertEqual(t.frame(18000, dt=60), [])
                self.assertEqual(t.run('refresh'), 0)
                t.inputs[address] = original
            self.assertEqual(t.run('refresh'), 1)
            self.assertEqual(t.run('draw'), [mf.FRONT])
            self.assertEqual(t.frame(19000, dt=60), ['erase', mf.FRONT])
            self.assertEqual(t.frame(-19000, dt=60), ['erase', mf.BACK])

    def test_rotated_indicator_and_erase_have_same_centre(self):
        for pose in (1, 2):

            def mapped(box):
                status, *coords = locate(*box)
                self.assertEqual(status, 1)
                return panel_box(pose, *coords)

            x, y, w, h = mapped((mf.X, mf.Y, mf.WIDTH, mf.HEIGHT))
            clear = mapped((78, 396, 50, 30))
            self.assertEqual(clear, (x + 1, y + 7, w - 2, h - 14))
            bx, by, bw, bh = mapped((2, 396, 60, 32))
            self.assertTrue(by + bh <= y or y + h <= by)
            self.assertTrue(0 <= x < x + w <= 720 and 0 <= y < y + h <= 480)

    def test_default_band(self):
        t = Trace(card.LINK_BASE)
        for d in (19000, 18500, 17001):
            self.assertEqual(t.frame(d)[-1], mf.FRONT)
        for d in (17000, 16500, 16000):
            self.assertEqual(t.frame(d)[-1], mf.FOCUSED if d == 16000 else mf.FRONT)

    def test_files(self):
        for names, value in [
            ([], 17000),
            (['MF20'], 20000),
            (['MF10'], 10000),
            (['MF30'], 30000),
            (['MF10', 'MF30'], 10000),
            (['MFOFF', 'MF10', 'MF30'], 0),
        ]:
            t = Trace(card.CHECK_BASES[0])
            t.write(t.state, 0)
            t.files = {rf'A:\Z30\{name}.CFG' for name in names}
            t.run('config')
            self.assertEqual(t.read(t.state), value)
            if not value:
                self.assertEqual(t.frame(1), [])

    def test_confirm_sign_and_stale(self):
        for base in card.CHECK_BASES:
            t = Trace(base)
            self.assertEqual(t.frame(-13579), [mf.BACK])
            self.assertEqual(t.frame(17000, 0), ['erase', mf.FRONT])
            self.assertEqual(t.frame(17000), ['erase', mf.FRONT])
            self.assertEqual(t.frame(0), ['erase', mf.FOCUSED])
            for _ in range(6):
                t.frame(0)
            for _ in range(15):
                self.check_unknown(t, t.frame(0))
            self.assertEqual(t.frame(100)[-1], mf.FRONT)
            self.assertEqual(t.frame(-999999), ['erase', mf.BACK])
            t.visible = False
            self.assertEqual(t.frame(1), ['erase'])
            self.assertEqual(t.frame(1), [])

    def check_unknown(self, t, draw):
        self.assertEqual([x for x in draw if x != 'erase'], [] if t.inputs[rb.MS_CLOCK] & 256 else [mf.UNKNOWN])

    def test_drop(self):
        t = Trace(card.LINK_BASE)
        for kw in [dict(bank=2), dict(chosen=65535), dict(quality=3), dict(offset=1)]:
            self.check_unknown(t, t.frame(51, **kw))
        for x in (2147483647, -2147483648, 1000000, -1000000):
            self.check_unknown(t, t.frame(x))
        for addr in (mf.MODE, mf.DISTANCE, rb.VIEW_KIND, rb.OVERLAY_BUSY[0]):
            self.assertEqual(t.frame(42)[-1], mf.FRONT)
            t.inputs[addr] = 1
            self.assertEqual(t.frame(34), [])
            self.assertEqual(t.frame(12), [])
            t.inputs[addr] = 0

    def test_stock_slot_handoff_before_worker_tick(self):
        for addr in (mf.MODE, mf.DISTANCE):
            t = Trace(card.LINK_BASE)
            self.assertEqual(t.frame(42), [mf.FRONT])
            t.inputs[addr] = 1
            t.inputs[rb.MS_CLOCK] += 41
            self.assertEqual(t.run('draw'), [])
            self.assertEqual(t.read(t.state + 32), 0)
            self.assertEqual(t.frame(34), [])
            t.inputs[addr] = 0
            self.assertEqual(t.frame(-42), [mf.BACK])

    def test_threshold_and_gap(self):
        t = Trace(card.LINK_BASE)
        for threshold in (10000, 17000, 20000, 30000):
            t.write(t.state, threshold)
            for i in range(3):
                self.assertEqual(t.frame(threshold + i + 1)[-1], mf.FRONT)
            for i in range(3):
                self.assertEqual(t.frame(threshold - i)[-1], mf.FOCUSED if i == 2 else mf.FRONT)
            self.assertEqual(t.frame(50, dt=300)[-1], mf.FRONT)
