// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 步骤卡状态胶囊与摘要的纯函数：原厂固件（校验态）、存储卡（目标×相位）、
   选择功能（满选/自定义）——判定顺序即本文件的测试顺序。 */
import { afterEach, expect, test } from 'vitest';
import type { CardInfo, FeatureInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import {
  cardBadgeOf,
  featBadgeOf,
  srcBadgeOf,
  srcSummaryOf,
  type Badge,
  type CardBadgeInput,
} from './stepBadge';

setLang('zh');
afterEach(() => setLang('zh'));

test('原厂固件的胶囊与摘要：空 / 校验中 / 就绪 / 失败 / 找不到', () => {
  expect(srcBadgeOf('empty')).toBeNull();
  expect(srcBadgeOf('wait')).toEqual({ text: '校验中…', tone: 'busy' });
  expect(srcBadgeOf('ok')).toEqual({ text: '已就绪', tone: 'ok' });
  expect(srcBadgeOf('bad')).toEqual({ text: '校验失败', tone: 'warn' });
  expect(srcBadgeOf('missing')).toEqual({ text: '找不到文件', tone: 'warn' });
  expect(srcSummaryOf('ok', 'C:\\WL\\Z_30_0120.bin')).toBe('Z_30_0120.bin · 已校验');
  expect(srcSummaryOf('ok', '')).toBe('');
  expect(srcSummaryOf('bad', 'C:/x.bin')).toBe('校验失败');
});

test('存储卡的胶囊：未选择 / 检测中 / 待授权 / 需重刷 / 新卡 / 待相机更新 / 已安装', () => {
  const at = (over: Partial<CardBadgeInput>): Badge =>
    cardBadgeOf({ card: null, status: null, phase: 'fresh', hasTarget: true, busy: false, ...over });
  expect(at({ hasTarget: false })).toEqual({ text: '未选择', tone: 'warn' });
  expect(at({ busy: true })).toEqual({ text: '检测中…', tone: 'busy' });
  expect(at({ card: { ok: false, status: 'access' }, status: 'access' })).toEqual({ text: '待授权', tone: 'warn' });
  expect(at({ card: { ok: true, status: 'mismatch' }, status: 'mismatch', phase: 'loader-refresh' })).toEqual({ text: '需重刷', tone: 'warn' });
  const fresh = { ok: true, status: 'missing' } as CardInfo;
  expect(at({ card: fresh, status: 'missing' })).toEqual({ text: '新卡', tone: 'warn' });
  // 本地文件夹目标没有「卡」的概念：fresh 显示「未安装」而不是「新卡」
  expect(at({ card: fresh, status: 'missing', folder: true })).toEqual({ text: '未安装', tone: 'warn' });
  expect(at({ card: fresh, status: 'missing', phase: 'awaiting-camera' })).toEqual({ text: '待相机更新', tone: 'warn' });
  expect(at({ card: fresh, status: 'missing', phase: 'patch-update' })).toEqual({ text: '已安装', tone: 'ok' });
});

test('选择功能的摘要与胶囊：满选 / 自定义 / 一项没选 / 功能信息未到', () => {
  const info: FeatureInfo = { presets: ['full', 'a', 'b'], full: ['a', 'b'], titles: {}, mods: [] };
  expect(featBadgeOf(info, { full: true })).toEqual({ summary: '全部功能 · 2 项', badge: { text: '2 项', tone: 'ok' } });
  expect(featBadgeOf(info, { a: true })).toEqual({ summary: '自定义 · 已选 1 项', badge: { text: '1 项', tone: 'ok' } });
  expect(featBadgeOf(info, {})).toEqual({ summary: '自定义 · 已选 0 项', badge: { text: '0 项', tone: 'warn' } });
  expect(featBadgeOf(null, { full: true })).toEqual({ summary: '', badge: null });
});
