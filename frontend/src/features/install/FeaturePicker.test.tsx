// SPDX-License-Identifier: MIT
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
    customOpen: false,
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
