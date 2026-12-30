// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutThumbGrid 行为测试：tile 渲染与左键选入/右键预览回调、角标 = 队列绑定的
   槽位号、无悬浮跟随（预览焦点只由点击/右键设置）、缩略图 canvas 降级、
   query 过滤（中英文名与 title）、滚动区渐隐标记、搜索框不在网格内。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { BuiltinLut } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { LutThumbGrid, type LutThumbGridProps } from './LutThumbGrid';

const LUTS: BuiltinLut[] = [
  { id: 'p1', zh: '电影质感', en: 'Film Look', title: 'film', size: 33 },
  { id: 'p2', zh: '夜景', en: 'Night', title: 'night', size: 33 },
  { id: 'p3', zh: '人像', en: 'Portrait', title: 'portrait', size: 33 },
];

const thumb: PixSrc = { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) };

function baseProps(): LutThumbGridProps {
  return {
    luts: LUTS,
    slotOf: (): number => -1,
    writtenOf: (): number[] => [],
    focusId: '',
    query: '',
    canThumb: false,
    thumbOf: (): PixSrc | null => null,
    onToggle: vi.fn(),
    onFocus: vi.fn(),
    onPreview: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('渲染每个预设为 tile，左键触发 onToggle 与 onFocus', () => {
  const props = baseProps();
  render(<LutThumbGrid {...props} />);
  expect(screen.getAllByRole('button')).toHaveLength(3);
  fireEvent.click(screen.getByText('电影质感'));
  expect(props.onToggle).toHaveBeenCalledWith('p1');
  expect(props.onFocus).toHaveBeenCalledWith('p1');
});

test('队列绑定的 tile 加 on 类与角标，未绑定的没有', () => {
  const props = baseProps();
  const slots = new Map([['p2', 3], ['p1', 4]]);
  props.slotOf = (id: string) => slots.get(id) ?? -1;
  render(<LutThumbGrid {...props} />);
  const tile = (name: string): HTMLElement => screen.getByText(name).closest('button') as HTMLElement;
  expect(tile('夜景').className).toContain('on');
  expect(tile('夜景').querySelector('.lut-badge')?.textContent).toBe('03');
  expect(tile('电影质感').className).toContain('on');
  expect(tile('电影质感').querySelector('.lut-badge')?.textContent).toBe('04');
  // 未选中的 tile 没有 on 类与角标
  expect(tile('人像').className).not.toContain('on');
  expect(tile('人像').querySelector('.lut-badge')).toBeNull();
});

test('焦点 tile 加 lut-focus 类', () => {
  render(<LutThumbGrid {...baseProps()} focusId="p2" />);
  expect(screen.getByText('夜景').closest('button')?.className).toContain('lut-focus');
});

test('已写入 tile：左上角槽位号角标 + 右上角已写入 tag + written 高亮类，点击只切焦点不入队', () => {
  const props = baseProps();
  props.writtenOf = (id: string) => (id === 'p2' ? [2] : []);
  render(<LutThumbGrid {...props} />);
  const tile = (name: string): HTMLElement => screen.getByText(name).closest('button') as HTMLElement;
  expect(tile('夜景').className).toContain('written');
  expect(tile('夜景').className).not.toContain('on');
  const badge = tile('夜景').querySelector('.lut-badge');
  expect(badge?.textContent).toBe('02');
  expect(badge?.getAttribute('title')).toBe('已写入 LUT02');
  const wtag = tile('夜景').querySelector('.lut-wtag');
  expect(wtag?.textContent).toBe('已写入');
  expect(wtag?.getAttribute('title')).toBe('已写入 LUT02');
  fireEvent.click(tile('夜景'));
  expect(props.onFocus).toHaveBeenCalledWith('p2');
  expect(props.onToggle).not.toHaveBeenCalled();
});

test('written 优先于队列角标：两态并存角标显示已写入槽位（非队列槽位）', () => {
  const props = baseProps();
  props.writtenOf = (id: string) => (id === 'p1' ? [1] : []);
  props.slotOf = (id: string) => (id === 'p1' ? 5 : -1);
  render(<LutThumbGrid {...props} />);
  const tile = screen.getByText('电影质感').closest('button') as HTMLElement;
  expect(tile.className).toContain('written');
  expect(tile.querySelector('.lut-badge')?.textContent).toBe('01');
  expect(tile.querySelector('.lut-wtag')).not.toBeNull();
});

test('离散多槽：角标只放首个槽位号，完整槽位串进 title 悬浮', () => {
  const props = baseProps();
  props.writtenOf = (id: string) => (id === 'p3' ? [2, 5, 7] : []);
  render(<LutThumbGrid {...props} />);
  const badge = screen.getByText('人像').closest('button')?.querySelector('.lut-badge');
  expect(badge?.textContent).toBe('02');
  expect(badge?.getAttribute('title')).toBe('已写入 LUT02、LUT05、LUT07');
});

test('np3 皮肤：角标 np3-badge / tag np3-wtag，槽位串用 B 前缀', () => {
  const props = baseProps();
  props.ns = 'np3';
  props.writtenOf = (id: string) => (id === 'p1' ? [3] : []);
  render(<LutThumbGrid {...props} />);
  const tile = screen.getByText('电影质感').closest('button') as HTMLElement;
  expect(tile.querySelector('.np3-badge')?.textContent).toBe('03');
  expect(tile.querySelector('.np3-wtag')?.textContent).toBe('已写入');
  expect(tile.querySelector('.np3-badge')?.getAttribute('title')).toBe('已写入 B03');
});

test('悬停不切预览焦点（误触根源已移除）', () => {
  const props = baseProps();
  render(<LutThumbGrid {...props} />);
  fireEvent.mouseEnter(screen.getByText('夜景'));
  expect(props.onFocus).not.toHaveBeenCalled();
  expect(props.onToggle).not.toHaveBeenCalled();
});

test('右键 = 仅预览：触发 onPreview 与 onFocus，不改选中', () => {
  const props = baseProps();
  render(<LutThumbGrid {...props} />);
  fireEvent.contextMenu(screen.getByText('夜景'));
  expect(props.onPreview).toHaveBeenCalledWith('p2');
  expect(props.onFocus).toHaveBeenCalledWith('p2');
  expect(props.onToggle).not.toHaveBeenCalled();
});

test('canThumb 且 thumbOf 有值时 tile 内有 canvas，否则无 canvas', () => {
  const { container } = render(<LutThumbGrid {...baseProps()} canThumb thumbOf={() => thumb} />);
  expect(container.querySelectorAll('.lut-tile canvas')).toHaveLength(3);
  cleanup();
  const { container: c2 } = render(<LutThumbGrid {...baseProps()} />);
  expect(c2.querySelectorAll('.lut-tile canvas')).toHaveLength(0);
  expect(c2.querySelectorAll('.lut-tile .lut-th')).toHaveLength(3);
});

test('网格在滚动容器内，滚动容器外面包一层渐隐层容器', () => {
  const { container } = render(<LutThumbGrid {...baseProps()} />);
  const wrap = container.querySelector('.lut-scrollwrap');
  expect(wrap).toBeTruthy();
  // 滚动容器（撑满外层）→ 自适应网格（auto-fill，格宽 ~112px 封顶）→ tile；渐隐层是滚动容器的兄弟
  expect(wrap?.querySelector(':scope > .lut-scroll > .lut-grid > .lut-tile')).toBeTruthy();
  expect(wrap?.querySelectorAll(':scope > .lut-fade')).toHaveLength(2);
});

test('网格内不含搜索框（搜索框在卡片头行，由页面渲染）', () => {
  const { container } = render(<LutThumbGrid {...baseProps()} />);
  expect(container.querySelector('input')).toBeNull();
});

test('query 过滤中英文名与 title（首尾空白忽略），无结果显示空态文案', () => {
  const one = (query: string): number => {
    const { container } = render(<LutThumbGrid {...baseProps()} query={query} />);
    const n = container.querySelectorAll('.lut-tile').length;
    cleanup();
    return n;
  };
  expect(one(' night ')).toBe(1);
  expect(one('film')).toBe(1);
  expect(one('PORTRAIT')).toBe(1);
  expect(one('人像')).toBe(1);
  const { container } = render(<LutThumbGrid {...baseProps()} query="zzz" />);
  expect(container.querySelectorAll('.lut-tile')).toHaveLength(0);
  expect(screen.getByText('没有匹配的预设')).toBeTruthy();
});

test('滚动区有未显示内容时标记底部渐隐；滚到底后改标顶部渐隐', () => {
  const { container } = render(<LutThumbGrid {...baseProps()} />);
  const wrap = container.querySelector('.lut-scrollwrap') as HTMLElement;
  const sc = container.querySelector('.lut-scroll') as HTMLElement;
  // 内容放得下：两侧都不渐隐
  expect(wrap.dataset.moreBottom).toBe('0');
  expect(wrap.dataset.moreTop).toBe('0');
  Object.defineProperty(sc, 'scrollHeight', { value: 500, configurable: true });
  Object.defineProperty(sc, 'clientHeight', { value: 200, configurable: true });
  Object.defineProperty(sc, 'scrollTop', { value: 0, configurable: true });
  fireEvent.scroll(sc);
  expect(wrap.dataset.moreBottom).toBe('1');
  expect(wrap.dataset.moreTop).toBe('0');
  Object.defineProperty(sc, 'scrollTop', { value: 300, configurable: true });
  fireEvent.scroll(sc);
  expect(wrap.dataset.moreBottom).toBe('0');
  expect(wrap.dataset.moreTop).toBe('1');
});
