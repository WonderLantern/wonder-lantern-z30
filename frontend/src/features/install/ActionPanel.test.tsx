// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页右侧面板的三时刻（原型 flow-settings）：时刻①计划 / 时刻②进度 /
   完成卡，「继续」协议的面板内提示（取代确认弹窗），检测中与前置未就绪的门禁。 */
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { BuildResult, CardInfo, FeatureInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState } from '../../state/appStore';
import { initialTargetState, targetStore } from '../../state/targetStore';
import type { ContinueOutcome } from './buildFlow';
import { ActionPanel, type ActionPanelProps } from './ActionPanel';

const SEL = { kind: 'release', name: 'v2.1.0', sha: 'a'.repeat(40) } as const;
const FRESH: CardInfo = { ok: true, status: 'missing', source: 'none', has_patch: false };
const AWAIT: CardInfo = { ok: true, status: 'match', source: 'WL-LOADER.JSON' };
const PATCH_FIRST: CardInfo = { ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: false };
const PATCH_UPDATE: CardInfo = { ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: true };
const MISMATCH: CardInfo = { ok: true, status: 'mismatch' };
const INFO: FeatureInfo = { presets: ['full', 'a', 'b', 'c'], full: ['a', 'b', 'c'], titles: {}, mods: [] };
const LOADER_OK: BuildResult = { ok: true, job: 'loader', folder: 'E:\\' };
const PATCH_OK: BuildResult = { ok: true, job: 'patch', folder: 'E:\\' };
const NO_LOG = '卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。';

/** 版本就绪（ready 缺省 true）、源已校验；mode 缺省为真卡并带上给定卡信息，'local' 是本地文件夹（没有卡信息），null 是还没选目标。 */
function seed(card: CardInfo, opts: { ready?: boolean; mode?: 'drive' | 'local' | null; result?: BuildResult | null } = {}): void {
  const ready = opts.ready ?? true;
  const mode = opts.mode === undefined ? 'drive' : opts.mode;
  appStore.setState(() => ({
    ...initialAppState(), booted: true, info: INFO, states: { full: true }, result: opts.result ?? null,
    vstat: ready ? { state: 'ready', sel: { ...SEL }, methods: ['inspect_card', 'build'] } : { state: 'idle' },
  }));
  targetStore.setState(() => ({
    ...initialTargetState(), versionReady: ready, srcState: 'ok', mode,
    path: mode === 'drive' ? 'E:\\' : mode === 'local' ? 'C:/out' : '',
    card: mode === 'drive' ? card : null,
  }));
  setLang('zh');
}

function mount(over: Partial<ActionPanelProps> = {}): ActionPanelProps {
  const props: ActionPanelProps = {
    onBuild: vi.fn(),
    onContinue: vi.fn(async (): Promise<ContinueOutcome> => 'write'),
    onOpenFolder: vi.fn(),
    ...over,
  };
  render(<ActionPanel {...props} />);
  return props;
}

/** 面板列表每一行的状态与文案，按出现顺序。 */
const steps = (): Array<{ state: string; label: string }> =>
  Array.from(document.querySelectorAll('.ap .wl-vs')).map(li => ({
    state: ['done', 'cur', 'todo'].find(s => li.classList.contains(s)) ?? '',
    label: li.querySelector('span')?.textContent ?? '',
  }));
const hint = (): string | null => document.querySelector('.ap [role="status"].wl-callout')?.textContent ?? null;
const cardBlock = (): HTMLElement => screen.getByText('卡上现状').parentElement as HTMLElement;
const mainButton = (): HTMLButtonElement => document.querySelector('.ap .btn.pri') as HTMLButtonElement;

afterEach(() => {
  cleanup();
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
});

test('时刻①：标题、卡上现状、三步操作、主按钮与目标路径底注', () => {
  seed(FRESH);
  mount();
  expect(screen.getByText('这次会做什么')).toBeTruthy();
  expect(within(cardBlock()).getByText('未安装')).toBeTruthy();
  expect(within(cardBlock()).getByText('无')).toBeTruthy();
  expect(screen.getByText('本次操作')).toBeTruthy();
  expect(steps()).toEqual([
    { state: 'cur', label: '生成加载器到这张卡' },
    { state: 'todo', label: '相机：设定 › 固件版本 › 更新' },
    { state: 'todo', label: '插回电脑，写入功能' },
  ]);
  expect(mainButton().textContent).toBe('开始：生成加载器');
  expect(screen.getByText('→ E:\\EG209020.BIN')).toBeTruthy();
});

