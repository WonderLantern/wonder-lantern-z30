// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
import { pickSelectOption } from '../../test-select';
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
const MISMATCH: CardInfo & Record<string, unknown> = { ok: true, status: 'mismatch', card_version: '1.0.0', expected_version: '1.2.0' };
/** 相位卡：加载器已生成待相机更新（时刻②）；相机已更新过、卡上无新功能（时刻③）。 */
const AWAIT: CardInfo & Record<string, unknown> = { ok: true, status: 'match', source: 'WL-LOADER.JSON' };
const PATCH_UPDATE: CardInfo = { ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: true, card_version: '1.2.0', expected_version: '1.2.0' };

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

test('patch-update 相位：更新按钮可用且摘要面板就位', () => {
  const bridge = seedReady(PATCH_UPDATE);
  act(() => {
    appStore.setState(s => ({
      ...s,
      vstat: { ...s.vstat, sel: { kind: 'release', name: 'v1.2.0', sha: SHA }, methods: ['inspect_card', 'build'] },
    }));
  });
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('这次会做什么')).toBeTruthy();
  const go = screen.getByRole('button', { name: '更新功能到 v1.2.0' }) as HTMLButtonElement;
  expect(go.disabled).toBe(false);
  expect(document.querySelector('.ap .wl-vs')?.textContent).toBe('更新功能到 v1.2.0');
});

test('相位决定 active 步骤：三步固定名称', () => {
  const cases: Array<[CardInfo, number]> = [
    [MATCH, 1], // fresh + 源就绪 → card
    [AWAIT, 1], // awaiting-camera → card
    [PATCH_UPDATE, 2], // patch-update → feat
    [MISMATCH, 1], // loader-refresh → card
  ];
  for (const [card, want] of cases) {
    const bridge = seedReady(card);
    const { container, unmount } = render(<InstallPage bridge={bridge} />);
    const steps = container.querySelectorAll('section.step');
    expect(steps.length).toBe(3);
    const idx = Array.from(steps).findIndex(s => s.className.includes('active'));
    expect(idx).toBe(want);
    expect(steps[0].textContent).toContain('原厂固件');
    expect(steps[1].textContent).toContain('存储卡');
    expect(steps[2].textContent).toContain('选择功能');
    expect(screen.getByText(card === AWAIT ? '安装进度' : '这次会做什么')).toBeTruthy();
    unmount();
  }
  // 源未校验 → src 步骤激活
  const bridge = baseBridge();
  seedApp({ info: INFO, vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'build'] } });
  setBridgeForTesting(bridge);
  const { container, unmount } = render(<InstallPage bridge={bridge} />);
  const idx = Array.from(container.querySelectorAll('section.step')).findIndex(s => s.className.includes('active'));
  expect(idx).toBe(0);
  unmount();
});

test('版本不匹配：显示 loader 提示而非写入', () => {
  const bridge = seedReady(MISMATCH);
  render(<InstallPage bridge={bridge} />);
  const go = screen.getByRole('button', { name: '生成加载器固件' }) as HTMLButtonElement;
  expect(go.disabled).toBe(false);
  expect(screen.queryByRole('button', { name: '写入功能' })).toBeNull();
  const verdict = screen.getByRole('button', { name: '重新检测' }).closest('.verdict');
  expect(verdict?.textContent).toContain('卡上加载器版本旧了，需要重新刷入');
  expect(verdict?.textContent).toContain('v1.0.0 → v1.2.0');
  // 三步固定；feat 步骤此时锁定
  const steps = document.querySelectorAll('section.step');
  expect(steps.length).toBe(3);
  expect(steps[2].className).toContain('locked');
});

