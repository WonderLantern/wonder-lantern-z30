// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
  expect(parseScenarios('#mock+access', '')).toEqual({ mock: true, overflow: false, access: true, sound: false, sndfill: false, ran: false, done: false, badsrc: false, np3fill: false, np3files: false, samples: false, noloader: false });
  expect(parseScenarios('', '?wl=mock+sound')).toEqual({ mock: true, overflow: false, access: false, sound: true, sndfill: false, ran: false, done: false, badsrc: false, np3fill: false, np3files: false, samples: false, noloader: false });
  expect(parseScenarios('#overflow', '')).toEqual({ mock: false, overflow: true, access: false, sound: false, sndfill: false, ran: false, done: false, badsrc: false, np3fill: false, np3files: false, samples: false, noloader: false });
  expect(parseScenarios('#mock+ran', '')).toEqual({ mock: true, overflow: false, access: false, sound: false, sndfill: false, ran: true, done: false, badsrc: false, np3fill: false, np3files: false, samples: false, noloader: false });
  expect(parseScenarios('#mock+done+badsrc', '')).toEqual({ mock: true, overflow: false, access: false, sound: false, sndfill: false, ran: false, done: true, badsrc: true, np3fill: false, np3files: false, samples: false, noloader: false });
  expect(parseScenarios('#mock+noloader', '')).toEqual({ mock: true, overflow: false, access: false, sound: false, sndfill: false, ran: false, done: false, badsrc: false, np3fill: false, np3files: false, samples: false, noloader: true });
  expect(parseScenarios('', '')).toEqual({ mock: false, overflow: false, access: false, sound: false, sndfill: false, ran: false, done: false, badsrc: false, np3fill: false, np3files: false, samples: false, noloader: false });
});

