# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn offline tests for ptp_remote (0x9FFC) against stock Z30 C1.20 decoder."""

import os
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_SP,
)

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.card import debug_ptp as px, loader as cl
from z30_extensions.features.research import ptp_remote as pr, ptp_ui_frame as ui

SOURCE = Path(os.environ['Z30_FIRMWARE']) if os.environ.get('Z30_FIRMWARE') else ROOT / 'Z_30_0120.bin'
STOCK_DECODER = 0x102F0E38


def _find_stock_bin() -> Path | None:
    return SOURCE if SOURCE.is_file() else None


def _relocate_tail(patch, base: int) -> bytes:
    """Apply ABS32 and MOVT relocations from patch.link_base -> base."""
    buf = bytearray(patch.tail)
    delta = (base - patch.link_base) & 0xFFFFFFFF
    for off, kind in patch.relocs:
        if kind == card.ABS32:
            (val,) = struct.unpack_from('<I', buf, off)
            struct.pack_into('<I', buf, off, (val + delta) & 0xFFFFFFFF)
        elif kind == card.MOVT:
            hw1, hw2 = struct.unpack_from('<HH', buf, off)
            imm4 = hw1 & 0xF
            i_bit = (hw1 >> 10) & 1
            imm3 = (hw2 >> 12) & 0x7
            imm8 = hw2 & 0xFF
            imm16 = (imm4 << 12) | (i_bit << 11) | (imm3 << 8) | imm8
            new_imm16 = (imm16 + (delta >> 16)) & 0xFFFF
            hw1 = (hw1 & ~0x040F) | ((new_imm16 >> 12) & 0xF) | (((new_imm16 >> 11) & 1) << 10)
            hw2 = (hw2 & ~0x70FF) | (((new_imm16 >> 8) & 0x7) << 12) | (new_imm16 & 0xFF)
            struct.pack_into('<HH', buf, off, hw1, hw2)
        else:
            raise AssertionError(f'Unknown reloc kind {kind}')
    return bytes(buf)


