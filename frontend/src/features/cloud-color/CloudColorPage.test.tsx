// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页行为测试（按原型重构，队列绑定模型）：选择配方 / 我的 .NP3 两页签、
   全局第一空闲槽分配 / 取消补位 / 整理 / 拖拽挤占、混合来源队列、卡上删除与
   迟到回复守卫、懒取预览；旧页语义保留——卷名逐字、access 待决、检查触发时机
   （版本就绪补跑 / 重进页面补跑）、换卡补查、目标切换、写入中途 access、忙旗标。 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinNp3, BootInfo, FeatureInfo, Np3SlotInfo, VersionStatus, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { pickSelectOption } from '../../test-select';
import { appStore, initialAppState } from '../../state/appStore';
import { applyInitial, initialTargetState, setActivePage, setCustomFolder, targetStore } from '../../state/targetStore';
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
  { ref: 'builtin:mono', zh: '黑白', en: 'Mono', title: 'Mono', author: 'Aki', tags_zh: '纪实', tags_en: 'documentary' },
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
      settings: { mirror: 'auto', custom_prefix: '', advanced: false, language: 'zh', theme: 'auto', confirm_delete: true },
      frozen: false,
      mirrors: [],
      selection: null,
    })),
    save_settings: vi.fn(async () => null),
    versions: vi.fn(async () => null),
    commits: vi.fn(async () => null),
    select_version: vi.fn(async () => null),
    cancel_download: vi.fn(async () => null),
    version_status: vi.fn(async (): Promise<VersionStatus> => ({ state: 'idle' })),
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

function seedNp3(methods: string[] = NP3_METHODS): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: NP3_INFO,
    builtinNp3: NP3_PRESETS,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods },
    vers: VER,
  }));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'np3' }));
  setLang('zh');
  setMethods(methods);
  applyInitial({ drives: [DRIVE], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, source: '' });
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  return bridge;
}

const GRID_B64 = (): string => btoa(String.fromCharCode(...new Array<number>(2 * 2 * 2 * 3).fill(255)));

const HINT = '点击配方选入槽位 · 右键点击预览';
const foot = (n: number, d: string): string => `已选 ${n} / 16 → 写入 ${d}`;
const tile = (name: string): HTMLElement => screen.getByText(name, { selector: '.np3-tn' });
const cell = (n: number): HTMLElement => screen.getByRole('button', { name: new RegExp(`^B${String(n).padStart(2, '0')} `) });
/** 卡上已有格的 × 删除按钮：可访问名 =「删除」+ 槽位指称（删除 B01 / 删除 B01「old」），按 DOM 顺序。 */
const delBtns = (): HTMLElement[] => screen.getAllByRole('button', { name: /^删除 B\d\d/ });
const go = (): HTMLButtonElement => screen.getByRole('button', { name: /^写入/ }) as HTMLButtonElement;
function okSlots(slots: unknown[] = []): ApiReply { return { ok: true, np3_slots: slots }; }
async function renderNp3(bridge: BuilderBridge, mock?: (method: string, callArgs?: unknown[]) => ApiReply): Promise<void> {
  if (mock) bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => mock(method, callArgs));
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
}
/** 确认弹窗里点「删除」并等回复落地。 */
async function confirmDelete(): Promise<void> {
  fireEvent.click(screen.getByRole('button', { name: '删除' }));
  await act(async () => { await Promise.resolve(); });
}

afterEach(() => {
  cleanup();
  setBridgeForTesting(null);
  setMethods([]);
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
});

/* ---------- 结构与头行 ---------- */

test('页面结构：两栏（选择配方卡 + 预览卡）+ 写入卡内 2×8 槽位架；旧结构与照片 LUT 页类名不泄漏', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async () => okSlots());
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const pageEl = container.querySelector('.np3-page');
  expect(pageEl).toBeTruthy();
  const cols = pageEl?.querySelector(':scope > .np3-cols');
  expect(cols?.querySelector(':scope > .panel.np3-pick')).toBeTruthy();
  expect(cols?.querySelector(':scope > .panel.np3-pv')).toBeTruthy();
  expect(pageEl?.querySelector(':scope > .np3-target')).toBeTruthy();
  expect(container.querySelectorAll('.np3-ss-rack > [data-slot] > .np3-ss-cell')).toHaveLength(16);
  expect(container.querySelector('.build-bar')).toBeNull();
  expect(container.querySelector('.slots-grid')).toBeNull();
  expect(screen.queryByText('高级设置')).toBeNull();
  const leaked = Array.from(container.querySelectorAll('[class]')).flatMap((el) => Array.from(el.classList))
    .filter((c) => c.startsWith('lut-') || c.startsWith('ss-') || c === 'pv');
  expect(leaked).toEqual([]);
});

test('选择配方头行：标题 + 两个页签 + 搜索框在头行；切到「我的 .NP3」搜索框消失、选文件入口出现', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async () => okSlots());
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const pick = container.querySelector('.np3-cols > .panel.np3-pick') as HTMLElement;
  const head = pick.querySelector(':scope > .np3-ch') as HTMLElement;
  expect(head.querySelector('b')?.textContent).toBe('选择配方');
  const tabs = head.querySelectorAll('[role="tab"]');
  expect(tabs.length).toBe(2);
  expect(tabs[0]?.textContent).toBe('内置 3');
  expect(tabs[1]?.textContent).toBe('我的 .NP3');
  expect((tabs[0] as HTMLElement).getAttribute('aria-selected')).toBe('true');
  expect(pick.querySelector(':scope > .np3-ch [data-testid="np3-search"]')).toBeTruthy();
  fireEvent.click(screen.getByText('我的 .NP3'));
  expect(screen.queryByTestId('np3-search')).toBeNull();
  expect(screen.getByText('选择 .NP3 文件…')).toBeTruthy();
  expect(screen.getByText('还没有 .NP3 文件')).toBeTruthy();
});

test('内置 tile 名称下带创作者行；搜索同时匹配名称、创作者与标签', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async () => okSlots());
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(tile('经典胶片').closest('button')?.querySelector('.np3-ts')?.textContent).toBe('创作者：Fabio Oliveira');
  const search = screen.getByTestId('np3-search');
  fireEvent.change(search, { target: { value: 'Fabio' } });
  expect(container.querySelectorAll('.np3-tile')).toHaveLength(1);
  fireEvent.change(search, { target: { value: '户外' } });
  expect(container.querySelectorAll('.np3-tile')).toHaveLength(1);
  expect(screen.getByText('活力胶片', { selector: '.np3-tn' })).toBeTruthy();
  fireEvent.change(search, { target: { value: 'zzz' } });
  expect(container.querySelectorAll('.np3-tile')).toHaveLength(0);
  expect(screen.getByText('没有匹配的配方')).toBeTruthy();
  fireEvent.change(search, { target: { value: '' } });
  expect(container.querySelectorAll('.np3-tile')).toHaveLength(3);
});

