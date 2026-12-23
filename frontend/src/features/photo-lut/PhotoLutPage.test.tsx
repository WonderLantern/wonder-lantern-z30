// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页行为测试（Task 9）：选中计数与目标行、溢出禁用、覆盖提示、
   access 授权提示。 */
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

test('cube 模式：选文件校验回填标题，写入走 convert_lut 并可改卷名', async () => {
  const bridge = seedLut();
  const calls: unknown[][] = [];
  bridge.choose_cube = vi.fn(async () => 'C:/luts/MyCube.cube');
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_card') return replyWith({ ok: true, lut_slots: [] });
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
  // 切回内置：cube 分支卸载、结果面板清空、预设网格回来
  fireEvent.click(screen.getByText('内置'));
  expect(screen.getByText('点选预设（可多选）')).toBeTruthy();
  expect(screen.queryByPlaceholderText('名称（可选，英文）')).toBeNull();
  expect(screen.queryByText('已写入 1 个 LUT')).toBeNull();
});

test('cube 模式：.NP3 按方法集给两种文案，损坏文件显示 lut_bad，字段缺失回退', async () => {
  const bridge = seedLut();
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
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
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [] })
      : method === 'inspect_cube' ? { ok: false, error: 'cube parse boom' }
      : null);
  fireEvent.click(screen.getByText('选择文件…'));
  await waitFor(() => expect(screen.getByText('无法读取：cube parse boom')).toBeTruthy());
  expect((screen.getByPlaceholderText('名称（可选，英文）') as HTMLInputElement).value).toBe('');
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  // ok 回复缺 size/stem：信息行取 0，标题留空
  bridge.choose_cube = vi.fn(async () => 'C:/x/Bare.cube');
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [] })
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
    if (method === 'inspect_card') return replyWith({ ok: true, lut_slots: [] });
    if (method === 'convert_builtin_lut') {
      return Number(callArgs?.[2]) === 1
        ? { ok: true, title: 'P1 改名', lut_slots: [{ slot: 1, exists: true, title: 'P1 改名' }] }
        : { ok: false, error: 'boom' };
    }
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  // 全选前 16 个 → 清空，再手动点选两个（含点选已选项的取消路径）
  fireEvent.click(screen.getByText('全选前 16 个'));
  expect(screen.getByText('已选 16/16 · 从 LUT01 起依次写入')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 16 个 LUT' }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByText('清空'));
  expect(screen.getByText('点选预设（可多选）')).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByText('预设1'));
  fireEvent.click(screen.getByText('预设2'));
  fireEvent.click(screen.getByText('预设3'));
  fireEvent.click(screen.getByText('预设3'));
  expect(screen.getByText('已选 2/16 · 从 LUT01 起依次写入')).toBeTruthy();
  // 目标行折叠两个槽位
  expect(screen.getByText(/LUT01–02\.YF4/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个 LUT')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'convert_builtin_lut')).toEqual([
    ['convert_builtin_lut', 'p1', 'E:\\', 1, 'preset1', true, false],
    ['convert_builtin_lut', 'p2', 'E:\\', 2, 'preset2', true, false],
  ]);
  expect(screen.getByText('LUT02: boom')).toBeTruthy();
  expect(screen.getByText('LUT01 · P1 改名')).toBeTruthy();
  // 回复槽位 1 已占用 → 自动回槽到 LUT02（仍选 2 项，范围折叠 LUT02–03）
  expect(screen.getByText(/LUT02–03\.YF4/)).toBeTruthy();
  fireEvent.click(screen.getByText('打开文件夹'));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
});

