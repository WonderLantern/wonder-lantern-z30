// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* useLutPreview 行为测试：底图链（第一张样图 → 合成色卡兜底 → 自己的照片）、
   preview_lut 顺序取回 + 缓存去重 + 失败占位、thumbPixels 纯函数。jsdom 无
   canvas —— 照片解码走注入桩，色卡兜底为纯像素函数不依赖 canvas。 */
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, type BuilderBridge } from '../../bridge/api';
import type { BuiltinLut } from '../../bridge/types';
import { loadPhotoPixels, type PixSrc, type PvGrid } from '../preview/pv';
import { thumbPixels, useLutPreview, type LutPreviewFocus } from './useLutPreview';

// jsdom 解码不了真实图片：仅替换 loadPhotoPixels（url 为 "ok:宽x高" 则成功返回
// 该尺寸像素，否则按解码失败抛出），chartPixels / cropSmall / applyLutToPixels 仍用真实现。
vi.mock('../preview/pv', async importOriginal => {
  const actual = await importOriginal<typeof import('../preview/pv')>();
  return {
    ...actual,
    loadPhotoPixels: vi.fn(async (id: string, url: string) => {
      const m = /^ok:(\d+)x(\d+)$/.exec(url);
      if (!m) throw new Error('decode failed');
      const w = Number(m[1]);
      const h = Number(m[2]);
      const src: PixSrc = { w, h, data: new Uint8ClampedArray(w * h * 4).fill(9) };
      return { id, src, small: { w: 192, h: 128, data: new Uint8ClampedArray(192 * 128 * 4) } };
    }),
  };
});

const LUTS: BuiltinLut[] = [
  { id: 'p1', zh: '预设1', en: 'Preset 1', title: 'preset1', size: 33 },
  { id: 'p2', zh: '预设2', en: 'Preset 2', title: 'preset2', size: 33 },
  { id: 'p3', zh: '预设3', en: 'Preset 3', title: 'preset3', size: 33 },
];
const FOCUS: readonly LutPreviewFocus[] = LUTS.map(p => ({ kind: 'builtin' as const, ref: p.id, name: p.zh }));

/** 2³ 全亮网格（每字节 255）：任意输入 → 输出全白。 */
const GRID_B64 = btoa(String.fromCharCode(...new Array<number>(24).fill(255)));

interface Call {
  method: string;
  args?: unknown[];
}

function baseBridge(onCall?: (method: string, args?: unknown[]) => unknown): BuilderBridge {
  return {
    boot: vi.fn(async () => null),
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
    call: vi.fn(async (method: string, args?: unknown[]) => {
      if (onCall) return onCall(method, args);
      return null;
    }),
  } as BuilderBridge;
}

afterEach(() => {
  cleanup();
  setBridgeForTesting(null);
});

const previewCalls = (calls: readonly Call[]): Call[] => calls.filter(c => c.method === 'preview_lut');

test('enabled=false 时不发任何调用且 photo 为 null', () => {
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  renderHook(() => useLutPreview(FOCUS, false));
  expect(bridge.call).not.toHaveBeenCalled();
});

test('无样图时回落合成色卡底图并顺序取回每个预设的网格', async () => {
  const calls: Call[] = [];
  const bridge = baseBridge((method, args) => {
    calls.push({ method, args });
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64 };
    return null;
  });
  setBridgeForTesting(bridge);
  const { result } = renderHook(() => useLutPreview(FOCUS, true));
  await waitFor(() => expect(result.current.photo).not.toBeNull());
  expect(result.current.photo?.w).toBe(640);
  expect(result.current.photo?.h).toBe(427);
  expect(result.current.small?.w).toBe(192);
  expect(result.current.small?.h).toBe(128);
  await waitFor(() => expect(result.current.grids.get('b:p3')).toBeDefined());
  expect(previewCalls(calls).map(c => c.args)).toEqual([
    ['builtin', 'p1'],
    ['builtin', 'p2'],
    ['builtin', 'p3'],
  ]);
  const g = result.current.grids.get('b:p1');
  expect(g && g !== 'error' ? g.n : -1).toBe(2);
});

