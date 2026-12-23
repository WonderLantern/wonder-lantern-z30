// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 高级设置折叠区（Task 8）：默认收起与四项可见、勾选强制重刷后构建改为
   加载器并带 overwrite、附加模块开关移入高级区、结果详情按原始换行。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BootInfo, CardInfo, FeatureInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyInitial, initialTargetState, setFirmwareSource, targetStore } from '../../state/targetStore';
import { InstallPage } from './InstallPage';

const SHA = 'a'.repeat(40);
const DRIVE = {
  path: 'E:\\',
  name: 'E: (NIKON Z 30)',
  has_dcim: true,
  has_z30: true,
  has_loader_info: true,
  has_patch: false,
};
const MATCH: CardInfo = { ok: true, status: 'match', card_version: '1.2.0', expected_version: '1.2.0' };
/** 相位③：相机已更新过、卡上无新功能 → 主按钮为「更新功能」。 */
const PATCH_UPDATE: CardInfo = { ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: true, card_version: '1.2.0', expected_version: '1.2.0' };

const INFO: FeatureInfo = {
  presets: ['full', 'liveview-dual', 'shutter-sound', 'm900'],
  full: ['liveview-dual', 'shutter-sound', 'm900'],
  titles: { zh: { full: '全部功能', 'liveview-dual': '直方图＋水平仪', 'shutter-sound': '自定义快门声', m900: 'M 档 900 秒' }, en: {} },
  labels: { zh: {}, en: {} },
  mods: [],
};
const MODS_INFO: FeatureInfo = {
  presets: ['full', 'liveview-dual'],
  full: ['liveview-dual'],
  titles: { zh: { full: '全部功能', 'liveview-dual': '直方图＋水平仪' }, en: {} },
  labels: { zh: {}, en: {} },
  mods: [{ id: 'm1', title: '实验模块', file: 'mod.lua' }],
};

function baseBridge(): BuilderBridge {
  return {
    boot: vi.fn(async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '',
      code: '',
      settings: { mirror: 'auto', custom_prefix: '', advanced: false },
      frozen: false,
      mirrors: [],
      selection: null,
    })),
    save_settings: vi.fn(async () => null),
    versions: vi.fn(async () => null),
    commits: vi.fn(async () => null),
    select_version: vi.fn(async () => null),
    cancel_download: vi.fn(async () => null),
    version_status: vi.fn(async () => ({ state: 'idle' })),
    speed_state: vi.fn(async () => null),
    speed_test: vi.fn(async () => null),
    sample_images: vi.fn(async () => []),
    choose_source: vi.fn(async () => null),
    choose_folder: vi.fn(async () => null),
    choose_cube: vi.fn(async () => null),
    choose_np3: vi.fn(async () => []),
    open_folder: vi.fn(async () => null),
    open_url: vi.fn(async () => null),
    builder_update: vi.fn(async () => null),
    shutdown: vi.fn(async () => null),
    call: vi.fn(async () => null),
  };
}

function seedApp(over: Partial<AppState> = {}): void {
  appStore.setState(() => ({ ...initialAppState(), booted: true, ...over }));
  targetStore.setState(() => initialTargetState());
  setLang('zh');
  setMethods(['inspect_card', 'check_source', 'list_drives', 'build', 'convert_lut']);
}

/** 版本就绪、源已校验、单卡自动选中的构建页场景；卡信息由调用方给定。 */
function seedReady(card: CardInfo, info: FeatureInfo = INFO): BuilderBridge {
  seedApp({
    info,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'build'] },
    vers: {
      online: true,
      error: '',
      mirror: 'auto',
      checked_at: 0,
      stale: false,
      latest: null,
      releases: [],
      tags: [],
      branches: [],
      downloaded: [],
      builtin: { label: 'local', is_latest: false },
    },
  });
  setFirmwareSource('C:/WL/Z_30_0120.bin', 'ok');
  applyInitial({
    drives: [DRIVE],
    outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' },
    source: 'C:/WL/Z_30_0120.bin',
  });
  targetStore.setState(s => ({ ...s, versionReady: true, card }));
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  return bridge;
}

/** 本地文件夹场景：overwrite 不随卡模式自动带 true，便于断言强制重刷的
    效果（未勾选时 build 的 overwrite 为 false）。 */
