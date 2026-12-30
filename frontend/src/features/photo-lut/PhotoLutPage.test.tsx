// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页行为测试（按原型重构，目检五轮改队列绑定模型）：缩略图网格与搜索、
   全局第一空闲槽分配 / 取消补位 / 整理 / 拖拽挤占、右键仅预览、放大弹窗、降级占位。 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinLut, BootInfo, CardInfo, FeatureInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { pickSelectOption } from '../../test-select';
import { appStore, initialAppState, setConfirmDelete, type AppState } from '../../state/appStore';
import { applyInitial, initialTargetState, setActivePage, targetStore } from '../../state/targetStore';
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
const GRID_B64 = (): string => btoa(String.fromCharCode(...new Array<number>(2 * 2 * 2 * 3).fill(255)));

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

/** LUT 页场景：版本就绪、lut 标签激活、单卡自动选中（folders.lut = 卡根目录）。
    默认方法集不含 preview_lut —— tile 走降级占位；需要真缩略图的测试自行加。 */
function seedLut(): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: LUT_INFO,
    builtinLuts: LUTS,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'convert_builtin_lut', 'convert_lut', 'delete_lut_slot'] },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'lut' }));
  setLang('zh');
  setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut', 'delete_lut_slot']);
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

/** tile 名称 span（.lut-tn）：预览卡图上角标（cmp-tag.l）会复制同一文案，必须收窄选择器。 */
function tileName(s: string): HTMLElement {
  return screen.getByText(s, { selector: '.lut-tn' });
}

/** 槽位架格子：可访问名 = 「LUT 编号 · 状态」（如 LUT02 · 新写入：preset1——带的是
    写进相机的名字），按编号取。 */
function slotBtn(n: number): HTMLElement {
  return screen.getByRole('button', { name: new RegExp(`^LUT${String(n).padStart(2, '0')}\\b`) });
}

async function renderLut(bridge: BuilderBridge, mock?: (method: string, callArgs?: unknown[]) => unknown): Promise<void> {
  if (mock) bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => mock(method, callArgs));
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
}

const okCard = (lut_slots: unknown[] = []): unknown => replyWith({ ok: true, status: 'present', lut_slots });

test('选中预设显示已选计数与写入槽位，写入按钮可用', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  expect(slotBtn(1).getAttribute('aria-disabled')).toBeNull();
  expect(screen.getByText('已选 1 / 16 → 写入 LUT01')).toBeTruthy();
  expect(screen.getByText('E:\\Z30\\LUT')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(false);
});

test('卡上 16 槽全占时点击预设不再加入（没有空闲槽位）', async () => {
  const bridge = seedLut();
  const full = Array.from({ length: 16 }, (_v, i) => ({ slot: i + 1, exists: true, title: `T${i + 1}` }));
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard(full) : null));
  await waitFor(() => expect(screen.getByText('已有 16 个')).toBeTruthy());
  fireEvent.click(tileName('预设1'));
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
});

test('卡上槽位已占用时，新选预设自动落到下一空闲槽', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard([{ slot: 1, exists: true, title: 'old' }]) : null));
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.click(tileName('预设1'));
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · 新写入：preset1');
  expect(screen.getByText('已选 1 / 16 → 写入 LUT02')).toBeTruthy();
});

test('access 回复时显示授权提示且写入禁用', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? replyWith({ ok: false, status: 'access' }) : null));
  await waitFor(() => expect(screen.getByText('允许访问…')).toBeTruthy());
  fireEvent.click(tileName('预设1'));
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

test('cube 模式：选文件校验回填标题，写入走 convert_lut 并可改卷名', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  bridge.choose_cube = vi.fn(async () => 'C:/luts/MyCube.cube');
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return okCard();
    if (method === 'inspect_cube') return { ok: true, name: 'MyCube.cube', size: 33, stem: 'MyCube' };
    if (method === 'convert_lut') return { ok: true, title: 'My Title' };
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('.cube 文件'));
  // 未选文件时无可写条目，写入禁用
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  // 取消选择：目录不变、无信息行
  bridge.choose_cube = vi.fn(async () => null);
  fireEvent.click(screen.getByText('选择文件…'));
  await act(async () => { await Promise.resolve(); });
  expect(screen.queryByText(/· \d+³/)).toBeNull();
  // 正常选择：校验回填标题
  bridge.choose_cube = vi.fn(async () => 'C:/luts/MyCube.cube');
  fireEvent.click(screen.getByText('选择文件…'));
  await waitFor(() => expect(screen.getByText('MyCube.cube · 33³')).toBeTruthy());
  const title = screen.getByPlaceholderText('名称（可选，英文）') as HTMLInputElement;
  expect(title.value).toBe('MyCube');
  // 槽位架上的 cube 格惰性：标题/可访问名是写入说明，不是取消·拖拽教学；点击无操作，
  // 对辅助技术宣布为禁用（普通新写入格不宣布）
  expect(slotBtn(1).title).toBe('将写入 cube 文件');
  expect(slotBtn(1).getAttribute('aria-disabled')).toBe('true');
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 将写入 cube 文件：MyCube');
  fireEvent.click(slotBtn(1));
  expect(screen.getByText('MyCube.cube · 33³')).toBeTruthy();
  // 改卷名后写入：4 参之外的 precise 取勾选态（默认关）
  fireEvent.change(title, { target: { value: 'Renamed' } });
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_lut')).toEqual([
    ['convert_lut', 'C:/luts/MyCube.cube', 'E:\\', 1, 'Renamed', true, false],
  ]);
  // 回复 title 优先于条目名；next steps 与明细收进悬浮卡（悬停「怎么用 ›」触发），DOM 常驻；行内有打开文件夹
  expect(screen.getByText('LUT01 · My Title')).toBeTruthy();
  expect(screen.getByText('相机：扩展菜单 › 图像效果 › 照片 LUT，选择槽位。')).toBeTruthy();
  fireEvent.click(screen.getByText('打开文件夹'));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
  // 切回内置：cube 分支卸载、结果面板清空、缩略图网格回来
  fireEvent.click(screen.getByText('内置 17'));
  expect(document.querySelectorAll('.lut-tile').length).toBe(17);
  expect(screen.queryByPlaceholderText('名称（可选，英文）')).toBeNull();
  expect(screen.queryByText('已写入 1 个 LUT')).toBeNull();
});

