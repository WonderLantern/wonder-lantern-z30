// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { has, setBridgeForTesting, setMethods, type BuilderBridge } from '../bridge/api';
import type { BootInfo, VersionStatus, VersionsInfo } from '../bridge/types';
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
    expect(screen.getByText('原厂固件')).toBeTruthy();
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
  await screen.findByRole('tab', { name: 'Install' });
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
  await screen.findByRole('tab', { name: '安装' });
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

// ---------------------------------------------------------------------------
// 新增覆盖：boot 分支（boot 抛错 / idle→boot2 下载流）、版本 chip 全态、
// 更新横幅、TabBar 切页与主题 effect。

test('吸顶玻璃头部：品牌区 + 页签 + 版本 chip + 设置齿轮同栏', async () => {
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
    version_status: async (): Promise<VersionStatus> => ({ state: 'idle' }),
  } as unknown as BuilderBridge;
  render(<App bridge={b} />);
  await screen.findByRole('tab', { name: '安装' });
  const header = document.querySelector('header.tabs');
  expect(header).toBeTruthy();
  expect(header?.querySelector('.brand-name')?.textContent).toBe('Wonder Lantern Z30');
  expect(header?.querySelector('.brand-sub')?.textContent).toBe('Z30 构建工具');
  expect(header?.querySelector('button.chip .dot')).toBeTruthy();
  expect(screen.getByRole('button', { name: '设置' }).className).toContain('iconbtn');
  expect(screen.getAllByRole('tab')).toHaveLength(4);
});
// ---------------------------------------------------------------------------

/** 空闲桥：boot 成功、版本链路停在 idle，外壳完整渲染且零下载动作。 */
function idleBridge(over: Partial<BuilderBridge> = {}): BuilderBridge {
  return {
    boot: async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '1.0.0',
      code: 'preview',
      frozen: false,
      settings: { mirror: 'auto', custom_prefix: '', advanced: false },
      mirrors: [],
      selection: null,
    }),
    versions: async () => null,
    select_version: async () => ({ ok: true }),
    version_status: async () => ({ state: 'idle' }),
    open_url: async () => null,
    ...over,
  } as BuilderBridge;
}

test('boot 抛错时 bootError 落库，chip 为 — 且版本点 busy', async () => {
  const b = {
    boot: async () => {
      throw new Error('boom');
    },
  } as unknown as BuilderBridge;
  render(<App bridge={b} />);
  await waitFor(() => expect(appStore.getState().bootError).toContain('boom'));
  const chip = document.querySelector('button.chip') as HTMLButtonElement;
  expect(chip.textContent?.trim()).toBe('—');
  expect(chip.querySelector('.dot')?.className).toContain('busy');
});