test('互斥说明：槽位架 cap 行显示「照片 LUT 和云创色彩在相机里只能开一个。」', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async () => okSlots());
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const cap = container.querySelector('.np3-ss-cap') as HTMLElement;
  expect(cap.querySelector(':scope > .np3-ss-note')?.textContent).toBe('照片 LUT 和云创色彩在相机里只能开一个。');
  expect(Array.from(cap.children).filter((c) => c.classList.contains('sp'))).toHaveLength(2);
});

/* ---------- 队列绑定 ---------- */

test('点选配方落到全局第一个空闲槽：脚注、槽位架、路径与写入按钮', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots() : null));
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(foot(1, 'B01'))).toBeTruthy();
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 新写入：Filmic');
  expect(screen.getByText('E:\\Z30\\NP3')).toBeTruthy();
  expect(go().disabled).toBe(false);
});

test('卡上已有槽位自动跳过：B01 已有 → 新选落 B02', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots([{ slot: 1, exists: true, title: 'old' }]) : null));
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：old'));
  fireEvent.click(tile('经典胶片'));
  expect(cell(2).getAttribute('aria-label')).toBe('B02 · 新写入：Filmic');
  expect(screen.getByText(foot(1, 'B02'))).toBeTruthy();
});

test('已写入徽标：np3 槽位 title 匹配的配方亮槽位号角标 + 已写入 tag + 绿边框，且不可入队', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, m => (m === 'inspect_np3_slots' ? okSlots([{ slot: 1, exists: true, title: 'Filmic' }]) : null));
  const btn = screen.getByText('经典胶片').closest('button') as HTMLElement;
  await waitFor(() => expect(btn.querySelector('.np3-wtag')).not.toBeNull());
  expect(btn.querySelector('.np3-badge')?.textContent).toBe('01');
  expect(btn.querySelector('.np3-badge')?.getAttribute('title')).toBe('已写入 B01');
  expect(btn.querySelector('.np3-wtag')?.textContent).toBe('已写入');
  fireEvent.click(btn); // 已写入：不入队
  const tile = screen.getByText('经典胶片').closest('button') as HTMLElement;
  expect(tile.querySelector('.np3-badge')?.textContent).toBe('01');
  expect(tile.className).not.toContain('on');
  expect(tile.className).toContain('written');
  // 对照：未写入配方照常入队
  fireEvent.click(screen.getByText('活力胶片'));
  await waitFor(() =>
    expect(screen.getByText('活力胶片').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('02'),
  );
});

test('卡上 16 槽全占时点击配方不入队', async () => {
  const bridge = seedNp3();
  const full = Array.from({ length: 16 }, (_v, i) => ({ slot: i + 1, exists: true, title: `T${i + 1}` }));
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots(full) : null));
  await waitFor(() => expect(screen.getByText('已有 16 个')).toBeTruthy());
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(HINT)).toBeTruthy();
  expect(go().disabled).toBe(true);
});

test('再点已选 tile = 取消并按自动补位压实；关掉自动补位留洞，整理压实', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots() : null));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(tile('黑白'));
  expect(screen.getByText(foot(3, 'B01–03'))).toBeTruthy();
  // 自动补位开着：再点经典胶片 = 取消，后面两项压实顶上
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  expect(tile('活力胶片').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('01');
  // 重来：关掉自动补位，取消经典胶片留洞，整理压实
  fireEvent.click(screen.getByText('清空'));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(tile('黑白'));
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(foot(2, 'B02–03'))).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '整理' }));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
});

test('点黄格取消：自动补位开着立即补位', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots() : null));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(tile('黑白'));
  fireEvent.click(cell(2));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  expect(tile('黑白').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('02');
});

