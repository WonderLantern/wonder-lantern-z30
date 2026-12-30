// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LUT 槽位纯函数：槽位串折叠文案（队列绑定模型下的脚注写入目标）、预设的相机名、卡上内容签名。 */
import { expect, test } from 'vitest';
import { setLang } from '../../i18n/i18n';
import { cardSigOf, foldSlots, lutCameraName, writtenSlotsByTitle } from './lutState';

test('单个槽位 = LUT 两位编号', () => {
  expect(foldSlots([3], 'zh')).toBe('LUT03');
});

test('连续槽位折叠为 en-dash 范围', () => {
  expect(foldSlots([1, 2, 3], 'zh')).toBe('LUT01–03');
});

test('离散槽位按语言用顿号/逗号连接', () => {
  setLang('zh');
  expect(foldSlots([1, 3, 4], 'zh')).toBe('LUT01、LUT03–04');
  expect(foldSlots([1, 3, 4], 'en')).toBe('LUT01, LUT03–04');
});

test('乱序去重后折叠；空队列给空串', () => {
  expect(foldSlots([5, 1, 3, 1], 'zh')).toBe('LUT01、LUT03、LUT05');
  expect(foldSlots([], 'zh')).toBe('');
});

test('相机名：预设自带相机名时用它，与界面语言无关', () => {
  const preset = { zh: '富士经典负片', en: 'Fuji Classic Chrome', title: 'Fuji Classic' };
  expect(lutCameraName(preset, 'zh')).toBe('Fuji Classic');
  expect(lutCameraName(preset, 'en')).toBe('Fuji Classic');
});

test('相机名缺失（旧版本不回相机名）时退回界面语言的名字', () => {
  expect(lutCameraName({ zh: '夜景', en: 'Night' }, 'zh')).toBe('夜景');
  expect(lutCameraName({ zh: '夜景', en: 'Night' }, 'en')).toBe('Night');
  expect(lutCameraName({ zh: '夜景', en: 'Night', title: '' }, 'zh')).toBe('夜景');
});

/* ---------- 卡上内容签名（自 cloudState 搬来：两页共用后落在本模块） ---------- */

test('cardSigOf：槽位号与卡上标题组成签名，空槽只留槽位号', () => {
  expect(cardSigOf([{ slot: 1, exists: true, title: 'A' }, { slot: 2, exists: false }, { slot: 3, exists: true }])).toBe('1:A|2:|3:');
});

test('cardSigOf：exists=false 的槽只留槽位号（过期标题不进签名）', () => {
  expect(cardSigOf([{ slot: 1, exists: false, title: 'X' }])).toBe('1:');
  expect(cardSigOf([{ slot: 1, exists: true, title: 'X' }])).toBe('1:X');
});

/* ---------- 预设已写入槽位表（内置列表「已写入」徽标的数据源） ---------- */

test('writtenSlotsByTitle：只认 exists 且带 title 的槽位，同名多槽升序合并', () => {
  const m = writtenSlotsByTitle([
    { slot: 3, exists: true, title: 'Film Look' },
    { slot: 1, exists: true, title: 'Film Look' },
    { slot: 2, exists: true }, // 缺 title：忽略
    { slot: 4, exists: false, title: 'Night' }, // 未占用：忽略
    { slot: 5, exists: true, title: 'Night' },
  ]);
  expect(m.get('Film Look')).toEqual([1, 3]);
  expect(m.get('Night')).toEqual([5]);
  expect(m.get('missing')).toBeUndefined();
});

test('writtenSlotsByTitle：title 精确等值，大小写与空白差异不匹配', () => {
  const m = writtenSlotsByTitle([{ slot: 1, exists: true, title: 'film look ' }]);
  expect(m.has('Film Look')).toBe(false);
  expect(m.get('film look ')).toEqual([1]);
});

test('writtenSlotsByTitle：空表返回空映射', () => {
  expect(writtenSlotsByTitle([]).size).toBe(0);
});
