// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页右侧摘要面板（Task 6）：五相位的主按钮与卡上现状/本次操作行、
   时刻②的确认模态、版本占位替换、前置未就绪时的禁用与原因。 */
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { CardInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState } from '../../state/appStore';
import { initialTargetState, targetStore } from '../../state/targetStore';
import { ActionPanel } from './ActionPanel';

const SHA = 'a'.repeat(40);
const SEL = { kind: 'release', name: 'v2.1.0', sha: SHA };

// 五相位各用一张卡（installPhaseOf 的真值表已在 target.test.ts 钉死）。
const FRESH: CardInfo = { ok: true, source: 'none' };
const AWAIT: CardInfo = { ok: true, source: 'WL-LOADER.JSON' };
const PATCH_FIRST: CardInfo = { ok: true, source: 'WL.LOG', last_load_status: 0, has_patch: false };
const PATCH_UPDATE: CardInfo = { ok: true, source: 'WL.LOG', last_load_status: 0, has_patch: true };
const MISMATCH: CardInfo = { ok: true, status: 'mismatch' };

/** 版本就绪、卡已选中（门禁放行）的基础场景；卡信息按相位给定。 */
function seed(card: CardInfo, opts: { ready?: boolean; selected?: boolean } = {}): void {
  const ready = opts.ready ?? true;
  const selected = opts.selected ?? true;
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    vstat: ready
      ? { state: 'ready', sel: SEL, methods: ['inspect_card', 'build'] }
      : { state: 'idle', sel: null },
  }));
  targetStore.setState(() => ({
    ...initialTargetState(),
    versionReady: ready,
    srcState: 'ok',
    mode: selected ? 'drive' : null,
    path: selected ? 'E:\\' : '',
    card: selected ? card : null,
  }));
  setLang('zh');
}

afterEach(() => {
  cleanup();
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
});

/** 现状行是「标签 + 值」两个节点，按标签定位所在行。 */
function rowOf(label: string): HTMLElement {
  return screen.getByText(label).parentElement as HTMLElement;
}

test('标题与两个小节存在，五相位给出对应的卡上现状与本次操作', () => {
  const cases = [
    { card: FRESH, loader: '未安装', feat: '未安装', action: '将下载并生成加载器固件，写入存储卡' },
    { card: AWAIT, loader: '固件已生成，相机还没更新', feat: '未安装', action: '将存储卡插回相机完成更新' },
    { card: PATCH_FIRST, loader: '已在相机里运行', feat: '未安装', action: '将把所选功能写入存储卡' },
    { card: PATCH_UPDATE, loader: '已在相机里运行', feat: '已安装', action: '将把功能更新到 v2.1.0' },
    { card: MISMATCH, loader: '与本次构建的版本不符', feat: '未安装', action: '将重新生成加载器固件以匹配当前版本' },
  ];
  let first = true;
  for (const c of cases) {
    seed(c.card);
    render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn()} />);
    expect(screen.getByText('本次会做什么')).toBeTruthy();
    expect(screen.getByText('卡上现状')).toBeTruthy();
    expect(screen.getByText('本次操作')).toBeTruthy();
    expect(within(rowOf('加载器')).getByText(c.loader)).toBeTruthy();
    expect(within(rowOf('功能')).getByText(c.feat)).toBeTruthy();
    expect(screen.getByText(c.action)).toBeTruthy();
    if (first) {
      first = false;
      // 现状行不显示功能版本号（后端读不出来），安装行里也不出现。
      expect(screen.queryByText(/v0\.\d/)).toBeNull();
    }
    cleanup();
  }
});

test('四相位主按钮：文案随相位变，点击回调对应任务', () => {
  const cases = [
    { card: FRESH, btn: '开始：生成加载器', job: 'loader' },
    { card: PATCH_FIRST, btn: '写入功能', job: 'patch' },
    { card: PATCH_UPDATE, btn: '更新功能到 v2.1.0', job: 'patch' },
    { card: MISMATCH, btn: '生成加载器固件', job: 'loader' },
  ] as const;
  for (const c of cases) {
    seed(c.card);
    const onBuild = vi.fn();
    const onContinue = vi.fn();
    render(<ActionPanel onBuild={onBuild} onContinue={onContinue} />);
    const btn = screen.getByRole('button', { name: c.btn });
    expect((btn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(btn);
    expect(onBuild).toHaveBeenCalledWith(c.job);
    expect(onContinue).not.toHaveBeenCalled();
    cleanup();
  }
});

test('时刻②：点「我已在相机里更新，继续」先弹确认模态，「仍然继续」才回调 onContinue', () => {
  seed(AWAIT);
  const onContinue = vi.fn();
  render(<ActionPanel onBuild={vi.fn()} onContinue={onContinue} />);
  fireEvent.click(screen.getByRole('button', { name: '我已在相机里更新，继续' }));
  expect(onContinue).not.toHaveBeenCalled();
  expect(screen.getByText('卡上还没有相机的加载记录')).toBeTruthy();
  expect(screen.getByText('卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '仍然继续' }));
  expect(onContinue).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('仍然继续')).toBeNull();
});

test('时刻②确认可关闭且不触发继续', () => {
  seed(AWAIT);
  const onContinue = vi.fn();
  render(<ActionPanel onBuild={vi.fn()} onContinue={onContinue} />);
  fireEvent.click(screen.getByRole('button', { name: '我已在相机里更新，继续' }));
  fireEvent.click(screen.getByRole('button', { name: '✕' }));
  expect(screen.queryByText('仍然继续')).toBeNull();
  expect(onContinue).not.toHaveBeenCalled();
});

test('前置未就绪：代码版本未就绪时按钮禁用并显示原因', () => {
  seed(FRESH, { ready: false });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '开始：生成加载器' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(screen.getByText('代码版本尚未就绪')).toBeTruthy();
});

test('前置未就绪：固件来源未通过校验时按钮禁用并显示原因', () => {
  seed(FRESH);
  act(() => {
    targetStore.setState(s => ({ ...s, srcState: 'bad' }));
  });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '开始：生成加载器' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(screen.getByText('请先完成第 1 步')).toBeTruthy();
});

test('前置未就绪：未选卡时按钮禁用并显示原因', () => {
  seed(FRESH, { selected: false });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '开始：生成加载器' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(screen.getByText('请先选择存储卡或文件夹')).toBeTruthy();
});

test('构建进行中：主按钮禁用并显示构建中文案', () => {
  seed(FRESH);
  act(() => {
    appStore.setState(s => ({ ...s, running: true }));
  });
  render(<ActionPanel onBuild={vi.fn()} onContinue={vi.fn()} />);
  const btn = screen.getByRole('button', { name: '正在构建…' }) as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
});
