// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* SourceStep tests: the firmware-download entry is always visible (empty
   state included) and opens the per-language Nikon Z30 C 1.20 firmware page
   directly. */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { SourceStep } from './SourceStep';
import { initialTargetState, targetStore } from '../../state/targetStore';
import { setLang } from '../../i18n/i18n';
import type { BuilderBridge } from '../../bridge/api';

function stubBridge(): BuilderBridge {
  return {
    choose_source: vi.fn(async () => null),
    open_url: vi.fn(async () => null),
  } as unknown as BuilderBridge;
}

function seedSource(state: 'ok' | 'bad' | 'missing'): void {
  targetStore.setState(() => ({
    ...initialTargetState(),
    source: 'C:/WL/Z_30_0120.bin',
    srcState: state,
  }));
}

afterEach(() => {
  cleanup();
  setLang('zh');
  targetStore.setState(() => initialTargetState());
});

test('固件下载：官网入口常驻（空态即可见），中文界面打开尼康 1.20 固件直达页', () => {
  const bridge = stubBridge();
  render(<SourceStep bridge={bridge} />);
  expect(screen.getByText('放到程序旁（同一文件夹）会自动识别，或点上方按钮手动选择')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '前往尼康官网下载固件' }));
  expect(bridge.open_url).toHaveBeenCalledWith('https://downloadcenter.nikonimglib.com/zh-cn/download/fw/556.html');
});

test('固件下载：英文界面打开英文直达页', () => {
  setLang('en');
  const bridge = stubBridge();
  render(<SourceStep bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: "Download firmware from Nikon's website" }));
  expect(bridge.open_url).toHaveBeenCalledWith('https://downloadcenter.nikonimglib.com/en/download/fw/556.html');
});

test('固件下载：校验通过后入口仍在，校验失败同样可见', () => {
  seedSource('ok');
  render(<SourceStep bridge={stubBridge()} />);
  expect(screen.getByRole('button', { name: '前往尼康官网下载固件' })).toBeTruthy();
  cleanup();
  seedSource('bad');
  render(<SourceStep bridge={stubBridge()} />);
  expect(screen.getByRole('button', { name: '前往尼康官网下载固件' })).toBeTruthy();
});
