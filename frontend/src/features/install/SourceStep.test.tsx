// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* SourceStep tests: the firmware-download entry shows on bad/missing source
   states and opens the per-language Nikon download-center page (Task 9). */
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

test('固件下载：bad/missing 态显示官网入口与摆放说明，中文界面打开中文页', () => {
  seedSource('missing');
  const bridge = stubBridge();
  render(<SourceStep bridge={bridge} />);
  expect(screen.getByText('下载后放到程序旁边（同一文件夹）会自动识别')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '前往尼康官网下载固件' }));
  expect(bridge.open_url).toHaveBeenCalledWith('https://downloadcenter.nikonimglib.com/zh-cn/');
  // 校验失败（bad）同样给出入口。
  cleanup();
  seedSource('bad');
  render(<SourceStep bridge={stubBridge()} />);
  expect(screen.getByRole('button', { name: '前往尼康官网下载固件' })).toBeTruthy();
});

test('固件下载：英文界面打开英文页', () => {
  seedSource('missing');
  setLang('en');
  const bridge = stubBridge();
  render(<SourceStep bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: "Download firmware from Nikon's website" }));
  expect(bridge.open_url).toHaveBeenCalledWith('https://downloadcenter.nikonimglib.com/en/');
});

test('固件下载：固件校验通过后不显示下载入口', () => {
  seedSource('ok');
  render(<SourceStep bridge={stubBridge()} />);
  expect(screen.queryByRole('button', { name: '前往尼康官网下载固件' })).toBeNull();
});
