// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test, vi } from 'vitest';
import { resolveBridge, setBridgeForTesting } from '../bridge/api';
import { createMockApi, parseScenarios } from './mockApi';

function asRec(r: unknown): Record<string, unknown> {
  return r && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : {};
}

afterEach(() => {
  window.location.hash = '';
  setBridgeForTesting(null);
  vi.useRealTimers();
});

test('默认场景：inspect_card E:\\ 返回时刻①未安装且 16 个空 NP3 槽', async () => {
  const api = createMockApi();
  const card = asRec(await api.call('inspect_card', ['E:\\']));
  expect(card).toMatchObject({
    ok: true, status: 'missing', has_patch: false,
    source: 'none', last_load_status: null, last_load_status_text: null,
  });
  const slots = asRec(await api.call('inspect_np3_slots', ['E:\\']));
  const np3 = slots.np3_slots as { exists: boolean }[];
  expect(np3).toHaveLength(16);
  expect(np3.every(s => !s.exists)).toBe(true);
  await expect(api.call('example_sound', [0])).resolves.toMatchObject({ ok: false });
});

test('parseScenarios 从 hash 与 search 识别旗标', () => {
  expect(parseScenarios('#mock+access', '')).toEqual({ mock: true, overflow: false, access: true, sound: false, ran: false, done: false, badsrc: false });
  expect(parseScenarios('', '?wl=mock+sound')).toEqual({ mock: true, overflow: false, access: false, sound: true, ran: false, done: false, badsrc: false });
  expect(parseScenarios('#overflow', '')).toEqual({ mock: false, overflow: true, access: false, sound: false, ran: false, done: false, badsrc: false });
  expect(parseScenarios('#mock+ran', '')).toEqual({ mock: true, overflow: false, access: false, sound: false, ran: true, done: false, badsrc: false });
  expect(parseScenarios('#mock+done+badsrc', '')).toEqual({ mock: true, overflow: false, access: false, sound: false, ran: false, done: true, badsrc: true });
  expect(parseScenarios('', '')).toEqual({ mock: false, overflow: false, access: false, sound: false, ran: false, done: false, badsrc: false });
});

test('+ran 场景：卡上返回 WL.LOG 相机运行记录', async () => {
  window.location.hash = '#mock+ran';
  const api = createMockApi();
  const card = asRec(await api.call('inspect_card', ['E:\\']));
  expect(card).toMatchObject({
    ok: true, status: 'match', source: 'WL.LOG',
    last_load_status: 1, last_load_status_text: 'loaded', has_patch: false,
  });
});

test('+done 场景：WL.LOG 且卡上已带补丁（patch-update 态）', async () => {
  window.location.hash = '#mock+done';
  const api = createMockApi();
  const card = asRec(await api.call('inspect_card', ['E:\\']));
  expect(card).toMatchObject({
    ok: true, status: 'match', source: 'WL.LOG',
    last_load_status: 1, last_load_status_text: 'loaded', has_patch: true,
  });
});

test('+badsrc 场景：check_source 返回校验失败', async () => {
  window.location.hash = '#mock+badsrc';
  const api = createMockApi();
  await expect(api.call('check_source', ['C:/WL/Z_30_0120.bin'])).resolves.toBe('bad');
});

test('boot settings 含 language/theme 且默认 auto', async () => {
  const api = createMockApi();
  const boot = await api.boot();
  expect(boot.settings).toMatchObject({ language: 'auto', theme: 'auto' });
  expect(boot.language).toBe('zh');
});

test('save_settings 持久化 language/theme 且 boot 可见', async () => {
  const api = createMockApi();
  await expect(api.save_settings({ language: 'en', theme: 'dark' }))
    .resolves.toMatchObject({ language: 'en', theme: 'dark' });
  const boot = await api.boot();
  expect(boot.settings).toMatchObject({ language: 'en', theme: 'dark' });
  expect(boot.language).toBe('en');
});