test('vstat idle → boot2 下载流：选内置版本→轮询下载→ready 落地 initial', async () => {
  vi.useFakeTimers();
  try {
    const vers: VersionsInfo = {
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
      builtin: { label: '1.2.0', is_latest: false },
    };
    let polls = 0;
    const selectVersion = vi.fn(async () => ({ ok: true }));
    const call = vi.fn(async (method: string) =>
      method === 'initial'
        ? {
            presets: ['full'],
            full: [],
            titles: {},
            labels: {},
            mods: [],
            drives: [],
            outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' },
            builtin_luts: [],
          }
        : [],
    );
    const b = {
      ...idleBridge(),
      versions: async () => vers,
      select_version: selectVersion,
      version_status: async () => {
        polls += 1;
        if (polls === 1) return { state: 'idle' };
        if (polls === 2) {
          return { state: 'downloading', sel: { kind: 'builtin', name: '' }, done: 524288, total: 1048576 };
        }
        return { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['list_drives'] };
      },
      call,
    } as unknown as BuilderBridge;
    render(<App bridge={b} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(selectVersion).toHaveBeenCalledWith({ kind: 'builtin', name: '' });
    expect(appStore.getState().vstat.state).toBe('downloading');
    // chip 下载中：百分比进度 + busy 点
    const chipDl = screen.getByRole('button', { name: /下载 程序内置 1\.2\.0 50%/ });
    expect(chipDl.querySelector('.dot')?.className).toContain('busy');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(appStore.getState().vstat.state).toBe('ready');
    expect(targetStore.getState().versionReady).toBe(true);
    expect(call.mock.calls.some(c => c[0] === 'initial')).toBe(true);
    // chip 就绪（latest 缺失 → 「有新版本」占位后缀）
    expect(screen.getByRole('button', { name: /程序内置 1\.2\.0/ })).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

test('版本 chip 全态：idle/下载(MB 与 %)/加载/就绪(最新·旧版·离线)/错误', async () => {
  const SHA2 = 'b'.repeat(40);
  const SHA3 = 'c'.repeat(40);
  const vers: VersionsInfo = {
    online: true,
    error: '',
    mirror: 'auto',
    checked_at: 0,
    stale: false,
    latest: { name: 'v1.2.0', sha: SHA2 },
    releases: [{ name: 'v1.2.0', sha: SHA2 }],
    tags: [],
    branches: [],
    downloaded: [{ sha: SHA2, label: 'v1.2.0', cached: true }],
    builtin: { label: '1.2.0', is_latest: false },
  };
  render(<App bridge={idleBridge()} />);
  await screen.findByRole('tab', { name: '安装' });
  const chip = (): HTMLButtonElement => document.querySelector('button.chip') as HTMLButtonElement;
  const dot = (): string | undefined => chip().querySelector('.dot')?.className;
  // idle：— + busy 点
  expect(chip().textContent?.trim()).toBe('—');
  expect(dot()).toContain('busy');
  // downloading：无 total → MB 兜底；有 total → 百分比
  act(() => {
    appStore.setState(s => ({
      ...s,
      vstat: { state: 'downloading', sel: { kind: 'release', name: 'v1.1.0', sha: SHA3 }, done: 2097152 },
    }));
  });
  expect(chip().textContent).toContain('下载 v1.1.0 2.0 MB');
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { ...s.vstat, done: 786432, total: 1048576 } }));
  });
  expect(chip().textContent).toContain('下载 v1.1.0 75%');
  // starting
  act(() => {
    appStore.setState(s => ({
      ...s,
      vstat: { state: 'starting', sel: { kind: 'release', name: 'v1.1.0', sha: SHA3 } },
    }));
  });
  expect(chip().textContent).toContain('加载 v1.1.0');
  // ready：sha 命中 latest → 最新 + ok 点
  act(() => {
    appStore.setState(s => ({
      ...s,
      vers,
      vstat: { state: 'ready', sel: { kind: 'release', name: 'v1.2.0', sha: SHA2 } },
    }));
  });
  expect(chip().textContent).toContain('v1.2.0 · 最新');
  expect(dot()).toContain('ok');
  // ready 旧版本 + 离线：有新版本 + 离线后缀
  act(() => {
    appStore.setState(s => ({
      ...s,
      vers: { ...vers, online: false, error: 'net down' },
      vstat: { state: 'ready', sel: { kind: 'release', name: 'v1.1.0', sha: SHA3 } },
    }));
  });
  expect(chip().textContent).toContain('v1.1.0 · 有新版本 v1.2.0 · 离线');
  // ready：无 sel → —；旧 commit 无更新对象 → 不出现空 ` · ` 后缀
  act(() => {
    appStore.setState(s => ({ ...s, vers, vstat: { state: 'ready', sel: null } }));
  });
  expect(chip().textContent?.trim()).toBe('—');
  act(() => {
    appStore.setState(s => ({
      ...s,
      vers,
      vstat: { state: 'ready', sel: { kind: 'commit', sha: SHA3 } },
    }));
  });
  expect(chip().textContent?.trim()).toBe('ccccccc');
  // error → 无法获取 + bad 点
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { state: 'error', sel: null, key: 'failed' } }));
  });
  expect(chip().textContent).toContain('无法获取');
  expect(dot()).toContain('bad');
});

