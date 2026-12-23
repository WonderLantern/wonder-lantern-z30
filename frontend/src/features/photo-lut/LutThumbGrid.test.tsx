// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutThumbGrid 行为测试：tile 渲染与点选/hover 回调、选中序号徽章、缩略图
   canvas 降级、搜索过滤（中英文名与 title）。 */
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

test('选中 tile 加 on 类且徽章显示选中序号，焦点 tile 加 lut-focus 类', () => {
  render(<LutThumbGrid {...baseProps()} picked={['p2']} focusId="p2" />);
  const tile = screen.getByText('夜景').closest('button');
  expect(tile?.className).toContain('on');
  expect(tile?.className).toContain('lut-focus');
  expect(tile?.querySelector('.lut-badge')?.textContent).toBe('1');
  expect(screen.getByText('电影质感').closest('button')?.className).not.toContain('on');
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

test('搜索过滤中英文名与 title，无结果显示空态文案', () => {
  const { container } = render(<LutThumbGrid {...baseProps()} />);
  expect(screen.getByPlaceholderText('搜索预设')).toBeTruthy();
  fireEvent.change(screen.getByTestId('lut-search'), { target: { value: 'night' } });
  expect(container.querySelectorAll('.lut-tile')).toHaveLength(1);
  fireEvent.change(screen.getByTestId('lut-search'), { target: { value: 'film' } });
  expect(container.querySelectorAll('.lut-tile')).toHaveLength(1);
  fireEvent.change(screen.getByTestId('lut-search'), { target: { value: '不存在' } });
  expect(container.querySelectorAll('.lut-tile')).toHaveLength(0);
  expect(screen.getByText('没有匹配的预设')).toBeTruthy();
});

test('busy 时点击仍触发两回调（写入拦截是父层职责）', () => {
  const props = baseProps();
  props.busy = true;
  render(<LutThumbGrid {...props} />);
  fireEvent.click(screen.getByText('夜景'));
  expect(props.onToggle).toHaveBeenCalledWith('p2');
  expect(props.onFocus).toHaveBeenCalledWith('p2');
});
