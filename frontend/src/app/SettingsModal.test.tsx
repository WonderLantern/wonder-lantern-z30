// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 设置弹窗：语言/主题下拉（settings 为准）、navigator.language 兜底、
   帮助入口的 open_url 参数。主题立即生效经由 App 的主题 effect 验证。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { BuilderBridge } from '../bridge/api';
import type { BootInfo, Settings } from '../bridge/types';
import { getLang, setLang } from '../i18n/i18n';
import { appStore, initialAppState } from '../state/appStore';
import { App } from './App';
import { SettingsModal } from './SettingsModal';

function baseSettings(over: Partial<Settings> = {}): Settings {
  return { mirror: 'auto', custom_prefix: '', advanced: false, language: 'auto', theme: 'auto', ...over };
}

/** 弹窗单测桥：只含弹窗自身会调用的方法。 */
function modalBridge(): { bridge: BuilderBridge; saveSettings: ReturnType<typeof vi.fn>; openUrl: ReturnType<typeof vi.fn> } {
  const saveSettings = vi.fn(async (upd: Partial<Settings>): Promise<Settings> => baseSettings(upd));
  const openUrl = vi.fn(async (): Promise<null> => null);
  const bridge = {
    save_settings: saveSettings,
    open_url: openUrl,
    speed_state: async () => ({ running: false, rows: {} }),
  } as unknown as BuilderBridge;
  return { bridge, saveSettings, openUrl };
}

/** 外壳桥：boot 后版本停在 idle，外壳完整渲染且零下载动作。 */
function appBridge(over: Partial<BuilderBridge> = {}): BuilderBridge {
  return {
    boot: async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '1.0.0',
      code: 'preview',
      frozen: false,
      settings: baseSettings(),
      mirrors: [],
      selection: null,
    }),
    versions: async () => null,
    select_version: async () => ({ ok: true }),
    version_status: async () => ({ state: 'idle' }),
    open_url: async () => null,
    save_settings: async (upd: Partial<Settings>): Promise<Settings> => baseSettings(upd),
    speed_state: async () => ({ running: false, rows: {} }),
    ...over,
  } as unknown as BuilderBridge;
}

/** jsdom 的 navigator.language 在原型上；用可配置属性覆盖并返回还原函数。 */
function stubNavigatorLanguage(value: string): () => void {
  const original =
    Object.getOwnPropertyDescriptor(window.navigator, 'language') ??
    Object.getOwnPropertyDescriptor(Navigator.prototype, 'language');
  Object.defineProperty(window.navigator, 'language', { value, configurable: true });
  return () => {
    if (original) Object.defineProperty(window.navigator, 'language', original);
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
  appStore.setState(() => initialAppState());
  delete document.documentElement.dataset.theme;
  window.localStorage.clear();
});

test('设置弹窗渲染语言与主题两个下拉，默认均为跟随系统', () => {
  const { bridge } = modalBridge();
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  const lang = screen.getByRole('combobox', { name: '语言' }) as HTMLSelectElement;
  const theme = screen.getByRole('combobox', { name: '主题' }) as HTMLSelectElement;
  expect(lang.value).toBe('auto');
  expect(theme.value).toBe('auto');
  expect([...lang.options].map(o => o.value)).toEqual(['auto', 'zh', 'en']);
  expect([...theme.options].map(o => o.value)).toEqual(['auto', 'light', 'dark']);
});

test('语言选 English：保存 language en 且界面切英文', async () => {
  const { bridge, saveSettings } = modalBridge();
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  fireEvent.change(screen.getByRole('combobox', { name: '语言' }), { target: { value: 'en' } });
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ language: 'en' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Theme' })).toBeTruthy());
  expect(getLang()).toBe('en');
  expect((screen.getByRole('combobox', { name: 'Language' }) as HTMLSelectElement).value).toBe('en');
});

test('语言选 跟随系统：按 navigator.language 兜底解析界面语言', async () => {
  const restore = stubNavigatorLanguage('en-US');
  try {
    const { bridge, saveSettings } = modalBridge();
    render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
    fireEvent.change(screen.getByRole('combobox', { name: '语言' }), { target: { value: 'auto' } });
    await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ language: 'auto' }));
    expect(getLang()).toBe('en');
    expect(screen.getByRole('combobox', { name: 'Theme' })).toBeTruthy();
  } finally {
    restore();
  }
});

test('主题选 深色：保存 theme dark，主题立即生效且不写 localStorage', async () => {
  const saveSettings = vi.fn(async (upd: Partial<Settings>): Promise<Settings> => baseSettings(upd));
  const bridge = appBridge({ save_settings: saveSettings });
  render(<App bridge={bridge} />);
  await screen.findByRole('tab', { name: '安装' });
  fireEvent.click(screen.getByRole('button', { name: '设置' }));
  fireEvent.change(screen.getByRole('combobox', { name: '主题' }), { target: { value: 'dark' } });
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith(expect.objectContaining({ theme: 'dark' })));
  expect(appStore.getState().theme).toBe('dark');
  expect(document.documentElement.dataset.theme).toBe('dark');
  expect(window.localStorage.getItem('theme')).toBeNull();
});

test('帮助入口：教程链接按界面语言选文档，反馈链接固定', async () => {
  const { bridge, openUrl } = modalBridge();
  const { rerender } = render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  fireEvent.click(screen.getByRole('button', { name: '使用教程' }));
  fireEvent.click(screen.getByRole('button', { name: '反馈问题' }));
  expect(openUrl).toHaveBeenNthCalledWith(1, 'https://github.com/WonderLantern/wonder-lantern-z30/blob/main/docs/gui-tutorial.md');
  expect(openUrl).toHaveBeenNthCalledWith(2, 'https://github.com/WonderLantern/wonder-lantern-z30/issues');
  setLang('en');
  rerender(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  fireEvent.click(screen.getByRole('button', { name: 'User guide' }));
  expect(openUrl).toHaveBeenNthCalledWith(3, 'https://github.com/WonderLantern/wonder-lantern-z30/blob/main/docs/gui-tutorial.en.md');
});
