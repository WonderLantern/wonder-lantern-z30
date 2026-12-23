// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LUT 槽位纯函数（Issue #81 语义替代）：起始槽位、写入目标、越界判定与
   范围折叠文案。旧页 firstFreeLutSlot 在全满时返回 1；本页按计划改为
   返回 -1，由页面用 lutOverflow 判定并禁用写入。 */
import { joinPath } from '../../state/target';
import type { Lang } from '../../i18n/i18n';
import type { BuiltinLut, LutSlot } from '../../bridge/types';

export const LUT_SLOTS = 16;

/** 预览滤镜强度档位（0..1，UI 显示百分比；目检三轮新增）：
    缩略图恒用全强度，只有预览卡与放大弹窗按此档混合。 */
export const LUT_STRENGTHS: readonly number[] = [0.25, 0.5, 0.75, 1];

/** 两位零填充（LUT02、徽标序号）。 */
export function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

/** 第一个空闲槽位编号（旧页 1..16 遍历语义：列表缺项视为空闲）；
    无槽位信息（空数组）时取 1，全部占用时返回 -1。 */
export function firstFreeLutSlot(slots: LutSlot[]): number {
  for (let i = 1; i <= LUT_SLOTS; i++) {
    const s = slots.find(x => x.slot === i);
    if (!s || !s.exists) return i;
  }
  return -1;
}

/** 第 i 个预定的写入目标展示路径（仅用于展示，写入循环另行推进槽位）。 */
export function writeTargets(slot: number, items: { id: string }[], folder: string): string[] {
  return items.map((_it, i) => joinPath(folder, `LUT${pad2(slot + i)}.YF4`));
}

/** slot + count - 1 超过最后一个槽位时越界。 */
export function lutOverflow(slot: number, count: number): boolean {
  return slot + Math.max(1, count) - 1 > LUT_SLOTS;
}

/** 连续范围折叠文案：单个为 LUT02，多个为 LUT02–03（en-dash）。 */
export function foldRange(from: number, count: number): string {
  if (Math.max(1, count) <= 1) return `LUT${pad2(from)}`;
  return `LUT${pad2(from)}–${pad2(from + count - 1)}`;
}

/** 预设显示名：中文语言取 zh 名，其余取 en 名（tile 名称行与预览标题共用）。 */
export function lutName(p: BuiltinLut, lang: Lang): string {
  return lang === 'zh' ? p.zh : p.en;
}