test('fresh 相位：主按钮发起 loader 构建，面板进入时刻②', async () => {
  const bridge = seedReady(MATCH);
  bridge.call = vi.fn(async (method: string) =>
    method === 'build'
      ? { ok: true, job: 'loader', files: ['Z30/EG209020.BIN'], folder: 'E:\\', sha256: SHA, patch_bytes: 0, mods: [], fat32_compat: false }
      : null,
  );
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '开始：生成加载器' }));
  expect(screen.getByText('正在构建…')).toBeTruthy();
  const first = (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.find(c => c[0] === 'build');
  expect((first![1] as unknown[])[0]).toBe('loader');
  await waitFor(() => expect(screen.getByText('安装进度')).toBeTruthy());
  expect(screen.getByRole('button', { name: '我已在相机里更新，继续' })).toBeTruthy();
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
  pickSelectOption(screen.getByTestId('set-mirror-select'), 'set-mirror-opt-jsd');
  await waitFor(() => expect(screen.getByText('失败：boom')).toBeTruthy());
  pickSelectOption(screen.getByTestId('set-mirror-select'), 'set-mirror-opt-gh');
  await waitFor(() => expect(bridge.save_settings).toHaveBeenLastCalledWith({ mirror: 'gh' }));
  expect(screen.getByTestId('set-mirror-select').textContent).toBe('GitHub');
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

// ---------------------------------------------------------------------------
// 新增覆盖：设置模态框（测速轮询、自定义前缀、高级开关、检查更新、语言与
// 主题）、版本模态框（占位、锁定、高级分组）、四个步骤组件的分支渲染。
// ---------------------------------------------------------------------------

const MODS_INFO: FeatureInfo = {
  presets: ['full', 'liveview-dual'],
  full: ['liveview-dual'],
  titles: { zh: { full: '全部功能', 'liveview-dual': '直方图＋水平仪' }, en: {} },
  labels: { zh: {}, en: {} },
  mods: [{ id: 'm1', title: '实验模块', file: 'mod.lua' }],
};
const MISSING: CardInfo = { ok: false, status: 'missing' };
const PRESENT: CardInfo = { ok: true, status: 'present' };
const LATEST_SHA = 'b'.repeat(40);

/** 与两个镜像源的完整版本列表（发布/标签/分支/提交/内置）。 */
const VERS_FULL: VersionsInfo = {
  online: true,
  error: '',
  mirror: 'auto',
  checked_at: 0,
  stale: false,
  latest: { name: 'v1.2.0', sha: SHA },
  releases: [
    { name: 'v1.2.0', sha: SHA, cached: true },
    { name: 'v1.1.0', sha: 'd'.repeat(40) },
  ],
  tags: [{ name: 'beta', sha: 'e'.repeat(40) }],
  branches: [{ name: 'main', sha: SHA }],
  downloaded: [{ sha: SHA, label: 'v1.2.0', cached: true }],
  builtin: { label: '1.2.0', is_latest: false },
};

test('设置：测速按钮轮询 speed_state 并展示各行结果与最快标记', async () => {
  vi.useFakeTimers();
  try {
    seedApp({
      mirrors: [
        { id: 'gh', name: 'GitHub' },
        { id: 'jsd', name: 'jsDelivr' },
      ],
    });
    const bridge = baseBridge();
    bridge.speed_test = vi.fn(async () => ({
      running: true,
      everything: true,
      best: '',
      rows: { gh: { state: 'speed' }, jsd: { state: 'check' } },
    }));
    let polls = 0;
    bridge.speed_state = vi.fn(async () => {
      polls += 1;
      if (polls <= 1) return { running: false, everything: false, best: '', rows: {} };
      if (polls === 2) {
        return { running: true, everything: true, best: '', rows: { gh: { state: 'ok', rate: 2e6 }, jsd: { state: 'wait' } } };
      }
      return { running: false, everything: true, best: 'gh', rows: { gh: { state: 'ok', rate: 3e6 }, jsd: { state: 'down' } } };
    });
    setBridgeForTesting(bridge);
    render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    fireEvent.click(screen.getByText('各源速度'));   // 明细行收在折叠里，先展开
    fireEvent.click(screen.getByRole('button', { name: '测速' }));
    expect(bridge.speed_test).toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    // 运行中：按钮显示已完成数，未完成的源显示等待测速
    expect(screen.getByRole('button', { name: '1/2' })).toBeTruthy();
    expect(screen.getByText('等待测速')).toBeTruthy();
    expect(screen.getByText('2.0 MB/s')).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(screen.getAllByText('3.0 MB/s').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('最快').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('不可用')).toBeTruthy();
    expect(screen.getByRole('button', { name: '重新测速' })).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

test('设置：自定义前缀输入触发保存，保存异常时显示原始错误', async () => {
  seedApp({ settings: { mirror: 'custom', custom_prefix: '', advanced: false } });
  const bridge = baseBridge();
  let fail = false;
  bridge.save_settings = vi.fn(async () => {
    if (fail) throw new Error('disk full');
    return null;
  });
  setBridgeForTesting(bridge);
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  const prefix = screen.getByPlaceholderText('https://example.com/');
  // 键入只进草稿，失焦才保存（Task 11 草稿语义）。
  fireEvent.change(prefix, { target: { value: 'https://mirror.example/' } });
  fireEvent.blur(prefix);
  await waitFor(() => expect(bridge.save_settings).toHaveBeenCalledWith({ custom_prefix: 'https://mirror.example/' }));
  fail = true;
  fireEvent.change(prefix, { target: { value: 'https://mirror2.example/' } });
  fireEvent.blur(prefix);
  await waitFor(() => expect(screen.getByText('Error: disk full')).toBeTruthy());
});

test('设置：关闭高级模式且当前为旧版本时自动改选最新发布版', async () => {
  vi.useFakeTimers();
  try {
    seedApp({
      settings: { mirror: 'auto', custom_prefix: '', advanced: true },
      vstat: { state: 'ready', sel: { kind: 'release', name: 'v1.1.0', sha: SHA } },
      vers: {
        online: true,
        error: '',
        mirror: 'auto',
        checked_at: 0,
        stale: false,
        latest: { name: 'v1.2.0', sha: LATEST_SHA },
        releases: [{ name: 'v1.2.0', sha: LATEST_SHA }],
        tags: [],
        branches: [],
        downloaded: [],
        builtin: { label: '1.2.0', is_latest: false },
      },
    });
    const bridge = baseBridge();
    bridge.save_settings = vi.fn(async () => ({ mirror: 'auto', custom_prefix: '', advanced: false }));
    bridge.select_version = vi.fn(async () => ({ ok: true }));
    bridge.version_status = vi.fn(async () => ({ state: 'ready', sel: { kind: 'release', name: 'v1.2.0', sha: LATEST_SHA }, methods: ['inspect_card'] }));
    setBridgeForTesting(bridge);
    render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
    const adv = screen.getByRole('switch', { name: '高级模式' }) as HTMLInputElement;
    expect(adv.checked).toBe(true);
    fireEvent.click(adv);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(bridge.select_version).toHaveBeenCalledWith({ kind: 'release', name: 'v1.2.0', sha: LATEST_SHA });
    expect(appStore.getState().settings.advanced).toBe(false);
  } finally {
    vi.useRealTimers();
  }
});

test('设置：检查更新显示已是最新、新版本横幅与失败文案', async () => {
  seedApp({ builder: '2.0.0', code: 'Z30C120' });
  const bridge = baseBridge();
  bridge.builder_update = vi.fn()
    .mockResolvedValueOnce({ ok: true, newer: false })
    .mockResolvedValueOnce({ ok: true, newer: true, latest: 'builder-v3.0.0', url: 'https://dl/x', mirror_url: '' })
    .mockResolvedValueOnce({ ok: false, error: 'boom' });
  setBridgeForTesting(bridge);
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  const btn = screen.getByRole('button', { name: '检查更新' });
  // ok+not newer → 「已是最新」，无横幅
  fireEvent.click(btn);
  expect(await screen.findByText('已是最新')).toBeTruthy();
  expect(appStore.getState().updateBanner).toBeNull();
  // ok+newer → 横幅副作用 + 去前缀的更新文案
  fireEvent.click(btn);
  await waitFor(() => expect(appStore.getState().updateBanner?.latest).toBe('3.0.0'));
  expect(await screen.findByText('程序有新版本 3.0.0')).toBeTruthy();
  // ok:false → 显示后端错误文案
  fireEvent.click(btn);
  expect(await screen.findByText('boom')).toBeTruthy();
  // 真实拒绝路径：catch 显示 String(e)
  bridge.builder_update = vi.fn(async () => {
    throw new Error('offline');
  });
  fireEvent.click(btn);
  expect(await screen.findByText('Error: offline')).toBeTruthy();
});

test('版本模态框：vers 为空时显示占位并触发一次加载', async () => {
  seedApp();
  const bridge = baseBridge();
  bridge.versions = vi.fn(async () => null);
  setBridgeForTesting(bridge);
  render(<VersionModal bridge={bridge} open onClose={() => undefined} />);
  expect(screen.getByText('—')).toBeTruthy();
  await waitFor(() => expect(bridge.versions).toHaveBeenCalledWith(false));
});

test('版本模态框：非高级模式锁定旧发布版并标出最新与已下载', () => {
  seedApp({ vers: VERS_FULL, vstat: { state: 'ready', sel: { kind: 'builtin', name: '' } } });
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  const onClose = vi.fn();
  render(<VersionModal bridge={bridge} open onClose={onClose} />);
  expect(screen.getByText('🔒 仅可使用最新版本（高级模式可选其他）')).toBeTruthy();
  const latest = screen.getByRole('button', { name: /v1\.2\.0/ });
  expect(latest.disabled).toBe(false);
  expect(latest.textContent).toContain('最新');
  expect(latest.textContent).toContain('已下载');
  const older = screen.getByRole('button', { name: /v1\.1\.0/ }) as HTMLButtonElement;
  expect(older.disabled).toBe(true);
  expect(older.textContent).toContain('🔒');
  fireEvent.click(older);
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(latest);
  expect(onClose).toHaveBeenCalled();
  expect(bridge.select_version).toHaveBeenCalledWith({ kind: 'release', name: 'v1.2.0', sha: SHA });
});

test('版本模态框：高级模式分组齐全并走通提交/SHA/本地源码选择', async () => {
  seedApp({
    settings: { mirror: 'auto', custom_prefix: '', advanced: true },
    vers: VERS_FULL,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' } },
  });
  const bridge = baseBridge();
  bridge.commits = vi.fn()
    .mockResolvedValueOnce({ ok: true, commits: [{ sha: 'c'.repeat(40), title: 'fix bug', cached: true }] })
    .mockResolvedValueOnce({ ok: false, key: 'failed', detail: 'boom' });
  bridge.choose_folder = vi.fn(async () => '/src/wl');
  setBridgeForTesting(bridge);
  const onClose = vi.fn();
  render(<VersionModal bridge={bridge} open onClose={onClose} />);
  expect(screen.getByText('其他标签')).toBeTruthy();
  expect(screen.getByText('分支')).toBeTruthy();
  expect(screen.getByText('最近提交')).toBeTruthy();
  expect(screen.getByText('程序内置')).toBeTruthy();
  expect(screen.getByRole('button', { name: /程序内置 1\.2\.0/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: /beta/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'main' })).toBeTruthy();
  // 提交列表：成功展示标题与已下载徽标
  fireEvent.click(screen.getByRole('button', { name: '加载 main 的提交' }));
  await waitFor(() => expect(screen.getByText('fix bug')).toBeTruthy());
  expect(screen.getByRole('button', { name: /fix bug/ }).textContent).toContain('已下载');
  // 提交列表：失败文案
  fireEvent.click(screen.getByRole('button', { name: '加载 main 的提交' }));
  await waitFor(() => expect(screen.getByText('失败：boom')).toBeTruthy());
  // SHA 输入：非法显示红框且不选择
  const shaInput = screen.getByPlaceholderText('提交 SHA（40 位）');
  fireEvent.change(shaInput, { target: { value: 'zz' } });
  fireEvent.click(screen.getByRole('button', { name: '使用' }));
  expect((shaInput as HTMLInputElement).style.borderColor).toBe('var(--bad)');
  expect(onClose).not.toHaveBeenCalled();
  // 合法 SHA（大写自动小写化）→ 选择 commit
  fireEvent.change(shaInput, { target: { value: 'C'.repeat(40) } });
  fireEvent.click(screen.getByRole('button', { name: '使用' }));
  expect(onClose).toHaveBeenCalled();
  expect(bridge.select_version).toHaveBeenCalledWith({ kind: 'commit', name: 'c'.repeat(7), sha: 'c'.repeat(40) });
  // 本地源码文件夹
  onClose.mockClear();
  fireEvent.click(screen.getByRole('button', { name: '选择本地源码文件夹…' }));
  await waitFor(() => expect(bridge.select_version).toHaveBeenLastCalledWith({ kind: 'local', path: '/src/wl' }));
  expect(bridge.choose_folder).toHaveBeenCalledWith('');
});

test('功能选择器：分段开关两个方向与胶囊单选取消', () => {
  const bridge = seedReady(MATCH);
  render(<InstallPage bridge={bridge} />);
  // 满选 → 点「自定义」：逐项全开，三个胶囊全亮
  fireEvent.click(screen.getByRole('button', { name: '自定义' }));
  expect(appStore.getState().states.full).toBeUndefined();
  expect(screen.getByRole('button', { name: 'M 档 900 秒' }).className).toContain('on');
  // 再点「全部功能（推荐）」→ 恢复满选
  fireEvent.click(screen.getByRole('button', { name: '全部功能（推荐）' }));
  expect(appStore.getState().states.full).toBe(true);
  // 取消一项进入自定义，再点「全部功能（推荐）」→ 再次满选
  fireEvent.click(screen.getByRole('button', { name: 'M 档 900 秒' }));
  expect(appStore.getState().states.m900).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '全部功能（推荐）' }));
  expect(appStore.getState().states.full).toBe(true);
  expect(screen.getByRole('button', { name: 'M 档 900 秒' }).className).toContain('on');
});

test('功能选择器：实验模块开关落库', () => {
  const bridge = seedReady(MATCH, MODS_INFO);
  render(<InstallPage bridge={bridge} />);
  // 实验模块开关在高级设置折叠区（Task 8 移入）：展开后点选。
  fireEvent.click(screen.getByRole('button', { name: '高级设置' }));
  const mod = screen.getByRole('button', { name: /实验模块/ });
  expect(mod.className).not.toContain('on');
  fireEvent.click(mod);
  expect(screen.getByRole('button', { name: /实验模块/ }).className).toContain('on');
  expect(appStore.getState().mods.m1).toBe(true);
});

test('构建：文件已存在时提供覆盖按钮并携带 overwrite 重发', async () => {
  const bridge = seedReady(MATCH);
  let builds = 0;
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'build') {
      builds += 1;
      return builds === 1
        ? { ok: false, job: 'patch', key: 'kit_exists', detail: 'E:/WL.PATCH' }
        : { ok: true, job: 'patch', files: ['Z30/WL.PATCH'], folder: 'E:\\', sha256: SHA, patch_bytes: 4096, mods: [], fat32_compat: false };
    }
    return { ok: true, status: 'match', card_version: '1.2.0', expected_version: '1.2.0' };
  });
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '开始：生成加载器' }));
  await waitFor(() => expect(screen.getByText('✗ 未写入')).toBeTruthy());
  expect(screen.getByText('文件已存在：E:/WL.PATCH')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '覆盖已有文件' }));
  await waitFor(() => expect(screen.getByText('安装完成')).toBeTruthy());
  const second = (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.filter(c => c[0] === 'build')[1];
  expect((second[1] as unknown[])[4]).toBe(true);
});