test('cube 模式：.NP3 按方法集给两种文案，损坏文件显示 lut_bad，字段缺失回退', async () => {
  const bridge = seedLut();
  await renderLut(bridge);
  fireEvent.click(screen.getByText('.cube 文件'));
  // 未安装云创色彩方法集时的旧文案（旧代码会误收 .NP3 的回归点）
  bridge.choose_cube = vi.fn(async () => 'C:/x/A.NP3');
  fireEvent.click(screen.getByText('选择文件…'));
  await waitFor(() =>
    expect(screen.getByText('这里只支持 .cube。.NP3 要用带「云创色彩」页签的代码版本导入')).toBeTruthy());
  // 装上云创色彩后的新文案
  act(() => { setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut', 'convert_cloud_np3']); });
  fireEvent.click(screen.getByText('选择文件…'));
  await waitFor(() => expect(screen.getByText('这里只支持 .cube。.NP3 请到「云创色彩」页签导入')).toBeTruthy());
  expect(screen.queryByText(/· 33³|· \d+³/)).toBeNull();
  // 损坏 cube：无 key 的失败回复走 error 字段
  bridge.choose_cube = vi.fn(async () => 'C:/x/Broken.cube');
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? okCard()
      : method === 'inspect_cube' ? { ok: false, error: 'cube parse boom' }
      : null);
  fireEvent.click(screen.getByText('选择文件…'));
  await waitFor(() => expect(screen.getByText('无法读取：cube parse boom')).toBeTruthy());
  expect((screen.getByPlaceholderText('名称（可选，英文）') as HTMLInputElement).value).toBe('');
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  // ok 回复缺 size/stem：信息行取 0，标题留空
  bridge.choose_cube = vi.fn(async () => 'C:/x/Bare.cube');
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? okCard()
      : method === 'inspect_cube' ? { ok: true, name: 'Bare.cube' }
      : null);
  fireEvent.click(screen.getByText('选择文件…'));
  await waitFor(() => expect(screen.getByText('Bare.cube · 0³')).toBeTruthy());
  expect((screen.getByPlaceholderText('名称（可选，英文）') as HTMLInputElement).value).toBe('');
});

test('多选写入：成功与失败累积，完成后队列清空回教学空态', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return okCard();
    if (method === 'convert_builtin_lut') {
      return Number(callArgs?.[2]) === 1
        ? { ok: true, title: 'P1 改名', lut_slots: [{ slot: 1, exists: true, title: 'P1 改名' }] }
        : { ok: false, error: 'boom' };
    }
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  // 点选 16 个 → 再清空 → 手动点选两个（含点选已选项的取消路径）
  for (let i = 1; i <= 16; i++) fireEvent.click(tileName(`预设${i}`));
  expect(screen.getByText('已选 16 / 16 → 写入 LUT01–16')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 16 个 LUT' }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByText('清空'));
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  fireEvent.click(tileName('预设3'));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut')).toEqual([
    ['convert_builtin_lut', 'p1', 'E:\\', 1, 'preset1', true, false],
    ['convert_builtin_lut', 'p2', 'E:\\', 2, 'preset2', true, false],
  ]);
  expect(screen.getByText('LUT02: boom')).toBeTruthy();
  expect(screen.getByText('LUT01 · P1 改名')).toBeTruthy();
  // 写入完成 = 队列使命结束：清空回教学空态，写入按钮禁用
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByText('打开文件夹'));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
});

test('写入中途 access：中断循环并显示授权提示，重试带 requestAccess', async () => {
  const bridge = seedLut();
  const calls: Array<[string, unknown[] | undefined, boolean | undefined]> = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, callArgs, requestAccess]);
    if (method === 'inspect_card') return okCard();
    if (method === 'convert_builtin_lut') return { ok: false, status: 'access', key: 'card_access' };
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('未写入')).toBeTruthy());
  expect(screen.getByText('未写入').closest('.wl-status')?.className).toContain('bad');
  expect(screen.queryByText('怎么用 ›')).toBeNull();
  // access 后提前中断：第二项不再转换
  expect(calls.filter(c => c[0] === 'convert_builtin_lut').length).toBe(1);
  expect(screen.getByText('LUT01: 请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy();
  fireEvent.click(screen.getByText('允许访问…'));
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_card' && c[2] === true)).toBe(true));
  // 重查成功后授权提示消失，且不续写
  await waitFor(() => expect(screen.queryByText('允许访问…')).toBeNull());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut').length).toBe(1);
});

test('部分失败：写入行带「n 个失败」章，错误行常驻，怎么用悬浮在位', async () => {
  const bridge = seedLut();
  let n = 0;
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> => {
    if (method === 'inspect_card') return { ok: true, status: 'present', lut_slots: [] };
    if (method === 'convert_builtin_lut') { n += 1; return n === 1 ? { ok: true, title: '' } : { ok: false, error: 'boom' }; }
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  // 一枚章：n 个失败（非停止态无「已停止」章）
  expect(screen.getByText('1 个失败').closest('.wl-status')?.className).toContain('ok');
  expect(screen.queryByText(/已停止/)).toBeNull();
  // 错误行常驻在状态行外（不藏悬浮卡）；怎么用触发文本与打开按钮在位
  expect(screen.getByText('LUT02: boom')).toBeTruthy();
  expect(screen.getByText('怎么用 ›')).toBeTruthy();
  expect(screen.getByText('打开文件夹')).toBeTruthy();
});

test('停止 + 当前项失败（written=0）：仍渲染「已停止」章（Spec 已知取舍），无怎么用无按钮', async () => {
  const bridge = seedLut();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>(res => { release = res; });
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> => {
    if (method === 'inspect_card') return { ok: true, status: 'present', lut_slots: [] };
    if (method === 'convert_builtin_lut') return first;
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('写入中 1/2 · 预设1')).toBeTruthy());
  fireEvent.click(screen.getByText('停止'));
  await act(async () => {
    release({ ok: false, error: 'boom' });
    await first;
    await Promise.resolve();
  });
  await waitFor(() => expect(screen.getByText('已停止 · 2 个未写入')).toBeTruthy());
  expect(screen.getByText('已停止 · 2 个未写入').closest('.wl-status')?.className).toContain('bad');
  expect(screen.queryByText('怎么用 ›')).toBeNull();
  expect(screen.queryByText('打开文件夹')).toBeNull();
  expect(screen.getByText('LUT01: boom')).toBeTruthy();
});