test('拖拽 = 插入挤占顺延并取消自动补位；拖回自己无效；拖拽残留不泄漏到新成员', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots() : null));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(tile('黑白'));
  // 来源 1（经典胶片 B01）拖到 B03（黑白）：插入挤占——黑白顺延到 B04
  fireEvent.drop(cell(3), { dataTransfer: { getData: () => '1' } });
  expect(screen.getByText(foot(3, 'B02–04'))).toBeTruthy();
  expect(tile('经典胶片').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('03');
  expect(tile('黑白').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('04');
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  // 拖回自己的槽位：无效，队列与勾选框都不变
  fireEvent.drop(cell(2), { dataTransfer: { getData: () => '2' } });
  expect(screen.getByText(foot(3, 'B02–04'))).toBeTruthy();
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  // 拖拽残留不泄漏：清空重选，dragStart + drop + dragEnd（真实序列——两层化后源格
  // 壳永不重挂，dragend 必达壳复位 dragging，旧「不派发 dragEnd」模拟随之失效），
  // 腾出的第一空闲槽进新成员不泛白
  fireEvent.click(screen.getByText('清空'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.dragStart(cell(1), { dataTransfer: { setData: () => undefined, effectAllowed: 'move' } });
  expect(cell(1).className).toContain('dragging');
  fireEvent.drop(cell(5), { dataTransfer: { getData: () => '1' } });
  expect(tile('活力胶片').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('05');
  fireEvent.dragEnd(cell(1).closest('[data-slot]') as HTMLElement);
  fireEvent.click(tile('经典胶片'));
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 新写入：Filmic');
  expect(cell(1).className).not.toContain('dragging');
});
/* ---------- 检查时机与目标 ---------- */

test('access 回复：显示授权提示且写入禁用', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? { ok: false, status: 'access', key: 'card_access' } : null));
  await waitFor(() => expect(screen.getByText('请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy());
  expect(screen.getByText('允许访问…')).toBeTruthy();
  fireEvent.click(tile('经典胶片'));
  expect(go().disabled).toBe(true);
});

test('版本未就绪不检查，进入 ready 后补跑', async () => {
  const bridge = seedNp3();
  const calls: string[] = [];
  bridge.call = vi.fn(async (method: string) => { calls.push(method); return okSlots(); });
  await act(async () => {
    setMethods([]);
    appStore.setState((s) => ({ ...s, vstat: { state: 'idle', methods: [] } }));
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(calls).toEqual([]);
  await act(async () => {
    setMethods(NP3_METHODS);
    appStore.setState((s) => ({ ...s, vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: NP3_METHODS } }));
  });
  await waitFor(() => expect(calls).toContain('inspect_np3_slots'));
});

test('以其他页挂载时不检查，进入页面后补跑；切页回来补查不清队列', async () => {
  const bridge = seedNp3();
  const calls: string[] = [];
  bridge.call = vi.fn(async (method: string) => { calls.push(method); return okSlots(); });
  // 以构建页为当前页挂载：np3 页常驻隐藏，不触发检查
  act(() => { targetStore.setState((s) => ({ ...s, page: 'build' })); });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(calls).toEqual([]);
  act(() => { targetStore.setState((s) => ({ ...s, page: 'np3' })); });
  await waitFor(() => expect(calls).toContain('inspect_np3_slots'));
  // 选 2 个 → 切走再切回：补查返回相同内容，队列保留
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  await act(async () => { setActivePage('build'); });
  await act(async () => { setActivePage('np3'); });
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
});

test('切页期间换卡：回来补查后卡上内容变化 → 队列作废', async () => {
  const bridge = seedNp3();
  let cardState: unknown[] = [];
  bridge.call = vi.fn(async () => okSlots(cardState));
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  await act(async () => { setActivePage('build'); });
  cardState = [{ slot: 1, exists: true, title: 'new' }];
  await act(async () => {
    targetStore.setState((s) => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await act(async () => { setActivePage('np3'); });
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：new'));
  expect(screen.getByText(HINT)).toBeTruthy();
  expect(go().disabled).toBe(true);
});

test('换目标目录后队列回空、脚注回教学文案', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, (m) => (m === 'inspect_np3_slots' ? okSlots() : null));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-custom');
  bridge.choose_folder = vi.fn(async () => 'C:/LocalOut');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(screen.getByText(HINT)).toBeTruthy());
  expect(go().disabled).toBe(true);
});

test('拔插卡：epoch bump 触发重查，卡上占用变化 → 队列作废清空', async () => {
  const bridge = seedNp3();
  let cardState: unknown[] = [];
  await renderNp3(bridge, () => okSlots(cardState));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  cardState = [{ slot: 1, exists: true, title: 'other' }];
  await act(async () => {
    targetStore.setState((s) => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：other'));
  expect(screen.getByText(HINT)).toBeTruthy();
  expect(go().disabled).toBe(true);
});

test('access 重查保留已知槽位占用与队列：授权重试不把卡读成空卡', async () => {
  const bridge = seedNp3();
  let n = 0;
  await renderNp3(bridge, () => {
    n += 1;
    return n === 1 ? okSlots([{ slot: 1, exists: true, title: 'other' }]) : { ok: false, status: 'access' };
  });
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：other'));
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  expect(screen.getByText(foot(2, 'B02–03'))).toBeTruthy();
  await act(async () => {
    targetStore.setState((s) => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText(foot(2, 'B02–03'))).toBeTruthy();
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：other');
});

test('拔插卡重查后卡上内容相同 → 队列保留（只有真正的内容变化才清）', async () => {
  const bridge = seedNp3();
  await renderNp3(bridge, () => okSlots());
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  await act(async () => {
    targetStore.setState((s) => ({ ...s, drivesEpoch: s.drivesEpoch + 1 }));
  });
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
});

test('换卡补跑：目录随卡切换后补查新目录', async () => {
  const bridge = seedNp3();
  const inspected: string[] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') { inspected.push(String(callArgs?.[0] ?? '')); return okSlots(); }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(inspected).toEqual(['E:\\']);
  await act(async () => {
    targetStore.setState((s) => ({
      ...s,
      drives: [DRIVE, { ...DRIVE, path: 'F:\\', name: 'F: (NIKON Z 30)' }],
      folders: { ...s.folders, np3: 'F:\\' },
      drivesEpoch: s.drivesEpoch + 1,
    }));
  });
  await waitFor(() => expect(inspected.filter((p) => p === 'F:\\').length).toBeGreaterThan(0));
  expect(inspected.length).toBeGreaterThanOrEqual(2);
});

test('目标切换：浏览对话框选择目录触发检查，下拉选卡走 requestAccess；卷名逐字保留', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  let accessChecks = 0;
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots' && requestAccess) accessChecks += 1;
    if (method === 'inspect_np3_slots') return okSlots();
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const inspected = (): number => calls.filter((c) => c[0] === 'inspect_np3_slots').length;
  expect(inspected()).toBe(1);
  // 下拉切到自定义：目录清空后不检查，浏览按钮出现
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-custom');
  expect(screen.queryByTestId('np3-folder-input')).toBeNull();
  expect(screen.getByRole('button', { name: '选择文件夹…' })).toBeTruthy();
  expect(inspected()).toBe(1);
  // 选择本地目录 → 检查该目录
  bridge.choose_folder = vi.fn(async () => 'C:/NP3Out');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(inspected()).toBe(2));
  expect(screen.getByText('C:/NP3Out/Z30/NP3')).toBeTruthy();
  // 浏览对话框取消：choose_folder 返回 null 不改动目录
  bridge.choose_folder = vi.fn(async () => null);
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('C:/NP3Out/Z30/NP3')).toBeTruthy();
  // 浏览对话框重新选择卡目录并复查
  bridge.choose_folder = vi.fn(async () => 'E:\\');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(calls.some((c) => c[0] === 'inspect_np3_slots' && c[1] === 'E:\\')).toBe(true));
  // 下拉直接选卡：走 requestAccess 重查（前面浏览已把目标同步成 E:\，同值重选不触发 onChange，先切自定义再选卡）
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-custom');
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-E:\\');
  await waitFor(() => expect(accessChecks).toBeGreaterThan(0));
  // 卷名逐字：/Volumes/ 卷名尾空格不裁剪
  act(() => { setCustomFolder('np3', '/Volumes/NIKON Z 30 '); });
  expect(screen.getByText('/Volumes/NIKON Z 30 /Z30/NP3')).toBeTruthy();
});

test('无存储卡时显示提示并回落默认本地目录', async () => {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    info: NP3_INFO,
    builtinNp3: NP3_PRESETS,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: NP3_METHODS },
    vers: VER,
  }));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'np3' }));
  setLang('zh');
  setMethods(NP3_METHODS);
  applyInitial({ drives: [], outputs: { patch: '', loader: '', lut: '', sound: '', np3: 'C:/DefOut' }, source: '' });
  const bridge = baseBridge();
  bridge.call = vi.fn(async () => okSlots());
  setBridgeForTesting(bridge);
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('未检测到存储卡。请插入存储卡，或先生成到本地文件夹。')).toBeTruthy();
  expect(screen.queryByTestId('np3-folder-input')).toBeNull();
  expect(screen.getByRole('button', { name: '选择文件夹…' })).toBeTruthy();
  expect(screen.getByText('C:/DefOut/Z30/NP3')).toBeTruthy();
});
/* ---------- 写入 ---------- */

test('单选写入：内置配方按 builtin: 引用与配方原标题写入，回复 np3_slots 刷新为卡上已有，队列清空；黄格名字写入前后不变', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') return { ok: true, title: 'Filmic', np3_slots: [{ slot: 1, exists: true, title: 'Filmic' }] };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tile('经典胶片'));
  // 黄格显示的是写进相机的配方名，不是界面语言的名称
  expect(cell(1).querySelector('.np3-ss-name')?.textContent).toBe('Filmic');
  fireEvent.click(go());
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3')).toEqual([
    ['convert_cloud_np3', 'builtin:filmic', 'E:\\', 1, 'Filmic'],
  ]);
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Filmic');
  expect(cell(1).querySelector('.np3-ss-name')?.textContent).toBe('Filmic');
  expect(screen.getByText(HINT)).toBeTruthy();
  expect(go().disabled).toBe(true);
});

