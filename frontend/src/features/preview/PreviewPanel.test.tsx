// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预览面板行为测试（Task 12，旧 renderPreview/pvFetch/pvApply 语义替代）：
   取回 preview_lut 网格后 LUT 层与原图像素分离、无 LUT 时保持原图、
   网格解码尺寸与回复的 n 一致。jsdom 无 canvas 包：画布像素断言走
   pv.ts 的纯管线（与组件画布同一 applyTrilinear / decodeGrid 实现），
   画布绘制本身由 Task 13 的 Chromium e2e 覆盖。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BuiltinLut, BootInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyTrilinear } from '../photo-lut/trilinear';
import { PreviewPanel } from './PreviewPanel';
import { applyLutToPixels, chartPixels, cropSmall, decodeGrid, loadPhotoPixels, type PixSrc } from './pv';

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

// ---------------------------------------------------------------------------
// 新增覆盖：面板渲染门槛、样图解码失败跳过、cube 文件模式、失败/进行中
// 状态、预设切换，以及 pv.ts 的 cropSmall / loadPhotoPixels。
// ---------------------------------------------------------------------------

test('预览不可用时面板不渲染且零调用', () => {
  const bridge = seedPreview(['open_folder'], LUTS);
  const calls: unknown[][] = [];
  bridge.call = async (method: string) => {
    calls.push([method]);
    return null;
  };
  const { container } = render(<PreviewPanel bridge={bridge} />);
  expect(container.querySelector('.panel')).toBeNull();
  expect(calls.length).toBe(0);
  // 版本未就绪同样不渲染
  act(() => {
    appStore.setState(s => ({ ...s, vstat: { state: 'idle' } }));
  });
  expect(container.querySelector('.panel')).toBeNull();
});

test('样图解码失败逐个跳过，合成色卡仍可用', async () => {
  const bridge = seedPreview();
  bridge.call = async (method: string) => {
    if (method === 'sample_images') return [{ id: 'temple', url: 'file:///tmp/temple.jpg' }];
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: warmGridB64() };
    return null;
  };
  render(<PreviewPanel bridge={bridge} />);
  // 样图无法解码（jsdom 无 img.decode）→ 缩略图只剩合成色卡
  await waitFor(() => expect(screen.getByTitle('肤色与色卡')).toBeTruthy());
  expect(screen.queryByTitle('建筑')).toBeNull();
  // 网格就位 → 左右双层画布
  await waitFor(() => expect(document.querySelector('[data-testid="pv-canvas-after"]')).toBeTruthy());
  expect(screen.getAllByTestId('pv-canvas').length).toBe(1);
});

test('选择 .cube 文件后新增文件项并按 file 引用取网格', async () => {
  const bridge = seedPreview();
  const calls: unknown[][] = [];
  bridge.call = async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'sample_images') return [];
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: warmGridB64() };
    return null;
  };
  bridge.choose_cube = vi.fn(async () => '/p/cool.cube');
  render(<PreviewPanel bridge={bridge} />);
  await waitFor(() => expect(screen.getByTestId('pv-pick')).toBeTruthy());
  expect((screen.getByTestId('pv-pick') as HTMLSelectElement).value).toBe('b:autumn');
  fireEvent.click(screen.getByRole('button', { name: '.cube 文件' }));
  await waitFor(() => expect(calls.some(c => c[0] === 'preview_lut' && c[1] === 'file')).toBe(true));
  expect(calls.find(c => c[0] === 'preview_lut' && c[1] === 'file')).toEqual(['preview_lut', 'file', '/p/cool.cube']);
  const sel = screen.getByTestId('pv-pick') as HTMLSelectElement;
  expect(sel.value).toBe('f:/p/cool.cube');
  expect(screen.getByRole('option', { name: 'cool.cube' })).toBeTruthy();
});

test('preview_lut 失败回复显示无法预览并退回单画布', async () => {
  const bridge = seedPreview();
  bridge.call = async (method: string) => {
    if (method === 'sample_images') return [];
    if (method === 'preview_lut') return { ok: false, key: 'failed', detail: 'boom' };
    return null;
  };
  render(<PreviewPanel bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('无法预览：失败：boom')).toBeTruthy());
  expect(document.querySelector('[data-testid="pv-canvas-after"]')).toBeNull();
  expect(document.querySelector('[data-testid="pv-canvas"]')).toBeTruthy();
  expect(screen.queryByRole('slider')).toBeNull();
});

test('网格取回期间显示计算中，落地后切换双层画布', async () => {
  const bridge = seedPreview();
  let resolveFn: ((r: unknown) => void) | null = null;
  bridge.call = async (method: string) => {
    if (method === 'sample_images') return [];
    if (method === 'preview_lut') return new Promise(resolve => { resolveFn = resolve; });
    return null;
  };
  render(<PreviewPanel bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('计算中…')).toBeTruthy());
  expect(screen.queryByText(/无法预览/)).toBeNull();
  resolveFn?.({ ok: true, size: 2, grid_b64: warmGridB64() });
  await waitFor(() => expect(screen.queryByText('计算中…')).toBeNull());
  expect(document.querySelector('[data-testid="pv-canvas-after"]')).toBeTruthy();
});

