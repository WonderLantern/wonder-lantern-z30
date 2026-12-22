// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页行为测试（Task 10，PageNp3 语义替代）：标题与入口、卷名逐字
   保留、access 待决流程、槽位网格与删除入口、多选写入与越界禁用、检查触发
   时机（版本就绪补跑 / 重进页面补跑）。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinNp3, BootInfo, FeatureInfo, Np3SlotInfo, VersionsInfo } from '../../bridge/types';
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

test('内置配方：点选加入带徽标与版本行，再点取消', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_np3_slots' ? { ok: true, np3_slots: [] } : null);
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('尚未选择配方')).toBeTruthy();
  // 内置配方区块：标题、标签与创作者署名
  expect(screen.getByText('内置配方')).toBeTruthy();
  expect(screen.getByText('均衡 · 日常')).toBeTruthy();
  expect(screen.getByText('Fabio Oliveira')).toBeTruthy();
  const btn = screen.getByText('经典胶片').closest('button') as HTMLButtonElement;
  expect(btn.title).toBe('Filmic · Fabio Oliveira');
  fireEvent.click(btn);
  expect(screen.getByText('已选 1/16')).toBeTruthy();
  expect(screen.getByText('→ E:\\Z30\\NP3\\B01.YF4')).toBeTruthy();
  expect(screen.getByText('01')).toBeTruthy();
  expect(screen.getByText('NP3 0310 · Fabio Oliveira')).toBeTruthy();
  // 再点一次取消，回到空态
  fireEvent.click(screen.getByText('经典胶片'));
  expect(screen.getByText('尚未选择配方')).toBeTruthy();
  expect(screen.queryByText('01')).toBeNull();
  expect(screen.queryByText('NP3 0310 · Fabio Oliveira')).toBeNull();
});

test('选择 .NP3：去重、读取失败标记、字段缺失回退、移除与清空', async () => {
  const bridge = seedNp3();
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/a/Alpha.np3', 'C:/b/Broken.np3', 'C:/c/NoStem.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') {
      const p = String(callArgs?.[0] ?? '');
      if (p.includes('Broken')) return { ok: false, key: 'np3_unsupported' };
      if (p.includes('Alpha')) return { ok: true, path: '', name: '', stem: 'X'.repeat(40), version: '0310', base_name: 'Tester', has_curve: true };
      return { ok: true };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  // 去重：同一文件只入列一次；错误条目不计入计数
  expect(screen.getByText('已选 2/16')).toBeTruthy();
  expect(screen.getByText('无法读取：只能转换 Flexible Color（0310）配方，且旧版「色相」滑块要保持默认')).toBeTruthy();
  // 字段回退：path/name 取所选值，标题截到 31 字符，has_curve 显示 257pt
  expect(screen.getByText('NP3 0310 · Tester · 257pt')).toBeTruthy();
  let inputs = screen.getAllByPlaceholderText('名称（ASCII，最多 31 字符）') as HTMLInputElement[];
  expect(inputs.length).toBe(2);
  expect(inputs[0]?.value).toBe('X'.repeat(31));
  expect(inputs[1]?.value).toBe('NoStem');
  // 移除坏文件行
  const removeBtns = screen.getAllByText('移除');
  expect(removeBtns.length).toBe(3);
  fireEvent.click(removeBtns[1] as HTMLButtonElement);
  expect(screen.queryByText(/无法读取：/)).toBeNull();
  expect(screen.getByText('已选 2/16')).toBeTruthy();
  // 手改卷名后清空
  inputs = screen.getAllByPlaceholderText('名称（ASCII，最多 31 字符）') as HTMLInputElement[];
  fireEvent.change(inputs[0] as HTMLInputElement, { target: { value: 'Renamed' } });
  expect((screen.getAllByPlaceholderText('名称（ASCII，最多 31 字符）')[0] as HTMLInputElement).value).toBe('Renamed');
  const clearBtn = screen.getByText('清空').closest('button') as HTMLButtonElement;
  expect(clearBtn.disabled).toBe(false);
  fireEvent.click(clearBtn);
  expect(screen.getByText('尚未选择配方')).toBeTruthy();
  expect((screen.getByText('清空').closest('button') as HTMLButtonElement).disabled).toBe(true);
  // choose_np3 返回空列表：入口静默返回
  bridge.choose_np3 = vi.fn(async () => []);
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('尚未选择配方')).toBeTruthy();
});