test('多选写入：成功与失败累积；有成功项即清空队列', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') {
      return Number(callArgs?.[2]) === 2 ? { ok: false, error: 'boom' } : { ok: true, title: String(callArgs?.[4]) };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(tile('黑白'));
  fireEvent.click(screen.getByRole('button', { name: '写入 3 个云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 2 个云创色彩预设')).toBeTruthy());
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3')).toEqual([
    ['convert_cloud_np3', 'builtin:filmic', 'E:\\', 1, 'Filmic'],
    ['convert_cloud_np3', 'builtin:vitality', 'E:\\', 2, 'Vitality Film'],
    ['convert_cloud_np3', 'builtin:mono', 'E:\\', 3, 'Mono'],
  ]);
  expect(screen.getByText('B02: boom')).toBeTruthy();
  expect(screen.getByText(HINT)).toBeTruthy();
  fireEvent.click(screen.getByText('打开文件夹'));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
  expect(screen.getByText('相机：扩展菜单 › 图像效果 › 云创色彩，选择槽位。')).toBeTruthy();
});

test('全部失败：失败面板逐条错误行，队列保留可重试', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') return { ok: false, error: 'boom' };
    return null;
  });
  await renderNp3(bridge);
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('未写入')).toBeTruthy());
  expect(screen.getByText('未写入').closest('.wl-status')?.className).toContain('bad');
  expect(screen.queryByText('怎么用 ›')).toBeNull();
  expect(screen.getByText('B01: boom')).toBeTruthy();
  expect(screen.getByText('B02: boom')).toBeTruthy();
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
});

test('部分失败：写入行带「n 个失败」章，错误行常驻，怎么用悬浮在位', async () => {
  const bridge = seedNp3();
  let n = 0;
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') { n += 1; return n === 1 ? { ok: true, title: 'Filmic' } : { ok: false, error: 'boom' }; }
    return null;
  });
  await renderNp3(bridge);
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  // 一枚章：n 个失败（非停止态无「已停止」章）
  expect(screen.getByText('1 个失败').closest('.wl-status')?.className).toContain('ok');
  expect(screen.queryByText(/已停止/)).toBeNull();
  // 错误行常驻在状态行外（不藏悬浮卡）；怎么用触发文本在位
  expect(screen.getByText('B02: boom')).toBeTruthy();
  expect(screen.getByText('怎么用 ›')).toBeTruthy();
});

test('停止 + 当前项失败（written=0）：仍渲染「已停止」章（Spec 已知取舍），无怎么用无按钮', async () => {
  const bridge = seedNp3();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>(res => { release = res; });
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') return first;
    return null;
  });
  await renderNp3(bridge);
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('写入中 1/2 · 经典胶片')).toBeTruthy());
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
  expect(screen.getByText('B01: boom')).toBeTruthy();
});

test('写入中途 access：中断循环并显示授权提示，重试带 requestAccess，不续写', async () => {
  const bridge = seedNp3();
  const calls: Array<[string, unknown[] | undefined, boolean | undefined]> = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[], requestAccess?: boolean) => {
    calls.push([method, callArgs, requestAccess]);
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') return { ok: false, status: 'access', key: 'card_access' };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('未写入')).toBeTruthy());
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3').length).toBe(1);
  expect(screen.getByText('B01: 请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy();
  fireEvent.click(screen.getByText('允许访问…'));
  await waitFor(() => expect(calls.some((c) => c[0] === 'inspect_np3_slots' && c[2] === true)).toBe(true));
  await waitFor(() => expect(screen.queryByText('允许访问…')).toBeNull());
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3').length).toBe(1);
});

test('批量写入中显示进度与停止，停止后不续写；busy 时点选、选文件、移除、删除都被拦', async () => {
  const bridge = seedNp3();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>((res) => { release = res; });
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3']);
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots([{ slot: 16, exists: true, title: 'B16old' }]);
    if (method === 'inspect_np3_file') return { ok: true, name: 'Alpha.np3', stem: 'Alpha', version: '0310', base_name: 'Tester', has_curve: true };
    if (method === 'convert_cloud_np3' && Number(callArgs?.[2]) === 1) return first;
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  await waitFor(() => expect(cell(16).getAttribute('aria-label')).toBe('B16 · 卡上已有：B16old'));
  // 内置页签选两个
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  // 切「我的 .NP3」选 Alpha（卡上 16 已占 → 落 B03）
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Alpha.np3')).toBeTruthy());
  expect(screen.getByText(foot(3, 'B01–03'))).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '写入 3 个云创色彩' }) as HTMLButtonElement);
  // 第一项写入中：进度行与停止按钮可见，写入按钮进入写入态
  expect(screen.getByText('写入中 1/3 · 经典胶片')).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  expect((screen.getByRole('button', { name: '写入中…' }) as HTMLButtonElement).disabled).toBe(true);
  // 仍在「我的 .NP3」：选文件入口 disabled、Alpha 卡的移除按钮 disabled
  expect((screen.getByText('选择 .NP3 文件…').closest('button') as HTMLButtonElement).disabled).toBe(true);
  expect((tile('Alpha.np3').closest('.np3-fcard')?.querySelector('.np3-frm') as HTMLButtonElement).disabled).toBe(true);
  // busy 时删除槽位被拦：不发请求，也不弹确认
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await act(async () => { await Promise.resolve(); });
  expect(calls.some((c) => c[0] === 'delete_cloud_np3_slot')).toBe(false);
  expect(screen.queryByText('删除云创色彩？')).toBeNull();
  // 切回内置页签点选被拦：队列不变
  fireEvent.click(screen.getByText('内置 3'));
  fireEvent.click(tile('黑白'));
  expect(screen.getByText(foot(3, 'B01–03'))).toBeTruthy();
  // 停止：第一项完成即中断
  fireEvent.click(screen.getByText('停止'));
  // 停止受理即时反馈：按钮立即变「停止中…」并禁用，状态行整行变红（stopping）
  expect((screen.getByRole('button', { name: '停止中…' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/正在停止，等待当前写入完成/).closest('.wl-status')?.className).toContain('stopping');
  await act(async () => {
    release({ ok: true, title: 'Filmic' });
    await first;
    await Promise.resolve();
  });
  // 停止专属结果：行文案 + 浅红章「已停止 · 2 个未写入」+ 怎么用悬浮在位
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  expect(screen.getByText('已停止 · 2 个未写入').closest('.wl-status')?.className).toContain('stopped');
  expect(screen.getByText('怎么用 ›')).toBeTruthy();
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3').length).toBe(1);
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(true);
});

test('写入中收到带 np3_slots 的成功回复不误清队列：停止按钮与已选计数保持到写入结束', async () => {
  const bridge = seedNp3();
  let release!: (r: ApiReply) => void;
  const second = new Promise<ApiReply>((res) => { release = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3' && Number(callArgs?.[2]) === 1) {
      return { ok: true, title: 'Filmic', np3_slots: [{ slot: 1, exists: true, title: 'Filmic' }] };
    }
    if (method === 'convert_cloud_np3') return second;
    return null;
  });
  await renderNp3(bridge);
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(tile('活力胶片'));
  fireEvent.click(screen.getByRole('button', { name: '写入 2 个云创色彩' }) as HTMLButtonElement);
  await waitFor(() => expect(screen.getByText('写入中 2/2 · 活力胶片')).toBeTruthy());
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  expect((screen.getByText('停止') as HTMLButtonElement).hidden).toBe(false);
  await act(async () => {
    release({ ok: true, title: 'Vitality Film' });
    await second;
    await Promise.resolve();
  });
  await waitFor(() => expect(screen.getByText('已写入 2 个云创色彩预设')).toBeTruthy());
  expect(screen.getByText(HINT)).toBeTruthy();
});