test('更新横幅：镜像与 GitHub 下载按钮、无镜像时隐藏镜像按钮、✕ 关闭', async () => {
  const openUrl = vi.fn(async () => null);
  render(<App bridge={idleBridge({ open_url: openUrl })} />);
  await screen.findByRole('tab', { name: '安装' });
  act(() => {
    appStore.setState(s => ({
      ...s,
      updateBanner: { latest: '2.1.0', url: 'https://github/x', mirrorUrl: 'https://mirror/x' },
    }));
  });
  expect(screen.getByText('⬆ 程序有新版本 2.1.0')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '镜像下载' }));
  fireEvent.click(screen.getByRole('button', { name: 'GitHub' }));
  expect(openUrl).toHaveBeenNthCalledWith(1, 'https://mirror/x');
  expect(openUrl).toHaveBeenNthCalledWith(2, 'https://github/x');
  fireEvent.click(screen.getByRole('button', { name: '✕' }));
  expect(appStore.getState().updateBanner).toBeNull();
  expect(screen.queryByText('⬆ 程序有新版本 2.1.0')).toBeNull();
  // 无镜像地址：仅 GitHub 按钮
  act(() => {
    appStore.setState(s => ({
      ...s,
      updateBanner: { latest: '2.2.0', url: 'https://github/y', mirrorUrl: '' },
    }));
  });
  expect(screen.getByText('⬆ 程序有新版本 2.2.0')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '镜像下载' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'GitHub' }));
  expect(openUrl).toHaveBeenLastCalledWith('https://github/y');
});

test('TabBar 切换标签更新 appStore 与 targetStore 页面', async () => {
  render(<App bridge={idleBridge()} />);
  await screen.findByRole('tab', { name: '安装' });
  expect(screen.getByRole('tab', { name: '照片 LUT' }).getAttribute('aria-selected')).toBe('false');
  fireEvent.click(screen.getByRole('tab', { name: '照片 LUT' }));
  expect(screen.getByRole('tab', { name: '照片 LUT' }).getAttribute('aria-selected')).toBe('true');
  expect(appStore.getState().tab).toBe('lut');
  expect(targetStore.getState().page).toBe('lut');
  fireEvent.click(screen.getByRole('tab', { name: '安装' }));
  expect(targetStore.getState().page).toBe('build');
  expect(screen.getByRole('tab', { name: '安装' }).getAttribute('aria-selected')).toBe('true');
});

test('主题 effect：无 matchMedia 时 auto→dark，light→light', async () => {
  // jsdom 31 起自带 matchMedia（默认浅色），显式置空以覆盖无 matchMedia 的回退
  (window as unknown as { matchMedia?: unknown }).matchMedia = undefined;
  render(<App bridge={idleBridge()} />);
  await screen.findByRole('tab', { name: '安装' });
  expect(document.documentElement.dataset.theme).toBe('dark');
  act(() => {
    appStore.setState(s => ({ ...s, theme: 'light' }));
  });
  expect(document.documentElement.dataset.theme).toBe('light');
  act(() => {
    appStore.setState(s => ({ ...s, theme: 'dark' }));
  });
  expect(document.documentElement.dataset.theme).toBe('dark');
  // 存在 matchMedia 的真实浏览器：auto 跟随系统浅色
  const mq = { matches: true, addEventListener: (): void => undefined, removeEventListener: (): void => undefined };
  (window as unknown as { matchMedia?: unknown }).matchMedia = vi.fn(() => mq);
  try {
    act(() => {
      appStore.setState(s => ({ ...s, theme: 'auto' }));
    });
    expect(document.documentElement.dataset.theme).toBe('light');
  } finally {
    delete (window as unknown as { matchMedia?: unknown }).matchMedia;
  }
});

