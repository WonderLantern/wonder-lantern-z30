// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* target 纯函数：路径/卡状态判定（既有）+ installPhaseOf 真值表（每行一条测试）。 */
import { expect, test } from 'vitest';
import type { CardInfo } from '../bridge/types';
import { cardStatusOf, installPhaseOf, joinPath, nextActionOf, outputPath } from './target';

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

/** 最小卡对象字面量：只含 installPhaseOf 读取的字段。 */
function card(over: Partial<CardInfo>): CardInfo {
  return { ok: true, ...over };
}

test("installPhaseOf：source 'none' + missing + 无 WL.PATCH → fresh", () => {
  expect(installPhaseOf(card({ status: 'missing', source: 'none', has_patch: false }))).toBe('fresh');
});

test("installPhaseOf：source 'WL-LOADER.JSON' + present + 无 WL.PATCH → awaiting-camera", () => {
  expect(installPhaseOf(card({ status: 'present', source: 'WL-LOADER.JSON', has_patch: false }))).toBe('awaiting-camera');
});

test("installPhaseOf：source 'WL.LOG' + match + 无 WL.PATCH → patch-first", () => {
  expect(installPhaseOf(card({ status: 'match', source: 'WL.LOG', has_patch: false }))).toBe('patch-first');
});

test("installPhaseOf：source 'WL.LOG' + match + 有 WL.PATCH → patch-update", () => {
  expect(installPhaseOf(card({ status: 'match', source: 'WL.LOG', has_patch: true }))).toBe('patch-update');
});

test("installPhaseOf：source 'WL.LOG (legacy)' + mismatch → loader-refresh（旧格式日志身份不可证，后端总是配 mismatch）", () => {
  expect(installPhaseOf(card({ status: 'mismatch', source: 'WL.LOG (legacy)', has_patch: false }))).toBe('loader-refresh');
});

test("installPhaseOf：source 'EG209020.json'（手工拷贝的套件报告）+ match + 无 WL.PATCH → awaiting-camera", () => {
  expect(installPhaseOf(card({ status: 'match', source: 'EG209020.json', has_patch: false }))).toBe('awaiting-camera');
});

test("installPhaseOf：source 'WL-LOADER.JSON' + mismatch + 有 WL.PATCH → loader-refresh（mismatch 优先）", () => {
  expect(installPhaseOf(card({ status: 'mismatch', source: 'WL-LOADER.JSON', has_patch: true }))).toBe('loader-refresh');
});

test("installPhaseOf：病理组合 source 'none' + unknown + 有 WL.PATCH → fresh（无运行记录不据 WL.PATCH 判定）", () => {
  expect(installPhaseOf(card({ status: 'unknown', source: 'none', has_patch: true }))).toBe('fresh');
});
