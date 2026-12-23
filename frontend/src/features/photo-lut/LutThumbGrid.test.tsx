// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutThumbGrid 行为测试：tile 渲染与点选/hover 回调、角标 = 将写入的槽位号、
   缩略图 canvas 降级、query 过滤（中英文名与 title）、滚动区渐隐标记、
   搜索框不在网格内（搜索框在卡片头行，由页面渲染）。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { BuiltinLut } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { LutThumbGrid } from './LutThumbGrid';

const LUTS: BuiltinLut[] = [
  { id: 'p1', zh: '电影质感', en: 'Film Look', title: 'film', size: 33 },
  { id: 'p2', zh: '夜景', en: 'Night', title: 'night', size: 33 },
  { id: 'p3', zh: '人像', en: 'Portrait', title: 'portrait', size: 33 },
];

const thumb: PixSrc = { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) };

function baseProps() {
  return {
    luts: LUTS,
    picked: [] as readonly string[],
    focusId: '',
    startSlot: 1,
    query: '',
    canThumb: false,
    thumbOf: (): PixSrc | null => null,
    busy: false,
    onToggle: vi.fn(),
    onFocus: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('渲染每个预设为 tile，点击触发 onToggle 与 onFocus', () => {
  const props = baseProps();
  render(<LutThumbGrid {...props} />);
  expect(screen.getAllByRole('button')).toHaveLength(3);
  fireEvent.click(screen.getByText('电影质感'));
  expect(props.onToggle).toHaveBeenCalledWith('p1');
  expect(props.onFocus).toHaveBeenCalledWith('p1');
});

test('选中 tile 加 on 类，焦点 tile 加 lut-focus 类', () => {
  render(<LutThumbGrid {...baseProps()} picked={['p2']} focusId="p2" />);
  const tile = screen.getByText('夜景').closest('button');
  expect(tile?.className).toContain('on');
  expect(tile?.className).toContain('lut-focus');
  expect(screen.getByText('电影质感').closest('button')?.className).not.toContain('on');
});

test('角标显示该预设将写入的槽位号（起始槽位 + 选中顺序）', () => {
  render(<LutThumbGrid {...baseProps()} picked={['p2', 'p1']} startSlot={3} />);
  const badge = (name: string): string | null | undefined =>
    screen.getByText(name).closest('button')?.querySelector('.lut-badge')?.textContent;
  expect(badge('夜景')).toBe('03');
  expect(badge('电影质感')).toBe('04');
  // 未选中的 tile 没有角标
  expect(badge('人像')).toBeUndefined();
});

test('hover tile 触发 onFocus 且不影响选中', () => {
  const props = baseProps();
  props.picked = ['p1'];
  render(<LutThumbGrid {...props} />);
  fireEvent.mouseEnter(screen.getByText('夜景'));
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
  // 滚动容器（撑满外层）→ 5 列网格 → tile；渐隐层是滚动容器的兄弟
  expect(wrap?.querySelector(':scope > .lut-scroll > .lut-grid5 > .lut-tile')).toBeTruthy();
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

test('busy 时点击仍触发两回调（写入拦截是父层职责）', () => {
  const props = baseProps();
  props.busy = true;
  render(<LutThumbGrid {...props} />);
  fireEvent.click(screen.getByText('夜景'));
  expect(props.onToggle).toHaveBeenCalledWith('p2');
  expect(props.onFocus).toHaveBeenCalledWith('p2');
});