test('本地文件夹目标走本地 next steps；进度与结果显示在写入卡内', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3') return { ok: true, title: 'Filmic' };
    return null;
  });
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-custom');
  bridge.choose_folder = vi.fn(async () => 'C:/LocalOut');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(screen.getByText('C:/LocalOut/Z30/NP3')).toBeTruthy());
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(go());
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  // 本地 next steps 在悬浮卡（DOM 常驻，直接断言）
  expect(screen.getByText('把 Z30/NP3 文件夹复制到存储卡根目录。')).toBeTruthy();
  expect(container.querySelector('.np3-target .wl-status.ok')).toBeTruthy();
  expect(container.querySelector('.np3-cols .wl-status')).toBeNull();
});

test('写入忙旗标同步进共享 store', async () => {
  const bridge = seedNp3();
  let release!: (r: ApiReply) => void;
  const first = new Promise<ApiReply>((res) => { release = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'convert_cloud_np3' && Number(callArgs?.[2]) === 1) return first;
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(go());
  await waitFor(() => expect(targetStore.getState().np3Busy).toBe(true));
  await act(async () => { release({ ok: true, title: 'A1' }); });
  await waitFor(() => expect(targetStore.getState().np3Busy).toBe(false));
});
/* ---------- 我的 .NP3 文件页签 ---------- */

test('选文件即入队：去重、读取失败的卡片显示原因且不入队、字段回退、卡片缩略图', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'preview_lut']);
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/a/Alpha.np3', 'C:/b/Broken.np3', 'C:/c/NoStem.np3']);
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'inspect_np3_file') {
      const p = String(callArgs?.[0] ?? '');
      if (p.includes('Broken')) return { ok: false, key: 'np3_unsupported' };
      if (p.includes('Alpha')) return { ok: true, name: 'Alpha.np3', stem: 'X'.repeat(40), version: '0310', base_name: 'Tester', has_curve: true };
      return { ok: true };
    }
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64() };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Alpha.np3')).toBeTruthy());
  // 去重：同一文件只入列一次；错误卡不入队
  expect(document.querySelectorAll('.np3-fcard')).toHaveLength(3);
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  expect(screen.getByText('无法读取：只能转换 Flexible Color（0310）配方，且旧版「色相」滑块要保持默认')).toBeTruthy();
  const badCard = screen.getByText(/无法读取：/).closest('.np3-fcard') as HTMLElement;
  expect(badCard.querySelector('.np3-badge')).toBeNull();
  // 字段回退：标题截到 31 字符；无 stem 回退去扩展名文件名
  const inputs = screen.getAllByPlaceholderText('名称（ASCII，最多 31 字符）') as HTMLInputElement[];
  expect(inputs.length).toBe(2);
  expect(inputs[0]?.value).toBe('X'.repeat(31));
  expect(inputs[1]?.value).toBe('NoStem');
  // preview_lut 可用：Alpha 卡内有 canvas
  await waitFor(() => expect(tile('Alpha.np3').closest('button')?.querySelector('canvas')).toBeTruthy());
  expect(calls.some((c) => c[0] === 'preview_lut' && c[1] === 'file' && c[2] === 'C:/a/Alpha.np3')).toBe(true);
});

test('无空闲槽时新选文件：分不到槽的文件卡进列表但无角标', async () => {
  const bridge = seedNp3();
  const occupied = Array.from({ length: 15 }, (_v, i) => ({ slot: i + 2, exists: true, title: `T${i + 2}` }));
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return okSlots(occupied);
    if (method === 'inspect_np3_file') {
      const p = String(callArgs?.[0] ?? '');
      return { ok: true, name: p.includes('Beta') ? 'Beta.np3' : 'Alpha.np3' };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  await waitFor(() => expect(screen.getByText('已有 15 个')).toBeTruthy());
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Beta.np3')).toBeTruthy());
  // 两张卡都在；Alpha 拿到最后一个空闲槽 B01，Beta 分不到不入队
  expect(tile('Alpha.np3').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('01');
  expect(tile('Beta.np3').closest('button')?.querySelector('.np3-badge')).toBeNull();
  expect(screen.getByText(foot(1, 'B01'))).toBeTruthy();
  expect((screen.getByRole('button', { name: '写入云创色彩' }) as HTMLButtonElement).disabled).toBe(false);
});

test('文件卡：左键入队 / 移出（移出按自动补位压实），右键仅预览', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'preview_lut']);
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'inspect_np3_file') {
      const p = String(callArgs?.[0] ?? '');
      return { ok: true, name: p.includes('Beta') ? 'Beta.np3' : 'Alpha.np3' };
    }
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64() };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Beta.np3')).toBeTruthy());
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  // 左键 Alpha 卡片主体 = 移出并压实：Beta 顶到 B01
  fireEvent.click(tile('Alpha.np3').closest('button') as Element);
  expect(screen.getByText(foot(1, 'B01'))).toBeTruthy();
  expect(tile('Beta.np3').closest('button')?.querySelector('.np3-badge')?.textContent).toBe('01');
  // 右键 Beta 卡片主体：仅切预览（聚焦名在图上角标），队列不变
  fireEvent.contextMenu(tile('Beta.np3').closest('button') as Element);
  await waitFor(() => expect(document.querySelector('.panel.np3-pv .cmp-tag.l')?.textContent).toBe('Beta'));
  expect(screen.getByText(foot(1, 'B01'))).toBeTruthy();
});

