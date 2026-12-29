// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* applyLutToPixels 的强度混合（目检三轮新增）：strength ∈ [0,1]，
   输出 = 原图 + (全强度 LUT 结果 − 原图) × strength。
   cropSmall 的盒式面积平均：缩小输出混合覆盖率加权的源像素，
   不再是最近邻的纯抽点。 */
import { expect, test } from 'vitest';
import { applyLutToPixels, cropSmall, type PixSrc, type PvGrid } from './pv';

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

test('cropSmall：2×2 缩到 1×1 输出整图面积平均', () => {
  const quad: PixSrc = {
    w: 2,
    h: 2,
    data: new Uint8ClampedArray([10, 20, 30, 255, 20, 40, 60, 255, 30, 60, 90, 255, 40, 80, 120, 255]),
  };
  const out = cropSmall(quad, 1, 1);
  expect(out.w).toBe(1);
  expect(out.h).toBe(1);
  // 四像素逐通道平均：(10+20+30+40)/4=25、(20+40+60+80)/4=50、(30+60+90+120)/4=75
  expect([...out.data]).toEqual([25, 50, 75, 255]);
});

test('cropSmall：跨黑白边界的窗口输出覆盖率加权的过渡灰，而非纯黑/纯白抽点', () => {
  // 5×4（col0-2 黑、col3-4 白）→ 4×2（s=0.8，非整比例且窗口不对齐源边界）：
  // x=2 的窗口 [2.5,3.75) 以覆盖率 0.5:0.75 跨 col2/col3 边界，
  // 盒式平均 = 255×0.75/1.25 = 153；最近邻 floor(2.5)=2 会输出纯黑。
  const data = new Uint8ClampedArray(5 * 4 * 4);
  for (let y = 0; y < 4; y++) {
    for (let x = 0; x < 5; x++) {
      const v = x < 3 ? 0 : 255;
      const o = (y * 5 + x) * 4;
      data[o] = v;
      data[o + 1] = v;
      data[o + 2] = v;
      data[o + 3] = 255;
    }
  }
  const out = cropSmall({ w: 5, h: 4, data }, 4, 2);
  expect(out.w).toBe(4);
  expect(out.h).toBe(2);
  const px = (x: number, y: number): number[] => [...out.data.subarray((y * 4 + x) * 4, (y * 4 + x) * 4 + 4)];
  expect(px(0, 0)).toEqual([0, 0, 0, 255]);
  expect(px(1, 0)).toEqual([0, 0, 0, 255]);
  expect(px(2, 0)).toEqual([153, 153, 153, 255]);
  expect(px(2, 1)).toEqual([153, 153, 153, 255]);
  expect(px(3, 1)).toEqual([255, 255, 255, 255]);
});