test('preview_lut 失败的项记 error 占位且不阻塞其余项', async () => {
  const bridge = baseBridge((method, args) => {
    if (method === 'preview_lut' && args?.[1] === 'p2') return { ok: false };
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64 };
    return null;
  });
  setBridgeForTesting(bridge);
  const { result } = renderHook(() => useLutPreview(FOCUS, true));
  await waitFor(() => expect(result.current.grids.get('b:p3')).toBeDefined());
  expect(result.current.grids.get('b:p2')).toBe('error');
  expect(result.current.grids.get('b:p1') && result.current.grids.get('b:p1') !== 'error').toBe(true);
  expect(result.current.grids.get('b:p3') && result.current.grids.get('b:p3') !== 'error').toBe(true);
});

test('focusList 变化只补取新增项，已有缓存不重复调用', async () => {
  const bridge = baseBridge(method => {
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64 };
    return null;
  });
  setBridgeForTesting(bridge);
  const { result, rerender } = renderHook(({ list }: { list: readonly LutPreviewFocus[] }) => useLutPreview(list, true), {
    initialProps: { list: FOCUS.slice(0, 2) },
  });
  await waitFor(() => expect(result.current.grids.get('b:p2')).toBeDefined());
  rerender({ list: FOCUS });
  await waitFor(() => expect(result.current.grids.get('b:p3')).toBeDefined());
  expect(bridge.call).toHaveBeenCalledTimes(3); // 3×preview_lut（各恰一次）；样图走 bridge.sample_images 不经 call
});

test('换列表重跑时在途请求的回复仍落缓存并被后续快照带上（in-flight 竞态不缺图）', async () => {
  const calls: Call[] = [];
  const pending = new Map<string, (r: unknown) => void>();
  const bridge = baseBridge((method, args) => {
    calls.push({ method, args });
    if (method === 'preview_lut') {
      return new Promise(res => { pending.set(String(args?.[1]), res); });
    }
    return null;
  });
  setBridgeForTesting(bridge);
  const { result, rerender } = renderHook(
    ({ list }: { list: readonly LutPreviewFocus[] }) => useLutPreview(list, true),
    { initialProps: { list: FOCUS } },
  );
  // 第一轮循环发出 p1 并挂起
  await waitFor(() => expect(pending.has('p1')).toBe(true));
  // 列表身份变化（内容相同）：旧循环失活，新循环因 in-flight 去重跳过 p1，取 p2/p3
  rerender({ list: [...FOCUS] });
  await waitFor(() => expect(pending.has('p2')).toBe(true));
  // 旧循环的回复先到：必须先落缓存（否则 p1 既不在缓存也不在 in-flight，永远缺图）
  await act(async () => {
    pending.get('p1')!({ ok: true, size: 2, grid_b64: GRID_B64 });
    await Promise.resolve();
  });
  // 新循环顺序取回：p2 完成（此刻的 setGrids 快照应把缓存里的 p1 一起带上）后才轮到 p3
  await act(async () => {
    pending.get('p2')!({ ok: true, size: 2, grid_b64: GRID_B64 });
    await Promise.resolve();
  });
  await waitFor(() => expect(pending.has('p3')).toBe(true));
  await act(async () => {
    pending.get('p3')!({ ok: true, size: 2, grid_b64: GRID_B64 });
    await Promise.resolve();
  });
  // 新循环的快照把缓存里的 p1 一起带上
  await waitFor(() => expect(result.current.grids.get('b:p1')).toBeDefined());
  expect(result.current.grids.get('b:p2')).toBeDefined();
  // p1 只发过一次请求，不因竞态重发
  expect(previewCalls(calls).filter(c => c.args?.[1] === 'p1')).toHaveLength(1);
});

test('loadOwn 成功替换底图，own 照片像素成为 photo，样图来源熄灭', async () => {
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  const own: PixSrc = { w: 80, h: 60, data: new Uint8ClampedArray(80 * 60 * 4).fill(200) };
  const { result } = renderHook(() => useLutPreview(FOCUS, true, async () => own));
  await waitFor(() => expect(result.current.photo?.w).toBe(640));
  act(() => {
    result.current.loadOwn(new File([], 'x.jpg'));
  });
  await waitFor(() => expect(result.current.photo?.w).toBe(80));
  expect(result.current.ownBad).toBe(false);
  expect(result.current.photoSource).toBe(null);   // 上传后样图缩略图全熄灭
});

