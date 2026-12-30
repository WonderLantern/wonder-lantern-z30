// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LUT 槽位基础纯函数：两位编号、预设显示名与相机名、强度档位与槽位串折叠文案、
   卡上内容签名（照片 LUT / 云创色彩两页共用）。队列分配/压实/拖拽的纯函数在
   slotAssign.ts（目检五轮起槽位由队列成员绑定，起始槽位机制移除）。 */
import type { Lang } from '../../i18n/i18n';

export const LUT_SLOTS = 16;

/** 预览滤镜强度档位（0..1，UI 显示百分比；目检三轮新增）：
    缩略图恒用全强度，只有预览卡与放大弹窗按此档混合。 */
export const LUT_STRENGTHS: readonly number[] = [0.25, 0.5, 0.75, 1];

/** 两位零填充（LUT02、徽标序号）。 */
export function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

/** 槽位串折叠文案（脚注的写入目标）：排序去重，连续段折叠为 LUT02–03（en-dash），
    离散段按语言用顿号/逗号连接，如 LUT01、LUT03–04。第三参为槽位前缀
    （照片 LUT 页缺省 LUT，云创色彩页传 B）。 */
export function foldSlots(slots: readonly number[], lang: Lang, prefix = 'LUT'): string {
  const sorted = [...new Set(slots)].sort((a, b) => a - b);
  const sep = lang === 'zh' ? '、' : ', ';
  const parts: string[] = [];
  let start = 0;
  while (start < sorted.length) {
    let end = start;
    while (end + 1 < sorted.length && sorted[end + 1] === sorted[end]! + 1) end++;
    const lo = sorted[start]!;
    const hi = sorted[end]!;
    parts.push(start === end ? `${prefix}${pad2(lo)}` : `${prefix}${pad2(lo)}–${pad2(hi)}`);
    start = end + 1;
  }
  return parts.join(sep);
}

/** 预设显示名：中文语言取 zh 名，其余取 en 名（tile 名称行、预览标题与进度行共用）。
    参数放宽为最小形状 {zh, en}——两页的预设类型（内置配方等）都能传。 */
export function lutName(p: { zh: string; en: string }, lang: Lang): string {
  return lang === 'zh' ? p.zh : p.en;
}

/** 预设写进相机后显示的名字 = 预设自带的相机名（照片 LUT 页是写进文件头的英文名，
    云创页是配方原标题），与界面语言无关。相机名缺失（旧版本代码不回 title）时
    退回界面语言的名字。只用于显示——写入参数仍原样传相机名，缺了由后端回落。 */
export function lutCameraName(p: { zh: string; en: string; title?: string }, lang: Lang): string {
  return p.title || lutName(p, lang);
}

/** 卡上内容签名（双信号清空用）：每个槽 `槽位号:标题或空串`（exists=false 的槽只留
    槽位号），以 | 连接。 */
export function cardSigOf(slots: readonly { slot: number; exists: boolean; title?: string }[]): string {
  return slots.map(s => `${s.slot}:${s.exists ? s.title ?? '' : ''}`).join('|');
}

/** 预设已写入槽位表：key = 槽位回执的相机名（写进文件头的 title，与预设 title
    精确等值匹配），value = 升序槽位号列表。只认 exists 且带 title 的槽位；
    同名多槽合并升序。两页共用——内置列表「已写入」徽标的唯一数据源（实时派生，
    无持久状态）。 */
export function writtenSlotsByTitle(
  slots: readonly { slot: number; exists: boolean; title?: string }[],
): Map<string, number[]> {
  const byTitle = new Map<string, number[]>();
  for (const s of slots) {
    if (!s.exists || !s.title) continue;
    const list = byTitle.get(s.title);
    if (list) list.push(s.slot);
    else byTitle.set(s.title, [s.slot]);
  }
  for (const list of byTitle.values()) list.sort((a, b) => a - b);
  return byTitle;
}
