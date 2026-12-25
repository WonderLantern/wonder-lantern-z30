// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* applyLutToPixels 的强度混合（目检三轮新增）：strength ∈ [0,1]，
   输出 = 原图 + (全强度 LUT 结果 − 原图) × strength。 */
import { expect, test } from 'vitest';
import { applyLutToPixels, type PixSrc, type PvGrid } from './pv';

const src: PixSrc = { w: 1, h: 1, data: new Uint8ClampedArray([10, 20, 30, 255]) };
const grid: PvGrid = { grid: new Float32Array([200, 200, 200]), n: 1 };

test('strength=1 输出全强度 LUT 结果', () => {
  expect([...applyLutToPixels(src, grid, 1)]).toEqual([200, 200, 200, 255]);
});

test('strength=0.5 输出原图与全强度结果的中点（逐通道）', () => {
  // (10+200)/2=105、(20+200)/2=110、(30+200)/2=115；alpha 不混合
  expect([...applyLutToPixels(src, grid, 0.5)]).toEqual([105, 110, 115, 255]);
});

test('strength=0 输出原图，默认参数等价全强度', () => {
  expect([...applyLutToPixels(src, grid, 0)]).toEqual([10, 20, 30, 255]);
  expect([...applyLutToPixels(src, grid)]).toEqual([200, 200, 200, 255]);
});

test('无网格时任何强度都返回原图副本', () => {
  const out = applyLutToPixels(src, null, 0.3);
  expect([...out]).toEqual([10, 20, 30, 255]);
  expect(out).not.toBe(src.data);
});