test('loadOwn 失败置 ownBad 且保留原底图', async () => {
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  const { result } = renderHook(() => useLutPreview(FOCUS, true, async () => { throw new Error('bad file'); }));
  await waitFor(() => expect(result.current.photo?.w).toBe(640));
  act(() => {
    result.current.loadOwn(new File([], 'x.jpg'));
  });
  await waitFor(() => expect(result.current.ownBad).toBe(true));
  expect(result.current.photo?.w).toBe(640);
  expect(result.current.photo?.h).toBe(427);
});

test('底图取自 bridge.sample_images（窗口层方法），坏样图跳过、第一张可解码的成为默认照片', async () => {
  const bridge = baseBridge(method => {
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64 };
    return { ok: false, key: 'no_version', _error: true };   // call 通道拿不到样图（真机语义）
  });
  bridge.sample_images = vi.fn(async () => [
    { id: 'bad', url: 'bad:x' },
    { id: 's1', url: 'ok:300x200' },
  ]);
  setBridgeForTesting(bridge);
  const { result } = renderHook(() => useLutPreview(FOCUS, true));
  await waitFor(() => expect(result.current.photo).not.toBeNull());
  expect(result.current.photo?.w).toBe(300);   // s1 的像素成为底图，而非色卡 640×427
  expect(bridge.sample_images).toHaveBeenCalledTimes(1);
});

test('样图清单暴露为 samples，pickSample 切换底图并标记来源，解码按 url 缓存', async () => {
  const bridge = baseBridge(method => {
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64 };
    return { ok: false, key: 'no_version', _error: true };
  });
  bridge.sample_images = vi.fn(async () => [
    { id: 's1', url: 'ok:300x200' },
    { id: 's2', url: 'ok:200x400' },
  ]);
  setBridgeForTesting(bridge);
  const { result } = renderHook(() => useLutPreview(FOCUS, true));
  await waitFor(() => expect(result.current.photoSource).toBe('s1'));   // 默认底图 = 第一张
  expect(result.current.samples.map(s => s.id)).toEqual(['s1', 's2']);  // 清单供缩略图条
  expect(result.current.photo?.w).toBe(300);

  act(() => { result.current.pickSample('s2', 'ok:200x400'); });
  await waitFor(() => expect(result.current.photoSource).toBe('s2'));
  expect(result.current.photo?.w).toBe(200);
  expect(result.current.photo?.h).toBe(400);

  // 解码按 url 缓存：切回 s1 再切 s2，每个 url 只解码一次
  act(() => { result.current.pickSample('s1', 'ok:300x200'); });
  await waitFor(() => expect(result.current.photoSource).toBe('s1'));
  act(() => { result.current.pickSample('s2', 'ok:200x400'); });
  await waitFor(() => expect(result.current.photo?.w).toBe(200));
  const urls = vi.mocked(loadPhotoPixels).mock.calls.map(c => c[1]);
  expect(urls.filter(u => u === 'ok:200x400')).toHaveLength(1);
  expect(urls.filter(u => u === 'ok:300x200')).toHaveLength(1);
});

test('pickSample 解码失败时保持当前底图与来源不变', async () => {
  const bridge = baseBridge(method => {
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64 };
    return { ok: false, key: 'no_version', _error: true };
  });
  bridge.sample_images = vi.fn(async () => [{ id: 's1', url: 'ok:300x200' }]);
  setBridgeForTesting(bridge);
  const { result } = renderHook(() => useLutPreview(FOCUS, true));
  await waitFor(() => expect(result.current.photoSource).toBe('s1'));
  act(() => { result.current.pickSample('bad', 'bad:x'); });
  await act(async () => { await Promise.resolve(); });
  expect(result.current.photo?.w).toBe(300);      // 底图保留
  expect(result.current.photoSource).toBe('s1');  // 来源不变（高亮不漂移）
});

test('thumbPixels：无网格返回原图副本，有网格按 2³ 网格变色', () => {
  const small: PixSrc = {
    w: 2,
    h: 2,
    data: new Uint8ClampedArray([100, 100, 100, 255, 100, 100, 100, 255, 100, 100, 100, 255, 100, 100, 100, 255]),
  };
  const same = thumbPixels(small, null);
  expect(Array.from(same.data)).toEqual(Array.from(small.data));
  expect(same).not.toBe(small);
  const grid: PvGrid = { grid: new Float32Array(24).fill(255), n: 2 };
  const lit = thumbPixels(small, grid);
  expect(Array.from(lit.data.slice(0, 3))).toEqual([255, 255, 255]);
});