test('下拉切换内置预设分别取网格', async () => {
  const bridge = seedPreview();
  const calls: unknown[][] = [];
  bridge.call = async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'sample_images') return [];
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: warmGridB64() };
    return null;
  };
  render(<PreviewPanel bridge={bridge} />);
  await waitFor(() => expect(calls.filter(c => c[0] === 'preview_lut').length).toBe(1));
  fireEvent.change(screen.getByTestId('pv-pick'), { target: { value: 'b:film-look' } });
  await waitFor(() => expect(calls.filter(c => c[0] === 'preview_lut').length).toBe(2));
  expect(calls.filter(c => c[0] === 'preview_lut')[1]).toEqual(['preview_lut', 'builtin', 'film-look']);
});

test('cropSmall 对 3:2 源做中心裁切重采样', () => {
  const src: PixSrc = { w: 12, h: 8, data: new Uint8ClampedArray(12 * 8 * 4) };
  const put = (x: number, y: number, r: number, g: number, b: number): void => {
    const o = (y * 12 + x) * 4;
    src.data[o] = r;
    src.data[o + 1] = g;
    src.data[o + 2] = b;
    src.data[o + 3] = 255;
  };
  put(0, 0, 250, 10, 20);
  put(6, 4, 120, 120, 77);
  const small = cropSmall(src);
  expect(small.w).toBe(192);
  expect(small.h).toBe(128);
  const at = (x: number, y: number): number[] => {
    const o = (y * 192 + x) * 4;
    return [small.data[o], small.data[o + 1], small.data[o + 2], small.data[o + 3]];
  };
  expect(at(5, 5)).toEqual([250, 10, 20, 255]);
  expect(at(100, 70)).toEqual([120, 120, 77, 255]);
});

test('cropSmall 对非 3:2 源取源像素中心窗（旧 canvas cover 语义）', () => {
  // 100×75（4:3）：cover 缩放 s=1.92，纵向中心窗起点为源像素 (75−128/1.92)/2≈4.17。
  // R 通道编码行号：旧页语义首行取源 y=4 → R=12；把目标偏移当源偏移用的
  // 错误实现会取 y=8 → R=24。末行 y=127 → 源 y=70 → R=210。
  const src: PixSrc = { w: 100, h: 75, data: new Uint8ClampedArray(100 * 75 * 4) };
  for (let y = 0; y < 75; y++) {
    for (let x = 0; x < 100; x++) {
      const o = (y * 100 + x) * 4;
      src.data[o] = y * 3;
      src.data[o + 3] = 255;
    }
  }
  const small = cropSmall(src);
  expect(small.data[0]).toBe(12);
  expect(small.data[127 * 192 * 4]).toBe(210);
});

test('loadPhotoPixels 在无解码能力环境拒绝', async () => {
  await expect(loadPhotoPixels('own', 'blob:x')).rejects.toThrow();
});

test('样图回复异常退化为合成色卡，网格解码失败显示降级文案', async () => {
  const bridge = seedPreview();
  bridge.call = vi.fn(async (method: string) => {
    // callApi 永不 reject：异常被折成 {ok:false,...} 失败回复，asImages 过滤掉非数组
    if (method === 'sample_images') throw new Error('samples boom');
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: '%%%not-base64%%%' };
    return null;
  });
  render(<PreviewPanel bridge={bridge} />);
  // 样图回复异常 → 退化为只用合成色卡
  await waitFor(() => expect(screen.getByTitle('肤色与色卡')).toBeTruthy());
  expect(screen.queryByTitle('建筑')).toBeNull();
  // 非法 base64 → decodeGrid 抛错进入 catch，文案不带「失败：」前缀
  await waitFor(() => expect(screen.getByText(/无法预览：/)).toBeTruthy());
  expect(screen.getByText(/无法预览：/).textContent).not.toContain('失败：');
  expect(document.querySelectorAll('[data-testid="pv-canvas"]').length).toBe(1);
  expect(document.querySelectorAll('[data-testid="pv-canvas-after"]').length).toBe(0);
});

test('点选缩略图与自己的照片载入失败提示', async () => {
  const bridge = seedPreview();
  render(<PreviewPanel bridge={bridge} />);
  const chart = await screen.findByTitle('肤色与色卡');
  fireEvent.click(chart);
  expect(chart.className).toContain('on');
  // 自己的照片：jsdom 无法解码 → 提示无法打开（blob 工具需临时补齐）
  const createObjectURL = vi.fn(() => 'blob:test');
  const revokeObjectURL = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true });
  Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true });
  try {
    fireEvent.click(screen.getByRole('button', { name: '换一张自己的照片' }));
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    Object.defineProperty(input, 'files', {
      value: [new File(['x'], 'a.jpg', { type: 'image/jpeg' })],
      configurable: true,
    });
    fireEvent.change(input);
    await waitFor(() => expect(screen.getByText('无法打开这张照片')).toBeTruthy());
    expect(createObjectURL).toHaveBeenCalledWith(expect.any(File));
  } finally {
    delete (URL as unknown as { createObjectURL?: unknown }).createObjectURL;
    delete (URL as unknown as { revokeObjectURL?: unknown }).revokeObjectURL;
  }
});

test('默认实例无 pv 类；variant="pv" 时根元素带 pv', async () => {
  const bridge = seedPreview();
  bridge.call = async (method: string) => (method === 'sample_images' ? [] : null);
  const { container } = render(<PreviewPanel bridge={bridge} />);
  await waitFor(() => expect(container.querySelector('.panel')).toBeTruthy());
  expect(container.querySelector('.panel')?.className).not.toContain('pv');
  const { container: c2 } = render(<PreviewPanel bridge={bridge} variant="pv" />);
  await waitFor(() => expect(c2.querySelector('.panel')).toBeTruthy());
  expect(c2.querySelector('.panel')?.className).toContain('pv');
});