test('文件满 16 个后不再追加，内置配方按钮禁用', async () => {
  const bridge = seedNp3();
  bridge.choose_np3 = vi.fn(async () => Array.from({ length: 17 }, (_v, i) => `C:/a/F${i + 1}.np3`));
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') {
      const n = baseName(String(callArgs?.[0] ?? ''));
      return { ok: true, name: n, stem: n.replace(/\.[^.]+$/, ''), version: '0310', base_name: 'Tester' };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('已选 16/16')).toBeTruthy());
  expect(screen.queryByText('F17.np3')).toBeNull();
  expect((screen.getByText('经典胶片').closest('button') as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button', { name: '写入 16 个预设' }) as HTMLButtonElement).disabled).toBe(false);
});

test('写入失败：错误逐条累积到失败面板，起始槽位不动', async () => {
  const bridge = seedNp3();
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') return { ok: true, name: baseName(String(callArgs?.[0] ?? '')) };
    if (method === 'convert_cloud_np3') return { ok: false, error: `boom ${String(callArgs?.[2])}` };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('✗ 未写入')).toBeTruthy());
  expect(screen.getByText('B01: boom 1')).toBeTruthy();
  expect(screen.getByText('B02: boom 2')).toBeTruthy();
  // 全部失败：起始槽位不动，仍指向 B01–B02
  expect(screen.getByText(/B01–B02\.YF4/)).toBeTruthy();
});

test('写入成功但部分失败：成功面板内嵌错误行，目标行按成功数折叠', async () => {
  const bridge = seedNp3();
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') return { ok: true, name: baseName(String(callArgs?.[0] ?? '')) };
    if (method === 'convert_cloud_np3') {
      const slot = Number(callArgs?.[2]);
      return slot === 1 ? { ok: true, title: 'Alpha 标题' } : { ok: false, error: 'boom 2' };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  expect(screen.getByText('B01 · Alpha 标题')).toBeTruthy();
  expect(screen.getByText('B02: boom 2')).toBeTruthy();
  // 目标行仍折叠显示 B01–B02（两个文件都还在列表里）
  expect(screen.getByText(/B01–B02\.YF4/)).toBeTruthy();
});

test('写入中途 access：中断循环并显示授权提示，重试带 requestAccess', async () => {
  const bridge = seedNp3();
  const calls: Array<[string, unknown[] | undefined, boolean | undefined]> = [];
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, callArgs, requestAccess]);
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') return { ok: true, name: baseName(String(callArgs?.[0] ?? '')) };
    if (method === 'convert_cloud_np3') return { ok: false, status: 'access', key: 'card_access' };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('✗ 未写入')).toBeTruthy());
  // access 后提前中断：第二项不再转换
  expect(calls.filter(c => c[0] === 'convert_cloud_np3').length).toBe(1);
  expect(screen.getByText('B01: 请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy();
  fireEvent.click(screen.getByText('允许访问…'));
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_np3_slots' && c[2] === true)).toBe(true));
  await waitFor(() => expect(screen.queryByText('允许访问…')).toBeNull());
  expect(calls.filter(c => c[0] === 'convert_cloud_np3').length).toBe(1);
});

test('槽位删除：成功刷新网格并自动回槽，失败与 access 各自呈现', async () => {
  const slots: Np3SlotInfo[] = [{ slot: 1, exists: true, title: 'Cur01' }, { slot: 2, exists: true }];
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  let delCount = 0;
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: slots };
    if (method === 'delete_cloud_np3_slot') {
      delCount++;
      if (delCount === 1) return { ok: true, np3_slots: [{ slot: 2, exists: true }] };
      if (delCount === 2) return { ok: false, status: 'access', key: 'card_access' };
      return { ok: false, error: 'locked' };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  expect(screen.getAllByText('×').length).toBe(2);
  // 删除槽位 1：网格刷新，自动起始槽位回到 B01
  fireEvent.click(screen.getAllByText('×')[0] as HTMLButtonElement);
  await waitFor(() => expect(screen.getAllByText('×').length).toBe(1));
  expect(calls.some(c => c[0] === 'delete_cloud_np3_slot' && c[1] === 'E:\\' && c[2] === 1)).toBe(true);
  expect(screen.getByText(/B01\.YF4/)).toBeTruthy();
  // 第二次删除：access → 只显示授权提示，不进失败面板
  fireEvent.click(screen.getAllByText('×')[0] as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('允许访问…')).toBeTruthy());
  expect(screen.queryByText('✗ 未写入')).toBeNull();
  // 重查成功后回到 2 个占用槽，再删除：普通失败 → 失败面板
  fireEvent.click(screen.getByText('允许访问…'));
  await waitFor(() => expect(screen.getAllByText('×').length).toBe(2));
  fireEvent.click(screen.getAllByText('×')[0] as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('✗ 未写入')).toBeTruthy());
  expect(screen.getByText('locked')).toBeTruthy();
});

