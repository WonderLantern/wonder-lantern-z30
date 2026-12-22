// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页行为测试（Task 10，PageNp3 语义替代）：标题与入口、卷名逐字
   保留、access 待决流程、槽位网格与删除入口、多选写入与越界禁用、检查触发
   时机（版本就绪补跑 / 重进页面补跑）。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BuiltinNp3, BootInfo, FeatureInfo, Np3SlotInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyInitial, initialTargetState, setCustomFolder, targetStore } from '../../state/targetStore';
import { CloudColorPage } from './CloudColorPage';

const DRIVE = {
  path: 'E:\\',
  name: 'E: (NIKON Z 30)',
  has_dcim: true,
  has_z30: true,
  has_loader_info: true,
  has_patch: false,
};
const NP3_PRESETS: BuiltinNp3[] = [
  { ref: 'builtin:filmic', zh: '经典胶片', en: 'Filmic', title: 'Filmic', author: 'Fabio Oliveira', tags_zh: '均衡 · 日常', tags_en: 'balanced, everyday' },
  { ref: 'builtin:vitality', zh: '活力胶片', en: 'Vitality Film', title: 'Vitality Film', author: 'Peng Mango', tags_zh: '明亮 · 户外', tags_en: 'bright, outdoors' },
];
const NP3_INFO: FeatureInfo = {
  presets: ['full'],
  full: [],
  titles: { zh: {}, en: {} },
  labels: { zh: {}, en: {} },
  mods: [],
  builtin_np3: NP3_PRESETS,
};
const VER: VersionsInfo = {
  online: true, error: '', mirror: 'auto', checked_at: 0, stale: false,
  latest: null, releases: [], tags: [], branches: [], downloaded: [],
  builtin: { label: 'local', is_latest: false },
};
const NP3_METHODS = ['inspect_np3_slots', 'inspect_np3_file', 'convert_cloud_np3', 'delete_cloud_np3_slot', 'inspect_card', 'list_drives'];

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

/** 云创色彩场景：版本就绪、np3 标签激活、单卡自动选中（folders.np3 = 卡根目录）。 */
function seedNp3(methods: string[] = NP3_METHODS): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: NP3_INFO,
    builtinNp3: NP3_PRESETS,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'np3' }));
  setLang('zh');
  setMethods(methods);
  applyInitial({ drives: [DRIVE], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, source: '' });
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  return bridge;
}

afterEach(() => {
  cleanup();
  setBridgeForTesting(null);
  setMethods([]);
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
});

function baseName(p: string): string {
  return p.split(/[\\/]/).pop() ?? p;
}

test('显示云创色彩标题与 NP3 选择入口', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async () => ({ ok: true, np3_slots: [] }));
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('云创色彩')).toBeTruthy();
  expect(screen.getByText('选择 .NP3 文件…')).toBeTruthy();
});

test('带空格卷名逐字显示且不被 trim', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async () => ({ ok: true, np3_slots: [] }));
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  act(() => { setCustomFolder('np3', '/Volumes/NIKON Z 30 '); });
  // /Volumes/ 卷名按 outputPath 语义原样保留，尾空格不裁剪
  expect(screen.getByText('→ /Volumes/NIKON Z 30 /Z30/NP3/B01.YF4')).toBeTruthy();
});

test('access 回复：显示请在 macOS 窗口中确认存储卡文案 + 允许访问按钮，写入禁用', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_np3_slots' ? { ok: false, status: 'access', key: 'card_access' } : null);
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy());
  expect(screen.getByText('允许访问…')).toBeTruthy();
  fireEvent.click(screen.getByText('经典胶片'));
  expect((screen.getByRole('button', { name: '写入云创色彩' }) as HTMLButtonElement).disabled).toBe(true);
});

test('槽位网格显示已有槽位标题；删除按钮仅在方法可用时出现', async () => {
  const slots: Np3SlotInfo[] = [
    { slot: 1, exists: true, title: 'Cur01' },
    { slot: 2, exists: true },
  ];
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_np3_slots' ? { ok: true, np3_slots: slots } : null);
  const view = render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  expect(screen.getAllByText('×').length).toBe(2);
  // 删除方法不可用时删除入口整体消失
  view.unmount();
  const bridge2 = seedNp3(['inspect_np3_slots', 'inspect_np3_file', 'convert_cloud_np3', 'inspect_card', 'list_drives']);
  bridge2.call = vi.fn(async (method: string) =>
    method === 'inspect_np3_slots' ? { ok: true, np3_slots: slots } : null);
  render(<CloudColorPage bridge={bridge2} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  expect(screen.queryByText('×')).toBeNull();
});

test('选多文件后从首个空闲槽依次写入且越界禁用（np3_slot_range）', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') {
      const stem = (baseName(String(callArgs?.[0] ?? '')) ?? '').replace(/\.[^.]+$/, '');
      return { ok: true, name: baseName(String(callArgs?.[0] ?? '')), stem, version: '0310', base_name: 'Tester', has_curve: true };
    }
    if (method === 'convert_cloud_np3') return { ok: true, title: `YF4-${callArgs?.[3]}` };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await act(async () => { await Promise.resolve(); });
  // 从首个空闲槽起依次写入：目标行折叠为 B01–B02
  expect(screen.getByText('→ E:\\Z30\\NP3\\B01–B02.YF4')).toBeTruthy();
  const go = screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement;
  expect(go.disabled).toBe(false);
  fireEvent.click(go);
  await waitFor(() => expect(screen.getByText('已写入 2 个云创色彩预设')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_cloud_np3')).toEqual([
    ['convert_cloud_np3', 'C:/a/Alpha.np3', 'E:\\', 1, 'Alpha'],
    ['convert_cloud_np3', 'C:/b/Beta.np3', 'E:\\', 2, 'Beta'],
  ]);
  // 起始槽位点回 16：2 个文件越过 B16
  fireEvent.click(screen.getByText('B16'));
  expect(screen.getByText('槽位超出 B16，请减少文件或选择更早的起始槽位')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement).disabled).toBe(true);
});

test('版本未就绪时不检查，就绪后补跑槽位检查（常驻挂载不再错过时机）', async () => {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: NP3_INFO,
    builtinNp3: NP3_PRESETS,
    vstat: { state: 'idle' },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'np3' }));
  setLang('zh');
  setMethods([]);
  applyInitial({ drives: [DRIVE], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, source: '' });
  const bridge = baseBridge();
  const calls: string[] = [];
  bridge.call = vi.fn(async (method: string) => { calls.push(method); return { ok: true, np3_slots: [] }; });
  setBridgeForTesting(bridge);
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(calls).toEqual([]);
  await act(async () => {
    setMethods(NP3_METHODS);
    appStore.setState(s => ({ ...s, vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: NP3_METHODS } }));
  });
  await waitFor(() => expect(calls).toContain('inspect_np3_slots'));
});

test('重新进入页面时补跑槽位检查（旧 switchTab 语义）', async () => {
  const bridge = seedNp3();
  const calls: string[] = [];
  bridge.call = vi.fn(async (method: string) => { calls.push(method); return { ok: true, np3_slots: [] }; });
  // 以构建页为当前页挂载：np3 页常驻隐藏，不触发检查
  act(() => { targetStore.setState(s => ({ ...s, page: 'build' })); });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(calls).toEqual([]);
  act(() => { targetStore.setState(s => ({ ...s, page: 'np3' })); });
  await waitFor(() => expect(calls).toContain('inspect_np3_slots'));
});