test('loader 构建成功后卡状态推进为时刻②', async () => {
  const api = createMockApi();
  await expect(api.call('build', ['loader'])).resolves.toMatchObject({ ok: true });
  const card = asRec(await api.call('inspect_card', ['E:\\']));
  expect(card).toMatchObject({
    ok: true, status: 'match', source: 'WL-LOADER.JSON',
    card_version: '2.2', expected_version: '2.2', has_patch: true,
    last_load_status: null,
  });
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

test('模拟后端的其余方法：构建、预览、np3、设置合并与 choose 家族', async () => {
  const api = createMockApi();
  await expect(api.call('check_source')).resolves.toBe('ok');
  await expect(api.call('list_drives')).resolves.toHaveLength(1);
  await expect(api.call('build', ['loader'])).resolves.toMatchObject({ ok: true, files: ['E:\\EG209020.BIN'] });
  await expect(api.call('build', ['patch'])).resolves.toMatchObject({ ok: true, files: ['E:\\Z30\\WL.PATCH'] });
  await expect(api.call('preview_lut')).resolves.toMatchObject({ ok: true, size: 2 });
  await expect(api.call('convert_builtin_lut')).resolves.toMatchObject({ ok: false, key: 'lut_failed', detail: 'preview' });
  await expect(api.call('inspect_np3_file', ['C:/x/Flex.np3'])).resolves.toMatchObject({ ok: true, stem: 'MockNP3', name: 'Flex.np3', version: '0310' });
  await expect(api.call('convert_cloud_np3')).resolves.toMatchObject({ ok: false, key: 'np3_failed' });
  await expect(api.call('delete_cloud_np3_slot', ['E:\\', 3])).resolves.toMatchObject({ ok: true });
  await expect(api.call('no_such_method')).resolves.toMatchObject({ ok: false, key: 'failed', detail: 'preview' });
  const boot = await api.boot();
  expect(boot).toMatchObject({ language: 'zh', builder: 'preview', frozen: false, selection: null });
  expect(boot.mirrors).toHaveLength(3);
  expect(boot.settings).toMatchObject({ mirror: 'auto', advanced: false });
  await expect(api.speed_state()).resolves.toMatchObject({ running: false, best: 'ghproxy' });
  await expect(api.speed_test()).resolves.toMatchObject({ running: false, best: '' });
  await expect(api.commits()).resolves.toMatchObject({ ok: true });
  await expect(api.save_settings({ mirror: 'ghfast', advanced: true })).resolves.toMatchObject({ mirror: 'ghfast', advanced: true });
  // 合并而非整体替换：未提及的字段保留
  await expect(api.save_settings({})).resolves.toMatchObject({ mirror: 'ghfast', advanced: true });
  await expect(api.versions()).resolves.toMatchObject({ online: true, stale: false });
  await expect(api.choose_source()).resolves.toBeNull();
  await expect(api.choose_folder('E:\\')).resolves.toBeNull();
  await expect(api.choose_cube()).resolves.toBeNull();
  await expect(api.choose_np3()).resolves.toEqual([]);
  await expect(api.sample_images()).resolves.toEqual([]);
  await expect(api.open_folder('E:\\')).resolves.toBe(true);
  await expect(api.open_url('https://x')).resolves.toBe(true);
  await expect(api.builder_update()).resolves.toMatchObject({ ok: true, newer: false });
  await expect(api.cancel_download()).resolves.toBe(true);
  await expect(api.shutdown()).resolves.toBeUndefined();
  await expect(api.version_status()).resolves.toMatchObject({ state: 'idle' });
});

test('select_version 模拟下载：200ms 增量直至就绪并携带方法表', async () => {
  vi.useFakeTimers();
  const api = createMockApi();
  await api.select_version({ kind: 'release', name: 'v0.7.0', sha: 'x' });
  await expect(api.version_status()).resolves.toMatchObject({ state: 'downloading', done: 0, total: 12900000 });
  await vi.advanceTimersByTimeAsync(200);
  await expect(api.version_status()).resolves.toMatchObject({ state: 'downloading', done: 2500000 });
  // 5 个 tick 后累计 15 000 000 ≥ 12 900 000 → ready
  await vi.advanceTimersByTimeAsync(1000);
  const st = await api.version_status();
  expect(st).toMatchObject({ state: 'ready', sel: { name: 'v0.7.0' } });
  expect(st.methods).toContain('convert_lut');
  expect(st.methods).toContain('inspect_cube');
  await expect(api.cancel_download()).resolves.toBe(true);
});