test('批量写入中显示进度与停止，停止后不续写；busy 时槽位点选与删除被拦', async () => {
  const bridge = seedNp3();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>(res => { release = res; });
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [{ slot: 2, exists: true }] };
    if (method === 'inspect_np3_file') return { ok: true, name: baseName(String(callArgs?.[0] ?? '')) };
    if (method === 'convert_cloud_np3' && Number(callArgs?.[2]) === 1) return first;
    if (method === 'convert_cloud_np3') return { ok: true, title: 'A1' };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  // 槽位 2 已占用 → 自动起始槽位跳到首个空闲槽 B01（未选文件时显示单槽行）
  await waitFor(() => expect(screen.getByText('→ E:\\Z30\\NP3\\B01.YF4')).toBeTruthy());
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement);
  // 第一项转换中：进度行与停止按钮可见，写入按钮进入转换态
  expect(screen.getByText('1/2 Alpha.np3')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  expect((screen.getByRole('button', { name: '转换中…' }) as HTMLButtonElement).disabled).toBe(true);
  // busy 时点选槽位被拦下
  fireEvent.click(screen.getAllByRole('listitem')[4] as HTMLElement);
  expect(screen.getByText(/B01–B02\.YF4/)).toBeTruthy();
  // busy 时删除槽位也被拦下
  fireEvent.click(screen.getAllByText('×')[0] as HTMLButtonElement);
  await act(async () => { await Promise.resolve(); });
  expect(calls.some(c => c[0] === 'delete_cloud_np3_slot')).toBe(false);
  // 停止：第一项完成即中断，进度行消失，停止按钮回到隐藏
  fireEvent.click(screen.getByText('停止'));
  await act(async () => {
    release({ ok: true, title: 'A1' });
    await first;
    await Promise.resolve();
  });
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_cloud_np3').length).toBe(1);
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(true);
  expect(screen.queryByText('1/2 Alpha.np3')).toBeNull();
  expect(screen.getByText('B01 · A1')).toBeTruthy();
  // 成功后自动回槽：槽位 2 仍占用 → 起始槽位回到 B01
  expect(screen.getByText(/B01–B02\.YF4/)).toBeTruthy();
  fireEvent.click(screen.getByText('打开文件夹'));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
});

test('槽位占用时目标行给出将覆盖提示', async () => {
  const slots: Np3SlotInfo[] = [{ slot: 1, exists: true, title: 'Cur01' }, { slot: 2, exists: true }];
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_np3_slots' ? { ok: true, np3_slots: slots } : null);
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  // 槽位 1、2 已占用 → 自动起始槽位 B03，无覆盖提示
  expect(screen.getByText('→ E:\\Z30\\NP3\\B03.YF4')).toBeTruthy();
  expect(screen.queryByText(/将覆盖已有/)).toBeNull();
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) =>
    method === 'inspect_np3_slots' ? { ok: true, np3_slots: slots }
      : method === 'inspect_np3_file' ? { ok: true, name: baseName(String(callArgs?.[0] ?? '')) }
      : null);
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  // 单文件范围折叠为 B03
  expect(screen.getByText('→ E:\\Z30\\NP3\\B03.YF4')).toBeTruthy();
  // 起始槽位点回已占用的 B01 → 覆盖提示
  fireEvent.click(screen.getByText('Cur01'));
  expect(screen.getByText('→ E:\\Z30\\NP3\\B01.YF4 · 将覆盖已有：B01')).toBeTruthy();
});

