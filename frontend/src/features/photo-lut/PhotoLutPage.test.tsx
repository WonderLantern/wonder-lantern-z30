// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页行为测试（按原型重构）：缩略图网格与搜索、写入范围与覆盖提示、
   槽位条点选、放大弹窗、降级占位。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinLut, BootInfo, CardInfo, FeatureInfo, VersionsInfo } from '../../bridge/types';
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

/** tile 名称 span（.lut-tn）：预览卡焦点名 b 会复制同一文案，必须收窄选择器。 */
function tileName(s: string): HTMLElement {
  return screen.getByText(s, { selector: '.lut-tn' });
}

/** 槽位架格子：可访问名 = 「LUT 编号 · 状态」（如 LUT02 · 新写入：预设1），按编号取。 */
function slotBtn(n: number): HTMLElement {
  return screen.getByRole('button', { name: new RegExp(`^LUT${String(n).padStart(2, '0')}\\b`) });
}

async function renderLut(bridge: BuilderBridge, mock?: (method: string, callArgs?: unknown[]) => unknown): Promise<void> {
  if (mock) bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => mock(method, callArgs));
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
}

const okCard = (lut_slots: unknown[] = []): unknown => replyWith({ ok: true, status: 'present', lut_slots });

test('选中预设显示已选计数与将写入提示，写入按钮可用', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  fireEvent.click(tileName('预设1'));
  expect(screen.getByText('已选 1 / 16 → 写入 槽位 01')).toBeTruthy();
  expect(screen.getByText('E:\\Z30\\LUT')).toBeTruthy();
  expect(screen.getByText('将写入 LUT01')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(false);
});

test('溢出时写入按钮禁用并显示 lut_slot_range 文案', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  for (let i = 1; i <= 16; i++) fireEvent.click(tileName(`预设${i}`));
  // 起始槽位点回 2：16 个预设从 LUT02 起越过 LUT16
  fireEvent.click(slotBtn(2));
  expect(screen.getByText('超出 LUT16，请减少预设或选择更早的起始槽位')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 16 个 LUT' }) as HTMLButtonElement).disabled).toBe(true);
});

test('槽位已存在时显示将覆盖提示', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard([{ slot: 1, exists: true, title: 'old' }]) : null));
  // 槽位 1 已占用 → 自动起始槽位落到 LUT02
  await waitFor(() => expect(screen.getByText('将写入 LUT02')).toBeTruthy());
  fireEvent.click(tileName('预设1'));
  expect(screen.queryByText(/将覆盖已有/)).toBeNull();
  // 手动把起始槽位点回已占用的槽位 1
  fireEvent.click(slotBtn(1));
  expect(screen.getByText(/将覆盖已有：LUT01/)).toBeTruthy();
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
  fireEvent.click(screen.getByText('.cube / .NP3 文件'));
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
  // 改卷名后写入：4 参之外的 precise 取勾选态（默认关）
  fireEvent.change(title, { target: { value: 'Renamed' } });
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_lut')).toEqual([
    ['convert_lut', 'C:/luts/MyCube.cube', 'E:\\', 1, 'Renamed', true, false],
  ]);
  // 回复 title 优先于条目名；卡片目标 next steps；详情行与打开文件夹
  expect(screen.getByText('LUT01 · My Title')).toBeTruthy();
  expect(screen.getByText('相机：扩展菜单 › 照片 › 照片 LUT，选择槽位。')).toBeTruthy();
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
  fireEvent.click(screen.getByText('.cube / .NP3 文件'));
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

