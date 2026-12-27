// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* slotShift 纯几何层测试：jsdom 无布局，offset 用 Object.defineProperty 注入；
   matchMedia 桩照 App.test.tsx 的模式（用后恢复）。本仓未装 jest-dom，
   断言全部用原生比较（toEqual / toBe）。 */
import { expect, test, vi } from 'vitest';
import {
  cardPreviewTargets,
  cardSlotMid,
  dropStartDelta,
  invertDeltas,
  previewDeltas,
  previewTargets,
  prefersReducedMotion,
  readSlotLayout,
} from './slotShift';

const q = (...pairs: readonly [string, number][]): { id: string; slot: number }[] =>
  pairs.map(([id, slot]) => ({ id, slot }));

const pos = (x: number, y: number): { x: number; y: number } => ({ x, y });

/** 建一个格子（壳 div[data-slot] > 视觉格 div[data-mid]，嵌套两层，与组件 DOM 同
    构；jsdom 无布局，offset 注入壳与视觉格两层——真实 DOM 里视觉格填满壳、offset
    一致），mid/slot 传 null 表示不带该属性。有 mid 返回视觉格（readSlotLayout 的
    byMember.el），无 mid 返回壳（bySlot.el）。 */
function addCell(
  container: HTMLElement,
  mid: string | null,
  slot: number | null,
  x: number,
  y: number,
): HTMLElement {
  const shell = document.createElement('div');
  if (slot !== null) shell.setAttribute('data-slot', String(slot));
  const face = document.createElement('div');
  if (mid !== null) face.setAttribute('data-mid', mid);
  shell.appendChild(face);
  for (const el of [shell, face]) {
    Object.defineProperty(el, 'offsetLeft', { value: x });
    Object.defineProperty(el, 'offsetTop', { value: y });
  }
  container.appendChild(shell);
  return mid !== null ? face : shell;
}

test('invertDeltas：仅两侧都有且位置不同的成员入表，值 = 旧 − 新', () => {
  const prev = new Map([
    ['a', pos(100, 10)],
    ['b', pos(200, 20)],
    ['d', pos(50, 50)],
  ]);
  const next = new Map([
    ['a', pos(200, 10)],
    ['b', pos(200, 20)],
    ['c', pos(1, 1)],
  ]);
  // a 动了（100−200=−100, 10−10=0）；b 未动、c 仅在 next、d 仅在 prev 都不入表
  expect(invertDeltas(prev, next)).toEqual(new Map([['a', { x: -100, y: 0 }]]));
});

test('invertDeltas：位置完全相同 → 空 Map', () => {
  const prev = new Map([
    ['a', pos(10, 20)],
    ['b', pos(30, 40)],
  ]);
  const next = new Map([
    ['a', pos(10, 20)],
    ['b', pos(30, 40)],
  ]);
  expect(invertDeltas(prev, next)).toEqual(new Map());
});

test('cardSlotMid / cardPreviewTargets：卡上源悬停卡上格 → 目标成员让到源位；空格、黄格、自槽 → 空表', () => {
  expect(cardSlotMid(5)).toBe('c:5');
  const card = new Set([3, 5]);
  expect([...cardPreviewTargets(card, 3, 5)]).toEqual([['c:5', 3]]);
  for (const to of [7, 3, 8]) {   // 空格 / 自槽 / 黄格（不在卡上集合里）
    expect(cardPreviewTargets(card, 3, to).size).toBe(0);
  }
});

test('invertDeltas：带换槽表时按「新标识 → 旧标识」取旧位；不传时与原来一致', () => {
  const pos = (x: number) => ({ x, y: 0 });
  const prev = new Map([['c:3', pos(0)], ['c:5', pos(200)]]);
  const next = new Map([['c:3', pos(0)], ['c:5', pos(200)]]);
  expect(invertDeltas(prev, next).size).toBe(0);
  expect(invertDeltas(prev, next, new Map([['c:5', 'c:3'], ['c:3', 'c:5']]))).toEqual(
    new Map([['c:3', pos(200)], ['c:5', pos(-200)]]));
});

test('dropStartDelta：起点 = 落点 − 半宽高 − 视觉格左上角（跨行 x/y 都对）', () => {
  // drop {x: 500, y: 400}，rect {left: 100, top: 260, width: 120, height: 80}（跨行
  // 用例 x、y 分量都非零——plan Review Focus 5；视口坐标全程，不碰 offsetParent）
  expect(dropStartDelta({ x: 500, y: 400 }, { left: 100, top: 260, width: 120, height: 80 })).toEqual({
    x: 500 - 60 - 100,
    y: 400 - 40 - 260,
  });
});

test('落点恰在视觉格中心时起始向量为 0', () => {
  // rect 中心 = (100 + 60, 260 + 40)：起点 − 左上 = 半宽高 → 全零向量（居中对齐光标）
  const rect = { left: 100, top: 260, width: 120, height: 80 };
  expect(dropStartDelta({ x: 160, y: 300 }, rect)).toEqual({ x: 0, y: 0 });
});