test('+samples 场景：窗口层给出一张样图，构建后端的 call 不认识 sample_images', async () => {
  window.location.hash = '#mock+samples';
  const api = createMockApi();
  await expect(api.sample_images()).resolves.toMatchObject([{ id: 'blue' }]);
  expect(Array.isArray(await api.call('sample_images'))).toBe(false);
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
  await expect(api.call('inspect_np3_file', ['C:/x/Flex.np3'])).resolves.toMatchObject({ ok: true, stem: 'Flex', name: 'Flex.np3', version: '0310' });
  await expect(api.call('convert_cloud_np3')).resolves.toMatchObject({ ok: true });
  await expect(api.call('delete_cloud_np3_slot', ['E:\\', 3])).resolves.toMatchObject({ ok: true });
  await expect(api.call('no_such_method')).resolves.toMatchObject({ ok: false, key: 'failed', detail: 'preview' });
  const boot = await api.boot();
  expect(boot).toMatchObject({ language: 'zh', builder: 'preview', frozen: false, selection: null });
  expect(boot.mirrors).toHaveLength(3);
  expect(boot.settings).toMatchObject({ mirror: 'auto', advanced: false, confirm_delete: true });
  await expect(api.speed_state()).resolves.toMatchObject({ running: false, best: 'ghproxy' });
  await expect(api.speed_test()).resolves.toMatchObject({ running: false, best: '' });
  await expect(api.commits()).resolves.toMatchObject({ ok: true });
  await expect(api.save_settings({ mirror: 'ghfast', advanced: true })).resolves.toMatchObject({ mirror: 'ghfast', advanced: true });
  await expect(api.save_settings({ confirm_delete: false })).resolves.toMatchObject({ confirm_delete: false });
  // 合并而非整体替换：未提及的字段保留
  await expect(api.save_settings({})).resolves.toMatchObject({ mirror: 'ghfast', advanced: true, confirm_delete: false });
  await expect(api.versions()).resolves.toMatchObject({ online: true, stale: false });
  await expect(api.choose_source()).resolves.toBeNull();
  // 预览对话框固定返回尼康卷名（尾空格保留），点「选择文件夹…」真实改目标
  await expect(api.choose_folder('E:\\')).resolves.toBe('/Volumes/NIKON Z 30 ');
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

test('parseScenarios 识别 np3fill / np3files', () => {
  expect(parseScenarios('#mock+np3fill', '')).toMatchObject({ np3fill: true, np3files: false });
  expect(parseScenarios('', '?wl=mock+np3files')).toMatchObject({ np3fill: false, np3files: true });
});

test('np3fill 场景：B01、B02 卡上已有', async () => {
  window.location.hash = '#mock+np3fill';
  const slots = asRec(await createMockApi().call('inspect_np3_slots')).np3_slots as { slot: number; exists: boolean; title?: string }[];
  expect(slots.filter(s => s.exists).map(s => [s.slot, s.title])).toEqual([[1, 'Warm Amber'], [2, 'Cine Teal']]);
});

test('云创色彩写入与删除维护卡上槽位表，回复带最新 np3_slots', async () => {
  const api = createMockApi();
  const w = asRec(await api.call('convert_cloud_np3', ['builtin:cine-teal', 'C:/n', 2, 'Cine Teal']));
  expect(w).toMatchObject({ ok: true, title: 'Cine Teal' });
  expect((w.np3_slots as { slot: number; exists: boolean }[]).filter(s => s.exists).map(s => s.slot)).toEqual([2]);
  const d = asRec(await api.call('delete_cloud_np3_slot', ['C:/n', 2]));
  expect((d.np3_slots as { exists: boolean }[]).filter(s => s.exists)).toHaveLength(0);
});

test('ran 场景：LUT01 卡上已有；delete_lut_slot 清空该槽并回最新 lut_slots', async () => {
  window.location.hash = '#mock+ran';
  const api = createMockApi();
  const existsOf = async (): Promise<number[]> => ((asRec(await api.call('inspect_card', ['E:\\'])).lut_slots as { slot: number; exists: boolean }[]) ?? []).filter(s => s.exists).map(s => s.slot);
  expect(await existsOf()).toEqual([1]);
  const d = asRec(await api.call('delete_lut_slot', ['E:\\', 1]));
  expect(d.ok).toBe(true);
  expect((d.lut_slots as { exists: boolean }[]).filter(s => s.exists)).toHaveLength(0);
  expect(await existsOf()).toEqual([]);
});

test('move_lut_slot / move_cloud_np3_slot：换槽后检查回复跟着变', async () => {
  window.location.hash = '#mock+np3fill';
  const api = createMockApi();
  const w = asRec(await api.call('move_cloud_np3_slot', ['E:\\', 1, 2]));
  expect(w).toMatchObject({ ok: true, swapped: true });
  expect(Array.isArray(w.np3_slots)).toBe(true);
  const slots = asRec(await api.call('inspect_np3_slots', ['E:\\']));
  expect((slots.np3_slots as { slot: number; exists: boolean; title?: string }[]).filter(s => s.exists).map(s => [s.slot, s.title]))
    .toEqual([[1, 'Cine Teal'], [2, 'Warm Amber']]);
  const m = asRec(await api.call('move_cloud_np3_slot', ['E:\\', 1, 5]));
  expect(m).toMatchObject({ ok: true, swapped: false });
  const after = asRec(await api.call('inspect_np3_slots', ['E:\\']));
  expect((after.np3_slots as { slot: number; exists: boolean }[]).filter(s => s.exists).map(s => s.slot))
    .toEqual([2, 5]);
  expect(((after.np3_slots as { slot: number; title?: string }[]).find(s => s.slot === 5))?.title).toBe('Cine Teal');
  window.location.hash = '#mock+ran';
  const api2 = createMockApi();
  const mv = asRec(await api2.call('move_lut_slot', ['E:\\', 1, 4]));
  expect(mv).toMatchObject({ ok: true, swapped: false });
  const card = asRec(await api2.call('inspect_card', ['E:\\']));
  expect(card.lut_slots).toEqual([{ slot: 4, exists: true, title: 'Film' }]);
});

test('np3files 场景：选文件入口返回三个文件；initial 带 3 个内置配方；相机名取自文件名', async () => {
  window.location.hash = '#mock+np3files';
  const api = createMockApi();
  await expect(api.choose_np3()).resolves.toEqual(['C:/n/Warm_Amber.NP3', 'C:/n/Cinematic_Teal.NP3', 'C:/n/Clean_Skin.NP3']);
  expect(asRec(await api.call('initial')).builtin_np3).toHaveLength(3);
  await expect(api.call('inspect_np3_file', ['C:/n/Cinematic_Teal.NP3'])).resolves.toMatchObject({ ok: true, stem: 'Cinematic_Teal', name: 'Cinematic_Teal.NP3' });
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

test('noloader 场景：生成加载器后卡上仍读不到加载记录（时刻②点「继续」被拦下）', async () => {
  window.location.hash = '#mock+noloader';
  const api = createMockApi();
  await expect(api.call('build', ['loader'])).resolves.toMatchObject({ ok: true });
  expect(asRec(await api.call('inspect_card', ['E:\\']))).toMatchObject({ source: 'none' });
});

test('parseScenarios 识别 sndfill（不含 sound）', () => {
  expect(parseScenarios('#mock+sndfill', '')).toMatchObject({ sndfill: true, sound: false });
  expect(parseScenarios('', '?wl=mock+sound')).toMatchObject({ sndfill: false });
});

test('sndfill 场景：主快门声、位置 1、4 已有；read_sound 回 WAV，空位置回 sound_missing', async () => {
  window.location.hash = '#mock+sndfill';
  const api = createMockApi();
  const slots = asRec(await api.call('inspect_sound_slots', ['E:\\'])).sound_slots as { slot: string; exists: boolean; duration_ms?: number }[];
  expect(slots.filter(s => s.exists).map(s => [s.slot, s.duration_ms])).toEqual([['root', 900], ['1', 1000], ['4', 600]]);
  await expect(api.call('read_sound', ['E:\\', 1])).resolves.toMatchObject({ ok: true, rel: 'SHUTTER/1.WAV', duration_ms: 1000 });
  await expect(api.call('read_sound', ['E:\\', '3'])).resolves.toEqual({ ok: false, key: 'sound_missing' });
  await expect(api.call('inspect_sound_slots', [''])).resolves.toEqual({ ok: false, sound_slots: [] });
});

test('写入后位置表更新：save_sound 成功的位置变为已有，回复带卡上相对路径', async () => {
  window.location.hash = '#mock+sound';
  const api = createMockApi();
  const wav = asRec(await api.call('example_sound', [0])).data_b64 as string;
  const sv = asRec(await api.call('save_sound', ['E:\\', 1, wav, false]));
  expect(sv).toMatchObject({ ok: true, folder: 'E:\\', rel: 'SHUTTER/1.WAV', duration_ms: 500, bytes: 8044 });
  const slots = asRec(await api.call('inspect_sound_slots', ['E:\\'])).sound_slots as { slot: string; exists: boolean }[];
  expect(slots.filter(s => s.exists).map(s => s.slot)).toEqual(['1']);
});