test('日常更新、直接写入、需重刷：操作列表与主按钮随相位变，点击回调对应任务', () => {
  const cases = [
    { card: PATCH_UPDATE, steps: ['更新功能到 v2.1.0'], button: '更新功能到 v2.1.0', job: 'patch' },
    { card: PATCH_FIRST, steps: ['写入所选功能'], button: '写入功能', job: 'patch' },
    { card: MISMATCH, steps: ['重新生成加载器固件', '相机：设定 › 固件版本 › 更新', '插回电脑，写入功能'], button: '生成加载器固件', job: 'loader' },
  ] as const;
  for (const c of cases) {
    seed(c.card);
    const props = mount();
    expect(steps().map(s => s.label)).toEqual(c.steps);
    expect(mainButton().textContent).toBe(c.button);
    fireEvent.click(mainButton());
    expect(props.onBuild).toHaveBeenCalledWith(c.job);
    expect(props.onContinue).not.toHaveBeenCalled();
    cleanup();
  }
});

test('时刻②：安装进度、三步进度、相机指引、继续按钮与底注；没有卡上现状', () => {
  seed(AWAIT);
  mount();
  expect(screen.getByText('安装进度')).toBeTruthy();
  expect(screen.queryByText('卡上现状')).toBeNull();
  expect(steps()).toEqual([
    { state: 'done', label: '加载器已生成' },
    { state: 'cur', label: '在相机里更新固件' },
    { state: 'todo', label: '写入功能' },
  ]);
  expect(screen.getByText('当前')).toBeTruthy();
  expect(document.querySelector('.ap .wl-callout.amber')?.textContent).toContain('相机：设定菜单 › 固件版本 › 更新');
  expect(mainButton().textContent).toBe('我已在相机里更新，继续');
  expect(screen.getByText('程序会重新检测这张卡，再写功能')).toBeTruthy();
});

test('本地文件夹的时刻②：由刚生成加载器触发，指引说复制文件，底注说写入文件夹', () => {
  seed(FRESH, { mode: 'local', result: LOADER_OK });
  mount();
  expect(screen.getByText('安装进度')).toBeTruthy();
  expect(screen.getByText('把生成的 EG209020.BIN 复制到存储卡根目录。')).toBeTruthy();
  expect(screen.getByText('功能文件会写入这个文件夹')).toBeTruthy();
});

test('继续：读到相机运行记录 → 直接发起写入，没有提示', async () => {
  seed(AWAIT);
  const props = mount();
  fireEvent.click(mainButton());
  await act(async () => {});
  expect(props.onContinue).toHaveBeenCalledTimes(1);
  expect(props.onBuild).toHaveBeenCalledWith('patch');
  expect(hint()).toBeNull();
});

test('继续：有加载记录但没有相机记录 → 面板内提示，按钮变「仍然继续」，再点才写入（无弹窗）', async () => {
  seed(AWAIT);
  const props = mount({ onContinue: vi.fn(async (): Promise<ContinueOutcome> => 'no-log') });
  fireEvent.click(mainButton());
  await act(async () => {});
  expect(props.onBuild).not.toHaveBeenCalled();
  expect(hint()).toBe(NO_LOG);
  // 取代了确认弹窗：没有弹窗标题，也没有 dialog
  expect(screen.queryByText('卡上还没有相机的加载记录')).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mainButton().textContent).toBe('仍然继续');
  fireEvent.click(mainButton());
  await act(async () => {});
  expect(props.onContinue).toHaveBeenCalledTimes(1);
  expect(props.onBuild).toHaveBeenCalledWith('patch');
  expect(hint()).toBeNull();
});

test('继续：卡上没有加载记录 → 提示并停留，不写入，按钮仍是「继续」', async () => {
  seed(AWAIT);
  const props = mount({ onContinue: vi.fn(async (): Promise<ContinueOutcome> => 'no-loader') });
  fireEvent.click(mainButton());
  await act(async () => {});
  expect(props.onBuild).not.toHaveBeenCalled();
  expect(hint()).toBe('还没检测到加载器，请先在相机里完成固件更新');
  expect(mainButton().textContent).toBe('我已在相机里更新，继续');
});

