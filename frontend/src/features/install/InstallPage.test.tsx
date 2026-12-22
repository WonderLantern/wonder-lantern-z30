// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 构建页 + 设置/版本模态框的行为测试（Task 8）：
   源检查、写入判定与三时刻展示、设置保存与错误文案、版本选择轮询。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { SettingsModal } from '../../app/SettingsModal';
import { VersionModal } from '../../app/VersionModal';
import { has, setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BootInfo, CardInfo, FeatureInfo, VersionsInfo } from '../../bridge/types';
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
const MISMATCH: CardInfo = { ok: true, status: 'mismatch', card_version: '1.0.0', expected_version: '1.2.0' };

const INFO: FeatureInfo = {
  presets: ['full', 'liveview-dual', 'shutter-sound', 'm900'],
  full: ['liveview-dual', 'shutter-sound', 'm900'],
  titles: { zh: { full: '全部功能', 'liveview-dual': '直方图＋水平仪', 'shutter-sound': '自定义快门声', m900: 'M 档 900 秒' }, en: {} },
  labels: { zh: {}, en: {} },
  mods: [],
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
function seedReady(card: CardInfo): BuilderBridge {
  seedApp({
    info: INFO,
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

test('源含固件且卡匹配：显示写入功能按钮且可用', () => {
  const bridge = seedReady(MATCH);
  render(<InstallPage bridge={bridge} />);
  const go = screen.getByRole('button', { name: '写入功能' }) as HTMLButtonElement;
  expect(go.disabled).toBe(false);
  expect(screen.getByText('→ E:\\Z30\\WL.PATCH')).toBeTruthy();
});

test('版本不匹配且未覆盖：显示 loader 提示而非写入', () => {
  const bridge = seedReady(MISMATCH);
  render(<InstallPage bridge={bridge} />);
  const go = screen.getByRole('button', { name: '生成加载器固件' }) as HTMLButtonElement;
  expect(go.disabled).toBe(false);
  expect(screen.queryByRole('button', { name: '写入功能' })).toBeNull();
  const verdict = screen.getByRole('button', { name: '重新检测' }).closest('.verdict');
  expect(verdict?.textContent).toContain('卡上加载器版本旧了，需要重新刷入');
  expect(verdict?.textContent).toContain('v1.0.0 → v1.2.0');
  expect(screen.getByText('生成固件到卡上')).toBeTruthy();
  expect(screen.queryByText('全部功能')).toBeNull();
});

test('写入成功显示完成态与打开文件夹按钮', async () => {
  const bridge = seedReady(MATCH);
  bridge.call = vi.fn(async (method: string) =>
    method === 'build'
      ? {
          ok: true,
          job: 'patch',
          files: ['Z30/EG209020.BIN'],
          sha256: SHA,
          patch_bytes: 4096,
          mods: [],
          folder: 'E:\\',
          fat32_compat: false,
        }
      : null,
  );
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '写入功能' }));
  expect(screen.getByText('正在构建…')).toBeTruthy();
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '打开文件夹' }));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
  expect(document.querySelector('details')?.textContent).toContain('SHA-256');
  await act(async () => {
    await Promise.resolve();
  });
});

test('设置模态框保存调用 save_settings 且失败时显示错误文案', async () => {
  seedApp({
    mirrors: [
      { id: 'gh', name: 'GitHub' },
      { id: 'jsd', name: 'jsDelivr' },
    ],
    settings: { mirror: 'auto', custom_prefix: '', advanced: false },
  });
  const bridge = baseBridge();
  bridge.save_settings = vi.fn(async (s: unknown) => {
    const upd = s as { mirror?: string };
    if (upd.mirror === 'jsd') return { ok: false, key: 'failed', detail: 'boom' };
    return { mirror: upd.mirror ?? 'auto', custom_prefix: '', advanced: false };
  });
  setBridgeForTesting(bridge);
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  fireEvent.click(screen.getByRole('radio', { name: /jsDelivr/ }));
  await waitFor(() => expect(screen.getByText('失败：boom')).toBeTruthy());
  fireEvent.click(screen.getByRole('radio', { name: /GitHub/ }));
  await waitFor(() => expect(bridge.save_settings).toHaveBeenLastCalledWith({ mirror: 'gh' }));
  expect(screen.getByRole('radio', { name: /GitHub/ }).getAttribute('aria-checked')).toBe('true');
});

test('版本模态框：选择后轮询进度，ready 后方法表更新', async () => {
  vi.useFakeTimers();
  const onClose = vi.fn();
  const vers: VersionsInfo = {
    online: true,
    error: '',
    mirror: 'auto',
    checked_at: 0,
    stale: false,
    latest: { name: 'v1.2.0', sha: SHA },
    releases: [{ name: 'v1.2.0', sha: SHA }],
    tags: [],
    branches: [],
    downloaded: [{ sha: SHA, label: 'v1.2.0', cached: true }],
    builtin: { label: 'local', is_latest: false },
  };
  seedApp({ frozen: false, vers });
  const bridge = baseBridge();
  bridge.versions = vi.fn(async () => vers);
  bridge.select_version = vi.fn(async () => ({ ok: true }));
  let polls = 0;
  bridge.version_status = vi.fn(async () => {
    polls += 1;
    return polls === 1
      ? { state: 'downloading', sel: { kind: 'release', name: 'v1.2.0', sha: SHA }, done: 50, total: 100, mirror: 'gh' }
      : { state: 'ready', sel: { kind: 'release', name: 'v1.2.0', sha: SHA }, methods: ['inspect_card', 'convert_lut'], label: 'v1.2.0' };
  });
  bridge.call = vi.fn(async (method: string) =>
    method === 'initial'
      ? {
          presets: ['full'],
          full: [],
          titles: { zh: {}, en: {} },
          labels: { zh: {}, en: {} },
          mods: [],
          source: 'C:/WL/Z_30_0120.bin',
          drives: [],
          outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' },
          builtin_luts: [],
        }
      : null,
  );
  setBridgeForTesting(bridge);
  render(<VersionModal bridge={bridge} open onClose={onClose} />);
  fireEvent.click(screen.getByRole('button', { name: /v1\.2\.0/ }));
  expect(onClose).toHaveBeenCalled();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(bridge.select_version).toHaveBeenCalledWith({ kind: 'release', name: 'v1.2.0', sha: SHA });
  expect(appStore.getState().vstat.state).toBe('downloading');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000);
  });
  expect(appStore.getState().vstat.state).toBe('ready');
  expect(has('convert_lut')).toBe(true);
  expect(bridge.call.mock.calls.some(c => c[0] === 'initial')).toBe(true);
});
