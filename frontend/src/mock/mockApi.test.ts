// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test } from 'vitest';
import { resolveBridge, setBridgeForTesting } from '../bridge/api';
import { createMockApi, parseScenarios } from './mockApi';

function asRec(r: unknown): Record<string, unknown> {
  return r && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : {};
}

afterEach(() => {
  window.location.hash = '';
  setBridgeForTesting(null);
});

test('默认场景：inspect_card E:\\ 返回 match 且 16 个空 NP3 槽', async () => {
  const api = createMockApi();
  const card = asRec(await api.call('inspect_card', ['E:\\']));
  expect(card).toMatchObject({ ok: true, status: 'match', card_version: '2.2', has_patch: true });
  const slots = asRec(await api.call('inspect_np3_slots', ['E:\\']));
  const np3 = slots.np3_slots as { exists: boolean }[];
  expect(np3).toHaveLength(16);
  expect(np3.every(s => !s.exists)).toBe(true);
  await expect(api.call('example_sound', [0])).resolves.toMatchObject({ ok: false });
});

test('parseScenarios 从 hash 与 search 识别四个旗标', () => {
  expect(parseScenarios('#mock+access', '')).toEqual({ mock: true, overflow: false, access: true, sound: false });
  expect(parseScenarios('', '?wl=mock+sound')).toEqual({ mock: true, overflow: false, access: false, sound: true });
  expect(parseScenarios('#overflow', '')).toEqual({ mock: false, overflow: true, access: false, sound: false });
  expect(parseScenarios('', '')).toEqual({ mock: false, overflow: false, access: false, sound: false });
});

test('access 场景：inspect 回复携带 status access 与 card_access key', async () => {
  window.location.hash = '#mock+access';
  const api = createMockApi();
  await expect(api.call('inspect_card', ['E:\\'])).resolves.toMatchObject({
    ok: false, status: 'access', key: 'card_access', detail: 'E:\\',
  });
  await expect(api.call('inspect_np3_slots', ['E:\\'])).resolves.toMatchObject({
    ok: false, status: 'access', key: 'card_access',
  });
});

test('overflow 场景：builtin_luts 长度为 20', async () => {
  window.location.hash = '#mock+overflow';
  const api = createMockApi();
  const info = asRec(await api.call('initial'));
  expect(info.builtin_luts).toHaveLength(20);
});

test('sound 场景：example_sound ok 且 save_sound ok', async () => {
  window.location.hash = '#mock+sound';
  const api = createMockApi();
  const ex = asRec(await api.call('example_sound', [0]));
  expect(ex).toMatchObject({ ok: true, name: '示例 1.wav' });
  const wav = ex.data_b64 as string;
  expect(wav.length).toBeGreaterThan(100);
  const sv = asRec(await api.call('save_sound', ['E:\\', 1, wav, false]));
  expect(sv).toMatchObject({ ok: true, folder: 'E:\\', duration_ms: 500, bytes: 8044 });
});

test('resolveBridge 在 #mock 时接入 mock 后端', async () => {
  window.location.hash = '#mock';
  const b = await resolveBridge();
  const boot = await b.boot();
  expect(boot.builder).toBe('preview');
});