function seedLocalReady(card: CardInfo, info: FeatureInfo = INFO): BuilderBridge {
  seedApp({
    info,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'build'] },
    vers: {
      online: true,
      error: '',
      mirror: 'auto',
      checked_at: 0,
      stale: false,
      latest: null,
      releases: [],
      tags: [],
      branches: [],
      downloaded: [],
      builtin: { label: 'local', is_latest: false },
    },
  });
  setFirmwareSource('C:/WL/Z_30_0120.bin', 'ok');
  applyInitial({
    drives: [],
    outputs: { patch: 'C:/WL/output/card', loader: '', lut: '', sound: '', np3: '' },
    source: 'C:/WL/Z_30_0120.bin',
  });
  targetStore.setState(s => ({ ...s, versionReady: true, card, mode: 'local', path: 'C:/WL/output/card' }));
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  return bridge;
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  setBridgeForTesting(null);
  setMethods([]);
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
  window.localStorage.clear();
});

test('高级区：默认收起，展开后四项可见，代码版本打开版本模态', () => {
  const bridge = seedReady(MATCH, MODS_INFO);
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByRole('button', { name: '高级设置' })).toBeTruthy();
  expect(screen.queryByText('代码版本')).toBeNull();
  expect(screen.queryByText('强制重刷加载器')).toBeNull();
  expect(screen.queryByText('附加模块')).toBeNull();
  expect(screen.queryByText('结果详情')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '高级设置' }));
  expect(screen.getByText('代码版本')).toBeTruthy();
  expect(screen.getByText('强制重刷加载器')).toBeTruthy();
  expect(screen.getByText('附加模块')).toBeTruthy();
  expect(screen.getByText('结果详情')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '代码版本' }));
  expect(appStore.getState().verModalOpen).toBe(true);
});

test('强制重刷：勾选后主按钮的构建改为加载器并带 overwrite', async () => {
  const bridge = seedLocalReady(PATCH_UPDATE);
  bridge.call = vi.fn(async (method: string) =>
    method === 'build'
      ? { ok: true, job: 'patch', files: ['Z30/WL.PATCH'], folder: 'C:/WL/output/card', sha256: SHA, patch_bytes: 4096, mods: [] }
      : PATCH_UPDATE,
  );
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '高级设置' }));
  const builds = (): unknown[][] => (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.filter(c => c[0] === 'build');
  // 未勾选：相位③主按钮按相位发 patch 任务，本地文件夹不带 overwrite。
  fireEvent.click(screen.getByRole('button', { name: '更新功能到 程序内置' }));
  await waitFor(() => expect(appStore.getState().result?.ok).toBe(true));
  expect((builds()[0][1] as unknown[])[0]).toBe('patch');
  expect((builds()[0][1] as unknown[])[4]).toBe(false);
  fireEvent.click(screen.getByLabelText('强制重刷加载器'));
  expect(appStore.getState().forceLoader).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '更新功能到 程序内置' }));
  await waitFor(() => expect((builds()[1]?.[1] as unknown[] | undefined)?.[0]).toBe('loader'));
  expect((builds()[1][1] as unknown[])[4]).toBe(true);
});

test('附加模块：开关移入高级区，选择器不再渲染', () => {
  const bridge = seedReady(MATCH, MODS_INFO);
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '自定义' }));
  expect(screen.queryAllByRole('button', { name: /实验模块/ })).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: '高级设置' }));
  const mod = screen.getByRole('button', { name: /实验模块/ });
  expect(mod.className).not.toContain('on');
  fireEvent.click(mod);
  expect(appStore.getState().mods.m1).toBe(true);
  expect(screen.getByRole('button', { name: /实验模块/ }).className).toContain('on');
});

test('结果详情：按原始换行显示，高级区展示 SHA 与文件列表', async () => {
  const bridge = seedReady(MATCH);
  bridge.call = vi.fn(async (method: string) =>
    method === 'build'
      ? { ok: true, job: 'loader', files: ['Z30/WL.PATCH', 'WL-LOADER.JSON'], folder: 'E:\\', resident_id: '0xf9eb127c', sha256: SHA, patch_bytes: 409864 }
      : MATCH,
  );
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '开始：生成加载器' }));
  await waitFor(() => expect(appStore.getState().result?.ok).toBe(true));
  const details = document.querySelector('.result details');
  expect(details?.textContent).toContain('\n');
  expect(getComputedStyle(details as Element).whiteSpace).toBe('pre-wrap');
  fireEvent.click(screen.getByRole('button', { name: '高级设置' }));
  const pre = document.querySelector('.adv pre');
  expect(pre?.textContent).toContain(SHA);
  expect(pre?.textContent).toContain('Z30/WL.PATCH');
});