test('构建：access 回复改为打开卡步骤并写入卡片状态', async () => {
  const bridge = seedReady(MATCH);
  bridge.call = vi.fn(async (method: string) =>
    method === 'build'
      ? { ok: false, status: 'access', key: 'card_access', detail: '' }
      : null,
  );
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '开始：生成加载器' }));
  await waitFor(() => expect(appStore.getState().opened).toBe('card'));
  expect(appStore.getState().result).toBeNull();
  expect(targetStore.getState().card?.status).toBe('access');
  expect(screen.getByText('请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy();
});

test('时刻②：继续时重新检测，卡上仍无相机记录 → 面板内提示，仍然继续后发起写入', async () => {
  const bridge = seedReady(MISMATCH);
  bridge.call = vi.fn(async (method: string) =>
    method === 'build' ? { ok: true, folder: 'E:\\' } : method === 'inspect_card' ? AWAIT : null,
  );
  const calls = (): unknown[][] => (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls;
  const count = (m: string): number => calls().filter(c => c[0] === m).length;
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '生成加载器固件' }));
  await waitFor(() => expect(screen.getByText('安装进度')).toBeTruthy());
  // 旧结果面板的「已刷好，重新检测」与「详情」折叠都不在了
  expect(screen.queryByRole('button', { name: '已刷好，重新检测' })).toBeNull();
  expect(document.querySelector('details')).toBeNull();
  const before = count('inspect_card');
  fireEvent.click(screen.getByRole('button', { name: '我已在相机里更新，继续' }));
  await waitFor(() => expect(count('inspect_card')).toBeGreaterThan(before));
  await waitFor(() => expect(screen.getByText('卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。')).toBeTruthy());
  expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '仍然继续' }));
  await waitFor(() => expect(calls().filter(c => c[0] === 'build')[1]).toBeDefined());
  expect((calls().filter(c => c[0] === 'build')[1]?.[1] as unknown[])[0]).toBe('patch');
  // 构建成功不再钉住「选择功能」步
  expect(appStore.getState().opened).toBeNull();
});

