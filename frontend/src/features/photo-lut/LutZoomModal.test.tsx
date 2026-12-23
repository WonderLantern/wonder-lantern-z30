// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutZoomModal 行为测试（原型 lut-layout-v2 的放大弹窗）：标题含焦点名、
   上一个/下一个在弹窗头行、方向键切换、对比视图角标、完成关闭。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setLang } from '../../i18n/i18n';
import type { PixSrc, PvGrid } from '../preview/pv';
import { gridKey } from './useLutPreview';
import type { LutPreviewData, LutPreviewFocus } from './useLutPreview';
import { LutZoomModal } from './LutZoomModal';

const ITEMS: LutPreviewFocus[] = [
  { kind: 'builtin', ref: 'p1', name: '预设1' },
  { kind: 'builtin', ref: 'p2', name: '预设2' },
];
const photo: PixSrc = { w: 8, h: 6, data: new Uint8ClampedArray(8 * 6 * 4) };
const GRID: PvGrid = { grid: new Float32Array(2 * 2 * 2 * 3).fill(1), n: 2 };

function basePreview(grids: LutPreviewData['grids'] = new Map()): LutPreviewData & { loadOwn: (file: File) => void } {
  return {
    photo,
    small: { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) },
    ownBad: false,
    grids,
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

test('弹窗标题含焦点名，上一个/下一个在头行并触发 onMove(-1)/(+1)', () => {
  const props = baseProps();
  render(<LutZoomModal {...props} />);
  const head = document.querySelector('.modal-head');
  expect(head).toBeTruthy();
  expect(head?.textContent).toContain('预览：预设1');
  // 原型：翻看按钮在头行（标题与关闭钮之间），不占对比图上方的一整行
  const prev = screen.getByText('‹ 上一个');
  const next = screen.getByText('下一个 ›');
  expect(prev.closest('.modal-head')).toBe(head);
  expect(next.closest('.modal-head')).toBe(head);
  fireEvent.click(prev);
  expect(props.onMove).toHaveBeenLastCalledWith(-1);
  fireEvent.click(next);
  expect(props.onMove).toHaveBeenLastCalledWith(1);
  expect(props.onClose).not.toHaveBeenCalled();
});

test('有网格时对比视图带原片/名称角标；底部行保留提示、换照片与完成', () => {
  const props = baseProps();
  props.preview = basePreview(new Map([[gridKey(ITEMS[0]), GRID]]));
  render(<LutZoomModal {...props} />);
  expect(document.querySelectorAll('.modal-content .cmp')).toHaveLength(1);
  expect(document.querySelector('.cmp > .cmp-tag.l')?.textContent).toBe('原图');
  expect(document.querySelector('.cmp > .cmp-tag.r')?.textContent).toBe('预设1');
  expect(screen.getByText('← 原片 · 拖动分割线对比 · 方向键左右切换')).toBeTruthy();
  expect(screen.getByText('换一张自己的照片')).toBeTruthy();
  expect(screen.getByText('完成')).toBeTruthy();
});

test('无网格时是单图帧，没有对比滑条', () => {
  render(<LutZoomModal {...baseProps()} />);
  expect(document.querySelector('.modal-content .pv-frame > canvas')).toBeTruthy();
  expect(document.querySelectorAll('.modal-content .cmp')).toHaveLength(0);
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