test('boot settings 主题生效：light 直接应用，auto 由系统决定', async () => {
  const light = idleBridge({
    boot: async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '1',
      code: 'preview',
      frozen: false,
      settings: { mirror: 'auto', custom_prefix: '', advanced: false, language: 'auto', theme: 'light', confirm_delete: true },
      mirrors: [],
      selection: null,
    }),
  });
  render(<App bridge={light} />);
  await screen.findByRole('tab', { name: '安装' });
  expect(document.documentElement.dataset.theme).toBe('light');
  cleanup();
  // auto：跟随系统（有 matchMedia 且系统浅色）
  const mq = { matches: true, addEventListener: (): void => undefined, removeEventListener: (): void => undefined };
  (window as unknown as { matchMedia?: unknown }).matchMedia = vi.fn(() => mq);
  try {
    render(<App bridge={idleBridge()} />);
    await screen.findByRole('tab', { name: '安装' });
    expect(document.documentElement.dataset.theme).toBe('light');
  } finally {
    delete (window as unknown as { matchMedia?: unknown }).matchMedia;
  }
});

test('启动即 ready：方法表注入、initial 落地，驱动器变化后自动选卡', async () => {
  vi.useFakeTimers();
  try {
    const vers: VersionsInfo = {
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
      builtin: { label: '1.2.0', is_latest: false },
    };
    // ready 直达路径不经过 runBoot2 的 loadVersions —— 预置版本信息让 chip 带上内置标签
    appStore.setState(s => ({ ...s, vers }));
    let drives: unknown[] = [];
    const call = vi.fn(async (method: string) => {
      if (method === 'initial') {
        return {
          presets: ['full'],
          full: [],
          titles: {},
          labels: {},
          mods: [],
          drives: [],
          outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' },
          builtin_luts: [],
        };
      }
      if (method === 'inspect_card') return { ok: true, status: 'match', card_version: '1.2.0', expected_version: '1.2.0' };
      return drives;
    });
    const b = {
      ...idleBridge(),
      versions: async () => vers,
      version_status: async () => ({
        state: 'ready',
        sel: { kind: 'builtin', name: '' },
        methods: ['initial', 'list_drives', 'inspect_card', 'convert_lut'],
      }),
      call,
    } as unknown as BuilderBridge;
    render(<App bridge={b} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(appStore.getState().vstat.state).toBe('ready');
    expect(targetStore.getState().versionReady).toBe(true);
    expect(call.mock.calls.some(c => c[0] === 'initial')).toBe(true);
    expect(screen.getByRole('button', { name: /程序内置 1\.2\.0/ })).toBeTruthy();
    // 2.5 s 轮询发现新驱动器 → 无选中目标时自动选卡并检查
    drives = [drive];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(targetStore.getState().mode).toBe('drive');
    expect(targetStore.getState().path).toBe('E:\\');
    const inspect = call.mock.calls.filter(c => c[0] === 'inspect_card').pop();
    expect(inspect?.[1]).toEqual(['E:\\', '', false]);
    // 非构建页的插卡门控（isUntouched）：切到 LUT 页，先拔卡再插新卡
    fireEvent.click(screen.getByRole('tab', { name: '照片 LUT' }));
    expect(targetStore.getState().page).toBe('lut');
    drives = [];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(targetStore.getState().mode).toBeNull();
    const second = { ...drive, path: 'F:\\', name: 'F: (NIKON Z 30)', has_loader_info: false };
    drives = [second];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(targetStore.getState().mode).toBe('drive');
    expect(targetStore.getState().path).toBe('F:\\');
  } finally {
    vi.useRealTimers();
  }
});

test('顶栏：版本徽章打开版本模态框，齿轮打开设置模态框', async () => {
  render(<App bridge={idleBridge()} />);
  await screen.findByRole('tab', { name: '安装' });
  expect(screen.queryByText('选择版本')).toBeNull();
  fireEvent.click(document.querySelector('button.chip') as HTMLButtonElement);
  expect(screen.getByText('选择版本')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '✕' }));
  expect(screen.queryByText('选择版本')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '设置' }));
  expect(screen.getByText('设置')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '✕' }));
  expect(screen.queryByText('设置')).toBeNull();
});