test('本地文件夹：生成加载器后可以继续写入，不被「还没检测到加载器」卡住', async () => {
  const bridge = seedReady(MISSING);
  targetStore.setState(s => ({ ...s, mode: 'local', path: 'C:/out', card: { ok: false, status: 'missing' } }));
  bridge.call = vi.fn(async (method: string) =>
    method === 'build' ? { ok: true, folder: 'C:/out' } : method === 'inspect_card' ? { ok: false, status: 'missing' } : null,
  );
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('生成加载器到这个文件夹')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '开始：生成加载器' }));
  await waitFor(() => expect(screen.getByText('安装进度')).toBeTruthy());
  expect(screen.getByText('把生成的 EG209020.BIN 复制到存储卡根目录。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '我已在相机里更新，继续' }));
  await waitFor(() => expect(screen.getByText('安装完成')).toBeTruthy());
  expect(screen.queryByText('还没检测到加载器，请先在相机里完成固件更新')).toBeNull();
  const builds = (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.filter(c => c[0] === 'build');
  expect((builds[1]?.[1] as unknown[])[0]).toBe('patch');
  expect((builds[1]?.[1] as unknown[])[3]).toBe('C:/out');
});

test('继续：重新检测期间卡被移除 → 不写入、不提示，面板按「没有目标」重绘', async () => {
  const bridge = seedReady(AWAIT);
  bridge.call = vi.fn(async (method: string) => {
    // 模拟驱动器轮询发现卡被拔走：目标清空、检测旗标复位（inspectTarget 发现目标已换会提前返回）
    if (method === 'inspect_card') targetStore.setState(s => ({ ...s, mode: null, path: '', card: null, cardBusy: false }));
    return method === 'build' ? { ok: true, folder: 'E:\\' } : AWAIT;
  });
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '我已在相机里更新，继续' }));
  await waitFor(() => expect(screen.getByText('请先选择存储卡或文件夹')).toBeTruthy());
  expect((bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.some(c => c[0] === 'build')).toBe(false);
  expect(screen.queryByText('卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。')).toBeNull();
});

