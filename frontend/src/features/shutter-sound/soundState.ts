// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音位置状态的数据层（原型重排）：inspect_sound_slots / read_sound 回复
   的规整与格子状态判定，全部纯函数。卡上数据按不可信数据处理——slot 只收
   白名单字符串、exists 只认 true、时长只收数字。 */

import { t } from '../../i18n/i18n';
import { SOUND_SLOTS, type SoundSlotId } from './pcm';

/** inspect_sound_slots 回复里一个位置的状态（卡上数据：slot 按字符串收）。 */
export interface SoundSlotInfo {
  readonly slot: string;
  readonly exists: boolean;
  readonly duration_ms?: number;
}

/** 格子状态行的判定结果；d 是卡上时长的秒文案，'' = 卡上有文件但时长未知。 */
export type TileState =
  | { readonly kind: 'unknown' }       // 没有位置表（未检查 / 旧版后端 / 授权中）
  | { readonly kind: 'new' }           // 选中，卡上为空
  | { readonly kind: 'replace'; readonly d: string }
  | { readonly kind: 'has'; readonly d: string }
  | { readonly kind: 'empty' };

const SLOT_IDS: readonly string[] = SOUND_SLOTS.map(([id]) => id);

/** 回复 → 按 SOUND_SLOTS 顺序恒 5 项的规整表；回复不带 sound_slots 数组、或数组为空 → []（= 状态未知）。 */
export function soundSlotsFromReply(reply: unknown): SoundSlotInfo[] {
  const raw = (reply ?? null) as { sound_slots?: unknown } | null;
  if (!Array.isArray(raw?.sound_slots) || raw.sound_slots.length === 0) return [];
  const byId = new Map<string, SoundSlotInfo>();
  for (const entry of raw.sound_slots) {
    if (typeof entry !== 'object' || entry === null) continue;
    const rec = entry as Record<string, unknown>;
    if (typeof rec.slot !== 'string' || !SLOT_IDS.includes(rec.slot)) continue;
    const info: SoundSlotInfo = typeof rec.duration_ms === 'number'
      ? { slot: rec.slot, exists: rec.exists === true, duration_ms: rec.duration_ms }
      : { slot: rec.slot, exists: rec.exists === true };
    byId.set(rec.slot, info);
  }
  return SLOT_IDS.map(id => byId.get(id) ?? { slot: id, exists: false });
}

/** 毫秒 → 一位小数的秒（900 → '0.9'，1000 → '1.0'）；未知 → ''。 */
export function secsOf(ms: number | undefined): string {
  return typeof ms === 'number' && Number.isFinite(ms) ? (ms / 1000).toFixed(1) : '';
}

/** 位置名：root → t('snd_slot_root')，其余 t('snd_slot_n', { n })。 */
export function slotTitle(id: SoundSlotId): string {
  return id === 'root' ? t('snd_slot_root') : t('snd_slot_n', { n: id });
}

export function tileState(slots: readonly SoundSlotInfo[], id: SoundSlotId, selected: boolean): TileState {
  if (slots.length === 0) return { kind: 'unknown' };
  const info = slots.find(s => s.slot === id);
  if (!info?.exists) return selected ? { kind: 'new' } : { kind: 'empty' };
  const d = secsOf(info.duration_ms);
  return selected ? { kind: 'replace', d } : { kind: 'has', d };
}

/** read_sound 回复：ok 且带 data_b64 → { b64 }，其余 null。 */
export function soundDataFromReply(reply: unknown): { b64: string } | null {
  if (typeof reply !== 'object' || reply === null) return null;
  const rec = reply as Record<string, unknown>;
  return rec.ok === true && typeof rec.data_b64 === 'string' ? { b64: rec.data_b64 } : null;
}