test('继续：结论为 blocked（检测期间目标已变 / 相位切到重刷）→ 不写入也不提示', async () => {
  seed(AWAIT);
  const props = mount({ onContinue: vi.fn(async (): Promise<ContinueOutcome> => 'blocked') });
  fireEvent.click(mainButton());
  await act(async () => {});
  expect(props.onBuild).not.toHaveBeenCalled();
  expect(hint()).toBeNull();
});

test('继续：重新检测期间按钮禁用，重复点击只发一次检测', async () => {
  seed(AWAIT);
  let release: (o: ContinueOutcome) => void = () => undefined;
  const onContinue = vi.fn(() => new Promise<ContinueOutcome>(resolve => { release = resolve; }));
  mount({ onContinue });
  fireEvent.click(mainButton());
  fireEvent.click(mainButton());
  expect(onContinue).toHaveBeenCalledTimes(1);
  expect(mainButton().disabled).toBe(true);
  await act(async () => { release('write'); });
  expect(mainButton().disabled).toBe(false);
});

test('完成卡：三步全完成、安装完成横幅、后续提示、打开文件夹；没有主构建按钮', () => {
  seed(PATCH_UPDATE, { result: PATCH_OK });
  const props = mount();
  expect(screen.getByText('安装进度')).toBeTruthy();
  expect(steps()).toEqual([
    { state: 'done', label: '加载器已生成' },
    { state: 'done', label: '相机固件已更新' },
    { state: 'done', label: '已写入 3 项功能（v2.1.0）' },
  ]);
  expect(document.querySelector('.ap .wl-ok')?.textContent).toContain('安装完成');
  expect(screen.getByText('弹出存储卡，插回相机开机即可。')).toBeTruthy();
  expect(screen.getByText('想恢复原厂：删除卡上的 Z30\\WL.PATCH。')).toBeTruthy();
  expect(screen.queryByText('卡上现状')).toBeNull();
  expect(document.querySelector('.ap .btn.pri')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '打开文件夹' }));
  expect(props.onOpenFolder).toHaveBeenCalledWith('E:\\');
});

test('完成卡：本地文件夹只有一步；没有输出目录时不显示打开文件夹', () => {
  seed(FRESH, { mode: 'local', result: { ok: true, job: 'patch' } });
  mount();
  expect(steps().map(s => s.label)).toEqual(['已写入 3 项功能（v2.1.0）']);
  expect(screen.getByText('把生成的 Z30 文件夹复制到存储卡根目录，重启相机。')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '打开文件夹' })).toBeNull();
});

test('检测卡期间：主按钮禁用显示「检测中…」，不显示误导性原因', () => {
  seed(FRESH);
  act(() => { targetStore.setState(s => ({ ...s, cardBusy: true })); });
  mount();
  expect(mainButton().disabled).toBe(true);
  expect(mainButton().textContent).toBe('检测中…');
  expect(screen.queryByText('请先选择存储卡或文件夹')).toBeNull();
});

test('构建进行中：主按钮禁用并显示构建中文案', () => {
  seed(FRESH);
  act(() => { appStore.setState(s => ({ ...s, running: true })); });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn(async (): Promise<ContinueOutcome> => 'write')} onOpenFolder={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '正在构建…' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
});

test('前置未就绪：代码版本未就绪时按钮禁用并显示原因', () => {
  seed(FRESH, { ready: false });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn(async (): Promise<ContinueOutcome> => 'write')} onOpenFolder={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '开始：生成加载器' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(screen.getByText('代码版本尚未就绪')).toBeTruthy();
});

test('前置未就绪：固件来源未通过校验时按钮禁用并显示原因', () => {
  seed(FRESH);
  act(() => {
    targetStore.setState(s => ({ ...s, srcState: 'bad' }));
  });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn(async (): Promise<ContinueOutcome> => 'write')} onOpenFolder={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '开始：生成加载器' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(screen.getByText('请先完成第 1 步')).toBeTruthy();
});

test('前置未就绪：未选卡时按钮禁用并显示原因', () => {
  seed(FRESH, { mode: null });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn(async (): Promise<ContinueOutcome> => 'write')} onOpenFolder={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '开始：生成加载器' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(screen.getByText('请先选择存储卡或文件夹')).toBeTruthy();
});
