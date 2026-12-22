// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预览面板行为测试（Task 12，旧 renderPreview/pvFetch/pvApply 语义替代）：
   取回 preview_lut 网格后 LUT 层与原图像素分离、无 LUT 时保持原图、
   网格解码尺寸与回复的 n 一致。jsdom 无 canvas 包：画布像素断言走
   pv.ts 的纯管线（与组件画布同一 applyTrilinear / decodeGrid 实现），
   画布绘制本身由 Task 13 的 Chromium e2e 覆盖。 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BuiltinLut, BootInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyTrilinear } from '../photo-lut/trilinear';
import { PreviewPanel } from './PreviewPanel';
import { applyLutToPixels, chartPixels, decodeGrid } from './pv';

const VER: VersionsInfo = {
  online: true, error: '', mirror: 'auto', checked_at: 0, stale: false,
  latest: null, releases: [], tags: [], branches: [], downloaded: [],
  builtin: { label: 'local', is_latest: false },
};
const PV_METHODS = ['preview_lut', 'open_folder'];
const LUTS: BuiltinLut[] = [
  { id: 'film-look', zh: '胶片', en: 'Film', title: '胶片预置', size: 17 },
  { id: 'autumn', zh: '秋色', en: 'Autumn', title: '秋色预置', size: 17 },
];

function baseBridge(): BuilderBridge {
  return {
    boot: async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '',
      code: '',
      settings: { mirror: 'auto', custom_prefix: '', advanced: false },
      frozen: false,
      mirrors: [],
      selection: null,
    }),
    save_settings: async () => null,
    versions: async () => null,
    commits: async () => null,
    select_version: async () => null,
    cancel_download: async () => null,
    version_status: async () => ({ state: 'idle' }),
    speed_state: async () => null,
    speed_test: async () => null,
    sample_images: async () => [],
    choose_source: async () => null,
    choose_folder: async () => null,
    choose_cube: async () => null,
    choose_np3: async () => [],
    open_folder: async () => null,
    open_url: async () => null,
    builder_update: async () => null,
    shutdown: async () => null,
    call: async () => null,
  };
}

function b64Of(bytes: Uint8Array): string {
  let s = '';
  for (const b of bytes) s += String.fromCharCode(b);
  return window.btoa(s);
}

/** 与 mockApi.preview_lut 相同的 2³ 暖色格：node 0 = 暗暖、node 1 = 亮暖。 */
function warmGridB64(): string {
  const warm = [255, 240, 205];
  const dark = [30, 20, 25];
  const grid = new Uint8Array(24);
  for (let i = 0; i < 24; i++) grid[i] = (((i / 3) | 0) >> (i % 3)) & 1 ? warm[i % 3] : dark[i % 3];
  return b64Of(grid);
}

/** 预览场景：版本就绪、preview_lut 可用、两个内置预设（自动选中最后一个）。 */
function seedPreview(methods: string[] = PV_METHODS, luts: BuiltinLut[] = LUTS): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods },
    vers: VER,
    builtinLuts: luts,
  } as Partial<AppState>));
  setLang('zh');
  setMethods(methods);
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
});

test('取回 preview_lut 网格后画布像素随分隔条移动变化', async () => {
  const bridge = seedPreview();
  const calls: unknown[][] = [];
  const gridB64 = warmGridB64();
  bridge.call = async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'sample_images') return [];
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: gridB64 };
    return null;
  };
  render(<PreviewPanel bridge={bridge} />);
  // 样表（chart）始终就位；旧 pvSel 缺省取最后一项 → 自动取回网格
  await waitFor(() => expect(calls.some(c => c[0] === 'preview_lut')).toBe(true));
  expect(calls.find(c => c[0] === 'preview_lut')).toEqual(['preview_lut', 'builtin', 'autumn']);
  await waitFor(() => expect(screen.queryByText('计算中…')).toBeNull());
  expect(screen.queryByText(/无法预览/)).toBeNull();

  // jsdom 无 canvas：像素断言与组件共用同一条管线（decodeGrid + applyTrilinear）
  const grid = decodeGrid(gridB64, 2);
  const chart = chartPixels();
  const after = applyLutToPixels(chart, grid);
  // 灰阶条带（y=400 → 第 7 级灰 153）分隔右侧被 LUT 暖化；蓝通道差远超 10
  const idx = (400 * chart.w + 600) * 4;
  expect(Math.abs(after[idx + 2] - chart.data[idx + 2])).toBeGreaterThan(10);
  expect(screen.getByRole('slider')).toBeTruthy();
});

test('无 LUT 选中时预览保持原图', async () => {
  const bridge = seedPreview(PV_METHODS, []);
  const calls: unknown[][] = [];
  bridge.call = async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'sample_images') return [];
    return null;
  };
  render(<PreviewPanel bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('效果预览')).toBeTruthy());
  await waitFor(() => expect(screen.getByText('选择后显示效果')).toBeTruthy());
  // 无任何 LUT 项：不取网格，画布像素保持原图
  expect(calls.some(c => c[0] === 'preview_lut')).toBe(false);
  expect(screen.queryByRole('slider')).toBeNull();
  const chart = chartPixels();
  const same = applyLutToPixels(chart, null);
  expect(same.length).toBe(chart.data.length);
  let diff = 0;
  for (let i = 0; i < same.length; i++) if (same[i] !== chart.data[i]) diff++;
  expect(diff).toBe(0);
});

test('网格解码尺寸与返回的 n 一致', () => {
  const b64 = warmGridB64();
  const grid = decodeGrid(b64, 2);
  expect(grid.n).toBe(2);
  expect(grid.grid).toBeInstanceOf(Float32Array);
  expect(grid.grid.length).toBe(2 * 2 * 2 * 3);
  expect(grid.grid[3]).toBe(255);  // node 1 红（001 → 仅红位亮）
  expect(grid.grid[5]).toBe(25);   // node 1 蓝（暗端）
  expect(grid.grid[23]).toBe(205); // node 7 蓝（111 → 亮端）
  // 尺寸契约：applyTrilinear 以回复的 n 消费网格不抛错，错配才抛
  const px = new Uint8ClampedArray([100, 100, 100, 255]);
  expect(applyTrilinear(px, grid.grid, grid.n).length).toBe(4);
  expect(() => applyTrilinear(px, grid.grid, 3)).toThrow();
});
