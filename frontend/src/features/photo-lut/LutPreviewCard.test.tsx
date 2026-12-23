// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutPreviewCard 行为测试（原型 lut-layout-v2 的预览卡）：卡片头行（标题 +
   说明 + 放大按钮）、对比视图（3:2 帧 + 原片/名称角标）、无网格时的单图帧、
   空态、换照片 file input、ownBad 提示。 */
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

test('头行是卡片头（标题 + 说明 + 放大按钮），不再是浏览器默认 h2', () => {
  const { container } = render(<LutPreviewCard focus={FOCUS} preview={basePreview()} busy={false} onZoom={vi.fn()} />);
  const head = container.querySelector('.panel.pv .lut-ch');
  expect(head).toBeTruthy();
  expect(head?.querySelector('b')?.textContent).toBe('效果预览');
  expect(head?.querySelector('.note')?.textContent).toBe('成片效果');
  expect(head?.querySelector('button.btn.sm')?.textContent).toBe('放大');
  expect(container.querySelector('h2')).toBeNull();
});

test('有网格时：对比滑条 + 原片/名称角标；照片名行 = 名称 + 换照片链接', () => {
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  const { container } = render(<LutPreviewCard focus={FOCUS} preview={preview} busy={false} onZoom={vi.fn()} />);
  expect(screen.getByText('放大')).toBeTruthy();
  // 对比滑条在 3:2 帧里：左右两层画布；角标是滑条的直接子元素（不被右层裁切）
  expect(container.querySelectorAll('.cmp')).toHaveLength(1);
  expect(container.querySelectorAll('.cmp-left canvas, .cmp-right canvas')).toHaveLength(2);
  // 滑条包在居中区里（.pv-cwrap 吃掉卡内剩余高度，帧在其中保持 3:2 居中）
  expect(container.querySelectorAll('.panel.pv > .pv-cwrap')).toHaveLength(1);
  expect(container.querySelector('.pv-cwrap > .cmp')).not.toBeNull();
  expect(container.querySelector('.cmp > .cmp-tag.l')?.textContent).toBe('原图');
  expect(container.querySelector('.cmp > .cmp-tag.r')?.textContent).toBe('预设1');
  // 有对比滑条时不再出现单图帧，「选择后显示效果」空态文案不显示
  expect(container.querySelector('.pv-frame')).toBeNull();
  expect(screen.queryByText('选择后显示效果')).toBeNull();
  // 照片名行（原型 .wl-pmeta）：名称在左、「换一张自己的照片 ›」链接靠右，不单占一行按钮
  //（预览卡要和选 LUT 卡等高，真机视口只有 761px 高，多一行按钮整页就放不下）
  const meta = container.querySelector('.pv-pmeta') as HTMLElement;
  expect(meta.querySelector('b')?.textContent).toBe('预设1');
  expect(meta.querySelector('button.pv-own')?.textContent).toBe('换一张自己的照片 ›');
  expect(container.querySelector('.panel.pv .pv-prow')).toBeNull();
  // 渲染说明不与名称挤同一行，并入卡片底部的说明行
  expect(meta.textContent).not.toContain('按相机成片算法渲染');
  expect(container.querySelector('.panel.pv .faint')?.textContent).toContain('按相机成片算法渲染');
});

test('点「换一张自己的照片」打开文件选择；选中图片后交给 loadOwn', () => {
  const preview = basePreview();
  const { container } = render(<LutPreviewCard focus={FOCUS} preview={preview} busy={false} onZoom={vi.fn()} />);
  const input = document.querySelector('.panel.pv input[type="file"]') as HTMLInputElement;
  expect(input.hidden).toBe(true);
  const openPicker = vi.spyOn(input, 'click');
  fireEvent.click(container.querySelector('.pv-own') as HTMLElement);
  expect(openPicker).toHaveBeenCalledTimes(1);
  expect(preview.loadOwn).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { files: [new File(['x'], 'a.jpg', { type: 'image/jpeg' })] } });
  expect(preview.loadOwn).toHaveBeenCalledTimes(1);
});

test('无网格时：单图帧显示原片，没有对比滑条与角标', () => {
  const { container } = render(<LutPreviewCard focus={FOCUS} preview={basePreview()} busy={false} onZoom={vi.fn()} />);
  expect(container.querySelector('.pv-frame > canvas')).toBeTruthy();
  expect(container.querySelectorAll('.cmp')).toHaveLength(0);
  expect(container.querySelectorAll('.cmp-tag')).toHaveLength(0);
  expect(screen.getByText('选择后显示效果')).toBeTruthy();
});

test('无焦点时显示空态文案且不显示名称', () => {
  const preview = basePreview();
  const { container } = render(<LutPreviewCard focus={null} preview={preview} busy={false} onZoom={vi.fn()} />);
  expect(screen.getByText('选择后显示效果')).toBeTruthy();
  expect(container.querySelector('.pv-pmeta b')?.textContent).toBe('');
  expect(container.querySelectorAll('.cmp')).toHaveLength(0);
  expect(container.querySelector('.pv-frame canvas')).toBeTruthy();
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
