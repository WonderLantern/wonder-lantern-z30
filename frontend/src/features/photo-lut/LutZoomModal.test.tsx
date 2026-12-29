// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutZoomModal 行为测试（原型 lut-layout-v2 的放大弹窗）：标题含焦点名、
   上一个/下一个在弹窗头行、方向键切换、对比视图左滤镜右原片、强度行与卡片
   共享同一状态、弹窗随视口加宽（wide）、完成关闭。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setLang } from '../../i18n/i18n';
import type { PixSrc, PvGrid } from '../preview/pv';
import { gridKey } from './useLutPreview';
import type { LutPreviewData, LutPreviewFocus } from './useLutPreview';
import { LutZoomModal, type LutZoomModalProps } from './LutZoomModal';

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
    samples: [],
    photoSource: null,
    grids,
    gridKey,
    loadOwn: vi.fn(),
  };
}

function baseProps(): LutZoomModalProps {
  return {
    items: ITEMS,
    focus: ITEMS[0],
    preview: basePreview(),
    strength: 1,
    onStrengthChange: vi.fn(),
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

test('有网格时对比视图左滤镜右原片（左角标名称、右角标原图）；底部行保留提示、换照片与完成', () => {
  const props = baseProps();
  props.preview = basePreview(new Map([[gridKey(ITEMS[0]), GRID]]));
  render(<LutZoomModal {...props} />);
  expect(document.querySelectorAll('.modal-content .cmp')).toHaveLength(1);
  expect(document.querySelector('.cmp > .cmp-tag.l')?.textContent).toBe('预设1');
  expect(document.querySelector('.cmp > .cmp-tag.r')?.textContent).toBe('原图');
  expect(screen.getByText('← 原片 · 拖动分割线对比 · 方向键左右切换')).toBeTruthy();
  expect(screen.getByText('换一张自己的照片')).toBeTruthy();
  expect(screen.getByText('完成')).toBeTruthy();
});

test('弹窗内强度行与卡片共享状态：点击 50% 回传小数', () => {
  const props = baseProps();
  props.preview = basePreview(new Map([[gridKey(ITEMS[0]), GRID]]));
  render(<LutZoomModal {...props} />);
  // radix portal 到 body：弹窗内容不在 container 里，从 document 查
  const row = document.querySelector('.modal-content .pv-srow') as HTMLElement;
  expect(row).toBeTruthy();
  const segs = [...row.querySelectorAll('button.seg')];
  expect(segs.map(s => s.textContent)).toEqual(['25%', '50%', '75%', '100%']);
  expect(segs[3]?.classList.contains('on')).toBe(true);
  fireEvent.click(segs[1] as HTMLElement);
  expect(props.onStrengthChange).toHaveBeenCalledWith(0.5);
  expect(document.querySelector('.modal-content')?.classList.contains('wide')).toBe(true);
});

test('无网格时是单图帧，没有对比滑条与强度行', () => {
  render(<LutZoomModal {...baseProps()} />);
  expect(document.querySelector('.modal-content .pv-frame > canvas')).toBeTruthy();
  expect(document.querySelectorAll('.modal-content .cmp')).toHaveLength(0);
  expect(document.querySelectorAll('.modal-content .pv-srow')).toHaveLength(0);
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

test('方向键落在对比滑条手柄上只动滑条，不再叠加触发翻看（一次按键恰一个动作）', () => {
  const props = baseProps();
  props.preview = basePreview(new Map([[gridKey(ITEMS[0]), GRID]]));
  render(<LutZoomModal {...props} />);
  const handle = document.querySelector('.cmp-handle') as HTMLElement;
  handle.focus();
  // 手柄上的方向键：滑条移动 2%，不再冒泡到 document 的翻看监听
  fireEvent.keyDown(handle, { key: 'ArrowRight' });
  expect(handle.getAttribute('aria-valuenow')).toBe('52');
  expect(props.onMove).not.toHaveBeenCalled();
  // 手柄之外的方向键仍翻看（弹窗级监听保留）
  fireEvent.keyDown(document, { key: 'ArrowRight' });
  expect(props.onMove).toHaveBeenCalledTimes(1);
});

test('完成按钮触发 onClose', () => {
  const props = baseProps();
  render(<LutZoomModal {...props} />);
  fireEvent.click(screen.getByText('完成'));
  expect(props.onClose).toHaveBeenCalledTimes(1);
});

test('头行翻看按钮之间显示翻页统计（当前序号 / 总数），随焦点更新，aria 读法参数化', () => {
  const props = baseProps();
  props.focus = ITEMS[1] ?? null;
  const { rerender } = render(<LutZoomModal {...props} />);
  const page = document.querySelector('.modal-head .pv-page') as HTMLElement;
  expect(page.textContent).toBe('2 / 2');
  expect(page.getAttribute('aria-label')).toBe('第 2 个，共 2 个');
  // 翻页器形态：统计夹在「上一个」与「下一个」之间
  const head = document.querySelector('.modal-head') as HTMLElement;
  const order = [...head.children].map(c => c.textContent ?? '');
  const prevAt = order.findIndex(s => s.includes('上一个'));
  const pageAt = order.findIndex(s => s.includes('/'));
  const nextAt = order.findIndex(s => s.includes('下一个'));
  expect(prevAt).toBeLessThan(pageAt);
  expect(pageAt).toBeLessThan(nextAt);
  // 父层切换焦点（受控）后统计跟随
  props.focus = ITEMS[0] ?? null;
  rerender(<LutZoomModal {...props} />);
  expect((document.querySelector('.modal-head .pv-page') as HTMLElement).textContent).toBe('1 / 2');
  // 焦点不在列表里（异常态）：不渲染统计
  props.focus = { kind: 'builtin', ref: 'nope', name: '不存在' };
  rerender(<LutZoomModal {...props} />);
  expect(document.querySelector('.modal-head .pv-page')).toBeNull();
});
