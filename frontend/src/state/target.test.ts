// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test } from 'vitest';
import type { CardInfo } from '../bridge/types';
import { cardStatusOf, joinPath, nextActionOf, outputPath } from './target';

test('outputPath 保留 /Volumes/ 卷名尾空格，其余 trim', () => {
  expect(outputPath('/Volumes/NIKON Z 30 ')).toBe('/Volumes/NIKON Z 30 ');
  expect(outputPath('  E:\\z30\\  ')).toBe('E:\\z30\\');
});

test('joinPath 按 base 分隔符拼接', () => {
  expect(joinPath('E:\\z30', 'LUT/LUT02.YF4')).toBe('E:\\z30\\LUT\\LUT02.YF4');
  expect(joinPath('/out/', 'lut.bin')).toBe('/out/lut.bin');
  expect(joinPath('', 'lut.bin')).toBe('lut.bin');
});

test('cardStatusOf 覆盖 access/match/mismatch/legacy/present/missing/unknown/null', () => {
  expect(cardStatusOf(null)).toBeNull();
  expect(cardStatusOf({ ok: false, status: 'access', key: 'card_access' })).toBe('access');
  expect(cardStatusOf({ ok: true, status: 'match' })).toBe('match');
  expect(cardStatusOf({ ok: true, status: 'mismatch' })).toBe('mismatch');
  expect(cardStatusOf({ ok: true, status: 'legacy' })).toBe('legacy');
  expect(cardStatusOf({ ok: true, status: 'present' })).toBe('present');
  expect(cardStatusOf({ ok: false, status: 'missing' })).toBe('missing');
  expect(cardStatusOf({ ok: false, status: 'unknown' })).toBe('unknown');
});

test('nextActionOf：匹配→patch，不匹配默认 loader、override 时 patch', () => {
  const match: CardInfo = { ok: true, status: 'match' };
  const mismatch: CardInfo = { ok: true, status: 'mismatch' };
  expect(nextActionOf(match, null, true)).toBe('patch');
  expect(nextActionOf(match, 'loader', true)).toBe('loader');
  expect(nextActionOf(mismatch, null, true)).toBe('loader');
  expect(nextActionOf(mismatch, 'patch', true)).toBe('patch');
  // legacy / present 默认 patch，可被强制 loader（旧 action 分支表逐字等价）
  expect(nextActionOf({ ok: true, status: 'legacy' }, null, true)).toBe('patch');
  expect(nextActionOf({ ok: true, status: 'legacy' }, 'loader', true)).toBe('loader');
  expect(nextActionOf({ ok: true, status: 'present' }, null, true)).toBe('patch');
  expect(nextActionOf({ ok: true, status: 'present' }, 'loader', true)).toBe('loader');
  // missing / unknown 默认 loader，可被强制 patch
  expect(nextActionOf({ ok: false, status: 'missing' }, null, true)).toBe('loader');
  expect(nextActionOf({ ok: false, status: 'missing' }, 'patch', true)).toBe('patch');
  expect(nextActionOf({ ok: false, status: 'unknown' }, 'patch', true)).toBe('patch');
  // access 待决、无卡、不支持 → null
  expect(nextActionOf({ ok: false, status: 'access' }, null, true)).toBeNull();
  expect(nextActionOf(null, null, true)).toBeNull();
  expect(nextActionOf(match, null, false)).toBeNull();
});