test('批量写入中显示进度与停止，停止后不续写；busy 时点选被拦', async () => {
  const bridge = seedLut();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>(res => { release = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_card') return okCard();
    if (method === 'convert_builtin_lut' && Number(callArgs?.[2]) === 1) return first;
    if (method === 'convert_builtin_lut') return { ok: true, title: '' };
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  // 第一项写入中：进度行与停止按钮可见，写入按钮进入写入态并禁用
  expect(screen.getByText('写入中 1/2 · 预设1')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  expect((screen.getByRole('button', { name: '写入中…' }) as HTMLButtonElement).disabled).toBe(true);
  // busy 时点选预设被拦下
  fireEvent.click(tileName('预设3'));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  // 停止：第一项完成即中断，进度行消失，停止按钮回到隐藏
  fireEvent.click(screen.getByText('停止'));
  // 停止受理即时反馈：按钮立即变「停止中…」并禁用，状态行整行变红（stopping）
  expect((screen.getByRole('button', { name: '停止中…' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/正在停止，等待当前写入完成/).closest('.wl-status')?.className).toContain('stopping');
  await act(async () => {
    release({ ok: true, title: '' });
    await first;
    await Promise.resolve();
  });
  // 停止专属结果：行文案 + 浅红章「已停止 · 1 个未写入」+ 怎么用悬浮在位
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(screen.getByText('已停止 · 1 个未写入').closest('.wl-status')?.className).toContain('stopped');
  expect(screen.getByText('怎么用 ›')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(true);
  expect(screen.queryByText(/写入中 1\/2/)).toBeNull();
});

test('写入中收到带 lut_slots 的成功回复不误清队列：停止按钮与已选计数保持到写入结束', async () => {
  const bridge = seedLut();
  let release!: (r: ApiReply) => void;
  const second = new Promise<ApiReply>(res => { release = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_card') return okCard();
    if (method === 'convert_builtin_lut' && Number(callArgs?.[2]) === 1) {
      // 生产形状：convert 成功回复带最新卡上占用（后端两处 convert 都回 lut_slots）
      return { ok: true, title: 'preset1', lut_slots: [{ slot: 1, exists: true, title: 'preset1' }] };
    }
    if (method === 'convert_builtin_lut') return second;
    return null;
  });
  await renderLut(bridge);
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  // 第一项成功（回复带 lut_slots）→ 第二项写入中：渲染期清空被 busy 门挡住，
  // 队列、已选计数与停止按钮保持；否则第一项一成功就把停止按钮抹掉，
  // 用户无法再取消 2..N（终审 fix 波 re-review Important）
  await waitFor(() => expect(screen.getByText('写入中 2/2 · 预设2')).toBeTruthy());
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  await act(async () => {
    release({ ok: true, title: '' });
    await second;
    await Promise.resolve();
  });
  // 写入完成照常收尾：结果面板 + 队列清空回教学空态
  await waitFor(() => expect(screen.getByText('已写入 2 个 LUT')).toBeTruthy());
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy();
});

test('高精度勾选进入写入参数，本地文件夹目标走本地 next steps', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  let accessChecks = 0;
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card' && requestAccess) accessChecks++;
    if (method === 'inspect_card') {
      const folder = String(callArgs?.[0] ?? '');
      return replyWith(folder === 'C:/LocalOut'
        ? { ok: true, lut_slots: [] }
        : { ok: true, lut_slots: [{ slot: 1, exists: true }, { slot: 2, exists: true }] });
    }
    if (method === 'convert_builtin_lut') return { ok: true };
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  // 槽位 1、2 已占用：卡上徽章出现
  await waitFor(() => expect(screen.getByText('已有 2 个')).toBeTruthy());
  // 高级设置展开后勾选高精度（info.lut_precise 时渲染；槽位架另有自动补位勾选）
  fireEvent.click(screen.getByText('高级设置'));
  const precise = screen.getByRole('checkbox', { name: /高精度/ }) as HTMLInputElement;
  expect(precise.checked).toBe(false);
  fireEvent.click(precise);
  expect(precise.checked).toBe(true);
  // 下拉切到自定义：目录清空后浏览按钮出现
  pickSelectOption(screen.getByTestId('lut-drive-select'), 'lut-drive-opt-custom');
  expect(screen.queryByTestId('lut-folder-input')).toBeNull();
  expect(screen.getByRole('button', { name: '选择文件夹…' })).toBeTruthy();
  bridge.choose_folder = vi.fn(async () => 'C:/LocalOut');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_card' && c[1] === 'C:/LocalOut')).toBe(true));
  expect(screen.getByText('C:/LocalOut/Z30/LUT')).toBeTruthy();
  fireEvent.click(tileName('预设1'));
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  // 本地目录检查后是空卡 → 新选预设落到 LUT01
  expect(calls.filter(c => c[0] === 'convert_builtin_lut')).toEqual([
    ['convert_builtin_lut', 'p1', 'C:/LocalOut', 1, 'preset1', true, true],
  ]);
  // 本地目标 next steps 与卡片目标不同（悬浮卡 DOM 常驻，直接断言）
  expect(screen.getByText('把 Z30/LUT 文件夹复制到存储卡根目录。')).toBeTruthy();
  // 浏览对话框取消：choose_folder 返回 null 不改动目录
  bridge.choose_folder = vi.fn(async () => null);
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('C:/LocalOut/Z30/LUT')).toBeTruthy();
  // 浏览对话框重新选择卡目录并复查槽位：占用槽位重新出现
  bridge.choose_folder = vi.fn(async () => 'E:\\');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_card' && c[1] === 'E:\\')).toBe(true));
  // 下拉直接选卡：走 requestAccess 重查（前面浏览已把目标同步成 E:\，同值重选不触发 onChange，先切自定义再选卡）
  pickSelectOption(screen.getByTestId('lut-drive-select'), 'lut-drive-opt-custom');
  pickSelectOption(screen.getByTestId('lut-drive-select'), 'lut-drive-opt-E:\\');
  await waitFor(() => expect(accessChecks).toBeGreaterThan(0));
});

test('无存储卡时显示提示并回落默认本地目录；无 lut_precise 不渲染选项', async () => {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: { presets: ['full'], full: [], titles: { zh: {}, en: {} }, mods: [] },
    builtinLuts: LUTS,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['inspect_card', 'convert_builtin_lut'] },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'lut' }));
  setLang('zh');
  setMethods(['inspect_card', 'list_drives', 'convert_builtin_lut']);
  applyInitial({ drives: [], outputs: { patch: '', loader: '', lut: 'C:/DefOut', sound: '', np3: '' }, source: '' });
  const bridge = baseBridge();
  bridge.call = vi.fn(async () => okCard());
  setBridgeForTesting(bridge);
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('未检测到存储卡。请插入存储卡，或先生成到本地文件夹。')).toBeTruthy();
  expect(screen.queryByTestId('lut-folder-input')).toBeNull();
  expect(screen.getByRole('button', { name: '选择文件夹…' })).toBeTruthy();
  expect(screen.getByText('C:/DefOut/Z30/LUT')).toBeTruthy();
  // 唯一的勾选项 = 槽位架的自动补位（precise 无时不渲染高级设置）
  expect(screen.getByRole('checkbox')).toBeTruthy();
  expect(screen.queryByText('高级设置')).toBeNull();
});