test('previewTargets：插入挤占 → 除拖动成员外槽位变化的成员 id → 新槽位', () => {
  // a@2 拖到 4：c 被挤到 5；a 是拖动成员不入表，b 不动
  const displayed = q(['a', 2], ['b', 3], ['c', 4]);
  expect(previewTargets(displayed, 2, 4, new Set())).toEqual(new Map([['c', 5]]));
});

test('previewTargets：直接移动到空格 → 空 Map', () => {
  const displayed = q(['a', 2], ['b', 3], ['c', 4]);
  expect(previewTargets(displayed, 2, 5, new Set())).toEqual(new Map());
});

test('previewTargets：自槽 from === to → 空 Map（moveSlot 返回 null）', () => {
  const displayed = q(['a', 2], ['b', 3], ['c', 4]);
  expect(previewTargets(displayed, 2, 2, new Set())).toEqual(new Map());
});

test('previewTargets：目标是卡上已有槽 → 空 Map', () => {
  const displayed = q(['a', 2], ['b', 3], ['c', 4]);
  expect(previewTargets(displayed, 2, 4, new Set([4]))).toEqual(new Map());
});

test('previewTargets：挤占链跳过卡上槽（moveSlot 语义经此函数透传）', () => {
  // 卡上 4 已有：a@2 拖到 3，b 被挤后从 3 跳到 5
  const displayed = q(['a', 2], ['b', 3]);
  expect(previewTargets(displayed, 2, 3, new Set([4]))).toEqual(new Map([['b', 5]]));
});

test('previewTargets：来源槽无成员 → 空 Map', () => {
  const displayed = q(['a', 2], ['b', 3], ['c', 4]);
  expect(previewTargets(displayed, 9, 4, new Set())).toEqual(new Map());
});

test('previewDeltas：目标槽位盒位置 − 成员当前位置；成员或槽位缺项跳过', () => {
  const targets = new Map([
    ['b', 5],
    ['ghost', 6],
  ]);
  const posByMember = new Map([['b', pos(100, 0)]]);
  const posBySlot = new Map([[5, pos(312, 0)]]);
  // ghost 成员不在 posByMember、槽 6 不在 posBySlot，都跳过；b = (312−100, 0−0)
  expect(previewDeltas(targets, posByMember, posBySlot)).toEqual(
    new Map([['b', { x: 212, y: 0 }]]),
  );
});

test('readSlotLayout：壳 data-slot 进 bySlot、视觉格 data-mid 进 byMember，无属性节点不入表', () => {
  const container = document.createElement('div');
  // 成员格两层：壳 div[data-slot] > 视觉格 div[data-mid]（视觉格填满壳，offset 一致）
  const shell = document.createElement('div');
  shell.setAttribute('data-slot', '2');
  const a = document.createElement('div');
  a.setAttribute('data-mid', 'a');
  for (const el of [shell, a]) {
    Object.defineProperty(el, 'offsetLeft', { value: 100 });
    Object.defineProperty(el, 'offsetTop', { value: 40 });
  }
  shell.appendChild(a);
  container.appendChild(shell);
  const slotBox = addCell(container, null, 3, 212, 40);
  addCell(container, null, null, 999, 999);

  const layout = readSlotLayout(container);
  expect(layout.byMember.get('a')?.pos).toEqual(pos(100, 40));
  expect(layout.byMember.get('a')?.el).toBe(a);           // byMember.el = 视觉格
  expect(layout.bySlot.get(2)?.el).toBe(shell);           // bySlot.el = 壳
  expect(layout.bySlot.get(3)?.pos).toEqual(pos(212, 40));
  expect(layout.bySlot.get(3)?.el).toBe(slotBox);
  expect(layout.byMember.size).toBe(1);
  expect(layout.bySlot.size).toBe(2);
});

test('prefersReducedMotion：跟随 matchMedia.matches；无 matchMedia 回退 false（桩用后恢复）', () => {
  // jsdom 31 起自带 matchMedia（默认 matches:false）
  expect(prefersReducedMotion()).toBe(false);
  const w = window as unknown as { matchMedia?: unknown };
  try {
    w.matchMedia = vi.fn(() => ({
      matches: true,
      addEventListener: (): void => undefined,
      removeEventListener: (): void => undefined,
    }));
    expect(prefersReducedMotion()).toBe(true);
    w.matchMedia = vi.fn(() => ({
      matches: false,
      addEventListener: (): void => undefined,
      removeEventListener: (): void => undefined,
    }));
    expect(prefersReducedMotion()).toBe(false);
    w.matchMedia = undefined;
    expect(prefersReducedMotion()).toBe(false);
  } finally {
    delete w.matchMedia; // 恢复 jsdom 自带（App.test.tsx:408 同款）
  }
  expect(prefersReducedMotion()).toBe(false);
});