test('多选写入：成功与失败累积、回复槽位刷新并自动回槽', async () => {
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
  expect(screen.getByText('已选 16 / 16 → 写入 槽位 01–16')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 16 个 LUT' }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByText('清空'));
  expect(screen.getByText('已选 0 / 16')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  fireEvent.click(tileName('预设3'));
  fireEvent.click(tileName('预设3'));
  expect(screen.getByText('已选 2 / 16 → 写入 槽位 01–02')).toBeTruthy();
  // 将写入范围折叠两个槽位
  expect(screen.getByText('将写入 LUT01–02')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut')).toEqual([
    ['convert_builtin_lut', 'p1', 'E:\\', 1, 'preset1', true, false],
    ['convert_builtin_lut', 'p2', 'E:\\', 2, 'preset2', true, false],
  ]);
  expect(screen.getByText('LUT02: boom')).toBeTruthy();
  expect(screen.getByText('LUT01 · P1 改名')).toBeTruthy();
  // 回复槽位 1 已占用 → 自动回槽到 LUT02（仍选 2 项，范围折叠 LUT02–03）
  expect(screen.getByText('将写入 LUT02–03')).toBeTruthy();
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
  await waitFor(() => expect(screen.getByText('✗ 未写入')).toBeTruthy());
  // access 后提前中断：第二项不再转换
  expect(calls.filter(c => c[0] === 'convert_builtin_lut').length).toBe(1);
  expect(screen.getByText('LUT01: 请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy();
  fireEvent.click(screen.getByText('允许访问…'));
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_card' && c[2] === true)).toBe(true));
  // 重查成功后授权提示消失，且不续写
  await waitFor(() => expect(screen.queryByText('允许访问…')).toBeNull());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut').length).toBe(1);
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
  // 第一项转换中：进度行与停止按钮可见，写入按钮进入转换态并禁用
  expect(screen.getByText('1/2 预设1')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  expect((screen.getByRole('button', { name: '转换中…' }) as HTMLButtonElement).disabled).toBe(true);
  // busy 时点选预设与槽位都被拦下
  fireEvent.click(tileName('预设3'));
  fireEvent.click(slotBtn(4));
  expect(screen.getByText('已选 2 / 16 → 写入 槽位 01–02')).toBeTruthy();
  expect(screen.getByText('将写入 LUT01–02')).toBeTruthy();
  // 停止：第一项完成即中断，进度行消失，停止按钮回到隐藏
  fireEvent.click(screen.getByText('停止'));
  await act(async () => {
    release({ ok: true, title: '' });
    await first;
    await Promise.resolve();
  });
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(true);
  expect(screen.queryByText('1/2 预设1')).toBeNull();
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
  // 槽位 1、2 已占用 → 槽位条上两个徽章，自动落到 LUT03
  await waitFor(() => expect(screen.getByText('将写入 LUT03')).toBeTruthy());
  // 高级设置展开后勾选高精度（info.lut_precise 时渲染）
  fireEvent.click(screen.getByText('高级设置'));
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  fireEvent.click(screen.getByRole('checkbox'));
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
  // 下拉切到自定义：目录清空后输入框出现
  fireEvent.change(screen.getByTestId('lut-drive-select'), { target: { value: '' } });
  const input = screen.getByTestId('lut-folder-input') as HTMLInputElement;
  expect(input.value).toBe('');
  fireEvent.change(input, { target: { value: 'C:/LocalOut' } });
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_card' && c[1] === 'C:/LocalOut')).toBe(true));
  expect(screen.getByText('C:/LocalOut/Z30/LUT')).toBeTruthy();
  fireEvent.click(tileName('预设1'));
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut')).toEqual([
    ['convert_builtin_lut', 'p1', 'C:/LocalOut', 1, 'preset1', true, true],
  ]);
  // 本地目标 next steps 与卡片目标不同
  expect(screen.getByText('把 Z30/LUT 文件夹复制到存储卡根目录。')).toBeTruthy();
  // 浏览…取消：choose_folder 返回 null 不改动目录
  fireEvent.click(screen.getByText('浏览…'));
  await act(async () => { await Promise.resolve(); });
  expect((screen.getByTestId('lut-folder-input') as HTMLInputElement).value).toBe('C:/LocalOut');
  // 浏览…重新选择卡目录并复查槽位：占用槽位重新出现，自动槽跳到 LUT03
  bridge.choose_folder = vi.fn(async () => 'E:\\');
  fireEvent.click(screen.getByText('浏览…'));
  await waitFor(() => expect(screen.getByText('将写入 LUT03')).toBeTruthy());
  // 下拉直接选卡：走 requestAccess 重查
  fireEvent.change(screen.getByTestId('lut-drive-select'), { target: { value: 'E:\\' } });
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
  expect((screen.getByTestId('lut-folder-input') as HTMLInputElement).value).toBe('C:/DefOut');
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByText('高级设置')).toBeNull();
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
  expect(screen.getByText('写入后卡上的 16 个槽位 · 黄色 = 本次写入 · 点击槽位可改起始位置')).toBeTruthy();
  const pageEl = container.querySelector('.lut-page');
  const target = pageEl?.querySelector(':scope > .lut-target');
  // 槽位架在写入卡内、写入卡在两栏之后
  expect(target?.querySelector('.ss-cap')).toBeTruthy();
  expect(target?.querySelector('.ss-rack > .ss-cell')).toBeTruthy();
  expect(target?.querySelectorAll('.ss-cell')).toHaveLength(16);
  // 卡上已有：标题有值带在可访问名里，无标题只有状态
  expect(slotBtn(1).getAttribute('aria-label')).toBe('LUT01 · 卡上已有：Old01');
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · 卡上已有');
  expect(slotBtn(3).getAttribute('aria-label')).toBe('LUT03 · 空槽位');
});

test('写入行提示：未选显示已选 0，选中后显示已选与写入槽位范围', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  expect(screen.getByText('已选 0 / 16')).toBeTruthy();
  fireEvent.click(tileName('预设1'));
  expect(screen.getByText('已选 1 / 16 → 写入 槽位 01')).toBeTruthy();
  fireEvent.click(tileName('预设2'));
  expect(screen.getByText('已选 2 / 16 → 写入 槽位 01–02')).toBeTruthy();
});