test('换目标目录后队列回空、脚注回教学文案', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  // 切到自定义目录并用浏览对话框选本地路径：目标身份变化 → 队列清空（写入对象换了，
  // 旧队列绑定的槽位不再可信，runLut 恒覆盖目标槽位）
  pickSelectOption(screen.getByTestId('lut-drive-select'), 'lut-drive-opt-custom');
  bridge.choose_folder = vi.fn(async () => 'C:/LocalOut');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy());
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
});

test('拔插卡：epoch bump 触发重查，卡上占用变化 → 队列作废清空', async () => {
  const bridge = seedLut();
  let cardState: unknown[] = [];
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard(cardState) : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  // 同路径拔插卡：目录与盘符都没变，但卡已换 → epoch bump 走重查，新卡占用
  // 不同 → 旧队列绑定的槽位不再可信，作废清空（epoch 本身不清，避免启动期
  // 首次 poll 的收敛 bump 误伤刚勾选的队列）
  cardState = [{ slot: 1, exists: true, title: 'other' }];
  await act(async () => {
    targetStore.setState(s => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：other'));
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
});

test('access 重查保留已知槽位占用与队列：授权重试不把卡读成空卡', async () => {
  const bridge = seedLut();
  let n = 0;
  await renderLut(bridge, m => {
    if (m !== 'inspect_card') return null;
    n++;
    return n === 1 ? okCard([{ slot: 1, exists: true, title: 'other' }]) : replyWith({ ok: false, status: 'access' });
  });
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：other'));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  // 卡上槽 1 已占 → 队列绑定到 LUT02–03
  expect(screen.getByText('已选 2 / 16 → 写入 LUT02–03')).toBeTruthy();
  // epoch bump 重查返回 access（macOS 授权重试链路）：access 回复不带卡上内容，
  // 保留上次已知占用——不当「空卡」读，否则签名塌缩误清队列（re-review Minor 2）
  await act(async () => {
    targetStore.setState(s => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('已选 2 / 16 → 写入 LUT02–03')).toBeTruthy();
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：other');
});

test('拔插卡重查后卡上内容相同 → 队列保留（只有真正的内容变化才清）', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  // epoch bump 重查但内容没变（同一张卡的自然重查）→ 不清
  await act(async () => {
    targetStore.setState(s => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
});

test('切页回来补查不清空队列（目标身份 out@epoch 未变）', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  // 切到构建页再回来：lut 文件夹与 drivesEpoch 都没变，补查不清队列
  await act(async () => { setActivePage('build'); });
  await act(async () => { setActivePage('lut'); });
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
});

test('拖回自己的槽位：队列不变、自动补位勾选保持', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  // 自拖自放：视觉无变化，也不该误关自动补位
  fireEvent.drop(slotBtn(2), { dataTransfer: { getData: () => '2' } });
  expect(screen.getByText('已选 3 / 16 → 写入 LUT01–03')).toBeTruthy();
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
});

test('拖拽后源槽位不残留 dragging（dragend 必达壳复位）：腾出的槽位再进新滤镜不泛白', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  // 真实浏览器序列 drop → dragend（两层化后源格壳永不重挂，dragend 必达壳复位
  // dragging——旧单层世界「dragend 可能丢失」是源格重挂的伪命题，已随两层化反转；
  // 旧漏检复现：新滤镜进腾出的槽位整格 0.55 透明泛白，像被禁用）
  fireEvent.dragStart(slotBtn(3), { dataTransfer: { setData: () => undefined, effectAllowed: 'move' } });
  expect(slotBtn(3).className).toContain('dragging');
  fireEvent.drop(slotBtn(5), { dataTransfer: { getData: () => '3' } });
  expect(slotBtn(5).getAttribute('aria-label')).toBe('LUT05 · 新写入：preset3');
  fireEvent.dragEnd(slotBtn(3).closest('[data-slot]') as HTMLElement);
  // 新滤镜落进腾出的 3 号槽：不得继承源格残留的 dragging
  fireEvent.click(tileName('预设4'));
  expect(slotBtn(3).getAttribute('aria-label')).toBe('LUT03 · 新写入：preset4');
  expect(slotBtn(3).className).not.toContain('dragging');
});

test('换卡补跑 LUT 槽位检查：文件夹或驱动器集变化都会重查（旧 pollDrives 982-994）', async () => {
  const bridge = seedLut();
  const folders: string[] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_card') {
      const folder = String(callArgs?.[0] ?? '');
      folders.push(folder);
      return folder === 'F:\\'
        ? replyWith({ ok: true, lut_slots: [{ slot: 2, exists: true, title: 'New02' }] })
        : replyWith({ ok: true, lut_slots: [{ slot: 1, exists: true, title: 'Cur01' }] });
    }
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：Cur01'));
  // 换卡：驱动器集与 lut 文件夹同时变化（pollDrives 拔卡重置 + 新卡自动选中）
  await act(async () => {
    targetStore.setState(s => ({
      ...s,
      drives: [{ ...DRIVE, path: 'F:\\', name: 'F: (NIKON Z 30)' }],
      folders: { ...s.folders, lut: 'F:\\' },
      drivesEpoch: s.drivesEpoch + 1,
    }));
  });
  await waitFor(() => expect(folders).toContain('F:\\'));
  // 仅驱动器集变化（同名卷换卡）也重查
  await act(async () => {
    targetStore.setState(s => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await waitFor(() => expect(folders.filter(f => f === 'F:\\').length).toBeGreaterThanOrEqual(2));
});

test('写入忙旗标同步进共享 store（轮询 untouched 门控数据源）', async () => {
  const bridge = seedLut();
  let release!: (r: unknown) => void;
  const first = new Promise<unknown>(res => { release = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_card') return okCard();
    if (method === 'convert_builtin_lut' && Number(callArgs?.[2]) === 1) return first;
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(targetStore.getState().lutBusy).toBe(true));
  await act(async () => { release({ ok: true, title: 'A1' }); });
  await waitFor(() => expect(targetStore.getState().lutBusy).toBe(false));
});

test('写入卡置顶行含路径与槽位统计，2×8 槽位架在卡内', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async () => okCard([{ slot: 1, exists: true, title: 'Old01' }, { slot: 2, exists: true }]));
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('已有 2 个')).toBeTruthy());
  expect(screen.getByText('写入后卡上的 16 个槽位 · 黄色 = 本次写入')).toBeTruthy();
  const pageEl = container.querySelector('.lut-page');
  const target = pageEl?.querySelector(':scope > .lut-target');
  // 槽位架在写入卡内、写入卡在两栏之后
  expect(target?.querySelector('.ss-cap')).toBeTruthy();
  expect(target?.querySelector('.ss-rack > [data-slot] > .ss-cell')).toBeTruthy();
  expect(target?.querySelectorAll('.ss-cell')).toHaveLength(16);
  // 卡上已有：标题有值带在可访问名里，无标题只有状态
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：Old01');
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · 卡上已有');
  expect(slotBtn(3).getAttribute('aria-label')).toBe('LUT03 · 空槽位');
});

test('脚注：教学文案空态在左，选中后移到清空按钮旁的右侧', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  // 空态：教学文案占左侧第一个 span（无类名），右侧没有 .faint（用户裁定：文案随队列换边）
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览').className).toBe('');
  expect(document.querySelector('.lut-foot .faint')).toBeNull();
  fireEvent.click(tileName('预设1'));
  // 选中后：左 span 已选计数，教学文案移到右侧 .faint（紧挨清空按钮）
  expect(screen.getByText('已选 1 / 16 → 写入 LUT01')).toBeTruthy();
  expect(document.querySelector('.lut-foot .faint')?.textContent).toBe('点击滤镜选入槽位 · 右键点击预览');
  fireEvent.click(tileName('预设2'));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  expect(screen.getAllByText('点击滤镜选入槽位 · 右键点击预览').length).toBe(1);
});

test('取消勾选自动补位后，点击黄格取消滤镜留空位；整理按钮压实', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  // 自动补位默认勾上
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
  // 关闭自动补位：点槽位架上的预设2 黄格 = 取消，LUT02 留空
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(slotBtn(2));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01、LUT03')).toBeTruthy();
  // 整理：压实到最前的连续空闲槽
  fireEvent.click(screen.getByRole('button', { name: '整理' }));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
});

test('自动补位开着时，点击黄格取消滤镜立即压实补位', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  // 点槽位架上的预设2 黄格 = 取消，后面的滤镜补上来
  fireEvent.click(slotBtn(2));
  expect(screen.getByText('已选 2 / 16 → 写入 LUT01–02')).toBeTruthy();
  expect(tileName('预设3').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('02');
});

test('拖拽黄格插入挤占顺延，并自动取消自动补位勾选', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  // 拖 LUT01 上的滤镜到 LUT03：预设1 占 03，预设3 顺延到 04，01 留洞
  fireEvent.drop(slotBtn(3), { dataTransfer: { getData: () => '1' } });
  expect(screen.getByText('已选 3 / 16 → 写入 LUT02–04')).toBeTruthy();
  // 角标跟着绑定走
  expect(tileName('预设1').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('03');
  expect(tileName('预设3').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('04');
  // 拖拽产生空位 → 自动补位勾选被取消
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
});

test('选中后：缩略图角标与槽位架都显示绑定的槽位号与名称；再点 tile 取消并压实', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard([{ slot: 1, exists: true, title: 'old' }]) : null));
  await waitFor(() => expect(screen.getByText('已有 1 个')).toBeTruthy());
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  // 角标 = 绑定的槽位号（自动跳过卡上占用）
  expect(tileName('预设1').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('02');
  expect(tileName('预设2').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('03');
  // 槽位架上对应格子标本次写入并带名称
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · 新写入：preset1');
  expect(slotBtn(3).getAttribute('aria-label')).toBe('LUT03 · 新写入：preset2');
  // 再点已选中的 tile = 取消 + 自动补位压实：预设2 顶到 LUT02
  fireEvent.click(tileName('预设1'));
  expect(tileName('预设2').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('02');
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · 新写入：preset2');
});

/* ---------- 列表「已写入」徽标 ---------- */

test('已写入徽标：卡上 title 匹配的预设亮槽位号角标 + 已写入 tag + 绿边框，且不可入队', async () => {
  const bridge = seedLut();
  // mock 类型收窄为 ApiReply（本文件既有约定：okCard 的 unknown 指派是基线债务，新用例不再新增）
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> =>
    method === 'inspect_card'
      ? { ok: true, status: 'present', lut_slots: [{ slot: 2, exists: true, title: 'preset1' }] }
      : { ok: true, lut_slots: [] },
  );
  render(<PhotoLutPage bridge={bridge} />);
  const btn = (await screen.findByText('预设1')).closest('button') as HTMLElement;
  await waitFor(() => expect(btn.querySelector('.lut-wtag')).not.toBeNull());
  expect(btn.querySelector('.lut-badge')?.textContent).toBe('02');
  expect(btn.querySelector('.lut-badge')?.getAttribute('title')).toBe('已写入 LUT02');
  expect(btn.querySelector('.lut-wtag')?.textContent).toBe('已写入');
  fireEvent.click(btn); // 已写入：不入队
  const tile = screen.getByText('预设1').closest('button') as HTMLElement;
  expect(tile.className).not.toContain('on');
  expect(tile.className).toContain('written');
  // 对照：未写入的预设2 照常入队（slot2 被占 → 首个空闲槽 = 1）
  fireEvent.click(screen.getByText('预设2'));
  await waitFor(() =>
    expect(screen.getByText('预设2').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('01'),
  );
});

test('搜索框在选 LUT 卡的头行（不在缩略图滚动区内），切到 cube 模式消失', async () => {
  const bridge = seedLut();
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const search = screen.getByTestId('lut-search');
  const pickCard = container.querySelector('.lut-cols > .panel') as HTMLElement;
  expect(pickCard.querySelector(':scope > .lut-ch [data-testid="lut-search"]')).toBe(search);
  expect(pickCard.querySelector('.lut-scroll [data-testid="lut-search"]')).toBeNull();
  // 头行同时有标题与切换按钮
  const head = pickCard.querySelector(':scope > .lut-ch') as HTMLElement;
  expect(head.querySelector('b')?.textContent).toBe('选 LUT');
  expect(head.querySelector('[role="tablist"]')).toBeTruthy();
  fireEvent.click(screen.getByText('.cube 文件'));
  expect(screen.queryByTestId('lut-search')).toBeNull();
});

test('进度与写入结果显示在写入卡内（两栏之外）', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_card' ? okCard() : { ok: true, title: '' }));
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(container.querySelector('.lut-target .wl-status.ok')).toBeTruthy());
  expect(container.querySelector('.lut-cols .wl-status')).toBeNull();
});