test('继续：重新检测发现加载器需重刷 → 不写入，面板切到重刷计划且不残留提示', async () => {
  const bridge = seedReady(AWAIT);
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_card' ? MISMATCH : null));
  render(<InstallPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '我已在相机里更新，继续' }));
  await waitFor(() => expect(screen.getByRole('button', { name: '生成加载器固件' })).toBeTruthy());
  expect((bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.some(c => c[0] === 'build')).toBe(false);
  expect(screen.queryByText('卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。')).toBeNull();
  expect(screen.queryByText('还没检测到加载器，请先在相机里完成固件更新')).toBeNull();
});

test('版本步骤：下载中显示进度与取消', () => {
  const bridge = seedReady(MATCH);
  act(() => {
    appStore.setState(s => ({
      ...s,
      vstat: { state: 'downloading', sel: { kind: 'release', name: 'v1.2.0', sha: SHA }, done: 524288, total: 1048576, mirror: 'gh' },
    }));
  });
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('下载 v1.2.0 50%')).toBeTruthy();
  expect(screen.getByText('gh')).toBeTruthy();
  expect((document.querySelector('.progress i') as HTMLElement).style.width).toBe('50%');
  fireEvent.click(screen.getByRole('button', { name: '取消' }));
  expect(bridge.cancel_download).toHaveBeenCalled();
});

test('版本就绪：页面不再渲染版本状态行，改由头部徽章负责', () => {
  const bridge = seedReady(MATCH);
  act(() => {
    appStore.setState(s => ({
      ...s,
      vers: { ...s.vers!, latest: { name: 'v1.2.0', sha: LATEST_SHA }, releases: [{ name: 'v1.2.0', sha: LATEST_SHA }] },
      vstat: { state: 'ready', sel: { kind: 'release', name: 'v1.1.0', sha: SHA }, methods: ['inspect_card'] },
    }));
  });
  render(<InstallPage bridge={bridge} />);
  // 旧版本行（更新/更换/后台刷新）与最新徽标都不再出现在页面里
  expect(screen.queryByRole('button', { name: '⬆ 更新到 v1.2.0' })).toBeNull();
  expect(screen.queryByRole('button', { name: '刷新' })).toBeNull();
  expect(screen.queryByRole('button', { name: '更换' })).toBeNull();
  expect(screen.queryByText('最新')).toBeNull();
});

