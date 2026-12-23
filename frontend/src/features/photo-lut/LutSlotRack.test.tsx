// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutSlotRack 行为测试（原型 slot-assignment 的 2×8 槽位架）：16 格、
   空槽位 / 卡上已有 / 本次写入三种状态（槽位号 + 状态标签 + 名称 + 缩略图）、
   点格子回调、越界截断、卡上已有缩略图按标题匹配。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { LutSlot } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { LutSlotRack } from './LutSlotRack';

const SLOT = (n: number, title = `T${n}`): LutSlot => ({ slot: n, exists: true, title });
const thumb: PixSrc = { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) };

function baseProps() {
  return {
    slotsInfo: [] as readonly LutSlot[],
    startSlot: 1,
    writes: [] as readonly { name: string; builtinId: string }[],
    canThumb: false,
    thumbOf: (): PixSrc | null => null,
    cardThumbOf: vi.fn((): PixSrc | null => null),
    usedCount: 0,
    onPick: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('渲染 2×8 槽位架共 16 格，空卡时全部为空槽位', () => {
  const { container } = render(<LutSlotRack {...baseProps()} />);
  expect(container.querySelector('.ss-rack')).toBeTruthy();
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells).toHaveLength(16);
  expect(container.querySelectorAll('.ss-cell.empty')).toHaveLength(16);
  // 空槽位：槽位号 + 「空槽位」，没有状态标签
  expect(cells[4].querySelector('.ss-num')?.textContent).toBe('05');
  expect(cells[4].querySelector('.ss-name')?.textContent).toBe('空槽位');
  expect(container.querySelectorAll('.ss-stt')).toHaveLength(0);
  expect(screen.getByText('写入后卡上的 16 个槽位 · 黄色 = 本次写入 · 点击槽位可改起始位置')).toBeTruthy();
  expect(screen.getByText('已有 0 个')).toBeTruthy();
});

test('写入范围内的格子标 new：槽位号 + 新写入标签 + 名称 + 真缩略图', () => {
  const props = baseProps();
  props.startSlot = 3;
  props.writes = [{ name: '甲', builtinId: 'p1' }, { name: '乙', builtinId: 'p2' }];
  props.canThumb = true;
  props.thumbOf = vi.fn((id: string) => (id === 'p1' ? thumb : null));
  const { container } = render(<LutSlotRack {...props} />);
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells[2].classList.contains('new')).toBe(true);
  expect(cells[3].classList.contains('new')).toBe(true);
  expect(cells[2].classList.contains('empty')).toBe(false);
  expect(cells[1].classList.contains('new')).toBe(false);
  expect(cells[2].querySelector('.ss-num')?.textContent).toBe('03');
  expect(cells[2].querySelector('.ss-stt')?.textContent).toBe('新写入');
  expect(cells[2].querySelector('.ss-name')?.textContent).toBe('甲');
  // 缩略图按内置 id 取；取不到（p2 无网格）时留占位底，不画 canvas
  expect(props.thumbOf).toHaveBeenCalledWith('p1');
  expect(cells[2].querySelector('canvas')).toBeTruthy();
  expect(cells[3].querySelector('canvas')).toBeNull();
  expect(container.querySelectorAll('.ss-cell.new')).toHaveLength(2);
});

test('cube 文件项没有内置 id：显示卷名，不画缩略图', () => {
  const props = baseProps();
  props.startSlot = 5;
  props.writes = [{ name: 'MyCube', builtinId: '' }];
  props.canThumb = true;
  const { container } = render(<LutSlotRack {...props} />);
  const cell = container.querySelectorAll('.ss-cell')[4];
  expect(cell.classList.contains('new')).toBe(true);
  expect(cell.querySelector('.ss-name')?.textContent).toBe('MyCube');
  expect(cell.querySelector('canvas')).toBeNull();
});

test('卡上已有的格子标 has：卡上已有标签 + 卡上标题', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(1)];
  props.startSlot = 3;
  props.usedCount = 1;
  const { container } = render(<LutSlotRack {...props} />);
  const cell = container.querySelectorAll('.ss-cell')[0];
  expect(cell.classList.contains('has')).toBe(true);
  expect(cell.classList.contains('new')).toBe(false);
  expect(cell.querySelector('.ss-num')?.textContent).toBe('01');
  expect(cell.querySelector('.ss-stt')?.textContent).toBe('卡上已有');
  expect(cell.querySelector('.ss-name')?.textContent).toBe('T1');
  expect(screen.getByText('已有 1 个')).toBeTruthy();
});

test('写入范围覆盖卡上已有槽位时，该格按本次写入显示', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(3, '旧内容')];
  props.startSlot = 3;
  props.writes = [{ name: '新内容', builtinId: 'p9' }];
  const { container } = render(<LutSlotRack {...props} />);
  const cell = container.querySelectorAll('.ss-cell')[2];
  expect(cell.classList.contains('new')).toBe(true);
  expect(cell.classList.contains('has')).toBe(false);
  expect(cell.querySelector('.ss-name')?.textContent).toBe('新内容');
});

test('卡上已有格子的缩略图按卡上标题向父层要（匹配到内置预设才有图）', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(2, 'film')];
  props.canThumb = true;
  props.cardThumbOf = vi.fn((title: string) => (title === 'film' ? thumb : null));
  const { container } = render(<LutSlotRack {...props} />);
  expect(props.cardThumbOf).toHaveBeenCalledWith('film');
  expect(container.querySelectorAll('.ss-cell')[1].querySelector('canvas')).toBeTruthy();
  // canThumb 关闭（无预览接口）时不问也不画
  cleanup();
  const props2 = baseProps();
  props2.slotsInfo = [SLOT(2, 'film')];
  const { container: c2 } = render(<LutSlotRack {...props2} />);
  expect(props2.cardThumbOf).not.toHaveBeenCalled();
  expect(c2.querySelector('.ss-cell canvas')).toBeNull();
});

test('点击格子触发 onPick 传槽位号', () => {
  const props = baseProps();
  render(<LutSlotRack {...props} />);
  fireEvent.click(screen.getByRole('button', { name: 'LUT07 · 空槽位' }));
  expect(props.onPick).toHaveBeenCalledWith(7);
});

test('写入范围越过 LUT16 时越界项不标新', () => {
  const props = baseProps();
  props.startSlot = 16;
  props.writes = [{ name: 'a', builtinId: '' }, { name: 'b', builtinId: '' }];
  const { container } = render(<LutSlotRack {...props} />);
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells[15].classList.contains('new')).toBe(true);
  expect(container.querySelectorAll('.ss-cell.new')).toHaveLength(1);
  expect(container.querySelectorAll('.ss-cell.empty')).toHaveLength(15);
});