test('LUT 页容器：两栏 lut-cols（选卡 + 预览卡）+ 写入卡独立于两栏', async () => {
  const bridge = seedLut();
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const pageEl = container.querySelector('.lut-page');
  expect(pageEl).toBeTruthy();
  const cols = pageEl?.querySelector(':scope > .lut-cols');
  expect(cols?.querySelector(':scope > .panel')).toBeTruthy();
  expect(cols?.querySelector(':scope > .panel.pv')).toBeTruthy();
  expect(pageEl?.querySelector(':scope > .lut-target')).toBeTruthy();
  // 写入卡与写入条旧结构都退场
  expect(container.querySelector('.build-bar')).toBeNull();
  expect(cols?.querySelector('.panel .lut-target')).toBeNull();
});

test('无 preview_lut 方法时 tile 无 canvas（降级占位）', () => {
  // seedLut 默认方法集不含 preview_lut，此处不等待异步
  const bridge = seedLut();
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  const tiles = container.querySelectorAll('.lut-tile');
  expect(tiles.length).toBe(17);
  expect(container.querySelectorAll('.lut-tile canvas')).toHaveLength(0);
});

test('preview_lut 可用时每个内置预设恰取一次网格', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return okCard();
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64() };
    return null;
  });
  act(() => { setMethods(['inspect_card', 'list_drives', 'convert_builtin_lut', 'convert_lut', 'preview_lut']); });
  render(<PhotoLutPage bridge={bridge} />);
  await waitFor(() =>
    expect(calls.filter(c => c[0] === 'preview_lut')).toHaveLength(17));
  // 每个 tile 都拿到网格 → canvas 渲染
  await waitFor(() => expect(document.querySelectorAll('.lut-tile canvas')).toHaveLength(17));
});