test('版本步骤：错误行的三种原因文案与三个出口按钮', () => {
  const bridge = seedReady(MATCH);
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { state: 'error', sel: null, key: 'load_failed', error: 'net down' } }));
  });
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('✗ 加载失败：net down')).toBeTruthy();
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { state: 'error', sel: null, key: 'need_new_builder' } }));
  });
  expect(screen.getByText('✗ 此版本需要新版程序，请先更新程序')).toBeTruthy();
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { state: 'error', sel: null, key: 'only_latest' } }));
  });
  expect(screen.getByText('✗ 仅可使用最新版本（高级模式可选其他）')).toBeTruthy();
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { state: 'error', sel: null, key: 'load_failed', error: 'net down' } }));
  });
  fireEvent.click(screen.getByRole('button', { name: '换下载源' }));
  expect(appStore.getState().setModalOpen).toBe(true);
  act(() => {
    appStore.setState(s => ({ ...s, setModalOpen: false }));
  });
  fireEvent.click(screen.getByRole('button', { name: '更换' }));
  expect(appStore.getState().verModalOpen).toBe(true);
  act(() => {
    appStore.setState(s => ({ ...s, verModalOpen: false }));
  });
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  expect(bridge.versions).toHaveBeenCalledWith(false);
});

test('目标步骤：未知记录判定显示卡上没有加载器记录，重新检测不请求访问', async () => {
  const bridge = seedReady({ ok: false, status: 'whatever' } as unknown as CardInfo);
  const inspectCalls = (): unknown[][] =>
    (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.filter(c => c[0] === 'inspect_card').map(c => c.slice(1) as unknown[]);
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('卡上没有加载器记录')).toBeTruthy();
  // 手动覆盖按钮随 go-bar 一并移除
  expect(screen.queryByRole('button', { name: '相机已刷过，直接写入功能' })).toBeNull();
  // 重新检测：清空 override，且不再请求系统授权（对齐旧页 vRecheck）
  targetStore.setState(s => ({ ...s, override: 'patch' }));
  const before = inspectCalls().length;
  fireEvent.click(screen.getByRole('button', { name: '重新检测' }));
  await waitFor(() => expect(inspectCalls().length).toBeGreaterThan(before));
  const last = inspectCalls()[inspectCalls().length - 1];
  expect(last[0]).toEqual(['E:\\', 'C:/WL/Z_30_0120.bin', false]);
  expect(last[1]).toBe(false);
  expect(targetStore.getState().override).toBeNull();
});

test('目标步骤：未知记录判定与 FAT32 兼容提示，无覆盖按钮', () => {
  const bridge = seedReady({ ok: false, status: 'whatever' } as unknown as CardInfo);
  const { container } = render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('卡上没有加载器记录')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '相机已刷过，直接写入功能' })).toBeNull();
  expect(screen.queryByRole('button', { name: '重新刷加载器' })).toBeNull();
  // match 判定行（✓）+ FAT32 缺失提示
  act(() => {
    targetStore.setState(s => ({ ...s, card: { ok: true, status: 'match', fat32_pat_sync: 'missing' } }));
  });
  expect(container.querySelector('.verdict.ok')).toBeTruthy();
  expect(screen.getByText(/FAT32 卡缺少兼容文件/)).toBeTruthy();
  // mismatch + FAT32 不一致提示
  act(() => {
    targetStore.setState(s => ({
      ...s,
      card: { ok: true, status: 'mismatch', card_version: '1.0.0', expected_version: '1.2.0', fat32_pat_sync: 'mismatch' },
    }));
  });
  expect(screen.getByText(/WL\.PAT 与 WL\.PATCH 内容不一致/)).toBeTruthy();
});

test('目标步骤：present 判定提示先完成第 2 步', () => {
  const bridge = seedReady(PRESENT);
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByText('先完成第 2 步，才能比对加载器')).toBeTruthy();
});

test('源步骤：选择文件校验 bad 与缺失', async () => {
  const bridge = baseBridge();
  bridge.call = vi.fn(async (method: string, args?: unknown[]) =>
    method === 'check_source'
      ? (JSON.stringify(args ?? []).includes('none') ? 'missing' : 'bad')
      : null,
  );
  seedApp({
    info: INFO,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'build'] },
  });
  setBridgeForTesting(bridge);
  render(<InstallPage bridge={bridge} />);
  // 空源：不显示校验徽标
  expect(screen.queryByText('✓ 已校验')).toBeNull();
  // 选择文件 → check_source('bad')
  bridge.choose_source = vi.fn(async () => 'C:/WL/bad.bin');
  fireEvent.click(screen.getByRole('button', { name: '选择文件…' }));
  const calls = (): unknown[][] => (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls;
  await waitFor(() => expect(calls().some(c => c[0] === 'check_source')).toBe(true));
  expect(calls().find(c => c[0] === 'check_source')?.[1]).toEqual(['C:/WL/bad.bin']);
  expect(screen.getByText('✗ 不是原版 Z30 C 1.20')).toBeTruthy();
  expect(screen.getByText('C:/WL/bad.bin')).toBeTruthy();
  // 再次选择 → 校验缺失
  bridge.choose_source = vi.fn(async () => 'C:/WL/none.bin');
  fireEvent.click(screen.getByRole('button', { name: '选择文件…' }));
  await waitFor(() => expect(screen.getByText('✗ 找不到文件')).toBeTruthy());
  expect(bridge.choose_source).toHaveBeenCalledOnce();
});

