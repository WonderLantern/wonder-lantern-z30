// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { has, setBridgeForTesting, setMethods, type BuilderBridge } from '../bridge/api';
import type { BootInfo, VersionStatus } from '../bridge/types';
import { getLang, setLang } from '../i18n/i18n';
import { appStore, initialAppState } from '../state/appStore';
import { initialTargetState, targetStore } from '../state/targetStore';
import { App } from './App';

const drive = {
  path: 'E:\\',
  name: 'E: (NIKON Z 30)',
  has_dcim: true,
  has_z30: true,
  has_loader_info: true,
  has_patch: true,
};

afterEach(() => {
  cleanup();
  setBridgeForTesting(null);
  setMethods([]);
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
  delete document.documentElement.dataset.theme;
  window.localStorage.clear();
});

test('不带 mock 且桥缺席：推进计时器后仍渲染零假数据', async () => {
  vi.useFakeTimers();
  try {
    const never = {
      boot: () => new Promise<BootInfo>(() => undefined),
    } as unknown as BuilderBridge;
    render(<App bridge={never} />);
    await vi.advanceTimersByTimeAsync(8000);
    expect(screen.queryByText('E: (NIKON Z 30)')).toBeNull();
    expect(screen.queryByText('全部功能')).toBeNull();
    // 步骤壳是静态件（旧页面同款）：未启动也照常显示
    expect(screen.getByText('代码版本')).toBeTruthy();
    expect(appStore.getState().booted).toBe(false);
    // 外壳本身照常渲染：四个标签
    expect(screen.getAllByRole('tab')).toHaveLength(4);
  } finally {
    vi.useRealTimers();
  }
});

test('boot 成功后语言与设置进入状态，标签为四个', async () => {
  const b = {
    boot: async (): Promise<BootInfo> => ({
      language: 'en',
      builder: '1.2.3',
      code: 'preview',
      frozen: false,
      settings: { mirror: 'auto', custom_prefix: '', advanced: false },
      mirrors: [{ id: 'github', name: 'GitHub' }],
      selection: null,
    }),
    version_status: async (): Promise<VersionStatus> => ({ state: 'idle' }),
  } as unknown as BuilderBridge;
  render(<App bridge={b} />);
  await screen.findByRole('tab', { name: 'Build' });
  expect(getLang()).toBe('en');
  const s = appStore.getState();
  expect(s.booted).toBe(true);
  expect(s.builder).toBe('1.2.3');
  expect(s.code).toBe('preview');
  expect(s.settings.mirror).toBe('auto');
  expect(s.mirrors).toEqual([{ id: 'github', name: 'GitHub' }]);
  expect(screen.getAllByRole('tab')).toHaveLength(4);
});

test('version_status ready 时方法表注入（has 生效）', async () => {
  const b = {
    boot: async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '1',
      code: 'preview',
      frozen: false,
      settings: { mirror: '', custom_prefix: '', advanced: false },
      mirrors: [],
      selection: null,
    }),
    version_status: async (): Promise<VersionStatus> => ({ state: 'ready', methods: ['inspect_card', 'list_drives'] }),
    call: async (method: string) =>
      method === 'initial'
        ? {
            drives: [drive],
            builtin_luts: [{ id: 'p1', zh: '胶片', en: 'Film', title: '胶片', size: 33 }],
            outputs: { patch: 'C:/o/card', loader: 'C:/o/card', lut: 'C:/o/lut', sound: 'C:/o/sound', np3: 'C:/o/np3' },
            source: 'C:/src/Z_30_0120.bin',
          }
        : { ok: false },
  } as unknown as BuilderBridge;
  render(<App bridge={b} />);
  await screen.findByRole('tab', { name: '构建' });
  expect(has('inspect_card')).toBe(true);
  expect(has('convert_lut')).toBe(false);
  expect(appStore.getState().builtinLuts).toHaveLength(1);
  expect(appStore.getState().vstat.state).toBe('ready');
  const ts = targetStore.getState();
  expect(ts.mode).toBe('drive'); // boot 自动选中卡（has_loader_info）
  expect(ts.path).toBe('E:\\');
  expect(ts.folders.lut).toBe('E:\\');
  expect(ts.source).toBe('C:/src/Z_30_0120.bin');
});

test('入口模块在无桥时不置 __APP_READY__（零假数据）', async () => {
  vi.resetModules();
  document.body.innerHTML = '<div id="app"></div>';
  await import('../main');
  await Promise.resolve();
  expect(window.__APP_READY__).toBeUndefined();
  expect(typeof window.__wl.applyTrilinear).toBe('function');
});

test('缺少 #app 挂载点时入口抛错', async () => {
  vi.resetModules();
  document.body.innerHTML = '';
  await expect(import('../main')).rejects.toThrow('找不到 #app 挂载点');
});
