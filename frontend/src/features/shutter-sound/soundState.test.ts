// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音位置状态数据层的被测语义：inspect_sound_slots / read_sound 回复是
   卡上不可信数据——slot 白名单外、exists 非 true、duration_ms 非数字的条目
   不进表；规整表按当前版本支持的位置排序，缺项补 exists:false；
   缺 sound_slots 数组或空数组 = 状态未知（[]）。格子状态由「是否有位置表 +
   该位置是否已有 + 是否选中」三方决定；时长秒文案一位小数。 */

import { afterEach, expect, test } from 'vitest';
import { setLang } from '../../i18n/i18n';
import { secsOf, slotTitle, soundDataFromReply, soundSlotsFromReply, tileState, type SoundSlotInfo } from './soundState';

afterEach(() => {
  setLang('zh');
});

const FILL: SoundSlotInfo[] = [
  { slot: 'root', exists: true, duration_ms: 900 },
  { slot: '1', exists: true, duration_ms: 1000 },
  { slot: '2', exists: false },
  { slot: '3', exists: false },
  { slot: '4', exists: true, duration_ms: 600 },
];

test('soundSlotsFromReply：按五个位置规整；缺数组或空数组 = 状态未知；白名单外与坏字段不进表', () => {
  expect(soundSlotsFromReply(null)).toEqual([]);
  expect(soundSlotsFromReply({ ok: false, sound_slots: [] })).toEqual([]);
  expect(soundSlotsFromReply('oops')).toEqual([]);
  expect(soundSlotsFromReply({ ok: true, sound_slots: [{ slot: '1', exists: true, duration_ms: 1000 }, { slot: 'root', exists: true, duration_ms: 900 }, { slot: '9', exists: true }] }))
    .toEqual([FILL[0], FILL[1], FILL[2], FILL[3], { slot: '4', exists: false }]);
  expect(soundSlotsFromReply({ ok: true, sound_slots: [{ slot: '1', exists: 'yes', duration_ms: 'x' }] })[1]).toEqual({ slot: '1', exists: false });
});

test('支持半按时才接受 half，前五个位置和顺序保持不变', () => {
  const half = { slot: 'half', exists: true, duration_ms: 420 };
  const reply = { sound_slots: [half, ...FILL, { slot: 'HALF.WAV', exists: true }] };
  expect(soundSlotsFromReply(reply)).toEqual(FILL);
  expect(soundSlotsFromReply(reply, true)).toEqual([...FILL, half]);
  expect(slotTitle('half')).toBe('半按合焦');
  setLang('en');
  expect(slotTitle('half')).toBe('Half press');
});

test('secsOf / slotTitle：毫秒转一位小数秒，未知为空；主快门声与编号位置各有名字', () => {
  expect([900, 1000, 600, 1239, 0, undefined].map(secsOf)).toEqual(['0.9', '1.0', '0.6', '1.2', '0.0', '']);
  expect(slotTitle('root')).toBe('主快门声');
  expect(slotTitle('3')).toBe('快门声 3');
});

test('tileState：状态未知 / 选中格预告替换 / 未选中格显示已有或空；卡上有文件但时长未知时 d 为空串', () => {
  expect(tileState([], 'root', true)).toEqual({ kind: 'unknown' });
  expect(tileState(FILL, 'root', true)).toEqual({ kind: 'replace', d: '0.9' });
  expect(tileState(FILL, '3', true)).toEqual({ kind: 'new' });
  expect(tileState(FILL, '1', false)).toEqual({ kind: 'has', d: '1.0' });
  expect(tileState(FILL, '2', false)).toEqual({ kind: 'empty' });
  expect(tileState([{ slot: '2', exists: true }], '2', true)).toEqual({ kind: 'replace', d: '' });
  expect(tileState([{ slot: '2', exists: true }], '2', false)).toEqual({ kind: 'has', d: '' });
});

test('soundDataFromReply：ok 且带 data_b64 才载入', () => {
  expect(soundDataFromReply({ ok: true, data_b64: 'abc' })).toEqual({ b64: 'abc' });
  expect(soundDataFromReply({ ok: true })).toBeNull();
  expect(soundDataFromReply({ ok: false, key: 'sound_missing' })).toBeNull();
  expect(soundDataFromReply('oops')).toBeNull();
});