test('选中后：缩略图角标与槽位架都显示该预设将写入的槽位号与名称', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard([{ slot: 1, exists: true, title: 'old' }]) : null));
  // 槽位 1 已占用 → 自动起始槽位 LUT02
  await waitFor(() => expect(screen.getByText('将写入 LUT02')).toBeTruthy());
  fireEvent.click(tileName('预设1'));
  fireEvent.click(tileName('预设2'));
  // 角标 = 将写入的槽位号（不是点选序号）
  expect(tileName('预设1').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('02');
  expect(tileName('预设2').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('03');
  // 槽位架上对应格子标本次写入并带名称
  expect(slotBtn(2).getAttribute('aria-label')).toBe('LUT02 · 新写入：预设1');
  expect(slotBtn(3).getAttribute('aria-label')).toBe('LUT03 · 新写入：预设2');
  // 起始槽位点到 6：角标与槽位架跟着变
  fireEvent.click(slotBtn(6));
  expect(tileName('预设1').closest('button')?.querySelector('.lut-badge')?.textContent).toBe('06');
  expect(slotBtn(7).getAttribute('aria-label')).toBe('LUT07 · 新写入：预设2');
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
  fireEvent.click(screen.getByText('.cube / .NP3 文件'));
  expect(screen.queryByTestId('lut-search')).toBeNull();
});

test('进度与写入结果显示在写入卡内（两栏之外）', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_card' ? okCard() : { ok: true, title: '' }));
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tileName('预设1'));
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(container.querySelector('.lut-target .result.ok')).toBeTruthy());
  expect(container.querySelector('.lut-cols .result')).toBeNull();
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

test('悬停 tile 切换预览焦点名称', async () => {
  const bridge = seedLut();
  await renderLut(bridge, m => (m === 'inspect_card' ? okCard() : null));
  const b = document.querySelector('.pv-pmeta b');
  expect(b?.textContent).toBe('');
  fireEvent.mouseEnter(screen.getByText('预设1').closest('button') as Element);
  expect(b?.textContent).toBe('预设1');
});