test('目标步骤：legacy 判定不渲染判定行，mismatch 缺记录显示问号', () => {
  const bridge = seedReady({ ok: true, status: 'legacy' } as unknown as CardInfo);
  const { container } = render(<InstallPage bridge={bridge} />);
  expect(container.querySelector('.verdict')).toBeNull();
  // mismatch 且卡上没有版本记录：旧/新两侧都退化为 ?
  act(() => {
    targetStore.setState(s => ({ ...s, card: { ok: true, status: 'mismatch' } }));
  });
  expect(screen.getByText(/卡上加载器版本旧了/)).toBeTruthy();
  expect(screen.getByText('? → ?')).toBeTruthy();
});

test('目标步骤：点磁贴选卡请求访问、点本地文件夹转本地、浏览对话框选择目录', async () => {
  const bridge = seedReady(MISSING);
  const inspectCalls = (): unknown[][] =>
    (bridge.call as unknown as { mock: { calls: unknown[][] } }).mock.calls.filter(c => c[0] === 'inspect_card').map(c => c.slice(1) as unknown[]);
  const { container } = render(<InstallPage bridge={bridge} />);
  // 点卡磁贴 → selectDrive：三个页签目录同步、覆盖与结果清空、请求访问重检
  fireEvent.click(screen.getByRole('radio', { name: 'E: (NIKON Z 30)' }));
  expect(targetStore.getState().mode).toBe('drive');
  expect(targetStore.getState().path).toBe('E:\\');
  expect(targetStore.getState().override).toBeNull();
  await waitFor(() => {
    const last = inspectCalls()[inspectCalls().length - 1];
    expect(last[0]).toEqual(['E:\\', 'C:/WL/Z_30_0120.bin', false]);
    expect(last[1]).toBe(true);
  });
  // 点「本地文件夹…」 → 本地文件夹模式；输出默认为空 → 判定行消失
  fireEvent.click(screen.getByRole('radio', { name: '本地文件夹…' }));
  expect(targetStore.getState().mode).toBe('local');
  expect(targetStore.getState().path).toBe('');
  expect(container.querySelector('.verdict')).toBeNull();
  // 浏览对话框取消：choose_folder 返回空 → 状态不动
  bridge.choose_folder = vi.fn(async () => '');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  expect(targetStore.getState().path).toBe('');
  // 浏览对话框选中 → 本地目标 + 重新检查
  bridge.choose_folder = vi.fn(async () => 'D:/Out');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(targetStore.getState().path).toBe('D:/Out'));
  await waitFor(() => {
    const last = inspectCalls()[inspectCalls().length - 1];
    expect(last[0]).toEqual(['D:/Out', 'C:/WL/Z_30_0120.bin', false]);
  });
  // 再次浏览换目录 → 同样触发检查
  bridge.choose_folder = vi.fn(async () => 'D:/Out2');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(targetStore.getState().path).toBe('D:/Out2'));
  await waitFor(() => {
    const last = inspectCalls()[inspectCalls().length - 1];
    expect(last[0]).toEqual(['D:/Out2', 'C:/WL/Z_30_0120.bin', false]);
  });
});

test('设置：非最快行、测速中/太慢/连接中文案与自定义地址选项', async () => {
  vi.useFakeTimers();
  try {
    await runSpeedVariants();
  } finally {
    vi.useRealTimers();
  }
});