test('目标切换：自定义文件夹输入与浏览都会触发槽位检查', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  let accessChecks = 0;
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots' && requestAccess) accessChecks++;
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const inspected = (): number => calls.filter(c => c[0] === 'inspect_np3_slots').length;
  expect(inspected()).toBe(1);
  // 下拉切到自定义：目录清空后不检查，输入框出现
  fireEvent.change(screen.getByTestId('np3-drive-select'), { target: { value: '' } });
  const input = screen.getByTestId('np3-folder-input') as HTMLInputElement;
  expect(input.value).toBe('');
  expect(inspected()).toBe(1);
  // 输入本地目录 → 检查该目录
  fireEvent.change(input, { target: { value: 'C:/NP3Out' } });
  await waitFor(() => expect(inspected()).toBe(2));
  expect(screen.getByText('→ C:/NP3Out/Z30/NP3/B01.YF4')).toBeTruthy();
  // 浏览…取消：choose_folder 返回 null 不改动目录
  fireEvent.click(screen.getByText('浏览…'));
  await act(async () => { await Promise.resolve(); });
  expect(input.value).toBe('C:/NP3Out');
  // 浏览…重新选择卡目录并复查
  bridge.choose_folder = vi.fn(async () => 'E:\\');
  fireEvent.click(screen.getByText('浏览…'));
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_np3_slots' && c[1] === 'E:\\')).toBe(true));
  // 下拉直接选卡：走 requestAccess 重查
  fireEvent.change(screen.getByTestId('np3-drive-select'), { target: { value: 'E:\\' } });
  await waitFor(() => expect(accessChecks).toBeGreaterThan(0));
});

test('多选写入：回复 np3_slots 刷新占用，自动起始槽位跳过刚写过的槽（旧 runNp3 1658/1676）', async () => {
  const bridge = seedNp3();
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') return { ok: true, name: baseName(String(callArgs?.[0] ?? '')) };
    if (method === 'convert_cloud_np3') {
      const slot = Number(callArgs?.[2]);
      return slot === 1
        ? { ok: true, title: 'A1', np3_slots: [{ slot: 1, exists: true }, { slot: 2, exists: true }] }
        : { ok: true, title: 'A2', np3_slots: [{ slot: 1, exists: true }, { slot: 2, exists: true }, { slot: 3, exists: true }] };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个预设' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 2 个云创色彩预设')).toBeTruthy());
  // 最后一次 ok 回复携带 B01–B03 占用：自动起始槽位应落到 B04，网格出现 3 个占用槽
  expect(screen.getByText(/B04–B05\.YF4/)).toBeTruthy();
  expect(screen.getAllByText('×').length).toBe(3);
});

test('换卡补跑槽位检查：文件夹或驱动器集变化都会重查（旧 pollDrives 982-994 / selectTarget 923-935）', async () => {
  const bridge = seedNp3();
  const folders: string[] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') {
      const folder = String(callArgs?.[0] ?? '');
      folders.push(folder);
      return folder === 'F:\\'
        ? { ok: true, np3_slots: [{ slot: 2, exists: true, title: 'New02' }] }
        : { ok: true, np3_slots: [{ slot: 1, exists: true, title: 'Cur01' }] };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  // 换卡：驱动器集与 np3 文件夹同时变化（pollDrives 拔卡重置 + 新卡自动选中）
  await act(async () => {
    targetStore.setState(s => ({
      ...s,
      drives: [{ ...DRIVE, path: 'F:\\', name: 'F: (NIKON Z 30)' }],
      folders: { ...s.folders, np3: 'F:\\' },
      drivesEpoch: s.drivesEpoch + 1,
    }));
  });
  await waitFor(() => expect(screen.getByText('New02')).toBeTruthy());
  expect(folders).toContain('F:\\');
  // 仅驱动器集变化（同名卷换卡）也重查
  await act(async () => {
    targetStore.setState(s => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await waitFor(() => expect(folders.filter(f => f === 'F:\\').length).toBeGreaterThanOrEqual(2));
});

test('写入忙旗标同步进共享 store（轮询 untouched 门控数据源）', async () => {
  const bridge = seedNp3();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>(res => { release = res; });
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return { ok: true, np3_slots: [] };
    if (method === 'inspect_np3_file') return { ok: true, name: baseName(String(callArgs?.[0] ?? '')) };
    if (method === 'convert_cloud_np3' && Number(callArgs?.[2]) === 1) return first;
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(screen.getByText('Alpha.np3')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '写入云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(targetStore.getState().np3Busy).toBe(true));
  await act(async () => { release({ ok: true, title: 'A1' }); });
  await waitFor(() => expect(targetStore.getState().np3Busy).toBe(false));
});