test('相机名实时：改输入框后槽位架格名与写入参数随之变化', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'inspect_np3_file') return { ok: true, name: 'Alpha.np3' };
    if (method === 'convert_cloud_np3') return { ok: true, title: 'Renamed' };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Alpha.np3')).toBeTruthy());
  const input = screen.getAllByPlaceholderText('名称（ASCII，最多 31 字符）')[0] as HTMLInputElement;
  fireEvent.change(input, { target: { value: 'Renamed' } });
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 新写入：Renamed');
  fireEvent.click(go());
  await waitFor(() => expect(screen.getByText('已写入 1 个云创色彩预设')).toBeTruthy());
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3')).toEqual([
    ['convert_cloud_np3', 'C:/a/Alpha.np3', 'E:\\', 1, 'Renamed'],
  ]);
});

test('移除文件：卡片与其队列成员一起消失；焦点被移除时预览清空', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'preview_lut']);
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3', 'C:/b/Beta.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'inspect_np3_file') {
      const p = String(callArgs?.[0] ?? '');
      return { ok: true, name: p.includes('Beta') ? 'Beta.np3' : 'Alpha.np3' };
    }
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64() };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Beta.np3')).toBeTruthy());
  // 右键 Beta 聚焦 → 移除 Beta
  fireEvent.contextMenu(tile('Beta.np3').closest('button') as Element);
  await waitFor(() => expect(document.querySelector('.panel.np3-pv .cmp-tag.l')?.textContent).toBe('Beta'));
  const betaCard = tile('Beta.np3').closest('.np3-fcard') as HTMLElement;
  fireEvent.click(betaCard.querySelector('.np3-frm') as HTMLButtonElement);
  await waitFor(() => expect(screen.queryByText('Beta.np3', { selector: '.np3-tn' })).toBeNull());
  expect(screen.getByText(foot(1, 'B01'))).toBeTruthy();
  expect(document.querySelector('.panel.np3-pv .cmp-tag.l')).toBeNull();
});

test('混合队列：内置与文件可混选；切换页签是纯展示，队列、槽位架、写入按钮不变', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  bridge.choose_np3 = vi.fn(async () => ['C:/a/Alpha.np3']);
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots();
    if (method === 'inspect_np3_file') return { ok: true, name: 'Alpha.np3' };
    if (method === 'convert_cloud_np3') return { ok: true, title: String(callArgs?.[4]) };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  fireEvent.click(tile('经典胶片'));
  fireEvent.click(screen.getByText('我的 .NP3'));
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  await waitFor(() => expect(tile('Alpha.np3')).toBeTruthy());
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 新写入：Filmic');
  expect(cell(2).getAttribute('aria-label')).toBe('B02 · 新写入：Alpha');
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  // 切回内置页签：队列、槽位架与写入按钮不变
  fireEvent.click(screen.getByText('内置 3'));
  expect(screen.getByText(foot(2, 'B01–02'))).toBeTruthy();
  expect(document.querySelectorAll('.np3-ss-cell.new')).toHaveLength(2);
  fireEvent.click(go());
  await waitFor(() => expect(screen.getByText('已写入 2 个云创色彩预设')).toBeTruthy());
  expect(calls.filter((c) => c[0] === 'convert_cloud_np3')).toEqual([
    ['convert_cloud_np3', 'builtin:filmic', 'E:\\', 1, 'Filmic'],
    ['convert_cloud_np3', 'C:/a/Alpha.np3', 'E:\\', 2, 'Alpha'],
  ]);
});
/* ---------- 卡上删除 ---------- */

test('卡上已有格的删除：先弹确认，确认后刷新槽位架、不动队列并显示「已删除」', async () => {
  const bridge = seedNp3();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots([{ slot: 1, exists: true, title: 'old' }, { slot: 2, exists: true }]);
    if (method === 'delete_cloud_np3_slot') return { ok: true, np3_slots: [{ slot: 2, exists: true }] };
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：old'));
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(foot(1, 'B03'))).toBeTruthy();
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  // 先弹确认：正文写存储卡与槽位指称，此时还没有发删除请求
  expect(screen.getByText('删除云创色彩？')).toBeTruthy();
  expect(screen.getByText('将从存储卡删除B01「old」。')).toBeTruthy();
  expect(calls.some((c) => c[0] === 'delete_cloud_np3_slot')).toBe(false);
  await confirmDelete();
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 空槽位'));
  expect(calls.some((c) => c[0] === 'delete_cloud_np3_slot' && c[1] === 'E:\\' && c[2] === 1)).toBe(true);
  // 队列不动：脚注仍是 B03，自动补位勾选保持
  expect(screen.getByText(foot(1, 'B03'))).toBeTruthy();
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
  // 槽位架下方的删除状态行
  expect(screen.getByText('已删除 B01「old」')).toBeTruthy();
});

test('删除的 access 与普通失败：分别进授权提示与红色状态行；删除方法不可用时不渲染 ×', async () => {
  const slots: Np3SlotInfo[] = [{ slot: 1, exists: true, title: 'Cur01' }, { slot: 2, exists: true }];
  const bridge = seedNp3();
  let delCount = 0;
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'inspect_np3_slots') return okSlots(slots);
    if (method === 'delete_cloud_np3_slot') {
      delCount += 1;
      if (delCount === 1) return { ok: false, status: 'access', key: 'card_access' };
      return { ok: false, error: 'locked' };
    }
    return null;
  });
  const view = render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  // 第一次删除：access → 只显示授权提示，不进失败面板
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await confirmDelete();
  await waitFor(() => expect(screen.getByText('允许访问…')).toBeTruthy());
  expect(screen.queryByText('未写入')).toBeNull();
  // 重查成功后回到 2 个占用槽，再删除：普通失败 → 槽位架下方的红色状态行
  fireEvent.click(screen.getByText('允许访问…'));
  await waitFor(() => expect(delBtns().length).toBe(2));
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await confirmDelete();
  expect(screen.getByText('删除失败：locked')).toBeTruthy();
  expect(screen.queryByText('未写入')).toBeNull();
  // 删除方法不可用时删除入口整体消失
  view.unmount();
  const bridge2 = seedNp3(['inspect_np3_slots', 'inspect_np3_file', 'convert_cloud_np3', 'inspect_card', 'list_drives']);
  bridge2.call = vi.fn(async (method: string) => (method === 'inspect_np3_slots' ? okSlots(slots) : null));
  render(<CloudColorPage bridge={bridge2} />);
  await waitFor(() => expect(screen.getByText('Cur01')).toBeTruthy());
  expect(screen.queryByRole('button', { name: /^删除 B\d\d/ })).toBeNull();
});