test('写入中途 access：中断循环并显示授权提示，重试带 requestAccess', async () => {
  const bridge = seedLut();
  const calls: Array<[string, unknown[] | undefined, boolean | undefined]> = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, callArgs, requestAccess]);
    if (method === 'inspect_card') return replyWith({ ok: true, lut_slots: [] });
    if (method === 'convert_builtin_lut') return { ok: false, status: 'access', key: 'card_access' };
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('预设1'));
  fireEvent.click(screen.getByText('预设2'));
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
    if (method === 'inspect_card') return replyWith({ ok: true, lut_slots: [] });
    if (method === 'convert_builtin_lut' && Number(callArgs?.[2]) === 1) return first;
    if (method === 'convert_builtin_lut') return { ok: true, title: '' };
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('预设1'));
  fireEvent.click(screen.getByText('预设2'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个 LUT' }) as HTMLButtonElement);
  // 第一项转换中：进度行与停止按钮可见，写入按钮进入转换态并禁用
  expect(screen.getByText('1/2 预设1')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  expect((screen.getByRole('button', { name: '转换中…' }) as HTMLButtonElement).disabled).toBe(true);
  // busy 时点选预设与槽位都被拦下
  fireEvent.click(screen.getByText('预设3'));
  fireEvent.click(screen.getAllByRole('listitem')[3]);
  expect(screen.getByText('已选 2/16 · 从 LUT01 起依次写入')).toBeTruthy();
  expect(screen.getByText(/LUT01–02\.YF4/)).toBeTruthy();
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
  // 槽位 1、2 已占用且无标题 → 网格以 YF4 显示，自动落到 LUT03
  await waitFor(() => expect(screen.getAllByRole('listitem', { name: 'YF4' }).length).toBe(2));
  expect(screen.getByText(/LUT03\.YF4/)).toBeTruthy();
  // 高精度复选框（info.lut_precise 时渲染）
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  fireEvent.click(screen.getByRole('checkbox'));
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
  // 下拉切到自定义：目录清空后输入框出现
  fireEvent.change(screen.getByTestId('lut-drive-select'), { target: { value: '' } });
  const input = screen.getByTestId('lut-folder-input') as HTMLInputElement;
  expect(input.value).toBe('');
  fireEvent.change(input, { target: { value: 'C:/LocalOut' } });
  await waitFor(() => expect(calls.some(c => c[0] === 'inspect_card' && c[1] === 'C:/LocalOut')).toBe(true));
  expect(screen.getByText('→ C:/LocalOut/Z30/LUT/LUT01.YF4')).toBeTruthy();
  fireEvent.click(screen.getByText('预设1'));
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
  await waitFor(() => expect(screen.getAllByRole('listitem', { name: 'YF4' }).length).toBe(2));
  expect(screen.getByText(/LUT03\.YF4/)).toBeTruthy();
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
  bridge.call = vi.fn(async () => replyWith({ ok: true, lut_slots: [] }));
  setBridgeForTesting(bridge);
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('未检测到存储卡。请插入存储卡，或先生成到本地文件夹。')).toBeTruthy();
  expect((screen.getByTestId('lut-folder-input') as HTMLInputElement).value).toBe('C:/DefOut');
  expect(screen.queryByRole('checkbox')).toBeNull();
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
  await waitFor(() => expect(screen.getByRole('listitem', { name: 'Cur01' })).toBeTruthy());
  // 换卡：驱动器集与 lut 文件夹同时变化（pollDrives 拔卡重置 + 新卡自动选中）
  await act(async () => {
    targetStore.setState(s => ({
      ...s,
      drives: [{ ...DRIVE, path: 'F:\\', name: 'F: (NIKON Z 30)' }],
      folders: { ...s.folders, lut: 'F:\\' },
      drivesEpoch: s.drivesEpoch + 1,
    }));
  });
  await waitFor(() => expect(screen.getByRole('listitem', { name: 'New02' })).toBeTruthy());
  expect(folders).toContain('F:\\');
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
    if (method === 'inspect_card') return replyWith({ ok: true, lut_slots: [] });
    if (method === 'convert_builtin_lut' && Number(callArgs?.[2]) === 1) return first;
    return null;
  });
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('预设1'));
  fireEvent.click(screen.getByRole('button', { name: '写入 LUT' }) as HTMLButtonElement);
  await waitFor(() => expect(targetStore.getState().lutBusy).toBe(true));
  await act(async () => { release({ ok: true, title: 'A1' }); });
  await waitFor(() => expect(targetStore.getState().lutBusy).toBe(false));
});

test('槽位区块置顶带已用统计，预设区块带计数头', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [{ slot: 1, exists: true }, { slot: 2, exists: true }] }) : null);
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await waitFor(() => expect(screen.getAllByRole('listitem', { name: 'YF4' }).length).toBe(2));
  expect(screen.getByText('槽位')).toBeTruthy();
  expect(screen.getByText('2 / 16 已用')).toBeTruthy();
  expect(screen.getByText('17 个 · 点击选入槽位')).toBeTruthy();
  // 样张骨架：槽位块排在预设块之前
  const text = container.textContent ?? '';
  expect(text.indexOf('槽位')).toBeGreaterThanOrEqual(0);
  expect(text.indexOf('槽位')).toBeLessThan(text.indexOf('预设'));
});

test('写入条统计：选中后显示待写入数与来源拆分，未选时隐藏', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [] }) : null);
  render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.queryByText(/个槽位待写入/)).toBeNull();
  fireEvent.click(screen.getByText('预设1'));
  fireEvent.click(screen.getByText('预设2'));
  expect(screen.getByText('2 个槽位待写入 · 2 内置 + 0 .cube')).toBeTruthy();
});

test('LUT 页容器：两栏 lut-cols + 写入条独立于左栏', async () => {
  const bridge = seedLut();
  bridge.call = vi.fn(async (method: string) =>
    method === 'inspect_card' ? replyWith({ ok: true, lut_slots: [] }) : null);
  const { container } = render(<PhotoLutPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const pageEl = container.querySelector('.lut-page');
  expect(pageEl).toBeTruthy();
  const cols = pageEl?.querySelector(':scope > .lut-cols');
  expect(cols?.querySelector(':scope > .panel')).toBeTruthy();
  expect(pageEl?.querySelector(':scope > .build-bar')).toBeTruthy();
  // 写入条不再嵌在左栏 panel 里
  expect(cols?.querySelector('.panel .build-bar')).toBeNull();
});
