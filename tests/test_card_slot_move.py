# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from z30_extensions import card


def put(directory, name, content):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(content)


class MoveSlotFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'Z30' / 'LUT'

    def names(self):
        return sorted(p.name for p in self.root.iterdir())

    def read(self, name):
        return (self.root / name).read_bytes()

    def test_moves_to_an_empty_slot_and_renames_legacy_to_canonical(self):
        put(self.root, 'LUT5.YF4', b'A')
        self.assertFalse(card.move_slot_file(self.root, card.lut_candidates, 5, 7))
        self.assertEqual((self.names(), self.read('LUT07.YF4')), (['LUT07.YF4'], b'A'))

    def test_swaps_two_slots_by_renaming_only(self):
        put(self.root, 'LUT03.YF4', b'A' * 5000)
        put(self.root, 'LUT12.YF4', b'B')
        self.assertTrue(card.move_slot_file(self.root, card.lut_candidates, 3, 12))
        self.assertEqual((self.read('LUT03.YF4'), self.read('LUT12.YF4')), (b'B', b'A' * 5000))
        self.assertEqual(len(self.names()), 2)  # 没有留下临时文件

    def test_swaps_on_a_full_card(self):
        for n in range(1, 17):
            put(self.root, f'LUT{n:02d}.YF4', bytes([n]))
        card.move_slot_file(self.root, card.lut_candidates, 1, 16)
        self.assertEqual((self.read('LUT01.YF4'), self.read('LUT16.YF4')), (b'\x10', b'\x01'))

    def test_cloud_color_names(self):
        root = self.root.parent / 'NP3'
        put(root, 'B1.YF4', b'A')
        put(root, 'C2.YF4', b'B')
        self.assertTrue(card.move_slot_file(root, card.np3_candidates, 1, 2))
        self.assertEqual(
            (sorted(p.name for p in root.iterdir()), (root / 'B01.YF4').read_bytes()), (['B01.YF4', 'B02.YF4'], b'B')
        )

    def test_refuses_an_empty_source_or_a_slot_with_two_files(self):
        put(self.root, 'LUT01.YF4', b'new')
        put(self.root, 'LUT1.YF4', b'legacy')
        put(self.root, 'LUT03.YF4', b'A')
        with self.assertRaisesRegex(ValueError, 'slot 7 is empty'):
            card.move_slot_file(self.root, card.lut_candidates, 7, 3)
        with self.assertRaisesRegex(ValueError, 'slot 1 has 2 files'):
            card.move_slot_file(self.root, card.lut_candidates, 1, 3)
        self.assertEqual(self.read('LUT03.YF4'), b'A')  # 什么都没动

    def test_rolls_back_when_a_swap_step_fails(self):
        put(self.root, 'LUT03.YF4', b'A')
        put(self.root, 'LUT05.YF4', b'B')
        real_rename = Path.rename

        def fail_first(self_, target, failing):
            # 目标文件名在 FAILING 里的第一次改名失败，之后放行
            if failing and Path(target).name in failing:
                failing.clear()
                raise PermissionError(13, 'denied')
            return real_rename(self_, target)

        for name in ('LUT03.YF4', 'LUT05.YF4'):  # 第 ② 步失败 / 第 ③ 步失败
            failing = {name}
            with patch.object(Path, 'rename', lambda p, t: fail_first(p, t, failing)):
                with self.assertRaises(PermissionError):
                    card.move_slot_file(self.root, card.lut_candidates, 3, 5)
            self.assertEqual((self.read('LUT03.YF4'), self.read('LUT05.YF4')), (b'A', b'B'))
            self.assertEqual(self.names(), ['LUT03.YF4', 'LUT05.YF4'])

    def test_gives_up_when_the_rollback_fails_and_recovers_next_time(self):
        put(self.root, 'LUT03.YF4', b'A')
        put(self.root, 'LUT05.YF4', b'B')
        real_rename = Path.rename

        def never_to(name, path, target):
            if Path(target).name == name:
                raise PermissionError(13, 'denied')
            return real_rename(path, target)

        with patch.object(Path, 'rename', lambda p, t: never_to('LUT05.YF4', p, t)):
            with self.assertRaises(card.MoveStuck):
                card.move_slot_file(self.root, card.lut_candidates, 3, 5)
        # 不再动任何文件：槽 3 是 B，临时名下是 A，槽 5 空
        self.assertEqual((self.read('LUT03.YF4'), self.read('WLMV0305.TMP')), (b'B', b'A'))
        # 下一次移动（哪怕本身无效）的开头把它收回来：完成那次交换
        with self.assertRaises(ValueError):
            card.move_slot_file(self.root, card.lut_candidates, 8, 9)
        self.assertEqual((self.read('LUT03.YF4'), self.read('LUT05.YF4')), (b'B', b'A'))
        self.assertEqual(self.names(), ['LUT03.YF4', 'LUT05.YF4'])

    def test_recovered_swap_refreshes_both_previews_before_an_unrelated_move(self):
        from z30_extensions.host import color_previews

        put(self.root, 'WLMV0305.TMP', b'A')
        put(self.root, 'LUT03.YF4', b'B')
        put(self.root, 'LUT03.PNG', b'A')
        put(self.root, 'LUT05.PNG', b'B')
        put(self.root, 'LUT08.YF4', b'C')
        with patch.object(color_previews, 'render', side_effect=lambda path: path.read_bytes()):
            card.move_slot_file(self.root, card.lut_candidates, 8, 9)
        self.assertEqual((self.read('LUT03.PNG'), self.read('LUT05.PNG'), self.read('LUT09.PNG')), (b'B', b'A', b'C'))

    def test_recovers_the_move_an_earlier_crash_left_behind(self):
        # 第 ② 步之前中断：槽 3 空、临时名下是 A → 撤销
        put(self.root, 'WLMV0305.TMP', b'A')
        put(self.root, 'LUT05.YF4', b'B')
        with self.assertRaises(ValueError):  # 本次移动本身无效，但收回已生效
            card.move_slot_file(self.root, card.lut_candidates, 8, 9)
        self.assertEqual((self.read('LUT03.YF4'), self.read('LUT05.YF4')), (b'A', b'B'))
        # 第 ③ 步之前中断：槽 3 是 B、槽 5 空 → 完成
        for p in self.root.iterdir():
            p.unlink()
        put(self.root, 'WLMV0305.TMP', b'A')
        put(self.root, 'LUT03.YF4', b'B')
        with self.assertRaises(ValueError):
            card.move_slot_file(self.root, card.lut_candidates, 8, 9)
        self.assertEqual((self.read('LUT03.YF4'), self.read('LUT05.YF4')), (b'B', b'A'))
        # 两个槽位都有文件：停下，不动
        put(self.root, 'WLMV0305.TMP', b'X')
        with self.assertRaises(card.MoveStuck):
            card.move_slot_file(self.root, card.lut_candidates, 8, 9)
        self.assertEqual(self.names(), ['LUT03.YF4', 'LUT05.YF4', 'WLMV0305.TMP'])
        # 不是本程序留下的临时名：忽略
        for p in self.root.iterdir():
            p.unlink()
        put(self.root, 'WLMV9900.TMP', b'junk')
        put(self.root, 'LUT08.YF4', b'J')
        self.assertFalse(card.move_slot_file(self.root, card.lut_candidates, 8, 9))
        self.assertEqual(self.names(), ['LUT09.YF4', 'WLMV9900.TMP'])