test('删除未返回期间换了目标或开始了写入：迟到回复丢弃', async () => {
  // 子场景一：换目标后回复到达 → 丢弃，槽位架保持新目录重查的结果
  const bridge = seedNp3();
  let release1!: (r: ApiReply) => void;
  const del1 = new Promise<ApiReply>((res) => { release1 = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') {
      return String(callArgs?.[0] ?? '') === 'E:\\' ? okSlots([{ slot: 1, exists: true, title: 'old' }]) : okSlots();
    }
    if (method === 'delete_cloud_np3_slot') return del1;
    return null;
  });
  const view = render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：old'));
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await confirmDelete();
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-custom');
  bridge.choose_folder = vi.fn(async () => 'C:/Other');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(screen.getByText('C:/Other/Z30/NP3')).toBeTruthy());
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 空槽位'));
  await act(async () => {
    release1({ ok: true, np3_slots: [{ slot: 1, exists: true, title: 'late' }] });
    await Promise.resolve();
  });
  await act(async () => { await Promise.resolve(); });
  // 迟到回复丢弃：新目录的空卡占用表不被过期快照覆盖
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 空槽位');
  view.unmount();
  // 子场景二：写入进行中回复到达 → 丢弃，写入结果不被过期快照覆盖
  const bridge2 = seedNp3();
  let release2!: (r: ApiReply) => void;
  const del2 = new Promise<ApiReply>((res) => { release2 = res; });
  bridge2.call = vi.fn(async (method: string) => {
    if (method === 'inspect_np3_slots') return okSlots([{ slot: 1, exists: true, title: 'old' }]);
    if (method === 'delete_cloud_np3_slot') return del2;
    if (method === 'convert_cloud_np3') {
      return { ok: true, title: 'Filmic', np3_slots: [{ slot: 1, exists: true, title: 'old' }, { slot: 2, exists: true, title: 'Filmic' }] };
    }
    return null;
  });
  render(<CloudColorPage bridge={bridge2} />);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：old'));
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await confirmDelete();
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(foot(1, 'B02'))).toBeTruthy();
  fireEvent.click(go());
  await waitFor(() => expect(cell(2).getAttribute('aria-label')).toBe('B02 · 卡上已有：Filmic'));
  await act(async () => {
    release2({ ok: true, np3_slots: [{ slot: 1, exists: true, title: 'old' }] });
    await Promise.resolve();
  });
  await act(async () => { await Promise.resolve(); });
  // 过期快照（无 B02）不得覆盖写入后的占用
  expect(cell(2).getAttribute('aria-label')).toBe('B02 · 卡上已有：Filmic');
});

test('删除未返回期间同盘符换卡：重查结果不被删除的过期快照覆盖', async () => {
  // 同目录同盘符换卡（drivesEpoch bump 走重查）后，删除的迟到回复不得把
  // 另一张卡的占用表盖回旧卡快照（会顺带污染 seenEnv 触发误清队列）
  const bridge = seedNp3();
  let release1!: (r: ApiReply) => void;
  const del1 = new Promise<ApiReply>((res) => { release1 = res; });
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'inspect_np3_slots') return okSlots([{ slot: 1, exists: true, title: 'old' }]);
    if (method === 'delete_cloud_np3_slot') return del1;
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：old'));
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await confirmDelete();
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_np3_slots' ? okSlots([{ slot: 1, exists: true, title: 'fresh-card' }]) : null));
  act(() => { targetStore.setState((s) => ({ ...s, drivesEpoch: s.drivesEpoch + 1 })); });
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：fresh-card'));
  await act(async () => {
    release1({ ok: true, np3_slots: [{ slot: 1, exists: true, title: 'late' }] });
    await Promise.resolve();
  });
  await act(async () => { await Promise.resolve(); });
  // 删除回复已被重查顶掉（票号过期）：新卡占用不被旧快照覆盖
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：fresh-card');
});

test('连续两次删除的回复乱序：较新删除的快照胜出', async () => {
  const bridge = seedNp3();
  let release1!: (r: ApiReply) => void;
  let release2!: (r: ApiReply) => void;
  const del1 = new Promise<ApiReply>((res) => { release1 = res; });
  const del2 = new Promise<ApiReply>((res) => { release2 = res; });
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    if (method === 'inspect_np3_slots') return okSlots([{ slot: 1, exists: true, title: 'A' }, { slot: 2, exists: true, title: 'B' }]);
    if (method === 'delete_cloud_np3_slot') return Number(callArgs?.[1]) === 1 ? del1 : del2;
    return null;
  });
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：A'));
  await waitFor(() => expect(cell(2).getAttribute('aria-label')).toBe('B02 · 卡上已有：B'));
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  await confirmDelete();
  fireEvent.click(delBtns()[1] as HTMLButtonElement);
  await confirmDelete();
  // 先回较新的删除（槽位 2 已删），再回较旧的（槽位 2 还在的过期快照）
  await act(async () => {
    release2({ ok: true, np3_slots: [{ slot: 1, exists: true, title: 'A' }] });
    await Promise.resolve();
  });
  await act(async () => { await Promise.resolve(); });
  await act(async () => {
    release1({ ok: true, np3_slots: [{ slot: 1, exists: true, title: 'A' }, { slot: 2, exists: true, title: 'B' }] });
    await Promise.resolve();
  });
  await act(async () => { await Promise.resolve(); });
  // 过期的第一笔回复不得把已删的槽位 2 变回来
  expect(cell(2).getAttribute('aria-label')).toBe('B02 · 空槽位');
});

test('确认弹窗开着时换了目标：自动关闭，不发请求', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_np3_slots' ? okSlots([{ slot: 1, exists: true, title: 'old' }]) : null));
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(delBtns()).toHaveLength(1));
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  expect(screen.getByText('删除云创色彩？')).toBeTruthy();
  pickSelectOption(screen.getByTestId('np3-drive-select'), 'np3-drive-opt-custom');
  await waitFor(() => expect(screen.queryByText('删除云创色彩？')).toBeNull());
  expect(bridge.call).not.toHaveBeenCalledWith('delete_cloud_np3_slot', expect.anything());
});

test('目标是本地文件夹：弹窗正文写「文件夹」', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string) => (method === 'inspect_np3_slots' ? okSlots([{ slot: 1, exists: true, title: 'old' }]) : null));
  render(<CloudColorPage bridge={bridge} />);
  await waitFor(() => expect(delBtns()).toHaveLength(1));
  act(() => { setCustomFolder('np3', 'C:/LocalOut'); });  // 单测默认目标是卡驱动器，这里换成电脑上的文件夹
  await waitFor(() => expect(screen.getByText('C:/LocalOut/Z30/NP3')).toBeTruthy());
  fireEvent.click(delBtns()[0] as HTMLButtonElement);
  expect(screen.getByText('将从文件夹删除B01「old」。')).toBeTruthy();
});

/* ---------- 卡上槽位移动（拖动调整顺序） ---------- */

const onCard = [{ slot: 1, exists: true, title: 'Warm' }, { slot: 3, exists: true, title: 'Teal' }];
const swapped = [{ slot: 1, exists: true, title: 'Teal' }, { slot: 3, exists: true, title: 'Warm' }];
const dt = { setData: () => undefined, effectAllowed: 'move' };

