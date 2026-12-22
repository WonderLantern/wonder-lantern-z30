// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页行为测试（Task 9）：选中计数与目标行、溢出禁用、覆盖提示、
   access 授权提示。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BuiltinLut, BootInfo, CardInfo, FeatureInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyInitial, initialTargetState, targetStore } from '../../state/targetStore';
import { PhotoLutPage } from './PhotoLutPage';

const DRIVE = {
  path: 'E:\\',
  name: 'E: (NIKON Z 30)',
  has_dcim: true,
  has_z30: true,
  has_loader_info: true,
  has_patch: false,
};
const LUTS: BuiltinLut[] = Array.from({ length: 17 }, (_, i) => ({
  id: `p${i + 1}`,
  zh: `预设${i + 1}`,
  en: `Preset ${i + 1}`,
  title: `preset${i + 1}`,
  size: 33,
}));
const LUT_INFO: FeatureInfo = {
  presets: ['full'],
  full: [],
  titles: { zh: {}, en: {} },
  labels: { zh: {}, en: {} },
  mods: [],
  lut_precise: true,
};
const VER: VersionsInfo = {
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

/** LUT 页场景：版本就绪、lut 标签激活、单卡自动选中（folders.lut = 卡根目录）。 */
function seedLut(): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: LUT_INFO,
    builtinLuts: LUTS,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'convert_builtin_lut', 'convert_lut'] },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'lut' }));
  setLang('zh');
  setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut']);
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

function replyWith(r: CardInfo | { ok: boolean; lut_slots?: unknown[]; status?: string }): unknown {
  return r;
}

test('选中预设显示已选计数、起始槽位与目标路径行', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, status: 'present', lut_slots: [] }) : null);
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('预设1'));
  expect(screen.getByText('已选 1/16 · 从 LUT01 起依次写入')).toBeTruthy();
  expect(screen.getByText(/E:\\Z30\\LUT\\LUT01\.YF4/)).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(false);
});

test('溢出时写入按钮禁用并显示 lut_slot_range 文案', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [] }) : null);
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('全选前 16 个'));
  // 起始槽位点回 2：16 个预设从 LUT02 起越过 LUT16
  fireEvent.click(screen.getAllByRole('listitem')[1]);
  expect(screen.getByText('超出 LUT16，请减少预设或选择更早的起始槽位')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 16 个 LUT' }) as HTMLButtonElement).disabled).toBe(true);
});

test('槽位已存在时显示将覆盖提示', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [{ slot: 1, exists: true, title: 'old' }] }) : null);
  render(<PhotoLutPage bridge={bridge} />);
  // 槽位 1 已占用 → 自动起始槽位落到 LUT02
  await waitFor(() => expect(screen.getByText(/LUT02\.YF4/)).toBeTruthy());
  fireEvent.click(screen.getByText('预设1'));
  expect(screen.queryByText(/将覆盖已有/)).toBeNull();
  // 手动把起始槽位点回已占用的槽位 1
  fireEvent.click(screen.getByRole('listitem', { name: 'old' }));
  expect(screen.getByText(/将覆盖已有：LUT01/)).toBeTruthy();
});

test('access 回复时显示授权提示且写入禁用', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: false, status: 'access' }) : null);
  render(<PhotoLutPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('允许访问…')).toBeTruthy());
  fireEvent.click(screen.getByText('预设1'));
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
});

test('版本未就绪时不检查，就绪后补跑 LUT 槽位检查（常驻挂载不再错过时机）', async () => {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: LUT_INFO,
    builtinLuts: LUTS,
    vstat: { state: 'idle' },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'lut' }));
  setLang('zh');
  setMethods([]);
  applyInitial({ drives: [DRIVE], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, source: '' });
  const bridge = baseBridge();
  const calls: string[] = [];
  bridge.call = vi.fn(async (method: string) => { calls.push(method); return { ok: true, status: 'present', lut_slots: [] }; });
  setBridgeForTesting(bridge);
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(calls).toEqual([]);
  await act(async () => {
    setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut']);
    appStore.setState(s => ({ ...s, vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'convert_builtin_lut', 'convert_lut'] } }));
  });
  await waitFor(() => expect(calls).toContain('inspect_card'));
});