test('搜索过滤网格', async () => {
  const bridge = seedLut();
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.change(screen.getByTestId('lut-search'), { target: { value: '预设17' } });
  expect(container.querySelectorAll('.lut-tile')).toHaveLength(1);
  fireEvent.change(screen.getByTestId('lut-search'), { target: { value: 'zzz' } });
  expect(container.querySelectorAll('.lut-tile')).toHaveLength(0);
  expect(screen.getByText('没有匹配的预设')).toBeTruthy();
});

test('放大弹窗打开与关闭', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  expect(document.querySelector('.modal-content')).toBeNull();
  fireEvent.click(tileName('预设1'));
  fireEvent.click(screen.getByText('放大'));
  expect(document.querySelector('.modal-content')).toBeTruthy();
  expect(screen.getByText('预览：预设1')).toBeTruthy();
  fireEvent.click(screen.getByText('完成'));
  await act(async () => { await Promise.resolve(); });
  expect(document.querySelector('.modal-content')).toBeNull();
});

test('右键 tile = 仅预览：切焦点不动队列；悬浮不再切焦点', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : m === 'preview_lut' ? { ok: true, size: 2, grid_b64: GRID_B64() } : null));
  act(() => { setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut', 'preview_lut']); });
  // 悬浮不切（误触根源移除）：无焦点，空态与图上角标都不在
  fireEvent.mouseEnter(tileName('预设1').closest('button') as Element);
  expect(document.querySelector('.panel.pv .cmp-tag.l')).toBeNull();
  expect(screen.getByText('选择后显示效果')).toBeTruthy();
  // 右键仅预览：焦点切到预设1（图上角标），队列不变
  fireEvent.contextMenu(tileName('预设1').closest('button') as Element);
  await waitFor(() => expect(document.querySelector('.panel.pv .cmp-tag.l')?.textContent).toBe('预设1'));
  expect(screen.getByText('点击滤镜选入槽位 · 右键点击预览')).toBeTruthy();
});

test('互斥说明：槽位架 cap 行显示「照片 LUT 和云创色彩在相机里只能开一个。」', async () => {
  const bridge = seedLut();
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const note = container.querySelector('.ss-cap > .ss-note');
  expect(note?.textContent).toBe('照片 LUT 和云创色彩在相机里只能开一个。');
});

/* ---------- 相机名（预设第二行 + 槽位架） ---------- */