class TestPtpRemoteUnicorn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock_path = _find_stock_bin()
        if stock_path is None:
            raise unittest.SkipTest('Z_30_0120.bin not found locally')
        cls.eg_bytes = extract_eg(stock_path.read_bytes())
        cls.resident = pr.minimal_resident(0x6926A9DF, cls.eg_bytes)
        cls.patch = pr.build_patch(cls.eg_bytes, cls.resident)
        cls.blob = card.pack(cls.patch)

    def _make_emu(self, tail_base=0xD0040000, *, dev_present=True, prev_handler=0):
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        eg_size = ((len(self.eg_bytes) + 0xFFF) // 0x1000) * 0x1000
        mu.mem_map(0x10020000, eg_size)
        mu.mem_write(0x10020000, self.eg_bytes)
        mu.mem_map(0xC1800000, 0x00C00000)  # stock RAM + input ring
        mu.mem_map(0xC8000000, 0x00040000)  # stack + scratch + PTP buffers
        mu.mem_map(tail_base, 0x00020000)  # relocated TEST.PAT tail

        relocated = _relocate_tail(self.patch, tail_base)
        mu.mem_write(tail_base, relocated)

        # Populate input ring slot 4 (write_idx=5 -> latest=4) with realistic idle frame
        mu.mem_write(pr.INPUT_RING_IDX_ADDR, bytes([5, 4, 0, 0]))
        slot = bytearray(pr.INPUT_RING_STRIDE)
        struct.pack_into('<I', slot, 0x00, pr.DEFAULT_SOURCE)
        struct.pack_into('<5I', slot, 0x04, pr.DEFAULT_HOLD_G0, pr.DEFAULT_HOLD_G0, 0, 0, 0)
        mu.mem_write(pr.INPUT_RING_ADDR + 4 * pr.INPUT_RING_STRIDE, bytes(slot))

        if prev_handler:
            state_addr = 0xC8020000
            mu.mem_write(px.DEBUG_STATE_CELL, struct.pack('<I', state_addr))
            mu.mem_write(state_addr + px.S_EXT_HANDLER, struct.pack('<I', prev_handler))

        env = {
            'dev_present': dev_present,
            'pushed': [],
            'notified': 0,
            'wakes': [],
            'sent_data': None,
            'resp_code': None,
            'misaligned_calls': [],
            'prev_called': [],
            'remote_set_calls': [],
            'remote_enter_calls': 0,
            'touch_pushed': [],
            'rtc_ms': 0x00000001_FFFFF000,
            'shutdown_calls': 0,
            'call_order': [],
        }

        DATA_BUF = 0xC8030000
        STUB_PREV = 0xC8038000
        if prev_handler == (STUB_PREV | 1):
            pass

        def hook_code(uc, address, size, user_data):
            sp = uc.reg_read(UC_ARM_REG_SP)
            if address in (
                cl.MEMSET,
                cl.SET_PATH,
                cl.OPEN,
                cl.CLOSE,
                cl.FD_CLOSE,
                px.DATA_BUFFER,
                px.CACHE_CLEAN,
                px.SEND_DATA,
                px.RESPOND,
                pr.INPUT_PUSH,
                pr.INPUT_NOTIFY,
                pr.UI_WAKE_HANDLE,
                pr.UI_WAKE_SET,
                pr.REMOTE_SET,
                pr.REMOTE_ENTER,
                pr.TOUCH_PUSH,
                pr.RTC_GET_MS,
                pr.SHUTDOWN_DISPATCH,
            ):
                if (sp & 7) != 0:
                    env['misaligned_calls'].append((hex(address), hex(sp)))

            if address == cl.MEMSET:
                dst = uc.reg_read(UC_ARM_REG_R0)
                length = uc.reg_read(UC_ARM_REG_R1)
                uc.mem_write(dst, b'\x00' * length)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == cl.SET_PATH:
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == cl.OPEN:
                uc.reg_write(UC_ARM_REG_R0, cl.SUCCESS if env['dev_present'] else 1)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address in (cl.CLOSE, cl.FD_CLOSE, px.CACHE_CLEAN):
                uc.reg_write(UC_ARM_REG_R0, 0)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == px.DATA_CAPACITY:
                uc.reg_write(UC_ARM_REG_R0, ui.SIZE)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == cl.MEMCPY:
                dst = uc.reg_read(UC_ARM_REG_R0)
                src = uc.reg_read(UC_ARM_REG_R1)
                uc.mem_write(dst, bytes(uc.mem_read(src, uc.reg_read(UC_ARM_REG_R2))))
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == px.DATA_BUFFER:
                uc.reg_write(UC_ARM_REG_R0, DATA_BUF)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == px.SEND_DATA:
                buf_ptr = uc.reg_read(UC_ARM_REG_R1)
                length = uc.reg_read(UC_ARM_REG_R2)
                env['sent_data'] = bytes(uc.mem_read(buf_ptr, length))
                uc.reg_write(UC_ARM_REG_R0, 1)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == px.RESPOND:
                env['resp_code'] = uc.reg_read(UC_ARM_REG_R1)
                env['call_order'].append(('respond', env['resp_code']))
                uc.reg_write(UC_ARM_REG_R0, 0)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.INPUT_PUSH:
                msg_ptr = uc.reg_read(UC_ARM_REG_R0)
                env['pushed'].append(bytes(uc.mem_read(msg_ptr, pr.INPUT_RING_STRIDE)))
                uc.reg_write(UC_ARM_REG_R0, 1)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.INPUT_NOTIFY:
                env['notified'] += 1
                uc.reg_write(UC_ARM_REG_R0, 1)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.UI_WAKE_HANDLE:
                uc.reg_write(UC_ARM_REG_R0, 0xAA550001)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.UI_WAKE_SET:
                env['wakes'].append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)))
                uc.reg_write(UC_ARM_REG_R0, 0)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.REMOTE_SET:
                env['remote_set_calls'].append(uc.reg_read(UC_ARM_REG_R0))
                uc.reg_write(UC_ARM_REG_R0, 0)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.REMOTE_ENTER:
                env['remote_enter_calls'] += 1
                uc.reg_write(UC_ARM_REG_R0, 0)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.TOUCH_PUSH:
                pkt_ptr = uc.reg_read(UC_ARM_REG_R0)
                env['touch_pushed'].append(bytes(uc.mem_read(pkt_ptr, pr.TOUCH_PACKET_BYTES)))
                uc.reg_write(UC_ARM_REG_R0, 1)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.RTC_GET_MS:
                now = env['rtc_ms']
                uc.reg_write(UC_ARM_REG_R0, now & 0xFFFFFFFF)
                uc.reg_write(UC_ARM_REG_R1, (now >> 32) & 0xFFFFFFFF)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif address == pr.SHUTDOWN_DISPATCH:
                env['shutdown_calls'] += 1
                env['call_order'].append(('shutdown',))
                uc.reg_write(UC_ARM_REG_R0, 0)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif prev_handler and address == (prev_handler & ~1):
                env['prev_called'].append(uc.reg_read(UC_ARM_REG_R0))
                uc.reg_write(UC_ARM_REG_R0, 0xCAFE0000)
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        mu.hook_add(UC_HOOK_CODE, hook_code)
        return mu, env, tail_base

    def _call(self, mu, fn_addr, r0=0, r1=0, r2=0, r3=0):
        sentinel = 0xC803F000
        mu.reg_write(UC_ARM_REG_SP, 0xC8010000)
        mu.reg_write(UC_ARM_REG_LR, sentinel | 1)
        mu.reg_write(UC_ARM_REG_R0, r0)
        mu.reg_write(UC_ARM_REG_R1, r1)
        mu.reg_write(UC_ARM_REG_R2, r2)
        mu.reg_write(UC_ARM_REG_R3, r3)
        mu.emu_start(fn_addr | 1, sentinel, count=200000)
        return mu.reg_read(UC_ARM_REG_R0)

    def _decode_stock(self, mu, msg_bytes: bytes) -> int:
        msg_addr = 0xC8024000
        out_addr = 0xC8025000
        mu.mem_write(msg_addr, msg_bytes)
        mu.mem_write(out_addr, b'\x00' * 32)
        return self._call(mu, STOCK_DECODER, msg_addr, 0, 0, out_addr)

    def _run_ptp(self, mu, env, handler_fn, params, opcode=pr.OP_REMOTE_INPUT):
        env['pushed'].clear()
        env['notified'] = 0
        env['wakes'].clear()
        env['sent_data'] = None
        env['resp_code'] = None

        rec_ptr = self._call(mu, handler_fn, opcode)
        self.assertNotEqual(rec_ptr, 0)
        (cb_addr,) = struct.unpack('<I', mu.mem_read(rec_ptr + 16, 4))

        cmd_addr = 0xC8028000
        cmd_len = 12 + 4 * len(params)
        cmd_bytes = struct.pack(f'<III{len(params)}I', cmd_len, 1, opcode, *params)
        mu.mem_write(cmd_addr, cmd_bytes)
        self._call(mu, cb_addr, 0, cmd_addr)
        return env['resp_code'], env['sent_data']

    def _check_menu_rules(self, patch, file_open=None):
        self.patch = patch
        mu, _, base = self._make_emu()
        for init in patch.init:
            self.assertEqual(self._call(mu, base + init), 1)
        (edit,) = patch.edits
        mu.mem_write(edit.address, card.relocate(edit.replacement, edit.relocs, base - patch.link_base))
        word = lambda a: int.from_bytes(mu.mem_read(a, 4), 'little')
        state = word(px.DEBUG_STATE_CELL)
        self.assertNotEqual(state, 0)
        mu.mem_write(0xC18CA838, struct.pack('<I', 1))
        # Keep the real dispatcher and the compound sequence condition. Simulate
        # all leaf conditions separately, including rejections after USB.
        leaves = {word(0x109F63AC + i * 4) - 1: i for i in range(0x91) if i != 0x31}
        nested = [0x104BB8B8, 0x104BC884, 0x104BB2F4, 0x104BB308, 0x104BB27A, 0x104BB470, 0x104BC8AE]
        for addr in nested:
            leaves.setdefault(addr, addr)
        blocked = {6, 15, nested[1]}

        def leaf(uc, address, size, data):
            uc.reg_write(UC_ARM_REG_R0, int(leaves[address] in blocked))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for addr in leaves:
            mu.hook_add(UC_HOOK_CODE, leaf, begin=addr, end=addr)

        def check(rule, reason):
            result = self._call(mu, 0x104BACBC, rule)
            self.assertEqual(mu.reg_read(UC_ARM_REG_PC), 0xC803F000)
            self.assertEqual((result, mu.mem_read(0xC181B2FC, 1)[0]), (int(reason != 0x91), reason), hex(rule))

        targets = {2, 3, 8, 10, 0x65, 4, 0x1F, 0x2D, 0x4F, 0x97, 0x32, 0x38, 0x3B}
        for rule in range(0xCF):
            entry = 0x109F67E4 + 8 * rule
            tests = mu.mem_read(word(entry), word(entry + 4) & 0xFFFF)
            reason = next((i for i in tests if i in (6, 15, 0x31)), 0x91)
            check(rule, 0x91 if rule in targets else reason)
        for addr in nested[:1] + nested[2:]:
            blocked.add(leaves[addr])
            check(0x32, 0x31)
            blocked.remove(leaves[addr])
        blocked.add(0x10)
        check(0x97, 0x10)
        blocked.remove(0x10)
        guards = [state + px.S_STATE]
        if file_open is not None:
            guards.append(base + file_open - patch.link_base)
        for guard in guards:
            mu.mem_write(guard, struct.pack('<I', 1))
            check(0x97, 15)
            check(0x65, 6)
            check(0x38, 0x31)
            mu.mem_write(guard, bytes(4))

    def test_remote_menu_rules(self):
        self._check_menu_rules(self.patch)

    def test_patch_has_only_menu_hook_and_valid_pack(self):
        self.assertEqual([edit.address for edit in self.patch.edits], [0x104BACE0])
        self.assertEqual(len(self.patch.init), 2)
        parsed = card.parse(self.blob)
        self.assertEqual(parsed.resident_id, 0x6926A9DF)
        self.assertEqual([edit.address for edit in parsed.edits], [0x104BACE0])
        self.assertEqual(parsed.edits[0].expected, bytes.fromhex('58f83610 0d5d 912d'))

    def test_playback_lcd_frame(self):
        mu, env, base = self._make_emu()
        for init in self.patch.init:
            self.assertEqual(self._call(mu, base + init), 1)

        def word(address):
            return struct.unpack('<I', mu.mem_read(address, 4))[0]

        handler = word(word(px.DEBUG_STATE_CELL) + px.S_EXT_HANDLER)
        mu.mem_map(0x20144000, 4096)
        mu.mem_map(0xC8040000, 0x180000)
        mu.mem_map(0xD1000000, 0x180000)
        mu.mem_map(0xEDA33000, 0xB0000)
        mu.mem_write(ui.UI_CANVAS_PTR_ADDR, struct.pack('<I', 0xD1000000))
        planes = b'Y' * ui.PLANE_SIZE + b'C' * ui.PLANE_SIZE
        mu.mem_write(0xEDA33000, planes)

        def reg(off, value):
            mu.mem_write(ui.LCD_VIDEO + off, struct.pack('<I', value))

        def frame(params=(ui.PLAYBACK,)):
            return self._run_ptp(mu, env, handler, params, ui.OP)

        for off, value in [
            (0, 0x300100),
            (4, 480 << 16 | 720),
            (16, 0xEDA33000),
            (32, 0xEDA87600),
            (64, 720),
            (80, 720),
        ]:
            reg(off, value)
        self.assertEqual(frame(), (px.OK, planes))
        self.assertEqual(frame(()), (px.OK, bytes(ui.SIZE)))
        for off, value in [(0, 0x300104), (64, 768), (96, 3 << 8), (16, 0), (32, 0)]:
            original = word(ui.LCD_VIDEO + off)
            reg(off, value)
            self.assertEqual(frame(), (px.OK, bytes(ui.SIZE)))
            reg(off, original)
        env['dev_present'] = False
        self.assertEqual(frame()[0], px.GENERAL_ERROR)

    def test_graphics_selectors(self):
        mu, env, base = self._make_emu()
        for init in self.patch.init:
            self.assertEqual(self._call(mu, base + init), 1)

        def word(address):
            return struct.unpack('<I', mu.mem_read(address, 4))[0]

        handler = word(word(px.DEBUG_STATE_CELL) + px.S_EXT_HANDLER)
        mu.mem_map(0x20145000, 0x3000)
        mu.mem_map(0xC8040000, 0x180000)
        mu.mem_map(0xD1000000, 0x200000)

        def write(address, value):
            mu.mem_write(address, struct.pack('<I', value))

        def region(gr, slot, w, h, x, y, address):
            write(gr + 0x200, 0x30016)
            write(gr + 0x204, 480 << 16 | 720)
            write(gr + 0x5C0, 1 << slot)
            reg = gr + 4 * slot
            write(reg + 0x400, h << 16 | w)
            write(reg + (0x47C if slot else 0x440), address)
            write(reg + 0x4C0, address + 2 * w * h)
            write(reg + 0x500, 2 * w)
            write(reg + 0x540, w)
            write(reg + 0x580, y << 16 | x)
            pixels = bytes([16, 235, 128, 128]) * (w * h // 2) + bytes([255]) * w * h
            mu.mem_write(address, pixels)
            return struct.pack('<4H', w, h, x, y) + pixels

        def read(selector):
            return self._run_ptp(mu, env, handler, [selector], ui.OP)

        def header(a, b):
            return struct.pack('<4I', ui.GR_MAGIC, a, b, 0x2130)

        write(0x20145480, 0x2130)
        a, b = ui.LCD_GR0, ui.LCD_GR1
        lower = region(a, 0, 720, 480, 0, 0, 0xD1000000)
        self.assertEqual(read(ui.GR1), (px.OK, header(0, 0)))
        upper = region(b, 5, 48, 42, 204, 180, 0xD1100000)
        self.assertEqual(read(ui.GR0), (px.OK, header(1, 0) + lower))
        self.assertEqual(read(ui.GR1), (px.OK, header(0, 32) + upper))
        self.assertEqual(read(ui.GRAPHICS), (px.OK, header(1, 32) + lower + upper))
        for offset, value in [(0x440, 0), (0x440, 0xFFFFFFFF), (0x4C0, 0), (0x580, 1), (0x200, 0), (0x500, 1444)]:
            original = word(a + offset)
            write(a + offset, value)
            self.assertEqual(read(ui.GRAPHICS)[0], px.GENERAL_ERROR)
            write(a + offset, original)
        region(b, 0, 720, 480, 0, 0, 0xD1100000)
        self.assertEqual(read(ui.GRAPHICS)[0], px.GENERAL_ERROR)
        env['dev_present'] = False
        self.assertEqual(read(ui.GR0)[0], px.GENERAL_ERROR)

    def test_install_and_chaining(self):
        prev_stub = 0xC8038000 | 1
        mu, env, base = self._make_emu(prev_handler=prev_stub)
        install_fn = base + self.patch.init[0]
        ret = self._call(mu, install_fn)
        self.assertEqual(ret, 1)

        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))
        self.assertNotEqual(handler_fn, prev_stub)

        self.assertEqual(self._call(mu, base + self.patch.init[1]), 1)
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))
        frame = self._call(mu, handler_fn, 0x9FFD)
        self.assertEqual(struct.unpack('<I', mu.mem_read(frame, 4))[0], 0x9FFD)

        # Our opcode resolves to our record
        rec = self._call(mu, handler_fn, pr.OP_REMOTE_INPUT)
        (op,) = struct.unpack('<I', mu.mem_read(rec, 4))
        self.assertEqual(op, pr.OP_REMOTE_INPUT)

        # Unknown opcode chains to previous handler (e.g. 0x9FFA Core API)
        chained = self._call(mu, handler_fn, 0x9FFA)
        self.assertEqual(chained, 0xCAFE0000)
        self.assertEqual(env['prev_called'], [0x9FFA])

    def test_dev_gate_and_invalid_actions(self):
        mu, env, base = self._make_emu(dev_present=False)
        self._call(mu, base + self.patch.init[0])
        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))

        code, data = self._run_ptp(mu, env, handler_fn, (1, pr.ACTION_IDS['ok']))
        self.assertEqual(code, px.GENERAL_ERROR)
        self.assertIsNone(data)
        self.assertEqual(len(env['pushed']), 0)

        env['dev_present'] = True
        code, data = self._run_ptp(mu, env, handler_fn, (0, 0))
        self.assertEqual((code, data), (px.OK, struct.pack('<2I', pr.REMOTE_MAGIC, pr.REMOTE_ABI)))
        self.assertFalse(env['pushed'] or env['wakes'])
        for bad_id in (0, len(pr.ACTIONS) + 1, 99):
            code, data = self._run_ptp(mu, env, handler_fn, (2, bad_id))
            self.assertEqual(code, px.INVALID_PARAMETER)
            self.assertEqual(len(env['pushed']), 0)
        self.assertEqual(env['misaligned_calls'], [])

    def test_all_actions_decode_via_stock_decoder_and_dedup_seq(self):
        mu, env, base = self._make_emu(dev_present=True)
        self._call(mu, base + self.patch.init[0])
        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))

        for seq, (name, kind, _off, _val, expected_action) in enumerate(pr.ACTIONS, start=1):
            action_id = pr.ACTION_IDS[name]
            code, data = self._run_ptp(mu, env, handler_fn, (seq, action_id))
            self.assertEqual(code, px.OK, f'action {name} failed')
            result, synth_bits = struct.unpack('<2I', data)
            self.assertEqual(result, pr.RESULT_APPLIED, name)

            if kind == pr.KIND_BUTTON:
                self.assertEqual(synth_bits, 3, name)
                self.assertEqual(len(env['pushed']), 2, name)
                self.assertEqual(env['notified'], 2, name)
                self.assertEqual(env['wakes'], [(0xAA550001, pr.UI_WAKE_BIT)] * 2, name)
                # Verify source and 0x200 always-on bit preserved in both frames
                for frame in env['pushed']:
                    src, g0_down = struct.unpack_from('<II', frame, 0)
                    self.assertEqual(src, pr.DEFAULT_SOURCE, name)
                    self.assertTrue(g0_down & pr.DEFAULT_HOLD_G0, name)
            else:
                self.assertEqual(synth_bits, 1, name)
                self.assertEqual(len(env['pushed']), 1, name)
                self.assertEqual(env['notified'], 1, name)
                self.assertEqual(env['wakes'], [(0xAA550001, pr.UI_WAKE_BIT)], name)

            decoded = self._decode_stock(mu, env['pushed'][0])
            self.assertEqual(decoded, expected_action, f'{name}: decoded {decoded:#x} != {expected_action:#x}')

        # Repeat the last seq -> must be deduplicated without injecting
        last_seq = len(pr.ACTIONS)
        code, data = self._run_ptp(mu, env, handler_fn, (last_seq, pr.ACTION_IDS['ok']))
        self.assertEqual(code, px.OK)
        self.assertEqual(struct.unpack('<2I', data), (pr.RESULT_DUPLICATE, 0))
        self.assertEqual(len(env['pushed']), 0)
        self.assertEqual(env['misaligned_calls'], [])

    def test_set_remote_mode_0x9ffe_dev_gate_and_modes(self):
        mu, env, base = self._make_emu(dev_present=False)
        self._call(mu, base + self.patch.init[0])
        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))

        # Gated by WL.DEV
        code, _ = self._run_ptp(mu, env, handler_fn, (1,), opcode=pr.OP_SET_REMOTE_MODE)
        self.assertEqual(code, px.GENERAL_ERROR)
        self.assertEqual(env['remote_set_calls'], [])
        self.assertEqual(env['remote_enter_calls'], 0)

        env['dev_present'] = True
        # Missing param or mode > 2 rejected
        code, _ = self._run_ptp(mu, env, handler_fn, (), opcode=pr.OP_SET_REMOTE_MODE)
        self.assertEqual(code, px.INVALID_PARAMETER)
        code, _ = self._run_ptp(mu, env, handler_fn, (3,), opcode=pr.OP_SET_REMOTE_MODE)
        self.assertEqual(code, px.INVALID_PARAMETER)

        # mode=1 sets flag, mode=0 clears flag, mode=2 invokes stock enter handler
        code, _ = self._run_ptp(mu, env, handler_fn, (1,), opcode=pr.OP_SET_REMOTE_MODE)
        self.assertEqual(code, px.OK)
        code, _ = self._run_ptp(mu, env, handler_fn, (0,), opcode=pr.OP_SET_REMOTE_MODE)
        self.assertEqual(code, px.OK)
        code, _ = self._run_ptp(mu, env, handler_fn, (2,), opcode=pr.OP_SET_REMOTE_MODE)
        self.assertEqual(code, px.OK)

        self.assertEqual(env['remote_set_calls'], [1, 0])
        self.assertEqual(env['remote_enter_calls'], 1)
        self.assertEqual(env['misaligned_calls'], [])

    def test_remote_touch_0x9fff_packet_bounds_and_dedup(self):
        mu, env, base = self._make_emu(dev_present=False)
        self._call(mu, base + self.patch.init[0])
        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))

        xy = (155 << 16) | 680
        # Gated by WL.DEV
        code, data = self._run_ptp(mu, env, handler_fn, (1, xy, 1), opcode=pr.OP_REMOTE_TOUCH)
        self.assertEqual(code, px.GENERAL_ERROR)
        self.assertIsNone(data)
        self.assertEqual(env['touch_pushed'], [])

        env['dev_present'] = True
        # Out-of-bounds x/y or bad contact rejected
        for bad_params in ((2, (100 << 16) | 720, 1), (2, (480 << 16) | 100, 1), (2, xy, 2), (2, xy)):
            code, _ = self._run_ptp(mu, env, handler_fn, bad_params, opcode=pr.OP_REMOTE_TOUCH)
            self.assertEqual(code, px.INVALID_PARAMETER)

        # Valid press (contact=1) then release (contact=0)
        code, data = self._run_ptp(mu, env, handler_fn, (10, xy, 1), opcode=pr.OP_REMOTE_TOUCH)
        self.assertEqual(code, px.OK)
        self.assertEqual(struct.unpack('<2I', data), (pr.RESULT_APPLIED, 1))
        self.assertEqual(env['wakes'], [(0xAA550001, pr.UI_WAKE_BIT)])

        code, data = self._run_ptp(mu, env, handler_fn, (11, xy, 0), opcode=pr.OP_REMOTE_TOUCH)
        self.assertEqual(code, px.OK)
        self.assertEqual(struct.unpack('<2I', data), (pr.RESULT_APPLIED, 1))

        self.assertEqual(len(env['touch_pushed']), 2)
        for pkt, expected_contact in zip(env['touch_pushed'], (1, 0)):
            self.assertEqual(struct.unpack_from('<I', pkt, 0)[0], 1)
            self.assertEqual(pkt[8], expected_contact)
            self.assertEqual(pkt[9], 1)
            self.assertEqual(struct.unpack_from('<2H', pkt, 0x12), (680, 155))

        # Duplicate seq=11 ignored
        code, data = self._run_ptp(mu, env, handler_fn, (11, xy, 0), opcode=pr.OP_REMOTE_TOUCH)
        self.assertEqual(code, px.OK)
        self.assertEqual(struct.unpack('<2I', data), (pr.RESULT_DUPLICATE, 0))
        self.assertEqual(len(env['touch_pushed']), 2)
        self.assertEqual(env['misaligned_calls'], [])

    def test_remote_input_skips_touch_packets_in_shared_ring(self):
        mu, env, base = self._make_emu(dev_present=True)
        self._call(mu, base + self.patch.init[0])
        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))

        # Case 1: slot 0 has a real button packet with a custom hold bit (0x240),
        # while slots 1..2 are TOUCH_PUSH packets ([0] == 1, zeroed body), idx = 3.
        btn_slot = bytearray(pr.INPUT_RING_STRIDE)
        struct.pack_into('<II', btn_slot, 0, pr.DEFAULT_SOURCE, pr.DEFAULT_HOLD_G0 | 0x40)
        touch_slot = bytearray(pr.INPUT_RING_STRIDE)
        struct.pack_into('<I', touch_slot, 0, 1)
        touch_slot[8] = 0
        touch_slot[9] = 1
        mu.mem_write(pr.INPUT_RING_ADDR + 0 * pr.INPUT_RING_STRIDE, bytes(btn_slot))
        mu.mem_write(pr.INPUT_RING_ADDR + 1 * pr.INPUT_RING_STRIDE, bytes(touch_slot))
        mu.mem_write(pr.INPUT_RING_ADDR + 2 * pr.INPUT_RING_STRIDE, bytes(touch_slot))
        mu.mem_write(pr.INPUT_RING_IDX_ADDR, bytes([3]))

        code, data = self._run_ptp(mu, env, handler_fn, (100, pr.ACTION_IDS['right']))
        self.assertEqual(code, px.OK)
        self.assertEqual(struct.unpack('<2I', data), (pr.RESULT_APPLIED, 3))
        self.assertEqual(len(env['pushed']), 2)
        src, g0_down = struct.unpack_from('<II', env['pushed'][0], 0)
        self.assertEqual(src, pr.DEFAULT_SOURCE)
        self.assertEqual(g0_down & 0x240, 0x240)
        self.assertEqual(self._decode_stock(mu, env['pushed'][0]), 0x02)

        # Case 2: all 16 ring slots are TOUCH_PUSH packets ([0] == 1) -> must fall back to DEFAULT_SOURCE.
        for idx in range(16):
            mu.mem_write(pr.INPUT_RING_ADDR + idx * pr.INPUT_RING_STRIDE, bytes(touch_slot))
        mu.mem_write(pr.INPUT_RING_IDX_ADDR, bytes([5]))

        code, data = self._run_ptp(mu, env, handler_fn, (101, pr.ACTION_IDS['ok']))
        self.assertEqual(code, px.OK)
        self.assertEqual(struct.unpack('<2I', data), (pr.RESULT_APPLIED, 3))
        self.assertEqual(len(env['pushed']), 2)
        src, g0_down = struct.unpack_from('<II', env['pushed'][0], 0)
        self.assertEqual(src, pr.DEFAULT_SOURCE)
        self.assertEqual(g0_down & pr.DEFAULT_HOLD_G0, pr.DEFAULT_HOLD_G0)
        self.assertEqual(self._decode_stock(mu, env['pushed'][0]), 0x1B)
        self.assertEqual(env['misaligned_calls'], [])

    def test_soft_reboot_0x9ff0_volatile_ram_wake_and_order(self):
        mu, env, base = self._make_emu(dev_present=False)
        self._call(mu, base + self.patch.init[0])
        (state_ptr,) = struct.unpack('<I', mu.mem_read(px.DEBUG_STATE_CELL, 4))
        (handler_fn,) = struct.unpack('<I', mu.mem_read(state_ptr + px.S_EXT_HANDLER, 4))

        # Gated by WL.DEV -> must not touch wake RAM or dispatch shutdown
        code, _ = self._run_ptp(mu, env, handler_fn, (8,), opcode=pr.OP_SOFT_REBOOT)
        self.assertEqual(code, px.GENERAL_ERROR)
        self.assertEqual(env['shutdown_calls'], 0)
        self.assertEqual(mu.mem_read(pr.WAKE_RAM_STRUCT + 4, 1)[0], 0)

        env['dev_present'] = True
        # Out-of-range delay_sec or missing param rejected cleanly
        for bad in ((), (0,), (7,), (31,), (999,)):
            code, _ = self._run_ptp(mu, env, handler_fn, bad, opcode=pr.OP_SOFT_REBOOT)
            self.assertEqual(code, px.INVALID_PARAMETER, bad)
            self.assertEqual(env['shutdown_calls'], 0)

        # Valid 8-second soft reboot with 32-bit carry rollover in 64-bit ms timestamp
        env['call_order'].clear()
        code, _ = self._run_ptp(mu, env, handler_fn, (8,), opcode=pr.OP_SOFT_REBOOT)
        self.assertEqual(code, px.OK)
        self.assertEqual(env['shutdown_calls'], 1)
        # Must respond OK to USB host BEFORE dispatching shutdown
        self.assertEqual(env['call_order'], [('respond', px.OK), ('shutdown',)])
        # Verify volatile DDR RAM wake struct written with 64-bit carry
        self.assertEqual(mu.mem_read(pr.WAKE_RAM_STRUCT + 4, 1)[0], 1)
        (wake_ms,) = struct.unpack('<Q', mu.mem_read(pr.WAKE_RAM_STRUCT + 0x20, 8))
        self.assertEqual(wake_ms, env['rtc_ms'] + 8000)
        self.assertEqual(env['misaligned_calls'], [])


if __name__ == '__main__':
    unittest.main()
