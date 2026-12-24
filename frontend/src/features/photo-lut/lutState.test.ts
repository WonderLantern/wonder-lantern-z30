// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LUT 槽位纯函数：槽位串折叠文案（队列绑定模型下的脚注写入目标）、预设的相机名。 */
import { expect, test } from 'vitest';
import { setLang } from '../../i18n/i18n';
import { foldSlots, lutCameraName } from './lutState';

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