test('预设名称行下显示写进相机的名字；预览卡角标仍是界面语言的名字', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : m === 'preview_lut' ? { ok: true, size: 2, grid_b64: GRID_B64() } : null));
  act(() => { setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut', 'preview_lut']); });
  // 名称行 = 界面语言的名字，第二行 = 相机里显示的名字
  expect(tileName('预设1').closest('button')?.querySelector('.lut-tn')?.textContent).toBe('预设1');
  expect(tileName('预设1').closest('button')?.querySelector('.lut-ts')?.textContent).toBe('preset1');
  expect(tileName('预设17').closest('button')?.querySelector('.lut-ts')?.textContent).toBe('preset17');
  fireEvent.click(tileName('预设1'));
  // 图上角标跟随界面语言，不换成相机名
  await waitFor(() => expect(document.querySelector('.panel.pv .cmp-tag.l')?.textContent).toBe('预设1'));
  // 槽位架黄格显示相机名：与写入后「卡上已有」格读到的是同一个名字
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 新写入：preset1');
  expect(slotBtn(1).querySelector('.ss-name')?.textContent).toBe('preset1');
});

test('英文界面：名字与相机名相同的预设不出第二行，不同的照给；相机名缺失也不出', async () => {
  seedLut();
  appStore.setState(s => ({
    ...s,
    builtinLuts: [
      { id: 'same', zh: '电影质感', en: 'Film Look', title: 'Film Look', size: 33 },
      { id: 'diff', zh: '夜景', en: 'Night Cinema', title: 'Night', size: 33 },
      { id: 'bare', zh: '人像', en: 'Portrait', title: '', size: 33 },
    ],
  }));
  setLang('en');
  const bridge = baseBridge();
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_card' ? okCard() : null));
  setBridgeForTesting(bridge);
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const tiles = Array.from(container.querySelectorAll('.lut-tile'));
  const subOf = (i: number): string | null => tiles[i]?.querySelector('.lut-ts')?.textContent ?? null;
  expect(tiles.map(el => el.querySelector('.lut-tn')?.textContent)).toEqual(['Film Look', 'Night Cinema', 'Portrait']);
  // 与名称行相同的预设不出第二行（没有 .lut-ts 元素）：那一行只放新信息
  expect(subOf(0)).toBeNull();
  expect(subOf(1)).toBe('Night');
  // 相机名缺失时退回界面语言的名字——与名称行相同，同样不出第二行
  expect(subOf(2)).toBeNull();
  fireEvent.click(tiles[1] as HTMLElement);
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · new: Night');
  fireEvent.click(tiles[0] as HTMLElement);
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · new: Film Look');
  fireEvent.click(tiles[2] as HTMLElement);
  expect(slotBtn(3).getAttribute('aria-label')).toBe('LUT03 · new: Portrait');
});

test('写入完成后格子从「新写入」变「卡上已有」，名字不变；写进卡的仍是预设自带的相机名', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return okCard();
    if (method === 'convert_builtin_lut') {
      // 回复标题与卡上槽位标题 = 写入参数里的相机名（实参第 4 项）
      const slot = Number(callArgs?.[2]);
      const title = String(callArgs?.[3]);
      return { ok: true, title, lut_slots: [{ slot, exists: true, title }] };
    }
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 新写入：preset1');
  expect(slotBtn(1).querySelector('.ss-name')?.textContent).toBe('preset1');
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut')).toEqual([
    ['convert_builtin_lut', 'p1', 'E:\\', 1, 'preset1', true, false],
  ]);
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：preset1');
  expect(slotBtn(1).querySelector('.ss-name')?.textContent).toBe('preset1');
});

/* ---------- 卡上槽位删除 ---------- */

const cardWithOld = [{ slot: 1, exists: true, title: 'old' }];

test('卡上已有格的 ×：默认先弹确认，确认后删除并刷新槽位架，队列不动，显示「已删除」', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  // mock 返回值按 bridge 真实签名收窄为 ApiReply（本文件既有 okCard 返回 unknown 的
  // 指派已是 tsc 基线债务，新用例不再新增）——形状与 okCard(cardWithOld) 一致
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]): Promise<ApiReply> => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return { ok: true, status: 'present', lut_slots: cardWithOld };
    if (method === 'delete_lut_slot') return { ok: true, lut_slots: [] };
    return null;
  });
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.click(tileName('预设1'));
  fireEvent.click(within(slotBtn(1)).getByRole('button', { name: '删除 LUT01「old」' }));
  expect(screen.getByText('删除照片 LUT？')).toBeTruthy();
  expect(screen.getByText('将从存储卡删除LUT01「old」。')).toBeTruthy();
  expect(calls.some(c => c[0] === 'delete_lut_slot')).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '取消' }));
  expect(screen.queryByText('删除照片 LUT？')).toBeNull();
  fireEvent.click(within(slotBtn(1)).getByRole('button', { name: '删除 LUT01「old」' }));
  fireEvent.click(screen.getByRole('button', { name: '删除' }));
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 空槽位'));
  expect(calls.filter(c => c[0] === 'delete_lut_slot')).toEqual([['delete_lut_slot', 'E:\\', 1]]);
  expect(screen.getByText('已选 1 / 16 → 写入 LUT02')).toBeTruthy();          // 队列不动
  expect(screen.getByText('已删除 LUT01「old」')).toBeTruthy();
});

test('后端没有 delete_lut_slot 时不渲染 ×', async () => {
  const bridge = seedLut();
  act(() => { setMethods(['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut']); });
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard(cardWithOld) : null));
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  expect(within(slotBtn(1)).queryByRole('button')).toBeNull();
});

/* ---------- 卡上槽位移动（拖动调整顺序） ---------- */

const onCard = [{ slot: 1, exists: true, title: 'old' }, { slot: 3, exists: true, title: 'Mono' }];
const swapped = [{ slot: 1, exists: true, title: 'Mono' }, { slot: 3, exists: true, title: 'old' }];
const MOVE_METHODS = ['inspect_card', 'list_drives', 'convert_lut', 'convert_builtin_lut', 'delete_lut_slot', 'move_lut_slot'];
const dt = { setData: () => undefined, effectAllowed: 'move' };