async function runSpeedVariants(): Promise<void> {
  seedApp({
    mirrors: [
      { id: 'gh', name: 'GitHub' },
      { id: 'jsd', name: 'jsDelivr' },
      { id: 'slow', name: '慢源' },
      { id: 'chk', name: '待连源' },
      { id: 'spd', name: '测速源' },
    ],
  });
  const bridge = baseBridge();
  bridge.speed_state = vi.fn(async () => ({
    running: false,
    everything: true,
    best: 'jsd',
    rows: {
      gh: { state: 'ok', rate: 2e6 },
      jsd: { state: 'ok', rate: 3e6 },
      slow: { state: 'slow' },
      chk: { state: 'check' },
      spd: { state: 'speed' },
    },
  }));
  bridge.save_settings = vi.fn(async () => ({ mirror: 'custom', custom_prefix: '', advanced: false }));
  setBridgeForTesting(bridge);
  render(<SettingsModal bridge={bridge} open onClose={() => undefined} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  fireEvent.click(screen.getByText('各源速度'));   // 明细行收在折叠里，首帧先展开
  // 非最快的 ok 行只有速度条与数值；最快行有标记；自动行尾随最快源名
  expect(screen.getByText('2.0 MB/s')).toBeTruthy();
  expect(screen.getAllByText('最快').length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText('jsDelivr').length).toBeGreaterThanOrEqual(2);
  expect(screen.getByText('太慢')).toBeTruthy();
  expect(screen.getByText('连接中')).toBeTruthy();
  expect(screen.getByText('测速中')).toBeTruthy();
  // 下载源下拉选自定义 → 保存镜像并显示前缀输入
  pickSelectOption(screen.getByTestId('set-mirror-select'), 'set-mirror-opt-custom');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(bridge.save_settings).toHaveBeenCalledWith({ mirror: 'custom' });
  expect(screen.getByPlaceholderText('https://example.com/')).toBeTruthy();
}

test('版本模态框：发布为空回退已下载列表，刷新走后台更新', async () => {
  seedApp({ vers: { ...VERS_FULL, releases: [], downloaded: [{ sha: SHA, label: 'v1.2.0', cached: true }] } });
  const bridge = baseBridge();
  bridge.versions = vi.fn(async () => null);
  setBridgeForTesting(bridge);
  render(<VersionModal bridge={bridge} open onClose={() => undefined} />);
  expect(screen.getByRole('button', { name: /v1\.2\.0/ })).toBeTruthy();
  expect(screen.getByText('已下载')).toBeTruthy();
  // 连回退都为空 → 显示离线错误文案
  act(() => {
    appStore.setState(s => ({
      ...s,
      vers: { ...VERS_FULL, releases: [], downloaded: [], error: 'net down' },
    }));
  });
  expect(screen.getByText('net down')).toBeTruthy();
  // 刷新 → 后台 versions(true)
  fireEvent.click(screen.getByRole('button', { name: '刷新' }));
  await waitFor(() => expect(bridge.versions).toHaveBeenCalledWith(true));
});

test('版本模态框：切换提交分支并处理提交接口异常', async () => {
  seedApp({
    settings: { mirror: 'auto', custom_prefix: '', advanced: true },
    vers: { ...VERS_FULL, branches: [{ name: 'main', sha: SHA }, { name: 'dev', sha: 'e'.repeat(40) }] },
  });
  const bridge = baseBridge();
  bridge.commits = vi.fn(async () => {
    throw new Error('git off');
  });
  setBridgeForTesting(bridge);
  render(<VersionModal bridge={bridge} open onClose={() => undefined} />);
  expect(screen.getByRole('button', { name: '加载 main 的提交' })).toBeTruthy();
  pickSelectOption(screen.getByTestId('vers-branch-select'), 'vers-branch-opt-dev');
  expect(screen.getByRole('button', { name: '加载 dev 的提交' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '加载 dev 的提交' }));
  await waitFor(() => expect(screen.getByText('Error: git off')).toBeTruthy());
});

test('步骤卡：默认展开当前步与选择功能步；点标题行折叠后显示摘要与状态胶囊', () => {
  const bridge = seedReady(MATCH);   // 相位 fresh + 源已校验 → 当前步是存储卡
  render(<InstallPage bridge={bridge} />);
  const head = (i: number): HTMLButtonElement =>
    document.querySelectorAll('section.step')[i]?.querySelector('button.step-h') as HTMLButtonElement;
  expect(head(0).getAttribute('aria-expanded')).toBe('false');   // 已完成的原厂固件默认收起
  expect(head(0).textContent).toContain('Z_30_0120.bin · 已校验');
  expect(head(0).textContent).toContain('已就绪');
  expect(head(1).getAttribute('aria-expanded')).toBe('true');
  expect(head(1).textContent).toContain('新卡');
  expect(head(2).getAttribute('aria-expanded')).toBe('true');
  fireEvent.click(head(1));
  expect(head(1).getAttribute('aria-expanded')).toBe('false');
  expect(head(1).textContent).toContain('E: (NIKON Z 30) · 新卡');
  expect(screen.queryByRole('radio', { name: /E: \(NIKON Z 30\)/ })).toBeNull();   // 收起后步骤体不渲染
  fireEvent.click(head(1));
  expect(screen.getByRole('radio', { name: /E: \(NIKON Z 30\)/ })).toBeTruthy();
  fireEvent.click(head(0));
  expect(head(0).getAttribute('aria-expanded')).toBe('true');
});

test('步骤卡：流程钉住的步骤保持展开，点它的标题即解除钉住', () => {
  const bridge = seedReady(PATCH_UPDATE);   // 当前步是选择功能，存储卡步默认收起
  act(() => { appStore.setState(s => ({ ...s, opened: 'card' })); });
  render(<InstallPage bridge={bridge} />);
  expect(screen.getByRole('radio', { name: /E: \(NIKON Z 30\)/ })).toBeTruthy();
  const head = document.querySelectorAll('section.step')[1]?.querySelector('button.step-h') as HTMLButtonElement;
  fireEvent.click(head);
  expect(appStore.getState().opened).toBeNull();
  expect(screen.queryByRole('radio', { name: /E: \(NIKON Z 30\)/ })).toBeNull();
});

test('存储卡状态说明：按卡上状态给出新卡 / 已安装 / 待相机更新 / 已运行四种说法', () => {
  const cases: Array<[CardInfo, string]> = [
    [{ ok: true, status: 'missing', source: 'none' }, '这张卡还没有安装过 Wonder Lantern。第一次需要先刷入加载器（在相机里做一次固件更新），之后就能直接写入功能。'],
    [{ ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: true }, '卡上已安装功能，加载器已是最新。这次只更新功能，不需要再刷加载器。'],
    [{ ok: true, status: 'match', source: 'WL-LOADER.JSON' }, '加载器已写入这张卡，但相机还没有运行过。请先在相机里完成固件更新。'],
    [{ ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: false }, '加载器已在相机里运行过，卡上还没有功能。现在可以写入功能。'],
  ];
  for (const [card, text] of cases) {
    const bridge = seedReady(card);
    // patch-first / patch-update 时当前步是选择功能，存储卡步默认收起（步骤卡
    // 用例已自证）；钉住展开才能断言步骤体里的状态说明。
    act(() => { appStore.setState(s => ({ ...s, opened: 'card' })); });
    const { unmount } = render(<InstallPage bridge={bridge} />);
    expect(screen.getByText(text)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '重新检测' })).toBeNull();   // 正常状态不放「重新检测」
    unmount();
  }
});