test('拖卡上已有格到另一个卡上已有格：立即互换、队列不动、调 move_cloud_np3_slot，回执用 B 前缀', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'move_cloud_np3_slot']);
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]): Promise<ApiReply> => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'inspect_np3_slots') return okSlots(onCard);
    if (method === 'move_cloud_np3_slot') return { ok: true, np3_slots: swapped };
    return null;
  });
  await renderNp3(bridge);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Warm'));
  fireEvent.click(tile('经典胶片'));
  expect(screen.getByText(foot(1, 'B02'))).toBeTruthy();
  fireEvent.dragStart(cell(1), { dataTransfer: dt });
  fireEvent.drop(cell(3), { dataTransfer: { getData: () => '1' } });
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Teal');   // 松手当刻：乐观互换先上屏
  expect(calls.filter((c) => c[0] === 'move_cloud_np3_slot')).toEqual([['move_cloud_np3_slot', 'E:\\', 1, 3]]);
  expect(screen.getByText(foot(1, 'B02'))).toBeTruthy();              // 队列没被清空
  await waitFor(() => expect(screen.getByText('已互换 B01「Warm」和 B03「Teal」')).toBeTruthy());
});

test('后端没有 move_cloud_np3_slot 时卡上已有格不可拖、悬浮提示维持原状', async () => {
  const bridge = seedNp3();
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> =>
    method === 'inspect_np3_slots' ? okSlots(onCard) : null);
  await renderNp3(bridge);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Warm'));
  expect(cell(1).closest('[data-slot="1"]')?.getAttribute('draggable')).toBe('false');
  expect(cell(1).getAttribute('title')).toBe('B01 · 卡上已有：Warm');
});

test('移动失败：槽位架退回原样，状态行红字', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'move_cloud_np3_slot']);
  bridge.call = vi.fn(async (method: string): Promise<ApiReply> =>
    method === 'inspect_np3_slots' ? okSlots(onCard)
      : method === 'move_cloud_np3_slot' ? { ok: false, key: 'move_busy', detail: '' } : null);
  await renderNp3(bridge);
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Warm'));
  fireEvent.dragStart(cell(1), { dataTransfer: dt });
  fireEvent.drop(cell(3), { dataTransfer: { getData: () => '1' } });
  expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Teal');
  await waitFor(() => expect(cell(1).getAttribute('aria-label')).toBe('B01 · 卡上已有：Warm'));
  expect(screen.getByText('正在写入，完成后再调整顺序。').classList.contains('bad')).toBe(true);
});

/* ---------- 预览 ---------- */

test('缩略图懒取：进页才逐项取回，切走即停，切回续取且不重复', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'preview_lut']);
  const calls: unknown[][] = [];
  const pending: Record<string, (r: ApiReply) => void> = {};
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method !== 'preview_lut') return null;
    const ref = String(callArgs?.[1] ?? '');
    if (ref === 'builtin:vitality') return new Promise<ApiReply>((res) => { pending[ref] = res; });
    return { ok: true, size: 2, grid_b64: GRID_B64() };
  });
  // 以构建页为当前页挂载：np3 页隐藏，不取预览
  act(() => { targetStore.setState((s) => ({ ...s, page: 'build' })); });
  render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const pvCalls = (): number => calls.filter((c) => c[0] === 'preview_lut').length;
  expect(pvCalls()).toBe(0);
  act(() => { targetStore.setState((s) => ({ ...s, page: 'np3' })); });
  await waitFor(() => expect(pvCalls()).toBe(2));
  expect(calls.some((c) => c[0] === 'preview_lut' && c[1] === 'file' && c[2] === 'builtin:filmic')).toBe(true);
  expect(calls.some((c) => c[0] === 'preview_lut' && c[1] === 'file' && c[2] === 'builtin:vitality')).toBe(true);
  // 切走：挂起的第 2 项放行后不再取第 3 项
  await act(async () => { targetStore.setState((s) => ({ ...s, page: 'build' })); });
  act(() => { pending['builtin:vitality']?.({ ok: true, size: 2, grid_b64: GRID_B64() }); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  expect(pvCalls()).toBe(2);
  // 切回：只补取第 3 项
  await act(async () => { targetStore.setState((s) => ({ ...s, page: 'np3' })); });
  await waitFor(() => expect(pvCalls()).toBe(3));
  expect(calls.some((c) => c[0] === 'preview_lut' && c[1] === 'file' && c[2] === 'builtin:mono')).toBe(true);
  // 再切走切回：全部已缓存，不再请求
  await act(async () => { targetStore.setState((s) => ({ ...s, page: 'build' })); });
  await act(async () => { targetStore.setState((s) => ({ ...s, page: 'np3' })); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  expect(pvCalls()).toBe(3);
});

test('无 preview_lut 方法：tile 无 canvas 且零预览调用', async () => {
  const bridge = seedNp3();
  const calls: string[] = [];
  bridge.call = vi.fn(async (method: string) => { calls.push(method); return okSlots(); });
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  expect(container.querySelectorAll('.np3-tile canvas')).toHaveLength(0);
  expect(calls.some((c) => c === 'preview_lut')).toBe(false);
});

test('预览：右键聚焦显示设计参考与硬件近似说明，无强度行；放大弹窗翻看后关闭', async () => {
  const bridge = seedNp3([...NP3_METHODS, 'preview_lut']);
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'preview_lut') return { ok: true, size: 2, grid_b64: GRID_B64() };
    return okSlots();
  });
  const { container } = render(<CloudColorPage bridge={bridge} />);
  await act(async () => { await Promise.resolve(); });
  const pvCard = container.querySelector('.panel.np3-pv') as HTMLElement;
  fireEvent.contextMenu(tile('经典胶片').closest('button') as Element);
  expect(pvCard.querySelector(':scope > .np3-ch .note')?.textContent).toBe('设计效果参考');
  expect(pvCard.querySelector('.faint.mt')?.textContent).toContain('相机内为硬件近似');
  expect(container.querySelector('.pv-srow')).toBeNull();
  await waitFor(() => expect(document.querySelector('.panel.np3-pv .cmp-tag.l')?.textContent).toBe('经典胶片'));
  expect(screen.getByText(HINT)).toBeTruthy();
  // 放大弹窗：无强度行，方向键在全部配方间循环，完成后关闭
  fireEvent.click(screen.getByText('放大'));
  expect(document.querySelector('.modal-content')).toBeTruthy();
  expect(screen.getByText('预览：经典胶片')).toBeTruthy();
  expect(document.querySelector('.modal-content .pv-srow')).toBeNull();
  fireEvent.keyDown(document, { key: 'ArrowRight' });
  expect(screen.getByText('预览：活力胶片')).toBeTruthy();
  fireEvent.click(screen.getByText('完成'));
  await act(async () => { await Promise.resolve(); });
  expect(document.querySelector('.modal-content')).toBeNull();
});
