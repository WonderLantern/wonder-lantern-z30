// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位删除文案助手：槽位指称（带标题用引号括起、无标题只有编号；英文界面用弯引号）。 */
import { expect, test } from 'vitest';
import { setLang } from '../../i18n/i18n';
import { slotTarget } from './slotDelete';

test('slotTarget：带标题用「」括起，无标题只有编号', () => {
  expect(slotTarget('LUT', 3, 'Velvia 50')).toBe('LUT03「Velvia 50」');
  expect(slotTarget('B', 3, '')).toBe('B03');
});

test('slotTarget：英文界面用弯引号', () => {
  setLang('en');
  expect(slotTarget('LUT', 3, 'Velvia 50')).toBe('LUT03 “Velvia 50”');
  setLang('zh');
});
