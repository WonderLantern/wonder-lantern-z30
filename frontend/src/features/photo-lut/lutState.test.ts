// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LUT 槽位纯函数（Issue #81 语义替代）：起始槽位、写入目标、越界判定与
   范围折叠文案。 */
import { expect, test } from 'vitest';
import { firstFreeLutSlot, foldRange, lutOverflow, writeTargets } from './lutState';

test('firstFreeLutSlot：起始槽位取第一个空闲槽', () => {
  expect(firstFreeLutSlot([{ slot: 1, exists: true }, { slot: 2, exists: false }])).toBe(2);
  expect(firstFreeLutSlot([])).toBe(1);
});

test('槽位与项目按 slot = 起始 + i 依次推进', () => {
  expect(writeTargets(2, [{ id: 'a' }, { id: 'b' }], 'E:\\Z30\\LUT')).toEqual([
    'E:\\Z30\\LUT\\LUT02.YF4',
    'E:\\Z30\\LUT\\LUT03.YF4',
  ]);
});

test('17 个预设从 LUT02 起越界：lutOverflow 为真', () => {
  expect(lutOverflow(2, 17)).toBe(true);
  expect(lutOverflow(2, 15)).toBe(false);
});

test('范围折叠文案', () => {
  expect(foldRange(2, 1)).toBe('LUT02');
  expect(foldRange(2, 2)).toBe('LUT02–03');
});
