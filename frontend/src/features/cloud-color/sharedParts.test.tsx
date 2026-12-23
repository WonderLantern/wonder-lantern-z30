// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 共享部件在云创模式下的泛化测试（Task 1–4 共用此文件）：两页皮肤底座的
   类名映射、槽位折叠前缀；后续任务在此追加共享组件的云创形态用例。
   照片 LUT 页自身的回归由 photo-lut 目录既有测试保证（本文件不改其断言）。 */
import { skinCls } from '../photo-lut/pageSkin';
import { foldSlots } from '../photo-lut/lutState';

test('skinCls：命名空间缺省原样返回（照片 LUT 页 DOM 不变）', () => {
  expect(skinCls(undefined, 'ss-cell new dragging')).toBe('ss-cell new dragging');
  expect(skinCls(undefined, 'panel pv')).toBe('panel pv');
});

test('skinCls：np3 把 lut-* 换 np3-*、ss-* 换 np3-ss-*、预览卡根类换 np3-pv，其余类不动', () => {
  expect(skinCls('np3', 'lut-tile on lut-focus')).toBe('np3-tile on np3-focus');
  expect(skinCls('np3', 'ss-cell new')).toBe('np3-ss-cell new');
  expect(skinCls('np3', 'panel pv')).toBe('panel np3-pv');
  expect(skinCls('np3', 'pv-cwrap btn sm faint mt')).toBe('pv-cwrap btn sm faint mt');
});

test('foldSlots：第三参指定槽位前缀（云创页 B），缺省仍是 LUT', () => {
  expect(foldSlots([1, 3, 4], 'zh', 'B')).toBe('B01、B03–04');
  // 区间右侧不带前缀，与照片 LUT 页现状一致（lutState.test 冻结 LUT01–03 形态）
  expect(foldSlots([1, 2], 'en', 'B')).toBe('B01–02');
  expect(foldSlots([1, 2], 'zh')).toBe('LUT01–02');
});
