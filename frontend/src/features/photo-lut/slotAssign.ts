// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 滤镜-槽位绑定模型的纯函数（目检五轮）：待写入队列的成员各自绑定一个
   槽位；分配取全局第一个空闲槽（既补队列洞也做尾部追加），取消后的压实
   与拖拽的插入挤占顺延都在这里完成。卡上已有槽位在任何分配中都不可占用；
   全部输入不可变，返回新数组。 */
import { LUT_SLOTS } from './lutState';

/** 待写入队列成员：内容标识 + 绑定的写入槽位（1 起）。两页共用——
    照片 LUT 页沿用历史名 QueuedLut。 */
interface QueuedSlot {
  readonly id: string;
  readonly slot: number;
}

/** 历史名：照片 LUT 页既有调用点与测试继续用（与 QueuedSlot 同形）。 */
export type QueuedLut = QueuedSlot;

/** 全局第一个空闲槽（不在卡上、不被队列占用），无空闲返回 -1。 */
export function nextFreeSlot(
  cardSlots: ReadonlySet<number>,
  queue: readonly QueuedSlot[],
): number {
  const taken = new Set(queue.map((m) => m.slot));
  for (let n = 1; n <= LUT_SLOTS; n++) {
    if (!cardSlots.has(n) && !taken.has(n)) return n;
  }
  return -1;
}

/** 压实：按原槽位顺序重分到最前的连续空闲槽（整理按钮 / 自动补位共用）。
    空闲槽不足时丢弃放不下的成员——绝不发出越界槽位（旧实现会落到 LUT17）。 */
export function compactQueue(
  queue: readonly QueuedSlot[],
  cardSlots: ReadonlySet<number>,
): QueuedSlot[] {
  const used = new Set<number>();
  const out: QueuedSlot[] = [];
  for (const m of [...queue].sort((a, b) => a.slot - b.slot)) {
    let s = 1;
    while (s <= LUT_SLOTS && (cardSlots.has(s) || used.has(s))) s++;
    if (s > LUT_SLOTS) continue;
    used.add(s);
    out.push({ id: m.id, slot: s });
  }
  return out;
}

/**
 * 拖拽移动：把 from 槽位的成员移到 to。
 * - to 空闲：直接移动，原槽留空（不自动补位）。
 * - to 被另一成员占：插入挤占——从 to 起被挤的成员依次后延（保持相对顺序，
 *   跳过卡上已有槽位），链尾落到第一个空闲槽；推不出空闲槽则整体无效。
 * - to 是卡上已有槽位、来源槽没有成员、拖回原槽（from === to，UI 无反应也不改
 *   自动补位勾选）、或越界：无效，返回 null（UI 无反应）。
 */
export function moveSlot(
  queue: readonly QueuedSlot[],
  from: number,
  to: number,
  cardSlots: ReadonlySet<number>,
): QueuedSlot[] | null {
  if (to < 1 || to > LUT_SLOTS) return null;
  const dragged = queue.find((m) => m.slot === from);
  if (!dragged) return null;
  if (to === from) return null;
  if (cardSlots.has(to)) return null;

  const rest = queue.filter((m) => m !== dragged);
  if (!rest.some((m) => m.slot === to)) {
    return [...rest, { id: dragged.id, slot: to }].sort((a, b) => a.slot - b.slot);
  }

  // 从 to 起收集被挤链：占用槽入链，卡上槽位跳过，直到第一个空闲槽为止
  const chain: QueuedSlot[] = [];
  let cur = to;
  let tail: number | null = null;
  while (cur <= LUT_SLOTS) {
    if (cardSlots.has(cur)) {
      cur++;
      continue;
    }
    const occupant = rest.find((m) => !chain.includes(m) && m.slot === cur);
    if (!occupant) {
      tail = cur;
      break;
    }
    chain.push(occupant);
    cur++;
  }
  if (tail === null) return null;

  // 链内成员依次占下一个成员的原槽，链尾占空闲槽；拖动成员占 to
  const moved = new Map<string, number>(
    chain.map((m, i) => [m.id, i + 1 < chain.length ? chain[i + 1]!.slot : tail] as const),
  );
  return [
    ...rest.map((m) => (moved.has(m.id) ? { id: m.id, slot: moved.get(m.id) as number } : m)),
    { id: dragged.id, slot: to },
  ].sort((a, b) => a.slot - b.slot);
}

/**
 * 卡上槽位调整：互换 / 移动后的新表。源记录的 slot 改成 dst，dst 那条记录的
 * slot 改成 src（目标为空时等于把那条空记录挪到源位）。按 slot 升序，不改输入。
 * src 或 dst 不在表里、或 src === dst：返回等值副本。
 */
export function swapSlots<S extends { slot: number; exists: boolean }>(
  slots: readonly S[],
  src: number,
  dst: number,
): S[] {
  if (src === dst) return [...slots];
  if (!slots.some((s) => s.slot === src) || !slots.some((s) => s.slot === dst)) return [...slots];
  return slots
    .map((s): S => {
      if (s.slot === src) return { ...s, slot: dst };
      if (s.slot === dst) return { ...s, slot: src };
      return s;
    })
    .sort((a, b) => a.slot - b.slot);
}
