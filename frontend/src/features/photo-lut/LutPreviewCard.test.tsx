// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutPreviewCard 行为测试：焦点名称与渲染说明、空态、放大回调、
   换照片 file input、ownBad 提示。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setLang } from '../../i18n/i18n';
import type { PixSrc, PvGrid } from '../preview/pv';
import { gridKey } from './useLutPreview';
import type { LutPreviewData, LutPreviewFocus } from './useLutPreview';
import { LutPreviewCard } from './LutPreviewCard';

const FOCUS: LutPreviewFocus = { kind: 'builtin', ref: 'p1', name: '预设1' };
const photo: PixSrc = { w: 8, h: 6, data: new Uint8ClampedArray(8 * 6 * 4) };
const GRID: PvGrid = { grid: new Float32Array(2 * 2 * 2 * 3).fill(1), n: 2 };

function basePreview(overrides?: Partial<LutPreviewData>): LutPreviewData & { loadOwn: (file: File) => void } {
  return {
    photo,
    small: { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) },
    ownBad: false,
    grids: new Map(),
    gridKey,
    loadOwn: vi.fn(),
    ...overrides,
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('有焦点时显示名称、按相机成片算法渲染与放大按钮', () => {
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  const { container } = render(<LutPreviewCard focus={FOCUS} preview={preview} busy={false} onZoom={vi.fn()} />);
  expect(screen.getAllByText('预设1').length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText('按相机成片算法渲染')).toBeTruthy();
  expect(screen.getByText('放大')).toBeTruthy();
  expect(container.querySelector('.pv-pmeta b')?.textContent).toBe('预设1');
  // 有网格时走 CompareSlider 双画布
  expect(container.querySelectorAll('.cmp')).toHaveLength(1);
  expect(container.querySelectorAll('canvas')).toHaveLength(2);
});

test('无焦点时显示空态文案且不显示名称', () => {
  const preview = basePreview();
  const { container } = render(<LutPreviewCard focus={null} preview={preview} busy={false} onZoom={vi.fn()} />);
  expect(screen.getByText('选择后显示效果')).toBeTruthy();
  expect(container.querySelector('.pv-pmeta b')?.textContent).toBe('');
  expect(container.querySelectorAll('.cmp')).toHaveLength(0);
  expect(container.querySelector('canvas')).toBeTruthy();
});

test('放大按钮触发 onZoom；隐藏 file input 存在且接受图片', () => {
  const preview = basePreview();
  const onZoom = vi.fn();
  render(<LutPreviewCard focus={FOCUS} preview={preview} busy={false} onZoom={onZoom} />);
  fireEvent.click(screen.getByText('放大'));
  expect(onZoom).toHaveBeenCalledTimes(1);
  const input = document.querySelector('input[type="file"]');
  expect(input?.getAttribute('accept')).toBe('image/*');
  expect(preview.loadOwn).not.toHaveBeenCalled();
});

test('ownBad 时显示无法打开这张照片且预览保留', () => {
  const preview = basePreview({ ownBad: true });
  const { container } = render(<LutPreviewCard focus={FOCUS} preview={preview} busy={false} onZoom={vi.fn()} />);
  expect(screen.getByText('无法打开这张照片')).toBeTruthy();
  expect(container.querySelector('canvas')).toBeTruthy();
});