test('拖卡上已有格到另一个卡上已有格：槽位架立即互换、队列不动、调 move_lut_slot，回执「已互换」', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]): Promise<ApiReply> => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return { ok: true, status: 'present', lut_slots: onCard };
    if (method === 'move_lut_slot') return { ok: true, swapped: true, lut_slots: swapped };
    return null;
  });
  act(() => { setMethods(MOVE_METHODS); });
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.click(tileName('预设1'));
  expect(screen.getByText('已选 1 / 16 → 写入 LUT02')).toBeTruthy();
  fireEvent.dragStart(slotBtn(1), { dataTransfer: dt });
  fireEvent.drop(slotBtn(3), { dataTransfer: { getData: () => '1' } });
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：Mono');   // 松手当刻
  expect(calls.filter(c => c[0] === 'move_lut_slot')).toEqual([['move_lut_slot', 'E:\\', 1, 3]]);
  expect(screen.getByText('已选 1 / 16 → 写入 LUT02')).toBeTruthy();              // 队列没被清空
  await waitFor(() => expect(screen.getByText('已互换 LUT01「old」和 LUT03「Mono」')).toBeTruthy());
});

test('后端没有 move_lut_slot 时卡上已有格不可拖、悬浮提示维持原状', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> =>
    method === 'inspect_card' ? { ok: true, status: 'present', lut_slots: onCard } : null);
  act(() => { setMethods(MOVE_METHODS.filter(m => m !== 'move_lut_slot')); });
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  expect(slotBtn(1).closest('[data-slot="1"]')?.getAttribute('draggable')).toBe('false');
  expect(slotBtn(1).getAttribute('title')).toBe('LUT01 · 卡上已有：old');
});

test('移动失败：槽位架退回原样，状态行红字', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> =>
    method === 'inspect_card' ? { ok: true, status: 'present', lut_slots: onCard }
      : method === 'move_lut_slot' ? { ok: false, key: 'move_denied', detail: '' } : null);
  act(() => { setMethods(MOVE_METHODS); });
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.dragStart(slotBtn(1), { dataTransfer: dt });
  fireEvent.drop(slotBtn(3), { dataTransfer: { getData: () => '1' } });
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：Mono');
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  expect(screen.getByText('没有修改权限：存储卡可能开了写保护，或文件正被其他程序占用。').classList.contains('bad')).toBe(true);
});

test('移动在途：写入按钮禁用、× 不响应；回复后恢复', async () => {
  const bridge = seedLut();
  let resolve!: (r: ApiReply) => void;
  bridge.call = vi.fn((method: string): Promise<ApiReply> => {
    if (method === 'move_lut_slot') return new Promise<ApiReply>(done => { resolve = done; });
    return Promise.resolve(method === 'inspect_card' ? { ok: true, status: 'present', lut_slots: onCard } : null);
  });
  act(() => { setMethods(MOVE_METHODS); });
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.click(tileName('预设1'));
  const write = screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement;
  expect(write.disabled).toBe(false);
  fireEvent.dragStart(slotBtn(1), { dataTransfer: dt });
  fireEvent.drop(slotBtn(3), { dataTransfer: { getData: () => '1' } });
  expect(write.disabled).toBe(true);
  fireEvent.click(within(slotBtn(3)).getByRole('button', { name: '删除 LUT03「old」' }));   // 互换后 LUT03 是 old
  expect(screen.queryByText('删除照片 LUT？')).toBeNull();
  await act(async () => { resolve({ ok: true, swapped: true, lut_slots: swapped }); });
  expect(write.disabled).toBe(false);
});

test('删除在途时卡上已有格不可拖', async () => {
  const bridge = seedLut();
  let resolve!: (r: ApiReply) => void;
  bridge.call = vi.fn((method: string): Promise<ApiReply> => {
    if (method === 'delete_lut_slot') return new Promise<ApiReply>(done => { resolve = done; });
    return Promise.resolve(method === 'inspect_card' ? { ok: true, status: 'present', lut_slots: onCard } : null);
  });
  act(() => { setMethods(MOVE_METHODS); });
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  const slot3 = () => slotBtn(3).closest('[data-slot="3"]');
  expect(slot3()?.getAttribute('draggable')).toBe('true');
  fireEvent.click(within(slotBtn(1)).getByRole('button', { name: '删除 LUT01「old」' }));
  fireEvent.click(screen.getByRole('button', { name: '删除' }));
  expect(slot3()?.getAttribute('draggable')).toBe('false');
  await act(async () => { resolve({ ok: true, lut_slots: [{ slot: 3, exists: true, title: 'Mono' }] }); });
  expect(slot3()?.getAttribute('draggable')).toBe('true');
});

/** 卡上 LUT01 已有 old 的场景；onDelete = delete_lut_slot 的回复（类型按 bridge
    签名收窄为 ApiReply，同上不新增 tsc 基线债务）。 */
function seedWithOldCard(onDelete: ApiReply | null = null): BuilderBridge {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> =>
    method === 'inspect_card'
      ? { ok: true, status: 'present', lut_slots: cardWithOld }
      : method === 'delete_lut_slot' ? onDelete : null);
  return bridge;
}

test('确认关着：点 × 直接删除，不开弹窗', async () => {
  const bridge = seedWithOldCard({ ok: true, lut_slots: [] });
  act(() => { setConfirmDelete(false); });  // 在 seedLut 之后：它会重置 store
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.click(within(slotBtn(1)).getByRole('button', { name: '删除 LUT01「old」' }));
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 空槽位'));
  expect(screen.queryByText('删除照片 LUT？')).toBeNull();
  expect(screen.getByText('已删除 LUT01「old」')).toBeTruthy();
});

test('确认弹窗开着时换了目标：自动关闭，不发请求', async () => {
  const bridge = seedWithOldCard();
  await renderLut(bridge);
  await waitFor(() => expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：old'));
  fireEvent.click(within(slotBtn(1)).getByRole('button', { name: '删除 LUT01「old」' }));
  expect(screen.getByText('删除照片 LUT？')).toBeTruthy();
  pickSelectOption(screen.getByTestId('lut-drive-select'), 'lut-drive-opt-custom');
  await waitFor(() => expect(screen.queryByText('删除照片 LUT？')).toBeNull());
  expect(bridge.call).not.toHaveBeenCalledWith('delete_lut_slot', expect.anything());
});
