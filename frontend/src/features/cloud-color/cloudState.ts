// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页的本地文件状态（纯函数）：.NP3 文件条目从 inspect_np3_file 回复规整
   （失败回复生成 error 卡，不入队）、选择文件按序合并（跳过已选路径）、槽位卡上
   内容签名（双信号清空用）。组件侧见 Np3FileList。 */
import { callApi, msgOf, type ApiReply } from '../../bridge/api';
import type { Np3SlotInfo } from '../../bridge/types';

/** 一个已选 .NP3 文件；带 error 的是读取失败的卡片（不入队）。 */
export interface Np3File {
  readonly path: string;
  readonly name: string; // 文件名
  readonly title: string; // 相机里显示的名字（ASCII，≤31）
  readonly version: string;
  readonly base_name: string;
  readonly has_curve: boolean;
  readonly error?: string;
}

export const NP3_TITLE_MAX = 31;

/** 路径末段文件名（含扩展名，兼容两种斜杠）。 */
export function baseName(p: string): string {
  return p.split(/[\\/]/).pop() ?? '';
}

/** 去扩展名：去掉最后一个点及其后的部分（开头即点的名字整体保留）。 */
function stemOf(name: string): string {
  const dot = name.lastIndexOf('.');
  return dot > 0 ? name.slice(0, dot) : name;
}

/** 相机名去首尾空格；为空时回落去扩展名的文件名。 */
export function fileDisplayName(f: Np3File): string {
  const title = f.title.trim();
  return title !== '' ? title : stemOf(f.name);
}

/** inspect_np3_file 回复 → 文件条目。ok：path / name 缺失取所选值，标题 = stem（缺省去扩展名的
    文件名）截到 NP3_TITLE_MAX；非 ok：error 卡，原因 = msgOf(reply)。 */
export function np3FileFromReply(path: string, reply: unknown): Np3File {
  const r = (typeof reply === 'object' && reply !== null ? reply : {}) as Record<string, unknown>;
  if (r.ok !== true) {
    return { path, name: baseName(path), title: '', version: '', base_name: '', has_curve: false, error: msgOf(reply as ApiReply) };
  }
  const str = (v: unknown): string => (typeof v === 'string' ? v : '');
  const nameStr = str(r.name);
  const name = nameStr !== '' ? nameStr : baseName(path);
  const stemStr = str(r.stem);
  const stem = stemStr !== '' ? stemStr : stemOf(name);
  return {
    path,
    name,
    title: stem.slice(0, NP3_TITLE_MAX),
    version: str(r.version),
    base_name: str(r.base_name),
    has_curve: r.has_curve === true,
  };
}

/** 选文件合并：跳过列表里已有的路径（含读取失败的），其余逐个 inspect_np3_file 后按选择顺序追加。 */
export async function mergeChosenFiles(prev: readonly Np3File[], chosen: readonly string[]): Promise<Np3File[]> {
  const known = new Set(prev.map(f => f.path));
  const next: Np3File[] = [...prev];
  for (const p of chosen) {
    if (known.has(p)) continue;
    known.add(p);
    next.push(np3FileFromReply(p, await callApi('inspect_np3_file', [p])));
  }
  return next;
}

/** 卡上内容签名（双信号清空用）：每个槽 `槽位号:标题或空串`（exists=false 的槽只留
    槽位号，过期标题不进签名——与照片 LUT 页的签名契约一致），以 | 连接。 */
export function cardSigOf(slots: readonly Np3SlotInfo[]): string {
  return slots.map(s => `${s.slot}:${s.exists ? s.title ?? '' : ''}`).join('|');
}
