// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* FeaturePicker tests: the fixed description panel below the feature list
   shows the everything blurb by default and follows hover/click on a preset
   (Task 9). */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import { FeaturePicker } from './FeaturePicker';
import { appStore, initialAppState } from '../../state/appStore';
import { setLang } from '../../i18n/i18n';
import type { FeatureInfo } from '../../bridge/types';

const DESCS: FeatureInfo = {
  presets: ['full', 'liveview-dual', 'm900'],
  full: ['liveview-dual', 'm900'],
  titles: { zh: { full: '全部功能', 'liveview-dual': '直方图＋水平仪', m900: 'M 档 900 秒' }, en: {} },
  labels: { zh: { full: '总说明文字', m900: 'M 档曝光说明' }, en: {} },
  mods: [],
};

function seedPicker(): void {
  appStore.setState(() => ({
    ...initialAppState(),
    info: DESCS,
    states: { full: true },
  }));
}

afterEach(() => {
  cleanup();
  setLang('zh');
  appStore.setState(() => initialAppState());
});

test('功能说明：默认显示全部功能的总说明', () => {
  seedPicker();
  render(<FeaturePicker />);
  expect(screen.getByText('总说明文字')).toBeTruthy();
});

test('功能说明：悬停预设后说明面板切换为该功能描述', () => {
  seedPicker();
  render(<FeaturePicker />);
  fireEvent.click(screen.getByRole('button', { name: '自定义' }));
  fireEvent.mouseEnter(screen.getByRole('button', { name: 'M 档 900 秒' }));
  expect(screen.getByText('M 档曝光说明')).toBeTruthy();
  expect(screen.queryByText('总说明文字')).toBeNull();
});

test('分段开关：满选时「全部功能（推荐）」亮，胶囊全部点亮并常显', () => {
  seedPicker();
  render(<FeaturePicker />);
  expect(screen.getByRole('button', { name: '全部功能（推荐）' }).className).toContain('on');
  expect(screen.getByRole('button', { name: '自定义' }).className).not.toContain('on');
  for (const n of ['直方图＋水平仪', 'M 档 900 秒']) {
    const chip = screen.getByRole('button', { name: n }).className;
    expect(chip).toContain('on');
    expect(chip).not.toContain('off');
  }
});

test('点「自定义」：满选展开成逐项全开；点回「全部功能（推荐）」恢复满选', () => {
  seedPicker();
  render(<FeaturePicker />);
  fireEvent.click(screen.getByRole('button', { name: '自定义' }));
  expect(appStore.getState().states).toEqual({ 'liveview-dual': true, m900: true });
  expect(screen.getByRole('button', { name: '自定义' }).className).toContain('on');
  fireEvent.click(screen.getByRole('button', { name: '全部功能（推荐）' }));
  expect(appStore.getState().states).toEqual({ full: true });
});

test('满选时点一个胶囊：进入自定义并关掉这一项；自定义下未选的胶囊是 off', () => {
  seedPicker();
  render(<FeaturePicker />);
  fireEvent.click(screen.getByRole('button', { name: 'M 档 900 秒' }));
  expect(appStore.getState().states).toEqual({ 'liveview-dual': true, m900: false });
  expect(screen.getByRole('button', { name: 'M 档 900 秒' }).className).toContain('off');
  fireEvent.click(screen.getByRole('button', { name: 'M 档 900 秒' }));
  expect(appStore.getState().states.m900).toBe(true);
});

test('改动功能选择会收起右栏的完成卡', () => {
  seedPicker();
  appStore.setState(s => ({ ...s, result: { ok: true, job: 'patch' } }));
  render(<FeaturePicker />);
  fireEvent.click(screen.getByRole('button', { name: 'M 档 900 秒' }));
  expect(appStore.getState().result).toBeNull();
});

test('点已亮的「全部功能（推荐）」：状态不动，完成卡保留', () => {
  seedPicker();
  appStore.setState(s => ({ ...s, result: { ok: true, job: 'patch' } }));
  render(<FeaturePicker />);
  fireEvent.click(screen.getByRole('button', { name: '全部功能（推荐）' }));
  expect(appStore.getState().result).not.toBeNull();
  expect(appStore.getState().states).toEqual({ full: true });
});

test('说明面板：标题跟随所指功能，键盘聚焦同样切换', () => {
  seedPicker();
  render(<FeaturePicker />);
  expect(document.querySelector('.wl-desc b')?.textContent).toBe('全部功能');
  fireEvent.focus(screen.getByRole('button', { name: 'M 档 900 秒' }));
  expect(document.querySelector('.wl-desc b')?.textContent).toBe('M 档 900 秒');
  expect(screen.getByText('M 档曝光说明')).toBeTruthy();
});
