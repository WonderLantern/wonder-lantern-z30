// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutZoomModal 行为测试：标题含焦点名、上一个/下一个/方向键切换、
   完成关闭、Esc 不重复监听（Modal 自带关闭）。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { gridKey } from './useLutPreview';
import type { LutPreviewData, LutPreviewFocus } from './useLutPreview';
import { LutZoomModal } from './LutZoomModal';

const ITEMS: LutPreviewFocus[] = [
  { kind: 'builtin', ref: 'p1', name: '预设1' },
  { kind: 'builtin', ref: 'p2', name: '预设2' },
];
const photo: PixSrc = { w: 8, h: 6, data: new Uint8ClampedArray(8 * 6 * 4) };

function basePreview(): LutPreviewData & { loadOwn: (file: File) => void } {
  return {
    photo,
    small: { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) },
    ownBad: false,
    grids: new Map(),
    gridKey,
    loadOwn: vi.fn(),
  };
}

function baseProps() {
  return {
    items: ITEMS,
    focus: ITEMS[0],
    preview: basePreview(),
    onMove: vi.fn(),
    onClose: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('弹窗标题含焦点名，上一个/下一个触发 onMove(-1)/(+1)', () => {
  const props = baseProps();
  render(<LutZoomModal {...props} />);
  expect(screen.getByText('预览：预设1')).toBeTruthy();
  fireEvent.click(screen.getByText('‹ 上一个'));
  expect(props.onMove).toHaveBeenLastCalledWith(-1);
  fireEvent.click(screen.getByText('下一个 ›'));
  expect(props.onMove).toHaveBeenLastCalledWith(1);
  expect(props.onClose).not.toHaveBeenCalled();
});

test('方向键左右触发 onMove，Esc 交给 Modal 自带行为', () => {
  const props = baseProps();
  render(<LutZoomModal {...props} />);
  fireEvent.keyDown(document, { key: 'ArrowRight' });
  fireEvent.keyDown(document, { key: 'ArrowLeft' });
  expect(props.onMove).toHaveBeenNthCalledWith(1, 1);
  expect(props.onMove).toHaveBeenNthCalledWith(2, -1);
  // Esc：radix portal 下 Modal 自带关闭，本组件不重复监听——仅验证无崩溃
  expect(() => fireEvent.keyDown(document, { key: 'Escape' })).not.toThrow();
});

test('完成按钮触发 onClose', () => {
  const props = baseProps();
  render(<LutZoomModal {...props} />);
  fireEvent.click(screen.getByText('完成'));
  expect(props.onClose).toHaveBeenCalledTimes(1);
});
