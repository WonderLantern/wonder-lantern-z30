// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 设置弹窗：语言/主题下拉（settings 为准）、navigator.language 兜底、
   帮助入口的 open_url 参数。主题立即生效经由 App 的主题 effect 验证。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { BuilderBridge } from '../bridge/api';
import type { BootInfo, Settings } from '../bridge/types';
import { getLang, setLang } from '../i18n/i18n';
import { pickSelectOption } from '../test-select';
import { appStore, initialAppState } from '../state/appStore';
import { App } from './App';
import { SettingsModal } from './SettingsModal';

function baseSettings(over: Partial<Settings> = {}): Settings {
  return { mirror: 'auto', custom_prefix: '', advanced: false, language: 'auto', theme: 'auto', confirm_delete: true, ...over };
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
  // Radix Select（2026-12-25 原生 select 退役）：触发器文本 = 选中项
  expect(screen.getByTestId('set-lang-select').textContent).toBe('跟随系统');
  expect(screen.getByTestId('set-theme-select').textContent).toBe('跟随系统');
});

test('语言选 English：保存 language en 且界面切英文', async () => {
  const { bridge, saveSettings } = modalBridge();
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  pickSelectOption(screen.getByTestId('set-lang-select'), 'set-lang-opt-en');
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ language: 'en' }));
  await waitFor(() => expect(screen.getByTestId('set-theme-select').textContent).toBe('System'));
  expect(getLang()).toBe('en');
  expect(screen.getByTestId('set-lang-select').textContent).toBe('English');
});

test('语言选 跟随系统：按 navigator.language 兜底解析界面语言', async () => {
  const restore = stubNavigatorLanguage('en-US');
  try {
    const { bridge, saveSettings } = modalBridge();
    // Radix 与浏览器同语义：选中项等于当前值不触发 onValueChange（原生 select
    // 的 change 也如此），所以先把当前语言置为 en，再选回「跟随系统」
    appStore.setState(s => ({ ...s, settings: baseSettings({ language: 'en' }) }));
    render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
    pickSelectOption(screen.getByTestId('set-lang-select'), 'set-lang-opt-auto');
    await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ language: 'auto' }));
    expect(getLang()).toBe('en');
    expect(screen.getByTestId('set-theme-select').textContent).toBe('System');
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
  pickSelectOption(screen.getByTestId('set-theme-select'), 'set-theme-opt-dark');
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
  pickSelectOption(screen.getByTestId('set-mirror-select'), 'set-mirror-opt-custom');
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
  pickSelectOption(screen.getByTestId('set-mirror-select'), 'set-mirror-opt-custom');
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
  for (const id of ['set-lang-select', 'set-theme-select', 'set-mirror-select']) expect(screen.getByTestId(id)).toBeTruthy();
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
  expect(screen.getByTestId('set-mirror-select').textContent).toBe('自动（推荐）');
  pickSelectOption(screen.getByTestId('set-mirror-select'), 'set-mirror-opt-direct');
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ mirror: 'direct' }));
  // 选中的镜像名回到触发器文本
  await waitFor(() => expect(screen.getByTestId('set-mirror-select').textContent).toBe('GitHub'));
});

test('下载源下拉：设置文件里是已下线的镜像时回落到自动，不触发保存', () => {
  const { bridge, saveSettings } = modalBridge();
  appStore.setState(s => ({ ...s, mirrors: [{ id: 'ghfast', name: 'ghfast.top' }], settings: baseSettings({ mirror: 'gone' }) }));
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  expect(screen.getByTestId('set-mirror-select').textContent).toBe('自动（推荐）');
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

test('删除前先确认：默认开启；关掉即保存 confirm_delete false，回复的 confirm_delete 回写开关', async () => {
  const { bridge, saveSettings } = modalBridge();
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  const sw = screen.getByRole('switch', { name: '删除前先确认' }) as HTMLInputElement;
  expect(sw.checked).toBe(true);
  fireEvent.click(sw);
  await waitFor(() => expect(saveSettings).toHaveBeenCalledWith({ confirm_delete: false }));
  expect(appStore.getState().settings.confirm_delete).toBe(false);
  // 回复的 confirm_delete 回写开关：保存后开关反映 false
  expect(sw.checked).toBe(false);
});
