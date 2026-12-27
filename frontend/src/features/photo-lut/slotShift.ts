// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位架几何层（纯函数）：FLIP 过渡与拖拽让位预览共用的位移计算。预览与
   落位共用 slotAssign.moveSlot——预览算出的假想挤占就是松手后的真实布局，
   所见即所得；几何只认布局位置（offsetLeft/offsetTop，不受 CSS transform
   影响），动画进行中再测量也不会取到中间态。jsdom 无布局，由测试注入
   offset（readSlotLayout）或直接传位置表（其余函数）。 */
import { moveSlot, type QueuedLut } from './slotAssign';

/** 平面位置（px，布局坐标）。 */
export interface SlotPos {
  x: number;
  y: number;
}

/** 换槽过渡时长（ms）与缓动，落位过渡与预览共用同一手感。 */
export const MOTION_MS = 200;
export const MOTION_EASE = 'ease-out';

export interface SlotLayout {
  /** 成员视觉格（带 data-mid）：成员 id → 位置 + 节点。 */
  byMember: Map<string, { pos: SlotPos; el: HTMLElement }>;
  /** 槽位壳（带 data-slot）：槽位号 → 位置 + 节点。 */
  bySlot: Map<number, { pos: SlotPos; el: HTMLElement }>;
}

/** 读容器内两趟后代查询的布局位置：带 data-slot 的壳进 bySlot、带 data-mid 的
    视觉格进 byMember（壳与视觉格是父子两层，不再同节点；视觉格填满壳，offset 与
    壳一致，几何语义不变），两者都缺的元素不进表。 */
export function readSlotLayout(container: HTMLElement): SlotLayout {
  const byMember = new Map<string, { pos: SlotPos; el: HTMLElement }>();
  const bySlot = new Map<number, { pos: SlotPos; el: HTMLElement }>();
  for (const el of Array.from(container.querySelectorAll<HTMLElement>('[data-slot]'))) {
    if (!(el instanceof HTMLElement)) continue;
    const slot = el.getAttribute('data-slot');
    if (slot === null) continue;
    bySlot.set(Number(slot), { pos: { x: el.offsetLeft, y: el.offsetTop }, el });
  }
  for (const el of Array.from(container.querySelectorAll<HTMLElement>('[data-mid]'))) {
    if (!(el instanceof HTMLElement)) continue;
    const mid = el.getAttribute('data-mid');
    if (mid === null) continue;
    byMember.set(mid, { pos: { x: el.offsetLeft, y: el.offsetTop }, el });
  }
  return { byMember, bySlot };
}

/** FLIP 反演：同一成员两次提交的布局位置 → 位移向量（旧 − 新）。
    仅两侧都有且位置不同的成员入表；新增/移除/未动不入表。
    换槽表 rename（新标识 → 旧标识）：next 里的成员按换回的旧标识到 prev
    取旧位；不传时按同名取，行为与两参版完全一致。 */
export function invertDeltas(
  prev: ReadonlyMap<string, SlotPos>,
  next: ReadonlyMap<string, SlotPos>,
  rename?: ReadonlyMap<string, string>,
): Map<string, SlotPos> {
  const out = new Map<string, SlotPos>();
  for (const [id, newPos] of next) {
    const oldPos = prev.get(rename?.get(id) ?? id);
    if (!oldPos) continue;
    const dx = oldPos.x - newPos.x;
    const dy = oldPos.y - newPos.y;
    if (dx !== 0 || dy !== 0) out.set(id, { x: dx, y: dy });
  }
  return out;
}

/** 拖动者落位自定义起始：从松手点（视口坐标）起飞，居中对齐（光标在幽灵中心附近）。
    rect 为该成员视觉格此刻的 getBoundingClientRect（transform 已空 = 布局位）——
    全程视口坐标相减，不碰 offsetParent，滚动/跨行安全。 */
export function dropStartDelta(drop: SlotPos, rect: { left: number; top: number; width: number; height: number }): SlotPos {
  return { x: drop.x - rect.width / 2 - rect.left, y: drop.y - rect.height / 2 - rect.top };
}

/** 预览让位：对显示队列执行 moveSlot(displayed, from, to, cardSlots)——
    null（自槽/卡上格/越界/来源无成员/推不出空闲槽）→ 空 Map；否则取
    next 与 displayed 的差集（排除拖动成员自身）得到 id → 新槽位。
    直接移动到空格 = 只有拖动成员变化 → 空 Map。与松手后的真实落位
    共用同一个 moveSlot，预览即最终布局。 */
export function previewTargets(
  displayed: readonly QueuedLut[],
  from: number,
  to: number,
  cardSlots: ReadonlySet<number>,
): Map<string, number> {
  const next = moveSlot(displayed, from, to, cardSlots);
  if (!next) return new Map();
  const slotBefore = new Map(displayed.map((m) => [m.id, m.slot] as const));
  const draggedId = displayed.find((m) => m.slot === from)?.id;
  const out = new Map<string, number>();
  for (const m of next) {
    if (m.id === draggedId) continue;
    const before = slotBefore.get(m.id);
    if (before !== undefined && before !== m.slot) out.set(m.id, m.slot);
  }
  return out;
}

/** 卡上已有格的成员标识（视觉格的 data-mid）：`c:${slot}`。 */
export function cardSlotMid(slot: number): string {
  return `c:${slot}`;
}

/** 卡上源悬停 to 时的让位预览：to 是另一个卡上格 → { [`c:${to}`]: from }；
    空格、黄格、自槽 → 空 Map。与 previewTargets 是队列源/卡上源的姊妹函数。 */
export function cardPreviewTargets(
  cardSlots: ReadonlySet<number>,
  from: number,
  to: number,
): Map<string, number> {
  const out = new Map<string, number>();
  if (to === from || !cardSlots.has(to)) return out;
  out.set(cardSlotMid(to), from);
  return out;
}

/** 预览位移向量：目标槽位盒位置 − 成员当前位置；任一映射缺项
    （找不到槽位盒或成员）跳过该成员。 */
export function previewDeltas(
  targets: ReadonlyMap<string, number>,
  posByMember: ReadonlyMap<string, SlotPos>,
  posBySlot: ReadonlyMap<number, SlotPos>,
): Map<string, SlotPos> {
  const out = new Map<string, SlotPos>();
  for (const [id, slot] of targets) {
    const memberPos = posByMember.get(id);
    const slotPos = posBySlot.get(slot);
    if (!memberPos || !slotPos) continue;
    out.set(id, { x: slotPos.x - memberPos.x, y: slotPos.y - memberPos.y });
  }
  return out;
}

/** 系统减少动态效果：typeof window.matchMedia === 'function' 且
    matchMedia('(prefers-reduced-motion: reduce)').matches；否则 false
    （守卫先例：App.tsx 对 matchMedia 的同款 typeof 检查）。 */
export function prefersReducedMotion(): boolean {
  return (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}
