// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位分配纯函数（目检五轮新增：滤镜-槽位绑定模型）——首个空闲槽分配、
   压实（整理 / 自动补位）、拖拽的插入挤占顺延。卡上已有槽位在任何分配中
   都不可占用；全部输入不可变，返回新数组。 */
import { expect, test } from 'vitest';
import { compactQueue, moveSlot, nextFreeSlot, swapSlots, type QueuedLut } from './slotAssign';

const card = (...slots: number[]): Set<number> => new Set(slots);
const q = (...pairs: readonly [string, number][]): QueuedLut[] =>
  pairs.map(([id, slot]) => ({ id, slot }));

test('nextFreeSlot：从第一个空闲槽起分配（既补队列洞也做尾部追加）', () => {
  expect(nextFreeSlot(card(), q(['a', 1], ['b', 2]))).toBe(3);
  expect(nextFreeSlot(card(1, 2), q(['a', 3], ['b', 5]))).toBe(4);
  // 卡上 1 已有、队列 3/5（2 与 4 是洞）→ 最早的空位 2 优先
  expect(nextFreeSlot(card(1), q(['a', 3], ['b', 5]))).toBe(2);
  expect(nextFreeSlot(card(), [])).toBe(1);
});

test('nextFreeSlot：无空闲槽返回 -1', () => {
  // 卡上占 2..16，队列占 1 → 全满
  const full = card(...Array.from({ length: 15 }, (_, i) => i + 2));
  expect(nextFreeSlot(full, q(['a', 1]))).toBe(-1);
});

test('compactQueue：按原槽位顺序压实到最前的连续空闲槽', () => {
  // 乱序输入先按槽位排序，再依次跳过卡上占用
  expect(compactQueue(q(['c', 5], ['a', 1], ['b', 3]), card(2))).toEqual([
    { id: 'a', slot: 1 },
    { id: 'b', slot: 3 },
    { id: 'c', slot: 4 },
  ]);
  expect(compactQueue([], card(1))).toEqual([]);
});

test('compactQueue：空闲槽不足时丢弃溢出成员，绝不发出越界槽位', () => {
  // 卡上占 2..16，只有 LUT01 空闲：第二个成员放不下 → 丢弃（旧实现会发出槽位 17）
  const full = card(...Array.from({ length: 15 }, (_, i) => i + 2));
  expect(compactQueue(q(['a', 3], ['b', 5]), full)).toEqual([{ id: 'a', slot: 1 }]);
  // 全满（卡占 1..16）：一个都不留，且返回值仍是升序数组
  expect(compactQueue(q(['b', 2], ['a', 1]), card(...Array.from({ length: 16 }, (_, i) => i + 1)))).toEqual([]);
});

test('compactQueue：不改动输入数组', () => {
  const input = q(['a', 3], ['b', 2]);
  compactQueue(input, card());
  expect(input).toEqual([{ id: 'a', slot: 3 }, { id: 'b', slot: 2 }]);
});

test('moveSlot：拖到空闲槽 = 移动，原槽留空（不自动补位）', () => {
  expect(moveSlot(q(['a', 1], ['b', 2]), 1, 4, card())).toEqual([
    { id: 'b', slot: 2 },
    { id: 'a', slot: 4 },
  ]);
});

test('moveSlot：拖到占用槽 = 插入挤占，被挤的成员向后顺延', () => {
  // a 挤占 c 的 03：c 顺延到 04，a 的原槽留空
  expect(moveSlot(q(['a', 1], ['b', 2], ['c', 3]), 1, 3, card())).toEqual([
    { id: 'b', slot: 2 },
    { id: 'a', slot: 3 },
    { id: 'c', slot: 4 },
  ]);
});

test('moveSlot：向前拖 = 循环轮转（被挤的链一直顺延到腾出位置）', () => {
  // a(01) 拖到 c(03)：c→04? 不 —— a 拿出后 01..03 轮转：a 占 03，链式顺延填满
  expect(moveSlot(q(['a', 1], ['b', 2], ['c', 3]), 3, 1, card())).toEqual([
    { id: 'c', slot: 1 },
    { id: 'a', slot: 2 },
    { id: 'b', slot: 3 },
  ]);
});

test('moveSlot：顺延链跳过卡上已有槽位', () => {
  // 卡上 03 已有：b 被挤后从 03 跳到 04
  expect(moveSlot(q(['a', 1], ['b', 2]), 1, 2, card(3))).toEqual([
    { id: 'a', slot: 2 },
    { id: 'b', slot: 4 },
  ]);
});

test('moveSlot：目标是卡上已有槽 = 无效（返回 null，UI 无反应）', () => {
  expect(moveSlot(q(['a', 1]), 1, 2, card(2))).toBeNull();
});

test('moveSlot：顺延链推不出空闲槽（越过 LUT16）= 无效', () => {
  expect(moveSlot(q(['a', 15], ['b', 16]), 15, 16, card())).toBeNull();
});

test('moveSlot：拖到自己 = 无效（返回 null，UI 无反应也不关补位）；来源槽没有成员 = 无效', () => {
  const queue = q(['a', 1]);
  expect(moveSlot(queue, 1, 1, card())).toBeNull();
  expect(moveSlot(queue, 5, 2, card())).toBeNull();
});

test('moveSlot：不改动输入数组', () => {
  const input = q(['a', 1], ['b', 2]);
  moveSlot(input, 1, 3, card());
  expect(input).toEqual([{ id: 'a', slot: 1 }, { id: 'b', slot: 2 }]);
});

test('swapSlots：目标已占用 → 两条记录互换槽位号；目标为空 → 源记录移过去、源位变空；不改输入', () => {
  const slots = [
    { slot: 3, exists: true, title: 'A' }, { slot: 5, exists: true, title: 'B' },
    { slot: 7, exists: false, title: '' }, { slot: 9, exists: true, title: 'C' },
  ];
  expect(swapSlots(slots, 3, 5)).toEqual([
    { slot: 3, exists: true, title: 'B' }, { slot: 5, exists: true, title: 'A' },
    { slot: 7, exists: false, title: '' }, { slot: 9, exists: true, title: 'C' },
  ]);
  expect(swapSlots(slots, 3, 7)).toEqual([
    { slot: 3, exists: false, title: '' }, { slot: 5, exists: true, title: 'B' },
    { slot: 7, exists: true, title: 'A' }, { slot: 9, exists: true, title: 'C' },
  ]);
  expect(slots.map(s => `${s.slot}${s.title}`)).toEqual(['3A', '5B', '7', '9C']);  // 输入未被修改
  expect(swapSlots(slots, 4, 5)).toEqual(slots);   // 源槽不在表里：原样副本
  expect(swapSlots(slots, 3, 3)).toEqual(slots);
});