test('方法集缺失且版本就绪时隐藏对应页签；未就绪时四签全显（旧 1209/1521/1857）', async () => {
  const boot = async (): Promise<BootInfo> => ({
    language: 'zh',
    builder: '1',
    code: 'preview',
    frozen: false,
    settings: { mirror: '', custom_prefix: '', advanced: false },
    mirrors: [],
    selection: null,
  });
  // 就绪但缺 convert_cloud_np3 与 save_sound：云创色彩与快门声音页签隐藏
  const b = {
    boot,
    version_status: async () => ({ state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'convert_lut', 'list_drives'] }),
    call: async (method: string) => method === 'initial'
      ? { presets: ['full'], full: [], titles: {}, labels: {}, mods: [], drives: [], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, builtin_luts: [] }
      : [],
  } as unknown as BuilderBridge;
  render(<App bridge={b} />);
  await screen.findByRole('tab', { name: '安装' });
  expect(screen.getByRole('tab', { name: '照片 LUT' })).toBeTruthy();
  expect(screen.queryByRole('tab', { name: '云创色彩' })).toBeNull();
  expect(screen.queryByRole('tab', { name: '快门声音' })).toBeNull();
  cleanup();
  // 版本未就绪：四签全显（旧页 !supported && ready 才隐藏）
  const b2 = { boot, version_status: async () => ({ state: 'idle' }) } as unknown as BuilderBridge;
  render(<App bridge={b2} />);
  await screen.findByRole('tab', { name: '安装' });
  expect(screen.getAllByRole('tab')).toHaveLength(4);
});

test('LUT 写入忙时新插卡不自动切换目标；忙结束后恢复自动选卡（旧 untouched 含 !lutBusy）', async () => {
  vi.useFakeTimers();
  try {
    const vers: VersionsInfo = {
      online: true, error: '', mirror: 'auto', checked_at: 0, stale: false,
      latest: null, releases: [], tags: [], branches: [], downloaded: [],
      builtin: { label: '1.2.0', is_latest: false },
    };
    appStore.setState(s => ({ ...s, vers }));
    let drives: unknown[] = [];
    const call = vi.fn(async (method: string) => {
      if (method === 'initial') {
        return { presets: ['full'], full: [], titles: {}, labels: {}, mods: [], drives: [], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, builtin_luts: [] };
      }
      if (method === 'inspect_card') return { ok: true, status: 'match', card_version: '1.2.0', expected_version: '1.2.0' };
      return drives;
    });
    const b = {
      ...idleBridge(),
      versions: async () => vers,
      version_status: async () => ({ state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['initial', 'list_drives', 'inspect_card', 'convert_lut'] }),
      call,
    } as unknown as BuilderBridge;
    render(<App bridge={b} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    fireEvent.click(screen.getByRole('tab', { name: '照片 LUT' }));
    // LUT 写入进行中：忙旗标已在共享 store（页面经 setPageBusy 同步）
    await act(async () => { targetStore.setState(s => ({ ...s, lutBusy: true })); });
    drives = [{ ...drive, path: 'F:\\', name: 'F: (NIKON Z 30)', has_loader_info: false }];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
      await vi.advanceTimersByTimeAsync(0);
    });
    // 忙 → 不自动切换目标
    expect(targetStore.getState().mode).toBeNull();
    // 写入结束 → 卡重新插拔（驱动器集再次变化）时恢复自动选卡
    //（旧页只在列表变化时触发 auto-select，同列表重轮询不补选）
    await act(async () => { targetStore.setState(s => ({ ...s, lutBusy: false })); });
    drives = [];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(targetStore.getState().mode).toBeNull();
    drives = [{ ...drive, path: 'F:\\', name: 'F: (NIKON Z 30)', has_loader_info: false }];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(targetStore.getState().mode).toBe('drive');
    expect(targetStore.getState().path).toBe('F:\\');
  } finally {
    vi.useRealTimers();
  }
});
