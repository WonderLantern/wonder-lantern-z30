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

const FULL_PREFIX = 'https://mirror.example/';

test('自定义镜像输入：连续键入不丢字符，失焦才保存，回复不回写', async () => {
  // 自定义前缀的保存走慢回复：模拟真实后端延迟，键入中途受控回写会丢字符。
  const saveSettings = vi.fn(async (upd: Partial<Settings>): Promise<Settings> => {
    if ('custom_prefix' in upd) await new Promise(r => setTimeout(r, 150));
    return baseSettings(upd);
  });
  const bridge = {
    save_settings: saveSettings,
    open_url: vi.fn(async (): Promise<null> => null),
    speed_state: async (): Promise<{ running: boolean; rows: Record<string, never> }> => ({ running: false, rows: {} }),
  } as unknown as BuilderBridge;
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  fireEvent.change(screen.getByRole('combobox', { name: '下载源' }), { target: { value: 'custom' } });
  const input = await screen.findByPlaceholderText('https://example.com/');
  // 逐键输入，每键间隔一个宏任务（键入期间慢回复陆续落地）。
  for (const ch of FULL_PREFIX) {
    fireEvent.change(input, { target: { value: input.value + ch } });
    await new Promise(r => setTimeout(r, 10));
  }
  // 键入完成后输入框保留全部字符
  expect(input.value).toBe(FULL_PREFIX);
  fireEvent.blur(input);
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ custom_prefix: FULL_PREFIX }));
  // 保存回复合并进 store
  await waitFor(() => expect(appStore.getState().settings.custom_prefix).toBe(FULL_PREFIX));
  // 回复不回写输入框：内容仍是完整串
  expect(input.value).toBe(FULL_PREFIX);
});

test('自定义镜像输入：回车等价于失焦保存', async () => {
  const saveSettings = vi.fn(async (upd: Partial<Settings>): Promise<Settings> => baseSettings(upd));
  const bridge = {
    save_settings: saveSettings,
    open_url: vi.fn(async (): Promise<null> => null),
    speed_state: async (): Promise<{ running: boolean; rows: Record<string, never> }> => ({ running: false, rows: {} }),
  } as unknown as BuilderBridge;
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  fireEvent.change(screen.getByRole('combobox', { name: '下载源' }), { target: { value: 'custom' } });
  const input = await screen.findByPlaceholderText('https://example.com/');
  fireEvent.change(input, { target: { value: FULL_PREFIX } });
  // 键入期间不保存
  expect(saveSettings).not.toHaveBeenCalledWith(expect.objectContaining({ custom_prefix: FULL_PREFIX }));
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ custom_prefix: FULL_PREFIX }));
});

test('设置窗口：语言/主题/下载源三个下拉、高级模式开关、程序版本与帮助两组、完成按钮；没有不回滚的取消', () => {
  const { bridge } = modalBridge();
  appStore.setState(s => ({ ...s, builder: '1.2.0', code: 'Z30C120' }));
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  for (const name of ['语言', '主题', '下载源']) expect(screen.getByRole('combobox', { name })).toBeTruthy();
  expect(screen.getByRole('switch', { name: '高级模式' })).toBeTruthy();
  expect(screen.getByText('可以安装任意标签、分支或提交')).toBeTruthy();
  expect(screen.getByText('程序版本')).toBeTruthy();
  expect(screen.getByText('1.2.0')).toBeTruthy();
  expect(screen.getByRole('button', { name: '检查更新' })).toBeTruthy();
  expect(screen.getByText('内置固件代码：Z30C120')).toBeTruthy();
  expect(screen.getByText('帮助')).toBeTruthy();
  expect(screen.getByRole('button', { name: '完成' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: '取消' })).toBeNull();
});

test('下载源下拉：自动（推荐）+ 各镜像 + 自定义地址…；选镜像即保存', async () => {
  const { bridge, saveSettings } = modalBridge();
  appStore.setState(s => ({ ...s, mirrors: [{ id: 'ghfast', name: 'ghfast.top' }, { id: 'direct', name: 'GitHub' }] }));
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  const sel = screen.getByRole('combobox', { name: '下载源' }) as HTMLSelectElement;
  expect([...sel.options].map(o => [o.value, o.text])).toEqual([['auto', '自动（推荐）'], ['ghfast', 'ghfast.top'], ['direct', 'GitHub'], ['custom', '自定义地址…']]);
  fireEvent.change(sel, { target: { value: 'direct' } });
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ mirror: 'direct' }));
});

test('下载源下拉：设置文件里是已下线的镜像时回落到自动，不触发保存', () => {
  const { bridge, saveSettings } = modalBridge();
  appStore.setState(s => ({ ...s, mirrors: [{ id: 'ghfast', name: 'ghfast.top' }], settings: baseSettings({ mirror: 'gone' }) }));
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  expect((screen.getByRole('combobox', { name: '下载源' }) as HTMLSelectElement).value).toBe('auto');
  expect(saveSettings).not.toHaveBeenCalled();
});

test('测速：摘要行显示最快源；展开「各源速度」看到每个源的速度与状态', async () => {
  const bridge = {
    save_settings: vi.fn(async (upd: Partial<Settings>): Promise<Settings> => baseSettings(upd)),
    open_url: vi.fn(async (): Promise<null> => null),
    speed_state: async () => ({ running: false, best: 'ghproxy', rows: { ghfast: { state: 'ok', rate: 2.1e6 }, ghproxy: { state: 'ok', rate: 5.2e6 }, direct: { state: 'down' } } }),
  } as unknown as BuilderBridge;
  appStore.setState(s => ({ ...s, mirrors: [{ id: 'ghfast', name: 'ghfast.top' }, { id: 'ghproxy', name: 'gh-proxy.com' }, { id: 'direct', name: 'GitHub' }] }));
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  await screen.findByText('gh-proxy.com', { selector: '.wl-speed b' });
  // 最快源的速率与「最快」标记同时出现在摘要行和明细行
  expect(screen.getAllByText('5.2 MB/s').length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText('最快').length).toBeGreaterThanOrEqual(1);
  const details = (): HTMLDetailsElement => screen.getByText('各源速度').closest('details') as HTMLDetailsElement;
  expect(details().open).toBe(false);
  fireEvent.click(screen.getByText('各源速度'));
  expect(details().open).toBe(true);
  expect(screen.getByText('2.1 MB/s')).toBeTruthy();
  expect(screen.getByText('不可用')).toBeTruthy();
});

test('完成按钮关闭窗口（改动早已即时保存）', () => {
  const { bridge } = modalBridge();
  const onClose = vi.fn();
  render(<SettingsModal bridge={bridge} open onClose={onClose} />);
  fireEvent.click(screen.getByRole('button', { name: '完成' }));
  expect(onClose).toHaveBeenCalledTimes(1);
});
